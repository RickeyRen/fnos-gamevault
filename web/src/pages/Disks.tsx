import { HugeiconsIcon } from "@hugeicons/react";
import { HardDriveIcon } from "@hugeicons/core-free-icons";
import { motion } from "motion/react";
import { RefreshCw, Thermometer } from "lucide-react";
import { useState } from "react";
import type { PageKey } from "../App";
import { PageHeader } from "../App";
import { api } from "../lib/api";
import { useData } from "../lib/store";
import { useToast } from "../ui/overlay";
import { diskTempColor } from "../lib/derive";
import { fmtBytes, fmtHours, cn } from "../lib/format";
import type { Disk } from "../lib/types";
import { Badge, Bar, Button, Card, CardTitle, Page, Skeleton } from "../ui/core";
import { BarsChart } from "../ui/charts";
import { Row } from "./Volumes";

export default function DisksPage(_: { go: (p: PageKey) => void }) {
  const { overview: o, live, refresh } = useData();
  const toast = useToast();
  const [loading, setLoading] = useState(false);
  const [disks, setDisks] = useState<Disk[] | null>(null);

  if (!o) return <Skeleton className="h-[60vh] rounded-[26px]" />;
  const list = (disks ?? o.storage.disks).slice().sort((a, b) => a.name.localeCompare(b.name, undefined, { numeric: true }));
  const md = o.storage.lvm_bcache.md_arrays;
  const bcs = live?.bcaches ?? o.storage.lvm_bcache.bcaches;
  const zp = o.storage.zfs.pools;

  // 哪块盘属于哪个阵列
  const roleOf = (d: Disk) => {
    if (md.some((m) => m.members.some((x) => x.replace(/\d+$/, "") === d.name))) return "游戏阵列 md0";
    if (bcs.length && d.media_type !== "HDD") return "";
    return "";
  };

  const temps = list.filter((d) => d.temp_c != null);
  const refreshSmart = async () => {
    setLoading(true);
    try {
      setDisks((await api.refreshDisks()).disks);
      await refresh();
      toast("SMART 已刷新");
    } catch (e) {
      toast((e as Error).message, true);
    } finally {
      setLoading(false);
    }
  };

  return (
    <Page>
      <PageHeader
        title="硬盘"
        sub={`${list.filter((d) => d.media_type === "HDD").length} 块机械盘 · ${list.filter((d) => d.media_type !== "HDD").length} 块固态`}
        right={
          <Button icon={<RefreshCw size={15} className={loading ? "animate-spin" : ""} />} disabled={loading} onClick={refreshSmart}>
            刷新 SMART
          </Button>
        }
      />

      {/* 阵列 / 缓存 / 池 */}
      <div className="grid gap-3.5 @pmd:grid-cols-2 @pxl:grid-cols-3">
        {md.map((m) => (
          <Card key={m.name}>
            <CardTitle sub={`${m.level.toUpperCase()} · ${m.members.length} 块盘`} right={<Badge t={m.state.includes("active") || m.state === "clean" ? "green" : "red"}>{m.state}</Badge>}>
              {m.name}
            </CardTitle>
            <div className="text-[26px] font-bold tracking-[-0.03em]">{fmtBytes(m.size_bytes)}</div>
            <div className="mt-2 flex flex-wrap gap-1.5">
              {m.members.map((x) => (
                <Badge key={x}>{x}</Badge>
              ))}
            </div>
            {m.level === "raid0" && <div className="mt-3 text-[12px] text-orange-ink">RAID0 无冗余：任何一块盘坏都会丢整个游戏阵列（游戏可重新下载）</div>}
          </Card>
        ))}
        {bcs.map((b) => (
          <Card key={b.name}>
            <CardTitle sub={`${b.cache_mode} · ${b.state}`} right={<Badge t={b.state === "no cache" ? "red" : "green"}>{b.state === "no cache" ? "无缓存" : "正常"}</Badge>}>
              {b.name}
            </CardTitle>
            <div className="grid gap-1.5 text-[12.5px]">
              <Row k="缓存容量" v={fmtBytes(b.cache_size_bytes)} />
              <Row k="缓存已用" v={`${b.cache_used_pct.toFixed(0)}%`} />
              <Row k="脏数据" v={b.dirty_data_str} />
              <Row k="命中率 5m / 1h / 总" v={`${b.hit_ratio_5m_pct.toFixed(0)}% / ${b.hit_ratio_1h_pct.toFixed(0)}% / ${b.hit_ratio_total_pct.toFixed(0)}%`} />
            </div>
          </Card>
        ))}
        {zp.map((p) => (
          <Card key={p.name}>
            <CardTitle sub={`碎片 ${p.frag_pct}% · 去重 ${p.dedup_ratio}`} right={<Badge t={p.health === "ONLINE" ? "green" : "red"}>{p.health}</Badge>}>
              ZFS 池
            </CardTitle>
            <div className="truncate text-[12px] text-label-2">{p.name}</div>
            <div className="mt-2 flex justify-between text-[12.5px] text-label-2">
              <span>
                {fmtBytes(p.alloc_bytes)} / {fmtBytes(p.size_bytes)}
              </span>
              <span>{p.cap_pct}%</span>
            </div>
            <Bar pct={p.cap_pct} h={8} className="mt-1" color={p.cap_pct > 85 ? "var(--orange)" : "var(--accent)"} />
          </Card>
        ))}
      </div>

      {temps.length > 0 && (
        <Card>
          <CardTitle sub="≥45°C 橙色，≥55°C 红色">
            <span className="flex items-center gap-2">
              <Thermometer size={17} /> 温度
            </span>
          </CardTitle>
          <BarsChart
            labels={temps.map((d) => d.name)}
            data={temps.map((d) => d.temp_c ?? 0)}
            colors={temps.map((d) => ((d.temp_c ?? 0) >= 55 ? "#ff375f" : (d.temp_c ?? 0) >= 45 ? "#ff9f0a" : "#30d158"))}
            color="#30d158"
            height={190}
            unit="°C"
          />
        </Card>
      )}

      <div className="grid gap-3.5 @psm:grid-cols-2 @plg:grid-cols-3 @[64rem]:grid-cols-4">
        {list.map((d, i) => {
          const bad = d.health && d.health !== "PASSED" && d.health !== "OK";
          const role = roleOf(d);
          return (
            <Card key={d.name} hover transition={{ delay: i * 0.02 }} className={cn(bad && "ring-2 ring-red")}>
              <div className="flex items-center gap-2.5">
                <HugeiconsIcon icon={HardDriveIcon} size={26} strokeWidth={1.5} className={cn("shrink-0", d.media_type === "HDD" ? "text-label-2" : "text-indigo")} />
                <div className="min-w-0 flex-1">
                  <div className="text-[14px] font-semibold">
                    {d.name} <span className="font-normal text-label-2">{fmtBytes(d.size_bytes, 0)}</span>
                  </div>
                  <div className="truncate text-[11.5px] text-label-2">{d.model}</div>
                </div>
                <motion.span className="text-[18px] font-bold tnum" style={{ color: diskTempColor(d.temp_c) }} initial={{ opacity: 0 }} animate={{ opacity: 1 }}>
                  {d.temp_c != null ? `${d.temp_c}°` : "—"}
                </motion.span>
              </div>
              <div className="mt-3 grid gap-1.5 text-[12px]">
                <Row k="健康" v={<span className={bad ? "text-red" : "text-green-ink"}>{d.health || "未知"}</span>} />
                <Row k="通电时间" v={fmtHours(d.power_on_hours)} />
                {d.wear_pct != null && <Row k="寿命已用" v={`${d.wear_pct}%`} />}
                <Row k="接口" v={`${d.transport || "—"} · ${d.media_type}`} />
                {role && <Row k="用途" v={role} />}
              </div>
            </Card>
          );
        })}
      </div>
    </Page>
  );
}
