"""Speech to text: local mlx-whisper, or any OpenAI-compatible /audio/transcriptions API."""

from __future__ import annotations

import re
import sys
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
    return _local(audio, asr["local_model"], prompt, on_progress)


# ---------- local model files ----------
#
# The Whisper model (~1.6 GB) is downloaded once from Hugging Face. huggingface.co is often
# unreachable from mainland China, so fall back to the hf-mirror.com mirror.

MIRROR = "https://hf-mirror.com"


def _model_path(repo: str) -> str | None:
    from huggingface_hub import snapshot_download

    try:
        return snapshot_download(repo, local_files_only=True)
    except Exception:
        return None


def model_ready(settings: dict) -> bool:
    return _model_path(settings["asr"]["local_model"]) is not None


def download_model(settings: dict) -> None:
    import httpx
    from huggingface_hub import snapshot_download

    try:
        httpx.head("https://huggingface.co", timeout=5)
        endpoint = None
    except httpx.HTTPError:
        endpoint = MIRROR
    snapshot_download(settings["asr"]["local_model"], endpoint=endpoint)


# MLX keeps freed GPU buffers in a cache for reuse and, by default, lets it grow without
# bound. In a long-running app that reached 12 GB after a few lectures and pushed the Mac
# into swap, slowing transcription about tenfold. 1 GB of cache costs no speed.
CACHE_LIMIT = 1 << 30


def _local(audio: Path, model: str, prompt: str, on_progress: Progress) -> list[dict]:
    import mlx.core as mx
    import mlx_whisper  # noqa: F401  (heavy import, only when used)

    mx.set_cache_limit(CACHE_LIMIT)

    # A local path keeps mlx-whisper from contacting Hugging Face on every run.
    model = _model_path(model) or model

    module = sys.modules["mlx_whisper.transcribe"]

    class _Bar:
        def __init__(self, total=0, **_):
            self.total, self.n = total or 1, 0

        def update(self, n):
            self.n += n
            on_progress(min(1.0, self.n / self.total))

        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

    class _TqdmShim:
        tqdm = _Bar

    with _local_lock:
        original = module.tqdm
        module.tqdm = _TqdmShim
        try:
            result = module.transcribe(
                media.load_pcm(audio),
                path_or_hf_repo=model,
                language="zh",
                initial_prompt=prompt,
                verbose=False,
                condition_on_previous_text=False,  # avoids long repetition loops in lectures
                # Whisper re-decodes a window at rising temperatures (up to 6 times) when it
                # is unsure, which classroom audio often is. On a quiet stretch that tripled
                # the time while the text came out nearly the same; one retry is enough.
                temperature=(0.0, 0.4),
                hallucination_silence_threshold=2.0,
                word_timestamps=True,  # required by hallucination_silence_threshold
            )
        finally:
            module.tqdm = original
            mx.clear_cache()  # give the memory back between lectures
    return _clean(result["segments"])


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
