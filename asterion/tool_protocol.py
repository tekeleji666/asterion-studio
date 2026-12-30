"""Native, non-streaming tool turns. Keep provider envelopes out of the public activity log."""

from __future__ import annotations

import json
from dataclasses import dataclass

from .tasks import Issue, parse_json


@dataclass(frozen=True)
class ToolAnswer:
    text: str
    tokens: int | None
    calls: list[dict]
    assistant: list | dict


def schemas(proto, tools):
    if proto == "messages":
        return [
            {"name": t["name"], "description": t["description"], "input_schema": t["parameters"]}
            for t in tools
        ]
    if proto == "responses":
        return [{"type": "function", **t, "strict": False} for t in tools]
    return [{"type": "function", "function": t} for t in tools]


def attach(proto, body, tools, turns, *, final=False):
    body["tools"] = schemas(proto, tools)
    if final:
        body["tool_choice"] = {"type": "none"} if proto == "messages" else "none"
    if proto == "responses":
        body["input"] = [{"role": "user", "content": body["input"]}]
        body["include"] = ["reasoning.encrypted_content"]
    for pair in turns:
        calls = pair["reply"]["calls"]
        assistant = pair["reply"]["assistant"]
        results = pair["results"]
        if len(calls) != len(results):
            raise Issue("工具结果不完整。")
        if proto == "messages":
            body["messages"].extend(
                [
                    {"role": "assistant", "content": assistant},
                    {
                        "role": "user",
                        "content": [
                            {
                                "type": "tool_result",
                                "tool_use_id": c["id"],
                                "content": r["text"],
                                "is_error": not r["ok"],
                            }
                            for c, r in zip(calls, results)
                        ],
                    },
                ]
            )
        elif proto == "responses":
            body["input"].extend(assistant)
            body["input"].extend(
                {"type": "function_call_output", "call_id": c["id"], "output": r["text"]}
                for c, r in zip(calls, results)
            )
        else:
            body["messages"].append(assistant)
            body["messages"].extend(
                {"role": "tool", "tool_call_id": c["id"], "content": r["text"]}
                for c, r in zip(calls, results)
            )


def unpack_calls(proto, data):
    try:
        if proto == "messages":
            items = data["content"]
            raw = [(b["id"], b["name"], b["input"]) for b in items if b["type"] == "tool_use"]
            if raw and data.get("stop_reason") in ("max_tokens", "refusal"):
                raise ValueError()
            assistant = [
                b for b in items if b["type"] in ("text", "tool_use", "thinking", "redacted_thinking")
            ]
        elif proto == "responses":
            items = data["output"]
            raw = [
                (i["call_id"], i["name"], parse_json(i["arguments"]))
                for i in items
                if i["type"] == "function_call"
            ]
            if raw and data.get("status") not in (None, "completed"):
                raise ValueError()
            assistant = [
                {k: v for k, v in item.items() if k != "id"}
                for item in items
                if item["type"] in ("function_call", "message", "reasoning")
            ]
        else:
            choice = data["choices"][0]
            msg = choice["message"]
            specs = msg.get("tool_calls") or []
            if specs and choice.get("finish_reason") not in ("tool_calls", "stop", None):
                raise ValueError()
            raw = [
                (i["id"], i["function"]["name"], parse_json(i["function"]["arguments"])) for i in specs
            ]
            assistant = {"role": "assistant", "content": msg.get("content"), "tool_calls": specs}
            if "reasoning_content" in msg:
                assistant["reasoning_content"] = msg["reasoning_content"]
        if not raw:
            return None
        if len(raw) > 8 or len(json.dumps(assistant, ensure_ascii=False).encode()) > 180000:
            raise ValueError()
        ids = set()
        calls = []
        for uid, name, args in raw:
            if (
                not isinstance(uid, str)
                or not 0 < len(uid) <= 256
                or uid in ids
                or not isinstance(name, str)
                or not 0 < len(name) <= 80
                or type(args) is not dict
                or len(json.dumps(args, ensure_ascii=False)) > 100000
            ):
                raise ValueError()
            ids.add(uid)
            calls.append({"id": uid, "name": name, "args": args})
        usage = data.get("usage") or {}
        n = usage.get("total_tokens")
        if n is None and all(type(usage.get(k)) is int for k in ("input_tokens", "output_tokens")):
            n = usage["input_tokens"] + usage["output_tokens"]
        return ToolAnswer(
            "", n if type(n) is int and 0 <= n <= 1_000_000_000 else None, calls, assistant
        )
    except (AttributeError, KeyError, IndexError, ValueError, TypeError, RecursionError):
        raise Issue("工具调用格式无效或过长。请检查模型的函数调用能力和输出限制。") from None
