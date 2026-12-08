#!/usr/bin/env python3
"""Round-trip / behaviour test for the C4 patch tooling against the stock images."""
import hashlib
import os
import shutil
import struct
import subprocess
import sys
import tempfile

import c4img

PY = sys.executable
HERE = os.path.dirname(os.path.abspath(__file__))
STOCK = os.environ.get("C4_STOCK_BOOT") or os.path.join(
    HERE, "stock", "boot_a.img")


def sha(b):
    return hashlib.sha256(b).hexdigest()[:16]


def main():
    tmp = tempfile.mkdtemp(prefix="c4test-")
    src = c4img.load(STOCK)
    print("stock:", src.describe())

    # 1. repack with identical payloads
    out = src.repack()
    img = c4img.C4BootImage(out)
    assert img.kernel == src.kernel, "kernel changed"
    assert img.ramdisk == src.ramdisk, "ramdisk changed"
    assert img.dtb == src.dtb, "dtb changed"
    assert img.avb_blob == src.avb_blob, "avb blob changed"
    assert len(out) == len(src.raw), "size changed"
    assert img.kernel_addr == src.kernel_addr and img.ramdisk_addr == src.ramdisk_addr
    assert img.dtb_addr == src.dtb_addr and img.tags_addr == src.tags_addr
    footer = out[-64:]
    assert footer[:4] == b"AVBf"
    orig, voff, vsize = struct.unpack_from(">QQQ", footer, 12)
    assert orig == voff == out.index(b"AVB0"), (hex(orig), hex(voff))
    print("PASS round-trip: payloads preserved, AVB footer consistent",
          f"({hex(orig)}, {vsize} bytes)")

    # 2. ramdisk round-trip through cpio
    raw = c4img.decompress(src.ramdisk)
    ents = c4img.cpio_parse(raw)
    rebuilt = c4img.cpio_build(ents)
    assert c4img.cpio_parse(rebuilt) == ents, "cpio round-trip mismatch"
    print(f"PASS cpio round-trip: {len(ents)} entries")

    # 3. patch_boot.py with a stage-1 tree of dummy modules
    stage = os.path.join(tmp, "stage1")
    os.makedirs(os.path.join(stage, "lib", "modules"))
    names = ["mtk-sd.ko", "mtk_wdt.ko", "fake-mod.ko"]
    for name in names:
        with open(os.path.join(stage, "lib", "modules", name), "wb") as fh:
            fh.write(b"FAKEKO:" + name.encode() * 100)
    with open(os.path.join(stage, "lib", "modules", "modules.load"), "w") as fh:
        fh.write("".join(n + "\n" for n in names))
    with open(os.path.join(stage, "lib", "modules", "modules.dep"), "w") as fh:
        fh.write("".join(f"/lib/modules/{n}:\n" for n in names))

    kernel = os.path.join(tmp, "Image.gz")
    with open(kernel, "wb") as fh:
        fh.write(src.kernel)

    boot_out = os.path.join(tmp, "boot_a.img")
    r = subprocess.run([PY, os.path.join(HERE, "patch_boot.py"),
                        "--stock", STOCK, "--kernel", kernel,
                        "--stage1", stage, "--out", boot_out],
                       capture_output=True, text=True)
    print(r.stdout)
    if r.returncode != 0:
        print(r.stderr, file=sys.stderr)
        raise SystemExit("patch_boot failed")

    patched = c4img.C4BootImage(open(boot_out, "rb").read())
    entries = {name: payload for name, mode, payload in patched.ramdisk_entries()}
    for name in names:
        assert f"lib/modules/{name}" in entries, f"{name} missing from ramdisk"
        assert entries[f"lib/modules/{name}"] == open(
            os.path.join(stage, "lib", "modules", name), "rb").read()
    load = entries["lib/modules/modules.load"].decode()
    assert load == "".join(n + "\n" for n in names), load
    print(f"PASS ramdisk modules injected: {len(names)} modules, modules.load correct")

    # the rest of the ramdisk must be untouched
    stock_entries = {name: payload for name, mode, payload in src.ramdisk_entries()
                     if not name.startswith("lib/modules/")}
    patched_entries = {name: payload for name, mode, payload in patched.ramdisk_entries()
                       if not name.startswith("lib/modules/")}
    assert stock_entries == patched_entries, "non-module ramdisk entries changed"
    print(f"PASS ramdisk preserved: {len(stock_entries)} non-module entries identical")

    # dtb / addresses untouched
    assert patched.dtb == src.dtb and patched.dtb_size == src.dtb_size
    print("PASS dtb blob preserved")

    # 4. size guard: pretend the partition is tiny
    try:
        src.repack(image_size=1024 * 1024)
    except ValueError as exc:
        print(f"PASS size guard: {exc}")
    else:
        raise SystemExit("size guard did not trigger")

    shutil.rmtree(tmp, ignore_errors=True)
    print("\nALL CHECKS PASSED")


if __name__ == "__main__":
    main()
