"""Start the web API: `uv run python -m scrum_master.api.server`."""

import asyncio
from contextlib import suppress

import uvicorn

from scrum_master.api.app import create_api
from scrum_master.application import create_application
from scrum_master.config.settings import Settings, get_settings
from scrum_master.db.bootstrap import prepare_database
from scrum_master.db.engine import Database
from scrum_master.observability.logs import configure_logging


async def serve(settings: Settings) -> None:
    if settings.actor_token_signing_key is None:
        raise SystemExit("Set ACTOR_TOKEN_SIGNING_KEY. Create one with: openssl rand -hex 32")
    database = Database.from_settings(settings)
    try:
        await prepare_database(database)
        config = uvicorn.Config(
            create_api(create_application(settings, database)),
            settings.api_host,
            settings.api_port,
            log_config=None,
            timeout_graceful_shutdown=3,  # Open streams never end by themselves.
        )
        await uvicorn.Server(config).serve()
    finally:
        await database.dispose()


def main() -> None:
    configure_logging()
    with suppress(KeyboardInterrupt):  # Ctrl+C is the normal way to stop it.
        asyncio.run(serve(get_settings()))


if __name__ == "__main__":
    main()
