# SP Flash Tool console-mode wrapper for the C4.
#
# SPFT v5 speaks MTK's download protocol over its own driver, so it works with
# the device in BROM/preloader - and it has a real CLI:
#
#   flash_tool.exe -i <config.xml>
#
# with an XML that flashes or reads individual partitions by name (no scatter
# needed).  This wrapper generates the XML, runs the tool headlessly and prints
# a verdict from the tool's own logs (C:\ProgramData\SP_FT_Logs).
#
# Usage:
#   .\spft.ps1 -Read  expdb -Out D:\C4_Work\dist\expdb\expdb-01.img
#   .\spft.ps1 -Write boot_a -Image D:\C4_Work\dist\recover\boot_a-nopmu2.img
#   .\spft.ps1 -Status
#
# The one manual step left is entering BROM: unplug USB, hold Vol+ and Vol-
# while plugging it back in.  SPFT waits for the device (timeout-count in ms).

[CmdletBinding()]
param(
    [string]$Read = '',
    [string]$Write = '',
    [string]$Image = '',
    [string]$Out = '',
    [int]$TimeoutMs = 120000,
    [switch]$Status,
    [string]$SpftDir = '',
    [string]$WorkDir = 'D:\C4_Work\dist\spft'
)

$ErrorActionPreference = 'Continue'
$logRoot = 'C:\ProgramData\SP_FT_Logs'

function Find-Spft {
    if ($SpftDir) { return $SpftDir }
    $cand = Get-ChildItem 'D:\FlashTools' -Directory -ErrorAction SilentlyContinue |
        Where-Object { Test-Path (Join-Path $_.FullName 'flash_tool.exe') } |
        Sort-Object Name -Descending | Select-Object -First 1
    if (-not $cand) { throw "flash_tool.exe not found under D:\FlashTools" }
    return $cand.FullName
}

if ($Status) {
    Write-Host "SPFT dir : $(Find-Spft)"
    Write-Host "logs     : $logRoot"
    Get-PnpDevice -PresentOnly -ErrorAction SilentlyContinue |
        Where-Object { $_.InstanceId -match 'VID_0E8D' } |
        Select-Object Status, Class, FriendlyName | Format-Table -AutoSize | Out-String | Write-Host
    Get-Process flash_tool -ErrorAction SilentlyContinue | Select-Object Id, StartTime | Format-Table -AutoSize | Out-String | Write-Host
    return
}

if (-not $Read -and -not $Write) { Write-Host "pass -Read <partition> or -Write <partition> -Image <file>"; return }
New-Item -ItemType Directory -Force -Path $WorkDir | Out-Null

$xmlPath = Join-Path $WorkDir ("spft-" + ($(if ($Read) { "rb-$Read" } else { "wr-$Write" })) + ".xml")
$daPath = '.\MTK_AllInOne_DA.bin'
$copy = $null
if ($Read) {
    if (-not $Out) { $Out = Join-Path 'D:\C4_Work\dist\expdb' ("$Read-" + (Get-Date -Format 'HHmmss') + ".img") }
    New-Item -ItemType Directory -Force -Path (Split-Path $Out) | Out-Null
    if (Test-Path $Out) { Remove-Item $Out -Force }
    $copy = $Out
    $xml = @"
<?xml version="1.0" encoding="UTF-8" ?>
<flashtool-config version="2.0">
  <general>
    <chip-name>MT6765</chip-name>
    <storage-type>EMMC</storage-type>
    <download-agent>$daPath</download-agent>
    <scatter></scatter>
    <rom-list></rom-list>
    <connection type="BromUSB" high-speed="true" power="AutoDetect" timeout-count="$TimeoutMs" com-port="" />
  </general>
  <commands>
    <readback-withoutscatter>
      <readback-list>
        <readback-rom-item readback-partion="$Read">$Out</readback-rom-item>
      </readback-list>
    </readback-withoutscatter>
  </commands>
</flashtool-config>
"@
} else {
    if (-not $Image -or -not (Test-Path $Image)) { Write-Host "image not found: $Image"; return }
    $xml = @"
<?xml version="1.0" encoding="UTF-8" ?>
<flashtool-config version="2.0">
  <general>
    <chip-name>MT6765</chip-name>
    <storage-type>EMMC</storage-type>
    <download-agent>$daPath</download-agent>
    <scatter></scatter>
    <rom-list></rom-list>
    <connection type="BromUSB" high-speed="true" power="AutoDetect" timeout-count="$TimeoutMs" com-port="" />
  </general>
  <commands>
    <download-withoutScatter>
      <download-list>
        <download-rom-item partition="$Write">$Image</download-rom-item>
      </download-list>
    </download-withoutScatter>
  </commands>
</flashtool-config>
"@
}

Set-Content -Path $xmlPath -Value $xml -Encoding UTF8
Write-Host "config: $xmlPath"
Get-Content $xmlPath | Write-Host

$spft = Find-Spft
$before = Get-Date
Write-Host "`n== running SPFT console mode (waiting up to $TimeoutMs ms for the device)"
Push-Location $spft
try {
    $proc = Start-Process -FilePath (Join-Path $spft 'flash_tool.exe') -ArgumentList @('-i', $xmlPath) `
            -WorkingDirectory $spft -PassThru -WindowStyle Hidden
    $deadline = (Get-Date).AddMilliseconds($TimeoutMs + 180000)
    while (-not $proc.HasExited -and (Get-Date) -lt $deadline) { Start-Sleep -Seconds 2 }
    if (-not $proc.HasExited) { Write-Host "timed out, killing"; Stop-Process -Id $proc.Id -Force }
    else { Write-Host "exit code: $($proc.ExitCode)" }
} finally { Pop-Location }

Write-Host "`n== SPFT log tail"
$dump = Get-ChildItem $logRoot -Directory -ErrorAction SilentlyContinue |
        Where-Object { $_.LastWriteTime -gt $before.AddSeconds(-5) } |
        Sort-Object LastWriteTime -Descending | Select-Object -First 1
if ($dump) {
    foreach ($f in @('QT_FLASH_TOOL.log', 'BROM_DLL_V5.log')) {
        $p = Join-Path $dump.FullName $f
        if (Test-Path $p) {
            Write-Host "--- $f"
            Get-Content $p -Tail 12 | ForEach-Object { "   $_" }
        }
    }
}

if ($Read) {
    if (Test-Path $Out) {
        Write-Host ("`nRESULT: read {0} bytes -> {1}" -f (Get-Item $Out).Length, $Out)
    } else { Write-Host "`nRESULT: no output file - read failed" }
} else {
    Write-Host "`nRESULT: check the log above for 'Download' success"
}
