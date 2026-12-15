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


def qemu_cmd():
    """Our own QEMU command line, used if `mkqnximage --run` cannot start."""
    disks = sorted(glob.glob(os.path.join(work, "output", "*.vmdk")) +
                   glob.glob(os.path.join(work, "output", "*.img")) +
                   glob.glob(os.path.join(work, "output", "disk*")))
    if not disks:
        return None
    cmd = ["qemu-system-x86_64", "-smp", "2", "-m", "1024", "-nographic",
           "-serial", "mon:stdio", "-drive", f"file={disks[0]},if=ide",
           "-nic", "user,model=virtio-net-pci"]
    if os.path.exists("/dev/kvm") and os.access("/dev/kvm", os.W_OK):
        cmd[1:1] = ["-enable-kvm", "-cpu", "host"]
    return cmd


def run(cmd, out, tsv):
    print("+", " ".join(cmd), flush=True)
    master, slave = pty.openpty()
    p = subprocess.Popen(cmd, cwd=work, stdin=slave, stdout=slave, stderr=slave, close_fds=True)
    os.close(slave)
    t0 = time.time()
    buf = b""
    started = logged_in = False
    login_tries = 0
    pending_pw = None
    saw_end = False
    last_line_t = t0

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
                if "CRADLEX: starting demo" in line or "### CRADLEX DEMO START" in line:
                    started = True
                if END in line:
                    saw_end = True
            tail = buf.decode("utf-8", "replace")
            # interactive fallback: the demo did not start by itself
            if not started and re.search(r"login:\s*$", tail):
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
            elif not started and not logged_in and re.search(r"[#$] $", tail):
                logged_in = True
                send("/data/cradle/cradle-demo.sh /data/cradle\r")
                buf = b""
        if saw_end:
            time.sleep(2)
            break
        if p.poll() is not None:
            break
        if time.time() - last_line_t > 120:
            print("no console output for 120 s, giving up", flush=True)
            break
    try:
        p.terminate()
        p.wait(5)
    except Exception:
        p.kill()
    os.close(master)
    return saw_end, time.time() - t0


with open(log_path, "w") as out, open(log_path + ".tsv", "w") as tsv:
    attempts = []
    if shutil.which("mkqnximage"):
        attempts.append(["mkqnximage", "--run"])
    own = qemu_cmd()
    if own:
        attempts.append(own)
    ok = False
    for cmd in attempts:
        ok, took = run(cmd, out, tsv)
        print(f"attempt finished after {took:.0f} s, demo complete: {ok}", flush=True)
        if ok:
            break
sys.exit(0 if ok else 1)
