"""Short-lived, single-run grants for an explicitly launched local stdio bridge."""

from __future__ import annotations

import secrets
from dataclasses import dataclass, field
from time import monotonic

from pydantic import Field

from .storage import Conflict
from .tasks import DEFAULT_PATIENCE, Strict

CODE_TTL = 600
LEASE_TTL = 3600


class Claim(Strict):
    code: str = Field(pattern=r"^[a-zA-Z0-9_-]{24}$")


@dataclass
class Shares:
    # Never persist codes or leases in run records or database summaries.
    pending: dict[str, tuple[str, str, float]] = field(default_factory=dict, repr=False)
    leases: dict[str, tuple[str, float]] = field(default_factory=dict, repr=False)

    def _expire(self):
        now = monotonic()
        self.pending = {k: v for k, v in self.pending.items() if v[-1] > now}
        self.leases = {k: v for k, v in self.leases.items() if v[-1] > now}

    def state(self, uid):
        self._expire()
        if uid in self.leases:
            return "linked"
        return "issued" if uid in self.pending else "off"

    def revoke(self, uid):
        self.pending.pop(uid, None)
        self.leases.pop(uid, None)

    def issue(self, run):
        if run.get("engine") != "manual" or run["status"] != "waiting":
            raise Conflict("请在逐步交接等待答复时生成交接码。")
        self._expire()
        uid = run["id"]
        self.revoke(uid)
        code = secrets.token_urlsafe(18)
        self.pending[uid] = (code, run["handoff"]["id"], monotonic() + CODE_TTL)
        return {"code": code, "seconds": CODE_TTL}

    def grant(self, uid):
        self._expire()
        self.revoke(uid)
        token = secrets.token_urlsafe(32)
        self.leases[uid] = (token, monotonic() + LEASE_TTL)
        return {"id": uid, "lease": token}

    def claim(self, code, load):
        self._expire()
        for uid, (expected, step, _) in tuple(self.pending.items()):
            if secrets.compare_digest(code, expected):
                self.pending.pop(uid)
                current = load(uid)
                if current["status"] == "waiting" and current["handoff"]["id"] == step:
                    return self.grant(uid)
                break
        raise Conflict("交接码已过期、已使用或步骤已改变，请从当前步骤重新生成。")

    def require(self, uid, token):
        self._expire()
        grant = self.leases.get(uid)
        if not grant or not token or not token.isascii() or not secrets.compare_digest(grant[0], token):
            raise Conflict("该运行未授权或授权已过期，请重新交接。")


def candidate_round(run: dict):
    """Show the draft requiring attention, keeping ranking independent."""
    if run["status"] == "needs_review" and run["versions"]:
        revisions = run.get("revisions") or []
        index = len(run["versions"])
        reason = run.get("stop_reason")
        if (
            (revisions and revisions[-1].get("round") == index)
            or reason == "blocked"
            or (reason == "confirmation" and None in run["versions"][-1].get("effective", ()))
        ):
            return index
    return run["best"]


def observation(run: dict) -> dict:
    """Expose only what the current step or its selected answer needs."""
    result = {key: run[key] for key in ("status", "stage", "best", "stop_reason") if key in run}
    result["error"] = "请回到工作台检查运行记录。" if run.get("error") else ""
    result["versions"] = [{} for _ in run["versions"]]
    terminal = run["status"] in {"completed", "needs_review"}
    task = run.get("task", {})
    if task.get("mode") == "review" and task.get("strategy") == "adaptive":
        last = next((v for v in reversed(run["versions"]) if v.get("iteration")), None)
        result["iteration"] = {
            "max_rounds": task["rounds"],
            "completed_rounds": last["round"] if last else 0,
            "patience": task.get("patience", DEFAULT_PATIENCE),
            "stale": last["iteration"]["stale"] if last else 0,
        }
    if run["status"] == "waiting" and run.get("handoff"):
        result["handoff"] = {
            k: run["handoff"][k] for k in ("id", "phase", "round", "system", "content")
        }
    selected = candidate_round(run)
    # A legacy bridge expects its artifact at versions[best-1]. Give it the
    # requested draft as well, without disclosing additional prior answers.
    result.update(best=selected, ranked_round=run["best"], candidate_round=selected)
    if selected:
        index = selected - 1
        source = run["versions"][index]
        summary = {k: source[k] for k in ("ok", "conflicts", "disputed", "effective") if k in source}
        if source.get("metric"):
            summary["metric"] = {k: source["metric"][k] for k in ("name", "direction", "value")}
        if terminal:
            summary.update({k: source[k] for k in ("evidence", "equivalent_to") if k in source})
        summary["output"] = source["output"] if run["status"] not in {"running", "waiting"} else ""
        summary["checks"] = [
            {
                k: check[k]
                for k in ("source", "name", "ok", "target", "basis", "expected", "actual")
                if k in check
            }
            if terminal and check.get("source") == "material"
            else {k: check[k] for k in ("source", "name", "detail", "ok")}
            if terminal and check.get("source") == "revision"
            else {"ok": check["ok"]}
            for check in source["checks"]
        ]
        result["versions"][index] = summary
    return result
