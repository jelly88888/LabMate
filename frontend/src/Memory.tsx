import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Brain, Plus, Bug } from "lucide-react";
import { Page, Modal, Empty } from "./ui";
import { api, errors, useData } from "./api";
import "./memory.css";

const kinds: Record<string, string> = {
  working: "工作记忆",
  episodic: "任务经历",
  semantic: "稳定知识",
  procedural: "操作偏好",
};
const scopes: Record<string, string> = {
  global: "全局",
  course: "课程",
  experiment: "实验",
  task: "任务",
};
const states: Record<string, string> = {
  active: "已确认",
  disabled: "已禁用",
  candidate: "待确认",
  expired: "已过期",
  conflict: "同主题冲突，请停用旧版",
};
const blank = {
  kind: "procedural",
  scope: "course",
  target: "mcu",
  text: "",
  topic: "",
  confidence: 1,
  expires: null as string | null,
  confirmed: false,
  enabled: true,
  version: 0,
};
type Row = typeof blank & {
  id?: string;
  status?: string;
  source?: string;
  updated?: string;
  history?: unknown[];
};
export function Memory() {
  const data = useData<Row[]>("memory");
  const [kind, choose] = useState(""),
    [edit, set] = useState<Row>(),
    [error, fail] = useState("");
  async function save(r: Row, del = false) {
    const values = Object.fromEntries(
      Object.keys(blank).map((k) => [k, r[k as keyof Row]]),
    );
    try {
      await api(
        "memory" + (r.id ? "/" + r.id : ""),
        del ? undefined : values,
        del ? "DELETE" : r.id ? "PATCH" : "POST",
      );
      set(undefined);
      fail("");
      await data.refetch();
    } catch (e) {
      fail(errors(e));
    }
  }
  const rows = (data.data || []).filter((r) => !kind || kind === r.kind);
  return (
    <Page
      title="个人记忆"
      sub="仅在任务中启用记忆后召回。过期、未确认和冲突的条目不参与生成。"
      action={
        <button className="primary" onClick={() => set(blank)}>
          <Plus />
          新增记忆
        </button>
      }
    >
      <div className="actions">
        {Object.entries({ "": "全部", ...kinds }).map(([key, label]) => (
          <button
            key={key}
            className={kind === key ? "primary" : "outline"}
            onClick={() => choose(key)}
          >
            {label} ·{" "}
            {data.data?.filter((x) => !key || x.kind === key).length || 0}
          </button>
        ))}
      </div>
      {error && !edit && <p className="error">{error}</p>}
      {!rows.length && (
        <Empty
          text={
            data.error?.message ||
            "暂时没有记忆。可添加课程规则，或在执行选项中启用候选记录。"
          }
        />
      )}
      {rows.map((r) => (
        <article className="memoryRow" key={r.id}>
          <Brain />
          <div className="grow">
            <small>
              {kinds[r.kind]} · {scopes[r.scope]} {r.target} · {r.source} · v
              {r.version} · {states[r.status || ""]}
            </small>
            <h3>{r.topic}</h3>
            <p>{r.text}</p>
            <small>
              置信度 {r.confidence} ·{" "}
              {r.expires
                ? new Date(r.expires).toLocaleDateString() + " 到期"
                : "长期有效"}
            </small>
          </div>
          <div className="actions">
            {!r.confirmed && (
              <button
                className="primary"
                onClick={() => save({ ...r, confirmed: true })}
              >
                确认
              </button>
            )}
            <button className="outline" onClick={() => set(r)}>
              编辑
            </button>
            <button
              className="outline"
              onClick={() => save({ ...r, enabled: !r.enabled })}
            >
              {r.enabled ? "禁用" : "启用"}
            </button>
            <button
              className="outline"
              onClick={() => confirm("删除此条记忆及其版本？") && save(r, true)}
            >
              删除
            </button>
          </div>
        </article>
      ))}
      {edit && (
        <Modal
          title={edit.id ? "编辑记忆" : "新增记忆"}
          close={() => set(undefined)}
        >
          <form
            className="form"
            onSubmit={(e) => {
              e.preventDefault();
              void save(edit);
            }}
          >
            {(["kind", "scope"] as const).map((k) => (
              <label key={k}>
                {k === "kind" ? "类别" : "范围"}
                <select
                  value={edit[k]}
                  onChange={(e) => set({ ...edit, [k]: e.target.value })}
                >
                  {Object.entries(k === "kind" ? kinds : scopes).map(
                    ([id, name]) => (
                      <option key={id} value={id}>
                        {name}
                      </option>
                    ),
                  )}
                </select>
              </label>
            ))}
            {edit.scope !== "global" && (
              <label>
                范围编号（课程 mcu，实验 mcu/01，任务填完整 ID）
                <input
                  required
                  value={edit.target}
                  onChange={(e) => set({ ...edit, target: e.target.value })}
                />
              </label>
            )}
            <label>
              记忆主题
              <input
                required
                value={edit.topic}
                onChange={(e) => set({ ...edit, topic: e.target.value })}
              />
            </label>
            <label>
              记忆内容
              <textarea
                required
                value={edit.text}
                onChange={(e) => set({ ...edit, text: e.target.value })}
              />
            </label>
            <label>
              置信度
              <input
                type="number"
                min="0"
                max="1"
                step=".01"
                value={edit.confidence}
                onChange={(e) =>
                  set({ ...edit, confidence: Number(e.target.value) })
                }
              />
            </label>
            <label>
              到期日（UTC）
              <input
                type="date"
                value={edit.expires?.slice(0, 10) || ""}
                onChange={(e) =>
                  set({
                    ...edit,
                    expires: e.target.value
                      ? e.target.value + "T23:59:59Z"
                      : null,
                  })
                }
              />
            </label>
            <label>
              <input
                type="checkbox"
                checked={edit.confirmed}
                onChange={(e) => set({ ...edit, confirmed: e.target.checked })}
              />
              确认用于后续任务
            </label>
            {edit.history?.length ? (
              <details>
                <summary>历史版本</summary>
                <pre className="audit">
                  {JSON.stringify(edit.history, null, 2)}
                </pre>
              </details>
            ) : null}
            {error && <p className="error">{error}</p>}
            <button className="primary">保存记忆</button>
          </form>
        </Modal>
      )}
    </Page>
  );
}
type State = {
  agenda?: { goal: string; status: string; condition: string }[];
  executor: string;
  strategy: string;
  current_step: number;
  tool_history?: { step: number; name: string }[];
};
export function Debug({
  uid,
  running,
  revision,
}: {
  uid: string;
  running: boolean;
  revision: string;
}) {
  const [open, set] = useState(false),
    [step, select] = useState(0);
  const path = "tasks/" + uid;
  const q = useQuery({
    queryKey: [path + "/debug", revision],
    queryFn: () => api<State>(path + "/debug"),
    enabled: open,
    refetchInterval: running ? 800 : false,
  });
  const { tool_history, agenda, ...meta } = q.data || {
    executor: "",
    strategy: "",
    current_step: 0,
  };
  const trace = useQuery({
    queryKey: [path, "audit", revision],
    queryFn: () =>
      api<{ trace: { step: number; event: string; model: string }[] }>(path),
    enabled: open,
    refetchInterval: running ? 1000 : false,
  });
  return (
    <>
      <button
        className="icon"
        title="Agent 调试器"
        aria-label="Agent 调试器"
        onClick={() => set(true)}
      >
        <Bug />
      </button>
      {open && (
        <Modal wide title="Agent 调试器" close={() => set(false)}>
          <h3>
            {trace.data?.trace.at(-1)?.model} · {meta.executor} /{" "}
            {meta.strategy} · {meta.current_step} 步
          </h3>
          <div className="notice">
            {agenda?.map((a, i) => (
              <div key={i}>
                {a.status} · {a.goal} · {a.condition}
              </div>
            ))}
          </div>
          <select
            aria-label="查看轮次"
            value={step}
            onChange={(e) => select(Number(e.target.value))}
          >
            <option value={0}>全部轮次</option>
            {Array.from({ length: meta.current_step || 0 }, (_, i) => (
              <option key={i} value={i + 1}>
                第 {i + 1} 轮
              </option>
            ))}
          </select>
          <details>
            <summary>任务状态、上下文与检索</summary>
            <pre className="audit">{JSON.stringify(meta, null, 2)}</pre>
          </details>
          <details>
            <summary>模型用量、耗时与事件</summary>
            <pre className="audit">
              {JSON.stringify(
                trace.data?.trace.filter((t) => !step || t.step === step),
                null,
                2,
              )}
            </pre>
          </details>
          {(tool_history || [])
            .filter((t) => !step || t.step === step)
            .map((t, i) => (
              <details key={i}>
                <summary>
                  第 {t.step} 轮 · {t.name}
                </summary>
                <pre className="audit">{JSON.stringify(t, null, 2)}</pre>
              </details>
            ))}
        </Modal>
      )}
    </>
  );
}
