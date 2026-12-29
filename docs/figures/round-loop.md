# 一次迭代如何完成

图中展示迭代复核。模型 API 和逐步交接使用相同的三类请求。直接生成跳过规划与模型复核，本机求解使用插件。

```mermaid
sequenceDiagram
    participant Planner as 规划者
    participant Flow as 工作流
    participant Writer as 执行者
    participant Judge as 程序验收
    participant Reviewer as 复核者
    Flow->>Planner: 任务、材料、约束
    Planner-->>Flow: 返回计划
    loop 每轮
        Flow->>Writer: 计划、参考版本与反馈
        Writer-->>Flow: 提交候选
        Flow->>Judge: 按原始材料及规则核验
        Judge-->>Flow: 检查项、依据、可选指标
        Flow->>Reviewer: 候选及检查结果
        Reviewer-->>Flow: 逐条判断与修改建议
        Flow->>Flow: 合并依据，更新最佳版本
        alt 需要继续
            Flow->>Flow: 选择下一轮参考版本
        else 达到停止条件
            Flow->>Flow: 保存原因，结束或等待人工处理
        end
    end
```

[查看静态图](round-loop.png) · [下载 Mermaid 源文件](round-loop.mmd) · [返回图表目录](README.md)
