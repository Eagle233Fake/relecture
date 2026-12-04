"""Speech to text: local whisper.cpp (Homebrew's whisper-cpp), or any OpenAI-compatible
/audio/transcriptions API."""

from __future__ import annotations

import json
import re
import subprocess
import tempfile
import threading
from pathlib import Path
from typing import Callable

from . import media

Progress = Callable[[float], None]

# Whisper tends to emit traditional characters for Mandarin without a hint.
BASE_PROMPT = "以下是一节大学课程的课堂录音，使用简体中文。"

_local_lock = threading.Lock()  # one local model run at a time; GPU memory is shared


def build_prompt(course_name: str, keywords: list[str]) -> str:
    """Course name and slide keywords help Whisper spell domain terms."""
    terms = "、".join(dict.fromkeys(k for k in keywords if k))[:300]
    prompt = BASE_PROMPT + f"课程：{course_name}。"
    if terms:
        prompt += f"涉及：{terms}。"
    return prompt


def transcribe(audio: Path, settings: dict, prompt: str, on_progress: Progress) -> list[dict]:
    asr = settings["asr"]
    if asr["mode"] == "api":
        return _api(audio, asr, prompt, on_progress)
    return _local(audio, settings, prompt, on_progress)


# ---------- local model files ----------
#
# whisper.cpp's model files (~1.6 GB) are downloaded once into the data folder.
# huggingface.co is often unreachable from mainland China, so fall back to the
# hf-mirror.com mirror.

HF = "https://huggingface.co"
MIRROR = "https://hf-mirror.com"
MODEL_REPO = "ggerganov/whisper.cpp"
# Silero voice-activity detection: whisper.cpp then decodes only stretches with speech, so
# silence before class and during breaks can't turn into made-up sentences.
VAD = ("ggml-org/whisper-vad", "ggml-silero-v5.1.2.bin")


def _model_name(setting: str) -> str:
    """"large-v3-turbo"; also accepts the Hugging Face repo names saved by older versions."""
    name = setting.rsplit("/", 1)[-1]
    return name.removeprefix("whisper-").removeprefix("ggml-").removesuffix(".bin")


def _files(settings: dict) -> list[tuple[str, Path]]:
    """(Hugging Face path, local file) of every model file local transcription needs."""
    from .config import DATA_DIR

    name = f"ggml-{_model_name(settings['asr']['local_model'])}.bin"
    out = [(f"{MODEL_REPO}/resolve/main/{name}", DATA_DIR / "models" / name)]
    if USE_VAD:
        out.append((f"{VAD[0]}/resolve/main/{VAD[1]}", DATA_DIR / "models" / VAD[1]))
    return out


def model_ready(settings: dict) -> bool:
    return all(path.exists() for _, path in _files(settings))


def download_model(settings: dict) -> None:
    import httpx

    try:
        httpx.head(HF, timeout=5)
        base = HF
    except httpx.HTTPError:
        base = MIRROR
    for remote, path in _files(settings):
        if path.exists():
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        part = path.with_suffix(".part")
        with httpx.stream("GET", f"{base}/{remote}", follow_redirects=True, timeout=60) as r:
            if r.status_code == 404:
                raise RuntimeError(f"没有这个语音模型：{_model_name(settings['asr']['local_model'])}")
            r.raise_for_status()
            with open(part, "wb") as f:
                for chunk in r.iter_bytes(1 << 20):
                    f.write(chunk)
        part.rename(path)


USE_VAD = True


def _local(audio: Path, settings: dict, prompt: str, on_progress: Progress) -> list[dict]:
    cli = media.brew_tool("whisper-cli", "whisper-cpp")
    (_, model), *vad = _files(settings)
    with _local_lock, tempfile.TemporaryDirectory() as tmp:
        wav = media.to_wav(audio, Path(tmp) / "audio.wav")
        out = Path(tmp) / "out"
        cmd = [
            cli, "-m", str(model), "-f", str(wav), "-l", "zh", "--prompt", prompt,
            "-t", str(_threads()),
            "-bs", "1", "-bo", "1",  # greedy decoding, as mlx-whisper did; beam search is slower
            "-mc", "0",  # don't carry text between windows: avoids long repetition loops in lectures
            # Whisper re-decodes a window at rising temperatures when it is unsure, which
            # classroom audio often is. On a quiet stretch that tripled the time while the
            # text came out nearly the same; one retry is enough.
            "-tpi", "0.4",
            "-pp", "-oj", "-of", str(out),
        ]
        if vad:
            cmd += ["--vad", "-vm", str(vad[0][1])]
        proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
        assert proc.stderr
        tail: list[str] = []
        for line in proc.stderr:
            m = re.search(r"progress =\s*(\d+)%", line)
            if m:
                on_progress(int(m.group(1)) / 100)
            else:
                tail = (tail + [line.strip()])[-5:]
        if proc.wait() != 0:
            raise RuntimeError("whisper-cli 失败：" + " ".join(tail)[-300:])
        data = json.loads(out.with_suffix(".json").read_text(errors="replace"))
    segments = []
    for t in data.get("transcription", []):
        start, end = t["offsets"]["from"] / 1000, t["offsets"]["to"] / 1000
        # After a long silence skipped by VAD, the first segment can start where the silence
        # did ("我们上课" from 02:20 to 05:42). Nobody takes more than a second a character.
        start = max(start, end - 2 - len(t["text"]))
        segments.append({"start": start, "end": end, "text": t["text"]})
    return _clean(segments)


def _threads() -> int:
    """The performance cores; efficiency cores slow whisper.cpp down rather than help."""
    try:
        return int(subprocess.run(["sysctl", "-n", "hw.perflevel0.physicalcpu"], capture_output=True,
                                  text=True).stdout) or 4
    except ValueError:
        return 4


def _api(audio: Path, asr: dict, prompt: str, on_progress: Progress) -> list[dict]:
    from openai import OpenAI

    if not asr.get("base_url") or not asr.get("api_key"):
        raise RuntimeError("没有填转写接口的地址或 Key")
    client = OpenAI(base_url=asr["base_url"], api_key=asr["api_key"], timeout=600)
    chunks = media.split(audio, 600)
    segments: list[dict] = []
    for i, (offset, path) in enumerate(chunks):
        with open(path, "rb") as f:
            try:
                r = client.audio.transcriptions.create(
                    model=asr["model"], file=f, language="zh", prompt=prompt,
                    response_format="verbose_json",
                )
                got = getattr(r, "segments", None)
            except Exception:
                # Some providers only support plain text.
                f.seek(0)
                r = client.audio.transcriptions.create(model=asr["model"], file=f, language="zh")
                got = None
        if got:
            for s in got:
                s = s if isinstance(s, dict) else s.model_dump()
                segments.append({"start": s["start"] + offset, "end": s["end"] + offset, "text": s["text"]})
        else:
            segments.append({"start": offset, "end": offset + 600, "text": getattr(r, "text", str(r))})
        on_progress((i + 1) / len(chunks))
    return _clean(segments)


FILLER = re.compile(r"[嗯呃啊哎唉额哦噢诶，。、！？\s]+")


def tidy(segments: list[dict]) -> list[dict]:
    """Shared cleanup for transcripts from any source."""
    return _clean(segments)


def _clean(segments: list[dict]) -> list[dict]:
    out = []
    for s in segments:
        text = (s.get("text") or "").strip()
        # Whisper mixes ASCII punctuation into Chinese text.
        text = text.replace(",", "，").replace("?", "？").replace("!", "！")
        if not text or FILLER.fullmatch(text):
            continue
        if out and text == out[-1]["text"]:  # drop exact repeats, a common hallucination
            continue
        out.append({"start": round(float(s["start"]), 2), "end": round(float(s["end"]), 2), "text": text})
    return out
