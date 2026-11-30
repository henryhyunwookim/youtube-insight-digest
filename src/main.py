"""
YouTube Insight Digest - Main Orchestration Pipeline.

Purpose:
    Coordinates end-to-end execution:
    1. Validates Google Gmail OAuth credentials and loads the shared cloud user profile.
    2. Scans configured YouTube channels via RSS feeds (with web fallback) for new uploads.
    3. Runs hybrid pre-flight triage (watch-page metadata, duration gating, and cached transcripts).
    4. Holistically ranks all eligible videos via Gemini and selects up to Top N (default: 5).
    5. Synthesizes deep executive briefings only for the selected Top N videos.
    6. Builds and delivers a responsive HTML email digest (with concise rationale & 'Also Published' links).
    7. Persists all scanned candidate video IDs to state.json to keep future digests fresh.

CLI Usage:
    # Standard daily run (default 24h lookback, Top 5 cap):
    python -m src.main

    # Test run without sending email (saves preview to OS temp directory):
    python -m src.main --dry-run

    # Override maximum summarized videos (0 = unlimited):
    python -m src.main --max-videos 3 --dry-run

    # Inspect active shared cloud user profile from GCS:
    python -m src.main --show-profile

    # Interactive Gmail OAuth login / refresh token setup:
    python -m src.main --auth

    # Custom lookback window (e.g. 48 hours):
    python -m src.main --hours 48

    # Scan a specific channel only:
    python -m src.main --channel @LangChain
"""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import os
import sys
import time
import zoneinfo
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

# Ensure UTF-8 output encoding across Windows consoles
if sys.stdout and hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
if sys.stderr and hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8")

import tempfile

from src.auth import authenticate_gmail
from src.config import (
    BASE_DIR,
    TIMEZONE,
    DEFAULT_LOOKBACK_HOURS,
    RECIPIENT_EMAIL,
    MIN_VIDEO_DURATION_SECONDS,
    MAX_VIDEO_DURATION_SECONDS,
    MAX_TRANSCRIPT_TRIAGE_CANDIDATES,
)
from src.profile import load_user_profile, resolve_max_digest_videos
from src.ranker import VideoRanker
from src.storage import log_execution
from src.youtube_monitor import (
    scan_for_new_videos,
    save_state,
    load_state,
    load_channels,
    sync_channels_to_cloud,
    resolve_channel_id,
    fetch_channel_rss,
    fetch_channel_web_videos
)
from src.transcript_fetcher import (
    build_ranking_excerpt,
    fetch_video_page_metadata,
    fetch_video_transcript,
)
from src.summarizer import VideoSummarizer
from src.email_sender import EmailSender


def _compute_age_hours(published_iso: str, now_utc: datetime) -> float:
    """Computes video age in hours (clamped >= 0.5h to prevent view-velocity spikes)."""
    if not published_iso:
        return 12.0
    try:
        pub_dt = datetime.fromisoformat(published_iso.replace("Z", "+00:00"))
        if pub_dt.tzinfo is None:
            pub_dt = pub_dt.replace(tzinfo=timezone.utc)
        delta_hours = (now_utc - pub_dt).total_seconds() / 3600.0
        return max(0.5, round(delta_hours, 2))
    except Exception:
        return 12.0


def _select_transcript_triage_ids(candidates: list[dict[str, Any]], cap: int) -> set[str]:
    """
    Chooses up to `cap` duration-valid videos for transcript pre-fetching during triage.
    On normal days (<= cap), all videos are selected. During massive channel bursts,
    uses round-robin across channels sorted by velocity/recency so every channel gets
    fair transcript coverage while staying well inside Cloud Run's timeout.
    """
    if len(candidates) <= cap:
        return {str(v.get("video_id") or "") for v in candidates}

    by_channel: dict[str, list[dict[str, Any]]] = {}
    for vid in candidates:
        ch = str(vid.get("channel_name") or "Unknown")
        by_channel.setdefault(ch, []).append(vid)

    for vids in by_channel.values():
        vids.sort(
            key=lambda v: (
                float(v.get("views_per_hour") or -1.0),
                str(v.get("published_iso") or ""),
            ),
            reverse=True,
        )

    selected_ids: set[str] = set()
    channel_names = list(by_channel.keys())
    idx = 0
    while len(selected_ids) < cap:
        added_this_round = False
        for ch in channel_names:
            vids = by_channel[ch]
            if idx < len(vids):
                selected_ids.add(str(vids[idx].get("video_id") or ""))
                added_this_round = True
                if len(selected_ids) >= cap:
                    break
        if not added_this_round:
            break
        idx += 1

    return selected_ids


def run_pipeline(
    hours_back: int = DEFAULT_LOOKBACK_HOURS,
    dry_run: bool = False,
    target_channel: str | None = None,
    ignore_state: bool = False,
    trigger_source: str = "cli",
    preview_output: str | None = None,
    max_videos: int | None = None,
) -> dict[str, Any]:
    """
    Executes the full YouTube monitor, hybrid triage & holistic ranking,
    Top-N transcript synthesis, and email delivery workflow.

    Returns:
        dict[str, Any]: Execution summary with 'success', 'stats', and 'error'.
    """
    stats: dict[str, Any] = {
        "new_videos_found": 0,
        "eligible_videos_count": 0,
        "selected_videos_count": 0,
        "skipped_by_ranking_count": 0,
        "digests_generated": 0,
        "max_videos_limit": 0,
        "ranking_applied": False,
        "ranking_fallback_used": False,
        "email_sent": False,
        "preview_file": None,
    }

    try:
        # Step 1: Resolve current operational date & time in target timezone (e.g. Asia/Tokyo)
        try:
            tz = zoneinfo.ZoneInfo(TIMEZONE)
            local_now = datetime.now(tz)
        except Exception:
            local_now = datetime.now()

        date_str = local_now.strftime("%B %d, %Y (%H:%M %Z)")

        # Load shared cloud user profile (read-only from GCS; zero local profile file)
        user_profile = load_user_profile()
        effective_max_videos = resolve_max_digest_videos(user_profile, override=max_videos)
        stats["max_videos_limit"] = effective_max_videos
        cap_display = str(effective_max_videos) if effective_max_videos > 0 else "Unlimited"

        print("===========================================================================")
        print(f" YouTube Intelligence Digest Pipeline - {date_str}")
        print(f" Lookback: {hours_back} hours | Max Videos: {cap_display} | Mode: {'DRY RUN' if dry_run else 'LIVE'}")
        print("===========================================================================")

        # Step 2: Pre-flight Gmail OAuth credential validation (unless dry-run without credentials)
        email_sender = None
        if not dry_run:
            print("[Step 1/5] Verifying Gmail authentication...")
            creds = authenticate_gmail()
            email_sender = EmailSender(creds=creds)
        else:
            print("[Step 1/5] Dry run mode enabled: Gmail email dispatch will be bypassed.")

        # Step 3: Scan YouTube channels for new video releases
        print("[Step 2/5] Scanning YouTube channels for new uploads...")
        channels = load_channels()
        new_videos, state = scan_for_new_videos(
            hours_back=hours_back,
            target_channel_id=target_channel,
            ignore_state=ignore_state
        )
        stats["new_videos_found"] = len(new_videos)

        digests: list[dict[str, Any]] = []
        eligible_candidates: list[dict[str, Any]] = []
        skipped_candidates: list[dict[str, Any]] = []

        if not new_videos:
            print("[Step 2/5] No new videos detected within the lookback window.")
        else:
            # Step 4: Hybrid pre-flight triage (watch-page metadata + duration gate + cached transcripts)
            print(f"[Step 3/5] Running hybrid pre-flight triage on {len(new_videos)} new video(s)...")
            now_utc = datetime.now(timezone.utc)

            # 4a. Fetch watch-page metadata with gentle concurrency (single HTTP GET per video)
            meta_workers = max(1, min(2, len(new_videos)))
            page_meta_map: dict[str, dict[str, Any]] = {}
            with ThreadPoolExecutor(max_workers=meta_workers) as pool:
                futures = {
                    pool.submit(fetch_video_page_metadata, str(v["video_id"])): str(v["video_id"])
                    for v in new_videos
                }
                for fut, vid_id in futures.items():
                    try:
                        page_meta_map[vid_id] = fut.result()
                    except Exception:
                        page_meta_map[vid_id] = {
                            "duration_seconds": None,
                            "view_count": None,
                            "short_description": "",
                            "keywords": [],
                        }

            # 4b. Enrich video metadata and apply primary duration gate
            duration_valid_videos: list[dict[str, Any]] = []
            for idx, vid in enumerate(new_videos, start=1):
                vid_id = str(vid["video_id"])
                title = vid["title"]
                channel = vid["channel_name"]
                page_meta = page_meta_map.get(vid_id, {})

                duration_sec = page_meta.get("duration_seconds")
                view_count = page_meta.get("view_count")
                age_hours = _compute_age_hours(str(vid.get("published_iso") or ""), now_utc)
                views_per_hour = (
                    round(float(view_count) / age_hours, 1)
                    if isinstance(view_count, int) and view_count >= 0
                    else None
                )

                enriched_vid = dict(vid)
                enriched_vid["duration_seconds"] = duration_sec
                enriched_vid["view_count"] = view_count
                enriched_vid["age_hours"] = age_hours
                enriched_vid["views_per_hour"] = views_per_hour
                enriched_vid["keywords"] = page_meta.get("keywords") or []
                if not enriched_vid.get("description") and page_meta.get("short_description"):
                    enriched_vid["description"] = page_meta["short_description"]

                if duration_sec is not None:
                    duration_mins = round(duration_sec / 60.0, 1)
                    if duration_sec < MIN_VIDEO_DURATION_SECONDS:
                        print(f" -> [{idx}/{len(new_videos)}] Skipping '{title}' ({channel}): duration {duration_mins}m < {MIN_VIDEO_DURATION_SECONDS/60:.1f}m (shorts/teaser).")
                        continue
                    if duration_sec > MAX_VIDEO_DURATION_SECONDS:
                        print(f" -> [{idx}/{len(new_videos)}] Skipping '{title}' ({channel}): duration {duration_mins}m > {MAX_VIDEO_DURATION_SECONDS/60:.1f}m (exceeds 1-hour cap).")
                        continue
                    vph_str = f", {int(round(views_per_hour)):,} views/hr" if views_per_hour is not None else ""
                    print(f" -> [{idx}/{len(new_videos)}] Duration verified: {duration_mins}m ({int(duration_sec)}s{vph_str}) — '{title}' ({channel})")

                duration_valid_videos.append(enriched_vid)

            # 4c. Fetch and cache transcripts gently (sequential with IP-block circuit breaker)
            transcript_target_ids = _select_transcript_triage_ids(
                duration_valid_videos,
                MAX_TRANSCRIPT_TRIAGE_CANDIDATES,
            )
            transcript_cache: dict[str, dict[str, Any]] = {}
            transcript_rate_limited = False
            if transcript_target_ids:
                if len(duration_valid_videos) > len(transcript_target_ids):
                    print(
                        f"    Burst cap active: pre-fetching transcripts for {len(transcript_target_ids)}/"
                        f"{len(duration_valid_videos)} videos (remaining enter ranking with watch-page metadata)."
                    )
                ordered_target_ids = [
                    str(v["video_id"]) for v in duration_valid_videos if str(v["video_id"]) in transcript_target_ids
                ]
                for t_idx, vid_id in enumerate(ordered_target_ids):
                    try:
                        t_data = fetch_video_transcript(vid_id)
                    except Exception:
                        t_data = {
                            "has_transcript": False,
                            "text": "",
                            "timestamped_text": "",
                            "language": "none",
                            "is_generated": False,
                            "duration_estimate_minutes": 0.0,
                            "ip_blocked": False,
                        }
                    transcript_cache[vid_id] = t_data
                    if t_data.get("ip_blocked"):
                        transcript_rate_limited = True
                        print(
                            "    [Transcript] YouTube IP/rate-limit detected; tripping circuit breaker "
                            "and ranking remaining candidates via watch-page metadata."
                        )
                        break
                    if t_idx + 1 < len(ordered_target_ids) and len(ordered_target_ids) > 5:
                        time.sleep(0.2)

            # 4d. Apply secondary duration gate from transcript metadata & build ranking excerpts
            for vid in duration_valid_videos:
                vid_id = str(vid["video_id"])
                title = vid["title"]
                fetched = vid_id in transcript_cache
                transcript_data = transcript_cache.get(vid_id)

                if fetched and transcript_data:
                    est_mins = float(transcript_data.get("duration_estimate_minutes", 0.0) or 0.0)
                    if est_mins > 0:
                        est_sec = est_mins * 60.0
                        if est_sec < MIN_VIDEO_DURATION_SECONDS:
                            print(f"    [Skip] '{title}': transcript duration {est_mins}m < {MIN_VIDEO_DURATION_SECONDS/60:.1f}m (shorts/teaser).")
                            continue
                        if est_sec > MAX_VIDEO_DURATION_SECONDS:
                            print(f"    [Skip] '{title}': transcript duration {est_mins}m > {MAX_VIDEO_DURATION_SECONDS/60:.1f}m (exceeds 1-hour cap).")
                            continue

                excerpt = build_ranking_excerpt(
                    transcript_data,
                    description=str(vid.get("description") or ""),
                )
                eligible_candidates.append(
                    {
                        "metadata": vid,
                        "transcript": transcript_data or {},
                        "transcript_fetched": fetched,
                        "excerpt": excerpt,
                    }
                )

            stats["eligible_videos_count"] = len(eligible_candidates)

            if not eligible_candidates:
                print("[Step 3/5] No eligible videos remained after duration filtering.")
            else:
                # Step 5: Holistic comparative ranking & Top-N briefing synthesis
                ranker = VideoRanker()
                ranking_result = ranker.rank_and_select(
                    eligible_candidates,
                    user_profile=user_profile,
                    max_videos=effective_max_videos,
                )
                selected_candidates = ranking_result["selected"]
                skipped_candidates = ranking_result["skipped"]

                stats["selected_videos_count"] = len(selected_candidates)
                stats["skipped_by_ranking_count"] = len(skipped_candidates)
                stats["ranking_applied"] = bool(ranking_result["was_ranked"])
                stats["ranking_fallback_used"] = bool(ranking_result["fallback_used"])

                if ranking_result["was_ranked"]:
                    print(
                        f"[Step 4/5] Holistically ranked {len(eligible_candidates)} eligible video(s) -> "
                        f"selected Top {len(selected_candidates)} (skipped {len(skipped_candidates)}):"
                    )
                    for sel in selected_candidates:
                        r_info = sel.get("ranking", {})
                        r_num = r_info.get("rank", "?")
                        r_score = r_info.get("score")
                        score_tag = f" [score {r_score}]" if r_score is not None else ""
                        why_str = f" — {r_info['why_selected']}" if r_info.get("why_selected") else ""
                        print(f"    #{r_num}{score_tag} {sel['metadata']['title']} ({sel['metadata']['channel_name']}){why_str}")
                else:
                    print(f"[Step 4/5] Processing {len(selected_candidates)} eligible video(s) via Gemini...")

                summarizer = VideoSummarizer()
                for idx, item in enumerate(selected_candidates, start=1):
                    vid = item["metadata"]
                    vid_id = str(vid["video_id"])
                    title = vid["title"]
                    channel = vid["channel_name"]

                    # Reuse cached transcript; fetch lazily only if a burst-overflow candidate won Top N
                    if item.get("transcript_fetched") and isinstance(item.get("transcript"), dict):
                        transcript_data = item["transcript"]
                    elif transcript_rate_limited:
                        transcript_data = {
                            "has_transcript": False,
                            "text": "",
                            "timestamped_text": "",
                            "language": "none",
                            "is_generated": False,
                            "duration_estimate_minutes": 0.0,
                            "ip_blocked": True,
                        }
                    else:
                        print(f" -> [{idx}/{len(selected_candidates)}] Lazily extracting transcript for selected video: '{title}' ({channel})...")
                        transcript_data = fetch_video_transcript(vid_id)
                        if transcript_data.get("ip_blocked"):
                            transcript_rate_limited = True

                    est_mins = transcript_data.get("duration_estimate_minutes", 0.0)
                    status_ts = f"Yes ({est_mins}m)" if transcript_data.get("has_transcript") else "No (using metadata)"
                    print(f" -> [{idx}/{len(selected_candidates)}] Synthesizing briefing: '{title}' ({channel}) | Transcript: {status_ts}")
                    summary_data = summarizer.summarize_video(vid, transcript_data)

                    digests.append({
                        "metadata": vid,
                        "transcript": transcript_data,
                        "summary": summary_data,
                        "ranking": item.get("ranking", {}),
                    })

        stats["digests_generated"] = len(digests)

        # Step 6: Email delivery or HTML preview generation
        print("[Step 5/5] Finalizing digest delivery...")
        channel_names = [c.get("name", "") for c in channels if c.get("name")]
        skipped_metadata = [c["metadata"] for c in skipped_candidates]

        if dry_run:
            # Generate preview HTML file
            sender = email_sender or EmailSender(creds=None) if (BASE_DIR / "credentials.json").exists() else None
            if sender:
                html_content = sender.build_html_digest(
                    digests,
                    date_str,
                    len(channels),
                    hours_back,
                    channel_names=channel_names,
                    total_eligible_count=len(eligible_candidates),
                    skipped_videos=skipped_metadata,
                )
            else:
                # Fallback template rendering without auth
                dummy_sender = EmailSender.__new__(EmailSender)
                html_content = dummy_sender.build_html_digest(
                    digests,
                    date_str,
                    len(channels),
                    hours_back,
                    channel_names=channel_names,
                    total_eligible_count=len(eligible_candidates),
                    skipped_videos=skipped_metadata,
                )

            if preview_output:
                preview_path = Path(preview_output)
            else:
                preview_path = Path(tempfile.gettempdir()) / "youtube_digest_preview.html"

            with open(preview_path, "w", encoding="utf-8") as pf:
                pf.write(html_content)

            stats["preview_file"] = str(preview_path)
            print(f"[Step 5/5] Dry run successful! HTML preview generated at: {preview_path}")
        else:
            if email_sender:
                print(f"[Step 5/5] Dispatching HTML digest email to {RECIPIENT_EMAIL}...")
                email_sender.send_digest_email(
                    digests=digests,
                    date_str=date_str,
                    monitored_channels_count=len(channels),
                    hours_back=hours_back,
                    channel_names=channel_names,
                    total_eligible_count=len(eligible_candidates),
                    skipped_videos=skipped_metadata,
                )
                stats["email_sent"] = True

                # Mark ALL scanned candidate video IDs as processed so skipped videos do not reappear later
                processed = state.setdefault("processed_video_ids", {})
                for v in new_videos:
                    processed[v["video_id"]] = datetime.now(timezone.utc).isoformat()
                save_state(state)
                print(f"[Step 5/5] State saved with {len(new_videos)} processed video ID(s).")

        print("===========================================================================")
        print(" Pipeline execution finished successfully.")
        print("===========================================================================")
        log_execution(
            success=True,
            stats=stats,
            error=None,
            trigger_source=trigger_source
        )
        return {"success": True, "stats": stats, "error": None}

    except Exception as exc:
        print(f"\n[Pipeline Error] Execution halted: {exc}", file=sys.stderr)
        log_execution(
            success=False,
            stats=stats,
            error=str(exc),
            trigger_source=trigger_source
        )
        return {"success": False, "stats": stats, "error": str(exc)}


def seed_baseline_state() -> None:
    """
    Seeds the state tracking file with all current videos found across all channels
    so that only future uploads after this baseline will be digested.
    """
    print("===========================================================================")
    print(" Seeding Baseline State for All Monitored Channels")
    print("===========================================================================")
    channels = load_channels()
    state = load_state()
    processed = state.setdefault("processed_video_ids", {})
    now_iso = datetime.now(timezone.utc).isoformat()
    total_seeded = 0

    for ch in channels:
        ch_name = ch.get("name", "Unknown Channel")
        resolved_id = resolve_channel_id(ch)
        channel_vids: list[str] = []

        if resolved_id:
            entries = fetch_channel_rss(resolved_id)
            for entry in entries:
                vid_id = getattr(entry, "yt_videoid", None)
                if vid_id:
                    channel_vids.append(vid_id)

        if not channel_vids:
            web_videos = fetch_channel_web_videos(ch)
            for v in web_videos:
                channel_vids.append(v["video_id"])

        for vid in channel_vids:
            if vid not in processed:
                processed[vid] = now_iso
                total_seeded += 1

        print(f" -> '{ch_name}': processed {len(channel_vids)} video ID(s).")

    save_state(state)
    print("===========================================================================")
    print(f" Baseline established! Seeded {total_seeded} new video ID(s) into state.")
    print(" Future pipeline executions will only process videos published from now on.")
    print("===========================================================================")


def main() -> None:
    """
    CLI entry point parsing command-line flags.
    """
    parser = argparse.ArgumentParser(
        description="YouTube Insight Digest - Automated YouTube Video Intelligence & Email Dispatcher."
    )
    parser.add_argument(
        "--hours",
        type=int,
        default=DEFAULT_LOOKBACK_HOURS,
        help=f"Lookback window in hours (default: {DEFAULT_LOOKBACK_HOURS})"
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Simulate run, generate summaries, and save preview without dispatching email."
    )
    parser.add_argument(
        "--preview-output",
        type=str,
        default=None,
        help="Custom file path for generated HTML preview (defaults to OS temporary directory)."
    )
    parser.add_argument(
        "--auth",
        action="store_true",
        help="Run interactive browser OAuth flow to authenticate Gmail and exit."
    )
    parser.add_argument(
        "--channel",
        type=str,
        default=None,
        help="Specific channel handle or ID to scan (e.g., '@LangChain')."
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Bypass state tracking to re-process previously processed videos."
    )
    parser.add_argument(
        "--seed-state",
        action="store_true",
        help="Seed all current videos across monitored channels into state tracking to establish a clean baseline."
    )
    parser.add_argument(
        "--sync-channels",
        action="store_true",
        help="Sync local channels.json directly to Google Cloud Storage without redeploying Cloud Run."
    )
    parser.add_argument(
        "--max-videos",
        type=int,
        default=None,
        help="Maximum number of top-ranked videos to summarize per digest (0 = unlimited; defaults to cloud profile or 5)."
    )
    parser.add_argument(
        "--show-profile",
        action="store_true",
        help="Inspect the active cloud user profile loaded from Google Cloud Storage and exit."
    )

    args = parser.parse_args()

    if args.auth:
        print("[CLI] Initiating interactive Gmail OAuth setup...")
        authenticate_gmail()
        print("[CLI] Authentication complete. You may now run the pipeline.")
        sys.exit(0)

    if args.sync_channels:
        print("[CLI] Syncing channels.json to Google Cloud Storage...")
        success = sync_channels_to_cloud()
        sys.exit(0 if success else 1)

    if args.show_profile:
        from src.profile import format_profile_for_prompt
        prof = load_user_profile()
        eff_max = resolve_max_digest_videos(prof, override=args.max_videos)
        print("===========================================================================")
        print(f" Active Cloud Profile ({prof.get('source_uri') or 'in-memory fallback'})")
        print(f" Loaded from Cloud: {prof.get('loaded_from_cloud')} | Effective Max Videos: {eff_max if eff_max > 0 else 'Unlimited'}")
        print(f" Weights: {prof.get('ranking_preferences', {}).get('weights')}")
        print("===========================================================================")
        print(format_profile_for_prompt(prof))
        sys.exit(0)

    if args.seed_state:
        seed_baseline_state()
        sys.exit(0)

    result = run_pipeline(
        hours_back=args.hours,
        dry_run=args.dry_run,
        target_channel=args.channel,
        ignore_state=args.force,
        trigger_source="cli",
        preview_output=args.preview_output,
        max_videos=args.max_videos,
    )

    if not result.get("success"):
        sys.exit(1)


if __name__ == "__main__":
    main()
