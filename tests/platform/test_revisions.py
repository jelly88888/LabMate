import json

import pytest

from labmate.context import compact
from labmate.domain import SessionState
from labmate.revisions import classify, parse


@pytest.mark.parametrize(
    "text,label",
    [
        ("我观察到 LED 持续常亮。", "observation"),
        ("我想观察 LED 是否闪烁。", "instruction"),
        ("请分析 LED 为什么不闪烁。", "instruction"),
        ("理论上 LED 应该每 500ms 翻转。", "expectation"),
        ("老师要求观察 LED 是否正常。", "instruction"),
        ("我还没有验证 LED 是否闪烁。", "negation"),
        ("上一次实验中 LED 正常闪烁。", "historical"),
        ("这张截图能证明 LED 闪烁吗？", "question"),
        ("可能实测是 60。", "hypothesis"),
        ("我不确定", "uncertainty"),
    ],
)
def test_intent(text, label):
    assert classify(text) == label
    assert classify(text, True, "observation") == label


@pytest.mark.parametrize(
    "text,kind",
    [
        ("顺便把习题2也做了。", "add"),
        ("总结写得深入一点。", "scope"),
        ("不需要修改实验目的。", "scope"),
        ("请把程序放在运行结果前面。", "scope"),
        ("这次只修改第三部分。", "scope"),
        ("我刚刚说错了，采样率是500Hz。", "correct"),
        ("保持其他内容不变。", "scope"),
        ("不用之前的实验截图了。", "cancel"),
        ("更换第三张截图", "replace"),
        ("新建任务", "new"),
    ],
)
def test_update(text, kind):
    assert parse(text, 2).kind == kind


def test_context_json():
    s = SessionState(
        task_id="example", course_id="ds", experiment_id="06", demo=False, user_request="检查"
    )
    s.messages = [{"role": "system", "content": "规则"}, {"role": "user", "content": "目标"}]
    s.messages.extend(
        [
            {"role": "assistant", "tool_calls": [{"id": "call"}]},
            {"role": "tool", "tool_call_id": "call", "content": json.dumps({"large": "a" * 20000})},
        ]
    )
    s.answers = ["旧反馈" * 4000, "只修改第三题"]
    view = compact(s, 4000)
    assert json.loads(view[2]["content"].split("\n", 1)[1])["latest"] == s.answers[-1]
    assert view[-1]["role"] == "tool" and json.loads(view[-1]["content"])["partial"]
