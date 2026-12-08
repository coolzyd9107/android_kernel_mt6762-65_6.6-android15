#!/usr/bin/env python3
"""Sanity-check a C4 boot image (and optionally its modules) after packing.

Checks that matter before flashing:

  * the boot header still describes the C4 layout (page 2048, v2, the stock
    kernel/ramdisk/dtb load addresses, dtb present, AVB footer consistent);
  * the kernel really is a gzip Image.gz and its release string carries the
    KMI generation ksud looks for (``6.6.<n>-android15-8``);
  * every module named in ``lib/modules/modules.load`` is present in the
    ramdisk, and every staged .ko shares the kernel's vermagic.

Usage:
  verify_image.py --boot boot_a.img --kmi 8 [--stage2 DIR] [--release 6.6.143-android15-8]
"""

from __future__ import annotations

import argparse
import gzip
import os
import re
import struct
import sys

import c4img

KERNEL_ADDR = 0x40080000
RAMDISK_ADDR = 0x51B00000
TAGS_ADDR = 0x47880000

problems = []
warnings = []


def fail(msg):
    problems.append(msg)


def warn(msg):
    warnings.append(msg)


def modinfo(path: str) -> dict:
    """Read the .modinfo key=value pairs out of a kernel module (ELF)."""
    data = open(path, "rb").read()
    if data[:4] != b"\x7fELF":
        return {}
    is64 = data[4] == 2
    endian = "<" if data[5] == 1 else ">"
    if is64:
        shoff, = struct.unpack_from(endian + "Q", data, 0x28)
        shentsize, shnum, shstrndx = struct.unpack_from(endian + "HHH", data, 0x3A)
    else:
        shoff, = struct.unpack_from(endian + "I", data, 0x20)
        shentsize, shnum, shstrndx = struct.unpack_from(endian + "HHH", data, 0x2E)
    sections = []
    for i in range(shnum):
        off = shoff + i * shentsize
        if is64:
            name, stype, _flags, _addr, soff, size = struct.unpack_from(
                endian + "IIQQQQ", data, off)
        else:
            name, stype, _flags, _addr, soff, size = struct.unpack_from(
                endian + "IIIIII", data, off)
        sections.append((name, stype, soff, size))
    if not sections or shstrndx >= len(sections):
        return {}
    str_off = sections[shstrndx][2]
    out = {}
    for name, stype, soff, size in sections:
        end = data.index(b"\0", str_off + name)
        sname = data[str_off + name:end].decode("ascii", "replace")
        if sname != ".modinfo":
            continue
        for item in data[soff:soff + size].split(b"\0"):
            if b"=" in item:
                k, v = item.split(b"=", 1)
                out[k.decode("ascii", "replace")] = v.decode("ascii", "replace")
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--boot", required=True)
    ap.add_argument("--kmi", default="8", help="expected KMI generation (default 8)")
    ap.add_argument("--release", help="expected release prefix, e.g. 6.6.143-android15-8")
    ap.add_argument("--expect-debug-props", action="store_true",
                    help="require ro.adb.secure=0 / ro.secure=0 / ro.debuggable=1 "
                         "in the ramdisk prop.default")
    ap.add_argument("--stage1", help="stage-1 tree that was packed (vermagic check)")
    ap.add_argument("--stage2", help="stage-2 tree for the vendor image")
    args = ap.parse_args()

    img = c4img.load(args.boot)
    print(img.describe())

    # --- header ---------------------------------------------------------
    if img.header_version != 2:
        fail(f"header version is {img.header_version}, expected 2")
    if img.page_size != 2048:
        fail(f"page size is {img.page_size}, expected 2048")
    if img.kernel_addr != KERNEL_ADDR:
        fail(f"kernel_addr {img.kernel_addr:#x} != {KERNEL_ADDR:#x}")
    if img.ramdisk_addr != RAMDISK_ADDR:
        fail(f"ramdisk_addr {img.ramdisk_addr:#x} != {RAMDISK_ADDR:#x}")
    if img.tags_addr != TAGS_ADDR:
        fail(f"tags_addr {img.tags_addr:#x} != {TAGS_ADDR:#x}")
    if img.dtb_size == 0 or img.dtb[:4] != c4img.DT_TABLE_MAGIC:
        fail("dtb is missing or is not a dt_table blob")
    if img.avb_footer:
        orig, voff, vsize = struct.unpack_from(">QQQ", img.avb_footer, 12)
        if orig != voff or voff + vsize > len(img.raw) - 64:
            fail(f"AVB footer is inconsistent (orig={orig:#x} off={voff:#x} size={vsize})")
        elif img.raw[voff:voff + 4] != b"AVB0":
            fail("AVB footer does not point at an AVB0 struct")
    else:
        warn("no AVB footer in the image")

    # --- kernel ---------------------------------------------------------
    if img.kernel[:2] != b"\x1f\x8b":
        fail("kernel is not gzip compressed")
        kernel = b""
    else:
        try:
            kernel = gzip.decompress(img.kernel)
        except Exception as exc:  # noqa: BLE001
            fail(f"kernel does not decompress: {exc}")
            kernel = b""
    release = None
    if kernel:
        m = re.search(rb"Linux version (\d+\.\d+\.\d+[^\s\x00]*)", kernel)
        if not m:
            fail("no 'Linux version' string in the kernel image")
        else:
            release = m.group(1).decode(errors="replace")
            print(f"kernel release : {release}")
            if f"-android15-{args.kmi}-" not in release and \
                    not release.endswith(f"-android15-{args.kmi}"):
                fail(f"release {release} does not carry -android15-{args.kmi}- "
                     f"(ksud would pick the wrong KernelSU LKM)")
            if args.release and not release.startswith(args.release):
                fail(f"release {release} does not start with {args.release}")

    # --- ramdisk --------------------------------------------------------
    entries = {name: payload for name, mode, payload in img.ramdisk_entries()}
    load = entries.get("lib/modules/modules.load")
    if load is None:
        fail("ramdisk has no lib/modules/modules.load")
    else:
        listed = [l.strip() for l in load.decode(errors="replace").splitlines() if l.strip()]
        print(f"stage-1 modules: {len(listed)} listed in modules.load")
        missing = [n for n in listed if f"lib/modules/{n}" not in entries]
        if missing:
            fail("modules.load lists files missing from the ramdisk: " + ", ".join(missing))
    ko_files = sorted(n for n in entries if n.startswith("lib/modules/") and n.endswith(".ko"))
    if not ko_files:
        warn("no modules in the boot ramdisk")

    # --- debuggable ramdisk (fastbootd / adb) ---------------------------
    if args.expect_debug_props:
        prop = entries.get("prop.default")
        if prop is None:
            fail("ramdisk has no prop.default, cannot enable fastbootd")
        else:
            text = prop.decode("utf-8", "replace")
            wanted = {"ro.adb.secure": "0", "ro.secure": "0", "ro.debuggable": "1"}
            values = {}
            for line in text.splitlines():
                if "=" in line:
                    k, v = line.split("=", 1)
                    values.setdefault(k.strip(), v.strip())
            for key, want in wanted.items():
                got = values.get(key)
                if got != want:
                    fail(f"prop.default has {key}={got}, expected {want}")
            print("debug props   : "
                  + ", ".join(f"{k}={values.get(k)}" for k in wanted))

    # --- vermagic -------------------------------------------------------
    # UTS_RELEASE (with -g<sha>) is exactly the first vermagic token.
    expected_vermagic = release
    seen = {}
    for tree in (args.stage1, args.stage2):
        if not tree:
            continue
        moddir = os.path.join(tree, "lib", "modules")
        if not os.path.isdir(moddir):
            fail(f"{tree}: no lib/modules")
            continue
        for name in sorted(os.listdir(moddir)):
            if not name.endswith(".ko"):
                continue
            info = modinfo(os.path.join(moddir, name))
            vm = info.get("vermagic")
            if not vm:
                warn(f"{name}: no vermagic (stub or stripped module?)")
                continue
            seen.setdefault(vm, []).append(name)
    for vm, names in seen.items():
        if len(seen) > 1:
            fail(f"modules disagree on vermagic: {vm!r} ({len(names)} modules)")
        elif expected_vermagic and vm.split(" ")[0] != expected_vermagic:
            fail(f"module vermagic {vm!r} does not match kernel release "
                 f"{expected_vermagic!r}")
        else:
            print(f"module vermagic: {vm}")

    for w in warnings:
        print(f"warning: {w}")
    if problems:
        for p in problems:
            print(f"error: {p}", file=sys.stderr)
        print(f"\n{len(problems)} problem(s)", file=sys.stderr)
        return 1
    print("\nimage checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
