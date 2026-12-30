"""Bounded offline export of the captioned tour. Live recording is a different command."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time

from aurora_buddy_harbor import TOTAL, frame
from aurora_buddy_playback import LocalMedia, require
from aurora_buddy_tour import DEFAULTS, fresh_file, load_take

FPS = 24


def encode(work, media, presets, *, progress=None):
    """One local H.264 stream. The output contains no input footage or sound."""
    dest = work / "tour.mp4"
    cmd = [
        media.tools["ffmpeg"],
        "-v",
        "error",
        "-n",
        "-nostdin",
        "-f",
        "rawvideo",
        "-pixel_format",
        "rgb24",
        "-video_size",
        "1280x720",
        "-framerate",
        str(FPS),
        "-i",
        "pipe:0",
        "-map_metadata",
        "-1",
        "-an",
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-threads",
        "3",
        "-crf",
        "16",
        "-pix_fmt",
        "yuv420p",
        "-movflags",
        "+faststart",
        str(dest),
    ]
    with (
        (work / "encode.log").open("xb") as err,
        subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=err,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        ) as job,
    ):
        deadline = time.monotonic() + 600
        try:
            for i in range(TOTAL * FPS):
                if time.monotonic() > deadline:
                    raise TimeoutError("Cinder export timed out.")
                if progress and i % (FPS * 12) == 0:
                    progress(i // FPS)
                job.stdin.write(frame(i / FPS, presets).tobytes())
            job.stdin.close()
            require(job.wait(timeout=30) == 0, "The local video encoder failed.")
        finally:
            if job.poll() is None:
                job.kill()
                job.wait(timeout=10)
    streams = json.loads(
        media.run(
            "-protocol_whitelist",
            "file",
            "-show_entries",
            "stream=nb_frames,codec_type,width,height",
            "-of",
            "json",
            dest,
            probe=True,
        )
    )["streams"]
    require(
        len(streams) == 1
        and streams[0]["codec_type"] == "video"
        and int(streams[0]["nb_frames"]) == TOTAL * FPS
        and (streams[0]["width"], streams[0]["height"]) == (1280, 720),
        "Incomplete animation.",
    )
    return dest


def export(destination, receipt=None):
    try:
        dest = fresh_file(destination, ".mp4")
        presets = load_take(receipt) if receipt is not None else DEFAULTS
        with tempfile.TemporaryDirectory(prefix="cinder-tour-", dir=dest.parent) as folder:
            work = Path(folder)
            movie = encode(work, LocalMedia(work), presets)
            digest = hashlib.sha256(movie.read_bytes()).hexdigest()
            with movie.open("rb") as src, dest.open("xb") as out:
                shutil.copyfileobj(src, out)
        print(
            json.dumps(
                dict(
                    mode="scripted tour",
                    duration=TOTAL,
                    presets=presets,
                    sha256=digest,
                    voice=False,
                    frames=FPS * TOTAL,
                )
            )
        )
        return 0
    except (ValueError, OSError, RuntimeError, subprocess.SubprocessError) as exc:
        print(json.dumps(dict(status="stopped", reason=str(exc))))
        return 2
