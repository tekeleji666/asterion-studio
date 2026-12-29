# 工作台与工作流

网页和 MCP 共同使用本机服务。命令行可以直接校验任务或执行本机插件。Python 中直接创建的工作流只保留进程内状态。

```mermaid
flowchart TB
    browser["浏览器工作台"] --> service
    mcp["MCP 接入"] --> service
    service["本机服务 · FastAPI<br/>调度与恢复"] <-->|读写| store[("SQLite<br/>任务与经验<br/>运行记录")]
    service --> workflow
    python["Python SDK<br/>CLI 本机求解"] --> workflow
    workflow["Workflow<br/>请求、答复与轮次管理"]
    workflow --> candidate["构造候选<br/>模型 API 或交接<br/>本机求解器"]
    workflow --> verify["独立验收<br/>规则与材料复算<br/>插件评分"]
    workflow --> decision["复核与选择<br/>逐条核对与排名<br/>继续或停止"]
    classDef entry fill:#f6f8fc,stroke:#a8b8d0,color:#172a49,stroke-width:1.3px
    classDef serviceStyle fill:#eaf1ff,stroke:#668bdb,color:#133c91,stroke-width:1.4px
    classDef engine fill:#1948bf,stroke:#1948bf,color:#fff,stroke-width:2px
    classDef evidence fill:#e9f7f1,stroke:#529b88,color:#11553e,stroke-width:1.4px
    class browser,mcp,python,store entry
    class service,candidate,decision serviceStyle
    class workflow engine
    class verify evidence
    linkStyle default stroke:#576e8e,stroke-width:1.6px
```

[查看静态图](architecture.png) · [下载 Mermaid 源文件](architecture.mmd) · [返回图表目录](README.md)
