"""A rhythm aligned with another track's (the guide's): its important hits shared, the rest the line's own.

1. `hits`: where the guide starts its notes (a chord as one), its pattern looping over the line's length, each scored by
   how much it carries the groove: its place in the bar (the bar's first beat most, then the beats, the half beats),
   a push (just before a beat that has no hit of its own: the funk anticipation), an accent, a long note, a chord
   change (other notes than the hit before).
2. `rhythm`: the anchors, the best scored hits of each bar (how many: `match`), always taken; then `extra` notes a bar:
   with `feel` "together" on the guide's other hits (the better scored first), with "answer" in its rests (where none of
   its notes sounds: call and response), weighted by their place in the beat. On the line's grid: a hit between its
   steps goes to the nearest one.
"""
from __future__ import annotations

import random
from dataclasses import dataclass
from fractions import Fraction

from ..model import Sequence
from ..model import Meter
from . import meter as MT

MATCH = {"key hits": 0.4, "most hits": 0.75, "all hits": 1.0}  # the share of a bar's hits that are anchors
FEELS = ("together", "answer")


@dataclass
class Hit:
    t: Fraction  # beats from the line's start
    length: Fraction
    score: float
    why: str  # ("downbeat", "beat", "push", "offbeat")


def place(t: Fraction, bar: Fraction, beat: Fraction) -> float:
    """How strong a place in the bar is: the bar's first beat 1, a beat 0.6, a half beat 0.35, else 0.2."""
    if t % bar == 0:
        return 1.0
    if t % beat == 0:
        return 0.6
    if t % (beat / 2) == 0:
        return 0.35
    return 0.2


def hits(guide: Sequence, length: Fraction, meter: Meter) -> list[Hit]:
    """The guide's note starts over `length` beats (its pattern looping), scored. Muted notes do not count."""
    one = sorted({e.start: e for e in guide.events if e.notes and not e.muted and e.start < guide.length}.items())
    if not one or guide.length <= 0:
        return []
    starts = {}
    k = 0
    while k * guide.length < length:
        for s, e in one:
            t = s + k * guide.length
            if t < length:
                starts[t] = e
        k += 1
    times = sorted(starts)
    have = set(times)
    bar, beat = meter.bar, meter.beat
    out, prev = [], None
    for t in times:
        e = starts[t]
        score = place(t, bar, beat)
        why = "downbeat" if t % bar == 0 else "beat" if t % beat == 0 else "offbeat"
        nxt = t - t % beat + beat  # (the next beat)
        if t % beat and nxt - t <= beat / 4 and nxt % length not in have:  # (a push into a beat without a hit; the
            # line's end: its start, as it loops)
            score += 0.8
            why = "push"
        if e.accent:
            score += 0.3
        score += min(0.4, float(e.length / beat) * 0.2)
        pitches = sorted(n.pitch for n in e.notes)
        if prev is not None and pitches != prev:
            score += 0.3
        prev = pitches
        out.append(Hit(t, e.length, score, why))
    return out


def rhythm(guide_hits: list[Hit], length: Fraction, meter: Meter, step: Fraction, match: str, feel: str,
           extra: int, rng: random.Random, guide: Sequence | None = None) -> tuple[list[Fraction], list[Fraction]]:
    """-> (the onsets, in beats on the grid of `step`; the anchors among them). `guide` (for "answer": where it
    sounds) loops like the hits."""
    bar, beat = meter.bar, meter.beat
    snap = lambda t: min(length - step, round(t / step) * step) if length > step else Fraction(0)  # noqa: E731
    n_bars = max(1, -(-length // bar))
    sounding = _sounding(guide, length) if guide is not None else []
    anchors, onsets = set(), set()
    for b in range(n_bars):
        a, z = b * bar, min(length, (b + 1) * bar)
        mine = [h for h in guide_hits if a <= h.t < z]
        if mine:
            want = max(1, round(MATCH[match] * len(mine) + 1e-9))
            best = sorted(mine, key=lambda h: (-h.score, h.t))[:want]
            for h in best:
                anchors.add(snap(h.t))
        onsets |= anchors
        # the extra notes of this bar
        taken = {t for t in onsets if a <= t < z}
        if feel == "together":
            pool = [(snap(h.t), h.score) for h in mine if snap(h.t) not in taken]
        else:
            grid = [a + k * step for k in range(int((z - a) / step))]
            free = [t for t in grid if t not in taken and not any(s <= t < e for s, e in sounding)]
            pool = [(t, place(t - a, bar, beat) + 0.1) for t in free]
        if len(pool) < extra and feel == "together":  # (not enough hits left: the bar's other places)
            grid = [a + k * step for k in range(int((z - a) / step))]
            pool += [(t, place(t - a, bar, beat) * 0.5) for t in grid
                     if t not in taken and t not in {p for p, _ in pool}]
        for _ in range(min(extra, len(pool))):
            t = _pick(rng, pool)
            pool = [(p, w) for p, w in pool if p != t]
            onsets.add(t)
    return sorted(onsets), sorted(anchors)


def _pick(rng: random.Random, pool: list[tuple[Fraction, float]]) -> Fraction:
    tot = sum(w for _, w in pool)
    x = rng.random() * tot
    for t, w in pool:
        x -= w
        if x <= 0:
            return t
    return pool[-1][0]


def _sounding(guide: Sequence, length: Fraction) -> list[tuple[Fraction, Fraction]]:
    """Where the guide sounds over `length` (its pattern looping): (from, to) beats."""
    out = []
    if guide.length <= 0:
        return out
    k = 0
    while k * guide.length < length:
        for e in guide.events:
            if e.notes and not e.muted:
                s = e.start + k * guide.length
                if s < length:
                    out.append((s, s + e.length))
        k += 1
    return out


def summary(onsets: list[Fraction], anchors: list[Fraction], guide_hits: list[Hit]) -> str:
    """"12 notes, 7 with the guide's hits (2 pushes)"."""
    at = {h.t: h for h in guide_hits}
    shared = [t for t in onsets if t in at]
    pushes = sum(1 for t in anchors if t in at and at[t].why == "push")
    return (f"{len(onsets)} notes, {len(shared)} on the guide's hits" + (f" ({pushes} pushes)" if pushes else ""))
