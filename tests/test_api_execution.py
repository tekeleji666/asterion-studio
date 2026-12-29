"""The default server never substitutes another executor for a provider failure."""

import asyncio

import httpx
import pytest
from test_service import CONFIG, HEADERS, TASK, finished, hand_in, ok, workspace

from asterion import Assessment, Extension
from asterion.app import create_app


def test_api_required_even_with_solver_registered(tmp_path):
    calls = []

    def provider(request):
        calls.append("provider")
        assert request.headers["Authorization"] == "Bearer " + CONFIG["key"]
        return ok("provider output")

    def assess(task, stages, output):
        calls.append("assess")
        return Assessment(checks={"provider result": output == "provider output"})

    def solver(*args):
        pytest.fail("Only the plugin assessor should be invoked")

    plugin = Extension("measure", "1", "Measurement", assess, solve=solver)
    headers = {**HEADERS, "X-Extension": plugin.identifier}
    data = {**TASK, "mode": "direct"}

    async def scenario():
        async with workspace(tmp_path, provider, extensions=[plugin]) as c:
            info = (await c.get("/api/extensions")).json()
            assert info["external_executors"] is False
            assert info["extensions"][0]["local"] is False
            assert "solve" not in info["roles"]["executor"]["tools"]
            assert (await c.post("/api/runs", headers=headers, json=data)).status_code == 422
            for configured in (False, True):
                if configured:
                    (await c.put("/api/settings", json=CONFIG)).raise_for_status()
                for engine in ("manual", "local"):
                    result = await c.post(
                        "/api/runs", headers={**headers, "X-Engine": engine}, json=data
                    )
                    assert result.status_code == 403 and "API" in result.json()["detail"]
                assert (await c.get("/api/runs")).json() == [] and not calls
            result = await c.post("/api/runs", headers=headers, json=data)
            record = await finished(c, result.raise_for_status().json()["id"])
            assert record["engine"] == "api" and record["status"] == "completed"
            assert record["versions"][0]["output"] == "provider output"
            assert record["requests"] == 1 and calls == ["provider", "assess"]

    asyncio.run(scenario())


def test_disabled_handoff_remains_durable_but_cannot_advance(tmp_path):
    async def scenario():
        async with workspace(tmp_path, external_executors=True) as c:
            ticket = await c.post("/api/runs", headers={"X-Engine": "manual"}, json=TASK)
            uid = ticket.raise_for_status().json()["id"]
            waiting = await finished(c, uid)
            assert waiting["status"] == "waiting"
        path = "/api/runs/" + uid
        reply = {"step_id": waiting["handoff"]["id"], "answer": "plan"}
        async with workspace(tmp_path) as c:
            public = (await c.get(path)).json()
            assert public["task"] == waiting["task"]
            assert "handoff" not in public and "sharing" not in public
            for method, url, value in (
                ("POST", "/api/bridge/start", TASK),
                ("POST", "/api/bridge/claim", {"code": "a" * 24}),
                ("GET", "/api/bridge/" + uid, None),
                ("POST", "/api/bridge/" + uid + "/reply", reply),
                ("POST", path + "/reply", reply),
                ("POST", path + "/share", None),
                ("DELETE", path + "/share", None),
                ("POST", path + "/resume", None),
                ("POST", path + "/revise", {"round": 1, "version_count": 1, "feedback": "x"}),
                ("POST", path + "/decision", {"round": 1, "flags": [True], "reason": "ok"}),
            ):
                response = await c.request(method, url, json=value, headers={"X-Engine": "manual"})
                assert response.status_code == 403, (method, url, response.text)
            assert len((await c.get("/api/runs")).json()) == 1
            assert (await c.get(path)).json() == public
        async with workspace(tmp_path, external_executors=True) as c:
            again = await finished(c, uid)
            assert again["handoff"] == waiting["handoff"]
            assert (await hand_in(c, again, "plan")).status_code == 202
            assert (await finished(c, uid))["handoff"]["phase"] == "write"

    asyncio.run(scenario())


@pytest.mark.parametrize("status", [401, 429, 503])
def test_provider_error_remains_an_error(tmp_path, status):
    async def scenario():
        def unavailable(_):
            return httpx.Response(status)

        async with workspace(tmp_path, unavailable) as c:
            (await c.put("/api/settings", json=CONFIG)).raise_for_status()
            result = await c.post("/api/runs", headers=HEADERS, json=TASK)
            uid = result.raise_for_status().json()["id"]
            failed = await finished(c, uid)
            assert failed["status"] == "failed" and str(status) in failed["error"]
            assert failed["requests"] == 1 and failed["engine"] == "api"
            assert not failed["versions"] and "handoff" not in failed
            for engine in ("manual", "local"):
                response = await c.post("/api/runs/" + uid + "/resume", headers={"X-Engine": engine})
                assert response.status_code == 403
            assert (await finished(c, uid)) == failed

    asyncio.run(scenario())


def test_execution_mode_cannot_be_enabled_by_a_truthy_string(tmp_path):
    with pytest.raises(TypeError, match="boolean"):
        create_app(tmp_path, env={}, external_executors="false")
