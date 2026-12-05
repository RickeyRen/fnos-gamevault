import * as Dialog from "@radix-ui/react-dialog";
import { humanError } from "../lib/errors";
import { AnimatePresence, motion } from "motion/react";
import { CheckCircle2, AlertTriangle, X } from "lucide-react";
import { createContext, useCallback, useContext, useState, type ReactNode } from "react";
import { spring } from "./core";
import { cn } from "../lib/format";

/* ---------- 弹窗：玻璃面板 + 弹簧缩放 ---------- */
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
    <Dialog.Root open={open} onOpenChange={onOpenChange}>
      <AnimatePresence>
        {open && (
          <Dialog.Portal forceMount>
            <Dialog.Overlay asChild forceMount>
              <motion.div
                className="fixed inset-0 z-40 bg-black/25 backdrop-blur-[2px] dark:bg-black/55"
                initial={{ opacity: 0 }}
                animate={{ opacity: 1 }}
                exit={{ opacity: 0 }}
              />
            </Dialog.Overlay>
            <Dialog.Content asChild forceMount>
              <motion.div
                className="glass-strong fixed top-1/2 left-1/2 z-50 flex max-h-[86vh] w-[calc(100vw-32px)] flex-col rounded-[28px] p-6"
                style={{ maxWidth: width, x: "-50%", y: "-50%" }}
                initial={{ opacity: 0, scale: 0.92, filter: "blur(8px)" }}
                animate={{ opacity: 1, scale: 1, filter: "blur(0px)", transition: spring }}
                exit={{ opacity: 0, scale: 0.96, filter: "blur(6px)", transition: { duration: 0.16 } }}
              >
                <div className="mb-4 flex items-start justify-between gap-4">
                  <div>
                    <Dialog.Title className="text-[19px] font-bold tracking-[-0.02em]">{title}</Dialog.Title>
                    {description ? (
                      <Dialog.Description className="mt-1 text-[13px] text-label-2">{description}</Dialog.Description>
                    ) : (
                      <Dialog.Description className="sr-only">{title}</Dialog.Description>
                    )}
                  </div>
                  <Dialog.Close className="grid h-8 w-8 place-items-center rounded-full bg-fill text-label-2 hover:text-label" aria-label="关闭">
                    <X size={16} />
                  </Dialog.Close>
                </div>
                <div className="scroll -mx-1 min-h-0 flex-1 overflow-x-hidden px-1">{children}</div>
                {footer && <div className="mt-5 flex justify-end gap-2">{footer}</div>}
              </motion.div>
            </Dialog.Content>
          </Dialog.Portal>
        )}
      </AnimatePresence>
    </Dialog.Root>
  );
}

/* ---------- 通知 Toast ---------- */
type ToastItem = { id: number; text: string; hint?: string; err?: boolean };
const ToastCtx = createContext<(text: string, err?: boolean) => void>(() => {});
export const useToast = () => useContext(ToastCtx);

export function ToastProvider({ children }: { children: ReactNode }) {
  const [items, setItems] = useState<ToastItem[]>([]);
  const push = useCallback((text: string, err = false) => {
    const id = Date.now() + Math.random();
    // 报错翻译成白话并附下一步；报错多留一会儿（要看完、要照着做），点一下可关掉
    const h = err ? humanError(text) : { text, hint: undefined };
    setItems((s) => [...s, { id, text: h.text, hint: h.hint, err }]);
    setTimeout(() => setItems((s) => s.filter((t) => t.id !== id)), err ? 9000 : 4200);
  }, []);
  const close = (id: number) => setItems((s) => s.filter((t) => t.id !== id));
  return (
    <ToastCtx.Provider value={push}>
      {children}
      <div className="pointer-events-none fixed top-4 left-1/2 z-[60] flex -translate-x-1/2 flex-col items-center gap-2" aria-live="polite">
        <AnimatePresence>
          {items.map((t) => (
            <motion.div
              key={t.id}
              layout
              initial={{ opacity: 0, y: -24, scale: 0.9 }}
              animate={{ opacity: 1, y: 0, scale: 1, transition: spring }}
              exit={{ opacity: 0, y: -12, scale: 0.95, transition: { duration: 0.18 } }}
              onClick={() => t.err && close(t.id)}
              title={t.err ? "点一下关闭" : undefined}
              className={cn(
                "glass-strong pointer-events-auto flex max-w-[min(560px,92vw)] gap-2 px-4 py-2.5 text-[13px] font-medium",
                t.err ? "cursor-pointer items-start rounded-[18px]" : "items-center rounded-full",
              )}
            >
              {t.err ? <AlertTriangle size={16} className="mt-0.5 shrink-0 text-red" /> : <CheckCircle2 size={16} className="shrink-0 text-green" />}
              <span className="min-w-0">
                <span className="block break-words">{t.text}</span>
                {t.hint && <span className="mt-0.5 block text-[12px] font-normal text-label-2">{t.hint}</span>}
              </span>
            </motion.div>
          ))}
        </AnimatePresence>
      </div>
    </ToastCtx.Provider>
  );
}
