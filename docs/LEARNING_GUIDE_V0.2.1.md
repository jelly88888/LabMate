# 读懂 LabMate 工作台

建议边用边读。新建一份单片机模拟任务，打开浏览器开发者工具的 Network 面板。只用教学材料，别把请求截图里的真实文件名、请求头或对话拿去分享。

## 1. 前后端分离到底分什么

前端负责用户当前看见的界面，后端对可访问的文件、任务状态和证据有效性负责。开发时 React 可以由 Vite 提供，交付时 FastAPI 也可以直接返回构建好的 HTML、CSS 和 JS。逻辑边界不取决于开了几个端口。

```mermaid
flowchart TD
    UI["App / Workspace / Review"] --> API["api.ts · HTTP 请求"]
    API --> F["FastAPI · app.py"]
    F --> Catalog["catalog.py · 材料副本"]
    F --> Work["tasks.py · Tasks"]
    F --> Consent["options.py · 本地授权"]
    Work --> S["Session.step"]
    Consent --> Work
    S --> D{"谁选择下一步"}
    D --> Rules["离线 Rules"]
    D --> P["在线 MultiProvider"]
    Rules --> Registry
    P --> Registry
    Registry --> L["Library 读取与检索"]
    Catalog --> L
    Registry --> A["要求与冲突核查"]
    Registry --> R["报告与引用校验"]
    S --> J["Journal 快照与事件"]
    J --> UI
```

## 2. React 如何与 Python 通信

打开 frontend/src/api.ts。api 函数给路径加 /api/ 前缀，普通参数序列化成 JSON。文件则交给 FormData，让浏览器生成 multipart 边界。useData 把查询交给 TanStack Query 缓存。界面读到的每一个任务编号由服务端生成，React 不访问电脑上的任意路径。

```mermaid
sequenceDiagram
    actor User as 学生
    participant Web as 浏览器
    participant API as FastAPI
    participant Pool as Tasks
    participant Loop as Session
    participant Disk as Journal
    User->>Web: 添加指导书和 main.c
    Web->>API: POST /api/materials/upload
    API-->>Web: 副本分类和去重结果
    Web->>API: POST /api/tasks
    API-->>Web: 返回 uid
    opt 用户选择在线模式
        Web->>API: POST 当前任务的 authorization
        API-->>Web: 本机生成范围预览和票据
        Web->>User: 展示材料和费用
        User->>Web: 明确确认
    end
    Web->>API: POST run
    API->>Pool: 防重复并提交线程池
    API-->>Web: running
    Web->>API: GET events
    loop 尚在运行
        Pool->>Loop: step
        Loop->>Disk: 记录工具调用和状态
        API-->>Web: SSE 事件
    end
    API-->>Web: settled
    Web->>API: GET 详情和报告
    User->>Web: 补充真实观察
    Web->>API: 原 uid 下 POST resume
    API->>Pool: 读取旧快照并启动下一版
```

## 3. 为什么选 FastAPI

后端已有 Pydantic 类型和同步的 Session。FastAPI 直接验证请求模型，生成 OpenAPI，并能流式发送事件。api/schemas.py 里的 NewTask 限制课程编号、实验编号和目标长度。参数格式通过后还要检查课程是否存在、文件是否属于该任务。执行整场实验交给线程池，长请求不占用事件循环。

## 4. REST API 如何工作

把课程、任务和材料看作资源。GET 获取内容，POST 创建或发起动作，PATCH 修改例如归档标记，DELETE 移除副本。创建和执行分开，便于预览授权范围。一个任务已有工作线程时再次启动返回 409。试着在 Network 中对照 [API 表](API.md)，看看失败时页面如何使用 error 字段。

## 5. SSE 与 WebSocket

EventSource 发起一次 GET，服务端用 text/event-stream 持续发送消息。用户补充材料仍走独立 POST。WebSocket 可以让两端在同一条连接里主动发消息，更适用于高频双向数据。工作台主要是从后端向浏览器发进度，因此选择 SSE。

## 6. 工具调用为何能实时出现

模型在允许的工具列表里选择动作。Runtime 检查参数，工具返回 ToolResult。Journal.event 从本次结果摘取文档数量、证据编号、状态和耗时。在线模型的原生调用与返回值用 tool_call_id 对应。SSE 的 id 是轨迹序号，两种编号用途不同。

```mermaid
flowchart LR
    T["真实工具返回"] --> J["Journal.event"]
    J --> P["publish 脱敏后追加到 live"]
    J --> D["轮次快照 trace.json"]
    P --> E["events.py 按游标发送"]
    D -->|内存记录不可用| E
    E -->|id 与 JSON| W["Workspace 按序号去重"]
    W --> V["Timeline 简洁模式与技术详情"]
    W -->|重连携带 Last-Event-ID| E
    E -->|settled| Q["重新获取最终状态和报告"]
```

服务循环中的短暂等待用于检查有没有新增记录。没有新调用就不产生工具事件。短任务可能在页面订阅前就执行完毕，这时直接展示保存的实际轨迹。技术详情不展示模型私有思维过程。

## 7. 刷新后为何还能继续

路由 /task/加任务编号可以恢复页面入口。刷新后先从 workspace.sqlite3 找回任务描述、对话和状态，再查 runs 下同编号的摘要和轨迹。若任务仍在执行，页面会重新订阅。服务异常退出后重开时，原 running 会变为 interrupted，需要主动恢复。

## 8. 为什么持久化状态

只保存聊天文本会丢掉已读证据、材料版本、调用配对和未完成要求。Journal.save 依次输出多个视图，最后写 state.json，写每份文件时先用临时文件再替换。进程内按任务编号选取快照锁，防止网页读到正在更新的一组文件。意外断电仍可能使多个文件处于不同保存点，应以最后可恢复的 state.json 为准。

## 9. 前端状态和 AgentState

| 例子 | 谁拥有 | 刷新后的行为 |
| --- | --- | --- |
| 当前标签、未发送文字、选择的文件 | React 组件 | 可丢失 |
| 深浅色 | 浏览器 localStorage | 本机保留 |
| 最近任务与对话 | 工作台 SQLite | 按 id 查询 |
| 当前轮次、材料清单、证据、待补充问题 | SessionState | 由 Journal 恢复 |

V0.1 核心类型叫 AgentState。当前工作台实际用 domain.py 的 SessionState。界面上的“已停止”和“已中断”由任务管理器维护，底层仍能从检查点继续。

## 10. 上传文件后发生了什么

浏览器先根据文件名建议分类。由人确认后，后端检查大小、文件类型、路径和范围，生成副本。列表、索引或任务加载时 Library 读取实际材料。文件上传成功与解析成功分别显示，遇到扫描版 PDF 可能只获得很少的文字。

```mermaid
flowchart TD
    A["选择文件或文件夹"] --> B["确认课程、编号与分类"]
    B --> C{"文件和目录检查"}
    C -->|拒绝| X["显示原因"]
    C -->|通过| H{"目标目录中内容重复"}
    H -->|是| Reuse["复用副本"]
    H -->|否| File["同名异内容加哈希后缀"]
    File --> L["Library 枚举授权目录"]
    Reuse --> L
    L --> V{"解析版本和内容哈希命中"}
    V -->|是| Cache["读取 SQLite 文档缓存"]
    V -->|否| Parse["解析位置、内容和元数据并缓存"]
    Parse --> Parts["建立片段与词项统计"]
    Cache --> Parts
    Parts --> Query["按当前范围检索"]
```

## 11. 一份 PPTX 怎么进入搜索结果

以第 1 页含“预分频器”的课件为例。materials.py 的文档读取器遍历幻灯片和形状，parsers.py 保留幻灯片位置并切分长文本。knowledge.py 把文档编号、内容哈希、片段序号、位置和文字组合成稳定证据编号。修改文字会改变编号。

BM25 利用词频、文档频率和长度，中文拆为单字和相邻二字，代码标识符可按下划线拆分。向量检索在单次授权后计算余弦相似度，缓存键包含服务、向量模型和片段编号。混合模式按两份排名累加 1/(60+名次)，两种原始分数不需要落在同一尺度上。向量请求失败时查看 warning 和实际 mode。检索范围先限定在课程和当前作业，跨课程隔离测试会用相同问题查另一门课。

## 12. 从结论回到原始材料

在报告草稿点数字，Review 用 evidence_id 取出文件、位置、类型和已读取的片段。原文来自该版保存的证据。图片预览还要检查原文件哈希。draft.validate 会拒绝未知、过期和类型不合适的证据。编号真实仍不能保证语义完全支持结论，最后需要人核读原文。单张静态截图无法独立证明 LED 周期性翻转。

## 13. API Key 为什么不能放前端

公开构建包、浏览器存储和日志都容易被复制。密钥输入框只在录入和保存时处理新值，查询返回 has_key。Windows 由后端调用 DPAPI，将加密结果存入本机数据库，其他平台的网页密钥只保留在进程内。授权票据有效期 180 秒，绑定参数和材料变化。取消弹窗就不提交外发请求。本机其他有权限的进程依然需要信任。

## 14. 怎样中断和恢复

```mermaid
stateDiagram-v2
    [*] --> initialized
    initialized --> running: 首次启动
    running --> waiting_for_user: 缺材料或待核实
    running --> cancelled: 停止请求在轮次边界生效
    running --> interrupted: 重启发现未结束
    running --> completed: 核查完成
    running --> failed: 运行失败
    running --> step_limit_reached: 到达限制
    waiting_for_user --> running: 补充材料
    cancelled --> running: 恢复
    interrupted --> running: 恢复
    failed --> running: 重试
    step_limit_reached --> running: 继续
    completed --> running: 追加要求或更正
```

停止操作设置线程事件，当前解析或 HTTP 请求可能还要等到完成或超时。恢复时读取原任务，保存上一版，比较材料清单。新增答复或文件变化会让 Session._refresh 重建有效上下文和要求。旧草稿保留可查，旧来源不能直接当成新证据。没有新答复且清单未变时沿用已有进度。

## 15. Git 与持续集成

Git 在本机记录版本，commit 是一次可定位的提交。branch 指向一条开发线，tag v0.2.0 标记基线。GitHub 托管私有仓库，push 同步提交。PR 将开发分支与 main 的差异交给审查者。CI 根据 .github/workflows/offline.yml 运行检查。CI 通过只能说明自动化条件满足，是否合并由维护者决定。

## 自己验证一次

读 tests/api/test_stream.py 和 frontend/e2e/workspace.spec.ts。试着解释为何有截图时仍追问、恢复后任务编号为什么相同、为何新增“常亮”后能够看见冲突。排查时先看状态与失败工具，再找 evidence_id、版本和原文。还无法复现时，用合成材料缩小测试，避免把真实作业、密钥或任务目录发给他人。
