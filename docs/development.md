# 开发与集成

[项目首页](../README.md) · [API 配置](connections.md) · [任务格式](tasks.md) · [架构说明](architecture.md) · [验收插件](plugins.md)

标准工作台负责连接模型服务、执行任务和保存结果。业务程序通过本机 REST 接口提交任务。**密钥只在工作台管理**，请勿将密钥写入任务包、客户端代码、提交请求头或日志。

## 通过 Python 接入

先启动工作台，在「API 配置」中保存服务地址、协议、模型和密钥。确认浏览器里打开的是自己的工作区，默认地址为 `http://127.0.0.1:8787`。自定义端口时需同步修改下方的 `BASE`。所有 `/api/` 请求都要带 `X-Asterion: 1`。工作台只接受本机访问，浏览器请求还须同源。请勿将端口转发到公网。

| 步骤 | 本机请求 | 需要核对的内容 |
| --- | --- | --- |
| 导入 | `POST /api/import?filename=…` | 请求体直接传文件字节，返回规范化的任务对象。已有完整任务对象时可跳过 |
| 预览 | `POST /api/preview` | 直接提交任务对象。`first`、`system`、`content` 描述第一次请求，`max_calls` 是初次运行的请求上限 |
| 确认 | `GET /api/settings` | 读取完整 `endpoint`、协议及角色模型。`ready` 只表示已配置凭据，连通性需另行核验 |
| 提交 | `POST /api/runs` | 用户同意后发送预览时的同一任务对象及已确认的请求头。HTTP 202 返回运行 `id` |
| 查询 | `GET /api/runs/{uid}` | 根据 `status`、`candidate_round` 和对应版本的 `ok` 决定能否取用 `output` |

导入、预览、读取配置和查询结果都不会请求模型。**提交后会向所选服务商发送任务和材料，可能产生费用。** 纯文本直接生成最多请求一次。普通文本迭代包含一次规划和每轮各一次生成、复核，后续请求还会带入所需的历史结果和反馈。

### 高级执行接口

含 `execution` 的任务只接受 API 引擎。先预览，再展示 `scope` 中的外部工具、获准经验和旧版技能，连同任务中的权限、接口和预算交由用户确认。将相同预览的 `scope.digest` 放在 `X-Execution-Approval` 请求头中。这个摘要用来绑定用户确认的范围，不提供身份认证。

| 请求 | 用途 |
| --- | --- |
| `GET /api/execution/tools` | 读取工作区登记的外部工具别名及目的地，不启动外部进程 |
| `POST /api/execution/probe` | 运行短小的固定隔离检查，不请求模型 |
| `POST /api/preview` | 预览首条消息、最大调用次数，以及适用时的授权范围和训练划分 |
| `GET /api/runs/{id}/preview` | 继续或修订时读取原任务的授权快照与初始提示，`remaining_calls` 为从检查点继续的请求上限 |
| `GET /api/runs/{id}/artifacts/{round}` | 下载第 `round` 轮成品、源码、工作文件和清单，轮次从 1 开始 |
| `GET /api/skills/{id}/history` | 按新到旧的顺序查看自动生成的技能版本 |

提交、继续与修订都需要核对模型和授权头。确认后经验或外部注册信息变更可能导致 409。不要在收到冲突后直接自动确认新范围。参阅[执行规则和预算](execution.md)。

### 提交与取回成品

把以下代码保存为 `send_task.py`，在安装了本项目的 Python 环境执行 `python send_task.py task.json`。传入自己的[任务文件或任务包](tasks.md)。这段代码适用于无需额外验收插件的任务。预览包含原始材料，请在私密终端中核对，避免将输出写入共享日志。

```python
import argparse
import json
import re
import secrets
import sys
import time
from pathlib import Path

import httpx

BASE = "http://127.0.0.1:8787"


def submit(client, source):
    response = client.post("/api/import", params={"filename": source.name}, content=source.read_bytes())
    task = response.raise_for_status().json()
    preview = client.post("/api/preview", json=task).raise_for_status().json()
    settings = client.get("/api/settings").raise_for_status().json()
    if not settings["ready"]:
        raise SystemExit("请先到工作台保存 API 配置和密钥。")

    headers = {
        "X-Engine": "api",
        "X-Endpoint": settings["endpoint"],
        "X-Model": settings["model"],
        "X-Plan-Model": settings["planner_model"] or settings["model"],
        "X-Review-Model": settings["reviewer_model"] or settings["model"],
    }
    print("接收地址", headers["X-Endpoint"], settings["protocol"])
    print("生成模型", headers["X-Model"])
    if task["mode"] == "review":
        print("规划模型", headers["X-Plan-Model"], "复核模型", headers["X-Review-Model"])
    print("首个请求", json.dumps(preview, ensure_ascii=False, indent=2))
    if "scope" in preview:
        print("请核对执行方式、文件、子任务及外部工具权限", task["execution"])
    print(f"请核对发送范围。最多请求模型 {preview['max_calls']} 次。")
    if not sys.stdin.isatty():
        raise SystemExit("请在交互式终端中确认提交。")
    if input("服务商可能计费，输入 SEND 确认提交，其他输入取消。").strip() != "SEND":
        raise SystemExit("已取消，未提交任务。")

    if preview.get("scope"):
        headers["X-Execution-Approval"] = preview["scope"]["digest"]
    uid = secrets.token_hex(16)
    headers["Idempotency-Key"] = uid
    print(f"运行标识 {uid}，可单独查询 python send_task.py --read {uid}", flush=True)
    response = client.post("/api/runs", json=task, headers=headers).raise_for_status()
    if response.status_code != 202 or response.json().get("id") != uid:
        raise SystemExit("提交回执异常，请先用运行标识查询。")
    return uid


def read_result(client, uid):
    if not re.fullmatch(r"[a-f0-9]{32}", uid):
        raise SystemExit("请传入 32 位小写十六进制运行标识。")
    print(f"{BASE}/#runs/{uid}")
    while True:
        run = client.get(f"/api/runs/{uid}").raise_for_status().json()
        if run["status"] != "running":
            break
        time.sleep(2)

    print(run["status"], "模型请求次数", run["requests"])
    number = run["candidate_round"]
    if run["status"] != "completed" or not number:
        raise SystemExit("请在工作台检查运行记录、错误或待确认条款。")
    version = run["versions"][number - 1]
    if version["round"] != number or not version["ok"]:
        raise SystemExit("该版本尚未通过验收。")
    path = Path(f"{uid}-r{number}.txt")
    with path.open("x", encoding="utf-8", newline="") as dest:
        dest.write(version["output"])
    print("成品已保存到", path)


parser = argparse.ArgumentParser()
parser.add_argument("file", nargs="?", type=Path)
parser.add_argument("--read", metavar="ID")
args = parser.parse_args()
if (args.file is None) == (args.read is None):
    parser.error("请选择任务文件或 --read ID 其中一项。")

with httpx.Client(
    base_url=BASE, headers={"X-Asterion": "1"}, trust_env=False, follow_redirects=False, timeout=30
) as client:
    read_result(client, args.read if args.read is not None else submit(client, args.file))
```

终端断开或按 Ctrl+C 会停止查询，已受理的任务仍可继续运行。再次查询时使用脚本打印的 `python send_task.py --read ID`，将 `ID` 换成运行标识。这个入口只读取运行记录。输出文件以独占方式新建，已有同名文件时会保留原件。

### 确认范围和重复提交

- `X-Endpoint` 使用工作台返回的完整请求地址。生成模型填入 `X-Model`。规划和复核未单独指定时沿用生成模型。服务端会核对提交时的地址及所用角色模型，配置发生冲突时应重新预览并确认。
- 需要[验收插件](plugins.md)时，从 `GET /api/extensions` 的 `extensions` 列表读取 `id`。提交前向用户展示插件和版本，取得其读取任务及结果的许可，再将 `X-Extension` 设为所选 `id`。任务文件本身不能加载插件。
- 为每次新提交生成一个 `Idempotency-Key`，发送前保存它。上面的脚本将其打印到终端，正式集成时建议把标识存入业务记录。断线先查询该标识，切勿直接重新运行提交脚本。确需重发时使用原标识、原任务和原执行配置。只要原记录还在，工作台就返回原 ID。删除记录后再次使用原标识会创建新任务。
- HTTP 403 先查本机地址、来源和请求头，409 核查配置、提交标识或并发任务，413 检查请求大小和传输方式，422 核查任务和配置。上传文件上限为 1,500,000 字节，写请求上限为 2,000,000 字节，不支持分块上传。模型执行失败也可能发生在返回 202 之后，请查运行记录的 `error`。

## 运行状态与修订

`GET /api/runs/{uid}` 的 `stage` 表示当前步骤，`requests` 记录已发起的模型请求次数。`missing_usage` 大于零时，`tokens` 未覆盖全部用量。`best` 是当前排名最高的轮次。`candidate_round` 是当前需要查看的轮次，从 1 开始，待确认时两者可能不同。自主迭代的每轮决策保存在 `versions` 中的 `iteration` 字段，详见[停止规则](tasks.md#自主迭代)。

| `status` | 下一步 |
| --- | --- |
| `running` | 间隔查询。主动停止用 `POST /api/runs/{uid}/stop`，已发出的请求仍可能计费 |
| `completed` | 检查对应版本的 `ok` 后取出 `output`。按业务要求处理仍需人工判断的条款 |
| `needs_review` | 回工作台检查未满足项及复算分歧。符合修订条件时可按下方说明追加一轮 |
| `cancelled`、`failed`、`interrupted` | 先查停止或失败原因，用户重新确认后可用 `POST /api/runs/{uid}/resume` 从检查点继续，请求体留空 |

继续和修订均须使用原地址、协议、角色模型和插件，重新传入上文的执行配置请求头。`Idempotency-Key` 只适用于新建运行。工作台保存每步进度，无法保证断线前服务商尚未处理请求。继续前请核对已有用量，避免自动重试。

`POST /api/runs/{uid}/revise` 仅适用于 `mode=review`、状态为 `needs_review` 且仍有剩余轮次的任务。显式传入 `X-Engine: api`，请求体含以下字段。

- `round` 选择尚未通过验收的轮次，`version_count` 填写当前版本总数。建议同时把运行记录的 `updated` 传给 `expected_updated`，防止使用过期数据。
- `feedback` 填写 1 至 1,500 字的修改要求。可选的 `preserve` 为需保留的 JSON Pointer 数组，`max_chars` 把字符串字段路径映射到 1 至 120,000 的字符上限。空路径代表根。两组路径各限 24 项，所有路径都不能重复或相互包含。
- 修订只追加一轮生成与复核，计入原任务的轮数上限。收到 202 后继续查询同一运行标识。

## 只解析、校验或导出

`POST /api/evaluate` 的 JSON 请求体包含任务对象 `task` 和成品文本 `output`。`passed` 只涵盖程序检查，`unchecked` 列出仍需核实的条款。`POST /api/export` 默认导出不含材料的 ZIP，明确传入 `?materials=true` 才附带材料。

也可以在 Python 进程中使用同一套解析和检查函数，不创建运行记录。

```python
from asterion import Task, check, export_task, preview


def inspect_result(instructions, output, **rules):
    task = Task(instructions=instructions, **rules)
    return {
        "request": preview(task),
        "checks": check(task, output),
        "package": export_task(task, with_files=False),
    }
```

`export_task` 返回 ZIP 字节串，默认保留材料。上面的函数显式排除材料。对外提供任务包前请检查标题、说明、规则和附件。

## 源码结构

| 模块 | 职责 |
| --- | --- |
| `asterion/tasks.py` | 字段约束、导入导出、文本与压缩包检查 |
| `asterion/data_rules.py` | 表格及 JSON 读取、十进制复算、依据与字段修正 |
| `asterion/comparison.py`、`asterion/revisions.py` | JSON 等价比较、保留字段与字符上限复核 |
| `asterion/iteration.py` | 按验收结论、目标、累计改进与预算做继续或停止的决定 |
| `asterion/workflow.py` | 请求构造、校验、反馈、轮次推进与版本优先级 |
| `asterion/extensions.py`、`asterion/verification.py` | 可信插件、阶段缓存、事实复算和局部修复 |
| `asterion/runtime.py`、`asterion/actions.py`、`asterion/tool_protocol.py` | 执行状态、工具与子智能体、函数消息 |
| `asterion/execution_scope.py`、`asterion/mcp_tools.py` | 授权范围与 MCP 客户端 |
| `asterion/isolation.py`、`asterion/_jail.py`、`asterion/training.py`、`asterion/studio_ml.py` | 代码执行、训练与指标验证 |
| `asterion/evolution.py`、`asterion/roles.py`、`asterion/memory.py` | 参考版本选择、工具权限、经验检索 |
| `asterion/bridge.py`、`asterion/sharing.py` | 可选 MCP 进程和单次运行授权 |
| `asterion/model.py` | 服务地址校验、会话密钥、协议适配与错误处理 |
| `asterion/worker.py` | 启动、取消、用量统计、步骤检查点 |
| `asterion/storage.py` | 工作区数据库、版本冲突和中断标记 |
| `asterion/app.py`、`asterion/service.py` | 本机 HTTP 服务、来源检查与启动控制 |
| `asterion/submit.py` | 工作区核验、发送确认和提交标识 |
| `asterion/web/` | 前端静态资源，无单独构建步骤 |

## 测试与打包

在 Python 3.11 或更新版本的虚拟环境中执行。

```bash
python -m pip install -e ".[dev]"
python -m pytest -q
python -m ruff check .
python -m ruff format --check .
python -m build --wheel
```

安装 `python -m pip install -e ".[dev,mcp]"` 可以同时运行可选的 MCP 集成测试。该测试启动独立工作区和真实的 stdio 子进程，分别检查新建、接手、分页、重复提交与撤销。

可选浏览器测试使用临时工作区和独立的本机端口，覆盖 API 配置、提交确认、版本查看和迭代控制。无需提供个人密钥。

```bash
python -m pip install -e ".[browser]"
python -m playwright install chromium
python -m pytest -q tests/browser_api.py tests/browser_smoke.py tests/browser_iteration.py tests/browser_adaptive.py tests/browser_execution.py
```

要实跑隔离执行测试，设置 `ASTERION_TEST_ISOLATION=1`，需要 Linux 普通用户环境或 WSL2。安装 `mcp` 可选依赖并设置 `ASTERION_TEST_MCP=1` 可额外实跑外部工具客户端测试。完整测试命令为 `python -m pytest -q -o "python_files=test_*.py browser_*.py" tests`。接口测试使用内存传输和临时凭据，不发送真实模型请求。

已安装 Chrome 时，可在运行浏览器测试前设置 `ASTERION_TEST_BROWSER=chrome`，跳过下载 Chromium。使用 PowerShell 时执行 `$env:ASTERION_TEST_BROWSER = "chrome"`。

完整测试需安装 `.[dev,mcp,browser]` 和浏览器。将浏览器用例与常规测试一起收集时执行以下命令。

```bash
python -m pytest -q -o "python_files=test_*.py browser_*.py" tests
```

### 验证工具与迭代能否一起工作

配置好上面的两个可选测试开关后，运行 `python -m pytest -q tests/test_execution.py -k one_run_through`。测试使用临时工作区和离线模型协议数据。真实的 MCP 服务与 Shell、Python 进程在同一任务中工作。测试覆盖只读委派、阶段报错、局部修复、程序驳回错误版本、下一轮源码复用与修改、自动停机、技能写入和 ZIP 内容核对。接口报文用于验证调度逻辑，不能据此推算任一线上模型的任务成功率。

## 版本对比

前端随附 [jsdiff](https://github.com/kpdecker/jsdiff) 的 `diffChars` 与 `diffLines`。对比使用已保存的成品原文，始终保留未格式化的数字和转义符。浏览器对短文本按字符比较，必要时转为逐行比较。JSON 还会按路径列出前 24 处字段变化，数组按下标匹配，字段值保留数字和字符串原文。成品原文始终可区分。另用十进制数值和有类型的 JSON 结构识别等价方案，只在指定数组路径忽略元素顺序。为控制耗时，大规模改写只提示成品不同，并保留两个版本供核对。切换版本不会请求模型。

更新此依赖时需要 Node.js。请在新的临时目录安装 `npm install --ignore-scripts --save-exact diff@10.0.1 esbuild@0.27.3`。新建 `entry.mjs`，内容为 `export { diffChars, diffLines } from "diff"`，执行以下命令。

```bash
npx --no-install esbuild entry.mjs --bundle --format=esm --platform=neutral --tree-shaking=true --outfile=jsdiff.js
```

核对输出只包含字符、行、基础算法及其调度工具。把代码更新到 `asterion/web/jsdiff.js`，保留文件头的版权及来源说明，同步 `asterion/licenses/jsdiff.txt` 和 `NOTICE.txt`。项目使用的前端格式化选项为 `--print-width 110 --no-semi --trailing-comma es5`。

## 多个独立工作区

```bash
python -m asterion serve --home ../workspace --port 8788 --open
python -m asterion stop --home ../workspace
```

Windows 启动脚本也可接收 `--port` 和 `--home`，停止脚本可接收 `--home`。第二条命令在另一终端执行。端口和数据目录都要与其他正在使用的工作区分开。服务启动时在工作区内创建临时控制文件，正常退出后删除。不要将工作区纳入版本控制。
