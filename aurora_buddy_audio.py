"""Opt-in, offline playback of the ten reviewed Cinder voice clips."""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
import time
import wave

# Only locally installed, reviewed PCM files. No user-supplied file or alias.
LIBRARY = Path(__file__).resolve().parent / "assets" / "little_buddy"
DIGESTS = {
    "hey": "ae01896ba57fa66e3a7c9e5225f964e9c5b7b56a4b0e2110f479558cdec51bb1",
    "look": "459763f190898f6e452ed9011ad09cd1aa86a18bf4bc23e3d01c9fc659b22674",
    "here": "b27d7c13ea695bad0ef32c13e27db7c77cef87a660c8f4d821c8aa4364b8aa84",
    "got_it": "d2372c2abcc4aecda43be95e034f4d90a4107290a07573122ef1a5978dbfc141",
    "hmm": "e698e39d4472ee1dfbd89e3c3b83e049eb396dd274b9707feb81ada19ce4a0e8",
    "one_sec": "f0d67397085e56d9ffa5b132c15066e2eccef804a1e76b87e706ca0ba717932e",
    "oops": "c9e96be6ded290bb73fd9053bb093bd34f9ab966f1459619a1b3f4050573b587",
    "nice": "7904f5c919e06dc0a7fab2ce5882755e3836b0eb9288422ac3f492196a50e9ef",
    "done": "2bf571d2e7d7a55d96996d8a92e77b58c42099e12c81ad05f6981561a437c598",
    "your_turn": "1f4fb9327f83cd03dac404c4fbf042bf3ad0dfc8dfdb4ba075c2b5f5ba3a67dd",
}


def clip(name):
    """Reject missing, substituted or redirected clips without a system beep."""
    if type(name) is not str or name not in DIGESTS:
        raise ValueError("Unknown voice emote.")
    path = LIBRARY / (name + ".wav")
    if path.resolve() != path or not path.is_file() or path.stat().st_size > 128000:
        raise ValueError("Missing voice clip.")
    if hashlib.sha256(path.read_bytes()).hexdigest() != DIGESTS[name]:
        raise ValueError("Unrecognized voice clip.")
    with wave.open(str(path), "rb") as source:
        return path, source.getnframes() / source.getframerate()


class WindowsVoice:
    """The standalone or panel process owns this one async PlaySound channel."""
    @staticmethod
    def start(path):
        if os.name != "nt":
            raise OSError("This sound output needs Windows.")
        import winsound
        winsound.PlaySound(str(path), winsound.SND_FILENAME | winsound.SND_ASYNC |
                           winsound.SND_NODEFAULT | winsound.SND_NOSTOP)

    @staticmethod
    def stop():
        import winsound
        winsound.PlaySound(None, 0)


class Voice:
    """Never queue voice audio. Only a fresh, audible event starts the channel."""
    def __init__(self, *, clock=time.monotonic, backend=WindowsVoice):
        self.clock, self.backend = clock, backend
        self.enabled = False
        self.until = self.ready = 0.

    def enable(self, value):
        if type(value) is not bool:
            raise ValueError("Choose sound on or off.")
        self.enabled = value
        if not value:
            self.stop()

    def stop(self):
        playing = self.clock() < self.until
        self.until = 0.
        if playing:
            try:
                self.backend.stop()
            except (OSError, RuntimeError):
                self.enabled = False

    def play(self, name):
        if not name:
            return "Text only"
        if not self.enabled:
            return "Muted"
        if self.clock() < self.ready:
            return "Skipped busy voice"
        try:
            path, duration = clip(name)
            self.backend.start(path)
        except (OSError, RuntimeError, ValueError, ImportError, wave.Error, EOFError):
            return "Voice unavailable · captions on"
        start = self.clock()
        self.until = start + duration + .08
        self.ready = max(self.until, start + 1.25)
        return "Voice requested"
