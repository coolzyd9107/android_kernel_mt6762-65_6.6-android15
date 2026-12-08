#!/usr/bin/env python3
"""Split the BF61 modules into the vendor_boot stage-1 set and the vendor
stage-2 set, using the device's modules.load.stage1/2 order.

Usage:
  stage_modules.py --soc DIR --board DIR --bf61 DIR --out DIR
"""

import argparse
import os
import shutil

# The repo builds slightly different connectivity module names than the
# stock vendor image.  Keep their position in modules.load.stage2.
RENAME = {
    "wlan_drv_gen4m": "wlan_6765_axi",
    "wmt_chrdev_wifi": "wmt_wifi_chrdev",
}


def load_list(path):
    out = []
    for line in open(path):
        line = line.strip()
        if line and not line.startswith("#"):
            out.append(line[:-3] if line.endswith(".ko") else line)
    return out


def index_modules(*dirs):
    mods = {}
    for d in dirs:
        for name in os.listdir(d):
            if name.endswith(".ko"):
                mods[name[:-3]] = os.path.join(d, name)
    return mods


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--soc", required=True)
    ap.add_argument("--board", required=True)
    ap.add_argument("--bf61", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    mods = index_modules(args.soc, args.board)
    stock1 = load_list(os.path.join(args.bf61, "boot_ramdisk", "modules.load.stage1"))
    stock2 = load_list(os.path.join(args.bf61, "boot_ramdisk", "modules.load.stage2"))

    stage1 = []
    for name in stock1:
        if name not in mods:
            raise SystemExit(f"stage1 module not built: {name}")
        stage1.append(name)

    stage2 = []
    for name in stock2:
        real = RENAME.get(name, name)
        if real not in mods:
            raise SystemExit(f"stage2 module not built: {name} -> {real}")
        stage2.append(real)
    for name in sorted(mods):
        if name not in stage1 and name not in stage2:
            stage2.append(name)

    for stage, names in (("stage1", stage1), ("stage2", stage2)):
        d = os.path.join(args.out, stage)
        os.makedirs(os.path.join(d, "lib", "modules"), exist_ok=True)
        for name in names:
            shutil.copy2(mods[name], os.path.join(d, "lib", "modules", name + ".ko"))
        with open(os.path.join(d, "modules.load." + stage), "w") as fh:
            for name in names:
                fh.write(name + ".ko\n")

    print(f"stage1: {len(stage1)} modules")
    print(f"stage2: {len(stage2)} modules")
    if len(stage1) != 31 or len(stage2) != 18:
        raise SystemExit(f"unexpected module split: {len(stage1)}/{len(stage2)}")


if __name__ == "__main__":
    main()
