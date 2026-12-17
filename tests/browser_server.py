"""Playwright 使用临时课程空间，PDF、PPTX、截图均在本机生成。"""

import os
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory

import uvicorn
from PIL import Image, ImageDraw
from pptx import Presentation
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from labmate.api.app import create_app


def fixtures(folder):
    folder.mkdir(exist_ok=True, parents=True)
    pdf = PdfWriter()
    page = pdf.add_blank_page(width=300, height=300)
    font = DictionaryObject(
        {
            NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Helvetica"),
        }
    )
    page[NameObject("/Resources")] = DictionaryObject(
        {NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})}
    )
    stream = DecodedStreamObject()
    stream.set_data(b"BT /F1 12 Tf 20 200 Td (Lab 6 - LED and Timer) Tj ET")
    page.replace_contents(stream)
    pdf.write(folder / "实验指导书.pdf")
    ppt = Presentation()
    slide = ppt.slides.add_slide(ppt.slide_layouts[6])
    slide.shapes.add_textbox(
        0, 0, 3000000, 1000000
    ).text = "STM32 定时器的预分频器对输入时钟进行分频，计数频率为时钟频率除以 PSC + 1。"
    ppt.save(folder / "定时器课件.pptx")
    image = Image.new("RGB", (320, 130), "#213948")
    draw = ImageDraw.Draw(image)
    draw.ellipse((38, 39, 84, 85), fill="#49ceac")
    draw.text((95, 55), "LED A  /  LAB 06   DEMO", fill="white")
    image.save(folder / "实验截图.png")
    (folder / "教师要求.md").write_text(
        "实验六 LED\n步骤1 编写程序，周期性翻转 LED 输出电平。\n步骤2 观察并记录开发板 LED 实际现象。",
        encoding="utf8",
    )
    (folder / "main.c").write_text(
        "void loop(void){ while(1){ LED = !LED; delay_ms(500); } }", encoding="utf8"
    )
    (folder / "运行记录.txt").write_text(
        "模拟教学运行记录：实测 LED 每隔 500 ms 翻转，周期为 1 s。", encoding="utf8"
    )


if __name__ == "__main__":
    for key in list(os.environ):
        if key.startswith(("LABMATE_", "LAB_")):
            os.environ.pop(key)
    project = Path(__file__).resolve().parents[1]
    fixtures(project / "frontend/.vite/fixtures")
    with TemporaryDirectory(prefix="labmate_browser_") as tmp:
        root = Path(tmp)
        shutil.copytree(project / "examples/v2", root / "examples/v2")
        many = root / "courses/mcu/jobs/88"
        many.mkdir(parents=True)
        for i in range(60):
            (many / f"note{i}.txt").write_text(
                f"Sample {i} " + "signal data " * 160, encoding="utf8"
            )
        uvicorn.run(create_app(root), host="127.0.0.1", port=8176, access_log=False)
