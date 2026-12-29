"""Offline request accounting at provider, checkpoint, and restart boundaries."""

import asyncio
import json
from copy import deepcopy

import httpx
import pytest

from asterion import Task
from asterion.model import Client, Connection
from asterion.storage import Store
from asterion.worker import Worker, new_run

MODELS = Connection(
    model="writer",
    planner_model="planner",
    reviewer_model="critic",
    base_url="https://provider.example/v1",
)
PLAN = '{"plan_steps":["inspect"]}'
PASS = '{"verdicts":[true],"summary":"checked","suggestion":""}'
KEY = "offline-contract-input"


def provider(replies, calls):
    responses = iter(replies)

    async def send(request):
        calls.append(json.loads(request.content)["model"])
        response = next(responses)
        if callable(response):
            response = await response()
        if isinstance(response, int):
            return httpx.Response(response, text=KEY)
        text, usage = response
        data = {"choices": [{"message": {"content": text}}]}
        if usage is not None:
            data["usage"] = {"total_tokens": usage}
        return httpx.Response(200, json=data)

    return Client(MODELS, KEY, httpx.MockTransport(send))


async def process(store, run, client):
    worker = Worker(store)
    uid = worker.launch(run, client)
    await worker.jobs[uid]
    return store.run(uid)


def log(run):
    rows = [event["request"] for event in run["events"] if event["kind"] == "request"]
    assert len(rows) == run["requests"]
    assert KEY not in json.dumps(run)
    received = [row for row in rows if row["status"] == "received"]
    assert sum(row["tokens"] or 0 for row in received) == run["tokens"]
    assert sum(row["tokens"] is None for row in received) == run["missing_usage"]
    for row in rows:
        assert set(row) <= {"phase", "round", "status", "elapsed_ms", "tokens"}
        if row["status"] in {"received", "failed"}:
            assert isinstance(row["elapsed_ms"], int) and row["elapsed_ms"] >= 0
        if row["status"] != "received":
            assert "tokens" not in row
    return rows


def test_one_record_per_call_across_rounds(tmp_path):
    store = Store(tmp_path)
    calls = []
    client = provider([(PLAN, 2), ("first", None), (PASS, 0), ("second", 5), (PASS, 4)], calls)
    task = Task(instructions="Return the required text", required=["second"], rounds=2)
    done = asyncio.run(process(store, new_run(task, client), client))
    assert done["status"] == "completed" and done["best"] == 2
    rows = log(done)
    assert [(r["phase"], r["round"]) for r in rows] == [
        ("plan", 0),
        ("write", 1),
        ("review", 1),
        ("write", 2),
        ("review", 2),
    ]
    assert [r["tokens"] for r in rows] == [2, None, 0, 5, 4]
    assert [done["models"][r["phase"]] for r in rows] == calls
    summary = store.runs()[0]
    assert "events" not in summary
    assert (summary["requests"], summary["tokens"], summary["missing_usage"]) == (5, 11, 1)


@pytest.mark.parametrize("reply,status", [(429, "failed"), (("not a verdict", 3), "received")])
def test_review_failure_and_explicit_retry_have_distinct_rows(tmp_path, reply, status):
    calls = []
    client = provider([(PLAN, 1), ("answer", 2), reply, (PASS, 7)], calls)
    task = Task(instructions="review the response")
    failed = asyncio.run(process(Store(tmp_path), new_run(task, client), client))
    assert failed["status"] == "failed" and failed["stage"] == "review"
    prior = deepcopy(log(failed))
    assert [r["status"] for r in prior] == ["received", "received", status]
    done = asyncio.run(process(Store(tmp_path), failed, client))
    assert done["status"] == "completed"
    rows = log(done)
    assert rows[:3] == prior and len(rows) == 4
    assert rows[-1]["status"] == "received" and rows[-1]["tokens"] == 7
    assert [(r["phase"], r["round"]) for r in rows[-2:]] == [("review", 1)] * 2
    assert calls == ["planner", "writer", "critic", "critic"]


def test_cancel_before_dispatch_leaves_no_request(tmp_path):
    async def exercise():
        store = Store(tmp_path)
        worker = Worker(store)
        calls = []
        client = provider([], calls)
        uid = worker.launch(new_run(Task(instructions="text", mode="direct"), client), client)
        await worker.stop(uid)
        stopped = store.run(uid)
        assert stopped["status"] == "cancelled"
        assert not log(stopped) and not calls

    asyncio.run(exercise())


@pytest.mark.parametrize("stop", ["cancelled", "interrupted"])
def test_in_flight_stop_preserves_previous_receipts(tmp_path, stop):
    async def exercise():
        entered = asyncio.Event()

        async def block():
            entered.set()
            await asyncio.Event().wait()

        calls = []
        store = Store(tmp_path / "original")
        client = provider([(PLAN, 3), block, ("answer", None), (PASS, 7)], calls)
        worker = Worker(store)
        uid = worker.launch(new_run(Task(instructions="text"), client), client)
        await asyncio.wait_for(entered.wait(), 5)
        snapshot = store.run(uid)
        assert [row["status"] for row in log(snapshot)] == ["received", "pending"]
        await worker.stop(uid)
        if stop == "interrupted":
            # Start a separate database from the exact in-flight checkpoint.
            store = Store(tmp_path / "restored")
            store.update(snapshot)
            store.recover()
            store.recover()
        stopped = store.run(uid)
        assert stopped["status"] == stop
        prior = deepcopy(log(stopped))
        assert [r["status"] for r in prior] == ["received", stop]
        done = await process(store, stopped, client)
        assert log(done)[:2] == prior
        assert done["status"] == "completed" and done["requests"] == 4
        assert calls == ["planner", "writer", "writer", "critic"]

    asyncio.run(exercise())


@pytest.mark.parametrize("at", ["request", "stage", "done"])
@pytest.mark.parametrize("position", [1, 2, 3])
def test_checkpoint_write_failure_and_error_retry(tmp_path, monkeypatch, at, position):
    store = Store(tmp_path)
    persist = store.update
    faults = [at, "error"]

    def save(run):
        if (
            faults
            and run["events"]
            and run["events"][-1]["kind"] == faults[0]
            and (faults[0] == "error" or run["requests"] == position)
        ):
            faults.pop(0)
            raise OSError("private write failure")
        persist(run)

    monkeypatch.setattr(store, "update", save)
    calls = []
    client = provider([(PLAN, 3), ("answer", None), (PASS, 5)], calls)
    failed = asyncio.run(process(store, new_run(Task(instructions="text"), client), client))
    assert failed["status"] == "failed"
    assert not faults
    assert len(calls) == position - int(at == "request")
    prior = deepcopy(log(failed))
    assert len(prior) == len(calls) and all(r["status"] == "received" for r in prior)
    assert "private write failure" not in json.dumps(failed)
    done = asyncio.run(process(Store(tmp_path), failed, client))
    assert done["status"] == "completed" and done["requests"] == 3
    assert log(done)[: len(prior)] == prior
    assert [r["tokens"] for r in log(done)] == [3, None, 5]
    assert calls == ["planner", "writer", "critic"]
