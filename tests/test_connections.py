"""Test the request and response contracts without a model service."""

import asyncio
import json

import httpx
import pytest
from pydantic import ValidationError

from asterion import Issue
from asterion.model import PATHS, Client, Connection, Settings, Vault, unpack_text
from asterion.storage import Store

BASE = "https://gateway.example/v1"
DUMMY = "unit-test-value"


def chat(text):
    return {"choices": [{"message": {"content": text}}], "usage": {"total_tokens": 7}}


@pytest.mark.parametrize("proto", list(PATHS))
def test_protocols(proto):
    def reply(req):
        assert str(req.url) == BASE + PATHS[proto]
        assert req.method == "POST"
        body = json.loads(req.content)
        assert body["model"] == "other"
        assert DUMMY not in req.content.decode()
        if proto == "messages":
            assert req.headers["x-api-key"] == DUMMY and "authorization" not in req.headers
            assert req.headers["anthropic-version"] and body["max_tokens"] > 0
            assert body["system"] == "s" and body["messages"][0]["content"] == "u"
            data = {
                "content": [{"type": "text", "text": "ok"}],
                "usage": {"input_tokens": 2, "output_tokens": 5},
            }
        elif proto == "responses":
            assert req.headers["authorization"] == "Bearer " + DUMMY
            assert body["input"] == "u" and body["instructions"] == "s" and body["store"] is False
            data = {
                "output": [{"type": "message", "content": [{"type": "output_text", "text": "ok"}]}],
                "usage": {"total_tokens": 7},
            }
        else:
            assert req.headers["authorization"] == "Bearer " + DUMMY
            assert body["messages"] == [
                {"role": "system", "content": "s"},
                {"role": "user", "content": "u"},
            ]
            data = chat("ok")
        return httpx.Response(200, json=data)

    c = Connection(
        protocol=proto, base_url=BASE + PATHS[proto] + "/", model="m", reviewer_model="other"
    )
    assert c.base_url == BASE
    client = Client(c, DUMMY, httpx.MockTransport(reply))
    answer = asyncio.run(client.ask("s", "u", phase="review"))
    assert answer.text == "ok" and answer.tokens == 7


@pytest.mark.parametrize(
    "base",
    [
        "http://example.org/v1",
        "https://localhost:88",
        "https://127.0.0.1",
        "https://192.168.1.1",
        "https://user:password@external.example/v1",
        "file:///url",
        "https://e.example?token=1",
        "https://e.example/../path",
        "https://gateway.example/v1/messages",
        "https://gw.local",
        "https://x.example/路径",
        "https://host.example:99999",
        "https://host.example/#x",
    ],
)
def test_invalid_address(base):
    with pytest.raises(ValidationError):
        Connection(base_url=base, model="m")


@pytest.mark.parametrize("code", [301, 307, 400, 401, 403, 404, 429, 500, 503])
def test_errors_redacted_and_redirects_not_followed(code):
    calls = []

    def error(req):
        calls.append(req)
        return httpx.Response(code, headers={"Location": "https://elsewhere.example"}, text=DUMMY)

    c = Client(Connection(base_url=BASE, model="m"), DUMMY, httpx.MockTransport(error))
    with pytest.raises(Issue) as error:
        asyncio.run(c.ask("s", "u"))
    assert str(code) in str(error.value)
    assert len(calls) == 1
    assert DUMMY not in repr(c) and DUMMY not in str(error.value)


@pytest.mark.parametrize("data", [chat("contains " + DUMMY), {}, chat(" " * 100), chat("x" * 120001)])
def test_unusable_and_sensitive_output(data):
    c = Client(
        Connection(base_url=BASE, model="m"),
        DUMMY,
        httpx.MockTransport(lambda _: httpx.Response(200, json=data)),
    )
    with pytest.raises(Issue) as e:
        asyncio.run(c.ask("s", "u"))
    assert DUMMY not in str(e.value)


@pytest.mark.parametrize(
    "proto,value",
    [
        ("responses", {"status": "incomplete"}),
        ("messages", {"stop_reason": "max_tokens"}),
        ("chat", {"choices": [{"finish_reason": "length"}]}),
    ],
)
def test_incomplete_output(proto, value):
    with pytest.raises(Issue):
        unpack_text(proto, value)


def test_timeout_does_not_repeat():
    calls = []

    def reply(req):
        calls.append(1)
        raise httpx.ReadTimeout(DUMMY)

    client = Client(Connection(base_url=BASE, model="m"), DUMMY, httpx.MockTransport(reply))
    with pytest.raises(Issue, match="超时") as e:
        asyncio.run(client.ask("s", "u"))
    assert DUMMY not in str(e.value) and len(calls) == 1


def test_credentials_are_bound_to_endpoint_and_not_persisted(tmp_path):
    store = Store(tmp_path)
    vault = Vault(store, {})
    assert not vault.public()["ready"]
    params = Settings(model="m", base_url=BASE, key=DUMMY)
    public = vault.save(params)
    assert public["ready"] and public["key_source"] == "session"
    assert DUMMY not in repr(params) + repr(public) + repr(store.settings())
    vault.save(Settings(model="new", base_url=BASE))
    assert vault.client().key == DUMMY
    for base in [BASE + "/other", "https://other.example"]:
        with pytest.raises(Issue):
            vault.save(Settings(model="m", base_url=base))
    with pytest.raises(Issue):
        vault.save(Settings(model="m", base_url=BASE, protocol="responses"))
    assert vault.public()["model"] == "new"
    assert not Vault(Store(tmp_path), {}).public()["ready"]
    assert all(DUMMY.encode() not in f.read_bytes() for f in tmp_path.glob("*.sqlite3*"))
    vault.clear()
    assert not vault.public()["ready"] and store.settings() is None


def test_environment_is_opt_in_and_transient(tmp_path):
    env = {
        "ASTERION_API_KEY": DUMMY,
        "ASTERION_BASE_URL": BASE,
        "ASTERION_MODEL": "m",
        "ASTERION_PLANNER_MODEL": "p",
    }
    store = Store(tmp_path)
    vault = Vault(store, env)
    assert vault.public()["key_source"] == "env"
    assert vault.client().cfg.roles() == {"plan": "p", "write": "m", "review": "m"}
    assert store.settings() is None
    vault.clear()
    assert not vault.public()["ready"] and Vault(store, env).public()["ready"]
