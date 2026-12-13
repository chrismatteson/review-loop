#!/usr/bin/env python3
"""Fake text-to-speech tool: `peaky_voice.py OUT.wav TEXT` writes a sharp-peaked "voice" as a WAV.

A 110 Hz buzz at amplitude 0.1 with one 0.9 spike per pitch period: its peak is about 19 dB above its
loudness, like a hard-edged synthetic voice. A peak that far above the loudness cannot reach -16 LUFS
under a -1.5 dBTP ceiling by gain alone, which is what the demo build's level setting has to cope with.
The length follows the text, about 65 ms a character, so every line is long enough to measure.
"""

import array
import math
import sys
import wave

RATE = 48000
PITCH_HZ = 110
BUZZ = 0.1
SPIKE = 0.9
SECONDS_PER_CHARACTER = 0.065


def main() -> int:
    out, text = sys.argv[1], " ".join(sys.argv[2:])
    samples = int(RATE * max(2.0, len(text) * SECONDS_PER_CHARACTER))
    period = RATE // PITCH_HZ
    data = array.array("h")
    for n in range(samples):
        value = BUZZ * math.sin(2 * math.pi * PITCH_HZ * n / RATE)
        if n % period == 0:
            value += SPIKE
        data.append(int(max(-1.0, min(1.0, value)) * 32767))
    with wave.open(out, "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(RATE)
        handle.writeframes(data.tobytes())
    return 0


if __name__ == "__main__":
    sys.exit(main())
