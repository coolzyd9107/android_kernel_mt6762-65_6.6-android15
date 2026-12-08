# MT6765-GKI-6.6-Kernel

Out-of-tree GKI 2.0 kernel modules for MediaTek MT6765 / MT6762 (Android 15 ACK / Linux 6.6).

联发科 MT6765 / MT6762 平台面向 Android 15 GKI 2.0（Linux 6.6）的外部内核驱动模块源码。

## Overview / 概述

- **Base kernel / 基础内核**: Unmodified Google `android15-6.6` ACK (`6.6.143-android15-8`, commit `170954b20ad9307c64c3ce705b609f50852e65ad`, build `16498190`, `gki_defconfig`)
- **Why only `modules/` / 为什么只有外部模块**: Under Android GKI 2.0, the core Linux 6.6 kernel image (`Image.gz`) is built unmodified from upstream Google Android Common Kernel ([`kernel/common`](https://android.googlesource.com/kernel/common), branch `android15-6.6`) with zero in-tree MediaTek patches. All MT6765 / MT6762 SoC drivers live out-of-tree in `modules/`.
- **Target SoC / 目标芯片**: MediaTek MT6765 / MT6762 (Cortex-A53, PowerVR GE8320, MT6357 PMIC/Codec, MT6631 Wi-Fi/BT)
- **Scope / 范围**: SoC-generic drivers only (40 `.ko` modules). Board-specific peripheral drivers (panels, touchscreens, sensors, chargers) are maintained separately in device repositories.
- **Prebuilt SoC bundle / 预编译开发包**: Download `mt6765-gki-6.6.143-prebuilt-v2.0.1.tar.gz` (`Image.gz` + 40 compiled SoC `.ko` modules + `Module.symvers` + `gki_defconfig`) from [Releases (`v2.0.1`)](https://github.com/Chanyouhi/MT6765-GKI-6.6-Kernel/releases/tag/v2.0.1).
- **Reference device / 参考设备仓库**: [Chanyouhi/BF61-Linux6.6-Android17-ROM](https://github.com/Chanyouhi/BF61-Linux6.6-Android17-ROM)

## Branches / 分支

`main` builds the SoC modules only.  Device branches add the board packaging on
top of it and are expected to be checked out on their own:

| Branch | Device | Packaging |
| --- | --- | --- |
| `main` | – | SoC modules, `Image.gz`, AK3 |
| `Famue-BF61` | Famue BF61 (MT6765) | `bf61/`: boot_a, vendor_boot_a, vendor_a (GKI v3/v4 layout) |
| `KeenPlus-C4` | KeenPlus C4 (MT6762) | `c4/`: boot_a (legacy v2 + ramdisk modules), vendor_a inside super |

KeenPlus C4 notes / C4 说明: the C4 ships a 4.19 kernel with a legacy boot
image and modules in the vendor partition, so the port moves the boot-critical
modules into the boot ramdisk and rewrites `vendor_a` — see
[`c4/README.md`](c4/README.md) for the image layout, the module split, the
flashing steps and what is still missing.

## Directory Structure / 目录结构

```text
MT6765-GKI-6.6-Kernel/
├── build.sh                          # Standalone one-command build script for all 40 modules
├── gki_meta/
│   ├── gki-info.txt                  # Upstream ACK release/build metadata
│   ├── gki_defconfig                 # Upstream gki_defconfig
│   ├── ack_gcc_out.config            # Kernel .config used for 6.6.143-android15-8
│   ├── Module.symvers                # GKI kernel symbol table
│   └── ack_gcc_s2_combined.symvers   # Combined GKI + Stage-1 symbol table
├── vendor_headers/                   # Minimal self-contained MediaTek headers required by conn/
├── modules/
│   ├── stage1/   (11 modules)        # Core boot drivers
│   ├── stage2/   (25 modules)        # Display, GPU, USB, audio, connectivity, SoC drivers
│   ├── spm/      (1 module)          # SPM/PSCI deep suspend driver
│   └── extra/    (3 modules)         # sysirq, efuse, pwm_bl
└── configs/
    ├── soc_modules_stage1.list
    └── soc_modules_stage2.list
```

## Module List (40 Modules) / 模块清单

### Core Boot (`modules/stage1/` + `modules/extra/`, 14 modules)
- Clocks & pinctrl: `clk-mtk-bf61`, `pinctrl-mt6765-bf61`, `irq-mtk-sysirq`, `nvmem-mtk-efuse`
- PMIC & power domains: `mtk-pm-domains`, `mtk-pmic-wrap`, `mt6397-core`, `mt6357-regulator`, `rtc-mt6397`, `mtk-pmic-keys`
- Storage, UART, watchdog, backlight: `mtk-sd`, `8250_mtk`, `mtk_wdt` (reboot notifier sets `WDT_NONRST_REG2 = 3` for `adb reboot bootloader`), `pwm_bl`

### SoC Subsystems (`modules/stage2/` + `modules/spm/`, 26 modules)
- Display & media: `mtk-smi`, `mtk_iommu`, `mtk-cmdq-mailbox`, `mtk-mmsys`, `mtk-mutex`, `mediatek-drm`, `pwm-mtk-disp`, `phy-mtk-mipi-dsi-drv`
- GPU: `pvrsrvkm` (PowerVR Rogue GE8320)
- USB: `phy-mtk-tphy`, `musb_hdrc`, `mediatek_musb`
- Audio: `snd-soc-mt6357` (includes PMIC ACCDET EINT0 3.5mm jack detection), `snd-soc-mt6765-afe`, `snd-soc-mt6765-mt6357`
- Connectivity (MT6631): `cfg80211`, `wmt_drv`, `connadp`, `wlan_6765_axi`, `wmt_wifi_chrdev`, `bt_drv_connac1x`
- SoC misc & suspend: `i2c-mt65xx`, `mt6577_auxadc`, `mtk_thermal`, `mt6765-cpufreq`, `mt6765_spm_gki`

## Build Instructions / 编译步骤

### 1. Fetch and prepare the upstream GKI 6.6 kernel
```bash
git clone --depth=1 https://android.googlesource.com/kernel/common -b android15-6.6 ack_common
cd ack_common
git fetch --depth=1 origin 170954b20ad9307c64c3ce705b609f50852e65ad
git checkout 170954b20ad9307c64c3ce705b609f50852e65ad

mkdir -p out
cp /path/to/MT6765-GKI-6.6-Kernel/gki_meta/ack_gcc_out.config out/.config
make O=out ARCH=arm64 CROSS_COMPILE=aarch64-linux-gnu- olddefconfig
make O=out ARCH=arm64 CROSS_COMPILE=aarch64-linux-gnu- -j$(nproc) Image.gz modules_prepare
```

### 2. Build all 40 out-of-tree MT6765 modules
```bash
KDIR=/path/to/ack_common/out ./build.sh
```
Compiled `.ko` modules and `MT6765_SoC.symvers` are written to `./out/`.

## License & Upstream Source Attribution / 开源协议与上游源码声明

- **Linux Kernel & Android Common Kernel (`Image.gz`)**: Licensed under the **GNU General Public License v2.0 (GPL-2.0)**. Upstream source: [Google Android Common Kernel (`kernel/common`)](https://android.googlesource.com/kernel/common), branch `android15-6.6`, commit `170954b20ad9307c64c3ce705b609f50852e65ad`, built with `gki_defconfig`.
- **Out-of-tree kernel modules (`modules/`, `vendor_headers/`)**: Licensed under **GPL-2.0** (see [`LICENSE`](LICENSE)), except where individual source files declare compatible dual licenses (e.g., Imagination PowerVR `modules/stage2/pvr/` under **Dual MIT/GPL-2.0**, and portions of `modules/stage2/conn/` under **Dual BSD/GPL-2.0**). Original copyright notices and SPDX headers are preserved in each file.
