"""在全新隔离目录中生成四组教学报告，不读取用户课程或调用网络。"""

import json
from pathlib import Path
from tempfile import mkdtemp

from docx import Document
from PIL import Image, ImageDraw

from labmate.analysis import fft_facts
from labmate.course import courses
from labmate.journal import restore
from labmate.knowledge import Library
from labmate.models import Status
from labmate.session import Session
from labmate.word import WordOptions, available_images, render_report


def fixtures(root, course, job):
    folder = root / "courses" / course / "jobs" / job
    folder.mkdir(parents=True)
    base = Path(__file__).resolve().parents[1] / "examples" / "v2" / course / "jobs" / "01"
    for p in base.iterdir():
        if p.suffix in (".md", ".m", ".c", ".txt"):
            (folder / p.name).write_bytes(p.read_bytes())
    return folder


def run(root, course, job, request, previous=None, answer=None):
    lib = Library(root, courses(root)[course], job)
    rt = Session(root, lib, request, previous=previous, answer=answer)
    return rt.run(), lib


def template(folder):
    path = folder.parents[1] / "templates" / "原模板.docx"
    path.parent.mkdir(exist_ok=True)
    doc = Document()
    doc.sections[0].header.paragraphs[0].text = "信号实验室   /   模拟教学资料"
    doc.sections[0].footer.paragraphs[0].text = "课程实验记录   ·   留存副本"
    doc.add_heading("医学信号处理   实验十三", 0)
    doc.add_paragraph("请按要求完成各项记录。以下程序放在第二栏内。")
    t = doc.add_table(rows=2, cols=2)
    t.style = "Table Grid"
    t.cell(0, 0).text = "实验步骤"
    t.cell(1, 0).text = "程序代码"
    p = t.cell(1, 1).paragraphs[0]
    p.add_run("{{程序").bold = True
    p.add_run("代码}}")
    doc.add_heading("实验结果与分析", 1)
    doc.add_paragraph()
    doc.add_paragraph("教师评语（留空）")
    doc.save(path)
    return path


def save(folder, name, s, lib, opt=None, previous=None):
    raw, q = render_report(s, lib, opt, previous=previous)
    assert q["preserved"]
    with (folder / (name + ".docx")).open("xb") as f:
        f.write(raw)
    (folder / (name + ".json")).write_text(
        json.dumps(q, ensure_ascii=False, indent=2), encoding="utf8"
    )
    return q


def example_dsp(root):
    folder = fixtures(root, "dsp", "13")
    template(folder)
    (folder / "运行时长记录.txt").write_text("步骤2 运行记录：信号时长 41.644 s。", encoding="utf8")
    s, lib = run(root, "dsp", "13", "核实全长 FFT 并使用指定程序")
    assert s.status == Status.COMPLETED
    facts = fft_facts(s.evidence.values())
    assert (
        facts["display"] == 500 and facts["fft_points"] == 20822 and facts["sample_rate_hz"] == 500
    )
    spacing = next(
        c.result.data["spacing_hz"] for c in s.tool_history if c.name == "calculate_fft_spacing"
    )
    assert abs(spacing - 500 / 20822) < 1e-10
    did = next(k for k, v in lib.docs.items() if v.source_type == "template")
    q = save(
        root,
        "DSP13",
        s,
        lib,
        WordOptions(mode="template", document_id=did, code_section="程序代码"),
    )
    assert "fft(xd)" in Document(root / "DSP13.docx").tables[0].cell(1, 1).text
    assert not q["warnings"], q["warnings"]
    (folder / "冲突运行记录.txt").write_text("实测 FFT 点数为 32768", encoding="utf8")
    bad, _ = run(root, "dsp", "13", "核对冲突")
    assert bad.status == Status.WAITING and any(c.kind == "fft" for c in bad.conflicts)
    return {
        "spacing_hz": spacing,
        "duration": 20822 / 500,
        "conflict": bad.conflicts[0].description,
    }


def example_mcu(root):
    folder = fixtures(root, "mcu", "06")
    (folder / "实验指导书.md").write_text(
        "实验六 定时器\n步骤1 编写定时器中断程序，翻转 LED 电平。\n步骤2 观察并记录开发板 LED 实际现象。\n本章习题\n1. 解释计数器溢出时中断的作用。\n2. 如何配置串口？",
        encoding="utf8",
    )
    (folder / "main.c").write_text(
        "void TIM2_IRQHandler(void) {\n    if (timer_overflow()) {\n        clear_overflow_flag();\n        LED_Toggle();\n    }\n}",
        encoding="utf8",
    )
    (folder / "习题结果.txt").write_text(
        "习题1 解答：溢出触发中断，清除标志并翻转电平。完整亮灭周期对应两次翻转。", encoding="utf8"
    )
    hist = folder.parents[1] / "history"
    hist.mkdir()
    d = Document()
    d.add_heading("一、实验目的", 1)
    d.add_paragraph("对比两个通道的误差。")
    d.add_heading("二、实验总结", 1)
    d.add_paragraph("我在历史实验使用了外部设备，测得 99876 V。")
    d.save(hist / "旧报告.docx")
    goal = "完成全部实验步骤和本章习题1，参考之前实验报告的写法"
    first, _ = run(root, "mcu", "06", goal)
    assert first.status == Status.WAITING and "步骤2" in first.pending_question
    assert len(first.task_requirements) == 3
    s, lib = run(
        root, "mcu", "06", goal, restore(root, first.task_id), "步骤2 我实测 LED 周期性闪烁。"
    )
    assert s.status == Status.COMPLETED, s.missing_information
    assert s.task_id == first.task_id and s.revision == first.revision + 1
    did = next(k for k, v in lib.docs.items() if v.source_type == "historical_report")
    q = save(root, "MCU06", s, lib, WordOptions(mode="style", document_id=did, include_table=True))
    assert "99876" not in str(q) and q["layout"]["style"]["numbering"]
    assert any(b["kind"] == "习题解答" for b in q["blocks"])
    (folder / "实测.txt").write_text("步骤2 我实测 LED 常亮。", encoding="utf8")
    bad, _ = run(root, "mcu", "06", goal)
    assert bad.status == Status.WAITING and any(c.kind == "led" for c in bad.conflicts)
    return {
        "coverage": [len(s.completed_requirements), len(s.task_requirements)],
        "question": first.pending_question,
        "conflict": bad.conflicts[0].description,
    }


def example_ds(root):
    folder = fixtures(root, "ds", "08")
    s, lib = run(root, "ds", "08", "使用 C 分析顺序查找的返回下标和复杂度")
    assert s.status == Status.COMPLETED
    q = save(root, "DS08", s, lib, WordOptions(include_table=True))
    assert all(x in str(q) for x in ("下标 1", "O(n)", "O(1)"))
    assert [2, 5, 9].index(5) == 1
    (folder / "vector.cpp").write_text(
        "#include <vector>\nstd::vector<int> values;", encoding="utf8"
    )
    bad, _ = run(root, "ds", "08", "使用 C")
    assert bad.status == Status.WAITING and any(c.kind == "language" for c in bad.conflicts)
    return {"index": 1, "conflict": bad.conflicts[0].description}


def example_revisions(root):
    folder = fixtures(root, "ds", "09")
    (folder / "老师要求.txt").write_text(
        "步骤1 算法设计 使用 C 实现顺序查找。\n步骤1 程序实现 栏放置程序源代码。\n习题4 解释线性查找的终止条件。",
        encoding="utf8",
    )
    for i in range(1, 5):
        image = Image.new("RGB", (360, 65), "#f3f6f6")
        ImageDraw.Draw(image).text(
            (14, 20), f"Demo {i}   |   search([2,5,9], 5) = 1", fill="#125249", font_size=16
        )
        image.save(folder / f"output{i}.png")
    (folder / "习题结果.txt").write_text("习题4 解答：线性查找依次比较元素。", encoding="utf8")
    s, lib = run(root, "ds", "09", "使用 C 完成报告")
    assert s.cited
    images = list(available_images(s))
    assert len(images) == 4
    q = save(
        root,
        "Edit0",
        s,
        lib,
        WordOptions(images={k: "运行结果" for k in images[:3]}, code_section="测试用例"),
    )
    old = q
    assert q["mapping"]["算法设计"] in q["slot_hashes"]
    row = next(b["id"] for b in q["blocks"] if b["kind"] == "习题解答")
    pic = next(b["id"] for b in q["blocks"] if b.get("number") == 3)
    changes = [
        dict(
            block="section:实验总结",
            note="线性查找的比较次数取决于目标位置。未命中时需要检查整个数组，不能仅凭一次命中的下标估计最坏情况。",
        ),
        dict(block="code", code_section="程序实现"),
        dict(block=pic, replacement=images[3]),
        dict(
            block=row,
            note="习题4 解答：从首元素起顺次比较，首次相等即返回下标，遍历结束仍无相等元素时返回负一。",
        ),
    ]
    for n, patch in enumerate(changes, 1):
        q = save(
            root,
            "Edit" + str(n),
            s,
            lib,
            WordOptions(base_version=str(n), protected=["算法设计"], **patch),
            q,
        )
        assert q["task_id"] == old["task_id"] and "算法设计" not in q["changed"]
    assert images[2] not in q["refs"] and images[2] in old["refs"]
    assert images[3] in q["refs"] and q["sha256"] != old["sha256"]
    return {"copies": 5, "removed_reference": images[2], "new_reference": images[3]}


def main():
    demos = Path(".labmate/demos")
    demos.mkdir(parents=True, exist_ok=True)
    root = Path(mkdtemp(dir=demos, prefix="word-"))
    print(root, flush=True)
    for example in (example_dsp, example_mcu, example_ds, example_revisions):
        print(example.__name__, example(root), flush=True)


if __name__ == "__main__":
    main()
