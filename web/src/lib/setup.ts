import type { ExportInfo, Overview, Target, Volume } from "./types";

/** 卷 → 导出它的 Target */
export function targetOf(v: Volume, targets: Target[]) {
  return targets.find((t) => t.luns.some((l) => l.block_name && l.block_name === v.block_name));
}

export const INSTALL_KEY = "gv-setup-install"; // "done" | "skip"

export interface PlayerState {
  vol: Volume;
  name: string;
  exp?: ExportInfo;
  paired: boolean;
  online: boolean;
}

export interface SetupState {
  hasStorage: boolean;
  base?: Volume;
  baseOnline: boolean;
  baseExport?: ExportInfo;
  baseHasData: boolean;
  installStep: "todo" | "done";
  players: PlayerState[];
  allPaired: boolean;
  /** 0 起：当前该做的步骤；4 = 全部完成 */
  current: number;
  complete: boolean;
}

export function setupState(o: Overview): SetupState {
  const vols = o.storage.volumes;
  const targets = o.iscsi.targets;
  const exports = o.iscsi.exports;
  const hasStorage = (o.storage.zfs.available && o.storage.zfs.pools.length > 0) || o.storage.lvm_bcache.pools.length > 0;
  const base = vols.find((v) => v.role === "base");
  const baseOnline = !!(base && targetOf(base, targets)?.active_clients.length);
  const baseExport = base && exports.find((e) => e.volume_id === base.id);
  const flag = typeof localStorage !== "undefined" ? localStorage.getItem(INSTALL_KEY) : null;
  const baseHasData = !!base && base.used_bytes > 2 * 1024 ** 3;
  // 母盘已经有游戏、又没连着电脑（老用户 / 装完已断开），也算这一步完成
  const installStep = base && !baseOnline && (flag === "done" || flag === "skip" || (baseHasData && !baseExport)) ? "done" : "todo";
  const players: PlayerState[] = vols
    .filter((v) => v.role === "clone")
    .map((v) => {
      const exp = exports.find((e) => e.volume_id === v.id);
      const online = !!targetOf(v, targets)?.active_clients.length;
      // 正连着电脑的玩家一定已经连接过（重装后数据库里没有配对记录时也一样），不要再让人「继续连接」
      return { vol: v, name: v.owner || v.display_name || v.name, exp, paired: online || (!!exp && exp.initiators.length > 0), online };
    });
  const allPaired = players.length > 0 && players.every((p) => p.paired);
  const current = !hasStorage ? 0 : !base ? 1 : installStep !== "done" ? 2 : players.length === 0 ? 3 : !allPaired ? 3 : 4;
  return { hasStorage, base, baseOnline, baseExport, baseHasData, installStep, players, allPaired, current, complete: current === 4 };
}

/** 玩家显示名 → 卷名里用的 ASCII 名：中文等名字自动换成 player1、player2… */
export function playerId(display: string, takenNames: string[]) {
  const s = display.trim();
  // LVM 卷名带 lv_ 前缀，ZFS 不带：两种都要避开
  const taken = (id: string) => takenNames.some((n) => n.toLowerCase() === `steam_shared_${id}` || n.toLowerCase() === `lv_steam_shared_${id}`);
  if (/^[A-Za-z0-9][A-Za-z0-9_-]{1,30}$/.test(s) && !taken(s.toLowerCase())) return s;
  for (let i = 1; ; i++) if (!taken(`player${i}`)) return `player${i}`;
}

/** 门户：优先用浏览器当前访问 NAS 的那个 IP（这台电脑能连通，玩家电脑一般也在同一网段） */
export const pagePortal = () => (/^\d{1,3}(\.\d{1,3}){3}$/.test(location.hostname) ? location.hostname : "");
