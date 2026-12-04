"""Audio work with Homebrew's ffmpeg."""

from __future__ import annotations

import functools
import re
import shutil
import subprocess
from pathlib import Path
from typing import Callable

# An app opened from Finder doesn't get the shell's PATH, so look where Homebrew installs
# first (Apple Silicon, then Intel).
BREW_BIN = ("/opt/homebrew/bin", "/usr/local/bin")


def brew_tool(name: str, formula: str) -> str:
    """Path of a command-line tool installed with Homebrew."""
    for d in BREW_BIN:
        if (Path(d) / name).exists():
            return str(Path(d) / name)
    found = shutil.which(name)
    if found:
        return found
    raise RuntimeError(f"没有找到 {name}，请在终端运行 brew install {formula}")


@functools.cache
def _ffmpeg() -> str:
    return brew_tool("ffmpeg", "ffmpeg")


def extract_audio(src: str, dest: Path, duration: float | None = None,
                  on_progress: Callable[[float], None] | None = None) -> Path:
    """Pull only the audio track from a URL or file into 16 kHz mono AAC.

    ffmpeg reads the remote MP4 over HTTP, so the full video never lands on disk.
    """
    tmp = dest.with_suffix(".part.m4a")
    cmd = [_ffmpeg(), "-y", "-nostdin", "-hide_banner", "-loglevel", "error", "-progress", "pipe:1"]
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


def loudness(url: str, at: float, seconds: int = 20) -> float:
    """Mean volume in dB of a short clip. Silent tracks come back around -91 dB."""
    out = subprocess.run(
        [_ffmpeg(), "-hide_banner", "-nostdin", "-ss", str(int(at)), "-t", str(seconds), "-i", url,
         "-vn", "-af", "volumedetect", "-f", "null", "-"],
        capture_output=True, text=True, timeout=120,
    ).stderr
    m = re.search(r"mean_volume: (-?[\d.]+) dB", out)
    return float(m.group(1)) if m else FAILED_DB


SILENT_DB = -70.0
FAILED_DB = -200.0  # loudness() when ffmpeg couldn't read the clip


def remote_size(url: str) -> int:
    import httpx

    try:
        return int(httpx.head(url, timeout=20, follow_redirects=True).headers.get("content-length", 0)) or 1 << 62
    except httpx.HTTPError:
        return 1 << 62


def download(url: str, dest: Path, connections: int = 12,
             on_progress: Callable[[float], None] | None = None) -> Path:
    """Fetch a file with parallel HTTP range requests.

    The course video server caps each connection at roughly 1.3 MB/s, and MP4 audio is
    interleaved with video, so the whole file has to come down either way. Splitting it
    into ranges is several times faster than one ffmpeg stream.
    """
    import threading

    import httpx

    size = int(httpx.head(url, timeout=30, follow_redirects=True).headers["content-length"])
    part = (size + connections - 1) // connections
    done = [0]
    lock = threading.Lock()
    errors: list[Exception] = []
    tmp = dest.with_suffix(dest.suffix + ".part")
    with open(tmp, "wb") as f:
        f.truncate(size)

    def fetch(start: int, end: int) -> None:
        pos = start
        for attempt in range(5):
            try:
                with httpx.stream("GET", url, headers={"Range": f"bytes={pos}-{end}"}, timeout=60) as r:
                    r.raise_for_status()
                    with open(tmp, "r+b") as f:
                        f.seek(pos)
                        for chunk in r.iter_bytes(1 << 16):
                            f.write(chunk)
                            pos += len(chunk)
                            with lock:
                                done[0] += len(chunk)
                                if on_progress:
                                    on_progress(done[0] / size)
                return
            except Exception as e:  # resume this range from where it stopped
                if attempt == 4:
                    errors.append(e)

    threads = [threading.Thread(target=fetch, args=(i * part, min(size, (i + 1) * part) - 1))
               for i in range(connections)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    if errors or done[0] < size:
        tmp.unlink(missing_ok=True)
        raise RuntimeError(f"下载失败：{errors[0] if errors else '文件不完整'}")
    tmp.rename(dest)
    return dest


def copy_audio(video: Path, dest: Path) -> Path:
    """Copy the audio track out of a local video without re-encoding."""
    tmp = dest.with_suffix(".part.m4a")
    r = subprocess.run([_ffmpeg(), "-y", "-nostdin", "-loglevel", "error", "-i", str(video),
                        "-vn", "-c:a", "copy", str(tmp)], capture_output=True, text=True)
    if r.returncode != 0:
        tmp.unlink(missing_ok=True)
        return extract_audio(str(video), dest)
    tmp.rename(dest)
    return dest


def duration(src: Path) -> float:
    """Length of a media file in seconds, read from ffmpeg's header dump."""
    import re

    r = subprocess.run([_ffmpeg(), "-nostdin", "-i", str(src)], capture_output=True, text=True)
    m = re.search(r"Duration: (\d+):(\d+):([\d.]+)", r.stderr)
    if not m:
        raise RuntimeError(f"读不出音频时长：{src.name}")
    h, mi, se = m.groups()
    return int(h) * 3600 + int(mi) * 60 + float(se)


def cut(src: Path, dest: Path, start: float, end: float) -> Path:
    """Copy [start, end) seconds of an audio file without re-encoding."""
    subprocess.run([_ffmpeg(), "-y", "-nostdin", "-loglevel", "error", "-ss", f"{start:.2f}", "-to", f"{end:.2f}",
                    "-i", str(src), "-c", "copy", str(dest)], check=True, capture_output=True)
    return dest


def to_wav(src: Path, dest: Path) -> Path:
    """Decode to 16 kHz mono 16-bit WAV, the input whisper.cpp reads."""
    subprocess.run([_ffmpeg(), "-y", "-nostdin", "-loglevel", "error", "-i", str(src), "-ac", "1", "-ar", "16000",
                    "-c:a", "pcm_s16le", str(dest)], check=True, capture_output=True)
    return dest


def split(src: Path, seconds: int = 600) -> list[tuple[float, Path]]:
    """Cut audio into fixed-length chunks for APIs with upload limits."""
    out_dir = src.parent / (src.stem + "-chunks")
    out_dir.mkdir(exist_ok=True)
    for old in out_dir.glob("*.m4a"):
        old.unlink()
    subprocess.run(
        [_ffmpeg(), "-y", "-nostdin", "-loglevel", "error", "-i", str(src), "-f", "segment",
         "-segment_time", str(seconds), "-c", "copy", str(out_dir / "%03d.m4a")],
        check=True,
    )
    return [(i * seconds, p) for i, p in enumerate(sorted(out_dir.glob("*.m4a")))]
