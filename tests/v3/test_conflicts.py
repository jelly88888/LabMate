import pytest

from labmate.course import courses
from labmate.knowledge import Library
from labmate.revisions import classify
from labmate.session import Session


def test_missing_result():
    assert classify("没有运行结果。", recorded=True) == "negation"


@pytest.mark.parametrize(
    "course,guide,result,kind",
    [
        ("ds", "要求从 Z 深度优先遍历链图 X-Y-Z，提交程序和输出。", "输出 Z X Y。", "dfs_order"),
        ("mcu", "编写 3 ms 中断程序并记录测量周期。", "实测中断周期为 6 ms。", "period"),
    ],
)
def test_disagreement(tmp_path, course, guide, result, kind):
    folder = tmp_path / "courses" / course / "jobs" / "02"
    folder.mkdir(parents=True)
    (folder / "guide.txt").write_text(guide, encoding="utf8")
    (folder / "result.txt").write_text(result, encoding="utf8")
    s = Session(tmp_path, Library(tmp_path, courses()[course], "02"), "核查实验").run()
    assert any(c.kind == kind for c in s.conflicts)
    assert any(r.status == "存在矛盾" for r in s.task_requirements)
