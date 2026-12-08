#!/usr/bin/env python3
"""Merge the C4 board overlay into the stock dtb from a boot image.

The C4 boot image carries a MediaTek dt_table blob (a small header plus the
FDT).  This tool pulls the FDT out of it, applies c4-board-overlay.dts with
dtc + fdtoverlay, checks that the new nodes made it in, and writes the merged
FDT.  Feed the result to patch_boot.py --dtb; it is wrapped back into a
dt_table automatically.

Usage:
  apply_overlay.py --stock-boot boot_a.stock.img --out c4-board.dtb
                   [--dts c4-board-overlay.dts] [--keep-fdt base.dtb]
"""

from __future__ import annotations

import argparse
import os
import struct
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import c4img  # noqa: E402

DT_TABLE_MAGIC = b"\xd7\xb7\xab\x1e"
FDT_MAGIC = b"\xd0\x0d\xfe\xed"


def fdt_from_dt_table(blob: bytes) -> bytes:
    """Return the first FDT inside a MediaTek dt_table (or the blob itself)."""
    if blob[:4] == FDT_MAGIC:
        return blob
    if blob[:4] != DT_TABLE_MAGIC:
        raise SystemExit("dtb blob is neither a dt_table nor an FDT")
    total, hdr, esize, count, eoff = struct.unpack_from(">IIIII", blob, 4)
    if count < 1:
        raise SystemExit("dt_table has no entries")
    size, off = struct.unpack_from(">II", blob, eoff)
    fdt = blob[off:off + size]
    if fdt[:4] != FDT_MAGIC:
        raise SystemExit("dt_table entry is not an FDT")
    return fdt


def run(cmd):
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        sys.stderr.write(proc.stdout + proc.stderr)
        raise SystemExit(f"command failed: {' '.join(cmd)}")
    return proc.stdout


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--stock-boot", required=True, help="stock C4 boot_a.img")
    ap.add_argument("--dts", default=os.path.join(HERE, "c4-board-overlay.dts"))
    ap.add_argument("--out", default=os.path.join(HERE, "c4-board.dtb"))
    ap.add_argument("--keep-fdt", help="also write the unmodified stock FDT here")
    args = ap.parse_args()

    for tool in ("dtc", "fdtoverlay"):
        if subprocess.run(["sh", "-c", f"command -v {tool}"],
                          capture_output=True).returncode != 0:
            raise SystemExit(f"{tool} not found: install device-tree-compiler")

    image = c4img.load(args.stock_boot)
    if not image.dtb:
        raise SystemExit(f"{args.stock_boot}: no dtb")
    base = fdt_from_dt_table(image.dtb)

    tmp = tempfile.mkdtemp(prefix="c4dts-")
    try:
        base_path = os.path.join(tmp, "base.dtb")
        ovl_path = os.path.join(tmp, "c4-board.dtbo")
        out_path = os.path.join(tmp, "merged.dtb")
        with open(base_path, "wb") as fh:
            fh.write(base)
        if args.keep_fdt:
            with open(args.keep_fdt, "wb") as fh:
                fh.write(base)

        run(["dtc", "-@", "-I", "dts", "-O", "dtb", "-o", ovl_path, args.dts])
        run(["fdtoverlay", "-i", base_path, "-o", out_path, ovl_path])

        text = run(["dtc", "-I", "dtb", "-O", "dts", out_path])
        for needle in ("hynitron,cst3xx", "memsensing,msa311",
                       "mediatek,mt6577-i2c"):
            if needle not in text:
                raise SystemExit(f"overlay did not apply: {needle} missing")
        merged = open(out_path, "rb").read()
        with open(args.out, "wb") as fh:
            fh.write(merged)
    finally:
        import shutil
        shutil.rmtree(tmp, ignore_errors=True)

    print(f"base FDT   : {len(base)} bytes ({args.stock_boot})")
    print(f"merged FDT : {len(merged)} bytes -> {args.out}")
    print("  touchscreen@5d  (hynitron,cst3xx, i2c0 0x5d, reset gpio174, eint gpio0)")
    print("  accelerometer   (memsensing,msa311, i2c2 0x62)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
