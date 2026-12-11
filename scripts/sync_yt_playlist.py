#!/usr/bin/env python3
"""Sync a YouTube playlist's metadata into public/yt-playlist.json using yt-dlp."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_PLAYLIST_ID = "PL-rQ1_GOqwTjmJpV6Gx5m54SxQrY8t-9V"
DEFAULT_OUTPUT = ROOT / "public" / "yt-playlist.json"
DEFAULT_YT_DLP = ROOT / ".venv" / "bin" / "yt-dlp"


def fetch_playlist(playlist_id: str, yt_dlp_bin: Path | str = DEFAULT_YT_DLP) -> dict:
    """Fetch flat playlist JSON via yt-dlp and normalize to compact items."""
    url = f"https://www.youtube.com/playlist?list={playlist_id}"
    cmd = [
        str(yt_dlp_bin),
        "--no-warnings",
        "--flat-playlist",
        "--dump-single-json",
        url,
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.strip() or f"yt-dlp exited with {proc.returncode}")

    raw = json.loads(proc.stdout)
    items = []
    for entry in raw.get("entries") or []:
        video_id = (entry.get("id") or "").strip()
        if not video_id:
            continue
        duration = entry.get("duration")
        items.append({
            "id": video_id,
            "title": (entry.get("title") or video_id).strip(),
            "duration": int(round(duration)) if isinstance(duration, (int, float)) else None,
        })

    return {
        "id": playlist_id,
        "title": (raw.get("title") or "YouTube 播放清單").strip(),
        "count": len(items),
        "updatedAt": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "items": items,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Sync YouTube playlist items to public/yt-playlist.json")
    parser.add_argument("--playlist-id", default=DEFAULT_PLAYLIST_ID)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--yt-dlp", type=Path, default=DEFAULT_YT_DLP)
    args = parser.parse_args(argv)

    yt_dlp_bin = args.yt_dlp if args.yt_dlp.exists() else "yt-dlp"
    data = fetch_playlist(args.playlist_id, yt_dlp_bin)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"Synced {data['count']} videos from {data['title']} -> {args.output}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
