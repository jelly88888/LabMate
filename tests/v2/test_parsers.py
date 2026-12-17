import io
import json

import av
import pytest
import xlwt
from docx import Document
from openpyxl import Workbook
from PIL import Image
from pptx import Presentation
from pypdf import PdfWriter

from labmate.course import courses
from labmate.knowledge import Library


@pytest.fixture
def folder(tmp_path):
    path = tmp_path / "courses" / "mcu" / "jobs" / "02"
    path.mkdir(parents=True)
    return path


def library(path):
    return Library(path.parents[3], courses()["mcu"], "02")


def test_structured_and_sheets(folder):
    path = folder / "有 空格的项目"
    path.mkdir()
    (path / "数据.csv").write_text("x,y\n1,3\n3,5\n", encoding="utf8")
    (path / "对象.json").write_text(json.dumps({"key": 1}), encoding="utf8")
    (path / "参数.yaml").write_text("fs: 300", encoding="utf8")
    book = Workbook()
    for row in [["x", "y"], [1, 3], [3, 5]]:
        book.active.append(row)
    book.save(path / "数据.xlsx")
    old = xlwt.Workbook()
    sheet = old.add_sheet("测试")
    for i, row in enumerate([["x", "y"], [1, 3], [3, 5]]):
        for j, value in enumerate(row):
            sheet.write(i, j, value)
    old.save(str(path / "数据.xls"))
    docs = {doc.file_type: doc for doc in library(folder).docs.values()}
    assert docs[".json"].metadata["keys"] == ["key"]
    assert docs[".yaml"].metadata["keys"] == ["fs"]
    for ext in (".xls", ".xlsx", ".csv"):
        summary = docs[ext].metadata["sheets"][0]
        assert summary["rows"] == 2 and summary["columns"] == 2
        assert summary["numeric"][1]["mean"] == 4.0


def test_embedded_images_and_scan(folder):
    png = io.BytesIO()
    Image.new("RGB", (14, 20), "white").save(png, format="PNG")
    word = Document()
    word.add_heading("实验目标", level=1)
    word.add_paragraph("核查来源")
    word.add_picture(io.BytesIO(png.getvalue()))
    word.save(folder / "指导书.docx")
    slides = Presentation()
    slide = slides.slides.add_slide(slides.slide_layouts[6])
    slide.shapes.add_picture(io.BytesIO(png.getvalue()), 0, 0)
    slide.shapes.add_textbox(0, 0, 100, 100).text = "测试"
    slides.save(folder / "讲义.pptx")
    pdf = PdfWriter()
    pdf.add_blank_page(width=100, height=100)
    pdf.write(folder / "空页.pdf")
    lib = library(folder)
    docs = {d.file_type: d for d in lib.docs.values()}
    assert docs[".docx"].content[1].metadata["heading"] == "实验目标"
    assert docs[".pptx"].content[0].slide_number == 1
    for ext in (".docx", ".pptx"):
        doc = docs[ext]
        _, meta, data = lib.image(doc.document_id, 0)
        assert meta["width"] == 14 and data[:2] == b"\xff\xd8"
        assert doc.parse_status == "partial"
    assert docs[".pdf"].parse_status == "partial"


def test_video_keyframe_and_unsupported(folder):
    # 只创建纯色编解码测试帧，不代表实验现象。
    with av.open(str(folder / "模拟色块.mp4"), mode="w") as out:
        stream = out.add_stream("mpeg4", rate=5)
        stream.width = stream.height = 32
        stream.pix_fmt = "yuv420p"
        for i in range(5):
            frame = av.VideoFrame.from_image(Image.new("RGB", (32, 32), (i * 40, 0, 0)))
            for packet in stream.encode(frame):
                out.mux(packet)
        for packet in stream.encode():
            out.mux(packet)
    (folder / "测试.uvprojx").write_text("<Project/>")
    (folder / "图.png").write_bytes(b"not a picture")
    lib = library(folder)
    docs = {d.file_type: d for d in lib.docs.values()}
    assert docs[".uvprojx"].parse_status == "unsupported"
    assert docs[".png"].parse_status == "error"
    doc = docs[".mp4"]
    assert doc.parse_status == "partial" and doc.metadata["assets"]
    assert lib.image(doc.document_id, 0)[1]["width"] == 32


@pytest.mark.parametrize("extension", ["png", "jpeg", "jpg", "webp"])
def test_formats(folder, extension):
    Image.new("RGB", (12, 10)).save(folder / ("测试." + extension))
    doc = next(iter(library(folder).docs.values()))
    assert doc.metadata["assets"][0]["height"] == 10
