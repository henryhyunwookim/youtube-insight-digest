"""
YouTube Insight Digest - Video Transcript Extraction Module.

Purpose:
    Retrieves video subtitles/captions using youtube-transcript-api across multiple
    languages (English, Japanese, Korean, Chinese, etc.) with automatic fallback to generated transcripts.
    Formats transcripts into compacted paragraphs prefixed by timestamp markers at ~45-60s intervals.
    Filters filler tokens, music/applause markers, and sponsor promotional blocks to optimize token usage.
"""

from __future__ import annotations

import json
import re
import urllib.request
from typing import Any
from youtube_transcript_api import YouTubeTranscriptApi, TranscriptsDisabled, NoTranscriptFound

from src.config import MAX_RANKING_EXCERPT_CHARS


# Common sponsor keywords, promotion blocks, and filler phrases
_SPONSOR_REGEXES = [
    # Explicit sponsor announcements
    re.compile(r"(?i)\b(?:this video is sponsored by|today'?s video is sponsored by|sponsored by|a huge thanks to|thanks to)\s+[^.\n]+(?:for sponsoring|for supporting|for partnering)[^.\n]*[.]?"),
    re.compile(r"(?i)\b(?:sponsor of today'?s video|today'?s sponsor is|our sponsor today is)\s+[^.\n]+[.]?"),
    # Discount codes / links
    re.compile(r"(?i)\b(?:head to|visit|check out)\s+https?://\S+\s+(?:and use code|to get|for)\s+[^.\n]+[.]?"),
    re.compile(r"(?i)\b(?:use (?:promo )?code|discount code)\s+['\"]?\w+['\"]?\s+(?:at checkout|for \d+%\s*off)[^.\n]*[.]?"),
    re.compile(r"(?i)\b(?:NordVPN|Surfshark|ExpressVPN|Skillshare|Squarespace|Brilliant\.org|BetterHelp|Raycon|Grammarly|Ridge Wallet|Shopify|Morning Brew|Patreon)\b[^.\n]*(?:discount|link in the description|offer|sponsor|deal|30 days|free trial|code)[^.\n]*[.]?"),
    # Call to action / subscribe clutter
    re.compile(r"(?i)\b(?:smash that like button|hit that like button|don'?t forget to (?:like and )?subscribe|hit the (?:notification )?bell|leave a comment down below)[^.\n]*[.]?"),
]

# Non-speech sound cues and repetitive filler words
_NOISE_REGEX = re.compile(r"\[(?:Music|Applause|Laughter|音楽|拍手|歓声|笑い|Lied|Musique|Música)\]", re.IGNORECASE)
_FILLER_REGEX = re.compile(r"\b(?:uh|um|er|ah)\b", re.IGNORECASE)


def parse_iso8601_duration(duration_str: str) -> float:
    """
    Parses an ISO 8601 duration string (e.g. 'PT1H15M33S', 'PT45M', 'PT19S') into float seconds.
    """
    if not duration_str:
        return 0.0
    match = re.match(r"^PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?$", duration_str.strip())
    if not match:
        return 0.0
    hours = int(match.group(1) or 0)
    minutes = int(match.group(2) or 0)
    seconds = int(match.group(3) or 0)
    return float(hours * 3600 + minutes * 60 + seconds)


def _extract_json_object_after(html: str, marker: str) -> dict[str, Any] | None:
    """
    Safely parses the first JSON object following `marker` in an HTML document using
    `json.JSONDecoder.raw_decode` so nested braces and escaped strings are handled cleanly.
    """
    idx = html.find(marker)
    if idx < 0:
        return None
    brace_idx = html.find("{", idx + len(marker))
    if brace_idx < 0:
        return None
    try:
        obj, _ = json.JSONDecoder().raw_decode(html, brace_idx)
        return obj if isinstance(obj, dict) else None
    except Exception:
        return None


def parse_watch_page_metadata(html: str, video_id: str | None = None) -> dict[str, Any]:
    """
    Extracts video duration, view count, description, and keywords from raw YouTube
    watch-page HTML without consuming YouTube Data API quota.
    """
    duration_seconds: float | None = None
    view_count: int | None = None
    short_description: str = ""
    keywords: list[str] = []

    if not html:
        return {
            "duration_seconds": None,
            "view_count": None,
            "short_description": "",
            "keywords": [],
        }

    # 1. Primary extraction from ytInitialPlayerResponse.videoDetails (scoped to target video)
    player_resp: dict[str, Any] | None = None
    for marker in (
        "var ytInitialPlayerResponse =",
        'window["ytInitialPlayerResponse"] =',
        "ytInitialPlayerResponse =",
    ):
        player_resp = _extract_json_object_after(html, marker)
        if player_resp:
            break

    video_details = player_resp.get("videoDetails") if isinstance(player_resp, dict) else None
    if isinstance(video_details, dict):
        parsed_vid = str(video_details.get("videoId") or "").strip()
        if not video_id or not parsed_vid or parsed_vid == video_id:
            len_raw = video_details.get("lengthSeconds")
            if len_raw is not None:
                try:
                    sec = float(len_raw)
                    if sec > 0:
                        duration_seconds = sec
                except (TypeError, ValueError):
                    pass

            views_raw = video_details.get("viewCount")
            if views_raw is not None:
                try:
                    vc = int(str(views_raw).replace(",", "").strip())
                    if vc >= 0:
                        view_count = vc
                except (TypeError, ValueError):
                    pass

            desc_raw = video_details.get("shortDescription")
            if isinstance(desc_raw, str):
                short_description = desc_raw.strip()

            kw_raw = video_details.get("keywords")
            if isinstance(kw_raw, list):
                keywords = [str(k).strip() for k in kw_raw if str(k).strip()][:10]

    # 2. Fallback duration checks (<meta itemprop="duration"> and approxDurationMs)
    if duration_seconds is None:
        m = re.search(r'itemprop="duration"\s+content="([^"]+)"', html)
        if m:
            sec = parse_iso8601_duration(m.group(1))
            if sec > 0:
                duration_seconds = sec

    if duration_seconds is None:
        m2 = re.search(r'[\'"]approxDurationMs[\'"]:\s*[\'"]?(\d+)[\'"]?', html)
        if m2:
            sec = float(m2.group(1)) / 1000.0
            if sec > 0:
                duration_seconds = sec

    # 3. Fallback view count check (<meta itemprop="interactionCount" / "userInteractionCount">)
    if view_count is None:
        m_views = re.search(r'itemprop="(?:userI|i)nteractionCount"\s+content="(\d+)"', html)
        if m_views:
            try:
                view_count = int(m_views.group(1))
            except ValueError:
                pass

    return {
        "duration_seconds": duration_seconds,
        "view_count": view_count,
        "short_description": short_description,
        "keywords": keywords,
    }


def fetch_video_page_metadata(video_id: str) -> dict[str, Any]:
    """
    Fetches the public YouTube watch page once and extracts duration, view count,
    short description, and keywords for pre-flight gating and holistic ranking.
    """
    url = f"https://www.youtube.com/watch?v={video_id}"
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/124.0.0.0 Safari/537.36"
            ),
            "Accept-Language": "en-US,en;q=0.9"
        }
    )
    try:
        with urllib.request.urlopen(req, timeout=8) as response:
            html = response.read().decode("utf-8", errors="ignore")
            return parse_watch_page_metadata(html, video_id=video_id)
    except Exception:
        return {
            "duration_seconds": None,
            "view_count": None,
            "short_description": "",
            "keywords": [],
        }


def get_video_duration_seconds(video_id: str) -> float | None:
    """
    Rapidly determines the duration of a YouTube video in seconds before fetching transcripts.
    Delegates to `fetch_video_page_metadata` for backward compatibility.
    """
    return fetch_video_page_metadata(video_id).get("duration_seconds")


def _snap_word_boundary(text: str, max_len: int) -> str:
    """Truncates text cleanly to at most `max_len` characters on a word boundary."""
    if len(text) <= max_len:
        return text.strip()
    cut = text[:max_len]
    last_space = cut.rfind(" ")
    if last_space > int(max_len * 0.65):
        cut = cut[:last_space]
    return cut.strip()


def build_ranking_excerpt(
    transcript_data: dict[str, Any] | None,
    description: str = "",
    max_chars: int = MAX_RANKING_EXCERPT_CHARS,
) -> str:
    """
    Builds a compact hybrid content excerpt for holistic video ranking.

    When a transcript is available and exceeds `max_chars`, takes a dual-slice excerpt
    (opening thesis + mid-talk core substance around the 42% mark) so the ranker can
    evaluate actual insight density rather than relying only on introductory banter.
    """
    if max_chars <= 0:
        return ""

    has_transcript = bool(transcript_data and transcript_data.get("has_transcript"))
    if has_transcript and transcript_data:
        raw_text = str(transcript_data.get("text") or "")
        cleaned = clean_transcript_text(raw_text)
        if len(cleaned) <= max_chars:
            return cleaned

        separator = " [...] "
        budget = max(200, max_chars - len(separator))
        open_budget = budget // 2
        mid_budget = budget - open_budget

        opening = _snap_word_boundary(cleaned, open_budget)

        mid_start = max(len(opening), int(len(cleaned) * 0.42))
        if mid_start < len(cleaned) and cleaned[mid_start] != " ":
            next_space = cleaned.find(" ", mid_start, min(len(cleaned), mid_start + 25))
            if next_space > 0:
                mid_start = next_space + 1

        middle = _snap_word_boundary(cleaned[mid_start:], mid_budget)
        return f"{opening}{separator}{middle}" if middle else opening

    return _snap_word_boundary(clean_transcript_text(description or ""), max_chars)


def clean_transcript_text(text: str) -> str:
    """
    Removes filler tokens, noise/applause markers, and recurring sponsor blocks.
    """
    if not text:
        return ""

    # Remove music / applause tags
    cleaned = _NOISE_REGEX.sub(" ", text)

    # Remove recurring sponsor sentences / promotional blocks
    for pattern in _SPONSOR_REGEXES:
        cleaned = pattern.sub(" ", cleaned)

    # Remove filler words
    cleaned = _FILLER_REGEX.sub(" ", cleaned)

    # Collapse repeated whitespace
    cleaned = re.sub(r"[ \t]+", " ", cleaned).strip()
    return cleaned


def format_seconds_to_timestamp(seconds: float) -> str:
    """
    Converts float seconds into [MM:SS] or [HH:MM:SS] timestamp string.
    """
    total_sec = int(seconds)
    hours = total_sec // 3600
    minutes = (total_sec % 3600) // 60
    secs = total_sec % 60
    if hours > 0:
        return f"[{hours:02d}:{minutes:02d}:{secs:02d}]"
    return f"[{minutes:02d}:{secs:02d}]"


def fetch_video_transcript(video_id: str) -> dict[str, Any]:
    """
    Fetches the transcript for a given YouTube video ID.
    Compacts transcript into paragraphs with timestamp markers emitted once every 45-60 seconds.

    Returns:
        dict[str, Any] containing:
            - 'has_transcript': bool
            - 'text': str (full continuous text)
            - 'timestamped_text': str (compacted paragraphs with timestamp markers)
            - 'language': str
            - 'is_generated': bool
            - 'duration_estimate_minutes': float
    """
    try:
        # Support both new v1.2+ instantiated API and legacy static API
        try:
            api = YouTubeTranscriptApi()
            transcript_list = api.list(video_id)
        except TypeError:
            transcript_list = getattr(YouTubeTranscriptApi, "list_transcripts")(video_id)

        # Attempt to find manual transcript first, then fallback to auto-generated
        preferred_languages = ["en", "en-US", "en-GB", "ja", "ko", "zh-Hans", "zh-Hant", "zh-CN", "zh-TW", "zh-HK", "zh"]
        transcript = None

        try:
            transcript = transcript_list.find_manually_created_transcript(preferred_languages)
        except Exception:
            pass

        if not transcript:
            try:
                transcript = transcript_list.find_generated_transcript(preferred_languages)
            except Exception:
                pass

        # Fallback to any transcript available if preferred not found
        if not transcript:
            for t in transcript_list:
                transcript = t
                break

        if not transcript:
            return {
                "has_transcript": False,
                "text": "",
                "timestamped_text": "",
                "language": "unknown",
                "is_generated": False,
                "duration_estimate_minutes": 0.0
            }

        data = transcript.fetch()
        if not data:
            return {
                "has_transcript": False,
                "text": "",
                "timestamped_text": "",
                "language": getattr(transcript, "language_code", "unknown"),
                "is_generated": getattr(transcript, "is_generated", False),
                "duration_estimate_minutes": 0.0
            }

        # Build clean plain text and compacted timestamped paragraphs (grouped into ~45-60s intervals)
        plain_chunks: list[str] = []
        timestamped_paragraphs: list[str] = []

        current_interval_start: float = 0.0
        current_interval_texts: list[str] = []
        interval_duration: float = 50.0  # 45-60 second window for timestamp markers

        max_time = 0.0
        for chunk in data:
            if isinstance(chunk, dict):
                start_sec = float(chunk.get("start", 0.0))
                chunk_duration = float(chunk.get("duration", 0.0))
                raw_text = str(chunk.get("text", ""))
            else:
                start_sec = float(getattr(chunk, "start", 0.0))
                chunk_duration = float(getattr(chunk, "duration", 0.0))
                raw_text = str(getattr(chunk, "text", ""))

            cleaned_chunk = clean_transcript_text(raw_text).replace("\n", " ").strip()
            if not cleaned_chunk:
                continue

            plain_chunks.append(cleaned_chunk)
            max_time = max(max_time, start_sec + chunk_duration)

            if not current_interval_texts:
                current_interval_start = start_sec
                current_interval_texts.append(cleaned_chunk)
            elif start_sec - current_interval_start >= interval_duration:
                # Flush completed interval as a single timestamped paragraph
                ts_label = format_seconds_to_timestamp(current_interval_start)
                paragraph = " ".join(current_interval_texts)
                timestamped_paragraphs.append(f"{ts_label} {paragraph}")

                # Start next interval
                current_interval_start = start_sec
                current_interval_texts = [cleaned_chunk]
            else:
                current_interval_texts.append(cleaned_chunk)

        # Flush final interval
        if current_interval_texts:
            ts_label = format_seconds_to_timestamp(current_interval_start)
            paragraph = " ".join(current_interval_texts)
            timestamped_paragraphs.append(f"{ts_label} {paragraph}")

        full_plain = " ".join(plain_chunks)
        full_timestamped = "\n\n".join(timestamped_paragraphs)

        return {
            "has_transcript": True,
            "text": full_plain,
            "timestamped_text": full_timestamped,
            "language": getattr(transcript, "language_code", "unknown"),
            "is_generated": getattr(transcript, "is_generated", False),
            "duration_estimate_minutes": round(max_time / 60.0, 1),
            "ip_blocked": False,
        }

    except (TranscriptsDisabled, NoTranscriptFound):
        print(f"[Transcript] No subtitles/transcripts available for video {video_id}.")
        ip_blocked = False
    except Exception as exc:
        err_name = type(exc).__name__
        err_msg = str(exc)
        ip_blocked = (
            err_name in ("IpBlocked", "RequestBlocked")
            or "blocking requests from your ip" in err_msg.lower()
            or "too many requests" in err_msg.lower()
        )
        if ip_blocked:
            print(f"[Transcript] Notice: YouTube rate-limited/blocked transcript requests ({err_name}) for {video_id}.")
        else:
            first_line = err_msg.splitlines()[0] if err_msg else err_name
            print(f"[Transcript] Notice: Could not extract transcript for video {video_id}: {first_line}")

    return {
        "has_transcript": False,
        "text": "",
        "timestamped_text": "",
        "language": "none",
        "is_generated": False,
        "duration_estimate_minutes": 0.0,
        "ip_blocked": ip_blocked,
    }
