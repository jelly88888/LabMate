"""只读取随代码部署的技能。工作目录、课程、上传材料均无注册权限。"""

import re
from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field

from .actions import registry
from .materials import is_link


def _root():
    source = Path(__file__).resolve()
    package = source.parent / "_skills"
    if package.is_dir():
        return package
    if source.parent.parent.name == "src":
        return source.parents[2] / "skills"
    raise ValueError("未找到已安装技能")


class Skill(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    name: str = Field(pattern=r"^[a-z_]{1,48}$")
    version: str = Field(pattern=r"^\d+\.\d+\.\d+$")
    title: str
    course: str
    keywords: list[str]
    tools: list[str]


def _read(file, body=False):
    if (
        is_link(file.parent)
        or is_link(file)
        or file.stat().st_nlink != 1
        or file.stat().st_size > 65536
    ):
        raise ValueError("技能来源异常")
    with file.open(encoding="utf8") as stream:
        if stream.readline().strip() != "---":
            raise ValueError("缺少技能元数据")
        lines = []
        for line in stream:
            if line.strip() == "---":
                break
            lines.append(line)
        else:
            raise ValueError("缺少技能元数据结束符")
        spec = Skill.model_validate(yaml.safe_load("".join(lines)))
        if (
            spec.name != file.parent.name
            or not spec.tools
            or set(spec.tools) - set(registry().tools)
        ):
            raise ValueError("技能名称或工具范围无效")
        data = spec.model_dump()
        if body:
            data["instructions"] = stream.read().strip()
        return data


def discover():
    root = _root()
    if is_link(root):
        raise ValueError("非法技能目录")
    return [_read(f) for f in sorted(root.glob("*/SKILL.md"))]


def select_skill(course_id: str, request: str, manual: str = "auto") -> dict:
    available = {s["name"]: s for s in discover() if s["course"] in {"全部课程", course_id}}
    if manual == "auto":
        # 明确任务类型优先于课程默认。工具列表为建议，不扩大注册表权限。
        def score(spec):
            match = any(k.casefold() in request.casefold() for k in spec["keywords"])
            if match and spec["course"] == "全部课程" and spec["name"] != "lab_report":
                return 3
            if spec["course"] == course_id:
                return 2
            return int(spec["name"] == "lab_report")

        manual = max(available, key=lambda name: score(available[name]))
    if manual not in available or not re.fullmatch(r"[a-z_]+", manual):
        raise ValueError("技能不存在或课程不匹配")
    return _read(_root() / manual / "SKILL.md", body=True)
