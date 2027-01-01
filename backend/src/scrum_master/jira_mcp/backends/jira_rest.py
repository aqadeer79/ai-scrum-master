"""Jira Cloud through REST API v3 and the Agile API.

Evidence and blocker details are stored as issue properties, so no custom fields have to be
set up. Reads and PUTs are retried. A POST is retried only when Jira certainly did nothing;
otherwise it raises `JiraOutcomeUnknownError`, and each write first checks whether an earlier
attempt with the same key already succeeded.
"""

import asyncio
import random
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping, Sequence
from datetime import UTC, date, datetime
from hashlib import sha256
from pathlib import PurePath
from typing import Any

import httpx
from pydantic import ValidationError

from scrum_master.contracts import (
    Blocker,
    ChangeField,
    IssueKey,
    Sprint,
    SprintState,
    Ticket,
    TicketAttachment,
    TicketChange,
    TicketComment,
    TicketEvidence,
    TicketStatus,
    TicketType,
)
from scrum_master.jira_mcp.backends.base import (
    AvailableTransition,
    JiraAuthError,
    JiraDataError,
    JiraError,
    JiraNotFoundError,
    JiraOutcomeUnknownError,
    JiraPermissionError,
    JiraPerson,
    JiraRequestError,
    JiraUnavailableError,
    JiraUser,
)
from scrum_master.jira_mcp.jql import Clause, JqlField, Query
from scrum_master.jira_mcp.settings import JiraSettings

MAX_ATTEMPTS = 4
MAX_WAIT_SECONDS = 20.0
MAX_ATTACHMENT_BYTES = 10 * 1024 * 1024
PAGE_SIZE = 100
COMMENTS_PER_LOOKUP = 1000  # The most that Jira accepts in one request.
EVIDENCE_PROPERTY = "scrum-master.evidence"
BLOCKER_PROPERTY = "scrum-master.blocker"
IDEMPOTENCY_PROPERTY = "scrum-master.idempotency-key"

_JIRA_TYPES = {TicketType.STORY: "Story", TicketType.TASK: "Task", TicketType.DEFECT: "Bug"}
_CHANGE_FIELDS = {
    "status": ChangeField.STATUS,
    "sprint": ChangeField.SPRINT,
    "story points": ChangeField.STORY_POINTS,
    "story point estimate": ChangeField.STORY_POINTS,
    "assignee": ChangeField.ASSIGNEE,
    "flagged": ChangeField.FLAGGED,
}


class JiraRestBackend:
    def __init__(
        self,
        settings: JiraSettings,
        accounts: Mapping[str, str],
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        """`accounts` maps Jira account IDs to member IDs. Others keep their account ID."""
        if not (settings.site_url and settings.email and settings.api_token and settings.board_id):
            raise ValueError("the cloud backend is not configured")
        self._project = settings.project_key
        self._board_id = settings.board_id
        self._team_id = settings.team_id
        self.use_accounts(accounts)
        self._jira_status = {s: settings.status_names.get(s, s.value) for s in TicketStatus}
        self._status = {name.casefold(): s for s, name in self._jira_status.items()}
        self._sleep = sleep
        self._field_ids: dict[str, str] | None = None
        self._client = httpx.AsyncClient(
            base_url=settings.site_url,
            auth=(settings.email, settings.api_token.get_secret_value()),
            headers={"Accept": "application/json"},
            timeout=httpx.Timeout(10.0),
            transport=transport,
        )

    def use_accounts(self, accounts: Mapping[str, str]) -> None:
        self._members = dict(accounts)
        self._accounts = {member: account for account, member in accounts.items()}

    async def aclose(self) -> None:
        await self._client.aclose()

    # Reads

    async def list_sprints(
        self, states: Sequence[SprintState] = tuple(SprintState), limit: int = 20
    ) -> list[Sprint]:
        path = f"/rest/agile/1.0/board/{self._board_id}/sprint"
        params = {"state": ",".join(states)}
        # A future sprint may have no dates yet, so there is nothing to report on.
        sprints = [
            self._sprint(item)
            async for item in self._pages(path, "values", params)
            if item.get("startDate") and item.get("endDate")
        ]
        return sorted(sprints, key=lambda sprint: sprint.start_date, reverse=True)[:limit]

    async def get_sprint_issues(self, sprint_id: str) -> list[Ticket]:
        if not sprint_id.isdecimal():
            raise JiraNotFoundError(f"no sprint {sprint_id}")
        return await self._search(f"sprint = {sprint_id}", limit=None)

    async def get_issue(self, issue_key: IssueKey) -> Ticket:
        fields = await self._fields()
        params = {
            "fields": ",".join(self._issue_fields(fields)),
            "properties": f"{EVIDENCE_PROPERTY},{BLOCKER_PROPERTY}",
        }
        issue = await self._json("GET", self._issue_path(issue_key), params=params)
        return self._ticket(issue, fields)

    async def search(self, query: Query, limit: int = 50) -> list[Ticket]:
        return await self._search(
            " AND ".join(self._render(clause) for clause in query.clauses), limit
        )

    async def list_transitions(self, issue_key: IssueKey) -> list[AvailableTransition]:
        found = await self._json("GET", f"{self._issue_path(issue_key)}/transitions")
        return [
            AvailableTransition(transition_id=item["id"], to_status=status)
            for item in found["transitions"]
            if (status := self._status.get(item["to"]["name"].casefold()))
        ]

    async def get_comments(self, issue_key: IssueKey) -> list[TicketComment]:
        return [self._comment(issue_key, item) async for item in self._raw_comments(issue_key)]

    async def get_changelog(self, issue_key: IssueKey) -> list[TicketChange]:
        changes = []
        path = f"{self._issue_path(issue_key)}/changelog"
        async for entry in self._pages(path, "values"):
            for item in entry["items"]:
                field = _CHANGE_FIELDS.get(item["field"].casefold())
                if field is None:
                    continue
                before, after = self._change_values(field, item)
                changes.append(
                    TicketChange(
                        issue_key=issue_key,
                        changed_at=_timestamp(entry["created"]),
                        changed_by=self._member(entry.get("author")),
                        field=field,
                        before=before,
                        after=after,
                    )
                )
        return sorted(changes, key=lambda change: change.changed_at)

    async def list_attachments(self, issue_key: IssueKey) -> list[TicketAttachment]:
        issue = await self._json(
            "GET", self._issue_path(issue_key), params={"fields": "attachment"}
        )
        return [self._attachment(issue_key, item) for item in issue["fields"]["attachment"]]

    async def read_attachment(self, attachment_id: str) -> bytes:
        if not attachment_id.isdecimal():
            raise JiraNotFoundError(f"no attachment {attachment_id}")
        details = await self._json("GET", f"/rest/api/3/attachment/{attachment_id}")
        if details["size"] > MAX_ATTACHMENT_BYTES:
            raise JiraRequestError("the attachment is larger than 10 MB")
        path = f"/rest/api/3/attachment/content/{attachment_id}"
        return (await self._request("GET", path, params={"redirect": "false"})).content

    async def list_people(self) -> list[JiraPerson]:
        """Everyone who can be assigned tickets in the project, without apps and agents."""
        users = await self._json(
            "GET",
            "/rest/api/3/user/assignable/search",
            params={"project": self._project, "maxResults": 1000},
        )
        return [
            JiraPerson(
                account_id=user["accountId"],
                display_name=user["displayName"],
                email=user.get("emailAddress") or None,
            )
            for user in users
            if user.get("active", True) and user.get("accountType", "atlassian") == "atlassian"
        ]

    async def project_lead(self) -> str | None:
        project = await self._json("GET", f"/rest/api/3/project/{self._project}")
        return (project.get("lead") or {}).get("accountId")

    async def find_users(self, text: str) -> list[JiraUser]:
        users = await self._json(
            "GET",
            "/rest/api/3/user/assignable/search",
            params={"project": self._project, "query": text, "maxResults": 20},
        )
        return [
            JiraUser(account_id=user["accountId"], display_name=user["displayName"])
            for user in users
            if user.get("active", True) and user.get("accountType", "atlassian") == "atlassian"
        ]

    # Writes

    async def transition(
        self, issue_key: IssueKey, to_status: TicketStatus, idempotency_key: str
    ) -> None:
        # The status itself shows whether an earlier attempt worked.
        if (await self.get_issue(issue_key)).status is to_status:
            return
        for item in await self.list_transitions(issue_key):
            if item.to_status is to_status:
                await self._request(
                    "POST",
                    f"{self._issue_path(issue_key)}/transitions",
                    json={"transition": {"id": item.transition_id}},
                )
                return
        raise JiraRequestError(f"{issue_key} cannot move to {to_status} from its current status")

    async def set_evidence(
        self, issue_key: IssueKey, evidence: TicketEvidence, idempotency_key: str
    ) -> None:
        await self._put_property(issue_key, EVIDENCE_PROPERTY, evidence.model_dump(mode="json"))

    async def flag_blocker(
        self, issue_key: IssueKey, blocker: Blocker, idempotency_key: str
    ) -> None:
        details = {"blocker": blocker.model_dump(mode="json"), "resolution": None}
        await self._put_property(issue_key, BLOCKER_PROPERTY, details)
        await self._set_flag(issue_key, [{"value": "Impediment"}])

    async def clear_blocker(
        self, issue_key: IssueKey, resolution: str, idempotency_key: str
    ) -> None:
        ticket = await self.get_issue(issue_key)
        if ticket.blocker is None:
            raise JiraRequestError(f"{issue_key} is not flagged")
        details = {"blocker": ticket.blocker.model_dump(mode="json"), "resolution": resolution}
        await self._put_property(issue_key, BLOCKER_PROPERTY, details)
        await self._set_flag(issue_key, [])

    async def add_comment(
        self, issue_key: IssueKey, text: str, idempotency_key: str
    ) -> TicketComment:
        if existing := await self._find_comment(issue_key, idempotency_key):
            return existing
        created = await self._json(
            "POST",
            f"{self._issue_path(issue_key)}/comment",
            json={
                "body": _to_document(text),
                "properties": [{"key": IDEMPOTENCY_PROPERTY, "value": {"key": idempotency_key}}],
            },
        )
        return self._comment(issue_key, created)

    async def add_attachment(
        self,
        issue_key: IssueKey,
        filename: str,
        media_type: str,
        content: bytes,
        idempotency_key: str,
    ) -> TicketAttachment:
        if len(content) > MAX_ATTACHMENT_BYTES:
            raise JiraRequestError("the attachment is larger than 10 MB")
        # Attachments cannot carry a property, so the key goes in the file name.
        name = PurePath(filename)
        stored_name = f"{name.stem}-{_short_hash(idempotency_key)}{name.suffix}"
        for attachment in await self.list_attachments(issue_key):
            if attachment.filename == stored_name:
                return attachment
        created = await self._json(
            "POST",
            f"{self._issue_path(issue_key)}/attachments",
            files={"file": (stored_name, content, media_type)},
            headers={"X-Atlassian-Token": "no-check"},
        )
        return self._attachment(issue_key, created[0])

    async def create_action_item(
        self, summary: str, owner_account_id: str, due_date: date, idempotency_key: str
    ) -> IssueKey:
        # Jira's search can lag a few seconds behind, so after JiraOutcomeUnknownError wait
        # before trying again, or this check may miss the first attempt.
        label = f"retro-action-{_short_hash(idempotency_key)}"
        if existing := await self._search(f'labels = "{label}"', limit=1):
            return existing[0].issue_key
        created = await self._json(
            "POST",
            "/rest/api/3/issue",
            json={
                "fields": {
                    "project": {"key": self._project},
                    "issuetype": {"name": _JIRA_TYPES[TicketType.TASK]},
                    "summary": summary,
                    "assignee": {"accountId": owner_account_id},
                    "duedate": due_date.isoformat(),
                    "labels": [label],
                }
            },
        )
        return created["key"]

    # Requests

    async def _request(
        self, method: str, path: str, *, read_only: bool = False, **options: Any
    ) -> httpx.Response:
        """Send with bounded retries. Set `read_only` for a POST that only searches."""
        repeatable = read_only or method in ("GET", "PUT")
        for attempt in range(1, MAX_ATTEMPTS + 1):
            wait = min(2.0**attempt, MAX_WAIT_SECONDS) * random.uniform(0.5, 1)  # noqa: S311
            try:
                response = await self._client.request(method, path, **options)
            except httpx.TransportError as error:
                never_sent = isinstance(error, (httpx.ConnectError, httpx.ConnectTimeout))
                if not (repeatable or never_sent):
                    raise JiraOutcomeUnknownError(
                        f"lost contact with Jira during {method} {path}"
                    ) from error
                problem = type(error).__name__
            else:
                if response.status_code != 429 and response.status_code < 500:
                    return self._checked(response, method, path)
                if response.status_code != 429 and not repeatable:
                    raise JiraOutcomeUnknownError(
                        f"Jira returned {response.status_code} for {method} {path}"
                    )
                problem = str(response.status_code)
                wait = _retry_after(response) or wait
            if attempt < MAX_ATTEMPTS:
                await self._sleep(wait)
        raise JiraUnavailableError(f"{method} {path} failed after {MAX_ATTEMPTS} tries: {problem}")

    @staticmethod
    def _checked(response: httpx.Response, method: str, path: str) -> httpx.Response:
        if response.is_success:
            return response
        kinds: dict[int, type[JiraError]] = {
            401: JiraAuthError,
            403: JiraPermissionError,
            404: JiraNotFoundError,
        }
        kind = kinds.get(response.status_code, JiraRequestError)
        raise kind(f"Jira returned {response.status_code} for {method} {path}")

    async def _json(self, method: str, path: str, **options: Any) -> Any:
        response = await self._request(method, path, **options)
        try:
            return response.json()
        except ValueError as error:
            raise JiraDataError(f"Jira did not return JSON for {method} {path}") from error

    async def _pages(
        self, path: str, items: str, params: Mapping[str, Any] | None = None
    ) -> AsyncIterator[dict[str, Any]]:
        start = 0
        while True:
            page = await self._json(
                "GET", path, params={**(params or {}), "startAt": start, "maxResults": PAGE_SIZE}
            )
            for item in page[items]:
                yield item
            start += len(page[items])
            # Some endpoints report `isLast`, others only `total`.
            if not page[items] or page.get("isLast", start >= page.get("total", start + 1)):
                return

    async def _search(self, condition: str, limit: int | None) -> list[Ticket]:
        fields = await self._fields()
        jql = f'project = "{self._project}"'
        if condition:
            jql += f" AND {condition}"
        tickets: list[Ticket] = []
        token = None
        while limit is None or len(tickets) < limit:
            body = {
                "jql": f"{jql} ORDER BY key",
                "fields": self._issue_fields(fields),
                "properties": [EVIDENCE_PROPERTY, BLOCKER_PROPERTY],
                "maxResults": PAGE_SIZE if limit is None else min(PAGE_SIZE, limit - len(tickets)),
            }
            if token:
                body["nextPageToken"] = token
            page = await self._json("POST", "/rest/api/3/search/jql", json=body, read_only=True)
            tickets += [self._ticket(issue, fields) for issue in page["issues"]]
            token = page.get("nextPageToken")
            if not token:
                break
        return tickets

    async def _raw_comments(self, issue_key: IssueKey) -> AsyncIterator[dict[str, Any]]:
        path = f"{self._issue_path(issue_key)}/comment"
        params = {"orderBy": "created"}
        async for item in self._pages(path, "comments", params):
            yield item

    async def _find_comment(
        self, issue_key: IssueKey, idempotency_key: str
    ) -> TicketComment | None:
        """Find the comment an earlier attempt wrote.

        Listing an issue's comments leaves out their properties, so fetch them by ID.
        """
        ids = [int(item["id"]) async for item in self._raw_comments(issue_key)]
        wanted = {"key": IDEMPOTENCY_PROPERTY, "value": {"key": idempotency_key}}
        for start in range(0, len(ids), COMMENTS_PER_LOOKUP):
            page = await self._json(
                "POST",
                "/rest/api/3/comment/list",
                params={"expand": "properties"},
                json={"ids": ids[start : start + COMMENTS_PER_LOOKUP]},
                read_only=True,
            )
            for item in page["values"]:
                if any(
                    {"key": prop["key"], "value": prop["value"]} == wanted
                    for prop in item.get("properties", [])
                ):
                    return self._comment(issue_key, item)
        return None

    async def _put_property(self, issue_key: IssueKey, name: str, value: Any) -> None:
        await self._request("PUT", f"{self._issue_path(issue_key)}/properties/{name}", json=value)

    async def _set_flag(self, issue_key: IssueKey, value: list[dict[str, str]]) -> None:
        flagged = (await self._fields()).get("flagged")
        if flagged is None:
            raise JiraDataError("this Jira site has no Flagged field")
        await self._request("PUT", self._issue_path(issue_key), json={"fields": {flagged: value}})

    async def _fields(self) -> dict[str, str]:
        """IDs of the custom fields, which differ between Jira sites."""
        if self._field_ids is None:
            wanted = {"sprint", "flagged", "story points", "story point estimate"}
            found = await self._json("GET", "/rest/api/3/field")
            self._field_ids = {
                field["name"].casefold(): field["id"]
                for field in found
                if field["name"].casefold() in wanted
            }
        return self._field_ids

    def _issue_path(self, issue_key: IssueKey) -> str:
        if (
            not issue_key.startswith(f"{self._project}-")
            or not issue_key[len(self._project) + 1 :].isdecimal()
        ):
            raise JiraNotFoundError(f"{issue_key} is not in project {self._project}")
        return f"/rest/api/3/issue/{issue_key}"

    # Conversions

    @staticmethod
    def _issue_fields(custom: Mapping[str, str]) -> list[str]:
        standard = "summary description status issuetype assignee issuelinks created duedate"
        return [*standard.split(), *custom.values()]

    def _ticket(self, issue: dict[str, Any], custom: Mapping[str, str]) -> Ticket:
        key, fields = issue["key"], issue["fields"]
        properties = issue.get("properties", {})
        status_name = fields["status"]["name"]
        status = self._status.get(status_name.casefold())
        if status is None:
            raise JiraDataError(f"{key} has status {status_name!r}: set JIRA_STATUS_NAMES")
        points = next(
            (
                fields[custom[name]]
                for name in ("story points", "story point estimate")
                if name in custom and fields.get(custom[name]) is not None
            ),
            None,
        )
        sprints = fields.get(custom.get("sprint", "")) or []
        blocker = properties.get(BLOCKER_PROPERTY) or {}
        blocking = [
            link["inwardIssue"]
            for link in fields.get("issuelinks") or []
            if link["type"]["name"] == "Blocks" and "inwardIssue" in link
        ]
        try:
            return Ticket(
                issue_key=key,
                sprint_id=str(max(sprints, key=lambda s: s["id"])["id"]) if sprints else None,
                type=_ticket_type(fields["issuetype"]["name"]),
                summary=fields["summary"],
                description=_to_text(fields.get("description")),
                status=status,
                assignee_id=self._member(fields.get("assignee")),
                story_points=None if points is None else round(points),
                evidence=TicketEvidence.model_validate(properties.get(EVIDENCE_PROPERTY) or {}),
                blocker=blocker.get("blocker"),
                blocker_resolution=blocker.get("resolution"),
                blocked_by_defects=tuple(
                    item["key"]
                    for item in blocking
                    if _ticket_type(item["fields"]["issuetype"]["name"]) is TicketType.DEFECT
                ),
                blocked_by=tuple(item["key"] for item in blocking if not self._is_done(item)),
                created_at=_timestamp(fields["created"]),
                due_date=fields.get("duedate"),
            )
        except ValidationError as error:
            raise JiraDataError(f"{key} holds data this project cannot read") from error

    def _is_done(self, linked: dict[str, Any]) -> bool:
        """Whether a linked issue is done. It may be in a project with other statuses."""
        status = linked["fields"].get("status") or {}
        name = status.get("name", "").casefold()
        category = (status.get("statusCategory") or {}).get("key")
        return self._status.get(name) is TicketStatus.DONE or (
            name not in self._status and category == "done"
        )

    def _sprint(self, item: dict[str, Any]) -> Sprint:
        return Sprint(
            sprint_id=str(item["id"]),
            team_id=self._team_id,
            name=item["name"],
            state=item["state"],
            start_date=_timestamp(item["startDate"]).date(),
            end_date=_timestamp(item["endDate"]).date(),
            goal=item.get("goal") or "",
        )

    def _comment(self, issue_key: IssueKey, item: dict[str, Any]) -> TicketComment:
        return TicketComment(
            comment_id=item["id"],
            issue_key=issue_key,
            author_id=self._member(item.get("author")),
            author_name=(item.get("author") or {}).get("displayName"),
            text=_to_text(item["body"]),
            created_at=_timestamp(item["created"]),
        )

    @staticmethod
    def _attachment(issue_key: IssueKey, item: dict[str, Any]) -> TicketAttachment:
        return TicketAttachment(
            attachment_id=str(item["id"]),
            issue_key=issue_key,
            filename=item["filename"],
            media_type=item["mimeType"],
            size_bytes=item["size"],
        )

    def _member(self, user: dict[str, Any] | None) -> str | None:
        account = user and user.get("accountId")
        return self._members.get(account, account) if account else None

    def _change_values(
        self, field: ChangeField, item: dict[str, Any]
    ) -> tuple[str | None, str | None]:
        """Jira gives both an ID (`from`) and a label (`fromString`) for each value."""
        if field is ChangeField.SPRINT:
            return item.get("from") or None, item.get("to") or None
        if field is ChangeField.ASSIGNEE:
            before, after = item.get("from"), item.get("to")
            return self._members.get(before, before), self._members.get(after, after)
        before, after = item.get("fromString") or None, item.get("toString") or None
        if field is ChangeField.STATUS:
            before = self._status.get((before or "").casefold(), before)
            after = self._status.get((after or "").casefold(), after)
        return before, after

    def _render(self, clause: Clause) -> str:
        """Turn a parsed clause back into JQL, with every value quoted."""
        values = [self._jql_value(clause.field, value) for value in clause.values]
        if clause.operator in ("in", "not in"):
            return f"{clause.field} {clause.operator} ({', '.join(values)})"
        return f"{clause.field} {clause.operator} {values[0]}"

    def _jql_value(self, field: JqlField, value: str) -> str:
        match field:
            case JqlField.TYPE:
                value = _JIRA_TYPES[TicketType(value)]
            case JqlField.STATUS:
                value = self._jira_status[TicketStatus(value)]
            case JqlField.ASSIGNEE:
                value = self._accounts.get(value, value)
            case JqlField.SPRINT:
                if not value.isdecimal():
                    raise JiraRequestError(f"no sprint {value}")
                return value
        escaped = value.replace("\\", "\\\\").replace('"', '\\"')
        return f'"{escaped}"'


def _ticket_type(name: str) -> TicketType:
    by_name = {jira_name.casefold(): kind for kind, jira_name in _JIRA_TYPES.items()}
    return by_name.get(name.casefold(), TicketType.TASK)


def _timestamp(value: str) -> datetime:
    return datetime.fromisoformat(value).astimezone(UTC)


def _short_hash(value: str) -> str:
    return sha256(value.encode()).hexdigest()[:16]


def _retry_after(response: httpx.Response) -> float | None:
    value = response.headers.get("Retry-After", "")
    return min(float(value), MAX_WAIT_SECONDS) if value.isdecimal() else None


def _to_document(text: str) -> dict[str, Any]:
    """Plain text as an Atlassian document, which is what API v3 expects."""
    return {
        "type": "doc",
        "version": 1,
        "content": [
            {"type": "paragraph", "content": [{"type": "text", "text": line}] if line else []}
            for line in text.splitlines()
        ],
    }


def _to_text(node: Any) -> str:
    """The text of an Atlassian document, one line per block."""
    blocks = {"paragraph", "heading", "codeBlock", "listItem", "blockquote", "tableRow", "rule"}

    def walk(item: dict[str, Any]) -> str:
        if item.get("type") == "text":
            return item.get("text", "")
        if item.get("type") == "hardBreak":
            return "\n"
        if item.get("type") in ("mention", "emoji", "inlineCard"):
            details = item.get("attrs", {})
            return details.get("text") or details.get("url") or ""
        inner = "".join(walk(child) for child in item.get("content", []))
        if item.get("type") == "listItem":
            inner = f"- {inner}"
        return f"{inner}\n" if item.get("type") in blocks else inner

    if not node:
        return ""
    lines = (walk(node) if isinstance(node, dict) else str(node)).splitlines()
    return "\n".join(line for line in lines if line.strip())
