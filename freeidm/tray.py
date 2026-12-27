"""System tray icon, so closing the window doesn't kill the app.

Keeping the process alive after the window closes is what makes the
clipboard watcher worth having - otherwise it only works while you are
already looking at FREEIDM.
"""
from __future__ import annotations

import threading
from pathlib import Path
from typing import Callable

try:
    import pystray
    from PIL import Image
    AVAILABLE = True
except ImportError:                      # app still runs, just without a tray
    AVAILABLE = False


class Tray:
    def __init__(self, icon_path: Path, on_open: Callable[[], None],
                 on_quit: Callable[[], None]) -> None:
        self.ok = False
        self.icon = None
        if not AVAILABLE or not Path(icon_path).is_file():
            return
        try:
            image = Image.open(icon_path)
            menu = pystray.Menu(
                pystray.MenuItem("Open FREEIDM", lambda *_: on_open(), default=True),
                pystray.Menu.SEPARATOR,
                pystray.MenuItem("Quit", lambda *_: on_quit()),
            )
            self.icon = pystray.Icon("freeidm", image, "FREEIDM", menu)
            self.ok = True
        except Exception:
            self.ok = False

    def start(self) -> None:
        if not self.ok:
            return
        threading.Thread(target=self.icon.run, daemon=True,
                         name="tray").start()

    def stop(self) -> None:
        if self.ok and self.icon is not None:
            try:
                self.icon.stop()
            except Exception:
                pass

    def notify(self, message: str, title: str = "FREEIDM") -> None:
        if not self.ok or self.icon is None:
            return
        try:
            self.icon.notify(message[:200], title)
        except Exception:
            pass        # a failed balloon must never break a download
