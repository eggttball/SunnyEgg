#!/usr/bin/env python3
"""Upload local MP4 clips to a YouTube playlist as unlisted videos."""
import argparse
from datetime import date, datetime
import json
import os
from pathlib import Path
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
SCOPES = (
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube.force-ssl",
)
CHUNK_SIZE = 8 * 1024 * 1024


class UploadError(ValueError):
    """An actionable local or YouTube upload error."""


def format_published_date(value):
    if not isinstance(value, str) or not value:
        return None
    try:
        if "T" in value or " " in value:
            published = datetime.fromisoformat(value.replace("Z", "+00:00")).date()
        else:
            published = date.fromisoformat(value)
    except ValueError:
        return None
    return published.strftime("%Y/%m/%d")


def published_date_override(value):
    if value is None:
        return None
    if not isinstance(value, str) or len(value) != 10 or not (
        (value[4] == "-" and value[7] == "-") or (value[4] == "/" and value[7] == "/")
    ):
        raise UploadError("--published-date 請使用 YYYY-MM-DD 或 YYYY/MM/DD 格式")
    title = format_published_date(value.replace("/", "-"))
    if title is None:
        raise UploadError("--published-date 請使用 YYYY-MM-DD 或 YYYY/MM/DD 格式")
    return title


def titles_from_manifest(videos, root):
    root = Path(root).expanduser().resolve()
    data_directory = root / "data"
    clips_directory = data_directory / "clips"
    manifest_path = data_directory / "manifest.json"
    managed = {}
    for video in videos:
        try:
            video.resolve().relative_to(clips_directory.resolve())
        except ValueError:
            continue
        managed[video.resolve()] = None
    if not managed:
        return managed
    if data_directory.is_symlink() or clips_directory.is_symlink() or manifest_path.is_symlink():
        raise UploadError("本機媒體資料夾或 manifest 不能是符號連結")
    try:
        with manifest_path.open(encoding="utf-8") as handle:
            manifest = json.load(handle)
    except (OSError, ValueError) as error:
        raise UploadError("無法讀取本機 data/manifest.json 以取得來源發布日期") from error
    posts = manifest.get("posts") if isinstance(manifest, dict) else None
    if not isinstance(posts, list):
        raise UploadError("本機 data/manifest.json 格式無效，無法取得來源發布日期")
    for post in posts:
        if not isinstance(post, dict) or not isinstance(post.get("clips"), list):
            continue
        title = format_published_date(post.get("publishedAt"))
        for clip in post["clips"]:
            relative = clip.get("path") if isinstance(clip, dict) else None
            if not isinstance(relative, str) or not relative.startswith("clips/"):
                continue
            parts = relative.split("/")
            if any(part in {"", ".", ".."} for part in parts):
                continue
            clip_path = (data_directory / Path(*parts)).resolve()
            if clip_path in managed:
                managed[clip_path] = title
    return managed


def resolve_titles(videos, root=ROOT, title=None, published_date=None):
    if title and published_date:
        raise UploadError("--title 與 --published-date 請擇一使用")
    if title:
        if len(videos) != 1:
            raise UploadError("--title 僅適用於單支影片；多支影片會使用各自的來源發布日期")
        return {video: title for video in videos}
    override = published_date_override(published_date)
    if override:
        return {video: override for video in videos}
    manifest_titles = titles_from_manifest(videos, root)
    titles = {}
    missing = []
    for video in videos:
        resolved = video.resolve()
        if resolved in manifest_titles:
            source_title = manifest_titles[resolved]
            if source_title is None:
                missing.append(video)
            else:
                titles[video] = source_title
        else:
            titles[video] = video.stem
    if missing:
        names = ", ".join(video.name for video in missing)
        raise UploadError(
            "找不到這些 clip 的來源發布日期：{}；請更新 data/manifest.json，或使用 --published-date YYYY-MM-DD"
            .format(names)
        )
    return titles


def collect_videos(inputs):
    videos = []
    seen = set()
    for supplied in inputs:
        path = Path(supplied).expanduser()
        if path.is_symlink():
            raise UploadError("影片路徑不能是符號連結：{}".format(path))
        if path.is_dir():
            candidates = sorted(path.iterdir(), key=lambda item: item.name.casefold())
        else:
            candidates = [path]
        for candidate in candidates:
            if candidate.suffix.lower() != ".mp4":
                if candidate == path and not path.is_dir():
                    raise UploadError("只接受 MP4 影片：{}".format(candidate))
                continue
            if candidate.is_symlink():
                raise UploadError("影片路徑不能是符號連結：{}".format(candidate))
            if not candidate.is_file():
                raise UploadError("影片不是一般檔案：{}".format(candidate))
            resolved = candidate.resolve()
            if resolved in seen:
                continue
            try:
                with candidate.open("rb") as handle:
                    header = handle.read(12)
            except OSError as error:
                raise UploadError("無法讀取影片：{}".format(candidate)) from error
            if len(header) < 8 or header[4:8] != b"ftyp":
                raise UploadError("檔案不是有效的 MP4：{}".format(candidate))
            if candidate.stat().st_size == 0:
                raise UploadError("影片檔案是空的：{}".format(candidate))
            videos.append(candidate)
            seen.add(resolved)
    if not videos:
        raise UploadError("指定位置沒有可上傳的 MP4 影片")
    return videos


def save_token(credentials, token_path):
    token_path = Path(token_path).expanduser()
    if token_path.is_symlink():
        raise UploadError("OAuth token 路徑不能是符號連結")
    token_path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(prefix=".youtube-token-", dir=str(token_path.parent))
    try:
        os.fchmod(descriptor, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(credentials.to_json())
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, token_path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def create_youtube_client(client_secrets, token_path, no_browser=False):
    try:
        from google.auth.transport.requests import Request
        from google.oauth2.credentials import Credentials
        from google_auth_oauthlib.flow import InstalledAppFlow
        from googleapiclient.discovery import build
    except ImportError as error:
        raise UploadError(
            "缺少 YouTube API 套件；請執行 .venv/bin/python -m pip install -r requirements-youtube.txt"
        ) from error

    client_secrets = Path(client_secrets).expanduser()
    token_path = Path(token_path).expanduser()
    if client_secrets.is_symlink() or not client_secrets.is_file():
        raise UploadError("找不到 OAuth 用戶端憑證檔：{}".format(client_secrets))
    if token_path.is_symlink():
        raise UploadError("OAuth token 路徑不能是符號連結")

    credentials = None
    if token_path.is_file():
        try:
            credentials = Credentials.from_authorized_user_file(str(token_path), SCOPES)
        except (OSError, ValueError) as error:
            raise UploadError("OAuth token 無法讀取；請移除該 token 檔後重新授權") from error

    if credentials and not credentials.has_scopes(SCOPES):
        credentials = None
    if credentials and credentials.expired and credentials.refresh_token:
        credentials.refresh(Request())
    if not credentials or not credentials.valid:
        flow = InstalledAppFlow.from_client_secrets_file(str(client_secrets), SCOPES)
        credentials = flow.run_local_server(port=0, open_browser=not no_browser)
    save_token(credentials, token_path)
    return build("youtube", "v3", credentials=credentials, cache_discovery=False)


def api_error_detail(error):
    status = getattr(getattr(error, "resp", None), "status", None)
    detail = "HTTP {}".format(status) if status is not None else type(error).__name__
    raw_content = getattr(error, "content", None)
    if isinstance(raw_content, (bytes, bytearray)):
        raw_content = raw_content.decode("utf-8", errors="replace")
    if isinstance(raw_content, str) and raw_content.strip():
        try:
            payload = json.loads(raw_content).get("error", {})
            if isinstance(payload, dict):
                errors = payload.get("errors")
                reason = errors[0].get("reason") if isinstance(errors, list) and errors and isinstance(errors[0], dict) else None
                message = payload.get("message") if isinstance(payload.get("message"), str) else None
                extra = ": ".join(part for part in (reason, message) if part)
                if extra:
                    return "{} - {}".format(detail, extra[:240])
        except ValueError:
            pass
    return detail


def upload_one(youtube, media_file_upload, video, playlist_id, title=None, description="",
               api_error_types=()):
    video_title = title or video.stem
    request = youtube.videos().insert(
        part="snippet,status",
        body={
            "snippet": {"title": video_title, "description": description},
            "status": {"privacyStatus": "unlisted"},
        },
        media_body=media_file_upload(
            str(video), mimetype="video/mp4", chunksize=CHUNK_SIZE, resumable=True
        ),
    )
    response = None
    api_errors = (OSError, ValueError) + tuple(api_error_types)
    try:
        while response is None:
            progress, response = request.next_chunk()
            if progress is not None:
                print("{}：上傳 {:.0%}".format(video.name, progress.progress()))
    except api_errors as error:
        raise UploadError("YouTube 影片上傳失敗：{} ({})".format(video.name, api_error_detail(error))) from error
    video_id = response.get("id") if isinstance(response, dict) else None
    if not isinstance(video_id, str) or not video_id:
        raise UploadError("YouTube 未回傳影片 ID；無法確認上傳結果：{}".format(video.name))

    try:
        youtube.playlistItems().insert(
            part="snippet",
            body={
                "snippet": {
                    "playlistId": playlist_id,
                    "position": 0,
                    "resourceId": {"kind": "youtube#video", "videoId": video_id},
                }
            },
        ).execute()
    except api_errors as error:
        raise UploadError(
            "影片已上傳但加入播放清單失敗：{} (https://youtu.be/{})；{}"
            .format(video.name, video_id, api_error_detail(error))
        ) from error
    return {"file": str(video), "title": video_title, "videoId": video_id,
            "url": "https://youtu.be/{}".format(video_id), "privacyStatus": "unlisted",
            "playlistId": playlist_id}


def main(argv=None):
    parser = argparse.ArgumentParser(description="將本機 MP4 片段以不公開狀態上傳至 YouTube 播放清單")
    parser.add_argument("--playlist-id", required=True, help="YouTube 播放清單 ID")
    parser.add_argument("--client-secrets", type=Path, default=ROOT / "data/youtube-client-secret.json",
                        help="Google OAuth Desktop 用戶端 JSON（預設 data/youtube-client-secret.json）")
    parser.add_argument("--token-file", type=Path, default=ROOT / "data/youtube-oauth-token.json",
                        help="本機 OAuth token 檔（預設 data/youtube-oauth-token.json）")
    title_options = parser.add_mutually_exclusive_group()
    title_options.add_argument("--title", help="指定單支影片標題，覆蓋來源發布日期")
    title_options.add_argument("--published-date", help="手動指定來源發布日期（YYYY-MM-DD 或 YYYY/MM/DD），套用至所有影片")
    parser.add_argument("--description", default="", help="套用至所有影片的說明")
    parser.add_argument("--no-browser", action="store_true", help="不自動開啟瀏覽器，手動開啟 OAuth 網址")
    parser.add_argument("--dry-run", action="store_true", help="只列出影片，不執行授權或上傳")
    parser.add_argument("videos", nargs="+", type=Path, help="MP4 檔案或含 MP4 的資料夾")
    args = parser.parse_args(argv)
    try:
        if not args.playlist_id.strip() or any(character.isspace() for character in args.playlist_id):
            raise UploadError("請提供有效的 YouTube 播放清單 ID")
        videos = collect_videos(args.videos)
        titles = resolve_titles(videos, ROOT, args.title, args.published_date)
        if args.dry_run:
            print(json.dumps({"playlistId": args.playlist_id, "privacyStatus": "unlisted",
                              "videos": [{"file": str(video), "title": titles[video]} for video in videos]},
                             ensure_ascii=False, indent=2))
            return 0

        youtube = create_youtube_client(args.client_secrets, args.token_file, args.no_browser)
        from googleapiclient.errors import HttpError
        from googleapiclient.http import MediaFileUpload

        results = []
        for video in videos:
            result = upload_one(youtube, MediaFileUpload, video, args.playlist_id,
                                title=titles[video], description=args.description,
                                api_error_types=(HttpError,))
            results.append(result)
            print("已上傳並加入播放清單：{} ({})".format(result["title"], result["url"]))
        print(json.dumps({"uploaded": results}, ensure_ascii=False, indent=2))
        return 0
    except (OSError, UploadError) as error:
        print("上傳未完成：{}".format(error), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
