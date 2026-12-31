"""Manage the knowledge base: `uv run python -m scrum_master.rag.manage --help`.

To change the embedding model or the chunking without risk, build a second collection, check it
with `uv run python -m evals.ragas_report --collection kb_v2`, and then swap it in.
"""

import argparse
import asyncio

from scrum_master.application import create_knowledge_base
from scrum_master.config.settings import Settings, get_settings
from scrum_master.contracts import KnowledgeSyncReport
from scrum_master.db.bootstrap import prepare_database
from scrum_master.db.engine import Database
from scrum_master.jira_mcp.client import JiraTools
from scrum_master.llm.embeddings import EmbeddingError, create_embedders
from scrum_master.observability.logs import configure_logging
from scrum_master.rag.gate import GateReport
from scrum_master.rag.knowledge_base import KnowledgeBase, KnowledgeError
from scrum_master.rag.store import KnowledgeStore
from scrum_master.security.actor_token import ActorTokens, Consumer


async def run(
    command: str,
    name: str | None,
    settings: Settings,
    database: Database,
    jira: JiraTools | None = None,
) -> str:
    base = create_knowledge_base(settings, database, create_embedders(settings), jira=jira)
    if command == "status":
        return await _status(KnowledgeStore(database.sessions))
    if command == "drop":
        await base.drop(name)
        return f"Dropped {name}."
    return _describe(await _change(base, command, name))


async def _change(base: KnowledgeBase, command: str, name: str | None) -> KnowledgeSyncReport:
    if command == "build":
        return await base.build()
    if command == "swap":
        return await base.swap(name)
    return await base.sync()


async def _status(store: KnowledgeStore) -> str:
    live, lines = await store.live(), []
    for name in await store.names():
        collection = await store.get(name)
        documents = len(await store.documents(name))
        report = GateReport.model_validate(collection.gate) if collection.gate else None
        if report is None:
            quality = "not checked"
        elif report.content_hash != collection.content_hash:
            quality = "changed since its quality check"
        else:
            quality = "passed" if report.passed else f"failed: {'; '.join(report.problems)}"
        place = "live" if live and live.name == name else "not live"
        lines.append(
            f"{name}: {place}, {documents} documents, {collection.embedding_model}, {quality}"
        )
    return "\n".join(lines) or "There is no collection yet. Run: sync"


def _describe(report: KnowledgeSyncReport) -> str:
    lines = [
        f"{report.collection} ({report.embedding_model}): {len(report.added)} added, "
        f"{len(report.updated)} updated, {len(report.removed)} removed, "
        f"{report.unchanged} unchanged"
    ]
    lines += [f"Rejected {item.name}: {item.reason}" for item in report.rejected]
    lines += [f"Unavailable: {name}" for name in report.unavailable]
    return "\n".join(lines)


async def _main(arguments: argparse.Namespace) -> str:
    settings = get_settings()
    key = settings.actor_token_signing_key
    if key is None:
        raise SystemExit("Set ACTOR_TOKEN_SIGNING_KEY. Create one with: openssl rand -hex 32")
    jira = JiraTools(settings.jira_mcp_url, ActorTokens(key), Consumer.SPRINT_INTELLIGENCE)
    database = Database.from_settings(settings)
    try:
        await prepare_database(database)
        return await run(
            arguments.command, getattr(arguments, "collection", None), settings, database, jira
        )
    except (KnowledgeError, EmbeddingError) as error:
        raise SystemExit(f"Nothing changed: {error}.") from error
    finally:
        await database.dispose()


def main() -> None:
    configure_logging()
    parser = argparse.ArgumentParser(description="Manage the team's knowledge base.")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("status", help="list the collections")
    commands.add_parser("sync", help="index what changed in the sources")
    commands.add_parser("build", help="build a new collection beside the live one")
    for command, text in (
        ("swap", "send questions to a collection that passed the quality gate"),
        ("drop", "delete a collection that is not live"),
    ):
        commands.add_parser(command, help=text).add_argument("collection")
    print(asyncio.run(_main(parser.parse_args())))


if __name__ == "__main__":
    main()
