import pytest

from scrum_master.jira_mcp.jql import JqlError, parse_jql


def clauses(jql):
    return [(c.field, c.operator, c.values) for c in parse_jql(jql, "DFR").clauses]


def test_supported_queries():
    assert clauses("") == []
    assert clauses("project = DFR ORDER BY created DESC") == []
    assert clauses("issuetype=Bug and Status != done") == [
        ("type", "=", ("defect",)),
        ("status", "!=", ("Done",)),
    ]
    assert clauses("key in (dfr-1, 'DFR-2') AND assignee NOT IN (ali)") == [
        ("key", "in", ("DFR-1", "DFR-2")),
        ("assignee", "not in", ("ali",)),
    ]
    assert clauses(r'text ~ "say \"order by\" and wait"') == [
        ("text", "~", ('say "order by" and wait',))
    ]


@pytest.mark.parametrize(
    "jql",
    [
        "project = SECRET",
        "project != DFR",
        "project IN (DFR, SECRET)",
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
        parse_jql(jql, "DFR")
