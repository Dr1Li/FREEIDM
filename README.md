<div align="center">

<img src="assets/icon.png" width="120" alt="FREEIDM">

# FREEIDM

**A download manager for Windows. Paste a link — it works out the rest.**

A YouTube video, a song, or a plain file. One box, one button.

[![Download](https://img.shields.io/badge/Download-FREEIDM.exe-4f8cff?style=for-the-badge)](../../releases/latest)
[![License](https://img.shields.io/badge/License-MIT-3ecf8e?style=for-the-badge)](LICENSE)

<img src="docs/screenshot.png" width="760" alt="FREEIDM main window">

</div>

---

## What it does

Two engines behind one box. Paste anything; FREEIDM decides which to use.

- **Media links** go to [yt-dlp](https://github.com/yt-dlp/yt-dlp) — around 1,800 sites
  including YouTube, TikTok, X, Instagram, Facebook, Reddit, Vimeo, SoundCloud and
  Twitch. Its generic extractor also finds video embedded in ordinary web pages.
- **Direct file links** go to a built-in **segmented downloader**: parallel HTTP range
  requests, with chunk-level state written beside the file so a paused or crashed
  transfer resumes from the exact byte it stopped at.

<div align="center">
<img src="docs/formats.png" width="620" alt="Format picker showing 144p through 4K">
</div>

## Features

**Downloading**

- Quality ladder from 144p to 4K, with the real file size beside each option
- MP3, M4A, FLAC, Opus or WAV extraction
- Automatic video + audio muxing — above 360p YouTube serves them separately
- MP4 up to 1080p, MKV above, because MP4 carries VP9 and AV1 badly
- Pause and resume that survives app restarts and crashes
- Queue with a concurrency cap, retries with backoff, and a global speed limit
- Playlists and channels, with a per-item picker

**Quality-of-life**

- **Clipboard watcher** — copy a link anywhere and FREEIDM offers to grab it
- **SponsorBlock** — sponsor segments cut out automatically
- **Subtitles** embedded into the file, with no leftover `.vtt` clutter
- **Metadata and cover art** embedded, so downloaded music is properly tagged
- Chapters embedded as real chapter markers
- Auto-sorting into `Video/ Audio/ Archives/ Documents/ Programs/`
- Duplicate detection, filename templating, cookie import, proxy support

**Desktop**

- Lives in the **system tray** — closing the window keeps downloads running
- Desktop notification when a download finishes
- **Single instance** — launching again reopens the existing window
- Drag a link onto the window, or just paste one anywhere
- Right-click any download for open / copy link / retry / delete
- Remembers its window size and position
- Portable mode: drop a `portable.txt` beside the exe to keep all state local

## Install

1. Download **FREEIDM.exe** from the [latest release](../../releases/latest).
2. Install the two tools it drives, if you don't already have them:

```powershell
winget install yt-dlp.yt-dlp
```

```powershell
winget install Gyan.FFmpeg
```

3. Run `FREEIDM.exe`.

> **These are not bundled.** FREEIDM shells out to `yt-dlp` and `ffmpeg`, so both must
> be on your `PATH`. Run `FREEIDM.exe --selftest` to check — it verifies every bundled
> file and actually runs both tools rather than just looking for them.

> **Windows SmartScreen** will warn about an unsigned executable. That is expected for
> any unsigned app; choose *More info → Run anyway*, or build it yourself from source.
>
> **The first launch after downloading may not respond.** On the machine this was
> built on, the first run of a freshly written `FREEIDM.exe` came up with a dead
> window every time, while every later run of the same file was fine. If that happens,
> close it and start it again. The cause is not pinned down; first-run scanning by
> security software is the likely candidate.

**Requirements:** Windows 10 or 11 (the WebView2 runtime ships with Windows 11).

## Keyboard and mouse

| Action | |
|---|---|
| Paste a link anywhere | starts it at your default quality |
| Drag a link onto the window | same |
| `Enter` in the link box | download with defaults |
| `Ctrl+Enter` in the link box | choose the format instead |
| `/` or `Ctrl+L` | jump to the link box |
| Click a row | select it |
| `Space` | pause / resume the selected download |
| `Delete` | remove it from the list (keeps the file) |
| `Enter` | open the selected finished file |
| Double-click a row | open the file |
| Right-click a row | open, copy link, retry, delete |
| `Esc` | close a dialog or menu |

Deleting a file from disk is the one destructive action, and it asks first.

## What it will not do

- **DRM-protected services** — Netflix, Spotify, Disney+. Widevine is a wall, not a
  difficulty, and nothing legitimate gets past it.
- **Torrents** — a different protocol and a different program. Use qBittorrent.
- Age-restricted or private videos need your own session: set *Use cookies from
  browser* in Settings.

Downloading from a site may be against its terms of service. That is your call to make,
and your responsibility.

## Running from source

```powershell
git clone https://github.com/Dr1Li/FREEIDM.git
```

```powershell
cd FREEIDM; python -m venv .venv; .venv\Scripts\python.exe -m pip install -r requirements.txt
```

```powershell
.venv\Scripts\python.exe main.py
```

Add `--debug` to open developer tools. Needs Python 3.11 or newer.

## Building the .exe

```powershell
.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
```

```powershell
.venv\Scripts\python.exe dev/build.py
```

Produces a single `dist\FREEIDM.exe` of about 21 MB. Add `--console` to keep a terminal
attached, which is the only way to see a crash that happens before the window opens.

The icons are generated from `FREEIDM_Icon.jpeg` by `dev/make_icon.py`. It crops the tile
off its backdrop, applies a rounded alpha mask, and builds a multi-resolution `.ico` that
drops the wordmark at 64 px and below, where it is an unreadable smudge.

## Social media and signed-in posts

Anything public works with no setup: TikTok, X, Instagram reels, Facebook videos,
YouTube and Shorts. Vertical video is measured by its short side, the way the sites
themselves label it, so a 1080×1920 clip is offered as 1080p rather than 1920p.
Instagram carousels arrive as a playlist, one entry per item.

Posts that only signed-in accounts can see are a different matter, and on Facebook
that is most of them. For those, open **Settings → Use cookies from browser** and
pick a browser you are already signed into; FREEIDM then borrows that session.
Nothing is sent anywhere — yt-dlp reads the browser's own cookie store locally.

TikTok videos come down **without the watermark**. The watermarked copy is a separate
stream that FREEIDM deliberately skips.

## Troubleshooting

**`HTTP Error 403: Forbidden` or `429: Too Many Requests`**

Usually temporary. YouTube rate-limits an IP that has made many requests, and the signed
URLs it hands out go stale. FREEIDM retries these automatically with backoff,
re-extracting fresh URLs each time. If it persists:

1. **Update yt-dlp** — Settings → *Update now*. An out-of-date yt-dlp is the single most
   common cause, since YouTube changes its player often.
2. Wait a few minutes.
3. Lower *Connections per download*. Media downloads are already capped at 4 parallel
   fragments regardless, because streaming sites return 403s when hit too hard.

**`Unexpected response from webpage request`**

A site changed its internals and the extractor you have hasn't caught up. Nothing is
wrong with the link. Go to Settings → *Update now* and try again — extractor fixes for
TikTok, Instagram and the like often land within days of a site changing.

*Update now* handles both kinds of yt-dlp install, the standalone binary and a pip
one. If it still cannot write the update, do it yourself:

```
pip install -U yt-dlp
```

**Vertical video is labelled oddly.** It shouldn't be. TikTok, Reels and Shorts are
measured by their short side, the way the sites themselves label them, so a 1080×1920
clip is offered as 1080p and not 1920p. If you see otherwise, please open an issue.

**A download failed on subtitles.** It shouldn't — a subtitle error is retried once with
subtitles off, so a missing caption track can't cost you the video. Please open an issue.

**The tray icon misbehaves.** Start with `FREEIDM_NO_TRAY=1` set to run without it.

## How it is put together

```
main.py              entry point, window, tray wiring, --selftest
freeidm/
  models.py          Download / Format / Status types
  settings.py        persisted config, portable-aware
  probe.py           URL dispatcher and format laddering
  direct.py          segmented downloader with chunk-level resume
  media.py           yt-dlp engine, progress parsing, retry policy
  manager.py         queue, scheduling, persistence
  clipboard.py       Win32 clipboard read/write and watcher
  instance.py        single-instance guard (named mutex)
  tray.py            system tray icon and notifications
  ui/                index.html, style.css, app.js
dev/
  build.py           PyInstaller build
  make_icon.py       builds the icons from the source artwork
  server.py          dev harness: real engine, real UI, in a browser
  mock.js            fake backend for previewing the UI alone
```

The UI is HTML and CSS rendered in a native WebView2 window via
[pywebview](https://github.com/r0x0r/pywebview), so it is a real desktop app rather than
a page in a browser. Settings and the queue live in `%APPDATA%\FREEIDM`.

## License

[MIT](LICENSE). FREEIDM drives yt-dlp and ffmpeg as external tools; both carry their own
licenses.
