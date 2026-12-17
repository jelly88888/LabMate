"""必须对本次联网显式选择 SEND 才会调用真实服务。只构造固定的模拟文本。"""

import os

import pytest

from labmate.config import Settings
from labmate.materials import Catalog
from labmate.models import Status
from labmate.providers.openai import OpenAIProvider
from labmate.runtime import Runtime


@pytest.mark.live
@pytest.mark.skipif(os.getenv("LABMATE_LIVE_CONFIRM") != "SEND", reason="未明确授权本次真实请求")
def test_live_synthetic_task(tmp_path):
    folder = tmp_path / "synthetic"
    folder.mkdir()
    (folder / "task.md").write_text(
        "模拟教学要求：提供实测记录。当前只提供要求，未提供任何实测记录。", encoding="utf-8"
    )
    settings = Settings.load()
    provider = OpenAIProvider(settings, confirmed=True)
    runtime = Runtime(
        Catalog(folder, "demo"),
        "检查材料完整性，直接提交材料不足的核查报告。",
        provider,
        runs=tmp_path / "runs",
        max_steps=settings.max_steps,
    )
    state = runtime.run()
    assert state.task_status == Status.COMPLETED
    assert state.evidence and state.final_result.verdict == "insufficient"
