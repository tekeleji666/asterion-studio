"""Local service discovery for desktop launchers. No model credentials are used."""

from __future__ import annotations

import json
import os
import secrets
import time
import webbrowser
from contextlib import contextmanager, suppress
from http.client import HTTPConnection, HTTPException
from pathlib import Path

import uvicorn
from fastapi import HTTPException as RequestError
from fastapi import Request, Response

from .app import create_app, local_home

FILENAME = "service.json"


class Control:
    def __init__(self, port, *, external_executors=False):
        self.port = port
        self.external_executors = external_executors
        self.token = secrets.token_urlsafe(32)
        self.server = None

    @contextmanager
    def register(self, home):
        # The workspace lock is held throughout the lifetime of this file.
        marker = home / FILENAME
        temporary = home / (FILENAME + ".tmp")
        temporary.unlink(missing_ok=True)
        fd = os.open(temporary, os.O_CREAT | os.O_WRONLY | os.O_EXCL, 0o600)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump({"port": self.port, "token": self.token}, f)
            temporary.replace(marker)
            yield
        finally:
            marker.unlink(missing_ok=True)
            temporary.unlink(missing_ok=True)

    async def handle(self, request: Request, response: Response):
        provided = request.headers.get("x-workspace-token", "")
        if not secrets.compare_digest(provided.encode(), self.token.encode()):
            raise RequestError(403, "请通过工作区命令行操作服务。")
        response.headers["X-External-Executors"] = "1" if self.external_executors else "0"
        if request.method == "POST":
            self.server.should_exit = True
        return {"ok": True}


def contact(home: Path, *, stop=False, port=None, external_executors=None):
    """Contact a running workspace over loopback. Never use a proxy or redirect."""
    if stop and external_executors is not None:
        raise ValueError("Select an execution mode only for a service probe.")
    try:
        data = json.loads((home / FILENAME).read_text(encoding="utf-8"))
        if port is not None and data["port"] != port:
            return False
        if type(data["port"]) is not int or not 1 <= data["port"] <= 65535:
            return False
        if not isinstance(data["token"], str):
            return False
        connection = HTTPConnection("127.0.0.1", data["port"], timeout=1)
        try:
            connection.request(
                "POST" if stop else "GET",
                "/api/service",
                headers={"X-Asterion": "1", "X-Workspace-Token": data["token"]},
            )
            result = connection.getresponse()
            if external_executors is not None:
                # Pre-1.4 services allowed all execution modes. Never reuse them implicitly.
                expected = "1" if external_executors else "0"
                if result.getheader("X-External-Executors") != expected:
                    return False
            return result.status == 200 and json.loads(result.read(100)) == {"ok": True}
        finally:
            connection.close()
    except (OSError, KeyError, TypeError, ValueError, HTTPException):
        return False


def wait_and_open(home, port, url, external_executors):
    for _ in range(60):
        if contact(home, port=port, external_executors=external_executors):
            with suppress(webbrowser.Error):
                webbrowser.open(url)
            return
        time.sleep(0.2)


def serve(port, folder, launch_browser, modules=(), *, external_executors=False):
    import threading

    url = f"http://127.0.0.1:{port}"
    home = Path(folder).expanduser() if folder else local_home()
    if launch_browser and contact(home, port=port):
        if not contact(home, port=port, external_executors=external_executors):
            raise SystemExit("已有服务的执行模式不同或版本较旧。请先停止原服务后再启动。")
        if modules:
            raise SystemExit("已有服务正在运行，请先停止原服务再变更插件配置。")
        print(f"Asterion Studio   {url}", flush=True)
        webbrowser.open(url)
        return
    control = Control(port, external_executors=external_executors)
    app = create_app(home, control=control, modules=modules, external_executors=external_executors)
    app.add_api_route("/api/service", control.handle, methods=["GET", "POST"])
    cfg = uvicorn.Config(app, host="127.0.0.1", port=port, access_log=False, proxy_headers=False)
    control.server = uvicorn.Server(cfg)
    if launch_browser:
        threading.Thread(
            target=wait_and_open, args=(home, port, url, external_executors), daemon=True
        ).start()
    print(f"Asterion Studio   {url}", flush=True)
    control.server.run()


def stop(folder):
    home = Path(folder).expanduser() if folder else local_home()
    if not contact(home, stop=True):
        print("工作区没有正在运行的服务。")
        return
    for _ in range(60):
        if not (home / FILENAME).exists():
            print("已停止工作区服务。")
            return
        time.sleep(0.1)
    raise SystemExit("服务仍在退出，请稍后检查。")
