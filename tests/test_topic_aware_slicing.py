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


# --- filler / stutter removal in the retention optimizer -----------------------------------


def _words(spec: list[tuple[str, float, float]]) -> list[dict]:
    return [{"word": w, "start": s, "end": e, "probability": 1.0} for w, s, e in spec]


def test_find_disfluencies_flags_fillers_and_stutters_only() -> None:
    from autoshorts.edit_planner.workflow_optimizer import find_disfluencies
    from autoshorts.media.ass_styler import TimedWord

    ws = [
        TimedWord(word="So", start=0.0, end=0.2),
        TimedWord(word="um,", start=0.25, end=0.55),
        TimedWord(word="the", start=0.6, end=0.7),
        TimedWord(word="the", start=0.72, end=0.82),  # stutter -> first "the" dropped
        TimedWord(word="results", start=0.85, end=1.3),
        TimedWord(word="very,", start=1.4, end=1.6),
        TimedWord(word="very", start=1.65, end=1.9),  # emphasis (comma) -> kept
        TimedWord(word="good", start=1.95, end=2.3),
    ]
    assert find_disfluencies(ws) == {1, 2}


def test_optimizer_cuts_filler_word_with_short_gap() -> None:
    from autoshorts.core.models import EditDecisionList
    from autoshorts.edit_planner.workflow_optimizer import optimize_edl_for_retention

    spec: list[tuple[str, float, float]] = []
    t = 0.0
    for i in range(40):
        spec.append((f"word{i}", t, t + 0.3))
        t += 0.35
        if i == 10:  # "um" with tight gaps: total dead span 0.1 + 0.4 + 0.1 < normal 0.45? no: 0.6
            spec.append(("um", t, t + 0.25))
            t += 0.3
    edl, _ = optimize_edl_for_retention(_words(spec), EditDecisionList(), clip_duration=t)
    reasons = [c.reason for c in edl.jump_cuts]
    assert "filler word" in reasons
    um_start = next(s for w, s, _ in spec if w == "um")
    assert any(c.cut_start <= um_start + 0.1 and c.cut_end >= um_start + 0.1 for c in edl.jump_cuts)


def test_dependent_opener_detection_and_completeness_penalty() -> None:
    from autoshorts.decision.window_slicer import (
        compute_narrative_completeness_score,
        has_dependent_opener,
    )

    assert has_dependent_opener("As I said earlier, the market moves.")
    assert has_dependent_opener("Anyway, here is the thing.")
    assert has_dependent_opener("He told me to stop investing.")
    assert not has_dependent_opener("Most people invest wrong. Here is why.")
    assert not has_dependent_opener("")
    standalone = compute_narrative_completeness_score("Most people invest wrong today.")
    dependent = compute_narrative_completeness_score("As I said earlier, people invest wrong.")
    assert dependent < standalone


def test_window_start_avoids_dependent_opener() -> None:
    segs = []
    t = 0.0
    for i in range(30):
        text = (
            "As I said before, this part continues." if i == 3 else f"Fact number {i} stands alone."
        )
        segs.append({"start": t, "end": t + 4.8, "text": text})
        t += 5.0
    windows = slice_transcript_windows(segs, min_duration_seconds=30, max_duration_seconds=60)
    assert windows
    assert not any(abs(w.start - 15.0) < 0.5 for w in windows if w.start < 16)


def test_reaction_cues_raise_heuristic_score() -> None:
    from autoshorts.decision.orchestrator import _heuristic_window_score
    from autoshorts.decision.window_slicer import reaction_cue_count

    assert reaction_cue_count("[Laughter] hahaha no way") == 3
    assert reaction_cue_count("plain explanation of the topic") == 0
    base = "The company lost money last year because costs grew."
    excited = base + " [Laughter] No way!"
    assert _heuristic_window_score(excited, 40.0) > _heuristic_window_score(base, 40.0)


def test_topic_detection_f1_on_synthetic_benchmark() -> None:
    import importlib.util
    from pathlib import Path

    path = Path(__file__).resolve().parents[1] / "scripts" / "eval_topic_segmentation.py"
    spec = importlib.util.spec_from_file_location("eval_topic_segmentation", path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    for noise in (0.3, 0.8):
        assert mod.evaluate(8, 0.75, noise) >= 0.95
