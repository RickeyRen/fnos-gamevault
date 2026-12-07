/** 把报错翻译成用户能看懂的话，并尽量给出下一步。
 *  后端大多数报错已经是中文；这里主要兜住网络错误、HTTP 状态码和 Linux 命令原样吐出来的英文。 */
export interface HumanError {
  text: string;
  hint?: string;
}

const RULES: { re: RegExp; text?: string; hint: string }[] = [
  { re: /failed to fetch|networkerror|load failed|network request failed/i, text: "连不上 NAS", hint: "检查 NAS 是否开机、电脑和 NAS 是否在同一个网络，然后刷新页面" },
  { re: /^HTTP 50[234]\b/, text: "GameVault 暂时没响应", hint: "可能正在重启或更新，等十几秒再刷新页面" },
  { re: /^HTTP 500\b/, text: "NAS 上出了点问题", hint: "稍后再试；一直这样的话，打开「专业模式」到「日志」页看具体原因" },
  { re: /^HTTP 40[13]\b/, text: "登录已过期", hint: "刷新页面重新登录" },
  { re: /^HTTP 404\b/, text: "找不到这个功能", hint: "页面可能是旧版本，刷新一下（Ctrl+F5）" },
  { re: /device or resource busy|target is busy|\bin use\b|EBUSY/i, hint: "这块盘正在被使用：先让玩家退出游戏并关机，或等合并 / 扫描结束后再试" },
  { re: /no space left|insufficient free space|not enough space|ENOSPC/i, hint: "存储空间不够了：清理不玩的游戏后再试" },
  { re: /timed? ?out|超时/i, hint: "NAS 可能比较忙，稍等一会儿再试" },
  { re: /permission denied|operation not permitted|EACCES|EPERM/i, hint: "权限不足：如果是读取文件夹，请在飞牛应用中心给 GameVault 授权该文件夹；其他情况请在应用中心重启或重装 GameVault" },
  { re: /read-only file system|EROFS/i, hint: "存储变成只读了，通常是空间写满或硬盘出错：到「总览」看提醒" },
  { re: /input\/output error|EIO/i, hint: "读写硬盘出错，可能有硬盘出问题了：打开「专业模式」看「硬盘」页" },
];

export function humanError(raw: unknown): HumanError {
  const msg = String((raw as Error)?.message ?? raw ?? "").trim() || "操作失败";
  // 后端（friendly_errors.py）已经把系统英文报错翻成「中文说明（原文：…）」，不用再补一句
  if (msg.includes("原文：")) return { text: msg };
  for (const r of RULES) {
    if (r.re.test(msg)) {
      // 原文是中文且有意义时保留原文，只补一句下一步；纯英文 / 状态码直接换成中文说法
      const keep = /[一-龥]/.test(msg) && !r.text;
      return { text: keep ? msg : r.text ?? `操作失败（${msg.slice(0, 120)}）`, hint: r.hint };
    }
  }
  return { text: msg };
}
