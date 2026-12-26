# 两个执行器

NativeExecutor 循环调用 Session.step，适合快速复测。LangGraphExecutor 使用 StateGraph、条件边和 SqliteSaver。Plan 刷新子目标，ExecuteTools 执行一轮，VerifyEvidence 检查完成门槛。错误、冲突或计划模式返回 Plan，普通轮次直接继续。等待用户时进入 AskHuman。参见 [LangGraph 中断语义](https://docs.langchain.com/oss/python/langgraph/interrupts)。

每个任务在 runs 下有独立 graph.sqlite3，thread_id 使用任务 ID。图只保存步骤、修订号和状态。人工回复先应用于 Journal 的新修订，匹配同一步的中断后使用 Command(resume=True) 继续。中断节点没有写文件等副作用。取消或切换执行器从最近业务快照重建。仅支持单进程，不保证崩溃瞬间的外部调用恰好执行一次。关闭 LangSmith tracing。

默认离线规则批量读取。离线 ReAct 对照逐个读取，计划策略先制定子目标，再读取和检索。在线 ReAct 根据最新观察自主选工具，计划策略额外注册 revise_plan，拒绝不存在的文档、工具和循环依赖。子目标完成状态由规划方报告，最终完成仍由引用和缺项检查决定。在工作台用策略按钮选择，调试器按轮查看。运行 pytest tests/v3/test_graph.py 验证六个组合。
