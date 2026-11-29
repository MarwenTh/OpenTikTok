"""Non-blocking Telegram (and optional Discord webhook) notifications for OpenTikTok."""

from __future__ import annotations

import json
import os
import subprocess
import threading
import urllib.parse
from pathlib import Path
from typing import Any

from tiktok_poster import load_dotenv_value, save_env_vars

BASE_DIR = Path(__file__).resolve().parent


def _load_notify_config(base_dir: Path = BASE_DIR) -> dict[str, str]:
    dotenv = base_dir / ".env"
    return {
        "telegram_token": os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
        or load_dotenv_value(dotenv, ("TELEGRAM_BOT_TOKEN",)),
        "telegram_chat_id": os.environ.get("TELEGRAM_CHAT_ID", "").strip()
        or load_dotenv_value(dotenv, ("TELEGRAM_CHAT_ID",)),
        "discord_webhook": os.environ.get("DISCORD_WEBHOOK_URL", "").strip()
        or load_dotenv_value(dotenv, ("DISCORD_WEBHOOK_URL",)),
    }


def _curl_request(
    url: str,
    data: str | None = None,
    content_type: str | None = None,
    timeout: int = 15,
) -> dict[str, Any]:
    """Use curl -4 (Windows Schannel + IPv4) to avoid Python OpenSSL IPv6 stalls."""
    cmd = ["curl.exe", "-4", "-sS", "--max-time", str(timeout)]
    if data is not None:
        cmd.extend(["-X", "POST", "-d", data])
    if content_type:
        cmd.extend(["-H", f"Content-Type: {content_type}"])
    cmd.append(url)
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False, timeout=timeout + 5)
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.strip() or f"curl exited {proc.returncode}")
    if not proc.stdout.strip():
        return {"ok": True}
    try:
        return json.loads(proc.stdout)
    except json.JSONDecodeError:
        return {"ok": True, "raw": proc.stdout[:200]}


def _discover_telegram_chat_id(token: str, base_dir: Path = BASE_DIR) -> str:
    """Fetch the latest chat_id from Telegram getUpdates and save it to .env."""
    data = _curl_request(f"https://api.telegram.org/bot{token}/getUpdates")
    for upd in reversed(data.get("result") or []):
        msg = upd.get("message") or upd.get("channel_post") or {}
        chat_id = (msg.get("chat") or {}).get("id")
        if chat_id is not None:
            chat_str = str(chat_id)
            save_env_vars(base_dir / ".env", {"TELEGRAM_CHAT_ID": chat_str})
            return chat_str
    return ""


def send_notification(message: str, base_dir: Path = BASE_DIR) -> bool:
    """Send a notification message to Telegram (and Discord webhook if configured)."""
    cfg = _load_notify_config(base_dir)
    sent = False

    token = cfg["telegram_token"]
    if token:
        chat_id = cfg["telegram_chat_id"] or _discover_telegram_chat_id(token, base_dir)
        if chat_id:
            body = urllib.parse.urlencode({"chat_id": chat_id, "text": message[:4000]})
            res = _curl_request(
                f"https://api.telegram.org/bot{token}/sendMessage",
                data=body,
                content_type="application/x-www-form-urlencoded",
            )
            if res.get("ok"):
                sent = True

    webhook = cfg["discord_webhook"]
    if webhook:
        _curl_request(
            webhook,
            data=json.dumps({"content": message[:1900]}),
            content_type="application/json",
        )
        sent = True

    return sent


def notify_async(message: str, base_dir: Path = BASE_DIR) -> None:
    """Fire-and-forget notification on a daemon thread so slow networks never block."""
    def _worker() -> None:
        try:
            send_notification(message, base_dir=base_dir)
        except Exception:  # noqa: BLE001 - never crash pipeline on notification failure
            pass

    threading.Thread(target=_worker, daemon=True).start()
