"""Engines and sessions."""

from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from scrum_master.config.settings import Settings
from scrum_master.db.models import Base, RetroBase

SessionFactory = async_sessionmaker[AsyncSession]


class Database:
    """The main database and the separate retro token database."""

    def __init__(self, url: str, retro_url: str) -> None:
        # Hidden parameters keep user content out of SQLAlchemy errors and logs.
        self.engine: AsyncEngine = create_async_engine(url, hide_parameters=True)
        self.retro_engine: AsyncEngine = create_async_engine(retro_url, hide_parameters=True)
        self.sessions: SessionFactory = async_sessionmaker(self.engine, expire_on_commit=False)
        self.retro_sessions: SessionFactory = async_sessionmaker(
            self.retro_engine, expire_on_commit=False
        )

    @classmethod
    def from_settings(cls, settings: Settings) -> "Database":
        return cls(
            settings.database_url.get_secret_value(),
            settings.retro_database_url.get_secret_value(),
        )

    async def create_tables(self) -> None:
        async with self.engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        async with self.retro_engine.begin() as connection:
            await connection.run_sync(RetroBase.metadata.create_all)

    async def dispose(self) -> None:
        await self.engine.dispose()
        await self.retro_engine.dispose()
