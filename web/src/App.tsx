import { Switch } from "./components/liquid-glass/controls/Switch";
import { GlassLens } from "./components/liquid-glass";
import { AnimatePresence, motion } from "motion/react";
import {
  Activity,
  Cable,
  Gauge,
  HardDrive,
  Layers,
  LayoutGrid,
  Library as LibIcon,
  Menu,
  Moon,
  ScrollText,
  Settings2,
  Sparkles,
  Sun,
  X,
  type LucideIcon,
} from "lucide-react";
import { useEffect, useState, type ComponentType } from "react";
import { useData, useProMode, useTheme, type ThemeMode } from "./lib/store";
import { computeAlerts } from "./lib/derive";
import { LiveDot, Segmented, spring } from "./ui/core";
import { cn } from "./lib/format";
import OverviewPage from "./pages/Overview";
import VolumesPage from "./pages/Volumes";
import BasePage from "./pages/Base";
import LibraryPage from "./pages/Library";
import ConnectPage from "./pages/Connect";
import PerformancePage from "./pages/Performance";
import DisksPage from "./pages/Disks";
import LogsPage from "./pages/Logs";
import SystemPage from "./pages/System";
import SetupPage from "./pages/Setup";
import { setupState } from "./lib/setup";

export type PageKey = "setup" | "overview" | "volumes" | "base" | "library" | "connect" | "performance" | "disks" | "logs" | "system";

interface NavItem {
  key: PageKey;
  label: string;
  icon: LucideIcon;
  color: string; // 苹果系统色图标底
  page: ComponentType<{ go: (p: PageKey) => void }>;
  /** 只在专业模式下出现在侧栏（页面本身仍可通过链接打开） */
  pro?: boolean;
}

const NAV: NavItem[] = [
  { key: "setup", label: "开始使用", icon: Sparkles, color: "#ff9f0a", page: SetupPage },
  { key: "overview", label: "总览", icon: LayoutGrid, color: "#0a84ff", page: OverviewPage },
  { key: "volumes", label: "游戏盘", icon: Layers, color: "#5e5ce6", page: VolumesPage },
  { key: "base", label: "合并", icon: HardDrive, color: "#ff9f0a", page: BasePage },
  { key: "library", label: "游戏库", icon: LibIcon, color: "#ff375f", page: LibraryPage },
  { key: "connect", label: "连接", icon: Cable, color: "#30d158", page: ConnectPage },
  { pro: true, key: "performance", label: "性能", icon: Gauge, color: "#64d2ff", page: PerformancePage },
  { pro: true, key: "disks", label: "硬盘", icon: Activity, color: "#bf5af2", page: DisksPage },
  { pro: true, key: "logs", label: "日志", icon: ScrollText, color: "#8e8e93", page: LogsPage },
  { key: "system", label: "系统", icon: Settings2, color: "#636366", page: SystemPage },
];

function useHashRoute(): [PageKey, (p: PageKey) => void] {
  const read = () => {
    const h = location.hash.replace(/^#\/?/, "") as PageKey;
    return NAV.some((n) => n.key === h) ? h : "overview";
  };
  const [page, setPage] = useState<PageKey>(read);
  useEffect(() => {
    const fn = () => setPage(read());
    addEventListener("hashchange", fn);
    return () => removeEventListener("hashchange", fn);
  }, []);
  const go = (p: PageKey) => {
    if (p !== page) location.hash = `/${p}`;
    scrollTo({ top: 0, behavior: "smooth" });
  };
  return [page, go];
}

export default function App() {
  const [page, go] = useHashRoute();
  const [mode, setMode] = useTheme();
  const [pro, setPro] = useProMode();
  const { overview, live, connected, error } = useData();
  const [drawer, setDrawer] = useState(false);
  const alerts = computeAlerts(overview, live);
  const crit = alerts.filter((a) => a.level !== "info").length;
  const cur = NAV.find((n) => n.key === page)!;
  const Page = cur.page;
  const setup = overview ? setupState(overview) : null;

  // 第一次打开（还没有母盘）直接进向导
  useEffect(() => {
    if (setup && !setup.base && !location.hash) go("setup");
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [!!setup, setup?.base]);

  const navigate = (p: PageKey) => {
    setDrawer(false);
    go(p);
  };

  const sidebar = (
    <nav className="scroll flex h-full flex-col gap-1 overflow-y-auto p-3 [@media(max-height:680px)]:gap-0.5">
      <div className="mb-4 flex items-center gap-2.5 px-2 pt-1 [@media(max-height:680px)]:mb-2">
        <img src="./icon.svg" alt="" className="h-9 w-9 shadow-[0_4px_12px_rgba(10,132,255,.25)] rounded-[9px]" />
        <div>
          <div className="text-[16px] font-bold tracking-[-0.02em]">GameVault</div>
          <div className="text-[11px] text-label-2">v{overview?.app.version ?? "—"}</div>
        </div>
      </div>
      {/* 选中项是库的移动透镜：换页时它变成一块透镜滑过去，经过的图标和文字被它折射 */}
      <div role="tablist" aria-orientation="vertical" aria-label="页面" className="relative isolate flex flex-col gap-1 [@media(max-height:680px)]:gap-0.5">
        <GlassLens value={page} orientation="vertical" />
        {NAV.filter((n) => pro || !n.pro || n.key === page).map((n) => {
          const on = n.key === page;
          const Icon = n.icon;
          return (
            <button
              key={n.key}
              role="tab"
              aria-selected={on}
              onClick={() => navigate(n.key)}
              className={cn("relative flex h-10 shrink-0 items-center [@media(max-height:680px)]:h-9 gap-3 rounded-[12px] px-2 text-left text-[14px] font-medium transition-colors", on ? "text-label" : "text-label-2 hover:text-label")}
            >
              {on && (
                <span
                  data-glass-highlight
                  className="absolute inset-0 rounded-[12px] bg-white/85 shadow-[0_1px_4px_rgba(0,0,0,.08)] dark:bg-white/14 [[data-glass-moving]_&]:opacity-0"
                />
              )}
              <span className="relative grid h-7 w-7 place-items-center rounded-[8px] text-white" style={{ background: n.color }}>
                <Icon size={15} strokeWidth={2.3} />
              </span>
              <span className="relative flex-1">{n.label}</span>
              {n.key === "setup" && setup && !setup.complete && <span className="relative h-2 w-2 rounded-full bg-orange" />}
              {n.key === "overview" && crit > 0 && (
                <span className="relative grid h-5 min-w-5 place-items-center rounded-full bg-red px-1.5 text-[11px] font-bold text-white">{crit}</span>
              )}
            </button>
          );
        })}
      </div>
      <div className="mt-auto flex flex-col gap-3 px-1 pb-1">
        <div className="flex items-center gap-2 px-1 text-[12px] text-label-2">
          <LiveDot on={connected} color={connected ? "var(--green)" : "var(--orange)"} />
          {connected ? "实时数据已连接" : error ? "后端不可达" : "正在连接…"}
        </div>
        <label className="flex cursor-pointer items-center justify-between gap-2 rounded-[12px] px-1 text-[12.5px]" title="打开后显示性能、硬盘、日志页和 IOPS、缓存等专业数据">
          <span>
            <span className="font-medium">专业模式</span>
            <span className="block text-[11px] text-label-2">{pro ? "显示全部技术细节" : "只显示日常要用的"}</span>
          </span>
          <Switch label="" size="sm" checked={pro} onChange={setPro} />
        </label>
        <Segmented<ThemeMode>
          id="theme"
          size="sm"
          value={mode}
          onChange={setMode}
          options={[
            { value: "light", label: <Sun size={14} /> },
            { value: "auto", label: "自动" },
            { value: "dark", label: <Moon size={14} /> },
          ]}
        />
      </div>
    </nav>
  );

  return (
    <div className="min-h-dvh overflow-x-clip">
      {/* 彩色背景固定在屏幕上：滚动时玻璃底下的颜色在变，折射和模糊才看得出来 */}
      <div aria-hidden className="wash pointer-events-none fixed inset-0 -z-10" />
      {/* 桌面：悬浮玻璃侧栏 */}
      {/* 库的规则：侧栏、顶栏这类布局面板用普通磨砂面板，玻璃留给按钮、切换、卡片这些控件 */}
      <aside className="fixed top-3 bottom-3 left-3 z-30 hidden w-[224px] rounded-[26px] border border-white/60 bg-white/50 shadow-[0_8px_32px_rgba(30,40,80,.10),inset_0_1px_0_rgba(255,255,255,.8)] backdrop-blur-2xl backdrop-saturate-150 dark:border-white/10 dark:bg-[rgba(28,28,32,.55)] dark:shadow-[0_8px_32px_rgba(0,0,0,.4),inset_0_1px_0_rgba(255,255,255,.08)] lg:block">{sidebar}</aside>

      {/* 手机：顶栏 + 抽屉 */}
      <header className="sticky top-2 z-30 mx-3 mt-2 flex h-14 items-center gap-3 px-3 lg:hidden rounded-[22px] border border-white/60 bg-white/50 shadow-[0_8px_32px_rgba(30,40,80,.10),inset_0_1px_0_rgba(255,255,255,.8)] backdrop-blur-2xl backdrop-saturate-150 dark:border-white/10 dark:bg-[rgba(28,28,32,.55)] dark:shadow-[0_8px_32px_rgba(0,0,0,.4),inset_0_1px_0_rgba(255,255,255,.08)]">
        <button onClick={() => setDrawer(true)} className="grid h-9 w-9 place-items-center rounded-full bg-fill" aria-label="打开菜单">
          <Menu size={18} />
        </button>
        <div className="text-[16px] font-bold">{cur.label}</div>
        <div className="ml-auto">
          <LiveDot on={connected} color={connected ? "var(--green)" : "var(--orange)"} />
        </div>
      </header>
      <AnimatePresence>
        {drawer && (
          <>
            <motion.div className="fixed inset-0 z-40 bg-black/30 lg:hidden" initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }} onClick={() => setDrawer(false)} />
            <motion.aside
              className="fixed top-2 bottom-2 left-2 z-50 w-[248px] lg:hidden"
              initial={{ x: -280 }}
              animate={{ x: 0, transition: spring }}
              exit={{ x: -280, transition: { duration: 0.2 } }}
            >
              <button onClick={() => setDrawer(false)} className="absolute top-4 right-4 z-10 grid h-8 w-8 place-items-center rounded-full bg-fill" aria-label="关闭菜单">
                <X size={16} />
              </button>
              <div className="h-full rounded-[26px] border border-white/60 bg-white/50 shadow-[0_8px_32px_rgba(30,40,80,.10),inset_0_1px_0_rgba(255,255,255,.8)] backdrop-blur-2xl backdrop-saturate-150 dark:border-white/10 dark:bg-[rgba(28,28,32,.55)] dark:shadow-[0_8px_32px_rgba(0,0,0,.4),inset_0_1px_0_rgba(255,255,255,.08)]">{sidebar}</div>
            </motion.aside>
          </>
        )}
      </AnimatePresence>

      <main className="@container mx-auto max-w-[1400px] px-4 pt-4 pb-10 lg:pl-[252px] lg:pr-6 lg:pt-6">
        <AnimatePresence mode="wait">
          <motion.div
            key={page}
            initial={{ opacity: 0, y: 10 }}
            animate={{ opacity: 1, y: 0, transition: { duration: 0.28, ease: [0.22, 1, 0.36, 1] } }}
            exit={{ opacity: 0, y: -6, transition: { duration: 0.14 } }}
          >
            <Page go={navigate} />
          </motion.div>
        </AnimatePresence>
      </main>
    </div>
  );
}

/** 页头：大标题 + 右侧操作 */
export function PageHeader({ title, sub, right }: { title: string; sub?: string; right?: React.ReactNode }) {
  return (
    <div className="mb-1 flex flex-wrap items-end justify-between gap-3 px-1">
      <div>
        <h1 className="text-[28px] leading-tight font-bold tracking-[-0.03em]">{title}</h1>
        {sub && <p className="mt-0.5 text-[13.5px] text-label-2">{sub}</p>}
      </div>
      {right && <div className="flex flex-wrap items-center gap-2">{right}</div>}
    </div>
  );
}
