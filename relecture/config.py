"""Paths and user settings. Settings live in data/settings.json, never in the repo."""

from __future__ import annotations

import json
import os
import threading
from pathlib import Path

DATA_DIR = Path(os.environ.get("RELECTURE_DATA", Path(__file__).resolve().parent.parent / "data"))
AUDIO_DIR = DATA_DIR / "audio"
BROWSER_DIR = DATA_DIR / "browser"
DB_PATH = DATA_DIR / "relecture.db"
SETTINGS_PATH = DATA_DIR / "settings.json"
SESSION_PATH = DATA_DIR / "ecnu-session.json"

for d in (DATA_DIR, AUDIO_DIR, BROWSER_DIR):
    d.mkdir(parents=True, exist_ok=True)

CHATECNU_BASE_URL = "https://chat.ecnu.edu.cn/open/api/v1"

DEFAULTS: dict = {
    "llm": {"base_url": CHATECNU_BASE_URL, "api_key": "", "model": "ecnu-plus"},
    "asr": {
        "mode": "local",  # local | api
        "local_model": "mlx-community/whisper-large-v3-turbo",
        "base_url": "",
        "api_key": "",
        "model": "whisper-1",
    },
}

SECRET_FIELDS = {("llm", "api_key"), ("asr", "api_key")}

_lock = threading.Lock()


def load() -> dict:
    data = json.loads(SETTINGS_PATH.read_text()) if SETTINGS_PATH.exists() else {}
    merged = json.loads(json.dumps(DEFAULTS))
    for section, values in data.items():
        if section in merged and isinstance(values, dict):
            merged[section].update(values)
    # Environment variables win, so a key can stay out of settings.json entirely.
    if os.environ.get("RELECTURE_LLM_API_KEY"):
        merged["llm"]["api_key"] = os.environ["RELECTURE_LLM_API_KEY"]
    if os.environ.get("RELECTURE_ASR_API_KEY"):
        merged["asr"]["api_key"] = os.environ["RELECTURE_ASR_API_KEY"]
    return merged


def save(patch: dict) -> dict:
    """Merge a partial update. An empty secret field means "keep the old one"."""
    with _lock:
        current = json.loads(SETTINGS_PATH.read_text()) if SETTINGS_PATH.exists() else {}
        for section, values in patch.items():
            if section not in DEFAULTS or not isinstance(values, dict):
                continue
            target = current.setdefault(section, {})
            for key, value in values.items():
                if key not in DEFAULTS[section]:
                    continue
                if (section, key) in SECRET_FIELDS and not value:
                    continue
                target[key] = value
        SETTINGS_PATH.write_text(json.dumps(current, ensure_ascii=False, indent=2))
        os.chmod(SETTINGS_PATH, 0o600)
    return load()


def public_view(settings: dict) -> dict:
    """Settings safe to send to the browser: secrets replaced by a has_key flag."""
    out = json.loads(json.dumps(settings))
    for section, key in SECRET_FIELDS:
        out[section]["has_key"] = bool(out[section].pop(key))
    return out
