"""Persisted application settings (portable-aware)."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

APP_NAME = "FREEIDM"

DEFAULTS: dict[str, Any] = {
    # paths
    "download_dir": str(Path.home() / "Downloads" / APP_NAME),
    "categorize": True,                 # sort into Video/ Audio/ Archives/ Documents/
    "filename_template": "%(title)s [%(id)s].%(ext)s",
    # Windows still caps most paths at 260 characters. TikTok and Shorts
    # captions routinely run past 200, so trim the name rather than let the
    # whole download fail at the last moment on a long title.
    "trim_filenames": 120,

    # engine
    "max_concurrent": 3,
    "connections": 8,                   # segments per direct download
    "speed_limit_kb": 0,                # 0 = unlimited, global
    "retries": 10,

    # media defaults
    "default_quality": "1080",          # 144|240|360|480|720|1080|1440|2160|best
    "merge_format": "mp4",              # mp4 up to 1080p, mkv above (auto-switched)
    "audio_format": "mp3",
    "audio_quality": "0",               # 0 = best VBR

    # the cheap premium wins
    "sponsorblock": True,
    "sponsorblock_categories": "sponsor,selfpromo,interaction",
    "subtitles": True,
    "subtitle_langs": "en",
    "embed_subtitles": True,
    "embed_metadata": True,
    "embed_thumbnail": True,
    "embed_chapters": True,

    # behaviour
    "clipboard_watch": True,
    "cookies_browser": "",              # "" | chrome | edge | firefox | brave
    "proxy": "",
    "close_to_tray": True,              # X hides to tray instead of quitting
    "notify_on_complete": True,
    "window": {},                       # last size/position
}

CATEGORIES = {
    "Video": {".mp4", ".mkv", ".webm", ".avi", ".mov", ".flv", ".m4v", ".ts"},
    "Audio": {".mp3", ".m4a", ".opus", ".flac", ".wav", ".ogg", ".aac"},
    "Archives": {".zip", ".rar", ".7z", ".tar", ".gz", ".bz2", ".xz", ".iso"},
    "Documents": {".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".epub", ".txt"},
    "Programs": {".exe", ".msi", ".apk", ".dmg", ".deb", ".rpm"},
}


def _portable_root() -> Path | None:
    """If a `portable.txt` sits beside the app, keep all state local.

    When frozen this must be the folder holding the .exe - _MEIPASS is a
    temporary extraction directory that is wiped on exit, so settings
    written there would vanish every run.
    """
    if getattr(sys, "frozen", False):
        base = Path(sys.executable).resolve().parent
    else:
        base = Path(__file__).resolve().parent.parent
    if (base / "portable.txt").exists():
        return base
    return None


def config_dir() -> Path:
    root = _portable_root()
    if root:
        return root / "data"
    appdata = os.environ.get("APPDATA")
    base = Path(appdata) if appdata else Path.home() / ".config"
    return base / APP_NAME


class Settings:
    def __init__(self) -> None:
        self.dir = config_dir()
        self.dir.mkdir(parents=True, exist_ok=True)
        self.path = self.dir / "settings.json"
        self._data: dict[str, Any] = dict(DEFAULTS)
        self.load()

    def load(self) -> None:
        if self.path.exists():
            try:
                stored = json.loads(self.path.read_text(encoding="utf-8"))
                if isinstance(stored, dict):
                    self._data.update(stored)
            except (json.JSONDecodeError, OSError):
                pass  # corrupt settings should never block startup
        Path(self._data["download_dir"]).mkdir(parents=True, exist_ok=True)

    def save(self) -> None:
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self._data, indent=2), encoding="utf-8")
        tmp.replace(self.path)

    def get(self, key: str, default: Any = None) -> Any:
        return self._data.get(key, DEFAULTS.get(key, default))

    def set(self, key: str, value: Any) -> None:
        self._data[key] = value

    def update(self, values: dict[str, Any]) -> None:
        for k, v in values.items():
            if k in DEFAULTS:
                self._data[k] = v
        self.save()

    def as_dict(self) -> dict[str, Any]:
        return dict(self._data)

    def target_dir(self, filename: str) -> Path:
        """Resolve the destination folder, applying auto-categorisation."""
        base = Path(self.get("download_dir"))
        if self.get("categorize") and filename:
            ext = Path(filename).suffix.lower()
            for folder, exts in CATEGORIES.items():
                if ext in exts:
                    return base / folder
            return base / "Other"
        return base
