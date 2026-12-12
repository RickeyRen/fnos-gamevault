import { AnimatePresence, motion } from "motion/react";
import { ChevronDown, Gamepad2, RefreshCw, Search } from "lucide-react";
import { useMemo, useState } from "react";
import type { PageKey } from "../App";
import { PageHeader } from "../App";
import { api } from "../lib/api";
import { useData, useProMode } from "../lib/store";
import { useAction } from "../lib/useAction";
import { fmtAgo, fmtBytes, fmtTime, cn } from "../lib/format";
import type { Game } from "../lib/types";
import { Badge, Button, Card, CardTitle, Empty, Page, Segmented, Skeleton, Input, type Tone } from "../ui/core";
import { BarsChart, DonutChart } from "../ui/charts";
import { BytesStat } from "./Overview";

// 键必须和后端 game_scanner 的 status 一致
// label 给专业模式；plain / tip 给普通模式（小白看得懂的说法 + 鼠标悬停解释）
const STATUS: Record<string, { label: string; plain: string; tip: string; tone: Tone; color: string }> = {
  shared_single_copy: { label: "母盘共享", plain: "全家共用", tip: "在母盘里，大家共用一份，不额外占空间", tone: "green", color: "#30d158" },
  shared_drifted: { label: "版本漂移", plain: "有人更新过", tip: "有玩家更新了这款游戏，更新的部分单独占空间；下次合并后又会变回共用", tone: "orange", color: "#ff9f0a" },
  duplicate_waste: { label: "重复占用", plain: "存了好几份", tip: "几块盘各自装了一份，浪费空间；合并进母盘后只需要存一份", tone: "red", color: "#ff375f" },
  unique_private: { label: "个人独有", plain: "只有一人装了", tip: "只装在某位玩家自己的盘上，别人玩不到；想全家都能玩，就合并进母盘", tone: "indigo", color: "#5e5ce6" },
};

/** 手机宽度的副标题：共享的游戏只说「全家共用」，其余补上是谁的盘 */
function mobileSub(g: Game, plain: string): string {
  if (g.status === "shared_single_copy") return plain;
  if (g.status === "shared_drifted") return `全家都能玩 · ${plain}`;
  return `${plain} · ${whoPlays(g)}`;
}

/** 普通模式下「谁能玩」一栏：共享的游戏直接说全家都能玩，不列一长串名字 */
function whoPlays(g: Game): string {
  if (g.status === "shared_single_copy" || g.status === "shared_drifted") return "全家都能玩";
  const names = g.owners.filter(Boolean);
  if (g.status === "unique_private") return names[0] ? `只在 ${names[0]} 的盘上` : "只在一块盘上";
  return names.join("、");
}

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
  const [pro] = useProMode();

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
  const top = lib ? lib.games.filter((g) => g.size_bytes > 0).sort((a, b) => b.size_bytes - a.size_bytes).slice(0, 10) : [];
  const reclaim = s ? s.reclaimable_duplicate_bytes + s.temp_leftover_bytes : 0;
  const counts = lib
    ? Object.entries(STATUS).map(([k, v]) => ({ key: k, name: pro ? v.label : v.plain, value: lib.games.filter((g) => g.status === k).length, color: v.color })).filter((x) => x.value > 0)
    : [];

  return (
    <Page>
      <PageHeader
        title="游戏库"
        sub={
          pro
            ? lib ? `上次扫描 ${fmtAgo(lib.scanned_at)}（${fmtTime(lib.scanned_at)}）` : "还没扫描过"
            : lib ? `${fmtAgo(lib.scanned_at)}更新` : "还没扫描过"
        }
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
          <div className={cn("grid grid-cols-2 gap-3.5", pro || reclaim > 0 ? "@plg:grid-cols-4" : "@plg:grid-cols-2")}>
            <Card hover>
              <div className="text-[12.5px] font-semibold text-label-2">游戏</div>
              <div className="mt-1 text-[32px] font-bold tracking-[-0.03em] tnum">{s.total_unique_games}</div>
              <div className="text-[12px] text-label-2">{pro ? `共 ${s.total_installed_instances} 份安装` : "款"}</div>
            </Card>
            {pro && <Card hover>
              <div className="text-[12.5px] font-semibold text-label-2">游戏总量</div>
              <BytesStat b={s.total_logical_game_bytes} />
            </Card>}
            <Card hover>
              <div className="text-[12.5px] font-semibold text-green-ink">共享已节省</div>
              <BytesStat b={s.shared_saved_bytes} />
              <div className="text-[12px] text-label-2">{pro ? `${s.savings_pct.toFixed(1)}%` : "多亏全家共用一份，不用每人各装一遍"}</div>
            </Card>
            {(pro || reclaim > 0) && <Card hover>
              <div className="text-[12.5px] font-semibold text-orange-ink">{pro ? "可回收" : "还能省出"}</div>
              <BytesStat b={reclaim} />
              <div className="text-[12px] text-label-2">{pro ? `重复 ${fmtBytes(s.reclaimable_duplicate_bytes)} · 临时 ${fmtBytes(s.temp_leftover_bytes)}` : "到「合并」页把重复的游戏收进母盘"}</div>
            </Card>}
          </div>

          {pro && <div className="grid gap-3.5 @pxl:grid-cols-[360px_1fr]">
            {pro && <Card>
              <CardTitle>分布</CardTitle>
              <DonutChart items={counts} height={200} center={`${s.total_unique_games}`} caption="款游戏" />
              <div className="mt-3 grid gap-1.5">
                {counts.map((c) => (
                  <div key={c.name} className="flex items-center gap-2.5 text-[13px]">
                    <span className="h-2.5 w-2.5 shrink-0 rounded-full" style={{ background: c.color }} />
                    <span className="flex-1">{c.name}</span>
                    <b className="tnum">{c.value}</b>
                  </div>
                ))}
              </div>
            </Card>}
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
          </div>}

          <Card pad={false} className="overflow-hidden">
            <div className="flex flex-wrap items-center gap-2.5 px-5 pt-5 pb-3">
              <div className="min-w-[200px] flex-1">
                <Input start={<Search size={15} />} placeholder={pro ? "搜索游戏、AppID、玩家" : "搜索游戏或玩家"} value={q} onChange={(e) => setQ(e.target.value)} />
              </div>
              <Segmented<Filter>
                id="lib-filter"
                size="sm"
                value={filter}
                onChange={setFilter}
                options={[{ value: "all" as Filter, label: "全部" }, ...counts.map((c) => ({ value: c.key as Filter, label: c.name }))]}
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
                const st = STATUS[g.status] ?? { label: g.status_label, plain: g.status_label, tip: "", tone: "gray" as Tone };
                const isOpen = open === g.key;
                return (
                  <div key={g.key} className="border-t border-sep">
                    <motion.button
                      initial={{ opacity: 0 }}
                      animate={{ opacity: 1, transition: { delay: Math.min(i, 20) * 0.02 } }}
                      onClick={() => setOpen(isOpen ? null : g.key)}
                      className="grid w-full grid-cols-[minmax(0,1fr)_auto] items-center gap-3 px-5 py-3 text-left hover:bg-fill @pmd:grid-cols-[minmax(0,1fr)_120px_140px_100px_20px]"
                    >
                      <div className="flex min-w-0 items-center gap-3">
                        {/* 没有封面时显示一个手柄图标，不放首字（「007」会变成一个孤零零的「0」） */}
                        <div className="relative grid h-[34px] w-[90px] shrink-0 place-items-center overflow-hidden rounded-[8px] bg-fill text-label-3">
                          <Gamepad2 size={17} strokeWidth={1.6} />
                          {g.appid && (
                            <img
                              src={g.cover || `https://cdn.cloudflare.steamstatic.com/steam/apps/${g.appid}/capsule_184x69.jpg`}
                              alt=""
                              loading="lazy"
                              crossOrigin="anonymous"
                              className="absolute inset-0 h-full w-full object-cover"
                              onLoad={(e) => isBlankCover(e.target as HTMLImageElement) && ((e.target as HTMLImageElement).style.display = "none")}
                              onError={(e) => {
                                // 没有图就露出下面的手柄图标
                                const img = e.target as HTMLImageElement;
                                img.style.display = "none";
                              }}
                            />
                          )}
                        </div>
                        <div className="min-w-0">
                          <div className="truncate text-[14px] font-semibold">{g.name}</div>
                          {pro && g.appid && <div className="hidden text-[11.5px] text-label-2 @pmd:block">AppID {g.appid}</div>}
                          {/* 手机宽度：状态和「谁能玩」并成一行小字，省掉两行 */}
                          <div className={cn("truncate text-[11.5px] @pmd:hidden", st.tone === "orange" ? "text-orange-ink" : st.tone === "red" ? "text-red-ink" : "text-label-2")}>
                            {pro ? [g.status_label || st.label, g.appid && `AppID ${g.appid}`].filter(Boolean).join(" · ") : mobileSub(g, st.plain)}
                          </div>
                        </div>
                      </div>
                      <div className="hidden @pmd:block">
                        <span title={pro ? undefined : st.tip}>
                          <Badge t={st.tone}>{pro ? g.status_label || st.label : st.plain}</Badge>
                        </span>
                      </div>
                      <div className={"hidden truncate text-[12.5px] text-label-2 @pmd:block"}>{pro ? g.owners.join("、") : whoPlays(g)}</div>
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
                                  {ins.owner || "—"} {pro && <span className="font-normal text-label-2">· {ins.volume_name}</span>}
                                </span>
                                {pro && <span className="text-label-2">build {ins.buildid || "—"}</span>}
                                <span className="text-label-2">{ins.last_updated ? `${pro ? "" : "更新于 "}${fmtTime(ins.last_updated)}` : "—"}</span>
                              </div>
                            ))}
                            {g.reclaimable_bytes > 0 && <div className="text-[12px] text-orange-ink">{pro ? `移入母盘共享可回收 ${fmtBytes(g.reclaimable_bytes)}` : `下次合并后可省出 ${fmtBytes(g.reclaimable_bytes)}`}</div>}
                            {!pro && st.tip && <div className="text-[12px] text-label-2">{st.tip}</div>}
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

/** Steam 对新上架的游戏，旧封面地址会返回一张纯灰占位图：抽几个像素看颜色是否几乎一样，一样就当没有封面 */
function isBlankCover(img: HTMLImageElement) {
  try {
    const c = document.createElement("canvas");
    c.width = 16;
    c.height = 6;
    const x = c.getContext("2d");
    if (!x) return false;
    x.drawImage(img, 0, 0, 16, 6);
    const d = x.getImageData(0, 0, 16, 6).data;
    let min = 255, max = 0;
    for (let i = 0; i < d.length; i += 4) {
      const v = (d[i] + d[i + 1] + d[i + 2]) / 3;
      if (v < min) min = v;
      if (v > max) max = v;
    }
    return max - min < 12;
  } catch {
    return false;
  }
}
