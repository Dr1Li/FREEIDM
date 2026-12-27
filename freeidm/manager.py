"""Download queue: scheduling, concurrency limits, persistence, history."""
from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Any, Callable

from . import direct as direct_mod
from . import media as media_mod
from .direct import DirectDownloader, safe_filename
from .media import MediaDownloader
from .models import Download, Kind, Status
from .probe import ProbeError, probe, friendly_error
from .ratelimit import RateLimiter
from .settings import Settings

HISTORY_CAP = 500


class Manager:
    def __init__(self, settings: Settings,
                 on_change: Callable[[], None] | None = None) -> None:
        self.s = settings
        self.on_change = on_change or (lambda: None)
        self.on_complete: Callable[[Download], None] | None = None
        self.items: dict[str, Download] = {}
        self.order: list[str] = []
        self.engines: dict[str, Any] = {}
        self.threads: dict[str, threading.Thread] = {}
        self.limiter = RateLimiter(int(self.s.get("speed_limit_kb", 0)) * 1024)

        self._lock = threading.RLock()
        self._dirty = threading.Event()
        self._stop = threading.Event()
        self.queue_path = self.s.dir / "queue.json"

        self.load()
        threading.Thread(target=self._scheduler, daemon=True,
                         name="scheduler").start()
        threading.Thread(target=self._persister, daemon=True,
                         name="persister").start()

    # -- notification -------------------------------------------------------
    def _changed(self) -> None:
        self._dirty.set()
        try:
            self.on_change()
        except Exception:
            pass

    # -- adding --------------------------------------------------------------
    def probe_url(self, url: str) -> dict[str, Any]:
        return probe(url,
                     cookies_browser=self.s.get("cookies_browser", ""),
                     proxy=self.s.get("proxy", ""))

    def already_have(self, url: str) -> Download | None:
        """Duplicate detection, so re-pasting a link doesn't refetch it."""
        with self._lock:
            for d in self.items.values():
                if d.url == url and d.status == Status.DONE:
                    return d
        return None

    def add(self, info: dict[str, Any], format_id: str | None = None,
            format_label: str = "", audio_only: bool = False,
            start: bool = True) -> Download:
        kind = Kind.MEDIA if info.get("kind") == "media" else Kind.DIRECT
        filename = info.get("filename") or ""
        if kind is Kind.DIRECT:
            filename = safe_filename(filename or "download")

        dl = Download(
            url=info["url"],
            kind=kind,
            title=info.get("title") or filename or info["url"],
            thumbnail=info.get("thumbnail"),
            site=info.get("site", ""),
            filename=filename,
            total=info.get("size"),
            resumable=bool(info.get("resumable", True)),
            format_id=format_id,
            format_label=format_label,
            audio_only=audio_only,
            connections=max(1, int(self.s.get("connections", 8))),
        )
        name_for_dir = filename if kind is Kind.DIRECT else (
            f"x.{'mp3' if audio_only else self.s.get('merge_format', 'mp4')}")
        dl.dest_dir = str(self.s.target_dir(name_for_dir))
        dl.status = Status.QUEUED if start else Status.PAUSED

        with self._lock:
            self.items[dl.id] = dl
            self.order.append(dl.id)
        self._changed()
        return dl

    def add_url(self, url: str, quality: str | None = None,
                audio_only: bool = False) -> dict[str, Any]:
        """One-shot: probe then queue using defaults. Used by 'Just download it'
        and by the clipboard watcher."""
        info = self.probe_url(url)
        if info["kind"] == "playlist":
            return info                       # caller must pick entries
        fmt_id, label = None, ""
        if info["kind"] == "media":
            fmt_id, label = self._pick_format(info, quality, audio_only)
        dl = self.add(info, fmt_id, label, audio_only)
        return {"kind": info["kind"], "id": dl.id}

    def _pick_format(self, info: dict[str, Any], quality: str | None,
                     audio_only: bool) -> tuple[str, str]:
        formats = info.get("formats") or []
        if audio_only:
            for f in formats:
                if f["kind"] == "audio":
                    return f["id"], f["label"]
            return "ba/b", "Audio only"
        want = quality or self.s.get("default_quality", "1080")
        vids = [f for f in formats if f["kind"] == "video"]
        if not vids:
            return "bv*+ba/b", "best"
        if want == "best":
            chosen = vids[-1]
        else:
            target = int(want)
            at_or_below = [f for f in vids if (f["height"] or 0) <= target]
            chosen = at_or_below[-1] if at_or_below else vids[0]
        return chosen["id"], chosen["label"]

    # -- controls --------------------------------------------------------------
    def pause(self, did: str) -> None:
        with self._lock:
            dl = self.items.get(did)
            eng = self.engines.get(did)
        if not dl:
            return
        if dl.status in (Status.QUEUED,):
            dl.status = Status.PAUSED
        elif eng is not None:
            eng.pause()
        self._changed()

    def resume(self, did: str) -> None:
        with self._lock:
            dl = self.items.get(did)
        if dl and dl.status in (Status.PAUSED, Status.FAILED):
            dl.error = ""
            dl.status = Status.QUEUED
            self._changed()

    def cancel(self, did: str) -> None:
        with self._lock:
            dl = self.items.get(did)
            eng = self.engines.get(did)
        if not dl:
            return
        if eng is not None:
            eng.cancel()
        if not dl.status.active:
            dl.status = Status.CANCELLED
        self._changed()

    def remove(self, did: str, delete_files: bool = False) -> None:
        self.cancel(did)
        with self._lock:
            dl = self.items.pop(did, None)
            if did in self.order:
                self.order.remove(did)
            self.engines.pop(did, None)
        if dl and delete_files:
            self._cleanup_files(dl)
        self._changed()

    def _cleanup_files(self, dl: Download) -> None:
        base = Path(dl.dest_dir) / (dl.filename or "")
        for p in (base, base.with_suffix(base.suffix + ".part"),
                  base.with_suffix(base.suffix + ".freeidm")):
            try:
                if p.name and p.exists():
                    p.unlink()
            except OSError:
                pass

    def retry(self, did: str) -> None:
        self.resume(did)

    def retry_all(self) -> int:
        """Requeue every failed download. Transient 403/429 hit in batches."""
        with self._lock:
            ids = [i for i, d in self.items.items()
                   if d.status in (Status.FAILED, Status.CANCELLED)]
        for i in ids:
            self.resume(i)
        return len(ids)

    def clear_finished(self) -> None:
        with self._lock:
            gone = [i for i, d in self.items.items() if d.status.terminal]
        for i in gone:
            self.remove(i)

    def set_speed_limit(self, kb: int) -> None:
        self.limiter.set_rate(max(0, int(kb)) * 1024)
        self.s.set("speed_limit_kb", int(kb))
        self.s.save()

    # -- scheduling -------------------------------------------------------------
    def _active_count(self) -> int:
        with self._lock:
            return sum(1 for d in self.items.values() if d.status.active)

    def _scheduler(self) -> None:
        while not self._stop.wait(0.25):
            try:
                limit = max(1, int(self.s.get("max_concurrent", 3)))
                if self._active_count() >= limit:
                    continue
                with self._lock:
                    nxt = next((self.items[i] for i in self.order
                                if i in self.items
                                and self.items[i].status == Status.QUEUED), None)
                if nxt is None:
                    continue
                nxt.status = Status.PROBING
                t = threading.Thread(target=self._run_one, args=(nxt,),
                                     daemon=True, name=f"dl-{nxt.id}")
                self.threads[nxt.id] = t
                t.start()
                self._changed()
            except Exception:
                continue

    def _run_one(self, dl: Download) -> None:
        dl.speed = 0.0
        dl.error = ""
        engine: Any = None
        try:
            if dl.kind is Kind.MEDIA:
                engine = MediaDownloader(dl, Path(dl.dest_dir), self.s,
                                         self._changed)
                with self._lock:
                    self.engines[dl.id] = engine
                final = engine.run()
                if final:
                    dl.filename = final.name
            else:
                # Re-probe: direct links expire and sizes change.
                if dl.total is None:
                    info = self.probe_url(dl.url)
                    dl.total = info.get("size")
                    dl.resumable = bool(info.get("resumable", False))
                    dl.url = info.get("url", dl.url)
                dest = Path(dl.dest_dir) / safe_filename(
                    dl.filename or "download")
                engine = DirectDownloader(
                    dl, dest, self.limiter, self._changed,
                    retries=int(self.s.get("retries", 10)),
                    proxy=self.s.get("proxy", ""),
                )
                with self._lock:
                    self.engines[dl.id] = engine
                final = engine.run()
                dl.filename = final.name

            dl.status = Status.DONE
            dl.finished_at = time.time()
            dl.speed = 0.0
            dl.eta = None
            # A finished download carries no error. The engines use this field
            # for progress notes while they retry ("retrying without
            # subtitles"), and a note from an attempt that was later recovered
            # must not be left sitting on a download that actually succeeded.
            dl.error = ""
            if self.on_complete:
                try:
                    self.on_complete(dl)
                except Exception:
                    pass        # a notification must never fail a download

        except (direct_mod.Paused, media_mod.Paused):
            dl.status = Status.PAUSED
            dl.speed = 0.0
        except (direct_mod.Cancelled, media_mod.Cancelled):
            dl.status = Status.CANCELLED
            dl.speed = 0.0
        except ProbeError as exc:
            dl.status = Status.FAILED
            dl.error = friendly_error(str(exc))[:400]
        except Exception as exc:
            dl.status = Status.FAILED
            raw = str(exc)
            msg = friendly_error(raw)
            # Keep the exception class when nothing was rewritten: for an
            # unexpected failure it is often the only clue in the message.
            dl.error = (msg if msg != raw else f"{type(exc).__name__}: {raw}")[:400]
        finally:
            with self._lock:
                self.engines.pop(dl.id, None)
                self.threads.pop(dl.id, None)
            dl.speed = 0.0
            self._changed()

    # -- state / persistence -----------------------------------------------------
    def state(self) -> dict[str, Any]:
        with self._lock:
            items = [self.items[i].to_dict() for i in self.order if i in self.items]
        active = [i for i in items if i["status"] in
                  ("downloading", "merging", "probing")]
        return {
            "items": items,
            "stats": {
                "active": len(active),
                "queued": sum(1 for i in items if i["status"] == "queued"),
                "done": sum(1 for i in items if i["status"] == "done"),
                "failed": sum(1 for i in items if i["status"] == "failed"),
                "speed": sum(i["speed"] or 0 for i in active),
                "limit_kb": self.limiter.rate // 1024,
            },
        }

    def _persister(self) -> None:
        while not self._stop.wait(1.0):
            if self._dirty.is_set():
                self._dirty.clear()
                self.save()

    def save(self) -> None:
        try:
            with self._lock:
                data = [self.items[i].to_dict() for i in self.order
                        if i in self.items][-HISTORY_CAP:]
            tmp = self.queue_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
            tmp.replace(self.queue_path)
        except OSError:
            pass

    def load(self) -> None:
        if not self.queue_path.exists():
            return
        try:
            data = json.loads(self.queue_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return
        for raw in data if isinstance(data, list) else []:
            try:
                dl = Download.from_dict(raw)
            except (TypeError, ValueError):
                continue
            # Never silently resume on launch - a surprise 4 GB transfer on
            # startup is worse than one extra click.
            if dl.status.active or dl.status == Status.QUEUED:
                dl.status = Status.PAUSED
                dl.speed = 0.0
            self.items[dl.id] = dl
            self.order.append(dl.id)

    def shutdown(self) -> None:
        self._stop.set()
        with self._lock:
            engines = list(self.engines.values())
        for e in engines:
            try:
                e.pause()
            except Exception:
                pass
        self.save()
