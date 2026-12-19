#!/usr/bin/env python3
"""Unattended daily bot orchestrator: FB token renewal, photos, smart Reels, YT quota retry, cleanup & online sync."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
os.environ.setdefault("OPENCV_LOG_LEVEL", "ERROR")
from pathlib import Path
import re
import subprocess
import sys
import tempfile

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import cleanup_videos
from common import data_directory
import daily
from daily_watermark import TAIPEI, load_auto_state, max_iso_timestamp, save_auto_state
import discover_reels
import facebook_token
import reel_pipeline
import send_gmail
import upload_youtube

ROOT = SCRIPT_DIR.parent
PUBLISH_PREVIEW_RE = re.compile(r"^data/videos/reel-preview-\d+\.png$")
PUBLISH_FIXED_FILES = {"public/index.html", "public/yt-playlist.json", ".gitignore"}


def is_youtube_quota_error(error: Exception) -> bool:
    """Return True if an exception indicates YouTube upload quota/limit exhaustion."""
    msg = str(error)
    if "uploadLimitExceeded" in msg or "quotaExceeded" in msg:
        return True
    if "YouTube 影片上傳失敗" in msg and "HTTP 400" in msg:
        return True
    return isinstance(error, upload_youtube.UploadError) and ("400" in msg or "quota" in msg.lower())


def is_no_candidate_error(error: Exception) -> bool:
    """Return True if a Reel had no matching clips of the target child."""
    msg = str(error)
    return "沒有可匯出的候選時間片段" in msg or "找不到任何片長大於" in msg


def _venv_python(root: Path) -> str:
    candidate = Path(root) / ".venv" / "bin" / "python"
    return str(candidate) if candidate.is_file() else sys.executable


def _run_sync_yt_playlist(root: Path) -> dict:
    script = Path(root) / "scripts" / "sync_yt_playlist.py"
    proc = subprocess.run([_venv_python(root), str(script)], cwd=str(root), capture_output=True, text=True, timeout=180, check=False)
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.strip() or proc.stdout.strip() or f"sync_yt_playlist exited {proc.returncode}")
    return {"ok": True, "message": proc.stdout.strip() or "已同步 YouTube 播放清單"}


def _run_firebase_sync(root: Path) -> dict:
    proc = subprocess.run(["npm", "run", "firebase:sync"], cwd=str(root), capture_output=True, text=True, timeout=600, check=False)
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.strip() or proc.stdout.strip() or f"firebase:sync exited {proc.returncode}")
    return {"ok": True, "message": "已同步精選照片至 SunnyEggMedia 與 Firestore"}


def _is_publish_artifact(rel_path: str) -> bool:
    return rel_path in PUBLISH_FIXED_FILES or bool(PUBLISH_PREVIEW_RE.fullmatch(rel_path))


def _run_git_publish(root: Path, run_date_str: str) -> dict:
    status_proc = subprocess.run(
        ["git", "-C", str(root), "status", "--porcelain"],
        capture_output=True,
        text=True,
        check=False,
    )
    if status_proc.returncode != 0:
        raise RuntimeError(status_proc.stderr.strip() or "無法檢查 git status")

    changed_publish: list[str] = []
    for line in status_proc.stdout.splitlines():
        if len(line) < 4:
            continue
        raw_path = line[3:].strip()
        if " -> " in raw_path:
            raw_path = raw_path.split(" -> ", 1)[1].strip()
        raw_path = raw_path.strip('"')
        if _is_publish_artifact(raw_path):
            changed_publish.append(raw_path)

    if not changed_publish:
        return {"pushed": False, "files": [], "message": "沒有需要推送的網站檔案變更"}

    add_proc = subprocess.run(["git", "-C", str(root), "add", "--", *changed_publish], capture_output=True, text=True, check=False)
    if add_proc.returncode != 0:
        raise RuntimeError(add_proc.stderr.strip() or "git add 失敗")

    commit_msg = f"chore(auto): daily media update {run_date_str}"
    commit_proc = subprocess.run(["git", "-C", str(root), "commit", "-m", commit_msg], capture_output=True, text=True, check=False)
    if commit_proc.returncode != 0:
        raise RuntimeError(commit_proc.stderr.strip() or commit_proc.stdout.strip() or "git commit 失敗")

    push_proc = subprocess.run(["git", "-C", str(root), "push", "origin", "main"], capture_output=True, text=True, check=False)
    if push_proc.returncode != 0:
        raise RuntimeError(push_proc.stderr.strip() or push_proc.stdout.strip() or "git push 失敗")

    return {"pushed": True, "files": changed_publish, "message": f"已 commit 並 push {len(changed_publish)} 個網站檔案以觸發部署"}


def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, tmp = tempfile.mkstemp(prefix=f".{path.name}-", dir=str(path.parent))
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            os.fchmod(handle.fileno(), 0o600)
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def format_daily_summary(summary: dict) -> str:
    """Render a concise Traditional Chinese report suitable for Muse AI Bot / email."""
    lines = [
        f"SunnyEgg 每日自動任務摘要（{summary['finishedAt']}）",
        f"整體狀態：{summary['state']}",
        "",
        f"1. FB Token：{summary['token'].get('message', summary['token'].get('state'))}",
    ]
    p = summary["photos"]
    lines.append(
        f"2. 照片處理（since={p.get('since') or '未設定'}）："
        f"狀態 {p['state']}、新處理貼文 {p.get('processedPosts', 0)} 篇、"
        f"候選照片 {p.get('candidatePhotos', 0)} 張、略過 {p.get('skippedPosts', 0)} 篇"
    )
    if p.get("message"):
        lines.append(f"   說明：{p['message']}")

    r = summary["reels"]
    lines.append(
        f"3. 影片 Reel（since={r.get('since') or '未設定'}）："
        f"新發現 {r.get('discoveredCount', 0)} 支、成功上傳 {len(r.get('uploaded', []))} 支、"
        f"無目標片段 {len(r.get('noMatch', []))} 支、待補傳 {len(r.get('pending', []))} 支"
    )
    for item in r.get("uploaded", []):
        lines.append(f"   - 已上傳：{item.get('publishedDate') or ''} {item.get('reelId')} -> {item.get('youtubeUrl')}")
    for item in r.get("pending", []):
        lines.append(f"   - 待補傳（保留檔案）：{item.get('reelId')}（{item.get('reason', 'pending')}）")

    def _count(val) -> int:
        if isinstance(val, bool):
            return 0
        if isinstance(val, int):
            return val
        if isinstance(val, (list, tuple, set)):
            return len(val)
        return 0

    c = summary["cleanup"]
    if c.get("skipped"):
        lines.append(f"4. 空間清理：已暫停保留（{c.get('reason')}）")
    else:
        dl_cnt = _count(c.get("removedDownloads", 0))
        media_cnt = _count(c.get("removedMediaMp4s", c.get("removedMedia", 0)))
        clip_cnt = _count(c.get("removedClipBatches", 0))
        freed = c.get("freedFormatted") or c.get("freedMB") or "0.0 MB"
        lines.append(
            f"4. 空間清理：刪除下載 {dl_cnt} 檔、原片 {media_cnt} 檔、剪輯批次 {clip_cnt} 個、釋放 {freed}"
        )

    d = summary["deploy"]
    lines.append(
        f"5. 線上同步（sunnyegg.web.app）：YT清單={d['ytPlaylist'].get('message')}｜"
        f"照片同步={d['firebaseSync'].get('message')}｜Git推送={d['gitPublish'].get('message')}"
    )
    lines.append(
        f"6. 日期浮水印：照片={summary['watermarks'].get('lastPhotoPublishedAt') or '無'}｜"
        f"影片={summary['watermarks'].get('lastReelPublishedAt') or '無'}"
    )
    if summary.get("errors"):
        lines.append("")
        lines.append("注意事項／錯誤：")
        for err in summary["errors"]:
            lines.append(f"- {err}")
    return "\n".join(lines)


def _load_job_threshold(root: Path) -> float:
    job_path = Path(root) / "config" / "job.json"
    if job_path.is_file():
        try:
            cfg = json.loads(job_path.read_text(encoding="utf-8"))
            val = cfg.get("threshold", 0.5)
            if isinstance(val, (int, float)) and 0 < float(val) <= 1:
                return float(val)
        except (OSError, ValueError):
            pass
    return 0.5


def run_auto_daily(
    root: Path = ROOT,
    *,
    env_file: Path | None = None,
    state_file: Path | None = None,
    since_override: str | None = None,
    max_scrolls: int | None = None,
    max_reels_per_run: int = 5,
    dry_run: bool = False,
    skip_deploy: bool = False,
    skip_photos: bool = False,
    skip_reels: bool = False,
    skip_token_check: bool = False,
    skip_notify: bool = False,
    notify_to: str | None = send_gmail.DEFAULT_TO,
    token_exchange_fn=None,
    daily_runner_fn=None,
    reel_discover_fn=None,
    pipeline_runner_fn=None,
    cleanup_fn=None,
    sync_yt_fn=None,
    firebase_sync_fn=None,
    git_publish_fn=None,
    notify_fn=None,
    progress_fn=None,
) -> dict:
    """Execute one full unattended daily cycle and return structured summary."""
    def log(msg: str) -> None:
        if progress_fn is not None:
            progress_fn(msg)

    root = Path(root).resolve()
    env_path = Path(env_file).resolve() if env_file is not None else (root / ".env")
    state = load_auto_state(root, state_path=state_file)
    photo_since = since_override or state.get("lastPhotoPublishedAt")
    reel_since = since_override or state.get("lastReelPublishedAt")

    now_taipei = datetime.now(timezone.utc).astimezone(TAIPEI)
    run_started_at = now_taipei.isoformat(timespec="seconds")
    errors: list[str] = []

    # 1. Auto-renew FB token (< 50 days remaining -> exchange to ~60 days)
    token_info = {"state": "skipped", "message": "已略過權杖檢查"}
    if not skip_token_check:
        log("[1/6] 檢查 FB Token...")
        if not env_path.is_file():
            token_info = {"state": "missing_env", "message": "找不到 .env 設定檔，略過 FB 權杖檢查"}
        else:
            if dry_run and token_exchange_fn is None:
                token_call = lambda p: facebook_token.status(p)
            else:
                token_call = token_exchange_fn or (lambda p: facebook_token.exchange(p))
            try:
                res = token_call(env_path)
                token_info = {
                    "state": res.get("status") or res.get("state") or "ok",
                    "expiresAt": res.get("expiresAt"),
                    "message": res.get("message", "FB Token 有效"),
                }
            except facebook_token.TokenError as err:
                token_info = {"state": err.reason, "message": str(err)}
                if err.reason == "expired":
                    errors.append(f"FB Token 已過期：{err}")
            except Exception as err:
                token_info = {"state": "error", "message": f"FB Token 檢查失敗：{err}"}
        log(f"  -> {token_info.get('message', token_info.get('state'))}")
    else:
        log("[1/6] 已略過 FB Token 檢查")

    # 2. Photos daily run (strictly > photo_since)
    photos_summary = {
        "since": photo_since,
        "state": "skipped",
        "processedPosts": 0,
        "candidatePhotos": 0,
        "skippedPosts": 0,
        "latestPublishedAt": None,
        "message": "已略過照片掃描",
    }
    new_photo_watermark = state.get("lastPhotoPublishedAt")
    if not skip_photos:
        log(f"[2/6] 掃描新照片（since={photo_since or '未設定'}，瀏覽器捲動與比對需要 1–2 分鐘）...")
        run_daily_call = daily_runner_fn or daily.run_daily
        threshold = _load_job_threshold(root)
        env_arg = env_path if env_path.is_file() else None
        report = run_daily_call(
            root,
            simulate=False,
            dry_run=dry_run,
            threshold=threshold,
            env_file=env_arg,
            max_scrolls=max_scrolls,
            since_timestamp=photo_since,
        )
        if not dry_run and report.get("reason") == "credentials" and token_info.get("state") != "expired" and env_path.is_file() and not skip_token_check:
            exchange_call = token_exchange_fn or (lambda p: facebook_token.exchange(p))
            try:
                retry_tok = exchange_call(env_path)
                token_info = {"state": retry_tok.get("status", "exchanged"), "message": retry_tok.get("message", "已更新 FB Token")}
                if retry_tok.get("status") == "exchanged":
                    report = run_daily_call(
                        root,
                        simulate=False,
                        dry_run=dry_run,
                        threshold=threshold,
                        env_file=env_arg,
                        max_scrolls=max_scrolls,
                        since_timestamp=photo_since,
                    )
            except Exception as err:
                errors.append(f"FB Token 重試失敗：{err}")

        counts = report.get("counts") or {}
        photo_msg = report.get("message", "")
        if dry_run and report.get("state") == "complete":
            photo_msg = f"{photo_msg}（試跑模式未寫入相簿）" if photo_msg else "試跑模式未寫入相簿"
        photos_summary = {
            "since": photo_since,
            "state": report.get("state", "failed"),
            "processedPosts": counts.get("processedPosts", 0),
            "candidatePhotos": counts.get("candidatePhotos", 0),
            "skippedPosts": counts.get("skippedPosts", 0),
            "latestPublishedAt": report.get("latestPublishedAt"),
            "message": photo_msg,
        }
        log(f"  -> 照片狀態 {photos_summary['state']}：新處理 {photos_summary['processedPosts']} 篇、候選 {photos_summary['candidatePhotos']} 張")
        if report.get("state") == "complete" or (report.get("state") == "partial" and counts.get("failedPosts", 0) == 0):
            new_photo_watermark = max_iso_timestamp(new_photo_watermark, report.get("latestPublishedAt"))
        else:
            errors.append(f"照片處理未完全成功（{report.get('state')}）：{report.get('message')}")
    else:
        log("[2/6] 已略過照片掃描")

    # 3 & 4. Reels discovery + pending retry queue + pipeline processing
    pending_before = [dict(item) for item in state.get("pendingReels", []) if isinstance(item, dict) and item.get("sourceUrl")]
    uploaded_reels: list[dict] = []
    no_match_reels: list[dict] = []
    failed_reels: list[dict] = []
    next_pending_reels: list[dict] = []
    discovered_reels: list[dict] = []
    discovery_ok = False
    max_discovered_reel_ts: str | None = None
    youtube_quota_exceeded = False
    new_reel_watermark = state.get("lastReelPublishedAt")

    if not skip_reels:
        log(f"[3/6] 掃描新 Facebook Reels（since={reel_since or '未設定'}）...")
        pending_ids = {str(item.get("reelId") or "") for item in pending_before}
        discover_call = reel_discover_fn or discover_reels.discover_new_reels
        disc = discover_call(
            root,
            since_timestamp=reel_since,
            max_scrolls=max_scrolls or 6,
            exclude_ids=pending_ids,
        )
        if disc.get("state") == "blocked":
            errors.append(f"Reels 掃描受阻：{disc.get('message')}")
            log(f"  -> Reels 掃描受阻：{disc.get('message')}")
        else:
            discovery_ok = True
            discovered_reels = list(disc.get("reels") or [])
            max_discovered_reel_ts = disc.get("latestPublishedAt")
            log(f"  -> 新發現 {len(discovered_reels)} 支、待補傳 {len(pending_before)} 支")

        queue_map: dict[str, dict] = {}
        for item in pending_before + discovered_reels:
            rid = str(item.get("reelId") or "")
            if rid and rid not in queue_map:
                queue_map[rid] = item
        queue = sorted(queue_map.values(), key=lambda r: (r.get("publishedAt") or "", r.get("reelId") or ""))

        def _non_interactive_prompt(_msg):
            raise reel_pipeline.PipelineError("無人值守模式無法互動輸入日期")

        pipeline_call = pipeline_runner_fn or reel_pipeline.run_pipeline
        to_process = queue[:max_reels_per_run]
        deferred_overflow = queue[max_reels_per_run:]

        log(f"[4/6] 處理 Reels（共 {len(to_process)} 支）...")
        for item in to_process:
            if youtube_quota_exceeded:
                next_pending_reels.append({**item, "reason": "youtube_quota_exceeded"})
                continue
            try:
                pub_date_for_run = item.get("publishedDate")
                if not pub_date_for_run and reel_discover_fn is None:
                    fallback_meta = discover_reels.probe_reel_browser(item["sourceUrl"], root=root)
                    if fallback_meta and fallback_meta.get("publishedDate"):
                        pub_date_for_run = fallback_meta["publishedDate"]
                        item["publishedDate"] = fallback_meta["publishedDate"]
                        item["publishedAt"] = fallback_meta.get("publishedAt")
                res = pipeline_call(
                    item["sourceUrl"],
                    root=root,
                    published_date=pub_date_for_run,
                    no_browser=True,
                    dry_run=dry_run,
                    prompt_fn=_non_interactive_prompt,
                    progress_fn=lambda msg: log(f"  {msg}"),
                )
                uploaded_reels.append({
                    "reelId": item.get("reelId"),
                    "sourceUrl": item.get("sourceUrl"),
                    "publishedDate": res.get("publishedDate") or item.get("publishedDate"),
                    "youtubeUrl": res.get("youtubeUrl"),
                    "duration": res.get("duration"),
                })
                new_reel_watermark = max_iso_timestamp(new_reel_watermark, item.get("publishedAt"))
            except Exception as err:
                if is_no_candidate_error(err):
                    no_match_reels.append({"reelId": item.get("reelId"), "sourceUrl": item.get("sourceUrl")})
                    new_reel_watermark = max_iso_timestamp(new_reel_watermark, item.get("publishedAt"))
                elif is_youtube_quota_error(err):
                    youtube_quota_exceeded = True
                    next_pending_reels.append({**item, "reason": "youtube_quota_exceeded"})
                    errors.append(f"YouTube 上傳達到每日上限，保留檔案至隔天續傳（{item.get('reelId')}）")
                else:
                    failed_reels.append({"reelId": item.get("reelId"), "error": str(err)})
                    next_pending_reels.append({**item, "reason": "error"})
                    errors.append(f"Reel 處理失敗（{item.get('reelId')}）：{err}")

        for item in deferred_overflow:
            next_pending_reels.append({**item, "reason": item.get("reason") or "deferred_batch_limit"})

        if discovery_ok and max_discovered_reel_ts:
            new_reel_watermark = max_iso_timestamp(new_reel_watermark, max_discovered_reel_ts)
    else:
        log("[3/6] 已略過 Reels 掃描")
        log("[4/6] 已略過 Reels 處理")

    # 5. Conditional cleanup: ONLY if no YT quota error and no pending Reels remain
    log("[5/6] 空間清理...")
    if dry_run:
        cleanup_summary = {"skipped": True, "reason": "dry_run"}
        log("  -> 試跑模式略過清理")
    elif youtube_quota_exceeded or next_pending_reels:
        cleanup_summary = {
            "skipped": True,
            "reason": "pending_youtube_uploads",
            "pendingCount": len(next_pending_reels),
        }
        log(f"  -> 尚有 {len(next_pending_reels)} 支待補傳，暫停清理")
    else:
        cleanup_call = cleanup_fn or (lambda r: cleanup_videos.cleanup_videos(r, dry_run=False))
        cleanup_summary = {"skipped": False, **cleanup_call(root)}
        freed_text = cleanup_summary.get("freedFormatted") or cleanup_summary.get("freedMB") or "0.0 MB"
        log(f"  -> 已清理 {freed_text}")

    # 6. Online sync (sunnyegg.web.app + YT playlist)
    log("[6/6] 同步線上網站與播放清單...")
    deploy_summary = {
        "ytPlaylist": {"ok": True, "message": "無新影片需更新"},
        "firebaseSync": {"ok": True, "message": "無新照片需同步"},
        "gitPublish": {"pushed": False, "files": [], "message": "未執行推送"},
    }
    if not dry_run and not skip_deploy:
        try:
            deploy_summary["ytPlaylist"] = (sync_yt_fn or _run_sync_yt_playlist)(root)
        except Exception as err:
            deploy_summary["ytPlaylist"] = {"ok": False, "message": f"失敗：{err}"}
            errors.append(f"YT 播放清單同步失敗：{err}")

        if photos_summary["candidatePhotos"] > 0 or photos_summary["processedPosts"] > 0:
            try:
                deploy_summary["firebaseSync"] = (firebase_sync_fn or _run_firebase_sync)(root)
            except Exception as err:
                deploy_summary["firebaseSync"] = {"ok": False, "message": f"失敗：{err}"}
                errors.append(f"Firebase 照片同步失敗：{err}")

        try:
            deploy_summary["gitPublish"] = (git_publish_fn or _run_git_publish)(root, now_taipei.strftime("%Y-%m-%d"))
        except Exception as err:
            deploy_summary["gitPublish"] = {"pushed": False, "files": [], "message": f"失敗：{err}"}
            errors.append(f"Git 自動推送失敗：{err}")

    # 7. Persist watermark state & summary
    finished_at = datetime.now(timezone.utc).astimezone(TAIPEI).isoformat(timespec="seconds")
    if youtube_quota_exceeded or next_pending_reels or (errors and not uploaded_reels and photos_summary["state"] not in {"complete", "skipped"}):
        overall_state = "partial" if (uploaded_reels or photos_summary["processedPosts"] or photos_summary["state"] == "complete") else "blocked"
    elif errors:
        overall_state = "partial"
    else:
        overall_state = "complete"

    state["lastPhotoPublishedAt"] = new_photo_watermark
    state["lastReelPublishedAt"] = new_reel_watermark
    state["pendingReels"] = next_pending_reels
    state["lastRunAt"] = finished_at

    summary = {
        "version": 1,
        "state": overall_state,
        "dryRun": dry_run,
        "startedAt": run_started_at,
        "finishedAt": finished_at,
        "token": token_info,
        "photos": photos_summary,
        "reels": {
            "since": reel_since,
            "discoveredCount": len(discovered_reels),
            "pendingBeforeCount": len(pending_before),
            "uploaded": uploaded_reels,
            "noMatch": no_match_reels,
            "failed": failed_reels,
            "pending": next_pending_reels,
            "youtubeQuotaExceeded": youtube_quota_exceeded,
        },
        "cleanup": cleanup_summary,
        "deploy": deploy_summary,
        "watermarks": {
            "lastPhotoPublishedAt": new_photo_watermark,
            "lastReelPublishedAt": new_reel_watermark,
            "lastProcessedPublishedAt": max_iso_timestamp(new_photo_watermark, new_reel_watermark),
        },
        "errors": errors,
    }
    summary_text = format_daily_summary(summary)
    summary["summaryText"] = summary_text
    state["lastSummary"] = {
        "finishedAt": finished_at,
        "state": overall_state,
        "uploadedReels": len(uploaded_reels),
        "pendingReels": len(next_pending_reels),
        "candidatePhotos": photos_summary["candidatePhotos"],
    }

    if not dry_run:
        save_auto_state(root, state, state_path=state_file)
        runs_dir = data_directory(root, create=True) / "runs"
        _atomic_write_text(runs_dir / "auto-daily-latest.json", json.dumps(summary, ensure_ascii=False, indent=2) + "\n")
        _atomic_write_text(runs_dir / "auto-daily-latest.txt", summary_text + "\n")

    # 8. Notify Muse AI Bot via least-privilege Gmail API (gmail.send)
    notify_summary = {"state": "skipped", "to": notify_to, "message": "未寄送"}
    if dry_run:
        notify_summary = {"state": "skipped", "to": notify_to, "message": "試跑模式不寄送通知信"}
    elif skip_notify or not notify_to:
        notify_summary = {"state": "skipped", "to": notify_to, "message": "已略過通知信"}
    else:
        token_path = root / "data/gmail-oauth-token.json"
        if notify_fn is None and not token_path.is_file():
            notify_summary = {
                "state": "not_authorized",
                "to": notify_to,
                "message": "尚未完成 Gmail OAuth 授權（請執行 .venv/bin/python scripts/send_gmail.py auth）",
            }
            log(f"  -> 略過寄信：{notify_summary['message']}")
        else:
            subject = f"[SunnyEgg 每日摘要] {now_taipei.strftime('%Y-%m-%d')}（{overall_state}）"
            email_body = summary_text
            cron_log = root / "data/runs/cron-daily.log"
            if errors and cron_log.is_file():
                try:
                    tail_lines = cron_log.read_text(encoding="utf-8", errors="replace").splitlines()[-30:]
                    if tail_lines:
                        email_body += "\n\n--- cron-daily.log 最後 30 行 ---\n" + "\n".join(tail_lines)
                except OSError:
                    pass
            try:
                send_call = notify_fn or (
                    lambda to_addr, subj, body: send_gmail.send_email(
                        to_addr, subj, body, root=root, token_file=token_path, interactive=False
                    )
                )
                send_res = send_call(notify_to, subject, email_body)
                notify_summary = {
                    "state": "sent",
                    "to": notify_to,
                    "messageId": send_res.get("messageId") if isinstance(send_res, dict) else None,
                    "message": f"已寄送每日摘要至 {notify_to}",
                }
                log(f"  -> {notify_summary['message']}")
            except Exception as err:
                notify_summary = {"state": "failed", "to": notify_to, "message": f"寄信失敗：{err}"}
                log(f"  -> {notify_summary['message']}")
    summary["notify"] = notify_summary

    return summary


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="SunnyEgg 每日全自動總控腳本（供本機 Muse AI Bot / 排程呼叫）")
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--env-file", type=Path, help="私密 .env 設定檔路徑（預設專案根目錄 .env）")
    parser.add_argument("--state-file", type=Path, help="日期浮水印設定檔（預設 data/auto-daily-state.json）")
    parser.add_argument("--since", help="覆寫本次掃描起始時間戳（ISO-8601 或 YYYY/MM/DD）")
    parser.add_argument("--max-scrolls", type=int, help="瀏覽器掃描捲動次數上限")
    parser.add_argument("--max-reels-per-run", type=int, default=5, help="單次最多處理的 Reel 數量（預設 5）")
    parser.add_argument("--dry-run", action="store_true", help="試跑模式：不上傳 YT、不清理空間、不部署也不更新設定檔")
    parser.add_argument("--skip-deploy", action="store_true", help="略過線上同步與 git push")
    parser.add_argument("--skip-photos", action="store_true", help="略過照片抓取與辨識")
    parser.add_argument("--skip-reels", action="store_true", help="略過 Reels 抓取與處理")
    parser.add_argument("--skip-token-check", action="store_true", help="略過 FB Token 自動續期檢查")
    parser.add_argument("--skip-notify", action="store_true", help="略過寄送每日摘要至 Muse 信箱")
    parser.add_argument("--notify-to", default=send_gmail.DEFAULT_TO, help=f"每日摘要收件信箱（預設 {send_gmail.DEFAULT_TO}）")
    parser.add_argument("--json", action="store_true", help="以 JSON 格式輸出完整執行摘要")
    args = parser.parse_args(argv)

    summary = run_auto_daily(
        args.root,
        env_file=args.env_file,
        state_file=args.state_file,
        since_override=args.since,
        max_scrolls=args.max_scrolls,
        max_reels_per_run=args.max_reels_per_run,
        dry_run=args.dry_run,
        skip_deploy=args.skip_deploy,
        skip_photos=args.skip_photos,
        skip_reels=args.skip_reels,
        skip_token_check=args.skip_token_check,
        skip_notify=args.skip_notify,
        notify_to=args.notify_to,
        progress_fn=(None if args.json else (lambda msg: print(msg, file=sys.stderr, flush=True))),
    )
    if args.json:
        print(json.dumps(summary, ensure_ascii=False, indent=2))
    else:
        print(summary["summaryText"])

    if summary["state"] == "complete":
        return 0
    if summary["state"] == "partial":
        return 2
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
