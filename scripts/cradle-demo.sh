#!/bin/sh
# CradleX resilience demo - runs ON the QNX 8.0 target.
#
# Starts the CradleX processes under cradle-guard, then injects six
# emergencies with real QNX commands. Every line printed here (and every
# telemetry line from the processes) is what the video is drawn from.
#
# Usage: cradle-demo.sh [bindir]      (default: folder of this script)
# SPDX-License-Identifier: Apache-2.0

BIN=${1:-$(dirname "$0")}
FAULT=/dev/cradle/fault

scene() {
    echo "### SCENE $1: $2"
}

run() {
    echo "\$ $*"
    eval "$@"
}

echo "### CRADLEX DEMO START"
uname -a
scene 0 "Normal care: QNX 8.0 starts the CradleX processes"
$BIN/cradle-guard &
sleep 3
run "pidin | grep -e STATE -e cradle"
sleep 7

scene 1 "Power cut: mains fails, battery takes over"
run "echo 'mains off' > $FAULT"
sleep 16

scene 2 "Generator starts: normal care resumes"
run "echo 'generator on' > $FAULT"
sleep 10
run "echo 'mains on' > $FAULT"
run "echo 'generator off' > $FAULT"
sleep 6

scene 3 "Silent sensor failure: skin probe A starts to drift"
run "echo 'probe A drift' > $FAULT"
sleep 16

scene 4 "Heater driver crash: killed with SIGSEGV"
run "slay -s SEGV cradle-heater"
sleep 10

scene 5 "CPU flood: runaway lower-priority work on every CPU"
run "$BIN/cradle-hog 10"
sleep 4

scene 6 "Controller crash: the controller itself is killed"
run "slay -s SEGV cradle-ctl"
sleep 10

scene 7 "Final state"
run "cat /dev/cradle/status"
run "pidin | grep -e STATE -e cradle"
echo "### CRADLEX DEMO END"
slay -f cradle-guard cradle-ctl cradle-heater cradle-plant >/dev/null 2>&1
