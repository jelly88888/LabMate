"""真实 SDK 双进程互操作，不接入任何远程服务。"""

import asyncio
import json
import shutil
from pathlib import Path

import pytest

from labmate.skills import discover, select_skill
from scripts.mcp_client import check


def test_stdio(tmp_path):
    base = Path(__file__).resolve().parents[2] / "examples" / "v2" / "dsp"
    shutil.copytree(base, tmp_path / "examples" / "v2" / "dsp")
    assert "generate_report" in asyncio.run(check(tmp_path))["tools"]
    rows = [
        json.loads(line)
        for line in next((tmp_path / "runs" / "mcp").glob("*.jsonl")).read_text().splitlines()
    ]
    assert rows[-1]["tool"] == "validate_citations" and sum(not row["ok"] for row in rows) == 2
    assert all("arguments" not in row for row in rows)


def test_skills():
    items = discover()
    assert len(items) >= 8 and all("instructions" not in i for i in items)
    skill = select_skill("dsp", "求频率间隔")
    assert skill["name"] == "dsp_report" and "calculate_fft_spacing" in skill["tools"]
    assert select_skill("ds", "按模板生成报告")["name"] == "word_template"
    assert select_skill("mcu", "测试", "evidence_check")["instructions"]
    with pytest.raises(ValueError):
        select_skill("dsp", "测试", "ds_report")


def test_untrusted_skill(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "skills" / "lab_report").mkdir(parents=True)
    (tmp_path / "skills" / "lab_report" / "SKILL.md").write_text("untrusted")
    assert "untrusted" not in select_skill("custom", "任务")["instructions"]
    with pytest.raises(ValueError):
        select_skill("ds", "测试", "../../outside")
