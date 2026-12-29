# 为模型输出接入验收插件

[项目首页](../README.md) · [Python 工作流](development.md) · [候选选择与停止](architecture.md#参考版本与最终交付)

默认工作台通过服务商 API 生成候选。插件可以在调用前准备数据、在返回后检查结果，并向工作流提供独立分数和复算依据。只需要验收时，启动服务时指定 `--plugin` 即可。

## 最小接入

准备一个可导入的 Python 模块，例如 `your_module.py`。下面是适配器的结构。将 `your_package` 替换成自己的实现，`prepare_inputs` 返回可转成 JSON 的数据，`measure` 根据原始输入和候选文本独立计算布尔检查项、分数和说明。

```python
from asterion import Assessment, Extension, Stage, hookimpl
from your_package import measure, prepare_inputs


def prepare(task, context):
    return prepare_inputs(task)


def assess(task, context, output):
    checks, score, explanation = measure(context["inputs"], output)
    return Assessment(checks=checks, score=score, evidence=explanation)


@hookimpl
def asterion_extensions():
    return [
        Extension(
            key="custom",
            version="1",
            title="自定义验收",
            stages=(Stage("inputs", prepare),),
            assess=assess,
            metric="目标值",
            direction="min",
        )
    ]
```

在能导入该模块的虚拟环境启动工作台。

```bash
python -m asterion serve --plugin your_module --open
```

Windows 用户也可执行 `Start-Asterion.cmd --plugin your_module`。需要加载多个模块时重复使用 `--plugin`。变更模块前请先关闭原服务。

在「运行设置 → 角色与工具」确认模块已经注册，再从「验收插件」中选择要使用的版本。配置模型 API 后提交任务，模型生成的每轮候选都会交给该插件检查。声明指标后，选择「自主迭代」即可配置目标值和最小改进值。

仅需检查条款时，可以省略 `stages`、`metric`、`direction`，并让 `assess` 只返回 `Assessment(checks=...)`。不设置指标时也要省略 `score`。插件标识为 `key@version`，同一服务中不能重复。变更求解、评分或检查点格式时请更新版本。

## 阶段与输入

- `Stage(name, run)` 依次执行。每步都收到一份任务副本和之前阶段的结果字典，向字典中加入以当前阶段名为键的新值。阶段名唯一，最多 12 个，合计结果必须可往返 JSON，并且 UTF-8 编码后不超过 1 MB。
- 网页运行时每完成一阶段便写检查点。恢复时复用已完成的结果。生成完成时先保存候选，再开始验收。验收失败重试时复用相同候选。
- `assess(task, context, output)` 要处理格式有误的候选，尽量返回明确的失败项。检查函数使用输入与候选副本，不能通过修改它们改写任务状态。
- 在「检查已有结果」中启用插件会执行准备和验收，不会应用插件补丁，也不写入运行记录。「预览字段修正」会按材料复算，在修改前后重新执行插件验收。

## 验收、局部修复与排名

| `Assessment` 字段 | 约定 |
| --- | --- |
| `checks` | 有名字的布尔检查项，最多 60 条。任一失败都会影响通过状态，建议各轮返回一致的名称和顺序 |
| `facts` | 从输入或可信来源独立核实的事实。键必须和 `criteria` 中的条款原文完全相同。没有充分依据的条款不要填写 |
| `evidence` | 最多 2,000 字的复算依据。请排除密钥和内部数据。选用模型 API 时，可能进入复核和修订请求 |
| `score` | 实测指标，范围为 ±10¹⁰⁰ 内的有限数值。声明指标后，通过验收的候选必须给分。失败项可不提供分数 |
| `patch` | 可选的 JSON Patch 操作数组，用于纠正当前候选中的字段。程序只在有检查项失败时尝试一次 |

`facts` 的优先级高于对应条款的复核意见。若[材料复算规则](tasks.md#从材料复算)也绑定同一条标准，两边必须同时通过。工作台分别列出两条检查依据。普通 `checks` 不会仅凭同名替代验收标准。运行记录保留复核者给出的 `review.verdicts`、采纳后的 `effective` 和从 1 开始的 `conflicts`。若没有独立事实，复核意见仍有可能出错。直接生成时，未核实的显式标准保留为 `null`，结果标记为「待检查」。

当两轮成品去掉首尾空白后逐字相同，或 JSON 按[版本比较规则](tasks.md#比较版本与设置目标)等价，且同一项复核结论相反、没有材料或插件的同名复算依据时，系统把该项的 `effective` 设为 `null`，在 `disputed` 记录从 1 开始的条款序号。若其余条件均满足，默认策略会停下等待检查。「持续寻优」在已通过全部验收且达到明确指标目标时提前结束。

迭代复核时，`confirm_unverified=true` 会将未被程序核实的条款记为 `null`。`manual_required` 记录当时需要确认的条款序号。复核者建议继续修改时可进入下一轮。最终待确认项以当前 `effective` 中的 `null` 为准。

运行结束后，可在工作台点「人工裁定」，逐项处理 `null` 并填写依据。双方都没有临时字段约束时，裁定会同步到本次运行中原文相同且对应条款仍待确认的版本。仅结构等价的结果独立处理。`decisions` 按时间记录每次依据与条款，`decision.indices` 是已裁定条款的并集。重新排名后更新运行状态。原始判断、分歧记录和程序检查全部保留。已确认的条款不能用此入口重写。

字段修复仅支持 JSON 成品。最多 32 个 `test`、`add`、`remove` 或 `replace` 操作，只能指向子路径。修改后重新执行内置规则和插件，检查项身份和顺序保持一致且失败项集合严格缩小时才接受。保留原文、操作路径与修复前的检查记录。插件补丁可能改变排版，未修改的数值保留原始数字写法。修复无法保证未被检查的业务含义正确。

`strategy="adaptive"` 按[改进幅度和连续轮数](tasks.md#自主迭代)决定是否继续。`strategy="first"` 达标即停。`strategy="optimize"` 默认执行到指定轮数。提供 `goal` 时要求 `name` 精确匹配插件的 `metric`，`direction` 也需一致。达到目标且通过验收会提前结束。优先保留达标版本，达标后按指标方向 `min` 或 `max` 排名。未达标时先比较本机检查通过比例。仅在等待确认的候选之间，可参考未发生争议的复核意见，用可用的实测指标和条款通过数打破平局。复核者的同意无法替代人工裁定。相同条件下保留较早版本。探索时从排名靠前的至多 12 个不同合格结果中按排名和文本差异选择参考版本。历史最佳的评选覆盖所有版本。最终推荐始终由同一套确定性排名决定。未注册指标时，无法区分两份同样达标的成品哪份主观质量更好。

## 使用边界

插件通过 [Pluggy](https://github.com/pytest-dev/pluggy) 发现启动时显式指定的模块，拥有当前 Python 进程的权限。角色权限只限制框架调度，不隔离第三方 Python 代码。只加载审阅过的实现。图形界面、任务文件和模型答复都不能指定要导入的模块。

准备与验收回调应当可重复执行。用户点停止后，已进入的本机函数可能继续执行到返回。耗时逻辑应在自己的实现中控制资源和超时。阶段中间数据会保存于本机 SQLite，不会自动加到模型提示词。输入材料、检查名称、复算依据和反馈可能进入模型请求。

内置结构规则使用 [jsonschema](https://github.com/python-jsonschema/jsonschema)，字段路径解析使用 [python-json-pointer](https://github.com/stefankoegl/python-json-pointer)，字段修复使用 [python-json-patch](https://github.com/stefankoegl/python-json-patch)。核心组件的授权说明见 [NOTICE](../asterion/licenses/NOTICE.txt)。

## 支持本机求解

已有独立求解器的用户可按需启用外部执行功能。默认服务即使加载了带 `solve` 回调的插件，也只允许工作台调用模型 API 生成候选。若希望由求解器生成候选，先停用原服务，再执行下列命令。

```bash
python -m asterion serve --external-executors --plugin your_module --open
```

此参数同时开放逐步交接与 MCP 接入。仅使用评分、材料复算或局部修复时请保持默认设置。启用后，从「执行方式」选择该插件对应的「本机求解」。

在 `Extension` 中传入 `solve=solve`。回调接收任务、已完成的阶段结果和历轮候选的副本。返回 1 到 120,000 字符的最终文本，多个轮次时可根据 `versions` 改进策略。程序会再次独立验收。此时工作台不发起模型请求，插件自行决定是否联网。未核实的显式标准仍需人工确认。

```python
from your_package import compute


def solve(task, context, versions):
    return compute(context["inputs"], versions)
```

启动参数只控制工作台服务。程序直接调用 Python SDK 时，可用已注册的插件对象按以下方式执行。

```python
from asterion import Workflow


def run_with_solver(task, extension):
    flow = Workflow(task, extension=extension, local=True)
    best = flow.run_local()
    return best, flow.versions, flow.trace
```
