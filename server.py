"""HTTP server exposing the OpenTikTok viral clip downloader UI and JSON API."""

from __future__ import annotations

import datetime as dt
import json
import mimetypes
import os
import subprocess
import sys
import threading
import time
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, quote, unquote, urlparse

from auto_pipeline import DEFAULT_CONFIG_PATH, HISTORY_PATH, POST_QUEUE_PATH, load_schedule_config, run_once
from clip_service import (
    JobManager,
    analyze_video,
    get_logs,
    list_downloaded_clips,
    load_download_history,
    log_event,
    record_downloaded_video,
    resolve_download_path,
    search_viral_clips,
)
from notifier import notify_async
from tiktok_browser import DEFAULT_SESSION_DIR, has_browser_session, login_tiktok_browser, upload_video_browser
from tiktok_poster import (
    build_tiktok_auth_url,
    exchange_code_for_token,
    extract_description_and_hashtags,
    load_post_queue,
    load_tiktok_oauth_config,
    load_tiktok_token,
    save_post_queue,
)
from vod_clipper import cut_vod_moment

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"
DOWNLOADS_DIR = BASE_DIR / "downloads"

JOB_MANAGER = JobManager(DOWNLOADS_DIR)
PIPELINE_LOCK = threading.Lock()
PIPELINE_RUNNING = False
PIPELINE_MODE = "full"  # "full" | "publish_only"
PIPELINE_STOP_EVENT = threading.Event()
PIPELINE_WAKE_EVENT = threading.Event()

VOD_FEED_LOCK = threading.Lock()
VOD_EVENT_SEQ = 0
VOD_FEED: dict[str, Any] = {
    "active": None,
    "queued_count": 0,
    "completed_count": 0,
    "total_count": 0,
    "events": [],
}


def _push_feed_event(kind: str, title: str, detail: str = "") -> None:
    """Append a structured studio notification event for the Next.js sileo toast feed."""
    global VOD_EVENT_SEQ
    with VOD_FEED_LOCK:
        VOD_EVENT_SEQ += 1
        VOD_FEED["events"].append(
            {
                "id": VOD_EVENT_SEQ,
                "kind": kind,
                "title": title,
                "detail": detail,
                "ts": dt.datetime.now().strftime("%H:%M:%S"),
            }
        )
        if len(VOD_FEED["events"]) > 30:
            VOD_FEED["events"] = VOD_FEED["events"][-30:]


def _snapshot_vod_feed() -> dict[str, Any]:
    with VOD_FEED_LOCK:
        return {
            "active": dict(VOD_FEED["active"]) if VOD_FEED["active"] else None,
            "queued_count": VOD_FEED["queued_count"],
            "completed_count": VOD_FEED["completed_count"],
            "total_count": VOD_FEED["total_count"],
            "events": list(VOD_FEED["events"]),
        }


class AppHandler(BaseHTTPRequestHandler):
    """Handles static asset serving and REST API endpoints."""

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return  # Keep console output clean unless debugging.

    def _send_json(self, status: int, payload: Any) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _read_json_body(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0 or length > 1_000_000:
            raise ValueError("Invalid request body length.")
        raw = self.rfile.read(length)
        data = json.loads(raw.decode("utf-8"))
        if not isinstance(data, dict):
            raise ValueError("JSON body must be an object.")
        return data

    def _serve_file(self, file_path: Path, download: bool = False) -> None:
        if not file_path.is_file():
            self.send_error(HTTPStatus.NOT_FOUND, "File not found")
            return
        mime, _ = mimetypes.guess_type(str(file_path))
        content_type = mime or "application/octet-stream"
        size = file_path.stat().st_size

        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(size))
        if download:
            ascii_name = file_path.name.encode("ascii", "ignore").decode("ascii") or "clip.mp4"
            self.send_header(
                "Content-Disposition",
                f"inline; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(file_path.name)}",
            )
        self.end_headers()

        try:
            with file_path.open("rb") as fh:
                while chunk := fh.read(65536):
                    self.wfile.write(chunk)
        except (ConnectionResetError, ConnectionAbortedError, BrokenPipeError):
            return  # Browser aborted video preload or closed tab; not an error.

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path

        if path == "/":
            self._serve_file(STATIC_DIR / "index.html")
            return
        if path.startswith("/static/"):
            rel = unquote(path.removeprefix("/static/"))
            try:
                target = resolve_download_path(STATIC_DIR, rel)
            except ValueError:
                self.send_error(HTTPStatus.BAD_REQUEST, "Invalid static path")
                return
            self._serve_file(target)
            return
        if path.startswith("/downloads/"):
            filename = unquote(path.removeprefix("/downloads/"))
            try:
                target = resolve_download_path(DOWNLOADS_DIR, filename)
            except ValueError:
                self.send_error(HTTPStatus.BAD_REQUEST, "Invalid filename")
                return
            self._serve_file(target, download=True)
            return

        if path == "/api/search":
            qs = parse_qs(parsed.query)
            query = (qs.get("q") or [""])[0]
            category = (qs.get("category") or ["all"])[0]
            limit = int((qs.get("limit") or ["12"])[0])
            max_duration = int((qs.get("max_duration") or ["90"])[0])
            try:
                items = search_viral_clips(
                    query,
                    category=category,
                    max_results=limit,
                    max_duration=max_duration,
                )
                self._send_json(HTTPStatus.OK, {"results": items})
            except ValueError as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
            except Exception as exc:  # noqa: BLE001
                self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": str(exc)})
            return

        if path == "/api/jobs":
            self._send_json(HTTPStatus.OK, {"jobs": JOB_MANAGER.list_jobs()})
            return

        if path.startswith("/api/jobs/"):
            job_id = path.removeprefix("/api/jobs/")
            job = JOB_MANAGER.get_job(job_id)
            if not job:
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "Job not found"})
                return
            self._send_json(HTTPStatus.OK, job.to_dict())
            return

        if path == "/api/downloads":
            self._send_json(HTTPStatus.OK, {"clips": list_downloaded_clips(DOWNLOADS_DIR)})
            return

        if path == "/api/pipeline/status":
            queue = load_post_queue(POST_QUEUE_PATH)
            uploaded = [q for q in queue if q.get("status") == "posted"]
            scheduled = sorted(
                (q for q in queue if q.get("status") != "posted"),
                key=lambda q: (
                    str(q.get("channel") or "").lower(),
                    str(q.get("scheduled_at") or ""),
                ),
            )
            self._send_json(
                HTTPStatus.OK,
                {
                    "running": PIPELINE_RUNNING,
                    "pipeline_mode": PIPELINE_MODE if PIPELINE_RUNNING else None,
                    "config": load_schedule_config(DEFAULT_CONFIG_PATH),
                    "queue": scheduled,
                    "uploaded": uploaded,
                    "history": load_download_history(HISTORY_PATH),
                },
            )
            return

        if path == "/api/logs":
            self._send_json(
                HTTPStatus.OK,
                {
                    "running": PIPELINE_RUNNING,
                    "pipeline_mode": PIPELINE_MODE if PIPELINE_RUNNING else None,
                    "logs": get_logs(),
                    "vod_feed": _snapshot_vod_feed(),
                },
            )
            return

        if path == "/api/tiktok/status":
            cfg = load_tiktok_oauth_config(BASE_DIR)
            auth_url = (
                build_tiktok_auth_url(cfg["client_key"], cfg["redirect_uri"])
                if cfg["client_key"]
                else ""
            )
            self._send_json(
                HTTPStatus.OK,
                {
                    "connected": bool(load_tiktok_token(BASE_DIR)),
                    "browser_connected": has_browser_session(DEFAULT_SESSION_DIR),
                    "has_client_key": bool(cfg["client_key"]),
                    "auth_url": auth_url,
                },
            )
            return

        self.send_error(HTTPStatus.NOT_FOUND, "Not found")

    def do_POST(self) -> None:  # noqa: N802
        path = urlparse(self.path).path
        try:
            body = self._read_json_body()
        except ValueError as exc:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
            return

        if path == "/api/vod/cut":
            url = str(body.get("url") or "").strip()
            moments = body.get("moments")
            if not url:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "VOD URL is required."})
                return
            if not isinstance(moments, list) or not moments:
                start = body.get("start")
                end = body.get("end")
                if start is None or end is None:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Provide start/end or a moments list."})
                    return
                moments = [{"start": float(start), "end": float(end)}]

            title = str(body.get("title") or "")
            channel = str(body.get("channel") or "")
            burn_captions = bool(body.get("burn_captions", True))
            crop_9x16 = bool(body.get("crop_9x16", True))
            hook_text = str(body.get("hook_text") or "")
            burn_headline = bool(body.get("burn_headline", True))
            schedule_after = bool(body.get("schedule_after", True))

            def _cut_worker() -> None:
                total = len(moments)
                with VOD_FEED_LOCK:
                    VOD_FEED["total_count"] += total
                    VOD_FEED["queued_count"] += total
                _push_feed_event("info", f"Queued {total} VOD clip(s)", title or url)
                try:
                    for idx, m in enumerate(moments, start=1):
                        start_s, end_s = float(m["start"]), float(m["end"])
                        with VOD_FEED_LOCK:
                            VOD_FEED["queued_count"] = max(0, VOD_FEED["queued_count"] - 1)
                            VOD_FEED["active"] = {
                                "title": title or "VOD Clip",
                                "channel": channel,
                                "index": idx,
                                "total": total,
                                "start": int(start_s),
                                "end": int(end_s),
                                "stage": "starting",
                                "percent": 5,
                                "detail": f"Preparing {int(start_s)}s–{int(end_s)}s...",
                            }

                        def _on_progress(stage: str, pct: int, detail: str) -> None:
                            with VOD_FEED_LOCK:
                                if VOD_FEED["active"]:
                                    VOD_FEED["active"]["stage"] = stage
                                    VOD_FEED["active"]["percent"] = pct
                                    VOD_FEED["active"]["detail"] = detail

                        try:
                            log_event(f"VOD Clipper job {idx}/{total}: cutting {m['start']}s-{m['end']}s...")
                            res = cut_vod_moment(
                                url=url,
                                start_sec=start_s,
                                end_sec=end_s,
                                downloads_dir=DOWNLOADS_DIR,
                                title=title,
                                channel=channel,
                                burn_captions=burn_captions,
                                crop_9x16=crop_9x16,
                                hook_text=hook_text,
                                burn_headline=burn_headline,
                                schedule_after=schedule_after,
                                progress_cb=_on_progress,
                            )
                            with VOD_FEED_LOCK:
                                VOD_FEED["completed_count"] += 1
                            _push_feed_event(
                                "success",
                                "Clip generated",
                                str(res.get("description") or res.get("filename") or ""),
                            )
                        except Exception as exc:  # noqa: BLE001
                            log_event(f"VOD Clipper failed on moment {idx}: {exc}")
                            _push_feed_event("error", f"Clip {idx}/{total} failed", str(exc)[:120])
                finally:
                    with VOD_FEED_LOCK:
                        VOD_FEED["active"] = None
                        if VOD_FEED["queued_count"] == 0:
                            VOD_FEED["total_count"] = 0
                            VOD_FEED["completed_count"] = 0

            threading.Thread(target=_cut_worker, daemon=True).start()
            self._send_json(HTTPStatus.ACCEPTED, {"started": True, "count": len(moments)})
            return

        if path == "/api/analyze":
            try:
                raw_top_k = body.get("top_k")
                top_k = 0 if raw_top_k == 0 else int(raw_top_k or 5)
                result = analyze_video(
                    str(body.get("url") or ""),
                    top_k=top_k,
                    clip_seconds=int(body.get("clip_seconds") or 45),
                )
                self._send_json(HTTPStatus.OK, result)
            except ValueError as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
            except Exception as exc:  # noqa: BLE001
                self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": str(exc)})
            return

        if path == "/api/pipeline/run":
            global PIPELINE_RUNNING, PIPELINE_MODE
            publish_only = bool(body.get("publish_only", False))
            raw_sources = body.get("sources")
            selected_sources = (
                [str(s).strip() for s in raw_sources if str(s).strip()]
                if isinstance(raw_sources, list) and raw_sources
                else None
            )
            with PIPELINE_LOCK:
                if PIPELINE_RUNNING:
                    self._send_json(HTTPStatus.CONFLICT, {"error": "Pipeline or publisher is already running."})
                    return
                PIPELINE_RUNNING = True
                PIPELINE_MODE = "publish_only" if publish_only else "full"
                PIPELINE_STOP_EVENT.clear()
                PIPELINE_WAKE_EVENT.clear()

            def _bg_loop() -> None:
                global PIPELINE_RUNNING, PIPELINE_MODE
                if publish_only:
                    log_event("Queue publisher STARTED (publish-only mode: posts scheduled queue items when due, no new downloads).")
                    _push_feed_event("info", "Queue publisher started", "Publishing queued clips at their scheduled times.")
                    notify_async("▶️ OpenTikTok queue publisher STARTED (publish-only mode).")
                else:
                    target_label = ", ".join(selected_sources) if selected_sources else "ALL configured streamers"
                    log_event(f"Continuous pipeline STARTED for: {target_label} (live config every 30s).")
                    _push_feed_event("info", "Pipeline started", target_label)
                    notify_async(f"▶️ OpenTikTok pipeline STARTED ({target_label}).")
                try:
                    last_search_at = 0.0
                    search_cooldown_sec = 900  # 15m cooldown when no new clips found to protect YT API quota
                    while not PIPELINE_STOP_EVENT.is_set():
                        now_ts = time.time()
                        do_search = (not publish_only) and ((now_ts - last_search_at) >= search_cooldown_sec)
                        try:
                            res = run_once(sources_override=selected_sources, search_enabled=do_search)
                            if res.get("posted", 0) > 0:
                                _push_feed_event(
                                    "success",
                                    "Published scheduled clip",
                                    f"Posted {res['posted']} due clip(s) to TikTok.",
                                )
                            if do_search:
                                last_search_at = time.time() if res.get("downloaded", 0) == 0 else 0.0
                        except Exception as exc:  # noqa: BLE001
                            log_event(f"Pipeline tick error: {exc}")
                            if do_search:
                                last_search_at = time.time()
                        PIPELINE_WAKE_EVENT.clear()
                        # Wait 30s unless stopped or config changed.
                        for _ in range(30):
                            if PIPELINE_STOP_EVENT.is_set():
                                break
                            if PIPELINE_WAKE_EVENT.is_set():
                                last_search_at = 0.0  # Re-search immediately on config edit
                                break
                            time.sleep(1.0)
                finally:
                    with PIPELINE_LOCK:
                        PIPELINE_RUNNING = False
                        PIPELINE_MODE = "full"
                    log_event("Queue publisher STOPPED." if publish_only else "Continuous pipeline STOPPED.")
                    _push_feed_event("info", "Publisher stopped" if publish_only else "Pipeline stopped")
                    notify_async("⏹️ OpenTikTok stopped.")

            threading.Thread(target=_bg_loop, daemon=True).start()
            self._send_json(
                HTTPStatus.ACCEPTED,
                {"running": True, "pipeline_mode": PIPELINE_MODE, "sources": selected_sources or "all"},
            )
            return

        if path == "/api/pipeline/stop":
            PIPELINE_STOP_EVENT.set()
            PIPELINE_WAKE_EVENT.set()
            log_event("Stop requested — halting pipeline...")
            self._send_json(HTTPStatus.OK, {"stopping": True})
            return

        if path == "/api/tiktok/browser-login":
            def _login() -> None:
                try:
                    login_tiktok_browser(DEFAULT_SESSION_DIR)
                except Exception as exc:  # noqa: BLE001
                    log_event(f"Browser login error: {exc}")

            threading.Thread(target=_login, daemon=True).start()
            self._send_json(HTTPStatus.ACCEPTED, {"started": True})
            return

        if path == "/api/tiktok/test-upload":
            clips = list_downloaded_clips(DOWNLOADS_DIR)
            if not clips:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "No MP4 clips in downloads/ yet."})
                return
            clip_path = DOWNLOADS_DIR / clips[0]["filename"]

            def _resolve_caption() -> str:
                if body.get("caption"):
                    return str(body["caption"])
                for q in load_post_queue(POST_QUEUE_PATH):
                    if q.get("filename") == clip_path.name and q.get("description"):
                        return f"{q['description']} {' '.join(q.get('hashtags') or [])}".strip()
                vid = clip_path.name.split("_", 1)[0]
                if len(vid) == 11:
                    import subprocess

                    proc = subprocess.run(
                        ["yt-dlp", "--dump-json", "--no-playlist", "--no-warnings", "--no-update", f"https://www.youtube.com/shorts/{vid}"],
                        capture_output=True,
                        text=True,
                        check=False,
                        timeout=25,
                    )
                    if proc.returncode == 0 and proc.stdout.strip():
                        info = json.loads(proc.stdout.splitlines()[0])
                        desc, tags = extract_description_and_hashtags(info)
                        return f"{desc} {' '.join(tags)}".strip()
                return clip_path.stem.replace("_", " ")

            def _upload() -> None:
                try:
                    caption = _resolve_caption()
                    upload_video_browser(clip_path, caption, session_dir=DEFAULT_SESSION_DIR)
                    vid = clip_path.name.split("_", 1)[0]
                    src_url = f"https://www.youtube.com/shorts/{vid}" if len(vid) == 11 else ""
                    record_downloaded_video(HISTORY_PATH, vid, src_url, clip_path.name)
                    queue = load_post_queue(POST_QUEUE_PATH)
                    now_str = dt.datetime.now().isoformat(timespec="minutes")
                    updated = False
                    for item in queue:
                        if item.get("filename") == clip_path.name:
                            item["status"] = "posted"
                            item["posted_at"] = now_str
                            updated = True
                            break
                    if not updated:
                        queue.insert(
                            0,
                            {
                                "clip_id": vid,
                                "source_url": src_url,
                                "filename": clip_path.name,
                                "description": caption,
                                "hashtags": [],
                                "scheduled_at": now_str,
                                "posted_at": now_str,
                                "status": "posted",
                            },
                        )
                    save_post_queue(POST_QUEUE_PATH, queue)
                    clip_path.unlink(missing_ok=True)
                    log_event(f"Deleted local MP4 '{clip_path.name}' after upload.")
                except Exception as exc:  # noqa: BLE001
                    log_event(f"Browser upload error: {exc}")

            threading.Thread(target=_upload, daemon=True).start()
            self._send_json(HTTPStatus.ACCEPTED, {"started": True, "filename": clip_path.name})
            return

        if path == "/api/schedule/config":
            try:
                cfg = load_schedule_config(DEFAULT_CONFIG_PATH)
                if "sources" in body and isinstance(body["sources"], list):
                    cfg["sources"] = [str(s).strip() for s in body["sources"] if str(s).strip()]
                if "clips_per_run" in body:
                    cfg["clips_per_run"] = max(1, min(int(body["clips_per_run"]), 10))
                if "post_windows" in body and isinstance(body["post_windows"], dict):
                    cleaned_windows: dict[str, list[str]] = {}
                    for day_key, win_list in body["post_windows"].items():
                        valid_wins = []
                        for w in win_list or []:
                            w_str = str(w).strip()
                            if not w_str:
                                continue
                            start_s, end_s = [p.strip() for p in w_str.split("-", 1)]
                            dt.time.fromisoformat(start_s)
                            dt.time.fromisoformat(end_s)
                            valid_wins.append(f"{start_s}-{end_s}")
                        if valid_wins:
                            cleaned_windows[str(day_key).lower()] = valid_wins
                    if not cleaned_windows.get("default"):
                        raise ValueError("At least one valid default HH:MM-HH:MM window is required.")
                    cfg["post_windows"] = cleaned_windows
                DEFAULT_CONFIG_PATH.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")
                PIPELINE_WAKE_EVENT.set()
                log_event("Updated schedule_config.json live (pipeline notified immediately).")
                self._send_json(HTTPStatus.OK, {"config": cfg})
            except ValueError as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": f"Invalid schedule format: {exc}"})
            return

        if path.startswith("/api/queue/") and path.endswith("/reschedule"):
            clip_id = unquote(path.removeprefix("/api/queue/").removesuffix("/reschedule"))
            raw_time = str(body.get("scheduled_at") or "").strip()
            try:
                parsed_dt = dt.datetime.fromisoformat(raw_time)
            except ValueError:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Invalid datetime format (expected YYYY-MM-DDTHH:MM)."})
                return
            queue = load_post_queue(POST_QUEUE_PATH)
            updated = False
            for q in queue:
                if str(q.get("clip_id")) == clip_id:
                    q["scheduled_at"] = parsed_dt.isoformat(timespec="minutes")
                    updated = True
                    break
            if not updated:
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "Scheduled clip not found."})
                return
            save_post_queue(POST_QUEUE_PATH, queue)
            log_event(f"Rescheduled '{clip_id}' to {parsed_dt.isoformat(timespec='minutes')}.")
            self._send_json(HTTPStatus.OK, {"clip_id": clip_id, "scheduled_at": parsed_dt.isoformat(timespec="minutes")})
            return

        if path.startswith("/api/queue/") and path.endswith("/update"):
            clip_id = unquote(path.removeprefix("/api/queue/").removesuffix("/update"))
            queue = load_post_queue(POST_QUEUE_PATH)
            target = next((q for q in queue if str(q.get("clip_id")) == clip_id), None)
            if not target:
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "Scheduled clip not found."})
                return
            if "description" in body:
                target["description"] = str(body.get("description") or "").strip()[:300]
            if "hashtags" in body:
                raw_tags = body.get("hashtags")
                tokens = raw_tags if isinstance(raw_tags, list) else str(raw_tags or "").replace(",", " ").split()
                cleaned_tags: list[str] = []
                for tok in tokens:
                    t = str(tok).strip()
                    if not t:
                        continue
                    if not t.startswith("#"):
                        t = f"#{t}"
                    if t.lower() not in {x.lower() for x in cleaned_tags}:
                        cleaned_tags.append(t)
                target["hashtags"] = cleaned_tags
            if body.get("scheduled_at"):
                raw_time = str(body.get("scheduled_at") or "").strip()
                try:
                    parsed_dt = dt.datetime.fromisoformat(raw_time)
                except ValueError:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Invalid datetime format (expected YYYY-MM-DDTHH:MM)."})
                    return
                target["scheduled_at"] = parsed_dt.isoformat(timespec="minutes")
            save_post_queue(POST_QUEUE_PATH, queue)
            log_event(f"Updated queued clip '{clip_id}' metadata.")
            self._send_json(HTTPStatus.OK, {"item": target})
            return

        if path.startswith("/api/queue/") and path.endswith("/upload-now"):
            clip_id = unquote(path.removeprefix("/api/queue/").removesuffix("/upload-now"))
            queue = load_post_queue(POST_QUEUE_PATH)
            target_item = next((q for q in queue if str(q.get("clip_id")) == clip_id), None)
            if not target_item:
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "Scheduled clip not found."})
                return
            orig_name = str(target_item.get("filename") or "")
            edited_name = str(target_item.get("edited_filename") or "")
            filename = edited_name or orig_name
            try:
                clip_path = resolve_download_path(DOWNLOADS_DIR, filename)
                if not clip_path.is_file() and orig_name and orig_name != filename:
                    clip_path = resolve_download_path(DOWNLOADS_DIR, orig_name)
                    filename = orig_name
            except ValueError as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                return
            if not clip_path.is_file():
                self._send_json(HTTPStatus.NOT_FOUND, {"error": f"MP4 file missing: {filename}"})
                return

            def _upload_now() -> None:
                try:
                    tags = list(target_item.get("hashtags") or [])
                    desc = str(target_item.get("description") or "").strip()
                    if not tags:
                        desc, tags = extract_description_and_hashtags(
                            {
                                "title": desc or clip_path.stem.replace("_", " "),
                                "description": desc,
                                "channel": target_item.get("channel") or "",
                            }
                        )
                    caption = f"{desc} {' '.join(tags)}".strip()
                    upload_video_browser(clip_path, caption, session_dir=DEFAULT_SESSION_DIR)
                    record_downloaded_video(
                        HISTORY_PATH,
                        clip_id,
                        str(target_item.get("source_url") or ""),
                        filename,
                    )
                    fresh_queue = load_post_queue(POST_QUEUE_PATH)
                    now_str = dt.datetime.now().isoformat(timespec="minutes")
                    for q in fresh_queue:
                        if str(q.get("clip_id")) == clip_id:
                            q["status"] = "posted"
                            q["description"] = desc
                            q["hashtags"] = tags
                            q["posted_at"] = now_str
                            break
                    save_post_queue(POST_QUEUE_PATH, fresh_queue)
                    clip_path.unlink(missing_ok=True)
                    log_event(f"Deleted local MP4 '{filename}' after immediate upload.")
                    _push_feed_event("success", "Published to TikTok", desc or filename)
                    notify_async(f"🚀 Posted to TikTok (Upload Now)!\n{caption[:300]}\nFile: {filename}")
                except Exception as exc:  # noqa: BLE001
                    log_event(f"Immediate upload error for {clip_id}: {exc}")
                    _push_feed_event("error", "TikTok publish failed", str(exc)[:120])
                    notify_async(f"⚠️ Upload Now failed for {clip_id}: {exc}")

            threading.Thread(target=_upload_now, daemon=True).start()
            self._send_json(HTTPStatus.ACCEPTED, {"started": True, "clip_id": clip_id, "filename": filename})
            return

        if path == "/api/tiktok/exchange":
            try:
                data = exchange_code_for_token(str(body.get("code_or_url") or ""), BASE_DIR)
                self._send_json(HTTPStatus.OK, {"connected": True, "scope": data.get("scope")})
            except ValueError as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
            except Exception as exc:  # noqa: BLE001
                self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": str(exc)})
            return

        if path == "/api/download":
            try:
                start = body.get("start")
                end = body.get("end")
                job = JOB_MANAGER.start_download(
                    url=str(body.get("url") or ""),
                    start_sec=float(start) if start is not None else None,
                    end_sec=float(end) if end is not None else None,
                    vertical=bool(body.get("vertical", False)),
                )
                self._send_json(HTTPStatus.ACCEPTED, job.to_dict())
            except ValueError as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
            except Exception as exc:  # noqa: BLE001
                self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": str(exc)})
            return

        self.send_error(HTTPStatus.NOT_FOUND, "Not found")

    def do_DELETE(self) -> None:  # noqa: N802
        path = urlparse(self.path).path
        if path.startswith("/api/queue/"):
            clip_id = unquote(path.removeprefix("/api/queue/"))
            queue = load_post_queue(POST_QUEUE_PATH)
            removed = [q for q in queue if str(q.get("clip_id")) == clip_id]
            if not removed:
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "Scheduled clip not found."})
                return
            remaining = [q for q in queue if str(q.get("clip_id")) != clip_id]
            save_post_queue(POST_QUEUE_PATH, remaining)
            # Keep clip_id in downloaded_history so deleted clips are never re-downloaded.
            record_downloaded_video(
                HISTORY_PATH,
                clip_id,
                str(removed[0].get("source_url") or ""),
                str(removed[0].get("filename") or ""),
            )
            for key in ("filename", "edited_filename"):
                fname = str(removed[0].get(key) or "")
                if fname:
                    try:
                        resolve_download_path(DOWNLOADS_DIR, fname).unlink(missing_ok=True)
                    except ValueError:
                        pass
            PIPELINE_WAKE_EVENT.set()
            log_event(f"Deleted scheduled clip '{clip_id}'; pipeline notified to fetch replacement.")
            self._send_json(HTTPStatus.OK, {"deleted": clip_id})
            return

        if path.startswith("/api/downloads/"):
            filename = unquote(path.removeprefix("/api/downloads/"))
            try:
                target = resolve_download_path(DOWNLOADS_DIR, filename)
            except ValueError as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                return
            if not target.is_file():
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "Clip not found"})
                return
            target.unlink()
            self._send_json(HTTPStatus.OK, {"deleted": filename})
            return

        self.send_error(HTTPStatus.NOT_FOUND, "Not found")


def _watched_mtimes(base_dir: Path = BASE_DIR) -> dict[Path, float]:
    """Collect modification times for Python and static files (config reloads live)."""
    mtimes: dict[Path, float] = {}
    for pattern in ("*.py", "static/*"):
        for path in base_dir.glob(pattern):
            if path.is_file():
                mtimes[path] = path.stat().st_mtime
    return mtimes


def _serve_forever() -> None:
    """Run the HTTP server worker."""
    host = os.environ.get("HOST", "127.0.0.1")
    port = int(os.environ.get("PORT", "8080"))
    server = ThreadingHTTPServer((host, port), AppHandler)
    print(f"OpenTikTok running at http://{host}:{port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


def main() -> None:
    """Start the local HTTP server with automatic code-change reloading."""
    if os.environ.get("OPENTIKTOK_RELOADER") == "1" or "--no-reload" in sys.argv:
        _serve_forever()
        return

    env = dict(os.environ, OPENTIKTOK_RELOADER="1")
    last_mtimes = _watched_mtimes()
    proc = subprocess.Popen([sys.executable, str(Path(__file__).resolve())], env=env)
    try:
        while True:
            time.sleep(1.0)
            current = _watched_mtimes()
            changed = [p.name for p, mt in current.items() if last_mtimes.get(p) != mt]
            if changed or set(current) != set(last_mtimes):
                print(f"[reloader] Change detected ({', '.join(changed) or 'files updated'}), restarting...", flush=True)
                last_mtimes = current
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                proc = subprocess.Popen([sys.executable, str(Path(__file__).resolve())], env=env)
            elif proc.poll() is not None:
                break
    except KeyboardInterrupt:
        proc.terminate()
        proc.wait(timeout=5)


if __name__ == "__main__":
    main()
