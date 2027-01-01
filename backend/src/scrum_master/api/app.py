"""The web API behind the channel app (U5).

Run it with `uv run python -m scrum_master.api.server`.
"""

import asyncio
import logging
from collections.abc import AsyncIterator, Awaitable
from contextlib import asynccontextmanager
from datetime import timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import StringConstraints

from scrum_master.application import Application
from scrum_master.channels.base import (
    ChannelError,
    ConflictError,
    NotAllowedError,
    NotFoundError,
)
from scrum_master.contracts import (
    ActivityEvent,
    AnswerFeedback,
    AnswerRequest,
    AuditRecord,
    BoardView,
    ChannelKind,
    ChannelMessage,
    ConfirmActionRequest,
    EvidenceCaption,
    FeedbackReceipt,
    FeedbackSubmission,
    GoldenCase,
    IssueKey,
    JiraWriteResult,
    KnowledgeSyncReport,
    MemberSummary,
    OpenRetroRequest,
    OperationsReport,
    OperatorAlert,
    OverrideRequest,
    PostMessageRequest,
    PromoteRequest,
    QualityReport,
    RatingRequest,
    RequestId,
    Retrospective,
    RetroToken,
    Role,
    ScheduledJob,
    ScheduledRun,
    ScheduleEntry,
    SignedIn,
    SignInRequest,
    SpanRecord,
    Sprint,
    SprintReport,
    SprintReportRequest,
    Standup,
    TeamMember,
    TeamSettings,
    Ticket,
    TicketComment,
    WebhookReceipt,
)
from scrum_master.jira_mcp.client import JiraToolError
from scrum_master.llm.embeddings import EmbeddingError
from scrum_master.rag.knowledge_base import KnowledgeError
from scrum_master.scheduler.webhooks import DELIVERY_HEADER, SIGNATURE_HEADER, WebhookRefused
from scrum_master.security.images import MAX_IMAGE_BYTES
from scrum_master.security.signing import InvalidTokenError, TokenSigner

logger = logging.getLogger(__name__)

SESSION_LIFETIME = timedelta(hours=12)
CLOSE_CHECK_SECONDS = 10
HEARTBEAT_SECONDS = 15
_STATUS_CODES = {NotFoundError: 404, NotAllowedError: 403, ConflictError: 409}


def create_api(application: Application) -> FastAPI:
    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        await application.team_settings.load()
        tasks = [
            asyncio.create_task(_close_standups(application)),
            asyncio.create_task(_prepare_knowledge(application)),
            asyncio.create_task(_close_retros(application)),
        ]
        if application.settings.scheduler.enabled:
            tasks.append(asyncio.create_task(_start_scheduler(application)))
        yield
        application.scheduler.stop()
        for task in tasks:
            task.cancel()
        await application.sampler.drain()
        await application.traces.flush()

    api = FastAPI(title="AI Scrum Master", lifespan=lifespan)
    api.state.application = application
    api.state.background = set()
    _hide_feedback_requests()
    api.state.signer = TokenSigner(
        application.settings.actor_token_signing_key, "web-api", SESSION_LIFETIME
    )
    api.include_router(router)
    api.add_exception_handler(ChannelError, _channel_error)
    api.add_exception_handler(JiraToolError, _jira_error)
    api.add_exception_handler(KnowledgeError, _knowledge_error)
    api.add_exception_handler(EmbeddingError, _knowledge_error)
    return api


async def _close_standups(application: Application) -> None:
    """Close stand-ups when their window ends, including one left open by a restart."""
    while True:
        try:
            await application.channels.close_expired()
        except Exception:
            logger.exception("Could not close a stand-up, so trying again")
        await asyncio.sleep(CLOSE_CHECK_SECONDS)


async def _close_retros(application: Application) -> None:
    """Finish analyses that a restart interrupted, then close retrospectives on time."""
    try:
        await application.retros.resume()
    except Exception:
        logger.exception("Could not finish a retrospective's analysis")
    while True:
        try:
            await application.retros.close_expired()
        except Exception:
            logger.exception("Could not close a retrospective, so trying again")
        await asyncio.sleep(CLOSE_CHECK_SECONDS)


async def _start_scheduler(application: Application) -> None:
    """Start firing jobs, after running any that a restart missed."""
    try:
        await application.scheduler.start()
    except Exception:
        logger.exception("The scheduler did not start")


class _NoFeedbackRequests(logging.Filter):
    """Access logs show when and from where a request came. For anonymous feedback, that could
    be matched with the time someone asked for a token, so both are dropped (R14)."""

    def filter(self, record: logging.LogRecord) -> bool:
        paths = [str(arg) for arg in (record.args or ())]
        return not any(
            "/feedback" in path or ("/retros/" in path and "/token" in path) for path in paths
        )


def _hide_feedback_requests() -> None:
    access = logging.getLogger("uvicorn.access")
    if not any(isinstance(item, _NoFeedbackRequests) for item in access.filters):
        access.addFilter(_NoFeedbackRequests())


def _in_background(request: Request, work: Awaitable[object]) -> None:
    """Run slow work after answering. Holding the task keeps it from being collected early."""
    tasks = request.app.state.background
    task = asyncio.create_task(work)
    tasks.add(task)
    task.add_done_callback(tasks.discard)


async def _prepare_knowledge(application: Application) -> None:
    """Index the team's documents at the start, so that the first question need not wait."""
    try:
        await application.deps.knowledge.sync()
    except (KnowledgeError, EmbeddingError) as error:
        logger.warning("The knowledge base is not up to date: %s", error)
    except Exception:
        logger.exception("The knowledge base is not up to date")


async def _channel_error(_: Request, error: ChannelError) -> JSONResponse:
    return JSONResponse({"detail": str(error)}, _STATUS_CODES.get(type(error), 400))


async def _knowledge_error(_: Request, error: Exception) -> JSONResponse:
    return JSONResponse({"detail": f"Knowledge base: {error}"}, 503)


async def _jira_error(_: Request, error: JiraToolError) -> JSONResponse:
    return JSONResponse({"detail": f"Jira: {error}"}, 502)


def _application(request: Request) -> Application:
    return request.app.state.application


App = Annotated[Application, Depends(_application)]
_bearer = HTTPBearer(auto_error=False)


async def _signed_in(
    request: Request,
    app: App,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> TeamMember:
    """Who is asking. The role is looked up each time, never taken from the token."""
    try:
        claims = request.app.state.signer.verify(credentials.credentials if credentials else "")
    except InvalidTokenError:
        raise HTTPException(401, "Sign in first.") from None
    member = await app.deps.members.get(claims["sub"])
    if member is None:
        raise HTTPException(401, "Sign in first.")
    return member


Member = Annotated[TeamMember, Depends(_signed_in)]


async def _scrum_master(member: Member) -> TeamMember:
    if member.role is not Role.SCRUM_MASTER:
        raise HTTPException(403, "Only the Scrum Master can do this.")
    return member


ScrumMaster = Annotated[TeamMember, Depends(_scrum_master)]
router = APIRouter(prefix="/api")


@router.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


# Sign-in. For the synthetic team only: it asks for no password.


@router.get("/members")
async def list_members(app: App) -> list[MemberSummary]:
    members = await app.deps.members.list_for_team(app.settings.teams[0].team_id)
    return [
        MemberSummary(member_id=m.member_id, display_name=m.display_name, role=m.role)
        for m in members
    ]


@router.post("/session")
async def sign_in(request: Request, app: App, body: SignInRequest) -> SignedIn:
    member = await app.deps.members.get(body.member_id)
    if member is None:
        raise HTTPException(404, "There is no such team member.")
    return SignedIn(token=request.app.state.signer.issue(member.member_id), member=member)


# Channels


@router.get("/channels/{channel}/messages")
async def list_messages(app: App, member: Member, channel: ChannelKind) -> list[ChannelMessage]:
    messages = await app.deps.messages.recent(member.team_id, channel, limit=200)
    return [message for message in messages if message.can_see(member.member_id)]


@router.post("/channels/{channel}/messages")
async def post_message(
    app: App, member: Member, channel: ChannelKind, body: PostMessageRequest
) -> list[ChannelMessage]:
    return await _finish(app.channels.post(member, channel, body.text, body.message_id))


@router.post("/prompts/{prompt_id}/answer")
async def answer_prompt(
    app: App, member: Member, prompt_id: str, body: AnswerRequest
) -> list[ChannelMessage]:
    return await _finish(app.channels.answer(member, prompt_id, body.value))


async def _finish(work: Awaitable[list[ChannelMessage]]) -> list[ChannelMessage]:
    """Let a run end even if the browser disconnects halfway."""
    return await asyncio.shield(asyncio.ensure_future(work))


# Stand-ups


@router.get("/standups/current")
async def current_standup(app: App, member: Member) -> Standup | None:
    return await app.deps.standups.latest(member.team_id)


@router.post("/teams/{team_id}/standups/run-now")
async def open_standup(app: App, member: ScrumMaster, team_id: str) -> Standup:
    if team_id != member.team_id:
        raise HTTPException(404, "There is no such team.")
    return await app.channels.open_standup(team_id, member.member_id)


@router.post("/standups/{standup_id}/close")
async def close_standup(app: App, member: ScrumMaster, standup_id: str) -> Standup:
    standup = await app.deps.standups.get(standup_id)
    if standup is None or standup.team_id != member.team_id:
        raise HTTPException(404, "There is no such stand-up.")
    return await app.channels.close_standup(standup_id, member.member_id)


# Tickets


@router.get("/board")
async def board(app: App, _: Member) -> BoardView:
    sprint = await app.deps.jira.read("get_active_sprint", Sprint)
    tickets = await app.deps.jira.read(
        "get_sprint_issues", list[Ticket], sprint_id=sprint.sprint_id
    )
    return BoardView(sprint=sprint, tickets=tuple(tickets))


@router.get("/tickets/{issue_key}/comments")
async def ticket_comments(app: App, _: Member, issue_key: IssueKey) -> list[TicketComment]:
    """The ticket's comments in Jira, oldest first."""
    return await app.deps.jira.read("get_issue_comments", list[TicketComment], issue_key=issue_key)


@router.post("/tickets/{issue_key}/override")
async def override_status(
    app: App, member: Member, issue_key: IssueKey, body: OverrideRequest
) -> JiraWriteResult:
    """Correct a ticket's status (F5). The Jira server refuses anyone but the Scrum Master."""
    result = await app.actions.override(
        member,
        issue_key,
        body.target_status,
        body.reason,
        body.request_id,
        body.corrects_action_id,
    )
    await app.channels.announce(member, [result], body.request_id)
    return result


@router.post("/tickets/{issue_key}/evidence")
async def attach_evidence(
    request: Request,
    app: App,
    member: Member,
    issue_key: IssueKey,
    request_id: RequestId,
    filename: Annotated[str, Query(min_length=1, max_length=120, pattern=r"^[\w. ()-]+$")],
) -> JiraWriteResult:
    """The body is the image itself."""
    content = bytearray()
    async for chunk in request.stream():
        content += chunk
        if len(content) > MAX_IMAGE_BYTES:
            raise HTTPException(413, "The image is larger than 5 MB.")
    result = await app.actions.attach_screenshot(
        member, issue_key, filename, bytes(content), request_id
    )
    await app.channels.announce(member, [result], request_id)
    # The caption is advisory and slow, so the answer does not wait for it (R28).
    _in_background(request, app.captions.caption(member, result, filename, bytes(content)))
    return result


@router.get("/tickets/{issue_key}/captions")
async def evidence_captions(app: App, _: Member, issue_key: IssueKey) -> list[EvidenceCaption]:
    """What the vision model said about each screenshot. Advisory: no decision uses it."""
    return await app.captions.for_issue(issue_key)


# Knowledge base. Questions are asked in a channel.


@router.post("/knowledge/sync")
async def sync_knowledge(app: App, _: ScrumMaster) -> KnowledgeSyncReport:
    """Index documents and stand-ups that changed since the last time."""
    return await app.deps.knowledge.sync()


# Sprint reports


@router.get("/teams/{team_id}/sprints")
async def list_sprints(app: App, member: Member, team_id: str) -> list[Sprint]:
    _own_team(member, team_id)
    return await app.channels.sprints()


@router.post("/teams/{team_id}/sprint-reports", status_code=201)
async def write_sprint_report(
    app: App, member: Member, team_id: str, body: SprintReportRequest | None = None
) -> SprintReport:
    """Write a report and post it in the sprint intelligence channel. Anyone in the team may ask.
    It takes as long as the models do."""
    _own_team(member, team_id)
    sprint_id = (body or SprintReportRequest()).sprint_id
    return await app.channels.request_report(team_id, member.member_id, sprint_id)


@router.get("/teams/{team_id}/sprint-reports/latest")
async def latest_sprint_report(
    app: App,
    member: Member,
    team_id: str,
    sprint_id: Annotated[str | None, Query(min_length=1, max_length=64)] = None,
) -> SprintReport:
    _own_team(member, team_id)
    report = await app.deps.reports.latest(team_id, sprint_id)
    if report is None:
        raise HTTPException(404, "There is no sprint report yet.")
    return report


@router.get("/sprint-reports/{report_id}")
async def get_sprint_report(app: App, member: Member, report_id: str) -> SprintReport:
    report = await app.deps.reports.get(report_id)
    if report is None or report.team_id != member.team_id:
        raise HTTPException(404, "There is no such sprint report.")
    return report


def _own_team(member: TeamMember, team_id: str) -> None:
    if team_id != member.team_id:
        raise HTTPException(404, "There is no such team.")


# Team settings, the schedule, and operator alerts (U10)


@router.get("/teams/{team_id}/settings")
async def team_settings(app: App, member: Member, team_id: str) -> TeamSettings:
    _own_team(member, team_id)
    return app.team_settings.get(team_id)


@router.put("/teams/{team_id}/settings")
async def change_team_settings(
    app: App, member: ScrumMaster, team_id: str, body: TeamSettings
) -> TeamSettings:
    """Takes effect at once: the schedule is rebuilt from the new settings."""
    _own_team(member, team_id)
    return await app.team_settings.update(team_id, body, member)


@router.get("/teams/{team_id}/schedule")
async def schedule(app: App, member: Member, team_id: str) -> list[ScheduleEntry]:
    _own_team(member, team_id)
    return await app.scheduler.entries(team_id)


@router.post("/teams/{team_id}/schedule/{job}/run")
async def run_job_now(
    app: App, member: ScrumMaster, team_id: str, job: ScheduledJob
) -> ScheduledRun:
    """Run a job at once, as a demo or after a failure. It takes as long as the job does."""
    _own_team(member, team_id)
    scope = None if job is ScheduledJob.KNOWLEDGE_SYNC else team_id
    return await app.scheduler.run_now(job, scope, member.member_id)


@router.get("/teams/{team_id}/alerts")
async def open_alerts(app: App, member: ScrumMaster, team_id: str) -> list[OperatorAlert]:
    _own_team(member, team_id)
    return await app.alerts.open(team_id)


@router.post("/alerts/{alert_id}/clear")
async def clear_alert(app: App, member: ScrumMaster, alert_id: str) -> OperatorAlert:
    alert = await app.alerts.get(alert_id)
    if alert is None or alert.team_id not in (None, member.team_id):
        raise HTTPException(404, "There is no such alert.")
    if alert.cleared_at is not None:
        return alert
    cleared = await app.alerts.clear(alert, member.member_id)
    app.activity.changed(member.team_id)
    return cleared


# Jira's webhook. Jira signs it; no one signs in.


@router.post("/webhooks/jira", status_code=202)
async def jira_webhook(request: Request, app: App) -> WebhookReceipt:
    if not app.webhooks.configured:
        raise HTTPException(503, "The webhook is off. Set JIRA_WEBHOOK_SECRET to turn it on.")
    body = await request.body()
    try:
        receipt = await app.webhooks.receive(
            body,
            request.headers.get(SIGNATURE_HEADER),
            request.headers.get(DELIVERY_HEADER),
        )
    except WebhookRefused:
        raise HTTPException(401, "The request is not signed by Jira.") from None
    if not receipt.duplicate:
        _in_background(request, app.knowledge_refresh.request())
    return receipt


# Retrospectives. Feedback is sent without signing in, so the server never knows who sent it.


@router.post("/teams/{team_id}/retros")
async def open_retro(
    app: App, member: ScrumMaster, team_id: str, body: OpenRetroRequest | None = None
) -> Retrospective:
    if team_id != member.team_id:
        raise HTTPException(404, "There is no such team.")
    minutes = (body or OpenRetroRequest()).minutes
    return await app.retros.open(team_id, minutes)


@router.get("/retros/current")
async def current_retro(app: App, member: Member) -> Retrospective | None:
    return await app.retros.current(member.team_id)


@router.get("/retros")
async def list_retros(app: App, member: Member) -> list[Retrospective]:
    """The team's latest retrospectives, newest first."""
    return await app.retros.history(member.team_id)


@router.post("/retros/{retro_id}/token")
async def retro_token(app: App, member: Member, retro_id: str) -> RetroToken:
    """Sending feedback returns the next one, so ask only without one. Keep it in the browser."""
    return await app.retros.token(retro_id, member)


@router.post("/retros/{retro_id}/feedback", status_code=202)
async def submit_feedback(app: App, retro_id: str, body: FeedbackSubmission) -> FeedbackReceipt:
    """No sign-in, on purpose: send it without the Authorization header."""
    return await app.retros.submit(retro_id, body)


@router.post("/retros/{retro_id}/close")
async def close_retro(
    request: Request, app: App, member: ScrumMaster, retro_id: str
) -> Retrospective:
    """Closes at once. Themes follow in the channel when the local model has found them."""
    retro = await app.retros.current(member.team_id)
    if retro is None or retro.retro_id != retro_id:
        raise HTTPException(404, "There is no such retrospective.")
    closed = await app.retros.close(retro_id)
    _in_background(request, _analyse(app, retro_id))
    return closed


async def _analyse(app: Application, retro_id: str) -> None:
    try:
        await app.retros.analyse(retro_id)
    except Exception:
        logger.exception("The retrospective could not be analysed; it is tried again at start")


@router.post("/retros/{retro_id}/actions/{action_id}/confirm")
async def confirm_action(
    app: App, member: ScrumMaster, retro_id: str, action_id: str, body: ConfirmActionRequest
) -> Retrospective:
    """The owner and date the team agreed. Only now is the Jira item created (R16)."""
    return await app.retros.confirm(retro_id, action_id, member, body)


@router.post("/retros/{retro_id}/actions/{action_id}/drop")
async def drop_action(
    app: App, member: ScrumMaster, retro_id: str, action_id: str
) -> Retrospective:
    return await app.retros.drop(retro_id, action_id, member)


# What happened


@router.get("/audit")
async def list_audit(
    app: App,
    _: Member,
    target: str | None = None,
    action_id: str | None = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> list[AuditRecord]:
    """The most recent entries, oldest first."""
    return await app.audit_log.list(target=target, action_id=action_id, limit=limit)


# Ratings and the quality dashboard (R30, R31)

Days = Annotated[int, Query(ge=1, le=90)]
# An assistant's message is "<run ID>:<number>", and runs have IDs such as "retro-<ID>".
StoredId = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9:._-]{1,120}$")]


@router.post("/messages/{message_id}/rating")
async def rate_message(
    app: App, member: Member, message_id: StoredId, body: RatingRequest
) -> AnswerFeedback:
    """A thumbs up or down on one of the assistant's messages. Rating again replaces it."""
    return await app.quality.rate(member, message_id, body)


@router.get("/quality/operations")
async def operations_report(app: App, member: ScrumMaster, days: Days = 7) -> OperationsReport:
    return await app.quality.operations(member.team_id, days)


@router.get("/quality/report")
async def quality_report(app: App, member: ScrumMaster, days: Days = 7) -> QualityReport:
    return await app.quality.quality(member.team_id, days)


@router.get("/quality/runs/{run_id}/spans")
async def run_spans(app: App, member: ScrumMaster, run_id: StoredId) -> list[SpanRecord]:
    """One run's trace, without content."""
    return await app.quality.spans(member.team_id, run_id)


@router.post("/quality/answers/{answer_id}/promote")
async def promote_answer(
    app: App, member: ScrumMaster, answer_id: StoredId, body: PromoteRequest
) -> GoldenCase:
    """Keep a failed answer as a knowledge question, for `python -m evals.golden export`."""
    return await app.quality.promote(member, answer_id, body)


@router.get("/activity")
async def list_activity(app: App, member: Member) -> list[ActivityEvent]:
    return app.activity.recent(member.team_id)


@router.get("/stream")
async def stream(app: App, member: Member) -> StreamingResponse:
    """New messages and activity, as server-sent events holding `StreamEvent`s."""

    async def events() -> AsyncIterator[str]:
        with app.activity.listen(member.team_id) as queue:
            yield ": connected\n\n"
            while True:
                try:
                    event = await asyncio.wait_for(queue.get(), HEARTBEAT_SECONDS)
                except TimeoutError:
                    yield ": still here\n\n"  # Keeps proxies from closing an idle connection.
                else:
                    if event.message and not event.message.can_see(member.member_id):
                        continue
                    yield f"data: {event.model_dump_json()}\n\n"

    headers = {"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no"}
    return StreamingResponse(events(), media_type="text/event-stream", headers=headers)
