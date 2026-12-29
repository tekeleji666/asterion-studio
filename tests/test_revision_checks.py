"""Per-revision guardrails, including plugin repair and service-level tests."""

import asyncio
import json

import pytest
from pydantic import ValidationError
from test_revision import MANUAL, answer
from test_service import VERDICT, finished, workspace

from asterion import Assessment, Extension, Task, Workflow
from asterion.revisions import validate_revision
from asterion.tasks import Decision, Issue, Revision
from asterion.verification import decide
from asterion.worker import new_run
from asterion.workflow import goal_reached

FIELDS = {"round": 1, "version_count": 1, "feedback": "缩短说明"}
JSON_TASK = {"format": "json", "instructions": "发出通知", "rounds": 4, "confirm_unverified": True}


def revised(source, output, *, extension=None, unordered=(), **constraints):
    task = Task(**JSON_TASK, unordered_arrays=list(unordered))
    current = new_run(task, None, extension, manual=True)
    flow = Workflow._from_run(current, extension)
    for text in ("plan", source, VERDICT):
        flow.submit(flow.next_turn(), text)
    assert flow.next_turn() is None
    rule = Revision(**FIELDS, **constraints)
    validate_revision(current["task"], current["versions"][0], rule)
    current["revisions"] = [{"round": 2, "source": 1, "feedback": rule.feedback, **constraints}]
    flow = Workflow._from_run(current, extension)
    for text in (output, VERDICT):
        turn = flow.next_turn()
        assert "仅本轮生效的字段约束" in turn.content
        flow.submit(turn, text)
    assert flow.next_turn() is None
    return flow.versions[-1]


def guards(v):
    return [r for r in v["checks"] if r.get("source") == "revision"]


@pytest.mark.parametrize(
    "fields",
    [
        {"preserve": ["/x"] * 2},
        {"preserve": ["/a", "/a/b"]},
        {"preserve": ["/a/b", "/a"]},
        {"preserve": [""], "max_chars": {"/a": 12}},
        {"preserve": ["/a"], "max_chars": {"/a": 12}},
        {"preserve": ["/a/b"], "max_chars": {"/a": 12}},
        {"preserve": ["/x~2"]},
        {"max_chars": {"not-a-pointer": 3}},
        {"max_chars": {"": False}},
        {"max_chars": {"": 0}},
        {"max_chars": {"": 120001}},
        {"max_chars": {"": "12"}},
        {"max_chars": {f"/{i}": 1 for i in range(25)}},
        {"preserve": [f"/{i}" for i in range(25)]},
    ],
)
def test_reject_invalid_rules(fields):
    with pytest.raises(ValidationError):
        Revision(**FIELDS, **fields)


@pytest.mark.parametrize(
    ("source", "final", "ok"),
    [
        ("1e-400", "0", False),
        ("9007199254740993", "9007199254740992.99", False),
        ("1.00000000000000000001", "1", False),
        ("1", "true", False),
        ("false", "0.0", False),
        ("0.10", "0.1", True),
        ('{"x":[1,2],"y":null}', '{"y":null,"x":[1,2.0]}', True),
        ('{"x":[true,2]}', '{"x":[1,2]}', False),
        ('{"x":[1,2]}', '{"x":[2,1]}', False),
        ("null", "null", True),
        ('"ok"', '"ok"', True),
        ('"ok"', "invalid", False),
    ],
)
def test_exact_values_and_order_even_when_comparison_relaxes_order(source, final, ok):
    item = revised(source, final, preserve=[""], unordered=["/x"])
    assert item["passed"] is ok and guards(item)[0]["ok"] is ok


@pytest.mark.parametrize(
    ("output", "ok"),
    [
        ('{"a/b":{"~key":[null]},"message":"好🚀"}', True),
        ('{"a/b":{"~key":[null]},"message":"\\u597d\\ud83d\\ude80"}', True),
        ('{"a/b":{"~key":[null]},"message":"  好"}', False),
        ('{"a/b":{"~key":[null]},"message":null}', False),
        ('{"a/b":{"~key":[null]}}', False),
        ('{"a/b":{"~key":[]},"message":"a"}', False),
        ('{"a/b":{"~key":[null]},"message":"a","message":"b"}', False),
        ("garbage", False),
    ],
)
def test_paths_and_lengths(output, ok):
    item = revised(
        '{"a/b":{"~key":[null]},"message":"abc"}',
        output,
        preserve=["/a~1b/~0key/0"],
        max_chars={"/message": 2},
    )
    rows = guards(item)
    assert len(rows) == 2
    assert item["passed"] is ok and all(row["ok"] for row in rows) is ok
    assert "abc" not in json.dumps(rows)


def test_no_constraints_allow_non_json_and_invalid_sources():
    for fmt in ("text", "json"):
        validate_revision({"format": fmt}, {"output": "invalid"}, Revision(**FIELDS))
    for fmt, source, rule in [
        ("text", '"x"', {"preserve": [""]}),
        ("json", "invalid", {"preserve": [""]}),
        ("json", "{}", {"preserve": ["/missing"]}),
        ("json", "[]", {"preserve": ["/0"]}),
        ("json", "[0]", {"preserve": ["/-"]}),
        ("json", "null", {"max_chars": {"": 9}}),
        ("json", '{"x":1}', {"max_chars": {"/x": 1}}),
    ]:
        with pytest.raises(Issue):
            validate_revision({"format": fmt}, {"output": source}, Revision(**FIELDS, **rule))
    assert revised('"abc"', '"x"', max_chars={"": 1})["passed"]


@pytest.mark.parametrize("unsafe", [True, False])
def test_plugin_patch_is_checked_against_selected_version(unsafe):
    def assessment(_task, _cache, text):
        obj = json.loads(text)
        ops = [{"op": "replace", "path": "/valid", "value": True}]
        if unsafe:
            ops.append({"op": "replace", "path": "/locked", "value": "plugin"})
        return Assessment(checks={"数据正常": obj["valid"]}, patch=ops)

    ext = Extension("test", "1", "Guard", assessment)
    original = '{"valid":true,"locked":"original"}'
    before = '{"valid":false,"locked":"original"}'
    item = revised(original, before, extension=ext, preserve=["/locked"])
    assert item["repair"]["applied"] is not unsafe
    assert item["passed"] is not unsafe
    assert guards(item)[0]["ok"] is True
    assert json.loads(item["output"])["locked"] == "original"
    if unsafe:
        assert item["output"] == before
    else:
        assert item["repair"]["before"] == before


def test_api_guards_are_durable_fail_closed_and_expire_after_one_round(tmp_path):
    async def scenario():
        async with workspace(tmp_path, external_executors=True) as c:
            uid = (await c.post("/api/runs", headers=MANUAL, json=JSON_TASK)).json()["id"]
            path = "/api/runs/" + uid
            r = await finished(c, uid)
            for text in ("plan", '{"internal":"private note","public":"abcde"}', VERDICT):
                r = await answer(c, r, text)
            assert r["status"] == "needs_review"
            for invalid in [
                {"preserve": ["/other"]},
                {"max_chars": {"/internal": -1}},
                {"preserve": ["/public"], "max_chars": {"/public": 3}},
            ]:
                resp = await c.post(path + "/revise", headers=MANUAL, json={**FIELDS, **invalid})
                assert resp.status_code == 422
                assert (await finished(c, uid))["updated"] == r["updated"]
            fields = {**FIELDS, "preserve": ["/internal"], "max_chars": {"/public": 3}}
            assert (await c.post(path + "/revise", headers=MANUAL, json=fields)).status_code == 202
            r = await finished(c, uid)
            assert all(name in r["handoff"]["content"] for name in ["/internal", "/public"])
        async with workspace(tmp_path, external_executors=True) as c:
            r = await finished(c, uid)
            r = await answer(c, r, '{"internal":"changed","public":"abcd"}')
            assert "private note" not in r["handoff"]["content"]
            assert all(name in r["handoff"]["content"] for name in ["/internal", "/public"])
            r = await answer(c, r, VERDICT)
            assert len(guards(r["versions"][1])) == 2
            assert not any(row["ok"] for row in guards(r["versions"][1]))
            d = await c.post(
                path + "/decision", json={"round": 2, "flags": [True], "reason": "批准文字"}
            )
            assert d.json()["status"] == "needs_review"
            assert not d.json()["versions"][1]["ok"]
            assert (
                await c.post(
                    path + "/revise", headers=MANUAL, json={**FIELDS, "round": 2, "version_count": 2}
                )
            ).status_code == 202
            r = await finished(c, uid)
            assert "仅本轮生效的字段约束" not in r["handoff"]["content"]
            assert "保留原值" not in r["handoff"]["content"]
            r = await answer(c, r, '{"internal":"changed again","public":"abcdefgh"}')
            r = await answer(c, r, VERDICT)
            assert not guards(r["versions"][2])
            d = await c.post(
                path + "/decision", json={"round": 3, "flags": [True], "reason": "批准文字"}
            )
            assert d.json()["status"] == "completed" and d.json()["best"] == 3

    asyncio.run(scenario())


def test_failed_guard_on_identical_text_cannot_approve_a_different_version(tmp_path):
    async def scenario():
        async with workspace(tmp_path, external_executors=True) as c:
            uid = (await c.post("/api/runs", headers=MANUAL, json=JSON_TASK)).json()["id"]
            path = "/api/runs/" + uid
            text = '{"public":"same"}'
            r = await finished(c, uid)
            for msg in ("plan", text, VERDICT):
                r = await answer(c, r, msg)
            assert (
                await c.post(
                    path + "/revise", headers=MANUAL, json={**FIELDS, "max_chars": {"/public": 2}}
                )
            ).status_code == 202
            r = await finished(c, uid)
            r = await answer(c, r, text)
            r = await answer(c, r, VERDICT)
            assert not r["versions"][1]["passed"] and r["versions"][1]["repeat_of"] == 1
            approved = (
                await c.post(
                    path + "/decision", json={"round": 2, "flags": [True], "reason": "checked"}
                )
            ).json()
            assert approved["status"] == "needs_review"
            assert approved["versions"][0]["effective"] == [None]
            assert approved["versions"][1]["effective"] == [True]
            assert not any(v["ok"] for v in approved["versions"])

    asyncio.run(scenario())


def test_goal_cannot_override_a_failed_guard():

    ext = Extension(
        "grade", "1", "Score", lambda *_: Assessment(score=99), metric="cost", direction="max"
    )
    v = revised('{"a":1}', '{"a":2}', extension=ext, preserve=["/a"])
    decide([{"output": "different"}, v], Decision(round=2, flags=[True], reason="checked"), 1)
    assert not v["passed"] and not v["ok"]
    assert not goal_reached({"goal": {"name": "cost", "direction": "max", "value": 90}}, v)
