"""Automated pipeline: search viral Shorts -> download -> extract tags -> schedule/post."""

from __future__ import annotations

import argparse
import datetime as dt
import json
import subprocess
import time
from pathlib import Path
from typing import Any

from clip_service import (
    SAFE_FILENAME_RE,
    build_download_command,
    fetch_channel_shorts,
    log_event,
    run_logged_subprocess,
    search_viral_clips,
)
from tiktok_poster import (
    extract_description_and_hashtags,
    load_post_queue,
    load_tiktok_token,
    pick_random_post_time,
    post_video_to_tiktok,
    save_post_queue,
)

BASE_DIR = Path(__file__).resolve().parent
DEFAULT_CONFIG_PATH = BASE_DIR / "schedule_config.json"
DOWNLOADS_DIR = BASE_DIR / "downloads"
POST_QUEUE_PATH = DOWNLOADS_DIR / "post_queue.json"


def load_schedule_config(config_path: Path = DEFAULT_CONFIG_PATH) -> dict[str, Any]:
    """Load sources, limits, and random posting windows from schedule_config.json."""
    if not config_path.is_file():
        return {
            "sources": ["https://www.youtube.com/@ShxtsnGigsReacts", "ishowspeed", "kaicenat"],
            "max_duration_seconds": 90,
            "clips_per_run": 3,
            "vertical_crop": False,
            "post_windows": ["12:00-13:30", "17:30-19:30", "20:30-22:30"],
            "poll_interval_minutes": 60,
        }
    return json.loads(config_path.read_text(encoding="utf-8"))


def _download_sync(url: str, clip_id: str, output_dir: Path, vertical: bool = False) -> str:
    """Download a Short synchronously and optionally crop to 9:16."""
    output_dir.mkdir(parents=True, exist_ok=True)
    template = str(output_dir / f"{clip_id}_%(title).60B.%(ext)s")
    log_event(f"Downloading Short {clip_id}: {url}")
    cmd = build_download_command(url, template)
    if run_logged_subprocess(cmd, timeout=300) != 0:
        raise RuntimeError(f"yt-dlp failed for {url}")

    matches = sorted(output_dir.glob(f"{clip_id}_*.mp4"), key=lambda p: p.stat().st_mtime, reverse=True)
    if not matches:
        raise RuntimeError(f"MP4 not found after downloading {url}")

    raw_path = matches[0]
    clean_name = SAFE_FILENAME_RE.sub("_", raw_path.name)
    if clean_name != raw_path.name:
        clean_path = raw_path.with_name(clean_name)
        raw_path.rename(clean_path)
        raw_path = clean_path

    if vertical:
        log_event(f"Cropping {raw_path.name} to 9:16 vertical...")
        vert_path = raw_path.with_name(f"{raw_path.stem}_9x16.mp4")
        ff_cmd = [
            "ffmpeg", "-y", "-i", str(raw_path),
            "-vf", "crop=ih*9/16:ih,scale=1080:1920",
            "-c:v", "libx264", "-preset", "fast", "-crf", "22",
            "-c:a", "aac", "-movflags", "+faststart", str(vert_path),
        ]
        if run_logged_subprocess(ff_cmd, timeout=300) != 0:
            raise RuntimeError("ffmpeg 9:16 crop failed.")
        raw_path.unlink(missing_ok=True)
        raw_path = vert_path

    log_event(f"Saved MP4: {raw_path.name}")
    return raw_path.name


def run_once(
    config_path: Path = DEFAULT_CONFIG_PATH,
    downloads_dir: Path = DOWNLOADS_DIR,
    queue_path: Path = POST_QUEUE_PATH,
) -> dict[str, Any]:
    """Run one full cycle: fetch viral Shorts, download new ones, extract tags, schedule."""
    cfg = load_schedule_config(config_path)
    sources = [str(s).strip() for s in cfg.get("sources", []) if str(s).strip()]
    max_dur = int(cfg.get("max_duration_seconds") or 90)
    clips_per_run = max(1, int(cfg.get("clips_per_run") or 3))
    vertical = bool(cfg.get("vertical_crop", False))
    windows = cfg.get("post_windows") or ["16:45-18:45"]

    queue = load_post_queue(queue_path)
    known_ids = {item.get("clip_id") for item in queue}

    log_event(f"Auto pipeline started for {len(sources)} source(s)...")
    pool: list[dict[str, Any]] = []
    for src in sources:
        try:
            log_event(f"Searching Shorts from: {src}")
            if src.startswith(("http://", "https://")):
                items = fetch_channel_shorts(src, max_results=10, max_duration=max_dur)
            else:
                items = search_viral_clips(src, category="all", max_results=8, max_duration=max_dur)
            new_count = 0
            for item in items:
                if item["id"] not in known_ids:
                    known_ids.add(item["id"])
                    pool.append(item)
                    new_count += 1
            log_event(f"Found {len(items)} Shorts from '{src}' ({new_count} new).")
        except Exception as exc:  # noqa: BLE001 - keep pipeline resilient across sources
            log_event(f"Source '{src}' failed: {exc}")
            continue

    pool.sort(key=lambda c: c.get("view_count") or 0, reverse=True)
    added: list[dict[str, Any]] = []

    for clip in pool[:clips_per_run]:
        try:
            filename = _download_sync(clip["url"], clip["id"], downloads_dir, vertical=vertical)
            desc, hashtags = extract_description_and_hashtags(clip)
            post_dt = pick_random_post_time(windows)
            entry = {
                "clip_id": clip["id"],
                "source_url": clip["url"],
                "channel": clip.get("channel"),
                "view_count": clip.get("view_count") or 0,
                "filename": filename,
                "description": desc,
                "hashtags": hashtags,
                "scheduled_at": post_dt.isoformat(timespec="minutes"),
                "status": "scheduled",
            }
            queue.insert(0, entry)
            added.append(entry)
            log_event(f"Scheduled '{filename}' for {entry['scheduled_at']} with {len(hashtags)} hashtag(s).")
        except Exception as exc:  # noqa: BLE001 - continue remaining clips if one fails
            log_event(f"Download failed for {clip['id']}: {exc}")

    posted_count = process_due_posts(queue, downloads_dir)
    save_post_queue(queue_path, queue)
    log_event(f"Pipeline done: downloaded={len(added)}, posted={posted_count}.")
    return {"downloaded": len(added), "posted": posted_count, "added": added}


def process_due_posts(queue: list[dict[str, Any]], downloads_dir: Path) -> int:
    """Post any scheduled clips whose scheduled_at <= now if TIKTOK_ACCESS_TOKEN is set."""
    token = load_tiktok_token(BASE_DIR)
    now = dt.datetime.now()
    posted = 0
    for item in queue:
        if item.get("status") not in {"scheduled", "waiting_tiktok_token"}:
            continue
        try:
            sched = dt.datetime.fromisoformat(str(item.get("scheduled_at")))
        except ValueError:
            continue
        if sched > now:
            continue
        if not token:
            item["status"] = "waiting_tiktok_token"
            continue
        caption = f"{item.get('description', '')} {' '.join(item.get('hashtags') or [])}".strip()
        post_video_to_tiktok(downloads_dir / str(item["filename"]), caption, token)
        item["status"] = "posted"
        item["posted_at"] = now.isoformat(timespec="minutes")
        posted += 1
    return posted


def main() -> None:
    parser = argparse.ArgumentParser(description="OpenTikTok automated viral Shorts pipeline")
    parser.add_argument("--daemon", action="store_true", help="Run continuously on poll_interval_minutes")
    args = parser.parse_args()

    if not args.daemon:
        result = run_once()
        print(f"Pipeline complete: downloaded={result['downloaded']}, posted={result['posted']}")
        return

    print("OpenTikTok auto-pipeline daemon started. Press Ctrl+C to stop.")
    while True:
        cfg = load_schedule_config()
        result = run_once()
        print(f"[{dt.datetime.now().isoformat(timespec='seconds')}] downloaded={result['downloaded']}, posted={result['posted']}")
        time.sleep(max(60, int(cfg.get("poll_interval_minutes") or 60) * 60))


if __name__ == "__main__":
    main()
