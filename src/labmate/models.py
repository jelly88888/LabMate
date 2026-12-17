"""持久化状态、工具协议和最终报告共享一组带约束的类型。"""

from enum import StrEnum
from typing import Annotated, Any, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator


class Schema(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)


Text = Annotated[str, StringConstraints(min_length=1, max_length=1600)]
FileID = Annotated[str, StringConstraints(pattern=r"^F[0-9]{4,}$")]
EvidenceID = Annotated[str, StringConstraints(pattern=r"^E[0-9]{4,}$")]


class Status(StrEnum):
    INITIALIZED = "initialized"
    PLANNING = "planning"
    PENDING = "pending"
    RUNNING = "running"
    WAITING = "waiting_for_user"
    COMPLETED = "completed"
    FAILED = "failed"
    LIMIT = "step_limit_reached"


class FileInfo(BaseModel):
    file_id: str
    file_name: str
    scope: Literal["task", "course"]
    kind: Literal["text", "document", "code"]
    size: int


class Evidence(BaseModel):
    evidence_id: str
    file_id: str
    file_name: str
    source_location: str
    content: str
    source_type: Literal["text", "document", "code"]


class Claim(Schema):
    text: Text
    evidence_ids: list[EvidenceID] = Field(min_length=1, max_length=20)


class Finding(Claim):
    category: Literal["observation", "expected", "theory", "inference", "unconfirmed"]


class Review(Schema):
    verdict: Literal["consistent", "inconsistent", "insufficient", "conflict"]
    requirements: list[Claim] = Field(max_length=40)
    findings: list[Finding] = Field(min_length=1, max_length=60)
    missing_materials: list[Text] = Field(max_length=30)

    @model_validator(mode="after")
    def validate_missing(self):
        if self.verdict in {"insufficient", "conflict"} and not self.missing_materials:
            raise ValueError("信息不足或冲突时必须列出需要补充、确认的内容")
        return self


class Question(Schema):
    question: Text


class ToolCall(Schema):
    id: Text
    name: Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]{1,64}$")]
    # 保留协议中的原始 JSON 字符串，参数错误也要返回对应的 tool_call_id。
    arguments: str

    def wire(self) -> dict:
        return {
            "id": self.id,
            "type": "function",
            "function": {"name": self.name, "arguments": self.arguments},
        }


class Reply(BaseModel):
    calls: list[ToolCall] = Field(default_factory=list, max_length=32)
    content: str | None = None
    usage: dict[str, int] | None = None

    @model_validator(mode="after")
    def validate_ids(self):
        if len({call.id for call in self.calls}) != len(self.calls):
            raise ValueError("同一轮的工具编号必须唯一")
        return self


class ToolResult(BaseModel):
    ok: bool
    data: dict[str, Any] | None = None
    error: str | None = None


class Record(BaseModel):
    step: int
    tool_call_id: str
    name: str
    arguments: str
    result: ToolResult


class AgentState(BaseModel):
    task_id: str = Field(default_factory=lambda: uuid4().hex)
    course_id: str
    user_goal: str
    task_type: Literal["review", "inventory"] = "review"
    task_status: Status = Status.PENDING
    current_step: int = 0
    messages: list[dict[str, Any]] = Field(default_factory=list)
    available_files: list[FileInfo] = Field(default_factory=list)
    evidence: list[Evidence] = Field(default_factory=list)
    requirements: list[Claim] = Field(default_factory=list)
    missing_materials: list[str] = Field(default_factory=list)
    tool_history: list[Record] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)
    pending_question: str | None = None
    final_result: Review | None = None
