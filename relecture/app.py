"""HTTP API and static frontend."""

from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import config, db, dock, ecnu, jobs, llm, native, slides, transfer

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
    if _login_task and not _login_task.done():
        # Checking would try a silent refresh in a hidden window while the user is signing in
        # in the visible one; leaving the SSO pages mid-exchange can undo their login.
        return {"logged_in": False, "logging_in": True}
    try:
        return {"logged_in": await asyncio.to_thread(ecnu.check), "logging_in": False}
    except httpx.HTTPError:
        return {"logged_in": False, "logging_in": False, "offline": True}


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


@app.post("/api/clear")
async def clear():
    if (_login_task and not _login_task.done()) or jobs.busy():
        raise HTTPException(409, "还有课在获取或整理，等它们结束再清除")
    await asyncio.to_thread(jobs.clear_all)
    return {"ok": True}


@app.get("/api/export")
async def export_data():
    data = await asyncio.to_thread(transfer.export)
    name = f"Relecture-{time.strftime('%Y-%m-%d')}.relecture"
    return Response(data, media_type="application/zip", headers={"Content-Disposition": f'attachment; filename="{name}"'})


@app.post("/api/import")
async def import_data(request: Request):
    if (_login_task and not _login_task.done()) or jobs.busy():
        raise HTTPException(409, "还有课在获取或整理，等它们结束再导入")
    body = await request.body()
    try:
        pending = await asyncio.to_thread(transfer.import_, body)
    except transfer.BadFile as e:
        raise HTTPException(400, str(e))
    if jobs.llm_ready():
        jobs.organize(pending)
    return {"ok": True, "courses": len(db.courses())}


# ---------- courses ----------


class SyncBody(BaseModel):
    term: str | None = None  # e.g. 2025-2026-1; the current term when left out


@app.post("/api/sync")
def sync(body: SyncBody | None = None):
    terms = _platform_call(ecnu.terms)
    want = body.term if body and body.term else None
    term = next((t for t in terms if (t["code"] == want if want else t["current"])), None)
    if term is None:
        raise HTTPException(404, "课程平台上没有这个学期")
    if term["current"]:
        courses = _platform_call(ecnu.my_courses)
    else:
        courses = _platform_call(ecnu.term_courses, term)
    n = 0
    for c in courses:
        lessons = _platform_call(ecnu.lessons, c["id"])
        # The platform deletes recordings after a while; a past course with none left is skipped.
        if not lessons and not term["current"]:
            continue
        db.upsert_course(c["id"], c["name"], c["teachers"], term["code"])
        for lesson in lessons:
            db.upsert_lesson(lesson)
        n += 1
    return {"courses": n, "listed": len(courses), "term": term["code"]}


@app.get("/api/terms")
def terms():
    """Terms to choose from: the platform's, plus any the saved courses belong to. Works
    offline from the saved courses alone."""
    saved = db.course_terms()
    try:
        live = ecnu.terms() if ecnu.has_session() else []
    except Exception:
        live = []
    out = {t["code"]: {"code": t["code"], "current": t["current"]} for t in live}
    for code in saved:
        out.setdefault(code, {"code": code, "current": False})
    for t in out.values():
        t["name"] = ecnu.term_name(t["code"])
        t["courses"] = saved.get(t["code"], 0)
    return sorted(out.values(), key=lambda t: t["code"], reverse=True)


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
    """Lessons in time order; `cls` is the first lesson of the class each belongs to."""
    out = []
    for group in db.classes(db.lessons(course_id)):
        for l in group:
            left = jobs.remaining(l)
            out.append({**l, "cls": group[0]["id"], "remaining": round(left) if left is not None else None})
    return out


@app.get("/api/queue")
def queue():
    return jobs.queue_estimate()


def _lesson(lesson_id: int) -> dict:
    d = db.lesson(lesson_id)
    if not d:
        raise HTTPException(404)
    d.pop("audio_path", None)
    # The shown version is in transcript/polished/summary; the stored copies stay here.
    d["has_platform"], d["has_local"] = d["p_text"] is not None, d["l_text"] is not None
    for k in ("p_text", "p_summary", "p_polished", "p_llm_summary", "l_text", "l_polished", "l_summary"):
        d.pop(k, None)
    d["points"] = _shown(d["points"])
    return d


@app.get("/api/lessons/{lesson_id}")
def lesson(lesson_id: int):
    return _lesson(lesson_id)


@app.get("/api/lessons/{lesson_id}/class")
def lesson_class(lesson_id: int):
    """Every lesson of the class this one belongs to, in time order."""
    return [_lesson(i) for i in db.class_of(lesson_id) or [lesson_id]]


@app.get("/api/lessons/{lesson_id}/slides")
def class_slides(lesson_id: int):
    """The class's slide snapshots, each slide once, downloaded on first view."""
    return [{k: v for k, v in s.items() if k != "file"} for s in slides.class_slides(lesson_id)]


@app.get("/api/lessons/{lesson_id}/slides.pdf")
def class_slides_pdf(lesson_id: int):
    found = slides.class_slides(lesson_id)
    if not found:
        raise HTTPException(404, "这次课没有课件截图")
    return Response(slides.pdf([s["file"] for s in found]), media_type="application/pdf")


@app.get("/api/slides/{lesson_id}/{name}.jpg")
def slide_image(lesson_id: int, name: str):
    p = slides.path(lesson_id, name)
    if not p:
        raise HTTPException(404)
    return FileResponse(p, media_type="image/jpeg", headers={"Cache-Control": "max-age=31536000, immutable"})


@app.get("/api/lessons/{lesson_id}/transcript.txt", response_class=PlainTextResponse)
def transcript_txt(lesson_id: int, original: bool = False):
    """The whole class's text: polished where there is some, unless `original` asks for the
    recognizer's. Each period is headed when there are several."""
    parts = [d for d in map(db.lesson, db.class_of(lesson_id)) if d and d["transcript"]]
    if not parts:
        raise HTTPException(404)
    texts, _ = db.layout(parts, [d["transcript"] if original or not d["polished"] else d["polished"] for d in parts])
    out = []
    for d, segments in zip(parts, texts):
        if len(parts) > 1:
            out.append(f"{'' if not out else chr(10)}# {(d['begin_time'] or '')[11:16]}")
        out += [f"[{_ts(s['start'])}] {s['text']}" for s in segments]
    return "\n".join(out)


class Ids(BaseModel):
    ids: list[int]
    local: bool = False  # transcribe ourselves even when the platform has a transcript


@app.post("/api/transcribe")
def transcribe(body: Ids):
    jobs.enqueue(body.ids, local=body.local)
    return {"queued": len(body.ids)}


class OrganizeBody(BaseModel):
    ids: list[int]
    redo: bool = False


@app.post("/api/organize")
def organize(body: OrganizeBody):
    """Polish, summarise and extract course items for the classes these lessons belong to,
    doing what is missing (or, with `redo`, writing summaries and items again)."""
    return {"queued": jobs.organize(body.ids, redo=body.redo)}


class Version(BaseModel):
    source: str


@app.post("/api/lessons/{lesson_id}/use")
def use_version(lesson_id: int, body: Version):
    """Show the platform's or our own transcript for this lesson, getting it first if needed."""
    if body.source not in ("platform", "local"):
        raise HTTPException(400)
    l = db.lesson(lesson_id)
    if not l:
        raise HTTPException(404)
    if body.source == "platform" and not l["platform_text"]:
        raise HTTPException(400, "平台没有这节课的文字稿")
    return {"result": jobs.use_version(lesson_id, body.source)}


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


@app.get("/api/courses/{course_id}/overview")
def course_overview(course_id: int):
    """The course overview, whether it may be out of date, and how many classes still lack
    course items."""
    r = db.conn().execute("SELECT overview, overview_sig, overview_status, overview_error FROM courses WHERE id=?",
                          (course_id,)).fetchone()
    if not r:
        raise HTTPException(404)
    classes, missing, sig = db.course_items(course_id)
    overview = json.loads(r["overview"]) if r["overview"] else None
    if overview:
        begin = {l["id"]: l["begin_time"] for g in classes for l in g}
        for k in llm.COURSE_KEYS:
            for item in overview.get(k, []):
                for ref in item["refs"]:
                    ref["begin_time"] = begin.get(ref["lesson"])
    return {"overview": overview, "status": r["overview_status"], "error": r["overview_error"],
            "stale": bool(overview) and (missing > 0 or sig != r["overview_sig"]),
            "missing": sum(any(l["has_text"] and not l["has_points"] for l in g) for g in classes),
            "ready": not missing and any(l["has_points"] for g in classes for l in g)}


@app.post("/api/courses/{course_id}/overview")
def make_course_overview(course_id: int):
    if not jobs.llm_ready():
        raise HTTPException(400, "没有填大模型的地址或 Key")
    return {"queued": jobs.course_overview(course_id, force=True)}


@app.post("/api/courses/{course_id}/refresh")
def refresh_course(course_id: int):
    """Pick up transcripts the platform produced since the last sync."""
    return {"changed": _platform_call(jobs.refresh_platform_flags, db.lessons(course_id))}


# ---------- settings ----------


@app.get("/api/settings")
def get_settings():
    return {**config.public_view(config.load()), "glass_available": native.offered()}


@app.put("/api/settings")
def put_settings(patch: dict):
    saved = config.save(patch)
    if "icon" in (patch.get("ui") or {}):
        dock.apply(saved["ui"]["icon"])
    if "shell" in (patch.get("ui") or {}):
        native.apply(saved["ui"]["shell"])
    return config.public_view(saved)


@app.post("/api/settings/test-llm")
def test_llm():
    try:
        return {"reply": llm.ping(config.load())}
    except Exception as e:
        raise HTTPException(400, str(e)[:300])


@app.get("/api/settings/ecnu-models")
def ecnu_models():
    try:
        return llm.ecnu_models()
    except Exception:
        return []


# ---------- frontend ----------

app.mount("/static", StaticFiles(directory=WEB), name="static")


@app.get("/")
def index():
    return FileResponse(WEB / "index.html")


def _ts(sec: float) -> str:
    sec = int(sec)
    return f"{sec // 3600:02d}:{sec % 3600 // 60:02d}:{sec % 60:02d}"
