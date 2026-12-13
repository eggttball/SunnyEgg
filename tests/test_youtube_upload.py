from contextlib import redirect_stdout
import io
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/upload_youtube.py"
SPEC = importlib.util.spec_from_file_location("upload_youtube", SCRIPT)
upload_youtube = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(upload_youtube)

MP4 = b"\x00\x00\x00\x18ftypisom\x00\x00\x00\x00isommp42"


class YouTubeUploadTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.batch = self.root / "batch"
        self.batch.mkdir()
        (self.batch / "candidate-002.mp4").write_bytes(MP4)
        (self.batch / "candidate-001.mp4").write_bytes(MP4)
        (self.batch / "notes.txt").write_text("ignored")

    def test_collect_videos_sorts_mp4s_and_ignores_other_directory_files(self):
        self.assertEqual(
            [path.name for path in upload_youtube.collect_videos([self.batch])],
            ["candidate-001.mp4", "candidate-002.mp4"],
        )

    def test_collect_videos_rejects_bad_mp4_and_symlinks(self):
        invalid = self.root / "bad.mp4"
        invalid.write_bytes(b"not an mp4")
        with self.assertRaisesRegex(upload_youtube.UploadError, "有效的 MP4"):
            upload_youtube.collect_videos([invalid])
        link = self.root / "linked.mp4"
        link.symlink_to(self.batch / "candidate-001.mp4")
        with self.assertRaisesRegex(upload_youtube.UploadError, "符號連結"):
            upload_youtube.collect_videos([link])

    def test_clip_title_comes_from_source_post_published_date(self):
        clips = self.root / "data" / "clips" / "batch-1"
        clips.mkdir(parents=True)
        clip = clips / "candidate-001.mp4"
        clip.write_bytes(MP4)
        manifest = {
            "posts": [{
                "publishedAt": "2026-12-04T11:33:00+08:00",
                "clips": [{"path": "clips/batch-1/candidate-001.mp4"}],
            }]
        }
        manifest_path = self.root / "data" / "manifest.json"
        manifest_path.write_text(json.dumps(manifest))
        titles = upload_youtube.resolve_titles([clip], self.root)
        self.assertEqual(titles[clip], "2026/12/04")

    def test_clip_without_source_date_requires_explicit_override(self):
        clips = self.root / "data" / "clips" / "batch-1"
        clips.mkdir(parents=True)
        clip = clips / "candidate-001.mp4"
        clip.write_bytes(MP4)
        manifest_path = self.root / "data" / "manifest.json"
        manifest_path.write_text('{"posts":[{"publishedAt":null,"clips":[{"path":"clips/batch-1/candidate-001.mp4"}]}]}')
        with self.assertRaisesRegex(upload_youtube.UploadError, "找不到.*來源發布日期"):
            upload_youtube.resolve_titles([clip], self.root)
        self.assertEqual(
            upload_youtube.resolve_titles([clip], self.root, published_date="2026-12-04")[clip],
            "2026/12/04",
        )
        self.assertEqual(
            upload_youtube.resolve_titles([clip], self.root, published_date="2026/12/05")[clip],
            "2026/12/05",
        )
        with self.assertRaisesRegex(upload_youtube.UploadError, "YYYY-MM-DD"):
            upload_youtube.resolve_titles([clip], self.root, published_date="2026-13-01")

    def test_dry_run_shows_date_title_for_a_manifest_clip(self):
        clips = self.root / "data" / "clips" / "batch-1"
        clips.mkdir(parents=True)
        clip = clips / "candidate-001.mp4"
        clip.write_bytes(MP4)
        manifest_path = self.root / "data" / "manifest.json"
        manifest_path.write_text(json.dumps({
            "posts": [{
                "publishedAt": "2026-12-04T11:33:00+08:00",
                "clips": [{"path": "clips/batch-1/candidate-001.mp4"}],
            }]
        }))
        output = io.StringIO()
        with patch.object(upload_youtube, "ROOT", self.root), \
                patch.object(upload_youtube, "create_youtube_client",
                             side_effect=AssertionError("dry run must not authorize")), \
                redirect_stdout(output):
            result = upload_youtube.main([
                "--playlist-id", "PL_example", "--dry-run", str(clips)
            ])
        self.assertEqual(result, 0)
        self.assertIn('"title": "2026/12/04"', output.getvalue())

    def test_direct_mp4_outside_clip_storage_keeps_filename_title(self):
        self.assertEqual(
            upload_youtube.resolve_titles([self.batch / "candidate-001.mp4"], self.root),
            {self.batch / "candidate-001.mp4": "candidate-001"},
        )

    def test_dry_run_does_not_authorize_or_upload(self):
        with patch.object(upload_youtube, "create_youtube_client",
                          side_effect=AssertionError("dry run must not authorize")):
            result = upload_youtube.main([
                "--playlist-id", "PL_example", "--dry-run", str(self.batch)
            ])
        self.assertEqual(result, 0)

    def test_upload_sets_unlisted_and_adds_video_to_requested_playlist(self):
        progress = Mock()
        progress.progress.return_value = 0.5
        response = {"id": "video123"}
        insert_request = Mock()
        insert_request.next_chunk.side_effect = [(progress, response)]
        youtube = Mock()
        youtube.videos.return_value.insert.return_value = insert_request
        media_file_upload = Mock(return_value="media-upload")

        result = upload_youtube.upload_one(
            youtube, media_file_upload, self.batch / "candidate-001.mp4",
            "PL_target", description="private family clip",
        )

        video_request = youtube.videos.return_value.insert.call_args.kwargs
        self.assertEqual(video_request["body"]["status"]["privacyStatus"], "unlisted")
        self.assertEqual(video_request["body"]["snippet"]["title"], "candidate-001")
        self.assertEqual(video_request["media_body"], "media-upload")
        playlist_request = youtube.playlistItems.return_value.insert.call_args.kwargs
        self.assertEqual(playlist_request["body"]["snippet"]["playlistId"], "PL_target")
        self.assertEqual(playlist_request["body"]["snippet"]["position"], 0)
        self.assertEqual(
            playlist_request["body"]["snippet"]["resourceId"],
            {"kind": "youtube#video", "videoId": "video123"},
        )
        self.assertEqual(result["url"], "https://youtu.be/video123")
        self.assertEqual(result["privacyStatus"], "unlisted")

    def test_playlist_failure_reports_video_already_uploaded(self):
        insert_request = Mock()
        insert_request.next_chunk.return_value = (None, {"id": "video123"})
        youtube = Mock()
        youtube.videos.return_value.insert.return_value = insert_request
        youtube.playlistItems.return_value.insert.return_value.execute.side_effect = OSError("denied")
        with self.assertRaisesRegex(upload_youtube.UploadError, "已上傳但加入播放清單失敗"):
            upload_youtube.upload_one(
                youtube, Mock(return_value="media-upload"),
                self.batch / "candidate-001.mp4", "PL_target",
            )

    def test_token_is_saved_with_private_permissions(self):
        token = self.root / "data" / "oauth.json"
        credentials = Mock()
        credentials.to_json.return_value = '{"token":"local"}'
        upload_youtube.save_token(credentials, token)
        self.assertEqual(token.read_text(), '{"token":"local"}\n')
        self.assertEqual(token.stat().st_mode & 0o777, 0o600)

    def test_upload_error_includes_youtube_api_reason_and_message(self):
        class FakeHttpError(Exception):
            def __init__(self):
                self.resp = type("Resp", (), {"status": 400})()
                self.content = json.dumps({
                    "error": {
                        "code": 400,
                        "message": "The user has exceeded the number of videos they may upload.",
                        "errors": [{"reason": "uploadLimitExceeded"}],
                    }
                }).encode("utf-8")

        insert_request = Mock()
        insert_request.next_chunk.side_effect = FakeHttpError()
        youtube = Mock()
        youtube.videos.return_value.insert.return_value = insert_request
        with self.assertRaisesRegex(upload_youtube.UploadError, "HTTP 400 - uploadLimitExceeded"):
            upload_youtube.upload_one(
                youtube, Mock(return_value="media-upload"),
                self.batch / "candidate-001.mp4", "PL_target",
                api_error_types=(FakeHttpError,),
            )


if __name__ == "__main__":
    unittest.main()
