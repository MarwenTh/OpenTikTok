"""Extracts description/hashtags, schedules random post times, and posts to TikTok."""

from __future__ import annotations

import datetime as dt
import json
import os
import random
import re
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

HASHTAG_RE = re.compile(r"#[A-Za-z0-9_]+")
TIKTOK_INIT_URL = "https://open.tiktokapis.com/v2/post/publish/video/init/"


def load_dotenv_value(dotenv_path: Path, keys: tuple[str, ...]) -> str:
    """Read the first matching key from a .env file without external dependencies."""
    if not dotenv_path.is_file():
        return ""
    try:
        for raw_line in dotenv_path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            if k.strip() in keys:
                return v.strip().strip('"').strip("'")
    except OSError:
        return ""
    return ""


def load_tiktok_token(base_dir: Path) -> str:
    """Load TikTok API access token from environment or .env."""
    keys = ("TIKTOK_ACCESS_TOKEN", "TIKTOK_API_KEY")
    for key in keys:
        val = os.environ.get(key, "").strip()
        if val:
            return val
    return load_dotenv_value(base_dir / ".env", keys)


def extract_description_and_hashtags(item: dict[str, Any]) -> tuple[str, list[str]]:
    """Extract clean description text and deduplicated #hashtags from clip metadata."""
    raw_desc = str(item.get("description") or "").strip()
    title = str(item.get("title") or "").strip()
    source_text = raw_desc or title

    found_tags = HASHTAG_RE.findall(f"{title} {raw_desc}")
    seen: set[str] = set()
    hashtags: list[str] = []
    for tag in found_tags:
        low = tag.lower()
        if low not in seen:
            seen.add(low)
            hashtags.append(tag)

    if not hashtags:
        for t in item.get("tags") or []:
            clean = re.sub(r"[^A-Za-z0-9_]", "", str(t))
            if clean and f"#{clean.lower()}" not in seen:
                seen.add(f"#{clean.lower()}")
                hashtags.append(f"#{clean}")
            if len(hashtags) >= 6:
                break

    clean_desc = HASHTAG_RE.sub("", source_text)
    clean_desc = re.sub(r"\s+", " ", clean_desc).strip() or title
    return clean_desc[:300], hashtags[:8]


DAY_KEYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


def _windows_for_day(post_windows: list[str] | dict[str, list[str]], day: dt.date) -> list[str]:
    """Resolve HH:MM-HH:MM windows for a specific date from list or day-keyed dict."""
    if isinstance(post_windows, dict):
        day_key = DAY_KEYS[day.weekday()]
        return list(post_windows.get(day_key) or post_windows.get("default") or ["16:45-18:45"])
    return list(post_windows or ["16:45-18:45"])


def pick_random_post_time(
    post_windows: list[str] | dict[str, list[str]],
    now: dt.datetime | None = None,
) -> dt.datetime:
    """Pick a random future datetime within one of the configured HH:MM-HH:MM windows."""
    ref = now or dt.datetime.now()
    candidates: list[tuple[dt.datetime, dt.datetime]] = []

    for day_offset in (0, 1):
        day = ref.date() + dt.timedelta(days=day_offset)
        for win in _windows_for_day(post_windows, day):
            if "-" not in win:
                continue
            start_s, end_s = [p.strip() for p in win.split("-", 1)]
            sh, sm = [int(x) for x in start_s.split(":", 1)]
            eh, em = [int(x) for x in end_s.split(":", 1)]
            start_dt = dt.datetime.combine(day, dt.time(sh, sm))
            end_dt = dt.datetime.combine(day, dt.time(eh, em))
            if end_dt <= start_dt:
                continue
            effective_start = max(start_dt, ref + dt.timedelta(minutes=1))
            if effective_start < end_dt:
                candidates.append((effective_start, end_dt))
        if candidates:
            break

    if not candidates:
        return ref + dt.timedelta(hours=1)

    win_start, win_end = random.choice(candidates)
    span_sec = int((win_end - win_start).total_seconds())
    return win_start + dt.timedelta(seconds=random.randint(0, max(0, span_sec)))


def load_post_queue(queue_path: Path) -> list[dict[str, Any]]:
    """Load scheduled/posted TikTok items from disk."""
    if not queue_path.is_file():
        return []
    try:
        data = json.loads(queue_path.read_text(encoding="utf-8"))
        return list(data) if isinstance(data, list) else []
    except (json.JSONDecodeError, OSError):
        return []


def save_post_queue(queue_path: Path, items: list[dict[str, Any]]) -> None:
    """Persist scheduled/posted TikTok items to disk."""
    queue_path.parent.mkdir(parents=True, exist_ok=True)
    queue_path.write_text(json.dumps(items[:100], indent=2), encoding="utf-8")


def post_video_to_tiktok(video_path: Path, caption: str, access_token: str) -> dict[str, Any]:
    """Initialize a TikTok Content Posting API v2 upload (requires TIKTOK_ACCESS_TOKEN)."""
    if not access_token:
        raise ValueError("TIKTOK_ACCESS_TOKEN is not configured in .env.")
    if not video_path.is_file():
        raise FileNotFoundError(f"Video file not found: {video_path}")

    size = video_path.stat().st_size
    payload = {
        "post_info": {
            "title": caption[:2200],
            "privacy_level": "PUBLIC_TO_EVERYONE",
        },
        "source_info": {
            "source": "FILE_UPLOAD",
            "video_size": size,
            "chunk_size": size,
            "total_chunk_count": 1,
        },
    }
    req = urllib.request.Request(
        TIKTOK_INIT_URL,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {access_token}",
            "Content-Type": "application/json; charset=UTF-8",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="ignore")
        raise RuntimeError(f"TikTok API error ({exc.code}): {detail[:200]}") from exc
