"""End-to-end iteration through the local HTTP API, with no external providers."""

import asyncio
import json
from contextlib import asynccontextmanager

import httpx
import pytest
from test_service import CONFIG, HEADERS, VERDICT, disabled, hand_in, ok

from asterion import Assessment, Extension
from asterion.app import create_app

ADAPTIVE = {"instructions": "列出会议要素", "strategy": "adaptive", "rounds": 12, "patience": 3}
MANUAL = {"X-Engine": "manual"}


@asynccontextmanager
async def studio(home, handler=disabled, *, extensions=(), external_executors=False):
    app = create_app(
        home,
        transport=httpx.MockTransport(handler),
        env={},
        extensions=extensions,
        external_executors=external_executors,
    )
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://127.0.0.1",
            headers={"X-Asterion": "1"},
        ) as client,
    ):

        async def settled(submitted):
            """Synchronize with the worker, then read only the public record."""
            assert submitted.status_code == 202, submitted.text
            uid = submitted.json()["id"]
            if job := app.state.worker.jobs.get(uid):
                await asyncio.wait_for(job, 10)
            return (await client.get("/api/runs/" + uid)).raise_for_status().json()

        yield client, settled


@pytest.mark.parametrize("interruption", ["failed", "cancelled"])
def test_late_review_resumes_after_restart_and_stops_at_acceptance(tmp_path, interruption):
    required = ["日期", "地点", "参会人", "议程", "主持人", "时区"]
    drafts = ["、".join(required[:n]) for n in range(1, 7)]
    task = {**ADAPTIVE, "required": required}
    settings = {**CONFIG, "planner_model": "planner", "reviewer_model": "judge"}
    headers = {**HEADERS, "X-Plan-Model": "planner", "X-Review-Model": "judge"}
    calls = []
    reviews = []
    pending = asyncio.Event()

    async def provider(request):
        payload = json.loads(request.content)
        model = payload["model"]
        calls.append(model)
        if model == "planner":
            return ok("逐项补齐")
        if model == "writer":
            return ok(drafts[calls.count("writer") - 1])
        reviews.append(payload)
        if len(reviews) == 5:
            if interruption == "failed":
                return ok("{}")
            pending.set()
            await asyncio.Event().wait()
        return ok(VERDICT)

    async def scenario():
        async with studio(tmp_path, provider) as (c, settled):
            await c.put("/api/settings", json=settings)
            preview = await c.post("/api/preview", json=task)
            assert preview.raise_for_status().json()["max_calls"] == 25
            assert not calls
            launch = await c.post("/api/runs", json=task, headers=headers)
            path = "/api/runs/" + launch.raise_for_status().json()["id"]
            if interruption == "cancelled":
                await asyncio.wait_for(pending.wait(), 5)
                saved = (await c.post(path + "/stop")).raise_for_status().json()
            else:
                saved = await settled(launch)
            assert saved["status"] == interruption and saved["stage"] == "review"
            assert [v["output"] for v in saved["versions"]] == drafts[:5]
            assert saved["best"] == 4 and saved["versions"][-1]["review"] is None
            assert calls == ["planner"] + ["writer", "judge"] * 5

        async with studio(tmp_path, provider) as (c, settled):
            await c.put("/api/settings", json=settings)
            done = await settled(await c.post(path + "/resume", headers=headers))
            assert done["status"] == "completed" and done["stop_reason"] == "accepted"
            assert done["best"] == 6 and [v["output"] for v in done["versions"]] == drafts
            assert done["versions"][:4] == saved["versions"][:4]
            assert reviews[4] == reviews[5]
            assert calls[11:] == ["judge", "writer", "judge"]
            assert done["requests"] == len(calls)

    asyncio.run(scenario())


def test_stalled_run_can_be_decided_and_revised_beyond_round_four(tmp_path):
    task = {
        **ADAPTIVE,
        "patience": 4,
        "required": ["北京时间"],
        "criteria": ["时间明确"],
        "confirm_unverified": True,
    }

    async def scenario():
        async with studio(tmp_path, external_executors=True) as (c, settled):
            row = await settled(await c.post("/api/runs", json=task, headers=MANUAL))
            path = "/api/runs/" + row["id"]
            row = await settled(await hand_in(c, row, "核对时区"))
            for n in range(1, 6):
                assert row["handoff"]["phase"] == "write" and row["handoff"]["round"] == n
                row = await settled(await hand_in(c, row, f"会议安排 {n}，上午九点"))
                assert row["handoff"]["phase"] == "review"
                row = await settled(await hand_in(c, row, VERDICT))
            assert row["status"] == "needs_review" and row["stop_reason"] == "stalled"
            assert [v["iteration"]["stale"] for v in row["versions"]] == [0, 1, 2, 3, 4]
            assert row["best"] == 1 and "handoff" not in row

            choice = {"round": 5, "flags": [False], "reason": "未说明时区"}
            judged = (await c.post(path + "/decision", json=choice)).raise_for_status().json()
            assert judged["versions"][4]["effective"] == [False]
            request = {"round": 5, "version_count": 5, "feedback": "补全时区"}
            row = await settled(await c.post(path + "/revise", headers=MANUAL, json=request))
            assert row["handoff"]["round"] == 6 and row["handoff"]["parent"] == 5
            assert request["feedback"] in row["handoff"]["content"]
            assert choice["reason"] not in row["handoff"]["content"]
            row = await settled(await hand_in(c, row, "会议安排 6，北京时间上午九点"))
            row = await settled(await hand_in(c, row, VERDICT))
            assert row["status"] == "needs_review" and len(row["versions"]) == 6
            assert (await c.post(path + "/revise", headers=MANUAL, json=request)).status_code == 409
            approve = {"round": 6, "flags": [True], "reason": "已核对时区"}
            done = (await c.post(path + "/decision", json=approve)).raise_for_status().json()
            assert done["status"] == "completed" and done["best"] == 6 and done["requests"] == 0

    asyncio.run(scenario())


@pytest.mark.parametrize("rounds", [4, 7])
def test_optimize_still_uses_all_rounds_when_every_candidate_passes(tmp_path, rounds):
    def solve(_task, _context, versions):
        return f"方案 {len(versions) + 1}"

    extension = Extension("plans", "1", "Plans", lambda *_: Assessment(), solve=solve)
    headers = {"X-Engine": "local", "X-Extension": extension.identifier}
    task = {"instructions": "给出方案", "strategy": "optimize", "rounds": rounds}

    async def scenario():
        async with studio(tmp_path, extensions=[extension], external_executors=True) as (c, settled):
            done = await settled(await c.post("/api/runs", json=task, headers=headers))
            assert done["status"] == "completed" and done["stop_reason"] == "budget"
            assert len(done["versions"]) == rounds and all(v["ok"] for v in done["versions"])
            assert done["requests"] == 0 and done["best"] == 1

    asyncio.run(scenario())
