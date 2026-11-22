"""HTTP server exposing the OpenTikTok viral clip downloader UI and JSON API."""

from __future__ import annotations

import json
import mimetypes
import os
import threading
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

from auto_pipeline import DEFAULT_CONFIG_PATH, POST_QUEUE_PATH, load_schedule_config, run_once
from clip_service import (
    JobManager,
    analyze_video,
    get_logs,
    list_downloaded_clips,
    log_event,
    resolve_download_path,
    search_viral_clips,
)
from tiktok_poster import load_post_queue

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"
DOWNLOADS_DIR = BASE_DIR / "downloads"

JOB_MANAGER = JobManager(DOWNLOADS_DIR)
PIPELINE_LOCK = threading.Lock()
PIPELINE_RUNNING = False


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
            self.send_header("Content-Disposition", f'inline; filename="{file_path.name}"')
        self.end_headers()

        with file_path.open("rb") as fh:
            while chunk := fh.read(65536):
                self.wfile.write(chunk)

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
            self._send_json(
                HTTPStatus.OK,
                {
                    "running": PIPELINE_RUNNING,
                    "config": load_schedule_config(DEFAULT_CONFIG_PATH),
                    "queue": load_post_queue(POST_QUEUE_PATH),
                },
            )
            return

        if path == "/api/logs":
            self._send_json(HTTPStatus.OK, {"running": PIPELINE_RUNNING, "logs": get_logs()})
            return

        self.send_error(HTTPStatus.NOT_FOUND, "Not found")

    def do_POST(self) -> None:  # noqa: N802
        path = urlparse(self.path).path
        try:
            body = self._read_json_body()
        except ValueError as exc:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
            return

        if path == "/api/analyze":
            try:
                result = analyze_video(
                    str(body.get("url") or ""),
                    top_k=int(body.get("top_k") or 5),
                    clip_seconds=int(body.get("clip_seconds") or 45),
                )
                self._send_json(HTTPStatus.OK, result)
            except ValueError as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
            except Exception as exc:  # noqa: BLE001
                self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": str(exc)})
            return

        if path == "/api/pipeline/run":
            global PIPELINE_RUNNING
            with PIPELINE_LOCK:
                if PIPELINE_RUNNING:
                    self._send_json(HTTPStatus.CONFLICT, {"error": "Pipeline is already running."})
                    return
                PIPELINE_RUNNING = True

            def _bg() -> None:
                global PIPELINE_RUNNING
                try:
                    run_once()
                except Exception as exc:  # noqa: BLE001
                    log_event(f"Pipeline error: {exc}")
                finally:
                    with PIPELINE_LOCK:
                        PIPELINE_RUNNING = False

            threading.Thread(target=_bg, daemon=True).start()
            self._send_json(HTTPStatus.ACCEPTED, {"started": True})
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


def main() -> None:
    """Start the local HTTP server."""
    host = os.environ.get("HOST", "127.0.0.1")
    port = int(os.environ.get("PORT", "8080"))
    server = ThreadingHTTPServer((host, port), AppHandler)
    print(f"OpenTikTok running at http://{host}:{port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
