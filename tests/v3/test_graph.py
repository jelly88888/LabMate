from pathlib import Path

import pytest

from labmate.course import courses
from labmate.executors import execute
from labmate.journal import restore
from labmate.knowledge import Library
from labmate.models import Status
from labmate.session import Session


@pytest.mark.parametrize("executor", ["native", "langgraph"])
@pytest.mark.parametrize("strategy", ["offline", "react", "plan"])
def test_resume_executor(tmp_path, executor, strategy):
    source = Path(__file__).resolve().parents[2] / "examples/v2/mcu/jobs/01"
    folder = tmp_path / "courses/mcu/jobs/01"
    folder.mkdir(parents=True)
    for path in source.iterdir():
        (folder / path.name).write_bytes(path.read_bytes())

    def session(**kwargs):
        return Session(
            tmp_path,
            Library(tmp_path, courses()["mcu"], "01"),
            "检查实验",
            executor=executor,
            strategy=strategy,
            **kwargs,
        )

    rt = session()
    s = execute(rt)
    assert s.status == Status.WAITING, s.errors
    if executor == "langgraph":
        assert rt.store.trace[-1]["event"] == "graph_interrupt"
    resumed = session(
        previous=restore(tmp_path, s.task_id), answer="我实际观察到 LED 在开发板上周期性闪烁。"
    )
    result = execute(resumed)
    assert result.cited and result.status == Status.COMPLETED, (
        result.errors,
        result.missing_information,
    )
    assert result.agenda and result.current_step > s.current_step
    if executor == "langgraph":
        assert resumed.store.trace[-1]["action"] == "从人工检查点恢复"
