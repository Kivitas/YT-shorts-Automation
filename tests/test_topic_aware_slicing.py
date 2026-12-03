"""Topic-shift detection, topic/pause-aware window boundaries and diverse clip selection."""

from __future__ import annotations

from autoshorts.core.models import ClipCandidate
from autoshorts.decision.topic_segmentation import token_similarity, topic_shift_strengths
from autoshorts.decision.window_slicer import (
    select_non_overlapping_candidates,
    slice_transcript_windows,
)

COOKING = [
    "Sourdough bread needs a strong starter and patient fermentation.",
    "Feed the starter flour and water every morning before baking.",
    "A mature starter doubles in size and smells pleasantly sour.",
    "Knead the dough gently so the gluten network develops slowly.",
    "Bake the loaf in a hot dutch oven for crisp crust and steam.",
    "Let the bread cool completely before slicing the crumb open.",
]
SPACE = [
    "The rocket engine burns liquid oxygen and kerosene at extreme pressure.",
    "Orbital velocity requires the spacecraft to accelerate sideways around Earth.",
    "Mars missions depend on aerobraking and precise trajectory corrections.",
    "Astronauts train underwater to simulate microgravity spacewalks outside the station.",
    "The telescope observes distant galaxies and measures cosmic expansion rates.",
    "Landing boosters fire thrusters to descend vertically onto the drone ship.",
]


def _transcript(blocks: list[list[str]], seg_len: float = 5.0) -> list[dict]:
    segs: list[dict] = []
    t = 0.0
    for block in blocks:
        for text in block:
            segs.append({"start": t, "end": t + seg_len - 0.2, "text": text})
            t += seg_len
    return segs


def test_topic_shift_found_at_subject_change() -> None:
    segs = _transcript([COOKING * 2, SPACE * 2])  # 12 cooking then 12 space segments
    shifts = topic_shift_strengths(segs)
    assert shifts, "expected a topic boundary"
    strongest = max(shifts, key=shifts.get)
    assert abs(strongest - 12) <= 1
    assert all(0.0 < v <= 1.0 for v in shifts.values())


def test_topic_shift_empty_for_short_or_uniform_transcripts() -> None:
    assert topic_shift_strengths(_transcript([COOKING[:3]])) == {}
    assert topic_shift_strengths(_transcript([["same words here again"] * 30])) == {}


def test_token_similarity() -> None:
    assert token_similarity("sourdough starter bread", "sourdough starter bread") == 1.0
    assert token_similarity("sourdough starter", "rocket engine") == 0.0
    assert token_similarity("", "anything") == 0.0


def test_a_window_opens_exactly_at_the_topic_change() -> None:
    segs = _transcript([COOKING * 2, SPACE * 2])
    topic_change_t = 12 * 5.0
    windows = slice_transcript_windows(segs, min_duration_seconds=30, max_duration_seconds=60)
    assert any(abs(w.start - topic_change_t) < 1.0 for w in windows)


def test_pause_after_segment_is_preferred_end() -> None:
    # Identical text throughout; only segment 9 is followed by a long pause.
    segs = []
    t = 0.0
    for i in range(20):
        segs.append({"start": t, "end": t + 4.5, "text": f"Sentence number {i} ends here."})
        t += 5.0 + (3.0 if i == 9 else 0.0)
    windows = slice_transcript_windows(segs, min_duration_seconds=30, max_duration_seconds=60)
    pause_end = segs[9]["end"]
    assert any(abs(w.end - pause_end) < 1.0 for w in windows)


def _cand(start: float, end: float, text: str, score: float) -> ClipCandidate:
    return ClipCandidate(start=start, end=end, text=text, score=score)


def test_selection_skips_near_duplicate_topics_but_backfills() -> None:
    a = _cand(0, 40, "sourdough starter fermentation bread dough flour", 0.9)
    dup = _cand(100, 140, "sourdough starter fermentation bread dough flour water", 0.85)
    other = _cand(200, 240, "rocket engine orbital velocity spacecraft trajectory", 0.5)
    picked = select_non_overlapping_candidates([a, dup, other], count=2, max_text_similarity=0.5)
    assert [c.start for c in picked] == [0, 200]
    # Not enough distinct clips: falls back to the similar one instead of returning too few.
    picked3 = select_non_overlapping_candidates([a, dup, other], count=3, max_text_similarity=0.5)
    assert len(picked3) == 3
    # Default behaviour (no similarity limit) is unchanged: best two by score.
    assert [c.start for c in select_non_overlapping_candidates([a, dup, other], count=2)] == [
        0,
        100,
    ]
