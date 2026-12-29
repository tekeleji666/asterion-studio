"""Deterministic field constraints on a single explicit revision."""

from __future__ import annotations

from .data_rules import MISSING, at_path, exact_json
from .tasks import Issue, Revision, parse_json


def _original(source: dict):
    text = source["output"]
    try:
        parse_json(text)
        return exact_json(text)
    except Issue:
        raise Issue("所选版本不是可核对的 JSON，请取消字段约束后修订。") from None


def validate_revision(task: dict, source: dict, value: Revision) -> None:
    """Validate against the selected saved answer before starting any work."""
    if not (value.preserve or value.max_chars):
        return
    if task.get("format") != "json":
        raise Issue("本轮字段约束仅支持 JSON 输出。")
    obj = _original(source)
    for path in (*value.preserve, *value.max_chars):
        field = at_path(obj, path)
        if field is MISSING:
            raise Issue("所选版本中找不到指定字段，请检查本轮修订的路径。")
        if path in value.max_chars and not isinstance(field, str):
            raise Issue("字符数上限只能用于所选版本中的字符串字段。")


def _same(left, right):
    """Compare parsed JSON without equating booleans and numbers or losing precision."""
    pairs = [(left, right)]
    while pairs:
        a, b = pairs.pop()
        if type(a) is not type(b):
            return False
        if isinstance(a, dict):
            if a.keys() != b.keys():
                return False
            pairs.extend((a[k], b[k]) for k in a)
        elif isinstance(a, list):
            if len(a) != len(b):
                return False
            pairs.extend(zip(a, b, strict=True))
        elif a != b:
            return False
    return True


def revision_checks(revision: dict, source: dict, candidate) -> list[dict]:
    """Check an exact candidate tree. No field values enter the audit details."""
    rows = []
    preserve = revision.get("preserve", [])
    if preserve:
        original = _original(source)
        for path in preserve:
            expected = at_path(original, path)
            actual = at_path(candidate, path)
            ok = actual is not MISSING and expected is not MISSING and _same(expected, actual)
            rows.append(
                {
                    "source": "revision",
                    "name": f"保留原值 · {path or '$'}",
                    "ok": ok,
                    "detail": "与所选版本一致。" if ok else "字段缺失或与所选版本不一致。",
                }
            )
    for path, limit in revision.get("max_chars", {}).items():
        actual = at_path(candidate, path)
        text = isinstance(actual, str)
        rows.append(
            {
                "source": "revision",
                "name": f"字符数不超过 {limit} · {path or '$'}",
                "ok": text and len(actual) <= limit,
                "detail": f"本轮 {len(actual)} 个字符。" if text else "字段缺失或不是字符串。",
            }
        )
    return rows
