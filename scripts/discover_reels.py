#!/usr/bin/env python3
"""Discover unseen Facebook Reels newer than a timestamp watermark."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import subprocess
import sys

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from cleanup_videos import youtube_uploaded_reel_ids
from common import MediaError, load_manifest, safe_data_path
from daily_watermark import TAIPEI, format_taipei_iso, max_iso_timestamp, parse_since_timestamp
import reel_pipeline

ROOT = SCRIPT_DIR.parent
DEFAULT_YT_DLP = reel_pipeline.DEFAULT_YT_DLP
DEFAULT_COOKIES_BROWSER = reel_pipeline.DEFAULT_COOKIES_BROWSER


class ReelDiscoveryError(ValueError):
    """Actionable Reel discovery error."""


def _configured_profile(root: Path) -> Path:
    job_path = Path(root) / "config" / "job.json"
    rel = "data/browser-profile"
    if job_path.is_file():
        cfg = json.loads(job_path.read_text(encoding="utf-8"))
        if isinstance(cfg, dict) and isinstance(cfg.get("browserProfile"), str):
            rel = cfg["browserProfile"]
    sub = rel[5:] if rel.startswith("data/") else rel
    return safe_data_path(root, sub)


def _run_browser_discover_reels(root: Path, max_scrolls: int = 6) -> dict:
    profile = _configured_profile(root)
    collector = Path(root) / "scripts" / "browser-collector.mjs"
    proc = subprocess.run(
        ["node", str(collector), "discover-reels", "--profile", str(profile), "--max-scrolls", str(max_scrolls)],
        cwd=str(root),
        capture_output=True,
        text=True,
        timeout=240,
        check=False,
    )
    if not proc.stdout.strip():
        raise ReelDiscoveryError(proc.stderr.strip() or "瀏覽器掃描 Reels 失敗")
    try:
        return json.loads(proc.stdout.strip().splitlines()[-1])
    except ValueError as error:
        raise ReelDiscoveryError("瀏覽器掃描 Reels 回傳格式無效") from error


def probe_reel_metadata(
    reel_url: str,
    *,
    yt_dlp_path: str = DEFAULT_YT_DLP,
    cookies_browser: str = DEFAULT_COOKIES_BROWSER,
) -> dict:
    """Fetch metadata-only JSON for a Reel using yt-dlp --skip-download."""
    cmd = [
        str(yt_dlp_path),
        "--skip-download",
        "--dump-single-json",
        "--no-warnings",
        "--no-playlist",
    ]
    if cookies_browser:
        cmd.extend(["--cookies-from-browser", str(cookies_browser)])
    cmd.append(reel_url)
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=120, check=False)
    if proc.returncode != 0 or not proc.stdout.strip():
        detail = proc.stderr.strip().splitlines()[-1] if proc.stderr.strip() else f"exit={proc.returncode}"
        raise ReelDiscoveryError(f"無法讀取 Reel 中繼資料（{reel_url}）：{detail}")
    try:
        info = json.loads(proc.stdout.strip().splitlines()[-1])
    except ValueError as error:
        raise ReelDiscoveryError(f"Reel 中繼資料 JSON 解析失敗（{reel_url}）") from error

    ts = info.get("timestamp") or info.get("release_timestamp")
    dt: datetime | None = None
    if isinstance(ts, (int, float)):
        dt = datetime.fromtimestamp(float(ts), tz=timezone.utc).astimezone(TAIPEI)
    elif isinstance(info.get("upload_date"), str) and re.fullmatch(r"\d{8}", info["upload_date"]):
        raw = info["upload_date"]
        dt = datetime(int(raw[:4]), int(raw[4:6]), int(raw[6:8]), 23, 59, 59, tzinfo=TAIPEI)

    return {
        "publishedAt": format_taipei_iso(dt) if dt is not None else None,
        "publishedDate": dt.strftime("%Y/%m/%d") if dt is not None else None,
        "title": info.get("title") if isinstance(info.get("title"), str) else None,
    }


def _manifest_reel_timestamps(root: Path) -> dict[str, str]:
    result: dict[str, str] = {}
    try:
        manifest = load_manifest(root)
    except MediaError:
        return result
    for post in manifest.get("posts", []):
        if not isinstance(post, dict) or post.get("kind") != "video":
            continue
        source_url = post.get("sourceUrl", "")
        match = re.search(r"/reel/([0-9]+)/?", source_url) if isinstance(source_url, str) else None
        if match and isinstance(post.get("publishedAt"), str):
            result[match.group(1)] = post["publishedAt"]
    return result


def discover_new_reels(
    root: Path = ROOT,
    *,
    since_timestamp: str | None = None,
    max_scrolls: int = 6,
    max_probes: int = 15,
    consecutive_older_limit: int = 3,
    exclude_ids: set[str] | None = None,
    discovery_file: Path | None = None,
    yt_dlp_path: str = DEFAULT_YT_DLP,
    cookies_browser: str = DEFAULT_COOKIES_BROWSER,
    browser_discover_fn=None,
    metadata_probe_fn=None,
) -> dict:
    """Discover unseen Reels published strictly after since_timestamp, sorted oldest-to-newest."""
    root = Path(root).resolve()
    since_dt = parse_since_timestamp(since_timestamp)
    uploaded_ids = youtube_uploaded_reel_ids(root / "public" / "index.html")
    excluded = set(uploaded_ids) | set(exclude_ids or set())
    known_ts = _manifest_reel_timestamps(root)

    if discovery_file is not None:
        raw_discovery = json.loads(Path(discovery_file).read_text(encoding="utf-8"))
    elif browser_discover_fn is not None:
        raw_discovery = browser_discover_fn(root, max_scrolls)
    else:
        raw_discovery = _run_browser_discover_reels(root, max_scrolls=max_scrolls)

    if not isinstance(raw_discovery, dict) or raw_discovery.get("state") == "blocked":
        return {
            "state": "blocked",
            "reels": [],
            "checkedCount": 0,
            "skippedOlderCount": 0,
            "skippedUploadedCount": 0,
            "latestPublishedAt": None,
            "reason": raw_discovery.get("reason") if isinstance(raw_discovery, dict) else "browser_unavailable",
            "message": raw_discovery.get("message") if isinstance(raw_discovery, dict) else "瀏覽器掃描 Reels 失敗",
        }

    raw_reels = raw_discovery.get("reels") or []
    probe_fn = metadata_probe_fn or (
        lambda url: probe_reel_metadata(url, yt_dlp_path=yt_dlp_path, cookies_browser=cookies_browser)
    )

    skipped_uploaded = 0
    skipped_older = 0
    checked_count = 0
    consecutive_older = 0
    latest_ts: str | None = None
    found: list[dict] = []

    for item in raw_reels:
        if not isinstance(item, dict):
            continue
        reel_id = str(item.get("reelId") or "").strip()
        source_url = str(item.get("sourceUrl") or "").strip()
        if not reel_id or not source_url:
            continue
        if reel_id in excluded:
            skipped_uploaded += 1
            continue
        if checked_count >= max_probes:
            break
        checked_count += 1

        pub_at = item.get("publishedAt") or known_ts.get(reel_id)
        pub_date = item.get("publishedDate")
        if not pub_at:
            meta = probe_fn(source_url)
            pub_at = meta.get("publishedAt")
            pub_date = meta.get("publishedDate")

        pub_dt = parse_since_timestamp(pub_at) if pub_at else None
        if pub_dt is not None:
            latest_ts = max_iso_timestamp(latest_ts, format_taipei_iso(pub_dt))
        if since_dt is not None and pub_dt is not None and pub_dt <= since_dt:
            skipped_older += 1
            consecutive_older += 1
            if consecutive_older >= consecutive_older_limit:
                break
            continue

        consecutive_older = 0
        found.append({
            "reelId": reel_id,
            "sourceUrl": source_url,
            "publishedAt": format_taipei_iso(pub_dt) if pub_dt is not None else None,
            "publishedDate": pub_date or (pub_dt.strftime("%Y/%m/%d") if pub_dt is not None else None),
        })

    # Oldest first so YouTube playlist position=0 puts the newest Reel on top.
    found.sort(key=lambda r: (r["publishedAt"] or "", r["reelId"]))
    return {
        "state": "complete",
        "reels": found,
        "checkedCount": checked_count,
        "skippedOlderCount": skipped_older,
        "skippedUploadedCount": skipped_uploaded,
        "latestPublishedAt": latest_ts,
        "reason": None,
        "message": f"掃描完成：發現 {len(found)} 支新 Reel（略過已上傳 {skipped_uploaded} 支、較舊 {skipped_older} 支）。",
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="掃描小鹿粉專在指定時間戳之後的新 Facebook Reels")
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--since", help="只回傳發布時間嚴格晚於此時間戳的 Reels（ISO-8601 或 YYYY/MM/DD）")
    parser.add_argument("--max-scrolls", type=int, default=6, help="Reels 頁面捲動次數上限（預設 6）")
    parser.add_argument("--max-probes", type=int, default=15, help="最多查詢中繼資料的未處理 Reel 數量（預設 15）")
    parser.add_argument("--discovery-file", type=Path, help="離線測試用 Reels 發現 JSON")
    parser.add_argument("--yt-dlp", default=DEFAULT_YT_DLP)
    parser.add_argument("--cookies-from-browser", default=DEFAULT_COOKIES_BROWSER)
    args = parser.parse_args(argv)
    try:
        result = discover_new_reels(
            args.root,
            since_timestamp=args.since,
            max_scrolls=args.max_scrolls,
            max_probes=args.max_probes,
            discovery_file=args.discovery_file,
            yt_dlp_path=args.yt_dlp,
            cookies_browser=args.cookies_from_browser,
        )
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if result["state"] != "blocked" else 2
    except (ReelDiscoveryError, MediaError, OSError) as error:
        print(json.dumps({"state": "blocked", "reels": [], "message": str(error)}, ensure_ascii=False))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
