"""Fail-closed, networkless Linux/WSL2 sandbox with a text-only working set."""

from __future__ import annotations

import asyncio
import json
import os
import re
import subprocess
import sys
import threading
import unicodedata
from pathlib import Path

from .tasks import Issue

UNAVAILABLE = (
    "代码隔离环境不可用。需要普通用户的 Linux 或 WSL2、Python 3、"
    "unshare 用户命名空间、mount 与 libseccomp。未在宿主机执行。"
)
SUFFIXES = (".txt", ".py", ".sh", ".md", ".json", ".jsonl", ".csv", ".tsv", ".log", ".sql")


def name_of(name):
    if (
        not isinstance(name, str)
        or name != name.strip()
        or not 1 <= len(name) <= 100
        or name.startswith((".", "-"))
        or not name.lower().endswith(SUFFIXES)
        or re.search(r'[<>:"/\\|?*\x00-\x1f\x7f]', name)
        or re.fullmatch(r"con|prn|aux|nul|com\d|lpt\d", name.split(".")[0], re.IGNORECASE)
        or any(unicodedata.category(ch) in ("Cf", "Cs") for ch in name)
    ):
        raise Issue("请使用平铺的文本文件名，不能包含路径、保留字符或隐藏文件。")
    return name


def validate_files(files):
    total = 0
    unique = set()
    if not isinstance(files, dict) or len(files) > 40:
        raise Issue("工作目录最多保留 40 个文本文件。")
    for name, text in files.items():
        key = unicodedata.normalize("NFC", name_of(name)).casefold()
        if key in unique or not isinstance(text, str) or "\0" in text:
            raise Issue("工作文件重名或内容不是有效文本。")
        unique.add(key)
        total += len(text.encode())
    if total > 1_500_000:
        raise Issue("工作目录文本合计不能超过 1.5 MB。")
    return files


def command():
    base = [
        "/usr/bin/env",
        "-i",
        "PATH=/usr/bin:/bin",
        "LC_ALL=C.UTF-8",
        "/usr/bin/unshare",
        "--user",
        "--map-root-user",
        "--net",
        "--mount",
        "--pid",
        "--fork",
        "--ipc",
        "--uts",
        "--kill-child",
        "/usr/bin/python3",
        "-I",
        "-S",
        "-B",
        "-c",
        Path(__file__).with_name("_jail.py").read_text(encoding="utf8")
        + "\nmain(json.load(sys.stdin))",
    ]
    if os.name == "nt":
        return [str(Path(os.environ["SystemRoot"]) / "System32/wsl.exe"), "--exec", *base]
    if sys.platform != "linux" or os.geteuid() == 0:
        raise Issue(UNAVAILABLE)
    return base


def _invoke(payload, stop, wall):
    try:
        env = {k: os.environ[k] for k in ("SystemRoot", "WINDIR", "TEMP", "TMP") if k in os.environ}
        with subprocess.Popen(
            command(),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env=env,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            close_fds=True,
        ) as child:
            import time

            end = time.monotonic() + wall
            try:
                while True:
                    try:
                        data, _ = child.communicate(payload, timeout=0.25)
                        break
                    except subprocess.TimeoutExpired:
                        payload = None
                        if stop.is_set() or time.monotonic() >= end:
                            raise Issue("隔离进程已停止或启动超时。")
            finally:
                if child.poll() is None:
                    child.kill()
                    child.communicate()
        if child.returncode or not data or len(data) > 13000000:
            raise Issue(UNAVAILABLE)
        reply = json.loads(data)
        if "unavailable" in reply:
            raise Issue(UNAVAILABLE)
        if reply.get("invalid"):
            raise Issue("隔离环境只接受平铺的 UTF-8 文本产物，请检查名称、编码和大小。")
        validate_files(reply["files"])
        if "\0" in reply["out"] or "\0" in reply["err"]:
            raise Issue("请返回 UTF-8 文本输出。")
        return reply
    except (OSError, KeyError, json.JSONDecodeError, subprocess.SubprocessError):
        raise Issue(UNAVAILABLE) from None


async def execute(*, files, inputs=None, runtime=None, script="", shell="", seconds=15):
    if bool(script) == bool(shell) or not 1 <= seconds <= 60:
        raise Issue("请选择单个脚本或 Shell 命令。")
    if script and (name_of(script) not in files or not script.endswith(".py")):
        raise Issue("请指定工作目录内已有的 Python 文件。")
    if shell and (len(shell) > 4000 or "\0" in shell):
        raise Issue("Shell 命令过长或无效。")
    req = {
        "files": validate_files(files),
        "inputs": validate_files(inputs or {}),
        "runtime": validate_files(runtime or {}),
        "script": script,
        "command": shell,
        "seconds": seconds,
    }
    payload = json.dumps(req, ensure_ascii=True).encode()
    stop = threading.Event()
    try:
        return await asyncio.to_thread(_invoke, payload, stop, seconds + 15)
    finally:
        stop.set()


async def probe():
    result = await execute(files={"check.py": "print(6*7)"}, script="check.py", seconds=3)
    if result["code"] or result["out"].strip() != "42":
        raise Issue(UNAVAILABLE)
    return "WSL2" if os.name == "nt" else "Linux"
