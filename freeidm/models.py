"""Core data types for FREEIDM."""
from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field, asdict
from enum import Enum
from typing import Any


class Status(str, Enum):
    QUEUED = "queued"
    PROBING = "probing"
    DOWNLOADING = "downloading"
    MERGING = "merging"
    PAUSED = "paused"
    DONE = "done"
    FAILED = "failed"
    CANCELLED = "cancelled"

    @property
    def active(self) -> bool:
        return self in (Status.PROBING, Status.DOWNLOADING, Status.MERGING)

    @property
    def terminal(self) -> bool:
        return self in (Status.DONE, Status.FAILED, Status.CANCELLED)


class Kind(str, Enum):
    MEDIA = "media"      # routed through yt-dlp
    DIRECT = "direct"    # routed through the segmented downloader


@dataclass
class Format:
    """A single selectable output option shown in the format picker."""
    id: str                      # yt-dlp format selector
    label: str                   # "1080p60"
    ext: str
    kind: str                    # "video" | "audio"
    height: int | None = None
    fps: int | None = None
    vcodec: str | None = None
    acodec: str | None = None
    abr: float | None = None
    filesize: int | None = None   # bytes, may be an estimate
    estimated: bool = False
    note: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Download:
    url: str
    kind: Kind = Kind.DIRECT
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])

    # presentation
    title: str = ""
    thumbnail: str | None = None
    site: str = ""

    # target
    dest_dir: str = ""
    filename: str = ""

    # selection
    format_id: str | None = None
    format_label: str = ""
    audio_only: bool = False

    # live state
    status: Status = Status.QUEUED
    total: int | None = None
    downloaded: int = 0
    speed: float = 0.0
    eta: int | None = None
    error: str = ""

    # bookkeeping
    added_at: float = field(default_factory=time.time)
    finished_at: float | None = None
    resumable: bool = True
    connections: int = 8

    @property
    def percent(self) -> float:
        if not self.total:
            return 0.0
        return min(100.0, self.downloaded / self.total * 100.0)

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["status"] = self.status.value
        d["kind"] = self.kind.value
        d["percent"] = round(self.percent, 2)
        return d

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "Download":
        d = dict(d)
        d.pop("percent", None)
        d["status"] = Status(d.get("status", "queued"))
        d["kind"] = Kind(d.get("kind", "direct"))
        allowed = {f for f in cls.__dataclass_fields__}
        return cls(**{k: v for k, v in d.items() if k in allowed})
