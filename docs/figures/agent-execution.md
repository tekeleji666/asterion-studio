# 一轮任务怎样从请求走到交付

一次任务先确认接口、预算、经验和工具。图中展示启用迭代复核的路径。工具调用可与代码阶段组合，单轮执行跳过规划和模型复核。出错时只修复当前阶段，成功的阶段已经单独保存。外部工具状态不明时，先核对服务记录。

[执行说明](../execution.md) · [Mermaid 源文件](agent-execution.mmd) · [PNG](agent-execution.png)

```mermaid
flowchart TB
    approve["确认任务 · 模型接口 · 请求上限 · 工具权限"]
    plan["模型规划<br/>明确交付目标与检查方式"]
    gen["执行模型<br/>读取计划、历史版本与经验"]
    tools["按权限调用工具<br/>文件 · 子任务 · MCP · 隔离命令"]
    run["隔离执行 Python<br/>自定义阶段或机器学习流水线"]
    stage["检查阶段输出<br/>保存源码与工作文件"]
    grade["程序验收<br/>文件、规则、材料与验证集指标"]
    review["模型复核与版本比较<br/>决定停止或继续"]
    result["交付成品与产物包<br/>通过后可按需提炼技能"]
    approve --> plan --> gen
    gen -->|请求工具| tools
    tools -->|真实结果| gen
    gen -->|生成或修改代码| run
    run -->|运行报错| gen
    run --> stage
    stage -->|下一阶段或局部修复| gen
    gen -->|直接返回成品| grade
    stage -->|最后阶段通过| grade
    grade --> review
    review -->|带反馈迭代| gen
    review -->|结束| result
    classDef base fill:#f5f8fc,stroke:#9eb1cf,color:#172a49,stroke-width:1.3px
    classDef blue fill:#eaf1ff,stroke:#6282c8,color:#123c91,stroke-width:1.4px
    classDef main fill:#1948bf,stroke:#1948bf,color:#fff,stroke-width:2px
    classDef done fill:#e9f7f1,stroke:#529b88,color:#11553e,stroke-width:1.4px
    class approve,stage base
    class plan,tools,run,review blue
    class gen main
    class grade,result done
    linkStyle default stroke:#576e8e,stroke-width:1.5px
```
