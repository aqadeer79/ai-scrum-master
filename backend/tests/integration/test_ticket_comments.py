"""Reading a ticket's comments in the web app."""

import httpx

from scrum_master.api.app import create_api


async def test_the_team_reads_a_tickets_comments(restart, jira):
    team = restart()
    await jira.backend.add_comment("DFR-101", "First\nsecond line", "k1")
    transport = httpx.ASGITransport(create_api(team.app))
    async with httpx.AsyncClient(transport=transport, base_url="http://test/api") as client:
        token = (await client.post("/session", json={"member_id": "ali"})).json()["token"]
        ali = {"Authorization": f"Bearer {token}"}
        found = (await client.get("/tickets/DFR-101/comments", headers=ali)).json()
        none = (await client.get("/tickets/DFR-12/comments", headers=ali)).json()
        unsigned = await client.get("/tickets/DFR-101/comments")
        missing = await client.get("/tickets/DFR-999/comments", headers=ali)

    (comment,) = found
    assert comment["text"] == "First\nsecond line"  # Without the tags that prompts need.
    assert none == []
    assert unsigned.status_code == 401
    assert missing.status_code == 502
