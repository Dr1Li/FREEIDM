"""Segmented multi-connection downloader with chunk-level resume.

This is the part that makes FREEIDM a download *manager* rather than a
yt-dlp front end: parallel HTTP Range requests, and a sidecar progress file
so a paused or crashed transfer picks up exactly where it stopped.
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Callable

from .models import Download, Status
from .probe import UA
from .ratelimit import RateLimiter

BLOCK = 262144          # 256 KiB read block
MIN_CHUNK = 1 << 20     # don't split below 1 MiB per connection
CONNECT_TIMEOUT = 30
INVALID_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def safe_filename(name: str, fallback: str = "download") -> str:
    """Windows-safe filename, reserved device names included."""
    name = INVALID_CHARS.sub("_", (name or "").strip()).strip(". ")
    if not name:
        return fallback
    stem = name.split(".")[0].upper()
    if stem in {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)),
                *(f"LPT{i}" for i in range(1, 10))}:
        name = "_" + name
    return name[:180]


def unique_path(path: Path) -> Path:
    """Never silently clobber an existing file."""
    if not path.exists():
        return path
    stem, suffix = path.stem, path.suffix
    for i in range(1, 10000):
        cand = path.with_name(f"{stem} ({i}){suffix}")
        if not cand.exists():
            return cand
    return path.with_name(f"{stem} ({int(time.time())}){suffix}")


class Cancelled(Exception):
    pass


class Paused(Exception):
    pass


class DirectDownloader:
    """Downloads one file. `run()` blocks and is driven by the manager."""

    def __init__(self, dl: Download, dest: Path, limiter: RateLimiter,
                 on_progress: Callable[[], None], retries: int = 10,
                 proxy: str = "") -> None:
        self.dl = dl
        self.dest = dest
        self.part = dest.with_suffix(dest.suffix + ".part")
        self.meta_path = dest.with_suffix(dest.suffix + ".freeidm")
        self.limiter = limiter
        self.on_progress = on_progress
        self.retries = retries
        self.proxy = proxy

        self._pause = threading.Event()
        self._cancel = threading.Event()
        self._lock = threading.Lock()
        self._chunks: list[list[int]] = []   # [start, end, done]
        self._opener = self._build_opener()

    # -- control ----------------------------------------------------------
    def pause(self) -> None:
        self._pause.set()

    def cancel(self) -> None:
        self._cancel.set()
        self._pause.set()

    def _check(self) -> None:
        if self._cancel.is_set():
            raise Cancelled
        if self._pause.is_set():
            raise Paused

    def _build_opener(self):
        handlers: list[Any] = []
        if self.proxy:
            handlers.append(urllib.request.ProxyHandler(
                {"http": self.proxy, "https": self.proxy}))
        return urllib.request.build_opener(*handlers)

    # -- chunk bookkeeping -------------------------------------------------
    def _load_meta(self) -> bool:
        """Restore chunk state from a previous run. True if usable."""
        try:
            meta = json.loads(self.meta_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return False
        if meta.get("url") != self.dl.url or meta.get("size") != self.dl.total:
            return False
        if not self.part.exists():
            return False
        chunks = meta.get("chunks") or []
        if not chunks:
            return False
        self._chunks = [list(c) for c in chunks]
        self.dl.downloaded = sum(c[2] for c in self._chunks)
        return True

    def _save_meta(self) -> None:
        if not self.dl.resumable or not self._chunks:
            return
        try:
            tmp = self.meta_path.with_suffix(".tmp")
            tmp.write_text(json.dumps({
                "url": self.dl.url,
                "size": self.dl.total,
                "chunks": self._chunks,
            }), encoding="utf-8")
            tmp.replace(self.meta_path)
        except OSError:
            pass

    def _plan_chunks(self, size: int, connections: int) -> None:
        n = max(1, min(connections, size // MIN_CHUNK or 1))
        step = size // n
        self._chunks = []
        for i in range(n):
            start = i * step
            end = size - 1 if i == n - 1 else start + step - 1
            self._chunks.append([start, end, 0])

    # -- transfer ----------------------------------------------------------
    def _open_request(self, headers: dict[str, str]):
        req = urllib.request.Request(self.dl.url)
        req.add_header("User-Agent", UA)
        req.add_header("Accept", "*/*")
        for k, v in headers.items():
            req.add_header(k, v)
        return self._opener.open(req, timeout=CONNECT_TIMEOUT)

    def _worker(self, index: int) -> None:
        attempt = 0
        while True:
            self._check()
            start, end, done = self._chunks[index]
            if start + done > end:
                return
            try:
                with self._open_request({"Range": f"bytes={start + done}-{end}"}) as resp, \
                        open(self.part, "r+b") as fh:
                    fh.seek(start + done)
                    while True:
                        self._check()
                        block = resp.read(BLOCK)
                        if not block:
                            return
                        fh.write(block)
                        self.limiter.consume(len(block))
                        with self._lock:
                            self._chunks[index][2] += len(block)
                            self.dl.downloaded += len(block)
                        if self._chunks[index][2] >= (end - start + 1):
                            return
            except (Paused, Cancelled):
                raise
            except (urllib.error.URLError, OSError, ValueError) as exc:
                attempt += 1
                if attempt > self.retries:
                    raise RuntimeError(f"segment {index} failed: {exc}") from exc
                time.sleep(min(2 ** attempt * 0.3, 15))

    def _single_stream(self) -> None:
        """No range support: one connection, start to finish."""
        attempt = 0
        while True:
            self._check()
            try:
                with self._open_request({}) as resp, open(self.part, "wb") as fh:
                    self.dl.downloaded = 0
                    while True:
                        self._check()
                        block = resp.read(BLOCK)
                        if not block:
                            return
                        fh.write(block)
                        self.limiter.consume(len(block))
                        self.dl.downloaded += len(block)
                return
            except (Paused, Cancelled):
                raise
            except (urllib.error.URLError, OSError) as exc:
                attempt += 1
                if attempt > self.retries:
                    raise RuntimeError(f"download failed: {exc}") from exc
                time.sleep(min(2 ** attempt * 0.3, 15))

    # -- entry point -------------------------------------------------------
    def run(self) -> Path:
        self.dest.parent.mkdir(parents=True, exist_ok=True)
        size = self.dl.total or 0
        resumed = False

        if self.dl.resumable and size > 0:
            resumed = self._load_meta()
            if not resumed:
                self._plan_chunks(size, max(1, self.dl.connections))
                with open(self.part, "wb") as fh:
                    fh.truncate(size)     # preallocate so segments can seek
                self.dl.downloaded = 0
        elif not self.part.exists():
            self.part.touch()

        self.dl.status = Status.DOWNLOADING
        self.on_progress()

        stop_ticker = threading.Event()
        ticker = threading.Thread(target=self._tick, args=(stop_ticker,), daemon=True)
        ticker.start()

        try:
            if self.dl.resumable and size > 0:
                workers = min(len(self._chunks), max(1, self.dl.connections))
                with ThreadPoolExecutor(max_workers=workers,
                                        thread_name_prefix="seg") as pool:
                    futures = [pool.submit(self._worker, i)
                               for i in range(len(self._chunks))]
                    for fut in as_completed(futures):
                        fut.result()      # re-raise the first real failure
            else:
                self._single_stream()
        finally:
            stop_ticker.set()
            self._save_meta()

        if self._cancel.is_set():
            raise Cancelled

        # verify, then promote the .part file to its final name
        if size and self.part.exists() and self.part.stat().st_size != size:
            raise RuntimeError(
                f"size mismatch: got {self.part.stat().st_size} of {size} bytes")

        final = unique_path(self.dest)
        os.replace(self.part, final)
        self.meta_path.unlink(missing_ok=True)
        self.dl.downloaded = size or final.stat().st_size
        self.dl.total = self.dl.downloaded
        return final

    def _tick(self, stop: threading.Event) -> None:
        """Sample speed / ETA and checkpoint chunk state once a second."""
        last_bytes, last_t = self.dl.downloaded, time.monotonic()
        while not stop.wait(0.5):
            now = time.monotonic()
            delta = self.dl.downloaded - last_bytes
            elapsed = now - last_t
            if elapsed > 0:
                inst = delta / elapsed
                self.dl.speed = inst if self.dl.speed == 0 else \
                    self.dl.speed * 0.6 + inst * 0.4      # smoothed
            if self.dl.total and self.dl.speed > 1:
                remaining = self.dl.total - self.dl.downloaded
                self.dl.eta = int(remaining / self.dl.speed)
            last_bytes, last_t = self.dl.downloaded, now
            self._save_meta()
            self.on_progress()
