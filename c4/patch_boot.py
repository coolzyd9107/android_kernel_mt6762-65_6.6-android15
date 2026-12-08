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
import struct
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


PROPS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ramdisk-props.txt")


def read_props(path: str):
    """Return [(key, value)] from a simple key=value file."""
    props = []
    for lineno, line in enumerate(open(path, encoding="utf-8"), 1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if "=" not in line:
            raise SystemExit(f"{path}:{lineno}: expected key=value, got {line!r}")
        key, value = line.split("=", 1)
        props.append((key.strip(), value.strip()))
    return props


def patch_props(entries, props):
    """Override properties in prop.default (and default.prop when it is a file).

    init reads /prop.default for the default property set; the recovery /
    fastbootd path uses the same file, which is why ro.secure / ro.adb.secure /
    ro.debuggable are overridden here instead of in a vendor image.
    """
    wanted = dict(props)
    targets = [e for e in entries if e[0] in ("prop.default", "default.prop")]
    if not targets:
        entries.append(["prop.default", 0o100644, b""])
        targets = [entries[-1]]

    changed = 0
    for entry in targets:
        name, mode, payload = entry
        if (mode & 0o170000) == 0o120000:      # symlink, e.g. default.prop -> prop.default
            continue
        text = payload.decode("utf-8", "replace")
        lines = text.splitlines()
        seen = set()
        out = []
        for line in lines:
            key = line.split("=", 1)[0].strip() if "=" in line else None
            if key in wanted:
                seen.add(key)
                new = f"{key}={wanted[key]}"
                if line != new:
                    out.append(new)
                    changed += 1
                else:
                    out.append(line)
                continue
            out.append(line)
        for key, value in props:
            if key not in seen:
                out.append(f"{key}={value}")
                changed += 1
        entry[2] = ("\n".join(out) + "\n").encode()
        print(f"  {name:12s}: {len(props)} properties enforced "
              f"({', '.join(f'{k}={v}' for k, v in props)})")
    return changed


def build_bootconfig(text: str) -> bytes:
    """Build an Android/Linux bootconfig trailer.

    The kernel (``get_boot_config_from_initrd`` in init/main.c) looks at the end
    of the initrd for the ``#BOOTCONFIG`` magic, reads the two u32 in front of
    it as **size first, checksum second**, takes ``size`` bytes before them as
    the data, verifies the byte sum and then cuts it off the initrd.  Layout:

        [body][size u32][checksum u32]["#BOOTCONFIG\\n"]

    The body is bootconfig syntax, i.e. **one key per line** (``key = value``
    or a bare ``key``), not a space separated kernel command line - a single
    line with spaces is rejected with "Invalid keyword at 0".
    """
    lines = []
    for token in text.split():
        if ":" in token or ";" in token or "," in token:
            raise ValueError(f"not a bootconfig key: {token!r}")
        if "=" in token:
            key, value = token.split("=", 1)
            lines.append(f"{key} = {value}")
        else:
            lines.append(token)
    body = ("\n".join(lines) + "\n").encode()
    return body + struct.pack("<II", len(body), sum(body) & 0xFFFFFFFF) + b"#BOOTCONFIG\n"


def patch_ramdisk(ramdisk: bytes, stage1: str = None, keep_modules: bool = False,
                  props=None, bootconfig: str = None) -> bytes:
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

    if props:
        patch_props(entries, props)

    new_raw = c4img.cpio_build(entries)
    out = c4img.compress(new_raw)
    if bootconfig:
        trailer = build_bootconfig(bootconfig)
        out += trailer
        print(f"  bootconfig     : {len(trailer)} bytes appended to the ramdisk "
              f"({bootconfig.strip()!r})")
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
    ap.add_argument("--props", default=PROPS_FILE,
                    help="property overrides applied to prop.default "
                         f"(default: {os.path.basename(PROPS_FILE)} next to this script)")
    ap.add_argument("--no-props", action="store_true",
                    help="do not touch prop.default (keeps the stock secure/adb flags)")
    ap.add_argument("--cmdline-append",
                    help="append these kernel parameters to the boot cmdline, "
                         "e.g. \"nokaslr ignore_loglevel initcall_debug\"")
    ap.add_argument("--kernel-addr", type=lambda s: int(s, 0),
                    help="override the kernel load address; arm64 needs it 2 MiB "
                         "aligned for KASLR (stock LK uses 0x40080000, which is not)")
    ap.add_argument("--bootconfig",
                    help="extra kernel parameters injected through the bootconfig "
                         "trailer appended to the ramdisk (needed when the "
                         "bootloader builds its own cmdline), e.g. "
                         "\"nokaslr initcall_debug ignore_loglevel\"")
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
    props = None
    if not args.no_props:
        if not os.path.isfile(args.props):
            raise SystemExit(f"--props {args.props}: file not found "
                             "(use --no-props to skip)")
        props = read_props(args.props)
    ramdisk = patch_ramdisk(image.ramdisk, args.stage1, args.keep_old_modules, props,
                            args.bootconfig)

    try:
        out = image.repack(kernel=kernel, ramdisk=ramdisk, dtb=dtb,
                           image_size=args.image_size,
                           kernel_addr=args.kernel_addr,
                           cmdline_append=args.cmdline_append)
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
