"""轨迹契约限于公开动作和回执。结构校验之后必须另做工具重放。"""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from ..models import ToolCall


class Strict(BaseModel):
    model_config = ConfigDict(
        extra="forbid", strict=True, allow_inf_nan=False, hide_input_in_errors=True
    )


class Turn(Strict):
    turn: int = Field(ge=1)
    before: str
    after: str
    intermediate: str
    action: list[ToolCall] = Field(min_length=1, max_length=32)
    messages: list[dict]
    response: str | None
    next_input: list[dict] | None
    evidence_ids: list[str]
    elapsed: float = Field(ge=0)
    reward: float = Field(ge=0, le=1)

    @model_validator(mode="after")
    def paired(self):
        ids = [c.id for c in self.action]
        if (
            not self.messages
            or len(set(ids)) != len(ids)
            or ids != [msg.get("tool_call_id") for msg in self.messages[1:]]
        ):
            raise ValueError("回执编号不完整")
        return self


class Episode(Strict):
    schema_version: Literal["labmate.episode.v1"] = Field(alias="schema")
    episode_id: str = Field(pattern="^[0-9a-f]{32}$")
    task_id: str
    scenario: str
    source_group: str
    split: Literal["train", "dev", "test"]
    seed: int
    dataset: str
    tools: list[dict] = Field(min_length=11, max_length=11)
    input: list[dict]
    steps: list[Turn]
    max_steps: int = Field(ge=1, le=100)
    timeout: float = Field(gt=0, le=600)
    provider: Literal["manual", "mock", "rules", "teacher", "student"]
    model: str
    profile: (
        Literal["actions-v5", "actions-v5.1", "actions-v5.2", "actions-v5.3", "actions-v6"] | None
    ) = None
    revision: str | None
    errors: list[str]
    fallback: None
    contracts: str
    temperature: float = 0
    reason: str
    terminated: bool
    truncated: bool
    score: dict
    step_count: int
    cost: float | None = None
    usage: list[dict | None] = []
    retries: int = 0
    latency: float = Field(ge=0)
    hash: str = Field(pattern="^[0-9a-f]{64}$")
