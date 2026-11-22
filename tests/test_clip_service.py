"""Unit tests for clip_service core logic."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from clip_service import (
    build_download_command,
    extract_viral_moments,
    fetch_channel_shorts,
    normalize_shorts_channel_url,
    resolve_download_path,
    search_viral_clips,
    validate_clip_url,
)


class TestClipService(unittest.TestCase):
    def test_validate_clip_url(self) -> None:
        self.assertEqual(
            validate_clip_url(" https://www.youtube.com/shorts/dQw4w9WgXcQ "),
            "https://www.youtube.com/shorts/dQw4w9WgXcQ",
        )
        self.assertEqual(
            validate_clip_url("https://www.tiktok.com/@streamer/video/123456"),
            "https://www.tiktok.com/@streamer/video/123456",
        )
        with self.assertRaises(ValueError):
            validate_clip_url("ftp://youtube.com/watch?v=1")
        with self.assertRaises(ValueError):
            validate_clip_url("https://evil.example.com/watch?v=1")

    def test_resolve_download_path_blocks_traversal(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            self.assertEqual(resolve_download_path(base, "clip.mp4"), (base / "clip.mp4").resolve())
            with self.assertRaises(ValueError):
                resolve_download_path(base, "../secret.txt")
            with self.assertRaises(ValueError):
                resolve_download_path(base, "sub/clip.mp4")

    def test_extract_viral_moments_from_heatmap(self) -> None:
        info = {
            "duration": 300,
            "heatmap": [
                {"start_time": 10, "end_time": 20, "value": 0.4},
                {"start_time": 120, "end_time": 130, "value": 0.95},
                {"start_time": 130, "end_time": 140, "value": 0.90},  # overlaps peak at 125
                {"start_time": 240, "end_time": 250, "value": 0.80},
            ],
        }
        moments = extract_viral_moments(info, top_k=2, clip_seconds=40)
        self.assertEqual(len(moments), 2)
        self.assertEqual(moments[0]["score"], 95)
        self.assertEqual(moments[1]["score"], 80)
        self.assertLessEqual(moments[0]["end"], moments[1]["start"])

    def test_extract_viral_moments_fallback_without_heatmap(self) -> None:
        moments = extract_viral_moments({"duration": 180}, top_k=3, clip_seconds=45)
        self.assertEqual(len(moments), 3)
        self.assertEqual(moments[0]["source"], "interval")

    def test_build_download_command_sections(self) -> None:
        cmd = build_download_command("https://youtu.be/abc", "out.mp4", start_sec=10, end_sec=55)
        self.assertIn("--download-sections", cmd)
        self.assertIn("*10-55", cmd)
        with self.assertRaises(ValueError):
            build_download_command("https://youtu.be/abc", "out.mp4", start_sec=50, end_sec=10)

    @patch("clip_service.subprocess.run")
    def test_search_viral_clips_filters_shorts_and_sorts_by_views(self, mock_run: MagicMock) -> None:
        line1 = json.dumps({"id": "a", "title": "Low Short", "view_count": 100, "duration": 30})
        line2 = json.dumps({"id": "b", "title": "Viral Short", "view_count": 500000, "duration": 45})
        line3 = json.dumps({"id": "c", "title": "Full VOD", "view_count": 9000000, "duration": 3600})
        mock_run.return_value = MagicMock(returncode=0, stdout=f"{line1}\n{line2}\n{line3}\n", stderr="")

        results = search_viral_clips("kai cenat", category="streamers", max_results=5, max_duration=90)
        self.assertEqual([r["id"] for r in results], ["b", "a"])
        self.assertEqual(results[0]["url"], "https://www.youtube.com/shorts/b")

    @patch("clip_service.subprocess.run")
    def test_fetch_channel_shorts_normalizes_url_and_sorts(self, mock_run: MagicMock) -> None:
        self.assertEqual(
            normalize_shorts_channel_url("https://www.youtube.com/@ShxtsnGigsReacts"),
            "https://www.youtube.com/@ShxtsnGigsReacts/shorts",
        )
        s1 = json.dumps({"id": "s1", "title": "Funny Clip", "description": "Wild moment", "view_count": 2000, "duration": 35})
        s2 = json.dumps({"id": "s2", "title": "Viral Clip", "description": "Crazy reaction", "view_count": 90000, "duration": 28})
        mock_run.return_value = MagicMock(returncode=0, stdout=f"{s1}\n{s2}\n", stderr="")

        results = fetch_channel_shorts("https://www.youtube.com/@ShxtsnGigsReacts", max_results=5)
        self.assertEqual([r["id"] for r in results], ["s2", "s1"])
        self.assertEqual(results[0]["description"], "Crazy reaction")


if __name__ == "__main__":
    unittest.main()
