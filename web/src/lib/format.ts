import { clsx, type ClassValue } from "clsx";
import { twMerge } from "tailwind-merge";

export const cn = (...v: ClassValue[]) => twMerge(clsx(v));

const UNITS = ["B", "KB", "MB", "GB", "TB", "PB"];

/** 1024 进制容量，返回 [数值, 单位] */
export function bytesParts(b: number | null | undefined, digits?: number): [string, string] {
  let v = Number(b || 0);
  if (v <= 0) return ["0", "B"];
  let i = 0;
  while (v >= 1024 && i < UNITS.length - 1) {
    v /= 1024;
    i++;
  }
  const d = digits ?? (v >= 100 ? 0 : v >= 10 ? 1 : 2);
  return [v.toFixed(d), UNITS[i]];
}

export function fmtBytes(b: number | null | undefined, digits?: number) {
  const [n, u] = bytesParts(b, digits);
  return `${n} ${u}`;
}

/** MB/s → 自动换成 GB/s */
export function rateParts(mbs: number | null | undefined): [string, string] {
  const v = Number(mbs || 0);
  if (v >= 1000) return [(v / 1024).toFixed(2), "GB/s"];
  if (v >= 100) return [v.toFixed(0), "MB/s"];
  return [v.toFixed(1), "MB/s"];
}
export const fmtRate = (mbs: number | null | undefined) => rateParts(mbs).join(" ");

export const fmtPct = (p: number | null | undefined, d = 1) => `${Number(p || 0).toFixed(d)}%`;

export function fmtTime(ts: number | null | undefined) {
  if (!ts) return "—";
  return new Date(ts * 1000).toLocaleString("zh-CN", { hour12: false });
}

export function fmtAgo(ts: number | null | undefined) {
  if (!ts) return "从未";
  const s = Math.max(0, Date.now() / 1000 - ts);
  if (s < 60) return "刚刚";
  if (s < 3600) return `${Math.floor(s / 60)} 分钟前`;
  if (s < 86400) return `${Math.floor(s / 3600)} 小时前`;
  return `${Math.floor(s / 86400)} 天前`;
}

export function fmtHours(h: number | null | undefined) {
  if (h == null) return "—";
  if (h < 24) return `${h} 小时`;
  const y = h / 8760;
  return y >= 1 ? `${y.toFixed(1)} 年` : `${Math.round(h / 24)} 天`;
}

export const clamp = (v: number, a = 0, b = 100) => Math.min(b, Math.max(a, v));
