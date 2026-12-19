import { useState } from "react";
import { cn } from "../lib/format";

/**
 * 玩家头像：有 Steam 头像（连接脚本从玩家电脑本机缓存传上来）就用，没有就是实心色块 + 首字母。
 * 外圈活动环：离线灰色；在线是玩家自己的颜色；正在读盘时一段亮弧在转，读得越快转得越快。
 */
export function PlayerAvatar({
  name,
  color,
  src,
  online,
  rateMbs = 0,
  size = 44,
  ring = true,
  className,
  style,
}: {
  name: string;
  color: string;
  src?: string;
  /** undefined：不显示在线状态（只画头像） */
  online?: boolean;
  rateMbs?: number;
  size?: number;
  ring?: boolean;
  className?: string;
  style?: React.CSSProperties;
}) {
  const [broken, setBroken] = useState<string | null>(null);
  const showImg = !!src && broken !== src;
  const stroke = size >= 40 ? 3 : 2.5;
  const gap = ring ? stroke + 1.5 : 0;
  const inner = size - gap * 2;
  const r = (size - stroke) / 2;
  const c = 2 * Math.PI * r;
  const reading = !!online && rateMbs >= 1;
  // 1 MB/s 约 2.4 秒一圈，1 GB/s 约 0.6 秒一圈
  const dur = Math.max(0.6, 2.4 - Math.log10(Math.max(1, rateMbs)) * 0.6);
  const dim = online === false;
  const title = online === undefined ? name : `${name} · ${reading ? `正在读盘 ${rateMbs >= 100 ? Math.round(rateMbs) : rateMbs.toFixed(1)} MB/s` : online ? "在线" : "电脑没开"}`;
  return (
    <span className={cn("relative inline-grid shrink-0 place-items-center rounded-full", className)} style={{ width: size, height: size, ...style }} title={title}>
      {ring && online !== undefined && (
        <svg className="pointer-events-none absolute inset-0" width={size} height={size} viewBox={`0 0 ${size} ${size}`} aria-hidden>
          <circle cx={size / 2} cy={size / 2} r={r} fill="none" strokeWidth={stroke} stroke={dim ? "var(--sep)" : color} strokeOpacity={dim ? 1 : reading ? 0.25 : 1} />
          {reading && (
            <circle
              cx={size / 2}
              cy={size / 2}
              r={r}
              fill="none"
              strokeWidth={stroke}
              stroke={color}
              strokeLinecap="round"
              strokeDasharray={`${c * 0.3} ${c}`}
              style={{ transformOrigin: "50% 50%", animation: `gv-spin ${dur.toFixed(2)}s linear infinite` }}
            />
          )}
        </svg>
      )}
      <span
        className={cn("grid place-items-center overflow-hidden rounded-full font-bold text-white transition-[filter,opacity] duration-500", dim && "opacity-60 grayscale-[60%]")}
        style={{ width: inner, height: inner, background: color, fontSize: Math.round(inner * 0.42) }}
      >
        {showImg ? (
          <img src={src} alt="" className="h-full w-full object-cover" draggable={false} onError={() => setBroken(src!)} />
        ) : (
          name.slice(0, 1).toUpperCase()
        )}
      </span>
    </span>
  );
}
