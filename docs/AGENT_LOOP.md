# 从决策到提交

入口 api/tasks.py 将授权范围构成 Library，Session 建立证据账本、注册表和上下文，执行器驱动 Runtime.step。每轮只有一个决策响应，辅助视觉和向量请求另计。模型没有给出工具调用即失败，未经声明的自然语言无法驱动操作。

```mermaid
sequenceDiagram
 participant U as 工作台
 participant S as Session
 participant P as 决策器
 participant R as Registry
 participant J as Journal
 U->>S: 目标、执行选项、一次性授权
 loop 仍可执行
 S->>P: 摘要、完整工具消息组和 Schema
 P-->>S: 具有独立 ID 的调用列表
 S->>R: 参数和权限检查
 R-->>S: 成功数据或可修正错误
 S->>J: 按原顺序合并证据、调用、快照
 J-->>U: SSE 进度事件
 end
 U->>S: 缺项补充或限定修改范围
```

工具 contract 给出输入、统一 ToolResult 输出、权限、效果、超时及重试。仅不同文档的独立读取最多四线程，混合批次按顺序调用。JSON 错误返回调用 ID 和错误类别，参数校验错误带字段路径，交由模型修正。读取超时或连接错误重试一次，进程内工具采用完成时检查耗时，无法硬中止正在运行的扩展。网络请求另有 HTTP 超时。连续三轮无进展或同一动作第三次执行时停止。

按要求产生 writing_plan，模型可提交带来源的 chapters 和 additions。draft.py 逐句核对 ID、实测原文、计算来源和若干数值单位。纯文本语义与复杂单位还需复核。校验通过且无待补任务才标完成。离线执行通过 Rules 选择工具，不能证明在线写作质量。
