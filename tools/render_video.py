#!/usr/bin/env python3
"""Render the CradleX demo video from a recorded QNX console log.

Every number on screen comes from the log: telemetry lines printed by the
CradleX processes on the QNX target (@C controller, @P incubator model,
@G supervisor, @H CPU-flood test) and the demo script's scene lines.

  python3 tools/render_video.py demo-run.log cradlex-demo.mp4
  python3 tools/render_video.py demo-run.log --still 60 frame.png   # one frame

If demo-run.log.tsv exists (host receive time of each line, written by
scripts/ci/boot_and_run.py) scene lines are placed with it; otherwise each
scene line takes the time of the telemetry line printed just before it.

SPDX-License-Identifier: Apache-2.0
"""
import argparse
import io
import json
import math
import os
import subprocess
import sys

from PIL import Image, ImageDraw, ImageFont

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FONTS = os.path.join(ROOT, "media", "fonts")
BRAND = os.path.join(ROOT, "media", "brand")

W, H, FPS = 1920, 1080, 30

# ---- brand palette ------------------------------------------------------
MULBERRY = (0x39, 0x27, 0x3F)
TERRA = (0xD6, 0x89, 0x70)
TERRA_D = (0xB7, 0x6C, 0x56)
PORCELAIN = (0xFB, 0xF1, 0xE7)
LAVENDER = (0xC4, 0xB5, 0xD9)
OBSIDIAN = (0x21, 0x1C, 0x26)
ELEV = (0x33, 0x28, 0x3A)
BORDER = (0x49, 0x3B, 0x50)
MUTED = (0x9A, 0x88, 0x97)          # muted text, lightened for dark backgrounds
OK = (0x4E, 0xA8, 0x8E)
WARN = (0xD6, 0xA0, 0x4B)
CRIT = (0xD9, 0x55, 0x55)
INFO = (0x82, 0x94, 0xCB)

_font_cache = {}


def font(kind, size, weight=400):
    key = (kind, size, weight)
    if key not in _font_cache:
        path = {"ui": "PlusJakartaSans.ttf", "brand": "Manrope.ttf", "mono": "JetBrainsMono.ttf"}[kind]
        f = ImageFont.truetype(os.path.join(FONTS, path), size, layout_engine=ImageFont.Layout.BASIC)
        try:
            f.set_variation_by_axes([weight])
        except Exception:
            pass
        _font_cache[key] = f
    return _font_cache[key]


def svg_image(name, width):
    import cairosvg
    png = cairosvg.svg2png(url=os.path.join(BRAND, name), output_width=width)
    return Image.open(io.BytesIO(png)).convert("RGBA")


# ---- log parsing ----------------------------------------------------------
class Run:
    def __init__(self, path):
        lines = open(path, encoding="utf-8", errors="replace", newline="\n").read().split("\n")
        host = None
        if os.path.exists(path + ".tsv"):
            host = []
            # newline="\n": console lines can hold bare carriage returns
            for l in open(path + ".tsv", encoding="utf-8", errors="replace", newline="\n"):
                a, _, b = l.rstrip("\n").partition("\t")
                try:
                    host.append((float(a), b))
                except ValueError:
                    continue
        self.C, self.P, self.G, self.Hg = [], [], [], []
        self.console = []          # (time, text)
        self.scenes = []           # (time, n, title)
        self.commands = []         # (time, cmd)
        self.dev = False
        started = False
        last_rt = None
        offs = []
        pending = []               # non-telemetry lines waiting for a time (no tsv)
        src = host if host else [(None, l) for l in lines]
        for ht, line in src:
            line = line.rstrip("\r")
            if "DEV SIMULATION" in line:
                self.dev = True
            if "### CRADLEX DEMO START" in line:
                started = True
            if not started:
                continue
            if line.startswith(("@C ", "@P ", "@G ", "@H ")):
                try:
                    d = json.loads(line[3:])
                except ValueError:
                    continue
                rt = float(d.get("rt", 0))
                if ht is not None and line[1] in "CP":
                    offs.append(ht - rt)
                last_rt = rt
                {"C": self.C, "P": self.P, "G": self.G, "H": self.Hg}[line[1]].append(d)
                for pl in pending:
                    self._text(rt, pl)
                pending = []
                if line[1] == "G":
                    pass
                continue
            if ht is None:
                if last_rt is None:
                    pending.append(line)
                else:
                    self._text(last_rt, line)
            else:
                self._text(("HOST", ht), line)
            if "### CRADLEX DEMO END" in line:
                break
        for pl in pending:
            self._text(last_rt or 0.0, pl)
        # map host times to target time
        off = sorted(offs)[len(offs) // 2] if offs else 0.0
        fix = lambda t: (t[1] - off) if isinstance(t, tuple) else t
        self.console = [(fix(t), s) for t, s in self.console]
        self.scenes = [(fix(t), n, s) for t, n, s in self.scenes]
        self.commands = [(fix(t), s) for t, s in self.commands]
        self.end_text = self.console[-1][0] if self.console else 0
        self.t0 = self.scenes[0][0] if self.scenes else (self.C[0]["rt"] if self.C else 0)
        tend = [t for t, s in self.console if "DEMO END" in s]
        self.t1 = tend[0] if tend else (self.C[-1]["rt"] if self.C else self.t0 + 1)
        self.C.sort(key=lambda d: d["rt"])
        self.P.sort(key=lambda d: d["rt"])
        self._index()

    def _text(self, t, line):
        if line.startswith("### SCENE"):
            head, _, title = line.partition(":")
            try:
                n = int(head.split()[-1])
            except ValueError:
                n = len(self.scenes)
            self.scenes.append((t, n, title.strip()))
        elif line.startswith("$ "):
            self.commands.append((t, line[2:]))
        if line.strip():
            self.console.append((t, line))

    def _index(self):
        import bisect
        self._crt = [d["rt"] for d in self.C]
        self._prt = [d["rt"] for d in self.P]
        self._bis = bisect

    def c_at(self, t):
        i = self._bis.bisect_right(self._crt, t) - 1
        return self.C[max(i, 0)] if self.C else {}

    def p_at(self, t):
        i = self._bis.bisect_right(self._prt, t) - 1
        return self.P[max(i, 0)] if self.P else {}

    # ---- derived measurements (all from the log) ----
    def stats(self):
        s = {}
        P = [d for d in self.P if self.t0 <= d["rt"] <= self.t1]
        C = [d for d in self.C if self.t0 <= d["rt"] <= self.t1]
        if P:
            core = [d["core"] for d in P]
            s["core_min"], s["core_max"] = min(core), max(core)
            s["safe_pct"] = 100.0 * sum(36.5 <= c <= 37.5 for c in core) / len(core)
            s["wd_trips"] = sum(1 for a, b in zip(P, P[1:]) if b.get("wd") and not a.get("wd"))
            s["hg_max"] = max(d.get("hg", 0) for d in P)
            s["batt_used"] = P[0]["batt"] - min(d["batt"] for d in P)
            s["sim_minutes"] = (P[-1]["t"] - P[0]["t"]) / 60.0
        if C:
            last = C[-1]
            s["loops"], s["miss"] = last["loops"], last["miss"]
            s["jit_max"] = max(d.get("jitw", d.get("jitl", 0)) for d in C)
            s["exec_max"] = max(d.get("exw", d.get("exec", 0)) for d in C)
            bm = [d["bmin"] for d in C if d.get("src") == 1]
            s["bmin_min"] = min(bm) if bm else None
        for g in self.G:
            if g.get("ev") == "ready" and g.get("recover_ms"):
                s["recover_" + g["proc"]] = g["recover_ms"]
            if g.get("ev") == "restarted":
                s["spawn_" + g["proc"]] = g["spawn_ms"]
                s["pids_" + g["proc"]] = (g["old"], g["new"])
        hs = [h for h in self.Hg if h.get("ev") == "start"]
        he = [h for h in self.Hg if h.get("ev") == "end"]
        if hs:
            a = hs[0]["rt"]
            b = he[0]["rt"] if he else a + hs[0].get("secs", 10)
            s["hog"] = (a, b, hs[0].get("threads"))
            win = [d for d in self.C if a <= d["rt"] <= b + 0.2]
            if win:
                s["hog_jit"] = max(d.get("jitw", 0) for d in win)
                s["hog_miss"] = win[-1]["miss"] - win[0]["miss"]
        # drift detection delay
        cmd = [t for t, c in self.commands if "drift" in c]
        q = [d for d in self.C if "quarantined" in d.get("evt", "")]
        if cmd and q:
            qq = [d for d in q if d["rt"] >= cmd[0] - 0.5]
            if qq:
                s["drift_detect_s"] = qq[0]["rt"] - cmd[0]
                s["drift_detect_min"] = s["drift_detect_s"] * 30 / 60.0
        s["resumed"] = any(d.get("res") for d in C)
        return s


# ---- drawing helpers ----------------------------------------------------------
def rr(d, box, r, fill=None, outline=None, width=1):
    d.rounded_rectangle(box, radius=r, fill=fill, outline=outline, width=width)


def text(d, xy, s, f, fill, anchor="la"):
    d.text(xy, s, font=f, fill=fill, anchor=anchor)


def blend(a, b, k):
    k = max(0.0, min(1.0, k))
    return tuple(int(a[i] + (b[i] - a[i]) * k) for i in range(3))


def ease(x):
    x = max(0.0, min(1.0, x))
    return x * x * (3 - 2 * x)


def wrap(s, f, width, d):
    words, lines, cur = s.split(), [], ""
    for w in words:
        t = (cur + " " + w).strip()
        if d.textlength(t, font=f) <= width:
            cur = t
        else:
            lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    return lines


def hhmm(sec):
    sec = int(sec)
    return f"{sec // 3600:d}h {sec % 3600 // 60:02d}m"


SCENE_TEXT = {
    0: ("Normal care", "QNX 8.0 starts five isolated CradleX processes. The 50 Hz controller keeps the baby's skin at 36.5 °C."),
    1: ("Power cut", "Mains fails. The Battery Guardian caps the heater, sheds the humidifier and predicts how long the battery will last."),
    2: ("Generator online", "The generator takes over, so normal care resumes and the battery recharges. Then mains returns."),
    3: ("Silent sensor failure", "Skin probe A starts drifting. Nothing crashes, it just slowly lies. The Probe Sentinel has to notice."),
    4: ("Heater driver crash", "The heater driver process is killed with SIGSEGV. The supervisor restarts it and the controller reconnects."),
    5: ("CPU flood", "Busy threads take every CPU at a lower priority. QNX's scheduler keeps the controller on time."),
    6: ("Controller crash", "Now the controller itself is killed. Its replacement resumes from a shared-memory checkpoint."),
    7: ("Final state", "Every number on this screen was printed by CradleX on the QNX target and read from the recorded log."),
}


def tracked(d, cx, y, parts, f, tracking):
    """Draw centred text with letter spacing. parts: [(string, colour), ...]"""
    chars = [(ch, col) for s_, col in parts for ch in s_]
    widths = [d.textlength(ch, font=f) for ch, _ in chars]
    total = sum(widths) + tracking * (len(chars) - 1)
    x = cx - total / 2
    for (ch, col), w in zip(chars, widths):
        d.text((x, y), ch, font=f, fill=col)
        x += w + tracking


def make_logo():
    """The CradleX logo (mark, wordmark, slogan) drawn with the brand fonts."""
    img = Image.new("RGBA", (900, 480), (0, 0, 0, 0))
    mk = svg_image("cradlex-mark.svg", 240)
    img.paste(mk, ((900 - mk.width) // 2, 0), mk)
    d = ImageDraw.Draw(img)
    tracked(d, 450, 250, [("Cradle", MULBERRY), ("X", TERRA_D)], font("brand", 118, 700), -4)
    tracked(d, 450, 405, [("EVERY BEGINNING MATTERS.", (0x78, 0x66, 0x75))], font("ui", 26, 600), 8)
    return img


class Renderer:
    def __init__(self, run, dev_label):
        self.run = run
        self.dev_label = dev_label
        self.stats = run.stats()
        self.logo = make_logo()
        self.mark = svg_image("cradlex-mark-light.svg", 64)
        self.mark_big = svg_image("cradlex-mark.svg", 220)
        # process table timeline from @G
        self.proc_events = sorted(run.G, key=lambda g: g["rt"])
        self.first_pids = {}
        for g in self.proc_events:
            if g["proc"] in self.first_pids:
                continue
            if g.get("ev") == "ready" and not g.get("recover_ms"):
                self.first_pids[g["proc"]] = g["pid"]
            elif g.get("ev") == "died":
                self.first_pids[g["proc"]] = g["pid"]
            elif g.get("ev") == "restarted":
                self.first_pids[g["proc"]] = g["old"]
        c0 = run.C[0] if run.C else {}
        import re
        for _, s_ in run.console:
            m = re.match(r"\[guard\] started (\S+) pid (\d+)", s_)
            if m and m.group(1) not in self.first_pids:
                self.first_pids[m.group(1)] = int(m.group(2))
            m = re.match(r"\[guard\] pid (\d+) supervising", s_)
            if m:
                self.first_pids["cradle-guard"] = int(m.group(1))
        self.first_pids.setdefault("cradle-ctl", c0.get("pid"))
        self.first_pids.setdefault("cradle-heater", c0.get("hpid"))

    # ---------- title cards ----------
    def card_story(self, img, t, dur):
        d = ImageDraw.Draw(img)
        d.rectangle((0, 0, W, H), fill=PORCELAIN)
        lines = [
            (0.0, "In Nigeria, when the power goes out,"),
            (0.0, "most of us know what happens next: we wait for the generator."),
            (3.2, "A premature baby can't make its own warmth."),
            (3.2, "In an incubator, waiting can have consequences."),
        ]
        y = 380
        for i, (at, s) in enumerate(lines):
            a = ease((t - at) / 0.8)
            if a <= 0:
                y += 70 if i % 2 else 64
                continue
            col = blend(PORCELAIN, MULBERRY if i < 2 else TERRA_D, a)
            text(d, (W // 2, y + (1 - a) * 12), s, font("brand", 52 if i % 2 == 0 else 44, 600 if i % 2 == 0 else 500), col, "ma")
            y += 70 if i % 2 else 64
            if i == 1:
                y += 60
        a = ease((t - 6.3) / 0.8)
        if a > 0:
            text(d, (W // 2, 820), "A narrative illustration, not an account of a specific patient.",
                 font("ui", 22, 400), blend(PORCELAIN, (0x78, 0x66, 0x75), a), "ma")

    def card_logo(self, img, t, dur):
        d = ImageDraw.Draw(img)
        d.rectangle((0, 0, W, H), fill=PORCELAIN)
        a = ease(t / 0.9)
        lg = self.logo.copy()
        if a < 1:
            alpha = lg.getchannel("A").point(lambda v: int(v * a))
            lg.putalpha(alpha)
        img.paste(lg, ((W - lg.width) // 2, 150), lg)
        b = ease((t - 1.0) / 0.8)
        if b > 0:
            text(d, (W // 2, 690), "When power fails, care continues.", font("brand", 46, 600), blend(PORCELAIN, MULBERRY, b), "ma")
        c = ease((t - 1.8) / 0.8)
        if c > 0:
            text(d, (W // 2, 780), "A real-time safety controller for a newborn incubator, running on QNX 8.0",
                 font("ui", 28, 500), blend(PORCELAIN, (0x5a, 0x48, 0x5e), c), "ma")
            text(d, (W // 2, 830), "Research prototype · simulated incubator and baby · not a medical device",
                 font("ui", 24, 400), blend(PORCELAIN, (0x78, 0x66, 0x75), c), "ma")

    def card_arch(self, img, t, dur):
        d = ImageDraw.Draw(img)
        d.rectangle((0, 0, W, H), fill=OBSIDIAN)
        img.paste(self.mark, (80, 60), self.mark)
        text(d, (160, 70), "How CradleX uses QNX", font("brand", 44, 700), PORCELAIN)
        text(d, (160, 126), "Separate processes, each isolated by the QNX microkernel. A crash in one cannot corrupt another.",
             font("ui", 24, 400), MUTED)
        BW, BH = 540, 200
        xs = [90, 690, 1290]
        gx, gy = 690, 210
        by = 560
        boxes = [
            ("cradle-guard", "Supervisor · priority 45", "posix_spawn, waitpid, pulses; restarts a crashed process and times it", gx, gy, LAVENDER),
            ("cradle-plant", "Simulated incubator + baby", "Resource manager: /dev/cradle/hw, /dev/cradle/fault, /dev/cradle/status", xs[0], by, TERRA),
            ("cradle-heater", "Heater driver", "Message-passing server; only it may set heater power", xs[1], by, TERRA),
            ("cradle-ctl", "50 Hz controller · priority 40", "Timer pulses, MsgSend with a 4 ms TimerTimeout, shared-memory checkpoint", xs[2], by, TERRA),
        ]
        # links first, under the boxes
        a = ease((t - 1.6) / 0.8)
        if a > 0:
            col = blend(OBSIDIAN, BORDER, a)
            bus = 470
            d.line((gx + BW // 2, gy + BH, gx + BW // 2, bus), fill=col, width=3)
            d.line((xs[0] + BW // 2, bus, xs[2] + BW // 2, bus), fill=col, width=3)
            for x in xs:
                d.line((x + BW // 2, bus, x + BW // 2, by), fill=col, width=3)
            text(d, (gx + BW // 2 + 16, gy + BH + 18), "spawns, watches, restarts", font("ui", 20, 500), blend(OBSIDIAN, MUTED, a))
            # data path under the boxes: ctl -> heater -> plant, and ctl reads sensors from plant
            tc = blend(OBSIDIAN, TERRA, a)
            lc = blend(OBSIDIAN, PORCELAIN, a)

            def arrow(x0, x1, y, label):
                d.line((x0, y, x1, y), fill=tc, width=3)
                s_ = -1 if x1 < x0 else 1
                d.polygon([(x1, y), (x1 - 14 * s_, y - 8), (x1 - 14 * s_, y + 8)], fill=tc)
                text(d, ((x0 + x1) / 2, y + 12), label, font("mono", 20, 600), lc, "ma")
            arrow(xs[2] + 40, xs[1] + BW - 40, by + BH + 40, "MsgSend: heater watts")
            arrow(xs[1] + 40, xs[0] + BW - 40, by + BH + 40, "devctl: apply watts")
            y2 = by + BH + 110
            d.line((xs[2] + BW // 2, by + BH, xs[2] + BW // 2, y2), fill=tc, width=3)
            d.line((xs[0] + BW // 2, y2, xs[2] + BW // 2, y2), fill=tc, width=3)
            d.line((xs[0] + BW // 2, y2, xs[0] + BW // 2, by + BH + 6), fill=tc, width=3)
            d.polygon([(xs[0] + BW // 2, by + BH + 2), (xs[0] + BW // 2 - 8, by + BH + 16), (xs[0] + BW // 2 + 8, by + BH + 16)], fill=tc)
            text(d, (W // 2, y2 + 12), "devctl: read the probes, every 20 ms", font("mono", 20, 600), lc, "ma")
        k = 0
        for name, sub1, sub2, x, y, col in boxes:
            a = ease((t - 0.3 - k * 0.3) / 0.6)
            k += 1
            if a <= 0:
                continue
            rr(d, (x, y, x + BW, y + BH), 14, fill=blend(OBSIDIAN, ELEV, a), outline=blend(OBSIDIAN, col, a), width=2)
            text(d, (x + 28, y + 22), name, font("mono", 32, 700), blend(OBSIDIAN, PORCELAIN, a))
            text(d, (x + 28, y + 74), sub1, font("ui", 24, 600), blend(OBSIDIAN, col, a))
            f2 = font("ui", 20, 400)
            for i, ln in enumerate(wrap(sub2, f2, BW - 56, d)[:2]):
                text(d, (x + 28, y + 116 + i * 28), ln, f2, blend(OBSIDIAN, MUTED, a))
        a = ease((t - 3.2) / 0.8)
        if a > 0:
            text(d, (W // 2, 975), "If heater commands stop for 300 ms, a hardware-style watchdog in the incubator turns the heater off.",
                 font("ui", 24, 500), blend(OBSIDIAN, PORCELAIN, a), "ma")
            text(d, (W // 2, 1018), "The AI Probe Sentinel can only remove a lying probe from the vote. It never sets the heater.",
                 font("ui", 24, 500), blend(OBSIDIAN, LAVENDER, a), "ma")

    # ---------- the live dashboard ----------
    def dashboard(self, img, t):
        run, st = self.run, self.stats
        d = ImageDraw.Draw(img)
        d.rectangle((0, 0, W, H), fill=OBSIDIAN)
        c = run.c_at(t)
        p = run.p_at(t)

        # header
        img.paste(self.mark, (40, 22), self.mark)
        text(d, (118, 26), "Cradle", font("brand", 40, 700), PORCELAIN)
        xw = 118 + d.textlength("Cradle", font=font("brand", 40, 700))
        text(d, (xw, 26), "X", font("brand", 40, 700), TERRA)
        text(d, (120, 74), "NEONATAL RESILIENCE SYSTEM", font("ui", 15, 600), MUTED)
        badge = "DEV SIMULATION · LINUX · NOT QNX" if self.dev_label else "RECORDED ON QNX 8.0 · x86_64 · QEMU"
        bw = d.textlength(badge, font=font("ui", 17, 700)) + 36
        rr(d, (430, 34, 430 + bw, 74), 20, fill=ELEV, outline=CRIT if self.dev_label else BORDER)
        text(d, (430 + bw / 2, 54), badge, font("ui", 17, 700), CRIT if self.dev_label else LAVENDER, "mm")
        text(d, (430 + bw + 24, 54), "SIMULATED INCUBATOR · RESEARCH PROTOTYPE", font("ui", 15, 600), MUTED, "lm")
        # clocks
        text(d, (1880, 24), f"incubator time  {hhmm(c.get('t', 0))}", font("mono", 22, 600), PORCELAIN, "ra")
        text(d, (1880, 58), f"real time  {t - run.t0:6.1f} s   ·   x30", font("mono", 18, 500), MUTED, "ra")

        # scene caption
        sc = [s for s in run.scenes if s[0] <= t]
        n, title = (sc[-1][1], sc[-1][2]) if sc else (0, "")
        st_t = sc[-1][0] if sc else run.t0
        head, body = SCENE_TEXT.get(n, (title, ""))
        a = ease((t - st_t) / 0.5)
        rr(d, (40, 112, 1130, 248), 14, fill=ELEV)
        d.rectangle((40, 112, 48, 248), fill=TERRA)
        text(d, (72, 126), f"SCENE {n}" if n else "SCENE 0", font("ui", 16, 700), blend(ELEV, TERRA, a))
        text(d, (72, 148), head, font("brand", 36, 700), blend(ELEV, PORCELAIN, a))
        ly = 194
        for ln in wrap(body, font("ui", 20, 400), 1030, d)[:2]:
            text(d, (72, ly), ln, font("ui", 20, 400), blend(ELEV, (0xD8, 0xCC, 0xD6), a))
            ly += 25

        # vitals tiles
        tiles = [
            ("Baby core", f"{p.get('core', 0):.2f}", "°C", "true value from the model",
             OK if 36.5 <= p.get("core", 37) <= 37.5 else WARN),
            ("Skin (fused)", f"{c.get('fused', 0):.2f}", "°C", "what the controller trusts", PORCELAIN),
            ("Heater", f"{c.get('happ', 0):.0f}", "W", "applied power", TERRA if not p.get("wd") else CRIT),
            ("Humidity", f"{c.get('rh', 0):.0f}", "%", "shed on battery" if c.get("src") == 1 else "air humidity", LAVENDER),
        ]
        x = 40
        for name, val, unit, sub, col in tiles:
            rr(d, (x, 264, x + 262, 392), 14, fill=ELEV)
            text(d, (x + 22, 276), name.upper(), font("ui", 15, 700), MUTED)
            text(d, (x + 22, 298), val, font("brand", 50, 700), col)
            vw = d.textlength(val, font=font("brand", 50, 700))
            text(d, (x + 30 + vw, 318), unit, font("ui", 22, 600), MUTED)
            text(d, (x + 22, 362), sub, font("ui", 15, 400), MUTED)
            x += 276

        self.chart_temp(d, (40, 412, 1130, 760), t)
        self.chart_power(d, (40, 776, 1130, 960), t, c)
        self.right_panels(img, d, t, c, p)
        self.timeline(d, (40, 978, 1880, 1056), t)

    def _x(self, box, tt):
        run = self.run
        span = max(run.t1 - run.t0, 1e-6)
        return box[0] + 70 + (box[2] - box[0] - 90) * (tt - run.t0) / span

    def chart_temp(self, d, box, t):
        run = self.run
        rr(d, box, 14, fill=ELEV)
        x0, y0, x1, y1 = box
        text(d, (x0 + 22, y0 + 14), "SKIN PROBES AND BABY CORE TEMPERATURE", font("ui", 15, 700), MUTED)
        lo, hi = 35.9, 37.7
        top, bot = y0 + 50, y1 - 34
        Y = lambda v: bot - (min(max(v, lo), hi) - lo) / (hi - lo) * (bot - top)
        # safe band
        d.rectangle((x0 + 70, Y(37.5), x1 - 20, Y(36.5)), fill=(0x2E, 0x3A, 0x38))
        text(d, (x1 - 26, Y(37.5) + 4), "core 36.5–37.5 °C", font("ui", 14, 600), OK, "ra")
        for v in (36.0, 36.5, 37.0, 37.5):
            d.line((x0 + 70, Y(v), x1 - 20, Y(v)), fill=BORDER, width=1)
            text(d, (x0 + 60, Y(v)), f"{v:.1f}", font("mono", 15, 500), MUTED, "rm")
        # power-source shading along the bottom
        C = [cc for cc in run.C if run.t0 <= cc["rt"] <= t]
        P = [pp for pp in run.P if run.t0 <= pp["rt"] <= t]
        def poly(seq, fx, fy, col, w):
            pts = [(self._x(box, s["rt"]), fy(s)) for s in seq]
            if len(pts) > 1:
                d.line(pts, fill=col, width=w, joint="curve")
        poly(C, None, lambda s: Y(s["p"][1]), INFO, 2)
        qi = next((i for i, cc in enumerate(C) if cc["ok"][0] == 0), len(C))
        poly(C[:qi + 1], None, lambda s: Y(s["p"][0]), WARN, 2)
        poly(C[qi:], None, lambda s: Y(s["p"][0]), CRIT, 2)
        if qi < len(C):
            xq = self._x(box, C[qi]["rt"])
            d.line((xq, top, xq, bot), fill=CRIT, width=1)
            text(d, (xq + 6, top + 4), "probe A quarantined", font("ui", 14, 700), CRIT)
        poly(P, None, lambda s: Y(s["core"]), PORCELAIN, 4)
        # legend
        lx = x0 + 420
        for name, col in (("baby core (true)", PORCELAIN), ("probe A", WARN), ("probe B", INFO)):
            d.line((lx, y0 + 24, lx + 26, y0 + 24), fill=col, width=4)
            text(d, (lx + 34, y0 + 24), name, font("ui", 15, 500), MUTED, "lm")
            lx += 190
        # now marker
        xn = self._x(box, min(t, run.t1))
        d.line((xn, top, xn, bot), fill=BORDER, width=1)
        # incubator-time axis
        for frac in (0, 0.25, 0.5, 0.75, 1.0):
            tt = run.t0 + frac * (run.t1 - run.t0)
            cc = run.c_at(tt)
            text(d, (self._x(box, tt), bot + 8), hhmm(cc.get("t", 0)), font("mono", 13, 500), MUTED, "ma")

    def chart_power(self, d, box, t, c):
        run = self.run
        rr(d, box, 14, fill=ELEV)
        x0, y0, x1, y1 = box
        text(d, (x0 + 22, y0 + 14), "POWER SOURCE · HEATER · BATTERY", font("ui", 15, 700), MUTED)
        top, bot = y0 + 46, y1 - 18
        C = [cc for cc in run.C if run.t0 <= cc["rt"] <= t]
        cols = {0: (0x3A, 0x4E, 0x48), 1: (0x5A, 0x3A, 0x3A), 2: (0x55, 0x48, 0x30)}
        for a, b in zip(C, C[1:]):
            d.rectangle((self._x(box, a["rt"]), bot - 16, self._x(box, b["rt"]) + 1, bot), fill=cols.get(a.get("src", 0)))
        Yh = lambda w: bot - 22 - min(w, 200) / 200 * (bot - top - 26)
        pts = [(self._x(box, s["rt"]), Yh(s["happ"])) for s in C]
        if len(pts) > 1:
            d.line(pts, fill=TERRA, width=3)
        Yb = lambda wh: bot - 22 - wh / 260 * (bot - top - 26)
        pts = [(self._x(box, s["rt"]), Yb(s["batt"])) for s in C]
        if len(pts) > 1:
            d.line(pts, fill=LAVENDER, width=3)
        src = {0: ("MAINS", OK), 1: ("BATTERY", CRIT), 2: ("GENERATOR", WARN)}[c.get("src", 0)]
        text(d, (x1 - 24, y0 + 14), src[0], font("ui", 18, 800), src[1], "ra")
        lx = x0 + 420
        for name, col in (("heater W", TERRA), ("battery Wh", LAVENDER)):
            d.line((lx, y0 + 24, lx + 26, y0 + 24), fill=col, width=4)
            text(d, (lx + 34, y0 + 24), name, font("ui", 15, 500), MUTED, "lm")
            lx += 170
        if c.get("src") == 1:
            text(d, (x1 - 24, y0 + 40), f"battery {c.get('batt', 0):.0f} Wh · about {c.get('bmin', 0):.0f} min left at this load",
                 font("ui", 16, 600), PORCELAIN, "ra")

    def proc_state(self, name, t):
        """(pid, label, colour, note) for one process at time t, from @G."""
        pid = self.first_pids.get(name)
        label, col, note = "RUNNING", OK, ""
        for g in self.proc_events:
            if g["proc"] != name:
                continue
            if g["rt"] > t:
                break
            age = t - g["rt"]
            if g["ev"] == "died":
                label, col, note = "CRASHED", CRIT, f"signal {g.get('sig')}"
            elif g["ev"] == "restarted":
                pid = g["new"]
                label, col = "RESTARTED", WARN
                note = f"pid {g['old']} → {g['new']} in {g['spawn_ms']:.1f} ms"
            elif g["ev"] == "ready":
                pid = g["pid"]
                if g.get("recover_ms"):
                    label, col = "RUNNING", OK
                    note = f"back in {g['recover_ms']:.1f} ms" if age < 25 else ""
            elif g["ev"] == "gave_up":
                label, col, note = "STOPPED", CRIT, "restart limit"
        return pid, label, col, note

    def right_panels(self, img, d, t, c, p):
        run, st = self.run, self.stats
        X0, X1 = 1150, 1880
        # processes
        rr(d, (X0, 112, X1, 392), 14, fill=ELEV)
        text(d, (X0 + 22, 126), "QNX PROCESSES  ·  LIVE FROM cradle-guard", font("ui", 15, 700), MUTED)
        rows = [("cradle-guard", "45", "supervisor"), ("cradle-ctl", "40", "50 Hz controller"),
                ("cradle-plant", "35", "incubator model"), ("cradle-heater", "msg", "heater driver")]
        y = 160
        for name, prio, role in rows:
            if name in ("cradle-guard", "cradle-plant"):
                pid, label, col, note = self.first_pids.get(name), "RUNNING", OK, ""
            else:
                pid, label, col, note = self.proc_state(name, t)
            # pulse the dot briefly after a state change
            d.ellipse((X0 + 24, y + 9, X0 + 40, y + 25), fill=col)
            text(d, (X0 + 54, y + 4), name, font("mono", 22, 700), PORCELAIN)
            text(d, (X0 + 54, y + 34), role + (f" · prio {prio}" if prio.isdigit() else " · runs at caller's prio"),
                 font("ui", 15, 400), MUTED)
            text(d, (X0 + 400, y + 4), f"pid {pid}" if pid else "", font("mono", 20, 500), (0xD8, 0xCC, 0xD6))
            text(d, (X1 - 24, y + 4), label, font("ui", 17, 800), col, "ra")
            if note:
                text(d, (X1 - 24, y + 34), note, font("mono", 15, 500), col, "ra")
            y += 57
        # real-time + sentinel
        rr(d, (X0, 412, X1, 600), 14, fill=ELEV)
        text(d, (X0 + 22, 426), "REAL-TIME LOOP  ·  MEASURED ON TARGET", font("ui", 15, 700), MUTED)
        items = [("cycles", f"{c.get('loops', 0):,}"), ("missed deadlines", f"{c.get('miss', 0)}"),
                 ("worst jitter", f"{c.get('jit', 0):.0f} µs"), ("worst cycle", f"{c.get('exec', 0):.0f} µs")]
        x = X0 + 22
        for k, v in items:
            text(d, (x, 456), v, font("brand", 34, 700), OK if not (k == "missed deadlines" and v != "0") else CRIT)
            text(d, (x, 500), k, font("ui", 15, 500), MUTED)
            x += 178
        hog = st.get("hog")
        if hog and hog[0] <= t <= hog[1] + 0.5:
            rr(d, (X0 + 22, 534, X1 - 22, 584), 10, fill=(0x4A, 0x3A, 0x2A))
            text(d, (X0 + 40, 559), f"CPU FLOOD: {hog[2]} busy threads at priority 15 on every CPU",
                 font("ui", 17, 700), WARN, "lm")
        else:
            link = "heater link up" if c.get("link") else "heater link DOWN"
            text(d, (X0 + 22, 548), f"{link} · heater reconnects {c.get('recon', 0)} · controller pid {c.get('pid')}"
                 + (" (resumed from checkpoint)" if c.get("res") else ""), font("ui", 16, 500),
                 OK if c.get("link") else CRIT)
        # sentinel
        rr(d, (X0, 620, X1, 760), 14, fill=ELEV)
        text(d, (X0 + 22, 634), "PROBE SENTINEL  ·  SMALL NEURAL NET ON THE TARGET", font("ui", 15, 700), MUTED)
        names = ["skin A", "skin B", "air"]
        cls = ["healthy", "drifting", "stuck", "spiking"]
        x = X0 + 22
        for i in range(3):
            ok = c.get("ok", [1, 1, 1])[i]
            cl = cls[c.get("cls", [0, 0, 0])[i]] if c.get("cls") else "healthy"
            col = OK if ok else CRIT
            rr(d, (x, 666, x + 220, 744), 12, outline=col, width=2)
            text(d, (x + 16, 676), names[i], font("ui", 17, 700), PORCELAIN)
            text(d, (x + 16, 702), ("TRUSTED" if ok else "QUARANTINED"), font("ui", 15, 800), col)
            text(d, (x + 204, 678), f"p(fault) {c.get('pf', [0, 0, 0])[i]:.2f}", font("mono", 14, 500), MUTED, "ra")
            text(d, (x + 204, 722), cl if ok else cl, font("ui", 14, 500), MUTED, "ra")
            x += 234
        # console
        rr(d, (X0, 776, X1, 960), 14, fill=(0x17, 0x13, 0x1B), outline=BORDER)
        text(d, (X0 + 22, 788), "QNX CONSOLE  ·  REAL OUTPUT FROM THE TARGET", font("ui", 14, 700), MUTED)
        lines = [s for tt, s in run.console if tt <= t and not s.startswith("### ")][-6:]
        y = 816
        for s in lines:
            col = TERRA if s.startswith("$ ") else (WARN if "EVENT" in s or "DIED" in s or "WATCHDOG" in s else (0xD8, 0xCC, 0xD6))
            s = s if len(s) <= 64 else s[:63] + "…"
            text(d, (X0 + 22, y), s, font("mono", 16, 500), col)
            y += 23

    def timeline(self, d, box, t):
        run = self.run
        x0, y0, x1, y1 = box
        rr(d, box, 14, fill=ELEV)
        text(d, (x0 + 22, y0 + 12), "INCIDENT TIMELINE", font("ui", 14, 700), MUTED)
        span = max(run.t1 - run.t0, 1e-6)
        X = lambda tt: x0 + 210 + (x1 - x0 - 290) * (tt - run.t0) / span
        d.line((X(run.t0), y0 + 40, X(run.t1), y0 + 40), fill=BORDER, width=2)
        d.line((X(run.t0), y0 + 40, X(min(t, run.t1)), y0 + 40), fill=TERRA, width=4)
        for tt, n, title in run.scenes:
            if n == 0:
                continue
            col = TERRA if tt <= t else BORDER
            d.ellipse((X(tt) - 7, y0 + 33, X(tt) + 7, y0 + 47), fill=col)
            short = SCENE_TEXT.get(n, (title, ""))[0]
            text(d, (X(tt), y0 + 54), short, font("ui", 13, 600), PORCELAIN if tt <= t else MUTED, "ma")

    # ---------- scorecard ----------
    def card_score(self, img, t, dur):
        st = self.stats
        d = ImageDraw.Draw(img)
        d.rectangle((0, 0, W, H), fill=OBSIDIAN)
        img.paste(self.mark, (80, 60), self.mark)
        text(d, (160, 66), "Resilience scorecard", font("brand", 46, 700), PORCELAIN)
        src = "Development simulation on Linux (placeholder)" if self.dev_label else "Measured on QNX 8.0 (x86_64, QEMU) during the run you just watched"
        text(d, (160, 126), src, font("ui", 24, 500), CRIT if self.dev_label else MUTED)

        def f(v, fmt, none="n/a"):
            return none if v is None else fmt.format(v)
        rows = [
            ("Baby core temperature in 36.5–37.5 °C", f(st.get("safe_pct"), "{:.1f} % of the time"),
             f"range {st.get('core_min', 0):.2f} to {st.get('core_max', 0):.2f} °C over {st.get('sim_minutes', 0):.0f} incubator minutes"),
            ("Control cycles / missed 20 ms deadlines", f"{st.get('loops', 0):,} / {st.get('miss', 0)}",
             f"worst jitter {st.get('jit_max', 0):.0f} µs · worst cycle time {st.get('exec_max', 0):.0f} µs"),
            ("During the CPU flood", f"{st.get('hog_miss', 'n/a')} missed deadlines",
             f"worst jitter {st.get('hog_jit', 0):.0f} µs with every CPU busy at lower priority"),
            ("Heater driver crash → back in service", f(st.get("recover_cradle-heater"), "{:.1f} ms"),
             "pid {} → {}".format(*st.get("pids_cradle-heater", ("?", "?")))),
            ("Controller crash → back in service", f(st.get("recover_cradle-ctl"), "{:.1f} ms"),
             ("resumed from checkpoint, quarantine kept" if st.get("resumed") else "") +
             " · pid {} → {}".format(*st.get("pids_cradle-ctl", ("?", "?")))),
            ("Longest pause in heater commands", f(st.get("hg_max"), "{:.0f} ms"),
             f"watchdog limit 300 ms · watchdog trips {st.get('wd_trips', 0)}"),
            ("Drifting probe caught", f(st.get("drift_detect_s"), "{:.1f} s after onset"),
             f(st.get("drift_detect_min"), "{:.1f} incubator minutes") + " · quarantined, care continued on probe B + twin"),
        ]
        y = 200
        for i, (k, v, sub) in enumerate(rows):
            a = ease((t - 0.25 * i) / 0.5)
            if a <= 0:
                continue
            rr(d, (80, y, 1840, y + 100), 12, fill=blend(OBSIDIAN, ELEV, a))
            text(d, (110, y + 20), k, font("ui", 26, 600), blend(OBSIDIAN, PORCELAIN, a))
            text(d, (110, y + 60), sub, font("ui", 19, 400), blend(OBSIDIAN, MUTED, a))
            text(d, (1810, y + 50), v, font("brand", 38, 700), blend(OBSIDIAN, TERRA, a), "rm")
            y += 112
        a = ease((t - 2.5) / 0.6)
        if a > 0:
            text(d, (W // 2, 1010), "Simulated incubator, real QNX processes. These are software measurements in an emulator, not clinical results.",
                 font("ui", 20, 500), blend(OBSIDIAN, MUTED, a), "ma")

    def card_close(self, img, t, dur):
        d = ImageDraw.Draw(img)
        d.rectangle((0, 0, W, H), fill=PORCELAIN)
        img.paste(self.logo, ((W - self.logo.width) // 2, 130), self.logo)
        text(d, (W // 2, 660), "When power fails, care continues.", font("brand", 46, 600), MULBERRY, "ma")
        text(d, (W // 2, 760), "Engineered in Nigeria · Powered by QNX", font("ui", 30, 600), TERRA_D, "ma")
        text(d, (W // 2, 830), "github.com/Cjay-Cyber-2/CradleX  ·  open source, Apache-2.0", font("mono", 24, 500), (0x5a, 0x48, 0x5e), "ma")
        text(d, (W // 2, 900), "Research prototype. Not a medical device.", font("ui", 22, 400), (0x78, 0x66, 0x75), "ma")


def fade(img, k, color=(0, 0, 0)):
    if k >= 1:
        return img
    return Image.blend(Image.new("RGB", img.size, color), img, max(0.0, k))


def build_plan(r):
    run = r.run
    span = run.t1 - run.t0
    plan = [
        ("story", 8.0, r.card_story),
        ("logo", 6.0, r.card_logo),
        ("arch", 9.0, r.card_arch),
        ("run", span + 2.0, None),
        ("score", 11.0, r.card_score),
        ("close", 6.0, r.card_close),
    ]
    return plan


def frame_at(r, plan, vt):
    acc = 0.0
    for name, dur, fn in plan:
        if vt < acc + dur:
            lt = vt - acc
            img = Image.new("RGB", (W, H), OBSIDIAN)
            if name == "run":
                r.dashboard(img, r.run.t0 - 1.0 + lt)
            else:
                fn(img, lt, dur)
            k = min(lt / 0.4, (dur - lt) / 0.4, 1.0)
            return fade(img, k)
        acc += dur
    return Image.new("RGB", (W, H), (0, 0, 0))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("log")
    ap.add_argument("out")
    ap.add_argument("--still", type=float, help="render one frame at this video time (s) to OUT as PNG")
    args = ap.parse_args()
    run = Run(args.log)
    r = Renderer(run, run.dev)
    plan = build_plan(r)
    total = sum(p[1] for p in plan)
    print(f"run {run.t1 - run.t0:.1f} s, video {total:.1f} s, scenes {len(run.scenes)}, "
          f"C {len(run.C)} P {len(run.P)} G {len(run.G)}", file=sys.stderr)
    print(json.dumps(r.stats, default=str, indent=1), file=sys.stderr)
    if args.still is not None:
        frame_at(r, plan, args.still).save(args.out)
        return
    ff = subprocess.Popen(["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24",
                           "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-", "-c:v", "libx264", "-preset", "medium",
                           "-crf", "18", "-pix_fmt", "yuv420p", "-movflags", "+faststart", args.out],
                          stdin=subprocess.PIPE)
    n = int(total * FPS)
    for i in range(n):
        ff.stdin.write(frame_at(r, plan, i / FPS).tobytes())
        if i % (FPS * 10) == 0:
            print(f"  {i / FPS:5.0f} / {total:.0f} s", file=sys.stderr)
    ff.stdin.close()
    ff.wait()


if __name__ == "__main__":
    main()
