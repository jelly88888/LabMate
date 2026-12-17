from docx import Document
from pptx import Presentation
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from labmate.materials import Catalog


def test_docx_paragraph_table(task):
    doc = Document()
    doc.add_paragraph("教师要求")
    doc.add_table(1, 1).cell(0, 0).text = "记录结果"
    doc.save(task / "a.docx")
    assert list(Catalog(task, "cs").parts("F0001", "document")) == [
        ("段落1", "教师要求"),
        ("表1行1", "记录结果"),
    ]


def test_pptx_slide(task):
    prs = Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    slide.shapes.add_textbox(0, 0, 100000, 100000).text = "采样频率"
    prs.save(task / "a.pptx")
    assert list(Catalog(task, "cs").parts("F0001", "document")) == [("幻灯片1形状1", "采样频率")]


def test_pdf_page(task):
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
    stream.set_data(b"BT /F1 12 Tf 20 200 Td (sample rate) Tj ET")
    page.replace_contents(stream)
    pdf.write(task / "a.pdf")
    assert list(Catalog(task, "cs").parts("F0001", "document")) == [("第1页", "sample rate")]
