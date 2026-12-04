# 发布指南：GitHub Releases 与飞牛应用中心

这份文档说明怎么把 GameVault 发布出去。三条渠道可以同时走：

| 渠道 | 用户怎么装 | 需要审核 | 适合 |
|---|---|---|---|
| **GitHub Releases** | 下载 `.fpk`，飞牛「应用中心 → 手动安装」 | 否 | 每个版本都发，最快 |
| **飞牛应用中心（官方）** | 应用中心里搜索、一键安装、自动更新 | 是 | 面向所有飞牛用户 |
| **第三方应用源（FnDepot）** | 应用中心「外部应用源」添加仓库地址 | 否 | 不想等审核、又想要自动更新 |

> 本文的官方流程整理自 [飞牛开发者文档](https://developer.fnnas.com/)（2026 年 12 月）。官方规则以开发者中心为准，如有变化请提 PR 更新这里。

---

## 0. 每次发版前

1. 改 `manifest` 的 `version`（语义化版本，如 `2.4.1`）和 `changelog`。后端的版本号直接读 manifest，不用改代码。
2. 构建前端：`cd web && npm ci && npm run build`（产物在 `app/server/static/`，要一起提交）。
3. 在一台测试用的飞牛上装一遍新包，至少走一次「开始使用」向导：建母盘 → 连接 → 添加玩家 → 连接脚本 → 断开 → 删除。
4. 打标签：`git tag v2.4.1 && git push --tags`。

## 1. 打包

打包工具是飞牛官方的 `fnpack`（在飞牛上自带，也可以从开发者文档下载；需要 1.3.3 及以上才支持签名）。在项目根目录（有 `manifest` 的那一层）执行：

```bash
fnpack build --nosign    # 未签名包：只能自己手动安装测试，不能提交应用中心
fnpack build             # 签名包：提交应用中心、对外分发都用这个（需要先导入开发者证书，见第 3 节）
```

生成的 `gamevault.fpk` 就是安装包。`fnpack` 打包前会检查 `manifest`、`config/` 下的 JSON、`ICON.PNG` / `ICON_256.PNG`、`app` / `cmd` / `wizard` 目录是否齐全。

在测试机上安装验证：

```bash
sudo appcenter-cli install-fpk gamevault.fpk
sudo appcenter-cli status gamevault
```

## 2. GitHub Releases

```bash
gh release create v2.4.1 gamevault.fpk \
  --title "GameVault 2.4.1" \
  --notes-file <(sed -n 's/^changelog *= *//p' manifest)
```

- 上传**签名包**更好：用户手动安装时能通过安全校验；未签名包只适合测试。
- 已经发布的版本不要替换安装包文件。有问题就发一个新版本号，否则第三方源的 sha256 校验会失败。

## 3. 飞牛应用中心（官方上架）

### 3.1 注册开发者

1. 打开 [开发者中心](https://developer.fnnas.com/console)，提交账号申请，审核通过后点邮件里的激活链接。
2. 按《应用上架协议》完成实名：个人开发者需年满 18 周岁，用手机号 + 身份证（企业用统一社会信用代码）做复合验证。

### 3.1.1 创建应用

开发者中心 →「应用管理」→「创建应用」，填**注册包名**和应用名称。注册包名**创建后不能改**，填成和 `manifest` 里的 `appname` 一样（GameVault 是 `gamevault`）：安装目录 `/var/apps/{appname}` 和用户的升级都认这个名字，两者不一致的话以后很难改。

### 3.2 申请开发者证书（签名用）

```bash
# 在自己电脑上生成私钥和证书请求。developer.key 只留在本地，千万不要上传或提交到仓库
openssl req -new -newkey rsa:2048 -nodes \
  -keyout developer.key -out developer.csr \
  -subj "/CN=fnOS Development/O=fnOS/OU=P1"
```

1. 开发者中心 →「开发者证书管理」→ 上传 `developer.csr`（只传 csr），签发后下载 `developer.crt`。一个开发者同时只能有一张有效证书。
2. 在打包用的那台飞牛上导入：

```bash
fnpack cert import -key ./developer.key -crt ./developer.crt
fnpack cert status
```

以后证书到期续签，只要用同一把私钥重新导入新证书：`fnpack cert import -crt ./developer.crt`。

导入后私钥和证书在打包用户的 `~/.config/fnpack/certificates/` 下（目录权限 700）。证书有效期一年，到期前在开发者中心续签。`ops/deploy-nas.sh` 检测到证书就自动打签名包，没有证书时退回未签名包。

> 私钥建议放在密码管理器或离线位置保管。`.gitignore` 已忽略 `*.key`、`*.crt`、`*.fpk`。

### 3.3 准备上架材料

| 材料 | GameVault 里在哪 | 说明 |
|---|---|---|
| 签名的 `.fpk` | `fnpack build` 生成 | 可以分别提交 x86 / arm 包，也可以只提交一个 |
| 应用图标 | `ICON_256.PNG` | 256×256 PNG |
| 截图 | `docs/images/*.webp`（上架时转成 PNG，**必须正好 1920×1080**，最多 8 张，单张 ≤ 5 MB；上传后可拖动排序） | 官方要求展示**真实界面和核心流程**，不要用占位图或设计稿。推荐：开始使用向导、总览、游戏盘、游戏库、合并 |
| 应用名、简介、更新说明 | `manifest` 的 `display_name`、`desc`、`changelog` | 简介要讲清楚它做什么、需要什么环境 |
| 审核说明 | 提交时填写，不对外展示 | 见下面的模板 |

**审核说明模板**（GameVault 需要 root，审核时最好主动说明；开发者中心限 **500 字**，提交时需精简）：

```
GameVault 用于把一份游戏共享给家中多台 Windows 电脑：在用户选择的 ZFS 存储空间（或 LVM 精简池）中创建块设备，
通过 Linux 内核 iSCSI（LIO）导出给用户绑定的电脑。

需要 root 的原因：创建/克隆 zvol 或 LVM 精简卷、写 /sys/kernel/config/target 配置 iSCSI、用 ntfs-3g 挂载 NTFS 合并游戏，
这些操作没有非 root 的替代方案。应用只操作自己创建的游戏盘（ZFS 上带 org.gamevault:managed 属性、
LVM 上带 gamevault 标签），不修改飞牛系统文件；与飞牛自带 iSCSI 共存的方式是调用飞牛自己的 targetcli saveconfig。

测试方法：安装后从飞牛桌面打开 GameVault（经飞牛统一网关，只对管理员开放；也可以访问 http://<NAS IP>:18868 用安装时设的密码登录），
按「开始使用」向导建母盘，下载连接脚本在一台 Windows 10/11 上运行即可。
需要至少一个 ZFS 存储空间；没有 Windows 测试机也可以检查建盘、导出和游戏库扫描。
网络：不收集数据。后端只在合并时按 AppID 向 api.steamcmd.net 查询 Steam 公开的组件信息（2.6.0 起，用来去掉只属于部分账号的组件，请求只含 AppID）；浏览器会从 Steam 官方 CDN 按 AppID 加载游戏封面小图。
安全说明见仓库 SECURITY.md。
```

### 3.4 提交与发布

1. 开发者中心 → 创建应用 → 上传 `.fpk`。包解析失败的不会进入审核队列。**不要为了修问题去改签名包里的文件**，改源码重新打包。
2. 填写材料和审核说明 → 提交审核。审核期间内容不能修改，结果会发邮件通知。
3. **审核通过后先自动进入官方内测通道**，之后还要自己点「发布上线」，所有用户才能在应用中心看到。审核期间可以「撤销审核」。

**2.6.0 提交时直接粘贴的审核说明**（499 字，已含新增的联网说明）：

```
功能：把一份游戏共享给家里多台 Windows 电脑。在用户选的 ZFS 存储空间或 LVM 精简池里建块设备（母盘 + 每位玩家的克隆盘），用内核 iSCSI（LIO）导出给绑定的电脑，玩家新装的游戏可定时合并回母盘。
需要 root：建 / 克隆 zvol 或精简卷、写 /sys/kernel/config/target 配置 iSCSI、用 ntfs-3g 挂载 NTFS 合并游戏，没有非 root 替代方案。只操作自己建的卷（ZFS 属性 org.gamevault:managed、LVM 标签 gamevault），不改系统文件；与飞牛 iSCSI 共存时调用飞牛的 targetcli saveconfig。
验证：从飞牛桌面打开，按「开始使用」向导建母盘，下载连接脚本在 Windows 10/11 上运行。
隐私：不收集数据。合并时按 AppID 向 api.steamcmd.net 查询 Steam 公开的组件信息（请求只含 AppID），浏览器按 AppID 从 Steam CDN 加载封面。源码：github.com/RickeyRen/fnos-gamevault
```

### 3.5 审核要点（摘自《应用上架审核与管理规则》）

- 不得不当修改飞牛系统文件、破坏系统或其他应用、绕过权限和安全机制。
- 隐私要披露，不收集与功能无关的数据和权限。GameVault 不收集任何数据；外部请求只有两个，都只带 AppID：后端合并时查询 api.steamcmd.net 的 Steam 公开组件信息（2.6.0 起），浏览器从 Steam 官方 CDN 加载游戏封面小图。审核说明里要写明。
- 不得频繁崩溃。
- 不得通过替换安装包、远程动态加载、热更新等方式规避审核：所有代码都必须在提交的包里。
- 不得冒充他人或宣称未经证实的官方合作。

> **关于 root**：官方权限文档写着「普通应用运行时不建议使用 Root 模式」「只有没有更窄方案时才请求 Root」。上架规则没有明令禁止 root 应用，但审核时可能被问到。GameVault 的块设备和 iSCSI 管理确实离不开 root，所以要在审核说明里讲清楚原因和操作范围（见上面的模板）。如果被要求收窄权限，可以考虑把网页服务降权运行、只让一个小的特权助手进程执行建盘 / 导出命令。

## 4. 第三方应用源（FnDepot）

不想等审核、又想让用户在应用中心里一键安装和更新，可以建一个第三方源仓库：

- 新建一个**公开**的 GitHub 仓库，根目录放索引文件 `fnpack.json`，每个应用一个目录，里面放 `ICON.PNG`（256×256）、`README.md`、`Preview/`（预览图，最多 8 张）。
- `fnpack.json` 里每个版本填 `download_url`（推荐直接指向本项目 GitHub Release 里的 `.fpk`）、`sha256`、`size`、`platform`（`all` / `x86` / `arm`）、`run_as`（GameVault 填 `root`）、`categories` 等。目录名、`fnpack.json` 的键和 fpk 里 `manifest` 的 `appname` 必须一致（都是 `gamevault`）。
- 用户添加方法：飞牛「应用中心 → 外部应用源」，填仓库地址。

字段格式以社区规范为准，可以参考 [j353719624/fnos-depot](https://github.com/j353719624/fnos-depot) 的说明和校验脚本。

## 5. 发版清单

- [ ] `manifest` 版本号、更新说明已改
- [ ] `web` 已构建，`app/server/static` 已提交
- [ ] 测试机上完整走过一次向导
- [ ] `fnpack build`（签名）成功，测试机上安装正常
- [ ] GitHub Release 已发布并附 `.fpk`
- [ ] 开发者中心提交新版本 → 审核通过 → **点发布上线**
- [ ] （如有）第三方源 `fnpack.json` 已更新 sha256 / size / download_url
