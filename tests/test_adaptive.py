"""Decisions are based on measured progress and apply after a completed review."""

import json

import pytest

from asterion import Assessment, Extension, Issue, Task, Workflow, export_task, import_task, preview
from asterion.tasks import MAX_ROUNDS, Decision, Revision


def config(**overrides):
    return Task(**{"instructions": "deliver", "rounds": 12, "strategy": "adaptive", **overrides})


def assessed(values, *, direction="min", **options):
    def assess(task, cache, output):
        return Assessment(score=values[int(output) - 1])

    plugin = Extension("measured", "1", "score", assess, metric="distance", direction=direction)
    f = Workflow(config(**options), extension=plugin)
    f.submit(f.next_turn(), "plan")
    return f


def turn(f, text, *flags, action="complete", suggestion=""):
    pending = f.next_turn()
    assert pending.phase == "write"
    f.submit(pending, text)
    assert f.stop_reason is None
    check = f.next_turn()
    assert check.phase == "review"
    f.submit(
        check,
        json.dumps(
            {
                "verdicts": list(flags),
                "summary": "assessment",
                "suggestion": suggestion,
                "next_action": action,
            }
        ),
    )


@pytest.mark.parametrize("field", ["rounds", "patience"])
@pytest.mark.parametrize("value", [0, -1, False, 1.5, "10", MAX_ROUNDS + 1])
def test_counts_require_exact_positive_integers(field, value):
    with pytest.raises(ValueError):
        config(**{field: value})


@pytest.mark.parametrize("value", [-1, True, "1", float("nan"), float("inf"), 2**55])
def test_bad_improvement_threshold(value):
    with pytest.raises(ValueError):
        config(min_delta=value)


def test_rounds_are_a_ceiling_not_a_work_queue():
    t = config(rounds=MAX_ROUNDS, patience=MAX_ROUNDS)
    assert preview(t)["max_calls"] == 2**53 - 1
    assert import_task("large.zip", export_task(t)) == t
    assert Decision(round=1560, flags=[True], reason="confirmed").round == 1560
    assert Revision(round=502, version_count=505, feedback="fix").round == 502
    flow = Workflow(t)
    flow.submit(flow.next_turn(), "plan")
    turn(flow, "done", True, action="revise")
    assert flow.stop_reason == "accepted" and flow.next_turn() is None


@pytest.mark.parametrize(
    ("direction", "values"),
    [
        ("min", [10, 9, 8, 9, 8, 10]),
        ("max", [-10, -9, -8, -9, -8, -10]),
    ],
)
def test_patience_compares_best_in_direction_and_accumulates_small_gains(direction, values):
    f = assessed(values, direction=direction, min_delta=2)
    for i in range(len(values)):
        turn(f, str(i + 1), True)
    decisions = [v["iteration"] for v in f.versions]
    assert [d["stale"] for d in decisions] == [0, 1, 0, 1, 2, 3]
    assert [d["anchor_round"] for d in decisions] == [1, 1, 3, 3, 3, 3]
    assert [d["best_round"] for d in decisions] == [1, 2, 3, 3, 3, 3]
    assert decisions[1]["change"] == "small_gain"
    assert f.stop_reason == "stalled" and f.best["round"] == 3 and f.best["ok"]
    assert f.next_turn() is None


def test_minimum_threshold_is_in_metric_units_and_smaller_progress_is_delivered():
    f = assessed([0.3, 0.2, 0.19, 0.18], patience=2, min_delta=0.1)
    for i in range(1, 5):
        turn(f, str(i), True)
    assert [v["iteration"]["stale"] for v in f.versions] == [0, 0, 1, 2]
    assert f.stop_reason == "stalled" and f.best["round"] == 4
    with pytest.raises(Issue):
        Workflow(config(min_delta=0.1))


def test_unverified_score_cannot_improve_or_end_on_target():
    target = {"name": "distance", "direction": "min", "value": 5}
    f = assessed([10, 1, 7, 5], goal=target, patience=2, min_delta=50, rounds=4)
    turn(f, "1", True)
    turn(f, "2", False)
    assert f.versions[-1]["iteration"]["stale"] == 1 and f.best["round"] == 1
    turn(f, "3", True)
    assert f.stop_reason == "stalled" and f.best["round"] == 3
    g = assessed([10, 1, 5], goal=target, patience=2, min_delta=50, rounds=3)
    turn(g, "1", True)
    turn(g, "2", False)
    turn(g, "3", True)
    assert g.stop_reason == "goal" and g.best["round"] == 3


def test_more_checks_pass_then_dispute_needs_confirmation():
    f = Workflow(config(required=["a", "b"], patience=1, criteria=["scope"]))
    f.submit(f.next_turn(), "p")
    for text in ["x", "a", "ab"]:
        turn(f, text, False)
    assert [v["iteration"]["stale"] for v in f.versions] == [0, 0, 0]
    turn(f, "ab", True)
    assert f.stop_reason == "confirmation" and not f.best["ok"]
    assert f.versions[-1]["disputed"] == [1]


def test_request_for_missing_information_is_bounded_and_never_approval():
    f = Workflow(config(required=["id"], criteria=["accuracy"]))
    f.submit(f.next_turn(), "p")
    turn(f, "no", False, action="blocked", suggestion="please clarify")
    assert f.stop_reason is None
    turn(f, "id", False, action="blocked", suggestion=" ")
    assert f.stop_reason is None
    turn(f, "id?", False, action="blocked", suggestion="supply a valid identifier")
    assert f.stop_reason == "blocked" and not f.best["ok"]
    assert f.next_turn() is None


def test_budget_wins_on_final_stale_round_but_does_not_overrule_approval():
    f = assessed([1, 1, 1], rounds=3, patience=2)
    for i in range(1, 4):
        turn(f, str(i), True, action="blocked", suggestion="not a veto")
    assert f.stop_reason == "budget" and f.best["round"] == 1
    d = Workflow(config(mode="direct", rounds=100))
    d.submit(d.next_turn(), "first")
    assert d.stop_reason == "direct" and not d.next_turn()
    assert "iteration" not in d.best


def test_equivalent_json_keeps_first_group_after_resume_and_hash_collision(monkeypatch):
    from asterion import comparison

    monkeypatch.setattr(comparison, "hash", lambda _: 0, raising=False)
    f = Workflow(config(format="json", unordered_arrays=["/a"], required=["missing"], patience=9))
    f.submit(f.next_turn(), "plan")
    for raw in ('{"a":[1,2]}', '{"a":[3,4]}', '{"a":[2,1]}'):
        turn(f, raw, False)
    restored = Workflow._from_run(json.loads(json.dumps(f._state)))
    turn(restored, '{"a":[2,1]}', False)
    turn(restored, '{"a":[4,3]}', False)
    a, b, c, d, e = restored.versions
    assert "equivalent_to" not in a and "equivalent_to" not in b
    assert c["equivalent_to"] == d["equivalent_to"] == 1 and d["repeat_of"] == 3
    assert e["equivalent_to"] == 2 and e["iteration"]["change"] == "repeated"


def test_long_run_bounds_feedback_and_reconstructs_same_prompt():
    values = [1] + list(range(10, 135))
    f = assessed(values, rounds=len(values), patience=200)
    for i in range(1, len(values)):
        turn(f, str(i), True)
    active = f.next_turn()
    task = json.loads(active.content)
    assert task["本轮"] == len(values)
    assert task["当前最优"]["轮次"] == 1
    assert task["上轮决策"]["连续无显著改进轮数"] == len(values) - 2
    assert len(task["其他轮次反馈"]) <= 7
    assert len(active.content) < 12000
    restored = Workflow._from_run(json.loads(json.dumps(f._state)), f.extension)
    assert restored.next_turn() == active
    turn(restored, str(len(values)), True)
    assert restored.stop_reason == "budget" and restored.best["round"] == 1


def test_bridge_exposes_only_numeric_progress_and_last_completed_assessment():
    from asterion.sharing import observation

    f = Workflow(config(required=["absent"]))
    f.submit(f.next_turn(), "private-plan")
    turn(f, "private-one", False, suggestion="private-critique")
    f.submit(f.next_turn(), "private-two")
    info = observation({**f._state, "status": "running", "stage": "review"})
    assert info["iteration"] == {"completed_rounds": 1, "max_rounds": 12, "stale": 0, "patience": 3}
    assert "private-" not in json.dumps(info)


@pytest.mark.parametrize("confirm", [True, False])
def test_local_solver_stops_for_unmeasured_criteria_after_hard_check_passes(confirm):
    plugin = Extension(
        "solver",
        "1",
        "solve",
        lambda *_: Assessment(),
        solve=lambda _t, _c, v: "pass" if v else "not yet",
    )
    flow = Workflow(
        config(criteria=["tone"], required=["pass"], confirm_unverified=confirm),
        extension=plugin,
        local=True,
    )
    assert flow.run_local()["effective"] == [None]
    assert flow.stop_reason == "confirmation" and len(flow.versions) == 2
    assert not flow.best["ok"]


@pytest.mark.parametrize("reason", ["confirmation", "blocked"])
def test_handoff_prioritizes_the_round_that_needs_attention(reason):
    from asterion.sharing import candidate_round, observation

    f = Workflow(config(criteria=["clarity"]))
    f.submit(f.next_turn(), "plan")
    turn(f, "previous", False)
    if reason == "confirmation":
        turn(f, "current", False)
        turn(f, "current", True)
    else:
        turn(f, "current", False, action="blocked", suggestion="missing data")
    assert f.stop_reason == reason
    run = {**f._state, "status": "needs_review", "stage": "done", "stop_reason": reason}
    shared = observation(run)
    n = len(f.versions)
    assert shared["ranked_round"] == f.best["round"] == 1
    assert candidate_round(run) == shared["candidate_round"] == n
    assert shared["versions"][:-1] == [{}] * (n - 1)
    selected = shared["versions"][-1]
    assert selected["output"] == "current" and not selected["ok"]
    if reason == "confirmation":
        assert selected["effective"] == [None] and selected["disputed"] == [1]
