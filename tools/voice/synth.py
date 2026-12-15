"""Synthesise the CradleX narration with Kokoro (open-weight TTS, Apache-2.0).
Usage: python synth.py lines.json model.onnx voices.bin outdir voice [voice...]"""
import json, sys, os
import numpy as np, soundfile as sf
from kokoro_onnx import Kokoro

lines = json.load(open(sys.argv[1]))
k = Kokoro(sys.argv[2], sys.argv[3])
out = sys.argv[4]
for voice in sys.argv[5:]:
    d = os.path.join(out, voice)
    os.makedirs(d, exist_ok=True)
    meta = {}
    for key, text in lines:
        samples, sr = k.create(text, voice=voice, speed=0.92, lang="en-us")
        samples = np.asarray(samples, dtype=np.float32)
        sf.write(os.path.join(d, key + ".wav"), samples, sr)
        meta[key] = round(len(samples) / sr, 3)
        print(voice, key, meta[key], flush=True)
    json.dump(meta, open(os.path.join(d, "durations.json"), "w"), indent=1)
