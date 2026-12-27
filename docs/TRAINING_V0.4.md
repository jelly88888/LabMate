# LabMate V0.4 实验手册

## 百炼教师试跑

主教师 deepseek-v4.1-flash-1214，辅助对照 qwen4-max。kimi-k3.1-pro 和 deepseek-v4.1-flash-1017 仅作候选，不自动切换。使用北京兼容端点，关闭思考模式和自动重试。该专用入口只接受 train 合成题，默认预览。

```powershell
uv run --frozen python -m labmate.training.bailian
uv run --frozen python -m labmate.training.bailian --confirm-free-only
uv run --frozen python -m labmate.training.bailian --role secondary --confirm-free-only
```

后两条会真实发送固定合成题与工具反馈。请先在百炼确认对应模型的可用余额和「免费额度用完即停」，再在本机终端隐藏输入新密钥，或使用当前进程 DASHSCOPE_API_KEY。不要把密钥直接写进命令。单次默认预留上限 10 万 Token，可用 --tokens 下调；每个模型本入口累计上限 100 万。失败和无 usage 时保留预占。预估与实际计费可能不同，本地账本 .labmate/teacher_usage.sqlite3 不含其他端调用，也无法核验账号免费额度、授权范围和到期日。正式用于蒸馏前须核实阿里云服务与对应模型的输出训练许可。

本轮的交付单位是可重放的工具交互。没有训练权重，也没有外发课程材料。首次执行 uv sync --locked 安装依赖。Windows 双击 Train-Smoke.bat 可在已安装环境中离线完成检查、DSP13 更正和四路组采样。下列命令均在仓库根目录执行。

```powershell
uv run --frozen python -m labmate.training check
uv run --frozen python -m labmate.training list --split test
uv run --frozen python -m labmate.training run --task dsp13-dispute
uv run --frozen python -m labmate.training run --task dsp13-corrected --seed 401
uv run --frozen python -m labmate.training group --task mcu-led-normal
uv run --frozen python -m labmate.training batch --workers 5
uv run --frozen python -m labmate.training batch --workers 5 --provider mock
$record = (Get-ChildItem .labmate/training/*/episodes.jsonl | Sort-Object LastWriteTime -Descending | Select-Object -First 1).FullName
uv run --frozen python -m labmate.training replay --input $record
uv run --frozen python -m labmate.training export --input $record
uv run --frozen pytest -q tests/training
```

每次写入新目录。可把 $record 指向命令实际打印的文件。工作台「LabMate-Bench」展开「训练环境」可看最近 250 条摘要和奖励，完整 JSONL 只在本机保存。不要上传此目录。

## 交互协议

```python
from labmate.training.env import Environment
with Environment(max_steps=24) as env:
    obs, info = env.reset("dsp-fft-normal", seed=401)
    obs, reward, terminated, truncated, info = env.step(
        {"name": "list_materials", "arguments": {}}
    )
    state = env.snapshot()
    env.restore(state)
```

step 支持单个动作或同轮列表。每个动作包含可选 id、name、arguments 字典或 JSON 字符串。错误参数进入同一个注册表，非法信封记录 invalid_action。运行时配对每个 tool_call_id，单次最多 32 项。策略只接收 observation 中的 messages 和 tools，调用方不得把 info 或奖励明细拼进模型输入。Rules 是受信任的白盒对照，能读取内部业务状态，Mock 用同一规则构造 HTTP 原生调用。真实 teacher/student 仅消费可见消息。模型不可执行任意代码。隔离依靠临时文件、独立索引和受限工具，不能安全运行不受信任的 Python 插件。

每轮奖励是**当前状态的绝对分数**。比较整条轨迹只取末轮，逐轮相加会鼓励拖延。到轮数上限或超时标 truncated。超时在工具返回时判定，网络另有超时和重试。环境关闭后通过动作重放恢复，不复用原 SQLite。固定种子控制并行读动作排列，外部模型采样不保证确定性。实际执行时限、网络错误不可强制复现，回放核对已执行的部分。

## 数据与验收

[清单](../evals/training/manifest.json) 使用种子 401。课程分布为 MCU 30、DSP 31、数据结构 32，共 59 个来源族。可见材料、预设回复、独立标准分别存放在 visible.json、responses.json、oracle.json。只把可见文件复制到每条轨迹的临时目录。恢复时只追加预设答复或替换合成记录。generate 从固定 Bench 源和特制任务重建四个文件，check 验证生成内容、族分割和完全相同的材料哈希。按实验主题绑定同源变体，包括同一 FFT 的不同图窗与补零。通用报告格式和提示模板跨题共享。尚未做嵌入相似度审计。题库来自此前公开的合成回归题，测试集只在本版本训练划分中隔离，不能作为未见分布的独立盲评。

[实测结果](../evals/training/results.json) 为单机五线程的两批运行。Rules 和 Mock 各 90/93，训练 56/57、开发 18/18、测试 16/18。正确等待也是任务成功。46 个预期等待的终态均提出相关问题，16 个带追加或补充的任务均正确收尾。三条注错轨迹即使最终通过业务校验，仍因曾提交不存在的证据而记零。引用结构有效率为最终草稿逐句合格比例的宏平均，不能推论语义完全可信。整体要求完成率 54.12%，缺资料的任务仍保留未完成项。工具选择按成功工具集与预期集合的交并比，参数准确度采用工具调用成功比例，包含注错。违规率只衡量显式证据违规，不等价于人工幻觉率。真实延迟和费用需单独测量。

### 奖励核查与面试演示

R1 默认使用 0.40 任务、0.30 证据、0.15 工具、0.15 效率。通过 Environment(weights=...) 传入同名非负权重 task、evidence、tool、efficiency，按总和归一，单项可设为零。任务成功需终态、必要文件、工具顺序、冲突与数值、引用和完成情况同时满足，等待还要保留部分草稿并提出相关问题。中间任务分为已完成要求比例的 35%。证据分为文件召回乘有效句比例，工具分为选择交并比乘成功率。仅通过任务可得效率分，按必要工具数乘版本数与实际调用数的比值计算，最高 1。

每次失败扣 0.07，重复扣 0.04，无谓追问扣 0.10，错误终态扣 0.20，证据违规扣 0.60。最终截断到非负数。中间最多 0.49，错误终态最多 0.24，证据违规、错误关键频率间隔、超时或预算截断得零。校验基于结构、来源、关键词和特定算式，不覆盖任意自然语言推理或所有算法。局部修改任务检查修订意图，具体 DOCX 不变区域另由 Word 测试验证。

面试可展示三条轨迹。DSP13 正常读取材料后第 3 轮只有 0.066667，完成后为 0.985。显示前 500 点，FFT 用 20822 点，500 / 20822 约 0.02401306 Hz。看到记录写 32768 时应先问是否补零，等待得 0.985。收到替换记录后旧引用失效，第 16 轮以 1 分完成。递归题中先用伪引用，最终工具成功仍得零。这说明“工具运行正常”和“答案有证据”需要分别测试。

## 轨迹契约及后训练边界

[JSON Schema](../evals/training/episode.schema.json) 对应 Pydantic Episode。每行保存身份、来源族、数据摘要、版本、种子、预算、工具定义、初始可见输入、原生动作及完整工具消息、状态、回复、证据、耗时、分数、错误、计量和 SHA-256。回放重新执行每一轮，核对消息、证据、评分和终态。摘要用于检测意外改动，不能证明外部提交者身份。禁止导入未知来源的训练数据。

导出仅考虑训练集，先重放，再排除未通过、低于 0.9、含错误或被截断者。按提供方、任务和动作序列去重。offline 只供格式验证，teacher 是待人工抽检的教师候选，hard 是训练难例，excluded 保留排除记录。loss_mask 为消息级 0/1，只有助手函数调用计入，后续须用实际 tokenizer 展开到 token 并复核边界。多轮恢复的原始输入保存在 next_input，导出使用连续对话。K=4 分别分配临时目录，优势为奖励减组均值再除以总体标准差，零方差返回全零。本次 MCU 四路结果一致，无法提供学习信号。

|阶段|开始前需要核实|验收条件|
|---|---|---|
|V0.5 教师蒸馏|授权合成输入、服务条款、具体教师模型与 revision、兼容地址、密钥、每百万输入输出单价、总额和请求数。调用 CLI 单题或单组需额外明确授权标记|检查原生协议与上下文窗口，留出测试集，抽检支持性、追问质量、拒绝率和分布|
|V0.6 LoRA / QLoRA|模型卡、许可证、固定快照、GPU 显存、序列长度、注意力与量化兼容性|先做极小批次显存和过拟合检查，报告助手 token 数和验证损失|
|V0.7 多轮 GRPO|策略与参考模型预算、工具超时、组内多样性、KL 与奖励作弊|记录有效组比例、优势分布、显存及参数更新前后独立评测|
|V0.8 对照|统一预算、提示、工具和新盲测题|基座、SFT、GRPO 多种子及逐项奖励消融，独立人工复核|

[目标模型卡](https://huggingface.co/Qwen/Qwen3.8-27B) 与 [仓库元数据](https://huggingface.co/api/models/Qwen/Qwen3.8-27B) 核对得到 Qwen/Qwen3.8-27B、revision 37561816e66b5b9153b1b64c10968c18c1e6f4a0、apache-2.0。仅记录检查时的远端标识，未下载权重。按 27B 名义规模，BF16 原始参数约 54 GB，4 bit 约 13.5 GB，均未计激活、缓存和训练开销。本机识别 AMD Radeon 780M，未找到 nvidia-smi，未验证 CUDA 或远程 GPU。
