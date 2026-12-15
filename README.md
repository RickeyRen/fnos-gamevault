<div align="center">

<img src="ICON_256.PNG" width="96" alt="GameVault">

# GameVault

**一份游戏，全家共享 —— 飞牛 fnOS 上的共享游戏盘**

在 NAS 上装一次游戏，家里每台电脑各拿到一块「自己的」游戏盘，硬盘只占一份。

[![version](https://img.shields.io/badge/version-2.8.9-0a84ff)](manifest)
[![fnOS](https://img.shields.io/badge/飞牛-fnOS%201.2%2B-ff9f0a)](https://www.fnnas.com/)
[![license](https://img.shields.io/badge/license-MIT-30d158)](LICENSE)
[![python](https://img.shields.io/badge/后端-Python%20标准库-5e5ce6)](app/server)

[功能](#功能) · [原理](#它是怎么做到的) · [安装](#安装) · [上手](#三分钟上手) · [截图](#截图) · [常见问题](#常见问题) · [开发](#开发) · [English](#english)

<img src="docs/images/overview.webp" alt="GameVault 总览" width="100%">

</div>

## 为什么需要它

家里几台游戏电脑，每台都装一遍《使命召唤》《暗黑破坏神》……几百 GB 的游戏重复下载、重复占硬盘，更新还得每台各更一遍。

把游戏放 NAS 共享文件夹？Steam 不认网络路径，反作弊也不喜欢。GameVault 的做法是把 NAS 上的游戏盘通过 **iSCSI** 挂到 Windows，在电脑看来它就是一块本地硬盘：Steam、战网、米哈游启动器、反作弊都照常工作。

## 功能

- 🧙 **新手向导**：从准备存储空间到每个人连上自己的游戏盘，一步步带着做，全程网页点击，不用敲命令。
- 💿 **母盘 + 玩家游戏盘**：母盘装全家的游戏；每个玩家一块从母盘「秒级克隆」出来的盘，刚建好不占空间，只有自己新装、更新的游戏才额外占空间。
- 🔄 **夜里自动合并**：玩家各自装的新游戏、更新，所有人下线后自动并入母盘（Steam 按 `buildid` 取最新版，创意工坊模组按物品取最新），第二天大家都能玩，只占一份空间。
- 🛡️ **母盘不出错**：合并前自动体检每块盘、给母盘留还原点，出问题一键退回；「母盘体检」借一台玩家电脑对母盘副本跑 chkdsk，母盘本身不动。合并时自动去掉只属于某个 Steam 账号的组件，别人的 Steam 不会因此卡在「没有互联网连接」。
- 🔌 **一键连接 + 自动配对**：给玩家下载一个连接脚本，在 TA 的电脑上双击运行：自动连上游戏盘、固定盘符、开机自动连接，并把这块盘锁定给这台电脑（自动开启 CHAP）。
- 📚 **游戏库分析**：扫描每块盘里的 Steam、战网、米哈游、WeGame 等游戏，看哪些是共享的、哪些各自占了空间、合并后能省多少。
- 📈 **实时监控**：游戏盘读写、ZFS / bcache 缓存命中、网卡、CPU / 内存、硬盘 SMART，每秒刷新。
- 🤝 **和飞牛和平共处**：游戏盘放在飞牛的 ZFS 存储空间里但不挂载，文件管理里看不到；和飞牛自带的 iSCSI 共用内核，飞牛重启 iSCSI 服务后几秒内自动恢复玩家的盘。

## 它是怎么做到的

<img src="docs/images/how-it-works.svg" alt="原理示意图" width="100%">

- 母盘是一块精简分配的块设备（ZFS zvol 或 LVM 精简卷），里面是普通的 NTFS 分区。
- 玩家盘是母盘某个时刻的**写时复制克隆**：没改动的数据和母盘共用，改了哪里才存哪里。
- 每块盘通过 Linux 内核自带的 iSCSI（LIO）导出，只允许绑定的那台电脑连接。
- 合并时 GameVault 在 NAS 上把各玩家盘只读挂载，把新游戏同步进母盘，再用新母盘重建每个人的盘，并保持 Windows 的盘符不变。

两种存储都支持：

| | 飞牛 ZFS 存储空间（推荐） | 自建 md + bcache + LVM 精简池（进阶） |
|---|---|---|
| 怎么建 | 在飞牛「存储空间管理」里建，向导里直接选 | 按「系统」页的命令在终端里建 |
| 对飞牛的影响 | 无，游戏盘不挂载、看不到 | 飞牛里会多一个「未挂载」的空间，**不要去挂载或删除它** |
| 读缓存 | 飞牛「SSD 缓存加速」（ZFS L2ARC） | bcache：读过一次就留在 NVMe 上，接近本地 SSD |

验证过程和测试数据见 [docs/zfs-on-fnos.md](docs/zfs-on-fnos.md)。

## 安装

**要求**

- 飞牛 fnOS 1.2 及以上，x86_64 或 ARM（aarch64）。同一个安装包两种架构通用：后端只用 Python 标准库，没有架构相关的二进制。ARM 版在飞牛 ARM 1.2.1011 上验证过建母盘、iSCSI 导出、合并全流程；ARM 板子 CPU 普遍较弱，合并会比 x86 慢。
- 一个 ZFS 存储空间（建议专门给游戏用），或 LVM 精简池。
- 玩家电脑：Windows 10 / 11。建议千兆以上的**有线**网络，2.5G / 10G 体验接近本地 SSD。

**步骤**

1. 从 [Releases](../../releases) 下载 `gamevault.fpk`（已签名；上架飞牛应用中心前先在这里发预发布版）。
2. 飞牛「应用中心」→ 左下角「手动安装」→ 选择文件。
3. 安装向导里设置管理密码（至少 8 位）。忘记了：从飞牛桌面打开 GameVault，在「系统」页直接重设（飞牛已确认你是管理员，不用旧密码）；或在「应用中心 → GameVault → 设置」里重置。
4. 从飞牛桌面打开 GameVault（走飞牛统一网关，飞牛管理员直接进入，域名 / HTTPS / 远程访问都能用），或浏览器访问 `http://<NAS IP>:18868`（需要管理密码）。

## 三分钟上手

第一次打开会自动进入「开始使用」向导：

| 1 · 建母盘 | 2 · 装游戏 | 3 · 添加玩家 |
|:---:|:---:|:---:|
| <img src="docs/images/setup-base.webp" alt="建母盘"> | <img src="docs/images/setup-install.webp" alt="装游戏"> | <img src="docs/images/setup-players.webp" alt="添加玩家"> |
| 选存储空间和容量，点一下。母盘建好就已经格式化，Windows 连上就能用 | 在装游戏的电脑上运行母盘连接脚本，用 Steam 把游戏装进去，装完运行断开脚本。也可以跳过，让玩家各自装 | 填名字（可以是中文），下载 TA 的连接脚本发给 TA，在 TA 的电脑上双击运行 |

之后每个人照常用 Steam 玩、下载、更新。每天凌晨 4 点，所有人都下线时自动合并。

> **玩家电脑上第一次运行脚本**：Windows 可能弹出「Windows 已保护你的电脑」，点「更多信息 → 仍要运行」；再点管理员确认的「是」。之后在 Steam →「设置 → 存储空间 → 添加驱动器」选这块盘，游戏就都出来了。

## 截图

<table>
<tr>
<td width="50%"><img src="docs/images/volumes.webp" alt="游戏盘"><br><sub><b>游戏盘</b>：母盘、玩家盘、绑定的电脑和在线状态</sub></td>
<td width="50%"><img src="docs/images/library.webp" alt="游戏库"><br><sub><b>游戏库</b>：53 款游戏、6.36 TB，共享省下 4.40 TB</sub></td>
</tr>
<tr>
<td><img src="docs/images/merge.webp" alt="合并"><br><sub><b>合并</b>：下次会并入哪些游戏、定时合并、历史记录</sub></td>
<td><img src="docs/images/performance.webp" alt="性能"><br><sub><b>性能</b>：实时缓存命中格子、系统、网络和每块盘的读写</sub></td>
</tr>
<tr>
<td><img src="docs/images/overview-light.webp" alt="浅色模式"><br><sub>支持浅色 / 深色，跟随系统</sub></td>
<td align="center"><img src="docs/images/mobile-overview.webp" alt="手机" width="46%"><br><sub>手机上也能看</sub></td>
</tr>
</table>

<sub>截图来自真实 NAS，玩家名、IP、电脑名和硬盘序列号已换成示例值；向导三张图模拟的是刚安装时的状态。</sub>

<sub>截图使用真实运行数据，玩家名和 IP 已替换。</sub>

## 常见问题

<details>
<summary><b>反作弊游戏能玩吗？</b></summary>

能。在 Windows 看来这是一块本地硬盘（iSCSI 块设备），不是网络共享，Steam、EA、战网和各类反作弊都按本地盘对待。
</details>

<details>
<summary><b>两个人能同时玩同一个游戏吗？</b></summary>

能。每个人用的是自己的那块盘，互不影响；只是同一块盘同一时间只能给一台电脑用。
</details>

<details>
<summary><b>速度怎么样？</b></summary>

取决于网络和缓存。千兆网络上限约 110 MB/s，首次加载会慢一些；2.5G 约 280 MB/s；10G 及以上可以到 1 GB/s 以上。常玩的游戏会被 NVMe 缓存住，加载接近本地 SSD。
</details>

<details>
<summary><b>合并会不会把谁的存档弄丢？</b></summary>

合并只处理游戏本体（Steam 库里的游戏和启动器的游戏目录），存档一般在 `C:` 盘的「文档 / AppData」里，不在游戏盘上。合并前必须所有人都下线，复制出错时不会重建任何人的盘。
</details>

<details>
<summary><b>母盘坏了会不会连累所有人？</b></summary>

玩家盘都是从母盘克隆的，所以 GameVault 在三处把关：合并前检查每块盘的 NTFS，被 Windows 标记为需要检查磁盘的盘不参与合并；合并写母盘之前留一个还原点，合并后发现问题，可以在「母盘」页把母盘和所有玩家盘一起退回合并前；「母盘体检」在任意一台玩家电脑上对母盘的副本跑 Windows 的 chkdsk（Linux 上没有可靠的 NTFS 修复工具），副本被修过时由你决定要不要用它替换母盘。
</details>

<details>
<summary><b>Steam 显示「没有互联网连接」，游戏更新不了？</b></summary>

多半是合并时从别的玩家那里带过来了只属于 TA 账号的组件（比如 Dota 2 的低暴力版）。2.6.0 起合并会自动去掉这类组件；已经卡住的电脑，在「游戏盘」页的连接脚本窗口里下载「修复 Steam 下载」，在那台电脑上运行即可。
</details>

<details>
<summary><b>飞牛的「文件快照」要关吗？</b></summary>

建议给游戏单独一个存储空间并关掉它的快照计划。快照会把玩家改动过的旧数据一直留着，越用越占空间。GameVault 检测到时会在页面上提示。
</details>

<details>
<summary><b>GameVault 需要 root 权限吗？</b></summary>

网页服务以独立的包用户 `gamevault` 运行，不是 root。创建 / 克隆块设备、配置内核 iSCSI、挂载 NTFS 这几件事必须 root，服务会把它们交给一个很小的特权助手（`cmd/gv-priv`）逐条执行：助手只认白名单命令，只碰 GameVault 自己建的游戏盘。管理网页需要登录，所有写操作只接受本页面发出的请求，详见 [SECURITY.md](SECURITY.md)。

从备份目录导入游戏时，GameVault 需要读取那个文件夹：在飞牛「应用中心 → GameVault → 设置」里给它授权该文件夹（只读就够）。请只在可信局域网使用，不要把 18868 端口映射到公网。
</details>

## 开发

```
app/server/     Python 3 后端（只用标准库），飞牛上由 cmd/main 启动
app/server/static/  前端构建产物（由 web/ 构建生成，随包发布）
web/            前端：React + Vite + Tailwind
cmd/ wizard/ config/ manifest   飞牛应用包的生命周期脚本、安装向导、权限和元数据
ops/deploy-nas.sh   开发用：把改动热替换进已安装的应用
docs/           设计、验证记录和发布指南
```

```bash
# 前端开发（接口代理到 NAS 上已安装的 GameVault）
cd web && npm ci && GV_BACKEND=http://<NAS IP>:18868 npm run dev

# 构建前端到 app/server/static
cd web && npm run build

# 热部署到开发用 NAS（需要 SSH 免密登录和免密 sudo）
NAS=<用户>@<NAS IP> ops/deploy-nas.sh

# 在飞牛上打包
fnpack build --nosign   # 本地调试
fnpack build            # 正式发布（需要开发者证书，见下面的发布指南）
```

想把它（或你自己的应用）发布到飞牛应用中心，看 [docs/publishing.md](docs/publishing.md)。

欢迎提 Issue 和 PR。安全问题请按 [SECURITY.md](SECURITY.md) 私下报告。

## 许可证

[MIT](LICENSE)

---

## English

**GameVault** is an app for **fnOS** (飞牛 NAS) that lets a household share one copy of their PC games.

It keeps a **base disk** with the games installed and gives every player a copy-on-write **clone**, exported over iSCSI so Windows sees it as a local drive. Steam, launchers and anti-cheat all work as usual. Clones only use space for what each player changes. New or updated games are **merged back** into the base every night, so everyone gets them and they're stored only once.

Highlights:
- A first-run **setup wizard**: everything is done by clicking in the web UI.
- **One-click connection scripts** that auto-pair the PC and enable CHAP.
- A **game library** analyzer.
- **Live metrics**.
- **Coexistence** with fnOS's own ZFS storage spaces and iSCSI service.

GameVault's web service runs as an unprivileged package user (root-only storage operations go through a small whitelisted helper), and it speaks plain HTTP, so use it on a trusted LAN only. MIT licensed.
