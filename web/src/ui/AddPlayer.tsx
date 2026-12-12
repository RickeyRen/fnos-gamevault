import { AnimatePresence, motion } from "motion/react";
import { AlertTriangle, Check, CheckCircle2, Download, Gamepad2, Monitor, MousePointerClick, Network, Send, UserPlus } from "lucide-react";
import { useEffect, useState, type ReactNode } from "react";
import { api } from "../lib/api";
import { cn } from "../lib/format";
import { pagePortal, playerId, targetOf } from "../lib/setup";
import { useData } from "../lib/store";
import type { Overview, SystemInfo, Volume } from "../lib/types";
import { Badge, Button, Crumbs, Field, LiveDot, Input, spring } from "./core";
import { Modal } from "./overlay";

const volFull = (v: Volume) => v.full_name || v.name;

/** 一个玩家（一块游戏盘）的连接进度：直接从概览数据算，弹窗开着时会每 3 秒刷新 */
function progress(o: Overview, volId: string) {
  const vol = o.storage.volumes.find((v) => v.id === volId);
  const exp = o.iscsi.exports.find((e) => e.volume_id === volId);
  const t = vol && targetOf(vol, o.iscsi.targets);
  const clients = (t?.active_clients ?? []).filter((c) => c.initiator_iqn && c.initiator_iqn !== "demo-mode");
  return { vol, paired: !!exp && exp.initiators.length > 0, online: clients.length > 0, ip: clients[0]?.client_ip ?? "" };
}

const sameNet = (a: string, b: string) => a.split(".").slice(0, 3).join(".") === b.split(".").slice(0, 3).join(".");

/**
 * 添加玩家（或继续连接一个还没连上的玩家）：起名建盘 → 选网口下载连接脚本 → 等那台电脑配对、连上 → Steam 里添加。
 * volumeId 传了就跳过建盘，直接从第 2 步开始。
 */
export function AddPlayerModal({ open, onClose, volumeId, onCreated }: { open: boolean; onClose: () => void; volumeId?: string; onCreated?: () => void }) {
  const { overview: o, refresh } = useData();
  const [step, setStep] = useState(0);
  const [name, setName] = useState("");
  const [volId, setVolId] = useState("");
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const [sys, setSys] = useState<SystemInfo | null>(null);
  const [portal, setPortal] = useState("");
  const [downloaded, setDownloaded] = useState(false);

  // 每次打开都从头来（或从指定玩家的第 2 步开始）
  useEffect(() => {
    if (!open) return;
    setStep(volumeId ? 1 : 0);
    setVolId(volumeId ?? "");
    setName("");
    setErr("");
    setPortal("");
    setDownloaded(false);
    if (!sys) api.system().then(setSys).catch(() => {});
  }, [open, volumeId]); // eslint-disable-line react-hooks/exhaustive-deps

  // 等待配对时加快刷新
  useEffect(() => {
    if (!open || step < 1) return;
    const t = setInterval(() => refresh(), 3000);
    return () => clearInterval(t);
  }, [open, step, refresh]);

  if (!o) return null;
  const bases = o.storage.volumes.filter((v) => v.role === "base");
  const base = bases[0];
  const baseBusy = !!(base && targetOf(base, o.iscsi.targets)?.active_clients.length);
  const prog = volId ? progress(o, volId) : null;
  const who = prog?.vol ? prog.vol.owner || prog.vol.display_name || prog.vol.name : name.trim();

  // 网口：优先浏览器正在用的地址；标出已经被哪台电脑占着（比如只有一台电脑能到的直连口）
  const ips = [...(sys?.nas_ips ?? [])].sort((a, b) => b.speed_mbps - a.speed_mbps);
  const here = pagePortal();
  const users = (ip: string) =>
    o.iscsi.targets.flatMap((t) =>
      t.active_clients
        .filter((c) => c.local_ip === ip || (!c.local_ip && c.client_ip && sameNet(c.client_ip, ip)))
        .map((c) => {
          const v = o.storage.volumes.find((x) => targetOf(x, o.iscsi.targets) === t);
          return v ? v.owner || v.display_name || v.name : c.client_ip;
        }),
    );
  const defIp = (ips.find((x) => x.ip === here) ?? ips.find((x) => users(x.ip).length !== 1) ?? ips[0])?.ip ?? "";
  const p = portal || defIp;
  const url = volId && p ? api.clientScriptUrl({ volume_id: volId, portal: p, mcs: 1 }) : "";

  const create = async () => {
    if (!base || !name.trim()) return;
    setBusy(true);
    setErr("");
    try {
      const id = playerId(name, o.storage.volumes.map((v) => v.name));
      const r = (await api.createClone({ engine: base.engine, base_full_name: volFull(base), player_name: id, display_name: name.trim() })) as { ok?: boolean; error?: string; volume_id?: string };
      if (r.ok === false || !r.volume_id) throw new Error(r.error || "建盘失败");
      await refresh();
      setVolId(r.volume_id);
      setStep(1);
      onCreated?.();
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const done = prog?.online;
  const footer =
    step === 0 ? (
      <>
        <Button onClick={onClose}>取消</Button>
        <Button variant="primary" icon={<UserPlus size={15} />} loading={busy} disabled={!name.trim() || !base || baseBusy} onClick={create}>
          建好游戏盘，下一步
        </Button>
      </>
    ) : step === 1 ? (
      <>
        <Button onClick={onClose}>稍后再说</Button>
        <Button variant="primary" disabled={!downloaded && !prog?.paired} onClick={() => setStep(2)}>
          {prog?.paired ? "下一步" : "脚本发过去了，下一步"}
        </Button>
      </>
    ) : (
      <>
        {!done && <Button onClick={() => setStep(1)}>上一步</Button>}
        <Button variant={done ? "primary" : "secondary"} onClick={onClose}>
          {done ? "完成" : "先关掉，稍后回来看"}
        </Button>
      </>
    );

  return (
    <Modal open={open} onOpenChange={(v) => !v && onClose()} title={step === 0 ? "添加玩家" : `连接${who ? `「${who}」` : ""}的电脑`} width={600} footer={footer}>
      <Steps step={step} />
      <AnimatePresence mode="wait">
        <motion.div key={step} initial={{ opacity: 0, x: 12 }} animate={{ opacity: 1, x: 0, transition: spring }} exit={{ opacity: 0, x: -12, transition: { duration: 0.12 } }} className="grid gap-3.5 text-[13px] leading-relaxed">
          {step === 0 && (
            <>
              {!base ? (
                <Note tone="orange">还没有母盘。先到「开始使用」建好母盘、装好游戏，再来添加玩家。</Note>
              ) : baseBusy ? (
                <Note tone="orange">母盘现在还连着一台电脑。先在那台电脑上把母盘断开（没写进去的数据会丢），再给玩家建游戏盘。</Note>
              ) : null}
              <Field label="玩家名字" hint="中文也行，会显示在 Windows 的盘名上">
                <Input autoFocus value={name} maxLength={24} placeholder="比如：小明、客厅电脑" onChange={(e) => setName(e.target.value)} onKeyDown={(e) => e.key === "Enter" && create()} />
              </Field>
              <div className="flex items-center gap-2.5 text-[12.5px] text-label-2">
                <Monitor size={15} className="shrink-0" /> 一台电脑一块盘，母盘里的游戏一开始就都有
              </div>
              {err && <Note tone="red">{err}</Note>}
            </>
          )}

          {step === 1 && (
            <>
              <Field label="新电脑通过哪个地址连 NAS">
                <div className="grid gap-1.5">
                  {ips.length === 0 && <div className="text-label-2">正在读取 NAS 的网口…</div>}
                  {ips.map((x) => {
                    const u = users(x.ip);
                    return (
                      <button key={x.ip} type="button" onClick={() => setPortal(x.ip)} className={cn("flex items-center gap-3 rounded-[13px] border px-3 py-2.5 text-left transition", p === x.ip ? "border-accent bg-[color-mix(in_srgb,var(--accent)_9%,transparent)]" : "border-sep hover:bg-fill")}>
                        <Network size={16} className={p === x.ip ? "text-accent" : "text-label-2"} />
                        <span className="min-w-0 flex-1">
                          <span className="font-semibold tnum">{x.ip}</span>
                          <span className="ml-2 text-[12px] text-label-2">
                            {x.iface}
                            {x.speed_mbps ? ` · ${x.speed_mbps >= 1000 ? x.speed_mbps / 1000 + "G" : x.speed_mbps + "M"}` : ""}
                          </span>
                          {u.length > 0 && <span className="block text-[11.5px] text-label-2">正在被 {[...new Set(u)].join("、")} 的电脑使用</span>}
                        </span>
                        {x.ip === here && <Badge t="blue">你现在用的地址</Badge>}
                        {p === x.ip && <Check size={16} className="text-accent" />}
                      </button>
                    );
                  })}
                </div>
              </Field>

              <div className="flex flex-wrap items-center gap-3 rounded-[16px] bg-fill px-4 py-3.5">
                <Download size={20} className="text-accent" />
                <div className="min-w-[11rem] flex-1">
                  <div className="font-semibold">下载「{who}」的连接脚本</div>
                  <div className="text-[12px] text-label-2">第一台运行它的电脑成为主人 · 7 天内有效</div>
                </div>
                <a href={url || undefined} download onClick={() => setDownloaded(true)}>
                  <Button variant="primary" icon={<Download size={15} />} disabled={!url}>
                    {downloaded ? "重新下载" : "下载"}
                  </Button>
                </a>
              </div>

              <Field label="然后在那台电脑上">
                <ol className="grid gap-2">
                  {[
                    { icon: <Send size={16} />, t: "发过去", s: "微信、U 盘都行" },
                    { icon: <MousePointerClick size={16} />, t: "双击运行", s: "被拦时点「更多信息 → 仍要运行」，再点「是」" },
                    { icon: <CheckCircle2 size={16} />, t: "看到绿色「已连接」", s: "「此电脑」里多出一块 Steam-… 盘" },
                  ].map((x, i) => (
                    <li key={i} className="flex items-start gap-2.5">
                      <span className="mt-[1px] shrink-0 text-accent">{x.icon}</span>
                      <span>
                        <b>{x.t}</b>
                        <span className="ml-2 text-[12px] text-label-2">{x.s}</span>
                      </span>
                    </li>
                  ))}
                </ol>
              </Field>
            </>
          )}

          {step === 2 && prog && (
            <>
              <div className="grid gap-2 rounded-[16px] bg-fill px-4 py-3.5">
                <Status ok={!!prog.vol} label="游戏盘已建好" />
                <Status ok={prog.paired} wait={!prog.paired} label={prog.paired ? "那台电脑已配对" : "等那台电脑运行连接脚本…"} />
                <Status ok={prog.online} wait={prog.paired && !prog.online} label={prog.online ? `游戏盘已连上（${prog.ip}）` : "游戏盘连上"} />
              </div>
              {done ? (
                <div className="grid gap-2">
                  <div className="flex items-center gap-2 font-semibold">
                    <Gamepad2 size={16} className="text-green" /> 最后一步：在那台电脑的 Steam 里添加这块盘
                  </div>
                  <Crumbs items={["Steam", "设置", "存储空间", "添加驱动器", "Steam-… 盘"]} />
                  <div className="text-[12px] text-label-2">母盘里的游戏会直接显示为已安装</div>
                </div>
              ) : (
                <div className="grid gap-1.5 text-[12.5px] text-label-2">
                  <div className="flex items-center gap-2">
                    <Monitor size={14} /> 会自动刷新；可以先关掉，以后在总览点「继续连接」回来
                  </div>
                  <div>脚本报错？回上一步换个地址重新下载</div>
                </div>
              )}
            </>
          )}
        </motion.div>
      </AnimatePresence>
    </Modal>
  );
}

function Steps({ step }: { step: number }) {
  const items = ["起名建盘", "下载连接脚本", "等电脑连上"];
  return (
    <div className="mb-4 flex items-center gap-2 text-[12px]">
      {items.map((x, i) => (
        <div key={x} className={cn("flex items-center gap-2", i < items.length - 1 && "flex-1")}>
          <span className={cn("grid h-6 w-6 shrink-0 place-items-center rounded-full text-[11.5px] font-bold", i < step ? "bg-[color-mix(in_srgb,var(--green)_16%,transparent)] text-green" : i === step ? "border-2 border-accent text-accent" : "bg-fill text-label-2")}>{i < step ? <Check size={13} /> : i + 1}</span>
          {/* 手机宽度三段字放不下：只显示当前这一步的名字 */}
          <span className={cn("whitespace-nowrap", i === step ? "font-semibold text-label" : "hidden text-label-2 sm:inline")}>{x}</span>
          {i < items.length - 1 && <span className="h-px flex-1 bg-sep" />}
        </div>
      ))}
    </div>
  );
}

function Status({ ok, wait, label }: { ok: boolean; wait?: boolean; label: string }) {
  return (
    <div className="flex items-center gap-2.5">
      {ok ? (
        <span className="grid h-5 w-5 place-items-center rounded-full bg-[color-mix(in_srgb,var(--green)_16%,transparent)] text-green">
          <Check size={13} strokeWidth={3} />
        </span>
      ) : wait ? (
        <span className="grid h-5 w-5 place-items-center">
          <LiveDot on color="var(--orange)" />
        </span>
      ) : (
        <span className="h-5 w-5 rounded-full border border-sep" />
      )}
      <span className={ok ? "" : "text-label-2"}>{label}</span>
    </div>
  );
}

function Note({ tone, children }: { tone: "orange" | "red"; children: ReactNode }) {
  return (
    <div className={cn("flex items-start gap-2 rounded-[13px] px-3.5 py-2.5 text-[12.5px]", tone === "red" ? "bg-[color-mix(in_srgb,var(--red)_11%,transparent)]" : "bg-[color-mix(in_srgb,var(--orange)_12%,transparent)]")}>
      <AlertTriangle size={15} className={cn("mt-0.5 shrink-0", tone === "red" ? "text-red" : "text-orange")} />
      <span>{children}</span>
    </div>
  );
}
