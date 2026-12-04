"""HTTP API and static frontend."""

from __future__ import annotations

import asyncio
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import config, db, ecnu, jobs, llm

WEB = Path(__file__).resolve().parent / "web"

app = FastAPI(title="Relecture")


@app.middleware("http")
async def _no_cache(request, call_next):
    # Local app: always serve the current frontend instead of a stale cached copy.
    response = await call_next(request)
    response.headers["Cache-Control"] = "no-cache"
    return response


@app.on_event("startup")
def _startup() -> None:
    jobs.start()


def _platform_call(fn, *args):
    try:
        return fn(*args)
    except ecnu.NotLoggedIn as e:
        raise HTTPException(401, str(e))
    except ecnu.PlatformError as e:
        raise HTTPException(502, str(e))


# ---------- account ----------

_login_task: asyncio.Task | None = None


@app.get("/api/session")
async def session():
    logged_in = await asyncio.to_thread(ecnu.check)
    return {"logged_in": logged_in, "logging_in": bool(_login_task and not _login_task.done())}


@app.post("/api/login")
async def login():
    global _login_task
    if _login_task and not _login_task.done():
        return {"started": False}
    _login_task = asyncio.create_task(asyncio.to_thread(ecnu.login))
    return {"started": True}


@app.post("/api/logout")
def logout():
    ecnu.logout()
    return {"ok": True}


# ---------- courses ----------


@app.post("/api/sync")
def sync():
    term = _platform_call(ecnu.current_term)
    courses = _platform_call(ecnu.my_courses)
    for c in courses:
        db.upsert_course(c["id"], c["name"], c["teachers"], term)
        for lesson in _platform_call(ecnu.lessons, c["id"]):
            db.upsert_lesson(lesson)
    return {"courses": len(courses)}


@app.get("/api/courses")
def courses():
    default = bool(config.load()["asr"].get("trim_to_class"))
    out = db.courses()
    for c in out:
        c["trim"] = default if c["trim"] is None else bool(c["trim"])
    return out


class CourseOptions(BaseModel):
    trim: bool


@app.put("/api/courses/{course_id}")
def update_course(course_id: int, body: CourseOptions):
    db.set_course_trim(course_id, body.trim)
    return {"ok": True}


@app.get("/api/courses/{course_id}/lessons")
def lessons(course_id: int):
    out = db.lessons(course_id)
    for l in out:
        left = jobs.remaining(l)
        l["remaining"] = round(left) if left is not None else None
    return out


@app.get("/api/queue")
def queue():
    return jobs.queue_estimate()


@app.get("/api/lessons/{lesson_id}")
def lesson(lesson_id: int):
    d = db.lesson(lesson_id)
    if not d:
        raise HTTPException(404)
    d.pop("audio_path", None)
    d["points"] = _shown(d["points"])
    return d


@app.get("/api/lessons/{lesson_id}/transcript.txt", response_class=PlainTextResponse)
def transcript_txt(lesson_id: int, original: bool = False):
    """The polished text when there is one, unless `original` asks for the recognizer's."""
    d = db.lesson(lesson_id)
    if not d or not d["transcript"]:
        raise HTTPException(404)
    segments = d["transcript"] if original or not d["polished"] else d["polished"]
    return "\n".join(f"[{_ts(s['start'])}] {s['text']}" for s in segments)


class Ids(BaseModel):
    ids: list[int]
    local: bool = False  # transcribe ourselves even when the platform has a transcript


@app.post("/api/transcribe")
def transcribe(body: Ids):
    jobs.enqueue(body.ids, local=body.local)
    return {"queued": len(body.ids)}


@app.post("/api/polish")
def polish(body: Ids):
    return {"queued": jobs.enqueue_ai(body.ids, "polish")}


@app.post("/api/points")
def points(body: Ids):
    """Course items (and a summary where the platform has none); polishes first if needed."""
    return {"queued": jobs.enqueue_ai(body.ids, "digest")}


def _shown(points: list[dict] | None) -> list[dict] | None:
    """Points of the kinds chosen in settings."""
    if points is None:
        return None
    kinds = set(config.load()["llm"].get("kinds") or [])
    return [p for p in points if p["kind"] in kinds]


@app.get("/api/courses/{course_id}/points")
def course_points(course_id: int):
    out = db.course_points(course_id)
    for l in out:
        l["points"] = _shown(l["points"])
    return out


@app.post("/api/courses/{course_id}/refresh")
def refresh_course(course_id: int):
    """Pick up transcripts the platform produced since the last sync."""
    return {"changed": _platform_call(jobs.refresh_platform_flags, db.lessons(course_id))}


# ---------- settings ----------


@app.get("/api/settings")
def get_settings():
    return config.public_view(config.load())


@app.put("/api/settings")
def put_settings(patch: dict):
    return config.public_view(config.save(patch))


@app.post("/api/settings/test-llm")
def test_llm():
    try:
        return {"reply": llm.ping(config.load())}
    except Exception as e:
        raise HTTPException(400, str(e)[:300])


# ---------- frontend ----------

app.mount("/static", StaticFiles(directory=WEB), name="static")


@app.get("/")
def index():
    return FileResponse(WEB / "index.html")


def _ts(sec: float) -> str:
    sec = int(sec)
    return f"{sec // 3600:02d}:{sec % 3600 // 60:02d}:{sec % 60:02d}"
