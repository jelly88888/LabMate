import { useMode } from "./Settings";
import { Review } from "./Review";
import { useEffect, useRef, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { useNavigate } from "react-router-dom";
import {
  ArrowUp,
  PanelRight,
  Square,
  Check,
  Clock3,
  ChevronDown,
  LoaderCircle,
  Activity,
  TriangleAlert,
  CircleCheck,
  Plus,
} from "lucide-react";
import { Debug } from "./Memory";
import { api, useData, errors, statuses, type Task, type Course } from "./api";
import { Empty, CourseIcon } from "./ui";
import { FilePick, Staged, useUploads } from "./files";
import "./workspace.css";

export type EventRow = {
  step: number;
  revision: number;
  timestamp: string;
  event: string;
  status: string;
  tool_name: string | null;
  tool_arguments: string;
  tool_result?: { details?: Record<string, unknown>; mode?: string };
  evidence_ids: string[];
  execution_time: number;
  error?: string;
  action?: string;
  token_usage?: Record<string, number>;
};
export type FullTask = Task & {
  active_model?: string;
  trace: EventRow[];
  summary: {
    model?: string;
    completed_tasks?: number;
    total_tasks?: number;
    conflicts?: number;
    steps?: number;
    revision?: number;
    elapsed_seconds?: number;
    retrieval_mode?: string;
  };
};
const names: Record<string, string> = {
  list_materials: "扫描实验材料",
  search_knowledge: "检索相关知识",
  read_evidence: "读取材料片段",
  inspect_image: "分析实验图像",
  inspect_code: "读取程序代码",
  calculate_fft_spacing: "计算频率间隔",
  check_requirements: "核对实验要求",
  check_conflicts: "检查证据冲突",
  generate_draft: "生成报告草稿",
  validate_citations: "校验报告引用",
  ask_user: "请求补充信息",
};
function outcome(r: EventRow) {
  const d = r.tool_result?.details;
  if (!d) return r.error || "";
  return [
    d.documents != null ? "发现 " + d.documents + " 份材料" : "",
    d.evidence != null ? "获取 " + d.evidence + " 条证据" : "",
    d.requirements != null ? "提取 " + d.requirements + " 项要求" : "",
    d.conflicts != null ? "发现 " + d.conflicts + " 项冲突" : "",
    d.draft != null ? "生成 " + d.draft + " 条草稿内容" : "",
    d.spacing_hz != null ? String(d.spacing_hz) + " Hz" : "",
    d.valid_ids != null ? "已核对 " + d.valid_ids + " 条引用" : "",
  ]
    .filter(Boolean)
    .join(" · ");
}
export function Timeline({ rows }: { rows: EventRow[] }) {
  const [tech, set] = useState(false);
  const visible = rows.filter(
    (r) =>
      tech || ["tool", "scan", "cancel", "resume"].includes(r.event) || r.error,
  );
  return (
    <div className="timeline">
      <header>
        <h3>执行记录</h3>
        <button className="outline" onClick={() => set(!tech)}>
          {tech ? "简洁模式" : "技术详情"}
        </button>
      </header>
      {visible.map((r, i) => (
        <details key={i}>
          <summary>
            <span className={"node " + (r.error ? "red" : "")}>
              {r.error ? <TriangleAlert /> : <Check />}
            </span>
            <div className="grow">
              <b>
                {r.tool_name
                  ? names[r.tool_name] || r.tool_name
                  : r.action ||
                    (
                      {
                        init: "初始化任务",
                        planning: "理解任务",
                        context: "构建上下文",
                        model: "调用决策器",
                        checkpoint: "保存进度",
                      } as Record<string, string>
                    )[r.event] ||
                    r.event}
              </b>
              <small className="block">
                {tech
                  ? (r.tool_name || r.event) + " · " + r.status
                  : outcome(r)}
              </small>
            </div>
            <small>{(r.execution_time * 1000).toFixed(1)} ms</small>
            <ChevronDown />
          </summary>
          <pre className="detail">{JSON.stringify(r, null, 2)}</pre>
        </details>
      ))}
      {!rows.length && <Empty text="尚无执行记录" />}
    </div>
  );
}
export function Workspace({
  uid,
  courses,
}: {
  uid: string;
  courses: Course[];
}) {
  const mode = useMode();
  const detail = useData<FullTask>("tasks/" + uid),
    task = detail.data,
    client = useQueryClient(),
    nav = useNavigate();
  const [live, setLive] = useState<EventRow[]>([]),
    [busy, setBusy] = useState(false),
    [reconnecting, reconnect] = useState(false);
  const [answer, reply] = useState(""),
    [error, notify] = useState(""),
    u = useUploads(),
    bottom = useRef<HTMLDivElement>(null);
  const [tab, change] = useState(""),
    [panel, open] = useState(window.innerWidth > 930),
    [width, setWidth] = useState(46);
  const running = task?.status === "running";
  useEffect(() => {
    if (!running) return;
    const source = new EventSource("/api/tasks/" + uid + "/events");
    source.onopen = () => reconnect(false);
    source.onerror = () => reconnect(true);
    source.onmessage = (e) => {
      const row = JSON.parse(e.data) as EventRow;
      const i = Number(e.lastEventId) - 1;
      setLive((old) => {
        if (old[i]) return old;
        const next = old.slice();
        next[i] = row;
        return next;
      });
    };
    source.addEventListener("settled", () => {
      source.close();
      reconnect(false);
      client.invalidateQueries({ queryKey: ["tasks/" + uid + "/report"] });
      client.invalidateQueries({ queryKey: ["tasks/" + uid] });
      client.invalidateQueries({ queryKey: ["tasks"] });
    });
    return () => source.close();
  }, [uid, running, client]);
  useEffect(() => {
    bottom.current?.scrollIntoView({ block: "nearest" });
  }, [task?.messages.length, running]);
  if (!task) return <Empty text={detail.error?.message || "正在读取任务…"} />;
  const scope = { cid: task.course_id, job: task.job, demo: task.demo };
  const course = courses.find((c) => c.course_id === task.course_id);
  const events = running && live.length ? live : task.trace;
  const actions = events.filter((r) => r.event === "tool");
  async function send() {
    if (busy || !task) return;
    setBusy(true);
    notify("");
    try {
      if (running) {
        await api("tasks/" + uid + "/cancel", {});
        return;
      }
      await u.send(scope);
      setLive([]);
      if (!(await mode.execute(uid, answer, task.demo))) return;
      await client.invalidateQueries({
        queryKey: ["tasks/" + uid + "/report"],
      });
      reply("");
      await detail.refetch();
      await client.invalidateQueries({ queryKey: ["tasks"] });
    } catch (err) {
      notify(errors(err));
    } finally {
      setBusy(false);
    }
  }
  function resize(e: React.PointerEvent<HTMLDivElement>) {
    if (!e.buttons) return;
    const box = e.currentTarget.parentElement!.getBoundingClientRect();
    setWidth(
      Math.max(33, Math.min(63, (100 * (box.right - e.clientX)) / box.width)),
    );
  }
  return (
    <div className="work">
      <section className="chat">
        <header className="chatHead">
          <CourseIcon id={task.course_id} />
          <div className="grow ellipsis">
            <h3 className="ellipsis">
              {course?.name} · 实验 {task.job}
            </h3>
            <small>
              {task.demo ? "模拟教学 · " : ""}
              {task.active_model || task.summary.model || "离线规则"} ·{" "}
              {statuses[task.status]}
            </small>
          </div>
          <Debug uid={uid} running={running} revision={task.updated} />
          <button
            className="outline"
            onClick={() => nav("/task/" + uid + "/word")}
          >
            Word
          </button>
          <button
            className="icon"
            title="基于此任务新建"
            onClick={() => nav("/", { state: { copy: task } })}
          >
            <Plus />
          </button>
          <button
            className="icon"
            title="切换右侧面板"
            onClick={() => open(!panel)}
          >
            <PanelRight />
          </button>
        </header>
        <div className="scroll messages">
          <div>
            {task.messages.map((m, i) =>
              m.role === "user" ? (
                <div className="bubble" key={i}>
                  {m.text}
                </div>
              ) : (
                <section className="agent" key={i}>
                  <header>
                    <img src="/logo.svg" alt="" />
                    <b>LabMate</b>
                    <small>第 {(m.revision || 0) + 1} 版</small>
                  </header>
                  <div className="result">
                    <div className="flexline">
                      {m.status === "completed" ? <CircleCheck /> : <Clock3 />}
                      <b>{statuses[m.status || ""]}</b>· 已完成 {m.completed}/
                      {m.total} 项要求
                    </div>
                    {m.text ? (
                      <p>
                        {m.text
                          .replace(/^R[a-f0-9]{9}\s+/gm, "")
                          .replaceAll("。 · ", "。")}
                      </p>
                    ) : (
                      <p>
                        {m.status === "completed"
                          ? "报告草稿已生成。请在右侧核对引用和实验记录。"
                          : "已保留执行进度。"}
                      </p>
                    )}
                  </div>
                </section>
              ),
            )}
            {running && (
              <div className="flexline processing">
                <LoaderCircle className="animate-spin" />
                {reconnecting
                  ? "正在重新连接…"
                  : actions.length
                    ? "已执行 " + actions.length + " 次工具调用"
                    : "正在扫描材料并建立任务…"}
              </div>
            )}
            {actions.length > 0 && (
              <button
                className="link traceLink"
                onClick={() => {
                  open(true);
                  change("执行过程");
                }}
              >
                <Activity />
                查看执行过程 · {actions.length} 次工具调用
              </button>
            )}
            {task.error && <p className="error">{task.error}</p>}
            <div ref={bottom} />
          </div>
        </div>
        <div className="chatInput">
          <div
            className="composer"
            onDragOver={(e) => e.preventDefault()}
            onDrop={(e) => {
              e.preventDefault();
              if (!task.demo) u.add(Array.from(e.dataTransfer.files));
            }}
            onPaste={(e) => {
              if (!task.demo && e.clipboardData.files.length)
                u.add(Array.from(e.clipboardData.files));
            }}
          >
            <Staged uploads={u} />
            <textarea
              aria-label="补充说明"
              value={answer}
              onChange={(e) => reply(e.target.value)}
              onKeyDown={(e) => {
                if (
                  !running &&
                  e.key === "Enter" &&
                  !e.shiftKey &&
                  !e.nativeEvent.isComposing
                ) {
                  e.preventDefault();
                  void send();
                }
              }}
              placeholder={
                task.demo
                  ? "补充模拟说明，示例材料只读…"
                  : "回答问题、追加要求，或拖入补充材料…"
              }
            />
            <div className="tools">
              {!task.demo && <FilePick compact uploads={u} />}
              {task.demo ? <small>离线规则</small> : mode.picker}
              <span className="grow" />
              <button
                className="send"
                aria-label={running ? "停止任务" : "恢复任务"}
                onClick={send}
                disabled={busy || task.archived}
              >
                {running ? <Square /> : <ArrowUp />}
              </button>
            </div>
          </div>
          {error && <p className="error">{error}</p>}
        </div>
      </section>
      {panel && (
        <>
          <div
            className="split"
            role="separator"
            onPointerDown={(e) =>
              e.currentTarget.setPointerCapture(e.pointerId)
            }
            onPointerMove={resize}
          />
          <section className="inspector" style={{ width: width + "%" }}>
            <Review
              key={task.updated}
              uid={uid}
              scope={scope}
              tab={tab || (running ? "执行过程" : "报告草稿")}
              change={change}
              supplement={() => {
                if (window.innerWidth <= 930) open(false);
                document
                  .querySelector<HTMLTextAreaElement>(".chatInput textarea")
                  ?.focus();
              }}
            >
              <Timeline rows={events} />
            </Review>
          </section>
        </>
      )}
    </div>
  );
}
