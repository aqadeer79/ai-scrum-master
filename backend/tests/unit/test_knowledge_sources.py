"""The model cites sources by short labels, and code turns them back into source IDs."""

from scrum_master.agents.knowledge.sources import FALLBACK, Source, Sources
from scrum_master.contracts import Citation

POLICY = Source(
    citation=Citation(source_id="jira-policy#9", title="Jira transition policy | Transitions"),
    text="- TP-3: Ready for Test → In Test. The ticket needs a QA owner and a test environment.",
)
DONE = Source(
    citation=Citation(source_id="definition-of-done#2", title="Definition of Done"),
    text="Every story has tests.",
)


def test_sources_are_shown_by_label_in_the_order_they_arrive():
    sources = Sources([POLICY, DONE])
    shown = sources.render()
    assert shown.startswith("[S1] Jira transition policy | Transitions\n- TP-3")
    assert "[S2] Definition of Done\nEvery story has tests." in shown
    assert "jira-policy#9" not in shown
    assert sources.label("definition-of-done#2") == "S2"


def test_a_label_becomes_the_source_it_names():
    answer, _ = Sources([POLICY, DONE]).check("It needs a QA owner [S1]. And tests [S2].")
    assert answer.text == "It needs a QA owner [jira-policy#9]. And tests [definition-of-done#2]."
    assert [c.source_id for c in answer.citations] == ["jira-policy#9", "definition-of-done#2"]


def test_labels_written_together_are_read_separately():
    answer, _ = Sources([POLICY, DONE]).check("Both apply [S1, S2].")
    assert [c.source_id for c in answer.citations] == ["jira-policy#9", "definition-of-done#2"]


def test_a_label_or_id_it_was_not_given_is_refused():
    for text in ("A QA owner [S3].", "A QA owner [jira-policy#3]."):
        answer, verdicts = Sources([POLICY]).check(text)
        assert answer.text == FALLBACK
        assert any("Unknown sources" in verdict.reason for verdict in verdicts)


def test_a_source_id_still_works():
    answer, _ = Sources([POLICY]).check("A QA owner [jira-policy#9].")
    assert [c.source_id for c in answer.citations] == ["jira-policy#9"]


def test_tickets_from_tools_are_cited_by_key():
    sources = Sources([POLICY])
    sources.add_tickets({"issue_key": "SCRUM-12"})
    answer, _ = sources.check("It is in development [SCRUM-12], per the policy [S1].")
    assert [c.source_id for c in answer.citations] == ["SCRUM-12", "jira-policy#9"]
