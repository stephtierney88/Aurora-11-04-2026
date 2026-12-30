"""Encode and independently inspect a bounded Little Buddy window recording."""

from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
import shutil
import subprocess
import time
import wave

import numpy as np
import psutil

from aurora_buddy_audio import clip
from aurora_buddy_card import (
    COUNT,
    FOLLOW,
    FPS,
    HEIGHT,
    HIDE,
    RETIRE,
    SECONDS,
    SHOW,
    SPEECH,
    WIDTH,
    progress,
    target_y,
)

RATE = 48000
FRAME_BYTES = WIDTH * HEIGHT * 3


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def samples(name):
    """Use the existing digest-checked mono emote, without opening an audio device."""
    path, _ = clip(name)
    with wave.open(str(path), "rb") as source:
        require(
            (source.getframerate(), source.getnchannels(), source.getsampwidth()) == (RATE, 1, 2),
            "Unexpected voice format.",
        )
        return np.frombuffer(source.readframes(source.getnframes()), dtype="<i2")


class VoiceTrack:
    """A local Voice backend. Only actual starts in this take enter the file."""

    def __init__(self, enabled, clock=time.monotonic):
        self.enabled, self.clock = enabled, clock
        self.origin = None
        self.played = []
        self.pcm = np.zeros(RATE * SECONDS, dtype="<i2")
        self.end = 0

    def start(self, path):
        if self.origin is None or not self.enabled or len(self.played) >= len(SPEECH):
            raise ValueError("Unexpected audio event.")
        now = self.clock() - self.origin
        frame, name = SPEECH[len(self.played)]
        require(
            path == clip(name)[0] and abs(now - frame / FPS) <= 0.20, "The speech event missed its cue."
        )
        data = samples(name)
        pos = round(now * RATE)
        require(self.end <= pos and pos + len(data) <= len(self.pcm), "Voice clips overlap.")
        self.end = pos + len(data)
        self.pcm[pos : self.end] = data
        self.played.append((name, round(now, 4)))

    def stop(self):
        if self.origin is not None and self.end:
            pos = max(0, round((self.clock() - self.origin) * RATE))
            if pos < self.end:
                self.pcm[pos : self.end] = 0
                self.end = pos

    def save(self, path):
        require(self.enabled and len(self.played) == len(SPEECH), "Missing speech event.")
        with path.open("xb") as stream, wave.open(stream, "wb") as sound:
            sound.setparams((1, 2, RATE, 0, "NONE", "uncompressed"))
            sound.writeframes(self.pcm.tobytes())


def verify_audio(pcm):
    """Compare decoded AAC to the reviewed originals, including lag, silence and clipping."""
    require(RATE * SECONDS <= len(pcm) < RATE * SECONDS + 1024, "Wrong audio duration.")
    audio = pcm.astype(np.float64) / 32768
    peak = float(np.max(np.abs(audio)))
    require(0.01 < peak < 0.999, "Silent or clipped audio.")
    result = []
    quiet = np.ones(len(audio), dtype=bool)
    for frame, name in SPEECH:
        ref = samples(name).astype(np.float64) / 32768
        at = round(frame * RATE / FPS)
        pad = RATE // 4
        window = audio[at - pad : at + len(ref) + pad]
        size = 1 << (len(window) + len(ref) - 2).bit_length()
        # Correlation via convolution with the time-reversed original.
        corr = np.fft.irfft(np.fft.rfft(window, size) * np.fft.rfft(ref[::-1], size), size)
        lag = int(np.argmax(corr[len(ref) - 1 : len(window)])) - pad
        start = at + lag
        heard = audio[start : start + len(ref)]
        strength = float(np.dot(heard, ref)) / max(1e-12, np.linalg.norm(heard) * np.linalg.norm(ref))
        require(strength >= 0.95 and abs(lag) <= RATE * 0.20, "Missed, changed or late " + name + " clip.")
        quiet[start - 1024 : start + len(ref) + 1024] = False
        result.append(
            dict(clip=name, offset_ms=round(1000 * lag / RATE, 2), correlation=round(strength, 5))
        )
    quiet_peak = float(np.max(np.abs(audio[quiet])))
    require(quiet_peak < 0.003, "Unexpected audio between voice cues.")
    return dict(clips=result, peak_dbfs=round(20 * math.log10(peak), 2), quiet_peak=round(quiet_peak, 6))


def inspect_frame(rgb, index):
    """Check the actual saved pixels independently of delivery receipts and Tk state."""
    if rgb.shape != (HEIGHT, WIDTH, 3):
        raise ValueError("Unexpected frame size.")

    def check(ok, reason):
        require(ok, f"Frame {index} · {reason}")

    r, g, b = rgb[496, 45:916].T
    line = np.flatnonzero((r < 170) & (g > 165) & (b > 130)) + 45
    check(line.size and abs(int(line[-1]) + 1 - progress(index)) <= 2, "progress marker stalled")
    # The blue face and the white label must survive the entire recording.
    r, g, b = rgb[172:388, 692].T
    blue = np.flatnonzero((r < 82) & (g > 65) & (g < 158) & (b > 163)) + 172
    check(73 <= blue.size <= 86, "Review missing")
    y = int(round(float(np.median(blue))))
    check(abs(y - target_y(index)) <= 2, "wrong button position")
    check(np.all(rgb[y - 16 : y + 17, 735:854] > 195, axis=2).sum() > 180, "label obscured")
    check(np.all(rgb[261:296, 360:483] > 137, axis=2).sum() > 135, "Preview missing")

    r, g, b = np.moveaxis(rgb[165:392, 500:675], 2, 0)
    dy, dx = np.where((r > 200) & (g > 144) & (b < 155))
    if SHOW <= index < RETIRE:
        check(len(dx) > 230 and dx.max() - dx.min() > 70, "missing arrow")
        check(abs(float(np.median(dy)) + 165 - y) <= 3, "arrow lost the moving button")
        check(628 <= dx.max() + 500 <= 659, "arrow crossed the target or fell short")
    else:
        check(len(dx) == 0, "unexpected arrow")

    active = SHOW <= index < HIDE
    for x in (666, 876):
        for h in (y - 50, y + 50):
            r, g, b = np.moveaxis(rgb[h - 9 : h + 10, x - 9 : x + 10], 2, 0)
            count = int(((r < 150) & (g > 160) & (b > 200)).sum())
            check(count > 20 if active else count == 0, "unexpected corner state")

    r, g, b = np.moveaxis(rgb[161:396, 45:296], 2, 0)
    _, gold = np.where((r > 196) & (g > 105) & (g < 237) & (b < 145))
    check(len(gold) > 85 if active else len(gold) == 0, "unexpected Cinder state")
    return int(line[-1]), y, round(float(np.mean(gold)), 2) if active else None


def verify_video(source, *, external=False):
    """Read every decoded frame, including the unmarked lead-in and two-second tail."""
    markers, positions, centers = [], [], []
    max_error = 0.0
    baseline = None
    if external:
        from aurora_buddy_overlay_scene import check_marker

    with source.open("rb") as stream:
        for i in range(COUNT):
            buf = stream.read(FRAME_BYTES)
            require(len(buf) == FRAME_BYTES, "Truncated frame stream.")
            image = np.frombuffer(buf, dtype=np.uint8).reshape(HEIGHT, WIDTH, 3)
            marker, y, owl = inspect_frame(image, i)
            if external:
                check_marker(image, i)
            elif i == RETIRE:
                r, g, b = np.moveaxis(image[272:284, 548:616], 2, 0)
                require(((r>200)&(g<112)&(b<110)).sum()<120,
                        "Unexpected external arrow. Use --verify-overlay for a marker check.")
            markers.append(marker)
            positions.append(y)
            if owl is not None:
                centers.append(owl)
            if i == 0:
                baseline = image[160:398, 42:918].astype(np.int16)
            if i >= HIDE:
                delta = np.abs(image[160:398, 42:918].astype(np.int16) - baseline)
                max_error = max(max_error, float(np.mean(delta)))
                require(max_error < 2.0, "The stage did not return to its unmarked state.")
        require(not stream.read(1), "Unexpected trailing frames.")
    require(all(b > a for a, b in zip(markers, markers[1:])), "Repeated or reordered frame.")
    require(max(centers) - min(centers) > 83, "Owl did not move.")
    require(max(positions) - min(positions) >= 84, "Button did not move.")
    result = dict(
        decoded_frames=COUNT,
        clock_markers=len(set(markers)),
        button_frames=len(positions),
        guided_frames=RETIRE - SHOW,
        following_frames=RETIRE - FOLLOW,
        owl_frames=len(centers),
        owl_travel_px=round(max(centers) - min(centers), 1),
        target_travel_px=max(positions) - min(positions),
        corners_only_frames=HIDE - RETIRE,
        clean_tail_frames=COUNT - HIDE,
        tail_mean_error_max=round(max_error, 4),
    )
    if external:
        result["external_marker_frames"] = result.pop("corners_only_frames")
    return result


class LocalMedia:
    """Run only the local file encoder, probe and decoder with fixed command arguments."""

    def __init__(self, work):
        self.work = work
        self.jobs = []
        self.tools = {name: shutil.which(name) for name in ("ffmpeg", "ffprobe")}
        require(all(self.tools.values()), "Install FFmpeg and ffprobe on PATH.")
        require(
            shutil.disk_usage(work).free >= 2 * FRAME_BYTES * COUNT + 64_000_000,
            "Insufficient temporary space to record and decode the test.",
        )

    def run(self, *args, probe=False):
        name = "ffprobe" if probe else "ffmpeg"
        flags = [] if probe else ["-nostdin", "-n", "-xerror"]
        with subprocess.Popen(
            [self.tools[name], "-v", "error", *flags, *map(str, args)],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        ) as child:
            try:
                self.jobs.append(
                    dict(tool=name, pid=child.pid, created=psutil.Process(child.pid).create_time())
                )
                out, err = child.communicate(timeout=45)
                if child.returncode or err:
                    raise RuntimeError(name + " could not process the local rehearsal.")
                return out
            finally:
                if child.poll() is None:
                    child.kill()
                    child.wait(timeout=5)

    def encode(self, raw, track):
        require(raw.stat().st_size == COUNT * FRAME_BYTES, "Incomplete recording.")
        path = self.work / "take.mp4"
        audio = ["-an"]
        if track.enabled:
            speech = self.work / "track.wav"
            track.save(speech)
            audio = [
                "-protocol_whitelist",
                "file",
                "-f",
                "wav",
                "-i",
                speech,
                "-map",
                "0:v:0",
                "-map",
                "1:a:0",
                "-c:a",
                "aac",
                "-b:a",
                "160k",
            ]
        self.run(
            "-protocol_whitelist",
            "file",
            "-f",
            "rawvideo",
            "-pixel_format",
            "rgb24",
            "-video_size",
            f"{WIDTH}x{HEIGHT}",
            "-framerate",
            FPS,
            "-i",
            raw,
            *audio,
            "-map_metadata",
            "-1",
            "-c:v",
            "libx264",
            "-preset",
            "fast",
            "-threads",
            3,
            "-crf",
            14,
            "-pix_fmt",
            "yuv420p",
            "-movflags",
            "+faststart",
            path,
        )
        return path

    def verify(self, path, *, voice, correction=False, external=False):
        """Require exactly the requested layout and inspect the saved audio and video."""
        require(not (correction and voice), "Offline correction rehearsals are silent.")
        require(not (external and (correction or voice)), "The separate marker check is a silent mode.")
        require(0 < path.stat().st_size < 32_000_000, "Unexpected movie size.")
        args = ["-protocol_whitelist", "file", "-f", "mov", "-i", path]
        meta = json.loads(
            self.run(
                "-show_entries",
                "stream=codec_name,codec_type,width,height,duration,nb_frames,avg_frame_rate,channels,sample_rate",
                "-of",
                "json",
                *args,
                probe=True,
            )
        )
        streams = meta.get("streams")
        require(
            isinstance(streams, list)
            and len(streams) == 1 + int(voice)
            and all(isinstance(s, dict) for s in streams),
            "Unexpected number of tracks.",
        )
        video = streams[0]
        require(
            video.get("codec_name") == "h264"
            and video.get("codec_type") == "video"
            and (video.get("width"), video.get("height")) == (WIDTH, HEIGHT)
            and int(video.get("nb_frames", 0)) == COUNT
            and video.get("avg_frame_rate") == f"{FPS}/1"
            and float(video.get("duration", 0)) == SECONDS,
            "Unexpected video stream.",
        )
        decode = self.work / "decoded.rgb"
        audio = []
        if voice:
            sound = streams[1]
            require(
                sound.get("codec_name") == "aac"
                and sound.get("codec_type") == "audio"
                and int(sound.get("sample_rate", 0)) == RATE
                and sound.get("channels") == 1
                and abs(float(sound.get("duration", 0)) - SECONDS) < 0.001,
                "Unexpected audio stream.",
            )
            audio = ["-map", "0:a:0", "-t", str(SECONDS + 0.1), "-f", "s16le", self.work / "audio.pcm"]
        self.run(
            "-noautorotate",
            "-threads",
            2,
            *args,
            "-map",
            "0:v:0",
            "-frames:v",
            COUNT + 1,
            "-fps_mode",
            "passthrough",
            "-threads",
            2,
            "-f",
            "rawvideo",
            "-pix_fmt",
            "rgb24",
            decode,
            *audio,
        )
        if correction:
            from aurora_buddy_correction_card import verify_take

            result = verify_take(decode)
        else:
            result = verify_video(decode, external=external)
        if voice:
            result["voice"] = verify_audio(np.fromfile(self.work / "audio.pcm", dtype="<i2"))
        return dict(
            result,
            streams=streams,
            sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
            file_bytes=path.stat().st_size,
        )
