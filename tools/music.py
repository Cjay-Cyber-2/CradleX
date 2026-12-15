"""Original ambient score for the CradleX video, synthesised from scratch
(no samples, no third-party audio).  python music.py out.wav seconds"""
import sys, numpy as np, wave

SR = 44100
dur = float(sys.argv[2])
N = int(dur * SR)
rng = np.random.default_rng(7)
t = np.arange(N) / SR
L = np.zeros(N); R = np.zeros(N)

def hz(m):
    return 440.0 * 2 ** ((m - 69) / 12)

BPM = 72.0
beat = 60.0 / BPM
bar = 4 * beat
# D major, warm and hopeful: D  Bm  G  A  /  D  F#m  G  A
prog = [(50, [62, 66, 69, 74]), (47, [62, 66, 71, 74]), (43, [62, 67, 71, 74]), (45, [61, 64, 69, 73]),
        (50, [62, 66, 69, 74]), (42, [61, 66, 69, 73]), (43, [62, 67, 71, 74]), (45, [61, 64, 69, 76])]
chord_len = 2 * bar

def add(sig, start, pan=0.0, gain=1.0):
    i0 = int(start * SR)
    if i0 >= N:
        return
    n = min(len(sig), N - i0)
    L[i0:i0 + n] += sig[:n] * gain * np.sqrt(0.5 * (1 - pan))
    R[i0:i0 + n] += sig[:n] * gain * np.sqrt(0.5 * (1 + pan))

def pad_note(f, length):
    n = int(length * SR)
    tt = np.arange(n) / SR
    s = np.zeros(n)
    for det in (-0.08, 0.0, 0.07):
        ff = f * 2 ** (det / 12)
        s += np.sin(2 * np.pi * ff * tt) + 0.25 * np.sin(2 * np.pi * 2 * ff * tt) + 0.08 * np.sin(2 * np.pi * 3 * ff * tt)
    att = np.minimum(tt / 1.6, 1.0)
    rel = np.minimum((length - tt) / 1.8, 1.0).clip(0)
    trem = 1 + 0.08 * np.sin(2 * np.pi * 0.21 * tt + rng.random() * 6)
    return s * att * rel * trem / 3

def pluck(f, length=3.2):
    n = int(length * SR)
    tt = np.arange(n) / SR
    s = (np.sin(2 * np.pi * f * tt) * np.exp(-tt * 1.6) +
         0.35 * np.sin(2 * np.pi * 2 * f * tt) * np.exp(-tt * 3.0) +
         0.12 * np.sin(2 * np.pi * 3 * f * tt) * np.exp(-tt * 5.0) +
         0.05 * np.sin(2 * np.pi * 4.01 * f * tt) * np.exp(-tt * 8.0))
    att = np.minimum(tt / 0.006, 1.0)
    return s * att

c = 0
pos = 0.0
while pos < dur:
    root, notes = prog[c % len(prog)]
    for m in notes[:3]:
        add(pad_note(hz(m - 12), chord_len + 1.5), pos, pan=rng.uniform(-0.5, 0.5), gain=0.16)
    add(pad_note(hz(root - 12), chord_len + 1.5), pos, gain=0.22)
    # sparse arpeggio, eighth notes, gently varied
    pattern = [0, 2, 1, 3, 2, 1, 3, 2]
    for b in range(16):
        if rng.random() < (0.55 if b % 2 else 0.85):
            m = notes[pattern[b % 8]] + (12 if rng.random() < 0.18 else 0)
            add(pluck(hz(m)), pos + b * beat / 2 + rng.uniform(0, 0.012),
                pan=rng.uniform(-0.6, 0.6), gain=0.10 * rng.uniform(0.6, 1.0))
    pos += chord_len
    c += 1

# reverb: stereo exponential noise impulse via FFT convolution
def reverb(x, seed):
    r = np.random.default_rng(seed)
    n = int(2.8 * SR)
    ir = r.standard_normal(n) * np.exp(-np.arange(n) / SR * 2.4)
    ir[:int(0.02 * SR)] = 0
    m = len(x) + n
    size = 1 << (m - 1).bit_length()
    y = np.fft.irfft(np.fft.rfft(x, size) * np.fft.rfft(ir, size), size)[:len(x)]
    return y / np.sqrt(np.sum(ir ** 2))

wl, wr = reverb(L, 1), reverb(R, 2)
L = 0.62 * L + 0.55 * wl
R = 0.62 * R + 0.55 * wr
# gentle low-pass (one pole) for warmth
def lowpass(x, fc=5200.0):
    X = np.fft.rfft(x)
    f = np.fft.rfftfreq(len(x), 1 / SR)
    return np.fft.irfft(X / np.sqrt(1 + (f / fc) ** 2), len(x))
L, R = lowpass(L), lowpass(R)
st = np.stack([L, R], 1)
st /= np.max(np.abs(st)) + 1e-9
st *= 0.89
fade_in = np.minimum(t / 2.5, 1)[:, None]
st *= fade_in
pcm = (st * 32767).astype(np.int16)
with wave.open(sys.argv[1], "wb") as w:
    w.setnchannels(2); w.setsampwidth(2); w.setframerate(SR)
    w.writeframes(pcm.tobytes())
print("wrote", sys.argv[1], dur, "s")
