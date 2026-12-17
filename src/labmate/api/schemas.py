from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

Short = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
CourseKey = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_-]{0,31}$")]
Job = Annotated[str, StringConstraints(pattern=r"^[0-9]{2,4}$")]


class Payload(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class NewTask(Payload):
    course_id: CourseKey
    job: Job
    request: str = Field(min_length=1, max_length=5000)
    demo: bool = False


class Start(Payload):
    answer: str = Field("", max_length=5000)
    online: bool = False
    vision: bool = False
    embeddings: bool = False
    authorization: str = ""


class Archive(Payload):
    archived: bool
