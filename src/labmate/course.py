"""课程配置、自然语言定位、允许读取的材料根目录。"""

import re
from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field

from .materials import is_link

CONFIG = Path(__file__).parent / "configs" / "courses"
ID = r"[a-z][a-z0-9_-]{0,31}"
JOB = r"[0-9]{2,4}"


class Course(BaseModel):
    model_config = ConfigDict(extra="forbid")
    course_id: str = Field(pattern=f"^{ID}$")
    name: str
    aliases: list[str]
    language: str
    sections: list[str] = Field(min_length=1)
    required: list[str]
    rules: list[str]
    forbidden: list[str]
    analysis: str
    special_tools: list[str] = []
    knowledge: str = "knowledge"
    history: str = "history"
    templates: str = "templates"
    archived: bool = False
    default_template: str = ""


def courses(root: Path | None = None) -> dict[str, Course]:
    items = {}
    for path in sorted(CONFIG.glob("*.yaml")):
        c = Course.model_validate(yaml.safe_load(path.read_text("utf8")))
        if c.course_id != path.stem:
            raise ValueError("课程编号与文件名不符")
        items[c.course_id] = c
    local = safe_dir(root or Path.cwd(), "private", "configs")
    for path in local.glob("*.yaml"):
        if is_link(path) or path.stat().st_nlink != 1:
            continue
        c = Course.model_validate(yaml.safe_load(path.read_text("utf8")))
        if c.course_id == path.stem:
            items[c.course_id] = c
    return items


def number(s: str) -> str:
    digits = "零一二三四五六七八九"
    if s.isascii() and s.isdigit():
        return str(int(s)).zfill(2)
    if "十" in s:
        left, _, right = s.partition("十")
        return str(
            (digits.index(left) if left else 1) * 10 + (digits.index(right) if right else 0)
        ).zfill(2)
    return str(digits.index(s)).zfill(2)


def resolve(request: str, course: str | None, job: str | None, need_job=True):
    choices = courses()
    found = {key for key, c in choices.items() if any(a in request for a in [c.name, *c.aliases])}
    numbers = {number(n) for n in re.findall(r"实验\s*([0-9]+|[零一二三四五六七八九十]+)", request)}
    if course:
        found.add(course)
    if job:
        if not re.fullmatch(r"[0-9]{1,4}", job):
            raise ValueError("实验编号应为 1 至 4 位数字")
        numbers.add(number(job))
    if len(found) != 1 or not found <= choices.keys():
        raise ValueError("请明确指定唯一课程 --course，例如 dsp、mcu、ds")
    if len(numbers) > 1 or (need_job and not numbers):
        raise ValueError("请明确指定唯一实验编号 --job，例如 01")
    return choices[found.pop()], next(iter(numbers), None)


def safe_dir(root: Path, *parts: str) -> Path:
    """目录只由已验证的单层标识构成，逐层拒绝符号链接和 Windows 重解析点。"""
    path = root.resolve(strict=True)
    for name in parts:
        if not re.fullmatch(r"[\w-]{1,64}", name):
            raise ValueError("目录标识非法")
        path = path / name
        if path.is_symlink() or (path.exists() and (is_link(path) or not path.is_dir())):
            raise ValueError("不能挂载链接或非目录")
    return path


def roots(
    root: Path, course: Course, job: str | None, demo: bool | None = None
) -> tuple[bool, dict[str, Path]]:
    if job and not re.fullmatch(JOB, job):
        raise ValueError("实验编号非法")
    cid = course.course_id
    real = safe_dir(root, "courses", cid)
    if demo is None:
        demo = not real.exists() and job in (None, "01")
    prefix = ("examples", "v2", cid) if demo else ("courses", cid)
    base = safe_dir(root, *prefix)
    if not base.exists():
        raise ValueError(f"未找到课程目录，请建立 courses/{cid}/jobs/{job or '01'}")
    result = {}
    for scope, folder in [
        ("lecture", course.knowledge),
        ("historical_report", course.history),
        ("template", course.templates),
    ]:
        path = safe_dir(root, *prefix, folder)
        if path.is_dir():
            result[scope] = path
    personal = safe_dir(root, "private", "rules")
    if personal.is_dir() and not demo:
        result["personal"] = personal
    if job:
        path = safe_dir(root, *prefix, "jobs", job)
        if not path.is_dir():
            raise ValueError(f"未找到实验 {job}，请核实课程和实验编号")
        result["task"] = path
    return demo, result
