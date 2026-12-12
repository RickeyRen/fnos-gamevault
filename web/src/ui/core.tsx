import { motion, type HTMLMotionProps } from "motion/react";
import NumberFlow from "@number-flow/react";
import { humanError } from "../lib/errors";
import { useState, type ButtonHTMLAttributes, type ChangeEvent, type InputHTMLAttributes, type ReactNode } from "react";
import { ChevronRight } from "lucide-react";
import { cn } from "../lib/format";
import { GlassButton, GlassTabs } from "../components/liquid-glass";
import { GlassInput } from "../components/liquid-glass/glass-input";
import { GlassSelect } from "../components/liquid-glass/glass-select";

/* ---------- 动效预设：苹果式弹簧 ---------- */
export const spring = { type: "spring", stiffness: 380, damping: 32, mass: 0.8 } as const;
export const softSpring = { type: "spring", stiffness: 160, damping: 22 } as const;

export const stagger = {
  hidden: {},
  show: { transition: { staggerChildren: 0.055, delayChildren: 0.04 } },
};
export const rise = {
  hidden: { opacity: 0, y: 14, scale: 0.985 },
  show: { opacity: 1, y: 0, scale: 1, transition: softSpring },
};

/* ---------- 卡片：实心面板 ----------
   玻璃只留给浮在内容上面的那一层（标签栏、按钮、切换、菜单、弹窗）。
   内容卡片做成实心，滚动时卡片从玻璃底下经过，玻璃的折射才看得出来。 */
type CardProps = HTMLMotionProps<"div"> & { strong?: boolean; hover?: boolean; pad?: boolean };
export function Card({ className, strong: _s, hover, pad = true, children, ...rest }: CardProps) {
  return (
    <motion.div
      className={cn("card rounded-[22px]", pad && "p-5", hover && "transition-transform duration-300 hover:-translate-y-[2px]", className)}
      {...rest}
    >
      {children}
    </motion.div>
  );
}

export function CardTitle({ children, right, sub }: { children: ReactNode; right?: ReactNode; sub?: ReactNode }) {
  return (
    <div className="mb-3 flex flex-wrap items-start justify-between gap-3">
      <div className="min-w-[10rem] flex-1">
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

/* ---------- 数字滚动：NumberFlow，数字变化时逐位滚动 ---------- */
export function AnimatedNumber({ value, decimals = 0, className }: { value: number; decimals?: number; className?: string }) {
  return (
    <NumberFlow
      className={cn("tnum", className)}
      value={Number.isFinite(value) ? value : 0}
      locales="zh-CN"
      format={{ minimumFractionDigits: decimals, maximumFractionDigits: decimals }}
      willChange
    />
  );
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

/* ---------- 按钮：Liquid Glass 的 GlassButton ---------- */
type BtnVariant = "primary" | "secondary" | "ghost" | "danger";
type BtnProps = ButtonHTMLAttributes<HTMLButtonElement> & {
  variant?: BtnVariant;
  size?: "sm" | "md";
  icon?: ReactNode;
  loading?: boolean;
};
export function Button({ variant = "secondary", size = "md", icon, loading, className, children, disabled, ...rest }: BtnProps) {
  const tinted = variant === "primary" || variant === "danger";
  const ic = loading ? <Spinner /> : icon;
  // 主按钮用玻璃；次要按钮放在实心卡片上，玻璃只会变成一个鼓起的灰泡，所以用扁平的浅底
  if (!tinted) {
    return (
      <button
        type="button"
        disabled={disabled || loading}
        className={cn(
          "inline-flex shrink-0 items-center justify-center gap-1.5 whitespace-nowrap rounded-full font-semibold outline-none transition-[background-color,transform,opacity] duration-150 active:scale-[.97] disabled:pointer-events-none disabled:opacity-45 focus-visible:ring-2 focus-visible:ring-accent/50",
          size === "sm" || variant === "ghost" ? "h-8 px-3.5 text-[12.5px]" : "h-9 px-4 text-[13px]",
          variant === "ghost" ? "text-accent hover:bg-[color-mix(in_srgb,var(--accent)_10%,transparent)]" : "bg-fill text-label hover:bg-fill-2",
          className,
        )}
        {...rest}
      >
        {ic && <span className="flex shrink-0 [&>svg]:h-[15px] [&>svg]:w-[15px]">{ic}</span>}
        {children}
      </button>
    );
  }
  return (
    <GlassButton
      material="tinted"
      size={size === "sm" ? "sm" : "md"}
      icon={ic}
      iconPosition="start"
      disabled={disabled || loading}
      className={cn(
        "font-semibold whitespace-nowrap disabled:opacity-45",
        size === "sm" ? "text-[12.5px]" : "text-[13px]",
        variant === "primary" && "bg-[#0a84ff] text-white",
        variant === "danger" && "bg-[#ff3b30] text-white",
        className,
      )}
      {...(rest as object)}
      onClick={rest.onClick as never}
    >
      {children}
    </GlassButton>
  );
}

export const Spinner = ({ className }: { className?: string }) => (
  <motion.span
    className={cn("inline-block h-3.5 w-3.5 rounded-full border-2 border-current border-t-transparent", className)}
    animate={{ rotate: 360 }}
    transition={{ repeat: Infinity, duration: 0.8, ease: "linear" }}
  />
);

/* ---------- 分段控件：Liquid Glass 的 GlassTabs（选中处是一块会移动的透镜） ---------- */
export function Segmented<T extends string>({ value, onChange, options, id, size = "md" }: { value: T; onChange: (v: T) => void; options: { value: T; label: ReactNode }[]; id: string; size?: "sm" | "md" }) {
  return (
    <GlassTabs<T>
      aria-label={id}
      size={size === "sm" ? "sm" : "md"}
      value={value}
      onValueChange={onChange}
      options={options}
      highlightClassName="bg-white dark:bg-[#3a3b41]"
    />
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
/** 状态标签保持普通元素：库的 GlassBadge 是让一个英文短词在玻璃里循环流动的，文字会重复、被截断，
 *  库的文档也写明「状态信息用普通元素」。这里只给它加一层玻璃似的高光边。 */
export const Badge = ({ t = "gray", children, className }: { t?: Tone; children: ReactNode; className?: string }) => (
  <span className={cn("inline-flex items-center gap-1 rounded-full px-2.5 py-[3px] text-[11.5px] font-semibold whitespace-nowrap shadow-[inset_0_1px_0_rgba(255,255,255,.55),inset_0_0_0_.5px_rgba(255,255,255,.35)] dark:shadow-[inset_0_1px_0_rgba(255,255,255,.14)]", tone[t], className)}>{children}</span>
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

type InputProps = Omit<InputHTMLAttributes<HTMLInputElement>, "size" | "value" | "defaultValue" | "onChange"> & {
  value?: string | number;
  size?: "sm" | "md" | "lg";
  start?: ReactNode;
  onChange?: (e: ChangeEvent<HTMLInputElement>) => void;
};
/** 玻璃输入框（库的 GlassInput）。onChange 仍按原生的 e.target.value 用，页面不用改写法 */
export function Input({ value, onChange, size = "md", className, start, ...rest }: InputProps) {
  return (
    <GlassInput
      size={size}
      start={start}
      clearLabel="清空"
      clearable={rest.type !== "password" && rest.type !== "number"}
      className={cn("w-full", className)}
      inputClassName="!outline-none !ring-0 !shadow-none !border-0 bg-transparent pointer-coarse:text-[16px]"
      value={value === undefined ? undefined : String(value)}
      onValueChange={(v: string) => onChange?.({ target: { value: v } } as ChangeEvent<HTMLInputElement>)}
      {...(rest as object)}
    />
  );
}

/** 玻璃下拉选择（库的 GlassSelect） */
export function Select({ value, onChange, options, placeholder, disabled, className }: {
  value: string | null | undefined;
  onChange: (v: string) => void;
  options: { value: string; label: ReactNode; disabled?: boolean }[];
  placeholder?: string;
  disabled?: boolean;
  className?: string;
}) {
  return (
    <GlassSelect
      className={cn("flat-trigger w-full [&>*:first-child:empty]:hidden [&_[data-glass-host]]:!h-10 [&_[data-glass-host]]:!border-transparent [&_[data-glass-host]]:!bg-fill [&_[data-glass-host]]:!text-[14px] [&_[data-glass-host]:hover]:!bg-fill-2", className)}
      value={value ?? null}
      onValueChange={(v) => v != null && onChange(v)}
      label={null}
      options={options}
      placeholder={placeholder}
      disabled={disabled}
    />
  );
}

/** 多行输入：库里没有，按玻璃输入框的样子做 */
export const textareaCls =
  "min-h-20 w-full rounded-[20px] border border-white/60 bg-white/55 px-4 py-2.5 text-[13px] text-label shadow-[inset_0_1px_0_rgba(255,255,255,.7)] outline-none backdrop-blur-md transition focus:border-accent pointer-coarse:text-[16px] dark:border-white/15 dark:bg-white/10";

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

/** 「在哪里点」的路径：一串圆角小块，用箭头连起来；比一句「打开 A →「B → C」」好读 */
export function Crumbs({ items }: { items: ReactNode[] }) {
  return (
    <div className="flex flex-wrap items-center gap-1.5">
      {items.map((x, i) => (
        <span key={i} className="inline-flex items-center gap-1.5">
          {i > 0 && <ChevronRight size={13} className="text-label-3" />}
          <span className="rounded-full bg-fill px-2.5 py-1 text-[12.5px] font-medium">{x}</span>
        </span>
      ))}
    </div>
  );
}
