"""V0.2 的证据、要求、覆盖和任务快照契约。"""

import hashlib
from typing import Literal

from pydantic import BaseModel, computed_field

from .models import Record, Status
from .revisions import Update

Source = Literal[
    "teacher_requirement",
    "experiment_guide",
    "lecture",
    "historical_report",
    "template",
    "source_code",
    "experiment_result",
    "screenshot",
    "video",
    "user_statement",
    "calculated_result",
    "model_inference",
    "personal",
    "data",
    "unknown",
]


def digest(*parts: str) -> str:
    return hashlib.sha256("\0".join(parts).encode()).hexdigest()[:20]


class Part(BaseModel):
    location: str
    content: str
    page_number: int | None = None
    slide_number: int | None = None
    line_range: tuple[int, int] | None = None
    metadata: dict = {}


class Document(BaseModel):
    document_id: str
    file_name: str
    file_path: str
    file_hash: str
    file_type: str
    course_id: str
    experiment_id: str
    source_type: Source
    content: list[Part] = []
    metadata: dict = {}
    parse_status: Literal["ok", "partial", "unsupported", "error"] = "ok"


class Evidence(Part):
    evidence_id: str
    document_id: str
    course_id: str
    experiment_id: str
    file_hash: str
    source_type: Source
    extraction_method: str
    file_path: str


class Requirement(BaseModel):
    requirement_id: str
    description: str
    source_reference: str
    required_evidence: list[str]
    status: Literal["已完成", "部分完成", "缺少材料", "存在矛盾", "尚未处理"] = "尚未处理"
    linked_evidence: list[str] = []
    output_section: str = ""
    missing_reason: str = ""


class Conflict(BaseModel):
    kind: str
    description: str
    evidence_ids: list[str]
    question: str


class SessionState(BaseModel):
    task_id: str
    course_id: str
    experiment_id: str
    user_request: str
    demo: bool
    status: Status = Status.INITIALIZED
    plan: list[str] = []
    agenda: list[dict] = []
    custom_plan: bool = False
    executor: str = "native"
    strategy: str = "offline"
    context_mode: str = "managed"
    memories: list[str] = []
    skill: dict = {}
    prompt_version: str = "v3"
    cost: float | None = None
    current_step: int = 0
    available_tools: list[str] = []
    manifest: dict[str, str] = {}
    evidence: dict[str, Evidence] = {}
    task_requirements: list[Requirement] = []
    conflicts: list[Conflict] = []
    missing_information: list[str] = []
    tool_history: list[Record] = []
    messages: list[dict] = []
    errors: list[str] = []
    token_usage: dict[str, int] | None = None
    usage_unknown: bool = False
    pending_question: str | None = None
    draft: list[dict] = []
    progress_stalls: int = 0
    original_request: str = ""
    updates: list[Update] = []
    exclusions: list[str] = []
    excluded_documents: dict[str, str] = {}
    ocr_ids: list[str] = []
    locked_evidence: list[str] = []
    context_info: dict = {}
    revision: int = 0
    answers: list[str] = []
    stale_ids: list[str] = []
    elapsed: float = 0.0
    retrieval_details: dict = {}
    retrieval_mode: str = "bm25"
    phase: str = "discover"
    request_count: int = 0
    failed_requests: int = 0
    retries: int = 0
    mode: str = "offline"
    reviewed: list[str] = []
    searched: bool = False
    checked: bool = False
    cited: bool = False

    @property
    def task_status(self):
        return self.status

    @task_status.setter
    def task_status(self, value):
        self.status = value

    @computed_field
    @property
    def step_count(self) -> int:
        return self.current_step

    @computed_field
    @property
    def evidence_ids(self) -> list[str]:
        return list(self.evidence)

    @computed_field
    @property
    def completed_requirements(self) -> list[str]:
        return [r.requirement_id for r in self.task_requirements if r.status == "已完成"]

    @computed_field
    @property
    def pending_requirements(self) -> list[str]:
        return [r.requirement_id for r in self.task_requirements if r.status != "已完成"]
