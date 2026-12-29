import json

import pytest

from asterion import Assessment, Extension, Issue, Task, Workflow, export_task, import_task, preview
from asterion.evolution import parent
from asterion.tasks import Decision
from asterion.verification import decide
from asterion.worker import new_run


def push(flow, *answers):
    for a in answers:
        flow.submit(flow.next_turn(), a)


def review(*flags, **extra):
    return json.dumps(
        dict(verdicts=list(flags), summary="raw verdict", suggestion="raw advice", **extra)
    )


def pair(x, y, *, flags=(False, True), **kwargs):
    f = Workflow(
        Task(instructions="job", mode="review", rounds=3, criteria=["quality"], format="json", **kwargs)
    )
    push(f, "plan", x, review(flags[0]), y, review(flags[1]))
    return f


def test_format_changes_cannot_turn_rejection_into_pass():
    f = pair('{"a":1.20, "b":"é"}', '{ "b":"\\u00e9", "a": 1.2e0 }')
    assert f.versions[1]["equivalent_to"] == 1 and not f.versions[1]["repeat_of"]
    assert all(v["disputed"] == [1] and v["effective"] == [None] for v in f.versions)
    assert f.next_turn() is None and not f.best["ok"]
    assert f.versions[0]["output"] == '{"a":1.20, "b":"é"}'
    # A person can comment on formatting. Never apply that approval to a different raw result.
    versions = f.versions
    decide(versions, Decision(round=2, flags=[True], reason="format matters"), 3)
    assert versions[0]["effective"] == [None] and versions[1]["ok"]


@pytest.mark.parametrize(
    ("a", "b"),
    [
        ("1", "true"),
        ("1", "1.000000000000000000000000000001"),
        ("1e-400", "0"),
        ("9007199254740992", "9007199254740993"),
        ('"1"', "1"),
        ("null", "false"),
        ("[1,2]", "[2,1]"),
        ('{"a":1,"a":2}', '{"a":2}'),
        ('{"a":1}', '[["a",1]]'),
    ],
)
def test_different_values_remain_distinct(a, b):
    f = pair(a, b)
    assert not f.versions[1].get("equivalent_to") and f.best["ok"]


def test_only_explicit_arrays_unordered_multiset_and_escaped_pointers():
    kw = {"unordered_arrays": ["/s~0~1/lanes"]}
    x = '{"s~/":{"lanes":[{"k":"a"},2,2]},"order":[2,1]}'
    y = '{"order":[2,1],"s~/":{"lanes":[2,{"k":"a"},2]}}'
    assert pair(x, y).best["ok"]
    assert not pair(x, y, **kw).best["ok"]
    assert pair(x, y.replace("[2,1]", "[1,2]"), **kw).best["ok"]
    assert pair(x, y.replace('2,{"k"', '{"k"'), **kw).best["ok"]
    assert not pair("[3,1]", "[1,3]", unordered_arrays=[""]).best["ok"]


def test_dedup_for_sampling_and_useful_history(monkeypatch):
    f = pair("[1,2]", "[2,1]", flags=(True, True), strategy="optimize", unordered_arrays=[""])
    import asterion.evolution as e

    def unnecessary(*args):
        raise AssertionError("should not sample one group")

    monkeypatch.setattr(e, "diversity", unnecessary)
    assert parent(f.versions, explore=True)["round"] == 1
    step = json.loads(f.next_turn().content)
    assert step["其他轮次反馈"][0]["等价轮次"] == 1
    assert step["不计顺序的数组"] == [""]


def test_raw_checks_remain_independent_of_semantic_comparison():
    f = pair('{"ok":1}', '{"ok": 1}', flags=(True, True), strategy="optimize", required=['":1'])
    assert f.versions[0]["ok"] and not f.versions[1]["ok"] and f.best["round"] == 1


@pytest.mark.parametrize(
    "paths", [["bad"], ["/x", "/x"], ["/x", "/x/a"], ["", "/x"], ["/~y"], ["/x\n"]]
)
def test_invalid_arrays(paths):
    with pytest.raises(ValueError):
        Task(instructions="x", format="json", unordered_arrays=paths)


def test_conflict_with_positional_measure():
    with pytest.raises(ValueError):
        Task(
            instructions="x",
            format="json",
            unordered_arrays=["/things"],
            criteria=["x"],
            data_rules=[
                {"source": "x.csv", "operation": "count", "target": "/things/0/n", "criterion": "x"}
            ],
        )


def test_criterion_level_feedback_masks_unreliable_parts():
    ext = Extension("key", "1", "Fact", lambda *_: Assessment(facts={"a": True}))
    f = Workflow(Task(instructions="x", criteria=["a", "b"]), extension=ext)
    push(f, "plan", "v1", review(False, False, notes=["bad recommendation", "good recommendation"]))
    prompt = f.next_turn().content
    assert "good recommendation" in prompt and "bad recommendation" not in prompt
    assert "raw advice" not in prompt
    assert f.best["review"]["notes"] == ["bad recommendation", "good recommendation"]


def metric_task(direction="min", value=5, **extra):
    return Task(
        instructions="x",
        strategy="optimize",
        rounds=4,
        criteria=["x"],
        goal={"name": "value", "direction": direction, "value": value},
        **extra,
    )


def metric(direction="min"):
    return Extension(
        "myscore",
        "1",
        "metric",
        lambda _t, _c, text: Assessment(score=int(text)),
        metric="value",
        direction=direction,
    )


@pytest.mark.parametrize(
    ("direction", "scores"),
    [("min", ["8", "5"]), ("min", ["8", "1"]), ("max", ["2", "6"]), ("max", ["3", "5"])],
)
def test_target_requires_verified_approval(direction, scores):
    t = metric_task(direction)
    assert import_task("x.zip", export_task(t)) == t
    assert "value" in preview(t)["content"]
    f = Workflow(t, extension=metric(direction))
    push(f, "plan", "05", review(False), scores[0], review(True), scores[1], review(True))
    assert f.next_turn() is None and f.best["round"] == 3 and f.stop_reason == "goal"


def test_pending_or_failed_can_never_stop_on_goal():
    f = Workflow(metric_task(confirm_unverified=True), extension=metric())
    push(f, "plan", "3", review(True))
    assert f.next_turn().phase == "write"
    g = Workflow(metric_task(forbidden=["3"]), extension=metric())
    push(g, "plan", "3", review(True))
    assert g.next_turn().phase == "write"


def test_goal_requires_matching_metric_and_real_extension():
    t = metric_task()
    for ext in [
        None,
        metric("max"),
        Extension(
            "wrong", "1", "score", lambda *_: Assessment(score=0), metric="other", direction="min"
        ),
    ]:
        with pytest.raises(Issue):
            Workflow(t, extension=ext)
        with pytest.raises(Issue):
            new_run(t, None, ext, manual=True)
    for value in [True, None, float("inf"), "5", float("nan")]:
        with pytest.raises(ValueError):
            metric_task(value=value)
    with pytest.raises(ValueError):
        metric_task(mode="direct")


def test_local_target_and_exhaustion():
    from dataclasses import replace

    m = replace(metric(), solve=lambda t, c, v: str(7 - len(v)))
    t = metric_task()
    m = replace(m, assess=lambda *_: Assessment(score=int(_[-1]), facts={"x": True}))
    f = Workflow(t, extension=m, local=True)
    assert f.run_local()["round"] == 3 and f.stop_reason == "goal"
    g = Workflow(metric_task(value=0), extension=m, local=True)
    assert g.run_local()["round"] == 4 and g.stop_reason == "budget"


def test_same_score_cannot_bypass_dispute():
    f = Workflow(metric_task(), extension=metric())
    push(f, "plan", "5", review(False), "8", review(True), "5", review(True))
    assert f.next_turn().phase == "write"
    assert f.versions[2]["disputed"] == [1] and f.best["round"] == 2


@pytest.mark.parametrize(
    ("schema", "text", "expected"),
    [
        ({"type": "integer", "maximum": 1}, "1.00000000000000000001", False),
        ({"type": "integer", "maximum": 1}, "1.0", True),
        ({"type": "integer"}, "false", False),
        ({"type": "integer"}, "1e-400", False),
        ({"const": 0}, "1e-400", False),
        ({"maximum": 9007199254740992}, "9007199254740993.0", False),
        ({"minimum": 0.1}, "0.0999999999999999999", False),
        ({"type": "number", "enum": [0.1]}, "0.1", True),
        (
            {"type": "object", "properties": {"a": {"type": "integer"}}},
            '{"a":1.00000000000000001}',
            False,
        ),
        ({"type": "array", "items": {"type": "number", "maximum": 0.1}}, "[0.1]", True),
        (
            {"type": "array", "items": {"type": "number", "maximum": 0.1}},
            "[0.10000000000000001]",
            False,
        ),
    ],
)
def test_precise_schema_numbers(schema, text, expected):
    f = Workflow(Task(instructions="x", mode="direct", format="json", output_schema=schema))
    push(f, text)
    assert f.best["ok"] is expected
