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
| 截图 | 商店用的：桌面 `docs/images/store/*.png`（1920×1080），手机 `store/phone/`（750×1624），平板 `store/tablet/`（1600×1200），手机和平板不传时沿用桌面图（README 用 `docs/images/*.webp`，上架时转成 PNG，**必须正好 1920×1080**，最多 8 张，单张 ≤ 5 MB；上传后可拖动排序） | 官方要求展示**真实界面和核心流程**，不要用占位图或设计稿。推荐：开始使用向导、总览、游戏盘、游戏库、合并 |
| 应用名、简介、更新说明 | `manifest` 的 `display_name`、`desc`、`changelog` | 简介要讲清楚它做什么、需要什么环境 |
| 审核说明 | 提交时填写，不对外展示 | 见下面的模板 |

**审核说明模板**（要主动讲清权限模型；开发者中心限 **500 字**，提交时需精简）：

```
GameVault 用于把一份游戏共享给家中多台 Windows 电脑：在用户选择的 ZFS 存储空间（或 LVM 精简池）中创建块设备，
通过 Linux 内核 iSCSI（LIO）导出给用户绑定的电脑。

权限：网页服务以包用户 gamevault 运行。config/privilege 的 run-as=root 只用于 cmd/main 生命周期脚本，
它建好运行目录、装一条 sudo 规则（只允许包用户不带参数地调用 cmd/gv-priv）后，用 setpriv 降到包用户启动服务。
创建/克隆 zvol 或 LVM 精简卷、写 /sys/kernel/config/target 配置 iSCSI、用 ntfs-3g 挂载 NTFS 这些包用户做不了的操作，
由服务经 sudo 交给 cmd/gv-priv 逐条执行：助手不常驻、不监听端口，只认白名单命令，并校验目标是 GameVault 自己的游戏盘
（ZFS 上带 org.gamevault:managed 属性、LVM 上带 gamevault 标签）。不修改飞牛系统文件；与飞牛自带 iSCSI 共存的方式是调用飞牛自己的 targetcli saveconfig。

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

**2.7.0 提交时直接粘贴的审核说明**（491 字）。2.5.0 因「Web 页面进程以 root 运行」被拒，2.7.0 改成包用户运行 + 特权助手：

```
功能：把一份游戏共享给家里多台 Windows 电脑。在用户选的 ZFS 存储空间或 LVM 精简池里建块设备（母盘和玩家克隆盘），用内核 iSCSI 导出给绑定的电脑。
权限（2.7.0 按《应用权限》整改）：网页服务以包用户 gamevault 运行，不再用 root。run-as=root 只给 cmd/main 生命周期脚本：建运行目录、装一条 sudo 规则，再用 setpriv 降到包用户启动服务。建 / 克隆卷、写 iSCSI configfs、挂载 NTFS 这些包用户做不了的操作，由服务经 sudo 调用 cmd/gv-priv 逐条执行：它不常驻、不监听，只认白名单命令，只碰自己建的卷（ZFS 属性 org.gamevault:managed、LVM 标签 gamevault）。
验证：从飞牛桌面打开，按向导建母盘，下载连接脚本在 Windows 上运行。
隐私：不收集数据；合并时按 AppID 查 api.steamcmd.net，浏览器从 Steam CDN 加载封面。源码 github.com/RickeyRen/fnos-gamevault
```

**2.8.0 提交时直接粘贴的审核说明**（497 字，2026-12-09 提交；2.7.0 已于同日过审并正式上架）：

```
功能：把一份游戏共享给家里多台 Windows 电脑。在用户选的 ZFS 存储空间或 LVM 精简池里建块设备（母盘和玩家克隆盘），用内核 iSCSI 导出给绑定的电脑。
权限（与已上架的 2.7.0 相同）：网页服务以包用户 gamevault 运行。run-as=root 只给 cmd/main 生命周期脚本：建运行目录、装一条 sudo 规则，再用 setpriv 降到包用户启动服务。建 / 克隆卷、写 iSCSI configfs、挂载 NTFS 由服务经 sudo 调用 cmd/gv-priv 逐条执行：不常驻、不监听，只认白名单命令，只碰自己建的卷（ZFS 属性 org.gamevault:managed、LVM 标签 gamevault）。2.8.0 新增：合并时对开着的玩家盘建临时快照只读，用完即删。
验证：飞牛桌面打开，按向导建母盘，在 Windows 上运行连接脚本。
隐私：不收集数据；合并时按 AppID 查 api.steamcmd.net，浏览器从 Steam CDN 加载封面。源码 github.com/RickeyRen/fnos-gamevault
```

**2.8.1 提交时直接粘贴的审核说明**（500 字，2026-12-12 提交；2.8.0 已于 2026-12-12 05:29 正式上线，来不及撤回，用 2.8.1 尽快替换）：

```
功能：把一份游戏共享给家里多台 Windows 电脑。在用户选的 ZFS 存储空间或 LVM 精简池里建块设备（母盘和玩家克隆盘），用内核 iSCSI 导出给绑定的电脑。
权限（同已上架的 2.8.0）：网页服务以包用户 gamevault 运行。run-as=root 只给 cmd/main 生命周期脚本：建运行目录、装一条 sudo 规则，再用 setpriv 降到包用户启动服务。建 / 克隆卷、写 iSCSI configfs、挂载 NTFS 由服务经 sudo 调用 cmd/gv-priv 逐条执行：不常驻、不监听，只认白名单命令，只碰自己建的卷（ZFS 属性 org.gamevault:managed、LVM 标签 gamevault）。2.8.1 只修 bug：RAIDZ 上母盘自动格式化失败、失败原因不显示、合并无进度。
验证：飞牛桌面打开，按向导建母盘，在 Windows 运行连接脚本。
隐私：不收集数据；合并时按 AppID 查 api.steamcmd.net，封面来自 Steam CDN。源码 github.com/RickeyRen/fnos-gamevault
```

**2.8.2 提交时直接粘贴的审核说明**（499 字，2026-12-12 提交；撤回了审核中的 2.8.1，2.8.2 包含 2.8.1 的全部修复）：

```
功能：把一份游戏共享给家里多台 Windows 电脑。在用户选的 ZFS 存储空间或 LVM 精简池里建块设备（母盘和玩家克隆盘），用内核 iSCSI 导出给绑定的电脑。
权限（同已上架的 2.8.0）：网页服务以包用户 gamevault 运行。run-as=root 只给 cmd/main 生命周期脚本：建运行目录、装一条 sudo 规则，再用 setpriv 降到包用户启动服务。建 / 克隆卷、写 iSCSI configfs、挂载 NTFS 由服务经 sudo 调用 cmd/gv-priv 逐条执行：不常驻、不监听，只认白名单命令，只碰自己建的卷（ZFS 属性 org.gamevault:managed、LVM 标签 gamevault）。2.8.2：修 RAIDZ 母盘格式化失败、ZFS 盘误判占用；合并同步创意工坊模组。
验证：飞牛桌面打开，按向导建母盘，在 Windows 运行连接脚本。
隐私：不收集数据；合并时按 AppID 查 api.steamcmd.net，封面来自 Steam CDN。源码 github.com/RickeyRen/fnos-gamevault
```

**2.8.5 提交时直接粘贴的审核说明**（500 字，2026-12-12 提交；2.8.4 已上架，2.8.5 同时修了商店评价里提的删盘残留 iSCSI 后端、合并占用原因、非 Steam 游戏不在合并预览里显示的问题）：

```
功能：把一份游戏共享给家里多台 Windows 电脑。在用户选的 ZFS 存储空间或 LVM 精简池里建块设备（母盘和玩家克隆盘），用内核 iSCSI 导出给绑定的电脑。
权限（同已上架的 2.8.0）：网页服务以包用户 gamevault 运行。run-as=root 只给 cmd/main 生命周期脚本：建运行目录、装一条 sudo 规则，再用 setpriv 降到包用户启动服务。建 / 克隆卷、写 iSCSI configfs、挂载 NTFS 由服务经 sudo 调用 cmd/gv-priv 逐条执行：不常驻、不监听，只认白名单命令，只碰自己建的卷（ZFS 属性 org.gamevault:managed、LVM 标签 gamevault）。2.8.5：封面墙和更新提醒（按 AppID 查 Steam 商店和 api.steamcmd.net）；修复删盘被残留 iSCSI 后端占用。
验证：飞牛桌面打开，按向导建母盘，在 Windows 运行连接脚本。
隐私：不收集数据；只发 AppID 给上述公开接口。源码 github.com/RickeyRen/fnos-gamevault
```

**2.9.5 审核说明**（499 字，2026-12-19 08:21 上传并提交审核；平台 x86 & ARM；安装要求 ≥ 1.1.3100；包含被驳回的 2.9.4 全部内容）：

```
权限（同 2.8.8，无新增）：服务以包用户 gamevault 运行，run-as=root 只给 cmd/main 生命周期脚本后 setpriv 降权；建卷、写 configfs、挂 NTFS 经 sudo 调 cmd/gv-priv，只认白名单、只碰自己建的卷。已按驳回意见补 os_min_version=1.1.3100。2.9.5 含被驳回的 2.9.4：重建玩家盘前用 ntfs-3g.probe 确认 Windows 已卸载，防快速启动时写坏 NTFS；连接脚本关快速启动、用 WMI 清旧连接；游戏盘改 sync=standard。新增头像：连接脚本读本机 Steam 头像缓存传到 /api/avatar/upload（不走登录，须带脚本内置随机令牌，30 天过期，只收 512KB 内图片），不访问 Steam 网站、不传账号。lvs 跳过 zvol。
验证：按向导建母盘，Windows 跑连接脚本，总览显示头像。隐私：只向 Steam 商店和 api.steamcmd.net 发 AppID。源码 github.com/RickeyRen/fnos-gamevault
```

**2.9.4 审核说明**（498 字，2026-12-19 已提交审核，同日被驳回；平台 x86 & ARM；2.9.3 已于 2026-12-18 21:36 上架）：

> **2.9.4 驳回原因**：应用走统一网关（gatewayPrefix=/app/gamevault、gatewaySocket=app.sock），manifest 必须声明 `os_min_version >= 1.1.3100`。已在 manifest 加 `os_min_version = 1.1.3100`，`tests/test_manifest.py` 防回退。以后每个版本的 manifest 都要带这个字段。


```
权限（同 2.8.8，2.9.4 无新增）：服务以包用户 gamevault 运行。run-as=root 只给 cmd/main 生命周期脚本，装好 sudo 规则后 setpriv 降权。建卷、写 iSCSI configfs、挂 NTFS 经 sudo 调 cmd/gv-priv 逐条执行：只认白名单，只碰自己建的卷。2.9.4 修复数据损坏：电脑睡眠或快速启动关机时盘仍挂在 Windows 上，夜间合并误当关机重建玩家盘致 NTFS 损坏；现在重建前用 ntfs-3g.probe --readwrite（白名单已有，只探测不写）确认已卸载。连接脚本关闭 Windows 快速启动（HiberbootEnabled=0，有提示），改用 WMI 清理旧的自动连接；玩家盘换名后总览提醒重跑脚本；游戏盘改 sync=standard（白名单已有）。
验证：按向导建母盘，Windows 跑连接脚本，玩家盘装游戏后在「合并」页合并。隐私：只向 Steam 商店和 api.steamcmd.net 发 AppID。源码 github.com/RickeyRen/fnos-gamevault
```

**2.9.3 提交时直接粘贴的审核说明**（492 字，2026-12-17 提交，平台 x86 & ARM；撤回了审核中的 2.9.2，2.9.3 包含它的全部内容）：

```
权限（同 2.8.8）：服务以包用户 gamevault 运行。run-as=root 只给 cmd/main 生命周期脚本，装好 sudo 规则后 setpriv 降权。建卷、写 iSCSI configfs、挂 NTFS 经 sudo 调 cmd/gv-priv 逐条执行：只认白名单，只碰自己建的卷。2.9.3 新增性能测试：电脑运行测速脚本只读游戏盘，NAS 同时读 /proc、/sys 统计；白名单只多只读的 zpool status。脚本上报的 /api/perftest/report、/stream 不走登录，但须带脚本内置的随机令牌（7 天过期）。另含撤回的 2.9.2：建 iSCSI 块设备后端前先 modprobe target_core_iblock（已在白名单），修复配对报 Invalid argument。
验证：按向导建母盘，Windows 跑连接脚本；「性能」页下载测速脚本在电脑上运行。隐私：只向 Steam 商店和 api.steamcmd.net 发 AppID。源码 github.com/RickeyRen/fnos-gamevault
```

**2.9.2 提交时直接粘贴的审核说明**（446 字，2026-12-16 提交，平台 x86 & ARM；2.9.1 已于 2026-12-16 17:43 上架）：

```
权限（同 2.8.8，2.9.2 无新增）：服务以包用户 gamevault 运行。run-as=root 只给 cmd/main 生命周期脚本：建运行目录、装 sudo 规则，再 setpriv 降权启动。建卷、写 iSCSI configfs、挂 NTFS 经 sudo 调 cmd/gv-priv 逐条执行：不常驻，只认白名单，只碰自己建的卷（ZFS 属性 / LVM 标签）。2.9.2 修复没开过飞牛自带 iSCSI 服务的机器上电脑配对失败（configfs iblock_90 报 Invalid argument）：建 iSCSI 块设备后端前先 modprobe target_core_iblock（该模块已在白名单）。
验证：按向导建母盘，Windows 跑连接脚本，玩家盘装游戏后在「合并」页合并。隐私：不收集数据，只向 Steam 商店和 api.steamcmd.net 发 AppID。源码 github.com/RickeyRen/fnos-gamevault
```

**2.9.1 提交时直接粘贴的审核说明**（437 字，2026-12-15 提交，平台 x86 & ARM；撤回了审核中的 2.9.0，2.9.1 包含它的全部内容）：

```
权限（同 2.8.8，2.9.1 无新增）：服务以包用户 gamevault 运行。run-as=root 只给 cmd/main 生命周期脚本：建运行目录、装 sudo 规则，再 setpriv 降权启动。建卷、写 iSCSI configfs、挂 NTFS 经 sudo 调 cmd/gv-priv 逐条执行：不常驻，只认白名单，只碰自己建的卷（ZFS 属性 / LVM 标签）。2.9.1 修复扫描残留的只读 loop 一直占着玩家盘、合并重建失败（losetup -d 已在白名单）。另含撤回的 2.9.0：支持 ARM（纯 Python，已在飞牛 ARM 1.2.1011 验证建母盘、iSCSI 导出、合并）。
验证：按向导建母盘，Windows 跑连接脚本，玩家盘装游戏后在「合并」页合并。隐私：不收集数据，只向 Steam 商店和 api.steamcmd.net 发 AppID。源码 github.com/RickeyRen/fnos-gamevault
```

**2.9.0 提交时直接粘贴的审核说明**（482 字，2026-12-15 提交，平台 x86 & ARM；撤回了审核中的 2.8.9，2.9.0 包含它的全部内容）：

```
权限（同 2.8.8，2.9.0 无新增）：服务以包用户 gamevault 运行。run-as=root 只给 cmd/main 生命周期脚本：建运行目录、装 sudo 规则，再 setpriv 降权启动。建卷、写 iSCSI configfs、挂 NTFS 经 sudo 调 cmd/gv-priv 逐条执行：不常驻，只认白名单，只碰自己建的卷（ZFS 属性 / LVM 标签）。2.9.0 新增 ARM 支持：纯 Python 标准库，无架构相关二进制，已在飞牛 ARM 1.2.1011 上验证建母盘、iSCSI 导出、合并；没装飞牛 iSCSI 服务时由 GameVault 建 LIO 的 iscsi 目录（已在白名单内）。另含撤回的 2.8.9：合并前检查读不了的文件防丢失、按存储池剩余空间检查。
验证：按向导建母盘，Windows 跑连接脚本，玩家盘装游戏后在「合并」页合并。隐私：不收集数据，只向 Steam 商店和 api.steamcmd.net 发 AppID。源码 github.com/RickeyRen/fnos-gamevault
```

**2.8.9 提交时直接粘贴的审核说明**（409 字，2026-12-15 提交；2.8.8 已上架，2.8.9 只改合并逻辑，无新增权限）：

```
权限（同 2.8.8，2.8.9 无新增）：服务以包用户 gamevault 运行。run-as=root 只给 cmd/main 生命周期脚本：建运行目录、装 sudo 规则，再 setpriv 降权启动。建卷、写 iSCSI configfs、挂 NTFS 经 sudo 调 cmd/gv-priv 逐条执行：不常驻，只认白名单，只碰自己建的卷（ZFS 属性 / LVM 标签）。2.8.9 只改合并逻辑：复制前检查读不了的文件（Windows 压缩、链接），有就不并该游戏、不重建该玩家的盘，防止文件丢失；按存储池实际剩余空间检查；文件夹大小写不同不再建两份。
验证：按向导建母盘，Windows 跑连接脚本，玩家盘装游戏后在「合并」页合并。隐私：不收集数据，只向 Steam 商店和 api.steamcmd.net 发 AppID。源码 github.com/RickeyRen/fnos-gamevault
```

**2.8.8 提交时直接粘贴的审核说明**（491 字，2026-12-14 重新提交；撤回了审核中的 2.8.7，2.8.8 包含 2.8.7 的全部内容，另修母盘体检后仍提示需要体检、母盘不安全状态下合并报只读、合并日志列出没复制的文件）：

```
功能：一份游戏多台电脑共享。在用户选的 ZFS/LVM 精简池建母盘和玩家克隆盘，经内核 iSCSI 导出给绑定的电脑。
权限（同 2.8.4）：服务以包用户 gamevault 运行。run-as=root 只给 cmd/main 生命周期脚本：建运行目录、装 sudo 规则，再 setpriv 降权启动。建卷、写 iSCSI configfs、挂 NTFS 经 sudo 调 cmd/gv-priv 逐条执行：不常驻，只认白名单，只碰自己建的卷（ZFS 属性 / LVM 标签）。白名单新增：局域网路由加/去 congctl cubic，写 ZFS 参数 zvol_use_blk_mq、l2arc_write_max（2.8.7）；ntfsfix -d、ntfs-3g.probe --readwrite，仅限自己的卷，体检后清母盘脏标记（2.8.8）。
验证：按向导建母盘，Windows 跑连接脚本。隐私：不收集数据，只向 Steam 商店和 api.steamcmd.net 发 AppID。源码 github.com/RickeyRen/fnos-gamevault
```

**2.8.7 提交时直接粘贴的审核说明**（493 字，2026-12-13 提交；撤回了审核中的 2.8.6，2.8.7 包含 2.8.6 的全部内容，另加局域网 BBR 检测与修复、ZFS / 网卡 / Windows iSCSI 调优）：

```
功能：一份游戏共享给家里多台电脑。在用户选的 ZFS 或 LVM 精简池里建块设备（母盘和玩家克隆盘），经内核 iSCSI 导出给绑定的电脑。
权限（同 2.8.4）：服务以包用户 gamevault 运行。run-as=root 只给 cmd/main 生命周期脚本：建运行目录、装 sudo 规则，再 setpriv 降权启动服务。建/克隆卷、写 iSCSI configfs、挂 NTFS 经 sudo 调 cmd/gv-priv 逐条执行：不常驻不监听，只认白名单命令，只碰自己建的卷（ZFS 属性 org.gamevault:managed、LVM 标签 gamevault）。2.8.7：白名单新增：给局域网直连路由加/去 congctl cubic（一键修复 BBR）；写 ZFS 的 zvol_use_blk_mq、l2arc_write_max。
验证：按向导建母盘，Windows 运行连接脚本。隐私：不收集数据；只发 AppID 给 Steam 商店和 api.steamcmd.net。源码 github.com/RickeyRen/fnos-gamevault
```

**2.8.6 提交时直接粘贴的审核说明**（489 字，2026-12-12 提交；撤回了审核中的 2.8.5，2.8.6 包含 2.8.5 的全部内容，另加手动添加游戏和更多平台识别）：

```
功能：把一份游戏共享给家里多台 Windows 电脑。在用户选的 ZFS 存储空间或 LVM 精简池里建块设备（母盘和玩家克隆盘），用内核 iSCSI 导出给绑定的电脑。
权限（同已上架的 2.8.4）：网页服务以包用户 gamevault 运行。run-as=root 只给 cmd/main 生命周期脚本：建运行目录、装一条 sudo 规则，再用 setpriv 降到包用户启动服务。建 / 克隆卷、写 iSCSI configfs、挂载 NTFS 由服务经 sudo 调用 cmd/gv-priv 逐条执行：不常驻、不监听，只认白名单命令，只碰自己建的卷（ZFS 属性 org.gamevault:managed、LVM 标签 gamevault）。2.8.6：封面墙、更新提醒（查 Steam 商店和 api.steamcmd.net）；修删盘残留 iSCSI 后端；可手动添加游戏。
验证：按向导建母盘，在 Windows 运行连接脚本。
隐私：不收集数据；只发 AppID 给上述公开接口。源码 github.com/RickeyRen/fnos-gamevault
```

### 3.5 审核要点（摘自《应用上架审核与管理规则》）

- 不得不当修改飞牛系统文件、破坏系统或其他应用、绕过权限和安全机制。
- 隐私要披露，不收集与功能无关的数据和权限。GameVault 不收集任何数据；外部请求只有两个，都只带 AppID：后端合并时查询 api.steamcmd.net 的 Steam 公开组件信息（2.6.0 起），浏览器从 Steam 官方 CDN 加载游戏封面小图。审核说明里要写明。
- 不得频繁崩溃。
- 不得通过替换安装包、远程动态加载、热更新等方式规避审核：所有代码都必须在提交的包里。
- 不得冒充他人或宣称未经证实的官方合作。

> **关于 root**：2.5.0 因「Web 页面进程以 root 运行」被拒。飞牛常见问题写着「配置 run-as=root，或 Web 服务、后台监听进程长期以 root 运行的应用不能上架」，而《应用权限》文档给出的正确做法是 root 生命周期脚本做完特权准备后用 runuser 把服务降到包用户。2.7.0 起照后者做：网页服务以包用户运行，特权操作只经 `cmd/gv-priv` 白名单执行（见 SECURITY.md）。`run-as=root` 仍然保留，因为装 sudo 规则、锁定助手目录必须在 root 生命周期脚本里做；审核说明里要讲清这一点。

## 4. 第三方应用源（FnDepot）

不想等审核、又想让用户在应用中心里一键安装和更新，可以建一个第三方源仓库：

- 新建一个**公开**的 GitHub 仓库，根目录放索引文件 `fnpack.json`，每个应用一个目录，里面放 `ICON.PNG`（256×256）、`README.md`、`Preview/`（预览图，最多 8 张）。
- `fnpack.json` 里每个版本填 `download_url`（推荐直接指向本项目 GitHub Release 里的 `.fpk`）、`sha256`、`size`、`platform`（`all` / `x86` / `arm`）、`run_as`（GameVault 填 `root`：只有生命周期脚本以 root 运行，服务本身降到包用户）、`categories` 等。目录名、`fnpack.json` 的键和 fpk 里 `manifest` 的 `appname` 必须一致（都是 `gamevault`）。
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
