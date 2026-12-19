import { Checkbox } from "../components/liquid-glass/controls/Checkbox";
import { Switch } from "../components/liquid-glass/controls/Switch";
import { AnimatePresence, motion } from "motion/react";
import { AlertTriangle, ArrowUp, CheckCircle2, History, ChevronDown, ChevronRight, Clock, Folder, FolderInput, Gamepad2, GitMerge, HardDrive, Plus, RefreshCw, ShieldAlert, Trash2, User, XCircle } from "lucide-react";
import { HugeiconsIcon } from "@hugeicons/react";
import { HardDriveIcon, UserGroupIcon } from "@hugeicons/core-free-icons";
import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import type { PageKey } from "../App";
import { PageHeader } from "../App";
import { api } from "../lib/api";
import { playerColor } from "../lib/derive";
import { useData, useProMode } from "../lib/store";
import { useToast } from "../ui/overlay";
import { fmtAgo, fmtBytes, fmtTime, cn } from "../lib/format";
import type { FsList, MergeInfo, MergeResult } from "../lib/types";
import { Modal } from "../ui/overlay";
import { SafetyCard } from "../ui/BaseSafety";
import { PlayerAvatar } from "../ui/PlayerAvatar";
import { Badge, Bar, Button, Card, CardTitle, Empty, LoadError, Page, Skeleton, Spinner, Input, Select } from "../ui/core";

export default function BasePage({ go }: { go: (p: PageKey) => void }) {
  const toast = useToast();
  const { refresh } = useData();
  const [info, setInfo] = useState<MergeInfo | null>(null);
  const [starting, setStarting] = useState(false);
  const [scanning, setScanning] = useState(false);
  const [confirmRun, setConfirmRun] = useState(false);

  const [loadErr, setLoadErr] = useState("");
  const load = useCallback(
    () =>
      api
        .merge()
        .then((m) => {
          setInfo(m);
          setLoadErr("");
        })
        .catch((e: Error) => setLoadErr(e.message)),
    [],
  );
  useEffect(() => {
    load();
  }, [load]);
  const running = !!info?.state.running;
  useEffect(() => {
    const t = setInterval(load, running ? 1500 : 10_000);
    return () => clearInterval(t);
  }, [running, load]);
  // 合并刚结束：刷新概览
  const [wasRunning, setWasRunning] = useState(false);
  useEffect(() => {
    if (wasRunning && !running) refresh();
    setWasRunning(running);
  }, [running]); // eslint-disable-line react-hooks/exhaustive-deps

  if (!info) return loadErr ? <LoadError error={loadErr} onRetry={load} /> : <Skeleton className="h-[60vh] rounded-[26px]" />;
  const clones = info.topology.clones ?? [];
  // 玩家电脑开着不再挡住合并（读快照）；只有母盘连着电脑时不能合并
  const blocked = !!info.base_online;
  const livePlayers = info.online.map((x) => x.split("（")[0]);

  const run = async (force = false) => {
    setStarting(true);
    try {
      setConfirmRun(false);
      const r = await api.mergeRun(force);
      if (!r.ok) throw new Error(r.error);
      toast("合并已开始，完成前大家先别玩游戏");
      load();
    } catch (e) {
      toast((e as Error).message, true);
    } finally {
      setStarting(false);
    }
  };
  const rescan = async () => {
    setScanning(true);
    try {
      await api.scanLibrary();
      toast("已开始扫描，约 1 分钟后预览会更新");
      setTimeout(load, 30_000);
    } catch (e) {
      toast((e as Error).message, true);
    } finally {
      setScanning(false);
    }
  };
  const setSchedule = async (enabled: boolean, hour: number, update_idle?: boolean) => {
    try {
      const r = await api.mergeSchedule({ enabled, hour, update_idle });
      if (r.ok === false) throw new Error(r.error || "保存失败");
      toast(update_idle !== undefined ? (update_idle ? "常开的电脑会在夜里空闲时更新" : "常开的电脑只在关机后更新") : enabled ? `每天 ${String(hour).padStart(2, "0")}:00 自动合并` : "已关闭自动合并");
    } catch (e) {
      toast(`自动合并设置没保存：${(e as Error).message}`, true);
    }
    load();
  };

  return (
    <Page>
      <PageHeader
        title="合并"
        sub="新装的游戏自动收进母盘，全家都能玩"
        right={
          <Button variant="primary" icon={<GitMerge size={15} />} loading={starting || running} disabled={running || blocked || !clones.length} onClick={() => setConfirmRun(true)}>
            {running ? "合并中…" : "立即合并"}
          </Button>
        }
      />

      {info.error ? (
        <Card>
          <Empty icon={<HardDrive size={36} />} title={info.error}>
            先在「游戏盘」页设置母盘，并为每位玩家建一块共享克隆。
            <div className="mt-3">
              <Button variant="primary" onClick={() => go("volumes")}>
                去游戏盘
              </Button>
            </div>
          </Empty>
        </Card>
      ) : (
        <>
          {blocked && !running && (
            <motion.div initial={{ opacity: 0, y: -6 }} animate={{ opacity: 1, y: 0 }} className="flex items-start gap-3 rounded-[20px] bg-[color-mix(in_srgb,var(--orange)_12%,transparent)] px-5 py-4 text-[13px]">
              <ShieldAlert size={18} className="mt-0.5 shrink-0 text-orange" />
              <div>
                <b>现在不能合并：母盘还连着一台电脑（装游戏用的那台）。</b>
                <div className="mt-1 text-label-2">
                  先在那台电脑上退出 Steam、运行母盘断开脚本（在「开始使用」第 4 步）。
                </div>
              </div>
            </motion.div>
          )}

          {!blocked && !running && livePlayers.length > 0 && (
            <div className="flex items-start gap-3 rounded-[20px] bg-fill px-5 py-4 text-[13px]">
              <Clock size={18} className="mt-0.5 shrink-0 text-accent" />
              <div>
                <b>{livePlayers.join("、")} 的电脑开着</b>
                <span className="text-label-2"> · 照常合并，不打断 TA；TA 的盘关机后再更新</span>
              </div>
            </div>
          )}

          <PendingCard pending={info.pending ?? []} idleMin={info.idle_min_required ?? 30} disabled={running} onStarted={load} />

          <div className="grid gap-3.5 @pxl:grid-cols-[1fr_340px]">
            <FlowCard base={info.topology.base ?? ""} clones={clones} running={running} progress={info.state.progress} />
            <ScheduleCard schedule={info.schedule} onChange={setSchedule} last={info.history[0]} />
          </div>

          <AnimatePresence>{(running || info.state.log.length > 0) && <RunCard info={info} />}</AnimatePresence>

          <Card>
            <CardTitle
              sub={info.scanned_at ? `${fmtAgo(info.scanned_at)}扫描` : "还没扫描过"}
              right={
                <Button size="sm" icon={<RefreshCw size={13} className={scanning ? "animate-spin" : ""} />} onClick={rescan} disabled={scanning || running}>
                  重新扫描
                </Button>
              }
            >
              下次合并会并入
            </CardTitle>
            {info.preview.length === 0 ? (
              <div className="rounded-[16px] bg-fill px-4 py-6 text-center text-[13px] text-label-2">没有新游戏，母盘已是最新</div>
            ) : (
              <div className="grid gap-2">
                <div className="mb-1 text-[12.5px] text-label-2">
                  共 {info.preview.length} 款，约 {fmtBytes(info.preview.reduce((s, g) => s + g.size_bytes, 0))}
                </div>
                {info.preview.map((g, i) => (
                  <GameRow key={g.appid || g.name} g={g} i={i} />
                ))}
              </div>
            )}
          </Card>

          <SafetyCard busy={running} onStarted={load} />

          <ImportCard disabled={running} onStarted={load} />

          <Card>
            <CardTitle sub="最近 20 次">合并记录</CardTitle>
            {info.history.length === 0 ? <div className="py-6 text-center text-[13px] text-label-2">还没有合并过</div> : <div className="grid gap-2">{info.history.map((h) => <HistoryRow key={h.started_at} h={h} />)}</div>}
          </Card>
        </>
      )}
      <Modal
        open={confirmRun}
        onOpenChange={setConfirmRun}
        title="现在合并？"
        width={500}
        footer={
          <>
            <Button variant="ghost" onClick={() => setConfirmRun(false)}>
              取消
            </Button>
            <Button variant="primary" icon={<GitMerge size={15} />} loading={starting} onClick={() => run()}>
              开始合并
            </Button>
          </>
        }
      >
        <MergeConfirm info={info} />
      </Modal>

    </Page>
  );
}

/* ---------- 立即合并前的说明：会发生什么、要多久、有什么风险 ---------- */
function MergeConfirm({ info }: { info: MergeInfo }) {
  const total = info.preview.reduce((s, g) => s + g.size_bytes, 0);
  // 按约 200 MB/s 估算复制时间，加上挂载、重建玩家盘的固定开销
  const mins = Math.max(2, Math.round(total / (200 * 1024 ** 2) / 60) + 2);
  return (
    <div className="grid gap-3 text-[13px] leading-relaxed">
      {info.preview.length ? (
        <div className="grid grid-cols-3 gap-2 text-center">
          {[
            { icon: <Gamepad2 size={18} />, v: `${info.preview.length} 款`, k: "新游戏" },
            { icon: <HardDrive size={18} />, v: fmtBytes(total), k: "要复制" },
            { icon: <Clock size={18} />, v: `约 ${mins} 分钟`, k: "预计" },
          ].map((x) => (
            <div key={x.k} className="grid justify-items-center gap-1 rounded-[14px] bg-fill px-2 py-3">
              <span className="text-label-2">{x.icon}</span>
              <span className="text-[15px] font-semibold tnum">{x.v}</span>
              <span className="text-[11.5px] text-label-2">{x.k}</span>
            </div>
          ))}
        </div>
      ) : (
        <p>没有新游戏，通常不用合并（只会把大家的盘重置成和母盘一样）。</p>
      )}
      <ul className="grid gap-2">
        {[
          info.online.length > 0
            ? { icon: <User size={15} />, c: "text-label-2", t: <>{info.online.map((x) => x.split("（")[0]).join("、")} 不受影响，其他人的盘暂时收回</> }
            : { icon: <User size={15} />, c: "text-label-2", t: <>期间<b>不能玩游戏</b>，完成后自动恢复</> },
          { icon: <CheckCircle2 size={15} />, c: "text-green", t: "装好的游戏不会丢" },
          { icon: <AlertTriangle size={15} />, c: "text-orange", t: <b className="text-orange-ink">没下载完的游戏会丢，要重新下载</b> },
          { icon: <History size={15} />, c: "text-label-2", t: "自动留还原点，出问题能退回" },
        ].map((x, i) => (
          <li key={i} className="flex items-center gap-2.5">
            <span className={cn("shrink-0", x.c)}>{x.icon}</span>
            <span>{x.t}</span>
          </li>
        ))}
      </ul>
    </div>
  );
}

/* ---------- 待更新的玩家盘：合并时电脑开着，自己的盘还没换上新母盘 ---------- */
function PendingCard({ pending, idleMin, disabled, onStarted }: { pending: NonNullable<MergeInfo["pending"]>; idleMin: number; disabled: boolean; onStarted: () => void }) {
  const toast = useToast();
  const [ask, setAsk] = useState<(typeof pending)[number] | null>(null);
  const [busy, setBusy] = useState("");
  if (!pending.length) return null;
  const go = async (p: (typeof pending)[number]) => {
    setBusy(p.volume_id);
    try {
      const r = await api.mergeUpdatePlayer(p.volume_id);
      if (!r.ok) throw new Error(r.error);
      toast(`开始更新 ${p.owner} 的游戏盘`);
      setAsk(null);
      onStarted();
    } catch (e) {
      toast((e as Error).message, true);
    } finally {
      setBusy("");
    }
  };
  return (
    <Card>
      <CardTitle sub="合并时电脑开着，还没换上新盘">
        等待更新的游戏盘
      </CardTitle>
      <div className="grid gap-2">
        {pending.map((p) => (
          <div key={p.volume_id} className="flex flex-wrap items-center gap-3 rounded-[16px] bg-fill px-4 py-3">
            <User size={17} className="text-accent" />
            <div className="min-w-[11rem] flex-1">
              <div className="font-semibold">{p.owner}</div>
              <div className="text-[12.5px] text-label-2">
                {p.online
                  ? p.idle_min >= idleMin
                    ? `电脑开着，已经空闲 ${p.idle_min} 分钟`
                    : `电脑开着${p.idle_min ? `，空闲 ${p.idle_min} 分钟` : "，正在用"}`
                  : "电脑已关机：下次自动合并时就会更新"}
                {p.since ? ` · ${fmtAgo(p.since)}开始等待` : ""}
              </div>
            </div>
            <Button size="sm" loading={busy === p.volume_id} disabled={disabled} onClick={() => (p.online ? setAsk(p) : go(p))}>
              现在更新
            </Button>
          </div>
        ))}
      </div>
      <Modal
        open={!!ask}
        onOpenChange={(o) => !o && setAsk(null)}
        title={ask ? `现在更新 ${ask.owner} 的游戏盘？` : ""}
        width={480}
        footer={
          <>
            <Button variant="ghost" onClick={() => setAsk(null)}>
              取消
            </Button>
            <Button variant="primary" loading={!!busy} onClick={() => ask && go(ask)}>
              断开并更新
            </Button>
          </>
        }
      >
        <div className="grid gap-2.5 text-[13px] leading-relaxed">
          <p>
            {ask?.owner} 的电脑开着：会<b>断开 TA 的盘约 2 分钟</b>，换上新盘后自动接回。
          </p>
          <div className="flex items-center gap-2.5 rounded-[14px] bg-[color-mix(in_srgb,var(--orange)_12%,transparent)] px-3.5 py-2.5 text-orange-ink">
            <AlertTriangle size={15} className="shrink-0" /> 先确认 TA <b>没在玩、没在下载</b>
          </div>
          <div className="text-[12px] text-label-2">接回后游戏显示异常，重启一次 Steam 就好</div>
        </div>
      </Modal>
    </Card>
  );
}

/* ---------- 流程示意：各自的游戏盘 → 母盘 → 新的游戏盘 ---------- */
type StepState = "idle" | "active" | "done";

function FlowCard({ base, clones, running, progress }: { base: string; clones: { name: string; owner: string }[]; running: boolean; progress: number }) {
  const [pro] = useProMode();
  // 进度 86% 之前在收游戏，之后在给每人换新盘（和后端的阶段划分一致）
  const s1: StepState = running ? (progress < 0.86 ? "active" : "done") : "idle";
  const s2: StepState = running && progress >= 0.86 ? "active" : "idle";
  const { overview } = useData();
  const people = clones.map((c) => ({ key: c.name, label: c.owner || c.name, color: playerColor(c.owner || c.name, clones.map((x) => x.owner || x.name)), src: overview?.avatars?.[c.owner || c.name] }));
  return (
    <Card>
      <CardTitle sub={running ? (s2 === "active" ? "第 2 步：给每人换上新的游戏盘" : "第 1 步：把新装的游戏收进母盘") : "每次合并分两步，全自动完成"}>合并流程</CardTitle>
      <div className="grid grid-cols-[minmax(0,1fr)_auto_minmax(0,1fr)_auto_minmax(0,1fr)] items-stretch gap-1.5 pt-2 @psm:gap-2">
        <Stage tone={s1 === "active" ? "accent" : "plain"} visual={<Avatars people={people} />} title="各自的盘" sub={people.length ? "自己新装的游戏" : "还没有玩家"} />
        <Link state={s1} />
        <Stage
          tone={running ? "orange" : "plain"}
          visual={
            <HugeiconsIcon icon={HardDriveIcon} size={32} strokeWidth={1.5} className="text-orange" />
          }
          title="母盘"
          sub={pro && base ? base : "全家共享一份"}
          pulse={running}
        />
        <Link state={s2} />
        <Stage tone={s2 === "active" ? "accent" : "plain"} visual={<Avatars people={people} fresh />} title="新的盘" sub="能玩全家的游戏" />
      </div>
      <div className="mt-4 grid grid-cols-2 gap-2">
        <StepPill n={1} state={s1} text="收进母盘" />
        <StepPill n={2} state={s2} text="换上新盘" />
      </div>
    </Card>
  );
}

function Stage({ tone, visual, title, sub, pulse }: { tone: "plain" | "accent" | "orange"; visual: ReactNode; title: string; sub: string; pulse?: boolean }) {
  return (
    <div
      className={cn(
        "relative flex min-w-0 flex-col items-center justify-center gap-2 rounded-[18px] border px-1.5 py-4 text-center transition-colors duration-500 @psm:px-3",
        tone === "accent" && "border-[color-mix(in_srgb,var(--accent)_35%,transparent)] bg-[color-mix(in_srgb,var(--accent)_7%,transparent)]",
        tone === "orange" && "border-[color-mix(in_srgb,var(--orange)_35%,transparent)] bg-[color-mix(in_srgb,var(--orange)_7%,transparent)]",
        tone === "plain" && "border-sep bg-fill/40",
      )}
    >
      {pulse && <motion.span className="pointer-events-none absolute inset-0 rounded-[18px] ring-2 ring-orange/40" animate={{ opacity: [0, 1, 0] }} transition={{ repeat: Infinity, duration: 2.2 }} />}
      <div className="flex h-11 items-center">{visual}</div>
      <div className="w-full min-w-0">
        <div className="truncate text-[12.5px] font-semibold @psm:text-[13px]">{title}</div>
        <div className="mt-0.5 line-clamp-2 break-all text-[11px] leading-snug text-label-2 @psm:text-[11.5px]" title={sub}>{sub}</div>
      </div>
    </div>
  );
}

/** 玩家头像叠在一起；没有玩家时显示一个占位图标 */
function Avatars({ people, fresh }: { people: { key: string; label: string; color: string; src?: string }[]; fresh?: boolean }) {
  if (!people.length)
    return (
      <HugeiconsIcon icon={UserGroupIcon} size={30} strokeWidth={1.5} className="text-label-3" />
    );
  const shown = people.slice(0, 3);
  return (
    <div className="flex items-center">
      {shown.map((p, i) => (
        <PlayerAvatar
          key={p.key}
          name={p.label}
          color={p.color}
          src={p.src}
          ring={false}
          size={28}
          className={cn("ring-2 ring-[var(--card)] @psm:!h-9 @psm:!w-9 [&>span]:@psm:!h-9 [&>span]:@psm:!w-9 [&>span]:@psm:!text-[14px]", i > 0 && "-ml-2 @psm:-ml-2.5")}
          style={{ zIndex: shown.length - i }}
        />
      ))}
      {people.length > shown.length && (
        <span className="-ml-2 grid h-7 w-7 place-items-center rounded-full bg-fill-2 text-[10.5px] @psm:-ml-2.5 @psm:h-9 @psm:w-9 @psm:text-[11.5px] font-semibold text-label ring-[2.5px] ring-[var(--card)]">+{people.length - shown.length}</span>
      )}
      {fresh && (
        <span className="-ml-2 grid h-[18px] w-[18px] translate-y-3 place-items-center rounded-full bg-[var(--card)] text-green" style={{ zIndex: 9 }}>
          <CheckCircle2 size={16} strokeWidth={2.2} />
        </span>
      )}
    </div>
  );
}

/** 两个阶段之间的连线：进行中时有一段光流过去，完成后变绿 */
function Link({ state }: { state: StepState }) {
  return (
    <div className="relative flex w-5 items-center @psm:w-12">
      <div className={cn("relative h-[3px] w-full overflow-hidden rounded-full", state === "done" ? "bg-green" : "bg-sep")}>
        {state === "active" && (
          <motion.span
            className="absolute inset-y-0 w-1/2 rounded-full bg-[linear-gradient(90deg,transparent,var(--accent),transparent)]"
            animate={{ left: ["-50%", "100%"] }}
            transition={{ repeat: Infinity, duration: 1.1, ease: "easeInOut" }}
          />
        )}
      </div>
      <ChevronRight size={14} strokeWidth={2.4} className={cn("absolute -right-1.5 hidden @psm:block", state === "done" ? "text-green" : state === "active" ? "text-accent" : "text-label-3")} />
    </div>
  );
}

function StepPill({ n, state, text }: { n: number; state: StepState; text: string }) {
  return (
    <div className={cn("flex items-center gap-2 rounded-full px-3 py-2 text-[12.5px] font-medium", state === "active" ? "bg-[color-mix(in_srgb,var(--accent)_12%,transparent)] text-accent" : state === "done" ? "bg-[color-mix(in_srgb,var(--green)_12%,transparent)] text-green-ink" : "bg-fill/60 text-label-2")}>
      <span className={cn("grid h-5 w-5 shrink-0 place-items-center rounded-full text-[11px] font-bold", state === "active" ? "text-accent" : state === "done" ? "text-green" : "bg-fill-2 text-label-2")}>
        {state === "done" ? <CheckCircle2 size={18} strokeWidth={2.2} /> : state === "active" ? <Spinner className="!h-4 !w-4" /> : n}
      </span>
      <span className="truncate">{text}</span>
      <span className="ml-auto shrink-0 text-[11.5px] opacity-80">{state === "active" ? "进行中" : state === "done" ? "完成" : ""}</span>
    </div>
  );
}

/* ---------- 定时 ---------- */
function ScheduleCard({ schedule, onChange, last }: { schedule: { enabled: boolean; hour: number; update_idle?: boolean }; onChange: (e: boolean, h: number, idle?: boolean) => void; last?: MergeResult }) {
  return (
    <Card className="flex flex-col">
      <CardTitle
        right={
          <Switch label="" color="#30d158" checked={schedule.enabled} onChange={(v) => onChange(v, schedule.hour)} />
        }
      >
        <span className="flex items-center gap-2">
          <Clock size={16} /> 每天自动合并
        </span>
      </CardTitle>
      <div className={cn("flex items-center gap-2 transition-opacity", !schedule.enabled && "opacity-40")}>
        <Select className="!w-36" disabled={!schedule.enabled} value={String(schedule.hour)} onChange={(v) => onChange(true, +v)} options={Array.from({ length: 24 }, (_, h) => ({ value: String(h), label: `${String(h).padStart(2, "0")}:00` }))} />
        <span className="text-[13px] text-label-2">开始</span>
      </div>
      <label className={cn("mt-3 flex items-start gap-2 text-[12.5px] transition-opacity", !schedule.enabled && "opacity-40")}>
        <Checkbox label="" size="sm" disabled={!schedule.enabled} checked={schedule.update_idle !== false} onChange={(v) => onChange(schedule.enabled, schedule.hour, v)} />
        <span>
          常开的电脑，夜里空闲时也更新
          <span className="block text-label-2">会断开约 2 分钟</span>
        </span>
      </label>
      <div className="mt-auto pt-4 text-[12.5px] text-label-2">
        {last ? (
          <>
            上次：{fmtTime(last.started_at)} · {statusText(last)}
          </>
        ) : (
          "还没合并过"
        )}
      </div>
    </Card>
  );
}

// 637 分钟这种数字没人算得过来：超过 1 小时换成「10 小时 37 分」
const fmtDur = (sec: number) => {
  if (sec < 60) return `${sec} 秒`;
  const m = Math.round(sec / 60);
  return m < 60 ? `${m} 分钟` : `${Math.floor(m / 60)} 小时${m % 60 ? ` ${m % 60} 分` : ""}`;
};
const addedText = (h: MergeResult) => {
  const dirs = h.added.filter((a) => a.kind === "folder").length;
  if (!h.added.length) return "没有新游戏";
  return `并入 ${h.added.length - dirs} 款游戏${dirs ? `、${dirs} 个文件夹` : ""}`;
};
// 退回还原点 / 替换母盘也记在这里：没有并入内容，只说成没成功
const isSwap = (h: MergeResult) => h.reason.includes("还原点") || h.reason.includes("替换母盘");
const statusText = (h: MergeResult) =>
  isSwap(h) ? (h.status === "ok" ? "已完成" : h.status === "partial" ? "部分完成" : "失败") : h.status === "ok" ? `成功，${addedText(h)}` : h.status === "partial" ? `部分完成，${addedText(h)}` : "失败";

/* ---------- 运行中 ---------- */
function RunCard({ info }: { info: MergeInfo }) {
  const s = info.state;
  const d = s.detail ?? {};
  const [showLog, setShowLog] = useState(true);
  const logRef = useRef<HTMLDivElement>(null);
  const [now, setNow] = useState(Date.now());
  useEffect(() => {
    if (!s.running) return;
    const t = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(t);
  }, [s.running]);
  // 新日志进来时停在最底下（用户往上翻看旧日志时不打扰）
  useEffect(() => {
    const el = logRef.current;
    if (el && el.scrollHeight - el.scrollTop - el.clientHeight < 60) el.scrollTop = el.scrollHeight;
  }, [s.log.length]);
  const pct = Math.round(s.progress * 1000) / 10;
  const copied = (d.done_bytes ?? 0) + (d.item_done ?? 0);
  const elapsed = s.started_at ? (now / 1000 - s.started_at) : 0;
  const facts: string[] = [];
  if (s.running && d.count) facts.push(`${d.phase === "folders" ? "文件夹" : d.phase === "workshop" ? "创意工坊物品" : "游戏"} ${d.index ?? 0} / ${d.count}`);
  if (s.running && d.total_bytes) facts.push(`已复制 ${fmtBytes(copied)} / ${fmtBytes(d.total_bytes)}`);
  else if (s.running && copied) facts.push(`已复制 ${fmtBytes(copied)}`);
  if (s.running && d.speed_bps) facts.push(`${fmtBytes(d.speed_bps)}/s`);
  if (s.running && elapsed > 0) facts.push(`已用 ${fmtDur(Math.round(elapsed))}`);
  if (s.running && d.eta_secs) facts.push(`预计还要 ${fmtDur(Math.round(d.eta_secs))}`);
  return (
    <motion.div initial={{ opacity: 0, height: 0 }} animate={{ opacity: 1, height: "auto" }} exit={{ opacity: 0, height: 0 }}>
      {/* 卡片自带的入场动画靠父级传「show」，这里父级是普通动画，要自己指定，不然卡片会一直透明 */}
      <Card initial="hidden" animate="show">
        <CardTitle right={s.running ? <Spinner className="text-orange" /> : s.last?.status === "ok" ? <CheckCircle2 size={18} className="text-green" /> : <XCircle size={18} className="text-red" />}>
          {s.running ? "正在执行" : "上一次执行"}
        </CardTitle>
        <div className="mb-2 flex items-baseline justify-between gap-3">
          <div className="min-w-0 text-[14px] font-semibold">{s.step}</div>
          <div className="shrink-0 text-[22px] font-bold tnum">{pct.toFixed(pct < 10 ? 1 : 0)}%</div>
        </div>
        <Bar pct={s.progress * 100} h={8} color={s.running ? "linear-gradient(90deg,#ff9f0a,#ff375f)" : s.last?.status === "error" ? "var(--red)" : "var(--green)"} />
        {facts.length > 0 && <div className="mt-2 text-[12.5px] text-label-2 tnum">{facts.join(" · ")}</div>}
        {s.running && d.item && (
          <div className="mt-3 rounded-[14px] bg-fill px-3 py-2.5">
            <div className="mb-1.5 flex items-baseline justify-between gap-3 text-[12.5px]">
              <span className="min-w-0 truncate font-semibold">{d.item}</span>
              <span className="shrink-0 text-label-2 tnum">
                {d.item_bytes ? `${fmtBytes(Math.min(d.item_done ?? 0, d.item_bytes))} / ${fmtBytes(d.item_bytes)}` : fmtBytes(d.item_done ?? 0)} · {d.item_pct ?? 0}%
              </span>
            </div>
            <Bar pct={d.item_pct ?? 0} h={4} color="var(--accent)" />
          </div>
        )}
        {!s.running && s.last?.errors?.length ? (
          <div className="mt-3 grid gap-1 text-[13px] text-red">{s.last.errors.map((e, i) => <div key={i}>{e}</div>)}</div>
        ) : null}
        <button className="mt-3 flex items-center gap-1 text-[12.5px] font-semibold text-accent-ink" onClick={() => setShowLog(!showLog)}>
          <ChevronDown size={14} className={cn("transition", !showLog && "-rotate-90")} /> 详细日志（{s.log.length} 条）
        </button>
        {showLog && (
          <div ref={logRef} className="scroll mt-2 max-h-[280px] rounded-[14px] bg-black/85 p-3 font-mono text-[11.5px] leading-relaxed text-[#d1d1d6]">
            {s.log.map((l, i) => (
              <div key={i} className={l.level === "error" ? "text-[#ff6961]" : l.level === "warn" ? "text-[#ffd60a]" : ""}>
                <span className="text-[#8e8e93]">{new Date(l.ts * 1000).toLocaleTimeString("zh-CN", { hour12: false })}</span> {l.msg}
              </div>
            ))}
          </div>
        )}
      </Card>
    </motion.div>
  );
}

const actionText = (a: string) => (a === "add" ? "新游戏" : a === "folder" ? "文件夹" : "更新");
const sourceText = (g: MergeInfo["preview"][number]) => `来自 ${g.source}${g.owners.length > 1 ? `（${g.owners.length} 人都有）` : ""}`;

function GameRow({ g, i }: { g: MergeInfo["preview"][number]; i: number }) {
  return (
    <motion.div initial={{ opacity: 0, x: -6 }} animate={{ opacity: 1, x: 0, transition: { delay: Math.min(i, 15) * 0.03 } }} className="grid grid-cols-[minmax(0,1fr)_auto] items-center gap-3 rounded-[14px] bg-fill px-3 py-2 @pmd:grid-cols-[minmax(0,1fr)_auto_auto_90px]">
      <div className="flex min-w-0 items-center gap-3">
        {g.appid ? (
          <img src={`https://cdn.cloudflare.steamstatic.com/steam/apps/${g.appid}/capsule_184x69.jpg`} alt="" loading="lazy" className="h-[30px] w-[80px] shrink-0 rounded-[7px] object-cover" onError={(e) => ((e.target as HTMLImageElement).style.visibility = "hidden")} />
        ) : (
          <span className="grid h-[30px] w-[80px] shrink-0 place-items-center rounded-[7px] bg-fill-2 text-[11px] font-semibold text-label-2">
            {g.platform || <Gamepad2 size={15} />}
          </span>
        )}
        <div className="min-w-0">
          <div className="truncate text-[13.5px] font-semibold">{g.name}</div>
          {/* 手机宽度：类型和来源并成一行小字 */}
          <div className="truncate text-[11.5px] text-label-2 @pmd:hidden">{actionText(g.action)} · {sourceText(g)}</div>
        </div>
      </div>
      <span className="hidden @pmd:block">
        <Badge t={g.action === "add" ? "green" : g.action === "folder" ? "gray" : "blue"}>{actionText(g.action)}</Badge>
      </span>
      <span className="hidden text-[12px] text-label-2 @pmd:block">{sourceText(g)}</span>
      <span className="text-right text-[13px] font-semibold tnum">{fmtBytes(g.size_bytes)}</span>
    </motion.div>
  );
}

function HistoryRow({ h }: { h: MergeResult }) {
  const [open, setOpen] = useState(false);
  const dur = Math.max(0, h.finished_at - h.started_at);
  return (
    <div className="rounded-[16px] bg-fill">
      <button onClick={() => setOpen(!open)} className="flex w-full items-center gap-3 px-4 py-3 text-left">
        {h.status === "ok" ? <CheckCircle2 size={18} className="text-green" /> : h.status === "partial" ? <ShieldAlert size={18} className="text-orange" /> : <XCircle size={18} className="text-red" />}
        <div className="min-w-0 flex-1">
          <div className="text-[13.5px] font-semibold">
            {statusText(h)} <span className="font-normal text-label-2">· {fmtBytes(h.bytes)}</span>
          </div>
          <div className="text-[12px] text-label-2">
            {fmtTime(h.started_at)} · {h.reason} · 用时 {fmtDur(dur)}
          </div>
        </div>
        <motion.span animate={{ rotate: open ? 180 : 0 }} className="text-label-3">
          <ChevronDown size={16} />
        </motion.span>
      </button>
      <AnimatePresence initial={false}>
        {open && (
          <motion.div initial={{ height: 0 }} animate={{ height: "auto" }} exit={{ height: 0 }} className="overflow-hidden">
            <div className="grid gap-1 px-4 pb-3 text-[12.5px]">
              {h.added.map((g) => (
                <div key={g.appid || g.name} className="flex justify-between gap-3">
                  <span>
                    {g.kind === "folder" ? "📁 " : ""}
                    {g.name} <span className="text-label-2">· {g.source}</span>
                  </span>
                  <span className="tnum text-label-2">{fmtBytes(g.size_bytes)}</span>
                </div>
              ))}
              {h.errors.map((e, i) => (
                <div key={i} className="text-red">
                  {e}
                </div>
              ))}
              {!h.added.length && !h.errors.length && <div className="text-label-2">{isSwap(h) ? "母盘已替换，所有玩家盘已重建" : "没有需要并入的内容"}</div>}
            </div>
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  );
}

/* ---------- 从备份目录导入 ---------- */
function ImportCard({ disabled, onStarted }: { disabled: boolean; onStarted: () => void }) {
  const toast = useToast();
  const [pro] = useProMode();
  const [rows, setRows] = useState<{ name: string; path: string }[]>([]);
  const [picking, setPicking] = useState<number | null>(null);
  const [busy, setBusy] = useState(false);
  const ok = rows.length > 0 && rows.every((r) => r.name.trim() && r.path);
  const start = async () => {
    setBusy(true);
    try {
      const r = await api.mergeImport(Object.fromEntries(rows.map((x) => [x.name.trim(), x.path])));
      if (r.ok === false) throw new Error(r.error);
      toast("已开始导入，进度见上方");
      setRows([]);
      onStarted();
    } catch (e) {
      toast((e as Error).message, true);
    } finally {
      setBusy(false);
    }
  };
  return (
    <Card>
      <CardTitle
        sub={pro ? "把 NAS 上已有的游戏目录（旧游戏盘的备份、拷过来的 SteamLibrary）并入母盘；玩家不用断开" : undefined}
        right={<Button size="sm" icon={<Plus size={13} />} disabled={disabled} onClick={() => setRows([...rows, { name: `来源${rows.length + 1}`, path: "" }])}>添加目录</Button>}
      >
        <span className="inline-flex items-center gap-2"><FolderInput size={17} /> 从备份导入</span>
      </CardTitle>
      {rows.length === 0 ? (
        <div className="rounded-[16px] bg-fill px-4 py-5 text-[13px] leading-relaxed text-label-2">
          {pro ? (
            <>目录里有 <b>SteamLibrary</b>（或直接就是 Steam 库）时，按 appmanifest 识别游戏、同一款取最新版本；其他顶层文件夹（战网、米哈游等）按「新文件覆盖旧文件、不删除」合并。导入完成后克隆盘需要重建一次才能看到新游戏（玩家都离线时自动重建，否则等下次合并）。</>
          ) : (
            <span className="flex items-center justify-center gap-3 text-center">
              <Folder size={20} className="shrink-0 text-label-3" />
              <span>NAS 上已有的游戏文件夹，可以直接收进母盘，不用重新下载</span>
            </span>
          )}
        </div>
      ) : (
        <div className="grid gap-2.5">
          {rows.map((r, i) => (
            <div key={i} className="grid items-center gap-2 @psm:grid-cols-[140px_minmax(0,1fr)_auto_auto]">
              <Input value={r.name} placeholder="来源名" onChange={(e) => setRows(rows.map((x, j) => (j === i ? { ...x, name: e.target.value } : x)))} />
              <div className="truncate rounded-[12px] bg-fill px-3 py-2 text-[13px]">{r.path || <span className="text-label-3">未选择目录</span>}</div>
              <Button size="sm" icon={<Folder size={13} />} onClick={() => setPicking(i)}>选择</Button>
              <Button size="sm" variant="danger" icon={<Trash2 size={13} />} onClick={() => setRows(rows.filter((_, j) => j !== i))}>{""}</Button>
            </div>
          ))}
          <div className="flex justify-end">
            <Button variant="primary" icon={<FolderInput size={15} />} disabled={!ok || disabled} loading={busy} onClick={start}>开始导入</Button>
          </div>
        </div>
      )}
      <DirPicker open={picking !== null} onClose={() => setPicking(null)} onPick={(p) => { setRows(rows.map((x, j) => (j === picking ? { ...x, path: p } : x))); setPicking(null); }} />
    </Card>
  );
}

function DirPicker({ open, onClose, onPick }: { open: boolean; onClose: () => void; onPick: (p: string) => void }) {
  const [ls, setLs] = useState<FsList | null>(null);
  const [err, setErr] = useState("");
  const [typed, setTyped] = useState("");
  const go = (p: string) => api.fsList(p).then((x) => { setLs(x); setErr(""); setTyped(""); }).catch((e) => setErr((e as Error).message));
  useEffect(() => {
    if (open) go(ls?.path || "/");
  }, [open]); // eslint-disable-line react-hooks/exhaustive-deps
  const here = ls && ls.path !== "/" ? ls.path : "";
  return (
    <Modal
      open={open}
      onOpenChange={(v) => !v && onClose()}
      title="选择目录"
      description={ls ? (ls.path === "/" ? "所有存储空间" : ls.path.replace(/^\/vol([1-9]\d*)/, "存储空间 $1")) : ""}
      width={560}
      footer={
        <>
          <Button onClick={onClose}>取消</Button>
          <Button variant="primary" disabled={!here} onClick={() => here && onPick(here)}>选这个目录</Button>
        </>
      }
    >
      <div className="grid gap-1.5 text-[13px]">
        <form className="flex gap-2" onSubmit={(e) => { e.preventDefault(); if (typed.trim()) go(typed.trim()); }}>
          <Input value={typed} onChange={(e) => setTyped(e.target.value)} placeholder="也可以粘贴路径，如：存储空间 3/备份/游戏" />
          <Button type="submit" disabled={!typed.trim()}>前往</Button>
        </form>
        {err && <div className="text-red">{err}</div>}
        {ls?.steam_here && <div className="rounded-[12px] bg-[color-mix(in_srgb,var(--green)_12%,transparent)] px-3 py-2 text-green-ink">这个目录里有 Steam 游戏库</div>}
        {ls && ls.path !== "/" && (
          <button className="flex items-center gap-2 rounded-[12px] px-3 py-2 text-left hover:bg-fill" onClick={() => go(ls.parent && ls.parent !== ls.path ? ls.parent : "/")}>
            <ArrowUp size={15} className="text-label-2" /> 上一级
          </button>
        )}
        <div className="scroll grid max-h-[340px] gap-0.5">
          {ls?.dirs.map((d) => (
            <button key={d.path} className="flex items-center gap-2 rounded-[12px] px-3 py-2 text-left hover:bg-fill" onClick={() => go(d.path)}>
              {d.steam ? <Gamepad2 size={15} className="text-green" /> : <Folder size={15} className="text-accent-ink" />}
              <span className="flex-1 truncate">{d.name}</span>
              {d.steam && <Badge t="green">Steam 库</Badge>}
            </button>
          ))}
          {ls && ls.dirs.length === 0 && <div className="px-3 py-4 text-label-2">没有子目录</div>}
        </div>
      </div>
    </Modal>
  );
}
