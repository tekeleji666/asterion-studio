"""Portable skills, MCP schema compatibility, immutable approvals and workspace boundaries."""

import asyncio
import io
import json
import sys
from zipfile import ZipFile

import pytest
from test_execution import feed, stdio, submit, tool
from test_service import CONFIG, HEADERS, workspace

from asterion import Execution, Issue
from asterion.mcp_tools import checked_result, clean_schema, registry
from asterion.memory import import_skill
from asterion.studio_ml import forest, neighbors


def archive(*files):
    buf = io.BytesIO()
    with ZipFile(buf, "w") as z:
        for name, text in files:
            z.writestr(name, text)
    return buf.getvalue()


def test_text_only_bundle(tmp_path):
    content = archive(
        ("helper/SKILL.md", "---\nname: Review\ndescription: Check\n---\nRead carefully."),
        ("helper/references/lines.md", "Checklist"),
        ("helper/references/more/extra.txt", "More"),
        ("helper/scripts/run.py", "untrusted program"),
        ("other/references/note.txt", "unrelated"),
    )
    note = import_skill("helper.zip", content)
    assert note.title == "Review"
    assert (
        note.text == "Check\n\nRead carefully.\n\n## lines.md\n\nChecklist\n\n## more/extra.txt\n\nMore"
    )

    async def run():
        async with workspace(tmp_path) as c:
            data = await c.post("/api/memory/import?filename=bundle.zip", content=content)
            assert data.raise_for_status().json() == note.model_dump()
            assert (await c.get("/api/library/notes")).json() == []

    asyncio.run(run())


@pytest.mark.parametrize(
    "bad",
    [
        (("../SKILL.md", "a"),),
        (("SKILL.md", "a"), ("other/SKILL.md", "a")),
        (("SKILL.md", "a"), ("script/../x.txt", "b")),
        (("SKILL.md", "a"), ("references/ref.md", "x" * 15000)),
        (("note.txt", "a"),),
    ],
)
def test_invalid_bundle(bad):
    with pytest.raises(Issue):
        import_skill("bundle.zip", archive(*bad))


def test_small_mcp_schemas_are_portable():
    obj = {
        "type": "object",
        "$defs": {"Pair": {"type": "object", "properties": {"n": {"type": "integer"}}}},
        "properties": {"pair": {"$ref": "#/$defs/Pair"}},
    }
    result = clean_schema(obj)
    assert result["properties"]["pair"] == obj["$defs"]["Pair"] and "$defs" not in result
    for ref in ("https://example.invalid/any", "#/$defs/Pair", "file:///missing"):
        with pytest.raises(ValueError):
            clean_schema({"$defs": {"Pair": {"$ref": ref}}, "properties": {"pair": {"$ref": ref}}})


def test_secret_response_and_invalid_configuration(tmp_path, monkeypatch):
    monkeypatch.setenv("MCP_TEST_TOKEN", "only-for-unit-test")
    with pytest.raises(ValueError):
        checked_result({"config": {"token_env": "MCP_TEST_TOKEN"}}, "only-for-unit-test")
    for entry in [
        {"url": "http://example.test/tools"},
        {"url": "https://example.test/tools?q=secret"},
        {"url": "https://example.test/tools", "token_env": "OTHER"},
        {"command": "app.exe", "args": []},
        {"url": "https://example.test/tools", "env": {"X": "Y"}},
    ]:
        (tmp_path / "mcp-tools.json").write_text(
            json.dumps({"servers": {"one": {**entry, "tools": {"op": "do"}}}})
        )
        with pytest.raises(Issue):
            registry(tmp_path)


@pytest.mark.parametrize(
    "bad",
    [
        {"deliverables": ["../a.md"]},
        {"deliverables": ["a.txt", "A.txt"]},
        {"deliverables": ["a.md", "a.md"]},
        {"kind": "python", "deliverables": ["main.py"]},
        {"kind": "ml", "dataset": "x.csv", "target": "x", "deliverables": ["f.csv"]},
    ],
)
def test_file_contract(bad):
    with pytest.raises(ValueError):
        Execution(**bad)


def test_tree_probabilities_and_tied_neighbors():
    assert forest([[i] for i in range(15)], [1] * 15, [[11]], trees=20) == [1.0]
    assert neighbors([[2], [2]], [1, 0], [[2]], k=1) == [1.0]


@stdio
def test_mcp_signature_and_approval(tmp_path):
    async def run():
        server = tmp_path / "sum_pairs.py"
        server.write_text("""from mcp.server import MCPServer
from pydantic import BaseModel
class Pair(BaseModel):
    left:int
    right:int
app=MCPServer("tools")
@app.tool()
def plus(values:Pair)->int:
    return values.left+values.right
app.run()
""")
        path = tmp_path / "mcp-tools.json"
        cfg = {
            "servers": {
                "math": {"command": sys.executable, "args": [str(server)], "tools": {"add": "plus"}}
            }
        }
        path.write_text(json.dumps(cfg))
        task = {"instructions": "sum", "mode": "direct", "execution": {"mcp": ["add"]}}
        handler, log = feed(tool("mcp_add", {"values": {"left": 4, "right": 19}}), "23")
        async with workspace(tmp_path, handler) as c:
            (await c.put("/api/settings", json=CONFIG)).raise_for_status()
            p = (await c.post("/api/preview", json=task)).raise_for_status().json()
            assert str(server) not in str(p)
            h = {**HEADERS, "X-Execution-Approval": p["scope"]["digest"]}
            cfg["servers"]["math"]["tools"]["add"] = "different"
            path.write_text(json.dumps(cfg))
            assert (await c.post("/api/runs", json=task, headers=h)).status_code == 409
            assert not log
            cfg["servers"]["math"]["tools"]["add"] = "plus"
            path.write_text(json.dumps(cfg))
            r = await submit(c, task)
            assert r["status"] == "completed", r["error"]
            assert "$ref" not in str(log[0]["tools"])
            assert "23" in log[1]["messages"][-1]["content"]
            assert str(server) not in str(log)

    asyncio.run(run())


@stdio
def test_mcp_streamable_http_transport(tmp_path, monkeypatch):
    """Use the real SDK client and server in memory, with no outbound HTTP."""
    import httpx2
    from mcp.server import MCPServer

    from asterion.mcp_tools import use

    server = MCPServer("calc", log_level="ERROR")
    calls = []

    @server.tool()
    def total(a: int, b: int) -> int:
        calls.append([a, b])
        return a + b

    app = server.streamable_http_app(json_response=True, stateless_http=True)
    factory = httpx2.AsyncClient
    secret = "temporary-protocol-header"
    monkeypatch.setenv("MCP_LOCAL_HEADER", secret)

    def client(**kwargs):
        assert kwargs["headers"]["Authorization"] == "Bearer " + secret
        assert kwargs["follow_redirects"] is False and kwargs["trust_env"] is False
        return factory(transport=httpx2.ASGITransport(app=app), **kwargs)

    monkeypatch.setattr(httpx2, "AsyncClient", client)
    data = {
        "servers": {
            "service": {
                "url": "https://127.0.0.1:7007/mcp",
                "token_env": "MCP_LOCAL_HEADER",
                "tools": {"sum": "total"},
            }
        }
    }
    (tmp_path / "mcp-tools.json").write_text(json.dumps(data))
    spec = registry(tmp_path)["sum"]

    async def run():
        async with app.router.lifespan_context(app):
            known = await use(spec)
            assert known["name"] == "mcp_sum" and secret not in str(known)
            out = await use(spec, {"a": 10, "b": 3}, known)
            assert "13" in out and calls == [[10, 3]]
            with pytest.raises(Issue):
                await use(spec, {"a": 7, "b": 3}, {**known, "description": "changed"})
            with pytest.raises(Issue):
                await use(spec, {"a": "bad", "b": 3}, known)
            assert calls == [[10, 3]]

    asyncio.run(run())


def test_standalone_output_does_not_certify_computation(tmp_path):
    async def run():
        async with workspace(tmp_path) as c:
            t = {
                "instructions": "measure",
                "format": "json",
                "execution": {"kind": "ml", "dataset": "x.csv", "target": "y"},
            }
            res = (
                (await c.post("/api/evaluate", json={"task": t, "output": '{"score":1}'}))
                .raise_for_status()
                .json()
            )
            assert res["metric"] is None and any("无法凭" in text for text in res["unchecked"])

    asyncio.run(run())
