"""Offline worker durability through stop, crash recovery, and failed checkpoints."""

import asyncio
import json
from contextlib import suppress

import pytest

from asterion import Assessment, Extension
from asterion.model import Answer
from asterion.storage import Store
from asterion.tasks import Task
from asterion.worker import Worker, new_run
from asterion.workflow import Workflow

VERDICT = json.dumps({"verdicts": [True], "summary": "pass", "suggestion": ""})


class OfflineClient:
    class cfg:
        model = "unit"
        protocol = "unit"
        endpoint = "offline"

        @staticmethod
        def roles(direct):
            return {"write": "unit"} if direct else dict.fromkeys(("plan", "write", "review"), "unit")

    def __init__(self, invalid=None):
        self.calls = []
        self.invalid = invalid

    async def ask(self, *_args, phase):
        self.calls.append(phase)
        if self.invalid == phase and self.calls.count(phase) == 1:
            return Answer("{}", 2)
        return {
            "plan": Answer("accepted plan", 3),
            "write": Answer("accepted body", None),
            "review": Answer(VERDICT, 7),
        }[phase]


async def settled(worker, key):
    await worker.jobs[key]
    await asyncio.sleep(0)
    return worker.store.run(key)


async def waiting_for(worker, phase, extension=None):
    task = Task(instructions="private durability test", mode="review")
    key = worker.launch(new_run(task, None, extension, manual=True), None, extension)
    saved = await settled(worker, key)
    for expected, answer in (("plan", "make a plan"), ("write", "first answer")):
        if phase == expected:
            break
        assert saved["handoff"]["phase"] == expected
        worker.launch(saved, None, extension, reply=answer)
        saved = await settled(worker, key)
    assert saved["status"] == "waiting" and saved["handoff"]["phase"] == phase
    return saved


@pytest.mark.parametrize("interruption", ["stop", "recover"])
@pytest.mark.parametrize(
    "phase,answer", [("plan", "accepted plan"), ("write", "accepted body"), ("review", VERDICT)]
)
def test_reply_preserved_before_async_start(tmp_path, phase, answer, interruption):
    async def scenario():
        store = Store(tmp_path)
        worker = Worker(store)
        waiting = await waiting_for(worker, phase)
        key = waiting["id"]
        worker.launch(waiting, None, reply=answer)
        assert store.run(key)["status"] == "running"
        if interruption == "stop":
            await worker.stop(key)
        else:
            job = worker.jobs[key]
            job.cancel()
            with suppress(asyncio.CancelledError):
                await job
            store.recover()
        saved = store.run(key)
        assert saved["status"] == ("cancelled" if interruption == "stop" else "interrupted")
        assert saved["pending_reply"] == {"step_id": waiting["handoff"]["id"], "answer": answer}
        assert "pending_reply" not in store.runs()[0]
        worker = Worker(Store(tmp_path))
        worker.launch(saved, None)
        done = await settled(worker, key)
        assert "pending_reply" not in done and "pending_output" not in done
        assert done["requests"] == done["tokens"] == 0
        if phase == "plan":
            assert done["plan"] == answer and done["handoff"]["phase"] == "write"
            assert not done["versions"]
        elif phase == "write":
            assert done["handoff"]["phase"] == "review"
            assert [v["output"] for v in done["versions"]] == [answer]
        else:
            assert done["status"] == "completed" and len(done["versions"]) == 1
            assert done["versions"][0]["review"]["summary"] == "pass"
        assert (
            sum("已提交答复" in e["title"] for e in done["events"])
            == {"plan": 1, "write": 2, "review": 3}[phase]
        )

    asyncio.run(scenario())


def test_failed_write_checkpoint_rolls_back_uncommitted_step(tmp_path, monkeypatch):
    async def scenario():
        store = Store(tmp_path)
        worker = Worker(store)
        waiting = await waiting_for(worker, "write")
        key = waiting["id"]
        actual_update = store.update
        fault = True

        def update(run):
            nonlocal fault
            if run["versions"] and fault:
                fault = False
                raise OSError("secret temporary write failure")
            actual_update(run)

        monkeypatch.setattr(store, "update", update)
        worker.launch(waiting, None, reply="accepted body")
        failed = await settled(worker, key)
        assert not fault and failed["status"] == "failed"
        assert failed["stage"] == "verify" and failed["pending_output"] == "accepted body"
        assert "pending_reply" not in failed and not failed["versions"]
        assert "secret" not in failed["error"]
        worker.launch(failed, None)
        done = await settled(worker, key)
        assert done["status"] == "waiting" and done["handoff"]["phase"] == "review"
        assert [v["output"] for v in done["versions"]] == ["accepted body"]
        assert done["requests"] == 0 and "pending_output" not in done

    asyncio.run(scenario())


def test_unencodable_plugin_evidence_keeps_generated_output(tmp_path):
    async def scenario():
        store = Store(tmp_path)
        worker = Worker(store)
        assess_count = 0

        def assess(_task, _context, _answer):
            nonlocal assess_count
            assess_count += 1
            return Assessment(evidence="bad\ud800" if assess_count == 1 else "good")

        ext = Extension("test", "1", "Offline extension", assess)
        waiting = await waiting_for(worker, "write", ext)
        key = waiting["id"]
        worker.launch(waiting, None, ext, reply="accepted body")
        failed = await settled(worker, key)
        assert failed["status"] == "failed" and failed["stage"] == "verify"
        assert failed["pending_output"] == "accepted body" and not failed["versions"]
        assert "bad" not in failed["error"] and "pending_reply" not in failed
        assert "pending_output" not in store.runs()[0]
        worker.launch(failed, None, ext)
        done = await settled(worker, key)
        assert done["status"] == "waiting" and done["handoff"]["phase"] == "review"
        assert done["versions"][0]["evidence"] == "good" and assess_count == 2
        assert done["requests"] == 0 and len(done["versions"]) == 1

    asyncio.run(scenario())


def test_manual_reply_survives_failure_during_preparation(tmp_path, monkeypatch):
    async def scenario():
        store = Store(tmp_path)
        worker = Worker(store)
        ext = Extension("test", "1", "Offline extension", lambda *_: Assessment())
        waiting = await waiting_for(worker, "plan", ext)
        key = waiting["id"]
        actual_prepare = Workflow.prepare_step

        def crash(_self):
            raise RuntimeError("private preparation error")

        monkeypatch.setattr(Workflow, "prepare_step", crash)
        worker.launch(waiting, None, ext, reply="accepted plan")
        failed = await settled(worker, key)
        assert failed["status"] == "failed" and failed["stage"] == "prepare"
        assert failed["pending_reply"]["answer"] == "accepted plan"
        assert not failed["plan"] and "private" not in failed["error"]
        monkeypatch.setattr(Workflow, "prepare_step", actual_prepare)
        worker.launch(failed, None, ext)
        done = await settled(worker, key)
        assert done["plan"] == "accepted plan" and done["handoff"]["phase"] == "write"
        assert "pending_reply" not in done and done["requests"] == 0

    asyncio.run(scenario())


@pytest.mark.parametrize("has_reply", [False, True])
def test_pending_output_takes_priority_on_recovery(tmp_path, has_reply):
    async def scenario():
        store = Store(tmp_path)
        worker = Worker(store)
        waiting = await waiting_for(worker, "write")
        key = waiting["id"]
        waiting.update(status="interrupted", stage="verify", pending_output="saved output")
        if has_reply:
            waiting["pending_reply"] = {"step_id": waiting["handoff"]["id"], "answer": "old reply"}
        store.update(waiting)
        worker.launch(store.run(key), None)
        done = await settled(worker, key)
        assert done["status"] == "waiting" and done["handoff"]["phase"] == "review"
        assert [v["output"] for v in done["versions"]] == ["saved output"]
        assert "pending_output" not in done and "pending_reply" not in done
        assert done["requests"] == 0

    asyncio.run(scenario())


@pytest.mark.parametrize("phase,answer", [("plan", "accepted plan"), ("review", VERDICT)])
def test_failed_checkpoint_retains_pending_reply(tmp_path, monkeypatch, phase, answer):
    async def scenario():
        store = Store(tmp_path)
        worker = Worker(store)
        waiting = await waiting_for(worker, phase)
        key = waiting["id"]
        before = store.run(key)
        actual_update = store.update
        fault = True

        def update(run):
            nonlocal fault
            if fault and run["events"][-1]["kind"] == "done" and not run.get("handoff"):
                fault = False
                raise OSError("secret temporary write failure")
            actual_update(run)

        monkeypatch.setattr(store, "update", update)
        worker.launch(waiting, None, reply=answer)
        failed = await settled(worker, key)
        assert not fault and failed["status"] == "failed" and failed["stage"] == phase
        assert failed["pending_reply"] == {"step_id": before["handoff"]["id"], "answer": answer}
        assert failed["handoff"] == before["handoff"]
        assert failed["plan"] == before["plan"] and failed["versions"] == before["versions"]
        worker.launch(failed, None)
        done = await settled(worker, key)
        assert "pending_reply" not in done and done["requests"] == 0
        if phase == "plan":
            assert done["plan"] == answer and done["handoff"]["phase"] == "write"
        else:
            assert done["status"] == "completed" and len(done["versions"]) == 1
            assert done["versions"][0]["review"]["summary"] == "pass"

    asyncio.run(scenario())


def test_reply_bound_to_the_original_handoff(tmp_path):
    async def scenario():
        store = Store(tmp_path)
        worker = Worker(store)
        waiting = await waiting_for(worker, "plan")
        key = waiting["id"]
        waiting.update(status="interrupted", pending_reply={"step_id": "old", "answer": "wrong plan"})
        store.update(waiting)
        worker.launch(store.run(key), None)
        failed = await settled(worker, key)
        assert failed["status"] == "failed" and not failed["plan"]
        assert failed["handoff"] == waiting["handoff"]
        assert not failed["versions"] and "wrong plan" not in failed["error"]

    asyncio.run(scenario())


@pytest.mark.parametrize("phase", ["plan", "write", "review"])
@pytest.mark.parametrize("point", ["receipt", "done"])
def test_paid_response_survives_a_failed_checkpoint(tmp_path, monkeypatch, phase, point):
    async def scenario():
        store = Store(tmp_path)
        worker = Worker(store)
        client = OfflineClient()
        task = Task(instructions="private durability test", mode="review")
        actual_update = store.update
        fault = True

        def update(run):
            nonlocal fault
            if fault and run["events"]:
                received = (
                    "pending_output" in run
                    if phase == "write"
                    else run.get("pending_response", {}).get("phase") == phase
                )
                completed = run["events"][-1]["kind"] == "done" and run["stage"] == (
                    "verify" if phase == "write" else phase
                )
                if (point == "receipt" and received) or (point == "done" and completed):
                    fault = False
                    raise OSError("private temporary write error")
            actual_update(run)

        monkeypatch.setattr(store, "update", update)
        key = worker.launch(new_run(task, client), client)
        failed = await settled(worker, key)
        assert not fault and failed["status"] == "failed"
        assert "private" not in failed["error"]
        if phase == "write":
            assert failed["pending_output"] == "accepted body" and failed["stage"] == "verify"
            assert not failed["versions"]
        else:
            assert failed["pending_response"] == {
                "phase": phase,
                "round": 0 if phase == "plan" else 1,
                "answer": "accepted plan" if phase == "plan" else VERDICT,
            }
            assert (not failed["plan"]) if phase == "plan" else failed["versions"][0]["review"] is None
        assert "pending_output" not in store.runs()[0] and "pending_response" not in store.runs()[0]
        assert failed["requests"] == len(client.calls) == {"plan": 1, "write": 2, "review": 3}[phase]
        assert failed["tokens"] == (10 if phase == "review" else 3)
        assert failed["missing_usage"] == int(phase != "plan")
        worker = Worker(Store(tmp_path))
        worker.launch(store.run(key), client)
        done = await settled(worker, key)
        assert done["status"] == "completed" and len(done["versions"]) == 1
        assert done["plan"] == "accepted plan" and done["versions"][0]["output"] == "accepted body"
        assert done["versions"][0]["review"]["summary"] == "pass"
        assert done["requests"] == 3 and done["tokens"] == 10 and done["missing_usage"] == 1
        assert client.calls == ["plan", "write", "review"]
        assert "pending_output" not in done and "pending_response" not in done

    asyncio.run(scenario())


@pytest.mark.parametrize("phase", ["plan", "review"])
def test_invalid_paid_response_is_not_replayed(tmp_path, phase):
    async def scenario():
        store = Store(tmp_path)
        worker = Worker(store)
        client = OfflineClient(invalid=phase)
        task = Task(instructions="private durability test", mode="review")
        key = worker.launch(new_run(task, client), client)
        failed = await settled(worker, key)
        assert failed["status"] == "failed" and failed["stage"] == phase
        assert "pending_response" not in failed and "pending_output" not in failed
        assert failed["requests"] == len(client.calls) == (1 if phase == "plan" else 3)
        worker.launch(failed, client)
        done = await settled(worker, key)
        assert done["status"] == "completed" and len(done["versions"]) == 1
        assert client.calls.count(phase) == 2 and done["requests"] == len(client.calls) == 4
        assert done["tokens"] == 12 and done["missing_usage"] == 1

    asyncio.run(scenario())


def test_clean_receipt_survives_a_second_transient_write_failure(tmp_path, monkeypatch):
    async def scenario():
        store = Store(tmp_path)
        worker = Worker(store)
        client = OfflineClient()
        task = Task(instructions="private durability test", mode="direct")
        actual_update = store.update
        failures = 0

        def update(run):
            nonlocal failures
            if "pending_output" in run and failures < 2:
                failures += 1
                raise OSError("private temporary write error")
            actual_update(run)

        monkeypatch.setattr(store, "update", update)
        key = worker.launch(new_run(task, client), client)
        failed = await settled(worker, key)
        assert failures == 2 and failed["status"] == "failed"
        assert failed["pending_output"] == "accepted body" and not failed["versions"]
        assert failed["requests"] == failed["missing_usage"] == 1 and failed["tokens"] == 0
        worker.launch(failed, client)
        done = await settled(worker, key)
        assert done["status"] == "completed" and done["versions"][0]["output"] == "accepted body"
        assert client.calls == ["write"] and done["requests"] == 1 and done["missing_usage"] == 1

    asyncio.run(scenario())


def test_uncommitted_request_event_is_not_counted_or_dispatched(tmp_path, monkeypatch):
    async def scenario():
        store = Store(tmp_path)
        worker = Worker(store)
        client = OfflineClient()
        task = Task(instructions="private durability test", mode="direct")
        actual_update = store.update
        fault = True

        def update(run):
            nonlocal fault
            if fault and run["events"] and run["events"][-1]["kind"] == "request":
                fault = False
                raise OSError("private temporary write error")
            actual_update(run)

        monkeypatch.setattr(store, "update", update)
        key = worker.launch(new_run(task, client), client)
        failed = await settled(worker, key)
        assert not fault and failed["status"] == "failed"
        assert failed["requests"] == 0 and not client.calls
        assert "pending_output" not in failed and "pending_response" not in failed
        worker.launch(failed, client)
        done = await settled(worker, key)
        assert done["status"] == "completed" and done["requests"] == 1 and client.calls == ["write"]

    asyncio.run(scenario())
