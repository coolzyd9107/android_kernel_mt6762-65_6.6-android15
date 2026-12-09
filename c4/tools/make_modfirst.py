#!/usr/bin/env python3
"""Repack a C4 boot image with a working first-stage module setup.

Android's first-stage init loads modules listed in /lib/modules/modules.load
through LoadWithAliases(), which first reads /lib/modules/modules.alias.  Our
ramdisk only had modules.load, so every entry failed silently ("LoadWithAliases
was unable to load mtk_sd") and no driver ever loaded - first-stage init then
waited forever for block devices.

This tool rebuilds modules.load (storage first, dependency order) and generates
the modules.alias / modules.dep / modules.softdep / modules.blocklist files that
depmod would normally produce, reading the metadata straight out of the .ko
files (no depmod / kernel release directory needed).
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import c4img  # noqa: E402

ORDER = [
    "clk-mtk-bf61.ko",
    "pinctrl-mt6765-bf61.ko",
    "mtk-pmic-wrap.ko",
    "mt6397-core.ko",
    "mt6357-regulator.ko",
    "rtc-mt6397.ko",
    "mtk-pm-domains.ko",
    "i2c-mt65xx.ko",
    "8250_mtk.ko",
    "nvmem-mtk-efuse.ko",
    "mt6577_auxadc.ko",
    "phy-mtk-tphy.ko",
    "musb_hdrc.ko",
    "mediatek_musb.ko",
    "irq-mtk-sysirq.ko",
]

# Drivers that are compiled into the kernel for this bring-up build.  Shipping
# the matching .ko would fail with "Driver 'x' is already registered" and abort
# the whole modules.load list (that is what kept the clock drivers from loading
# and eMMC from probing).
BUILTIN = {"mtk-sd.ko"}

MODINFO_RE = re.compile(rb"([a-z_]+)=([!\x20-\x7e]{0,200}?)\x00")


def modinfo_of(data: bytes) -> dict[str, list[str]]:
    """Pull alias/depends/softdep strings out of a .ko's .modinfo section."""
    out: dict[str, list[str]] = {}
    for key in (b"alias", b"depends", b"softdep"):
        keypat = re.compile(key + rb"=([!\x20-\x7e]{0,200}?)\x00")
        for m in keypat.finditer(data):
            val = m.group(1).decode("ascii", "replace")
            if val:
                out.setdefault(key.decode(), []).append(val)
    return out


def main() -> int:
    src = Path(sys.argv[1])
    dst = Path(sys.argv[2])
    local_dir = Path(sys.argv[3]) if len(sys.argv) > 3 else None

    img = c4img.load(str(src))
    entries = img.ramdisk_entries()
    by_name = {name: (mode, data) for name, mode, data in entries}

    # Optionally swap in locally built modules (same tree/config/clang as the
    # kernel), so vermagic and symbol CRCs match instead of the CI ones.
    replaced = 0
    if local_dir and local_dir.is_dir():
        for ko in sorted(local_dir.glob("*.ko")):
            target = f"lib/modules/{ko.name}"
            if target in by_name:
                _m, data = by_name[target]
                new = ko.read_bytes()
                if new != data:
                    by_name[target] = (0o100644, new)
                    replaced += 1
        print(f"local modules: {replaced} replaced from {local_dir}")

    kos = {n.rsplit("/", 1)[-1]: d for n, (_m, d) in by_name.items()
           if n.startswith("lib/modules/") and n.endswith(".ko")}

    builtin_norm = {b.replace("-", "_") for b in BUILTIN}
    dropped = [f for f in list(kos) if f.replace("-", "_") in builtin_norm]
    for fname in dropped:
        del kos[fname]
        by_name.pop(f"lib/modules/{fname}", None)
    if dropped:
        print(f"built-in drivers dropped from the ramdisk: {dropped}")

    # Android's module loader talks about modules by their underscored name
    # ("mtk_sd"), so keep file names and list entries underscored as well; with
    # "mtk-sd.ko" it looked for a file that did not exist and failed silently.
    rename = {}
    for fname in list(kos):
        ufname = fname.replace("-", "_")
        if ufname != fname:
            rename[fname] = ufname
    for old, new in rename.items():
        data = kos.pop(old)
        kos[new] = data
        del by_name[f"lib/modules/{old}"]
        by_name[f"lib/modules/{new}"] = (0o100644, data)

    name_to_file = {}
    for fname in kos:
        name_to_file[fname[:-3].replace("-", "_")] = fname
        name_to_file[fname[:-3]] = fname

    ordered = [m.replace("-", "_") for m in ORDER]
    present = [m for m in ordered if m in kos]
    present += [m for m in sorted(kos) if m not in present]
    print(f"modules: {len(present)} (ordered list from {len(ORDER)}, "
          f"{len(rename)} files renamed to underscores)")

    load = "\n".join(present).encode()
    alias_lines: list[str] = []
    dep_lines: list[str] = []
    softdep_lines: list[str] = []

    for fname in present:
        info = modinfo_of(kos[fname])
        for a in info.get("alias", []):
            alias_lines.append(f"alias {a} {fname}")
        deps = []
        for dep in " ".join(info.get("depends", [])).split():
            dep_file = name_to_file.get(dep, dep.replace("_", "-") + ".ko")
            if dep_file in kos:
                deps.append(dep_file)
        dep_line = f"{fname}:"
        if deps:
            dep_line += " " + " ".join(deps)
        dep_lines.append(dep_line)
        for sd in info.get("softdep", []):
            softdep_lines.append(f"{fname}: {sd}")

    extra = {
        "lib/modules/modules.load": load,
        "lib/modules/modules.alias": ("\n".join(alias_lines) + "\n").encode(),
        "lib/modules/modules.dep": ("\n".join(dep_lines) + "\n").encode(),
        "lib/modules/modules.softdep": ("\n".join(softdep_lines) + "\n").encode(),
        "lib/modules/modules.blocklist": b"",
    }
    for name, data in extra.items():
        by_name[name] = (0o100644, data)

    out = [(n, m, d) for n, (m, d) in by_name.items()]
    ramdisk = c4img.compress(c4img.cpio_build(out))
    dst.write_bytes(img.repack(ramdisk=ramdisk))
    print(f"modules.alias: {len(alias_lines)} entries, "
          f"modules.dep: {len(dep_lines)} lines")
    print(f"wrote {dst}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
