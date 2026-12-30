"""Versioned, provider-independent tasks. Imported files are data and never executed."""

from __future__ import annotations

import io
import json
import math
import re
import unicodedata
import zlib
from pathlib import PurePath
from typing import Annotated, Literal
from zipfile import ZIP_DEFLATED, ZIP_STORED, BadZipFile, LargeZipFile, ZipFile

from jsonpointer import JsonPointer, JsonPointerException
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from .schema import validate_schema

DUTY = "按任务说明完整交付，内容与给定材料一致。"
# Keep 1 + 2 * rounds exact for every JavaScript client. No allocation depends
# on this number. An actual run grows only when an answer arrives.
MAX_ROUNDS = (2**53 - 2) // 2
DEFAULT_PATIENCE = 3
MAX_UPLOAD = 1_500_000
MAX_FILES = 12
MAX_TEXT = 90_000
FILE_EXT = (".md", ".txt", ".json", ".csv", ".tsv")
SUPPORTED_TASK = (".md", ".txt", ".json", ".zip")


class Issue(ValueError):
    """A user-facing error with no private values."""


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


def safe_name(name: str) -> str:
    name = unicodedata.normalize("NFC", name)
    if (
        not 1 <= len(name) <= 100
        or name != name.strip()
        or name.startswith(".")
        or re.search(r'[<>:"/\\|?*\x00-\x1f\x7f]', name)
        or not name.lower().endswith(FILE_EXT)
        or any(unicodedata.category(c) == "Cf" for c in name)
        or re.fullmatch(r"con|prn|aux|nul|com\d|lpt\d", name.split(".")[0], re.IGNORECASE)
    ):
        raise Issue("请使用普通文件名和 .md、.txt、.csv、.tsv 或 .json 后缀。")
    return name


class Material(Strict):
    name: str
    text: str = Field(min_length=1, max_length=MAX_TEXT)
    _name = field_validator("name")(safe_name)

    @field_validator("text")
    @classmethod
    def readable(cls, text):
        if not text.strip() or "\x00" in text:
            raise Issue("材料应为非空 UTF-8 文本。")
        text.encode("utf-8")
        return text


Line = Annotated[str, Field(min_length=1, max_length=500)]


def validate_pointer(value: str) -> str:
    if not value.startswith("/") or len(value) > 350 or any(ord(c) < 32 for c in value):
        raise Issue("字段路径必须以 / 开头，最多 350 字。")
    value.encode()
    try:
        ptr = JsonPointer(value)
    except JsonPointerException:
        raise Issue("路径中的 ~ 要写成 ~0，字段名中的 / 要写成 ~1。") from None
    if len(ptr.parts) > 24:
        raise Issue("字段路径最多 24 层。")
    return value


class DataRule(Strict):
    """One data-only check binds one explicit criterion to one result field."""

    criterion: Line
    source: str
    operation: Literal["sum", "mean", "min", "max", "count", "lookup", "copy"]
    target: str = Field(min_length=1, max_length=350)
    column: str = Field(default="", max_length=350)
    where: dict[str, str] = Field(default_factory=dict, max_length=1)
    decimals: int | None = Field(default=None, ge=0, le=10)

    _source = field_validator("source")(safe_name)
    _target = field_validator("target")(validate_pointer)

    @model_validator(mode="after")
    def validate_rule(self):
        kind = self.operation
        if not self.source.lower().endswith((".json", ".csv", ".tsv")):
            raise Issue("复算材料请使用 CSV、TSV 或 JSON。")
        if not self.criterion.strip() or self.criterion != self.criterion.strip():
            raise Issue("请选择一条完整的验收标准。")
        for s in [self.criterion, self.column, *self.where, *self.where.values()]:
            if len(s) > 500 or any(c in s for c in "\r\n\0"):
                raise Issue("复算列名、条件与标准需要为单行文本。")
            s.encode()
        if any(not k.strip() or len(k) > 350 for k in self.where):
            raise Issue("请指定筛选列。")
        if kind == "copy":
            if self.where or not self.source.lower().endswith(".json"):
                raise Issue("按路径取值需要 JSON 材料，不使用行筛选。")
            validate_pointer(self.column)
        elif kind == "count":
            if self.column:
                raise Issue("统计行数不需要指定数值列。")
        elif not self.column.strip():
            raise Issue("请指定源数据列。")
        if kind == "mean" and self.decimals is None:
            raise Issue("求平均值时请指定保留的小数位数。")
        if self.decimals is not None and kind not in {"sum", "mean", "min", "max"}:
            raise Issue("只有数值统计可以指定小数位数。")
        return self


class MetricGoal(Strict):
    """An optional early stop bound on an explicitly chosen metric."""

    name: str = Field(min_length=1, max_length=80)
    direction: Literal["min", "max"]
    value: int | float

    @field_validator("name")
    @classmethod
    def plain_name(cls, value):
        if not value.strip() or value != value.strip() or any(ord(c) < 32 for c in value):
            raise Issue("请使用插件提供的完整指标名。")
        value.encode()
        return value

    @field_validator("value")
    @classmethod
    def bounded(cls, value):
        if not -1e100 <= value <= 1e100 or (type(value) is int and abs(value) > 9007199254740991):
            raise Issue("目标值超出可精确表示的范围。")
        return value


class Revision(Strict):
    round: int = Field(ge=1, le=MAX_ROUNDS)
    version_count: int = Field(ge=1, le=MAX_ROUNDS)
    expected_updated: int | None = Field(default=None, ge=0)
    feedback: str = Field(min_length=1, max_length=1500)
    preserve: list[str] = Field(default_factory=list, max_length=24)
    max_chars: dict[str, Annotated[int, Field(ge=1, le=120000)]] = Field(
        default_factory=dict, max_length=24
    )

    @model_validator(mode="after")
    def separate_fields(self):
        paths = [*self.preserve, *self.max_chars]
        for i, path in enumerate(paths):
            if path:
                validate_pointer(path)
            if any(
                path == other or path.startswith(other + "/") or other.startswith(path + "/")
                for other in paths[:i]
            ):
                raise Issue("本轮修订的字段路径不能重复或互相包含。")
        return self

    @field_validator("feedback")
    @classmethod
    def instructions(cls, value):
        if not value.strip() or "\0" in value:
            raise Issue("请填写本次修改要求。")
        value.encode()
        return value.strip()


class Execution(Strict):
    """Opt-in. A task describes capabilities, never grants them or supplies executable files."""

    kind: Literal["tools", "python", "ml"] = "tools"
    stages: list[str] = Field(default_factory=list, max_length=12)
    deliverables: list[str] = Field(default_factory=list, max_length=12)
    dataset: str = Field(default="", max_length=100)
    target: str = Field(default="", max_length=120)
    metric: Literal["accuracy", "auc", "rmse", "mae"] = "accuracy"
    repairs: int = Field(default=2, ge=0, le=6)
    seconds: int = Field(default=15, ge=1, le=60)
    extra_requests: int = Field(default=6, ge=0, le=100)
    children: int = Field(default=2, ge=0, le=12)
    python: bool = False
    shell: bool = False
    mcp: list[str] = Field(default_factory=list, max_length=16)
    memory_chars: int = Field(default=12000, ge=2000, le=60000)
    recall: bool = False
    skill: str = Field(default="", max_length=80)

    @model_validator(mode="after")
    def constraints(self):
        if self.deliverables:
            from .isolation import validate_files

            if self.kind == "ml":
                raise Issue("机器学习任务使用固定产物列表。")
            names = {name: "" for name in self.deliverables}
            validate_files(names)
            if len(names) != len(self.deliverables) or (
                self.kind == "python"
                and {"previous.txt", *(s + ".py" for s in self.pipeline())} & set(names)
            ):
                raise Issue("交付文件不能重名或占用流水线内部文件。")
        if self.stages and self.kind != "python":
            raise Issue("只有 Python 流水线可以指定阶段。")
        if any(
            not re.fullmatch(r"[a-z][a-z0-9_]{0,31}", n)
            or n in ("studio_ml", "sitecustomize", "usercustomize")
            for n in self.stages
        ) or len(set(self.stages)) != len(self.stages):
            raise Issue("阶段名需用小写字母开头，仅含小写字母、数字和下划线，长度 1–32，且不可重复。")
        if self.kind == "ml":
            if not self.dataset.lower().endswith((".csv", ".tsv")) or not self.target.strip():
                raise Issue("请指定训练表格和目标列。")
            safe_name(self.dataset)
        elif self.dataset or self.target:
            raise Issue("只有机器学习任务可以指定表格和目标列。")
        if any(not re.fullmatch(r"[a-zA-Z][a-zA-Z0-9_-]{0,63}", n) for n in self.mcp) or len(
            set(self.mcp)
        ) != len(self.mcp):
            raise Issue("外部工具名称必须是已注册的唯一标识。")
        if not self.extra_requests and (self.kind == "tools" or self.shell or self.mcp):
            raise Issue("工具调用需要至少一次额外请求。")
        if self.skill and (self.skill != self.skill.strip() or not self.skill.isprintable()):
            raise Issue("请填写单行技能名称。")
        return self

    def pipeline(self):
        if self.kind == "ml":
            return ["features", "train", "ensemble"]
        return (self.stages or ["main"]) if self.kind == "python" else []

    @property
    def isolated(self):
        return bool(self.pipeline() or self.python or self.shell)

    def per_round(self):
        return (len(self.pipeline()) * (1 + self.repairs) or 1) + self.extra_requests

    @property
    def direction(self):
        return "min" if self.metric in ("mae", "rmse") else "max"


class Task(Strict):
    version: Literal[1] = 1
    execution: Execution | None = None
    title: str = Field(default="", max_length=120)
    instructions: str = Field(min_length=1, max_length=30000)
    criteria: list[Line] = Field(default_factory=list, max_length=12)
    required: list[Line] = Field(default_factory=list, max_length=12)
    forbidden: list[Line] = Field(default_factory=list, max_length=12)
    json_keys: list[Line] = Field(default_factory=list, max_length=24)
    output_schema: dict = Field(default_factory=dict)
    data_rules: list[DataRule] = Field(default_factory=list, max_length=12)
    strategy: Literal["first", "optimize", "adaptive"] = "first"
    patience: int = Field(default=DEFAULT_PATIENCE, ge=1, le=MAX_ROUNDS)
    min_delta: int | float = Field(default=0, ge=0, le=1e100)
    goal: MetricGoal | None = None
    unordered_arrays: list[str] = Field(default_factory=list, max_length=24)
    confirm_unverified: bool = False
    min_length: int = Field(default=0, ge=0, le=120000)
    max_length: int = Field(default=120000, ge=1, le=120000)
    format: Literal["markdown", "text", "json"] = "markdown"
    mode: Literal["review", "direct"] = "review"
    rounds: int = Field(default=2, ge=1, le=MAX_ROUNDS)
    files: list[Material] = Field(default_factory=list, max_length=MAX_FILES)

    @field_validator("min_delta")
    @classmethod
    def exact_delta(cls, value):
        if type(value) is int and value > 9007199254740991:
            raise Issue("最小改进值超出可精确表示的整数范围。")
        return value

    @field_validator("version", mode="before")
    @classmethod
    def one(cls, v):
        if type(v) is not int or v != 1:
            raise Issue("任务版本不支持，请使用 version 1。")
        return v

    @field_validator("instructions", "title")
    @classmethod
    def plain(cls, v):
        if "\x00" in v:
            raise Issue("请使用 UTF-8 文本。")
        v.encode("utf-8")
        return v.strip()

    @field_validator("required", "criteria", "forbidden", "json_keys")
    @classmethod
    def lines(cls, items):
        clean = [s.strip() for s in items]
        if any(not x or "\x00" in x or "\n" in x or "\r" in x for x in clean) or len(set(clean)) != len(
            clean
        ):
            raise Issue("每条规则独占一行，不能留空或重复。")
        for x in clean:
            x.encode("utf-8")
        return clean

    @model_validator(mode="after")
    def validate_task(self):
        if self.execution:
            if self.limit() > 2**53 - 1:
                raise Issue("模型请求预算过大，请减少轮数。")
            if self.execution.kind == "ml" and (self.format != "json" or self.data_rules):
                raise Issue("机器学习以程序计算的 JSON 指标交付，不支持另行绑定材料复算。")
        if self.min_delta and (self.mode != "review" or self.strategy != "adaptive"):
            raise Issue("最小改进值只适用于自主迭代。")
        if self.goal and (self.mode != "review" or self.strategy == "first"):
            raise Issue("目标值需要选择自主迭代或持续寻优。")
        if self.unordered_arrays:
            if self.format != "json":
                raise Issue("数组比较规则需要 JSON 输出。")
            paths = self.unordered_arrays
            for i, path in enumerate(paths):
                if path:
                    validate_pointer(path)
                if any(
                    path == other or other.startswith(path + "/") or path.startswith(other + "/")
                    for other in paths[:i]
                ):
                    raise Issue("不计顺序的数组路径不能重复或嵌套。")
                if any(
                    r.target == path
                    or r.target.startswith(path + "/")
                    or path.startswith(r.target + "/")
                    for r in self.data_rules
                ):
                    raise Issue("不计顺序的数组与按位置复算的字段不能重叠。")
        if self.data_rules:
            if self.format != "json":
                raise Issue("从材料复算需要选择 JSON 输出。")
            assigned = [r.criterion for r in self.data_rules]
            if not set(assigned) <= set(self.criteria):
                raise Issue("复算规则未对应到当前验收标准，请重新选择。")
            if len(assigned) != len(set(assigned)):
                raise Issue("同一条验收标准只能绑定一条复算规则。")
        if self.output_schema:
            if self.format != "json":
                raise Issue("定义结构规则时，输出格式需要选择 JSON。")
            try:
                validate_schema(self.output_schema)
            except ValueError as e:
                raise Issue(str(e)) from None
        if self.min_length > self.max_length:
            raise Issue("下限不能超过上限，请检查输出字符数。")
        if self.json_keys and self.format != "json":
            raise Issue("指定顶层字段时，输出格式需要选择 JSON。")
        if any(x in y for x in self.forbidden for y in self.required):
            raise Issue("必含文本和禁止文本存在冲突。")
        if not self.instructions:
            raise Issue("先写下你想完成的任务。")
        if not self.title:
            self.title = self.instructions.splitlines()[0].lstrip("# ").strip()[:44] or "未命名任务"
        if "\n" in self.title or "\r" in self.title:
            raise Issue("任务标题应为一行。")
        if len({m.name.casefold() for m in self.files}) != len(self.files):
            raise Issue("存在同名材料，请先重命名。")
        if sum(len(f.text) for f in self.files) + len(self.instructions) > MAX_TEXT:
            raise Issue("说明和材料合计不能超过 90,000 个字符。")
        if len(self.model_dump_json().encode()) > MAX_UPLOAD - 30000:
            raise Issue("任务数据过大，请缩减材料。")
        return self

    def local_criteria(self) -> list[str]:
        return self.criteria or ([DUTY] if self.confirm_unverified else [])

    def limit(self) -> int:
        steps = self.execution.per_round() if self.execution else 1
        learn = int(bool(self.execution and self.execution.skill))
        return steps + learn if self.mode == "direct" else 1 + (steps + 1) * self.rounds + learn


class Candidate(Strict):
    task: Task
    output: str = Field(max_length=120000)

    @field_validator("output")
    @classmethod
    def readable(cls, v):
        if "\x00" in v:
            raise Issue("结果需要是 UTF-8 文本。")
        v.encode()
        return v


class Decision(Strict):
    round: int = Field(ge=1, le=MAX_ROUNDS)
    flags: list[bool] = Field(min_length=1, max_length=12)
    reason: str = Field(min_length=1, max_length=800)

    @field_validator("reason")
    @classmethod
    def explanation(cls, v):
        if not v.strip() or "\x00" in v:
            raise Issue("请填写裁定依据。")
        v.encode()
        return v.strip()


class HandoffReply(Strict):
    step_id: str = Field(pattern=r"^[a-f0-9]{32}$")
    answer: str = Field(min_length=1, max_length=120000)

    @field_validator("answer")
    @classmethod
    def nonempty(cls, v):
        if not v.strip() or "\0" in v:
            raise Issue("请填写本步骤的文本答复。")
        v.encode()
        return v.strip()


class Note(Strict):
    title: str = Field(min_length=1, max_length=120)
    text: str = Field(min_length=1, max_length=12000)

    @field_validator("title", "text")
    @classmethod
    def nonempty(cls, v):
        if not v.strip() or "\x00" in v:
            raise Issue("经验名称和内容不能为空。")
        v.encode()
        return v.strip()


def text_of(raw: bytes) -> str:
    if len(raw) > MAX_UPLOAD:
        raise Issue("文件超过 1.5 MB，请精简后重试。")
    try:
        value = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise Issue("只接受 UTF-8 编码的文本。") from None
    if "\x00" in value:
        raise Issue("请上传纯文本文件。")
    return value


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise Issue("JSON 中存在重复字段。")
        result[key] = value
    return result


def no_constant(_):
    raise Issue("JSON 不允许非有限值。")


def finite_number(text):
    value = float(text)
    if not math.isfinite(value):
        raise Issue("数值超出范围。")
    return value


def parse_json(raw: str):
    try:
        value = json.loads(
            raw, object_pairs_hook=unique_object, parse_constant=no_constant, parse_float=finite_number
        )
        if "\\u" in raw:
            json.dumps(value, ensure_ascii=False).encode("utf-8")
        return value
    except (ValueError, RecursionError):
        raise Issue("无法解析 JSON，请检查语法、数值和重复字段。") from None


def unpack(raw: bytes) -> dict:
    try:
        with ZipFile(io.BytesIO(raw)) as archive:
            entries = archive.infolist()
            if len(entries) > MAX_FILES + 2 or sum(f.file_size for f in entries) > MAX_UPLOAD:
                raise Issue("压缩包过大或文件太多。")
            names = set()
            data = {}
            files = []
            for entry in entries:
                name = entry.filename
                if name != entry.orig_filename or name.casefold() in names:
                    raise Issue("压缩包存在重复或无效的路径。")
                names.add(name.casefold())
                kind = (entry.external_attr >> 16) & 0o170000
                if name == "files/" and entry.is_dir() and kind in {0, 0o040000}:
                    continue
                if (
                    kind not in {0, 0o100000}
                    or entry.flag_bits & 1
                    or entry.compress_type not in (ZIP_STORED, ZIP_DEFLATED)
                ):
                    raise Issue("只接受未加密的普通文本压缩包。")
                if name != "task.json" and not name.startswith("files/"):
                    raise Issue("ZIP 根目录仅允许 task.json 和 files/ 内的文本材料。")
                if name != "task.json":
                    safe_name(name[6:])
                with archive.open(entry) as f:
                    content = text_of(f.read(MAX_UPLOAD + 1))
                if name == "task.json":
                    data = parse_json(content)
                    if not isinstance(data, dict) or "files" in data:
                        raise Issue("ZIP 内的 task.json 需要是对象，材料请单独放入 files/。")
                else:
                    files.append({"name": name[6:], "text": content})
            if "task.json" not in names:
                raise Issue("压缩包根目录缺少 task.json。")
            return dict(data, files=files)
    except Issue:
        raise
    except (
        BadZipFile,
        LargeZipFile,
        zlib.error,
        EOFError,
        ValueError,
        RuntimeError,
        OSError,
        NotImplementedError,
    ):
        raise Issue("无法读取 ZIP，请检查格式与完整性。") from None


def import_task(filename: str, raw: bytes) -> Task:
    if len(raw) > MAX_UPLOAD:
        raise Issue("任务包不得超过 1.5 MB。")
    suffix = PurePath(filename).suffix.lower()
    if suffix == ".zip":
        obj = unpack(raw)
    elif suffix == ".json":
        obj = parse_json(text_of(raw))
    elif suffix in (".md", ".txt"):
        text = text_of(raw).strip()
        title = PurePath(filename).stem[:120]
        if text.startswith("# "):
            first, _, body = text.partition("\n")
            title = first[2:].strip()[:120]
            if body.strip():
                text = body
        obj = {"title": title, "instructions": text}
    else:
        raise Issue("请选择 Markdown、TXT、JSON 或 ZIP 任务。")
    try:
        return Task.model_validate(obj)
    except ValidationError as e:
        raise Issue(validation_message(e.errors())) from None


def validation_message(errors):
    e = errors[0]
    ctx = e.get("ctx", {})
    if isinstance(ctx.get("error"), Issue):
        return str(ctx["error"])
    if e["type"] == "extra_forbidden":
        return "发现未定义字段。任务包不能包含模型密钥、接口配置或脚本。"
    field = next(
        (name for name in e["loc"] if name not in ("body", "task") and isinstance(name, str)), ""
    )
    return {
        "version": "仅支持任务版本 1。",
        "title": "标题不能超过 120 个字符。",
        "instructions": "请填写 1–30,000 个字符的任务说明。",
        "criteria": "验收标准最多 12 条，每条 1–500 字。",
        "required": "必含内容最多 12 条，每条 1–500 字。",
        "forbidden": "禁止文本最多 12 条，每条 1–500 字。",
        "output_schema": "请提供一个 JSON 结构规则对象。",
        "data_rules": "复算规则最多 12 条，请检查列名、路径、筛选条件和小数位数。",
        "rule": "请检查复算规则，筛选最多 1 个条件，小数位数为 0 至 10。",
        "strategy": "请选择自主迭代、达标即停或持续寻优。",
        "json_keys": "JSON 顶层字段最多 24 条，每条 1–500 字。",
        "min_length": "下限需要是 0–120,000 的整数。",
        "max_length": "上限需要是 1–120,000 的整数。",
        "output": "请提供不超过 120,000 字符的结果。",
        "flags": "请逐条选择通过或未通过。",
        "reason": "请填写 1–800 字符的裁定依据。",
        "answer": "请提交 1–120,000 字符的答复。",
        "step_id": "步骤标识不正确，请刷新运行记录。",
        "rounds": "最大轮数必须是正整数，且请求次数须在安全整数范围内。",
        "round": "请使用有效的正整数轮次。",
        "version_count": "版本数应为正整数。",
        "patience": "无改进轮数必须是安全范围内的正整数。",
        "min_delta": "最小改进值应为非负有限数值。",
        "files": "最多 12 个材料，内容须为 UTF-8 文本。",
        "text": "经验内容需要 1–12,000 个字符。",
        "model": "请填写有效模型 ID。",
        "key": "请检查密钥格式。",
    }.get(field, "参数不符合格式要求，请检查后再试。")


def export_task(task: Task, with_files: bool = True) -> bytes:
    out = io.BytesIO()
    # Keep ordinary task archives readable by strict v1.0 importers.
    exclude = {"files"}
    if not task.execution:
        exclude.add("execution")
    if task.patience == DEFAULT_PATIENCE:
        exclude.add("patience")
    if not task.min_delta:
        exclude.add("min_delta")
    if not task.data_rules:
        exclude.add("data_rules")
    if not task.goal:
        exclude.add("goal")
    if not task.unordered_arrays:
        exclude.add("unordered_arrays")
    if not task.confirm_unverified:
        exclude.add("confirm_unverified")
    with ZipFile(out, "w", compression=ZIP_DEFLATED) as z:
        z.writestr(
            "task.json",
            json.dumps(task.model_dump(exclude=exclude), ensure_ascii=False, indent=2) + "\n",
        )
        if with_files:
            for f in task.files:
                z.writestr("files/" + f.name, f.text.encode())
    if len(out.getvalue()) > MAX_UPLOAD:
        raise Issue("任务包过大，请减少附件。")
    return out.getvalue()
