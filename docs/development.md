# 开发与集成

[项目首页](../README.md) · [架构说明](architecture.md) · [任务格式](tasks.md) · [插件接口](plugins.md)

## 通过 Python 接入

`Workflow` 提供独立于服务商的状态机。它负责构造下一步请求、执行本机规则、记录版本和选优。调用方可以把每一步交给不同的执行器。创建对象不会启动网页服务或发起网络请求。

下面的函数接收一个任务文件路径、一个由调用方实现的 `dispatch` 函数以及可选的本机检查函数。`dispatch` 接收 `Turn` 对象并返回对应步骤的文本。调用方控制是否联网、身份凭据和运行环境。

```python
from pathlib import Path
from asterion import Workflow, import_task


def execute(path, dispatch, validators=None):
    source = Path(path)
    task = import_task(source.name, source.read_bytes())
    workflow = Workflow(task, validators=validators)
    while turn := workflow.next_turn():
        output = dispatch(turn)
        workflow.submit(turn, output)
    return workflow.best, workflow.versions
```

- `turn.phase` 取 `plan`、`write` 或 `review`。规划时 `turn.round` 为 0，生成和复核从第 1 轮开始。
- `turn.system` 为该步骤的系统要求，`turn.content` 为用户消息，内容是 JSON 字符串。请把两者分开传递。
- 规划步骤要求只返回一个含 `plan_steps` 字符串数组的 JSON 对象，写 1 至 6 个步骤。SDK 也接受最多 6 行的纯文本计划。生成步骤返回成品文本。复核步骤返回 JSON 对象，包含 `verdicts` 布尔数组、非空 `summary` 字符串和 `suggestion` 字符串。布尔数组与验收标准等长且顺序一致。标准为空时，按默认要求给出一个判断。
- `submit` 只接受当前步骤对象。无效响应会抛出 `asterion.Issue`，保留当前步骤。调用方自行决定是否重试。`next_turn()` 返回 `None` 表示没有后续执行步骤，仍需检查推荐版本的状态。
- `workflow.best` 在没有完整评估过的版本时为 `None`。有候选时，先看 `best["ok"]` 再使用 `best["output"]`。`versions` 包含每轮的输出、本机检查与复核结果。读取时返回副本。
- `validators` 是检查名称到 Python 函数的映射。每个函数接收任务的独立副本和输出文本，严格返回 `bool`。函数只由调用方注册，不写进任务包，也不会通过网页自动加载。
- `Workflow` 只维护当前进程的状态。网页的并发限制、持久化、停止和断点恢复由 `Worker` 与 `Store` 管理。
- `workflow.inspect_output(text)` 返回本机检查报告。`passed` 只涵盖程序规则，`unchecked` 是程序未能核实的标准。迭代复核时检查 `best["effective"]`，其中 `None` 表示仍需人工处理。
- 配置 [`DataRule`](tasks.md#从材料复算) 后，`workflow.preview_correction(text)` 返回 `paths`、修正后的 `output` 和复查 `report`。只在副本中修改已测量的单值字段，无法安全改善时抛出 `Issue`。此操作可以运行已注册的本机插件并记录工具调用，不会提交当前步骤或创建候选。

需要同一套数据预处理、评估或求解逻辑在网页运行时，参阅[插件接口](plugins.md)。如果已在使用具备编排能力的客户端，可以通过 [MCP 工具](mcp.md) 直接交接每一轮。另见 [任务格式与结构约束](tasks.md)。

## 只解析、校验或导出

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

`export_task` 返回 ZIP 字节串。Python 和命令行打包默认保留材料。网页下载默认排除材料。对外提供任务包前请检查标题、说明、规则和附件。

## 源码结构

| 模块 | 职责 |
| --- | --- |
| `asterion/tasks.py` | 字段约束、导入导出、文本与压缩包检查 |
| `asterion/data_rules.py` | 表格及 JSON 读取、十进制复算、依据与字段修正 |
| `asterion/comparison.py`、`asterion/revisions.py` | JSON 等价比较、保留字段与字符上限复核 |
| `asterion/iteration.py` | 按验收结论、目标、累计改进与预算做继续或停止的决定 |
| `asterion/workflow.py` | 请求构造、校验、反馈、轮次推进与版本优先级 |
| `asterion/extensions.py`、`asterion/verification.py` | 可信插件、阶段缓存、事实复算和局部修复 |
| `asterion/evolution.py`、`asterion/roles.py`、`asterion/memory.py` | 参考版本选择、工具权限、经验检索 |
| `asterion/bridge.py`、`asterion/sharing.py` | 可选 MCP 进程和单次运行授权 |
| `asterion/model.py` | 服务地址校验、会话密钥、协议适配与错误处理 |
| `asterion/worker.py` | 启动、取消、用量统计、步骤检查点 |
| `asterion/storage.py` | 工作区数据库、版本冲突和中断标记 |
| `asterion/app.py`、`asterion/service.py` | 本机 HTTP 服务、来源检查与启动控制 |
| `asterion/web/` | 前端静态资源，无单独构建步骤 |

## 交接、修订与重试

- 新任务如需自主迭代，使用 `Task(instructions=description, strategy="adaptive", rounds=8, patience=3)`。完成每轮评估后，`workflow.versions[-1]["iteration"]` 记录当时的 `action`、`reason`、`change`、`best_round`、`previous_best_round`、`anchor_round` 和 `stale`。首轮为 `baseline`。`small_gain` 表示改进未达设定阈值。后续人工确认将重算最佳版本，保留当时的决策记录。`solve` 命令的 `iterations` 按评估顺序返回这些记录。
- 自主迭代允许复核者附上 `next_action`。`complete` 和 `revise` 为参考，只有 `blocked` 同时给出非空的 `suggestion`，本机检查通过、没有复算分歧且仍有未解决的主观条款、没有合格版本时，才可停下等待补充信息。复核者无法凭建议更改指标、放宽验收或越过预算。显式修订只运行一轮。
- 长任务向生成角色传入选定的参考版本，并从最近 6 轮和最佳版本中提取其他轮次的反馈。本机完整历史和最终排名仍覆盖所有版本。复核未完成时没有本轮决策。请求失败后从已保存的步骤继续，手动重试不增加已完成的轮数。
- `Workflow.stop_reason` 在运行中为 `None`，停止原因见 [MCP 结果字段](mcp.md#核对交付依据)。`review` 的答复除 `verdicts`、`summary`、`suggestion` 外还可提供等长的 `notes` 字符串数组，每条保留前 500 字。复算分歧、人工裁定或相反判断涉及的建议不会作为有效分项建议再交给下一轮。
- 使用网页服务时，所有请求限定在同一台电脑和同一工作区，使用 `X-Asterion: 1`。`POST /api/runs` 可带 `Idempotency-Key`，值是 32 位小写十六进制随机标识。工作台会为每次确认生成一个标识。原记录仍在时，使用同一标识、同一任务和执行配置重试会返回原运行 ID。更改内容或配置会返回冲突。删除记录后该标识不再保留。外部服务已收到但尚未返回的请求仍可能计费。
- `POST /api/runs/{uid}/revise` 需显式提供原 `X-Engine`（`manual` 或 `api`）和相同插件。API 执行还需匹配原地址、协议及角色模型。请求体用 `round` 选择版本，用 `version_count` 和可选的 `expected_updated` 防止旧页面提交。`feedback` 为 1 至 1,500 字明确要求。可选 `preserve` 是 JSON Pointer 数组，`max_chars` 把字符串字段的路径映射为 1 至 120,000 的正整数。空路径代表根。此接口仅追加一次生成与复核，仍计入原轮数上限。
- 用户主动修订、末轮触发人工确认或请求补充信息后，`candidate_round` 可以指向需要处理的最新版本，`best` 始终表示当前规则排名。使用任何成品前须核对该版本 `ok`。任务保留原先的排名与各轮判断。
- 每步成功保存后才进入后续处理。手动答复在返回接收回执前已绑定步骤并写入检查点。模型答复通过结构校验后，会先保存再应用。工作区断电、磁盘持续不可写或服务商已处理却未返回时，无法保证调用只发生一次。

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

浏览器检查为可选项，使用临时目录、进程内模型替身和独立的回环端口。测试不需要密钥。

```bash
python -m pip install -e ".[browser]"
python -m playwright install chromium
python -m pytest -q tests/browser_smoke.py tests/browser_iteration.py tests/browser_adaptive.py
```

已安装 Chrome 时，可在运行浏览器测试前设置 `ASTERION_TEST_BROWSER=chrome`，跳过下载 Chromium。使用 PowerShell 时执行 `$env:ASTERION_TEST_BROWSER = "chrome"`。

完整测试需安装 `.[dev,mcp,browser]` 和浏览器。将浏览器用例与常规测试一起收集时执行以下命令。

```bash
python -m pytest -q -o "python_files=test_*.py browser_*.py" tests
```

## 版本对比

前端随附 [jsdiff](https://github.com/kpdecker/jsdiff) 的 `diffChars` 与 `diffLines`。对比使用已保存的成品原文，始终保留未格式化的数字和转义符。浏览器对短文本按字符比较，必要时转为逐行比较。JSON 还会按路径列出前 24 处字段变化，数组按下标匹配，字段值保留数字和字符串原文。成品原文始终可区分。另用十进制数值和有类型的 JSON 结构识别等价方案，只在指定数组路径忽略元素顺序。为控制耗时，大规模改写只提示成品不同，并保留两个版本供核对。切换版本不会请求模型。

只有更新该依赖时才需要 Node.js。请在新的临时目录安装 `npm install --ignore-scripts --save-exact diff@10.0.1 esbuild@0.27.3`。新建 `entry.mjs`，内容为 `export { diffChars, diffLines } from "diff"`，执行以下命令。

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
