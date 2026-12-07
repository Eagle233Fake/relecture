"""Move everything to another Mac: one file with the courses, transcripts, organized results and
settings.

Left out on purpose: API keys (in the Keychain, typed again on the other Mac), the platform
login, downloaded audio, cached slide images and the speech model. Importing replaces this
Mac's courses with the file's.
"""
from __future__ import annotations

import io
import json
import sqlite3
import tempfile
import time
import zipfile
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

from . import config, db

KIND = "relecture-transfer"
RUNNING = ("queued", "login", "audio", "downloaded", "model", "transcribing")


class BadFile(ValueError):
    pass


def _version() -> str:
    try:
        return version("relecture")
    except PackageNotFoundError:
        return ""


def export() -> bytes:
    with tempfile.TemporaryDirectory() as tmp:
        copy = Path(tmp) / "relecture.db"
        # A consistent, compacted snapshot, even while jobs write.
        db.conn().execute("VACUUM INTO ?", (str(copy),))
        settings = json.loads(config.SETTINGS_PATH.read_text()) if config.SETTINGS_PATH.exists() else {}
        for section, key in config.SECRET_FIELDS:
            settings.get(section, {}).pop(key, None)
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("manifest.json", json.dumps(
                {"kind": KIND, "version": _version(), "exported_at": time.strftime("%Y-%m-%d %H:%M:%S")}))
            z.write(copy, "relecture.db")
            z.writestr("settings.json", json.dumps(settings, ensure_ascii=False, indent=2))
    return buf.getvalue()


def _read(data: bytes) -> tuple[Path, dict, tempfile.TemporaryDirectory]:
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
        manifest = json.loads(z.read("manifest.json"))
    except (zipfile.BadZipFile, KeyError, ValueError):
        raise BadFile("这不是 Relecture 导出的文件")
    if manifest.get("kind") != KIND:
        raise BadFile("这不是 Relecture 导出的文件")
    tmp = tempfile.TemporaryDirectory()
    path = Path(tmp.name) / "relecture.db"
    path.write_bytes(z.read("relecture.db"))
    try:
        c = sqlite3.connect(path)
        tables = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        c.close()
    except sqlite3.DatabaseError:
        tables = set()
    if not {"courses", "lessons"} <= tables:
        tmp.cleanup()
        raise BadFile("文件已损坏，读不出课程")
    settings = json.loads(z.read("settings.json")) if "settings.json" in z.namelist() else {}
    return path, settings, tmp


def import_(data: bytes) -> list[int]:
    """Replace this Mac's courses with the file's. Returns the lessons that were waiting to be
    organized, for the caller to queue again."""
    path, settings, tmp = _read(data)
    try:
        src = sqlite3.connect(path)
        src.backup(db.conn())
        src.close()
    finally:
        tmp.cleanup()
    c = db.conn()
    db._migrate(c)  # the file may come from an older version
    # Work that was under way on the other Mac starts over here: its audio didn't come along.
    marks = ",".join("?" * len(RUNNING))
    c.execute(f"""UPDATE lessons SET status=CASE WHEN transcript IS NULL THEN 'new' ELSE 'done' END,
                  progress=NULL, audio_path=NULL, want_local=0, error=NULL WHERE status IN ({marks})""", RUNNING)
    c.execute("UPDATE lessons SET audio_path=NULL")
    c.execute("UPDATE courses SET overview_status=NULL WHERE overview_status='busy'")
    c.commit()
    pending = db.ai_pending()
    for lid in pending:
        db.set_lesson(lid, ai_status=None)
    c.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    if settings:
        config.save(settings)
    return pending
