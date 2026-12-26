"""工程静态分析。仅处理授权文本，不执行程序，也不跟随工程声明的外部路径。"""

import ast
import re
from collections import defaultdict
from pathlib import PurePosixPath

from ..domain import Part
from ..materials import _chunks

# 函数名、可选 MATLAB 返回变量、参数，支持简短的多行 C/C++ 签名。
MAT = re.compile(r"(?m)^\s*function\s+(?:(?:\[[^\]]+\]|\w+)\s*=\s*)?(\w+)")
C_FN = re.compile(
    r"(?m)^[ \t]*(?:[\w:<>]+[ \t*&]+){1,12}([\w:~]+)\s*\([^;{}]{0,800}\)\s*(?:const\s*)?\{"
)
CALL = re.compile(r"\b([A-Za-z_]\w*)\s*\(")
PARAM = re.compile(
    r"(?m)(?:#\s*define\s+|(?<!\w))(\w+(?:\.\w+){0,8})(?:[ \t]*=[ \t]*|[ \t]+)(-?(?:0x[a-fA-F0-9]+|\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)[uUlLfF]*)(?!\w)"
)
RESERVED = {
    "while",
    "return",
    "for",
    "if",
    "switch",
    "sizeof",
    "catch",
    "else",
    "do",
    "defined",
    "case",
    "alignof",
}


def config_parts(raw, doc):
    """读取 Keil 工程成员名和 CubeMX 配置，绝不按工程路径访问磁盘。"""
    from ..parsers import decode

    if len(raw) > 2 * 1024**2:
        raise ValueError("工程配置过大")
    if doc.file_type == ".ioc":
        pairs = [
            line
            for line in decode(raw).splitlines()
            if re.match(
                r"^(?:Mcu|RCC|TIM\d+|P[A-Z]\d+|USART\d+|ADC\d+|SPI\d+|I2C\d+)\.[\w-]+=", line
            )
        ]
    else:
        from lxml import etree

        parser = etree.XMLParser(no_network=True, resolve_entities=False, load_dtd=False)
        root = etree.fromstring(raw, parser)
        pairs = []
        for node in root.iter():
            if (
                node.tag
                in {"Device", "TargetName", "GroupName", "FileName", "FilePath", "Define", "Cpu"}
                and node.text
            ):
                value = node.text.strip()
                if node.tag in {"FileName", "FilePath"}:
                    value = PurePosixPath(value.replace("\\", "/")).name
                pairs.append(f"{node.tag}={value[:240]}")
    if not pairs:
        doc.parse_status = "unsupported"
        doc.metadata["reason"] = "没有识别到可静态读取的工程项"
        return
    doc.metadata["configuration"] = pairs[:200]
    if len(pairs) > 200:
        doc.parse_status = "partial"
    for loc, piece in _chunks("工程配置", "\n".join(pairs[:200])):
        yield Part(location=loc, content=piece, metadata={"static": True})


def line_at(text, pos):
    return text.count("\n", 0, pos) + 1


def match_reqs(text, requirements):
    hits = []
    for r in requirements:
        value = r if isinstance(r, str) else r.description
        tokens = set(re.findall(r"[A-Za-z_][A-Za-z_0-9]{1,}", value))
        if re.search("定时器", value):
            tokens.update(["TIM", "timer"])
        if re.search("采样率", value):
            tokens.update(["fs", "sample_rate"])
        if re.search("查找", value):
            tokens.update(["search", "find"])
        if any(re.search(r"\b" + re.escape(t), text, re.I) for t in tokens):
            hits.append(value[:160])
    return hits[:8]


def inspect_source(text, ext):
    deps = []
    funcs = []
    calls = []
    entries = []
    if ext == ".py":
        try:
            tree = ast.parse(text)
        except (ValueError, SyntaxError, RecursionError):
            return {
                "functions": [],
                "calls": [],
                "dependencies": [],
                "entries": [],
                "parameters": [],
                "warning": "Python 语法不完整，仅提供源码",
            }
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                funcs.append({"name": node.name, "line": node.lineno, "end": node.end_lineno})
            if isinstance(node, ast.Import):
                deps.extend(item.name for item in node.names)
            if isinstance(node, ast.ImportFrom):
                deps.append(node.module or ".")
            if isinstance(node, ast.Call):
                name = getattr(node.func, "id", None) or getattr(node.func, "attr", None)
                if name:
                    calls.append({"target": name, "line": node.lineno})
            if (
                isinstance(node, ast.If)
                and isinstance(node.test, ast.Compare)
                and isinstance(node.test.left, ast.Name)
                and node.test.left.id == "__name__"
                and isinstance(node.test.ops[0], ast.Eq)
                and isinstance(node.test.comparators[0], ast.Constant)
                and node.test.comparators[0].value == "__main__"
            ):
                entries.append(node.lineno)
        code = re.sub(r"(?m)#.*", "", text)
    else:
        matlab = ext == ".m"
        if matlab:
            code = re.sub(r"(?m)%.*", "", text)
        else:
            without_comments = re.sub(
                r"/\*[\s\S]*?\*/|//[^\n]*", lambda m: "\n" * m[0].count("\n"), text
            )
            deps = re.findall(r'(?m)^\s*#\s*include\s*[<"]([^">]+)', without_comments)
            code = re.sub(r"""(?:'(?:\\.|[^'\\\n])*'|"(?:\\.|[^"\\\n])*")""", " ", without_comments)
        start_positions = set()
        for match in (MAT if matlab else C_FN).finditer(code):
            name = match[1].split("::")[-1]
            if name in RESERVED or match[0].strip().split()[0] in RESERVED:
                continue
            line = line_at(code, match.start(1))
            start_positions.add(match.end(1) - len(name))
            funcs.append({"name": name, "line": line})
            if name == "main":
                entries.append(line)
            if len(funcs) >= 100:
                break
        if matlab and not code.strip().startswith("function") and code.strip():
            entries.append(1)
        if not matlab:
            code = re.sub(
                r"(?m)^[ \t]*(?:\w+[ \t*&]+){1,12}(\w+)\s*\([^;{}]{0,800}\)\s*;",
                lambda m: m[0] if m[0].strip().startswith("return ") else "\n" * m[0].count("\n"),
                code,
            )
        for match in CALL.finditer(code):
            if match[1] not in RESERVED and match.start(1) not in start_positions:
                line = line_at(code, match.start(1))
                if not any(f["name"] == match[1] and f["line"] == line for f in funcs):
                    calls.append({"target": match[1], "line": line})
            if len(calls) >= 300:
                break
    funcs = sorted(funcs, key=lambda f: f["line"])[:100]
    for call in calls[:300]:
        call["caller"] = next(
            (
                f["name"]
                for f in reversed(funcs)
                if f["line"] <= call["line"] <= f.get("end", 10**9)
            ),
            "<全局>",
        )
    params = []
    for match in PARAM.finditer(code):
        if match[1] not in RESERVED:
            params.append(
                {"name": match[1], "value": match[2], "line": line_at(code, match.start(1))}
            )
        if len(params) >= 100:
            break
    return {
        "functions": funcs,
        "calls": calls[:300],
        "dependencies": list(dict.fromkeys(deps))[:100],
        "entries": entries,
        "parameters": params,
    }


def inspect_project(lib, requirements=()):
    """根据当前授权的只读代码片段归并工程，不从其他实验推断符号。"""
    tree = {}
    files = []
    definitions = defaultdict(list)
    references = []
    remaining = 2_000_000
    for doc in lib.docs.values():
        if not doc.file_path.startswith("task/"):
            continue
        config = doc.metadata.get("configuration")
        if not config and doc.source_type != "source_code":
            continue
        node = tree
        for item in PurePosixPath(doc.file_name).parts:
            node = node.setdefault(item, {})
        out = {"path": doc.file_path, "document_id": doc.document_id, "configuration": config or []}
        if config:
            files.append(out)
            continue
        parts = [p for p in doc.content if p.line_range is not None]
        # 分片会省去空白块，按来源行范围补齐，避免代码位置漂移。
        pieces = []
        last_line = 1
        for p in parts:
            start, end = p.line_range
            if start >= last_line:
                pieces.append("\n" * min(start - last_line, 200_000))
            pieces.append(p.content)
            last_line = end
        text = "".join(pieces)
        max_size = min(200_000, remaining)
        if len(text) > max_size:
            out["warning"] = "仅分析限定长度以内的代码，可能遗漏符号"
        text = text[:max_size]
        remaining -= len(text)
        info = inspect_source(text, doc.file_type)
        out.update(info, requirements=match_reqs(text, requirements))
        for f in info["functions"]:
            definitions[f["name"]].append({"path": doc.file_path, "line": f["line"]})
        files.append(out)
    for src in files:
        for call in src.get("calls", []):
            for target in definitions.get(call["target"], []):
                if target["path"] != src["path"] and len(references) < 500:
                    references.append({"from": src["path"], "call": call, "definition": target})
    return {
        "tree": tree,
        "files": files,
        "references": references,
        "scope": "只读静态分析。跨文件引用与实验要求按符号匹配，须人工复核。",
    }
