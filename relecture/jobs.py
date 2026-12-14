"""Background work for lessons.

Three lanes:
- imports: lessons the platform already transcribed; a few API calls, run in parallel.
- downloads: video -> audio for lessons we transcribe ourselves, one at a time
  (the download already uses 12 connections).
- transcription: whisper.cpp on the GPU, one at a time.

Downloads run ahead of transcription, so the next lecture's audio is ready when the
current one finishes; at most LOOKAHEAD lectures wait on disk.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import httpx

from . import awake, config, db, ecnu, llm, media, slides, transcribe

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


def enqueue(lesson_ids: list[int], local: bool = False, fresh: bool = False) -> None:
    """Queue lessons. Platform-transcribed ones are imported unless `local` asks for our
    own transcription. `fresh` marks them new to the user once they arrive (fetched without
    the user asking)."""
    for lid in lesson_ids:
        lesson = db.lesson(lid)
        if not lesson or lesson["status"] == "silent":
            continue
        db.set_lesson(lid, status="queued", progress=None, error=None, want_local=1 if local else 0,
                      view_rank=0, **({"fresh": 1} if fresh else {}))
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


# Network hiccups (a TLS handshake timing out, a dropped connection) are common on the way to
# the platform, especially through a proxy. A job retries them a few times before failing.
RETRY_WAITS = (5, 20, 60)
NETWORK_ERROR = "连不上课程平台，稍后再点获取"


def _retrying(fn, lesson_id: int) -> None:
    for wait in (*RETRY_WAITS, None):
        try:
            return fn(lesson_id)
        except httpx.TransportError as e:
            if wait is None:
                raise
            log.info("%s %s: %r, retrying in %ss", fn.__name__, lesson_id, e, wait)
            time.sleep(wait)


def _import_platform(lesson_id: int) -> None:
    try:
        _retrying(_import_once, lesson_id)
    except ecnu.NotLoggedIn:
        db.set_lesson(lesson_id, status="login", progress=None)
    except httpx.TransportError as e:
        log.warning("%s: network error after retries: %r", lesson_id, e)
        db.set_lesson(lesson_id, status="error", error=NETWORK_ERROR)
    except Exception as e:
        log.exception("import %s failed", lesson_id)
        db.set_lesson(lesson_id, status="error", error=str(e)[:500])


def _import_once(lesson_id: int) -> None:
    segments = ecnu.platform_transcript(lesson_id)
    if not segments:
        # Flag said yes but nothing came back: fall back to our own transcription.
        db.set_lesson(lesson_id, platform_text=0, status="queued")
        _wake_download.set()
        return
    if no_lecture(segments, db.lesson(lesson_id)):
        # The platform transcribed room noise. Its recognizer may have listened to the wrong
        # camera: transcribe it ourselves, which tries each camera with sound in turn.
        log.info("%s: platform text is only noise, transcribing ourselves", lesson_id)
        db.set_lesson(lesson_id, status="queued", want_local=1, view_rank=0)
        _wake_download.set()
        return
    summary, mindmap = ecnu.platform_summary(lesson_id)
    db.set_lesson(lesson_id, slides=ecnu.slides(lesson_id), mindmap=mindmap)
    db.set_lesson(lesson_id, status="done", progress=1, source="platform",
                  p_text=transcribe.tidy(segments), p_summary=summary)
    after_text(lesson_id)


# ---------- LLM: organizing a class ----------
#
# "Organizing" a class brings it to what the user wants to see, doing only what is missing:
# - each period shown in our own transcription is polished, then summarised from the polished
#   text (recognition errors otherwise turn into wrong summaries and items);
# - a period shown in the platform's transcription is polished too (the platform's recognizer
#   makes the same kinds of errors); its summary is the platform's, and only when the platform
#   has none do we write one, from the polished text;
# - then the class as a whole: course items, and an overview when it has several periods.
# It runs on its own after a transcript arrives or the shown version is switched, unless the
# user turned that off; then only when asked.


def llm_ready(settings: dict | None = None) -> bool:
    llm_settings = (settings or config.load())["llm"]
    return bool(llm_settings.get("base_url") and llm_settings.get("api_key"))


def after_text(lesson_id: int) -> None:
    """A lesson's shown text arrived or changed: organize its class if that's automatic and
    no other period of the class is still being transcribed (the last one to finish starts it)."""
    settings = config.load()
    if not settings["llm"].get("auto", True) or not llm_ready(settings):
        return
    members = [db.lesson(i) for i in db.class_of(lesson_id)]
    if any(m and m["status"] in RUNNING for m in members):
        return
    organize([lesson_id])


RUNNING = ("queued", "login", "audio", "downloaded", "model", "transcribing")  # login: waiting for the user to sign in
_again: set[int] = set()  # classes (by first lesson) to organize once more after the current run
_again_lock = threading.Lock()


def organize(lesson_ids: list[int], redo: bool = False) -> int:
    """Queue the classes these lessons belong to for organizing. `redo` writes our summaries
    and the class's items and overview again even if they exist (polish is kept). Returns how
    many lessons were queued."""
    todo, seen = [], set()
    for lid in lesson_ids:
        if lid not in seen:
            ids = db.class_of(lid) or [lid]
            seen.update(ids)
            todo.append(ids)
    n = 0
    for ids in todo:
        members = [l for l in map(db.lesson, ids) if l and l["transcript"]]
        if not members:
            continue
        if any(l["ai_status"] in db.AI_BUSY for l in members):
            with _again_lock:
                _again.add(ids[0])
            continue
        for l in members:
            db.set_lesson(l["id"], ai_job="organize", ai_status="queued", ai_error=None)
        _ai.submit(_run_organize, ids, redo)
        n += len(members)
    return n


def _text(lesson: dict) -> list[dict]:
    return lesson["polished"] or lesson["transcript"]


def _run_organize(ids: list[int], redo: bool) -> None:
    lessons = [l for l in map(db.lesson, ids) if l and l["transcript"]]
    try:
        settings = config.load()
        if not llm_ready(settings):
            raise RuntimeError("没有填大模型的地址或 Key")
        course = lessons[0]["course_name"]
        for l in lessons:
            lid = l["id"]
            local = l["source"] == "local"
            fresh = False
            if not l["polished"]:
                db.set_lesson(lid, ai_status="polishing")
                keywords = [k for s in l.get("slides") or [] for k in s.get("keywords", [])]
                text, _ = llm.polish(settings, course, l["transcript"], keywords)
                # Course items taken from the uncorrected text are dropped, so they are taken
                # again below, also when this run fails and is retried.
                db.set_lesson(lid, points=None, **{"l_polished" if local else "p_polished": text})
                fresh = True
            if local:
                if redo or fresh or not l["l_summary"]:
                    db.set_lesson(lid, ai_status="summarizing")
                    db.set_lesson(lid, l_summary=llm.summarize(settings, course, db.lesson(lid)["polished"]))
            elif not l["p_summary"] and (redo or fresh or not l["p_llm_summary"]):
                db.set_lesson(lid, ai_status="summarizing")
                db.set_lesson(lid, p_llm_summary=llm.summarize(settings, course, db.lesson(lid)["polished"]))
            db.set_lesson(lid, ai_status="queued")
        lessons = [db.lesson(l["id"]) for l in lessons]
        several = len(lessons) > 1
        if redo or any(l["points"] is None for l in lessons) or (several and not lessons[0]["class_summary"]):
            for l in lessons:
                db.set_lesson(l["id"], ai_status="digesting")
            parts, starts = db.layout(lessons, [_text(l) for l in lessons])
            out = llm.digest(settings, course, parts, several, starts)
            overview = {"overview": out["overview"]} if out["overview"] else None
            for l, pts in zip(lessons, out["points"]):
                db.set_lesson(l["id"], points=pts, class_summary=overview)
        for l in lessons:
            db.set_lesson(l["id"], ai_status=None, ai_error=None)
        if settings["llm"].get("auto", True):
            course_overview(lessons[0]["course_id"])
    except Exception as e:
        log.exception("organizing %s failed", ids)
        for l in lessons:
            db.set_lesson(l["id"], ai_status="error", ai_error=llm.explain(e)[:500])
    with _again_lock:
        again = ids[0] in _again
        _again.discard(ids[0])
    if again:
        organize(ids)


# The course overview sums up the course's requirements (grading, exams, attendance, the
# teacher's habits) from the course items of all its classes. It is written once every class
# with a recording has items; with automatic organizing on, again whenever they change.


def course_overview(course_id: int, force: bool = False) -> bool:
    """Queue the course overview if every class has course items, nothing in the course is
    still being fetched or organized, and the items changed since the last one (or `force`)."""
    row = db.conn().execute("SELECT overview_sig, overview_status FROM courses WHERE id=?", (course_id,)).fetchone()
    if not row or row["overview_status"] == "busy":
        return False
    classes, missing, sig = db.course_items(course_id)
    if missing or not any(l["has_points"] for g in classes for l in g):
        return False
    if not force and sig == row["overview_sig"]:
        return False
    if any(l["status"] in RUNNING or l["ai_status"] in db.AI_BUSY for l in db.lessons(course_id)):
        return False
    db.set_course(course_id, overview_status="busy", overview_error=None)
    _ai.submit(_run_course_overview, course_id)
    return True


def _run_course_overview(course_id: int) -> None:
    try:
        name = db.conn().execute("SELECT name FROM courses WHERE id=?", (course_id,)).fetchone()[0]
        classes, _, sig = db.course_items(course_id)
        out = llm.course_overview(config.load(), name, classes)
        db.set_course(course_id, overview=out, overview_sig=sig, overview_status=None)
    except Exception as e:
        log.exception("course overview %s failed", course_id)
        db.set_course(course_id, overview_status="error", overview_error=llm.explain(e)[:500])


def busy() -> bool:
    """Anything being fetched, transcribed or organized."""
    c = db.conn()
    return bool(c.execute(
        f"SELECT 1 FROM lessons WHERE status IN ({','.join('?' * len(RUNNING))}) "
        f"OR ai_status IN ({','.join('?' * len(db.AI_BUSY))}) LIMIT 1", (*RUNNING, *db.AI_BUSY)).fetchone()
        or c.execute("SELECT 1 FROM courses WHERE overview_status='busy' LIMIT 1").fetchone())


def clear_all() -> None:
    """Delete all course data, downloaded audio and the platform login. Settings, API keys and
    the speech model stay."""
    with _again_lock:
        _again.clear()
    db.clear_all()
    for f in config.AUDIO_DIR.iterdir():
        if f.is_file():
            f.unlink(missing_ok=True)
    slides.clear()
    ecnu.logout(forget_site=True)


def use_version(lesson_id: int, source: str) -> str:
    """Show the lesson's platform or local version. If it isn't here yet, get it first; it is
    shown once it arrives. Returns "switched" or "fetching"."""
    l = db.lesson(lesson_id)
    have = l["p_text"] if source == "platform" else l["l_text"]
    if have:
        db.set_lesson(lesson_id, source=source)
        after_text(lesson_id)
        return "switched"
    enqueue([lesson_id], local=source == "local")
    return "fetching"


# ---------- syncing ----------


def sync_term(code: str | None = None) -> dict | None:
    """Fetch a term's courses and lessons from the platform (the current term when `code` is
    None); None if the platform has no such term. With automatic fetching on, recordings
    that appeared since the last sync, in courses already here, are queued."""
    terms = ecnu.terms()
    term = next((t for t in terms if (t["code"] == code if code else t["current"])), None)
    if term is None:
        return None
    courses = ecnu.my_courses() if term["current"] else ecnu.term_courses(term)
    known = {r[0] for r in db.conn().execute("SELECT id FROM courses")}
    had_video = {r[0]: r[1] for r in db.conn().execute("SELECT id, has_video FROM lessons")}
    n, appeared = 0, []
    for c in courses:
        lessons = ecnu.lessons(c["id"])
        # The platform deletes recordings after a while; a past course with none left is skipped.
        if not lessons and not term["current"]:
            continue
        db.upsert_course(c["id"], c["name"], c["teachers"], term["code"])
        for lesson in lessons:
            db.upsert_lesson(lesson)
            if c["id"] in known and lesson["has_video"] and not had_video.get(lesson["id"]):
                appeared.append(lesson["id"])
        n += 1
    new = []
    if appeared and config.load()["asr"].get("auto_fetch", True):
        new = [lid for lid in appeared if (db.lesson(lid) or {}).get("status") == "new"]
        log.info("new recordings: %s", new)
        enqueue(new, fresh=True)
    return {"courses": n, "listed": len(courses), "term": term["code"], "fetched": len(new)}


SYNC_EVERY = 2 * 3600  # recordings show up some hours after class

# Failed fetches and organizing are tried again on each round, up to this many times per
# launch: most failures are a dropped connection or a busy model service, but some (a
# recording that can't be read) fail every time.
AUTO_RETRIES = 3
_retries: dict[tuple[str, int], int] = {}


def _take_retry(kind: str, key: int) -> bool:
    n = _retries.get((kind, key), 0)
    if n >= AUTO_RETRIES:
        return False
    _retries[(kind, key)] = n + 1
    return True


def retry_failed() -> dict:
    """Queue again what failed: fetches, organizing, course overviews."""
    c = db.conn()
    fetch = [r for r in c.execute("SELECT id, want_local FROM lessons WHERE status='error'") if _take_retry("fetch", r["id"])]
    for local in (0, 1):
        ids = [r["id"] for r in fetch if r["want_local"] == local]
        if ids:
            enqueue(ids, local=bool(local))
    org, overviews = [], []
    if llm_ready():
        org = [r[0] for r in c.execute("SELECT id FROM lessons WHERE ai_status='error'") if _take_retry("organize", r[0])]
        for lid in org:
            db.set_lesson(lid, ai_status=None)  # so organize doesn't skip it as busy
        organize(org)
        overviews = [r[0] for r in c.execute("SELECT id FROM courses WHERE overview_status='error'")
                     if _take_retry("overview", r[0])]
        for cid in overviews:
            course_overview(cid, force=True)
    if fetch or org or overviews:
        log.info("retrying failed: fetch %s, organize %s, overview %s", [r["id"] for r in fetch], org, overviews)
    return {"fetch": len(fetch), "organize": len(org), "overview": len(overviews)}


def _sync_loop() -> None:
    """While the app is open, every few hours: try again what failed, and sync the current term
    so new recordings get fetched without the user pressing anything. Skipped while signed out:
    it must not open a login window by itself."""
    time.sleep(120)
    while True:
        if not ecnu.needs_login():
            try:
                retry_failed()
                if config.load()["asr"].get("auto_fetch", True):
                    sync_term()
            except ecnu.NotLoggedIn:
                pass
            except Exception:
                log.exception("automatic sync failed")
        time.sleep(SYNC_EVERY)


def _recheck_no_speech() -> None:
    """Once, after the update that tells empty rooms from lectures: lessons that came out with
    no speech, or with only scattered words, are tried again on the other cameras (the platform's
    noisy ones on all of them, ours from the second loudest on)."""
    if db.data_version() >= 1:
        return
    c = db.conn()
    again = [(r[0], 1) for r in c.execute("SELECT id FROM lessons WHERE status='silent' AND error=?", (OLD_NO_SPEECH_TEXT,))]
    for r in c.execute("SELECT id, source, begin_time, end_time, transcript FROM lessons WHERE status='done'"):
        if no_lecture(json.loads(r["transcript"] or "[]"), r):
            again.append((r["id"], 1 if r["source"] == "local" else 0))
    for lid, rank in again:
        db.set_lesson(lid, status="queued", progress=None, error=None, want_local=1, view_rank=rank)
    if again:
        log.info("checking other cameras for lessons with no lecture: %s", again)
    db.set_data_version(1)


def _resume_after_login() -> None:
    """Lessons that stopped because the login had expired go back in the queue."""
    rows = db.conn().execute("SELECT id, want_local FROM lessons WHERE status='login'").fetchall()
    for local in (0, 1):
        ids = [r["id"] for r in rows if r["want_local"] == local]
        if ids:
            enqueue(ids, local=bool(local))


def start() -> None:
    global _started
    if _started:
        return
    _started = True
    db.reset_stuck()
    _recheck_no_speech()
    pending = db.ai_pending()
    for lid in pending:
        db.set_lesson(lid, ai_status=None)  # so organize doesn't skip them as busy
    organize(pending)
    ecnu.on_login(_resume_after_login)
    if not ecnu.needs_login():
        _resume_after_login()
    db.conn().execute("UPDATE courses SET overview_status=NULL WHERE overview_status='busy'")
    db.conn().commit()
    if config.load()["llm"].get("auto", True) and llm_ready():
        for c in db.courses():
            course_overview(c["id"])
    threading.Thread(target=_download_loop, name="relecture-download", daemon=True).start()
    threading.Thread(target=_transcribe_loop, name="relecture-transcribe", daemon=True).start()
    threading.Thread(target=_sync_loop, name="relecture-sync", daemon=True).start()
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


# Where in a recording to listen, as fractions of its length: the middle first, then spread
# over the rest. A lecture can be quiet at any one point (students writing, a video playing),
# so it counts as silent only when every point is.
LISTEN_AT = (0.5, 0.3, 0.7, 0.1, 0.9, 0.2, 0.4, 0.6, 0.8)


class Silent(RuntimeError):
    """Every camera view of the recording was read and none has sound. Getting it again
    won't change that, so the lesson is marked silent instead of failed."""


SILENT_TEXT = "这节课的录像没有声音"
# The recording has sound, but no camera has a lecture on it: speech detection found no one
# talking, or only scattered words (an empty room, a class that wasn't held). Also a silent
# lesson: nothing to read or organize.
NO_LECTURE_TEXT = "录像里没有讲课，应该没有上课"
OLD_NO_SPEECH_TEXT = "录像里没有识别到说话"

# A lecture is 150 to 300 characters a minute. Recordings of an empty room come out at under 30:
# a few words heard in the noise, or made up by the recognizer. Ones well below this are
# treated as no class.
LECTURE_CHARS_PER_MINUTE = 30


def no_lecture(segments: list[dict], lesson: dict) -> bool:
    from datetime import datetime

    try:
        minutes = (datetime.fromisoformat(lesson["end_time"]) - datetime.fromisoformat(lesson["begin_time"])).total_seconds() / 60
    except (TypeError, ValueError):
        minutes = 45
    chars = sum(len(s["text"].strip()) for s in segments)
    return chars < LECTURE_CHARS_PER_MINUTE * max(minutes, 10)


class NoLecture(RuntimeError):
    """No camera view left to try has a lecture on it."""


def mark_no_lecture(lesson_id: int) -> None:
    """The lesson has no lecture: drop whatever text it had, and organize the rest of its class
    again (its course items were taken with this lesson's text in them)."""
    db.set_lesson(lesson_id, status="silent", progress=None, error=NO_LECTURE_TEXT, audio_path=None,
                  source=None, l_text=None, p_text=None, view_rank=0, fresh=0)
    after_text(lesson_id)


def _pick_view(views: list[dict], rank: int = 0) -> dict:
    """The camera view whose audio track carries the lecture. Each view has its own track and
    usually only one has the lecturer's mic; the others are faint room audio or silence. That
    is the loudest; `rank` 1 asks for the next loudest, and so on, when the louder ones turned
    out to hold no lecture."""
    length = views[0].get("seconds") or 3300
    heard = set()  # views read successfully at least once
    for at in LISTEN_AT:
        loud = {v["url"]: media.loudness(v["url"], length * at) for v in views}
        heard |= {url for url, x in loud.items() if x > media.FAILED_DB}
        ranked = sorted(views, key=lambda v: loud[v["url"]], reverse=True)
        if loud[ranked[0]["url"]] >= media.SILENT_DB:
            if rank == 0:
                return ranked[0]
            if rank >= len(ranked) or loud[ranked[rank]["url"]] < media.SILENT_DB:
                raise NoLecture(NO_LECTURE_TEXT)
            return ranked[rank]
    # Silent only if every view could be read: an unreadable one may be the one with the mic.
    if len(heard) < len(views):
        raise RuntimeError("读取录像失败，请稍后重试")
    raise Silent(SILENT_TEXT)


def _download(lesson_id: int) -> None:
    try:
        _retrying(_fetch, lesson_id)
    except ecnu.NotLoggedIn:
        db.set_lesson(lesson_id, status="login", progress=None)
    except Silent:
        db.set_lesson(lesson_id, status="silent", progress=None, error=SILENT_TEXT)
    except NoLecture:
        mark_no_lecture(lesson_id)
    except httpx.TransportError as e:
        log.warning("%s: network error after retries: %r", lesson_id, e)
        db.set_lesson(lesson_id, status="error", error=NETWORK_ERROR)
    except Exception as e:  # keep the loop alive
        log.exception("download %s failed", lesson_id)
        db.set_lesson(lesson_id, status="error", error=str(e)[:500])


def _fetch(lesson_id: int) -> None:
    lesson = db.lesson(lesson_id)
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
        view = _pick_view(views, lesson["view_rank"])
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
        if not segments or no_lecture(segments, lesson):
            # Maybe the wrong camera: its track had sound, but not the lecturer's mic. Try the
            # next loudest; when none is left, there was no class.
            audio.unlink(missing_ok=True)
            rank = lesson["view_rank"] + 1
            if rank < len(ecnu.video_urls(lesson_id)):
                log.info("%s: no lecture on camera %d, trying the next", lesson_id, rank)
                db.set_lesson(lesson_id, status="queued", progress=None, audio_path=None, want_local=1, view_rank=rank)
                _wake_download.set()
            else:
                mark_no_lecture(lesson_id)
            return
        summary, mindmap = ecnu.platform_summary(lesson_id)
        span = window or (None, None)  # recorded so the page can say what was transcribed
        extra = {"p_summary": summary} if summary else {}
        db.set_lesson(lesson_id, status="done", progress=1, l_text=segments, source="local",
                      mindmap=mindmap, audio_path=None, l_span_start=span[0], l_span_end=span[1], **extra)
        # The transcript is what we keep; a lecture's audio is ~20 MB. On failure the audio
        # stays, so a retry skips the download.
        audio.unlink(missing_ok=True)
        after_text(lesson_id)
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
