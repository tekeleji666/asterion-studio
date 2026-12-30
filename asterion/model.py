"""Explicit, non-streaming text requests. Credentials live in memory only."""

from __future__ import annotations

import asyncio
import ipaddress
import json
import os
import re
from dataclasses import dataclass, field
from typing import Literal
from urllib.parse import urlsplit

import httpx
from pydantic import Field, field_validator, model_validator

from .tasks import Issue, Strict, parse_json
from .tool_protocol import ToolAnswer, attach, unpack_calls

PATHS = {"chat": "/chat/completions", "responses": "/responses", "messages": "/messages"}
BASE = "https://api.openai.com/v1"
MAX_REPLY = 120000


class Connection(Strict):
    protocol: Literal["chat", "responses", "messages"] = "chat"
    base_url: str = Field(default=BASE, min_length=1, max_length=400)
    model: str = Field(min_length=1, max_length=160)
    planner_model: str = Field(default="", max_length=160)
    reviewer_model: str = Field(default="", max_length=160)
    timeout: int = Field(default=90, ge=10, le=600)

    @field_validator("model", "planner_model", "reviewer_model")
    @classmethod
    def model_name(cls, v, info):
        v = v.strip()
        if not v and info.field_name != "model":
            return ""
        if not re.fullmatch(r"[A-Za-z0-9_.:/+@-]+", v):
            raise Issue("请填写模型 ID，请勿在其中填写密钥或空格。")
        return v

    @model_validator(mode="after")
    def canonical(self):
        s = self.base_url.strip().rstrip("/")
        try:
            url = urlsplit(s)
            host = url.hostname
            port = url.port
        except ValueError:
            raise Issue("请检查 API 地址和端口。") from None
        if (
            url.scheme != "https"
            or not host
            or url.username is not None
            or url.password is not None
            or "?" in s
            or "#" in s
            or "\\" in s
            or not s.isascii()
            or not re.fullmatch(r"[A-Za-z0-9._:/-]+", s)
            or any(part in (".", "..") for part in url.path.split("/"))
            or port == 0
        ):
            raise Issue("请输入 HTTPS 服务地址，不能包含账号、密钥、查询参数或相对路径。")
        if "." not in host or host.endswith((".localhost", ".local", ".")):
            raise Issue("请使用外部服务的完整域名。")
        try:
            ip = ipaddress.ip_address(host)
        except ValueError:
            if not re.fullmatch(r"[a-z0-9-]+(?:\.[a-z0-9-]+)*\.[a-z][a-z0-9-]*", host):
                raise Issue("请检查接口域名。") from None
        else:
            if not ip.is_global:
                raise Issue("请使用外部服务地址。")
        path = url.path
        for key, suffix in PATHS.items():
            if path.endswith(suffix):
                if self.protocol != key:
                    raise Issue("接口路径与协议不一致，请更换协议或仅填写基础地址。")
                path = path[: -len(suffix)]
                break
        self.base_url = (
            "https://" + host + (f":{port}" if port and port != 443 else "") + path.rstrip("/")
        )
        return self

    def roles(self, direct=False):
        result = {"write": self.model}
        if not direct:
            result["plan"] = self.planner_model or self.model
            result["review"] = self.reviewer_model or self.model
        return result

    @property
    def endpoint(self):
        return self.base_url + PATHS[self.protocol]


class Settings(Connection):
    key: str = Field(default="", max_length=2048, repr=False)

    @field_validator("key")
    @classmethod
    def valid_key(cls, v):
        v = v.strip()
        if v and not re.fullmatch(r"[\x21-\x7e]+", v):
            raise Issue("密钥不能包含空格、换行或非英文字符。")
        return v

    def config(self):
        cfg = Connection.model_validate(self.model_dump(exclude={"key"}))
        if self.key and len(self.key) >= 6 and self.key in cfg.model_dump_json():
            raise Issue("请勿将密钥写入模型 ID 或地址。")
        return cfg


class Vault:
    """Bind secrets to an exact endpoint. Neither the API nor SQLite receives their value."""

    def __init__(self, store, env=None):
        self.store = store
        env = env if env is not None else os.environ
        self.secret = ""
        self.source = ""
        self.config = None
        if env.get("ASTERION_API_KEY") or env.get("ASTERION_MODEL"):
            setting = Settings(
                model=env.get("ASTERION_MODEL", ""),
                planner_model=env.get("ASTERION_PLANNER_MODEL", ""),
                reviewer_model=env.get("ASTERION_REVIEWER_MODEL", ""),
                key=env.get("ASTERION_API_KEY", ""),
                protocol=env.get("ASTERION_PROTOCOL", "chat"),
                base_url=env.get("ASTERION_BASE_URL", BASE),
            )
            self.config = setting.config()
            self.secret = setting.key
            self.source = "env" if self.secret else ""
        elif saved := store.settings():
            self.config = Connection.model_validate(saved)

    def public(self):
        info = (
            self.config.model_dump()
            if self.config
            else {
                "protocol": "chat",
                "base_url": BASE,
                "model": "",
                "planner_model": "",
                "reviewer_model": "",
                "timeout": 90,
            }
        )
        return dict(
            **info,
            ready=bool(self.config and self.secret),
            key_source=self.source,
            endpoint=self.config.endpoint if self.config else "",
        )

    def choose(self, setting: Settings):
        cfg = setting.config()
        if len(self.secret) >= 6 and self.secret in cfg.model_dump_json():
            raise Issue("请勿将密钥写入模型 ID 或地址。")
        if setting.key:
            return cfg, setting.key, "session"
        if self.config and self.config.endpoint == cfg.endpoint:
            return cfg, self.secret, self.source
        return cfg, "", ""

    def save(self, setting):
        cfg, key, source = self.choose(setting)
        if not key:
            raise Issue("首次连接或更换地址时，请重新填写密钥。")
        self.store.put_settings(cfg.model_dump())
        self.config, self.secret, self.source = cfg, key, source
        return self.public()

    def clear(self):
        self.store.put_settings(None)
        self.config, self.secret, self.source = None, "", ""

    def client(self, transport=None, override: Settings | None = None):
        cfg, key, _ = self.choose(override) if override else (self.config, self.secret, self.source)
        if cfg is None or not key:
            raise Issue("请先配置模型接口和密钥。")
        return Client(cfg, key, transport)


@dataclass(frozen=True)
class Answer:
    text: str
    tokens: int | None


def unpack_text(proto: str, data) -> Answer:
    try:
        if proto == "responses":
            if data.get("status") not in (None, "completed"):
                raise Issue("模型回复未完成，请缩短输入或调整任务要求。")
            text = "\n".join(
                b["text"]
                for item in data["output"]
                if item.get("type") == "message"
                for b in item["content"]
                if b.get("type") == "output_text"
            )
        elif proto == "messages":
            if data.get("stop_reason") in ("max_tokens", "refusal"):
                raise Issue("模型未能完整回复。请调整任务说明或缩短输出。")
            text = "\n".join(b["text"] for b in data["content"] if b.get("type") == "text")
        else:
            info = data["choices"][0]
            if info.get("finish_reason") in ("length", "content_filter"):
                raise Issue("服务商截断了回复。请缩短输出要求或检查服务商限制。")
            text = info["message"]["content"]
            if isinstance(text, list):
                text = "\n".join(b["text"] for b in text if b.get("type") == "text")
        usage = data.get("usage") or {}
        tokens = usage.get("total_tokens")
        if tokens is None and all(type(usage.get(k)) is int for k in ("input_tokens", "output_tokens")):
            tokens = usage["input_tokens"] + usage["output_tokens"]
        if type(tokens) is not int or not 0 <= tokens <= 1_000_000_000:
            tokens = None
        if not isinstance(text, str) or not text.strip():
            raise ValueError()
        text.encode("utf8")
    except (LookupError, AttributeError, TypeError, ValueError) as exc:
        if isinstance(exc, Issue):
            raise
        raise Issue("回复不含可用文本，请核对接口协议、模型和服务商输出。") from None
    if len(text) > MAX_REPLY:
        raise Issue("回复超过 120,000 字符，请缩短输出。")
    return Answer(text.strip(), tokens)


@dataclass(frozen=True)
class Client:
    cfg: Connection
    key: str = field(repr=False)
    transport: object = field(default=None, repr=False)

    async def ask(
        self, system: str, prompt: str, *, phase: str = "write", tools=(), turns=(), final=False
    ) -> Answer | ToolAnswer:
        headers = {"Accept": "application/json"}
        body = {"model": self.cfg.roles()[phase]}
        if self.cfg.protocol == "messages":
            headers.update({"x-api-key": self.key, "anthropic-version": "2023-06-01"})
            body.update(system=system, messages=[{"role": "user", "content": prompt}], max_tokens=4096)
        else:
            headers["Authorization"] = "Bearer " + self.key
            if self.cfg.protocol == "responses":
                body.update(instructions=system, input=prompt, store=False)
            else:
                body.update(
                    messages=[
                        {"role": "system", "content": system},
                        {"role": "user", "content": prompt},
                    ]
                )
        if tools:
            attach(self.cfg.protocol, body, tools, turns, final=final)
        try:
            async with asyncio.timeout(self.cfg.timeout):
                async with (
                    httpx.AsyncClient(
                        transport=self.transport,
                        timeout=self.cfg.timeout,
                        follow_redirects=False,
                        trust_env=False,
                    ) as http,
                    http.stream("POST", self.cfg.endpoint, json=body, headers=headers) as result,
                ):
                    if not 200 <= result.status_code < 300:
                        status = result.status_code
                        msg = {
                            400: "请核对模型和输入长度。",
                            401: "请检查密钥是否有效。",
                            403: "请检查密钥权限和模型访问范围。",
                            404: "请检查基础地址、协议和模型 ID。",
                            429: "已达到限流或额度上限，稍后再试。",
                        }
                        raise Issue(
                            f"服务返回 HTTP {status}。" + msg.get(status, "请检查模型服务和地址。")
                        )
                    raw = bytearray()
                    async for chunk in result.aiter_bytes():
                        if len(raw) + len(chunk) > 2_000_000:
                            raise Issue("服务返回内容过大，请减少输出长度。")
                        raw.extend(chunk)
        except (TimeoutError, httpx.TimeoutException):
            raise Issue("模型请求超时。请检查网络或增加超时时间。") from None
        except (httpx.HTTPError, OSError):
            raise Issue("无法连接模型服务。请检查域名、证书或网络。") from None
        try:
            parsed = parse_json(raw.decode("utf-8-sig"))
        except (ValueError, UnicodeError):
            raise Issue("服务返回的内容不是 JSON，请核对 API 基础地址。") from None
        if tools and (step := unpack_calls(self.cfg.protocol, parsed)):
            if len(self.key) >= 6 and self.key in json.dumps(
                [step.assistant, step.calls], ensure_ascii=False
            ):
                raise Issue("工具消息含当前密钥，已阻止执行。")
            return step
        answer = unpack_text(self.cfg.protocol, parsed)
        if len(self.key) >= 6 and self.key in answer.text:
            raise Issue("返回文本含当前密钥，已阻止写入记录。请检查服务配置。")
        return answer
