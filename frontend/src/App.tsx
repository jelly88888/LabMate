import { useMode, Settings } from "./Settings";
import { Rag } from "./Rag";
import { Media } from "./Media";
import { Memory } from "./Memory";
import { Word } from "./Word";
import { Brain, Images, TextSearch } from "lucide-react";
import { Bench } from "./Bench";
import { Gauge } from "lucide-react";
import { Training } from "./Training";
import { Evaluations } from "./Evaluations";
import { HistoryPage } from "./Review";
import { Workspace } from "./Workspace";
import { Courses, Materials, FilePick, Staged, useUploads } from "./files";
import { useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import {
  NavLink,
  Routes,
  Route,
  useLocation,
  useNavigate,
  useParams,
} from "react-router-dom";
import {
  SquarePen,
  PanelsTopLeft,
  BookOpen,
  LibraryBig,
  FolderOpen,
  History,
  ChartNoAxesCombined,
  Settings2,
  PanelLeft,
  Moon,
  Sun,
  ChevronRight,
  FlaskConical,
  ArrowUp,
  FilePenLine,
  ListChecks,
  ScanSearch,
  ChartSpline,
  ArrowUpRight,
  ChevronDown,
  Plus,
} from "lucide-react";
import {
  useData,
  api,
  errors,
  statuses,
  detectJob,
  jobNumber,
  type Course,
  type Task,
} from "./api";
import { CourseIcon, Next, Empty } from "./ui";

const links = [
  ["/", "工作台", PanelsTopLeft],
  ["/courses", "我的课程", BookOpen],
  ["/knowledge", "知识库", LibraryBig],
  ["/materials", "实验材料", FolderOpen],
  ["/rag", "检索实验室", TextSearch],
  ["/media", "多模态分析", Images],
  ["/memory", "个人记忆", Brain],
  ["/history", "历史任务", History],
  ["/evaluations", "评测中心", ChartNoAxesCombined],
  ["/training", "训练监控", ChartSpline],
  ["/bench", "LabMate-Bench", Gauge],
  ["/settings", "设置", Settings2],
] as const;
const shortcuts = [
  ["开始实验报告", "请按照教师要求生成带引用的实验报告草稿。", FilePenLine],
  ["核对实验要求", "请逐条提取实验要求，标出缺失的材料。", ListChecks],
  ["分析实验结果", "请分析实验结果，核对程序预期和运行记录。", ChartSpline],
  ["检查已有报告", "请对照实验要求检查已有报告中的证据和冲突。", ScanSearch],
] as const;

function Welcome({ courses, tasks }: { courses: Course[]; tasks: Task[] }) {
  const mode = useMode();
  const copy = useLocation().state?.copy as Task | undefined;
  const [request, setRequest] = useState(copy?.request || ""),
    [cid, setCid] = useState(copy?.course_id || "mcu"),
    [job, setJob] = useState(copy?.job || ""),
    [busy, setBusy] = useState(false),
    [error, setError] = useState("");
  const nav = useNavigate(),
    client = useQueryClient();
  async function start(course = cid, number = job, demo = false) {
    if (busy) return;
    const id = jobNumber(number) || detectJob(request);
    if (
      !demo &&
      jobNumber(number) &&
      detectJob(request) &&
      jobNumber(number) !== detectJob(request)
    ) {
      setError("任务中的实验编号和已选编号不同，请核对后再发送。");
      return;
    }
    if (!demo && !courses.some((c) => c.course_id === course && !c.archived)) {
      setError("请选择可用课程");
      return;
    }
    if (!id || !course) {
      setError("请先选择课程并填写实验编号。");
      return;
    }
    setBusy(true);
    setError("");
    try {
      if (!demo) await uploads.send({ cid: course, job: id });
      const task = await api<Task>("tasks", {
        course_id: course,
        job: id,
        request:
          (!demo && request.trim()) || "请核对实验材料，生成带证据的报告草稿。",
        demo,
      });
      await mode.execute(task.id, "", demo, true);
      await client.invalidateQueries({ queryKey: ["tasks"] });
      nav("/task/" + task.id);
    } catch (e) {
      setError(errors(e));
    } finally {
      setBusy(false);
    }
  }
  const uploads = useUploads();
  const recent = tasks.filter((t) => !t.archived).slice(0, 3);
  return (
    <div className="scroll">
      <div className="welcome">
        <div className="greeting">
          <div className="signal" aria-hidden>
            <svg viewBox="0 0 120 54">
              {[0, 1, 2, 3, 4].map((i) => (
                <path
                  key={i}
                  d={
                    "M3 " +
                    (31 + i * 2) +
                    " C24 42 27 " +
                    (2 + i * 3) +
                    " 43 " +
                    (19 + i * 3) +
                    " S63 " +
                    (57 - i * 4) +
                    " 77 " +
                    (26 - i * 2) +
                    " S95 " +
                    (12 + i * 3) +
                    " 117 " +
                    (25 + i * 2)
                  }
                  fill="none"
                  stroke="currentColor"
                  strokeWidth="2.3"
                  strokeLinecap="round"
                  opacity={1 - i * 0.14}
                />
              ))}
            </svg>
          </div>
          <h1>今天要完成什么实验？</h1>
          <p>选择课程，添加实验材料，描述你想完成的任务。</p>
        </div>
        <div
          className="composer"
          onDragOver={(e) => e.preventDefault()}
          onDrop={(e) => {
            e.preventDefault();
            uploads.add(Array.from(e.dataTransfer.files));
          }}
          onPaste={(e) => {
            if (e.clipboardData.files.length)
              uploads.add(Array.from(e.clipboardData.files));
          }}
        >
          <Staged uploads={uploads} />
          <textarea
            value={request}
            id="goal"
            aria-label="实验任务"
            onChange={(e) => {
              const text = e.target.value;
              setRequest(text);
              const found = courses.filter(
                (c) =>
                  !c.archived &&
                  [c.name, ...c.aliases].some((n) => n && text.includes(n)),
              );
              if (found.length === 1) setCid(found[0].course_id);
            }}
            onKeyDown={(e) => {
              if (
                e.key === "Enter" &&
                !e.shiftKey &&
                !e.nativeEvent.isComposing
              ) {
                e.preventDefault();
                void start();
              }
            }}
            placeholder="描述你的实验任务，或将文件拖到这里…"
          />
          <div className="tools">
            <FilePick uploads={uploads} compact />
            <label className="pick">
              <BookOpen />
              <select
                aria-label="选择课程"
                value={cid}
                onChange={(e) => setCid(e.target.value)}
              >
                {!courses.some((c) => c.course_id === cid && !c.archived) && (
                  <option value={cid} disabled>
                    请选择课程
                  </option>
                )}
                {courses
                  .filter((c) => !c.archived)
                  .map((c) => (
                    <option key={c.course_id} value={c.course_id}>
                      {c.name}
                    </option>
                  ))}
              </select>
              <ChevronDown />
            </label>
            <label className="job">
              实验
              <input
                aria-label="实验编号"
                placeholder={detectJob(request) || "编号"}
                value={job}
                inputMode="numeric"
                onChange={(e) =>
                  setJob(e.target.value.replace(/\D/g, "").slice(0, 4))
                }
              />
            </label>
            <span className="grow" />
            {mode.picker}
            <button
              className="send"
              aria-label="发送任务"
              disabled={busy}
              onClick={() => start()}
            >
              <ArrowUp />
            </button>
          </div>
        </div>
        {error && <p className="error">{error}</p>}
        <div className="quick">
          {shortcuts.map(([label, prompt, Icon]) => (
            <button
              key={label}
              title={label === "检查已有报告" ? "逐句审阅尚未支持" : label}
              disabled={label === "检查已有报告"}
              onClick={() => {
                setRequest(prompt);
                document.getElementById("goal")?.focus();
              }}
            >
              <Icon />
              {label}
              {label === "检查已有报告" ? " · 暂未开放" : ""}
            </button>
          ))}
        </div>
        <div className="recents">
          <header>
            <h3>{recent.length ? "最近任务" : "从教学示例开始"}</h3>
            {recent.length > 0 && (
              <button className="link" onClick={() => nav("/history")}>
                全部历史 <ChevronRight />
              </button>
            )}
          </header>
          {recent.length
            ? recent.map((t) => (
                <button
                  key={t.id}
                  className="row"
                  onClick={() => nav("/task/" + t.id)}
                >
                  <CourseIcon id={t.course_id} />
                  <span className="grow ellipsis">{t.request}</span>
                  <small>实验 {t.job}</small>
                  <small>{statuses[t.status]}</small>
                  <Next />
                </button>
              ))
            : courses
                .filter((c) => ["mcu", "ds", "dsp"].includes(c.course_id))
                .map((c) => (
                  <button
                    className="row"
                    key={c.course_id}
                    onClick={() => start(c.course_id, "01", true)}
                  >
                    <CourseIcon id={c.course_id} />
                    <span className="grow">{c.name}</span>
                    <small>离线示例</small>
                    <ArrowUpRight className="faint" />
                  </button>
                ))}
        </div>
      </div>
    </div>
  );
}

function WordRoute() {
  return <Word uid={useParams().uid || ""} />;
}
function TaskRoute({ courses }: { courses: Course[] }) {
  const { uid = "" } = useParams();
  return <Workspace key={uid} uid={uid} courses={courses} />;
}
export default function App() {
  const version = useData<{ version: string }>("version");
  const [fold, setFold] = useState(false),
    [dark, setDark] = useState(localStorage.getItem("theme") === "dark"),
    [fresh, newHome] = useState(0);
  const location = useLocation(),
    nav = useNavigate(),
    tasks = useData<Task[]>("tasks"),
    courses = useData<Course[]>("courses");
  const path = location.pathname;
  const title = links.find((l) => l[0] === path)?.[1] || "实验任务";
  function create() {
    newHome((n) => n + 1);
    nav("/");
  }
  return (
    <div className={"shell " + (fold ? "fold " : "") + (dark ? "dark" : "")}>
      <aside>
        <div className="brand">
          <img src="/logo.svg" alt="" />
          <div>
            <strong>LabMate</strong>
            <small>Personal Academic Agent</small>
          </div>
        </div>
        <button className="new" title="新建任务" onClick={create}>
          <SquarePen />
          <span>新建任务</span>
          <Plus />
        </button>
        <nav>
          {links.slice(0, -1).map(([to, label, Icon]) => (
            <NavLink
              key={to}
              to={to}
              title={label}
              className={
                path.startsWith("/task/") && to === "/" ? "active" : undefined
              }
            >
              <Icon />
              <span>{label}</span>
            </NavLink>
          ))}
        </nav>
        <div className="side-courses">
          <div className="tiny">我的课程</div>
          {courses.data
            ?.filter((c) => !c.archived)
            .slice(0, 6)
            .map((c) => (
              <button
                key={c.course_id}
                title={c.name}
                onClick={() => nav("/courses?course=" + c.course_id)}
              >
                <i className={"dot " + c.course_id} />
                <span className="ellipsis">{c.name}</span>
              </button>
            ))}
        </div>
        <div className="grow" />
        <nav>
          <NavLink to="/settings" title="设置">
            <Settings2 />
            <span>设置</span>
          </NavLink>
        </nav>
        <div className="local">
          <span className="live" />
          <span>本地工作空间</span>
          <small>{version.data && "v" + version.data.version}</small>
        </div>
      </aside>
      <main>
        <div className="bar">
          <button
            className="icon"
            aria-label="折叠侧栏"
            onClick={() => setFold(!fold)}
          >
            <PanelLeft />
          </button>
          <div className="divider" />
          <FlaskConical />
          <span>{title}</span>
          <span className="grow" />
          <button
            className="icon"
            title={dark ? "浅色模式" : "深色模式"}
            onClick={() => {
              localStorage.setItem("theme", dark ? "light" : "dark");
              setDark(!dark);
            }}
          >
            {dark ? <Sun /> : <Moon />}
          </button>
        </div>
        {courses.isError ? (
          <Empty text="无法连接到本地服务" />
        ) : (
          <Routes>
            <Route
              path="/"
              element={
                <Welcome
                  key={fresh}
                  courses={courses.data || []}
                  tasks={tasks.data || []}
                />
              }
            />
            <Route
              path="/courses"
              element={<Courses courses={courses.data || []} />}
            />
            <Route
              path="/knowledge"
              element={
                <Materials
                  key="knowledge"
                  courses={courses.data || []}
                  knowledge
                />
              }
            />
            <Route
              path="/materials"
              element={
                <Materials key="materials" courses={courses.data || []} />
              }
            />
            <Route
              path="/task/:uid"
              element={<TaskRoute courses={courses.data || []} />}
            />
            <Route
              path="/history"
              element={
                <HistoryPage
                  courses={courses.data || []}
                  tasks={tasks.data || []}
                />
              }
            />
            <Route path="/task/:uid/word" element={<WordRoute />} />
            <Route path="/rag" element={<Rag courses={courses.data || []} />} />
            <Route
              path="/media"
              element={<Media courses={courses.data || []} />}
            />
            <Route path="/memory" element={<Memory />} />
            <Route path="/bench" element={<Bench />} />
            <Route path="/settings" element={<Settings />} />
            <Route path="/training" element={<Training />} />
            <Route path="/evaluations" element={<Evaluations />} />
            <Route
              path="*"
              element={<Empty text="该页面正在接入本地工作台" />}
            />
          </Routes>
        )}
      </main>
    </div>
  );
}
