from datetime import date
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import unittest

SCRIPT_DIR = Path(__file__).resolve().parents[1] / "scripts"
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import reel_pipeline
import recognize as recognize_module

MP4 = b"\x00\x00\x00\x18ftypisom\x00\x00\x00\x00isommp42"
PNG_HEADER = b"\x89PNG\r\n\x1a\n"

SAMPLE_INDEX = """<!doctype html>
<html lang="zh-Hant">
  <body>
    <main>
      <section id="featured-reel" class="featured-reel" aria-labelledby="featured-reel-title">
        <div class="section-heading featured-reel-heading">
          <div><h2 id="featured-reel-title">影片回顧</h2></div>
        </div>
        <h3 class="featured-reel-month">2026 年 12 月</h3>
        <div class="featured-reel-grid">
          <article class="featured-reel-link">
            <a class="featured-reel-card-edit" href="https://www.facebook.com/reel/1719882782823695" target="_blank" rel="noopener noreferrer" aria-label="觀看剪輯版影片"></a>
            <span class="featured-reel-image">
              <img src="/videos/reel-preview-1719882782823695.png" alt="Facebook Reel 手動截圖">
              <span class="featured-reel-play" aria-hidden="true">▶</span>
            </span>
            <span class="featured-reel-caption"><time class="featured-reel-date" datetime="2026-12-05">2026年12月5日</time><span class="featured-reel-details"><span class="featured-reel-time">3:17</span><span class="featured-reel-actions"><a class="featured-reel-watch" href="https://www.facebook.com/reel/1719882782823695" target="_blank" rel="noopener noreferrer">在 FB 觀看 <span aria-hidden="true">↗</span></a></span></span></span>
          </article>
        </div>
        <h3 class="featured-reel-month">2026 年 10 月</h3>
        <div class="featured-reel-grid">
          <article class="featured-reel-link">
            <a class="featured-reel-card-edit" href="https://www.facebook.com/reel/1058278247033893" target="_blank" rel="noopener noreferrer" aria-label="觀看剪輯版影片"></a>
            <span class="featured-reel-image">
              <img src="/videos/reel-preview-1058278247033893.png" alt="Facebook Reel 手動截圖">
              <span class="featured-reel-play" aria-hidden="true">▶</span>
            </span>
            <span class="featured-reel-caption"><time class="featured-reel-date" datetime="2026-10-02">2026年10月2日</time><span class="featured-reel-details"><span class="featured-reel-time">0:29</span><span class="featured-reel-actions"><a class="featured-reel-watch" href="https://www.facebook.com/reel/1058278247033893" target="_blank" rel="noopener noreferrer">在 FB 觀看 <span aria-hidden="true">↗</span></a></span></span></span>
          </article>
        </div>
      </section>
    </main>
  </body>
</html>
"""


class ReelPipelineTests(unittest.TestCase):
    def test_normalize_reel_url_accepts_reel_with_query_and_rejects_non_reel(self):
        url, reel_id = reel_pipeline.normalize_reel_url("https://www.facebook.com/reel/1719882782823695/?s=single_unit")
        self.assertEqual(url, "https://www.facebook.com/reel/1719882782823695")
        self.assertEqual(reel_id, "1719882782823695")
        with self.assertRaises(Exception):
            reel_pipeline.normalize_reel_url("https://www.facebook.com/watch/?v=123456")

    def test_windows_or_wsl_path_to_linux_converts_unc_and_drive_paths(self):
        self.assertEqual(
            reel_pipeline.windows_or_wsl_path_to_linux(r"\\wsl.localhost\Ubuntu\home\eggttball\video.mp4"),
            Path("/home/eggttball/video.mp4"),
        )
        self.assertEqual(
            reel_pipeline.windows_or_wsl_path_to_linux(r"C:\Users\eggtt\Videos\reel.mp4"),
            Path("/mnt/c/Users/eggtt/Videos/reel.mp4"),
        )
        self.assertEqual(
            reel_pipeline.windows_or_wsl_path_to_linux("clip.mp4", fallback_dir=Path("/tmp/dl")),
            Path("/tmp/dl/clip.mp4"),
        )

    def test_resolve_published_date_uses_taipei_timezone_and_prompts_when_missing(self):
        # 2026-12-05T17:00:00Z == 2026-12-06T01:00:00+08:00
        d, iso = reel_pipeline.resolve_published_date(timestamp="1796490000")
        self.assertEqual(d, date(2026, 12, 6))
        self.assertIn("+08:00", iso)

        d_name, _ = reel_pipeline.resolve_published_date(downloaded_path=Path("/tmp/Facebook_20261205_1719882782823695.mp4"))
        self.assertEqual(d_name, date(2026, 12, 5))

        answers = iter(["invalid", "2026/08/08"])
        d_prompt, _ = reel_pipeline.resolve_published_date(prompt_fn=lambda _: next(answers))
        self.assertEqual(d_prompt, date(2026, 8, 8))

    def test_select_longest_clip_and_format_duration(self):
        clips = [
            {"id": "1", "path": "clips/batch-1/candidate-001.mp4", "start": 0.0, "end": 4.2},
            {"id": "2", "path": "clips/batch-1/candidate-002.mp4", "start": 10.0, "end": 25.4},
            {"id": "3", "path": "clips/batch-1/candidate-003.mp4", "start": 30.0, "end": 32.1},
        ]
        longest = reel_pipeline.select_longest_clip(clips)
        self.assertEqual(longest["path"], "clips/batch-1/candidate-002.mp4")
        self.assertEqual(reel_pipeline.format_duration(197), "3:17")
        self.assertEqual(reel_pipeline.format_duration(25), "0:25")
        self.assertEqual(reel_pipeline.format_duration(3665), "1:01:05")

    def test_update_index_html_updates_existing_card_without_touching_fb_watch_link(self):
        yt_url = "https://youtu.be/9Zsok5X-LP4?si=R7HWS_ZG31dB0X3-"
        updated, action = reel_pipeline.update_index_html_text(
            SAMPLE_INDEX, "1719882782823695", yt_url, date(2026, 12, 5), "0:48"
        )
        self.assertEqual(action, "updated")
        self.assertIn(f'<a class="featured-reel-card-edit" href="{yt_url}"', updated)
        self.assertIn('<span class="featured-reel-time">0:48</span>', updated)
        self.assertNotIn('<span class="featured-reel-time">3:17</span>', updated)
        self.assertIn(
            '<a class="featured-reel-watch" href="https://www.facebook.com/reel/1719882782823695"',
            updated,
        )
        self.assertEqual(updated.count("1719882782823695"), 2)

    def test_update_index_html_adds_new_card_in_existing_and_new_month(self):
        yt_url = "https://youtu.be/NEW_CLIP_1"
        updated, action = reel_pipeline.update_index_html_text(
            SAMPLE_INDEX, "888877776666", yt_url, date(2026, 12, 8), "1:05"
        )
        self.assertEqual(action, "added")
        self.assertLess(updated.index("888877776666"), updated.index("1719882782823695"))
        self.assertIn('datetime="2026-12-08">2026年12月8日', updated)
        self.assertIn('featured-reel-time">1:05', updated)
        self.assertIn('src="/videos/reel-preview-888877776666.png"', updated)

        updated_nov, action_nov = reel_pipeline.update_index_html_text(
            updated, "555544443333", "https://youtu.be/NOV_CLIP", date(2026, 11, 15), "0:42"
        )
        self.assertEqual(action_nov, "added")
        self.assertIn('<h3 class="featured-reel-month">2026 年 11 月</h3>', updated_nov)
        self.assertLess(updated_nov.index("2026 年 12 月"), updated_nov.index("2026 年 11 月"))
        self.assertLess(updated_nov.index("2026 年 11 月"), updated_nov.index("2026 年 10 月"))

    def test_ensure_gitignore_preview_is_idempotent(self):
        with tempfile.TemporaryDirectory() as folder:
            gi = Path(folder) / ".gitignore"
            gi.write_text("/data/videos/*\n!/data/videos/reel-preview-1719882782823695.png\n!/data/media/\n", encoding="utf-8")
            self.assertTrue(reel_pipeline.ensure_gitignore_preview(gi, "999888777"))
            self.assertFalse(reel_pipeline.ensure_gitignore_preview(gi, "999888777"))
            lines = gi.read_text(encoding="utf-8").splitlines()
            self.assertEqual(
                lines,
                [
                    "/data/videos/*",
                    "!/data/videos/reel-preview-1719882782823695.png",
                    "!/data/videos/reel-preview-999888777.png",
                    "!/data/media/",
                ],
            )

    def test_run_pipeline_existing_and_new_reel_end_to_end_offline(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "public").mkdir()
            (root / "data/videos").mkdir(parents=True)
            (root / "data/clips/batch-abc").mkdir(parents=True)
            (root / "public/index.html").write_text(SAMPLE_INDEX, encoding="utf-8")
            (root / ".gitignore").write_text("/data/videos/*\n!/data/videos/reel-preview-1719882782823695.png\n", encoding="utf-8")
            dl_dir = root / "downloads"
            dl_dir.mkdir()
            mp4 = dl_dir / "Facebook_20261205_1719882782823695.mp4"
            mp4.write_bytes(MP4)
            for name in ("candidate-001.mp4", "candidate-002.mp4", "candidate-003.mp4"):
                (root / "data/clips/batch-abc" / name).write_bytes(MP4)

            uploaded = []

            def fake_downloader(url, reel_id, **kwargs):
                return {"file": mp4, "upload_date": "20261205", "timestamp": None, "release_timestamp": None}

            def fake_importer(r, kind, source_url, files, published_at=None):
                return {"id": "post-5347c4e8aaef473c8d47bf73bbce3553"}

            def fake_recognizer(r, **kwargs):
                self.assertEqual(kwargs.get("threshold"), 0.75)
                self.assertEqual(kwargs.get("sample_interval"), 0.1)
                self.assertEqual(kwargs.get("padding"), 0.02)
                self.assertEqual(kwargs.get("gap"), 5.0)
                self.assertEqual(kwargs.get("video_engine"), "smart")
                self.assertEqual(kwargs.get("enable_reid"), True)
                cover = kwargs["cover_output"]
                cover.parent.mkdir(parents=True, exist_ok=True)
                cover.write_bytes(PNG_HEADER + b"cover-bytes")
                return 1

            def fake_clipper(r, post_id):
                return [
                    {"id": "c0", "path": "clips/batch-abc/candidate-000.mp4", "start": 0.0, "end": 2.5},
                    {"id": "c1", "path": "clips/batch-abc/candidate-001.mp4", "start": 3.0, "end": 8.0},
                    {"id": "c2", "path": "clips/batch-abc/candidate-002.mp4", "start": 10.0, "end": 18.0},
                    {"id": "c3", "path": "clips/batch-abc/candidate-003.mp4", "start": 20.0, "end": 52.0},
                ]

            def fake_merger(paths, output_path):
                self.assertEqual([p.name for p in paths], ["candidate-001.mp4", "candidate-002.mp4", "candidate-003.mp4"])
                output_path.write_bytes(MP4)
                return output_path

            def fake_uploader(clip_path, playlist_id, pub_date_str):
                uploaded.append((clip_path.name, playlist_id, pub_date_str))
                return {"url": "https://youtu.be/9Zsok5X-LP4?si=R7HWS_ZG31dB0X3-"}

            # 1) Existing reel: updates YT link only, does not write new preview or modify .gitignore
            progress_logs = []
            res1 = reel_pipeline.run_pipeline(
                "https://www.facebook.com/reel/1719882782823695",
                root=root,
                download_dir=dl_dir,
                downloader=fake_downloader,
                importer=fake_importer,
                recognizer=fake_recognizer,
                clipper=fake_clipper,
                merger=fake_merger,
                uploader=fake_uploader,
                progress_fn=progress_logs.append,
            )
            self.assertEqual(res1["indexAction"], "updated")
            self.assertEqual(res1["selectedClipCount"], 3)
            self.assertEqual(uploaded, [("merged-candidate.mp4", "PLMPYgKsLDG7w", "2026/12/05")])
            self.assertFalse((root / "data/videos/reel-preview-1719882782823695.png").exists())
            html_after_update = (root / "public/index.html").read_text(encoding="utf-8")
            self.assertIn('<span class="featured-reel-time">0:45</span>', html_after_update)
            self.assertNotIn('<span class="featured-reel-time">3:17</span>', html_after_update)
            for tag in ("[1/6]", "[2/6]", "[3/6]", "[4/6]", "[5/6]", "[6/6]"):
                self.assertTrue(any(tag in msg for msg in progress_logs), f"missing {tag} in {progress_logs}")

            # 2) Brand-new reel: installs 386x684 cover, updates .gitignore, adds new card
            res2 = reel_pipeline.run_pipeline(
                "https://www.facebook.com/reel/222333444555",
                root=root,
                download_dir=dl_dir,
                published_date="2026/08/08",
                downloader=lambda url, rid, **kw: {"file": mp4, "upload_date": None, "timestamp": None, "release_timestamp": None},
                importer=fake_importer,
                recognizer=fake_recognizer,
                clipper=fake_clipper,
                merger=fake_merger,
                uploader=fake_uploader,
                progress_fn=lambda _: None,
            )
            self.assertEqual(res2["indexAction"], "added")
            self.assertTrue((root / "data/videos/reel-preview-222333444555.png").is_file())
            self.assertIn("!/data/videos/reel-preview-222333444555.png", (root / ".gitignore").read_text(encoding="utf-8"))
            html_after = (root / "public/index.html").read_text(encoding="utf-8")
            self.assertIn("2026年8月8日", html_after)
            self.assertIn("0:45", html_after)
            self.assertIn("https://www.facebook.com/reel/222333444555", html_after)

    @unittest.skipUnless(importlib.util.find_spec("cv2") is not None and importlib.util.find_spec("numpy") is not None, "cv2/numpy required")
    def test_save_cover_image_outputs_exact_386x684_png_with_real_opencv(self):
        import cv2
        import numpy as np

        with tempfile.TemporaryDirectory() as folder:
            for width, height, label in ((720, 1280, "portrait"), (1280, 720, "landscape")):
                frame = np.full((height, width, 3), 180, dtype=np.uint8)
                out = Path(folder) / f"{label}.png"
                recognize_module.save_cover_image(cv2, frame, out, width=386, height=684)
                decoded = cv2.imread(str(out))
                self.assertIsNotNone(decoded)
                self.assertEqual(decoded.shape[:2], (684, 386))

    def test_download_reel_captures_stderr_without_dumping_raw_output(self):
        import subprocess
        from unittest.mock import patch

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            fake_ytdlp = root / "yt-dlp"
            fake_ytdlp.write_text("#!/bin/sh\n")
            dl_dir = root / "dl"
            dl_dir.mkdir()
            mp4 = dl_dir / "Facebook_20261205_123456.mp4"
            mp4.write_bytes(MP4)
            captured_kwargs = {}

            def fake_run(argv, **kwargs):
                captured_kwargs.update(kwargs)
                return subprocess.CompletedProcess(
                    argv, 0, stdout=f"SUNNYEGG_META\t{mp4}\t20261205\tNA\tNA\t123456\n"
                )

            with patch.object(reel_pipeline, "find_yt_dlp_executable", return_value=str(fake_ytdlp)):
                result = reel_pipeline.download_reel(
                    "https://www.facebook.com/reel/123456",
                    "123456",
                    download_dir=dl_dir,
                    yt_dlp_path=fake_ytdlp,
                    runner=fake_run,
                )
            self.assertEqual(captured_kwargs.get("stdout"), subprocess.PIPE)
            self.assertEqual(captured_kwargs.get("stderr"), subprocess.PIPE)
            self.assertEqual(result["file"], mp4)

    def test_run_pipeline_skips_download_and_import_when_post_already_exists_in_manifest(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "public").mkdir()
            (root / "data/media/post-existing").mkdir(parents=True)
            (root / "data/clips/batch-existing").mkdir(parents=True)
            (root / "public/index.html").write_text(SAMPLE_INDEX, encoding="utf-8")
            (root / "data/media/post-existing/01.mp4").write_bytes(MP4)
            (root / "data/clips/batch-existing/candidate-001.mp4").write_bytes(MP4)
            manifest = {
                "version": 1,
                "posts": [{
                    "id": "post-existing",
                    "kind": "video",
                    "sourceUrl": "https://www.facebook.com/reel/1719882782823695/",
                    "publishedAt": "2026-12-05T10:00:00+08:00",
                    "assets": [{"id": "asset-1", "type": "video", "path": "media/post-existing/01.mp4", "name": "01.mp4"}],
                }],
            }
            (root / "data/manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

            recognized_posts = []
            progress_logs = []

            res = reel_pipeline.run_pipeline(
                "https://www.facebook.com/reel/1719882782823695",
                root=root,
                download_dir=root / "dl",
                downloader=lambda *a, **kw: self.fail("downloader must not be called for imported reel"),
                importer=lambda *a, **kw: self.fail("importer must not be called for imported reel"),
                recognizer=lambda r, **kw: recognized_posts.append(kw["post_id"]) or 1,
                clipper=lambda r, pid: [{"id": "c1", "path": "clips/batch-existing/candidate-001.mp4", "start": 0.0, "end": 45.0}],
                uploader=lambda clip_path, pid, pub: {"url": "https://youtu.be/REUSED_123"},
                progress_fn=progress_logs.append,
            )
            self.assertEqual(res["postId"], "post-existing")
            self.assertEqual(recognized_posts, ["post-existing"])
            self.assertEqual(res["youtubeUrl"], "https://youtu.be/REUSED_123")
            self.assertTrue(any("略過下載" in msg for msg in progress_logs))
            self.assertTrue(any("略過重複 import" in msg for msg in progress_logs))

    def test_run_pipeline_skips_download_but_imports_when_only_downloaded_mp4_exists(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "public").mkdir()
            (root / "data/clips/batch-dl").mkdir(parents=True)
            (root / "public/index.html").write_text(SAMPLE_INDEX, encoding="utf-8")
            dl_dir = root / "dl"
            dl_dir.mkdir()
            mp4 = dl_dir / "Facebook_20261205_1719882782823695.mp4"
            mp4.write_bytes(MP4)
            (root / "data/clips/batch-dl/candidate-001.mp4").write_bytes(MP4)

            imported = []
            res = reel_pipeline.run_pipeline(
                "https://www.facebook.com/reel/1719882782823695",
                root=root,
                download_dir=dl_dir,
                downloader=lambda *a, **kw: self.fail("downloader must not be called when MP4 exists"),
                importer=lambda r, kind, url, files, published_at=None: imported.append((url, files[0])) or {"id": "post-new"},
                recognizer=lambda r, **kw: 1,
                clipper=lambda r, pid: [{"id": "c1", "path": "clips/batch-dl/candidate-001.mp4", "start": 0.0, "end": 20.0}],
                uploader=lambda clip_path, pid, pub: {"url": "https://youtu.be/FROM_CACHED_MP4"},
                progress_fn=lambda _: None,
            )
            self.assertEqual(res["postId"], "post-new")
            self.assertEqual(len(imported), 1)
            self.assertEqual(imported[0][1], mp4)

    def test_select_clips_longer_than_and_merge_clips_to_single_video(self):
        import subprocess
        from unittest.mock import patch

        clips = [
            {"id": "0", "path": "clips/b/c0.mp4", "start": 0.0, "end": 3.0},
            {"id": "1", "path": "clips/b/c1.mp4", "start": 5.0, "end": 9.5},
            {"id": "2", "path": "clips/b/c2.mp4", "start": 12.0, "end": 19.0},
        ]
        selected = reel_pipeline.select_clips_longer_than(clips, min_seconds=3.0)
        self.assertEqual([c["id"] for c in selected], ["1", "2"])

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            c1 = root / "c1.mp4"
            c2 = root / "c2.mp4"
            c1.write_bytes(MP4)
            c2.write_bytes(MP4)
            out = root / "merged.mp4"
            concat_contents = []

            def fake_run(argv, **kwargs):
                list_path = Path(argv[argv.index("-i") + 1])
                concat_contents.append(list_path.read_text(encoding="utf-8"))
                out.write_bytes(MP4)
                return subprocess.CompletedProcess(argv, 0)

            with patch.object(reel_pipeline.media, "find_ffmpeg", return_value="/usr/bin/ffmpeg"):
                result = reel_pipeline.merge_clips_to_single_video([c1, c2], out, runner=fake_run)
            self.assertEqual(result, out)
            self.assertIn(f"file '{c1.resolve()}'", concat_contents[0])
            self.assertIn(f"file '{c2.resolve()}'", concat_contents[0])

    def test_run_pipeline_reuses_merged_clip_when_already_clipped_and_force_reprocess_reruns(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "public").mkdir()
            (root / "data/media/post-done").mkdir(parents=True)
            (root / "data/clips/batch-done").mkdir(parents=True)
            (root / "public/index.html").write_text(SAMPLE_INDEX, encoding="utf-8")
            (root / "data/media/post-done/01.mp4").write_bytes(MP4)
            (root / "data/clips/batch-done/candidate-001.mp4").write_bytes(MP4)
            (root / "data/clips/batch-done/candidate-002.mp4").write_bytes(MP4)
            (root / "data/clips/batch-done/merged-candidate.mp4").write_bytes(MP4)
            manifest = {
                "version": 1,
                "posts": [{
                    "id": "post-done",
                    "kind": "video",
                    "sourceUrl": "https://www.facebook.com/reel/1719882782823695/",
                    "publishedAt": "2026-12-05T10:00:00+08:00",
                    "assets": [{"id": "asset-1", "type": "video", "path": "media/post-done/01.mp4", "name": "01.mp4"}],
                    "recognition": {"state": "complete", "results": []},
                    "clips": [
                        {"id": "c1", "path": "clips/batch-done/candidate-001.mp4", "start": 0.0, "end": 6.0},
                        {"id": "c2", "path": "clips/batch-done/candidate-002.mp4", "start": 10.0, "end": 22.0},
                    ],
                }],
            }
            (root / "data/manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

            uploaded = []
            logs = []
            res_reused = reel_pipeline.run_pipeline(
                "https://www.facebook.com/reel/1719882782823695",
                root=root,
                download_dir=root / "dl",
                downloader=lambda *a, **kw: self.fail("must not download"),
                importer=lambda *a, **kw: self.fail("must not import"),
                recognizer=lambda *a, **kw: self.fail("must not re-recognize"),
                clipper=lambda *a, **kw: self.fail("must not re-clip"),
                merger=lambda *a, **kw: self.fail("must not re-merge"),
                uploader=lambda clip_path, pid, pub: uploaded.append(clip_path.name) or {"url": "https://youtu.be/REUSED_MERGED"},
                progress_fn=logs.append,
            )
            self.assertEqual(uploaded, ["merged-candidate.mp4"])
            self.assertEqual(res_reused["youtubeUrl"], "https://youtu.be/REUSED_MERGED")
            self.assertTrue(any("略過重新辨識" in msg for msg in logs))
            self.assertTrue(any("略過重新剪輯" in msg for msg in logs))

            # Now force_reprocess=True must re-run recognize, clip, and merge
            reran = []
            (root / "data/clips/batch-re/candidate-001.mp4").parent.mkdir(parents=True)
            (root / "data/clips/batch-re/candidate-001.mp4").write_bytes(MP4)
            (root / "data/clips/batch-re/candidate-002.mp4").write_bytes(MP4)

            def fake_merge(paths, out):
                reran.append("merge")
                out.write_bytes(MP4)
                return out

            reel_pipeline.run_pipeline(
                "https://www.facebook.com/reel/1719882782823695",
                root=root,
                download_dir=root / "dl",
                force_reprocess=True,
                downloader=lambda *a, **kw: self.fail("must not download"),
                importer=lambda *a, **kw: self.fail("must not import"),
                recognizer=lambda *a, **kw: reran.append("recognize") or 1,
                clipper=lambda *a, **kw: reran.append("clip") or [
                    {"id": "n1", "path": "clips/batch-re/candidate-001.mp4", "start": 0.0, "end": 5.0},
                    {"id": "n2", "path": "clips/batch-re/candidate-002.mp4", "start": 8.0, "end": 16.0},
                ],
                merger=fake_merge,
                uploader=lambda clip_path, pid, pub: reran.append("upload") or {"url": "https://youtu.be/FORCE_RERAN"},
                progress_fn=lambda _: None,
            )
            self.assertEqual(reran, ["recognize", "clip", "merge", "upload"])

    def test_find_existing_clipped_video_prefers_merged_candidate_even_for_single_clip(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            batch = root / "data/clips/batch-single"
            batch.mkdir(parents=True)
            (batch / "candidate-001.mp4").write_bytes(MP4)
            (batch / "merged-candidate.mp4").write_bytes(MP4)
            post = {
                "id": "post-single",
                "recognition": {"state": "complete", "results": []},
                "clips": [{"id": "c1", "path": "clips/batch-single/candidate-001.mp4", "start": 0.0, "end": 8.0}],
            }
            found = reel_pipeline.find_existing_clipped_video(root, post)
            self.assertIsNotNone(found)
            self.assertEqual(found[0].name, "merged-candidate.mp4")

    def test_frame_content_score_penalizes_blank_white_and_black_transitions(self):
        import numpy as np
        white_frame = np.full((120, 80, 3), 252, dtype=np.uint8)
        white_frame[10:12, :, :] = 40  # thin transition streaks
        black_frame = np.full((120, 80, 3), 8, dtype=np.uint8)
        rich_frame = np.zeros((120, 80, 3), dtype=np.uint8)
        rich_frame[:60, :, :] = 70
        rich_frame[60:, :, :] = 190

        white_score = reel_pipeline._frame_content_score(white_frame)
        black_score = reel_pipeline._frame_content_score(black_frame)
        rich_score = reel_pipeline._frame_content_score(rich_frame)
        self.assertGreater(rich_score, white_score)
        self.assertGreater(rich_score, black_score)


if __name__ == "__main__":
    unittest.main()
