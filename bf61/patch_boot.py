#!/usr/bin/env python3
"""Replace Image.gz inside a BF61 boot_a.img (Boot Header v3) preserving the
existing ramdisk and header metadata.

Usage: patch_boot.py stock_boot_a.img Image.gz out_boot_a.img
"""

import struct
import sys

PAGE = 4096
ALIGN = lambda n: (n + PAGE - 1) & ~(PAGE - 1)


def main():
    if len(sys.argv) != 4:
        raise SystemExit(__doc__)
    stock, kernel, output = sys.argv[1:4]

    data = open(stock, "rb").read()
    if data[:8] != b"ANDROID!":
        raise SystemExit("not an Android boot image")
    ksize, rsize, _osv, hdr_sz = struct.unpack_from("<IIII", data, 8)
    hdr_ver = struct.unpack_from("<I", data, 40)[0]
    if hdr_ver != 3:
        raise SystemExit(f"expected boot header v3, got v{hdr_ver}")

    koff = ALIGN(hdr_sz)
    roff = koff + ALIGN(ksize)
    ramdisk = data[roff:roff + rsize]

    new_kernel = open(kernel, "rb").read()
    header = bytearray(data[:koff])
    struct.pack_into("<I", header, 8, len(new_kernel))

    out = bytes(header)
    out += new_kernel + b"\0" * (ALIGN(len(new_kernel)) - len(new_kernel))
    out += ramdisk + b"\0" * (ALIGN(len(ramdisk)) - len(ramdisk))
    open(output, "wb").write(out)
    print(f"{output}: kernel {ksize} -> {len(new_kernel)}, ramdisk {len(ramdisk)}, total {len(out)}")


if __name__ == "__main__":
    main()
