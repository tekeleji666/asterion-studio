"""Local-only HTTP interface for the editor and workflow engine."""

from __future__ import annotations

import asyncio
import json
import os
import time
from contextlib import asynccontextmanager, contextmanager, nullcontext
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, Body, Depends, FastAPI, Header, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import ValidationError

from . import __version__, execution_scope, isolation, mcp_tools
from .data_rules import RulePreview, Source, compute, prepare_rules
from .evolution import rank
from .extensions import Registry
from .memory import import_skill, retrieve
from .model import Settings, Vault
from .revisions import validate_revision
from .roles import RoleRuntime
from .sharing import Claim, Shares, candidate_round, observation
from .storage import Conflict, Missing, Store, now
from .tasks import (
    MAX_UPLOAD,
    Candidate,
    Decision,
    HandoffReply,
    Issue,
    Material,
    Note,
    Revision,
    Task,
    export_task,
    import_task,
    validation_message,
)
from .verification import decide
from .worker import Worker, new_run
from .workflow import Workflow, plan_text, preview, review

WEB = Path(__file__).resolve().with_name("web")
MAX_BODY = 2_000_000


@contextmanager
def exclusive(folder):
    with (folder / "studio.lock").open("a+b") as f:
        if not f.tell():
            f.write(b"\x00")
            f.flush()
        f.seek(0)
        try:
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise RuntimeError("工作区已被占用，请关闭原服务或修改 ASTERION_HOME。") from None
        yield


def local_home():
    return Path(os.getenv("ASTERION_HOME") or Path.home() / ".asterion-studio").expanduser()


def create_app(
    home=None,
    *,
    transport=None,
    env=None,
    control=None,
    extensions=(),
    modules=(),
    external_executors: bool = False,
):
    if type(external_executors) is not bool:
        raise TypeError("external_executors must be a boolean")
    registry = Registry(extensions, modules)
    profiles = RoleRuntime().describe()
    if not external_executors:
        tools = profiles["executor"]["tools"]
        profiles["executor"]["tools"] = [tool for tool in tools if tool != "solve"]
    store = Store(Path(home) if home else local_home())
    try:
        vault = Vault(store, env)
    except (ValidationError, Issue):
        raise RuntimeError(
            "模型配置无效。请检查 ASTERION_MODEL、ASTERION_BASE_URL、ASTERION_PROTOCOL 和密钥格式。"
        ) from None
    worker = Worker(store)
    shares = Shares()
    testing = asyncio.Lock()

    @asynccontextmanager
    async def lifespan(_):
        with exclusive(store.home), control.register(store.home) if control else nullcontext():
            store.recover()
            try:
                yield
            finally:
                await worker.shutdown()

    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    app.state.store = store
    app.state.worker = worker

    def require_external():
        if not external_executors:
            raise HTTPException(403, "此工作区仅支持模型 API 执行。")

    def require_engine(engine):
        if engine != "api":
            require_external()

    handoff = APIRouter(dependencies=[Depends(require_external)])

    @app.middleware("http")
    async def guard(req: Request, call_next):
        host = req.headers.get("host", "").lower()
        name, sep, port = host.partition(":")

        def fail(reason, code):
            return JSONResponse({"detail": reason}, status_code=code)

        if name not in {"127.0.0.1", "localhost"} or (sep and not port.isdigit()):
            return fail("仅允许本机访问。", 403)
        if req.url.path.startswith("/api/"):
            if req.headers.get("x-asterion") != "1" or req.headers.get(
                "sec-fetch-site", "same-origin"
            ) not in {"same-origin", "none"}:
                return fail("需要本机工作台请求。", 403)
            if req.headers.get("origin", "http://" + host) != "http://" + host:
                return fail("拒绝跨站请求。", 403)
            if req.method in ("POST", "PUT", "PATCH", "DELETE"):
                size = req.headers.get("content-length", "0")
                if (
                    len(size) > 8
                    or not size.isdigit()
                    or int(size) > MAX_BODY
                    or "transfer-encoding" in req.headers
                ):
                    return fail("请求过大，请减少输入或材料。", 413)
        res = await call_next(req)
        res.headers.update(
            {
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
                "Content-Security-Policy": "default-src 'none'; base-uri 'none'; frame-ancestors 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; form-action 'self'",
                "Referrer-Policy": "no-referrer",
                "X-Frame-Options": "DENY",
            }
        )
        return res

    @app.exception_handler(Issue)
    async def invalid(_, exc):
        code = 404 if isinstance(exc, Missing) else 409 if isinstance(exc, Conflict) else 422
        return JSONResponse({"detail": str(exc)}, status_code=code)

    @app.exception_handler(RequestValidationError)
    async def validation_failed(_, exc):
        return JSONResponse({"detail": validation_message(exc.errors())}, status_code=422)

    @app.get("/")
    async def root():
        return FileResponse(WEB / "index.html")

    app.mount("/assets", StaticFiles(directory=WEB), name="assets")

    @app.get("/api/health")
    async def health():
        return {"app": "Asterion Studio", "version": __version__}

    @app.get("/api/extensions")
    async def extensions_list():
        extensions = registry.describe()
        if not external_executors:
            for extension in extensions:
                extension["local"] = False
        return {
            "extensions": extensions,
            "roles": profiles,
            "external_executors": external_executors,
        }

    @app.get("/api/execution/tools")
    async def registered():
        return {"tools": [mcp_tools.public(v) for v in mcp_tools.registry(store.home).values()]}

    @app.post("/api/execution/probe")
    async def runtime_check():
        if testing.locked():
            raise Conflict("请等待当前检查结束。")
        async with testing:
            return {"runtime": await isolation.probe()}

    @app.get("/api/skills/{uid}/history")
    async def history(uid: str):
        return store.history(uid)

    @app.get("/api/runs/{uid}/artifacts/{number}")
    async def artifacts(uid: str, number: int):
        data = await asyncio.to_thread(execution_scope.archive, store.run(uid), number)
        return Response(
            data,
            media_type="application/zip",
            headers={"Content-Disposition": f'attachment; filename="artifacts-r{number}.zip"'},
        )

    @app.post("/api/memory/suggest")
    async def suggest(query: Annotated[str, Body(max_length=35000)]):
        rows = store.note_texts()
        return await asyncio.to_thread(RoleRuntime().call, "memory", "retrieve", retrieve, query, rows)

    @app.post("/api/memory/import")
    async def read_memory(request: Request, filename: str):
        return import_skill(filename, await request.body())

    @app.get("/api/settings")
    async def settings():
        return vault.public()

    @app.put("/api/settings")
    async def change(value: Settings):
        return vault.save(value)

    @app.delete("/api/settings")
    async def disconnect():
        vault.clear()
        return vault.public()

    @app.post("/api/settings/test")
    async def test(value: Settings, phase: Literal["write", "plan", "review"] = "write"):
        if testing.locked():
            raise Conflict("请等待上一次连接测试结束。")
        async with testing:
            client = vault.client(transport, value)
            start = time.perf_counter()
            await client.ask("Only respond with OK.", "Connection check.", phase=phase)
            return {
                "ok": True,
                "phase": phase,
                "model": client.cfg.roles()[phase],
                "ms": round((time.perf_counter() - start) * 1000),
            }

    @app.post("/api/import")
    async def read_pack(request: Request, filename: str):
        blob = await request.body()
        if len(blob) > MAX_UPLOAD:
            raise Issue("任务包不得超过 1.5 MB。")
        return import_task(filename, blob)

    @app.post("/api/export")
    async def write_pack(task: Task, materials: bool = False):
        return Response(
            export_task(task, materials),
            media_type="application/zip",
            headers={"Content-Disposition": 'attachment; filename="task.zip"'},
        )

    @app.post("/api/data/columns")
    async def columns(material: Material):
        return await asyncio.to_thread(Source(material).describe)

    @app.post("/api/data/preview")
    async def compute_preview(request: RulePreview):
        result = await asyncio.to_thread(compute, request.rule, Source(request.material))
        return result.preview()

    @app.post("/api/data/correction")
    async def correction(value: Candidate, extension: Annotated[str, Header(alias="X-Extension")] = ""):
        try:
            workflow = await asyncio.to_thread(
                Workflow, value.task, extension=registry.resolve(extension)
            )
            proposal = await asyncio.to_thread(workflow.preview_correction, value.output)
        except Issue:
            raise
        except Exception:  # noqa: BLE001 - do not leak private third-party exceptions
            raise Issue("复验失败，已保留原文，请核对插件配置。") from None
        proposal["report"].pop("output")
        return proposal

    @app.post("/api/evaluate")
    async def evaluate(value: Candidate, extension: Annotated[str, Header(alias="X-Extension")] = ""):
        workflow = await asyncio.to_thread(Workflow, value.task, extension=registry.resolve(extension))
        try:
            report = await asyncio.to_thread(workflow.inspect_output, value.output)
        except Issue:
            raise
        except Exception:  # noqa: BLE001 - keep errors inside the trusted host
            raise Issue("本机插件检查失败，请检查输入或插件配置。") from None
        return {k: report[k] for k in ("passed", "checks", "evidence", "facts", "metric", "unchecked")}

    @app.post("/api/preview")
    async def plan(task: Task):
        info = await asyncio.to_thread(preview, task)
        return await asyncio.to_thread(execution_scope.view, store, task, info)

    @app.get("/api/runs/{uid}/preview")
    async def continuation(uid: str):
        run = store.run(uid)
        task = Task.model_validate(run["task"])
        info = await asyncio.to_thread(preview, task)
        return await asyncio.to_thread(execution_scope.view, store, task, info, run)

    @app.get("/api/library/{kind}")
    async def entries(kind: Literal["tasks", "notes"]):
        return store.entries(kind)

    @app.get("/api/library/{kind}/{uid}")
    async def fetch(kind: Literal["tasks", "notes"], uid: str):
        return store.get(kind, uid)

    @app.post("/api/library/tasks")
    async def save_task(task: Task):
        return store.save("tasks", task.model_dump())

    @app.put("/api/library/tasks/{uid}")
    async def update_task(uid: str, revision: int, task: Task):
        return store.save("tasks", task.model_dump(), uid, revision)

    @app.post("/api/library/notes")
    async def save_note(note: Note):
        return store.save("notes", note.model_dump())

    @app.put("/api/library/notes/{uid}")
    async def update_note(uid: str, revision: int, note: Note):
        return store.save("notes", note.model_dump(), uid, revision)

    @app.delete("/api/library/{kind}/{uid}")
    async def delete_item(kind: Literal["tasks", "notes"], uid: str, revision: int):
        store.remove(kind, uid, revision)
        return {"deleted": True}

    @app.get("/api/runs")
    async def runs():
        return store.runs()

    def public_run(uid):
        record = store.run(uid)
        if external_executors and record.get("engine") == "manual":
            record["sharing"] = shares.state(uid)
        record["candidate_round"] = candidate_round(record)
        record["has_pending_output"] = "pending_output" in record
        record["has_pending_response"] = record.pop("pending_response", None) is not None
        record.pop("stage_data", None)
        record.pop("pending_artifacts", None)
        if session := record.pop("session", None):
            record["progress"] = {
                k: session.get(k)
                for k in (
                    "round",
                    "index",
                    "completed",
                    "spent",
                    "children",
                    "folds",
                    "attempt",
                    "diagnostic",
                )
            }
        record.pop("uncertain_calls", None)
        if scope := record.pop("execution_scope", None):
            record["permission"] = scope["digest"]
        record.pop("pending_output", None)
        record.pop("pending_reply", None)
        if not external_executors or record["status"] != "waiting":
            record.pop("handoff", None)
        return record

    @app.get("/api/runs/{uid}")
    async def run(uid: str):
        return public_run(uid)

    def connection(model, endpoint, planner, reviewer, mode):
        client = vault.client(transport)
        confirmed = {"write": model}
        if mode != "direct":
            confirmed.update(plan=planner or model, review=reviewer or model)
        if confirmed != client.cfg.roles(mode == "direct") or endpoint != client.cfg.endpoint:
            raise Conflict("模型配置已改变，请刷新并确认发送地址。")
        return client

    @app.post("/api/runs", status_code=202)
    async def launch(
        task: Task,
        request_id: Annotated[
            str | None, Header(alias="Idempotency-Key", pattern=r"^[a-f0-9]{32}$")
        ] = None,
        model: Annotated[str, Header(alias="X-Model")] = "",
        endpoint: Annotated[str, Header(alias="X-Endpoint")] = "",
        engine: Annotated[Literal["api", "local", "manual"], Header(alias="X-Engine")] = "api",
        extension: Annotated[str, Header(alias="X-Extension")] = "",
        planner: Annotated[str, Header(alias="X-Plan-Model")] = "",
        reviewer: Annotated[str, Header(alias="X-Review-Model")] = "",
        permission: Annotated[str, Header(alias="X-Execution-Approval")] = "",
    ):
        require_engine(engine)
        if task.data_rules:
            await asyncio.to_thread(prepare_rules, task)
        ext = registry.resolve(extension)
        client = None if engine != "api" else connection(model, endpoint, planner, reviewer, task.mode)
        new = new_run(task, client, ext, manual=engine == "manual")
        if request_id:
            # One process owns the workspace. No await separates the lookup
            # and first commit, even when preparation above awaited I/O.
            try:
                prior = store.run(request_id)
            except Missing:
                new["id"] = request_id
            else:
                # The same request may be retried across a schema upgrade.
                prior["task"] = Task.model_validate(prior["task"]).model_dump()
                fields = ("task", "engine", "extension", "models", "endpoint", "protocol")
                if any(
                    json.dumps(new[k], sort_keys=True) != json.dumps(prior.get(k), sort_keys=True)
                    for k in fields
                ):
                    raise Conflict("本次提交标识已用于其他任务或配置，请重新核对后开始。")
                return {"id": prior["id"]}
        if task.execution:
            scope = execution_scope.resolve(store, task)
            execution_scope.confirm(scope, permission)
            new["execution_scope"] = scope
        return {"id": worker.launch(new, client, ext)}

    @app.post("/api/runs/{uid}/resume", status_code=202)
    async def resume(
        uid: str,
        model: Annotated[str, Header(alias="X-Model")] = "",
        endpoint: Annotated[str, Header(alias="X-Endpoint")] = "",
        engine: Annotated[Literal["api", "local", "manual"], Header(alias="X-Engine")] = "api",
        extension: Annotated[str, Header(alias="X-Extension")] = "",
        planner: Annotated[str, Header(alias="X-Plan-Model")] = "",
        reviewer: Annotated[str, Header(alias="X-Review-Model")] = "",
        permission: Annotated[str, Header(alias="X-Execution-Approval")] = "",
    ):
        require_engine(engine)
        saved = store.run(uid)
        if saved["task"].get("execution"):
            execution_scope.scope_for_run(store, saved, permission)
        if saved["status"] not in ("cancelled", "failed", "interrupted"):
            raise Conflict("只能继续已停止、中断或失败的任务。")
        if engine != saved.get("engine", "api"):
            raise Conflict("请使用原记录的执行方式继续。")
        ext = registry.resolve(extension)
        client = (
            None
            if engine != "api"
            else connection(model, endpoint, planner, reviewer, saved["task"]["mode"])
        )
        return {"id": worker.launch(saved, client, ext)}

    @app.post("/api/runs/{uid}/revise", status_code=202)
    async def revise(
        uid: str,
        value: Revision,
        engine: Annotated[Literal["manual", "api"], Header(alias="X-Engine")],
        model: Annotated[str, Header(alias="X-Model")] = "",
        endpoint: Annotated[str, Header(alias="X-Endpoint")] = "",
        extension: Annotated[str, Header(alias="X-Extension")] = "",
        planner: Annotated[str, Header(alias="X-Plan-Model")] = "",
        reviewer: Annotated[str, Header(alias="X-Review-Model")] = "",
        permission: Annotated[str, Header(alias="X-Execution-Approval")] = "",
    ):
        require_engine(engine)
        saved = store.run(uid)
        if saved["task"].get("execution"):
            execution_scope.scope_for_run(store, saved, permission)
        task = saved["task"]
        count = len(saved["versions"])
        if saved.get("stop_reason") == "external":
            raise Conflict("存在结果未明的外部操作，请先核对服务记录，再新建任务。")
        if saved["status"] != "needs_review" or task["mode"] != "review":
            raise Conflict("仅可修订已结束且仍需检查的迭代任务。")
        if engine != saved.get("engine", "api"):
            raise Conflict("请使用原记录的执行方式修订。")
        if count >= task["rounds"]:
            raise Conflict("已用完原任务的轮次。可将输入复制到工作台另行运行。")
        if (
            count != value.version_count
            or value.round > count
            or (value.expected_updated is not None and value.expected_updated != saved["updated"])
            or saved["versions"][value.round - 1].get("ok")
        ):
            raise Conflict("版本或裁定已变化，请刷新后确认要修订的内容。")
        validate_revision(task, saved["versions"][value.round - 1], value)
        ext = registry.resolve(extension)
        client = (
            connection(model, endpoint, planner, reviewer, task["mode"]) if engine == "api" else None
        )
        stamp = now()
        saved.setdefault("revisions", []).append(
            {
                "round": count + 1,
                "source": value.round,
                "feedback": value.feedback,
                "time": stamp,
                "preserve": value.preserve,
                "max_chars": value.max_chars,
            }
        )
        saved["events"].append(
            {"time": stamp, "kind": "revision", "title": f"根据修改要求，从第 {value.round} 轮修订一次"}
        )
        started = worker.launch(saved, client, ext)
        shares.revoke(uid)
        return {"id": started}

    @handoff.post("/api/runs/{uid}/reply", status_code=202)
    async def reply(uid: str, value: HandoffReply):
        saved = store.run(uid)
        step = saved.get("handoff") or {}
        if (
            saved.get("engine") != "manual"
            or saved["status"] != "waiting"
            or step.get("id") != value.step_id
        ):
            raise Conflict("此答复与当前步骤不匹配，可能已提交。请刷新运行记录。")
        ext = registry.resolve((saved.get("extension") or {}).get("id", ""))
        # A malformed answer must leave the original step available for correction.
        if step["phase"] == "plan":
            plan_text(value.answer)
        if step["phase"] == "review":
            review(value.answer, max(1, len(saved["task"]["criteria"])))
        started = worker.launch(saved, None, ext, reply=value.answer)
        shares.pending.pop(uid, None)
        return {"id": started}

    @app.post("/api/runs/{uid}/decision")
    async def manual_decision(uid: str, choice: Decision):
        saved = store.run(uid)
        require_engine(saved.get("engine", "api"))
        if saved["status"] not in {"needs_review", "completed"}:
            raise Conflict("请等待本次运行结束后再裁定。")
        stamp = now()
        decide(saved["versions"], choice, stamp)
        best = max(saved["versions"], key=rank)
        saved.update(best=best["round"], status="completed" if best["ok"] else "needs_review")
        if saved.get("stop_reason") == "confirmation":
            saved["stop_reason"] = "decision"
        saved["events"].append(
            {"time": stamp, "kind": "decision", "title": f"第 {choice.round} 轮 · 已人工裁定待确认条款"}
        )
        store.update(saved)
        return public_run(uid)

    @handoff.post("/api/runs/{uid}/share")
    async def issue_code(uid: str):
        return shares.issue(store.run(uid))

    @handoff.delete("/api/runs/{uid}/share")
    async def revoke_code(uid: str):
        shares.revoke(uid)
        return {"revoked": True}

    @handoff.post("/api/bridge/claim")
    async def claim_code(value: Claim):
        return shares.claim(value.code, store.run)

    @handoff.post("/api/bridge/start", status_code=202)
    async def start_handoff(task: Task):
        if task.data_rules:
            await asyncio.to_thread(prepare_rules, task)
        uid = worker.launch(new_run(task, None, manual=True), None)
        return shares.grant(uid)

    @handoff.get("/api/bridge/{uid}")
    async def observe(uid: str, x_handoff: Annotated[str, Header()] = ""):
        shares.require(uid, x_handoff)
        return observation(store.run(uid))

    @handoff.post("/api/bridge/{uid}/reply", status_code=202)
    async def hand_in(uid: str, value: HandoffReply, x_handoff: Annotated[str, Header()] = ""):
        shares.require(uid, x_handoff)
        return await reply(uid, value)

    @app.post("/api/runs/{uid}/stop")
    async def stop(uid: str):
        await worker.stop(uid)
        return public_run(uid)

    @app.delete("/api/runs/{uid}")
    async def drop_run(uid: str):
        store.drop_run(uid)
        shares.revoke(uid)
        return {"deleted": True}

    app.include_router(handoff)
    return app
