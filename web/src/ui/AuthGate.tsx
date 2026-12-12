import { motion } from "motion/react";
import { LockKeyhole } from "lucide-react";
import { useCallback, useEffect, useState, type ReactNode } from "react";
import { AUTH_EVENT, api, session } from "../lib/api";
import { Button, Field, Input, spring } from "./core";
import { GlassCard } from "../components/liquid-glass";

type State = "loading" | "setup" | "login" | "ok" | "down";

/** 登录门：没设密码 → 设置；没登录 → 登录；会话过期（任一接口 401）→ 回到登录 */
export default function AuthGate({ children }: { children: ReactNode }) {
  const [state, setState] = useState<State>("loading");
  const check = useCallback(async () => {
    try {
      const s = await api.authStatus();
      session.gateway = !!s.gateway;
      session.passwordSet = s.password_set ?? s.configured;
      setState(!s.configured ? "setup" : s.authed ? "ok" : "login");
    } catch {
      setState("down");
    }
  }, []);
  useEffect(() => {
    check();
    const fn = () => setState((s) => (s === "ok" ? "login" : s));
    addEventListener(AUTH_EVENT, fn);
    return () => removeEventListener(AUTH_EVENT, fn);
  }, [check]);

  if (state === "ok") return <>{children}</>;
  if (state === "loading") return <div className="wash min-h-dvh" />;
  return <LoginCard mode={state} onDone={() => setState("ok")} retry={check} />;
}

function LoginCard({ mode, onDone, retry }: { mode: "setup" | "login" | "down"; onDone: () => void; retry: () => void }) {
  const [pw, setPw] = useState("");
  const [pw2, setPw2] = useState("");
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const setup = mode === "setup";
  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setErr("");
    if (setup && pw !== pw2) return setErr("两次输入的密码不一样");
    setBusy(true);
    try {
      await (setup ? api.authSetup(pw) : api.login(pw));
      // 刚设过 / 用密码登录过，说明密码已经有了：「开始使用」第 1 步不要再让人设一遍
      session.passwordSet = true;
      onDone();
    } catch (e2) {
      setErr((e2 as Error).message);
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="wash grid min-h-dvh place-items-center px-4">
      <motion.form
        onSubmit={submit}
        initial={{ opacity: 0, y: 16, scale: 0.98 }}
        animate={{ opacity: 1, y: 0, scale: 1 }}
        transition={spring}
        className="w-full max-w-[380px]"
      >
        <GlassCard tint={0.7} className="rounded-[28px] p-7">
        <div className="mb-5 flex items-center gap-3">
          <img src="./icon.svg" alt="" className="h-11 w-11 rounded-[11px] shadow-[0_4px_12px_rgba(10,132,255,.25)]" />
          <div>
            <div className="text-[19px] font-bold tracking-[-0.02em]">GameVault</div>
            <div className="text-[12.5px] text-label-2">{setup ? "首次使用：设置管理密码" : mode === "down" ? "连不上后端" : "请登录"}</div>
          </div>
        </div>
        {mode === "down" ? (
          <div className="grid gap-4 text-[13px] text-label-2">
            GameVault 服务没有响应，确认应用已在飞牛应用中心启动。
            <Button variant="primary" onClick={retry}>
              重试
            </Button>
          </div>
        ) : (
          <div className="grid gap-3.5">
            {setup && (
              <div className="rounded-[14px] bg-[color-mix(in_srgb,var(--orange)_12%,transparent)] px-3.5 py-2.5 text-[12.5px] leading-relaxed text-orange-ink">
                GameVault 能创建、重建和删除游戏盘。谁先打开这个页面谁就能设置密码，请现在就设一个。忘记密码可以在飞牛「应用中心 → GameVault → 设置」里重置。
              </div>
            )}
            <Field label={setup ? "管理密码（至少 8 位）" : "管理密码"}>
              <Input type="password" autoFocus autoComplete={setup ? "new-password" : "current-password"} value={pw} onChange={(e) => setPw(e.target.value)} />
            </Field>
            {setup && (
              <Field label="再输一次">
                <Input type="password" autoComplete="new-password" value={pw2} onChange={(e) => setPw2(e.target.value)} />
              </Field>
            )}
            {err && <div className="text-[12.5px] text-red">{err}</div>}
            <Button variant="primary" type="submit" loading={busy} disabled={!pw || (setup && pw.length < 8)} icon={<LockKeyhole size={15} />}>
              {setup ? "设置并进入" : "登录"}
            </Button>
          </div>
        )}
        </GlassCard>
      </motion.form>
    </div>
  );
}
