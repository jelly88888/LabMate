"""将对话拆成可审计的修订。语气、证据资格和操作范围分别判断。"""

import re
from typing import Literal

from pydantic import BaseModel


class Update(BaseModel):
    version: int
    kind: Literal[
        "add", "correct", "answer", "scope", "cancel", "attach", "replace", "new", "clarify"
    ]
    text: str
    intent: str
    target: str = ""
    documents: list[str] = []


def classify(text, recorded=False, model_label=None):
    """外部分类只能降级，不能把问题、历史或推测提升成实测。"""
    # 区分缺少记录与确有阴性观察（例如没有闪烁、计数为零）。
    if re.search(
        r"未见(?:实测|运行|记录|数据)|未(?:记录|测量|测得|采集)|没有(?:测得|数据|采集)"
        r"|暂无|待测(?:量|试)?(?:[。；，,\s]|$)|待录入|待填写|未填写|未填|无(?:实测|运行记录|数据)"
        r"|(?<!无)(?<!没有)(?:实测|运行|观察|测量|测得|输出|结果)(?:结果|数据|记录|值)?\s*(?:为|[：:=])?\s*"
        r"(?:空白?|缺失|无|暂无|N/?A|[-_…]+)?\s*[。；;]?\s*$",
        text,
        re.I,
    ):
        return "negation"
    for category, pattern in [
        ("historical", r"上(?:一)?次|以前|往年|历史|曾经|上学期|之前实验"),
        (
            "negation",
            r"还没|未(?:能|提供|进行|实测|观察|验证|运行|确认)|没有(?:运行结果|运行记录|实测结果|做|实测|观察|记录|结果|验证)|没测",
        ),
        (
            "exercise",
            r"^答案[：:]\s*(?:(?:注意|明确|注明)[^？?。]+是否[^？?。]+|[^？?。]+必须有[^？?。]+)[。]?$",
        ),
        ("instruction", r"要求|请|帮我|想观察|需要|打算|计划|必须|希望|顺便|补充.{0,6}要求"),
        # “答案：检查…是否…”给出核查条件，保留明确疑问句与未验证表述的优先级。
        ("exercise", r"^答案[：:]\s*(?:检查|核对|判断|确认)[^？?。]*是否[^？?。]+[。]?$"),
        ("question", r"是否|[吗么呢？?]|为什么|如何|能否|可否"),
        ("expectation", r"理论|预计|应(?:该|当)|预期|应每|将会|按理"),
        ("hypothesis", r"也许|可能|猜|假设|如果|推测|大概|好像"),
        ("uncertainty", r"待确认|无法确认|不知道|不确定|尚不清楚|待补充"),
        ("exercise", r"(?:答[案复]?|解答)\s*[：:]"),
    ]:
        if re.search(pattern, text):
            return category
    if model_label and model_label != "observation":
        return "uncertainty"
    if re.search(
        r"(?:观察到|实测|测得|实际(?:现象|运行|显示|测量)|运行后|运行记录[：:]|串口输出).{1,}", text
    ) or (
        recorded
        and re.search(
            r"输出|输入|返回|FFT|下标|采样率|出队|队头|常亮|闪烁|显示|结果|打印|^\s*[\d\-.,\s]+$|^[A-Za-z](?:\s+[A-Za-z])+$",
            text,
            re.I,
        )
    ):
        return "observation"
    return "uncertainty"


def parse(text, revision):
    intent = classify(text)
    target = re.search(
        r"(?:习题|思考题)\s*\d+|第[一二三四五六七八九十\d]+(?:部分|题|张|步)|(?:实验)?(?:总结|目的|步骤|截图)|程序(?:代码)?",
        text,
    )
    kind = "answer" if intent in {"exercise", "observation"} else "clarify"
    # “本次实测：电平保持高”“计数增加一次”是观测描述，不能按编辑命令处理。
    measurement = intent == "observation" and re.match(r"^(?:本次)?实测[：:]", text)
    for action, pattern in [
        ("new", "新建任务|另开任务|开始新实验"),
        ("replace", "更换|替换"),
        ("correct", "说错|修正|更正|改为|其实是"),
        ("cancel", "不用|取消|不再需要|不做|去掉"),
        ("scope", "不需要修改|只改|只修改|不变|别改|不要修改|放在|放到|调整|深入|详细|保持"),
        ("add", r"追加|顺便|增加|还要|还需|补充要求|也做|再加|另请"),
    ]:
        if measurement and action in ("add", "scope"):
            continue
        if re.search(pattern, text):
            kind = action
            break
    return Update(
        version=revision, kind=kind, text=text, intent=intent, target=target[0] if target else ""
    )


def revise(s, library, answer, manifest):
    if s.revision == 0:
        s.original_request = s.user_request
    elif s.manifest != manifest:
        changed = [k for k, v in manifest.items() if s.manifest.get(k) != v]
        removed = set(s.manifest) - set(manifest)
        s.updates.append(
            Update(
                version=s.revision,
                kind="replace" if removed or set(changed) & s.manifest.keys() else "attach",
                intent="material",
                text="材料清单变化",
                documents=changed + sorted(removed),
            )
        )
    if answer:
        for clause in filter(None, map(str.strip, re.split(r"[。；\n]", answer))):
            update = parse(clause, s.revision)
            s.updates.append(update)
            if update.kind == "cancel" and update.target:
                s.exclusions.append(update.target)
            if update.kind == "add" and update.target in s.exclusions:
                s.exclusions.remove(update.target)
            if "截图" in clause and update.kind in {"cancel", "replace"}:
                pictures = [
                    k
                    for k, d in library.docs.items()
                    if d.source_type == "screenshot" and k in s.manifest
                ]
                if update.kind == "replace" and update.target.endswith("张"):
                    from .course import number

                    n = int(number(update.target[1:-1]))
                    pictures = pictures[n - 1 : n]
                s.excluded_documents.update({k: s.manifest[k] for k in pictures})
        active = [
            s.original_request,
            *[u.text for u in s.updates if u.kind in {"scope", "add", "correct"}],
        ]
        s.user_request = "。".join(
            item
            for item in active
            if not any(x in item and item != s.original_request for x in s.exclusions)
        )
    # 不改变授权目录。已取消版本不能经搜索、直接读取、旧引用再次引入。
    for k, version in s.excluded_documents.items():
        if manifest.get(k) == version:
            library.docs.pop(k, None)
            library.sources.pop(k, None)
            for eid in library.by_doc.pop(k, []):
                library.parts.pop(eid, None)
                library.corpus.pop(eid, None)
