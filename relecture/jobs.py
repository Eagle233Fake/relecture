"""Background worker: lesson -> audio -> transcript, one lesson at a time."""

from __future__ import annotations

import logging
import threading
import time

from . import config, db, ecnu, media, transcribe

log = logging.getLogger("relecture.jobs")

_wake = threading.Event()
_started = False


def enqueue(lesson_ids: list[int]) -> None:
    for lid in lesson_ids:
        db.set_lesson(lid, status="queued", progress=None, error=None)
    _wake.set()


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
        while ids := db.queued():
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

        segments = transcribe.transcribe(audio, config.load(), prompt, on_asr)
        db.set_lesson(lesson_id, status="done", progress=1, transcript=segments)
    except ecnu.NotLoggedIn:
        db.set_lesson(lesson_id, status="error", error="ECNU 登录已过期，请重新登录")
    except Exception as e:  # keep the worker alive
        log.exception("lesson %s failed", lesson_id)
        db.set_lesson(lesson_id, status="error", error=str(e)[:500])
