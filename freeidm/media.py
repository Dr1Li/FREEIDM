"""yt-dlp engine: format selection, progress parsing and post-processing.

Driven as a subprocess rather than as a library on purpose — `yt-dlp -J` and
`--progress-template` give the same structured data the Python API does, while
staying stable across yt-dlp's frequent releases and letting the bundled
yt-dlp.exe be updated independently of the app.
"""
from __future__ import annotations

import os
import re
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from typing import Callable

from .models import Download, Status

SENTINEL = "@FIDM@"
PROGRESS_TEMPLATE = (
    "download:" + SENTINEL +
    "%(progress.downloaded_bytes)s" + SENTINEL +
    "%(progress.total_bytes)s" + SENTINEL +
    "%(progress.total_bytes_estimate)s" + SENTINEL +
    "%(progress.speed)s" + SENTINEL +
    "%(progress.eta)s" + SENTINEL +
    "%(progress.status)s"
)

# Lines that tell us yt-dlp has moved past the network phase.
POST_PHASES = re.compile(
    r"^\[(Merger|ExtractAudio|EmbedThumbnail|Metadata|SponsorBlock|"
    r"ModifyChapters|EmbedSubtitle|VideoConvertor|FixupM3u8|Fixup\w*)\]", re.I)

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _num(token: str) -> float | None:
    if not token or token in ("NA", "None", "none"):
        return None
    try:
        return float(token)
    except ValueError:
        return None


class Cancelled(Exception):
    pass


class Paused(Exception):
    pass


class MediaDownloader:
    """Runs one yt-dlp download. `run()` blocks until it finishes."""

    def __init__(self, dl: Download, dest_dir: Path, settings,
                 on_progress: Callable[[], None]) -> None:
        self.dl = dl
        self.dest_dir = dest_dir
        self.s = settings
        self.on_progress = on_progress
        self.proc: subprocess.Popen[str] | None = None
        self._pause = threading.Event()
        self._cancel = threading.Event()
        self._final: Path | None = None

    # -- control -----------------------------------------------------------
    def pause(self) -> None:
        self._pause.set()
        self._terminate()

    def cancel(self) -> None:
        self._cancel.set()
        self._terminate()

    def _terminate(self) -> None:
        proc = self.proc
        if proc and proc.poll() is None:
            try:
                proc.terminate()
            except OSError:
                pass

    # -- argv ---------------------------------------------------------------
    def build_args(self, print_file: Path, drop_subs: bool = False) -> list[str]:
        s = self.s
        dl = self.dl
        audio_only = dl.audio_only

        # MP4 can't reliably carry VP9/AV1 for older players; switch to MKV
        # above 1080p where those codecs are the only option.
        height = 0
        m = re.search(r"(?:height|width)<=(\d+)", dl.format_id or "")
        if m:
            height = int(m.group(1))
        container = s.get("merge_format", "mp4")
        if height > 1080:
            container = "mkv"

        args = [
            "yt-dlp",
            "--ignore-config",
            "--no-warnings",
            "--newline",
            "--no-playlist",
            "--windows-filenames",
            "--no-overwrites",
            "--continue",
            "--progress-template", PROGRESS_TEMPLATE,
            "--print-to-file", "after_move:filepath", str(print_file),
            "--paths", str(self.dest_dir),
            "-o", s.get("filename_template"),
            "--trim-filenames", str(max(40, int(s.get("trim_filenames", 120)))),
            "--retries", str(s.get("retries", 10)),
            "--fragment-retries", str(s.get("retries", 10)),
            "--extractor-retries", "5",
            # exponential backoff on 429/5xx instead of giving up at once
            "--retry-sleep", "http:exp=1:30",
            "--sleep-requests", "0.75",
            # Streaming sites hand out 403s when hit with many parallel
            # range requests. 4 is plenty here; the user's higher connection
            # count still applies to direct file downloads.
            "--concurrent-fragments",
            str(max(1, min(4, int(s.get("connections", 8))))),
        ]

        if audio_only:
            args += [
                "-f", dl.format_id or "ba/b",
                "-x",
                "--audio-format", s.get("audio_format", "mp3"),
                "--audio-quality", str(s.get("audio_quality", "0")),
            ]
        else:
            args += [
                "-f", dl.format_id or "bv*+ba/b",
                "--merge-output-format", container,
            ]

        if s.get("embed_metadata"):
            args.append("--embed-metadata")
        if s.get("embed_thumbnail"):
            args.append("--embed-thumbnail")
        if s.get("embed_chapters") and not audio_only:
            args.append("--embed-chapters")

        if s.get("subtitles") and not audio_only and not drop_subs:
            args += ["--write-auto-subs", "--sub-langs",
                     s.get("subtitle_langs", "en")]
            if s.get("embed_subtitles"):
                # Deliberately NOT --write-subs: with it yt-dlp embeds the
                # track AND leaves the .vtt sidecar behind. Without it the
                # track is still embedded and the temp file is cleaned up.
                args.append("--embed-subs")
            else:
                args.append("--write-subs")

        if s.get("sponsorblock"):
            args += ["--sponsorblock-remove",
                     s.get("sponsorblock_categories", "sponsor,selfpromo")]

        limit = int(s.get("speed_limit_kb", 0) or 0)
        if limit > 0:
            args += ["--limit-rate", f"{limit}K"]
        if s.get("cookies_browser"):
            args += ["--cookies-from-browser", s.get("cookies_browser")]
        if s.get("proxy"):
            args += ["--proxy", s.get("proxy")]

        args.append(dl.url)
        return args

    # -- run -----------------------------------------------------------------
    def _attempt(self, drop_subs: bool) -> Path | None:
        self.dest_dir.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(prefix="freeidm_", suffix=".path")
        os.close(fd)          # or Windows refuses to unlink it later
        tmp = Path(tmp_name)

        args = self.build_args(tmp, drop_subs=drop_subs)
        self.dl.status = Status.DOWNLOADING
        self.on_progress()

        tail: list[str] = []
        last_push = 0.0
        seen_progress = False
        try:
            self.proc = subprocess.Popen(
                args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, encoding="utf-8", errors="replace",
                bufsize=1, creationflags=NO_WINDOW,
            )
            assert self.proc.stdout is not None
            for line in self.proc.stdout:
                line = line.rstrip("\r\n")
                if not line:
                    continue

                if line.startswith(SENTINEL):
                    parts = line.split(SENTINEL)[1:]
                    if len(parts) >= 6:
                        done, total, est, speed, eta, _status = parts[:6]
                        _status = (_status or '').strip()
                        d = _num(done)
                        t = _num(total) or _num(est)
                        if d is not None:
                            self.dl.downloaded = int(d)
                        if t:
                            self.dl.total = int(t)
                        sp = _num(speed)
                        self.dl.speed = sp if sp is not None else 0.0
                        e = _num(eta)
                        self.dl.eta = int(e) if e is not None else None
                        if _status == "downloading":
                            self.dl.status = Status.DOWNLOADING
                            seen_progress = True
                        now = time.monotonic()
                        if now - last_push > 0.4:      # don't flood the UI
                            last_push = now
                            self.on_progress()
                    continue

                tail.append(line)
                del tail[:-40]

                if POST_PHASES.match(line) and seen_progress:
                    self.dl.status = Status.MERGING
                    self.dl.speed = 0.0
                    self.dl.eta = None
                    self.on_progress()

            code = self.proc.wait()
        finally:
            out = ""
            try:
                out = tmp.read_text(encoding="utf-8").strip()
            except OSError:
                pass
            tmp.unlink(missing_ok=True)
            if out:
                self._final = Path(out.splitlines()[-1].strip())

        if self._cancel.is_set():
            raise Cancelled
        if self._pause.is_set():
            raise Paused

        if code != 0:
            msg = next((l for l in reversed(tail)
                        if l.strip() and not l.startswith("[")), "")
            msg = re.sub(r"^ERROR:\s*", "", msg).strip()
            raise RuntimeError(msg or f"yt-dlp exited with code {code}")

        if self._final and self._final.exists():
            size = self._final.stat().st_size
            self.dl.total = size
            self.dl.downloaded = size
        return self._final

    # Errors worth another go: the URLs googlevideo hands out go stale, and
    # rate limits clear. A fresh yt-dlp run re-extracts, which is the fix.
    TRANSIENT = re.compile(
        r"HTTP Error (403|429|5\d\d)|unable to download video data|"
        r"Too Many Requests|timed out|Connection reset|Remote end closed", re.I)
    SUBTITLE = re.compile(r"subtitle", re.I)

    MAX_ATTEMPTS = 3

    def run(self) -> Path | None:
        """Run the download, retrying where the failure looks recoverable.

        A subtitle problem must never cost you the video, so that case is
        retried immediately with subtitles switched off. Genuine errors are
        still raised on the first attempt - nothing is blanket-ignored.
        """
        drop_subs = False
        last: Exception | None = None

        for attempt in range(1, self.MAX_ATTEMPTS + 1):
            try:
                return self._attempt(drop_subs)
            except (Paused, Cancelled):
                raise
            except RuntimeError as exc:
                last = exc
                msg = str(exc)

                if self.SUBTITLE.search(msg) and not drop_subs:
                    drop_subs = True              # free retry, no backoff
                    self.dl.error = "subtitles unavailable - retrying without them"
                    self.on_progress()
                    continue

                if self.TRANSIENT.search(msg) and attempt < self.MAX_ATTEMPTS:
                    wait = min(4 * 2 ** (attempt - 1), 20)
                    self.dl.status = Status.QUEUED
                    self.dl.error = f"{msg[:90]} - retrying in {wait}s"
                    self.dl.speed = 0.0
                    self.on_progress()
                    for _ in range(wait * 2):     # stay responsive to pause
                        if self._cancel.is_set():
                            raise Cancelled
                        if self._pause.is_set():
                            raise Paused
                        time.sleep(0.5)
                    self.dl.error = ""
                    continue

                raise

        raise last if last else RuntimeError("download failed")
