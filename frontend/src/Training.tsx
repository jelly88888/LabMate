import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { RefreshCw, CheckCircle2, CircleAlert } from "lucide-react";
import { api } from "./api";
import { Page, Empty } from "./ui";
import "./training.css";

type Sample = {
  reward: number;
  advantage: number;
  passed: boolean;
  reason: string;
  turns: string[][];
};
type Group = {
  index: number;
  mean: number;
  passed: number;
  loss: number;
  kl: number;
  updates: number;
  delta: number;
  tokens: number;
  task: string;
  samples: Sample[];
};
type Result = { count: number; passed: number; mean: number };
type Run = {
  id: string;
  total: number;
  version: string;
  k: number;
  lr: number;
  before: Result | null;
  after: Result | null;
  groups: Group[];
};
const reasons: Record<string, string> = {
  completed: "完成",
  failed: "执行失败",
  step_limit: "达到上限",
  waiting_for_user: "待用户补充",
  timeout: "超时",
};
const plots = {
  mean: "平均奖励",
  loss: "策略损失",
  kl: "KL 散度",
  rate: "任务通过率",
};
type Metric = keyof typeof plots;
function curve(rows: Group[], metric: Metric, current: number) {
  const values = rows.map((g) =>
    metric === "rate" ? g.passed / g.samples.length : g[metric],
  );
  const low = Math.min(...values, 0),
    high = Math.max(...values, metric === "rate" || metric === "mean" ? 1 : 0);
  const x = (i: number) =>
    rows.length === 1 ? 120 : 6 + (228 * i) / (rows.length - 1);
  const y = (v: number) => 57 - (49 * (v - low)) / (high - low || 1);
  const value = values[current];
  const visible = (i: number) =>
    (metric !== "loss" && metric !== "kl") || rows[i].updates > 0;
  return (
    <figure key={metric}>
      <figcaption>
        {plots[metric]}
        <b>
          {!visible(current)
            ? "跳过"
            : metric === "rate"
              ? Math.round(value * 100) + "%"
              : value.toFixed(metric === "mean" ? 3 : 5)}
        </b>
      </figcaption>
      <svg
        viewBox="0 0 240 66"
        role="img"
        aria-label={plots[metric] + "按组变化"}
      >
        <path
          d="M5 8H235 M5 32H235 M5 57H235"
          stroke="var(--line)"
          strokeDasharray="3 3"
        />
        <polyline
          points={values
            .map((v, i) => (visible(i) ? x(i) + "," + y(v) : ""))
            .join(" ")}
          stroke="var(--teal)"
          fill="none"
          strokeWidth="2"
          strokeLinejoin="round"
        />
        {values.map(
          (v, i) =>
            visible(i) && (
              <circle
                key={i}
                cx={x(i)}
                cy={y(v)}
                r={i === current ? 4 : 2}
                fill={i === current ? "var(--ink)" : "var(--teal)"}
              >
                <title>
                  第 {i + 1} 组 · {v.toFixed(6)}
                </title>
              </circle>
            ),
        )}
      </svg>
    </figure>
  );
}
function result(r: Result | null) {
  return r ? r.passed + " / " + r.count : "待评测";
}
function Comparison({ run }: { run: Run }) {
  const [index, pick] = useState<number>(),
    [bad, filter] = useState(false);
  const rows = run.groups,
    n = index ?? rows.length - 1,
    g = rows[n];
  return (
    <div className="grpo">
      <div className="grpo-summary">
        <div>
          <small>已采样组</small>
          <strong>
            {rows.length} / {run.total}
          </strong>
        </div>
        <div>
          <small>有效组 · 参数更新</small>
          <strong>
            {rows.filter((x) => x.updates > 0).length} 组 ·{" "}
            {rows.reduce((s, x) => s + x.updates, 0)} 步
          </strong>
        </div>
        <div>
          <small>开发集通过数 · 训练前 → 训练后</small>
          <strong>
            {result(run.before)} → {result(run.after)}
          </strong>
        </div>
      </div>
      {!g ? (
        <Empty text="尚未保存第一组轨迹。" />
      ) : (
        <>
          <div className="grpo-row">
            <h2>组间趋势</h2>
            <small>横轴按采样顺序排列，数值对应选中组</small>
          </div>
          <div className="grpo-graphs">
            {(Object.keys(plots) as Metric[]).map((m) => curve(rows, m, n))}
          </div>
          <div className="grpo-tabs">
            {rows.map((v, i) => (
              <button
                key={v.index}
                aria-pressed={n === i}
                onClick={() => pick(i)}
              >
                第 {v.index} 组
              </button>
            ))}
            <button onClick={() => pick(undefined)}>跟随最新</button>
          </div>
          <div className="grpo-row">
            <h2>同题轨迹对比</h2>
            <label>
              <input
                type="checkbox"
                checked={bad}
                onChange={(e) => filter(e.target.checked)}
              />{" "}
              只看未通过
            </label>
          </div>
          <p>
            {g.task} · {g.tokens} 个决策 token ·{" "}
            {g.updates
              ? g.updates + " 次更新，最大参数变化 " + g.delta.toExponential(2)
              : "同组奖励相同，跳过更新"}
          </p>
          <div className="grpo-samples">
            {g.samples.map((s, i) =>
              bad && s.passed ? null : (
                <details key={g.index + "-" + i}>
                  <summary>
                    <span className={s.passed ? "ok" : "fail"}>
                      {s.passed ? (
                        <CheckCircle2 size={16} />
                      ) : (
                        <CircleAlert size={16} />
                      )}
                      轨迹 {i + 1}
                    </span>
                    <span>
                      {s.passed ? "通过" : "未通过"} ·{" "}
                      {reasons[s.reason] || "其他"}
                    </span>
                    <span>{s.turns.length} 轮</span>
                    <span>奖励 {s.reward.toFixed(3)}</span>
                    <span>优势 {s.advantage.toFixed(3)}</span>
                  </summary>
                  <ol>
                    {s.turns.map((turn, j) => (
                      <li key={j}>
                        <code>{turn.join(" + ")}</code>
                      </li>
                    ))}
                  </ol>
                </details>
              ),
            )}
          </div>
          {bad && g.samples.every((s) => s.passed) && (
            <Empty text="该组所有轨迹均通过。" />
          )}
        </>
      )}
    </div>
  );
}
export function Training() {
  const runs = useQuery({
    queryKey: ["training/grpo"],
    queryFn: () => api<Run[]>("training/grpo"),
    refetchInterval: 15000,
  });
  const [id, set] = useState("");
  const active = runs.data?.find((r) => r.id === id) ?? runs.data?.[0];
  return (
    <Page
      title="训练监控"
      sub="本机 GRPO · Qwen2.5-0.5B-Instruct · 每 15 秒读取一次已保存的组"
      action={
        <button className="outline" onClick={() => runs.refetch()}>
          <RefreshCw size={15} />
          刷新
        </button>
      }
    >
      {active ? (
        <>
          <select
            className="grpo-picker"
            aria-label="训练批次"
            value={active.id}
            onChange={(e) => set(e.target.value)}
          >
            {runs.data?.map((r) => (
              <option key={r.id} value={r.id}>
                {r.id.slice(0, 8)} · {r.version} · K={r.k} · 学习率 {r.lr} ·{" "}
                {r.after ? "评测完成" : "未完成"}
              </option>
            ))}
          </select>
          <Comparison key={active.id} run={active} />
        </>
      ) : (
        <Empty
          text={
            runs.isError
              ? "无法读取训练记录"
              : runs.isPending
                ? "读取本地记录中"
                : "暂无可校验的本机训练记录。运行 labmate.training.grpo 后可在此查看。"
          }
        />
      )}
    </Page>
  );
}
