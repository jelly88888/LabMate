# LabMate V0.2.1 系统架构

## 工作台的边界

```mermaid
flowchart LR
    B["浏览器 · React Router"] --> Q["TanStack Query / fetch"]
    Q -->|同源 REST| A["FastAPI · api/app.py"]
    A --> C["catalog.py · 校验上传与课程范围"]
    C --> L["Library · 解析和检索"]
    L --> K[("knowledge.sqlite3")]
    A --> T["Tasks · 调度与停止"]
    A --> O["options.py · 模型设置与单次授权"]
    O --> T
    T --> W[("workspace.sqlite3")]
    T --> S["Session / Runtime"]
    S --> L
    S --> J["Journal · runs"]
    J --> E["events.py · SSE"]
    E --> B
    J --> R["reports.py · 版本与证据"]
    R --> A
    A --> V["evaluations.py · 临时模拟材料"]
    V --> S
```

生产启动由 scripts/launch.py 绑定一个本机端口，FastAPI 托管 frontend/dist，页面路由只返回固定入口。开发时 Vite 代理 /api。写请求检查 Host、Origin、浏览器站点信息和 X-LabMate 请求头。密钥由后端管理，网页默认离线。确认弹窗之前只生成本地授权预览，票据限定操作、参数、任务快照、配置与文件哈希，180 秒有效，使用一次即失效。

Tasks 使用两个后台工作线程，每个任务至多一个执行器。应用启动时将上次残留的 running 标为 interrupted。取消设置 Event，工作线程在轮次间检查。SQLite 保存课程副本元数据、设置、任务入口、对话及本地评测。任务状态仍由 SessionState 和 Journal 管理。快照读写共用有界的进程内锁，单文件通过临时文件替换。SQLite 元数据和多份输出文件之间没有跨文件事务。不要启动多个 worker，也不要同时用 CLI 和网页修改同一任务。

浏览器从 GET 详情读初始数据，执行时订阅事件，按 id 去重，收到 settled 后重取快照。工具执行结果可以增量到达，完整草稿在阶段结束后显示。归档只变更元数据。恢复前保存上一版 JSON 和 Markdown。历史证据保留文字和哈希，图片按当前可用材料重新核对版本。DOCX 导出可在 reports.py 引入新的序列化函数，沿用通过校验的草稿与证据集。

[工作台请求、文件索引、事件和状态图](LEARNING_GUIDE_V0.2.1.md) · [API 契约](API.md)

## 原有 CLI 与共享核心

本版本继续使用 Python 模块化单体。一次执行只存在一个决策者。离线 Rules 处理有规律的教学材料，在线 MultiProvider 将决策交给外部模型。两者共用同一套工具、校验与输出。V0.1 的入口独立保留。

## 1. 组件关系

```mermaid
flowchart TD
  U["CLI 与用户"] --> C["commands · 课程和实验定位"]
  C --> F["course · YAML 规则与授权目录"]
  F --> L["knowledge.Library"]
  L --> P["parsers · 格式注册和位置提取"]
  P --> K[("本地 SQLite")]
  C --> S["Session 继承 Runtime"]
  S --> X["context.compact · 消息预算"]
  X --> R{"决策来源"}
  R --> M["Rules · 离线"]
  R --> O["MultiProvider · 显式授权"]
  M --> T["Registry · 校验工具及参数"]
  O --> T
  T --> L
  T --> A["analysis · 要求、缺失与冲突"]
  T --> D["draft · 草稿和引用验证"]
  L --> E["SessionState · 已读证据"]
  A --> E
  D --> E
  E --> S
  S --> J["Journal · 快照和报告"]
```

`src/labmate` 下的模块通过 Pydantic 模型与普通 Python 调用通信。`domain.py` 定义文档、片段、证据、要求、冲突及任务状态。`models.py` 复用 V0.1 的 ToolCall、Reply 和 ToolResult。`registry.py` 从参数模型生成工具定义，统一检查 JSON 对象、字段范围、额外字段与终止工具的独占轮次约束。

## 2. 任务与调用时序

```mermaid
sequenceDiagram
  actor U as 学生
  participant C as CLI
  participant L as 材料库
  participant S as Session
  participant P as 决策器
  participant T as Registry
  participant J as Journal
  U->>C: 课程、实验、自然语言请求
  C->>L: 核实范围并更新索引
  opt 在线模式
    C->>U: 展示服务与材料，等待 SEND
  end
  C->>S: 新建任务或恢复快照
  S->>J: 保存计划与版本清单
  loop 状态允许运行且有预算
    S->>P: 上下文视图及工具描述
    P-->>S: 一个或多个原生函数请求
    loop 保持调用编号和响应配对
      S->>T: 工具名、参数、授权上下文
      opt 文件或检索
        T->>L: 检索或按编号读取
        L-->>T: 片段、来源、哈希
      end
      T-->>S: 结果或可纠正错误
    end
    S->>J: 更新状态、覆盖表、草稿与轨迹
  end
  S-->>U: 完成、等待、失败或达到上限
```

`Runtime.step` 将一次决策和整批调用视为一轮。同批调用按序执行，出现错误仍会回填对应编号。`Session.model_messages` 负责限制消息预算，`Session._finish_step` 统计调用、用量与无进展轮次。相同名称和 JSON 参数第三次出现会终止。连续三轮未推进阶段、证据、要求、冲突或草稿等状态也会停止。HTTP 临时错误按配置重试，认证失败直接返回。重试可能带来额外费用。

在线模式由模型选择下一步。可以先搜索再列清单，也可以从已知文档编号开始。生成前需要核对要求和冲突，校验后才能完成。兼容模式显式启用后只接收单个 JSON 动作，仍须通过同一套工具校验。模型没有系统命令或任意写路径工具。

## 3. RAG 与增量索引

```mermaid
flowchart LR
  P["个人明确规则"] --> W["当前授权集合"]
  C["单门课知识、模板和历史"] --> W
  J["单次实验目录"] --> W
  W --> H{"标识、解析版本和哈希匹配"}
  H -->|是| B["复用已解析片段"]
  H -->|否| A["重新解析并更新 SQLite"]
  A --> B
  B --> K["中文单字、双字和代码词项 BM25"]
  B --> V["可选 Embedding 与余弦排序"]
  K --> F["关键词排序或 RRF 融合"]
  V --> F
  F --> R["Top K 来源片段"]
```

Library 只用本次扫描到的文件构造候选。缓存键包含目录、课程、实验和相对名，内容变更用 SHA-256 判断。配置和解析行为改变时应更新 INDEX_VERSION。SQLite 保存文档和向量缓存，词频在当前进程重建。未挂载的旧缓存不参与检索。向量键另含地址和模型标识。授权向量服务后按批调用 embeddings，按余弦相似度线性扫描当前候选。某个服务不可用时保留 BM25 排名并记录降级原因。

## 4. 证据生命周期

```mermaid
flowchart TD
  A["索引中的片段"] --> B["读取或检索实际返回"]
  B --> C["Workspace.collect 登记稳定编号"]
  C --> D["分析要求及需要的证据类型"]
  C --> E["计算结果或图像分析关联父证据"]
  D --> F["逐条核对与冲突检测"]
  E --> F
  F --> G["带引用的报告草稿"]
  G --> H{"编号、来源、类别可用"}
  H -->|否| I["返回错误并纠正"]
  H -->|是| J{"仍有待解决问题"}
  J -->|是| K["保存部分草稿并提问"]
  J -->|否| L["完成"]
```

编号由文档版本、片段位置和内容派生。同一实验未变更的同一片段可跨运行复用。计算记录保留参数和父证据。视觉描述源类型为 model_inference，单帧不能证明持续行为。历史仅供参考。要求条目记录来源、目标章节、所需类型、已有依据和缺失原因。报告对“本次记录”额外要求逐字引用。自动检查无法证明语义蕴含，需人工核查证据是否支持完整结论。

## 5. 状态与记忆

```mermaid
stateDiagram-v2
  [*] --> initialized
  initialized --> planning
  planning --> running
  running --> running: 读取或修正
  running --> waiting_for_user: 现有进度已保存
  running --> completed: 引用有效且没有待处理要求
  running --> step_limit_reached: 本次轮数耗尽
  running --> failed: 输出异常或循环
  waiting_for_user --> planning: 补充答复或材料
  step_limit_reached --> planning: 显式恢复
  failed --> planning: 人工排查后恢复
  completed --> [*]
```

工作记忆是当前 SessionState。情景记忆由本地 runs 中的任务、答复、revision 快照与轨迹组成。语义记忆来自手动维护的 private/rules、课程资料、YAML 和对应索引。单次用户答复不会自动成为稳定偏好。恢复时仍使用原课程、实验及演示标志，重扫允许目录。若材料或补充说明改变，保留有效原始证据和用户答复，标记已失效引用，重算分析，清除旧会话视图。每个 JSON 或 Markdown 文件独立替换，整个目录没有数据库级事务。请勿同时恢复同一个任务。

## 6. 解析边界和选型

| 格式 | 实际实现 | 限制 |
|---|---|---|
| PDF、DOCX、PPTX | pypdf、python-docx、python-pptx 定位页、段落、标题样式、表格与幻灯片 | 不还原版式，空白或扫描页不运行 OCR |
| 源码、文本、结构化文件 | 行号、函数边界启发式、JSON 与 safe_load | 不运行程序，无完整语法树、编译或跨文件数据流 |
| CSV、XLS、XLSX | csv、xlrd、openpyxl 统计维度和有限数值 | 表头取首行，每表最多 128 列、10 万行及约 60 万单元格，最多 32 表，公式仅读缓存 |
| 图片和内嵌图 | Pillow 取元数据，按需提取 DOCX、PPTX media 成员 | 按媒体成员定位，未映射到所有具体段落或版面，最多登记 12 个图像 |
| MP4、MOV | PyAV 解码至多 8 个关键帧，按需分析 | 无音轨、整段事件或运动判定 |
| 工程和压缩包 | 递归扫描源码，登记 Keil、IOC 和常见容器 | 不自动解压，工程配置语义标为 unsupported |

每个挂载目录最多登记 120 个受支持文件，单文件读取上限 64 MiB，最多 400 个片段。Office 容器限制为 3000 项、声明解压量 48 MiB。错误、部分支持和未支持文件单独显示。解析在进程内执行，不能替代安全沙箱。

当前实现优先选择同步调用、简单本地存储与显式接口。单机少量课程无需额外的队列、向量数据库或编排服务。若材料规模、并发恢复和跨应用工具共享成为实际瓶颈，分别评估专用索引、执行图和 MCP。
