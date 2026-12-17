# 测试与评测

## 工作台回归

在装有 uv 和 Node.js 的机器上从仓库根目录运行。浏览器测试优先使用 Windows 默认安装路径的 Chrome，否则使用 Playwright Chromium。不要把 8176 指向已有的个人服务。

```powershell
uv sync --locked
uv run --frozen ruff check src tests scripts evals
uv run --frozen ruff format --check src tests scripts evals
uv run --frozen pytest -q -m "not live"
uv run --frozen python evals/run.py
uv run --frozen python evals/v2/run.py
Set-Location frontend
npm.cmd ci --no-audit --no-fund
npm.cmd run lint
npm.cmd test
npm.cmd run build
npx.cmd playwright install chromium
npm.cmd run e2e
```

评测脚本默认重写各自 results.json，耗时和证据编号会随机器变化。保留仓库基线时可调用 `benchmark(Path.cwd(), output_dir=Path(tmp))`，其中 tmp 为临时目录。前端重新评测使用这个入口，额外收集真实工具轨迹，保存在本地 SQLite。场景通过率按预期状态、冲突、追问、必要片段等联合判分。要求完成率单独累计完成条目。基线与新评测不要混用作在线指标。

| 检查 | 覆盖内容 |
| --- | --- |
| tests/api | 本机来源、上传校验、课程隔离、重复运行、停止、SSE 游标、重启、快照并发、历史版本、密钥与授权、评测 |
| frontend/src/api.test.ts | 实验编号规范化、非法路径、中文数字、缺失值 |
| Playwright 第 1 组 | 首页、课程创建、主题、三档分辨率 |
| 第 2 组 | 实验六，上传 PDF、PPTX、C、要求和图片，检查缺实测、同编号追加记录、轨迹、引用、冲突、旧稿、刷新、历史、BM25 和跨课程零命中 |
| 第 3 至 6 组 | 未配置密钥、评测及轨迹、同名另存、去重、失败、取消任务、SSE 收尾、取消授权 |
| Windows 手工集成 | 启动和停止批处理、检查 8000、重复启动、端口占用回退，不终止其他进程 |

脚本 tests/browser_server.py 生成全部浏览器材料。设置环境变量 LABMATE_CAPTURE=1 会写入 docs/screenshots。该开关仅用于隔离的教学测试，CI 不上传截图。页面测试同时检查文档、滚动区和草稿的水平溢出。错误上传案例预期收到拒绝。其他主要流程监听页面错误、控制台错误与失败响应。Windows 启停验证时设置 LABMATE_NO_BROWSER=1，页面交互另用 Chrome 实测。

## 版本范围

V0.2.1 本地验收在 Python 3.11 和 3.12 各执行 118 项离线测试。每个环境排除 1 个 live 测试。4 项 Vitest 和 6 组 Playwright 通过。本地 Chrome 使用 1920×1080、1536×864、1366×768。GitHub Actions 的实际结果以对应提交检查页为准。

## 本地复现

```powershell
uv sync --locked
uv run --frozen pytest -q -m "not live"
uv run --frozen pytest -q tests/unit
uv run --frozen pytest -q tests/integration
uv run --frozen python evals/run.py
uv run --frozen ruff check src tests evals
uv run --frozen ruff format --check src tests evals
```

测试从仓库根目录运行。离线用例使用临时目录或只读的模拟材料，不加载任何真实作业。使用已有虚拟环境也可将 `uv run --frozen pytest` 替换为 `.\.venv\Scripts\python.exe -m pytest`。

| 层级 | 入口 | 验证范围 |
|---|---|---|
| 单元 | tests/unit | 参数、重复键、注册、文件编号、课程边界、静态读取、证据引用与拒绝条件 |
| 集成 | tests/integration | Runtime 与工具闭环、批量调用、异常、等待、状态和轨迹、四套示例、三种文档、CLI |
| HTTP 协议 | tests/integration/test_providers.py | 用 httpx.MockTransport 检查请求体、原生调用解析及结果回填，无外网请求 |
| 真实服务 | tests/live/test_online.py | 需独立确认、有效凭据和可达服务，仅提交测试生成的模拟文本 |
| 场景评测 | evals/run.py | 回归模拟任务的期望判定、证据、缺项、计算和课程隔离 |

GitHub Actions 配置位于 `.github/workflows/offline.yml`。它在 3.11、3.12 两个解释器上运行离线套件，不配置在线密钥。仓库中的工作流文件尚未触发远程执行。

## 20 个模拟任务怎样复现

`evals/cases.json` 是数据驱动的清单。脚本从 examples 读取模拟材料，按 omit、replace、noise 生成临时副本，运行完整 Runtime，按用例逐项检查。原例不变。课程隔离用例额外构造两门课并用脚本化 Mock 真实调用 list_files、search_materials 和 submit_review，检查可见文件和另一门课的特征字符串。

结果写入 `evals/results.json`，每项有预期、实际判定、轮数、工具顺序和失败项。任意一项失败时返回非零退出码。每次运行仍在 `runs/` 保存单独任务的本地状态及轨迹。评测用独立的预期字段作断言，Mock 不读取用例答案。模拟任务覆盖正常材料、输出错误、缺失材料、参数冲突、无关文件干扰、课程隔离和清单模式。

**解读边界**　通过这些断言说明程序在指定输入下符合预期，只读边界和工具回传等机制得到了实际测试。不能由此推断任意大模型的正确率。协议测试中的响应和令牌字段都是专为测试构造的输入，不计入真实用量。

## 单独运行真实模型测试

仅在确认当前配置的模型、接收地址和可能费用后执行。此命令在单个子进程内设置一次性测试开关，向所配服务发送固定的模拟要求和工具协议。无需使用自己作业。

```powershell
uv run --frozen python -c "import os,pytest; os.environ['LABMATE_LIVE_CONFIRM']='SEND'; raise SystemExit(pytest.main(['-q','-m','live','tests/live']))"
```

未设置该开关时测试会跳过。CLI 的 SEND 确认和测试开关互相独立。线上服务返回结果可能不稳定，失败时先核查服务兼容性，再看模型选择工具的顺序与参数。即使这一项通过，也只是单个模拟任务的联网冒烟验证。

## 新增用例建议

先写出预期和可能误判的地方，再构造最小输入。例子包括多文件同名但作用域不同、一次请求中夹杂非法参数、引用未回传的下一页证据。为真实模型建立基准时，把用于改提示词的开发集和最终评测集分开，并由人工核对关键论断是否被原文支持。
