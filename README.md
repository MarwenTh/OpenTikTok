# OpenTikTok — Automated Viral Shorts Downloader & TikTok Scheduler

Automatically searches YouTube Shorts (channels like `@ShxtsnGigsReacts` & streamer keywords like `ishowspeed`, `kaicenat`), downloads the top viral clips, extracts their description and `#hashtags`, and schedules them at random times from `schedule_config.json` (ready for `TIKTOK_ACCESS_TOKEN` in `.env`).

## Configuration
Edit `schedule_config.json` anytime:
- `sources`: YouTube channel URLs or search keywords
- `max_duration_seconds`: Max Short length (default `90`)
- `clips_per_run`: Number of new clips to download per run
- `vertical_crop`: Set `true` to crop landscape clips to 9:16 (`1080x1920`)
- `post_windows`: List of `HH:MM-HH:MM` windows for random TikTok posting times

Add your TikTok token to `.env` when ready:
```env
TIKTOK_ACCESS_TOKEN=your_token_here
```

## Run
- **Web UI**: `python server.py` -> `http://127.0.0.1:8080`
- **One-shot Auto Pipeline**: `python auto_pipeline.py`
- **Continuous Daemon**: `python auto_pipeline.py --daemon`

## Test
```bash
python -m unittest discover -s tests -v
```
