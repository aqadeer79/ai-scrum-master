---
doc_type: resolved_blocker
audience: everyone
sprint_id: sprint-13
sprint: Sprint 13
as_of: '2026-12-13'
blocker:
  issue_key: SCRUM-78
  description: Deployments to staging fail because the disk is full
  impact: QA cannot test new builds
  dependency: The staging server
  resolution: Deleted old database backups and moved the nightly backup to object storage.
note: Synthetic document for Team Phoenix.
---
# Resolved blocker

Deployments to staging fail because the disk is full. Impact: QA cannot test new builds. Dependency: The staging server.

How it was resolved: Deleted old database backups and moved the nightly backup to object storage.
