"""DOCX 结构、教学场景、历史隔离和局部变更测试。"""

import io
import json
import time
from zipfile import ZipFile

import pytest
from docx import Document
from fastapi.testclient import TestClient

from labmate.api.app import create_app
from labmate.word import WordOptions, render_report
from labmate.word.template import digest, load_docx
from scripts.word_examples import (
    example_ds,
    example_dsp,
    example_mcu,
    example_revisions,
    fixtures,
    run,
    template,
)


def test_dsp_template(tmp_path):
    info = example_dsp(tmp_path)
    doc = Document(tmp_path / "DSP13.docx")
    assert "32768" in info["conflict"] and "41.644" in str(info["duration"])
    assert "教师评语" in doc.paragraphs[-1].text and doc._element.xpath(".//m:oMath")
    assert "步骤1" in doc.tables[0].cell(0, 1).text and "{{" not in doc.tables[0].cell(1, 1).text
    assert "信号实验室" in doc.sections[0].header.paragraphs[0].text


def test_mcu_history(tmp_path):
    info = example_mcu(tmp_path)
    assert info["coverage"] == [3, 3] and "常亮" in info["conflict"]
    doc = Document(tmp_path / "MCU06.docx")
    assert len(doc.tables) == 1 and "99876" not in doc._element.xml
    assert doc.paragraphs[1].text.startswith("1. ")


def test_ds(tmp_path):
    assert "STL" in example_ds(tmp_path)["conflict"]
    doc = Document(tmp_path / "DS08.docx")
    assert "O(n)" in doc._element.xml and doc.paragraphs[-1].text == "要求核对表"


def test_local_revision(tmp_path):
    assert example_revisions(tmp_path)["copies"] == 5
    old, new = [json.loads((tmp_path / f"Edit{i}.json").read_text("utf8")) for i in (0, 4)]
    first = old["mapping"]["算法设计"]
    assert new["slot_hashes"][first] == old["slot_hashes"][first] and new["changed"] == ["习题解答"]
    assert len(Document(tmp_path / "Edit4.docx").inline_shapes) == 3
    assert new["protected"] == ["算法设计"]


def test_invalid_template(tmp_path):
    with pytest.raises(ValueError):
        load_docx(b"invalid")
    mock = io.BytesIO()
    with ZipFile(mock, "w") as z:
        z.writestr("word/vbaProject.bin", "")
    with pytest.raises(ValueError):
        load_docx(mock.getvalue())


def test_prevent_out_of_scope(tmp_path):
    fixtures(tmp_path, "ds", "01")
    s, lib = run(tmp_path, "ds", "01", "顺序查找")
    _, q = render_report(s, lib, WordOptions(protected=["程序实现"]))
    for opts in [
        dict(block="code", code_section="时间复杂度"),
        dict(block="section:实验总结", note="我测得 42 Hz"),
        dict(block="unknown", note="test"),
    ]:
        with pytest.raises(ValueError):
            render_report(s, lib, WordOptions(base_version="x", **opts), previous=q)
    with pytest.raises(ValueError):
        render_report(s, lib, WordOptions(images={"outside": "运行结果"}))
    s.stale_ids.extend(q["refs"])
    with pytest.raises(ValueError):
        render_report(s, lib)


def test_word_api(tmp_path):
    folder = fixtures(tmp_path, "dsp", "13")
    source = template(folder)
    before = source.read_bytes()
    with TestClient(
        create_app(tmp_path), base_url="http://127.0.0.1:8000", headers={"x-labmate": "workspace"}
    ) as c:
        uid = c.post(
            "/api/tasks", json={"course_id": "dsp", "job": "13", "request": "核查材料"}
        ).json()["id"]
        base = f"/api/tasks/{uid}"
        assert c.post(base + "/run", json={}).is_success
        for _ in range(400):
            if c.get(base).json()["status"] != "running":
                break
            time.sleep(0.03)
        url = base + "/word"
        did = c.get(url).json()["files"][0]["id"]
        preview = c.get(url, params={"document_id": did}).json()
        assert preview["ready"] and len(preview["slots"]) >= 3
        opts = {"mode": "template", "document_id": did}
        assert c.post(url, params={"revision": 999}, json=opts).status_code == 409
        response = c.post(
            url,
            params={"revision": preview["revision"], "template_hash": preview["hash"]},
            json=opts,
        )
        assert response.is_success, response.text
        result = response.json()
        doc = c.get(url + "/" + result["id"] + "/download")
        assert source.read_bytes() == before and digest(doc.content) == result["sha256"]
        assert doc.content != before and c.get(url + "/bad/download").status_code == 404
