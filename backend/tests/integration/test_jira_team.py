"""The team comes from the Jira project, not from the demo data."""

import pytest

from scrum_master.contracts import Role
from scrum_master.db.bootstrap import prepare_database
from scrum_master.db.repositories import MemberRepository
from scrum_master.jira_mcp.settings import JiraSettings
from scrum_master.jira_mcp.team import JiraTeam, TeamError
from tests.support.jira_stub import JiraStub, issue


def person(account: str, name: str, email: str | None = None) -> dict:
    found = {"accountId": account, "displayName": name, "accountType": "atlassian"}
    return found | ({"emailAddress": email} if email else {})


@pytest.fixture
def stub():
    stub = JiraStub(issue(1, assignee={"accountId": "acc-noor"}))
    stub.people = [
        person("acc-noor", "Noor Ahmed Khan", "noor@example.com"),
        person("acc-lead", "Zoë Lee", "zoe@example.com"),
    ]
    return stub


@pytest.fixture
async def members(database):
    await prepare_database(database)
    return MemberRepository(database.sessions)


def team_of(backend, members, **roles) -> JiraTeam:
    settings = JiraSettings(_env_file=None, backend="fake", roles=roles.get("roles", {}))
    return JiraTeam(backend, members, settings)


async def test_the_team_is_the_people_in_the_project(stub, members):
    backend = stub.backend()
    team = await team_of(backend, members, roles={"NOOR@example.com": "qa"}).sync()
    assert {(m.member_id, m.display_name, m.role) for m in team} == {
        ("ali", "Ali", Role.DEV),  # Nobody said what they do, so they get the least.
        ("noor-ahmed-khan", "Noor Ahmed Khan", Role.QA),
        ("zoe-lee", "Zoë Lee", Role.SCRUM_MASTER),  # Leads the project.
    }
    assert (await backend.get_issue("DFR-1")).assignee_id == "noor-ahmed-khan"


async def test_a_new_name_or_role_keeps_the_same_id(stub, members):
    await team_of(stub.backend(), members).sync()
    stub.people[0]["displayName"] = "Noor Khan"
    stub.people.append(person("acc-2", "Noor Ahmed Khan", "other@example.com"))
    await team_of(stub.backend(), members, roles={"Noor Khan": "pdm"}).sync()
    assert (await members.get("noor-ahmed-khan")).display_name == "Noor Khan"
    assert (await members.get("noor-ahmed-khan")).role is Role.PDM
    assert (await members.get("noor-ahmed-khan-2")).email == "other@example.com"


async def test_people_whose_address_is_hidden_are_on_the_team(stub, members):
    stub.people += [person("acc-3", "Hidden Person"), person("acc-4", "Also Hidden")]
    await team_of(stub.backend(), members, roles={"Hidden Person": "qa"}).sync()
    hidden = await members.get("hidden-person")
    assert (hidden.email, hidden.role) == (None, Role.QA)
    assert (await members.get("also-hidden")).email is None


async def test_an_address_that_is_hidden_later_is_kept(stub, members):
    await team_of(stub.backend(), members).sync()
    del stub.people[0]["emailAddress"]
    await team_of(stub.backend(), members).sync()
    assert (await members.get("noor-ahmed-khan")).email == "noor@example.com"


async def test_a_whole_company_is_not_a_team(stub, members):
    stub.people += [person(f"p{n}", f"Person {n}", f"p{n}@example.com") for n in range(60)]
    with pytest.raises(TeamError, match="Make the project private"):
        await team_of(stub.backend(), members).sync()
    team = await team_of(stub.backend(), members, roles={"p7@example.com": "dev"}).sync()
    assert [m.member_id for m in team] == ["person-7"]


async def test_the_demo_team_is_never_mixed_with_a_real_one(stub, database, members):
    await prepare_database(database, demo_team=True)
    with pytest.raises(TeamError, match="holds the demo team"):
        await team_of(stub.backend(), members).sync()


async def test_no_demo_people_are_added_unasked(members):
    assert await members.list_for_team("phoenix") == []
