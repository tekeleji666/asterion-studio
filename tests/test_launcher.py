import json
import os
import socket
import subprocess
import sys
import time
from http.client import HTTPConnection
from pathlib import Path

import pytest

from asterion.service import FILENAME, contact, serve


@pytest.mark.parametrize("external", [False, True])
def test_private_lifecycle_control(tmp_path, monkeypatch, external):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    env = {k: v for k, v in os.environ.items() if not k.startswith("ASTERION_")}
    env["ASTERION_HOME"] = str(tmp_path)
    cli = [sys.executable, "-m", "asterion"]
    cwd = Path(__file__).parents[1]
    extra = ["--external-executors"] if external else []
    job = subprocess.Popen([*cli, "serve", "--port", str(port), *extra], cwd=cwd, env=env)
    try:
        for _ in range(100):
            if contact(tmp_path, port=port):
                break
            assert job.poll() is None
            time.sleep(0.1)
        assert contact(tmp_path, port=port)
        assert contact(tmp_path, port=port, external_executors=external)
        assert not contact(tmp_path, port=port, external_executors=not external)
        assert not contact(tmp_path, port=1)
        urls = []
        monkeypatch.setattr("asterion.service.webbrowser.open", urls.append)
        with pytest.raises(SystemExit, match="执行模式"):
            serve(port, tmp_path, True, external_executors=not external)
        assert not urls
        serve(port, tmp_path, True, external_executors=external)
        assert urls == [f"http://127.0.0.1:{port}"]
        http = HTTPConnection("127.0.0.1", port, timeout=3)
        try:
            http.request("POST", "/api/service", headers={"X-Asterion": "1"})
            res = http.getresponse()
            assert res.status == 403
            res.read()
            http.request("GET", "/api/extensions", headers={"X-Asterion": "1"})
            assert json.loads(http.getresponse().read())["external_executors"] is external
            http.request("GET", "/api/runs", headers={"X-Asterion": "1"})
            res = http.getresponse()
            assert json.loads(res.read()) == []
        finally:
            http.close()
        subprocess.run([*cli, "stop"], env=env, cwd=cwd, timeout=20, check=True)
        assert job.wait(timeout=10) == 0
        assert not (tmp_path / FILENAME).exists()
    finally:
        if job.poll() is None:
            job.terminate()
            job.wait(timeout=10)
