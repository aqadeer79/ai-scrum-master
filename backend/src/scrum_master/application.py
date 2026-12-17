"""Connects the parts of the application. The API uses this, and so do the tests."""

from dataclasses import dataclass

from google.adk.sessions import BaseSessionService, DatabaseSessionService
from mcp.server.mcpserver import MCPServer

from scrum_master.agents.deps import AgentDeps
from scrum_master.agents.offline import OFFLINE_HANDLERS
from scrum_master.agents.runtime import AgentRuntime
from scrum_master.audit.service import AuditService
from scrum_master.calendar import CalendarClient, create_calendar
from scrum_master.channels.actions import TicketActions
from scrum_master.channels.service import ChannelService
from scrum_master.config.settings import Settings
from scrum_master.contracts import ModelCallRecord
from scrum_master.db.engine import Database
from scrum_master.db.repositories import (
    AbsenceRepository,
    AuditRepository,
    ChannelMessageRepository,
    ConfirmationRepository,
    MeetingRequestRepository,
    MemberRepository,
    ModelCallRepository,
    StandupRepository,
    UploadRepository,
)
from scrum_master.jira_mcp.client import JiraTools
from scrum_master.llm.router import ModelRouter
from scrum_master.observability.activity import ActivityHub
from scrum_master.policies import load_transition_policy
from scrum_master.policies.engine import PolicyEngine
from scrum_master.security.actor_token import ActorTokens, Consumer


@dataclass(frozen=True)
class Application:
    settings: Settings
    deps: AgentDeps
    runtime: AgentRuntime
    channels: ChannelService
    actions: TicketActions
    activity: ActivityHub
    audit_log: AuditRepository


def create_application(
    settings: Settings,
    database: Database,
    *,
    jira_server: str | MCPServer | None = None,
    router: ModelRouter | None = None,
    calendar: CalendarClient | None = None,
    sessions: BaseSessionService | None = None,
    **replaced,
) -> Application:
    """Build everything from settings. Tests pass their own parts, and `replaced` overrides
    fields of `AgentDeps`."""
    if settings.actor_token_signing_key is None:
        raise ValueError("Set ACTOR_TOKEN_SIGNING_KEY. Create one with: openssl rand -hex 32")
    tokens = ActorTokens(settings.actor_token_signing_key)
    activity = ActivityHub()
    model_calls = ModelCallRepository(database.sessions)

    async def record(call: ModelCallRecord) -> None:
        activity.model_call(call)
        await model_calls.add(call)

    def jira(consumer: Consumer) -> JiraTools:
        server = jira_server or settings.jira_mcp_url
        return JiraTools(server, tokens, consumer, observe=activity.tool_call)

    members = MemberRepository(database.sessions)
    audit_log = AuditRepository(database.sessions)
    audit = AuditService(audit_log)
    confirmations = ConfirmationRepository(database.sessions)
    parts = {
        "settings": settings,
        "router": router or ModelRouter.from_settings(settings, OFFLINE_HANDLERS, record),
        "jira": jira(Consumer.STANDUP),
        "policy": PolicyEngine(load_transition_policy(), members.get),
        "calendar": calendar or create_calendar(settings),
        "audit": audit,
        "members": members,
        "messages": ChannelMessageRepository(database.sessions),
        "standups": StandupRepository(database.sessions),
        "absences": AbsenceRepository(database.sessions),
        "meetings": MeetingRequestRepository(database.sessions),
        "confirmations": confirmations,
    }
    deps = AgentDeps(**parts | replaced)
    actions = TicketActions(
        standup=deps.jira,
        approval=jira(Consumer.APPROVAL),
        correction=jira(Consumer.CORRECTION),
        confirmations=confirmations,
        uploads=UploadRepository(database.sessions),
        audit=audit,
    )
    sessions = sessions or DatabaseSessionService(db_url=settings.database_url.get_secret_value())
    runtime = AgentRuntime(deps, sessions, activity)
    return Application(
        settings=settings,
        deps=deps,
        runtime=runtime,
        channels=ChannelService(deps, runtime, actions, activity),
        actions=actions,
        activity=activity,
        audit_log=audit_log,
    )
