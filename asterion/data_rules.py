"""Recompute scalar claims from explicitly attached inputs. No expressions or I/O."""

from __future__ import annotations

import csv
import io
import json
import re
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Context, Decimal, DecimalException, localcontext
from functools import cached_property

from jsonpointer import JsonPointer, JsonPointerException

from .tasks import DataRule, Issue, Material, Strict, Task, no_constant, parse_json, unique_object

LABELS = {
    "sum": "合计",
    "mean": "平均值",
    "min": "最小值",
    "max": "最大值",
    "count": "行数",
    "lookup": "单行取值",
    "copy": "按路径取值",
}
NUMBER = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?")
MISSING = object()
MAX_ROWS = 20_000
MAX_COLUMNS = 128


class RulePreview(Strict):
    material: Material
    rule: DataRule


def exact_json(text):
    """Unrounded numbers. Call after the standard JSON and UTF-8 validation."""
    try:
        return json.loads(
            text,
            parse_float=Decimal,
            parse_int=Decimal,
            object_pairs_hook=unique_object,
            parse_constant=no_constant,
        )
    except (ValueError, DecimalException, RecursionError):
        raise Issue("JSON 数值或结构无法复算。") from None


def at_path(obj, path):
    ptr = JsonPointer(path)
    for part in ptr.parts:
        if type(obj) not in (list, dict) or (type(obj) is list and part == "-"):
            return MISSING
        try:
            obj = ptr.walk(obj, part)
        except (JsonPointerException, IndexError, ValueError, OverflowError):
            return MISSING
    return obj


def number(value):
    if isinstance(value, str):
        raw = value.strip()
        if len(raw) > 128 or not NUMBER.fullmatch(raw):
            raise Issue("需要十进制数。")
        try:
            value = Decimal(raw)
        except DecimalException:
            raise Issue("不是可用的十进制数。") from None
    if type(value) is not Decimal or not value.is_finite():
        raise Issue("需要十进制数。")
    _, digits, exponent = value.as_tuple()
    if len(digits) > 64 or not -64 <= exponent <= 64:
        raise Issue("数值精度或范围超出复算限制。")
    return value


def scalar(value):
    if type(value) is Decimal:
        return number(value)
    if type(value) is bool or (type(value) is str and 0 < len(value.strip()) and len(value) <= 500):
        return value
    raise Issue("取值需要非空短文本、数字或布尔值。")


def display(value):
    if value is MISSING:
        return "缺少字段"
    if type(value) is list:
        return "数组"
    if type(value) is dict:
        return "对象"
    text = str(value) if type(value) is Decimal else json.dumps(value, ensure_ascii=False)
    return text if len(text) <= 160 else text[:149] + "…（已截断）"


def validate_headers(headers):
    if not 1 <= len(headers) <= MAX_COLUMNS or len(set(headers)) != len(headers):
        raise Issue("表头需要 1–128 个互不重复的列名。")
    if any(not name.strip() or len(name) > 350 or any(c in name for c in "\r\n\0") for name in headers):
        raise Issue("表头不能空白、换行或超过 350 字。")


@dataclass
class Source:
    file: Material

    @property
    def is_json(self):
        return self.file.name.lower().endswith(".json")

    @cached_property
    def document(self):
        raw = self.file.text.removeprefix("\ufeff")
        parse_json(raw)
        return exact_json(raw)

    @cached_property
    def table(self):
        if self.is_json:
            rows = self.document
            if not isinstance(rows, list) or any(type(row) is not dict for row in rows):
                raise Issue("表格运算需要 JSON 对象数组。单个对象可用「按路径取值」。")
            if len(rows) > MAX_ROWS:
                raise Issue("单份表格最多 20,000 条记录。")
            headers = list(dict.fromkeys(k for row in rows for k in row))
            if headers:
                validate_headers(headers)
            return headers, rows
        if not self.file.name.lower().endswith((".csv", ".tsv")):
            raise Issue("表格材料仅支持 CSV、TSV 或 JSON。")
        sep = "\t" if self.file.name.lower().endswith(".tsv") else ","
        stream = io.StringIO(self.file.text.removeprefix("\ufeff"), newline="")
        reader = csv.reader(stream, delimiter=sep, strict=True)
        try:
            headers = next(reader, [])
            validate_headers(headers)
            rows = []
            for row in reader:
                if not row:
                    continue
                if len(row) != len(headers):
                    raise Issue(f"表格第 {reader.line_num} 行列数与表头不一致。")
                if len(rows) >= MAX_ROWS:
                    raise Issue("单份表格最多 20,000 条记录。")
                rows.append(dict(zip(headers, row, strict=True)))
        except csv.Error:
            raise Issue(f"无法读取表格第 {reader.line_num} 行，请检查引号与分隔符。") from None
        return headers, rows

    def describe(self):
        if self.is_json:
            doc = self.document
            if not isinstance(doc, list) or any(type(r) is not dict for r in doc):
                return {"table": False, "columns": [], "records": None}
        headers, rows = self.table
        return {"table": True, "columns": headers, "records": len(rows)}

    def selected(self, rule):
        headers, rows = self.table
        for field in [*rule.where, *([rule.column] if rule.column else [])]:
            if field not in headers:
                raise Issue(f"找不到列「{field}」。")
        picked = []
        for n, row in enumerate(rows, 1):
            if rule.where:
                key, text = next(iter(rule.where.items()))
                if type(row.get(key)) is not str:
                    raise Issue(f"第 {n} 条记录的筛选列「{key}」缺失或不是文本。")
                if row[key] != text:
                    continue
            if rule.column and rule.column not in row:
                raise Issue(f"第 {n} 条记录缺少「{rule.column}」。")
            picked.append((n, row.get(rule.column)))
        return picked, len(rows)


@dataclass(frozen=True)
class Computation:
    rule: DataRule
    expected: object
    matched: int | None
    total: int | None

    def explain(self):
        r = self.rule
        steps = [r.source]
        if self.total is not None:
            if r.where:
                column, label = next(iter(r.where.items()))
                steps.append(f"{column} = {display(label)}")
            steps.append(f"选中 {self.matched}/{self.total} 行")
        steps.append(f"{r.column} {LABELS[r.operation]}".strip())
        if r.decimals is not None:
            steps.append(f"四舍五入至 {r.decimals} 位小数")
        return " · ".join(steps)

    def preview(self):
        return {
            "basis": self.explain(),
            "expected": display(self.expected),
            "matched": self.matched,
            "total": self.total,
            "target": self.rule.target,
        }

    def check(self, obj):
        v = at_path(obj, self.rule.target)
        ok = type(v) is type(self.expected) and v == self.expected
        detail = (
            f"{self.explain()}。{self.rule.target} 应为 {display(self.expected)}，实际为 {display(v)}。"
        )
        return {
            "source": "material",
            "replaceable": not ok and v is not MISSING and type(v) not in (list, dict),
            "name": self.rule.criterion,
            "ok": ok,
            "detail": detail,
            **self.preview(),
            "actual": display(v),
        }


def compute(rule: DataRule, source: Source) -> Computation:
    if rule.source != source.file.name:
        raise Issue("复算规则与材料文件名不匹配。")
    op = rule.operation
    if op == "copy":
        value = at_path(source.document, rule.column)
        if value is MISSING:
            raise Issue("在 JSON 材料中找不到指定路径。")
        return Computation(rule, scalar(value), None, None)
    picked, total = source.selected(rule)
    if op == "count":
        return Computation(rule, Decimal(len(picked)), len(picked), total)
    if op == "lookup":
        if len(picked) != 1:
            raise Issue(f"单行取值需恰好匹配 1 行，当前匹配 {len(picked)} 行。")
        return Computation(rule, scalar(picked[0][1]), 1, total)
    if not picked:
        raise Issue("没有符合条件的记录，无法计算。")
    values = []
    for n, raw in picked:
        try:
            values.append(number(raw))
        except Issue as exc:
            raise Issue(f"第 {n} 条记录的「{rule.column}」有误。{exc}") from None
    # With bounded source precision, exponents and row count, totals are exact.
    with localcontext(Context(prec=256, rounding=ROUND_HALF_UP)):
        if op in {"sum", "mean"}:
            result = sum(values, Decimal(0))
            if op == "mean":
                result /= len(values)
        else:
            result = (min if op == "min" else max)(values)
        if rule.decimals is not None:
            result = result.quantize(Decimal(1).scaleb(-rule.decimals))
    return Computation(rule, result, len(picked), total)


def prepare_rules(task: Task) -> tuple[Computation, ...]:
    if not task.data_rules:
        return ()
    data = {m.name: Source(m) for m in task.files}
    rows = []
    for i, rule in enumerate(task.data_rules, 1):
        try:
            if rule.source not in data:
                raise Issue("请添加同名材料或重新选择数据来源。")
            rows.append(compute(rule, data[rule.source]))
        except Issue as e:
            raise Issue(f"复算规则 {i}「{rule.source}」无法使用。{e}") from None
    return tuple(rows)


# For valid JSON only. Replace scalar tokens with their ordinal in a second
# document. Decoding that index preserves JSON Pointer semantics for escaped
# keys and arrays, and allows a scalar edit without re-serializing the answer.
_ATOM = re.compile(r'"(?:[^"\\]|\\.)*"|[^"{}\[\]:,\s]+')
_COLON = re.compile(r"\s*:")


def replace_scalars(text: str, measurements: tuple[Computation, ...]):
    if not measurements or not isinstance(text, str) or len(text) > 120000:
        raise Issue("没有可用的复算规则，或成品超过长度限制。")
    parse_json(text)
    obj = exact_json(text)
    expected = {}
    for measurement in measurements:
        key = measurement.rule.target
        value = measurement.expected
        if key in expected and (type(value) is not type(expected[key]) or value != expected[key]):
            raise Issue(f"{key} 有相互矛盾的复算值，请先核对规则。")
        expected[key] = value
    spans = []

    def mark(match):
        if _COLON.match(text, match.end()):
            return match.group()
        spans.append(match.span())
        return str(len(spans) - 1)

    try:
        positions = json.loads(_ATOM.sub(mark, text), object_pairs_hook=unique_object)
    except (ValueError, RecursionError):
        raise Issue("无法定位字段，已保留原文。") from None

    edits = []
    for key, value in expected.items():
        actual = at_path(obj, key)
        if type(actual) is type(value) and actual == value:
            continue
        pos = at_path(positions, key)
        if type(pos) is not int:
            raise Issue(f"{key} 未找到或不是单值字段，请先补齐成品结构。")
        start, end = spans[pos]
        raw = (
            str(value)
            if type(value) is Decimal
            else json.dumps(value, ensure_ascii=False, allow_nan=False)
        )
        edits.append((start, end, key, raw))
    if not edits:
        raise Issue("本轮没有可修正的复算字段。")
    if len({item[0] for item in edits}) != len(edits):
        raise Issue("多个操作指向同一字段，请先核对路径。")
    for start, end, _, raw in sorted(edits, reverse=True):
        text = text[:start] + raw + text[end:]
    if len(text) > 120000:
        raise Issue("修正结果超过 120,000 字符，已保留原文。")
    parse_json(text)
    return text, [item[2] for item in edits]
