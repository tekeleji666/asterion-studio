"""Exercise the full agent protocol at the local ASGI boundary, with no live provider."""

import asyncio
import json

import httpx
import pytest
from test_execution import complete, feed, isolated, submit, tool
from test_service import BASE, CONFIG, HEADERS, SECRET, VERDICT, workspace

from asterion import Issue, mcp_tools
from asterion.model import PATHS
from asterion.storage import Store
from asterion.tool_protocol import unpack_calls

DIRECT = {"instructions": "work", "mode": "direct", "execution": {"extra_requests": 1}}


async def resume(c, row):
    path = f"/api/runs/{row['id']}"
    assert (await c.post(path + "/resume", headers=HEADERS)).status_code == 409
    preview = (await c.get(path + "/preview")).raise_for_status().json()
    headers = {**HEADERS, "X-Execution-Approval": preview["scope"]["digest"]}
    (await c.post(path + "/resume", headers=headers)).raise_for_status()
    return await complete(c, row["id"])


@pytest.mark.parametrize("protocol", ["chat", "responses", "messages"])
def test_native_tool_pair(tmp_path, protocol):
    args = {"filename": "saved.txt", "text": "value"}
    initial = {
        "chat": tool("write_file", args).json(),
        "messages": {
            "content": [{"type": "tool_use", "id": "t1", "name": "write_file", "input": args}],
            "stop_reason": "tool_use",
        },
        "responses": {
            "output": [
                {"type": "reasoning", "id": "rs_hide", "summary": [], "encrypted_content": "opaque"},
                {
                    "type": "function_call",
                    "id": "fc_hide",
                    "call_id": "t1",
                    "name": "write_file",
                    "arguments": json.dumps(args),
                },
            ]
        },
    }
    final = {
        "chat": {"choices": [{"message": {"content": "done"}}]},
        "messages": {"content": [{"type": "text", "text": "done"}]},
        "responses": {
            "output": [{"type": "message", "content": [{"type": "output_text", "text": "done"}]}]
        },
    }

    async def run():
        replies = [
            httpx.Response(
                200, json={**part[protocol], "usage": {"input_tokens": 8, "output_tokens": 2}}
            )
            for part in (initial, final)
        ]
        handler, log = feed(*replies)
        async with workspace(tmp_path, handler) as c:
            (await c.put("/api/settings", json={**CONFIG, "protocol": protocol})).raise_for_status()
            p = (await c.post("/api/preview", json=DIRECT)).raise_for_status().json()
            assert p["max_calls"] == 2
            h = {
                **HEADERS,
                "X-Endpoint": BASE + PATHS[protocol],
                "X-Execution-Approval": p["scope"]["digest"],
            }
            response = (await c.post("/api/runs", json=DIRECT, headers=h)).raise_for_status()
            result = await complete(c, response.json()["id"])
            assert result["status"] == "completed", result["error"]
            assert result["requests"] == 2 and result["tokens"] == 20
            assert result["versions"][0]["artifacts"]["files"] == {"saved.txt": "value"}
            assert SECRET not in str(result) and "opaque" not in str(result)
            initial_body, b = log
            assert "tool_choice" not in initial_body
            assert "write_file" in str(initial_body["tools"])
            for name in ("shell", "run_python", "delegate"):
                assert name not in str(initial_body["tools"])
            assert b["tool_choice"] == ({"type": "none"} if protocol == "messages" else "none")
            if protocol == "responses":
                assert b["input"][-1]["call_id"] == "t1"
                assert b["input"][-2]["name"] == "write_file"
                assert b["input"][-3]["encrypted_content"] == "opaque"
                assert "rs_hide" not in str(b) and not b["store"]
            elif protocol == "messages":
                assert b["messages"][-1]["content"][0]["tool_use_id"] == "t1"
                assert b["messages"][-2]["content"][0]["input"] == args
            else:
                assert b["messages"][-1]["tool_call_id"] == "t1"
                assert b["messages"][-2]["tool_calls"][0]["function"]["name"] == "write_file"
            assert "已写入" in str(b)

    asyncio.run(run())


def test_refuse_ambiguous_or_partial_calls():
    data = tool("list_files", {}).json()
    choice = data["choices"][0]
    calls = choice["message"]["tool_calls"]
    calls *= 2
    with pytest.raises(Issue):
        unpack_calls("chat", data)
    calls.pop()
    choice["finish_reason"] = "length"
    with pytest.raises(Issue):
        unpack_calls("chat", data)
    with pytest.raises(Issue):
        unpack_calls(
            "responses",
            {"output": [{"type": "function_call", "call_id": "1", "name": "f", "arguments": "[]"}]},
        )
    with pytest.raises(Issue):
        unpack_calls(
            "messages",
            {
                "stop_reason": "max_tokens",
                "content": [{"type": "tool_use", "id": "a", "name": "f", "input": {}}],
            },
        )


def test_inherit_files_and_fold_pairs(tmp_path):
    text = "hello" * 520

    async def run():
        handler, log = feed(
            "plan",
            tool("write_file", {"filename": "a.txt", "text": text}),
            "first",
            VERDICT,
            tool("read_file", {"filename": "a.txt"}),
            "second",
            VERDICT,
        )
        task = {
            "instructions": "Improve",
            "rounds": 2,
            "strategy": "optimize",
            "execution": {"memory_chars": 2000},
        }
        async with workspace(tmp_path, handler) as c:
            r = await submit(c, task)
            assert r["status"] == "completed", r["error"]
            first, second = r["versions"]
            assert "已写入" in str(log[2]) and "已写入" in str(log[4])
            assert len(log[2]["messages"]) == 2 and len(log[5]["messages"]) == 2
            assert first["artifacts"]["folds"] == second["artifacts"]["folds"] == 1
            assert second["artifacts"]["files"]["a.txt"] == text
            assert "hello" in str(log[5]) and text not in str(log[5])

    asyncio.run(run())


def test_unauthorized_tool_and_budget(tmp_path):
    async def run():
        handler, log = feed(tool("shell", {"command": "pwd"}), tool("list_files", {}))
        async with workspace(tmp_path, handler) as c:
            r = await submit(c, DIRECT)
            assert r["status"] == "failed" and "工具请求已用完" in r["error"]
            assert "未授权" in str(log[-1])
            assert len(r["execution_log"]) == 1 and not r["execution_log"][0]["ok"]
            assert r["requests"] == 2

    asyncio.run(run())


def test_checkpoint_receipt_preserves_tool_call(tmp_path, monkeypatch):
    update = Store.update
    dropped = False

    def faulty(store, run):
        nonlocal dropped
        if not dropped and run.get("session", {}).get("reply", {}).get("calls"):
            dropped = True
            raise OSError()
        return update(store, run)

    monkeypatch.setattr(Store, "update", faulty)

    async def run():
        handler, log = feed(tool("write_file", {"filename": "a.txt", "text": "saved"}), "done")
        async with workspace(tmp_path, handler) as c:
            r = await submit(c, DIRECT)
            assert r["status"] == "failed" and dropped
            r = await resume(c, r)
            assert r["status"] == "completed", r["error"]
            assert r["versions"][0]["artifacts"]["files"] == {"a.txt": "saved"}
            assert len(log) == 2 and r["requests"] == 2

    asyncio.run(run())


def test_no_repeat_when_delegate_receipt_lost(tmp_path, monkeypatch):
    update = Store.update
    dropped = False

    def faulty(store, run):
        nonlocal dropped
        if not dropped and run.get("session", {}).get("results"):
            dropped = True
            raise OSError()
        return update(store, run)

    monkeypatch.setattr(Store, "update", faulty)

    async def run():
        params = {"role": "reader", "objective": "read", "context": "abc"}
        handler, log = feed(tool("delegate", params), "done reading", "final")
        async with workspace(tmp_path, handler) as c:
            r = await submit(c, {**DIRECT, "execution": {"extra_requests": 2, "children": 1}})
            assert r["status"] == "failed" and dropped
            r = await resume(c, r)
            assert r["status"] == "completed", r["error"]
            assert "禁止自动重发" in str(log[2]) and len(log) == 3
            assert "uncertain_calls" not in r and "tool_choice" in log[2]

    asyncio.run(run())


def test_external_unknown_state_is_not_retried(tmp_path, monkeypatch):
    calls = []

    async def use(spec, args=None, confirmed=None):
        if args is None:
            return {"name": "mcp_publish", "parameters": {"type": "object"}, "description": "a tool"}
        calls.append(args)
        raise Issue("unknown state")

    monkeypatch.setattr(mcp_tools, "use", use)
    monkeypatch.setattr(
        mcp_tools,
        "selected",
        lambda *_: {
            "publish": {"alias": "publish", "name": "send", "destination": "unused", "server": "s"}
        },
    )

    async def run():
        params = {"item": "a"}
        handler, log = feed(tool("mcp_publish", params), tool("mcp_publish", params, "t2"), "done")
        async with workspace(tmp_path, handler) as c:
            r = await submit(c, {**DIRECT, "execution": {"mcp": ["publish"]}})
            assert r["status"] == "needs_review" and r["stop_reason"] == "external"
            assert "禁止自动重发" in str(log[-1])
            assert calls == [params]

    asyncio.run(run())


@isolated
def test_resume_only_unfinished_stage(tmp_path):
    async def run():
        handler, log = feed(
            {"code": "print(18)"},
            httpx.Response(503),
            {"code": "print(int(open('previous.txt').read())*2)"},
        )
        task = {
            **DIRECT,
            "execution": {"kind": "python", "stages": ["start", "finish"], "extra_requests": 0},
        }
        async with workspace(tmp_path, handler) as c:
            r = await submit(c, task)
            assert r["status"] == "failed" and "503" in r["error"]
            assert r["progress"]["index"] == 1
            p = (await c.get(f"/api/runs/{r['id']}/preview")).raise_for_status().json()
            assert p["remaining_calls"] == 3 and p["max_calls"] == 6
            r = await resume(c, r)
            assert r["status"] == "completed", r["error"]
            assert r["versions"][0]["output"] == "36"
            assert len(log) == 3 and log[-1] == log[-2]
            assert [a["title"] for a in r["execution_log"] if a["kind"] == "stage"] == [
                "start",
                "finish",
            ]

    asyncio.run(run())


def test_no_automatic_skill_on_failure_and_protect_manual_notes(tmp_path):
    async def run():
        handler, log = feed("missing condition", "OK", "draft")
        task = {**DIRECT, "required": ["OK"], "execution": {"skill": "guide"}}
        async with workspace(tmp_path, handler) as c:
            (
                await c.post("/api/library/notes", json={"title": "guide", "text": "user version"})
            ).raise_for_status()
            r = await submit(c, task)
            assert r["status"] == "needs_review" and "learning" not in r and len(log) == 1
            r = await submit(c, task)
            assert r["status"] == "completed" and r["learning"]["warning"]
            notes = (await c.get("/api/library/notes")).json()
            assert len(notes) == 1 and notes[0]["title"] == "guide"
            note = (await c.get(f"/api/library/notes/{notes[0]['id']}")).json()
            assert note["data"]["text"] == "user version"

    asyncio.run(run())


def test_empty_artifact_cannot_be_approved_by_model(tmp_path):
    async def run():
        handler, log = feed(
            "plan", tool("write_file", {"filename": "report.md", "text": "  "}), "done", VERDICT
        )
        task = {
            "instructions": "Create report",
            "rounds": 1,
            "execution": {"deliverables": ["report.md"]},
        }
        async with workspace(tmp_path, handler) as c:
            r = await submit(c, task)
            assert r["status"] == "needs_review"
            v = r["versions"][0]
            assert not v["ok"] and not v["passed"] and v["review"]["verdicts"] == [True]
            assert "report.md" in str(log[0]) and "非空交付文件" in str(log[-1])

    asyncio.run(run())


@isolated
def test_missing_artifact_triggers_repair(tmp_path):
    async def run():
        handler, log = feed(
            {"code": "print('done')"},
            {"code": "open('report.md','w').write('real file')\nprint('done')"},
        )
        async with workspace(tmp_path, handler) as c:
            task = {
                **DIRECT,
                "execution": {"kind": "python", "extra_requests": 0, "deliverables": ["report.md"]},
            }
            r = await submit(c, task)
            assert r["status"] == "completed", r["error"]
            assert "缺少非空交付文件" in str(log[-1])
            assert r["versions"][0]["artifacts"]["files"] == {"report.md": "real file"}

    asyncio.run(run())
