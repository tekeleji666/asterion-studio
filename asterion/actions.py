"""Capability-scoped tools. No access to arbitrary host paths, commands, or model credentials."""

from __future__ import annotations

from . import isolation, mcp_tools
from .execution_scope import clip, compact, digest
from .tasks import Issue


def spec(name, description, **args):
    return {
        "name": name,
        "description": description,
        "parameters": {
            "type": "object",
            "properties": {
                key: {"type": "string", "description": value} for key, value in args.items()
            },
            "required": list(args),
            "additionalProperties": False,
        },
    }


FILES = [
    spec("list_files", "列出只读材料和本轮工作目录文件。"),
    spec("read_file", "读取文本文件。材料带 /input/ 前缀，工作文件仅文件名。", filename="文件路径"),
    spec(
        "write_file",
        "在本轮工作目录创建或替换一个 UTF-8 文本文件。",
        filename="平铺文件名",
        text="完整内容",
    ),
]
PYTHON = spec(
    "run_python",
    "隔离执行工作目录内已有的 Python 3 脚本，返回真实输出。",
    filename="文件名，以 .py 结尾",
)
SHELL = spec("shell", "在无网络的临时 Linux 环境使用 /bin/sh 执行命令。", command="命令")
DELEGATE = spec(
    "delegate",
    "创建一名独立的只读子智能体。只会看到你给出的目标和背景，返回其独立结论。",
    role="专业角色",
    objective="单个明确目标",
    context="解决目标需要的材料或摘要",
)


def definitions(ex, remote):
    base = list(FILES)
    if ex.pipeline() or ex.python:
        base.append(PYTHON)
    if ex.shell:
        base.append(SHELL)
    if ex.children and ex.extra_requests >= 2:
        base.append(DELEGATE)
    return base + list(remote.values()) if ex.extra_requests else []


def summarize(summary, pairs, max_chars):
    """Keep recent observations, including child findings, without copying tool input."""
    parts = [summary] if summary else []
    for pair in pairs:
        for tool, out in zip(pair["reply"]["calls"], pair["results"]):
            label = tool["name"]
            if label == "delegate":
                label += " · " + str(tool["args"].get("role", ""))[:60]
            parts.append(label + (" 成功 " if out["ok"] else " 失败 ") + clip(out["text"], 360))
    return clip("\n".join(parts), max_chars // 2)


def fold(session, max_chars):
    """Drop complete request/response pairs, never leave an orphan tool_use id."""
    history = session["turns"]
    while history and len(compact(history)) + len(session["summary"]) > max_chars:
        session["summary"] = summarize(session["summary"], [history.pop(0)], max_chars)
        session["folds"] += 1


class Toolkit:
    def __init__(self, execution, session, inputs, runtime, remote, roles, ask, uncertain):
        self.ex = execution
        self.s = session
        self.inputs = inputs
        self.runtime = runtime
        self.remote = remote
        self.roles = roles
        self.ask = ask
        self.uncertain = uncertain

    async def use(self, name, args):
        known = {t["name"]: t for t in definitions(self.ex, self.s["schemas"])}
        if name not in known:
            raise Issue("本次未授权该工具。")
        if name.startswith("mcp_"):
            with self.roles.audit("executor", "mcp"):
                return await mcp_tools.use(self.remote[name[4:]], args, known[name])
        if set(args) != set(known[name]["parameters"]["required"]) or any(
            not isinstance(v, str) or "\0" in v for v in args.values()
        ):
            raise Issue("工具参数缺失或类型有误。")
        files = self.s["files"]
        if name in ("read_file", "write_file", "list_files"):
            with self.roles.audit("executor", "files"):
                if name == "list_files":
                    return compact({"input": list(self.inputs), "work": list(files)})
                key = args["filename"]
                if name == "read_file":
                    source = self.inputs if key.startswith("/input/") else files
                    k = isolation.name_of(key.removeprefix("/input/"))
                    if k not in source:
                        raise Issue("未找到文件。")
                    return clip(source[k], 12000)
                self.s["files"] = isolation.validate_files({**files, key: args["text"]})
                return f"已写入 {key}，{len(args['text'])} 字符。"
        if name == "delegate":
            if self.s["children"] >= self.ex.children or self.s["spent"] >= self.ex.extra_requests:
                raise Issue("本轮已无可分配的子任务或请求预算。")
            if not (
                0 < len(args["role"].strip()) <= 60
                and args["role"].isprintable()
                and 0 < len(args["objective"].strip()) <= 2500
                and len(args["context"]) <= 12000
            ):
                raise Issue("子任务需要简短角色、明确目标和不超过 12,000 字的背景。")
            with self.roles.audit("executor", "delegate"):
                self.s["children"] += 1
                self.s["spent"] += 1
                child = await self.ask(
                    "你单独负责给定子任务。只返回有依据的结论、可复用内容和不确定之处。"
                    "无权调用工具或继续委派。不要声称执行过任何程序。",
                    compact(args),
                    detail="子任务 · " + args["role"],
                )
                return clip(child.text, 8000)
        with self.roles.audit("executor", name):
            info = await isolation.execute(
                files=files,
                inputs=self.inputs,
                runtime=self.runtime,
                script=args.get("filename", ""),
                shell=args.get("command", ""),
                seconds=self.ex.seconds,
            )
            if info["code"]:
                raise Issue(
                    clip("退出码 " + str(info["code"]) + "\n" + info["err"] + "\n" + info["out"], 4000)
                )
            self.s["files"] = info["files"]
            return compact(
                {
                    "stdout": clip(info["out"], 8000),
                    "stderr": clip(info["err"], 1800),
                    "elapsed_ms": info["ms"],
                    "files": list(self.s["files"]),
                }
            )

    async def handle(self, call, save):
        # Mark a potentially side-effecting call BEFORE dispatch. If the process
        # dies, the workspace can report ambiguity but cannot safely replay it.
        name, args = call["name"], call["args"]
        external = name.startswith("mcp_") and name[4:] in self.remote
        token = (name if external else "child") + ":" + digest([name, args])
        if not (external or name == "delegate"):
            return await self.use(name, args)
        if token in self.uncertain:
            raise Issue("同一外部调用或委派的状态未知，请核对服务记录，已禁止自动重发。")
        if external and any(value.startswith(name + ":") for value in self.uncertain):
            raise Issue("该工具仍有未确认的请求，请核对服务记录。")
        self.uncertain.append(token)
        save("stage", "正在委派子任务" if name == "delegate" else "正在请求 " + name)
        value = await self.use(name, args)
        self.uncertain.remove(token)
        return value
