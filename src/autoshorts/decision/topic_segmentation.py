"""Lightweight topic-shift detection over transcript segments (TextTiling-style).

Clips that start where a new topic begins and end before the next topic starts feel
self-contained; windows that straddle a topic change feel like two half-thoughts. This module
finds those shifts from the transcript alone (no model, no network) so the slicer can prefer
topic-aligned boundaries.
"""

from __future__ import annotations

import math
import re
import statistics
from collections import Counter
from collections.abc import Mapping, Sequence
from typing import Any

# How many standard deviations below the mean similarity a dip must be to count as a topic change.
# Tuned with scripts/eval_topic_segmentation.py.
CUTOFF_SPREADS = 0.75

_TOKEN_RE = re.compile(r"[a-z0-9']+")

_STOPWORDS = frozenset(
    """a about after all also am an and any are as at be because been but by can could did do does
    for from get got had has have he her here him his how i if in into is it its just like me more
    my no not now of on one or our out over really she so some than that the their them then there
    these they this to too up us was we were what when which who why will with would you your
    yeah okay right well um uh gonna wanna kind sort thing things know mean going""".split()
)


def content_tokens(text: str) -> list[str]:
    """Lowercased content words of ``text`` (stopwords and 1-2 letter tokens removed)."""
    return [t for t in _TOKEN_RE.findall(text.lower()) if len(t) > 2 and t not in _STOPWORDS]


def token_similarity(a: str, b: str) -> float:
    """Jaccard similarity of the content-word sets of two texts, in [0, 1]."""
    sa, sb = set(content_tokens(a)), set(content_tokens(b))
    if not sa or not sb:
        return 0.0
    return len(sa & sb) / len(sa | sb)


def _cosine(a: Counter[str], b: Counter[str]) -> float:
    if not a or not b:
        return 0.0
    dot = sum(v * b.get(k, 0) for k, v in a.items())
    na = math.sqrt(sum(v * v for v in a.values()))
    nb = math.sqrt(sum(v * v for v in b.values()))
    return dot / (na * nb) if na and nb else 0.0


def topic_shift_strengths(
    segments: Sequence[Mapping[str, Any]], block: int = 8
) -> dict[int, float]:
    """Map segment index -> topic-shift strength in (0, 1] for segments that open a new topic.

    For every gap between segments the vocabulary of the ``block`` segments before it is compared
    with the ``block`` after it. Gaps whose similarity is a local minimum and clearly below the
    transcript average are topic boundaries; strength grows with how deep the dip is. Returns an
    empty dict for transcripts too short to judge (fewer than 8 segments). Defaults (block 8,
    cutoff 0.75 sigma) come from the grid search in scripts/eval_topic_segmentation.py.
    """
    n = len(segments)
    block = min(block, n // 2)  # shorter transcripts use a smaller comparison block
    if block < 4:
        return {}
    bags = [Counter(content_tokens(str(s.get("text", "")))) for s in segments]

    def window(lo: int, hi: int) -> Counter[str]:
        total: Counter[str] = Counter()
        for k in range(max(0, lo), min(n, hi)):
            total.update(bags[k])
        return total

    sims: dict[int, float] = {}
    for gap in range(block, n - block + 1):
        sims[gap] = _cosine(window(gap - block, gap), window(gap, gap + block))
    if len(sims) < 3:
        return {}
    values = list(sims.values())
    mean = statistics.fmean(values)
    spread = statistics.pstdev(values)
    if spread < 1e-6:
        return {}
    cutoff = mean - CUTOFF_SPREADS * spread
    out: dict[int, float] = {}
    for gap, sim in sims.items():
        if sim > cutoff:
            continue
        left, right = sims.get(gap - 1, sim + 1), sims.get(gap + 1, sim + 1)
        if sim > left or sim > right:
            continue  # not a local minimum
        out[gap] = min(1.0, (cutoff - sim) / (2.0 * spread) + 0.3)
    return out


__all__ = ["content_tokens", "token_similarity", "topic_shift_strengths"]
