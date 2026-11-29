"""Browser-based TikTok Studio uploader using Playwright and a persistent Chrome profile."""

from __future__ import annotations

import random
import time
from pathlib import Path

from clip_service import log_event

TIKTOK_UPLOAD_URL = "https://www.tiktok.com/tiktokstudio/upload"
DEFAULT_SESSION_DIR = Path(__file__).resolve().parent / "tiktok_session"


def _human_pause(min_sec: float = 1.0, max_sec: float = 2.5) -> None:
    """Sleep for a randomized human-like interval."""
    time.sleep(random.uniform(min_sec, max_sec))


def _human_type_caption(page: object, caption: str) -> None:
    """Type description and hashtags at human speed, handling TikTok hashtag popups."""
    parts = caption.strip().split()
    desc_words = [w for w in parts if not w.startswith("#")]
    hashtags = [w for w in parts if w.startswith("#")]

    if desc_words:
        for ch in " ".join(desc_words):
            page.keyboard.type(ch, delay=random.randint(45, 95))
            if ch == " " and random.random() < 0.2:
                time.sleep(random.uniform(0.08, 0.22))
        _human_pause(0.6, 1.2)
        page.keyboard.press("Space")

    for tag in hashtags:
        for ch in tag:
            page.keyboard.type(ch, delay=random.randint(55, 110))
        time.sleep(random.uniform(0.35, 0.65))
        page.keyboard.press("Escape")
        page.keyboard.press("Space")
        _human_pause(0.3, 0.7)


def has_browser_session(session_dir: Path = DEFAULT_SESSION_DIR) -> bool:
    """Return True if a persistent TikTok Chrome profile directory exists."""
    return session_dir.is_dir() and any(session_dir.iterdir())


def _launch_context(playwright_obj: object, session_dir: Path, headless: bool = False):
    """Launch a persistent Chrome context so TikTok login cookies persist across runs."""
    session_dir.mkdir(parents=True, exist_ok=True)
    return playwright_obj.chromium.launch_persistent_context(
        user_data_dir=str(session_dir),
        channel="chrome",
        headless=headless,
        viewport={"width": 1280, "height": 900},
        args=["--disable-blink-features=AutomationControlled"],
    )


def login_tiktok_browser(session_dir: Path = DEFAULT_SESSION_DIR, timeout_sec: int = 180) -> bool:
    """Open Chrome so the user can sign into TikTok once and persist cookies."""
    from playwright.sync_api import sync_playwright

    log_event("Opening Chrome for one-time TikTok login...")
    with sync_playwright() as p:
        ctx = _launch_context(p, session_dir, headless=False)
        try:
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            page.goto(TIKTOK_UPLOAD_URL, wait_until="domcontentloaded", timeout=30000)
            # Wait until TikTok Studio upload input appears (meaning user is logged in).
            page.wait_for_selector('input[type="file"]', state="attached", timeout=timeout_sec * 1000)
            log_event("TikTok browser session saved! You can close or let it finish.")
            return True
        finally:
            ctx.close()


def upload_video_browser(
    video_path: Path,
    caption: str,
    session_dir: Path = DEFAULT_SESSION_DIR,
    headless: bool = False,
) -> dict[str, str]:
    """Upload and publish an MP4 video to TikTok Studio using the saved browser session."""
    from playwright.sync_api import sync_playwright

    if not video_path.is_file():
        raise FileNotFoundError(f"Video file not found: {video_path}")
    if not has_browser_session(session_dir):
        raise RuntimeError("No TikTok browser session found. Click 'Browser Login' first.")

    log_event(f"Browser upload starting for '{video_path.name}'...")
    with sync_playwright() as p:
        ctx = _launch_context(p, session_dir, headless=headless)
        try:
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            page.goto(TIKTOK_UPLOAD_URL, wait_until="domcontentloaded", timeout=30000)
            _human_pause(2.0, 3.8)

            if "/login" in page.url:
                raise RuntimeError("TikTok session expired. Click 'Browser Login' to sign in again.")

            file_input = page.wait_for_selector('input[type="file"]', state="attached", timeout=30000)
            assert file_input is not None
            _human_pause(1.0, 2.0)
            file_input.set_input_files(str(video_path.resolve()))
            log_event("Video selected; waiting for upload & processing to reach 100%...")

            # Wait until TikTok Studio finishes uploading & processing (100% / Uploaded / Post enabled).
            page.wait_for_function(
                """() => {
                    const text = document.body.innerText || '';
                    const pctMatch = text.match(/\\b(\\d{1,3})%/);
                    const pctDone = !pctMatch || Number(pctMatch[1]) >= 100;
                    const stillBusy = /\\b(Uploading|Processing)\\b/i.test(text) && !/\\bUploaded\\b/i.test(text);
                    const hasPreview = Boolean(document.querySelector('video'));
                    const hasUploaded = /\\bUploaded\\b/i.test(text);
                    const postBtn = document.querySelector('button[data-e2e="post_video_button"]') ||
                        [...document.querySelectorAll('button')].find(b => b.innerText.trim() === 'Post');
                    const postReady = Boolean(postBtn && !postBtn.disabled && postBtn.getAttribute('aria-disabled') !== 'true');
                    return (hasUploaded || (hasPreview && pctDone && postReady)) && !stillBusy;
                }""",
                timeout=180000,
            )
            _human_pause(2.0, 3.5)
            log_event("Video 100% uploaded; typing description & hashtags slowly like a human...")

            caption_box = page.locator('[contenteditable="true"]').first
            caption_box.scroll_into_view_if_needed()
            caption_box.wait_for(state="visible", timeout=30000)
            _human_pause(0.8, 1.5)
            caption_box.click()
            _human_pause(0.6, 1.1)
            page.keyboard.press("Control+A")
            _human_pause(0.3, 0.6)
            page.keyboard.press("Backspace")
            _human_pause(0.5, 1.0)
            if caption.strip():
                _human_type_caption(page, caption[:2200])
            _human_pause(1.8, 3.2)
            log_event("Bio & hashtags entered; scrolling down to Post button...")

            # Scroll down smoothly like a human before locating the bottom Post button.
            for _ in range(4):
                page.mouse.wheel(0, 400)
                _human_pause(0.35, 0.7)
            page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
            _human_pause(0.6, 1.2)

            post_btn = (
                page.locator('button[data-e2e="post_video_button"]')
                .or_(page.get_by_role("button", name="Post", exact=True))
                .last
            )
            post_btn.scroll_into_view_if_needed()
            post_btn.wait_for(state="visible", timeout=60000)

            deadline = time.time() + 180
            while time.time() < deadline:
                aria_disabled = post_btn.get_attribute("aria-disabled")
                if post_btn.is_enabled() and aria_disabled != "true":
                    break
                time.sleep(1.0)
            else:
                raise TimeoutError("Timed out waiting for the Post button to become enabled.")

            _human_pause(1.5, 3.0)
            post_btn.click()
            log_event("Clicked 'Post' at bottom; waiting for TikTok Studio confirmation...")

            # Handle optional confirmation modal if TikTok prompts "Continue to post?" / "Post now".
            try:
                confirm_btn = page.locator('button:has-text("Post now"), button:has-text("Continue")').first
                if confirm_btn.is_visible(timeout=2500):
                    confirm_btn.click()
            except Exception:  # noqa: BLE001
                pass

            # Verify TikTok actually accepted the post (URL redirect or success text).
            page.wait_for_function(
                """() => {
                    const url = window.location.href;
                    const text = document.body.innerText || '';
                    return !url.includes('/upload') || /Your video is being uploaded|Manage your posts|Uploaded to TikTok/i.test(text);
                }""",
                timeout=45000,
            )
            log_event(f"Confirmed published '{video_path.name}' on TikTok Studio!")
            return {"status": "posted", "url": page.url}
        finally:
            ctx.close()
