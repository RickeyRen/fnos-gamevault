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
    if (p.cap_pct >= 90) out.push({ id: `thin-${p.name}`, level: "crit", title: `游戏存储空间快满了（已用 ${p.cap_pct.toFixed(1)}%）`, detail: "写满后所有玩家的游戏盘都会卡住。让玩家删掉不玩的游戏，或给存储空间加硬盘", to: "volumes" });
    else if (p.cap_pct >= 80) out.push({ id: `thin-${p.name}`, level: "warn", title: `游戏存储空间已用 ${p.cap_pct.toFixed(1)}%`, detail: "还够用，但该开始清理不玩的游戏了", to: "volumes" });
    if (p.metadata_pct >= 80) out.push({ id: `meta-${p.name}`, level: p.metadata_pct >= 90 ? "crit" : "warn", title: `存储空间的索引区快满了（${p.metadata_pct.toFixed(1)}%）`, detail: "满了以后游戏盘会变成只读。需要扩大精简池的元数据区（专业操作）", to: "volumes" });
  }
  for (const p of o.storage.zfs.pools) {
    if (p.health !== "ONLINE") out.push({ id: `zh-${p.name}`, level: "crit", title: `存储空间状态异常（${p.health}）`, detail: `${p.name}：可能有硬盘掉线或损坏，到飞牛「存储空间」里查看`, to: "disks" });
    if (p.cap_pct >= 85) out.push({ id: `zc-${p.name}`, level: "warn", title: `存储空间已用 ${p.cap_pct}%`, detail: `${p.name}：快满时读写会变慢，清理不玩的游戏`, to: "disks" });
  }
  for (const b of m?.bcaches ?? o.storage.lvm_bcache.bcaches) {
    if (b.cache_mode !== "writeback" && b.cache_mode !== "") out.push({ id: `bcm-${b.name}`, level: "info", title: `NVMe 加速没有开写回模式（${b.cache_mode}）`, detail: "游戏写入会慢一些；在「系统」页可以一键应用推荐设置", to: "performance" });
    if (b.state === "no cache") out.push({ id: `bcn-${b.name}`, level: "crit", title: "NVMe 加速盘没有挂上", detail: "游戏现在直接从机械硬盘读，加载会明显变慢；重启一次 NAS 通常能恢复", to: "performance" });
    if (b.cache_size_bytes && b.dirty_bytes / b.cache_size_bytes > 0.3) out.push({ id: `bcd-${b.name}`, level: "warn", title: "加速盘里等待写回硬盘的数据较多", detail: `${b.dirty_data_str}：一般会自动写回；不要在这时给 NAS 断电`, to: "performance" });
  }
  if (sys.swap_total_bytes && sys.swap_used_pct >= 90) out.push({ id: "swap", level: "warn", title: "NAS 内存不够用了", detail: `交换区已用 ${sys.swap_used_pct.toFixed(0)}%，整台 NAS 都会变慢。关掉不用的 Docker 容器 / 虚拟机，或给 NAS 加内存`, to: "performance" });
  if (sys.mem_used_pct >= 95) out.push({ id: "mem", level: "crit", title: `NAS 内存快用完了（${sys.mem_used_pct.toFixed(0)}%）`, detail: "可能导致程序被系统强制关闭。关掉不用的 Docker 容器 / 虚拟机", to: "performance"});

  for (const d of o.storage.disks) {
    if (d.health && d.health !== "PASSED" && d.health !== "OK") out.push({ id: `dh-${d.name}`, level: "crit", title: `硬盘 ${d.name} 可能快坏了`, detail: `健康检查没通过（${d.model}，序列号 ${d.serial}）。尽快备份重要数据并更换这块硬盘`, to: "disks" });
    if ((d.temp_c ?? 0) >= 55) out.push({ id: `dt-${d.name}`, level: "warn", title: `硬盘 ${d.name} 温度偏高（${d.temp_c}°C）`, detail: "长期高温会缩短硬盘寿命；检查机箱风扇和通风", to: "disks" });
  }
  for (const v of o.storage.volumes) for (const w of v.warnings) out.push({ id: `vw-${v.id}-${w}`, level: "info", title: friendlyName(v), detail: w, to: "volumes" });

  const lib = o.library?.summary;
  if (lib && lib.reclaimable_duplicate_bytes > 20 * 1024 ** 3) out.push({ id: "dup", level: "info", title: `${lib.duplicate_waste_games} 款游戏重复占用空间`, detail: "几个玩家各装了一份；合并进母盘后只占一份空间", to: "library" });

  for (const r of o.iscsi.renamed ?? []) {
    const who = r.owner || "这位玩家";
    const short = (iqn: string) => iqn.split(":").pop() ?? iqn;
    out.push({ id: `rn-${r.old}`, level: "warn", title: `${who} 的电脑连不上新的游戏盘`,
      detail: `这块盘换过一块（比如换了存储空间），连接名从 ${short(r.old)} 变成了 ${short(r.new)}，${who} 电脑上的 Windows 还在连旧名字。在 ${who} 的电脑上重新运行一次连接脚本就好；连上后这条提醒会自动消失`,
      to: "connect" });
  }
  if (o.net_cc?.needs_fix)
    out.push({ id: "bbr", level: "warn", title: "网络设置会拖慢游戏盘", detail: "NAS 在局域网里用的是 BBR 拥塞算法，高速局域网下读游戏可能只有一半速度。到「连接」页一键修复", to: "connect" });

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
  // 只算玩家电脑带来的读写：电脑没连、或 NAS 在扫描游戏库时，盘上的读写是 NAS 自己的
  if (m && !m.scan_running && !m.nas_io) {
    for (const p of byOwner.values()) {
      if (!p.online) continue;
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

/** 每位玩家在所有页面都用同一个颜色：按名字排序分配，不随列表顺序变 */
export const PLAYER_PALETTE = ["#0a84ff", "#ff375f", "#30d158", "#ff9f0a", "#bf5af2", "#64d2ff"];
export function playerColor(name: string, all: string[]) {
  const names = [...new Set(all)].sort((a, b) => a.localeCompare(b));
  const i = names.indexOf(name);
  return PLAYER_PALETTE[(i < 0 ? 0 : i) % PLAYER_PALETTE.length];
}

/** 游戏存储构成：按卷实际占用分段（母盘在前） */
export function storageSegments(vols: Volume[]): Segment[] {
  const sorted = [...vols].sort((a, b) => (a.role === "base" ? -1 : b.role === "base" ? 1 : b.used_bytes - a.used_bytes));
  const owners = vols.filter((v) => v.role === "clone").map((v) => v.owner || "未分配");
  return sorted.map((v, i) => ({
    key: v.id,
    label: v.role === "base" ? `母盘（全家共享）` : v.role === "clone" ? `${v.owner || "未分配"}` : `${v.owner || "未分配"} · ${roleLabel(v.role)}`,
    bytes: v.used_bytes,
    color: v.role === "base" ? "var(--indigo)" : v.role === "clone" ? playerColor(v.owner || "未分配", owners) : PALETTE[(i + 4) % PALETTE.length],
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
