import { useState, useRef } from "react";
import { useQueryClient } from "@tanstack/react-query";
import {
  Upload,
  FolderUp,
  FileText,
  Search,
  Plus,
  Trash2,
  FolderOpen,
  ChevronDown,
  Pencil,
  Archive,
  RotateCcw,
  BookOpen,
  Paperclip,
  X,
} from "lucide-react";
import { useSearchParams, Link } from "react-router-dom";
import { api, useData, errors, jobNumber, type Course } from "./api";
import { Modal, Page, Empty, CourseIcon } from "./ui";

import { useConsent } from "./Settings";
export type Scope = { cid: string; job: string; demo?: boolean };
type Entry = { file: File; category: string };
export type Doc = {
  document_id: string;
  original_name: string;
  file_name: string;
  file_path: string;
  source_type: string;
  file_type: string;
  chunks: number;
  assets: number;
  parse_status: string;
  category?: string;
  upload?: string;
  size: number;
  scope: string;
};
export type Part = {
  content: string;
  location: string;
  metadata: { heading?: string; asset?: number };
  file_path: string;
  document_id: string;
  source_type: string;
  evidence_id: string;
  score: number;
};
const states: Record<string, string> = {
  ok: "已解析",
  partial: "部分解析",
  unsupported: "暂不支持",
  error: "解析失败",
};
const shared = ["课件", "教材", "历史报告", "报告模板", "个人规则"];
const kinds = [
  "实验指导书",
  "教师要求",
  "源代码",
  "工程文件",
  "截图",
  "录屏",
  "原始数据",
  "运行记录",
  "其他材料",
  ...shared,
];
export const scopeQuery = ({ cid, job, demo }: Scope) =>
  "course_id=" +
  cid +
  (job ? "&job=" + jobNumber(job) : "") +
  (demo ? "&demo=true" : "");
export function category(name: string) {
  if (/历史|往届|history/i.test(name)) return "历史报告";
  if (/模板|template/i.test(name)) return "报告模板";
  if (/指导|guide/i.test(name)) return "实验指导书";
  if (/要求|通知|老师/.test(name)) return "教师要求";
  if (/\.pptx$/i.test(name)) return "课件";
  if (/\.(c|cpp|h|hpp|m|py|java)$/i.test(name)) return "源代码";
  if (/\.(mp4|mov|avi)$/i.test(name)) return "录屏";
  if (/\.(png|jpe?g|webp)$/i.test(name)) return "截图";
  if (/输出|运行|实测|结果|观察|现象|\.log$/i.test(name)) return "运行记录";
  if (/\.(xlsx?|csv|tsv)$/i.test(name)) return "原始数据";
  if (/\.(ioc|uvprojx|zip)$/i.test(name)) return "工程文件";
  return "其他材料";
}
export function useUploads() {
  const [entries, set] = useState<Entry[]>([]),
    [notice, notify] = useState(""),
    [busy, working] = useState(false),
    client = useQueryClient();
  function add(files: File[], fallback?: string) {
    set((old) => [
      ...old,
      ...files.map((file) => ({
        file,
        category:
          fallback && category(file.name) === "其他材料"
            ? fallback
            : category(file.name),
      })),
    ]);
    notify("");
  }
  async function send(scope: Scope) {
    if (entries.length && !scope.cid) throw Error("请选择课程");
    if (
      entries.some((e) => !shared.includes(e.category)) &&
      !jobNumber(scope.job)
    )
      throw Error("请填写实验编号，或将材料分到课程共享分类。");
    const notes: string[] = [];
    working(true);
    try {
      for (const entry of entries) {
        const data = new FormData();
        data.append("file", entry.file);
        data.append("category", entry.category);
        data.append("course_id", scope.cid);
        if (scope.job) data.append("job", jobNumber(scope.job));
        const r = await api<{
          duplicate: boolean;
          renamed: boolean;
          stored: string;
        }>("materials/upload", data);
        notes.push(
          r.duplicate
            ? "已跳过重复文件 " + entry.file.name
            : r.renamed
              ? "同名文件已另存为 " + r.stored
              : "已上传 " + entry.file.name,
        );
        set((old) => old.filter((i) => i !== entry));
      }
    } finally {
      working(false);
      notify(notes.join(" · "));
      await client.invalidateQueries({
        predicate: (q) => String(q.queryKey[0]).startsWith("materials"),
      });
    }
    return notes;
  }
  return { entries, set, notice, busy, add, send };
}
export type Uploads = ReturnType<typeof useUploads>;
export function FilePick({
  uploads,
  folder = false,
  fallback,
  compact = false,
}: {
  uploads: Uploads;
  folder?: boolean;
  fallback?: string;
  compact?: boolean;
}) {
  const ref = useRef<HTMLInputElement>(null);
  return (
    <>
      <input
        ref={ref}
        aria-label={folder ? "导入文件夹" : "选择文件"}
        hidden
        multiple
        type="file"
        {...(folder ? { webkitdirectory: "" } : {})}
        onChange={(e) => {
          uploads.add(Array.from(e.target.files || []), fallback);
          e.target.value = "";
        }}
      />
      <button
        type="button"
        className={compact ? "icon" : "outline"}
        aria-label={folder ? "文件夹" : "添加材料"}
        title={folder ? "导入文件夹" : "添加材料"}
        onClick={() => ref.current?.click()}
      >
        {folder ? <FolderUp /> : compact ? <Paperclip /> : <Upload />}
        {!compact && (folder ? "文件夹" : "选择文件")}
      </button>
    </>
  );
}
export function Staged({ uploads: u }: { uploads: Uploads }) {
  return (
    <div className="staged">
      {u.entries.map(({ file, category }, i) => (
        <div className="flexline" key={i}>
          <FileText />
          <span className="ellipsis grow">{file.name}</span>
          <small>
            {shared.includes(category)
              ? category === "个人规则"
                ? "全局"
                : "课程共享"
              : "本次实验"}
          </small>
          <select
            aria-label={"分类 " + file.name}
            value={category}
            onChange={(e) =>
              u.set((old) =>
                old.map((item, j) =>
                  j === i ? { ...item, category: e.target.value } : item,
                ),
              )
            }
          >
            {kinds.map((k) => (
              <option key={k}>{k}</option>
            ))}
          </select>
          <button
            type="button"
            className="icon"
            title="取消选择"
            onClick={() => u.set((old) => old.filter((_, j) => i !== j))}
          >
            <X />
          </button>
        </div>
      ))}
      {u.notice && <small>{u.notice}</small>}
    </div>
  );
}
export function Preview({
  id,
  scope,
  close,
}: {
  id: string;
  scope: Scope;
  close: () => void;
}) {
  const query = scopeQuery(scope),
    url = "materials/" + id;
  const { data, error } = useData<Doc & { content: Part[] }>(url + "?" + query);
  return (
    <Modal title={data?.file_name || "材料预览"} close={close} wide>
      {error && <p className="error">{error.message}</p>}
      {data && (
        <>
          <p>
            {data.file_path} · {states[data.parse_status]} ·{" "}
            {data.content.length} 个片段
          </p>
          {data.content.map((part, i) => (
            <article className="part" key={i}>
              <small>
                {part.location} {part.metadata.heading}
              </small>
              {part.metadata.asset != null ? (
                <img
                  src={
                    "/api/" +
                    url +
                    "/image?" +
                    query +
                    "&asset=" +
                    part.metadata.asset
                  }
                />
              ) : (
                <pre>{part.content}</pre>
              )}
            </article>
          ))}
        </>
      )}
    </Modal>
  );
}
function ScopePicker({
  scope,
  set,
  courses,
  sharedOnly = false,
}: {
  scope: Scope;
  set: (s: Scope) => void;
  courses: Course[];
  sharedOnly?: boolean;
}) {
  return (
    <div className="flexline">
      <label className="pick">
        <BookOpen />
        <select
          aria-label="当前课程"
          value={scope.cid}
          onChange={(e) => set({ ...scope, cid: e.target.value })}
        >
          {courses.map((c) => (
            <option key={c.course_id} value={c.course_id}>
              {c.name}
            </option>
          ))}
        </select>
        <ChevronDown />
      </label>
      {!sharedOnly && (
        <label className="job">
          实验
          <input
            placeholder="编号"
            aria-label="实验编号"
            value={scope.job}
            onChange={(e) =>
              set({
                ...scope,
                job: e.target.value.replace(/\D/g, "").slice(0, 4),
              })
            }
          />
        </label>
      )}
    </div>
  );
}
export function FileList({
  scope,
  editable = false,
}: {
  scope: Scope;
  editable?: boolean;
}) {
  const list = useData<Doc[]>("materials?" + scopeQuery(scope), !!scope.cid);
  const [selected, select] = useState(""),
    [error, setError] = useState("");
  async function modify(doc: Doc, category?: string) {
    if (
      !category &&
      !confirm("从工作台移除这份副本？原始文件和历史任务快照会保留。")
    )
      return;
    if (category && !shared.includes(category) && !jobNumber(scope.job)) {
      setError("先在实验材料页选择实验编号");
      return;
    }
    try {
      await api(
        "materials/" + doc.upload,
        category
          ? {
              category,
              job: jobNumber(scope.job) || null,
              course_id: scope.cid,
            }
          : undefined,
        category ? "PATCH" : "DELETE",
      );
      await list.refetch();
      setError("");
    } catch (e) {
      setError(errors(e));
    }
  }
  return (
    <>
      {(error || list.error) && (
        <p className="error">{error || list.error?.message}</p>
      )}
      {list.data?.map((d) => (
        <div className="row file" key={d.document_id}>
          <button
            className="grow ellipsis"
            onClick={() => select(d.document_id)}
          >
            <span className="tile">
              <FileText />
            </span>
            <div className="ellipsis">
              <b>{d.original_name}</b>
              <small className="block ellipsis">
                {d.scope || d.source_type} · {d.chunks} 个片段 ·{" "}
                {states[d.parse_status]} · {d.file_path}
              </small>
            </div>
          </button>
          {editable && d.upload ? (
            <>
              <select
                value={d.category}
                aria-label={"修改分类 " + d.original_name}
                onChange={(e) => modify(d, e.target.value)}
              >
                {kinds.map((k) => (
                  <option key={k}>{k}</option>
                ))}
              </select>
              <button
                className="icon"
                title="移除副本"
                onClick={() => modify(d)}
              >
                <Trash2 />
              </button>
            </>
          ) : (
            <small>{d.category}</small>
          )}
        </div>
      ))}
      {!list.data?.length && (
        <Empty text={list.isLoading ? "正在解析…" : "当前范围暂无材料"} />
      )}
      {selected && (
        <Preview id={selected} scope={scope} close={() => select("")} />
      )}
    </>
  );
}
export function Materials({
  courses,
  knowledge = false,
}: {
  courses: Course[];
  knowledge?: boolean;
}) {
  const [args] = useSearchParams();
  const [scope, set] = useState<Scope>({
    cid: args.get("course") || "mcu",
    job: knowledge ? "" : args.get("job") || "",
  });
  return (
    <Page
      title={knowledge ? "课程知识库" : "实验材料"}
      sub={
        knowledge
          ? "管理共享资料，检验不同关键词的检索效果。"
          : "按课程和实验整理副本。点击文件名可查看来源和解析片段。"
      }
      action={
        <ScopePicker
          scope={scope}
          set={set}
          courses={courses}
          sharedOnly={knowledge}
        />
      }
    >
      <LibraryPane
        key={JSON.stringify(scope)}
        knowledge={knowledge}
        scope={scope}
      />
    </Page>
  );
}
function LibraryPane({
  scope,
  knowledge,
}: {
  scope: Scope;
  knowledge: boolean;
}) {
  const { allow, dialog } = useConsent(),
    [mode, setMode] = useState("bm25"),
    cfg = useData<{ embedding_model: string; model: string; has_key: boolean }>(
      "settings",
    ).data;
  const enabled = !!(cfg?.embedding_model && cfg?.model && cfg?.has_key);
  const u = useUploads(),
    client = useQueryClient(),
    [error, setError] = useState(""),
    [info, notify] = useState(""),
    [query, setQ] = useState(""),
    [result, show] = useState<{
      mode: string;
      ms: number;
      items: Part[];
      warning: string;
    } | null>(null),
    [selected, select] = useState("");
  async function run(op: string) {
    setError("");
    notify("");
    try {
      const params = {
        course_id: scope.cid,
        job: jobNumber(scope.job) || null,
      };
      if (op === "upload") {
        await u.send(scope);
      } else if (op === "search") {
        const body = { ...params, query, mode };
        const authorization =
          mode === "bm25"
            ? ""
            : await allow(
                "knowledge",
                body,
                (cfg) =>
                  "向 " +
                  cfg?.embedding_model +
                  " 发送检索问题和文本片段用于 Embedding，不发送图片。",
              );
        if (mode === "bm25" || authorization)
          show(await api("knowledge/search", { ...body, authorization }));
      } else {
        const r = await api<{ changed: number; cached: number; parts: number }>(
          "knowledge/index",
          { ...params, rebuild: op === "rebuild" },
        );
        notify(
          "更新 " +
            r.changed +
            " 份 · 复用 " +
            r.cached +
            " 份 · 共 " +
            r.parts +
            " 个片段",
        );
      }
      if (op !== "search") {
        show(null);
        await client.invalidateQueries({
          queryKey: ["materials?" + scopeQuery(scope)],
        });
      }
    } catch (e) {
      setError(errors(e));
    }
  }
  return (
    <>
      {knowledge && (
        <div className="searchArea">
          {dialog}
          <h3>检索测试</h3>
          <div className="flexline">
            <input
              className="field grow"
              aria-label="检索问题"
              placeholder="例如，STM32 定时器的预分频器有什么作用？"
              value={query}
              onChange={(e) => setQ(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter") run("search");
              }}
            />
            <select
              aria-label="检索模式"
              value={mode}
              onChange={(e) => setMode(e.target.value)}
            >
              <option value="bm25">BM25</option>
              <option disabled={!enabled} value="embedding">
                Embedding
              </option>
              <option disabled={!enabled} value="hybrid">
                Hybrid
              </option>
            </select>
            <button
              className="primary"
              onClick={() => run("search")}
              disabled={!query.trim()}
            >
              <Search />
              检索
            </button>
          </div>
          <small>
            {mode === "bm25"
              ? "BM25 · 关键词相关度"
              : mode === "embedding"
                ? "向量余弦相似度"
                : "RRF · 各榜 1 / (60 + 排名) 之和"}{" "}
            · 分数越高越相关 {!enabled && " · Embedding 未配置"}
          </small>
          {result && (
            <div>
              <p>
                命中 {result.items.length} 个片段 · {result.mode} · {result.ms}{" "}
                ms {result.warning && "向量检索不可用，已回退 BM25"}
              </p>
              {result.items.map((e, i) => (
                <article className="part" key={e.evidence_id}>
                  <button
                    className="link"
                    onClick={() => select(e.document_id)}
                  >
                    #{i + 1} {e.file_path} · {e.location} · {e.metadata.heading}{" "}
                    {e.score.toFixed(4)}
                  </button>
                  <pre>{e.content}</pre>
                </article>
              ))}
            </div>
          )}
        </div>
      )}
      <div
        className="drop"
        onDragOver={(e) => e.preventDefault()}
        onDrop={(e) => {
          e.preventDefault();
          u.add(
            Array.from(e.dataTransfer.files),
            knowledge ? "教材" : undefined,
          );
        }}
      >
        <FolderOpen />
        <div className="grow">
          <b>拖拽文件到这里</b>
          <small className="block">单文件最大 64 MiB，确认分类后上传</small>
        </div>
        <FilePick uploads={u} fallback={knowledge ? "教材" : undefined} />
        <FilePick
          uploads={u}
          folder
          fallback={knowledge ? "教材" : undefined}
        />
      </div>
      <Staged uploads={u} />
      {u.entries.length > 0 && (
        <button
          className="primary"
          disabled={u.busy}
          onClick={() => run("upload")}
        >
          确认上传 {u.entries.length} 份
        </button>
      )}
      {error && <p className="error">{error}</p>}
      <p>{info}</p>
      <header className="listHead">
        <h3>{knowledge ? "已索引材料" : "材料列表"}</h3>
        <div className="actions">
          <button className="link" onClick={() => run("index")}>
            <RotateCcw />
            增量更新
          </button>
          <button className="outline" onClick={() => run("rebuild")}>
            重建索引
          </button>
        </div>
      </header>
      <FileList scope={scope} editable />
      {selected && (
        <Preview id={selected} scope={scope} close={() => select("")} />
      )}
    </>
  );
}
export function Courses({ courses }: { courses: Course[] }) {
  const [args] = useSearchParams(),
    [editing, edit] = useState<Course | null | undefined>(undefined),
    [error, setError] = useState("");
  const client = useQueryClient();
  async function save(id: string, body: unknown) {
    try {
      await api("courses" + (id ? "/" + id : ""), body, id ? "PATCH" : "POST");
      await client.invalidateQueries({ queryKey: ["courses"] });
      edit(undefined);
      setError("");
    } catch (e) {
      setError(errors(e));
    }
  }
  const templates = useData<Doc[]>(
    "materials?course_id=" + editing?.course_id,
    !!editing,
  );
  return (
    <Page
      title="我的课程"
      sub="管理课程结构、写作规则和默认模板。"
      action={
        <button className="primary" onClick={() => edit(null)}>
          <Plus />
          新建课程
        </button>
      }
    >
      {courses.map((c) => (
        <section
          key={c.course_id}
          className={
            "course " + (args.get("course") === c.course_id ? "current" : "")
          }
        >
          <header>
            <div className="flexline">
              <CourseIcon id={c.course_id} />
              <h3>{c.name}</h3>
              <small>
                {c.course_id} · {c.language} {c.archived ? "· 已归档" : ""}
              </small>
            </div>
            <div className="actions">
              <button className="outline" onClick={() => edit(c)}>
                <Pencil />
                编辑
              </button>
              <button
                className="icon"
                title={c.archived ? "恢复课程" : "归档课程"}
                onClick={() => save(c.course_id, { archived: !c.archived })}
              >
                <Archive />
              </button>
            </div>
          </header>
          <p>{c.sections.join(" / ")}</p>
          <details>
            <summary>写作规则</summary>
            <p>
              {c.rules.join("。")} {c.analysis}
            </p>
          </details>
          <div className="actions">
            <Link className="link" to={"/knowledge?course=" + c.course_id}>
              课程知识库
            </Link>
            <Link className="link" to={"/materials?course=" + c.course_id}>
              管理模板和历史报告
            </Link>
          </div>
        </section>
      ))}
      {editing !== undefined && (
        <Modal
          title={editing ? "编辑课程" : "新建课程"}
          close={() => edit(undefined)}
        >
          <form
            className="form"
            onSubmit={(e) => {
              e.preventDefault();
              const data = Object.fromEntries(new FormData(e.currentTarget));
              save(editing?.course_id || "", {
                ...data,
                sections: String(data.sections).split("\n").filter(Boolean),
                rules: String(data.rules).split("\n").filter(Boolean),
              });
            }}
          >
            {!editing && (
              <label>
                课程编号
                <input
                  name="course_id"
                  placeholder="小写英文，如 physics"
                  required
                  pattern="[a-z][a-z0-9_\-]*"
                />
              </label>
            )}
            <label>
              课程名称
              <input name="name" required defaultValue={editing?.name} />
            </label>
            <label>
              主要语言
              <input
                name="language"
                defaultValue={editing?.language || "通用"}
                required
              />
            </label>
            <label>
              报告章节（每行一项）
              <textarea
                rows={5}
                name="sections"
                required
                defaultValue={(
                  editing?.sections || [
                    "实验目的",
                    "实验步骤",
                    "实验结果",
                    "实验总结",
                  ]
                ).join("\n")}
              />
            </label>
            <label>
              写作规则（每行一项）
              <textarea name="rules" defaultValue={editing?.rules.join("\n")} />
            </label>
            {editing && (
              <label>
                默认模板
                <select
                  name="default_template"
                  key={String(templates.data?.length)}
                  defaultValue={editing.default_template}
                >
                  <option value="">按材料中的模板识别</option>
                  {templates.data
                    ?.filter((d) => d.source_type === "template")
                    .map((d) => (
                      <option key={d.document_id}>{d.file_name}</option>
                    ))}
                </select>
              </label>
            )}
            {error && <p className="error">{error}</p>}
            <button className="primary">保存课程</button>
          </form>
        </Modal>
      )}
    </Page>
  );
}
