"""The /planner receipt: newest first, bounded, and it says so when there is nothing to show."""

from __future__ import annotations

from system_one_planner.decisions import Decision, DecisionLog


def make(iteration: int, tool="time", path="extract") -> Decision:
    return Decision(session_id="s1", turn_id="t1", iteration=iteration, path=path, tool=tool,
                    confidence=0.78, needs_tool=0.99, eligibility="EXTRACTABLE", cost_usd=0.000012)


def test_empty_log_says_so():
    text = DecisionLog().render("s1", spend=(0.0, 0.0), caps=(5.0, 0.5, 0.05))
    assert "none yet" in text
    assert "Spend: $0.0000 total" in text


def test_newest_first_and_bounded():
    log = DecisionLog(per_session=3)
    for iteration in range(1, 6):
        log.add(make(iteration))
    rows = log.recent("s1")
    assert [row.iteration for row in rows] == [5, 4, 3]


def test_render_shows_the_facts_an_issue_needs():
    log = DecisionLog()
    log.add(make(1))
    text = log.render("s1")
    assert "tool=time (0.78)" in text
    assert "needs_tool 0.99" in text
    assert "EXTRACTABLE" in text
    assert "$0.000012" in text


def test_sessions_do_not_leak():
    log = DecisionLog()
    log.add(make(1))
    assert log.recent("other") == []


def test_render_shows_the_null_probability_of_each_filled_field():
    log = DecisionLog()
    log.add(Decision(session_id="s1", turn_id="t1", iteration=0, path="extract", tool="time",
                     confidence=0.78, needs_tool=0.99, eligibility="EXTRACT",
                     fields=("zone",), nulls=(("zone", 7.3e-08),), cost_usd=0.00008))
    text = log.render("s1")
    assert "fields=zone(7.3e-08)" in text


def test_render_names_missing_fields_when_there_are_no_answers():
    log = DecisionLog()
    log.add(Decision(session_id="s1", turn_id="t1", iteration=1, path="clarify",
                     tool="time", fields=("zone", "label")))
    assert "fields=zone,label" in log.render("s1")
