#!/bin/bash
# Fast local C4 diagnostic kernel build (GCC, ~3 min on 20 cores).
#
# Mirrors the CI patch set (c4/tools/patch-tree.py) but builds with the local
# aarch64 GCC instead of the DDK clang, which is fine for diagnostics: the
# resulting kernel is not KMI compatible, it only has to boot and print.
#
#   local-build.sh <tag>
#
set -euo pipefail
TAG=${1:-local}
K=$HOME/ack-6.6
OUT=$K/out_gcc
REPO=/mnt/d/C4_Work/android_kernel_mt6762-65_6.6-android15
D=/mnt/d/C4_Work/dist
export ARCH=arm64
export CROSS_COMPILE=aarch64-linux-gnu-

cd "$K"
echo "== clean tree and apply the C4 patches"
git checkout -- . 2>/dev/null || true
python3 "$REPO/c4/tools/patch-tree.py"

echo "== configure (gki_defconfig, GCC, no KASLR)"
make O=out_gcc ARCH=arm64 CROSS_COMPILE="$CROSS_COMPILE" gki_defconfig >/dev/null
scripts/config --file out_gcc/.config \
    -d LOCALVERSION_AUTO -d RANDOMIZE_BASE \
    --set-str LOCALVERSION "-c4$TAG"
make O=out_gcc ARCH=arm64 CROSS_COMPILE="$CROSS_COMPILE" olddefconfig >/dev/null
grep -E '^CONFIG_(LOCALVERSION|RANDOMIZE_BASE|CC_IS_GCC|CC_IS_CLANG)=' out_gcc/.config || true

echo "== build Image.gz"
date
make O=out_gcc ARCH=arm64 CROSS_COMPILE="$CROSS_COMPILE" -j"$(nproc)" Image.gz 2>&1 | tail -5
date
ls -l out_gcc/arch/arm64/boot/Image.gz

echo "== pack boot image"
cd "$REPO"
python3 c4/patch_boot.py \
  --stock "$D/c4-stock/boot_a.img" \
  --kernel "$K/out_gcc/arch/arm64/boot/Image.gz" \
  --stage1 "$D/release/stage1" \
  --dtb "$D/release/c4-board-nopmu.dtb" \
  --bootconfig "kernel.initcall_debug kernel.ignore_loglevel kernel.nmi_watchdog=0 kernel.softlockup_panic=1 kernel.watchdog_thresh=5 kernel.panic_print=0xff c4img=$TAG" \
  --kernel-addr 0x40000000 \
  --out "$D/recover/boot_a-$TAG.img" 2>&1 | tail -4
sha256sum "$D/recover/boot_a-$TAG.img"
cp -f "$D/recover/boot_a-$TAG.img" "/mnt/d/C4_Work/boot_a-$TAG.img"
echo "DONE: D:\\C4_Work\\boot_a-$TAG.img"
