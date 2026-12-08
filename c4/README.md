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
├── modules.board.stage1.list board modules for the boot ramdisk (optional)
├── modules.board.stage2.list board modules for /vendor/lib/modules (optional)
├── verify_image.py           post-pack checks (layout, KMI release, vermagic)
├── selftest_boot.py          checks the boot packer against the stock image
└── selftest_stage.py         checks the stage splitter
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
| Panel | OTM1282B, 1280x720 (HD720), MIPI-DSI — built into the 4.19 kernel |
| Touch | Hynitron CST3xx over I2C — built into the 4.19 kernel |
| Accelerometer | MSA311 (I2C) |
| Haptic | GT9764AF / GT9772AF (I2C) |

The C4 is therefore *not* a GKI 2.0 device in stock form: it has no
`vendor_boot`, the kernel carries its own ramdisk and dtb, and every module
sits in `/vendor/lib/modules`.  The port has to work with that layout.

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

Still open, in the order they block a first boot:

1. **Board modules** (`c4_board_modules/`, device repository): panel
   `panel-otm1282b`, touch `cst3xx_ts`, backlight `c4_lcd_led`, haptic
   `c4_vibrator`, accelerometer `msa311`.

   The stock 4.19 kernel names the panel explicitly —
   `lanse otm1282b_hd720_jd4p7 boe` with `1280x720` — so it is an OTM1282B
   controller on a 4.7" JDI HD720 panel.  The LCM driver is compiled into that
   kernel, so its init sequence has to come either from KeenPlus' GPL source
   drop or be recovered from the Image (BTF/kallsyms carry the `lcm_drv`
   symbols and the command tables live in `.rodata`).
   [`jmpfbmx/MTK_LCM_Collection`](https://github.com/jmpfbmx/MTK_LCM_Collection)
   has MTK-format LCM drivers as a reference for the structure, but not this
   panel.

   Touch is a Hynitron CST3xx (`Hynitron_MTK_CST3XX_Driver_V1.2_20190717` in
   the stock kernel).  Upstream has a clean driver to start from:
   [`hynitron_cstxxx.c`](https://git.kernel.org/pub/scm/linux/kernel/git/torvalds/linux.git/tree/drivers/input/touchscreen/hynitron_cstxxx.c)
   — port it as a module and take the I2C address / reset / IRQ lines from the
   stock dtb.  The accelerometer (`msa311`) already exists in the BF61 device
   repository and can be reused; the GT9764AF/GT9772AF haptic needs a small
   I2C driver.
2. **dtb for 6.6**: the stock 106 KiB dt_table is kept as-is.  MTK's vendor
   drivers keep their own bindings, so it is the best starting point, but the
   `mt6765` display/clock/regulator nodes may need fixes once the panel driver
   exists.  Any new board node (panel, touch, haptic) has to be added there —
   `c4/patch_boot.py --dtb` already accepts a replacement FDT (it is wrapped
   into the dt_table container automatically).
3. **Userspace glue**: C4's Android 13 vendor uses MTK HIDL HALs; BF61 needed
   its own HALs and `.rc` additions (`bf61_hals`, `bf61_vendor`).  The
   equivalents (`c4_hals`, `c4_vendor`) do not exist yet.
4. **Connectivity**: the 6.6 tree builds `connadp` but not `connfem`,
   `fmradio_drv_mt6631`, `gps_drv`, `met`, `fpsgo`, `trace_mmstat`.  The stock
   vendor rc files still insmod some of those names; expect harmless `insmod`
   failures until they are ported or the rc files are trimmed.
5. **Vendor free space**: 1.1 MiB free in the stock ext4.  Replacing the
   stock modules frees their blocks first, so the current set fits, but a
   larger module set needs the ext4 grown (the logical partition can be
   resized in fastbootd, the filesystem then needs `resize2fs`).

## 中文说明

C4 是 MT6762（BSP 参考板 `k62v1_64_bsp`，Android 13 / 4.19.191）播放器，
与 BF61 不是同一种镜像布局：它用 **Legacy boot header v2**（2048 页，内核 +
ramdisk + dtb 都在 boot 里），没有可用的 vendor_boot，模块放在 `super` 里
`vendor_a` 的 `/lib/modules`。所以不能照搬 BF61 的 vendor_boot 方案，本目录
把 stage-1 模块塞进 boot 的 ramdisk、stage-2 模块写回 vendor ext4。

已完成并针对真实 stock 镜像验证：boot 重打包（内核/ramdisk/模块/dtb/AVB
尾部都正确、空间够）、vendor 模块替换（`e2fsck` 干净）、40 个 SoC 模块的
stage 拆分与改名。KMI 与 BF61 完全一致（DDK clang r510928 + gki_defconfig +
CFI/MODVERSIONS + `-android15-8` 版本号），KernelSU LKM 可以继续用。

还差板级驱动（OTM1282B 屏、CST3xx 触摸、GT9764 马达、MSA311、背光）和 HAL，
以及 6.6 下的 dtb 适配；这些是第一次开机前必须补的部分，见上面英文列表。
