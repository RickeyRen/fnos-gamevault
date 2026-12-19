// 与 app/server 返回的 JSON 一一对应（字段以实际接口为准）

export type Engine = "zfs" | "lvm-thin";

export interface ZfsPool {
  name: string;
  size_bytes: number;
  alloc_bytes: number;
  free_bytes: number;
  frag_pct: number;
  cap_pct: number;
  dedup_ratio: string;
  health: string;
  engine: "zfs";
  layout?: string;
  has_l2arc?: boolean;
  rec_volblocksize?: string;
  gv_root?: string;
  fnos_label?: string;
  fnos_comment?: string;
  mountpoint?: string;
  fnos_snapshot_plan?: string;
}

export interface ThinPool {
  name: string;
  vg: string;
  lv: string;
  size_bytes: number;
  alloc_bytes: number;
  free_bytes: number;
  cap_pct: number;
  metadata_pct: number;
  chunk_size: number;
  health: string;
  engine: "lvm-thin";
}

export interface Volume {
  id: string;
  name: string;
  full_name: string;
  pool: string;
  engine: Engine;
  device_path: string;
  real_device?: string;
  block_name: string;
  logical_size_bytes: number;
  used_bytes: number;
  refer_bytes: number;
  data_percent?: number;
  shared_bytes: number;
  origin: string;
  is_clone: boolean;
  warnings: string[];
  role: "base" | "clone" | "private" | "standalone" | string;
  owner: string;
  display_name: string;
  notes: string;
  parent_base?: string;
  volblocksize?: string;
  dedup?: string;
  sync?: string;
  snap_bytes?: number;
  fnos_snaps?: number;
}

export interface Snapshot {
  name: string;
  dataset: string;
  snap: string;
  used_bytes: number;
  refer_bytes: number;
  engine: Engine;
}

export interface MdArray {
  name: string;
  device: string;
  state: string;
  level: string;
  members: string[];
  size_bytes: number;
}

export interface Bcache {
  name: string;
  device: string;
  state: string;
  cache_mode: string;
  dirty_data_str: string;
  dirty_bytes: number;
  sequential_cutoff_str: string;
  sequential_cutoff_bytes: number;
  writeback_percent: number;
  hit_ratio_5m_pct: number;
  hit_ratio_1h_pct: number;
  hit_ratio_total_pct: number;
  size_bytes: number;
  cache_size_bytes: number;
  cache_used_pct: number;
}

export interface Disk {
  name: string;
  device: string;
  size_bytes: number;
  model: string;
  serial: string;
  transport: string;
  media_type: "HDD" | "SSD" | string;
  temp_c: number | null;
  health: string;
  power_on_hours: number | null;
  wear_pct: number | null;
}

export interface ArcStats {
  size_bytes: number;
  c_max_bytes: number;
  hit_ratio_pct: number;
  l2_size_bytes: number;
  l2_hit_ratio_pct: number;
}

export interface Storage {
  active_engines: string[];
  primary_engine: string;
  zfs: { available: boolean; pools: ZfsPool[]; volumes: Volume[]; snapshots: Snapshot[]; arc: ArcStats | null };
  lvm_bcache: {
    available: boolean;
    md_arrays: MdArray[];
    bcaches: Bcache[];
    pools: ThinPool[];
    volumes: Volume[];
    snapshots: Snapshot[];
  };
  volumes: Volume[];
  disks: Disk[];
}

export interface Nic {
  iface: string;
  state: string;
  speed_mbps: number;
  mtu: number;
  ipv4: string;
  rx_mbs: number;
  tx_mbs: number;
  rx_gbps: number;
  tx_gbps: number;
  rx_errors: number;
  tx_errors: number;
}

export interface BlockIo {
  name: string;
  read_mbs: number;
  write_mbs: number;
  read_iops: number;
  write_iops: number;
  avg_lat_ms: number;
  in_flight: number;
}

export interface Metrics {
  ts: number;
  cpu_pct: number;
  system: {
    mem_total_bytes: number;
    mem_used_bytes: number;
    mem_avail_bytes: number;
    mem_used_pct: number;
    swap_total_bytes: number;
    swap_used_bytes: number;
    swap_used_pct: number;
    load_1m: number;
    load_5m: number;
    load_15m: number;
  };
  primary_nic: Nic | null;
  nics: Nic[];
  blocks: Record<string, BlockIo>;
  iscsi_io_summary: { read_mbs: number; write_mbs: number; iops: number };
  zfs_arc: ArcStats | null;
  bcaches: Bcache[];
  /** 每秒缓存命中 / 未命中次数；第一个采样点或计数器重置时为 null */
  cache_io?: { bcache: { hit: number; miss: number } | null; zfs: { mem: number; l2: number; miss: number } | null };
  scan_running?: boolean;
  benchmark_running?: boolean;
  /** NAS 自己在读写游戏盘（扫描游戏库、合并）：这段时间的盘读写不算玩家的活动 */
  nas_io?: boolean;
}

export interface Session {
  local_ip: string;
  peer_ip: string;
  peer_port: string;
  recv_q: number;
  send_q: number;
}

export interface TargetLun {
  lun: string;
  backstore: string;
  backstore_type: string;
  udev_path: string;
  real_device: string;
  block_name: string;
  attribs: Record<string, string>;
}

export interface Target {
  iqn: string;
  tpg: string;
  enabled: boolean;
  portals: string[];
  params: Record<string, string>;
  luns: TargetLun[];
  active_clients: { initiator_iqn: string; client_ip: string; local_ip?: string }[];
  warnings: string[];
}

export interface GameInstance {
  volume_id: string;
  volume_name: string;
  owner: string;
  role: string;
  is_clone: boolean;
  size_bytes: number;
  buildid: string;
  last_updated: number;
  /** Steam 记录的最后游玩时间（秒），0 = 在这块盘上没玩过 */
  last_played?: number;
  install_path: string;
}

export interface Game {
  key: string;
  appid: string;
  /** 后端查到的 Steam 封面真实地址；没有就按 AppID 拼老地址 */
  cover?: string;
  name: string;
  platform: string;
  size_bytes: number;
  size_estimated: boolean;
  status: "shared_single_copy" | "shared_drifted" | "duplicate_waste" | "unique_private" | string;
  status_label: string;
  copy_count: number;
  physical_copies: number;
  saved_bytes: number;
  reclaimable_bytes: number;
  owners: string[];
  instances: GameInstance[];
  /** 以下来自 Steam 公开接口（后端 steam_art），查不到时没有 */
  genres?: string[];
  blurb?: string;
  latest_build?: string;
  steam_updated?: number;
  /** 母盘上的版本比 Steam 上的旧 */
  update_available?: boolean;
  /** 所有盘里最近一次游玩的时间和是谁 */
  last_played?: number;
  last_player?: string | null;
}

export interface LibraryVolume {
  volume_id: string;
  volume_name: string;
  display_name: string;
  owner: string;
  role: string;
  engine: Engine;
  used_bytes: number;
  logical_size_bytes: number;
  games: unknown[];
  leftover_temp_files: { name: string; size_bytes: number }[];
  scan_status: string;
  scan_error: string;
}

export interface CustomGames {
  add: { path: string; name: string; platform: string }[];
  hide: string[];
}

export interface Library {
  scanned_at: number;
  summary: {
    total_unique_games: number;
    total_installed_instances: number;
    single_copy_shared_games: number;
    drifted_shared_games: number;
    duplicate_waste_games: number;
    unique_private_games: number;
    total_logical_game_bytes: number;
    shared_saved_bytes: number;
    savings_pct: number;
    reclaimable_duplicate_bytes: number;
    temp_leftover_bytes: number;
  };
  volumes: LibraryVolume[];
  games: Game[];
}

/** 玩家的盘换过一块、target 名变了，那台电脑还没连上新名字 */
export interface RenamedTarget {
  old: string;
  new: string;
  owner: string;
  volume_id: string;
  since: number;
}

export interface Overview {
  app: { name: string; version: string };
  storage: Storage;
  metrics: Metrics;
  history: Metrics[];
  iscsi: { targets: Target[]; active_sessions: Session[]; online_player_count: number; exports: ExportInfo[]; renamed?: RenamedTarget[] };
  library: Library | null;
  scan_running: boolean;
  benchmark_running: boolean;
  net_cc?: NetCC;
  /** 玩家名 → 头像地址（连接脚本从玩家电脑本机的 Steam 头像缓存传上来） */
  avatars?: Record<string, string>;
}

/** 局域网 TCP 拥塞算法：BBR 会让游戏盘慢一半 */
export interface NetCC {
  global: string;
  routes: { dst: string; dev: string; src: string; route_algo: string; algo: string }[];
  slow: string[];
  needs_fix: boolean;
  enabled: boolean;
}

export interface Tuning {
  primary_nic: string;
  nic_ring: { max_rx: string; max_tx: string; cur_rx: string; cur_tx: string };
  sysctls: Record<string, string>;
  /** ZFS 性能参数当前值；空字符串 = 这台 NAS 没有这个参数 */
  zfs?: Record<string, string>;
  zfs_rec?: Record<string, string>;
  targets: { iqn: string; params: Record<string, string> }[];
}

export interface AuditItem {
  id: number;
  created_at: number;
  action: string;
  target: string;
  status: string;
  detail: string;
}

export interface BenchItem {
  id: number;
  created_at: number;
  target: string;
  engine: string;
  seq_read_mbs: number;
  rand4k_read_iops: number;
  avg_lat_ms: number;
  p99_lat_ms: number;
}

export interface MergeGame {
  appid: string;
  name: string;
  buildid: number;
  action: "add" | "update" | "folder";
  source: string;
  owners: string[];
  size_bytes: number;
  kind?: "steam" | "folder";
  platform?: string;
}
export interface MergeResult {
  started_at: number;
  finished_at: number;
  reason: string;
  status: "ok" | "partial" | "error";
  added: MergeGame[];
  bytes: number;
  errors: string[];
}
export interface MergeInfo {
  state: {
    running: boolean;
    step: string;
    progress: number;
    started_at?: number;
    // 正在复制时的细节（2.8.1 起）：第几款 / 共几款、已复制字节、当前这款的进度、速度和预计剩余
    detail?: {
      phase?: "steam" | "workshop" | "folders";
      index?: number;
      count?: number;
      item?: string;
      item_bytes?: number;
      item_done?: number;
      item_pct?: number;
      done_bytes?: number;
      total_bytes?: number;
      speed_bps?: number;
      eta_secs?: number | null;
    };
    log: { ts: number; level: string; msg: string }[];
    last: MergeResult | null;
  };
  schedule: { enabled: boolean; hour: number; update_idle?: boolean };
  history: MergeResult[];
  preview: MergeGame[];
  scanned_at: number;
  topology: { base?: string; clones?: { name: string; owner: string }[] };
  online: string[];
  /** 母盘连着电脑（装游戏那台）：这时不能合并 */
  base_online?: boolean;
  /** 合并时电脑开着、自己的盘还没更新的玩家 */
  pending?: { volume_id: string; name: string; owner: string; since: number; online: boolean; idle_min: number }[];
  idle_min_required?: number;
  error: string;
}

export interface ExportInfo {
  volume_id: string;
  name: string;
  iqn: string;
  device_path: string;
  initiators: string[];
  chap: boolean;
  chap_user: string;
  live: { open: boolean; initiators: string[]; chap: boolean };
}

export interface Feature {
  ok: boolean;
  name: string;
  missing: string[];
  hint?: string;
}

export interface BcacheDev {
  name: string;
  state: string;
  mode: string;
  sequential_cutoff: string;
  congested_read_us: string;
  congested_write_us: string;
  dirty: string;
  hit_ratio: string;
  tuned: boolean;
  has_cache: boolean;
}

export interface SystemInfo {
  tools: Record<string, boolean>;
  lio: boolean;
  features: Record<string, Feature>;
  bcache: BcacheDev[];
  nas_ips: { ip: string; iface: string; speed_mbps: number }[];
  nic_warnings: { nic: string; ip: string; level: "warn" | "info"; title: string; detail: string }[];
  bcache_tuning: boolean;
  storage_notes: string[];
  fnos_phantom: { lv: string; vg: string; size_bytes: number; shown_as: string; used_by: string }[];
  fnos_iscsi: { present: boolean; running: boolean; sync: { at: number; ok: boolean | null; msg: string } };
}

export interface Blueprint {
  title: string;
  warning: string;
  commands: string[];
  notes?: string[];
}

export interface FsList {
  path: string;
  parent?: string;
  dirs: { name: string; path: string; steam?: boolean }[];
  steam_here?: boolean;
}

export interface RestorePoint {
  name: string;
  created_at: number;
  bytes: number | null;
}
export type CheckStatus = "waiting" | "running" | "fixed" | "clean" | "failed" | "discarded" | "promoted";
export interface BaseCheck {
  status?: CheckStatus;
  base_name?: string;
  created_at?: number;
  started_at?: number;
  finished_at?: number;
  initiator?: string;
  exit_code?: number | null;
  verdict_text?: string;
  base_note?: string;
  base_unsafe?: string;
  log?: string;
  note?: string;
}
export interface SafetyInfo {
  base: string;
  engine: string;
  restore_points: RestorePoint[];
  check: BaseCheck;
  busy: boolean;
}

export interface PerfStat {
  mbs?: number;
  iops?: number;
  p50?: number;
  p90?: number;
  p99?: number;
  max?: number;
  over100?: number;
  ops?: number;
}
export interface PerfBottleneck {
  key: string;
  severity: "main" | "minor" | "note";
  title: string;
  detail: string;
  fix: string;
}
export interface PerfPhaseNas {
  cpu_pct?: number;
  cpu_max_core?: number;
  data_util_max?: number | null;
  nic_tx_mbs?: number | null;
  arc_hit_pct?: number | null;
  vol_lat_ms?: number | null;
  other_read_mbs?: number;
}
export interface PerfResult {
  id: string;
  created_at: number;
  player: string;
  volume_name: string;
  engine: string;
  nas_link_mbps: number;
  client: { name: string; cpu: string; ram_gb: number; os: string; nic: string; link_mbps: number; wifi: boolean; routed: boolean; letter: string; files: number };
  disks: { name: string; role: string; media: string }[];
  results: Partial<Record<"net" | "rtt" | "seq" | "hot" | "hot4k" | "hot64k" | "rand4k" | "rand64k", PerfStat>>;
  nas: Partial<Record<"net" | "seq" | "hot" | "hot4k" | "hot64k" | "rand4k" | "rand64k", PerfPhaseNas>>;
  diagnosis: {
    tier: string;
    label: string;
    hot_tier: string;
    hot_label: string;
    headline: string;
    bottlenecks: PerfBottleneck[];
    load_10gb_cold: string;
    load_10gb_hot: string;
    categories: { key: string; title: string; examples: string; ok: boolean; ok_hot?: boolean; verdict: string }[];
    library: { name: string; appid: string; why: string; ok: boolean; verdict: string }[];
    library_more: number;
    line_mbs: number;
  };
}
export interface PerfStatus {
  running: boolean;
  phase: string;
  player: string;
  results: PerfResult[];
}
