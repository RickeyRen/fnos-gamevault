# 安全策略 / Security Policy

GameVault 能在 NAS 上创建、重建和删除块设备。安全问题请**不要**发公开 Issue。

## 如何报告

请使用 GitHub 仓库的 **Security → Report a vulnerability**（私密漏洞报告）提交，写明：

- 受影响的版本（`manifest` 里的 `version`）；
- 复现步骤，以及攻击者需要的条件（是否需要登录、是否需要在同一局域网）；
- 可能造成的影响。

我们会在 7 天内回复，确认后尽快发布修复版本，并在更新日志里致谢（如果你愿意）。

## 设计上的安全边界

- 管理网页只设计给**可信局域网**使用，走 HTTP。不要把 18868 端口暴露到公网；远程管理请用 VPN。
- **从飞牛桌面打开**时走飞牛统一网关（`/app/gamevault`）：飞牛先校验登录，入口只对管理员开放，再经本机 unix socket（`app.sock`，权限 600、所在目录 700，只有包用户和 root 能连）转发；GameVault 只信任从这个 socket 进来的 `X-Trim-Isadmin` 头，非管理员返回 403。18868 端口上的请求不看这些头，照常要求 GameVault 自己的登录。经网关进来的飞牛管理员可以不输旧密码直接设置 / 修改 GameVault 的管理密码（和在「应用中心 → 设置」里重置等价）；通过 18868 端口修改仍须提供当前密码。
- **权限分离（2.7.0 起）**：网页服务以包用户 `gamevault` 运行。`cmd/main`（root 生命周期脚本）只做准备：建 `/run/gamevault`、把数据目录交给包用户、确认 `cmd/` 及其上级目录只有 root 能写、装一条 sudo 规则（`gamevault ALL=(root) NOPASSWD: <应用目录>/cmd/gv-priv ""`，只能不带参数调用），然后用 `setpriv` 降权启动服务。root 不读、不执行任何包用户能改的文件。
- **特权助手 `cmd/gv-priv`**：每次调用只执行一条请求（从标准输入读 JSON），不常驻、不监听。命令按白名单逐个校验参数（如 `lvremove` 只允许删带 `gamevault` / `gamevault_aux` 标签的卷，`zfs destroy` 只允许带 `org.gamevault:managed=yes` 的数据集，`dmsetup` 只建删 `gv*_` 名字的映射且只能指向自己的盘，`mount` 只能挂到 `/run/gamevault/{merge,scan}/` 下且必须带 `nosuid,nodev,noexec` 和调用者的 uid），configfs 只能写 GameVault 前缀的 iSCSI 目标；不在白名单里的一律以退出码 126 拒绝。包用户自己就能做的事（rsync、du、`zfs list` 等）不经助手。
- 合并时 NTFS 以包用户身份挂载，复制游戏、改 Steam 清单都不需要 root。
- 除健康检查、登录和配对接口外，所有接口都需要登录；密码用 PBKDF2-SHA256 加盐哈希保存，会话令牌只保存哈希。
- 登录失败按来源 IP 限流（5 分钟 8 次）。
- 写操作只接受本页面发出的 JSON 请求（校验 `Content-Type` 和 `Origin`），防止飞牛上其他网页发起跨站请求。
- 删除、重置、扩容、导出、调优只作用于 GameVault 自己管理的游戏盘（ZFS：`<存储空间>/gamevault` 下带 `org.gamevault:managed=yes` 的 zvol；LVM：带 `gamevault` 标签的精简卷）和以 GameVault 前缀命名的 iSCSI 目标。
- **配对**：连接脚本（需要登录才能下载）里带一个随机配对码和 CHAP 凭据。脚本在玩家电脑上运行时，凭配对码调用公开的 `/api/pair`，把这台电脑登记为这块盘唯一允许连接的电脑并开启 CHAP。配对码 7 天过期，配对后只对同一台电脑有效；该接口按来源 IP 限流。连接脚本等同于这块盘的钥匙，只发给对应的玩家。
- **iSCSI 导出默认要求绑定玩家电脑**，绑定时默认开启 CHAP。电脑标识（initiator 名）可以伪造，真正的门锁是 CHAP；不绑定电脑导出需要在界面上明确确认，此时局域网里任何设备都能读写这块盘。
- 合并时把玩家盘里的内容当作不可信数据：游戏目录名只接受单段名字，符号链接一律跳过，挂载使用 `nosuid,nodev,noexec`。
- 连接脚本里的玩家名、CHAP 等文本以 Base64 嵌入，不会被 PowerShell 当作代码执行。注意：脚本经 HTTP 下载，局域网里的中间人可以篡改。
- 数据库和日志文件权限为 600（里面有 CHAP 密码和密码哈希）。
- 首次安装若跳过了安装向导的密码设置，第一个打开网页的人会被要求设置密码：装完请立即设置。首次设置只接受用 IP / 本机名访问，防止 DNS 重绑定。

- 隐私：后端不上报任何数据。唯一的联网是合并时按游戏编号（AppID）向 `api.steamcmd.net` 查询 Steam 公开的组件信息，用来去掉只属于部分账号的组件；请求里只有 AppID，没有账号、IP 以外的任何信息，结果缓存 14 天，连不上时改用内置名单。游戏库和合并页面里的游戏封面由浏览器直接从 Steam 官方 CDN（`cdn.cloudflare.steamstatic.com`）按 AppID 加载。
- 母盘体检的两个公开接口（`/api/check/pair`、`/api/check/report`）只认体检脚本里的一次性码（数据库里只存哈希），按来源 IP 限流；体检副本只导出给登记的那台电脑，并开 CHAP。

## Reporting (English)

Please use GitHub's private vulnerability reporting (Security → Report a vulnerability) instead of a public issue. Include the version, reproduction steps and required attacker position (LAN / authenticated). We aim to respond within 7 days.
