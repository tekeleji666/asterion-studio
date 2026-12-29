# MCP 授权与逐步交接

仅适用于使用 `--external-executors` 启动的工作台。用户在工作台发起交接，单次有效的交接码绑定当前步骤。详见 [MCP 接入说明](../mcp.md)。

```mermaid
sequenceDiagram
    actor User as 用户
    participant App as 工作台
    participant Client as MCP 客户端
    participant Bridge as 本机 stdio 桥
    User->>App: 为等待答复的任务生成交接码
    App-->>User: 返回一次性代码
    User->>Client: 确认范围后提供代码
    Client->>Bridge: asterion_join_run
    Bridge->>App: 兑换当前步骤的运行授权
    App-->>Bridge: 授予单次运行访问权
    Bridge-->>Client: 运行标识与状态
    loop 逐步响应
        Client->>Bridge: asterion_read_step
        Bridge->>App: 获取当前请求
        App-->>Bridge: 步骤标识、请求或结果
        Bridge-->>Client: 返回本页内容
        opt 正在等待答复
            Client->>Bridge: asterion_submit_reply
            Bridge->>App: 校验授权与步骤标识，接收答复
            App-->>Bridge: 接收结果
            Bridge-->>Client: 回执
        end
    end
    User->>App: 可随时撤销后续访问
```

[查看静态图](mcp-handoff.png) · [下载 Mermaid 源文件](mcp-handoff.mmd) · [返回 MCP 文档](../mcp.md)
