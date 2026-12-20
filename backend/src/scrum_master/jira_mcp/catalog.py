"""Which Jira tools exist, and who may use which (§3.10).

The server refuses a write from a consumer that does not have the tool, so the lists hold even
if an agent is misconfigured.
"""

from scrum_master.security.actor_token import Consumer

ACTOR_META_KEY = "scrum-master/actor-token"
ACTOR_HEADER = "X-Actor-Token"

# In the order of the plan's catalog.
READ_TOOLS = (
    "get_active_sprint",
    "list_sprints",
    "get_sprint_issues",
    "get_sprint_scope_changes",
    "get_my_assigned_issues",
    "get_issue",
    "list_available_transitions",
    "explain_transition_policy",
    "get_issue_comments",
    "get_issue_changelog",
    "search_issues_jql",
    "list_issue_attachments",
    "get_attachment",
    "lookup_user",
)
WRITE_TOOLS = (
    "update_evidence_fields",
    "attach_evidence",
    "request_transition",
    "flag_blocker",
    "clear_blocker",
    "add_comment",
    "record_pdm_approval",
    "create_action_item",
    "override_transition",
)
# Offered only with the offline board.
DEMO_TOOLS = ("reset_synthetic_board",)

CONSUMER_TOOLS: dict[Consumer, frozenset[str]] = {
    Consumer.STANDUP: frozenset(
        {
            "get_active_sprint",
            "get_sprint_issues",
            "get_my_assigned_issues",
            "get_issue",
            "list_available_transitions",
            "explain_transition_policy",
            "get_issue_comments",
            "search_issues_jql",
            "list_issue_attachments",
            "get_attachment",
            "update_evidence_fields",
            "attach_evidence",
            "request_transition",
            "flag_blocker",
            "clear_blocker",
            "add_comment",
        }
    ),
    Consumer.RETRO: frozenset({"get_active_sprint", "lookup_user", "create_action_item"}),
    Consumer.SPRINT_INTELLIGENCE: frozenset(
        {
            "get_active_sprint",
            "list_sprints",
            "get_sprint_issues",
            "get_sprint_scope_changes",
            "get_issue_changelog",
            "search_issues_jql",
        }
    ),
    Consumer.KNOWLEDGE: frozenset(
        {
            "get_active_sprint",
            "get_issue",
            "explain_transition_policy",
            "get_issue_comments",
            "search_issues_jql",
        }
    ),
    Consumer.APPROVAL: frozenset({"request_transition", "record_pdm_approval"}),
    Consumer.CORRECTION: frozenset({"get_issue", "get_issue_changelog", "override_transition"}),
    Consumer.DEMO: frozenset(DEMO_TOOLS),
}
