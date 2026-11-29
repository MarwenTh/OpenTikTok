"""Extracts description/hashtags, schedules random post times, and posts to TikTok."""

from __future__ import annotations

import datetime as dt
import json
import os
import random
import re
import secrets
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

HASHTAG_RE = re.compile(r"#[A-Za-z0-9_]+")
TIKTOK_AUTH_URL = "https://www.tiktok.com/v2/auth/authorize/"
TIKTOK_TOKEN_URL = "https://open.tiktokapis.com/v2/oauth/token/"
TIKTOK_INIT_URL = "https://open.tiktokapis.com/v2/post/publish/video/init/"
DAY_KEYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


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


def save_env_vars(dotenv_path: Path, updates: dict[str, str]) -> None:
    """Update or append key=value pairs in .env while preserving existing entries."""
    lines = dotenv_path.read_text(encoding="utf-8").splitlines() if dotenv_path.is_file() else []
    filtered = [l for l in lines if "=" not in l or l.split("=", 1)[0].strip() not in updates]
    for k, v in updates.items():
        filtered.append(f"{k}={v}")
    dotenv_path.write_text("\n".join(filtered) + "\n", encoding="utf-8")


def load_tiktok_token(base_dir: Path) -> str:
    """Load TikTok API access token from environment or .env."""
    keys = ("TIKTOK_ACCESS_TOKEN", "TIKTOK_API_KEY")
    for key in keys:
        val = os.environ.get(key, "").strip()
        if val:
            return val
    return load_dotenv_value(base_dir / ".env", keys)


def load_tiktok_oauth_config(base_dir: Path) -> dict[str, str]:
    """Load TikTok OAuth client_key, client_secret, and redirect_uri from env or .env."""
    dotenv = base_dir / ".env"
    return {
        "client_key": os.environ.get("TIKTOK_CLIENT_KEY", "").strip()
        or load_dotenv_value(dotenv, ("TIKTOK_CLIENT_KEY",)),
        "client_secret": os.environ.get("TIKTOK_CLIENT_SECRET", "").strip()
        or load_dotenv_value(dotenv, ("TIKTOK_CLIENT_SECRET",)),
        "redirect_uri": os.environ.get("TIKTOK_REDIRECT_URI", "").strip()
        or load_dotenv_value(dotenv, ("TIKTOK_REDIRECT_URI",))
        or "https://github.com/MarwenTh/OpenTikTok",
    }


def build_tiktok_auth_url(client_key: str, redirect_uri: str, state: str | None = None) -> str:
    """Build the TikTok OAuth 2.0 authorization URL for video.publish."""
    if not client_key:
        raise ValueError("TIKTOK_CLIENT_KEY is missing in .env.")
    params = urllib.parse.urlencode(
        {
            "client_key": client_key,
            "scope": "user.info.basic,video.publish",
            "response_type": "code",
            "redirect_uri": redirect_uri,
            "state": state or secrets.token_hex(8),
        }
    )
    return f"{TIKTOK_AUTH_URL}?{params}"


def extract_oauth_code(code_or_url: str) -> str:
    """Extract and URL-decode the authorization code from a raw code, query, or URL."""
    raw = code_or_url.strip()
    if not raw:
        raise ValueError("Paste the redirected URL or code.")
    if raw.startswith(("http://", "https://")):
        qs = urllib.parse.parse_qs(urllib.parse.urlparse(raw).query)
        code = (qs.get("code") or [""])[0].strip()
        if not code:
            raise ValueError("No 'code=' parameter found in the pasted URL.")
        return code
    if "&" in raw or raw.startswith("code="):
        query = raw if raw.startswith("code=") else f"code={raw}"
        qs = urllib.parse.parse_qs(query)
        return (qs.get("code") or [""])[0].strip()
    return urllib.parse.unquote(raw)


def exchange_code_for_token(
    code_or_url: str,
    base_dir: Path,
) -> dict[str, Any]:
    """Exchange a TikTok OAuth code for access_token/refresh_token and save to .env."""
    cfg = load_tiktok_oauth_config(base_dir)
    code = extract_oauth_code(code_or_url)
    form = urllib.parse.urlencode(
        {
            "client_key": cfg["client_key"],
            "client_secret": cfg["client_secret"],
            "code": code,
            "grant_type": "authorization_code",
            "redirect_uri": cfg["redirect_uri"],
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        TIKTOK_TOKEN_URL,
        data=form,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="ignore")
        raise RuntimeError(f"TikTok OAuth error ({exc.code}): {detail[:250]}") from exc

    access_token = str(data.get("access_token") or "").strip()
    if not access_token:
        raise RuntimeError(f"TikTok OAuth failed: {data}")

    updates = {"TIKTOK_ACCESS_TOKEN": access_token}
    if data.get("refresh_token"):
        updates["TIKTOK_REFRESH_TOKEN"] = str(data["refresh_token"])
    save_env_vars(base_dir / ".env", updates)
    return data


def refresh_tiktok_token(base_dir: Path) -> str:
    """Use TIKTOK_REFRESH_TOKEN from .env to obtain a fresh access_token."""
    cfg = load_tiktok_oauth_config(base_dir)
    refresh_tok = os.environ.get("TIKTOK_REFRESH_TOKEN", "").strip() or load_dotenv_value(
        base_dir / ".env", ("TIKTOK_REFRESH_TOKEN",)
    )
    if not refresh_tok:
        raise RuntimeError("TIKTOK_REFRESH_TOKEN is missing; re-authorize TikTok.")

    form = urllib.parse.urlencode(
        {
            "client_key": cfg["client_key"],
            "client_secret": cfg["client_secret"],
            "grant_type": "refresh_token",
            "refresh_token": refresh_tok,
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        TIKTOK_TOKEN_URL,
        data=form,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="ignore")
        raise RuntimeError(f"TikTok refresh error ({exc.code}): {detail[:250]}") from exc

    new_token = str(data.get("access_token") or "").strip()
    if not new_token:
        raise RuntimeError(f"TikTok refresh failed: {data}")

    updates = {"TIKTOK_ACCESS_TOKEN": new_token}
    if data.get("refresh_token"):
        updates["TIKTOK_REFRESH_TOKEN"] = str(data["refresh_token"])
    save_env_vars(base_dir / ".env", updates)
    return new_token


DEFAULT_HASHTAGS = ["#fyp", "#clips", "#viral", "#streamer", "#compilation"]
CREATOR_HASHTAG_MAP = {
    "ishowspeed": "#ishowspeed",
    "speed": "#ishowspeed",
    "kaicenat": "#kaicenat",
    "kai cenat": "#kaicenat",
    "shxtsngigs": "#shxtsngigs",
    "caseoh": "#caseoh",
    "adin ross": "#adinross",
    "adin": "#adinross",
    "joe rogan": "#joerogan",
    "theo von": "#theovon",
    "mrbeast": "#mrbeast",
    "mr beast": "#mrbeast",
}


def _detect_creator_tags(text: str, channel: str) -> list[str]:
    """Infer creator/streamer hashtags from title, description, or channel name."""
    haystack = f"{text} {channel}".lower()
    found: list[str] = []
    for keyword, tag in CREATOR_HASHTAG_MAP.items():
        if keyword in haystack and tag not in found:
            found.append(tag)
    if not found and channel and channel.lower() != "unknown":
        clean = re.sub(r"[^A-Za-z0-9_]", "", channel.replace("Reacts", ""))
        if clean:
            found.append(f"#{clean.lower()}")
    return found


PROMO_CUT_RE = re.compile(
    r"\b(?:MAIN\s+CHANNEL|PATREON|PO\s*BOX|SUBSCRIBE|FOLLOW|MERCH|DISCORD|BUSINESS|TWITCH|INSTAGRAM|TIKTOK|SPOTIFY|APPLE\s+PODCASTS)\b\s*:?",
    re.IGNORECASE,
)
URL_OR_MENTION_RE = re.compile(r"https?://\S+|@\w+")


def _clean_hook_sentence(raw_desc: str, title: str, channel: str) -> str:
    """Keep only the first clean hook sentence, stripping promo links, mentions, and channel tails."""
    text = raw_desc.strip() or title.strip()
    lines = [HASHTAG_RE.sub("", ln).strip() for ln in text.splitlines()]
    first_line = next((ln for ln in lines if ln), "") or HASHTAG_RE.sub("", title).strip()

    first_line = PROMO_CUT_RE.split(first_line, maxsplit=1)[0]
    first_line = URL_OR_MENTION_RE.sub("", first_line)
    # Strip trailing "| Channel Name" or "- Channel Name" often added to Shorts titles.
    if channel:
        first_line = re.sub(rf"\s*[|\-–—]\s*{re.escape(channel)}.*$", "", first_line, flags=re.IGNORECASE)
    first_line = re.sub(r"\s*[|\-–—]\s*[^|\-–—]*reacts.*$", "", first_line, flags=re.IGNORECASE)
    first_line = re.sub(r"\s+", " ", first_line).strip()

    # Take at most the first sentence (or 120 chars at a word boundary).
    sentence_match = re.match(r"^(.+?[.!?])(?:\s+|$)", first_line)
    hook = sentence_match.group(1).strip() if sentence_match else first_line
    if len(hook) > 120:
        hook = hook[:120].rsplit(" ", 1)[0].strip()
    return hook or re.sub(r"\s+", " ", HASHTAG_RE.sub("", title)).strip()[:120]


def extract_description_and_hashtags(item: dict[str, Any]) -> tuple[str, list[str]]:
    """Extract a short first-sentence hook and #hashtags, falling back to creator + defaults."""
    raw_desc = str(item.get("description") or "").strip()
    title = str(item.get("title") or "").strip()
    channel = str(item.get("channel") or item.get("uploader") or "").strip()

    found_tags = HASHTAG_RE.findall(f"{title} {raw_desc}")
    seen: set[str] = set()
    hashtags: list[str] = []

    def add_tag(tag: str) -> None:
        low = tag.lower()
        if low not in seen:
            seen.add(low)
            hashtags.append(tag)

    for tag in found_tags:
        add_tag(tag)

    if not hashtags:
        for t in item.get("tags") or []:
            clean = re.sub(r"[^A-Za-z0-9_]", "", str(t))
            if clean:
                add_tag(f"#{clean}")
            if len(hashtags) >= 5:
                break

    for ctag in _detect_creator_tags(f"{title} {raw_desc}", channel):
        add_tag(ctag)

    if len(found_tags) == 0:
        for dtag in DEFAULT_HASHTAGS:
            add_tag(dtag)

    hook = _clean_hook_sentence(raw_desc, title, channel)
    return hook, hashtags[:8]


def _windows_for_day(post_windows: list[str] | dict[str, list[str]], day: dt.date) -> list[str]:
    """Resolve HH:MM-HH:MM windows for a specific date from list or day-keyed dict."""
    if isinstance(post_windows, dict):
        day_key = DAY_KEYS[day.weekday()]
        return list(post_windows.get(day_key) or post_windows.get("default") or ["16:45-18:45"])
    return list(post_windows or ["16:45-18:45"])


def pick_random_post_time(
    post_windows: list[str] | dict[str, list[str]],
    now: dt.datetime | None = None,
    target_day: dt.date | None = None,
) -> dt.datetime:
    """Pick a random future datetime within one of the configured HH:MM-HH:MM windows."""
    ref = now or dt.datetime.now()
    candidates: list[tuple[dt.datetime, dt.datetime]] = []

    days_to_check = [target_day] if target_day is not None else [ref.date(), ref.date() + dt.timedelta(days=1)]
    for day in days_to_check:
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
        if target_day is not None and target_day > ref.date():
            return dt.datetime.combine(target_day, dt.time(18, 0))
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


def post_video_to_tiktok(
    video_path: Path,
    caption: str,
    access_token: str,
    privacy_level: str = "SELF_ONLY",
) -> dict[str, Any]:
    """Upload and publish an MP4 video via TikTok Content Posting API v2."""
    if not access_token:
        raise ValueError("TIKTOK_ACCESS_TOKEN is not configured in .env.")
    if not video_path.is_file():
        raise FileNotFoundError(f"Video file not found: {video_path}")

    video_bytes = video_path.read_bytes()
    size = len(video_bytes)
    payload = {
        "post_info": {
            "title": caption[:2200],
            "privacy_level": privacy_level,
        },
        "source_info": {
            "source": "FILE_UPLOAD",
            "video_size": size,
            "chunk_size": size,
            "total_chunk_count": 1,
        },
    }
    init_req = urllib.request.Request(
        TIKTOK_INIT_URL,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {access_token}",
            "Content-Type": "application/json; charset=UTF-8",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(init_req, timeout=30) as resp:
            init_data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="ignore")
        raise RuntimeError(f"TikTok init error ({exc.code}): {detail[:250]}") from exc

    upload_url = (init_data.get("data") or {}).get("upload_url")
    publish_id = (init_data.get("data") or {}).get("publish_id")
    if not upload_url:
        raise RuntimeError(f"TikTok init did not return upload_url: {init_data}")

    put_req = urllib.request.Request(
        upload_url,
        data=video_bytes,
        headers={
            "Content-Type": "video/mp4",
            "Content-Length": str(size),
            "Content-Range": f"bytes 0-{size - 1}/{size}",
        },
        method="PUT",
    )
    try:
        with urllib.request.urlopen(put_req, timeout=120) as put_resp:
            if put_resp.status not in {200, 201, 204}:
                raise RuntimeError(f"TikTok upload returned HTTP {put_resp.status}")
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="ignore")
        raise RuntimeError(f"TikTok upload error ({exc.code}): {detail[:250]}") from exc

    return {"publish_id": publish_id, "init": init_data}
