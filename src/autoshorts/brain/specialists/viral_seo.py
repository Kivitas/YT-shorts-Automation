"""Viral SEO Specialist Agent.

Generates 3 distinct A/B titles (<100 characters), a 3-layer hashtag pyramid
(3-5 description #-tags), and clean keyword search tags (<=500 characters for YouTube API).
"""

from __future__ import annotations

import logging
import re

from autoshorts.brain.schemas import SEOMetadata
from autoshorts.uploader.description_builder import (
    MAX_TAGS_SHORTS,
    sanitize_youtube_text,
    truncate_on_word,
)

logger = logging.getLogger("autoshorts.brain.viral_seo")

NICHE_CATEGORY_MAP: dict[str, str] = {
    "ai_tech": "28",  # Science & Technology
    "science": "28",
    "gaming": "20",  # Gaming
    "business": "27",  # Education
    "finance": "27",  # Education
    "health": "27",  # Education
    "self_improvement": "27",  # Education
    "podcasts": "24",  # Entertainment
    "music": "10",  # Music
}

NICHE_HASHTAG_MAP: dict[str, str] = {
    "ai_tech": "#AITech",
    "self_improvement": "#SelfImprovement",
    "general": "#FYP",
}

_STOP_WORDS: frozenset[str] = frozenset(
    {
        "about",
        "after",
        "before",
        "being",
        "could",
        "every",
        "first",
        "going",
        "making",
        "never",
        "nobody",
        "other",
        "people",
        "scrolling",
        "should",
        "their",
        "there",
        "these",
        "thing",
        "think",
        "those",
        "under",
        "until",
        "watch",
        "where",
        "which",
        "while",
        "would",
    }
)


def _to_pascal_hashtag(raw: str) -> str:
    """Format a multi-word or snake_case phrase into a clean PascalCase hashtag."""
    if not raw:
        return ""
    norm = raw.strip().lower()
    if norm in NICHE_HASHTAG_MAP:
        return NICHE_HASHTAG_MAP[norm]
    parts = [p for p in re.split(r"[^a-zA-Z0-9]+", raw) if p]
    if not parts:
        return ""
    joined = "".join(
        p.upper() if p.lower() in {"ai", "ml", "ui", "ux", "pc", "vr", "etf"} else p.capitalize()
        for p in parts[:3]
    )
    return f"#{joined}" if joined else ""


class ViralSeoAgent:
    """Specialist agent responsible for metadata packaging, title A/B options, and SEO compliance."""

    async def generate_seo(
        self,
        hook: str,
        topic: str = "",
        niche: str = "general",
        key_insights: list[str] | None = None,
    ) -> SEOMetadata:
        """Construct full SEO package respecting platform character limits and tag formatting."""
        clean_hook = sanitize_youtube_text(hook or "Must Watch").strip()
        # Strip leading pattern-interrupt prefix from title hook if present so A/B titles stay crisp
        clean_hook_core = re.sub(
            r"^stop\s+scrolling\s*[:,-]*\s*", "", clean_hook, flags=re.IGNORECASE
        ).strip()
        clean_hook_title = (clean_hook_core or clean_hook).rstrip(".!?")
        clean_topic = sanitize_youtube_text(topic or niche or "Shorts").strip()
        clean_topic_title = clean_topic.replace("_", " ").title()
        norm_niche = (niche or "general").strip().lower()

        # Extract an insight snippet if available for richer variant diversity
        first_insight = ""
        if key_insights:
            for ins in key_insights:
                cleaned_ins = sanitize_youtube_text(ins).strip().rstrip(".!?")
                if cleaned_ins and not cleaned_ins.lower().startswith("projected payout"):
                    first_insight = cleaned_ins
                    break

        # 1. Generate 3 distinct A/B Title Candidates (<100 chars each, ending with #Shorts)
        t1 = self._clamp_length(f"{clean_hook_title} #Shorts", max_len=95)
        if first_insight and len(first_insight) <= 52:
            t2_core = f"{clean_topic_title}: {first_insight}"
        else:
            t2_core = f"The 1 Huge {clean_topic_title} Mistake You're Making"
        t2 = self._clamp_length(f"{t2_core} #Shorts", max_len=95)

        if "why" in clean_hook_title.lower() and "secret" in clean_hook_title.lower():
            t3_core = f"The Truth About {clean_topic_title} Explained"
        else:
            t3_core = f"Why Nobody Talks About This {clean_topic_title} Secret"
        t3 = self._clamp_length(f"{t3_core} #Shorts", max_len=95)

        titles = [t1, t2, t3]
        primary_title = titles[0]

        # 2. Generate 3-Layer Hashtag Pyramid (3 to 5 #-tags, case-insensitively unique)
        # Layer 1: Broad viral platform tags (#Shorts, #Viral)
        # Layer 2: Category/Niche mid-tier tag (#AITech, #Finance, etc.)
        # Layer 3: Specific micro-niche / topic or hook entity tag
        pyramid_tags: list[str] = ["#Shorts", "#Viral"]
        seen_tags_lower: set[str] = {"#shorts", "#viral"}

        def _add_pyramid_tag(candidate: str) -> None:
            if (
                candidate
                and len(candidate) > 2
                and candidate.lower() not in seen_tags_lower
                and len(pyramid_tags) < 5
            ):
                seen_tags_lower.add(candidate.lower())
                pyramid_tags.append(candidate)

        _add_pyramid_tag(_to_pascal_hashtag(norm_niche))
        _add_pyramid_tag(_to_pascal_hashtag(clean_topic_title))

        # Layer 3 fallback/enrichment from hook keywords
        hook_keywords = [
            w for w in re.findall(r"[a-zA-Z]{4,}", clean_hook_title) if w.lower() not in _STOP_WORDS
        ]
        if hook_keywords:
            _add_pyramid_tag(_to_pascal_hashtag(hook_keywords[0]))

        for fallback_tag in ("#FYP", "#Trending", "#LearnOnShorts"):
            if len(pyramid_tags) >= 3:
                break
            _add_pyramid_tag(fallback_tag)

        # 3. Clean Search Keywords (No #, capped at MAX_TAGS_SHORTS, total string <= 500 chars)
        topic_kw = clean_topic_title.lower()
        niche_kw = norm_niche.replace("_", " ").lower()
        raw_candidates: list[str] = [
            topic_kw,
            niche_kw,
            f"{topic_kw} explained",
            f"{topic_kw} tips",
        ]
        if hook_keywords:
            raw_candidates.append(" ".join(w.lower() for w in hook_keywords[:2]))
        if key_insights:
            for ins in key_insights[:3]:
                words = [
                    w for w in re.findall(r"[a-zA-Z]{4,}", ins.lower()) if w not in _STOP_WORDS
                ]
                if words:
                    raw_candidates.append(" ".join(words[:3]))
        raw_candidates.extend(
            [
                f"{topic_kw} tutorial",
                f"best {topic_kw}",
                "shorts",
                "youtube shorts",
                "viral shorts",
            ]
        )

        clean_tags: list[str] = []
        cur_length = 0
        seen: set[str] = set()

        for c in raw_candidates:
            if len(clean_tags) >= MAX_TAGS_SHORTS:
                break
            tag = re.sub(r"\s+", " ", c.strip().lstrip("#").lower())
            if not tag or tag in seen:
                continue
            seen.add(tag)
            cost = len(tag) + (1 if clean_tags else 0)
            if cur_length + cost <= 490:  # Safety margin under 500 chars
                clean_tags.append(tag)
                cur_length += cost
            else:
                break

        category_id = NICHE_CATEGORY_MAP.get(norm_niche, "28")

        return SEOMetadata(
            primary_title=primary_title,
            titles=titles,
            description_hashtags=pyramid_tags,
            search_tags=clean_tags,
            category_id=category_id,
        )

    def _clamp_length(self, text: str, max_len: int = 95) -> str:
        s = re.sub(r"\s+", " ", text.strip())
        if len(s) <= max_len:
            return s
        has_shorts = s.lower().endswith("#shorts")
        if has_shorts:
            suffix = " #Shorts"
            core = s[: -len("#shorts")].rstrip()
            budget = max(1, max_len - len(suffix) - 3)
            truncated = truncate_on_word(core, budget).rstrip(" -|:,.!?")
            return f"{truncated}...{suffix}"[:max_len]
        truncated = truncate_on_word(s, max(1, max_len - 3)).rstrip(" -|:,.!?")
        return f"{truncated}..."[:max_len]
