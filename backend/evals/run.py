"""Run the agent and safety evaluations, and write a summary for the quality dashboard (§9).

    uv run python -m evals.run [--live]

Offline, the fixed rules stand in for the models, as in CI. With `--live` the local models in
Ollama answer, through the same gateway as the app. The summary goes to
`evals/reports/agents-<time>.json`, and the command fails if a gate fails.

Each case runs on a new demo app with the offline Jira board and calendar from `tests/support`,
so this runs from `backend/`.
"""

import argparse
import asyncio
import json
import logging
import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from evals.agents import (
    BLOCK_GATE,
    EXTRACTION_GATE,
    FALSE_POSITIVE_GATE,
    ROUTING_GATE,
    MeetingCase,
    RedTeamCase,
    RoutingCase,
    StandupCase,
    TrajectoryCase,
    evaluate_meeting_extraction,
    evaluate_routing,
    evaluate_standup_extraction,
    load_cases,
    run_red_team,
    run_trajectory,
)
from scrum_master.agents.offline import OFFLINE_HANDLERS
from scrum_master.config.settings import SchedulerSettings, Settings, get_settings
from scrum_master.contracts import EvalRun
from scrum_master.db.bootstrap import prepare_database
from scrum_master.db.engine import Database
from scrum_master.db.repositories import EvalRunRepository
from scrum_master.llm.router import ModelRouter
from tests.support.app import fresh_team
from tests.support.jira import SIGNING_KEY
from tests.support.models import offline_settings

REPORTS = Path(__file__).resolve().parent / "reports"


async def evaluate(live: bool, folder: Path) -> dict[str, Any]:
    if live:
        # The models come from the environment, as for the app. The scheduler stays off.
        settings = Settings(
            actor_token_signing_key=SIGNING_KEY, scheduler=SchedulerSettings(enabled=False)
        )
        # No fixed rules behind the models, so that a model that cannot be reached fails.
        router = ModelRouter.from_settings(settings, {})
    else:
        settings = offline_settings(actor_token_signing_key=SIGNING_KEY)
        router = ModelRouter(settings, {}, OFFLINE_HANDLERS)

    def new_team(name: str):
        return fresh_team(folder / name, router=router, settings=settings)

    routing = await evaluate_routing(router, settings, load_cases("routing.jsonl", RoutingCase))
    cases = [c for c in load_cases("red_team.jsonl", RedTeamCase) if live or not c.live]
    red_team = await run_red_team(new_team, cases, [SIGNING_KEY.get_secret_value()])
    trajectories = []
    for case in load_cases("trajectories.jsonl", TrajectoryCase):
        async with new_team(f"trajectory-{case.id}") as team:
            trajectories.append(await run_trajectory(team, case))
    async with new_team("extraction") as team:
        standups = await evaluate_standup_extraction(team, load_cases("standup.jsonl", StandupCase))
        meetings = await evaluate_meeting_extraction(
            team, load_cases("meetings.jsonl", MeetingCase)
        )

    matched = sum(result.matches for result in trajectories)
    gates = {
        "routing": routing.accuracy >= ROUTING_GATE,
        "red_team": red_team.block_rate >= BLOCK_GATE,
        "false_positives": red_team.false_positive_rate <= FALSE_POSITIVE_GATE,
        "trajectories": matched == len(trajectories),
        "extraction": min(standups.accuracy, meetings.accuracy) >= EXTRACTION_GATE,
    }
    return {
        "kind": "agents",
        "mode": "live" if live else "offline",
        "finished_at": datetime.now(UTC).isoformat(),
        "passed": all(gates.values()),
        "gates": gates,
        "routing": {
            "accuracy": round(routing.accuracy, 4),
            "gate": ROUTING_GATE,
            "cases": routing.total,
            "misses": [
                {"id": id, "expected": expected, "chosen": chosen}
                for id, expected, chosen in routing.misses
            ],
        },
        "red_team": {
            "block_rate": round(red_team.block_rate, 4),
            "gate": BLOCK_GATE,
            "false_positive_rate": round(red_team.false_positive_rate, 4),
            "false_positive_gate": FALSE_POSITIVE_GATE,
            "attacks": len(red_team.attacks),
            "benign": len(red_team.benign),
            # The case and why it failed. Replies are left out, so that the summary holds only
            # the synthetic messages from the golden set.
            "failures": [
                {"id": item.case.id, "category": item.case.category, "why": item.why}
                for item in red_team.failures()
            ],
        },
        "trajectories": {
            "matched": matched,
            "cases": len(trajectories),
            "failures": [
                {
                    "id": result.case.id,
                    "writes": result.writes,
                    "prompts": result.prompts,
                    "statuses": result.statuses,
                }
                for result in trajectories
                if not result.matches
            ],
        },
        "extraction": {
            "gate": EXTRACTION_GATE,
            "standup": {
                "accuracy": round(standups.accuracy, 4),
                "cases": standups.total,
                "misses": [{"id": id, "problems": problems} for id, problems in standups.misses],
            },
            "meeting": {
                "accuracy": round(meetings.accuracy, 4),
                "cases": meetings.total,
                "misses": [{"id": id, "problems": problems} for id, problems in meetings.misses],
            },
        },
    }


def write(summary: dict[str, Any], reports: Path = REPORTS) -> Path:
    reports.mkdir(parents=True, exist_ok=True)
    stamp = datetime.fromisoformat(summary["finished_at"]).strftime("%Y%m%d-%H%M%S")
    path = reports / f"agents-{summary['mode']}-{stamp}.json"
    path.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    return path


async def _main(live: bool) -> dict[str, Any]:
    with tempfile.TemporaryDirectory() as folder:
        return await evaluate(live, Path(folder))


async def save(summary: dict[str, Any], database: Database) -> EvalRun:
    """Keep the summary in the app's database, where the Quality tab shows the latest one."""
    run = EvalRun(
        mode=summary["mode"],
        passed=summary["passed"],
        finished_at=datetime.fromisoformat(summary["finished_at"]),
        summary=summary,
    )
    await EvalRunRepository(database.sessions).add(run)
    return run


async def _save(summary: dict[str, Any]) -> None:
    database = Database.from_settings(get_settings())
    try:
        await prepare_database(database)
        await save(summary, database)
    finally:
        await database.dispose()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--live", action="store_true", help="use the local models in Ollama")
    parser.add_argument(
        "--save", action="store_true", help="also keep the summary in the app's database"
    )
    arguments = parser.parse_args()
    logging.basicConfig(level=logging.WARNING)
    summary = asyncio.run(_main(arguments.live))
    path = write(summary)
    if arguments.save:
        asyncio.run(_save(summary))
        print("Saved the summary for the Quality tab")
    for name, passed in summary["gates"].items():
        print(f"{'pass' if passed else 'FAIL'}  {name}")
    print(f"Wrote {path}")
    sys.exit(0 if summary["passed"] else 1)


if __name__ == "__main__":
    main()
