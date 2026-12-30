"""Persist progress at stage boundaries and run at most three jobs concurrently."""

import asyncio
from contextlib import suppress
from time import perf_counter

from .extensions import validate_goal
from .storage import Conflict, ident, now
from .tasks import Issue
from .workflow import PHASES, Workflow, checkpoint, plan_text, review


class _CheckpointError(Exception):
    """The in-memory workflow could not be committed."""

    def __init__(self, received):
        super().__init__()
        self.received = received


def _restore_response(saved, exc):
    """Keep only a validated API response if its receipt checkpoint failed."""
    if not isinstance(exc, _CheckpointError) or exc.received is None:
        return
    response = exc.received
    if "session" in response:
        saved["session"] = response["session"]
        return
    phase = checkpoint(saved)
    round_number = 0 if phase == "plan" else len(saved["versions"]) + int(phase == "write")
    if (phase, round_number) != (response["phase"], response["round"]):
        return
    if phase == "write":
        saved.update(pending_output=response["answer"], stage="verify")
    else:
        saved.update(pending_response=response, stage=phase)


def _merge_call(saved, run):
    """Carry the outcome into a failed checkpoint, never invent an unsent call."""
    if saved["requests"] != run["requests"] or not saved["events"]:
        return
    index = len(saved["events"]) - 1
    pending = saved["events"][index].get("request")
    if pending and pending["status"] == "pending" and index < len(run["events"]):
        latest = run["events"][index].get("request")
        if latest:
            pending.update(latest)


def new_run(task, client, extension=None, *, manual=False):
    validate_goal(task, extension)
    if task.execution and (client is None or manual):
        raise Issue("高级任务只允许由配置的模型 API 执行。")
    local = client is None and not manual
    if local and not (extension and extension.solve):
        raise Issue("没有可用的本机求解器。")
    return {
        "id": ident(),
        "started": now(),
        "task": task.model_dump(),
        "status": "running",
        "stage": "start",
        "engine": "manual" if manual else "local" if local else "api",
        "extension": extension.describe() if extension else None,
        "stage_data": {},
        "trace": [],
        "model": "逐步交接" if manual else extension.title if local else client.cfg.model,
        "models": {} if client is None else client.cfg.roles(task.mode == "direct"),
        "endpoint": "手动提交各步答复" if manual else "本机插件" if local else client.cfg.endpoint,
        "protocol": "manual" if manual else "local" if local else client.cfg.protocol,
        "plan": "",
        "versions": [],
        "best": None,
        "error": "",
        "events": [],
        "requests": 0,
        "tokens": 0,
        "missing_usage": 0,
    }


class Worker:
    def __init__(self, store):
        self.store = store
        self.jobs = {}

    def launch(self, run, client, extension=None, *, reply=None):
        key = run["id"]
        if key in self.jobs:
            raise Conflict("任务已经在运行。")
        if len(self.jobs) >= 3:
            raise Conflict("已有 3 个任务在运行，请稍后再试。")
        if (extension.describe() if extension else None) != run.get("extension"):
            raise Conflict("插件已改变，需恢复原插件版本。")
        if (client is None) != (run.get("engine") in {"local", "manual"}):
            raise Conflict("运行方式与原记录不符。")
        if client and (run["endpoint"], run["models"], run["protocol"]) != (
            client.cfg.endpoint,
            client.cfg.roles(run["task"]["mode"] == "direct"),
            client.cfg.protocol,
        ):
            raise Conflict("接口或模型已变化。切回原配置后继续，或把输入复制为新任务。")
        if reply is not None:
            handoff = run.get("handoff") or {}
            if (
                run.get("engine") != "manual"
                or run["status"] != "waiting"
                or not handoff.get("id")
                or "pending_reply" in run
                or "pending_output" in run
            ):
                raise Conflict("此答复与当前步骤不匹配，可能已提交。请刷新运行记录。")
            # The acknowledgement can outlive the new asyncio task. Commit the
            # exact reply and its prompt together before scheduling any work.
            run["pending_reply"] = {"step_id": handoff["id"], "answer": reply}
        run.pop("stop_reason", None)
        run.update(status="running", error="", stage=checkpoint(run))
        self.store.update(run)
        job = asyncio.create_task(self.execute(run, client, extension))
        self.jobs[key] = job
        job.add_done_callback(lambda task: self.jobs.pop(key, None))
        return key

    def _cancel_from_saved(self, key):
        # The coroutine may not have started, or a callback may still be
        # returning. Persist only the last committed state, with one retry.
        for attempt in range(2):
            try:
                saved = self.store.run(key)
                if saved["status"] != "running":
                    return
                saved.update(
                    status="cancelled",
                    error="已取消后续步骤。已发出的请求仍可能计费。"
                    if saved.get("engine", "api") == "api"
                    else "已取消后续步骤。",
                )
                if (
                    saved["events"]
                    and (call := saved["events"][-1].get("request"))
                    and call["status"] == "pending"
                ):
                    call["status"] = "cancelled"
                saved["events"].append({"time": now(), "kind": "cancel", "title": "用户停止运行"})
                self.store.update(saved)
                return
            except Exception:
                if attempt:
                    raise

    async def stop(self, key):
        job = self.jobs.get(key)
        if job is None:
            raise Conflict("任务当前没有运行。")
        job.cancel()
        with suppress(asyncio.CancelledError):
            await job
        if self.jobs.get(key, job) is job:
            self._cancel_from_saved(key)

    async def shutdown(self):
        for key in list(self.jobs):
            with suppress(Conflict):
                await self.stop(key)

    async def execute(self, run, client, extension):
        workflow = None

        def event(kind, title, *, received=None, request=None):
            entry = {"time": now(), "kind": kind, "title": title}
            if request is not None:
                entry["request"] = request
            run["events"].append(entry)
            try:
                if workflow:
                    workflow.roles.call("memory", "checkpoint", self.store.update, run)
                else:
                    self.store.update(run)
            except Exception as exc:
                raise _CheckpointError(received) from exc

        async def ask(
            system, content, *, detail="", phase="write", n=0, tools=(), turns=(), final=False
        ):
            step = PHASES[phase] + " · " + run["models"][phase]
            if detail:
                step += " · " + detail
            if n:
                step = f"第 {n} 轮 · " + step
            run["requests"] += 1
            call = {"phase": phase, "round": n, "status": "pending"}
            if detail:
                call["detail"] = detail
            event("request", step, request=call)
            started = perf_counter()
            try:
                if tools:
                    answer = await client.ask(
                        system, content, phase=phase, tools=tools, turns=turns, final=final
                    )
                else:
                    answer = await client.ask(system, content, phase=phase)
            except Exception:
                call["status"] = "failed"
                raise
            finally:
                call["elapsed_ms"] = round((perf_counter() - started) * 1000)
            call.update(status="received", tokens=answer.tokens)
            if answer.tokens is None:
                run["missing_usage"] += 1
            else:
                run["tokens"] += answer.tokens
            return answer

        try:
            workflow = (
                await asyncio.to_thread(Workflow._from_run, run, extension)
                if run["task"].get("data_rules")
                else Workflow._from_run(run, extension)
            )
            agent = None
            if run["task"].get("execution"):
                from .runtime import AgentRuntime

                agent = AgentRuntime(self.store, run, workflow, client, ask, event)
                await agent.prepare()
            if extension:
                run["stage"] = "prepare"
                while name := await asyncio.to_thread(workflow.prepare_step):
                    event("stage", "已完成准备 · " + name)
            while turn := workflow.next_turn():
                phase = turn.phase
                received = None
                run["stage"] = phase
                if phase == "write" and "pending_output" in run:
                    step = f"第 {turn.round} 轮 · 恢复验收"
                    answer_text = run["pending_output"]
                elif client is not None and (pending := run.get("pending_response")):
                    if (pending["phase"], pending["round"]) != (phase, turn.round):
                        raise Issue("已接收的模型答复与当前步骤不匹配，请检查运行记录。")
                    answer_text = pending["answer"]
                    step = PHASES[phase] + " · 恢复已接收答复"
                    if turn.round:
                        step = f"第 {turn.round} 轮 · " + step
                elif run.get("engine") == "manual":
                    step = PHASES[phase]
                    if turn.round:
                        step = f"第 {turn.round} 轮 · {step}"
                    pending = run.get("pending_reply")
                    if pending is None:
                        if not run.get("handoff"):
                            run["handoff"] = workflow.handoff(turn, ident())
                        run["status"] = "waiting"
                        event("waiting", step + " · 等待答复")
                        return
                    if pending["step_id"] != (run.get("handoff") or {}).get("id"):
                        raise Issue("已提交答复与当前步骤不匹配，请检查运行记录。")
                    answer_text = pending["answer"]
                    step += " · 已提交答复"
                elif client is None:
                    step = f"第 {turn.round} 轮 · 本机求解"
                    event("stage", step)
                    answer_text = await asyncio.to_thread(workflow.solve_turn, turn)
                else:
                    step = PHASES[phase] + " · " + run["models"][phase]
                    if turn.round:
                        step = f"第 {turn.round} 轮 · " + step
                    if agent and phase == "write":
                        answer_text = await agent.generate(turn)
                    else:
                        content = turn.content
                        if agent:
                            content += agent.reference
                        answer = await ask(turn.system, content, phase=phase, n=turn.round)
                        answer_text = answer.text
                        received = {"phase": phase, "round": turn.round, "answer": answer_text}
                if phase == "write":
                    if (
                        not isinstance(answer_text, str)
                        or not answer_text.strip()
                        or len(answer_text) > 120000
                        or "\0" in answer_text
                    ):
                        raise Issue("生成步骤没有返回有效的文本。")
                    answer_text.encode()
                    # If verification fails, reuse the generated output on resume.
                    run["pending_output"] = answer_text
                    run.pop("pending_reply", None)
                    run["stage"] = "verify"
                    event("stage", f"第 {turn.round} 轮 · 独立验收", received=received)
                elif received is not None:
                    # A paid response is reusable only if the same validation
                    # used by Workflow.submit accepts it before the checkpoint.
                    if (
                        not isinstance(answer_text, str)
                        or not answer_text.strip()
                        or len(answer_text) > 120000
                        or "\0" in answer_text
                    ):
                        raise Issue("请提交 1–120,000 字符的有效文本。")
                    answer_text.encode()
                    if phase == "plan":
                        plan_text(answer_text.strip())
                    else:
                        review(answer_text.strip(), max(1, len(run["task"]["criteria"])))
                    run["pending_response"] = received
                    event("stage", step + " · 已接收答复", received=received)
                if (extension or run["task"].get("data_rules")) and phase == "write":
                    await asyncio.to_thread(workflow.submit, turn, answer_text)
                else:
                    workflow.submit(turn, answer_text)
                if phase == "write":
                    run.pop("session", None)
                    run.pop("pending_artifacts", None)
                run.pop("pending_output", None)
                run.pop("pending_reply", None)
                run.pop("pending_response", None)
                run.pop("handoff", None)
                event("done", step + " · 完成")
            run["stage"] = "done"
            run["stop_reason"] = workflow.stop_reason
            passed = workflow.best["ok"] and run["stop_reason"] != "external"
            if passed and agent:
                await agent.learn(workflow.best)
            run["status"] = "completed" if passed else "needs_review"
            event("finish", "已完成" if passed else "存在未满足的条件，等待人工检查")
        except asyncio.CancelledError:
            self._cancel_from_saved(run["id"])
            raise
        except Exception as exc:  # noqa: BLE001 - never publish a private traceback
            msg = str(exc) if isinstance(exc, Issue) else "运行出错，已保留完成的步骤。"
            # A failed write may have left unserializable data or a partially
            # applied response in memory. Start with the last committed state.
            saved = self.store.run(run["id"])
            if not isinstance(exc, _CheckpointError):
                saved["stage"] = run["stage"]
            _restore_response(saved, exc)
            _merge_call(saved, run)
            saved.update(
                status="failed",
                error=msg,
                trace=run["trace"],
                tokens=run["tokens"],
                missing_usage=run["missing_usage"],
            )
            saved["events"].append({"time": now(), "kind": "error", "title": msg})
            try:
                self.store.update(saved)
            except Exception:  # noqa: BLE001 - retry only from the committed checkpoint
                # Avoid repeatedly writing data from the failed attempt.
                saved = self.store.run(run["id"])
                _restore_response(saved, exc)
                _merge_call(saved, run)
                msg = "运行出错，已保留完成的步骤。"
                saved.update(
                    status="failed",
                    error=msg,
                    tokens=run["tokens"],
                    missing_usage=run["missing_usage"],
                )
                saved["events"].append({"time": now(), "kind": "error", "title": msg})
                self.store.update(saved)
