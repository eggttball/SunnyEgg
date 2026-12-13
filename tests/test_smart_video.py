import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from common import MediaError, load_manifest, merge_intervals, save_manifest
import recognize as recognize_module
import smart_video
from smart_video import (
    FaceSample,
    ReIdSample,
    ShotRecord,
    TrackRecord,
    associate_face_to_tracks,
    build_smart_segments,
    calibrate_arcface_references,
    classify_tracks_by_face,
    compute_reid_similarity,
    is_shot_boundary,
    match_tracks_by_reid,
    score_face_embedding,
)


def _unit_vec(dim: int, hot_idx: int, second_idx: int = -1, second_val: float = 0.0) -> list[float]:
    vec = [0.0] * dim
    vec[hot_idx] = 1.0
    if second_idx >= 0:
        vec[second_idx] = second_val
    return smart_video.l2_normalize(vec)


class SmartVideoTests(unittest.TestCase):
    def test_shot_boundary_detection_and_min_shot_suppression(self):
        # Gradual motion inside a shot should not trigger a cut
        self.assertFalse(is_shot_boundary(hist_dist=0.18, luma_diff=0.05, elapsed_since_cut=2.0))
        # Combined hist + luma cut triggers after min_shot_seconds (including similar-brightness indoor cuts)
        self.assertTrue(is_shot_boundary(hist_dist=0.406, luma_diff=0.064, elapsed_since_cut=1.0))
        self.assertTrue(is_shot_boundary(hist_dist=0.48, luma_diff=0.16, elapsed_since_cut=1.0))
        # Strong hist-only cut triggers even with low luma diff
        self.assertTrue(is_shot_boundary(hist_dist=0.65, luma_diff=0.02, elapsed_since_cut=1.0))
        # Sub-second flash/transition suppressed
        self.assertFalse(is_shot_boundary(hist_dist=0.70, luma_diff=0.30, elapsed_since_cut=0.25))

    def test_face_to_track_association_prefers_toddler_on_overlap_and_rejects_outside(self):
        # Adult box (0..400, 0..800) overlapping toddler box (100..260, 200..550)
        # Toddler's face is at (140..220, 220..300) inside toddler's upper 65% AND inside adult's upper 65%
        tracks = {
            1: (0.0, 0.0, 400.0, 800.0),
            2: (100.0, 200.0, 260.0, 550.0),
        }
        self.assertEqual(associate_face_to_tracks((140.0, 220.0, 220.0, 300.0), tracks), 2)
        # Face completely outside all tracks
        self.assertIsNone(associate_face_to_tracks((600.0, 50.0, 680.0, 130.0), tracks))
        # Face near feet (bottom 20% of box) should be rejected
        self.assertIsNone(associate_face_to_tracks((150.0, 480.0, 210.0, 540.0), {2: (100.0, 200.0, 260.0, 550.0)}))

    def test_arcface_reference_calibration_and_negative_veto(self):
        refs = [
            _unit_vec(8, 0, 1, 0.1),
            _unit_vec(8, 0, 1, -0.1),
            _unit_vec(8, 0, 2, 0.1),
            _unit_vec(8, 7),  # outlier photo (e.g. wrong person)
        ]
        usable = calibrate_arcface_references(refs, peer_threshold=0.30)
        self.assertEqual(usable, [0, 1, 2])

        pos_emb = _unit_vec(8, 0)
        pos_score, neg_score, vetoed = score_face_embedding(pos_emb, [refs[i] for i in usable], negative_embs=[_unit_vec(8, 5)])
        self.assertGreater(pos_score, 0.95)
        self.assertAlmostEqual(neg_score, 0.0)
        self.assertFalse(vetoed)

        # Negative example stronger than positive by margin -> vetoed
        ambig_emb = _unit_vec(8, 0, 5, 1.3)
        neg_ref = _unit_vec(8, 5)
        _, _, vetoed2 = score_face_embedding(ambig_emb, [refs[i] for i in usable], negative_embs=[neg_ref], face_threshold=0.45)
        self.assertTrue(vetoed2)

    def test_bidirectional_track_extension_from_mid_track_face_hit(self):
        # Track runs 0.0 -> 9.0s: head down 0..5s (no faces), face hit at 5.2..6.0s, back-turned 6.0..9.0s
        track = TrackRecord(
            track_id=10,
            shot_id=0,
            start_time=0.0,
            end_time=9.0,
            face_samples=[
                FaceSample(time=5.2, bbox=(0, 0, 60, 60), det_score=0.9, face_size=60.0, pos_score=0.62),
                FaceSample(time=5.6, bbox=(0, 0, 62, 62), det_score=0.92, face_size=62.0, pos_score=0.65),
            ],
        )
        shot = ShotRecord(shot_id=0, start_time=0.0, end_time=9.0, tracks={10: track})
        confirmed, rejected = classify_tracks_by_face([shot], [_unit_vec(8, 0)], face_threshold=0.45)
        self.assertEqual((confirmed, rejected), (1, 0))
        self.assertEqual(track.status, "face_confirmed")
        self.assertEqual(track.confirmed_start, 0.0)
        self.assertEqual(track.confirmed_end, 9.0)

        segs = build_smart_segments([shot], duration=9.0, padding=0.02, same_shot_gap=5.0)
        self.assertEqual(len(segs), 1)
        self.assertEqual(segs[0]["start"], 0.0)
        self.assertEqual(segs[0]["end"], 9.0)
        self.assertEqual(segs[0]["source"], "face")

    def test_id_switch_split_protection_trims_sustained_non_target_tail(self):
        # Track has target face hits at 1.0..4.0s, then ID-switches to another child at 6.0..8.0s
        track = TrackRecord(
            track_id=3,
            shot_id=0,
            start_time=0.5,
            end_time=9.0,
            face_samples=[
                FaceSample(time=1.0, bbox=(0, 0, 60, 60), det_score=0.9, face_size=60.0, pos_score=0.60),
                FaceSample(time=4.0, bbox=(0, 0, 60, 60), det_score=0.9, face_size=60.0, pos_score=0.58),
                FaceSample(time=6.0, bbox=(0, 0, 60, 60), det_score=0.88, face_size=60.0, pos_score=0.12),
                FaceSample(time=7.0, bbox=(0, 0, 60, 60), det_score=0.91, face_size=60.0, pos_score=0.10),
            ],
        )
        shot = ShotRecord(shot_id=0, start_time=0.0, end_time=9.0, tracks={3: track})
        classify_tracks_by_face([shot], [_unit_vec(8, 0)], face_threshold=0.45)
        self.assertEqual(track.status, "face_confirmed")
        self.assertEqual(track.confirmed_start, 0.5)
        # Split midpoint between 4.0 and 6.0 -> 5.0
        self.assertAlmostEqual(track.confirmed_end, 5.0)

    def test_same_video_clothing_reid_recovers_back_view_and_rejects_other_or_ambiguous(self):
        target_deep = _unit_vec(16, 0)
        target_color = _unit_vec(16, 0)
        other_deep = _unit_vec(16, 1)
        other_color = _unit_vec(16, 1)
        # Uniform outfit halfway between target and other -> fails margin
        uniform_deep = _unit_vec(16, 0, 1, 1.0)
        uniform_color = _unit_vec(16, 0, 1, 1.0)

        # Shot 0: Target confirmed by face + Other kid rejected by face
        t_target = TrackRecord(
            track_id=1, shot_id=0, start_time=0.0, end_time=4.0,
            face_samples=[FaceSample(time=1.0, bbox=(0, 0, 60, 60), det_score=0.9, face_size=60.0, pos_score=0.65)],
            reid_samples=[ReIdSample(time=1.0, deep=target_deep, color=target_color),
                          ReIdSample(time=2.0, deep=target_deep, color=target_color)],
        )
        t_other = TrackRecord(
            track_id=2, shot_id=0, start_time=0.0, end_time=4.0,
            face_samples=[
                FaceSample(time=1.0, bbox=(0, 0, 60, 60), det_score=0.9, face_size=60.0, pos_score=0.10),
                FaceSample(time=2.0, bbox=(0, 0, 60, 60), det_score=0.9, face_size=60.0, pos_score=0.12),
            ],
            reid_samples=[ReIdSample(time=1.0, deep=other_deep, color=other_color),
                          ReIdSample(time=2.0, deep=other_deep, color=other_color)],
        )
        shot0 = ShotRecord(shot_id=0, start_time=0.0, end_time=4.0, tracks={1: t_target, 2: t_other})

        # Shot 1 (4..8s): Full back-view of Other Kid (0 faces) -> must be rejected
        t_back_other = TrackRecord(
            track_id=3, shot_id=1, start_time=4.0, end_time=8.0,
            reid_samples=[ReIdSample(time=4.5, deep=other_deep, color=other_color),
                          ReIdSample(time=5.5, deep=other_deep, color=other_color)],
        )
        shot1 = ShotRecord(shot_id=1, start_time=4.0, end_time=8.0, tracks={3: t_back_other})

        # Shot 2 (8..12s): Full back-view of Target (0 faces) + ambiguous uniform track -> only Target accepted
        t_back_target = TrackRecord(
            track_id=4, shot_id=2, start_time=8.0, end_time=12.0,
            reid_samples=[ReIdSample(time=8.5, deep=target_deep, color=target_color),
                          ReIdSample(time=9.5, deep=target_deep, color=target_color)],
        )
        t_ambig = TrackRecord(
            track_id=5, shot_id=2, start_time=8.0, end_time=12.0,
            reid_samples=[ReIdSample(time=8.5, deep=uniform_deep, color=uniform_color),
                          ReIdSample(time=9.5, deep=uniform_deep, color=uniform_color)],
        )
        shot2 = ShotRecord(shot_id=2, start_time=8.0, end_time=12.0, tracks={4: t_back_target, 5: t_ambig})

        shots = [shot0, shot1, shot2]
        classify_tracks_by_face(shots, [_unit_vec(8, 0)], face_threshold=0.45)
        reid_count = match_tracks_by_reid(shots, reid_threshold=0.72, reid_margin=0.06)
        self.assertEqual(reid_count, 1)
        self.assertEqual(t_back_other.status, "unknown")
        self.assertEqual(t_ambig.status, "unknown")
        self.assertEqual(t_back_target.status, "reid_confirmed")

        # Crucial: Shot 0 and Shot 2 must NOT merge across rejected Shot 1!
        segs = build_smart_segments(shots, duration=12.0, padding=0.02, same_shot_gap=5.0)
        self.assertEqual(len(segs), 2)
        self.assertEqual((segs[0]["start"], segs[0]["end"], segs[0]["source"]), (0.0, 4.0, "face"))
        self.assertEqual((segs[1]["start"], segs[1]["end"], segs[1]["source"]), (8.0, 12.0, "reid"))

    def test_reid_skips_when_no_face_confirmed_anchor_exists(self):
        t_unknown = TrackRecord(
            track_id=1, shot_id=0, start_time=0.0, end_time=3.0,
            reid_samples=[ReIdSample(time=1.0, deep=_unit_vec(8, 0), color=_unit_vec(8, 0)),
                          ReIdSample(time=2.0, deep=_unit_vec(8, 0), color=_unit_vec(8, 0))],
        )
        shot = ShotRecord(shot_id=0, start_time=0.0, end_time=3.0, tracks={1: t_unknown})
        self.assertEqual(match_tracks_by_reid([shot]), 0)
        self.assertEqual(t_unknown.status, "unknown")

    def test_compute_reid_similarity_handles_missing_modalities(self):
        a = ReIdSample(time=0.0, deep=[1.0, 0.0], color=None)
        b = ReIdSample(time=1.0, deep=[1.0, 0.0], color=None)
        self.assertAlmostEqual(compute_reid_similarity(a, b), 1.0)
        self.assertEqual(compute_reid_similarity(ReIdSample(time=0.0), ReIdSample(time=1.0)), 0.0)

    def test_recognize_uses_smart_engine_by_default_for_videos_and_supports_legacy(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "data/media/p1").mkdir(parents=True)
            (root / "data/media/p1/01.mp4").write_bytes(b"fake-mp4")
            (root / "data/reference-child").mkdir(parents=True)
            (root / "data/reference-child/kid.jpg").write_bytes(b"ref")

            manifest = load_manifest(root)
            manifest["posts"] = [{
                "id": "post-v1",
                "kind": "video",
                "assets": [{"id": "a1", "type": "video", "path": "media/p1/01.mp4"}],
                "recognition": {"state": "pending", "results": []},
                "clips": [],
            }]
            save_manifest(root, manifest)

            class FakeSmartEngine:
                def __init__(self, r, enable_reid=True):
                    self.enable_reid = enable_reid

                def extract_reference_embeddings(self, paths):
                    return [_unit_vec(8, 0)]

                def extract_negative_embeddings(self, negs):
                    return []

                def analyze_video(self, path, refs, **kwargs):
                    return {
                        "state": "candidate",
                        "score": 0.61,
                        "faceCount": 4,
                        "duration": 10.0,
                        "sampleInterval": 0.1,
                        "segments": [{"start": 0.0, "end": 6.5, "peakScore": 0.61, "source": "face"}],
                        "smartStats": {"shots": 2, "tracks": 3, "faceConfirmedTracks": 1, "faceRejectedTracks": 1, "reidConfirmedTracks": 0},
                    }

            with patch.object(smart_video, "SmartVideoEngine", FakeSmartEngine):
                updated = recognize_module.recognize(root, post_id="post-v1", padding=0.02, gap=5.0)
            self.assertEqual(updated, 1)
            rec = load_manifest(root)["posts"][0]["recognition"]
            self.assertEqual(rec["videoEngine"], "smart")
            self.assertEqual(rec["method"], "arcface_top_k")
            self.assertEqual(rec["results"][0]["segments"][0]["end"], 6.5)

            # Invalid video_engine rejected cleanly
            with self.assertRaises(MediaError):
                recognize_module.recognize(root, post_id="post-v1", video_engine="invalid")

    def test_smart_segments_include_score_and_pass_common_merge_intervals(self):
        track = TrackRecord(
            track_id=1,
            shot_id=0,
            start_time=1.0,
            end_time=5.0,
            face_samples=[FaceSample(time=2.0, bbox=(0, 0, 60, 60), det_score=0.9, face_size=60.0, pos_score=0.7)],
        )
        shot = ShotRecord(shot_id=0, start_time=0.0, end_time=6.0, tracks={1: track})
        classify_tracks_by_face([shot], [_unit_vec(8, 0)], face_threshold=0.45)
        segs = build_smart_segments([shot], duration=6.0, padding=0.02, same_shot_gap=5.0)
        self.assertEqual(len(segs), 1)
        self.assertIn("score", segs[0])
        self.assertEqual(segs[0]["score"], segs[0]["peakScore"])

        # Both new segments (with "score") and legacy peakScore-only segments pass merge_intervals
        self.assertEqual(len(merge_intervals(segs, 6.0, gap=0)), 1)
        legacy_peak_only = [{"start": 1.0, "end": 4.0, "peakScore": 0.72, "source": "face"}]
        merged_legacy = merge_intervals(legacy_peak_only, 6.0, gap=0)
        self.assertEqual(len(merged_legacy), 1)
        self.assertAlmostEqual(merged_legacy[0]["score"], 0.72)

    def test_adjacent_confirmed_shots_join_across_cut_within_gap(self):
        # Shot 0 confirmed up to 234.4s (within 1.0s of cut at 235.1s), Shot 1 confirmed from 235.2s -> merges into 1
        t0 = TrackRecord(
            track_id=1, shot_id=0, start_time=229.0, end_time=234.4,
            face_samples=[FaceSample(time=230.0, bbox=(0, 0, 60, 60), det_score=0.9, face_size=60.0, pos_score=0.7)],
        )
        t1 = TrackRecord(
            track_id=2, shot_id=1, start_time=235.2, end_time=240.4,
            face_samples=[FaceSample(time=236.0, bbox=(0, 0, 60, 60), det_score=0.9, face_size=60.0, pos_score=0.75)],
        )
        s0 = ShotRecord(shot_id=0, start_time=228.9, end_time=235.1, tracks={1: t0})
        s1 = ShotRecord(shot_id=1, start_time=235.1, end_time=241.0, tracks={2: t1})
        classify_tracks_by_face([s0, s1], [_unit_vec(8, 0)], face_threshold=0.45)
        segs = build_smart_segments([s0, s1], duration=250.0, padding=0.02, same_shot_gap=5.0)
        self.assertEqual(len(segs), 1)
        self.assertEqual(segs[0]["start"], 228.9)
        self.assertEqual(segs[0]["end"], 241.0)


if __name__ == "__main__":
    unittest.main()
