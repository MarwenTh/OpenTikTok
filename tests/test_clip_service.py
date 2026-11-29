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
    parse_iso8601_duration,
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

    @patch("clip_service.load_youtube_api_key", return_value="")
    def test_requires_youtube_api_key_for_search_and_channel(self, _mock_key: MagicMock) -> None:
        with self.assertRaises(ValueError):
            search_viral_clips("kai cenat")
        with self.assertRaises(ValueError):
            fetch_channel_shorts("https://www.youtube.com/@ShxtsnGigsReacts")

    @patch("clip_service.load_youtube_api_key", return_value="fake-yt-key")
    @patch("clip_service._yt_api_get")
    def test_fetch_channel_shorts_via_youtube_api(self, mock_api: MagicMock, _mock_key: MagicMock) -> None:
        self.assertEqual(
            normalize_shorts_channel_url("https://www.youtube.com/@ShxtsnGigsReacts"),
            "https://www.youtube.com/@ShxtsnGigsReacts/shorts",
        )
        mock_api.side_effect = [
            {"items": [{"contentDetails": {"relatedPlaylists": {"uploads": "UU123"}}}]},
            {"items": [{"contentDetails": {"videoId": "s1"}}, {"contentDetails": {"videoId": "s2"}}]},
            {
                "items": [
                    {
                        "id": "s1",
                        "snippet": {"title": "Funny Clip", "description": "Wild moment", "channelTitle": "ShxtsnGigs"},
                        "contentDetails": {"duration": "PT35S"},
                        "statistics": {"viewCount": "2000"},
                    },
                    {
                        "id": "s2",
                        "snippet": {"title": "Viral Clip", "description": "Crazy reaction", "channelTitle": "ShxtsnGigs"},
                        "contentDetails": {"duration": "PT28S"},
                        "statistics": {"viewCount": "90000"},
                    },
                ]
            },
        ]
        results = fetch_channel_shorts("https://www.youtube.com/@ShxtsnGigsReacts", max_results=5)
        self.assertEqual([r["id"] for r in results], ["s2", "s1"])
        self.assertEqual(results[0]["description"], "Crazy reaction")

    @patch("clip_service.load_youtube_api_key", return_value="fake-yt-key")
    @patch("clip_service._yt_api_get")
    def test_youtube_data_api_search_and_duration_parsing(self, mock_api: MagicMock, _mock_key: MagicMock) -> None:
        self.assertEqual(parse_iso8601_duration("PT45S"), 45)
        self.assertEqual(parse_iso8601_duration("PT1M12S"), 72)
        mock_api.side_effect = [
            {"items": [{"id": {"videoId": "vid1"}}, {"id": {"videoId": "vid2"}}]},
            {
                "items": [
                    {
                        "id": "vid1",
                        "snippet": {"title": "Short 1", "description": "Great clip #viral", "tags": ["speed"], "channelTitle": "Clips"},
                        "contentDetails": {"duration": "PT38S"},
                        "statistics": {"viewCount": "250000"},
                    },
                    {
                        "id": "vid2",
                        "snippet": {"title": "Too Long", "description": "Full stream", "channelTitle": "VODs"},
                        "contentDetails": {"duration": "PT15M"},
                        "statistics": {"viewCount": "999999"},
                    },
                ]
            },
        ]
        results = search_viral_clips("ishowspeed", max_results=5, max_duration=90)
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["id"], "vid1")
        self.assertEqual(results[0]["tags"], ["speed"])
        self.assertEqual(results[0]["view_count"], 250000)


if __name__ == "__main__":
    unittest.main()
