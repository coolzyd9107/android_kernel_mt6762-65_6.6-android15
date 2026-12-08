# Famue BF61 / MT6765 GKI 6.6

This branch builds the BF61 fastboot images from the same kernel tree as
`main`, plus the 9 board modules from
[Chanyouhi/BF61-Linux6.6-Android17-ROM](https://github.com/Chanyouhi/BF61-Linux6.6-Android17-ROM).

## Artifacts

- `Image.gz`: raw kernel image
- `boot_a.img`: stock BF61 `boot_a` with `Image.gz` replaced
- `vendor_boot_a.img`: stock BF61 `vendor_boot_a` with the 31 stage-1 modules
  replaced (27 SoC + 4 board)
- `*-AK3.zip`: AnyKernel3 package for the kernel only
- `stage1-modules.tar.gz` / `stage2-modules.tar.gz`: module sets with
  `modules.load`
- `*-modules.tar.gz`: all 49 modules + symvers/config

## Flash

```
fastboot flash boot_a        boot_a.img
fastboot flash vendor_boot_a vendor_boot_a.img
fastboot reboot
```

`vbmeta_a`/`dtbo_a` are unchanged.

## Stage-2 modules

The stock `vendor_a.img` still contains the old stage-2 `.ko`.  After the
device boots with the new kernel, install the 18 stage-2 modules:

```
adb root
adb remount
adb push stage2/lib/modules/*.ko /vendor/lib/modules/
adb push stage2/lib/modules/modules.load /vendor/lib/modules/modules.load
adb push stage2/lib/modules/modules.dep  /vendor/lib/modules/modules.dep
adb reboot
```

`wlan_6765_axi` / `wmt_wifi_chrdev` replace the stock
`wlan_drv_gen4m` / `wmt_chrdev_wifi` names; the generated `modules.dep`
already uses the new names.
