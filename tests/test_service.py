"""In-process tests using only ASGI and an in-memory provider transport."""

import asyncio
import json
from contextlib import asynccontextmanager

import httpx
import pytest

from asterion import Assessment, Extension, Issue, Stage
from asterion.app import create_app, exclusive
from asterion.storage import Store

BASE = "https://provider.example/v1"
SECRET = "temporary-test-value"
CONFIG = {"model": "writer", "base_url": BASE, "key": SECRET}
HEADERS = {"X-Model": "writer", "X-Endpoint": BASE + "/chat/completions"}
TASK = {"instructions": "text"}
VERDICT = json.dumps({"verdicts": [True], "summary": "pass", "suggestion": ""})


def ok(text):
    return httpx.Response(
        200, json={"choices": [{"message": {"content": text}}], "usage": {"total_tokens": 3}}
    )


def disabled(_):
    pytest.fail("An offline operation tried to use a model")


@asynccontextmanager
async def workspace(home, handler=disabled, *, extensions=(), external_executors=False):
    app = create_app(
        home,
        transport=httpx.MockTransport(handler),
        env={},
        extensions=extensions,
        external_executors=external_executors,
    )
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://127.0.0.1",
            headers={"X-Asterion": "1"},
        ) as c,
    ):
        yield c


async def finished(c, key):
    for _ in range(150):
        run = (await c.get("/api/runs/" + key)).json()
        if run["status"] != "running":
            return run
        await asyncio.sleep(0.01)
    pytest.fail("Job did not finish")


def test_empty_workspace_guard_and_offline_operations(tmp_path):
    async def scenario():
        async with workspace(tmp_path) as c:
            index = await c.get("/")
            assert index.status_code == 200 and "Asterion Studio" in index.text
            assert "connect-src 'self'" in index.headers["content-security-policy"]
            assert (await c.get("/assets/main.js")).status_code == 200
            for path in ("/api/library/tasks", "/api/library/notes", "/api/runs"):
                assert (await c.get(path)).json() == []
            for h in [
                {"X-Asterion": "0"},
                {"Origin": "https://other.example"},
                {"Host": "other.example"},
                {"Sec-Fetch-Site": "cross-site"},
            ]:
                assert (await c.get("/api/settings", headers=h)).status_code == 403
            assert (
                await c.post("/api/preview", json=TASK, headers={"content-length": "3000000"})
            ).status_code == 413
            assert (await c.post("/api/preview", json=TASK)).json()["max_calls"] == 5
            assert (await c.post("/api/evaluate", json={"task": TASK, "output": "x"})).json()["passed"]
            assert (await c.post("/api/runs", json=TASK, headers=HEADERS)).status_code == 422
            bad = await c.post(
                "/api/import?filename=a.json", content=json.dumps({**TASK, "key": SECRET}).encode()
            )
            assert bad.status_code == 422 and SECRET not in bad.text
            payload = {**TASK, "files": [{"name": "a.md", "text": "x"}]}
            for flag in (True, False):
                pkg = await c.post("/api/export", json=payload, params={"materials": flag})
                doc = await c.post("/api/import?filename=a.zip", content=pkg.content)
                assert doc.status_code == 200
                assert bool(doc.json()["files"]) == flag
            saved = await c.put("/api/settings", json=CONFIG)
            assert saved.json()["ready"] and SECRET not in saved.text
            assert (await c.get("/api/runs")).json() == []
            assert not (await c.delete("/api/settings")).json()["ready"]

    asyncio.run(scenario())


@pytest.mark.parametrize("kind,doc", [("tasks", TASK), ("notes", {"title": "a", "text": "n"})])
def test_optimistic_updates_and_delete(tmp_path, kind, doc):
    async def scenario():
        async with workspace(tmp_path) as c:
            url = "/api/library/" + kind
            saved = (await c.post(url, json=doc)).json()
            item = url + "/" + saved["id"]
            assert (await c.get(item)).json()["data"] == saved["data"]
            changed = {**doc, "title": "b"}
            assert (await c.put(item + "?revision=1", json=changed)).json()["revision"] == 2
            assert (await c.put(item + "?revision=1", json=doc)).status_code == 409
            assert (await c.delete(item + "?revision=1")).status_code == 409
            assert (await c.get(url)).json()[0]["title"] == "b"
            assert (await c.delete(item + "?revision=2")).status_code == 200
            assert (await c.get(item)).status_code == 404
        async with workspace(tmp_path) as c:
            assert (await c.get(url)).json() == []

    asyncio.run(scenario())


def test_failed_review_then_resume_without_repeating_generation(tmp_path):
    calls = []

    def reply(req):
        payload = json.loads(req.content)
        calls.append(payload)
        return ok(["p", "first", "x", VERDICT, "second", VERDICT][len(calls) - 1])

    async def scenario():
        conf = {**CONFIG, "planner_model": "planner", "reviewer_model": "judge"}
        headers = {**HEADERS, "X-Plan-Model": "planner", "X-Review-Model": "judge"}
        task = {**TASK, "required": ["second"]}
        async with workspace(tmp_path, reply) as c:
            await c.put("/api/settings", json=conf)
            assert (await c.post("/api/runs", json=task, headers=HEADERS)).status_code == 409
            assert not calls
            launched = await c.post("/api/runs", json=task, headers=headers)
            assert launched.status_code == 202
            key = launched.json()["id"]
            failed = await finished(c, key)
            assert failed["status"] == "failed" and failed["stage"] == "review"
            assert failed["versions"][0]["output"] == "first" and failed["best"] is None
        async with workspace(tmp_path, reply) as c:
            assert not (await c.get("/api/settings")).json()["ready"]
            url = "/api/runs/" + key
            await c.put("/api/settings", json=CONFIG)
            assert (await c.post(url + "/resume", headers=HEADERS)).status_code == 409
            await c.put("/api/settings", json=conf)
            assert (await c.post(url + "/resume", headers=headers)).status_code == 202
            r = await finished(c, key)
            assert r["best"] == 2 and r["status"] == "completed"
            assert r["requests"] == 6 and r["tokens"] == 18
            assert [a["model"] for a in calls] == [
                "planner",
                "writer",
                "judge",
                "judge",
                "writer",
                "judge",
            ]
            assert calls[2] == calls[3] and SECRET not in json.dumps(r)
            assert (await c.post(url + "/resume", headers=headers)).status_code == 409
            assert (await c.delete(url)).status_code == 200
            assert (await c.get(url)).status_code == 404

    asyncio.run(scenario())
    assert all(SECRET.encode() not in f.read_bytes() for f in tmp_path.glob("*.sqlite3*"))


def test_concurrency_cancel_resume_and_deletion(tmp_path):
    async def scenario():
        hold = asyncio.Event()

        async def blocked(_):
            await hold.wait()
            return ok("text")

        async with workspace(tmp_path, blocked) as c:
            await c.put("/api/settings", json=CONFIG)
            data = {**TASK, "mode": "direct"}
            jobs = [await c.post("/api/runs", headers=HEADERS, json=data) for _ in range(4)]
            assert [j.status_code for j in jobs] == [202, 202, 202, 409]
            first = jobs[0].json()["id"]
            url = "/api/runs/" + first
            assert (await c.delete(url)).status_code == 409
            assert (await c.post(url + "/stop")).json()["status"] == "cancelled"
            assert (await c.post(url + "/resume", headers=HEADERS)).status_code == 202
            hold.set()
            assert (await finished(c, first))["status"] == "completed"
            assert len((await c.get("/api/runs")).json()) == 3

    asyncio.run(scenario())


def test_testing_connection_isolated_from_saved_config(tmp_path):
    requests = []

    def reply(req):
        requests.append(json.loads(req.content))
        return ok("OK")

    async def scenario():
        async with workspace(tmp_path, reply) as c:
            r = await c.post("/api/settings/test", json=CONFIG)
            assert r.json()["ok"] and len(requests) == 1
            assert requests[0]["messages"][-1]["content"] == "Connection check."
            assert not (await c.get("/api/settings")).json()["ready"]
            assert (await c.get("/api/runs")).json() == []

    asyncio.run(scenario())


def test_workspace_lock_and_crash_recovery(tmp_path):
    db = Store(tmp_path)
    with exclusive(tmp_path), pytest.raises(RuntimeError), exclusive(tmp_path):
        pytest.fail("The second lock must not succeed")
    db.update({"id": "t", "started": 1, "status": "running", "task": {"title": "t"}, "versions": []})
    db.recover()
    assert db.run("t")["status"] == "interrupted"


async def hand_in(client, waiting, text):
    return await client.post(
        "/api/runs/" + waiting["id"] + "/reply",
        json={"step_id": waiting["handoff"]["id"], "answer": text},
    )


def test_no_api_handoff_is_durable_and_rejects_stale_steps(tmp_path):
    async def scenario():
        async with workspace(tmp_path, external_executors=True) as c:
            first = (
                await c.post(
                    "/api/runs", headers={"X-Engine": "manual"}, json={**TASK, "required": ["ok"]}
                )
            ).json()
            uid = first["id"]
            saved = await finished(c, uid)
            assert saved["status"] == "waiting" and saved["handoff"]["phase"] == "plan"
            assert saved["requests"] == 0 and "handoff" not in (await c.get("/api/runs")).json()[0]
            assert (await hand_in(c, saved, "{}")).status_code == 422
            assert (await finished(c, uid))["handoff"] == saved["handoff"]
        async with workspace(tmp_path, external_executors=True) as c:
            assert (await finished(c, uid))["handoff"] == saved["handoff"]
            assert (await hand_in(c, saved, '{"plan_steps":["p"]}')).status_code == 202
            step = await finished(c, uid)
            assert step["handoff"]["phase"] == "write"
            assert (await hand_in(c, saved, "old")).status_code == 409
            both = await asyncio.gather(hand_in(c, step, "first"), hand_in(c, step, "first"))
            assert sorted(r.status_code for r in both) == [202, 409]
            step = await finished(c, uid)
            assert step["handoff"]["phase"] == "review" and len(step["versions"]) == 1
            assert (await hand_in(c, step, "invalid")).status_code == 422
            assert (await hand_in(c, step, VERDICT)).status_code == 202
            correction = await finished(c, uid)
            assert correction["handoff"]["round"] == 2 and correction["handoff"]["parent"] == 1
            assert "first" in correction["handoff"]["content"]
            assert (await hand_in(c, correction, "ok")).status_code == 202
            last = await finished(c, uid)
            assert (await hand_in(c, last, VERDICT)).status_code == 202
            done = await finished(c, uid)
            assert done["status"] == "completed" and done["best"] == 2 and done["requests"] == 0
            assert done["versions"][-1]["parent"] == 1 and "handoff" not in done
            assert (await hand_in(c, last, VERDICT)).status_code == 409

    asyncio.run(scenario())


def test_handoff_does_not_consume_worker_slots(tmp_path):
    async def scenario():
        async with workspace(tmp_path, external_executors=True) as c:
            records = []
            for _ in range(6):
                row = (
                    await c.post(
                        "/api/runs", headers={"X-Engine": "manual"}, json={**TASK, "mode": "direct"}
                    )
                ).json()
                waiting = await finished(c, row["id"])
                assert waiting["handoff"]["phase"] == "write"
                records.append(waiting)
            for pending in records:
                assert (await hand_in(c, pending, "answer")).status_code == 202
                assert (await finished(c, pending["id"]))["status"] == "completed"

    asyncio.run(scenario())


def test_resume_verification_uses_stored_generated_output_and_stage(tmp_path):
    calls = []
    phases = []

    def prepare(*_):
        phases.append("prepare")
        return "private-stage"

    def assess(task, ctx, answer):
        phases.append("verify")
        assert ctx == {"one": "private-stage"} and answer == "pending"
        if phases.count("verify") == 1:
            raise RuntimeError("unpublished error")
        return Assessment(checks={"named": True})

    def solve(*_):
        calls.append("solve")
        return "pending"

    extension = Extension("safe", "1", "Test", assess, solve=solve, stages=(Stage("one", prepare),))
    headers = {"X-Engine": "local", "X-Extension": "safe@1"}

    async def scenario():
        async with workspace(tmp_path, extensions=[extension], external_executors=True) as c:
            meta = (await c.get("/api/extensions")).json()
            assert meta["extensions"] == [extension.describe()] and len(meta["roles"]) == 5
            assert (
                await c.post("/api/runs", json=TASK, headers={"X-Engine": "local"})
            ).status_code == 422
            assert (
                await c.post("/api/runs", json=TASK, headers={**headers, "X-Extension": "safe@2"})
            ).status_code == 422
            start = (await c.post("/api/runs", json=TASK, headers=headers)).json()
            uid = start["id"]
            stopped = await finished(c, uid)
            assert stopped["status"] == "failed" and stopped["has_pending_output"]
            assert "unpublished" not in stopped["error"]
            assert not stopped["versions"] and stopped["requests"] == 0
            assert any(not t["ok"] for t in stopped["trace"])
            assert "pending_output" not in stopped and "stage_data" not in stopped
            assert "private-stage" not in (await c.get("/api/runs")).text
        async with workspace(tmp_path, external_executors=True) as c:
            assert (await c.post("/api/runs/" + uid + "/resume", headers=headers)).status_code == 422
        async with workspace(tmp_path, extensions=[extension], external_executors=True) as c:
            url = "/api/runs/" + uid + "/resume"
            assert (await c.post(url, headers={**headers, "X-Engine": "manual"})).status_code == 409
            assert (await c.post(url, headers=headers)).status_code == 202
            run = await finished(c, uid)
            assert run["status"] == "completed" and not run["has_pending_output"]
            assert run["versions"][0]["output"] == "pending" and run["requests"] == 0
            assert calls == ["solve"] and phases == ["prepare", "verify", "verify"]

    asyncio.run(scenario())


def test_api_verification_retry_has_no_extra_generation(tmp_path):
    calls = []
    answers = []

    def respond(r):
        calls.append(json.loads(r.content))
        return ok("abc")

    def assess(_t, _c, text):
        answers.append(text)
        if len(answers) == 1:
            raise Issue("verify")
        return Assessment(checks={"a": True})

    extension = Extension("a", "1", "A", assess)
    headers = {**HEADERS, "X-Extension": "a@1"}

    async def scenario():
        async with workspace(tmp_path, respond, extensions=[extension]) as c:
            await c.put("/api/settings", json=CONFIG)
            uid = (await c.post("/api/runs", json={**TASK, "mode": "direct"}, headers=headers)).json()[
                "id"
            ]
            failed = await finished(c, uid)
            assert failed["status"] == "failed" and failed["stage"] == "verify"
            assert (await c.post("/api/runs/" + uid + "/resume", headers=headers)).status_code == 202
            done = await finished(c, uid)
            assert done["requests"] == len(calls) == 1 and answers == ["abc", "abc"]
            assert done["status"] == "completed"

    asyncio.run(scenario())


def test_memory_preview_consent_and_prompt_isolation(tmp_path):
    async def scenario():
        async with workspace(tmp_path) as c:
            body = b"---\nname: topic\ndescription: primary\n---\nsecret-marker"
            data = (await c.post("/api/memory/import?filename=SKILL.md", content=body)).json()
            assert data == {"title": "topic", "text": "primary\n\nsecret-marker"}
            assert not (await c.get("/api/library/notes")).json()
            assert (
                await c.post("/api/memory/import?filename=script.py", content=body)
            ).status_code == 422
            doc = (await c.post("/api/library/notes", json=data)).json()
            suggestions = (await c.post("/api/memory/suggest", json="topic")).json()
            assert suggestions[0]["id"] == doc["id"] and "text" not in suggestions[0]
            assert (
                "secret-marker"
                not in (await c.post("/api/preview", json={"instructions": "topic"})).text
            )
            assert not (await c.get("/api/runs")).json()

    asyncio.run(scenario())


def test_opposite_judgments_on_same_output_require_a_reason(tmp_path):
    async def scenario():
        async with workspace(tmp_path, external_executors=True) as c:
            config = {**TASK, "criteria": ["a", "b"], "rounds": 3}
            uid = (await c.post("/api/runs", headers={"X-Engine": "manual"}, json=config)).json()["id"]
            decision = "/api/runs/" + uid + "/decision"
            values = {"round": 2, "flags": [True], "reason": "checked"}
            assert (await c.post(decision, json=values)).status_code == 409

            def note(flag):
                return json.dumps({"verdicts": [flag, True], "summary": "r", "suggestion": "s"})

            for item in ["plan", "same", note(False), "same", note(True)]:
                w = await finished(c, uid)
                assert (await hand_in(c, w, item)).status_code == 202
            saved = await finished(c, uid)
            assert saved["status"] == "needs_review" and len(saved["versions"]) == 2
            for v in saved["versions"]:
                assert v["disputed"] == [1] and v["effective"] == [None, True] and not v["ok"]
            assert (await c.post(decision, json={**values, "reason": "  "})).status_code == 422
            assert (await c.post(decision, json={**values, "flags": [True, False]})).status_code == 422
            after = (await c.post(decision, json=values)).json()
            assert after["status"] == "completed" and after["best"] == 1
            assert all(
                v["decision"]["reason"] == "checked" and v["effective"] == [True, True]
                for v in after["versions"]
            )
            assert [v["review"]["verdicts"][0] for v in after["versions"]] == [False, True]
            assert (await c.post(decision, json=values)).status_code == 422

    asyncio.run(scenario())


def test_manual_decision_cannot_overrule_program_failure(tmp_path):
    ext = Extension(
        "x", "1", "X", lambda *_: Assessment(facts={"one": False}), solve=lambda *_: "answer"
    )

    async def scenario():
        async with workspace(tmp_path, extensions=[ext], external_executors=True) as c:
            headers = {"X-Engine": "local", "X-Extension": "x@1"}
            r = await c.post(
                "/api/runs", headers=headers, json={**TASK, "criteria": ["one", "two"], "rounds": 1}
            )
            uid = r.json()["id"]
            record = await finished(c, uid)
            assert record["versions"][0]["effective"] == [False, None]
            report = await c.post(
                "/api/runs/" + uid + "/decision", json={"round": 1, "flags": [True], "reason": "human"}
            )
            assert report.json()["status"] == "needs_review"
            assert report.json()["versions"][0]["effective"] == [False, True]

    asyncio.run(scenario())


def test_mcp_lease_scope_expiry_and_one_time_use(monkeypatch):
    from asterion.sharing import Shares
    from asterion.storage import Conflict

    current = 10
    monkeypatch.setattr("asterion.sharing.monotonic", lambda: current)
    registry = Shares()
    waiting = {"id": "x", "engine": "manual", "status": "waiting", "handoff": {"id": "abc"}}

    def get(_):
        return waiting

    old = registry.issue(waiting)["code"]
    code = registry.issue(waiting)["code"]
    with pytest.raises(Conflict):
        registry.claim(old, get)
    current += 601
    with pytest.raises(Conflict):
        registry.claim(code, get)
    assert registry.state("x") == "off"
    code = registry.issue(waiting)["code"]
    lease = registry.claim(code, get)["lease"]
    with pytest.raises(Conflict):
        registry.claim(code, get)
    registry.require("x", lease)
    with pytest.raises(Conflict):
        registry.require("y", lease)
    current += 3601
    with pytest.raises(Conflict):
        registry.require("x", lease)
    code = registry.issue(waiting)["code"]
    waiting["handoff"]["id"] = "def"
    with pytest.raises(Conflict):
        registry.claim(code, get)


def test_data_check_preserves_scope_replay_and_confirmation(tmp_path):
    data = {
        "instructions": "x",
        "format": "json",
        "criteria": ["amount", "style"],
        "confirm_unverified": True,
        "files": [{"name": "s.csv", "text": "n\n0.1\n0.2"}],
        "data_rules": [
            {
                "source": "s.csv",
                "criterion": "amount",
                "operation": "sum",
                "column": "n",
                "target": "/n",
            }
        ],
    }
    partial = {**data, "files": []}

    async def scenario():
        async with workspace(tmp_path, external_executors=True) as c:
            await c.put("/api/settings", json=CONFIG)
            for path in ("preview", "runs", "bridge/start"):
                response = await c.post("/api/" + path, headers=HEADERS, json=partial)
                assert response.status_code == 422 and "同名材料" in response.json()["detail"]
            assert not (await c.get("/api/runs")).json()
            fields = await c.post("/api/data/columns", json=data["files"][0])
            assert fields.json() == {"columns": ["n"], "records": 2, "table": True}
            test_input = {"material": data["files"][0], "rule": data["data_rules"][0]}
            calc = await c.post("/api/data/preview", json=test_input)
            assert calc.json()["expected"] == "0.3" and calc.json()["matched"] == 2
            candidate = {"task": data, "output": '{"n":0.4}'}
            test = await c.post("/api/evaluate", json=candidate)
            assert not test.json()["passed"] and test.json()["unchecked"] == ["style"]
            assert test.json()["checks"][-1]["actual"] == "0.4"
            assert not (await c.get("/api/runs")).json()
            uid = (await c.post("/api/runs", headers={"X-Engine": "manual"}, json=data)).json()["id"]
            assert (await finished(c, uid))["status"] == "waiting"
        async with workspace(tmp_path, external_executors=True) as c:
            path = "/api/runs/" + uid
            for answer in [
                "steps",
                '{"n":0.3}',
                json.dumps({"verdicts": [False, True], "summary": "opinion", "suggestion": "no"}),
            ]:
                snapshot = await finished(c, uid)
                assert snapshot["status"] == "waiting"
                req = await c.post(
                    path + "/reply", json={"step_id": snapshot["handoff"]["id"], "answer": answer}
                )
                assert req.status_code == 202
            final = await finished(c, uid)
            assert final["requests"] == 0 and final["status"] == "needs_review"
            v = final["versions"][0]
            assert v["effective"] == [True, None] and v["conflicts"] == [1]
            assert any(t["tool"] == "compute" for t in final["trace"])
            no = await c.post(
                path + "/decision", json={"round": 1, "flags": [True, True], "reason": "x"}
            )
            assert no.status_code == 422
            done = (
                await c.post(path + "/decision", json={"round": 1, "flags": [True], "reason": "looked"})
            ).json()
            assert done["status"] == "completed" and done["versions"][0]["effective"] == [True, True]
            assert done["versions"][0]["review"]["verdicts"] == [False, True]

    asyncio.run(scenario())
