import { motion } from "motion/react";
import { CheckCircle2, Gauge, Network, Server, SlidersHorizontal, Terminal, XCircle } from "lucide-react";
import { useEffect, useState } from "react";
import type { PageKey } from "../App";
import { PageHeader } from "../App";
import { friendlyName } from "../lib/derive";
import { targetOf } from "../lib/setup";
import { api } from "../lib/api";
import { useData, useProMode } from "../lib/store";
import { useToast } from "../ui/overlay";
import { cn, fmtRate } from "../lib/format";
import type { NetCC, Tuning, Volume } from "../lib/types";
import { Badge, Button, Card, CardTitle, Empty, LiveDot, Page, Skeleton } from "../ui/core";
import { Row, ScriptModal } from "./Volumes";

/** 推荐值：和后端 apply_tuning 写入的一致 */
const RECOMMEND: Record<string, string> = {
  "net.core.rmem_max": "33554432",
  "net.core.wmem_max": "33554432",
  "net.ipv4.tcp_rmem": "4096 131072 33554432",
  "net.ipv4.tcp_wmem": "4096 131072 33554432",
};
const LIO_REC: Record<string, string> = {
  MaxRecvDataSegmentLength: "262144",
  MaxXmitDataSegmentLength: "262144",
  FirstBurstLength: "262144",
  MaxBurstLength: "16776192",
  InitialR2T: "No",
  ImmediateData: "Yes",
};
/** 网卡环形缓冲推荐 1024 格（网卡上限更小就用上限）：调到最大（如 100G 网卡的 8192 × 63 队列）会锁住约 5 GB 内存；实测 512~2048 格速度一样、不丢包 */
const RING_REC = 1024;
const ringRec = (max?: string) => Math.min(Number(max) || RING_REC, RING_REC);
const norm = (s: string) => (s || "").replace(/\s+/g, " ").trim();

export default function ConnectPage({ go }: { go: (p: PageKey) => void }) {
  const { overview: o, live, refresh } = useData();
  const toast = useToast();
  const [tuning, setTuning] = useState<Tuning | null>(null);
  const [applying, setApplying] = useState(false);
  const [results, setResults] = useState<{ item: string; ok: boolean; msg: string }[]>([]);
  const [scriptVol, setScriptVol] = useState<Volume | undefined>();
  const [pro] = useProMode();

  const loadTuning = () => api.tuning().then(setTuning).catch(() => {});
  useEffect(() => {
    loadTuning();
  }, []);

  if (!o) return <Skeleton className="h-[60vh] rounded-[26px]" />;
  const targets = o.iscsi.targets;
  const sessions = o.iscsi.active_sessions;
  const nic = live?.primary_nic;
  const volOf = (block: string) => o.storage.volumes.find((v) => v.block_name === block);

  const ring = tuning?.nic_ring;
  const ringOk = ring && ring.max_rx && Number(ring.cur_rx) === ringRec(ring.max_rx) && Number(ring.cur_tx) === ringRec(ring.max_tx);
  const sysOk = tuning ? Object.entries(RECOMMEND).every(([k, v]) => norm(tuning.sysctls?.[k]) === v) : false;
  const zfsRec = tuning?.zfs_rec ?? {};
  const zfsOk = tuning ? Object.entries(zfsRec).every(([k, v]) => !tuning.zfs?.[k] || tuning.zfs[k] === v) : false;

  const apply = async () => {
    if (!tuning) return;
    setApplying(true);
    try {
      const r = await api.applyTuning({
        nic: tuning.primary_nic,
        tune_nic_ring: true,
        ring_rx: ringRec(ring?.max_rx),
        ring_tx: ringRec(ring?.max_tx),
        tune_tcp: true,
        tune_zfs: true,
        tune_lio: true,
      });
      setResults((r.results as typeof results) ?? []);
      toast(r.ok ? "调优已全部生效" : "部分项目未生效，见下方明细", !r.ok);
      loadTuning();
    } catch (e) {
      toast((e as Error).message, true);
    } finally {
      setApplying(false);
    }
  };

  if (!pro) {
    // 简单模式：只回答「谁连上了、没连上怎么办、网络够不够快」
    const players = o.storage.volumes.filter((v) => v.role !== "base");
    const speed = nic?.speed_mbps ?? 0;
    const tuned = !!(tuning && ringOk && sysOk && zfsOk);
    return (
      <Page>
        <PageHeader title="连接" />
        <NetCCCard cc={o.net_cc} onDone={refresh} />
        <Card>
          <CardTitle>玩家电脑</CardTitle>
          {players.length === 0 ? (
            <Empty title="还没有玩家">
              <Button variant="primary" onClick={() => go("volumes")}>
                去添加玩家
              </Button>
            </Empty>
          ) : (
            <div className="grid gap-2">
              {players.map((v) => {
                const t = targetOf(v, targets);
                const ips = t?.active_clients.map((c) => c.client_ip).filter(Boolean) ?? [];
                const b = live?.blocks[v.block_name];
                const rate = b ? b.read_mbs + b.write_mbs : 0;
                return (
                  <div key={v.id} className="flex flex-wrap items-center gap-3 rounded-[16px] bg-fill px-4 py-3">
                    <LiveDot on={ips.length > 0} />
                    <div className="min-w-[11rem] flex-1">
                      <div className="truncate text-[14px] font-semibold">{friendlyName(v)}</div>
                      <div className="text-[12.5px] text-label-2">
                        {ips.length
                          ? `${ips.join("、")}${rate > 0.5 ? ` · ${fmtRate(rate)}` : ""}`
                          : t
                            ? "未连接"
                            : "未开放"}
                      </div>
                    </div>
                    {t ? (
                      !ips.length && (
                        <Button size="sm" icon={<Terminal size={13} />} onClick={() => setScriptVol(v)}>
                          连接脚本
                        </Button>
                      )
                    ) : (
                      <Button size="sm" variant="primary" onClick={() => go("volumes")}>
                        去开放
                      </Button>
                    )}
                  </div>
                );
              })}
            </div>
          )}
        </Card>
        <Card>
          <CardTitle>网络</CardTitle>
          <div className="grid gap-2.5 text-[13px]">
            <div className="flex items-center gap-2">
              <Network size={15} className="text-label-2" />
              {speed ? (
                <span>
                  NAS 网口 <b>{speed >= 1000 ? `${speed / 1000} Gb/s` : `${speed} Mb/s`}</b>：
                  {speed >= 10000 ? "很快" : speed >= 2500 ? "够用" : "偏慢，大游戏首次加载会慢"}
                </span>
              ) : (
                <span className="text-label-2">网口速度读不到（不影响使用）</span>
              )}
            </div>
            <div className="flex flex-wrap items-center gap-2">
              {tuned ? <CheckCircle2 size={15} className="text-green" /> : <SlidersHorizontal size={15} className="text-label-2" />}
              <span className="flex-1">{tuned ? "网络参数已优化" : "网络参数未优化"}</span>
              {!tuned && (
                <Button size="sm" loading={applying} disabled={!tuning} onClick={apply}>
                  一键优化
                </Button>
              )}
            </div>
          </div>
        </Card>
        <ScriptModal vol={scriptVol} targets={targets} onClose={() => setScriptVol(undefined)} />
      </Page>
    );
  }

  return (
    <Page>
      <PageHeader title="连接" sub="iSCSI Target、在线会话和网络调优" />
      <NetCCCard cc={o.net_cc} onDone={refresh} pro />

      <div className="grid gap-3.5 @plg:grid-cols-3">
        <Card hover>
          <div className="flex items-center gap-2 text-[12.5px] font-semibold text-label-2">
            <Server size={15} /> Target
          </div>
          <div className="mt-1 text-[32px] font-bold tracking-[-0.03em] tnum">{targets.length}</div>
          <div className="text-[12px] text-label-2">{targets.filter((t) => t.enabled).length} 个启用</div>
        </Card>
        <Card hover>
          <div className="flex items-center gap-2 text-[12.5px] font-semibold text-label-2">
            <LiveDot on={sessions.length > 0} /> 在线会话
          </div>
          <div className="mt-1 text-[32px] font-bold tracking-[-0.03em] tnum">{sessions.length}</div>
          <div className="text-[12px] text-label-2">{o.iscsi.online_player_count} 位玩家</div>
        </Card>
        <Card hover>
          <div className="flex items-center gap-2 text-[12.5px] font-semibold text-label-2">
            <Network size={15} /> 数据网口
          </div>
          <div className="mt-1 text-[22px] font-bold tracking-[-0.02em]">{nic?.iface ?? "—"}</div>
          <div className="text-[12px] text-label-2">
            {nic ? `${nic.ipv4 || "无 IP"} · MTU ${nic.mtu} · ${nic.speed_mbps ? `${nic.speed_mbps / 1000} Gb/s` : "速率未知"}` : ""}
          </div>
        </Card>
      </div>

      <Card>
        <CardTitle
          sub="每块导出的游戏盘对应一个 Target"
          right={
            <Button size="sm" variant="ghost" onClick={() => go("volumes")}>
              去导出游戏盘
            </Button>
          }
        >
          iSCSI Target
        </CardTitle>
        {targets.length === 0 ? (
          <Empty icon={<Server size={34} />} title="还没有导出任何游戏盘">在「游戏盘」页点卷右侧的链接图标，把它导出为 iSCSI 磁盘</Empty>
        ) : (
          <div className="grid gap-3 @pmd:grid-cols-2">
            {targets.map((t, i) => {
              const vol = t.luns[0] && volOf(t.luns[0].block_name);
              const on = t.active_clients.length > 0;
              return (
                <motion.div key={t.iqn} initial={{ opacity: 0, y: 8 }} animate={{ opacity: 1, y: 0, transition: { delay: i * 0.05 } }} className="rounded-[20px] bg-fill p-4">
                  <div className="flex items-center gap-2">
                    <span className="flex-1 truncate text-[14px] font-semibold">{vol ? friendlyName(vol) : t.iqn.split(":").pop()}</span>
                    {!t.enabled ? <Badge t="red">已停用</Badge> : on ? <Badge t="green"><LiveDot /> 在线</Badge> : <Badge>空闲</Badge>}
                  </div>
                  <div className="mt-1 truncate text-[11.5px] text-label-2">{t.iqn}</div>
                  <div className="mt-3 grid gap-1.5 text-[12.5px]">
                    <Row k="门户" v={t.portals.join("、") || "—"} />
                    <Row k="LUN" v={t.luns.map((l) => `${l.lun} · ${l.backstore_type}/${l.block_name}`).join("、") || "—"} />
                    <Row k="客户端" v={t.active_clients.map((c) => c.client_ip).join("、") || "—"} />
                  </div>
                  {t.warnings.length > 0 && <div className="mt-2 text-[12px] text-orange-ink">⚠ {t.warnings.join("；")}</div>}
                  {vol && (
                    <div className="mt-3">
                      <Button size="sm" icon={<Terminal size={14} />} onClick={() => setScriptVol(vol)}>
                        连接脚本
                      </Button>
                    </div>
                  )}
                </motion.div>
              );
            })}
          </div>
        )}
      </Card>

      {sessions.length > 0 && (
        <Card>
          <CardTitle>TCP 会话</CardTitle>
          <div className="grid gap-2">
            {sessions.map((s) => (
              <div key={s.peer_ip + s.peer_port} className="grid grid-cols-[1fr_auto_auto] gap-4 rounded-[14px] bg-fill px-4 py-2.5 text-[13px]">
                <span className="font-semibold">
                  {s.peer_ip}:{s.peer_port}
                </span>
                <span className="text-label-2">→ {s.local_ip}</span>
                <span className="text-label-2 tnum">
                  Q {s.recv_q}/{s.send_q}
                </span>
              </div>
            ))}
          </div>
        </Card>
      )}

      <Card>
        <CardTitle
          sub="10G 以上直连的推荐参数，全部可逆；ZFS 参数在 NAS 重启后会自动补上"
          right={
            <Button variant="primary" icon={<SlidersHorizontal size={15} />} loading={applying} disabled={!tuning} onClick={apply}>
              一键调优
            </Button>
          }
        >
          网络调优
        </CardTitle>
        {!tuning ? (
          <Skeleton className="h-40" />
        ) : (
          <div className="grid gap-4 @plg:grid-cols-2">
            <div>
              <div className="mb-2 flex items-center gap-2 text-[13px] font-semibold">
                <Check ok={!!ringOk} /> 网卡 Ring Buffer <span className="font-normal text-label-2">（{tuning.primary_nic}）</span>
              </div>
              <div className="grid gap-1.5 rounded-[16px] bg-fill px-4 py-3 text-[12.5px]">
                <Row k="RX 当前 / 推荐" v={`${ring?.cur_rx || "—"} / ${ring?.max_rx ? ringRec(ring.max_rx) : "—"}`} />
                <Row k="TX 当前 / 推荐" v={`${ring?.cur_tx || "—"} / ${ring?.max_tx ? ringRec(ring.max_tx) : "—"}`} />
              </div>
              {Object.keys(zfsRec).some((k) => tuning.zfs?.[k]) && (
                <>
                  <div className="mt-4 mb-2 flex items-center gap-2 text-[13px] font-semibold">
                    <Check ok={zfsOk} /> ZFS 参数
                  </div>
                  <div className="grid gap-1.5 rounded-[16px] bg-fill px-4 py-3 text-[12px]">
                    {Object.entries(zfsRec).filter(([k]) => tuning.zfs?.[k]).map(([k, v]) => {
                      const cur = tuning.zfs?.[k] ?? "";
                      return <Row key={k} k={k} v={<span className={cur === v ? "text-green-ink" : "text-orange-ink"}>{cur}{cur !== v && <span className="text-label-3"> → {v}</span>}</span>} />;
                    })}
                  </div>
                </>
              )}
              <div className="mt-4 mb-2 flex items-center gap-2 text-[13px] font-semibold">
                <Check ok={sysOk} /> TCP 内核参数
              </div>
              <div className="grid gap-1.5 rounded-[16px] bg-fill px-4 py-3 text-[12px]">
                {Object.entries(RECOMMEND).map(([k, v]) => {
                  const cur = norm(tuning.sysctls?.[k]);
                  return <Row key={k} k={k.replace("net.", "")} v={<span className={cur === v ? "text-green-ink" : "text-orange-ink"}>{cur || "—"}{cur !== v && <span className="text-label-3"> → {v}</span>}</span>} />;
                })}
              </div>
            </div>
            <div>
              <div className="mb-2 text-[13px] font-semibold">LIO Target 参数</div>
              {tuning.targets.length === 0 ? (
                <div className="rounded-[16px] bg-fill px-4 py-3 text-[12.5px] text-label-2">没有 Target</div>
              ) : (
                tuning.targets.map((t) => (
                  <div key={t.iqn} className="mb-2 grid gap-1.5 rounded-[16px] bg-fill px-4 py-3 text-[12px]">
                    <div className="truncate text-[12px] font-semibold">{t.iqn.split(":").pop()}</div>
                    {Object.entries(LIO_REC).map(([k, v]) => (
                      <Row key={k} k={k} v={<span className={t.params[k] === v ? "text-green-ink" : "text-orange-ink"}>{t.params[k] ?? "—"}</span>} />
                    ))}
                  </div>
                ))
              )}
            </div>
          </div>
        )}
        {results.length > 0 && (
          <div className="mt-4 grid gap-1.5">
            {results.map((r, i) => (
              <motion.div key={i} initial={{ opacity: 0, x: -6 }} animate={{ opacity: 1, x: 0, transition: { delay: i * 0.03 } }} className="flex items-start gap-2 text-[12.5px]">
                {r.ok ? <CheckCircle2 size={14} className="mt-0.5 text-green" /> : <XCircle size={14} className="mt-0.5 text-red" />}
                <span className="font-medium">{r.item}</span>
                <span className="text-label-2">{r.msg}</span>
              </motion.div>
            ))}
          </div>
        )}
      </Card>

      <ScriptModal vol={scriptVol} targets={targets} onClose={() => setScriptVol(undefined)} />
    </Page>
  );
}

function Check({ ok }: { ok: boolean }) {
  return <span className={cn("grid h-5 w-5 place-items-center rounded-full", "text-[12px] font-bold", ok ? "bg-[color-mix(in_srgb,var(--green)_16%,transparent)] text-green" : "bg-[color-mix(in_srgb,var(--orange)_18%,transparent)] text-orange")}>{ok ? "✓" : "!"}</span>;
}

/** BBR 会让局域网里的游戏盘慢一半：有问题时醒目提示 + 一键修复；修好后专业模式里留一行状态 */
function NetCCCard({ cc, onDone, pro }: { cc?: NetCC; onDone: () => Promise<void>; pro?: boolean }) {
  const toast = useToast();
  const [busy, setBusy] = useState(false);
  if (!cc) return null;
  const set = async (on: boolean) => {
    setBusy(true);
    try {
      const r = await api.setNetCC(on);
      toast(r.ok ? (on ? "已修复。电脑重新连接游戏盘后生效（重启电脑即可）" : "已恢复系统默认") : r.error || "没改成功", !r.ok);
      await onDone();
    } catch (e) {
      toast((e as Error).message, true);
    } finally {
      setBusy(false);
    }
  };
  if (cc.needs_fix)
    return (
      <Card className="ring-1 ring-[color-mix(in_srgb,var(--orange)_45%,transparent)]">
        <div className="flex flex-wrap items-center gap-3">
          <Gauge size={22} className="shrink-0 text-orange" />
          <div className="min-w-[14rem] flex-1">
            <div className="text-[15px] font-semibold">网络设置会拖慢游戏盘</div>
            <div className="mt-0.5 text-[12.5px] text-label-2">
              NAS 在局域网里用的是 BBR 拥塞算法：适合外网，在 10G 以上的局域网里读游戏可能只有一半速度。修复只改局域网，外网照旧
            </div>
          </div>
          <Button variant="primary" loading={busy} onClick={() => set(true)}>
            一键修复
          </Button>
        </div>
        {pro && <div className="mt-2 text-[11.5px] text-label-3">受影响：{cc.slow.join("、")}</div>}
      </Card>
    );
  if (!pro || !cc.enabled) return null;
  return (
    <Card>
      <div className="flex flex-wrap items-center gap-2 text-[13px]">
        <CheckCircle2 size={15} className="text-green" />
        <span className="flex-1">局域网拥塞算法：cubic（{cc.routes.map((r) => r.dst).join("、")}）</span>
        <Button size="sm" variant="ghost" loading={busy} onClick={() => set(false)}>
          恢复默认
        </Button>
      </div>
    </Card>
  );
}
