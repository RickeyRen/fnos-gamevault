import { ChevronRight, Folder, FolderPlus, Gamepad2, HardDrive, Loader2, Undo2 } from "lucide-react";
import { useEffect, useState } from "react";
import { api } from "../lib/api";
import { cn } from "../lib/format";
import type { CustomGames, Library } from "../lib/types";
import { useAction } from "../lib/useAction";
import { Badge, Button } from "../ui/core";
import { Modal } from "../ui/overlay";

const PLATFORMS = ["WeGame", "Epic Games", "Battle.net", "EA App", "Ubisoft", "GOG", "Riot Games", "Xbox", "HoYoverse", "其他"];

type Dir = { name: string; platform: string; game: boolean };

/** 手动添加游戏：在一块盘上一层层点进文件夹，选中游戏所在的那个 */
export function AddGameDialog({ open, onClose, lib }: { open: boolean; onClose: () => void; lib: Library }) {
  const disks = lib.volumes.filter((v) => v.scan_status === "ok");
  const [vid, setVid] = useState("");
  const [path, setPath] = useState("/");
  const [dirs, setDirs] = useState<Dir[] | null>(null);
  const [err, setErr] = useState("");
  const [pick, setPick] = useState<Dir | null>(null);
  const [name, setName] = useState("");
  const [plat, setPlat] = useState("其他");
  const [custom, setCustom] = useState<CustomGames | null>(null);
  const { busy, run } = useAction();

  useEffect(() => {
    if (!open) return;
    setVid((v) => v || disks.find((d) => d.role !== "base")?.volume_id || disks[0]?.volume_id || "");
    api.customGames().then(setCustom).catch(() => setCustom(null));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);

  useEffect(() => {
    if (!open || !vid) return;
    setDirs(null);
    setErr("");
    setPick(null);
    api
      .browseVolume(vid, path)
      .then((r) => (r.ok ? setDirs(r.dirs) : setErr(r.error || "读不了这个文件夹")))
      .catch((e: Error) => setErr(e.message));
  }, [open, vid, path]);

  const crumbs = path.split("/").filter(Boolean);
  const choose = (d: Dir) => {
    setPick(d);
    setName(d.name);
    setPlat(d.platform || "其他");
  };
  const full = pick ? `${path.replace(/\/$/, "")}/${pick.name}` : "";
  const add = async () => {
    const r = await run("add-game", () => api.addCustomGame({ path: full, name: name.trim() || pick!.name, platform: plat }), "已添加，正在重新扫描");
    if (r) onClose();
  };

  return (
    <Modal open={open} onOpenChange={(v) => !v && onClose()} title="添加游戏" width={560}>
      <div className="grid gap-3 text-[13px]">
        {/* 选盘 */}
        <div className="flex flex-wrap gap-1.5">
          {disks.map((d) => (
            <button
              key={d.volume_id}
              onClick={() => {
                setVid(d.volume_id);
                setPath("/");
              }}
              className={cn(
                "flex items-center gap-1.5 rounded-full px-3 py-1.5 text-[12.5px] font-semibold transition",
                vid === d.volume_id ? "bg-[color-mix(in_srgb,var(--accent)_14%,transparent)] text-accent" : "bg-fill text-label-2 hover:text-label",
              )}
            >
              <HardDrive size={13} />
              {d.role === "base" ? "母盘" : d.owner || d.display_name || d.volume_name}
            </button>
          ))}
        </div>

        {/* 路径 */}
        <div className="flex flex-wrap items-center gap-0.5 text-[12.5px]">
          <button onClick={() => setPath("/")} className="rounded-[8px] px-1.5 py-0.5 font-semibold text-accent hover:bg-fill">盘根目录</button>
          {crumbs.map((c, i) => (
            <span key={i} className="flex items-center gap-0.5">
              <ChevronRight size={13} className="text-label-3" />
              <button onClick={() => setPath("/" + crumbs.slice(0, i + 1).join("/"))} className="max-w-[160px] truncate rounded-[8px] px-1.5 py-0.5 font-semibold text-accent hover:bg-fill">
                {c}
              </button>
            </span>
          ))}
        </div>

        {/* 文件夹列表 */}
        <div className="max-h-[300px] min-h-[160px] overflow-y-auto rounded-[16px] bg-fill p-1.5">
          {err ? (
            <div className="px-3 py-8 text-center text-label-2">{err}</div>
          ) : !dirs ? (
            <div className="flex items-center justify-center gap-2 py-10 text-label-2">
              <Loader2 size={15} className="animate-spin" /> 读取中
            </div>
          ) : dirs.length === 0 ? (
            <div className="px-3 py-8 text-center text-label-2">这里没有文件夹</div>
          ) : (
            dirs.map((d) => (
              <div
                key={d.name}
                className={cn("flex items-center gap-2.5 rounded-[12px] px-2.5 py-1.5", pick?.name === d.name && "bg-[color-mix(in_srgb,var(--accent)_12%,transparent)]")}
              >
                <button onClick={() => choose(d)} className="flex min-w-0 flex-1 items-center gap-2.5 text-left">
                  {d.game ? <Gamepad2 size={16} className="shrink-0 text-accent" /> : <Folder size={16} className="shrink-0 text-label-3" />}
                  <span className="truncate font-medium">{d.name}</span>
                  {d.platform && <Badge t="gray">{d.platform}</Badge>}
                </button>
                <button onClick={() => setPath(`${path.replace(/\/$/, "")}/${d.name}`)} className="grid h-7 w-7 shrink-0 place-items-center rounded-full text-label-2 hover:bg-fill-2" aria-label="打开">
                  <ChevronRight size={15} />
                </button>
              </div>
            ))
          )}
        </div>

        {/* 选中后：名字和平台 */}
        {pick && (
          <div className="grid gap-2.5 rounded-[16px] bg-fill p-3">
            <label className="flex items-center gap-2 rounded-[12px] bg-[var(--card)] px-3 py-2 ring-1 ring-sep focus-within:ring-2 focus-within:ring-accent">
              <Gamepad2 size={15} className="shrink-0 text-label-2" />
              <input value={name} onChange={(e) => setName(e.target.value)} placeholder="游戏名" maxLength={64} className="min-w-0 flex-1 bg-transparent text-[14px] outline-none pointer-coarse:text-[16px]" />
            </label>
            <div className="flex flex-wrap gap-1.5">
              {PLATFORMS.map((p) => (
                <button
                  key={p}
                  onClick={() => setPlat(p)}
                  className={cn("rounded-full px-2.5 py-1 text-[12px] font-semibold", plat === p ? "bg-[color-mix(in_srgb,var(--accent)_14%,transparent)] text-accent" : "bg-fill-2 text-label-2")}
                >
                  {p}
                </button>
              ))}
            </div>
            <Button variant="primary" icon={<FolderPlus size={15} />} loading={busy === "add-game"} onClick={add}>
              添加 {name.trim() || pick.name}
            </Button>
          </div>
        )}

        {/* 已手动添加 / 已隐藏 */}
        {custom && (custom.add.length > 0 || custom.hide.length > 0) && (
          <div className="grid gap-1.5">
            {custom.add.map((m) => (
              <Row key={m.path} label={m.name} sub={m.path} onUndo={() => run("rm-" + m.path, () => api.removeCustomGame(m.path), "已移除").then(() => api.customGames().then(setCustom))} undo="移除" />
            ))}
            {custom.hide.map((k) => (
              <Row key={k} label={k.split(":").slice(1).join(":")} sub="已隐藏" onUndo={() => run("unhide-" + k, () => api.hideGame(k, false), "已恢复").then(() => api.customGames().then(setCustom))} undo="恢复" />
            ))}
          </div>
        )}
      </div>
    </Modal>
  );
}

function Row({ label, sub, undo, onUndo }: { label: string; sub: string; undo: string; onUndo: () => void }) {
  return (
    <div className="flex items-center gap-2.5 rounded-[12px] bg-fill px-3 py-1.5 text-[12.5px]">
      <span className="min-w-0 flex-1 truncate">
        <b>{label}</b> <span className="text-label-2">{sub}</span>
      </span>
      <button onClick={onUndo} className="flex items-center gap-1 text-[12px] font-semibold text-accent">
        <Undo2 size={13} /> {undo}
      </button>
    </div>
  );
}
