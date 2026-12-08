# KeenPlus C4 board modules

Board-specific drivers for the C4, built out-of-tree against the same GKI 6.6
`KDIR` as the SoC modules (the workflow does this automatically when this
directory exists):

```bash
make -C $KDIR M=$PWD \
     KBUILD_EXTRA_SYMBOLS=dist/modules/MT6765_SoC.symvers \
     ARCH=arm64 LLVM=1 LLVM_IAS=1 CROSS_COMPILE=aarch64-linux-gnu- modules
```

| Module | Stage | Binds to | Evidence |
| --- | --- | --- | --- |
| `panel-otm1282b.ko` | 1 | `keplus,c4-otm1282b` (MIPI-DSI) | stock 4.19 kernel identifies `otm1282b_hd720_jd4p7` (Himax OTM1282B, 720x1280, 4.7") |
| `cst3xx_ts.ko` | 1 | `hynitron,cst3xx` (i2c0 @ 0x5d) | stock kernel carries `Hynitron_MTK_CST3XX_Driver_V1.2`; dtbo fragment@23 `cap_touch@5d`, fragment@55 gives TP_RST=GPIO174 and TP_EINT=GPIO0 |
| `c4_lcd_led.ko` | 1 | LED class `lcd-backlight` | Android lights HAL writes `/sys/class/leds/lcd-backlight`; bridges to the panel's DCS 0x51 backlight |
| `msa311.ko` | 2 | `memsensing,msa311` (i2c1 @ 0x62) | stock kernel contains the MSA311 driver strings; the running device enumerates it as `/sys/bus/i2c/devices/1-0062`; upstream IIO driver, GPL-2.0, taken verbatim from mainline (Dmitry Rokosov) |
| `c4_vibrator.ko` | 2 | `mediatek,vibrator` | dtbo fragment@1 `vibrator@0`; the stock kernel exposes `/sys/class/leds/vibrator`, so the module provides both that LED node and `/sys/class/timed_output/vibrator/enable` |

## Notes

* **Touch.** The CST3xx protocol (16-bit little-endian register addresses, a
  28-byte report at 0x00d0 closed with the 3-byte command 0xab00d0, the
  point packing and the 0xab check byte) is the one documented by the upstream
  `hynitron_cstxxx.c` driver (Chris Morgan, 2022, GPL-2.0).  The bootloader
  leaves the controller configured, so the driver only reads reports; pass
  `hynitron,reset-on-probe` in the DT if a reset is needed.  If the C4 part
  turns out to be the 32-bit-register CST3530 variant, the read/write helpers
  are the only thing to change.
* **Panel.** The stock 4.19 LCM driver keeps its full init table in `.rodata`
  and the image is stripped (no symbols, no relocations, no BTF), so the table
  could not be extracted by static analysis.  The driver therefore powers the
  panel with the generic DCS sequence (exit sleep -> display on) plus the
  reset pulse, and takes all timings from `panel-timing` in the DT.  If the
  panel stays dark, the vendor init table has to be dropped into
  `c4_panel_send_seq()`.
* **Accelerometer.** The stock dtbo puts `gsensor@68` on i2c2, but an MSA311
  answers on 0x62/0x63, so the overlay uses 0x62; if the part is not an MSA311
  the node simply fails to probe.
* **Haptics.** The PMIC rail is not described in the stock DT; add
  `vibr-supply = <&...>` to `vibrator@0` (or a `vibr` regulator) when the
  board wiring is known.  Without it the timed_output node still appears, so
  Android's vibrator HAL does not hang.

None of these drivers has been run on hardware yet.  All five compile clean
against `kernel/common` `android15-6.6`:

```bash
git clone --depth=1 -b android15-6.6 \
  https://mirrors.tuna.tsinghua.edu.cn/git/AOSP/kernel/common ~/ack-6.6
make -C ~/ack-6.6 O=out ARCH=arm64 CROSS_COMPILE=aarch64-linux-gnu- defconfig
make -C ~/ack-6.6 O=out ARCH=arm64 CROSS_COMPILE=aarch64-linux-gnu- modules_prepare
make -C ~/ack-6.6 O=out M=$PWD ARCH=arm64 CROSS_COMPILE=aarch64-linux-gnu- \
     KBUILD_MODPOST_WARN=1 modules
```

(`KBUILD_MODPOST_WARN=1` is only needed for this standalone check: without a
built vmlinux there is no `Module.symvers`.  The CI builds them against the
real KDIR, where modpost runs for real.)
