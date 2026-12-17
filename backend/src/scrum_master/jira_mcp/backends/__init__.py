"""Interchangeable Jira backends: the offline board and Jira Cloud."""

from collections.abc import Iterable

from scrum_master.contracts import TeamMember
from scrum_master.jira_mcp.backends.base import JiraBackend
from scrum_master.jira_mcp.backends.fake import FakeJiraBackend
from scrum_master.jira_mcp.backends.jira_rest import JiraRestBackend
from scrum_master.jira_mcp.settings import BackendKind, JiraSettings


def create_backend(settings: JiraSettings, members: Iterable[TeamMember]) -> JiraBackend:
    if settings.backend is BackendKind.FAKE:
        return FakeJiraBackend()
    accounts = {m.jira_account_id: m.member_id for m in members if m.jira_account_id}
    return JiraRestBackend(settings, accounts)
