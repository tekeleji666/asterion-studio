# <img src="asterion/web/mark.svg" width="34" alt=""> Asterion Studio · 星枢

**一个在本机运行的多智能体任务工作台。** 你提供任务、材料和验收标准，星枢负责组织规划、生成、独立检查和逐项复核。任务有量化目标时，还可以比较多轮方案，保留历史最佳版本，并记录每次继续或停止的原因。

[快速启动](#快速启动) · [免密钥体验](docs/quickstart.md) · [架构设计](docs/architecture.md) · [自主迭代](#自主迭代) · [接入模型](#接入模型) · [开发文档](#开发与扩展)

假设两批交付量分别是 18 和 24。生成者写下了 **48**，复核者也勾选了通过。只要把验收标准绑定到原始表格，星枢就会独立计算出 **42**，标出分歧，并把未通过的条款交给下一轮。你可以随时回看原始答复、计算依据和最终采用的判断。

![真实工作台界面，第一轮的 48 被材料复算拦下，第二轮通过](docs/figures/dispute.png)

*上图来自逐步交接演示。两轮答复由人提交，工作台没有发起模型请求。可以跟着[五次交接教程](docs/quickstart.md)复现。*

## 适用场景

| 你手头已有的东西 | 从哪里开始 | 能得到什么 |
| --- | --- | --- |
| 一份任务说明和几份材料 | 导入 Markdown、TXT、JSON 或 ZIP | 保存可复用的任务包，统一输出格式与验收口径 |
| 一份要核对的生成结果 | 点击「检查已有结果」 | 查看字段、约束和复算明细，预览局部修正 |
| 可调用的大模型接口 | 选择「模型 API」与「迭代复核」 | 分角色执行，比较不同轮次，按预算和进展停止 |
| 已有的 AI 助手或执行器 | 使用逐步交接、MCP 或 Python SDK | 沿用自己的模型和工具，把状态管理与验收交给工作流 |
| 业务评分函数或求解算法 | 注册 Python 插件 | 独立计算可行性和指标，按同一套规则选优 |

## 快速启动

需要 **Python 3.11+**。前端静态资源已经随源码提供。首次安装要下载 Python 依赖，打开工作台、检查材料和逐步交接都可以不配置模型。

[下载源码 ZIP](https://github.com/tekeleji666/asterion-studio/archive/refs/heads/main.zip) 或通过 Git 获取项目。

```bash
git clone https://github.com/tekeleji666/asterion-studio.git
cd asterion-studio
```

**Windows** 解压后双击 [Start-Asterion.cmd](Start-Asterion.cmd)。首次启动会创建 `.venv` 并安装依赖。需要结束后台服务时运行 [Stop-Asterion.cmd](Stop-Asterion.cmd)。

**macOS / Linux** 在源码目录执行以下命令。

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m asterion serve --open
```

浏览器打开 [本机工作台](http://127.0.0.1:8787/)。终端运行时可以用 Ctrl+C 停止，也可以在同一环境执行 `python -m asterion stop`。关闭浏览器标签页会保留后台服务。

### 第一次使用

1. 打开「工作台」，填写说明或导入文件。需要引用原始数据时，点「添加材料」。
2. 每行写一条验收标准。可以添加必含文本、禁用文本、长度限制或 JSON 结构约束。涉及数据的条款用「从材料复算」绑定到具体字段。
3. 已有输出时，先用「检查已有结果」。要体验完整流程，选择「逐步交接」并按页面提示提交规划、成品和复核意见。
4. 在「运行记录」里查看候选、分歧、停止原因与版本对比。可下载结果，或导出可脱机阅读的 HTML 验收报告。

新工作区的任务库、经验库和运行记录都是空的。可以从[空白任务模板](docs/task.template.json)开始，或用[免密钥教程](docs/quickstart.md)里的短任务熟悉界面。

<details>
<summary>查看编辑器与验收完成后的界面</summary>

![任务编辑器中的材料、复算规则和迭代设置](docs/figures/editor.png)

![通过验收的第二轮成品和程序复算明细](docs/figures/delivery.png)

</details>

## 项目架构

![浏览器和 MCP 通过本机服务管理任务，Python 也可直接调用工作流](docs/figures/architecture.png)

核心是独立于模型服务商的 [`Workflow`](asterion/workflow.py)。它构造下一步请求，接受对应的答复，运行本机检查并更新版本排名。网页服务负责排队、持久化和恢复。通过 Python 调用时，你可以自行决定把每一步交给谁。

| 职责 | 系统如何分工 |
| --- | --- |
| 规划 `planner` | 从任务和约束生成计划。工作流按历史记录选择参考版本，结合本轮结果决定是否继续 |
| 执行 `executor` | 根据计划、材料和有效反馈生成候选，或运行显式注册的求解器 |
| 验收 `verifier` | 检查文本和结构，按原始材料复算，调用可信插件获取事实与指标 |
| 复核 `reviewer` | 逐条给出判断与建议，由程序合并证据、处理分歧并对版本排序 |
| 记忆 `memory` | 检索用户指定的经验、整理历史反馈并参与保存步骤检查点 |

五个职责中，规划、生成和复核可分别指定模型。程序验收、版本排序、经验检索和停止判断在本机执行。详见[每轮时序图与实现说明](docs/architecture.md#一轮如何完成)。

### 如何处理分歧与修订

- **可核实的条款优先看证据。** 从 CSV、TSV、JSON 读取材料，支持筛选、合计、计数、查表等操作。程序复算与复核意见不一致时，保留双方记录并采用程序核验结果。
- **需要判断的条款可以留给人。** 对等价结果的相反判断会被标出。也可以要求所有未由程序核实的条款都经人工确认。已经失败的程序规则不能通过人工裁定放行。
- **小范围修改可以复验。** 试验收支持预览已有单值字段的修正。带反馈修订可以限制 JSON 字段长度或锁定原值。插件还可以提出 JSON Patch，只有复验确实改善才会采纳。
- **长期经验由用户选择。** 经验库接受 `SKILL.md`、Markdown 和 TXT，使用本机 BM25 检索。只有你选中的内容才会作为材料进入任务。

## 自主迭代

在「运行设置 → 迭代复核」里直接输入最大轮数。网页新任务默认最多 **8 轮**，连续 **3 轮** 没有显著进展就停止。旧任务沿用保存的配置。

| 策略 | 选择依据 |
| --- | --- |
| 自主迭代 `adaptive` | 普通任务验收通过就结束。有实测指标时继续寻优，达到目标、持续停滞或耗尽预算时停止。缺材料或只待人工核对时交回用户 |
| 达标即停 `first` | 优先得到第一份满足验收条件的成品 |
| 持续寻优 `optimize` | 使用给定轮次搜索，已通过验收且达到设定指标时可以提前结束 |

第一轮建立比较基线。带指标的插件可以设置最小改进值 `min_delta`。例如最小化成本时，历史最佳从 100 降到 99，再降到 98。若最小改进值为 2，系统在 99 时保留更优版本，到 98 时才重置停滞计数。相同分数优先保留较早的合格版本。

### 多等一轮会发生什么

![12 轮实测数据，蓝线是当轮步数，绿线是历史最佳，第 11 轮降至 205 步](docs/figures/iteration.png)

在一次带约束的路线搜索中，程序逐轮核算了 12 份候选。前四轮最佳为 227 步，第七轮降至 213 步。第八至第十轮没有进展，第十一轮才降至 205 步。独立枚举得到的最短路线为 201 步。

| 固定同一批候选后调整停止条件 | 实际使用 | 保留版本 | 最少步数 |
| --- | ---: | ---: | ---: |
| 最多 4 轮 | 4 轮 | 第 4 轮 | 227 |
| 最多 12 轮，连续 3 轮无改进就停 | 10 轮 | 第 7 轮 | 213 |
| 最多 12 轮，连续 4 轮无改进就停 | 12 轮 | 第 11 轮 | 205 |

这组数字只说明同一条轨迹上停止条件的影响。改变预算并重新生成，候选也可能改变。仓库提供[逐轮数值](docs/figures/scores.csv)和[回放方法](docs/figures/README.md#复算停止位置)。在已装依赖的项目根目录运行下列命令即可验证，无需密钥。

```bash
python -m docs.figures.replay --rounds 12 --patience 3
python -m docs.figures.replay --rounds 12 --patience 4
```

## 接入模型

打开右上角「API 配置」。选择兼容协议，填写带版本前缀的 HTTPS 基础地址、生成模型 ID 和密钥。展开角色设置后可单独指定规划和复核模型。三个模型共用接口地址、协议和密钥。

| 协议 | 工作台追加的路径 | 请求内容 |
| --- | --- | --- |
| Chat Completions | `/chat/completions` | `messages` |
| Responses | `/responses` | `instructions` 和 `input` |
| Anthropic Messages | `/messages` | `system` 和 `messages` |

目前支持非流式文本响应。保存配置不会请求服务商。「测试连接」会发送一条短消息。正式运行前可以预览请求，核对接收地址、材料和调用上限。

- **直接生成**最多发出 1 次模型请求。
- **迭代复核**首次运行最多发出 `1 + 2 × 最大轮数` 次请求。规划一次，每轮各生成和复核一次。默认 8 轮上限对应 17 次，提前停止后不再安排下一轮。手动重试和追加修订可能额外计费。
- **逐步交接或本机求解**由外部客户端或插件处理，工作台不向模型服务商发送请求。客户端和插件各自的联网与费用由其实现决定。

可通过 `ASTERION_API_KEY`、`ASTERION_MODEL`、`ASTERION_PROTOCOL` 和 `ASTERION_BASE_URL` 注入连接配置。服务不自动读取项目目录下的 `.env`。详细限制、角色变量、超时与恢复规则见[模型连接与数据范围](docs/connections.md)。

## 任务包与命令行

仅有说明时可以导入 Markdown 或 TXT。需要复用格式和验收标准时，使用 [JSON 模板](docs/task.template.json)并填入 `instructions`。含材料的 ZIP 以 `task.json` 为根文件，附件直接放入 `files/`。任务包只携带数据，无法自动安装插件或执行代码。

准备好 `task.json` 和结果文件 `output.json` 后，可以在终端检查任务定义、打包并验收。

```bash
python -m asterion check task.json
python -m asterion pack task.json task.zip
python -m asterion evaluate task.zip output.json
```

网页导出默认排除材料，命令行和 Python 打包默认保留材料。`evaluate` 的 `passed` 仅覆盖程序检查，`unchecked` 列出尚未核实的条款。详见[文件限制、字段含义与退出码](docs/tasks.md)。

## 开发与扩展

### Python 工作流

下面的代码可直接在安装了依赖的项目根目录运行。它从本地提交一轮固定答复，以验证停止逻辑。接入自己的模型时，将查表部分替换为对 `turn.system` 和 `turn.content` 的处理。

```python
from asterion import Task, Workflow

task = Task(
    instructions="原样返回 READY",
    required=["READY"],
    mode="review",
    strategy="adaptive",
    rounds=8,
    patience=3,
)
flow = Workflow(task)
replies = {
    "plan": '{"plan_steps":["核对所需文本"]}',
    "write": "READY",
    "review": '{"verdicts":[true],"summary":"逐字匹配","suggestion":""}',
}
while turn := flow.next_turn():
    flow.submit(turn, replies[turn.phase])

assert flow.best and flow.best["ok"]
print(flow.best["output"], flow.stop_reason)  # READY accepted
```

网页新建任务使用自主迭代。为保持既有集成的请求预算，Python、CLI 和结构化任务省略策略与轮数时沿用 `first`、2 轮。接入时建议明确填写这两个字段。

### 三种集成方式

| 接入方式 | 入口 | 适合的需求 |
| --- | --- | --- |
| [Python SDK](docs/development.md) | `Workflow.next_turn()` / `submit()` | 控制模型、工具和每步调度，查询版本与检查结果 |
| [MCP 客户端](docs/mcp.md) | `python -m asterion mcp` | 通过 stdio 接手已授权的任务，按步骤读取和提交 |
| [Python 插件](docs/plugins.md) | `python -m asterion serve --plugin your_module --open` | 扩展数据预处理、评分函数、局部修复或本机求解器 |

### 目录结构

```text
asterion/
├── workflow.py       请求、验收、复核与轮次推进
├── iteration.py      目标、进展、停滞与停止原因
├── evolution.py      参考版本采样与最终排名
├── verification.py   内置检查、事实合并和局部修复
├── data_rules.py     表格和 JSON 复算
├── extensions.py     插件接口与阶段执行
├── roles/            角色说明和工具范围
├── memory.py         经验检索
├── model.py          模型连接与协议适配
├── bridge.py         MCP 工具
├── worker.py         执行、暂停与检查点
├── storage.py        本机工作区持久化
└── web/              浏览器工作台
docs/                 接入指南、任务规范、图表和回放工具
tests/                工作流、接口、插件与浏览器测试
```

### 开发测试

```bash
python -m pip install -e ".[dev,mcp,browser]"
python -m playwright install chromium
python -m pytest -q -o "python_files=test_*.py browser_*.py" tests
```

常规测试可以只安装 `.[dev]` 并执行 `python -m pytest -q`。浏览器测试使用临时工作区与模型替身，无需个人密钥。详见[测试与打包](docs/development.md#测试与打包)。

## 数据与运行边界

服务监听 `127.0.0.1`，面向单用户本机使用。默认工作区为 `~/.asterion-studio`，可用 `ASTERION_HOME` 改到源码目录以外。任务、经验、材料和各轮答复以明文存入本机 SQLite。请勿把工作区提交到版本库或将服务暴露到公网。

网页填写的密钥只保留在服务进程内存，协议、地址和模型 ID 会保存。发送前检查材料和引用的经验。插件拥有当前 Python 进程的权限，请只加载经过审查的模块。

[任务规范](docs/tasks.md) · [JSON Schema](docs/task.schema.json) · [架构与恢复](docs/architecture.md) · [图表与回放](docs/figures/README.md) · [第三方组件说明](asterion/licenses/NOTICE.txt)
