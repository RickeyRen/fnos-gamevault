import { humanError } from "../lib/errors";
import { X } from "lucide-react";
import { createContext, useCallback, useContext, type ReactNode } from "react";
import { GlassDialog, GlassDialogContent, GlassDialogDescription, GlassDialogTitle } from "../components/liquid-glass/glass-dialog";
import { GlassToaster, toast } from "../components/liquid-glass/glass-toast";

/* ---------- 弹窗：Liquid Glass 的 GlassDialog（整页变暗，玻璃面板升起） ---------- */
export function Modal({
  open,
  onOpenChange,
  title,
  description,
  children,
  footer,
  width = 520,
}: {
  open: boolean;
  onOpenChange: (v: boolean) => void;
  title: string;
  description?: ReactNode;
  children?: ReactNode;
  footer?: ReactNode;
  width?: number;
}) {
  return (
    <GlassDialog open={open} onOpenChange={(v: boolean) => onOpenChange(v)}>
      <GlassDialogContent className="flex max-h-[86vh] w-[calc(100vw-32px)] flex-col rounded-[30px] p-6" style={{ maxWidth: width }}>
        <div className="mb-4 flex items-start justify-between gap-4">
          <div className="min-w-0">
            <GlassDialogTitle className="text-[19px] font-bold tracking-[-0.02em]">{title}</GlassDialogTitle>
            {description ? (
              <GlassDialogDescription className="mt-1 text-[13px] text-label-2">{description}</GlassDialogDescription>
            ) : (
              <GlassDialogDescription className="sr-only">{title}</GlassDialogDescription>
            )}
          </div>
          <button
            type="button"
            onClick={() => onOpenChange(false)}
            className="grid h-8 w-8 shrink-0 place-items-center rounded-full bg-fill text-label-2 hover:text-label"
            aria-label="关闭"
          >
            <X size={16} />
          </button>
        </div>
        <div className="scroll -mx-1 min-h-0 flex-1 overflow-x-hidden px-1">{children}</div>
        {footer && <div className="mt-5 flex flex-wrap justify-end gap-2">{footer}</div>}
      </GlassDialogContent>
    </GlassDialog>
  );
}

/* ---------- 通知：Liquid Glass 的 GlassToaster ---------- */
const ToastCtx = createContext<(text: string, err?: boolean) => void>(() => {});
export const useToast = () => useContext(ToastCtx);

export function ToastProvider({ children }: { children: ReactNode }) {
  const push = useCallback((text: string, err = false) => {
    // 报错翻译成白话并附下一步；报错多留一会儿（要看完、要照着做）
    if (err) {
      const h = humanError(text);
      toast.error(h.text, { description: h.hint, duration: 9000 });
    } else {
      toast.success(text, { duration: 4200 });
    }
  }, []);
  return (
    <ToastCtx.Provider value={push}>
      {children}
      <GlassToaster side="top" align="center" aria-label="通知" title="通知" labels={{ less: "收起", clear: "清除" }} />
    </ToastCtx.Provider>
  );
}
