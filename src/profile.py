"""
YouTube Insight Digest - Cloud-Only User Profile Loader & Sanitizer.

Purpose:
    Reads the user's shared cloud profile memory strictly read-only from Google Cloud
    Storage (`gs://<GCP_PROJECT_ID>-linkedin-memory/linkedin-ghostwriter/profile_memory.json`,
    shared across `linkedin-post-ghostwriter` and `daily-executive-digest`) with zero
    local profile files.

Design Guardrails:
    1. Zero local profile file dependency: never creates, reads, or writes a local profile file.
    2. Strictly read-only at runtime: never mutates the shared GCS object during digest runs.
    3. Polluted-scrape sanitization: automatically ignores generic placeholder LinkedIn
       headlines (e.g., "Company") and mismatched OpenGraph snippets belonging to another
       person while preserving verified expertise areas, post history, blacklist, and
       `digest_preferences`.
    4. Graceful degradation: if GCS is unreachable, falls back cleanly to a minimal
       in-memory default profile without failing the pipeline.
"""

from __future__ import annotations

import re
from typing import Any

from src.config import DEFAULT_MAX_DIGEST_VIDEOS, MAX_DIGEST_VIDEOS_ENV, RECIPIENT_NAME
from src.storage import load_cloud_profile

_PLACEHOLDER_HEADLINES: frozenset[str] = frozenset(
    {"company", "linkedin", "title", "headline", "n/a", "none", "unknown"}
)

_LINKEDIN_OG_NAME_RE = re.compile(
    r"view\s+([^'’.\n]{2,60})['’]s\s+profile\s+on\s+linkedin",
    re.IGNORECASE,
)

DEFAULT_RANKING_WEIGHTS: dict[str, float] = {
    "profile_relevance": 0.35,
    "insight_density": 0.30,
    "trend_and_momentum": 0.20,
    "uniqueness_and_diversity": 0.15,
}


def _tokens(text: str) -> set[str]:
    """Tokenizes alphanumeric and Korean word units for name-consistency checks."""
    return {tok for tok in re.findall(r"[a-zA-Z0-9\u3131-\uD7A3]+", text.lower()) if len(tok) >= 2}


def _sanitize_headline(raw_headline: str, notes: list[str]) -> str:
    """Filters generic placeholder LinkedIn headlines produced by logged-out scrapes."""
    clean = (raw_headline or "").strip()
    if not clean:
        return ""
    if clean.lower() in _PLACEHOLDER_HEADLINES or len(clean) < 3:
        notes.append(f"Ignored generic placeholder headline '{clean}'.")
        return ""
    return clean


def _sanitize_about(raw_about: str, profile_name: str, notes: list[str]) -> str:
    """Filters mismatched LinkedIn OpenGraph snippets belonging to a different person."""
    clean = (raw_about or "").strip()
    if not clean:
        return ""
    match = _LINKEDIN_OG_NAME_RE.search(clean)
    if match:
        scraped_person = match.group(1).strip()
        expected_tokens = _tokens(profile_name)
        scraped_tokens = _tokens(scraped_person)
        if expected_tokens and scraped_tokens and not (expected_tokens & scraped_tokens):
            notes.append(
                f"Ignored mismatched LinkedIn og:description for '{scraped_person}' "
                f"(expected '{profile_name}')."
            )
            return ""
    return clean


def _clean_post_excerpt(raw_text: str) -> str:
    """Strips source footers and hashtags for concise prompt context."""
    text = re.sub(r"\n+Sources?:.*", "", raw_text or "", flags=re.DOTALL | re.IGNORECASE)
    text = re.sub(r"(?:^|\s)#[A-Za-z0-9_]+", "", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:260]


def _normalize_str_list(values: Any, limit: int = 12, max_item_len: int = 240) -> list[str]:
    """Safely converts an arbitrary JSON field into a clean, bounded list of strings."""
    if not isinstance(values, list):
        return []
    result: list[str] = []
    seen: set[str] = set()
    for item in values:
        text = str(item).strip()[:max_item_len]
        key = text.lower()
        if text and key not in seen:
            seen.add(key)
            result.append(text)
            if len(result) >= limit:
                break
    return result


def _normalize_weights(raw_weights: Any) -> dict[str, float]:
    """Validates and normalizes ranking criteria weights to sum to 1.0."""
    weights = dict(DEFAULT_RANKING_WEIGHTS)
    if isinstance(raw_weights, dict):
        for key in weights:
            val = raw_weights.get(key)
            if isinstance(val, (int, float)) and val >= 0:
                weights[key] = float(val)
    total = sum(weights.values())
    if total <= 0:
        return dict(DEFAULT_RANKING_WEIGHTS)
    return {k: round(v / total, 4) for k, v in weights.items()}


def build_default_profile(source_uri: str = "") -> dict[str, Any]:
    """Returns a minimal in-memory fallback profile when GCS is unreachable."""
    return {
        "name": RECIPIENT_NAME,
        "role": "Senior AI Engineer & Cloud Solutions Architect",
        "headline": "",
        "about": "",
        "expertise_areas": [
            "Generative AI & Agentic Systems",
            "Cloud Architecture & Serverless Deployments",
            "Applied Machine Learning & Data Science",
            "Startups & AI Tech Ecosystems",
        ],
        "experience_highlights": [],
        "primary_interests": [
            "Production LLM agents, multi-agent orchestration, and evaluation frameworks",
            "Applied AI engineering architecture, context engineering, and tool use",
            "Cloud-native AI infrastructure and cost/latency optimization",
            "High-signal startup strategy and AI product trends",
        ],
        "current_focus": [
            "Building reliable autonomous agentic workflows in production",
            "Concrete engineering benchmarks, trade-offs, and real-world case studies",
            "Emerging AI ecosystem shifts and breakthrough releases",
        ],
        "preferred_content_style": [
            "Deep technical breakdowns with metrics, architectures, and concrete lessons",
            "Actionable engineering or strategic takeaways over superficial hype",
        ],
        "deprioritize": [
            "Basic beginner tutorials or introductory overviews",
            "Pure marketing hype lacking technical substance",
        ],
        "topic_blacklist": [],
        "recent_posts": [],
        "recent_activities": [],
        "accumulated_insights": [],
        "ranking_preferences": {
            "max_videos_per_digest": DEFAULT_MAX_DIGEST_VIDEOS,
            "prefer_channel_diversity": True,
            "weights": dict(DEFAULT_RANKING_WEIGHTS),
        },
        "last_scraped": "",
        "source_uri": source_uri,
        "loaded_from_cloud": False,
        "sanitization_notes": [],
    }


def parse_cloud_profile(payload: dict[str, Any], source_uri: str = "") -> dict[str, Any]:
    """
    Parses and sanitizes a shared GCS `profile_memory.json` payload (supporting both
    the core LinkedIn profile schema and the extended `digest_preferences` block).
    """
    prof = payload.get("profile") if isinstance(payload.get("profile"), dict) else {}
    prefs = payload.get("digest_preferences") if isinstance(payload.get("digest_preferences"), dict) else {}
    yt_prefs = prefs.get("youtube_digest") if isinstance(prefs.get("youtube_digest"), dict) else {}
    notes: list[str] = []

    name = str(prof.get("name") or RECIPIENT_NAME).strip() or RECIPIENT_NAME
    headline = _sanitize_headline(str(prof.get("headline") or ""), notes)
    about = _sanitize_about(str(prof.get("about") or ""), name, notes)
    role = str(prefs.get("role") or headline or "AI & Cloud Solutions Architect").strip()

    expertise_areas = _normalize_str_list(prof.get("expertise_areas"), limit=10)
    experience_highlights = _normalize_str_list(prof.get("experience_highlights"), limit=8)
    primary_interests = _normalize_str_list(prefs.get("primary_interests"), limit=10)
    current_focus = _normalize_str_list(prefs.get("current_focus"), limit=8)
    preferred_content_style = _normalize_str_list(prefs.get("preferred_content_style"), limit=6)
    deprioritize = _normalize_str_list(prefs.get("deprioritize"), limit=8)
    topic_blacklist = _normalize_str_list(payload.get("topic_blacklist"), limit=12)

    recent_posts: list[dict[str, str]] = []
    raw_posts = payload.get("post_history") or []
    if isinstance(raw_posts, list):
        for entry in raw_posts[-6:]:
            if not isinstance(entry, dict):
                continue
            topic = str(entry.get("topic") or "").strip()
            rationale = str(entry.get("rationale") or "").strip()
            excerpt = _clean_post_excerpt(str(entry.get("post_text") or ""))
            date_str = str(entry.get("date") or "").strip()
            if topic or excerpt:
                recent_posts.append(
                    {
                        "date": date_str,
                        "topic": topic,
                        "rationale": rationale,
                        "excerpt": excerpt,
                    }
                )

    recent_activities = _normalize_str_list(payload.get("recent_activities"), limit=6, max_item_len=200)
    accumulated_insights = _normalize_str_list(payload.get("accumulated_insights"), limit=6, max_item_len=240)

    raw_max = yt_prefs.get("max_videos_per_digest")
    try:
        max_vids = int(raw_max) if raw_max is not None else DEFAULT_MAX_DIGEST_VIDEOS
    except (TypeError, ValueError):
        max_vids = DEFAULT_MAX_DIGEST_VIDEOS

    prefer_diversity = yt_prefs.get("prefer_channel_diversity")
    if not isinstance(prefer_diversity, bool):
        prefer_diversity = True

    weights = _normalize_weights(yt_prefs.get("weights"))

    return {
        "name": name,
        "role": role,
        "headline": headline,
        "about": about,
        "expertise_areas": expertise_areas,
        "experience_highlights": experience_highlights,
        "primary_interests": primary_interests,
        "current_focus": current_focus,
        "preferred_content_style": preferred_content_style,
        "deprioritize": deprioritize,
        "topic_blacklist": topic_blacklist,
        "recent_posts": recent_posts,
        "recent_activities": recent_activities,
        "accumulated_insights": accumulated_insights,
        "ranking_preferences": {
            "max_videos_per_digest": max_vids,
            "prefer_channel_diversity": prefer_diversity,
            "weights": weights,
        },
        "last_scraped": str(prof.get("last_scraped") or "").strip(),
        "source_uri": source_uri,
        "loaded_from_cloud": True,
        "sanitization_notes": notes,
    }


def load_user_profile(
    use_cloud: bool = True,
    bucket_name: str | None = None,
    blob_path: str | None = None,
) -> dict[str, Any]:
    """
    Loads the user's cloud profile strictly read-only from Google Cloud Storage.
    Falls back cleanly to an in-memory default profile if GCS is unavailable.
    """
    if not use_cloud:
        return build_default_profile()

    payload, uri = load_cloud_profile(bucket_name=bucket_name, blob_path=blob_path)
    if payload is None:
        print(
            f"[Profile] Notice: Cloud profile unavailable ({uri or 'unconfigured'}). "
            "Using in-memory default ranking profile."
        )
        return build_default_profile(source_uri=uri)

    profile = parse_cloud_profile(payload, source_uri=uri)
    for note in profile.get("sanitization_notes", []):
        print(f"[Profile] Sanitization note: {note}")
    print(
        f"[Profile] Loaded cloud profile for '{profile['name']}' from {uri} "
        f"(expertise={len(profile['expertise_areas'])}, interests={len(profile['primary_interests'])}, "
        f"posts={len(profile['recent_posts'])})."
    )
    return profile


def resolve_max_digest_videos(profile: dict[str, Any] | None, override: int | None = None) -> int:
    """
    Resolves the effective maximum number of videos per digest using clear precedence:
      1. Explicit runtime override (CLI `--max-videos` or HTTP `max_videos`; 0 = unlimited)
      2. Explicit `MAX_DIGEST_VIDEOS` environment variable (when set)
      3. Cloud profile's `ranking_preferences.max_videos_per_digest`
      4. Hard default (`DEFAULT_MAX_DIGEST_VIDEOS` = 3)
    """
    if override is not None:
        return max(0, int(override))
    if MAX_DIGEST_VIDEOS_ENV is not None:
        return max(0, int(MAX_DIGEST_VIDEOS_ENV))
    if isinstance(profile, dict):
        prefs = profile.get("ranking_preferences")
        if isinstance(prefs, dict) and prefs.get("max_videos_per_digest") is not None:
            try:
                return max(0, int(prefs["max_videos_per_digest"]))
            except (TypeError, ValueError):
                pass
    return max(0, int(DEFAULT_MAX_DIGEST_VIDEOS))


def format_profile_for_prompt(profile: dict[str, Any] | None) -> str:
    """
    Formats the cloud-loaded profile into a concise, structured markdown context block
    for Gemini holistic ranking prompts.
    """
    if not profile:
        profile = build_default_profile()

    lines: list[str] = []
    if profile.get("name"):
        lines.append(f"- **Reader**: {profile['name']}")
    if profile.get("role"):
        lines.append(f"- **Role**: {profile['role']}")
    if profile.get("headline") and profile["headline"] != profile.get("role"):
        lines.append(f"- **Headline**: {profile['headline']}")
    if profile.get("about"):
        lines.append(f"- **Background**: {profile['about']}")
    if profile.get("expertise_areas"):
        lines.append(f"- **Expertise Areas**: {', '.join(profile['expertise_areas'])}")
    if profile.get("primary_interests"):
        lines.append("- **Primary Technical & Strategic Interests**:")
        for item in profile["primary_interests"]:
            lines.append(f"  * {item}")
    if profile.get("current_focus"):
        lines.append("- **Current Priorities & Focus**:")
        for item in profile["current_focus"]:
            lines.append(f"  * {item}")
    if profile.get("preferred_content_style"):
        lines.append("- **Preferred Content Style**:")
        for item in profile["preferred_content_style"]:
            lines.append(f"  * {item}")
    if profile.get("recent_posts"):
        lines.append("- **Recent Topics Written About (Strong Signal of Analytical Interests)**:")
        for post in profile["recent_posts"][-4:]:
            topic = post.get("topic") or ""
            rationale = post.get("rationale") or ""
            if topic:
                detail = f" — {rationale}" if rationale else ""
                lines.append(f"  * {topic}{detail}")
    if profile.get("accumulated_insights"):
        lines.append("- **Accumulated Focus Insights**:")
        for ins in profile["accumulated_insights"][-4:]:
            lines.append(f"  * {ins}")
    avoid_items = list(profile.get("deprioritize") or []) + list(profile.get("topic_blacklist") or [])
    if avoid_items:
        lines.append("- **Deprioritize / Avoid**:")
        for item in avoid_items:
            lines.append(f"  * {item}")

    return "\n".join(lines)
