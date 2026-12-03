"""Audio extraction with the ffmpeg binary bundled by imageio-ffmpeg."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path
from typing import Callable

import imageio_ffmpeg

FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()


def extract_audio(src: str, dest: Path, duration: float | None = None,
                  on_progress: Callable[[float], None] | None = None) -> Path:
    """Pull only the audio track from a URL or file into 16 kHz mono AAC.

    ffmpeg reads the remote MP4 over HTTP, so the full video never lands on disk.
    """
    tmp = dest.with_suffix(".part.m4a")
    cmd = [FFMPEG, "-y", "-nostdin", "-hide_banner", "-loglevel", "error", "-progress", "pipe:1"]
    if src.startswith("http"):
        cmd += ["-reconnect", "1", "-reconnect_streamed", "1", "-reconnect_delay_max", "10"]
    cmd += ["-i", src, "-vn", "-ac", "1", "-ar", "16000", "-c:a", "aac", "-b:a", "48k", str(tmp)]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    assert proc.stdout
    for line in proc.stdout:
        m = re.match(r"out_time_us=(\d+)", line)
        if m and duration and on_progress:
            on_progress(min(1.0, int(m.group(1)) / 1e6 / duration))
    proc.wait()
    if proc.returncode != 0:
        err = proc.stderr.read() if proc.stderr else ""
        tmp.unlink(missing_ok=True)
        raise RuntimeError(f"ffmpeg 失败：{err.strip()[-300:]}")
    tmp.rename(dest)
    return dest


def load_pcm(src: Path):
    """Decode to 16 kHz mono float32, the format Whisper expects.

    mlx-whisper shells out to an `ffmpeg` on PATH; decoding here lets us use the bundled one.
    """
    import numpy as np

    out = subprocess.run(
        [FFMPEG, "-nostdin", "-loglevel", "error", "-i", str(src), "-f", "s16le",
         "-ac", "1", "-ar", "16000", "-"],
        capture_output=True, check=True,
    ).stdout
    return np.frombuffer(out, np.int16).astype(np.float32) / 32768.0


def split(src: Path, seconds: int = 600) -> list[tuple[float, Path]]:
    """Cut audio into fixed-length chunks for APIs with upload limits."""
    out_dir = src.parent / (src.stem + "-chunks")
    out_dir.mkdir(exist_ok=True)
    for old in out_dir.glob("*.m4a"):
        old.unlink()
    subprocess.run(
        [FFMPEG, "-y", "-nostdin", "-loglevel", "error", "-i", str(src), "-f", "segment",
         "-segment_time", str(seconds), "-c", "copy", str(out_dir / "%03d.m4a")],
        check=True,
    )
    return [(i * seconds, p) for i, p in enumerate(sorted(out_dir.glob("*.m4a")))]
