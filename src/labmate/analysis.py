"""可复查的规则分析。模型可补充要求与矛盾，不能覆盖既有原始证据。"""

import re

from .course import Course, number
from .domain import Conflict, Evidence, Requirement, SessionState, digest
from .measurement_checks import cross_check
from .registry import ToolError
from .revisions import classify

INSTRUCTION = {"teacher_requirement", "experiment_guide"}
RECORD = {"experiment_result", "user_statement"}
REFERENCES = {"historical_report", "template", "lecture", "personal"}
STEP = re.compile(r"(?:实验步骤|步骤|任务|习题|思考题|问题)\s*([0-9]+|[一二三四五六七八九十]+)")
DYNAMIC = re.compile(r"闪烁|闪动|翻转|持续|周期|频率|变化")
STL = re.compile(
    r"#\s*include\s*<(?:vector|stack|queue|map|set|bits/stdc\+\+\.h)>|std::(?:vector|stack|queue|map|set|list|sort)|using\s+namespace\s+std"
)


def local(s, ev):
    return ev.course_id == s.course_id and ev.experiment_id == s.experiment_id


def observation_texts(s, ev):
    """混合记录只返回可独立成立的原文片段，防止待测项借用相邻实测。"""
    if (
        not local(s, ev)
        or ev.source_type not in RECORD
        or ev.extraction_method in {"metadata", "ocr", "vision"}
        or ev.metadata.get("needs_review")
        or ev.evidence_id in s.stale_ids
    ):
        return []

    def intent(text):
        return classify(text, ev.source_type == "experiment_result", ev.metadata.get("model_label"))

    label = intent(ev.content)
    if label == "observation":
        return [ev.content]
    if label != "negation":
        return []
    # 仅允许明确的另一项实测，不把否定句的后半段当作独立观察。
    return [
        part.strip()
        for part in re.split(r"[。；;\n]|[，,](?=(?:步骤|任务|串口|LED|实测))", ev.content)
        if re.search(r"实测|观察到|测得", part) and intent(part) == "observation"
    ]


def observation(s, ev):
    return bool(observation_texts(s, ev))


def new_fact(s: SessionState, source: str, text: str, method: str, parents=(), metadata=None):
    parent_ids = list(parents)
    if any(k not in s.evidence for k in parent_ids):
        raise ToolError("unknown_parent")
    docid = "D" + digest(s.course_id, s.experiment_id, source, method, *parent_ids)
    key = "E" + digest(docid, text)
    ev = Evidence(
        evidence_id=key,
        document_id=docid,
        location=method,
        source_type=source,
        content=text,
        course_id=s.course_id,
        experiment_id=s.experiment_id,
        file_hash=digest(text),
        extraction_method=method,
        file_path=f"derived/{method}",
        metadata={"parents": parent_ids, **(metadata or {})},
    )
    s.evidence[key] = ev
    if key in s.stale_ids:
        s.stale_ids.remove(key)
    return ev


def guide_lines(s):
    active = True
    document = None
    exercises = False
    wanted = set(re.findall(r"(?:习题|思考题)\s*(\d+)", s.user_request))
    for e in sorted(
        s.evidence.values(),
        key=lambda e: (
            e.source_type != "teacher_requirement",
            e.file_path,
            e.page_number or e.slide_number or (e.line_range or (0, 0))[0],
            int(m[0]) if (m := re.search(r"\d+", e.location)) else 0,
        ),
    ):
        if e.source_type not in INSTRUCTION or e.metadata.get("needs_review"):
            continue
        if document != e.document_id:
            active = True
            exercises = False
            document = e.document_id
        for line in re.split(r"[\n；;]+", e.content):
            line = line.strip(" #\t-•")
            title = re.match(r"^实验\s*([0-9]+|[一二三四五六七八九十]+)(?:\s|[：:、]|$)", line)
            if title:
                active = number(title[1]) == s.experiment_id
                exercises = False
                continue
            if re.fullmatch(r"(?:本章)?(?:习题|思考题)[：:]?", line):
                exercises = True
                continue
            if exercises and re.match(r"^\d+[.、）)]", line):
                line = "习题" + line
            if match := re.match(r"(?:本章)?(?:习题|思考题)\s*(\d+)", line):
                if wanted and match[1] not in wanted and e.source_type == "experiment_guide":
                    continue
            if (
                active
                and line
                and not re.fullmatch(
                    r"(?:教师要求|实验要求|模拟教学材料|实验步骤|本章习题)[：:]?", line
                )
            ):
                yield e, line


def needs(text, course):
    explanation = re.search(r"习题|思考题|解释|原理|说明为什么", text)
    if explanation and not re.search(
        r"(?:编写|提交|提供|实现|给出|设计|编程|记录|测量|运行并)[^。；]{0,30}(?:程序|代码|算法|实现|实测|输出|结果|现象)",
        text,
    ):
        return ["answer"]
    # 限定范围优先于题名内的术语，例如“窗函数”“成绩记录”“查表输出”。
    if re.fullmatch(r"(?:任务\d+\s*)?(?:只|仅)(?:核验|检查|核查)[^，。；]+程序片段。?", text):
        return ["source_code"]
    kinds = []
    if re.search(r"代码|编程|程序|编写|算法|(?<!窗)函数|实现|设计|C\s*语言|MATLAB", text, re.I):
        kinds.append("source_code")
    if re.search(
        r"实测|观察|现象|结果|记录|输出(?!电平|引脚|端口)|截图|运行|验证|测试|测量", text
    ) or ("闪烁" in text and not kinds):
        kinds.append("experiment_result")
    if re.search(r"频率间隔|频率分辨率|频点间隔|Δf", text, re.I):
        kinds.append("calculated_result")
    if "截图" in text or "照片" in text:
        kinds.append("screenshot")
    if explanation:
        kinds.append("answer")
    return kinds or course.required.copy()


def extract(s: SessionState, course: Course, extra=()):
    """先切分可定位的指导书条目。未定位的用户指定题目仍保留为缺项。"""
    reqs = []

    def add(text, ref, kinds=None, section=""):
        if any(r.description == text for r in reqs) or len(reqs) >= 100:
            return
        section = section or next((v for v in course.sections if v in text), "")
        if not section:
            section = next(
                (
                    v
                    for v in course.sections
                    if (
                        "思考" in v
                        if "习题" in text
                        else any(word in v for word in ("步骤", "实现"))
                    )
                ),
                course.sections[0],
            )
        reqs.append(
            Requirement(
                requirement_id="R" + digest(ref, text)[:9],
                description=text,
                source_reference=ref,
                required_evidence=kinds or needs(text, course),
                output_section=section,
            )
        )

    for ev, line in guide_lines(s):
        if (
            re.match(
                r"^(?:\d+[.、）)]|步骤|任务|习题|思考题|问题|要求|请|提交|使用|完成|实现|编写|计算|观察|记录|分析|验证|给出|测量|绘制|按|必须|提供|用)",
                line,
            )
            or ev.source_type == "teacher_requirement"
        ):
            if "模拟教学材料" not in line:
                add(line, ev.evidence_id)
    for entry in extra:
        ev = s.evidence.get(entry.source_reference)
        if not ev or ev.source_type not in INSTRUCTION | {"user_statement"}:
            raise ToolError("requirement_source_invalid")
        add(entry.description, ev.evidence_id, entry.required_evidence, entry.output_section)
    request = s.user_request
    if not reqs:
        add(request, "user", ["teacher_requirement", *course.required])
    for n in re.findall(r"(?:习题|思考题)\s*(\d+)", request):
        if not any(re.search(rf"(?:习题|思考题)\s*{n}(?!\d)", r.description) for r in reqs):
            add("定位并完成本章习题" + n, "user", ["exercise_text", "answer"])
    if "所有实验步骤" in request and not any("步骤" in r.description for r in reqs):
        add("定位指导书的全部实验步骤", "user", ["experiment_guide"])
    for item in re.split(r"[，。；\n]", request):
        if re.search("按.*(?:之前|历史|以往).*报告", item):
            add(item, "user", ["historical_report"])
        elif (
            re.match(
                r"^\s*(?:请|并|还需|需要|另请|同时)*(?:提交|计算|分析|绘制|实现|给出|验证|测量)",
                item,
            )
            and len(item) > 3
        ):
            static_only = request.startswith("仅作静态核查") and not re.search(
                "运行|实测|测量", item
            )
            add(item, "user", ["source_code"] if static_only else None)
    reqs = [
        r
        for r in reqs
        if not any(x in r.description and r.source_reference == "user" for x in s.exclusions)
    ]
    s.task_requirements = reqs
    s.plan = [f"{r.requirement_id} · {r.description}" for r in reqs] + [
        "复核材料冲突与缺项",
        "生成有来源的草稿并验证引用",
    ]


def first(pattern, text):
    m = re.search(pattern, text, re.I | re.M)
    return float(m[1]) if m else None


def fft_facts(evidence):
    """只解析可静态确认的简单赋值，无法确定的表达式不猜测。"""
    evidence = [e for e in evidence if not e.metadata.get("needs_review")]
    code = [e for e in evidence if e.source_type == "source_code"]
    text = "\n".join(re.sub(r"(?m)(%|//).*", "", e.content) for e in code)
    pattern = r"(?im)(?:^|;)\s*(?:fs|sample_rate)\s*=\s*(\d+(?:\.\d+)?)\s*(?:;|$)"
    rate = first(pattern, text)
    length = first(r"(?:^|;)\s*(?:N|len|length_xd)\s*=\s*(\d+)\s*(?:;|$)", text)
    show = first(r"\b(?:xd|x)\s*\(\s*1\s*:\s*(\d+)\s*\)", text)
    fft = re.search(r"\bfft\s*\(\s*(\w+)\s*(?:,\s*(\w+))?\s*\)", text, re.I)
    points = None
    parents = [e.evidence_id for e in code]
    for e in evidence:
        if e.source_type in INSTRUCTION | {"data", "user_statement"}:
            known = first(r"(?:xd\s*(?:的)?长度|信号长度|N)\s*(?:为|是|=|：|:)\s*(\d+)", e.content)
            hz = first(r"(?:采样率|\bfs)\s*(?:为|是|=|：|:)\s*([0-9]+(?:\.\d+)?)", e.content)
            if (known and not length) or (hz and not rate):
                parents.append(e.evidence_id)
                length = length or known
                rate = rate or hz
    if fft:
        vector, explicit = fft.groups()
        if explicit:
            if explicit.isdigit():
                points = int(explicit)
            else:
                points = first(rf"\b{re.escape(explicit)}\s*=\s*(\d+)\s*;", text)
        elif not re.search(
            r"zeros\s*\(|padarray|nextpow2|resample|decimate|downsample|upsample", text, re.I
        ):
            points = length
    return {
        "sample_rate_hz": rate,
        "fft_points": int(points) if points else None,
        "length": length,
        "display": show,
        "parents": parents,
    }


def detect(s: SessionState, course: Course, additional=()):
    evidence = list(s.evidence.values())
    code = [e for e in evidence if e.source_type == "source_code"]
    actual = [
        e.model_copy(update={"content": text}) for e in evidence for text in observation_texts(s, e)
    ]
    instructions = [e for e in evidence if e.source_type in INSTRUCTION]
    text = "\n".join(e.content for e in code)
    conflicts = []

    def flag(kind, desc, ids, question):
        conflicts.append(
            Conflict(
                kind=kind,
                description=desc,
                evidence_ids=list(dict.fromkeys(ids)),
                question=question,
            )
        )

    cross_check(code, actual, instructions, flag)
    ids = [e.evidence_id for e in code]
    toggle_ids = [
        e.evidence_id
        for e in code
        if re.search(r"toggle|!LED|LED\s*=\s*~|ODR\s*\^=", e.content, re.I)
    ]
    if toggle_ids:
        for ev in actual:
            if observed := re.search(r"常亮|一直亮|始终亮|不闪|没有闪|常灭|一直灭", ev.content):
                flag(
                    "led",
                    f"程序预期电平翻转，实际记录为“{observed[0]}”，两者不符。",
                    toggle_ids + [ev.evidence_id],
                    "请确认下载的固件版本、引脚接线及实际观察时长。",
                )
    # 只对明确起点的简单链和明确标注单位的中断周期作确定性比较。
    for guide in instructions:
        chain = re.search(
            r"从\s*([A-Za-z])\s*(?:深度优先|DFS).*?链图\s*([A-Za-z](?:\s*-\s*[A-Za-z])+)",
            guide.content,
        )
        period = first(r"(\d+(?:\.\d+)?)\s*ms\s*中断", guide.content)
        for record in actual:
            refs = [guide.evidence_id, record.evidence_id]
            observed_period = first(
                r"中断周期\s*(?:为|=|是)?\s*(\d+(?:\.\d+)?)\s*ms", record.content
            )
            if period and observed_period and period != observed_period:
                flag(
                    "period",
                    f"要求中断周期 {period:g} ms，记录为 {observed_period:g} ms。",
                    refs,
                    "请核对时钟、预分频与测量位置。",
                )
            output = re.search(r"输出\s*[:：]?\s*([A-Za-z](?:\s+[A-Za-z])+)", record.content)
            if chain and output:
                nodes = re.split(r"\s*-\s*", chain[2])
                if nodes[-1] == chain[1]:
                    nodes.reverse()
                if (
                    nodes[0] == chain[1]
                    and len(nodes) == len(set(nodes))
                    and nodes != output[1].split()
                ):
                    flag(
                        "dfs_order",
                        "从端点出发应依次访问 " + " ".join(nodes) + "，与记录不符。",
                        refs,
                        "请核对链图、遍历起点及运行输出。",
                    )
    required_c = any(
        re.search(
            r"(?:使用|用|要求|必须为)\s*(?:纯\s*)?C(?!\+)(?:\s*语言|\s|编写|实现|$)",
            ev.content,
            re.I,
        )
        for ev in instructions
    )
    cpp_allowed = any(
        "C++" in ev.content and "禁止" not in ev.content and "不得" not in ev.content
        for ev in instructions
    )
    if (required_c or (course.language == "C" and not cpp_allowed)) and STL.search(text):
        flag(
            "language",
            "要求使用 C，代码中检测到 C++ STL。",
            ids + [ev.evidence_id for ev in instructions],
            "请提交符合要求的 C 源程序，或提供允许使用 C++ 的教师说明。",
        )
    facts = fft_facts(evidence)
    for ev in actual + instructions:
        for key, label, pattern in [
            (
                "fft_points",
                "FFT 点数",
                r"(?:FFT\s*(?:点数|长度|points)|NFFT)\s*(?:为|是|=|：|:)\s*(\d+)",
            ),
            (
                "sample_rate_hz",
                "采样率",
                r"(?:采样率|\bfs)\s*(?:为|是|=|：|:)\s*([0-9]+(?:\.\d+)?)",
            ),
            ("display", "显示点数", r"(?:显示点数|显示前)\s*(?:为|是|=|：|:)?\s*(\d+)"),
        ]:
            val = first(pattern, ev.content)
            if code and val and facts[key] and val != facts[key]:
                flag(
                    "fft",
                    f"{label}存在冲突，静态参数为 {facts[key]:g}，另一份材料为 {val:g}。暂不定论。",
                    facts["parents"] + [ev.evidence_id],
                    "请确认实际运行脚本、输入长度、补零操作与采样配置。",
                )
    for item in additional:
        if len(set(item.evidence_ids)) < 2 or any(k not in s.evidence for k in item.evidence_ids):
            raise ToolError("conflict_needs_two_read_sources")
        flag("model", item.description, item.evidence_ids, item.question)
    s.conflicts = conflicts


def relevant(r, ev):
    step = STEP.search(r.description)
    supplied = STEP.findall(ev.content)
    if step and supplied and number(step[1]) not in {number(n) for n in supplied}:
        return False
    return True


# 明确的设备与测量对象可消歧；未标步骤的泛化描述不能填满所有条目。
_SUBJECTS = (
    r"LED|发光二极管|灯光|闪烁|亮灭|常亮|常灭",
    r"串口|USART|UART|波特率|串行口",
    r"室温|温度|摄氏度",
    r"按键|按钮|消抖|去抖",
    r"电压|伏特",
    r"电流|安培",
    r"队列|(?:入|出)队",
    r"入栈|出栈|栈顶|压栈",
)


def subjects(text):
    return {i for i, pat in enumerate(_SUBJECTS) if re.search(pat, text, re.I)}


def measurement_items(reqs):
    peers = [r for r in reqs if "experiment_result" in r.required_evidence]
    # 用户复述指导书中的同一项或追加分析时，不把它当作另一组测量。
    return [
        q
        for q in peers
        if not (
            q.source_reference == "user"
            and (
                any(
                    q.description in t.description
                    for t in peers
                    if t is not q and t.source_reference != "user"
                )
                or (
                    re.match(r"^(?:分析|验证)", q.description)
                    and not re.search(r"记录|测量|实测|输出|另|另一", q.description)
                )
            )
        )
    ]


def supports_result(r, text, peers, context):
    step = STEP.search(r.description)
    numbers = {number(x) for x in STEP.findall(text)}
    if step and numbers and number(step[1]) not in numbers:
        return False
    target = subjects(r.description)
    if (
        not target
        and len(context) == 1
        and re.search(r"记录(?:实际|本次)?(?:观察)?(?:现象|结果|运行记录)", r.description)
    ):
        target = context
    seen = subjects(text)
    if target and seen and target.isdisjoint(seen):
        return False
    if len(peers) <= 1 or (step and len(numbers) == 1):
        return True
    # 多项无编号时，需命中该项独有的对象。共享同一对象的多个指标需另行确认。
    others = set().union(*(subjects(q.description) for q in peers if q is not r))
    return bool((target - others) & seen)


def coverage(s):
    """按证据类型和条目核对，避免仅以章节是否存在判为完成。"""
    questions = []
    peers = measurement_items(s.task_requirements)
    context = set().union(
        *(subjects(r.description) for r in s.task_requirements if r.source_reference != "user")
    )
    observations = {k: observation_texts(s, e) for k, e in s.evidence.items()}
    for r in s.task_requirements:
        missing = []
        links = []
        for kind in r.required_evidence:
            hits = []
            for key, e in s.evidence.items():
                if not relevant(r, e):
                    continue
                if kind == "experiment_result":
                    match = any(
                        supports_result(r, text, peers, context) for text in observations[key]
                    )
                elif kind == "answer":
                    match = (
                        local(s, e)
                        and e.source_type in RECORD
                        and classify(e.content) == "exercise"
                        and bool(re.search(r"(?:答[案复]?|解答)\s*[：:]\s*[^。；：:\s]", e.content))
                    )
                elif kind == "screenshot":
                    match = local(s, e) and (
                        e.source_type == "screenshot"
                        or (e.source_type in RECORD and "asset" in e.metadata)
                    )
                else:
                    match = e.source_type == kind and (local(s, e) or kind in REFERENCES)
                if match:
                    hits.append(key)
            if not hits:
                missing.append(kind)
            links += hits
        r.linked_evidence = list(dict.fromkeys(links))
        related = [
            c
            for c in s.conflicts
            if (c.kind == "fft" and re.search(r"FFT|频|采样|显示|程序|代码", r.description, re.I))
            or (c.kind == "led" and "experiment_result" in r.required_evidence)
            or (c.kind == "language" and "source_code" in r.required_evidence)
            or (
                c.kind in {"period", "dfs_order", "model", "baud", "alias", "fifo"}
                and set(c.evidence_ids) & set(links + [r.source_reference])
            )
        ]
        if related:
            r.status = "存在矛盾"
            r.missing_reason = related[0].question
        elif missing:
            r.status = "部分完成" if links else "缺少材料"
            labels = {
                "experiment_result": "本次实测或运行记录",
                "source_code": "源代码",
                "screenshot": "本次截图",
                "calculated_result": "可复核的计算及参数",
                "answer": "对应题目的解答依据",
                "exercise_text": "习题原文",
                "historical_report": "参考报告",
                "teacher_requirement": "教师要求",
                "experiment_guide": "实验指导书",
            }
            r.missing_reason = "请补充" + "、".join(labels.get(k, k) for k in missing) + "。"
            questions.append(f"{r.requirement_id} {r.description[:70]} · {r.missing_reason}")
        else:
            r.status = "已完成"
            r.missing_reason = ""
    s.missing_information = list(dict.fromkeys([c.question for c in s.conflicts] + questions))
    s.checked = True
