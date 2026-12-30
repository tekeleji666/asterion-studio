# 可选集成 · MCP 任务交接

需要模型主动调用已登记的工具时，请按[接入外部 MCP 工具](execution.md#接入-mcp-工具)配置客户端。下文面向希望从其他客户端接手普通任务的用户。代码、工具协作与训练仅允许使用已确认的模型 API。

[项目首页](../README.md) · [交接流程图](#从工作台交接) · [工作区与数据范围](connections.md#本机工作区)

默认工作台仅通过已配置的[模型 API](connections.md)执行任务。已有 MCP 客户端的用户若需沿用外部调度，可以在服务启动时显式启用 `--external-executors`。此时客户端可以安排模型，工作台负责准备请求、接收答复、检查和保存。客户端的联网、使用范围和费用由其配置决定。

## 安装和启动

需要切换运行方式时，先停止该工作区的原服务。在项目的 Python 3.11+ 虚拟环境中执行以下命令。

```bash
python -m pip install -e ".[mcp]"
python -m asterion serve --external-executors --open
```

`--external-executors` 加在 `serve` 命令上。此开关也会开放逐步交接和已注册插件的独立求解功能。如需恢复默认设置，先停止服务，再执行 `python -m asterion serve --open`。默认服务会拒绝交接请求。

用同一环境的 Python 配置客户端。传输方式选 `stdio`，命令填该环境的 Python 绝对路径，参数依次为 `-m`、`asterion`、`mcp`。安装后可用 `python -c "import sys; print(sys.executable)"` 查路径。对于以 JSON 保存服务器配置的客户端，替换下列路径占位符，注意 Windows 路径的转义。

```json
{
  "mcpServers": {
    "asterion": {
      "command": "/absolute/path/to/venv/bin/python",
      "args": ["-m", "asterion", "mcp"]
    }
  }
}
```

Windows 终端若出现中文乱码，可在命令和客户端参数的 `-m` 之前加入 `-X utf8`。使用自定义工作区时，在网页服务命令与 MCP 参数末尾都追加 `--home` 和同一目录的绝对路径。MCP 进程由客户端启动，它通过工作区的控制文件找到已运行的本机服务。只预览和检查文本时可不启动网页。

## 从工作台交接

![工作台授权、客户端读取请求与回传答复](figures/mcp-handoff.png)

1. 在「执行方式」选择「逐步交接」，运行任务，等到「等待答复」。
2. 点击「交给 MCP」，核对数据范围后生成交接码。将界面生成的文字交给已配置好工具的可信客户端。交接码在 10 分钟内有效，只能兑换一次，重发会使旧码失效。
3. 对方可以读取此次任务的当前请求和材料，逐步提交答案并查看结果。工作台随进度更新。交接码绑定生成时的步骤，如果你先手动提交，该码会失效。
4. 在运行页点「撤销交接码」或「断开 MCP」。授权最长 1 小时，重启服务后失效。撤销阻止新的工具读写，已经交给客户端的内容、已经启动的插件调用和已经提交的结果会保留。

客户端断开后可以继续手动处理。要交给新的客户端，先断开当前连接，在等待步骤重新发码。切勿将交接码放入任务材料、公开仓库或日志。

## 从客户端新建

| 工具 | 输入与用途 |
| --- | --- |
| `asterion_preview_task` | `task` 为任务对象。查看第一步请求和最多步骤数，不创建记录 |
| `asterion_check_output` | `candidate` 含 `task` 和 `output` 字符串。按内置规则和附加材料复算，不加载插件。`passed` 仅表示本机规则通过，`unchecked` 列出未覆盖标准 |
| `asterion_start_run` | 用 `task` 在当前运行的工作台新建逐步交接任务，返回 `run_id` 和网页链接 |
| `asterion_join_run` | 用 `code` 接手用户确认的现有任务 |
| `asterion_read_step` | 按 `run_id` 查询进度和当前请求或最终结果 |
| `asterion_submit_reply` | 提交 `run_id`、`step_id` 和 `answer` 字符串。步骤不匹配时会拒绝提交 |

需要插件指标的 `goal` 任务从工作台选择匹配的插件后用 `asterion_join_run` 接手。`asterion_start_run` 不会自动选择或执行插件。请确保客户端与服务使用相同版本，以便保留任务设置和验收规则。

只将拥有授权的任务交给客户端。工具无批量读取工作区、查询模型设置、管理插件或删除任务的接口。新建时没有插件权限。接手已有任务时，答复可能触发用户选定的本机插件，插件只应来自可信来源。

## 按状态推进

- `waiting` 返回 `phase`、`step_id`、`system` 和 `content`。按本步约定生成答复，保留原始数字、字段和文件名。规划及复核的 JSON 也需作为字符串提交。
- `content.text` 每页最多 12,000 个字符。`has_more` 为真时，用 `next_offset` 作为下次读取的 `offset`。页间确认 `step_id` 未改变，再拼接。`preview_task` 的翻页还要重复传入同一份 `task`。
- `running` 表示工作台正在处理，继续读取进度。遇到连接中断，先查状态，避免重复提交。
- `completed` 表示按已配置的规则完成，`needs_review` 表示仍有未满足或未核实的条件。`best_round` 是当前排名最靠前的版本，即使全部失败也可能有值。交付前同时检查 `status` 与 `passed`。
- `conflicts` 记录被独立复算纠正的复核意见，`disputed` 记录相同或等价成品在不同轮次收到相反判断的条款，`pending_confirmation` 列出交接成品中仍需裁定的条款。这三组序号均从 1 开始。请在工作台核对原始意见并人工裁定。MCP 工具不提供裁定权限。
- 失败、取消或中断后，回到工作台核对情况再继续。使用外部客户端时，页面上的模型请求数只统计工作台自己发起的请求。

## 核对交付依据

运行到 `completed` 或 `needs_review` 后，`content` 返回 `candidate_round` 对应的成品。显式修订后仍待检查、末轮触发人工确认或需要补充信息时，优先交付待处理的版本。`best_round` 保留原排名，二者可能不同。旧版缺少 `candidate_round` 时以 `best_round` 为准。以下字段只描述这个选中版本或整次运行的停止原因。若工作台版本较旧，部分字段可能为空。

| 字段 | 如何使用 |
| --- | --- |
| `measurements` | 最多 12 条材料复算。按 `name` 和 `target` 找到标准与成品路径，`basis` 列出数据来源与计算方式，`expected` 和 `actual` 分别是预期值和实际值的展示文本。长值可能截断，是否通过以 `ok` 为准。空数组表示没有可用的材料复算明细 |
| `metric`、`evidence` | 插件指标及其说明。插件说明最多 2,000 字。即使分数理想，也要检查验收和待确认条款 |
| `revision_checks` | 本轮字段约束的检查名称、`ok` 结论和 `detail` 说明，最多 48 条，不附原始字段值 |
| `equivalent_to` | 若选中版本与早先 JSON 版本仅存在格式、对象键顺序或指定数组排列差异，记录首次等价的轮次 |
| `iteration` | 自主迭代进度，`max_rounds` 为轮数上限，`completed_rounds` 为完整复核的轮数，`stale` 为当前连续未显著改进的轮数，`patience` 为停止阈值。尚未复核的草稿不计入 |
| `stop_reason` | `stalled` 连续未显著改进、`blocked` 需补充信息、`direct` 单次交付、`accepted` 验收通过、`goal` 实测达标、`budget` 轮次用尽、`confirmation` 等待裁定、`decision` 已人工裁定、`revision` 完成本次修订。停止原因不能替代最终验收状态 |

复算明细和插件说明可能含原始材料的片段。只交给可信客户端，避免把完整响应写入公共日志。结果摘要不会附带人工裁定理由、其他版本原文或授权令牌。执行和复核期间，当步请求按需包含前轮候选及反馈。用户在工作台发起带反馈修订后，原授权失效，需双方确认后重新交接。

采用 [MCP Python SDK](https://github.com/modelcontextprotocol/python-sdk) 的 `stdio` 传输。这里的授权控制针对这些工具的访问范围。其他拥有本机文件权限或直接访问回环服务的程序不在这个隔离范围内。请在可信的单用户电脑使用。
