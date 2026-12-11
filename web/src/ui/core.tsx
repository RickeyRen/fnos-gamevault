import { animate, motion, useMotionValue, useTransform, type HTMLMotionProps } from "motion/react";
import { humanError } from "../lib/errors";
import { forwardRef, useEffect, useState, type ButtonHTMLAttributes, type ReactNode } from "react";
import { cn } from "../lib/format";

/* ---------- 动效预设：苹果式弹簧 ---------- */
export const spring = { type: "spring", stiffness: 380, damping: 32, mass: 0.8 } as const;
export const softSpring = { type: "spring", stiffness: 160, damping: 22 } as const;

export const stagger = {
  hidden: {},
  show: { transition: { staggerChildren: 0.055, delayChildren: 0.04 } },
};
export const rise = {
  hidden: { opacity: 0, y: 14, scale: 0.985, filter: "blur(6px)" },
  show: { opacity: 1, y: 0, scale: 1, filter: "blur(0px)", transition: softSpring },
};

/* ---------- 玻璃卡片 ---------- */
type CardProps = HTMLMotionProps<"div"> & { strong?: boolean; hover?: boolean; pad?: boolean };
export const Card = forwardRef<HTMLDivElement, CardProps>(function Card(
  { className, strong, hover, pad = true, children, ...rest },
  ref,
) {
  return (
    <motion.div
      ref={ref}
      variants={rise}
      whileHover={hover ? { y: -3, transition: spring } : undefined}
      className={cn(strong ? "glass-strong" : "glass", "rounded-[26px]", pad && "p-5", className)}
      {...rest}
    >
      {children}
    </motion.div>
  );
});

export function CardTitle({ children, right, sub }: { children: ReactNode; right?: ReactNode; sub?: ReactNode }) {
  return (
    <div className="mb-3 flex items-start justify-between gap-3">
      <div className="min-w-0">
        <div className="text-[15px] font-semibold tracking-[-0.01em]">{children}</div>
        {sub && <div className="mt-0.5 text-[12px] text-label-2">{sub}</div>}
      </div>
      {right}
    </div>
  );
}

export const Caption = ({ children, className, style }: { children: ReactNode; className?: string; style?: React.CSSProperties }) => (
  <div className={cn("text-[12px] font-semibold text-label-2", className)} style={style}>
    {children}
  </div>
);

/* ---------- 数字滚动 ---------- */
export function AnimatedNumber({ value, decimals = 0, className }: { value: number; decimals?: number; className?: string }) {
  const mv = useMotionValue(value);
  const text = useTransform(mv, (v) => v.toLocaleString("zh-CN", { minimumFractionDigits: decimals, maximumFractionDigits: decimals }));
  useEffect(() => {
    const c = animate(mv, value, { type: "spring", stiffness: 90, damping: 20 });
    return () => c.stop();
  }, [value, mv]);
  return <motion.span className={cn("tnum", className)}>{text}</motion.span>;
}

/** 大号指标：数值 + 单位 */
export function Stat({ value, unit, decimals = 0, size = 32, className }: { value: number; unit?: string; decimals?: number; size?: number; className?: string }) {
  return (
    <div className={cn("flex items-baseline gap-1 font-bold tracking-[-0.03em]", className)} style={{ fontSize: size }}>
      <AnimatedNumber value={value} decimals={decimals} />
      {unit && <span className="text-[0.45em] font-semibold tracking-normal text-label-2">{unit}</span>}
    </div>
  );
}

/* ---------- 按钮 ---------- */
type BtnVariant = "primary" | "secondary" | "ghost" | "danger";
const btnStyles: Record<BtnVariant, string> = {
  primary:
    "text-white bg-[linear-gradient(180deg,#3d8bff,#0a66d8)] shadow-[inset_0_1px_0_rgba(255,255,255,.45),0_4px_14px_rgba(10,102,216,.32)]",
  secondary: "glass text-label",
  ghost: "text-accent-ink hover:bg-fill",
  danger: "text-white bg-[linear-gradient(180deg,#ff6259,#e5281d)] shadow-[inset_0_1px_0_rgba(255,255,255,.4),0_4px_14px_rgba(229,40,29,.3)]",
};
type BtnProps = Omit<ButtonHTMLAttributes<HTMLButtonElement>, "onAnimationStart" | "onDrag" | "onDragStart" | "onDragEnd"> & {
  variant?: BtnVariant;
  size?: "sm" | "md";
  icon?: ReactNode;
  loading?: boolean;
};
export function Button({ variant = "secondary", size = "md", icon, loading, className, children, disabled, ...rest }: BtnProps) {
  return (
    <motion.button
      whileTap={{ scale: 0.96 }}
      whileHover={{ scale: disabled ? 1 : 1.02 }}
      transition={spring}
      disabled={disabled || loading}
      className={cn(
        "inline-flex select-none items-center justify-center gap-1.5 rounded-full font-semibold whitespace-nowrap disabled:opacity-45",
        size === "sm" ? "h-8 px-3 text-[12.5px]" : "h-9 px-4 text-[13px]",
        btnStyles[variant],
        className,
      )}
      {...rest}
    >
      {loading ? <Spinner /> : icon}
      {children}
    </motion.button>
  );
}

export const Spinner = ({ className }: { className?: string }) => (
  <motion.span
    className={cn("inline-block h-3.5 w-3.5 rounded-full border-2 border-current border-t-transparent", className)}
    animate={{ rotate: 360 }}
    transition={{ repeat: Infinity, duration: 0.8, ease: "linear" }}
  />
);

/* ---------- 分段控件（选中胶囊带共享布局动画） ---------- */
export function Segmented<T extends string>({ value, onChange, options, id, size = "md" }: { value: T; onChange: (v: T) => void; options: { value: T; label: ReactNode }[]; id: string; size?: "sm" | "md" }) {
  return (
    <div role="tablist" className="glass inline-flex rounded-full p-[3px]">
      {options.map((o) => {
        const on = o.value === value;
        return (
          <button
            key={o.value}
            role="tab"
            aria-selected={on}
            onClick={() => onChange(o.value)}
            className={cn("relative rounded-full font-medium transition-colors", size === "sm" ? "h-7 px-3 text-[12px]" : "h-[30px] px-3.5 text-[13px]", on ? "text-label" : "text-label-2 hover:text-label")}
          >
            {on && (
              <motion.span
                layoutId={`seg-${id}`}
                transition={spring}
                className="absolute inset-0 rounded-full bg-white shadow-[0_1px_3px_rgba(0,0,0,.14)] dark:bg-white/18 dark:shadow-[inset_0_1px_0_rgba(255,255,255,.18)]"
              />
            )}
            <span className="relative">{o.label}</span>
          </button>
        );
      })}
    </div>
  );
}

/* ---------- 徽章 / 状态点 ---------- */
const tone = {
  green: "text-green-ink bg-[color-mix(in_srgb,var(--green)_16%,transparent)]",
  orange: "text-orange-ink bg-[color-mix(in_srgb,var(--orange)_18%,transparent)]",
  red: "text-red-ink bg-[color-mix(in_srgb,var(--red)_15%,transparent)]",
  blue: "text-accent-ink bg-[color-mix(in_srgb,var(--accent)_15%,transparent)]",
  gray: "text-label-2 bg-fill",
  indigo: "text-indigo bg-[color-mix(in_srgb,var(--indigo)_16%,transparent)]",
};
export type Tone = keyof typeof tone;
export const Badge = ({ t = "gray", children, className }: { t?: Tone; children: ReactNode; className?: string }) => (
  <span className={cn("inline-flex items-center gap-1 rounded-full px-2.5 py-[3px] text-[11.5px] font-semibold whitespace-nowrap", tone[t], className)}>{children}</span>
);

export function LiveDot({ on = true, color = "var(--green)" }: { on?: boolean; color?: string }) {
  return (
    <span className="relative inline-flex h-2 w-2">
      {on && (
        <motion.span
          className="absolute inset-0 rounded-full"
          style={{ background: color }}
          animate={{ scale: [1, 2.4], opacity: [0.6, 0] }}
          transition={{ repeat: Infinity, duration: 1.6, ease: "easeOut" }}
        />
      )}
      <span className="relative inline-flex h-2 w-2 rounded-full" style={{ background: on ? color : "var(--label-3)" }} />
    </span>
  );
}

/* ---------- 进度条（宽度弹簧过渡） ---------- */
export function Bar({ pct, color = "var(--accent)", h = 6, className }: { pct: number; color?: string; h?: number; className?: string }) {
  return (
    <div className={cn("overflow-hidden rounded-full bg-fill", className)} style={{ height: h }}>
      <motion.div
        className="h-full rounded-full"
        style={{ background: color }}
        initial={{ width: 0 }}
        animate={{ width: `${Math.min(100, Math.max(0, pct))}%` }}
        transition={softSpring}
      />
    </div>
  );
}

/* ---------- 空状态 / 加载骨架 ---------- */
export function Empty({ icon, title, children }: { icon?: ReactNode; title: string; children?: ReactNode }) {
  return (
    <div className="flex flex-col items-center justify-center gap-2 py-10 text-center">
      {icon && <div className="text-label-3">{icon}</div>}
      <div className="text-[14px] font-semibold">{title}</div>
      {children && <div className="max-w-sm text-[12.5px] text-label-2">{children}</div>}
    </div>
  );
}

/** 页面数据读取失败：说清楚原因并给重试按钮，不要一直转骨架 */
export function LoadError({ error, onRetry }: { error: string; onRetry: () => void }) {
  return (
    <Card>
      <Empty title="数据没加载出来">
        {humanError(error).text}
        {humanError(error).hint && <div className="mt-1">{humanError(error).hint}</div>}
        <div className="mt-3">
          <Button size="sm" onClick={onRetry}>
            重试
          </Button>
        </div>
      </Empty>
    </Card>
  );
}

export function Skeleton({ className }: { className?: string }) {
  return (
    <motion.div
      className={cn("rounded-xl bg-fill", className)}
      animate={{ opacity: [0.5, 1, 0.5] }}
      transition={{ repeat: Infinity, duration: 1.4 }}
    />
  );
}

/* ---------- 输入框 ---------- */
export function Field({ label, children, hint }: { label: string; children: ReactNode; hint?: string }) {
  return (
    <label className="flex flex-col gap-1.5">
      <span className="text-[12px] font-semibold text-label-2">{label}</span>
      {children}
      {hint && <span className="text-[11.5px] text-label-3">{hint}</span>}
    </label>
  );
}
export const inputCls =
  "h-9 rounded-[11px] border border-sep bg-[var(--glass-strong)] px-3 text-[13px] pointer-coarse:h-10 pointer-coarse:text-[16px] text-label outline-none transition focus:border-accent focus:shadow-[0_0_0_3px_color-mix(in_srgb,var(--accent)_25%,transparent)]";

/** 页面容器：子元素依次浮现 */
export function Page({ children, className }: { children: ReactNode; className?: string }) {
  return (
    <motion.div variants={stagger} initial="hidden" animate="show" className={cn("flex flex-col gap-3.5", className)}>
      {children}
    </motion.div>
  );
}

/** 复制到剪贴板按钮 */
export function useCopy() {
  const [copied, setCopied] = useState(false);
  const copy = async (s: string) => {
    try {
      await navigator.clipboard.writeText(s);
    } catch {
      const ta = document.createElement("textarea");
      ta.value = s;
      document.body.appendChild(ta);
      ta.select();
      document.execCommand("copy");
      ta.remove();
    }
    setCopied(true);
    setTimeout(() => setCopied(false), 1600);
  };
  return { copied, copy };
}
