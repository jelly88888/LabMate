# LabMate V0.2 · 有证据来源的多模态实验助手

用一份实验目录生成可回查的报告草稿。程序会列出教师要求、定位代码与记录、保留冲突，并为缺少的证据提出具体问题。默认在本地执行，支持 Windows 中文路径。仓库中的课程与评测材料均为教学模拟。

[系统架构与流程图](docs/ARCHITECTURE.md) · [学习指南](docs/LEARNING_GUIDE_V0.2.md) · [面试问题](docs/INTERVIEW_GUIDE.md) · [版本差异](docs/VERSION_DIFF.md) · [目录树](docs/project_tree.md) · [离线评测](evals/v2/results.json)

## 首次运行

在 PowerShell 中进入仓库根目录。需要 Python 3.11 及以上和 uv。首次同步下载依赖，离线示例无需密钥。Windows 的 `py main.py` 会切换到本项目的 .venv，推荐使用锁定环境运行。

```powershell
cd D:\Desktop\LabMate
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
