# C4 test cycle automation (Windows)
#
# One command per experiment:
#   .\test-cycle.ps1 -Image D:\C4_Work\dist\recover\boot_a-nopmu2.img -Tag nopmu2
#   .\test-cycle.ps1 -DumpExpdb              # BROM: read expdb from the device
#   .\test-cycle.ps1 -Restore                # BROM: write the known-good boot back
#   .\test-cycle.ps1 -Status                 # where is the device right now
#
# Transport handling:
#   adb      -> reboot bootloader, flash, reboot, wait for adb (fully automatic)
#   fastboot -> flash directly
#   BROM     -> mtkclient (needs the "MediaTek USB Port" device bound to the
#               WinUSB/libusb driver once, e.g. with Zadig)
#
# mtkclient is expected at $MtkDir (default D:\C4_Work\tools\mtkclient) and its
# python deps (pyusb, pyserial, pycryptodome) in $Python.

[CmdletBinding()]
param(
    [string]$Image = "",
    [string]$Tag = "",
    [int]$WaitSeconds = 150,
    [switch]$DumpExpdb,
    [switch]$Restore,
    [switch]$Status,
    [string]$Python = 'C:\Users\coolzyd\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe',
    [string]$MtkDir = 'D:\C4_Work\tools\mtkclient',
    [string]$OutDir = 'D:\C4_Work\dist\expdb',
    [string]$GoodBoot = 'D:\C4_Work\dist\recover\boot_a-debug.img'
)

$ErrorActionPreference = 'Continue'
$adb = Join-Path $env:LOCALAPPDATA 'Android\Sdk\platform-tools\adb.exe'
$fb = Join-Path $env:LOCALAPPDATA 'Android\Sdk\platform-tools\fastboot.exe'
New-Item -ItemType Directory -Force -Path $OutDir | Out-Null

function Get-AdbSerial {
    foreach ($line in (& $adb devices 2>&1)) {
        if ($line -match '^(\S+)\s+device\s*$') { return $Matches[1] }
    }
    return $null
}
function Get-FastbootSerial {
    foreach ($line in (& $fb devices 2>&1)) {
        if ($line -match '^(\S+)\s+fastboot\s*$') { return $Matches[1] }
    }
    return $null
}
function Test-Brom {
    $dev = Get-PnpDevice -PresentOnly -ErrorAction SilentlyContinue |
        Where-Object { $_.InstanceId -match 'VID_0E8D&PID_(0003|2000|2001)' }
    return [bool]$dev
}
function Invoke-Mtk {
    param([string[]]$MtkArgs)
    if (-not (Test-Path $MtkDir)) { throw "mtkclient not found at $MtkDir" }
    Push-Location $MtkDir
    try {
        & $Python -m mtkclient @MtkArgs
        return $LASTEXITCODE
    } finally { Pop-Location }
}

if ($Status) {
    $a = Get-AdbSerial; if (-not $a) { $a = '-' }
    $f = Get-FastbootSerial; if (-not $f) { $f = '-' }
    $b = Test-Brom
    Write-Host ("adb      : " + $a)
    Write-Host ("fastboot : " + $f)
    Write-Host ("BROM     : " + $b)
    Get-PnpDevice -PresentOnly -ErrorAction SilentlyContinue |
        Where-Object { $_.InstanceId -match 'VID_0E8D' } |
        Select-Object Status, Class, FriendlyName | Format-Table -AutoSize | Out-String | Write-Host
    return
}

# ---------- BROM operations ----------
if ($DumpExpdb -or $Restore) {
    if (-not (Test-Brom)) {
        Write-Host "Device is not in BROM.  Hold Vol+ and Vol- while plugging USB, then rerun."
        return
    }
    if ($DumpExpdb) {
        $stamp = Get-Date -Format 'HHmmss'
        $out = Join-Path $OutDir "expdb-$Tag-$stamp.img"
        Write-Host "== reading expdb -> $out"
        Invoke-Mtk @('r', 'expdb', $out) | Out-Null
        if (Test-Path $out) {
            Write-Host ("   " + (Get-Item $out).Length + " bytes")
            & $Python 'D:\C4_Work\_work\expdb_summary.py' $out
        }
    }
    if ($Restore) {
        Write-Host "== writing $GoodBoot to boot_a"
        Invoke-Mtk @('w', 'boot_a', $GoodBoot) | Out-Null
        Write-Host "== resetting"
        Invoke-Mtk @('reset') | Out-Null
    }
    return
}

if (-not $Image) { Write-Host "Nothing to do: pass -Image, -DumpExpdb, -Restore or -Status"; return }
if (-not (Test-Path $Image)) { Write-Host "image not found: $Image"; return }
Write-Host ("image  : " + $Image)
Write-Host ("sha256 : " + (Get-FileHash $Image -Algorithm SHA256).Hash.ToLower())

# ---------- flash via adb/fastboot ----------
$serial = Get-AdbSerial
if ($serial) {
    Write-Host "== adb: $serial, rebooting to bootloader"
    & $adb -s $serial reboot bootloader 2>&1 | Out-Null
    Start-Sleep -Seconds 12
} elseif (-not (Get-FastbootSerial)) {
    Write-Host "No adb and no fastboot.  If the device is looping, go to BROM and run -Restore."
    return
}

if (-not (Get-FastbootSerial)) { Write-Host "== fastboot not up, aborting"; return }
Write-Host "== flashing boot_a"
& $fb flash boot_a $Image 2>&1 | Select-Object -Last 2 | ForEach-Object { "   $_" }
& $fb reboot 2>&1 | Out-Null

Write-Host "== waiting for adb ($WaitSeconds s)"
$deadline = (Get-Date).AddSeconds($WaitSeconds)
$up = $null
while ((Get-Date) -lt $deadline) {
    Start-Sleep -Seconds 3
    $up = Get-AdbSerial
    if ($up) { break }
}

$log = Join-Path $OutDir ("boot-" + (($Tag, (Get-Date -Format 'HHmmss')) | Where-Object { $_ } | Select-Object -First 1) + ".log")
if ($up) {
    Write-Host "*** BOOT OK ($up) ***"
    $lines = @()
    $lines += "kernel : " + ((& $adb -s $up shell 'uname -r' 2>&1) -join '')
    foreach ($p in @('ro.product.model','sys.boot_completed','ro.debuggable','ro.board.platform')) {
        $lines += ("{0,-20} {1}" -f $p, ((& $adb -s $up shell "getprop $p" 2>&1) -join ''))
    }
    $lines += "cmdline: " + ((& $adb -s $up shell 'cat /proc/cmdline' 2>&1) -join '')
    $lines += "--- dmesg (filtered) ---"
    $lines += (& $adb -s $up shell 'dmesg' 2>&1 | Select-String -Pattern 'mtk|mt6|i2c|mmc|clk|pinctrl|drm|panel|cst3|msa311|vibrat|backlight' | Select-Object -First 200)
    $lines += "--- pstore ---"
    $lines += (& $adb -s $up shell 'ls -l /sys/fs/pstore' 2>&1)
    $lines | Tee-Object -FilePath $log | Write-Host
    Write-Host "log: $log"
} else {
    Write-Host "*** NO ADB - device is hanging ***"
    Write-Host "Next: put the device into BROM (Vol+ + Vol- while plugging USB), then:"
    Write-Host "  .\test-cycle.ps1 -DumpExpdb -Tag $Tag -Restore"
}
