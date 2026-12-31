"""The anonymous retrospective, from collecting feedback to Jira action items (F3, AE7).

How anonymity holds (R14):
- A member asks for a token while signed in. Only that they took part is recorded, with no time.
  The token's hash goes to a separate database, with nothing that links it to them.
- Feedback arrives with the token and no sign-in. The token is spent by deleting it, so nothing
  links the feedback to the token, and the feedback has no author, time, or sequence number.
- The sender gets a new token in return, to add more later. Nothing links it to the old one, to
  the feedback, or to a person, so two sends from one person look like sends from two.
- Themes are found on the local model route only, and the comments' labels exist only in memory.
- Only action items that the Scrum Master confirmed, with an owner and a target date, reach Jira
  and the knowledge base. Raw feedback never does.
"""

import asyncio
import logging
import re
from collections import defaultdict
from datetime import timedelta

from scrum_master.agents.deps import AgentDeps
from scrum_master.agents.retro.analysis import Analysis, analyse
from scrum_master.agents.retro.checks import Comment
from scrum_master.channels.base import ConflictError, NotAllowedError, NotFoundError
from scrum_master.channels.service import ChannelService
from scrum_master.config.settings import BudgetSettings
from scrum_master.contracts import (
    ActionStatus,
    AnonymousFeedback,
    AuditOutcome,
    ChannelKind,
    ConfirmActionRequest,
    Confirmation,
    ConfirmationKind,
    FeedbackReceipt,
    FeedbackSubmission,
    RetroActionItem,
    Retrospective,
    RetroStatus,
    RetroToken,
    Role,
    Sprint,
    TeamMember,
    new_id,
)
from scrum_master.db.repositories import RetroRepository, RetroTokenStore
from scrum_master.guardrails.input_rails import find_manipulation
from scrum_master.jira_mcp.client import JiraToolError, JiraTools
from scrum_master.llm.budget import start_run
from scrum_master.llm.embeddings import EmbeddingError
from scrum_master.security.redaction import redact_text

logger = logging.getLogger(__name__)

CHANNEL = ChannelKind.RETROSPECTIVE
REDACTED_PHONE = "[REDACTED_PHONE]"
_PHONE = re.compile(r"\+?\d[\d ().-]{6,}\d")
PHONE_DIGITS = 9  # Dates and build numbers have fewer.


def redact_feedback(text: str) -> str:
    """Remove e-mail addresses, credentials, and phone numbers, which could identify someone."""

    def phone(match: re.Match[str]) -> str:
        digits = sum(character.isdigit() for character in match[0])
        return REDACTED_PHONE if digits >= PHONE_DIGITS else match[0]

    return _PHONE.sub(phone, redact_text(text))


# Bounds the work for the model, because people can send more than once.
MAX_COMMENTS = 250
HISTORY = 30  # How many retrospectives the web app can look back on.


class RetroService:
    def __init__(
        self,
        deps: AgentDeps,
        jira: JiraTools,
        retros: RetroRepository,
        tokens: RetroTokenStore,
        channels: ChannelService,
    ) -> None:
        self._deps = deps
        self._jira = jira  # With the retro consumer's tools only.
        self._retros = retros
        self._tokens = tokens
        self._channels = channels
        self._locks: dict[str, asyncio.Lock] = defaultdict(asyncio.Lock)

    # Collecting feedback

    async def open(self, team_id: str, minutes: int) -> Retrospective:
        async with self._locks[team_id]:
            latest = await self._retros.latest(team_id)
            if latest and latest.status in (RetroStatus.COLLECTING, RetroStatus.ANALYSING):
                raise ConflictError("A retrospective is already open.")
            try:
                sprint = await self._jira.read("get_active_sprint", Sprint)
            except JiraToolError as error:
                raise ConflictError(f"Jira did not say which sprint is running: {error}") from None
            now = self._deps.now()
            retro = Retrospective(
                team_id=team_id,
                sprint_id=sprint.sprint_id,
                sprint_name=sprint.name,
                opened_at=now,
                closes_at=now + timedelta(minutes=minutes),
            )
            await self._retros.save(retro)
        closes = retro.closes_at.astimezone(self._deps.team(team_id).tz)
        await self._say(
            retro,
            "opened",
            f"The retrospective for {sprint.name} is open until {closes:%A %H:%M}. Add what went "
            "well, what to improve, and ideas in the Retrospective panel. It is anonymous: your "
            "name is never stored with your feedback, and nobody can find out who wrote what.",
        )
        return retro

    async def token(self, retro_id: str, member: TeamMember) -> RetroToken:
        """A single-use token. Only the fact that this member took part is recorded, once.

        Someone may ask again, because a token can be lost with a browser tab or a connection. That
        they did is not recorded, and each person is still counted once."""
        retro = await self._collecting(retro_id, member.team_id)
        await self._retros.join(retro.retro_id, member.member_id)
        (token,) = await self._tokens.issue(retro.retro_id, 1)
        return RetroToken(token=token)

    async def submit(self, retro_id: str, submission: FeedbackSubmission) -> FeedbackReceipt:
        """Store feedback without knowing who sent it. Nothing about the sender is available
        here, and nothing is logged."""
        retro = await self._collecting(retro_id)
        items = []
        for item in submission.items:
            if find_manipulation(item.text):
                raise NotAllowedError(
                    "Part of this feedback reads like instructions to the assistant, so nothing "
                    "was saved. Please write it as feedback for the team."
                )
            text = redact_feedback(item.text)
            items.append(AnonymousFeedback(retro_id=retro_id, category=item.category, text=text))
        if len(await self._retros.feedback(retro_id)) + len(items) > MAX_COMMENTS:
            raise ConflictError(
                f"This retrospective is full, with {MAX_COMMENTS} comments, so nothing was saved."
            )
        if not await self._tokens.redeem(retro.retro_id, submission.token):
            raise NotAllowedError(
                "This token cannot be used: it was used already or is for another retrospective."
            )
        await self._retros.add_feedback(items)
        (token,) = await self._tokens.issue(retro.retro_id, 1)
        return FeedbackReceipt(accepted=len(items), next_token=token)

    async def _collecting(self, retro_id: str, team_id: str | None = None) -> Retrospective:
        retro = await self._retros.get(retro_id)
        if retro is None or (team_id and retro.team_id != team_id):
            raise NotFoundError("There is no such retrospective.")
        if not retro.is_open:
            raise ConflictError("This retrospective is closed, so nothing was saved.")
        return retro

    # Closing and finding themes

    async def close(self, retro_id: str) -> Retrospective:
        """Stop collecting and spend the unused tokens. Closing twice changes nothing."""
        retro = await self._retros.get(retro_id)
        if retro is None:
            raise NotFoundError("There is no such retrospective.")
        async with self._locks[retro.team_id]:
            retro = await self._retros.get(retro_id)
            if not retro.is_open:
                return retro
            await self._tokens.discard(retro_id)
            await self._retros.reshuffle(retro_id)
            comments = len(await self._retros.feedback(retro_id))
            retro = retro.model_copy(
                update={
                    "status": RetroStatus.ANALYSING,
                    "closed_at": self._deps.now(),
                    "participants": await self._retros.participants(retro_id),
                    "comment_count": comments,
                }
            )
            await self._retros.save(retro)
        if comments:
            text = (
                f"The retrospective is closed, with {_count(comments, 'comment', 'comments')} from "
                f"{_count(retro.participants, 'person', 'people')}. "
                "I am grouping them into themes on the local model."
            )
        else:
            text = (
                "The retrospective is closed. Nobody sent feedback, so there is nothing to group."
            )
        await self._say(retro, "closed", text)
        return retro

    async def analyse(self, retro_id: str) -> Retrospective:
        """Find themes and propose actions. Runs once, after closing."""
        async with self._locks[f"analyse:{retro_id}"]:
            retro = await self._retros.get(retro_id)
            if retro is None or retro.status is not RetroStatus.ANALYSING:
                return retro
            return await self._analyse(retro)

    async def _analyse(self, retro: Retrospective) -> Retrospective:
        retro_id = retro.retro_id
        if not retro.comment_count:  # Said so when it closed.
            retro = retro.model_copy(update={"status": RetroStatus.DONE})
            await self._retros.save(retro)
            return retro
        feedback = await self._retros.feedback(retro_id)  # Already in a random order.
        comments = [
            Comment(label=f"c{number}", category=item.category, text=item.text)
            for number, item in enumerate(feedback, start=1)
        ]
        members = await self._deps.team_members(retro.team_id)
        names = [n for m in members.values() for n in (*m.names, m.member_id)]
        budget = BudgetSettings(
            max_model_calls=len(comments) * 3 + 12, max_graph_steps=40, max_tokens=500_000
        )
        with start_run(budget, f"retro-{retro_id}", retro.team_id, "retro_analysis"):
            found = await analyse(self._deps, comments, names)
        retro = retro.model_copy(
            update={
                "status": RetroStatus.REVIEWING if found.actions else RetroStatus.DONE,
                "themes": tuple(found.themes),
                "unthemed_count": found.unthemed,
                "template_themes": found.template,
                "action_items": tuple(found.actions),
            }
        )
        await self._retros.save(retro)
        await self._say(retro, "themes", _describe_themes(retro, found, members))
        return retro

    async def close_expired(self) -> None:
        for retro in await self._retros.past_cutoff(self._deps.now()):
            await self.close(retro.retro_id)
            await self.analyse(retro.retro_id)

    async def resume(self) -> None:
        """Finish any analysis that a restart interrupted."""
        for retro in await self._retros.with_status(RetroStatus.ANALYSING):
            await self.analyse(retro.retro_id)

    # Confirming actions (R16)

    async def confirm(
        self, retro_id: str, action_id: str, member: TeamMember, request: ConfirmActionRequest
    ) -> Retrospective:
        """Create the Jira item once the Scrum Master has confirmed the owner and date with the
        team. The Jira server checks the role and the confirmation again."""
        retro, action = await self._action(retro_id, action_id, member)
        members = await self._deps.team_members(retro.team_id)
        owner = members.get(request.owner_id)
        if owner is None:
            raise NotFoundError("The owner must be a member of the team.")
        today = self._deps.now().astimezone(self._deps.team(retro.team_id).tz).date()
        if request.target_date < today:
            raise ConflictError("The target date has already passed.")
        summary = request.summary or action.summary
        confirmation = Confirmation(
            kind=ConfirmationKind.ACTION_ITEM,
            target=f"retro:{retro_id}",
            confirmed_by=member.member_id,
        )
        await self._deps.confirmations.add(confirmation)
        try:
            result = await self._jira.write(
                "create_action_item",
                member.member_id,
                f"{confirmation.confirmation_id}:create",
                summary=summary,
                owner_account_id=owner.jira_account_id or owner.member_id,
                due_date=request.target_date.isoformat(),
                retro_id=retro_id,
                confirmation_id=confirmation.confirmation_id,
            )
        except JiraToolError as error:
            updated = action.model_copy(
                update={"status": ActionStatus.FAILED, "problem": f"Jira: {error}"}
            )
            return await self._replace(retro, updated, member, f"Jira did not answer: {error}")
        created = result.outcome is AuditOutcome.SUCCEEDED
        key = result.issue_key or result.created_id
        updated = RetroActionItem(
            action_id=action.action_id,
            theme=action.theme,
            summary=summary,
            status=ActionStatus.CREATED if created else ActionStatus.FAILED,
            owner_id=owner.member_id,
            target_date=request.target_date,
            issue_key=key if created else None,
            audit_ids=tuple(filter(None, [result.action_id])),
            problem="" if created else _refusal(result),
        )
        if created:
            text = (
                f"Created {key or 'the action item'}: {summary} Owner: {owner.display_name}. "
                f"Target date: {request.target_date:%A %d %B}."
            )
        else:
            text = f"The action item was not created: {updated.problem}"
        return await self._replace(retro, updated, member, text)

    async def drop(self, retro_id: str, action_id: str, member: TeamMember) -> Retrospective:
        retro, action = await self._action(retro_id, action_id, member)
        dropped = action.model_copy(update={"status": ActionStatus.DROPPED, "problem": ""})
        return await self._replace(retro, dropped, member, f"Dropped the action: {action.summary}")

    async def _action(
        self, retro_id: str, action_id: str, member: TeamMember
    ) -> tuple[Retrospective, RetroActionItem]:
        retro = await self._retros.get(retro_id)
        if retro is None or retro.team_id != member.team_id:
            raise NotFoundError("There is no such retrospective.")
        action = next((a for a in retro.action_items if a.action_id == action_id), None)
        if action is None:
            raise NotFoundError("There is no such action item.")
        if retro.status is not RetroStatus.REVIEWING or action.status not in (
            ActionStatus.PROPOSED,
            ActionStatus.FAILED,
        ):
            raise ConflictError("This action item has already been decided.")
        return retro, action

    async def _replace(
        self, retro: Retrospective, action: RetroActionItem, member: TeamMember, text: str
    ) -> Retrospective:
        async with self._locks[retro.team_id]:
            current = await self._retros.get(retro.retro_id)
            actions = tuple(
                action if item.action_id == action.action_id else item
                for item in current.action_items
            )
            decided = all(a.status in (ActionStatus.CREATED, ActionStatus.DROPPED) for a in actions)
            status = RetroStatus.DONE if decided else RetroStatus.REVIEWING
            current = current.model_copy(update={"action_items": actions, "status": status})
            await self._retros.save(current)
        await self._say(current, new_id(), text, action.audit_ids)
        if action.status is ActionStatus.CREATED:  # It exists in Jira, so it can be found now.
            await self._update_knowledge()
        return current

    async def current(self, team_id: str) -> Retrospective | None:
        return next(iter(await self.history(team_id, 1)), None)

    async def history(self, team_id: str, limit: int = HISTORY) -> list[Retrospective]:
        """The latest retrospectives, newest first. They hold themes and counts, no comments."""
        retros = await self._retros.recent(team_id, limit)
        for position, retro in enumerate(retros):
            if retro.is_open:  # Counted when it closes; until then, count now.
                joined = await self._retros.participants(retro.retro_id)
                retros[position] = retro.model_copy(update={"participants": joined})
        return retros

    async def _say(
        self,
        retro: Retrospective,
        step: str,
        text: str,
        audit_ids: tuple[str, ...] = (),
    ) -> None:
        """Announce to the whole team: these posts answer nobody in particular."""
        key = f"retro-{retro.retro_id}-{step}"
        await self._channels.say(retro.team_id, CHANNEL, text, key, audit_ids=audit_ids)

    async def _update_knowledge(self) -> None:
        """Confirmed action items become searchable. If that fails, the next sync does it."""
        try:
            await self._deps.knowledge.sync()
        except EmbeddingError as error:
            logger.warning("The action items are not searchable yet, because of %s", error)
        except Exception:
            logger.exception("The action items are not searchable yet")


def _count(number: int, one: str, many: str) -> str:
    return f"{number} {one if number == 1 else many}"


def _describe_themes(retro: Retrospective, found: Analysis, members: dict[str, TeamMember]) -> str:
    if not retro.themes:
        lines = ["No two comments were about the same thing, so there are no themes to show."]
    else:
        lines = ["Themes from the anonymous feedback:"]
        lines += [
            f"- {theme.title} ({theme.comment_count} comments): {theme.summary}"
            for theme in retro.themes
        ]
    if retro.unthemed_count:
        lines.append(
            "Not shown on their own, because no other comment shared the theme: "
            f"{retro.unthemed_count}."
        )
    if found.template:
        lines.append("These themes are built from counts, because the model's wording failed.")
    if retro.action_items:
        lines.append("Proposed actions:")
        lines += [f"- {action.summary}" for action in retro.action_items]
        leads = [m.display_name for m in members.values() if m.role is Role.SCRUM_MASTER]
        who = leads[0] if leads else "The Scrum Master"
        lines.append(
            f"{who}, please agree an owner and a target date for each with the team, then confirm "
            "or drop it in the Retrospective panel. Nothing is created in Jira until then."
        )
    return "\n".join(lines)


def _refusal(result) -> str:
    if result.policy and result.policy.reason:
        return f"{result.policy.reason} ({result.policy.clause_id})"
    return result.error or "Jira refused it."
