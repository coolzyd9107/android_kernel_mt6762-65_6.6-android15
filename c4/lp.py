#!/usr/bin/env python3
"""Minimal Android dynamic-partition (liblp) reader for the C4 super image.

The C4 ships ``vendor`` as a logical partition inside ``super``.  Its metadata
is a liblp v10.2 geometry + header, which is enough to compute the byte range
of ``vendor_a`` inside the super dump so the ext4 image can be extracted and
patched with debugfs.

Only linear extents on the first block device are supported, which is what the
C4 image uses.

CLI:
  lp.py list  super.img
  lp.py extract super.img vendor_a vendor_a.img
"""

from __future__ import annotations

import os
import struct
import sys

GEOMETRY_MAGIC = 0x616C4467
HEADER_MAGIC = 0x414C5030
RESERVED_BYTES = 4096
GEOMETRY_SIZE = 4096
SECTOR = 512


class SuperImage:
    def __init__(self, path: str):
        self.path = path
        self.size = os.path.getsize(path)
        self.fh = open(path, "rb", buffering=0)
        self.partitions = {}
        self._parse()

    def close(self):
        self.fh.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def _read_at(self, off, n):
        self.fh.seek(off)
        return self.fh.read(n)

    def _parse(self):
        geo = self._read_at(RESERVED_BYTES, GEOMETRY_SIZE)
        magic, struct_size = struct.unpack_from("<II", geo, 0)
        if magic != GEOMETRY_MAGIC:
            raise ValueError(f"{self.path}: not a liblp super image")
        self.metadata_max_size, self.metadata_slots, self.logical_block_size = \
            struct.unpack_from("<III", geo, 40)

        meta_off = RESERVED_BYTES + GEOMETRY_SIZE
        # The C4 image keeps a second copy of the geometry before the metadata,
        # so walk the reserved area page by page instead of assuming an offset.
        for candidate in range(RESERVED_BYTES, 1 << 20, 4096):
            hdr = self._read_at(candidate, 256)
            if len(hdr) < 256 or struct.unpack_from("<I", hdr, 0)[0] != HEADER_MAGIC:
                continue
            major, minor = struct.unpack_from("<HH", hdr, 4)
            header_size = struct.unpack_from("<I", hdr, 8)[0]
            tables_size = struct.unpack_from("<I", hdr, 44)[0]
            if not (0 < header_size <= 4096 and 0 < tables_size <= 1 << 20):
                continue
            parts = struct.unpack_from("<III", hdr, 80)
            exts = struct.unpack_from("<III", hdr, 92)
            blks = struct.unpack_from("<III", hdr, 116)
            tables = self._read_at(candidate + header_size, tables_size)
            if len(tables) != tables_size:
                continue
            self._decode(tables, parts, exts, blks, major, minor)
            self.metadata_offset = candidate
            return
        raise ValueError(f"{self.path}: no liblp metadata header found")

    @staticmethod
    def _entry(tables, desc, i):
        off, num, size = desc
        return tables[off + i * size: off + i * size + size]

    def _decode(self, tables, parts, exts, blks, major, minor):
        bdevs = []
        for i in range(blks[1]):
            first_sector, num_sectors, size = struct.unpack_from(
                "<QQI", self._entry(tables, blks, i), 0)
            bdevs.append(first_sector)

        extents = []
        for i in range(exts[1]):
            num_sectors, target_type, target_data, target_source = struct.unpack_from(
                "<QIII", self._entry(tables, exts, i), 0)
            extents.append((num_sectors, target_type, target_data, target_source))

        for i in range(parts[1]):
            name = self._entry(tables, parts, i)[0:36].split(b"\0")[0].decode()
            attr, first_extent, num_extent, group = struct.unpack_from(
                "<IIII", self._entry(tables, parts, i), 36)
            runs = []
            for j in range(first_extent, first_extent + num_extent):
                num_sectors, target_type, target_data, target_source = extents[j]
                if target_type != 0:
                    raise ValueError(f"{name}: only linear extents are supported")
                runs.append((target_data * SECTOR, num_sectors * SECTOR))
            self.partitions[name] = {
                "attributes": attr, "group": group,
                "runs": runs, "size": sum(r[1] for r in runs),
            }
        self.metadata_version = (major, minor)

    # ------------------------------------------------------------- helpers

    def list(self):
        print(f"{self.path}: liblp metadata v{self.metadata_version[0]}."
              f"{self.metadata_version[1]}, {len(self.partitions)} partitions")
        for name, info in self.partitions.items():
            total = info["size"]
            if not info["runs"]:
                print(f"  {name:16s} (empty)")
                continue
            print(f"  {name:16s} {total / 1048576:9.1f} MiB  "
                  f"offset={info['runs'][0][0]:#012x} runs={len(info['runs'])}")

    def extract(self, name: str, out_path: str) -> int:
        info = self.partitions.get(name)
        if not info or not info["runs"]:
            raise SystemExit(f"{name}: partition not present in {self.path}")
        written = 0
        with open(out_path, "wb") as out:
            for off, length in info["runs"]:
                self.fh.seek(off)
                left = length
                while left > 0:
                    chunk = self.fh.read(min(8 << 20, left))
                    if not chunk:
                        raise SystemExit(f"{name}: short read at {off + written}")
                    out.write(chunk)
                    left -= len(chunk)
                    written += len(chunk)
        return written


def main(argv):
    if len(argv) < 3:
        print(__doc__)
        return 2
    cmd = argv[1]
    with SuperImage(argv[2]) as super_img:
        if cmd == "list":
            super_img.list()
            return 0
        if cmd == "extract" and len(argv) == 5:
            n = super_img.extract(argv[3], argv[4])
            print(f"extracted {argv[3]} -> {argv[4]} ({n} bytes)")
            return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
