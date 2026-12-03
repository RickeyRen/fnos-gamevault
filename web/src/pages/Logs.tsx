import { motion } from "motion/react";
import { CheckCircle2, AlertTriangle, XCircle, RefreshCw } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import type { PageKey } from "../App";
import { PageHeader } from "../App";
import { api } from "../lib/api";
import { useToast } from "../ui/overlay";
import { fmtTime } from "../lib/format";
import type { AuditItem } from "../lib/types";
import { Badge, Button, Card, Empty, Page, Segmented, Skeleton } from "../ui/core";

const ACTION: Record<string, string> = {
  game_scan: "扫描游戏库",
  set_role: "设置角色",
  apply_tuning: "网络调优",
  create_base: "新建母盘",
  create_player_clone: "新建克隆",
  refresh_clone: "重置克隆",
  benchmark: "基准测试",
  iscsi_export: "导出 iSCSI",
  iscsi_unexport: "取消导出",
};

type F = "all" | "ok" | "error";

export default function LogsPage(_: { go: (p: PageKey) => void }) {
  const [items, setItems] = useState<AuditItem[] | null>(null);
  const [f, setF] = useState<F>("all");
  const [loading, setLoading] = useState(false);
  const toast = useToast();
  const load = async () => {
    setLoading(true);
    try {
      setItems((await api.audit()).items);
    } catch (e) {
      toast(`日志没加载出来：${(e as Error).message}`, true);
    } finally {
      setLoading(false);
    }
  };
  useEffect(() => {
    load();
  }, []);
  const list = useMemo(() => (items ?? []).filter((i) => f === "all" || (f === "ok" ? i.status === "ok" : i.status !== "ok")), [items, f]);

  return (
    <Page>
      <PageHeader
        title="日志"
        sub="所有写操作的记录"
        right={
          <>
            <Segmented<F>
              id="log-f"
              value={f}
              onChange={setF}
              options={[
                { value: "all", label: "全部" },
                { value: "ok", label: "成功" },
                { value: "error", label: "失败" },
              ]}
            />
            <Button icon={<RefreshCw size={15} className={loading ? "animate-spin" : ""} />} onClick={load}>
              刷新
            </Button>
          </>
        }
      />
      <Card pad={false} className="overflow-hidden">
        {!items ? (
          <Skeleton className="m-5 h-40" />
        ) : list.length === 0 ? (
          <Empty title="没有记录" />
        ) : (
          <div className="relative py-3">
            <div className="absolute top-6 bottom-6 left-[31px] w-px bg-sep" />
            {list.map((it, i) => (
              <motion.div key={it.id} initial={{ opacity: 0, x: -8 }} animate={{ opacity: 1, x: 0, transition: { delay: Math.min(i, 25) * 0.025 } }} className="relative flex gap-4 px-5 py-2.5">
                <span className="relative z-10 mt-0.5 grid h-6 w-6 shrink-0 place-items-center rounded-full bg-[var(--glass-strong)]">
                  {it.status === "ok" ? <CheckCircle2 size={18} className="text-green" /> : it.status === "partial" ? <AlertTriangle size={18} className="text-orange" /> : <XCircle size={18} className="text-red" />}
                </span>
                <div className="min-w-0 flex-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="text-[14px] font-semibold">{ACTION[it.action] ?? it.action}</span>
                    <Badge>{it.target}</Badge>
                    <span className="ml-auto text-[12px] text-label-2">{fmtTime(it.created_at)}</span>
                  </div>
                  {it.detail && <div className="mt-0.5 line-clamp-3 text-[12.5px] break-all text-label-2">{it.detail}</div>}
                </div>
              </motion.div>
            ))}
          </div>
        )}
      </Card>
    </Page>
  );
}
