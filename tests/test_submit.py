"""Exercise the CLI over an isolated transport and an authenticated loopback workspace."""

import io
import json
import socket
import sys
import threading
import time
from types import SimpleNamespace

import httpx
import pytest
import uvicorn
from test_service import BASE, ok

from asterion import Issue
from asterion import submit as api
from asterion.__main__ import main
from asterion.app import create_app
from asterion.model import PATHS
from asterion.service import Control
from asterion.tasks import export_task, import_task

KEY = "a" * 32


@pytest.fixture()
def workspace(tmp_path, monkeypatch):
    file = tmp_path / "task.json"
    file.write_text(
        json.dumps(
            {
                "instructions": "private content",
                "strategy": "adaptive",
                "rounds": 8,
                "files": [{"name": "data.txt", "text": "private notes"}],
            }
        )
    )
    marker = tmp_path / "service.json"
    marker.write_text('{"port":8765,"token":"workspace-secret"}')
    settings = {
        "model": "writer",
        "planner_model": "planner",
        "reviewer_model": "reviewer",
        "timeout": 90,
        "protocol": "chat",
        "base_url": BASE,
        "endpoint": BASE + PATHS["chat"],
        "ready": True,
    }
    ws = SimpleNamespace(file=file, marker=marker, settings=settings, calls=[], result=202)

    def respond(req):
        assert req.url.host == "127.0.0.1" and req.url.port == 8765
        assert req.headers["x-asterion"] == "1"
        assert "authorization" not in req.headers and "x-workspace-token" not in req.headers
        ws.calls.append(req)
        if req.method == "GET" and req.url.path == "/api/settings":
            return httpx.Response(200, json=settings)
        if req.method == "GET" and req.url.path == "/api/extensions":
            return httpx.Response(
                200, json={"extensions": [{"id": "guard@1", "metric": "cost", "direction": "min"}]}
            )
        assert req.method == "POST" and req.url.path == "/api/runs"
        if ws.result == "timeout":
            raise httpx.ReadTimeout("sensitive detail")
        if ws.result == 202:
            return httpx.Response(202, json={"id": req.headers["idempotency-key"]})
        return httpx.Response(
            ws.result, headers={"Location": "https://redirect.example"}, text="sensitive detail"
        )

    real_client = httpx.Client

    def isolated(**kwargs):
        assert kwargs["trust_env"] is False and kwargs["follow_redirects"] is False
        return real_client(transport=httpx.MockTransport(respond), **kwargs)

    monkeypatch.setattr(api.httpx, "Client", isolated)
    monkeypatch.setattr(api, "contact", lambda home, port: home == tmp_path and port == 8765)
    return ws


def command(monkeypatch, file, *flags):
    monkeypatch.setattr(sys, "argv", ["asterion", "run", str(file), "--home", str(file.parent), *flags])
    main()


@pytest.mark.parametrize("protocol", PATHS)
def test_submit_confirmation_and_headers(workspace, protocol, monkeypatch, capsys):
    ws = workspace
    endpoint = BASE + PATHS[protocol]
    ws.settings.update(protocol=protocol, endpoint=endpoint)
    stdin = io.StringIO("y\n")
    stdin.isatty = lambda: True
    monkeypatch.setattr(sys, "stdin", stdin)
    command(monkeypatch, ws.file, "--extension", "guard@1", "--max-requests", "17")
    out, err = capsys.readouterr()
    assert all(
        x in err
        for x in (endpoint, "planner", "writer", "reviewer", "guard@1", "17 次", "1 份", "计费")
    )
    assert "private" not in err + out and "workspace-secret" not in err + out
    assert [r.method for r in ws.calls] == ["GET", "GET", "POST"]
    req = ws.calls[-1]
    key = req.headers["idempotency-key"]
    assert len(key) == 32 and key in err
    assert json.loads(out) == {"id": key, "url": f"http://127.0.0.1:8765/#runs/{key}"}
    assert req.headers["x-engine"] == "api" and req.headers["x-extension"] == "guard@1"
    assert req.headers["x-model"] == "writer" and req.headers["x-endpoint"] == endpoint
    assert req.headers["x-plan-model"] == "planner" and req.headers["x-review-model"] == "reviewer"
    assert json.loads(req.content)["files"][0]["text"] == "private notes"


@pytest.mark.parametrize("tty,reply", [(False, "yes"), (True, "n"), (True, ""), (True, "maybe")])
def test_must_opt_in(workspace, monkeypatch, tty, reply):
    stdin = io.StringIO(reply)
    stdin.isatty = lambda: tty
    monkeypatch.setattr(sys, "stdin", stdin)
    with pytest.raises(SystemExit) as exc:
        command(monkeypatch, workspace.file)
    assert exc.value.code == 2 and [r.method for r in workspace.calls] == ["GET"]


@pytest.mark.parametrize(
    "flags",
    [
        ["--max-requests", "16"],
        ["--max-requests", "-1"],
        ["--request-id", "X" * 32],
        ["--extension", "guard"],
        ["--extension", "missing@1"],
        ["--y"],
        ["--engine", "manual"],
    ],
)
def test_reject_unapproved_flags_or_tasks(workspace, monkeypatch, flags):
    with pytest.raises(SystemExit) as exc:
        command(monkeypatch, workspace.file, "--yes", *flags)
    assert exc.value.code == 2 and not any(r.method == "POST" for r in workspace.calls)


@pytest.mark.parametrize(
    "settings", [{"ready": False}, {"endpoint": "https://changed.example"}, {"model": "\n!"}]
)
def test_inconsistent_settings(workspace, tmp_path, settings):
    workspace.settings.update(settings)
    with pytest.raises(Issue):
        api.submit(workspace.file, home=tmp_path, yes=True)
    assert [r.method for r in workspace.calls] == ["GET"]


def test_task_package_and_default_home(workspace, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("ASTERION_HOME", str(tmp_path))
    package = tmp_path / "task.zip"
    task = import_task(workspace.file.name, workspace.file.read_bytes())
    package.write_bytes(export_task(task))
    monkeypatch.setattr(sys, "argv", ["asterion", "run", str(package), "--yes"])
    main()
    assert json.loads(workspace.calls[-1].content) == task.model_dump()
    assert json.loads(capsys.readouterr().out)["id"]


def test_missing_or_restarted_service(workspace, tmp_path, monkeypatch):
    workspace.marker.write_text('{"port":-1}')
    with pytest.raises(Issue, match="验证"):
        api.submit(workspace.file, home=tmp_path, yes=True)
    assert not workspace.calls
    workspace.marker.write_text('{"port":8765,"token":"before"}')
    monkeypatch.setattr(
        api, "_confirm", lambda *a: workspace.marker.write_text('{"port":8765,"token":"after"}')
    )
    with pytest.raises(Issue, match="更换"):
        api.submit(workspace.file, home=tmp_path, yes=True)
    assert [r.method for r in workspace.calls] == ["GET"]


@pytest.mark.parametrize("result", ["timeout", 307, 409, 500])
def test_no_redirect_or_automatic_retry(workspace, tmp_path, result):
    workspace.result = result
    with pytest.raises(Issue) as exc:
        api.submit(workspace.file, home=tmp_path, yes=True, request_id=KEY)
    detail = str(exc.value)
    assert "sensitive" not in detail
    assert ("冲突" if result == 409 else "--request-id " + KEY) in detail
    assert [r.method for r in workspace.calls] == ["GET", "POST"]


def test_authenticated_cli_idempotency(tmp_path, monkeypatch, capsys):
    calls = []

    def respond(req):
        assert req.url.host == "provider.example"
        calls.append(json.loads(req.content)["model"])
        return ok("done")

    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:9")
    monkeypatch.setenv("NO_PROXY", "")
    file = tmp_path / "task.json"
    file.write_text('{"instructions":"first","mode":"direct"}')
    flags = ("--yes", "--request-id", KEY, "--max-requests", "1")
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        control = Control(port)
        app = create_app(
            tmp_path,
            control=control,
            transport=httpx.MockTransport(respond),
            env={
                "ASTERION_BASE_URL": BASE,
                "ASTERION_MODEL": "writer",
                "ASTERION_API_KEY": "test-only-secret",
            },
        )
        app.add_api_route("/api/service", control.handle, methods=["GET", "POST"])
        control.server = uvicorn.Server(
            uvicorn.Config(app, host="127.0.0.1", log_level="error", proxy_headers=False)
        )
        thread = threading.Thread(target=control.server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        try:
            for _ in range(140):
                if control.server.started:
                    break
                time.sleep(0.04)
            assert control.server.started
            marker = tmp_path / "service.json"
            previous = marker.read_bytes()
            marker.write_text(json.dumps({"port": port, "token": "stale"}))
            with pytest.raises(Issue, match="验证"):
                api.submit(file, home=tmp_path, yes=True)
            assert not calls
            marker.write_bytes(previous)
            for _ in range(2):
                command(monkeypatch, file, *flags)
                out, err = capsys.readouterr()
                assert json.loads(out) == {"id": KEY, "url": f"http://127.0.0.1:{port}/#runs/{KEY}"}
                assert "1 次" in err and "规划模型" not in err and "复核模型" not in err
                assert "test-only-secret" not in err + out and control.token not in err + out
            file.write_text('{"instructions":"changed","mode":"direct"}')
            with pytest.raises(SystemExit) as exc:
                command(monkeypatch, file, *flags)
            assert exc.value.code == 2 and "冲突" in capsys.readouterr().err
            assert calls == ["writer"]
        finally:
            control.server.should_exit = True
            thread.join(timeout=10)
            assert not thread.is_alive()
