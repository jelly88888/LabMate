import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Play, Download, RotateCcw } from "lucide-react";
import { Page, Modal } from "./ui";
import { api, errors, useData } from "./api";
import { useConsent } from "./Settings";
import { Timeline, type EventRow } from "./Workspace";
import "./bench.css";

const names: Record<string, string> = {
  strategy: "决策策略",
  executor: "执行器",
  retrieval: "检索",
  memory: "记忆",
  verifier: "二次复核",
  prompt_version: "提示词",
  context_mode: "上下文",
};
const labels: Record<string, string> = {
  success: "任务通过率",
  recall: "证据召回",
  precision: "证据精确率",
  citation_validity: "引用有效率",
  requirements: "要求完成率",
  latency: "平均耗时 / 秒",
  p95: "P95 / 秒",
  tool_selection: "工具选择",
  tool_arguments: "参数有效率",
  semantic: "人工语义支持",
  numerical: "数值准确率",
  hallucination: "人工虚构率",
  clarification_precision: "追问精确率",
  clarification_recall: "追问召回率",
  recovery: "恢复成功率",
  leakage: "跨课泄漏",
  preservation: "模板保持",
  steps: "平均轮数",
  calls: "平均调用",
  tokens: "Token 总数",
  cost_per_success: "每成功任务成本",
  judge_semantic: "模型语义支持",
  judge_hallucination: "模型虚构率",
};
const friendly: Record<string, string> = {
  true: "开启",
  false: "关闭",
  plan: "Plan-and-Execute",
  react: "ReAct",
  offline: "离线规则",
  native: "Native",
  langgraph: "LangGraph",
  rerank: "Hybrid + 重排",
  hybrid: "Hybrid",
  dense: "Dense",
  bm25: "BM25",
  truncated: "截断",
  full: "完整",
  managed: "受控",
};
const blank = {
  provider: "offline",
  split: "dev",
  limit: 6,
  model: "",
  budget: 0,
  judge: false,
  strategy: "offline",
  executor: "native",
  retrieval: "bm25",
  memory: false,
  verifier: true,
  prompt_version: "v3",
  context_mode: "managed",
  case_id: "",
};
type Config = typeof blank;
type Metric = Record<string, number | null>;
type Row = {
  id: string;
  passed: boolean;
  status: string;
  seconds: number;
  failure: string;
  mark?: string;
  article: { text: string; sources: string[] }[];
  human: { supported: boolean[]; hallucinated: boolean[] } | null;
  regression: { passed: boolean } | null;
  failed_checks: string[];
  trace: EventRow[];
  suggestion: string;
};
type Group = { summary: Metric; config: Config; rows: Row[] };
type Run = {
  id: string;
  created: string;
  status: string;
  done: number;
  total: number;
  error?: string;
  axis: string;
  config: Config;
  groups?: Group[];
};
type Index = {
  runs: Run[];
  cases: number;
  axes: Record<string, (string | boolean)[]>;
  reasons: string[];
  baseline: Metric | null;
};
function pretty(k: string, n: number | null) {
  return n == null
    ? "—"
    : [
          "latency",
          "p95",
          "steps",
          "calls",
          "tokens",
          "cost_per_success",
        ].includes(k)
      ? String(n)
      : (n * 100).toFixed(1) + "%";
}
function download(run: Run, csv = false) {
  const groups = run.groups || [];
  const lines = [
    [
      "group",
      "id",
      "status",
      "passed",
      "seconds",
      "failure",
      ...Object.keys(labels),
    ].join(","),
    ...groups.flatMap((g, i) =>
      g.rows.map((r) =>
        [
          i,
          r.id,
          r.status,
          r.passed,
          r.seconds,
          r.failure,
          ...Object.keys(labels).map((k) => g.summary[k]),
        ].join(","),
      ),
    ),
  ];
  const url = URL.createObjectURL(
    new Blob(
      [csv ? "\uFEFF" + lines.join("\r\n") : JSON.stringify(run, null, 2)],
      { type: csv ? "text/csv" : "application/json" },
    ),
  );
  const a = document.createElement("a");
  a.href = url;
  a.download = "bench-" + run.id + (csv ? ".csv" : ".json");
  a.click();
  URL.revokeObjectURL(url);
}
function Report({ m }: { m: Metric }) {
  return (
    <>
      <div className="benchScores">
        {Object.keys(labels)
          .slice(0, 7)
          .map((k) => (
            <div key={k}>
              <small>{labels[k]}</small>
              <strong>{pretty(k, m[k])}</strong>
            </div>
          ))}
      </div>
      <details className="benchMore">
        <summary>全部指标 · 未计量或无适用样本显示为 —</summary>
        <div className="benchScores">
          {Object.entries(labels)
            .slice(7)
            .map(([k, v]) => (
              <div key={k}>
                <small>{v}</small>
                <strong>{pretty(k, m[k])}</strong>
              </div>
            ))}
        </div>
      </details>
    </>
  );
}
export function Bench() {
  const index = useData<Index>("bench"),
    [id, pick] = useState(""),
    [cfg, set] = useState(blank),
    [axis, axisSet] = useState(""),
    [error, fail] = useState(""),
    [gi, selectGroup] = useState(0),
    [row, select] = useState<Row>(),
    [filter, show] = useState(""),
    [saving, lock] = useState(false);
  const active = id || index.data?.runs[0]?.id;
  const detail = useQuery({
    queryKey: ["bench", active],
    queryFn: () => api<Run>("bench/" + active),
    enabled: !!active,
    refetchInterval: (q) => (q.state.data?.status === "running" ? 800 : false),
  });
  const run = detail.data,
    group = run?.groups?.[gi],
    { allow, dialog } = useConsent();
  const change = (patch: Partial<Config>) => set({ ...cfg, ...patch });
  async function start(replay?: Row) {
    const config =
      replay && group ? { ...group.config, limit: 1, case_id: replay.id } : cfg;
    const body = {
      config,
      axis: replay ? "" : axis,
      source: replay ? active : "",
      group: replay ? gi : 0,
    };
    lock(true);
    fail("");
    try {
      let authorization = "";
      if (config.provider === "live" || config.judge) {
        authorization = await allow(
          "bench",
          body,
          (c) =>
            "仅发送所列合成任务及引用，按模型中心单价计费，合计预算 " +
            config.budget +
            "。执行模型 " +
            (config.provider === "live"
              ? config.model || c.model
              : config.provider) +
            (config.judge ? "，并请求模型评审。" : "。"),
        );
        if (!authorization) return;
      }
      const response = await api<{ id: string }>("bench", {
        ...body,
        authorization,
      });
      select(undefined);
      selectGroup(0);
      pick(response.id);
      show("");
      await index.refetch();
    } catch (e) {
      fail(errors(e));
    } finally {
      lock(false);
    }
  }
  async function mark(item: Row, body: object) {
    try {
      await api("bench/" + active + "/" + gi + "/" + item.id, body, "PATCH");
      select(undefined);
      await detail.refetch();
    } catch (e) {
      fail(errors(e));
    }
  }
  return (
    <Page
      title="LabMate-Bench"
      sub={
        "评测中心 · " +
        (index.data?.cases ?? "…") +
        " 个合成任务，按实验主题隔离数据集。"
      }
      action={
        <button
          className="primary"
          disabled={saving || run?.status === "running"}
          onClick={() => start()}
        >
          <Play />
          开始评测
        </button>
      }
    >
      {dialog}
      <Episodes />
      <section className="benchConfig">
        <label>
          模型来源
          <select
            value={cfg.provider}
            onChange={(e) => {
              change({
                provider: e.target.value,
                strategy: e.target.value === "live" ? "react" : "offline",
              });
              axisSet("");
            }}
          >
            <option value="offline">Offline Rules</option>
            <option value="mock">Mock · 原生协议</option>
            <option value="live">Live LLM</option>
          </select>
        </label>
        <label>
          评测集
          <select
            value={cfg.split}
            onChange={(e) => change({ split: e.target.value })}
          >
            <option value="dev">开发集</option>
            <option value="validation">验证集</option>
            <option value="holdout">留出集</option>
            <option value="all">全部</option>
          </select>
        </label>
        <label>
          样本上限
          <input
            type="number"
            min="1"
            max="150"
            value={cfg.limit}
            onChange={(e) => change({ limit: +e.target.value })}
          />
        </label>
        <label>
          对照实验
          <select
            disabled={cfg.provider === "live" || cfg.judge}
            value={axis}
            onChange={(e) => axisSet(e.target.value)}
          >
            <option value="">单组运行</option>
            {Object.entries(names).map(([k, v]) => (
              <option key={k} value={k}>
                {v}消融
              </option>
            ))}
          </select>
        </label>
        {Object.entries(index.data?.axes || {}).map(([k, values]) => (
          <label key={k}>
            {names[k]}
            <select
              value={String(cfg[k as keyof Config])}
              disabled={axis === k}
              onChange={(e) =>
                change({
                  [k]: values.find((v) => String(v) === e.target.value),
                })
              }
            >
              {values.map((v) => (
                <option
                  key={String(v)}
                  value={String(v)}
                  disabled={v === "offline" && cfg.provider === "live"}
                >
                  {friendly[String(v)] || String(v)}
                </option>
              ))}
            </select>
          </label>
        ))}
        <label>
          语义评审
          <select
            value={String(cfg.judge)}
            onChange={(e) => {
              axisSet("");
              change({ judge: e.target.value === "true" });
            }}
          >
            <option value="false">人工标注</option>
            <option value="true">LLM-as-a-Judge</option>
          </select>
        </label>
        {cfg.provider === "live" && (
          <label>
            模型名
            <input
              placeholder="默认用模型中心"
              value={cfg.model}
              onChange={(e) => change({ model: e.target.value })}
            />
          </label>
        )}
        {(cfg.provider === "live" || cfg.judge) && (
          <label>
            总预算
            <input
              type="number"
              min="0"
              step="0.01"
              value={cfg.budget}
              onChange={(e) => change({ budget: +e.target.value })}
            />
          </label>
        )}
      </section>
      <p className="benchNote">
        离线与 Mock
        均由规则决策，结果仅反映工程行为。使用真实模型或模型评审需手动确认，注错题自动排除。
      </p>
      {(error || run?.error || detail.error || index.error) && (
        <p className="error">
          {error || run?.error || detail.error?.message || index.error?.message}
        </p>
      )}
      {index.data?.runs.length ? (
        <div className="flexline benchTools">
          <b>运行记录</b>
          <select
            aria-label="运行记录"
            value={active}
            onChange={(e) => {
              pick(e.target.value);
              selectGroup(0);
              show("");
            }}
          >
            {index.data.runs.map((r) => (
              <option key={r.id} value={r.id}>
                {new Date(r.created).toLocaleString()} · {r.config.provider} ·{" "}
                {names[r.axis] || r.config.executor}
              </option>
            ))}
          </select>
          {run?.groups && (
            <>
              <button className="outline" onClick={() => download(run)}>
                <Download />
                JSON
              </button>
              <button className="outline" onClick={() => download(run, true)}>
                CSV
              </button>
            </>
          )}
        </div>
      ) : null}
      {run?.status === "running" && (
        <p>
          正在评测 {run.done} / {run.total}{" "}
          <progress value={run.done} max={run.total} />
        </p>
      )}
      {!active && index.data?.baseline && (
        <>
          <h3>
            离线基线 · {index.data.baseline.passed} /{" "}
            {index.data.baseline.cases} 通过
          </h3>
          <Report m={index.data.baseline} />
        </>
      )}
      {run?.groups && group && (
        <>
          {run.done < run.total && (
            <p className="error">
              仅执行 {run.done} / {run.total}，请检查剩余预算。
            </p>
          )}
          <h3>
            {group.config.provider} · {group.summary.passed} /{" "}
            {group.summary.cases} 通过
          </h3>
          <div className="benchBars">
            {run.groups.map((g, i) => (
              <button
                key={i}
                aria-pressed={gi === i}
                onClick={() => selectGroup(i)}
              >
                <span>
                  {run.axis
                    ? friendly[String(g.config[run.axis as keyof Config])] ||
                      String(g.config[run.axis as keyof Config])
                    : "任务通过率"}
                </span>
                <i>
                  <b style={{ width: pretty("success", g.summary.success) }} />
                </i>
                {pretty("success", g.summary.success)}
              </button>
            ))}
          </div>
          <Report m={group.summary} />
          <header className="listHead">
            <h3>样本与失败分析</h3>
            <select
              aria-label="筛选样本"
              value={filter}
              onChange={(e) => show(e.target.value)}
            >
              <option value="">全部样本</option>
              <option value="bad">仅失败</option>
              <option value="mark">已标记</option>
              {index.data?.reasons.map((r) => (
                <option key={r}>{r}</option>
              ))}
            </select>
          </header>
          {group.rows
            .filter(
              (r) =>
                !filter ||
                (filter === "bad"
                  ? !r.passed
                  : filter === "mark"
                    ? r.mark
                    : r.failure === filter),
            )
            .map((r) => (
              <button key={r.id} className="row" onClick={() => select(r)}>
                <b className="grow">
                  {r.id}
                  {r.mark ? " · 已标记" : ""}
                </b>
                <small>{r.seconds.toFixed(2)} 秒</small>
                {r.passed
                  ? "通过"
                  : r.failure + " · " + r.failed_checks.join("、")}
                {r.regression &&
                  (r.regression.passed ? " · 回归通过" : " · 回归失败")}
              </button>
            ))}
        </>
      )}
      {row && (
        <Inspector
          row={row}
          close={() => select(undefined)}
          reasons={index.data?.reasons || []}
          save={(body) => mark(row, body)}
          rerun={() => start(row)}
        />
      )}
    </Page>
  );
}

function Inspector({
  row,
  close,
  reasons,
  save,
  rerun,
}: {
  row: Row;
  close: () => void;
  reasons: string[];
  save: (p: object) => void;
  rerun: () => void;
}) {
  const [mark, note] = useState(row.mark || ""),
    [failure, reason] = useState(row.failure),
    [votes, vote] = useState(
      row.article.map((_, i) =>
        row.human
          ? [String(row.human.supported[i]), String(row.human.hallucinated[i])]
          : ["", ""],
      ),
    );
  const ready = votes.length > 0 && votes.every((pair) => pair.every(Boolean));
  return (
    <Modal title={row.id} wide close={close}>
      <p>{row.passed ? "自动检查通过" : row.suggestion}</p>
      <div className="benchMark">
        <input
          placeholder="标记与修复记录"
          value={mark}
          onChange={(e) => note(e.target.value)}
        />
        <select
          aria-label="失败类别"
          value={failure}
          onChange={(e) => reason(e.target.value)}
        >
          <option value="">自动分类</option>
          {reasons.map((r) => (
            <option key={r}>{r}</option>
          ))}
        </select>
        <button className="outline" onClick={rerun}>
          <RotateCcw />
          重新运行
        </button>
      </div>
      <details open>
        <summary>逐句人工评价 · 两列分别判断引用支持、是否虚构</summary>
        {row.article.map((a, i) => (
          <div key={i} className="benchReview">
            <b>{a.text}</b>
            <small>{a.sources.join(" / ")}</small>
            {["引用支持", "存在虚构"].map((name, j) => (
              <label key={j}>
                {name}
                <select
                  value={votes[i][j]}
                  onChange={(e) =>
                    vote(
                      votes.map((v, x) =>
                        x === i
                          ? v.map((b, y) => (y === j ? e.target.value : b))
                          : v,
                      ),
                    )
                  }
                >
                  <option value="">待评</option>
                  <option value="true">是</option>
                  <option value="false">否</option>
                </select>
              </label>
            ))}
          </div>
        ))}
      </details>
      <button
        className="primary"
        onClick={() =>
          save({
            mark,
            failure,
            ...(ready
              ? {
                  supported: votes.map((p) => p[0] === "true"),
                  hallucinated: votes.map((p) => p[1] === "true"),
                }
              : {}),
          })
        }
      >
        {ready ? "保存标记和评价" : "仅保存标记"}
      </button>
      <details>
        <summary>输入、预期、实际与引用位置</summary>
        <pre className="detail">
          {JSON.stringify(
            { ...row, trace: undefined, article: undefined },
            null,
            2,
          )}
        </pre>
      </details>
      <Timeline rows={row.trace} />
    </Modal>
  );
}

function Episodes() {
  const [open, set] = useState(false);
  const q = useData<
    {
      episode_id: string;
      task_id: string;
      split: string;
      reason: string;
      provider: string;
      step_count: number;
      score: { reward: number };
    }[]
  >("training", open);
  return (
    <details className="benchMore" onToggle={(e) => set(e.currentTarget.open)}>
      <summary>训练环境 · 查看本地轨迹与奖励</summary>
      <button className="outline" onClick={() => q.refetch()}>
        刷新轨迹
      </button>
      {!q.data?.length && (
        <p>先在项目目录运行 python -m labmate.training group</p>
      )}
      {q.data?.map((r) => (
        <details key={r.episode_id}>
          <summary>
            {r.task_id} · {r.provider} / {r.split} · {r.step_count} 步 ·{" "}
            {r.reason} · 奖励 {r.score.reward}
          </summary>
          <pre className="audit">{JSON.stringify(r.score, null, 2)}</pre>
        </details>
      ))}
    </details>
  );
}
