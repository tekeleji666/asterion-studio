"""Independent verification of outputs, one bounded repair and criterion-level reconciliation."""

from __future__ import annotations

from .comparison import group
from .data_rules import MISSING, exact_json, prepare_rules
from .extensions import Assessment, patch_output
from .revisions import revision_checks
from .schema import schema_result
from .tasks import Decision, Issue, Task, parse_json


def check(task: Task, output: str):
    """Deterministic checks are independent of model verdicts."""
    return _check(task, output, prepare_rules(task))


def _check(task, output, measurements, revision=None):
    output = output.strip()
    items = [{"name": "非空输出", "ok": bool(output)}]
    if task.format == "json":
        try:
            parsed = parse_json(output)
        except Issue:
            valid, parsed = False, None
        else:
            valid = True
        items.append({"name": "JSON 格式", "ok": valid})
        items.extend(
            {"name": f"顶层字段「{s}」", "ok": isinstance(parsed, dict) and s in parsed}
            for s in task.json_keys
        )
        if task.output_schema or measurements or revision:
            try:
                obj = exact_json(output) if valid else MISSING
            except Issue:
                obj = MISSING
        if task.output_schema:
            items.append(schema_result(task.output_schema, obj, obj is not MISSING))
        if measurements:
            for measurement in measurements:
                row = measurement.check(obj)
                if obj is MISSING:
                    row["actual"] = "无有效 JSON"
                    row["detail"] = "请先修正成品的 JSON 格式或数值。"
                items.append(row)
        if revision:
            items.extend(revision_checks(*revision, obj))
    if task.min_length or task.max_length < 120000:
        items.append(
            {
                "name": f"去除首尾空白后为 {task.min_length}–{task.max_length} 个字符",
                "ok": task.min_length <= len(output) <= task.max_length,
            }
        )
    items.extend({"name": f"包含「{s}」", "ok": s in output} for s in task.required)
    items.extend({"name": f"不含「{s}」", "ok": s not in output} for s in task.forbidden)
    return items


def _evaluate(task, output, roles, validators, extension, cache, measurements, revision):
    checks = roles.call("verifier", "verify", _check, task, output, measurements, revision)
    facts = {row["name"]: row["ok"] for row in checks if row.get("source") == "material"}
    for name, fn in validators.items():
        ok = roles.call("verifier", "verify", fn, task.model_copy(deep=True), output)
        if type(ok) is not bool:
            raise TypeError("自定义检查函数必须返回布尔值。")
        checks.append({"name": name, "ok": ok})
    assessment = Assessment()
    metric = None
    quality = None
    if extension:
        assessment = roles.call("verifier", "assess", extension.inspect, task, cache, output)
        checks.extend(
            {"name": key, "ok": flag, "source": "extension"} for key, flag in assessment.checks.items()
        )
        for key, flag in assessment.facts.items():
            # Two independent sources must both pass. Keep both outcomes visible.
            if key in facts:
                checks.append({"name": "插件复算 · " + key, "ok": flag, "source": "extension"})
                facts[key] = facts[key] and flag
            else:
                checks.append({"name": key, "ok": flag, "source": "fact"})
                facts[key] = flag
        if assessment.score is not None:
            metric = {
                "name": extension.metric,
                "value": assessment.score,
                "direction": extension.direction,
            }
            quality = assessment.score if extension.direction == "max" else -assessment.score
    unchecked = [name for name in task.local_criteria() if name not in facts]
    if task.execution:
        unchecked.append("仅检查已提供的文本，实际执行过程及工作文件需要在原运行中核对。")
        if task.execution.kind == "ml":
            unchecked.append("无法凭粘贴的输出复算验证集指标，请核对原运行的独立评分。")
    return {
        "output": output,
        "checks": checks,
        "facts": facts,
        "unchecked": unchecked,
        "metric": metric,
        "quality": quality,
        "evidence": assessment.evidence,
        "passed": all(c["ok"] for c in checks),
    }, assessment.patch


def improved(before, after):
    """Require identical checks and a strict reduction in the set of failed checks."""

    def known(report):
        return [(row.get("source", "builtin"), row["name"]) for row in report["checks"]]

    def failed(report):
        return {i for i, row in enumerate(report["checks"]) if not row["ok"]}

    return known(before) == known(after) and failed(after) < failed(before)


def evaluate(task, output, roles, validators, extension, cache, measurements, *, repair, revision=None):
    result, ops = _evaluate(task, output, roles, validators, extension, cache, measurements, revision)
    if result["passed"] or not (repair and ops and task.format == "json"):
        return result
    attempt = {"applied": False, "reason": "修复未减少失败项，已保留原文。"}
    try:
        revised = roles.call("executor", "repair", patch_output, output, ops)
        after, _ = _evaluate(task, revised, roles, validators, extension, cache, measurements, revision)
    except Issue:
        attempt["reason"] = "补丁无效或复验失败，已保留原文。"
    else:
        if improved(result, after):
            after["repair"] = {
                "applied": True,
                "before": output,
                "checks": result["checks"],
                "paths": [op["path"] for op in ops],
                "reason": "只修改候选字段并重新检查，保留已满足的规则。",
            }
            return after
    result["repair"] = attempt
    return result


def reconcile(task, version, verdicts):
    effective = []
    conflicts = []
    version.pop("manual_required", None)
    for i, flag in enumerate(verdicts):
        name = task.criteria[i] if task.criteria else ""
        if name in version["facts"]:
            measured = version["facts"][name]
            if flag is not None and flag != measured:
                conflicts.append(i + 1)
            effective.append(measured)
        elif task.confirm_unverified:
            effective.append(None)
            version.setdefault("manual_required", []).append(i + 1)
        else:
            effective.append(flag)
    version["conflicts"] = conflicts
    version["effective"] = effective
    version["ok"] = version["passed"] and all(x is True for x in effective)


def reconcile_repeated(task, versions, *, restored=False):
    """A different verdict on an unchanged artifact is a dispute, not a repair."""
    latest = versions[-1]
    if not restored or "effective" not in latest:
        reconcile(task, latest, latest["review"]["verdicts"])
    if not (latest.get("repeat_of") or latest.get("equivalent_to")):
        return
    matches = [
        v
        for v in versions
        if v.get("review") and (group(v) == group(latest) or v["output"] == latest["output"])
    ]
    for i in range(len(latest["effective"])):
        label = task.criteria[i] if task.criteria else ""
        subjective = [v for v in matches if label not in v["facts"]]
        judged = {
            v["review"]["verdicts"][i] for v in subjective if v["review"]["verdicts"][i] is not None
        }
        decided = [v for v in subjective if i + 1 in v.get("decision", {}).get("indices", [])]
        if len(judged) < 2 and not decided:
            continue
        # Never revoke a human decision, copy it onto changed text or let a
        # later review silently waive an earlier rejection.
        for v in subjective:
            if i + 1 in v.get("decision", {}).get("indices", []):
                continue
            if "effective" not in v:
                reconcile(task, v, v["review"]["verdicts"])
            if len(judged) < 2 and v is not latest:
                continue
            v["effective"][i] = None
            v["ok"] = False
            reason = "disputed" if len(judged) > 1 else "manual_required"
            v[reason] = sorted({*v.get(reason, []), i + 1})


def decide(versions: list[dict], decision: Decision, stamp: int) -> None:
    if decision.round > len(versions):
        raise Issue("轮次不存在。")
    item = versions[decision.round - 1]
    indices = [i for i, x in enumerate(item.get("effective", [])) if x is None]
    if not indices or len(indices) != len(decision.flags):
        raise Issue("仅可裁定当前仍待确认的条款，请刷新运行记录。")

    def constrained(v):
        return any(c.get("source") == "revision" for c in v.get("checks", []))

    # Identical text can have different obligations in a one-off revision.
    # Approval under one set of constraints must never approve another.
    for version in versions:
        if version["output"] != item["output"]:
            continue
        if version is not item and (constrained(item) or constrained(version)):
            continue
        changed = []
        for i, value in zip(indices, decision.flags, strict=True):
            if version["effective"][i] is None:
                version["effective"][i] = value
                changed.append(i + 1)
        if changed:
            previous = version.get("decision")
            entries = version.setdefault("decisions", [previous] if previous else [])
            record = {"time": stamp, "indices": changed, "reason": decision.reason}
            entries.append(record)
            indices_seen = sorted({index for entry in entries for index in entry["indices"]})
            version["decision"] = {**record, "indices": indices_seen}
            version["ok"] = version["passed"] and all(x is True for x in version["effective"])
