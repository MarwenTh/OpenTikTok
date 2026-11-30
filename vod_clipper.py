"""VOD Clipper: cut heatmap peaks from full streams/podcasts and burn word-by-word captions."""

from __future__ import annotations

import datetime as dt
import json
import os
import re
import subprocess
import tempfile
import textwrap
import uuid
from pathlib import Path
from typing import Any, Callable

from auto_pipeline import DEFAULT_CONFIG_PATH, POST_QUEUE_PATH, load_schedule_config
from clip_service import (
    BASE_DIR,
    SAFE_FILENAME_RE,
    _escape_drawtext,
    build_download_command,
    extract_video_id,
    log_event,
    record_downloaded_video,
    run_logged_subprocess,
    validate_clip_url,
)
from notifier import notify_async
from tiktok_poster import (
    _detect_creator_tags,
    extract_description_and_hashtags,
    load_dotenv_value,
    load_post_queue,
    pick_random_post_time,
    save_post_queue,
)

ASS_HEADER = """[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920
WrapStyle: 2

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,Arial,74,&H00FFFFFF,&H0000FFFF,&H00000000,&H80000000,-1,0,0,0,100,100,0,0,1,5,2,2,60,60,340,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""


def _format_ass_time(seconds: float) -> str:
    """Format seconds as ASS timestamp H:MM:SS.cs."""
    total_cs = max(0, int(round(seconds * 100)))
    cs = total_cs % 100
    total_sec = total_cs // 100
    hrs, rem = divmod(total_sec, 3600)
    mins, secs = divmod(rem, 60)
    return f"{hrs}:{mins:02d}:{secs:02d}.{cs:02d}"


def _escape_ass_text(text: str) -> str:
    """Escape ASS control characters."""
    return text.replace("\\", r"\\").replace("{", r"\{").replace("}", r"\}")


def _escape_ffmpeg_filter_path(path: Path) -> str:
    """Escape a Windows/POSIX file path for ffmpeg's ass='...' filter."""
    return str(path.resolve()).replace("\\", "/").replace(":", r"\:").replace("'", r"\'")


def fetch_vod_subtitles_json3(url: str, temp_dir: Path) -> Path | None:
    """Download English auto/manual YouTube subtitles in json3 format (word-level timings)."""
    valid_url = validate_clip_url(url)
    cmd = [
        "yt-dlp",
        "--skip-download",
        "--write-auto-sub",
        "--write-sub",
        "--sub-lang",
        "en,en-US,en-GB",
        "--sub-format",
        "json3",
        "--no-playlist",
        "--no-warnings",
        "--no-update",
        "-o",
        str(temp_dir / "%(id)s.%(ext)s"),
        valid_url,
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False, timeout=45)
    if proc.returncode != 0:
        log_event("No YouTube json3 subtitles available; continuing without burned captions.")
        return None
    matches = sorted(temp_dir.glob("*.json3"))
    return matches[0] if matches else None


def extract_word_timings_from_json3(
    json3_path: Path,
    start_sec: float,
    end_sec: float,
) -> list[tuple[str, float, float]]:
    """Extract strictly non-overlapping (word, rel_start, rel_end) tuples inside [start_sec, end_sec]."""
    data = json.loads(json3_path.read_text(encoding="utf-8", errors="replace"))
    events = data.get("events") or []
    clip_dur = max(0.1, end_sec - start_sec)

    raw_words: list[tuple[str, float]] = []
    seen_word_keys: set[tuple[str, int]] = set()
    for ev in events:
        t_start_ms = ev.get("tStartMs")
        segs = ev.get("segs")
        if t_start_ms is None or not segs:
            continue
        ev_dur_sec = float(ev.get("dDurationMs") or 0) / 1000.0
        ev_tokens: list[tuple[str, float]] = []
        for seg in segs:
            cleaned = re.sub(r"[\u200b-\u200f\ufeff]+", "", str(seg.get("utf8") or ""))
            word = re.sub(r"\s+", " ", cleaned).strip()
            if not word or word in {"[Music]", "[Applause]"}:
                continue
            word_sec = (float(t_start_ms) + float(seg.get("tOffsetMs") or 0)) / 1000.0
            if start_sec <= word_sec < end_sec:
                for token in word.split():
                    ev_tokens.append((token, round(word_sec - start_sec, 3)))

        if not ev_tokens:
            continue

        # Spread tokens evenly if a manual caption gave multiple words the exact same timestamp.
        if len(ev_tokens) > 1 and len({t for _, t in ev_tokens}) == 1:
            base_t = ev_tokens[0][1]
            span = max(0.25, min(ev_dur_sec or (0.3 * len(ev_tokens)), clip_dur - base_t))
            step = span / len(ev_tokens)
            ev_tokens = [(tok, round(base_t + idx * step, 3)) for idx, (tok, _) in enumerate(ev_tokens)]

        # Deduplicate dual-layer YouTube styled captions (same word & timestamp with different pPenId).
        for tok, rel_t in ev_tokens:
            key = (tok.lower(), int(round(rel_t * 20)))  # 50ms bucket
            if key in seen_word_keys:
                continue
            seen_word_keys.add(key)
            raw_words.append((tok, rel_t))

    raw_words.sort(key=lambda item: item[1])

    timed: list[tuple[str, float, float]] = []
    for idx, (word, w_start) in enumerate(raw_words):
        if timed and w_start < timed[-1][2]:
            w_start = timed[-1][2]
        if w_start >= clip_dur:
            break
        next_start = raw_words[idx + 1][1] if idx + 1 < len(raw_words) else clip_dur
        if next_start <= w_start:
            next_start = min(clip_dur, w_start + 0.15)
        w_end = min(clip_dur, next_start, w_start + 0.85)
        if w_end <= w_start + 0.02:
            continue
        timed.append((word, round(w_start, 3), round(w_end, 3)))
    return timed


def build_word_by_word_ass(
    words: list[tuple[str, float, float]],
    output_ass_path: Path,
    words_per_chunk: int = 3,
) -> Path | None:
    """Generate a styled ASS file with dynamic 3-word chunks locked to a fixed lower-center position."""
    if not words:
        return None

    lines = [ASS_HEADER.rstrip()]
    chunk_size = max(1, min(words_per_chunk, 5))
    for i in range(0, len(words), chunk_size):
        chunk = words[i : i + chunk_size]
        for active_idx, (_, w_start, w_end) in enumerate(chunk):
            rendered_tokens = []
            for j, (tok, _, _) in enumerate(chunk):
                safe = _escape_ass_text(tok.upper())
                if j == active_idx:
                    # Acid lime active-word pop (ASS uses BGR: &H00FFCC& = #ccff00)
                    rendered_tokens.append(r"{\c&H00FFCC&\fscx108\fscy108}" + safe + r"{\c&H00FFFFFF&\fscx100\fscy100}")
                else:
                    rendered_tokens.append(safe)
            # Lock exact screen position so libass never shifts captions up/down.
            text = r"{\an2\pos(540,1540)}" + " ".join(rendered_tokens)
            lines.append(
                f"Dialogue: 0,{_format_ass_time(w_start)},{_format_ass_time(w_end)},Default,,0,0,0,,{text}"
            )

    output_ass_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return output_ass_path


def compute_face_track_crop(video_path: Path) -> tuple[int, int, str] | None:
    """Detect speaker faces across the clip with OpenCV and build a dynamic ffmpeg crop expression."""
    try:
        import cv2
    except ImportError:
        log_event("OpenCV not installed; using center 9:16 crop.")
        return None

    cap = cv2.VideoCapture(str(video_path))
    if not cap.isOpened():
        return None

    try:
        fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
        vw = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
        vh = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
        total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        if vw <= 0 or vh <= 0:
            return None

        crop_w = min(vw, int(vh * 9 / 16)) & ~1
        if crop_w <= 0 or crop_w >= vw - 10:
            # Video is already vertical 9:16.
            return None

        cascade_cls = getattr(cv2, "CascadeClassifier", None)
        if cascade_cls is None or not hasattr(cv2, "data"):
            log_event("Face tracking skipped: installed OpenCV build lacks CascadeClassifier (using center 9:16 crop).")
            return None
        cascade_path = str(Path(cv2.data.haarcascades) / "haarcascade_frontalface_default.xml")
        detector = cascade_cls(cascade_path)
        if detector.empty():
            return None

        step = max(1, int(round(fps)))  # Sample 1 burst per second
        burst_gap = max(2, int(round(fps * 0.12)))  # ~120ms between burst frames to measure lip motion
        segments: list[tuple[float, float, int]] = []
        last_x = (vw - crop_w) // 2
        prev_cx = vw / 2.0
        detected_count = 0

        for frame_idx in range(0, max(1, total_frames), step):
            cap.set(cv2.CAP_PROP_POS_FRAMES, frame_idx)
            ok0, f0 = cap.read()
            if not ok0 or f0 is None:
                break
            g0 = cv2.cvtColor(f0, cv2.COLOR_BGR2GRAY)
            faces = detector.detectMultiScale(g0, scaleFactor=1.15, minNeighbors=5, minSize=(42, 42))
            if len(faces) > 0:
                chosen = faces[0]
                if len(faces) > 1:
                    # Read 2 quick follow-up frames to measure mouth/jaw motion and lock onto who is talking.
                    burst = [g0]
                    for offset in (burst_gap, burst_gap * 2):
                        if frame_idx + offset < total_frames:
                            cap.set(cv2.CAP_PROP_POS_FRAMES, frame_idx + offset)
                            ok_b, fb = cap.read()
                            if ok_b and fb is not None:
                                burst.append(cv2.cvtColor(fb, cv2.COLOR_BGR2GRAY))

                    max_area = max(int(b[2]) * int(b[3]) for b in faces) or 1
                    global_diff = 0.0
                    if len(burst) >= 2:
                        global_diff = float(cv2.absdiff(burst[0], burst[-1]).mean())

                    best_score = -1.0
                    for box in faces:
                        fx, fy, fw, fh = (int(v) for v in box)
                        mx1 = max(0, fx + int(fw * 0.18))
                        mx2 = min(vw, fx + int(fw * 0.82))
                        my1 = max(0, fy + int(fh * 0.52))
                        my2 = min(vh, fy + fh)
                        mouth_motion = 0.0
                        if len(burst) >= 2 and mx2 > mx1 and my2 > my1:
                            diffs = [
                                float(cv2.absdiff(burst[k][my1:my2, mx1:mx2], burst[k + 1][my1:my2, mx1:mx2]).mean())
                                for k in range(len(burst) - 1)
                            ]
                            mouth_motion = max(0.0, (sum(diffs) / len(diffs)) - global_diff * 0.65)
                        area_ratio = (fw * fh) / max_area
                        cx_cand = fx + fw / 2.0
                        sticky_bonus = 1.25 if abs(cx_cand - prev_cx) < crop_w * 0.35 else 1.0
                        # Prioritize active lip/jaw movement over raw face size in group shots.
                        score = (mouth_motion * 3.0 + area_ratio * 1.2) * sticky_bonus
                        if score > best_score:
                            best_score = score
                            chosen = box

                fx, _fy, fw, _fh = (int(v) for v in chosen)
                cx = fx + fw / 2.0
                prev_cx = cx
                target_x = max(0, min(vw - crop_w, int(cx - crop_w / 2.0)))
                # Smooth camera pan with hysteresis so face tracking glides instead of jittering.
                delta = abs(target_x - last_x)
                if delta > crop_w * 0.35:
                    last_x = target_x
                elif delta > 24:
                    last_x = int(last_x * 0.72 + target_x * 0.28)
                detected_count += 1

            t_start = round(frame_idx / fps, 2)
            t_end = round((frame_idx + step) / fps, 2)
            if segments and abs(segments[-1][2] - last_x) < 28:
                prev_s, _prev_e, prev_x = segments[-1]
                segments[-1] = (prev_s, t_end, prev_x)
            else:
                segments.append((t_start, t_end, last_x))

        if detected_count == 0 or not segments:
            return None

        log_event(f"Face tracking locked on {detected_count} sample(s) across {len(segments)} camera zone(s).")
        if len(segments) == 1:
            return crop_w, vh, str(segments[0][2])

        # Cap expression complexity to 20 zones for ffmpeg filtergraph speed.
        zones = segments[:20]
        expr_parts = [f"between(t,{s},{e})*{x}" for s, e, x in zones]
        fallback_x = zones[-1][2]
        expr = f"if(lt(t,{zones[-1][1]}),{'+'.join(expr_parts)},{fallback_x})"
        return crop_w, vh, expr
    finally:
        cap.release()


def build_vod_clip_command(
    input_path: Path,
    output_path: Path,
    ass_path: Path | None = None,
    crop_9x16: bool = True,
    hook_text: str = "",
    duration_sec: float = 45.0,
    face_crop: tuple[int, int, str] | None = None,
) -> list[str]:
    """Build ffmpeg command: face-tracked 9:16 crop + word captions + progress bar + color/audio transforms."""
    vf_parts: list[str] = []
    escaped_hook = _escape_drawtext(hook_text)
    if crop_9x16:
        if face_crop is not None:
            cw, ch, x_expr = face_crop
            vf_parts.append(f"crop={cw}:{ch}:x='{x_expr}':y=0,scale=1080:1920:flags=fast_bilinear")
        else:
            vf_parts.append(r"crop=min(iw\,ih*9/16):ih,scale=1080:1920:flags=fast_bilinear")
    else:
        vf_parts.append("scale=1080:1920:force_original_aspect_ratio=decrease,pad=1080:1920:(ow-iw)/2:(oh-ih)/2:black")

    vf_parts.append("eq=contrast=1.04:saturation=1.08:brightness=0.01")
    vf_parts.append("setpts=PTS/1.03")

    if ass_path is not None:
        vf_parts.append(f"ass='{_escape_ffmpeg_filter_path(ass_path)}'")

    if escaped_hook:
        font_opt = ""
        for font_candidate in ("C:/Windows/Fonts/arial.ttf", "C:/Windows/Fonts/arialbd.ttf"):
            if Path(font_candidate).is_file():
                font_opt = f"fontfile='{font_candidate.replace(':', r'\:')}':"
                break
        # Full-width dark translucent top band over full-screen 9:16 video with clean 2-line white hook.
        wrapped = textwrap.wrap(escaped_hook, width=36)[:2]
        band_h = 115 if len(wrapped) == 1 else 168
        band_y = 120
        vf_parts.append(f"drawbox=x=0:y={band_y}:w=1080:h={band_h}:color=black@0.58:t=fill")
        start_y = band_y + (36 if len(wrapped) == 1 else 28)
        for line_idx, hook_line in enumerate(wrapped):
            y_pos = start_y + line_idx * 58
            vf_parts.append(
                f"drawtext={font_opt}expansion=none:text='{hook_line}':fontcolor=white:fontsize=44:"
                f"shadowx=1:shadowy=2:shadowcolor=black@0.8:x=(w-text_w)/2:y={y_pos}"
            )

    eff_dur = max(3.0, round(float(duration_sec or 45.0) / 1.03, 2))
    filter_complex = (
        f"[0:v]{','.join(vf_parts)}[base];"
        "color=c=0xccff00@0.9:s=1080x8[bar];"
        f"[base][bar]overlay=x='-W+min(W,W*t/{eff_dur})':y=H-8:shortest=1[v]"
    )

    return [
        "ffmpeg",
        "-y",
        "-i",
        str(input_path),
        "-map_metadata",
        "-1",
        "-filter_complex",
        filter_complex,
        "-map",
        "[v]",
        "-map",
        "0:a?",
        "-af",
        "asetrate=44100*1.02,aresample=44100,atempo=1.01,equalizer=f=300:width_type=h:width=200:g=2,equalizer=f=3000:width_type=h:width=1000:g=-2",
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-r",
        "30",
        "-crf",
        "22",
        "-c:a",
        "aac",
        "-b:a",
        "192k",
        "-movflags",
        "+faststart",
        str(output_path),
    ]


_HOOK_STOPWORDS = {
    "about", "after", "again", "around", "because", "before", "being", "between",
    "could", "drive", "every", "first", "going", "gonna", "great", "never", "other",
    "really", "right", "should", "since", "still", "their", "there", "these", "thing",
    "think", "those", "through", "today", "under", "video", "watch", "where", "which",
    "while", "would", "youre", "theyre", "thats", "cant", "dont", "wont", "didnt",
}
_PUNCHY_WORDS_RE = re.compile(
    r"\b(?:crazy|insane|police|crash(?:ed)?|million|billion|thousand|secret|wait|impossible|broke|won|lost|banned|caught|wild|actually)\b",
    re.IGNORECASE,
)


_FILLER_LEAD_RE = re.compile(
    r"^(?:(?:oh+|ah+|uh+|um+|ye+a+h+|yo+|bro+|well|okay|ok|like|so|and|but|wait|aheh|hah+)[,!.\s…\-–—]+)+",
    re.IGNORECASE,
)


def _clean_hook_candidate(text: str) -> str:
    """Strip leading spoken filler/laughter and return a clean complete sentence (or empty if noisy)."""
    cleaned = re.sub(r"\s+", " ", text).strip(" -–—\"'…")
    cleaned = _FILLER_LEAD_RE.sub("", cleaned).strip(" ,;:-–—\"'…")
    if not cleaned:
        return ""
    # Skip stuttered laughter or ultra-short fragments.
    if re.search(r"\b(?:aheh|hah+|uh+|um+)\b", cleaned, re.IGNORECASE):
        return ""
    if len(cleaned.split()) < 4 or len(cleaned) > 64:
        return ""
    return cleaned[0].upper() + cleaned[1:]


def _group_words_into_sentences(
    words: list[tuple[str, float, float]],
) -> list[tuple[str, float, float, int]]:
    """Group timed words into natural sentences using punctuation or >=1.1s pauses."""
    sentences: list[tuple[str, float, float, int]] = []
    buf: list[tuple[str, float, float]] = []

    def _flush() -> None:
        if not buf:
            return
        text = " ".join(w[0] for w in buf).strip()
        if text:
            sentences.append((text, buf[0][1], buf[-1][2], len(buf)))
        buf.clear()

    for w in words:
        if buf and (w[1] - buf[-1][2]) >= 1.1:
            _flush()
        buf.append(w)
        if re.search(r"[.!?][\"'\)]*$", w[0]) or len(buf) >= 18:
            _flush()
    _flush()
    return sentences


def rank_viral_moments_from_transcript(
    json3_path: Path,
    duration: float,
    clip_seconds: int = 45,
    top_k: int = 0,
    heatmap: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Score candidate 30-60s windows using hook strength, pacing, payoff, and optional heatmap."""
    total_dur = max(1.0, float(duration or 0))
    all_words = extract_word_timings_from_json3(json3_path, 0.0, total_dur)
    sentences = _group_words_into_sentences(all_words)
    if len(sentences) < 3:
        return []

    target_dur = max(20, min(int(clip_seconds), 90))
    candidates: list[dict[str, Any]] = []

    def _heatmap_score(s: float, e: float) -> float:
        if not heatmap:
            return 0.0
        vals = [
            float(pt.get("value") or 0.0)
            for pt in heatmap
            if float(pt.get("end_time") or 0) >= s and float(pt.get("start_time") or 0) <= e
        ]
        return max(vals) if vals else 0.0

    # Slide sentence-aligned windows across the VOD (step by 2 sentences for speed on long streams).
    step = 1 if len(sentences) <= 250 else 2
    for idx in range(0, len(sentences), step):
        win_start = sentences[idx][1]
        if win_start + 15 > total_dur:
            break
        # Fill up to target_dur, then allow up to +12s grace to finish a hot payoff/story without cutting mid-heat.
        end_idx = idx
        while end_idx + 1 < len(sentences) and (sentences[end_idx + 1][2] - win_start) <= target_dur:
            end_idx += 1
        max_grace_end = win_start + target_dur + 12.0
        while end_idx + 1 < len(sentences):
            nxt_text, nxt_start, nxt_end, _ = sentences[end_idx + 1]
            if nxt_end > max_grace_end:
                break
            gap = nxt_start - sentences[end_idx][2]
            still_hot = (
                gap < 0.9
                or "!" in nxt_text
                or "?" in nxt_text
                or bool(_PUNCHY_WORDS_RE.search(nxt_text))
                or _heatmap_score(nxt_start, nxt_end) >= 0.65
            )
            if not still_hot:
                break
            end_idx += 1
            # Stop right after a clear payoff/reaction once we're past target_dur.
            if (nxt_end - win_start) >= target_dur + 4.0 and ("!" in nxt_text or "?" in nxt_text):
                break
        win_end = min(total_dur, sentences[end_idx][2] + 0.6)
        span = win_end - win_start
        if span < max(15.0, target_dur * 0.5):
            continue

        win_sents = sentences[idx : end_idx + 1]
        win_text = " ".join(s[0] for s in win_sents)
        word_count = sum(s[3] for s in win_sents)
        wps = word_count / max(1.0, span)

        # Signal 1: Opening hook (first 2 sentences / ~5s)
        open_text = " ".join(s[0] for s in win_sents[:2])
        hook_pts = 0.0
        if "?" in open_text or "!" in open_text:
            hook_pts += 22.0
        if re.search(r"[\$%]|\b\d+\b", open_text):
            hook_pts += 14.0
        if _PUNCHY_WORDS_RE.search(open_text):
            hook_pts += 16.0
        if re.search(r"\b[A-Z]{3,}\b", open_text):
            hook_pts += 10.0

        # Signal 2: Payoff / climax (last 2 sentences)
        close_text = " ".join(s[0] for s in win_sents[-2:])
        payoff_pts = 0.0
        if "!" in close_text or "?" in close_text:
            payoff_pts += 14.0
        if _PUNCHY_WORDS_RE.search(close_text):
            payoff_pts += 12.0

        # Signal 3: Pacing & emotional density
        exclam_density = (win_text.count("!") + win_text.count("?")) / max(1.0, len(win_sents))
        pace_pts = min(24.0, wps * 6.5) + min(18.0, exclam_density * 22.0)

        # Signal 4: YouTube heatmap replay peak (when present)
        hm_val = _heatmap_score(win_start, win_end)
        hm_pts = hm_val * 30.0

        raw_score = hook_pts + payoff_pts + pace_pts + hm_pts
        norm_score = max(15, min(99, int(round(raw_score))))

        signals: list[str] = []
        if hm_val >= 0.65:
            signals.append("HEATMAP")
        if hook_pts >= 22:
            signals.append("STRONG HOOK")
        if wps >= 2.8 or exclam_density >= 0.45:
            signals.append("HIGH ENERGY")
        if payoff_pts >= 14:
            signals.append("PAYOFF")
        if not signals:
            signals.append("STORY ARC")

        # Pick the cleanest complete hook sentence (never leading filler or mid-sentence truncation).
        best_hook = ""
        for s_txt, _, _, _ in win_sents:
            cand_hook = _clean_hook_candidate(s_txt)
            if not cand_hook:
                continue
            if "?" in cand_hook or "!" in cand_hook or _PUNCHY_WORDS_RE.search(cand_hook):
                best_hook = cand_hook
                break
            if not best_hook:
                best_hook = cand_hook

        s_i, e_i = int(round(win_start)), int(round(win_end))
        s_lbl = f"{s_i // 60:02d}:{s_i % 60:02d}"
        e_lbl = f"{e_i // 60:02d}:{e_i % 60:02d}"
        candidates.append(
            {
                "start": s_i,
                "end": e_i,
                "start_label": s_lbl,
                "end_label": e_lbl,
                "label": f"{s_lbl} - {e_lbl}",
                "score": norm_score,
                "source": "transcript+heatmap" if hm_val > 0 else "transcript",
                "hook": best_hook,
                "signals": signals,
            }
        )

    candidates.sort(key=lambda c: c["score"], reverse=True)
    selected: list[dict[str, Any]] = []
    max_items = len(candidates) if top_k <= 0 else top_k
    for cand in candidates:
        if any(not (cand["end"] <= prev["start"] or cand["start"] >= prev["end"]) for prev in selected):
            continue
        selected.append(cand)
        if len(selected) >= max_items:
            break
    return selected


def generate_clip_metadata_from_transcript(
    words: list[tuple[str, float, float]],
    vod_title: str = "",
    channel: str = "",
    manual_hook: str = "",
) -> tuple[str, str, list[str]]:
    """Derive a unique on-screen hook, TikTok caption, and topic/creator hashtags from clip speech."""
    transcript = re.sub(r"\s+", " ", " ".join(w[0] for w in words)).strip()
    best_quote = ""
    if transcript:
        # Split on sentence punctuation; fall back to 9-word chunks for unpunctuated auto-captions.
        raw_sents = [s.strip(" -–—\"'") for s in re.split(r"(?<=[.!?])\s+", transcript) if s.strip()]
        if len(raw_sents) == 1 and len(raw_sents[0].split()) > 16:
            toks = raw_sents[0].split()
            raw_sents = [" ".join(toks[i : i + 9]) for i in range(0, len(toks), 9)]

        best_score = -1
        for sent in raw_sents:
            cleaned_sent = _clean_hook_candidate(sent)
            if not cleaned_sent:
                continue
            wc = len(cleaned_sent.split())
            score = 0
            if "?" in cleaned_sent or "!" in cleaned_sent:
                score += 4
            if re.search(r"[\$%]|\b\d+\b", cleaned_sent):
                score += 3
            if _PUNCHY_WORDS_RE.search(cleaned_sent):
                score += 2
            if 5 <= wc <= 11:
                score += 2
            if score > best_score:
                best_score = score
                best_quote = cleaned_sent

    clean_hook = manual_hook.strip()

    if manual_hook.strip():
        description = manual_hook.strip()[:120]
    elif best_quote:
        description = f'"{best_quote}"'
        if channel and channel.lower() != "unknown" and len(description) + len(channel) + 4 <= 135:
            description = f"{description} — {channel}"
    else:
        description, _ = extract_description_and_hashtags({"title": vod_title, "description": vod_title, "channel": channel})

    hashtags: list[str] = []
    seen: set[str] = set()

    def _add_tag(tag: str) -> None:
        low = tag.lower()
        if low not in seen and len(hashtags) < 6:
            seen.add(low)
            hashtags.append(low)

    for ctag in _detect_creator_tags(f"{vod_title} {best_quote}", channel):
        _add_tag(ctag)

    # Add up to 2 topical hashtags from the VOD title and spoken hook.
    topic_added = 0
    for token in re.findall(r"[A-Za-z]{5,}", f"{vod_title} {best_quote}"):
        low = token.lower()
        if low in _HOOK_STOPWORDS or f"#{low}" in seen:
            continue
        _add_tag(f"#{low}")
        topic_added += 1
        if topic_added >= 2:
            break

    for base_tag in ("#fyp", "#viral", "#clips", "#shorts"):
        _add_tag(base_tag)

    return clean_hook, description, hashtags


GEMINI_MODEL = "gemini-3.1-flash-lite"
GEMINI_ENDPOINT = f"https://generativelanguage.googleapis.com/v1beta/models/{GEMINI_MODEL}:generateContent"

GEMINI_HOOK_SYSTEM_PROMPT = """You are a short-form video editor who writes hooks for TikTok clips of streamers and YouTubers. You will receive the timestamped subtitles of one clip. Write an on-screen headline and a title for it.

GOAL
The headline must make a stranger stop scrolling and watch to the end. It does this by creating curiosity about something the clip actually delivers.

HEADLINE RULES
- Maximum 8 words, ideally 4 to 6. It is shown on screen in large text.
- Open a curiosity gap: hint at the outcome without giving away the payoff. Never reveal the punchline.
- Use one of these angles, whichever fits the clip best:
  1. Stakes or tension: "He bet everything on one spin"
  2. Surprise: "Nobody expected chat to do this"
  3. Question: "Why did he stop mid-game?"
  4. Reaction setup: "Watch his face at the end"
  5. Specific number or detail: "$10,000 gone in 8 seconds"
- Use concrete, specific words (names, amounts, actions). Avoid vague words like "crazy", "insane" and "unbelievable" unless nothing else fits.
- Present tense, active voice, plain language. No hashtags in the headline. Plain ASCII only (no emojis, since ffmpeg drawtext strips emojis).
- It must be 100% truthful to the subtitles. Never promise something the clip doesn't show.

TITLE RULES (the TikTok post caption)
- 60 to 90 characters. Add context the headline leaves out (who, what game or event) and end with a question or a line that invites comments.
- Include the creator's name only if it appears in the subtitles.
- Then add 3 to 5 relevant hashtags in the hashtags array, mixing broad ones (#fyp) with specific ones (the streamer or game).

PROCESS
1. Find the single most surprising or emotional moment in the subtitles and when it happens.
2. Write 5 headline candidates using different angles.
3. Pick the one that creates the strongest curiosity while staying truthful.

OUTPUT
Return only valid JSON, no extra text:
{
  "headline": "...",
  "title": "...",
  "hashtags": ["#...", "#..."],
  "payoff_second_estimate": 0,
  "alternatives": ["...", "..."]
}"""


def _format_timestamped_subtitles(words: list[tuple[str, float, float]]) -> str:
    """Format timed words into compact [ss.s] subtitle lines so the LLM can locate the payoff."""
    if not words:
        return ""
    lines: list[str] = []
    buf: list[str] = []
    line_start = words[0][1]
    for tok, w_start, _ in words:
        if buf and (w_start - line_start >= 2.5 or len(buf) >= 10):
            lines.append(f"[{line_start:04.1f}s] {' '.join(buf)}")
            buf = [tok]
            line_start = w_start
        else:
            buf.append(tok)
    if buf:
        lines.append(f"[{line_start:04.1f}s] {' '.join(buf)}")
    return "\n".join(lines)[:2400]


def rewrite_clip_metadata_with_gemini(
    words: list[tuple[str, float, float]],
    vod_title: str = "",
    channel: str = "",
    manual_hook: str = "",
    base_dir: Path = BASE_DIR,
) -> tuple[str, str, list[str]]:
    """Use Gemini (via curl.exe -4) with timestamped subtitles to write headline, title, and hashtags."""
    fallback = generate_clip_metadata_from_transcript(words, vod_title=vod_title, channel=channel, manual_hook=manual_hook)
    api_key = os.environ.get("GEMINI_API_KEY", "").strip() or load_dotenv_value(
        base_dir / ".env", ("GEMINI_API_KEY", "GOOGLE_AI_API_KEY")
    )
    timed_subs = _format_timestamped_subtitles(words)
    if not api_key or not timed_subs:
        return fallback

    user_msg = (
        f"Source video title: {vod_title or 'Untitled'}\n"
        f"Channel: {channel or 'Unknown'}\n\n"
        f"Timestamped subtitles:\n{timed_subs}"
    )
    payload = {
        "systemInstruction": {"parts": [{"text": GEMINI_HOOK_SYSTEM_PROMPT}]},
        "contents": [{"role": "user", "parts": [{"text": user_msg}]}],
        "generationConfig": {"temperature": 0.8, "responseMimeType": "application/json"},
    }
    try:
        proc = subprocess.run(
            [
                "curl.exe",
                "-4",
                "-sS",
                "--max-time",
                "18",
                "-X",
                "POST",
                GEMINI_ENDPOINT,
                "-H",
                "Content-Type: application/json",
                "-H",
                f"x-goog-api-key: {api_key}",
                "-d",
                json.dumps(payload),
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
            timeout=22,
        )
        if proc.returncode != 0 or not proc.stdout.strip():
            log_event(f"Gemini rewrite skipped (curl exit {proc.returncode}); using local metadata.")
            return fallback

        raw = json.loads(proc.stdout)
        text = (
            raw.get("candidates", [{}])[0]
            .get("content", {})
            .get("parts", [{}])[0]
            .get("text", "")
            .strip()
        )
        if not text:
            err_msg = (raw.get("error") or {}).get("message") or "empty response"
            log_event(f"Gemini rewrite skipped ({err_msg[:120]}); using local metadata.")
            return fallback

        parsed = json.loads(text)
        ai_hook = re.sub(r"[\"'`]+", "", str(parsed.get("headline") or parsed.get("hook") or "")).strip()
        ai_hook = re.sub(r"[^\x20-\x7E]", "", ai_hook).strip()[:72]
        ai_caption = str(parsed.get("title") or parsed.get("caption") or "").strip()[:140]
        raw_tags = parsed.get("hashtags") if isinstance(parsed.get("hashtags"), list) else []
        ai_tags: list[str] = []
        for t in raw_tags:
            clean = re.sub(r"[^A-Za-z0-9_#]", "", str(t).strip()).lower()
            if not clean:
                continue
            if not clean.startswith("#"):
                clean = f"#{clean}"
            if clean not in ai_tags and len(ai_tags) < 5:
                ai_tags.append(clean)

        final_hook = manual_hook.strip() or ai_hook or fallback[0]
        # Use the catchier AI headline as the TikTok posting title as well.
        final_caption = final_hook or ai_caption or fallback[1]
        final_tags = ai_tags if len(ai_tags) >= 3 else fallback[2]
        payoff = parsed.get("payoff_second_estimate")
        alts = parsed.get("alternatives") if isinstance(parsed.get("alternatives"), list) else []
        log_event(
            f"Gemini AI headline={final_hook!r} (payoff~{payoff}s) | title={final_caption!r}"
            + (f" | alts={alts[:2]}" if alts else "")
        )
        return final_hook, final_caption, final_tags
    except Exception as exc:  # noqa: BLE001
        log_event(f"Gemini rewrite fallback ({exc}); using local metadata.")
        return fallback


def cut_vod_moment(
    url: str,
    start_sec: float,
    end_sec: float,
    downloads_dir: Path,
    title: str = "",
    channel: str = "",
    burn_captions: bool = True,
    crop_9x16: bool = True,
    hook_text: str = "",
    burn_headline: bool = True,
    schedule_after: bool = True,
    config_path: Path = DEFAULT_CONFIG_PATH,
    queue_path: Path = POST_QUEUE_PATH,
    progress_cb: Callable[[str, int, str], None] | None = None,
) -> dict[str, Any]:
    """Cut a heatmap moment from a full VOD/stream, burn captions, and optionally schedule it."""
    valid_url = validate_clip_url(url)
    if end_sec <= start_sec or start_sec < 0:
        raise ValueError("end_sec must be greater than start_sec (>= 0).")

    def _report(stage: str, pct: int, detail: str) -> None:
        if progress_cb is not None:
            try:
                progress_cb(stage, pct, detail)
            except Exception:  # noqa: BLE001
                pass

    downloads_dir.mkdir(parents=True, exist_ok=True)
    vid = extract_video_id(valid_url)
    clip_tag = f"{vid}_{int(start_sec)}s_{uuid.uuid4().hex[:5]}"
    safe_title = SAFE_FILENAME_RE.sub("_", (title or "vod_clip")[:45]).strip("_") or "vod_clip"
    final_name = f"{clip_tag}_{safe_title}_vod.mp4"
    final_path = downloads_dir / final_name

    with tempfile.TemporaryDirectory() as tmp:
        tmp_dir = Path(tmp)
        raw_template = str(tmp_dir / f"{clip_tag}.%(ext)s")
        _report("downloading", 15, f"Downloading {int(start_sec)}s–{int(end_sec)}s...")
        log_event(f"VOD Clipper: downloading {int(start_sec)}s-{int(end_sec)}s from {valid_url}...")
        dl_cmd = build_download_command(valid_url, raw_template, start_sec=start_sec, end_sec=end_sec)
        if run_logged_subprocess(dl_cmd, timeout=900) != 0:
            raise RuntimeError("yt-dlp failed to download the VOD segment.")

        matches = sorted(tmp_dir.glob(f"{clip_tag}*.mp4"))
        if not matches:
            raise RuntimeError("VOD segment MP4 was not found after download.")
        raw_mp4 = matches[0]

        ass_path: Path | None = None
        words: list[tuple[str, float, float]] = []
        if burn_captions:
            _report("captions", 45, "Extracting word-level captions...")
            log_event("VOD Clipper: extracting word-level captions from YouTube...")
            json3 = fetch_vod_subtitles_json3(valid_url, tmp_dir)
            if json3:
                words = extract_word_timings_from_json3(json3, start_sec, end_sec)
                ass_path = build_word_by_word_ass(words, tmp_dir / "captions.ass")
                log_event(
                    f"VOD Clipper: generated {len(words)} timed caption word(s)."
                    if ass_path
                    else "VOD Clipper: no spoken words found in this segment."
                )

        _report("ai_title", 60, "Writing AI headline & hashtags...")
        auto_hook, desc, hashtags = rewrite_clip_metadata_with_gemini(
            words,
            vod_title=title or safe_title.replace("_", " "),
            channel=channel,
            manual_hook=hook_text,
        )
        on_screen_headline = auto_hook if burn_headline else ""
        log_event(
            f"VOD Clipper: burn_headline={burn_headline} headline={on_screen_headline!r} | "
            f"title -> {desc} {' '.join(hashtags)}"
        )

        _report("face_tracking", 72, "Tracking active speaker...")
        face_crop = compute_face_track_crop(raw_mp4) if crop_9x16 else None
        _report("rendering", 85, f"Rendering 9:16 clip '{final_name}'...")
        log_event(f"VOD Clipper: rendering face-tracked 9:16 clip '{final_name}'...")
        ff_cmd = build_vod_clip_command(
            raw_mp4,
            final_path,
            ass_path=ass_path,
            crop_9x16=crop_9x16,
            hook_text=on_screen_headline,
            duration_sec=end_sec - start_sec,
            face_crop=face_crop,
        )
        if run_logged_subprocess(ff_cmd, timeout=300) != 0 or not final_path.is_file():
            raise RuntimeError("ffmpeg failed to render the VOD clip.")
        _report("done", 100, desc or final_name)

    record_downloaded_video(
        downloads_dir / "downloaded_history.json",
        clip_tag,
        f"{valid_url}#t={int(start_sec)}",
        final_name,
    )

    scheduled_at = None
    if schedule_after:
        cfg = load_schedule_config(config_path)
        windows = cfg.get("post_windows") or ["16:45-18:45"]
        post_dt = pick_random_post_time(windows)
        scheduled_at = post_dt.isoformat(timespec="minutes")
        queue = load_post_queue(queue_path)
        queue.insert(
            0,
            {
                "clip_id": clip_tag,
                "source_url": f"{valid_url}&t={int(start_sec)}s" if "?" in valid_url else f"{valid_url}?t={int(start_sec)}s",
                "channel": channel or "VOD Clip",
                "view_count": 0,
                "filename": final_name,
                "edited_filename": final_name,
                "description": desc,
                "hashtags": hashtags,
                "added_date": dt.date.today().isoformat(),
                "scheduled_at": scheduled_at,
                "status": "scheduled",
            },
        )
        save_post_queue(queue_path, queue)
        log_event(f"VOD Clipper: scheduled '{final_name}' for {scheduled_at}!")
        notify_async(f"🎬 VOD Clip Ready & Scheduled\n{desc}\nPost time: {scheduled_at}\n{' '.join(hashtags)}")
    else:
        log_event(f"VOD Clipper: saved '{final_name}' to Local Vault.")

    return {
        "clip_id": clip_tag,
        "filename": final_name,
        "captioned": ass_path is not None,
        "scheduled_at": scheduled_at,
        "description": desc,
        "hashtags": hashtags,
    }
