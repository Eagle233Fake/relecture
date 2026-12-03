"""Background worker: lesson -> audio -> transcript, one lesson at a time."""

from __future__ import annotations

import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from . import config, db, ecnu, media, transcribe

log = logging.getLogger("relecture.jobs")

_wake = threading.Event()
_started = False


def enqueue(lesson_ids: list[int]) -> None:
    """Lessons the platform already transcribed are imported right away; the rest queue
    for download and local transcription, one at a time."""
    for lid in lesson_ids:
        lesson = db.lesson(lid)
        if lesson and lesson["platform_text"]:
            db.set_lesson(lid, status="queued", progress=None, error=None)
            _imports.submit(_import_platform, lid)
        else:
            db.set_lesson(lid, status="queued", progress=None, error=None)
    _wake.set()


_imports = ThreadPoolExecutor(4, thread_name_prefix="relecture-import")


def _import_platform(lesson_id: int) -> None:
    try:
        segments = ecnu.platform_transcript(lesson_id)
        if not segments:
            # Flag said yes but nothing came back: fall back to local transcription.
            db.set_lesson(lesson_id, platform_text=0, status="queued")
            _wake.set()
            return
        summary, mindmap = ecnu.platform_summary(lesson_id)
        db.set_lesson(lesson_id, slides=ecnu.slides(lesson_id), summary=summary, mindmap=mindmap)
        db.set_lesson(lesson_id, status="done", progress=1, source="platform",
                      transcript=transcribe.tidy(segments))
    except ecnu.NotLoggedIn:
        db.set_lesson(lesson_id, status="error", error="ECNU 登录已过期，请重新登录")
    except Exception as e:
        log.exception("import %s failed", lesson_id)
        db.set_lesson(lesson_id, status="error", error=str(e)[:500])


def start() -> None:
    global _started
    if _started:
        return
    _started = True
    db.reset_stuck()
    threading.Thread(target=_loop, name="relecture-worker", daemon=True).start()
    _wake.set()


def _loop() -> None:
    while True:
        _wake.wait(timeout=30)
        _wake.clear()
        while ids := db.queued(local_only=True):
            _run(ids[0])


def _run(lesson_id: int) -> None:
    lesson = db.lesson(lesson_id)
    if not lesson:
        return
    try:
        audio = config.AUDIO_DIR / f"{lesson_id}.m4a"
        if not audio.exists():
            db.set_lesson(lesson_id, status="audio", progress=0)
            views = ecnu.video_urls(lesson_id)
            if not views:
                raise RuntimeError("这节课没有回放")
            # Each camera view has its own audio track and only one carries the lecturer's
            # mic; the others are faint room audio or silence. Sample the middle of each.
            mid = (views[0].get("seconds") or 1200) / 2
            loud = {v["url"]: media.loudness(v["url"], mid) for v in views}
            view = max(views, key=lambda v: loud[v["url"]])
            if loud[view["url"]] < media.SILENT_DB:
                raise RuntimeError("这节课的录像没有声音")
            last = [0.0]

            def on_audio(p: float) -> None:
                if p - last[0] >= 0.02:
                    last[0] = p
                    db.set_lesson(lesson_id, progress=round(p, 3))

            video = config.AUDIO_DIR / f"{lesson_id}.mp4"
            try:
                media.download(view["url"], video, on_progress=on_audio)
                media.copy_audio(video, audio)
            finally:
                video.unlink(missing_ok=True)
            db.set_lesson(lesson_id, audio_path=str(audio))

        slides = lesson.get("slides")
        if slides is None:
            slides = ecnu.slides(lesson_id)
            db.set_lesson(lesson_id, slides=slides)

        db.set_lesson(lesson_id, status="transcribing", progress=0)
        keywords = [k for s in slides for k in s.get("keywords", [])]
        prompt = transcribe.build_prompt(lesson["course_name"], keywords)
        last_t = [0.0, time.monotonic()]

        def on_asr(p: float) -> None:
            now = time.monotonic()
            if p - last_t[0] >= 0.01 and now - last_t[1] > 1:
                last_t[0], last_t[1] = p, now
                db.set_lesson(lesson_id, progress=round(p, 3))

        settings = config.load()
        if settings["asr"]["mode"] == "local" and not transcribe.model_ready(settings):
            db.set_lesson(lesson_id, status="model", progress=None)
            transcribe.download_model(settings)
            db.set_lesson(lesson_id, status="transcribing", progress=0)
        segments = transcribe.transcribe(audio, settings, prompt, on_asr)
        summary, mindmap = ecnu.platform_summary(lesson_id)
        db.set_lesson(lesson_id, status="done", progress=1, transcript=segments, source="local",
                      summary=summary, mindmap=mindmap, audio_path=None)
        # The transcript is what we keep; a lecture's audio is ~50 MB. On failure the audio
        # stays, so a retry skips the download.
        audio.unlink(missing_ok=True)
    except ecnu.NotLoggedIn:
        db.set_lesson(lesson_id, status="error", error="ECNU 登录已过期，请重新登录")
    except Exception as e:  # keep the worker alive
        log.exception("lesson %s failed", lesson_id)
        db.set_lesson(lesson_id, status="error", error=str(e)[:500])
