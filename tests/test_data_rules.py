"""Source-grounded checks, exact numerics, portable rule definitions and human review."""

import json
from decimal import localcontext

import pytest
from pydantic import ValidationError

from asterion import (
    Assessment,
    DataRule,
    Extension,
    Issue,
    Task,
    Workflow,
    check,
    export_task,
    import_task,
    preview,
)
from asterion.data_rules import Source, prepare_rules
from asterion.tasks import Decision
from asterion.verification import decide

RULE = {"criterion": "a", "source": "a.csv", "operation": "sum", "column": "x", "target": "/r/n"}
CSV = "i,x\nA,2.11\nB,4.00\nA,3.12\n"


def build(text=CSV, rule=None, **kwargs):
    one = RULE | (rule or {})
    return Task.model_validate(
        {
            "instructions": "x",
            "format": "json",
            "criteria": ["a", "b"],
            "data_rules": [one],
            "files": [{"name": one["source"], "text": text}],
            **kwargs,
        }
    )


def verdict(*flags):
    return json.dumps({"verdicts": list(flags), "summary": "raw", "suggestion": "raw feedback"})


def action(flow, *answers):
    for answer in answers:
        flow.submit(flow.next_turn(), answer)


@pytest.mark.parametrize(
    ("op", "extra", "expected"),
    [
        ("sum", {}, "5.23"),
        ("min", {}, "2.11"),
        ("max", {}, "3.12"),
        ("mean", {"decimals": 2}, "2.62"),
        ("mean", {"decimals": 0}, "3"),
        ("count", {"column": ""}, "2"),
        ("lookup", {"where": {"i": "B"}}, '"4.00"'),
    ],
)
def test_tabular_calculations(op, extra, expected):
    task = build(rule={"where": {"i": "A"}, "operation": op, **extra})
    row = check(task, '{"r":{"n":' + expected + "}}")[-1]
    assert row["source"] == "material" and row["ok"] and row["expected"] == expected
    assert row["matched"] == (1 if op == "lookup" else 2) and row["total"] == 3
    assert row["target"] in row["detail"] and "a.csv" in row["basis"]
    for value in ["{}", '{"r":{"n":true}}', "not JSON", '{"r":{"n":null}}', '{"r":{"n":[]}}']:
        assert not check(task, value)[-1]["ok"]


def test_tsv_utf8_quoted_csv_and_json_records():
    assert (
        prepare_rules(build("x\tc\r\n1\tA\r\n2\tB", {"source": "q.TSV"}))[0].preview()["expected"]
        == "3"
    )
    assert prepare_rules(build('\ufeffi,x\r\n"two,\nlines",1\r\n"C",3'))[0].preview()["expected"] == "4"
    a = build('[{"i":"F","x":0.1}, {"i":"F","x":0.2}]', {"where": {"i": "F"}, "source": "t.json"})
    assert check(a, '{"r":{"n":0.3}}')[-1]["ok"]
    assert not check(a, '{"r":{"n":0.30000000000000000000000001}}')[-1]["ok"]
    assert not check(a, '{"r":{"n":"0.3"}}')[-1]["ok"]
    assert Source(a.files[0]).describe() == {"table": True, "columns": ["i", "x"], "records": 2}


def test_exact_rounding_and_numeric_limits():
    with localcontext() as ctx:
        ctx.prec = 2
        a = build("x\n-9.235\n", {"decimals": 2})
        assert check(a, '{"r":{"n":-9.24}}')[-1]["ok"]
        a = build("x\n9007199254740993\n0.0000000000000000001\n")
        assert check(a, '{"r":{"n":9007199254740993.0000000000000000001}}')[-1]["ok"]
        assert not check(a, '{"r":{"n":9007199254740993.0}}')[-1]["ok"]
    a = build("x\n0")
    assert not check(a, '{"r":{"n":1e-400}}')[-1]["ok"]
    assert not check(a, '{"r":{"n":false}}')[-1]["ok"]


@pytest.mark.parametrize(
    ("doc", "equal", "wrong"),
    [
        ('{"a~/":[true]}', "true", "1"),
        ('{"a~/":[1]}', "1", "true"),
        ('{"a~/":["\\u4f60"]}', '"你"', '" 你"'),
        ('{"a~/":[-120.500]}', "-120.5", '"-120.5"'),
    ],
)
def test_json_pointer(doc, equal, wrong):
    a = build(
        doc, {"operation": "copy", "source": "a.json", "column": "/a~0~1/0", "target": "/~1/~0/1"}
    )
    assert check(a, '{"/":{"~":[0,' + equal + "]}}")[-1]["ok"]
    assert not check(a, '{"/":{"~":[0,' + wrong + "]}}")[-1]["ok"]


@pytest.mark.parametrize(
    "bad",
    [
        {"target": "relative"},
        {"target": "/~2"},
        {"target": "/" * 25},
        {"where": {"a": "1", "b": "2"}},
        {"operation": "count"},
        {"operation": "mean"},
        {"operation": "copy"},
        {"operation": "lookup", "decimals": 1},
        {"source": "../q.csv"},
        {"source": "a.md"},
        {"operation": "eval"},
        {"decimals": True},
        {"decimals": 11},
        {"criterion": "not bound"},
        {"where": {"": ""}},
        {"column": ""},
        {"where": {"a": 3}},
    ],
)
def test_rule_format_rejected(bad):
    with pytest.raises(ValidationError):
        build(rule=bad)


@pytest.mark.parametrize(
    ("text", "fields"),
    [
        ("x,x\n1,1", {}),
        ("x,y\n1", {}),
        ("x,y\n1,,", {}),
        ('x\n"3', {}),
        ("x,y\n,2", {}),
        ("x\nTRUE", {}),
        ("x\nNaN", {}),
        ("x\n=2+2", {}),
        ("x\n1e700", {}),
        ("x\n1e-120", {}),
        ("x\n", {}),
        ("x\n1\n2", {"operation": "lookup"}),
        (CSV, {"where": {"i": "Z"}}),
        (CSV, {"where": {"missing": "A"}}),
        ("x\n0", {"column": "missing"}),
        ('[{"x":null}]', {"source": "a.json"}),
        ('[{"x":true}]', {"source": "a.json"}),
        ('[{"x":1},{}]', {"source": "a.json"}),
        ('{"x":1,"x":2}', {"source": "a.json"}),
        ('[{"x":true}]', {"source": "a.json", "where": {"x": "true"}}),
        ('{"x":1}', {"source": "a.json", "operation": "copy", "column": "/missing"}),
        ('{"x":[]}', {"source": "a.json", "operation": "copy", "column": "/x/-"}),
        ('{"x":[1]}', {"source": "a.json", "operation": "copy", "column": "/x/01"}),
        ('{"x":[1]}', {"source": "a.json", "operation": "copy", "column": "/x"}),
        ('{"x":1}', {"source": "a.json", "operation": "copy", "column": "/x/y"}),
    ],
)
def test_uncomputable_sources_block_before_plan(text, fields):
    task = build(text, fields)
    with pytest.raises(Issue, match="复算规则 1"):
        preview(task)


def test_count_empty_selection_only_and_standalone_template():
    a = build(rule={"operation": "count", "column": "", "where": {"i": "C"}})
    assert check(a, '{"r":{"n":0}}')[-1]["ok"]
    assert import_task("x.zip", export_task(a)) == a
    stub = import_task("x.zip", export_task(a, False))
    assert stub.data_rules == a.data_rules and not stub.files
    with pytest.raises(Issue, match="同名材料"):
        Workflow(stub)
    with pytest.raises(ValidationError):
        build(data_rules=[RULE, RULE])
    with pytest.raises(ValidationError):
        build(format="text")
    assert DataRule(**RULE).model_dump()["where"] == {}


def test_disagreeing_reviewer_and_original_evidence():
    task = build(rounds=4)
    w = Workflow(task)
    plan = json.loads(w.next_turn().content)
    assert plan["按材料复算"][0]["运算"] == "合计" and "9.23" not in w.next_turn().content
    action(w, "plan", '{"r":{"n":0}}')
    assert json.loads(w.next_turn().content)["已核验的事实"] == {"a": False}
    action(w, verdict(True, True))
    assert "raw feedback" not in w.next_turn().content
    assert not w.best["ok"] and w.best["conflicts"] == [1]
    action(w, '{"r":{"n":9.23}}', verdict(False, True))
    assert w.next_turn() is None
    assert w.best["ok"] and w.best["round"] == 2
    assert w.best["effective"] == [True, True] and w.best["review"]["verdicts"] == [False, True]
    assert w.best["checks"][-1]["expected"] == "9.23"
    assert len([x for x in w.trace if x["tool"] == "compute"]) == 1


def test_coverage_direct_approval_is_local_and_specific():
    w = Workflow(build(mode="direct"))
    report = w.inspect_output('{"r":{"n":9.23}}')
    assert report["passed"] and report["unchecked"] == ["b"]
    action(w, '{"r":{"n":9.23}}')
    assert w.next_turn() is None and w.best["effective"] == [True, None] and not w.best["ok"]
    items = w.versions
    decide(items, Decision(round=1, flags=[True], reason="checked"), 1)
    assert items[0]["ok"] and items[0]["decision"]["indices"] == [2]
    with pytest.raises(Issue):
        decide(items, Decision(round=1, flags=[False], reason="again"), 2)


def test_manual_confirmation_stops_on_advice_and_retains_both_views():
    task = build(rounds=4, confirm_unverified=True)
    w = Workflow(task)
    action(w, "plan", '{"r":{"n":9.23}}', verdict(False, True))
    assert w.next_turn() is None and not w.best["ok"]
    assert w.best["manual_required"] == [2] and w.best["effective"] == [True, None]
    assert w.best["review"]["verdicts"] == [False, True]
    assert w.best["conflicts"] == [1]


def test_manual_confirmation_revises_negative_opinion_and_honors_round_limit():
    task = build(rounds=4, confirm_unverified=True)
    w = Workflow(task)
    action(w, "plan", '{"r":{"n":9.23}}', verdict(False, False))
    assert json.loads(w.next_turn().content)["复核意见"]["需改进的标准序号"] == [2]
    action(w, '{"r":{"n":9.23},"b":"ok"}', verdict(True, True))
    assert w.next_turn() is None and w.best["round"] == 2 and not w.best["ok"]
    t = Workflow(Task(instructions="x", confirm_unverified=True, rounds=1))
    action(t, "plan", "candidate", verdict(False))
    assert t.next_turn() is None and t.best["effective"] == [None]
    assert t.best["review"]["verdicts"] == [False]
    t = Workflow(Task(instructions="x", confirm_unverified=True, mode="direct"))
    action(t, "candidate")
    assert t.best["effective"] == [None] and not t.best["ok"]


def test_plugin_cannot_override_data_facts_and_repair_is_rechecked():
    def inspect(task, ctx, output):
        return Assessment(
            facts={"a": True, "b": True}, patch=[{"op": "replace", "path": "/r/n", "value": 9.23}]
        )

    ext = Extension("cal", "1", "calc", inspect)
    w = Workflow(build(criteria=["a", "b"], mode="direct", confirm_unverified=True), extension=ext)
    result = w.inspect_output('{"r":{"n":0}}')
    assert not result["passed"] and result["facts"] == {"a": False, "b": True}
    action(w, '{"r":{"n":0}}')
    assert w.best["ok"] and w.best["repair"]["applied"]
    assert w.best["checks"][2]["ok"] and w.best["checks"][2]["actual"] == "9.23"
    assert w.best["repair"]["checks"][2]["actual"] == "0"
    no = Extension("deny", "1", "no", lambda *_: Assessment(facts={"a": False}))
    v = Workflow(build(), extension=no).inspect_output('{"r":{"n":9.23}}')
    assert v["facts"]["a"] is False and not v["passed"]


def test_scalar_correction_is_a_preview_without_formatting_changes_or_stored_versions():
    w = Workflow(build())
    before = '  {\n "r" : { "n" : null }, "other":1e-400, "k":"x:y\\"z \\u6211", "a":[null, false] }\n'
    step = w.next_turn()
    trial = w.preview_correction(before)
    assert trial["paths"] == ["/r/n"] and trial["output"] == before.replace(": null", ": 9.23")
    assert trial["report"]["passed"] and trial["report"]["unchecked"] == ["b"]
    assert not w.versions and w.next_turn() is step
    for bad in ["{}", '{"r":{"n":[1]}}', '{"r":{"n":{}}}', trial["output"], '{"r":1,"r":2}']:
        with pytest.raises(Issue):
            w.preview_correction(bad)


def test_scalar_correction_keeps_escaped_keys_types_and_numbers():
    t = Task(
        instructions="x",
        format="json",
        criteria=["a", "b", "c"],
        files=[
            {"name": "f.json", "text": r'{"str":"x\\n\u4e2d","n":0.10000000000000000001,"flag":true}'}
        ],
        data_rules=[
            {
                "criterion": name,
                "source": "f.json",
                "operation": "copy",
                "column": column,
                "target": target,
            }
            for name, column, target in [
                ("a", "/str", "/a~1~0/1"),
                ("b", "/n", "/k"),
                ("c", "/flag", "/__proto__"),
            ]
        ],
    )
    w = Workflow(t)
    corrected = w.preview_correction(r'{"a/~" : ["",4], "\u006b":123,"__proto__":1,"a":"k:"}')["output"]
    assert (
        corrected
        == r'{"a/~" : ["","x\\n中"], "\u006b":0.10000000000000000001,"__proto__":true,"a":"k:"}'
    )
    assert w.inspect_output(corrected)["passed"]


def test_scalar_correction_cannot_break_rules_or_conflict_with_another_source():
    for t in [
        build(required=["false"]),
        build(data_rules=[RULE, RULE | {"criterion": "b", "operation": "max"}]),
        build(
            output_schema={
                "type": "object",
                "properties": {"r": {"type": "object", "properties": {"n": {"type": "boolean"}}}},
            }
        ),
    ]:
        w = Workflow(t)
        with pytest.raises(Issue):
            w.preview_correction('{"r":{"n":false}}')
    calls = []

    def plugin(_t, _ctx, doc):
        calls.append(doc)
        return Assessment(checks={"stays": "false" in doc})

    w = Workflow(build(), extension=Extension("t", "1", "t", plugin))
    with pytest.raises(Issue):
        w.preview_correction('{"r":{"n":false}}')
    assert len(calls) == 2
