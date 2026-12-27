#!/usr/bin/env python3
"""Smart local video recognition: shot detection + YOLO BoT-SORT + InsightFace + Re-ID."""
from __future__ import annotations

from dataclasses import dataclass, field
import math
import os
from pathlib import Path
from statistics import median
from typing import Callable, Optional, Sequence
import warnings

from common import MediaError, finite_number

DEFAULT_TRACK_FPS = 10.0
DEFAULT_FACE_INTERVAL = 0.33
DEFAULT_REID_INTERVAL = 0.5
DEFAULT_FACE_THRESHOLD = 0.60
DEFAULT_REID_THRESHOLD = 0.72
DEFAULT_REID_MARGIN = 0.06
DEFAULT_REID_DEEP_WEIGHT = 0.65
DEFAULT_SHOT_HIST_THRESHOLD = 0.36
DEFAULT_SHOT_LUMA_THRESHOLD = 0.05
DEFAULT_SHOT_STRONG_HIST = 0.50
DEFAULT_MIN_SHOT_SECONDS = 0.4


@dataclass
class FaceSample:
    time: float
    bbox: tuple[float, float, float, float]
    det_score: float
    face_size: float
    pos_score: float
    neg_score: Optional[float] = None
    neg_vetoed: bool = False


@dataclass
class ReIdSample:
    time: float
    deep: Optional[list[float]] = None
    color: Optional[list[float]] = None


@dataclass
class TrackRecord:
    track_id: int
    shot_id: int
    start_time: float
    end_time: float
    face_samples: list[FaceSample] = field(default_factory=list)
    reid_samples: list[ReIdSample] = field(default_factory=list)
    status: str = "unknown"  # 'unknown' | 'face_confirmed' | 'face_rejected' | 'reid_confirmed'
    confirmed_start: Optional[float] = None
    confirmed_end: Optional[float] = None
    peak_face_score: Optional[float] = None
    peak_reid_score: Optional[float] = None


@dataclass
class ShotRecord:
    shot_id: int
    start_time: float
    end_time: float
    tracks: dict[int, TrackRecord] = field(default_factory=dict)


def l2_normalize(vec: Sequence[float]) -> list[float]:
    """Return an L2-normalized float list, rejecting non-finite or zero vectors."""
    if not vec:
        raise MediaError("特徵向量不能為空")
    values = [float(v) for v in vec]
    if any(finite_number(v) is None for v in values):
        raise MediaError("特徵向量含有無效數值")
    scale = max(abs(v) for v in values)
    if scale == 0.0:
        raise MediaError("特徵向量沒有可比對資訊")
    scaled = [v / scale for v in values]
    norm = math.sqrt(math.fsum(v * v for v in scaled))
    if norm == 0.0:
        raise MediaError("特徵向量沒有可比對資訊")
    return [v / norm for v in scaled]


def vec_cosine(a: Sequence[float], b: Sequence[float]) -> float:
    """Compute bounded cosine similarity in [-1.0, 1.0] without numpy."""
    if not a or len(a) != len(b):
        raise MediaError("特徵向量長度不符")
    if any(finite_number(v) is None for v in a) or any(finite_number(v) is None for v in b):
        raise MediaError("特徵向量含有無效數值")
    scale_a = max(abs(float(v)) for v in a)
    scale_b = max(abs(float(v)) for v in b)
    if scale_a == 0.0 or scale_b == 0.0:
        return 0.0
    sa = [float(v) / scale_a for v in a]
    sb = [float(v) / scale_b for v in b]
    na = math.sqrt(math.fsum(v * v for v in sa))
    nb = math.sqrt(math.fsum(v * v for v in sb))
    if na == 0.0 or nb == 0.0:
        return 0.0
    score = math.fsum((x / na) * (y / nb) for x, y in zip(sa, sb))
    return max(-1.0, min(1.0, score))


def calibrate_arcface_references(
    ref_embeddings: Sequence[Sequence[float]],
    peer_threshold: float = 0.30,
) -> list[int]:
    """Return usable reference indices by filtering clear peer-agreement outliers."""
    n = len(ref_embeddings)
    if n == 0:
        raise MediaError("沒有可用的參考人臉特徵")
    if n < 3:
        return list(range(n))

    peer_medians: list[tuple[int, float]] = []
    for i in range(n):
        peers = [vec_cosine(ref_embeddings[i], ref_embeddings[j]) for j in range(n) if j != i]
        peer_medians.append((i, float(median(peers))))

    usable = [idx for idx, med in peer_medians if med >= peer_threshold]
    if len(usable) >= 2:
        return usable
    ranked = sorted(peer_medians, key=lambda pair: pair[1], reverse=True)
    return sorted(idx for idx, _ in ranked[:2])


def is_shot_boundary(
    hist_dist: float,
    luma_diff: float,
    elapsed_since_cut: float,
    hist_thresh: float = DEFAULT_SHOT_HIST_THRESHOLD,
    luma_thresh: float = DEFAULT_SHOT_LUMA_THRESHOLD,
    strong_hist: float = DEFAULT_SHOT_STRONG_HIST,
    min_shot_seconds: float = DEFAULT_MIN_SHOT_SECONDS,
) -> bool:
    """Detect hard shot boundaries while suppressing sub-second false triggers."""
    if elapsed_since_cut < min_shot_seconds:
        return False
    return (hist_dist >= hist_thresh and luma_diff >= luma_thresh) or hist_dist >= strong_hist


def associate_face_to_tracks(
    face_bbox: tuple[float, float, float, float],
    track_boxes: dict[int, tuple[float, float, float, float]],
) -> Optional[int]:
    """Attach a face box to the best matching person track (preferring toddler-sized boxes on overlap)."""
    fx1, fy1, fx2, fy2 = face_bbox
    face_w = max(0.0, fx2 - fx1)
    face_h = max(0.0, fy2 - fy1)
    face_area = face_w * face_h
    if face_area <= 0.0 or not track_boxes:
        return None
    fcx = 0.5 * (fx1 + fx2)
    fcy = 0.5 * (fy1 + fy2)

    candidates: list[tuple[float, float, float, int]] = []
    for track_id, (px1, py1, px2, py2) in track_boxes.items():
        pw = max(0.0, px2 - px1)
        ph = max(0.0, py2 - py1)
        if pw <= 0.0 or ph <= 0.0:
            continue
        ux1 = px1 - 0.10 * pw
        ux2 = px2 + 0.10 * pw
        uy1 = py1
        uy2 = py1 + 0.65 * ph
        if not (ux1 <= fcx <= ux2 and uy1 <= fcy <= uy2):
            continue
        ix1 = max(fx1, ux1)
        iy1 = max(fy1, uy1)
        ix2 = min(fx2, ux2)
        iy2 = min(fy2, uy2)
        inter = max(0.0, ix2 - ix1) * max(0.0, iy2 - iy1)
        containment = inter / face_area
        if containment < 0.55:
            continue
        upper_cx = 0.5 * (px1 + px2)
        upper_cy = py1 + 0.22 * ph
        norm_dist = math.hypot((fcx - upper_cx) / pw, (fcy - upper_cy) / ph)
        person_area = pw * ph
        # Maximize containment, minimize person_area (toddler vs adult behind), minimize norm_dist.
        candidates.append((-round(containment, 4), person_area, norm_dist, track_id))

    if not candidates:
        return None
    candidates.sort()
    return candidates[0][3]


def score_face_embedding(
    emb: Sequence[float],
    usable_refs: Sequence[Sequence[float]],
    negative_embs: Optional[Sequence[Sequence[float]]] = None,
    face_threshold: float = DEFAULT_FACE_THRESHOLD,
    top_k: int = 3,
    neg_margin: float = 0.05,
) -> tuple[float, Optional[float], bool]:
    """Score a face embedding using top-k reference mean and optional negative-example veto."""
    if not usable_refs:
        raise MediaError("沒有可用的參考人臉特徵")
    sims = sorted((vec_cosine(emb, ref) for ref in usable_refs), reverse=True)
    k = min(max(1, top_k), len(sims))
    pos_score = sum(sims[:k]) / k

    neg_score: Optional[float] = None
    if negative_embs:
        neg_score = max(vec_cosine(emb, neg) for neg in negative_embs)

    neg_vetoed = bool(
        neg_score is not None
        and neg_score >= max(face_threshold, 0.45)
        and neg_score >= pos_score + neg_margin
    )
    return pos_score, neg_score, neg_vetoed


def _trim_id_switch_window(
    track: TrackRecord,
    pos_hits: list[FaceSample],
    clear_negs: list[FaceSample],
) -> tuple[float, float]:
    """Keep the target child's time window and split away any sustained non-target ID switch."""
    pos_start = min(s.time for s in pos_hits)
    pos_end = max(s.time for s in pos_hits)

    before_negs = sorted((s.time for s in clear_negs if s.time < pos_start))
    after_negs = sorted((s.time for s in clear_negs if s.time > pos_end))

    win_start = track.start_time
    win_end = track.end_time
    if len(before_negs) >= 2:
        win_start = max(win_start, 0.5 * (before_negs[-1] + pos_start))
    if len(after_negs) >= 2:
        win_end = min(win_end, 0.5 * (pos_end + after_negs[0]))
    if win_end < win_start:
        return pos_start, pos_end
    return win_start, win_end


def classify_tracks_by_face(
    shots: Sequence[ShotRecord],
    usable_refs: Sequence[Sequence[float]],
    negative_embs: Optional[Sequence[Sequence[float]]] = None,
    face_threshold: float = DEFAULT_FACE_THRESHOLD,
    strong_delta: float = 0.08,
    reject_delta: float = 0.08,
) -> tuple[int, int]:
    """Classify all tracks across shots by bidirectional face verification.

    Returns (face_confirmed_count, face_rejected_count).
    """
    confirmed_count = 0
    rejected_count = 0
    for shot in shots:
        for track in shot.tracks.values():
            pos_hits: list[FaceSample] = []
            strong_hits: list[FaceSample] = []
            clear_negs: list[FaceSample] = []
            vetoed_samples: list[FaceSample] = []

            for sample in track.face_samples:
                if sample.neg_vetoed:
                    vetoed_samples.append(sample)
                elif sample.pos_score >= face_threshold:
                    pos_hits.append(sample)
                    if sample.pos_score >= face_threshold + strong_delta:
                        strong_hits.append(sample)
                if (
                    sample.det_score >= 0.60
                    and sample.face_size >= 36.0
                    and (sample.neg_vetoed or sample.pos_score < face_threshold - reject_delta)
                ):
                    clear_negs.append(sample)

            if len(pos_hits) >= 2 or len(strong_hits) >= 1:
                win_start, win_end = _trim_id_switch_window(track, pos_hits, clear_negs)
                track.status = "face_confirmed"
                track.confirmed_start = win_start
                track.confirmed_end = win_end
                track.peak_face_score = max(s.pos_score for s in pos_hits)
                confirmed_count += 1
            elif len(clear_negs) >= 2 or len(vetoed_samples) >= 1:
                track.status = "face_rejected"
                rejected_count += 1
            else:
                track.status = "unknown"
    return confirmed_count, rejected_count


def compute_reid_similarity(
    sample_a: ReIdSample,
    sample_b: ReIdSample,
    deep_weight: float = DEFAULT_REID_DEEP_WEIGHT,
) -> float:
    """Compute hybrid deep-PCB + CIE Lab color similarity in [0.0, 1.0]."""
    has_deep = bool(sample_a.deep and sample_b.deep)
    has_color = bool(sample_a.color and sample_b.color)
    if not has_deep and not has_color:
        return 0.0
    deep_sim = max(0.0, vec_cosine(sample_a.deep, sample_b.deep)) if has_deep else 0.0
    color_sim = max(0.0, vec_cosine(sample_a.color, sample_b.color)) if has_color else 0.0
    if has_deep and has_color:
        return deep_weight * deep_sim + (1.0 - deep_weight) * color_sim
    return deep_sim if has_deep else color_sim


def _subsample_even(items: list[ReIdSample], max_items: int) -> list[ReIdSample]:
    if len(items) <= max_items:
        return list(items)
    step = (len(items) - 1) / (max_items - 1)
    return [items[int(round(i * step))] for i in range(max_items)]


def _percentile(values: Sequence[float], q: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    pos = q * (len(ordered) - 1)
    lo = int(math.floor(pos))
    hi = int(math.ceil(pos))
    if lo == hi:
        return ordered[lo]
    frac = pos - lo
    return ordered[lo] * (1.0 - frac) + ordered[hi] * frac


def _temporal_overlap_ratio(a_start: float, a_end: float, b_start: float, b_end: float) -> float:
    dur_a = max(0.0, a_end - a_start)
    if dur_a <= 0.0:
        return 0.0
    inter = max(0.0, min(a_end, b_end) - max(a_start, b_start))
    return inter / dur_a


def match_tracks_by_reid(
    shots: Sequence[ShotRecord],
    reid_threshold: float = DEFAULT_REID_THRESHOLD,
    reid_margin: float = DEFAULT_REID_MARGIN,
    min_track_seconds: float = 0.8,
    min_crops: int = 2,
    same_shot_runner_up_margin: float = 0.03,
    deep_weight: float = DEFAULT_REID_DEEP_WEIGHT,
) -> int:
    """Confirm back-view / no-face tracks using same-video appearance Re-ID."""
    pos_pool: list[ReIdSample] = []
    neg_pool: list[ReIdSample] = []
    for shot in shots:
        for track in shot.tracks.values():
            if track.status == "face_confirmed":
                for sample in track.reid_samples:
                    if track.confirmed_start is not None and track.confirmed_end is not None:
                        if not (track.confirmed_start <= sample.time <= track.confirmed_end):
                            continue
                    pos_pool.append(sample)
            elif track.status == "face_rejected":
                neg_pool.extend(track.reid_samples)

    positive_gallery = _subsample_even(pos_pool, 40)
    if not positive_gallery:
        return 0
    negative_gallery = _subsample_even(neg_pool, 80)

    reid_confirmed = 0
    for shot in shots:
        face_confirmed_tracks = [t for t in shot.tracks.values() if t.status == "face_confirmed"]
        passing: list[tuple[TrackRecord, float]] = []

        for track in shot.tracks.values():
            if track.status != "unknown":
                continue
            if (track.end_time - track.start_time) < min_track_seconds or len(track.reid_samples) < min_crops:
                continue
            if any(
                _temporal_overlap_ratio(
                    track.start_time,
                    track.end_time,
                    ft.confirmed_start if ft.confirmed_start is not None else ft.start_time,
                    ft.confirmed_end if ft.confirmed_end is not None else ft.end_time,
                )
                > 0.70
                for ft in face_confirmed_tracks
            ):
                continue

            crop_pos_scores: list[float] = []
            crop_neg_scores: list[float] = []
            for sample in track.reid_samples:
                p_sims = sorted((compute_reid_similarity(sample, ref, deep_weight) for ref in positive_gallery), reverse=True)
                pk = min(3, len(p_sims))
                crop_pos_scores.append(sum(p_sims[:pk]) / pk)
                if negative_gallery:
                    n_sims = sorted((compute_reid_similarity(sample, ref, deep_weight) for ref in negative_gallery), reverse=True)
                    nk = min(3, len(n_sims))
                    crop_neg_scores.append(sum(n_sims[:nk]) / nk)

            pos_reid = _percentile(crop_pos_scores, 0.75)
            neg_reid = _percentile(crop_neg_scores, 0.75) if crop_neg_scores else 0.0
            if pos_reid < reid_threshold:
                continue
            if negative_gallery and pos_reid < neg_reid + reid_margin:
                continue
            passing.append((track, pos_reid))

        # Resolve overlapping passing tracks within the same shot.
        passing.sort(key=lambda pair: pair[1], reverse=True)
        accepted_in_shot: list[tuple[TrackRecord, float]] = []
        for idx, (track, score) in enumerate(passing):
            overlaps = [
                (acc_t, acc_s)
                for acc_t, acc_s in accepted_in_shot
                if _temporal_overlap_ratio(track.start_time, track.end_time, acc_t.start_time, acc_t.end_time) > 0.30
            ]
            if overlaps:
                continue
            overlapping_lower = [
                other_s
                for other_t, other_s in passing[idx + 1:]
                if _temporal_overlap_ratio(track.start_time, track.end_time, other_t.start_time, other_t.end_time) > 0.30
            ]
            if overlapping_lower and (score - max(overlapping_lower)) < same_shot_runner_up_margin:
                # Ambiguous twin-score overlap within the same shot; skip both.
                continue
            accepted_in_shot.append((track, score))

        for track, score in accepted_in_shot:
            track.status = "reid_confirmed"
            track.confirmed_start = track.start_time
            track.confirmed_end = track.end_time
            track.peak_reid_score = score
            reid_confirmed += 1

    return reid_confirmed


def build_smart_segments(
    shots: Sequence[ShotRecord],
    duration: float,
    padding: float = 0.02,
    same_shot_gap: float = 5.0,
    edge_snap_seconds: float = 1.0,
    cross_shot_join_gap: float = 1.5,
) -> list[dict]:
    """Build shot-isolated candidate segments, merging across cuts only when adjacent shots both touch the cut."""
    shot_intervals: list[list[dict]] = []

    for shot in shots:
        raw: list[dict] = []
        for track in shot.tracks.values():
            if track.status not in ("face_confirmed", "reid_confirmed"):
                continue
            start = track.confirmed_start if track.confirmed_start is not None else track.start_time
            end = track.confirmed_end if track.confirmed_end is not None else track.end_time
            if start - shot.start_time <= edge_snap_seconds:
                start = shot.start_time
            if shot.end_time - end <= edge_snap_seconds:
                end = shot.end_time
            start = max(shot.start_time, start - padding)
            end = min(shot.end_time, end + padding)
            if end <= start:
                continue
            peak = track.peak_face_score if track.status == "face_confirmed" else track.peak_reid_score
            source = "face" if track.status == "face_confirmed" else "reid"
            raw.append({
                "start": start,
                "end": end,
                "peakScore": float(peak) if peak is not None else 0.0,
                "source": source,
            })

        raw.sort(key=lambda seg: (seg["start"], seg["end"]))
        merged_in_shot: list[dict] = []
        for seg in raw:
            if merged_in_shot and seg["start"] <= merged_in_shot[-1]["end"] + same_shot_gap:
                prev = merged_in_shot[-1]
                prev["end"] = max(prev["end"], seg["end"])
                prev["peakScore"] = max(prev["peakScore"], seg["peakScore"])
                if prev["source"] != seg["source"]:
                    prev["source"] = "mixed"
            else:
                merged_in_shot.append(dict(seg))
        shot_intervals.append(merged_in_shot)

    # Merge adjacent shots' boundary segments only if both touch the shared cut.
    combined: list[dict] = []
    for shot_idx, intervals in enumerate(shot_intervals):
        if not intervals:
            continue
        for item_idx, seg in enumerate(intervals):
            if (
                item_idx == 0
                and shot_idx > 0
                and combined
                and shot_intervals[shot_idx - 1]
            ):
                cut_time = shots[shot_idx].start_time
                prev = combined[-1]
                if (cut_time - prev["end"]) <= cross_shot_join_gap and (seg["start"] - cut_time) <= cross_shot_join_gap:
                    prev["end"] = max(prev["end"], seg["end"])
                    prev["peakScore"] = max(prev["peakScore"], seg["peakScore"])
                    if prev["source"] != seg["source"]:
                        prev["source"] = "mixed"
                    continue
            combined.append(dict(seg))

    final: list[dict] = []
    for seg in combined:
        start = round(max(0.0, min(duration, seg["start"])), 3)
        end = round(max(0.0, min(duration, seg["end"])), 3)
        if end > start:
            score_val = round(seg["peakScore"], 4)
            final.append({
                "start": start,
                "end": end,
                "score": score_val,
                "peakScore": score_val,
                "source": seg["source"],
            })
    return final


class HybridAppearanceEncoder:
    """Part-based ConvNeXt-Tiny + foreground-masked 3-zone CIE Lab appearance encoder."""

    def __init__(self, models_dir: Path, device: Optional[str] = None):
        import numpy as np
        import torch
        from torchvision.models import ConvNeXt_Tiny_Weights, convnext_tiny

        self.np = np
        self.torch = torch
        torch_home = Path(models_dir) / "torch"
        torch_home.mkdir(parents=True, exist_ok=True)
        os.environ.setdefault("TORCH_HOME", str(torch_home))
        torch.hub.set_dir(str(torch_home))

        self.device = device or ("cuda" if torch.cuda.is_available() else "cpu")
        weights = ConvNeXt_Tiny_Weights.IMAGENET1K_V1
        model = convnext_tiny(weights=weights)
        self.backbone = model.features.to(self.device).eval()
        self.mean = torch.tensor([0.485, 0.456, 0.406], device=self.device).view(1, 3, 1, 1)
        self.std = torch.tensor([0.229, 0.224, 0.225], device=self.device).view(1, 3, 1, 1)

    @staticmethod
    def _lab_3zone_hist(crop_bgr) -> list[float]:
        import cv2
        import numpy as np

        resized = cv2.resize(crop_bgr, (64, 128), interpolation=cv2.INTER_AREA)
        lab = cv2.cvtColor(resized, cv2.COLOR_BGR2LAB)
        yy, xx = np.ogrid[:128, :64]
        ellipse = (((xx - 31.5) / 22.0) ** 2 + ((yy - 63.5) / 56.0) ** 2) <= 1.0

        zones = [(6, 32), (32, 80), (80, 118)]
        parts: list[np.ndarray] = []
        for y0, y1 in zones:
            mask = (ellipse[y0:y1, :].astype(np.uint8)) * 255
            hist = cv2.calcHist([lab[y0:y1, :]], [1, 2], mask, [8, 8], [0, 256, 0, 256]).flatten()
            total = float(hist.sum())
            if total > 0:
                hist = np.sqrt(hist / total)
            parts.append(hist)
        vec = np.concatenate(parts).astype(np.float32)
        norm = float(np.linalg.norm(vec))
        if norm > 0:
            vec /= norm
        return vec.tolist()

    def encode_crops(self, crops_bgr: Sequence, batch_size: int = 16) -> list[tuple[list[float], list[float]]]:
        """Return [(deep_pcb_vec, lab_color_vec), ...] for a sequence of BGR person crops."""
        if not crops_bgr:
            return []
        import cv2

        np = self.np
        torch = self.torch
        color_vecs = [self._lab_3zone_hist(crop) for crop in crops_bgr]

        resized_rgb = [cv2.cvtColor(cv2.resize(c, (128, 256), interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2RGB) for c in crops_bgr]
        batch_np = np.stack(resized_rgb, axis=0).astype(np.float32) / 255.0
        batch_tensor = torch.from_numpy(batch_np).permute(0, 3, 1, 2).to(self.device)
        batch_tensor = (batch_tensor - self.mean) / self.std

        deep_vecs: list[list[float]] = []
        use_amp = self.device == "cuda"
        with torch.inference_mode():
            for i in range(0, len(crops_bgr), batch_size):
                sub = batch_tensor[i:i + batch_size]
                with torch.amp.autocast(device_type="cuda", enabled=use_amp):
                    feat = self.backbone(sub)  # (B, 768, H, W)
                feat = feat.float()
                _, _, fh, fw = feat.shape
                # Drop outer ~15% horizontal border columns to reduce background clutter.
                w_margin = max(0, int(round(fw * 0.15)))
                if fw - 2 * w_margin >= 1:
                    feat = feat[:, :, :, w_margin:fw - w_margin]
                h1 = max(1, int(round(fh * 0.25)))
                h2 = max(h1 + 1, int(round(fh * 0.70)))
                head = feat[:, :, :h1, :].mean(dim=(2, 3)) * 0.25
                torso = feat[:, :, h1:h2, :].mean(dim=(2, 3)) * 0.50
                legs = feat[:, :, h2:, :].mean(dim=(2, 3)) * 0.25
                pcb = torch.cat([head, torso, legs], dim=1)
                pcb = torch.nn.functional.normalize(pcb, p=2, dim=1)
                deep_vecs.extend(pcb.cpu().tolist())

        return list(zip(deep_vecs, color_vecs))


class SmartVideoEngine:
    """Offline GPU smart video recognition engine."""

    def __init__(self, root: Path, enable_reid: bool = True):
        import cv2
        import numpy as np
        import onnxruntime as ort
        import torch

        if "YOLO_CONFIG_DIR" not in os.environ:
            default_yolo_cfg = Path.home() / ".config" / "Ultralytics"
            if not os.access(default_yolo_cfg.parent, os.W_OK):
                os.environ["YOLO_CONFIG_DIR"] = "/tmp/Ultralytics"

        import logging
        from insightface.app import FaceAnalysis
        from ultralytics import YOLO
        from ultralytics.utils import LOGGER as ULTRALYTICS_LOGGER

        ULTRALYTICS_LOGGER.setLevel(logging.ERROR)

        self.root = Path(root)
        self.cv = cv2
        self.np = np
        self.enable_reid = enable_reid
        self.models_dir = self.root / "data" / "models"

        yolo_path = self.models_dir / "yolo11s.pt"
        if not yolo_path.is_file():
            raise MediaError(f"缺少 YOLO 模型：{yolo_path}")
        insight_root = self.models_dir / "insightface"
        if not (insight_root / "models" / "buffalo_l").is_dir():
            raise MediaError(f"缺少 InsightFace buffalo_l 模型目錄：{insight_root / 'models' / 'buffalo_l'}")

        if hasattr(ort, "preload_dlls"):
            try:
                ort.preload_dlls()
            except Exception:
                pass
        available_providers = ort.get_available_providers()
        providers = ["CUDAExecutionProvider", "CPUExecutionProvider"] if "CUDAExecutionProvider" in available_providers else ["CPUExecutionProvider"]

        self.yolo_device = 0 if torch.cuda.is_available() else "cpu"
        self.yolo = YOLO(str(yolo_path))

        try:
            self.face_app = FaceAnalysis(
                name="buffalo_l",
                root=str(insight_root),
                allowed_modules=["detection", "recognition"],
                providers=providers,
            )
            self.face_app.prepare(ctx_id=0 if "CUDAExecutionProvider" in providers else -1, det_size=(640, 640), det_thresh=0.35)
        except Exception:
            self.face_app = FaceAnalysis(
                name="buffalo_l",
                root=str(insight_root),
                allowed_modules=["detection", "recognition"],
                providers=["CPUExecutionProvider"],
            )
            self.face_app.prepare(ctx_id=-1, det_size=(640, 640), det_thresh=0.35)

        self.appearance_encoder = HybridAppearanceEncoder(self.models_dir) if enable_reid else None

    def _detect_faces(self, image_bgr, pad_fallback: bool = False):
        with warnings.catch_warnings():
            warnings.filterwarnings("ignore", message=".*`estimate` is deprecated.*", category=FutureWarning)
            faces = self.face_app.get(image_bgr)
            if not faces and pad_fallback:
                h, w = image_bgr.shape[:2]
                py, px = max(16, int(round(h * 0.25))), max(16, int(round(w * 0.25)))
                padded = self.cv.copyMakeBorder(image_bgr, py, py, px, px, self.cv.BORDER_REPLICATE)
                faces = self.face_app.get(padded)
        return faces or []

    def extract_reference_embeddings(self, paths: Sequence[Path]) -> list[list[float]]:
        """Extract one ArcFace embedding per reference image (with 25% border-pad fallback)."""
        embeddings: list[list[float]] = []
        for idx, path in enumerate(paths, 1):
            image = self.cv.imread(str(path))
            if image is None:
                raise MediaError(f"照片無法解碼：{path.name}")
            faces = self._detect_faces(image, pad_fallback=True)
            if len(faces) == 0:
                raise MediaError(f"第 {idx} 張參考照片未偵測到清楚人臉")
            if len(faces) > 1:
                # Pick the largest face if reference photo has minor background faces only when clearly dominant,
                # otherwise reject ambiguous multi-face references.
                areas = [max(0.0, (f.bbox[2] - f.bbox[0]) * (f.bbox[3] - f.bbox[1])) for f in faces]
                largest = max(areas)
                others = [a for a in areas if a < largest]
                if others and max(others) > 0.35 * largest:
                    raise MediaError(f"第 {idx} 張參考照片偵測到多張主要人臉（{len(faces)} 張）")
                best_face = faces[areas.index(largest)]
            else:
                best_face = faces[0]
            embeddings.append(l2_normalize(best_face.normed_embedding.tolist()))
        return embeddings

    def extract_negative_embeddings(self, negative_images: Sequence[dict]) -> list[list[float]]:
        """Extract ArcFace embeddings from validated local negative-feedback image bytes."""
        embeddings: list[list[float]] = []
        for item in negative_images:
            buf = self.np.frombuffer(item["content"], dtype=self.np.uint8)
            image = self.cv.imdecode(buf, self.cv.IMREAD_COLOR)
            if image is None:
                raise MediaError("本機負例照片無法解碼")
            for face in self._detect_faces(image, pad_fallback=True):
                embeddings.append(l2_normalize(face.normed_embedding.tolist()))
        return embeddings

    def _frame_hist_luma(self, frame_bgr):
        small = self.cv.resize(frame_bgr, (160, 90), interpolation=self.cv.INTER_AREA)
        hsv = self.cv.cvtColor(small, self.cv.COLOR_BGR2HSV)
        hist = self.cv.calcHist([hsv], [0, 1], None, [16, 8], [0, 180, 0, 256])
        self.cv.normalize(hist, hist)
        luma = float(hsv[:, :, 2].mean()) / 255.0
        return hist, luma

    def analyze_video(
        self,
        path: Path,
        ref_embeddings: Sequence[Sequence[float]],
        negative_embeddings: Optional[Sequence[Sequence[float]]] = None,
        face_threshold: float = DEFAULT_FACE_THRESHOLD,
        padding: float = 0.02,
        gap: float = 5.0,
        track_fps: float = DEFAULT_TRACK_FPS,
        face_interval: float = DEFAULT_FACE_INTERVAL,
        reid_interval: float = DEFAULT_REID_INTERVAL,
        reid_threshold: float = DEFAULT_REID_THRESHOLD,
        reid_margin: float = DEFAULT_REID_MARGIN,
        cover_output: Optional[Path] = None,
        cover_size: tuple[int, int] = (386, 684),
        progress_fn: Optional[Callable[[str], None]] = None,
    ) -> dict:
        from recognize import save_cover_image, validate_segment_options

        validate_segment_options(padding, gap)
        usable_indices = calibrate_arcface_references(ref_embeddings)
        usable_refs = [ref_embeddings[i] for i in usable_indices]

        capture = self.cv.VideoCapture(str(path))
        if not capture.isOpened():
            capture.release()
            raise MediaError(f"影片無法解碼：{path.name}")

        fps = finite_number(capture.get(self.cv.CAP_PROP_FPS))
        track_interval = 1.0 / max(1.0, track_fps)
        shots: list[ShotRecord] = []
        current_shot: Optional[ShotRecord] = None

        prev_hist = None
        prev_luma = None
        previous_time = None
        last_sampled_t = None
        last_delta = None
        frame_count = 0
        next_track_t = 0.0
        next_face_t = 0.0
        last_reid_t: dict[int, float] = {}
        last_crop_face_t: dict[int, float] = {}
        crop_face_attempts: dict[int, int] = {}

        pending_crops: list = []
        pending_meta: list[tuple[TrackRecord, float]] = []

        best_cover_score: Optional[float] = None
        best_cover_frame = None
        # Keep only the best frame per track so cover selection can filter to confirmed tracks.
        track_cover_best: dict[int, tuple[float, float, TrackState, object]] = {}

        def _record_cover_candidate(tr: Optional[TrackState], ts: float, metric: float, img) -> None:
            if cover_output is None:
                return
            if tr is None:
                return
            key = id(tr)
            prev = track_cover_best.get(key)
            if prev is None or metric > prev[0]:
                track_cover_best[key] = (metric, ts, tr, img.copy())
        best_face_score: Optional[float] = None
        total_face_count = 0

        def flush_reid_batch():
            if not pending_crops or self.appearance_encoder is None:
                pending_crops.clear()
                pending_meta.clear()
                return
            encoded = self.appearance_encoder.encode_crops(pending_crops)
            for (track_obj, ts), (deep_vec, color_vec) in zip(pending_meta, encoded):
                track_obj.reid_samples.append(ReIdSample(time=ts, deep=deep_vec, color=color_vec))
            pending_crops.clear()
            pending_meta.clear()

        def reset_tracker():
            predictors = getattr(self.yolo, "predictor", None)
            if predictors is not None and getattr(predictors, "trackers", None):
                for tracker in predictors.trackers:
                    tracker.reset()

        try:
            while True:
                if not capture.grab():
                    break
                timestamp = finite_number(capture.get(self.cv.CAP_PROP_POS_MSEC))
                if timestamp is None or timestamp < 0:
                    raise MediaError("影片沒有可用時間戳，無法產生可靠剪輯區間")
                timestamp /= 1000.0
                frame_count += 1
                if previous_time is not None:
                    if timestamp <= previous_time:
                        raise MediaError("影片時間戳無法遞增，請先以 FFmpeg 轉成可分析的 MP4")
                    last_delta = timestamp - previous_time
                previous_time = timestamp

                if current_shot is not None and timestamp + 1e-6 < next_track_t:
                    continue

                ok, frame = capture.retrieve()
                if not ok or frame is None:
                    break

                fh_full, fw_full = frame.shape[:2]
                track_scale = min(1.0, 960.0 / max(fh_full, fw_full))
                if track_scale < 1.0:
                    track_frame = self.cv.resize(
                        frame,
                        (max(1, int(round(fw_full * track_scale))), max(1, int(round(fh_full * track_scale)))),
                        interpolation=self.cv.INTER_AREA,
                    )
                else:
                    track_frame = frame
                inv_scale = 1.0 / track_scale

                hist, luma = self._frame_hist_luma(track_frame)
                if current_shot is None:
                    current_shot = ShotRecord(shot_id=0, start_time=timestamp, end_time=timestamp)
                    shots.append(current_shot)
                    reset_tracker()
                else:
                    hist_dist = float(self.cv.compareHist(prev_hist, hist, self.cv.HISTCMP_BHATTACHARYYA))
                    luma_diff = abs(luma - prev_luma)
                    if is_shot_boundary(hist_dist, luma_diff, timestamp - current_shot.start_time):
                        flush_reid_batch()
                        prev_end = last_sampled_t if last_sampled_t is not None else timestamp
                        current_shot.end_time = max(current_shot.start_time, prev_end - 0.05)
                        current_shot = ShotRecord(shot_id=len(shots), start_time=timestamp, end_time=timestamp)
                        shots.append(current_shot)
                        reset_tracker()
                        last_reid_t.clear()
                        last_crop_face_t.clear()
                        crop_face_attempts.clear()
                        next_track_t = timestamp
                        next_face_t = timestamp
                    else:
                        current_shot.end_time = timestamp
                prev_hist, prev_luma = hist, luma
                last_sampled_t = timestamp

                next_track_t = timestamp + track_interval

                results = self.yolo.track(
                    track_frame,
                    persist=True,
                    tracker="botsort.yaml",
                    classes=[0],
                    conf=0.35,
                    iou=0.5,
                    imgsz=640,
                    device=self.yolo_device,
                    verbose=False,
                )
                track_boxes: dict[int, tuple[float, float, float, float]] = {}
                track_confs: dict[int, float] = {}
                if results and results[0].boxes is not None and results[0].boxes.id is not None:
                    boxes_xyxy = results[0].boxes.xyxy.cpu().tolist()
                    ids_list = [int(v) for v in results[0].boxes.id.cpu().tolist()]
                    confs_list = results[0].boxes.conf.cpu().tolist()
                    for tid, box, conf in zip(ids_list, boxes_xyxy, confs_list):
                        x1 = float(box[0]) * inv_scale
                        y1 = float(box[1]) * inv_scale
                        x2 = float(box[2]) * inv_scale
                        y2 = float(box[3]) * inv_scale
                        track_boxes[tid] = (x1, y1, x2, y2)
                        track_confs[tid] = float(conf)
                        if tid not in current_shot.tracks:
                            current_shot.tracks[tid] = TrackRecord(
                                track_id=tid,
                                shot_id=current_shot.shot_id,
                                start_time=timestamp,
                                end_time=timestamp,
                            )
                        else:
                            current_shot.tracks[tid].end_time = timestamp

                if timestamp + 1e-6 >= next_face_t:
                    next_face_t = timestamp + face_interval
                    faces = self._detect_faces(frame, pad_fallback=False)
                    matched_tracks_this_frame: set[int] = set()
                    for face in faces:
                        total_face_count += 1
                        fx1, fy1, fx2, fy2 = (float(v) for v in face.bbox[:4])
                        fsize = min(max(0.0, fx2 - fx1), max(0.0, fy2 - fy1))
                        det_score = float(getattr(face, "det_score", 0.0))
                        emb = l2_normalize(face.normed_embedding.tolist())
                        pos_score, neg_score, neg_vetoed = score_face_embedding(
                            emb,
                            usable_refs,
                            negative_embs=negative_embeddings,
                            face_threshold=face_threshold,
                        )
                        if not neg_vetoed:
                            best_face_score = max(best_face_score, pos_score) if best_face_score is not None else pos_score
                        tid = associate_face_to_tracks((fx1, fy1, fx2, fy2), track_boxes)
                        matched_tr = current_shot.tracks[tid] if (tid is not None and tid in current_shot.tracks) else None
                        if cover_output is not None and not neg_vetoed and pos_score >= face_threshold and matched_tr is not None:
                            cover_metric = pos_score * min(1.0, fsize / 80.0) * det_score
                            _record_cover_candidate(matched_tr, timestamp, cover_metric, frame)
                        if matched_tr is not None:
                            matched_tracks_this_frame.add(tid)
                            matched_tr.face_samples.append(
                                FaceSample(
                                    time=timestamp,
                                    bbox=(fx1, fy1, fx2, fy2),
                                    det_score=det_score,
                                    face_size=fsize,
                                    pos_score=pos_score,
                                    neg_score=neg_score,
                                    neg_vetoed=neg_vetoed,
                                )
                            )

                    # Upper-body crop fallback for distant/small tracks with 0 face detections so far (capped at 3 tries).
                    fh, fw = frame.shape[:2]
                    for tid, (px1, py1, px2, py2) in track_boxes.items():
                        if tid in matched_tracks_this_frame:
                            continue
                        tr = current_shot.tracks[tid]
                        if tr.face_samples:
                            continue
                        if crop_face_attempts.get(tid, 0) >= 3:
                            continue
                        if timestamp - last_crop_face_t.get(tid, -1.0) < 1.0:
                            continue
                        pw, ph = px2 - px1, py2 - py1
                        if pw < 32 or ph < 64 or pw >= 0.30 * fw:
                            continue
                        crop_face_attempts[tid] = crop_face_attempts.get(tid, 0) + 1
                        last_crop_face_t[tid] = timestamp
                        cx1 = max(0, int(round(px1 - 0.1 * pw)))
                        cx2 = min(fw, int(round(px2 + 0.1 * pw)))
                        cy1 = max(0, int(round(py1 - 0.05 * ph)))
                        cy2 = min(fh, int(round(py1 + 0.65 * ph)))
                        if cx2 - cx1 < 32 or cy2 - cy1 < 32:
                            continue
                        crop = frame[cy1:cy2, cx1:cx2]
                        crop_faces = self._detect_faces(crop, pad_fallback=False)
                        if crop_faces:
                            best_cf = max(crop_faces, key=lambda f: float(getattr(f, "det_score", 0.0)))
                            total_face_count += 1
                            bfx1, bfy1, bfx2, bfy2 = (float(v) for v in best_cf.bbox[:4])
                            fsize = min(max(0.0, bfx2 - bfx1), max(0.0, bfy2 - bfy1))
                            det_score = float(getattr(best_cf, "det_score", 0.0))
                            emb = l2_normalize(best_cf.normed_embedding.tolist())
                            pos_score, neg_score, neg_vetoed = score_face_embedding(
                                emb,
                                usable_refs,
                                negative_embs=negative_embeddings,
                                face_threshold=face_threshold,
                            )
                            if not neg_vetoed:
                                best_face_score = max(best_face_score, pos_score) if best_face_score is not None else pos_score
                            if cover_output is not None and not neg_vetoed and pos_score >= face_threshold:
                                cover_metric = pos_score * min(1.0, fsize / 80.0) * det_score
                                _record_cover_candidate(tr, timestamp, cover_metric, frame)
                            tr.face_samples.append(
                                FaceSample(
                                    time=timestamp,
                                    bbox=(cx1 + bfx1, cy1 + bfy1, cx1 + bfx2, cy1 + bfy2),
                                    det_score=det_score,
                                    face_size=fsize,
                                    pos_score=pos_score,
                                    neg_score=neg_score,
                                    neg_vetoed=neg_vetoed,
                                )
                            )

                if self.appearance_encoder is not None:
                    fh, fw = frame.shape[:2]
                    for tid, (px1, py1, px2, py2) in track_boxes.items():
                        tr = current_shot.tracks[tid]
                        if len(tr.reid_samples) + sum(1 for m_tr, _ in pending_meta if m_tr is tr) >= 12:
                            continue
                        if track_confs.get(tid, 0.0) < 0.45:
                            continue
                        if timestamp - last_reid_t.get(tid, -1.0) < reid_interval:
                            continue
                        ix1, iy1 = max(0, int(round(px1))), max(0, int(round(py1)))
                        ix2, iy2 = min(fw, int(round(px2))), min(fh, int(round(py2)))
                        if iy2 - iy1 < 64 or ix2 - ix1 < 28:
                            continue
                        last_reid_t[tid] = timestamp
                        pending_crops.append(frame[iy1:iy2, ix1:ix2].copy())
                        pending_meta.append((tr, timestamp))
                        if len(pending_crops) >= 24:
                            flush_reid_batch()
        finally:
            capture.release()

        if frame_count == 0:
            raise MediaError("影片沒有可解碼影格")
        tail = last_delta or (1.0 / fps if fps and fps > 0 else None)
        if tail is None:
            raise MediaError("無法確認影片時間範圍")
        duration = previous_time + tail
        if current_shot is not None:
            current_shot.end_time = duration
        flush_reid_batch()

        face_confirmed, face_rejected = classify_tracks_by_face(
            shots, usable_refs, negative_embs=negative_embeddings, face_threshold=face_threshold
        )
        reid_confirmed = (
            match_tracks_by_reid(shots, reid_threshold=reid_threshold, reid_margin=reid_margin)
            if self.enable_reid
            else 0
        )
        segments = build_smart_segments(shots, duration, padding=padding, same_shot_gap=gap)

        if cover_output is not None:
            def _in_segments(ts: float) -> bool:
                return any(float(seg["start"]) <= ts <= float(seg["end"]) for seg in segments)

            def _in_track_window(tr: TrackState, ts: float) -> bool:
                if tr.confirmed_start is not None and tr.confirmed_end is not None:
                    return tr.confirmed_start <= ts <= tr.confirmed_end
                return True

            confirmed_entries = [
                entry for entry in track_cover_best.values()
                if entry[2].status in ("face_confirmed", "reid_confirmed")
            ]
            strict_entries = [
                entry for entry in confirmed_entries
                if _in_track_window(entry[2], entry[1]) and _in_segments(entry[1])
            ]
            chosen_pool = strict_entries or confirmed_entries
            if chosen_pool:
                best_cover_score, _, _, best_cover_frame = max(chosen_pool, key=lambda e: e[0])
            else:
                best_cover_frame = None

        if cover_output is not None and best_cover_frame is not None:
            save_cover_image(self.cv, best_cover_frame, Path(cover_output), width=cover_size[0], height=cover_size[1])

        total_tracks = sum(len(s.tracks) for s in shots)
        if progress_fn is not None:
            progress_fn(
                f"智慧辨識摘要：{len(shots)} 個鏡頭、{total_tracks} 條軌跡、"
                f"人臉確認 {face_confirmed} 條、衣著 Re-ID 補回 {reid_confirmed} 條、輸出 {len(segments)} 段"
            )

        return {
            "state": "candidate" if segments else "no_match",
            "score": best_face_score,
            "faceCount": total_face_count,
            "duration": duration,
            "sampleInterval": 1.0 / max(1.0, track_fps),
            "segments": segments,
            "smartStats": {
                "shots": len(shots),
                "tracks": total_tracks,
                "faceConfirmedTracks": face_confirmed,
                "faceRejectedTracks": face_rejected,
                "reidConfirmedTracks": reid_confirmed,
                "reidEnabled": self.enable_reid,
                "faceThreshold": face_threshold,
            },
        }
