"""The JS <-> Python bridge exposed to the window as `pywebview.api`."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any

import webview

from .clipboard import ClipboardWatcher, write_clipboard
from .manager import Manager
from .models import Status
from .probe import ProbeError, friendly_error
from .settings import Settings

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class Api:
    def __init__(self) -> None:
        self.settings = Settings()
        self.manager = Manager(self.settings)
        self.window: webview.Window | None = None
        self.tray = None                 # set by main() once the tray exists
        self._shut_down = False
        self.manager.on_complete = self._on_complete
        self.clip = ClipboardWatcher(
            enabled=lambda: bool(self.settings.get("clipboard_watch")),
            known=self._already_queued,
        )
        self.clip.start()

    def _on_complete(self, dl) -> None:
        if self.tray and self.settings.get("notify_on_complete"):
            self.tray.notify(dl.title or dl.filename or "Download finished",
                             "Download complete")

    def _already_queued(self, url: str) -> bool:
        with self.manager._lock:
            return any(d.url == url for d in self.manager.items.values())

    # -- state ---------------------------------------------------------
    def get_state(self) -> dict[str, Any]:
        st = self.manager.state()
        st["clipboard"] = self.clip.pending
        return st

    def dismiss_clipboard(self) -> bool:
        self.clip.dismiss()
        return True

    # -- adding ----------------------------------------------------------
    def probe(self, url: str) -> dict[str, Any]:
        try:
            return self.manager.probe_url(url)
        except ProbeError as exc:
            raise ValueError(friendly_error(str(exc))) from None

    def quick_add(self, url: str, quality: str | None = None,
                  audio_only: bool = False) -> dict[str, Any]:
        try:
            return self.manager.add_url(url, quality, audio_only)
        except ProbeError as exc:
            raise ValueError(friendly_error(str(exc))) from None

    def add(self, info: dict[str, Any], format_id: str | None = None,
            format_label: str = "", audio_only: bool = False) -> dict[str, Any]:
        dl = self.manager.add(info, format_id, format_label, audio_only)
        return {"id": dl.id}

    def add_many(self, urls: list[str], quality: str | None = None,
                 audio_only: bool = False) -> dict[str, int]:
        """Queue a batch without blocking the UI on every probe."""
        result = {"added": 0, "failed": 0}
        lock = threading.Lock()

        def one(u: str) -> None:
            try:
                self.manager.add_url(u, quality, audio_only)
                with lock:
                    result["added"] += 1
            except Exception:
                with lock:
                    result["failed"] += 1

        threads = [threading.Thread(target=one, args=(u,), daemon=True)
                   for u in urls]
        for i in range(0, len(threads), 4):          # 4 probes at a time
            batch = threads[i:i + 4]
            for t in batch:
                t.start()
            for t in batch:
                t.join(timeout=90)
        return result

    # -- controls ---------------------------------------------------------
    def pause(self, did: str) -> bool:
        self.manager.pause(did); return True

    def resume(self, did: str) -> bool:
        self.manager.resume(did); return True

    def retry(self, did: str) -> bool:
        self.manager.retry(did); return True

    def cancel(self, did: str) -> bool:
        self.manager.cancel(did); return True

    def remove(self, did: str, delete_files: bool = False) -> bool:
        self.manager.remove(did, bool(delete_files)); return True

    def retry_all(self) -> int:
        return self.manager.retry_all()

    def copy_link(self, did: str) -> bool:
        dl = self.manager.items.get(did)
        if not dl:
            return False
        if write_clipboard(dl.url):
            self.clip.ignore(dl.url)     # don't offer back what we just copied
            return True
        return False

    def clear_finished(self) -> bool:
        self.manager.clear_finished(); return True

    def set_speed_limit(self, kb: int) -> bool:
        self.manager.set_speed_limit(int(kb or 0)); return True

    def set_default_quality(self, q: str) -> bool:
        self.settings.set("default_quality", "audio" if q == "audio" else q)
        self.settings.save()
        return True

    # -- settings ----------------------------------------------------------
    def get_settings(self) -> dict[str, Any]:
        return self.settings.as_dict()

    def save_settings(self, values: dict[str, Any]) -> bool:
        self.settings.update(values)
        self.manager.limiter.set_rate(
            int(self.settings.get("speed_limit_kb", 0)) * 1024)
        Path(self.settings.get("download_dir")).mkdir(parents=True, exist_ok=True)
        return True

    def choose_folder(self) -> str | None:
        if not self.window:
            return None
        res = self.window.create_file_dialog(
            webview.FOLDER_DIALOG,
            directory=self.settings.get("download_dir"))
        if not res:
            return None
        return res[0] if isinstance(res, (list, tuple)) else str(res)

    # -- shell -------------------------------------------------------------
    def open_folder(self, did: str) -> bool:
        dl = self.manager.items.get(did)
        if not dl:
            return False
        folder = Path(dl.dest_dir)
        target = folder / dl.filename if dl.filename else folder
        try:
            if target.exists() and target.is_file():
                subprocess.Popen(["explorer", "/select,", str(target)])
            elif folder.exists():
                os.startfile(str(folder))       # noqa: S606
            else:
                return False
        except OSError:
            return False
        return True

    def open_file(self, did: str) -> bool:
        """Open the finished download in whatever app handles it."""
        dl = self.manager.items.get(did)
        if not dl or not dl.filename:
            return False
        target = Path(dl.dest_dir) / dl.filename
        if not target.is_file():
            return False
        try:
            os.startfile(str(target))    # noqa: S606
        except OSError:
            return False
        return True

    def _run(self, cmd: list[str], timeout: int = 300) -> str:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                           encoding="utf-8", errors="replace",
                           creationflags=NO_WINDOW)
        return ((p.stdout or "") + "\n" + (p.stderr or "")).strip()

    @staticmethod
    def _pip_for_ytdlp() -> list[str] | None:
        """The interpreter that owns the yt-dlp on PATH, as a pip command.

        A pip-installed yt-dlp sits in <prefix>/Scripts (or <prefix>/bin), so
        its owning python is one directory up. Falls back to our own
        interpreter, which is no use when frozen -- hence the exists() check.
        """
        exe = shutil.which("yt-dlp")
        candidates: list[Path] = []
        if exe:
            scripts = Path(exe).resolve().parent
            candidates += [scripts.parent / "python.exe",
                           scripts.parent / "bin" / "python",
                           scripts / "python.exe"]
        if not getattr(sys, "frozen", False):
            candidates.append(Path(sys.executable))
        for c in candidates:
            if c.exists():
                return [str(c), "-m", "pip"]
        return None

    def update_ytdlp(self) -> str:
        """Update yt-dlp however it was installed.

        `yt-dlp -U` only updates the standalone binary; on a pip install it
        refuses and tells you to use pip instead. Since this button is what
        people reach for when a site's extractor has broken, it has to handle
        both -- an extractor fix is useless if the updater declines to apply it.
        """
        try:
            before = self._run(["yt-dlp", "--version"], timeout=60).splitlines()[-1].strip()
        except FileNotFoundError:
            return "yt-dlp not found on PATH"
        except (subprocess.TimeoutExpired, IndexError):
            before = ""

        try:
            out = self._run(["yt-dlp", "-U"], timeout=300)
        except subprocess.TimeoutExpired:
            return "Update timed out"
        except FileNotFoundError:
            return "yt-dlp not found on PATH"

        if re.search(r"\bpip\b|wheel from PyPi|not supported", out, re.I):
            pip = self._pip_for_ytdlp()
            if pip is None:
                return "Installed via pip - run: pip install -U yt-dlp"
            try:
                out = self._run(pip + ["install", "--upgrade", "yt-dlp"], timeout=300)
            except subprocess.TimeoutExpired:
                return "Update timed out"
            except OSError:
                return "Installed via pip - run: pip install -U yt-dlp"

        try:
            after = self._run(["yt-dlp", "--version"], timeout=60).splitlines()[-1].strip()
        except (subprocess.TimeoutExpired, FileNotFoundError, IndexError):
            after = ""

        if after and before and after != before:
            return f"Updated to {after}"
        if after:
            return f"Already on the latest version ({after})"
        line = next((l for l in reversed(out.splitlines()) if l.strip()), "")
        return line[:160] or "Up to date"

    # -- lifecycle ---------------------------------------------------------
    def shutdown(self) -> None:
        if self._shut_down:
            return                        # closing to tray can reach this twice
        self._shut_down = True
        self.clip.stop()
        self.manager.shutdown()
