"""Core service for searching, analyzing, and downloading viral YouTube clips."""

from __future__ import annotations

import datetime as dt
import json
import os
import re
import shutil
import subprocess
import textwrap
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

YOUTUBE_API_BASE = "https://www.googleapis.com/youtube/v3"
ISO_DUR_RE = re.compile(r"^PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?$")
BASE_DIR = Path(__file__).resolve().parent

LOG_BUFFER: deque[str] = deque(maxlen=250)
LOG_LOCK = threading.Lock()
ACTIVITY_LOG_PATH = BASE_DIR / "downloads" / "activity.log"


def log_event(message: str) -> None:
    """Print, buffer, and persist a timestamped real-time log line."""
    ts = dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    line = f"[{ts}] {message}"
    with LOG_LOCK:
        LOG_BUFFER.append(line)
        try:
            ACTIVITY_LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
            with ACTIVITY_LOG_PATH.open("a", encoding="utf-8") as fh:
                fh.write(line + "\n")
        except OSError:
            pass
    print(line, flush=True)


def get_logs() -> list[str]:
    """Return recent real-time log lines, seeding from activity.log if empty."""
    with LOG_LOCK:
        if not LOG_BUFFER and ACTIVITY_LOG_PATH.is_file():
            try:
                tail = ACTIVITY_LOG_PATH.read_text(encoding="utf-8", errors="replace").splitlines()[-200:]
                LOG_BUFFER.extend(tail)
            except OSError:
                pass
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
YT_ID_RE = re.compile(r"(?:shorts/|v=|youtu\.be/)([A-Za-z0-9_-]{11})")
TIKTOK_ID_RE = re.compile(r"/video/(\d+)")


def extract_video_id(url: str) -> str:
    """Extract a canonical video ID from a YouTube or TikTok URL."""
    for pattern in (YT_ID_RE, TIKTOK_ID_RE):
        m = pattern.search(url)
        if m:
            return m.group(1)
    return url.strip()


def load_download_history(history_path: Path) -> list[dict[str, Any]]:
    """Load the persistent log of all downloaded video IDs."""
    if not history_path.is_file():
        return []
    try:
        data = json.loads(history_path.read_text(encoding="utf-8"))
        return list(data) if isinstance(data, list) else []
    except (json.JSONDecodeError, OSError):
        return []


def known_video_ids(history_path: Path, downloads_dir: Path | None = None) -> set[str]:
    """Return all video IDs from history log and existing MP4 filenames."""
    ids = {str(item.get("video_id")) for item in load_download_history(history_path) if item.get("video_id")}
    if downloads_dir and downloads_dir.is_dir():
        for mp4 in downloads_dir.glob("*.mp4"):
            prefix = mp4.name.split("_", 1)[0]
            if prefix:
                ids.add(prefix)
    return ids


def record_downloaded_video(
    history_path: Path,
    video_id: str,
    url: str,
    filename: str,
) -> list[dict[str, Any]]:
    """Log a downloaded clip to prevent duplicate downloads in future runs."""
    items = load_download_history(history_path)
    if any(i.get("video_id") == video_id for i in items):
        return items
    items.insert(
        0,
        {
            "video_id": video_id,
            "url": url,
            "filename": filename,
            "downloaded_at": dt.datetime.now().isoformat(timespec="minutes"),
        },
    )
    history_path.parent.mkdir(parents=True, exist_ok=True)
    history_path.write_text(json.dumps(items[:500], indent=2), encoding="utf-8")
    return items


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


def load_youtube_api_key(base_dir: Path = BASE_DIR) -> str:
    """Load YOUTUBE_API_KEY from environment or .env."""
    val = os.environ.get("YOUTUBE_API_KEY", "").strip()
    if val:
        return val
    dotenv = base_dir / ".env"
    if dotenv.is_file():
        try:
            for raw in dotenv.read_text(encoding="utf-8").splitlines():
                line = raw.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                if k.strip() == "YOUTUBE_API_KEY":
                    return v.strip().strip('"').strip("'")
        except OSError:
            pass
    return ""


def parse_iso8601_duration(iso_str: str) -> int:
    """Convert YouTube ISO-8601 duration (e.g. PT1M15S) to total seconds."""
    m = ISO_DUR_RE.match((iso_str or "").strip())
    if not m:
        return 0
    hrs, mins, secs = (int(x or 0) for x in m.groups())
    return hrs * 3600 + mins * 60 + secs


def _yt_api_get(endpoint: str, params: dict[str, Any], api_key: str) -> dict[str, Any]:
    """Perform a GET request against YouTube Data API v3."""
    query = urllib.parse.urlencode({**params, "key": api_key})
    req = urllib.request.Request(f"{YOUTUBE_API_BASE}/{endpoint}?{query}", method="GET")
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="ignore")
        raise RuntimeError(f"YouTube API error ({exc.code}): {detail[:200]}") from exc


def _hydrate_youtube_videos(
    video_ids: list[str],
    api_key: str,
    max_duration: int,
    limit: int,
    min_duration: int = 10,
) -> list[dict[str, Any]]:
    """Fetch full snippet, duration, tags, and view_count for video IDs via YouTube Data API."""
    if not video_ids:
        return []
    data = _yt_api_get(
        "videos",
        {"part": "snippet,contentDetails,statistics", "id": ",".join(video_ids[:50])},
        api_key,
    )
    results: list[dict[str, Any]] = []
    for item in data.get("items") or []:
        vid = item.get("id")
        snippet = item.get("snippet") or {}
        details = item.get("contentDetails") or {}
        stats = item.get("statistics") or {}
        duration = parse_iso8601_duration(details.get("duration") or "")
        if not vid or duration < min_duration or duration > max_duration:
            continue
        thumbs = snippet.get("thumbnails") or {}
        thumb_url = (
            (thumbs.get("high") or thumbs.get("medium") or thumbs.get("default") or {}).get("url")
            or f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg"
        )
        results.append(
            {
                "id": vid,
                "url": f"https://www.youtube.com/shorts/{vid}",
                "title": snippet.get("title") or "Untitled",
                "description": (snippet.get("description") or "")[:500],
                "tags": list(snippet.get("tags") or []),
                "channel": snippet.get("channelTitle") or "Unknown",
                "duration": duration,
                "duration_string": format_timestamp(duration),
                "view_count": int(stats.get("viewCount") or 0),
                "thumbnail": thumb_url,
            }
        )
    results.sort(key=lambda r: r.get("view_count") or 0, reverse=True)
    return results[:limit]


def search_viral_clips(
    query: str,
    category: str = "all",
    max_results: int = 12,
    max_duration: int = 90,
    min_duration: int = 10,
    order: str = "viewCount",
) -> list[dict[str, Any]]:
    """Search YouTube Shorts strictly via YouTube Data API v3 and rank by view count."""
    cleaned_query = query.strip()
    if not cleaned_query:
        raise ValueError("Search query cannot be empty.")

    api_key = load_youtube_api_key()
    if not api_key:
        raise ValueError("YOUTUBE_API_KEY is missing in .env.")

    limit = max(1, min(int(max_results), 25))
    dur_cap = max(15, min(int(max_duration), 180))

    if category == "streamers":
        suffix = " stream"
    elif category == "podcasts":
        suffix = " podcast"
    else:
        suffix = ""

    log_event(f"YouTube Data API search ({order}): '{cleaned_query}{suffix}'")
    search_data = _yt_api_get(
        "search",
        {
            "part": "id",
            "type": "video",
            "videoDuration": "short",
            "order": order,
            "maxResults": min(35, limit * 2),
            "q": f"{cleaned_query}{suffix}",
        },
        api_key,
    )
    ids = [
        (it.get("id") or {}).get("videoId")
        for it in (search_data.get("items") or [])
        if (it.get("id") or {}).get("videoId")
    ]
    return _hydrate_youtube_videos(ids, api_key, dur_cap, limit, min_duration=min_duration)


def _escape_drawtext(text: str) -> str:
    """Sanitize and wrap hook text for ffmpeg drawtext without breaking filter_complex quotes."""
    ascii_clean = text.encode("ascii", "ignore").decode("ascii").strip()
    if not ascii_clean:
        return ""
    wrapped = textwrap.fill(ascii_clean, width=30)
    lines = wrapped.splitlines()[:2]
    joined = "\n".join(lines)
    return (
        joined.replace("\\", "\\\\")
        .replace(":", "\\:")
        .replace("'", "")
        .replace("%", "\\%")
    )


def build_tiktok_transform_command(
    input_path: Path,
    output_path: Path,
    hook_text: str = "",
    duration_sec: float = 30.0,
) -> list[str]:
    """Build a non-destructive ffmpeg command with framing, progress bar, and audio EQ."""
    draw_part = ""
    escaped = _escape_drawtext(hook_text)
    if escaped:
        font_opt = ""
        for font_candidate in ("C:/Windows/Fonts/arialbd.ttf", "C:/Windows/Fonts/arial.ttf"):
            if Path(font_candidate).is_file():
                font_opt = f"fontfile='{font_candidate.replace(':', '\\:')}'\\:"
                break
        draw_part = (
            f",drawtext={font_opt}text='{escaped}':fontcolor=white:fontsize=36:"
            "x=(w-text_w)/2:y=55:box=1:boxcolor=black@0.72:boxborderw=14"
        )

    eff_dur = max(3.0, round((float(duration_sec or 30.0) - 0.8) / 1.05, 2))
    filter_complex = (
        "[0:v]split=2[bg][fg];"
        "[bg]scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,"
        "boxblur=25:5,eq=brightness=-0.12,setpts=PTS/1.05[bgb];"
        "[fg]scale=940:1620:force_original_aspect_ratio=decrease:flags=lanczos,"
        "eq=contrast=1.05:saturation=1.08:brightness=0.02,setpts=PTS/1.05[fgc];"
        f"[bgb][fgc]overlay=(W-w)/2:(H-h)/2:shortest=1{draw_part}[base];"
        "color=c=0xccff00@0.9:s=1080x8[bar];"
        f"[base][bar]overlay=x='-W+min(W,W*t/{eff_dur})':y=H-8:shortest=1[v]"
    )

    return [
        "ffmpeg",
        "-y",
        "-ss",
        "0.8",
        "-i",
        str(input_path),
        "-map_metadata",
        "-1",
        "-filter_complex",
        filter_complex,
        "-map",
        "[v]",
        "-map",
        "0:a?",
        "-af",
        "asetrate=44100*1.03,aresample=44100,atempo=1.02,equalizer=f=300:width_type=h:width=200:g=2,equalizer=f=3000:width_type=h:width=1000:g=-2",
        "-c:v",
        "libx264",
        "-preset",
        "fast",
        "-crf",
        "23",
        "-c:a",
        "aac",
        "-b:a",
        "160k",
        "-movflags",
        "+faststart",
        str(output_path),
    ]


def transform_video_for_tiktok(
    input_path: Path,
    hook_text: str = "",
    duration_sec: float = 30.0,
) -> Path:
    """Create a separate _edited.mp4 copy so the original downloaded video stays untouched."""
    output_path = input_path.with_name(f"{input_path.stem}_edited.mp4")
    log_event(f"Creating TikTok-ready copy '{output_path.name}' (original kept untouched)...")
    cmd = build_tiktok_transform_command(input_path, output_path, hook_text=hook_text, duration_sec=duration_sec)
    if run_logged_subprocess(cmd, timeout=300) != 0 or not output_path.is_file():
        raise RuntimeError(f"ffmpeg transform failed for {input_path.name}")
    return output_path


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
    min_duration: int = 10,
) -> list[dict[str, Any]]:
    """Fetch recent Shorts from a YouTube channel strictly via YouTube Data API v3."""
    target_url = normalize_shorts_channel_url(channel_url)
    api_key = load_youtube_api_key()
    if not api_key:
        raise ValueError("YOUTUBE_API_KEY is missing in .env.")

    limit = max(1, min(int(max_results), 30))
    dur_cap = max(15, min(int(max_duration), 180))

    parsed = urlparse(target_url)
    parts = [p for p in parsed.path.split("/") if p]
    ch_params: dict[str, Any] = {"part": "contentDetails"}
    if parts and parts[0].startswith("@"):
        ch_params["forHandle"] = parts[0].lstrip("@")
    elif len(parts) >= 2 and parts[0] == "channel":
        ch_params["id"] = parts[1]
    else:
        raise ValueError(f"Unsupported YouTube channel URL: {channel_url}")

    log_event(f"YouTube Data API channel fetch: {target_url}")
    ch_data = _yt_api_get("channels", ch_params, api_key)
    ch_items = ch_data.get("items") or []
    uploads_id = (
        (ch_items[0].get("contentDetails") or {})
        .get("relatedPlaylists", {})
        .get("uploads")
        if ch_items
        else None
    )
    if not uploads_id:
        raise RuntimeError(f"Could not find uploads playlist for channel: {channel_url}")

    pl_data = _yt_api_get(
        "playlistItems",
        {"part": "contentDetails", "playlistId": uploads_id, "maxResults": 50},
        api_key,
    )
    ids = [
        (it.get("contentDetails") or {}).get("videoId")
        for it in (pl_data.get("items") or [])
        if (it.get("contentDetails") or {}).get("videoId")
    ]
    return _hydrate_youtube_videos(ids, api_key, dur_cap, limit, min_duration=min_duration)


def _escape_drawtext(text: str) -> str:
    """Sanitize and wrap hook text for ffmpeg drawtext without breaking filter_complex quotes."""
    ascii_clean = text.encode("ascii", "ignore").decode("ascii").strip()
    if not ascii_clean:
        return ""
    wrapped = textwrap.fill(ascii_clean, width=30)
    lines = wrapped.splitlines()[:2]
    joined = "\n".join(lines)
    return (
        joined.replace("\\", "\\\\")
        .replace(":", "\\:")
        .replace("'", "")
        .replace("%", "\\%")
    )


def build_tiktok_transform_command(
    input_path: Path,
    output_path: Path,
    hook_text: str = "",
    duration_sec: float = 30.0,
) -> list[str]:
    """Build a non-destructive ffmpeg command with framing, progress bar, and audio EQ."""
    draw_part = ""
    escaped = _escape_drawtext(hook_text)
    if escaped:
        font_opt = ""
        for font_candidate in ("C:/Windows/Fonts/arialbd.ttf", "C:/Windows/Fonts/arial.ttf"):
            if Path(font_candidate).is_file():
                font_opt = f"fontfile='{font_candidate.replace(':', '\\:')}'\\:"
                break
        draw_part = (
            f",drawtext={font_opt}text='{escaped}':fontcolor=white:fontsize=36:"
            "x=(w-text_w)/2:y=55:box=1:boxcolor=black@0.72:boxborderw=14"
        )

    eff_dur = max(3.0, round((float(duration_sec or 30.0) - 0.8) / 1.05, 2))
    filter_complex = (
        "[0:v]split=2[bg][fg];"
        "[bg]scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,"
        "boxblur=25:5,eq=brightness=-0.12,setpts=PTS/1.05[bgb];"
        "[fg]scale=940:1620:force_original_aspect_ratio=decrease:flags=lanczos,"
        "eq=contrast=1.05:saturation=1.08:brightness=0.02,setpts=PTS/1.05[fgc];"
        f"[bgb][fgc]overlay=(W-w)/2:(H-h)/2:shortest=1{draw_part}[base];"
        "color=c=0xccff00@0.9:s=1080x8[bar];"
        f"[base][bar]overlay=x='-W+min(W,W*t/{eff_dur})':y=H-8:shortest=1[v]"
    )

    return [
        "ffmpeg",
        "-y",
        "-ss",
        "0.8",
        "-i",
        str(input_path),
        "-map_metadata",
        "-1",
        "-filter_complex",
        filter_complex,
        "-map",
        "[v]",
        "-map",
        "0:a?",
        "-af",
        "asetrate=44100*1.03,aresample=44100,atempo=1.02,equalizer=f=300:width_type=h:width=200:g=2,equalizer=f=3000:width_type=h:width=1000:g=-2",
        "-c:v",
        "libx264",
        "-preset",
        "fast",
        "-crf",
        "23",
        "-c:a",
        "aac",
        "-b:a",
        "160k",
        "-movflags",
        "+faststart",
        str(output_path),
    ]


def transform_video_for_tiktok(
    input_path: Path,
    hook_text: str = "",
    duration_sec: float = 30.0,
) -> Path:
    """Create a separate _edited.mp4 copy so the original downloaded video stays untouched."""
    output_path = input_path.with_name(f"{input_path.stem}_edited.mp4")
    log_event(f"Creating TikTok-ready copy '{output_path.name}' (original kept untouched)...")
    cmd = build_tiktok_transform_command(input_path, output_path, hook_text=hook_text, duration_sec=duration_sec)
    if run_logged_subprocess(cmd, timeout=300) != 0 or not output_path.is_file():
        raise RuntimeError(f"ffmpeg transform failed for {input_path.name}")
    return output_path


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
            # Extend up to +10s if the heatmap is still peaking right after end.
            max_tail = min(duration, end + 10.0) if duration > 0 else end + 10.0
            for pt in heatmap:
                ps = float(pt.get("start_time") or 0)
                pe = float(pt.get("end_time") or 0)
                if ps <= end + 1.0 and pe > end and float(pt.get("value") or 0) >= 0.65:
                    end = min(max_tail, pe)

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
            if top_k > 0 and len(selected) >= top_k:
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

    max_possible = max(1, int(duration // clip_seconds))
    count = max_possible if top_k <= 0 else min(top_k, max_possible)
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
    duration = info.get("duration") or 0
    moments: list[dict[str, Any]] = []
    try:
        import tempfile
        from vod_clipper import fetch_vod_subtitles_json3, rank_viral_moments_from_transcript

        with tempfile.TemporaryDirectory() as tmp_sub:
            j3 = fetch_vod_subtitles_json3(valid_url, Path(tmp_sub))
            if j3:
                moments = rank_viral_moments_from_transcript(
                    j3,
                    duration=float(duration or 0),
                    clip_seconds=clip_seconds,
                    top_k=top_k,
                    heatmap=info.get("heatmap"),
                )
    except Exception as exc:  # noqa: BLE001
        log_event(f"Transcript moment scoring skipped ({exc}); using heatmap/interval fallback.")

    if not moments:
        moments = extract_viral_moments(info, top_k=top_k, clip_seconds=clip_seconds)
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
        "analysis_mode": moments[0].get("source", "interval") if moments else "interval",
        "moments": moments,
    }


def build_download_command(
    url: str,
    output_template: str,
    start_sec: float | None = None,
    end_sec: float | None = None,
) -> list[str]:
    """Construct the yt-dlp CLI command for downloading a full clip or time section."""
    is_section = start_sec is not None and end_sec is not None
    if is_section and (end_sec <= start_sec or start_sec < 0):
        raise ValueError("end_sec must be greater than start_sec (>= 0).")

    # VOD section cuts prefer 720p30 HLS (4x smaller than 1080p DASH, 2x smaller than 720p60).
    fmt = (
        "bestvideo[height<=720][fps<=30][vcodec^=avc1][protocol^=m3u8]+bestaudio[protocol^=m3u8]/"
        "bestvideo[height<=720][vcodec^=avc1][protocol^=m3u8]+bestaudio[protocol^=m3u8]/"
        "bestvideo[height<=720][fps<=30][vcodec^=avc1][ext=mp4]+bestaudio[ext=m4a]/"
        "bestvideo[height<=720][vcodec^=avc1][ext=mp4]+bestaudio[ext=m4a]/"
        "bestvideo[height<=720][ext=mp4]+bestaudio[ext=m4a]/best"
        if is_section
        else "bestvideo[height<=1080][vcodec^=avc1][ext=mp4]+bestaudio[ext=m4a]/"
        "bestvideo[height<=1080][ext=mp4]+bestaudio[ext=m4a]/best[height<=1080][ext=mp4]/best"
    )
    cmd = [
        "yt-dlp",
        "-4",
        "--no-playlist",
        "--no-warnings",
        "--no-update",
        "--no-continue",
        "--newline",
        "--socket-timeout",
        "15",
        "--retries",
        "3",
        "--fragment-retries",
        "3",
        "-f",
        fmt,
        "--merge-output-format",
        "mp4",
        "-o",
        output_template,
    ]
    if shutil.which("node"):
        cmd.extend(["--js-runtimes", "node", "--remote-components", "ejs:github"])
    if is_section:
        # Stream-copy the section fast with HTTP reconnect/timeout so stalled TCP segments recover.
        cmd.extend(
            [
                "--no-check-formats",
                "--downloader-args",
                "ffmpeg_i:-reconnect 1 -reconnect_streamed 1 -reconnect_delay_max 5 -rw_timeout 15000000",
                "--download-sections",
                f"*{start_sec}-{end_sec}",
            ]
        )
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
            record_downloaded_video(
                self.output_dir / "downloaded_history.json",
                extract_video_id(url),
                url,
                raw_path.name,
            )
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
