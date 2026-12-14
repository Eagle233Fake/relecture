"""Paths and user settings.

Everything Relecture keeps (database, login session, settings) lives in the user's
application data folder, never next to the code. API keys go to the macOS Keychain.
"""

from __future__ import annotations

import json
import os
import threading
from pathlib import Path

DATA_DIR = Path(os.environ.get("RELECTURE_DATA") or Path.home() / "Library" / "Application Support" / "Relecture")
AUDIO_DIR = DATA_DIR / "audio"
DB_PATH = DATA_DIR / "relecture.db"
SETTINGS_PATH = DATA_DIR / "settings.json"
SESSION_PATH = DATA_DIR / "ecnu-session.json"

for d in (DATA_DIR, AUDIO_DIR):
    d.mkdir(parents=True, exist_ok=True)

CHATECNU_BASE_URL = "https://chat.ecnu.edu.cn/open/api/v1"

DEFAULTS: dict = {
    "llm": {
        "base_url": CHATECNU_BASE_URL, "api_key": "", "model": "ecnu-plus",
        "auto": True,  # organize a class (polish, summaries, course items) once its text arrives
        "kinds": ["考勤", "互动", "作业", "考试", "通知"],  # which key points to look for
    },
    "asr": {
        "mode": "local",  # local | api
        "local_model": "large-v3-turbo",
        "base_url": "",
        "api_key": "",
        "model": "whisper-1",
        "trim_to_class": False,  # skip the recording's minutes outside class time
        # While the app is open, check the current term every few hours and get recordings
        # that appeared since the last check
        "auto_fetch": True,
    },
    # seen_intro: version of the course-page explainer last shown; original: show the
    # recognizer's transcript instead of the polished one; icon: the Dock icon's style (dock.STYLES)
    "ui": {"seen_intro": 0, "original": False, "icon": "macos", "shell": "web"},
}

SECRET_FIELDS = {("llm", "api_key"), ("asr", "api_key")}

_lock = threading.Lock()


# A run with its own data directory (RELECTURE_DATA, e.g. testing from source) keeps its keys
# apart: reading the installed app's item from another program makes macOS ask the user.
KEYCHAIN_SERVICE = f"Relecture ({DATA_DIR})" if os.environ.get("RELECTURE_DATA") else "Relecture"
_secrets: dict[str, str] = {}  # read from the Keychain once per run


def _secret(name: str) -> str:
    if name not in _secrets:
        try:
            import keyring

            _secrets[name] = keyring.get_password(KEYCHAIN_SERVICE, name) or ""
        except Exception:
            _secrets[name] = ""
    return _secrets[name]


def _set_secret(name: str, value: str) -> None:
    import keyring

    keyring.set_password(KEYCHAIN_SERVICE, name, value)
    _secrets[name] = value


def _read_file() -> dict:
    data = json.loads(SETTINGS_PATH.read_text()) if SETTINGS_PATH.exists() else {}
    # Older versions kept keys in this file; move them to the Keychain.
    moved = False
    for section, key in SECRET_FIELDS:
        value = data.get(section, {}).pop(key, None)
        if value:
            _set_secret(f"{section}.{key}", value)
            moved = True
    if moved:
        _write_file(data)
    return data


def _write_file(data: dict) -> None:
    SETTINGS_PATH.write_text(json.dumps(data, ensure_ascii=False, indent=2))
    os.chmod(SETTINGS_PATH, 0o600)


def load() -> dict:
    data = _read_file()
    merged = json.loads(json.dumps(DEFAULTS))
    for section, values in data.items():
        if section in merged and isinstance(values, dict):
            merged[section].update(values)
    # Before 0.4 the local model was a Hugging Face repo for mlx-whisper.
    local = merged["asr"]["local_model"]
    if "/" in local:
        merged["asr"]["local_model"] = local.rsplit("/", 1)[-1].removeprefix("whisper-")
    for section, key in SECRET_FIELDS:
        merged[section][key] = _secret(f"{section}.{key}")
    # Environment variables win, so a key can stay out of settings.json entirely.
    if os.environ.get("RELECTURE_LLM_API_KEY"):
        merged["llm"]["api_key"] = os.environ["RELECTURE_LLM_API_KEY"]
    if os.environ.get("RELECTURE_ASR_API_KEY"):
        merged["asr"]["api_key"] = os.environ["RELECTURE_ASR_API_KEY"]
    return merged


def save(patch: dict) -> dict:
    """Merge a partial update. An empty secret field means "keep the old one"."""
    with _lock:
        current = _read_file()
        for section, values in patch.items():
            if section not in DEFAULTS or not isinstance(values, dict):
                continue
            target = current.setdefault(section, {})
            for key, value in values.items():
                if key not in DEFAULTS[section]:
                    continue
                if (section, key) in SECRET_FIELDS:
                    if value:  # empty means "keep the old one"
                        _set_secret(f"{section}.{key}", value)
                    continue
                target[key] = value
        _write_file(current)
    return load()


def public_view(settings: dict) -> dict:
    """Settings safe to send to the browser: secrets replaced by a has_key flag."""
    out = json.loads(json.dumps(settings))
    for section, key in SECRET_FIELDS:
        out[section]["has_key"] = bool(out[section].pop(key))
    return out
