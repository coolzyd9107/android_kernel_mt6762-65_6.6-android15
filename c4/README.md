# KeenPlus C4 (MT6762/MT6765) — GKI 6.6 port

This branch ports the same GKI 2.0 / Linux 6.6.143 kernel that already runs on
the Famue BF61 to the **KeenPlus C4**, an MT6762 player board.  The kernel and
the 40 out-of-tree SoC modules are shared with `main`; everything that is
specific to the C4 board lives in this directory.

```
c4/
├── c4img.py                  boot image (MediaTek legacy v2) parser/repacker
├── patch_boot.py             stock boot_a.img + Image.gz + stage-1 modules
├── patch_vendor.py           stage-2 modules -> vendor ext4 (debugfs)
├── lp.py                     liblp reader for the super image
├── stage_modules.py          split the build into stage 1 / stage 2
├── modules.stage1.list       SoC modules for the boot ramdisk
├── modules.stage2.list       SoC modules for /vendor/lib/modules
├── modules.board.stage1.list board modules for the boot ramdisk
├── modules.board.stage2.list board modules for /vendor/lib/modules
├── verify_image.py           post-pack checks (layout, KMI release, vermagic)
├── dts/
│   ├── c4-board-overlay.dts  touch on i2c0, accelerometer on i2c2
│   └── apply_overlay.py      merge the overlay into the stock FDT
├── selftest_boot.py          checks the boot packer against the stock image
└── selftest_stage.py         checks the stage splitter

c4_board_modules/             board drivers (see its own README)
├── panel-otm1282b.c          OTM1282B 720x1280 panel, DCS brightness
├── cst3xx_ts.c               Hynitron CST3xx touchscreen (i2c0 @ 0x5d)
├── c4_lcd_led.c              /sys/class/leds/lcd-backlight bridge
├── c4_vibrator.c             PMIC timed_output vibrator
└── msa311.c                  MSA311 accelerometer (mainline IIO driver)
```

## Device profile (read out of the stock firmware)

| Item | Value |
| --- | --- |
| Board / platform | `k62v1_64_bsp` / `mt6765` (MT6762 SoC, MediaTek BSP reference design) |
| Stock Android | 13 (API 33), `ro.board.first_api_level=30` |
| Stock kernel | Linux **4.19.191**, Android clang 11.0.1 |
| `boot_a` | 32 MiB, **legacy boot header v2**, page size 2048 |
| `vendor_boot_a`, `init_boot_a` | 64 MiB / 8 MiB, **all zero — unused** |
| `super` | liblp v10.2: `product_a`, `system_a/b`, `vendor_a` (351.7 MiB @ `0xC3300000`) |
| `vendor` ext4 | `/lib/modules` with 11 modules, **275 free blocks (1.1 MiB)** |
| `vbmeta_a` | AVB struct with `algorithm = NONE` → verification not enforced |
| `dtbo_a` | dt_table with 1 overlay (33 496 bytes) |
| Panel | OTM1282B (`otm1282b_hd720_jd4p7`), 720x1280 portrait, 4.7", MIPI-DSI — built into the 4.19 kernel |
| Touch | Hynitron CST3xx on i2c0 @ 0x5d (TP_RST GPIO174, EINT GPIO0, VLDO28) — built into the 4.19 kernel |
| Accelerometer | MSA311 on **i2c1 @ 0x62** — the running stock device enumerates `/sys/bus/i2c/devices/1-0062` (and 1-0068), while the dtbo's `gsensor@68` fragment points at i2c2 and is not what the hardware uses |
| Haptic | PMIC/regulator vibrator: stock exposes `/sys/class/leds/vibrator`, and `c4_vibrator.ko` provides that LED node plus `/sys/class/timed_output/vibrator/enable` |

The C4 is therefore *not* a GKI 2.0 device in stock form: it has no
`vendor_boot`, the kernel carries its own ramdisk and dtb, and every module
sits in `/vendor/lib/modules`.  The port has to work with that layout.

### Observed on the running stock device (adb)

```
model C4, Android 13, kernel 4.19.191 #1 SMP PREEMPT (Android clang 11.0.1)
ro.board.platform=mt6765   ro.secure=1   ro.debuggable=0   ro.adb.secure=1

input:  mtk-kpd, mtk-pmic-keys, mtk-tpd (event2), mt63xx-accdet Headset
i2c:    0-005d (touch)   1-0062, 1-0068 (sensors)
leds:   lcd-backlight, vibrator, mt6370_pmu_bled
graphics: fb0 / mtkfb (vendor framebuffer, no DRM node)
```

That is what the overlay and the board drivers are built against: touch on
i2c0@0x5d, accelerometer on i2c1@0x62, LED-class vibrator and backlight, and a
display path that is still MediaTek's `mtkfb` rather than DRM.

`c4/tools/flash-test.ps1` automates the first hardware pass: it dumps the stock
state, flashes a boot image, checks the props came from the new ramdisk and
probes whether fastbootd enumerates (`-Restore` puts the stock `boot_a` back).

## boot_a.img layout

`c4/patch_boot.py` writes exactly this layout, keeping the header metadata
(load addresses, cmdline, page size) and the dtb blob untouched:

```
0x0000            boot header v2 (1660 bytes) padded to 2048
0x0800            Image.gz                        (kernel_size)
+align(kernel)    ramdisk, gzip cpio with
                    lib/modules/*.ko              (ramdisk_size)
                    lib/modules/modules.load
+align(ramdisk)   dt_table blob wrapping the FDT   (dtb_size = 106558)
+align(dtb)       AVB vbmeta struct                (footer: vbmeta_offset/size)
end - 64          AVB footer ("AVBf", big endian)
```

Header fields that matter (little endian): `kernel_size @0x08`,
`kernel_addr @0x0c = 0x40080000`, `ramdisk_size @0x10`,
`ramdisk_addr @0x14 = 0x51b00000`, `tags_addr @0x20 = 0x47880000`,
`page_size @0x24 = 2048`, `header_version @0x28 = 2`, `header_size @0x66c = 1660`,
`dtb_size @0x670`, `dtb_addr @0x674 = 0x47880000`.

The stock image has ~10.9 MiB of slack after the dtb (the AVB blob sits at
`0x1596000`), which is what the 6.6 kernel and the stage-1 modules use.

## Module staging

Two sets, because the C4 has no separate vendor_boot to load modules early:

| Set | Location | Loaded by | Modules |
| --- | --- | --- | --- |
| stage 1 | boot ramdisk `lib/modules` | first-stage init (`modules.load`) | 27 SoC: clk, pinctrl, PMIC/regulators, RTC, keys, watchdog, mtk-sd, 8250, i2c, auxadc, tphy, musb, cmdq, mmsys, smi, iommu, mutex, dsi-phy, disp pwm, pwm_bl, drm |
| stage 2 | `/vendor/lib/modules` | init scripts + `modules.load` | 13 SoC: spm, cpufreq, thermal, pvr, audio (3), cfg80211, wmt/conn, wlan, bt |

The vendor init scripts insmod by *property-derived* names
(`wlan_drv_${ro.vendor.wlan.gen}.ko`, `${ro.vendor.wlan.chrdev}.ko`,
`bt_drv_${ro.vendor.bt.platform}.ko`), so the connectivity modules keep the
stock file names even though the kernel builds them differently:

| built as | installed as |
| --- | --- |
| `wlan_6765_axi.ko` | `wlan_drv_gen4m.ko` |
| `wmt_wifi_chrdev.ko` | `wmt_chrdev_wifi.ko` |

Board modules are listed in `modules.board.*.list`.  They are optional today:
`stage_modules.py` skips entries that were not built and prints a warning, so
the kernel boots with the SoC set while the board drivers are still missing.

## Stock images for CI

The workflow needs the untouched C4 `boot_a.img` and `vendor_a.img` and pulls
them from a release of this repository
(`C4_STOCK_RELEASE`, default `c4-stock-2026.12`).  If the assets are missing
the kernel/module artifacts are still built; the flashable images are skipped
with a warning.

Produce `vendor_a.img` from a stock `super.img` dump:

```bash
python3 c4/lp.py list super.img
python3 c4/lp.py extract super.img vendor_a vendor_a.img     # 368 828 416 bytes
sha256sum boot_a.img vendor_a.img
gh release create c4-stock-2026.12 boot_a.img vendor_a.img \
  --title "C4 stock images" --notes "unmodified boot_a.img / vendor_a.img from the C4 dump"
```

Other files from the dump (`super.img`, `vbmeta_a.img`, `dtbo_a.img`) are not
needed for a build; `vbmeta_a.img` only matters if verification is ever
re-enabled.

## Build

Locally, with a prepared `android15-6.6` KDIR (see the top-level README):

```bash
KDIR=/path/to/ack/out ./build.sh                     # 40 SoC modules -> out/*.ko
python3 c4/stage_modules.py --modules out --out dist/stages
python3 c4/patch_boot.py --stock boot_a.img \
    --kernel Image.gz --stage1 dist/stages/stage1 --out boot_a.img.new
python3 c4/patch_vendor.py --vendor vendor_a.img \
    --stage2 dist/stages/stage2 --out vendor_a.img.new
```

In CI the same steps run on every push to `KeenPlus-C4` (and on `v*` tags),
after the KMI-aligned kernel build; the workflow is `.github/workflows/build.yml`.

Run the self-checks against the real stock image at any time:

```bash
python3 c4/selftest_boot.py     # needs C4_STOCK_BOOT to point at boot_a.img
python3 c4/selftest_stage.py
```

Before flashing, `verify_image.py` re-reads the packed image and fails on the
things that break a boot or the KernelSU LKM selection: wrong page size or load
addresses, a missing dt_table, an inconsistent AVB footer, a kernel that is not
gzip, a release string without `android15-8`, a `modules.load` entry with no
file behind it, or modules whose `vermagic` does not match the kernel release.
The workflow runs it right after `patch_boot.py`.

## Flashing

`vbmeta_a.img` is unsigned, so boot/vendor can be replaced without touching it.

```bash
fastboot flash boot_a boot_a.img
fastboot reboot fastboot          # fastbootd, to reach the logical partitions
fastboot flash vendor_a vendor_a.img
fastboot reboot
```

`vendor_a` is a *logical* partition: plain fastboot (bootloader mode) cannot
write it, fastbootd can, and it resizes the logical partition if the new ext4
image is larger than the stock one.  The alternative is to write the patched
ext4 back into a copy of `super.img` at the extent reported by
`python3 c4/lp.py list super.img` and flash the whole super image.

Keep a copy of the stock `boot_a.img` / `vendor_a.img`: recovery is
`fastboot flash boot_a boot_a.stock.img` plus the stock vendor image.

### fastbootd / debuggable ramdisk

The stock ramdisk is a *user* build: `prop.default` carries `ro.adb.secure=1`,
`ro.secure=1` and `ro.debuggable=0`, which keeps adbd unprivileged on the boot
ramdisk and leaves `fastboot reboot fastboot` (fastbootd) unreachable.  Since
`vendor_a` is a logical partition, that blocks patching the vendor image from
the device side.

`patch_boot.py` therefore enforces the three properties from
[`ramdisk-props.txt`](ramdisk-props.txt) by default:

```
ro.adb.secure=0
ro.secure=0
ro.debuggable=1
```

Only the ramdisk copy of `prop.default` is rewritten (the `default.prop`
symlink, the rest of the ramdisk, the kernel, the dtb and the AVB trailer are
untouched); `--no-props` keeps the stock values and `--props FILE` applies a
different set.  `verify_image.py --expect-debug-props` checks the result and
the workflow runs it, so every CI boot image is fastbootd-capable.

To get fastbootd back on a stock device without waiting for a full build, the
stock kernel can be kept and only the ramdisk rebuilt:

```bash
python3 c4/patch_boot.py --stock boot_a.img --kernel Image.stock.gz \
    --out boot_a-debug.img            # prop.default patched, everything else stock
fastboot flash boot_a boot_a-debug.img
fastboot reboot fastboot                # fastbootd should now enumerate
```

**Verified on hardware** (C4, slot `_a`, `verifiedbootstate: orange`):

```
fastboot flash boot_a boot_a-debug.img   -> OKAY, device boots, adb back
adb reboot fastboot                       -> fastbootd up:
  getvar is-userspace        : yes
  getvar is-logical:vendor_a : yes
  getvar partition-size:vendor_a : 0x15FBE000   (= the 368 828 416 byte vendor)
fastboot flash vendor_a vendor_a.img      -> OKAY (352 MiB sparse, ~21 s)
```

Note that in *normal* boot the three properties still report `1/0/1`: the
ramdisk's `prop.default` is not what defines them there (vendor/system props
win, and a marker property injected into the ramdisk does not show up at all).
fastbootd, however, runs *from* the ramdisk, which is why the override fixes it.

## KMI / KernelSU

Nothing changed relative to `main`, which is the point: the kernel is built
with the DDK clang r510928 and the official `gki_defconfig`, keeps
`CONFIG_MODVERSIONS` and `CONFIG_CFI_CLANG`, and carries the
`6.6.143-android15-8-g<sha>-4k` release string that `ksud` parses to select
`aarch64/android15-6.6_kernelsu.ko`.  The workflow still diffs the built
`vmlinux.symvers` against the DDK `Module.symvers` and fails on more than 50
mismatching CRCs.  The out-of-tree modules are compiled with the same
toolchain and config, so their CRCs and kCFI hashes match too.

## Status and remaining work

Working now (verified against the stock images in this session):

* boot image repack: kernel, ramdisk with stage-1 modules, dtb and AVB trailer
  preserved; round-trip, size guard and ramdisk checks pass
  (`selftest_boot.py`).
* vendor image patch: modules replaced under `/lib/modules`, `modules.load` and
  `modules.dep` regenerated, free-space check, `e2fsck -fn` clean
  (verified on the real 351.7 MiB ext4).
* stage split for the 40 SoC modules with the C4 connectivty renames
  (`selftest_stage.py`).
* `super.img` vendor extraction is byte-identical to the stock partition.
* board drivers written (`c4_board_modules/`): OTM1282B panel, CST3xx touch,
  PMIC vibrator, LED backlight bridge, MSA311 accelerometer.  All five compile
  clean against ACK `android15-6.6` (`make O=out M=c4_board_modules ... modules`,
  11 objects, no errors or warnings) and the workflow builds them with the DDK
  clang; none has run on hardware yet.
* board DT overlay: `c4/dts/apply_overlay.py` merges the touch (i2c0 @ 0x5d,
  reset GPIO174, EINT GPIO0, VLDO28) and accelerometer (i2c2 @ 0x62) nodes into
  the stock FDT and `patch_boot.py --dtb` puts the merged FDT back into the
  boot image (verified: 106 494 -> 106 971 bytes, both nodes decompile out of
  the repacked image).

What the stock firmware told us, and how it was used:

* the panel is `otm1282b_hd720_jd4p7` (Himax OTM1282B, 720x1280, 4.7") — the
  `tpd-resolution = <0x2d0 0x500>` in the dtbo confirms 720x1280;
* the touch is a Hynitron CST3xx on **i2c0 at 0x5d**, TP_RST = **GPIO174**
  (`pinmux = 0xae00`), TP_EINT = **GPIO0**, powered from **VLDO28**;
* the vibrator is the PMIC one (`vibrator@0`, `vib_timer = 25`), not GT9764 —
  the GT9764/GT9772 strings in the stock kernel belong to other board variants;
* the accelerometer node is `gsensor@68` on i2c2, but an MSA311 answers on
  0x62/0x63, so the overlay uses 0x62.

Still open, in the order they block a working device:

1. **Display bring-up.**  The stock DT describes MediaTek's *vendor* display
   stack (`dispsys`, `dsi0`, `disp_ovl0`, `disp_mutex0`, `smi_common` ...),
   while this repository's `mediatek-drm` module is the **mainline-style**
   driver (`mediatek,mt6765-mmsys`, `mediatek,mt2701-dsi`, ...).  The nodes
   therefore have to be re-described with the mainline bindings (mmsys, mutex,
   ovl/rdma/color/ccorr/gamma/dsi + port/endpoint graph) before the panel can
   probe.  `panel-otm1282b.ko` is ready for that node
   (`keplus,c4-otm1282b`, `panel-timing`).
2. **Vendor init table for the panel.**  The stock 4.19 LCM driver keeps its
   command table in `.rodata` in a stripped image (no symbols, no `.rela.dyn`,
   no BTF, no pointer tables), so it could not be extracted statically.  The
   driver currently powers the panel with the generic DCS sequence
   (0x11 -> 0x29) plus the reset pulse and takes timings from DT; if the panel
   stays dark, drop the vendor table into `c4_panel_send_seq()`.
3. **Userspace glue / HALs.**  All the HAL binaries Android needs already ship
   in the stock vendor image, so nothing has to be written from scratch — the
   question is which kernel interface each one opens.  Checked against the
   stock binaries:

   | HAL (stock vendor) | opens | status |
   | --- | --- | --- |
   | `android.hardware.vibrator-service.mediatek` | `/sys/class/timed_output/vibrator/enable` | provided by `c4_vibrator.ko` |
   | `android.hardware.lights-service.mediatek` | `/sys/class/leds/lcd-backlight/brightness` | provided by `c4_lcd_led.ko` |
   | `android.hardware.sensors@2.X-subhal-mediatek.so` | `/dev/m_acc_misc`, `/dev/m_gyro_misc`, ... (MTK sensor misc nodes) | **not** provided by an IIO driver: either write a compat node for MTK's ioctl, or reuse the BF61 IIO HAL (`sensors_mt6765_iio.c`) and drop the MTK subhal |
   | `android.hardware.graphics.composer@2.1-service` | DRM (`/dev/dri/card0`) | blocked on the display DT work above |

   So the two "trivial" HAL paths are already covered by the board modules; the
   sensor stack needs a decision (MTK compat shim vs. BF61-style IIO HAL).
4. **Connectivity**: the 6.6 tree builds `connadp` but not `connfem`,
   `fmradio_drv_mt6631`, `gps_drv`, `met`, `fpsgo`, `trace_mmstat`.  The stock
   vendor rc files still insmod some of those names; expect harmless `insmod`
   failures until they are ported or the rc files are trimmed.
5. **Vendor free space**: 1.1 MiB free in the stock ext4.  Replacing the
   stock modules frees their blocks first, so the current set fits, but a
   larger module set needs the ext4 grown (the logical partition can be
   resized in fastbootd, the filesystem then needs `resize2fs`).

## First 6.6 boot attempt (from expdb)

The first 6.6 image booted and was reset before userspace, so `expdb` was
dumped and analysed (`D:\C4_Work\expdb.img`, 20 MiB, MTK exception database).
What it shows:

```
[0.000000] Linux version 6.6.143-android15-8-g170954b20ad9-4k
[0.000000] KASLR enabled
[0.000000] Machine model: MT6762V/WR
[0.000000] [Firmware Bug]: Kernel image misaligned at boot, please fix your bootloader!
[0.032607] CPU features: kernel page table isolation forced ON by KASLR
[0.421735] ashmem: initialized
[0.673024] Freeing initrd memory: 11592K          <-- last line
```

* the 11 592 KiB initrd is our rebuilt ramdisk, so the image we packed was the
  one that ran;
* the log stops right after `Freeing initrd memory` (a `rootfs_initcall`),
  i.e. inside the late-initcall phase, **before** `Run /init` - and there is no
  `Kernel panic` / `No working init found` anywhere in the dump, so the board
  was reset rather than a panic being printed;
* the bootloader puts the kernel at `0x40080000`, which is not 2 MiB aligned,
  and KASLR then forces KPTI on.

Two diagnostic images are built from the same release artifacts:

| image | change | purpose |
| --- | --- | --- |
| `boot_a-nokaslr.img` | `nokaslr ignore_loglevel initcall_debug` | whatever happens, the log names the last initcall reached |
| `boot_a-aligned.img` | the above + `--kernel-addr 0x40000000` (2 MiB aligned) | tests whether the misaligned load is what kills it |

`patch_boot.py --cmdline-append ...` and `--kernel-addr ...` produce them.

## 中文说明

C4 是 MT6762（BSP 参考板 `k62v1_64_bsp`，Android 13 / 4.19.191）播放器，
与 BF61 不是同一种镜像布局：它用 **Legacy boot header v2**（2048 页，内核 +
ramdisk + dtb 都在 boot 里），没有可用的 vendor_boot，模块放在 `super` 里
`vendor_a` 的 `/lib/modules`。所以不能照搬 BF61 的 vendor_boot 方案，本目录
把 stage-1 模块塞进 boot 的 ramdisk、stage-2 模块写回 vendor ext4。

已完成并针对真实 stock 镜像验证：boot 重打包（内核/ramdisk/模块/dtb/AVB
尾部都正确、空间够）、vendor 模块替换（`e2fsck` 干净）、40 个 SoC 模块的
stage 拆分与改名、dtb 叠加（触摸/加速度计节点合并进 stock FDT 再塞回 boot，
已验证能解出来）。KMI 与 BF61 完全一致（DDK clang r510928 + gki_defconfig +
CFI/MODVERSIONS + `-android15-8` 版本号），KernelSU LKM 可以继续用。

板级驱动已经从原厂镜像里把能挖的信息挖干净并写成模块：屏 OTM1282B
(720x1280)、触摸 CST3xx（i2c0 0x5d、TP_RST=GPIO174、EINT=GPIO0、VLDO28）、
PMIC 马达、背光 LED 桥、MSA311。**屏的初始化表**在 stock 内核里被剥成纯
.rodata（无符号、无重定位、无 BTF），静态分析拿不到，所以驱动先用通用 DCS
时序 + DT 参数，拿到原厂 GPL 源码后把表填进 `c4_panel_send_seq()` 即可。

显示要真正点亮，还差一步：原厂 DT 是 MTK *vendor* 显示栈（dispsys/dsi0/
disp_ovl0…），而本仓库的 `mediatek-drm` 是 mainline 风格驱动
（`mediatek,mt6765-mmsys` / `mediatek,mt2701-dsi`），需要把显示节点按 mainline
绑定重写（含 port/endpoint 图）。HAL 不用重写，stock vendor 里的 MTK HAL 都在，
但传感器 HAL 需要 MTK 的 sensor 节点接口（BF61 是自带 HAL 解决的）。
