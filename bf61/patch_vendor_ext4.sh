#!/usr/bin/env bash
# Replace the stage-2 modules inside the BF61 stock vendor_a.img (ext4).
# Usage: patch_vendor_ext4.sh stock_vendor_a.img stage2_dir out_vendor_a.img
set -euo pipefail

STOCK=$1
STAGE=$2
OUT=$3

cp -f "$STOCK" "$OUT"

DIR=/lib/modules
if ! debugfs -R "stat $DIR" "$OUT" >/dev/null 2>&1; then
  DIR=/vendor/lib/modules
fi
debugfs -R "stat $DIR" "$OUT" >/dev/null

# Remove the old modules first, so their blocks are available for the
# (larger) clang/CFI rebuilds.
for ko in "$STAGE"/lib/modules/*.ko; do
  name=$(basename "$ko")
  debugfs -w -R "rm $DIR/$name" "$OUT" >/dev/null 2>&1 || true
done
for old in wlan_drv_gen4m.ko wmt_chrdev_wifi.ko; do
  debugfs -w -R "rm $DIR/$old" "$OUT" >/dev/null 2>&1 || true
done

FREE=$(debugfs -R "stats" "$OUT" 2>/dev/null | awk '/Free blocks:/{print $3}' | head -n1)
NEED_KB=$(du -sk "$STAGE/lib/modules" | awk '{print $1}')
if [ -n "$FREE" ]; then
  NEED_BLOCKS=$(( (NEED_KB * 1024 + 4095) / 4096 + 64 ))
  echo "vendor ext4: free=$FREE blocks, need~$NEED_BLOCKS"
  if [ "$FREE" -lt "$NEED_BLOCKS" ]; then
    echo "not enough free space in vendor image" >&2
    exit 1
  fi
fi

for ko in "$STAGE"/lib/modules/*.ko; do
  name=$(basename "$ko")
  debugfs -w -R "write $ko $DIR/$name" "$OUT" >/dev/null
done

for f in modules.load modules.dep modules.alias modules.softdep; do
  [ -f "$STAGE/lib/modules/$f" ] || continue
  debugfs -w -R "rm $DIR/$f" "$OUT" >/dev/null 2>&1 || true
  debugfs -w -R "write $STAGE/lib/modules/$f $DIR/$f" "$OUT" >/dev/null
done

echo "patched $OUT ($DIR):"
debugfs -R "ls -l $DIR" "$OUT" | tail -n 3
