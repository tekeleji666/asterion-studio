# 亲手验证一次复核分歧

[返回首页](../README.md) · [安装与启动](../README.md#快速启动) · [任务包字段](tasks.md) · [程序复算](tasks.md#从材料复算)

有两批交付记录，分别为 18 和 24。生成者给了 48，复核者也说通过。系统能发现问题吗？下面用同一份材料，先检查一份现成结果，再走两轮完整的规划、生成和复核。只需本机工作台，无需模型密钥。输入和答复均为演示用的合成文本。

## 准备一份任务

将下面的内容保存为 UTF-8 编码的 `task.json`，在工作台点「导入任务」并选择该文件。JSON 里已包含 CSV 文本，无需另建材料。

```json
{
  "title": "核对本周交付量",
  "instructions": "汇总 delivery.csv 的 count 列。返回 JSON，把总量写入 total。",
  "format": "json",
  "mode": "review",
  "strategy": "adaptive",
  "rounds": 8,
  "patience": 3,
  "criteria": ["总量与交付明细一致"],
  "json_keys": ["total"],
  "files": [{"name": "delivery.csv", "text": "batch,count\nA,18\nB,24\n"}],
  "data_rules": [
    {
      "criterion": "总量与交付明细一致",
      "source": "delivery.csv",
      "operation": "sum",
      "column": "count",
      "target": "/total"
    }
  ]
}
```

`criterion` 把计算绑定到一条验收标准，`target` 指向结果里的 `/total`。这两个字段都要填。仅要求 JSON 包含 `total` 时，48 和 42 都能满足结构约束。

在「执行方式」选择「逐步交接」，保留「迭代复核」。你会看到一份材料、一条验收标准和一条合计规则。

![任务编辑器中的材料、复算规则和轮数设置](figures/editor.png)

## 检查已有结果

1. 点击「检查已有结果」，粘贴 `{"total": 48}`，再点「开始检查」。
2. 查看材料复算依据。四项检查中前三项通过，最后一项显示材料合计为 42、实际提交为 48。
3. 点击「预览字段修正」。预览会把已有的 `/total` 改为 42 并重新验收。可以「应用到试验收」和「撤销修正」，原文件保持不变。
4. 返回编辑器。试验收没有创建运行记录。

## 用五次交接复现两轮

点击「运行任务」，确认执行方式为「逐步交接」。每步只粘贴表中对应的答复，逐次提交。第 3 步故意让复核者给出错误的通过判断。

| 步骤 | 当前角色 | 要提交的完整内容 |
| --- | --- | --- |
| 1 | 规划 | `{"plan_steps":["检查交付明细，按列加总并返回 JSON。"]}` |
| 2 | 第一轮生成 | `{"total": 48}` |
| 3 | 第一轮复核 | `{"verdicts":[true],"summary":"两批已合计。","suggestion":""}` |
| 4 | 第二轮生成 | `{"total": 42}` |
| 5 | 第二轮复核 | `{"verdicts":[true],"summary":"18 加 24 等于 42，与交付明细一致。","suggestion":""}` |

看第一轮的检查明细。`review.verdicts` 记录原判断 `[true]`，`effective` 保存生效结论 `[false]`，`conflicts` 标出第 1 项存在分歧。程序保留原评语，把错误交给下一轮处理。

![第一轮复核者判断通过，程序复算发现 48 与 42 不一致](figures/dispute.png)

第二轮的合计和材料一致。任务没有优化指标，验收通过后停止。点「对比版本」可以核对两次提交的区别。此时上限为 8，实际运行 2 轮，工作台的模型请求数为 0。

![第二轮通过验收，运行详情显示两轮和零次模型请求](figures/delivery.png)

## 在终端检查同一份文件

在项目根目录放好上面的 `task.json`，激活虚拟环境。用 UTF-8 编码保存一个 `output.json`，内容为 `{"total": 42}`。依次执行下列命令。打包命令遇到同名文件会拒绝覆盖。

```bash
python -m asterion check task.json
python -m asterion pack task.json task.zip
python -m asterion evaluate task.zip output.json
```

最后一条命令会返回 `"passed": true`。把 `output.json` 中的数值改为 48 再运行最后一条命令，预期得到 `"passed": false` 和退出码 1。`evaluate` 只做程序检查。没有程序依据的条款会列在 `unchecked` 中。

## 换成你的数据

修改 `instructions` 和 `files`，按原始材料中的列名填写 `column`。使用嵌套输出时，可以将 `target` 改成 `/summary/total` 这样的 JSON Pointer，并调整顶层字段要求。需要检查文字是否得体、建议是否合理等主观条款时，可以勾选「未由程序核实的条款须人工确认」。

多份材料可以按[任务包规则](tasks.md#材料与-zip)放在 ZIP 的 `files/` 目录。网页导出任务包默认不含材料，命令行打包默认包含材料。分享前应检查文件内容。
