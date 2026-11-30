"""
YouTube Insight Digest - Holistic Comparative Video Ranker.

Purpose:
    Uses a single comparative Google Gemini call to holistically evaluate and rank
    all eligible new videos against the user's cloud profile, real insight density
    (via hybrid transcript excerpts), trend & engagement momentum, and channel/topic
    diversity—selecting at most `max_videos` (default: 5) for full briefing synthesis.
"""

from __future__ import annotations

import json
import math
import re
import time
from typing import Any

import google.generativeai as genai

from src.config import GEMINI_API_KEY, GEMINI_MODEL, get_gemini_api_key
from src.profile import DEFAULT_RANKING_WEIGHTS, build_default_profile, format_profile_for_prompt

_BOILERPLATE_PREFIX_RE = re.compile(
    r"^(?:this video (?:is|was) (?:selected|chosen|picked|ranked high) because|"
    r"selected because|chosen because|picked because|recommended because|"
    r"ranked #?\d+ because|why selected\s*[:\-])\s*[:,\-]?\s*",
    re.IGNORECASE,
)


def sanitize_why_selected(raw_text: Any, max_chars: int = 115) -> str:
    """
    Enforces a crisp, non-verbose one-line selection rationale by stripping filler
    prefixes, collapsing whitespace, and capping length on a word boundary.
    """
    if raw_text is None:
        return ""
    text = re.sub(r"\s+", " ", str(raw_text)).strip().strip("\"'")
    if not text:
        return ""

    text = _BOILERPLATE_PREFIX_RE.sub("", text).strip()
    if not text:
        return ""

    # Capitalize the leading character cleanly if stripping left a lowercase start
    if text[0].islower():
        text = text[0].upper() + text[1:]

    if len(text) <= max_chars:
        return text

    cut = text[: max_chars - 1]
    last_space = cut.rfind(" ")
    if last_space > int(max_chars * 0.6):
        cut = cut[:last_space]
    cut = cut.rstrip(" ,;:-")
    return f"{cut}…"


def _fallback_rank_candidates(
    candidates: list[dict[str, Any]],
    limit: int,
    prefer_diversity: bool = True,
    start_rank: int = 1,
) -> list[dict[str, Any]]:
    """
    Deterministic heuristic ranker used when Gemini fails or returns fewer valid IDs
    than requested. Combines engagement velocity, recency, transcript availability,
    and gentle channel diversity.
    """
    if not candidates or limit <= 0:
        return []

    scored: list[tuple[float, dict[str, Any]]] = []
    for item in candidates:
        meta = item.get("metadata") or {}
        transcript = item.get("transcript") or {}
        vph = meta.get("views_per_hour")
        age_hours = float(meta.get("age_hours") or 24.0)
        has_transcript = bool(transcript.get("has_transcript"))

        velocity_score = math.log1p(max(0.0, float(vph))) if vph is not None else 0.0
        recency_score = 4.0 / max(age_hours, 1.0)
        transcript_bonus = 1.5 if has_transcript else 0.0
        base_score = velocity_score + recency_score + transcript_bonus
        scored.append((base_score, item))

    remaining = list(scored)
    channel_counts: dict[str, int] = {}
    chosen: list[dict[str, Any]] = []

    while remaining and len(chosen) < limit:
        best_idx = 0
        best_val = -1.0
        for i, (base, item) in enumerate(remaining):
            ch = str((item.get("metadata") or {}).get("channel_name") or "")
            penalty = 1.0 + (0.35 * channel_counts.get(ch, 0)) if prefer_diversity else 1.0
            adjusted = base / penalty
            if adjusted > best_val:
                best_val = adjusted
                best_idx = i

        _, picked = remaining.pop(best_idx)
        ch_name = str((picked.get("metadata") or {}).get("channel_name") or "")
        channel_counts[ch_name] = channel_counts.get(ch_name, 0) + 1

        meta = picked.get("metadata") or {}
        vph = meta.get("views_per_hour")
        note = f"Strong recent velocity ({int(round(vph)):,} views/hr)" if isinstance(vph, (int, float)) and vph >= 50 else ""

        enriched = dict(picked)
        enriched["ranking"] = {
            "rank": start_rank + len(chosen),
            "score": None,
            "why_selected": sanitize_why_selected(note),
        }
        chosen.append(enriched)

    return chosen


def _build_candidates_payload(candidates: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Builds a compact, token-bounded JSON list of candidate videos for Gemini comparison."""
    count = len(candidates)
    if count <= 12:
        excerpt_cap = 2500
    elif count <= 25:
        excerpt_cap = 1500
    else:
        excerpt_cap = 900

    payload: list[dict[str, Any]] = []
    for item in candidates:
        meta = item.get("metadata") or {}
        transcript = item.get("transcript") or {}
        duration_sec = meta.get("duration_seconds")
        duration_mins = (
            round(float(duration_sec) / 60.0, 1)
            if isinstance(duration_sec, (int, float)) and duration_sec > 0
            else transcript.get("duration_estimate_minutes")
        )
        excerpt = str(item.get("excerpt") or "")[:excerpt_cap]

        payload.append(
            {
                "video_id": meta.get("video_id", ""),
                "title": meta.get("title", ""),
                "channel": meta.get("channel_name", ""),
                "category": meta.get("category", ""),
                "published": meta.get("published_display", ""),
                "age_hours": round(float(meta.get("age_hours") or 0.0), 1),
                "duration_minutes": duration_mins,
                "view_count": meta.get("view_count"),
                "views_per_hour": meta.get("views_per_hour"),
                "keywords": (meta.get("keywords") or [])[:8],
                "has_transcript": bool(transcript.get("has_transcript")),
                "content_excerpt": excerpt,
            }
        )
    return payload


class VideoRanker:
    """
    Holistically compares and ranks candidate YouTube videos in a single Gemini call,
    selecting the top `max_videos` based on user profile relevance, insight depth,
    trend/momentum signals, and portfolio diversity.
    """

    def __init__(self, api_key: str | None = None, model_name: str | None = None) -> None:
        self.api_key: str | None = api_key or GEMINI_API_KEY or get_gemini_api_key()
        if not self.api_key:
            raise ValueError(
                "Gemini API key is required for holistic video ranking. Ensure 'gemini-api-key' "
                "is in Secret Manager or GEMINI_API_KEY is set."
            )

        self.model_name: str = model_name or GEMINI_MODEL
        genai.configure(api_key=self.api_key)
        self.model = genai.GenerativeModel(
            self.model_name,
            generation_config={"response_mime_type": "application/json"},
        )

    def rank_and_select(
        self,
        candidates: list[dict[str, Any]],
        user_profile: dict[str, Any] | None = None,
        max_videos: int = 5,
    ) -> dict[str, Any]:
        """
        Holistically evaluates `candidates` and returns up to `max_videos` top-ranked
        selections alongside the remaining skipped candidates.

        Args:
            candidates: List of dicts with 'metadata', 'transcript', and 'excerpt'.
            user_profile: Cloud-loaded user profile dictionary.
            max_videos: Maximum videos to select (`0` or negative = unlimited, still ordered).

        Returns:
            dict with keys: 'selected', 'skipped', 'was_ranked', 'fallback_used'.
        """
        if not candidates:
            return {
                "selected": [],
                "skipped": [],
                "was_ranked": False,
                "fallback_used": False,
            }

        profile = user_profile or build_default_profile()
        ranking_prefs = profile.get("ranking_preferences") if isinstance(profile.get("ranking_preferences"), dict) else {}
        prefer_diversity = bool(ranking_prefs.get("prefer_channel_diversity", True))
        weights = ranking_prefs.get("weights") if isinstance(ranking_prefs.get("weights"), dict) else DEFAULT_RANKING_WEIGHTS

        effective_limit = len(candidates) if max_videos <= 0 else min(len(candidates), max_videos)

        # Single eligible video needs no comparative LLM call
        if len(candidates) == 1:
            single = dict(candidates[0])
            single["ranking"] = {"rank": 1, "score": None, "why_selected": ""}
            return {
                "selected": [single],
                "skipped": [],
                "was_ranked": False,
                "fallback_used": False,
            }

        profile_block = format_profile_for_prompt(profile)
        candidates_json = json.dumps(_build_candidates_payload(candidates), ensure_ascii=False, indent=2)

        w_rel = int(round(float(weights.get("profile_relevance", 0.35)) * 100))
        w_ins = int(round(float(weights.get("insight_density", 0.30)) * 100))
        w_trd = int(round(float(weights.get("trend_and_momentum", 0.20)) * 100))
        w_div = int(round(float(weights.get("uniqueness_and_diversity", 0.15)) * 100))

        diversity_instruction = (
            "Prefer channel and topic diversity: avoid letting one channel's burst dump fill all slots "
            "when strong videos exist from other channels, and pick the single best video if multiple "
            "videos cover the exact same announcement."
            if prefer_diversity
            else "Rank strictly on individual merit even if multiple top videos come from the same channel."
        )

        prompt = f"""You are an executive technical curator selecting the highest-signal YouTube videos for a daily intelligence digest.
Compare ALL {len(candidates)} candidate videos holistically and select the TOP {effective_limit} video(s), ranked from #1 (highest overall value) to #{effective_limit}.

### Reader Profile (From Cloud Profile Memory):
{profile_block}

### Holistic Ranking Criteria:
1. **Profile Relevance (~{w_rel}%)**: Direct match to the reader's expertise, primary interests, current focus, and recent analytical themes. Strongly penalize topics in Deprioritize / Avoid.
2. **Insight Density & Substance (~{w_ins}%)**: Genuine technical depth, novel architectures, concrete metrics, benchmarks, or practical engineering/founder lessons evidenced in `content_excerpt`. Penalize clickbait titles with thin fluff.
3. **Trend & Momentum (~{w_trd}%)**: Timeliness, major ecosystem shifts, cross-channel trend convergence (notice if multiple channels cover the same breaking wave), and audience velocity (`views_per_hour` and `view_count` normalized for `age_hours` and channel scale).
4. **Uniqueness & Portfolio Diversity (~{w_div}%)**: {diversity_instruction}

### Candidate Videos ({len(candidates)} total):
{candidates_json}

### Strict Output Rules:
- Return EXACTLY {effective_limit} items in `ranked_selections`, ordered by rank 1..{effective_limit}.
- Every `video_id` MUST be copied verbatim from the candidate list with zero duplicates.
- `score`: integer 0–100 reflecting holistic value relative to this candidate pool.
- `why_selected`: ULTRA-CONCISE single phrase (8 to 14 words, under 100 characters). No filler openings like "This video was selected because..." or "Great talk about...". State the exact insight, trend, or profile fit crisply (e.g., "Production multi-agent evals with concrete latency benchmarks" or "High-velocity breakdown of new MCP server architecture").

Respond with ONLY valid JSON matching this schema:
{{
  "ranked_selections": [
    {{
      "video_id": "exact_id",
      "rank": 1,
      "score": 93,
      "why_selected": "Concise 8-14 word reason."
    }}
  ]
}}
"""

        candidate_by_id: dict[str, dict[str, Any]] = {
            str((c.get("metadata") or {}).get("video_id") or ""): c for c in candidates
        }

        selected: list[dict[str, Any]] = []
        selected_ids: set[str] = set()
        fallback_used = False

        max_retries = 3
        for attempt in range(1, max_retries + 1):
            try:
                response = self.model.generate_content(prompt)
                raw_text = (response.text or "").strip()
                clean_json = re.sub(r"^```json\s*", "", raw_text, flags=re.MULTILINE)
                clean_json = re.sub(r"\s*```$", "", clean_json, flags=re.MULTILINE).strip()
                parsed = json.loads(clean_json)

                raw_selections = parsed.get("ranked_selections") if isinstance(parsed, dict) else None
                if not isinstance(raw_selections, list):
                    raise ValueError("Missing 'ranked_selections' list in ranker response.")

                temp_selected: list[dict[str, Any]] = []
                temp_ids: set[str] = set()

                for entry in raw_selections:
                    if not isinstance(entry, dict):
                        continue
                    vid_id = str(entry.get("video_id") or "").strip()
                    if not vid_id or vid_id not in candidate_by_id or vid_id in temp_ids:
                        continue

                    raw_score = entry.get("score")
                    score_val: int | None = None
                    if isinstance(raw_score, (int, float)):
                        score_val = max(0, min(100, int(round(raw_score))))

                    why_clean = sanitize_why_selected(entry.get("why_selected"))

                    enriched = dict(candidate_by_id[vid_id])
                    enriched["ranking"] = {
                        "rank": len(temp_selected) + 1,
                        "score": score_val,
                        "why_selected": why_clean,
                    }
                    temp_selected.append(enriched)
                    temp_ids.add(vid_id)

                    if len(temp_selected) >= effective_limit:
                        break

                if not temp_selected:
                    raise ValueError("Ranker returned zero valid candidate video_ids.")

                selected = temp_selected
                selected_ids = temp_ids
                break

            except Exception as exc:
                print(f"[Ranker] Attempt {attempt}/{max_retries} failed: {exc}")
                if attempt < max_retries:
                    time.sleep(2 * attempt)
                else:
                    print("[Ranker] Falling back to deterministic velocity/recency/diversity ranking.")
                    selected = _fallback_rank_candidates(
                        candidates,
                        limit=effective_limit,
                        prefer_diversity=prefer_diversity,
                        start_rank=1,
                    )
                    selected_ids = {str(item["metadata"]["video_id"]) for item in selected}
                    fallback_used = True

        # Backfill deterministically if Gemini returned fewer valid IDs than effective_limit
        if len(selected) < effective_limit:
            unselected_pool = [
                c for c in candidates if str((c.get("metadata") or {}).get("video_id") or "") not in selected_ids
            ]
            backfill = _fallback_rank_candidates(
                unselected_pool,
                limit=effective_limit - len(selected),
                prefer_diversity=prefer_diversity,
                start_rank=len(selected) + 1,
            )
            for item in backfill:
                selected.append(item)
                selected_ids.add(str(item["metadata"]["video_id"]))
            if backfill:
                print(f"[Ranker] Deterministically backfilled {len(backfill)} slot(s) to reach {len(selected)}.")

        # Remaining eligible candidates (not summarized), sorted by momentum then recency
        skipped = [
            c for c in candidates if str((c.get("metadata") or {}).get("video_id") or "") not in selected_ids
        ]
        skipped.sort(
            key=lambda c: (
                float((c.get("metadata") or {}).get("views_per_hour") or -1.0),
                str((c.get("metadata") or {}).get("published_iso") or ""),
            ),
            reverse=True,
        )

        return {
            "selected": selected,
            "skipped": skipped,
            "was_ranked": True,
            "fallback_used": fallback_used,
        }
