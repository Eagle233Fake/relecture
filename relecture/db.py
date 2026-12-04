"""SQLite storage for courses, lessons and transcripts."""

from __future__ import annotations

import json
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime

from .config import DB_PATH

SCHEMA = """
CREATE TABLE IF NOT EXISTS courses (
    id          INTEGER PRIMARY KEY,      -- platform teclId
    source      TEXT NOT NULL DEFAULT 'ecnu',
    name        TEXT NOT NULL,
    teachers    TEXT,
    term        TEXT,
    trim        INTEGER,                  -- transcribe only class time; NULL = follow settings
    updated_at  TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS lessons (
    id          INTEGER PRIMARY KEY,      -- platform courseId
    course_id   INTEGER NOT NULL REFERENCES courses(id),
    week        INTEGER,
    begin_time  TEXT,
    end_time    TEXT,
    has_video   INTEGER NOT NULL DEFAULT 0,
    status      TEXT NOT NULL DEFAULT 'new',   -- new | queued | audio | downloaded | model | transcribing | done | error
    progress    REAL,
    error       TEXT,
    audio_path  TEXT,
    transcript  TEXT,                          -- JSON: [{start, end, text}]
    slides      TEXT,                          -- JSON: [{t, image, text}]
    platform_text INTEGER NOT NULL DEFAULT 0,  -- platform already has a transcript
    source      TEXT,                          -- platform | local
    summary     TEXT,                          -- JSON: {overview, sections:[{title, content, start, end}]}
    mindmap     TEXT,                          -- JSON: platform mind map nodes
    want_local  INTEGER NOT NULL DEFAULT 0,    -- transcribe ourselves even if the platform has text
    stage_started REAL,                        -- unix time the current download/transcription began
    points      TEXT,                          -- JSON: [{kind, start, text}] from the LLM
    summary_by  TEXT,                          -- platform | llm
    polished    TEXT,                          -- JSON: transcript with LLM-corrected text, same timings
    ai_job      TEXT,                          -- polish | digest: what the LLM lane was asked to do
    ai_status   TEXT,                          -- queued | polishing | digesting | error; NULL when idle
    ai_error    TEXT,
    span_start  REAL,                          -- part of the recording our transcription covered,
    span_end    REAL,                          --   in seconds; NULL = the whole recording
    updated_at  TEXT DEFAULT CURRENT_TIMESTAMP
);
"""

_local = threading.local()


def conn() -> sqlite3.Connection:
    c = getattr(_local, "conn", None)
    if c is None:
        c = sqlite3.connect(DB_PATH, check_same_thread=False)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA journal_mode=WAL")
        c.executescript(SCHEMA)
        _migrate(c)
        _local.conn = c
    return c


def _migrate(c: sqlite3.Connection) -> None:
    have = {r[1] for r in c.execute("PRAGMA table_info(lessons)")}
    for col, decl in (("platform_text", "INTEGER NOT NULL DEFAULT 0"), ("source", "TEXT"),
                      ("summary", "TEXT"), ("mindmap", "TEXT"),
                      ("want_local", "INTEGER NOT NULL DEFAULT 0"), ("stage_started", "REAL"),
                      ("span_start", "REAL"), ("span_end", "REAL"), ("points", "TEXT"),
                      ("summary_by", "TEXT"), ("ai_status", "TEXT"), ("ai_error", "TEXT"),
                      ("polished", "TEXT"), ("ai_job", "TEXT")):
        if col not in have:
            c.execute(f"ALTER TABLE lessons ADD COLUMN {col} {decl}")
    # Summaries saved before summary_by existed all came from the platform.
    c.execute("UPDATE lessons SET summary_by='platform' WHERE summary IS NOT NULL AND summary_by IS NULL")
    c.execute("UPDATE lessons SET ai_job='digest' WHERE ai_status IS NOT NULL AND ai_job IS NULL")
    if "trim" not in {r[1] for r in c.execute("PRAGMA table_info(courses)")}:
        c.execute("ALTER TABLE courses ADD COLUMN trim INTEGER")
    c.commit()


@contextmanager
def tx():
    c = conn()
    try:
        yield c
        c.commit()
    except Exception:
        c.rollback()
        raise


def upsert_course(course_id: int, name: str, teachers: list[str], term: str) -> None:
    with tx() as c:
        c.execute(
            """INSERT INTO courses(id, name, teachers, term) VALUES(?,?,?,?)
               ON CONFLICT(id) DO UPDATE SET name=excluded.name, teachers=excluded.teachers,
               term=excluded.term, updated_at=CURRENT_TIMESTAMP""",
            (course_id, name, "、".join(teachers), term),
        )


def upsert_lesson(lesson: dict) -> None:
    with tx() as c:
        c.execute(
            """INSERT INTO lessons(id, course_id, week, begin_time, end_time, has_video, platform_text)
               VALUES(:id, :course_id, :week, :begin_time, :end_time, :has_video, :platform_text)
               ON CONFLICT(id) DO UPDATE SET week=excluded.week, begin_time=excluded.begin_time,
               end_time=excluded.end_time, has_video=excluded.has_video,
               platform_text=excluded.platform_text""",
            lesson,
        )


JSON_FIELDS = ("transcript", "polished", "slides", "summary", "mindmap", "points")


def set_lesson(lesson_id: int, **fields) -> None:
    new_text = "transcript" in fields
    if new_text:
        fields.setdefault("polished", None)  # a new transcript needs polishing again
    for key in JSON_FIELDS:
        if key in fields and not isinstance(fields[key], (str, type(None))):
            fields[key] = json.dumps(fields[key], ensure_ascii=False)
    cols = ", ".join(f"{k}=?" for k in fields)
    with tx() as c:
        c.execute(
            f"UPDATE lessons SET {cols}, updated_at=CURRENT_TIMESTAMP WHERE id=?",
            (*fields.values(), lesson_id),
        )
    if new_text:
        _class_stale(lesson_id)


def _class_stale(lesson_id: int) -> None:
    """Course items and our summary cover a whole class; when one lesson's transcript changes
    they are dropped for every lesson of the class, so the class counts as not extracted.
    Platform summaries belong to their own lesson and stay."""
    ids = class_of(lesson_id)
    marks = ",".join("?" * len(ids))
    with tx() as c:
        c.execute(
            f"""UPDATE lessons SET points=NULL,
                   summary=CASE WHEN summary_by='llm' THEN NULL ELSE summary END,
                   summary_by=CASE WHEN summary_by='llm' THEN NULL ELSE summary_by END
                WHERE id IN ({marks})""",
            ids,
        )


def set_course_trim(course_id: int, trim: bool) -> None:
    with tx() as c:
        c.execute("UPDATE courses SET trim=? WHERE id=?", (int(trim), course_id))


def courses() -> list[dict]:
    rows = conn().execute(
        """SELECT c.*, COUNT(l.id) AS lessons,
                  SUM(l.status='done') AS transcribed
           FROM courses c LEFT JOIN lessons l ON l.course_id=c.id
           GROUP BY c.id ORDER BY c.term DESC, c.name"""
    ).fetchall()
    return [dict(r) for r in rows]


def lessons(course_id: int) -> list[dict]:
    rows = conn().execute(
        """SELECT id, course_id, week, begin_time, end_time, has_video, status, progress, error,
                  platform_text, source, stage_started, span_start, span_end, ai_job, ai_status, ai_error,
                  points IS NOT NULL AS has_points, polished IS NOT NULL AS has_polished
           FROM lessons WHERE course_id=? ORDER BY begin_time""",
        (course_id,),
    ).fetchall()
    return [dict(r) for r in rows]


# The platform lists each 45-minute period as its own lesson with its own recording. Periods
# of a course on the same day with only a break between them are one class: they are shown,
# summarised and searched for course items together. Transcription stays per period.
CLASS_BREAK = 30 * 60  # seconds; a longer gap starts another class


def _gap(prev: dict, nxt: dict) -> float | None:
    try:
        return (datetime.fromisoformat(nxt["begin_time"]) - datetime.fromisoformat(prev["end_time"])).total_seconds()
    except (TypeError, ValueError):
        return None


def classes(rows: list[dict]) -> list[list[dict]]:
    """Group a course's lessons into classes, in time order."""
    out: list[list[dict]] = []
    for r in sorted(rows, key=lambda r: r["begin_time"] or ""):
        last = out[-1][-1] if out else None
        gap = _gap(last, r) if last else None
        if last and r["course_id"] == last["course_id"] and gap is not None and 0 <= gap <= CLASS_BREAK \
                and r["begin_time"][:10] == last["end_time"][:10]:
            out[-1].append(r)
        else:
            out.append([r])
    return out


def cuts(lessons: list[dict]) -> list[float | None]:
    """Where each lesson's own part of its recording ends, in seconds, given the lessons of a
    class that have text. A recording runs about 55 minutes but the next period starts 50
    minutes after this one, and its recording begins with the same last minutes; those belong
    to the next lesson. None for the last lesson, or when times are missing."""
    out: list[float | None] = []
    for a, b in zip(lessons, lessons[1:] + [None]):
        try:
            out.append((datetime.fromisoformat(b["begin_time"]) - datetime.fromisoformat(a["begin_time"])).total_seconds()
                       if b else None)
        except (TypeError, ValueError):
            out.append(None)
    return out


def layout(lessons: list[dict], texts: list[list[dict]]) -> tuple[list[list[dict]], list[float] | None]:
    """The lessons' texts cut to their own part of the recording, and when each lesson starts
    in seconds from the first (None when times are missing)."""
    cut = cuts(lessons)
    parts = [t if c is None else [s for s in t if s["start"] < c] for t, c in zip(texts, cut)]
    starts: list[float] | None = [0.0]
    for c in cut[:-1]:
        starts = None if c is None or starts is None else starts + [starts[-1] + c]
    return parts, starts


def class_of(lesson_id: int) -> list[int]:
    """Ids of the lessons in the class this lesson belongs to, in time order."""
    r = conn().execute("SELECT course_id FROM lessons WHERE id=?", (lesson_id,)).fetchone()
    if not r:
        return []
    for group in classes(lessons(r[0])):
        ids = [l["id"] for l in group]
        if lesson_id in ids:
            return ids
    return [lesson_id]


def lesson(lesson_id: int) -> dict | None:
    r = conn().execute(
        """SELECT l.*, c.name AS course_name, c.trim AS course_trim FROM lessons l
           JOIN courses c ON c.id=l.course_id WHERE l.id=?""",
        (lesson_id,),
    ).fetchone()
    if not r:
        return None
    d = dict(r)
    for key in JSON_FIELDS:
        d[key] = json.loads(d[key]) if d[key] else None
    return d


def reset_stuck() -> None:
    """Jobs interrupted by a restart go back to where they can resume."""
    with tx() as c:
        c.execute("UPDATE lessons SET status='queued', progress=NULL WHERE status='audio'")
        c.execute(
            """UPDATE lessons SET status=CASE WHEN audio_path IS NULL THEN 'queued' ELSE 'downloaded' END,
               progress=NULL WHERE status IN ('model','transcribing')"""
        )
        # Platform imports run in memory; ones cut off by a restart go back to new.
        c.execute("UPDATE lessons SET status='new' WHERE status='queued' AND platform_text=1 AND want_local=0")


AI_BUSY = ("queued", "polishing", "digesting")


def ai_pending() -> list[tuple[int, str]]:
    """Lessons queued for or in LLM work when the app last stopped, with the job asked for."""
    return [(r[0], r[1] or "digest") for r in conn().execute(
        "SELECT id, ai_job FROM lessons WHERE ai_status IN ('queued','polishing','digesting','running')")]


def course_points(course_id: int) -> list[dict]:
    """Lessons with course items, each with its place in its class ("part" of "parts")."""
    place = {l["id"]: (i, len(g)) for g in classes(lessons(course_id)) for i, l in enumerate(g)}
    rows = conn().execute(
        """SELECT id, begin_time, end_time, week, points FROM lessons
           WHERE course_id=? AND points IS NOT NULL ORDER BY begin_time""",
        (course_id,),
    ).fetchall()
    return [{**dict(r), "points": json.loads(r["points"]), "part": place.get(r["id"], (0, 1))[0],
             "parts": place.get(r["id"], (0, 1))[1]} for r in rows]


def next_to_download() -> int | None:
    r = conn().execute(
        """SELECT id FROM lessons WHERE status='queued' AND (platform_text=0 OR want_local=1)
           ORDER BY updated_at LIMIT 1"""
    ).fetchone()
    return r[0] if r else None


def active() -> list[dict]:
    """Lessons waiting for or going through download and our own transcription."""
    rows = conn().execute(
        """SELECT id, status, progress, stage_started FROM lessons
           WHERE status IN ('queued','audio','downloaded','model','transcribing')
             AND (platform_text=0 OR want_local=1)"""
    ).fetchall()
    return [dict(r) for r in rows]


def previous_end(course_id: int, begin_time: str) -> str | None:
    """When the course's previous lesson ended, if it was earlier the same day."""
    r = conn().execute(
        """SELECT MAX(end_time) FROM lessons WHERE course_id=? AND end_time<=?
           AND substr(end_time,1,10)=substr(?,1,10)""",
        (course_id, begin_time, begin_time),
    ).fetchone()
    return r[0] if r else None


def count_downloaded() -> int:
    return conn().execute("SELECT COUNT(*) FROM lessons WHERE status='downloaded'").fetchone()[0]


def next_downloaded() -> int | None:
    r = conn().execute("SELECT id FROM lessons WHERE status='downloaded' ORDER BY updated_at LIMIT 1").fetchone()
    return r[0] if r else None
