"""V0.2 复用 Runtime 的批处理、参数校验、工具消息配对和轮次限制。"""

import json
import re
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from time import perf_counter
from uuid import uuid4

from .actions import Workspace, registry
from .analysis import new_fact
from .config import Settings
from .context import compact, initial, size
from .domain import SessionState
from .journal import Journal
from .models import Status
from .planning import plan_tool, refresh
from .providers.rules import Rules
from .registry import arguments
from .revisions import revise
from .runtime import Runtime


class Session(Runtime):
    def __init__(
        self,
        root,
        library,
        request,
        *,
        settings=None,
        previous=None,
        answer=None,
        provider=None,
        vision=False,
        embeddings=False,
        task_id=None,
        executor="native",
        strategy="offline",
        prompt_version="v3",
        memories=None,
        context_mode="managed",
        skill=None,
    ):
        started = perf_counter()
        self.settings = settings or Settings()
        course = library.course
        s = previous or SessionState(
            task_id=task_id or uuid4().hex,
            course_id=course.course_id,
            experiment_id=library.job,
            user_request=request,
            demo=library.demo,
        )
        if (s.course_id, s.experiment_id, s.demo) != (course.course_id, library.job, library.demo):
            raise ValueError("恢复范围不匹配")
        if not request.strip() or not library.job:
            raise ValueError("请提供实验和目标")
        if (
            executor not in {"native", "langgraph"}
            or strategy not in {"offline", "plan", "react"}
            or prompt_version not in {"v1", "v2", "v3"}
        ):
            raise ValueError("配置无效")
        s.executor, s.strategy, s.prompt_version, s.context_mode = (
            executor,
            strategy,
            prompt_version,
            context_mode,
        )
        s.memories = list(memories or [])
        s.skill = skill or {}
        s.custom_plan = False
        self.state = s
        self.registry = registry()
        if strategy == "plan":
            self.registry.register(plan_tool())
        self.provider = provider or Rules(s, library)
        self.ctx = Workspace(s, library, provider if vision else None)
        self.store = Journal(
            root,
            s,
            self.provider.model,
            self.settings.api_key.get_secret_value(),
            course,
            previous is not None,
        )
        if embeddings:
            library.embedder = provider
        self.max_steps = s.current_step + self.settings.max_steps
        self._counts = Counter()
        self._request_index = 0
        self._retry_index = 0
        manifest = {k: v.file_hash for k, v in library.docs.items()}
        s.available_tools = list(self.registry.tools)
        s.mode = "online" if provider else "offline"
        if not s.original_request:
            s.original_request = s.user_request
        ocr_ids = sorted(k for k, e in library.parts.items() if e.extraction_method == "ocr")
        if previous:
            self._refresh(library, answer, manifest)
        else:
            for clause in re.split(r"[。；\n]", s.user_request):
                if re.search(
                    r"(?:我(?:的)?(?:实际)?(?:实测|观察到)|实际现象[为是：:]|实际观察[为是：:])",
                    clause,
                ):
                    new_fact(s, "user_statement", self.store.clean(clause), "user_request")
            self.store.event(s, "init", started)
            s.plan = ["定位本实验的要求与材料", "查找相应依据", "核对冲突和缺项", "生成并核验草稿"]
        if not s.messages:
            s.messages = initial(course, self.store.clean(s.user_request), prompt_version)
        else:
            s.messages[0] = initial(course, "", prompt_version)[0]
        self.plan()
        s.ocr_ids = ocr_ids
        s.manifest = manifest
        s.status = Status.PLANNING
        self.store.event(
            s, "resume" if previous else "planning", started, action="核对范围及材料版本"
        )
        s.status = Status.RUNNING
        s.elapsed += perf_counter() - started
        self.store.save(s)

    def _refresh(self, lib, answer, manifest):
        s = self.state
        s.revision += 1
        s.pending_question = None
        s.progress_stalls = 0
        revise(s, lib, self.store.clean(answer or ""), manifest)
        if (
            manifest == s.manifest
            and not answer
            and sorted(k for k, e in lib.parts.items() if e.extraction_method == "ocr") == s.ocr_ids
        ):
            for record in s.tool_history:
                if record.step > s.current_step - self.settings.max_steps:
                    try:
                        raw = json.dumps(
                            arguments(record.arguments), sort_keys=True, ensure_ascii=False
                        )
                    except (ValueError, RecursionError):
                        raw = record.arguments
                    self._counts[(record.name, raw)] += 1
            return
        # 新材料触发重算。保留未变更的原始证据与明确答复，不把过期历史发送给模型。
        keep = {
            key: ev
            for key, ev in s.evidence.items()
            if key in lib.parts or ev.extraction_method in {"user_answer", "user_request"}
        }
        s.stale_ids = sorted((set(s.stale_ids) | set(s.evidence)) - set(keep) - set(lib.parts))
        s.evidence = keep
        if answer and answer.strip():
            text = self.store.clean(answer.strip())
            s.answers.append(text)
            for change in s.updates:
                if change.version != s.revision or change.kind not in {"answer", "correct"}:
                    continue
                if change.kind == "correct":
                    for k, e in list(s.evidence.items()):
                        if e.source_type == "user_statement" and any(
                            w in change.text and w in e.content
                            for w in ("采样率", "FFT", "LED", "下标")
                        ):
                            s.stale_ids.append(k)
                            del s.evidence[k]
                new_fact(
                    s,
                    "user_statement",
                    change.text,
                    "user_answer",
                    metadata={"intent": change.intent},
                )
        s.reviewed = []
        s.searched = False
        s.cited = False
        s.checked = False
        s.phase = "discover"
        s.draft = []
        s.task_requirements = []
        s.conflicts = []
        s.missing_information = []
        s.messages = []
        s.plan = ["重新核对新增或更改的材料", "复查已有结论与引用"]

    def plan(self):
        refresh(self.state)

    def model_messages(self):
        view = compact(self.state, self.settings.context_chars, self.settings.context_tokens)
        self.store.event(self.state, "context", perf_counter(), context_chars=size(view))
        return view

    def batch(self, calls):
        # 只有互不依赖、来自不同文档的分页读取可并行。线程只改私有快照，串行提交结果。
        if len(calls) < 2 or any(c.name not in {"read_evidence", "inspect_code"} for c in calls):
            return super().batch(calls)
        try:
            ids = {arguments(c.arguments).get("document_id") for c in calls}
        except (TypeError, ValueError, RecursionError):
            return super().batch(calls)
        if len(ids) != len(calls) or not ids <= self.ctx.library.docs.keys():
            return super().batch(calls)

        def prepare(c):
            start = perf_counter()
            ctx = Workspace(
                self.state.model_copy(update={"evidence": {}, "reviewed": []}), self.ctx.library
            )
            return self.registry.invoke(ctx, c, batched=True), start

        with ThreadPoolExecutor(max_workers=4) as pool:
            work = [pool.submit(prepare, c) for c in calls]
            for c, future in zip(calls, work, strict=True):
                self._execute(c, True, future)

    def progress(self):
        s = self.state
        return (
            s.phase,
            str(s.agenda) if s.custom_plan else "",
            len(s.evidence),
            len(s.task_requirements),
            len(s.conflicts),
            len(s.draft),
            len(s.reviewed),
            s.searched,
            s.cited,
            s.checked,
        )

    def step(self):
        self.plan()
        self._before = self.progress()
        return super().step()

    def _finish_step(self, started):
        s = self.state
        s.elapsed += perf_counter() - started
        if s.status == Status.RUNNING:
            s.progress_stalls = s.progress_stalls + 1 if self.progress() == self._before else 0
            if s.progress_stalls >= 3:
                s.status = Status.FAILED
                s.errors.append("no_progress")
        requests = getattr(self.provider, "requests", [])
        for entry in requests[self._request_index :]:
            s.request_count += 1
            if entry.get("failed"):
                s.failed_requests += 1
            usage = entry["usage"]
            if not usage or "total_tokens" not in usage:
                s.usage_unknown = True
            if usage:
                if s.token_usage is None:
                    s.token_usage = usage.copy()
                else:
                    s.token_usage = {
                        k: v + usage[k] for k, v in s.token_usage.items() if k in usage
                    }
            if entry["route"] != "chat/completions" or entry["model"] != self.provider.model:
                self.store.event(
                    s, "auxiliary_request", started, action=entry["route"], token_usage=usage
                )
        self._request_index = len(requests)
        retries = getattr(self.provider, "retries", 0)
        s.retries += retries - self._retry_index
        self._retry_index = retries
        if requests and all(q.get("cost") is not None for q in requests):
            s.cost = sum(q["cost"] for q in requests)
        if requests:
            s.context_info["cache_tokens"] = (requests[-1].get("usage") or {}).get("cached_tokens")
        self.plan()
        return super()._finish_step(started)
