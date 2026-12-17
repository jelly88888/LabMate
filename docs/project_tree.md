# LabMate V0.2 工程文件树

共 100 个项目文件，包含两版运行代码、模拟材料、测试和文档。以下按实际工作区列出，忽略本地环境与运行数据。

```text
LabMate/
├── .github/
│   └── workflows/
│       └── offline.yml
├── docs/
│   ├── ARCHITECTURE.md
│   ├── INTERVIEW_GUIDE.md
│   ├── LEARNING_GUIDE_V0.2.md
│   ├── VERSION_DIFF.md
│   ├── agent_runtime.md
│   ├── context_management.md
│   ├── learning_guide.md
│   ├── project_tree.md
│   ├── technical_decisions.md
│   ├── testing.md
│   └── tool_calling.md
├── evals/
│   ├── v2/
│   │   ├── cases.json
│   │   ├── holdout.json
│   │   ├── results.json
│   │   └── run.py
│   ├── cases.json
│   ├── results.json
│   └── run.py
├── examples/
│   ├── courses/
│   │   ├── embedded/
│   │   │   └── 参考.md
│   │   ├── signal/
│   │   │   └── 参考.md
│   │   └── structures/
│   │       └── 参考.md
│   ├── dfs_ok/
│   │   ├── dfs.py
│   │   ├── 教师要求.md
│   │   └── 输出.txt
│   ├── dfs_wrong/
│   │   ├── dfs.py
│   │   ├── 教师要求.md
│   │   └── 输出.txt
│   ├── led/
│   │   ├── led.c
│   │   └── 教师要求.md
│   ├── signal/
│   │   ├── spectrum.m
│   │   ├── 教师要求.md
│   │   └── 结果.txt
│   └── v2/
│       ├── ds/
│       │   ├── jobs/
│       │   │   └── 01/
│       │   │       ├── search.c
│       │   │       ├── 教师要求.md
│       │   │       └── 输出.txt
│       │   └── knowledge/
│       │       └── 查找.md
│       ├── dsp/
│       │   ├── jobs/
│       │   │   └── 01/
│       │   │       ├── 教师要求.md
│       │   │       ├── 运行记录.txt
│       │   │       └── 频谱.m
│       │   └── knowledge/
│       │       └── 频谱.md
│       └── mcu/
│           ├── history/
│           │   └── 上次实验.md
│           ├── jobs/
│           │   └── 01/
│           │       ├── main.c
│           │       └── 实验指导书.md
│           └── knowledge/
│               └── 电平.md
├── src/
│   └── labmate/
│       ├── configs/
│       │   └── courses/
│       │       ├── ds.yaml
│       │       ├── dsp.yaml
│       │       └── mcu.yaml
│       ├── prompts/
│       │   ├── agent.v2.md
│       │   ├── inventory.v1.md
│       │   ├── review.v1.md
│       │   └── system.v1.md
│       ├── providers/
│       │   ├── __init__.py
│       │   ├── mock.py
│       │   ├── multimodal.py
│       │   ├── openai.py
│       │   └── rules.py
│       ├── __init__.py
│       ├── __main__.py
│       ├── actions.py
│       ├── analysis.py
│       ├── benchmark.py
│       ├── cli.py
│       ├── commands.py
│       ├── config.py
│       ├── context.py
│       ├── course.py
│       ├── domain.py
│       ├── draft.py
│       ├── journal.py
│       ├── knowledge.py
│       ├── materials.py
│       ├── models.py
│       ├── parsers.py
│       ├── prompt.py
│       ├── registry.py
│       ├── runtime.py
│       ├── session.py
│       ├── storage.py
│       └── tools.py
├── tests/
│   ├── integration/
│   │   ├── test_documents.py
│   │   ├── test_providers.py
│   │   └── test_runtime.py
│   ├── live/
│   │   └── test_online.py
│   ├── unit/
│   │   ├── test_boundaries.py
│   │   └── test_tools.py
│   ├── v2/
│   │   ├── test_end_to_end.py
│   │   ├── test_parsers.py
│   │   ├── test_protocol.py
│   │   └── test_session.py
│   └── conftest.py
├── .env.example
├── .gitignore
├── AGENTS.md
├── ARCHITECTURE.md
├── CHANGELOG.md
├── README.md
├── main.py
├── pyproject.toml
└── uv.lock
```

## 本地生成文件和可选的个人材料

```text
LabMate/
├── .git/                       本地仓库
├── .venv/                      独立 Python 环境
├── .labmate/knowledge.sqlite3  文档、来源和向量缓存
├── .pytest_cache/              测试缓存
├── .ruff_cache/                静态检查缓存
├── .env                        可选的本机设置
├── private/rules/              本人明确维护的个人规则
├── courses/<课程编号>/          真实课程资料（可选）
│   ├── knowledge/
│   ├── history/
│   ├── templates/
│   └── jobs/<实验编号>/
├── dist/
│   ├── labmate-0.1.0-py3-none-any.whl
│   └── labmate-0.2.0-py3-none-any.whl
└── runs/<任务编号>/
    ├── task.json
    ├── state.json
    ├── plan.json
    ├── trace.json
    ├── evidence.json
    ├── requirements.json
    ├── coverage.md
    ├── conflicts.json
    ├── review.md
    ├── run_summary.json
    └── revision-*.json         恢复时生成，保留之前的快照
```

旧入口的任务仍各自保存在 runs 下，包含 state.json、trace.jsonl，核查完成后另有 report.md。项目内的 Python 缓存目录也会被 Git 忽略。
