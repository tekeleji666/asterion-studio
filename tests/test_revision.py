"""Human-in-the-loop revision, including the privacy boundary and stale actions."""

import asyncio
import json

import pytest
from test_service import CONFIG, HEADERS, VERDICT, finished, ok, workspace

from asterion.storage import Store
from asterion.tasks import Task
from asterion.worker import Worker, new_run

MANUAL = {"X-Engine": "manual"}
TASK = {
    "instructions": "写出收件人和时间",
    "criteria": ["表达清楚"],
    "confirm_unverified": True,
    "rounds": 4,
}
FEEDBACK = {"round": 1, "version_count": 1, "feedback": "明确写出时区"}
REASON = "只留存在本机的判断依据"


async def answer(c, run, text):
    path = "/api/runs/" + run["id"]
    r = await c.post(path + "/reply", json={"step_id": run["handoff"]["id"], "answer": text})
    assert r.status_code == 202, r.text
    return await finished(c, run["id"])


async def seed(c, task=TASK):
    r = await c.post("/api/runs", json=task, headers=MANUAL)
    run = await finished(c, r.json()["id"])
    for text in ("核对时间", "致张先生，明早九点", VERDICT):
        run = await answer(c, run, text)
    return run


def test_explicit_feedback_round_trip(tmp_path):
    async def scenario():
        async with workspace(tmp_path, external_executors=True) as c:
            join = (await c.post("/api/bridge/start", json=TASK)).json()
            uid = join["id"]
            path = "/api/runs/" + uid
            h = {"X-Handoff": join["lease"]}
            bridge = "/api/bridge/" + uid
            current = await finished(c, uid)
            assert (await c.post(path + "/revise", headers=MANUAL, json=FEEDBACK)).status_code == 409
            for text in ("先规划", "初版", VERDICT):
                current = await answer(c, current, text)
            assert current["stop_reason"] == "confirmation"
            assert current["status"] == "needs_review"
            old = current["updated"]
            choice = {"round": 1, "flags": [False], "reason": REASON}
            result = (await c.post(path + "/decision", json=choice)).json()
            assert result["stop_reason"] == "decision" and result["status"] == "needs_review"
            query = await c.get(bridge, headers=h)
            assert query.status_code == 200
            assert (
                REASON not in query.text
                and "task" not in query.json()
                and "decision" not in query.json()["versions"][0]
            )
            assert TASK["instructions"] not in query.text
            assert query.json()["versions"][0]["output"] == "初版"
            for bad in ({"expected_updated": old}, {"round": 2}, {"version_count": 2}):
                assert (
                    await c.post(path + "/revise", headers=MANUAL, json={**FEEDBACK, **bad})
                ).status_code == 409
            for bad in ("  ", "x" * 1501, "\0"):
                assert (
                    await c.post(path + "/revise", headers=MANUAL, json={**FEEDBACK, "feedback": bad})
                ).status_code == 422
            assert (await c.post(path + "/revise", json=FEEDBACK)).status_code == 422
            assert (
                await c.post(path + "/revise", headers={"X-Engine": "api"}, json=FEEDBACK)
            ).status_code == 409
            assert (await c.get(bridge, headers=h)).status_code == 200
            response = await c.post(
                path + "/revise",
                headers=MANUAL,
                json={**FEEDBACK, "expected_updated": result["updated"]},
            )
            assert response.status_code == 202
            assert (await c.get(bridge, headers=h)).status_code == 409
            assert (await c.post(path + "/revise", headers=MANUAL, json=FEEDBACK)).status_code == 409
            current = await finished(c, uid)
            assert current["handoff"]["phase"] == "write" and current["handoff"]["round"] == 2
            payload = json.loads(current["handoff"]["content"])
            assert payload["用户本轮修订要求"] == FEEDBACK["feedback"]
            assert payload["待改进版本"] == "初版" and payload["采纳的逐项结论"] == [False]
            assert REASON not in current["handoff"]["content"] and "stop_reason" not in current
            assert FEEDBACK["feedback"] not in (await c.get("/api/runs")).text
            assert "pending_reply" not in current
        async with workspace(tmp_path, external_executors=True) as c:
            current = await finished(c, uid)
            current = await answer(c, current, "初版")
            assert current["handoff"]["phase"] == "review"
            assert REASON not in current["handoff"]["content"]
            assert FEEDBACK["feedback"] in current["handoff"]["content"]
            current = await answer(c, current, VERDICT)
            assert current["status"] == "needs_review" and current["versions"][0]["effective"] == [
                False
            ]
            assert current["versions"][1]["effective"] == [None]
            assert current["versions"][1]["parent"] == 1 and current["versions"][1]["repeat_of"] == 1
            assert (await c.post(path + "/revise", headers=MANUAL, json=FEEDBACK)).status_code == 409
            assert (
                await c.post(path + "/revise", headers=MANUAL, json={**FEEDBACK, "version_count": 2})
            ).status_code == 202
            current = await finished(c, uid)
            assert "初版" in current["handoff"]["content"]
            assert REASON not in current["handoff"]["content"]
            current = await answer(c, current, "北京时间上午九点")
            current = await answer(c, current, VERDICT)
            assert current["versions"][2]["parent"] == 1
            assert current["versions"][2]["effective"] == [None]
            approved = await c.post(
                path + "/decision", json={"round": 3, "flags": [True], "reason": "checked"}
            )
            assert approved.json()["status"] == "completed" and approved.json()["best"] == 3
            assert (
                await c.post(path + "/revise", headers=MANUAL, json={**FEEDBACK, "version_count": 3})
            ).status_code == 409

    asyncio.run(scenario())


@pytest.mark.parametrize("mode", ["review", "direct"])
def test_no_extra_round_beyond_original_budget(tmp_path, mode):
    async def scenario():
        async with workspace(tmp_path, external_executors=True) as c:
            task = {**TASK, "rounds": 1, "mode": mode}
            if mode == "review":
                current = await seed(c, task)
            else:
                a = await c.post("/api/runs", json=task, headers=MANUAL)
                current = await answer(c, await finished(c, a.json()["id"]), "初版")
            assert current["status"] == "needs_review"
            assert (
                await c.post("/api/runs/" + current["id"] + "/revise", headers=MANUAL, json=FEEDBACK)
            ).status_code == 409

    asyncio.run(scenario())


def test_mocked_model_requires_original_endpoint_and_at_most_two_requests(tmp_path):
    sent = []
    outputs = iter(
        [
            "plan",
            "初版",
            VERDICT,
            "修订",
            json.dumps({"verdicts": [False], "summary": "failed", "suggestion": "fix"}),
        ]
    )

    async def handler(r):
        sent.append(json.loads(r.content)["messages"][-1]["content"])
        return ok(next(outputs))

    async def scenario():
        async with workspace(tmp_path, handler) as c:
            await c.put("/api/settings", json=CONFIG)
            response = await c.post("/api/runs", headers=HEADERS, json=TASK)
            uid = response.json()["id"]
            current = await finished(c, uid)
            path = "/api/runs/" + uid
            assert current["status"] == "needs_review"
            await c.post(path + "/decision", json={"round": 1, "flags": [False], "reason": REASON})
            h = {**HEADERS, "X-Engine": "api"}
            for bad in (
                {"X-Model": "other"},
                {"X-Endpoint": "https://another.example"},
                {"X-Review-Model": "new"},
            ):
                assert (
                    await c.post(path + "/revise", headers={**h, **bad}, json=FEEDBACK)
                ).status_code == 409
            assert len(sent) == 3
            assert (await c.post(path + "/revise", headers=h, json=FEEDBACK)).status_code == 202
            current = await finished(c, uid)
            assert current["status"] == "needs_review" and current["stop_reason"] == "revision"
            assert current["requests"] == 5 and len(sent) == 5 and len(current["versions"]) == 2
            assert all(REASON not in p for p in sent)
            assert all(FEEDBACK["feedback"] in p for p in sent[3:])

    asyncio.run(scenario())


@pytest.mark.parametrize("immediate", [False, True])
def test_cancellation_retries_transient_store_failure(tmp_path, monkeypatch, immediate):
    async def scenario():
        entered = asyncio.Event()
        store = Store(tmp_path)
        worker = Worker(store)
        original = store.update
        failed = []

        def update(data):
            if data["status"] == "cancelled" and not failed:
                failed.append(True)
                raise OSError("temporary")
            return original(data)

        monkeypatch.setattr(store, "update", update)

        class Client:
            class cfg:
                model = "unit"
                protocol = "unit"
                endpoint = "unit"

                @staticmethod
                def roles(_):
                    return dict.fromkeys(["plan", "write", "review"], "unit")

            async def ask(self, *args, **kwargs):
                entered.set()
                await asyncio.Event().wait()

        client = Client()
        uid = worker.launch(new_run(Task(**TASK), client), client)
        if not immediate:
            await asyncio.wait_for(entered.wait(), 1)
        await worker.stop(uid)
        assert failed and store.run(uid)["status"] == "cancelled"
        assert len([x for x in store.run(uid)["events"] if x["kind"] == "cancel"]) == 1

    asyncio.run(scenario())


def test_multiple_decisions_keep_all_prior_evidence_and_override_notes(tmp_path):
    def vote(a, b):
        return json.dumps(
            {
                "verdicts": [a, b],
                "summary": "auto",
                "suggestion": "auto",
                "notes": ["misleading A", "misleading B"],
            }
        )

    async def scenario():
        async with workspace(tmp_path, external_executors=True) as c:
            r = await c.post(
                "/api/runs",
                json={"instructions": "answer", "criteria": ["A", "B"], "rounds": 4},
                headers=MANUAL,
            )
            uid = r.json()["id"]
            path = "/api/runs/" + uid
            run = await finished(c, uid)
            for text in ("plan", "x", vote(False, True), "x", vote(True, True)):
                run = await answer(c, run, text)
            assert run["status"] == "needs_review"
            for count, flags, reason, rv in (
                (2, [False], "private-A", vote(True, False)),
                (3, [True], "private-B", vote(True, True)),
            ):
                d = await c.post(
                    path + "/decision", json={"round": 1, "flags": flags, "reason": reason}
                )
                assert d.status_code == 200
                assert d.json()["status"] == "needs_review"
                n = await c.post(
                    path + "/revise", json={**FEEDBACK, "version_count": count}, headers=MANUAL
                )
                assert n.status_code == 202
                run = await finished(c, uid)
                assert all(
                    x not in run["handoff"]["content"]
                    for x in ["misleading A", "private-A", "private-B"]
                )
                run = await answer(c, run, "x")
                run = await answer(c, run, rv)
                assert run["status"] == "needs_review"
            for v in run["versions"][:2]:
                assert v["decision"]["indices"] == [1, 2]
                assert v["effective"] == [False, True]
                assert [d["reason"] for d in v["decisions"]] == ["private-A", "private-B"]

    asyncio.run(scenario())


def test_legacy_json_groups_rebuilt_only_when_resuming():
    from asterion.workflow import Workflow

    task = Task(instructions="item", criteria=["A"], format="json", strategy="optimize", rounds=3)
    state = new_run(task, None, manual=True)
    f = Workflow._from_run(state)
    for text in ("plan", '{"x":1}', VERDICT, '{"x":1.0}', VERDICT):
        f.submit(f.next_turn(), text)
    saved = state["versions"]
    saved[1].pop("equivalent_to")
    saved[1]["review"]["verdicts"] = [False]
    saved[1].update(effective=[False], ok=False)
    for k in ("goal", "unordered_arrays"):
        del state["task"][k]
    turn = f.next_turn()
    state["handoff"] = f.handoff(turn, "a" * 32)
    resumed = Workflow._from_run(state)
    assert resumed.next_turn().content == turn.content
    assert resumed.versions[1]["equivalent_to"] == 1 and not resumed.best["ok"]
    for text in ('{"x":1.00}', VERDICT):
        resumed.submit(resumed.next_turn(), text)
    assert not resumed.best["ok"] and all(v["effective"] == [None] for v in resumed.versions)
