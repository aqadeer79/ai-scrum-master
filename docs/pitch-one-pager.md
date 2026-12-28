# AI Scrum Master: pitch one-pager

## The problem

Scrum Masters spend hours each week on routine administration: chasing stand-up updates, moving Jira tickets, finding meeting times, writing up retrospectives, and compiling sprint reports. That time is not spent on coaching, removing blockers, or managing delivery risk.

## What it does

One assistant works in the team's channels and takes on that routine work:

- **Stand-ups:** opens them on schedule, asks follow-up questions, and turns free-form updates into structured records per ticket.
- **Jira:** moves a ticket only when its evidence is complete, refuses otherwise with the policy clause, and records every change.
- **Blockers:** flags them, tells the owner, and recalls how the team fixed similar ones.
- **Meetings:** offers times when everyone is free, and books one invite with a Meet link in one click.
- **Process questions:** answers from the team's own documents, with sources, and only from what the asker's role may see.
- **Retrospectives:** collects anonymous feedback, finds themes on a local model, and creates the action items the team confirms.
- **Sprint reports:** velocity, commitment and spillover, defects, and workload, in seconds, without judging people.

The Scrum Master keeps the judgment work: approvals, overrides, and anything about people.

## Why a client can trust it

- **The AI proposes; the rules decide.** Every Jira write goes through role and evidence gates in code, with a full audit trail and a human override. There are no delete tools.
- **Private by design.** Retrospective feedback cannot be traced to its author, by anyone. Calendars are read as free or busy only. Personal data is removed before any model sees it.
- **Built to be attacked.** Role claims, instructions hidden in messages or tickets, abuse, ranking people, and predicting delivery are refused before a model acts.
- **Keeps working.** If the cloud model is unavailable, a local model answers; if that is unavailable too, fixed rules do.
- **Measurable.** A quality dashboard shows the cost per stand-up and per sprint, cache hits, ratings, blocked messages, and answers flagged for review.

## Evidence so far (proof of concept, synthetic data)

Measured on the golden sets in `backend/tests/golden/`, with `gemma4:12b` as the local model:

- **Red team:** all 44 curated attacks, in eleven categories, are stopped in CI, and none of 44 ordinary messages is refused. With the local models, every attack was stopped once a code rail for abuse was added, and no ordinary message was refused.
- **Routing:** passed its 0.95 gate. All nine critical paths ran exactly as expected, with the right Jira writes and questions to people.
- **Knowledge answers:** all passed their gates in the latest full run: Recall@3 0.97, context recall 1.00, faithfulness 0.96 (gate 0.85), and answer relevancy 0.82 (gate 0.80).
- **Bias and toxicity:** DeepEval found none in the replies.
- **Every gate runs in CI** on every change, without credentials or models.

**Not yet proven:** the time saved, and use with a real Jira site, Gemini, or Google Calendar. The 20–30% reduction in routine administration is a target to measure in a pilot, not a result.

## Deployment options

- **Local or private cloud:** everything, models included, runs on the client's machines with Gemma models in Ollama.
- **Managed models:** Gemini through the same gateway, with per-run token caps and a budget alert.
- **Their tools:** Jira Cloud through the policy-enforcing Jira server; Google Calendar today, and Microsoft 365 could sit behind the same calendar interface; workflow names and evidence gates as configuration.

## The pilot

Four to six weeks with one client Scrum team:

1. About a week to connect their Jira and calendar, and tune the evidence gates with their Scrum Master.
2. One sprint in shadow mode, with a baseline: the Scrum Master logs weekly hours per activity (stand-ups, ticket administration, scheduling, retrospectives, reporting).
3. One sprint in governed mode, measuring the same hours again.
4. A report on the reduction per activity, with the assistant's error and override rates and the team's satisfaction.

## The ask

Approval to take the AI Scrum Master to one client team for a 4–6 week pilot, to measure the 20–30%.
