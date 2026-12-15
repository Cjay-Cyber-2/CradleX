#!/usr/bin/env python3
"""CradleX demo video, version 2: narrated, with music and motion design.

Every number in the QNX section comes from the recorded console log of the
real QNX 8.0 run (see render_video.py for how the log is read). The story
figures are cited on screen.

  python3 tools/render_v2.py results/qnx80-x86_64-qemu-demo.log VOICE_DIR MUSIC.wav out.mp4
  python3 tools/render_v2.py LOG VOICE_DIR MUSIC.wav frame.png --still 12.5

VOICE_DIR holds one WAV per narration line (tools/voice/lines.json) and
durations.json, as made by tools/voice/synth.py. MUSIC.wav comes from
tools/music.py.

SPDX-License-Identifier: Apache-2.0
"""
import argparse
import json
import math
import os
import subprocess
import sys
import tempfile
import wave
from multiprocessing import Pool

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import render_video as rv  # noqa: E402
from render_video import (W, H, FPS, MULBERRY, TERRA, TERRA_D, PORCELAIN, LAVENDER,  # noqa: E402
                          OBSIDIAN, ELEV, BORDER, MUTED, OK, WARN, CRIT, INFO, font, svg_image)

LINES = dict(json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "voice", "lines.json"))))
INK = (0x16, 0x12, 0x19)             # near-black stage for the story
SOFT = (0xD8, 0xCC, 0xD6)


# ---------------------------------------------------------------- easing
def clamp(x):
    return 0.0 if x < 0 else 1.0 if x > 1 else x


def eo(x):            # ease-out quart: fast start, long soft landing
    x = clamp(x)
    return 1 - (1 - x) ** 4


def eio(x):           # ease-in-out cubic
    x = clamp(x)
    return 4 * x ** 3 if x < 0.5 else 1 - (-2 * x + 2) ** 3 / 2


def mix(a, b, k):
    k = clamp(k)
    return tuple(int(a[i] + (b[i] - a[i]) * k) for i in range(3))


# ---------------------------------------------------------------- text with motion
def draw_text(img, xy, s, f, col, alpha=1.0, anchor="la", dy=0.0):
    """Text with opacity, drawn on its own layer and composited."""
    if alpha <= 0.004 or not s:
        return
    d = ImageDraw.Draw(img)
    x, y = xy
    bb = [int(math.floor(v)) for v in d.textbbox((x, y + dy), s, font=f, anchor=anchor)]
    pad = 8
    w, h = bb[2] - bb[0] + 2 * pad, bb[3] - bb[1] + 2 * pad
    layer = Image.new("L", (max(w, 1), max(h, 1)), 0)
    ImageDraw.Draw(layer).text((x - bb[0] + pad, y + dy - bb[1] + pad), s, font=f, fill=int(255 * clamp(alpha)), anchor=anchor)
    img.paste(Image.new("RGB", layer.size, col), (bb[0] - pad, bb[1] - pad), layer)


def rise(img, xy, s, f, col, t, start, anchor="la", dist=36, dur=0.8, out_at=None):
    """Fade in while sliding up (and optionally fade out)."""
    k = eo((t - start) / dur)
    a = k
    if out_at is not None:
        a *= 1 - eio((t - out_at) / 0.45)
    draw_text(img, xy, s, f, col, a, anchor, dy=dist * (1 - k))


def words_rise(img, x, y, s, f, col, t, start, anchor_center=True, stagger=0.07, dist=40, out_at=None):
    """Word-by-word reveal, each word rising into place."""
    d = ImageDraw.Draw(img)
    words = s.split(" ")
    space = d.textlength(" ", font=f)
    widths = [d.textlength(w_, font=f) for w_ in words]
    total = sum(widths) + space * (len(words) - 1)
    cx = x - total / 2 if anchor_center else x
    for i, (w_, ww) in enumerate(zip(words, widths)):
        rise(img, (cx, y), w_, f, col, t, start + i * stagger, "ls", dist, 0.75, out_at)
        cx += ww + space


def glow(img, cx, cy, r, col, strength):
    """Soft radial light behind a scene."""
    if strength <= 0:
        return
    small = Image.new("L", (W // 8, H // 8), 0)
    ImageDraw.Draw(small).ellipse(((cx - r) / 8, (cy - r) / 8, (cx + r) / 8, (cy + r) / 8), fill=int(255 * strength))
    small = small.filter(ImageFilter.GaussianBlur(r / 16))
    mask = small.resize((W, H), Image.BILINEAR)
    img.paste(Image.new("RGB", (W, H), col), (0, 0), mask)


def count(v_end, k, fmt="{:,.0f}"):
    return fmt.format(v_end * eo(k))


# ---------------------------------------------------------------- the video
class Video:
    def __init__(self, log, voice_dir):
        self.run = rv.Run(log)
        self.old = rv.Renderer(self.run, self.run.dev)
        self.st = self.old.stats
        self.dur = json.load(open(os.path.join(voice_dir, "durations.json")))
        self.logo = rv.make_logo()
        self.mark = svg_image("cradlex-mark-light.svg", 76)
        self.mark_big = svg_image("cradlex-mark.svg", 300)
        self.final_fade = True
        self.build()

    # timeline: list of segments (name, duration, renderer, payload); narration cues
    def build(self):
        D = self.dur
        segs, cues = [], []
        acc = 0.0

        def seg(name, dur, fn, payload=None, voice=None, lead=0.6):
            nonlocal acc
            segs.append((name, acc, dur, fn, payload))
            if voice:
                cues.append((voice, acc + lead))
            acc += dur

        seg("s1", D["s1"] + 1.9, self.story_number, ("39", 39, "of every 1,000 babies born in Nigeria",
            "die before they are one month old.", "Newborn deaths per 1,000 live births, 2024 · UN IGME / UNICEF"), "s1", 0.9)
        seg("s2", D["s2"] + 1.5, self.story_number, ("6,200", 6200, "newborns lost around the world",
            "every single day.", "Global neonatal deaths, 2024 · UNICEF"), "s2", 0.5)
        seg("s3", D["s3"] + 1.4, self.story_warm, None, "s3", 0.5)
        seg("s4", D["s4"] + 1.6, self.story_power, None, "s4", 0.5)
        seg("s5", D["s5"] + 1.8, self.story_stop, None, "s5", 0.4)
        seg("logo", D["logo"] + 3.0, self.logo_card, None, "logo", 1.4)
        seg("arch", D["arch"] + 1.4, self.arch_card, None, "arch", 0.6)
        # QNX run, one segment per scene, paced by the narration
        run = self.run
        sc = [s for s in run.scenes]
        starts = [s[0] for s in sc] + [run.t1 + 0.6]
        groups = [(0, "d0"), (1, "d1"), (2, "d2"), (3, "d3"), (4, "d4"), (5, "d5"), (6, "d6")]
        for gi, (n, key) in enumerate(groups):
            a = starts[n] - (0.8 if n == 0 else 1.2)
            b = starts[n + 1] - 1.2 if n < 6 else starts[-1]
            span = b - a
            vdur = max(D[key] + 1.5, span / 3.0)
            vdur = min(vdur, span)                 # never slower than real time
            seg("run%d" % n, vdur, self.dash, (n, a, b, key), key, 0.45)
        seg("score", D["score"] + 2.2, self.score_card, None, "score", 0.8)
        seg("c1", D["c1"] + 1.4, self.close_line, ("c1",), "c1", 0.6)
        seg("c2", D["c2"] + 1.2, self.close_line, ("c2",), "c2", 0.4)
        seg("end", D["c3"] + 4.5, self.end_card, None, "c3", 1.6)
        self.segs, self.cues, self.total = segs, cues, acc

    # ------------------------------------------------ frame dispatch with crossfades
    def frame(self, vt):
        XF = 0.55
        segs = self.segs
        for i, (name, st, dur, fn, pl) in enumerate(segs):
            if vt < st + dur or i == len(segs) - 1:
                lt = vt - st
                img = self.render(i, lt)
                nxt = segs[i + 1] if i + 1 < len(segs) else None
                prv = segs[i - 1] if i > 0 else None
                cont = lambda a, b: a[0].startswith("run") and b[0].startswith("run")
                if nxt and lt > dur - XF / 2 and not cont(segs[i], nxt):
                    k = eio((lt - (dur - XF / 2)) / XF)
                    img = Image.blend(img, self.render(i + 1, lt - dur), k)
                elif prv and lt < XF / 2 and not cont(prv, segs[i]):
                    k = eio((lt + XF / 2) / XF)
                    img = Image.blend(self.render(i - 1, prv[2] + lt), img, k)
                if i == 0:
                    img = Image.blend(Image.new("RGB", (W, H), (0, 0, 0)), img, eio(lt / 1.0))
                if i == len(segs) - 1 and self.final_fade:
                    img = Image.blend(Image.new("RGB", (W, H), (0, 0, 0)), img, 1 - eio((lt - (dur - 1.2)) / 1.2))
                return img
        return Image.new("RGB", (W, H))

    def render(self, i, lt):
        name, st, dur, fn, pl = self.segs[i]
        img = Image.new("RGB", (W, H), INK)
        fn(img, lt, dur, pl) if pl is not None else fn(img, lt, dur)
        return img

    # ------------------------------------------------ story
    def footnote(self, img, s, t, start):
        rise(img, (W // 2, 1000), s, font("ui", 26, 500), MUTED, t, start, "ma", 14)

    def story_number(self, img, t, dur, pl):
        big, val, l1, l2, src = pl
        glow(img, W // 2, 420, 520, (0x3A, 0x22, 0x2A), 0.9 * eo(t / 2.0))
        k = (t - 0.3) / 1.6
        txt = count(val, k)
        if eo(k) >= 0.999:
            txt = big
        f = font("brand", 300, 800)
        a = eo((t - 0.3) / 0.9)
        draw_text(img, (W // 2, 470), txt, f, TERRA, a, "ms", dy=60 * (1 - a))
        words_rise(img, W // 2, 610, l1, font("brand", 66, 600), PORCELAIN, t, 1.0)
        words_rise(img, W // 2, 705, l2, font("brand", 66, 600), PORCELAIN, t, 1.6)
        self.footnote(img, src, t, 2.2)

    def story_warm(self, img, t, dur):
        # a slow "breathing" warm light, like a heater glow
        br = 0.55 + 0.25 * math.sin(t * 1.6)
        glow(img, W // 2, 520, 420, (0x6A, 0x36, 0x2C), br * eo(t / 1.2))
        words_rise(img, W // 2, 520, "Born too soon.", font("brand", 150, 800), PORCELAIN, t, 0.3, stagger=0.12, dist=60)
        words_rise(img, W // 2, 660, "Too small to keep themselves warm.", font("brand", 64, 500), SOFT, t, 1.8)

    def story_power(self, img, t, dur):
        words_rise(img, W // 2, 250, "An incubator can hold them.", font("brand", 72, 700), PORCELAIN, t, 0.3)
        # 10 dots, 4 lit
        y = 470
        for i in range(10):
            k = eo((t - 1.8 - 0.09 * i) / 0.6)
            cx = W // 2 - 4.5 * 150 + i * 150
            r = 46 * (0.6 + 0.4 * k)
            col = TERRA if i < 4 else (0x3B, 0x32, 0x40)
            if k > 0:
                d = ImageDraw.Draw(img)
                lit = mix(INK, col, k)
                d.ellipse((cx - r, y - r, cx + r, y + r), fill=lit)
                if i < 4:
                    # small lightning bolt
                    s = r / 46
                    pts = [(cx + 6 * s, y - 26 * s), (cx - 12 * s, y + 4 * s), (cx + 1 * s, y + 4 * s),
                           (cx - 6 * s, y + 26 * s), (cx + 13 * s, y - 6 * s), (cx + 0 * s, y - 6 * s)]
                    d.polygon(pts, fill=mix(lit, INK, 0.75))
        rise(img, (W // 2, 640), "Only 4 in 10", font("brand", 96, 800), TERRA, t, 3.2, "ms", 40)
        words_rise(img, W // 2, 740, "health facilities in sub-Saharan Africa have reliable electricity.",
                   font("brand", 54, 500), PORCELAIN, t, 3.6, stagger=0.05)
        self.footnote(img, "WHO, Electricity in health-care facilities (national surveys 2015–2022)", t, 4.2)

    def story_stop(self, img, t, dur):
        f = font("brand", 76, 700)
        lines = [("When the power fails.", 0.2), ("When a sensor lies.", 1.4), ("When software crashes.", 2.5)]
        for i, (s, st) in enumerate(lines):
            col = SOFT if t < 3.8 else mix(SOFT, MUTED, (t - 3.8) / 0.6)
            words_rise(img, W // 2, 300 + i * 120, s, f, col, t, st, stagger=0.06)
        words_rise(img, W // 2, 760, "Care must not stop.", font("brand", 110, 800), TERRA, t, 3.9, stagger=0.1, dist=50)

    # ------------------------------------------------ logo
    def logo_card(self, img, t, dur):
        d = ImageDraw.Draw(img)
        d.rectangle((0, 0, W, H), fill=PORCELAIN)
        glow(img, W // 2, 470, 560, (0xF3, 0xDF, 0xD2), eo(t / 2.0))
        lg = self.logo
        k = eo((t - 0.2) / 1.4)
        s = 1.25 * (0.92 + 0.08 * k)
        im = lg.resize((int(lg.width * s), int(lg.height * s)), Image.LANCZOS)
        if k < 1:
            a = im.split()[3].point(lambda v: int(v * k))
            im.putalpha(a)
        img.paste(im, ((W - im.width) // 2, int(250 + 30 * (1 - k))), im)
        rise(img, (W // 2, 900), "A real-time safety controller for newborn incubators",
             font("brand", 48, 600), MULBERRY, t, 1.8, "ma", 24)

    # ------------------------------------------------ architecture
    def arch_card(self, img, t, dur):
        d = ImageDraw.Draw(img)
        d.rectangle((0, 0, W, H), fill=OBSIDIAN)
        rise(img, (W // 2, 70), "Built on QNX 8.0", font("ui", 34, 700), TERRA, t, 0.1, "ma", 20)
        rise(img, (W // 2, 120), "Every part is its own protected process.", font("brand", 72, 700), PORCELAIN, t, 0.4, "ma", 30)
        boxes = [
            ("Controller", "keeps the baby warm,\n50 times a second", 140, 1.6),
            ("Heater driver", "the only part that\ntouches the heater", 760, 2.2),
            ("Incubator", "simulated baby and\nincubator, own watchdog", 1380, 2.8),
        ]
        BW, BH, BY = 400, 230, 640
        # guard on top
        gk = eo((t - 4.2) / 0.8)
        gx, gy, gw, gh = 300, 290, W - 600, 190
        # connectors
        for i, (nm, sub, x, st) in enumerate(boxes):
            k = eo((t - st) / 0.8)
            if k <= 0:
                continue
            y = BY + 40 * (1 - k)
            fill = mix(OBSIDIAN, ELEV, k)
            d.rounded_rectangle((x, y, x + BW, y + BH), 24, fill=fill, outline=mix(OBSIDIAN, BORDER, k), width=2)
            draw_text(img, (x + BW // 2, y + 70), nm, font("brand", 52, 700), PORCELAIN, k, "mm")
            for j, ln in enumerate(sub.split("\n")):
                draw_text(img, (x + BW // 2, y + 140 + j * 40), ln, font("ui", 30, 500), SOFT, k, "mm")
            if i < 2:
                ak = eio((t - st - 0.5) / 0.6)
                x0, x1 = x + BW + 14, x + BW + 14 + (220 - 28) * ak
                if ak > 0:
                    d.line((x0, BY + BH // 2, x1, BY + BH // 2), fill=TERRA, width=6)
                    if ak >= 1:
                        d.polygon([(x1 + 4, BY + BH // 2), (x1 - 16, BY + BH // 2 - 13), (x1 - 16, BY + BH // 2 + 13)], fill=TERRA)
        if gk > 0:
            for (nm, sub, x, st) in boxes:
                lk = eio((t - 4.6) / 0.6)
                ys = gy + gh
                d.line((x + BW // 2, ys, x + BW // 2, ys + (BY - ys - 8) * lk), fill=mix(OBSIDIAN, LAVENDER, gk), width=4)
            yy = gy + 30 * (1 - gk)
            d.rounded_rectangle((gx, yy, gx + gw, yy + gh), 28, fill=mix(OBSIDIAN, MULBERRY, gk),
                                outline=mix(OBSIDIAN, LAVENDER, gk), width=3)
            draw_text(img, (W // 2, yy + 70), "Guard", font("brand", 58, 800), PORCELAIN, gk, "mm")
            draw_text(img, (W // 2, yy + 135), "watches every process and restarts it in milliseconds",
                      font("ui", 30, 500), LAVENDER, gk, "mm")
        rise(img, (W // 2, 960), "Fixed priorities · message passing · 4 ms timeouts · shared-memory checkpoint",
             font("ui", 32, 600), MUTED, t, 6.0, "ma", 16)

    # ------------------------------------------------ the recorded QNX run
    def dash(self, img, lt, dur, pl):
        n, a, b, key = pl
        run, st = self.run, self.st
        speed = (b - a) / dur
        t = a + lt * speed
        d = ImageDraw.Draw(img)
        d.rectangle((0, 0, W, H), fill=OBSIDIAN)
        c, p = run.c_at(t), run.p_at(t)
        # header
        img.paste(self.mark, (80, 44), self.mark)
        fb = font("brand", 46, 800)
        draw_text(img, (172, 82), "Cradle", fb, PORCELAIN, 1, "ls")
        draw_text(img, (172 + d.textlength("Cradle", font=fb), 82), "X", fb, TERRA, 1, "ls")
        chip = "LIVE RECORDING · QNX 8.0 · x86_64"
        fc = font("ui", 26, 700)
        cw = d.textlength(chip, font=fc) + 48
        d.rounded_rectangle((W - 80 - cw, 40, W - 80, 92), 26, fill=ELEV, outline=BORDER, width=2)
        d.ellipse((W - 80 - cw + 20, 58, W - 80 - cw + 36, 74), fill=CRIT if int(lt * 2) % 2 == 0 else (0x7A, 0x33, 0x33))
        draw_text(img, (W - 80 - cw / 2 + 10, 66), chip, fc, LAVENDER, 1, "mm")
        sp = f"Playback {speed:.1f}×" if speed > 1.05 else "Real time"
        draw_text(img, (W - 80, 128), sp + f"   ·   incubator clock {rv.hhmm(c.get('t', 0))}", font("mono", 26, 600), MUTED, 1, "ra")
        # scene title + narration as subtitle (resets on each segment)
        title = rv.SCENE_TEXT.get(n, ("", ""))[0]
        if n == 6:
            title = "Controller crash"
        rise(img, (80, 230), title, font("brand", 78, 800), PORCELAIN, lt, 0.05, "ls", 30)
        sub = LINES[key].replace("Cradle X", "CradleX").replace("Q-N-X eight point oh", "QNX 8.0")
        fs = font("ui", 36, 500)
        y = 292
        for i, ln in enumerate(rv.wrap(sub, fs, 1760, d)[:2]):
            rise(img, (80, y), ln, fs, SOFT, lt, 0.35 + 0.12 * i, "la", 16)
            y += 48
        self.chart(img, d, (80, 410, 1190, 880), t, c)
        self.tiles(img, d, t, c, p)
        self.procs(img, d, t)
        self.banner(img, d, t, speed)

    def chart(self, img, d, box, t, c):
        run = self.run
        x0, y0, x1, y1 = box
        d.rounded_rectangle(box, 26, fill=ELEV)
        draw_text(img, (x0 + 32, y0 + 26), "Temperature", font("brand", 34, 700), PORCELAIN)
        lo, hi = 35.9, 37.7
        top, bot = y0 + 120, y1 - 40
        L, R = x0 + 110, x1 - 30
        Y = lambda v: bot - (min(max(v, lo), hi) - lo) / (hi - lo) * (bot - top)
        span = max(run.t1 - run.t0, 1e-6)
        X = lambda tt: L + (R - L) * (tt - run.t0) / span
        d.rectangle((L, Y(37.5), R, Y(36.5)), fill=(0x2C, 0x3D, 0x39))
        for v in (36.0, 36.5, 37.0, 37.5):
            d.line((L, Y(v), R, Y(v)), fill=BORDER, width=1)
            draw_text(img, (L - 16, Y(v)), f"{v:.1f}", font("mono", 26, 500), MUTED, 1, "rm")
        draw_text(img, (R - 10, Y(37.5) + 8), "safe band for the baby", font("ui", 24, 600), OK, 1, "ra")
        C = [cc for cc in run.C if run.t0 <= cc["rt"] <= t][::2]
        P = [pp for pp in run.P if run.t0 <= pp["rt"] <= t]

        def poly(seq, fy, col, w):
            pts = [(X(s["rt"]), fy(s)) for s in seq]
            if len(pts) > 1:
                d.line(pts, fill=col, width=w, joint="curve")
        poly(C, lambda s: Y(s["p"][1]), INFO, 4)
        qi = next((i for i, cc in enumerate(C) if cc["ok"][0] == 0), len(C))
        poly(C[:qi + 1], lambda s: Y(s["p"][0]), WARN, 4)
        poly(C[qi:], lambda s: Y(s["p"][0]), CRIT, 4)
        poly(P, lambda s: Y(s["core"]), PORCELAIN, 7)
        if P:
            xe, ye = X(P[-1]["rt"]), Y(P[-1]["core"])
            d.ellipse((xe - 11, ye - 11, xe + 11, ye + 11), fill=PORCELAIN)
        lx = x0 + 330
        for nm, col in (("Baby", PORCELAIN), ("Probe A", WARN), ("Probe B", INFO)):
            d.line((lx, y0 + 46, lx + 40, y0 + 46), fill=col, width=7)
            draw_text(img, (lx + 52, y0 + 46), nm, font("ui", 28, 600), SOFT, 1, "lm")
            lx += 220

    def tiles(self, img, d, t, c, p):
        X0, X1 = 1240, 1840
        core = p.get("core", 37.0)
        d.rounded_rectangle((X0, 410, X1, 600), 26, fill=ELEV)
        draw_text(img, (X0 + 32, 444), "Baby's core temperature", font("ui", 28, 600), MUTED)
        draw_text(img, (X0 + 32, 570), f"{core:.2f}", font("brand", 108, 800), OK if 36.5 <= core <= 37.5 else WARN, 1, "ls")
        draw_text(img, (X0 + 32 + d.textlength(f"{core:.2f}", font=font("brand", 108, 800)) + 14, 560), "°C",
                  font("brand", 48, 700), MUTED, 1, "ls")
        src = c.get("src", 0)
        name, col = {0: ("Mains", OK), 1: ("Battery", CRIT), 2: ("Generator", WARN)}[src]
        d.rounded_rectangle((X0, 620, X1, 760), 26, fill=ELEV)
        draw_text(img, (X0 + 32, 652), "Power", font("ui", 28, 600), MUTED)
        draw_text(img, (X0 + 32, 735), name, font("brand", 64, 800), col, 1, "ls")
        if src == 1:
            draw_text(img, (X1 - 30, 735), f"~{c.get('bmin', 0):.0f} min left", font("ui", 32, 700), PORCELAIN, 1, "rs")
        else:
            draw_text(img, (X1 - 30, 735), f"battery {c.get('batt', 0):.0f} Wh", font("ui", 30, 600), SOFT, 1, "rs")
        d.rounded_rectangle((X0, 780, X1, 880), 26, fill=ELEV)
        miss = c.get("miss", 0)
        draw_text(img, (X0 + 32, 830), f"{c.get('loops', 0):,} cycles", font("brand", 44, 800), PORCELAIN, 1, "lm")
        draw_text(img, (X1 - 30, 830), f"{miss} missed", font("brand", 44, 800), OK if miss == 0 else CRIT, 1, "rm")

    def procs(self, img, d, t):
        rows = [("cradle-guard", "Guard"), ("cradle-ctl", "Controller"),
                ("cradle-heater", "Heater driver"), ("cradle-plant", "Incubator")]
        x, w, gap = 80, 425, 20
        for key, nm in rows:
            if key in ("cradle-guard", "cradle-plant"):
                pid, label, col, note = self.old.first_pids.get(key), "RUNNING", OK, ""
            else:
                pid, label, col, note = self.old.proc_state(key, t)
            label = {"RUNNING": "Running", "CRASHED": "Crashed", "RESTARTED": "Restarting", "STOPPED": "Stopped"}.get(label, label)
            if note.startswith("back in"):
                rdy = [g["rt"] for g in self.old.proc_events if g["proc"] == key and g["ev"] == "ready" and g["rt"] <= t]
                if rdy and t - rdy[-1] > 6.0:
                    label, col, note = "Running", OK, ""
            d.rounded_rectangle((x, 905, x + w, 1035), 24, fill=ELEV, outline=col if label != "Running" else ELEV, width=3)
            d.ellipse((x + 28, 935, x + 50, 957), fill=col)
            draw_text(img, (x + 64, 946), nm, font("brand", 36, 800), PORCELAIN, 1, "lm")
            st = label if not note.startswith("back in") else note.capitalize()
            draw_text(img, (x + 28, 1000), st, font("ui", 28, 700), col, 1, "lm")
            draw_text(img, (x + w - 22, 1000), f"pid {pid}" if pid else "", font("mono", 22, 500), MUTED, 1, "rm")
            x += w + gap

    def banner(self, img, d, t, speed):
        """A big pill when something important happens, held for a few seconds of run time."""
        run, st = self.run, self.st
        events = []
        for g in self.old.proc_events:
            nm = {"cradle-heater": "Heater driver", "cradle-ctl": "Controller"}.get(g["proc"], g["proc"])
            if g["ev"] == "died":
                events.append((g["rt"], f"{nm} crashed", CRIT))
            if g["ev"] == "ready" and g.get("recover_ms"):
                events.append((g["rt"], f"{nm} back in {g['recover_ms']:.1f} ms", OK))
        q = [cc for cc in run.C if "quarantined" in cc.get("evt", "")]
        if q:
            events.append((q[0]["rt"], "Probe A set aside, care continues", WARN))
        hog = st.get("hog")
        if hog:
            events.append((hog[0], f"CPU flood: {hog[2]} busy threads", WARN))
            events.append((hog[1], f"Flood over: {st.get('hog_miss', 0)} missed deadlines", OK))
        mains = [(a, b_) for a, b_ in zip(run.C, run.C[1:]) if a.get("src") != b_.get("src")]
        for a, b_ in mains:
            nm = {0: "Back on mains", 1: "Power cut: on battery", 2: "Generator on"}[b_.get("src", 0)]
            events.append((b_["rt"], nm, {0: OK, 1: CRIT, 2: WARN}[b_.get("src", 0)]))
        if any(cc.get("res") for cc in run.C):
            r0 = next(cc for cc in run.C if cc.get("res"))
            events.append((r0["rt"] + 0.6, "Resumed from checkpoint", OK))
        cur = [e for e in events if e[0] <= t < e[0] + 2.6 * speed]
        if not cur:
            return
        et, s, col = max(cur)
        vt = (t - et) / speed
        k = eo(vt / 0.35) * (1 - eio((vt - 2.2) / 0.4))
        f = font("brand", 44, 800)
        tw = d.textlength(s, font=f) + 80
        cx, cy = 80 + 1110 / 2, 650
        yy = cy + 20 * (1 - k)
        layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        ld = ImageDraw.Draw(layer)
        ld.rounded_rectangle((cx - tw / 2, yy - 44, cx + tw / 2, yy + 44), 44,
                             fill=(*mix(INK, col, 0.22), int(240 * k)), outline=(*col, int(255 * k)), width=3)
        img.paste(Image.alpha_composite(img.convert("RGBA"), layer).convert("RGB"))
        draw_text(img, (cx, yy), s, f, mix(OBSIDIAN, PORCELAIN, k), 1, "mm")

    # ------------------------------------------------ scorecard
    def score_card(self, img, t, dur):
        st = self.st
        d = ImageDraw.Draw(img)
        d.rectangle((0, 0, W, H), fill=OBSIDIAN)
        rise(img, (W // 2, 150), "What QNX 8.0 measured", font("brand", 80, 800), PORCELAIN, t, 0.1, "ms", 30)
        rise(img, (W // 2, 228), "during the run you just watched", font("ui", 34, 500), MUTED, t, 0.4, "ms", 16)
        cells = [
            (st.get("loops", 0), "{:,.0f}", "control cycles"),
            (st.get("miss", 0), "{:.0f}", "missed deadlines"),
            (st.get("safe_pct", 0), "{:.0f}%", "of the time in the safe band"),
            (st.get("recover_cradle-heater", 0), "{:.1f} ms", "heater driver back"),
            (st.get("recover_cradle-ctl", 0), "{:.1f} ms", "controller back"),
            (st.get("drift_detect_s", 0), "{:.1f} s", "to catch the lying probe"),
        ]
        for i, (v, fmt, lab) in enumerate(cells):
            col, row = i % 3, i // 3
            cx = 360 + col * 600
            cy = 430 + row * 320
            start = 0.8 + 0.35 * i
            k = (t - start) / 1.2
            a = eo((t - start) / 0.6)
            if a <= 0:
                continue
            d.rounded_rectangle((cx - 270, cy - 150 + 30 * (1 - a), cx + 270, cy + 130 + 30 * (1 - a)), 30, fill=mix(OBSIDIAN, ELEV, a))
            val = (fmt.format(v * eo(k)) if v else fmt.format(0))
            draw_text(img, (cx, cy + 10 + 30 * (1 - a)), val, font("brand", 96, 800), TERRA if i not in (1,) else OK, a, "ms")
            draw_text(img, (cx, cy + 80 + 30 * (1 - a)), lab, font("ui", 32, 600), SOFT, a, "ms")
        rise(img, (W // 2, 1020), "Simulated incubator, real QNX processes. Software measurements in an emulator, not clinical results.",
             font("ui", 26, 500), MUTED, t, 3.0, "ms", 10)

    # ------------------------------------------------ close
    def close_line(self, img, t, dur, pl):
        key = pl[0]
        glow(img, W // 2, 560, 600, (0x48, 0x2A, 0x2E), 0.8 * eo(t / 2))
        if key == "c1":
            words_rise(img, W // 2, 470, "Technology like this can help a nurse", font("brand", 72, 700), PORCELAIN, t, 0.3, stagger=0.06)
            words_rise(img, W // 2, 580, "in Kano, in Lagos, in Calabar", font("brand", 72, 700), TERRA, t, 1.6, stagger=0.1)
            words_rise(img, W // 2, 690, "keep a newborn warm through the night.", font("brand", 72, 700), PORCELAIN, t, 3.0, stagger=0.06)
        else:
            words_rise(img, W // 2, 430, "A research prototype today.", font("brand", 64, 600), SOFT, t, 0.2, stagger=0.06)
            words_rise(img, W // 2, 510, "Not a medical device.", font("brand", 64, 600), SOFT, t, 0.9, stagger=0.06)
            words_rise(img, W // 2, 680, "Engineered in Nigeria,", font("brand", 92, 800), PORCELAIN, t, 2.6, stagger=0.08)
            words_rise(img, W // 2, 800, "to protect the next generation.", font("brand", 92, 800), TERRA, t, 3.6, stagger=0.08)

    def end_card(self, img, t, dur):
        d = ImageDraw.Draw(img)
        d.rectangle((0, 0, W, H), fill=PORCELAIN)
        glow(img, W // 2, 420, 560, (0xF3, 0xDF, 0xD2), 1)
        lg = self.logo
        k = eo((t - 0.1) / 1.2)
        s = 1.1 * (0.94 + 0.06 * k)
        im = lg.resize((int(lg.width * s), int(lg.height * s)), Image.LANCZOS)
        im.putalpha(im.split()[3].point(lambda v: int(v * k)))
        img.paste(im, ((W - im.width) // 2, 120), im)
        rise(img, (W // 2, 740), "When power fails, care continues.", font("brand", 70, 800), MULBERRY, t, 1.4, "ms", 26)
        rise(img, (W // 2, 830), "Engineered in Nigeria · Powered by QNX", font("ui", 40, 700), TERRA_D, t, 2.2, "ms", 16)
        rise(img, (W // 2, 920), "github.com/Cjay-Cyber-2/CradleX  ·  open source, Apache-2.0", font("mono", 32, 500),
             (0x5A, 0x48, 0x5E), t, 2.8, "ms", 12)
        rise(img, (W // 2, 990), "Research prototype. Not a medical device.", font("ui", 30, 500), (0x78, 0x66, 0x75), t, 3.0, "ms", 10)


# ---------------------------------------------------------------- audio
def read_wav_48k(path):
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", path, "-f", "f32le", "-ac", "1", "-ar", "48000", "-"],
                         capture_output=True, check=True).stdout
    return np.frombuffer(raw, dtype=np.float32)


def make_audio(video, voice_dir, music_path, out_wav, outro=None, total=None):
    SR = 48000
    total = total or video.total
    n = int((total + 0.5) * SR)
    voice = np.zeros(n, np.float32)
    active = np.zeros(n, np.float32)
    for key, at in video.cues:
        v = read_wav_48k(os.path.join(voice_dir, key + ".wav"))
        v = v / (np.max(np.abs(v)) + 1e-9) * 0.86
        i = int(at * SR)
        m = min(len(v), n - i)
        voice[i:i + m] += v[:m]
        active[max(0, i - int(0.3 * SR)):i + m + int(0.5 * SR)] = 1
    if outro:
        path, at = outro
        raw = subprocess.run(["ffmpeg", "-v", "error", "-i", path, "-vn", "-af", "highpass=f=80,loudnorm=I=-16:TP=-1.5:LRA=9",
                              "-f", "f32le", "-ac", "1", "-ar", str(SR), "-"], capture_output=True, check=True).stdout
        v = np.frombuffer(raw, dtype=np.float32)
        v = v / (np.max(np.abs(v)) + 1e-9) * 0.86
        i = int(at * SR)
        m = min(len(v), n - i)
        ramp = np.minimum(np.arange(m) / (0.4 * SR), 1.0).astype(np.float32)   # no click at the cut
        voice[i:i + m] += v[:m] * ramp
        active[i:i + m] = 1
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", music_path, "-f", "f32le", "-ac", "2", "-ar", str(SR), "-"],
                         capture_output=True, check=True).stdout
    mus = np.frombuffer(raw, dtype=np.float32).reshape(-1, 2)[:n].copy()
    if len(mus) < n:
        mus = np.vstack([mus, np.zeros((n - len(mus), 2), np.float32)])
    # smooth ducking envelope: music sits at -16 dB under the voice, -8 dB otherwise
    k = int(0.35 * SR)
    kern = np.hanning(2 * k + 1).astype(np.float32)
    kern /= kern.sum()
    env = np.convolve(active, kern, mode="same")
    gain = 0.40 - 0.24 * env
    tt = np.arange(n) / SR
    gain *= np.clip((total - tt) / 3.0, 0, 1)        # fade out at the very end
    mus *= gain[:, None]
    out = mus + voice[:, None]
    out /= max(1.0, np.max(np.abs(out)) / 0.95)
    pcm = (out * 32767).astype(np.int16)
    with wave.open(out_wav, "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(pcm.tobytes())


def lower_third(name, role, path):
    """A quiet name caption for the presenter clip (transparent PNG, full frame)."""
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    if name:
        d = ImageDraw.Draw(img)
        fn, fr = font("brand", 54, 800), font("ui", 32, 600)
        w = max(d.textlength(name, font=fn), d.textlength(role, font=fr)) + 90
        d.rounded_rectangle((80, 860, 80 + w, 1010), 26, fill=(0x21, 0x1C, 0x26, 215))
        d.rectangle((80, 884, 88, 986), fill=(*TERRA, 255))
        d.text((118, 878), name, font=fn, fill=(*PORCELAIN, 255))
        d.text((118, 950), role, font=fr, fill=(*LAVENDER, 255))
    img.save(path)


# ---------------------------------------------------------------- render
_V = None


def _init(log, voice_dir, final_fade=True):
    global _V
    _V = Video(log, voice_dir)
    _V.final_fade = final_fade


def _chunk(args):
    i0, i1, path = args
    ff = subprocess.Popen(["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24",
                           "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-", "-c:v", "libx264", "-preset", "medium",
                           "-crf", "18", "-pix_fmt", "yuv420p", path], stdin=subprocess.PIPE)
    for i in range(i0, i1):
        ff.stdin.write(_V.frame(i / FPS).tobytes())
    ff.stdin.close()
    ff.wait()
    return path


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("log")
    ap.add_argument("voice")
    ap.add_argument("music")
    ap.add_argument("out")
    ap.add_argument("--still", type=float, nargs="*")
    ap.add_argument("--jobs", type=int, default=os.cpu_count() or 2)
    ap.add_argument("--outro", help="a clip of the presenter, added after the end card with a crossfade")
    ap.add_argument("--outro-name", default="", help="name for the lower-third caption on the outro clip")
    ap.add_argument("--outro-role", default="Creator of CradleX · Nigeria")
    a = ap.parse_args()
    v = Video(a.log, a.voice)
    print(f"video {v.total:.1f} s", file=sys.stderr)
    for name, st, dur, fn, pl in v.segs:
        print(f"  {st:6.1f}  {dur:5.1f}  {name}", file=sys.stderr)
    if a.still is not None:
        base, ext = os.path.splitext(a.out)
        for s in a.still:
            v.frame(s).save(f"{base}-{s:05.1f}{ext}")
        return
    tmp = tempfile.mkdtemp(prefix="cx2-")
    wav = os.path.join(tmp, "audio.wav")
    XF = 1.0
    if a.outro:
        cdur = float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", a.outro],
                                    capture_output=True, text=True, check=True).stdout.strip())
        total = v.total + cdur - XF
        print(f"outro {cdur:.1f} s, final {total:.1f} s", file=sys.stderr)
        make_audio(v, a.voice, a.music, wav, (a.outro, v.total - XF), total)
    else:
        make_audio(v, a.voice, a.music, wav)
    n = int(v.total * FPS)
    parts = []
    step = math.ceil(n / (a.jobs * 3))
    for k, i0 in enumerate(range(0, n, step)):
        parts.append((i0, min(n, i0 + step), os.path.join(tmp, f"p{k:03d}.mp4")))
    with Pool(a.jobs, initializer=_init, initargs=(a.log, a.voice, not a.outro)) as pool:
        for p in pool.imap(_chunk, parts):
            print("  done", os.path.basename(p), file=sys.stderr)
    lst = os.path.join(tmp, "list.txt")
    with open(lst, "w") as f:
        for _, _, p in parts:
            f.write(f"file '{p}'\n")
    if not a.outro:
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", lst, "-i", wav,
                        "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-shortest", "-movflags", "+faststart", a.out], check=True)
    else:
        main_mp4 = os.path.join(tmp, "main.mp4")
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", lst, "-c", "copy", main_mp4], check=True)
        wh = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height:stream_side_data=rotation",
                             "-of", "json", a.outro], capture_output=True, text=True, check=True).stdout
        info = json.loads(wh)["streams"][0]
        cw, ch = info["width"], info["height"]
        rot = 0
        for sd in info.get("side_data_list", []):
            rot = abs(int(sd.get("rotation", 0)))
        portrait = (ch > cw) != (rot in (90, 270))
        if portrait:   # a portrait phone clip: centred, over a soft blurred copy of itself
            cl = ("[1:v]fps=30,split[a][b];[a]scale=1920:1080:force_original_aspect_ratio=increase,crop=1920:1080,"
                  "boxblur=40:2,eq=brightness=-0.08[bg];[b]scale=-2:1080[fg];[bg][fg]overlay=(W-w)/2:0,settb=AVTB,setsar=1,format=yuv420p[c]")
        else:
            cl = "[1:v]fps=30,scale=1920:1080:force_original_aspect_ratio=increase,crop=1920:1080,settb=AVTB,setsar=1,format=yuv420p[c]"
        lt_png = os.path.join(tmp, "lowerthird.png")
        lower_third(a.outro_name, a.outro_role, lt_png)
        t0 = v.total - XF + 1.6
        t1 = min(t0 + 6.0, total - 2.0)
        fc = (cl + f";[0:v]fps=30,settb=AVTB,setsar=1,format=yuv420p[m];[m][c]xfade=transition=fade:duration={XF}:offset={v.total - XF:.3f}[x];"
              f"[3:v]format=rgba,fade=t=in:st={t0:.3f}:d=0.6:alpha=1,fade=t=out:st={t1:.3f}:d=0.6:alpha=1[lt];"
              f"[x][lt]overlay=0:0:enable='between(t,{t0:.3f},{t1 + 0.7:.3f})',fade=t=out:st={total - 1.4:.3f}:d=1.4,format=yuv420p[v]")
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", main_mp4, "-i", a.outro, "-i", wav,
                        "-loop", "1", "-framerate", "30", "-t", f"{total:.3f}", "-i", lt_png, "-filter_complex", fc,
                        "-map", "[v]", "-map", "2:a", "-c:v", "libx264", "-preset", "medium", "-crf", "18", "-pix_fmt", "yuv420p",
                        "-c:a", "aac", "-b:a", "192k", "-t", f"{total:.3f}", "-movflags", "+faststart", a.out], check=True)
    print("wrote", a.out, file=sys.stderr)


if __name__ == "__main__":
    main()
