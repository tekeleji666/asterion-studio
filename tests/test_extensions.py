"""Executable contracts for the role, verification and search layers."""

import json
import sys
from types import ModuleType

import pytest
from pydantic import ValidationError

from asterion import (
    Assessment,
    Extension,
    Issue,
    Stage,
    Task,
    Workflow,
    check,
    export_task,
    hookimpl,
    import_task,
)
from asterion.evolution import parent
from asterion.extensions import Registry, patch_output
from asterion.memory import import_skill, retrieve
from asterion.roles import RoleRuntime

SCHEMA = {
    "type": "object",
    "required": ["x"],
    "properties": {"x": {"type": "array", "items": {"type": "integer", "minimum": 1}, "minItems": 1}},
    "additionalProperties": False,
}


def test_schema_roundtrip_path_and_no_code():
    task = Task(instructions="x", format="json", output_schema=SCHEMA, strategy="optimize")
    assert import_task("t.zip", export_task(task)) == task
    assert all(c["ok"] for c in check(task, '{"x":[1,2]}'))
    assert "$.x[1]" in check(task, '{"x":[1,0]}')[-1]["detail"]
    assert not check(task, '{"x":[true]}')[-1]["ok"]
    assert not check(task, '{"x":[]}')[-1]["ok"]
    assert not check(task, '{"x":[1],"y":2}')[-1]["ok"]
    assert not check(task, "not JSON")[-1]["ok"]
    with pytest.raises(ValidationError):
        Task(instructions="x", output_schema=SCHEMA)
    for k in ("module", "extension", "engine", "plugins", "key", "command"):
        with pytest.raises(Issue):
            import_task("input.json", json.dumps({"instructions": "x", k: "private"}).encode())


@pytest.mark.parametrize(
    "bad",
    [
        {"$ref": "https://example.invalid/schema"},
        {"type": "object", "properties": {"x": {"pattern": "a"}}},
        {"type": "array", "items": {"$ref": "#"}},
        {"type": "object", "additionalProperties": {}},
        {"items": {}},
        {"type": "object", "required": ["x", "x"]},
        {"type": "number", "enum": [{}]},
        {"type": ["object", "number"]},
        {"type": "string", "minLength": -1},
        {"type": "string", "const": "a" * 501},
        {"type": "string", "enum": ["a" * 400] * 50},
    ],
)
def test_schema_vocabulary_is_bounded(bad):
    with pytest.raises(ValidationError):
        Task(instructions="x", format="json", output_schema=bad)


def test_schema_depth():
    schema = {"type": "array"}
    for _ in range(11):
        schema = {"type": "array", "items": schema}
    with pytest.raises(ValidationError):
        Task(instructions="x", format="json", output_schema=schema)


def test_profile_limits_and_call_audit(tmp_path):
    runtime = RoleRuntime()
    called = []
    with pytest.raises(PermissionError):
        runtime.call("reviewer", "solve", called.append, "forbidden")
    assert not called and not runtime.trace[-1]["ok"]
    assert runtime.call("memory", "retrieve", str, 12) == "12"
    assert runtime.trace[-1]["ok"]
    for source in runtime.profiles.glob("*.md"):
        (tmp_path / source.name).write_bytes(source.read_bytes())
    (tmp_path / "executor.md").write_text("---\nname: executor\ntools: generate, select\n---\nx")
    with pytest.raises(PermissionError):
        RoleRuntime(tmp_path)


def test_skill_frontmatter_is_data_and_multilingual_retrieval():
    note = import_skill(
        "SKILL.md",
        "---\r\nname: 发票校验\r\ndescription: totals\r\ntools: ignored\r\n---\r\n保留小数位".encode(),
    )
    assert note.title == "发票校验" and note.text == "totals\n\n保留小数位"
    docs = [{"id": "a", **note.model_dump()}, {"id": "b", "title": "文本分段", "text": "约束"}]
    top = retrieve("核对发票与 total", docs)
    assert [h["id"] for h in top] == ["a"] and "发票" in top[0]["terms"]
    assert "total" in top[0]["terms"]
    assert not retrieve("other", docs)
    with pytest.raises(Issue):
        import_skill("run.py", b"pass")


def test_hook_registry(monkeypatch):
    module = ModuleType("stub_extension")
    ext = Extension("score", "1", "S", lambda *_: Assessment())

    @hookimpl
    def asterion_extensions():
        return [ext]

    module.asterion_extensions = asterion_extensions
    monkeypatch.setitem(sys.modules, module.__name__, module)
    reg = Registry(modules=[module.__name__])
    assert reg.resolve("score@1") is ext
    assert reg.describe() == [ext.describe()]
    with pytest.raises(Issue):
        reg.resolve("score@2")
    with pytest.raises(Issue):
        Registry([ext, ext])
    with pytest.raises(Issue):
        Registry(modules=["script.py/extra"])
    with pytest.raises(Issue):
        Extension("x", "1", "S", ext.assess, stages=(Stage("s", str), Stage("s", str)))


@pytest.mark.parametrize(
    "assessment",
    [
        Assessment(checks={"x": 1}),
        Assessment(facts={"extra": True}),
        Assessment(score=float("nan")),
        Assessment(score=float("inf")),
        Assessment(score=True),
        Assessment(evidence="x" * 2001),
        Assessment(),
    ],
)
def test_extension_must_return_well_defined_measurements(assessment):
    ext = Extension("m", "1", "M", lambda *_: assessment, metric="cost")
    with pytest.raises(Issue):
        Workflow(Task(instructions="t"), extension=ext).inspect_output("x")


@pytest.mark.parametrize(
    "ops",
    [
        [{"op": "add", "path": "", "value": {}}],
        [{"op": "copy", "path": "/y", "from": "/x"}],
        [{"op": "add", "path": "/x", "value": "x" * 41000}],
        [{"op": "remove", "path": "/missing"}],
        [{"op": "replace", "path": "/x", "value": 2}] * 33,
    ],
)
def test_patch_bounds(ops):
    with pytest.raises(Issue):
        patch_output('{"x":1}', ops)


@pytest.mark.parametrize(("path", "applied"), [("/x", True), ("/y", False), ("", False)])
def test_repair_only_when_checks_improve_without_regression(path, applied):
    def assess(_t, _c, text):
        obj = json.loads(text)
        valid = obj.get("x") == 2 or obj.get("y") == 2
        return Assessment(
            checks={"first": valid, "second": obj.get("y") == 1},
            patch=[{"op": "replace", "path": path, "value": 2}],
        )

    ext = Extension("patch", "1", "P", assess)
    w = Workflow(Task(instructions="t", format="json", mode="direct"), extension=ext)
    original = '{"x":1,"y":1}'
    initial = w.inspect_output(original)
    assert not initial["passed"] and "repair" not in initial
    w.submit(w.next_turn(), original)
    assert w.best["repair"]["applied"] is applied
    assert w.best["ok"] is applied
    if applied:
        assert w.best["repair"]["before"] == original and w.best["repair"]["paths"] == ["/x"]
        assert json.loads(w.best["output"]) == {"x": 2, "y": 1}
    else:
        assert w.best["output"] == original


@pytest.mark.parametrize(
    ("fact", "flag", "other", "ok"),
    [(True, False, True, True), (False, True, True, False), (True, False, False, False)],
)
def test_only_independent_facts_can_override(fact, flag, other, ok):
    ext = Extension("v", "1", "V", lambda *_: Assessment(facts={"one": fact}, evidence="record"))
    w = Workflow(Task(instructions="x", criteria=["one", "two"]), extension=ext)
    w.submit(w.next_turn(), "p")
    w.submit(w.next_turn(), "x")
    prompt = json.loads(w.next_turn().content)
    assert prompt["已核验的事实"] == {"one": fact} and prompt["程序复算依据"] == "record"
    w.submit(
        w.next_turn(),
        json.dumps({"verdicts": [flag, other], "summary": "summary", "suggestion": "bad instruction"}),
    )
    assert w.best["review"]["verdicts"] == [flag, other]
    assert w.best["effective"] == [fact, other] and w.best["ok"] is ok
    assert w.best["conflicts"] == [1]
    next_step = w.next_turn()
    if ok:
        assert next_step is None
    else:
        assert next_step.phase == "write" and "bad instruction" not in next_step.content


def test_staged_solver_tracking_and_reproducibility():
    calls = []

    def stage(task, ctx):
        assert not ctx
        calls.append(task.title)
        task.title = "changed"
        return {"choices": [5, 2, 2, 1]}

    def solve(task, ctx, versions):
        assert task.title == "t"
        return str(ctx["prepare"]["choices"][len(versions)])

    def assess(t, c, text):
        c.clear()
        return Assessment(checks={"eligible": int(text) > 1}, score=int(text))

    ext = Extension(
        "v",
        "1",
        "V",
        assess,
        stages=(Stage("prepare", stage),),
        metric="cost",
        direction="min",
        solve=solve,
    )
    task = Task(title="t", instructions="x", strategy="optimize", rounds=4)
    w = Workflow(task, extension=ext, local=True)
    assert w.run_local()["round"] == 2
    assert [v["metric"]["value"] for v in w.versions] == [5, 2, 2, 1]
    assert w.versions[2]["repeat_of"] == 2 and w.versions[1]["parent"] == 1
    assert calls == ["t"] and w.run_local()["round"] == 2
    assert {r["role"] for r in w.trace} == {"planner", "executor", "verifier", "reviewer", "memory"}
    assert parent(w.versions, explore=True) == parent(w.versions, explore=True)
    assert parent(w.versions, explore=True)["round"] in (1, 2)
    task.strategy = "first"
    assert Workflow(task, extension=ext, local=True).run_local()["round"] == 1
    task.criteria = ["manual check"]
    best = Workflow(task, extension=ext, local=True).run_local()
    assert best["effective"] == [None] and not best["ok"]
    with pytest.raises(Issue):
        Workflow(task, local=True)


def test_dispute_withdraws_earlier_winner_but_preserves_unique_alternative():
    task = Task(instructions="t", rounds=3, strategy="optimize")
    wf = Workflow(task)
    wf.submit(wf.next_turn(), "plan")
    for text, flag in [("a", True), ("b", True), ("a", False)]:
        wf.submit(wf.next_turn(), text)
        wf.submit(wf.next_turn(), json.dumps({"summary": "x", "suggestion": "", "verdicts": [flag]}))
    assert wf.best["round"] == 2 and wf.best["ok"]
    assert wf.versions[0]["effective"] == wf.versions[2]["effective"] == [None]


def test_repeated_measured_result_keeps_trusted_verdict():
    task = Task(instructions="t", rounds=2, criteria=["yes"], strategy="optimize")
    ext = Extension("v", "1", "V", lambda *_: Assessment(facts={"yes": True}))
    wf = Workflow(task, extension=ext)
    wf.submit(wf.next_turn(), "plan")
    for flag in [False, True]:
        wf.submit(wf.next_turn(), "x")
        wf.submit(wf.next_turn(), json.dumps({"summary": "x", "suggestion": "", "verdicts": [flag]}))
    assert all(v["ok"] and not v.get("disputed") for v in wf.versions)
    assert wf.versions[0]["conflicts"] == [1] and wf.versions[1]["conflicts"] == []


def test_patch_keeps_unrelated_number_literals_exact():
    raw = r'{"n":0,"long":[0.100000000000000001,1e-400,-0,1234567890123456789012,2.00E+03],"a":{"raw":"0.1"}}'
    patched = patch_output(raw, [{"op": "replace", "path": "/n", "value": 1}])
    assert patched == raw.replace('"n":0', '"n":1')
    assert patch_output(patched, [{"op": "test", "path": "/long/4", "value": 2000}]) == patched
    with pytest.raises(Issue):
        patch_output(raw, [{"op": "test", "path": "/long/0", "value": 0.1}])
    with pytest.raises(Issue):
        patch_output(raw, [{"op": "test", "path": "/n", "value": False}])
