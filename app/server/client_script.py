#!/usr/bin/env python3
"""生成玩家电脑用的一键连接脚本（.cmd，双击运行，自动申请管理员）。

做的事：开 iSCSI 服务 → 只连这位玩家的盘（持久） → 可选 CHAP → 磁盘联机 →
盘符优先沿用 Steam 里已登记的 X:\\SteamLibrary → 分区在线扩到最大 →
装「GameVault 多连接」计划任务（MC/S，开机和每 5 分钟补到 N 条连接）。
可选：清理这台 NAS 上旧的飞牛 iSCSI 持久连接（迁移过来的用户才需要）。
"""

import base64
import re

GV_MCS = r'''# GameVault：把每个游戏盘的 iSCSI 会话补到 N 条连接（MC/S）
param([int]$Want = __MCS__)
foreach ($s in Get-IscsiSession -ErrorAction SilentlyContinue | Where-Object TargetNodeAddress -like "__PREFIX__:*") {
    $c = $s | Get-IscsiConnection -ErrorAction SilentlyContinue | Select-Object -First 1
    if (-not $c) { continue }
    for ($i = [int]$s.NumberOfConnections; $i -lt $Want; $i++) {
        $null = iscsicli AddConnection $s.SessionIdentifier * * $c.TargetAddress $c.TargetPortNumber * * * * * * * * * * * 2>&1
        if ($LASTEXITCODE -ne 0) { break }
    }
}
'''

PS_BODY = r'''
$ErrorActionPreference = "Stop"
function Say($m) { Write-Host ("[GameVault] " + $m) -ForegroundColor Cyan }
function Warn($m) { Write-Host ("[GameVault] " + $m) -ForegroundColor Yellow }

Set-Service MSiSCSI -StartupType Automatic
Start-Service MSiSCSI
Say "iSCSI 服务已启动"

# Windows 默认每条读命令最多 256 KB、每个数据包 64 KB，读一块 4 MB 要拆成 16 条命令。
# 调到 1 MB / 256 KB（实测热数据读快一成左右），只调大不调小；下次连接这块盘时生效
try {
    $cls = "HKLM:\SYSTEM\CurrentControlSet\Control\Class\{4D36E97B-E325-11CE-BFC1-08002BE10318}"
    foreach ($k in @(Get-ChildItem $cls -ErrorAction SilentlyContinue)) {
        if ((Get-ItemProperty $k.PSPath -ErrorAction SilentlyContinue).DriverDesc -notmatch "iSCSI Initiator") { continue }
        $pp = Join-Path $k.PSPath "Parameters"
        if (-not (Test-Path $pp)) { continue }
        $cur = Get-ItemProperty $pp -ErrorAction SilentlyContinue
        foreach ($kv in @(@("MaxTransferLength", 1048576), @("MaxBurstLength", 1048576), @("MaxRecvDataSegmentLength", 262144), @("FirstBurstLength", 262144))) {
            if ([int64]($cur.($kv[0])) -lt $kv[1]) { Set-ItemProperty $pp $kv[0] $kv[1] -Type DWord -ErrorAction SilentlyContinue }
        }
    }
} catch { }

if ($CleanFnos) {
    # 用 WMI 读持久目标：iscsicli 的输出跟着系统语言变，按英文标签解析在中文 Windows 上认不出
    foreach ($pt in @(Get-CimInstance -Namespace root/wmi -ClassName MSiSCSIInitiator_PersistentLoginClass -ErrorAction SilentlyContinue)) {
        $tn = $pt.TargetName
        if ($tn -notlike "iqn.*com.fnnas:*" -or $NasIps -notcontains $pt.TargetPortal.Address) { continue }
        $port = if ($pt.InitiatorPortNumber -eq 4294967295) { "*" } else { "$($pt.InitiatorPortNumber)" }
        $null = iscsicli RemovePersistentTarget $pt.InitiatorInstance $tn $port $pt.TargetPortal.Address $pt.TargetPortal.Port 2>&1
        Say "已删除旧的飞牛 iSCSI 自动连接 $tn"
    }
}

# 选 NAS 地址：优先用和这台电脑在同一网段、能直接连通的那个。
# 跨网段要经过路由器，路由器 / 旁路网关上如果开着代理（Surge、Clash 等），iSCSI 会被代理接管转发：
# 登录经常超时（连上要等几分钟），连上后速度也受限。
__PICK__
if ($best -and $best -ne $Portal) {
    Say "改用和这台电脑同一网段的 NAS 地址 $best（直连，不经过路由器 / 代理）"
    if ($PairUrl) { $PairUrl = $PairUrl.Replace("//${Portal}:", "//${best}:") }
    $Portal = $best
} elseif (-not $best) {
    Warn "这台电脑和 NAS 不在同一网段，iSCSI 要经过路由器；如果路由器 / 网关开着代理，连接可能很慢。最好让电脑和 NAS 在同一网段"
}
# 发现列表里 NAS 的其他地址（以前留下的，比如别的电脑的直连口）：去掉。
# 连不到的地址经过代理时，代理会先接下 TCP 再不回应，Windows 刷新目标时会一直干等。
# 找到了同网段地址就把别的都去掉；没找到时只去掉确实连不上的（经过代理时这个检查不一定准）。
foreach ($tp in @(Get-IscsiTargetPortal -ErrorAction SilentlyContinue)) {
    $a0 = $tp.TargetPortalAddress
    if ($a0 -ne $Portal -and $NasIps -contains $a0 -and ($best -or -not (CanReach $a0))) {
        # 不带端口参数：带上会报「类型不匹配」而删不掉
        Remove-IscsiTargetPortal -TargetPortalAddress $a0 -Confirm:$false -ErrorAction SilentlyContinue
    }
}

if ($PairToken) {
    $ini = (Get-InitiatorPort -ErrorAction SilentlyContinue | Where-Object ConnectionType -eq "iSCSI" | Select-Object -First 1).NodeAddress
    if (-not $ini) { $ini = (Get-CimInstance -Namespace root\wmi -ClassName MSiSCSIInitiator_MethodClass -ErrorAction SilentlyContinue).iSCSINodeName }
    if (-not $ini) { Write-Host "读不到这台电脑的 iSCSI 标识，请重启电脑后再运行一次" -ForegroundColor Red; exit 1 }
    Say "正在和 NAS 配对（这台电脑：$ini）"
    [Net.WebRequest]::DefaultWebProxy = New-Object Net.WebProxy
    try {
        $req = @{ token = $PairToken; initiator = $ini } | ConvertTo-Json -Compress
        $null = Invoke-RestMethod -Uri $PairUrl -Method Post -ContentType "application/json" -Body ([Text.Encoding]::UTF8.GetBytes($req)) -TimeoutSec 90 -UseBasicParsing
    } catch {
        $msg = "$($_.ErrorDetails.Message)"
        try { $msg = ($msg | ConvertFrom-Json).error } catch {}
        if (-not $msg) { $msg = $_.Exception.Message }
        Write-Host "配对失败：$msg" -ForegroundColor Red
        Write-Host "确认这台电脑能打开 GameVault 网页（和 NAS 在同一个局域网）" -ForegroundColor Red
        exit 1
    }
    Say "配对成功：这块盘以后只允许这台电脑连接"
    Start-Sleep 1
}

# 发现阶段（列出 NAS 上有哪些盘）不用 CHAP：NAS 只在真正连接盘时校验 CHAP，发现时带上反而会被拒绝
if (-not (Get-IscsiTargetPortal -ErrorAction SilentlyContinue | Where-Object TargetPortalAddress -eq $Portal)) {
    New-IscsiTargetPortal -TargetPortalAddress $Portal | Out-Null
}
# 只刷新这一个地址：刷新全部时，任何一个连不上的旧地址都可能让这里卡住
Update-IscsiTargetPortal -TargetPortalAddress $Portal -ErrorAction SilentlyContinue | Out-Null
$t = Get-IscsiTarget | Where-Object NodeAddress -eq $Iqn
if (-not $t) { Write-Host "在 $Portal 上找不到 $Iqn。确认 NAS 上这块盘已导出，并且绑定的是这台电脑" -ForegroundColor Red; exit 1 }
# 已经连着、但走的不是上面选的地址（比如以前经过代理连的）：换成直连
$old = @(Get-IscsiSession -ErrorAction SilentlyContinue | Where-Object TargetNodeAddress -eq $Iqn)
$oldAddr = @($old | Get-IscsiConnection -ErrorAction SilentlyContinue | ForEach-Object TargetAddress)
if ($t.IsConnected -and $best -and $oldAddr.Count -gt 0 -and $oldAddr -notcontains $Portal) {
    $steamRunning = Get-Process steam -ErrorAction SilentlyContinue
    if ($steamRunning) {
        Warn "这块盘现在经过 $($oldAddr[0]) 连接（要过路由器 / 代理），可以改成直连 $Portal 更快更稳。"
        Warn "要换的话：先完全退出 Steam 和游戏，再运行一次本脚本。这次先保持现状"
    } else {
        Say "把连接从 $($oldAddr[0]) 换成直连 $Portal（会断开几秒）"
        $od = $old | Get-Disk -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($od) {
            foreach ($p in (Get-Partition -DiskNumber $od.Number -ErrorAction SilentlyContinue | Where-Object DriveLetter)) { Write-VolumeCache -DriveLetter $p.DriveLetter -ErrorAction SilentlyContinue }
            Set-Disk -Number $od.Number -IsOffline $true -ErrorAction SilentlyContinue
        }
        foreach ($x in $old) { Unregister-IscsiSession -SessionIdentifier $x.SessionIdentifier -ErrorAction SilentlyContinue }
        Disconnect-IscsiTarget -NodeAddress $Iqn -Confirm:$false -ErrorAction SilentlyContinue
        Start-Sleep 2
        $t = Get-IscsiTarget | Where-Object NodeAddress -eq $Iqn
    }
}
if (-not $t.IsConnected) {
    $a = @{ NodeAddress = $Iqn; TargetPortalAddress = $Portal; IsPersistent = $true }
    if ($ChapUser) { $a.AuthenticationType = "ONEWAYCHAP"; $a.ChapUsername = $ChapUser; $a.ChapSecret = $ChapPass }
    # 放到后台任务里等，最多 90 秒：网络不通时 Connect-IscsiTarget 可能一直不返回
    $job = Start-Job -ScriptBlock { param($a) Connect-IscsiTarget @a | Out-Null } -ArgumentList $a
    if (-not (Wait-Job $job -Timeout 90)) {
        Stop-Job $job -ErrorAction SilentlyContinue
        if (-not (Get-IscsiSession -ErrorAction SilentlyContinue | Where-Object { $_.TargetNodeAddress -eq $Iqn -and $_.IsConnected })) {
            Write-Host "90 秒内没连上 $Portal 上的这块盘。检查这台电脑到 NAS 的网络（路由器 / 代理），然后再运行一次本脚本" -ForegroundColor Red
            exit 1
        }
    } else {
        try { Receive-Job $job -ErrorAction Stop | Out-Null }
        catch {
            # 0xefff003f「已经登录」：iSCSI 服务刚好自己连上了，不算失败
            if (-not (Get-IscsiSession -ErrorAction SilentlyContinue | Where-Object { $_.TargetNodeAddress -eq $Iqn -and $_.IsConnected })) { throw }
        }
    }
    Remove-Job $job -Force -ErrorAction SilentlyContinue
}
Say "已连接 $Iqn（开机自动连接）"
# 以前连过、现在已经不存在的 GameVault 盘（比如 NAS 换了存储、盘改了名）：去掉它的开机自动连接和还在重试的会话，
# 免得 Windows 每 5 秒白连一次旧名字、每次开机白等。旧名字 NAS 已经不再广播，Get-IscsiTarget 里往往看不到，
# 所以按「持久目标」和「会话」两份清单找；正连着的盘（比如正在装游戏的母盘）不动。
if ($IqnPrefix) {
    $live = @(Get-IscsiSession -ErrorAction SilentlyContinue | Where-Object IsConnected | ForEach-Object TargetNodeAddress)
    $stale = @{}
    foreach ($ot in @(Get-IscsiTarget -ErrorAction SilentlyContinue | Where-Object { -not $_.IsConnected })) { $stale[$ot.NodeAddress] = 1 }
    foreach ($x in @(Get-IscsiSession -ErrorAction SilentlyContinue | Where-Object { -not $_.IsConnected })) { $stale[$x.TargetNodeAddress] = 1 }
    # 持久目标用 WMI 读：iscsicli 的输出跟着系统语言变（中文是「目标名称」），按文字解析在中文 Windows 上一条都认不出
    $persist = @(Get-CimInstance -Namespace root/wmi -ClassName MSiSCSIInitiator_PersistentLoginClass -ErrorAction SilentlyContinue | ForEach-Object {
        [pscustomobject]@{ T = $_.TargetName; I = $_.InitiatorInstance; A = $_.TargetPortal.Address; S = $_.TargetPortal.Port
                           P = $(if ($_.InitiatorPortNumber -eq 4294967295) { "*" } else { "$($_.InitiatorPortNumber)" }) }
    })
    foreach ($pt in $persist) { $stale[$pt.T] = 1 }
    foreach ($t in @($stale.Keys | Where-Object { $_ -like "${IqnPrefix}:*" -and $_ -ne $Iqn -and $live -notcontains $_ })) {
        foreach ($x in @(Get-IscsiSession -ErrorAction SilentlyContinue | Where-Object TargetNodeAddress -eq $t)) {
            Unregister-IscsiSession -SessionIdentifier $x.SessionIdentifier -ErrorAction SilentlyContinue
        }
        # 开机自动连接登记在 iscsicli 的持久目标里，要按原样的发起端 / 端口 / 地址删
        foreach ($pt in @($persist | Where-Object T -eq $t)) { $null = iscsicli RemovePersistentTarget $pt.I $pt.T $pt.P $pt.A $pt.S 2>&1 }
        Disconnect-IscsiTarget -NodeAddress $t -Confirm:$false -ErrorAction SilentlyContinue | Out-Null
        Say "清掉了以前那块已经不在的盘 $t"
    }
}

$disk = $null
for ($i = 0; $i -lt 30 -and -not $disk; $i++) {
    Start-Sleep 1
    $disk = Get-IscsiSession | Where-Object TargetNodeAddress -eq $Iqn | Get-Disk -ErrorAction SilentlyContinue
}
if (-not $disk) { Write-Host "连接成功但没看到磁盘，请重启电脑后再运行一次" -ForegroundColor Red; exit 1 }
if ($disk.IsOffline) { Set-Disk -Number $disk.Number -IsOffline $false }
if ($disk.IsReadOnly) { Set-Disk -Number $disk.Number -IsReadOnly $false }
$disk = Get-Disk -Number $disk.Number
if ($disk.PartitionStyle -eq "RAW") {
    Warn "这是一块全新的空盘：请在「磁盘管理」里初始化为 GPT 并新建 NTFS 卷，然后再运行一次本脚本"
    exit 0
}
$part = Get-Partition -DiskNumber $disk.Number | Where-Object Type -eq "Basic" | Sort-Object Size -Descending | Select-Object -First 1

$used = (Get-Volume | Where-Object DriveLetter).DriveLetter | ForEach-Object { "$_" }
$Letter = ""
if ($part.DriveLetter -and "$($part.DriveLetter)" -match "[A-Z]") { $Letter = "$($part.DriveLetter)" }
$steam = (Get-ItemProperty "HKCU:\Software\Valve\Steam" -ErrorAction SilentlyContinue).SteamPath
if (-not $Letter -and $steam) {
    $vdf = Join-Path $steam "steamapps\libraryfolders.vdf"
    if (Test-Path $vdf) {
        foreach ($m in [regex]::Matches((Get-Content $vdf -Raw), '"path"\s+"([A-Za-z]):\\\\SteamLibrary"')) {
            $l = $m.Groups[1].Value.ToUpper()
            if ($used -notcontains $l) { $Letter = $l; break }
        }
    }
}
if (-not $Letter) { $Letter = ([char[]](69..90) | ForEach-Object { "$_" } | Where-Object { $used -notcontains $_ } | Select-Object -First 1) }
if ("$($part.DriveLetter)" -ne $Letter) { Set-Partition -DiskNumber $disk.Number -PartitionNumber $part.PartitionNumber -NewDriveLetter $Letter }
Say "游戏盘：${Letter}:"

# Windows「快速启动」式关机其实是休眠：游戏盘仍挂在 Windows 里、内存里缓存着旧的文件系统。
# NAS 夜里会在电脑关机时用新母盘重建玩家盘，开机后 Windows 拿旧缓存写新盘会把盘写坏，所以关掉快速启动（不影响睡眠和休眠）。
$pw = "HKLM:\SYSTEM\CurrentControlSet\Control\Session Manager\Power"
if ((Get-ItemProperty $pw -ErrorAction SilentlyContinue).HiberbootEnabled -ne 0) {
    Set-ItemProperty $pw HiberbootEnabled 0 -Type DWord -ErrorAction SilentlyContinue
    Say "已关闭 Windows「快速启动」：它的关机其实是休眠，游戏盘会一直挂着，NAS 夜里更新这块盘时会把它写坏（开机会慢几秒）"
}

Update-HostStorageCache
try {
    $max = (Get-PartitionSupportedSize -DriveLetter $Letter -ErrorAction Stop).SizeMax
    if ($max -gt (Get-Partition -DriveLetter $Letter).Size + 1GB) {
        Resize-Partition -DriveLetter $Letter -Size $max -ErrorAction Stop
        Say ("已在线扩展到 {0:N0} GB" -f ($max / 1GB))
    }
} catch {
    # 盘能正常用，只是这次没法扩容（比如 Windows 认为卷需要检查）：提示一下，不中断
    Warn "这次没能把分区扩到最大（$($_.Exception.Message.Trim())）。不影响使用；以后在网页里扩容后再运行一次本脚本即可"
}

if ($Mcs -gt 1) {
    $dir = "$env:ProgramData\GameVault"
    New-Item -ItemType Directory -Force $dir | Out-Null
    [IO.File]::WriteAllText("$dir\gv-mcs.ps1", $GvMcs, (New-Object Text.UTF8Encoding $true))
    $act = New-ScheduledTaskAction -Execute "powershell.exe" -Argument "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$dir\gv-mcs.ps1`""
    $trg = @((New-ScheduledTaskTrigger -AtStartup), (New-ScheduledTaskTrigger -Once -At (Get-Date) -RepetitionInterval (New-TimeSpan -Minutes 5)))
    $trg[0].Delay = "PT1M"
    Register-ScheduledTask -TaskName "GameVault 多连接" -Action $act -Trigger $trg -User "SYSTEM" -RunLevel Highest -Force | Out-Null
    & "$dir\gv-mcs.ps1"
    $nc = (Get-IscsiSession | Where-Object TargetNodeAddress -eq $Iqn).NumberOfConnections
    if ($nc -gt 1) { Say "已开启 $nc 条并行连接" } else { Warn "多连接要重启电脑一次才生效（重启后自动开启）" }
} else {
    if (Get-ScheduledTask -TaskName "GameVault 多连接" -ErrorAction SilentlyContinue) {
        Unregister-ScheduledTask -TaskName "GameVault 多连接" -Confirm:$false
        Say "已关闭多连接计划任务"
    }
    # 旧版本开过多连接：在线移除附加连接（保留第一条，盘不会断开）
    $sid = (Get-IscsiSession | Where-Object TargetNodeAddress -eq $Iqn).SessionIdentifier
    if ($sid) {
        # 用 PowerShell 对象取连接 ID：iscsicli SessionList 的输出跟着系统语言变（中文是「连接 ID」）
        $cids = @(Get-IscsiSession -SessionIdentifier $sid -ErrorAction SilentlyContinue | Get-IscsiConnection -ErrorAction SilentlyContinue |
                  ForEach-Object ConnectionIdentifier)
        if ($cids.Count -gt 1) {
            foreach ($cid in $cids[1..($cids.Count - 1)]) { $null = iscsicli RemoveConnection $sid $cid 2>&1 }
            Say "已移除 $($cids.Count - 1) 条附加连接，现在是单连接"
        }
    }
}

Grant-SteamLib "${Letter}:\SteamLibrary"
$lib = "${Letter}:\SteamLibrary\steamapps"
$n = (Get-ChildItem $lib -Filter "appmanifest_*.acf" -ErrorAction SilentlyContinue).Count
$vol = Get-Volume -DriveLetter $Letter
Say ("卷标 {0}，容量 {1:N0} GB，可用 {2:N0} GB，Steam 游戏 {3} 款" -f $vol.FileSystemLabel, ($vol.Size / 1GB), ($vol.SizeRemaining / 1GB), $n)
$registered = $false
if ($steam -and (Test-Path (Join-Path $steam "steamapps\libraryfolders.vdf"))) {
    $registered = (Get-Content (Join-Path $steam "steamapps\libraryfolders.vdf") -Raw) -match [regex]::Escape("${Letter}:\\SteamLibrary")
}
if ($n -eq 0) {
    Write-Host ""
    Write-Host "这块盘上还没有 Steam 游戏。装游戏的方法：" -ForegroundColor Green
    Write-Host "  打开 Steam → 设置 → 存储空间 → 点上方的盘列表 → 添加驱动器 → 选 ${Letter}:" -ForegroundColor Green
    Write-Host "  以后装游戏时，安装位置选 ${Letter}: 就行" -ForegroundColor Green
}
if ($n -gt 0 -and -not $registered) { Warn "Steam 里还没有这个库：Steam → 设置 → 存储空间 → 添加驱动器 → 选 ${Letter}:\SteamLibrary" }
elseif ($n -gt 0) { Write-Host "Steam 库已登记，重启 Steam 就能看到全部游戏" -ForegroundColor Green }
Write-Host "战网 / 米哈游 / WeGame 等启动器：第一次在启动器里选「定位游戏」，指到 ${Letter}:\ 下对应文件夹" -ForegroundColor Green

# 玩家头像：用这台电脑上 Steam 客户端缓存的头像（Steam\config\avatarcache），只传给 NAS，不访问 Steam 网站
if ($AvatarUrl -and $AvatarToken) {
    try {
        $sp = (Get-ItemProperty "HKCU:\Software\Valve\Steam" -ErrorAction SilentlyContinue).SteamPath
        $steamId = $null
        if ($sp) {
            # 正在登录的账号优先，其次 loginusers.vdf 里标为最近 / 时间最新的账号
            $au = (Get-ItemProperty "HKCU:\Software\Valve\Steam\ActiveProcess" -ErrorAction SilentlyContinue).ActiveUser
            if ($au -and [int64]$au -gt 0) { $steamId = [string](76561197960265728 + [int64]$au) }
            $lu = Join-Path $sp "config\loginusers.vdf"
            if ((-not $steamId -or -not (Test-Path (Join-Path $sp "config\avatarcache\$steamId.png"))) -and (Test-Path $lu)) {
                $best = $null; $bestTs = -1
                foreach ($m in [regex]::Matches((Get-Content $lu -Raw -Encoding UTF8), '"(7656\d{13})"\s*\{([^}]*)\}')) {
                    $body = $m.Groups[2].Value
                    $ts = 0; if ($body -match '"timestamp"\s+"(\d+)"') { $ts = [int64]$Matches[1] }
                    if ($body -match '"MostRecent"\s+"1"') { $ts += 1e12 }
                    if ($ts -gt $bestTs -and (Test-Path (Join-Path $sp "config\avatarcache\$($m.Groups[1].Value).png"))) { $best = $m.Groups[1].Value; $bestTs = $ts }
                }
                if ($best) { $steamId = $best }
            }
        }
        $f = if ($steamId) { Join-Path $sp "config\avatarcache\$steamId.png" } else { "" }
        if ($f -and (Test-Path $f) -and (Get-Item $f).Length -lt 512KB) {
            [Net.WebRequest]::DefaultWebProxy = New-Object Net.WebProxy
            $b = @{ token = $AvatarToken; image = [Convert]::ToBase64String([IO.File]::ReadAllBytes($f)) } | ConvertTo-Json -Compress
            $null = Invoke-RestMethod -Uri $AvatarUrl -Method Post -ContentType "application/json" -Body ([Text.Encoding]::UTF8.GetBytes($b)) -TimeoutSec 20 -UseBasicParsing
            Say "已把这台电脑的 Steam 头像设为 $Player 在 GameVault 里的头像"
        }
    } catch {}
}
'''


# 选 NAS 地址：优先用和这台电脑在同一网段、能直接连通的那个（连接脚本和体检脚本共用）
PICK_PORTAL = r'''function Ip2N([string]$ip) { $b = ([Net.IPAddress]::Parse($ip)).GetAddressBytes(); [uint64]$b[0] * 16777216 + [uint64]$b[1] * 65536 + [uint64]$b[2] * 256 + [uint64]$b[3] }
function SameNet([string]$a, [string]$b, [int]$len) {
    if ($len -le 0 -or $len -gt 32) { return $false }
    $blk = [uint64][math]::Pow(2, 32 - $len)
    return [math]::Floor((Ip2N $a) / $blk) -eq [math]::Floor((Ip2N $b) / $blk)
}
function CanReachPort([string]$ip, [int]$port) {
    $c = New-Object Net.Sockets.TcpClient
    try { return ($c.ConnectAsync($ip, $port).Wait(2000) -and $c.Connected) } catch { return $false } finally { $c.Close() }
}
# 第一次配对前这块盘还没导出，NAS 上的 3260 可能根本没人监听：这时用配对用的网页端口判断通不通
function CanReach([string]$ip) {
    if (CanReachPort $ip 3260) { return $true }
    if ($PairUrl -and $PairUrl -match ':(\d+)/') { return (CanReachPort $ip ([int]$Matches[1])) }
    return $false
}
$localIps = @(Get-NetIPAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue | Where-Object { $_.IPAddress -notlike "127.*" -and $_.IPAddress -notlike "169.254.*" })
$best = $null
foreach ($n in (@($Portal) + @($NasIps | Where-Object { $_ -ne $Portal }))) {
    foreach ($l in $localIps) {
        if ((SameNet $n $l.IPAddress $l.PrefixLength) -and (CanReach $n)) { $best = $n; break }
    }
    if ($best) { break }
}
'''

# Steam 库目录要让普通用户能写：Steam 不以管理员身份运行（UAC 下管理员组是「仅拒绝」），
# 只给了 SYSTEM / Administrators 的目录（比如以前出过错的 steamapps\downloading）会让下载报「磁盘写入错误」
GRANT_FN = r'''
function HasUserWrite([string]$p) {
    try { $acl = Get-Acl -LiteralPath $p } catch { return $true }
    $mod = [Security.AccessControl.FileSystemRights]::Modify
    foreach ($r in $acl.GetAccessRules($true, $true, [Security.Principal.SecurityIdentifier])) {
        if ($r.AccessControlType -eq "Allow" -and @("S-1-5-11", "S-1-5-32-545", "S-1-1-0") -contains $r.IdentityReference.Value -and ($r.FileSystemRights -band $mod) -eq $mod) { return $true }
    }
    return $false
}
function Grant-SteamLib([string]$lib) {
    $sa = Join-Path $lib "steamapps"
    if (-not (Test-Path -LiteralPath $sa)) { return }
    $dirs = @($lib, $sa) + @(Get-ChildItem -LiteralPath $sa -Directory -ErrorAction SilentlyContinue | ForEach-Object FullName) +
            @(Get-ChildItem -LiteralPath (Join-Path $sa "common") -Directory -ErrorAction SilentlyContinue | ForEach-Object FullName)
    $fixed = 0
    foreach ($d in $dirs) {
        if (HasUserWrite $d) { continue }
        if ($fixed -eq 0) { Write-Host "[GameVault] 修复 Steam 库目录权限（第一次可能要几分钟）" -ForegroundColor Cyan }
        $null = icacls $d /grant "*S-1-5-11:(OI)(CI)M" /T /C /Q 2>&1
        $fixed++
    }
    if ($fixed) { Write-Host "[GameVault] 已修复 $fixed 个目录的权限：Steam 能正常写入了" -ForegroundColor Cyan }
}
'''


def _ps_str(s: str) -> str:
    """把任意文本变成 PowerShell 表达式。

    不用单引号转义：PowerShell 把 ‘ ’ ‚ ‛ 也当作单引号，玩家名之类的自由文本可以借此逃出字符串。
    一律 Base64 编码，脚本运行时再解码，内容里有什么字符都不会被当成代码。"""
    b64 = base64.b64encode((s or "").encode("utf-8")).decode("ascii")
    return f"([Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('{b64}')))"


def build_cmd(player: str, iqn: str, portal: str, nas_ips, mcs: int = 8, chap_user: str = "", chap_pass: str = "",
              clean_fnos: bool = False, iqn_prefix: str = "", pair_url: str = "", pair_token: str = "",
              avatar_url: str = "", avatar_token: str = "") -> str:
    mcs = max(1, min(8, int(mcs)))
    gv = GV_MCS.replace("__MCS__", str(mcs)).replace("__PREFIX__", iqn_prefix)
    head = "\n".join([
        f"$Player = {_ps_str(player)}",
        f"$Iqn = {_ps_str(iqn)}",
        f"$Portal = {_ps_str(portal)}",
        "$NasIps = @(" + ",".join(_ps_str(i) for i in nas_ips) + ")",
        f"$Mcs = {mcs}",
        f"$ChapUser = {_ps_str(chap_user)}",
        f"$ChapPass = {_ps_str(chap_pass)}",
        f"$CleanFnos = ${'true' if clean_fnos else 'false'}",
        f"$PairUrl = {_ps_str(pair_url)}",
        f"$PairToken = {_ps_str(pair_token)}",
        f"$IqnPrefix = {_ps_str(iqn_prefix)}",
        f"$AvatarUrl = {_ps_str(avatar_url)}",
        f"$AvatarToken = {_ps_str(avatar_token)}",
        "$GvMcs = @'\n" + gv + "'@",
    ])
    return _wrap(head + "\n" + GRANT_FN + PS_BODY.replace("__PICK__", PICK_PORTAL))


DISCONNECT_BODY = r'''
$ErrorActionPreference = "Continue"
function Say($m) { Write-Host ("[GameVault] " + $m) -ForegroundColor Cyan }
$s = @(Get-IscsiSession -ErrorAction SilentlyContinue | Where-Object TargetNodeAddress -eq $Iqn)
if ($s.Count -eq 0) {
    Say "这台电脑没有连着这块盘，不用断开"
    exit 0
}
$d = $s | Get-Disk -ErrorAction SilentlyContinue | Select-Object -First 1
$letters = @(if ($d) { Get-Partition -DiskNumber $d.Number -ErrorAction SilentlyContinue | Where-Object DriveLetter | ForEach-Object { "$($_.DriveLetter)" } })
# 只有这块盘登记成了 Steam 游戏库、而 Steam 又开着时才要求先退出 Steam（正在下载 / 运行的游戏会被打断）
$steam = (Get-ItemProperty "HKCU:\Software\Valve\Steam" -ErrorAction SilentlyContinue).SteamPath
$vdf = if ($steam) { Join-Path $steam "steamapps\libraryfolders.vdf" } else { "" }
$inSteam = $false
if ($vdf -and (Test-Path $vdf)) {
    $txt = Get-Content $vdf -Raw
    foreach ($l in $letters) { if ($txt -match ('"path"\s+"' + $l + ':')) { $inSteam = $true } }
}
if ($inSteam -and (Get-Process steam -ErrorAction SilentlyContinue)) {
    Write-Host "Steam 还开着：请先完全退出 Steam（任务栏右下角 Steam 图标 → 右键 → 退出），再运行一次" -ForegroundColor Yellow
    exit 1
}
if ($d) {
    foreach ($p in (Get-Partition -DiskNumber $d.Number -ErrorAction SilentlyContinue | Where-Object DriveLetter)) {
        Write-VolumeCache -DriveLetter $p.DriveLetter -ErrorAction SilentlyContinue
    }
    Set-Disk -Number $d.Number -IsOffline $true -ErrorAction SilentlyContinue
}
foreach ($x in $s) { Unregister-IscsiSession -SessionIdentifier $x.SessionIdentifier -ErrorAction SilentlyContinue }
Disconnect-IscsiTarget -NodeAddress $Iqn -Confirm:$false -ErrorAction SilentlyContinue
Start-Sleep 1
if (Get-IscsiSession -ErrorAction SilentlyContinue | Where-Object TargetNodeAddress -eq $Iqn) {
    Write-Host "没断开：关掉正在用这块盘的程序后再运行一次" -ForegroundColor Red
    exit 1
}
Write-Host "[GameVault] 已安全断开，以后开机也不会再自动连接。回到 GameVault 网页继续下一步" -ForegroundColor Green
'''


def build_disconnect(iqn: str) -> str:
    """安全断开一块盘：先把缓存写回、让磁盘脱机，再取消开机自动连接并断开。"""
    return _wrap(f"$Iqn = {_ps_str(iqn)}\n" + DISCONNECT_BODY)


STEAMFIX_BODY = r"""
$ErrorActionPreference = "Continue"
function Say($m) { Write-Host ("[GameVault] " + $m) -ForegroundColor Cyan }
$steam = (Get-ItemProperty "HKCU:\Software\Valve\Steam" -ErrorAction SilentlyContinue).SteamPath
if (-not $steam) { $steam = (Get-ItemProperty "HKLM:\SOFTWARE\WOW6432Node\Valve\Steam" -ErrorAction SilentlyContinue).InstallPath }
if (-not $steam -or -not (Test-Path $steam)) { Write-Host "这台电脑上没找到 Steam" -ForegroundColor Red; exit 1 }
$steam = $steam -replace "/", "\"
$exe = Join-Path $steam "steam.exe"

# 1. 先退出 Steam：它开着时会把游戏记录文件写回去，改了也白改
$wasRunning = [bool](Get-Process steam -ErrorAction SilentlyContinue)
if ($wasRunning) {
    Say "正在退出 Steam（正在下载的内容会暂停，修完会自动重新打开）"
    Start-Process $exe -ArgumentList "-shutdown"
    for ($i = 0; $i -lt 90 -and (Get-Process steam -ErrorAction SilentlyContinue); $i++) { Start-Sleep 1 }
    if (Get-Process steam -ErrorAction SilentlyContinue) {
        Write-Host "Steam 没有退出：请手动完全退出 Steam（任务栏右下角 Steam 图标 → 右键 → 退出），再运行一次" -ForegroundColor Red
        exit 1
    }
}

# 2. 从 Steam 下载日志里找被拒绝的组件：合并时从别的玩家那里带过来、这个账号没有权限的那种
$bad = @{}
foreach ($f in @("content_log.txt", "content_log.previous.txt")) {
    $p = Join-Path $steam "logs\$f"
    if (-not (Test-Path $p)) { continue }
    $txt = Get-Content $p -Raw -ErrorAction SilentlyContinue
    foreach ($m in [regex]::Matches("$txt", "App: (\d+), Depot: (\d+)[^\r\n]*Access Denied")) {
        $app = $m.Groups[1].Value
        if (-not $bad.ContainsKey($app)) { $bad[$app] = New-Object "System.Collections.Generic.HashSet[string]" }
        $null = $bad[$app].Add($m.Groups[2].Value)
    }
}

# 3. 所有 Steam 库
$libs = @($steam)
$vdf = Join-Path $steam "steamapps\libraryfolders.vdf"
if (Test-Path $vdf) {
    foreach ($m in [regex]::Matches((Get-Content $vdf -Raw), '"path"\s+"([^"]+)"')) { $libs += ($m.Groups[1].Value -replace "\\\\", "\") }
}
$libs = @($libs | Select-Object -Unique)

function Strip([string]$path, $drop) {
    $lines = [IO.File]::ReadAllLines($path)
    $out = New-Object "System.Collections.Generic.List[string]"
    $removed = @(); $in = $false; $depth = 0; $i = 0
    while ($i -lt $lines.Count) {
        $t = $lines[$i].Trim()
        if (-not $in -and $t -eq '"InstalledDepots"') { $in = $true; $depth = 0 }
        elseif ($in) {
            if ($t -eq "{") { $depth++ }
            elseif ($t -eq "}") { $depth--; if ($depth -eq 0) { $in = $false } }
            elseif ($depth -eq 1 -and $t -match '^"(\d+)"$' -and $drop.Contains($Matches[1]) -and ($i + 1) -lt $lines.Count -and $lines[$i + 1].Trim() -eq "{") {
                $removed += $Matches[1]
                $j = $i + 2; $d = 1
                while ($j -lt $lines.Count -and $d -gt 0) { $tt = $lines[$j].Trim(); if ($tt -eq "{") { $d++ } elseif ($tt -eq "}") { $d-- }; $j++ }
                $i = $j
                continue
            }
        }
        $out.Add($lines[$i]); $i++
    }
    if ($removed.Count -gt 0) {
        Copy-Item -LiteralPath $path -Destination "$path.gv-bak" -Force
        [IO.File]::WriteAllLines($path, $out, (New-Object Text.UTF8Encoding $false))
    }
    return $removed
}

$fixedGames = 0
foreach ($lib in $libs) {
    foreach ($app in $bad.Keys) {
        $acf = Join-Path $lib "steamapps\appmanifest_$app.acf"
        if (-not (Test-Path -LiteralPath $acf)) { continue }
        $r = @(Strip $acf $bad[$app])
        if ($r.Count -gt 0) {
            $name = if ((Get-Content -LiteralPath $acf -Raw) -match '"name"\s+"([^"]+)"') { $Matches[1] } else { "游戏 $app" }
            Say "$name：去掉了这个账号没有权限的组件 $($r -join ', ')（原文件备份为 .gv-bak）"
            $fixedGames++
        }
    }
    # GameVault 的盘（iSCSI 连接的）顺手检查目录权限
    if ($lib -match "^([A-Za-z]):") {
        $bus = (Get-Partition -DriveLetter $Matches[1] -ErrorAction SilentlyContinue | Get-Disk -ErrorAction SilentlyContinue).BusType
        if ("$bus" -eq "iSCSI") { Grant-SteamLib $lib }
    }
}
if ($fixedGames -eq 0) { Say "没发现被拒绝的组件。如果某个游戏仍然下载不了，先在 Steam 里让它下载一次、看到报错后再运行本脚本" }

if ($wasRunning -or $fixedGames -gt 0) {
    Say "重新打开 Steam"
    # 用资源管理器打开，Steam 以普通权限运行（直接从管理员窗口启动会让 Steam 也变成管理员）
    Start-Process explorer.exe -ArgumentList "`"$exe`""
}
Write-Host "[GameVault] 修复完成" -ForegroundColor Green
"""


def build_steamfix() -> str:
    """修复 Steam「没有互联网连接」：去掉游戏记录里这个账号没有权限的组件，并修复 Steam 库目录权限。"""
    return _wrap(GRANT_FN + STEAMFIX_BODY)


CHECK_BODY = r"""
$ErrorActionPreference = "Stop"
function Say($m) { Write-Host ("[GameVault] " + $m) -ForegroundColor Cyan }
function Warn($m) { Write-Host ("[GameVault] " + $m) -ForegroundColor Yellow }
[Net.WebRequest]::DefaultWebProxy = New-Object Net.WebProxy
function Post($url, $obj) {
    $b = $obj | ConvertTo-Json -Compress
    return Invoke-RestMethod -Uri $url -Method Post -ContentType "application/json" -Body ([Text.Encoding]::UTF8.GetBytes($b)) -TimeoutSec 60 -UseBasicParsing
}
function Report($stage, $code, $log) {
    try { $null = Post $ReportUrl @{ token = $Token; stage = $stage; exit_code = $code; log = $log } }
    catch { Warn "没能把结果传回 NAS：$($_.Exception.Message)" }
}

Set-Service MSiSCSI -StartupType Automatic
Start-Service MSiSCSI
__PICK__
if ($best -and $best -ne $Portal) {
    $PairUrl = $PairUrl.Replace("//${Portal}:", "//${best}:"); $ReportUrl = $ReportUrl.Replace("//${Portal}:", "//${best}:")
    $Portal = $best
}

$ini = (Get-InitiatorPort -ErrorAction SilentlyContinue | Where-Object ConnectionType -eq "iSCSI" | Select-Object -First 1).NodeAddress
if (-not $ini) { $ini = (Get-CimInstance -Namespace root\wmi -ClassName MSiSCSIInitiator_MethodClass -ErrorAction SilentlyContinue).iSCSINodeName }
if (-not $ini) { Write-Host "读不到这台电脑的 iSCSI 标识，请重启电脑后再运行一次" -ForegroundColor Red; exit 1 }
Say "向 NAS 登记这台电脑（$ini）"
try { $r = Post $PairUrl @{ token = $Token; initiator = $ini } }
catch {
    $msg = "$($_.ErrorDetails.Message)"
    try { $msg = ($msg | ConvertFrom-Json).error } catch {}
    if (-not $msg) { $msg = $_.Exception.Message }
    Write-Host "登记失败：$msg" -ForegroundColor Red
    exit 1
}
$Iqn = $r.iqn

$hadPortal = [bool](Get-IscsiTargetPortal -ErrorAction SilentlyContinue | Where-Object TargetPortalAddress -eq $Portal)
if (-not $hadPortal) { New-IscsiTargetPortal -TargetPortalAddress $Portal | Out-Null }
Update-IscsiTargetPortal -TargetPortalAddress $Portal -ErrorAction SilentlyContinue | Out-Null

$disk = $null; $code = -1; $log = ""
try {
    # 不设成开机自动连接：体检完就断开
    $a = @{ NodeAddress = $Iqn; TargetPortalAddress = $Portal; IsPersistent = $false; AuthenticationType = "ONEWAYCHAP"; ChapUsername = $ChapUser; ChapSecret = $ChapPass }
    $job = Start-Job -ScriptBlock { param($a) Connect-IscsiTarget @a | Out-Null } -ArgumentList $a
    if (-not (Wait-Job $job -Timeout 90)) { Stop-Job $job -ErrorAction SilentlyContinue }
    Remove-Job $job -Force -ErrorAction SilentlyContinue
    for ($i = 0; $i -lt 30 -and -not $disk; $i++) {
        Start-Sleep 1
        $disk = Get-IscsiSession -ErrorAction SilentlyContinue | Where-Object TargetNodeAddress -eq $Iqn | Get-Disk -ErrorAction SilentlyContinue
    }
    if (-not $disk) { throw "连不上体检副本（90 秒内没看到磁盘）" }
    if ($disk.IsOffline) { Set-Disk -Number $disk.Number -IsOffline $false }
    if ($disk.IsReadOnly) { Set-Disk -Number $disk.Number -IsReadOnly $false }
    $part = Get-Partition -DiskNumber $disk.Number | Where-Object Type -eq "Basic" | Sort-Object Size -Descending | Select-Object -First 1
    if (-not $part) { throw "副本上没有找到 NTFS 分区" }
    if (-not $part.DriveLetter -or "$($part.DriveLetter)" -notmatch "[A-Z]") {
        Add-PartitionAccessPath -DiskNumber $disk.Number -PartitionNumber $part.PartitionNumber -AssignDriveLetter
        $part = Get-Partition -DiskNumber $disk.Number -PartitionNumber $part.PartitionNumber
    }
    $L = "$($part.DriveLetter)"
    Say "母盘副本已挂到 ${L}:，开始 chkdsk。2 TB 的游戏盘大约要 5 到 30 分钟，期间不要关这个窗口"
    Report "running" $null ""
    $out = Join-Path $env:TEMP "gv-chkdsk.txt"
    cmd /c "chcp 65001 >nul & chkdsk ${L}: /f /x > `"$out`" 2>&1"
    $code = $LASTEXITCODE
    $log = (Get-Content $out -Encoding UTF8 -Tail 80 -ErrorAction SilentlyContinue) -join "`n"
    Remove-Item $out -ErrorAction SilentlyContinue
} catch {
    $log = "出错：" + $_.Exception.Message
    $code = -1
} finally {
    if ($disk) { Set-Disk -Number $disk.Number -IsOffline $true -ErrorAction SilentlyContinue }
    Disconnect-IscsiTarget -NodeAddress $Iqn -Confirm:$false -ErrorAction SilentlyContinue
    if (-not $hadPortal) { Remove-IscsiTargetPortal -TargetPortalAddress $Portal -Confirm:$false -ErrorAction SilentlyContinue }
}
Report "done" $code $log
Write-Host ""
if ($code -eq 0 -or $code -eq 2) { Write-Host "[GameVault] 体检完成：母盘没有发现问题" -ForegroundColor Green; exit 0 }
if ($code -eq 1) { Write-Host "[GameVault] 体检完成：发现并修好了错误（修在副本上，母盘没动）。回到 GameVault 网页，决定要不要用修好的副本替换母盘" -ForegroundColor Yellow; exit 0 }
Write-Host "[GameVault] 体检没完成：$log" -ForegroundColor Red
exit 1
"""


def build_check(portal: str, nas_ips, pair_url: str, report_url: str, token: str, chap_user: str, chap_pass: str) -> str:
    """母盘体检：把母盘的副本临时连到这台电脑，跑 chkdsk /f，把结果传回 NAS，再断开。"""
    head = "\n".join([
        f"$Portal = {_ps_str(portal)}",
        "$NasIps = @(" + ",".join(_ps_str(i) for i in nas_ips) + ")",
        f"$PairUrl = {_ps_str(pair_url)}",
        f"$ReportUrl = {_ps_str(report_url)}",
        f"$Token = {_ps_str(token)}",
        f"$ChapUser = {_ps_str(chap_user)}",
        f"$ChapPass = {_ps_str(chap_pass)}",
    ])
    return _wrap(head + "\n" + CHECK_BODY.replace("__PICK__", PICK_PORTAL))


def _wrap(ps: str) -> str:
    # 批处理部分只用 ASCII；PowerShell 部分按 UTF-8 读出来执行
    bat = "\r\n".join([
        "@echo off",
        "rem GameVault one-click connect. Double-click to run (asks for admin).",
        "net session >nul 2>&1 || (powershell -NoProfile -Command \"Start-Process -Verb RunAs -FilePath '%~f0'\" & exit /b)",
        "powershell -NoProfile -ExecutionPolicy Bypass -Command \"$s=[IO.File]::ReadAllText('%~f0',[Text.Encoding]::UTF8); "
        "iex $s.Substring($s.IndexOf('#GV'+'-PS-BEGIN'))\"",
        # 成功：给 20 秒看结果后自动关；出错：停住等按键，方便看报错
        "if errorlevel 1 (pause) else (timeout /t 20)",
        "exit /b",
        "#GV-PS-BEGIN",
    ])
    body = ps.replace("\r\n", "\n").replace("\n", "\r\n")
    return bat + "\r\n" + body


def safe_filename(player: str, suffix: str = "") -> str:
    """下载文件名（可以带中文，响应头里另给一个 ASCII 版本）。"""
    # 只留字母（含中文）、数字、_ 和 -：批处理里 ' & % ^ 之类的字符会出问题
    name = re.sub(r"[^\w-]", "_", player or "player").strip("_")[:32] or "player"
    return f"GameVault-{name}{'-' + suffix if suffix else ''}.cmd"


# ---------------------------------------------------------------- 性能测试
# 只读：直接读游戏盘上的游戏文件（不碰空白区域：ZFS 上没写过的地方读出来是 0、不经过硬盘，会把成绩虚抬）。
# 不经过 Windows 缓存（FILE_FLAG_NO_BUFFERING），每次读单独计时。
PERF_CS = r'''
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Net;
using System.Net.Sockets;
using System.Runtime.InteropServices;
using System.Threading;
using Microsoft.Win32.SafeHandles;

public class GvStat {
    public double Mbs; public double Iops; public double P50; public double P90; public double P99; public double Max; public double Avg;
    public int Over50; public int Over100; public long Ops; public double BytesMb; public double Secs;
}

public static class GvBench {
    [DllImport("kernel32.dll", SetLastError = true, CharSet = CharSet.Unicode)]
    static extern SafeFileHandle CreateFileW(string name, uint access, uint share, IntPtr sa, uint disp, uint flags, IntPtr tmpl);
    [DllImport("kernel32.dll", SetLastError = true)]
    static extern bool ReadFile(SafeFileHandle h, IntPtr buf, int n, out int read, IntPtr ov);
    [DllImport("kernel32.dll", SetLastError = true)]
    static extern bool SetFilePointerEx(SafeFileHandle h, long dist, out long newPos, uint method);
    [DllImport("kernel32.dll", SetLastError = true)]
    static extern IntPtr VirtualAlloc(IntPtr addr, UIntPtr size, uint type, uint protect);
    [DllImport("kernel32.dll", SetLastError = true)]
    static extern bool VirtualFree(IntPtr addr, UIntPtr size, uint type);

    const long ALIGN = 4096;
    public static string[] Files = new string[0];
    public static long[] Sizes = new long[0];
    static long[] cum = new long[0];
    static long total;
    static int[] seqIdx = new int[0];
    static long[] seqDone = new long[0];
    static int seqNext;
    static long hotNext;
    static List<int> hotF = new List<int>();
    static List<long> hotO = new List<long>();
    public static string LastError = "";

    public static int Collect(string root, long minBytes, int maxFiles, int maxSeconds) {
        var files = new List<string>();
        var sizes = new List<long>();
        var sw = Stopwatch.StartNew();
        var stack = new Stack<DirectoryInfo>();
        stack.Push(new DirectoryInfo(root));
        int seen = 0;
        while (stack.Count > 0 && files.Count < maxFiles && sw.Elapsed.TotalSeconds < maxSeconds && seen < 400000) {
            DirectoryInfo d = stack.Pop();
            FileSystemInfo[] items;
            try { items = d.GetFileSystemInfos(); } catch { continue; }
            foreach (FileSystemInfo it in items) {
                seen++;
                FileAttributes a = it.Attributes;
                if ((a & (FileAttributes.ReparsePoint | FileAttributes.Offline)) != 0) continue;
                if ((a & FileAttributes.Directory) != 0) {
                    if (it.Name.StartsWith("$") || it.Name == "System Volume Information") continue;
                    stack.Push((DirectoryInfo)it);
                    continue;
                }
                // 压缩 / 稀疏 / 加密的文件读起来不走正常路径，跳过（Windows 压缩过的文件是 ReparsePoint，上面已跳过）
                if ((a & (FileAttributes.Compressed | FileAttributes.SparseFile | FileAttributes.Encrypted)) != 0) continue;
                FileInfo fi = (FileInfo)it;
                if (fi.Length >= minBytes) {
                    files.Add(fi.FullName);
                    sizes.Add(fi.Length);
                    if (files.Count >= maxFiles) break;
                }
            }
        }
        Files = files.ToArray();
        Sizes = sizes.ToArray();
        cum = new long[Sizes.Length];
        total = 0;
        for (int i = 0; i < Sizes.Length; i++) { total += Sizes[i]; cum[i] = total; }
        // 顺序读用的文件：大文件打乱顺序，每次测都读到不同的游戏（多半不在 NAS 缓存里）
        var big = new List<int>();
        for (int i = 0; i < Sizes.Length; i++) if (Sizes[i] >= 256L * 1048576) big.Add(i);
        if (big.Count < 8) { big.Clear(); for (int i = 0; i < Sizes.Length; i++) big.Add(i); }
        var rnd = new Random();
        for (int i = big.Count - 1; i > 0; i--) { int j = rnd.Next(i + 1); int t = big[i]; big[i] = big[j]; big[j] = t; }
        seqIdx = big.ToArray();
        return Files.Length;
    }

    public static double TotalGb() { return total / 1073741824.0; }

    static SafeFileHandle Open(string path) {
        // 共享读写删：Steam 开着也能测；只申请读权限
        SafeFileHandle h = CreateFileW("\\\\?\\" + path, 0x80000000, 7, IntPtr.Zero, 3, 0x20000000, IntPtr.Zero);
        if (h.IsInvalid) { LastError = path + " 打不开（" + Marshal.GetLastWin32Error() + "）"; h.Dispose(); return null; }
        return h;
    }

    static bool ReadAt(SafeFileHandle h, long off, IntPtr buf, int n, out int got) {
        long np;
        got = 0;
        if (!SetFilePointerEx(h, off, out np, 0)) return false;
        return ReadFile(h, buf, n, out got, IntPtr.Zero);
    }

    class Acc { public List<float> L = new List<float>(); public long Bytes; }

    delegate void Work(Acc acc, double stopAt, Stopwatch sw, int tid);

    static GvStat Run(int threads, double secs, Work w) {
        var accs = new Acc[threads];
        var ts = new Thread[threads];
        var sw = Stopwatch.StartNew();
        for (int i = 0; i < threads; i++) {
            int tid = i;
            accs[tid] = new Acc();
            ts[tid] = new Thread(() => { try { w(accs[tid], secs, sw, tid); } catch (Exception e) { LastError = e.Message; } });
            ts[tid].IsBackground = true;
            ts[tid].Start();
        }
        foreach (Thread t in ts) t.Join();
        double el = sw.Elapsed.TotalSeconds;
        var all = new List<float>();
        long bytes = 0;
        foreach (Acc a in accs) { all.AddRange(a.L); bytes += a.Bytes; }
        return Stats(all, bytes, el);
    }

    static GvStat Stats(List<float> l, long bytes, double secs) {
        var st = new GvStat();
        st.Ops = l.Count; st.Secs = secs; st.BytesMb = bytes / 1048576.0;
        if (secs > 0) { st.Mbs = st.BytesMb / secs; st.Iops = l.Count / secs; }
        if (l.Count == 0) return st;
        l.Sort();
        double sum = 0;
        foreach (float x in l) { sum += x; if (x > 50) st.Over50++; if (x > 100) st.Over100++; }
        st.Avg = sum / l.Count;
        st.P50 = l[(int)(l.Count * 0.5)];
        st.P90 = l[Math.Min(l.Count - 1, (int)(l.Count * 0.9))];
        st.P99 = l[Math.Min(l.Count - 1, (int)(l.Count * 0.99))];
        st.Max = l[l.Count - 1];
        return st;
    }

    // 顺序读：每个线程整文件从头读到尾，读完换下一个
    public static GvStat Seq(int threads, int bs, double secs) {
        seqNext = -1;
        seqDone = new long[seqIdx.Length];
        return Run(threads, secs, (acc, stopAt, sw, tid) => {
            IntPtr buf = VirtualAlloc(IntPtr.Zero, (UIntPtr)bs, 0x3000, 0x04);
            try {
                while (sw.Elapsed.TotalSeconds < stopAt) {
                    int k = Interlocked.Increment(ref seqNext);
                    if (k >= seqIdx.Length) break;
                    using (SafeFileHandle h = Open(Files[seqIdx[k]])) {
                        if (h == null) continue;
                        long off = 0;
                        while (sw.Elapsed.TotalSeconds < stopAt) {
                            int got;
                            double t0 = sw.Elapsed.TotalMilliseconds;
                            if (!ReadAt(h, off, buf, bs, out got)) { LastError = "读取失败（" + Marshal.GetLastWin32Error() + "）"; break; }
                            acc.L.Add((float)(sw.Elapsed.TotalMilliseconds - t0));
                            if (got <= 0) break;
                            acc.Bytes += got; off += got; seqDone[k] = off;
                            if (got < bs) break;
                        }
                    }
                }
            } finally { VirtualFree(buf, UIntPtr.Zero, 0x8000); }
        });
    }

    // 重读：顺序读刚读过的前 limit 字节（这时数据在 NAS 内存缓存里），反复读
    public static GvStat Hot(int threads, int bs, double secs, long limit) {
        var segF = new List<int>(); var segO = new List<long>();
        long have = 0;
        for (int k = 0; k < seqIdx.Length && have < limit; k++) {
            for (long o = 0; o + bs <= seqDone[k] && have < limit; o += bs) { segF.Add(seqIdx[k]); segO.Add(o); have += bs; }
        }
        hotF = segF; hotO = segO;
        if (segF.Count == 0) return new GvStat();
        hotNext = -1;
        int n = segF.Count;
        return Run(threads, secs, (acc, stopAt, sw, tid) => {
            IntPtr buf = VirtualAlloc(IntPtr.Zero, (UIntPtr)bs, 0x3000, 0x04);
            var hs = new Dictionary<int, SafeFileHandle>();
            try {
                while (sw.Elapsed.TotalSeconds < stopAt) {
                    int i = (int)(Interlocked.Increment(ref hotNext) % n);
                    SafeFileHandle h;
                    if (!hs.TryGetValue(segF[i], out h)) { h = Open(Files[segF[i]]); if (h == null) break; hs[segF[i]] = h; }
                    int got;
                    double t0 = sw.Elapsed.TotalMilliseconds;
                    if (!ReadAt(h, segO[i], buf, bs, out got) || got <= 0) break;
                    acc.L.Add((float)(sw.Elapsed.TotalMilliseconds - t0));
                    acc.Bytes += got;
                }
            } finally {
                foreach (SafeFileHandle h in hs.Values) h.Dispose();
                VirtualFree(buf, UIntPtr.Zero, 0x8000);
            }
        });
    }

    // 已缓存数据上的随机读：只在 Hot 读过的那段里随机挑位置（常玩的游戏就是这种情况）
    public static GvStat HotRand(int threads, int bs, double secs, int seed) {
        int n = hotF.Count;
        if (n == 0) return new GvStat();
        int seg = 1048576;
        return Run(threads, secs, (acc, stopAt, sw, tid) => {
            var rnd = new Random(seed + tid * 7919);
            IntPtr buf = VirtualAlloc(IntPtr.Zero, (UIntPtr)bs, 0x3000, 0x04);
            var hs = new Dictionary<int, SafeFileHandle>();
            try {
                while (sw.Elapsed.TotalSeconds < stopAt) {
                    int i = rnd.Next(n);
                    long off = hotO[i] + (long)rnd.Next(Math.Max(1, (seg - bs) / (int)ALIGN)) * ALIGN;
                    SafeFileHandle h;
                    if (!hs.TryGetValue(hotF[i], out h)) { h = Open(Files[hotF[i]]); if (h == null) break; hs[hotF[i]] = h; }
                    int got;
                    double t0 = sw.Elapsed.TotalMilliseconds;
                    if (!ReadAt(h, off, buf, bs, out got) || got <= 0) break;
                    acc.L.Add((float)(sw.Elapsed.TotalMilliseconds - t0));
                    acc.Bytes += got;
                }
            } finally {
                foreach (SafeFileHandle h in hs.Values) h.Dispose();
                VirtualFree(buf, UIntPtr.Zero, 0x8000);
            }
        });
    }

    // 随机读：按文件大小加权随机挑文件、随机挑 4 KB 对齐的位置
    public static GvStat Rand(int threads, int bs, double secs, int seed) {
        if (total <= 0) return new GvStat();
        return Run(threads, secs, (acc, stopAt, sw, tid) => {
            var rnd = new Random(seed + tid * 7919);
            IntPtr buf = VirtualAlloc(IntPtr.Zero, (UIntPtr)bs, 0x3000, 0x04);
            var hs = new Dictionary<int, SafeFileHandle>();
            try {
                while (sw.Elapsed.TotalSeconds < stopAt) {
                    long x = (long)(rnd.NextDouble() * total);
                    int idx = Array.BinarySearch(cum, x);
                    idx = idx < 0 ? ~idx : idx + 1;
                    if (idx >= Sizes.Length) idx = Sizes.Length - 1;
                    long slots = (Sizes[idx] - bs) / ALIGN;
                    if (slots <= 0) continue;
                    long off = (long)(rnd.NextDouble() * slots) * ALIGN;
                    SafeFileHandle h;
                    if (!hs.TryGetValue(idx, out h)) {
                        if (hs.Count >= 400) { foreach (SafeFileHandle c in hs.Values) c.Dispose(); hs.Clear(); }
                        h = Open(Files[idx]);
                        if (h == null) continue;
                        hs[idx] = h;
                    }
                    int got;
                    double t0 = sw.Elapsed.TotalMilliseconds;
                    if (!ReadAt(h, off, buf, bs, out got)) { LastError = "读取失败（" + Marshal.GetLastWin32Error() + "）"; break; }
                    acc.L.Add((float)(sw.Elapsed.TotalMilliseconds - t0));
                    acc.Bytes += got;
                }
            } finally {
                foreach (SafeFileHandle h in hs.Values) h.Dispose();
                VirtualFree(buf, UIntPtr.Zero, 0x8000);
            }
        });
    }

    // 纯网络：从 NAS 下载一段数据，前 0.5 秒（TCP 慢启动）不计
    public static GvStat Http(string url, double secs) {
        var st = new GvStat();
        var req = (HttpWebRequest)WebRequest.Create(url);
        req.Proxy = null; req.Timeout = 15000; req.ReadWriteTimeout = 15000;
        using (WebResponse resp = req.GetResponse())
        using (Stream s = resp.GetResponseStream()) {
            byte[] buf = new byte[1 << 20];
            long got = 0, warmBytes = 0;
            double warmT = 0;
            var sw = Stopwatch.StartNew();
            int n;
            while ((n = s.Read(buf, 0, buf.Length)) > 0) {
                got += n;
                double t = sw.Elapsed.TotalSeconds;
                if (warmT == 0 && t >= 0.5) { warmT = t; warmBytes = got; }
                if (t >= secs) break;
            }
            double el = sw.Elapsed.TotalSeconds;
            req.Abort();
            st.Secs = el; st.BytesMb = got / 1048576.0;
            st.Mbs = warmT > 0 && el > warmT ? (got - warmBytes) / 1048576.0 / (el - warmT) : st.BytesMb / Math.Max(0.1, el);
        }
        return st;
    }

    // 网络往返延迟：连 NAS 网页端口的 TCP 握手时间
    public static GvStat Rtt(string ip, int port, int count) {
        var l = new List<float>();
        for (int i = 0; i < count; i++) {
            using (var c = new TcpClient()) {
                var sw = Stopwatch.StartNew();
                try {
                    IAsyncResult ar = c.BeginConnect(ip, port, null, null);
                    if (ar.AsyncWaitHandle.WaitOne(2000)) { c.EndConnect(ar); l.Add((float)sw.Elapsed.TotalMilliseconds); }
                } catch { }
            }
            Thread.Sleep(30);
        }
        return Stats(l, 0, 0);
    }
}
'''

PERF_BODY = r"""
$ErrorActionPreference = "Stop"
function Say($m) { Write-Host ("[GameVault] " + $m) -ForegroundColor Cyan }
function Warn($m) { Write-Host ("[GameVault] " + $m) -ForegroundColor Yellow }
function Fail($m) { Write-Host ("[GameVault] " + $m) -ForegroundColor Red; exit 1 }
[Net.WebRequest]::DefaultWebProxy = New-Object Net.WebProxy
$RunId = ""
function Post($obj) {
    $b = $obj | ConvertTo-Json -Compress -Depth 6
    try { return Invoke-RestMethod -Uri $ReportUrl -Method Post -ContentType "application/json" -Body ([Text.Encoding]::UTF8.GetBytes($b)) -TimeoutSec 60 -UseBasicParsing }
    catch {
        $msg = "$($_.ErrorDetails.Message)"
        try { $msg = ($msg | ConvertFrom-Json).error } catch {}
        if (-not $msg) { $msg = $_.Exception.Message }
        throw $msg
    }
}
function Phase($name) { $null = Post @{ token = $Token; stage = "phase"; run_id = $RunId; phase = $name } }
function S($st) {
    @{ mbs = [math]::Round($st.Mbs, 1); iops = [math]::Round($st.Iops); p50 = [math]::Round($st.P50, 3); p90 = [math]::Round($st.P90, 3)
       p99 = [math]::Round($st.P99, 3); max = [math]::Round($st.Max, 1); avg = [math]::Round($st.Avg, 3); over50 = $st.Over50
       over100 = $st.Over100; ops = $st.Ops; bytes_mb = [math]::Round($st.BytesMb); secs = [math]::Round($st.Secs, 1) }
}

# 1. 找这台电脑连着的 GameVault 游戏盘
$cands = @()
foreach ($s in @(Get-IscsiSession -ErrorAction SilentlyContinue | Where-Object { $_.TargetNodeAddress -like "${IqnPrefix}:*" -and $_.IsConnected })) {
    $disk = $s | Get-Disk -ErrorAction SilentlyContinue | Select-Object -First 1
    if (-not $disk) { continue }
    $part = Get-Partition -DiskNumber $disk.Number -ErrorAction SilentlyContinue | Where-Object { "$($_.DriveLetter)" -match "[A-Z]" } | Sort-Object Size -Descending | Select-Object -First 1
    if (-not $part) { continue }
    $conn = $s | Get-IscsiConnection -ErrorAction SilentlyContinue | Select-Object -First 1
    $cands += [pscustomobject]@{ Iqn = $s.TargetNodeAddress; Letter = "$($part.DriveLetter)"; NasIp = $conn.TargetAddress; Size = $part.Size }
}
if ($cands.Count -eq 0) { Fail "这台电脑没有连着 GameVault 的游戏盘：先运行这台电脑的连接脚本，再来测" }
$d = $cands | Sort-Object Size -Descending | Select-Object -First 1
$NasIp = $d.NasIp; $L = $d.Letter
if ($ReportUrl -match "^http://([^/:]+):(\d+)/") { $Port = [int]$Matches[2]; $ReportUrl = $ReportUrl.Replace("//$($Matches[1]):", "//${NasIp}:") } else { $Port = 18868 }
Say "测试游戏盘 ${L}:（NAS $NasIp）。大约 1 分钟，只读不写。测试期间先别玩游戏、暂停 Steam 下载，结果更准"

# 2. 这台电脑的情况
$client = @{ name = $env:COMPUTERNAME; letter = $L }
try {
    $client.cpu = "$((Get-CimInstance Win32_Processor | Select-Object -First 1).Name)".Trim()
    $client.ram_gb = [math]::Round((Get-CimInstance Win32_ComputerSystem).TotalPhysicalMemory / 1GB)
    $client.os = "$((Get-CimInstance Win32_OperatingSystem).Caption)"
} catch {}
try {
    $rt = @(Find-NetRoute -RemoteIPAddress $NasIp -ErrorAction Stop)
    $route = $rt | Where-Object { $_.CimClass.CimClassName -eq "MSFT_NetRoute" } | Select-Object -First 1
    $addr = $rt | Where-Object { $_.CimClass.CimClassName -eq "MSFT_NetIPAddress" } | Select-Object -First 1
    $ad = Get-NetAdapter -InterfaceIndex $route.InterfaceIndex -ErrorAction Stop
    $client.nic = "$($ad.InterfaceDescription)"
    $client.link_mbps = [int]([double]$ad.ReceiveLinkSpeed / 1000000)
    $client.wifi = ("$($ad.PhysicalMediaType)" -match "802\.11") -or ("$($ad.NdisPhysicalMedium)" -eq "9")
    $client.routed = ("$($route.NextHop)" -ne "0.0.0.0" -and "$($route.NextHop)" -ne "")
    $client.local_ip = "$($addr.IPAddress)"
} catch {}
try {
    $cls = "HKLM:\SYSTEM\CurrentControlSet\Control\Class\{4D36E97B-E325-11CE-BFC1-08002BE10318}"
    foreach ($k in @(Get-ChildItem $cls -ErrorAction SilentlyContinue)) {
        if ((Get-ItemProperty $k.PSPath -ErrorAction SilentlyContinue).DriverDesc -notmatch "iSCSI Initiator") { continue }
        $v = (Get-ItemProperty (Join-Path $k.PSPath "Parameters") -ErrorAction SilentlyContinue).MaxTransferLength
        if ($v) { $client.max_transfer = [int64]$v; break }
    }
} catch {}

Add-Type -TypeDefinition $Cs -Language CSharp
Say "正在列出盘上的游戏文件"
$n = [GvBench]::Collect("${L}:\", 16MB, 30000, 25)
$client.files = $n
if ($n -lt 4) { Fail "${L}: 上没找到够大的游戏文件（至少要有几个 16 MB 以上的文件），装几个游戏后再测" }
Say ("找到 {0} 个游戏文件，共 {1:N0} GB" -f $n, [GvBench]::TotalGb())

try {
    $r = Post @{ token = $Token; stage = "start"; iqn = $d.Iqn; nas_ip = $NasIp; client = $client }
} catch { Fail "NAS 不接受这次测试：$_" }
$RunId = $r.run_id
$res = @{}
try {
    $res.rtt = S ([GvBench]::Rtt($NasIp, $Port, 20))
    Say ("[1/7] 网络延迟 {0:N2} ms；测网络带宽" -f $res.rtt.p50)
    Phase "net"
    $res.net = S ([GvBench]::Http("http://${NasIp}:$Port/api/perftest/stream?token=$Token&run=$RunId&secs=8", 6))
    Say ("      网络 {0:N0} MB/s" -f $res.net.mbs)
    Say "[2/7] 顺序读（第一次读的游戏数据）"
    Phase "seq"
    $res.seq = S ([GvBench]::Seq(4, 1MB, 10))
    Say ("      {0:N0} MB/s" -f $res.seq.mbs)
    Say "[3/7] 重读（数据已在 NAS 缓存里，相当于常玩的游戏）"
    Phase "hot"
    $res.hot = S ([GvBench]::Hot(4, 1MB, 6, 512MB))
    Say ("      {0:N0} MB/s" -f $res.hot.mbs)
    Say "[4/7] 已缓存数据的随机读"
    Phase "hot4k"
    $res.hot4k = S ([GvBench]::HotRand(1, 4096, 4, (Get-Random)))
    Phase "hot64k"
    $res.hot64k = S ([GvBench]::HotRand(8, 65536, 4, (Get-Random)))
    Say ("      每次读 {0:N2} ms；边玩边加载 {1:N0} MB/s" -f $res.hot4k.p50, $res.hot64k.mbs)
    Say "[5/7] 4 KB 随机读延迟（第一次读的游戏数据）"
    Phase "rand4k"
    $res.rand4k = S ([GvBench]::Rand(1, 4096, 8, (Get-Random)))
    Say ("      每次读 {0:N2} ms（中位），最慢 1% 要 {1:N1} ms" -f $res.rand4k.p50, $res.rand4k.p99)
    Say "[6/7] 边玩边加载（64 KB 随机读 × 8，第一次读的游戏数据）"
    Phase "rand64k"
    $res.rand64k = S ([GvBench]::Rand(8, 65536, 8, (Get-Random)))
    Say ("      {0:N0} MB/s" -f $res.rand64k.mbs)
    if ($res.seq.ops -eq 0) { throw "游戏盘读不出数据：$([GvBench]::LastError)" }
} catch {
    $err = "$_"
    try { $null = Post @{ token = $Token; stage = "error"; run_id = $RunId; error = $err } } catch {}
    Fail "测试没完成：$err"
}
Say "[7/7] 交给 NAS 分析"
$out = Post @{ token = $Token; stage = "done"; run_id = $RunId; results = $res }
Write-Host ""
Write-Host ("[GameVault] 第一次玩的游戏：{0}" -f $out.label) -ForegroundColor Green
Write-Host ("[GameVault] 常玩的游戏（NAS 已缓存）：{0}" -f $out.hot_label) -ForegroundColor Green
Write-Host ("[GameVault] {0}" -f $out.headline) -ForegroundColor Green
foreach ($t in @($out.tips)) { if ($t) { Write-Host ("  · " + $t) -ForegroundColor Yellow } }
Write-Host "[GameVault] 完整报告（瓶颈分析、哪些游戏可能会卡）在 GameVault 网页的「性能」页" -ForegroundColor Cyan
"""


def build_perftest(report_url: str, token: str, iqn_prefix: str) -> str:
    """游戏盘性能测试：在玩家电脑上只读测速，结果交给 NAS 分析瓶颈。"""
    head = "\n".join([
        f"$ReportUrl = {_ps_str(report_url)}",
        f"$Token = {_ps_str(token)}",
        f"$IqnPrefix = {_ps_str(iqn_prefix)}",
        f"$Cs = {_ps_str(PERF_CS)}",
    ])
    return _wrap(head + "\n" + PERF_BODY)
