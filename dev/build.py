"""Build the standalone FREEIDM.exe.

Run: .venv\\Scripts\\python.exe dev/build.py  [--console]

--console keeps a terminal attached, which is the only way to see a crash
that happens before the window opens. The shipped build is windowed.
"""
from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONSOLE = "--console" in sys.argv
NAME = "FREEIDM-console" if CONSOLE else "FREEIDM"


def main() -> int:
    for folder in ("build", "dist"):
        shutil.rmtree(ROOT / folder, ignore_errors=True)
    for spec in ROOT.glob("*.spec"):
        spec.unlink()

    args = [
        sys.executable, "-m", "PyInstaller",
        "--noconfirm", "--clean", "--onefile",
        "--name", NAME,
        "--icon", "assets/freeidm.ico",
        # the UI and icons are read at runtime, so they must be bundled
        "--add-data", "freeidm/ui;freeidm/ui",
        "--add-data", "assets;assets",
        # pywebview ships JS it injects; pythonnet/clr_loader carry native DLLs
        "--collect-all", "webview",
        "--collect-all", "pystray",
        "--collect-all", "clr_loader",
        "--collect-all", "pythonnet",
        # pystray picks its backend at import time, so PyInstaller can't see it
        "--hidden-import", "pystray._win32",
        "--console" if CONSOLE else "--windowed",
        "main.py",
    ]
    print(" ".join(args[3:]))
    proc = subprocess.run(args, cwd=ROOT)
    if proc.returncode != 0:
        return proc.returncode

    exe = ROOT / "dist" / f"{NAME}.exe"
    size = exe.stat().st_size / (1024 * 1024)
    print(f"\nbuilt {exe}  ({size:.0f} MB)")
    print("verify it with:  dist\\\\" + NAME + ".exe --selftest")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
