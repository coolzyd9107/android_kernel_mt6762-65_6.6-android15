#!/usr/bin/env python3
"""Repack a KeenPlus C4 boot_a.img with a GKI 6.6 kernel and stage-1 modules.

The C4 boot partition is a MediaTek legacy (header v2) image:

    header | Image.gz | ramdisk (gzip cpio) | dt_table(dtb) | AVB vbmeta

This tool keeps the header metadata (load addresses, cmdline, page size),
the dtb blob and the AVB trailer, replaces the kernel, and rebuilds the
ramdisk with the stage-1 modules injected into ``lib/modules``.

Usage:
  patch_boot.py --stock boot_a.stock.img --kernel Image.gz \\
                --stage1 out/stages/stage1 --out boot_a.img [--image-size N]
  patch_boot.py --stock boot_a.stock.img --kernel Image.gz --info

The stage-1 directory is the layout produced by stage_modules.py:

    stage1/lib/modules/*.ko
    stage1/lib/modules/modules.load      (optional; replaces the ramdisk list)
    stage1/lib/modules/modules.dep       (optional)
    stage1/lib/modules/modules.alias     (optional)
    stage1/lib/modules/modules.softdep   (optional)
"""

from __future__ import annotations

import argparse
import os
import sys

import c4img

MODULE_DATA_FILES = ("modules.load", "modules.dep", "modules.alias", "modules.softdep")


def read_stage_dir(path: str):
    """Return ({filename: bytes}, {data-file: bytes}) from a stage tree."""
    moddir = os.path.join(path, "lib", "modules")
    if not os.path.isdir(moddir):
        raise SystemExit(f"{path}: no lib/modules directory")
    modules = {}
    extras = {}
    for name in sorted(os.listdir(moddir)):
        full = os.path.join(moddir, name)
        if not os.path.isfile(full):
            continue
        data = open(full, "rb").read()
        if name.endswith(".ko"):
            modules[name] = data
        elif name in MODULE_DATA_FILES:
            # normalise CRLF produced by a Windows checkout
            extras[name] = data.replace(b"\r\n", b"\n")
    return modules, extras


def patch_ramdisk(ramdisk: bytes, stage1: str = None, keep_modules: bool = False) -> bytes:
    raw = c4img.decompress(ramdisk)
    entries = c4img.cpio_parse(raw)
    if not entries:
        raise SystemExit("ramdisk is not a newc cpio archive")

    if stage1:
        modules, extras = read_stage_dir(stage1)
        if not modules:
            raise SystemExit(f"{stage1}: no .ko files to stage")
        print(f"  stage-1 modules : {len(modules)} "
              f"({sum(len(v) for v in modules.values())} bytes)")

        have_dir = any(e[0] == "lib/modules" for e in entries)
        kept = []
        for name, mode, payload in entries:
            if name.startswith("lib/modules/"):
                base = os.path.basename(name)
                if base.endswith(".ko") and not keep_modules:
                    continue            # drop the old set
                if base in MODULE_DATA_FILES or name == "lib/modules/modules.load":
                    continue            # regenerated below
            kept.append([name, mode, payload])
        if not have_dir:
            kept.append(["lib/modules", 0o040755, b""])

        for name in sorted(modules):
            kept.append([f"lib/modules/{name}", 0o100644, modules[name]])
        for name in MODULE_DATA_FILES:
            if name in extras:
                kept.append([f"lib/modules/{name}", 0o100644, extras[name]])
        # modules.load must be last so a stale copy cannot win
        if "modules.load" in extras:
            kept = [e for e in kept if e[0] != "lib/modules/modules.load"]
            kept.append(["lib/modules/modules.load", 0o100644, extras["modules.load"]])
        entries = kept

    new_raw = c4img.cpio_build(entries)
    out = c4img.compress(new_raw)
    print(f"  ramdisk         : {len(ramdisk)} -> {len(out)} bytes gzip, "
          f"{len(entries)} entries")
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--stock", required=True, help="stock C4 boot_a.img")
    ap.add_argument("--kernel", help="Image.gz built by the GKI 6.6 workflow")
    ap.add_argument("--stage1", help="stage-1 module tree (lib/modules/...)")
    ap.add_argument("--out", help="output boot image")
    ap.add_argument("--dtb", help="replacement dtb (plain FDT or dt_table blob)")
    ap.add_argument("--image-size", type=lambda s: int(s, 0),
                    help="output size; default: keep the stock partition size")
    ap.add_argument("--keep-old-modules", action="store_true",
                    help="keep ramdisk modules that are not in the stage-1 set")
    ap.add_argument("--info", action="store_true", help="print the header and exit")
    args = ap.parse_args()

    image = c4img.load(args.stock)
    print(f"stock: {args.stock}")
    print(image.describe())

    if args.info:
        for name, mode, payload in image.ramdisk_entries():
            if name.startswith("lib/modules"):
                print(f"  ramdisk entry: {name} ({len(payload)} bytes)")
        return 0

    if not args.kernel or not args.out:
        ap.error("--kernel and --out are required unless --info is used")

    kernel = open(args.kernel, "rb").read()
    if kernel[:4] == b"\x7fELF":
        raise SystemExit(f"{args.kernel} is an uncompressed Image; the C4 boot "
                         "partition carries Image.gz (gzip)")
    if kernel[:2] != b"\x1f\x8b":
        print(f"warning: {args.kernel} does not start with the gzip magic", file=sys.stderr)

    dtb = open(args.dtb, "rb").read() if args.dtb else None
    ramdisk = patch_ramdisk(image.ramdisk, args.stage1, args.keep_old_modules)

    try:
        out = image.repack(kernel=kernel, ramdisk=ramdisk, dtb=dtb,
                           image_size=args.image_size)
    except ValueError as exc:
        raise SystemExit(f"error: {exc}")

    with open(args.out, "wb") as fh:
        fh.write(out)

    check = c4img.C4BootImage(out)
    print(f"wrote {args.out} ({len(out)} bytes)")
    print(check.describe())
    limit = args.image_size or len(image.raw)
    print(f"  content ends at : {check.content_end():#x}")
    print(f"  headroom        : {limit - check.content_end()} bytes "
          f"({limit} byte partition)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
