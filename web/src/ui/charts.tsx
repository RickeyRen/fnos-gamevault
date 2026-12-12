import * as echarts from "echarts/core";
import { BarChart, LineChart, PieChart, ScatterChart } from "echarts/charts";
import { GridComponent, TooltipComponent, MarkLineComponent, PolarComponent } from "echarts/components";
import { CanvasRenderer } from "echarts/renderers";
import { motion } from "motion/react";
import { useEffect, useMemo, useReducer, useRef } from "react";
import type { EChartsOption } from "echarts";
import { cssVar } from "../lib/store";
import { softSpring } from "./core";

echarts.use([LineChart, BarChart, PieChart, ScatterChart, GridComponent, TooltipComponent, MarkLineComponent, PolarComponent, CanvasRenderer]);

/** 深浅色切换时让图表重绘 */
function useThemeKey() {
  const ref = useRef(document.documentElement.classList.contains("dark"));
  const [, force] = useReducerForce();
  useEffect(() => {
    const mo = new MutationObserver(() => {
      const d = document.documentElement.classList.contains("dark");
      if (d !== ref.current) {
        ref.current = d;
        force();
      }
    });
    mo.observe(document.documentElement, { attributes: true, attributeFilter: ["class"] });
    return () => mo.disconnect();
  }, [force]);
  return ref.current;
}
function useReducerForce() {
  return useReducer((x: number) => x + 1, 0);
}

/** 通用 ECharts 容器：自适应尺寸、按需增量更新 */
export function EChart({ option, height = 200, className }: { option: EChartsOption; height?: number; className?: string }) {
  const el = useRef<HTMLDivElement>(null);
  const chart = useRef<echarts.ECharts | null>(null);
  const dark = useThemeKey();

  useEffect(() => {
    if (!el.current) return;
    chart.current = echarts.init(el.current, undefined, { renderer: "canvas" });
    const ro = new ResizeObserver(() => chart.current?.resize());
    ro.observe(el.current);
    return () => {
      ro.disconnect();
      chart.current?.dispose();
      chart.current = null;
    };
  }, []);

  useEffect(() => {
    chart.current?.setOption(option, { notMerge: false, lazyUpdate: true });
  }, [option, dark]);

  return <div ref={el} className={className} style={{ height, width: "100%" }} />;
}

/* ---------- 共用样式 ---------- */
export const tooltipStyle = () => ({
  trigger: "axis" as const,
  backgroundColor: cssVar("--glass-strong"),
  borderColor: cssVar("--glass-border"),
  borderWidth: 1,
  padding: [8, 12],
  extraCssText: "backdrop-filter:blur(30px) saturate(180%);border-radius:14px;box-shadow:0 8px 24px rgba(0,0,0,.15);",
  textStyle: { color: cssVar("--label"), fontSize: 12, fontFamily: "inherit" },
  axisPointer: { type: "line" as const, lineStyle: { color: cssVar("--label-3"), width: 1 } },
});

const grad = (c: string, a1 = 0.42, a2 = 0) =>
  new echarts.graphic.LinearGradient(0, 0, 0, 1, [
    { offset: 0, color: hexA(c, a1) },
    { offset: 1, color: hexA(c, a2) },
  ]);

export function hexA(hex: string, a: number) {
  const h = hex.replace("#", "");
  if (h.length !== 6) return hex;
  const n = parseInt(h, 16);
  return `rgba(${(n >> 16) & 255},${(n >> 8) & 255},${n & 255},${a})`;
}

export interface Series {
  name: string;
  data: number[];
  color: string; // hex
  area?: boolean;
}

/** 平滑面积图（「股票」风格） */
export function AreaChart({
  series,
  labels,
  height = 200,
  unit = "",
  yFormatter,
  showY = true,
}: {
  series: Series[];
  labels: string[];
  height?: number;
  unit?: string;
  yFormatter?: (v: number) => string;
  showY?: boolean;
}) {
  const dark = document.documentElement.classList.contains("dark");
  const option = useMemo<EChartsOption>(
    () => ({
      animationDuration: 900,
      animationEasing: "cubicOut",
      animationDurationUpdate: 300,
      grid: { left: 4, right: showY ? 44 : 4, top: 10, bottom: 22 },
      tooltip: {
        ...tooltipStyle(),
        valueFormatter: (v) => (yFormatter ? yFormatter(Number(v)) : `${Number(v).toFixed(1)} ${unit}`),
      },
      xAxis: {
        type: "category",
        boundaryGap: false,
        data: labels,
        axisLine: { show: false },
        axisTick: { show: false },
        axisLabel: { color: cssVar("--chart-axis"), fontSize: 10, interval: Math.max(0, Math.floor(labels.length / 4) - 1), hideOverlap: true },
      },
      yAxis: {
        type: "value",
        position: "right",
        show: showY,
        splitNumber: 3,
        min: 0,
        minInterval: 1,
        splitLine: { lineStyle: { color: cssVar("--chart-grid"), type: [2, 4] } },
        axisLabel: { color: cssVar("--chart-axis"), fontSize: 10, formatter: (v: number) => (yFormatter ? yFormatter(v) : `${v}`) },
      },
      series: series.map((s) => ({
        name: s.name,
        type: "line",
        smooth: 0.35,
        showSymbol: false,
        symbolSize: 9,
        emphasis: { focus: "none", itemStyle: { borderWidth: 2.5, borderColor: s.color, color: dark ? "#1c1c1e" : "#fff" } },
        lineStyle: { width: 2.6, color: s.color, shadowColor: hexA(s.color, 0.35), shadowBlur: 10, shadowOffsetY: 4 },
        itemStyle: { color: s.color },
        areaStyle: s.area === false ? undefined : { color: grad(s.color, dark ? 0.36 : 0.32) },
        data: s.data,
      })),
    }),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [series, labels, dark, showY, unit],
  );
  return <EChart option={option} height={height} />;
}

/** 圆角柱状图（「健康」风格） */
export function BarsChart({
  data,
  labels,
  color,
  height = 180,
  unit = "",
  horizontal = false,
  colors,
}: {
  data: number[];
  labels: string[];
  color: string;
  height?: number;
  unit?: string;
  horizontal?: boolean;
  colors?: string[];
}) {
  const dark = document.documentElement.classList.contains("dark");
  const option = useMemo<EChartsOption>(() => {
    const cat = {
      type: "category" as const,
      data: labels,
      axisLine: { show: false },
      axisTick: { show: false },
      axisLabel: { color: cssVar("--chart-axis"), fontSize: 11, width: horizontal ? 104 : undefined, overflow: "truncate" as const },
    };
    const val = {
      type: "value" as const,
      splitNumber: 3,
      splitLine: { lineStyle: { color: cssVar("--chart-grid"), type: [2, 4] as number[] } },
      axisLabel: { color: cssVar("--chart-axis"), fontSize: 10 },
    };
    return {
      animationDuration: 900,
      animationEasing: "elasticOut",
      animationDelay: (i: number) => i * 40,
      grid: horizontal ? { left: 118, right: 24, top: 6, bottom: 6 } : { left: 4, right: 36, top: 10, bottom: 24 },
      tooltip: { ...tooltipStyle(), axisPointer: { type: "shadow", shadowStyle: { color: cssVar("--fill") } }, valueFormatter: (v) => `${v} ${unit}` },
      xAxis: horizontal ? { ...val, show: false } : cat,
      yAxis: horizontal ? { ...cat, inverse: true } : { ...val, position: "right" },
      series: [
        {
          type: "bar",
          barMaxWidth: horizontal ? 14 : 22,
          data: data.map((v, i) => ({
            value: v,
            itemStyle: {
              borderRadius: horizontal ? [0, 7, 7, 0] : [7, 7, 3, 3],
              color: new echarts.graphic.LinearGradient(horizontal ? 1 : 0, horizontal ? 0 : 0, 0, horizontal ? 0 : 1, [
                { offset: 0, color: colors?.[i] ?? color },
                { offset: 1, color: hexA(colors?.[i] ?? color, dark ? 0.55 : 0.6) },
              ]),
            },
          })),
        },
      ],
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [data, labels, color, colors, dark, horizontal, unit]);
  return <EChart option={option} height={height} />;
}

/** 环形图（按状态分布） */
export function DonutChart({ items, height = 190, center, caption }: { items: { name: string; value: number; color: string }[]; height?: number; center?: string; caption?: string }) {
  const parts = items.filter((i) => i.value > 0).length;
  const option = useMemo<EChartsOption>(
    () => ({
      animationDuration: 1100,
      animationEasing: "cubicOut",
      tooltip: { ...tooltipStyle(), trigger: "item" },
      series: [
        {
          type: "pie",
          radius: ["66%", "88%"],
          // 只有一类时不要分段缺口，否则看着像断了一截
          padAngle: parts > 1 ? 3 : 0,
          itemStyle: { borderRadius: parts > 1 ? 8 : 0 },
          label: { show: false },
          emphasis: { scale: true, scaleSize: 5, label: { show: false } },
          data: items.map((i) => ({ name: i.name, value: i.value, itemStyle: { color: i.color } })),
        },
      ],
    }),
    [items, parts],
  );
  return (
    <div className="relative">
      <EChart option={option} height={height} />
      {center && (
        // 中心数字用 HTML 叠上去：字号、字体和页面一致，也能带一行说明
        <div className="pointer-events-none absolute inset-0 grid place-content-center text-center">
          <div className="text-[30px] font-bold leading-none tracking-[-0.03em] tnum">{center}</div>
          {caption && <div className="mt-1 text-[12px] text-label-2">{caption}</div>}
        </div>
      )}
    </div>
  );
}

/* ---------- 「健身」三环（SVG + 弹簧描边动画，最贴近苹果原生） ---------- */
export interface Ring {
  pct: number; // 0~100
  from: string;
  to: string;
  label: string;
}
export function ActivityRings({ rings, size = 170, stroke = 16, gap = 3 }: { rings: Ring[]; size?: number; stroke?: number; gap?: number }) {
  const c = size / 2;
  return (
    <svg width={size} height={size} viewBox={`0 0 ${size} ${size}`} role="img" aria-label={rings.map((r) => `${r.label} ${Math.round(r.pct)}%`).join("，")}>
      <defs>
        {rings.map((r, i) => (
          <linearGradient key={i} id={`ring-g-${i}`} x1="0" y1="0" x2="1" y2="1">
            <stop offset="0" stopColor={r.from} />
            <stop offset="1" stopColor={r.to} />
          </linearGradient>
        ))}
      </defs>
      {rings.map((r, i) => {
        const radius = c - stroke / 2 - i * (stroke + gap);
        const len = 2 * Math.PI * radius;
        const p = Math.max(0.001, Math.min(1, r.pct / 100));
        return (
          <g key={i} transform={`rotate(-90 ${c} ${c})`}>
            <circle cx={c} cy={c} r={radius} fill="none" stroke={hexA(r.from, 0.17)} strokeWidth={stroke} />
            <motion.circle
              cx={c}
              cy={c}
              r={radius}
              fill="none"
              stroke={`url(#ring-g-${i})`}
              strokeWidth={stroke}
              strokeLinecap="round"
              strokeDasharray={len}
              initial={{ strokeDashoffset: len }}
              animate={{ strokeDashoffset: len * (1 - p) }}
              transition={{ ...softSpring, delay: 0.15 + i * 0.12 }}
              style={{ filter: `drop-shadow(0 0 6px ${hexA(r.from, 0.35)})` }}
            />
          </g>
        );
      })}
    </svg>
  );
}

/* ---------- 迷你柱（玩家卡片里用，纯 SVG，逐根弹出） ---------- */
export function MiniBars({ values, color, height = 56, bars = 20 }: { values: number[]; color: string; height?: number; bars?: number }) {
  const v = values.slice(-bars);
  while (v.length < bars) v.unshift(0);
  const max = Math.max(1, ...v);
  const w = 100 / bars;
  return (
    <svg viewBox={`0 0 100 ${height}`} preserveAspectRatio="none" width="100%" height={height} aria-hidden="true">
      {v.map((x, i) => {
        const h = Math.max(3, (x / max) * (height - 2));
        return (
          <motion.rect
            key={i}
            x={i * w + w * 0.18}
            width={w * 0.64}
            rx={1.6}
            fill={color}
            opacity={0.35 + (0.65 * i) / bars}
            initial={{ height: 0, y: height }}
            animate={{ height: h, y: height - h }}
            transition={softSpring}
          />
        );
      })}
    </svg>
  );
}

/* ---------- 存储构成条（「iPhone 储存空间」风格） ---------- */
export function StackBar({ segments, total, height = 22 }: { segments: { key: string; bytes: number; color: string; label: string }[]; total: number; height?: number }) {
  return (
    <div className="flex gap-[2px] overflow-hidden rounded-[8px] bg-fill" style={{ height }}>
      {segments.map((s, i) =>
        s.bytes > 0 ? (
          <motion.div
            key={s.key}
            title={s.label}
            className="h-full first:rounded-l-[8px]"
            style={{ background: `linear-gradient(180deg, color-mix(in srgb, ${s.color} 78%, white), ${s.color})` }}
            initial={{ width: 0 }}
            animate={{ width: `${Math.max(0.6, (s.bytes / Math.max(1, total)) * 100)}%` }}
            transition={{ ...softSpring, delay: 0.1 + i * 0.06 }}
          />
        ) : null,
      )}
    </div>
  );
}
