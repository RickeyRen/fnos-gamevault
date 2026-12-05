import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { api } from "./api";
import type { Metrics, Overview } from "./types";

const HISTORY_MAX = 180;

interface Store {
  overview: Overview | null;
  live: Metrics | null;
  history: Metrics[];
  error: string | null;
  connected: boolean;
  refresh: () => Promise<void>;
}

const Ctx = createContext<Store | null>(null);

export function DataProvider({ children }: { children: ReactNode }) {
  const [overview, setOverview] = useState<Overview | null>(null);
  const [live, setLive] = useState<Metrics | null>(null);
  const [history, setHistory] = useState<Metrics[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [connected, setConnected] = useState(false);
  const seeded = useRef(false);

  const refresh = useCallback(async () => {
    try {
      const o = await api.overview(seeded.current);
      setOverview(o);
      setError(null);
      if (!seeded.current && o.history?.length) {
        seeded.current = true;
        setHistory(o.history.slice(-HISTORY_MAX));
        setLive(o.metrics);
      }
    } catch (e) {
      setError((e as Error).message);
    }
  }, []);

  // 概览：首屏 + 每 10 秒
  useEffect(() => {
    refresh();
    const t = setInterval(refresh, 10_000);
    return () => clearInterval(t);
  }, [refresh]);

  // 实时指标：SSE 每秒一帧，断线 3 秒后重连
  useEffect(() => {
    let es: EventSource | null = null;
    let timer: ReturnType<typeof setTimeout>;
    const open = () => {
      es = new EventSource("api/stream/metrics");
      es.onopen = () => setConnected(true);
      es.onmessage = (ev) => {
        try {
          const m = JSON.parse(ev.data) as Metrics;
          setLive(m);
          setHistory((h) => {
            if (h.length && h[h.length - 1].ts === m.ts) return h;
            const n = h.length >= HISTORY_MAX ? h.slice(h.length - HISTORY_MAX + 1) : h.slice();
            n.push(m);
            return n;
          });
        } catch {
          /* 忽略坏帧 */
        }
      };
      es.onerror = () => {
        setConnected(false);
        es?.close();
        timer = setTimeout(open, 3000);
      };
    };
    open();
    return () => {
      clearTimeout(timer);
      es?.close();
    };
  }, []);

  const value = useMemo(
    () => ({ overview, live: live ?? overview?.metrics ?? null, history, error, connected, refresh }),
    [overview, live, history, error, connected, refresh],
  );
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}

export function useData() {
  const v = useContext(Ctx);
  if (!v) throw new Error("useData 必须在 DataProvider 内使用");
  return v;
}

/* ---------- 专业模式 ----------
 * 大部分用户只想「装好、能玩」：默认隐藏 IOPS、缓存细节、性能 / 硬盘 / 日志页等专业信息。
 * 打开后显示全部（存在本机浏览器里，所有组件通过事件同步）。 */
const PRO_KEY = "gv-pro";
const PRO_EVENT = "gv-pro-change";

export function useProMode(): [boolean, (v: boolean) => void] {
  const read = () => {
    try {
      return localStorage.getItem(PRO_KEY) === "1";
    } catch {
      return false;
    }
  };
  const [pro, setPro] = useState(read);
  useEffect(() => {
    const fn = () => setPro(read());
    addEventListener(PRO_EVENT, fn);
    return () => removeEventListener(PRO_EVENT, fn);
  }, []);
  const set = (v: boolean) => {
    try {
      localStorage.setItem(PRO_KEY, v ? "1" : "0");
    } catch {
      /* 隐私模式 */
    }
    setPro(v);
    dispatchEvent(new Event(PRO_EVENT));
  };
  return [pro, set];
}

/* ---------- 深浅色 ---------- */
export type ThemeMode = "auto" | "light" | "dark";

export function useTheme(): [ThemeMode, (m: ThemeMode) => void, boolean] {
  const [mode, setMode] = useState<ThemeMode>(() => {
    try {
      return (localStorage.getItem("gv-theme") as ThemeMode) || "auto";
    } catch {
      return "auto";
    }
  });
  const [systemDark, setSystemDark] = useState(() => matchMedia("(prefers-color-scheme: dark)").matches);
  useEffect(() => {
    const mq = matchMedia("(prefers-color-scheme: dark)");
    const fn = (e: MediaQueryListEvent) => setSystemDark(e.matches);
    mq.addEventListener("change", fn);
    return () => mq.removeEventListener("change", fn);
  }, []);
  const dark = mode === "dark" || (mode === "auto" && systemDark);
  useEffect(() => {
    document.documentElement.classList.toggle("dark", dark);
  }, [dark]);
  const set = (m: ThemeMode) => {
    setMode(m);
    try {
      localStorage.setItem("gv-theme", m);
    } catch {
      /* 隐私模式 */
    }
  };
  return [mode, set, dark];
}

/** 读取 CSS 变量（图表配色随深浅色变化） */
export function cssVar(name: string) {
  return getComputedStyle(document.documentElement).getPropertyValue(name).trim();
}

/* ---------- 时间范围历史：实时用 SSE 缓冲，1 小时 / 24 小时走后端聚合 ---------- */
export type Range = "live" | "1h" | "24h";
export function useRangeHistory(range: Range): Metrics[] {
  const { history } = useData();
  const [remote, setRemote] = useState<Metrics[]>([]);
  useEffect(() => {
    if (range === "live") return;
    let alive = true;
    const load = () =>
      api
        .history(range)
        .then((r) => alive && setRemote(r.items))
        .catch(() => alive && setRemote([]));
    load();
    const t = setInterval(load, 60_000);
    return () => {
      alive = false;
      clearInterval(t);
    };
  }, [range]);
  return range === "live" ? history : remote.length ? remote : history;
}

export function timeLabel(ts: number, range: Range) {
  const d = new Date(ts * 1000);
  const p = (n: number) => String(n).padStart(2, "0");
  return range === "live" ? `${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}` : `${p(d.getHours())}:${p(d.getMinutes())}`;
}
