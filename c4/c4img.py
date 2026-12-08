#!/usr/bin/env python3
"""KeenPlus C4 (MediaTek MT6762 / MT6765) boot image helpers.

The C4 stock firmware does not use the GKI 2.0 v3/v4 boot header: it ships a
*legacy* Android boot image (header v0 layout with the v1/v2 extensions,
page size 2048) that carries kernel + ramdisk + dtb, and keeps the SoC
drivers as modules inside the vendor partition.

Layout of a C4 boot_a.img (verified against the shipped image):

    offset            content
    0x0000            boot header, 1660 bytes, padded to page_size (2048)
    page_size         Image.gz                      (kernel_size)
    +align(kernel)    ramdisk (gzip-compressed cpio) (ramdisk_size)
    +align(ramdisk)   dt_table blob wrapping the FDT (dtb_size)
    +align(dtb)       AVB vbmeta struct             (footer: vbmeta_offset/size)
    end - 64          AVB footer ("AVBf")

Header field map (all little endian):

    0x08 u32 kernel_size      0x0c u32 kernel_addr   (=0x40080000)
    0x10 u32 ramdisk_size     0x14 u32 ramdisk_addr  (=0x51b00000)
    0x18 u32 second_size      0x1c u32 second_addr
    0x20 u32 tags_addr        0x24 u32 page_size     (=2048)
    0x28 u32 header_version   0x2c u32 os_version
    0x30 name[16]             0x40 cmdline[512]
    0x240 id[8]               0x260 extra_cmdline[1024]   (ends 0x660)
    0x660 u32 recovery_dtbo_size
    0x664 u64 recovery_dtbo_offset
    0x66c u32 header_size      (=1660)
    0x670 u32 dtb_size
    0x674 u64 dtb_addr         (=0x47880000)

This module only depends on the Python standard library.
"""

from __future__ import annotations

import gzip
import zlib
import io
import os
import struct

BOOT_MAGIC = b"ANDROID!"
AVB_FOOTER_MAGIC = b"AVBf"
DT_TABLE_MAGIC = b"\xd7\xb7\xab\x1e"
FDT_MAGIC = b"\xd0\x0d\xfe\xed"

HEADER_SIZE_V2 = 1660
DEFAULT_PAGE = 2048

# header field offsets
OFF_KERNEL_SIZE = 0x08
OFF_KERNEL_ADDR = 0x0C
OFF_RAMDISK_SIZE = 0x10
OFF_RAMDISK_ADDR = 0x14
OFF_TAGS_ADDR = 0x20
OFF_PAGE_SIZE = 0x24
OFF_HEADER_VERSION = 0x28
OFF_OS_VERSION = 0x2C
OFF_NAME = 0x30
OFF_CMDLINE = 0x40
OFF_ID = 0x240
OFF_RECOVERY_DTBO_SIZE = 0x660
OFF_RECOVERY_DTBO_OFFSET = 0x664
OFF_HEADER_SIZE = 0x66C
OFF_DTB_SIZE = 0x670
OFF_DTB_ADDR = 0x674


def align(n: int, page: int = DEFAULT_PAGE) -> int:
    return (n + page - 1) // page * page


def u32(data: bytes, off: int) -> int:
    return struct.unpack_from("<I", data, off)[0]


def u64(data: bytes, off: int) -> int:
    return struct.unpack_from("<Q", data, off)[0]


class C4BootImage:
    """A legacy (v0/v1/v2) MediaTek boot image."""

    def __init__(self, data: bytes):
        if data[:8] != BOOT_MAGIC:
            raise ValueError("not an Android boot image (missing ANDROID! magic)")
        self.raw = data
        self.header_size = u32(data, OFF_HEADER_SIZE)
        self.header_version = u32(data, OFF_HEADER_VERSION)
        self.page_size = u32(data, OFF_PAGE_SIZE)
        if self.page_size not in (2048, 4096):
            raise ValueError(f"unsupported page size {self.page_size}")
        if self.header_version not in (0, 1, 2):
            raise ValueError(
                f"header v{self.header_version} is not the C4 layout; "
                "this tool only handles MediaTek legacy boot images (v0/v1/v2)")

        self.kernel_size = u32(data, OFF_KERNEL_SIZE)
        self.kernel_addr = u32(data, OFF_KERNEL_ADDR)
        self.ramdisk_size = u32(data, OFF_RAMDISK_SIZE)
        self.ramdisk_addr = u32(data, OFF_RAMDISK_ADDR)
        self.tags_addr = u32(data, OFF_TAGS_ADDR)
        self.dtb_size = u32(data, OFF_DTB_SIZE) if self.header_version >= 2 else 0
        self.dtb_addr = u64(data, OFF_DTB_ADDR) if self.header_version >= 2 else 0

        self.kernel_offset = align(self.header_size, self.page_size)
        self.ramdisk_offset = self.kernel_offset + align(self.kernel_size, self.page_size)
        self.dtb_offset = self.ramdisk_offset + align(self.ramdisk_size, self.page_size)

        self.kernel = data[self.kernel_offset:self.kernel_offset + self.kernel_size]
        self.ramdisk = data[self.ramdisk_offset:self.ramdisk_offset + self.ramdisk_size]
        self.dtb = data[self.dtb_offset:self.dtb_offset + self.dtb_size]

        self.avb_blob = b""
        self.avb_footer = b""
        footer = data[-64:]
        if footer[:4] == AVB_FOOTER_MAGIC:
            self.avb_footer = footer
            # AvbFooter (all integers big endian): magic[4], version_major,
            # version_minor, original_image_size(u64), vbmeta_offset(u64),
            # vbmeta_size(u64), reserved[28]
            self.original_image_size, vbmeta_offset, vbmeta_size = \
                struct.unpack_from(">QQQ", footer, 12)
            if 0 < vbmeta_size and vbmeta_offset + vbmeta_size <= len(data):
                self.avb_blob = data[vbmeta_offset:vbmeta_offset + vbmeta_size]
                self.avb_offset = vbmeta_offset
            else:
                self.avb_offset = None
        else:
            self.avb_offset = None

    # ---------------------------------------------------------------- info

    def describe(self) -> str:
        kgz = self.kernel[:2] == b"\x1f\x8b"
        rgz = self.ramdisk[:2] == b"\x1f\x8b"
        is_dt_table = self.dtb[:4] == DT_TABLE_MAGIC
        avb_off = self.avb_offset if self.avb_offset is not None else "none"
        cmdline = self.raw[OFF_CMDLINE:OFF_CMDLINE + 512].split(b"\0")[0].decode(
            "ascii", "replace")
        return (
            f"header v{self.header_version} page={self.page_size} "
            f"size={len(self.raw)}\n"
            f"  kernel  @{self.kernel_offset:#x} {self.kernel_size} bytes "
            f"(load {self.kernel_addr:#x}) gzip={kgz}\n"
            f"  ramdisk @{self.ramdisk_offset:#x} {self.ramdisk_size} bytes "
            f"(load {self.ramdisk_addr:#x}) gzip={rgz}\n"
            f"  dtb     @{self.dtb_offset:#x} {self.dtb_size} bytes "
            f"(load {self.dtb_addr:#x}) dt_table={is_dt_table}\n"
            f"  cmdline {cmdline[:90]}\n"
            f"  avb     @{avb_off} blob={len(self.avb_blob)} bytes "
            f"footer={bool(self.avb_footer)}"
        )

    def ramdisk_entries(self) -> list:
        return cpio_parse(decompress(self.ramdisk))

    def content_end(self) -> int:
        """Offset just past the last meaningful byte (kernel..avb)."""
        end = self.dtb_offset + self.dtb_size
        if self.avb_offset is not None:
            end = max(end, self.avb_offset + len(self.avb_blob))
        return end

    # --------------------------------------------------------------- build

    def repack(self, kernel: bytes = None, ramdisk: bytes = None, dtb: bytes = None,
               image_size: int = None, update_id: bool = True,
               kernel_addr: int = None, cmdline_append: str = None,
               cmdline: str = None) -> bytes:
        kernel = self.kernel if kernel is None else kernel
        ramdisk = self.ramdisk if ramdisk is None else ramdisk
        dtb = self.dtb if dtb is None else dtb
        if dtb and dtb[:4] == FDT_MAGIC:
            dtb = wrap_dt_table(dtb)

        page = self.page_size
        size = image_size if image_size is not None else len(self.raw)
        header = bytearray(self.raw[:self.kernel_offset])

        koff = align(self.header_size, page)
        roff = koff + align(len(kernel), page)
        doff = roff + align(len(ramdisk), page)
        avb_off = doff + align(len(dtb), page)

        out = bytearray(header[:koff])
        out += kernel + b"\0" * (align(len(kernel), page) - len(kernel))
        out += ramdisk + b"\0" * (align(len(ramdisk), page) - len(ramdisk))
        out += dtb + b"\0" * (align(len(dtb), page) - len(dtb))
        out += b"\0" * (avb_off - len(out))

        struct.pack_into("<I", out, OFF_KERNEL_SIZE, len(kernel))
        struct.pack_into("<I", out, OFF_RAMDISK_SIZE, len(ramdisk))
        struct.pack_into("<I", out, OFF_DTB_SIZE, len(dtb))
        struct.pack_into("<I", out, OFF_HEADER_SIZE, HEADER_SIZE_V2)
        if update_id:
            # v0 header carries a SHA-1 of header+kernel+ramdisk.  Nothing in
            # the MTK boot path verifies it, and the staged content changed,
            # so clear it instead of leaving a stale hash behind.
            out[OFF_ID:OFF_ID + 32] = b"\0" * 32

        if kernel_addr is not None:
            struct.pack_into("<I", out, OFF_KERNEL_ADDR, kernel_addr)

        if cmdline is None and cmdline_append:
            old = bytes(out[OFF_CMDLINE:OFF_CMDLINE + 512]).split(b"\0")[0].decode(
                "ascii", "replace")
            extra = [a for a in cmdline_append.split() if a not in old.split()]
            if extra:
                cmdline = (old + " " + " ".join(extra)).strip()
        if cmdline is not None:
            raw = cmdline.encode("ascii", "replace")[:511]
            out[OFF_CMDLINE:OFF_CMDLINE + 512] = raw + b"\0" * (512 - len(raw))

        if self.avb_blob:
            avb_off = len(out)          # already page aligned
            out += self.avb_blob
            footer = bytearray(self.avb_footer)
            struct.pack_into(">Q", footer, 12, avb_off)
            struct.pack_into(">Q", footer, 20, avb_off)
            struct.pack_into(">Q", footer, 28, len(self.avb_blob))
            # avbtool puts the footer in the last 64 bytes of the partition,
            # so the whole image is padded *before* the footer is appended.
            pad = size - 64 - len(out)
            if pad < 0:
                raise ValueError(
                    f"repacked image needs {len(out) + 64} bytes but the partition "
                    f"only holds {size} bytes")
            out += b"\0" * pad
            out += footer
            return bytes(out)
        elif self.avb_footer:
            out += b"\0" * (size - 64 - len(out))
            out += self.avb_footer
            return bytes(out)

        if len(out) > size:
            raise ValueError(
                f"repacked image is {len(out)} bytes but the partition only holds "
                f"{size} bytes ({len(out) - size} bytes over)")
        out += b"\0" * (size - len(out))
        return bytes(out)


def wrap_dt_table(fdt: bytes, page: int = 4096) -> bytes:
    """Wrap a plain FDT into MediaTek's dt_table container (single entry)."""
    header_size = 32
    entry_size = 32
    total = header_size + entry_size + align(len(fdt), page)
    head = struct.pack(">IIIIIIII", 0xD7B7AB1E, total, header_size, entry_size,
                       1, header_size, page, 0)
    entry = struct.pack(">II", len(fdt), header_size + entry_size) + b"\0" * 24
    return head + entry + fdt + b"\0" * (align(len(fdt), page) - len(fdt))


# ------------------------------------------------------------------ cpio

def cpio_parse(data: bytes):
    """Parse a newc/crc cpio archive into [name, mode, payload] entries."""
    entries = []
    off = 0
    while off + 110 <= len(data):
        hdr = data[off:off + 110]
        if hdr[:6] not in (b"070701", b"070702"):
            break
        fields = [int(hdr[6 + i * 8:6 + (i + 1) * 8], 16) for i in range(13)]
        mode, filesize, namesize = fields[1], fields[6], fields[11]
        name = data[off + 110:off + 110 + namesize - 1].decode("utf-8", "surrogateescape")
        pos = (off + 110 + namesize + 3) & ~3
        payload = data[pos:pos + filesize]
        off = (pos + filesize + 3) & ~3
        if name == "TRAILER!!!":
            break
        entries.append([name, mode, payload])
    return entries


def cpio_build(entries) -> bytes:
    out = io.BytesIO()
    ino = 1
    for name, mode, payload in entries:
        name_b = name.encode("utf-8", "surrogateescape") + b"\0"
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


def decompress(blob: bytes) -> bytes:
    if blob[:2] == b"\x1f\x8b":
        # tolerate a trailing bootconfig blob appended after the gzip member
        d = zlib.decompressobj(16 + zlib.MAX_WBITS)
        return d.decompress(blob)
    if blob[:4] == b"\x28\xb5\x2f\xfd":
        try:
            import zstandard  # noqa: F401
        except ImportError:
            raise ValueError("zstd ramdisk: install the 'zstandard' module")
        import zstandard
        return zstandard.ZstdDecompressor().decompress(blob)
    return blob


def compress(raw: bytes, level: int = 9) -> bytes:
    buf = io.BytesIO()
    with gzip.GzipFile(fileobj=buf, mode="wb", compresslevel=level, mtime=0) as gz:
        gz.write(raw)
    return buf.getvalue()


def load(path: str) -> C4BootImage:
    with open(path, "rb") as fh:
        return C4BootImage(fh.read())


if __name__ == "__main__":
    import sys
    for p in sys.argv[1:]:
        print(f"== {p}")
        print(load(p).describe())
