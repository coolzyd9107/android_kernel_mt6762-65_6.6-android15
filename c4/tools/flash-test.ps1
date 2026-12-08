# C4 flash / bring-up test script (Windows)
#
# Runs the first-hardware test of the C4 port on a device reachable over adb:
#   1. records the stock state (props, kernel, i2c/led/input inventory)
#   2. flashes a boot image (default: dist/boot_a-debug.img, stock kernel +
#      debuggable prop.default) and checks that it still boots
#   3. checks whether fastbootd now enumerates
#
# Usage:
#   .\c4\tools\flash-test.ps1                      # dry run: collect state only
#   .\c4\tools\flash-test.ps1 -Flash               # flash the debug boot image
#   .\c4\tools\flash-test.ps1 -Flash -Image <path> # flash something else
#   .\c4\tools\flash-test.ps1 -Restore             # put the stock boot_a back
#
# The stock boot image must be at dist\c4-stock\boot_a.img (it is the one that
# goes back on -Restore).

[CmdletBinding()]
param(
    [switch]$Flash,
    [switch]$Restore,
    [string]$Image,
    [string]$PlatformTools = "$env:LOCALAPPDATA\Android\Sdk\platform-tools"
)

$ErrorActionPreference = 'Stop'
$adb = Join-Path $PlatformTools 'adb.exe'
$fastboot = Join-Path $PlatformTools 'fastboot.exe'
$root = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
if (-not $Image) { $Image = Join-Path $root 'dist\boot_a-debug.img' }
$stockBoot = Join-Path $root 'dist\c4-stock\boot_a.img'

function Show-State {
    Write-Host "=== stock state ==="
    foreach ($p in @('ro.product.model', 'ro.build.version.release', 'ro.board.platform',
                     'ro.secure', 'ro.debuggable', 'ro.adb.secure')) {
        $v = (& $adb shell getprop $p 2>$null) -join ''
        Write-Host ("  {0,-24} {1}" -f $p, $v)
    }
    Write-Host "  kernel: $((& $adb shell uname -r 2>$null) -join '')"
    Write-Host "  touch : $((& $adb shell 'ls /sys/bus/i2c/devices/ | tr "\n" " "' 2>$null) -join '')"
    Write-Host "  leds  : $((& $adb shell 'ls /sys/class/leds/ | tr "\n" " "' 2>$null) -join '')"
    Write-Host "  input : $((& $adb shell 'cat /proc/bus/input/devices | grep Name=' 2>$null) -join '; ')"
    Write-Host "  fb    : $((& $adb shell 'ls /sys/class/graphics/' 2>$null) -join ' ')"
}

function Wait-ForAdb([int]$TimeoutSec = 180) {
    $deadline = (Get-Date).AddSeconds($TimeoutSec)
    while ((Get-Date) -lt $deadline) {
        $out = (& $adb devices 2>$null) -join "`n"
        if ($out -match '(\S+)\s+device') { return $Matches[1] }
        Start-Sleep -Seconds 3
    }
    throw "device did not come back on adb within $TimeoutSec s"
}

if (-not (Test-Path $adb)) { throw "adb not found at $adb" }

& $adb start-server | Out-Null
$devices = & $adb devices
if (-not (($devices -join "`n") -match '\bdevice\b')) {
    throw "no device on adb - connect the C4 (screen unlocked, USB debugging on) first"
}

Show-State

if ($Restore) {
    if (-not (Test-Path $stockBoot)) { throw "stock boot image not found: $stockBoot" }
    Write-Host "`n=== restore stock boot_a ==="
    & $adb reboot bootloader
    Start-Sleep -Seconds 8
    & $fastboot devices
    & $fastboot flash boot_a $stockBoot
    & $fastboot reboot
    Wait-ForAdb | Out-Null
    Write-Host "restored; device is back on adb"
    exit 0
}

if (-not $Flash) {
    Write-Host "`n(dry run - pass -Flash to write $Image)"
    exit 0
}

if (-not (Test-Path $Image)) { throw "image not found: $Image" }
Write-Host "`n=== flash $Image ==="
Write-Host ("  sha256: " + (Get-FileHash $Image -Algorithm SHA256).Hash.ToLower())

& $adb reboot bootloader
Start-Sleep -Seconds 8
$fb = & $fastboot devices
if (-not $fb) { throw "fastboot does not see the device in bootloader mode" }
Write-Host "  fastboot: $fb"

& $fastboot flash boot_a $Image
if ($LASTEXITCODE -ne 0) { throw "fastboot flash failed" }
& $fastboot reboot

Write-Host "`n=== after reboot ==="
$serial = Wait-ForAdb
Write-Host "  adb serial: $serial"
foreach ($p in @('ro.secure', 'ro.debuggable', 'ro.adb.secure')) {
    $v = (& $adb shell getprop $p 2>$null) -join ''
    Write-Host ("  {0,-16} {1}" -f $p, $v)
}
$kernel = (& $adb shell uname -r 2>$null) -join ''
Write-Host "  kernel: $kernel"

Write-Host "`n=== fastbootd test ==="
& $adb reboot fastboot
Start-Sleep -Seconds 15
$fbd = & $fastboot devices
if ($fbd) {
    Write-Host "  PASS: fastbootd enumerates -> $fbd"
    Write-Host "  logical partitions:"
    & $fastboot getvar all 2>&1 | Select-String -Pattern 'partition-type:vendor|is-logical:vendor|has-slot:vendor'
    Write-Host "`n  next: fastboot flash vendor_a dist\vendor_a.img ; fastboot reboot"
} else {
    Write-Host "  FAIL: fastbootd still does not enumerate"
    Write-Host "  collect: adb devices / fastboot devices / dmesg | grep -i fastbootd"
}
