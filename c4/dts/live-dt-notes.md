# C4 live device tree survey (Android 13 stock kernel, LK's DT + vendor dtbo)

Read from `/proc/device-tree` on the booted stock 4.19 kernel.  The kernel does
**not** use the DTB inside the boot image: LK boots it with the FDT embedded in
`lk_a.img` (offset `0xbca20`, 106,494 bytes) merged with the overlay from the
`dtbo` partition, and it rewrites `/model` at runtime (the string is not even in
its embedded FDT).  The `dtbo_a` rebuild we tried did not change what the kernel
saw, and a `model=` override is useless as a marker - use a node instead.

## Hardware nodes that already exist

| hardware | node | compatible |
| --- | --- | --- |
| touch (CST3xx @ 0x5d) | `/i2c0@11007000/cap_touch@5d` | `mediatek,cap_touch` |
| accelerometer (MSA311 @ 0x62) | `/i2c1@11008000/msa311@62` | `mediatek,gsensor_msa311` |
| accelerometer (other @ 0x68) | `/i2c1@11008000/gsensor@68` | `mediatek,gsensor` |
| camera | `/i2c2@11009000/camera_main@1a` | (vendor) |
| ext buck | `/i2c6@1100d000/ext_buck_vgpu@55` | (vendor) |
| vibrator | `/regulator_vibrator` | `regulator-vibrator` |
| torch/led | `/flashlights_mt6370` | `mediatek,flashlights_mt6370` |
| display subsystem | `/dispsys`, `/dispsys_config@14000000` | `mediatek,dispsys` |
| dsi | `/dsi0@14014000` | `mediatek,dsi0` |
| ovl / mutex / pwm | `/disp_ovl0@1400b000`, `/disp_mutex0@14001000`, `/disp_pwm@1100e000` | `mediatek,disp_*` |
| fbdev | `/mtkfb@0` | `mediatek,mtkfb` |
| PMIC | `/mt6370_pmu_dts`, `/mt6370_pmu_eint`, `/charger`, `/accdet` | (vendor) |

Board modules must match these **vendor** compatible strings, not the upstream
ones (`hynitron,cst3xx`, `memsensing,msa311`).

## Framebuffer handed over by the bootloader

`/chosen` carries LK's atags (big-endian cells / strings):

```
atag,videolfb-fb_base_h    0x00000000
atag,videolfb-fb_base_l    0x5e605000      <- framebuffer physical base
atag,videolfb-vramSize     0x017bb000      <- 24.9 MiB
atag,videolfb-fps          0x00001770      (6000)
atag,videolfb-islcmfound   0x00000001
atag,videolfb-islcm_inited 0x00000000
atag,videolfb-lcmname      "nt35695B_fhd_dsi_cmd_auo_rt5081_drv"
atag,videolfb              ... "otm1282b_hd720_jd4p7"  <- real panel, 720x1280
```

So LK already brings the panel up (the boot logo is on screen) and the
framebuffer address/size are known: a simple-framebuffer style driver can expose
it to DRM/fbdev without porting MTK's `dispsys`.

`/chosen/bootargs` is LK's kernel command line (the one the kernel really uses),
for example:

```
console=tty0 console=ttyS0,921600n1 vmalloc=400M slub_debug=OFZPU page_owner=on
swiotlb=noforce androidboot.hardware=mt6765 maxcpus=8 ...
```

Note the debug switches: the boot image's cmdline is ignored, `bootconfig` keys
must be prefixed with `kernel.` to become parameters, and `early_param`s
(`nokaslr`, `ignore_loglevel`, `maxcpus`, `vmalloc`, `swiotlb`, ...) can never be
injected that way.
