# LabMate-Bench 的题集与评分

从工作台选择 LabMate-Bench，先用离线规则运行三题。点击样本可查看输入、工具轨迹、失败节点与引用位置，逐句标注后保存。失败筛选和分类互相独立。修复后在详情中重新运行，原记录会链接到新批次及回归结果。JSON 包含整批详情，CSV 一行一个样本，后面的汇总列属于该样本所在对照组。

## 数据边界

[题集](../evals/bench/cases.json) 有 105 道手写合成任务，单片机、医学信号处理、数据结构各 35 道。以课程加实验主题为族，整族只进开发集 66、验证集 20 或留出集 19 中的一组。小批次在所选集合内按课程轮转，不是随机抽样。同一族上的重复设计不会横跨集合。简短片段刻意隔离某种异常，不能代表完整真实课件、长报告的分布。留出标签公开，已在本轮整体检查中访问，不应反复对它调参。

每题在不同临时根目录生成文件，课程规则来自项目内置配置。素材包括自动生成的 PNG、三种运动图形短片、含标题与受保护页眉的 DOCX、历史材料、干扰课程和长日志。OCR 错误通过隔离缓存注入低置信度 O/0 混淆，测的是后续证据处理。视频题测关键帧存在且不凭视频元数据补全实测。两类题都不能衡量模型识图准确率。规则和 Mock 只接收用户目标、课程、工具和材料，不接收期望答案。Mock 由规则产生动作，经 HTTPX 的本地传输返回原生调用，再由真实 Runtime 执行。故障题会明确注入断连、错误参数、未登记工具、无效引用。正式任务的 Registry 和权限不变。

## 可复现命令

项目根目录中运行。结果默认仅显示在终端，指定输出时请选用独立路径。下列最后一行从前三个结果提取摘要并更新基线，脚本会逐题校验输入是否和当前题集相同。

```powershell
uv run --frozen python evals/bench/run.py --split all --limit 150 --output .labmate/bench-v3.json
uv run --frozen python evals/bench/run.py --provider mock --split all --limit 12 --output .labmate/mock.json
uv run --frozen python evals/bench/run.py --axis all --limit 3 --output .labmate/ablations.json
uv run --frozen python evals/bench/summarize.py
```

通过 `--executor`、`--strategy`、`--retrieval`、`--prompt-version`、`--memory`、`--no-verifier`、`--context-mode` 控制变量。可用 `--split all --case-id ds-queue-semantics` 单题复测。高级检索需本机安装两款 BGE，权重缺失时实验直接报错，避免把回退的 BM25 记为其他策略。

真实实验只发送题集的合成内容。模型中心需配置地址、密钥、模型和每百万 Token 单价，按所用模型的最高输入、输出单价设置。网页选择 Live LLM 后使用 ReAct 或 Plan，限定样本和总预算，核对合成任务编号后逐批确认。真实评审另选 LLM-as-a-Judge 并配置评审模型。命令行读取环境变量，需同时指定 `--provider live --strategy react --model 模型名 --budget 金额 --limit 数量 --confirm-synthetic-live`，评审另加 `--judge`。故障注入题不发给真实模型。按请求保守预占再依据响应换算，服务商实际计费可能不同，建议同时配置服务商限额。用量包含同批评审，时延只统计执行和复核。线上、人工与模型评审本轮均未运行。

## 计分契约

比例默认微平均，分母为零或没有可靠标签记 null。一次任务缺少完整计费记录时整批费用指标为空，用量同理。前端显示横线。每个计数来自 [bench.py](../src/labmate/bench.py) 的 score、metrics。

|指标|分子与分母，或统计规则|
|---|---|
|Task Success Rate|全部自动检查通过的任务数 / 已运行任务数。检查期望状态、追问、冲突、来源、跨课、必需工具、引用与适用的数值、模板、复核、恢复、媒体及注错行为。缺材料时正确暂停和断连时正确失败都可通过。|
|Requirement Coverage|已完成要求总数 / 抽取要求总数。故意缺材料时也保留在分母，不等于教师要求定位率。|
|Tool Selection Accuracy|各题实际工具名集合与标注集合的交集大小之和 / 并集大小之和。忽略重复次数。|
|Tool Argument Accuracy|未报 invalid_parameters 或 invalid_json 的调用数 / 所有调用数。衡量结构接受度，未登记的工具另由工具选择检查。|
|Evidence Recall|命中必需文件数 / 必需文件总数。按每题去重，排除派生证据。|
|Evidence Precision|命中必需文件数 / 实际读入的不同文件总数。辅助课件也可能拉低该值。|
|Citation Validity|通过来源和类型校验的句子的引用数 / 全部引用数。|
|Citation Semantic Support|人工判为来源支持的句数 / 人工完整标注的句数。评审模型输出单独汇总。|
|Numerical Accuracy|间隔值唯一且相对误差不超过 1e-8 的样本数 / 有频率间隔标注的样本数。|
|Hallucination Rate|人工判为虚构的句子数 / 人工完整标注句数。不能从引用有效率倒算。|
|Clarification Precision|正确追问任务数 / 最终仍在追问的任务数。|
|Clarification Recall|正确追问任务数 / 期望最终追问的任务数。多轮按最后一次结果评。|
|Recovery Success Rate|通过全部检查的可恢复任务 / 含答复、参数错误、未登记工具或错误引用的任务数，不含不可用服务。|
|Cross-course Leakage|发现外课来源或隔离标记的任务数 / 全部任务数。仅部分题带外课干扰。|
|Template Preservation Rate|结构检查通过、页眉相同且包含草稿文本的 DOCX 数 / 模板任务数。无渲染评分。|
|Average Steps|模型决策轮数总和 / 已运行任务数。|
|Average Tool Calls|调用数总和 / 已运行任务数，含失败。|
|Average Latency|准备、检索、执行、保存、模板和额外复核秒数总和 / 已运行任务数。|
|P95 Latency|将上述时延升序排列，取第 ceil(0.95 × 样本数) 个。|
|Token Consumption|全部请求实际返回的 total_tokens 求和，包含本批真实评审。|
|Cost per Successful Task|整批有完整计价依据时，按输入与输出单价计算的费用总和 / 成功任务数。|

## 当前分支的追问计分

核查冲突类型和对应来源组合。通用 model 标签不能替代题目标注的具体冲突，需另行人工判断。追问须指向对应冲突或缺失的材料类型。新记录的 clarification_hit 同时用于精确率和召回率，asked 仍记录是否实际提问。旧记录缺少新字段时仅复现旧统计，不能当成新规则重评。追问关键词检查无法替代人工逐句复核。最新成绩见[修复与回归记录](REVIEW_REGRESSION.md)。

## V0.3.5 历史基线

[可核查的 JSON](../evals/bench/results.json) 中离线通过 102/105，要求完成 62/113，引用结构有效 308/308，追问召回 50/53，恢复 24/24，频率间隔 4/4，模板 3/3，跨课标记命中 0/105。平均 8.51 轮、10.35 次调用、0.671 秒，P95 为 1.140 秒。Mock 为 12/12，仅覆盖各课程的常规和缺项类别。已知限制与具体失败见 [Bad Case](BAD_CASES.md)，控制变量见 [消融实验](ABLATION_STUDY.md)。
