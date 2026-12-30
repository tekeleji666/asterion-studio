"""Submit one approved API run. Only the workspace contacts the model provider."""

from __future__ import annotations

import json
import re
import secrets
import sys
from pathlib import Path
from types import SimpleNamespace

import httpx
from pydantic import ValidationError

from .app import local_home
from .data_rules import prepare_rules
from .extensions import validate_goal
from .model import Connection
from .service import FILENAME, contact
from .tasks import MAX_UPLOAD, Issue, import_task


def _workspace(home):
    # The port is the only piece of routing information accepted from disk.
    # contact() authenticates the running service with its local control token.
    try:
        with (home / FILENAME).open("rb") as f:
            marker = f.read(1025)
        port = json.loads(marker)["port"]
        if (
            len(marker) <= 1024
            and type(port) is int
            and 1 <= port <= 65535
            and contact(home, port=port)
        ):
            return f"http://127.0.0.1:{port}", marker
    except (OSError, KeyError, TypeError, ValueError, RecursionError):
        pass
    raise Issue("无法验证工作区服务，请先启动工作台并核对 --home。")


def _get(client, path):
    try:
        response = client.get(path)
        if response.status_code == 200:
            data = response.json()
            if isinstance(data, dict):
                return data
    except (httpx.HTTPError, ValueError, RecursionError):
        pass
    raise Issue("无法读取工作台配置，请检查本机服务。")


def _connection(client):
    settings = _get(client, "settings")
    if settings.get("ready") is not True:
        raise Issue("请先在工作台的「API 配置」中保存模型接口和密钥。")
    try:
        cfg = Connection.model_validate({k: settings[k] for k in Connection.model_fields})
    except (KeyError, ValidationError):
        raise Issue("无法确认工作台的接口或模型，请重新配置。") from None
    if settings.get("endpoint") != cfg.endpoint:
        raise Issue("工作台返回的接口地址与协议不一致，已取消提交。")
    return cfg


def _verify_extension(client, task, extension):
    plugin = None
    if extension is not None:
        rows = _get(client, "extensions").get("extensions")
        if isinstance(rows, list):
            for row in rows:
                if isinstance(row, dict) and row.get("id") == extension:
                    plugin = SimpleNamespace(metric=row.get("metric"), direction=row.get("direction"))
                    break
        if plugin is None:
            raise Issue("工作台没有启用指定的验收插件。请核对 --extension 名称和版本。")
    validate_goal(task, plugin)


def _confirm(task, cfg, extension, request_id, yes):
    roles = cfg.roles(direct=task.mode == "direct")
    labels = {"plan": "规划", "write": "生成", "review": "复核"}
    print(f"接收地址  {cfg.endpoint}  ({cfg.protocol})", file=sys.stderr)
    for role, label in labels.items():
        if role in roles:
            print(f"{label}模型  {roles[role]}", file=sys.stderr)
    if extension:
        print(f"验收插件  {extension}，插件可以读取任务与结果。", file=sys.stderr)
    content = (
        "将发送任务说明、验收要求、字段和执行反馈。工具返回值可能包含表格数据。"
        if task.execution and task.execution.kind == "ml"
        else f"将发送任务说明、验收要求和 {len(task.files)} 份材料。"
    )
    print(
        content + f"本次最多 {task.limit()} 次模型请求，服务商可能计费。",
        file=sys.stderr,
    )
    print(f"提交标识  --request-id {request_id}", file=sys.stderr, flush=True)
    if yes is True:
        return
    if not sys.stdin or not sys.stdin.isatty():
        raise Issue("非交互环境需显式使用 --yes 确认，未提交任务。")
    print("确认提交？[y/N] ", end="", file=sys.stderr, flush=True)
    try:
        if sys.stdin.readline().strip().lower() in {"y", "yes", "是"}:
            return
    except (EOFError, KeyboardInterrupt, OSError):
        pass
    raise Issue("已取消，未提交任务。")


def submit(
    file: Path,
    *,
    home: Path | None = None,
    extension: str | None = None,
    max_requests: int | None = None,
    request_id: str | None = None,
    yes: bool = False,
    allow_execution: bool = False,
) -> dict[str, str]:
    if request_id is None:
        request_id = secrets.token_hex(16)
    if not re.fullmatch("[a-f0-9]{32}", request_id):
        raise Issue("--request-id 需为 32 位小写十六进制字符串。")
    if extension is not None and not re.fullmatch(
        "[a-z][a-z0-9_-]{0,47}@[A-Za-z0-9_.-]{1,36}", extension
    ):
        raise Issue("--extension 需要使用 KEY@VERSION 格式。")
    try:
        with file.open("rb") as handle:
            task = import_task(file.name, handle.read(MAX_UPLOAD + 1))
    except OSError:
        raise Issue("无法读取任务文件，请核对路径和权限。") from None
    if max_requests is not None and task.limit() > max_requests:
        raise Issue(
            f"任务最多需 {task.limit()} 次模型请求，超过 --max-requests {max_requests}，未提交。"
        )
    prepare_rules(task)
    try:
        home = home.expanduser() if home is not None else local_home()
    except (OSError, RuntimeError):
        raise Issue("无法解析工作区目录，请核对 --home。") from None
    url, marker = _workspace(home)
    with httpx.Client(
        base_url=url + "/api/",
        headers={"X-Asterion": "1"},
        follow_redirects=False,
        trust_env=False,
        timeout=15.0,
    ) as client:
        cfg = _connection(client)
        _verify_extension(client, task, extension)
        approval = ""
        if task.execution:
            if yes and not allow_execution:
                raise Issue("自动运行高级任务需要显式指定 --allow-execution。")
            try:
                response = client.post("preview", json=task.model_dump())
                response.raise_for_status()
                scope = response.json()["scope"]
                approval = scope["digest"]
                print("执行权限  " + task.execution.model_dump_json(), file=sys.stderr)
                print("外部工具  " + json.dumps(scope["external"], ensure_ascii=False), file=sys.stderr)
                print(
                    "将引用的经验与已有技能版本  "
                    + json.dumps(
                        [n["title"] for n in scope["notes"]]
                        + ([scope["prior"]["title"]] if scope["prior"] else []),
                        ensure_ascii=False,
                    ),
                    file=sys.stderr,
                )
            except (KeyError, ValueError, TypeError, httpx.HTTPError):
                raise Issue("工作台无法确认执行范围，请核对任务、模型和已注册工具。") from None
        _confirm(task, cfg, extension, request_id, yes)
        # Check again after a potentially long confirmation. The service also
        # compares the confirmed endpoint and role models before accepting work.
        if (url, marker) != _workspace(home):
            raise Issue("工作区服务已更换，请重新确认后提交。")
        headers = {
            "X-Engine": "api",
            "X-Extension": extension or "",
            "X-Endpoint": cfg.endpoint,
            "X-Model": cfg.model,
            "X-Plan-Model": cfg.planner_model,
            "X-Review-Model": cfg.reviewer_model,
            "Idempotency-Key": request_id,
        }
        if approval:
            headers["X-Execution-Approval"] = approval
        try:
            response = client.post("runs", json=task.model_dump(), headers=headers)
            if response.status_code == 202 and response.json().get("id") == request_id:
                return {"id": request_id, "url": f"{url}/#runs/{request_id}"}
            if response.status_code == 409:
                raise Issue("工作台发生冲突，请核对配置、并发任务或提交标识。")
            if 400 <= response.status_code < 500:
                raise Issue(f"工作台拒绝了提交（HTTP {response.status_code}），请核对任务和 API 配置。")
        except Issue:
            raise
        except (httpx.HTTPError, ValueError, AttributeError, RecursionError, KeyboardInterrupt):
            pass
        # A disconnected response may still have launched a billable job.
        raise Issue(
            f"提交状态未确认，请先查看 {url}/#runs/{request_id} 。"
            f"重试同一提交时请沿用 --request-id {request_id}，避免重复计费。"
        )
