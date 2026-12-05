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
        """"Dm7", "C/E", "Bb"; a root in the key spelled as there, else the spelling its chord needs the fewest
        accidentals for (Eb-G-Bb, not D#-F##-A#), the bass as a tone of that chord. No template: its notes,
        "{C D F#}"."""
        if self.root is None:
            return "{" + " ".join(_pc_name(p, key) for p in sorted(self.pcs)) + "}"
        out = SC.name(self.root_spelling(key)) + self.suffix
        bass = self.bass_spelling(key)
        return out + ("/" + SC.name(bass) if bass else "")

    def tone_spelling(self, pc: int, key: Key | None) -> tuple[str, int] | None:
        """(letter, alter) of one of its tones as the chord spells it (Ab major: Ab C Eb); None: not a tone, or no
        root."""
        if self.root is None or pc % 12 not in self.pcs:
            return None
        letter, alter = self.root_spelling(key)
        L = SC.LETTERS[(SC.LETTERS.index(letter) + LETTER_STEPS[(pc - self.root) % 12]) % 7]
        return L, ((pc - SC.LETTER_PC[SC.LETTERS.index(L)] + 6) % 12) - 6

    def bass_spelling(self, key: Key | None) -> tuple[str, int] | None:
        """(letter, alter) of a bass that is not the root (a tone of the chord: spelled as in it); None: none."""
        if self.root is None or self.bass is None or self.bass == self.root:
            return None
        if self.bass in self.pcs:
            return self.tone_spelling(self.bass, key)
        own = SC.key_spelling(key).get(self.bass)
        return own if own is not None else SC.spell_pc(self.bass, SC.flats_outside(key))

    def root_spelling(self, key: Key | None) -> tuple[str, int]:
        """(letter, alter) of the root."""
        own = SC.key_spelling(key).get(self.root)
        if own is not None:
            return own
        best = None
        flats = SC.flats_outside(key)
        for li, lpc in enumerate(SC.LETTER_PC):
            alter = ((self.root - lpc + 6) % 12) - 6
            if abs(alter) > 1:
                continue
            cost = abs(alter)
            for pc in self.pcs:
                iv = (pc - self.root) % 12
                L = (li + LETTER_STEPS[iv]) % 7
                a = ((pc - SC.LETTER_PC[L] + 6) % 12) - 6
                cost += abs(a) + (10 if abs(a) > 1 else 0)
            cost += 0 if (alter < 0) == flats or alter == 0 else 0.5  # (a tie: as the key's accidentals)
            if best is None or cost < best[0]:
                best = (cost, (SC.LETTERS[li], alter))
        return best[1]


# letters above the root for each interval (a third: two letters up; a sixth takes the place of a seventh's letter
# only as a sixth)
LETTER_STEPS = {0: 0, 1: 1, 2: 1, 3: 2, 4: 2, 5: 3, 6: 4, 7: 4, 8: 4, 9: 5, 10: 6, 11: 6}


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


def event_chords(seq: Sequence) -> list[tuple[Fraction, Chord]]:
    """The chords as written, one pass: (start, chord) of each sounding event of two or more pitch classes whose
    chord is not the one before it (the first always)."""
    out: list[tuple[Fraction, Chord]] = []
    for e in seq.sounding():
        pitches = [n.pitch for n in e.notes]
        if len({p % 12 for p in pitches}) < 2:
            continue
        c = name_chord(pitches, min(pitches) % 12)
        if not out or out[-1][1] != c:
            out.append((e.start, c))
    return out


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
