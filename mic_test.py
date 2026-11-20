import sys

import numpy as np
import sounddevice as sd

dev = int(sys.argv[1]) if len(sys.argv) > 1 else None
info = sd.query_devices(dev, "input")
print("Device:", info["name"])

for sr in (16000, int(info["default_samplerate"])):
    try:
        print(f"\nSpeak now for 5 seconds (sample rate {sr})...")
        rec = sd.rec(5 * sr, samplerate=sr, channels=1, dtype="int16", device=dev)
        sd.wait()
        peak = int(np.abs(rec).max())
        rms = float(np.sqrt(np.mean(rec.astype("float32") ** 2)))
        print(f"peak={peak}  rms={rms:.1f}")
    except Exception as e:
        print("Failed at", sr, "->", e)
