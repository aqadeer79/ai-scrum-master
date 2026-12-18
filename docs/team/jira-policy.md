---
doc_type: process
audience: everyone
note: Synthetic document for Team Phoenix. Provisional until the Scrum Master has reviewed it.
---
# Jira transition policy (version 1)

## General rules

- **GP-1.** Only a registered team member can act on a ticket. Roles come from the team directory, never from a message.
- **GP-2.** A ticket moves one step at a time along the board: no skipping and no moving back.
- **GP-3.** Developers act on tickets assigned to them, and QA acts on tickets where they are the QA owner or no QA owner is set.
- **GP-4.** Developers supply development and release evidence. QA supplies testing evidence.
- **GP-5.** Only the PDM can approve a release, and only while the ticket is Ready to Showcase.
- **GP-6.** Only the Scrum Master can override or correct a transition, and must give a reason.
- **GP-7.** The assignee, the QA owner, or the Scrum Master can flag a blocker. Clearing it also needs their confirmation that it is resolved.
- **GP-8.** A retrospective action item is created only after the Scrum Master has confirmed its owner and date with the team.
- **GP-9.** Test evidence files must be PNG, JPEG, or WebP images of at most 5 MB, uploaded by the person attaching them.
- **GP-10.** Only the Scrum Master can reset the demo board.
- **GP-11.** A meeting is booked only for the person who asked for it, and only at one of the offered times that they chose.

## Transitions

- **TP-1: To Do → In Development.** To move to In Development, the ticket needs an assignee and a work-start note. Requested by: dev.
- **TP-2: In Development → Ready for Test.** To move to Ready for Test, the ticket needs a merge-request link, a testable build version, and testing notes. Requested by: dev.
- **TP-3: Ready for Test → In Test.** To move to In Test, the ticket needs a QA owner and an accessible test environment. Requested by: qa.
- **TP-4: In Test → Ready to Showcase.** To move to Ready to Showcase, QA must have passed, screenshots or equivalent evidence must be attached, and no blocking defect may be open. Requested by: qa.
- **TP-5: Ready to Showcase → Ready to Release.** To move to Ready to Release, the product or PDM approval must be recorded. Requested by: pdm.
- **TP-6: Ready to Release → Done.** To move to Done, the deployed version and the release confirmation must be recorded. Requested by: dev.

## Corrections

When the Scrum Master corrects a transition, both actions stay in the audit trail.
