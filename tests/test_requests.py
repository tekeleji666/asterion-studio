"""Retries of an acknowledged or ambiguous launch must not run the task twice."""

import asyncio

from test_service import CONFIG, HEADERS, finished, ok, workspace

KEY = "d38de64b42e745daa4bf4faa0780b124"


def test_same_launch_key_in_progress_and_after_restart(tmp_path):
    sent = []

    async def scenario():
        started = asyncio.Event()
        allow = asyncio.Event()

        async def handler(req):
            sent.append(req)
            started.set()
            await allow.wait()
            return ok("结果")

        data = {"instructions": "小结", "mode": "direct"}
        path = "/api/runs"
        headers = {**HEADERS, "Idempotency-Key": KEY}
        async with workspace(tmp_path, handler, external_executors=True) as c:
            await c.put("/api/settings", json=CONFIG)
            initial = await c.post(path, headers=headers, json=data)
            assert initial.status_code == 202
            uid = initial.json()["id"]
            await asyncio.wait_for(started.wait(), 1)
            copies = await asyncio.gather(*(c.post(path, headers=headers, json=data) for _ in range(6)))
            assert all(r.status_code == 202 and r.json() == initial.json() for r in copies)
            assert (
                await c.post(path, json={**data, "instructions": "different"}, headers=headers)
            ).status_code == 409
            assert (
                await c.post(path, json=data, headers={**headers, "X-Engine": "manual"})
            ).status_code == 409
            assert len((await c.get(path)).json()) == len(sent) == 1
            allow.set()
            assert (await finished(c, uid))["status"] == "completed"
            assert (await c.post(path, json=data, headers=headers)).json() == initial.json()
        async with workspace(tmp_path) as c:
            await c.put("/api/settings", json=CONFIG)
            assert (await c.post(path, json=data, headers=headers)).json() == initial.json()
            assert len((await c.get(path)).json()) == 1 and len(sent) == 1
            await c.put("/api/settings", json={**CONFIG, "model": "other"})
            r = await c.post(path, json=data, headers={**headers, "X-Model": "other"})
            assert r.status_code == 409

    asyncio.run(scenario())


def test_distinguish_types_and_manual_launch_without_key(tmp_path):
    async def scenario():
        async with workspace(tmp_path, external_executors=True) as c:
            path = "/api/runs"
            manual = {"X-Engine": "manual"}
            headers = {**manual, "Idempotency-Key": KEY}
            data = {"instructions": "x", "format": "json", "output_schema": {"const": True}}
            for value in ("", KEY[:-1], KEY.upper(), "z" * 32):
                assert (
                    await c.post(path, headers={**headers, "Idempotency-Key": value}, json=data)
                ).status_code == 422
            assert (await c.get(path)).json() == []
            ids = set()
            for h in [headers, headers, manual, manual]:
                r = await c.post(path, headers=h, json=data)
                assert r.status_code == 202
                ids.add(r.json()["id"])
            assert len(ids) == 3
            assert (
                await c.post(path, headers=headers, json={**data, "output_schema": {"const": 1}})
            ).status_code == 409

    asyncio.run(scenario())
