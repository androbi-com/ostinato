"""The harmony of a pattern, device-independent: which chord sounds at each step, and its name.

A chord is two or more pitch classes sounding together (events that start together, or overlap). Between chords
(rests, single notes) the last chord goes on; a pattern loops, so before its first chord the last one sounds.
Names come from templates (triads, sevenths, shells, power chords): the template that explains the notes best, its
root preferably the bass.
"""
from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction

from ..model import Key, Sequence
from . import scales as SC

# (suffix, intervals above the root), most usual first: earlier wins a tie
TEMPLATES: tuple[tuple[str, tuple[int, ...]], ...] = (
    ("", (0, 4, 7)), ("m", (0, 3, 7)), ("7", (0, 4, 7, 10)), ("m7", (0, 3, 7, 10)), ("maj7", (0, 4, 7, 11)),
    ("°", (0, 3, 6)), ("ø7", (0, 3, 6, 10)), ("°7", (0, 3, 6, 9)), ("+", (0, 4, 8)), ("sus4", (0, 5, 7)),
    ("m(maj7)", (0, 3, 7, 11)), ("6", (0, 4, 7, 9)), ("sus2", (0, 2, 7)), ("7sus4", (0, 5, 7, 10)),
    ("7", (0, 4, 10)), ("m7", (0, 3, 10)), ("maj7", (0, 4, 11)),  # (shells: no fifth)
    ("", (0, 4)), ("m", (0, 3)), ("5", (0, 7)),
)


@dataclass(frozen=True)
class Chord:
    pcs: frozenset[int]  # its pitch classes
    root: int | None  # pitch class (None: no template fits)
    suffix: str  # "m7", "" (major), "°"...
    bass: int | None  # the lowest note's pitch class

    def tones(self) -> frozenset[int]:
        return self.pcs

    def name(self, key: Key | None = None) -> str:
        """"Dm7", "C/E", "Bb"; spelled in the key (else with sharps). No template: its notes, "{C D F#}"."""
        if self.root is None:
            return "{" + " ".join(_pc_name(p, key) for p in sorted(self.pcs)) + "}"
        out = _pc_name(self.root, key) + self.suffix
        if self.bass is not None and self.bass != self.root:
            out += "/" + _pc_name(self.bass, key)
        return out


def _pc_name(pc: int, key: Key | None) -> str:
    return SC.display_name(60 + pc % 12, key).rstrip("-0123456789")


def name_chord(pcs, bass: int | None = None) -> Chord:
    """The chord of these pitch classes (bass: the lowest note's, preferred as the root)."""
    pcs = frozenset(p % 12 for p in pcs)
    best = None
    for root in sorted(pcs):
        rel = {(p - root) % 12 for p in pcs}
        for order, (suffix, ivs) in enumerate(TEMPLATES):
            t = set(ivs)
            if not t <= rel:
                continue
            score = (len(t) - 2 * len(rel - t), root == bass, -order)
            if best is None or score > best[0]:
                best = (score, root, suffix)
    if best is None:
        return Chord(pcs, None, "", bass)
    return Chord(pcs, best[1], best[2], bass)


def chords_by_step(seq: Sequence, step: Fraction, steps: int) -> list[Chord | None]:
    """The chord at each of `steps` steps of length `step` (from 0), the pattern `seq` looping under them.
    None everywhere when it has no chords."""
    if seq.length <= 0:
        return [None] * steps
    sounding = [e for e in seq.events if e.notes and not e.muted]
    # the pattern's own chords, at the start of each of its events and its steps (one pass)
    cuts = sorted({Fraction(0)} | {e.start % seq.length for e in sounding})

    def at(t: Fraction) -> Chord | None:
        notes = [n.pitch for e in sounding if e.start <= t < e.end for n in e.notes]
        notes += [n.pitch for e in sounding if e.end > seq.length and t < e.end - seq.length for n in e.notes]
        if len({p % 12 for p in notes}) < 2:
            return None
        return name_chord(notes, min(notes) % 12)

    pass_chords = [(c, at(c)) for c in cuts]
    last = next((ch for _, ch in reversed(pass_chords) if ch is not None), None)
    if last is None:
        return [None] * steps
    # each cut's chord, or the one before it (the last of the pass before the first)
    timeline, cur = [], last
    for t, ch in pass_chords:
        cur = ch or cur
        timeline.append((t, cur))
    out = []
    for i in range(steps):
        t = (i * step) % seq.length
        ch = last
        for start, c in timeline:
            if start <= t:
                ch = c
            else:
                break
        out.append(ch)
    return out


def segments(chords: list[Chord | None]) -> list[tuple[int, int, Chord | None]]:
    """Runs of the same chord: (first step, steps, chord)."""
    out: list[tuple[int, int, Chord | None]] = []
    for i, c in enumerate(chords):
        if out and out[-1][2] == c:
            out[-1] = (out[-1][0], out[-1][1] + 1, c)
        else:
            out.append((i, 1, c))
    return out
