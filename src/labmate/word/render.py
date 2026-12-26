"""将有来源的内容写入模板，保留受保护结构，按区块记录修改范围。"""

import io
import re
from collections import Counter
from copy import deepcopy
from typing import Literal

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH as Align
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Inches, Pt, RGBColor
from docx.text.paragraph import Paragraph
from lxml import etree
from pydantic import BaseModel, ConfigDict, Field

from ..analysis import fft_facts, local
from ..draft import validate
from ..registry import ToolError
from ..revisions import classify
from .template import (
    StyleProfile,
    digest,
    fresh,
    load_docx,
    profile,
    scan,
    set_font,
    source,
    suggest,
)


class WordOptions(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    mode: Literal["free", "template", "style"] = "free"
    document_id: str = ""
    mapping: dict[str, str] = Field(default_factory=dict, max_length=60)
    style: StyleProfile | None = None
    code_section: str = ""
    images: dict[str, str] = Field(default_factory=dict, max_length=24)
    include_table: bool = False
    base_version: str = ""
    # 指定局部编辑时必须明确选择基准版本与目标区块。
    block: str = ""
    note: str = Field("", max_length=3000)
    replacement: str = ""
    protected: list[str] = Field(default_factory=list, max_length=60)


def available_images(s):
    return {
        k: ev
        for k, ev in s.evidence.items()
        if local(s, ev)
        and ev.source_type in {"screenshot", "video", "experiment_result"}
        and ev.metadata.get("asset") is not None
        and k not in s.stale_ids
    }


def sections_for(s, lib):
    sections = list(dict.fromkeys([*lib.course.sections, *(x["section"] for x in s.draft)]))
    if not any(re.search("思考|习题", n) for n in sections) and any(
        classify(e.content) == "exercise" and local(s, e) for e in s.evidence.values()
    ):
        sections.insert(max(0, len(sections) - 1), "习题解答")
    return sections


def prepare(s, lib, opt):
    sections = sections_for(s, lib)
    if opt.include_table and opt.mode != "template" and "要求核对表" not in sections:
        sections.append("要求核对表")
    style = StyleProfile()
    template_hash = ""
    if opt.mode != "free":
        raw = source(lib, opt.document_id, opt.mode)
        template_hash = digest(raw)
        ref = load_docx(raw)
        if opt.mode == "style":
            style = opt.style or profile(ref, sections)
            if set(style.sections) - set(sections):
                raise ValueError("历史风格只能调整当前报告已有章节")
            sections = list(dict.fromkeys([*style.sections, *sections]))
    title = f"{lib.course.name}实验报告（实验 {lib.job}）"
    if s.demo:
        title += "  教学示例"
    doc = ref if opt.mode == "template" else fresh(title, sections, style)
    slots = scan(doc, sections)
    opts = {**suggest(slots, sections), **opt.mapping}
    mapping = {k: v for k, v in opts.items() if v}
    if set(mapping) - set(sections) or set(mapping.values()) - {slot.key for slot in slots}:
        raise ValueError("请刷新文档结构并重新选择章节映射")
    return doc, slots, style, sections, mapping, template_hash


def build_blocks(s, lib, opt, sections):
    items = []

    def add(section, kind, text, refs, **extra):
        items.append(
            dict(id=f"b{len(items) + 1}", section=section, kind=kind, text=text, refs=refs, **extra)
        )

    code_section = opt.code_section or next(
        (n for n in sections if "代码" in n or "程序" in n), lib.course.sections[-1]
    )
    if code_section not in sections:
        raise ValueError("程序插入位置无效")
    for row in s.draft:
        evidence = [s.evidence[k] for k in row["evidence_ids"]]
        if row["kind"] == "待确认" and any(e.metadata.get("asset") is not None for e in evidence):
            continue
        if row["kind"] == "程序预期" and row["text"].startswith("静态代码摘录"):
            continue
        kind = row["kind"]
        text = row["text"]
        if kind == "计算" and "spacing_hz" in evidence[0].metadata:
            kind = "公式"
        section = code_section if kind == "程序预期" else row["section"]
        if re.match(r"^(?:习题|思考题)\s*\d+.*(?:解答|答[案复]?)\s*[：:]", text):
            section = next((x for x in sections if "思考" in x or "习题" in x), section)
        if kind == "要求":
            req = next((r for r in s.task_requirements if r.description == text), None)
            if req and req.output_section in sections:
                section = req.output_section
        if kind == "要求" and re.match(r"^(?:习题|思考题)", text):
            section = next((n for n in sections if re.search("思考|习题", n)), section)
        add(section, kind, text, row["evidence_ids"])
    for k, e in s.evidence.items():
        if e.source_type == "source_code" and local(s, e) and k not in s.stale_ids:
            add(code_section, "代码", e.content, [k])
        if (
            e.source_type in {"user_statement", "experiment_result"}
            and local(s, e)
            and k not in s.stale_ids
            and classify(e.content) == "exercise"
            and not any(k in item["refs"] and e.content in item["text"] for item in items)
        ):
            section = next((x for x in sections if "思考" in x or "习题" in x), sections[-1])
            add(section, "习题解答", e.content, [k])
    allowed = available_images(s)
    if set(opt.images) - set(allowed):
        raise ValueError("截图必须来自本次已读取的证据")
    for n, (key, section) in enumerate(opt.images.items(), 1):
        if section not in sections:
            raise ValueError("图片章节无效")
        add(section, "图片", allowed[key].file_path.split("/")[-1], [key], number=n)
    if opt.include_table and s.task_requirements:
        add(
            sections[-1],
            "核对表",
            "要求核对",
            [],
            rows=[[r.description, r.status] for r in s.task_requirements],
        )
    return items


def patch_blocks(s, previous, opt, sections):
    """每次修改一个区块。旧版块来自本机元数据，不接受浏览器提交任意证据正文。"""
    items = deepcopy(previous["blocks"])
    if opt.block == "code":
        if opt.code_section not in sections or not any(b["kind"] == "代码" for b in items):
            raise ValueError("缺少代码或目标章节")
        for b in items:
            if b["kind"] == "代码":
                b["section"] = opt.code_section
    elif opt.block.startswith("section:"):
        section = opt.block.removeprefix("section:")
        if section not in sections or not opt.note:
            raise ValueError("请选择章节并填写补充说明")
        items.append(
            dict(id=f"b{len(items) + 1}", section=section, kind="作者补充", text=opt.note, refs=[])
        )
    else:
        b = next((b for b in items if b["id"] == opt.block), None)
        if not b:
            raise ValueError("请指定本版可编辑区块")
        if b["kind"] == "图片":
            ev = available_images(s).get(opt.replacement)
            if not ev:
                raise ValueError("替换图必须为当前已读图像证据")
            b.update(text=ev.file_path.split("/")[-1], refs=[opt.replacement])
        elif b["kind"] in {"代码", "公式", "核对表", "要求"} or not opt.note:
            raise ValueError("请通过任务更新原始依据，或直接补充本节")
        else:
            b.update(kind="作者修订", text=opt.note, refs=[])
    if opt.note and (
        re.search(
            r"实测|测得|实际(?:观察|结果)|观察到|实验证明|录得|运行结果|[0-9.]+\s*(?:[kM]?Hz|ms|mV|μs)",
            opt.note,
            re.I,
        )
    ):
        raise ValueError("新实测或参数请先通过任务补充记录并恢复核查")
    return items


def check_refs(s, lib, items):
    refs = {key for b in items for key in b["refs"]}
    queue = list(refs)
    while queue:
        key = queue.pop()
        ev = s.evidence.get(key)
        if not ev or key in s.stale_ids:
            raise ValueError("部分引用已经失效，请恢复任务重新核查")
        if ev.source_type in {"historical_report", "template"}:
            raise ValueError("历史报告及模板不得作为本次实验的正文依据")
        if ev.document_id in s.manifest and (
            key not in lib.parts or lib.parts[key].file_hash != ev.file_hash
        ):
            raise ValueError("引用的文件已更换或移除，请恢复任务重新核查")
        for parent in ev.metadata.get("parents", []):
            if parent not in refs:
                refs.add(parent)
                queue.append(parent)
    return sorted(refs)


def fingerprint(element):
    return digest(etree.tostring(element, method="c14n", exclusive=True))


def protected_parts(doc):
    # 仅检查原有页眉页脚，访问不存在的 header 属性可能创建新部件。
    return (
        [fingerprint(x) for x in doc._element.xpath(".//w:sectPr")],
        {
            str(p.partname): digest(p.blob)
            for p in doc.part.package.parts
            if re.match(r"/word/(?:header|footer)", str(p.partname))
        },
        [fingerprint(x) for x in doc._element.xpath(".//w:tblPr | .//w:tblGrid | .//w:tcPr")],
    )


def replace_marker(p, marker, value):
    """跨多个 run 抹去标记，保留首尾文字和原始 rPr。"""
    start = p.text.find(marker)
    if start < 0:
        raise ValueError("模板占位符位置发生变化")
    end = start + len(marker)
    offset = 0
    for run in p.runs:
        text = run.text
        stop = offset + len(text)
        if stop > start and offset < end:
            if run._r.xpath("./w:drawing | ./w:fldChar | ./w:instrText"):
                raise ValueError("请将占位符放在单独的普通文本段落内")
            run.text = (
                text[: max(0, start - offset)]
                + (value if offset <= start < stop else "")
                + text[max(0, end - offset) :]
            )
        offset = stop


def append_formula(p, b, ev):
    meta = ev.metadata
    eq = OxmlElement("m:oMath")

    def value(parent, text):
        run = OxmlElement("m:r")
        t = OxmlElement("m:t")
        t.text = text
        run.append(t)
        parent.append(run)

    value(eq, "Δf = ")
    fraction = OxmlElement("m:f")
    for name, num in [("num", meta["sample_rate_hz"]), ("den", meta["fft_points"])]:
        node = OxmlElement("m:" + name)
        value(node, f"{num:g}")
        fraction.append(node)
    eq.append(fraction)
    value(eq, f" = {meta['spacing_hz']:.9g} Hz")
    p._p.append(eq)


def table(doc, rows, width):
    result = doc.add_table(rows=1, cols=2)
    result.autofit = False
    for i, part in enumerate([0.73, 0.27]):
        result.columns[i].width = Inches(width * part)
    first = result.rows[0]._tr.get_or_add_trPr()
    first.append(OxmlElement("w:tblHeader"))
    for i, pair in enumerate([["要求", "核查结果"], *rows]):
        row = result.rows[0] if i == 0 else result.add_row()
        for j, cell in enumerate(row.cells):
            cell.width = result.columns[j].width
            para = cell.paragraphs[0]
            run = para.add_run(pair[j])
            run.bold = i == 0
            run.font.size = Pt(10)
            para.paragraph_format.keep_with_next = i == 0
            bg = OxmlElement("w:shd")
            bg.set(qn("w:fill"), "DCEAE7" if i == 0 else "F3F6F6" if i % 2 else "FFFFFF")
            cell._tc.get_or_add_tcPr().append(bg)
    return result._tbl


def write_slot(doc, slot, items, s, lib, style):
    p = slot.paragraph
    last = p._p
    written = []

    def after(node):
        nonlocal last
        last.addnext(node)
        last = node
        written.append(node)

    def paragraph():
        el = OxmlElement("w:p")
        if slot.kind != "标题后" and p._p.pPr is not None:
            props = deepcopy(p._p.pPr)
            for section in list(props.xpath("./w:sectPr")):
                props.remove(section)
            el.append(props)
        after(el)
        return Paragraph(el, p._parent)

    first = True
    if slot.marker:
        first_item = items[0]
        inline = first_item["kind"] not in {"图片", "公式", "核对表", "代码"}
        replace_marker(p, slot.marker, display(first_item) if inline else "")
        if inline:
            items = items[1:]
        first = False
        written.append(p._p)
    for b in items:
        kind = b["kind"]
        if kind == "核对表":
            after(table(doc, b["rows"], slot.width))
            if p._p.getparent().tag == qn("w:tc"):
                paragraph()
            first = False
            continue
        if first and slot.kind in {"空段落", "单元格"}:
            q = p
            written.append(q._p)
        else:
            q = paragraph()
        first = False
        if kind == "图片":
            ev = s.evidence[b["refs"][0]]
            raw = lib.image(ev.document_id, ev.metadata["asset"])[2]
            from PIL import Image

            with Image.open(io.BytesIO(raw)) as im:
                width = min(slot.width, 5.0, im.width / 90, 3.4 * im.width / im.height)
            q.alignment = Align.CENTER
            q.paragraph_format.keep_with_next = True
            q.add_run().add_picture(io.BytesIO(raw), width=Inches(width))
            caption = paragraph()
            caption.alignment = Align.CENTER
            cap = caption.add_run(f"{style.caption}{b['number']}  {b['text']}")
            cap.font.size = Pt(10)
        elif kind == "公式":
            append_formula(q, b, s.evidence[b["refs"][0]])
        elif kind == "代码":
            run = q.add_run(b["text"])
            set_font(run.font, run._r, style.code_font, 10)
            q.paragraph_format.line_spacing = 1.1
        else:
            run = q.add_run(display(b))
            if slot.kind != "标题后" and p.runs and p.runs[0]._r.rPr is not None:
                run._r.insert(0, deepcopy(p.runs[0]._r.rPr))
            if kind.startswith("作者"):
                run.font.color.rgb = RGBColor(0x5D, 0x45, 0x25)
    return written


def display(b):
    prefix = {
        "作者修订": "作者修订（待核对）  ",
        "作者补充": "作者补充（待核对）  ",
        "待确认": "待确认  ",
        "程序预期": "程序预期  ",
        "参考": "课程参考  ",
    }
    return prefix.get(b["kind"], "") + b["text"]


def render_report(s, lib, options=None, *, previous=None):
    """返回 DOCX 字节和可持久化的质检记录，不直接在磁盘写入。"""
    opt = options or WordOptions()
    if (s.course_id, s.experiment_id, s.demo) != (lib.course.course_id, lib.job, lib.demo):
        raise ValueError("任务与材料范围不一致")
    if not s.draft or not s.cited:
        raise ValueError("请先生成并校验报告草稿")
    try:
        validate(s, s.draft)
    except ToolError:
        raise ValueError("草稿引用或证据类型未通过检查") from None
    if bool(previous) != bool(opt.base_version):
        raise ValueError("请指定对应的基准版本")
    if previous and previous["task_id"] != s.task_id:
        raise ValueError("不能跨任务修改文档")
    layout = WordOptions.model_validate(previous["layout"]) if previous else opt
    doc, slots, style, sections, mapping, template_hash = prepare(s, lib, layout)
    if previous and (previous["template_hash"] != template_hash or previous["mapping"] != mapping):
        raise ValueError("模板或结构已经变化，请生成新的完整版本")
    if previous:
        items = patch_blocks(s, previous, opt, sections)
    else:
        items = build_blocks(s, lib, opt, sections)
    assigned = [b for b in items if b["section"] in mapping]
    if not assigned:
        raise ValueError("未找到有效填写位置，请先映射含正文的章节")
    refs = check_refs(s, lib, assigned)
    if previous:
        old = {b["id"]: b for b in previous["blocks"]}
        changed = [b for b in items if b != old.get(b["id"])]
        touched = {b["section"] for b in changed} | {
            old[b["id"]]["section"] for b in changed if b["id"] in old
        }
        if not changed or touched - set(mapping):
            raise ValueError("修改无变化或目标章节尚未映射")
        if touched.intersection(set(opt.protected) | set(previous.get("protected", []))):
            raise ValueError("不能改动受保护章节")
    else:
        touched = {b["section"] for b in assigned}
    before = protected_parts(doc)
    grouped = {}
    for b in assigned:
        grouped.setdefault(mapping[b["section"]], []).append(b)
    active = [x for x in slots if x.key in grouped]
    # 只有程序创建的空章节可以折叠。教师原件中的空栏目一律保留。
    if layout.mode != "template":
        number = 0
        for slot in slots:
            if slot.key in grouped and style.numbering:
                number += 1
                slot.paragraph.text = f"{number}. {slot.title}"
            if slot.key not in grouped:
                node = slot.paragraph._p
                node.getparent().remove(node)
    if len({x.paragraph._p for x in active}) != len(active):
        raise ValueError("同一段的多个填写位置无法独立保护，请将各占位符分段")
    writable = {x.paragraph._p for x in active if x.kind != "标题后"}
    untouched = {p: fingerprint(p) for p in doc._element.xpath(".//w:p") if p not in writable}
    written = {}
    for slot in active:
        nodes = write_slot(doc, slot, grouped[slot.key], s, lib, style)
        written[slot.key] = [fingerprint(x) for x in nodes]
    if previous:
        for key in set(previous["slot_hashes"]) | set(written):
            if key not in {mapping[title] for title in touched} and previous["slot_hashes"].get(
                key
            ) != written.get(key):
                raise ValueError("未指定区域发生变化，已中止导出")
    if any(fingerprint(p) != sig for p, sig in untouched.items()):
        raise ValueError("模板保护段落发生变化")
    buffer = io.BytesIO()
    doc.save(buffer)
    data = buffer.getvalue()
    final = Document(io.BytesIO(data))
    after = protected_parts(final)
    if before[:2] != after[:2] or not (Counter(before[2]) <= Counter(after[2])):
        raise ValueError("模板页面、页眉页脚或表格结构发生变化")
    warnings = [*s.missing_information]
    for requirement in s.task_requirements:
        if requirement.source_reference in s.evidence and not any(
            requirement.description in b["text"] for b in assigned
        ):
            warnings.append("正文中未找到原题：" + requirement.description[:70])
        if "screenshot" in requirement.required_evidence and not any(
            b["kind"] == "图片" and set(b["refs"]).intersection(requirement.linked_evidence)
            for b in assigned
        ):
            warnings.append("请补齐对应截图：" + requirement.description[:70])
    missing = sorted({b["section"] for b in items} - set(mapping))
    if missing:
        warnings.append("以下章节尚未映射，未写入副本：" + "、".join(missing))
    if any(b["kind"].startswith("作者") for b in assigned):
        warnings.append("作者补充与修订须人工核对，未作为新的实测证据。")
    if available_images(s) and not any(b["kind"] == "图片" for b in assigned):
        warnings.append("当前有图像材料，尚未绑定图片。")
    if any(b["kind"] == "图片" for b in assigned):
        warnings.append("请核对图文语义和截图顺序，单张截图不能证明动态行为。")
    if any(b["kind"] == "代码" for b in items) and not any(b["kind"] == "代码" for b in assigned):
        warnings.append("程序代码没有可用位置。")
    if any(
        b["kind"] == "代码" and "程序" not in b["section"] and "代码" not in b["section"]
        for b in assigned
    ):
        warnings.append("代码位于非默认章节，请核对老师指定位置。")
    for b in assigned:
        if b["kind"] == "公式":
            ev = s.evidence[b["refs"][0]]
            facts = fft_facts(s.evidence.values())
            if (
                not facts["fft_points"]
                or not facts["sample_rate_hz"]
                or abs(ev.metadata["spacing_hz"] - facts["sample_rate_hz"] / facts["fft_points"])
                > 1e-10
                or "Hz" not in ev.content
            ):
                raise ValueError("FFT 公式、单位或输入参数不一致")
    return data, dict(
        task_id=s.task_id,
        revision=s.revision,
        preserved=True,
        protected=sorted(
            set(opt.protected) | set(previous.get("protected", []) if previous else [])
        ),
        warnings=warnings,
        blocks=items,
        mapping=mapping,
        layout=layout.model_copy(update={"style": style}).model_dump(),
        template_hash=template_hash,
        slot_hashes=written,
        changed=sorted(touched),
        sha256=digest(data),
        refs=refs,
        sources={
            k: {"file": s.evidence[k].file_path, "location": s.evidence[k].location} for k in refs
        },
    )
