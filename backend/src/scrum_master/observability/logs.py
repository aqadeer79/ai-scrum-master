"""Logging setup."""

import logging

from scrum_master.security.redaction import RedactingFormatter

# Database drivers log the values they write at debug level, which would put retrospective
# feedback in the logs next to the time someone asked for a token (R14). Keep them quiet.
QUIET_LOGGERS = ("aiosqlite", "sqlalchemy.engine", "psycopg")


def configure_logging(level: int = logging.INFO) -> None:
    """Replace the root handlers so that every log line goes through redaction."""
    handler = logging.StreamHandler()
    handler.setFormatter(RedactingFormatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
    logging.basicConfig(level=level, handlers=[handler], force=True)
    quiet_database_logs()


def quiet_database_logs() -> None:
    for name in QUIET_LOGGERS:
        logging.getLogger(name).setLevel(max(logging.getLogger(name).level, logging.WARNING))
