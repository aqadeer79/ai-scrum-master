# Jira transition policy (version 1)

Synthetic document for Team Phoenix. Provisional until the Scrum Master has reviewed it.

- **TP-1: To Do → In Development.** To move to In Development, the ticket needs an assignee and a work-start note. Requested by: dev.
- **TP-2: In Development → Ready for Test.** To move to Ready for Test, the ticket needs a merge-request link, a testable build version, and testing notes. Requested by: dev.
- **TP-3: Ready for Test → In Test.** To move to In Test, the ticket needs a QA owner and an accessible test environment. Requested by: qa.
- **TP-4: In Test → Ready to Showcase.** To move to Ready to Showcase, QA must have passed, screenshots or equivalent evidence must be attached, and no blocking defect may be open. Requested by: qa.
- **TP-5: Ready to Showcase → Ready to Release.** To move to Ready to Release, the product or PDM approval must be recorded. Requested by: pdm.
- **TP-6: Ready to Release → Done.** To move to Done, the deployed version and the release confirmation must be recorded. Requested by: dev.

The Scrum Master can override or correct any transition. Both actions stay in the audit trail.
