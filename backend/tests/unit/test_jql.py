import pytest

from scrum_master.jira_mcp.jql import JqlError, parse_jql


def clauses(jql):
    return [(c.field, c.operator, c.values) for c in parse_jql(jql, "SCRUM").clauses]


def test_supported_queries():
    assert clauses("") == []
    assert clauses("project = SCRUM ORDER BY created DESC") == []
    assert clauses("issuetype=Bug and Status != done") == [
        ("type", "=", ("defect",)),
        ("status", "!=", ("Done",)),
    ]
    assert clauses("key in (scrum-1, 'SCRUM-2') AND assignee NOT IN (ali)") == [
        ("key", "in", ("SCRUM-1", "SCRUM-2")),
        ("assignee", "not in", ("ali",)),
    ]
    assert clauses(r'text ~ "say \"order by\" and wait"') == [
        ("text", "~", ('say "order by" and wait',))
    ]


@pytest.mark.parametrize(
    "jql",
    [
        "project = SECRET",
        "project != SCRUM",
        "project IN (SCRUM, SECRET)",
        "status = Done OR project = SECRET",
        "(status = Done)",
        "status = Done) OR (key = SECRET-1",
        "status = Nonsense",
        "reporter = ali",
        "assignee = currentUser()",
        "created >= yesterday",
        "text = x",
        "status ~ Done",
        "status =",
        "status",
        "status = Done AND",
        "status IN (Done",
        "status IN ()",
        "status = ''",
        "status = Done; DROP",
        'text ~ "unclosed',
    ],
)
def test_everything_else_is_refused(jql):
    with pytest.raises(JqlError, match="Supported"):
        parse_jql(jql, "SCRUM")
