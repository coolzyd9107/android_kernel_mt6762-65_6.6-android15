"""Build (or extend) the C4 dtbo partition image.

The kernel's live DT is NOT the one in the boot image: MTK LK applies the
overlay(s) from the dtbo partition (magic d7b7ab1e, page 2048, one 33 KB entry
holding videolfb/led/... fragments) on top of its own base DT.  Boot images we
repacked never showed up in "Machine model:", which proves LK ignores the boot
dt_table.

Usage:
  make_dtbo.py list  <dtbo.img>
  make_dtbo.py extract <dtbo.img> <out.dtb>
  make_dtbo.py pack  <in.dtb> <out_dtbo.img> [--partition-size 8388608]
"""
from __future__ import annotations

import struct
import sys

MAGIC = 0xD7B7AB1E
PAGE = 2048


def parse(path: str):
    with open(path, "rb") as fh:
        d = fh.read()
    if d[:4] != struct.pack(">I", MAGIC):
        raise SystemExit(f"{path}: not a dt_table/dtbo image ({d[:4].hex()})")
    total, hsz, esz, cnt, eoff, page, ver = struct.unpack_from(">IIIIIII", d, 4)
    entries = []
    for i in range(cnt):
        base = eoff + i * esz
        size, off, pid, rev = struct.unpack_from(">IIII", d, base)
        entries.append((size, off, pid, rev))
    return d, dict(total=total, header=hsz, entry=esz, count=cnt, eoff=eoff,
                   page=page, version=ver), entries


def cmd_list(path: str) -> None:
    _, hdr, entries = parse(path)
    print(f"{path}: {hdr}")
    for i, (size, off, pid, rev) in enumerate(entries):
        print(f"  [{i}] size={size} offset=0x{off:x} id=0x{pid:x} rev=0x{rev:x}")


def cmd_extract(path: str, out: str) -> None:
    d, hdr, entries = parse(path)
    for i, (size, off, _pid, _rev) in enumerate(entries):
        blob = d[off:off + size]
        name = out if len(entries) == 1 else f"{out}.{i}"
        with open(name, "wb") as fh:
            fh.write(blob)
        print(f"wrote {name} ({len(blob)} bytes)")


def cmd_pack(src: str, out: str, partition_size: int = 0) -> None:
    with open(src, "rb") as fh:
        fdt = fh.read()
    if fdt[:4] != b"\xd0\x0d\xfe\xed":
        raise SystemExit(f"{src}: not an FDT")
    header_size = 32
    entry_size = 32
    table = header_size + entry_size + ((len(fdt) + PAGE - 1) // PAGE) * PAGE
    head = struct.pack(">IIIIIII", MAGIC, table, header_size, entry_size, 1,
                       header_size, PAGE)
    head += struct.pack(">I", 0)                       # version
    entry = struct.pack(">IIII", len(fdt), header_size + entry_size, 0, 0)
    entry += b"\0" * 16                                # custom[4]
    blob = head + entry + fdt
    blob += b"\0" * (table - len(blob))
    if partition_size:
        blob += b"\0" * (partition_size - len(blob))
    with open(out, "wb") as fh:
        fh.write(blob)
    print(f"wrote {out} ({len(blob)} bytes, fdt {len(fdt)})")


if __name__ == "__main__":
    if len(sys.argv) < 3:
        raise SystemExit(__doc__)
    cmd = sys.argv[1]
    if cmd == "list":
        cmd_list(sys.argv[2])
    elif cmd == "extract":
        cmd_extract(sys.argv[2], sys.argv[3])
    elif cmd == "pack":
        size = 0
        if "--partition-size" in sys.argv:
            size = int(sys.argv[sys.argv.index("--partition-size") + 1], 0)
        cmd_pack(sys.argv[2], sys.argv[3], size)
    else:
        raise SystemExit(__doc__)
