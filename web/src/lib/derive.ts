// 从原始接口数据推导出界面要用的东西：告警、玩家、存储构成
import type { Disk, Metrics, Overview, Volume } from "./types";

export type Level = "crit" | "warn" | "info";
export interface Alert {
  id: string;
  level: Level;
  title: string;
  detail?: string;
  to?: string; // 跳转页面
}

export function computeAlerts(o: Overview | null, m: Metrics | null): Alert[] {
  if (!o) return [];
  const out: Alert[] = [];
  const sys = m?.system ?? o.metrics.system;

  for (const p of o.storage.lvm_bcache.pools) {
    if (p.cap_pct >= 90) out.push({ id: `thin-${p.name}`, level: "crit", title: `精简池 ${p.lv} 已用 ${p.cap_pct.toFixed(1)}%`, detail: "写满后所有游戏盘会被冻结，请立即扩容或清理", to: "volumes" });
    else if (p.cap_pct >= 80) out.push({ id: `thin-${p.name}`, level: "warn", title: `精简池 ${p.lv} 已用 ${p.cap_pct.toFixed(1)}%`, to: "volumes" });
    if (p.metadata_pct >= 80) out.push({ id: `meta-${p.name}`, level: p.metadata_pct >= 90 ? "crit" : "warn", title: `精简池元数据已用 ${p.metadata_pct.toFixed(1)}%`, detail: "元数据写满会导致精简池只读", to: "volumes" });
  }
  for (const p of o.storage.zfs.pools) {
    if (p.health !== "ONLINE") out.push({ id: `zh-${p.name}`, level: "crit", title: `ZFS 池状态 ${p.health}`, detail: p.name, to: "disks" });
    if (p.cap_pct >= 85) out.push({ id: `zc-${p.name}`, level: "warn", title: `ZFS 池已用 ${p.cap_pct}%`, detail: p.name, to: "disks" });
  }
  for (const b of m?.bcaches ?? o.storage.lvm_bcache.bcaches) {
    if (b.cache_mode !== "writeback" && b.cache_mode !== "") out.push({ id: `bcm-${b.name}`, level: "info", title: `${b.name} 不在写回模式（${b.cache_mode}）`, to: "performance" });
    if (b.state === "no cache") out.push({ id: `bcn-${b.name}`, level: "crit", title: `${b.name} 缓存盘未挂载`, detail: "当前直接读写机械盘，性能大幅下降", to: "performance" });
    if (b.cache_size_bytes && b.dirty_bytes / b.cache_size_bytes > 0.3) out.push({ id: `bcd-${b.name}`, level: "warn", title: `${b.name} 脏数据较多`, detail: b.dirty_data_str, to: "performance" });
  }
  if (sys.swap_total_bytes && sys.swap_used_pct >= 90) out.push({ id: "swap", level: "warn", title: `Swap 已用 ${sys.swap_used_pct.toFixed(0)}%`, detail: "内存吃紧，NAS 整体会变慢", to: "performance" });
  if (sys.mem_used_pct >= 95) out.push({ id: "mem", level: "crit", title: `内存已用 ${sys.mem_used_pct.toFixed(0)}%` , to: "performance"});

  for (const d of o.storage.disks) {
    if (d.health && d.health !== "PASSED" && d.health !== "OK") out.push({ id: `dh-${d.name}`, level: "crit", title: `硬盘 ${d.name} 健康检查未通过`, detail: `${d.model} · ${d.serial}`, to: "disks" });
    if ((d.temp_c ?? 0) >= 55) out.push({ id: `dt-${d.name}`, level: "warn", title: `硬盘 ${d.name} 温度 ${d.temp_c}°C`, to: "disks" });
  }
  for (const v of o.storage.volumes) for (const w of v.warnings) out.push({ id: `vw-${v.id}-${w}`, level: "info", title: friendlyName(v), detail: w, to: "volumes" });

  const lib = o.library?.summary;
  if (lib && lib.reclaimable_duplicate_bytes > 20 * 1024 ** 3) out.push({ id: "dup", level: "info", title: `${lib.duplicate_waste_games} 款游戏重复占用空间`, detail: "可移入母盘共享", to: "library" });

  const order: Record<Level, number> = { crit: 0, warn: 1, info: 2 };
  return out.sort((a, b) => order[a.level] - order[b.level]);
}

export interface Player {
  name: string;
  online: boolean;
  ips: string[];
  rateMbs: number;
  volumes: Volume[];
}

/** 以卷的 owner 为玩家；在线状态来自 iSCSI 会话（按 IP 关联到 LUN 所在卷） */
export function computePlayers(o: Overview | null, m: Metrics | null): Player[] {
  if (!o) return [];
  const byOwner = new Map<string, Player>();
  for (const v of o.storage.volumes) {
    if (!v.owner || v.role === "base") continue;
    const p = byOwner.get(v.owner) ?? { name: v.owner, online: false, ips: [], rateMbs: 0, volumes: [] };
    p.volumes.push(v);
    byOwner.set(v.owner, p);
  }
  // 通过 Target 的 LUN 设备名 → 卷 → 玩家
  for (const t of o.iscsi.targets) {
    const clients = t.active_clients.map((c) => c.client_ip).filter(Boolean);
    if (!clients.length) continue;
    for (const l of t.luns) {
      const vol = o.storage.volumes.find((v) => v.block_name && v.block_name === l.block_name);
      const p = vol && byOwner.get(vol.owner);
      if (p) {
        p.online = true;
        for (const ip of clients) if (!p.ips.includes(ip)) p.ips.push(ip);
      }
    }
  }
  if (m) {
    for (const p of byOwner.values()) {
      p.rateMbs = p.volumes.reduce((s, v) => {
        const b = m.blocks[v.block_name];
        return s + (b ? b.read_mbs + b.write_mbs : 0);
      }, 0);
    }
  }
  return [...byOwner.values()].sort((a, b) => a.name.localeCompare(b.name));
}

export interface Segment {
  key: string;
  label: string;
  bytes: number;
  color: string;
}

const PALETTE = ["var(--indigo)", "var(--accent)", "var(--orange)", "var(--pink)", "var(--teal)", "var(--green)", "var(--yellow)", "var(--cyan)"];

/** 游戏存储构成：按卷实际占用分段（母盘在前） */
export function storageSegments(vols: Volume[]): Segment[] {
  const sorted = [...vols].sort((a, b) => (a.role === "base" ? -1 : b.role === "base" ? 1 : b.used_bytes - a.used_bytes));
  return sorted.map((v, i) => ({
    key: v.id,
    label: v.role === "base" ? `母盘 · 全家共享的游戏` : v.role === "clone" ? `${v.owner || "未分配"} · 自己新装的` : `${v.owner || "未分配"} · ${roleLabel(v.role)}`,
    bytes: v.used_bytes,
    color: PALETTE[i % PALETTE.length],
  }));
}

export function roleLabel(r: string) {
  return ({ base: "母盘", clone: "玩家盘", private: "独享盘", standalone: "独立盘" } as Record<string, string>)[r] ?? r;
}

/** 给人看的盘名：起过名字就用名字，否则按角色说人话（「Rickey 的游戏盘」），最后才用内部卷名。 */
export function friendlyName(v: { display_name?: string; name: string; role?: string; owner?: string }) {
  if (v.display_name && v.display_name !== v.name) return v.display_name; // 老版本把卷名原样存成了显示名
  if (v.role === "base") return "母盘（全家共享）";
  if (v.owner && v.role === "clone") return `${v.owner} 的游戏盘`;
  if (v.owner && v.role === "private") return `${v.owner} 的独享盘`;
  return v.name;
}

export const diskTempColor = (t: number | null) => (t == null ? "var(--label-3)" : t >= 55 ? "var(--red)" : t >= 45 ? "var(--orange)" : "var(--green)");

export function diskGroups(disks: Disk[]) {
  return {
    hdd: disks.filter((d) => d.media_type === "HDD"),
    ssd: disks.filter((d) => d.media_type !== "HDD"),
  };
}

/** 只统计游戏卷的读写（系统卷、/vol2 等不算） */
export function gameIo(m: Metrics, vols: Volume[]) {
  let read = 0,
    write = 0,
    iops = 0;
  for (const v of vols) {
    const b = m.blocks[v.block_name];
    if (!b) continue;
    read += b.read_mbs;
    write += b.write_mbs;
    iops += b.read_iops + b.write_iops;
  }
  return { read_mbs: read, write_mbs: write, iops };
}
