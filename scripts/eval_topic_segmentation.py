"""Tune topic-shift detection on a synthetic multi-topic transcript benchmark.

Stitches sentences from distinct topic vocabularies (with shared filler words and a little
cross-topic noise) into a transcript with KNOWN topic boundaries, then scores boundary detection
for different parameter settings. Run: python scripts/eval_topic_segmentation.py
"""

from __future__ import annotations

import itertools
import random
import statistics
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from autoshorts.decision import topic_segmentation as ts  # noqa: E402

TOPICS = {
    "cooking": "dough starter flour oven crust bake yeast knead loaf butter simmer sauce garlic spice recipe".split(),
    "space": "rocket orbit launch telescope galaxy planet mars gravity astronaut satellite thruster comet nebula".split(),
    "finance": "invest stock market portfolio dividend inflation savings mortgage budget bonds equity interest credit".split(),
    "fitness": "squat protein workout cardio muscle reps stretch marathon sprint endurance dumbbell recovery".split(),
    "coding": "python function compiler database server latency bug deploy repository framework API testing cache".split(),
    "history": "empire dynasty treaty revolution battle monarch colony archive century conquest senate legion".split(),
    "music": "guitar melody chord rhythm studio vocals piano tempo album harmony drummer concert lyrics".split(),
    "health": "sleep nutrition vitamin therapy immune doctor symptoms hydration stress anxiety wellness habit".split(),
}
FILLER = (
    "really actually basically people think when about because always never every other".split()
)


def sentence(rng: random.Random, topic: str, noise: float) -> str:
    vocab = TOPICS[topic]
    words = [rng.choice(vocab) for _ in range(rng.randint(5, 8))]
    words += [rng.choice(FILLER) for _ in range(rng.randint(3, 5))]
    if rng.random() < noise:
        words.append(rng.choice(TOPICS[rng.choice(list(TOPICS))]))
    rng.shuffle(words)
    return " ".join(words).capitalize() + "."


def make(seed: int, noise: float) -> tuple[list[dict], set[int]]:
    rng = random.Random(seed)
    order = rng.sample(list(TOPICS), 6)
    segs, truth = [], set()
    t = 0.0
    for topic in order:
        if segs:
            truth.add(len(segs))
        for _ in range(rng.randint(10, 18)):
            segs.append({"start": t, "end": t + 4.5, "text": sentence(rng, topic, noise)})
            t += 5.0
    return segs, truth


def score(found: set[int], truth: set[int], tol: int = 1) -> tuple[float, float]:
    hit = {f for f in found if any(abs(f - x) <= tol for x in truth)}
    rec = sum(1 for x in truth if any(abs(f - x) <= tol for f in found)) / len(truth)
    prec = len(hit) / len(found) if found else 0.0
    return rec, prec


def evaluate(block: int, k: float, noise: float) -> float:
    f1s = []
    for seed in range(40):
        segs, truth = make(seed, noise)
        ts.CUTOFF_SPREADS = k
        found = set(ts.topic_shift_strengths(segs, block=block))
        r, p = score(found, truth)
        f1s.append(0.0 if r + p == 0 else 2 * r * p / (r + p))
    return statistics.fmean(f1s)


if __name__ == "__main__":
    rows = []
    for block, k in itertools.product((3, 4, 5, 6, 8), (0.0, 0.25, 0.5, 0.75, 1.0)):
        rows.append((block, k, evaluate(block, k, 0.3), evaluate(block, k, 0.8)))
    print("block  k     F1(noise .3)  F1(noise .8)")
    for b, k, a, c in sorted(rows, key=lambda r: -(r[2] + r[3])):
        print(f"{b:>5}  {k:<4}  {a:.3f}         {c:.3f}")
