# Jira MCP tools

Generated from the server. Regenerate with `uv run python -m scrum_master.jira_mcp.docs`.

Every write needs a signed actor token and an `idempotency_key`. The token travels in the request
metadata (`scrum-master/actor-token`) or the `X-Actor-Token` header, never in the arguments. The
server looks up the person's role itself, checks policy, audits the request, and then calls Jira.

Resources: `policy://jira/transitions` and `sprint://{sprint_id}/snapshot`.

| Tool | Kind | Arguments | What it does | Used by |
|---|---|---|---|---|
| `get_active_sprint` | Read | — | Get the sprint that is running now. | standup, retro, sprint intelligence, knowledge |
| `list_sprints` | Read | `state` (optional), `limit` (optional) | List sprints, newest first. | sprint intelligence |
| `get_sprint_issues` | Read | `sprint_id` | List every ticket in a sprint. | standup, sprint intelligence |
| `get_sprint_scope_changes` | Read | `sprint_id` | Get what was committed on the sprint's first day, and what was added or removed later. | sprint intelligence |
| `get_my_assigned_issues` | Read | `sprint_id` | List the sprint's tickets that the signed-in person is assigned to or is testing. | standup |
| `get_issue` | Read | `issue_key` | Get one ticket with its evidence, blocker, and blocking defects. | standup, knowledge, correction |
| `list_available_transitions` | Read | `issue_key` | List the moves Jira offers now. Policy may still refuse one of them. | standup |
| `explain_transition_policy` | Read | `issue_key`, `target_status` | Show who can make a move, what evidence it needs, and what is still missing. | standup, knowledge |
| `get_issue_comments` | Read | `issue_key` | List a ticket's comments, oldest first. | standup, knowledge |
| `get_issue_changelog` | Read | `issue_key` | List changes to a ticket's status, sprint, points, assignee, and flag, oldest first. | sprint intelligence, correction |
| `search_issues_jql` | Read | `jql`, `limit` (optional) | Search the project with a small subset of JQL, such as: type = Defect AND status != Done. | standup, sprint intelligence, knowledge |
| `list_issue_attachments` | Read | `issue_key` | List a ticket's attachments, without their content. | standup |
| `get_attachment` | Read | `issue_key`, `attachment_id` | Get an image attached to a ticket. Other file types and large files are refused. | standup |
| `lookup_user` | Read | `query` | Find a Jira user by name. Returns the account ID and display name only. | retro |
| `update_evidence_fields` | Write | `issue_key`, `evidence`, `idempotency_key` | Record evidence, such as a merge request link, build version, or QA result. | standup |
| `attach_evidence` | Write | `issue_key`, `file_ref`, `idempotency_key` | Attach an uploaded test screenshot and count it as QA evidence. | standup |
| `request_transition` | Write | `issue_key`, `target_status`, `idempotency_key`, `evidence` (optional) | Move a ticket to its next status if the requester's role and the evidence allow it. | standup, approval |
| `flag_blocker` | Write | `issue_key`, `description`, `impact`, `dependency`, `desired_owner`, `idempotency_key` | Flag a ticket as blocked and comment on it. The status does not change. | standup |
| `clear_blocker` | Write | `issue_key`, `resolution_note`, `confirmation_id`, `idempotency_key` | Clear a ticket's blocker flag after someone working on it confirms it is resolved. | standup |
| `add_comment` | Write | `issue_key`, `body`, `idempotency_key` | Add a comment. Credentials and email addresses are removed from it first. | standup |
| `record_pdm_approval` | Write | `issue_key`, `approval_id`, `idempotency_key` | Record the PDM's approval, which Ready to Release needs. Each approval works once. | approval |
| `create_action_item` | Write | `summary`, `owner_account_id`, `due_date`, `retro_id`, `confirmation_id`, `idempotency_key` | Create a retrospective action item that the team has confirmed. | retro |
| `override_transition` | Write | `issue_key`, `target_status`, `reason`, `idempotency_key`, `corrects_action_id` (optional) | Let the Scrum Master correct a status, skipping the evidence gates. | correction |
| `reset_synthetic_board` | Demo | `idempotency_key` | Put the demo board back to its starting state. The audit trail is kept. | demo |
