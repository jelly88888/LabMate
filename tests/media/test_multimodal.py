"""合成图像、录屏与工程覆盖真实解析路径；仅视觉模型协议采用隔离替身。"""

import io

import av
import pytest
from docx import Document
from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw, ImageFont
from pptx import Presentation

from labmate.actions import Workspace
from labmate.api.media import mount_media
from labmate.api.tasks import Tasks
from labmate.course import courses
from labmate.domain import SessionState
from labmate.knowledge import Library
from labmate.media import VisualRequest, inspect_visual
from labmate.media.ocr import VERSION, cache_ocr, extract, pdf_image
from labmate.media.project import inspect_project, inspect_source
from labmate.media.video import sample_video
from labmate.registry import ToolError


def folder(root):
    path = root / "courses" / "mcu" / "jobs" / "01"
    path.mkdir(parents=True)
    return path


def lib(root):
    return Library(root, courses()["mcu"], "01", False)


def img():
    image = Image.new("RGB", (540, 120), "white")
    ImageDraw.Draw(image).text(
        (20, 25), "UART 115200", font=ImageFont.load_default(size=48), fill="black"
    )
    return image


def video():
    out = io.BytesIO()
    with av.open(out, mode="w", format="mp4") as movie:
        stream = movie.add_stream("mpeg4", rate=10)
        stream.width = 96
        stream.height = 64
        stream.pix_fmt = "yuv420p"
        for frame in range(20):
            image = Image.new("RGB", (96, 64), "white" if (frame // 5) % 2 else "black")
            for packet in stream.encode(av.VideoFrame.from_image(image)):
                movie.mux(packet)
        for packet in stream.encode():
            movie.mux(packet)
    return out.getvalue()


class FixtureOCR:
    name = VERSION

    def read(self, raw):
        polygon = [[0, 0], [70, 0], [70, 30], [0, 30]]
        return [
            [polygon, "采样率 500 Hz", 0.91],
            [polygon, "UART", 0.88],
            [polygon, "password=redact_me", 0.99],
        ]


def test_ocr_confidence_redaction_and_change(tmp_path):
    path = folder(tmp_path) / "a.png"
    img().save(path)
    scope = lib(tmp_path)
    key = next(iter(scope.docs))
    record = extract(scope, key, provider=FixtureOCR())
    assert record["regions"][0]["needs_review"] and not record["regions"][1]["needs_review"]
    assert "redact_me" not in str(record)
    cache_ocr(scope, record)
    evidence = [e for e in lib(tmp_path).parts.values() if e.extraction_method == "ocr"]
    assert (
        len(evidence) == 3
        and evidence[0].content.startswith("待确认")
        and evidence[0].metadata["polygon"][1] == [70, 0]
    )
    Image.new("RGB", (20, 30), "white").save(path)
    with pytest.raises(ToolError, match="material_changed"):
        extract(scope, key, provider=FixtureOCR())
    assert not any(e.extraction_method == "ocr" for e in lib(tmp_path).parts.values())


def test_scanned_pdf(tmp_path):
    img().save(folder(tmp_path) / "test.pdf", format="PDF")
    scope = lib(tmp_path)
    key = next(iter(scope.docs))
    assert scope.docs[key].parse_status == "partial"
    assert pdf_image(scope, key, 1).startswith(b"\x89PNG")
    with pytest.raises(ToolError, match="invalid_page"):
        pdf_image(scope, key, 2)
    record = extract(scope, key, page=1, provider=FixtureOCR())
    assert record["page_number"] == 1
    cache_ocr(scope, record)
    assert all(e.page_number == 1 for e in lib(tmp_path).parts.values())


def test_ocr_real_api(tmp_path, monkeypatch):
    img().save(folder(tmp_path) / "uart.png")
    tasks = Tasks(tmp_path)
    app = FastAPI()
    mount_media(app, tasks)
    doc = next(iter(lib(tmp_path).docs.values()))
    body = {
        "course_id": "mcu",
        "job": "01",
        "version": doc.file_hash,
        "document_id": doc.document_id,
    }
    with TestClient(app) as client:
        assert client.post("/api/media/ocr", json={**body, "version": "old"}).status_code == 409
        assert client.post("/api/media/ocr", json={**body, "job": "02"}).status_code == 404
        # 模拟识别进程异常退出，宿主仍应能响应下一次真实识别请求。
        import subprocess

        def crashed(*args, **kwargs):
            raise subprocess.CalledProcessError(-1073741819, "ocr")

        with monkeypatch.context() as patch:
            patch.setattr("labmate.native_worker.subprocess.run", crashed)
            assert client.post("/api/media/ocr", json=body).status_code == 422
        response = client.post("/api/media/ocr", json=body)
        assert response.status_code == 200
        regions = response.json()["regions"]
        assert "115200" in "".join(x["raw_text"].replace(" ", "") for x in regions)
        assert all(len(x["polygon"]) == 4 and 0 <= x["confidence"] <= 1 for x in regions)
    tasks.close()


def test_presentation_and_word_anchors(tmp_path):
    path = folder(tmp_path)
    image = path / "label.png"
    img().save(image)
    report = Document()
    report.add_heading("实验一", 1)
    report.add_heading("步骤2", 2)
    report.add_table(1, 1).cell(0, 0).text = "采样率"
    report.add_paragraph("fs = 500")
    report.add_picture(str(image))
    report.save(path / "guide.docx")
    slides = Presentation()
    slides.slides.add_slide(slides.slide_layouts[6])
    slide = slides.slides.add_slide(slides.slide_layouts[6])
    slide.shapes.add_picture(str(image), 0, 0)
    slide.shapes.add_table(1, 1, 0, 0, 1000000, 500000).table.cell(0, 0).text = "脚位"
    slides.save(path / "deck.pptx")
    scope = lib(tmp_path)
    by_type = {d.file_type: d for d in scope.docs.values()}
    word = by_type[".docx"]
    assert word.metadata["assets"][0]["anchors"][0]["location"].startswith("段落")
    assert next(p for p in word.content if p.content == "采样率").metadata["headings"] == [
        "实验一",
        "步骤2",
    ]
    assert next(p for p in word.content if "=" in p.content).metadata["formula_context"] == "采样率"
    deck = by_type[".pptx"]
    assert deck.metadata["assets"][0]["slide_number"] == 2
    assert any(p.content == "脚位" and p.slide_number == 2 for p in deck.content)


def test_video_order_dedup_period():
    data = video()
    report, frames = sample_video(data, ".mp4", 0.1)
    assert report["fps"] == 10 and report["period_s"] is None
    assert len(frames) == 4 and [f["time_s"] for f in report["frames"]] == [0, 0.5, 1, 1.5]
    assert [x["change"] for x in report["events"]] == ["画面变亮", "画面变暗", "画面变亮"]
    slow, _ = sample_video(data, ".mp4", 1, "interval")
    assert len(slow["frames"]) == 1 and slow["period_s"] is None
    truncated, _ = sample_video(data, ".mp4", 1, "scene", limit=2)
    assert truncated["truncated"]


def test_multi_vision_preserves_uncertainty(tmp_path):
    path = folder(tmp_path)
    (path / "demo.mp4").write_bytes(video())
    (path / "main.c").write_text("int main(){return 0;}", "utf8")
    scope = lib(tmp_path)
    key = next(k for k, d in scope.docs.items() if d.file_type == ".mp4")
    code = next(e for e in scope.parts.values() if e.source_type == "source_code")
    state = SessionState(
        task_id="a", course_id="mcu", experiment_id="01", demo=False, user_request="检查视频"
    )

    class Vision:
        def inspect_many(self, images, instruction):
            assert len(images) == 2 and "main()" in instruction and "0.500s" in instruction
            return "LED 周期 1 秒"

    ctx = Workspace(state, scope, Vision())
    ctx.collect([code])
    query = VisualRequest(
        document_id=key,
        asset=0,
        compare=[{"document_id": key, "asset": 1}],
        code_ids=[code.evidence_id],
    )
    output = inspect_visual(ctx, query)
    fact = output["evidence"][-1]
    assert output["analysis"] == "comparison" and fact["metadata"]["needs_review"]
    assert code.evidence_id in fact["metadata"]["parents"] and fact["content"].startswith("待确认")
    query.asset = 2
    with pytest.raises(ToolError, match="time_order"):
        inspect_visual(ctx, query)


def test_static_cross_file(tmp_path):
    path = folder(tmp_path)
    (path / "main.c").write_text('#include "led.h"\nint main(void) {\n  led_toggle();\n}', "utf8")
    (path / "led.c").write_text("void led_toggle(void) {\n  int delay = 300;\n}", "utf8")
    (path / "board.ioc").write_text("Mcu.Name=STM32\nPA5.Signal=GPIO_Output", "utf8")
    (path / "demo.uvprojx").write_text(
        "<Project><FilePath>../../outside/user.c</FilePath></Project>", "utf8"
    )
    (path / "calc.m").write_text("% 采样率说明\nfunction y = calc(x)\nfs = 500;\ny=fft(x);", "utf8")
    scope = lib(tmp_path)
    result = inspect_project(scope, ["设置采样率"])
    assert result["references"][0]["definition"]["path"] == "task/led.c"
    by_path = {d["path"]: d for d in result["files"]}
    assert by_path["task/main.c"]["entries"] == [2] and by_path["task/main.c"]["dependencies"] == [
        "led.h"
    ]
    assert by_path["task/calc.m"]["requirements"] == ["设置采样率"]
    assert "FilePath=user.c" in by_path["task/demo.uvprojx"]["configuration"]
    assert "Mcu.Name=STM32" in by_path["task/board.ioc"]["configuration"]
    assert any(
        e.content.startswith("% 采样率说明") and e.metadata["function"] == "calc"
        for e in scope.parts.values()
    )


def test_python_static():
    raw = 'import os\ndef launch():\n    raise Exception("never")\nif __name__=="__main__":\n    launch()'
    result = inspect_source(raw, ".py")
    assert result["entries"] == [4] and result["dependencies"] == ["os"]
    assert result["functions"][0]["name"] == "launch"
    assert inspect_source("def invalid:", ".py")["warning"]
