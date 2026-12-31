"""Connects the parts of the application. The API uses this, and so do the tests."""

from collections.abc import Sequence
from dataclasses import dataclass

from google.adk.sessions import BaseSessionService, DatabaseSessionService
from mcp.server.mcpserver import MCPServer

from scrum_master.agents.deps import AgentDeps
from scrum_master.agents.evidence.caption import EvidenceCaptions, ScreenshotCaptioner
from scrum_master.agents.offline import OFFLINE_HANDLERS
from scrum_master.agents.runtime import AgentRuntime
from scrum_master.agents.toolsets import jira_toolset
from scrum_master.audit.service import AuditService
from scrum_master.calendar import CalendarClient, create_calendar
from scrum_master.channels.actions import TicketActions
from scrum_master.channels.service import ChannelService
from scrum_master.config.settings import Settings
from scrum_master.config.teams import TeamDirectory
from scrum_master.contracts import ModelCallRecord, Sprint
from scrum_master.db.engine import Database
from scrum_master.db.repositories import (
    AbsenceRepository,
    AnswerScoreRepository,
    AuditRepository,
    ChannelMessageRepository,
    ConfirmationRepository,
    EvalRunRepository,
    EvidenceCaptionRepository,
    FeedbackRepository,
    GoldenCaseRepository,
    MeetingRequestRepository,
    MemberRepository,
    ModelCallRepository,
    OperatorAlertRepository,
    RetroRepository,
    RetroTokenStore,
    ScheduledRunRepository,
    SprintReportRepository,
    StandupRepository,
    TeamSettingsRepository,
    TraceRepository,
    UploadRepository,
    WebhookEventRepository,
)
from scrum_master.guardrails.input_rails import InputRails
from scrum_master.jira_mcp.client import JiraToolError, JiraTools
from scrum_master.llm.cache import SemanticCache
from scrum_master.llm.embeddings import Embedder, create_embedders
from scrum_master.llm.router import ModelRouter
from scrum_master.observability.activity import ActivityHub
from scrum_master.observability.tracing import TraceStore, install_tracing
from scrum_master.policies import load_transition_policy
from scrum_master.policies.engine import PolicyEngine
from scrum_master.privacy.retrospectives import RetroService
from scrum_master.quality.faithfulness import AnswerSampler
from scrum_master.quality.service import QualityService
from scrum_master.rag.documents import FolderSource, KnowledgeSource, SourceError, SprintDocuments
from scrum_master.rag.expansion import create_expander
from scrum_master.rag.knowledge_base import KnowledgeBase
from scrum_master.rag.retro_actions import RetroActionsSource
from scrum_master.rag.standups import StandupSource
from scrum_master.rag.store import KnowledgeStore
from scrum_master.scheduler.service import Scheduler
from scrum_master.scheduler.team_settings import TeamSettingsService
from scrum_master.scheduler.webhooks import JiraWebhooks, KnowledgeRefresh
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
    retros: RetroService
    scheduler: Scheduler
    team_settings: TeamSettingsService
    alerts: OperatorAlertRepository
    webhooks: JiraWebhooks
    knowledge_refresh: KnowledgeRefresh
    captions: EvidenceCaptions
    model_calls: ModelCallRepository
    trace_log: TraceRepository
    traces: TraceStore
    sampler: AnswerSampler
    quality: QualityService


def create_application(
    settings: Settings,
    database: Database,
    *,
    jira_server: str | MCPServer | None = None,
    router: ModelRouter | None = None,
    embedders: Sequence[Embedder] | None = None,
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
    trace_log = TraceRepository(database.sessions)
    traces = TraceStore(trace_log)
    install_tracing(traces)

    async def record(call: ModelCallRecord) -> None:
        activity.model_call(call)
        await model_calls.add(call)

    server = jira_server or settings.jira_mcp_url

    def jira(consumer: Consumer) -> JiraTools:
        return JiraTools(server, tokens, consumer, observe=activity.tool_call)

    members = MemberRepository(database.sessions)
    audit_log = AuditRepository(database.sessions)
    audit = AuditService(audit_log)
    confirmations = ConfirmationRepository(database.sessions)
    router = router or ModelRouter.from_settings(settings, OFFLINE_HANDLERS, record)
    router.record_with(record)  # A router that a test or an evaluation made, too.
    embedders = embedders or create_embedders(settings)
    scores = AnswerScoreRepository(database.sessions)
    sampler = AnswerSampler(router, scores, settings)
    parts = {
        "settings": settings,
        "router": router,
        "jira": jira(Consumer.STANDUP),
        "knowledge_jira": jira(Consumer.KNOWLEDGE),
        "sprint_jira": jira(Consumer.SPRINT_INTELLIGENCE),
        "knowledge": create_knowledge_base(
            settings,
            database,
            embedders,
            router=router,
            jira=jira(Consumer.SPRINT_INTELLIGENCE),
            observe=activity.tool_call,
        ),
        "answers": SemanticCache(database.sessions, embedders[0], settings),
        # ADK reaches the Jira server only over HTTP, so tests with their own server go without.
        "knowledge_toolsets": (
            [jira_toolset(server, tokens, Consumer.KNOWLEDGE)] if isinstance(server, str) else []
        ),
        "on_verdict": activity.guardrail,
        "on_answer": sampler.submit,
        "on_agent": activity.agent,
        "policy": PolicyEngine(load_transition_policy(), members.get),
        "calendar": calendar or create_calendar(settings),
        "audit": audit,
        "members": members,
        "messages": ChannelMessageRepository(database.sessions),
        "standups": StandupRepository(database.sessions),
        "absences": AbsenceRepository(database.sessions),
        "meetings": MeetingRequestRepository(database.sessions),
        "confirmations": confirmations,
        "reports": SprintReportRepository(database.sessions),
        "teams": TeamDirectory(settings.teams),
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
    channels = ChannelService(deps, runtime, actions, activity)
    retros = RetroService(
        deps,
        jira(Consumer.RETRO),
        RetroRepository(database.sessions),
        RetroTokenStore(database.retro_sessions),
        channels,
    )
    alerts = OperatorAlertRepository(database.sessions)
    scheduler = Scheduler(
        deps,
        settings.scheduler,
        channels=channels,
        retros=retros,
        runs=ScheduledRunRepository(database.sessions),
        alerts=alerts,
        activity=activity,
    )

    def jira_changed(_: str | None) -> None:
        for team in deps.teams:
            activity.changed(team.team_id)

    secret = settings.jira_webhook_secret
    return Application(
        settings=settings,
        deps=deps,
        runtime=runtime,
        channels=channels,
        actions=actions,
        activity=activity,
        audit_log=audit_log,
        retros=retros,
        scheduler=scheduler,
        team_settings=TeamSettingsService(
            deps.teams, TeamSettingsRepository(database.sessions), audit, scheduler.reschedule
        ),
        alerts=alerts,
        webhooks=JiraWebhooks(
            secret.get_secret_value() if secret else None,
            WebhookEventRepository(database.sessions),
            jira_changed,
        ),
        knowledge_refresh=KnowledgeRefresh(deps.knowledge.sync),
        captions=EvidenceCaptions(
            ScreenshotCaptioner(router, InputRails(router), settings),
            EvidenceCaptionRepository(database.sessions),
            audit,
            activity.changed,
        ),
        model_calls=model_calls,
        trace_log=trace_log,
        traces=traces,
        sampler=sampler,
        quality=QualityService(
            deps,
            feedback=FeedbackRepository(database.sessions),
            scores=scores,
            golden=GoldenCaseRepository(database.sessions),
            evaluations=EvalRunRepository(database.sessions),
            model_calls=model_calls,
            traces=trace_log,
            audit_log=audit_log,
        ),
    )


def create_knowledge_base(
    settings: Settings,
    database: Database,
    embedders: Sequence[Embedder],
    *,
    router: ModelRouter | None = None,
    jira: JiraTools | None = None,
    **options,
) -> KnowledgeBase:
    """The knowledge base with all of its sources. Without a router, questions are only searched
    as they were asked. Without `jira`, documents about sprints are not checked against it."""
    folder = settings.knowledge_folder

    async def sprint_ids() -> set[str]:
        try:
            return {s.sprint_id for s in await jira.read("list_sprints", list[Sprint], limit=100)}
        except JiraToolError as error:
            raise SourceError(f"Jira cannot say which sprints it has: {error}") from error

    documents: list[KnowledgeSource] = (
        [FolderSource(folder, about_sprints=False), SprintDocuments(folder, sprint_ids)]
        if jira
        else [FolderSource(folder)]
    )
    sources = [
        *documents,
        StandupSource(
            StandupRepository(database.sessions),
            MemberRepository(database.sessions),
            settings.teams,
        ),
        RetroActionsSource(
            RetroRepository(database.sessions), MemberRepository(database.sessions), settings.teams
        ),
    ]
    return KnowledgeBase(
        KnowledgeStore(database.sessions),
        sources,
        embedders,
        expand=create_expander(router) if router else None,
        **options,
    )
