import { useState } from "react";
import { useData } from "./store";
import { useToast } from "../ui/overlay";
import type { ActionResult } from "./api";

/** 执行写操作：转圈 → toast 结果 → 刷新概览 */
export function useAction() {
  const toast = useToast();
  const { refresh } = useData();
  const [busy, setBusy] = useState<string | null>(null);
  const run = async (key: string, fn: () => Promise<ActionResult>, okText?: string) => {
    setBusy(key);
    try {
      const r = await fn();
      if (r.ok === false) throw new Error(r.error || "操作失败");
      toast(okText || r.message || "已完成");
      await refresh();
      return r;
    } catch (e) {
      toast((e as Error).message, true);
      return null;
    } finally {
      setBusy(null);
    }
  };
  return { busy, run };
}
