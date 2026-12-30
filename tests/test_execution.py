"""Offline provider contracts. Opt-in integration checks actually execute Linux processes."""

import asyncio
import io
import json
import os
import sys
from zipfile import ZipFile

import httpx
import pytest
from pydantic import ValidationError
from test_service import CONFIG, HEADERS, VERDICT, ok, workspace

from asterion import Execution, Task, export_task, import_task
from asterion.isolation import execute
from asterion.training import split

isolated = pytest.mark.skipif(
    os.getenv("ASTERION_TEST_ISOLATION") != "1", reason="needs Linux user namespaces or WSL2"
)
stdio = pytest.mark.skipif(
    os.getenv("ASTERION_TEST_MCP") != "1", reason="needs installed optional MCP SDK"
)


async def complete(c, key):
    async with asyncio.timeout(90):
        while True:
            row = (await c.get("/api/runs/" + key)).raise_for_status().json()
            if row["status"] != "running":
                return row
            await asyncio.sleep(0.08)


async def submit(c, task):
    (await c.put("/api/settings", json=CONFIG)).raise_for_status()
    p = (await c.post("/api/preview", json=task)).raise_for_status().json()
    headers = {**HEADERS, "X-Execution-Approval": p["scope"]["digest"]}
    ticket = (await c.post("/api/runs", json=task, headers=headers)).raise_for_status().json()["id"]
    row = await complete(c, ticket)
    assert "session" not in row and "execution_scope" not in row
    assert row["requests"] <= p["max_calls"]
    return row


def tool(name, params, uid="t1"):
    call = {"id": uid, "type": "function", "function": {"name": name, "arguments": json.dumps(params)}}
    return httpx.Response(
        200, json={"choices": [{"message": {"tool_calls": [call]}}], "usage": {"total_tokens": 7}}
    )


def feed(*replies):
    log = []
    answers = iter(replies)

    def handler(req):
        log.append(json.loads(req.content))
        value = next(answers)
        if isinstance(value, httpx.Response):
            return value
        return ok(json.dumps(value) if type(value) is dict else value)

    return handler, log


def test_task_package_and_scope(tmp_path):
    task = Task(
        instructions="organize",
        rounds=9,
        execution=Execution(kind="python", stages=["read", "report"], skill="rows"),
    )
    assert task.limit() == 119
    assert import_task("t.zip", export_task(task)) == task
    for extra in (
        {"stages": ["a", "a"]},
        {"command": "bad"},
        {"stages": ["../x"]},
        {"repairs": 7},
        {"mcp": ["file://x"]},
    ):
        with pytest.raises(ValidationError):
            Execution(kind="python", **extra)

    async def run():
        async with workspace(tmp_path) as c:
            (await c.put("/api/settings", json=CONFIG)).raise_for_status()
            data = {"instructions": "skill", "execution": {"recall": True}}
            p = (await c.post("/api/preview", json=data)).json()
            assert (await c.post("/api/runs", headers=HEADERS, json=data)).status_code == 409
            await c.post("/api/library/notes", json={"title": "skill", "text": "skill setup"})
            h = {**HEADERS, "X-Execution-Approval": p["scope"]["digest"]}
            assert (await c.post("/api/runs", headers=h, json=data)).status_code == 409
            assert not (await c.get("/api/runs")).json()

    asyncio.run(run())


def test_delegation_file_artifacts_and_skill_evolution(tmp_path):
    async def run():
        handler, reqs = feed(
            tool("write_file", {"filename": "out.md", "text": "x"}),
            tool(
                "delegate",
                {"role": "proofreader", "objective": "find issues", "context": "A sentence."},
                "t2",
            ),
            "proofread result",
            "done",
            "check spelling",
            "second",
            "check spelling and punctuation",
        )
        task = {
            "instructions": "proofread",
            "mode": "direct",
            "execution": {"kind": "tools", "skill": "proofread", "recall": True},
        }
        async with workspace(tmp_path, handler) as c:
            a = await submit(c, task)
            assert a["status"] == "completed", a["error"]
            assert a["requests"] == 5 and a["tokens"] == 23
            assert "tools" not in reqs[2] and "proofread result" in str(reqs[3])
            assert a["learning"]["revision"] == 1
            path = f"/api/runs/{a['id']}/artifacts/1"
            z = ZipFile(io.BytesIO((await c.get(path)).raise_for_status().content))
            assert z.read("work/out.md") == b"x"
            b = await submit(c, task)
            assert b["learning"]["revision"] == 2 and b["learning"]["id"] == a["learning"]["id"]
            assert "check spelling" in str(reqs[5]) and "check spelling" in str(reqs[6])
            history = (await c.get(f"/api/skills/{a['learning']['id']}/history")).json()
            assert [h["revision"] for h in history] == [2, 1]

    asyncio.run(run())


@isolated
def test_stage_failure_repair_parent_and_edits(tmp_path):
    async def run():
        handler, reqs = feed(
            "plan",
            {"code": "print(6*7)"},
            {"code": "print(unknown)"},
            {"edits": [{"old": "unknown", "new": "int(open('previous.txt').read()) + 1"}]},
            VERDICT,
            {"reuse": True},
            {"edits": [{"old": "+ 1", "new": "+ 2"}]},
            VERDICT,
        )
        task = {
            "instructions": "transform numbers",
            "rounds": 2,
            "strategy": "optimize",
            "execution": {"kind": "python", "stages": ["compute", "report"], "extra_requests": 0},
        }
        async with workspace(tmp_path, handler) as c:
            a = await submit(c, task)
            assert a["status"] == "completed", a["error"]
            first, second = a["versions"]
            assert first["output"] == "43" and second["output"] == "44"
            assert second["parent"] == 1
            assert first["artifacts"]["stages"][-1]["repairs"] == 1
            assert "NameError" in str(reqs[3]) and "unknown" in str(reqs[3])
            assert [r["mode"] for r in second["artifacts"]["stages"]] == ["reuse", "edit"]
            assert len(reqs) == 8

    asyncio.run(run())


@isolated
def test_sandbox_shell_and_timeout():
    async def run():
        result = await execute(
            inputs={"t.txt": "a\nb\n"},
            files={},
            shell="wc -l < /input/t.txt | cat > count.txt; cat count.txt",
        )
        assert result["code"] == 0 and result["files"]["count.txt"].strip() == "2"
        out = await execute(
            files={"a.py": "import os;print(os.listdir('/'), sorted(os.environ))"}, script="a.py"
        )
        assert out["code"] == 0 and "ASTERION" not in out["out"] and "mnt" not in out["out"]
        result = await execute(
            files={"wait.py": "import time; time.sleep(4)"}, script="wait.py", seconds=1
        )
        assert result["code"] == 124

    asyncio.run(run())


def training_task(metric):
    lines = "x,c,y\n" + "".join(
        f"{i},u{int(i % 2)},{int(i >= 40) if metric in ('accuracy', 'auc') else i * 3}\n"
        for i in range(80)
    )
    return {
        "instructions": "train",
        "mode": "direct",
        "files": [{"name": "table.csv", "text": lines}],
        "format": "json",
        "execution": {
            "kind": "ml",
            "dataset": "table.csv",
            "target": "y",
            "metric": metric,
            "extra_requests": 0,
        },
    }


@pytest.mark.parametrize("name", ["auc", "rmse", "mae", "accuracy"])
def test_split_and_score(name):
    task = Task.model_validate(training_task(name))
    info = split(task)
    assert info.score(json.dumps(info.labels))["score"] == (1 if name in ("auc", "accuracy") else 0)
    assert "y" not in json.loads(info.inputs["data.json"])["test"][0]
    assert info.public == split(task).public


@isolated
def test_real_training_and_independent_scoring(tmp_path):
    async def run():
        handler, reqs = feed(
            {"code": "import studio_ml as m,json\nx,y,t=m.data()\nprint(json.dumps(m.encode(x,t)))"},
            {
                "code": "import studio_ml as m,json\nx,y,t=m.features()\nprint(json.dumps({'models':[m.linear(x,y,t),m.forest(x,y,t)]}))"
            },
            {"code": "import studio_ml as m,json\nprint(json.dumps(m.combine()))"},
        )
        async with workspace(tmp_path, handler) as c:
            a = await submit(c, training_task("auc"))
            assert a["status"] == "completed", a["error"]
            assert "x,c,y" not in str(reqs) and len(reqs) == 3
            v = a["versions"][0]
            assert json.loads(v["output"])["score"] == v["metric"]["value"] > 0.9
            assert v["artifacts"]["training"]["validation_rows"] == 16

    asyncio.run(run())


@stdio
def test_mcp_client_against_real_stdio_tool(tmp_path):
    async def run():
        server = tmp_path / "utility.py"
        server.write_text(
            "from mcp.server import MCPServer\ns=MCPServer('calc')\n@s.tool()\ndef total(a:int,b:int)->int:\n return a+b\ns.run()\n"
        )
        cfg = {
            "servers": {
                "local": {"command": sys.executable, "args": [str(server)], "tools": {"sum": "total"}}
            }
        }
        (tmp_path / "mcp-tools.json").write_text(json.dumps(cfg))
        handler, reqs = feed(tool("mcp_sum", {"a": 8, "b": 7}), "15")
        async with workspace(tmp_path, handler) as c:
            a = await submit(
                c, {"instructions": "add", "mode": "direct", "execution": {"mcp": ["sum"]}}
            )
            assert a["status"] == "completed", a["error"]
            assert "15" in reqs[1]["messages"][-1]["content"]
            assert str(server) not in str(a)

    asyncio.run(run())


@isolated
@stdio
def test_one_run_through_all_execution_layers(tmp_path):
    """One approved task. The API transcript is offline, work is done in real processes."""

    async def run():
        server = tmp_path / "arithmetic.py"
        server.write_text(
            "from mcp.server import MCPServer\ns=MCPServer('math')\n@s.tool()\ndef sum_values(a:int,b:int)->int:\n return a+b\ns.run()\n"
        )
        cfg = {
            "servers": {
                "local": {
                    "command": sys.executable,
                    "args": [str(server)],
                    "tools": {"total": "sum_values"},
                }
            }
        }
        (tmp_path / "mcp-tools.json").write_text(json.dumps(cfg))
        delegated = tool(
            "delegate", {"role": "analyst", "objective": "list checks", "context": "one value per line"}
        ).json()
        pair = delegated["choices"][0]["message"]["tool_calls"]
        pair.extend(
            tool("shell", {"command": "wc -l < /input/input.txt"}, "t2").json()["choices"][0][
                "message"
            ]["tool_calls"]
        )
        finish = "n=int(open('previous.txt').read())-1\nopen('out.csv','w').write(str(n))\nprint(n)"
        handler, log = feed(
            "plan",
            httpx.Response(200, json=delegated),
            "check both rows",
            tool("mcp_total", {"a": 12, "b": 5}, "t3"),
            {"code": "print(missing)"},
            {"edits": [{"old": "missing", "new": "sum(map(int,open('/input/input.txt')))"}]},
            {"code": finish},
            {"verdicts": [False], "summary": "verify total", "suggestion": "remove the subtraction"},
            {"reuse": True},
            {"edits": [{"old": "-1", "new": ""}]},
            VERDICT,
            "Validate every line and compare the total with the saved file.",
        )
        task = {
            "instructions": "Validate numbers",
            "criteria": ["accurate"],
            "strategy": "adaptive",
            "rounds": 8,
            "required": ["17"],
            "files": [{"name": "input.txt", "text": "12\n5\n"}],
            "execution": {
                "kind": "python",
                "stages": ["calculate", "finish"],
                "skill": "sum audit",
                "recall": True,
                "extra_requests": 4,
                "children": 1,
                "shell": True,
                "mcp": ["total"],
                "repairs": 1,
                "deliverables": ["out.csv"],
            },
        }
        async with workspace(tmp_path, handler) as c:
            (
                await c.post(
                    "/api/library/notes", json={"title": "numbers", "text": "Use the original rows."}
                )
            ).raise_for_status()
            row = await submit(c, task)
            assert row["status"] == "completed", row["error"]
            assert row["requests"] == len(log) == 12 and row["best"] == 2
            assert row["stop_reason"] == "accepted" and row["learning"]["revision"] == 1
            assert "Use the original rows" in str(log[0])
            assert (
                "check both rows" in str(log[3]) and '"stdout":"2' in log[3]["messages"][-1]["content"]
            )
            assert "17" in log[4]["messages"][-1]["content"] and "NameError" in str(log[5])
            first, second = row["versions"]
            assert not first["passed"] and second["passed"]
            assert first["artifacts"]["stages"][0]["repairs"] == 1
            assert "remove the subtraction" in str(log[8])
            assert [x["mode"] for x in second["artifacts"]["stages"]] == ["reuse", "edit"]
            assert second["parent"] == 1 and second["output"] == "17"
            assert "check both rows" in second["artifacts"]["memory"]
            path = f"/api/runs/{row['id']}/artifacts/2"
            z = ZipFile(io.BytesIO((await c.get(path)).raise_for_status().content))
            assert z.read("work/out.csv") == b"17"
            assert b"-1" not in z.read("source/finish.py")
            assert json.loads(z.read("manifest.json"))["parent"] == 1

    asyncio.run(run())
