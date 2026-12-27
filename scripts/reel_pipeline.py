#!/usr/bin/env python3
"""End-to-end Facebook Reel pipeline: download -> import -> recognize -> clip -> YouTube -> index.html."""
import argparse
from datetime import date, datetime, timedelta, timezone
import html
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from urllib.parse import urlsplit

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from common import MediaError, load_manifest, safe_data_path
import media
import recognize as recognize_module
import upload_youtube

ROOT = SCRIPT_DIR.parent
DEFAULT_YT_DLP = os.environ.get("SUNNYEGG_YT_DLP", "/mnt/c/Users/eggtt/Tools/yt-dlp.exe")
DEFAULT_COOKIES_BROWSER = "firefox"
DEFAULT_PLAYLIST_ID = os.environ.get("SUNNYEGG_YOUTUBE_PLAYLIST_ID", "PLMPYgKsLDG7w")
DEFAULT_DOWNLOAD_DIR = ROOT / "data/downloads/reels"
DEFAULT_THRESHOLD = 0.75
DEFAULT_SAMPLE_INTERVAL = 0.1
DEFAULT_PADDING = 0.02
DEFAULT_GAP = 5.0
DEFAULT_MIN_CLIP_SECONDS = 3.0
DEFAULT_VIDEO_ENGINE = "smart"
DEFAULT_SMART_FACE_THRESHOLD = None
DEFAULT_REID_THRESHOLD = 0.72
DEFAULT_REID_MARGIN = 0.06
COVER_SIZE = (386, 684)
TAIPEI_TZ = timezone(timedelta(hours=8))
META_PREFIX = "SUNNYEGG_META\t"


class PipelineError(ValueError):
    """Actionable error raised during the Reel pipeline."""


def normalize_reel_url(url):
    media.validate_source_url(url, video=True)
    parts = urlsplit(url)
    match = re.fullmatch(r"/reel/([0-9]+)/?", parts.path)
    if not match:
        raise PipelineError("目前僅支援 Facebook Reel 網址（例如 https://www.facebook.com/reel/123456）")
    reel_id = match.group(1)
    return f"https://www.facebook.com/reel/{reel_id}", reel_id


def windows_or_wsl_path_to_linux(raw_path, fallback_dir=None):
    if not isinstance(raw_path, str):
        raise PipelineError("無法解析下載檔案路徑")
    cleaned = raw_path.strip().strip('"').strip("'")
    if not cleaned:
        raise PipelineError("下載工具未回傳檔案路徑")

    wsl_unc = re.match(r"^\\\\wsl(?:\.localhost|\$)\\[^\\]+\\(.*)$", cleaned, flags=re.IGNORECASE)
    if wsl_unc:
        return Path("/" + wsl_unc.group(1).replace("\\", "/"))

    win_drive = re.match(r"^([A-Za-z]):[\\/](.*)$", cleaned)
    if win_drive:
        drive = win_drive.group(1).lower()
        rest = win_drive.group(2).replace("\\", "/")
        return Path(f"/mnt/{drive}/{rest}")

    candidate = Path(cleaned.replace("\\", "/"))
    if not candidate.is_absolute() and fallback_dir is not None:
        return Path(fallback_dir) / candidate
    return candidate


def parse_published_date(value):
    if not isinstance(value, str):
        raise PipelineError("發布日期必須是字串（格式 2026/12/05）")
    cleaned = value.strip()
    match = re.fullmatch(r"(\d{4})[/-](\d{1,2})[/-](\d{1,2})", cleaned)
    if match:
        year, month, day = map(int, match.groups())
    elif re.fullmatch(r"\d{8}", cleaned):
        year, month, day = int(cleaned[:4]), int(cleaned[4:6]), int(cleaned[6:8])
    else:
        raise PipelineError("日期格式不正確，請使用 YYYY/MM/DD（例如 2026/12/05）")
    try:
        return date(year, month, day)
    except ValueError as error:
        raise PipelineError(f"無效的日曆日期：{cleaned}") from error


def date_from_timestamp(raw_ts):
    if raw_ts in (None, "", "NA", "null", "None"):
        return None
    try:
        ts = float(raw_ts)
    except (TypeError, ValueError):
        return None
    if ts <= 0:
        return None
    dt = datetime.fromtimestamp(ts, tz=TAIPEI_TZ)
    return dt.date(), dt.isoformat()


def date_from_filename(path):
    if path is None:
        return None
    name = Path(path).name
    match = re.search(r"(?<!\d)(\d{4})[-_]?(\d{2})[-_]?(\d{2})(?!\d)", name)
    if not match:
        return None
    year, month, day = map(int, match.groups())
    try:
        return date(year, month, day)
    except ValueError:
        return None


def find_existing_reel_date(html_text, reel_id):
    section_match = re.search(r'<section id="featured-reel"(?=[\s>])[^>]*>([\s\S]*?)</section>', html_text)
    if not section_match:
        return None
    section = section_match.group(1)
    fb_pattern = re.compile(rf'href="https://www\.facebook\.com/reel/{re.escape(reel_id)}/?"')
    for card_match in re.finditer(r'<article class="featured-reel-link">([\s\S]*?)</article>', section):
        card = card_match.group(1)
        if not fb_pattern.search(card):
            continue
        date_match = re.search(r'<time class="featured-reel-date" datetime="(\d{4}-\d{2}-\d{2})"', card)
        if date_match:
            try:
                return date.fromisoformat(date_match.group(1))
            except ValueError:
                return None
    return None


def find_imported_reel_post(root, reel_id):
    manifest = load_manifest(root)
    for post in reversed(manifest.get("posts", [])):
        if not isinstance(post, dict):
            continue
        if post.get("kind") != "video" or post.get("playback") == "facebook_embed":
            continue
        source_url = post.get("sourceUrl")
        if not isinstance(source_url, str):
            continue
        try:
            _, post_reel_id = normalize_reel_url(source_url)
        except (PipelineError, MediaError):
            continue
        if post_reel_id != reel_id:
            continue
        if media.originals_available(root, post, "video", 1):
            return post
    return None


def find_existing_clipped_video(root, post, min_seconds=DEFAULT_MIN_CLIP_SECONDS):
    if not isinstance(post, dict):
        return None
    if post.get("recognition", {}).get("state") != "complete":
        return None
    clips = post.get("clips")
    if not isinstance(clips, list) or not clips:
        return None

    first_clip_path = next((clip.get("path") for clip in clips if isinstance(clip, dict) and isinstance(clip.get("path"), str)), None)
    if first_clip_path:
        try:
            batch_dir = safe_data_path(root, first_clip_path, allowed={"clips"}).parent
            merged_path = batch_dir / "merged-candidate.mp4"
            if merged_path.is_file() and not merged_path.is_symlink():
                with merged_path.open("rb") as handle:
                    media.validate_signature(handle, ".mp4", "video")
                try:
                    selected_clips = select_clips_longer_than(clips, min_seconds=min_seconds)
                    selected_paths = [safe_data_path(root, clip["path"], allowed={"clips"}) for clip in selected_clips]
                except (PipelineError, MediaError):
                    selected_clips, selected_paths = clips, [merged_path]
                return merged_path, selected_clips, selected_paths
        except (MediaError, OSError):
            pass

    try:
        selected_clips = select_clips_longer_than(clips, min_seconds=min_seconds)
        selected_paths = [safe_data_path(root, clip["path"], allowed={"clips"}) for clip in selected_clips]
    except (PipelineError, MediaError):
        return None
    for path in selected_paths:
        if not path.is_file() or path.is_symlink():
            return None
        try:
            with path.open("rb") as handle:
                media.validate_signature(handle, ".mp4", "video")
        except (MediaError, OSError):
            return None
    if len(selected_paths) == 1:
        return selected_paths[0], selected_clips, selected_paths
    return None


def find_downloaded_reel_file(download_dir, reel_id):
    download_dir = Path(download_dir)
    if not download_dir.is_dir():
        return None
    matches = sorted(
        (p for p in download_dir.glob(f"*{reel_id}*.mp4") if p.is_file() and not p.is_symlink()),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    for candidate in matches:
        try:
            with candidate.open("rb") as handle:
                media.validate_signature(handle, ".mp4", "video")
            return candidate
        except (MediaError, OSError):
            continue
    return None


def resolve_published_date(explicit_date=None, timestamp=None, release_timestamp=None,
                           upload_date=None, downloaded_path=None, imported_published_at=None,
                           existing_date=None, prompt_fn=None):
    if explicit_date is not None:
        parsed = parse_published_date(explicit_date)
        return parsed, f"{parsed.isoformat()}T00:00:00+08:00"

    for ts_candidate in (timestamp, release_timestamp):
        resolved = date_from_timestamp(ts_candidate)
        if resolved is not None:
            return resolved

    if isinstance(upload_date, str) and upload_date.strip() not in ("", "NA", "unknown", "None"):
        try:
            parsed = parse_published_date(upload_date)
            return parsed, f"{parsed.isoformat()}T00:00:00+08:00"
        except PipelineError:
            pass

    file_date = date_from_filename(downloaded_path)
    if file_date is not None:
        return file_date, f"{file_date.isoformat()}T00:00:00+08:00"

    if isinstance(imported_published_at, str) and imported_published_at.strip():
        try:
            parsed_dt = datetime.fromisoformat(imported_published_at.replace("Z", "+00:00"))
            if parsed_dt.tzinfo is not None:
                parsed_dt = parsed_dt.astimezone(TAIPEI_TZ)
            return parsed_dt.date(), parsed_dt.isoformat()
        except ValueError:
            pass

    if existing_date is not None:
        return existing_date, f"{existing_date.isoformat()}T00:00:00+08:00"

    if prompt_fn is None:
        if not sys.stdin.isatty():
            raise PipelineError("無法從 FB 影片自動取得發布日期，請加上 --published-date YYYY/MM/DD 重新執行")
        prompt_fn = input

    while True:
        try:
            answer = prompt_fn("無法從 FB 影片自動取得日期，請輸入發布日期（格式 2026/12/05）：")
        except EOFError as error:
            raise PipelineError("無法取得影片發布日期，請加上 --published-date YYYY/MM/DD 重新執行") from error
        try:
            parsed = parse_published_date(answer)
            return parsed, f"{parsed.isoformat()}T00:00:00+08:00"
        except PipelineError as error:
            print(f"{error}", file=sys.stderr)


def find_yt_dlp_executable(yt_dlp_path):
    candidate = Path(yt_dlp_path).expanduser()
    if candidate.is_file():
        return str(candidate)
    found = shutil.which(str(yt_dlp_path))
    if found:
        return found
    raise PipelineError(f"找不到 yt-dlp 執行檔：{yt_dlp_path}")


def download_reel(reel_url, reel_id, download_dir=DEFAULT_DOWNLOAD_DIR,
                  yt_dlp_path=DEFAULT_YT_DLP, cookies_browser=DEFAULT_COOKIES_BROWSER,
                  runner=subprocess.run):
    executable = find_yt_dlp_executable(yt_dlp_path)
    download_dir = Path(download_dir).expanduser().resolve()
    download_dir.mkdir(parents=True, exist_ok=True)
    argv = [executable]
    if cookies_browser:
        argv.extend(["--cookies-from-browser", cookies_browser])
    argv.extend([
        "-f", "bv*+ba/b",
        "--merge-output-format", "mp4",
        "--no-playlist",
        "--no-simulate",
        "-o", "Facebook_%(upload_date>%Y%m%d|unknown)s_%(id)s.%(ext)s",
        "--print", f"after_move:{META_PREFIX}%(filepath)s\t%(upload_date)s\t%(timestamp)s\t%(release_timestamp)s\t%(id)s",
        reel_url,
    ])
    try:
        completed = runner(
            argv,
            cwd=str(download_dir),
            check=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=1800,
        )
    except (OSError, subprocess.SubprocessError) as error:
        raise PipelineError(f"yt-dlp 下載失敗（{type(error).__name__}）") from error

    stdout = getattr(completed, "stdout", "") or ""
    meta_lines = [line for line in stdout.splitlines() if line.startswith(META_PREFIX)]
    raw_filepath = ""
    upload_date = None
    timestamp = None
    release_timestamp = None
    if meta_lines:
        parts = meta_lines[-1][len(META_PREFIX):].split("\t")
        if len(parts) >= 4:
            raw_filepath, upload_date, timestamp, release_timestamp = parts[:4]

    mp4_path = None
    if raw_filepath:
        candidate = windows_or_wsl_path_to_linux(raw_filepath, fallback_dir=download_dir)
        if candidate.is_file() and not candidate.is_symlink():
            mp4_path = candidate

    if mp4_path is None:
        matches = sorted(
            (p for p in download_dir.glob(f"*{reel_id}*.mp4") if p.is_file() and not p.is_symlink()),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        if matches:
            mp4_path = matches[0]

    if mp4_path is None or not mp4_path.is_file() or mp4_path.is_symlink():
        raise PipelineError("yt-dlp 完成後找不到下載的 MP4 檔案")

    return {
        "file": mp4_path,
        "upload_date": upload_date,
        "timestamp": timestamp,
        "release_timestamp": release_timestamp,
    }


def select_clips_longer_than(clips, min_seconds=DEFAULT_MIN_CLIP_SECONDS):
    if not isinstance(clips, list) or not clips:
        raise PipelineError("沒有任何候選剪輯片段")
    selected = []
    for clip in clips:
        if not isinstance(clip, dict) or not isinstance(clip.get("path"), str):
            continue
        start = clip.get("start")
        end = clip.get("end")
        if isinstance(start, (int, float)) and isinstance(end, (int, float)) and (float(end) - float(start)) > min_seconds:
            selected.append(clip)
    if not selected:
        raise PipelineError(f"沒有片長大於 {min_seconds:g} 秒的候選剪輯片段")
    return selected


def merge_clips_to_single_video(clip_paths, output_path, runner=subprocess.run):
    if not clip_paths:
        raise PipelineError("沒有可合併的影片片段")
    if len(clip_paths) == 1:
        return Path(clip_paths[0])
    ffmpeg = media.find_ffmpeg()
    if not ffmpeg:
        raise PipelineError("缺少 FFmpeg，無法合併多段影片")
    output_path = Path(output_path)
    if output_path.is_symlink():
        raise PipelineError("合併影片輸出路徑不能是符號連結")
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        mode="w",
        encoding="utf-8",
        prefix=".concat-",
        suffix=".txt",
        dir=str(output_path.parent),
        delete=False,
    ) as list_handle:
        list_path = Path(list_handle.name)
        for clip_path in clip_paths:
            escaped = str(Path(clip_path).resolve()).replace("'", "'\\''")
            list_handle.write(f"file '{escaped}'\n")
    try:
        copy_argv = [
            ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
            "-f", "concat", "-safe", "0", "-i", str(list_path),
            "-c", "copy", "-movflags", "+faststart", str(output_path),
        ]
        try:
            runner(copy_argv, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=1800)
        except (OSError, subprocess.SubprocessError):
            reencode_argv = [
                ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
                "-f", "concat", "-safe", "0", "-i", str(list_path),
                "-c:v", "libx264", "-preset", "medium", "-crf", "20",
                "-c:a", "aac", "-movflags", "+faststart", str(output_path),
            ]
            try:
                runner(reencode_argv, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=1800)
            except (OSError, subprocess.SubprocessError) as error:
                raise PipelineError(f"FFmpeg 合併片段失敗（{type(error).__name__}）") from error
    finally:
        if list_path.exists():
            list_path.unlink()

    if not output_path.is_file() or output_path.is_symlink():
        raise PipelineError("FFmpeg 未產生合併後的影片檔案")
    with output_path.open("rb") as handle:
        media.validate_signature(handle, ".mp4", "video")
    return output_path


def select_longest_clip(clips):
    if not isinstance(clips, list) or not clips:
        raise PipelineError("沒有任何候選剪輯片段")
    valid = []
    for clip in clips:
        if not isinstance(clip, dict) or not isinstance(clip.get("path"), str):
            continue
        start = clip.get("start")
        end = clip.get("end")
        if isinstance(start, (int, float)) and isinstance(end, (int, float)) and end > start:
            valid.append(clip)
    if not valid:
        raise PipelineError("候選剪輯片段缺少有效時間區間")
    return max(valid, key=lambda clip: float(clip["end"]) - float(clip["start"]))


def measure_clip_duration(clip_path, fallback_seconds=0.0):
    try:
        import cv2
    except ImportError:
        return max(0.0, float(fallback_seconds))
    capture = cv2.VideoCapture(str(clip_path))
    try:
        if not capture.isOpened():
            return max(0.0, float(fallback_seconds))
        fps = capture.get(cv2.CAP_PROP_FPS)
        frames = capture.get(cv2.CAP_PROP_FRAME_COUNT)
        if fps and fps > 0 and frames and frames > 0:
            return float(frames) / float(fps)
    finally:
        capture.release()
    return max(0.0, float(fallback_seconds))


def format_duration(seconds):
    total = max(0, int(round(float(seconds))))
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"


def _frame_content_score(frame):
    """Score frame visual richness while penalizing blank white/black transition frames."""
    try:
        import numpy as np
    except ImportError:
        return 0.0
    gray = frame.mean(axis=2) if frame.ndim == 3 else frame
    mean_val = float(np.mean(gray))
    std_val = float(np.std(gray))
    if mean_val > 235.0 or mean_val < 20.0:
        return std_val * 0.05
    return std_val


def extract_fallback_cover(video_path, output_path, width=386, height=684, root=None, max_samples=24):
    try:
        import cv2
    except ImportError as error:
        raise PipelineError("無法擷取封面圖：缺少 OpenCV，請使用 .venv/bin/python 執行") from error
    capture = cv2.VideoCapture(str(video_path))
    sampled_frames = []
    try:
        if not capture.isOpened():
            raise PipelineError(f"無法開啟影片擷取封面：{Path(video_path).name}")
        total_frames = int(capture.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        if total_frames > 1:
            start_idx = min(total_frames - 1, max(1, int(total_frames * 0.08)))
            end_idx = max(start_idx, int(total_frames * 0.92))
            count = max(1, min(max_samples, end_idx - start_idx + 1))
            if count == 1:
                indices = [start_idx]
            else:
                step = (end_idx - start_idx) / float(count - 1)
                indices = sorted({min(total_frames - 1, max(0, int(round(start_idx + i * step)))) for i in range(count)})
            for idx in indices:
                capture.set(cv2.CAP_PROP_POS_FRAMES, idx)
                ok, frame = capture.read()
                if ok and frame is not None:
                    sampled_frames.append(frame)
        if not sampled_frames:
            capture.set(cv2.CAP_PROP_POS_FRAMES, 0)
            ok, frame = capture.read()
            if not ok or frame is None:
                raise PipelineError(f"無法讀取影片影格：{Path(video_path).name}")
            sampled_frames.append(frame)
    finally:
        capture.release()

    best_frame = None
    # Prefer the highest-scoring frame containing the target child when references & models are available.
    if root is not None and len(sampled_frames) > 0:
        try:
            ref_paths, models = recognize_module.check_inputs(Path(root))
            engine = recognize_module.FaceEngine(models)
            refs = []
            for path in ref_paths:
                faces = engine.describe_file(path)
                if len(faces) == 1:
                    refs.append(faces[0])
            if refs:
                best_face_score = None
                for frame in sampled_frames:
                    feats = engine.describe(frame)
                    if not feats:
                        continue
                    score, _ = recognize_module.match_features(feats, refs)
                    if score is None:
                        continue
                    weighted = score * (1.0 if _frame_content_score(frame) > 15.0 else 0.25)
                    if best_face_score is None or weighted > best_face_score:
                        best_face_score = weighted
                        best_frame = frame
        except Exception:
            best_frame = None

    if best_frame is None:
        best_frame = max(sampled_frames, key=_frame_content_score)
    recognize_module.save_cover_image(cv2, best_frame, output_path, width=width, height=height)


def atomic_write_bytes(path, content):
    path = Path(path)
    if path.is_symlink():
        raise PipelineError(f"目標路徑不能是符號連結：{path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(prefix=".tmp-", dir=str(path.parent))
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def atomic_write_text(path, text):
    atomic_write_bytes(path, text.encode("utf-8"))


def install_cover_image(temp_cover, destination):
    temp_cover = Path(temp_cover)
    if not temp_cover.is_file() or temp_cover.is_symlink():
        raise PipelineError("找不到暫存封面圖")
    data = temp_cover.read_bytes()
    if not data.startswith(b"\x89PNG\r\n\x1a\n"):
        raise PipelineError("封面圖不是有效的 PNG 檔案")
    atomic_write_bytes(destination, data)


def ensure_gitignore_preview(gitignore_path, reel_id):
    gitignore_path = Path(gitignore_path)
    if not gitignore_path.is_file():
        return False
    entry = f"!/data/videos/reel-preview-{reel_id}.png"
    text = gitignore_path.read_text(encoding="utf-8")
    newline = "\r\n" if "\r\n" in text else "\n"
    lines = text.splitlines()
    if entry in lines:
        return False
    preview_indices = [i for i, line in enumerate(lines) if line.startswith("!/data/videos/reel-preview-")]
    insert_at = (preview_indices[-1] + 1) if preview_indices else len(lines)
    lines.insert(insert_at, entry)
    updated = newline.join(lines) + (newline if text.endswith(("\n", "\r")) else "")
    atomic_write_text(gitignore_path, updated)
    return True


def build_reel_card_html(reel_id, youtube_url, pub_date, duration_text, newline="\n"):
    iso_date = pub_date.strftime("%Y-%m-%d")
    zh_date = f"{pub_date.year}年{pub_date.month}月{pub_date.day}日"
    yt_href = html.escape(youtube_url, quote=True)
    fb_href = f"https://www.facebook.com/reel/{reel_id}"
    lines = [
        '            <article class="featured-reel-link">',
        f'              <a class="featured-reel-card-edit" href="{yt_href}" target="_blank" rel="noopener noreferrer" aria-label="觀看剪輯版影片"></a>',
        '              <span class="featured-reel-image">',
        f'                <img src="/videos/reel-preview-{reel_id}.png" alt="Facebook Reel 預覽畫面">',
        '                <span class="featured-reel-play" aria-hidden="true">▶</span>',
        '              </span>',
        f'              <span class="featured-reel-caption"><time class="featured-reel-date" datetime="{iso_date}">{zh_date}</time><span class="featured-reel-details"><span class="featured-reel-time">{duration_text}</span><span class="featured-reel-actions"><a class="featured-reel-watch" href="{fb_href}" target="_blank" rel="noopener noreferrer">在 FB 觀看 <span aria-hidden="true">↗</span></a></span></span></span>',
        '            </article>',
    ]
    return newline.join(lines)


def update_index_html_text(html_text, reel_id, youtube_url, pub_date, duration_text):
    newline = "\r\n" if "\r\n" in html_text else "\n"
    section_match = re.search(r'(<section id="featured-reel"(?=[\s>])[^>]*>)([\s\S]*?)(</section>)', html_text)
    if not section_match:
        raise PipelineError("找不到 public/index.html 中的 #featured-reel 區塊")

    section_open, section_body, section_close = section_match.groups()
    fb_pattern = re.compile(rf'href="https://www\.facebook\.com/reel/{re.escape(reel_id)}/?"')
    yt_href = html.escape(youtube_url, quote=True)

    # Case A: Existing FB reel card found -> update featured-reel-card-edit href and featured-reel-time
    card_pattern = re.compile(r'<article class="featured-reel-link">[\s\S]*?</article>')
    for card_match in card_pattern.finditer(section_body):
        card_html = card_match.group(0)
        if not fb_pattern.search(card_html):
            continue
        edit_pattern = re.compile(r'(<a\s+class="featured-reel-card-edit"\s+href=")([^"]*)(")')
        if not edit_pattern.search(card_html):
            raise PipelineError(f"找到 {reel_id} 卡片但缺少 featured-reel-card-edit 連結")
        time_pattern = re.compile(r'(<span\s+class="featured-reel-time">)([^<]*)(</span>)')
        if not time_pattern.search(card_html):
            raise PipelineError(f"找到 {reel_id} 卡片但缺少 featured-reel-time 時間標籤")
        updated_card = edit_pattern.sub(rf"\g<1>{yt_href}\g<3>", card_html, count=1)
        updated_card = time_pattern.sub(rf"\g<1>{html.escape(duration_text)}\g<3>", updated_card, count=1)
        new_section_body = section_body[:card_match.start()] + updated_card + section_body[card_match.end():]
        return html_text[:section_match.start()] + section_open + new_section_body + section_close + html_text[section_match.end():], "updated"

    # Case B: Brand-new reel -> insert card into matching month or create new month heading
    new_card = build_reel_card_html(reel_id, youtube_url, pub_date, duration_text, newline=newline)
    iso_date = pub_date.strftime("%Y-%m-%d")
    month_pattern = re.compile(
        r'(<h3 class="featured-reel-month">(\d{4})\s*年\s*(\d{1,2})\s*月</h3>\s*<div class="featured-reel-grid">)([\s\S]*?)(</div>)'
    )
    month_matches = list(month_pattern.finditer(section_body))
    target_ym = (pub_date.year, pub_date.month)

    for m_match in month_matches:
        m_year, m_month = int(m_match.group(2)), int(m_match.group(3))
        if (m_year, m_month) != target_ym:
            continue
        grid_open, grid_body, grid_close = m_match.group(1), m_match.group(4), m_match.group(5)
        existing_cards = list(card_pattern.finditer(grid_body))
        insert_pos = None
        for existing in existing_cards:
            date_match = re.search(r'<time class="featured-reel-date" datetime="(\d{4}-\d{2}-\d{2})"', existing.group(0))
            if date_match and date_match.group(1) < iso_date:
                insert_pos = existing.start()
                break
        if insert_pos is None:
            stripped = grid_body.rstrip()
            new_grid_body = f"{stripped}{newline}{new_card}{newline}          "
        else:
            prefix = grid_body[:insert_pos].rstrip()
            suffix = grid_body[insert_pos:]
            new_grid_body = f"{prefix}{newline}{new_card}{newline}            {suffix.lstrip()}"
        updated_month = f"{grid_open}{new_grid_body}{grid_close}"
        new_section_body = section_body[:m_match.start()] + updated_month + section_body[m_match.end():]
        return html_text[:section_match.start()] + section_open + new_section_body + section_close + html_text[section_match.end():], "added"

    # No matching month section -> create new month heading & grid in descending month order
    new_month_block = newline.join([
        f'          <h3 class="featured-reel-month">{pub_date.year} 年 {pub_date.month} 月</h3>',
        '          <div class="featured-reel-grid">',
        new_card,
        '          </div>',
    ])
    month_insert_pos = None
    for m_match in month_matches:
        m_year, m_month = int(m_match.group(2)), int(m_match.group(3))
        if (m_year, m_month) < target_ym:
            month_insert_pos = m_match.start()
            break
    if month_insert_pos is None:
        new_section_body = section_body.rstrip() + newline + new_month_block + newline + "        "
    else:
        prefix = section_body[:month_insert_pos].rstrip()
        suffix = section_body[month_insert_pos:]
        new_section_body = f"{prefix}{newline}{new_month_block}{newline}          {suffix.lstrip()}"
    return html_text[:section_match.start()] + section_open + new_section_body + section_close + html_text[section_match.end():], "added"


def default_progress(message):
    print(message, file=sys.stderr, flush=True)


def run_pipeline(
    reel_url,
    *,
    root=ROOT,
    yt_dlp_path=DEFAULT_YT_DLP,
    cookies_browser=DEFAULT_COOKIES_BROWSER,
    download_dir=DEFAULT_DOWNLOAD_DIR,
    skip_download_file=None,
    threshold=DEFAULT_THRESHOLD,
    sample_interval=DEFAULT_SAMPLE_INTERVAL,
    padding=DEFAULT_PADDING,
    gap=DEFAULT_GAP,
    min_clip_seconds=DEFAULT_MIN_CLIP_SECONDS,
    playlist_id=DEFAULT_PLAYLIST_ID,
    published_date=None,
    client_secrets=None,
    token_file=None,
    no_browser=False,
    dry_run=False,
    force_reprocess=False,
    video_engine=DEFAULT_VIDEO_ENGINE,
    face_threshold=DEFAULT_SMART_FACE_THRESHOLD,
    reid_threshold=DEFAULT_REID_THRESHOLD,
    reid_margin=DEFAULT_REID_MARGIN,
    enable_reid=True,
    downloader=None,
    importer=None,
    recognizer=None,
    clipper=None,
    merger=None,
    uploader=None,
    prompt_fn=None,
    progress_fn=None,
):
    log = progress_fn or default_progress
    root = Path(root).resolve()
    canonical_url, reel_id = normalize_reel_url(reel_url)
    index_path = root / "public/index.html"
    if not index_path.is_file():
        raise PipelineError(f"找不到網頁檔案：{index_path}")
    html_text = index_path.read_text(encoding="utf-8")
    existing_date = find_existing_reel_date(html_text, reel_id)

    # Step 1 & 2: Reuse existing imported post or downloaded MP4 if available
    existing_post = None
    if skip_download_file is not None:
        mp4_path = Path(skip_download_file).expanduser().resolve()
        if not mp4_path.is_file() or mp4_path.is_symlink():
            raise PipelineError(f"指定的影片檔案不存在或為符號連結：{mp4_path}")
        log(f"[1/6] 使用指定本機影片，略過下載：{mp4_path.name}")
        dl_info = {"file": mp4_path, "upload_date": None, "timestamp": None, "release_timestamp": None}
    else:
        existing_post = find_imported_reel_post(root, reel_id)
        if existing_post is not None:
            mp4_path = safe_data_path(root, existing_post["assets"][0]["path"], allowed={"media"})
            dl_info = {"file": mp4_path, "upload_date": None, "timestamp": None, "release_timestamp": None}
        else:
            cached_mp4 = find_downloaded_reel_file(Path(download_dir).expanduser().resolve(), reel_id)
            if cached_mp4 is not None:
                mp4_path = cached_mp4
                dl_info = {"file": mp4_path, "upload_date": None, "timestamp": None, "release_timestamp": None}
                log(f"[1/6] 本機已存在先前下載的影片（{mp4_path.name}），略過重複下載")
            else:
                log(f"[1/6] 正在下載 Facebook Reel 影片（{reel_id}）...")
                dl_fn = downloader or download_reel
                dl_info = dl_fn(
                    canonical_url,
                    reel_id,
                    download_dir=download_dir,
                    yt_dlp_path=yt_dlp_path,
                    cookies_browser=cookies_browser,
                )
                mp4_path = Path(dl_info["file"])

    # Resolve publication date early so manifest import & YouTube upload share the same date
    fallback_published_at = None
    has_direct_date = (
        published_date is not None
        or dl_info.get("timestamp") not in (None, "", "NA", "null", "None")
        or dl_info.get("release_timestamp") not in (None, "", "NA", "null", "None")
        or (isinstance(dl_info.get("upload_date"), str) and dl_info["upload_date"].strip() not in ("", "NA", "unknown", "None"))
        or date_from_filename(None if existing_post is not None else mp4_path) is not None
        or (existing_post is not None and isinstance(existing_post.get("publishedAt"), str) and bool(existing_post["publishedAt"].strip()))
        or existing_date is not None
    )
    if not has_direct_date and downloader is None and skip_download_file is None:
        try:
            import discover_reels
            graph_meta = discover_reels.probe_reel_graph_api(reel_id, root=root)
            if graph_meta and graph_meta.get("publishedAt"):
                fallback_published_at = graph_meta["publishedAt"]
            elif not no_browser:
                browser_meta = discover_reels.probe_reel_browser(canonical_url, root=root)
                if browser_meta and browser_meta.get("publishedAt"):
                    fallback_published_at = browser_meta["publishedAt"]
        except Exception:
            pass

    pub_date, published_at_iso = resolve_published_date(
        explicit_date=published_date,
        timestamp=dl_info.get("timestamp"),
        release_timestamp=dl_info.get("release_timestamp"),
        upload_date=dl_info.get("upload_date"),
        downloaded_path=None if existing_post is not None else mp4_path,
        imported_published_at=(existing_post.get("publishedAt") if existing_post is not None else None) or fallback_published_at,
        existing_date=existing_date,
        prompt_fn=prompt_fn,
    )

    if existing_post is not None:
        post_id = existing_post["id"]
        log(f"[1/6] 已找到先前下載並匯入的影片（post_id={post_id}），略過下載（發布日期：{pub_date.strftime('%Y/%m/%d')}）")
        log(f"[2/6] 沿用既有匯入紀錄（post_id={post_id}），略過重複 import")
    else:
        log(f"[1/6] 影片就緒：{mp4_path.name}（發布日期：{pub_date.strftime('%Y/%m/%d')}）")
        log("[2/6] 正在匯入本機影片...")
        import_fn = importer or media.import_media
        post = import_fn(root, "video", canonical_url, [mp4_path], published_at=published_at_iso)
        post_id = post["id"]
        log(f"[2/6] 匯入完成：post_id={post_id}")

    # Step 3 & 4: Reuse previous recognition & merged clip unless force_reprocess is set
    cover_parent = Path(download_dir).expanduser().resolve()
    cover_parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".reel-cover-", dir=str(cover_parent)) as temp_dir:
        temp_cover = Path(temp_dir) / f"reel-preview-{reel_id}.png"
        reused = None
        if not force_reprocess and existing_post is not None:
            reused = find_existing_clipped_video(root, existing_post, min_seconds=min_clip_seconds)

        if reused is not None:
            upload_video_path, selected_clips, selected_paths = reused
            clips = existing_post["clips"]
            fallback_seconds = sum(max(0.0, float(clip["end"]) - float(clip["start"])) for clip in selected_clips)
            duration_seconds = measure_clip_duration(upload_video_path, fallback_seconds=fallback_seconds)
            duration_text = format_duration(duration_seconds)
            log("[3/6] 已找到先前的辨識紀錄，略過重新辨識")
            log(f"[4/6] 已找到先前剪輯／合併的影片，略過重新剪輯：{upload_video_path.name}（總長 {duration_text}）")
        else:
            mode_label = "智慧辨識（切鏡+追蹤+ArcFace+衣著Re-ID）" if video_engine == "smart" else f"傳統辨識（門檻 {threshold}、取樣 {sample_interval}s）"
            log(f"[3/6] 正在進行人臉辨識並擷取最佳封面（{mode_label}）...")
            recognize_fn = recognizer or recognize_module.recognize
            recognize_fn(
                root,
                post_id=post_id,
                threshold=threshold,
                sample_interval=sample_interval,
                padding=padding,
                gap=gap,
                cover_output=temp_cover,
                cover_size=COVER_SIZE,
                video_engine=video_engine,
                face_threshold=face_threshold,
                reid_threshold=reid_threshold,
                reid_margin=reid_margin,
                enable_reid=enable_reid,
                progress_fn=log,
            )
            cover_state = "已擷取暫存封面" if temp_cover.is_file() else "尚未產生封面，將改用剪輯影格"
            log(f"[3/6] 辨識完成（{cover_state}）")

            log("[4/6] 正在剪輯候選片段...")
            clip_fn = clipper or media.clip_post
            clips = clip_fn(root, post_id)
            selected_clips = select_clips_longer_than(clips, min_seconds=min_clip_seconds)
            selected_paths = [safe_data_path(root, clip["path"], allowed={"clips"}) for clip in selected_clips]
            fallback_seconds = sum(max(0.0, float(clip["end"]) - float(clip["start"])) for clip in selected_clips)
            log(f"[4/6] 剪輯完成：共 {len(clips)} 段，選出 {len(selected_clips)} 段大於 {min_clip_seconds:g} 秒的片段")

            if len(selected_paths) == 1:
                upload_video_path = selected_paths[0]
                duration_seconds = measure_clip_duration(upload_video_path, fallback_seconds=fallback_seconds)
                duration_text = format_duration(duration_seconds)
                log(f"[4/6] 僅有 1 段符合條件，直接使用：{upload_video_path.name}（總長 {duration_text}）")
            else:
                log(f"[4/6] 正在將 {len(selected_paths)} 段影片合併為單一影片...")
                merge_fn = merger or merge_clips_to_single_video
                merged_output = selected_paths[0].parent / "merged-candidate.mp4"
                upload_video_path = Path(merge_fn(selected_paths, merged_output))
                duration_seconds = measure_clip_duration(upload_video_path, fallback_seconds=fallback_seconds)
                duration_text = format_duration(duration_seconds)
                log(f"[4/6] 合併完成：{upload_video_path.name}（總長 {duration_text}）")

        # Step 5: Upload the single merged video to YouTube
        if dry_run:
            log("[5/6] dry-run 模式：略過上傳 YouTube")
            log("[6/6] dry-run 模式：略過更新首頁")
            youtube_url = "https://youtu.be/DRY_RUN"
            return {
                "dryRun": True,
                "reelUrl": canonical_url,
                "reelId": reel_id,
                "postId": post_id,
                "publishedDate": pub_date.strftime("%Y/%m/%d"),
                "downloadedFile": str(mp4_path),
                "selectedClips": [str(path) for path in selected_paths],
                "uploadVideo": str(upload_video_path),
                "duration": duration_text,
                "clipCount": len(clips),
                "selectedClipCount": len(selected_clips),
                "youtubeUrl": youtube_url,
                "indexAction": "existing_would_update" if existing_date or re.search(rf'href="https://www\.facebook\.com/reel/{re.escape(reel_id)}/?"', html_text) else "new_would_add",
            }

        log(f"[5/6] 正在上傳至 YouTube（{upload_video_path.name}，標題 {pub_date.strftime('%Y/%m/%d')}）...")
        if uploader is not None:
            upload_result = uploader(upload_video_path, playlist_id, pub_date.strftime("%Y/%m/%d"))
        else:
            secrets = Path(client_secrets) if client_secrets else (root / "data/youtube-client-secret.json")
            token = Path(token_file) if token_file else (root / "data/youtube-oauth-token.json")
            titles = upload_youtube.resolve_titles([upload_video_path], root, published_date=pub_date.strftime("%Y/%m/%d"))
            youtube = upload_youtube.create_youtube_client(secrets, token, no_browser=no_browser)
            from googleapiclient.errors import HttpError
            from googleapiclient.http import MediaFileUpload
            upload_result = upload_youtube.upload_one(
                youtube,
                MediaFileUpload,
                upload_video_path,
                playlist_id,
                title=titles[upload_video_path],
                api_error_types=(HttpError,),
            )
        youtube_url = upload_result["url"]
        log(f"[5/6] YouTube 上傳完成：{youtube_url}")

        # Step 6: Update public/index.html (and install temp cover + .gitignore only if new card added)
        log("[6/6] 正在更新首頁影片回顧（public/index.html）...")
        updated_html, action = update_index_html_text(html_text, reel_id, youtube_url, pub_date, duration_text)
        cover_installed_path = None
        gitignore_updated = False
        if action == "added":
            if not temp_cover.is_file():
                extract_fallback_cover(upload_video_path, temp_cover, width=COVER_SIZE[0], height=COVER_SIZE[1], root=root)
            cover_dest = root / f"data/videos/reel-preview-{reel_id}.png"
            install_cover_image(temp_cover, cover_dest)
            cover_installed_path = str(cover_dest)
            gitignore_updated = ensure_gitignore_preview(root / ".gitignore", reel_id)

        atomic_write_text(index_path, updated_html)
        if action == "updated":
            log(f"[6/6] 首頁更新完成：已更新既有卡片連結與總長（{duration_text}）")
        else:
            log(f"[6/6] 首頁更新完成：已新增 {pub_date.year}年{pub_date.month}月{pub_date.day}日 卡片並安裝封面圖")
        return {
            "dryRun": False,
            "reelUrl": canonical_url,
            "reelId": reel_id,
            "postId": post_id,
            "publishedDate": pub_date.strftime("%Y/%m/%d"),
            "downloadedFile": str(mp4_path),
            "selectedClips": [str(path) for path in selected_paths],
            "uploadVideo": str(upload_video_path),
            "duration": duration_text,
            "clipCount": len(clips),
            "selectedClipCount": len(selected_clips),
            "youtubeUrl": youtube_url,
            "indexAction": action,
            "coverImage": cover_installed_path,
            "gitignoreUpdated": gitignore_updated,
        }


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="一鍵執行 Facebook Reel 下載 -> 匯入 -> 人臉辨識 -> 剪輯最長片段 -> 上傳 YouTube -> 更新 public/index.html"
    )
    parser.add_argument("reel_url", help="Facebook Reel 網址，例如 https://www.facebook.com/reel/1719882782823695")
    parser.add_argument("--yt-dlp", default=DEFAULT_YT_DLP, help=f"yt-dlp 執行檔路徑（預設 {DEFAULT_YT_DLP}）")
    parser.add_argument("--cookies-from-browser", default=DEFAULT_COOKIES_BROWSER, help="yt-dlp cookies 來源瀏覽器（預設 firefox）")
    parser.add_argument("--download-dir", type=Path, default=DEFAULT_DOWNLOAD_DIR, help="下載 MP4 暫存資料夾")
    parser.add_argument("--skip-download-file", type=Path, help="略過下載步驟，直接使用指定的本機 MP4 檔案")
    parser.add_argument("--threshold", type=float, default=DEFAULT_THRESHOLD, help="人臉辨識門檻（預設 0.75）")
    parser.add_argument("--sample-interval", type=float, default=DEFAULT_SAMPLE_INTERVAL, help="取樣間隔秒數（預設 0.1）")
    parser.add_argument("--padding", type=float, default=DEFAULT_PADDING, help="命中前後保留秒數（預設 0.02）")
    parser.add_argument("--gap", type=float, default=DEFAULT_GAP, help="合併間隔秒數（預設 5）")
    parser.add_argument("--min-clip-seconds", type=float, default=DEFAULT_MIN_CLIP_SECONDS, help="保留並合併的片段最短秒數門檻（預設 3）")
    parser.add_argument("--playlist-id", default=DEFAULT_PLAYLIST_ID, help=f"YouTube 播放清單 ID（預設 {DEFAULT_PLAYLIST_ID}）")
    parser.add_argument("--published-date", help="手動指定發布日期（YYYY/MM/DD 或 YYYY-MM-DD）；省略時自動從 FB 影片取得")
    parser.add_argument("--client-secrets", type=Path, help="Google OAuth Desktop 用戶端 JSON")
    parser.add_argument("--token-file", type=Path, help="YouTube OAuth token 檔路徑")
    parser.add_argument("--no-browser", action="store_true", help="不自動開啟瀏覽器，手動開啟 OAuth 網址")
    parser.add_argument("--force-reprocess", action="store_true", help="強迫重新執行人臉辨識與剪輯（即使先前已辨識並剪輯過）")
    parser.add_argument("--video-engine", choices=("smart", "legacy"), default=DEFAULT_VIDEO_ENGINE, help="影片辨識引擎（預設 smart）")
    parser.add_argument("--face-threshold", type=float, default=DEFAULT_SMART_FACE_THRESHOLD, help="smart 引擎的 ArcFace 人臉門檻")
    parser.add_argument("--reid-threshold", type=float, default=DEFAULT_REID_THRESHOLD, help="smart 引擎的衣著 Re-ID 相似度門檻（預設 0.72）")
    parser.add_argument("--reid-margin", type=float, default=DEFAULT_REID_MARGIN, help="smart 引擎 Re-ID 相較負例的最小差距（預設 0.06）")
    parser.add_argument("--no-reid", action="store_true", help="停用全程背影衣著 Re-ID")
    parser.add_argument("--dry-run", action="store_true", help="執行至剪輯與合併為止，不上傳 YouTube 也不修改 public/index.html")
    args = parser.parse_args(argv)
    try:
        summary = run_pipeline(
            args.reel_url,
            yt_dlp_path=args.yt_dlp,
            cookies_browser=args.cookies_from_browser,
            download_dir=args.download_dir,
            skip_download_file=args.skip_download_file,
            threshold=args.threshold,
            sample_interval=args.sample_interval,
            padding=args.padding,
            gap=args.gap,
            min_clip_seconds=args.min_clip_seconds,
            playlist_id=args.playlist_id,
            published_date=args.published_date,
            client_secrets=args.client_secrets,
            token_file=args.token_file,
            no_browser=args.no_browser,
            dry_run=args.dry_run,
            force_reprocess=args.force_reprocess,
            video_engine=args.video_engine,
            face_threshold=args.face_threshold,
            reid_threshold=args.reid_threshold,
            reid_margin=args.reid_margin,
            enable_reid=not args.no_reid,
        )
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        return 0
    except (PipelineError, MediaError, upload_youtube.UploadError, OSError) as error:
        print(f"錯誤：{error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
