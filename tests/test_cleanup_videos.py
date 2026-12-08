import json
from pathlib import Path
import sys
import tempfile
import unittest

SCRIPT_DIR = Path(__file__).resolve().parents[1] / "scripts"
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import cleanup_videos

MP4 = b"\x00\x00\x00\x18ftypisom\x00\x00\x00\x00isommp42"

SAMPLE_HTML = """<!doctype html>
<html><body>
<section id="featured-reel">
  <article class="featured-reel-link">
    <a class="featured-reel-card-edit" href="https://youtu.be/UPLOADED_1"></a>
    <a class="featured-reel-watch" href="https://www.facebook.com/reel/111111"></a>
  </article>
</section>
</body></html>
"""


class CleanupVideosTests(unittest.TestCase):
    def test_cleanup_preserves_photos_and_pending_reels_while_deleting_uploaded_and_downloads(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "public").mkdir()
            (root / "public/index.html").write_text(SAMPLE_HTML, encoding="utf-8")
            (root / "data/downloads/reels").mkdir(parents=True)
            (root / "data/media/post-uploaded").mkdir(parents=True)
            (root / "data/media/post-pending").mkdir(parents=True)
            (root / "data/media/post-photo").mkdir(parents=True)
            (root / "data/clips/batch-uploaded").mkdir(parents=True)
            (root / "data/clips/batch-pending").mkdir(parents=True)
            (root / "data/clips/batch-orphan").mkdir(parents=True)

            (root / "data/downloads/reels/Facebook_111111.mp4").write_bytes(MP4)
            (root / "data/media/post-uploaded/01.mp4").write_bytes(MP4)
            (root / "data/media/post-pending/01.mp4").write_bytes(MP4)
            (root / "data/media/post-photo/01.jpg").write_bytes(b"jpg-bytes")
            (root / "data/clips/batch-uploaded/candidate-001.mp4").write_bytes(MP4)
            (root / "data/clips/batch-pending/candidate-001.mp4").write_bytes(MP4)
            (root / "data/clips/batch-orphan/candidate-001.mp4").write_bytes(MP4)

            manifest = {
                "version": 1,
                "posts": [
                    {
                        "id": "post-uploaded",
                        "kind": "video",
                        "sourceUrl": "https://www.facebook.com/reel/111111",
                        "assets": [{"id": "a1", "type": "video", "path": "media/post-uploaded/01.mp4"}],
                        "clips": [{"id": "c1", "path": "clips/batch-uploaded/candidate-001.mp4"}],
                    },
                    {
                        "id": "post-pending",
                        "kind": "video",
                        "sourceUrl": "https://www.facebook.com/reel/222222",
                        "assets": [{"id": "a2", "type": "video", "path": "media/post-pending/01.mp4"}],
                        "clips": [{"id": "c2", "path": "clips/batch-pending/candidate-001.mp4"}],
                    },
                ],
            }
            (root / "data/manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

            dry = cleanup_videos.cleanup_videos(root, dry_run=True)
            self.assertEqual(dry["removedDownloads"], 1)
            self.assertEqual(dry["removedMediaMp4s"], 1)
            self.assertEqual(dry["removedClipBatches"], 2)
            self.assertTrue((root / "data/downloads/reels/Facebook_111111.mp4").exists())

            res = cleanup_videos.cleanup_videos(root)
            self.assertEqual(res["removedDownloads"], 1)
            self.assertEqual(res["removedMediaMp4s"], 1)
            self.assertEqual(res["removedClipBatches"], 2)
            self.assertFalse((root / "data/downloads/reels/Facebook_111111.mp4").exists())
            self.assertFalse((root / "data/media/post-uploaded").exists())
            self.assertFalse((root / "data/clips/batch-uploaded").exists())
            self.assertFalse((root / "data/clips/batch-orphan").exists())
            # Photos and pending YT upload reel remain intact
            self.assertTrue((root / "data/media/post-photo/01.jpg").is_file())
            self.assertTrue((root / "data/media/post-pending/01.mp4").is_file())
            self.assertTrue((root / "data/clips/batch-pending/candidate-001.mp4").is_file())

            # --all removes pending too, still keeping photos
            res_all = cleanup_videos.cleanup_videos(root, include_pending=True)
            self.assertEqual(res_all["removedMediaMp4s"], 1)
            self.assertEqual(res_all["removedClipBatches"], 1)
            self.assertTrue((root / "data/media/post-photo/01.jpg").is_file())


if __name__ == "__main__":
    unittest.main()
