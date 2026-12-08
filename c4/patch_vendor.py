#!/usr/bin/env python3
"""Replace the stage-2 modules inside the C4 vendor ext4 image.

The C4 keeps ``/vendor`` as a logical partition inside ``super``; the ext4
image extracted from it (``lp.py extract super.img vendor_a vendor_a.img``)
holds the modules under ``/lib/modules``, which is ``/vendor/lib/modules`` at
run time.

This tool edits the ext4 image in place through e2fsprogs ``debugfs``:

  1. delete the modules that are being replaced (frees their blocks first,
     which matters because the stock image only has a few MB of slack),
  2. check that the free space is enough for the new set,
  3. write the new .ko files, ``modules.load`` and a regenerated
     ``modules.dep``.

Usage:
  patch_vendor.py --vendor vendor_a.img --stage2 out/stages/stage2 --out vendor_a.new.img
  patch_vendor.py --from-super super.img --stage2 out/stages/stage2 --out vendor_a.img
  patch_vendor.py --vendor vendor_a.img --list
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile

import lp

CANDIDATE_DIRS = ("/lib/modules", "/vendor/lib/modules")
BLOCK = 4096
DATA_FILES = ("modules.load", "modules.dep", "modules.alias", "modules.softdep")


def debugfs(image: str, command: str, write: bool = False) -> str:
    args = ["debugfs"]
    if write:
        args.append("-w")
    args += ["-R", command, image]
    proc = subprocess.run(args, capture_output=True, text=True)
    out = (proc.stdout or "") + (proc.stderr or "")
    if proc.returncode != 0 and "not found" not in out.lower():
        raise RuntimeError(f"debugfs {command!r} failed: {out.strip()}")
    return out


def module_dir(image: str) -> str:
    for d in CANDIDATE_DIRS:
        out = debugfs(image, f"stat {d}")
        if " Inode:" in out or "Inode:" in out:
            return d
    raise SystemExit(f"{image}: neither {CANDIDATE_DIRS[0]} nor "
                     f"{CANDIDATE_DIRS[1]} exists")


def list_modules(image: str, directory: str):
    out = debugfs(image, f"ls -l {directory}")
    mods = {}
    for line in out.splitlines():
        m = re.match(r"\s*\d+\s+\d+\s+\(\d+\)\s+\d+\s+\d+\s+(\d+)\s+\S+\s+\S+\s+(\S+)", line)
        if not m:
            continue
        size, name = int(m.group(1)), m.group(2)
        if name.endswith(".ko"):
            mods[name[:-3]] = size
    return mods


def free_blocks(image: str):
    out = debugfs(image, "stats")
    block_size = BLOCK
    free = None
    for line in out.splitlines():
        if "Block size" in line:
            block_size = int(line.split(":")[1].strip())
        elif "Free blocks" in line:
            free = int(line.split(":")[1].strip())
    if free is None:
        raise SystemExit(f"{image}: could not read free block count")
    return free, block_size


def read_stage2(path: str):
    """Return ({module stem: local path}, {data file name: local path})."""
    moddir = os.path.join(path, "lib", "modules")
    if not os.path.isdir(moddir):
        raise SystemExit(f"{path}: no lib/modules directory")
    modules = {}
    extras = {}
    for name in sorted(os.listdir(moddir)):
        full = os.path.join(moddir, name)
        if not os.path.isfile(full):
            continue
        if name.endswith(".ko"):
            modules[name[:-3]] = full
        elif name in DATA_FILES:
            extras[name] = full
    return modules, extras


def build_dep(modules) -> str:
    """modules.dep in the layout the stock C4 vendor image uses."""
    return "".join(f"/vendor/lib/modules/{name}.ko:\n" for name in modules)


def grow_ext4(image: str, extra_blocks: int, block_size: int) -> int:
    """Enlarge the ext4 image by extra_blocks and return the new free count."""
    for tool in ("e2fsck", "resize2fs"):
        if not shutil.which(tool):
            raise SystemExit(f"{tool} not found: install e2fsprogs to grow the image")
    new_size = os.path.getsize(image) + extra_blocks * block_size
    new_size = (new_size + 0xFFFFF) & ~0xFFFFF          # round up to 1 MiB
    print(f"growing ext4   : {os.path.getsize(image)} -> {new_size} bytes")
    subprocess.run(["e2fsck", "-fy", image], capture_output=True, text=True)
    with open(image, "r+b") as fh:
        fh.truncate(new_size)
    proc = subprocess.run(["resize2fs", image], capture_output=True, text=True)
    if proc.returncode != 0:
        sys.stderr.write(proc.stdout + proc.stderr)
        raise SystemExit(f"resize2fs failed on {image}")
    free, _ = free_blocks(image)
    if free * block_size < extra_blocks * block_size:
        raise SystemExit(f"{image}: grow did not free enough blocks ({free})")
    return free


def patch(vendor: str, stage2: str, out: str, grow: str = "auto"):
    modules, extras = read_stage2(stage2)
    if not modules:
        raise SystemExit(f"{stage2}: no .ko files")

    if "modules.load" in extras:
        listed = [line.strip() for line in
                  open(extras["modules.load"], encoding="utf-8") if line.strip()]
        listed = [n[:-3] if n.endswith(".ko") else n for n in listed]
        unknown = [n for n in listed if n not in modules]
        if unknown:
            raise SystemExit("modules.load lists modules that were not staged: "
                             + ", ".join(unknown))
        if set(listed) != set(modules):
            missing = sorted(set(modules) - set(listed))
            print(f"warning: staged but not in modules.load: {', '.join(missing)}",
                  file=sys.stderr)

    directory = module_dir(vendor)
    stock = list_modules(vendor, directory)
    print(f"vendor module dir : {directory}")
    print(f"stock modules     : {len(stock)}")
    print(f"new modules       : {len(modules)}")

    if out != vendor:
        shutil.copy2(vendor, out)

    # 1. free the blocks of every module we are going to replace
    for name in modules:
        if name in stock:
            debugfs(out, f"rm {directory}/{name}.ko", write=True)
    removed = len([n for n in modules if n in stock])

    # 2. space check, growing the ext4 when the new set does not fit
    free, block_size = free_blocks(out)
    need = sum(os.path.getsize(p) for p in modules.values())
    need_blocks = (need + block_size - 1) // block_size + 64
    print(f"free blocks       : {free} ({free * block_size / 1048576:.1f} MiB), "
          f"need ~{need_blocks} ({need / 1048576:.1f} MiB)")
    if free < need_blocks:
        if grow == "no":
            raise SystemExit(f"{out}: not enough free space for the new modules")
        free = grow_ext4(out, need_blocks - free + 1024, block_size)
        print(f"grown             : {os.path.getsize(out)} bytes, "
              f"{free} free blocks ({free * block_size / 1048576:.1f} MiB)")

    # 3. write the new files
    for name, path in modules.items():
        debugfs(out, f"write {path} {directory}/{name}.ko", write=True)
    if "modules.load" in extras:
        debugfs(out, f"rm {directory}/modules.load", write=True)
        debugfs(out, f"write {extras['modules.load']} {directory}/modules.load", write=True)
    with tempfile.NamedTemporaryFile("w", suffix=".dep", delete=False, newline="\n") as fh:
        dep_path = fh.name
        fh.write(build_dep(modules))
    try:
        debugfs(out, f"rm {directory}/modules.dep", write=True)
        debugfs(out, f"write {dep_path} {directory}/modules.dep", write=True)
    finally:
        os.unlink(dep_path)

    # 4. verify
    after = list_modules(out, directory)
    missing = [n for n in modules if n not in after]
    if missing:
        raise SystemExit("modules missing after patch: " + ", ".join(missing))
    bad = [n for n, p in modules.items() if after[n] != os.path.getsize(p)]
    if bad:
        raise SystemExit("size mismatch after patch: " + ", ".join(bad))
    print(f"replaced          : {removed} modules, {len(modules)} installed, "
          f"{len(stock) - removed} stock modules left untouched")
    if shutil.which("e2fsck"):
        proc = subprocess.run(["e2fsck", "-fn", out], capture_output=True, text=True)
        if proc.returncode not in (0,):
            print(proc.stdout[-2000:])
            raise SystemExit(f"e2fsck reports errors on {out} (exit {proc.returncode})")
        print("e2fsck -fn       : clean")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--vendor", help="vendor_a.img (ext4) to patch")
    ap.add_argument("--from-super", help="extract vendor_a from this super.img first")
    ap.add_argument("--stage2", help="stage-2 module tree (lib/modules/...)")
    ap.add_argument("--out", help="output image (may equal --vendor)")
    ap.add_argument("--grow", default="auto", choices=["auto", "no"],
                    help="auto: enlarge the ext4 with resize2fs when the new "
                         "modules do not fit (the logical partition has to be "
                         "resized when flashing); no: fail instead")
    ap.add_argument("--list", action="store_true", help="only list the stock modules")
    args = ap.parse_args()

    if args.list:
        if not args.vendor:
            ap.error("--list needs --vendor")
        d = module_dir(args.vendor)
        print(f"{d}:")
        for name, size in sorted(list_modules(args.vendor, d).items()):
            print(f"  {name}.ko  {size}")
        return 0

    if not args.out:
        ap.error("--out is required")
    if not args.stage2:
        ap.error("--stage2 is required")

    tmp = None
    try:
        vendor = args.vendor
        if args.from_super:
            tmp = tempfile.mkdtemp(prefix="c4vendor-")
            vendor = os.path.join(tmp, "vendor_a.img")
            with lp.SuperImage(args.from_super) as sup:
                n = sup.extract("vendor_a", vendor)
            print(f"extracted vendor_a from {args.from_super} ({n} bytes)")
        if not vendor:
            ap.error("either --vendor or --from-super is required")
        return patch(vendor, args.stage2, args.out, args.grow)
    finally:
        if tmp:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
