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

from scrum_master.application import Application
from scrum_master.channels.base import (
    ChannelError,
    ConflictError,
    NotAllowedError,
    NotFoundError,
)
from scrum_master.contracts import (
    ActivityEvent,
    AnswerRequest,
    AuditRecord,
    BoardView,
    ChannelKind,
    ChannelMessage,
    IssueKey,
    JiraWriteResult,
    KnowledgeSyncReport,
    MemberSummary,
    OverrideRequest,
    PostMessageRequest,
    RequestId,
    Role,
    SignedIn,
    SignInRequest,
    Sprint,
    Standup,
    TeamMember,
    Ticket,
)
from scrum_master.jira_mcp.client import JiraToolError
from scrum_master.llm.embeddings import EmbeddingError
from scrum_master.rag.knowledge_base import KnowledgeError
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
        tasks = [
            asyncio.create_task(_close_standups(application)),
            asyncio.create_task(_prepare_knowledge(application)),
        ]
        yield
        for task in tasks:
            task.cancel()

    api = FastAPI(title="AI Scrum Master", lifespan=lifespan)
    api.state.application = application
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
    return await app.deps.messages.recent(member.team_id, channel, limit=200)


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
    return result


# Knowledge base. Questions are asked in a channel.


@router.post("/knowledge/sync")
async def sync_knowledge(app: App, _: ScrumMaster) -> KnowledgeSyncReport:
    """Index documents and stand-ups that changed since the last time."""
    return await app.deps.knowledge.sync()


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
                    yield f"data: {event.model_dump_json()}\n\n"

    headers = {"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no"}
    return StreamingResponse(events(), media_type="text/event-stream", headers=headers)
