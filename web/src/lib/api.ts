import type { AuditItem, CustomGames, BenchItem, PerfStatus, Blueprint, FsList, Library, MergeInfo, Metrics, Overview, SafetyInfo, SystemInfo, Tuning } from "./types";

/** 会话过期 / 未登录：通知 AuthGate 回到登录页 */
export const AUTH_EVENT = "gv-auth-required";

/** 经飞牛统一网关打开（飞牛已登录、已确认是管理员）：不需要也不显示 GameVault 自己的登录 / 退出 */
export const session = { gateway: false, passwordSet: true };

async function req<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, { headers: { "Content-Type": "application/json" }, credentials: "same-origin", ...init });
  const data = await res.json().catch(() => ({}));
  if (res.status === 401 && (data as { auth?: boolean }).auth) window.dispatchEvent(new Event(AUTH_EVENT));
  if (!res.ok) throw new Error((data as { error?: string }).error || `HTTP ${res.status}`);
  return data as T;
}
const post = <T>(url: string, body: unknown = {}) => req<T>(url, { method: "POST", body: JSON.stringify(body) });

export type ActionResult = { ok: boolean; message?: string; error?: string; [k: string]: unknown };

export const api = {
  overview: (lite = false) => req<Overview>(`api/overview${lite ? "?lite=1" : ""}`),
  library: () => req<{ library: Library | null; scan_running: boolean }>("api/library"),
  tuning: () => req<Tuning>("api/tuning"),
  audit: () => req<{ items: AuditItem[] }>("api/audit"),
  benchmarks: () => req<{ running: boolean; status: string; items: BenchItem[] }>("api/benchmarks"),
  history: (range: "1h" | "24h") => req<{ range: string; step: number; items: Metrics[] }>(`api/history?range=${range}`),
  refreshDisks: () => req<{ disks: Overview["storage"]["disks"] }>("api/disks/refresh"),

  scanLibrary: () => post<ActionResult>("api/library/scan"),
  setRole: (b: { volume_id: string; role: string; owner: string; display_name?: string; parent_base?: string; notes?: string }) =>
    post<ActionResult>("api/volumes/role", b),
  setNetCC: (enable: boolean) => post<ActionResult & { results?: { item: string; ok: boolean; msg: string }[] }>("api/network/cc", { enable }),
  applyTuning: (b: Record<string, unknown>) => post<ActionResult & { results?: unknown }>("api/tuning/apply", b),
  createBase: (b: { engine: string; pool: string; name: string; size_gb: number; volblocksize?: string; format?: boolean; display_name?: string }) =>
    post<ActionResult>("api/clones/create-base", b),
  createClone: (b: { engine: string; base_full_name: string; player_name: string; clone_name?: string; display_name?: string; force?: boolean }) =>
    post<ActionResult>("api/clones/create-player", b),
  refreshClone: (b: { engine: string; clone_full_name: string; base_full_name: string; block_name?: string; force?: boolean }) =>
    post<ActionResult>("api/clones/refresh", b),
  exportVolume: (b: { volume_id: string; portal_ip?: string; open?: boolean }) => post<ActionResult & { iqn?: string }>("api/iscsi/export", b),
  unexportVolume: (b: { iqn: string; force?: boolean }) => post<ActionResult>("api/iscsi/unexport", b),
  merge: () => req<MergeInfo>("api/merge"),
  mergeRun: (force = false) => post<ActionResult>("api/merge/run", { force }),
  mergeSchedule: (b: { enabled: boolean; hour: number; update_idle?: boolean }) => post<ActionResult>("api/merge/schedule", b),
  mergeUpdatePlayer: (volume_id: string) => post<ActionResult>("api/merge/update-player", { volume_id }),
  runBench: (b: { device_path: string; engine: string }) => post<ActionResult>("api/benchmark/run", b),
  perftest: () => req<PerfStatus>("api/perftest"),
  perftestDelete: (id: string) => post<ActionResult>("api/perftest/delete", { id }),

  authStatus: () => req<{ configured: boolean; authed: boolean; gateway?: boolean; password_set?: boolean }>("api/auth/status"),
  authSetup: (password: string) => post<ActionResult>("api/auth/setup", { password }),
  login: (password: string) => post<ActionResult>("api/auth/login", { password }),
  logout: () => post<ActionResult>("api/auth/logout"),
  changePassword: (old: string, nw: string) => post<ActionResult>("api/auth/password", { old, new: nw }),

  system: () => req<SystemInfo>("api/system"),
  blueprint: () => req<Blueprint>("api/blueprint/scheme-a"),
  bcacheTune: () => post<ActionResult & { results?: { item: string; ok: boolean; msg: string }[] }>("api/system/bcache-tune"),
  setAccess: (b: { volume_id: string; initiators: string[]; chap: boolean }) => post<ActionResult>("api/iscsi/access", b),
  expand: (b: { volume_id: string; size_gb: number }) => post<ActionResult>("api/volumes/expand", b),
  deleteVolume: (b: { volume_id: string; confirm_name: string }) => post<ActionResult>("api/volumes/delete", b),
  fsList: (path: string) => req<FsList>(`api/fs/list?path=${encodeURIComponent(path)}`),
  mergeImport: (roots: Record<string, string>) => post<ActionResult>("api/merge/import", { roots }),
  browseVolume: (volume_id: string, path: string) =>
    req<{ ok: boolean; path: string; dirs: { name: string; platform: string; game: boolean }[]; truncated: boolean; error?: string }>(
      `api/library/browse?volume_id=${encodeURIComponent(volume_id)}&path=${encodeURIComponent(path)}`,
    ),
  customGames: () => req<CustomGames>("api/library/custom"),
  addCustomGame: (b: { path: string; name: string; platform: string }) => post<ActionResult>("api/library/custom", { action: "add", ...b }),
  removeCustomGame: (path: string) => post<ActionResult>("api/library/custom", { action: "remove", path }),
  hideGame: (key: string, hide = true) => post<ActionResult>("api/library/custom", { action: hide ? "hide" : "unhide", key }),
  safety: () => req<SafetyInfo>("api/safety"),
  rollback: (name: string) => post<ActionResult>("api/safety/rollback", { name }),
  deleteRestorePoint: (name: string) => post<ActionResult>("api/safety/restore-point/delete", { name }),
  checkStart: () => post<ActionResult>("api/check/start"),
  checkDiscard: () => post<ActionResult>("api/check/discard"),
  checkPromote: () => post<ActionResult>("api/check/promote"),
  /** 母盘体检脚本 / 修复 Steam 下载脚本（不针对某块盘） */
  toolScriptUrl: (mode: "check" | "steamfix" | "perftest", portal = "") => `api/client/script?mode=${mode}&portal=${encodeURIComponent(portal)}`,
  clientScriptUrl: (b: { volume_id: string; portal?: string; mcs?: number; clean?: boolean; pair?: boolean; mode?: "disconnect" }) =>
    `api/client/script?volume_id=${encodeURIComponent(b.volume_id)}&portal=${encodeURIComponent(b.portal ?? "")}&mcs=${b.mcs ?? 1}&clean=${b.clean ? 1 : 0}` +
    `${b.pair ? "&pair=1" : ""}${b.mode ? `&mode=${b.mode}` : ""}`,
};
