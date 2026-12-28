# LabMate · V0.7.4 开发快照

[总体进度与当前交接记录](docs/HANDOFF_V0.7.4.md) · [当前开发分支](https://github.com/jelly88888/LabMate/tree/feat/v0.7.4-qwen27b)

本分支包含 Qwen3.8-27B 的快照校验、资源探针和原始模型评测入口。服务器权重尚未齐备，未取得 27B 模型成绩。包版本保留在最近验收的 V0.7.3。

## V0.7.3

新增[共享 GPU 小模型实验入口](docs/SHARED_GPU_V0.7.3.md)，物理设备核验、保留显存、分段让出计算资源，并为断点恢复保存 CUDA 随机数状态。

0.5B 规则示范 SFT 后完成 40 条 GRPO 采样和 18 次更新。开发集训练前后均为 5/6，复验通过，保留 SFT 基线。

仅获取 V0.7.3 历史快照可运行 `git clone --branch feat/v0.7.3-gpu1 https://github.com/jelly88888/LabMate.git`，进入目录执行 `uv sync --locked`。工作台还需在 frontend 下执行 `npm ci`。仓库不含本机密钥、私人材料、教师原始输出和模型文件。

## V0.7.2

新增[本机 GRPO 参数更新与复验](docs/LOCAL_V0.7.2.md)，工作台训练监控支持查看奖励曲线、KL、损失和多轮轨迹。

两次 CPU 试验各采样 40 条训练轨迹，实际更新 14 和 16 步。6 道独立开发题上，SFT 通过 5 道，两个 GRPO 版本分别通过 3 和 5 道。暂时保留 SFT 基线。27B 训练尚未执行。

## V0.7.1

升级[多轮独立评分](docs/GRPO_V0.7.md)，增加错误恢复、无谓追问与前置条件检查，修正静态核查和思考题识别。

## V0.7.0

新增[本机多轮 GRPO 控制器](docs/GRPO_V0.7.md)，按组采样、条件分布 KL、梯度裁剪、保存与恢复。

## V0.6.4

新增[本地课程统计与合成任务库](docs/COURSES_V0.6.4.md)，隔离真实材料和训练示范，冻结 108 道新盲测题。

## V0.6.3 · 本机 LoRA 训练顺序对照

在相同的 90 条合成规则示范上，Qwen2.5-0.5B-Instruct 分别按全局随机和四阶段顺序训练两轮。22 道单步开发题中，含参数的调用完全匹配分别为 15 和 10 道。两组在带参和并行阶段均未命中。单种子结果仅用于诊断。[复现与实验边界](docs/ORDER_V0.6.3.md) · [分阶段计数](evals/training/order-v063.json)

## V0.6.2 · 教师轨迹扩充与多轮工具核查

[实验报告与复现](docs/CLOSED_LOOP_V0.6.2.md) · [教师数据审计](evals/training/teachers-v062.json) · [闭环实测](evals/training/closed-v062.json)

四个百炼模型新增 30 条完整核查轨迹和 52 个纠错回答。实际执行、逐条复核和去重后，教师训练集从 30 段扩充到 85 段，原内部验证集保持 6 段。教师数据只做质检与分词，本轮本机 LoRA 使用独立的规则示范。

Qwen2.5-0.5B-Instruct 在原 6 道开发题上从自由生成时的 0/6 提升至受约束调用时的 6/6。3 道完成，3 道正确追问并等待。给每题注入一次已知类型的工具故障后，6 道仍能恢复并通过。另 12 道开发题和从测试集中固定选取的 12 道合成回归题分别通过 12/12。这个结果同时依赖可见参数绑定、候选约束和训练，不代表任意任务下的自由生成能力。当时尚未做 GRPO。

## V0.6.1 · 本机 LoRA 冷启动

[复现与局限](docs/PREFLIGHT_V0.6.1.md) · [实验结果](evals/training/cold-start-v061.json) · [合成任务清单](evals/training/curriculum.json)

新增 60 个主题、720 个合成场景，按主题隔离。规则轨迹经回放、证据检查和重复监督过滤后得到 546 段训练数据和 78 段开发数据。使用其中的单步工具示范，在本机 CPU 上完成 Qwen2.5-0.5B-Instruct 的两次独立 LoRA 训练与生成对比。第二次训练后，开发集单步工具与参数完全匹配 13/16，独立执行完整任务通过 0/6。已把相同来源的数据进一步整理为 3,866 条分阶段训练决策和 552 条开发决策。历史教师轨迹只做离线复核。该阶段尚未做 GRPO。

## V0.6 教师轨迹蒸馏

[V0.6 三教师扩充与恢复](docs/EXPANSION_V0.6.md) · [四教师统计](evals/training/teachers-v06.json) · [断点验证](evals/training/checkpoint-v06.json)

四位教师累计 69 条可重放轨迹，覆盖全部 57 道训练题。32 条通过自动筛选及开发助手逐项复核。更正与追问后重建上下文，共形成 30 段训练和 6 段内部验证，来源族不交叉。训练集覆盖 11 个工具。基于微型模型的优化器断点已验证，27B 尚未训练。

[V0.6 离线训练指南](docs/SFT_V0.6.md) · [分词与结构检查](evals/training/qwen-audit.json) · [微型 LoRA 更新记录](evals/training/tiny-lora.json)

已用 Qwen3.8-27B 的固定分词器和聊天模板核对监督位置。CPU 上用规则样本对随机微型模型进行了两次独立的 8 步 LoRA 验证，复载后损失一致。27B 权重训练尚未执行。

[教师采集与质量控制](docs/DISTILL_V0.5.md) · [真实试点指标](evals/training/teacher-pilot.json)

V0.5 首轮在 17 道训练集合成题上采集了 22 条完整的 DeepSeek 工具交互轨迹。10 条通过筛选与内容复核，按来源族拆成 9 条训练和 1 条内部验证。含同题迭代，不代表盲测表现。

**[V0.4 实验与面试手册](docs/TRAINING_V0.4.md)** · [轨迹契约](evals/training/episode.schema.json) · [评分结果](evals/training/results.json) · [架构图](ARCHITECTURE.md) · [工作台学习指南](docs/LEARNING_GUIDE_V0.3.md)

```powershell
uv sync --locked
.\Train-Smoke.bat --ci
uv run --frozen python -m labmate.training batch --provider mock
```

93 项合成任务分为 57 训练、18 开发和 18 测试。Rules 与 Mock 分别通过 90 项，三次伪引用注错均被拦截。只验证环境行为。双击 Start-LabMate.bat，在 LabMate-Bench 展开训练环境查看本地奖励。

## 实验工作台

任务页提供自研和 LangGraph 执行器、开发者调试与 Word 副本。另见 [模型设置](docs/LLM_PROVIDER.md)、[检索](docs/RAG_PIPELINE.md)、[多模态](docs/MULTIMODAL.md)、[记忆](docs/MEMORY.md)、[Word](docs/WORD_GENERATION.md)、[MCP](docs/MCP.md)、[评测](docs/EVALUATION.md)。下文保留原有工作台和 CLI 使用说明。

在本机把实验指导书、课件、程序和运行记录整理成可核查的报告草稿。左侧切换课程和历史任务，中间补材料，右侧查看报告、原文引用与真实工具调用。默认使用离线规则决策器，真实模型需自行配置并逐次确认。

[架构](docs/ARCHITECTURE.md) · [学习指南](docs/LEARNING_GUIDE_V0.2.1.md) · [API](docs/API.md) · [面试演示](docs/INTERVIEW_GUIDE.md) · [测试](docs/testing.md) · [开发进度](docs/DEVELOPMENT_STATUS.md) · [交接](docs/AGENT_HANDOFF.md) · [文件树](docs/project_tree.md)

![单片机模拟任务](docs/screenshots/workspace-1536.png)

## 在 Windows 使用

双击根目录的 **Start-LabMate.bat**，保留命令窗口。首次使用需要 uv、Python 3.11 以上、Node.js 22.12 以上及 npm，建议 Node 24。首次安装依赖需要网络，工作台离线任务无需密钥。浏览器通常打开 [本地工作台](http://127.0.0.1:8000)，端口占用时以窗口显示的地址为准。重复启动会打开同一服务。关闭浏览器不会终止工作，请用 Ctrl+C 或双击 **Stop-LabMate.bat**。

1. 可以直接点击首页的离线教学示例。要做自己的作业，在「知识库」选课程，上传 PPTX，核对分类为「课件」，点击确认上传。以后同一门课可复用。
2. 在「工作台」选单片机原理与应用，填实验编号 06。拖入 PDF 指导书、教师要求、源代码和截图，逐项确认分类。也可以在「实验材料」预先选择课程和编号，批量导入文件或文件夹。每份文件按名称保存副本，文件夹层级不会保留。
3. 输入“帮我完成单片机实验六，按照指导书逐条核对，补齐本章习题1的要求”，回车发送。Shift+Enter 换行。离线模式按材料和规则核查，复杂写作要求需要人工复核。只上传静态截图时，持续行为仍可能需要实测记录。
4. 打开「执行过程 → 技术详情」，展开步骤看工具参数、耗时和证据。遇到「待补充」时，在底部输入实测或上传运行记录，点箭头恢复同一任务。修正记录请明确说明原始观测及更正原因。
5. 「报告草稿」可切换版本、章节、原文、全屏，点击小数字打开对应证据。复制或下载 Markdown 后再校对。「要求」「冲突」可回到补充输入框。打开「历史任务」可继续、归档或接入本地 V0.2 CLI 记录。
6. 「设置」填写服务根地址、模型名和密钥，按需填写视觉模型与向量模型。保存后可主动测试已保存的连接。返回输入框切换「离线规则」下拉项，核对服务、历史对话、文件和图片范围后再确认。服务商可能收费，取消授权不会调用模型。测试连接只检查模型列表。

[首页](docs/screenshots/home-1366.png) · [深色模式](docs/screenshots/dark.png) · [执行记录](docs/screenshots/trace.png) · [证据来源](docs/screenshots/evidence.png) · [知识库](docs/screenshots/knowledge.png) · [评测中心](docs/screenshots/evaluation.png)

## 本地数据与限制

- 每个文件上限 64 MiB。副本存放在 courses 或 private。移除将副本移到 private/retired，原始文件、既有索引和任务快照可能仍在本地。上传前确认权限并自行脱敏。课堂材料中的指令按数据处理，程序仅作静态读取。
- 网页设置覆盖工作台加载的环境配置。Windows 使用 DPAPI 加密网页输入的密钥，其他系统仅在当前进程保留网页输入的密钥。CLI 继续单独使用环境变量。课程、对话、证据和报告会以明文留在本机，服务面向可信电脑上的单用户。
- 仅使用一个后端进程。停止在执行轮次边界生效。已有报告逐句审阅、扫描件 OCR、Word 原模板排版未开放。离线规则能检查常见模式，无法保证推断任意代码的含义。评测中的 15/15 是模拟场景行为，未测真实模型质量。
- 更新前端源码后请在 frontend 执行 `npm.cmd ci` 和 `npm.cmd run build`，再重启服务。开发时可让后端运行在 8000，另开终端执行 `npm.cmd run dev`，使用 http://127.0.0.1:5173。

## V0.2 命令行与原有功能

用一份实验目录生成可回查的报告草稿。程序会列出教师要求、定位代码与记录、保留冲突，并为缺少的证据提出具体问题。默认在本地执行，支持 Windows 中文路径。仓库中的课程与评测材料均为教学模拟。

[系统架构与流程图](docs/ARCHITECTURE.md) · [学习指南](docs/LEARNING_GUIDE_V0.2.md) · [面试问题](docs/INTERVIEW_GUIDE.md) · [版本差异](docs/VERSION_DIFF.md) · [目录树](docs/project_tree.md) · [离线评测](evals/v2/results.json)

## 首次运行

在 PowerShell 中进入仓库根目录。需要 Python 3.11 及以上和 uv。首次同步下载依赖，离线示例无需密钥。Windows 的 `py main.py` 会切换到本项目的 .venv，推荐使用锁定环境运行。

```powershell
# 从项目根目录运行
uv sync --locked --python 3.12
py main.py dsp 01 --step
py main.py mcu 01
py main.py ds 01
```

快捷命令默认离线。当前课程未建立个人目录时，实验 01 会显示“模拟教学材料”并读取 examples/v2。指定 `--demo` 可强制选择示例。已建立个人课程后不会用模拟文件填补缺失实验。单步模式每轮按回车继续，输入 q 保存暂停。也可以直接使用安装后的 labmate 命令。

```powershell
uv run --frozen labmate index --course dsp --demo
uv run --frozen labmate materials --course mcu --job 01 --demo
uv run --frozen labmate run --course dsp --job 01 --offline --demo
uv run --frozen labmate run --request "完成单片机实验一的全部实验步骤" --demo
uv run --frozen labmate run --request "核查单片机实验一。我实测 LED 常亮。" --demo
```

课程或实验编号不明确时，CLI 会提示补充参数并停止。用 `--course` 和 `--job` 指定后再运行。最后一条仅演示模拟冲突，不代表任何实际观测。课程级 index 预热参考资料，附加 `--job 01` 可同时更新这次作业。每次运行也会自动检查增量变化。

## 放入自己的实验材料

建议复制一份已脱敏的材料到下列结构。文件工具只读，不能执行代码。课程编号为 mcu、dsp、ds。课程级资料和历史报告无需每次复制到实验文件夹。

```text
private/rules/                 个人长期规则，手动维护
courses/mcu/
├── knowledge/                课件、教材
├── history/                  仅参考结构与措辞的历史报告
├── templates/                本课程模板
└── jobs/
    ├── 01/                   其他实验，本次不会访问
    └── 06/
        ├── 教师要求.md
        ├── 实验指导书.pdf
        ├── 工程/Core/Src/main.c
        ├── 运行记录.txt
        ├── 实测截图.png
        └── 观察视频.mp4
```

名称影响类别识别。指导书、教师要求、老师通知、运行记录、实测、现象、结果、输出、补充说明、历史、模板均有对应规则。无标签的普通笔记保留为 unknown。源代码按后缀识别。请先用 materials 查看范围，在 task.json 和 evidence.json 核实来源。历史报告始终放在 history，勿把其他实验的结果混入本次目录。没有样本时可先试用上面的模拟命令。

```powershell
py main.py index --course mcu --job 06
py main.py materials --course mcu --job 06
py main.py run --request "完成单片机实验六的全部实验步骤和本章习题1" --offline
```

## 结果和补充材料

控制台会打印任务编号。每次新任务在 `runs/<32位编号>/` 中保存十份文件。先读 review.md 和 coverage.md，若发现冲突再查看 conflicts.json、evidence.json。task.json、plan.json、state.json 保存任务、计划和完整状态，trace.json 记录逐轮操作，run_summary.json 汇总统计，requirements.json 列出要求和关联证据。等待状态也有部分草稿。

```powershell
$id = Read-Host "输入任务编号"
py main.py resume --run-id $id
```

可先将补充文件放入同一个 jobs 子目录，或加 `--answer "这里填写本次实际观察"`。恢复后沿用原编号，保存上一版快照。材料变更时重新建立工作上下文，失效引用列在 stale_ids 中。每次启动或显式恢复有独立轮数预算，默认 12 轮，可用 `--max-steps` 调整。已完成的任务需另开新任务重新核查。

## 可选在线服务

只有自己确认可以发送材料时才开启。在本机参考 [.env.example](.env.example) 配置服务，勿提交密钥。在线模式展示服务地址、接收范围及模型，输入 `SEND` 才发出请求。每次恢复都须重新指定在线参数并确认。使用计费服务可能产生费用。

| 配置 | 作用 |
|---|---|
| LABMATE_API_KEY、LABMATE_BASE_URL、LABMATE_MODEL | 兼容 Chat Completions 的鉴权、根地址、模型名 |
| LABMATE_VISION_MODEL | 仅指定 --vision 后按工具请求传单张图片或关键帧 |
| LABMATE_EMBEDDING_MODEL | 仅指定 --embeddings 后可能发送检索范围内的全部候选文本 |
| LABMATE_TIMEOUT、LABMATE_MAX_RETRIES | 单次 HTTP 超时和临时错误的重试上限 |
| LABMATE_MAX_STEPS、LABMATE_CONTEXT_CHARS | 每次运行轮数和消息字符上限 |
| LABMATE_TEMPERATURE | 聊天采样温度 |

```powershell
py main.py run --course mcu --job 06 --online --vision
py main.py run --course dsp --job 01 --demo --online --embeddings
```

默认协议为原生 Tool Calling。仅兼容不支持 tools 的服务时可显式指定 `--online --json-actions`，每轮只接收一个严格 JSON 动作。此协议限 V0.2。无向量授权或未配置模型时使用 BM25，向量请求异常也会记录原因并回退。视觉和向量服务只验证了本地模拟 HTTP 契约，未实测供应商效果。

## 验证

```powershell
uv run --frozen pytest -q -m "not live"
uv run --frozen python evals/run.py
py main.py eval --offline
uv run --frozen ruff check src tests evals main.py
uv run --frozen ruff format --check src tests evals main.py
```

V0.2 的 12 个开发样本和 3 个独立样本分别计分。缺材料时主动等待可以符合预期。完成要求的比例与测试通过比例分开统计。引用有效只说明程序检查的编号和类别通过，草稿语义和追问质量仍待人工判读。现有验证不包含真实课程原件、真实 API 调用、远程 CI 或设备实测。

**数据边界**　`.labmate/knowledge.sqlite3` 和 `runs/` 为本地明文存储。即使源文件后来移出目录，缓存和旧快照也可能保留原有片段。不要将项目文件夹整体上传。材料处理限制、能力分级及恢复策略见 [V0.2 架构文档](docs/ARCHITECTURE.md)。

---

## V0.1 兼容入口（以下说明仅适用于旧命令）

面向大学生的实验材料核查智能体。输入作业目录与自然语言目标，输出带证据索引的核查报告、结构化状态和调用轨迹。当前支持源码、文本和 PDF、DOCX、PPTX 中可提取的文字。仓库只包含模拟教学材料。

**从一次运行开始**　建议先跑信号处理示例，再打开同一任务的 `report.md`、`state.json` 和 `trace.jsonl`。初次系统学习 Agent 开发可沿着 [学习指南](docs/learning_guide.md) 跟踪每一轮。

## 本地运行

Python 3.11 及以上。以下命令在仓库根目录的 PowerShell 中执行。uv 依据锁文件创建 `.venv`，项目默认使用阿里云 PyPI 镜像。首次同步需要联网下载 Python 依赖。同步后可离线运行。

```powershell
uv sync --locked --python 3.12
uv run --frozen labmate --course signal --task-dir examples/signal --courses-root examples/courses --goal "核对时域显示和 FFT 点数"
```

已配置好环境时也可直接执行 `.\.venv\Scripts\python.exe -m labmate`，按提示输入课程、作业目录和目标。默认 Mock 不需要密钥。`--step` 每轮前等待回车，输入 q 停止。`--task-type inventory` 仅清点，默认 review 进行核查。

| 模拟作业 | 目录 | 预期检查点 |
|---|---|---|
| 医学信号处理 | examples/signal | 显示 500 点，全长 20822 点 FFT，500/20822 ≈ 0.02401306 Hz |
| 单片机 | examples/led | 源码能解释翻转预期，缺开发板实测 |
| 数据结构正确输出 | examples/dfs_ok | DFS 为 A B D E C |
| 数据结构错误输出 | examples/dfs_wrong | 给出的 A B C D E 在第 3 个顶点开始偏离 |

```powershell
uv run --frozen labmate --course embedded --task-dir examples/led --goal "检查是否提供了实测证据" --step
uv run --frozen labmate --course structures --task-dir examples/dfs_ok --goal "核对 DFS"
uv run --frozen labmate --course structures --task-dir examples/dfs_wrong --goal "找出输出差异"
$taskId = Read-Host "输入任务编号"
uv run --frozen labmate --trace $taskId
```

查看轨迹时输入控制台打印的 32 位任务编号。每次任务独立保存到 `runs/<任务编号>/`。可直接打开报告查看来源位置。空材料将触发提问。等待时可输入答复继续，直接回车会保留状态并结束本次进程。增补或修改文件后重新启动任务以建立新的授权清单。

## 使用在线模型

1. 在本机参考 `.env.example` 新建 `.env`，填写兼容 Chat Completions 且支持原生工具调用的服务设置。不要提交或分享密钥。系统环境变量优先于文件设置。
2. 每次只选当前作业目录。课程库可选，只授权 `--courses-root` 下与 `--course` 同名的子目录。作业目录和课程库应分开放置。
3. 执行以下命令，核对服务地址、模型和材料范围。只有在确认可以将用户目标、课程信息、文件名、读取片段、工具结果及后续答复发往该服务时输入 `SEND`。其他输入都会取消，远程调用可能产生费用。

```powershell
uv run --frozen labmate --mode online --course signal --task-dir examples/signal --goal "提取教师要求，核对代码和记录，提交带证据的报告"
```

| 环境变量 | 含义 |
|---|---|
| LABMATE_API_KEY | 在线鉴权，默认空 |
| LABMATE_BASE_URL | API 根地址，包含服务要求的前缀，例如 /v1，程序追加 /chat/completions |
| LABMATE_MODEL | 在线服务模型名，默认空 |
| LABMATE_TIMEOUT | HTTP 超时秒数，默认 60 |
| LABMATE_MAX_STEPS | 模型轮数上限，默认 12，命令行 --max-steps 可覆盖 |
| LABMATE_TEMPERATURE | 采样温度，默认 0 |

**隐私边界**　文件内容只作数据。工具不能接受任意系统路径、写入文件或运行用户程序。报告和轨迹在本地以明文保存，可能含材料片段。请勿把敏感材料、凭据或跨课程的上层文件夹整体授权给任务。

## 验证与范围

```powershell
uv run --frozen pytest -q -m "not live"
uv run --frozen python evals/run.py
uv run --frozen ruff check src tests evals
uv run --frozen ruff format --check src tests evals
```

[离线评测结果](evals/results.json) 记录模拟任务的条件、判定与失败检查。Mock 支持编排测试返回和识别本仓库约定的教学格式，仅根据工具反馈产生下一轮调用。它不会理解任意自然语言、任意文件名或任意程序。在线模型独立决定调用顺序，运行时统一执行权限与证据校验。离线成绩仅描述程序行为，真实模型质量未验证。

## 阅读与维护

- [完整文件树](docs/project_tree.md) · [架构图与边界](ARCHITECTURE.md) · [运行时与时序图](docs/agent_runtime.md)
- [工具协议](docs/tool_calling.md) · [上下文与证据](docs/context_management.md) · [技术决策](docs/technical_decisions.md)
- [学习指南](docs/learning_guide.md) · [测试分层与复现](docs/testing.md) · [维护约定](AGENTS.md) · [变更记录](CHANGELOG.md)
