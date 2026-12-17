import { useState, type ReactNode } from "react";
import Markdown from "react-markdown";
import gfm from "remark-gfm";
import math from "remark-math";
import katex from "rehype-katex";
import highlight from "rehype-highlight";
import "katex/dist/katex.min.css";
import "highlight.js/styles/github.css";
import {
  Copy,
  Download,
  Expand,
  Shrink,
  CodeXml,
  Archive,
  Undo2,
} from "lucide-react";
import { useNavigate } from "react-router-dom";
import { useQueryClient } from "@tanstack/react-query";
import {
  useData,
  api,
  errors,
  statuses,
  jobNumber,
  type Task,
  type Course,
} from "./api";
import { Page, Empty, Modal, CourseIcon } from "./ui";
import { FileList, scopeQuery, type Scope, type Part } from "./files";
import "./review.css";

type Evidence = Part & {
  file_hash: string;
  extraction_method: string;
  metadata: { parents?: string[] };
};
type Report = {
  markdown: string;
  revision: number;
  versions: number[];
  evidence: Evidence[];
  done: number;
  manifest: Record<string, string>;
  requirements: {
    description: string;
    source_reference: string;
    status: string;
    linked_evidence: string[];
    output_section: string;
    missing_reason: string;
  }[];
  conflicts: {
    description: string;
    question: string;
    evidence_ids: string[];
  }[];
};
export function Review({
  uid,
  scope,
  tab,
  change,
  children,
  supplement,
}: {
  uid: string;
  scope: Scope;
  tab: string;
  change: (s: string) => void;
  children: ReactNode;
  supplement: () => void;
}) {
  const [rev, version] = useState(""),
    [source, toggle] = useState(false),
    [full, expand] = useState(false),
    [selected, select] = useState(""),
    [notice, set] = useState("");
  const { data: d, error } = useData<Report>(
    "tasks/" + uid + "/report" + (rev ? "?revision=" + rev : ""),
  );
  if (!d) return <Empty text={error?.message || "正在读取报告…"} />;
  const item = d.evidence.find((e) => e.evidence_id === selected);
  const titles = Array.from(d.markdown.matchAll(/^## (.+)$/gm), (m) => m[1]);
  const ids = [
    ...new Set(
      Array.from(d.markdown.matchAll(/\[(E[a-f0-9]{20})\]/g), (m) => m[1]),
    ),
  ];
  function jump(title: string) {
    change("报告草稿");
    toggle(false);
    requestAnimationFrame(() => {
      const headings = Array.from(document.querySelectorAll(".paper h2"));
      (
        headings.find((n) => n.textContent === title) || headings[0]
      )?.scrollIntoView({ block: "start" });
    });
  }
  function ref(id: string, label?: string) {
    const e = d?.evidence.find((e) => e.evidence_id === id);
    return e ? (
      <button
        key={id}
        className="citation"
        title={e.file_path + " · " + e.location}
        onClick={() => select(id)}
      >
        {label || e.location}
      </button>
    ) : null;
  }
  function asset(e: Evidence) {
    return e.metadata.asset != null ? (
      <img
        loading="lazy"
        alt={"图像来源 " + e.file_path}
        src={
          "/api/materials/" +
          e.document_id +
          "/image?" +
          scopeQuery(scope) +
          "&asset=" +
          e.metadata.asset +
          "&version=" +
          e.file_hash
        }
      />
    ) : null;
  }
  return (
    <div className={"review " + (full ? "maximized" : "")}>
      <div className="tabs">
        {["报告草稿", "执行过程", "要求", "证据", "材料", "冲突"].map(
          (name) => (
            <button
              key={name}
              className={tab === name ? "current" : ""}
              onClick={() => change(name)}
            >
              {name}
              {name === "冲突" && d.conflicts.length > 0
                ? " " + d.conflicts.length
                : ""}
            </button>
          ),
        )}
        <span className="grow" />
        <button
          className="icon"
          title={full ? "退出全屏" : "全屏"}
          onClick={() => expand(!full)}
        >
          {full ? <Shrink /> : <Expand />}
        </button>
      </div>
      {tab !== "执行过程" && (
        <div className="docbar flexline">
          <select
            aria-label="报告版本"
            value={rev}
            onChange={(e) => version(e.target.value)}
          >
            <option value="">第 {d.revision + 1} 版 · 当前</option>
            {d.versions.map((n) => (
              <option key={n} value={n}>
                第 {n + 1} 版
              </option>
            ))}
          </select>
          {tab === "报告草稿" && d.markdown && (
            <>
              <select
                aria-label="章节导航"
                value=""
                onChange={(e) => jump(e.target.value)}
              >
                <option value="">章节导航</option>
                {titles.map((t, i) => (
                  <option key={i}>{t}</option>
                ))}
              </select>
              <span className="grow" />
              <small>{notice}</small>
              <button
                className="icon"
                title="原文与预览"
                onClick={() => toggle(!source)}
              >
                <CodeXml />
              </button>
              <button
                className="icon"
                title="复制正文"
                onClick={async () => {
                  try {
                    await navigator.clipboard.writeText(d.markdown);
                    set("已复制");
                  } catch {
                    set("复制失败");
                  }
                }}
              >
                <Copy />
              </button>
              <a
                className="icon"
                title="下载 Markdown"
                download={
                  "LabMate-" + scope.job + "-v" + (d.revision + 1) + ".md"
                }
                href={
                  "data:text/markdown;charset=utf-8," +
                  encodeURIComponent(d.markdown)
                }
              >
                <Download />
              </a>
            </>
          )}
        </div>
      )}
      <div className="scroll" key={tab + rev}>
        {tab === "执行过程" ? (
          children
        ) : tab === "报告草稿" ? (
          !d.markdown ? (
            <Empty text="尚未生成草稿，请查看执行过程与待补充项。" />
          ) : source ? (
            <pre className="paper">{d.markdown}</pre>
          ) : (
            <article className="paper">
              <Markdown
                skipHtml
                remarkPlugins={[gfm, math]}
                rehypePlugins={[katex, highlight]}
                components={{
                  img: () => null,
                  a: ({ href, children }) =>
                    href?.startsWith("#ref-") ? (
                      ref(href.slice(5), String(ids.indexOf(href.slice(5)) + 1))
                    ) : (
                      <span>{children}</span>
                    ),
                }}
              >
                {d.markdown.replace(/\[(E[a-f0-9]{20})\]/g, "[$1](#ref-$1)")}
              </Markdown>
              {d.evidence
                .filter(
                  (e) =>
                    ids.includes(e.evidence_id) && e.metadata.asset != null,
                )
                .map((e) => (
                  <figure key={e.evidence_id}>
                    {asset(e)}
                    {ref(e.evidence_id, e.file_path)}
                  </figure>
                ))}
            </article>
          )
        ) : (
          <div className="checks">
            {tab === "要求" && (
              <>
                <h3>
                  共 {d.requirements.length} 项 · 已完成 {d.done} · 未完成{" "}
                  {d.requirements.length - d.done}
                </h3>
                <p>
                  按证据覆盖核对，存在矛盾{" "}
                  {d.requirements.filter((r) => r.status === "存在矛盾").length}{" "}
                  项
                </p>
                {d.requirements.map((r, i) => (
                  <article className="part" key={i}>
                    <b>
                      {i + 1}. {r.description}
                    </b>
                    <p>
                      {r.status} {r.missing_reason}
                    </p>
                    {ref(r.source_reference, "查看原始要求")}
                    {r.linked_evidence.map((id) => ref(id))}
                    {titles.includes(r.output_section) && (
                      <button
                        className="link"
                        onClick={() => jump(r.output_section)}
                      >
                        {r.output_section} ↗
                      </button>
                    )}
                  </article>
                ))}
              </>
            )}
            {tab === "冲突" &&
              (!d.conflicts.length ? (
                <Empty text="当前没有记录到冲突" />
              ) : (
                d.conflicts.map((r, i) => (
                  <article className="part" key={i}>
                    <b>{r.description}</b>
                    <p>{r.question}</p>
                    {r.evidence_ids.map((id) => ref(id))}
                  </article>
                ))
              ))}
            {["要求", "冲突"].includes(tab) && (
              <button
                className="outline"
                onClick={() => {
                  expand(false);
                  supplement();
                }}
              >
                补充说明或上传材料
              </button>
            )}
            {tab === "证据" && (
              <>
                <h3>
                  已读取 {d.evidence.length} 条 · 引用 {ids.length} 条
                </h3>
                {d.evidence.map((e) => (
                  <article className="part" key={e.evidence_id}>
                    {ref(e.evidence_id, e.file_path)}
                    <small>{e.location}</small>
                    <p>{e.content.slice(0, 160)}</p>
                  </article>
                ))}
              </>
            )}
            {tab === "材料" && (
              <>
                <details>
                  <summary>
                    已读取的文件 · 扫描总数 {Object.keys(d.manifest).length}
                  </summary>
                  <pre>
                    {Array.from(
                      new Set(
                        d.evidence
                          .filter((e) => e.document_id in d.manifest)
                          .map((e) => e.file_path),
                      ),
                    ).join("\n")}
                  </pre>
                </details>
                <h3>当前可用材料</h3>
                <FileList scope={scope} />
              </>
            )}
          </div>
        )}
      </div>
      {item && (
        <Modal title="证据来源" close={() => select("")} wide>
          <b>{item.file_path}</b>
          <p>
            {item.location} · {item.source_type} · {item.extraction_method}
          </p>
          <article className="part">
            <pre>{item.content}</pre>
            {asset(item)}
          </article>
          <small>{item.evidence_id}</small>
          {item.metadata.parents?.map((id) => ref(id))}
        </Modal>
      )}
    </div>
  );
}

export function HistoryPage({
  courses,
  tasks,
}: {
  courses: Course[];
  tasks: Task[];
}) {
  const [cid, c] = useState(""),
    [job, j] = useState(""),
    [status, s] = useState(""),
    [term, t] = useState(""),
    [archive, a] = useState(false),
    [legacy, l] = useState(false),
    [err, error] = useState("");
  const cli = useData<Task[]>("cli-tasks", legacy),
    nav = useNavigate(),
    client = useQueryClient();
  const rows = (legacy ? cli.data || [] : tasks).filter(
    (r) =>
      r.archived === archive &&
      (!cid || r.course_id === cid) &&
      (!job || r.job === jobNumber(job)) &&
      (!status || r.status === status) &&
      r.request.includes(term),
  );
  async function update(row: Task) {
    try {
      if (legacy) {
        await api("cli-tasks/" + row.id + "/attach", {});
        nav("/task/" + row.id);
      } else await api("tasks/" + row.id, { archived: !archive }, "PATCH");
      await client.invalidateQueries();
    } catch (e) {
      error(errors(e));
    }
  }
  return (
    <Page
      title="历史任务"
      sub="打开任务继续对话，查看报告版本和执行记录。"
      action={
        <button
          className="outline"
          onClick={() => {
            a(false);
            l(!legacy);
          }}
        >
          {legacy ? "返回工作台记录" : "读取本地 CLI 任务"}
        </button>
      }
    >
      <div className="flexline filters">
        <input
          className="field grow"
          placeholder="搜索任务"
          value={term}
          onChange={(e) => t(e.target.value)}
        />
        <select
          className="field"
          value={cid}
          onChange={(e) => c(e.target.value)}
        >
          <option value="">全部课程</option>
          {courses.map((r) => (
            <option value={r.course_id} key={r.course_id}>
              {r.name}
            </option>
          ))}
        </select>
        <input
          className="field"
          style={{ width: 96 }}
          placeholder="实验编号"
          value={job}
          onChange={(e) => j(e.target.value)}
        />
        <select
          className="field"
          value={status}
          onChange={(e) => s(e.target.value)}
        >
          <option value="">全部状态</option>
          {Object.entries(statuses).map(([k, v]) => (
            <option value={k} key={k}>
              {v}
            </option>
          ))}
        </select>
        {!legacy && (
          <button className="outline" onClick={() => a(!archive)}>
            {archive ? "返回列表" : "已归档"}
          </button>
        )}
      </div>
      {err && <p className="error">{err}</p>}
      {rows.map((r) => (
        <div className="row" key={r.id}>
          <button
            className="grow ellipsis flexline"
            onClick={() => (legacy ? update(r) : nav("/task/" + r.id))}
          >
            <CourseIcon id={r.course_id} />
            <span className="ellipsis">{r.request}</span>
          </button>
          <small>
            {r.course_id} · 实验 {r.job}
          </small>
          <small>{statuses[r.status]}</small>
          <small>{new Date(r.updated).toLocaleDateString()}</small>
          {!legacy && (
            <button
              className="icon"
              title={archive ? "取消归档" : "归档"}
              onClick={() => update(r)}
            >
              {archive ? <Undo2 /> : <Archive />}
            </button>
          )}
        </div>
      ))}
      {!rows.length && <Empty text="没有匹配的任务" />}
    </Page>
  );
}
