# 模型 API 执行图

[返回首页](../../README.md) · [工作流架构与故障恢复](../architecture.md) · [模型接口配置](../connections.md)

## 服务边界

浏览器提交任务并查询进度。本机服务读取配置，用后端进程持有的密钥向所选服务商发送 HTTPS 请求。模型返回的成品经过程序验收，判定和版本信息写入工作区。

![浏览器、本机服务与模型服务商的连接](architecture.png)

[查看架构图](architecture.md) · [Mermaid 源文件](architecture.mmd) · [原尺寸 PNG](architecture.png)

## 工具与阶段执行

按任务授权调用工具和子任务。编写代码时，成功阶段保存产物，失败阶段带诊断请求修复，最终由程序验收。

![执行、检查和迭代](agent-execution.png)

[查看流程](agent-execution.md) · [Mermaid 源文件](agent-execution.mmd) · [原尺寸 PNG](agent-execution.png)

## 模型请求时序

文本生成选择「迭代复核」后，先请求规划，再逐轮请求生成和复核。图中展示正常完成的路径。若使用「直接生成」，只有生成请求和本机检查。中断后的处理见[恢复规则](../architecture.md#中断后从哪里继续)。

![任务提交、模型请求、独立验收与版本保存](round-loop.png)

[查看时序图](round-loop.md) · [Mermaid 源文件](round-loop.mmd) · [原尺寸 PNG](round-loop.png)

## 维护图表

图表来自同目录的 `.mmd` 文件。编辑时请同步更新同名 Markdown 文档中的 Mermaid 代码块。配色、字体和间距由 [mermaid.json](mermaid.json) 统一设置。

重新渲染需要 Node.js 22.13+、Mermaid CLI 12.2.0、浏览器和中文字体。启动工作台无需安装这些绘图工具。从项目根目录执行以下命令。

```bash
cd docs/figures
npx -y @mermaid-js/mermaid-cli@12.2.0 -c mermaid.json -i architecture.mmd -o architecture.png -s 2 --size 1152 -b white
npx -y @mermaid-js/mermaid-cli@12.2.0 -c mermaid.json -i agent-execution.mmd -o agent-execution.png -s 2 --size 1152 -b white
npx -y @mermaid-js/mermaid-cli@12.2.0 -c mermaid.json -i round-loop.mmd -o round-loop.png -s 2 --size 1152 -b white
```
