#!/bin/bash
# Assemble the flashable C4 images from a release of this repository.
#
# The workflow publishes Image.gz and the two staged module tarballs (fixed
# names) for every v* tag.  This script downloads them, merges the board DT
# overlay into the stock dtb, and produces boot_a.img / vendor_a.img that can
# be flashed with fastboot / fastbootd.
#
# Usage:
#   build-images.sh <tag> [stock-dir] [out-dir]
#   build-images.sh v0.1-c4-test1 /mnt/d/C4_Work/C4-MT6762-Stock /mnt/d/C4_Work/dist/release
set -euo pipefail

TAG=${1:?release tag, e.g. v0.1-c4-test1}
STOCK=${2:-/mnt/d/C4_Work/C4-MT6762-Stock}
OUT=${3:-/mnt/d/C4_Work/dist/release}
REPO_SLUG=${REPO_SLUG:-coolzyd9107/android_kernel_mt6762-65_6.6-android15}
HERE=$(cd "$(dirname "$0")/.." && pwd)          # .../c4
ROOT=$(cd "$HERE/.." && pwd)                    # repo root
BASE="https://github.com/$REPO_SLUG/releases/download/$TAG"

mkdir -p "$OUT"
cd "$OUT"

echo "== downloading $TAG"
for f in Image.gz stage1-modules.tar.gz stage2-modules.tar.gz; do
    if [ ! -s "$f" ]; then
        curl -fsSL --retry 3 -o "$f" "$BASE/$f"
    fi
    printf '  %-26s %s bytes\n' "$f" "$(stat -c%s "$f")"
done

echo "== unpacking module stages"
rm -rf stage1 stage2
mkdir -p stage1 stage2
tar -C stage1 -xzf stage1-modules.tar.gz
tar -C stage2 -xzf stage2-modules.tar.gz
echo "  stage1: $(find stage1/lib/modules -name '*.ko' | wc -l) modules"
echo "  stage2: $(find stage2/lib/modules -name '*.ko' | wc -l) modules"

echo "== board DT overlay"
python3 "$HERE/dts/apply_overlay.py" --stock-boot "$STOCK/boot_a.img" --out "$OUT/c4-board.dtb"

echo "== boot_a.img"
python3 "$HERE/patch_boot.py" --stock "$STOCK/boot_a.img" --kernel "$OUT/Image.gz" \
    --stage1 "$OUT/stage1" --dtb "$OUT/c4-board.dtb" --out "$OUT/boot_a.img"

echo "== vendor_a.img"
python3 "$HERE/patch_vendor.py" --vendor "$STOCK/vendor_a.img" \
    --stage2 "$OUT/stage2" --out "$OUT/vendor_a.img"

echo "== verify"
python3 "$HERE/verify_image.py" --boot "$OUT/boot_a.img" \
    --kmi 8 --expect-debug-props \
    --stage1 "$OUT/stage1" --stage2 "$OUT/stage2" || true

echo
echo "ready:"
ls -l "$OUT/boot_a.img" "$OUT/vendor_a.img"
sha256sum "$OUT/boot_a.img" "$OUT/vendor_a.img"
