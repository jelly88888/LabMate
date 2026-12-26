import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { ScanText, Film, Code2, Images, RefreshCw } from "lucide-react";
import { api, useData, jobNumber, type Course } from "./api";
import { Empty, Page } from "./ui";
import { LibraryScope } from "./Rag";
import { scopeQuery, type Doc } from "./files";
import "./media.css";

type Scope = { course_id: string; job: string | null; demo: boolean };
type Material = Doc & { file_hash: string };
type Region = {
  raw_text: string;
  confidence: number;
  polygon: number[][];
  needs_review: boolean;
};
type Analysis = {
  engine: string;
  source: string;
  regions: Region[];
  width: number;
  height: number;
  truncated: boolean;
};
type Video = {
  duration_s: number | null;
  fps: number | null;
  codec: string;
  width: number;
  height: number;
  summary: string;
  warning: string;
  frames: {
    index: number;
    time_s: number | null;
    thumbnail: string;
    brightness: number;
    similar_until_s?: number;
  }[];
  events: { time_s: number; change: string }[];
};
type Call = { target: string; caller: string; line: number };
type Project = {
  files: {
    path: string;
    configuration: string[];
    functions?: { name: string; line: number }[];
    dependencies?: string[];
    entries?: number[];
    parameters?: { name: string; value: string; line: number }[];
    calls?: Call[];
    requirements?: string[];
    warning?: string;
  }[];
  scope: string;
  references: {
    from: string;
    call: Call;
    definition: { path: string; line: number };
  }[];
};
type Selected = Scope & { document_id: string; version: string };
function Source({ scope }: { scope: string }) {
  const { data, error } = useData<Project>("media/project?" + scope);
  if (error) return <p className="error">{error.message}</p>;
  if (!data) return <Empty text="正在读取工程…" />;
  if (!data.files.length)
    return (
      <Empty text="当前实验未找到可解析的源码或工程配置。请上传源文件或配置文件。" />
    );
  return (
    <section className="lr-panel">
      <h2>工程目录 · {data.files.length} 个文件</h2>
      <small>{data.scope}</small>
      <div className="lm-tree">
        {data.files.map((f) => (
          <span key={f.path}>
            {f.path}{" "}
            {!!f.entries?.length && <b>入口 L{f.entries.join(", L")}</b>}
          </span>
        ))}
      </div>
      <h2>跨文件引用 · {data.references.length} 处</h2>
      {data.references.map(({ from, call, definition }, i) => (
        <p key={i}>
          {from} L{call.line} · {call.caller} → {call.target} ·{" "}
          {definition.path} L{definition.line}
        </p>
      ))}
      {data.files.map((f, i) => (
        <details key={f.path} open={i === 0}>
          <summary>
            {f.path} ·{" "}
            {f.configuration.length
              ? "工程配置"
              : (f.functions?.length || 0) + " 个函数"}
          </summary>
          {f.warning && <p className="error">{f.warning}</p>}
          {f.configuration.length ? (
            <pre>{f.configuration.join("\n")}</pre>
          ) : (
            <dl className="lm-fields">
              {Object.entries({
                函数: f.functions?.map((a) => a.name + " L" + a.line),
                依赖: f.dependencies,
                参数: f.parameters?.map(
                  (a) => a.name + " = " + a.value + " L" + a.line,
                ),
                调用: f.calls?.map(
                  (a) => a.caller + " → " + a.target + " L" + a.line,
                ),
                相关要求: f.requirements,
              }).map(([k, v]) => (
                <div key={k}>
                  <dt>{k}</dt>
                  <dd>{v?.join("　/　") || "未识别"}</dd>
                </div>
              ))}
            </dl>
          )}
        </details>
      ))}
    </section>
  );
}
function Frames({ selected }: { selected: Selected }) {
  const [interval, setIntervalSeconds] = useState(0.5),
    [mode, setMode] = useState("hybrid");
  const { mutate, isPending, error, data } = useMutation({
    mutationFn: () =>
      api<Video>("media/video", { ...selected, interval, mode }),
  });
  return (
    <div>
      <form
        className="lr-controls"
        onSubmit={(e) => {
          e.preventDefault();
          mutate();
        }}
      >
        <label>
          采样
          <select value={mode} onChange={(e) => setMode(e.target.value)}>
            <option value="hybrid">间隔 + 场景变化</option>
            <option value="interval">固定间隔</option>
            <option value="scene">仅场景变化</option>
          </select>
        </label>
        <label>
          间隔（秒）
          <input
            disabled={mode === "scene"}
            required
            min={0.05}
            max={60}
            step="any"
            type="number"
            value={interval}
            onChange={(e) => setIntervalSeconds(+e.target.value)}
          />
        </label>
        <button className="primary" disabled={isPending}>
          <Film />
          {isPending ? "采样中…" : "采样并去重"}
        </button>
      </form>
      {error && <p className="error">{error.message}</p>}
      {data && (
        <>
          <small>
            {data.codec} · {data.width} × {data.height} ·{" "}
            {data.fps?.toFixed(2) ?? "未知"} fps ·{" "}
            {data.duration_s?.toFixed(2) ?? "未知"} 秒
          </small>
          <p>{data.summary}</p>
          <div className="lm-timeline">
            {data.frames.map((f) => (
              <figure key={f.index}>
                <img src={f.thumbnail} alt={"采样帧 " + (f.index + 1)} />
                <figcaption>
                  {f.time_s ?? "?"} s{" "}
                  {f.similar_until_s != null &&
                    " – " + f.similar_until_s + " s"}{" "}
                  · 亮度 {f.brightness}
                </figcaption>
              </figure>
            ))}
          </div>
          {data.events.map((v, i) => (
            <p key={i}>
              {v.time_s ?? "?"} s · {v.change}
            </p>
          ))}
          <small>{data.warning}</small>
        </>
      )}
    </div>
  );
}
function Reader({
  src,
  selected,
  page,
  asset,
}: {
  src: string;
  selected: Selected;
  page?: number;
  asset: number;
}) {
  const [active, setActive] = useState<number | null>(null);
  const client = useQueryClient();
  const { data, error, isPending, mutate } = useMutation({
    mutationFn: () => api<Analysis>("media/ocr", { ...selected, page, asset }),
    onSuccess: () =>
      client.invalidateQueries({
        predicate: (q) => String(q.queryKey[0]).startsWith("materials"),
      }),
  });
  return (
    <>
      <div className="lr-controls">
        <button
          disabled={isPending}
          className="primary"
          onClick={() => mutate()}
        >
          <ScanText />
          {isPending ? "正在识别…" : "本地 OCR"}
        </button>
        <small>
          识别后将文字加入本地索引。带数字的区域置信度低于 93% 时需核对。
        </small>
      </div>
      {error && <p className="error">{error.message}</p>}
      <div className="lm-reader">
        <div className="lm-picture">
          <img src={src} alt="当前材料预览" />
          {data && (
            <svg
              viewBox={"0 0 " + data.width + " " + data.height}
              aria-hidden="true"
            >
              {data.regions.map((r, i) => (
                <polygon
                  key={i}
                  points={r.polygon.map((v) => v.join(",")).join(" ")}
                  className={
                    i === active
                      ? "lm-active"
                      : r.needs_review
                        ? "lm-review"
                        : ""
                  }
                />
              ))}
            </svg>
          )}
        </div>
        {data ? (
          <div className="lm-regions">
            <strong>
              {data.source} · {data.regions.length} 个区域
            </strong>
            <small>
              {data.engine} {data.truncated ? "仅显示前 200 项" : ""}
            </small>
            {data.regions.map((r, i) => (
              <button
                key={i}
                className={i === active ? "selected" : ""}
                onClick={() => setActive(i)}
              >
                <span>{r.raw_text}</span>
                <small>
                  #{i + 1} · {(r.confidence * 100).toFixed(1)}%{" "}
                  {r.needs_review && <b>待确认</b>}
                </small>
                {i === active && (
                  <small>
                    像素坐标 {r.polygon.map((p) => p.join(",")).join(" / ")}
                  </small>
                )}
              </button>
            ))}
          </div>
        ) : (
          <p>
            识别后可点击文字查看原图位置。请回看原图核实单位、小数点与负号。
          </p>
        )}
      </div>
    </>
  );
}
function Viewer({
  doc,
  scope,
  query,
}: {
  doc: Material;
  scope: Scope;
  query: string;
}) {
  const [index, setIndex] = useState(0);
  const pdf = doc.file_type === ".pdf",
    video =
      doc.source_type === "video" || /\.(mp4|avi|mov|mkv)$/.test(doc.file_type);
  const selected = {
    ...scope,
    document_id: doc.document_id,
    version: doc.file_hash,
  };
  const src =
    "/api/" +
    (pdf
      ? "media/" + doc.document_id + "/page?" + query + "&page=" + (index + 1)
      : "materials/" +
        doc.document_id +
        "/image?" +
        query +
        "&asset=" +
        index) +
    "&version=" +
    doc.file_hash;
  return (
    <div className="lr-panel">
      {video && <Frames selected={selected} />}
      <div className="lr-controls">
        {pdf ? (
          <label>
            PDF 页码
            <input
              type="number"
              min={1}
              max={10000}
              value={index + 1}
              onChange={(e) =>
                setIndex(
                  Math.max(0, Math.min(9999, Math.floor(+e.target.value) - 1)),
                )
              }
            />
          </label>
        ) : (
          <label>
            {video ? "默认采样帧" : "图像"}
            <select value={index} onChange={(e) => setIndex(+e.target.value)}>
              {Array.from({ length: doc.assets }, (_, i) => (
                <option key={i} value={i}>
                  第 {i + 1} 张
                </option>
              ))}
            </select>
          </label>
        )}
        <small>{doc.file_path}</small>
      </div>
      <Reader
        key={src}
        src={src}
        selected={selected}
        page={pdf ? index + 1 : undefined}
        asset={pdf ? 0 : index}
      />
    </div>
  );
}
function Gallery({ scope, query }: { scope: Scope; query: string }) {
  const [documentId, setId] = useState("");
  const { data, error, refetch, isFetching } = useData<Material[]>(
    "materials?" + query,
  );
  const choices =
    data?.filter((d) => d.assets > 0 || d.file_type === ".pdf") ?? [];
  const current =
    choices.find((d) => d.document_id === documentId) ?? choices[0];
  return (
    <>
      <div className="lr-controls">
        {current && (
          <label>
            材料
            <select
              value={current.document_id}
              onChange={(e) => setId(e.target.value)}
            >
              {choices.map((d) => (
                <option value={d.document_id} key={d.document_id}>
                  {d.original_name}
                </option>
              ))}
            </select>
          </label>
        )}
        <button
          disabled={isFetching}
          className="outline"
          onClick={() => refetch()}
        >
          <RefreshCw />
          刷新材料
        </button>
      </div>
      {error ? (
        <p className="error">{error.message}</p>
      ) : current ? (
        <Viewer
          key={current.document_id + current.file_hash}
          doc={current}
          scope={scope}
          query={query}
        />
      ) : (
        <Empty
          text={
            isFetching
              ? "正在读取材料…"
              : "暂无图片、可读录屏或 PDF。可在「管理材料」上传，或切换到工程分析。"
          }
        />
      )}
    </>
  );
}
export function Media({ courses }: { courses: Course[] }) {
  const [sel, setScope] = useState<Scope>(),
    [project, setProject] = useState(false);
  const scope = sel ?? {
    course_id: courses[0]?.course_id,
    job: "01",
    demo: false,
  };
  const query = scopeQuery({
    cid: scope.course_id,
    job: scope.job || "",
    demo: scope.demo,
  });
  return (
    <Page
      title="多模态材料"
      sub="在本机识别图文、检查视频变化或查看静态工程，不执行材料中的程序。"
    >
      <LibraryScope courses={courses} scope={scope} onChange={setScope} />
      <div className="lr-controls">
        <button
          className={!project ? "primary" : "outline"}
          onClick={() => setProject(false)}
        >
          <Images />
          图像与视频
        </button>
        <button
          className={project ? "primary" : "outline"}
          onClick={() => setProject(true)}
        >
          <Code2 />
          工程分析
        </button>
      </div>
      {scope.course_id &&
        (project ? (
          scope.job ? (
            <Source scope={query} />
          ) : (
            <Empty text="请输入实验编号以查看工程。" />
          )
        ) : (
          <Gallery
            key={query}
            scope={{ ...scope, job: jobNumber(scope.job || "") || null }}
            query={query}
          />
        ))}
    </Page>
  );
}
