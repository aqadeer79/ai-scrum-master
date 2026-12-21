"""Work that runs on its own (U10).

- `service`: opens the stand-up, the retrospective and the report at each team's local time,
  syncs the knowledge base nightly, and raises an alert when a run fails.
- `team_settings`: the Scrum Master's changes to those times, audited and kept.
- `webhooks`: Jira's signed webhook, which refreshes the board and the knowledge base.
"""
