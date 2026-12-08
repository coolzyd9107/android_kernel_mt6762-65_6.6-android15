#!/usr/bin/env python3
"""Replace the stage-1 modules inside a BF61 vendor_boot (header v3) image.

Usage:
  patch_vendor_boot.py stock_vendor_boot.img modules_dir modules.load out.img

modules_dir contains the stripped .ko files; modules.load is the ordered list
of module filenames (with or without .ko).  Everything else in the vendor
ramdisk (fstab, dtb, modules.dep, ...) is preserved.
"""

import gzip
import io
import os
import struct
import sys

PAGE = 4096
ALIGN = lambda n: (n + PAGE - 1) & ~(PAGE - 1)


def parse_cpio(data):
    entries = []
    off = 0
    while off + 110 <= len(data):
        hdr = data[off:off + 110]
        if hdr[:6] != b"070701":
            break
        fields = [int(hdr[6 + i * 8:6 + (i + 1) * 8], 16) for i in range(13)]
        mode, filesize, namesize = fields[1], fields[6], fields[11]
        name = data[off + 110:off + 110 + namesize - 1].decode("utf-8", "replace")
        pos = (off + 110 + namesize + 3) & ~3
        payload = data[pos:pos + filesize]
        off = (pos + filesize + 3) & ~3
        if name == "TRAILER!!!":
            break
        entries.append([name, mode, payload])
    return entries


def build_cpio(entries):
    out = io.BytesIO()
    ino = 1
    for name, mode, payload in entries:
        name_b = name.encode() + b"\0"
        fields = [ino, mode, 0, 0, 1, 0, len(payload), 0, 0, 0, 0, len(name_b), 0]
        out.write(b"070701" + b"".join(b"%08x" % f for f in fields))
        out.write(name_b)
        out.write(b"\0" * ((4 - (110 + len(name_b)) % 4) % 4))
        out.write(payload)
        out.write(b"\0" * ((4 - len(payload) % 4) % 4))
        ino += 1
    trailer = b"TRAILER!!!\0"
    fields = [ino, 0, 0, 0, 1, 0, 0, 0, 0, 0, 0, len(trailer), 0]
    out.write(b"070701" + b"".join(b"%08x" % f for f in fields))
    out.write(trailer)
    out.write(b"\0" * ((4 - (110 + len(trailer)) % 4) % 4))
    return out.getvalue()


def main():
    if len(sys.argv) != 5:
        raise SystemExit(__doc__)
    stock, moddir, loadfile, output = sys.argv[1:5]

    image = open(stock, "rb").read()
    if image[:8] != b"VNDRBOOT":
        raise SystemExit("not a vendor_boot image")
    header_version, page = struct.unpack_from("<II", image, 8)
    if header_version != 3 or page != PAGE:
        raise SystemExit(f"unsupported vendor_boot header v{header_version} page {page}")

    vendor_size = struct.unpack_from("<I", image, 24)[0]
    header_size, dtb_size = struct.unpack_from("<II", image, 2096)
    ram_off = PAGE
    ramdisk = image[ram_off:ram_off + vendor_size]
    dtb_off = ram_off + ALIGN(vendor_size)
    dtb = image[dtb_off:dtb_off + dtb_size]

    raw = gzip.decompress(ramdisk)
    entries = parse_cpio(raw)

    wanted = []
    for line in open(loadfile):
        line = line.strip()
        if line and not line.startswith("#"):
            wanted.append(line[:-3] if line.endswith(".ko") else line)

    moddir = os.path.abspath(moddir)
    modules = {}
    for name in wanted:
        path = os.path.join(moddir, name + ".ko")
        if not os.path.isfile(path):
            raise SystemExit(f"missing stage1 module: {path}")
        modules[name] = open(path, "rb").read()

    replaced = set()
    result = []
    for name, mode, payload in entries:
        if name.startswith("lib/modules/") and name.endswith(".ko"):
            base = os.path.basename(name)[:-3]
            if base not in modules:
                raise SystemExit(f"stock module {base} is not in the new set")
            result.append([name, 0o100644, modules[base]])
            replaced.add(base)
        elif name == "lib/modules/modules.load":
            payload = "".join(n + ".ko\n" for n in wanted).encode()
            result.append([name, mode, payload])
        else:
            result.append([name, mode, payload])

    missing = set(modules) - replaced
    if missing:
        raise SystemExit("stage1 modules missing from stock ramdisk: " + ", ".join(sorted(missing)))

    new_raw = build_cpio(result)
    buf = io.BytesIO()
    with gzip.GzipFile(fileobj=buf, mode="wb", compresslevel=9, mtime=0) as gz:
        gz.write(new_raw)
    new_ram = buf.getvalue()

    header = bytearray(image[:PAGE])
    struct.pack_into("<I", header, 24, len(new_ram))
    out = bytes(header) + new_ram + b"\0" * (ALIGN(len(new_ram)) - len(new_ram))
    out += dtb + b"\0" * (ALIGN(len(dtb)) - len(dtb))
    open(output, "wb").write(out)
    print(f"{output}: vendor_ramdisk {len(ramdisk)} -> {len(new_ram)} bytes, "
          f"{len(wanted)} modules, total {len(out)} bytes")


if __name__ == "__main__":
    main()
