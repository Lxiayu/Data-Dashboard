<#
.SYNOPSIS
  本地化运营看板 — 客户机只读一键取证脚本（技术支持工具）
.DESCRIPTION
  采集：系统/内存/各盘余量与页面文件、磁盘 SMART 与介质类型(HDD/SSD)、
  关键事件（41/6008/1001/2004/1000/1002/1074/磁盘错误/WHEA/WindowsUpdate/Defender）、
  minidump 清单与小 dump 副本、杀软厂商与检测历史、补丁/CBS 错误/重启挂起、
  启动项/计划任务/服务（核查本程序是否被手动加入自启动）、Prefetch/BAM 运行时刻、
  本程序 exe/data/logs 时间戳与日志副本、当前内存 Top 进程。
  输出 forensics_<机器名>_<时间戳>\ 目录并压缩为同名 zip，发回技术支持即可。
  只读承诺：不写注册表、不改 Defender/杀软设置、不停服务、不删系统文件；
  唯一写入 = 输出目录内的报告与副本。
  普通权限可运行（受限项目自动跳过并标注）；建议右键"以管理员身份运行"采集更全。
.PARAMETER OutDir
  输出父目录（默认脚本所在目录；不可写时自动退回 %TEMP%）。
.PARAMETER Days
  事件回看天数，默认 14。
.PARAMETER AppDir
  本程序所在目录（默认脚本所在目录；也自动探测其下 LocalizationDashboard\）。
.PARAMETER ExeName
  本程序 exe 名，默认 LocalizationDashboard.exe。
.EXAMPLE
  powershell -ExecutionPolicy Bypass -File collect_forensics.ps1
  或双击 collect_forensics.bat（建议右键以管理员身份运行）
#>
[CmdletBinding()]
param(
  [string]$OutDir = $PSScriptRoot,
  [int]$Days = 14,
  [string]$AppDir = $PSScriptRoot,
  [string]$ExeName = 'LocalizationDashboard.exe'
)
$ErrorActionPreference = 'Continue'
$ScriptVersion = '1.0 (2026-12-10)'
$Since = (Get-Date).AddDays(-$Days)
$IsAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
$Findings = New-Object System.Collections.ArrayList
$CollectErrors = New-Object System.Collections.ArrayList
$ExeEsc = [regex]::Escape($ExeName)
# PS 5.1 经 -File 调用时 param 默认值里的 $PSScriptRoot 可能为空，这里兜底
if (-not $OutDir) { $OutDir = $PSScriptRoot }
if (-not $AppDir) { $AppDir = $PSScriptRoot }
if (-not $OutDir) { $OutDir = (Get-Location).Path }
if (-not $AppDir) { $AppDir = (Get-Location).Path }
$ProgressPreference = 'SilentlyContinue'   # 避免 Compress-Archive 进度条刷屏

$stamp = Get-Date -Format 'yyyyMMdd_HHmmss'
$WorkDir = Join-Path $OutDir ("forensics_$($env:COMPUTERNAME)_$stamp")
try {
  New-Item -ItemType Directory -Path $WorkDir -Force -ErrorAction Stop | Out-Null
  $probe = Join-Path $WorkDir '.write_probe'
  'ok' | Out-File $probe -Encoding ascii
  Remove-Item $probe -Force
} catch {
  $OutDir = $env:TEMP
  $WorkDir = Join-Path $OutDir ("forensics_$($env:COMPUTERNAME)_$stamp")
  New-Item -ItemType Directory -Path $WorkDir -Force | Out-Null
}

function Add-Finding([string]$text) { if ($Findings -notcontains $text) { [void]$Findings.Add($text) } }
function Add-Err([string]$section, $err) {
  [void]$CollectErrors.Add("[$section] $($err.Exception.Message)")
}
function Save-Text([string]$name, $content) {
  $content | Out-File -FilePath (Join-Path $WorkDir $name) -Encoding utf8
}
function Step([string]$text) { Write-Host "  $text" }

Write-Host ''
Write-Host '== 本地化运营看板 · 客户机只读取证 ==' -ForegroundColor Cyan
Write-Host "脚本版本 $ScriptVersion · 回看 $Days 天 · 管理员权限: $IsAdmin"
if (-not $IsAdmin) {
  Write-Host '提示：当前为普通权限，Prefetch/部分日志/dump 复制等将跳过并标注；' -ForegroundColor Yellow
  Write-Host '      如需完整证据，请右键"以管理员身份运行"重跑。' -ForegroundColor Yellow
}
Write-Host "输出目录: $WorkDir"
Write-Host ''
# ---- 通用事件采集（无事件≠错误；失败记入采集错误清单，绝不中断） ----
function Get-EventsText {
  param([string]$Log, [int[]]$Ids, [int[]]$Levels, [string]$Provider,
        [int]$Max = 200, [string]$Title)
  $sb = New-Object System.Text.StringBuilder
  [void]$sb.AppendLine("==== $Title ====")
  [void]$sb.AppendLine("日志=$Log  回看自=$Since  上限=$Max 条（新→旧）")
  try {
    $f = @{ LogName = $Log; StartTime = $Since }
    if ($Ids) { $f['Id'] = $Ids }
    if ($Levels) { $f['Level'] = $Levels }
    if ($Provider) { $f['ProviderName'] = $Provider }
    $ev = @(Get-WinEvent -FilterHashtable $f -MaxEvents $Max -ErrorAction Stop)
    [void]$sb.AppendLine("命中 $($ev.Count) 条")
    foreach ($e in $ev) {
      [void]$sb.AppendLine('')
      [void]$sb.AppendLine("---- $($e.TimeCreated.ToString('yyyy-MM-dd HH:mm:ss'))  Id=$($e.Id)  $($e.ProviderName)  [$($e.LevelDisplayName)] ----")
      [void]$sb.AppendLine($e.Message)
      if ($e.Id -eq 1001 -and $e.ProviderName -match 'BugCheck|SystemErrorReporting' -and $e.Message -match '0x[0-9A-Fa-f]{8}') {
        Add-Finding "蓝屏代码线索：$($Matches[0])（$($e.TimeCreated.ToString('MM-dd HH:mm'))，详见事件文件）"
      }
      if ($e.Id -eq 2004) {
        if ($e.Message -match $ExeEsc) {
          Add-Finding "★ 事件2004(资源耗尽)耗内存列表中出现本程序 $ExeName —— '最后一根稻草'实锤线索（$($e.TimeCreated.ToString('MM-dd HH:mm'))）"
        } else {
          Add-Finding "事件2004(资源耗尽)发生但列表未提及本程序 —— 洗清线索（$($e.TimeCreated.ToString('MM-dd HH:mm'))，请人工复核进程列表）"
        }
      }
      if (($e.Id -eq 1000 -or $e.Id -eq 1002) -and $e.Message -match $ExeEsc) {
        Add-Finding "★ 本程序进程错误/挂起事件 Id=$($e.Id)（$($e.TimeCreated.ToString('MM-dd HH:mm'))）"
      }
      if ($Log -match 'Defender' -and ($e.Id -eq 1116 -or $e.Id -eq 1117) -and $e.Message -match $ExeEsc) {
        Add-Finding "★ Defender 对本程序有检测/处置动作 Id=$($e.Id)（$($e.TimeCreated.ToString('MM-dd HH:mm'))）"
      }
    }
  } catch {
    if ($_.Exception.Message -match 'No events were found|找不到.*事件|没有任何事件') {
      [void]$sb.AppendLine('（窗口内无匹配事件）')
    } else {
      [void]$sb.AppendLine("采集失败：$($_.Exception.Message)")
      Add-Err "事件:$Title" $_
    }
  }
  return $sb.ToString()
}

# ---- [1/12] 系统信息 ----
Write-Host '[1/12] 系统信息...'
try {
  $os = Get-CimInstance Win32_OperatingSystem -ErrorAction Stop
  $cs = Get-CimInstance Win32_ComputerSystem -ErrorAction Stop
  $cpu = (Get-CimInstance Win32_Processor -ErrorAction Stop | Select-Object -First 1).Name
  $availGB = [math]::Round($os.FreePhysicalMemory / 1MB, 1)
  $lines = @(
    "采集时间: $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')  脚本版本: $ScriptVersion",
    "管理员权限: $IsAdmin  回看窗口: $Days 天（自 $Since）",
    "机器: $($cs.Manufacturer) $($cs.Model)  主机名: $($env:COMPUTERNAME)",
    "系统: $($os.Caption)  Version=$($os.Version) Build=$($os.BuildNumber)  安装于 $($os.InstallDate)",
    "上次启动: $($os.LastBootUpTime)",
    "物理内存: 总 $([math]::Round($cs.TotalPhysicalMemory/1GB,1)) GB / 可用 $availGB GB",
    "提交内存: 总 $([math]::Round($os.TotalVirtualMemorySize/1MB,1)) GB / 可用 $([math]::Round($os.FreeVirtualMemory/1MB,1)) GB",
    "CPU: $cpu",
    "当前用户: $($env:USERNAME)  PowerShell: $($PSVersionTable.PSVersion)"
  )
  Save-Text '00_system.txt' $lines
  if ($availGB -lt 1) { Add-Finding "当前可用内存仅 $availGB GB（采集时刻，供参考；崩溃时刻以事件2004为准）" }
} catch { Add-Err '系统信息' $_ }

# ---- [2/12] 磁盘余量与页面文件 ----
Write-Host '[2/12] 磁盘余量与页面文件...'
$diskLines = @('==== 逻辑盘余量 ====')
try {
  foreach ($d in Get-CimInstance Win32_LogicalDisk -Filter 'DriveType=3' -ErrorAction Stop) {
    $freeGB = [math]::Round($d.FreeSpace / 1GB, 1)
    $sizeGB = [math]::Round($d.Size / 1GB, 1)
    $diskLines += "$($d.DeviceID)  总 ${sizeGB}GB / 余 ${freeGB}GB  ($($d.FileSystem))"
    if ($d.FreeSpace -lt 200MB) { Add-Finding "★ 盘 $($d.DeviceID) 剩余不足 200MB（${freeGB}GB）—— 系统盘在此盘则页面文件无法扩展，资源耗尽高危" }
    elseif ($d.FreeSpace -lt 1GB) { Add-Finding "盘 $($d.DeviceID) 剩余不足 1GB（${freeGB}GB）" }
  }
} catch { Add-Err '逻辑盘' $_ }
$diskLines += ''
$diskLines += '==== 页面文件（2004 分析关键：所在盘濒满则无法扩展） ===='
try {
  $pf = Get-CimInstance Win32_PageFileUsage -ErrorAction Stop
  if ($pf) {
    foreach ($p in $pf) {
      $diskLines += "$($p.Name)  分配 $($p.AllocatedBaseSize)MB / 当前用 $($p.CurrentUsage)MB / 峰值 $($p.PeakUsage)MB"
    }
  } else { $diskLines += '（无页面文件或未启用）' }
  $diskLines += "系统托管页面文件: $((Get-CimInstance Win32_ComputerSystem -ErrorAction Stop).AutomaticManagedPagefile)"
} catch { Add-Err '页面文件' $_ }
Save-Text '01_disks.txt' $diskLines

# ---- [3/12] 磁盘健康 / HDD-SSD / SMART ----
Write-Host '[3/12] 磁盘健康与 SMART...'
$healthLines = @('==== 物理磁盘（介质类型/健康状态） ====')
try {
  $healthLines += Get-PhysicalDisk -ErrorAction Stop | Select-Object FriendlyName, MediaType, BusType, HealthStatus, OperationalStatus,
    @{n='SizeGB';e={[math]::Round($_.Size/1GB,0)}} | Format-Table -AutoSize | Out-String
} catch { Add-Err 'PhysicalDisk' $_; $healthLines += "读取失败：$($_.Exception.Message)" }
$healthLines += '==== 可靠性计数器（磨损/温度/读写错误，部分盘不支持） ===='
try {
  $healthLines += Get-PhysicalDisk -ErrorAction Stop | Get-StorageReliabilityCounter -ErrorAction Stop |
    Select-Object DeviceId, Wear, Temperature, ReadErrorsTotal, WriteErrorsTotal, PowerOnHours |
    Format-Table -AutoSize | Out-String
} catch { Add-Err 'StorageReliabilityCounter' $_; $healthLines += "读取失败（需管理员或部分盘不支持）：$($_.Exception.Message)" }
$healthLines += '==== SMART 故障预测（root\wmi） ===='
try {
  $smart = Get-CimInstance -Namespace root\wmi -ClassName MSStorageDriver_FailurePredictStatus -ErrorAction Stop
  foreach ($s in $smart) {
    $healthLines += "$($s.InstanceName)  PredictFailure=$($s.PredictFailure)  Reason=$($s.Reason)"
    if ($s.PredictFailure) { Add-Finding "★ SMART 预测磁盘将故障：$($s.InstanceName) —— 硬件线成立，建议立即备份换盘" }
  }
} catch { Add-Err 'SMART' $_; $healthLines += "读取失败（部分平台不支持）：$($_.Exception.Message)" }
Save-Text '02_disk_health.txt' $healthLines
# ---- [4/12] 关键系统事件（崩溃形态判定核心） ----
Write-Host '[4/12] 系统事件（41/6008/1001/2004/1074/磁盘/WHEA）...'
$sysText = Get-EventsText -Log 'System' -Ids @(41, 6008, 1001, 2004, 2005, 1074, 6005, 6006, 6009) -Max 300 -Title '关键系统事件（意外断电/蓝屏/资源耗尽/开关机）'
$sysText += "`r`n" + (Get-EventsText -Log 'System' -Ids @(7, 11, 51, 153, 129, 55, 137, 162) -Max 150 -Title '磁盘/存储错误（disk/Ntfs/volmgr/storahci）')
$sysText += "`r`n" + (Get-EventsText -Log 'System' -Provider 'Microsoft-Windows-WHEA-Logger' -Max 100 -Title 'WHEA 硬件错误')
$sysText += "`r`n" + (Get-EventsText -Log 'System' -Levels @(1, 2) -Max 200 -Title '窗口内全部严重/错误级系统事件')
Save-Text '03_events_system.txt' $sysText
# 重启循环计数：6005=事件日志服务启动(≈开机)，41/6008=意外关机
try {
  $boots = @(Get-WinEvent -FilterHashtable @{LogName='System'; Id=6005; StartTime=$Since} -MaxEvents 100 -ErrorAction Stop).Count
  $badShut = @(Get-WinEvent -FilterHashtable @{LogName='System'; Id=41,6008; StartTime=$Since} -MaxEvents 100 -ErrorAction Stop).Count
  Add-Finding "窗口内开机约 $boots 次（6005），意外关机/断电 $badShut 次（41/6008）"
  if ($badShut -ge 3) { Add-Finding '★ 意外关机≥3次 —— 疑似重启循环；本程序无自启动，循环期进程不在场，直接因果基本排除（另核查启动项）' }
} catch {
  if ($_.Exception.Message -notmatch 'No events were found|找不到.*事件') { Add-Err '开关机计数' $_ }
}

# ---- [5/12] 应用程序事件（进程崩溃/挂起/WER） ----
Write-Host '[5/12] 应用程序事件（1000/1001/1002）...'
$appText = Get-EventsText -Log 'Application' -Ids @(1000, 1001, 1002) -Max 200 -Title '应用程序错误/挂起/WER（1000/1001/1002）'
$appText += "`r`n" + (Get-EventsText -Log 'Application' -Levels @(1, 2) -Max 100 -Title '窗口内全部严重/错误级应用事件')
Save-Text '04_events_application.txt' $appText

# ---- [6/12] 更新与 Defender 事件（更新装坏线/杀软线） ----
Write-Host '[6/12] WindowsUpdate / Defender / Setup 事件...'
$updText = Get-EventsText -Log 'System' -Provider 'Microsoft-Windows-WindowsUpdateClient' -Ids @(19, 20, 43, 44) -Max 100 -Title 'Windows 更新安装/失败（19成功/20失败/43开始/44下载）'
$updText += "`r`n" + (Get-EventsText -Log 'Microsoft-Windows-Windows Defender/Operational' -Ids @(1116, 1117, 1006, 1007, 5007) -Max 100 -Title 'Defender 检测/处置/配置变更（1116检测/1117处置/5007配置变更）')
$updText += "`r`n" + (Get-EventsText -Log 'Setup' -Levels @(1, 2, 3) -Max 50 -Title 'Setup 日志错误/警告（组件安装）')
Save-Text '05_events_update_defender.txt' $updText

# ---- [7/12] 转储文件与 WER 报告 ----
Write-Host '[7/12] minidump / MEMORY.DMP / WER...'
$dumpLines = @('==== Minidump（C:\Windows\Minidump） ====')
$dumpDir = Join-Path $WorkDir 'dumps'
try {
  if (Test-Path 'C:\Windows\Minidump') {
    $dumps = @(Get-ChildItem 'C:\Windows\Minidump' -Filter '*.dmp' -ErrorAction Stop | Sort-Object LastWriteTime -Descending)
    if ($dumps.Count -eq 0) { $dumpLines += '（目录存在但无 dump）' }
    foreach ($d in $dumps) {
      $dumpLines += "$($d.Name)  $([math]::Round($d.Length/1KB,0))KB  $($d.LastWriteTime)"
    }
    Add-Finding "发现 $($dumps.Count) 个 minidump（最近 $($dumps[0].LastWriteTime)）—— 蓝屏线成立，可进一步 WinDbg 分析"
    # 小 dump 副本（≤20MB/个，最多 5 个；只读取系统文件，副本写输出目录）
    New-Item -ItemType Directory -Path $dumpDir -Force | Out-Null
    $copied = 0
    foreach ($d in $dumps) {
      if ($copied -ge 5) { break }
      if ($d.Length -le 20MB) {
        try { Copy-Item $d.FullName $dumpDir -Force -ErrorAction Stop; $copied++ }
        catch { Add-Err "dump副本:$($d.Name)" $_ }
      }
    }
    $dumpLines += "已复制最近 $copied 个小 dump 到 dumps\（供 WinDbg !analyze -v）"
  } else { $dumpLines += '（无 Minidump 目录：未发生过蓝屏，或未启用小内存转储）' }
} catch { Add-Err 'Minidump' $_; $dumpLines += "读取失败（通常需管理员）：$($_.Exception.Message)" }
$dumpLines += ''
$dumpLines += '==== 完整内存转储 ===='
try {
  if (Test-Path 'C:\Windows\MEMORY.DMP') {
    $m = Get-Item 'C:\Windows\MEMORY.DMP'
    $dumpLines += "MEMORY.DMP  $([math]::Round($m.Length/1GB,2))GB  $($m.LastWriteTime)（体积大未复制，如需另行索取）"
  } else { $dumpLines += '（无 MEMORY.DMP）' }
} catch { Add-Err 'MEMORY.DMP' $_ }
$dumpLines += ''
$dumpLines += '==== LiveKernelReports（内核活体转储，硬件/驱动线常见） ===='
try {
  if (Test-Path 'C:\Windows\LiveKernelReports') {
    $lk = @(Get-ChildItem 'C:\Windows\LiveKernelReports' -Recurse -Filter '*.dmp' -ErrorAction Stop | Sort-Object LastWriteTime -Descending | Select-Object -First 30)
    if ($lk.Count -eq 0) { $dumpLines += '（无）' }
    foreach ($d in $lk) { $dumpLines += "$($d.FullName)  $([math]::Round($d.Length/1MB,1))MB  $($d.LastWriteTime)" }
  } else { $dumpLines += '（无目录）' }
} catch { Add-Err 'LiveKernelReports' $_ }
$dumpLines += ''
$dumpLines += '==== WER 报告目录（本程序相关崩溃报告） ===='
foreach ($werRoot in @('C:\ProgramData\Microsoft\Windows\WER\ReportArchive', 'C:\ProgramData\Microsoft\Windows\WER\ReportQueue')) {
  try {
    if (Test-Path $werRoot) {
      $hits = @(Get-ChildItem $werRoot -Directory -ErrorAction Stop | Where-Object { $_.Name -match $ExeEsc })
      $dumpLines += "${werRoot}: 本程序相关 $($hits.Count) 个"
      foreach ($h in $hits | Select-Object -First 20) { $dumpLines += "  $($h.Name)  $($h.LastWriteTime)" }
      if ($hits.Count -gt 0) { Add-Finding "WER 存在本程序崩溃报告 $($hits.Count) 个（$werRoot）—— 程序自身崩溃线证据" }
    }
  } catch { Add-Err "WER:$werRoot" $_; $dumpLines += "${werRoot}: 读取失败（通常需管理员）" }
}
Save-Text '06_dumps_wer.txt' $dumpLines

# ---- [8/12] 杀软厂商与检测历史 ----
Write-Host '[8/12] 杀软厂商 / Defender 历史 / 隔离区...'
$avLines = @('==== 注册的杀软产品（SecurityCenter2） ====')
try {
  $avLines += Get-CimInstance -Namespace root\SecurityCenter2 -ClassName AntiVirusProduct -ErrorAction Stop |
    Select-Object displayName, productState, pathToSignedProductExe | Format-List | Out-String
} catch { Add-Err 'SecurityCenter2' $_; $avLines += "读取失败：$($_.Exception.Message)" }
$avLines += '==== Defender 状态 ===='
try {
  $avLines += Get-MpComputerStatus -ErrorAction Stop | Select-Object AMRunningMode, AntivirusEnabled, RealTimeProtectionEnabled,
    AntivirusSignatureLastUpdated, QuickScanEndTime, FullScanEndTime | Format-List | Out-String
} catch { Add-Err 'Defender状态' $_; $avLines += "读取失败（需管理员或被第三方杀软接管）：$($_.Exception.Message)" }
$avLines += '==== Defender 检测历史（Get-MpThreatDetection，最近 30 条） ===='
try {
  $det = @(Get-MpThreatDetection -ErrorAction Stop | Select-Object -First 30)
  if ($det.Count -eq 0) { $avLines += '（无检测记录）' }
  foreach ($t in $det) {
    $avLines += "$($t.InitialDetectionTime)  ThreatID=$($t.ThreatID)  ActionSuccess=$($t.ActionSuccess)"
    $avLines += "  资源: $($t.Resources -join '; ')"
    if (($t.Resources -join '; ') -match $ExeEsc) {
      Add-Finding "★ Defender 检测历史涉及本程序（$($t.InitialDetectionTime)）—— 杀软误报/隔离线证据"
    }
  }
} catch { Add-Err 'Defender检测历史' $_; $avLines += "读取失败（通常需管理员）：$($_.Exception.Message)" }
$avLines += ''
$avLines += '==== Defender 威胁名录（最近 30 条） ===='
try {
  $avLines += Get-MpThreat -ErrorAction Stop | Select-Object -First 30 ThreatName, SeverityID, IsActive |
    Format-Table -AutoSize | Out-String
} catch { Add-Err 'Defender威胁名录' $_ }
$avLines += '==== Defender 排除项（客户是否已为本程序加排除） ===='
try {
  $ex = (Get-MpPreference -ErrorAction Stop).ExclusionPath
  if ($ex) { $avLines += $ex } else { $avLines += '（无路径排除项）' }
} catch { Add-Err 'Defender排除项' $_; $avLines += "读取失败（Defender 服务未运行或被第三方杀软接管）：$($_.Exception.Message)" }
$avLines += ''
$avLines += '==== Defender 隔离区目录（仅清单） ===='
try {
  $q = 'C:\ProgramData\Microsoft\Windows Defender\Quarantine'
  if (Test-Path $q) {
    $avLines += Get-ChildItem $q -Recurse -ErrorAction Stop | Select-Object -First 40 FullName, Length, LastWriteTime |
      Format-Table -AutoSize | Out-String
  } else { $avLines += '（无隔离区目录）' }
} catch { Add-Err 'Defender隔离区' $_; $avLines += '读取失败（通常需管理员）' }
$avLines += ''
$avLines += '注：第三方杀软（火绒/360/电脑管家等）的查杀/隔离日志请在其界面导出后一并发回。'
Save-Text '07_antivirus.txt' $avLines
# ---- [9/12] 补丁 / CBS / 重启挂起（更新装坏线） ----
Write-Host '[9/12] 补丁 / CBS 错误 / 重启挂起...'
$updLines = @('==== 已安装补丁（最近 30 个，按安装时间倒序） ====')
try {
  $hf = @(Get-HotFix -ErrorAction Stop | Sort-Object InstalledOn -Descending | Select-Object -First 30)
  $updLines += $hf | Select-Object HotFixID, Description, InstalledOn | Format-Table -AutoSize | Out-String
  $recent = @($hf | Where-Object { $_.InstalledOn -and $_.InstalledOn -gt $Since })
  if ($recent.Count -gt 0) { Add-Finding "窗口内安装补丁 $($recent.Count) 个（更新装坏线：比对补丁时间与崩溃时间，详见 08 文件）" }
} catch { Add-Err 'HotFix' $_ }
$updLines += '==== CBS 日志尾部（最近 200 行） ===='
$cbs = 'C:\Windows\Logs\CBS\CBS.log'
try {
  if (Test-Path $cbs) {
    $updLines += Get-Content $cbs -Tail 200 -ErrorAction Stop
  } else { $updLines += '（无 CBS.log）' }
} catch { Add-Err 'CBS尾部' $_; $updLines += "读取失败（可能需管理员）：$($_.Exception.Message)" }
$updLines += ''
$updLines += '==== CBS 错误行（最近 60 条 Error/Fatal/Failed） ===='
try {
  if (Test-Path $cbs) {
    $errs = @(Select-String -Path $cbs -Pattern ', Error|, Fatal|Failed' -ErrorAction Stop | Select-Object -Last 60)
    if ($errs.Count -eq 0) { $updLines += '（无错误行）' }
    foreach ($l in $errs) { $updLines += $l.Line }
    if ($errs.Count -gt 0) { Add-Finding "CBS 日志存在 $($errs.Count) 条错误/失败行（更新装坏线证据，详见 08 文件）" }
  }
} catch { Add-Err 'CBS错误行' $_ }
$updLines += ''
$updLines += '==== CBS 归档 cab（最近 10 个） ===='
try {
  $updLines += Get-ChildItem 'C:\Windows\Logs\CBS' -Filter '*.cab' -ErrorAction Stop |
    Sort-Object LastWriteTime -Descending | Select-Object -First 10 Name, Length, LastWriteTime |
    Format-Table -AutoSize | Out-String
} catch { Add-Err 'CBS cab' $_ }
$updLines += '==== 重启挂起标记（更新未走完会反复要求重启） ===='
foreach ($k in @(
  'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Component Based Servicing\RebootPending',
  'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\WindowsUpdate\Auto Update\RebootRequired',
  'HKLM:\SYSTEM\CurrentControlSet\Control\Session Manager'
)) {
  try {
    if ($k -match 'Session Manager') {
      $v = (Get-ItemProperty $k -ErrorAction Stop).PendingFileRenameOperations
      if ($v) { $updLines += "$k : PendingFileRenameOperations 存在（$(@($v).Count) 项）"; Add-Finding '存在挂起的文件改名操作（PendingFileRenameOperations）—— 更新/安装未走完' }
      else { $updLines += "$k : 无 PendingFileRenameOperations" }
    } elseif (Test-Path $k) {
      $updLines += "$k : 存在（重启挂起！）"
      Add-Finding "重启挂起标记存在：$k —— 更新装坏线证据"
    } else { $updLines += "$k : 不存在" }
  } catch { Add-Err "重启挂起:$k" $_ }
}
Save-Text '08_updates_cbs.txt' $updLines

# ---- [10/12] 启动项 / 计划任务 / 服务（核查本程序是否被手动加自启动） ----
Write-Host '[10/12] 启动项 / 计划任务 / 服务...'
$autoLines = @('==== 注册表 Run/RunOnce（HKLM/HKCU/WOW6432） ====')
$autoHits = New-Object System.Collections.ArrayList
$runKeys = @(
  'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Run',
  'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\RunOnce',
  'HKCU:\SOFTWARE\Microsoft\Windows\CurrentVersion\Run',
  'HKCU:\SOFTWARE\Microsoft\Windows\CurrentVersion\RunOnce',
  'HKLM:\SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Run',
  'HKLM:\SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\RunOnce'
)
foreach ($k in $runKeys) {
  try {
    if (Test-Path $k) {
      $props = Get-ItemProperty $k
      foreach ($p in $props.PSObject.Properties) {
        if ($p.Name -like 'PS*') { continue }
        $autoLines += "$k :: $($p.Name) = $($p.Value)"
        if ("$($p.Value)" -match $ExeEsc) { [void]$autoHits.Add("注册表启动项 $k :: $($p.Name)") }
      }
    } else { $autoLines += "$k : （不存在）" }
  } catch { Add-Err "启动项:$k" $_ }
}
$autoLines += ''
$autoLines += '==== Winlogon Shell/Userinit（应为 explorer.exe / userinit.exe，异常=劫持） ===='
try {
  $wl = Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion\Winlogon'
  $autoLines += "Shell=$($wl.Shell)  Userinit=$($wl.Userinit)"
  if ($wl.Shell -ne 'explorer.exe') { Add-Finding "★ Winlogon Shell 非 explorer.exe：$($wl.Shell) —— 疑似劫持/外挂启动" }
} catch { Add-Err 'Winlogon' $_ }
$autoLines += ''
$autoLines += '==== 启动文件夹 ===='
foreach ($f in @([Environment]::GetFolderPath('Startup'), [Environment]::GetFolderPath('CommonStartup'))) {
  try {
    if (Test-Path $f) {
      $items = @(Get-ChildItem $f -ErrorAction Stop)
      $autoLines += "${f}: $($items.Count) 项"
      foreach ($i in $items) {
        $autoLines += "  $($i.Name)  $($i.LastWriteTime)"
        if ($i.Name -match $ExeEsc) { [void]$autoHits.Add("启动文件夹 $($i.FullName)") }
      }
    }
  } catch { Add-Err "启动文件夹:$f" $_ }
}
$autoLines += ''
$autoLines += '==== 计划任务（全部，含执行命令；★=涉及本程序） ===='
try {
  $tasks = @(Get-ScheduledTask -ErrorAction Stop)
  foreach ($t in $tasks) {
    $exec = ($t.Actions | ForEach-Object { $_.Execute }) -join '; '
    $mark = ''
    if ($exec -match $ExeEsc) { $mark = '★ '; [void]$autoHits.Add("计划任务 $($t.TaskPath)$($t.TaskName)") }
    $autoLines += "$mark$($t.TaskPath)$($t.TaskName)  [$($t.State)]  $exec"
  }
} catch { Add-Err '计划任务' $_ }
$autoLines += ''
$autoLines += '==== 服务可执行路径涉及本程序（本程序不安装服务，出现=手动加装） ===='
try {
  $svc = @(Get-CimInstance Win32_Service -ErrorAction Stop | Where-Object { $_.PathName -match $ExeEsc })
  if ($svc.Count -eq 0) { $autoLines += '（无）' }
  foreach ($s in $svc) { $autoLines += "★ $($s.Name)  $($s.PathName)  [$($s.State)]"; [void]$autoHits.Add("服务 $($s.Name)") }
} catch { Add-Err '服务' $_ }
$autoLines += ''
if ($autoHits.Count -gt 0) {
  $autoLines += "★★ 结论：发现 $($autoHits.Count) 处疑似本程序自启动入口（见上 ★ 行）——客户可能手动加装，重启循环期进程会在场！"
  Add-Finding "★ 发现本程序自启动入口 $($autoHits.Count) 处（详见 09 文件）—— '重启循环期进程不在场'前提被推翻，需重新归因"
} else {
  $autoLines += '结论：未发现本程序自启动项（与程序"无自启动"设计一致；重启循环期进程不在场，直接因果基本排除）'
  Add-Finding '启动项核查：未发现本程序自启动入口（重启循环期进程不在场，直接因果基本排除）'
}
Save-Text '09_autostart.txt' $autoLines

# ---- [11/12] 运行痕迹（Prefetch / BAM）与本程序文件时间戳 ----
Write-Host '[11/12] Prefetch / BAM 运行时刻 + 本程序时间戳...'
$runLines = @('==== Prefetch（需管理员；LastWrite≈最近运行，Creation≈首次运行） ====')
try {
  $pfDir = 'C:\Windows\Prefetch'
  $mine = @(Get-ChildItem $pfDir -Filter "$($ExeName.ToUpper())-*.pf" -ErrorAction Stop)
  if ($mine.Count -eq 0) { $runLines += '（无本程序 pf：从未运行过，或 Prefetch 被清理/禁用）' }
  foreach ($p in $mine) {
    $runLines += "$($p.Name)  首次≈$($p.CreationTime)  最近≈$($p.LastWriteTime)"
    Add-Finding "Prefetch：本程序最近运行≈$($p.LastWriteTime)（与崩溃时刻比对：远早于崩溃=不在场）"
  }
  $runLines += ''
  $runLines += '---- 窗口内最近修改的 40 个 pf（崩溃前后还有谁在运行） ----'
  $runLines += Get-ChildItem $pfDir -Filter '*.pf' -ErrorAction Stop |
    Where-Object { $_.LastWriteTime -gt $Since } | Sort-Object LastWriteTime -Descending |
    Select-Object -First 40 Name, LastWriteTime | Format-Table -AutoSize | Out-String
} catch { Add-Err 'Prefetch' $_; $runLines += "读取失败（通常需管理员）：$($_.Exception.Message)" }
$runLines += ''
$runLines += '==== BAM/DAM（注册表记录的程序最近运行时刻，Win10 1709+） ===='
try {
  $bamBase = 'HKLM:\SYSTEM\CurrentControlSet\Services\bam\State\UserSettings'
  $bamRows = @()
  foreach ($sidKey in Get-ChildItem $bamBase -ErrorAction Stop) {
    $props = Get-ItemProperty $sidKey.PSPath -ErrorAction Stop
    foreach ($p in $props.PSObject.Properties) {
      if ($p.Name -notlike '\Device\*') { continue }
      $bytes = $p.Value
      if ($bytes -is [byte[]] -and $bytes.Length -ge 8) {
        try {
          $ft = [BitConverter]::ToInt64($bytes, 0)
          if ($ft -gt 0) {
            $t = [DateTime]::FromFileTime($ft)
            $bamRows += [PSCustomObject]@{ LastRun = $t; Path = $p.Name; Sid = $sidKey.PSChildName }
            if ($p.Name -match $ExeEsc) { Add-Finding "BAM：本程序最近运行记录 $t（$($p.Name)）" }
          }
        } catch { }
      }
    }
  }
  $runLines += $bamRows | Sort-Object LastRun -Descending | Select-Object -First 150 |
    Format-Table -AutoSize | Out-String
} catch { Add-Err 'BAM' $_; $runLines += "读取失败（可能需管理员）：$($_.Exception.Message)" }
$runLines += ''
$runLines += '注：Amcache.hve / SRUM(SRUDB.dat) 为锁定 hive，需管理员+专用工具离线解析；如需深度运行时间线请另行索取。'
Save-Text '10_run_history.txt' $runLines
# ---- 本程序文件时间戳与日志副本 ----
$appOut = Join-Path $WorkDir 'our_app'
New-Item -ItemType Directory -Path $appOut -Force | Out-Null
$exePath = $null
foreach ($c in @($AppDir, (Join-Path $AppDir 'LocalizationDashboard'))) {
  $p = Join-Path $c $ExeName
  if (Test-Path $p) { $exePath = $p; break }
}
$appLines = @('==== 本程序安装痕迹 ====')
if ($exePath) {
  $appRoot = Split-Path $exePath
  $info = Get-Item $exePath
  $appLines += "exe: $($info.FullName)"
  $appLines += "大小: $([math]::Round($info.Length/1MB,1))MB  文件版本: $($info.VersionInfo.FileVersion)  产品版本: $($info.VersionInfo.ProductVersion)"
  $appLines += "创建时间(≈安装/解压): $($info.CreationTime)"
  $appLines += "修改时间(≈更新覆盖): $($info.LastWriteTime)"
  Add-Finding "exe 更新覆盖时刻(LastWrite): $($info.LastWriteTime) —— 与崩溃时刻比对（更新装坏线关键）"
  $intDir = Join-Path $appRoot '_internal'
  if (Test-Path $intDir) { $appLines += "_internal 目录修改时间: $((Get-Item $intDir).LastWriteTime)" }
  $appLines += ''
  $appLines += '==== data/（数据库与 WAL） ===='
  $dataDir = Join-Path $appRoot 'data'
  if (Test-Path $dataDir) {
    foreach ($f in Get-ChildItem $dataDir -File) {
      $appLines += "$($f.Name)  $([math]::Round($f.Length/1MB,2))MB  修改 $($f.LastWriteTime)"
      if ($f.Name -like '*-wal' -and $f.Length -gt 64MB) { Add-Finding "WAL 文件偏大：$($f.Name) $([math]::Round($f.Length/1MB,0))MB" }
    }
    $rep = Join-Path $dataDir 'import_report.json'
    if (Test-Path $rep) { Copy-Item $rep $appOut -Force }
  } else { $appLines += '（无 data 目录）' }
  $appLines += ''
  $appLines += '==== logs/（已复制到 our_app\logs\） ===='
  $logDir = Join-Path $appRoot 'logs'
  if (Test-Path $logDir) {
    $logOut = Join-Path $appOut 'logs'
    New-Item -ItemType Directory -Path $logOut -Force | Out-Null
    try {
      Copy-Item (Join-Path $logDir '*') $logOut -Recurse -Force -ErrorAction Stop
      foreach ($f in Get-ChildItem $logDir -File) { $appLines += "$($f.Name)  $([math]::Round($f.Length/1KB,0))KB  修改 $($f.LastWriteTime)" }
      $srv = Join-Path $logDir 'server.log'
      if (Test-Path $srv) {
        $hl = @(Select-String -Path $srv -Pattern '\[startup\]|ERROR|WARNING|Traceback' | Select-Object -Last 150)
        $hlLines = @('==== server.log 关键行（startup/ERROR/WARNING/Traceback，最近 150 条） ====')
        foreach ($h in $hl) { $hlLines += $h.Line }
        $hlLines += ''
        $hlLines += '==== server.log 尾部 30 行（最后活动时刻 vs 崩溃时刻） ===='
        $hlLines += Get-Content $srv -Tail 30
        $hlLines | Out-File (Join-Path $appOut 'log_highlights.txt') -Encoding utf8
      }
    } catch { Add-Err 'logs复制' $_ }
  } else { $appLines += '（无 logs 目录）' }
} else {
  $appLines += "未找到本程序 exe（已查 $AppDir 及其下 LocalizationDashboard\）。"
  $appLines += '可用 -AppDir 指定程序目录重跑；系统级证据仍按 exe 名匹配采集，不受影响。'
}
Save-Text '11_our_app.txt' $appLines

# ---- [12/12] 当前内存 Top 进程（采集时刻快照，非崩溃时刻） ----
Write-Host '[12/12] 当前内存 Top 进程快照...'
try {
  $snapLines = @('==== 当前 RSS Top 25（采集时刻；崩溃时刻以事件2004为准） ====')
  $snapLines += Get-Process | Sort-Object WorkingSet64 -Descending | Select-Object -First 25 |
    ForEach-Object { '{0,-32} PID={1,-7} RSS={2,6}MB  Private={3,6}MB' -f $_.Name, $_.Id,
      [math]::Round($_.WorkingSet64/1MB,0), [math]::Round($_.PrivateMemorySize64/1MB,0) }
  $mineProc = @(Get-Process | Where-Object { $_.Name -eq [IO.Path]::GetFileNameWithoutExtension($ExeName) })
  foreach ($mp in $mineProc) {
    Add-Finding "本程序当前在运行：PID=$($mp.Id) RSS=$([math]::Round($mp.WorkingSet64/1MB,0))MB（采集时刻）"
  }
  Save-Text '12_snapshot.txt' $snapLines
} catch { Add-Err '进程快照' $_ }

# ---- 摘要 / 说明 / 错误清单 / 打包 ----
$readme = @(
  '本地化运营看板 · 客户机取证包',
  "生成: $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')  脚本: collect_forensics.ps1 $ScriptVersion",
  "机器: $($env:COMPUTERNAME)  权限: $(if($IsAdmin){'管理员'}else{'普通用户（部分项跳过，见 collection_errors.txt）'})  回看: $Days 天",
  '',
  '只读承诺：本采集不修改系统任何设置（不写注册表、不改杀软、不停服务、不删文件）；',
  '唯一写入 = 本目录内的报告与副本。',
  '隐私说明：包含系统事件、进程名、文件路径与本程序日志；不含个人文档内容。',
  'dumps\ 内转储可能含内存片段，请按双方约定传输与保管。',
  '',
  '请先读 summary.txt（自动线索摘要），再按《取证判定矩阵.md》归因。'
)
Save-Text '00_readme.txt' $readme

$errLines = @('==== 采集失败/跳过项（普通权限运行时受限项属正常） ====')
if ($CollectErrors.Count -eq 0) { $errLines += '（无）' }
else { foreach ($e in $CollectErrors) { $errLines += "· $e" } }
Save-Text 'collection_errors.txt' $errLines

$sumLines = @(
  '================ 取证摘要（自动线索提示，非最终结论） ================',
  "机器: $($env:COMPUTERNAME)  采集: $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')  管理员: $IsAdmin  回看: $Days 天",
  '',
  '---- 关键线索 ----'
)
if ($Findings.Count -eq 0) { $sumLines += '（未触发任何自动线索；请人工查阅各事件文件）' }
else { foreach ($f in $Findings) { $sumLines += "· $f" } }
$sumLines += ''
$sumLines += '---- 采集失败/跳过项（普通权限运行时受限项属正常） ----'
if ($CollectErrors.Count -eq 0) { $sumLines += '（无）' }
else { foreach ($e in $CollectErrors) { $sumLines += "· $e" } }
$sumLines += ''
$sumLines += '---- 文件清单 ----'
$sumLines += Get-ChildItem $WorkDir -Recurse -File | ForEach-Object { $_.FullName.Substring($WorkDir.Length + 1) }
$sumLines += ''
$sumLines += '---- 下一步 ----'
$sumLines += '1. 把本目录同名 zip 发回技术支持；'
$sumLines += '2. 对照《取证判定矩阵.md》六条归因线判定（2004 进程列表是稻草实锤/洗清的关键）；'
$sumLines += '3. 如需 Amcache/SRUM 深度时间线、完整 MEMORY.DMP、第三方杀软日志，另行索取。'
Save-Text 'summary.txt' $sumLines

Write-Host ''
Write-Host '== 关键线索 ==' -ForegroundColor Cyan
if ($Findings.Count -eq 0) { Write-Host '  （未触发自动线索，请人工查阅事件文件）' }
foreach ($f in $Findings) { Write-Host "  · $f" }
if ($CollectErrors.Count -gt 0) {
  Write-Host "采集受限项 $($CollectErrors.Count) 个（详见 summary.txt / collection_errors 段）" -ForegroundColor Yellow
}
$zipPath = "$WorkDir.zip"
try {
  if (Test-Path $zipPath) { Remove-Item $zipPath -Force }
  Compress-Archive -Path $WorkDir -DestinationPath $zipPath -Force
  Write-Host ''
  Write-Host '== 采集完成 ==' -ForegroundColor Green
  Write-Host "报告目录: $WorkDir"
  Write-Host "压缩包:   $zipPath"
  Write-Host '请把 zip 发回技术支持。' -ForegroundColor Green
} catch {
  Add-Err '压缩' $_
  Write-Host "压缩失败（报告目录仍完整，可手动压缩发送）：$($_.Exception.Message)" -ForegroundColor Yellow
}
if (-not $IsAdmin) {
  Write-Host '提示：本次为普通权限采集；如需 Prefetch/dump 副本等完整证据，请右键"以管理员身份运行"重跑。' -ForegroundColor Yellow
}