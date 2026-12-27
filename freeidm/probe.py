"""URL dispatcher: decide whether a link is a plain file or a media page,
and enumerate the selectable formats for media."""
from __future__ import annotations

import json
import re
import subprocess
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from .models import Format, Kind

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")

# Extensions that are unambiguously a file download, never a page to scrape.
FILE_EXTS = {
    ".zip", ".rar", ".7z", ".tar", ".gz", ".bz2", ".xz", ".iso", ".img",
    ".exe", ".msi", ".apk", ".dmg", ".deb", ".rpm", ".appimage",
    ".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".epub",
    ".mp3", ".flac", ".wav", ".m4a", ".ogg", ".opus",
    ".mp4", ".mkv", ".avi", ".mov", ".webm", ".flv", ".wmv",
    ".jpg", ".jpeg", ".png", ".gif", ".webp", ".svg", ".bmp",
    ".txt", ".csv", ".json", ".xml", ".srt", ".bin", ".dat",
}

QUALITY_LADDER = [144, 240, 360, 480, 720, 1080, 1440, 2160, 4320]
TIMEOUT = 20

# Why the most recent direct-file inspection failed, for error messages.
_LAST_DIRECT_ERROR: dict[str, str] = {"msg": ""}


class ProbeError(Exception):
    pass


# --------------------------------------------------------------------------
# direct-file inspection
# --------------------------------------------------------------------------

def _request(url: str, method: str, extra: dict[str, str] | None = None):
    req = urllib.request.Request(url, method=method)
    req.add_header("User-Agent", UA)
    req.add_header("Accept", "*/*")
    for k, v in (extra or {}).items():
        req.add_header(k, v)
    return req


def inspect_direct(url: str) -> dict[str, Any] | None:
    """HEAD the URL. Returns file info when it is a real file, else None.

    Falls back to a 1-byte ranged GET, because plenty of servers either
    reject HEAD outright or lie about Content-Length on it.
    """
    info: dict[str, Any] | None = None
    last_error: str = ""
    for method, extra in (("HEAD", None), ("GET", {"Range": "bytes=0-0"})):
        try:
            with urllib.request.urlopen(_request(url, method, extra), timeout=TIMEOUT) as r:
                headers = r.headers
                ctype = (headers.get("Content-Type") or "").split(";")[0].strip().lower()
                disp = headers.get("Content-Disposition") or ""
                final_url = r.geturl()

                size: int | None = None
                crange = headers.get("Content-Range")
                if crange and "/" in crange:
                    tail = crange.rsplit("/", 1)[-1].strip()
                    if tail.isdigit():
                        size = int(tail)
                elif headers.get("Content-Length") and method == "HEAD":
                    size = int(headers["Content-Length"])

                resumable = (
                    "bytes" in (headers.get("Accept-Ranges") or "").lower()
                    or crange is not None
                )
                info = {
                    "ctype": ctype,
                    "disposition": disp,
                    "size": size,
                    "resumable": resumable,
                    "final_url": final_url,
                    "filename": _filename_from(final_url, disp),
                }
                break
        except urllib.error.HTTPError as exc:
            last_error = f"HTTP {exc.code} {exc.reason}"
            continue
        except (urllib.error.URLError, ValueError, OSError) as exc:
            last_error = str(getattr(exc, "reason", exc))
            continue

    if info is None:
        _LAST_DIRECT_ERROR["msg"] = last_error
        return None

    # An HTML response is a page -> let yt-dlp's extractors look at it.
    if info["ctype"].startswith("text/html") or info["ctype"] in ("application/xhtml+xml", ""):
        has_ext = any(info["filename"].lower().endswith(e) for e in FILE_EXTS)
        if not has_ext:
            return None

    # Streaming manifests belong to yt-dlp, not the segmented downloader.
    if info["ctype"] in ("application/vnd.apple.mpegurl", "application/x-mpegurl",
                         "application/dash+xml"):
        return None

    return info


def _filename_from(url: str, disposition: str = "") -> str:
    m = re.search(r"filename\*=(?:UTF-8'')?\"?([^\";]+)", disposition, re.I) or \
        re.search(r'filename="?([^";]+)"?', disposition, re.I)
    if m:
        return urllib.parse.unquote(m.group(1)).strip()
    path = urllib.parse.urlparse(url).path
    name = urllib.parse.unquote(path.rsplit("/", 1)[-1])
    return name or "download"


# --------------------------------------------------------------------------
# yt-dlp metadata
# --------------------------------------------------------------------------

def ytdlp_json(url: str, flat_playlist: bool = True, cookies_browser: str = "",
               proxy: str = "") -> dict[str, Any]:
    cmd = ["yt-dlp", "-J", "--no-warnings", "--no-progress", "--ignore-config"]
    if flat_playlist:
        cmd += ["--flat-playlist"]
    if cookies_browser:
        cmd += ["--cookies-from-browser", cookies_browser]
    if proxy:
        cmd += ["--proxy", proxy]
    cmd.append(url)

    try:
        proc = subprocess.run(
            cmd, capture_output=True, text=True, timeout=120,
            encoding="utf-8", errors="replace",
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except FileNotFoundError as exc:
        raise ProbeError("yt-dlp is not installed or not on PATH") from exc
    except subprocess.TimeoutExpired as exc:
        raise ProbeError("Timed out while reading that link") from exc

    if proc.returncode != 0 or not proc.stdout.strip():
        err = (proc.stderr or "").strip().splitlines()
        msg = next((l for l in reversed(err) if l.strip()), "Could not read that link")
        raise ProbeError(re.sub(r"^ERROR:\s*", "", msg)[:300])

    try:
        return json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        raise ProbeError("yt-dlp returned unreadable metadata") from exc


def _fmt_size(fmt: dict[str, Any]) -> tuple[int | None, bool]:
    if fmt.get("filesize"):
        return int(fmt["filesize"]), False
    if fmt.get("filesize_approx"):
        return int(fmt["filesize_approx"]), True
    return None, True


def build_formats(info: dict[str, Any]) -> list[Format]:
    """Collapse yt-dlp's raw format list into a clean quality ladder.

    Above 360p YouTube (and most DASH sites) serve video and audio apart, so
    each video rung is paired with the best audio stream and muxed later.
    """
    raw = [f for f in info.get("formats", []) if f.get("protocol") != "mhtml"]
    if not raw:
        return []

    def is_audio(f): return f.get("vcodec") in (None, "none") and f.get("acodec") not in (None, "none")
    def is_video(f): return f.get("vcodec") not in (None, "none")

    audios = [f for f in raw if is_audio(f)]
    best_audio = max(audios, key=lambda f: (f.get("abr") or 0), default=None)
    audio_size = _fmt_size(best_audio)[0] if best_audio else 0

    out: list[Format] = []

    # --- video rungs -------------------------------------------------------
    by_height: dict[int, dict[str, Any]] = {}
    for f in raw:
        if not is_video(f) or not f.get("height"):
            continue
        h = min(QUALITY_LADDER, key=lambda q: abs(q - f["height"]))
        prev = by_height.get(h)
        # Prefer https progressive/DASH over HLS, then prefer smaller files
        # at equal quality (AV1/VP9 beat H.264 on size).
        score = (
            0 if f.get("protocol", "").startswith("http") else 1,
            _fmt_size(f)[0] or 1 << 60,
        )
        if prev is None or score < prev["_score"]:
            by_height[h] = {**f, "_score": score}

    for h in sorted(by_height):
        f = by_height[h]
        vsize, approx = _fmt_size(f)
        needs_audio = f.get("acodec") in (None, "none")
        total = (vsize or 0) + (audio_size or 0 if needs_audio else 0) or None
        fps = int(f["fps"]) if f.get("fps") else None
        label = f"{h}p" + (f"{fps}" if fps and fps > 30 else "")
        selector = f"bv*[height<={h}]+ba/b[height<={h}]" if needs_audio else f["format_id"]
        out.append(Format(
            id=selector, label=label, ext="mp4" if h <= 1080 else "mkv",
            kind="video", height=h, fps=fps,
            vcodec=(f.get("vcodec") or "").split(".")[0],
            acodec=(best_audio or {}).get("acodec") if needs_audio else f.get("acodec"),
            filesize=total, estimated=approx,
            note="video+audio merge" if needs_audio else "progressive",
        ))

    # --- audio rung --------------------------------------------------------
    if best_audio:
        out.append(Format(
            id="ba/b", label="Audio", ext="mp3", kind="audio",
            abr=best_audio.get("abr"), acodec=(best_audio.get("acodec") or "").split(".")[0],
            filesize=audio_size, estimated=_fmt_size(best_audio)[1],
            note="best audio stream",
        ))
    return out


def probe(url: str, cookies_browser: str = "", proxy: str = "") -> dict[str, Any]:
    """Classify a URL and return everything the UI needs to offer choices."""
    url = url.strip()
    if not re.match(r"^https?://", url, re.I):
        url = "https://" + url

    _LAST_DIRECT_ERROR["msg"] = ""
    direct = inspect_direct(url)
    if direct:
        return {
            "kind": Kind.DIRECT.value,
            "url": direct["final_url"],
            "title": direct["filename"],
            "filename": direct["filename"],
            "size": direct["size"],
            "resumable": direct["resumable"],
            "formats": [],
        }

    try:
        info = ytdlp_json(url, flat_playlist=True,
                          cookies_browser=cookies_browser, proxy=proxy)
    except ProbeError:
        direct_err = _LAST_DIRECT_ERROR.get("msg", "")
        looks_like_file = any(
            urllib.parse.urlparse(url).path.lower().endswith(e) for e in FILE_EXTS)
        if direct_err and looks_like_file:
            raise ProbeError(f"Server refused the file request: {direct_err}") from None
        raise

    if info.get("_type") == "playlist":
        entries = [e for e in (info.get("entries") or []) if e]
        return {
            "kind": "playlist",
            "url": url,
            "title": info.get("title") or "Playlist",
            "count": len(entries),
            "entries": [{
                "url": e.get("url") or e.get("webpage_url") or "",
                "title": e.get("title") or "Untitled",
                "duration": e.get("duration"),
                "thumbnail": (e.get("thumbnails") or [{}])[-1].get("url") if e.get("thumbnails") else None,
            } for e in entries],
        }

    # Single item: re-probe without --flat-playlist so formats are present.
    if not info.get("formats"):
        info = ytdlp_json(url, flat_playlist=False,
                          cookies_browser=cookies_browser, proxy=proxy)

    return {
        "kind": Kind.MEDIA.value,
        "url": info.get("webpage_url") or url,
        "title": info.get("title") or "Untitled",
        "thumbnail": info.get("thumbnail"),
        "site": info.get("extractor_key") or info.get("extractor") or "",
        "duration": info.get("duration"),
        "resumable": True,
        "formats": [f.to_dict() for f in build_formats(info)],
    }
