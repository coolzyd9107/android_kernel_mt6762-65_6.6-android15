"""Build a C4 'log collector' boot image.

The 6.6 kernel hangs before userspace and expdb stops being updated, so the
only reliable copy of its console log is the ramoops region that the *next*
boot's kernel exposes through pstore.  This image is the stock kernel plus a
ramdisk hook that copies /sys/fs/pstore/* to /data/local/tmp/pstore at
post-fs-data, so the log can simply be pulled with adb.

Usage: make_collector.py [--out boot_a-collector.img]
"""
from __future__ import annotations

import argparse
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "c4"))
import c4img  # noqa: E402

STOCK = r"D:\C4_Work\dist\c4-stock\boot_a.img"

SCRIPT = b"""#!/system/bin/sh
# C4 bring-up: park the previous boot's kernel log in the expdb partition so it
# can be read back with SP Flash Tool.  Runs from the (first stage) ramdisk, so
# nothing under /data or /system is available here yet.
for SRC in /sys/fs/pstore/console-ramoops-0 /sys/fs/pstore/console-ramoops; do
    [ -r "$SRC" ] || continue
    for DST in /dev/block/by-name/expdb /dev/block/by-name/boot_para; do
        [ -b "$DST" ] || continue
        cat "$SRC" > "$DST" 2>/dev/null && sync && exit 0
    done
done
exit 1
"""

RC_SNIPPET = b"""
# C4 bring-up: copy the previous boot's pstore/ramoops log into expdb.
# This runs from the first stage ramdisk (before switch_root), where /sys and
# /dev/block/by-name already exist but /data does not.
on init
    exec - root -- /system/bin/sh /pstore_dump.sh
"""


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--stock", default=STOCK)
    ap.add_argument("--out", default=r"D:\C4_Work\dist\recover\boot_a-collector.img")
    args = ap.parse_args()

    img = c4img.load(args.stock)
    raw = c4img.decompress(img.ramdisk)
    entries = c4img.cpio_parse(raw)
    print(f"stock ramdisk: {len(entries)} entries, {len(raw)} bytes")

    names = {n for n, _, _ in entries}
    rc = "system/etc/init/hw/init.rc"
    if rc not in names:
        raise SystemExit(f"{rc} not in the ramdisk")

    out_entries = []
    for name, mode, payload in entries:
        if name == rc:
            payload = payload + RC_SNIPPET
            print(f"  {name}: {len(payload)} bytes (+ hook)")
        out_entries.append((name, mode, payload))
    out_entries.append(("pstore_dump.sh", 0o100755, SCRIPT))
    print("  pstore_dump.sh: added (0755)")

    new_raw = c4img.cpio_build(out_entries)
    ramdisk = c4img.compress(new_raw)
    print(f"new ramdisk: {len(ramdisk)} bytes")

    data = img.repack(ramdisk=ramdisk)
    with open(args.out, "wb") as fh:
        fh.write(data)
    import hashlib
    print(f"wrote {args.out} ({len(data)} bytes)")
    print("sha256", hashlib.sha256(data).hexdigest())
    print(img.describe())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
