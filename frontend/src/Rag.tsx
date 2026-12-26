import { useState } from "react";
import { useMutation } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import { Search, BookOpen, ChartNoAxesCombined, Layers3 } from "lucide-react";
import { api, useData, jobNumber, type Course, type Task } from "./api";
import { Empty, Page } from "./ui";
import "./rag.css";

type Scope = { course_id: string; job: string | null; demo: boolean };
type Unit = {
  evidence_id: string;
  path: string;
  location: string;
  heading?: string;
  method: string;
  needs_review: boolean;
  begin: number;
  end: number;
  match: string;
};
type Preview = {
  documents: number;
  parents: number;
  total: number;
  items: Unit[];
};
type Hit = Unit & {
  context: string;
  sections: string[];
  score: number;
  rank: Record<string, number | null>;
};
type Report = {
  query: string;
  queries: string[];
  requested: string;
  mode: string;
  units: number;
  new_vectors: number | null;
  warning?: string;
  ms: number;
  items: Hit[];
  adopted: Hit[];
  origins: Record<string, Unit>;
  stages: Record<string, string[]>;
};
type Summary = {
  dense: boolean;
  reranker: boolean;
  document_count: number;
  runs: Array<{
    mode: string;
    status: string;
    count: number;
    metrics: Record<string, number>;
    avg_ms: number;
    p95_ms: number;
    index_ms: number;
  }>;
};
const modes: Record<string, string> = {
  bm25: "BM25",
  dense: "Dense",
  hybrid: "Hybrid · RRF",
  rerank: "Hybrid + 重排",
  hybrid_rrf: "Hybrid · RRF",
  hybrid_rerank: "Hybrid + 重排",
  rrf: "RRF",
};
const stages = ["bm25", "dense", "rrf", "rerank"];

export function LibraryScope({
  courses,
  scope,
  onChange,
}: {
  courses: Course[];
  scope: Scope;
  onChange: (arg: Scope) => void;
}) {
  return (
    <div className="lr-controls">
      <label>
        <BookOpen />
        <select
          aria-label="课程"
          value={scope.course_id}
          onChange={(e) =>
            onChange({ ...scope, course_id: e.target.value, demo: false })
          }
        >
          {courses.map((c) => (
            <option key={c.course_id} value={c.course_id}>
              {c.name}
            </option>
          ))}
        </select>
      </label>
      <label>
        实验
        <input
          aria-label="实验编号"
          placeholder="仅课程"
          maxLength={4}
          value={scope.job ?? ""}
          onChange={(e) =>
            onChange({
              ...scope,
              job: e.target.value.replace(/\D/g, "") || null,
            })
          }
          disabled={scope.demo}
        />
      </label>
      {["mcu", "dsp", "ds"].includes(scope.course_id) && (
        <label>
          <input
            type="checkbox"
            checked={scope.demo}
            onChange={(e) =>
              onChange({ ...scope, demo: e.target.checked, job: "01" })
            }
          />
          教学样例
        </label>
      )}
      <Link className="link" to={"/materials?course=" + scope.course_id}>
        管理材料
      </Link>
    </div>
  );
}
function Metrics({ summary }: { summary?: Summary }) {
  const [k, setK] = useState(5);
  if (!summary?.runs.length)
    return <Empty text="本地暂无对照结果，可运行 evals/rag/run.py 生成。" />;
  return (
    <div className="lr-panel">
      <div className="lr-controls">
        <strong>脱敏教学集 · {summary.document_count} 篇文档</strong>
        <label>
          截断位次
          <select value={k} onChange={(e) => setK(Number(e.target.value))}>
            {[1, 3, 5, 10].map((n) => (
              <option key={n} value={n}>
                Top {n}
              </option>
            ))}
          </select>
        </label>
      </div>
      <div className="lr-scroll">
        <table>
          <thead>
            <tr>
              {[
                "策略",
                "查询",
                "召回率",
                "精确率",
                "nDCG",
                "MRR@10",
                "平均 ms",
                "P95 ms",
                "建库 ms",
              ].map((t) => (
                <th key={t}>{t}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {summary.runs.map((row) => (
              <tr key={row.mode}>
                <td>{modes[row.mode]}</td>
                {row.status === "measured" ? (
                  <>
                    <td>{row.count}</td>
                    {["Recall@" + k, "Precision@" + k, "nDCG@" + k, "MRR"].map(
                      (key) => (
                        <td key={key}>
                          <div
                            className="lr-meter"
                            style={{
                              backgroundSize: 100 * row.metrics[key] + "% 3px",
                            }}
                          >
                            {row.metrics[key].toFixed(3)}
                          </div>
                        </td>
                      ),
                    )}
                    <td>{row.avg_ms}</td>
                    <td>{row.p95_ms}</td>
                    <td>{row.index_ms.toFixed(1)}</td>
                  </>
                ) : (
                  <td colSpan={8}>未运行</td>
                )}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <small>
        读取最近保存的检索实验结果。耗时取决于测量环境，不代表当前查询或完整任务的成功率。
      </small>
    </div>
  );
}
function UnitSource({ unit }: { unit: Unit }) {
  return (
    <div className="lr-source">
      <b>{unit.path}</b> · {unit.location} {unit.heading}{" "}
      {unit.needs_review && <em>待确认</em>}
      <small>{unit.evidence_id}</small>
    </div>
  );
}
function Results({ data }: { data: Report }) {
  return (
    <section className="lr-panel">
      <h2>
        {modes[data.mode]} · 命中 {data.items.length} 条
      </h2>
      <small>
        {data.units} 个候选片段 · 检索 {data.ms} ms{" "}
        {data.new_vectors != null && " · 新建 " + data.new_vectors + " 个向量"}
      </small>
      {data.warning && (
        <p className="error">
          {data.warning}，本次实际使用 {modes[data.mode]}。
        </p>
      )}
      <div className="lr-query">
        原始查询 · {data.query}
        <br />
        实际查询 · {data.queries.join(" / ")}
      </div>
      {!!data.items.length && (
        <div className="lr-scroll">
          <table>
            <thead>
              <tr>
                <th>最终</th>
                <th>证据来源</th>
                {stages.map((t) => (
                  <th key={t}>{t === "rerank" ? "重排" : modes[t]}</th>
                ))}
                <th>报告章节</th>
              </tr>
            </thead>
            <tbody>
              {data.items.map((item, i) => (
                <tr key={item.evidence_id}>
                  <td>{i + 1}</td>
                  <td>
                    {item.path} · {item.location}
                  </td>
                  {stages.map((t) => (
                    <td key={t}>{item.rank[t] ?? "—"}</td>
                  ))}
                  <td>{item.sections.join(" / ") || "—"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <details>
        <summary>查看各阶段前 20 项（含落选证据）</summary>
        <div className="lr-stages">
          {Object.entries(data.stages).map(([name, ids]) => (
            <div key={name}>
              <b>{modes[name]}</b>
              {ids.map((id, i) => (
                <p key={id} title={id}>
                  {i + 1}. {data.origins[id].path} · {data.origins[id].location}
                </p>
              ))}
            </div>
          ))}
        </div>
      </details>
      <details>
        <summary>已验证草稿的引用 · {data.adopted.length} 条</summary>
        {data.adopted.map((h) => (
          <div key={h.evidence_id}>
            <UnitSource unit={h} />
            {h.sections.join(" / ")}
          </div>
        ))}
        <small>
          只显示所选任务已经校验、当前版本仍有效的引用。检索排名不会覆盖草稿。
        </small>
      </details>
      {data.items.map((h, i) => (
        <details key={h.evidence_id} open={i === 0}>
          <summary>
            第 {i + 1} 名 · {h.path} · 分值 {h.score.toFixed(4)}
          </summary>
          <UnitSource unit={h} />
          <pre>
            {h.context.slice(0, h.begin)}
            <mark>{h.match}</mark>
            {h.context.slice(h.end)}
          </pre>
        </details>
      ))}
    </section>
  );
}
function Lab({ scope }: { scope: Scope }) {
  const [chunking, setChunk] = useState("structure"),
    [query, setQuery] = useState(""),
    [rewrite, setRewrite] = useState(false),
    [multi, setMulti] = useState(false),
    [mode, setMode] = useState("bm25"),
    [task, setTask] = useState(""),
    [k, setK] = useState(5);
  const tasks = useData<Task[]>("tasks").data?.filter(
    (t) =>
      t.course_id === scope.course_id &&
      t.demo === scope.demo &&
      t.job === scope.job,
  );
  const preview = useMutation({
    mutationFn: (offset: number) =>
      api<Preview>("rag/chunks", { ...scope, chunking, offset }),
  });
  const search = useMutation({
    mutationFn: () =>
      api<Report>("rag/search", {
        ...scope,
        chunking,
        query,
        mode,
        rewrite,
        multi,
        top_k: k,
        task_id: task || null,
      }),
  });
  const page = preview.variables ?? 0,
    busy = preview.isPending || search.isPending;
  return (
    <>
      <form
        className="lr-panel"
        onSubmit={(e) => {
          e.preventDefault();
          if (query.trim() && !busy) search.mutate();
        }}
      >
        <div className="lr-controls">
          <label>
            切分
            <select
              value={chunking}
              disabled={busy}
              onChange={(e) => {
                setChunk(e.target.value);
                preview.reset();
                search.reset();
              }}
            >
              <option value="structure">按结构</option>
              <option value="fixed">固定长度</option>
              <option value="recursive">递归切分</option>
              <option value="parent_child">父子片段</option>
            </select>
          </label>
          <button
            className="outline"
            type="button"
            disabled={busy}
            onClick={() => preview.mutate(0)}
          >
            <Layers3 />
            预览切分
          </button>
          <label>
            策略
            <select value={mode} onChange={(e) => setMode(e.target.value)}>
              {stages
                .map((t) => (t === "rrf" ? "hybrid" : t))
                .map((t) => (
                  <option key={t} value={t}>
                    {modes[t]}
                  </option>
                ))}
            </select>
          </label>
          <label>
            Top K
            <input
              type="number"
              min="1"
              max="20"
              required
              value={k}
              onChange={(e) => setK(+e.target.value)}
            />
          </label>
        </div>
        <div className="lr-controls">
          <label>
            <input
              type="checkbox"
              checked={rewrite}
              onChange={(e) => setRewrite(e.target.checked)}
            />
            术语扩写
          </label>
          <label>
            <input
              type="checkbox"
              checked={multi}
              onChange={(e) => setMulti(e.target.checked)}
            />
            多查询融合
          </label>
          <select
            aria-label="对照任务"
            value={task}
            onChange={(e) => {
              setTask(e.target.value);
              search.reset();
            }}
          >
            <option value="">对照任务（可选）</option>
            {tasks?.map((t) => (
              <option key={t.id} value={t.id}>
                {t.request.slice(0, 32)} · {t.id.slice(0, 6)}
              </option>
            ))}
          </select>
        </div>
        <div className="lr-bar">
          <input
            maxLength={200}
            value={query}
            required
            aria-label="检索问题"
            onChange={(e) => setQuery(e.target.value)}
            placeholder="输入概念或问题，例如 FFT 频率间隔如何计算？"
          />
          <button className="primary" disabled={busy || !query.trim()}>
            <Search />
            {busy ? "处理中…" : "本地检索"}
          </button>
        </div>
      </form>
      {(preview.error || search.error) && (
        <p className="error">
          {preview.error?.message || search.error?.message}
        </p>
      )}
      {search.data && <Results data={search.data} />}
      {preview.data && (
        <section className="lr-panel">
          <div className="lr-controls">
            <b>
              {preview.data.documents} 份材料 · {preview.data.parents} 条证据 ·{" "}
              {preview.data.total} 个片段
            </b>
            <button
              className="outline"
              disabled={busy || page === 0}
              onClick={() => preview.mutate(page - 8)}
            >
              上页
            </button>
            <button
              className="outline"
              disabled={busy || page + 8 >= preview.data.total}
              onClick={() => preview.mutate(page + 8)}
            >
              下页
            </button>
          </div>
          {preview.data.items.map((u, i) => (
            <article key={i}>
              <small>
                片段 {page + i + 1} · 字符 [{u.begin}, {u.end})
              </small>
              <UnitSource unit={u} />
              <pre>{u.match}</pre>
            </article>
          ))}
        </section>
      )}
    </>
  );
}
export function Rag({ courses }: { courses: Course[] }) {
  const [sel, setScope] = useState<Scope>(),
    scope = sel ?? { course_id: courses[0]?.course_id, job: "01", demo: false };
  const { data, error } = useData<Summary>("rag/status");
  return (
    <Page
      title="知识库实验室"
      sub="比较不同检索策略的排名，再回到原文检查引用。"
      action={
        <span className="tiny">
          本地 CPU · 向量 {data ? (data.dense ? "就绪" : "未安装") : "…"} · 重排{" "}
          {data ? (data.reranker ? "就绪" : "未安装") : "…"}
        </span>
      }
    >
      {error && <p className="error">{error.message}</p>}
      <LibraryScope courses={courses} scope={scope} onChange={setScope} />
      {scope.course_id && (
        <Lab
          key={JSON.stringify(scope)}
          scope={{ ...scope, job: jobNumber(scope.job || "") || null }}
        />
      )}
      <h2 className="lr-title">
        <ChartNoAxesCombined />
        检索对照实验
      </h2>
      <Metrics summary={data} />
    </Page>
  );
}
