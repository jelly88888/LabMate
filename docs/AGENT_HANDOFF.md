# LabMate 协作交接

当前进度见 [V0.7.4 交接快照](HANDOFF_V0.7.4.md)。以下为早期历史记录。

V0.4 已接续 6f0e4d8，当前离线 214 项通过、1 live 排除，Rules 和 Mock 各 90/93。完整命令、已知限制和后训练路线见 [实验手册](TRAINING_V0.4.md)。后续教师蒸馏仍需明确授权和预算。

- V0.3.3 工作台绑定执行器、记忆、技能与调试器。89 项后端回归、6 组浏览器原场景及 3 项新增否定与冲突用例通过。待接入 Bench。 前一提交 8c660c5。

- V0.3.4 Word、MCP 和技能模块已通过 10 项测试，stdio 发现 10 个工具，LibreOffice 渲染 8 份合成文档共 13 页。工作台统一挂载在后续集成提交。 前一提交 37627b3。

- V0.3.1–2 共享材料索引已接入本地检索、OCR、视频和工程分析，32 项测试通过，24 查询完成四组 CPU 对照。视觉接口未外发。 前一提交 6f08c96。

- V0.3.0 已实现协议诊断、预算预占、分章节校验与只读并行。39 项后端测试通过。未调用在线服务。 前一提交 3fd29db。

- V0.2.2 已区分观察与要求，记录修订并保留完整工具组，限制 OCR 与失效证据。77 项回归和专项测试通过。引入后续执行、OCR 与向量依赖，模型权重仅保留本地。 上一提交 51f67c9。

## V0.2.1 当前入口

[README](../README.md) 介绍使用流程，[维护约定](../AGENTS.md) 说明权限，[进度](DEVELOPMENT_STATUS.md) 列出已验证范围，[架构](ARCHITECTURE.md) 说明共享运行时。审查请对比 v0.2.0 与 feat/v0.2.1-workspace，保留 main，未经新的明确授权不要推送或合并。

| 要检查的行为 | 建议先读 |
| --- | --- |
| 服务启动和同源约束 | Start-LabMate.bat、scripts/launch.py、src/labmate/api/app.py |
| 文件授权和缓存 | api/catalog.py、course.py、knowledge.py、parsers.py、frontend/src/files.tsx |
| 中断、重连、恢复 | api/tasks.py、session.py、journal.py、api/events.py、Workspace.tsx |
| 证据与历史版本 | analysis.py、draft.py、api/reports.py、Review.tsx |
| 设置和外发边界 | api/options.py、providers/multimodal.py、Settings.tsx、tests/api/test_options.py |
| 模拟场景与判分 | benchmark.py、api/evaluations.py、Evaluations.tsx、evals/v2 |
| 真实浏览器复现 | tests/browser_server.py、frontend/e2e/workspace.spec.ts、docs/testing.md |

本版本本机数据存放在 .labmate、private、courses、runs。不要复制这些目录进入测试或审查材料。课程定义从内置 YAML 加载，随后读项目 private/configs 同名覆盖项。浏览器测试启动独立临时根目录并清理模型环境变量，使用 127.0.0.1:8176。工作台服务运行时不要并行修改同一任务的 CLI 快照。

## 审查关注点

1. 追踪一次材料从课程、实验挂载到历史修订的生命周期。确认过期引用、图片版本与冲突证据的范围。
2. 检查授权票据对配置变化和请求重放的保护，特别是重启、旧对话、向量缓存与并发改动。
3. 评估单进程与多文件持久化限制。后续可把解析隔离至单独进程，增加流式取消、分包和基于人工标注的评测。
4. 保留离线与真实模型结果的边界。当前未用付费模型，未知 Token 保留空值。

## 本次开发的基线与流程

先读 README、AGENTS、DEVELOPMENT_STATUS 和 ARCHITECTURE。V0.2.0 基线提交 8fb2e74，开发分支 feat/v0.2.1-workspace。每阶段检查新增和已跟踪内容，运行离线验证，更新进度再提交推送。禁止自动合并或启动真实模型。工作台只对回环地址提供服务。任务执行复用 Session 和本地 runs，课程与实验目录受 Catalog 约束。

V0.3.5 集成基线为 197 通过、1 live 排除，旧评测 20/20 与 15/15，Bench 102/105。接续 V0.4 训练环境。未验证付费服务与 Docker。

V0.4 延用现有功能分支。93 项合成任务，11 工具、隔离轨迹、独立奖励、组内优势与离线导出已接入。初轮 211 项通过，1 项 live 排除，前端 4 单测和 9 浏览器场景通过。未进行参数训练。
