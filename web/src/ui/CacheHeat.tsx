import { useEffect, useRef, useState } from "react";
import type { Range } from "../lib/store";
import type { Metrics, Overview } from "../lib/types";

/* 缓存命中热力格：上面一条「此刻」（按每秒真实的命中 / 未命中次数点亮格子），下面是时间热力格（一格 = 一个采样点）。
   格子位置不代表磁盘位置：内核不提供「哪一段数据命中了」，这里只画次数和比例，都是真实计数。 */

export type CacheSource = "bcache" | "zfs";
type Sample = { hit: number; miss: number };

const HIT: [number, number, number] = [48, 209, 88]; // #30d158
const MISS: [number, number, number] = [255, 159, 10]; // #ff9f0a

/** 游戏盘在哪种存储上，就看哪种缓存 */
export function cacheSource(o: Overview | null, live: Metrics | null): CacheSource | null {
  const base = o?.storage.volumes.find((v) => v.role === "base");
  const io = live?.cache_io;
  if (base?.engine === "zfs" && (io?.zfs || live?.zfs_arc)) return "zfs";
  if (io?.bcache || live?.bcaches.length) return "bcache";
  if (io?.zfs || live?.zfs_arc) return "zfs";
  return null;
}

export function cacheSample(m: Metrics | null | undefined, src: CacheSource): Sample | null {
  const io = m?.cache_io;
  if (!io) return null;
  if (src === "bcache") return io.bcache ? { hit: io.bcache.hit, miss: io.bcache.miss } : null;
  return io.zfs ? { hit: io.zfs.mem + io.zfs.l2, miss: io.zfs.miss } : null;
}

function cssVar(name: string) {
  return getComputedStyle(document.documentElement).getPropertyValue(name).trim() || "rgba(120,120,128,.12)";
}

function fitCanvas(c: HTMLCanvasElement) {
  const r = c.getBoundingClientRect();
  const p = devicePixelRatio || 1;
  if (c.width !== Math.round(r.width * p) || c.height !== Math.round(r.height * p)) {
    c.width = Math.round(r.width * p);
    c.height = Math.round(r.height * p);
  }
  const x = c.getContext("2d")!;
  x.setTransform(p, 0, 0, p, 0, 0);
  return { x, w: r.width, h: r.height };
}

/** 命中率 → 颜色：40% 及以下全橙，100% 全绿 */
function ratioColor(r: number, a: number) {
  const t = Math.max(0, Math.min(1, (r - 0.4) / 0.6));
  const c = MISS.map((v, i) => Math.round(v + (HIT[i] - v) * t));
  return `rgba(${c[0]},${c[1]},${c[2]},${a})`;
}

const fmtN = (n: number) => (n >= 10000 ? `${(n / 1000).toFixed(0)}k` : n >= 1000 ? `${(n / 1000).toFixed(1)}k` : `${Math.round(n)}`);

/* ---------- 此刻：按真实次数闪烁 ---------- */
function LiveStrip({ sample, ts, rows }: { sample: Sample | null; ts: number; rows: number }) {
  const ref = useRef<HTMLCanvasElement>(null);
  const st = useRef({ pending: [] as number[], flash: new Float32Array(0), kind: new Int8Array(0), cols: 0, unit: 1 });

  // 每来一秒新数据：按次数排队要点亮的格子（每秒最多点亮约 100 格，次数多时一格代表多次）
  useEffect(() => {
    if (!sample) return;
    const n = sample.hit + sample.miss;
    const unit = Math.max(1, Math.ceil(n / 100));
    st.current.unit = unit;
    const q: number[] = [];
    for (let i = 0; i < Math.round(sample.hit / unit); i++) q.push(1);
    for (let i = 0; i < Math.round(sample.miss / unit); i++) q.push(-1);
    for (let i = q.length - 1; i > 0; i--) {
      const j = Math.floor(Math.random() * (i + 1));
      [q[i], q[j]] = [q[j], q[i]];
    }
    st.current.pending = q;
  }, [ts]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    let raf = 0;
    let empty = cssVar("--fill");
    let tick = 0;
    const draw = () => {
      raf = requestAnimationFrame(draw);
      const c = ref.current;
      if (!c || document.hidden) return;
      if (++tick % 60 === 0) empty = cssVar("--fill");
      const { x, w, h } = fitCanvas(c);
      const cell = h / rows;
      const cols = Math.max(1, Math.floor(w / cell));
      const s = st.current;
      if (s.cols !== cols) {
        s.cols = cols;
        s.flash = new Float32Array(cols * rows);
        s.kind = new Int8Array(cols * rows);
      }
      // 大约 1 秒内把这一秒的格子放完
      const take = Math.ceil(s.pending.length / 40);
      for (let k = 0; k < take && s.pending.length; k++) {
        const i = Math.floor(Math.random() * cols * rows);
        s.flash[i] = 1;
        s.kind[i] = s.pending.pop()!;
      }
      x.clearRect(0, 0, w, h);
      const off = (w - cols * cell) / 2;
      for (let i = 0; i < cols * rows; i++) {
        const cx = off + (i % cols) * cell;
        const cy = Math.floor(i / cols) * cell;
        x.fillStyle = empty;
        x.beginPath();
        x.roundRect(cx + 1, cy + 1, cell - 2, cell - 2, 1.5);
        x.fill();
        const f = s.flash[i];
        if (f > 0.03) {
          const col = s.kind[i] > 0 ? HIT : MISS;
          x.fillStyle = `rgba(${col[0]},${col[1]},${col[2]},${f})`;
          x.beginPath();
          x.roundRect(cx + 1, cy + 1, cell - 2, cell - 2, 1.5);
          x.fill();
          s.flash[i] = f * 0.982; // 约 3 秒余晖
        }
      }
    };
    raf = requestAnimationFrame(draw);
    return () => cancelAnimationFrame(raf);
  }, [rows]);

  return <canvas ref={ref} className="block w-full" style={{ height: rows * 8 }} aria-hidden="true" />;
}

/* ---------- 时间热力格：一格 = 一个采样点 ---------- */
// 每种时间范围的格子总数（= 后端保留的点数）和目标格子边长
const SLOTS: Record<Range, number> = { live: 180, "1h": 360, "24h": 1440 };
const CELL: Record<Range, number> = { live: 16, "1h": 13, "24h": 8 };

function useWidth(ref: React.RefObject<HTMLElement | null>) {
  const [w, setW] = useState(0);
  useEffect(() => {
    if (!ref.current) return;
    const ro = new ResizeObserver(([e]) => setW(e.contentRect.width));
    ro.observe(ref.current);
    return () => ro.disconnect();
  }, [ref]);
  return w;
}

function TimeGrid({ hist, src, range }: { hist: Metrics[]; src: CacheSource; range: Range }) {
  const ref = useRef<HTMLCanvasElement>(null);
  const box = useRef<HTMLDivElement>(null);
  const width = useWidth(box);
  // 列数按宽度算，行数刚好装下整个时间范围；时间从上往下、从左往右走，最新的在右下角
  const cols = Math.max(1, Math.floor(width / CELL[range]));
  const rows = Math.max(1, Math.ceil(SLOTS[range] / cols));
  const cell = width ? width / cols : CELL[range];
  const [tip, setTip] = useState<{ x: number; y: number; text: string } | null>(null);
  const data = useRef<({ ts: number; s: Sample | null } | null)[]>([]);
  const pts = hist.slice(-cols * rows).map((m) => ({ ts: m.ts, s: cacheSample(m, src) }));
  data.current = [...Array<null>(cols * rows - pts.length).fill(null), ...pts]; // 前面没数据的格子留空
  const geo = useRef({ cell: 0, rows: 1 });
  geo.current = { cell, rows };

  useEffect(() => {
    let raf = 0;
    let empty = cssVar("--fill");
    let tick = 0;
    const draw = () => {
      raf = requestAnimationFrame(draw);
      const c = ref.current;
      if (!c || document.hidden) return;
      if (++tick % 60 === 0) empty = cssVar("--fill");
      const { x, w, h } = fitCanvas(c);
      const d = data.current;
      const { cell, rows } = geo.current;
      const max = Math.max(1, ...d.map((p) => (p?.s ? p.s.hit + p.s.miss : 0)));
      x.clearRect(0, 0, w, h);
      const r = Math.min(3, cell / 4);
      const off = 0;
      d.forEach((p, i) => {
        const cx = off + Math.floor(i / rows) * cell;
        const cy = (i % rows) * cell;
        const n = p?.s ? p.s.hit + p.s.miss : 0;
        if (!p) {
          x.globalAlpha = 0.4; // 还没采到数据的时间段
          x.fillStyle = empty;
        } else x.fillStyle = n > 0 ? ratioColor(p.s!.hit / n, 0.28 + 0.72 * Math.sqrt(n / max)) : empty;
        x.beginPath();
        x.roundRect(cx + 1, cy + 1, cell - 2, cell - 2, r);
        x.fill();
        x.globalAlpha = 1;
      });
      // 实时模式：最新一格描边呼吸
      if (range === "live" && d.length) {
        const i = d.length - 1;
        const a = 1 - (Date.now() % 1000) / 1000;
        x.strokeStyle = `rgba(${HIT[0]},${HIT[1]},${HIT[2]},${a})`;
        x.lineWidth = 1.5;
        x.beginPath();
        x.roundRect(off + Math.floor(i / rows) * cell + 0.75, (i % rows) * cell + 0.75, cell - 1.5, cell - 1.5, r);
        x.stroke();
      }
    };
    raf = requestAnimationFrame(draw);
    return () => cancelAnimationFrame(raf);
  }, [range]);

  const onMove = (e: React.MouseEvent<HTMLCanvasElement>) => {
    const rect = e.currentTarget.getBoundingClientRect();
    const { cell, rows } = geo.current;
    const col = Math.floor((e.clientX - rect.left) / cell);
    const row = Math.floor((e.clientY - rect.top) / cell);
    const i = col * rows + row;
    const p = data.current[i];
    if (!p || col < 0 || row < 0 || row >= rows) return setTip(p === null ? { x: e.clientX - rect.left, y: e.clientY - rect.top, text: "这段时间还没有数据" } : null);
    const t = new Date(p.ts * 1000);
    const hh = (n: number) => String(n).padStart(2, "0");
    const when = range === "live" ? `${hh(t.getHours())}:${hh(t.getMinutes())}:${hh(t.getSeconds())}` : `${hh(t.getHours())}:${hh(t.getMinutes())}`;
    const n = p.s ? p.s.hit + p.s.miss : 0;
    const per = range === "live" ? "" : range === "1h" ? "（10 秒平均）" : "（1 分钟平均）";
    setTip({
      x: e.clientX - rect.left,
      y: e.clientY - rect.top,
      text: n ? `${when} · 命中 ${Math.round((p.s!.hit / n) * 100)}% · 每秒 ${fmtN(n)} 次${per}` : `${when} · 没有读写`,
    });
  };

  return (
    <div ref={box} className="relative">
      <canvas ref={ref} className="block w-full cursor-crosshair" style={{ height: rows * cell }} onMouseMove={onMove} onMouseLeave={() => setTip(null)} aria-hidden="true" />
      {tip && (
        <div
          className="pointer-events-none absolute z-10 -translate-x-1/2 -translate-y-full whitespace-nowrap rounded-[8px] bg-black/80 px-2 py-1 text-[11.5px] text-white"
          style={{ left: tip.x, top: tip.y - 8 }}
        >
          {tip.text}
        </div>
      )}
    </div>
  );
}

/** 完整版：此刻 + 时间热力格 + 图例 */
export function CacheHeat({ live, hist, src, range, compact = false }: { live: Metrics | null; hist: Metrics[]; src: CacheSource; range: Range; compact?: boolean }) {
  const now = cacheSample(live, src);
  const n = now ? now.hit + now.miss : 0;
  const pct = now && n ? Math.round((now.hit / n) * 100) : null;
  const unit = Math.max(1, Math.ceil(n / 100));
  const span = { live: "最近 3 分钟 · 一格 1 秒", "1h": "最近 1 小时 · 一格 10 秒", "24h": "最近 24 小时 · 一格 1 分钟" }[range];
  return (
    <div>
      <div className="mb-2 flex flex-wrap items-baseline gap-x-4 gap-y-1">
        <span className="flex items-baseline gap-1">
          <span className="text-[34px] leading-none font-bold tracking-[-0.03em] tnum" style={{ color: pct == null ? undefined : ratioColor(pct / 100, 1) }}>
            {pct == null ? "—" : pct}
          </span>
          {pct != null && <span className="text-[15px] font-semibold text-label-2">%</span>}
        </span>
        <span className="text-[12.5px] text-label-2 tnum">
          {now ? (n ? `此刻每秒 ${fmtN(n)} 次 IO · 命中 ${fmtN(now.hit)} · 未命中 ${fmtN(now.miss)}` : "此刻没有读写") : "正在等第二个采样点…"}
        </span>
      </div>
      <LiveStrip sample={now} ts={live?.ts ?? 0} rows={compact ? 8 : 12} />
      {!compact && (
        <>
          <div className="mt-1 mb-3 flex justify-between text-[11px] text-label-3">
            <span>此刻 · 一格 ≈ {unit} 次 IO</span>
            <span className="flex items-center gap-2">
              <span className="inline-block h-2 w-2 rounded-[2px]" style={{ background: `rgb(${HIT})` }} /> 命中
              <span className="inline-block h-2 w-2 rounded-[2px]" style={{ background: `rgb(${MISS})` }} /> 未命中
            </span>
          </div>
          <TimeGrid hist={hist} src={src} range={range} />
          <div className="mt-2 flex flex-wrap items-center justify-between gap-2 text-[11px] text-label-3">
            <span>{span}</span>
            <span className="flex items-center gap-1.5">
              命中率低
              <span className="inline-block h-2 w-16 rounded-full" style={{ background: `linear-gradient(90deg, rgb(${MISS}), rgb(${HIT}))` }} />
              高 · 越亮读写越多
            </span>
          </div>
        </>
      )}
    </div>
  );
}
