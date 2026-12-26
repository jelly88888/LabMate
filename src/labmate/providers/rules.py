"""离线决策器只选择工具；不读磁盘、不生成实测、不依赖示例答案。"""

import json

from ..analysis import fft_facts
from ..models import Reply, ToolCall


class Rules:
    model = "offline-rules-v2"

    def __init__(self, state, library):
        self.state = state
        self.library = library
        self.serial = len(state.tool_history)

    def call(self, name, **kwargs):
        self.serial += 1
        return ToolCall(
            id=f"local_{self.serial}", name=name, arguments=json.dumps(kwargs, ensure_ascii=False)
        )

    def respond(self, messages, tools):
        s = self.state

        def one(name, **kwargs):
            return Reply(calls=[self.call(name, **kwargs)])

        if s.phase == "discover":
            return one("list_materials")
        # 对照组改变决策粒度与检索时机，保持工具权限与核查条件一致。
        if (
            s.strategy == "plan"
            and not s.custom_plan
            and any(t["function"]["name"] == "revise_plan" for t in tools)
        ):
            return one(
                "revise_plan",
                goals=[
                    {k: r[k] for k in ("goal", "dependencies", "materials", "tools", "condition")}
                    | {"done": r["status"] == "已完成"}
                    for r in s.agenda
                ],
            )
        if not s.searched and s.strategy != "plan":
            return one(
                "search_knowledge",
                query=(
                    s.user_request + " " + " ".join(s.memories) + " " + self.library.course.analysis
                )[:500],
                top_k=5,
            )
        reads = []
        for doc in self.library.docs.values():
            if doc.source_type in {"lecture", "historical_report", "personal"}:
                continue
            if not doc.content:
                continue
            for i in range(0, len(doc.content), 10):
                if f"{doc.document_id}:{i}" not in s.reviewed:
                    name = "inspect_code" if doc.source_type == "source_code" else "read_evidence"
                    reads.append(self.call(name, document_id=doc.document_id, offset=i, limit=10))
                    if len(reads) == (1 if s.strategy == "react" else 12):
                        return Reply(calls=reads)
        if reads:
            return Reply(calls=reads)
        if not s.searched:
            return one(
                "search_knowledge",
                query=(s.user_request + " " + " ".join(s.memories))[:500],
                top_k=5,
            )
        if not s.task_requirements or s.phase == "listed":
            return one("check_requirements")
        if s.phase != "conflicts":
            return one("check_conflicts")
        facts = fft_facts(s.evidence.values())
        if (
            facts["fft_points"]
            and facts["sample_rate_hz"]
            and len(facts["parents"]) <= 50
            and not any(c.kind == "fft" for c in s.conflicts)
            and not any(e.source_type == "calculated_result" for e in s.evidence.values())
        ):
            return one(
                "calculate_fft_spacing",
                sample_rate_hz=facts["sample_rate_hz"],
                fft_points=facts["fft_points"],
                evidence_ids=facts["parents"],
            )
        if not s.draft and s.evidence:
            return one("generate_draft")
        if s.draft and not s.cited:
            return one("validate_citations")
        return one(
            "ask_user",
            question=("\n".join(s.missing_information) or "请补充本实验指导书和运行记录。")[:1500],
        )
