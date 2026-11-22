"""Unit tests for hashtag/description extraction, random scheduling, and auto pipeline."""

import datetime as dt
import tempfile
import unittest
from pathlib import Path

from tiktok_poster import (
    extract_description_and_hashtags,
    load_tiktok_token,
    pick_random_post_time,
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

    def test_pick_random_post_time_within_window(self) -> None:
        now = dt.datetime(2026, 11, 22, 10, 0)  # Sunday
        picked = pick_random_post_time(["12:00-13:30"], now=now)
        self.assertEqual(picked.date(), now.date())
        self.assertGreaterEqual(picked, dt.datetime(2026, 11, 22, 12, 0))
        self.assertLessEqual(picked, dt.datetime(2026, 11, 22, 13, 30))

        # Day-specific dict: Tuesday uses tue window (13:45-17:45)
        tue = dt.datetime(2026, 11, 24, 10, 0)
        picked_tue = pick_random_post_time({"default": ["07:45-09:45"], "tue": ["13:45-17:45"]}, now=tue)
        self.assertGreaterEqual(picked_tue, dt.datetime(2026, 11, 24, 13, 45))
        self.assertLessEqual(picked_tue, dt.datetime(2026, 11, 24, 17, 45))

    def test_load_tiktok_token_from_dotenv(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            (base / ".env").write_text("TIKTOK_ACCESS_TOKEN=tk_test_123\n", encoding="utf-8")
            self.assertEqual(load_tiktok_token(base), "tk_test_123")


if __name__ == "__main__":
    unittest.main()
