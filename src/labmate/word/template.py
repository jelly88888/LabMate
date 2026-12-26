"""读取受限的 DOCX 模板，只在明确的槽位填充，历史报告只提取有界的排版特征。"""

import hashlib
import io
import re
from collections import Counter
from dataclasses import dataclass
from zipfile import ZipFile

from docx import Document
from docx.oxml.ns import qn
from docx.shared import Inches, Pt, RGBColor
from docx.text.paragraph import Paragraph
from lxml import etree
from pydantic import BaseModel, ConfigDict, Field

from ..parsers import guard_zip

MARK = re.compile(r"\{\{\s*([^{}\n]{1,60}?)\s*\}\}|【待填[：:]?\s*([^】]{1,60})】")
TITLE = re.compile(
    r"^\s*(?:[一二三四五六七八九十\d]+[、.．]\s*|[（(][一二三四五六七八九十\d]+[）)]\s*)"
)
KINDS = (
    r"实验目的|目标",
    r"原理|理论基础",
    r"步骤|过程|实验内容",
    r"代码|源程序|程序设计|程序实现",
    r"结果分析|分析与讨论|实验结果与分析",
    r"现象|结果|截图|实验数据",
    r"思考|习题|问答",
    r"总结|心得|结论",
    r"时间复杂度",
    r"空间复杂度",
    r"测试用例|输入输出",
    r"算法设计",
    r"数据结构定义",
)


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def clean_title(text):
    return TITLE.sub("", text).strip(" ：:\t")


def match_title(text, sections):
    name = clean_title(text)
    for title in sections:
        if clean_title(title) == name:
            return title
    for pattern in KINDS:
        if re.search(pattern, name):
            return next((s for s in sections if re.search(pattern, s)), "")
    return ""


def source(lib, docid, mode):
    doc = lib.docs.get(docid)
    if (
        not doc
        or doc.source_type != ("template" if mode == "template" else "historical_report")
        or doc.file_type != ".docx"
    ):
        raise ValueError("请在本课程选择对应类型的 DOCX 文件")
    cat, item = lib.sources[docid]
    raw = cat._read(item)
    if digest(raw) != doc.file_hash:
        raise ValueError("文件已变化，请重新打开")
    return raw


def load_docx(raw):
    # 不解析外部引用，避免另存后的文档包含能自动更新的远程域或活动内容。
    try:
        guard_zip(raw)
        with ZipFile(io.BytesIO(raw)) as z:
            if len(set(z.namelist())) != len(z.namelist()):
                raise ValueError
            for name in z.namelist():
                if re.search(r"vbaProject|activeX|embeddings/|_xmlsignatures|\.bin$", name, re.I):
                    raise ValueError
                if not name.endswith((".xml", ".rels")):
                    continue
                blob = z.read(name)
                if b"<!DOCTYPE" in blob or b"<!ENTITY" in blob:
                    raise ValueError
                tree = etree.fromstring(
                    blob, etree.XMLParser(resolve_entities=False, no_network=True)
                )
                if name.endswith(".rels"):
                    if any(
                        el.get("TargetMode", "").lower() == "external"
                        or el.get("Target", "").startswith(("//", "\\\\"))
                        for el in tree
                    ):
                        raise ValueError
                elif name.startswith("word/"):
                    if tree.xpath("//*[local-name()='altChunk' or local-name()='object']"):
                        raise ValueError
                    instructions = "".join(
                        tree.xpath(
                            "//*[local-name()='instrText']/text() | //@*[local-name()='instr']"
                        )
                    )
                    if re.search("DDE|INCLUDE(TEXT|PICTURE)|LINK |DATABASE", instructions, re.I):
                        raise ValueError
        return Document(io.BytesIO(raw))
    except Exception:
        raise ValueError("仅支持普通 DOCX，请检查格式并移除外链、嵌入对象、数字签名或宏") from None


class StyleProfile(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    sections: list[str] = Field(default_factory=list, max_length=40)
    body_font: str = Field("宋体", min_length=1, max_length=60)
    body_size: float = Field(12, ge=8, le=20)
    code_font: str = Field("Consolas", min_length=1, max_length=60)
    caption: str = Field("图", pattern="^(图|图 |Fig\\.|Figure)$")
    summary_length: int = Field(0, ge=0, le=100000)
    voice: str = Field("客观叙述", max_length=40)
    analysis: str = Field("按记录分析", max_length=60)
    numbering: bool = False


def profile(doc, sections):
    """仅复用本课程已有章节名，不复制历史正文、页眉或个人字段。"""
    profile = StyleProfile()
    fonts, sizes, codes = Counter(), Counter(), Counter()
    current = ""
    for p in doc.paragraphs:
        text = p.text.strip()
        is_header = heading(p, sections)
        if is_header:
            current = match_title(text, sections)
            if current and current not in profile.sections:
                profile.sections.append(current)
            if TITLE.match(text):
                profile.numbering = True
            continue
        if current and re.search("总结|心得", current):
            profile.summary_length = min(100000, profile.summary_length + len(text))
        if re.search(r"^我(?:们|在|观察|发现|通过)", text):
            profile.voice = "第一人称"
        if re.search("比较|对比|差异|误差", text):
            profile.analysis = "对照预期和记录，分析差异"
        if m := re.match(r"^(图|Fig\.|Figure)\s*\d+", text):
            profile.caption = m[1]
        is_code = bool(
            re.search("程序|代码", current) or re.search(r"#include|int main|void \w+|fft\(", text)
        )
        for run in p.runs:
            east = run._r.xpath("./w:rPr/w:rFonts/@w:eastAsia")
            name = (east[0] if east and not is_code else run.font.name) or p.style.font.name
            if name and re.fullmatch(r"[\w\u4e00-\u9fa5 -]{1,60}", name):
                (codes if is_code else fonts)[name] += 1
            size = run.font.size or p.style.font.size
            if not is_code and size and 8 <= size.pt <= 20:
                sizes[size.pt] += 1
    for votes, attr in [(fonts, "body_font"), (sizes, "body_size"), (codes, "code_font")]:
        if votes:
            setattr(profile, attr, votes.most_common(1)[0][0])
    return profile


def heading(p, sections):
    text = p.text.strip()
    return bool(
        text
        and len(text) < 90
        and not MARK.search(text)
        and (
            (p.style and p.style.name.startswith(("Heading", "标题")))
            or clean_title(text) in sections
            or (TITLE.match(text) and match_title(text, sections) and len(text) < 24)
        )
    )


def set_font(font, element, name, size):
    font.name = name
    font.size = Pt(size)
    element.get_or_add_rPr().rFonts.set(qn("w:eastAsia"), name)


def fresh(title, sections, style):
    doc = Document()
    sec = doc.sections[0]
    sec.page_width = Inches(8.5)
    sec.page_height = Inches(11)
    sec.left_margin = sec.right_margin = sec.top_margin = sec.bottom_margin = Inches(1)
    for key, size in [("Normal", style.body_size), ("Title", 18), ("Heading 1", 15)]:
        base = doc.styles[key]
        set_font(base.font, base.element, style.body_font, size)
        base.font.color.rgb = RGBColor(0, 0, 0)
        base.paragraph_format.space_after = Pt(6)
        base.paragraph_format.space_before = Pt(12 if key == "Heading 1" else 0)
        base.paragraph_format.line_spacing = 1.1
        for border in base.element.xpath("./w:pPr/w:pBdr"):
            border.getparent().remove(border)
    doc.add_heading(title, 0)
    for i, section in enumerate(sections, 1):
        doc.add_heading((f"{i}. " if style.numbering else "") + section, 1)
    return doc


@dataclass
class Slot:
    key: str
    title: str
    kind: str
    paragraph: Paragraph
    marker: str = ""
    width: float = 6.0

    def info(self):
        return {"id": self.key, "label": self.title, "type": self.kind}


def scan(doc, sections):
    """扫描正文和表格中的占位符、标题后空位或标签旁的空白单元格。"""
    slots = []
    sec = doc.sections[0]
    width = min(
        6.0,
        max(
            1.0,
            (
                (sec.page_width or Inches(8.5))
                - (sec.left_margin or Inches(1))
                - (sec.right_margin or Inches(1))
            )
            / 914400,
        ),
    )
    paras = doc.paragraphs

    def marked(p, key, w):
        matches = list(MARK.finditer(p.text))
        for i, m in enumerate(matches):
            slots.append(Slot(f"{key}.{i + 1}", m[1] or m[2], "占位符", p, m[0], w))
        return bool(matches)

    for i, p in enumerate(paras):
        key = f"p{i + 1}"
        if marked(p, key, width) or not heading(p, sections):
            continue
        follow = p._p.getnext()
        if follow is not None and follow.tag == qn("w:p"):
            q = Paragraph(follow, p._parent)
            if not q.text.strip() and not follow.xpath(".//w:drawing | .//w:sectPr | .//w:br"):
                slots.append(Slot(key, clean_title(p.text), "空段落", q, width=width))
                continue
        slots.append(Slot(key, clean_title(p.text), "标题后", p, width=width))
    seen = set()
    for t, table in enumerate(doc.tables, 1):
        for r, row in enumerate(table.rows, 1):
            label = ""
            for c, cell in enumerate(row.cells, 1):
                if cell._tc in seen:
                    continue
                seen.add(cell._tc)
                w = min(width, max(0.6, (cell.width or Inches(2)) / 914400 - 0.22))
                key = f"t{t}r{r}c{c}"
                for i, p in enumerate(cell.paragraphs):
                    marked(p, key + f"p{i + 1}", w)
                if not cell.text.strip() and not cell._tc.xpath(".//w:drawing | .//w:tbl"):
                    slots.append(
                        Slot(
                            key,
                            label or f"表{t} 第{r}行 第{c}列",
                            "单元格",
                            cell.paragraphs[0],
                            width=w,
                        )
                    )
                label = clean_title(cell.text[:60])
    return slots


def suggest(slots, sections):
    mapping = {}
    # 同一章节优先使用明确的占位符，避免同时向标题与对应空段落写入。
    for slot in sorted(slots, key=lambda x: (x.kind != "占位符", x.kind == "标题后")):
        if title := match_title(slot.title, sections):
            mapping.setdefault(title, slot.key)
    return mapping
