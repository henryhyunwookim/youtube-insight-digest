"""
YouTube Insight Digest - Email Generation & Delivery Module.

Purpose:
    Constructs a responsive, visually stunning HTML email digest and transmits it
    via the Google Gmail API using authenticated OAuth 2.0 user credentials.
"""

from __future__ import annotations

import base64
from datetime import datetime
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
import html as html_lib
import re
from typing import Any
import urllib.parse

from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

from src.auth import authenticate_gmail
from src.config import RECIPIENT_EMAIL, RECIPIENT_NAME


def parse_timestamp_to_seconds(ts_str: Any) -> int | None:
    """
    Robustly parses a timestamp string or numeric value into total seconds.

    Handles formats such as:
        - "[04:15]", "[1:04:15]", "(04:15)", "04:15", "1:04:15"
        - Time ranges like "[04:15 - 05:30]" (extracts starting second)
        - Unit notations like "4m15s", "1h20m30s", "85s"
        - Embedded timestamps like "[04:15] Architecture Walkthrough"
        - Bare integers or floats
    """
    if ts_str is None:
        return None
    if isinstance(ts_str, (int, float)):
        return int(ts_str) if ts_str > 0 else None

    ts_str = str(ts_str).strip()
    if not ts_str:
        return None

    # Check for HH:MM:SS or MM:SS (e.g. [01:23:45], [04:15], 04:15, 4:15)
    colon_match = re.search(r'(?:(\d{1,2}):)?(\d{1,2}):(\d{2})', ts_str)
    if colon_match:
        h_str, m_str, s_str = colon_match.groups()
        hours = int(h_str) if h_str else 0
        minutes = int(m_str)
        seconds = int(s_str)
        return hours * 3600 + minutes * 60 + seconds

    # Check for human units like 1h20m30s, 4m15s, 85s
    hms_match = re.search(
        r'(?:(\d+)\s*h(?:ours?)?)?\s*(?:(\d+)\s*m(?:in(?:ute)?s?)?)?\s*(?:(\d+)\s*s(?:ec(?:ond)?s?)?)?',
        ts_str,
        re.IGNORECASE
    )
    if hms_match and any(hms_match.groups()):
        h_val, m_val, s_val = hms_match.groups()
        if h_val or m_val or s_val:
            total = (int(h_val) if h_val else 0) * 3600 + (int(m_val) if m_val else 0) * 60 + (int(s_val) if s_val else 0)
            if total > 0:
                return total

    # Check for bare number
    digit_match = re.search(r'^\d+$', ts_str)
    if digit_match:
        total = int(ts_str)
        return total if total > 0 else None

    return None


def format_seconds_display(seconds: int) -> str:
    """
    Formats total seconds into MM:SS or HH:MM:SS.
    """
    hours = seconds // 3600
    minutes = (seconds % 3600) // 60
    secs = seconds % 60
    if hours > 0:
        return f"{hours:02d}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"


def build_youtube_timestamp_url(url: str, seconds: int | None) -> str:
    """
    Safely appends or updates the timestamp parameter 't' in a YouTube URL.
    Works for standard watch URLs and youtu.be shortlinks.
    """
    if not url or url == "#" or seconds is None or seconds <= 0:
        return url

    parsed = urllib.parse.urlparse(url)
    query_params = urllib.parse.parse_qs(parsed.query, keep_blank_values=True)
    query_params["t"] = [f"{int(seconds)}s"]
    new_query = urllib.parse.urlencode(query_params, doseq=True)
    return urllib.parse.urlunparse((
        parsed.scheme,
        parsed.netloc,
        parsed.path,
        parsed.params,
        new_query,
        parsed.fragment
    ))


class EmailSender:
    """
    Handles HTML template compilation and Gmail API email dispatch.
    """

    def __init__(self, creds: Credentials | None = None) -> None:
        self.creds: Credentials = creds or authenticate_gmail()
        self.service = build("gmail", "v1", credentials=self.creds)

    def build_html_digest(
        self,
        digests: list[dict[str, Any]],
        date_str: str,
        monitored_channels_count: int,
        hours_back: int,
        channel_names: list[str] | None = None,
        total_eligible_count: int | None = None,
        skipped_videos: list[dict[str, Any]] | None = None,
    ) -> str:
        """
        Builds a responsive, modern HTML document for the YouTube intelligence digest email.

        Args:
            digests: List of synthesized video summaries with metadata, insights, and optional ranking.
            date_str: Formatted execution date and time string.
            monitored_channels_count: Total number of channels monitored.
            hours_back: Lookback window in hours.
            channel_names: Optional list of channel names for the summary pills bar.
            total_eligible_count: Optional count of all duration-valid videos before Top-N capping.
            skipped_videos: Optional list of metadata dicts for eligible videos outside the Top N.

        Returns:
            str: Valid, fully styled HTML email body.
        """
        eligible_total = total_eligible_count if total_eligible_count is not None else len(digests)
        is_capped = bool(digests) and eligible_total > len(digests)
        show_rank_badges = bool(digests) and (len(digests) > 1 or is_capped)

        video_cards_html = ""

        if not digests:
            video_cards_html = f"""
            <div style="background-color: #ffffff; border-radius: 12px; padding: 36px 24px; text-align: center; border: 1px solid #e2e8f0; margin-bottom: 24px;">
                <div style="font-size: 44px; margin-bottom: 12px;">📺</div>
                <h3 style="margin: 0 0 8px 0; color: #0f172a; font-family: 'Plus Jakarta Sans', Arial, sans-serif; font-size: 18px; font-weight: 700;">No New Videos Published</h3>
                <p style="color: #64748b; font-size: 14px; line-height: 1.6; margin: 0; max-width: 460px; margin-left: auto; margin-right: auto;">
                    We scanned all <strong>{monitored_channels_count}</strong> monitored YouTube channels over the past <strong>{hours_back} hours</strong>, but no new videos were uploaded. We will monitor again tomorrow at 12:00 PM JST!
                </p>
            </div>
            """
        else:
            for item in digests:
                meta = item["metadata"]
                summary = item["summary"]
                ranking = item.get("ranking") if isinstance(item.get("ranking"), dict) else {}

                channel_name = meta.get("channel_name", "YouTube")
                badge_color = meta.get("channel_badge_color", "#4f46e5")
                category = meta.get("category", "AI")
                title = meta.get("title", "")
                url = meta.get("url", "#")
                thumb_url = meta.get("thumbnail_url", "")
                pub_time = meta.get("published_display", "")

                rank_num = ranking.get("rank")
                why_selected = str(ranking.get("why_selected") or "").strip()

                rank_badge_html = ""
                if show_rank_badges and rank_num:
                    if rank_num == 1:
                        rank_style = "background-color: #fef3c7; color: #b45309; border: 1px solid #fde68a;"
                    else:
                        rank_style = "background-color: #eef2ff; color: #4338ca; border: 1px solid #c7d2fe;"
                    rank_badge_html = (
                        f'<span style="{rank_style} padding: 2px 7px; border-radius: 9999px; '
                        f'font-size: 11px; font-weight: 800; margin-right: 6px;">#{rank_num}</span>'
                    )

                why_selected_html = ""
                if why_selected:
                    why_label = f"Why #{rank_num}" if (show_rank_badges and rank_num) else "Why Selected"
                    why_selected_html = f"""
                        <!-- Concise Selection Rationale -->
                        <div style="font-size: 12px; color: #475569; margin: 0 0 10px 0; line-height: 1.4;">
                            <strong style="color: #4f46e5;">{why_label}:</strong> {html_lib.escape(why_selected)}
                        </div>
                    """

                hook = summary.get("one_line_hook", "")
                context_and_problem = summary.get("context_and_problem", "")
                exec_bullets = summary.get("executive_summary", [])
                insights = summary.get("key_insights", [])
                takeaways = summary.get("actionable_takeaways", [])
                moments = summary.get("notable_moments", [])
                tags = summary.get("tags", [])

                # Format key insights with bold concept titles and clear explanations
                display_bullets = insights if insights else exec_bullets
                bullets_html = ""
                for b in display_bullets[:4]:
                    if isinstance(b, dict):
                        b_title = b.get("title", "").strip()
                        b_detail = b.get("detail", "").strip()
                        if b_title and b_detail:
                            bullets_html += f"""
                            <li style="margin-bottom: 10px; color: #334155; line-height: 1.6; font-size: 13.5px;">
                                <strong style="color: #0f172a;">{b_title}:</strong> {b_detail}
                            </li>
                            """
                        elif b_detail or b_title:
                            bullets_html += f"""
                            <li style="margin-bottom: 10px; color: #334155; line-height: 1.6; font-size: 13.5px;">
                                {b_detail or b_title}
                            </li>
                            """
                    else:
                        b_str = str(b).strip()
                        if ":" in b_str and not b_str.startswith("http"):
                            parts = b_str.split(":", 1)
                            bullets_html += f"""
                            <li style="margin-bottom: 10px; color: #334155; line-height: 1.6; font-size: 13.5px;">
                                <strong style="color: #0f172a;">{parts[0].strip()}:</strong> {parts[1].strip()}
                            </li>
                            """
                        else:
                            bullets_html += f"""
                            <li style="margin-bottom: 10px; color: #334155; line-height: 1.6; font-size: 13.5px;">
                                {b_str}
                            </li>
                            """

                # Context & Problem explanation
                context_html = ""
                if context_and_problem:
                    context_html = f"""
                    <div style="background-color: #f8fafc; border-left: 3px solid #64748b; padding: 10px 14px; border-radius: 0 6px 6px 0; margin-bottom: 14px; font-size: 13px; color: #334155; line-height: 1.55;">
                        <strong style="color: #0f172a;">Context & Problem:</strong> {context_and_problem}
                    </div>
                    """

                # Actionable takeaway (crisp practical guidance)
                takeaway_html = ""
                if takeaways:
                    takeaway_items = "".join([f"<div style='margin-bottom: 4px;'>• {t}</div>" for t in takeaways[:2]]) if len(takeaways) > 1 else f"<span>{takeaways[0]}</span>"
                    takeaway_html = f"""
                    <div style="background-color: #f0fdf4; border: 1px solid #bbf7d0; border-left: 3px solid #16a34a; border-radius: 6px; padding: 10px 14px; margin-bottom: 14px; font-size: 13px; line-height: 1.5;">
                        <strong style="color: #166534; display: block; margin-bottom: 3px;">Actionable Advice:</strong>
                        <div style="color: #1e293b;">{takeaway_items}</div>
                    </div>
                    """

                # Notable moment pill — also build a timestamped watch URL
                moment_html = ""
                watch_url = url  # default: start from beginning
                if moments:
                    m = moments[0]
                    if isinstance(m, dict):
                        raw_ts = str(m.get("timestamp") or "").strip()
                        raw_note = str(m.get("note") or "").strip()
                    elif isinstance(m, str):
                        raw_ts = m.strip()
                        raw_note = ""
                    else:
                        raw_ts = ""
                        raw_note = ""

                    # Parse timestamp to seconds from timestamp field or fallback to note field
                    t_seconds = parse_timestamp_to_seconds(raw_ts) or parse_timestamp_to_seconds(raw_note)

                    if t_seconds is not None and t_seconds > 0:
                        watch_url = build_youtube_timestamp_url(url, t_seconds)
                        display_ts = f"[{format_seconds_display(t_seconds)}]"
                    else:
                        display_ts = raw_ts

                    # Clean up note if it repeated the timestamp
                    clean_note = raw_note
                    if display_ts and clean_note.startswith(display_ts):
                        clean_note = clean_note[len(display_ts):].strip()
                    elif raw_ts and clean_note.startswith(raw_ts):
                        clean_note = clean_note[len(raw_ts):].strip()

                    if display_ts or clean_note:
                        moment_html = f"""
                        <a href="{watch_url}" target="_blank" style="text-decoration: none; display: inline-block; background-color: #eff6ff; border: 1px solid #bfdbfe; padding: 4px 10px; border-radius: 6px; font-size: 11.5px; color: #1e3a8a;">
                            <strong style="color: #2563eb;">{display_ts}</strong> {clean_note}
                        </a>
                        """

                # Tags HTML (max 3 tags for clean header)
                tags_html = " ".join([
                    f"<span style='background: #f1f5f9; color: #475569; padding: 2px 7px; border-radius: 4px; font-size: 11px; margin-right: 4px;'>#{t}</span>"
                    for t in tags[:3]
                ])

                video_cards_html += f"""
                <div style="background-color: #ffffff; border-radius: 12px; border: 1px solid #e2e8f0; box-shadow: 0 2px 6px rgba(0,0,0,0.03); margin-bottom: 20px; overflow: hidden;">
                    <!-- Card Header -->
                    <div style="padding: 12px 18px; border-bottom: 1px solid #f1f5f9; display: flex; align-items: center; justify-content: space-between;">
                        <div>
                            {rank_badge_html}<span style="background-color: {badge_color}18; color: {badge_color}; border: 1px solid {badge_color}33; padding: 2px 9px; border-radius: 9999px; font-size: 11px; font-weight: 700; letter-spacing: 0.03em;">
                                {channel_name}
                            </span>
                            <span style="font-size: 11.5px; color: #94a3b8; margin-left: 8px;">{category}</span>
                        </div>
                        <span style="font-size: 11.5px; color: #94a3b8;">{pub_time}</span>
                    </div>

                    <!-- Card Body -->
                    <div style="padding: 16px 18px 18px 18px;">
                        <!-- Thumbnail & Title -->
                        <table style="width: 100%; border-collapse: collapse; margin-bottom: 12px;">
                            <tr>
                                <td style="width: 130px; vertical-align: top; padding-right: 14px;">
                                    <a href="{url}" target="_blank" style="text-decoration: none; display: block; border-radius: 6px; overflow: hidden; border: 1px solid #e2e8f0;">
                                        <img src="{thumb_url}" alt="Thumbnail" style="width: 130px; height: 73px; object-fit: cover; display: block;" />
                                    </a>
                                </td>
                                <td style="vertical-align: top;">
                                    <h3 style="margin: 0 0 6px 0; font-size: 15.5px; line-height: 1.35; font-weight: 700; color: #0f172a; font-family: 'Plus Jakarta Sans', Arial, sans-serif;">
                                        <a href="{url}" target="_blank" style="color: #0f172a; text-decoration: none;">{title}</a>
                                    </h3>
                                    <div>{tags_html}</div>
                                </td>
                            </tr>
                        </table>

                        {why_selected_html}

                        <!-- One-Line Hook -->
                        {f'<div style="background-color: #f8fafc; border-left: 3px solid #3b82f6; padding: 10px 14px; border-radius: 0 6px 6px 0; margin-bottom: 12px; font-size: 13.5px; font-weight: 600; color: #1e293b; line-height: 1.5;">💡 {hook}</div>' if hook else ''}

                        <!-- Context & Background -->
                        {context_html}

                        <!-- Core Insights & Key Points -->
                        <div style="margin-bottom: 14px;">
                            <span style="font-size: 11px; text-transform: uppercase; font-weight: 700; color: #4338ca; letter-spacing: 0.05em; display: block; margin-bottom: 8px;">Key Takeaways & What You Need to Know</span>
                            <ul style="margin: 0; padding-left: 18px;">
                                {bullets_html}
                            </ul>
                        </div>

                        <!-- Actionable Takeaway -->
                        {takeaway_html}

                        <!-- Card Action Footer (Moment + Watch Button) -->
                        <table style="width: 100%; border-collapse: collapse; margin-top: 10px; padding-top: 10px; border-top: 1px solid #f1f5f9;">
                            <tr>
                                <td style="vertical-align: middle; text-align: left;">
                                    {moment_html}
                                </td>
                                <td style="vertical-align: middle; text-align: right;">
                                    <a href="{watch_url}" target="_blank" style="background-color: #0f172a; color: #ffffff; text-decoration: none; padding: 6px 14px; border-radius: 6px; font-size: 12px; font-weight: 600; display: inline-block;">
                                        ▶ Watch on YouTube
                                    </a>
                                </td>
                            </tr>
                        </table>
                    </div>
                </div>
                """

        # Compact "Also Published" link list for eligible videos outside the Top N
        also_published_html = ""
        if skipped_videos:
            rows_html = ""
            for idx_s, sv in enumerate(skipped_videos):
                s_title = html_lib.escape(str(sv.get("title") or "Untitled Video"))
                s_channel = html_lib.escape(str(sv.get("channel_name") or "YouTube"))
                s_color = str(sv.get("channel_badge_color") or "#64748b")
                s_url = html_lib.escape(str(sv.get("url") or "#"), quote=True)
                s_dur_sec = sv.get("duration_seconds")
                dur_tag = (
                    f' <span style="color: #94a3b8; font-size: 11.5px;">({int(round(float(s_dur_sec) / 60.0))}m)</span>'
                    if isinstance(s_dur_sec, (int, float)) and s_dur_sec > 0
                    else ""
                )
                border_top = "border-top: 1px solid #f1f5f9; padding-top: 8px; margin-top: 8px;" if idx_s > 0 else ""
                rows_html += f"""
                <li style="{border_top} line-height: 1.45; font-size: 13px;">
                    <span style="background-color: {s_color}18; color: {s_color}; border: 1px solid {s_color}33; padding: 1px 7px; border-radius: 9999px; font-size: 10.5px; font-weight: 700; margin-right: 6px; white-space: nowrap;">{s_channel}</span>
                    <a href="{s_url}" target="_blank" style="color: #0f172a; text-decoration: none; font-weight: 500;">{s_title}</a>{dur_tag}
                </li>
                """

            other_label = "other video" if len(skipped_videos) == 1 else "other videos"
            also_published_html = f"""
            <!-- Compact Also Published List -->
            <div style="background-color: #ffffff; border-radius: 12px; border: 1px solid #e2e8f0; padding: 16px 18px; margin-bottom: 20px;">
                <div style="font-size: 11.5px; font-weight: 700; text-transform: uppercase; letter-spacing: 0.04em; color: #64748b; margin-bottom: 10px;">
                    Also Published ({len(skipped_videos)} {other_label} not summarized)
                </div>
                <ul style="margin: 0; padding: 0; list-style: none;">
                    {rows_html}
                </ul>
            </div>
            """

        # Header stat box
        if is_capped:
            header_stat_html = f"""
                        <div style="background-color: rgba(255,255,255,0.1); border-radius: 10px; padding: 8px 14px; display: inline-block; text-align: center;">
                            <div style="font-size: 20px; font-weight: 800; color: #38bdf8;">{len(digests)}</div>
                            <div style="font-size: 10px; color: #cbd5e1; text-transform: uppercase;">Top Picks</div>
                            <div style="font-size: 9.5px; color: #94a3b8; margin-top: 1px;">of {eligible_total} new</div>
                        </div>
            """
        else:
            count_word = "New Video" if len(digests) == 1 else "New Videos"
            header_stat_html = f"""
                        <div style="background-color: rgba(255,255,255,0.1); border-radius: 10px; padding: 8px 14px; display: inline-block; text-align: center;">
                            <div style="font-size: 20px; font-weight: 800; color: #38bdf8;">{len(digests)}</div>
                            <div style="font-size: 10px; color: #cbd5e1; text-transform: uppercase;">{count_word}</div>
                        </div>
            """

        # Render dynamic channel names pill list
        channels_display = ", ".join(channel_names) if channel_names else "AI Engineer, LangChain, SuperDataScience, AWS Developers"

        # Complete Email Template
        html = f"""<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>YouTube Intelligence Digest</title>
    <link href="https://fonts.googleapis.com/css2?family=Plus+Jakarta+Sans:wght@400;500;600;700&display=swap" rel="stylesheet">
    <style>
        body {{
            margin: 0;
            padding: 0;
            background-color: #f8fafc;
            font-family: 'Plus Jakarta Sans', -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif;
            -webkit-font-smoothing: antialiased;
        }}
    </style>
</head>
<body style="margin: 0; padding: 24px 12px; background-color: #f8fafc;">
    <div style="max-width: 650px; margin: 0 auto;">
        <!-- Header Banner -->
        <div style="background: linear-gradient(135deg, #0f172a 0%, #1e1b4b 100%); border-radius: 14px; padding: 28px 24px; color: #ffffff; margin-bottom: 20px; box-shadow: 0 4px 12px rgba(15, 23, 42, 0.15);">
            <table style="width: 100%; border-collapse: collapse;">
                <tr>
                    <td>
                        <span style="background-color: rgba(255,255,255,0.15); color: #e0e7ff; padding: 3px 10px; border-radius: 9999px; font-size: 11px; font-weight: 600; letter-spacing: 0.05em; text-transform: uppercase;">
                            DAILY INTELLIGENCE BRIEFING
                        </span>
                        <h1 style="margin: 10px 0 4px 0; font-size: 24px; font-weight: 800; letter-spacing: -0.02em;">YouTube Intelligence Digest</h1>
                        <p style="margin: 0; color: #94a3b8; font-size: 13.5px;">{date_str} • Japan Standard Time (12:00 PM JST)</p>
                    </td>
                    <td style="text-align: right; vertical-align: middle;">
                        {header_stat_html}
                    </td>
                </tr>
            </table>
        </div>

        <!-- Monitored Channels Pills Bar -->
        <div style="background-color: #ffffff; border-radius: 10px; border: 1px solid #e2e8f0; padding: 10px 16px; margin-bottom: 20px; font-size: 12px; color: #64748b;">
            <strong style="color: #0f172a;">Monitored Channels:</strong>
            {channels_display}
        </div>

        <!-- Digest Cards -->
        {video_cards_html}

        {also_published_html}

        <!-- Footer -->
        <div style="text-align: center; padding: 16px; color: #94a3b8; font-size: 12px; line-height: 1.5;">
            <p style="margin: 0 0 6px 0;">Curated automatically by your <strong>YouTube Intelligence Agent</strong> using Google Gemini & Gmail API.</p>
            <p style="margin: 0;">Recipient: <strong>{RECIPIENT_NAME}</strong> ({RECIPIENT_EMAIL})</p>
        </div>
    </div>
</body>
</html>
"""
        return html

    def send_digest_email(
        self,
        digests: list[dict[str, Any]],
        date_str: str,
        monitored_channels_count: int,
        hours_back: int,
        channel_names: list[str] | None = None,
        total_eligible_count: int | None = None,
        skipped_videos: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """
        Builds and dispatches the daily YouTube intelligence digest email via Gmail API.

        Args:
            digests: List of synthesized video summaries with metadata, insights, and ranking.
            date_str: Formatted execution date and time string.
            monitored_channels_count: Total number of channels monitored.
            hours_back: Lookback window in hours.
            channel_names: Optional list of channel names for display in the digest.
            total_eligible_count: Optional total duration-valid videos found before Top-N capping.
            skipped_videos: Optional metadata list of videos ranked outside Top N.

        Returns:
            dict[str, Any]: Sent message metadata dictionary from the Gmail API.
        """
        if not RECIPIENT_EMAIL:
            raise ValueError(
                "Recipient email is required to dispatch digest. "
                "Please configure RECIPIENT_EMAIL in your .env file."
            )

        eligible_total = total_eligible_count if total_eligible_count is not None else len(digests)
        is_capped = bool(digests) and eligible_total > len(digests)

        html_body = self.build_html_digest(
            digests,
            date_str,
            monitored_channels_count,
            hours_back,
            channel_names=channel_names,
            total_eligible_count=eligible_total,
            skipped_videos=skipped_videos,
        )

        message = MIMEMultipart("alternative")
        if is_capped:
            count_tag = f"[Top {len(digests)} of {eligible_total} Videos]"
        elif len(digests) == 1:
            count_tag = "[1 New Video]"
        elif digests:
            count_tag = f"[{len(digests)} New Videos]"
        else:
            count_tag = "[No New Videos]"
        message["Subject"] = f"{count_tag} YouTube Intelligence Digest: AI & Cloud - {date_str}"
        message["To"] = RECIPIENT_EMAIL

        # Plain text fallback
        plain_text = f"YouTube Intelligence Digest - {date_str}\n\n"
        if is_capped:
            plain_text += f"Top {len(digests)} of {eligible_total} New Videos\n"
        else:
            plain_text += f"New Videos: {len(digests)}\n"
        plain_text += f"Monitored Channels: {monitored_channels_count} (Lookback: {hours_back}h)\n\n"
        for item in digests:
            m = item["metadata"]
            s = item["summary"]
            r = item.get("ranking") if isinstance(item.get("ranking"), dict) else {}
            r_num = r.get("rank")
            why_txt = str(r.get("why_selected") or "").strip()

            plain_text += "==========================================================\n"
            rank_prefix = f"[#{r_num}] " if (r_num and (len(digests) > 1 or is_capped)) else ""
            plain_text += f"{rank_prefix}Channel: {m.get('channel_name')} | Category: {m.get('category')}\n"
            plain_text += f"Title: {m.get('title')}\n"
            plain_text += f"Link: {m.get('url')}\n"
            if why_txt:
                plain_text += f"Why: {why_txt}\n"
            if s.get("one_line_hook"):
                plain_text += f"Hook: {s.get('one_line_hook')}\n"
            plain_text += "Essential Insights:\n"
            bullets = s.get("key_insights") or s.get("executive_summary", [])
            for b in bullets[:3]:
                plain_text += f"  * {b}\n"
            if s.get("actionable_takeaways"):
                plain_text += f"Takeaway: {s.get('actionable_takeaways')[0]}\n"
            if s.get("notable_moments"):
                m_info = s.get("notable_moments")[0]
                if isinstance(m_info, dict):
                    m_ts = str(m_info.get("timestamp") or "").strip()
                    m_note = str(m_info.get("note") or "").strip()
                else:
                    m_ts = str(m_info).strip()
                    m_note = ""
                m_sec = parse_timestamp_to_seconds(m_ts) or parse_timestamp_to_seconds(m_note)
                m_url = build_youtube_timestamp_url(m.get("url", ""), m_sec) if m_sec is not None else m.get("url", "")
                plain_text += f"Key Moment: {m_ts} {m_note}\n"
                if m_sec is not None:
                    plain_text += f"Direct Moment Link: {m_url}\n"
            plain_text += "\n"

        if skipped_videos:
            plain_text += "----------------------------------------------------------\n"
            plain_text += f"Also Published ({len(skipped_videos)} not summarized):\n"
            for sv in skipped_videos:
                plain_text += f"  - [{sv.get('channel_name')}] {sv.get('title')} — {sv.get('url')}\n"
            plain_text += "\n"

        plain_text += "\nSent automatically by YouTube Insight Digest."

        message.attach(MIMEText(plain_text, "plain", "utf-8"))
        message.attach(MIMEText(html_body, "html", "utf-8"))

        raw_email = base64.urlsafe_b64encode(message.as_bytes()).decode("utf-8")
        body = {"raw": raw_email}

        try:
            result = self.service.users().messages().send(userId="me", body=body).execute()
            print(f"[Email] YouTube Intelligence digest sent successfully! Message ID: {result.get('id')}")
            return result
        except HttpError as error:
            print(f"[Email] Gmail API dispatch error: {error}")
            raise error
