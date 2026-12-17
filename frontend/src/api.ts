import { useQuery } from "@tanstack/react-query";
export type Course = {
  course_id: string;
  name: string;
  language: string;
  sections: string[];
  rules: string[];
  archived?: boolean;
  aliases: string[];
  analysis: string;
  default_template?: string;
};
export type Message = {
  role: string;
  text: string;
  status?: string;
  completed?: number;
  total?: number;
  revision?: number;
};
export type Task = {
  id: string;
  course_id: string;
  job: string;
  request: string;
  status: string;
  updated: string;
  demo: boolean;
  archived: boolean;
  error?: string;
  messages: Message[];
};
export async function api<T>(
  path: string,
  body?: unknown,
  method = body === undefined ? "GET" : "POST",
): Promise<T> {
  const form = body instanceof FormData;
  const response = await fetch("/api/" + path, {
    method,
    headers: {
      "X-LabMate": "workspace",
      ...(!form && body !== undefined
        ? { "Content-Type": "application/json" }
        : {}),
    },
    body: form ? body : JSON.stringify(body),
  });
  const value = await response.json();
  if (!response.ok) throw new Error(value.error || "操作未完成，请重试");
  return value;
}
export function useData<T>(key: string, enabled = true) {
  return useQuery({ queryKey: [key], queryFn: () => api<T>(key), enabled });
}
export const statuses: Record<string, string> = {
  initialized: "待开始",
  running: "执行中",
  completed: "已完成",
  waiting_for_user: "待补充",
  cancelled: "已停止",
  failed: "执行失败",
  step_limit_reached: "达到轮数上限",
  interrupted: "已中断",
};
export function jobNumber(value: string) {
  return /^\d{1,4}$/.test(value) ? String(Number(value)).padStart(2, "0") : "";
}
export function detectJob(text: string) {
  const match = text.match(
    /实验\s*(?:第)?([零一二三四五六七八九十两]+|\d{1,4})/,
  );
  if (!match) return "";
  const value = match[1].replace("两", "二");
  if (/^\d+$/.test(value)) return jobNumber(value);
  const digits = "零一二三四五六七八九",
    [first, last] = value.split("十");
  if (
    !/^[零一二三四五六七八九]?十[一二三四五六七八九]?$|^[一二三四五六七八九]$/.test(
      value,
    )
  )
    return "";
  return jobNumber(
    String(
      last == null
        ? digits.indexOf(first)
        : (digits.indexOf(first) || 1) * 10 + digits.indexOf(last),
    ),
  );
}
export function cnJob(job: string) {
  return "实验 " + job;
}
export const errors = (error: unknown) =>
  error instanceof Error ? error.message : "操作失败";
