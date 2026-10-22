"""
YouTube Insight Digest - YouTube Channel Monitor & RSS Ingestion Module.

Purpose:
    Monitors specified YouTube channels, resolves channel handles to RSS feeds,
    and extracts new video uploads with complete metadata (video ID, title, description,
    thumbnail, author, publish date).
"""

from __future__ import annotations

import json
import re
import time
from datetime import datetime, timezone, timedelta
from typing import Any
from urllib.parse import parse_qs, urljoin, urlparse
import feedparser
import requests
from bs4 import BeautifulSoup

from src.config import CHANNELS_FILE, STATE_FILE, DEFAULT_LOOKBACK_HOURS
from src.storage import load_cloud_state, save_cloud_state


# Cache resolved channel IDs to avoid repetitive web requests
_RESOLVED_CHANNEL_CACHE: dict[str, str] = {}


def load_channels(use_cloud: bool = True) -> list[dict[str, Any]]:
    """
    Loads monitored channels configuration.
    Priority:
      1. Dynamic cloud configuration from GCS (gs://$BUCKET/$SERVICE/channels.json)
      2. Local channels.json fallback
    """
    if use_cloud:
        try:
            from src.storage import load_cloud_channels
            cloud_channels = load_cloud_channels()
            if cloud_channels and isinstance(cloud_channels, list):
                print(f"[Monitor] Loaded {len(cloud_channels)} channels from Google Cloud Storage.")
                return [c for c in cloud_channels if c.get("enabled", True)]
        except Exception as exc:
            print(f"[Monitor] Cloud channels lookup fallback ({exc}). Loading local channels.json.")

    if not CHANNELS_FILE.exists():
        print(f"[Monitor] Warning: '{CHANNELS_FILE}' not found. Returning empty channel list.")
        return []

    try:
        with open(CHANNELS_FILE, "r", encoding="utf-8") as f:
            channels = json.load(f)
            return [c for c in channels if c.get("enabled", True)]
    except Exception as exc:
        print(f"[Monitor] Error loading channels: {exc}")
        return []


def sync_channels_to_cloud() -> bool:
    """
    Syncs the local channels.json to GCS so Cloud Run picks up channel updates immediately.
    """
    if not CHANNELS_FILE.exists():
        print(f"[Storage] Error: '{CHANNELS_FILE}' not found.")
        return False
    try:
        with open(CHANNELS_FILE, "r", encoding="utf-8") as f:
            channels = json.load(f)
        from src.storage import save_cloud_channels
        success = save_cloud_channels(channels)
        if success:
            print(f"[Storage] Successfully synced {len(channels)} channels to Google Cloud Storage!")
        else:
            print("[Storage] Warning: Failed to sync channels to Google Cloud Storage.")
        return success
    except Exception as exc:
        print(f"[Storage] Error syncing channels: {exc}")
        return False


def load_state() -> dict[str, Any]:
    """
    Loads previously processed video IDs from cloud state (GCS) to prevent duplicate digests.
    Falls back to local file if present, or temp cache.
    """
    state = load_cloud_state()
    if (not state or not state.get("processed_video_ids")) and STATE_FILE.exists():
        try:
            with open(STATE_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, dict):
                    state = data
                    save_cloud_state(state)
        except Exception:
            pass

    if "processed_video_ids" not in state:
        state["processed_video_ids"] = {}
    return state


def save_state(state: dict[str, Any]) -> None:
    """
    Saves state including processed video IDs and last run timestamp to Google Cloud Storage.
    Prunes entries older than 30 days to keep the state lightweight.
    """
    try:
        # Prune old entries (> 30 days)
        cutoff = (datetime.now(timezone.utc) - timedelta(days=30)).isoformat()
        cleaned_ids = {
            vid: ts for vid, ts in state.get("processed_video_ids", {}).items()
            if isinstance(ts, str) and ts >= cutoff
        }
        state["processed_video_ids"] = cleaned_ids
        state["last_run"] = datetime.now(timezone.utc).isoformat()

        save_cloud_state(state)
    except Exception as exc:
        print(f"[Monitor] Warning: Could not save cloud state: {exc}")


def resolve_channel_id(channel_entry: dict[str, Any], force_refresh: bool = False) -> str | None:
    """
    Resolves the canonical 24-character YouTube Channel ID (e.g., 'UC...') from
    either an explicit channel ID, handle (@name), or channel URL.
    """
    # 1. Direct channel_id if configured (unless force_refresh is requested)
    if not force_refresh and "channel_id" in channel_entry and channel_entry["channel_id"]:
        return channel_entry["channel_id"]

    handle = channel_entry.get("handle", "").strip()
    url = channel_entry.get("url", "").strip()

    cache_key = handle or url
    if not force_refresh and cache_key in _RESOLVED_CHANNEL_CACHE:
        return _RESOLVED_CHANNEL_CACHE[cache_key]

    target_url = url
    if not target_url and handle:
        clean_handle = handle if handle.startswith("@") else f"@{handle}"
        target_url = f"https://www.youtube.com/{clean_handle}"

    if not target_url:
        return None

    # Check if URL itself is a direct /channel/UC... format
    channel_match = re.search(r"youtube\.com/channel/(UC[\w-]{22})", target_url)
    if channel_match:
        ch_id = channel_match.group(1)
        _RESOLVED_CHANNEL_CACHE[cache_key] = ch_id
        return ch_id

    # Fetch page HTML and inspect RSS link or JSON metadata
    try:
        headers = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/124.0.0.0 Safari/537.36"
            ),
            "Accept-Language": "en-US,en;q=0.9"
        }
        resp = requests.get(target_url, headers=headers, timeout=10)
        if resp.status_code == 200:
            html = resp.text

            # Match <link rel="alternate" type="application/rss+xml" href="...channel_id=UC...">
            rss_match = re.search(r'href="https://www\.youtube\.com/feeds/videos\.xml\?channel_id=(UC[\w-]{22})"', html)
            if rss_match:
                ch_id = rss_match.group(1)
                _RESOLVED_CHANNEL_CACHE[cache_key] = ch_id
                return ch_id

            # Match "channelId":"UC..." or "externalId":"UC..." in YouTube initial data JSON
            id_match = re.search(r'["\'](?:channelId|externalId)["\']:\s*["\'](UC[\w-]{22})["\']', html)
            if id_match:
                ch_id = id_match.group(1)
                _RESOLVED_CHANNEL_CACHE[cache_key] = ch_id
                return ch_id

    except Exception as fetch_err:
        print(f"[Monitor] Warning: Could not resolve channel ID for '{cache_key}': {fetch_err}")

    return None


DEFAULT_REQUEST_HEADERS: dict[str, str] = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "en-US,en;q=0.9",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"
}


def _youtube_video_route(url: str, video_id: str) -> str | None:
    """Recognize only YouTube URLs addressing the requested video."""
    parsed = urlparse(url)
    if parsed.scheme != "https" or parsed.hostname not in ("youtube.com", "www.youtube.com", "m.youtube.com"):
        return None
    if parsed.path.rstrip("/") == f"/shorts/{video_id}":
        return "shorts"
    if parsed.path == "/watch" and parse_qs(parsed.query).get("v") == [video_id]:
        return "watch"
    return None


def _has_shorts_metadata(item: Any, video_id: str) -> bool:
    """Inspect metadata scoped to one video, never the whole recommendations page."""
    if isinstance(item, dict):
        endpoint = item.get("reelWatchEndpoint", {})
        if isinstance(endpoint, dict) and endpoint.get("videoId") == video_id:
            return True
        command = item.get("webCommandMetadata", {})
        if isinstance(command, dict):
            url = command.get("url", "")
            if isinstance(url, str) and _youtube_video_route(urljoin("https://www.youtube.com", url), video_id) == "shorts":
                return True
        return any(_has_shorts_metadata(value, video_id) for value in item.values())
    if isinstance(item, list):
        return any(_has_shorts_metadata(value, video_id) for value in item)
    return False


def classify_short(video: dict[str, Any]) -> bool | None:
    """Return True for a Short, False for a regular video, or None if unverified.

    Probe the Shorts route rather than guessing from duration or title. A regular
    video must redirect to its own watch page and supply matching page metadata.
    Consent, throttling, unavailable videos and ambiguous pages remain retryable.
    """
    video_id = video["video_id"]
    if video.get("is_short") is True or _youtube_video_route(video.get("url", ""), video_id) == "shorts":
        return True

    url = f"https://www.youtube.com/shorts/{video_id}"
    redirected_to_watch = False
    try:
        # Follow only a small number of redirects to routes for this same video.
        # This also avoids fetching consent/login pages on other hosts.
        for _ in range(4):
            response = requests.get(url, headers=DEFAULT_REQUEST_HEADERS, timeout=(3, 8), allow_redirects=False)
            try:
                if response.status_code in (301, 302, 303, 307, 308):
                    target = urljoin(url, response.headers.get("Location", ""))
                    route = _youtube_video_route(target, video_id)
                    if route is None:
                        return None
                    redirected_to_watch = route == "watch"
                    url = target
                    continue
                if response.status_code != 200:
                    return None

                soup = BeautifulSoup(response.text, "html.parser")
                # Some interstitials retain the requested URL. Require affirmative,
                # video-specific metadata rather than treating HTTP 200 as success.
                if soup.select_one('form[action*="consent"], form[action*="sorry"]'):
                    return None
                routes: set[str] = set()
                for tag in soup.select('link[rel="canonical"], meta[property="og:url"]'):
                    metadata_url = tag.get("href") or tag.get("content") or ""
                    route = _youtube_video_route(urljoin(url, metadata_url), video_id)
                    if route is None:
                        return None
                    routes.add(route)
                if routes == {"shorts"} and _youtube_video_route(url, video_id) == "shorts":
                    return True
                if routes == {"watch"} and redirected_to_watch:
                    return False

                # A Shorts page may use a watch canonical URL. Only inspect its
                # current-video endpoint; recommendations can contain other Shorts.
                for script in soup.find_all("script"):
                    match = re.search(r'(?:var\s+ytInitialData|window\["ytInitialData"\])\s*=\s*', script.text)
                    if match:
                        try:
                            data, _ = json.JSONDecoder().raw_decode(script.text[match.end():])
                        except ValueError:
                            continue
                        if isinstance(data, dict) and _has_shorts_metadata(data.get("currentVideoEndpoint", {}), video_id):
                            return True
                return None
            finally:
                response.close()
    except requests.RequestException:
        return None
    return None


def parse_relative_time(time_str: str, now: datetime) -> datetime | None:
    """
    Parses relative time strings (e.g. '11 hours ago', '1 day ago', '11 時間前', '3시간 전', '2 小时前', '3 小時前')
    into approximate UTC datetimes. Returns None if the string cannot be parsed.
    """
    if not time_str:
        return None

    clean_str = time_str.lower().strip()
    # Strip common streaming / premiere prefixes
    for prefix in [
        # English
        "streamed", "premiered", "live in", "broadcast",
        # Japanese
        "ライブ配信済み：", "ライブ配信済み:", "ライブ配信済み",
        "プレミア公開済み：", "プレミア公開済み:", "プレミア公開済み",
        "プレミア公開：", "プレミア公開:", "プレミア公開",
        "配信済み：", "配信済み:", "配信済み",
        "ライブ配信：", "ライブ配信:", "ライブ配信",
        # Korean
        "스트리밍:", "스트리밍", "최초 공개:", "최초 공개",
        # Chinese (Simplified & Traditional)
        "已串流直播：", "已串流直播:", "已串流直播",
        "已結束直播：", "已結束直播:", "已結束直播",
        "已直播：", "已直播:", "已直播",
        "首播于：", "首播于:", "首播于",
        "首播於：", "首播於:", "首播於",
        "首播：", "首播:", "首播",
        "直播時間：", "直播時間:", "直播時間",
        "直播时间：", "直播时间:", "直播时间",
    ]:
        if clean_str.startswith(prefix):
            clean_str = clean_str[len(prefix):].strip()

    # English patterns (including short forms: 7h, 4d, 2w, 3mo, 1y, 30m, 15s)
    # Note: 'mo'/'month' must be checked before 'm'/'minute' to prevent '3mo' matching 'm'
    match_en = re.search(
        r'(\d+)\s*(seconds?|secs?|s|months?|mths?|mo|minutes?|mins?|m|hours?|hrs?|h|days?|d|weeks?|wks?|w|years?|yrs?|y)(?:\s+ago)?\b',
        clean_str
    )
    if match_en:
        val = int(match_en.group(1))
        unit = match_en.group(2)
        if unit in ("seconds", "second", "secs", "sec", "s"):
            return now - timedelta(seconds=val)
        elif unit in ("months", "month", "mths", "mth", "mo"):
            return now - timedelta(days=val * 30)
        elif unit in ("minutes", "minute", "mins", "min", "m"):
            return now - timedelta(minutes=val)
        elif unit in ("hours", "hour", "hrs", "hr", "h"):
            return now - timedelta(hours=val)
        elif unit in ("days", "day", "d"):
            return now - timedelta(days=val)
        elif unit in ("weeks", "week", "wks", "wk", "w"):
            return now - timedelta(weeks=val)
        elif unit in ("years", "year", "yrs", "yr", "y"):
            return now - timedelta(days=val * 365)

    # Chinese patterns (Simplified & Traditional)
    match_zh = re.search(
        r'(\d+)\s*(秒|分钟|分鐘|分|小时|小時|天|日|周|週|星期|礼拜|禮拜|个月|個月|年)\s*前?',
        clean_str
    )
    if match_zh:
        val = int(match_zh.group(1))
        unit = match_zh.group(2)
        if unit == "秒":
            return now - timedelta(seconds=val)
        elif unit in ("分钟", "分鐘", "分"):
            return now - timedelta(minutes=val)
        elif unit in ("小时", "小時"):
            return now - timedelta(hours=val)
        elif unit in ("天", "日"):
            return now - timedelta(days=val)
        elif unit in ("周", "週", "星期", "礼拜", "禮拜"):
            return now - timedelta(weeks=val)
        elif unit in ("个月", "個月"):
            return now - timedelta(days=val * 30)
        elif unit == "年":
            return now - timedelta(days=val * 365)

    # Japanese patterns
    match_ja = re.search(r'(\d+)\s*(秒|分|時間|日|週間|か月|年)\s*前?', clean_str)
    if match_ja:
        val = int(match_ja.group(1))
        unit = match_ja.group(2)
        if unit == "秒":
            return now - timedelta(seconds=val)
        elif unit == "分":
            return now - timedelta(minutes=val)
        elif unit == "時間":
            return now - timedelta(hours=val)
        elif unit == "日":
            return now - timedelta(days=val)
        elif unit == "週間":
            return now - timedelta(weeks=val)
        elif unit == "か月":
            return now - timedelta(days=val * 30)
        elif unit == "年":
            return now - timedelta(days=val * 365)

    # Korean patterns
    match_ko = re.search(r'(\d+)\s*(초|분|시간|일|주|주일|개월|달|년)\s*전?', clean_str)
    if match_ko:
        val = int(match_ko.group(1))
        unit = match_ko.group(2)
        if unit == "초":
            return now - timedelta(seconds=val)
        elif unit == "분":
            return now - timedelta(minutes=val)
        elif unit == "시간":
            return now - timedelta(hours=val)
        elif unit == "일":
            return now - timedelta(days=val)
        elif unit in ("주", "주일"):
            return now - timedelta(weeks=val)
        elif unit in ("개월", "달"):
            return now - timedelta(days=val * 30)
        elif unit == "년":
            return now - timedelta(days=val * 365)

    return None


def fetch_channel_rss(channel_id: str, max_retries: int = 2) -> list[dict[str, Any]]:
    """
    Pulls and parses the public RSS XML feed for a YouTube channel ID
    using browser headers and exponential backoff retries.
    """
    rss_url = f"https://www.youtube.com/feeds/videos.xml?channel_id={channel_id}"
    for attempt in range(max_retries):
        try:
            resp = requests.get(rss_url, headers=DEFAULT_REQUEST_HEADERS, timeout=8)
            if resp.status_code == 200:
                feed = feedparser.parse(resp.content)
                if feed.entries:
                    return feed.entries
            elif resp.status_code == 404:
                # YouTube legacy RSS endpoint returning 404; break immediately to trigger web fallback
                break
            elif resp.status_code in (429, 500):
                # Transient YouTube RSS throttling
                pass
        except Exception:
            pass

        if attempt < max_retries - 1:
            time.sleep(1.0 * (attempt + 1))

    return []


def fetch_channel_web_videos(channel_entry: dict[str, Any]) -> list[dict[str, Any]]:
    """
    Fallback mechanism: Scrapes recent video metadata directly from the channel's
    public '/videos' web tab. Highly resilient when YouTube's RSS endpoint is throttled or down.
    """
    handle = channel_entry.get("handle", "").strip()
    ch_id = channel_entry.get("channel_id", "").strip()
    ch_name = channel_entry.get("name", "Unknown Channel")

    if handle:
        clean_handle = handle if handle.startswith("@") else f"@{handle}"
        url = f"https://www.youtube.com/{clean_handle}/videos"
    elif ch_id:
        url = f"https://www.youtube.com/channel/{ch_id}/videos"
    else:
        url = channel_entry.get("url", "").rstrip("/") + "/videos"

    try:
        resp = requests.get(url, headers=DEFAULT_REQUEST_HEADERS, timeout=12)
        if resp.status_code != 200:
            print(f"[Monitor Web Fallback] Warning: {ch_name} returned HTTP {resp.status_code}")
            return []

        html = resp.text
        match = re.search(r'var ytInitialData\s*=\s*({.*?});</script>', html)
        if not match:
            match = re.search(r'window\["ytInitialData"\]\s*=\s*({.*?});</script>', html)
        if not match:
            return []

        data = json.loads(match.group(1))

        # Recursively extract video renderers and lockup view models
        raw_items: list[tuple[str, dict[str, Any]]] = []

        def find_items(obj: Any) -> None:
            if isinstance(obj, dict):
                if "lockupViewModel" in obj:
                    raw_items.append(("lockup", obj["lockupViewModel"]))
                elif "videoRenderer" in obj:
                    raw_items.append(("renderer", obj["videoRenderer"]))
                else:
                    for v in obj.values():
                        find_items(v)
            elif isinstance(obj, list):
                for v in obj:
                    find_items(v)

        find_items(data)
        now_utc = datetime.now(timezone.utc)
        results: list[dict[str, Any]] = []

        for item_type, item in raw_items:
            vid_id: str | None = None
            title: str = ""
            time_text: str = ""
            thumb_url: str | None = None

            if item_type == "lockup":
                vid_id = item.get("contentId")
                meta = item.get("metadata", {}).get("lockupMetadataViewModel", {})
                title = meta.get("title", {}).get("content", "")
                rows = meta.get("metadata", {}).get("contentMetadataViewModel", {}).get("metadataRows", [])
                for row in rows:
                    for part in row.get("metadataParts", []):
                        t_acc = part.get("accessibilityLabel", "")
                        t_cnt = part.get("text", {}).get("content", "")
                        for candidate in [t_acc, t_cnt]:
                            if candidate and any(marker in candidate.lower() for marker in [
                                "ago", "前", "전", "streamed", "premiered",
                                "配信済み", "プレミア公開", "ライブ配信",
                                "스트리밍", "최초 공개",
                                "已直播", "已串流直播", "首播", "已結束直播"
                            ]):
                                time_text = candidate
                                break
                        if time_text:
                            break
                    if time_text:
                        break

                img_sources = item.get("contentImage", {}).get("thumbnailViewModel", {}).get("image", {}).get("sources", [])
                if img_sources:
                    thumb_url = img_sources[-1].get("url")

            elif item_type == "renderer":
                vid_id = item.get("videoId")
                title_obj = item.get("title", {})
                title = title_obj.get("simpleText") or "".join(r.get("text", "") for r in title_obj.get("runs", []))
                time_obj = item.get("publishedTimeText", {})
                time_text = time_obj.get("simpleText") or "".join(r.get("text", "") for r in time_obj.get("runs", []))
                thumb_sources = item.get("thumbnail", {}).get("thumbnails", [])
                if thumb_sources:
                    thumb_url = thumb_sources[-1].get("url")

            if not vid_id or not title:
                continue

            pub_dt = parse_relative_time(time_text, now_utc) if time_text else None
            if not pub_dt:
                # Omit video whose publication age cannot be verified to prevent old videos from appearing as new
                continue

            results.append({
                "video_id": vid_id,
                "title": title,
                "url": f"https://www.youtube.com/watch?v={vid_id}",
                "author": ch_name,
                "channel_id": ch_id,
                "channel_name": ch_name,
                "channel_badge_color": channel_entry.get("badge_color", "#4f46e5"),
                "category": channel_entry.get("category", "General AI"),
                "published_iso": pub_dt.isoformat(),
                "published_display": pub_dt.strftime("%b %d, %Y %H:%M UTC"),
                "thumbnail_url": thumb_url or f"https://i.ytimg.com/vi/{vid_id}/hqdefault.jpg",
                "description": ""
            })
            if _has_shorts_metadata(item, vid_id):
                results[-1]["is_short"] = True

        return results
    except Exception as exc:
        print(f"[Monitor Web Fallback] Notice: Web scraping fallback for '{ch_name}' failed: {exc}")
        return []


def scan_for_new_videos(
    hours_back: int = DEFAULT_LOOKBACK_HOURS,
    target_channel_id: str | None = None,
    ignore_state: bool = False
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """
    Scans all enabled channels for new video uploads within the lookback window.
    Uses public RSS feed with automatic web scraping fallback if YouTube throttles RSS.
    Excludes Shorts and defers unverified classifications without marking them processed.

    Args:
        hours_back: Maximum age of video in hours.
        target_channel_id: If specified, monitors only this channel ID/handle.
        ignore_state: If True, does not filter out already-processed video IDs.

    Returns:
        tuple[list[dict[str, Any]], dict[str, Any]]: List of new video items, and current state.
    """
    channels = load_channels()
    state = load_state()
    processed_ids = state.get("processed_video_ids", {})

    now_utc = datetime.now(timezone.utc)
    cutoff_time = now_utc - timedelta(hours=hours_back)

    new_videos: list[dict[str, Any]] = []
    classifications: dict[str, bool | None] = {}
    excluded_shorts: set[str] = set()
    deferred_videos: set[str] = set()

    def include_regular_video(video: dict[str, Any]) -> bool:
        video_id = video["video_id"]
        if video_id not in classifications:
            classifications[video_id] = classify_short(video)
        classification = classifications[video_id]
        if classification is True:
            if video_id not in excluded_shorts:
                print(f"[Monitor] Excluding YouTube Short: '{video.get('title', video_id)}' ({video_id}).")
            excluded_shorts.add(video_id)
            return False
        if classification is None:
            if video_id not in deferred_videos:
                print(f"[Monitor] Deferring video: Shorts classification unverified ({video_id}).")
            deferred_videos.add(video_id)
            return False
        return True

    for ch in channels:
        ch_name = ch.get("name", "Unknown Channel")
        ch_handle = ch.get("handle", "")

        if target_channel_id and (target_channel_id not in (ch.get("id"), ch_handle, ch.get("channel_id"))):
            continue

        resolved_id = resolve_channel_id(ch)
        if not resolved_id:
            print(f"[Monitor] Skipping '{ch_name}': could not resolve YouTube channel ID.")
            continue

        # 1. Try public RSS feed first
        entries = fetch_channel_rss(resolved_id)
        if not entries and (ch_handle or ch.get("url")):
            # Attempt re-resolving ID dynamically from handle/url in case configured ID was stale or invalid
            re_resolved = resolve_channel_id(ch, force_refresh=True)
            if re_resolved and re_resolved != resolved_id:
                print(f"[Monitor] Resolved fresh channel ID '{re_resolved}' for '{ch_name}' (was '{resolved_id}'). Retrying RSS...")
                entries = fetch_channel_rss(re_resolved)
                if entries:
                    resolved_id = re_resolved

        if entries:
            print(f"[Monitor] Fetched {len(entries)} recent items via RSS from '{ch_name}' ({ch_handle or resolved_id}).")

            for entry in entries:
                vid_id = getattr(entry, "yt_videoid", None)
                if not vid_id:
                    entry_id = getattr(entry, "id", "")
                    if "yt:video:" in entry_id:
                        vid_id = entry_id.split("yt:video:")[-1]
                    else:
                        link = getattr(entry, "link", "")
                        match = re.search(r"v=([\w-]{11})", link)
                        vid_id = match.group(1) if match else None

                if not vid_id:
                    continue

                if not ignore_state and vid_id in processed_ids:
                    continue

                pub_parsed = getattr(entry, "published_parsed", None)
                pub_dt = None
                if pub_parsed:
                    try:
                        pub_dt = datetime(*pub_parsed[:6], tzinfo=timezone.utc)
                    except Exception:
                        pass
                if not pub_dt:
                    pub_str = getattr(entry, "published", "")
                    if pub_str:
                        try:
                            pub_dt = datetime.fromisoformat(pub_str.replace("Z", "+00:00"))
                        except Exception:
                            pass

                if not pub_dt:
                    print(f"[Monitor] Skipping RSS item '{getattr(entry, 'title', vid_id)}': publication date unverified.")
                    continue

                if pub_dt < cutoff_time:
                    continue

                title = getattr(entry, "title", "Untitled Video")
                link = getattr(entry, "link", f"https://www.youtube.com/watch?v={vid_id}")
                author = getattr(entry, "author", ch_name)

                media_thumbnail = getattr(entry, "media_thumbnail", [])
                if media_thumbnail and isinstance(media_thumbnail, list) and "url" in media_thumbnail[0]:
                    thumbnail_url = media_thumbnail[0]["url"]
                else:
                    thumbnail_url = f"https://i.ytimg.com/vi/{vid_id}/hqdefault.jpg"

                description = getattr(entry, "summary", "")
                media_desc = getattr(entry, "media_description", None)
                if media_desc:
                    description = media_desc

                video_item = {
                    "video_id": vid_id,
                    "title": title,
                    "url": link,
                    "author": author,
                    "channel_id": resolved_id,
                    "channel_name": ch_name,
                    "channel_badge_color": ch.get("badge_color", "#4f46e5"),
                    "category": ch.get("category", "General AI"),
                    "published_iso": pub_dt.isoformat(),
                    "published_display": pub_dt.strftime("%b %d, %Y %H:%M UTC"),
                    "thumbnail_url": thumbnail_url,
                    "description": description.strip() if description else ""
                }
                if include_regular_video(video_item):
                    new_videos.append(video_item)

        else:
            # 2. Seamless fallback to web scraping if RSS returned 0 or failed
            print(f"[Monitor] RSS feed unavailable/empty for '{ch_name}'. Triggering web channel fallback...")
            web_videos = fetch_channel_web_videos(ch)
            print(f"[Monitor] Web fallback retrieved {len(web_videos)} videos for '{ch_name}'.")

            for v in web_videos:
                vid_id = v["video_id"]
                if not ignore_state and vid_id in processed_ids:
                    continue

                pub_iso = v.get("published_iso")
                if not pub_iso:
                    continue

                try:
                    pub_dt = datetime.fromisoformat(pub_iso)
                except Exception:
                    continue

                if pub_dt < cutoff_time:
                    continue

                if include_regular_video(v):
                    new_videos.append(v)

    # Sort descending by publication date
    new_videos.sort(key=lambda x: x["published_iso"], reverse=True)
    print(f"[Monitor] Shorts excluded: {len(excluded_shorts)}; unverified videos deferred: {len(deferred_videos)}.")
    print(f"[Monitor] Total new videos identified across all channels: {len(new_videos)}")
    return new_videos, state
