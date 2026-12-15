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
    echo "[uid=0 gid=0 perms=0755] /data/cradle/$f=$BIN/$f"
  done
} > local/snippets/data_files.custom

# run the demo once the system is up; output goes to the serial console
cat > local/snippets/post_start.custom <<'EOS'
echo "CRADLEX: files on the target:"
ls -la /data/cradle 2>&1
echo "CRADLEX: starting demo"
if [ -f /data/cradle/cradle-demo.sh ]; then
  ksh /data/cradle/cradle-demo.sh /data/cradle
else
  echo "CRADLEX: demo files missing on /data"
fi
EOS

mkqnximage --type=qemu --arch=x86_64 --hostname=cradlex --build > mkqnximage.log 2>&1 || {
  echo "mkqnximage failed:"; tail -40 mkqnximage.log; exit 1; }
tail -5 mkqnximage.log
ls -la output
