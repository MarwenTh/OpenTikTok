"""Unit tests for hashtag/description extraction, random scheduling, OAuth, and TikTok upload."""

import datetime as dt
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from auto_pipeline import FAILED_CLIP_IDS, cleanup_posted_files, count_clips_added_today, is_pre_edited_clip, missing_schedule_days, process_due_posts, run_once
from clip_service import build_tiktok_transform_command, extract_video_id, known_video_ids, record_downloaded_video
from notifier import send_notification
from server import _watched_mtimes
from tiktok_browser import has_browser_session
from tiktok_poster import (
    build_tiktok_auth_url,
    extract_description_and_hashtags,
    extract_oauth_code,
    load_tiktok_token,
    pick_random_post_time,
    post_video_to_tiktok,
    refresh_tiktok_token,
    save_env_vars,
)


class TestAutoPipeline(unittest.TestCase):
    def test_extract_description_and_hashtags(self) -> None:
        item = {
            "title": "IShowSpeed loses it! #ishowspeed #viral",
            "description": "Crazy stream moment #twitch #FYP #viral",
        }
        desc, tags = extract_description_and_hashtags(item)
        self.assertIn("Crazy stream moment", desc)
        self.assertNotIn("#", desc)
        self.assertEqual(tags, ["#ishowspeed", "#viral", "#twitch", "#FYP"])

        # Fallback to defaults + detected streamer tag when no hashtags exist
        no_tag_item = {"title": "Kai Cenat reacts to ShxtsnGigs", "description": "Hilarious moment"}
        desc2, tags2 = extract_description_and_hashtags(no_tag_item)
        self.assertEqual(desc2, "Hilarious moment")
        for expected in ("#kaicenat", "#shxtsngigs", "#fyp", "#clips", "#viral", "#streamer", "#compilation"):
            self.assertIn(expected, tags2)

        promo_item = {
            "title": "Pay The Bill | ShxtsnGigs Reacts",
            "channel": "ShxtsnGigs Reacts",
            "description": "I'd genuinely be SO mad 💀",
        }
        desc3, _ = extract_description_and_hashtags(promo_item)
        self.assertEqual(desc3, "I'd genuinely be SO mad 💀")

    def test_pick_random_post_time_within_window(self) -> None:
        now = dt.datetime(2026, 11, 22, 10, 0)
        picked = pick_random_post_time(["12:00-13:30"], now=now)
        self.assertEqual(picked.date(), now.date())
        self.assertGreaterEqual(picked, dt.datetime(2026, 11, 22, 12, 0))
        self.assertLessEqual(picked, dt.datetime(2026, 11, 22, 13, 30))

        tue = dt.datetime(2026, 11, 24, 10, 0)
        picked_tue = pick_random_post_time({"default": ["07:45-09:45"], "tue": ["13:45-17:45"]}, now=tue)
        self.assertGreaterEqual(picked_tue, dt.datetime(2026, 11, 24, 13, 45))
        self.assertLessEqual(picked_tue, dt.datetime(2026, 11, 24, 17, 45))

    def test_load_tiktok_token_and_save_env_vars(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            save_env_vars(base / ".env", {"OTHER": "1"})
            save_env_vars(base / ".env", {"TIKTOK_ACCESS_TOKEN": "tk_test_123"})
            self.assertEqual(load_tiktok_token(base), "tk_test_123")
            self.assertIn("OTHER=1", (base / ".env").read_text(encoding="utf-8"))

    def test_oauth_url_and_code_extraction(self) -> None:
        url = build_tiktok_auth_url("ck_123", "https://github.com/MarwenTh/OpenTikTok", state="abc")
        self.assertIn("client_key=ck_123", url)
        self.assertIn("video.publish", url)
        self.assertEqual(
            extract_oauth_code("https://github.com/MarwenTh/OpenTikTok?code=auth_999&state=abc"),
            "auth_999",
        )

    @patch("tiktok_poster.urllib.request.urlopen")
    def test_post_video_to_tiktok_init_and_put(self, mock_urlopen: MagicMock) -> None:
        init_resp = MagicMock()
        init_resp.read.return_value = json.dumps(
            {"data": {"publish_id": "pub_1", "upload_url": "https://upload.tiktok.example/put"}}
        ).encode("utf-8")
        init_resp.__enter__.return_value = init_resp

        put_resp = MagicMock()
        put_resp.status = 201
        put_resp.__enter__.return_value = put_resp

        mock_urlopen.side_effect = [init_resp, put_resp]

        with tempfile.TemporaryDirectory() as tmp:
            mp4 = Path(tmp) / "clip.mp4"
            mp4.write_bytes(b"fake-mp4-bytes")
            res = post_video_to_tiktok(mp4, "Test caption #viral", "tok_abc", privacy_level="SELF_ONLY")
            self.assertEqual(res["publish_id"], "pub_1")
            self.assertEqual(mock_urlopen.call_count, 2)

    @patch("tiktok_poster.urllib.request.urlopen")
    def test_refresh_tiktok_token_updates_env(self, mock_urlopen: MagicMock) -> None:
        resp = MagicMock()
        resp.read.return_value = json.dumps(
            {"access_token": "new_tok", "refresh_token": "new_ref"}
        ).encode("utf-8")
        resp.__enter__.return_value = resp
        mock_urlopen.return_value = resp

        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            save_env_vars(
                base / ".env",
                {
                    "TIKTOK_CLIENT_KEY": "ck",
                    "TIKTOK_CLIENT_SECRET": "cs",
                    "TIKTOK_REFRESH_TOKEN": "old_ref",
                },
            )
            new_tok = refresh_tiktok_token(base)
            self.assertEqual(new_tok, "new_tok")
            self.assertEqual(load_tiktok_token(base), "new_tok")

    def test_has_browser_session(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sess = Path(tmp) / "tiktok_session"
            self.assertFalse(has_browser_session(sess))
            sess.mkdir()
            self.assertFalse(has_browser_session(sess))
            (sess / "Cookies").write_text("ok", encoding="utf-8")
            self.assertTrue(has_browser_session(sess))

    def test_download_history_dedupes_clips(self) -> None:
        self.assertEqual(extract_video_id("https://www.youtube.com/shorts/gjLb5GxSQ7U"), "gjLb5GxSQ7U")
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            hist = base / "downloaded_history.json"
            record_downloaded_video(hist, "abc12345678", "https://www.youtube.com/shorts/abc12345678", "abc12345678_clip.mp4")
            record_downloaded_video(hist, "abc12345678", "https://www.youtube.com/shorts/abc12345678", "abc12345678_clip.mp4")
            (base / "xyz98765432_other.mp4").write_bytes(b"mp4")
            ids = known_video_ids(hist, base)
            self.assertEqual(ids, {"abc12345678", "xyz98765432"})

    def test_watched_mtimes_tracks_code_and_ignores_downloads(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            (base / "server.py").write_text("x = 1", encoding="utf-8")
            (base / "downloads").mkdir()
            (base / "downloads" / "clip.mp4").write_bytes(b"123")
            mtimes = _watched_mtimes(base)
            self.assertIn(base / "server.py", mtimes)
            self.assertNotIn(base / "downloads" / "clip.mp4", mtimes)

    @patch("auto_pipeline.upload_video_browser")
    @patch("auto_pipeline.has_browser_session", return_value=True)
    def test_uploaded_video_is_deleted_and_recorded_in_history(self, _mock_sess: MagicMock, _mock_up: MagicMock) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dl = Path(tmp)
            mp4 = dl / "vid12345678_test.mp4"
            mp4.write_bytes(b"mp4data")
            queue = [
                {
                    "clip_id": "vid12345678",
                    "source_url": "https://www.youtube.com/shorts/vid12345678",
                    "filename": mp4.name,
                    "description": "Funny clip",
                    "hashtags": ["#fyp"],
                    "scheduled_at": "2020-01-01T10:00",
                    "status": "scheduled",
                }
            ]
            posted = process_due_posts(queue, dl, upload_mode="browser", delete_after_hours=0)
            self.assertEqual(posted, 1)
            self.assertFalse(mp4.exists())
            self.assertEqual(queue[0]["status"], "posted")
            self.assertIn("vid12345678", known_video_ids(dl / "downloaded_history.json", dl))

    def test_delayed_cleanup_and_daily_quota_count(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dl = Path(tmp)
            mp4 = dl / "late1234567_test.mp4"
            mp4.write_bytes(b"mp4data")
            posted_at = dt.datetime(2026, 11, 23, 12, 0)
            queue = [
                {
                    "clip_id": "late1234567",
                    "filename": mp4.name,
                    "added_date": "2026-11-23",
                    "posted_at": posted_at.isoformat(timespec="minutes"),
                    "status": "posted",
                }
            ]
            self.assertEqual(count_clips_added_today(queue, today=dt.date(2026, 11, 23)), 1)
            # 1 hour later: kept
            self.assertEqual(cleanup_posted_files(queue, dl, delete_after_hours=2, now=posted_at + dt.timedelta(hours=1)), 0)
            self.assertTrue(mp4.exists())
            # 2.5 hours later: deleted
            self.assertEqual(cleanup_posted_files(queue, dl, delete_after_hours=2, now=posted_at + dt.timedelta(hours=2, minutes=30)), 1)
            self.assertFalse(mp4.exists())

    @patch("notifier._curl_request", return_value={"ok": True})
    def test_send_telegram_notification(self, mock_curl: MagicMock) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            save_env_vars(base / ".env", {"TELEGRAM_BOT_TOKEN": "123:abc", "TELEGRAM_CHAT_ID": "999"})
            self.assertTrue(send_notification("Hello from OpenTikTok", base_dir=base))
            self.assertEqual(mock_curl.call_count, 1)

    def test_build_tiktok_transform_command_preserves_original(self) -> None:
        inp = Path("downloads/orig.mp4")
        out = Path("downloads/orig_edited.mp4")
        cmd = build_tiktok_transform_command(inp, out, hook_text="Worst thing you've done 💀: test", duration_sec=25.0)
        self.assertIn("-map_metadata", cmd)
        self.assertEqual(cmd[cmd.index("-ss") + 1], "0.8")
        af = cmd[cmd.index("-af") + 1]
        self.assertIn("equalizer=", af)
        fc = cmd[cmd.index("-filter_complex") + 1]
        self.assertIn("boxblur=25:5", fc)
        self.assertIn("color=c=0xccff00@0.9:s=1080x8", fc)
        self.assertIn("drawtext=", fc)
        self.assertEqual(cmd[-1], str(out))

    def test_is_pre_edited_clip(self) -> None:
        self.assertTrue(is_pre_edited_clip({"title": "she is smart #ishowspeed #edit"}))
        self.assertFalse(is_pre_edited_clip({"title": "IShowSpeed reacts to fan", "description": "Crazy moment"}))

    @patch("auto_pipeline.search_viral_clips")
    def test_run_once_skips_search_when_disabled(self, mock_search: MagicMock) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            cfg = base / "schedule_config.json"
            cfg.write_text('{"sources": ["ishowspeed"], "clips_per_run": 2}', encoding="utf-8")
            res = run_once(cfg, base / "dl", base / "q.json", search_enabled=False)
            self.assertEqual(res["downloaded"], 0)
            mock_search.assert_not_called()

    @patch("auto_pipeline._download_sync")
    @patch("auto_pipeline.search_viral_clips")
    def test_run_once_falls_through_to_next_clip_on_download_error(self, mock_search: MagicMock, mock_dl: MagicMock) -> None:
        FAILED_CLIP_IDS.clear()
        mock_search.return_value = [
            {"id": "bad12345678", "url": "https://www.youtube.com/shorts/bad12345678", "title": "Bad", "view_count": 900},
            {"id": "ok123456789", "url": "https://www.youtube.com/shorts/ok123456789", "title": "Good", "view_count": 500},
        ]
        mock_dl.side_effect = [RuntimeError("HTTP 403"), "ok123456789_Good.mp4"]
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            cfg = base / "schedule_config.json"
            cfg.write_text('{"sources": ["ishowspeed"], "clips_per_run": 1, "transform_for_tiktok": false}', encoding="utf-8")
            res = run_once(cfg, base / "dl", base / "q.json", search_enabled=True)
            self.assertEqual(res["downloaded"], 1)
            self.assertEqual(res["added"][0]["clip_id"], "ok123456789")
            self.assertIn("bad12345678", FAILED_CLIP_IDS)

    def test_missing_schedule_days_maintains_3_day_buffer(self) -> None:
        today = dt.date(2026, 11, 27)
        queue = [
            {"clip_id": "a", "scheduled_at": "2026-11-27T18:00"},
            {"clip_id": "b", "scheduled_at": "2026-11-27T20:00"},
            {"clip_id": "c", "scheduled_at": "2026-11-28T18:00"},
        ]
        slots = missing_schedule_days(queue, daily_target=2, schedule_days=3, today=today)
        # Day 1 full (2/2), Day 2 needs 1, Day 3 needs 2
        self.assertEqual(slots, [dt.date(2026, 11, 28), dt.date(2026, 11, 29), dt.date(2026, 11, 29)])


if __name__ == "__main__":
    unittest.main()
