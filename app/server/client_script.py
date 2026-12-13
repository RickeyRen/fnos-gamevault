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
    $text = (iscsicli ListPersistentTargets) -join "`n"
    foreach ($b in ($text -split "(?=Target Name\s*:)")) {
        if ($b -notmatch "Target Name\s*:\s*(\S+)") { continue }
        $tn = $Matches[1]
        if ($tn -notlike "iqn.*com.fnnas:*") { continue }
        if ($b -notmatch "Address and Socket\s*:\s*(\S+)\s+(\d+)") { continue }
        $addr = $Matches[1]; $sock = $Matches[2]
        if ($NasIps -notcontains $addr) { continue }
        $ini = if ($b -match "Initiator Name\s*:\s*(\S+)") { $Matches[1] } else { "*" }
        $port = if ($b -match "Port Number\s*:\s*(\d+)") { $Matches[1] } else { "*" }
        $null = iscsicli RemovePersistentTarget $ini $tn $port $addr $sock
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
# 以前连过、现在已经不存在的 GameVault 盘（比如 NAS 换了存储、盘改了名）：去掉它的开机自动连接，免得每次开机白等
if ($IqnPrefix) {
    foreach ($ot in @(Get-IscsiTarget -ErrorAction SilentlyContinue | Where-Object { $_.NodeAddress -like "${IqnPrefix}:*" -and $_.NodeAddress -ne $Iqn -and -not $_.IsConnected })) {
        foreach ($x in @(Get-IscsiSession -ErrorAction SilentlyContinue | Where-Object TargetNodeAddress -eq $ot.NodeAddress)) {
            Unregister-IscsiSession -SessionIdentifier $x.SessionIdentifier -ErrorAction SilentlyContinue
        }
        # 开机自动连接登记在 iscsicli 的持久目标里，要按原样的发起端 / 端口 / 地址删
        $cur = @{}
        foreach ($ln in @(iscsicli ListPersistentTargets 2>$null) + @("Target Name : -")) {
            if ($ln -match "^\s*Target Name\s*:\s*(\S+)") {
                if ($cur.T -eq $ot.NodeAddress -and $cur.A) { $null = iscsicli RemovePersistentTarget $cur.I $cur.T $cur.P $cur.A $cur.S 2>&1 }
                $cur = @{ T = $Matches[1]; P = "*" }
            } elseif ($ln -match "^\s*Address and Socket\s*:\s*(\S+)\s+(\d+)") { $cur.A = $Matches[1]; $cur.S = $Matches[2] }
            elseif ($ln -match "^\s*Initiator Name\s*:\s*(\S+)") { $cur.I = $Matches[1] }
            elseif ($ln -match "^\s*Port Number\s*:\s*(\d+)") { $cur.P = $Matches[1] }
        }
        Say "清掉了以前那块已经不在的盘 $($ot.NodeAddress)"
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
        $cur = $null; $cids = @()
        foreach ($l in (iscsicli SessionList)) {
            if ($l -match "Session Id\s*:\s*(\S+)") { $cur = $Matches[1] }
            elseif ($cur -eq $sid -and $l -match "Connection Id\s*:\s*(\S+)") { $cids += $Matches[1] }
        }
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
              clean_fnos: bool = False, iqn_prefix: str = "", pair_url: str = "", pair_token: str = "") -> str:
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
