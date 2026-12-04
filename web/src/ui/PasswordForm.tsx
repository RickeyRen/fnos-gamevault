import { Check, KeyRound } from "lucide-react";
import { useState } from "react";
import { api, session } from "../lib/api";
import { useToast } from "./overlay";
import { Button, Field, inputCls } from "./core";

/**
 * 设置 / 修改管理密码。
 * 从飞牛桌面打开（网关，飞牛已确认是管理员）时不用填当前密码；用 IP 直接打开时要填。
 */
export function PasswordForm({ onDone }: { onDone?: () => void }) {
  const toast = useToast();
  const admin = session.gateway;
  const [isSet, setIsSet] = useState(session.passwordSet);
  const [old, setOld] = useState("");
  const [nw, setNw] = useState("");
  const [nw2, setNw2] = useState("");
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const [ok, setOk] = useState(false);
  const needOld = !admin && isSet;

  const submit = async () => {
    setErr("");
    if (nw.length < 8) return setErr("新密码至少 8 位");
    if (nw !== nw2) return setErr("两次输入的新密码不一样");
    setBusy(true);
    try {
      await api.changePassword(needOld ? old : "", nw);
      session.passwordSet = true;
      setIsSet(true);
      setOk(true);
      setOld("");
      setNw("");
      setNw2("");
      toast(isSet ? "管理密码已修改" : "管理密码已设置");
      onDone?.();
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="grid gap-3">
      <div className="text-[12.5px] leading-relaxed text-label-2">
        {admin ? (
          <>
            你现在是从飞牛桌面打开的，飞牛已经确认你是管理员，{isSet ? "改密码不用填当前密码" : "直接设一个就行"}。
            这个密码只在用浏览器直接访问 <b className="text-label">http://NAS 的 IP:18868</b> 时需要（比如在手机、别的电脑上，或飞牛桌面打不开时）。
          </>
        ) : (
          <>修改后其他浏览器需要重新登录。忘记密码：从飞牛桌面打开 GameVault 可以直接重设，或在飞牛「应用中心 → GameVault → 设置」里重置。</>
        )}
      </div>
      {needOld && (
        <Field label="当前密码">
          <input className={inputCls} type="password" autoComplete="current-password" value={old} onChange={(e) => setOld(e.target.value)} />
        </Field>
      )}
      <div className="grid gap-3 @psm:grid-cols-2">
        <Field label={isSet ? "新密码（至少 8 位）" : "管理密码（至少 8 位）"}>
          <input className={inputCls} type="password" autoComplete="new-password" value={nw} onChange={(e) => setNw(e.target.value)} />
        </Field>
        <Field label="再输一次">
          <input className={inputCls} type="password" autoComplete="new-password" value={nw2} onChange={(e) => setNw2(e.target.value)} onKeyDown={(e) => e.key === "Enter" && submit()} />
        </Field>
      </div>
      {err && <div className="text-[12.5px] text-red">{err}</div>}
      <div className="flex items-center gap-3">
        <Button variant="primary" icon={<KeyRound size={15} />} loading={busy} disabled={(needOld && !old) || !nw || !nw2} onClick={submit}>
          {isSet ? "修改密码" : "设置密码"}
        </Button>
        {ok && (
          <span className="inline-flex items-center gap-1 text-[12.5px] text-green">
            <Check size={14} /> 已保存
          </span>
        )}
      </div>
    </div>
  );
}
