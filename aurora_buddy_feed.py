"""Bounded read-only cue projection and exclusive local display ownership."""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
import stat
import time

from aurora_avatar_markup import CueMailbox, WINDOW
from aurora_buddy_speech import read_object, SpeechMailbox

ROOT = Path(__file__).resolve().parent
STATE = ROOT / "aurora_control_panel_state.json"
# At most 16 replies of 8192 astral characters escaped by the pretty JSON writer.
MAX_PREFIX = 1700000


def read_feed(path=STATE, *, wall=time.time):
    """Read only the two opening objects of the atomic Aurora state export.

    Reject older formats. Never fall back to loading the rest of a Chat snapshot.
    """
    if path.is_symlink() or not stat.S_ISREG(path.stat().st_mode) or path.resolve() != path:
        raise ValueError("Choose the local Aurora state export.")
    with path.open("rb") as handle:
        if not 0 <= wall() - os.fstat(handle.fileno()).st_mtime < WINDOW:
            raise ValueError("No fresh Aurora export. Start Aurora separately or use local preview.")
        if handle.readline(5).rstrip(b"\r\n") != b"{":
            raise ValueError("Unsupported Aurora state header.")
        data = {}
        remaining = MAX_PREFIX
        for key, mailbox in (("buddy_cues", SpeechMailbox), ("visual_cues", CueMailbox)):
            opening = handle.readline(64)
            if opening.rstrip(b"\r\n") != f'  "{key}": {{'.encode("ascii"):
                raise ValueError("This Aurora export has no compatible Little Buddy feed.")
            obj = bytearray(b"{")
            while remaining > 0:
                line = handle.readline(remaining)
                remaining -= len(line)
                if line.rstrip(b"\r\n") == b"  },":
                    break
                if not line or not line.startswith(b"    "):
                    raise ValueError("Incomplete Aurora cue section.")
                obj.extend(line)
            else:
                raise ValueError("Oversized Aurora cue section.")
            obj.extend(b"}")
            value = read_object(obj.decode("utf8"), limit=MAX_PREFIX)
            mailbox.validate(value)
            data[key] = value
        return data


class DisplayLease:
    """One Buddy controller, one visual listener and one projection per installation."""
    def __init__(self, surface):
        files = {"buddy": __file__, "visual": "aurora_avatar_markup.py",
                 "projection": "aurora_avatar_markup_view.py"}
        if surface not in files:
            raise ValueError("Unknown display surface.")
        self._release = None
        self._surface = surface
        self._file = ROOT / files[surface]

    def acquire(self):
        if self._release is not None:
            return
        busy = f"Another window owns the {self._surface} controls. Close or disarm it first."
        if os.name == "nt":
            import ctypes
            from ctypes import wintypes
            api = ctypes.WinDLL("kernel32", use_last_error=True)
            api.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
            api.CreateMutexW.restype = wintypes.HANDLE
            api.CloseHandle.argtypes = [wintypes.HANDLE]
            api.CloseHandle.restype = wintypes.BOOL
            scope = hashlib.sha256(os.fsencode(os.path.normcase(str(ROOT)))).hexdigest()[:24]
            ctypes.set_last_error(0)
            handle = api.CreateMutexW(None, False, f"Local\\Aurora-{scope}-{self._surface}")
            error = ctypes.get_last_error()
            if not handle:
                raise ctypes.WinError(error)
            if error == 183:  # ERROR_ALREADY_EXISTS
                api.CloseHandle(handle)
                raise ValueError(busy)
            self._release = lambda: api.CloseHandle(handle)
        else:
            import fcntl
            stream = self._file.open("rb")
            try:
                fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as exc:
                stream.close()
                raise ValueError(busy) from exc
            self._release = stream.close

    def close(self):
        release, self._release = self._release, None
        if release:
            release()
