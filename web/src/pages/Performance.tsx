import { motion } from "motion/react";
import { Cpu, Gauge, MemoryStick, Play, Zap } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import type { PageKey } from "../App";
import { PageHeader } from "../App";
import { computePlayers, friendlyName, playerColor } from "../lib/derive";
import { recentPlay } from "../lib/games";
import { api } from "../lib/api";
import { useData, useProMode, useRangeHistory, timeLabel, type Range } from "../lib/store";
import { useAction } from "../lib/useAction";
import { cn, fmtBytes, fmtRate, fmtTime } from "../lib/format";
import type { BenchItem } from "../lib/types";
import { Badge, Bar, Button, Card, CardTitle, Empty, Page, Segmented, Skeleton, Stat, Select } from "../ui/core";
import { AreaChart, BarsChart } from "../ui/charts";
import { CacheHeat, cacheSource } from "../ui/CacheHeat";
import { PerfTestCard } from "../ui/PerfTest";
import { PlayerAvatar } from "../ui/PlayerAvatar";

export default function PerformancePage(_: { go: (p: PageKey) => void }) {
  const { overview: o, live } = useData();
  const [pro] = useProMode();
  const [range, setRange] = useState<Range>("live");
  const hist = useRangeHistory(range);
  const [devSel, setDevSel] = useState<string[] | null>(null);

  if (!o || !live) return <Skeleton className="h-[60vh] rounded-[26px]" />;
  const labels = hist.map((m) => timeLabel(m.ts, range));
  const sys = live.system;
  const bc = live.bcaches[0];
  const arc = live.zfs_arc;
  const nic = live.primary_nic;
  const cacheSrc = cacheSource(o, live);

  // 默认显示：游戏卷 + bcache + md0
  const gameBlocks = o.storage.volumes.map((v) => v.block_name).filter(Boolean);
  const defaults = [...new Set([...gameBlocks, ...live.bcaches.map((b) => b.name), ...o.storage.lvm_bcache.md_arrays.map((m) => m.name)])].filter((b) => live.blocks[b]);
  const devs = devSel ?? defaults;
  // 设备名换成人话：玩家盘显示「Chen」，母盘显示「母盘」
  const volName = (b: string) => {
    const v = o.storage.volumes.find((x) => x.block_name === b);
    if (!v) return b;
    if (pro) return v.name;
    return v.role === "base" ? "母盘" : v.owner || v.display_name || v.name;
  };
  // 正在读写的玩家盘：谁、多快、最近玩的是哪款
  const allPlayers = computePlayers(o, live);
  const busyPlayers = allPlayers.filter((p) => p.rateMbs >= 1);
  const allDevs = Object.keys(live.blocks).sort();
  const devColors = ["#0a84ff", "#bf5af2", "#ff9f0a", "#30d158", "#ff375f", "#64d2ff", "#5e5ce6", "#ffd60a"];

  return (
    <Page>
      <PageHeader
        title="性能"
        sub={pro ? "CPU、内存、网络、缓存和每块盘的实时读写" : undefined}
        right={
          <Segmented<Range>
            id="perf-range"
            value={range}
            onChange={setRange}
            options={[
              { value: "live", label: "实时" },
              { value: "1h", label: "1 小时" },
              { value: "24h", label: "24 小时" },
            ]}
          />
        }
      />

      <div className={cn("grid grid-cols-2 gap-3.5", pro ? "@plg:grid-cols-4" : "@plg:grid-cols-3 [&>*:last-child]:col-span-2 @plg:[&>*:last-child]:col-span-1")}>
        <Gauge2 icon={<Cpu size={15} />} label="CPU" pct={live.cpu_pct} sub={`负载 ${sys.load_1m.toFixed(2)} / ${sys.load_5m.toFixed(2)}`} color="#0a84ff" />
        <Gauge2 icon={<MemoryStick size={15} />} label="内存" pct={sys.mem_used_pct} sub={`${fmtBytes(sys.mem_used_bytes)} / ${fmtBytes(sys.mem_total_bytes)}`} color="#bf5af2" />
        {pro && <Gauge2 icon={<MemoryStick size={15} />} label="Swap" pct={sys.swap_used_pct} sub={`${fmtBytes(sys.swap_used_bytes)} / ${fmtBytes(sys.swap_total_bytes)}`} color={sys.swap_used_pct > 80 ? "#ff375f" : "#ff9f0a"} />}
        <Gauge2
          icon={<Zap size={15} />}
          label={!pro ? "缓存命中" : bc ? "bcache 命中（1h）" : "ARC 命中"}
          pct={bc ? bc.hit_ratio_1h_pct : arc?.hit_ratio_pct ?? 0}
          sub={!pro ? "越高游戏加载越快" : bc ? `脏数据 ${bc.dirty_data_str} · ${bc.cache_mode}` : arc ? `ARC ${fmtBytes(arc.size_bytes)}` : ""}
          color="#30d158"
        />
      </div>

      <PerfTestCard />

      {cacheSrc && (
        <Card>
          <CardTitle
            sub={
              cacheSrc === "bcache" && bc
                ? `${bc.name} · NVMe 缓存 ${fmtBytes(bc.cache_size_bytes)}，已用 ${bc.cache_used_pct}% · 读写都算 · 命中率每 5 秒结算一次`
                : arc
                  ? `ARC ${fmtBytes(arc.size_bytes)}${arc.l2_size_bytes ? ` · L2ARC ${fmtBytes(arc.l2_size_bytes)}` : ""} · 内存或 NVMe 命中都算命中`
                  : undefined
            }
          >
            缓存命中
          </CardTitle>
          <CacheHeat live={live} hist={hist} src={cacheSrc} range={range} />
        </Card>
      )}

      <div className="grid gap-3.5 @pxl:grid-cols-2">
        <Card>
          <CardTitle sub="CPU 与内存占用">系统</CardTitle>
          <AreaChart
            labels={labels}
            height={210}
            unit="%"
            series={[
              { name: "CPU", data: hist.map((m) => +m.cpu_pct.toFixed(1)), color: "#0a84ff" },
              { name: "内存", data: hist.map((m) => +m.system.mem_used_pct.toFixed(1)), color: "#bf5af2", area: false },
            ]}
            yFormatter={(v) => `${Math.round(v)}%`}
          />
        </Card>
        <Card>
          <CardTitle sub={nic ? `${nic.iface} · 当前 ↓${fmtRate(nic.rx_mbs)} ↑${fmtRate(nic.tx_mbs)}` : undefined}>网络</CardTitle>
          <AreaChart
            labels={labels}
            height={210}
            series={[
              { name: "接收", data: hist.map((m) => +(m.primary_nic?.rx_mbs ?? 0).toFixed(1)), color: "#30d158" },
              { name: "发送", data: hist.map((m) => +(m.primary_nic?.tx_mbs ?? 0).toFixed(1)), color: "#64d2ff" },
            ]}
            yFormatter={(v) => (v >= 1000 ? `${(v / 1024).toFixed(1)}G` : `${Math.round(v)}M`)}
          />
        </Card>
        <Card className="@pxl:col-span-2">
          <CardTitle
            sub="读 + 写"
            right={
              <Select className="!w-48" placeholder="添加设备…" value={null} onChange={(v) => setDevSel([...new Set([...devs, v])])} options={allDevs.filter((d) => !devs.includes(d)).map((d) => ({ value: d, label: volName(d) }))} />
            }
          >
            磁盘吞吐
          </CardTitle>
          {busyPlayers.length > 0 && (
            <div className="mb-3 grid gap-2">
              {busyPlayers.map((p) => {
                const rp = recentPlay(o.library?.games, p.name);
                const fresh = rp && Date.now() / 1000 - rp.ts < 6 * 3600;
                return (
                  <div key={p.name} className="flex items-center gap-2.5 rounded-[12px] bg-fill px-3 py-2 text-[12.5px]">
                    <PlayerAvatar name={p.name} color={playerColor(p.name, allPlayers.map((x) => x.name))} src={o.avatars?.[p.name]} online={p.online} rateMbs={p.rateMbs} size={30} />
                    <span className="min-w-0 flex-1 truncate">
                      <b>{p.name}</b>
                      <span className="text-label-2"> 正在读盘{fresh ? ` · 可能在玩 ${rp!.game.name}` : ""}</span>
                    </span>
                    <span className="shrink-0 font-semibold tnum">{fmtRate(p.rateMbs)}</span>
                  </div>
                );
              })}
            </div>
          )}
          <div className="mb-2 flex flex-wrap gap-1.5">
            {devs.map((d, i) => (
              <button key={d} onClick={() => setDevSel(devs.filter((x) => x !== d))} className="rounded-full px-2.5 py-1 text-[11.5px] font-semibold" style={{ background: `color-mix(in srgb, ${devColors[i % devColors.length]} 18%, transparent)`, color: devColors[i % devColors.length] }} title="点击移除">
                {volName(d)} ×
              </button>
            ))}
          </div>
          <AreaChart
            labels={labels}
            height={190}
            series={devs.map((d, i) => ({
              name: volName(d),
              data: hist.map((m) => +((m.blocks[d]?.read_mbs ?? 0) + (m.blocks[d]?.write_mbs ?? 0)).toFixed(1)),
              color: devColors[i % devColors.length],
              area: i === 0,
            }))}
            yFormatter={(v) => (v >= 1000 ? `${(v / 1024).toFixed(1)}G` : `${Math.round(v)}M`)}
          />
        </Card>
      </div>

      <Bench />
    </Page>
  );
}

function Gauge2({ icon, label, pct, sub, color }: { icon: React.ReactNode; label: string; pct: number; sub: string; color: string }) {
  return (
    <Card hover>
      <div className="flex items-center gap-1.5 text-[12.5px] font-semibold text-label-2">
        {icon}
        {label}
      </div>
      <Stat value={pct} decimals={1} unit="%" className="mt-1" />
      <Bar pct={pct} color={color} className="mt-2" />
      <div className="mt-2 truncate text-[11.5px] text-label-2">{sub}</div>
    </Card>
  );
}

/* ---------- 基准测试 ---------- */
function Bench() {
  const { overview: o } = useData();
  const { busy, run } = useAction();
  const [items, setItems] = useState<BenchItem[]>([]);
  const [running, setRunning] = useState(false);
  const [status, setStatus] = useState("");
  const vols = o?.storage.volumes ?? [];
  const [dev, setDev] = useState("");
  const sel = vols.find((v) => v.device_path === dev) ?? vols[0];

  const load = () =>
    api
      .benchmarks()
      .then((r) => {
        setItems(r.items ?? []);
        setRunning(r.running);
        setStatus(r.status);
      })
      .catch(() => {});
  useEffect(() => {
    load();
  }, []);
  useEffect(() => {
    if (!running) return;
    const t = setInterval(load, 2000);
    return () => clearInterval(t);
  }, [running]);

  const recent = useMemo(() => [...items].slice(0, 8).reverse(), [items]);

  return (
    <Card>
      <CardTitle
        sub="只读、无损，约 10 秒；玩家在线时结果会偏低"
        right={
          <div className="flex items-center gap-2">
            <Select className="!w-56" value={sel?.device_path ?? ""} onChange={setDev} options={vols.map((v) => ({ value: v.device_path, label: friendlyName(v) }))} />
            <Button
              size="sm"
              variant="primary"
              icon={<Play size={13} />}
              loading={running || busy === "bench"}
              disabled={!sel}
              onClick={async () => {
                if (!sel) return;
                const r = await run("bench", () => api.runBench({ device_path: sel.device_path, engine: sel.engine }));
                if (r) {
                  setRunning(true);
                  setTimeout(load, 1500);
                }
              }}
            >
              开始测试
            </Button>
          </div>
        }
      >
        <span className="flex items-center gap-2">
          <Gauge size={17} /> 基准测试
        </span>
      </CardTitle>
      {status && running && <div className="mb-3 text-[12.5px] text-label-2">{status}</div>}
      {items.length === 0 ? (
        <Empty title="还没有测试记录" />
      ) : (
        <div className="grid gap-4 @plg:grid-cols-2">
          <div>
            <div className="mb-1 text-[12.5px] font-semibold text-label-2">顺序读（MB/s）</div>
            <BarsChart labels={recent.map((b) => b.target.split("/").pop() ?? b.target)} data={recent.map((b) => Math.round(b.seq_read_mbs))} color="#0a84ff" height={180} unit="MB/s" />
          </div>
          <div>
            <div className="mb-1 text-[12.5px] font-semibold text-label-2">4K 随机读（IOPS）</div>
            <BarsChart labels={recent.map((b) => b.target.split("/").pop() ?? b.target)} data={recent.map((b) => Math.round(b.rand4k_read_iops))} color="#bf5af2" height={180} />
          </div>
          <div className="grid gap-1.5 @plg:col-span-2">
            {items.slice(0, 6).map((b, i) => (
              <motion.div key={b.id} initial={{ opacity: 0 }} animate={{ opacity: 1, transition: { delay: i * 0.04 } }} className="grid grid-cols-2 gap-x-4 gap-y-1 rounded-[14px] bg-fill px-4 py-2.5 text-[12.5px] @psm:grid-cols-[1.4fr_repeat(4,1fr)]">
                <span className="truncate font-semibold">
                  {b.target.split("/").pop()} <Badge className="ml-1">{b.engine}</Badge>
                </span>
                <span className="tnum">{Math.round(b.seq_read_mbs)} MB/s</span>
                <span className="tnum">{Math.round(b.rand4k_read_iops).toLocaleString()} IOPS</span>
                <span className="tnum text-label-2">
                  {b.avg_lat_ms.toFixed(2)} / {b.p99_lat_ms.toFixed(2)} ms
                </span>
                <span className="text-label-2">{fmtTime(b.created_at)}</span>
              </motion.div>
            ))}
          </div>
        </div>
      )}
    </Card>
  );
}
