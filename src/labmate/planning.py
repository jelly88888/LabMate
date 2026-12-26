"""计划是可修订的任务约束。不会把模型工具强制改为规则选择。"""

from pydantic import Field

from .models import Schema, Text
from .registry import Tool, ToolError


class Goal(Schema):
    goal: Text
    dependencies: list[int]
    materials: list[Text]
    tools: list[Text]
    condition: Text
    done: bool = False


class Proposal(Schema):
    goals: list[Goal] = Field(min_length=1, max_length=10)


def revise(ctx, p):
    s = ctx.state
    rows = []
    for i, g in enumerate(p.goals):
        if (
            not set(g.dependencies) <= set(range(i))
            or not set(g.tools) <= set(s.available_tools)
            or not set(g.materials) <= set(s.manifest)
        ):
            raise ToolError("invalid_plan_reference")
        rows.append(
            {
                "task_id": s.task_id,
                "id": i,
                **g.model_dump(),
                "status": "已完成" if g.done else "待执行",
            }
        )
    s.agenda = rows
    s.custom_plan = True
    return {"agenda": rows}


def plan_tool():
    return Tool(
        "revise_plan",
        "设置或修订子目标，依赖按零开始的前序索引填写，材料只能填已列出的文档编号。",
        Proposal,
        revise,
    )


def refresh(s):
    if not s.custom_plan:
        items = [
            ("盘点材料", ["list_materials"], "已扫描目录", s.phase != "discover"),
            (
                "定位证据",
                ["search_knowledge", "read_evidence", "inspect_code", "inspect_image"],
                "已读相关片段",
                bool(s.evidence),
            ),
            ("检查教师要求", ["check_requirements", "check_conflicts"], "完成差异核查", s.checked),
        ]
        if s.conflicts:
            items.append(
                ("复核冲突来源", ["read_evidence", "check_conflicts"], "冲突已解决", False)
            )
        items.extend(
            [
                ("分章节写作", ["generate_draft"], "已有可核查内容", bool(s.draft)),
                ("校验引用", ["validate_citations"], "引用有效", s.cited),
            ]
        )
        if s.missing_information or s.pending_question:
            items.append(("等待补充", ["ask_user"], "收到缺失信息", False))
        s.agenda = [
            dict(
                task_id=s.task_id,
                id=i,
                goal=goal,
                dependencies=[i - 1] if i else [],
                materials=list(s.manifest)[:12] if i == 1 else [],
                tools=tools,
                condition=condition,
                status="已完成" if done else "待执行",
            )
            for i, (goal, tools, condition, done) in enumerate(items)
        ]
    elif s.status.value == "completed":
        for item in s.agenda:
            item["status"] = "已完成"
    s.plan = [item["goal"] + " · " + item["status"] for item in s.agenda]
