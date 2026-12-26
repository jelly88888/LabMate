import { useState } from "react";
import { Link } from "react-router-dom";
import {
  ArrowLeft,
  Download,
  FileText,
  Upload,
  ShieldCheck,
} from "lucide-react";
import { api, errors, useData } from "./api";
import { Page, Empty } from "./ui";
import "./word.css";

const modeNames = {
  template: "原模板填充",
  style: "参考历史格式",
  free: "自由生成",
};
type Mode = keyof typeof modeNames;
type Profile = {
  body_font: string;
  body_size: number;
  code_font: string;
  caption: string;
  summary_length: number;
  voice: string;
  analysis: string;
  numbering: boolean;
  sections: string[];
};
type Version = {
  id: string;
  created: string;
  revision: number;
  mode: Mode;
  changed: string[];
  protected?: string[];
  base_version: string;
};
type Block = {
  id: string;
  section: string;
  text: string;
  kind: string;
  refs: string[];
  number?: number;
};
type Report = Version & {
  warnings: string[];
  blocks: Block[];
  mapping: Record<string, string>;
  sources: Record<string, { file: string; location: string }>;
  sha256: string;
};
type Preview = {
  course_id: string;
  job: string;
  demo: boolean;
  revision: number;
  ready: boolean;
  files: { id: string; name: string; mode: Mode }[];
  slots: { id: string; label: string; type: string }[];
  sections: string[];
  mapping: Record<string, string>;
  style: Profile;
  hash: string;
  images: { id: string; file: string; src: string }[];
  versions: Version[];
};

export function Word({ uid }: { uid: string }) {
  return <Workspace key={uid} uid={uid} />;
}

function Workspace({ uid }: { uid: string }) {
  const base = "tasks/" + uid + "/word";
  const [doc, select] = useState("");
  const [vid, show] = useState("");
  const [message, notify] = useState("");
  const [error, warn] = useState("");
  const [busy, lock] = useState(false);
  const query = useData<Preview>(
    base + "?document_id=" + encodeURIComponent(doc),
  );
  const { data: p } = query;
  const key = vid || p?.versions[0]?.id;
  const detail = useData<Report>(base + "/" + key, !!key);
  const report = detail.data;
  const mode = p?.files.find((f) => f.id === doc)?.mode || "free";
  async function submit(data: unknown) {
    if (!p || busy) return;
    lock(true);
    warn("");
    notify("");
    try {
      const v = await api<Report>(
        base + "?revision=" + p.revision + "&template_hash=" + p.hash,
        data,
      );
      await query.refetch();
      show(v.id);
      notify("已生成独立副本 " + v.id.slice(0, 8));
    } catch (e) {
      warn(errors(e));
    } finally {
      lock(false);
    }
  }
  async function upload(file: File, category: string) {
    if (!p || busy) return;
    lock(true);
    warn("");
    notify("");
    try {
      const body = new FormData();
      body.append("file", file);
      body.append("category", category);
      body.append("course_id", p.course_id);
      const result = await api<{ duplicate: boolean }>(
        "materials/upload",
        body,
      );
      await query.refetch();
      notify(
        (result.duplicate ? "课程中已有该文件" : "已加入课程") +
          "，请在文档列表中选择。",
      );
    } catch (e) {
      warn(errors(e));
    } finally {
      lock(false);
    }
  }
  return (
    <Page
      title="Word 工作台"
      sub={
        p
          ? "实验 " +
            p.job +
            " · 草稿第 " +
            p.revision +
            " 版 · 保留原件，每次生成独立副本"
          : "读取任务和文档结构"
      }
      action={
        <Link className="outline" to={"/task/" + uid}>
          <ArrowLeft />
          返回任务
        </Link>
      }
    >
      {query.error && (
        <div role="alert">
          {errors(query.error)}{" "}
          {doc && (
            <button className="outline" onClick={() => select("")}>
              返回自由生成
            </button>
          )}
        </div>
      )}
      {query.isLoading && <Empty text="正在读取文档…" />}
      {p && (
        <div className="word">
          {!p.ready && (
            <p role="alert">
              当前还没有通过引用检查的草稿，请返回任务补充材料。
            </p>
          )}
          {message && <p role="status">{message}</p>}
          {error && <p role="alert">{error}</p>}
          <div className="wordGrid">
            <fieldset className="wordPanel" disabled={busy}>
              <h2>
                <FileText />
                文档与版式
              </h2>
              <label>
                文档来源
                <select
                  value={doc}
                  onChange={(e) => {
                    select(e.target.value);
                    warn("");
                    notify("");
                  }}
                >
                  <option value="">自由生成 · 课程章节</option>
                  {p.files.map((f) => (
                    <option key={f.id} value={f.id}>
                      {modeNames[f.mode]} · {f.name}
                    </option>
                  ))}
                </select>
              </label>
              {!p.demo && (
                <div className="wordUploads">
                  {["报告模板", "历史报告"].map((cat) => (
                    <label key={cat} className="outline">
                      <Upload />
                      {cat}
                      <input
                        type="file"
                        accept=".docx"
                        aria-label={"上传" + cat}
                        onChange={(e) => {
                          const file = e.target.files?.[0];
                          if (file) void upload(file, cat);
                          e.target.value = "";
                        }}
                      />
                    </label>
                  ))}
                </div>
              )}
              <Layout
                key={doc + p.revision}
                p={p}
                doc={doc}
                mode={mode}
                submit={submit}
              />
            </fieldset>
            <div className="wordPanel">
              <h2>
                <ShieldCheck />
                版本与质检
              </h2>
              {!key && <Empty text="生成后可下载副本、查看来源或局部修改。" />}
              {key && (
                <label>
                  选择副本
                  <select value={key} onChange={(e) => show(e.target.value)}>
                    {p.versions.map((v) => (
                      <option key={v.id} value={v.id}>
                        {new Date(v.created).toLocaleString()} ·{" "}
                        {v.id.slice(0, 8)} · {modeNames[v.mode]}
                      </option>
                    ))}
                  </select>
                </label>
              )}
              {detail.error && <p role="alert">{errors(detail.error)}</p>}
              {report && (
                <>
                  <a
                    className="primary"
                    href={"/api/" + base + "/" + report.id + "/download"}
                  >
                    <Download />
                    下载 Word 副本
                  </a>
                  <p>
                    草稿第 {report.revision} 版 ·{" "}
                    {report.base_version
                      ? "基于 " + report.base_version.slice(0, 8) + " 局部修订"
                      : "完整生成"}
                    <br />
                    写入区域 · {report.changed.join("、")}
                  </p>
                  <p role="status">页面设置、页眉页脚与原表格结构检查通过</p>
                  {report.warnings.map((w, i) => (
                    <p key={i} className="wordWarning">
                      {w}
                    </p>
                  ))}
                  <details>
                    <summary>
                      正文与引用 · {Object.keys(report.sources).length} 条来源
                    </summary>
                    {report.blocks
                      .filter((b) => report.mapping[b.section])
                      .map((b) => (
                        <article key={b.id}>
                          <strong>
                            {b.section} / {b.kind}
                          </strong>
                          <p>{b.text}</p>
                          {b.refs.map((k) => (
                            <small key={k}>
                              {report.sources[k]?.file} ·{" "}
                              {report.sources[k]?.location} · {k}
                            </small>
                          ))}
                        </article>
                      ))}
                    <small>SHA-256 · {report.sha256}</small>
                  </details>
                  <fieldset disabled={busy || !p.ready}>
                    <Patch
                      key={report.id}
                      p={p}
                      report={report}
                      submit={submit}
                    />
                  </fieldset>
                </>
              )}
            </div>
          </div>
        </div>
      )}
    </Page>
  );
}

type Submit = (data: unknown) => Promise<void>;
function Layout({
  p,
  doc,
  mode,
  submit,
}: {
  p: Preview;
  doc: string;
  mode: Mode;
  submit: Submit;
}) {
  const [mapping, setMap] = useState(p.mapping);
  const [style, setStyle] = useState(p.style);
  const [images, setImages] = useState<Record<string, string>>({});
  const [code, setCode] = useState("");
  const [table, setTable] = useState(false);
  const opts = p.sections.map((n) => <option key={n}>{n}</option>);
  return (
    <>
      {mode === "template" && (
        <details open>
          <summary>章节映射 · {p.slots.length} 个可填位置</summary>
          {p.sections.map((n) => (
            <label key={n} className="wordPair">
              {n}
              <select
                value={mapping[n] || ""}
                onChange={(e) => setMap({ ...mapping, [n]: e.target.value })}
              >
                <option value="">本次不写入</option>
                {p.slots.map((sl) => (
                  <option key={sl.id} value={sl.id}>
                    {sl.label} · {sl.type} {sl.id}
                  </option>
                ))}
              </select>
            </label>
          ))}
        </details>
      )}
      {mode === "style" && (
        <details open>
          <summary>历史格式与写作偏好</summary>
          <p>章节顺序 · {p.sections.join(" / ")}</p>
          {(["body_font", "code_font", "voice", "analysis"] as const).map(
            (k, i) => (
              <label key={k} className="wordPair">
                {["正文字体", "代码字体", "叙述语气", "分析方式"][i]}
                <input
                  value={style[k]}
                  onChange={(e) => setStyle({ ...style, [k]: e.target.value })}
                />
              </label>
            ),
          )}
          <label className="wordPair">
            正文字号 (pt)
            <input
              type="number"
              min={8}
              max={20}
              step={0.5}
              value={style.body_size}
              onChange={(e) =>
                setStyle({ ...style, body_size: Number(e.target.value) })
              }
            />
          </label>
          <label className="wordPair">
            总结字数参考
            <input
              type="number"
              min={0}
              value={style.summary_length}
              onChange={(e) =>
                setStyle({ ...style, summary_length: Number(e.target.value) })
              }
            />
          </label>
          <label className="wordPair">
            图注前缀
            <select
              value={style.caption}
              onChange={(e) => setStyle({ ...style, caption: e.target.value })}
            >
              <option>图</option>
              <option>Fig.</option>
              <option>Figure</option>
            </select>
          </label>
          <label>
            <input
              type="checkbox"
              checked={style.numbering}
              onChange={(e) =>
                setStyle({ ...style, numbering: e.target.checked })
              }
            />
            章节编号
          </label>
          <small>
            叙述、分析与字数只作写作参考，随副本保存。不会搬用历史结果或自动改写已核查的正文。
          </small>
        </details>
      )}
      <label>
        代码位置
        <select value={code} onChange={(e) => setCode(e.target.value)}>
          <option value="">按课程默认章节</option>
          {opts}
        </select>
      </label>
      {!!p.images.length && (
        <details>
          <summary>插入图片 · 按选择顺序编号</summary>
          {p.images.map((pic) => (
            <label key={pic.id}>
              <img alt={pic.file} loading="lazy" src={pic.src} />
              {pic.file}
              <select
                value={images[pic.id] || ""}
                onChange={(e) => {
                  const next = { ...images };
                  if (e.target.value) next[pic.id] = e.target.value;
                  else delete next[pic.id];
                  setImages(next);
                }}
              >
                <option value="">不插入</option>
                {opts}
              </select>
            </label>
          ))}
        </details>
      )}
      <label>
        <input
          type="checkbox"
          checked={table}
          onChange={(e) => setTable(e.target.checked)}
        />
        末节附要求核对表
      </label>
      <button
        className="primary"
        disabled={!p.ready}
        onClick={() =>
          submit({
            mode,
            document_id: doc,
            mapping,
            images,
            style: mode === "style" ? style : null,
            include_table: table,
            code_section: code,
          })
        }
      >
        生成 Word 副本
      </button>
    </>
  );
}

function Patch({
  p,
  report,
  submit,
}: {
  p: Preview;
  report: Report;
  submit: Submit;
}) {
  const names = Object.keys(report.mapping);
  const [block, pick] = useState("");
  const [value, enter] = useState("");
  const [frozen, freeze] = useState<string[]>(report.protected || []);
  const rows = report.blocks.filter((b) => report.mapping[b.section]);
  const image = rows.find((b) => b.id === block)?.kind === "图片";
  return (
    <details>
      <summary>局部修订</summary>
      <label>
        只修改
        <select
          value={block}
          onChange={(e) => {
            pick(e.target.value);
            enter("");
          }}
        >
          <option value="">选择位置</option>
          {names.map((n) => (
            <option key={n} value={"section:" + n}>
              补充 · {n}
            </option>
          ))}
          {rows.some((b) => b.kind === "代码") && (
            <option value="code">移动程序代码</option>
          )}
          {rows
            .filter((b) => !["要求", "公式", "代码", "核对表"].includes(b.kind))
            .map((b) => (
              <option key={b.id} value={b.id}>
                {b.section} · {b.kind}
                {b.number} · {b.text.slice(0, 42)}
              </option>
            ))}
        </select>
      </label>
      {block &&
        (image || block === "code" ? (
          <label>
            {image ? "替换图片" : "新位置"}
            <select value={value} onChange={(e) => enter(e.target.value)}>
              <option value="">请选择</option>
              {image
                ? p.images.map((pic) => (
                    <option key={pic.id} value={pic.id}>
                      {pic.file}
                    </option>
                  ))
                : names.map((n) => <option key={n}>{n}</option>)}
            </select>
          </label>
        ) : (
          <label>
            修订内容
            <textarea
              value={value}
              maxLength={3000}
              rows={4}
              placeholder="新增实测和参数请返回任务补充。这里的修改将标为待核对。"
              onChange={(e) => enter(e.target.value)}
            />
          </label>
        ))}
      <details>
        <summary>保护章节 · 已选 {frozen.length} 项</summary>
        {names.map((n) => (
          <label key={n}>
            <input
              type="checkbox"
              disabled={report.protected?.includes(n)}
              checked={frozen.includes(n)}
              onChange={(e) =>
                freeze(
                  e.target.checked
                    ? [...frozen, n]
                    : frozen.filter((x) => x !== n),
                )
              }
            />
            {n}
          </label>
        ))}
      </details>
      <button
        className="outline"
        disabled={!block || !value.trim()}
        onClick={() =>
          submit({
            base_version: report.id,
            block,
            protected: frozen,
            ...(image
              ? { replacement: value }
              : block === "code"
                ? { code_section: value }
                : { note: value }),
          })
        }
      >
        另存修订版
      </button>
    </details>
  );
}
