"""A stand-in for Jira Cloud: just enough of its REST API, with failures on demand."""

import json
import re

import httpx

from scrum_master.jira_mcp.backends.jira_rest import JiraRestBackend
from scrum_master.jira_mcp.settings import JiraSettings

ACCOUNTS = {"acc-ali": "ali", "acc-zara": "zara"}
STATUSES = [
    "To Do",
    "In Development",
    "Ready for Test",
    "In Test",
    "Ready to Showcase",
    "Ready to Release",
    "Done",
]
SPRINT = {
    "id": 14,
    "name": "Sprint 14",
    "state": "active",
    "startDate": "2026-12-21T04:00:00.000Z",
    "endDate": "2027-01-03T04:00:00.000Z",
}


def issue(number: int, status: str = "In Development", kind: str = "Story", **fields):
    return {
        "key": f"DFR-{number}",
        "fields": {
            "summary": f"Ticket {number}",
            "description": None,
            "status": {"name": status},
            "issuetype": {"name": kind},
            "assignee": {"accountId": "acc-ali"},
            "issuelinks": [],
            "created": "2026-12-17T09:00:00.000+0500",
            "duedate": None,
            "cf-sprint": [SPRINT],
            "cf-points": 5.0,
            "attachment": [],
            "labels": [],
        }
        | fields,
        "properties": {},
        "comments": [],
    }


class JiraStub:
    def __init__(self, *issues: dict, page_size: int = 100) -> None:
        self.issues = {item["key"]: item for item in issues}
        self.page_size = page_size
        self.requests: list[httpx.Request] = []
        self.waits: list[float] = []
        # Each entry is (method, path fragment, failure, whether the write still happened).
        self.failures: list[tuple[str, str, int | Exception, bool]] = []
        self.retry_after: str | None = None
        self.people: list[dict] = []
        self.lead = "acc-lead"

    def backend(self, **settings) -> JiraRestBackend:
        async def sleep(seconds: float) -> None:
            self.waits.append(seconds)

        values = {
            "backend": "cloud",
            "site_url": "https://example.atlassian.net",
            "email": "bot@example.com",
            "api_token": "stub-token",
            "board_id": 1,
        }
        return JiraRestBackend(
            JiraSettings(_env_file=None, **values | settings),
            ACCOUNTS,
            transport=httpx.MockTransport(self._handle),
            sleep=sleep,
        )

    def fail(self, method, path, failure, *, times=1, after_write=False):
        self.failures += [(method, path, failure, after_write)] * times

    def sent(self, method: str, path: str) -> list[httpx.Request]:
        return [r for r in self.requests if r.method == method and r.url.path.endswith(path)]

    def _handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        for index, (method, path, failure, after_write) in enumerate(self.failures):
            if request.method == method and path in request.url.path:
                del self.failures[index]
                if after_write:
                    self._respond(request)
                if isinstance(failure, Exception):
                    raise failure
                headers = {"Retry-After": self.retry_after} if self.retry_after else {}
                return httpx.Response(failure, headers=headers)
        return self._respond(request)

    def _respond(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        is_json = request.headers.get("Content-Type") == "application/json"
        body = json.loads(request.content) if is_json else None
        if path.endswith("/field"):
            names = {"cf-sprint": "Sprint", "cf-points": "Story point estimate", "cf-f": "Flagged"}
            return _ok([{"id": key, "name": name} for key, name in names.items()])
        if path.endswith("/board/1/sprint"):
            closed = SPRINT | {"id": 13, "name": "Sprint 13", "state": "closed"}
            closed |= {"startDate": "2026-12-07T04:00:00.000Z"}
            undated = {"id": 15, "name": "Later", "state": "future"}
            return self._page(request, "values", [closed, SPRINT, undated])
        if path.endswith("/search/jql"):
            return self._search(body)
        if path.endswith("/comment/list"):
            comments = [c for i in self.issues.values() for c in i["comments"]]
            found = [c for c in comments if int(c["id"]) in body["ids"]]
            assert request.url.params["expand"] == "properties"
            return _ok({"values": found, "isLast": True})
        if path.endswith("/user/assignable/search"):
            user = {"accountId": "acc-ali", "displayName": "Ali", "emailAddress": "a@example.com"}
            gone = {"accountId": "gone", "displayName": "Al", "active": False}
            agent = {"accountId": "bot", "displayName": "Ali Agent", "accountType": "app"}
            return _ok([user, gone, agent, *self.people])
        if path == "/rest/api/3/project/DFR":
            return _ok({"key": "DFR", "lead": {"accountId": self.lead}})
        if path == "/rest/api/3/issue":
            number = max(int(key.split("-")[1]) for key in self.issues) + 1
            fields = body["fields"]
            self.issues[f"DFR-{number}"] = issue(
                number, "To Do", "Task", **{k: fields[k] for k in ("summary", "labels", "duedate")}
            )
            return _ok({"key": f"DFR-{number}"}, 201)
        if match := re.search(r"/attachment/(content/)?(\d+)$", path):
            files = [f for i in self.issues.values() for f in i["fields"]["attachment"]]
            found = next((f for f in files if f["id"] == match[2]), None)
            if found is None:
                return httpx.Response(404)
            return httpx.Response(200, content=b"image") if match[1] else _ok(found)
        match = re.match(r"/rest/api/3/issue/(DFR-\d+)(?:/(.*))?$", path)
        if not match or match[1] not in self.issues:
            return httpx.Response(404)
        return self._issue(request, self.issues[match[1]], match[2], body)

    def _issue(self, request, item, action, body) -> httpx.Response:
        method, fields = request.method, item["fields"]
        if action is None and method == "PUT":
            fields.update(body["fields"])
            return httpx.Response(204)
        if action is None:
            return _ok(item)
        if action.startswith("properties/"):
            item["properties"][action.removeprefix("properties/")] = body
            return httpx.Response(200)
        if action == "transitions":
            current = STATUSES.index(fields["status"]["name"])
            if method == "POST":
                fields["status"] = {"name": STATUSES[int(body["transition"]["id"])]}
                return httpx.Response(204)
            options = [i for i in range(len(STATUSES)) if i <= current + 1 and i != current]
            return _ok({"transitions": [_transition(i) for i in options] + [OTHER_TRANSITION]})
        if action == "comment" and method == "POST":
            comment = {
                "id": str(len(item["comments"]) + 1),
                "author": {"accountId": "acc-bot"},
                "created": "2026-12-24T09:00:00.000+0000",
            }
            item["comments"].append(comment | body)
            return _ok(comment | body, 201)
        if action == "comment":
            # Like Jira, this endpoint never includes properties.
            plain = [{k: v for k, v in c.items() if k != "properties"} for c in item["comments"]]
            return self._page(request, "comments", plain, with_last=False)
        if action == "changelog":
            return self._page(request, "values", item.get("changelog", []))
        if action == "attachments":
            name = re.search(rb'filename="([^"]+)"', request.content)[1].decode()
            number = str(len(fields["attachment"]) + 1)
            created = {"id": number, "filename": name, "mimeType": "image/png", "size": 5}
            fields["attachment"].append(created)
            return _ok([created])
        return httpx.Response(404)

    def _search(self, body) -> httpx.Response:
        found = list(self.issues.values())
        if label := re.search(r'labels = "([^"]+)"', body["jql"]):
            found = [i for i in found if label[1] in i["fields"]["labels"]]
        start = int(body.get("nextPageToken", 0))
        end = start + min(self.page_size, body["maxResults"])
        page = {"issues": found[start:end]}
        return _ok(page | ({"nextPageToken": str(end)} if end < len(found) else {}))

    def _page(self, request, name, items, *, with_last=True) -> httpx.Response:
        start = int(request.url.params["startAt"])
        end = start + self.page_size
        total = {"isLast": end >= len(items)} if with_last else {"total": len(items)}
        return _ok({name: items[start:end]} | total)


OTHER_TRANSITION = {"id": "99", "to": {"name": "Won't do"}}


def _transition(index: int) -> dict:
    return {"id": str(index), "to": {"name": STATUSES[index]}}


def _ok(data, status: int = 200) -> httpx.Response:
    return httpx.Response(status, json=data)
