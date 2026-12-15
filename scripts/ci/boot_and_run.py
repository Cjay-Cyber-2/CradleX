#!/usr/bin/env python3
"""Boot the QNX 8.0 QEMU image built by make-image.sh and capture the
CradleX demo from the serial console.

Writes <log>       : the console exactly as received
       <log>.tsv   : host_seconds<TAB>line   (receive time of every line)

Usage: boot_and_run.py <image_workdir> <log> [timeout_s]
SPDX-License-Identifier: Apache-2.0
"""
import glob
import os
import pty
import re
import select
import shutil
import subprocess
import sys
import time

work, log_path = sys.argv[1], sys.argv[2]
timeout = float(sys.argv[3]) if len(sys.argv) > 3 else 600.0

END = "### CRADLEX DEMO END"


def qemu_cmds():
    """Our own QEMU command lines, tried in turn if `mkqnximage --run` cannot start.
    The QNX 8.0 kernel can stop early on some host CPU feature sets, so a few CPU models are tried."""
    disks = sorted(glob.glob(os.path.join(work, "output", "disk-qemu")) +
                   glob.glob(os.path.join(work, "output", "*.img")))
    if not disks:
        return []
    base = ["qemu-system-x86_64", "-smp", "2", "-m", "1024", "-nographic",
            "-serial", "mon:stdio", "-drive", f"file={disks[0]},if=ide,format=raw",
            "-nic", "user,model=virtio-net-pci"]
    kvm = os.path.exists("/dev/kvm") and os.access("/dev/kvm", os.W_OK)
    variants = []
    if kvm:
        variants += [
            ["-enable-kvm", "-cpu", "host,-pku,-la57,-avx512f"],
            ["-enable-kvm", "-machine", "q35", "-cpu", "host"],
            ["-enable-kvm", "-cpu", "kvm64,+ssse3,+sse4.1,+sse4.2,+popcnt,+x2apic,+invtsc"],
        ]
    variants.append(["-cpu", "max"])  # plain emulation, slower
    return [base[:1] + v + base[1:] for v in variants]


def run(cmd, out, tsv):
    print("+", " ".join(cmd), flush=True)
    master, slave = pty.openpty()
    p = subprocess.Popen(cmd, cwd=work, stdin=slave, stdout=slave, stderr=slave, close_fds=True)
    os.close(slave)
    t0 = time.time()
    buf = b""
    started = logged_in = booted = False
    login_tries = 0
    pending_pw = None
    saw_end = False
    last_line_t = t0
    crashed_t = None

    def send(s):
        os.write(master, s.encode())

    while time.time() - t0 < timeout:
        r, _, _ = select.select([master], [], [], 1.0)
        if r:
            try:
                data = os.read(master, 4096)
            except OSError:
                break
            if not data:
                break
            buf += data
            while b"\n" in buf:
                raw, buf = buf.split(b"\n", 1)
                line = raw.decode("utf-8", "replace").rstrip("\r")
                now = time.time()
                last_line_t = now
                out.write(line + "\n")
                tsv.write(f"{now:.3f}\t{line}\n")
                if not line.startswith(("@C", "@P")):
                    print(line, flush=True)
                if "### CRADLEX DEMO START" in line:
                    started = True
                if "Startup complete" in line or "demo files missing" in line:
                    booted = True
                if END in line:
                    saw_end = True
                if line.startswith("Shutdown[") and not started:
                    crashed_t = now
            tail = buf.decode("utf-8", "replace")
            # interactive fallback: the demo did not start by itself
            if booted and not started and re.search(r"login:\s*$", tail):
                users = [("root", "root"), ("qnxuser", "qnxuser"), ("root", "")]
                if login_tries < len(users):
                    u, pending_pw = users[login_tries]
                    login_tries += 1
                    out.write(tail + u + "\n")
                    send(u + "\r")
                    buf = b""
            elif pending_pw is not None and re.search(r"[Pp]assword:\s*$", tail):
                send(pending_pw + "\r")
                pending_pw = None
                buf = b""
            elif booted and not started and not logged_in and re.search(r"[#$] $", tail):
                logged_in = True
                send("ls -la /data /data/cradle; ksh /data/cradle/cradle-demo.sh /data/cradle\r")
                buf = b""
        if saw_end:
            time.sleep(2)
            break
        if p.poll() is not None:
            break
        if crashed_t and time.time() - crashed_t > 8:
            print("QNX kernel stopped during boot on this QEMU setup", flush=True)
            break
        quiet = 120 if started else 75
        if time.time() - last_line_t > quiet:
            print(f"no console output for {quiet} s, giving up", flush=True)
            break
    try:
        p.terminate()
        p.wait(5)
    except Exception:
        p.kill()
    os.close(master)
    # mkqnximage starts QEMU in its own process: make sure nothing still holds the disk
    subprocess.run(["pkill", "-f", "qemu-system-x86_64"], check=False)
    time.sleep(2)
    return saw_end, time.time() - t0


with open(log_path, "w") as out, open(log_path + ".tsv", "w") as tsv:
    attempts = []
    if shutil.which("mkqnximage"):
        attempts.append(["mkqnximage", "--run"])
    attempts += qemu_cmds()
    ok = False
    for n, cmd in enumerate(attempts, 1):
        out.write(f"### BOOT ATTEMPT {n}\n")
        ok, took = run(cmd, out, tsv)
        print(f"attempt finished after {took:.0f} s, demo complete: {ok}", flush=True)
        if ok:
            break
sys.exit(0 if ok else 1)
