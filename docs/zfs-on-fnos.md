# 在飞牛 ZFS 存储空间上放游戏盘：验证记录

目的：评估“GameVault 不改动飞牛的阵列和卷组，只在飞牛建好的 ZFS 存储空间里放游戏盘”是否可行。测试在一个 ZFS RAIDZ2 存储空间（10 块 16T 机械盘，带 NVMe 读缓存 L2ARC）上的临时数据集里进行，结束后已删除。测试时该池正在 scrub，机械盘成绩偏低。

环境：fnOS 1.2.1202，OpenZFS 2.4.1，block_cloning 已激活；飞牛跑在虚拟机里，内存 46G（测试时可用约 4G），ARC 上限 16G。

## 1. zvol 会不会在飞牛里冒出“幽灵存储空间”

不会。在存储空间下建一个不挂载的数据集（mountpoint=none）和 32G 稀疏 zvol 后，「存储空间管理」页没有新增条目。对照：把游戏池建成飞牛阵列卷组里的 LVM 逻辑卷时，飞牛会把它显示成一个「未挂载」的存储空间（名字取卷名末尾几个字符）。

## 2. 飞牛快照会不会碰到我们的数据

会。飞牛「文件快照」(trim.snapshots) 可以给每个存储空间设自动快照计划（测试机上是每周一次、保留策略为空即不自动删）。它是递归快照：存储空间下的子数据集也会被拍上 `@UTC_08-YYYY.MM.DD-HH.MM.SS` 这样的快照。

影响：
- 游戏盘放在飞牛存储空间里的 zvol/数据集，每周都会被拍快照且永不删除，玩家盘改写越多占用越大；
- 有快照时 `zfs destroy` 需要 `-r`，删盘/合并逻辑要处理；
- 用户在飞牛里“回滚整个存储空间”会把游戏盘一起回滚。

对策：游戏池单独建一个存储空间并关掉它的快照计划；或者 GameVault 定期清理落在自己数据集上的 `UTC_*` 快照（会和飞牛快照库记录不一致，不推荐）。

## 3. 飞牛 iSCSI 能不能托管我们的盘

不能直接托管。`iscsimgr_service` 只实现了 fileio 后端（在存储空间里 `fallocate` 一个 `.img`），没有 block/iblock；接口是飞牛网页网关内部的 `iscsi.*` 请求，需要用户会话，没有对第三方应用开放的 API。

结论：GameVault 仍需自己写 LIO，只能继续走“同步进飞牛 saveconfig + 被清空后快速补回”的共存方式（2.2.2 已实现）。

## 4. 克隆 / 扩容 / 合并

| 操作 | zvol 路线 | 文件路线（block cloning） |
|---|---|---|
| 从母盘克隆玩家盘 | `zfs clone` 3.2 s，与盘大小无关 | `cp --reflink` 0.9 s（4G 数据），耗时随数据量线性增长，500G 母盘估计约 2 分钟 |
| 扩容 | `zfs set volsize` 3.7 s | `truncate` 11 ms |
| 合并回母盘 | `zfs promote` 秒级，原母盘变成克隆 | reflink 覆盖 1.4 s |
| 空间核算 | 快照/克隆关系清楚 | 数据集 USED 会重复计算克隆块，节省只在池级 `bclonesaved` 体现 |

两条路线功能上都可行，zvol 语义更干净。

## 5. 读性能（fio 只读，direct=1，各 15 s）

| 对象 | 顺序 1M QD8 | 随机 64k QD16 | 随机 4k QD32 |
|---|---|---|---|
| ZFS zvol，无缓存（RAIDZ2，scrub 中） | 251 MB/s | 107 MB/s，1720 IOPS | 3561 IOPS |
| ZFS 文件，无缓存，recordsize 128K | 215 MB/s | 2 MB/s，25 IOPS | 15 IOPS |
| 对照：md RAID0 机械盘直读（5×6T） | 1028 MB/s | 92 MB/s，1470 IOPS | 2244 IOPS |
| 对照：经 bcache 读（NVMe 命中） | 7426 MB/s | 115838 IOPS | 157744 IOPS，p99 0.5 ms |
| zvol 热数据（ARC 内存命中） | 5209 MB/s | — | 113237 IOPS，p99 0.8 ms |

解读：
- 文件路线在机械盘 RAIDZ2 上随机读不可用，排除；
- zvol 冷读和机械盘直读同一量级（RAIDZ2 随机 IOPS ≈ 单盘/vdev，scrub 还在抢盘）；
- 体验差距在缓存：bcache 第一次读就进 NVMe；ZFS 的 L2ARC 只收 ARC 淘汰下来的数据，写入上限 `l2arc_write_max` = 32 MB/s，一个 100G 的游戏要反复玩很久才会热起来，而且 L2ARC 头信息占内存。

## 结论

1. 游戏盘放进飞牛 ZFS 存储空间下的 zvol：**可行，飞牛里不会多出“未挂载”的存储空间**。GameVault 把游戏盘统一放在 `<池>/gamevault` 下（不挂载，带 `org.gamevault:managed=yes` 标记）。
2. 建议游戏单独用一个存储空间，并关掉它的飞牛快照计划；GameVault 重置 / 删除克隆盘时会连同上面的飞牛快照一起删，界面会提示快照占了多少空间。
3. iSCSI 交给飞牛：**不可行**，飞牛 iSCSI 只支持文件型 LUN、无开放接口；GameVault 自己管理 LIO，并把配置同步进飞牛 iSCSI 的配置文件以便共存。
4. 性能：ZFS 路线冷读不输 md，但没有 bcache 那种“读一次就进 NVMe”的缓存，常玩游戏的加载速度不如 md + bcache。因此 GameVault 同时支持两种游戏池：飞牛 ZFS 存储空间（推荐，零侵入）和自建 md/LVM + bcache（进阶，性能优先，飞牛里会显示一个“未挂载”的空间，GameVault 会提示不要去动它）。
