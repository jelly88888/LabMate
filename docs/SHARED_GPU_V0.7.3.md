# V0.7.3 共享 GPU 上的小模型训练与复验

## 这次验证了什么

GPU 上完成了 0.5B 的 LoRA SFT 和多轮 GRPO。开发集训练前后均通过 **5/6**，平均奖励均为 **0.8681**。六道题的工具名称序列都没有改变。保留 SFT 作为基线，GRPO 检查点只用于分析。本次没有启动多卡或 27B 训练。

|指标|实测结果|
|---|---|
|训练采样|40 条，23 条通过，平均奖励 0.5173|
|有效组与参数更新|9/10 组，18 次 AdamW 更新，最后一组四条均为零分|
|断点和复验|第 2 组落盘后重新启动，从第 3 组继续。重放 40 条训练和 12 条开发轨迹，再复载最终适配器核对 6 道开发题的决策和评分|
|资源采样|PyTorch 峰值预留 1090 MiB，整卡空闲最低 23634 MiB|

失败题 `lab64-ds-12-two_part` 有两项要求，第二项缺少边界输入的运行记录。模型已经提出补充请求，却跳过了现有的 `main.c`，还让用户补交源代码。必需文件只覆盖 2/3，得分封顶 0.24。下一步可在训练分组中增加“已有源码、部分缺实测”的多要求题，对照有无 `inspect_code` 的轨迹。保留开发题作复查，避免将其直接加入示范。

[脱敏运行结果](../evals/training/gpu-v073.json) · [CPU 对照记录](LOCAL_V0.7.2.md) · [奖励说明](GRPO_V0.7.md)

### 数据和训练方式

- 数据来自三个合成课程场景。CPU 实际执行并回放 36 道训练题，按可见历史与候选动作去重得到 311 行 receipt 规则示范。未使用教师 API、教师私有输出或真实作业。
- 基座为 `Qwen/Qwen2.5-0.5B-Instruct`，revision 为 `7ae557604adf67be50417f59c2c2f167def9a775`。只更新最后一层 MLP 的 down_proj，LoRA 秩 16、缩放参数 32，共 92,160 个可训练参数。缓存冻结主干特征。SFT 运行 30 轮，种子 621。464 个分支位置的训练集命中数从 118 变为 464，交叉熵从 5.51658 降至 0.00203。该指标只反映训练拟合。
- GRPO 由学生在环境里采样，独立 r2 验证器评分。冻结 SFT 作为参考，候选动作存在多个可选 token 的位置才参与梯度。同分组跳过更新。参数由候选提供，尚未验证自由生成参数或完整实验报告的能力。
- 在 10 道训练题上各采样 4 次，最多 18 轮。种子 702、温度 3.2、学习率 1e-5、裁剪 0.2、KL 系数 0.02。使用 6 道独立开发题进行贪心评测。这批开发题已用于前期调试，不能当作盲测。CPU 与 CUDA 的采样、初始化和数值运算可能不同。

### 共享资源的使用边界

通过 [脚本](../scripts/shared_gpu.sh) 只暴露已核验的物理 GPU 1 UUID。进程里它显示为 `cuda:0`。设备不匹配或本项目有另一个 GPU 任务时拒绝运行。使用 `nice` 降低 CPU 优先级，限制线程并禁用模型联网。不设置全局设备模式，不结束其他进程。

[资源检查](../posttrain/shared.py) 在初始化前要求连续三次采样利用率为 0 且空闲至少 24,576 MiB。PyTorch 分配器上限 3,072 MiB，驱动上下文和其他库另计。每段训练后同步并让出至少四倍的工作时长。在工作段边界检查剩余显存，低于 20,480 MiB 或扣除本进程缓存后的外部需求比基线增加超过 768 MiB 时退出。每隔约 10 秒在下一次检查时空出 1.4 秒，若存在新增计算进程或利用率非零也退出。没有常驻抢占或轮询重启服务。

这是协作式退让，采样间隙可能有竞争，无法保证对其他任务的时延没有影响。遇到退让先确认设备状态。SFT 未完成需重新训练，GRPO 可从最近完整组恢复。不得自动换卡。大模型训练仍需单独分配资源。

### 运行环境与目录

本轮在 Linux、Python 3.13.9、PyTorch 2.7.1+cu128、Transformers 5.5.4、PEFT 0.19.1、NVIDIA L40 上执行。远端直接访问软件源时证书校验失败，保留 TLS 校验，转用已核对摘要的离线依赖与本地基座。两个虚拟环境均通过 pip check。训练环境只覆盖文本链路，未安装与该解释器不兼容的 rapidocr-onnxruntime，服务器未部署工作台。

从源码运行。项目根目录含 `current` 代码快照、`env/agent` 控制环境、`env/gpu` 模型环境、`cache`、`tmp`、`models/<revision>`、`artifacts` 和 `logs`。代码目录下的 `.labmate` 链接至 artifacts，后者的 students 和 sft-env 分别指向 models 和 env/gpu。只在本机私有配置中设置绝对路径 LABMATE_ROOT 和经核验的 LABMATE_GPU1_UUID。仓库不提供权重或凭据。

### 复现实验

以下命令在已配置的项目根目录中逐条执行。每次运行使用本次输出的新目录。设备检查失败时暂缓，保留原有日志。

```bash
entry="$LABMATE_ROOT/current/scripts/shared_gpu.sh"
bash "$entry" prepare
DATA=".labmate/grounded/<数据编号>"
bash "$entry" sft --data "$DATA"
SFT=".labmate/branch/<训练编号>"
opts=(--groups 10 --k 4 --seed 702 --temperature 3.2 --lr 0.00001)
bash "$entry" grpo "$SFT" "${opts[@]}" --stop-after 2
RUN=".labmate/grpo/<试验编号>"
bash "$entry" grpo "$SFT" "${opts[@]}" --resume "$RUN"
bash "$entry" verify "$RUN" --reload "$SFT"
```

将尖括号替换为具体目录编号。复验会写入 `verified.json`。只做 CPU 轨迹审计时，可在代码目录直接运行 `PYTHONPATH=src:. "$LABMATE_ROOT/env/agent/bin/python" -m labmate.training.verify72 "$RUN"`，该命令会将同一份 verified.json 更新为未复载状态，保留既有报告时应在副本中操作。
