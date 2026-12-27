# V0.6.3 训练顺序对照

## 同样的示范，先易后难有帮助吗？

本次开发集上，全局随机比按难度分阶段多命中 5 道。两组共同答对 10 道，共同答错 7 道，没有仅分阶段组答对的题。只有一个种子、6 个开发任务族，暂时保留全局随机作基线。不能据此推断其他模型、数据量或顺序的表现。

| 单步开发题 | 题数 | 原始底座完全匹配 | 全局随机 | 分阶段 |
|---|---:|---:|---:|---:|
| 单次无参 | 10 | 0 | 10 | 6 |
| 单次带参 | 4 | 0 | 0 | 0 |
| 并行调用 | 2 | 0 | 0 | 0 |
| 用户补充后的动作 | 6 | 0 | 5 | 4 |
| 合计 | 22 | 0 | 15 | 10 |

[机器可读记录](../evals/training/order-v063.json)中的 parsed 表示能严格解析为工具调用，selected 要求工具名称、数量和顺序完全一致，exact 再比较全部参数。贪心解码最多生成 196 个 token。底座没有一次通过格式检查。微调后两组均有 22 次可解析，选对工具的次数与完全匹配的次数相同。全局随机组把两次追问错选为引用检查，把三次搜索和两次并行读取错选为要求检查。应优先检查动作决策及示范分布，当前结果没有单独量出选对工具后的参数泛化能力。

## 实验控制

- 使用 V0.6.1 已回放的合成规则决策。按阶段和首个工具分组，按种子 631、任务编号和轮次的摘要排序，组内各任务族最多一条。训练集从 3,866 条选 90 条，分阶段为 45、18、9、18 条，涵盖 80 个任务、37 个族。开发集从 552 条选 22 条，涵盖 17 个任务、6 个族。两侧的族和轨迹不重叠，提示去重，不用测试集调参。
- Qwen2.5-0.5B-Instruct 固定版本及文件摘要见 [cold.py](../posttrain/cold.py)。CPU、BF16、LoRA 秩 8、alpha 16、最后两层、165,888 个可训练参数、AdamW 学习率 0.0005。两组从相同底座各训练 2 轮，各 180 次更新，每轮共 25,579 个 token，其中 3,321 个助手目标 token 参与监督。每轮先打乱，分阶段组再按阶段稳定排序。初始开发损失均为 1.40438，最终分别为 0.20855、0.37062。
- 复用中断前完成的两个训练目录，重新加载两份最终适配器，重新评测底座与微调模型。两组均与各自原始逐题记录一致。重新抽样复核清单、监督量、更新数、复载损失，绑定训练记录和适配器文件 SHA-256。报告只保留统计与摘要。
- 这是自由生成下一步调用的对照。V0.6.2 的 6/6 是候选约束下的多轮开发评测，用的是另一组 311 条规则示范。先前四位真实教师形成的 49 段多轮轨迹和 36 段纠错只做审核与分词。本轮没有把这些输出或私人作业用于训练，没有请求在线模型、使用实验室服务器、训练 27B 或更新 GRPO 策略。

## 在 Windows 上复现

从仓库根目录运行。前两步生成合成轨迹和质检目录，按命令实际输出填写变量。训练需要 [V0.6.1 本机环境及已校验的底座](PREFLIGHT_V0.6.1.md)。实验入口只读本地模型。新电脑需要单独准备依赖和底座，仓库不带权重。

~~~powershell
uv sync --locked
uv run --frozen python -m labmate.training.curriculum --split all --workers 3
$episodes = Read-Host "输入 curriculum 输出的目录"
uv run --frozen python -m labmate.training.quality $episodes --workers 3
$quality = Read-Host "输入 quality 输出的目录"
uv run --frozen python -m labmate.training.sequence $episodes $quality
$sequence = Read-Host "输入 sequence 输出的目录"
$python = ".labmate/sft-env/Scripts/python.exe"
& $python -m posttrain.order63 $sequence
~~~

程序在 .labmate/order63 下生成独立目录，包含选样、manifest.json、runs.json 和 comparison.json。训练目录位于 .labmate/cold-runs。不同运行的轨迹编号和摘要可变。跨硬件浮点数和生成结果也可能变化。中断后使用原序列和原目录继续，已登记且通过核验的训练组可复用，未完成的组需要从头训练。两组评测齐全时只做本地复核。

~~~powershell
$experiment = Read-Host "输入 order63 输出的目录"
& $python -m posttrain.order63 $sequence --resume $experiment
uv run --frozen pytest -q tests/training/test_order63.py
~~~

## 工作台与持续集成

早期两次离线检查因 tests/mcp 与 tests/v2 中的 test_protocol.py 导入名冲突而中断，1b945d2 增加了 tests/v2 的包标记。该提交的[工作台回归](https://github.com/jelly88888/LabMate/actions/runs/52021868755)另有首页断言失败，测试期待恰好 3 条最近任务，实际为 1 条。6f0e4d8 改为检查首条可见，保留其余交互断言。[后续推送](https://github.com/jelly88888/LabMate/actions/runs/52023188026)与 [PR 检查](https://github.com/jelly88888/LabMate/actions/runs/52023212672)均已通过。V0.6.3 保留 push 检查，同时覆盖以 feat/ 开头的目标分支上的 PR。
