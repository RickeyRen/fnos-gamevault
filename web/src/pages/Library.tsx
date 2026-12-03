import { AnimatePresence, motion } from "motion/react";
import { ChevronDown, RefreshCw, Search } from "lucide-react";
import { useMemo, useState } from "react";
import type { PageKey } from "../App";
import { PageHeader } from "../App";
import { api } from "../lib/api";
import { useData } from "../lib/store";
import { useAction } from "../lib/useAction";
import { fmtAgo, fmtBytes, fmtTime, cn } from "../lib/format";
import type { Game } from "../lib/types";
import { Badge, Button, Card, CardTitle, Empty, Page, Segmented, Skeleton, inputCls, type Tone } from "../ui/core";
import { BarsChart, DonutChart } from "../ui/charts";
import { BytesStat } from "./Overview";

// 键必须和后端 game_scanner 的 status 一致
const STATUS: Record<string, { label: string; tone: Tone; color: string }> = {
  shared_single_copy: { label: "母盘共享", tone: "green", color: "#30d158" },
  shared_drifted: { label: "版本漂移", tone: "orange", color: "#ff9f0a" },
  duplicate_waste: { label: "重复占用", tone: "red", color: "#ff375f" },
  unique_private: { label: "个人独有", tone: "indigo", color: "#5e5ce6" },
};

type Filter = "all" | keyof typeof STATUS;
type Sort = "size" | "name" | "updated";

export default function LibraryPage(_: { go: (p: PageKey) => void }) {
  const { overview: o } = useData();
  const { busy, run } = useAction();
  const [q, setQ] = useState("");
  const [filter, setFilter] = useState<Filter>("all");
  const [sort, setSort] = useState<Sort>("size");
  const [open, setOpen] = useState<string | null>(null);
  const lib = o?.library;

  const games = useMemo(() => {
    if (!lib) return [];
    const kw = q.trim().toLowerCase();
    const g = lib.games.filter((x) => (filter === "all" || x.status === filter) && (!kw || x.name.toLowerCase().includes(kw) || x.appid.includes(kw) || x.owners.some((w) => w.toLowerCase().includes(kw))));
    const upd = (x: Game) => Math.max(0, ...x.instances.map((i) => i.last_updated || 0));
    return g.sort((a, b) => (sort === "size" ? b.size_bytes - a.size_bytes : sort === "name" ? a.name.localeCompare(b.name) : upd(b) - upd(a)));
  }, [lib, q, filter, sort]);

  if (!o) return <Skeleton className="h-[60vh] rounded-[26px]" />;
  const scanning = o.scan_running || busy === "scan";
  const s = lib?.summary;
  const top = lib ? [...lib.games].sort((a, b) => b.size_bytes - a.size_bytes).slice(0, 10) : [];
  const counts = lib
    ? Object.entries(STATUS).map(([k, v]) => ({ name: v.label, value: lib.games.filter((g) => g.status === k).length, color: v.color })).filter((x) => x.value > 0)
    : [];

  return (
    <Page>
      <PageHeader
        title="游戏库"
        sub={lib ? `上次扫描 ${fmtAgo(lib.scanned_at)}（${fmtTime(lib.scanned_at)}）` : "还没扫描过"}
        right={
          <Button variant="primary" icon={<RefreshCw size={15} className={scanning ? "animate-spin" : ""} />} disabled={scanning} onClick={() => run("scan", api.scanLibrary, "已开始扫描，完成后自动刷新")}>
            {scanning ? "扫描中…" : "重新扫描"}
          </Button>
        }
      />

      {!lib || !s || s.total_unique_games === 0 ? (
        <Card>
          <Empty title={lib ? "游戏盘里还没有游戏" : "还没有游戏库数据"}>
            {lib ? `已扫描 ${lib.volumes.length} 块游戏盘，没有找到 Steam 库。装好游戏后点「重新扫描」。` : "点「重新扫描」读取所有游戏盘里的 Steam 库"}
          </Empty>
        </Card>
      ) : (
        <>
          <div className="grid grid-cols-2 gap-3.5 @plg:grid-cols-4">
            <Card hover>
              <div className="text-[12.5px] font-semibold text-label-2">游戏</div>
              <div className="mt-1 text-[32px] font-bold tracking-[-0.03em] tnum">{s.total_unique_games}</div>
              <div className="text-[12px] text-label-2">共 {s.total_installed_instances} 份安装</div>
            </Card>
            <Card hover>
              <div className="text-[12.5px] font-semibold text-label-2">游戏总量</div>
              <BytesStat b={s.total_logical_game_bytes} />
            </Card>
            <Card hover>
              <div className="text-[12.5px] font-semibold text-green-ink">共享已节省</div>
              <BytesStat b={s.shared_saved_bytes} />
              <div className="text-[12px] text-label-2">{s.savings_pct.toFixed(1)}%</div>
            </Card>
            <Card hover>
              <div className="text-[12.5px] font-semibold text-orange-ink">可回收</div>
              <BytesStat b={s.reclaimable_duplicate_bytes + s.temp_leftover_bytes} />
              <div className="text-[12px] text-label-2">重复 {fmtBytes(s.reclaimable_duplicate_bytes)} · 临时 {fmtBytes(s.temp_leftover_bytes)}</div>
            </Card>
          </div>

          <div className="grid gap-3.5 @pxl:grid-cols-[360px_1fr]">
            <Card>
              <CardTitle sub="按共享状态">分布</CardTitle>
              <DonutChart items={counts} height={200} center={`${s.total_unique_games}`} />
              <div className="mt-2 grid grid-cols-2 gap-2">
                {counts.map((c) => (
                  <div key={c.name} className="flex items-center gap-2 text-[12.5px]">
                    <span className="h-2.5 w-2.5 rounded-full" style={{ background: c.color }} />
                    <span className="flex-1">{c.name}</span>
                    <b className="tnum">{c.value}</b>
                  </div>
                ))}
              </div>
            </Card>
            <Card>
              <CardTitle sub="占用最大的 10 款">体积排行</CardTitle>
              <BarsChart
                horizontal
                height={300}
                labels={top.map((g) => g.name)}
                data={top.map((g) => +(g.size_bytes / 1024 ** 3).toFixed(1))}
                colors={top.map((g) => STATUS[g.status]?.color ?? "#8e8e93")}
                color="#0a84ff"
                unit="GB"
              />
            </Card>
          </div>

          <Card pad={false} className="overflow-hidden">
            <div className="flex flex-wrap items-center gap-2.5 px-5 pt-5 pb-3">
              <div className="relative min-w-[200px] flex-1">
                <Search size={15} className="absolute top-1/2 left-3 -translate-y-1/2 text-label-3" />
                <input className={cn(inputCls, "w-full rounded-full pl-9")} placeholder="搜索游戏、AppID、玩家" value={q} onChange={(e) => setQ(e.target.value)} />
              </div>
              <Segmented<Filter>
                id="lib-filter"
                size="sm"
                value={filter}
                onChange={setFilter}
                options={[{ value: "all" as Filter, label: "全部" }, ...Object.entries(STATUS).map(([k, v]) => ({ value: k as Filter, label: v.label }))]}
              />
              <Segmented<Sort>
                id="lib-sort"
                size="sm"
                value={sort}
                onChange={setSort}
                options={[
                  { value: "size", label: "按大小" },
                  { value: "name", label: "按名称" },
                  { value: "updated", label: "按更新" },
                ]}
              />
            </div>
            {games.length === 0 && <Empty title="没有匹配的游戏" />}
            <div className="flex flex-col">
              {games.slice(0, 300).map((g, i) => {
                const st = STATUS[g.status] ?? { label: g.status_label, tone: "gray" as Tone };
                const isOpen = open === g.key;
                return (
                  <div key={g.key} className="border-t border-sep">
                    <motion.button
                      initial={{ opacity: 0 }}
                      animate={{ opacity: 1, transition: { delay: Math.min(i, 20) * 0.02 } }}
                      onClick={() => setOpen(isOpen ? null : g.key)}
                      className="grid w-full items-center gap-3 px-5 py-3 text-left hover:bg-fill @pmd:grid-cols-[minmax(0,1fr)_120px_140px_100px_20px]"
                    >
                      <div className="flex min-w-0 items-center gap-3">
                        <img
                          src={`https://cdn.cloudflare.steamstatic.com/steam/apps/${g.appid}/capsule_184x69.jpg`}
                          alt=""
                          loading="lazy"
                          className="h-[34px] w-[90px] shrink-0 rounded-[8px] bg-fill object-cover"
                          onError={(e) => ((e.target as HTMLImageElement).style.visibility = "hidden")}
                        />
                        <div className="min-w-0">
                          <div className="truncate text-[14px] font-semibold">{g.name}</div>
                          <div className="text-[11.5px] text-label-2">AppID {g.appid}</div>
                        </div>
                      </div>
                      <div>
                        <Badge t={st.tone}>{g.status_label || st.label}</Badge>
                      </div>
                      <div className="truncate text-[12.5px] text-label-2">{g.owners.join("、")}</div>
                      <div className="text-right text-[13px] font-semibold tnum">
                        {fmtBytes(g.size_bytes)}
                        {g.size_estimated && <span className="text-label-3">≈</span>}
                      </div>
                      <motion.span animate={{ rotate: isOpen ? 180 : 0 }} className="hidden text-label-3 @pmd:block">
                        <ChevronDown size={16} />
                      </motion.span>
                    </motion.button>
                    <AnimatePresence initial={false}>
                      {isOpen && (
                        <motion.div initial={{ height: 0, opacity: 0 }} animate={{ height: "auto", opacity: 1 }} exit={{ height: 0, opacity: 0 }} className="overflow-hidden">
                          <div className="grid gap-2 px-5 pb-4 @pmd:pl-[122px]">
                            {g.instances.map((ins) => (
                              <div key={ins.volume_id + ins.install_path} className="grid gap-1 rounded-[14px] bg-fill px-4 py-2.5 text-[12.5px] @psm:grid-cols-[1fr_auto_auto] @psm:gap-4">
                                <span className="font-semibold">
                                  {ins.owner || "—"} <span className="font-normal text-label-2">· {ins.volume_name}</span>
                                </span>
                                <span className="text-label-2">build {ins.buildid || "—"}</span>
                                <span className="text-label-2">{ins.last_updated ? fmtTime(ins.last_updated) : "—"}</span>
                              </div>
                            ))}
                            {g.reclaimable_bytes > 0 && <div className="text-[12px] text-orange-ink">移入母盘共享可回收 {fmtBytes(g.reclaimable_bytes)}</div>}
                          </div>
                        </motion.div>
                      )}
                    </AnimatePresence>
                  </div>
                );
              })}
            </div>
          </Card>
        </>
      )}
    </Page>
  );
}
