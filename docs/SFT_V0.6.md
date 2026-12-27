# V0.6 开发版 · 从多轮工具调用到 LoRA 更新

当前 dev2 数据划分、完整统计和可恢复训练见 [三教师扩充记录](EXPANSION_V0.6.md)。以下保留 dev1 的试点记录。

本机交付包括真实教师数据的分词审计、目标架构空权重检查、CPU 微型模型更新及适配器复载。没有下载 27B 权重，没有用教师轨迹训练任何模型，也没有租用 GPU。正式 QLoRA 尚未实机验证。

## 离线复现

在仓库根目录运行。训练依赖使用独立的 Python 3.12 环境，以免改变工作台依赖。全新机器安装需要网络，首次分词需在第一次 verify 或 smoke 前获取分词资产。使用本机已有环境可以直接从生成数据开始。

```powershell
uv sync --locked
uv venv .labmate/sft-env --python 3.12
$python = ".labmate/sft-env/Scripts/python.exe"
uv pip install --python $python --default-index https://pypi.org/simple -r posttrain/cpu-win-py312.txt
$fixture = uv run --frozen python -m posttrain.fixtures
& $python -m posttrain.run smoke --data $fixture --fetch-tokenizer
& $python -m posttrain.verify --data $fixture
```

首次运行的 --fetch-tokenizer 只获取固定版本的 config.json、tokenizer.json、tokenizer_config.json 和 chat_template.jinja，逐个校验 SHA-256。缓存齐全后省略它。不要重新创建已有的训练环境。规则样本包含正常、追问与用户更正，4 条轨迹切成 5 段，4 段训练、1 段验证。种子 601，随机单层 Qwen3_5ForCausalLM，隐藏层 32，2 个注意力头，使用紧凑词表映射，训练前冻结基础参数。LoRA 秩 8、缩放参数 16、AdamW、学习率 0.01、每步一段，共 8 步。验证族不进入反向传播。这里检查更新和保存链路，模型不能当作学会任务的学生，也不能将此适配器加载到 27B 上。

## 真实教师样本审计

```powershell
$python = ".labmate/sft-env/Scripts/python.exe"
& $python -m posttrain.run audit --data .labmate/distill/pilot
```

pilot 仅在本机。其他机器可换成同版本 distill 输出目录。必须先有审核通过的教师数据和独立验证族。校验 manifest 文件摘要、审核索引、数据来源和分组，禁止将 hard、offline、candidate 或缺失审核的行作为正式输入。只消费受控本机导出目录。哈希不验证数据发布者身份。

固定 [Qwen3.8-27B 模型卡](https://huggingface.co/Qwen/Qwen3.8-27B/tree/37561816e66b5b9153b1b64c10968c18c1e6f4a0) 的配置与模板。该版本配置声明 Qwen3_5ForConditionalGeneration。采用原生 generation 区间，将 JSON 字符串参数解析成字典交给模板。监督只覆盖助手工具调用及结束符，空思考前缀、用户、系统、工具反馈和历史重建前缀均置 -100。按照每个助手动作逐一校验名称与边界。超长样本直接报错，避免静默截断造成回执丢失。此次上下文上限 12288，最长 8109。9 个训练样本中 65555 个 Token 只有 4547 个需要监督，1 个验证样本有 6370 个 Token，其中 480 个监督目标。

在 meta 设备按真实模型配置构造空架构并注入 PEFT。选择语言层完整注意力的 Q/K/V/O 和 MLP 的 gate/up/down 投影，不训练视觉编码器与线性注意力专属投影。共找到 256 个目标，39845888 个适配器参数。检查只验证模块匹配和参数形状，不会读取基础权重或执行模型推理。目标模型按 [官方分片元数据](https://huggingface.co/api/models/Qwen/Qwen3.8-27B/revision/37561816e66b5b9153b1b64c10968c18c1e6f4a0?blobs=true) 固定 18 个 SHA-256。

## 实际损失计算与排障

词表约 25 万，完整投影会产生大量无监督位置的 logits。run.loss 选出 labels 不等于 -100 的位置 t，只计算 t-1 位置的输出分布，再与 t 位置的标签算交叉熵。verify 用同一微型模型比较完整投影与稀疏投影，绝对误差约 2.4e-7，同时核对 50 个规则工具调用。评估按监督 Token 数加权。若 loss 为 NaN 或 LoRA B 未变化则不签发成功报告。每次输出到 .labmate/sft 的新目录，包含 metrics.json，训练另有 adapter，微型模型还会保存 vocab.json。复载微型模型后验证损失需与保存前一致。

## 正式训练仍需满足的条件

1. 核实教师输出训练许可、快照许可证、数据治理要求和算力预算。扩大来源族和更正样本，独立复核，补充盲测。当前一条内部验证样本不能用于模型选型。
2. 在授权 GPU 机器准备 BF16 CUDA、兼容的 PyTorch、Transformers、PEFT 与 Accelerate。QLoRA 还需要可用的 bitsandbytes 和 NF4 内核。CPU 依赖清单不能替代 CUDA 环境锁定。显存需求须在目标卡实测。
3. 准备目录名与 revision 完全相同的本地模型快照，验证配置、索引与 18 个分片。训练器禁止远程执行模型代码及在线下载权重。正式入口为 python -m posttrain.run lora 或 qlora，参数需含 --base、--data 和 --confirm-training-rights-and-compute。先用 --steps 1 测峰值与梯度，确认后再确定训练步数。默认 8 步只用于冒烟。正式入口为单卡逐条更新，学习率 1e-4，dev2 已加入优化器断点续训，尚无分布式或 GPU 复载测试。
4. 使用固定验证题与工具环境进行训练前后对照，报告成功率、违规率和恢复能力。V0.7 的策略更新及 V0.8 的基座对照均未执行。
