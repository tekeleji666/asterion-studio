"""Trusted host extensions. Only the server operator can load Python modules."""

from __future__ import annotations

import importlib
import json
import math
import re
from collections.abc import Callable
from copy import deepcopy
from dataclasses import dataclass, field
from decimal import Decimal, DecimalException
from typing import Literal

import jsonpatch
import pluggy
from jsonpointer import JsonPointerException

from .tasks import Issue, Task, parse_json

hookimpl = pluggy.HookimplMarker("asterion_studio")
hookspec = pluggy.HookspecMarker("asterion_studio")


@dataclass(frozen=True)
class Stage:
    """A named, deterministic preparation step. Receives copies of the task and prior outputs."""

    name: str
    run: Callable[[Task, dict], object]


@dataclass(frozen=True)
class Assessment:
    """Only named, reproducible facts may adjudicate a matching criterion."""

    checks: dict[str, bool] = field(default_factory=dict)
    facts: dict[str, bool] = field(default_factory=dict)
    score: float | None = None
    evidence: str = ""
    patch: list[dict] = field(default_factory=list)


@dataclass(frozen=True)
class Extension:
    key: str
    version: str
    title: str
    assess: Callable[[Task, dict, str], Assessment]
    stages: tuple[Stage, ...] = ()
    metric: str = ""
    direction: Literal["max", "min"] = "max"
    solve: Callable[[Task, dict, list[dict]], str] | None = None

    def __post_init__(self):
        if not re.fullmatch(r"[a-z][a-z0-9_-]{0,47}", self.key) or not re.fullmatch(
            r"[A-Za-z0-9_.-]{1,36}", self.version
        ):
            raise Issue("插件名称或版本不符合要求。")
        if (
            not 1 <= len(self.title.strip()) <= 100
            or len(self.metric) > 80
            or self.direction not in {"max", "min"}
        ):
            raise Issue("插件标题、指标或排序方向无效。")
        if not callable(self.assess) or (self.solve is not None and not callable(self.solve)):
            raise Issue("插件缺少必要的回调。")
        if len(self.stages) > 12 or any(
            not isinstance(s, Stage) or not s.name.strip() or len(s.name) > 80 or not callable(s.run)
            for s in self.stages
        ):
            raise Issue("插件预处理阶段无效。")
        if len({s.name for s in self.stages}) != len(self.stages):
            raise Issue("插件阶段名称不能重复。")

    @property
    def identifier(self):
        return self.key + "@" + self.version

    def describe(self):
        return {
            "id": self.identifier,
            "title": self.title,
            "metric": self.metric,
            "direction": self.direction,
            "stages": [s.name for s in self.stages],
            "local": self.solve is not None,
        }

    def inspect(self, task, context, text):
        item = self.assess(task.model_copy(deep=True), deepcopy(context), text)
        if not isinstance(item, Assessment):
            raise Issue("插件必须返回 Assessment。")
        for rows in (item.checks, item.facts):
            if (
                not isinstance(rows, dict)
                or len(rows) > 60
                or any(
                    not isinstance(k, str) or not k.strip() or len(k) > 500 or type(v) is not bool
                    for k, v in rows.items()
                )
            ):
                raise Issue("检查项必须是有名称的布尔判断。")
        if set(item.facts) - set(task.criteria):
            raise Issue("独立验收结果只能对应任务中同名的验收标准。")
        if not isinstance(item.evidence, str) or len(item.evidence) > 2000:
            raise Issue("复算依据需为不超过 2,000 字的文本。")
        try:
            for text_value in (*item.checks, *item.facts, item.evidence):
                text_value.encode("utf8")
        except UnicodeError:
            raise Issue("插件检查名称或复算依据需要有效的 UTF-8 文本。") from None
        if item.score is not None and (
            not self.metric
            or type(item.score) not in (int, float)
            or not -1e100 <= item.score <= 1e100
            or not math.isfinite(item.score)
        ):
            raise Issue("插件分数应为有限实数，且需要声明指标名。")
        if (
            self.metric
            and item.score is None
            and all(item.checks.values())
            and all(item.facts.values())
        ):
            raise Issue("通过的候选必须提供所声明的指标。")
        return item


def validate_goal(task, extension):
    if task.execution and task.execution.kind == "ml":
        ex = task.execution
        if extension:
            raise Issue("机器学习任务已内置独立评分，请取消其他验收插件。")
        if task.goal and (task.goal.name != ex.metric or task.goal.direction != ex.direction):
            raise Issue("目标与机器学习指标不匹配。")
        return
    if task.min_delta and not (extension and extension.metric):
        raise Issue("最小改进值需要带实测指标的插件，请先选择插件或将该值清零。")
    goal = task.goal
    if goal and (
        not extension or goal.name != extension.metric or goal.direction != extension.direction
    ):
        raise Issue("此任务设置了实测目标，请选择指标名称和方向匹配的插件，或清除目标值。")


class Hooks:
    @hookspec
    def asterion_extensions(self):
        """Return an iterable of Extension objects owned by this trusted module."""


class Registry:
    def __init__(self, extensions=(), modules=()):
        manager = pluggy.PluginManager("asterion_studio")
        manager.add_hookspecs(Hooks)
        for module in modules:
            if not isinstance(module, str) or not re.fullmatch(r"[a-zA-Z]\w*(\.[a-zA-Z]\w*)*", module):
                raise Issue("只支持显式指定的 Python 模块名称。")
            loaded = importlib.import_module(module)
            if not manager.parse_hookimpl_opts(loaded, "asterion_extensions"):
                raise Issue("插件没有声明 asterion_extensions 钩子。")
            manager.register(loaded, name=module)
        manager.check_pending()
        self.by_id = {}
        for group in [extensions, *manager.hook.asterion_extensions()]:
            for ext in group:
                if not isinstance(ext, Extension) or ext.identifier in self.by_id:
                    raise Issue("插件类型错误或标识重复。")
                self.by_id[ext.identifier] = ext

    def describe(self):
        return [self.by_id[k].describe() for k in sorted(self.by_id)]

    def resolve(self, identifier=""):
        if not identifier:
            return None
        if identifier not in self.by_id:
            raise Issue("当前服务没有启用该插件版本。请确认启动配置。")
        return self.by_id[identifier]


def prepare(task, extension, context, roles, *, single=False):
    if extension is None:
        return
    for stage in extension.stages:
        if stage.name in context:
            continue
        value = roles.call(
            "executor", "prepare", stage.run, task.model_copy(deep=True), deepcopy(context)
        )
        try:
            raw = json.dumps({**context, stage.name: value}, allow_nan=False, ensure_ascii=False)
            if len(raw.encode()) > 1_000_000:
                raise Issue("插件预处理结果合计不能超过 1 MB。")
            restored = parse_json(raw)
            if restored[stage.name] != value:
                raise Issue("插件预处理结果需要可往返的 JSON 数据。")
        except (ValueError, TypeError, KeyError, RecursionError) as err:
            if isinstance(err, Issue):
                raise
            raise Issue("插件预处理结果无法保存为 JSON。") from None
        context[stage.name] = restored[stage.name]
        if single:
            return stage.name
    return None


@dataclass(frozen=True, eq=False)
class _Number:
    """A validated JSON number's original spelling, including scale and exponent."""

    raw: str

    def __eq__(self, other):
        return type(other) is _Number and Decimal(self.raw) == Decimal(other.raw)


def _literal_tree(text):
    # Run the normal duplicate-key, finite-value, nesting and encoding checks first.
    parse_json(text)
    return json.loads(text, parse_float=_Number, parse_int=_Number)


def _encode_tree(value):
    if type(value) is _Number:
        return value.raw
    if type(value) is dict:
        return (
            "{"
            + ",".join(
                json.dumps(k, ensure_ascii=False) + ":" + _encode_tree(v) for k, v in value.items()
            )
            + "}"
        )
    if type(value) is list:
        return "[" + ",".join(_encode_tree(v) for v in value) + "]"
    return json.dumps(value, ensure_ascii=False, allow_nan=False)


def patch_output(output, ops):
    """Apply bounded operations to a copy of the candidate only. No files or arbitrary code."""
    if not isinstance(ops, list) or not 1 <= len(ops) <= 32:
        raise Issue("单次修复需要 1 至 32 个操作。")
    for op in ops:
        if (
            not isinstance(op, dict)
            or op.get("op") not in ("replace", "add", "remove", "test")
            or not isinstance(op.get("path"), str)
            or not op["path"].startswith("/")
            or len(op["path"]) > 500
        ):
            raise Issue("只允许修改候选 JSON 的子字段。")
    try:
        bounded = json.dumps(ops, allow_nan=False, ensure_ascii=False)
        if len(bounded) > 40000:
            raise Issue("修复内容过长。")
        changed = jsonpatch.apply_patch(_literal_tree(output), _literal_tree(bounded), in_place=False)
        text = _encode_tree(changed)
        if len(text) > 120000:
            raise Issue("修复后输出过长。")
        parse_json(text)
        return text
    except (
        jsonpatch.JsonPatchException,
        DecimalException,
        JsonPointerException,
        ValueError,
        TypeError,
        KeyError,
        IndexError,
        RecursionError,
    ):
        raise Issue("修复操作与当前候选不匹配，保留原文。") from None
