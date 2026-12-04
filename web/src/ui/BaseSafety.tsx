import { AnimatePresence, motion } from "motion/react";
import { CheckCircle2, ChevronDown, Download, History, ShieldAlert, ShieldCheck, Stethoscope, Trash2, Undo2, XCircle } from "lucide-react";
import { useCallback, useEffect, useState, type ReactNode } from "react";
import { api } from "../lib/api";
import { fmtBytes, fmtTime } from "../lib/format";
import type { SafetyInfo, SystemInfo } from "../lib/types";
import { Button, Card, CardTitle, Spinner, inputCls } from "./core";
import { Modal, useToast } from "./overlay";

/** 母盘安全：合并前的还原点 + 母盘体检（在一台玩家电脑上对母盘副本跑 chkdsk）。 */
export function SafetyCard({ busy, onStarted }: { busy: boolean; onStarted: () => void }) {
  const toast = useToast();
  const [info, setInfo] = useState<SafetyInfo | null>(null);
  const [sys, setSys] = useState<SystemInfo | null>(null);
  const [portal, setPortal] = useState("");
  const [acting, setActing] = useState("");
  const [confirm, setConfirm] = useState<null | { kind: "rollback"; name: string; at: number } | { kind: "promote" }>(null);

  const load = useCallback(() => api.safety().then(setInfo).catch(() => {}), []);
  useEffect(() => {
    load();
    api.system().then(setSys).catch(() => {});
  }, [load]);
  const st = info?.check.status;
  const live = busy || st === "waiting" || st === "running";
  useEffect(() => {
    const t = setInterval(load, live ? 4000 : 15_000);
    return () => clearInterval(t);
  }, [live, load]);

  const act = async (key: string, fn: () => Promise<{ ok: boolean; error?: string; message?: string }>, okMsg: string, started = false) => {
    setActing(key);
    try {
      const r = await fn();
      if (!r.ok) throw new Error(r.error || "操作失败");
      toast(r.message || okMsg);
      if (started) onStarted();
      load();
    } catch (e) {
      toast((e as Error).message, true);
    } finally {
      setActing("");
      setConfirm(null);
    }
  };

  if (!info || !info.base) return null;
  const ips = [...(sys?.nas_ips ?? [])].sort((a, b) => b.speed_mbps - a.speed_mbps);
  const p = portal || ips[0]?.ip || "";
  const c = info.check;
  const rp = info.restore_points[0];

  return (
    <Card>
      <CardTitle sub="错误一旦写进母盘，每次重建都会带给所有玩家。合并前自动留还原点，也可以随时给母盘做体检">母盘安全</CardTitle>
      <div className="grid gap-3 @pxl:grid-cols-2">
        {/* 还原点 */}
        <Section icon={<History size={17} />} title="还原点" sub="每次合并写母盘之前自动建立，只保留最近一份">
          {rp ? (
            <div className="flex flex-wrap items-center gap-2">
              <div className="min-w-0 flex-1 text-[13px]">
                <div className="font-semibold">上次合并之前 · {fmtTime(rp.created_at)}</div>
                <div className="text-[12px] text-label-2">{rp.bytes != null ? `额外占用 ${fmtBytes(rp.bytes)}` : "只占合并后被改写的那部分空间"}</div>
              </div>
              <Button size="sm" variant="secondary" icon={<Undo2 size={13} />} disabled={busy || !!acting} onClick={() => setConfirm({ kind: "rollback", name: rp.name, at: rp.created_at })}>
                退回到这里
              </Button>
              <Button size="sm" variant="ghost" icon={<Trash2 size={13} />} loading={acting === "rpdel"} disabled={busy || !!acting} onClick={() => act("rpdel", () => api.deleteRestorePoint(rp.name), "已删除还原点")}>
                删除
              </Button>
            </div>
          ) : (
            <div className="text-[13px] text-label-2">还没有还原点：下一次合并时会自动建立。</div>
          )}
        </Section>

        {/* 母盘体检 */}
        <Section icon={<Stethoscope size={17} />} title="母盘体检" sub="NAS 上没有可靠的 chkdsk：做一份母盘副本，借一台玩家电脑用 Windows 检查，母盘本身不动">
          {st === "waiting" || st === "running" ? (
            <div className="grid gap-2.5 text-[13px]">
              {st === "running" ? (
                <div className="flex items-center gap-2 font-semibold">
                  <Spinner className="text-orange" /> 正在检查{c.started_at ? `（${fmtTime(c.started_at)} 开始）` : ""}，完成后结果会显示在这里
                </div>
              ) : (
                <>
                  <div className="text-label-2">母盘副本已准备好。下载体检脚本，拷到任意一台玩家电脑上双击运行（会弹管理员确认）。体检不碰那台电脑自己的游戏盘，但检查期间磁盘会比较忙。</div>
                  <div className="flex flex-wrap items-center gap-2">
                    <select className={inputCls + " !w-auto"} value={p} onChange={(e) => setPortal(e.target.value)}>
                      {ips.map((x) => (
                        <option key={x.ip} value={x.ip}>
                          {x.ip}（{x.iface}）
                        </option>
                      ))}
                    </select>
                    <a href={p ? api.toolScriptUrl("check", p) : undefined} download>
                      <Button size="sm" variant="primary" icon={<Download size={13} />} disabled={!p}>
                        下载体检脚本
                      </Button>
                    </a>
                  </div>
                </>
              )}
              <div>
                <Button size="sm" variant="ghost" loading={acting === "discard"} disabled={!!acting} onClick={() => act("discard", api.checkDiscard, "已结束体检")}>
                  结束体检
                </Button>
              </div>
            </div>
          ) : st === "fixed" ? (
            <div className="grid gap-2.5 text-[13px]">
              <Result tone="orange" icon={<ShieldAlert size={16} />} title="chkdsk 发现并修好了错误" sub={`修在副本上，母盘还没动 · ${c.finished_at ? fmtTime(c.finished_at) : ""}`} log={c.log} />
              <div className="flex flex-wrap gap-2">
                <Button size="sm" variant="primary" disabled={busy || !!acting} onClick={() => setConfirm({ kind: "promote" })}>
                  用修好的副本替换母盘
                </Button>
                <Button size="sm" variant="ghost" loading={acting === "discard"} disabled={!!acting} onClick={() => act("discard", api.checkDiscard, "已丢弃副本")}>
                  不用，丢弃副本
                </Button>
              </div>
            </div>
          ) : (
            <div className="grid gap-2.5 text-[13px]">
              {st === "clean" && <Result tone="green" icon={<ShieldCheck size={16} />} title="上次体检：没有发现问题" sub={c.finished_at ? fmtTime(c.finished_at) : ""} log={c.log} />}
              {st === "failed" && <Result tone="red" icon={<XCircle size={16} />} title="上次体检没完成" sub={c.note || c.verdict_text || ""} log={c.log} />}
              {(st === "discarded" || st === "promoted") && c.note && <Result tone={st === "promoted" ? "green" : "gray"} icon={<CheckCircle2 size={16} />} title={c.note} sub="" />}
              <div>
                <Button size="sm" variant="secondary" icon={<Stethoscope size={13} />} loading={acting === "start"} disabled={busy || !!acting} onClick={() => act("start", api.checkStart, "副本已准备好，下载体检脚本到玩家电脑上运行")}>
                  开始体检
                </Button>
              </div>
              <div className="text-[12px] text-label-2">建议每次大合并之后做一次；合并刚完成、大家还没开始玩时最合适。</div>
            </div>
          )}
        </Section>
      </div>

      <Modal
        open={!!confirm}
        onOpenChange={(v) => !v && setConfirm(null)}
        title={confirm?.kind === "rollback" ? "退回到合并之前？" : "用修好的副本替换母盘？"}
        width={500}
        footer={
          <>
            <Button variant="ghost" onClick={() => setConfirm(null)}>
              取消
            </Button>
            <Button
              variant="danger"
              loading={acting === "swap"}
              onClick={() =>
                confirm?.kind === "rollback"
                  ? act("swap", () => api.rollback(confirm.name), "已开始退回", true)
                  : act("swap", api.checkPromote, "已开始替换母盘", true)
              }
            >
              {confirm?.kind === "rollback" ? "退回" : "替换并重建玩家盘"}
            </Button>
          </>
        }
      >
        <div className="grid gap-2 text-[13px] leading-relaxed">
          {confirm?.kind === "rollback" ? (
            <p>母盘会回到 {confirm.at ? fmtTime(confirm.at) : "上次合并之前"} 的样子，所有玩家盘用它重建。</p>
          ) : (
            <p>母盘换成 chkdsk 修好的副本，所有玩家盘用它重建。</p>
          )}
          <p className="rounded-[12px] bg-[color-mix(in_srgb,var(--orange)_12%,transparent)] px-3 py-2">
            玩家盘会整块重建：<b>每个人在上次合并之后新下载、更新的游戏都会丢失</b>（存档一般在 C 盘或云端，不受影响）。所有玩家要先退出 Steam 并断开，过程中游戏盘会暂停几分钟。
          </p>
        </div>
      </Modal>
    </Card>
  );
}

function Section({ icon, title, sub, children }: { icon: ReactNode; title: string; sub: string; children: ReactNode }) {
  return (
    <div className="rounded-[18px] bg-fill p-4">
      <div className="mb-3 flex items-start gap-2.5">
        <span className="mt-0.5 text-accent-ink">{icon}</span>
        <div>
          <div className="text-[14px] font-semibold">{title}</div>
          <div className="text-[12px] text-label-2">{sub}</div>
        </div>
      </div>
      {children}
    </div>
  );
}

const toneCls = { green: "text-green", orange: "text-orange", red: "text-red", gray: "text-label-2" } as const;

function Result({ tone, icon, title, sub, log }: { tone: keyof typeof toneCls; icon: ReactNode; title: string; sub: string; log?: string }) {
  const [open, setOpen] = useState(false);
  return (
    <div className="rounded-[14px] bg-[var(--bg-card,transparent)]">
      <button className="flex w-full items-start gap-2 text-left" onClick={() => log && setOpen(!open)}>
        <span className={toneCls[tone] + " mt-0.5"}>{icon}</span>
        <span className="min-w-0 flex-1">
          <span className="block font-semibold">{title}</span>
          {sub && <span className="block text-[12px] text-label-2">{sub}</span>}
        </span>
        {log && (
          <motion.span animate={{ rotate: open ? 180 : 0 }} className="text-label-3">
            <ChevronDown size={15} />
          </motion.span>
        )}
      </button>
      <AnimatePresence initial={false}>
        {open && log && (
          <motion.pre initial={{ height: 0 }} animate={{ height: "auto" }} exit={{ height: 0 }} className="scroll mt-2 max-h-[220px] overflow-auto whitespace-pre-wrap rounded-[12px] bg-black/85 p-3 font-mono text-[11px] leading-relaxed text-[#d1d1d6]">
            {log}
          </motion.pre>
        )}
      </AnimatePresence>
    </div>
  );
}
