import { AnimatePresence, motion } from "motion/react";
import { Download, Link2, Link2Off, Maximize2, Pencil, Plus, RotateCcw, ShieldCheck, Terminal, Trash2, UserPlus } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import type { PageKey } from "../App";
import { PageHeader } from "../App";
import { api } from "../lib/api";
import { useData, useProMode } from "../lib/store";
import { useAction } from "../lib/useAction";
import { friendlyName, roleLabel } from "../lib/derive";
import { fmtBytes, fmtPct, cn } from "../lib/format";
import type { Engine, ExportInfo, SystemInfo, Target, Volume, ZfsPool } from "../lib/types";
import { Badge, Bar, Button, Card, CardTitle, Empty, Field, LiveDot, Page, Segmented, Skeleton, inputCls, type Tone } from "../ui/core";
import { Modal } from "../ui/overlay";
import { AddPlayerModal } from "../ui/AddPlayer";
import { MoreMenu } from "../ui/menu";

const roleTone: Record<string, Tone> = { base: "orange", clone: "blue", private: "indigo", standalone: "gray" };
const engineLabel = (e: string) => (e === "zfs" ? "ZFS" : "LVM-thin");

import { targetOf } from "../lib/setup";
export { targetOf };
/** LVM 卷的 vg/lv 名；ZFS 卷的数据集全名 */
export const volFull = (v: Volume) => (v.engine === "zfs" ? v.full_name : v.full_name || v.name);

export default function VolumesPage(_: { go: (p: PageKey) => void }) {
  const { overview: o } = useData();
  const [eng, setEng] = useState<"all" | Engine>("all");
  const [addPlayer, setAddPlayer] = useState(false);
  const [modal, setModal] = useState<null | { kind: "role" | "refresh" | "script" | "base" | "clone" | "access" | "expand" | "delete"; vol?: Volume }>(null);
  const { busy, run } = useAction();
  const [pro] = useProMode();

  const vols = useMemo(() => (o ? o.storage.volumes.filter((v) => eng === "all" || v.engine === eng) : []), [o, eng]);
  if (!o) return <Skeleton className="h-[60vh] rounded-[26px]" />;

  const thinPools = o.storage.lvm_bcache.pools;
  // 只显示放了游戏卷的 ZFS 池（系统盘、存储空间的池不在这里管）
  const zfsPools = o.storage.zfs.pools.filter((p) => o.storage.volumes.some((v) => v.engine === "zfs" && (v.pool === p.name || v.full_name.startsWith(p.name + "/"))));
  const hasZfs = o.storage.volumes.some((v) => v.engine === "zfs");
  const hasLvm = o.storage.lvm_bcache.available;
  const targets = o.iscsi.targets;
  const order = { base: 0, clone: 1, private: 2, standalone: 3 } as Record<string, number>;
  const sorted = [...vols].sort((a, b) => (order[a.role] ?? 9) - (order[b.role] ?? 9) || a.name.localeCompare(b.name));
  const exportVol = (v: Volume) =>
    run(`ex-${v.id}`, () =>
      api.exportVolume({ volume_id: v.id }).catch((err: Error) => {
        // 没绑定电脑：让用户明确选择「不限电脑」，否则局域网里谁都能读写这块盘
        if (!err.message.includes("还没绑定电脑")) throw err;
        if (!confirm(`${friendlyName(v)} 还没绑定玩家电脑。\n\n不绑定的话，局域网里任何设备都能连上并读写这块盘。建议用「添加玩家」或下载连接脚本，运行时会自动绑定那台电脑。\n\n仍然不限电脑开放？`)) throw new Error("已取消");
        return api.exportVolume({ volume_id: v.id, open: true });
      }),
    );
  const unexportVol = (v: Volume, t: Target, online: boolean) => {
    if (online && !confirm(`${friendlyName(v)} 有玩家电脑正连着，强制停止会让对方的游戏盘突然消失（正在玩的游戏会崩溃），继续？`)) return;
    run(`un-${v.id}`, () => api.unexportVolume({ iqn: t.iqn, force: online }));
  };

  return (
    <Page>
      <PageHeader
        title="游戏盘"
        sub="每位玩家一块游戏盘，都从母盘复制而来：刚建好不占空间，只多占自己新装的游戏"
        right={
          <>
            {pro && hasZfs && hasLvm && (
              <Segmented
                id="vol-eng"
                value={eng}
                onChange={setEng}
                options={[
                  { value: "all", label: "全部" },
                  { value: "lvm-thin", label: "LVM-thin" },
                  { value: "zfs", label: "ZFS" },
                ]}
              />
            )}
            {pro && (
              <Button variant="ghost" onClick={() => setModal({ kind: "clone" })} title="手动选母盘、起卷名；建好后要自己导出、下载连接脚本">
                新建克隆（高级）
              </Button>
            )}
            {/* 普通模式：已经有母盘就不再摆「新建母盘」，免得误建第二块 */}
            {(pro || !sorted.some((v) => v.role === "base")) && (
              <Button icon={<Plus size={15} />} onClick={() => setModal({ kind: "base" })}>
                新建母盘
              </Button>
            )}
            <Button variant="primary" icon={<UserPlus size={15} />} onClick={() => setAddPlayer(true)}>
              添加玩家
            </Button>
          </>
        }
      />

      <AddPlayerModal open={addPlayer} onClose={() => setAddPlayer(false)} />

      {/* 池 */}
      <div className="grid gap-3.5 @pmd:grid-cols-[repeat(auto-fit,minmax(340px,1fr))]">
        {(eng !== "zfs" ? thinPools : []).map((p) => (
          <Card key={p.name}>
            <CardTitle sub={pro ? `${p.vg}/${p.lv} · chunk ${fmtBytes(p.chunk_size)}` : "所有游戏盘共用这块空间"} right={pro ? <Badge t="indigo">LVM-thin</Badge> : undefined}>
              {pro ? "精简池" : "游戏存储空间"}
            </CardTitle>
            <PoolBar label={pro ? "数据" : "已用"} pct={p.cap_pct} left={`${fmtBytes(p.alloc_bytes)} / ${fmtBytes(p.size_bytes)}`} />
            {pro && (
              <>
                <div className="h-3" />
                <PoolBar label="元数据" pct={p.metadata_pct} left={fmtPct(p.metadata_pct)} />
              </>
            )}
          </Card>
        ))}
        {(eng !== "lvm-thin" ? zfsPools : []).map((p) => (
          <Card key={p.name}>
            <CardTitle
              sub={pro ? `${p.fnos_label ? p.fnos_label + " · " : ""}碎片 ${p.frag_pct}% · 去重 ${p.dedup_ratio}` : "放游戏盘的飞牛存储空间"}
              right={<Badge t={p.health === "ONLINE" ? "green" : "red"}>{pro ? p.health : p.health === "ONLINE" ? "正常" : "有故障"}</Badge>}
            >
              {pro ? (
                <span className="flex min-w-0 items-baseline gap-1.5">
                  ZFS 池 <span className="truncate text-label-2">{p.name}</span>
                </span>
              ) : (
                p.fnos_label || "游戏存储空间"
              )}
            </CardTitle>
            <PoolBar label="已用" pct={p.cap_pct} left={`${fmtBytes(p.alloc_bytes)} / ${fmtBytes(p.size_bytes)}`} />
          </Card>
        ))}
      </div>

      {/* 卷列表 */}
      <Card pad={false} className="overflow-hidden">
        <div className="flex items-center justify-between px-5 pt-5 pb-3">
          <div className="text-[15px] font-semibold">{pro ? "全部卷" : "游戏盘"} · {sorted.length}</div>
        </div>
        {sorted.length === 0 && <Empty title="没有游戏盘">点上方的「新建母盘」开始</Empty>}
        <div className="flex flex-col">
          <AnimatePresence initial={false}>
            {sorted.map((v, i) => {
              const t = targetOf(v, targets);
              const online = !!t?.active_clients.length;
              const pct = v.logical_size_bytes ? (v.used_bytes / v.logical_size_bytes) * 100 : 0;
              return (
                <motion.div
                  key={v.id}
                  layout
                  initial={{ opacity: 0, y: 8 }}
                  animate={{ opacity: 1, y: 0, transition: { delay: i * 0.035 } }}
                  exit={{ opacity: 0 }}
                  className="grid items-center gap-x-4 gap-y-2 border-t border-sep px-5 py-3.5 @pmd:grid-cols-[minmax(0,1.3fr)_minmax(0,1fr)_auto] @[60rem]:grid-cols-[minmax(0,1.6fr)_minmax(0,1fr)_minmax(0,1.2fr)_auto]"
                >
                  <div className="min-w-0">
                    <div className="flex items-center gap-2">
                      <span className="truncate text-[14.5px] font-semibold">{friendlyName(v)}</span>
                      <Badge t={roleTone[v.role] ?? "gray"}>{roleLabel(v.role)}</Badge>
                    </div>
                    <div className="mt-0.5 truncate text-[12px] text-label-2">
                      {pro ? (
                        <>
                          {engineLabel(v.engine)} · {v.name}
                          {v.origin && ` · 源自 ${v.origin.split("/").pop()}`}
                        </>
                      ) : v.role === "base" ? (
                        "装全家共享的游戏，玩家盘都从这里复制"
                      ) : v.role === "clone" ? (
                        "从母盘复制，母盘里的游戏都能直接玩"
                      ) : (
                        "单独的一块盘，不和母盘共享"
                      )}
                    </div>
                  </div>
                  <div className="min-w-0 text-[13px]">
                    {/* 简单模式下盘名里已经有玩家名（「Chen 的游戏盘」），不再重复一行 */}
                    {(pro || (v.role !== "base" && !(v.owner && friendlyName(v).includes(v.owner)))) && (
                      <div className="font-medium">{v.owner || <span className="text-label-3">未分配</span>}</div>
                    )}
                    <div className="mt-0.5 flex flex-wrap items-center gap-x-1.5 gap-y-1 text-[12px] text-label-2">
                      {t ? (
                        <>
                          <LiveDot on={online} />
                          {online ? (pro ? t.active_clients.map((c) => c.client_ip).join("、") : "玩家电脑已连上") : pro ? "已导出，未连接" : "等玩家电脑连接"}
                        </>
                      ) : v.role === "base" && !pro ? (
                        "不直接给玩家用"
                      ) : pro ? (
                        "未导出 iSCSI"
                      ) : (
                        "还没开放给玩家电脑"
                      )}
                      {t && <AccessBadge e={o.iscsi.exports.find((x) => x.iqn === t.iqn)} />}
                    </div>
                  </div>
                  <div className="@pmd:col-span-2 @[60rem]:col-span-1">
                    <div className="mb-1 flex justify-between text-[12px] text-label-2">
                      <span className="tnum">
                        {fmtBytes(v.used_bytes)} / {fmtBytes(v.logical_size_bytes)}
                      </span>
                      <span className="tnum">{pct.toFixed(0)}%</span>
                    </div>
                    <Bar pct={pct} color={pct > 90 ? "var(--red)" : pct > 75 ? "var(--orange)" : "var(--accent)"} />
                  </div>
                  {!pro && (
                    <div className="flex items-center gap-1.5 @pmd:col-start-3 @pmd:row-span-2 @pmd:row-start-1 @pmd:justify-end @[60rem]:col-start-4 @[60rem]:row-span-1">
                      {v.role !== "base" &&
                        (t ? (
                          <Button size="sm" icon={<Terminal size={13} />} onClick={() => setModal({ kind: "script", vol: v })} title="下载后拷到玩家电脑上双击运行">
                            连接脚本
                          </Button>
                        ) : (
                          <Button size="sm" variant="primary" icon={<Link2 size={13} />} loading={busy === `ex-${v.id}`} onClick={() => exportVol(v)}>
                            开放给玩家电脑
                          </Button>
                        ))}
                      <MoreMenu
                        items={[
                          { key: "role", label: "改名字 / 归属", icon: <Pencil size={14} />, onSelect: () => setModal({ kind: "role", vol: v }) },
                          ...(t ? [{ key: "access", label: "只允许哪台电脑连接", icon: <ShieldCheck size={14} />, onSelect: () => setModal({ kind: "access", vol: v }) }] : []),
                          { key: "expand", label: "扩大容量", icon: <Maximize2 size={14} />, onSelect: () => setModal({ kind: "expand", vol: v }) },
                          ...(v.role === "clone"
                            ? [{ key: "refresh", label: "清空，恢复成和母盘一样", icon: <RotateCcw size={14} />, danger: true, separate: true, onSelect: () => setModal({ kind: "refresh", vol: v }) }]
                            : []),
                          ...(t ? [{ key: "un", label: "停止开放给玩家电脑", icon: <Link2Off size={14} />, danger: true, separate: v.role !== "clone", onSelect: () => unexportVol(v, t, online) }] : []),
                          { key: "del", label: "删除这块盘", icon: <Trash2 size={14} />, danger: true, separate: !t && v.role !== "clone", onSelect: () => setModal({ kind: "delete", vol: v }) },
                        ]}
                      />
                    </div>
                  )}
                  {pro && (
                  <div className="flex flex-wrap gap-1.5 @pmd:col-start-3 @pmd:row-span-2 @pmd:row-start-1 @pmd:justify-end @[60rem]:col-start-4 @[60rem]:row-span-1">
                    <IconBtn title="改名字 / 归属" onClick={() => setModal({ kind: "role", vol: v })}>
                      <Pencil size={15} />
                    </IconBtn>
                    {v.role === "clone" && (
                      <IconBtn title="清空这块盘，恢复成和母盘一样" onClick={() => setModal({ kind: "refresh", vol: v })}>
                        <RotateCcw size={15} />
                      </IconBtn>
                    )}
                    <IconBtn title="扩大容量" onClick={() => setModal({ kind: "expand", vol: v })}>
                      <Maximize2 size={15} />
                    </IconBtn>
                    {t ? (
                      <>
                        <IconBtn title="只允许哪台电脑连接" onClick={() => setModal({ kind: "access", vol: v })}>
                          <ShieldCheck size={15} />
                        </IconBtn>
                        <IconBtn title="下载连接脚本（在玩家电脑上双击运行）" onClick={() => setModal({ kind: "script", vol: v })}>
                          <Terminal size={15} />
                        </IconBtn>
                        <IconBtn
                          title={pro ? "取消 iSCSI 导出" : "停止开放给玩家电脑"}
                          danger
                          loading={busy === `un-${v.id}`}
                          onClick={() => unexportVol(v, t, online)}
                        >
                          <Link2Off size={15} />
                        </IconBtn>
                      </>
                    ) : v.role === "base" && !pro ? null : (
                      <IconBtn title={pro ? "导出为 iSCSI 磁盘" : "开放给玩家电脑"} loading={busy === `ex-${v.id}`} onClick={() => exportVol(v)}>
                        <Link2 size={15} />
                      </IconBtn>
                    )}
                    <IconBtn title="删除这块盘" danger onClick={() => setModal({ kind: "delete", vol: v })}>
                      <Trash2 size={15} />
                    </IconBtn>
                  </div>
                  )}
                  {v.warnings.length > 0 && <div className="text-[12px] text-orange-ink @pmd:col-span-3 @[60rem]:col-span-4">⚠ {v.warnings.join("；")}</div>}
                </motion.div>
              );
            })}
          </AnimatePresence>
        </div>
      </Card>

      <RoleModal vol={modal?.kind === "role" ? modal.vol : undefined} bases={o.storage.volumes.filter((v) => v.role === "base")} onClose={() => setModal(null)} />
      <RefreshModal vol={modal?.kind === "refresh" ? modal.vol : undefined} all={o.storage.volumes} targets={targets} onClose={() => setModal(null)} />
      <ScriptModal vol={modal?.kind === "script" ? modal.vol : undefined} targets={targets} onClose={() => setModal(null)} />
      <AccessModal vol={modal?.kind === "access" ? modal.vol : undefined} targets={targets} exports={o.iscsi.exports} onClose={() => setModal(null)} />
      <ExpandModal vol={modal?.kind === "expand" ? modal.vol : undefined} exported={!!(modal?.vol && targetOf(modal.vol, targets))} onClose={() => setModal(null)} />
      <DeleteModal vol={modal?.kind === "delete" ? modal.vol : undefined} all={o.storage.volumes} targets={targets} onClose={() => setModal(null)} />
      <CreateBaseModal open={modal?.kind === "base"} onClose={() => setModal(null)} />
      <CreateCloneModal open={modal?.kind === "clone"} onClose={() => setModal(null)} />
    </Page>
  );
}

function PoolBar({ label, pct, left }: { label: string; pct: number; left: string }) {
  const c = pct >= 90 ? "var(--red)" : pct >= 80 ? "var(--orange)" : "var(--accent)";
  return (
    <div>
      <div className="mb-1.5 flex items-baseline justify-between">
        <span className="text-[12.5px] font-semibold text-label-2">{label}</span>
        <span className="text-[12px] text-label-2 tnum">{left}</span>
      </div>
      <div className="flex items-center gap-3">
        <Bar pct={pct} color={c} h={10} className="flex-1" />
        <span className="w-14 text-right text-[17px] font-bold tnum" style={{ color: c }}>
          {pct.toFixed(1)}%
        </span>
      </div>
    </div>
  );
}

function IconBtn({ children, title, onClick, danger, loading }: { children: React.ReactNode; title: string; onClick: () => void; danger?: boolean; loading?: boolean }) {
  return (
    <motion.button
      whileTap={{ scale: 0.9 }}
      whileHover={{ scale: 1.08 }}
      title={title}
      aria-label={title}
      onClick={onClick}
      disabled={loading}
      className={cn("grid h-8 w-8 place-items-center rounded-full bg-fill transition-colors disabled:opacity-50", danger ? "text-red hover:bg-[color-mix(in_srgb,var(--red)_14%,transparent)]" : "text-accent-ink hover:bg-[color-mix(in_srgb,var(--accent)_14%,transparent)]")}
    >
      {loading ? <span className="h-3.5 w-3.5 animate-spin rounded-full border-2 border-current border-t-transparent" /> : children}
    </motion.button>
  );
}

/* ---------- 设置角色 ---------- */
function RoleModal({ vol, bases, onClose }: { vol?: Volume; bases: Volume[]; onClose: () => void }) {
  const { busy, run } = useAction();
  const [form, setForm] = useState({ role: "", owner: "", display_name: "", parent_base: "", notes: "" });
  const [lastId, setLastId] = useState("");
  if (vol && vol.id !== lastId) {
    setLastId(vol.id);
    setForm({ role: vol.role || "standalone", owner: vol.owner, display_name: vol.display_name, parent_base: vol.origin, notes: vol.notes });
  }
  const set = (k: keyof typeof form) => (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement | HTMLTextAreaElement>) => setForm({ ...form, [k]: e.target.value });
  return (
    <Modal
      open={!!vol}
      onOpenChange={(v) => !v && onClose()}
      title="角色和归属"
      description={vol?.name}
      footer={
        <>
          <Button onClick={onClose}>取消</Button>
          <Button variant="primary" loading={busy === "role"} onClick={async () => vol && (await run("role", () => api.setRole({ volume_id: vol.id, ...form }), "已保存")) && onClose()}>
            保存
          </Button>
        </>
      }
    >
      <div className="grid gap-3.5">
        <Field label="角色">
          <Segmented
            id="role-pick"
            value={form.role}
            onChange={(r) => setForm({ ...form, role: r })}
            options={["base", "clone", "private", "standalone"].map((r) => ({ value: r, label: roleLabel(r) }))}
          />
        </Field>
        <div className="grid gap-3.5 @psm:grid-cols-2">
          <Field label="玩家">
            <input className={inputCls} value={form.owner} onChange={set("owner")} placeholder="玩家名字" />
          </Field>
          <Field label="显示名称">
            <input className={inputCls} value={form.display_name} onChange={set("display_name")} placeholder="可选" />
          </Field>
        </div>
        {form.role === "clone" && (
          <Field label="所属母盘">
            <select className={inputCls} value={form.parent_base} onChange={set("parent_base")}>
              <option value="">—</option>
              {bases.map((b) => (
                <option key={b.id} value={volFull(b)}>
                  {friendlyName(b)}
                </option>
              ))}
            </select>
          </Field>
        )}
        <Field label="备注">
          <textarea className={cn(inputCls, "h-20 py-2")} value={form.notes} onChange={set("notes")} />
        </Field>
      </div>
    </Modal>
  );
}

/* ---------- 重置克隆 ---------- */
function RefreshModal({ vol, all, targets, onClose }: { vol?: Volume; all: Volume[]; targets: Target[]; onClose: () => void }) {
  const { busy, run } = useAction();
  const [force, setForce] = useState(false);
  const base = vol && all.find((b) => b.role === "base" && (volFull(b) === vol.origin || vol.origin.startsWith(volFull(b)) || b.name === vol.origin.split("/").pop()));
  const t = vol && targetOf(vol, targets);
  const online = !!t?.active_clients.length;
  return (
    <Modal
      open={!!vol}
      onOpenChange={(v) => !v && onClose()}
      title="重置到母盘"
      description={vol ? `${friendlyName(vol)} 上的所有改动会被丢弃，回到母盘最新状态` : undefined}
      footer={
        <>
          <Button onClick={onClose}>取消</Button>
          <Button
            variant="danger"
            disabled={!base || (online && !force)}
            loading={busy === "refresh"}
            onClick={async () =>
              vol && base && (await run("refresh", () => api.refreshClone({ engine: vol.engine, clone_full_name: volFull(vol), base_full_name: volFull(base), block_name: vol.block_name, force }))) && onClose()
            }
          >
            重置
          </Button>
        </>
      }
    >
      <div className="grid gap-3 text-[13px]">
        <Row k="母盘" v={base ? friendlyName(base) : <span className="text-red">找不到对应母盘（先在角色里设置所属母盘）</span>} />
        <Row k="当前差分占用" v={vol ? fmtBytes(vol.used_bytes) : ""} />
        <Row k="连接状态" v={online ? <span className="text-orange-ink">在线：{t!.active_clients.map((c) => c.client_ip).join("、")}</span> : "无人连接"} />
        {online && (
          <label className="flex items-center gap-2 rounded-[12px] bg-[color-mix(in_srgb,var(--red)_10%,transparent)] px-3 py-2.5">
            <input type="checkbox" checked={force} onChange={(e) => setForce(e.target.checked)} />
            我知道对方会掉盘，强制执行
          </label>
        )}
      </div>
    </Modal>
  );
}

export function Row({ k, v }: { k: string; v: React.ReactNode }) {
  return (
    <div className="flex items-start justify-between gap-4 border-b border-sep pb-2.5 last:border-0">
      <span className="text-label-2">{k}</span>
      <span className="text-right font-medium">{v}</span>
    </div>
  );
}

/* ---------- 连接脚本（下载 .cmd，双击运行） ---------- */
function useSystem(open: boolean) {
  const [sys, setSys] = useState<SystemInfo | null>(null);
  useEffect(() => {
    if (open && !sys) api.system().then(setSys).catch(() => {});
  }, [open, sys]);
  return sys;
}

export function ScriptModal({ vol, targets, onClose }: { vol?: Volume; targets: Target[]; onClose: () => void }) {
  const t = vol && targetOf(vol, targets);
  const sys = useSystem(!!vol);
  const [portal, setPortal] = useState("");
  const [clean, setClean] = useState(false);
  const [pro] = useProMode();
  // 默认选速度最快的网口
  const ips = [...(sys?.nas_ips ?? [])].sort((a, b) => b.speed_mbps - a.speed_mbps);
  const p = portal || ips[0]?.ip || "";
  const url = vol && p ? api.clientScriptUrl({ volume_id: vol.id, portal: p, mcs: 1, clean }) : "";
  return (
    <Modal
      open={!!vol}
      onOpenChange={(v) => !v && onClose()}
      title="玩家电脑一键连接"
      description="下载后拷到玩家电脑上双击运行（会弹管理员确认）"
      width={560}
      footer={
        <a href={url || undefined} download onClick={() => setTimeout(onClose, 300)}>
          <Button variant="primary" icon={<Download size={15} />} disabled={!url}>
            下载连接脚本
          </Button>
        </a>
      }
    >
      <div className="grid gap-3.5 text-[13px]">
        {!pro && ips.length <= 1 ? (
          <div className="text-label-2">
            NAS 地址：<b className="text-label">{p || "读取中…"}</b>
          </div>
        ) : (
        <Field label="走哪个网口" hint="选玩家电脑能直接访问、速度最快的那个 IP">
          <select className={inputCls} value={p} onChange={(e) => setPortal(e.target.value)}>
            {ips.map((x) => (
              <option key={x.ip} value={x.ip}>
                {x.ip}（{x.iface}
                {x.speed_mbps ? `，${x.speed_mbps >= 1000 ? x.speed_mbps / 1000 + "G" : x.speed_mbps + "M"}` : ""}）
              </option>
            ))}
          </select>
        </Field>
        )}
        {pro && <label className="flex items-start gap-2 rounded-[12px] bg-fill px-3 py-2.5">
          <input type="checkbox" className="mt-0.5" checked={clean} onChange={(e) => setClean(e.target.checked)} />
          <span>
            清理这台 NAS 上旧的飞牛 iSCSI 自动连接
            <span className="block text-[12px] text-label-2">从飞牛自带 iSCSI 迁移过来、旧盘已删除时才勾；还在用飞牛 iSCSI 的盘不要勾</span>
          </span>
        </label>}
        <div className="grid gap-1 rounded-[12px] bg-fill px-3.5 py-2.5 text-[12px] text-label-2">
          <span>
            {pro
              ? "脚本会：连上这块盘（开机自动连）→ 盘符沿用 Steam 里登记过的游戏库 → 在线扩到最大；以前装过的多连接计划任务会被移除。"
              : "脚本会：连上这块游戏盘，以后开机自动连；Steam 会自动认出盘里的游戏。"}
          </span>
          {pro && <span className="truncate">{t?.iqn}</span>}
        </div>
        <div className="flex flex-col items-start gap-2.5 rounded-[12px] bg-fill px-3.5 py-2.5 text-[12px] sm:flex-row sm:items-center sm:justify-between sm:gap-3">
          <span className="text-label-2">Steam 显示「没有互联网连接」、某个游戏一直下载不了？在那台电脑上运行修复脚本（会先退出 Steam，修完自动打开）</span>
          <a href={p ? api.toolScriptUrl("steamfix", p) : undefined} download className="shrink-0">
            <Button size="sm" variant="secondary" icon={<Download size={13} />} disabled={!p}>
              修复 Steam 下载
            </Button>
          </a>
        </div>
      </div>
    </Modal>
  );
}

/* ---------- 访问控制：绑定电脑 + CHAP ---------- */
/** iqn.1991-05.com.microsoft:desktop-abc → desktop-abc；其他格式原样 */
const pcName = (iqn: string) => (iqn.includes("microsoft:") ? iqn.split("microsoft:")[1] : iqn);
function PcLabel({ iqn, ip }: { iqn: string; ip?: string }) {
  const [pro] = useProMode();
  const name = pcName(iqn);
  return (
    <span className="min-w-0 flex-1 truncate">
      <span className="font-semibold">{pro ? iqn : `电脑 ${name}`}</span>
      {ip && <span className="text-label-2"> · {ip}</span>}
    </span>
  );
}
function AccessBadge({ e }: { e?: ExportInfo }) {
  if (!e) return null;
  return e.initiators.length ? (
    <Badge t="green">{e.chap ? "已绑定 · CHAP" : `已绑定 ${e.initiators.length} 台`}</Badge>
  ) : (
    <Badge t="orange">任何电脑可连</Badge>
  );
}

function AccessModal({ vol, targets, exports, onClose }: { vol?: Volume; targets: Target[]; exports: ExportInfo[]; onClose: () => void }) {
  const { busy, run } = useAction();
  const [pro] = useProMode();
  const t = vol && targetOf(vol, targets);
  const e = t && exports.find((x) => x.iqn === t.iqn);
  const [list, setList] = useState<string[]>([]);
  const [chap, setChap] = useState(false);
  const [add, setAdd] = useState("");
  const [lastId, setLastId] = useState("");
  if (vol && vol.id !== lastId) {
    setLastId(vol.id);
    setList(e?.initiators ?? []);
    // 还没绑定过电脑时默认开 CHAP：电脑标识可以伪造，CHAP 才是真正的门锁
    setChap(e && (e.initiators ?? []).length > 0 ? !!e.chap : true);
    setAdd("");
  }
  const online = (t?.active_clients ?? []).filter((c) => c.initiator_iqn && c.initiator_iqn !== "demo-mode");
  const others = exports.filter((x) => x.iqn !== t?.iqn).flatMap((x) => x.initiators);
  return (
    <Modal
      open={!!vol}
      onOpenChange={(v) => !v && onClose()}
      title="绑定玩家电脑"
      description="绑定后只有列出的电脑能连这块盘，避免两台电脑同时写同一块盘把数据写坏"
      width={600}
      footer={
        <>
          <Button onClick={onClose}>取消</Button>
          <Button variant="primary" loading={busy === "acc"} onClick={async () => vol && (await run("acc", () => api.setAccess({ volume_id: vol.id, initiators: list, chap: chap && list.length > 0 }), "访问控制已更新")) && onClose()}>
            保存
          </Button>
        </>
      }
    >
      <div className="grid gap-3.5 text-[13px]">
        {online.length > 0 && (
          <div className="grid gap-1.5">
            <div className="text-[12.5px] font-semibold text-label-2">正连着这块盘的电脑</div>
            {online.map((c) => (
              <div key={c.initiator_iqn} className="flex items-center gap-2 rounded-[12px] bg-fill px-3 py-2">
                <PcLabel iqn={c.initiator_iqn} ip={c.client_ip} />
                {list.includes(c.initiator_iqn) ? <Badge t="green">已绑定</Badge> : <Button size="sm" onClick={() => setList([...list, c.initiator_iqn])}>绑定这台</Button>}
              </div>
            ))}
          </div>
        )}
        <div className="grid gap-1.5">
          <div className="text-[12.5px] font-semibold text-label-2">允许连接的电脑 {list.length === 0 && <span className="font-normal text-orange-ink">（空 = 任何电脑都能连）</span>}</div>
          {list.map((x) => (
            <div key={x} className="flex items-center gap-2 rounded-[12px] bg-fill px-3 py-2">
              <PcLabel iqn={x} />
              {others.includes(x) && <Badge t="red">也绑定了别的盘</Badge>}
              <Button size="sm" variant="danger" onClick={() => setList(list.filter((y) => y !== x))}>移除</Button>
            </div>
          ))}
          {/* 普通模式不让手填 IQN：电脑连上一次就会出现在上面，点「绑定这台」 */}
          {!pro && online.length === 0 && list.length === 0 && (
            <div className="text-[12px] text-label-2">先让那台电脑运行一次连接脚本连上，它就会出现在这里，点「绑定这台」就行。</div>
          )}
          {pro && <><div className="flex gap-2">
            <input className={inputCls + " flex-1"} placeholder="iqn.1991-05.com.microsoft:电脑名" value={add} onChange={(ev) => setAdd(ev.target.value.trim())} />
            <Button disabled={!add || list.includes(add)} onClick={() => { setList([...list, add]); setAdd(""); }}>添加</Button>
          </div>
          <div className="text-[12px] text-label-2">Windows 电脑的标识在「iSCSI 发起程序 → 配置 → 发起程序名称」，一般是 iqn.1991-05.com.microsoft:电脑名。</div></>}
        </div>
        <label className="flex items-start gap-2 rounded-[12px] bg-fill px-3 py-2.5">
          <input type="checkbox" className="mt-0.5" disabled={list.length === 0} checked={chap && list.length > 0} onChange={(ev) => setChap(ev.target.checked)} />
          <span>
            再加一道连接密码（CHAP，推荐）
            <span className="block text-[12px] text-label-2">密码由 GameVault 生成并写进连接脚本。开启后已连着的电脑不受影响，但下次重连需要新脚本：保存后重新下载连接脚本，在玩家电脑上运行一次。</span>
          </span>
        </label>
      </div>
    </Modal>
  );
}

/* ---------- 扩容 ---------- */
function ExpandModal({ vol, exported, onClose }: { vol?: Volume; exported: boolean; onClose: () => void }) {
  const { overview: o } = useData();
  const { busy, run } = useAction();
  const cur = vol ? Math.round(vol.logical_size_bytes / 1024 ** 3) : 0;
  const pool = vol && [...(o?.storage.lvm_bcache.pools ?? []), ...(o?.storage.zfs.pools ?? [])].find((p) => p.name === vol.pool || `${(p as { vg?: string }).vg}/${(p as { lv?: string }).lv}` === vol.pool);
  const cap = pool ? Math.floor(pool.size_bytes / 1024 ** 3) : 0;
  const [size, setSize] = useState(0);
  const [lastId, setLastId] = useState("");
  if (vol && vol.id !== lastId) {
    setLastId(vol.id);
    setSize(Math.min(cap || cur * 2, cur * 2));
  }
  return (
    <Modal
      open={!!vol}
      onOpenChange={(v) => !v && onClose()}
      title="扩容"
      description={vol ? `${friendlyName(vol)}：现在 ${cur} GB` : undefined}
      footer={
        <>
          <Button onClick={onClose}>取消</Button>
          <Button variant="primary" disabled={!vol || size <= cur} loading={busy === "exp"} onClick={async () => vol && (await run("exp", () => api.expand({ volume_id: vol.id, size_gb: size }))) && onClose()}>
            扩到 {size} GB
          </Button>
        </>
      }
    >
      <div className="grid gap-3.5 text-[13px]">
        <Field label="新容量（GB）" hint={cap ? `所在池实际容量 ${cap} GB，不能超过` : undefined}>
          <input className={inputCls} type="number" min={cur + 1} max={cap || undefined} value={size} onChange={(e) => setSize(+e.target.value)} />
        </Field>
        <div className="rounded-[12px] bg-fill px-3.5 py-2.5 text-[12.5px] leading-relaxed text-label-2">
          扩容是瞬间完成的，不会多占空间。
          {exported
            ? "这块盘正给玩家用：扩完后在那台电脑上重新运行一次连接脚本，Windows 里的盘就会变大。"
            : "这块盘现在没给玩家用，GameVault 会顺手把盘里的分区也扩满。"}
          {vol?.role === "base" && " 克隆盘会在下次重建（合并或重置）时自动变成新容量。"}
          <br />
          所有游戏盘共用同一块存储空间：每块盘显示的容量可以很大，但大家实际装的游戏加起来不能超过它。
        </div>
      </div>
    </Modal>
  );
}

/* ---------- 删除 ---------- */
function DeleteModal({ vol, all, targets, onClose }: { vol?: Volume; all: Volume[]; targets: Target[]; onClose: () => void }) {
  const { busy, run } = useAction();
  const [name, setName] = useState("");
  const t = vol && targetOf(vol, targets);
  const online = !!t?.active_clients.length;
  const kids = vol ? all.filter((v) => v.id !== vol.id && v.origin && (v.origin === volFull(vol) || v.origin.split("@")[0] === volFull(vol))) : [];
  return (
    <Modal
      open={!!vol}
      onOpenChange={(v) => {
        if (!v) {
          setName("");
          onClose();
        }
      }}
      title="删除这块盘"
      description="盘里的数据会被永久删除，无法恢复"
      footer={
        <>
          <Button onClick={onClose}>取消</Button>
          <Button
            variant="danger"
            disabled={!vol || name !== vol.name || online || kids.length > 0}
            loading={busy === "del"}
            onClick={async () => {
              if (vol && (await run("del", () => api.deleteVolume({ volume_id: vol.id, confirm_name: name })))) {
                setName("");
                onClose();
              }
            }}
          >
            永久删除
          </Button>
        </>
      }
    >
      <div className="grid gap-3 text-[13px]">
        <Row k="卷" v={vol?.name} />
        <Row k="已用" v={vol ? fmtBytes(vol.used_bytes) : ""} />
        <Row k="导出" v={t ? (online ? <span className="text-red">玩家在线，先让对方断开</span> : "已导出，删除前会自动取消导出") : "未导出"} />
        {kids.length > 0 && <div className="rounded-[12px] bg-[color-mix(in_srgb,var(--red)_10%,transparent)] px-3 py-2.5 text-red">还有克隆盘依赖它：{kids.map((k) => k.name).join("、")}。先删掉这些克隆盘。</div>}
        <Field label={`输入卷名「${vol?.name ?? ""}」确认`}>
          <input className={inputCls} value={name} onChange={(e) => setName(e.target.value)} />
        </Field>
      </div>
    </Modal>
  );
}

/* ---------- 新建母盘 ---------- */
export const zfsPoolLabel = (p: ZfsPool) => (p.fnos_label ? `${p.fnos_label}${p.fnos_comment ? `（${p.fnos_comment}）` : ""}` : p.name);
const layoutLabel = (l?: string) => (!l || l === "stripe" ? "条带" : l === "mirror" ? "镜像" : l.toUpperCase());
const planLabel = (f: string) => ({ daily: "每天", weekly: "每周", monthly: "每月", hourly: "每小时" } as Record<string, string>)[f] ?? f;

function CreateBaseModal({ open, onClose }: { open: boolean; onClose: () => void }) {
  const { overview: o } = useData();
  const [pro] = useProMode();
  const { busy, run } = useAction();
  const engines: Engine[] = [];
  // 推荐飞牛自己的 ZFS 存储空间（不会在飞牛里多出「未挂载」的空间）；已有 LVM 精简池的老部署排在前面，保持习惯
  if (o?.storage.lvm_bcache.pools.length) engines.push("lvm-thin");
  if (o?.storage.zfs.available && o.storage.zfs.pools.length) engines.push("zfs");
  const [engine, setEngine] = useState<Engine>(engines[0] ?? "zfs");
  const zpools = o?.storage.zfs.pools ?? [];
  const pools = engine === "zfs" ? zpools.map((p) => p.name) : (o?.storage.lvm_bcache.pools ?? []).map((p) => `${p.vg}/${p.lv}`);
  const [pool, setPool] = useState("");
  const [name, setName] = useState("");
  const [size, setSize] = useState(4096);
  const [vbs, setVbs] = useState("auto");
  const p = pool || pools[0] || "";
  const zp = engine === "zfs" ? zpools.find((x) => x.name === p) : undefined;
  const nm = name || (engine === "zfs" ? "steam_base" : "lv_steam_base2");
  return (
    <Modal
      open={open}
      onOpenChange={(v) => !v && onClose()}
      title="新建母盘"
      description={pro ? "精简分配，建好后不占空间；装好游戏后再为玩家建共享克隆" : "全家共用的游戏都装在这块盘上。建好后不占空间，装多少游戏占多少"}
      footer={
        <>
          <Button onClick={onClose}>取消</Button>
          <Button variant="primary" disabled={!p} loading={busy === "base"} onClick={async () => (await run("base", () => api.createBase({ engine, pool: p, name: nm, size_gb: size, volblocksize: vbs }))) && onClose()}>
            创建
          </Button>
        </>
      }
    >
      <div className="grid gap-3.5">
        {engines.length > 1 && (
          <Field label="放在哪种存储上">
            <Segmented id="cb-eng" value={engine} onChange={setEngine} options={engines.map((e) => ({ value: e, label: e === "zfs" ? (pro ? "飞牛 ZFS 存储空间" : "飞牛存储空间") : pro ? "自建精简池（bcache）" : "GameVault 存储池" }))} />
          </Field>
        )}
        {engines.length === 0 && <div className="text-[13px] text-label-2">没有可用的存储：先在飞牛「存储空间管理」里建一个 ZFS 存储空间（建议单独给游戏用），再回来建母盘。</div>}
        <Field label={engine === "zfs" ? "存储空间" : pro ? "精简池" : "存储池"}>
          <select className={inputCls} value={p} onChange={(e) => setPool(e.target.value)}>
            {engine === "zfs"
              ? zpools.map((x) => (
                  <option key={x.name} value={x.name}>
                    {zfsPoolLabel(x)} · {layoutLabel(x.layout)} · 剩余 {fmtBytes(x.free_bytes)}
                  </option>
                ))
              : pools.map((x) => <option key={x}>{x}</option>)}
          </select>
        </Field>
        {zp?.fnos_snapshot_plan && (
          <div className="rounded-[12px] bg-[color-mix(in_srgb,var(--orange)_12%,transparent)] px-3.5 py-2.5 text-[12.5px] leading-relaxed">
            <span className="font-semibold text-orange-ink">这个存储空间开着飞牛「文件快照」（{planLabel(zp.fnos_snapshot_plan)}）。</span>
            飞牛会把游戏盘一起拍进快照且默认不删，玩家盘改得越多，被快照占住的空间越大。建议游戏单独用一个存储空间，并在「文件快照」里关掉它的计划。
          </div>
        )}
        <div className="grid gap-3.5 @psm:grid-cols-2">
          <Field label="名称" hint="字母、数字、_ 或 -">
            <input className={inputCls} value={nm} onChange={(e) => setName(e.target.value)} />
          </Field>
          <Field label="容量（GB）" hint={pro ? undefined : `${(size / 1024).toFixed(1)} TB；只是上限，不会马上占用`}>
            <input className={inputCls} type="number" min={10} value={size} onChange={(e) => setSize(+e.target.value)} />
          </Field>
        </div>
        {engine === "zfs" && pro && (
          <Field label="块大小" hint={zp ? `自动：${zp.layout?.startsWith("raidz") ? "RAIDZ 上用" : "用"} ${zp.rec_volblocksize ?? "32K"}` : undefined}>
            <Segmented id="cb-vbs" value={vbs} onChange={setVbs} options={["auto", "16K", "32K", "64K", "128K"].map((x) => ({ value: x, label: x === "auto" ? "自动" : x }))} />
          </Field>
        )}
        {engine === "zfs" && (
          <div className="text-[12px] leading-relaxed text-label-2">
            游戏盘会放在该存储空间下一个不挂载的 gamevault 目录里，飞牛「文件管理」和「存储空间」里都看不到，也不会多出「未挂载」的空间。读缓存交给飞牛的「SSD 缓存加速」。
          </div>
        )}
      </div>
    </Modal>
  );
}

/* ---------- 新建玩家克隆 ---------- */
function CreateCloneModal({ open, onClose }: { open: boolean; onClose: () => void }) {
  const { overview: o } = useData();
  const { busy, run } = useAction();
  const bases = (o?.storage.volumes ?? []).filter((v) => v.role === "base");
  const [baseId, setBaseId] = useState("");
  const [player, setPlayer] = useState("");
  const [name, setName] = useState("");
  const base = bases.find((b) => b.id === baseId) ?? bases[0];
  const auto = player ? `${base?.engine === "zfs" ? "steam" : "lv_steam"}_shared_${player.toLowerCase()}` : "";
  return (
    <Modal
      open={open}
      onOpenChange={(v) => !v && onClose()}
      title="新建玩家克隆"
      description="从母盘做快照克隆：初始 0 占用，玩家只写入差分"
      footer={
        <>
          <Button onClick={onClose}>取消</Button>
          <Button
            variant="primary"
            disabled={!base || !player}
            loading={busy === "clone"}
            onClick={async () => base && (await run("clone", () => api.createClone({ engine: base.engine, base_full_name: volFull(base), player_name: player, clone_name: name || auto }))) && onClose()}
          >
            创建
          </Button>
        </>
      }
    >
      {bases.length === 0 ? (
        <Empty title="还没有母盘">先在卷列表里把一块盘设为「母盘」，或新建一个</Empty>
      ) : (
        <div className="grid gap-3.5">
          <Field label="母盘">
            <select className={inputCls} value={base?.id} onChange={(e) => setBaseId(e.target.value)}>
              {bases.map((b) => (
                <option key={b.id} value={b.id}>
                  {friendlyName(b)}（{engineLabel(b.engine)}，已用 {fmtBytes(b.used_bytes)}）
                </option>
              ))}
            </select>
          </Field>
          <div className="grid gap-3.5 @psm:grid-cols-2">
            <Field label="玩家" hint="字母、数字、_ 或 -">
              <input className={inputCls} value={player} onChange={(e) => setPlayer(e.target.value)} placeholder="如 xiaoming" />
            </Field>
            <Field label="卷名">
              <input className={inputCls} value={name} onChange={(e) => setName(e.target.value)} placeholder={auto || "自动生成"} />
            </Field>
          </div>
        </div>
      )}
    </Modal>
  );
}
