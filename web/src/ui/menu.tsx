import { MoreHorizontal } from "lucide-react";
import type { ReactNode } from "react";
import {
  GlassDropdownMenu,
  GlassDropdownMenuContent,
  GlassDropdownMenuItem,
  GlassDropdownMenuSeparator,
  GlassDropdownMenuTrigger,
} from "../components/liquid-glass/glass-dropdown-menu";

export interface MenuItem {
  key: string;
  label: string;
  icon?: ReactNode;
  onSelect: () => void;
  danger?: boolean;
  /** 菜单里在它前面画一条分隔线（把危险操作和日常操作分开） */
  separate?: boolean;
}

/** 「⋯ 更多」菜单（库的 GlassDropdownMenu）：不常用、有风险的操作收在这里，行内只留最常用的一两个按钮。 */
export function MoreMenu({ items, label = "更多操作" }: { items: MenuItem[]; label?: string }) {
  if (!items.length) return null;
  return (
    <GlassDropdownMenu>
      <GlassDropdownMenuTrigger aria-label={label} title={label} className="flat-trigger !size-9 !px-0 !border-transparent !bg-fill hover:!bg-fill-2">
        <MoreHorizontal size={16} />
      </GlassDropdownMenuTrigger>
      <GlassDropdownMenuContent align="end" className="min-w-[220px]">
        {items.map((it) => [
          it.separate ? <GlassDropdownMenuSeparator key={it.key + "-sep"} /> : null,
          <GlassDropdownMenuItem key={it.key} destructive={it.danger} onSelect={it.onSelect}>
            {it.icon}
            {it.label}
          </GlassDropdownMenuItem>,
        ])}
      </GlassDropdownMenuContent>
    </GlassDropdownMenu>
  );
}
