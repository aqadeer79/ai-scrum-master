"""Jira's webhook (U10). Jira signs each delivery with a shared secret; anything unsigned or
signed wrongly is refused before its body is read. A delivery sent again changes nothing.

The payload is only a hint that something changed. Nothing in it is shown, stored, or given to a
model: the board and the knowledge base read Jira again through their own tools."""

import hashlib
import hmac
import json
import logging
import re

from scrum_master.contracts import WebhookReceipt
from scrum_master.db.repositories import WebhookEventRepository

logger = logging.getLogger(__name__)

SIGNATURE_HEADER = "x-hub-signature"
DELIVERY_HEADER = "x-atlassian-webhook-identifier"
_ISSUE_KEY = re.compile(r"^[A-Z][A-Z0-9]+-\d+$")


class WebhookRefused(Exception):
    """Not from Jira, or not readable. Says nothing about why, beyond the status."""


class JiraWebhooks:
    def __init__(
        self,
        secret: str | None,
        events: WebhookEventRepository,
        on_change,  # Called with the issue key, or None, after a new delivery.
    ) -> None:
        self._secret = secret.encode() if secret else None
        self._events = events
        self._on_change = on_change

    @property
    def configured(self) -> bool:
        return self._secret is not None

    def verify(self, body: bytes, signature: str | None) -> None:
        if self._secret is None or not signature:
            raise WebhookRefused("unsigned")
        expected = "sha256=" + hmac.new(self._secret, body, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected, signature.strip()):
            raise WebhookRefused("bad signature")

    async def receive(
        self, body: bytes, signature: str | None, delivery_id: str | None
    ) -> WebhookReceipt:
        self.verify(body, signature)
        try:
            payload = json.loads(body)
        except ValueError:
            raise WebhookRefused("not JSON") from None
        issue = payload.get("issue") if isinstance(payload, dict) else None
        key = issue.get("key") if isinstance(issue, dict) else None
        key = key if isinstance(key, str) and _ISSUE_KEY.match(key) else None
        event_id = (delivery_id or "").strip()[:100] or hashlib.sha256(body).hexdigest()
        if not await self._events.first_time(event_id):
            return WebhookReceipt(accepted=True, duplicate=True, issue_key=key)
        self._on_change(key)
        return WebhookReceipt(accepted=True, issue_key=key)


class KnowledgeRefresh:
    """Sync the knowledge base after Jira changes. Changes that arrive together lead to one sync,
    plus one more if a change came in while it ran."""

    def __init__(self, sync) -> None:  # The knowledge base's sync().
        self._sync = sync
        self._running = False
        self._again = False

    async def request(self) -> None:
        if self._running:
            self._again = True
            return
        self._running = True
        try:
            while True:
                self._again = False
                try:
                    await self._sync()
                except Exception as error:  # The nightly sync tries again.
                    logger.warning(
                        "The knowledge base was not synced after a Jira change: %s", error
                    )
                if not self._again:
                    break
        finally:
            self._running = False
