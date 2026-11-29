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
    known_video_ids,
    log_event,
    record_downloaded_video,
    run_logged_subprocess,
    search_viral_clips,
    transform_video_for_tiktok,
)
from notifier import notify_async
from tiktok_browser import DEFAULT_SESSION_DIR, has_browser_session, upload_video_browser
from tiktok_poster import (
    extract_description_and_hashtags,
    load_post_queue,
    load_tiktok_token,
    pick_random_post_time,
    post_video_to_tiktok,
    refresh_tiktok_token,
    save_post_queue,
)

BASE_DIR = Path(__file__).resolve().parent
DEFAULT_CONFIG_PATH = BASE_DIR / "schedule_config.json"
DOWNLOADS_DIR = BASE_DIR / "downloads"
POST_QUEUE_PATH = DOWNLOADS_DIR / "post_queue.json"
HISTORY_PATH = DOWNLOADS_DIR / "downloaded_history.json"
FAILED_CLIP_IDS: set[str] = set()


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


def cleanup_posted_files(
    queue: list[dict[str, Any]],
    downloads_dir: Path,
    delete_after_hours: float = 2.0,
    now: dt.datetime | None = None,
) -> int:
    """Delete local MP4s for posted clips once delete_after_hours have elapsed."""
    ref = now or dt.datetime.now()
    deleted = 0
    for item in queue:
        if item.get("status") != "posted" or item.get("file_deleted"):
            continue
        posted_raw = str(item.get("posted_at") or "")
        if not posted_raw:
            continue
        try:
            posted_dt = dt.datetime.fromisoformat(posted_raw)
        except ValueError:
            continue
        if (ref - posted_dt) < dt.timedelta(hours=max(0.0, float(delete_after_hours))):
            continue
        for key in ("filename", "edited_filename"):
            fname = str(item.get(key) or "")
            if fname:
                mp4 = downloads_dir / fname
                if mp4.is_file():
                    mp4.unlink(missing_ok=True)
                    log_event(f"Auto-deleted local MP4 '{fname}' ({delete_after_hours}h after post).")
                    notify_async(f"🗑️ Auto-deleted local MP4 after {delete_after_hours}h: {fname}")
                    deleted += 1
        item["file_deleted"] = True
    return deleted


def is_pre_edited_clip(item: dict[str, Any]) -> bool:
    """Return True if a Short is likely a pre-made #edit/repost already on TikTok."""
    text = f"{item.get('title', '')} {item.get('description', '')} {' '.join(item.get('tags') or [])}".lower()
    return any(tok in text for tok in ("#edit", " edit ", "repost", "compilation"))


def count_clips_added_today(queue: list[dict[str, Any]], today: dt.date | None = None) -> int:
    """Count how many clips are scheduled or posted for a specific date."""
    day_str = (today or dt.date.today()).isoformat()
    total = 0
    for item in queue:
        sched_day = str(item.get("scheduled_at") or "")[:10]
        if sched_day == day_str or (not sched_day and str(item.get("added_date") or "") == day_str):
            total += 1
    return total


def missing_schedule_days(
    queue: list[dict[str, Any]],
    daily_target: int,
    schedule_days: int = 3,
    today: dt.date | None = None,
) -> list[dt.date]:
    """Return each date needing more clips across the rolling N-day window."""
    base_day = today or dt.date.today()
    needed_days: list[dt.date] = []
    for offset in range(max(1, schedule_days)):
        day = base_day + dt.timedelta(days=offset)
        existing = count_clips_added_today(queue, today=day)
        for _ in range(max(0, daily_target - existing)):
            needed_days.append(day)
    return needed_days


def run_once(
    config_path: Path = DEFAULT_CONFIG_PATH,
    downloads_dir: Path = DOWNLOADS_DIR,
    queue_path: Path = POST_QUEUE_PATH,
    sources_override: list[str] | None = None,
    search_enabled: bool = True,
) -> dict[str, Any]:
    """Run one real-time tick: maintain rolling N-day buffer, post due clips, clean old MP4s."""
    cfg = load_schedule_config(config_path)
    raw_sources = sources_override if sources_override else cfg.get("sources", [])
    sources = [str(s).strip() for s in raw_sources if str(s).strip()]
    min_dur = int(cfg.get("min_duration_seconds") or 10)
    max_dur = int(cfg.get("max_duration_seconds") or 90)
    daily_target = max(1, int(cfg.get("clips_per_run") or 4))
    schedule_days = max(1, int(cfg.get("schedule_days") or 3))
    vertical = bool(cfg.get("vertical_crop", False))
    transform_tiktok = bool(cfg.get("transform_for_tiktok", True))
    windows = cfg.get("post_windows") or ["16:45-18:45"]
    delete_after_hours = float(cfg.get("delete_after_hours", 2))

    queue = load_post_queue(queue_path)
    today_date = dt.date.today()
    today_str = today_date.isoformat()
    slots_needed = missing_schedule_days(queue, daily_target, schedule_days=schedule_days, today=today_date)
    needed = len(slots_needed)

    known_ids = {item.get("clip_id") for item in queue} | {
        item.get("source_url") for item in queue if item.get("source_url")
    } | known_video_ids(downloads_dir / "downloaded_history.json", downloads_dir) | FAILED_CLIP_IDS

    added: list[dict[str, Any]] = []
    if needed > 0 and search_enabled:
        log_event(f"{schedule_days}-day buffer ({daily_target}/day) needs {needed} clip(s)...")
        pool: list[dict[str, Any]] = []
        for src in sources:
            try:
                log_event(f"Searching Shorts from: {src}")
                if src.startswith(("http://", "https://")):
                    items = fetch_channel_shorts(src, max_results=25, max_duration=max_dur, min_duration=min_dur)
                elif src.startswith("@"):
                    items = fetch_channel_shorts(f"https://www.youtube.com/{src}", max_results=25, max_duration=max_dur, min_duration=min_dur)
                else:
                    items = search_viral_clips(src, category="all", max_results=15, max_duration=max_dur, min_duration=min_dur, order="viewCount")
                    if not any(it["id"] not in known_ids for it in items):
                        log_event(f"All top-viewed clips for '{src}' already used; checking newest Shorts...")
                        items = search_viral_clips(src, category="all", max_results=15, max_duration=max_dur, min_duration=min_dur, order="date")
                    if " " not in src and not any(it["id"] not in known_ids for it in items):
                        log_event(f"Trying '{src}' as YouTube channel @{src}...")
                        items = fetch_channel_shorts(f"https://www.youtube.com/@{src}", max_results=25, max_duration=max_dur, min_duration=min_dur)
                new_count = 0
                for item in items:
                    if item["id"] not in known_ids and not is_pre_edited_clip(item):
                        known_ids.add(item["id"])
                        pool.append(item)
                        new_count += 1
                log_event(f"Found {len(items)} Shorts from '{src}' ({new_count} new).")
            except Exception as exc:  # noqa: BLE001 - keep pipeline resilient across sources
                log_event(f"Source '{src}' failed: {exc}")
                continue

        pool.sort(key=lambda c: c.get("view_count") or 0, reverse=True)
        for clip in pool:
            if len(added) >= needed:
                break
            target_day = slots_needed[len(added)]
            try:
                filename = _download_sync(clip["url"], clip["id"], downloads_dir, vertical=vertical)
                record_downloaded_video(
                    downloads_dir / "downloaded_history.json",
                    clip["id"],
                    clip["url"],
                    filename,
                )
                desc, hashtags = extract_description_and_hashtags(clip)
                edited_filename = None
                if transform_tiktok:
                    edited_path = transform_video_for_tiktok(
                        downloads_dir / filename,
                        hook_text=desc,
                        duration_sec=float(clip.get("duration") or 30.0),
                    )
                    edited_filename = edited_path.name
                post_dt = pick_random_post_time(windows, target_day=target_day)
                entry = {
                    "clip_id": clip["id"],
                    "source_url": clip["url"],
                    "channel": clip.get("channel"),
                    "view_count": clip.get("view_count") or 0,
                    "filename": filename,
                    "edited_filename": edited_filename,
                    "description": desc,
                    "hashtags": hashtags,
                    "added_date": today_str,
                    "scheduled_at": post_dt.isoformat(timespec="minutes"),
                    "status": "scheduled",
                }
                queue.insert(0, entry)
                added.append(entry)
                log_event(f"Scheduled '{filename}' for {entry['scheduled_at']} with {len(hashtags)} hashtag(s).")
                notify_async(
                    f"📥 Downloaded & Scheduled\n"
                    f"Clip: {desc[:100]}\n"
                    f"Views: {entry['view_count']:,}\n"
                    f"Post time: {entry['scheduled_at']}\n"
                    f"Tags: {' '.join(hashtags)}"
                )
            except Exception as exc:  # noqa: BLE001 - skip broken clip and try next in pool
                FAILED_CLIP_IDS.add(clip["id"])
                for part in downloads_dir.glob(f"{clip['id']}_*.part"):
                    part.unlink(missing_ok=True)
                log_event(f"Download failed for {clip['id']} (skipping): {exc}")
                notify_async(f"⚠️ Download failed for {clip['id']} (trying next clip): {exc}")

    posted_count = process_due_posts(
        queue,
        downloads_dir,
        privacy_level=str(cfg.get("privacy_level") or "SELF_ONLY"),
        upload_mode=str(cfg.get("upload_mode") or "browser"),
        delete_after_hours=delete_after_hours,
    )
    cleaned = cleanup_posted_files(queue, downloads_dir, delete_after_hours=delete_after_hours)
    save_post_queue(queue_path, queue)
    if added or posted_count or cleaned:
        log_event(f"Tick summary: downloaded={len(added)}, posted={posted_count}, cleaned={cleaned}.")
    return {"downloaded": len(added), "posted": posted_count, "cleaned": cleaned, "added": added}


def process_due_posts(
    queue: list[dict[str, Any]],
    downloads_dir: Path,
    privacy_level: str = "SELF_ONLY",
    upload_mode: str = "browser",
    delete_after_hours: float = 2.0,
) -> int:
    """Post any scheduled clips whose scheduled_at <= now via browser or TikTok API."""
    now = dt.datetime.now()
    posted = 0
    for item in queue:
        if item.get("status") not in {"scheduled", "waiting_tiktok_token", "waiting_browser_login"}:
            continue
        try:
            sched = dt.datetime.fromisoformat(str(item.get("scheduled_at")))
        except ValueError:
            continue
        if sched > now:
            continue

        caption = f"{item.get('description', '')} {' '.join(item.get('hashtags') or [])}".strip()
        orig_name = str(item["filename"])
        upload_name = str(item.get("edited_filename") or orig_name)
        video_path = downloads_dir / upload_name
        if not video_path.is_file():
            video_path = downloads_dir / orig_name

        if upload_mode == "browser":
            if not has_browser_session(DEFAULT_SESSION_DIR):
                item["status"] = "waiting_browser_login"
                continue
            try:
                upload_video_browser(video_path, caption, session_dir=DEFAULT_SESSION_DIR)
            except Exception as exc:  # noqa: BLE001 - back off 10m so we don't spam Chrome every 30s
                retry_at = (now + dt.timedelta(minutes=10)).isoformat(timespec="minutes")
                item["scheduled_at"] = retry_at
                log_event(f"Browser upload failed for '{video_path.name}': {exc} (retrying at {retry_at})")
                notify_async(f"⚠️ TikTok upload failed for {video_path.name}: {exc}\nRetrying at {retry_at}")
                continue
            record_downloaded_video(
                downloads_dir / "downloaded_history.json",
                str(item.get("clip_id") or video_path.name.split("_", 1)[0]),
                str(item.get("source_url") or ""),
                video_path.name,
            )
            item["status"] = "posted"
            item["posted_at"] = now.isoformat(timespec="minutes")
            notify_async(f"🚀 Posted to TikTok!\n{caption[:300]}\nFile: {video_path.name}")
            if delete_after_hours <= 0:
                for fn in {orig_name, upload_name}:
                    (downloads_dir / fn).unlink(missing_ok=True)
                item["file_deleted"] = True
                log_event(f"Deleted local MP4s for '{orig_name}' after upload.")
            posted += 1
            continue

        token = load_tiktok_token(BASE_DIR)
        if not token:
            item["status"] = "waiting_tiktok_token"
            continue
        log_event(f"Posting '{item['filename']}' to TikTok ({privacy_level})...")
        try:
            res = post_video_to_tiktok(video_path, caption, token, privacy_level=privacy_level)
        except RuntimeError as exc:
            if "401" not in str(exc):
                raise
            log_event("TikTok access token expired; refreshing via TIKTOK_REFRESH_TOKEN...")
            token = refresh_tiktok_token(BASE_DIR)
            res = post_video_to_tiktok(video_path, caption, token, privacy_level=privacy_level)
        record_downloaded_video(
            downloads_dir / "downloaded_history.json",
            str(item.get("clip_id") or video_path.name.split("_", 1)[0]),
            str(item.get("source_url") or ""),
            video_path.name,
        )
        item["status"] = "posted"
        item["publish_id"] = res.get("publish_id")
        item["posted_at"] = now.isoformat(timespec="minutes")
        if delete_after_hours <= 0:
            video_path.unlink(missing_ok=True)
            item["file_deleted"] = True
            log_event(f"Deleted local MP4 '{video_path.name}' after upload.")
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
