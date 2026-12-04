"""Background work for lessons.

Three lanes:
- imports: lessons the platform already transcribed; a few API calls, run in parallel.
- downloads: video -> audio for lessons we transcribe ourselves, one at a time
  (the download already uses 12 connections).
- transcription: Whisper on the GPU, one at a time.

Downloads run ahead of transcription, so the next lecture's audio is ready when the
current one finishes; at most LOOKAHEAD lectures wait on disk.
"""

from __future__ import annotations

import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from . import awake, config, db, ecnu, llm, media, transcribe

log = logging.getLogger("relecture.jobs")

LOOKAHEAD = 2

# How long our own transcription of one lecture takes, for time estimates. Starts from a
# measured M4 Pro figure (about 9 minutes) and is replaced by each lecture we finish.
_lecture_seconds = 540.0

_wake_download = threading.Event()
_wake_transcribe = threading.Event()
_imports = ThreadPoolExecutor(4, thread_name_prefix="relecture-import")
# ChatECNU allows 5 concurrent requests on ecnu-plus. Two lessons at a time, each polishing
# with two requests, leaves one for the user's own use.
_ai = ThreadPoolExecutor(2, thread_name_prefix="relecture-ai")
_started = False


def enqueue(lesson_ids: list[int], local: bool = False) -> None:
    """Queue lessons. Platform-transcribed ones are imported unless `local` asks for our
    own transcription."""
    for lid in lesson_ids:
        lesson = db.lesson(lid)
        if not lesson:
            continue
        db.set_lesson(lid, status="queued", progress=None, error=None, want_local=1 if local else 0)
        if lesson["platform_text"] and not local:
            _imports.submit(_import_platform, lid)
    _wake_download.set()


def refresh_platform_flags(lessons: list[dict]) -> int:
    """Ask the platform again which lessons it has transcribed since the last sync."""
    todo = [l for l in lessons if not l["platform_text"] and l["has_video"] and l["status"] in ("new", "error", "done")]
    changed = 0
    with ThreadPoolExecutor(8) as pool:
        for lesson, flags in zip(todo, pool.map(lambda l: ecnu.ai_flags(l["id"]), todo)):
            if flags.get("transferShow"):
                db.set_lesson(lesson["id"], platform_text=1)
                changed += 1
    return changed


def _import_platform(lesson_id: int) -> None:
    try:
        segments = ecnu.platform_transcript(lesson_id)
        if not segments:
            # Flag said yes but nothing came back: fall back to our own transcription.
            db.set_lesson(lesson_id, platform_text=0, status="queued")
            _wake_download.set()
            return
        summary, mindmap = ecnu.platform_summary(lesson_id)
        db.set_lesson(lesson_id, slides=ecnu.slides(lesson_id), mindmap=mindmap, **_summary_fields(lesson_id, summary))
        db.set_lesson(lesson_id, status="done", progress=1, source="platform",
                      transcript=transcribe.tidy(segments))
    except ecnu.NotLoggedIn:
        db.set_lesson(lesson_id, status="error", error="ECNU 登录已过期，请重新登录")
    except Exception as e:
        log.exception("import %s failed", lesson_id)
        db.set_lesson(lesson_id, status="error", error=str(e)[:500])


def _summary_fields(lesson_id: int, platform_summary: dict | None) -> dict:
    """The platform's summary wins; without one, keep a summary the LLM already wrote."""
    if platform_summary:
        return {"summary": platform_summary, "summary_by": "platform"}
    if (db.lesson(lesson_id) or {}).get("summary_by") == "llm":
        return {}
    return {"summary": None, "summary_by": None}


# ---------- LLM: polishing, course items and summaries ----------
#
# Everything the LLM produces works from the polished transcript: recognition errors
# ("机械翻译" for 机器翻译, garbled course terms) otherwise turn into wrong items. A
# "digest" job therefore polishes first when the lesson has no polished text yet.


def enqueue_ai(lesson_ids: list[int], job: str = "digest") -> int:
    """Queue LLM work: "polish" corrects the transcript; "digest" also extracts course items
    and, where the platform has none, writes a summary."""
    n = 0
    for lid in lesson_ids:
        lesson = db.lesson(lid)
        if not lesson or lesson["status"] != "done" or lesson["ai_status"] in db.AI_BUSY:
            continue
        db.set_lesson(lid, ai_job=job, ai_status="queued", ai_error=None)
        _ai.submit(_run_ai, lid, job)
        n += 1
    return n


def _run_ai(lesson_id: int, job: str) -> None:
    lesson = db.lesson(lesson_id)
    try:
        if not lesson or not lesson["transcript"]:
            raise RuntimeError("这节课还没有文字稿")
        settings = config.load()
        polished = lesson["polished"]
        if job == "polish" or not polished:
            db.set_lesson(lesson_id, ai_status="polishing")
            keywords = [k for s in lesson.get("slides") or [] for k in s.get("keywords", [])]
            polished, _ = llm.polish(settings, lesson["course_name"], lesson["transcript"], keywords)
            db.set_lesson(lesson_id, polished=polished)
        if job == "digest":
            db.set_lesson(lesson_id, ai_status="digesting")
            _digest(lesson, polished, settings)
        db.set_lesson(lesson_id, ai_status=None)
    except Exception as e:
        log.exception("LLM %s for %s failed", job, lesson_id)
        db.set_lesson(lesson_id, ai_status="error", ai_error=str(e)[:500])


def _digest(lesson: dict, polished: list[dict], settings: dict) -> None:
    # Platform summaries are kept; we write one only where there is none, or redo our own.
    want_summary = settings["llm"].get("summary", True) and (
        not lesson["summary"] or lesson["summary_by"] == "llm")
    out = llm.digest(settings, lesson["course_name"], polished, want_summary)
    fields = {}
    if out["points"] is not None:
        fields["points"] = out["points"]
    if out["summary"]:
        fields.update(summary=out["summary"], summary_by="llm")
    if fields:
        db.set_lesson(lesson["id"], **fields)


def start() -> None:
    global _started
    if _started:
        return
    _started = True
    db.reset_stuck()
    for lid, job in db.ai_pending():
        _ai.submit(_run_ai, lid, job)
    threading.Thread(target=_download_loop, name="relecture-download", daemon=True).start()
    threading.Thread(target=_transcribe_loop, name="relecture-transcribe", daemon=True).start()
    _wake_download.set()
    _wake_transcribe.set()


# ---------- downloads ----------


def _download_loop() -> None:
    while True:
        _wake_download.wait(timeout=30)
        _wake_download.clear()
        while (lid := db.next_to_download()) is not None:
            if db.count_downloaded() >= LOOKAHEAD:
                break  # the transcriber wakes us when it takes one
            with awake.working():
                _download(lid)
            _wake_transcribe.set()


def _download(lesson_id: int) -> None:
    lesson = db.lesson(lesson_id)
    try:
        if not lesson["want_local"] and ecnu.ai_flags(lesson_id).get("transferShow"):
            # The platform finished its own transcript since we last looked.
            db.set_lesson(lesson_id, platform_text=1)
            _imports.submit(_import_platform, lesson_id)
            return
        audio = config.AUDIO_DIR / f"{lesson_id}.m4a"
        if not audio.exists():
            db.set_lesson(lesson_id, status="audio", progress=0, stage_started=time.time())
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
        db.set_lesson(lesson_id, status="downloaded", progress=None, audio_path=str(audio))
    except ecnu.NotLoggedIn:
        db.set_lesson(lesson_id, status="error", error="ECNU 登录已过期，请重新登录")
    except Exception as e:  # keep the loop alive
        log.exception("download %s failed", lesson_id)
        db.set_lesson(lesson_id, status="error", error=str(e)[:500])


# ---------- transcription ----------
#
# Recordings run a few minutes before and after class (55 minutes for a 45-minute class).
# In back-to-back classes the teacher usually talks through the break, so the end of one
# recording and the start of the next hold the same speech. Trimming therefore:
# - always drops the tail after class ends: the next recording has it, or it is after class;
# - drops the head before class only for the day's first lesson, where it is the room
#   before class starts (slow for Whisper and prone to made-up sentences). Otherwise the
#   head is the break, which no other recording keeps.


def class_window(lesson: dict, seconds: float) -> tuple[float, float] | None:
    from datetime import datetime

    try:
        begin = datetime.fromisoformat(lesson["begin_time"])
        end = datetime.fromisoformat(lesson["end_time"])
    except (TypeError, ValueError):
        return None
    length = (end - begin).total_seconds()
    margin = (seconds - length) / 2  # recording assumed centred on class time
    if length <= 0 or margin <= 30:
        return None
    prev = db.previous_end(lesson["course_id"], lesson["begin_time"])
    back_to_back = prev is not None and (begin - datetime.fromisoformat(prev)).total_seconds() <= 20 * 60
    start = 0.0 if back_to_back else margin
    return start, margin + length



def _transcribe_loop() -> None:
    while True:
        _wake_transcribe.wait(timeout=30)
        _wake_transcribe.clear()
        while (lid := db.next_downloaded()) is not None:
            with awake.working():
                _transcribe(lid)
            _wake_download.set()


def _transcribe(lesson_id: int) -> None:
    lesson = db.lesson(lesson_id)
    audio = config.AUDIO_DIR / f"{lesson_id}.m4a"
    try:
        if not audio.exists():
            db.set_lesson(lesson_id, status="queued", audio_path=None)  # download again
            _wake_download.set()
            return
        settings = config.load()
        if settings["asr"]["mode"] == "local" and not transcribe.model_ready(settings):
            db.set_lesson(lesson_id, status="model", progress=None)
            transcribe.download_model(settings)
        db.set_lesson(lesson_id, status="transcribing", progress=0, stage_started=time.time())
        # Signal the downloader now: this lesson no longer counts as waiting.
        _wake_download.set()

        slides = lesson.get("slides")
        if slides is None:
            slides = ecnu.slides(lesson_id)
            db.set_lesson(lesson_id, slides=slides)
        keywords = [k for s in slides for k in s.get("keywords", [])]
        prompt = transcribe.build_prompt(lesson["course_name"], keywords)
        last_t = [0.0, time.monotonic()]

        def on_asr(p: float) -> None:
            now = time.monotonic()
            if p - last_t[0] >= 0.01 and now - last_t[1] > 1:
                last_t[0], last_t[1] = p, now
                db.set_lesson(lesson_id, progress=round(p, 3))

        started = time.time()
        source, offset, window = audio, 0.0, None
        trim = lesson["course_trim"]  # set on the course page; otherwise the global setting
        if trim is None:
            trim = settings["asr"].get("trim_to_class")
        if trim:
            window = class_window(lesson, media.duration(audio))
            if window:
                offset = window[0]
                source = media.cut(audio, audio.with_suffix(".class.m4a"), *window)
        try:
            segments = transcribe.transcribe(source, settings, prompt, on_asr)
        finally:
            if source != audio:
                source.unlink(missing_ok=True)
        # Keep timestamps on the recording's timeline, which slides and the video use.
        for seg in segments:
            seg["start"] = round(seg["start"] + offset, 2)
            seg["end"] = round(seg["end"] + offset, 2)
        global _lecture_seconds
        _lecture_seconds = time.time() - started
        summary, mindmap = ecnu.platform_summary(lesson_id)
        span = window or (None, None)  # recorded so the page can say what was transcribed
        db.set_lesson(lesson_id, status="done", progress=1, transcript=segments, source="local",
                      mindmap=mindmap, audio_path=None, span_start=span[0], span_end=span[1],
                      **_summary_fields(lesson_id, summary))
        # The transcript is what we keep; a lecture's audio is ~20 MB. On failure the audio
        # stays, so a retry skips the download.
        audio.unlink(missing_ok=True)
    except ecnu.NotLoggedIn:
        db.set_lesson(lesson_id, status="error", error="ECNU 登录已过期，请重新登录")
    except Exception as e:
        log.exception("transcribe %s failed", lesson_id)
        db.set_lesson(lesson_id, status="error", error=str(e)[:500])


# ---------- time estimates ----------

MIN_PROGRESS = 0.03  # below this the rate is still noise


def remaining(lesson: dict) -> float | None:
    """Seconds left in the lesson's current download or transcription, from its rate so far."""
    p, started = lesson.get("progress") or 0, lesson.get("stage_started")
    if lesson["status"] == "transcribing" and (not started or p < MIN_PROGRESS):
        return _lecture_seconds * (1 - p)  # rate not settled yet: assume a typical lecture
    if lesson["status"] not in ("audio", "transcribing") or not started or p < MIN_PROGRESS:
        return None
    return (time.time() - started) / p * (1 - p)


def queue_estimate() -> dict:
    """Lectures still to transcribe ourselves and roughly how long until all are done.
    Transcription is the slow lane; downloads overlap with it, so only it is counted."""
    lessons = db.active()
    total = 0.0
    for l in lessons:
        if l["status"] == "transcribing":
            left = remaining(l)
            total += left if left is not None else _lecture_seconds * (1 - (l["progress"] or 0))
        else:
            total += _lecture_seconds
    return {"lessons": len(lessons), "seconds": round(total)}
