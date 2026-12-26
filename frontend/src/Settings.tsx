import { useState } from "react";
import { Monitor, Cloud, ShieldCheck } from "lucide-react";
import { api, useData, errors } from "./api";
import { Page, Modal, Empty } from "./ui";
import "./settings.css";

type Config = {
  base_url: string;
  model: string;
  provider: string;
  vision_model: string;
  embedding_model: string;
  temperature: number;
  timeout: number;
  max_steps: number;
  context_chars: number;
  max_retries: number;
  tool_protocol: string;
  stream: boolean;
  reranker_model: string;
  evaluation_model: string;
  context_tokens: number;
  max_requests: number;
  max_output: number;
  budget: number;
  input_price: number;
  output_price: number;
  has_key: boolean;
  storage: string;
};
type Permission = {
  files: { path: string; type: string }[];
  settings: Config;
  authorization: string;
};
export function useConsent() {
  const [pending, set] = useState<{
    ask: Permission;
    message: string;
    finish: (v: string) => void;
  }>();
  async function allow(
    path: string,
    body: object,
    describe: (config: Config) => string,
  ) {
    const ask = await api<Permission>(path + "/authorization", body);
    const message = describe(ask.settings);
    return new Promise<string>((finish) => set({ ask, message, finish }));
  }
  function close(ok = false) {
    pending?.finish(ok ? pending.ask.authorization : "");
    set(undefined);
  }
  const dialog = pending && (
    <Modal title="确认本次在线请求" close={() => close()}>
      <p>
        {pending.ask.settings.base_url} · {pending.ask.settings.model}
      </p>
      <p>{pending.message}</p>
      {pending.ask.files.length > 0 && (
        <details open>
          <summary>授权范围内共 {pending.ask.files.length} 份材料</summary>
          <div className="permit">
            {pending.ask.files.map((f) => (
              <div key={f.path}>
                {f.path} · {f.type}
              </div>
            ))}
          </div>
        </details>
      )}
      <p>
        服务商可能收费，最多重试 {pending.ask.settings.max_retries}{" "}
        次。仅授权当前操作，请先确认材料可外发。
      </p>
      <div className="actions">
        <button className="outline" onClick={() => close()}>
          取消
        </button>
        <button className="primary" onClick={() => close(true)}>
          确认并发送
        </button>
      </div>
    </Modal>
  );
  return { allow, dialog };
}

export function useMode() {
  const { data: cfg } = useData<Config>("settings"),
    [mode, setMode] = useState("local"),
    { allow, dialog } = useConsent();
  async function execute(
    id: string,
    answer = "",
    demo = false,
    create = false,
  ) {
    const action = "tasks/" + id,
      online = mode !== "local" && !demo,
      vision = online && mode.includes("vision"),
      embeddings = online && mode.includes("vector");
    const body = { online, vision, embeddings, answer };
    const authorization = online
      ? await allow(
          action,
          body,
          (cfg) =>
            "发送目标、课程规则、当前及历史对话、材料文本与工具结果。" +
            (vision ? "可发送图片给 " + cfg?.vision_model : "不发送图片") +
            "。" +
            (embeddings
              ? "使用 Embedding，发送查询和片段给 " + cfg?.embedding_model
              : "不使用 Embedding") +
            "。",
        )
      : "";
    if (online && !authorization) return false;
    await api(action + (create ? "/run" : "/resume"), {
      ...body,
      authorization,
    });
    return true;
  }
  const picker = (
    <>
      <label className="mode">
        {mode === "local" ? <Monitor /> : <Cloud />}
        <select
          aria-label="运行模型"
          value={mode}
          onChange={(e) => setMode(e.target.value)}
        >
          <option value="local">离线规则</option>
          {cfg?.has_key && cfg.model ? (
            <>
              <option value="model">在线 · {cfg.model}</option>
              {cfg.vision_model && (
                <option value="vision">{cfg.model} + 视觉</option>
              )}
              {cfg.embedding_model && (
                <option value="vector">{cfg.model} + 向量</option>
              )}
              {cfg.embedding_model && cfg.vision_model && (
                <option value="vision-vector">{cfg.model} + 视觉与向量</option>
              )}
            </>
          ) : (
            <option disabled>未配置 API，请前往设置</option>
          )}
        </select>
      </label>
      {dialog}
    </>
  );
  return { picker, execute };
}

export function Settings() {
  const cfg = useData<Config>("settings");
  return cfg.data ? (
    <Editor key={cfg.dataUpdatedAt} initial={cfg.data} refresh={cfg.refetch} />
  ) : (
    <Empty text={cfg.error?.message || "读取配置中…"} />
  );
}
function Editor({
  initial,
  refresh,
}: {
  initial: Config;
  refresh: () => void;
}) {
  const { storage, has_key, ...base } = initial;
  const [values, set] = useState({ ...base, api_key: "", clear_key: false }),
    [error, fail] = useState(""),
    [info, hint] = useState(""),
    [busy, setBusy] = useState(false);
  const { allow, dialog } = useConsent();
  const [diag, show] = useState<{
    mode: string;
    checks: Record<string, string>;
    token_usage: ({ total_tokens: number } | null)[];
  }>();
  async function probe(live = false) {
    setBusy(true);
    fail("");
    show(undefined);
    try {
      const path = "settings/diagnostics";
      const authorization = live
        ? await allow(
            path,
            {},
            (c) =>
              "发送合成文本和红色图片，检测已保存模型能力。预算 " +
              c.budget +
              "，可能产生费用。",
          )
        : "";
      if (!live || authorization)
        show(
          await api(
            path + (live ? "/live" : ""),
            live ? { authorization } : {},
          ),
        );
    } catch (e) {
      fail(errors(e));
    } finally {
      setBusy(false);
    }
  }
  async function update(test = false) {
    fail("");
    hint("");
    setBusy(true);
    try {
      if (test) {
        const authorization = await allow(
          "settings",
          {},
          () =>
            "仅使用已保存的密钥请求模型列表。不发送课程材料、图片或 Embedding，不执行推理。",
        );
        if (authorization) {
          const r = await api<{ listed: boolean }>("settings/test-connection", {
            authorization,
          });
          hint(
            r.listed
              ? "连接成功，列表中存在所选模型。"
              : "已连接，列表中未找到该模型。",
          );
        }
      } else {
        await api("settings", values, "PATCH");
        refresh();
      }
    } catch (e) {
      fail(errors(e));
    } finally {
      setBusy(false);
    }
  }
  return (
    <Page
      title="模型设置"
      sub="默认使用离线规则决策器。在线调用可能产生费用，每次发送前需确认。"
    >
      <div className="notice flexline">
        <ShieldCheck />
        {has_key
          ? "已配置 API 密钥，保存时留空可沿用。"
          : "未配置 API 密钥，离线功能可正常使用。"}
        <small>网页密钥保存在本机 · {storage}</small>
      </div>
      <form
        className="form config"
        onSubmit={(e) => {
          e.preventDefault();
          void update();
        }}
      >
        <label>
          服务商
          <select disabled>
            <option>OpenAI-compatible</option>
          </select>
        </label>
        <label>
          API Key
          <input
            type="password"
            autoComplete="new-password"
            placeholder={has_key ? "已设置，留空保留" : "输入密钥"}
            value={values.api_key}
            onChange={(e) => set({ ...values, api_key: e.target.value })}
          />
        </label>
        {(
          [
            ["base_url", "Base URL"],
            ["model", "对话模型"],
            ["vision_model", "视觉模型"],
            ["embedding_model", "Embedding 模型"],
            ["reranker_model", "重排模型"],
            ["evaluation_model", "评审模型"],
            ["context_tokens", "上下文 Token 预算"],
            ["max_requests", "最大请求数"],
            ["max_output", "最大输出 Token"],
            ["budget", "本次预算（0 不限金额）"],
            ["input_price", "每百万输入 Token 单价"],
            ["output_price", "每百万输出 Token 单价"],
            ["temperature", "Temperature · 需模型支持"],
            ["max_steps", "最大轮数"],
            ["timeout", "超时（秒）"],
            ["max_retries", "最大重试次数"],
            ["context_chars", "上下文预算（字符）"],
          ] as const
        ).map(([k, name]) => (
          <label key={k}>
            {name}
            <input
              type={typeof values[k] === "number" ? "number" : "text"}
              step="any"
              value={values[k]}
              onChange={(e) =>
                set({
                  ...values,
                  [k]:
                    typeof values[k] === "number"
                      ? Number(e.target.value)
                      : e.target.value,
                })
              }
            />
          </label>
        ))}
        <label>
          动作协议
          <select
            value={values.tool_protocol}
            onChange={(e) => set({ ...values, tool_protocol: e.target.value })}
          >
            <option value="native">原生函数调用</option>
            <option value="structured">结构化输出</option>
            <option value="json">JSON 兼容</option>
          </select>
        </label>
        <label>
          流式接收
          <input
            type="checkbox"
            checked={values.stream}
            onChange={(e) => set({ ...values, stream: e.target.checked })}
          />
        </label>
        {has_key && (
          <label>
            清除网页密钥并停用环境密钥
            <input
              type="checkbox"
              checked={values.clear_key}
              onChange={(e) => set({ ...values, clear_key: e.target.checked })}
            />
          </label>
        )}
        <div className="actions">
          <button disabled={busy} className="primary">
            保存配置
          </button>
          <button
            type="button"
            className="outline"
            disabled={busy || !has_key || !initial.model}
            onClick={() => update(true)}
          >
            测试已保存的连接
          </button>
        </div>
      </form>
      {error && <p className="error">{error}</p>}
      {info && <p>{info}</p>}
      <h3>模型能力诊断</h3>
      <p>单价按所有模型中的最高值填写。预算为估算值，最终以服务商账单为准。</p>
      <div className="actions">
        <button className="outline" disabled={busy} onClick={() => probe()}>
          Mock 协议自检
        </button>
        <button
          className="outline"
          disabled={busy || !has_key}
          onClick={() => probe(true)}
        >
          在线合成探测
        </button>
      </div>
      {diag && (
        <div className="notice">
          <strong>
            {diag.mode} ·{" "}
            {diag.token_usage.every((t) => t?.total_tokens != null)
              ? diag.token_usage.reduce(
                  (n, t) => n + (t?.total_tokens || 0),
                  0,
                ) + " Token"
              : "用量未知"}
          </strong>
          {Object.entries(diag.checks).map(([key, value]) => (
            <div key={key}>
              {key} · {value}
            </div>
          ))}
        </div>
      )}
      {dialog}
    </Page>
  );
}
