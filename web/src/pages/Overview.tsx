import { HugeiconsIcon } from "@hugeicons/react";
import { SparklesIcon } from "@hugeicons/core-free-icons";
import { motion } from "motion/react";
import { AlertOctagon, AlertTriangle, ChevronRight, Gamepad2, Info, Sparkles, UserPlus, Users, Wrench } from "lucide-react";
import { useMemo, useState } from "react";
import type { PageKey } from "../App";
import { PageHeader } from "../App";
import { useData, useProMode, useRangeHistory, timeLabel, type Range } from "../lib/store";
import { computeAlerts, computePlayers, gameIo, playerColor, storageSegments, type Level } from "../lib/derive";
import { setupState } from "../lib/setup";
import { bytesParts, fmtBytes, fmtRate, rateParts, cn } from "../lib/format";
import { fmtWhen, recentPlay } from "../lib/games";
import type { Game } from "../lib/types";
import { Badge, Bar, Button, Card, CardTitle, LiveDot, Page, Segmented, Skeleton, Stat, rise } from "../ui/core";
import { ActivityRings, AreaChart, MiniBars, StackBar } from "../ui/charts";
import { CacheHeat, cacheSource } from "../ui/CacheHeat";
import { AddPlayerModal } from "../ui/AddPlayer";
import { PlayerAvatar } from "../ui/PlayerAvatar";


export default function OverviewPage({ go }: { go: (p: PageKey) => void }) {
  const { overview: o, live, history } = useData();
  const [pro] = useProMode();
  const cacheSrc = cacheSource(o, live);
  const [range, setRange] = useState<Range>("live");
  const [add, setAdd] = useState<{ vol?: string } | null>(null);
  const hist = useRangeHistory(range);

  const alerts = useMemo(() => computeAlerts(o, live), [o, live]);
  const players = useMemo(() => computePlayers(o, live), [o, live]);

  if (!o || !live) return <OverviewSkeleton />;

  const thin = o.storage.lvm_bcache.pools[0];
  // 只看放了游戏盘的 ZFS 存储空间（飞牛的其他存储空间也是 ZFS 池）
  const zfs = o.storage.zfs.pools.find((p) => o.storage.volumes.some((v) => v.engine === "zfs" && v.pool === p.name));
  const bc = live.bcaches[0];
  const pool = thin ?? zfs;
  const online = players.filter((p) => p.online).length;
  const vols = o.storage.volumes;
  const io = gameIo(live, vols);
  const totalRate = io.read_mbs + io.write_mbs;
  const [rateN, rateU] = rateParts(totalRate);

  const labels = hist.map((m) => timeLabel(m.ts, range));
  const series = [
    { name: "读取", data: hist.map((m) => +gameIo(m, vols).read_mbs.toFixed(1)), color: "#0a84ff" },
    { name: "写入", data: hist.map((m) => +gameIo(m, vols).write_mbs.toFixed(1)), color: "#bf5af2" },
  ];
  const peak = Math.max(0, ...series.flatMap((s) => s.data));

  const segs = storageSegments(vols);
  const poolSize = pool?.size_bytes ?? 0;
  // 已用以存储池的真实占用为准；各盘之和对不上的部分（克隆改写过的共享数据、池里的其他文件）单列一项
  const segSum = segs.reduce((s, x) => s + x.bytes, 0);
  const used = pool ? Math.max(segSum, poolSize - (pool.free_bytes ?? 0)) : segSum;
  if (used - segSum > used * 0.005) segs.push({ key: "other", label: "其他（还原点等）", bytes: used - segSum, color: "#8e8e93" });

  const rings = [
    { pct: players.length ? (online / players.length) * 100 : 0, from: "#ff2d55", to: "#ff6b9a", label: "在线玩家" },
    { pct: bc?.hit_ratio_1h_pct ?? o.storage.zfs.arc?.hit_ratio_pct ?? 0, from: "#30d158", to: "#a6f26b", label: "缓存命中" },
    { pct: pool?.cap_pct ?? 0, from: "#0a84ff", to: "#5ac8fa", label: "池已用" },
  ];

  const firstRow = (
    <>
        {/* 第一行：吞吐图 + 三环 */}
        <div className="grid gap-3.5 @pxl:grid-cols-[1fr_340px]">
          <Card>
            <div className="mb-1 flex flex-wrap items-start justify-between gap-4">
              <div>
                <div className="flex items-center gap-2 text-[13px] font-semibold text-label-2">
                  <LiveDot on={totalRate > 0.5} /> {pro ? "游戏盘吞吐" : "游戏盘读写速度"}
                </div>
                <div className="mt-1 flex items-baseline gap-1.5">
                  <Stat value={Number(rateN)} decimals={rateU === "GB/s" ? 2 : rateN.includes(".") ? 1 : 0} size={40} />
                  <span className="text-[17px] font-semibold text-label-2">{rateU}</span>
                </div>
              </div>
              <div className="flex gap-5 text-[12px]">
                <Legend color="#0a84ff" label="读取" value={fmtRate(io.read_mbs)} />
                <Legend color="#bf5af2" label="写入" value={fmtRate(io.write_mbs)} />
                <Legend color="var(--label-3)" label={pro ? "峰值" : "最高"} value={fmtRate(peak)} />
              </div>
            </div>
            {hist.length > 1 ? (
              <AreaChart series={series} labels={labels} height={210} yFormatter={(v) => (v >= 1000 ? `${(v / 1024).toFixed(1)}G` : `${Math.round(v)}M`)} />
            ) : (
              <Skeleton className="h-[210px]" />
            )}
          </Card>
  
          <Card className="flex flex-col">
            <CardTitle sub="过去 1 小时">最近状态</CardTitle>
            <div className="flex flex-1 items-center gap-5">
              <ActivityRings rings={rings} size={150} stroke={15} />
              <div className="flex flex-col gap-3.5">
                <RingStat color="#ff2d55" label="在线玩家" value={`${online}/${players.length}`} />
                <RingStat color="#30d158" label={pro ? "缓存命中" : "加速命中"} value={`${(rings[1].pct || 0).toFixed(0)}%`} />
                <RingStat color="#0a84ff" label="存储已用" value={`${(pool?.cap_pct ?? 0).toFixed(1)}%`} />
              </div>
            </div>
          </Card>
        </div>
  
    </>
  );
  const storageRow = (
    <>
        {/* 第三行：存储构成 + 告警 */}
        <div className="grid gap-3.5 @pxl:grid-cols-[1fr_400px]">
          <Card>
            <CardTitle
              sub={pool ? (pro ? `${thin ? `精简池 ${thin.vg}/${thin.lv}` : zfs?.fnos_label || zfs?.name} · 共 ${fmtBytes(poolSize)}` : undefined) : undefined}
              right={
                <Button size="sm" variant="ghost" onClick={() => go("volumes")}>
                  管理 <ChevronRight size={14} />
                </Button>
              }
            >
              游戏存储
            </CardTitle>
            <div className="mb-1 flex items-baseline gap-1.5">
              <span className="text-[26px] font-bold tracking-[-0.03em]">{fmtBytes(used)}</span>
              <span className="text-[13px] text-label-2">已用，共 {fmtBytes(poolSize)}</span>
            </div>
            <StackBar segments={segs} total={poolSize} height={26} />
            <div className="@container mt-4"><div className="grid gap-x-6 gap-y-2.5 @psm:grid-cols-2">
              {segs.map((s) => (
                <div key={s.key} className="flex items-center gap-2.5 text-[13px]">
                  <span className="h-2.5 w-2.5 rounded-full" style={{ background: s.color }} />
                  <span className="flex-1 truncate">{s.label}</span>
                  <span className="tnum font-semibold text-label-2">{fmtBytes(s.bytes)}</span>
                </div>
              ))}
              <div className="flex items-center gap-2.5 text-[13px]">
                <span className="h-2.5 w-2.5 rounded-full bg-fill ring-1 ring-sep" />
                <span className="flex-1">可用</span>
                <span className="tnum font-semibold text-label-2">{fmtBytes(pool ? pool.free_bytes ?? Math.max(0, poolSize - used) : Math.max(0, poolSize - used))}</span>
              </div>
            </div></div>
            {o.library && (
              <div className="mt-4 flex items-center gap-3 rounded-[16px] bg-[color-mix(in_srgb,var(--green)_10%,transparent)] px-4 py-3">
                <Sparkles size={18} className="text-green" />
                <div className="flex-1 text-[13px]">
                  母盘共享已节省 <b className="text-green-ink">{fmtBytes(o.library.summary.shared_saved_bytes)}</b>
                  {o.library.summary.reclaimable_duplicate_bytes > 0 && (
                    <>
                      ，还有 <b className="text-orange-ink">{fmtBytes(o.library.summary.reclaimable_duplicate_bytes)}</b> 重复可回收
                    </>
                  )}
                </div>
                <Button size="sm" variant="ghost" onClick={() => go("library")}>
                  看详情
                </Button>
              </div>
            )}
          </Card>
  
          <Card>
            <CardTitle right={<Badge t={alerts.some((a) => a.level === "crit") ? "red" : alerts.length ? "orange" : "green"}>{alerts.length ? `${alerts.length} 条` : "一切正常"}</Badge>}>提醒</CardTitle>
            <div className="scroll -mx-1 flex max-h-[330px] flex-col gap-2 px-1">
              {alerts.length === 0 && <div className="py-10 text-center text-[13px] text-label-2">没有需要处理的事项</div>}
              {alerts.map((a, i) => (
                <motion.button
                  key={a.id}
                  initial={{ opacity: 0, x: 12 }}
                  animate={{ opacity: 1, x: 0, transition: { delay: 0.2 + i * 0.04 } }}
                  whileHover={{ x: 2 }}
                  onClick={() => a.to && go(a.to as PageKey)}
                  className={cn("flex items-start gap-3 rounded-[14px] px-3 py-2.5 text-left", levelBg[a.level])}
                >
                  <LevelIcon level={a.level} />
                  <div className="min-w-0 flex-1">
                    <div className="text-[13px] font-semibold">{a.title}</div>
                    {a.detail && <div className="mt-0.5 truncate text-[12px] text-label-2">{a.detail}</div>}
                  </div>
                  {a.to && <ChevronRight size={15} className="mt-0.5 text-label-3" />}
                </motion.button>
              ))}
            </div>
          </Card>
        </div>
  
    </>
  );
  const playersRow = (
    <>
        {/* 第四行：玩家 */}
        <motion.div variants={rise} className="flex items-center gap-2 px-1 pt-2">
          <Users size={17} className="text-label-2" />
          <span className="flex-1 text-[17px] font-bold tracking-[-0.02em]">玩家</span>
          <Button size="sm" icon={<UserPlus size={14} />} onClick={() => setAdd({})}>
            添加玩家
          </Button>
        </motion.div>
        <AddPlayerModal open={!!add} volumeId={add?.vol} onClose={() => setAdd(null)} />
        <div className="grid gap-3.5 @psm:grid-cols-2 @[60rem]:grid-cols-3">
          {players.length === 0 && (
            <Card className="@psm:col-span-2 @[60rem]:col-span-3">
              <div className="grid justify-items-center gap-3 py-6 text-center text-[13px] text-label-2">
                还没有玩家。每台电脑一块自己的游戏盘，母盘里的游戏一开始就都有。
                <Button variant="primary" icon={<UserPlus size={15} />} onClick={() => setAdd({})}>
                  添加第一位玩家
                </Button>
              </div>
            </Card>
          )}
          {players.map((p, i) => {
            const color = playerColor(p.name, players.map((x) => x.name));
            // 电脑没连时盘上的读写是 NAS 自己的（扫描游戏库、合并），不算玩家的活动
            const spark = history.map((m) => (!p.online || m.scan_running || m.nas_io ? 0 : p.volumes.reduce((s, v) => s + ((m.blocks[v.block_name]?.read_mbs ?? 0) + (m.blocks[v.block_name]?.write_mbs ?? 0)), 0)));
            const usedB = p.volumes.reduce((s, v) => s + v.used_bytes, 0);
            const sizeB = p.volumes.reduce((s, v) => s + v.logical_size_bytes, 0);
            // 建好盘但还没在电脑上运行过连接脚本
            const pending = p.volumes.find((v) => v.role === "clone" && !o.iscsi.exports.some((e) => e.volume_id === v.id && e.initiators.length > 0));
            return (
              <Card key={p.name} hover>
                <div className="flex items-center gap-3">
                  <PlayerAvatar name={p.name} color={color} src={o.avatars?.[p.name]} online={p.online} rateMbs={p.rateMbs} size={46} />
                  <div className="min-w-0 flex-1">
                    <div className="truncate text-[15px] font-semibold" title={p.name}>{p.name}</div>
                    <div className="truncate text-[12px] text-label-2">{p.online ? p.ips.join("、") : pending ? "电脑还没连上" : "电脑没开"}</div>
                  </div>
                  {p.online ? (
                    <Badge t="green">
                      <LiveDot /> 在线
                    </Badge>
                  ) : pending ? (
                    <Button size="sm" variant="primary" onClick={() => setAdd({ vol: pending.id })}>
                      继续连接
                    </Button>
                  ) : (
                    <Badge>离线</Badge>
                  )}
                </div>
                <div className="mt-4 flex items-end justify-between gap-3">
                  <div>
                    {p.rateMbs >= 0.05 ? (
                      <div className="text-[22px] font-bold tracking-[-0.02em] whitespace-nowrap tnum">{fmtRate(p.rateMbs)}</div>
                    ) : (
                      <div className="text-[22px] font-bold tracking-[-0.02em] text-label-3">空闲</div>
                    )}
                  </div>
                  <div className="min-w-0 max-w-[55%] flex-1">
                    <MiniBars values={spark} color={color} height={44} bars={24} />
                  </div>
                </div>
                <RecentPlay games={o.library?.games} owner={p.name} />
                <div className="mt-3 flex items-center gap-2.5 border-t border-sep pt-3 text-[12px] text-label-2" title={`自己新装的游戏占 ${fmtBytes(usedB)}，上限 ${fmtBytes(sizeB)}`}>
                  <div className="min-w-0 flex-1"><Bar pct={sizeB ? (usedB / sizeB) * 100 : 0} h={4} color={color} /></div>
                  <span className="shrink-0 tnum">{fmtBytes(usedB)}</span>
                </div>
              </Card>
            );
          })}
        </div>
    </>
  );
  return (
    <Page>
      <PageHeader
        title="总览"
        sub={`${pro ? (o.storage.primary_engine === "zfs" ? "ZFS · " : "LVM-thin + bcache · ") : ""}${players.length} 位玩家 · ${online} 人在线`}
        right={
          <>
            <Segmented<Range>
              id="ov-range"
              value={range}
              onChange={setRange}
              options={[
                { value: "live", label: "实时" },
                { value: "1h", label: "1 小时" },
                { value: "24h", label: "24 小时" },
              ]}
            />
            <Button variant="primary" icon={<Wrench size={15} />} onClick={() => go("base")}>
              合并
            </Button>
          </>
        }
      />

      {!setupState(o).complete && (
        <Card hover className="cursor-pointer" onClick={() => go("setup")}>
          <div className="flex items-center gap-3.5">
            <HugeiconsIcon icon={SparklesIcon} size={28} strokeWidth={1.5} className="shrink-0 text-orange" />
            <div className="min-w-0 flex-1">
              <div className="text-[15px] font-semibold">还差几步就能用了</div>
              <div className="text-[13px] text-label-2">建母盘、加玩家、连电脑</div>
            </div>
            <ChevronRight size={18} className="text-label-3" />
          </div>
        </Card>
      )}

      {/* 专业模式：先看实时数据；简单模式：先看人和提醒，图表放最后（手机上第一屏就能看到谁在线、有没有问题） */}
      {pro ? firstRow : playersRow}
      {/* 第二行：四个指标（专业模式；日常要看的在线人数、可用空间上面和下面都有） */}
      {pro && <div className="grid grid-cols-2 gap-3.5 @plg:grid-cols-4">
        <Tile label="在线玩家" accent="#ff375f">
          <Stat value={online} unit={`/ ${players.length} 人`} />
        </Tile>
        <Tile label="IOPS" accent="#5e5ce6">
          <Stat value={Math.round(io.iops)} />
        </Tile>
        <Tile label={bc ? "bcache 脏数据" : "ARC 命中率"} accent="#30d158">
          {bc ? <BytesStat b={bc.dirty_bytes} /> : <Stat value={o.storage.zfs.arc?.hit_ratio_pct ?? 0} decimals={1} unit="%" />}
        </Tile>
        <Tile label="池可用空间" accent="#0a84ff">
          <BytesStat b={pool?.free_bytes ?? 0} />
        </Tile>
      </div>}

      {/* 缓存命中：此刻（完整的时间热力格在「性能」页） */}
      {pro && cacheSrc && (
        <Card>
          <CardTitle
            sub={cacheSrc === "bcache" ? "bcache · NVMe 缓存 · 每格一批真实 IO" : "ZFS ARC + L2ARC · 每格一批真实 IO"}
            right={
              <Button size="sm" variant="ghost" onClick={() => go("performance")}>
                历史 <ChevronRight size={14} />
              </Button>
            }
          >
            缓存命中
          </CardTitle>
          <CacheHeat live={live} hist={history} src={cacheSrc} range="live" compact />
        </Card>
      )}

      {storageRow}
      {pro ? playersRow : firstRow}
    </Page>
  );
}

const levelBg: Record<Level, string> = {
  crit: "bg-[color-mix(in_srgb,var(--red)_11%,transparent)]",
  warn: "bg-[color-mix(in_srgb,var(--orange)_11%,transparent)]",
  info: "bg-fill",
};
function LevelIcon({ level }: { level: Level }) {
  if (level === "crit") return <AlertOctagon size={17} className="mt-0.5 shrink-0 text-red" />;
  if (level === "warn") return <AlertTriangle size={17} className="mt-0.5 shrink-0 text-orange" />;
  return <Info size={17} className="mt-0.5 shrink-0 text-accent" />;
}

function Legend({ color, label, value }: { color: string; label: string; value: string }) {
  return (
    <div>
      <div className="flex items-center gap-1.5 text-label-2">
        <span className="h-2 w-2 rounded-full" style={{ background: color }} />
        {label}
      </div>
      <div className="mt-0.5 text-[14px] font-semibold tnum">{value}</div>
    </div>
  );
}

function RingStat({ color, label, value }: { color: string; label: string; value: string }) {
  return (
    <div>
      <div className="text-[12px] font-medium text-label-2">{label}</div>
      <div className="text-[22px] leading-tight font-bold tracking-[-0.02em] tnum" style={{ color }}>
        {value}
      </div>
    </div>
  );
}

function Tile({ label, accent, children }: { label: string; accent: string; children: React.ReactNode }) {
  return (
    <Card hover className="relative overflow-hidden">
      <div className="absolute -top-8 -right-8 h-24 w-24 rounded-full opacity-20 blur-2xl" style={{ background: accent }} />
      <div className="mb-1.5 text-[12.5px] font-semibold text-label-2">{label}</div>
      {children}
    </Card>
  );
}

export function BytesStat({ b, size = 32 }: { b: number; size?: number }) {
  const [n, u] = bytesParts(b);
  return <Stat value={Number(n)} decimals={n.includes(".") ? n.split(".")[1].length : 0} unit={u} size={size} />;
}

function OverviewSkeleton() {
  return (
    <div className="flex flex-col gap-3.5">
      <Skeleton className="h-12 w-60" />
      <div className="grid gap-3.5 @pxl:grid-cols-[1fr_340px]">
        <Skeleton className="h-[340px] rounded-[26px]" />
        <Skeleton className="h-[340px] rounded-[26px]" />
      </div>
      <div className="grid grid-cols-2 gap-3.5 @plg:grid-cols-4">
        {[0, 1, 2, 3].map((i) => (
          <Skeleton key={i} className="h-[104px] rounded-[26px]" />
        ))}
      </div>
    </div>
  );
}

/** 玩家卡片里的一行：最近玩了什么（Steam 记在游戏盘里的最后游玩时间） */
function RecentPlay({ games, owner }: { games: Game[] | undefined; owner: string }) {
  const rp = recentPlay(games, owner);
  if (!rp) return null;
  return (
    <div className="mt-2.5 flex min-w-0 items-center gap-2 text-[12px] text-label-2">
      <Gamepad2 size={14} className="shrink-0" />
      <span className="truncate">
        {fmtWhen(rp.ts)}玩了 <span className="font-semibold text-label">{rp.game.name}</span>
      </span>
    </div>
  );
}
