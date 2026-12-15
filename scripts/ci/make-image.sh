#!/bin/bash
# Build a QNX 8.0 x86_64 QEMU image with mkqnximage and put CradleX into it.
# The image starts the CradleX demo automatically after boot.
# Usage: make-image.sh <bindir> <workdir>     (QNX SDP environment sourced)
# SPDX-License-Identifier: Apache-2.0
set -eu
BIN=$(realpath "$1")
WORK=$2
mkdir -p "$WORK/local/snippets"
cd "$WORK"

# files to add to the image's /data partition
{
  for f in cradle-plant cradle-heater cradle-ctl cradle-guard cradle-hog cradle-demo.sh; do
    # paths here are relative to the root of the /data partition
    echo "[uid=0 gid=0 perms=0755] cradle/$f=$BIN/$f"
  done
} > local/snippets/data_files.custom

# run the demo once the system is up; output goes to the serial console
cat > local/snippets/post_start.custom <<'EOS'
D=""
for d in /data/cradle /data/data/cradle /system/cradle; do
  [ -f $d/cradle-demo.sh ] && { D=$d; break; }
done
echo "CRADLEX: files on the target in ${D:-(not found)}:"
[ -n "$D" ] && ls -la $D
echo "CRADLEX: starting demo"
if [ -n "$D" ]; then
  ksh $D/cradle-demo.sh $D
else
  echo "CRADLEX: demo files missing on /data"
  ls -laR /data 2>&1 | head -40
fi
EOS

mkqnximage --type=qemu --arch=x86_64 --hostname=cradlex --build > mkqnximage.log 2>&1 || {
  echo "mkqnximage failed:"; tail -40 mkqnximage.log; exit 1; }
tail -5 mkqnximage.log
ls -la output
echo "CradleX entries in the generated build files:"; grep -rh cradle output/build 2>/dev/null | head -8 || true
