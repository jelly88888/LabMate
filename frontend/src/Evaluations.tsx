import { useState } from "react";
import { Play } from "lucide-react";
import { api, errors, useData } from "./api";
import { Page, Modal, Empty } from "./ui";
import { Timeline, type EventRow } from "./Workspace";
type Run = {
  id: string;
  version: string;
  created?: string;
  summary: Record<string, number | null>;
};
type Row = {
  id: string;
  trace?: EventRow[];
  passed: boolean;
  failed_checks: string[];
  sample: object;
  status?: string;
  actual?: string;
};
const metrics = {
  passed: "场景通过率",
  requirement_location_recall: "要求定位率",
  requirement_coverage: "要求完成率",
  evidence_recall: "证据召回率",
  citation_validity: "引用有效率",
  numeric_accuracy: "计算正确率",
  question_recall: "追问召回率",
  conflict_recall: "冲突召回率",
  tool_success: "工具成功率",
  mean_steps: "平均轮数",
  mean_seconds: "平均耗时（秒）",
  token_usage: "Token 用量",
};
function value(r: Run, k: string) {
  const n = r.summary[k];
  if (n == null) return "暂无数据";
  if (k === "passed")
    return (
      n +
      " / " +
      r.summary.cases +
      " · " +
      ((100 * n) / Number(r.summary.cases)).toFixed(1) +
      "%"
    );
  return k.startsWith("mean") || k === "token_usage"
    ? n.toFixed(2)
    : (n * 100).toFixed(1) + "%";
}
const name = (r: Run) =>
  "v" +
  r.version +
  " · " +
  (r.created ? new Date(r.created).toLocaleString("zh-CN") : "基线");
export function Evaluations() {
  const runs = useData<Run[]>("evaluations"),
    [id, pick] = useState(""),
    [compare, set] = useState(""),
    [bad, filter] = useState(false),
    [row, select] = useState<Row>(),
    [busy, toggle] = useState(false),
    [error, fail] = useState("");
  const items = runs.data || [],
    active = items.find((r) => r.id === id) || items[0],
    ref = items.find((r) => r.id === compare) || items[1];
  const detail = useData<Run & { rows: Row[] }>(
    "evaluations/" + active?.id,
    !!active,
  );
  async function run() {
    toggle(true);
    fail("");
    try {
      const r = await api<Run>("evaluations/run", {});
      await runs.refetch();
      pick(r.id);
      set(active.id);
    } catch (e) {
      fail(errors(e));
    } finally {
      toggle(false);
    }
  }
  const options = items.map((r) => (
    <option value={r.id} key={r.id}>
      {name(r)}
    </option>
  ));
  return (
    <Page
      title="评测中心"
      sub="Offline Evaluation · 模拟材料与离线规则。不同版本的测试集和指标口径可能不同。"
      action={
        <button className="primary" disabled={busy} onClick={run}>
          <Play />
          {busy ? "评测运行中…" : "运行离线评测"}
        </button>
      }
    >
      <small>Online Evaluation · 暂无数据 Human Evaluation · 暂无数据</small>
      {(error || runs.error || detail.error) && (
        <p className="error">
          {error || runs.error?.message || detail.error?.message}
        </p>
      )}
      {active && (
        <>
          <div className="filters flexline">
            <b>查看</b>
            <select
              aria-label="评测版本"
              value={active.id}
              onChange={(e) => pick(e.target.value)}
            >
              {options}
            </select>
            <b>对比</b>
            <select
              aria-label="对比版本"
              value={ref?.id}
              onChange={(e) => set(e.target.value)}
            >
              {options}
            </select>
          </div>
          <div className="metrics">
            {Object.entries(metrics).map(([k, title]) => (
              <div key={k}>
                <small>{title}</small>
                <b>{value(active, k)}</b>
                {ref && <small>对比 {value(ref, k)}</small>}
              </div>
            ))}
          </div>
          <header className="listHead">
            <h3>场景样本</h3>
            <button className="outline" onClick={() => filter(!bad)}>
              {bad ? "查看全部" : "只看失败"}
            </button>
          </header>
          {detail.data?.rows
            .filter((r) => !bad || !r.passed)
            .map((r) => (
              <button className="row" key={r.id} onClick={() => select(r)}>
                <b className="grow">{r.id}</b>
                <small>{r.status || r.actual}</small>
                {r.passed ? "通过" : r.failed_checks.join("、")}
              </button>
            ))}
          {bad && !detail.data?.rows.some((r) => !r.passed) && (
            <Empty text="本次无失败样本" />
          )}
        </>
      )}
      {row && (
        <Modal title={row.id} close={() => select(undefined)} wide>
          <h3>输入材料与预期行为</h3>
          <pre className="detail">{JSON.stringify(row.sample, null, 2)}</pre>
          <h3>实际行为与失败项</h3>
          <pre className="detail">
            {JSON.stringify(
              { ...row, sample: undefined, trace: undefined },
              null,
              2,
            )}
          </pre>
          {row.trace ? (
            <Timeline rows={row.trace} />
          ) : (
            <p>历史基线未保存详细轨迹，可重新运行离线评测。</p>
          )}
        </Modal>
      )}
    </Page>
  );
}
