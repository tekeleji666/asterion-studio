"""Exercise the optional MCP client and server over a real stdio pipe."""

import asyncio
import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest

from asterion.service import contact

mcp = pytest.importorskip("mcp", reason="Install the optional mcp extra to exercise stdio.")
ROOT = Path(__file__).parents[1]


@pytest.fixture
def workspace(tmp_path):
    home = tmp_path / "isolated"
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    env = {k: v for k, v in os.environ.items() if not k.startswith("ASTERION_")}
    cli = [
        sys.executable,
        "-m",
        "asterion",
        "serve",
        "--external-executors",
        "--port",
        str(port),
        "--home",
        str(home),
    ]
    job = subprocess.Popen(cli, env=env, cwd=ROOT)
    try:
        for _ in range(100):
            if contact(home, port=port):
                break
            assert job.poll() is None
            time.sleep(0.1)
        assert contact(home, port=port)
        yield home, f"http://127.0.0.1:{port}/api/"
    finally:
        if job.poll() is None:
            if not contact(home, port=port, stop=True):
                job.terminate()
            job.wait(timeout=12)


def test_stdio_bridge_lifecycle(workspace):
    home, url = workspace

    async def scenario():
        params = mcp.StdioServerParameters(
            command=sys.executable,
            args=["-m", "asterion", "mcp", "--home", str(home)],
            cwd=ROOT,
            env={"PYTHONUTF8": "1"},
        )
        async with (
            mcp.Client(params) as client,
            httpx.AsyncClient(base_url=url, headers={"X-Asterion": "1"}, trust_env=False) as web,
        ):
            listing = (await client.list_tools()).tools
            assert {t.name for t in listing} == {
                "asterion_" + name
                for name in (
                    "preview_task",
                    "check_output",
                    "start_run",
                    "join_run",
                    "read_step",
                    "submit_reply",
                )
            }
            assert all(t.output_schema and t.annotations for t in listing)
            assert not (await web.get("settings")).json()["ready"]

            async def tool(name, *, error=False, **args):
                result = await client.call_tool("asterion_" + name, args)
                assert bool(result.is_error) == error, str(result.content)[:240]
                return result.content[0].text if error else result.structured_content

            task = {"instructions": "x" * 14000, "required": ["ok"], "criteria": ["one"]}
            first = await tool("preview_task", task=task)
            p = first["content"]
            assert p["has_more"] and first["max_steps"] == 5
            later = await tool("preview_task", task=task, offset=p["next_offset"])
            assert not later["content"]["has_more"]
            assert json.loads(p["text"] + later["content"]["text"])["说明"] == task["instructions"]
            result = await tool("check_output", candidate={"task": task, "output": "bad"})
            assert not result["passed"] and (await web.get("runs")).json() == []
            grounded = {
                "instructions": "x",
                "format": "json",
                "criteria": ["amount", "style"],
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
                "confirm_unverified": True,
            }
            bad = await tool("check_output", candidate={"task": grounded, "output": '{"n":0.4}'})
            assert not bad["passed"] and bad["unchecked"] == ["style"]
            assert bad["checks"][-1]["expected"] == "0.3" and bad["checks"][-1]["actual"] == "0.4"
            await tool("preview_task", task={**grounded, "files": []}, error=True)
            await tool("start_run", task={**grounded, "files": []}, error=True)
            assert (await web.get("runs")).json() == []
            g = await tool("start_run", task=grounded)
            for answer in [
                "plan",
                '{"n":0.3}',
                json.dumps({"verdicts": [False, True], "summary": "test", "suggestion": ""}),
            ]:
                assert g["measurements"] == [] and not g["evidence"] and not g["stop_reason"]
                g = await tool("submit_reply", run_id=g["run_id"], step_id=g["step_id"], answer=answer)
            assert (
                g["status"] == "needs_review"
                and g["conflicts"] == [1]
                and g["pending_confirmation"] == [2]
            )
            assert g["stop_reason"] == "confirmation"
            assert g["measurements"] == [
                {
                    "name": "amount",
                    "target": "/n",
                    "basis": "s.csv · 选中 2/2 行 · n 合计",
                    "expected": "0.3",
                    "actual": "0.3",
                    "ok": True,
                }
            ]
            decided = await web.post(
                "runs/" + g["run_id"] + "/decision",
                json={"round": 1, "flags": [True], "reason": "勿发送本机判断理由"},
            )
            assert decided.status_code == 200
            final = await tool("read_step", run_id=g["run_id"])
            assert final["passed"] and final["pending_confirmation"] == []
            assert final["measurements"] == g["measurements"]
            assert "勿发送本机判断理由" not in json.dumps(final, ensure_ascii=False)
            assert not {"checks", "task", "decision", "versions", "lease", "revisions"} & final.keys()
            fail = await tool("start_run", task={**grounded, "mode": "direct"})
            bad_result = await tool(
                "submit_reply", run_id=fail["run_id"], step_id=fail["step_id"], answer='{"n":0.4}'
            )
            assert bad_result["status"] == "needs_review" and not bad_result["passed"]
            assert bad_result["failed_checks"] == 1
            assert bad_result["measurements"] == [
                {**g["measurements"][0], "ok": False, "actual": "0.4"}
            ]
            unknown = await tool("read_step", run_id="a" * 32, error=True)
            assert "Unknown run" in unknown
            r = await tool("start_run", task=task)
            uid = r["run_id"]
            assert r["phase"] == "plan" and r["status"] == "waiting"
            assert "lease" not in r
            args = {"run_id": uid, "step_id": r["step_id"], "answer": "p"}
            step = await tool("submit_reply", **args)
            assert step["phase"] == "write"
            assert "步骤" in await tool("submit_reply", error=True, **args)
            check = await tool("submit_reply", run_id=uid, step_id=step["step_id"], answer="ok")
            assert check["phase"] == "review"
            done = await tool(
                "submit_reply",
                run_id=uid,
                step_id=check["step_id"],
                answer=json.dumps({"verdicts": [True], "summary": "fine", "suggestion": ""}),
            )
            assert done["status"] == "completed" and done["passed"] and done["content"]["text"] == "ok"
            assert (await web.get("runs/" + uid)).json()["requests"] == 0
            other = (
                await web.post(
                    "runs", headers={"X-Engine": "manual"}, json={"instructions": "x", "mode": "direct"}
                )
            ).json()["id"]
            assert "Unknown run" in await tool("read_step", run_id=other, error=True)
            for _ in range(80):
                if (await web.get("runs/" + other)).json()["status"] == "waiting":
                    break
                await asyncio.sleep(0.015)
            path = "runs/" + other + "/share"
            code = (await web.post(path)).json()["code"]
            joined = await tool("join_run", code=code)
            assert joined["run_id"] == other and joined["phase"] == "write"
            assert "交接码" in await tool("join_run", code=code, error=True)
            assert (await tool("read_step", run_id=other))["step_id"] == joined["step_id"]
            assert (await web.delete(path)).status_code == 200
            assert "授权" in await tool("read_step", run_id=other, error=True)
            assert "授权" in await tool(
                "submit_reply", run_id=other, step_id=joined["step_id"], answer="x", error=True
            )
            assert (await web.get("runs/" + other)).json()["status"] == "waiting"

            # Never count an unreviewed draft as a finished round.
            adaptive = {
                "instructions": "propose",
                "required": ["exact"],
                "rounds": 20,
                "strategy": "adaptive",
                "patience": 2,
            }
            assert (await tool("preview_task", task=adaptive))["max_steps"] == 41
            entry = await tool("start_run", task=adaptive)
            review_text = json.dumps({"summary": "missing", "suggestion": "retry", "verdicts": [False]})
            for n, answer in enumerate(["plan", "a", review_text, "b", review_text, "c", review_text]):
                assert entry["status"] == "waiting"
                completed = max(0, (n - 1) // 2)
                assert entry["iteration"] == {
                    "max_rounds": 20,
                    "patience": 2,
                    "completed_rounds": completed,
                    "stale": max(0, completed - 1),
                }
                entry = await tool(
                    "submit_reply", run_id=entry["run_id"], step_id=entry["step_id"], answer=answer
                )
            assert entry["stop_reason"] == "stalled" and not entry["passed"]
            assert entry["iteration"]["completed_rounds"] == 3 and entry["iteration"]["stale"] == 2
            assert entry["best_round"] == 1 and entry["status"] == "needs_review"
            assert not (await web.get("runs/" + entry["run_id"])).json()["requests"]

    asyncio.run(scenario())


@pytest.mark.parametrize("status", ["completed", "needs_review", "waiting", "interrupted"])
def test_result_projection_is_bounded_and_only_for_selected_result(tmp_path, monkeypatch, status):
    from asterion import bridge as b

    uid = "a" * 32
    origin = "http://127.0.0.1:12345"
    bridge = b.Bridge(tmp_path)
    bridge.grants[uid] = (origin, "private-lease")
    monkeypatch.setattr(b, "endpoint", lambda _: origin)
    row = {
        "name": "判断",
        "source": "material",
        "ok": True,
        "expected": "期" * 500,
        "actual": "实" * 500,
        "basis": "据" * 2000,
        "detail": "private-detail",
        "target": "/v",
    }
    selected = {
        "output": "成品",
        "checks": [{"source": "extension", "ok": True, "name": "private-check"}] + [row] * 15,
        "ok": status == "completed",
        "evidence": "证" * 2400,
        "decision": {"reason": "private-reason"},
        "equivalent_to": 1,
        "metric": {"name": "用时", "value": 20, "direction": "min", "debug": "private-debug"},
    }
    run = {
        "status": status,
        "stage": "done",
        "versions": [{"output": "private-other"}, selected],
        "best": 2,
        "stop_reason": "goal",
        "task": {"files": ["private-files"]},
        "revisions": [{"feedback": "private-feedback"}],
        "error": "private-error" if status == "interrupted" else "",
    }
    if status == "waiting":
        run.update(
            handoff={"id": "b" * 32, "round": 3, "phase": "write", "content": "任务", "system": "交付"}
        )

    async def fake_request(url, path, *, lease):
        assert (url, path, lease) == (origin, uid, "private-lease")
        return run

    monkeypatch.setattr(bridge, "request", fake_request)
    result = asyncio.run(bridge.progress(uid))
    assert "private-" not in result.model_dump_json()
    assert result.metric == {"name": "用时", "value": 20, "direction": "min"}
    if status in ("completed", "needs_review"):
        assert len(result.measurements) == 12
        assert len(result.evidence) == 2000 and result.evidence.endswith("…")
        assert len(result.measurements[0].expected) == len(result.measurements[0].actual) == 160
        assert len(result.measurements[0].basis) == 1200
        assert result.equivalent_to == 1 and result.best_round == 2
        assert result.content.text == "成品" and result.stop_reason == "goal"
    else:
        assert result.measurements == [] and not result.evidence
        assert result.equivalent_to is None and result.stop_reason is None


def test_result_without_optional_fields_from_older_workspace(tmp_path, monkeypatch):
    from asterion import bridge as b

    uid = "c" * 32
    origin = "http://127.0.0.1:12345"
    bridge = b.Bridge(tmp_path)
    monkeypatch.setattr(b, "endpoint", lambda _: origin)
    sent = []

    async def fake_request(url, path, payload=None, lease=""):
        if path == "start":
            sent.append(payload)
            return {"id": uid, "lease": "lease"}
        assert path == uid and lease == "lease"
        return {
            "status": "completed",
            "stage": "done",
            "versions": [{"output": "done", "checks": [], "ok": True}],
            "best": 1,
            "error": "",
        }

    monkeypatch.setattr(bridge, "request", fake_request)
    body = {"instructions": "task", "goal": None, "unordered_arrays": []}
    result = asyncio.run(bridge.attach("start", body))
    assert sent == [{"instructions": "task"}]
    assert "goal" in body and body["unordered_arrays"] == []
    active = {"instructions": "task", "format": "json", "unordered_arrays": ["/rows"]}
    asyncio.run(bridge.attach("start", active))
    assert sent[-1] == active
    assert result.content.text == "done" and result.passed
    assert not result.measurements and not result.evidence
    assert result.stop_reason is None and result.equivalent_to is None


def test_pending_revision_returns_requested_candidate_even_when_ranked_second(tmp_path, monkeypatch):
    from asterion import bridge as b
    from asterion.sharing import observation

    origin = "http://127.0.0.1:12345"
    uid = "a" * 32
    service = b.Bridge(tmp_path)
    service.grants[uid] = (origin, "lease")
    monkeypatch.setattr(b, "endpoint", lambda _: origin)
    run = {
        "status": "needs_review",
        "stage": "done",
        "best": 1,
        "versions": [
            {"output": "private-original", "checks": [{"ok": True}], "ok": False},
            {
                "output": "revised",
                "checks": [
                    {
                        "source": "revision",
                        "name": "length",
                        "ok": True,
                        "detail": "64",
                        "other": "private-raw",
                    }
                ],
                "effective": [True, None],
                "ok": False,
                "decision": {"reason": "private-reason"},
            },
        ],
        "revisions": [{"round": 2, "feedback": "private-feedback"}],
    }

    async def get(*args, **kwargs):
        data = observation(run)
        assert "private-" not in json.dumps(data)
        return data

    monkeypatch.setattr(service, "request", get)
    pending = asyncio.run(service.progress(uid))
    assert (
        pending.content.text == "revised" and pending.candidate_round == 2 and pending.best_round == 1
    )
    assert pending.pending_confirmation == [2] and pending.revision_checks[0].detail == "64"
    assert pending.failed_checks == 0 and not pending.passed
    run.update(status="completed", best=2)
    run["versions"][1].update(ok=True, effective=[True, True])
    approved = asyncio.run(service.progress(uid))
    assert approved.passed and approved.best_round == approved.candidate_round == 2
    assert approved.content.text == pending.content.text
