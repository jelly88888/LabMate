# 一轮模型调用如何成为一次任务

入口为 `src/labmate/runtime.py`。构造 Runtime 时绑定授权清单、模型、注册表、轮数上限和提示词。构造完成即写入 pending 快照，期间没有发起模型请求。

## 调用时序

```mermaid
sequenceDiagram
    actor U as 用户
    participant C as CLI
    participant R as Runtime
    participant P as Provider
    participant T as Registry
    participant A as Catalog
    participant D as RunStore
    U->>C: 课程、作业目录、自然语言任务
    opt 在线模式
        C->>U: 展示接收方、文件范围及发送内容
        U->>C: 本次输入 SEND 才继续
    end
    C->>R: 构造并初始化任务
    R->>D: init 和 pending 快照
    loop 仍可执行且未超过最大轮次
        R->>P: messages + tools
        P-->>R: Reply 含一个或多个调用
        R->>D: 记录模型事件、耗时、可选用量
        loop 按模型给定顺序处理每个调用
            R->>T: 按名称分发并校验参数
            opt 读取或检索材料
                T->>A: 文件编号和片段范围
                A-->>T: 带位置的片段和证据编号
            end
            T-->>R: ToolResult
            R->>R: 回填对应 tool_call_id
            R->>D: 调用、结果和耗时
        end
        R->>D: checkpoint 和状态快照
        opt 等待用户
            R-->>U: 具体问题
            U->>R: 同进程 answer 追加用户答复
        end
    end
    R-->>C: 完成、等待、失败或达到上限
    C-->>U: 任务编号、状态和可用报告
```

## 状态转换

| 初始状态 | 触发条件 | 到达状态 |
|---|---|---|
| pending | 首次 step | running |
| running | 普通调用、可纠正的参数或工具错误 | running |
| running | 单独调用 ask_user 且校验通过 | waiting_for_user |
| waiting_for_user | 同一进程收到非空答复 | running |
| running | 单独提交通过校验的 Review | completed |
| running | 模型异常、没有调用、第三次相同动作 | failed |
| running | 已用完模型轮次且仍需要继续 | step_limit_reached |

调用 `run()` 会多次执行 `step()`，遇到等待或终止即返回。`step()` 一次消费一轮模型预算，同批多个工具不额外增加轮次。默认 12 轮，可设 1 至 100。最后一轮成功提交仍然有效。达到上限后回答提问也不会增加预算。

## 重复与故障

动作键由工具名与排序后的 JSON 参数组成。自启动或最近一次用户答复起，同一动作最多执行两次。第三次被拒绝，任务失败，同批未执行动作得到 `batch_cancelled`。此策略可发现交替循环，但不能识别不同参数表达的同一语义。

工具返回错误会保留在工具消息里，模型下一轮可以改参。服务异常不自动重发，避免额外调用和费用。没有合法原生调用的文本不能触发完成。每次模型调用上限为 32 个工具，参数字符串最大 64000 字符。

## 轨迹阅读

`trace.jsonl` 的每行是一条事件。用 `task_id + step + tool_call_id` 对齐同一轮的调用和响应。`timestamp` 使用 UTC，`execution_time` 以秒计。model 事件耗时是本轮模型请求，tool 是单次工具调用，checkpoint 涵盖整轮，三者不可直接相加。`token_usage` 为 null 表示未知，不把空值累计成零。状态快照以临时文件替换方式写入，轨迹追加写入，两者没有跨文件事务保证。
