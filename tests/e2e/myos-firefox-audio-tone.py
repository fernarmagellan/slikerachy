#!/usr/bin/env python3
"""Write only a deterministic non-musical single-frequency transport fixture."""
import math
import struct
import sys
import wave

RATE = 48000
FREQUENCY = 617
FRAMES = RATE * 2
FADE = RATE // 100


def generate(path):
    values = []
    for n in range(FRAMES):
        envelope = min(1.0, n / FADE, (FRAMES - 1 - n) / FADE)
        values.append(round(6500 * envelope * math.sin(math.tau * FREQUENCY * n / RATE)))
    with open(path, "xb") as handle, wave.open(handle, "wb") as wav:
        wav.setparams((1, 2, RATE, FRAMES, "NONE", "not compressed"))
        wav.writeframes(struct.pack(f"<{FRAMES}h", *values))


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("usage: myos-firefox-audio-tone.py NEW_TEST_WAV")
    generate(sys.argv[1])
