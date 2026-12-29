# 模型 API 迭代复核时序

规划请求只发起一次。每轮生成后先验收，再交给复核模型。任务服务记录各步进度，浏览器按运行标识取回结果。

```mermaid
sequenceDiagram
    participant Web as 浏览器
    participant Store as 本机存储
    participant Runner as 任务服务
    participant Checks as 程序验收
    participant Provider as 模型 API
    Web->>Runner: 确认地址、角色模型与预算，提交任务
    Runner->>Store: 创建运行记录
    Runner-->>Web: 返回运行标识
    Runner->>Provider: 规划请求
    Provider-->>Runner: 计划
    Runner->>Store: 保存计划
    loop 逐轮执行，直到满足停止条件
        Runner->>Provider: 生成请求，带上计划和可用反馈
        Provider-->>Runner: 候选成品
        Runner->>Store: 保存候选原文
        Runner->>Checks: 提交候选与规则
        Checks-->>Runner: 检查项与复算依据
        Runner->>Provider: 复核请求，带上候选与检查结果
        Provider-->>Runner: 逐项判断与修改建议
        Runner->>Store: 保存复核结论、最佳版本与迭代决策
    end
    Web->>Runner: 查询运行记录
    Runner-->>Web: 候选版本、验收明细与停止原因
```

[查看静态图](round-loop.png) · [获取源文件](round-loop.mmd) · [图表目录](README.md)
