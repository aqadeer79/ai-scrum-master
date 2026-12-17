"""Logging setup."""

import logging

from scrum_master.security.redaction import RedactingFormatter


def configure_logging(level: int = logging.INFO) -> None:
    """Replace the root handlers so that every log line goes through redaction."""
    handler = logging.StreamHandler()
    handler.setFormatter(RedactingFormatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
    logging.basicConfig(level=level, handlers=[handler], force=True)
