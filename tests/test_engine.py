import json

import pytest

from asterion import Issue, Task, Turn, Workflow, check, preview


def verdict(*flags):
    return json.dumps({"summary": "x", "suggestion": "y", "verdicts": list(flags)})


@pytest.mark.parametrize(
    "text,passed",
    [
        ('{"value":"yes"}', True),
        ('{"value":"NO yes"}', False),
        ('{"value":"YES"}', False),
        ('{"k":"yes"}', False),
        ('[{"value":"yes"}]', False),
        ("yes", False),
        ('{"value":"yes","value":"yes"}', False),
    ],
)
def test_deterministic_checks(text, passed):
    t = Task(instructions="t", format="json", required=["yes"], forbidden=["NO"], json_keys=["value"])
    assert all(c["ok"] for c in check(t, text)) is passed


def test_direct_and_custom_checks_are_separate_from_prompt():
    task = Task(instructions="t", mode="direct", min_length=1, max_length=2)

    def custom(copy, text):
        copy.instructions = "different"
        return text == "ok"

    flow = Workflow(task, validators={"strict": custom})
    t = flow.next_turn()
    assert t.phase == "write" and t.round == 1 and preview(task)["max_calls"] == 1
    assert "strict" not in t.content
    flow.submit(t, "no")
    assert not flow.best["ok"]
    assert flow.next_turn() is None
    assert flow.best["checks"][-1] == {"name": "strict", "ok": False}
    assert task.instructions == "t"
    with pytest.raises(Issue):
        flow.submit(t, "ok")
    assert not flow.best["ok"]


def test_invalid_custom_check_keeps_state():
    flow = Workflow(Task(instructions="x", mode="direct"), validators={"x": lambda *_: 1})
    with pytest.raises(TypeError):
        flow.submit(flow.next_turn(), "x")
    assert flow.versions == []


def test_feedback_revision_best_copy_and_early_stop():
    task = Task(instructions="task", criteria=["c1", "c2"], required=["z"], rounds=4)
    w = Workflow(task)
    task.instructions = "different"
    t = w.next_turn()
    assert t.phase == "plan" and t.round == 0
    assert json.loads(t.content)["说明"] == "task"
    w.submit(t, "plan")
    assert w.plan == "plan"
    w.submit(w.next_turn(), "v1")
    assert w.best is None
    w.submit(w.next_turn(), verdict(True, True))
    t = w.next_turn()
    assert t.phase == "write" and t.round == 2
    inputs = json.loads(t.content)
    assert inputs["待改进版本"] == "v1" and inputs["复核意见"]["suggestion"] == "y"
    assert not inputs["规则检查"][-1]["ok"]
    w.submit(t, "z")
    w.submit(w.next_turn(), "```json\n" + verdict(True, True) + "\n```")
    assert w.next_turn() is None and w.best["round"] == 2
    assert w.best["ok"]
    copied = w.versions
    copied[0]["checks"].clear()
    assert w.versions[0]["checks"]


def test_rank_prioritises_local_checks_then_model_then_earliest():
    w = Workflow(Task(instructions="x", rounds=4, required=["k"], criteria=["c1", "c2"]))
    for answer in ["p", "k1", verdict(False, False), "2", verdict(True, True)]:
        w.submit(w.next_turn(), answer)
    assert w.best["round"] == 1
    args = json.loads(w.next_turn().content)
    assert args["待改进版本"] == "k1"
    assert args["其他轮次反馈"][0]["轮次"] == 2 and args["本轮"] == 3
    for answer in ["k3", verdict(True, False), "k4", verdict(True, False)]:
        w.submit(w.next_turn(), answer)
    assert w.next_turn() is None and w.best["round"] == 3
    assert not w.best["ok"]


@pytest.mark.parametrize(
    "bad", ["", "true", "{}", "[]", verdict(1), verdict(True, True), '{"verdicts":[true]}']
)
def test_retry_requires_original_pending_turn(bad):
    w = Workflow(Task(instructions="t"))
    w.submit(w.next_turn(), "p")
    w.submit(w.next_turn(), "x")
    step = w.next_turn()
    with pytest.raises(Issue):
        w.submit(Turn("review", 1, step.system, step.content), verdict(True))
    with pytest.raises(Issue):
        w.submit(step, bad)
    assert step is w.next_turn()
    assert w.versions[-1]["review"] is None
    w.submit(step, verdict(True))
    assert w.best["ok"] and w.next_turn() is None


@pytest.mark.parametrize(
    "reply",
    [
        '{"value":1}',
        "[]",
        '{"plan_steps":[]}',
        '{"plan_steps":[1]}',
        '{"plan_steps":["a"],"value":1}',
        "line\n" * 7,
    ],
)
def test_planning_does_not_accept_deliverables(reply):
    flow = Workflow(Task(instructions="return JSON", format="json", json_keys=["value"]))
    turn = flow.next_turn()
    assert "plan_steps" in turn.system
    assert "仅输出合法 JSON" not in turn.content
    with pytest.raises(Issue, match="规划"):
        flow.submit(turn, reply)
    assert flow.next_turn() is turn and not flow.versions
    flow.submit(turn, '{"plan_steps":["a","b"]}')
    assert flow.plan == "1. a\n2. b"
    assert json.loads(flow.next_turn().content)["计划"] == flow.plan
