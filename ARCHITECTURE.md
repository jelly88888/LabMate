# LabMate 架构

## 教师轨迹生产

```mermaid
flowchart LR
  Train[已核验的 train 合成题] --> Plan[批次计划和本地账本]
  Plan --> Provider[原生工具调用]
  Provider <--> Env[隔离交互环境]
  Env --> Record[逐题 JSONL]
  Record --> Replay[重放和独立判分]
  Replay --> Hard[难例和排除索引]
  Replay --> Gate[去重和内容复核]
  Gate --> Split[按来源族分割]
  Split --> Mask[助手动作监督]
```

## 独立的 SFT 进程

主应用只负责导出。训练进程读取本地清单、摘要、审核索引和分组 JSONL。data.py 对助手区间做 token 级校验，run.py 只在监督位置计算因果损失。audit 只使用模板和 meta 张量，smoke 只接受规则或模拟样本，lora 与 qlora 只接受复核通过的教师分组和本地权重。训练进程没有使用教师 API 的入口。训练产物保存在 .labmate/sft，不进入工作台分发包。

## V0.4 训练与业务的边界

```mermaid
flowchart LR
 A[visible.json] --> B[每条轨迹独立材料与索引]
 B --> C[Environment reset / step]
 D[Rules / Mock / 已授权模型] -->|仅动作| C
 C -->|可见消息与工具定义| D
 C --> E[Session 与 11 个工具]
 W[工作台] --> E
 E --> F[业务快照与证据]
 G[预置回复] -->|暂停或追加| C
 F --> H[独立 verifier]
 I[oracle.json] --> H
 H --> J[训练 JSONL]
 C --> J
 J --> K[重执行与去重]
 K --> L[难例 / 离线格式样本 / 教师候选]
 J --> M[组内相对优势]
 J --> N[工作台只读摘要]
```

训练器不依赖页面 Trace，策略看不到判定条件。稳定文档标识只在训练示例中使用，正常作业延续原编号。详见 [训练环境](docs/TRAINING_V0.4.md) 和 [执行器](docs/LANGGRAPH.md)。

## 早期设计

[当前 V0.2.1 工作台架构和时序图](docs/ARCHITECTURE.md) · [版本差异](docs/VERSION_DIFF.md)

## V0.1 兼容入口的架构

## 模块与依赖

```mermaid
flowchart TB
    U["学生"] --> CLI["CLI · 选课程、材料、模式、确认发送"]
    CLI --> C["Settings · 服务配置"]
    CLI --> R["Runtime · run / step / answer"]
    P["版本化 prompts"] --> R
    R <--> S["AgentState · 消息、证据、状态"]
    R --> L["Provider.respond"]
    L --> O["OpenAI Compatible · HTTP"]
    L --> M["Mock · 脚本和示例模板"]
    L -->|"Reply / ToolCall"| R
    R --> T["Registry · 查名、参数校验、分发"]
    T --> IO["列清单、阅读、搜索"]
    IO --> A["Catalog · 作业 + 指定课程"]
    IO --> E["Evidence · 编号、内容、位置"]
    E --> S
    T --> F["FFT 计算"]
    T --> H["提问与报告校验"]
    H --> S
    R --> D["RunStore"]
    D --> X["本地 state.json / trace.jsonl / report.md"]
```

此图中的双向箭头表示数据往返。各组件在一个 Python 进程内运行。模型服务是唯一可选的远程依赖。一个 Runtime 对应一个任务，持有独立的 Catalog、AgentState、动作计数器和 RunStore。任务之间不共享证据。新任务即使出现同名的 E0001，其含义也由 task_id 限定。

## 数据契约

| 层 | 输入 | 输出与责任 |
|---|---|---|
| 入口 | CLI 参数、环境变量和交互答复 | 明确授权的目录、Provider 实例、轮数上限 |
| 提示词 | 课程编号、任务类型 | 独立的 system 与 user 消息 |
| 模型适配 | 消息副本、工具 JSON Schema | Reply，含调用列表和可选用量 |
| Runtime | Reply、当前状态 | 执行或拒绝调用、回填结果、控制结束 |
| Registry | Context、ToolCall | ToolResult，统一 ok、data 和 error |
| 材料 | 运行时分配的 F 编号 | 定位片段和实际返回的 E 编号 |
| 核查 | 要求、分类结论、引用、缺项 | 通过校验的 Review 或可纠正错误 |
| 存储 | 状态与事件 | 本地快照、逐行轨迹、完成后的 Markdown |

## 信任边界

1. CLI 用户选择当前作业目录，可另加课程库。只挂载课程库下与课程编号一致的子目录。授权以目录为单位，用户需要把不同作业分开放置。
2. 模型只能请求已注册的工具。注册的 Python 函数属于受信任代码，新工具须审查实现。模型和文件均没有自注册、写路径、运行 Shell 的入口。
3. Catalog 分配文件编号，过滤链接、硬链接和不支持的类型。读取前核对解析后的路径，打开前后检查文件标识、大小、修改时间和链接数。代码采用静态文本读取。对 Office 容器有限额，解析器仍在主进程中，不能作为恶意文档隔离沙箱。
4. 证据校验能回答“模型是否实际取得过这个片段”。它不能证明引用与论断在语义上吻合。教师要求、日志真实性、代码功能等仍需人工复核。
5. 输出由运行时写入 `runs/<task_id>/`。目录含可还原材料的明文，只应本地保存。API Key 由设置对象读取并用于请求头。原始 HTTP 响应、鉴权头和模型分析字段都不进入任务历史。

## 演进边界

如果换模型，优先实现 Provider 适配器并维护协议测试。新增材料格式优先扩展 Catalog 的解析与定位。新增操作在 Registry 注册。若出现跨进程暂停与恢复，需持久化并校验目录版本、模型配置标识、重复计数和授权期限。当前的 JSON 快照适合回看，未实现恢复执行。调用时序与停止规则见 [运行时](docs/agent_runtime.md)。

## V0.7.2 本机训练与工作台

训练控制器运行在工程环境，用标准输入输出与独立的 CPU 模型进程交互。环境仅向模型提供可见候选，模型不读取任务标注。工具执行和重放完成后，控制器发送组末奖励向量。每组保存进度和模型状态。工作台通过只读摘要浏览结果，不持有训练进程和优化器。训练环境依赖不进入普通用户工作台。详见[策略目标与评分](docs/GRPO_V0.7.md)。

```mermaid
sequenceDiagram
    participant R as 训练控制器
    participant E as 独立实验环境
    participant M as 本地策略进程
    participant S as 本地检查点
    participant W as 工作台
    loop 同题多次采样
        R->>E: 新建隔离任务
        loop 每次决策
            E-->>R: 可见工具回执
            R->>M: 当前观察与调用候选
            M-->>R: 选择及分支概率
            R->>E: 原生工具调用
        end
        R->>E: 重放与独立评分
    end
    R->>M: 组内奖励
    M->>S: 保存策略、优化器和随机数状态
    R->>S: 核验摘要并提交进度
    W->>S: 读取过滤后的统计与工具名
```
