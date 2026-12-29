"""阶段审查回归。所有输入均在临时目录合成。"""

import json

import pytest

from labmate import bench
from labmate.actions import Slice, read
from labmate.analysis import needs
from labmate.domain import Conflict
from labmate.draft import validate
from labmate.session import Session
from labmate.training.grounded import request


def run_case(root, guide, result, code=None, course="mcu"):
    materials = {"guide.txt": guide, "result.txt": result}
    if code:
        materials["main.m" if course == "dsp" else "main.c"] = code
    lib = bench.fixture(root, dict(course=course, materials=materials))
    return Session(root, lib, "逐项核对材料。").run()


@pytest.mark.parametrize(
    "text",
    [
        "未见实测数据",
        "实测结果暂无",
        "实测：无数据",
        "未记录实际现象",
        "没有测得结果",
        "实测：待测",
        "实测：",
        "暂无运行记录",
        "实测数据为空",
    ],
)
def test_empty_measurement(tmp_path, text):
    s = run_case(tmp_path, "步骤1 记录 LED 实测现象。", f"步骤1 {text}。")
    assert s.pending_question and not s.completed_requirements
    assert not any(x["kind"] == "本次记录" for x in s.draft)


@pytest.mark.parametrize("text", ["实测 LED 没有闪烁，始终常亮。", "实测 LED 闪烁次数为0。"])
def test_negative_result(tmp_path, text):
    s = run_case(tmp_path, "步骤1 记录 LED 实测现象。", text)
    assert s.status.value == "completed"


@pytest.mark.parametrize(
    "record,n",
    [
        ("实测 LED 每秒闪烁一次。", 1),
        ("实测 LED 每秒闪烁一次，串口输出 42。", 2),
        ("实测 LED 每秒闪烁一次，串口结果待测。", 1),
        ("实测室温 25 度。", 0),
        ("步骤1 实测 LED 每秒闪烁一次。步骤2 未记录实际现象。", 1),
    ],
)
def test_allocate(tmp_path, record, n):
    s = run_case(tmp_path, "步骤1 记录 LED 实测现象。\n步骤2 记录串口实测输出。", record)
    assert len(s.completed_requirements) == n
    if n == 1:
        assert "串口" in s.pending_question and "LED" not in s.pending_question


@pytest.mark.parametrize(
    "code,result,passed",
    [
        (None, "答案：通过定时中断翻转端口电平。", False),
        ("void tick(){}", "暂无答案", False),
        ("void tick(){}", "答案：通过定时中断翻转端口电平。", True),
    ],
)
def test_compound(tmp_path, code, result, passed):
    s = run_case(tmp_path, "步骤1 编写程序并解释原理。", result, code)
    assert (s.status.value == "completed") == passed
    assert set(s.task_requirements[0].required_evidence) == {"source_code", "answer"}
    assert needs("仅检查查表输出程序片段。", None) == ["source_code"]
    assert needs("思考题1 解释程序的原理。", None) == ["answer"]


@pytest.mark.parametrize(
    "uid", ["mcu-usart-semantics", "dsp-decimate-semantics", "ds-queue-semantics"]
)
def test_semantics(uid):
    row = bench.run(bench.RunConfig(case_id=uid, split="all"))["rows"][0]
    assert row["passed"] and row["asked"] and row["conflicts"] == [row["sample"]["conflict"]]


@pytest.mark.parametrize(
    "course,guide,code,observed,expected",
    [
        (
            "mcu",
            "任务1 编写串口程序并记录波特率。",
            "x.BaudRate=19200;",
            "实测每位时长为 52 us。",
            None,
        ),
        (
            "mcu",
            "任务1 编写串口程序并记录波特率。",
            "x.BaudRate=19200;",
            "实测整帧时长为 520 us。",
            None,
        ),
        (
            "mcu",
            "任务1 编写串口程序并记录波特率。",
            "x.BaudRate=19200;",
            "实测每位时长为 0.104 ms。",
            "baud",
        ),
        (
            "dsp",
            "任务1 编写抽取程序并记录频谱。",
            "fs=1200;y=x(1:3:end);",
            "实测抽取后单边频谱主峰为200 Hz。",
            None,
        ),
        (
            "dsp",
            "任务1 编写抽取程序并记录频谱。",
            "fs=1200;y=x(1:3:end);",
            "实测抽取后单边频谱主峰为201 Hz。",
            "alias",
        ),
        (
            "ds",
            "任务1 实现队列，依次入队 3、7 后记录第一次出队结果。",
            "enqueue(3);enqueue(7);dequeue();",
            "输出第一次出队元素 3。",
            None,
        ),
        (
            "ds",
            "任务1 实现队列，依次入队 3、7 后记录第一次出队结果。",
            "enqueue(3);enqueue(7);dequeue();",
            "输出第一次出队元素 7。",
            "fifo",
        ),
    ],
)
def test_boundaries(tmp_path, course, guide, code, observed, expected):
    s = run_case(tmp_path, guide, observed, code, course)
    assert [x.kind for x in s.conflicts] == ([expected] if expected else [])
    if expected:
        assert s.pending_question and len(set(s.conflicts[0].evidence_ids)) >= 2
        assert s.task_requirements[0].status == "存在矛盾"


@pytest.mark.parametrize("mutation", ["question", "generic", "evidence"])
def test_misleading_conflict(monkeypatch, mutation):
    original = bench.score

    def score(c, rt, *args):
        s = rt.state
        assert original(c, rt, *args)["passed"]
        if mutation == "question":
            s.pending_question = "要换纸吗？"
        elif mutation == "generic":
            s.conflicts = [
                Conflict(
                    kind="model",
                    description="纸张尺寸不同",
                    evidence_ids=s.conflicts[0].evidence_ids,
                    question="要换纸吗？",
                )
            ]
        else:
            s.conflicts[0].evidence_ids = ["invalid"]
        return original(c, rt, *args)

    monkeypatch.setattr(bench, "score", score)
    group = bench.run(bench.RunConfig(case_id="mcu-led-conflict", split="all"))
    assert not group["rows"][0]["passed"]
    assert group["summary"]["clarification_recall"] == 0


def test_next_page(tmp_path):
    lib = bench.fixture(
        tmp_path, dict(course="mcu", materials={"guide.txt": "任务1 核查串口记录。"}, long="串口")
    )
    rt = Session(tmp_path, lib, "核查串口记录")
    did = next(k for k, v in lib.docs.items() if v.file_path.endswith("log.txt"))

    def step(name, data, **args):
        return dict(
            response=None,
            action=[dict(name=name, arguments=json.dumps(args))],
            messages=[{}, dict(content=json.dumps(dict(ok=True, data=data)))],
        )

    rec = dict(
        input=[{}, dict(content="核查串口记录")],
        steps=[step("list_materials", dict(documents=lib.listing()))],
    )

    def offsets():
        return {
            a["arguments"]["offset"]
            for group in request(rec)["options"]
            for a in group
            if a["arguments"].get("document_id") == did
        }

    assert offsets() == {0}
    tail = lib.by_doc[did][-1]
    for start in [0, 10]:
        assert tail not in rt.state.evidence
        assert offsets() == {start}
        page = read(rt.ctx, Slice(document_id=did, offset=start, limit=10))
        rec["steps"].append(step("read_evidence", page, document_id=did, offset=start))
        assert offsets() == ({10} if start == 0 else set())
    assert set(lib.by_doc[did]) <= rt.state.evidence.keys()
    line = dict(kind="参考", text=rt.state.evidence[tail].content, evidence_ids=[tail])
    assert validate(rt.state, [line]) == [tail]
    rec["steps"].append(dict(response="新材料"))
    rec["steps"].append(rec["steps"][0])
    assert offsets() == {0}


def test_unrelated_measurement_in_numbered_step(tmp_path):
    s = run_case(
        tmp_path,
        "步骤1 编写 LED 翻转程序。\n步骤2 记录实际观察现象。",
        "步骤2 实测室温为25摄氏度。",
        "LED=!LED;",
    )
    assert len(s.completed_requirements) == 1 and s.pending_question


def test_duplicate_goal_is_not_a_second_run(tmp_path):
    lib = bench.fixture(
        tmp_path,
        dict(
            course="mcu",
            materials={
                "guide.txt": "任务1 编写舵机控制程序，给出脉宽测量结果。",
                "main.c": "set_width(1000);",
                "result.txt": "实测高电平脉宽 1 ms。",
            },
        ),
    )
    s = Session(tmp_path, lib, "给出脉宽测量结果。").run()
    assert s.status.value == "completed"


def test_compound_without_answer_text(tmp_path):
    s = run_case(tmp_path, "步骤1 编写程序并解释原理。", "答案：。", "tick();")
    assert s.pending_question and "解答" in s.pending_question


def test_page_position_is_per_document():
    def message(name, data, **kwargs):
        return dict(
            response=None,
            action=[dict(name=name, arguments=kwargs)],
            messages=[{}, dict(content=json.dumps(dict(ok=True, data=data)))],
        )

    docs = [dict(document_id=k, file_path=k + ".c") for k in ("A", "B")]
    rec = dict(
        input=[{}, dict(content="检查两份代码")],
        steps=[
            message("list_materials", dict(documents=docs)),
            message("inspect_code", dict(next_offset=10), document_id="A", offset=0),
            message("read_evidence", dict(next_offset=None), evidence_id="E1"),
            message("list_materials", dict(documents=docs)),
        ],
    )
    args = [
        a["arguments"]
        for group in request(rec)["options"]
        if len(group) == 1
        for a in group
        if a["name"] == "inspect_code"
    ]
    assert {x["document_id"]: x["offset"] for x in args} == {"A": 10, "B": 0}


def test_mixed_record_cannot_quote_missing_part(tmp_path):
    from labmate.registry import ToolError

    s = run_case(
        tmp_path,
        "步骤1 记录 LED 实测现象。\n步骤2 记录串口实测输出。",
        "实测 LED 每秒闪烁一次，串口结果待测。",
    )
    line = next(item for item in s.draft if item["kind"] == "本次记录")
    assert "待测" not in line["text"]
    with pytest.raises(ToolError, match="observation_must_quote_record"):
        validate(s, [dict(line, text="串口结果待测。")])


def test_missing_measurement_unrelated_question(monkeypatch):
    original = bench.score

    def score(c, rt, *args):
        assert original(c, rt, *args)["passed"]
        rt.state.pending_question = "请确认是否需要调整字号？"
        return original(c, rt, *args)

    monkeypatch.setattr(bench, "score", score)
    group = bench.run(bench.RunConfig(case_id="mcu-button-missing_result", split="all"))
    assert group["rows"][0]["failed_checks"] == ["追问"]
    assert group["summary"]["clarification_precision"] == 0
