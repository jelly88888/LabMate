"""本地只读统计。只输出预定义标签的文档频数，不保留文件名、文档原文或身份字段。"""

import argparse
import logging
import os
import stat
from collections import Counter
from pathlib import Path
from zipfile import ZipFile

from lxml.etree import XMLParser, fromstring

TAGS = {
    "核验记录": ("截图", "运行结果", "实测", "实验现象"),
    "分题": ("思考题", "分别", "每题"),
    "总结": ("实验总结", "心得"),
    "频谱": ("频谱", "fft(", "频率响应"),
    "滤波": ("滤波", "fir1(", "butter("),
    "采集": ("采样", "采集"),
    "串口": ("串口", "usart", "uart"),
    "定时器": ("定时器", "timer", "tim_"),
    "按键": ("消抖", "按键", "外部中断"),
    "存储": ("顺序表", "链表", "栈", "队列"),
    "查找排序": ("查找", "排序", "二分"),
    "复杂度": ("复杂度", "时间开销"),
}
EXT = {".m", ".py", ".c", ".cpp", ".h", ".md", ".txt", ".docx", ".pptx", ".pdf"}


def local(p):
    s = p.lstat()
    return not (
        stat.S_ISLNK(s.st_mode)
        or getattr(s, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    )


def extract(p):
    ext = p.suffix.lower()
    if ext == ".pdf":
        from pypdf import PdfReader

        pdf = PdfReader(p, strict=False)
        return "\n".join(page.extract_text() or "" for page in pdf.pages[:12])
    if ext in {".docx", ".pptx"}:
        with ZipFile(p) as z:
            parts = [
                i
                for i in z.infolist()
                if i.filename == "word/document.xml"
                or i.filename.startswith("ppt/slides/slide")
                and i.filename.endswith(".xml")
            ]
            if sum(i.file_size for i in parts) > 12_000_000:
                raise ValueError
            return "".join(
                t.text or ""
                for i in parts
                for t in fromstring(
                    z.read(i), parser=XMLParser(resolve_entities=False, no_network=True)
                ).iter()
                if isinstance(t.tag, str) and t.tag.endswith("}t")
            )
    raw = p.read_bytes()[:300_000]
    try:
        return raw.decode("utf8")
    except UnicodeError:
        return raw.decode("gb18030", "ignore")


def profile(root):
    if not local(root) or not root.is_dir():
        raise ValueError("需要实际课程目录")
    counts = Counter()
    for folder, dirs, files in os.walk(root, followlinks=False):
        dirs[:] = [n for n in dirs if not n.startswith(".") and local(Path(folder) / n)]
        for name in files:
            p = Path(folder) / name
            if name.startswith(("~", ".", "$")) or p.suffix.lower() not in EXT:
                continue
            try:
                if not local(p) or p.stat().st_size > 16_000_000:
                    counts["跳过"] += 1
                    continue
                body = extract(p).lower()
                if not body.strip():
                    counts["无文本"] += 1
                    continue
                counts["有效"] += 1
                counts.update(k for k, terms in TAGS.items() if any(t in body for t in terms))
            except Exception:
                counts["读取失败"] += 1
    return dict(counts)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("roots", type=Path, nargs="+")
    logging.disable(logging.CRITICAL)
    for i, root in enumerate(parser.parse_args().roots):
        print(i, profile(root), flush=True)
