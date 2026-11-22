"""Core service for searching, analyzing, and downloading viral YouTube clips."""

from __future__ import annotations

import datetime as dt
import json
import re
import subprocess
import threading
import time
import uuid
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

LOG_BUFFER: deque[str] = deque(maxlen=250)
LOG_LOCK = threading.Lock()


def log_event(message: str) -> None:
    """Print and store a timestamped real-time log line."""
    ts = dt.datetime.now().strftime("%H:%M:%S")
    line = f"[{ts}] {message}"
    with LOG_LOCK:
        LOG_BUFFER.append(line)
    print(line, flush=True)


def get_logs() -> list[str]:
    """Return a snapshot of recent real-time log lines."""
    with LOG_LOCK:
        return list(LOG_BUFFER)


def run_logged_subprocess(cmd: list[str], timeout: int = 300) -> int:
    """Run a subprocess and stream stdout/stderr line-by-line to the live log."""
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        errors="replace",
        bufsize=1,
    )
    timer = threading.Timer(timeout, proc.kill)
    timer.start()
    try:
        assert proc.stdout is not None
        for raw_line in proc.stdout:
            cleaned = raw_line.strip()
            if cleaned:
                log_event(cleaned)
        return proc.wait()
    finally:
        timer.cancel()

ALLOWED_CLIP_HOSTS = {
    "youtube.com",
    "www.youtube.com",
    "m.youtube.com",
    "music.youtube.com",
    "youtu.be",
    "tiktok.com",
    "www.tiktok.com",
    "vm.tiktok.com",
    "m.tiktok.com",
}

SAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9._-]+")


@dataclass
class DownloadJob:
    """Tracks the lifecycle of a background clip download/crop job."""

    id: str
    url: str
    status: str = "queued"  # queued | downloading | processing | done | error
    filename: str | None = None
    error: str | None = None
    vertical: bool = False
    created_at: float = field(default_factory=time.time)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "url": self.url,
            "status": self.status,
            "filename": self.filename,
            "error": self.error,
            "vertical": self.vertical,
            "created_at": self.created_at,
        }


def validate_clip_url(url: str) -> str:
    """Validate that a string is an HTTP(S) URL pointing to YouTube or TikTok."""
    cleaned = url.strip()
    if not cleaned:
        raise ValueError("URL cannot be empty.")
    parsed = urlparse(cleaned)
    if parsed.scheme not in {"http", "https"}:
        raise ValueError("Only http and https URLs are supported.")
    host = (parsed.hostname or "").lower()
    if host not in ALLOWED_CLIP_HOSTS:
        raise ValueError(f"Unsupported host '{host}'. Provide a youtube.com, youtu.be, or tiktok.com URL.")
    return cleaned


validate_youtube_url = validate_clip_url


def resolve_download_path(output_dir: Path, filename: str) -> Path:
    """Resolve a filename safely inside output_dir, blocking path traversal."""
    if not filename or Path(filename).name != filename:
        raise ValueError("Invalid filename.")
    base = output_dir.resolve()
    target = (base / filename).resolve()
    if target.parent != base:
        raise ValueError("Path traversal is not allowed.")
    return target


def format_timestamp(seconds: float) -> str:
    """Format seconds into HH:MM:SS or MM:SS."""
    total = max(0, int(round(seconds)))
    hrs, rem = divmod(total, 3600)
    mins, secs = divmod(rem, 60)
    if hrs > 0:
        return f"{hrs:02d}:{mins:02d}:{secs:02d}"
    return f"{mins:02d}:{secs:02d}"


def search_viral_clips(
    query: str,
    category: str = "all",
    max_results: int = 12,
    max_duration: int = 90,
) -> list[dict[str, Any]]:
    """Search YouTube Shorts clipped from streamers/podcasts and rank by view count."""
    cleaned_query = query.strip()
    if not cleaned_query:
        raise ValueError("Search query cannot be empty.")

    limit = max(1, min(int(max_results), 25))
    dur_cap = max(15, min(int(max_duration), 180))
    # Fetch extra candidates because flat search includes longer videos we filter out.
    fetch_count = min(50, max(limit * 3, 24))

    if category == "streamers":
        suffix = " stream clip #shorts"
    elif category == "podcasts":
        suffix = " podcast clip #shorts"
    else:
        suffix = " clip #shorts"

    search_spec = f"ytsearch{fetch_count}:{cleaned_query}{suffix}"
    cmd = [
        "yt-dlp",
        "--dump-json",
        "--flat-playlist",
        "--no-warnings",
        "--no-update",
        search_spec,
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False, timeout=45)
    if proc.returncode != 0 and not proc.stdout.strip():
        raise RuntimeError(proc.stderr.strip() or "yt-dlp search failed.")

    results: list[dict[str, Any]] = []
    for line in proc.stdout.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            item = json.loads(line)
        except json.JSONDecodeError:
            continue

        video_id = item.get("id")
        if not video_id:
            continue
        duration = float(item.get("duration") or 0)
        # Keep only Short-length clips; exclude full VODs/podcasts and live/zero-duration items.
        if duration <= 0 or duration > dur_cap:
            continue

        thumbs = item.get("thumbnails") or []
        thumb_url = thumbs[-1]["url"] if thumbs else f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg"
        views = item.get("view_count") or 0

        results.append(
            {
                "id": video_id,
                "url": f"https://www.youtube.com/shorts/{video_id}",
                "title": item.get("title") or "Untitled",
                "description": (item.get("description") or "")[:300],
                "channel": item.get("channel") or item.get("uploader") or "Unknown",
                "duration": duration,
                "duration_string": item.get("duration_string") or format_timestamp(duration),
                "view_count": views,
                "thumbnail": thumb_url,
            }
        )

    results.sort(key=lambda r: r.get("view_count") or 0, reverse=True)
    return results[:limit]


def normalize_shorts_channel_url(url: str) -> str:
    """Normalize a YouTube channel URL to its /shorts tab."""
    valid = validate_clip_url(url).rstrip("/")
    parsed = urlparse(valid)
    if "youtube.com" in (parsed.hostname or "").lower() and not parsed.path.endswith("/shorts"):
        if parsed.path.startswith(("/@", "/channel/", "/c/", "/user/")):
            return f"{valid}/shorts"
    return valid


def fetch_channel_shorts(
    channel_url: str,
    max_results: int = 12,
    max_duration: int = 120,
) -> list[dict[str, Any]]:
    """Fetch recent Shorts from a YouTube channel's /shorts tab, sorted by views."""
    target_url = normalize_shorts_channel_url(channel_url)
    limit = max(1, min(int(max_results), 30))
    dur_cap = max(15, min(int(max_duration), 180))

    cmd = [
        "yt-dlp",
        "--dump-json",
        "--flat-playlist",
        "--playlist-end",
        str(limit * 2),
        "--no-warnings",
        "--no-update",
        target_url,
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False, timeout=45)
    if proc.returncode != 0 and not proc.stdout.strip():
        raise RuntimeError(proc.stderr.strip() or f"Failed to fetch Shorts from {target_url}")

    results: list[dict[str, Any]] = []
    for line in proc.stdout.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            item = json.loads(line)
        except json.JSONDecodeError:
            continue
        video_id = item.get("id")
        if not video_id:
            continue
        duration = float(item.get("duration") or 0)
        if duration < 0 or (duration > 0 and duration > dur_cap):
            continue
        thumbs = item.get("thumbnails") or []
        thumb_url = thumbs[-1]["url"] if thumbs else f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg"
        results.append(
            {
                "id": video_id,
                "url": f"https://www.youtube.com/shorts/{video_id}",
                "title": item.get("title") or "Untitled",
                "description": (item.get("description") or "")[:300],
                "channel": item.get("channel") or item.get("uploader") or target_url.split("/")[-2],
                "duration": duration,
                "duration_string": item.get("duration_string") or (format_timestamp(duration) if duration else "Short"),
                "view_count": item.get("view_count") or 0,
                "thumbnail": thumb_url,
            }
        )

    results.sort(key=lambda r: r.get("view_count") or 0, reverse=True)
    return results[:limit]


def extract_viral_moments(
    info: dict[str, Any],
    top_k: int = 5,
    clip_seconds: int = 45,
) -> list[dict[str, Any]]:
    """Extract top non-overlapping viral moments from YouTube heatmap or duration fallback."""
    duration = float(info.get("duration") or 0)
    heatmap = info.get("heatmap") or []

    if heatmap:
        ranked = sorted(heatmap, key=lambda h: float(h.get("value") or 0), reverse=True)
        selected: list[dict[str, Any]] = []
        half = clip_seconds / 2.0

        for entry in ranked:
            center = (float(entry.get("start_time", 0)) + float(entry.get("end_time", 0))) / 2.0
            start = max(0.0, center - half)
            end = min(duration, start + clip_seconds) if duration > 0 else start + clip_seconds
            if duration > 0 and (end - start) < clip_seconds:
                start = max(0.0, end - clip_seconds)

            overlaps = any(not (end <= s["start"] or start >= s["end"]) for s in selected)
            if overlaps:
                continue

            selected.append(
                {
                    "start": round(start, 1),
                    "end": round(end, 1),
                    "start_label": format_timestamp(start),
                    "end_label": format_timestamp(end),
                    "score": round(float(entry.get("value") or 0) * 100),
                    "source": "heatmap",
                }
            )
            if len(selected) >= top_k:
                break

        selected.sort(key=lambda s: s["start"])
        return selected

    # Fallback when YouTube has no heatmap data: sample evenly spaced highlights.
    if duration <= 0:
        return []
    if duration <= clip_seconds:
        return [
            {
                "start": 0.0,
                "end": round(duration, 1),
                "start_label": "00:00",
                "end_label": format_timestamp(duration),
                "score": 100,
                "source": "full",
            }
        ]

    count = min(top_k, max(1, int(duration // clip_seconds)))
    step = (duration - clip_seconds) / max(1, count - 1) if count > 1 else 0
    moments = []
    for i in range(count):
        start = round(i * step, 1)
        end = round(min(duration, start + clip_seconds), 1)
        moments.append(
            {
                "start": start,
                "end": end,
                "start_label": format_timestamp(start),
                "end_label": format_timestamp(end),
                "score": max(40, 90 - i * 10),
                "source": "interval",
            }
        )
    return moments


def analyze_video(url: str, top_k: int = 5, clip_seconds: int = 45) -> dict[str, Any]:
    """Fetch video metadata and compute top viral clip moments."""
    valid_url = validate_youtube_url(url)
    cmd = [
        "yt-dlp",
        "--dump-json",
        "--no-playlist",
        "--no-warnings",
        "--no-update",
        valid_url,
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False, timeout=45)
    if proc.returncode != 0 or not proc.stdout.strip():
        raise RuntimeError(proc.stderr.strip() or "Failed to analyze video.")

    info = json.loads(proc.stdout.splitlines()[0])
    moments = extract_viral_moments(info, top_k=top_k, clip_seconds=clip_seconds)
    duration = info.get("duration") or 0
    return {
        "id": info.get("id"),
        "url": valid_url,
        "title": info.get("title") or "Untitled",
        "channel": info.get("channel") or info.get("uploader") or "Unknown",
        "duration": duration,
        "duration_string": info.get("duration_string") or format_timestamp(duration),
        "view_count": info.get("view_count") or 0,
        "thumbnail": info.get("thumbnail"),
        "has_heatmap": bool(info.get("heatmap")),
        "moments": moments,
    }


def build_download_command(
    url: str,
    output_template: str,
    start_sec: float | None = None,
    end_sec: float | None = None,
) -> list[str]:
    """Construct the yt-dlp CLI command for downloading a full clip or time section."""
    cmd = [
        "yt-dlp",
        "--no-playlist",
        "--no-warnings",
        "--no-update",
        "--newline",
        "--socket-timeout",
        "15",
        "--retries",
        "3",
        "--fragment-retries",
        "3",
        "-f",
        "bestvideo[ext=mp4]+bestaudio[ext=m4a]/best[ext=mp4]/best",
        "--merge-output-format",
        "mp4",
        "-o",
        output_template,
    ]
    if start_sec is not None and end_sec is not None:
        if end_sec <= start_sec or start_sec < 0:
            raise ValueError("end_sec must be greater than start_sec (>= 0).")
        cmd.extend(["--download-sections", f"*{start_sec}-{end_sec}", "--force-keyframes-at-cuts"])
    cmd.append(url)
    return cmd


class JobManager:
    """In-memory background job manager for clip downloads and 9:16 vertical crops."""

    def __init__(self, output_dir: Path) -> None:
        self.output_dir = output_dir
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self._jobs: dict[str, DownloadJob] = {}
        self._lock = threading.Lock()

    def start_download(
        self,
        url: str,
        start_sec: float | None = None,
        end_sec: float | None = None,
        vertical: bool = False,
    ) -> DownloadJob:
        """Validate inputs, register a job, and run download in a daemon thread."""
        valid_url = validate_youtube_url(url)
        if (start_sec is None) != (end_sec is None):
            raise ValueError("Provide both start and end timestamps, or neither.")

        job_id = uuid.uuid4().hex[:10]
        job = DownloadJob(id=job_id, url=valid_url, vertical=bool(vertical))
        with self._lock:
            self._jobs[job_id] = job

        thread = threading.Thread(
            target=self._run_job,
            args=(job_id, valid_url, start_sec, end_sec, bool(vertical)),
            daemon=True,
        )
        thread.start()
        return job

    def get_job(self, job_id: str) -> DownloadJob | None:
        with self._lock:
            return self._jobs.get(job_id)

    def list_jobs(self) -> list[dict[str, Any]]:
        with self._lock:
            return [j.to_dict() for j in sorted(self._jobs.values(), key=lambda x: x.created_at, reverse=True)]

    def _update_job(self, job_id: str, **updates: Any) -> None:
        with self._lock:
            job = self._jobs.get(job_id)
            if not job:
                return
            for key, value in updates.items():
                setattr(job, key, value)

    def _run_job(
        self,
        job_id: str,
        url: str,
        start_sec: float | None,
        end_sec: float | None,
        vertical: bool,
    ) -> None:
        self._update_job(job_id, status="downloading")
        # Include job_id prefix so concurrent downloads never collide on filename.
        template = str(self.output_dir / f"{job_id}_%(title).60B.%(ext)s")
        try:
            log_event(f"Starting download job {job_id}: {url}")
            cmd = build_download_command(url, template, start_sec=start_sec, end_sec=end_sec)
            if run_logged_subprocess(cmd, timeout=300) != 0:
                raise RuntimeError("yt-dlp download failed (see live log).")

            matches = sorted(self.output_dir.glob(f"{job_id}_*.mp4"), key=lambda p: p.stat().st_mtime, reverse=True)
            if not matches:
                raise RuntimeError("Download finished but output MP4 was not found.")
            raw_path = matches[0]
            sanitized_name = SAFE_FILENAME_RE.sub("_", raw_path.name)
            if sanitized_name != raw_path.name:
                clean_path = raw_path.with_name(sanitized_name)
                raw_path.rename(clean_path)
                raw_path = clean_path

            if vertical:
                self._update_job(job_id, status="processing")
                vert_path = raw_path.with_name(f"{raw_path.stem}_9x16.mp4")
                ff_cmd = [
                    "ffmpeg",
                    "-y",
                    "-i",
                    str(raw_path),
                    "-vf",
                    "crop=ih*9/16:ih,scale=1080:1920",
                    "-c:v",
                    "libx264",
                    "-preset",
                    "fast",
                    "-crf",
                    "22",
                    "-c:a",
                    "aac",
                    "-movflags",
                    "+faststart",
                    str(vert_path),
                ]
                ff_proc = subprocess.run(ff_cmd, capture_output=True, text=True, check=False, timeout=300)
                if ff_proc.returncode != 0:
                    raise RuntimeError(ff_proc.stderr.strip() or "ffmpeg 9:16 crop failed.")
                raw_path.unlink(missing_ok=True)
                raw_path = vert_path

            self._update_job(job_id, status="done", filename=raw_path.name)
        except Exception as exc:  # noqa: BLE001 - capture background failure for UI reporting
            self._update_job(job_id, status="error", error=str(exc))


def list_downloaded_clips(output_dir: Path) -> list[dict[str, Any]]:
    """Return metadata for all MP4 clips stored in output_dir."""
    if not output_dir.exists():
        return []
    clips = []
    for path in sorted(output_dir.glob("*.mp4"), key=lambda p: p.stat().st_mtime, reverse=True):
        stat = path.stat()
        clips.append(
            {
                "filename": path.name,
                "size_bytes": stat.st_size,
                "modified_at": stat.st_mtime,
                "url": f"/downloads/{path.name}",
            }
        )
    return clips
