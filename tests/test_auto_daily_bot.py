import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock
from urllib.parse import urlsplit

SCRIPT_DIR = Path(__file__).resolve().parents[1] / "scripts"
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import auto_daily_bot
from common import MediaError, load_manifest, save_manifest
import daily
import daily_watermark
import discover_reels
import facebook
import facebook_token
import recognize
import send_gmail
import upload_youtube


class AutoDailyBotTests(unittest.TestCase):
    def test_watermark_parse_seed_and_atomic_save_load(self):
        # ISO + date-only end-of-day
        dt_iso = daily_watermark.parse_since_timestamp("2026-12-15T10:30:00Z")
        self.assertEqual(daily_watermark.format_taipei_iso(dt_iso), "2026-12-15T18:30:00+08:00")
        dt_date = daily_watermark.parse_since_timestamp("2026/12/15")
        self.assertEqual(daily_watermark.format_taipei_iso(dt_date), "2026-12-15T23:59:59+08:00")
        with self.assertRaises(MediaError):
            daily_watermark.parse_since_timestamp("not-a-date")

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "public").mkdir(parents=True)
            (root / "public/index.html").write_text(
                '<time class="featured-reel-date" datetime="2026-12-12">2026年12月12日</time>',
                encoding="utf-8",
            )
            manifest = load_manifest(root)
            manifest["posts"] = [
                {"id": "p1", "kind": "photos", "publishedAt": "2026-12-14T19:10:00+08:00", "assets": []},
                {"id": "v1", "kind": "video", "publishedAt": "2026-12-11T12:00:00+08:00", "assets": []},
            ]
            save_manifest(root, manifest)

            state = daily_watermark.load_auto_state(root)
            self.assertEqual(state["lastPhotoPublishedAt"], "2026-12-14T19:10:00+08:00")
            self.assertEqual(state["lastReelPublishedAt"], "2026-12-12T23:59:59+08:00")
            self.assertEqual(state["lastProcessedPublishedAt"], "2026-12-14T19:10:00+08:00")

            state["lastPhotoPublishedAt"] = "2026-12-16T20:05:00+08:00"
            saved_path = daily_watermark.save_auto_state(root, state)
            self.assertTrue(saved_path.is_file())
            reloaded = daily_watermark.load_auto_state(root)
            self.assertEqual(reloaded["lastProcessedPublishedAt"], "2026-12-16T20:05:00+08:00")

    def test_discover_reels_filters_uploaded_older_and_sorts_oldest_first(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "public").mkdir(parents=True)
            (root / "public/index.html").write_text(
                '<article class="featured-reel-link">'
                '<a class="featured-reel-card-edit" href="https://youtu.be/DONE1"></a>'
                '<a class="featured-reel-watch" href="https://www.facebook.com/reel/100">在 FB 觀看</a>'
                '</article>',
                encoding="utf-8",
            )
            fake_browser = lambda _r, _m: {
                "state": "complete",
                "reels": [
                    {"reelId": "100", "sourceUrl": "https://www.facebook.com/reel/100"},  # already uploaded
                    {"reelId": "105", "sourceUrl": "https://www.facebook.com/reel/105"},  # newest
                    {"reelId": "104", "sourceUrl": "https://www.facebook.com/reel/104"},  # newer
                    {"reelId": "103", "sourceUrl": "https://www.facebook.com/reel/103"},  # older #1
                    {"reelId": "102", "sourceUrl": "https://www.facebook.com/reel/102"},  # older #2
                    {"reelId": "101", "sourceUrl": "https://www.facebook.com/reel/101"},  # older #3 -> stop
                    {"reelId": "999", "sourceUrl": "https://www.facebook.com/reel/999"},  # should never be probed
                ],
            }
            probed = []
            meta_map = {
                "https://www.facebook.com/reel/105": {"publishedAt": "2026-12-16T18:00:00+08:00", "publishedDate": "2026/12/16"},
                "https://www.facebook.com/reel/104": {"publishedAt": "2026-12-16T10:00:00+08:00", "publishedDate": "2026/12/16"},
                "https://www.facebook.com/reel/103": {"publishedAt": "2026-12-15T12:00:00+08:00", "publishedDate": "2026/12/15"},
                "https://www.facebook.com/reel/102": {"publishedAt": "2026-12-14T12:00:00+08:00", "publishedDate": "2026/12/14"},
                "https://www.facebook.com/reel/101": {"publishedAt": "2026-12-13T12:00:00+08:00", "publishedDate": "2026/12/13"},
                "https://www.facebook.com/reel/999": {"publishedAt": "2026-12-12T12:00:00+08:00", "publishedDate": "2026/12/12"},
            }

            def fake_probe(url):
                probed.append(url)
                return meta_map[url]

            res = discover_reels.discover_new_reels(
                root,
                since_timestamp="2026-12-15T20:00:00+08:00",
                browser_discover_fn=fake_browser,
                metadata_probe_fn=fake_probe,
            )
            self.assertEqual(res["state"], "complete")
            self.assertEqual([r["reelId"] for r in res["reels"]], ["104", "105"])
            self.assertEqual(res["skippedUploadedCount"], 1)
            self.assertEqual(res["skippedOlderCount"], 3)
            self.assertNotIn("https://www.facebook.com/reel/999", probed)

    def test_auto_daily_no_new_content_skips_cleanup_and_deploy(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / ".env").write_text("FB_ACCESS_TOKEN=dummy\n", encoding="utf-8")
            daily_watermark.save_auto_state(root, {
                "lastPhotoPublishedAt": "2026-12-15T20:00:00+08:00",
                "lastReelPublishedAt": "2026-12-15T20:00:00+08:00",
                "pendingReels": [],
            })
            called = {"cleanup": 0, "sync_yt": 0, "fb_sync": 0, "git": 0}
            summary = auto_daily_bot.run_auto_daily(
                root,
                token_exchange_fn=lambda _p: {"status": "unchanged", "message": "Token 仍有效"},
                daily_runner_fn=lambda *a, **kw: {
                    "state": "complete",
                    "counts": {"processedPosts": 0, "candidatePhotos": 0, "skippedPosts": 2, "failedPosts": 0},
                    "message": "沒有新貼文",
                },
                reel_discover_fn=lambda *a, **kw: {
                    "state": "complete",
                    "reels": [],
                    "latestPublishedAt": "2026-12-15T20:00:00+08:00",
                },
                cleanup_fn=lambda _r: called.__setitem__("cleanup", called["cleanup"] + 1) or {},
                sync_yt_fn=lambda _r: called.__setitem__("sync_yt", 1) or {},
                firebase_sync_fn=lambda _r: called.__setitem__("fb_sync", 1) or {},
                git_publish_fn=lambda _r, _d: called.__setitem__("git", 1) or {"pushed": False, "message": "無變更"},
            )
            self.assertEqual(summary["state"], "complete")
            self.assertEqual(called["cleanup"], 1)  # cleanup checks downloads/media safely when nothing is pending
            self.assertEqual(called["sync_yt"], 0)
            self.assertEqual(called["fb_sync"], 0)
            self.assertTrue((root / "data/runs/auto-daily-latest.txt").is_file())
            self.assertTrue((root / "data/runs/auto-daily-latest.json").is_file())

    def test_auto_daily_success_advances_watermarks_cleans_and_syncs_online(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / ".env").write_text("FB_ACCESS_TOKEN=dummy\n", encoding="utf-8")
            daily_watermark.save_auto_state(root, {
                "lastPhotoPublishedAt": "2026-12-15T20:00:00+08:00",
                "lastReelPublishedAt": "2026-12-15T20:00:00+08:00",
                "pendingReels": [],
            })
            events = []
            summary = auto_daily_bot.run_auto_daily(
                root,
                token_exchange_fn=lambda _p: {"status": "exchanged", "message": "已自動續期 60 天"},
                daily_runner_fn=lambda *a, **kw: (
                    self.assertEqual(kw.get("since_timestamp"), "2026-12-15T20:00:00+08:00"),
                    {
                        "state": "complete",
                        "counts": {"processedPosts": 1, "candidatePhotos": 3, "skippedPosts": 1, "failedPosts": 0},
                        "latestPublishedAt": "2026-12-16T11:20:00+08:00",
                        "message": "完成",
                    },
                )[1],
                reel_discover_fn=lambda *a, **kw: {
                    "state": "complete",
                    "reels": [{
                        "reelId": "201",
                        "sourceUrl": "https://www.facebook.com/reel/201",
                        "publishedAt": "2026-12-16T15:00:00+08:00",
                        "publishedDate": "2026/12/16",
                    }],
                    "latestPublishedAt": "2026-12-16T15:00:00+08:00",
                },
                pipeline_runner_fn=lambda url, **kw: (
                    events.append(("pipeline", url)),
                    {"youtubeUrl": "https://youtu.be/NEW201", "publishedDate": "2026/12/16", "duration": "0:32"},
                )[1],
                cleanup_fn=lambda _r: (events.append(("cleanup",)), {"removedDownloads": ["a.mp4"], "removedMedia": [], "freedMB": "10.0 MB"})[1],
                sync_yt_fn=lambda _r: (events.append(("sync_yt",)), {"ok": True, "message": "已更新 478 部"})[1],
                firebase_sync_fn=lambda _r: (events.append(("fb_sync",)), {"ok": True, "message": "已同步 3 張"})[1],
                git_publish_fn=lambda _r, _d: (events.append(("git_publish",)), {"pushed": True, "files": ["public/index.html"], "message": "已推送"})[1],
            )
            self.assertEqual(summary["state"], "complete")
            self.assertEqual(len(summary["reels"]["uploaded"]), 1)
            self.assertEqual(events, [
                ("pipeline", "https://www.facebook.com/reel/201"),
                ("cleanup",),
                ("sync_yt",),
                ("fb_sync",),
                ("git_publish",),
            ])
            st = daily_watermark.load_auto_state(root)
            self.assertEqual(st["lastPhotoPublishedAt"], "2026-12-16T11:20:00+08:00")
            self.assertEqual(st["lastReelPublishedAt"], "2026-12-16T15:00:00+08:00")
            self.assertEqual(st["pendingReels"], [])

    def test_yt_quota_exceeded_preserves_files_and_retries_next_day(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / ".env").write_text("FB_ACCESS_TOKEN=dummy\n", encoding="utf-8")
            daily_watermark.save_auto_state(root, {
                "lastPhotoPublishedAt": "2026-12-15T20:00:00+08:00",
                "lastReelPublishedAt": "2026-12-15T20:00:00+08:00",
                "pendingReels": [],
            })
            cleanup_calls = []

            def fail_quota(url, **kw):
                raise upload_youtube.UploadError("YouTube 影片上傳失敗：merged-candidate.mp4 (HTTP 400)")

            day1 = auto_daily_bot.run_auto_daily(
                root,
                token_exchange_fn=lambda _p: {"status": "unchanged", "message": "有效"},
                daily_runner_fn=lambda *a, **kw: {"state": "complete", "counts": {"processedPosts": 0, "candidatePhotos": 0, "skippedPosts": 0, "failedPosts": 0}},
                reel_discover_fn=lambda *a, **kw: {
                    "state": "complete",
                    "reels": [{
                        "reelId": "301",
                        "sourceUrl": "https://www.facebook.com/reel/301",
                        "publishedAt": "2026-12-16T12:00:00+08:00",
                        "publishedDate": "2026/12/16",
                    }],
                    "latestPublishedAt": "2026-12-16T12:00:00+08:00",
                },
                pipeline_runner_fn=fail_quota,
                cleanup_fn=lambda _r: cleanup_calls.append(True) or {},
                git_publish_fn=lambda _r, _d: {"pushed": False, "files": [], "message": "無變更"},
            )
            self.assertEqual(day1["state"], "partial")
            self.assertTrue(day1["cleanup"]["skipped"])
            self.assertEqual(cleanup_calls, [])
            st1 = daily_watermark.load_auto_state(root)
            self.assertEqual(len(st1["pendingReels"]), 1)
            self.assertEqual(st1["pendingReels"][0]["reelId"], "301")

            # Next day: discovery returns no new reels, retry pending 301 -> succeeds and runs cleanup!
            day2 = auto_daily_bot.run_auto_daily(
                root,
                token_exchange_fn=lambda _p: {"status": "unchanged", "message": "有效"},
                daily_runner_fn=lambda *a, **kw: {"state": "complete", "counts": {"processedPosts": 0, "candidatePhotos": 0, "skippedPosts": 0, "failedPosts": 0}},
                reel_discover_fn=lambda *a, **kw: {"state": "complete", "reels": [], "latestPublishedAt": None},
                pipeline_runner_fn=lambda url, **kw: {"youtubeUrl": "https://youtu.be/RETRY301", "publishedDate": "2026/12/16", "duration": "0:20"},
                cleanup_fn=lambda _r: cleanup_calls.append(True) or {"removedDownloads": ["301.mp4"], "removedMedia": [], "freedMB": "15.0 MB"},
                sync_yt_fn=lambda _r: {"ok": True, "message": "已同步"},
                git_publish_fn=lambda _r, _d: {"pushed": True, "files": ["public/index.html"], "message": "已推送"},
            )
            self.assertEqual(day2["state"], "complete")
            self.assertFalse(day2["cleanup"]["skipped"])
            self.assertEqual(len(cleanup_calls), 1)
            self.assertEqual(daily_watermark.load_auto_state(root)["pendingReels"], [])

    def test_expired_token_and_no_match_reel_handling(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / ".env").write_text("FB_ACCESS_TOKEN=expired\n", encoding="utf-8")
            daily_watermark.save_auto_state(root, {
                "lastPhotoPublishedAt": "2026-12-15T20:00:00+08:00",
                "lastReelPublishedAt": "2026-12-15T20:00:00+08:00",
                "pendingReels": [],
            })

            def raise_expired(_p):
                raise facebook_token.TokenError("expired")

            summary = auto_daily_bot.run_auto_daily(
                root,
                token_exchange_fn=raise_expired,
                daily_runner_fn=lambda *a, **kw: {"state": "blocked", "reason": "credentials", "message": "FB 權杖過期", "counts": {}},
                reel_discover_fn=lambda *a, **kw: {
                    "state": "complete",
                    "reels": [{
                        "reelId": "401",
                        "sourceUrl": "https://www.facebook.com/reel/401",
                        "publishedAt": "2026-12-16T09:00:00+08:00",
                        "publishedDate": "2026/12/16",
                    }],
                    "latestPublishedAt": "2026-12-16T09:00:00+08:00",
                },
                pipeline_runner_fn=lambda url, **kw: (_ for _ in ()).throw(ValueError("沒有可匯出的候選時間片段")),
                cleanup_fn=lambda _r: {"removedDownloads": [], "removedMedia": [], "freedMB": "0.0 MB"},
                git_publish_fn=lambda _r, _d: {"pushed": False, "files": [], "message": "無變更"},
            )
            self.assertEqual(summary["token"]["state"], "expired")
            self.assertEqual(len(summary["reels"]["noMatch"]), 1)
            self.assertEqual(summary["reels"]["pending"], [])
            # Photo watermark must NOT advance when photo run was blocked
            st = daily_watermark.load_auto_state(root)
            self.assertEqual(st["lastPhotoPublishedAt"], "2026-12-15T20:00:00+08:00")
            # Reel watermark DOES advance for no_match so it isn't retried forever
            self.assertEqual(st["lastReelPublishedAt"], "2026-12-16T09:00:00+08:00")

    def test_daily_since_timestamp_filters_older_and_records_latest(self):
        class StubEngine:
            def __init__(self, _models):
                pass

            def describe_file(self, _path):
                return [[1.0, 0.0]]

            def describe_bytes(self, content):
                return [[1.0, 0.0]] if b"candidate" in content else [[0.0, 1.0]]

        class StubResponse:
            def __init__(self, payload, content_type="application/json"):
                self._body = payload if isinstance(payload, bytes) else json.dumps(payload).encode("utf-8")
                self.headers = {"Content-Type": content_type}

            def read(self, size=-1):
                if size is None or size < 0:
                    data, self._body = self._body, b""
                    return data
                data, self._body = self._body[:size], self._body[size:]
                return data

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        jpeg_header = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00\xff\xd9"

        def fake_http(request, timeout=30):
            parts = urlsplit(request.full_url)
            if parts.hostname == "graph.facebook.com":
                if "page_story_id" in parts.query:
                    pid = parts.path.rsplit("/", 1)[1]
                    return StubResponse({"id": pid, "page_story_id": f"42_{pid}"})
                if parts.path.endswith("/42_100"):
                    return StubResponse({
                        "id": "42_100",
                        "from": {"id": "42"},
                        "created_time": "2026-12-15T10:00:00+08:00",
                        "permalink_url": "https://www.facebook.com/photo/?fbid=100",
                        "attachments": {"data": [{"type": "photo", "target": {"id": "100"}, "media": {"image": {"src": "https://scontent.fbcdn.net/100-large.jpg", "width": 200, "height": 100}}}]},
                    })
                if parts.path.endswith("/42_101"):
                    return StubResponse({
                        "id": "42_101",
                        "from": {"id": "42"},
                        "created_time": "2026-12-16T10:00:00+08:00",
                        "permalink_url": "https://www.facebook.com/photo/?fbid=101",
                        "attachments": {"data": [{"type": "photo", "target": {"id": "101"}, "media": {"image": {"src": "https://scontent.fbcdn.net/101-large.jpg", "width": 200, "height": 100}}}]},
                    })
                pid = parts.path.rsplit("/", 1)[1]
                return StubResponse({"id": pid, "images": [{"width": 200, "height": 100, "source": f"https://scontent.fbcdn.net/{pid}-large.jpg"}]})
            return StubResponse(jpeg_header + b"candidate", "image/jpeg")

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            (root / "data/reference-child").mkdir(parents=True)
            (root / "data/reference-child/ref.jpg").write_bytes(jpeg_header + b"reference")
            (root / "data/models").mkdir()
            for name in recognize.MODEL_NAMES:
                (root / "data/models" / name).write_bytes(b"model" * 1024)
            (root / "config").mkdir()
            (root / "config/job.json").write_text(json.dumps({"version": 1, "browserProfile": "data/browser-profile", "autoLike": False}), encoding="utf-8")
            discovery_path = root / "discovery.json"
            discovery_path.write_text(json.dumps({
                "version": 1,
                "capturedAt": "2026-12-16T11:00:00+08:00",
                "state": "complete",
                "posts": [
                    {"kind": "photos", "photoId": "100", "sourceUrl": "https://www.facebook.com/photo/?fbid=100"},
                    {"kind": "photos", "photoId": "101", "sourceUrl": "https://www.facebook.com/photo/?fbid=101"},
                ],
                "skippedVideos": 0,
            }), encoding="utf-8")

            with mock.patch.dict(os.environ, {"FB_ACCESS_TOKEN": "TEST-TOKEN", "FB_PAGE_ID": "42", "FB_GRAPH_VERSION": "v24.0"}, clear=True), \
                 mock.patch.object(recognize, "FaceEngine", StubEngine), \
                 mock.patch.object(facebook, "urlopen", side_effect=fake_http):
                report = daily.run_daily(
                    root,
                    discovery_file=discovery_path,
                    simulate=True,
                    since_timestamp="2026-12-15T10:00:00+08:00",
                )

            self.assertEqual(report["state"], "complete", report)
            self.assertEqual(report["sinceTimestamp"], "2026-12-15T10:00:00+08:00")
            self.assertEqual(report["latestPublishedAt"], "2026-12-16T10:00:00+08:00")
            self.assertEqual(report["counts"]["processedPosts"], 1)

    def test_daily_dry_run_makes_no_disk_mutations(self):
        class StubEngine:
            def __init__(self, _models):
                pass

            def describe_file(self, _path):
                return [[1.0, 0.0]]

            def describe_bytes(self, _content):
                return [[0.0, 1.0]]

        class StubResponse:
            def __init__(self, payload, content_type="application/json"):
                self._body = payload if isinstance(payload, bytes) else json.dumps(payload).encode("utf-8")
                self.headers = {"Content-Type": content_type}

            def read(self, size=-1):
                if size is None or size < 0:
                    data, self._body = self._body, b""
                    return data
                data, self._body = self._body[:size], self._body[size:]
                return data

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        jpeg_header = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00\xff\xd9"

        def fake_http(request, timeout=30):
            parts = urlsplit(request.full_url)
            if "page_story_id" in parts.query:
                return StubResponse({"id": "101", "page_story_id": "42_101"})
            return StubResponse({
                "id": "42_101",
                "from": {"id": "42"},
                "created_time": "2026-12-16T10:00:00+08:00",
                "permalink_url": "https://www.facebook.com/photo/?fbid=101",
                "attachments": {"data": [{"type": "photo", "target": {"id": "101"}, "media": {"image": {"src": "https://scontent.fbcdn.net/101-large.jpg", "width": 200, "height": 100}}}]},
            })

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            (root / "data/reference-child").mkdir(parents=True)
            (root / "data/reference-child/ref.jpg").write_bytes(jpeg_header + b"reference")
            (root / "data/models").mkdir()
            for name in recognize.MODEL_NAMES:
                (root / "data/models" / name).write_bytes(b"model" * 1024)
            (root / "config").mkdir()
            (root / "config/job.json").write_text(json.dumps({"version": 1, "browserProfile": "data/browser-profile", "autoLike": False}), encoding="utf-8")
            discovery_path = root / "discovery.json"
            discovery_path.write_text(json.dumps({
                "version": 1,
                "capturedAt": "2026-12-16T11:00:00+08:00",
                "state": "complete",
                "posts": [{"kind": "photos", "photoId": "101", "sourceUrl": "https://www.facebook.com/photo/?fbid=101"}],
                "skippedVideos": 0,
            }), encoding="utf-8")

            with mock.patch.dict(os.environ, {"FB_ACCESS_TOKEN": "TEST-TOKEN", "FB_PAGE_ID": "42", "FB_GRAPH_VERSION": "v24.0"}, clear=True), \
                 mock.patch.object(recognize, "FaceEngine", StubEngine), \
                 mock.patch.object(facebook, "urlopen", side_effect=fake_http):
                report = daily.run_daily(
                    root,
                    discovery_file=discovery_path,
                    since_timestamp="2026-12-15T10:00:00+08:00",
                    dry_run=True,
                )

            self.assertEqual(report["state"], "complete")
            self.assertEqual(report["counts"]["processedPosts"], 1)
            self.assertEqual(report["latestPublishedAt"], "2026-12-16T10:00:00+08:00")
            self.assertFalse((root / "data/manifest.json").exists())
            self.assertFalse((root / "data/daily-state.json").exists())
            self.assertFalse((root / "data/runs").exists())

    def test_auto_daily_dry_run_emits_progress_and_uses_readonly_token_status(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / ".env").write_text("FB_ACCESS_TOKEN=valid\n", encoding="utf-8")
            daily_watermark.save_auto_state(root, {
                "lastPhotoPublishedAt": "2026-12-15T20:00:00+08:00",
                "lastReelPublishedAt": "2026-12-15T20:00:00+08:00",
                "pendingReels": [],
            })
            progress_logs = []
            daily_kwargs = {}

            def fake_daily(*args, **kwargs):
                daily_kwargs.update(kwargs)
                return {
                    "state": "complete",
                    "counts": {"processedPosts": 1, "candidatePhotos": 0, "skippedPosts": 0, "failedPosts": 0},
                    "latestPublishedAt": "2026-12-16T10:00:00+08:00",
                    "message": "每日照片檢查完成。",
                }

            with mock.patch.object(facebook_token, "status", return_value={"state": "valid", "expiresAt": "2027-02-01T00:00:00+08:00", "message": "Token 有效（唯讀檢查）"}) as mock_status, \
                 mock.patch.object(facebook_token, "exchange") as mock_exchange:
                summary = auto_daily_bot.run_auto_daily(
                    root,
                    dry_run=True,
                    daily_runner_fn=fake_daily,
                    reel_discover_fn=lambda *a, **kw: {"state": "complete", "reels": [], "latestPublishedAt": None},
                    progress_fn=progress_logs.append,
                )

            mock_status.assert_called_once()
            mock_exchange.assert_not_called()
            self.assertTrue(daily_kwargs.get("dry_run"))
            self.assertEqual(summary["token"]["message"], "Token 有效（唯讀檢查）")
            self.assertIn("試跑模式未寫入相簿", summary["photos"]["message"])
            self.assertTrue(any("[1/6]" in line for line in progress_logs))
            self.assertTrue(any("[6/6]" in line for line in progress_logs))
            self.assertFalse((root / "data/runs/auto-daily-latest.json").exists())

    def test_discover_reels_date_fallback_chain_graph_and_browser(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "public").mkdir(parents=True)
            (root / "public/index.html").write_text("", encoding="utf-8")

            # 1) yt-dlp returns None -> falls back to Graph API
            res_graph = discover_reels.discover_new_reels(
                root,
                since_timestamp="2026-12-15T00:00:00+08:00",
                browser_discover_fn=lambda _r, _s: {
                    "state": "complete",
                    "reels": [{"reelId": "1955323239166057", "sourceUrl": "https://www.facebook.com/reel/1955323239166057"}],
                },
                metadata_probe_fn=lambda _u: {"publishedAt": None, "publishedDate": None},
                graph_probe_fn=lambda rid: {
                    "publishedAt": "2026-12-16T08:30:00+08:00",
                    "publishedDate": "2026/12/16",
                } if rid == "1955323239166057" else None,
                browser_probe_fn=lambda _u: self.fail("browser fallback should not be called when Graph API succeeds"),
            )
            self.assertEqual(len(res_graph["reels"]), 1)
            self.assertEqual(res_graph["reels"][0]["publishedDate"], "2026/12/16")
            self.assertEqual(res_graph["reels"][0]["publishedAt"], "2026-12-16T08:30:00+08:00")

            # 2) yt-dlp and Graph API both return None -> falls back to Playwright inspect-reel
            res_browser = discover_reels.discover_new_reels(
                root,
                since_timestamp="2026-12-15T00:00:00+08:00",
                browser_discover_fn=lambda _r, _s: {
                    "state": "complete",
                    "reels": [{"reelId": "1955323239166057", "sourceUrl": "https://www.facebook.com/reel/1955323239166057"}],
                },
                metadata_probe_fn=lambda _u: {"publishedAt": None, "publishedDate": None},
                graph_probe_fn=lambda _rid: None,
                browser_probe_fn=lambda _u: {
                    "publishedAt": "2026-12-16T19:45:00+08:00",
                    "publishedDate": "2026/12/16",
                },
            )
            self.assertEqual(len(res_browser["reels"]), 1)
            self.assertEqual(res_browser["reels"][0]["publishedDate"], "2026/12/16")
            self.assertEqual(res_browser["reels"][0]["publishedAt"], "2026-12-16T19:45:00+08:00")

    def test_format_daily_summary_accepts_cleanup_videos_int_counts(self):
        summary = {
            "finishedAt": "2026-12-16T22:59:00+08:00",
            "state": "complete",
            "token": {"state": "ok", "message": "FB Token 有效"},
            "photos": {"since": "2026-12-15T20:00:00+08:00", "state": "complete", "processedPosts": 0, "candidatePhotos": 0, "skippedPosts": 0, "message": ""},
            "reels": {"since": "2026-12-15T20:00:00+08:00", "discoveredCount": 0, "uploaded": [], "noMatch": [], "pending": []},
            "cleanup": {
                "skipped": False,
                "removedDownloads": 2,
                "removedMediaMp4s": 1,
                "removedClipBatches": 1,
                "freedFormatted": "12.5 MB",
            },
            "deploy": {
                "ytPlaylist": {"message": "無新影片需更新"},
                "firebaseSync": {"message": "無新照片需同步"},
                "gitPublish": {"message": "沒有需要推送的網站檔案變更"},
            },
            "watermarks": {"lastPhotoPublishedAt": "2026-12-15T20:00:00+08:00", "lastReelPublishedAt": "2026-12-15T20:00:00+08:00"},
            "errors": [],
        }
        text = auto_daily_bot.format_daily_summary(summary)
        self.assertIn("刪除下載 2 檔、原片 1 檔、剪輯批次 1 個、釋放 12.5 MB", text)

    def test_send_gmail_least_privilege_scope_and_non_interactive_guard(self):
        import base64
        self.assertEqual(send_gmail.SCOPES, ("https://www.googleapis.com/auth/gmail.send",))

        sent_payloads = []

        class StubSend:
            def __init__(self, body):
                self._body = body

            def execute(self):
                sent_payloads.append(self._body)
                return {"id": "msg-123"}

        class StubMessages:
            def send(self, userId, body):
                assert userId == "me"
                return StubSend(body)

        class StubUsers:
            def messages(self):
                return StubMessages()

        class StubGmail:
            def users(self):
                return StubUsers()

        res = send_gmail.send_email(
            "eggttball@muse.ai",
            "[SunnyEgg 每日摘要] 2026-12-17",
            "測試摘要內容",
            gmail_client=StubGmail(),
        )
        self.assertTrue(res["ok"])
        self.assertEqual(res["messageId"], "msg-123")
        raw_bytes = base64.urlsafe_b64decode(sent_payloads[0]["raw"])
        self.assertIn(b"To: eggttball@muse.ai", raw_bytes)

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "data").mkdir(parents=True)
            (root / "data/youtube-client-secret.json").write_text('{"installed":{"client_id":"x"}}', encoding="utf-8")
            with self.assertRaises(send_gmail.GmailError):
                send_gmail.send_email(
                    "eggttball@muse.ai",
                    "test",
                    "body",
                    root=root,
                    interactive=False,
                )

    def test_auto_daily_bot_notifies_muse_on_real_run_and_skips_dry_run(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            daily_watermark.save_auto_state(root, {
                "lastPhotoPublishedAt": "2026-12-16T20:00:00+08:00",
                "lastReelPublishedAt": "2026-12-16T20:00:00+08:00",
                "pendingReels": [],
            })
            sent = []
            dry = auto_daily_bot.run_auto_daily(
                root,
                dry_run=True,
                skip_token_check=True,
                daily_runner_fn=lambda *a, **kw: {"state": "complete", "counts": {"processedPosts": 0, "candidatePhotos": 0, "skippedPosts": 0, "failedPosts": 0}},
                reel_discover_fn=lambda *a, **kw: {"state": "complete", "reels": [], "latestPublishedAt": None},
                notify_fn=lambda to, subj, body: sent.append((to, subj, body)) or {"ok": True},
            )
            self.assertEqual(dry["notify"]["state"], "skipped")
            self.assertEqual(sent, [])

            real = auto_daily_bot.run_auto_daily(
                root,
                dry_run=False,
                skip_token_check=True,
                skip_deploy=True,
                daily_runner_fn=lambda *a, **kw: {"state": "complete", "counts": {"processedPosts": 0, "candidatePhotos": 0, "skippedPosts": 0, "failedPosts": 0}},
                reel_discover_fn=lambda *a, **kw: {"state": "complete", "reels": [], "latestPublishedAt": None},
                cleanup_fn=lambda _r: {"removedDownloads": 0, "removedMediaMp4s": 0, "removedClipBatches": 0, "freedFormatted": "0.0 MB"},
                notify_fn=lambda to, subj, body: sent.append((to, subj, body)) or {"ok": True, "messageId": "m1"},
            )
            self.assertEqual(real["notify"]["state"], "sent")
            self.assertEqual(len(sent), 1)
            self.assertEqual(sent[0][0], "eggttball@muse.ai")
            self.assertIn("[SunnyEgg 每日摘要]", sent[0][1])


if __name__ == "__main__":
    unittest.main()
