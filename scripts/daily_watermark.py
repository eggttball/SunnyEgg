#!/usr/bin/env python3
"""Timestamp watermark and pending-Reel queue state helpers for daily automation."""
from __future__ import annotations

from datetime import datetime, time, timezone
import json
import os
from pathlib import Path
import re
import tempfile
from zoneinfo import ZoneInfo

from common import MediaError, data_directory, load_manifest, safe_data_path

TAIPEI = ZoneInfo("Asia/Taipei")
DEFAULT_STATE_REL = "auto-daily-state.json"


def parse_since_timestamp(value) -> datetime | None:
    """Parse an ISO-8601 timestamp or YYYY-MM-DD / YYYY/MM/DD date into Taipei-aware datetime."""
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        raise MediaError("since 時間戳格式無效")
    text = value.strip()
    date_match = re.fullmatch(r"(\d{4})[-/](\d{1,2})[-/](\d{1,2})", text)
    if date_match:
        try:
            year, month, day = (int(date_match.group(i)) for i in (1, 2, 3))
            return datetime(year, month, day, 23, 59, 59, tzinfo=TAIPEI)
        except ValueError as error:
            raise MediaError("since 日期無效") from error
    try:
        dt = datetime.fromisoformat(text)
    except ValueError as error:
        raise MediaError("since 時間戳格式無效，請使用 ISO-8601 或 YYYY/MM/DD") from error
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=TAIPEI)
    return dt.astimezone(TAIPEI)


def format_taipei_iso(dt: datetime) -> str:
    """Format an aware datetime as Taipei ISO-8601 seconds string."""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=TAIPEI)
    return dt.astimezone(TAIPEI).isoformat(timespec="seconds")


def max_iso_timestamp(*values: str | None) -> str | None:
    """Return the newest valid timestamp formatted in Taipei ISO-8601, or None."""
    best: datetime | None = None
    for val in values:
        if not val:
            continue
        try:
            dt = parse_since_timestamp(val)
        except MediaError:
            continue
        if dt is not None and (best is None or dt > best):
            best = dt
    return format_taipei_iso(best) if best is not None else None


def seed_watermarks_from_repo(root: Path) -> tuple[str | None, str | None]:
    """Derive initial (lastPhotoPublishedAt, lastReelPublishedAt) from manifest.json and index.html."""
    root = Path(root).resolve()
    photo_ts: str | None = None
    reel_ts: str | None = None
    try:
        manifest = load_manifest(root)
    except MediaError:
        manifest = {"posts": []}

    for post in manifest.get("posts", []):
        if not isinstance(post, dict):
            continue
        pub = post.get("publishedAt")
        if not isinstance(pub, str) or not pub.strip():
            continue
        kind = post.get("kind")
        if kind == "photos":
            photo_ts = max_iso_timestamp(photo_ts, pub)
        elif kind == "video":
            reel_ts = max_iso_timestamp(reel_ts, pub)

    index_path = root / "public" / "index.html"
    if index_path.is_file():
        try:
            html_text = index_path.read_text(encoding="utf-8")
            for match in re.finditer(r'class="featured-reel-date"\s+datetime="(\d{4}-\d{2}-\d{2})"', html_text):
                reel_ts = max_iso_timestamp(reel_ts, f"{match.group(1)}T23:59:59+08:00")
        except OSError:
            pass

    return photo_ts, reel_ts


def _resolve_state_path(root: Path, state_path: Path | str | None = None) -> Path:
    if state_path is not None:
        return Path(state_path).resolve()
    return safe_data_path(root, DEFAULT_STATE_REL)


def load_auto_state(root: Path, state_path: Path | str | None = None) -> dict:
    """Load auto-daily-state.json or return a seeded state dict."""
    root = Path(root).resolve()
    target = _resolve_state_path(root, state_path)
    if target.exists():
        if target.is_symlink():
            raise MediaError("auto-daily-state.json 不能是符號連結")
        try:
            data = json.loads(target.read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            raise MediaError(f"無法讀取 {target.name}：{error}") from error
        if not isinstance(data, dict) or data.get("version") != 1:
            raise MediaError(f"{target.name} 格式不正確")
        data.setdefault("lastPhotoPublishedAt", None)
        data.setdefault("lastReelPublishedAt", None)
        data.setdefault("lastProcessedPublishedAt", max_iso_timestamp(data.get("lastPhotoPublishedAt"), data.get("lastReelPublishedAt")))
        if not isinstance(data.get("pendingReels"), list):
            data["pendingReels"] = []
        data.setdefault("lastRunAt", None)
        data.setdefault("lastSummary", None)
        return data

    photo_ts, reel_ts = seed_watermarks_from_repo(root)
    return {
        "version": 1,
        "lastPhotoPublishedAt": photo_ts,
        "lastReelPublishedAt": reel_ts,
        "lastProcessedPublishedAt": max_iso_timestamp(photo_ts, reel_ts),
        "pendingReels": [],
        "lastRunAt": None,
        "lastSummary": None,
    }


def save_auto_state(root: Path, state: dict, state_path: Path | str | None = None) -> Path:
    """Atomically persist auto-daily-state.json with updated lastProcessedPublishedAt."""
    root = Path(root).resolve()
    data_directory(root, create=True)
    target = _resolve_state_path(root, state_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.is_symlink():
        raise MediaError("auto-daily-state.json 不能是符號連結")

    payload = dict(state)
    payload["version"] = 1
    payload["lastProcessedPublishedAt"] = max_iso_timestamp(
        payload.get("lastPhotoPublishedAt"),
        payload.get("lastReelPublishedAt"),
    )
    encoded = (json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode("utf-8")
    descriptor, temporary = tempfile.mkstemp(prefix=f".{target.name}-", suffix=".tmp", dir=str(target.parent))
    try:
        with os.fdopen(descriptor, "wb") as handle:
            os.fchmod(handle.fileno(), 0o600)
            handle.write(encoded)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, target)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
    return target
