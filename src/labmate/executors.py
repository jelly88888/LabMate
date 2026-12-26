"""执行器共用 Session。图检查点只保留控制信息，材料与答复仅由 Journal 管理。"""

from time import perf_counter
from typing import Protocol, TypedDict

from .models import Status


class Flow(TypedDict, total=False):
    revision: int
    step: int
    status: str


class AgentExecutor(Protocol):
    def run(self, rt, stop=None): ...


def cancelled(stop):
    return stop is not None and stop.is_set()


class NativeExecutor:
    def run(self, rt, stop=None):
        while rt.state.status == Status.RUNNING and not cancelled(stop):
            rt.step()
        return rt.state


class LangGraphExecutor:
    def run(self, rt, stop=None):
        from langgraph.checkpoint.sqlite import SqliteSaver
        from langgraph.graph import END, START, StateGraph
        from langgraph.types import Command, interrupt
        from langsmith import tracing_context

        from .api.store import ordinary

        s = rt.state

        def snapshot():
            return Flow(revision=s.revision, step=s.current_step, status=s.status.value)

        def plan(_):
            rt.plan()
            rt.store.event(s, "graph_plan", perf_counter(), action="按最新证据更新子目标")
            return snapshot()

        def step(_):
            if not cancelled(stop):
                rt.step()
            return snapshot()

        def verify(_):
            rt.store.event(
                s,
                "graph_verify",
                perf_counter(),
                action=f"核查 {len(s.evidence)} 条证据，待补 {len(s.pending_requirements)} 项",
            )
            if s.status == Status.COMPLETED and (not s.cited or s.pending_requirements):
                s.status = Status.FAILED
                s.errors.append("incomplete_verification")
            return snapshot()

        def route(_):
            if cancelled(stop):
                return END
            if s.status == Status.WAITING:
                return "AskHuman"
            if s.status == Status.RUNNING:
                return (
                    "Plan"
                    if s.conflicts or s.progress_stalls or s.strategy == "plan"
                    else "ExecuteTools"
                )
            return END

        def ask(_):
            # 中断节点可能重入，用户修订在 Session 初始化时仅应用一次。
            interrupt({"task": s.task_id, "step": s.current_step})
            return snapshot()

        g = StateGraph(Flow)
        for name, fn in [
            ("Plan", plan),
            ("ExecuteTools", step),
            ("VerifyEvidence", verify),
            ("AskHuman", ask),
        ]:
            g.add_node(name, fn)
        g.add_edge(START, "Plan")
        g.add_edge("Plan", "ExecuteTools")
        g.add_edge("ExecuteTools", "VerifyEvidence")
        g.add_conditional_edges("VerifyEvidence", route)
        g.add_edge("AskHuman", "Plan")
        cfg = {"configurable": {"thread_id": s.task_id}, "recursion_limit": 500}
        path = ordinary(rt.store.path / "graph.sqlite3")
        for suffix in ("-wal", "-shm", "-journal"):
            ordinary(path.with_name(path.name + suffix))
        with tracing_context(enabled=False), SqliteSaver.from_conn_string(str(path)) as db:
            graph = g.compile(checkpointer=db)
            old = graph.get_state(cfg)
            resume = "AskHuman" in old.next and old.values.get("step") == s.current_step
            graph.invoke(Command(resume=True) if resume else snapshot(), cfg)
            rt.store.event(
                s,
                "graph_interrupt" if graph.get_state(cfg).next else "graph_end",
                perf_counter(),
                action="从人工检查点恢复" if resume else "已保存图状态",
            )
            rt.store.save(s)
        return s


def execute(rt, stop=None):
    return (LangGraphExecutor() if rt.state.executor == "langgraph" else NativeExecutor()).run(
        rt, stop
    )
