#!/usr/bin/env python3
"""Clean up local downloaded, imported, and clipped MP4 files to save disk space."""
import argparse
import json
from pathlib import Path
import re
import shutil
import sys

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from common import MediaError, load_manifest, safe_data_path

ROOT = SCRIPT_DIR.parent


def youtube_uploaded_reel_ids(index_path):
    index_path = Path(index_path)
    if not index_path.is_file():
        return set()
    html_text = index_path.read_text(encoding="utf-8")
    uploaded = set()
    for match in re.finditer(r'<article class="featured-reel-link">([\s\S]*?)</article>', html_text):
        card = match.group(1)
        edit_match = re.search(r'<a\s+class="featured-reel-card-edit"\s+href="([^"]+)"', card)
        fb_match = re.search(r'href="https://www\.facebook\.com/reel/([0-9]+)/?"', card)
        if not edit_match or not fb_match:
            continue
        href = edit_match.group(1)
        if "youtu.be/" in href or "youtube.com/" in href:
            uploaded.add(fb_match.group(1))
    return uploaded


def pending_reel_paths(root):
    """Return (protected_media_paths, protected_clip_dirs) for Reels not yet linked to YouTube."""
    uploaded_ids = youtube_uploaded_reel_ids(root / "public/index.html")
    try:
        manifest = load_manifest(root)
    except MediaError:
        return set(), set()

    protected_media = set()
    protected_clip_dirs = set()
    for post in manifest.get("posts", []):
        if not isinstance(post, dict) or post.get("kind") != "video" or post.get("playback") == "facebook_embed":
            continue
        source_url = post.get("sourceUrl", "")
        reel_match = re.search(r"/reel/([0-9]+)/?", source_url) if isinstance(source_url, str) else None
        if not reel_match:
            continue
        if reel_match.group(1) in uploaded_ids:
            continue
        for asset in post.get("assets", []):
            if isinstance(asset, dict) and asset.get("type") == "video" and isinstance(asset.get("path"), str):
                try:
                    protected_media.add(safe_data_path(root, asset["path"], allowed={"media"}).resolve())
                except MediaError:
                    pass
        for clip in post.get("clips", []):
            if isinstance(clip, dict) and isinstance(clip.get("path"), str):
                try:
                    clip_path = safe_data_path(root, clip["path"], allowed={"clips"}).resolve()
                    protected_clip_dirs.add(clip_path.parent)
                except MediaError:
                    pass
    return protected_media, protected_clip_dirs


def dir_size_bytes(path):
    total = 0
    for item in Path(path).rglob("*"):
        if item.is_file() and not item.is_symlink():
            total += item.stat().st_size
    return total


def format_mb(num_bytes):
    return f"{num_bytes / (1024 * 1024):.1f} MB"


def cleanup_videos(root=ROOT, *, dry_run=False, include_pending=False):
    root = Path(root).resolve()
    protected_media, protected_clip_dirs = (set(), set()) if include_pending else pending_reel_paths(root)

    removed_downloads = []
    removed_media = []
    removed_clip_dirs = []
    skipped_pending = []
    freed_bytes = 0

    # 1. Delete downloaded MP4s under data/downloads/
    downloads_dir = root / "data/downloads"
    if downloads_dir.is_dir():
        for mp4 in sorted(downloads_dir.rglob("*.mp4")):
            if not mp4.is_file() or mp4.is_symlink():
                continue
            size = mp4.stat().st_size
            if not dry_run:
                mp4.unlink()
            removed_downloads.append(str(mp4.relative_to(root)))
            freed_bytes += size

    # 2. Delete imported MP4 originals under data/media/ (never touch photos)
    media_dir = root / "data/media"
    if media_dir.is_dir():
        for mp4 in sorted(media_dir.rglob("*.mp4")):
            if not mp4.is_file() or mp4.is_symlink():
                continue
            if mp4.resolve() in protected_media:
                skipped_pending.append(str(mp4.relative_to(root)))
                continue
            size = mp4.stat().st_size
            parent = mp4.parent
            if not dry_run:
                mp4.unlink()
                if parent != media_dir and parent.is_dir() and not any(parent.iterdir()):
                    parent.rmdir()
            removed_media.append(str(mp4.relative_to(root)))
            freed_bytes += size

    # 3. Delete clip batches under data/clips/batch-*
    clips_dir = root / "data/clips"
    if clips_dir.is_dir():
        for batch in sorted(clips_dir.glob("batch-*")):
            if not batch.is_dir() or batch.is_symlink():
                continue
            if batch.resolve() in protected_clip_dirs:
                skipped_pending.append(str(batch.relative_to(root)))
                continue
            size = dir_size_bytes(batch)
            if not dry_run:
                shutil.rmtree(batch)
            removed_clip_dirs.append(str(batch.relative_to(root)))
            freed_bytes += size

    return {
        "dryRun": dry_run,
        "includePending": include_pending,
        "removedDownloads": len(removed_downloads),
        "removedMediaMp4s": len(removed_media),
        "removedClipBatches": len(removed_clip_dirs),
        "skippedPending": skipped_pending,
        "freedBytes": freed_bytes,
        "freedFormatted": format_mb(freed_bytes),
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description="一鍵清理本機下載、匯入與剪輯的 MP4 影片檔（保留照片與尚未上傳 YT 的待處理影片）")
    parser.add_argument("--dry-run", action="store_true", help="僅預覽會清理的檔案與空間大小，不實際刪除")
    parser.add_argument("--all", dest="include_pending", action="store_true", help="強制一併刪除尚未上傳至 YouTube 的待處理影片與剪輯片段")
    args = parser.parse_args(argv)

    summary = cleanup_videos(ROOT, dry_run=args.dry_run, include_pending=args.include_pending)
    prefix = "[dry-run] 預計" if summary["dryRun"] else "已"
    print(f"{prefix}釋放空間：{summary['freedFormatted']}")
    print(f"- 下載暫存 (data/downloads/**/*.mp4)：{summary['removedDownloads']} 個檔案")
    print(f"- 匯入原片 (data/media/**/*.mp4)：{summary['removedMediaMp4s']} 個檔案")
    print(f"- 剪輯片段 (data/clips/batch-*)：{summary['removedClipBatches']} 個資料夾")
    if summary["skippedPending"]:
        print(f"- 保留待上傳 YT 的項目：{', '.join(summary['skippedPending'])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
