# 模型 API 工作台架构

浏览器连接本机服务。模型客户端负责访问所选服务商，程序验收和迭代决策由本机工作流完成。

```mermaid
flowchart TB
    browser["浏览器工作台 · 提交任务与查看结果"]
    service["本机服务 · FastAPI 与 Worker<br/>校验配置 · 调度请求 · 恢复任务"]
    storage[("SQLite<br/>任务 · 经验 · 检查点")]
    workflow["Workflow<br/>组织计划、候选与反馈"]
    client["模型客户端<br/>协议适配 · 请求鉴权"]
    checks["程序验收<br/>材料复算 · 插件评分"]
    choice["迭代决策<br/>比较版本 · 判断停止"]
    provider["服务商 API · HTTPS<br/>规划 · 生成 · 复核"]
    browser <-->|任务与进度| service
    service <--> storage
    service <--> workflow
    service <--> client
    workflow --> checks
    workflow --> choice
    client <--> provider
    classDef entry fill:#f5f8fc,stroke:#a8b8d0,color:#172a49,stroke-width:1.3px
    classDef execution fill:#eaf1ff,stroke:#6282c8,color:#123c91,stroke-width:1.4px
    classDef api fill:#1948bf,stroke:#1948bf,color:#fff,stroke-width:2px
    classDef evidence fill:#e9f7f1,stroke:#529b88,color:#11553e,stroke-width:1.4px
    class browser,storage entry
    class service,workflow,client execution
    class provider api
    class checks,choice evidence
    linkStyle default stroke:#576e8e,stroke-width:1.6px
```

[查看静态图](architecture.png) · [获取源文件](architecture.mmd) · [图表目录](README.md)
