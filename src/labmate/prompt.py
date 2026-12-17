from importlib.resources import files
from string import Template

from .models import AgentState

VERSION = "v1"


def initial_messages(state: AgentState) -> list[dict]:
    base = files("labmate").joinpath("prompts")
    system = Template(base.joinpath(f"system.{VERSION}.md").read_text("utf-8"))
    rules = base.joinpath(f"{state.task_type}.{VERSION}.md").read_text("utf-8")
    prompt = system.substitute(course_id=state.course_id, task_type=state.task_type, rules=rules)
    return [{"role": "system", "content": prompt}, {"role": "user", "content": state.user_goal}]
