# LabMate V0.3 学习指南

如果你能读懂 Python 类和函数，却第一次接触 Agent，建议先运行一个小实验，再顺着一条证据读代码。下面用两个随项目附带的教学实验贯穿全篇。

- 医学信号处理实验 01 中，程序只画前 500 点，却对 20822 点做 FFT。它适合练习怎样把一句自然语言问题拆成可验证的工具调用。
- 单片机实验 01 中，代码会翻转 LED，材料却缺少现场观察。它适合练习怎样让系统在需要人判断时停下来。

## 准备一次可复现的离线运行

在项目根目录用 PowerShell 执行。示例只复制教学材料，临时目录退出时自动释放。想逐步观察时，可在编辑器里给 `Runtime.step` 和 `Registry.invoke` 打断点。Windows 终端若不能正确传入中文，可将 Python 部分存入 UTF-8 脚本再用 uv 执行。

```powershell
uv sync --locked
$OutputEncoding = [Text.UTF8Encoding]::new($false)
@'
from pathlib import Path
from tempfile import TemporaryDirectory
from shutil import copytree
from labmate.course import courses
from labmate.knowledge import Library
from labmate.session import Session
from labmate.executors import execute

with TemporaryDirectory() as d:
    root = Path(d)
    copytree("examples/v2", root / "examples/v2")
    for cid in ("dsp", "mcu"):
        lib = Library(root, courses()[cid], "01", True)
        request = "核查实验材料并生成报告"
        s = execute(Session(root, lib, request))
        print(cid, s.status, s.current_step, len(s.tool_history))
        for h in s.tool_history:
            print(h.step, h.name, h.result.ok, h.result.error)
            if h.name == "calculate_fft_spacing":
                print(h.arguments, h.result.data["spacing_hz"])
        print(s.pending_question)
        if cid == "mcu":
            # 这句是为测试恢复机制而设定的模拟回答。
            s = execute(Session(root, lib, request, previous=s,
                                answer="我实测板上 LED 每秒亮灭一次。"))
            print(s.status, s.revision)
'@ | uv run --frozen python -
```

本次在隔离目录中实际运行了上述两类任务。默认离线策略下，DSP 共 8 轮、10 次工具调用，得到约 0.0240130631 Hz。单片机首次 8 轮、9 次调用，以等待用户结束。给出合成答复后修订号为 1，状态变为 completed。证据编号与本机路径和文件版本有关，换目录后可能变化。这些结果验证的是规则与工具链，不能用来宣称真实生成模型会做出相同判断。

## 1. 一次用户请求进入系统后发生了什么？

打开 [api/tasks.py](../src/labmate/api/tasks.py)，区分 `create`、`start` 和 `worker`。创建任务时保存“谁在什么范围内要做什么”。启动时检查是否已有执行中的同一任务，在线模式还要核对单次授权。后台线程装载当前课程、实验、材料、记忆与技能，构造 [Session](../src/labmate/session.py)，再交给选定的执行器。

```mermaid
sequenceDiagram
    participant U as 工作台
    participant T as Tasks
    participant S as Session
    participant P as 决策器
    participant R as Registry
    participant J as Journal
    U->>T: 课程、实验、请求和运行选项
    T->>T: 核对范围与授权
    T->>S: 材料库与新建或恢复的任务
    loop 未结束且预算允许
        S->>P: 上下文和可用工具
        P-->>S: 一批带编号的动作
        S->>R: 校验并执行
        R-->>S: 数据或明确错误
        S->>J: 记录步骤和状态
        J-->>U: 发送进度事件
    end
    S-->>T: 完成、追问、失败或达到上限
```

前面的离线脚本直接创建 Session，便于学习核心循环。它跳过工作台的请求鉴权、技能自动选择与界面事件。想看完整路径时，用浏览器新建相同任务，比较两次调用。

## 2. 为什么 Agent 能够自主调用工具？

先看 [Runtime.step](../src/labmate/runtime.py)。它只知道“拿一批动作、尝试执行、保存结果”，没有写入 DSP 实验的八步顺序。每轮 `provider.respond(messages, tools)` 都能看到已知信息和可用工具。在线模型由此提出下一步，真正执行的是注册表里的 Python 函数。

离线 [Rules.respond](../src/labmate/providers/rules.py) 使用显式条件。例如有采样率和 FFT 点数、无参数冲突、尚未计算时才提出计算请求。把采样率改成两份材料互相矛盾时，应该先处理冲突。离线分支稳定、易复现，不能由此推断模型在未知课程上的自主性。

**动手检查**　在 `Runtime.step` 里搜索“FFT”，再到 Rules 和 actions 中搜索同一个词。你会看到通用循环、决策逻辑、执行约束各自所在的位置。

## 3. Function Calling 的底层过程是什么？

以 [actions.py](../src/labmate/actions.py) 中的 `calculate_fft_spacing` 为例。参数类 Calc 扩展 FFT，要求同时提交采样率、点数和至少一条真实来源。注册后，Pydantic 生成 JSON Schema。服务商看到工具名、说明和参数结构，看不到本地函数对象。

1. 服务返回一条带 id、函数名和 arguments 的消息。arguments 在原生协议中是 JSON 字符串，需解析后才能使用。
2. [openai.py](../src/labmate/providers/openai.py) 解析协议，Reply 检查同一批调用的编号不得重复。流式原生调用还需先按 index 拼回完整片段。
3. [Registry.invoke](../src/labmate/registry.py) 检查工具、权限、批次限制与参数。JSON 格式正确仍可能违反业务规则，例如给出并未读取过的证据编号。
4. 计算工具从所引材料重新提取参数，核对无误后计算 500 ÷ 20822。派生事实记录公式输入和父证据。
5. Runtime 为每次调用写回一条 role 为 tool 的消息，并携带相同的 tool_call_id。失败也要配对，否则下一轮可能收到不完整的对话。

DSP 示例第 3 轮同时返回两次 read_evidence 与一次 inspect_code。Session 允许对不同文档的独立读取有限并行，线程只操作各自的临时状态，再按调用顺序合并。模型轮数与工具次数因此可以不同。依赖前一步结果的工具仍要按顺序运行。

## 4. ReAct 与 Plan-and-Execute 怎样选择？

ReAct 在每次观察后决定下一步。找到一张疑似频谱图，就可以先读图例、再决定是否找源码。Plan-and-Execute 把较长工作拆成可检查的子目标，例如先确认 FFT 参数，再计算频率间隔，最后安排结果分析一节。

[planning.py](../src/labmate/planning.py) 的 Goal 保存目标、依赖、材料、建议工具和完成条件。计划策略会额外注册 revise_plan，拒绝引用尚未定义的前置目标、未知文档或不存在的工具。模型可以随证据变化修订计划。计划是上下文中的约束与进度提示，业务条件仍由实际工具核查，不能把模型勾选“已完成”当成证据。

离线对照中 react 每轮读取一项，plan 显式建立计划并调整检索时机。它们用于观察轮数、耗时、步数上限等工程差异。真实模型的推理能力需要另行验证。调试界面只展示决策所产生的可审计动作。

## 5. RAG 的完整工作过程是什么？

RAG 把生成前的材料检索加入任务。举例说，“串口初始化”出现在问题中，课件却只写 USART。先在「知识库实验室」关闭扩写检索，再打开术语扩写，看看候选有没有改变。

[Library](../src/labmate/knowledge.py) 先明确可访问的文件。解析器为文字、表格、代码和图片保留位置。索引将父证据切成检索单元，构造关键词统计或本地向量。查询得到排序后，同一父证据的多个命中合并。工具把最终候选放入当前会话的证据集合，生成草稿时再挑选、验证并引用。

一次检索返回某条课件，并不意味着它理应出现在报告中。打开“已验证草稿的引用”，对照命中列表检查这一步选择。具体算法见 [RAG_PIPELINE.md](RAG_PIPELINE.md)。

## 6. Embedding 和 Reranker 有什么区别？

Embedding 模型把查询和每一段材料分别编码成向量。材料向量可以提前算好并存入 SQLite，以后只需要编码查询并比较余弦相似度。Reranker 把查询与某条候选一起输入模型，得到这对文本的匹配分值。换问题后需要再计算该匹配关系。

[rag/models.py](../src/labmate/rag/models.py) 可以看到这两个接口。前者用 BGE-small-zh-v1.5 的 CLS 向量并归一化，后者用 BGE-reranker-base 逐对打分。只对短名单重排可以控制成本。若相关证据没有进入短名单，重排也无法找回它。

## 7. 为什么混合检索可能更好？

搜索“TIM2 的 PSC”时，准确匹配寄存器名很重要。提问“怎样减慢计数速度”时，课件可能只用“预分频”解释。BM25 和 Dense 对两种表达的敏感度不同。[rag.combine](../src/labmate/rag/__init__.py) 将多个榜单的名次按 1 / (60 + 名次) 累加，避免直接相加不同量纲的分值。

在仓库保存的 24 条查询上，Dense 的 Recall@5 约为 0.917，混合检索为 0.854，混合加重排为 0.875。若目标是把第一条相关结果尽量往前排，混合加重排的 MRR@10 约为 0.812，高于另外三组。两种目标会给出不同选择。请结合所需的返回条数、等待时间和数据规模判断。

## 8. LangGraph 解决了什么问题？

单片机缺少实测时，需要暂停，允许用户稍后返回，甚至在服务重启后继续。[executors.py](../src/labmate/executors.py) 把 Plan、ExecuteTools、VerifyEvidence、AskHuman 四个节点连起来。校验节点根据等待、运行、冲突、无进展或结束选择下一条边。

```mermaid
flowchart LR
    P[Plan] --> E[ExecuteTools] --> V[VerifyEvidence]
    V -->|需要补充| H[AskHuman]
    H -->|用户返回| P
    V -->|需要修订| P
    V -->|继续| E
    V -->|完成或停止| F[结束]
```

AskHuman 调用 interrupt。恢复时检查任务线程和已保存步骤，匹配时通过 Command 恢复。因为恢复可能重新进入节点，用户答复在 Session 初始化期间处理一次，避免在中断节点重复写入。运行 `uv run --frozen pytest -q tests/v3/test_graph.py` 可查看两个执行器与三种策略的恢复测试。

## 9. 自研 Runtime 与 LangGraph 的差异在哪里？

Runtime 负责一轮内的模型通信、调用配对、重复动作检测和结果落盘。NativeExecutor 用 while 循环推进这些轮次，LangGraphExecutor 用图节点推进同一个 Session。换执行器时，注册表、材料白名单和证据校验继续共用。

图检查点只保存修订号、步数和状态，完整材料引用和用户答复由 Journal 管理。恢复时两者都要对得上。图执行增加了 SQLite 读写和状态转换开销。只有简单单轮任务时，原生循环容易调试。有等待、条件路由和恢复需求时，图能把路径显式表达出来。

## 10. MCP、Function Calling、Skills 怎样配合？

|机制|解决的问题|在项目中观察什么|
|---|---|---|
|Function Calling|模型如何说明想调用哪个函数、传什么参数|工具定义、tool_calls、tool_call_id|
|MCP|另一个应用怎样发现并调用本地工具|[mcp_server.py](../src/labmate/mcp_server.py) 的 stdio 服务与 list_tools、call_tool|
|Skills|遇到某类任务应遵守哪些操作经验|[skills.py](../src/labmate/skills.py) 的课程筛选、关键词选择和按需读取|

例如 MCP 客户端看到 inspect_source_code，本地会映射到 inspect_code，继续走同一个 Registry。服务只暴露启动时授权的课程和实验。技能中的工具清单用于建议，不能额外授予文件或网络权限。运行 `uv run --frozen pytest -q tests/mcp` 可以观察独立进程协议往返。

## 11. Memory 和 RAG 分别记住什么？

“以后这门课的代码放到老师指定位置”是操作偏好。“指导书第 3 页规定代码放在结果之后”是一个有出处的要求。前者适合作为待确认的程序性记忆，后者应从文件中检索并引用。若用户只说“这次别改第一部分”，范围应限于当前任务。

[api/memory.py](../src/labmate/api/memory.py) 区分工作进度、历史事件、稳定知识与操作偏好四类。全局、课程、实验、任务是另一套维度。启用记忆后，只有已确认、有效、范围符合且没有未决冲突的记录能够进入召回列表，优先选择范围具体、置信度较高的条目，最多六条。教学演示不读个人记忆。

试着为同一课程、同一主题确认两个内容不同的偏好。检查它们是否被标记冲突，再禁用其中一个。这里采用主题和字符串判断，语义相同但表述不同也可能被标记。

## 12. 怎样控制上下文和 Token 成本？

阅读 [context.compact](../src/labmate/context.py)。原始会话保留在本地，每轮只构造一份要送给模型的视图。先放系统说明、课程配置、任务目标和最新答复，再尝试放入冲突、缺项、锁定证据、记忆与计划。剩余空间优先给最近几批完整的调用和返回。

若最近一次返回特别长，可以只带回证据编号和简要结果，模型需要时重新读取。整批 tool 消息与其 assistant 消息必须保持配对。即使证据被锁定，过长片段也可能因预算不足而未进入视图，所以要检查调试器中的层级数量和实际调用。

字符数和 UTF-8 字节估计只能用于本地限额。服务商如何分词、工具定义占多少 token、有没有命中缓存，仍需看实际 usage。消息预算也无法单独覆盖图像、协议包装与工具 Schema。费用另由 Provider 控制，见第 18 问。

## 13. 如何做到证据可追溯？

从最终句子反向找来源。DSP 的“频率间隔约为 0.024013 Hz”应指向 calculated_result。展开 metadata.parents，找到包含采样率和 FFT 点数的原始记录。继续检查文档编号、哈希、位置和正文。最后打开 `examples/v2/dsp/jobs/01/频谱.m`，逐行对照。

```matlab
plot(xd(1:500));
Y = fft(xd);
```

第一行切片用于显示。第二行传入全长 xd，所以频率间隔分母是 20822。若代码改成 fft(xd(1:500))，原来的计算就需要重新核查。文件变更会改变证据编号，恢复任务还会清理失效记录。依据旧数据得出的派生结果需要重算。

## 14. 如何判断 Agent 是否产生幻觉？

用三层问题审阅一句话。第一层问“编号能否查到”。第二层问“来源类型能否作证”。第三层问“原文是否真的支持整句话”。

例如“LED 正常闪烁”可以引用一段真实代码，但源码只支持程序预期。照片只记录某个时刻。即使两条来源都存在，也没有证实连续亮灭。[draft.validate](../src/labmate/draft.py) 对本次记录要求直接引用符合条件的观察材料，限制单帧推断动态过程，检查计算来源及冲突。新增章节还检查部分带单位数值。

自动检查可能漏掉改写后的夸张说法、错误因果关系和不带单位的错误数字。人工评审应逐句核对“来源支持”和“是否虚构”两个标签，缺少评审时保留未知。工具运行成功也不能替代这一步。

## 15. 如何设计评测集？

先想清楚正确行为。对于缺少实测的任务，正确结果可能是保留已有草稿并追问。若统一要求所有任务都 completed，系统会因诚实地报告缺项而被扣分。

查看 [cases.json](../evals/bench/cases.json) 的每个样本。输入包括任务、所属课程与材料。预期包含状态、必要文件、工具、冲突和部分数值。某些样本还包含修订答复或明确注入的异常。开发集用于查错，验证集用于选方案，留出集用于最后检查。按实验家族划分可减少同一题换数字后跨集合泄漏。扩展时优先添加新的推理难点，例如有两份同名课件但只有一份使用正确采样率。

[bench.score](../src/labmate/bench.py) 将状态、引用、材料、工具、跨课泄漏等检查组合为任务结果。证据召回按必要文件匹配，不能代表每一条语义都已找到。需要配合人工审阅。

## 16. 如何定位 Bad Case？

从最早偏离预期的动作开始。以“频率间隔被写成 1 Hz”为排查练习，这里是故意设定的错误情形。

1. 查看材料列表和切分预览。若代码最后一行未被解析，先修复解析。
2. 查看 search_knowledge、read_evidence 和 inspect_code 的命中内容。若只读了绘图代码，检查查询、分页和步数上限。
3. 查看 calculate_fft_spacing 的入参与父证据。若传入 500 点，检查参数提取和冲突判断。
4. 若工具正确返回约 0.024013 Hz，报告却写成 1 Hz，则检查章节生成、引用类型和导出映射。
5. 把触发条件写入回归测试，再用同一个样本、同一配置重跑，保存新旧差异。

在开发者模式按轮次筛选。任务编号关联整次实验，request_id 区分启动与恢复，tool_call_id 匹配动作和结果。最后一个报错节点可能只是发现问题的地方。

## 17. 如何开展消融实验？

消融就是保留相同的输入、系统设置和评分方法，一次改变一个因素，观察结果。先从可复现的对照开始。

```powershell
uv run --frozen python evals/bench/run.py --provider offline --split dev --limit 6 --axis executor
uv run --frozen python evals/bench/run.py --provider mock --split dev --limit 6 --axis context_mode
```

比较时先核对实际运行的样本 ID 和检索模式，再比较通过率、耗时与失败类型。相同样本应配对分析，不能只比较均值。先预热再交换实验顺序可降低加载缓存的影响。

切换 verifier 只影响评测中的二次检查，正式任务的权限与证据校验一直存在。Mock 会把规则动作编码为原生协议再通过模拟传输返回，因此可以发现解析或传输适配问题。若 Prompt 版本在 Mock 上成绩一样，不能据此判断真实大模型对提示词不敏感。

## 18. 如何衡量一次任务的真实成本？

[MultiProvider.post](../src/labmate/providers/multimodal.py) 为每次请求记录模型、用量和失败状态。把从第一次请求到最后一次校验之间的文本、视觉、向量、评审和重试都考虑进去。若价格单位是每百万 token，基础估算为“输入量乘输入单价，加输出量乘输出单价，再除以一百万”。最终应按服务商实际计费项目与账单复核，尤其是图像、缓存、不同模型和按请求收费的重排。

预算开启时，发送前按请求大小和最大输出预占，收到可用计量后再调整。缺失 usage 时不补造数字。预占是本机约束，不能保证与服务商计费一致。配置价格时需使用相同币种，当前共享单价无法表达复杂阶梯价格。

比较两套方案时，以所有尝试的总费用除以成功任务数，失败请求产生的费用也要计入。若成功数为零或成本未知，保留未知。离线任务可比较平均时延、P95、工具次数和本地推理负载。

## 19. 怎样评价实验报告生成质量？

拿出老师的原始要求逐条核查。建议分别判断任务覆盖、数字与单位、实测来源、说明的逻辑、模板保留与局部修订范围。不要用文笔评分掩盖虚构数据。

以“只修改第四题答案”为例，保存基准版本，再检查目标块与其他段落是否发生变化。[word/render.py](../src/labmate/word/render.py) 会复核任务归属、引用、模板版本和章节映射，比较受保护段落与未指定位置的结构指纹。遇到不应出现的变化时拒绝导出。

结构一致仍可能因为长行、替换字体或大图出现跨页。用 Word 或可兼容的渲染器打开新文件，检查封面、图片说明、表格、公式与分页。教师的主观要求和个人写作风格需要本人最终确认。

## 20. 目前最值得攻克的技术瓶颈是什么？

|观察到的限制|下一步可验证的实验|
|---|---|
|规则与 Mock 能稳定回放，真实模型决策质量仍待验证|获得明确预算后，用少量未参与调试的合成样本，对照模型实际调用、成本和语义支持率|
|检索对照使用短文，真实整套课件更长|加入多页相似课件，按页标注证据，分别测父子检索、扩写和重排|
|OCR 数字置信度阈值未经校准|准备不同清晰度、负号、坐标轴和单位的标注图，统计错误读数与漏报|
|视频只统计整体画面变化|标注 LED 区域和时间戳，比较不同帧率下的漏检，保留无法判断的样本|
|跨文件静态调用依据符号匹配|在有宏和同名函数的工程上建立人工调用图，对照语法分析工具|
|本地 SQLite 和单进程锁适合个人使用|先测试重启与同时编辑，再考虑并发写入、队列和跨进程锁|
|证据类型检查难以判断复杂语义|独立双人逐句标注，报告分歧和一致性，再考虑使用自动评审辅助|

**最后的练习**　把单片机样例中的代码延时改成另一个值，只在临时副本里运行。先预测最合理的结论，再对照轨迹。应当改变的是对程序行为的预期。缺少硬件观察这一事实仍然成立。能解释这个差别，就掌握了项目最重要的设计取舍。
