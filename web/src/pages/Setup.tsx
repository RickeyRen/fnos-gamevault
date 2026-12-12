import { HugeiconsIcon } from "@hugeicons/react";
import { ComputerIcon, HardDriveIcon, Moon02Icon, PartyIcon, Share08Icon, UserGroupIcon } from "@hugeicons/core-free-icons";
import { Checkbox } from "../components/liquid-glass/controls/Checkbox";
import { AnimatePresence, motion } from "motion/react";
import { Check, ChevronDown, Download, ExternalLink, HardDrive, HelpCircle, Monitor, Plus, RefreshCw } from "lucide-react";
import { useEffect, useState, type ReactNode } from "react";
import type { PageKey } from "../App";
import { PageHeader } from "../App";
import { api, session, type ActionResult } from "../lib/api";
import { useData, useProMode } from "../lib/store";
import { friendlyName, playerColor } from "../lib/derive";
import { useAction } from "../lib/useAction";
import { useToast } from "../ui/overlay";
import { AddPlayerModal } from "../ui/AddPlayer";
import { PasswordForm } from "../ui/PasswordForm";
import { fmtBytes, cn } from "../lib/format";
import { INSTALL_KEY, pagePortal, setupState, type PlayerState } from "../lib/setup";
import type { Overview, ZfsPool } from "../lib/types";
import { Badge, Button, Card, Field, LiveDot, Page, Skeleton, Select, spring } from "../ui/core";
import { zfsPoolLabel } from "./Volumes";

/* ---------- 术语：虚线下划线，点一下看大白话解释 ---------- */
const TERMS: Record<string, string> = {
  母盘: "放全家共用游戏的那块盘。游戏只在这里存一份，每个人的游戏盘都是从它「复印」出来的。",
  玩家游戏盘: "每人一块，在 Windows 里就像一块本地硬盘。刚建好时和母盘一模一样且不占空间，只有自己新装、更新的游戏才额外占空间。",
  合并: "把玩家各自新装、更新的游戏搬进母盘，再给大家重建游戏盘。之后所有人都能玩这些游戏，而且只占一份空间。",
  存储空间: "飞牛里由几块硬盘组成的一个空间（「存储空间管理」里能看到）。游戏盘就建在它上面。",
  连接脚本: "一个 .cmd 小文件。在 Windows 电脑上双击，它会把游戏盘接到这台电脑上，开机自动连接，以后不用再管。",
  配对: "连接脚本第一次运行时，会把这台电脑登记为这块盘的唯一主人，并设置密码。别的设备就连不上这块盘了。",
};

function Term({ k, children }: { k: keyof typeof TERMS | string; children?: ReactNode }) {
  const [open, setOpen] = useState(false);
  return (
    <span className="relative inline-block">
      <button
        type="button"
        onClick={() => setOpen(!open)}
        onBlur={() => setOpen(false)}
        className="cursor-help border-b border-dashed border-label-3 font-semibold text-label"
      >
        {children ?? k}
      </button>
      <AnimatePresence>
        {open && (
          <motion.span
            initial={{ opacity: 0, y: 4 }}
            animate={{ opacity: 1, y: 0 }}
            exit={{ opacity: 0 }}
            className="glass-strong absolute top-full left-0 z-20 mt-1.5 block w-[260px] rounded-[14px] px-3.5 py-2.5 text-[12.5px] leading-relaxed font-normal text-label shadow-lg"
          >
            {TERMS[k]}
          </motion.span>
        )}
      </AnimatePresence>
    </span>
  );
}

/* ---------- 步骤外壳 ---------- */
function Step({
  n,
  title,
  sub,
  state,
  open,
  onToggle,
  children,
}: {
  n: number;
  title: string;
  sub: ReactNode;
  state: "done" | "current" | "locked";
  open: boolean;
  onToggle: () => void;
  children: ReactNode;
}) {
  return (
    <Card className={cn("transition-opacity", state === "locked" && "opacity-55")}>
      <button type="button" className="flex w-full items-start gap-3.5 text-left" onClick={onToggle} disabled={state === "locked"}>
        <span
          className={cn(
            "grid h-9 w-9 shrink-0 place-items-center rounded-full text-[15px] font-bold",
            state === "done" ? "bg-[color-mix(in_srgb,var(--green)_16%,transparent)] text-green" : state === "current" ? "border-2 border-accent text-accent" : "bg-fill text-label-2",
          )}
        >
          {state === "done" ? <Check size={18} strokeWidth={3} /> : n}
        </span>
        <span className="min-w-0 flex-1">
          <span className="block text-[16.5px] font-semibold tracking-[-0.01em]">{title}</span>
          <span className="mt-0.5 block text-[13px] text-label-2">{sub}</span>
        </span>
        {state !== "locked" && <ChevronDown size={18} className={cn("mt-2 text-label-3 transition-transform", open && "rotate-180")} />}
      </button>
      <AnimatePresence initial={false}>
        {open && state !== "locked" && (
          <motion.div initial={{ height: 0, opacity: 0 }} animate={{ height: "auto", opacity: 1, transition: spring }} exit={{ height: 0, opacity: 0 }} className="overflow-hidden">
            <div className="pt-4 text-[13.5px] leading-relaxed @psm:pl-[50px]">{children}</div>
          </motion.div>
        )}
      </AnimatePresence>
    </Card>
  );
}

function Tip({ children, tone = "fill" }: { children: ReactNode; tone?: "fill" | "orange" | "green" }) {
  const bg =
    tone === "orange"
      ? "bg-[color-mix(in_srgb,var(--orange)_12%,transparent)]"
      : tone === "green"
        ? "bg-[color-mix(in_srgb,var(--green)_12%,transparent)]"
        : "bg-fill";
  return <div className={cn("rounded-[14px] px-4 py-3 text-[13px] leading-relaxed", bg)}>{children}</div>;
}

function Ol({ items }: { items: ReactNode[] }) {
  return (
    <ol className="grid gap-2">
      {items.map((x, i) => (
        <li key={i} className="flex gap-2.5">
          <span className="mt-[1px] grid h-5 w-5 shrink-0 place-items-center rounded-full bg-fill text-[11.5px] font-bold text-label-2">{i + 1}</span>
          <span>{x}</span>
        </li>
      ))}
    </ol>
  );
}

/** 下载 .cmd 的按钮（a 标签，浏览器直接存文件） */
function DownloadBtn({ href, children, variant = "primary", onClick }: { href: string; children: ReactNode; variant?: "primary" | "secondary"; onClick?: () => void }) {
  return (
    <a href={href} download onClick={onClick}>
      <Button variant={variant} icon={<Download size={15} />}>
        {children}
      </Button>
    </a>
  );
}

const SMARTSCREEN = (
  <>
    如果 Windows 弹出「Windows 已保护你的电脑」，点<b>「更多信息」→「仍要运行」</b>；再弹出管理员确认时点<b>「是」</b>。
  </>
);

/* ---------- 页面 ---------- */
export default function SetupPage({ go }: { go: (p: PageKey) => void }) {
  const { overview: o, refresh } = useData();
  const [pro] = useProMode();
  const [open, setOpen] = useState<number | null>(null);
  const [, bump] = useState(0);
  const [pwDone, setPwDone] = useState(session.passwordSet);

  // 等人在电脑上运行脚本时，每 3 秒刷新一次状态
  useEffect(() => {
    const t = setInterval(refresh, 3000);
    return () => clearInterval(t);
  }, [refresh]);

  if (!o) return <Skeleton className="h-[60vh] rounded-[26px]" />;
  const s = setupState(o);
  const PW = 99; // 管理密码这一步不参与 setupState 的进度计算
  const cur = open ?? (pwDone ? s.current : PW);
  const st = (i: number): "done" | "current" | "locked" => (i < s.current ? "done" : i === s.current ? "current" : "locked");
  const toggle = (i: number) => setOpen(cur === i ? -1 : i);

  return (
    <Page>
      <PageHeader title="开始使用" />

      <Card>
        <div className="flex flex-wrap items-center gap-x-6 gap-y-3 text-[13.5px] leading-relaxed">
          <div className="min-w-0 flex-1 basis-[420px]">
            <ConceptStrip />
          </div>
          <div className="flex items-center gap-2">
            <span className={cn("h-2 w-8 rounded-full", pwDone ? "bg-green" : "bg-accent")} />
            {[0, 1, 2, 3].map((i) => (
              <span key={i} className={cn("h-2 w-8 rounded-full", i < s.current ? "bg-green" : i === s.current && pwDone ? "bg-accent" : "bg-fill")} />
            ))}
            <span className="ml-1 text-[12.5px] font-semibold text-label-2">{s.complete && pwDone ? "已完成" : `第 ${pwDone ? s.current + 2 : 1} / 5 步`}</span>
          </div>
        </div>
      </Card>

      <Step
        n={1}
        title="管理密码"
        sub={pwDone ? "已设置" : "浏览器直接打开 NAS 时用"}
        state={pwDone ? "done" : "current"}
        open={cur === PW}
        onToggle={() => toggle(PW)}
      >
        <PasswordForm onDone={() => { setPwDone(true); setOpen(null); }} />
      </Step>

      <Step n={2} title="准备存储空间" sub={s.hasStorage ? "已找到可以放游戏的存储空间" : "在飞牛里建一个存储空间来放游戏"} state={st(0)} open={cur === 0} onToggle={() => toggle(0)}>
        <StorageStep o={o} ok={s.hasStorage} />
      </Step>

      <Step
        n={3}
        title="建母盘"
        sub={s.base ? `${pro ? s.base.display_name || s.base.name : friendlyName(s.base)} · ${fmtBytes(s.base.logical_size_bytes)}` : "全家共用的游戏都放在这块盘上"}
        state={st(1)}
        open={cur === 1}
        onToggle={() => toggle(1)}
      >
        <BaseStep o={o} />
      </Step>

      <Step
        n={4}
        title="往母盘里装游戏"
        sub={s.installStep === "done" ? (s.baseHasData ? `母盘里已有 ${fmtBytes(s.base?.used_bytes)} 数据` : "已跳过：玩家各自装，夜里自动合并") : "在一台电脑上连接母盘，用 Steam 把游戏装进去"}
        state={st(2)}
        open={cur === 2}
        onToggle={() => toggle(2)}
      >
        <InstallStep o={o} s={s} onChange={() => bump((x) => x + 1)} />
      </Step>

      <Step
        n={5}
        title="添加玩家，连接各自的电脑"
        sub={s.players.length ? `${s.players.length} 位玩家 · ${s.players.filter((p) => p.paired).length} 台电脑已连接过` : "每个人一块自己的游戏盘"}
        state={s.current >= 3 ? (s.complete ? "done" : "current") : "locked"}
        open={cur === 3}
        onToggle={() => toggle(3)}
      >
        <PlayersStep o={o} players={s.players} />
      </Step>

      {s.complete && <DoneCard go={go} />}
    </Page>
  );
}

/* ---------- 第 1 步：存储空间 ---------- */
function StorageStep({ o, ok }: { o: Overview; ok: boolean }) {
  const { refresh } = useData();
  const pools = o.storage.zfs.available ? o.storage.zfs.pools : [];
  const [pro] = useProMode();
  if (ok)
    return (
      <div className="grid gap-2">
        {pools.map((p) => (
          <div key={p.name} className="flex items-center gap-2">
            <Check size={15} className="text-green" /> {zfsPoolLabel(p)}，剩余 {fmtBytes(p.free_bytes)}
          </div>
        ))}
        {o.storage.lvm_bcache.pools.map((p) => (
          <div key={p.name} className="flex items-center gap-2">
            <Check size={15} className="text-green" /> {pro ? `精简池 ${p.vg}/${p.lv}` : "GameVault 存储池"}，剩余 {fmtBytes(p.free_bytes)}
          </div>
        ))}
      </div>
    );
  return (
    <div className="grid gap-3.5">
      <div>
        还没有能放游戏的<Term k="存储空间" />。在飞牛里建一个（建议专门给游戏用，几块机械盘就行）：
      </div>
      <div className="text-[12.5px] text-label-2">
        已经有存储空间却显示没找到？GameVault 只能用文件系统是 <b>ZFS</b> 的存储空间，Btrfs、ext4 的用不了，需要另外拿硬盘建一个 ZFS 的。
      </div>
      <Ol
        items={[
          <>打开飞牛桌面的<b>「存储空间管理」</b>，点<b>「创建存储空间」</b></>,
          <>选要用的硬盘，<b>文件系统选 ZFS</b>（RAID 类型按需要：要容量选条带 / 单盘，要安全选 RAIDZ）</>,
          <>有 NVMe 固态的话，建好后在这个存储空间的<b>「SSD 缓存加速」</b>里加上它，游戏加载会快很多</>,
          <>建好后回到这里，点下面的「重新检测」</>,
        ]}
      />
      <Tip tone="orange">注意：建存储空间会清空所选硬盘上的数据。</Tip>
      <div>
        <Button icon={<RefreshCw size={15} />} onClick={() => refresh()}>
          重新检测
        </Button>
      </div>
    </div>
  );
}

/* ---------- 第 2 步：母盘 ---------- */
const SIZES = [1024, 2048, 4096, 8192];
const planLabel = (f: string) => ({ daily: "每天", weekly: "每周", monthly: "每月", hourly: "每小时" } as Record<string, string>)[f] ?? f;

function BaseStep({ o }: { o: Overview }) {
  const { busy, run } = useAction();
  const [pro] = useProMode();
  const s = setupState(o);
  const zpools = o.storage.zfs.available ? o.storage.zfs.pools : [];
  const thin = o.storage.lvm_bcache.pools;
  // 推荐：没开快照、剩余空间最大的 ZFS 存储空间
  const ranked = [...zpools].sort((a, b) => Number(!!a.fnos_snapshot_plan) - Number(!!b.fnos_snapshot_plan) || b.free_bytes - a.free_bytes);
  const choices: { key: string; engine: "zfs" | "lvm-thin"; pool: string; label: string; free: number; z?: ZfsPool }[] = [
    ...ranked.map((p) => ({ key: "z:" + p.name, engine: "zfs" as const, pool: p.name, label: zfsPoolLabel(p), free: p.free_bytes, z: p })),
    ...thin.map((p) => ({ key: "t:" + p.name, engine: "lvm-thin" as const, pool: `${p.vg}/${p.lv}`, label: pro ? `精简池 ${p.vg}/${p.lv}` : `GameVault 存储池（${p.vg}）`, free: p.free_bytes })),
  ];
  const [key, setKey] = useState("");
  const [size, setSize] = useState(2048);
  const c = choices.find((x) => x.key === key) ?? choices[0];

  if (s.base)
    return (
      <div className="grid gap-2">
        <div className="flex items-center gap-2">
          <Check size={15} className="text-green" /> {pro ? `母盘「${s.base.display_name || s.base.name}」` : "母盘"}已建好，容量 {fmtBytes(s.base.logical_size_bytes)}。
        </div>
        <div className="text-label-2">以后容量不够了，可以在「游戏盘」页里随时扩大，不影响已装的游戏。</div>
      </div>
    );
  if (!c) return <div className="text-label-2">先完成第 1 步。</div>;

  const create = () =>
    run("base", async () => {
      const r = (await api.createBase({ engine: c.engine, pool: c.pool, name: "games_base", size_gb: size, display_name: "母盘", format: true })) as ActionResult & { formatted?: boolean };
      // 自动格式化失败时不能只报「已建好」：否则 Windows 连上看到的是一块没分区的盘，小白会以为坏了
      return { ...r, message: r.formatted === false ? "母盘已建好，但没能自动格式化：连上 Windows 后在「磁盘管理」里把它格式化成 NTFS 就行" : "母盘已建好" };
    });

  return (
    <div className="grid gap-4">
      <div>
        <Term k="母盘" />
        不会一次占满：装多少游戏占多少，建好时几乎不占空间，所以容量可以按「以后可能装多少游戏」来填。
      </div>
      {choices.length > 1 && (
        <Field label="放在哪个存储空间">
          <Select value={c.key} onChange={setKey} options={choices.map((x, i) => ({ value: x.key, label: `${x.label} · 剩余 ${fmtBytes(x.free)}${i === 0 ? "（推荐）" : ""}` }))} />
        </Field>
      )}
      <Field label="容量">
        <div className="flex flex-wrap gap-2">
          {SIZES.map((g) => (
            <button
              key={g}
              type="button"
              onClick={() => setSize(g)}
              className={cn("h-9 rounded-[11px] px-4 text-[13px] font-semibold transition", size === g ? "bg-accent text-white" : "bg-fill text-label hover:bg-fill-2")}
            >
              {g / 1024} TB
            </button>
          ))}
        </div>
      </Field>
      <div className="text-[12.5px] text-label-2">一般 2 TB 够装 30~50 款大型游戏。不确定就选 2 TB，以后不够再扩大。</div>
      {c.z?.fnos_snapshot_plan && (
        <Tip tone="orange">
          这个存储空间开着飞牛的<b>「文件快照」（{planLabel(c.z.fnos_snapshot_plan)}）</b>。快照会把玩家改过的游戏数据一直留着，越用越占空间。
          建议打开飞牛<b>「文件快照」</b>，把这个存储空间的快照计划关掉。
        </Tip>
      )}
      <div>
        <Button variant="primary" icon={<HardDrive size={15} />} loading={busy === "base"} onClick={create}>
          建母盘（{size / 1024} TB）
        </Button>
      </div>
    </div>
  );
}

/* ---------- 第 3 步：装游戏 ---------- */
function InstallStep({ o, s, onChange }: { o: Overview; s: ReturnType<typeof setupState>; onChange: () => void }) {
  const { busy, run } = useAction();
  const [phase, setPhase] = useState<"" | "finishing">("");
  const base = s.base;

  const finish = async () => {
    if (base && s.baseExport && !s.baseOnline) {
      const r = await run("unexp", () => api.unexportVolume({ iqn: s.baseExport!.iqn }), "母盘已收好");
      if (!r) return;
    }
    localStorage.setItem(INSTALL_KEY, "done");
    setPhase("");
    onChange();
  };

  // 断开后自动收尾
  useEffect(() => {
    if (phase === "finishing" && !s.baseOnline) finish();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [phase, s.baseOnline]);

  if (!base) return <div className="text-label-2">先完成第 2 步。</div>;
  if (s.installStep === "done")
    return (
      <div className="grid gap-2">
        <div className="flex items-center gap-2">
          <Check size={15} className="text-green" /> 母盘已经收好（没有连着任何电脑）。
        </div>
        <div className="text-label-2">以后想往母盘里加游戏，不用再连母盘：在自己的游戏盘上装好，夜里会自动合并进母盘。</div>
      </div>
    );

  const href = api.clientScriptUrl({ volume_id: base.id, portal: pagePortal() });
  const disc = api.clientScriptUrl({ volume_id: base.id, portal: pagePortal(), mode: "disconnect" });

  if (phase === "finishing")
    return (
      <div className="grid gap-3.5">
        <div>装好了就把母盘从这台电脑上断开（断开后才能给玩家建游戏盘）：</div>
        <Ol
          items={[
            <>先<b>完全退出 Steam</b>（任务栏右下角 Steam 图标 → 右键 → 退出）</>,
            <>
              <DownloadBtn href={disc}>下载断开脚本</DownloadBtn>
            </>,
            <>在这台电脑上双击运行它。{SMARTSCREEN}</>,
          ]}
        />
        <div className="flex items-center gap-2 text-label-2">
          <LiveDot on color="var(--orange)" /> 等待母盘断开…（断开后这里会自动进入下一步）
        </div>
        <div>
          <Button variant="ghost" onClick={() => setPhase("")}>
            返回
          </Button>
        </div>
      </div>
    );

  return (
    <div className="grid gap-4">
      {s.baseOnline ? (
        <>
          <Tip tone="green">
            <div className="flex items-center gap-2 font-semibold">
              <LiveDot /> 母盘已经连上了一台电脑，现在有 {fmtBytes(base.used_bytes)} 数据
            </div>
          </Tip>
          <div>在那台电脑上用 Steam 把游戏装进母盘：</div>
          <Ol
            items={[
              <>打开 Steam → 左上角<b>「Steam」→「设置」→「存储空间」</b></>,
              <>点上方的盘列表 → <b>「添加驱动器」</b> → 选新出现的那块盘（卷标 GameVault）</>,
              <>以后安装游戏时，安装位置选这块盘。也可以在游戏「属性 → 已安装文件 → 移动安装文件夹」把已有游戏挪过来</>,
              <>战网、米哈游、WeGame 等启动器同理：安装路径选这块盘</>,
            ]}
          />
          <div className="flex flex-wrap gap-2">
            <Button variant="primary" icon={<Check size={15} />} onClick={() => setPhase("finishing")}>
              游戏装好了
            </Button>
          </div>
        </>
      ) : (
        <>
          <div>
            找一台用来装游戏的 Windows 电脑（一般就是你现在用的这台），把母盘连上去。这台电脑之后也可以有自己的游戏盘。
          </div>
          <Ol
            items={[
              <>
                在<b>那台电脑上</b>打开这个网页，点：
                <span className="ml-2 inline-block align-middle">
                  <DownloadBtn href={href}>下载母盘连接脚本</DownloadBtn>
                </span>
              </>,
              <>双击运行下载的文件。{SMARTSCREEN}</>,
              <>看到绿色的「已连接」就好了，「此电脑」里会多出一块叫 GameVault 的盘。这个页面会自动刷新。</>,
            ]}
          />
          {s.baseExport && (
            <Tip>
              母盘已配对过电脑但现在没连着。如果游戏已经装好并断开了，直接点「游戏装好了」。
              <div className="mt-2">
                <Button size="sm" loading={busy === "unexp"} onClick={finish}>
                  游戏装好了
                </Button>
              </div>
            </Tip>
          )}
          <Tip>
            <b>也可以跳过这一步：</b>先给每个人建游戏盘，大家在自己的盘上各装各的，夜里自动合并进母盘，第二天就都能玩了（同一款游戏只占一份空间）。
            <div className="mt-2">
              <Button
                size="sm"
                onClick={() => {
                  localStorage.setItem(INSTALL_KEY, "skip");
                  onChange();
                }}
              >
                跳过，先建玩家游戏盘
              </Button>
            </div>
          </Tip>
        </>
      )}
    </div>
  );
}

/* ---------- 第 4 步：玩家 ---------- */
function PlayersStep({ o, players }: { o: Overview; players: PlayerState[] }) {
  const s = setupState(o);
  const [auto, setAuto] = useState<boolean | null>(null);
  const [hour, setHour] = useState(4);
  const toast = useToast();

  useEffect(() => {
    api
      .merge()
      .then((m) => {
        setAuto(m.schedule.enabled);
        setHour(m.schedule.hour);
      })
      .catch(() => {});
  }, []);

  const [add, setAdd] = useState<{ vol?: string } | null>(null);
  // 第一位玩家加进来时顺手打开夜间自动合并（推荐）
  const onCreated = async () => {
    if (auto === false || auto === null) {
      await api
        .mergeSchedule({ enabled: true, hour })
        .then(() => setAuto(true))
        .catch(() => {});
    }
  };

  return (
    <div className="grid gap-4">
      <div>
        <Button variant="primary" icon={<Plus size={15} />} disabled={!s.base} onClick={() => setAdd({})}>
          添加玩家
        </Button>
      </div>
      <AddPlayerModal open={!!add} volumeId={add?.vol} onClose={() => setAdd(null)} onCreated={onCreated} />

      {players.length > 0 && (
        <div className="grid gap-2.5">
          {players.map((p) => (
            <PlayerRow key={p.vol.id} p={p} color={playerColor(p.name, players.map((x) => x.name))} onContinue={() => setAdd({ vol: p.vol.id })} />
          ))}
        </div>
      )}

      {players.length > 0 && (
        <ConnectSteps />
      )}

      <label className="flex items-start gap-2.5">
        <Checkbox
          label=""
          size="sm"
          checked={!!auto}
          onChange={async (v) => {
            setAuto(v);
            // 保留用户在「合并」页选的时间，不要每次都改回 4 点
            await api.mergeSchedule({ enabled: v, hour }).catch((err: Error) => {
              setAuto(!v);
              toast(`自动合并设置没保存：${err.message}`, true);
            });
          }}
        />
        <span>
          每天 {String(hour).padStart(2, "0")}:00 自动<Term k="合并" />（推荐）
        </span>
      </label>
    </div>
  );
}

function PlayerRow({ p, color, onContinue }: { p: PlayerState; color: string; onContinue: () => void }) {
  const [more, setMore] = useState(false);
  const href = api.clientScriptUrl({ volume_id: p.vol.id, portal: pagePortal() });
  const repair = api.clientScriptUrl({ volume_id: p.vol.id, portal: pagePortal(), pair: true });
  return (
    <div className="rounded-[16px] bg-fill px-4 py-3">
      <div className="flex flex-wrap items-center gap-3">
        <span className="grid h-10 w-10 shrink-0 place-items-center rounded-full text-[15px] font-bold" style={{ background: `color-mix(in srgb, ${color} 18%, var(--card))`, color }}>
          {p.name.slice(0, 1).toUpperCase()}
        </span>
        {/* 状态标签放在名字下面：手机竖屏时右边只留一个按钮，名字和容量不会被挤成一两个字一行 */}
        <div className="min-w-[8rem] flex-1">
          <div className="font-semibold break-words">{p.name}</div>
          <div className="text-[12.5px] text-label-2">
            已用 {fmtBytes(p.vol.used_bytes)}
          </div>
          <div className="mt-1.5">
            {p.online ? (
              <Badge t="green">
                <LiveDot /> 在线
              </Badge>
            ) : p.paired ? (
              <Badge t="blue">已连接过</Badge>
            ) : (
              <Badge t="orange">未连接</Badge>
            )}
          </div>
        </div>
        {!p.paired ? (
          <Button variant="primary" size="sm" onClick={onContinue}>
            继续连接
          </Button>
        ) : (
          <button type="button" className="text-[12.5px] text-label-2 hover:text-label" onClick={() => setMore(!more)}>
            {more ? "收起" : "更多"}
          </button>
        )}
      </div>
      {more && p.paired && (
        <div className="mt-3 flex flex-wrap items-center gap-2 border-t border-sep pt-3 text-[12.5px] text-label-2">
          <DownloadBtn href={href} variant="secondary">
            重新下载（同一台电脑重装系统后用）
          </DownloadBtn>
          <DownloadBtn href={repair} variant="secondary">
            换一台电脑
          </DownloadBtn>
          <span>换电脑后，原来那台电脑就连不上了。</span>
        </div>
      )}
    </div>
  );
}

/* ---------- 完成 ---------- */
function DoneCard({ go }: { go: (p: PageKey) => void }) {
  const [pro] = useProMode();
  return (
    <Card className="bg-[color-mix(in_srgb,var(--green)_10%,transparent)]">
      <div className="flex flex-wrap items-start gap-4">
        <HugeiconsIcon icon={PartyIcon} size={34} strokeWidth={1.5} className="shrink-0 text-green" />
        <div className="min-w-0 flex-1 text-[13.5px] leading-relaxed">
          <div className="text-[17px] font-semibold">全部设置好了</div>
          <div className="mt-1">
            以后的日常：每个人在自己的电脑上照常用 Steam 玩、下载、更新游戏。每天夜里新游戏自动合并进母盘，第二天大家都能玩（电脑一直开着的人，会在夜里空闲时更新）。
          </div>
          <ul className="mt-2 grid gap-1 text-label-2">
            <li>· 加新电脑 / 新玩家：「总览 → 玩家 → 添加玩家」，跟着三步走。</li>
            {pro ? (
              <>
                <li>· 建议做一次「连接」页的一键网络调优（网卡队列、TCP 缓冲），玩家读盘更快。</li>
                <li>· 某个玩家报「磁盘错误」：先看「日志」页，再在 TA 的电脑上对游戏盘跑一次 chkdsk。</li>
              </>
            ) : (
              <>
                <li>· 建议到「连接」页点一次「一键优化」，玩家读盘更快。</li>
                <li>· 有玩家说游戏打不开或报磁盘错误：先看「总览」里的提醒，按提示处理；还解决不了，打开菜单底部的「专业模式」看「日志」页。</li>
              </>
            )}
          </ul>
          <div className="mt-3 flex flex-wrap gap-2">
            <Button variant="primary" icon={<Monitor size={15} />} onClick={() => go("overview")}>
              查看总览
            </Button>
            <Button icon={<ExternalLink size={15} />} onClick={() => go("library")}>
              看看游戏库
            </Button>
            <Button icon={<HelpCircle size={15} />} onClick={() => go("base")}>
              合并设置
            </Button>
            <Button icon={<Monitor size={15} />} onClick={() => go("connect")}>
              网络调优
            </Button>
          </div>
        </div>
      </div>
    </Card>
  );
}

/** 一眼看懂 GameVault：母盘 → 每人一块游戏盘 → 电脑上像本地硬盘；夜里自动合并 */
function ConceptStrip() {
  const node = (icon: typeof HardDriveIcon, color: string, label: ReactNode) => (
    <div className="flex min-w-0 flex-col items-center gap-1.5 text-center">
      <HugeiconsIcon icon={icon} size={28} strokeWidth={1.5} className={color} />
      <span className="text-[12.5px] font-medium leading-tight">{label}</span>
    </div>
  );
  const arrow = <span className="mt-[14px] h-px w-6 shrink-0 bg-sep @psm:w-10" />;
  return (
    <div className="flex flex-wrap items-center gap-x-5 gap-y-3">
      <div className="flex items-start gap-2 @psm:gap-3">
        {node(HardDriveIcon, "text-orange", <Term k="母盘" />)}
        {arrow}
        {node(UserGroupIcon, "text-accent", <>每人一块<Term k="玩家游戏盘" /></>)}
        {arrow}
        {node(ComputerIcon, "text-label-2", "像本地硬盘")}
      </div>
      <div className="flex items-center gap-2 rounded-full bg-fill px-3 py-1.5 text-[12.5px] text-label-2">
        <HugeiconsIcon icon={Moon02Icon} size={16} strokeWidth={1.7} className="text-indigo" />
        新游戏夜里自动<Term k="合并" />
      </div>
    </div>
  );
}

/** 连接一台电脑的三步：用图标和短句代替一大段说明 */
function ConnectSteps() {
  const steps: { icon: typeof HardDriveIcon; title: string; sub: ReactNode }[] = [
    { icon: Share08Icon, title: "把连接脚本发给 TA", sub: "微信、U 盘都行" },
    { icon: ComputerIcon, title: "在 TA 的电脑上双击", sub: <>被拦时点「更多信息 → 仍要运行」</> },
    { icon: HardDriveIcon, title: "Steam 里添加这块盘", sub: "设置 → 存储空间 → 添加驱动器" },
  ];
  return (
    <div className="grid gap-2 @pmd:grid-cols-3">
      {steps.map((x, i) => (
        <div key={i} className="flex items-start gap-3 rounded-[16px] bg-fill px-3.5 py-3">
          <HugeiconsIcon icon={x.icon} size={22} strokeWidth={1.6} className="mt-0.5 shrink-0 text-accent" />
          <div className="min-w-0">
            <div className="text-[13px] font-semibold"><span className="mr-1 text-label-3 tnum">{i + 1}</span>{x.title}</div>
            <div className="mt-0.5 text-[12px] text-label-2">{x.sub}</div>
          </div>
        </div>
      ))}
    </div>
  );
}
