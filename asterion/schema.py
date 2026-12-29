"""A deliberately small JSON Schema vocabulary for portable, offline checks."""

from __future__ import annotations

import json
import math
from decimal import Decimal

from jsonschema import Draft202012Validator, validators
from jsonschema.exceptions import SchemaError

KEYWORDS = {
    "type",
    "properties",
    "required",
    "additionalProperties",
    "items",
    "minItems",
    "maxItems",
    "enum",
    "const",
    "minimum",
    "maximum",
    "exclusiveMinimum",
    "exclusiveMaximum",
    "minLength",
    "maxLength",
}
TYPES = {"object", "array", "string", "integer", "number", "boolean", "null"}


def _scalar(x):
    if type(x) is str:
        return len(x) <= 500
    return x is None or type(x) in (bool, int) or (type(x) is float and math.isfinite(x))


def _validate(node, depth=0):
    if not isinstance(node, dict) or depth > 10:
        raise ValueError("结构规则必须是对象，嵌套最多 10 层。")
    if set(node) - KEYWORDS:
        raise ValueError("结构规则含不支持的关键词。请查阅使用指南中的 JSON 结构约束。")
    kind = node.get("type")
    if kind is not None and (not isinstance(kind, str) or kind not in TYPES):
        raise ValueError("结构中的 type 应为单个合法 JSON 类型。")
    if "properties" in node:
        props = node["properties"]
        if kind != "object" or not isinstance(props, dict) or len(props) > 80:
            raise ValueError("声明 properties 时请设置 type 为 object，属性最多 80 项。")
        for sub in props.values():
            _validate(sub, depth + 1)
    if "items" in node:
        if kind != "array":
            raise ValueError("声明 items 时请设置 type 为 array。")
        _validate(node["items"], depth + 1)
    if "additionalProperties" in node and (
        kind != "object" or type(node["additionalProperties"]) is not bool
    ):
        raise ValueError("additionalProperties 只能是对象的布尔约束。")
    if "required" in node and kind != "object":
        raise ValueError("声明 required 时请设置 type 为 object。")
    if "const" in node and not _scalar(node["const"]):
        raise ValueError("const 请使用单个标量。")
    if "enum" in node:
        raw = node["enum"]
        if not isinstance(raw, list) or not 1 <= len(raw) <= 64 or not all(map(_scalar, raw)):
            raise ValueError("enum 需要 1–64 个标量。")


def validate_schema(schema: dict):
    if not schema:
        return
    try:
        data = json.dumps(schema, ensure_ascii=False, allow_nan=False)
        data.encode()
    except (ValueError, TypeError, RecursionError):
        raise ValueError("结构规则不是有效 JSON。") from None
    if len(data) > 16000:
        raise ValueError("结构规则不能超过 16,000 字。")
    _validate(schema)
    try:
        Draft202012Validator.check_schema(schema)
    except (SchemaError, TypeError, ValueError):
        raise ValueError("结构规则不符合 JSON Schema，请检查类型、范围或字段列表。") from None


# A JSON integer is a number with no fractional part. Converting candidate
# values to binary floats here would let out-of-range answers pass validation.
def _integer(checker, value):
    if isinstance(value, Decimal):
        return value.is_finite() and value == value.to_integral_value()
    return Draft202012Validator.TYPE_CHECKER.is_type(value, "integer")


_ExactValidator = validators.extend(
    Draft202012Validator,
    type_checker=Draft202012Validator.TYPE_CHECKER.redefine("integer", _integer),
)


def schema_result(schema, value, valid):
    result = {"name": "JSON 结构", "ok": False}
    if not valid:
        result["detail"] = "请先修正 JSON 格式。"
        return result
    exact = json.loads(json.dumps(schema, allow_nan=False), parse_float=Decimal)
    error = next(_ExactValidator(exact).iter_errors(value), None)
    if error is None:
        result["ok"] = True
    else:
        path = "".join(
            "[" + str(p) + "]" if isinstance(p, int) else "." + p for p in error.absolute_path
        )
        detail = (
            str(error.validator_value)[:160] if error.validator not in {"properties", "items"} else ""
        )
        result["detail"] = f"位置 {('$' + path)[:220]} 未满足 {error.validator} {detail}".strip()
    return result
