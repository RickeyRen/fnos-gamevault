import { AnimatePresence, motion } from "motion/react";
import { ArrowDownToLine, ChevronDown, EyeOff, FolderPlus, Gamepad2, LayoutGrid, List, Moon, RefreshCw, Search } from "lucide-react";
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
import { Modal } from "../ui/overlay";
import { fmtWhen, isIdle, lastTouched } from "../lib/games";
import { AddGameDialog } from "./AddGame";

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

type Filter = "all" | "updates" | "idle" | keyof typeof STATUS;
type View = "wall" | "list";
type Sort = "size" | "name" | "updated";

export default function LibraryPage(_: { go: (p: PageKey) => void }) {
  const { overview: o } = useData();
  const { busy, run } = useAction();
  const [q, setQ] = useState("");
  const [filter, setFilter] = useState<Filter>("all");
  const [sort, setSort] = useState<Sort>("size");
  const [open, setOpen] = useState<string | null>(null);
  const [detail, setDetail] = useState<Game | null>(null);
  const [adding, setAdding] = useState(false);
  const [view, setViewState] = useState<View>(() => (localStorage.getItem("gv-lib-view") as View) || "wall");
  const setView = (v: View) => {
    setViewState(v);
    localStorage.setItem("gv-lib-view", v);
  };
  const lib = o?.library;
  const [pro] = useProMode();

  const games = useMemo(() => {
    if (!lib) return [];
    const kw = q.trim().toLowerCase();
    const pass = (x: Game) => filter === "all" || (filter === "updates" ? !!x.update_available : filter === "idle" ? isIdle(x) : x.status === filter);
    const g = lib.games.filter((x) => pass(x) && (!kw || x.name.toLowerCase().includes(kw) || x.appid.includes(kw) || x.owners.some((w) => w.toLowerCase().includes(kw))));
    return g.sort((a, b) => (sort === "size" ? b.size_bytes - a.size_bytes : sort === "name" ? a.name.localeCompare(b.name) : lastTouched(b) - lastTouched(a)));
  }, [lib, q, filter, sort]);

  if (!o) return <Skeleton className="h-[60vh] rounded-[26px]" />;
  const scanning = o.scan_running || busy === "scan";
  const s = lib?.summary;
  const top = lib ? lib.games.filter((g) => g.size_bytes > 0).sort((a, b) => b.size_bytes - a.size_bytes).slice(0, 10) : [];
  const reclaim = s ? s.reclaimable_duplicate_bytes + s.temp_leftover_bytes : 0;
  const updates = lib ? lib.games.filter((g) => g.update_available) : [];
  const idle = lib ? lib.games.filter((g) => isIdle(g)) : [];
  const idleBytes = idle.reduce((n, g) => n + g.size_bytes, 0);
  const counts = lib
    ? Object.entries(STATUS).map(([k, v]) => ({ key: k, name: pro ? v.label : v.plain, value: lib.games.filter((g) => g.status === k).length, color: v.color })).filter((x) => x.value > 0)
    : [];

  return (
    <Page>
      {lib && <AddGameDialog open={adding} onClose={() => setAdding(false)} lib={lib} />}
      <PageHeader
        title="游戏库"
        sub={
          pro
            ? lib ? `上次扫描 ${fmtAgo(lib.scanned_at)}（${fmtTime(lib.scanned_at)}）` : "还没扫描过"
            : lib ? `${fmtAgo(lib.scanned_at)}更新` : "还没扫描过"
        }
        right={
          <div className="flex gap-2">
            {lib && lib.volumes.length > 0 && (
              <Button icon={<FolderPlus size={15} />} onClick={() => setAdding(true)}>
                添加游戏
              </Button>
            )}
            <Button variant="primary" icon={<RefreshCw size={15} className={scanning ? "animate-spin" : ""} />} disabled={scanning} onClick={() => run("scan", api.scanLibrary, "已开始扫描，完成后自动刷新")}>
              {scanning ? "扫描中…" : "重新扫描"}
            </Button>
          </div>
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

          {(updates.length > 0 || idle.length > 0) && (
            <div className="grid gap-3.5 @plg:grid-cols-2">
              {updates.length > 0 && (
                <Insight
                  icon={<ArrowDownToLine size={18} />}
                  tone="orange"
                  title={`Steam 上有 ${updates.length} 款游戏更新了`}
                  sub="谁先玩谁先下载；今晚合并后全家都是新版本"
                  games={updates}
                  onClick={() => setFilter("updates")}
                />
              )}
              {idle.length > 0 && (
                <Insight
                  icon={<Moon size={18} />}
                  tone="indigo"
                  title={`${idle.length} 款半年没人玩 · ${fmtBytes(idleBytes)}`}
                  sub="不玩了可以在 Steam 里卸载，省出空间"
                  games={idle}
                  onClick={() => setFilter("idle")}
                />
              )}
            </div>
          )}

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
                options={[
                  { value: "all" as Filter, label: "全部" },
                  ...(updates.length ? [{ value: "updates" as Filter, label: `有更新 ${updates.length}` }] : []),
                  ...(idle.length ? [{ value: "idle" as Filter, label: "很久没玩" }] : []),
                  ...(pro || counts.length > 1 ? counts.map((c) => ({ value: c.key as Filter, label: c.name })) : []),
                ]}
              />
              <Segmented<Sort>
                id="lib-sort"
                size="sm"
                value={sort}
                onChange={setSort}
                options={[
                  { value: "size", label: "按大小" },
                  { value: "name", label: "按名称" },
                  { value: "updated", label: "最近玩" },
                ]}
              />
              <Segmented<View>
                id="lib-view"
                size="sm"
                value={view}
                onChange={setView}
                options={[
                  { value: "wall", label: <LayoutGrid size={15} aria-label="封面墙" /> },
                  { value: "list", label: <List size={15} aria-label="列表" /> },
                ]}
              />
            </div>
            {games.length === 0 && <Empty title="没有匹配的游戏" />}
            {view === "wall" && (
              <div className="grid grid-cols-2 gap-3 px-5 pt-1 pb-5 @pmd:grid-cols-3 @pxl:grid-cols-4">
                {games.slice(0, 300).map((g, i) => (
                  <GameTile key={g.key} g={g} i={i} onOpen={() => setDetail(g)} />
                ))}
              </div>
            )}
            {view === "list" && <div className="flex flex-col">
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
                        <Cover g={g} className="h-[34px] w-[90px] rounded-[8px]" />
                        <div className="min-w-0">
                          <div className="flex min-w-0 items-center gap-1.5">
                            <span className="truncate text-[14px] font-semibold">{g.name}</span>
                            {g.update_available && <ArrowDownToLine size={13} className="shrink-0 text-orange" aria-label="Steam 上有更新" />}
                          </div>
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
            </div>}
          </Card>
        </>
      )}
      <GameDetail g={detail} pro={pro} onClose={() => setDetail(null)} />
    </Page>
  );
}

/** 游戏封面：后端查到的真实地址优先；没有封面时露出手柄图标（不放首字：「007」会变成孤零零的「0」） */
function Cover({ g, className }: { g: Game; className?: string }) {
  return (
    <div className={cn("relative grid shrink-0 place-items-center overflow-hidden bg-fill text-label-3", className)}>
      <Gamepad2 size={17} strokeWidth={1.6} />
      {g.appid && (
        <img
          src={g.cover || `https://cdn.cloudflare.steamstatic.com/steam/apps/${g.appid}/capsule_184x69.jpg`}
          alt=""
          loading="lazy"
          crossOrigin="anonymous"
          className="absolute inset-0 h-full w-full object-cover"
          onLoad={(e) => isBlankCover(e.target as HTMLImageElement) && ((e.target as HTMLImageElement).style.display = "none")}
          onError={(e) => ((e.target as HTMLImageElement).style.display = "none")}
        />
      )}
    </div>
  );
}

/** 封面墙的一格：封面 + 名字 + 类型；右上角标「有更新」，底部写最近谁玩过 */
function GameTile({ g, i, onOpen }: { g: Game; i: number; onOpen: () => void }) {
  return (
    <motion.button
      type="button"
      initial={{ opacity: 0, y: 6 }}
      animate={{ opacity: 1, y: 0, transition: { delay: Math.min(i, 24) * 0.015 } }}
      whileTap={{ scale: 0.98 }}
      onClick={onOpen}
      className="group grid min-w-0 content-start gap-2 text-left"
    >
      <div className="relative">
        <Cover g={g} className="aspect-[460/215] w-full rounded-[12px] shadow-[0_1px_3px_rgba(0,0,0,.12)] transition group-hover:shadow-[0_6px_18px_rgba(0,0,0,.18)]" />
        {g.update_available && (
          <span className="absolute top-1.5 right-1.5 inline-flex items-center gap-1 rounded-full bg-black/55 px-2 py-0.5 text-[11px] font-semibold text-white backdrop-blur">
            <ArrowDownToLine size={11} /> 有更新
          </span>
        )}
      </div>
      <div className="min-w-0 px-0.5">
        <div className="truncate text-[13px] font-semibold">{g.name}</div>
        <div className="truncate text-[11.5px] text-label-2">
          {[g.genres?.slice(0, 2).join(" · "), fmtBytes(g.size_bytes)].filter(Boolean).join(" · ")}
        </div>
        {g.last_played ? (
          <div className="truncate text-[11.5px] text-label-3">
            {/* 记录在母盘上时（从旧盘合并来的）不知道是谁玩的，只写时间 */}
            {playedBy(g) ? `${playedBy(g)} · ${fmtWhen(g.last_played)}` : `${fmtWhen(g.last_played)}有人玩过`}
          </div>
        ) : null}
      </div>
    </motion.button>
  );
}

/** 最近是谁玩的：记录在母盘上就不知道是谁 */
function playedBy(g: Game): string | null {
  const ins = g.instances.find((i) => (i.last_played || 0) === g.last_played);
  return ins && ins.role !== "base" ? g.last_player ?? null : null;
}

/** 一条提醒卡：图标 + 一句话 + 几张封面，点了只看这些游戏 */
function Insight({ icon, tone, title, sub, games, onClick }: { icon: React.ReactNode; tone: "orange" | "indigo"; title: string; sub: string; games: Game[]; onClick: () => void }) {
  return (
    <Card hover className="cursor-pointer" >
      <button type="button" onClick={onClick} className="flex w-full items-center gap-3.5 text-left">
        <span className={tone === "orange" ? "text-orange" : "text-indigo"}>{icon}</span>
        <span className="min-w-0 flex-1">
          <span className="block text-[14px] font-semibold">{title}</span>
          <span className="block text-[12px] text-label-2">{sub}</span>
        </span>
        <span className="hidden shrink-0 -space-x-6 @psm:flex">
          {games.slice(0, 3).map((g) => (
            <Cover key={g.key} g={g} className="h-[34px] w-[72px] rounded-[7px] ring-2 ring-[var(--card)]" />
          ))}
        </span>
      </button>
    </Card>
  );
}

/** 点开一款游戏：大横幅、简介、每块盘上的版本和最后游玩 */
function GameDetail({ g, pro, onClose }: { g: Game | null; pro: boolean; onClose: () => void }) {
  const { busy, run } = useAction();
  const manual = g?.key.startsWith("manual:");
  const drop = async () => {
    if (!g) return;
    const r = manual
      ? await run("drop", () => api.removeCustomGame(g.instances[0]?.install_path || g.key.slice(7)), "已移除，正在重新扫描")
      : await run("drop", () => api.hideGame(g.key), "已隐藏");
    if (r) onClose();
  };
  return (
    <Modal open={!!g} onOpenChange={(v) => !v && onClose()} title={g?.name ?? ""} width={560}>
      {g && (
        <div className="grid gap-3.5 text-[13px] leading-relaxed">
          <Cover g={g} className="aspect-[460/215] w-full rounded-[14px]" />
          <div className="flex flex-wrap items-center gap-1.5">
            {!g.appid && g.platform && <Badge t="gray">{g.platform}</Badge>}
            {g.genres?.map((x) => <Badge key={x} t="gray">{x}</Badge>)}
            <span className="text-[12px] text-label-2">{fmtBytes(g.size_bytes)}</span>
          </div>
          {g.blurb && <p className="text-label-2">{g.blurb}</p>}
          {g.update_available && (
            <div className="flex items-start gap-2.5 rounded-[14px] bg-[color-mix(in_srgb,var(--orange)_12%,transparent)] px-3.5 py-2.5">
              <ArrowDownToLine size={15} className="mt-[3px] shrink-0 text-orange" />
              <span>
                <b>Steam 上有新版本</b>
                {g.steam_updated ? <span className="text-label-2">（{fmtWhen(g.steam_updated)}发布）</span> : null}
                <span className="block text-[12px] text-label-2">谁先玩谁的电脑先下载；今晚合并后，全家都是新版本，不用再各自下载</span>
              </span>
            </div>
          )}
          <div className="grid gap-1.5">
            {g.instances.map((ins) => (
              <div key={ins.volume_id + ins.install_path} className="flex items-center gap-3 rounded-[12px] bg-fill px-3.5 py-2 text-[12.5px]">
                <span className="min-w-0 flex-1 truncate font-semibold">{ins.role === "base" ? "母盘" : ins.owner || "—"}</span>
                {pro && <span className="text-label-2">build {ins.buildid || "—"}</span>}
                {g.appid ? <span className="text-label-2">{ins.last_played ? `${fmtWhen(ins.last_played)}玩过` : "没玩过"}</span> : <span className="truncate text-label-2">{ins.install_path}</span>}
              </div>
            ))}
          </div>
          {!g.appid && (
            <Button size="sm" icon={<EyeOff size={14} />} loading={busy === "drop"} onClick={drop} className="justify-self-start">
              {manual ? "从游戏库移除" : "这不是游戏，隐藏"}
            </Button>
          )}
        </div>
      )}
    </Modal>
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
