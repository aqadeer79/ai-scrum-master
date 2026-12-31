"""The channels: everything between a person's message and the agents.

Each message is screened, stored, and handled as one run with its own limits. A message or answer
that arrives twice is handled once, and one that was interrupted can simply be sent again.
"""

import asyncio
import logging
import re
from collections import defaultdict

from scrum_master.agents.deps import AgentDeps
from scrum_master.agents.runtime import AgentRuntime
from scrum_master.agents.standup.wording import describe_result
from scrum_master.agents.turns import Reply, Trigger, Turn, answer_content
from scrum_master.channels.actions import TicketActions
from scrum_master.channels.base import ConflictError, NotAllowedError, NotFoundError
from scrum_master.contracts import (
    ActivityKind,
    ActivityStatus,
    AuditOutcome,
    AuditRecord,
    ChannelKind,
    ChannelMessage,
    JiraWriteResult,
    Prompt,
    PromptKind,
    Role,
    SenderKind,
    Sprint,
    SprintReport,
    Standup,
    TeamMember,
    Ticket,
    TicketStatus,
    new_id,
)
from scrum_master.guardrails.escalation import Escalation
from scrum_master.guardrails.input_rails import REFUSALS, InputRails
from scrum_master.guardrails.output_rails import check_answer
from scrum_master.jira_mcp.client import JiraToolError
from scrum_master.llm.budget import CircuitBreakerError, Run, find_cause, start_run
from scrum_master.llm.embeddings import EmbeddingError
from scrum_master.llm.providers import ModelError
from scrum_master.observability.activity import ActivityHub

logger = logging.getLogger(__name__)

SYSTEM = "system"
BLOCKED_REPLY = (
    "I did not act on that message, and no ticket was changed. I can help with ticket updates, "
    "blockers, meetings, and questions about the team's work."
)
APPROVE, NO = "approve", "no"
CANCELLED = "cancelled"
_KEY = re.compile(r"\b[A-Z][A-Z0-9]+-\d+\b")
_CANCEL_WORDS = frozenset({"cancel", "never mind", "nevermind"})


class ChannelService:
    def __init__(
        self,
        deps: AgentDeps,
        runtime: AgentRuntime,
        actions: TicketActions,
        activity: ActivityHub,
    ) -> None:
        self._deps = deps
        self._messages = deps.messages
        self._runtime = runtime
        self._actions = actions
        self._activity = activity
        self._rails = InputRails(deps.router)
        self._locks: dict[str, asyncio.Lock] = defaultdict(asyncio.Lock)

    # Messages

    async def post(
        self, member: TeamMember, channel: ChannelKind, text: str, message_id: str | None = None
    ) -> list[ChannelMessage]:
        if channel is ChannelKind.RETROSPECTIVE:
            # Storing this would link a person to their feedback.
            raise NotAllowedError(
                "Messages here would show who wrote them, so nothing was saved. Add feedback in "
                "the Retrospective panel, which is anonymous."
            )
        message_id = message_id or new_id()
        async with self._locks[message_id]:
            message = await self._messages.get(message_id)
            if message is None:
                return await self._receive(member, channel, text, message_id)
            if message.member_id != member.member_id or message.channel is not channel:
                raise ConflictError("That message ID is already in use.")
            return await self._handle(member, message)

    async def answer(self, member: TeamMember, prompt_id: str, value: str) -> list[ChannelMessage]:
        asked = await self._messages.get(prompt_id)
        if asked is None or asked.prompt is None or asked.team_id != member.team_id:
            raise NotFoundError("There is no such question.")
        if asked.prompt.for_member != member.member_id:
            if asked.prompt.kind is PromptKind.PDM_APPROVAL:
                await self._refuse_approval(member, asked.prompt, value)
            raise NotAllowedError("This question is for someone else.")
        message_id = f"{prompt_id}:answer"
        async with self._locks[message_id]:
            message = await self._messages.get(message_id)
            if message is None:
                if asked.prompt.answer is not None:
                    raise ConflictError("This question has already been answered or has expired.")
                if not asked.prompt.options:
                    return await self._receive(member, asked.channel, value, message_id, asked)
                label = _label(asked.prompt, value)
                if label is None:
                    raise ConflictError("That is not one of the choices.")
                message = self._from_member(member, asked.channel, label, message_id, asked)
                await self._store(message)
            elif asked.prompt.options and message.text != _label(asked.prompt, value):
                raise ConflictError("This question has already been answered.")
            return await self._handle(member, message)

    async def announce(
        self, member: TeamMember, results: list[JiraWriteResult], request_id: str
    ) -> ChannelMessage:
        """Report what someone did with a button (R20)."""
        text = "\n".join(describe_result(result) for result in results)
        reply = Reply(
            text=f"{member.display_name}: {text}",
            audit_ids=tuple(result.action_id for result in results if result.action_id),
        )
        with start_run(self._deps.settings.budgets, request_id, member.team_id, "announce") as run:
            return await self._say(reply, run, member.team_id, ChannelKind.STANDUP, 1)

    # Stand-ups

    async def open_standup(self, team_id: str, requested_by: str = SYSTEM) -> Standup:
        async with self._locks[f"standup:{team_id}"]:
            latest = await self._deps.standups.latest(team_id)
            if latest and latest.is_open:
                raise ConflictError("A stand-up is already open.")
            standup_id = new_id()
            await self._run_trigger(Trigger.OPEN, team_id, standup_id, requested_by)
            standup = await self._deps.standups.get(standup_id)
            if standup is None:
                raise ConflictError("The stand-up could not be opened. Try again shortly.")
            return standup

    async def close_standup(self, standup_id: str, requested_by: str = SYSTEM) -> Standup:
        """Close the window and post the summary. Closing twice changes nothing."""
        standup = await self._deps.standups.get(standup_id)
        if standup is None:
            raise NotFoundError("There is no such stand-up.")
        async with self._locks[f"standup:{standup.team_id}"]:
            # Look again, because the timer may have closed it while this request waited.
            standup = await self._deps.standups.get(standup_id)
            if standup.is_open:
                await self._run_trigger(Trigger.CLOSE, standup.team_id, standup_id, requested_by)
                await self._update_knowledge()
        return await self._deps.standups.get(standup_id)

    # Sprint reports

    async def sprints(self) -> list[Sprint]:
        """Sprints that a report can cover, newest first."""
        try:
            return await self._deps.sprint_jira.read("list_sprints", list[Sprint], limit=100)
        except JiraToolError as error:
            raise ConflictError(f"Jira did not answer: {error}. Try again shortly.") from error

    async def request_report(
        self, team_id: str, requested_by: str = SYSTEM, sprint_id: str | None = None
    ) -> SprintReport:
        """Write a report on a sprint, the running one by default, and post it in the sprint
        intelligence channel."""
        lock = self._locks[f"report:{team_id}"]
        if lock.locked():
            raise ConflictError("A sprint report is already being written. It will appear soon.")
        async with lock:
            sprints = await self.sprints()
            if sprint_id is not None and sprint_id not in {item.sprint_id for item in sprints}:
                raise NotFoundError("There is no such sprint.")
            if not sprints:
                raise ConflictError("There is no sprint to report on yet.")
            report_id = new_id()
            turn = Turn(
                trigger=Trigger.REPORT,
                team_id=team_id,
                channel=ChannelKind.SPRINT_INTELLIGENCE,
                actor_id=requested_by,
                message_id=report_id,
                sprint_id=sprint_id,
            )
            channel = ChannelKind.SPRINT_INTELLIGENCE
            with start_run(self._deps.settings.budgets, report_id, team_id, "sprint_report") as run:
                session_id = f"{channel}-report-{report_id}"
                await self._converse(
                    run, team_id, channel, session_id, turn.to_content(), requested_by
                )
            report = await self._deps.reports.get(report_id)
            if report is None:
                raise ConflictError("The report could not be written. Try again shortly.")
            return report

    async def _update_knowledge(self) -> None:
        """Make the stand-up searchable. If that fails, the next sync does it."""
        try:
            await self._deps.knowledge.sync()
        except EmbeddingError as error:
            logger.warning("The stand-up is not searchable yet, because of %s", error)
        except Exception:
            logger.exception("The stand-up is not searchable yet")

    async def close_expired(self) -> None:
        """Close every stand-up whose window has ended."""
        for standup in await self._deps.standups.past_cutoff(self._deps.now()):
            await self.close_standup(standup.standup_id)

    async def _run_trigger(
        self, trigger: Trigger, team_id: str, standup_id: str, requested_by: str
    ) -> None:
        turn = Turn(
            trigger=trigger,
            team_id=team_id,
            actor_id=requested_by,
            message_id=f"{standup_id}-{trigger}",
            standup_id=standup_id,
        )
        with start_run(
            self._deps.settings.budgets, turn.message_id, team_id, f"trigger {turn.trigger}"
        ) as run:
            run.standup_id = standup_id
            session_id = f"{ChannelKind.STANDUP}-{standup_id}"
            await self._converse(
                run, team_id, ChannelKind.STANDUP, session_id, turn.to_content(), requested_by
            )

    # One message, from start to finish

    async def _receive(
        self,
        member: TeamMember,
        channel: ChannelKind,
        text: str,
        message_id: str,
        asked: ChannelMessage | None = None,
    ) -> list[ChannelMessage]:
        """Screen and store a new message, then handle it."""
        asked = asked or await self._question_for(member, channel, text)
        members = await self._deps.team_members(member.team_id)
        emails = {item.email: item.display_name for item in members.values() if item.email}
        with start_run(
            self._deps.settings.budgets, message_id, member.team_id, "screen_message"
        ) as run:
            run.standup_id = await self._standup_of(member.team_id, channel)
            screened = await self._rails.screen_message(
                text, member.role, emails, is_reply=asked is not None
            )
            for verdict in screened.verdicts:
                self._activity.guardrail(verdict)
            if verdict := screened.blocked:
                # Keep the attempt out of the channel, and so out of later prompts.
                removed = f"(Message removed: {verdict.reason.lower()}.)"
                message = self._from_member(member, channel, removed, message_id)
                # Someone who may be at risk is answered privately, and nobody else learns why.
                private = "self_harm" in verdict.categories
                if private:
                    message = message.model_copy(
                        update={"text": "(Message removed.)", "visible_to": member.member_id}
                    )
                await self._store(message)
                entry = await self._escalation(member.team_id, run).blocked(
                    verdict, message_id, member.member_id
                )
                refused = next((REFUSALS[c] for c in verdict.categories if c in REFUSALS), None)
                reply = Reply(
                    text=refused or BLOCKED_REPLY,
                    reply_to=member.member_id,
                    visible_to=member.member_id if private else None,
                    audit_ids=(entry.action_id,),
                )
                said = await self._say(reply, run, member.team_id, channel, 1)
                await self._messages.mark_handled(message_id)
                return [message, said]
        message = self._from_member(member, channel, screened.text, message_id, asked)
        await self._store(message)
        return await self._handle(member, message)

    async def _handle(self, member: TeamMember, message: ChannelMessage) -> list[ChannelMessage]:
        """Run the agents, unless this message has been handled before."""
        if message.run_id is None:
            with start_run(
                self._deps.settings.budgets, message.message_id, message.team_id, "handle_message"
            ) as run:
                run.standup_id = await self._standup_of(message.team_id, message.channel)
                if message.answers:
                    finished = await self._handle_answer(run, member, message)
                else:
                    finished = await self._handle_turn(run, member, message, message.text)
            if finished:
                await self._messages.mark_handled(message.message_id)
        replies = await self._messages.of_run(message.message_id)
        return [message, *(item for item in replies if item.message_id != message.message_id)]

    async def _standup_of(self, team_id: str, channel: ChannelKind) -> str:
        """The open stand-up that a message in `channel` counts towards, for its cost."""
        if channel is not ChannelKind.STANDUP:
            return ""
        latest = await self._deps.standups.latest(team_id)
        return latest.standup_id if latest and latest.is_open else ""

    async def _handle_turn(
        self, run: Run, member: TeamMember, message: ChannelMessage, text: str
    ) -> bool:
        latest = await self._deps.standups.latest(message.team_id)
        standup_id = latest.standup_id if latest and latest.is_open else None
        turn = Turn(
            trigger=Trigger.MESSAGE,
            team_id=message.team_id,
            channel=message.channel,
            actor_id=member.member_id,
            message_id=message.message_id,
            text=text,
            standup_id=standup_id,
        )
        session_id = f"{message.channel}-{standup_id or self._today(message.team_id)}"
        return await self._converse(
            run,
            message.team_id,
            message.channel,
            session_id,
            turn.to_content(),
            member.member_id,
        )

    async def _handle_answer(self, run: Run, member: TeamMember, message: ChannelMessage) -> bool:
        asked = await self._messages.get(message.answers)
        prompt = asked.prompt
        value = _value(prompt, message.text)
        if not await self._messages.close_prompt(prompt.prompt_id, value):
            # An earlier attempt at this same answer may have got this far.
            prompt = (await self._messages.get(message.answers)).prompt
            if prompt.answer != value:
                text = "That question has already been answered or has expired."
                await self._say_to(run, message, text)
                return True
        self._activity.message(await self._messages.get(message.answers))

        if value == CANCELLED:
            await self._say_to(run, message, "All right, I have dropped that.")
            return True
        if prompt.kind is PromptKind.SUGGESTION:
            return value == NO or await self._handle_turn(run, member, message, value)
        if prompt.kind is PromptKind.PDM_APPROVAL:
            return await self._decide_release(run, member, message, prompt, value)
        content = answer_content(prompt.prompt_id, value)
        return await self._converse(
            run, asked.team_id, asked.channel, asked.session_id, content, member.member_id
        )

    async def _refuse_approval(self, member: TeamMember, prompt: Prompt, value: str) -> None:
        """Someone other than the PDM pressed the release card. Nothing changes, and the
        attempt is audited as a policy denial."""
        key = prompt.issue_key
        try:
            ticket = await self._deps.jira.read("get_issue", Ticket, issue_key=key)
        except JiraToolError as error:
            logger.warning("Could not read %s to audit a refused approval: %s", key, error)
            return
        policy = await self._deps.policy.check_pdm_approval(
            member.member_id, ticket, confirmed=False
        )
        await self._deps.audit.record(
            AuditRecord(
                requested_by=member.member_id,
                action="record_pdm_approval",
                target=key,
                inputs={"prompt_id": prompt.prompt_id, "value": value},
                policy=policy,
                outcome=AuditOutcome.DENIED,
            )
        )

    async def _decide_release(
        self, run: Run, member: TeamMember, message: ChannelMessage, prompt: Prompt, value: str
    ) -> bool:
        key = prompt.issue_key
        if value != APPROVE:
            entry = await self._actions.decline_release(member, key)
            text = f"{member.display_name} declined the release. {key} stays "
            text += f"{TicketStatus.READY_TO_SHOWCASE}."
            await self._say_to(run, message, text, entry.action_id)
            return True
        try:
            results = await self._actions.approve_release(member, key, prompt.prompt_id)
        except JiraToolError as error:
            await self._apologize(error, run, message.team_id, message.channel, member.member_id)
            return False
        ids = [result.action_id for result in results if result.action_id]
        text = "\n".join(describe_result(result) for result in results)
        await self._say_to(run, message, text, *ids)
        return True

    async def _converse(
        self,
        run: Run,
        team_id: str,
        channel: ChannelKind,
        session_id: str,
        content,
        requested_by: str,
    ) -> bool:
        """Run the agents and post what they say. False if the request should be sent again."""
        self._activity.add(ActivityKind.RUN, "started")
        count = 0
        try:
            async for reply in self._runtime.run(team_id, session_id, content):
                count += 1
                await self._say(reply, run, team_id, channel, count, session_id)
        except Exception as error:
            self._activity.add(ActivityKind.RUN, "stopped", status=ActivityStatus.FAILED)
            return await self._apologize(error, run, team_id, channel, requested_by)
        self._activity.add(ActivityKind.RUN, "finished")
        return True

    async def _apologize(
        self, error: Exception, run: Run, team_id: str, channel: ChannelKind, requested_by: str
    ) -> bool:
        """Say what went wrong. True if sending the message again would not help."""
        if requested_by == SYSTEM:  # Nobody is waiting, and the next timer tick tries again.
            logger.error("Run %s failed", run.run_id, exc_info=error)
            return False
        if tripped := find_cause(error, CircuitBreakerError):
            await self._escalation(team_id, run).stopped(tripped, run, requested_by)
            text = "I stopped working on this, and asked the Scrum Master to take over."
        elif find_cause(error, ModelError):
            text = "I cannot read messages right now, so I changed nothing. Please try again soon."
        elif problem := find_cause(error, JiraToolError):
            text = f"I could not finish this, because Jira answered: {problem}. Please try again."
        else:
            logger.error("Run %s failed", run.run_id, exc_info=error)
            text = "Something went wrong, so I may not have finished. Please try again."
        reply = Reply(text=text, reply_to=requested_by)
        # A new ID each time, because the same request can fail more than once.
        await self._say(reply, run, team_id, channel, f"failed-{new_id()}")
        return find_cause(error, CircuitBreakerError) is not None

    # Posting

    async def say(
        self,
        team_id: str,
        channel: ChannelKind,
        text: str,
        key: str,
        reply_to: str | None = None,
        audit_ids: tuple[str, ...] = (),
    ) -> ChannelMessage:
        """Post as the assistant, for work that does not start with a message. Posting again
        with the same `key` changes nothing."""
        reply = Reply(text=text, reply_to=reply_to, audit_ids=audit_ids)
        with start_run(self._deps.settings.budgets, key, team_id, "say") as run:
            return await self._say(reply, run, team_id, channel, 1)

    async def _say_to(self, run: Run, message: ChannelMessage, text: str, *audit_ids: str) -> None:
        reply = Reply(text=text, reply_to=message.member_id, audit_ids=audit_ids)
        await self._say(reply, run, message.team_id, message.channel, 1)

    async def _say(
        self,
        reply: Reply,
        run: Run,
        team_id: str,
        channel: ChannelKind,
        number: int | str,
        session_id: str | None = None,
    ) -> ChannelMessage:
        checked = check_answer(reply.text)
        for verdict in checked.verdicts:
            self._activity.guardrail(verdict)
        message = ChannelMessage(
            # Running the same request again gives the same IDs, so nothing is posted twice.
            message_id=reply.prompt.prompt_id if reply.prompt else f"{run.run_id}:{number}",
            team_id=team_id,
            channel=channel,
            sender=SenderKind.ASSISTANT,
            text=checked.text,
            reply_to=reply.reply_to,
            visible_to=reply.visible_to,
            run_id=run.run_id,
            session_id=session_id,
            prompt=reply.prompt,
            outcomes=reply.outcomes,
            citations=reply.citations,
            audit_ids=reply.audit_ids,
        )
        await self._store(message)
        return message

    async def _store(self, message: ChannelMessage) -> None:
        if await self._messages.add(message):
            self._activity.message(message)

    def _escalation(self, team_id: str, run: Run) -> Escalation:
        async def tell(text: str) -> None:
            members = await self._deps.team_members(team_id)
            leads = [m.member_id for m in members.values() if m.role is Role.SCRUM_MASTER]
            await self._store(
                ChannelMessage(
                    team_id=team_id,
                    channel=ChannelKind.STANDUP,
                    sender=SenderKind.SYSTEM,
                    text=text,
                    reply_to=leads[0] if leads else None,
                    run_id=run.run_id,
                )
            )

        return Escalation(self._deps.audit, tell)

    def _from_member(
        self,
        member: TeamMember,
        channel: ChannelKind,
        text: str,
        message_id: str,
        asked: ChannelMessage | None = None,
    ) -> ChannelMessage:
        return ChannelMessage(
            message_id=message_id,
            team_id=member.team_id,
            channel=channel,
            sender=SenderKind.MEMBER,
            member_id=member.member_id,
            text=text,
            answers=asked.message_id if asked else None,
        )

    async def _question_for(
        self, member: TeamMember, channel: ChannelKind, text: str
    ) -> ChannelMessage | None:
        """The open question that a typed message answers, if any."""
        waiting = await self._messages.open_prompts(member.team_id, channel, member.member_id)
        matches = [m for m in waiting if m.prompt.options and _chosen(m.prompt, text)]
        if len(matches) == 1 and matches[0].prompt.kind is not PromptKind.SUGGESTION:
            return matches[0]
        return next(
            (
                message
                for message in waiting
                if message.prompt.kind is PromptKind.CLARIFICATION
                and _could_answer(message.text, text)
            ),
            None,
        )

    def _today(self, team_id: str) -> str:
        return f"{self._deps.now().astimezone(self._deps.team(team_id).tz):%Y-%m-%d}"


def _could_answer(question: str, text: str) -> bool:
    """A question, or news about other tickets, is a message of its own. The earlier question
    stays open."""
    asked, named = set(_KEY.findall(question)), set(_KEY.findall(text))
    about_others = asked and named and asked.isdisjoint(named)
    return not about_others and not text.rstrip().endswith("?")


def _chosen(prompt: Prompt, text: str) -> str | None:
    """The value of the option that this text names."""
    wanted = text.strip().rstrip(".!").casefold()
    for option in prompt.options:
        if wanted in (option.value.casefold(), option.label.casefold()):
            return option.value
    return None


def _value(prompt: Prompt, text: str) -> str:
    if not prompt.options:
        return CANCELLED if text.strip().rstrip(".!").casefold() in _CANCEL_WORDS else text
    return _chosen(prompt, text) or CANCELLED


def _label(prompt: Prompt, value: str) -> str | None:
    return next((option.label for option in prompt.options if option.value == value), None)
