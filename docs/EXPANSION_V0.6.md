# V0.6.0.dev2 · 三教师扩充与可恢复 LoRA

本轮只向百炼北京兼容端点提交经过合成题库校验的 train 材料。新增 47 条完整交互，覆盖此前没有入选示范的全部 47 道训练题。原 10 条示范全部保留。累计覆盖 57 道训练题，原 dev/test 各 18 道没有用于采集和筛选。未使用科研服务器。未用尽的额度保留，不自动补采。

## 采集与筛选

|模型|完整轨迹|任务通过|接纳|完整轨迹 Token|本机账本含预占|
|---|---:|---:|---:|---:|---:|
|qwen4-max|16|11|9|638968|677576|
|kimi-k3.1-pro|16|9|7|584953|604946|
|deepseek-v4.1-flash-1017|15|8|6|593172|593172|
|deepseek-v4.1-flash-1214，沿用 V0.5|22|11|10|841782|943045|

新增三个模型共 347 次有完整轨迹的请求，1817093 Token。两次采集因重复出现 requirement_source_invalid 主动中止并调整后续提示，首批工作进程在网络请求期间退出，保留已结算和未结算预占。账本不等于服务商账单，未取得费用信息。调用依据账号方确认的各模型[免费额度用完即停](https://help.aliyun.com/zh/model-studio/new-free-quota)。以后新批次应重新检查账号授权和有效余额。

实际模型为请求的 API 别名，提供商底层权重版本未知。不同教师处理不同任务，且部分批次修订过提示，以上数据不能用于比较教师能力高低。旧提示 actions-v5.3 原样回放。actions-v6 明确 additional 是可选的逐字增补，禁止将文件名或改写句当作证据编号。课程来自题库元数据，避免遗漏 dsp13-corrected 这类非标准前缀。原始分批列表保存在各自 plan.json，最终版本的均衡排程不用于追溯重造旧批次。

重放后 39 条通过业务核查。33 条未通过严格门槛（含通过业务但不满足示范质量的条目），其余 36 条经过开发助手逐条核查，共 32 条接纳。复核淘汰的 4 条分别涉及隐式 FFT 长度、图的权重与自环假设、双线性变换频率畸变的含混表述、用户已给思考题后又索要原文。未由独立人工标注员复核。难例 37 条全部隔离。严格规则仍会误拒部分否定、转述与参数解释，保留原始分数。

示例 dsp13-corrected：Qwen 在记录值 32768 与静态长度 20822 冲突时暂停确认。合成用户更正后重新检查，按 500/20822 计算并验证引用，奖励 1。两个阶段分别使用实际可见上下文。静态 LED 图片任务由 1017 版教师提出补充问题，避免把单帧当成闪烁证据。

## 最终数据与验证

[分词校验](../evals/training/qwen-v06-release.json) 使用四教师合并后的 v06-release。基线 10 条的原分组全部保留，其余验证来源族优先覆盖不足的课程。切段前训练 27 题、验证 5 题；切段后分别为 30 和 6 段。两组各自覆盖三门课，16 个训练族与 4 个验证族不相交。验证规模很小，只做内部检查。

|集合|助手轮次|总 Token|监督 Token|最长序列|
|---|---:|---:|---:|---:|
|训练|174|213462|14932|8143|
|验证|35|37764|2555|7798|

训练中的助手动作覆盖 11 种工具。验证掩码按实际模板核对，训练时不能把工具返回值当标签。归档汇总见[四教师统计](../evals/training/teachers-v06.json)和[断点复测](../evals/training/checkpoint-v06.json)。最终的分层回归单测在全量测试后增加，训练专项 49 项通过。全量离线当次 245 项通过，另排除 1 项独立在线测试。

## 本机复现

```powershell
uv sync --locked
uv run --frozen python -m labmate.training.expand
$batch = (Get-ChildItem .labmate/training/batch-* -Directory).FullName
uv run --frozen python -m labmate.training.distill $batch --baseline .labmate/distill/pilot --reviews .labmate/review-v06.json
$python = ".labmate/sft-env/Scripts/python.exe"
& $python -m posttrain.run audit --data .labmate/distill/v06-release
```

以上步骤不会发起新的教师请求。批次和复核文件仅保留在本机。复现时可将最后一行换成重新导出的目录。新采集才需要在 expand 入口指定 --role secondary、kimi 或 previous 之一及 --confirm-free-only。单角色每次默认最多 80 万 Token，本地每个模型历史累计硬限 100 万。余额低于 65000 不开新题。中途可在批次目录放置 pause 文件，当前题落盘后停止。确认恢复时移走该标记，以同计划继续。若服务报错，先核查原因。不要直接删除账本重试。

## 训练与恢复

```powershell
$python = ".labmate/sft-env/Scripts/python.exe"
& $python -m posttrain.run smoke --data .labmate/distill/smoke --steps 6 --accumulation 2 --save-every 3
```

从上一步输出目录下的 step-000003 恢复时，保留相同参数，追加 --resume 和该断点目录。--steps 是总步数。每个 epoch 按固定种子重排，按监督 Token 数加权累积梯度。断点绑定模式、数据清单、学习率、累积数、种子、上下文与模型版本。仅加载本机生成的可信断点，读取前校验文件摘要，保存 LoRA 张量、AdamW 状态和随机状态。不跨机器保证位级复现。本次 CPU 连跑与恢复后适配器 SHA-256 一致。

目标模型入口见 [SFT 指南](SFT_V0.6.md)。本轮教师数据只做复核、模板分词和监督检查。CPU 参数更新只用规则样本与微型随机模型。未核实全部教师输出训练许可，未加载 27B 权重，也未验证 GPU 反向传播、NF4 内核或正式训练显存。请按适用的[百炼服务协议](https://terms.alicdn.com/legal-agreement/terms/common_platform_service/20230728213935489/20230728213935489.html)及第三方条款核实后再用于实际训练或发布。
