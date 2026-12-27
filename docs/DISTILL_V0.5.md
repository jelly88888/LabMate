# V0.5 · 教师轨迹蒸馏试点

## 如何复现

在仓库根目录使用 PowerShell。先运行 uv sync --locked。默认预览没有网络请求。

```powershell
uv run --frozen python -m labmate.training.collect
uv run --frozen pytest -q tests/training
uv run --frozen python -m labmate.training batch --provider rules --split train
```

新账号先核验模型授权、可用免费额度和百炼北京区对应模型的[用完即停](https://help.aliyun.com/zh/model-studio/new-free-quota)。以下第一条会联网，隐藏输入密钥，仅读当前 train 合成题。此次主模型本地累计已用或预占 943045，余量不足 65000，不建议再次启动。本地账本无法读取云端余额或阻止其他客户端计费。不得清空账本绕过限制。

```powershell
uv run --frozen python -m labmate.training.collect --tasks dsp-fft-normal mcu-led-normal ds-dfs-normal --tokens 180000 --confirm-free-only
$batch = (Get-ChildItem .labmate/training/batch-* -Directory).FullName
uv run --frozen python -m labmate.training.distill $batch
uv run --frozen python -m labmate.training.distill $batch --reviews .labmate/review-v05.json
```

复用已有目录只需最后三行。单个输入也可以是 episodes.jsonl。最后一行需要本地审核文件，格式为 JSON 对象，键为 audit.jsonl 中的完整 hash，值为 accept 或 reject。未审核项进入 candidate。只信任本机受控文件，哈希用于一致性校验，不证明教师身份。禁止把未经授权的材料或第三方轨迹导入。离线测试可把上面规则批次打印的 episodes.jsonl 作为唯一输入，结果只进 offline 或难例。

## 采集链路

1. collect 校验 93 道题的生成内容与来源族。批次指纹绑定任务列表、提示、版本、模型、温度、种子与 Token 上限。题目数量由预算和完整性共同决定。只给模型可见消息和工具定义，禁止提交思维链。seed 控制本地环境，未承诺远程采样可重现。
2. bailian 的 SQLite 事务按模型串行预占，在有效 usage 到达后按实际总量结算。没有用量、超时、额度不足或服务错误时停止。预占按字节保守估计，不等同于云端硬限额。单进程顺序采集，每题落盘后回放。相同计划重新执行会核对并跳过已有记录；中断保留预占，强制退出后须核对 active.lock、原进程和账本。中途断开未落盘的对话不计入样本。
3. 记录位于 .labmate/training/batch-*/序号/episodes.jsonl。工作台仅展示摘要。动作版本 actions-v5、v5.1、v5.2 保留当时的提示或判定，v5.3 兼容单帧否定描述。参数、证据和奖励重放失败时整个导出中止。旧版 V0.4 首次试跑需用当时的校验器回放，未回填或篡改原分数。
4. distill 校验默认奖励、完成或合理等待、R≥0.90、无失败和违规、真实用量、证据和参数完整性。再次检查控制标记。指纹忽略调用编号和 JSON 空白，保留任务、顺序、调用分组、参数。它不能消除语义近重复。按 hash 复核所有候选是否遵守教师要求、数值有来源、观察与预期分开、补问必要。此轮由开发助手逐项对照合成材料，尚无第二名独立人工标注者。
5. 消息在用户补充处切段，下一段以实际 next_input 开始，重建前缀不计损失。每行记录来源、任务、来源族、模型标识、提示版本、轨迹摘要、结束轮次、工具、消息和消息级监督位。工具回执和系统消息永不监督。一个来源族只进入一个子集。内部 validation 来源仍是原 train，原 dev/test 均未用于教师采集。输出目录 .labmate/distill 下有 train、validation、candidate、offline、hard、audit 六份 JSONL 及 manifest.json。原始记录和审核表只在本机。

## 结果和局限

[试点汇总](../evals/training/teacher-pilot.json) 覆盖 3 个批次，17 题共 22 条完整记录，154 次模型请求，841782 Token。11 条通过任务验证，其中 1 条有失败动作、奖励不足，最终接纳 10 条，9 训练、1 验证，12 难例。三门课均有接纳样本。首轮小批次缺少检索或源码检查，之后明确工具职责，没有改变要求的工具集。包含同题重试和提示调整，不能将 50% 外推为模型成功率。另有更早的单题 50410 Token 和中止任务的已用或预占 50853，费用未测。未调用辅助教师。

DSP13 全长 FFT 得 0.972727，显示前 500 点，频率间隔由 500/20822 决定。记录写 32768 时模型暂停询问补零，得 0.972727。更正题有数值引用误拒，未选入。MCU 常亮冲突复测得 0.972727。单帧反例暴露否定识别不足，v5.3 用相同工具参数离线验证原先被拒的草稿可提交，未重跑整条在线轨迹。评分仍可能误拒或漏判，涉及程序控制流、否定和单位的结论仍应抽查。

面试时可展示同一个任务的工具回执、评分与样本去向。单独的生成成功无法证明完成必要核查，最后一次补救成功也未必值得模仿。通过真实运行发现了校验器对单位和否定的误判，保留原分数再版本化修复，避免把规则变更误报为模型提升。正式训练和分发前仍须核实账户合同及教师输出使用许可。
