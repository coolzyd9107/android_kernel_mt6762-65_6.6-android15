#!/usr/bin/env python3
"""Split the built modules into the C4 stage-1 and stage-2 sets.

The C4 has no usable vendor_boot partition: its stock boot image is a
MediaTek legacy image that carries kernel + ramdisk + dtb, and every module
lives in ``/vendor/lib/modules``.  A GKI 6.6 port therefore has to move the
boot-critical modules into the boot ramdisk:

  stage 1 -> boot ramdisk ``lib/modules``   (loaded by first-stage init)
  stage 2 -> ``/vendor/lib/modules``        (loaded by init once /vendor is up)

Lists (one module per line, ``build_name[:install_name]``, ``#`` comments):

  modules.stage1.list        SoC modules for the boot ramdisk  (required)
  modules.stage2.list        SoC modules for the vendor image (required)
  modules.board.stage1.list  board modules for the ramdisk    (optional)
  modules.board.stage2.list  board modules for the vendor     (optional)

Optional entries that were not built are reported and skipped, so the port
builds before the board drivers are finished.

Usage:
  stage_modules.py --modules dist/modules --out dist/stages \\
                   [--board c4_board_modules] [--lists c4]
"""

from __future__ import annotations

import argparse
import os
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))

SOURCES = (
    ("stage1", "modules.stage1.list", True),
    ("stage2", "modules.stage2.list", True),
    ("stage1", "modules.board.stage1.list", False),
    ("stage2", "modules.board.stage2.list", False),
)


def parse_list(path: str):
    """Return [(build_name, install_name)] preserving file order."""
    entries = []
    for lineno, line in enumerate(open(path, encoding="utf-8"), 1):
        line = line.split("#", 1)[0].strip()
        if not line:
            continue
        if ":" in line:
            build, install = line.split(":", 1)
            build, install = build.strip(), install.strip()
        else:
            build = install = line
        if build.endswith(".ko"):
            build = build[:-3]
        if install.endswith(".ko"):
            install = install[:-3]
        if not build or not install:
            raise SystemExit(f"{path}:{lineno}: malformed entry {line!r}")
        entries.append((build, install))
    return entries


def index_modules(dirs):
    mods = {}
    for d in dirs:
        if not d or not os.path.isdir(d):
            continue
        for name in os.listdir(d):
            if name.endswith(".ko"):
                mods.setdefault(name[:-3], os.path.join(d, name))
    return mods


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--modules", required=True, help="directory with the built .ko files")
    ap.add_argument("--board", action="append", default=[],
                    help="directory with board .ko files (repeatable)")
    ap.add_argument("--out", required=True, help="output root (stage1/, stage2/)")
    ap.add_argument("--lists", default=HERE, help="directory holding the *.list files")
    ap.add_argument("--strict", action="store_true",
                    help="fail when an optional (board) module is missing")
    args = ap.parse_args()

    mods = index_modules([args.modules] + args.board)
    print(f"built modules: {len(mods)} (.ko files found)")

    stages = {"stage1": [], "stage2": []}
    for stage, listname, required in SOURCES:
        path = os.path.join(args.lists, listname)
        if not os.path.isfile(path):
            if required:
                raise SystemExit(f"missing required list {path}")
            continue
        for build, install in parse_list(path):
            if build not in mods:
                if required or args.strict:
                    raise SystemExit(f"{listname}: {build}.ko was not built")
                print(f"  {listname}: {build}.ko not built yet -> skipped")
                continue
            stages[stage].append((build, install, mods[build]))

    for stage in ("stage1", "stage2"):
        entries = stages[stage]
        seen = set()
        unique = []
        for build, install, src in entries:
            if install in seen:
                print(f"warning: {stage}: duplicate {install}.ko dropped", file=sys.stderr)
                continue
            seen.add(install)
            unique.append((build, install, src))
        stages[stage] = unique

    root = os.path.abspath(args.out)
    shutil.rmtree(root, ignore_errors=True)

    for stage in ("stage1", "stage2"):
        entries = stages[stage]
        moddir = os.path.join(root, stage, "lib", "modules")
        os.makedirs(moddir, exist_ok=True)
        for build, install, src in entries:
            shutil.copy2(src, os.path.join(moddir, install + ".ko"))
        load = "".join(install + ".ko\n" for build, install, src in entries)
        with open(os.path.join(moddir, "modules.load"), "w", encoding="utf-8", newline="\n") as fh:
            fh.write(load)
        total = sum(os.path.getsize(os.path.join(moddir, i + ".ko"))
                    for b, i, s in entries)
        print(f"{stage}: {len(entries)} modules, {total} bytes")
        for build, install, src in entries:
            renamed = "" if build == install else f" (built as {build}.ko)"
            print(f"  {install}.ko{renamed}")

    if not stages["stage1"]:
        raise SystemExit("stage1 is empty: nothing would be loaded at boot")
    if not stages["stage2"]:
        print("warning: stage2 is empty; the vendor module set will not be replaced",
              file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
