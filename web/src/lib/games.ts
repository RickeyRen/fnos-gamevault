import type { Game } from "./types";

/** 多久没人玩算「很久没玩」 */
export const IDLE_DAYS = 180;

/** 最近一次有人碰过这款游戏：优先看游玩时间，没有就看安装 / 更新时间 */
export function lastTouched(g: Game): number {
  const played = g.last_played || Math.max(0, ...g.instances.map((i) => i.last_played || 0));
  return played || Math.max(0, ...g.instances.map((i) => i.last_updated || 0));
}

/** 很久没人玩、又占地方的游戏：适合提醒大家要不要卸载 */
export function isIdle(g: Game, now = Date.now() / 1000): boolean {
  const t = lastTouched(g);
  return t > 0 && now - t > IDLE_DAYS * 86400 && g.size_bytes > 5 * 1024 ** 3;
}

/** 某位玩家最近玩的一款游戏 */
export function recentPlay(games: Game[] | undefined, owner: string): { game: Game; ts: number } | null {
  let best: { game: Game; ts: number } | null = null;
  for (const g of games ?? []) {
    for (const i of g.instances) {
      if (i.owner === owner && (i.last_played || 0) > (best?.ts ?? 0)) best = { game: g, ts: i.last_played! };
    }
  }
  return best;
}

/** 「昨晚」「3 天前」这类说法，比时间戳好读 */
export function fmtWhen(ts: number, now = Date.now() / 1000): string {
  const s = now - ts;
  if (s < 3600) return "刚刚";
  if (s < 6 * 3600) return `${Math.floor(s / 3600)} 小时前`;
  const d = new Date(ts * 1000), n = new Date(now * 1000);
  const days = Math.floor((new Date(n.getFullYear(), n.getMonth(), n.getDate()).getTime() - new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime()) / 86400000);
  const part = d.getHours() >= 18 || d.getHours() < 5 ? "晚上" : d.getHours() < 12 ? "上午" : "下午";
  if (days === 0) return `今天${part}`;
  if (days === 1) return part === "晚上" ? "昨晚" : `昨天${part}`;
  if (days < 30) return `${days} 天前`;
  if (days < 365) return `${Math.floor(days / 30)} 个月前`;
  return `${Math.floor(days / 365)} 年前`;
}
