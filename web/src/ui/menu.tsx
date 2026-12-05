import * as DM from "@radix-ui/react-dropdown-menu";
import { MoreHorizontal } from "lucide-react";
import type { ReactNode } from "react";
import { cn } from "../lib/format";

export interface MenuItem {
  key: string;
  label: string;
  icon?: ReactNode;
  onSelect: () => void;
  danger?: boolean;
  /** 菜单里在它前面画一条分隔线（把危险操作和日常操作分开） */
  separate?: boolean;
}

/** 「⋯ 更多」菜单：不常用、有风险的操作收在这里，行内只留最常用的一两个按钮。 */
export function MoreMenu({ items, label = "更多操作" }: { items: MenuItem[]; label?: string }) {
  if (!items.length) return null;
  return (
    <DM.Root modal={false}>
      <DM.Trigger asChild>
        <button aria-label={label} title={label} className="grid h-8 w-8 place-items-center rounded-full bg-fill text-label-2 transition-colors hover:text-label data-[state=open]:text-label">
          <MoreHorizontal size={16} />
        </button>
      </DM.Trigger>
      <DM.Portal>
        <DM.Content align="end" sideOffset={6} className="glass-strong z-50 min-w-[220px] rounded-[16px] p-1.5 shadow-[0_12px_40px_rgba(0,0,0,.22)]">
          {items.map((it) => (
            <div key={it.key}>
              {it.separate && <DM.Separator className="mx-2 my-1 h-px bg-sep" />}
              <DM.Item
                onSelect={it.onSelect}
                className={cn(
                  "flex cursor-pointer items-center gap-2.5 rounded-[10px] px-2.5 py-2 text-[13.5px] outline-none data-[highlighted]:bg-fill",
                  it.danger ? "text-red" : "text-label",
                )}
              >
                <span className={cn("grid w-4 place-items-center", it.danger ? "text-red" : "text-label-2")}>{it.icon}</span>
                {it.label}
              </DM.Item>
            </div>
          ))}
        </DM.Content>
      </DM.Portal>
    </DM.Root>
  );
}
