# 图表、数据与复现

[返回首页](../../README.md) · [架构说明](../architecture.md) · [本机验收教程](../quickstart.md)

## 系统图

| 图 | 主要内容 | 可编辑版本 |
| --- | --- | --- |
| [整体架构](architecture.png) | 本机接口、Python 工作流、验收与存储的关系 | [Mermaid 预览](architecture.md) · [源文件](architecture.mmd) |
| [每轮执行时序](round-loop.png) | 规划、生成、程序验收、复核和选优的先后顺序 | [Mermaid 预览](round-loop.md) · [源文件](round-loop.mmd) |
| [MCP 交接时序](mcp-handoff.png) | 用户授权、获取当前请求、回传答复与撤销 | [Mermaid 预览](mcp-handoff.md) · [源文件](mcp-handoff.mmd) |

## 复算停止位置

![固定的 12 次候选测量与历史最佳值](iteration.png)

[逐轮 CSV](scores.csv) · [回放脚本](replay.py) · [生成图表的脚本](gen_fig_iteration.py) · [矢量 PDF](iteration.pdf)

### 数字从哪里来

这条记录来自一次合成的单向路线搜索。任务有 8 个位置和两组先后约束，目标是让总步数尽可能少。通过逐步交接将各步请求交给独立的规划、生成和复核角色，再将答复交回工作台。12 轮中共提交 1 次规划、12 次生成和 12 次复核。程序对每条候选逐段查表，检查约束并独立求和。全部 12 个候选通过可行性检查，重复方案也按其实际出现轮次保留。

- 蓝线表示当轮方案的步数。绿线表示截至该轮的最小值，即所有已验收候选中的最佳值。
- 第 7 轮取得 213 步。第 8 至第 10 轮分别为 213、213、234。此时停滞计数为 3，放宽到 4 才能观察到第 11 轮的 205 步。
- 第 12 轮同为 205 步，平分保留较早版本。和本次前 4 轮的 227 步相比，减少了 22 步，约 9.7%。
- 实验时另行枚举了 40,320 种排列，10,080 种满足约束，最少步数为 201。工作台选中的方案多走了 4 步。

仓库只保留轮次和测量数值。为避免随项目分发工作区及会话内容，没有收录原始材料、距离表、角色对话或运行数据库。这里可以复算图中的最佳值和提前停止位置。独立枚举结果仅用作实测参照，无法从汇总 CSV 单独推导。

### 运行回放

在项目根目录安装运行依赖后执行。回放使用实际的 `Workflow` 和本机插件接口。每一步读取一个固定的测量值，不使用模型、网络或个人工作区。

```bash
python -m docs.figures.replay --rounds 4
python -m docs.figures.replay --rounds 12 --patience 3
python -m docs.figures.replay --rounds 12 --patience 4
python -m docs.figures.replay --goal 220
python -m docs.figures.replay --min-delta 10
```

| 设置 | 用掉的轮数 | 最佳轮次 | 步数 | 原因 |
| --- | ---: | ---: | ---: | --- |
| 仅看前 4 轮 | 4 | 4 | 227 | `budget` |
| 连续 3 轮无显著进步 | 10 | 7 | 213 | `stalled` |
| 连续 4 轮无显著进步 | 12 | 11 | 205 | `budget` |
| 目标不超过 220 步 | 7 | 7 | 213 | `goal` |
| 最小累计进步 10 步，停滞窗口 4 轮 | 11 | 11 | 205 | `stalled` |

最后一行容易混淆。从 213 步到 205 步只改进了 8 步，足够更新最佳版本，仍然小于 10 步的要求，所以第 11 轮同时刷新最佳版本并触发停滞停止。可以结合[停止判断](../architecture.md#自主迭代的停止判断)理解两个计数的区别。

回放最多读取 CSV 中的 12 个观测值。工作台自身的轮次由用户设定。改变参数重新生成时，后续的提示和答复可能变化。这些结果只展示一条轨迹，不能据此估计模型的平均收益、实际费用或耗时。

## 重新生成图表

### 迭代曲线

只在需要绘图时安装 Matplotlib。脚本会查找可用的中文字体，例如 Noto Sans CJK SC、微软雅黑或苹方。原图以 Matplotlib 3.9.4 生成，PNG 使用 300 DPI，同时输出矢量 PDF。

```bash
python -m pip install "matplotlib>=3.9,<4"
python docs/figures/gen_fig_iteration.py
```

修改 CSV 后需要相应更新脚本中的区间标注和独立参照值。脚本会核对当前数据是否符合原图的关键轮次。

### Mermaid 图

建议使用 Node.js 22.13 以上版本和 Mermaid CLI 12.2.0。以下命令在项目根目录执行。仅渲染图表才需要 Node.js 和浏览器，启动星枢不需要安装这些工具。

```bash
cd docs/figures
npx -y @mermaid-js/mermaid-cli@12.2.0 -c mermaid.json -i architecture.mmd -o architecture.png -s 2 --size 1152 -b white
npx -y @mermaid-js/mermaid-cli@12.2.0 -c mermaid.json -i round-loop.mmd -o round-loop.png -s 2 --size 1152 -b white
npx -y @mermaid-js/mermaid-cli@12.2.0 -c mermaid.json -i mcp-handoff.mmd -o mcp-handoff.png -s 2 --size 1152 -b white
```

项目的配色、间距和字体见 [mermaid.json](mermaid.json)。修改 `.mmd` 后应同步更新同名 Markdown 中的 Mermaid 代码块。

## 页面截图

截图全部来自空白工作区或[免密钥教程](../quickstart.md)中的合成输入。依次查看[初始工作台](../workspace.png)、[导入任务](editor.png)、[第一轮发现分歧](dispute.png)和[第二轮通过](delivery.png)。截图里的答复为手动指定，适合验证验收规则与界面行为。
