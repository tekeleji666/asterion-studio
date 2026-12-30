"""Outbound MCP. Only operators can register servers, never prompts or task packages."""

from __future__ import annotations

import asyncio
import importlib.util
import json
import os
import re
from contextlib import AsyncExitStack
from hashlib import sha256
from pathlib import Path
from urllib.parse import urlsplit

from jsonschema import Draft202012Validator

from .tasks import Issue, parse_json

NAME = re.compile(r"[A-Za-z][A-Za-z0-9_-]{0,49}")
CONFIG_ERROR = "请检查工作区 mcp-tools.json 中的服务配置与工具白名单。"


def registry(home):
    path = home / "mcp-tools.json"
    if not path.exists():
        return {}
    try:
        if not path.is_file() or path.stat().st_size > 100000:
            raise ValueError()
        data = parse_json(path.read_text(encoding="utf-8-sig"))
        if set(data) != {"servers"} or type(data["servers"]) is not dict:
            raise ValueError()
        result = {}
        for label, cfg in data["servers"].items():
            if not NAME.fullmatch(label) or not isinstance(cfg, dict):
                raise ValueError()
            if "command" in cfg:
                args = cfg.get("args", [])
                command = Path(cfg["command"])
                if (
                    not command.is_absolute()
                    or not command.is_file()
                    or (os.name == "nt" and command.suffix.lower() != ".exe")
                    or not isinstance(args, list)
                    or not all(isinstance(a, str) for a in args)
                    or set(cfg) - {"command", "args", "tools"}
                ):
                    raise ValueError()
                destination = command.name
            else:
                url = urlsplit(cfg["url"])
                token = cfg.get("token_env")
                if (
                    url.scheme != "https"
                    or not url.hostname
                    or url.username is not None
                    or url.password is not None
                    or url.query
                    or url.fragment
                    or "\\" in cfg["url"]
                    or not cfg["url"].isascii()
                    or (token is not None and not re.fullmatch(r"MCP_[A-Z0-9_]{1,64}", token))
                    or set(cfg) - {"url", "token_env", "tools"}
                ):
                    raise ValueError()
                destination = url.netloc
            for alias, name in cfg["tools"].items():
                if (
                    not NAME.fullmatch(alias)
                    or alias in result
                    or not isinstance(name, str)
                    or not re.fullmatch(r"[a-zA-Z0-9_.-]{1,100}", name)
                ):
                    raise ValueError()
                digest = sha256(json.dumps([label, cfg], sort_keys=True).encode()).hexdigest()
                result[alias] = {
                    "alias": alias,
                    "server": label,
                    "destination": destination,
                    "name": name,
                    "fingerprint": digest,
                    "config": cfg,
                }
        if len(result) > 100:
            raise ValueError()
        return result
    except (ValueError, AttributeError, OSError, KeyError, TypeError, RecursionError):
        raise Issue(CONFIG_ERROR) from None


def public(spec):
    return {k: v for k, v in spec.items() if k != "config"}


def selected(home, names):
    if not names:
        return {}
    if importlib.util.find_spec("mcp") is None:
        raise Issue("外部工具需要安装 MCP 可选依赖。")
    entries = registry(home)
    if any(n not in entries for n in names):
        raise Issue("任务请求了未在当前工作区注册的 MCP 工具。")
    return {n: entries[n] for n in names}


def clean_schema(obj):
    """Inline small, acyclic local definitions. No registry or network lookups."""
    count = 0
    size = 0

    def visit(part, chain=()):
        nonlocal count, size
        count += 1
        if count > 2048 or len(chain) > 16 or size > 18000:
            raise ValueError()
        if isinstance(part, dict):
            if any(k in part for k in ("$dynamicRef", "$recursiveRef", "$id")):
                raise ValueError()
            ref = part.get("$ref")
            if "$ref" in part:
                if (
                    not isinstance(ref, str)
                    or not re.fullmatch(r"#/(?:\$defs|definitions)/[a-zA-Z0-9_.-]+", ref)
                    or ref in chain
                    or set(part) - {"$ref", "title", "description"}
                ):
                    raise ValueError()
                _, group, key = ref.split("/")
                target = visit(obj[group][key], (*chain, ref))
                if not isinstance(target, dict):
                    raise ValueError()
                return {**target, **{k: v for k, v in part.items() if k != "$ref"}}
            return {
                k: visit(v, chain)
                for k, v in part.items()
                if k not in ("$defs", "definitions") or part is not obj
            }
        if isinstance(part, list):
            return [visit(item, chain) for item in part]
        if isinstance(part, str):
            size += len(part)
        return part

    result = visit(obj)
    if len(json.dumps(result)) > 18000:
        raise ValueError()
    return result


def checked_result(spec, text):
    envvar = spec["config"].get("token_env")
    secret = os.environ.get(envvar, "") if envvar else ""
    if secret and secret in text:
        raise ValueError()
    return text


async def _streams(stack, cfg):
    if "command" in cfg:
        from mcp.client.stdio import StdioServerParameters, stdio_client

        stderr = stack.enter_context(open(os.devnull, "w"))  # noqa: ASYNC230, SIM115 - managed OS sink
        return await stack.enter_async_context(
            stdio_client(
                StdioServerParameters(
                    command=cfg["command"],
                    args=cfg.get("args", []),
                    cwd=str(Path(cfg["command"]).parent),
                ),
                errlog=stderr,
            )
        )
    import httpx2
    from mcp.client.streamable_http import streamable_http_client

    headers = {}
    if cfg.get("token_env"):
        token = os.environ.get(cfg["token_env"], "")
        if not token:
            raise ValueError()
        headers["Authorization"] = "Bearer " + token
    http = await stack.enter_async_context(
        httpx2.AsyncClient(headers=headers, follow_redirects=False, trust_env=False, timeout=12)
    )
    streams = await stack.enter_async_context(streamable_http_client(cfg["url"], http_client=http))
    return streams[0], streams[1]


async def use(spec, args=None, confirmed=None):
    """Discover or call one tool, rechecking its schema before dispatch. No retries."""
    try:
        from mcp import ClientSession, types

        async with asyncio.timeout(25), AsyncExitStack() as stack:
            streams = await _streams(stack, spec["config"])
            session = await stack.enter_async_context(ClientSession(*streams, read_timeout_seconds=15))
            await session.initialize()
            cursor = None
            for _ in range(10):
                entries = await session.list_tools(params=types.PaginatedRequestParams(cursor=cursor))
                tool = next((t for t in entries.tools if t.name == spec["name"]), None)
                cursor = entries.next_cursor
                if tool or not cursor:
                    break
            if not tool:
                raise ValueError()
            shape = tool.input_schema
            if len(json.dumps(shape)) > 18000 or shape.get("type") != "object":
                raise ValueError()
            shape = clean_schema(shape)
            Draft202012Validator.check_schema(shape)
            schema = {
                "name": "mcp_" + spec["alias"],
                "description": str(tool.description or spec["name"])[:700],
                "parameters": shape,
            }
            checked_result(spec, json.dumps(schema, ensure_ascii=False))
            if args is None:
                return schema
            if schema != confirmed:
                raise ValueError()
            Draft202012Validator(shape).validate(args)
            result = await session.call_tool(tool.name, arguments=args)
            if result.is_error:
                raise ValueError()
            if result.structured_content is not None:
                text = json.dumps(result.structured_content, ensure_ascii=False, allow_nan=False)
            else:
                texts = [item.text[:12000] for item in result.content if item.type == "text"]
                text = "\n".join(texts) or "工具没有返回文本。"
            return checked_result(spec, text)[:12000]
    except Exception:  # noqa: BLE001 - remote errors may contain credentials
        raise Issue("MCP 工具不可用、定义已变化或调用失败。请检查外部服务的记录。") from None
