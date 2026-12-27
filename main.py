"""FREEIDM - entry point."""
from __future__ import annotations

import logging
import os
import sys
from pathlib import Path

import webview

from freeidm import instance
from freeidm.bridge import Api
from freeidm.tray import Tray

def _resource_root() -> Path:
    """Where the bundled UI and icons live.

    PyInstaller unpacks data files to _MEIPASS; running from source they sit
    next to this file.
    """
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent))
    return Path(__file__).resolve().parent


ROOT = _resource_root()
UI_DIR = ROOT / "freeidm" / "ui"
ICON = ROOT / "assets" / "freeidm.ico"
TRAY_ICON = ROOT / "assets" / "icon-mark.png"


class _SuppressNativeProbeNoise(logging.Filter):
    """Drop one known-benign pywebview startup error.

    On the WinForms/WebView2 backend pywebview walks `window.native`'s .NET
    properties once at startup; some of them are UI-thread-only or recurse,
    so it logs ~12 KB of COM tracebacks that mean nothing and never repeat.
    Only those records are dropped - every other pywebview error still shows.
    """

    NOISE = ("Error while processing window.native",)

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            msg = record.getMessage()
        except Exception:
            return True
        return not any(n in msg for n in self.NOISE)


def selftest() -> int:
    """Check an installed build can find everything it needs.

    A windowed .exe has nowhere to print, so the report is also written
    beside the settings file.
    """
    import shutil

    from freeidm.settings import Settings
    from freeidm.tray import AVAILABLE as TRAY_OK

    lines = [f"FREEIDM self-test",
             f"  frozen          : {getattr(sys, 'frozen', False)}",
             f"  resource root   : {ROOT}"]
    ok = True
    for label, path in (("index.html", UI_DIR / "index.html"),
                        ("app.js", UI_DIR / "app.js"),
                        ("style.css", UI_DIR / "style.css"),
                        ("favicon.png", UI_DIR / "favicon.png"),
                        ("app icon", ICON),
                        ("tray icon", TRAY_ICON)):
        good = path.is_file()
        ok = ok and good
        lines.append(f"  {label:<16}: {'OK' if good else 'MISSING'}")

    # Not just "is it on PATH" - actually run it. PyInstaller rewrites the
    # environment it hands to child processes, and that only breaks in a
    # packaged build.
    import subprocess
    for tool, flag in (("yt-dlp", "--version"), ("ffmpeg", "-version")):
        found = shutil.which(tool)
        if not found:
            ok = False
            lines.append(f"  {tool:<16}: NOT ON PATH")
            continue
        try:
            proc = subprocess.run(
                [tool, flag], capture_output=True, text=True, timeout=60,
                encoding="utf-8", errors="replace",
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            first = (proc.stdout or proc.stderr or "").strip().splitlines()
            ver = first[0][:48] if first else "(no output)"
            good = proc.returncode == 0
            ok = ok and good
            lines.append(f"  {tool:<16}: {'runs' if good else 'FAILED'} - {ver}")
        except Exception as exc:
            ok = False
            lines.append(f"  {tool:<16}: COULD NOT RUN - {type(exc).__name__}")

    settings = Settings()
    lines.append(f"  tray support    : {TRAY_OK}")
    lines.append(f"  config dir      : {settings.dir}")
    lines.append(f"  download dir    : {settings.get('download_dir')}")
    lines.append(f"  RESULT          : {'PASS' if ok else 'FAIL'}")

    report = "\n".join(lines)
    print(report)
    try:
        (settings.dir / "selftest.txt").write_text(report, encoding="utf-8")
    except OSError:
        pass
    return 0 if ok else 1


def main() -> int:
    if "--selftest" in sys.argv:
        return selftest()

    # A second copy would run its own queue against the same queue.json.
    if not instance.acquire():
        instance.focus_existing()
        print("FREEIDM is already running.")
        return 0

    logging.getLogger("pywebview").addFilter(_SuppressNativeProbeNoise())

    api = Api()
    settings = api.settings
    geo = settings.get("window") or {}

    placement = {}
    if isinstance(geo.get("x"), int) and isinstance(geo.get("y"), int):
        placement = {"x": geo["x"], "y": geo["y"]}

    width = int(geo.get("w") or 940)
    height = int(geo.get("h") or 680)

    window = webview.create_window(
        "FREEIDM",
        str(UI_DIR / "index.html"),
        js_api=api,
        width=width, height=height,
        min_size=(720, 480),
        background_color="#0f1115",
        text_select=False,
        **placement,
    )
    api.window = window

    live = {"w": width, "h": height,
            "x": geo.get("x"), "y": geo.get("y"), "quitting": False}

    def on_resized(*a):
        if len(a) >= 2:
            live["w"], live["h"] = int(a[0]), int(a[1])

    def on_moved(*a):
        if len(a) >= 2:
            live["x"], live["y"] = int(a[0]), int(a[1])

    window.events.resized += on_resized
    window.events.moved += on_moved

    def save_geometry() -> None:
        settings.set("window", {k: live[k] for k in ("w", "h", "x", "y")
                                if isinstance(live[k], int)})
        settings.save()

    def on_closing() -> bool:
        # Closing to the tray is what keeps the clipboard watcher and any
        # running download alive; only a real quit tears things down.
        if live["quitting"] or not settings.get("close_to_tray") or not tray.ok:
            save_geometry()
            api.shutdown()
            return True
        save_geometry()
        window.hide()
        return False

    window.events.closing += on_closing

    def do_quit() -> None:
        live["quitting"] = True
        tray.stop()
        try:
            window.destroy()
        except Exception:
            pass

    tray = Tray(TRAY_ICON, on_open=lambda: window.show(), on_quit=do_quit)
    if os.environ.get("FREEIDM_NO_TRAY") == "1":
        tray.ok = False          # escape hatch: run without the tray
    api.tray = tray
    tray.start()

    start_kwargs = {"icon": str(ICON)} if ICON.is_file() else {}
    webview.start(debug="--debug" in sys.argv, **start_kwargs)

    tray.stop()
    api.shutdown()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
