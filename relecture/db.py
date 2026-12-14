"""SQLite storage for courses, lessons and transcripts."""

from __future__ import annotations

import hashlib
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
    overview    TEXT,                     -- JSON: the course's requirements, from all its course items
    overview_sig TEXT,                    -- the course items the overview was written from (see course_items)
    overview_status TEXT,                 -- busy | error; NULL when idle
    overview_error TEXT,
    updated_at  TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS lessons (
    id          INTEGER PRIMARY KEY,      -- platform courseId
    course_id   INTEGER NOT NULL REFERENCES courses(id),
    week        INTEGER,
    begin_time  TEXT,
    end_time    TEXT,
    has_video   INTEGER NOT NULL DEFAULT 0,
    status      TEXT NOT NULL DEFAULT 'new',   -- new | queued | audio | downloaded | model | transcribing | done | error | silent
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
    -- Each lesson can hold two versions; `source` says which one is shown, and transcript,
    -- polished, summary, summary_by and span_* above mirror it (see select()).
    p_text      TEXT,                          -- platform transcript
    p_summary   TEXT,                          -- platform summary
    p_polished  TEXT,                          -- ours: the platform transcript, corrected
    p_llm_summary TEXT,                        -- ours, for platform text the platform didn't summarise
    l_text      TEXT,                          -- our own transcript
    l_polished  TEXT,
    l_summary   TEXT,                          -- ours, from the polished local text
    l_span_start REAL,
    l_span_end  REAL,
    class_summary TEXT,                        -- JSON {overview}: the whole class, same on each of its lessons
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
                      ("polished", "TEXT"), ("ai_job", "TEXT"),
                      ("view_rank", "INTEGER NOT NULL DEFAULT 0"), ("fresh", "INTEGER NOT NULL DEFAULT 0")):
        if col not in have:
            c.execute(f"ALTER TABLE lessons ADD COLUMN {col} {decl}")
    if "p_text" not in have:
        for col, decl in (("p_text", "TEXT"), ("p_summary", "TEXT"), ("p_llm_summary", "TEXT"),
                          ("l_text", "TEXT"), ("l_polished", "TEXT"), ("l_summary", "TEXT"),
                          ("l_span_start", "REAL"), ("l_span_end", "REAL"), ("class_summary", "TEXT")):
            c.execute(f"ALTER TABLE lessons ADD COLUMN {col} {decl}")
        _split_versions(c)
    # Summaries saved before summary_by existed all came from the platform.
    c.execute("UPDATE lessons SET summary_by='platform' WHERE summary IS NOT NULL AND summary_by IS NULL")
    c.execute("UPDATE lessons SET ai_job='digest' WHERE ai_status IS NOT NULL AND ai_job IS NULL")
    # Silent recordings used to be a plain error that could be fetched again.
    c.execute("UPDATE lessons SET status='silent' WHERE status='error' AND error='这节课的录像没有声音'")
    # Our transcription of a recording with no speech in it used to be saved as an empty text.
    c.execute("""UPDATE lessons SET status='silent', error='录像里没有识别到说话', l_text=NULL, transcript=NULL,
                 source=NULL WHERE status='done' AND transcript='[]' AND (p_text IS NULL OR p_text='[]')""")
    course_cols = {r[1] for r in c.execute("PRAGMA table_info(courses)")}
    if "p_polished" not in {r[1] for r in c.execute("PRAGMA table_info(lessons)")}:
        c.execute("ALTER TABLE lessons ADD COLUMN p_polished TEXT")
    for col in ("trim INTEGER", "overview TEXT", "overview_sig TEXT", "overview_status TEXT", "overview_error TEXT"):
        if col.split()[0] not in course_cols:
            c.execute(f"ALTER TABLE courses ADD COLUMN {col}")
    c.commit()


def _split_versions(c: sqlite3.Connection) -> None:
    """Before lessons kept two versions, each had one transcript in `transcript`. Move it into
    its version's columns. Our summaries then covered a whole class with one shared overview;
    that overview becomes the class summary. A platform lesson whose platform summary was
    replaced by ours gets it back on the next import or refresh."""
    rows = c.execute("SELECT id, source, transcript, polished, summary, summary_by, span_start, span_end "
                     "FROM lessons WHERE transcript IS NOT NULL").fetchall()
    for r in rows:
        platform_summary = r["summary"] if r["summary_by"] == "platform" else None
        ours = r["summary"] if r["summary_by"] == "llm" else None
        overview = json.loads(ours).get("overview") if ours else None
        if r["source"] == "platform":
            c.execute("UPDATE lessons SET p_text=?, p_summary=? WHERE id=?", (r["transcript"], platform_summary, r["id"]))
        else:
            c.execute("UPDATE lessons SET l_text=?, l_polished=?, l_summary=?, l_span_start=?, l_span_end=?, "
                      "p_summary=? WHERE id=?",
                      (r["transcript"], r["polished"], ours, r["span_start"], r["span_end"], platform_summary, r["id"]))
        if overview:
            c.execute("UPDATE lessons SET class_summary=? WHERE id=?",
                      (json.dumps({"overview": overview}, ensure_ascii=False), r["id"]))
        _mirror(c, r["id"])


def _mirror(c: sqlite3.Connection, lesson_id: int) -> None:
    """Copy the selected version into the columns the rest of the app reads."""
    c.execute(
        """UPDATE lessons SET
             transcript = CASE source WHEN 'platform' THEN p_text ELSE l_text END,
             polished   = CASE source WHEN 'platform' THEN p_polished ELSE l_polished END,
             summary    = CASE source WHEN 'platform' THEN COALESCE(p_summary, p_llm_summary) ELSE l_summary END,
             summary_by = CASE source WHEN 'platform' THEN
                            CASE WHEN p_summary IS NOT NULL THEN 'platform'
                                 WHEN p_llm_summary IS NOT NULL THEN 'llm' END
                          ELSE CASE WHEN l_summary IS NOT NULL THEN 'llm' END END,
             span_start = CASE source WHEN 'platform' THEN NULL ELSE l_span_start END,
             span_end   = CASE source WHEN 'platform' THEN NULL ELSE l_span_end END
           WHERE id=?""",
        (lesson_id,),
    )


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


JSON_FIELDS = ("transcript", "polished", "slides", "summary", "mindmap", "points", "p_text", "p_summary", "p_polished",
               "p_llm_summary", "l_text", "l_polished", "l_summary", "class_summary")
# Writing any of these changes what the selected version shows.
VERSION_FIELDS = {"source", "p_text", "p_summary", "p_polished", "p_llm_summary", "l_text", "l_polished", "l_summary",
                  "l_span_start", "l_span_end"}


def set_lesson(lesson_id: int, **fields) -> None:
    """Update a lesson. A new transcript of either version drops what was derived from the old
    one (our polish and summary of it); a new or newly selected text also drops the whole
    class's course items and summary, which were made from the texts shown."""
    if "p_text" in fields:
        fields.setdefault("p_llm_summary", None)
        fields.setdefault("p_polished", None)
    if "l_text" in fields:
        fields.setdefault("l_polished", None)
        fields.setdefault("l_summary", None)
    for key in JSON_FIELDS:
        if key in fields and not isinstance(fields[key], (str, type(None))):
            fields[key] = json.dumps(fields[key], ensure_ascii=False)
    shown_before = None
    if fields.keys() & {"source", "p_text", "l_text"}:
        r = conn().execute("SELECT source, transcript FROM lessons WHERE id=?", (lesson_id,)).fetchone()
        shown_before = (r["source"], r["transcript"]) if r else None
    cols = ", ".join(f"{k}=?" for k in fields)
    with tx() as c:
        c.execute(
            f"UPDATE lessons SET {cols}, updated_at=CURRENT_TIMESTAMP WHERE id=?",
            (*fields.values(), lesson_id),
        )
        if fields.keys() & VERSION_FIELDS:
            _mirror(c, lesson_id)
    if shown_before is not None:
        r = conn().execute("SELECT source, transcript FROM lessons WHERE id=?", (lesson_id,)).fetchone()
        if (r["source"], r["transcript"]) != shown_before:
            class_stale(lesson_id)


def class_stale(lesson_id: int) -> None:
    """Course items and the class summary cover a whole class: when the text shown for one of
    its lessons changes, they are dropped for every lesson of the class."""
    ids = class_of(lesson_id)
    marks = ",".join("?" * len(ids))
    with tx() as c:
        c.execute(f"UPDATE lessons SET points=NULL, class_summary=NULL WHERE id IN ({marks})", ids)


def set_course_trim(course_id: int, trim: bool) -> None:
    with tx() as c:
        c.execute("UPDATE courses SET trim=? WHERE id=?", (int(trim), course_id))


def set_course(course_id: int, **fields) -> None:
    if "overview" in fields and not isinstance(fields["overview"], (str, type(None))):
        fields["overview"] = json.dumps(fields["overview"], ensure_ascii=False)
    cols = ", ".join(f"{k}=?" for k in fields)
    with tx() as c:
        c.execute(f"UPDATE courses SET {cols} WHERE id=?", (*fields.values(), course_id))


def clear_all() -> None:
    """Forget every course and lesson, with their transcripts, summaries and course items.
    Settings live in their own file and are kept."""
    with tx() as c:
        c.execute("DELETE FROM lessons")
        c.execute("DELETE FROM courses")
    # Rewrite the file so deleted text doesn't linger in free pages or the WAL.
    conn().execute("VACUUM")
    conn().execute("PRAGMA wal_checkpoint(TRUNCATE)")


def course_items(course_id: int) -> tuple[list[list[dict]], int, str]:
    """What the course overview is written from: every class with a recording, each a list of
    its lessons with their course items (all kinds, not only the ones shown); how many lessons
    have no items yet; and a fingerprint of all of it. A new lesson, or items that change after
    a re-organize or a switch of text, change the fingerprint, which marks the overview stale."""
    rows = [dict(r) for r in conn().execute(
        "SELECT id, course_id, begin_time, end_time, points, "
        "transcript IS NOT NULL AND transcript != '[]' AS has_text FROM lessons "
        "WHERE course_id=? AND has_video=1 ORDER BY begin_time", (course_id,))]
    # Only lessons with text can have items: ones not fetched yet, or with no speech in them,
    # don't hold the overview back.
    missing = sum(r["has_text"] and r["points"] is None for r in rows)
    sig = hashlib.sha1(json.dumps([[r["id"], r["points"]] for r in rows]).encode()).hexdigest()
    for r in rows:
        r["has_points"] = r["points"] is not None
        r["points"] = json.loads(r["points"]) if r["points"] else []
    return classes(rows), missing, sig


def course_terms() -> dict[str, int]:
    """How many saved courses each term has."""
    return {r[0]: r[1] for r in conn().execute(
        "SELECT term, COUNT(*) FROM courses WHERE term IS NOT NULL AND term != '' GROUP BY term")}


def courses() -> list[dict]:
    """Courses with how many classes they have and in how many every recorded period has text."""
    out = [dict(r) for r in conn().execute("SELECT * FROM courses ORDER BY term DESC, name")]
    for c in out:
        rows = lessons(c["id"])
        # Lessons fetched on their own (a new recording) that the user hasn't opened yet.
        c["fresh"] = sum(1 for l in rows if l["fresh"] and l["status"] == "done")
        # Lessons "获取" would queue: a recording, no text, not fetched or failed.
        c["to_get"] = sum(1 for l in rows if l["has_video"] and not l["has_text"] and l["status"] in ("new", "error"))
        groups = classes(rows)
        # A class whose recordings are all silent has nothing to get; it isn't counted.
        groups = [g for g in groups if not all(l["status"] == "silent" for l in g if l["has_video"])
                  or not any(l["has_video"] for l in g)]
        c["classes"] = len(groups)
        c["classes_done"] = sum(
            1 for g in groups
            if any(l["has_video"] for l in g)
            and all(l["status"] in ("done", "silent") for l in g if l["has_video"]))
    return out


def lessons(course_id: int) -> list[dict]:
    rows = conn().execute(
        """SELECT id, course_id, week, begin_time, end_time, has_video, status, progress, error,
                  platform_text, source, stage_started, fresh, span_start, span_end, ai_job, ai_status, ai_error,
                  points IS NOT NULL AS has_points, polished IS NOT NULL AS has_polished,
                  summary IS NOT NULL AS has_summary, class_summary IS NOT NULL AS has_class_summary,
                  transcript IS NOT NULL AND transcript != '[]' AS has_text,
                  p_text IS NOT NULL AS has_platform, l_text IS NOT NULL AS has_local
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
        # Before 0.7 a lesson that hit an expired login was marked failed; now it waits for login.
        c.execute("UPDATE lessons SET status='login', error=NULL WHERE status='error' AND error LIKE 'ECNU 登录已过期%'")
        # Platform imports run in memory; ones cut off by a restart go back to new.
        c.execute("""UPDATE lessons SET status=CASE WHEN transcript IS NULL THEN 'new' ELSE 'done' END
                     WHERE status='queued' AND platform_text=1 AND want_local=0""")


AI_BUSY = ("queued", "polishing", "summarizing", "digesting")


def ai_pending() -> list[int]:
    """Lessons queued for or in LLM work when the app last stopped."""
    return [r[0] for r in conn().execute(
        "SELECT id FROM lessons WHERE ai_status IN ('queued','polishing','summarizing','digesting','running')")]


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


def mark_seen(lesson_ids: list[int]) -> None:
    """The user opened these lessons: they no longer count as new."""
    with tx() as c:
        c.executemany("UPDATE lessons SET fresh=0 WHERE id=? AND fresh=1", [(i,) for i in lesson_ids])


def data_version() -> int:
    """Which one-time data fixes have run (SQLite's user_version)."""
    return conn().execute("PRAGMA user_version").fetchone()[0]


def set_data_version(v: int) -> None:
    conn().execute(f"PRAGMA user_version={int(v)}")
    conn().commit()


# ---------- search ----------
#
# A linear scan over the texts shown, kept in memory and reloaded per lesson when it changes.
# A few hundred lectures are a few MB of text; scanning them takes tens of milliseconds, and
# unlike a full-text index it finds any substring, which Chinese (no spaces between words) needs.

_texts: dict[int, tuple[str, list[tuple[float, str, str]]]] = {}  # id -> (updated_at, [(start, text, folded)])


def _searchable(lesson_id: int, updated_at: str) -> list[tuple[float, str, str]]:
    have = _texts.get(lesson_id)
    if have and have[0] == updated_at:
        return have[1]
    r = conn().execute("SELECT COALESCE(polished, transcript) AS text, points FROM lessons WHERE id=?",
                       (lesson_id,)).fetchone()
    items = [(s["start"], s["text"]) for s in json.loads(r["text"] or "[]")]
    items += [(p.get("start") or 0, p.get("text") or "") for p in json.loads(r["points"] or "[]")]
    out = [(start, text, text.casefold()) for start, text in items if text]
    _texts[lesson_id] = (updated_at, out)
    return out


def search(query: str, per_lesson: int = 5, max_lessons: int = 100) -> dict:
    """Lessons whose shown text or course items contain every word of `query` (split on
    spaces) in one passage, newest first, each with its first few passages."""
    words = [w.casefold() for w in query.split()]
    if not words:
        return {"lessons": [], "total": 0}
    rows = conn().execute(
        """SELECT l.id, l.updated_at, l.course_id, l.begin_time, l.end_time, l.week, c.name AS course, c.term
           FROM lessons l JOIN courses c ON c.id=l.course_id
           WHERE l.transcript IS NOT NULL AND l.transcript != '[]' ORDER BY l.begin_time DESC""").fetchall()
    out, total = [], 0
    for r in rows:
        hits = [(start, text) for start, text, folded in _searchable(r["id"], r["updated_at"])
                if all(w in folded for w in words)]
        if not hits:
            continue
        total += len(hits)
        if len(out) < max_lessons:
            hits.sort()
            out.append({"lesson": r["id"], "course_id": r["course_id"], "course": r["course"], "term": r["term"],
                        "begin_time": r["begin_time"], "end_time": r["end_time"], "week": r["week"],
                        "count": len(hits), "hits": [{"start": s, "text": t} for s, t in hits[:per_lesson]]})
    return {"lessons": out, "total": total}
