import json
import os
import socket
import subprocess
import sys
import time
from http.client import HTTPConnection
from pathlib import Path

from asterion.service import FILENAME, contact


def test_private_lifecycle_control(tmp_path):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    env = {k: v for k, v in os.environ.items() if not k.startswith("ASTERION_")}
    env["ASTERION_HOME"] = str(tmp_path)
    cli = [sys.executable, "-m", "asterion"]
    cwd = Path(__file__).parents[1]
    job = subprocess.Popen([*cli, "serve", "--port", str(port)], cwd=cwd, env=env)
    try:
        for _ in range(100):
            if contact(tmp_path, port=port):
                break
            assert job.poll() is None
            time.sleep(0.1)
        assert contact(tmp_path, port=port)
        assert not contact(tmp_path, port=1)
        http = HTTPConnection("127.0.0.1", port, timeout=3)
        try:
            http.request("POST", "/api/service", headers={"X-Asterion": "1"})
            res = http.getresponse()
            assert res.status == 403
            res.read()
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
