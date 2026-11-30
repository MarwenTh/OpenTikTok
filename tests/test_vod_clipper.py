"""Unit tests for vod_clipper heatmap cutting and word-by-word ASS captioning."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from vod_clipper import (
    build_vod_clip_command,
    build_word_by_word_ass,
    extract_word_timings_from_json3,
    generate_clip_metadata_from_transcript,
    rank_viral_moments_from_transcript,
    rewrite_clip_metadata_with_gemini,
)


class TestVodClipper(unittest.TestCase):
    def test_extract_word_timings_and_generate_ass(self) -> None:
        sample = {
            "events": [
                {
                    "tStartMs": 5000,
                    "segs": [{"utf8": "outside"}],
                },
                {
                    "tStartMs": 10000,
                    "segs": [
                        {"utf8": "Speed", "tOffsetMs": 0},
                        {"utf8": " did", "tOffsetMs": 300},
                        {"utf8": " not", "tOffsetMs": 600},
                        {"utf8": " expect", "tOffsetMs": 900},
                        {"utf8": " this", "tOffsetMs": 1300},
                    ],
                },
                {
                    "tStartMs": 60000,
                    "segs": [{"utf8": "too_late"}],
                },
            ]
        }
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            j3 = tmp_dir / "subs.json3"
            j3.write_text(json.dumps(sample), encoding="utf-8")

            words = extract_word_timings_from_json3(j3, start_sec=10.0, end_sec=40.0)
            self.assertEqual([w[0] for w in words], ["Speed", "did", "not", "expect", "this"])
            self.assertAlmostEqual(words[0][1], 0.0)
            self.assertAlmostEqual(words[1][1], 0.3)

            ass_path = build_word_by_word_ass(words, tmp_dir / "out.ass", words_per_chunk=3)
            self.assertIsNotNone(ass_path)
            content = ass_path.read_text(encoding="utf-8")
            self.assertIn("[V4+ Styles]", content)
            self.assertIn(r"{\c&H00FFCC&\fscx108\fscy108}SPEED{\c&H00FFFFFF&\fscx100\fscy100}", content)
            self.assertIn(r"{\an2\pos(540,1540)}", content)
            self.assertIn("Dialogue: 0,0:00:00.00,", content)

    def test_deduplicates_styled_json3_and_prevents_overlap(self) -> None:
        sample = {
            "events": [
                {
                    "tStartMs": 15834,
                    "dDurationMs": 1667,
                    "segs": [
                        {"utf8": "\u200b", "pPenId": 1},
                        {"utf8": "\u200b \u200baround ", "pPenId": 3, "tOffsetMs": 962},
                        {"utf8": "the ", "pPenId": 3, "tOffsetMs": 1220},
                        {"utf8": "world--", "pPenId": 3, "tOffsetMs": 1370},
                        {"utf8": "\u200b \u200b", "pPenId": 3, "tOffsetMs": 1371},
                    ],
                },
                {
                    "tStartMs": 15834,
                    "dDurationMs": 1667,
                    "segs": [
                        {"utf8": "\u200b", "pPenId": 1},
                        {"utf8": "\u200b \u200baround ", "pPenId": 4, "tOffsetMs": 962},
                        {"utf8": "the ", "pPenId": 4, "tOffsetMs": 1220},
                        {"utf8": "world--", "pPenId": 4, "tOffsetMs": 1370},
                    ],
                },
            ]
        }
        with tempfile.TemporaryDirectory() as tmp:
            j3 = Path(tmp) / "mrbeast.json3"
            j3.write_text(json.dumps(sample), encoding="utf-8")
            words = extract_word_timings_from_json3(j3, start_sec=5.0, end_sec=30.0)
            self.assertEqual([w[0] for w in words], ["around", "the", "world--"])
            for prev, cur in zip(words, words[1:]):
                self.assertLessEqual(prev[2], cur[1])

    def test_generate_clip_metadata_from_transcript(self) -> None:
        words = [
            ("We", 0.0, 0.2),
            ("drove", 0.2, 0.5),
            ("all", 0.5, 0.7),
            ("day.", 0.7, 1.0),
            ("The", 1.1, 1.3),
            ("police", 1.3, 1.7),
            ("just", 1.7, 2.0),
            ("pulled", 2.0, 2.3),
            ("over", 2.3, 2.6),
            ("our", 2.6, 2.9),
            ("$500,000", 2.9, 3.4),
            ("Lamborghini!", 3.4, 4.0),
        ]
        hook, desc, tags = generate_clip_metadata_from_transcript(
            words,
            vod_title="Drive Around Earth In Lamborghini, Keep It!",
            channel="MrBeast",
        )
        self.assertEqual(hook, "")
        self.assertIn("police", desc.lower())
        self.assertIn("MrBeast", desc)
        self.assertIn("#mrbeast", tags)
        self.assertIn("#lamborghini", tags)
        self.assertNotIn("#streamer", tags)

    def test_rank_viral_moments_from_transcript_prioritizes_hook_and_payoff(self) -> None:
        events = [
            # Boring segment 0s-30s
            {"tStartMs": 0, "dDurationMs": 8000, "segs": [{"utf8": "We are driving down the road today."}]},
            {"tStartMs": 10000, "dDurationMs": 8000, "segs": [{"utf8": "The weather is pretty normal right now."}]},
            {"tStartMs": 20000, "dDurationMs": 8000, "segs": [{"utf8": "Nothing much is happening on this street."}]},
            # Viral segment 40s-70s (strong hook + numbers + exclamation + payoff)
            {"tStartMs": 40000, "dDurationMs": 4000, "segs": [{"utf8": "WAIT! Did the police just stop our $500,000 car?!"}]},
            {"tStartMs": 45000, "dDurationMs": 6000, "segs": [{"utf8": "Bro this is CRAZY, look at the flashing lights!"}]},
            {"tStartMs": 55000, "dDurationMs": 6000, "segs": [{"utf8": "We almost crashed into the barrier at 100 mph!"}]},
            {"tStartMs": 64000, "dDurationMs": 5000, "segs": [{"utf8": "NO WAY we actually survived that!"}]},
        ]
        with tempfile.TemporaryDirectory() as tmp:
            j3 = Path(tmp) / "vod.json3"
            j3.write_text(json.dumps({"events": events}), encoding="utf-8")
            moments = rank_viral_moments_from_transcript(j3, duration=80.0, clip_seconds=30, top_k=2)
            self.assertGreaterEqual(len(moments), 1)
            top = moments[0]
            self.assertGreaterEqual(top["start"], 38)
            self.assertIn("STRONG HOOK", top["signals"])
            self.assertIn("police", top["hook"].lower())

    def test_rank_viral_moments_extends_grace_window_for_hot_payoff(self) -> None:
        events = [
            {"tStartMs": 0, "dDurationMs": 5000, "segs": [{"utf8": "WAIT! Did the police just stop our $500,000 car?!"}]},
            {"tStartMs": 5500, "dDurationMs": 12000, "segs": [{"utf8": "He walked right up to the window while the engine was still roaring."}]},
            {"tStartMs": 18000, "dDurationMs": 11500, "segs": [{"utf8": "Everyone inside froze because we thought we were getting arrested."}]},
            # Payoff lands at 30s-36s (within +12s grace of 30s target)
            {"tStartMs": 30000, "dDurationMs": 6000, "segs": [{"utf8": "NO WAY the officer actually asked for a selfie!"}]},
        ]
        with tempfile.TemporaryDirectory() as tmp:
            j3 = Path(tmp) / "grace.json3"
            j3.write_text(json.dumps({"events": events}), encoding="utf-8")
            moments = rank_viral_moments_from_transcript(j3, duration=45.0, clip_seconds=30, top_k=1)
            self.assertEqual(len(moments), 1)
            # Should extend past 30s to include the 36s payoff instead of chopping it off.
            self.assertGreaterEqual(moments[0]["end"], 36)

    @patch("vod_clipper.load_dotenv_value", return_value="fake-gemini-key")
    @patch("vod_clipper.subprocess.run")
    def test_rewrite_clip_metadata_with_gemini(self, mock_run: MagicMock, _mock_key: MagicMock) -> None:
        mock_run.return_value = MagicMock(
            returncode=0,
            stdout=json.dumps(
                {
                    "candidates": [
                        {
                            "content": {
                                "parts": [
                                    {
                                        "text": json.dumps(
                                            {
                                                "headline": "Why did police stop their Lambo?",
                                                "title": "Driving a Lambo across the world until police pull them over. Would you panic?",
                                                "hashtags": ["mrbeast", "#lamborghini", "#fyp", "#viral"],
                                                "payoff_second_estimate": 14,
                                                "alternatives": ["Police stopped their Lambo mid-challenge"],
                                            }
                                        )
                                    }
                                ]
                            }
                        }
                    ]
                }
            ),
        )
        words = [("The", 0.0, 0.2), ("police", 0.2, 0.5), ("stopped", 0.5, 0.9), ("us!", 0.9, 1.2)]
        hook, cap, tags = rewrite_clip_metadata_with_gemini(
            words, vod_title="Drive Around Earth In Lamborghini", channel="MrBeast"
        )
        self.assertEqual(hook, "Why did police stop their Lambo?")
        self.assertEqual(cap, "Why did police stop their Lambo?")
        self.assertIn("#mrbeast", tags)
        self.assertIn("#lamborghini", tags)

    def test_build_vod_clip_command_face_track_captions_and_edits(self) -> None:
        cmd = build_vod_clip_command(
            Path("tmp/raw.mp4"),
            Path("downloads/clip.mp4"),
            ass_path=Path("tmp/captions.ass"),
            crop_9x16=True,
            hook_text="Wait for the ending",
            duration_sec=45.0,
            face_crop=(607, 1080, "between(t,0.0,20.0)*420"),
        )
        self.assertIn("-map_metadata", cmd)
        fc = cmd[cmd.index("-filter_complex") + 1]
        self.assertIn("crop=607:1080:x='between(t,0.0,20.0)*420'", fc)
        self.assertIn("scale=1080:1920", fc)
        self.assertIn("drawbox=x=0:y=120:w=1080", fc)
        self.assertIn("x=(w-text_w)/2:y=", fc)
        self.assertIn("ass='", fc)
        self.assertIn("drawtext=", fc)
        self.assertIn("color=c=0xccff00@0.9:s=1080x8", fc)
        af = cmd[cmd.index("-af") + 1]
        self.assertIn("equalizer=", af)


if __name__ == "__main__":
    unittest.main()
