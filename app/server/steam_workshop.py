"""Steam 创意工坊内容的合并。

创意工坊物品不随游戏的 buildid 变：玩家订阅 / 更新模组时只改
steamapps/workshop/content/<appid>/<物品 ID>/ 和 steamapps/workshop/appworkshop_<appid>.acf。
只同步 common/ 的话，别人从母盘拿到的游戏没有模组，Steam 还会把模组当成没装、重新下载。

合并规则（和一台电脑上多个 Steam 账号共用一个库时 Steam 自己的做法一致）：
- 物品按 ID 取并集；同一物品取 timeupdated 最新的那份，整个物品目录替换；
- appworkshop_<appid>.acf 里 WorkshopItemsInstalled / WorkshopItemDetails 同步合并，
  每个物品保留 subscribedby（谁订阅的），所以不会变成别人的订阅；
- 只处理母盘里已经有的游戏；母盘里没有的物品不删（只增不删）。
"""

import os
import re
from typing import Any, Dict, List, Optional, Tuple

_TOKEN = re.compile(r'"((?:[^"\\]|\\.)*)"|([{}])')


def parse_vdf(text: str) -> Dict[str, Any]:
    """解析 Steam 的文本 KeyValues（.acf / .vdf）。值是字符串或嵌套 dict，保持原顺序。"""
    root: Dict[str, Any] = {}
    stack: List[Dict[str, Any]] = [root]
    key: Optional[str] = None
    for m in _TOKEN.finditer(re.sub(r"(?m)^\s*//.*$", "", text)):
        s, brace = m.group(1), m.group(2)
        if brace == "{":
            child: Dict[str, Any] = {}
            stack[-1][key if key is not None else ""] = child
            stack.append(child)
            key = None
        elif brace == "}":
            if len(stack) > 1:
                stack.pop()
            key = None
        elif key is None:
            key = s.replace('\\"', '"').replace("\\\\", "\\")
        else:
            stack[-1][key] = s.replace('\\"', '"').replace("\\\\", "\\")
            key = None
    return root


def dump_vdf(data: Dict[str, Any], depth: int = 0) -> str:
    """写回 Steam 的格式（制表符缩进，和 Steam 自己写的一样）。"""
    out = []
    pad = "\t" * depth
    esc = lambda s: str(s).replace("\\", "\\\\").replace('"', '\\"')  # noqa: E731
    for k, v in data.items():
        if isinstance(v, dict):
            out.append(f'{pad}"{esc(k)}"\n{pad}{{\n{dump_vdf(v, depth + 1)}{pad}}}\n')
        else:
            out.append(f'{pad}"{esc(k)}"\t\t"{esc(v)}"\n')
    return "".join(out)


def _num(v: Any) -> int:
    try:
        return int(str(v))
    except ValueError:
        return 0


def read_workshop(lib: str, appid: str) -> Optional[Dict[str, Any]]:
    path = os.path.join(lib, "steamapps", "workshop", f"appworkshop_{appid}.acf")
    if os.path.islink(path) or not os.path.isfile(path):
        return None
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            d = parse_vdf(f.read())
    except OSError:
        return None
    aw = d.get("AppWorkshop")
    return aw if isinstance(aw, dict) else None


def workshop_appids(lib: str) -> List[str]:
    d = os.path.join(lib, "steamapps", "workshop")
    try:
        names = os.listdir(d)
    except OSError:
        return []
    return sorted(m.group(1) for n in names if (m := re.fullmatch(r"appworkshop_(\d+)\.acf", n)))


def plan_items(base_aw: Optional[Dict[str, Any]], src_aw: Dict[str, Any]) -> List[str]:
    """源里比母盘新（或母盘没有）的物品 ID。"""
    have = (base_aw or {}).get("WorkshopItemsInstalled") or {}
    out = []
    for item, info in (src_aw.get("WorkshopItemsInstalled") or {}).items():
        if not item.isdigit() or not isinstance(info, dict):
            continue
        cur = have.get(item)
        if not isinstance(cur, dict) or _num(info.get("timeupdated")) > _num(cur.get("timeupdated")):
            out.append(item)
    return out


def merge_acf(base_aw: Optional[Dict[str, Any]], src_aw: Dict[str, Any], items: List[str]) -> Dict[str, Any]:
    """把 items 这些物品的记录从源并进母盘的 appworkshop 记录，返回新的 AppWorkshop 内容。"""
    out: Dict[str, Any] = dict(base_aw) if base_aw else {k: v for k, v in src_aw.items()
                                                         if k not in ("WorkshopItemsInstalled", "WorkshopItemDetails")}
    for sect in ("WorkshopItemsInstalled", "WorkshopItemDetails"):
        cur = dict(out.get(sect) or {})
        src = src_aw.get(sect) or {}
        for item in items:
            if isinstance(src.get(item), dict):
                cur[item] = src[item]
        out[sect] = cur
    inst = out.get("WorkshopItemsInstalled") or {}
    out["SizeOnDisk"] = str(sum(_num(v.get("size")) for v in inst.values() if isinstance(v, dict)))
    # 母盘这份要能直接用：不要让 Steam 以为还有没下完的
    out["NeedsUpdate"] = "0"
    out["NeedsDownload"] = "0"
    return out


def write_workshop(lib: str, appid: str, aw: Dict[str, Any]) -> None:
    d = os.path.join(lib, "steamapps", "workshop")
    os.makedirs(d, exist_ok=True)
    path = os.path.join(d, f"appworkshop_{appid}.acf")
    tmp = path + ".gvtmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(dump_vdf({"AppWorkshop": aw}))
    os.replace(tmp, path)


def item_dir(lib: str, appid: str, item: str) -> str:
    return os.path.join(lib, "steamapps", "workshop", "content", appid, item)


def summarize(items: List[Tuple[str, str, int]]) -> str:
    apps = {a for a, _, _ in items}
    total = sum(s for _, _, s in items)
    return f"{len(apps)} 款游戏的 {len(items)} 个创意工坊物品，约 {total / 1024**3:.1f} GB"
