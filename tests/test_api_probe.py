"""Connection probes use the configured provider adapter without creating runs."""

import asyncio
import json
from contextlib import asynccontextmanager

import httpx
import pytest

from asterion.app import create_app

KEY = "only-for-probe-contract-tests"
SETTINGS = {
    "base_url": "https://provider.example/v1",
    "model": "writer",
    "planner_model": "planner",
    "reviewer_model": "reviewer",
    "key": KEY,
}


@asynccontextmanager
async def connection_probe(home, respond):
    app = create_app(home, transport=httpx.MockTransport(respond), env={})
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://127.0.0.1",
            headers={"X-Asterion": "1"},
        ) as client,
    ):
        yield client


def answer():
    return httpx.Response(200, json={"choices": [{"message": {"content": "OK"}}]})


@pytest.mark.parametrize(
    ("phase", "model"),
    [(None, "writer"), ("write", "writer"), ("plan", "planner"), ("review", "reviewer")],
)
def test_probe_only_the_selected_model(tmp_path, phase, model):
    requests = []

    def receive(request):
        requests.append(request)
        return answer()

    async def exercise():
        async with connection_probe(tmp_path, receive) as client:
            params = {} if phase is None else {"phase": phase}
            result = await client.post("/api/settings/test", params=params, json=SETTINGS)
            assert result.status_code == 200
            data = result.json()
            assert data["ms"] >= 0
            assert data == {"ok": True, "phase": phase or "write", "model": model, "ms": data["ms"]}
            assert KEY not in result.text
            assert not (await client.get("/api/settings")).json()["ready"]
            assert (await client.get("/api/runs")).json() == []

    asyncio.run(exercise())
    assert len(requests) == 1
    payload = json.loads(requests[0].content)
    assert payload == {
        "model": model,
        "messages": [
            {"role": "system", "content": "Only respond with OK."},
            {"role": "user", "content": "Connection check."},
        ],
    }
    assert requests[0].headers["authorization"] == "Bearer " + KEY
    assert all(KEY.encode() not in f.read_bytes() for f in tmp_path.glob("*.sqlite3*"))


@pytest.mark.parametrize("protocol", ["chat", "messages", "responses"])
def test_probe_fallback_and_key_binding(tmp_path, protocol):
    requests = []

    def receive(request):
        requests.append(request)
        if protocol == "messages":
            return httpx.Response(200, json={"content": [{"type": "text", "text": "OK"}]})
        if protocol == "responses":
            body = {"type": "message", "content": [{"type": "output_text", "text": "OK"}]}
            return httpx.Response(200, json={"output": [body]})
        return answer()

    async def exercise():
        async with connection_probe(tmp_path, receive) as client:
            settings = {**SETTINGS, "protocol": protocol}
            saved = await client.put("/api/settings", json=settings)
            assert saved.status_code == 200 and not requests
            draft = {**settings, "key": "", "reviewer_model": "", "model": "new-writer"}
            test_url = "/api/settings/test?phase=review"
            other = {**draft, "base_url": "https://other.example"}
            assert (await client.post(test_url, json=other)).status_code == 422
            assert (await client.post("/api/settings/test?phase=other", json=draft)).status_code == 422
            assert not requests
            response = await client.post(test_url, json=draft)
            assert response.status_code == 200
            assert response.json()["model"] == "new-writer"
            assert KEY not in response.text
            assert (await client.get("/api/settings")).json() == saved.json()

    asyncio.run(exercise())
    assert len(requests) == 1
    assert json.loads(requests[0].content)["model"] == "new-writer"
    assert requests[0].url.host == "provider.example"


def test_overlapping_probe_and_failed_auth_do_not_leak_or_retry(tmp_path):
    calls = []

    async def exercise():
        started = asyncio.Event()
        finish = asyncio.Event()

        async def receive(request):
            calls.append(request)
            started.set()
            await finish.wait()
            return httpx.Response(401, json={"error": KEY})

        async with connection_probe(tmp_path, receive) as client:
            url = "/api/settings/test?phase=plan"
            pending = asyncio.create_task(client.post(url, json=SETTINGS))
            try:
                await asyncio.wait_for(started.wait(), timeout=5)
                duplicate = await client.post("/api/settings/test?phase=review", json=SETTINGS)
                assert duplicate.status_code == 409
                assert KEY not in duplicate.text
            finally:
                finish.set()
            failed = await pending
            assert failed.status_code == 422 and "401" in failed.text and KEY not in failed.text
            assert not (await client.get("/api/settings")).json()["ready"]
            assert (await client.get("/api/runs")).json() == []

    asyncio.run(exercise())
    assert len(calls) == 1
