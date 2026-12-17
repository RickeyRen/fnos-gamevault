import { AnimatePresence, motion } from "motion/react";
import { AlertTriangle, CheckCircle2, Download, Gamepad2, Monitor, Network, Server, Trash2, Wrench, Activity } from "lucide-react";
import { useCallback, useEffect, useState, type ReactNode } from "react";
import { api } from "../lib/api";
import { cn, fmtRate, fmtTime } from "../lib/format";
import type { PerfResult, PerfStatus } from "../lib/types";
import { Badge, Button, Card, CardTitle, Spinner } from "./core";
import { useToast } from "./overlay";

const PHASE_LABEL: Record<string, string> = {
  start: "准备",
  net: "测网络带宽",
  seq: "顺序读",
  hot: "重读",
  hot4k: "已缓存数据随机读",
  hot64k: "已缓存数据随机读",
  rand4k: "随机读延迟",
  rand64k: "边玩边加载",
};

const ms = (v?: number) => (v === undefined ? "—" : v < 10 ? `${v.toFixed(2)} ms` : `${Math.round(v)} ms`);
const link = (m?: number) => (!m ? "未知" : m >= 1000 ? `${+(m / 1000).toFixed(1)} Gbps` : `${m} Mbps`);

/** 性能测试：在玩家电脑上跑测速脚本，NAS 汇总两边的数据判断瓶颈、哪些游戏可能会卡 */
export function PerfTestCard() {
  const [st, setSt] = useState<PerfStatus | null>(null);
  const [sel, setSel] = useState("");
  const toast = useToast();
  const load = useCallback(() => api.perftest().then(setSt).catch(() => {}), []);

  useEffect(() => {
    load();
  }, [load]);
  // 下载脚本后一般几分钟内就会在电脑上运行：测试中每 2 秒刷新，平时每 15 秒看一眼
  useEffect(() => {
    const t = setInterval(load, st?.running ? 2000 : 15000);
    return () => clearInterval(t);
  }, [load, st?.running]);

  const items = st?.results ?? [];
  const cur = items.find((x) => x.id === sel) ?? items[0];

  return (
    <Card>
      <CardTitle
        sub="在玩家电脑上实测游戏盘：找出慢在哪、哪些游戏可能会卡"
        right={
          <a href={api.toolScriptUrl("perftest")} download>
            <Button size="sm" variant="primary" icon={<Download size={13} />}>
              下载测速脚本
            </Button>
          </a>
        }
      >
        <span className="flex items-center gap-2">
          <Activity size={17} /> 性能测试
        </span>
      </CardTitle>

      {st?.running && (
        <div className="mb-3 flex items-center gap-2 rounded-[12px] bg-fill px-3.5 py-2.5 text-[13px] font-semibold">
          <Spinner className="text-accent" />
          {st.player} 的电脑正在测试：{PHASE_LABEL[st.phase] ?? st.phase}…
        </div>
      )}

      {items.length === 0 ? (
        !st?.running && (
          <div className="grid gap-1.5 rounded-[14px] bg-fill px-4 py-3 text-[12.5px] text-label-2">
            <span>1. 下载测速脚本，拷到要测的玩家电脑上（这台电脑要已经连着游戏盘）。</span>
            <span>2. 双击运行，会弹管理员确认。大约 1 分钟，只读不写，测试时先别玩游戏、暂停 Steam 下载。</span>
            <span>3. 测完结果显示在这里：链路上哪一段最慢、怎么改善、你库里哪些游戏可能会卡。同一个脚本 7 天内可以在多台电脑上反复用。</span>
          </div>
        )
      ) : (
        <>
          {items.length > 1 && (
            <div className="mb-3 flex flex-wrap gap-1.5">
              {items.slice(0, 8).map((x) => (
                <button
                  key={x.id}
                  onClick={() => setSel(x.id)}
                  className={cn("rounded-full px-3 py-1 text-[12px] font-semibold", x.id === cur?.id ? "bg-accent text-white" : "bg-fill text-label-2")}
                >
                  {x.player} · {fmtTime(x.created_at).slice(5, 16)}
                </button>
              ))}
            </div>
          )}
          <AnimatePresence mode="wait">
            {cur && (
              <motion.div key={cur.id} initial={{ opacity: 0, y: 6 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0 }}>
                <Report r={cur} onDelete={async () => {
                  await api.perftestDelete(cur.id).catch(() => {});
                  setSel("");
                  toast("已删除这次测试");
                  load();
                }} />
              </motion.div>
            )}
          </AnimatePresence>
        </>
      )}
    </Card>
  );
}

function Report({ r, onDelete }: { r: PerfResult; onDelete: () => void }) {
  const d = r.diagnosis;
  const res = r.results;
  // 每个环节标出最严重的一级：主要瓶颈标红，次要问题标橙
  const level = (...ks: string[]): Lvl => {
    const sev = d.bottlenecks.filter((b) => ks.includes(b.key)).map((b) => b.severity);
    return sev.includes("main") ? "main" : sev.includes("minor") ? "minor" : "";
  };
  const nasSeq = r.nas.seq ?? {};
  const util = Math.max(nasSeq.data_util_max ?? 0, r.nas.rand64k?.data_util_max ?? 0, r.nas.rand4k?.data_util_max ?? 0);
  const cpu = Math.max(nasSeq.cpu_pct ?? 0, r.nas.hot?.cpu_pct ?? 0, r.nas.rand64k?.cpu_pct ?? 0);
  const hdd = r.disks.some((x) => x.role === "data" && x.media === "HDD");
  const cache = r.disks.some((x) => x.role === "cache");

  return (
    <div className="grid gap-4">
      {/* 结论 */}
      <div className="flex flex-col gap-3 rounded-[18px] bg-fill px-4 py-3.5 @psm:flex-row @psm:items-center">
        <div className="flex items-center gap-3">
          <span className={cn("grid size-12 shrink-0 place-items-center rounded-[14px] text-[22px] font-bold", {
            "bg-[color-mix(in_srgb,var(--green)_18%,transparent)] text-green-ink": d.tier === "S" || d.tier === "A",
            "bg-[color-mix(in_srgb,var(--accent)_16%,transparent)] text-accent-ink": d.tier === "B",
            "bg-[color-mix(in_srgb,var(--orange)_18%,transparent)] text-orange-ink": d.tier === "C",
            "bg-[color-mix(in_srgb,var(--red)_15%,transparent)] text-red-ink": d.tier === "D",
          })}>
            {d.tier}
          </span>
          <div className="min-w-0">
            <div className="text-[16px] font-bold">
              <span className="text-[12px] font-semibold text-label-2">第一次玩：</span>
              {d.label}
            </div>
            {d.hot_tier !== d.tier && (
              <div className="text-[13.5px] font-semibold">
                <span className="text-[12px] text-label-2">常玩的游戏（NAS 已缓存）：</span>
                <span className="text-green-ink">{d.hot_label}</span>
              </div>
            )}
            <div className="text-[12.5px] text-label-2">{d.headline}</div>
          </div>
        </div>
        <div className="grid shrink-0 gap-0.5 text-[12px] text-label-2 @psm:ml-auto @psm:text-right">
          <span>
            加载 10 GB 游戏数据：第一次约 <b className="text-label">{d.load_10gb_cold}</b>
          </span>
          {d.load_10gb_hot !== d.load_10gb_cold && (
            <span>
              常玩的游戏（NAS 已缓存）约 <b className="text-label">{d.load_10gb_hot}</b>
            </span>
          )}
        </div>
      </div>

      {/* 数字 */}
      <div className="grid gap-2 @plg:grid-cols-[1fr_3fr_3fr]">
        <Group title="网络" cols={1}>
          <Metric label="带宽" value={fmtRate(res.net?.mbs)} sub={`往返 ${ms(res.rtt?.p50)}`} />
        </Group>
        <Group title="第一次玩（数据要从 NAS 硬盘读）">
          <Metric label="顺序读" value={fmtRate(res.seq?.mbs)} sub="进图、读档" />
          <Metric label="随机读延迟" value={ms(res.rand4k?.p50)} sub={`最慢 1%：${ms(res.rand4k?.p99)}`} />
          <Metric label="边玩边加载" value={fmtRate(res.rand64k?.mbs)} sub="64 KB 随机读 × 8" />
        </Group>
        <Group title="常玩的游戏（NAS 已缓存）">
          <Metric label="顺序读" value={fmtRate(res.hot?.mbs)} sub="进图、读档" />
          <Metric label="随机读延迟" value={ms(res.hot4k?.p50)} sub={res.hot4k ? `最慢 1%：${ms(res.hot4k?.p99)}` : "旧版脚本没测"} />
          <Metric label="边玩边加载" value={fmtRate(res.hot64k?.mbs)} sub="64 KB 随机读 × 8" />
        </Group>
      </div>

      {/* 链路 */}
      <div className="grid gap-2 @psm:grid-cols-3">
        <Hop icon={<Monitor size={15} />} title={r.client.name || r.player} lvl={level("wifi")}
          lines={[r.client.wifi ? "无线网络" : `有线 ${link(r.client.link_mbps)}`, r.client.cpu || ""]} />
        <Hop icon={<Network size={15} />} title="网络" lvl={level("bandwidth", "net_slow", "latency", "routed", "iscsi")}
          lines={[`实测 ${fmtRate(res.net?.mbs)}${d.line_mbs ? ` / 线速 ${fmtRate(d.line_mbs)}` : ""}`, r.client.routed ? "经过路由器" : "同一网段直连"]} />
        <Hop icon={<Server size={15} />} title="NAS" lvl={level("disk", "cpu")}
          lines={[`${hdd ? "机械硬盘" : "固态硬盘"}${cache ? " + 读缓存" : ""} · 最忙 ${Math.round(util)}%`, `处理器 ${Math.round(cpu)}%`]} />
      </div>

      {/* 瓶颈 */}
      {d.bottlenecks.length > 0 && (
        <div className="grid gap-2">
          {d.bottlenecks.map((b) => (
            <div key={b.key} className="grid gap-1 rounded-[14px] bg-fill px-4 py-3 text-[12.5px]">
              <div className="flex items-center gap-2 font-semibold text-[13px]">
                {b.severity === "main" ? <AlertTriangle size={15} className="text-red" /> : <AlertTriangle size={15} className={b.severity === "minor" ? "text-orange" : "text-label-3"} />}
                {b.title}
                <Badge t={b.severity === "main" ? "red" : b.severity === "minor" ? "orange" : "gray"} className="ml-auto">
                  {b.severity === "main" ? "主要瓶颈" : b.severity === "minor" ? "次要" : "说明"}
                </Badge>
              </div>
              <div className="text-label-2">{b.detail}</div>
              {b.fix && (
                <div className="flex gap-1.5">
                  <Wrench size={13} className="mt-[2px] shrink-0 text-accent" />
                  <span>{b.fix}</span>
                </div>
              )}
            </div>
          ))}
        </div>
      )}

      {/* 游戏 */}
      <div className="grid gap-2">
        <div className="flex items-center gap-1.5 text-[13px] font-semibold">
          <Gamepad2 size={15} /> 玩起来会怎样
        </div>
        <div className="grid gap-1.5 @plg:grid-cols-2">
          {d.categories.map((c) => (
            <div key={c.key} className="flex gap-2.5 rounded-[14px] bg-fill px-3.5 py-2.5 text-[12.5px]">
              {c.ok ? <CheckCircle2 size={16} className="mt-[1px] shrink-0 text-green" /> : <AlertTriangle size={16} className="mt-[1px] shrink-0 text-orange" />}
              <div className="grid gap-0.5">
                <span className="font-semibold">{c.title}</span>
                <span className="text-label-3">如 {c.examples}</span>
                <span className={c.ok ? "text-label-2" : "text-orange-ink"}>{c.verdict}</span>
              </div>
            </div>
          ))}
        </div>
        {d.library.length > 0 && (
          <div className="grid gap-1 rounded-[14px] bg-fill px-3.5 py-2.5 text-[12.5px]">
            <span className="mb-1 font-semibold">这块盘上对硬盘要求高的游戏</span>
            {d.library.map((g) => (
              <div key={g.name + g.appid} className="flex items-baseline gap-2">
                {g.ok ? <CheckCircle2 size={13} className="shrink-0 translate-y-[2px] text-green" /> : <AlertTriangle size={13} className="shrink-0 translate-y-[2px] text-orange" />}
                <span className="font-semibold">{g.name}</span>
                <span className="truncate text-label-3">{g.why}</span>
                <span className={cn("ml-auto shrink-0", g.ok ? "text-label-2" : "text-orange-ink")}>{g.verdict}</span>
              </div>
            ))}
            {d.library_more > 0 && <span className="text-label-3">还有 {d.library_more} 款没列出</span>}
          </div>
        )}
      </div>

      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-[11.5px] text-label-3">
        <span>{fmtTime(r.created_at)}</span>
        <span>盘 {r.volume_name}{r.client.letter ? `（${r.client.letter}:）` : ""}</span>
        {r.client.nic && <span className="truncate">{r.client.nic}</span>}
        {r.client.files > 0 && <span>抽测 {r.client.files} 个游戏文件</span>}
        <Button size="sm" variant="ghost" icon={<Trash2 size={13} />} className="ml-auto" onClick={onDelete}>
          删除
        </Button>
      </div>
    </div>
  );
}

function Group({ title, children, cols = 3 }: { title: string; children: ReactNode; cols?: 1 | 3 }) {
  return (
    <div className="grid gap-1.5">
      <span className="px-1 text-[11.5px] font-semibold text-label-2">{title}</span>
      <div className={cn("grid gap-2", cols === 3 ? "grid-cols-3" : "grid-cols-1")}>{children}</div>
    </div>
  );
}

function Metric({ label, value, sub }: { label: string; value: string; sub: string }) {
  return (
    <div className="grid gap-0.5 rounded-[14px] bg-fill px-3.5 py-2.5">
      <span className="text-[11.5px] font-semibold text-label-2">{label}</span>
      <span className="text-[18px] font-bold tnum">{value}</span>
      <span className="truncate text-[11px] text-label-3">{sub}</span>
    </div>
  );
}

type Lvl = "main" | "minor" | "";

function Hop({ icon, title, lines, lvl }: { icon: ReactNode; title: string; lines: string[]; lvl: Lvl }) {
  return (
    <div
      className={cn(
        "grid gap-0.5 rounded-[14px] px-3.5 py-2.5 text-[12px]",
        lvl === "main" ? "bg-[color-mix(in_srgb,var(--red)_12%,transparent)]" : lvl === "minor" ? "bg-[color-mix(in_srgb,var(--orange)_12%,transparent)]" : "bg-fill",
      )}
    >
      <span className={cn("flex items-center gap-1.5 text-[12.5px] font-semibold", lvl === "main" && "text-red-ink", lvl === "minor" && "text-orange-ink")}>
        {icon} {title}
        {lvl && <span className="ml-auto text-[11px]">{lvl === "main" ? "瓶颈" : "可改进"}</span>}
      </span>
      {lines.filter(Boolean).map((l) => (
        <span key={l} className="truncate text-label-2">{l}</span>
      ))}
    </div>
  );
}
