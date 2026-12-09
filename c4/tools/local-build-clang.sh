#!/bin/bash
# C4 local build that mirrors the GitHub Actions job 1:1.
#
#   * same kernel commit     170954b20ad9307c64c3ce705b609f50852e65ad
#   * same toolchain         DDK clang r510928 (unpacked from the DDK image)
#   * same config            gki_defconfig + MMC_CQHCI + the KMI release string
#   * same patch set         c4/tools/patch-tree.py
#   * same make flags        LLVM=1 LLVM_IAS=1
#
# Only differences: out dir is out_llvm, and RANDOMIZE_BASE is off (bring-up).
#
#   local-build-clang.sh <tag> [--modules]
#
set -euo pipefail

TAG=${1:-clang}
WANT_MODULES=${2:-}
EXTRA_CFG=${3:-}
K=$HOME/ack-6.6
OUT=$K/out_llvm
REPO=/mnt/d/C4_Work/android_kernel_mt6762-65_6.6-android15
D=/mnt/d/C4_Work/dist
KERNEL_SHA=170954b20ad9
CLANG_DIR=$HOME/ddk-root/rootfs/opt/ddk/clang/clang-r510928

export ARCH=arm64
export PATH="$CLANG_DIR/bin:$PATH"

echo "== toolchain"
clang --version | head -2
ld.lld --version | head -1

echo
echo "== kernel tree"
cd "$K"
git checkout -- . 2>/dev/null || true
git log --oneline -1
if ! git cat-file -e "$KERNEL_SHA^{commit}" 2>/dev/null; then
    echo "== fetching $KERNEL_SHA (same commit CI builds)"
    git fetch --depth=1 origin 170954b20ad9307c64c3ce705b609f50852e65ad ||
        git fetch --depth=1 https://mirrors.tuna.tsinghua.edu.cn/git/AOSP/kernel/common \
            170954b20ad9307c64c3ce705b609f50852e65ad
fi
git checkout --detach "$KERNEL_SHA" 2>/dev/null || git checkout --detach 170954b20ad9307c64c3ce705b609f50852e65ad
git checkout -- . 2>/dev/null || true
git log --oneline -1
git status --short | head -3

echo
echo "== apply the C4 patches"
python3 "$REPO/c4/tools/patch-tree.py"

echo
echo "== configure exactly like the workflow"
rm -rf out_llvm
make O=out_llvm ARCH=arm64 LLVM=1 LLVM_IAS=1 gki_defconfig >/dev/null
scripts/config --file out_llvm/.config -e MMC_CQHCI
scripts/config --file out_llvm/.config -d LOCALVERSION_AUTO
# C4_STD_RELEASE=1 keeps the official release string so the modules the CI built
# (vermagic "...-android15-8-g<sha>-4k SMP preempt mod_unload modversions") load
# into this kernel instead of being rejected.
if [ "${C4_STD_RELEASE:-0}" = "1" ]; then
    scripts/config --file out_llvm/.config \
        --set-str LOCALVERSION "-android15-8-g${KERNEL_SHA}-4k"
    echo "official release string (module-compatible vermagic)"
else
    scripts/config --file out_llvm/.config \
        --set-str LOCALVERSION "-android15-8-g${KERNEL_SHA}-4k-c4$TAG"
fi
scripts/config --file out_llvm/.config -d RANDOMIZE_BASE
# gki_defconfig has no hung-task detector, and the hang we are chasing is a
# sleeping task (no softlockup fires), so enable it with a short timeout; the
# report prints the blocked task's stack, which names the function.
scripts/config --file out_llvm/.config -e DETECT_HUNG_TASK
scripts/config --file out_llvm/.config --set-val DEFAULT_HUNG_TASK_TIMEOUT 2
scripts/config --file out_llvm/.config -e DETECT_HUNG_TASK_BLOCKER
# LK arms the hardware watchdog before jumping to the kernel; without the MTK
# driver nothing extends or disables it and the board resets a few seconds in.
# The driver is gated on ARCH_MEDIATEK (32-bit) in Kconfig, so patch-tree.py
# relaxes that and we enable it here.
scripts/config --file out_llvm/.config -e MEDIATEK_WATCHDOG
# C4_NOIPV6=1 builds without IPv6 to test whether the early hang lives in the
# inet6_init() chain or is systemic.
if [ "${C4_NOIPV6:-0}" = "1" ]; then
    scripts/config --file out_llvm/.config -d IPV6
    echo "IPv6 disabled for this build"
fi
if [ -n "${C4_EXTRA_CFG:-}" ]; then
    # shellcheck disable=SC2086
    scripts/config --file out_llvm/.config $C4_EXTRA_CFG
    echo "C4_EXTRA_CFG=$C4_EXTRA_CFG"
fi
if [ -n "$EXTRA_CFG" ]; then
    # shellcheck disable=SC2086
    scripts/config --file out_llvm/.config $EXTRA_CFG
    echo "extra config: $EXTRA_CFG"
fi
make O=out_llvm ARCH=arm64 LLVM=1 LLVM_IAS=1 olddefconfig >/dev/null
grep -E '^CONFIG_(CC_IS_CLANG|CFI_CLANG|LTO|MODVERSIONS|RANDOMIZE_BASE|DETECT_HUNG_TASK|DEFAULT_HUNG_TASK_TIMEOUT|LOCALVERSION)=' out_llvm/.config

echo
echo "== build"
date
if [ "$WANT_MODULES" = "--modules" ]; then
    make O=out_llvm ARCH=arm64 LLVM=1 LLVM_IAS=1 -j"$(nproc)" Image.gz modules 2>&1 | tail -6
else
    make O=out_llvm ARCH=arm64 LLVM=1 LLVM_IAS=1 -j"$(nproc)" Image.gz 2>&1 | tail -6
fi
date
ls -l out_llvm/arch/arm64/boot/Image.gz
cat out_llvm/include/config/kernel.release

echo
echo "== pack the boot image"
cd "$REPO"
python3 c4/patch_boot.py \
  --stock "$D/c4-stock/boot_a.img" \
  --kernel "$K/out_llvm/arch/arm64/boot/Image.gz" \
  --stage1 "$D/release/stage1" \
  --dtb "$D/release/c4-board-nopmu.dtb" \
  --bootconfig "kernel.initcall_debug kernel.ignore_loglevel kernel.nmi_watchdog=0 kernel.softlockup_panic=1 kernel.watchdog_thresh=5 kernel.panic_print=0xff c4img=$TAG" \
  --kernel-addr 0x40000000 \
  --out "$D/recover/boot_a-$TAG.img" 2>&1 | tail -4
sha256sum "$D/recover/boot_a-$TAG.img"
cp -f "$D/recover/boot_a-$TAG.img" "/mnt/d/C4_Work/boot_a-$TAG.img"
echo "DONE: D:\\C4_Work\\boot_a-$TAG.img"
