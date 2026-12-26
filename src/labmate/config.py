"""本地设置只在入口加载，凭据不进入任务状态。"""

import os
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from dotenv import dotenv_values
from pydantic import BaseModel, ConfigDict, Field, SecretStr


class Settings(BaseModel):
    model_config = ConfigDict(frozen=True, hide_input_in_errors=True)
    api_key: SecretStr = SecretStr("")
    base_url: str = "https://api.openai.com/v1"
    model: str = ""
    vision_model: str = ""
    embedding_model: str = ""
    reranker_model: str = ""
    evaluation_model: str = ""
    tool_protocol: Literal["native", "structured", "json"] = "native"
    stream: bool = False
    max_requests: int = Field(40, ge=1, le=500)
    max_output: int = Field(4096, ge=64, le=64000)
    budget: float = Field(0, ge=0, le=10000)
    input_price: float = Field(0, ge=0, le=100000)
    output_price: float = Field(0, ge=0, le=100000)
    max_retries: int = Field(default=2, ge=0, le=4)
    context_tokens: int = Field(64000, ge=4000, le=1000000)
    context_chars: int = Field(default=24000, ge=4000, le=200000)
    timeout: float = Field(default=60, gt=0, le=600)
    max_steps: int = Field(default=12, ge=1, le=100)
    temperature: float = Field(default=0, ge=0, le=2)

    @classmethod
    def load(cls, path: Path = Path(".env")) -> "Settings":
        values = {**dotenv_values(path, interpolate=False), **os.environ}
        for old, new in (
            ("LAB_KEY", "LABMATE_API_KEY"),
            ("LAB_MODEL", "LABMATE_MODEL"),
            ("LAB_BASE_URL", "LABMATE_BASE_URL"),
        ):
            if old in values and not values.get(new):
                values[new] = values[old]
        return cls.model_validate(
            {
                name: values[key]
                for name in cls.model_fields
                if (key := "LABMATE_" + name.upper()) in values and values[key] is not None
            }
        )

    def endpoint(self) -> str:
        url = urlsplit(self.base_url)
        if not self.api_key.get_secret_value().strip() or not self.model.strip():
            raise ValueError("在线模式需要 LABMATE_API_KEY 和 LABMATE_MODEL")
        local = url.hostname in {"localhost", "127.0.0.1", "::1"}
        if (
            not url.hostname
            or url.username is not None
            or url.query
            or url.fragment
            or not (url.scheme == "https" or (local and url.scheme == "http"))
        ):
            raise ValueError("请使用不含凭据和查询参数的 HTTPS 地址，本机可使用 HTTP")
        return self.base_url.rstrip("/") + "/chat/completions"
