import { motion } from "motion/react";
import { AlertTriangle, CheckCircle2, Copy, KeyRound, LogOut, Network, Wrench, XCircle, Zap } from "lucide-react";
import { useEffect, useState } from "react";
import type { PageKey } from "../App";
import { PageHeader } from "../App";
import { api, session } from "../lib/api";
import type { Blueprint, SystemInfo } from "../lib/types";
import { useAction } from "../lib/useAction";
import { Badge, Button, Card, CardTitle, Field, LoadError, Page, Skeleton, inputCls, useCopy } from "../ui/core";
import { useData } from "../lib/store";
import { fmtBytes } from "../lib/format";
import { Row, zfsPoolLabel } from "./Volumes";

export default function SystemPage(_: { go: (p: PageKey) => void }) {
  const [sys, setSys] = useState<SystemInfo | null>(null);
  const [bp, setBp] = useState<Blueprint | null>(null);
  const { busy, run } = useAction();
  const { overview: o } = useData();
  const [loadErr, setLoadErr] = useState("");
  const load = () =>
    api
      .system()
      .then((s) => {
        setSys(s);
        setLoadErr("");
      })
      .catch((e: Error) => setLoadErr(e.message));
  useEffect(() => {
    load();
    api.blueprint().then(setBp).catch(() => {});
  }, []);
  if (!sys) return loadErr ? <LoadError error={loadErr} onRetry={load} /> : <Skeleton className="h-[60vh] rounded-[26px]" />;
  const feats = Object.entries(sys.features);
  // 飞牛「文件快照」会递归拍到放游戏盘的 ZFS 存储空间上
  const snapPools = (o?.storage.zfs.pools ?? [])
    .map((p) => {
      const vs = (o?.storage.volumes ?? []).filter((v) => v.engine === "zfs" && v.pool === p.name);
      return { p, vs, held: vs.reduce((n, v) => n + (v.fnos_snaps ? v.snap_bytes ?? 0 : 0), 0), snaps: vs.reduce((n, v) => n + (v.fnos_snaps ?? 0), 0) };
    })
    .filter((x) => x.vs.length > 0 && (x.p.fnos_snapshot_plan || x.snaps > 0));
  const allOk = feats.every(([, f]) => f.ok || ["zfs", "lvm", "smart"].includes(f.name));

  return (
    <Page>
      <PageHeader
        title="系统"
        sub="环境自检、缓存参数、网卡建议和管理密码"
        right={
          session.gateway ? undefined : (
            <Button icon={<LogOut size={15} />} onClick={async () => { await api.logout().catch(() => {}); location.reload(); }}>
              退出登录
            </Button>
          )
        }
      />

      {sys.fnos_phantom?.length > 0 && (
        <Card>
          <div className="flex gap-3 rounded-[14px] bg-[color-mix(in_srgb,var(--red)_10%,transparent)] px-4 py-3.5">
            <AlertTriangle size={20} className="mt-0.5 shrink-0 text-red" />
            <div className="text-[13px] leading-relaxed">
              <div className="text-[14px] font-semibold text-red">飞牛「存储空间」里有 {sys.fnos_phantom.length} 个未挂载的空间是游戏池，千万不要去挂载、删除或格式化</div>
              <div className="mt-1 text-label-2">
                游戏池建在飞牛的硬盘阵列上，飞牛会把它的底层卷当成一个「未挂载」的存储空间显示出来。这是正常现象，不影响使用；但在飞牛里点「去挂载」「删除」或「格式化」会毁掉所有玩家的游戏盘。
              </div>
              <div className="mt-2 grid gap-1">
                {sys.fnos_phantom.map((p) => (
                  <div key={p.vg + p.lv} className="text-[12.5px]">
                    · 飞牛里显示为 <span className="font-semibold">「存储空间 {p.shown_as}」</span>（{(p.size_bytes / 1e12).toFixed(2)} TB）—— 实际是逻辑卷 {p.lv}，正被 {p.used_by} 使用
                  </div>
                ))}
              </div>
            </div>
          </div>
        </Card>
      )}

      {snapPools.length > 0 && (
        <Card>
          <div className="flex gap-3 rounded-[14px] bg-[color-mix(in_srgb,var(--orange)_12%,transparent)] px-4 py-3.5">
            <AlertTriangle size={20} className="mt-0.5 shrink-0 text-orange" />
            <div className="text-[13px] leading-relaxed">
              <div className="text-[14px] font-semibold text-orange-ink">飞牛「文件快照」在给游戏盘拍快照</div>
              <div className="mt-1 text-label-2">
                飞牛的存储空间快照会连 GameVault 的游戏盘一起拍，而且默认不自动删除。玩家盘每次改动、每次合并后，旧数据都会被快照留着占空间；在飞牛里回滚整个存储空间也会把游戏盘一起回滚。
                建议在飞牛「文件快照」里关掉下面存储空间的计划，或者把游戏单独放到一个不开快照的存储空间。重置 / 合并克隆盘时 GameVault 会顺手删掉克隆盘上的这些快照，母盘上的需要你在「文件快照」里删。
              </div>
              <div className="mt-2 grid gap-1">
                {snapPools.map(({ p, snaps, held }) => (
                  <div key={p.name} className="text-[12.5px]">
                    · <span className="font-semibold">{zfsPoolLabel(p)}</span>：{p.fnos_snapshot_plan ? "计划开着" : "计划已关"}，游戏盘上现有 {snaps} 个飞牛快照
                    {held > 0 ? `，占住 ${fmtBytes(held)}` : ""}
                  </div>
                ))}
              </div>
            </div>
          </div>
        </Card>
      )}

      <div className="grid gap-3.5 @pxl:grid-cols-2">
        <Card>
          <CardTitle sub="这台飞牛上能用哪些功能" right={<Badge t={allOk ? "green" : "orange"}>{allOk ? "全部可用" : "部分受限"}</Badge>}>
            环境自检
          </CardTitle>
          <div className="grid gap-2">
            {feats.map(([k, f]) => (
              <div key={k} className="flex items-start gap-2.5 rounded-[12px] bg-fill px-3.5 py-2.5 text-[13px]">
                {f.ok ? <CheckCircle2 size={16} className="mt-0.5 shrink-0 text-green" /> : <XCircle size={16} className="mt-0.5 shrink-0 text-red" />}
                <div className="min-w-0 flex-1">
                  <div className="font-semibold">{f.name}</div>
                  {!f.ok && <div className="text-[12px] text-label-2">缺少：{f.missing.join("、")}{f.hint ? `。${f.hint}` : ""}</div>}
                </div>
              </div>
            ))}
          </div>
          {sys.storage_notes.length > 0 && <div className="mt-3 text-[12px] text-label-2">启动时：{sys.storage_notes.join("；")}</div>}
          {sys.fnos_iscsi.present && (
            <div className="mt-3 rounded-[12px] bg-fill px-3.5 py-2.5 text-[12.5px] leading-relaxed">
              <div className="font-semibold">与飞牛自带 iSCSI 共存</div>
              <div className="text-label-2">
                飞牛 iSCSI 服务{sys.fnos_iscsi.running ? "运行中" : "未运行"}。它每次启动都会按自己的配置文件重建全部 iSCSI 目标，GameVault 会把游戏盘同步进这个文件，重启后盘会立刻回来，玩家只会断开几秒。
                {sys.fnos_iscsi.sync.at ? ` 上次同步：${new Date(sys.fnos_iscsi.sync.at * 1000).toLocaleString()}${sys.fnos_iscsi.sync.ok ? "，成功" : "，失败：" + sys.fnos_iscsi.sync.msg}` : " 还没同步过。"}
              </div>
            </div>
          )}
        </Card>

        <Card>
          <CardTitle sub="NVMe 缓存（bcache）" right={sys.bcache.length ? <Badge t={sys.bcache.every((b) => b.tuned) ? "green" : "orange"}>{sys.bcache.every((b) => b.tuned) ? "已优化" : "可优化"}</Badge> : <Badge t="gray">未使用</Badge>}>
            缓存参数
          </CardTitle>
          {sys.bcache.length === 0 ? (
            <div className="text-[13px] text-label-2">没有检测到 bcache。用机械盘做游戏池时，加一块 NVMe 做 bcache 缓存能让常玩的游戏接近本地 SSD 的速度，见下方搭建指南。</div>
          ) : (
            <div className="grid gap-3">
              {sys.bcache.map((b) => (
                <div key={b.name} className="grid gap-1.5 text-[13px]">
                  <Row k={b.name} v={`${b.mode} · ${b.state}${b.has_cache ? "" : "（没挂缓存）"}`} />
                  <Row k="顺序读写也进缓存" v={b.sequential_cutoff === "0.0k" || b.sequential_cutoff === "0" ? "是" : <span className="text-orange-ink">否（超过 {b.sequential_cutoff} 绕过缓存）</span>} />
                  <Row k="延迟高时绕过缓存" v={b.congested_read_us === "0" && b.congested_write_us === "0" ? "关" : <span className="text-orange-ink">开（{b.congested_read_us}/{b.congested_write_us} µs）</span>} />
                  <Row k="今日命中率 · 待写回" v={`${b.hit_ratio || "—"}% · ${b.dirty}`} />
                </div>
              ))}
              <div className="text-[12px] leading-relaxed text-label-2">游戏加载几乎全是大块顺序读，默认设置会让它们绕过 NVMe 直接读机械盘。推荐设置会让读过一次的游戏留在缓存里；GameVault 每次启动都会重新应用。</div>
              <Button variant="primary" icon={<Zap size={15} />} loading={busy === "bc"} onClick={async () => (await run("bc", api.bcacheTune, "已应用推荐缓存参数")) && load()}>
                {sys.bcache_tuning ? "重新应用推荐参数" : "应用推荐参数"}
              </Button>
            </div>
          )}
        </Card>
      </div>

      {sys.nic_warnings.length > 0 && (
        <Card>
          <CardTitle sub="根据正在使用的 iSCSI 连接">
            <span className="inline-flex items-center gap-2">
              <Network size={17} /> 网卡建议
            </span>
          </CardTitle>
          <div className="grid gap-2.5">
            {sys.nic_warnings.map((w) => (
              <div key={w.nic + w.title} className="flex gap-2.5 rounded-[14px] bg-fill px-4 py-3 text-[13px]">
                <AlertTriangle size={16} className={w.level === "warn" ? "mt-0.5 shrink-0 text-orange" : "mt-0.5 shrink-0 text-label-3"} />
                <div>
                  <div className="font-semibold">{w.title}</div>
                  <div className="mt-0.5 text-[12.5px] leading-relaxed text-label-2">{w.detail}</div>
                </div>
              </div>
            ))}
          </div>
        </Card>
      )}

      <div className="grid gap-3.5 @pxl:grid-cols-[minmax(0,1fr)_minmax(0,1.4fr)]">
        <PasswordCard />
        {bp && <BlueprintCard bp={bp} />}
      </div>
    </Page>
  );
}

function PasswordCard() {
  const [old, setOld] = useState("");
  const [nw, setNw] = useState("");
  const { busy, run } = useAction();
  return (
    <Card>
      <CardTitle sub="修改后其他浏览器需要重新登录">
        <span className="inline-flex items-center gap-2">
          <KeyRound size={17} /> 管理密码
        </span>
      </CardTitle>
      <div className="grid gap-3">
        <Field label="当前密码">
          <input className={inputCls} type="password" autoComplete="current-password" value={old} onChange={(e) => setOld(e.target.value)} />
        </Field>
        <Field label="新密码（至少 8 位）">
          <input className={inputCls} type="password" autoComplete="new-password" value={nw} onChange={(e) => setNw(e.target.value)} />
        </Field>
        <Button
          variant="primary"
          disabled={!old || nw.length < 8}
          loading={busy === "pw"}
          onClick={async () => {
            if (await run("pw", () => api.changePassword(old, nw), "密码已修改")) {
              setOld("");
              setNw("");
            }
          }}
        >
          修改密码
        </Button>
        <div className="text-[12px] text-label-2">忘记密码：飞牛「应用中心 → GameVault → 设置」里可以直接重置。</div>
      </div>
    </Card>
  );
}

function BlueprintCard({ bp }: { bp: Blueprint }) {
  const { copied, copy } = useCopy();
  return (
    <Card>
      <CardTitle sub="高级：需要在 NAS 终端里手动执行" right={<Button size="sm" icon={<Copy size={14} />} onClick={() => copy(bp.commands.join("\n"))}>{copied ? "已复制" : "复制命令"}</Button>}>
        <span className="inline-flex items-center gap-2">
          <Wrench size={17} /> 搭建高速游戏池
        </span>
      </CardTitle>
      <div className="mb-3 rounded-[14px] bg-fill px-3.5 py-3 text-[12.5px] leading-relaxed">
        <div className="mb-1 text-[13px] font-semibold">推荐：直接用飞牛的 ZFS 存储空间（不用敲命令）</div>
        <div className="text-label-2">
          在飞牛「存储空间管理」里新建一个 ZFS 存储空间专门放游戏（机械盘做条带或 RAIDZ，有 NVMe 就在「SSD 缓存加速」里挂上），并在「文件快照」里别给它开计划；然后回到「游戏盘」页新建母盘时选这个存储空间。飞牛能完整识别，升级、重启都不受影响。
          缺点：飞牛的 SSD 读缓存要游戏反复读过才会变热，首次加载不如下面的 bcache 方案快。
        </div>
      </div>
      <div className="mb-3 text-[13px] font-semibold">进阶：{bp.title}</div>
      <motion.div initial={{ opacity: 0 }} animate={{ opacity: 1 }} className="mb-3 rounded-[14px] bg-[color-mix(in_srgb,var(--red)_10%,transparent)] px-3.5 py-2.5 text-[12.5px] leading-relaxed text-red">
        {bp.warning}
      </motion.div>
      <pre className="scroll max-h-[260px] rounded-[14px] bg-black/85 p-4 text-[11.5px] leading-relaxed text-[#d1d1d6]">{bp.commands.join("\n")}</pre>
      {bp.notes && (
        <ul className="mt-3 grid gap-1 text-[12px] text-label-2">
          {bp.notes.map((n) => (
            <li key={n}>· {n}</li>
          ))}
        </ul>
      )}
    </Card>
  );
}
