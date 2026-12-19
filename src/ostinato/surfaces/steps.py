"""A clip as an analog sequencer sees it (a controller's step mode): one element per step of the clip's grid, each a
note, a continuation (the step before it held on one step longer: a note's, or a pause's), or a pause. A controller
shows them 8 at a time (a page), a button for each: a press makes a note a pause and a pause a note (the scale's
root, level 100), Shift + the button makes it a continuation of what comes before (a continuation: a note of its own
again); the upper row of knobs sets a note's pitch (in the key's scale, an octave either side of the root), the lower
row its level (velocity).

Only a clip whose notes are one at a time can be shown so: no chords, no notes that overlap, each starting on a step.
The edits here return a new sequence (the caller writes it).

A drum track is shown a sound at a time (a lane: kick, snare...): its hits as elements, the same buttons and level
knobs; the first upper knob chooses the sound, up and down the track's rows (its drum layout's, drumkit.py, as the
page draws them), the other upper knobs have nothing to do. Hits of
other sounds on the same steps are no matter; a hit that sounds on into the lane's next one ends there."""
from __future__ import annotations

import copy
from dataclasses import dataclass
from fractions import Fraction

from ..model import Event, Key, Note, Sequence
from ..music.scales import key_mask

PAGE = 8  # elements on a page (the controller's 8 buttons and knob columns)
VELOCITY = 100  # a new note's level, and a note's that has none
MIDDLE = 60  # with no notes, the root is the one nearest to this (C4)

@dataclass
class Element:
    kind: str  # "note" / "hold" (a continuation) / "rest" (a pause)
    pitch: int | None = None  # a note's (a continuation's: the note it holds)
    velocity: int | None = None


def lane(seq: Sequence, pitch: int) -> Sequence:
    """A drum clip's hits of one sound, a note per event (a hit that sounds on into the next one: up to it)."""
    out = seq.copy()
    hits = sorted((Event(e.start, e.length, [Note(n.pitch, n.velocity, n.level, n.ratchet)], muted=e.muted, offset=e.offset)
                   for e in seq.events for n in e.notes if n.pitch == pitch), key=lambda e: e.start)
    for a, b in zip(hits, hits[1:]):
        if b.start > a.start and a.end > b.start:
            a.length = b.start - a.start
    out.events = hits
    return out


def merge(seq: Sequence, pitch: int, hits: Sequence) -> Sequence:
    """The drum clip with its hits of `pitch` those of `hits` (a lane): one with another sound's at the same start
    and length joins its event."""
    out = seq.copy()
    events = []
    for e in out.events:
        e.notes = [n for n in e.notes if n.pitch != pitch]
        if e.notes:
            events.append(e)
    for h in hits.events:
        same = next((e for e in events if e.start == h.start and e.length == h.length and e.offset == h.offset
                     and e.muted == h.muted), None)
        if same is not None:
            same.notes.append(h.notes[0])
            same.notes.sort(key=lambda n: n.pitch)
        else:
            events.append(h)
    out.events = sorted(events, key=lambda e: e.start)
    return out


def why_not(seq: Sequence, drum: bool = False) -> str | None:
    """Why the clip (a drum clip: a lane of it) cannot be shown as elements (None: it can)."""
    if seq.grid is None or seq.grid.steps < 1:
        return "the clip has no steps"
    step = seq.grid.step
    end = None
    for e in sorted((e for e in seq.events if e.notes), key=lambda e: e.start):
        if len(e.notes) > 1:
            return "it has chords"
        if e.start % step:
            return "a hit starts between steps" if drum else "a note starts between steps"
        if end is not None and e.start < end:
            return "notes overlap"
        end = e.end
    return None


def _first(e: Event, step: Fraction) -> int:
    return int(e.start / step)


def _last(e: Event, step: Fraction) -> int:
    """The last step a note sounds in (at least its first)."""
    n = -(-e.length // step)  # (steps it reaches into, rounded up)
    return _first(e, step) + max(1, int(n)) - 1


def _cover(seq: Sequence, k: int) -> Event | None:
    """The note sounding in step k."""
    step = seq.grid.step
    return next((e for e in seq.events if e.notes and _first(e, step) <= k <= _last(e, step)), None)


def elements(seq: Sequence) -> list[Element]:
    """The clip's elements, one per step (call why_not first)."""
    step, n = seq.grid.step, seq.grid.steps
    out = [Element("rest") for _ in range(n)]
    for e in seq.events:
        if not e.notes:
            continue
        note = e.notes[0]
        a = _first(e, step)
        for k in range(a, min(n, _last(e, step) + 1)):
            out[k] = Element("note" if k == a else "hold", note.pitch, note.velocity)
    return out


def anchor(seq: Sequence, key: Key) -> int:
    """The root the pitch knobs turn around: the root nearest the clip's notes (their middle), else nearest C4."""
    ps = [e.notes[0].pitch for e in seq.events if e.notes]
    mid = sum(ps) / len(ps) if ps else MIDDLE
    return min((key.root % 12 + 12 * o for o in range(11)), key=lambda p: (abs(p - mid), p))


def pitches(key: Key, root: int) -> list[int]:
    """What a pitch knob chooses from: the key's scale from an octave below the root to an octave above it."""
    mask = key_mask(key)
    return [p for p in range(root - 12, root + 13) if 0 <= p <= 127 and (mask >> ((p - key.root) % 12)) & 1]


def press(seq: Sequence, k: int, root: int) -> tuple[Sequence, str]:
    """A button: a note becomes a pause (and the steps that held it), a continuation ends the note it holds there
    (a pause from there on), a pause becomes a note (the root, one step). -> (the new clip, what happened)."""
    seq = seq.copy()
    step = seq.grid.step
    e = _cover(seq, k)
    if e is not None and _first(e, step) == k:
        seq.events.remove(e)
        return seq, "pause"
    if e is not None:
        e.length = k * step - e.start
        return seq, "pause"
    seq.events.append(Event(k * step, step, [Note(root, VELOCITY)]))
    seq.events.sort(key=lambda x: x.start)
    return seq, "note"


def shift(seq: Sequence, k: int) -> tuple[Sequence, str]:
    """Shift + a button: the element continues the one before it (the note sounding there one step longer, with the
    steps this one's note held; none: the pause goes on); a continuation becomes a note of its own, the pitch it
    held. -> (the new clip, what happened)."""
    seq = seq.copy()
    step = seq.grid.step
    e = _cover(seq, k)
    before = _cover(seq, k - 1) if k > 0 else None
    if e is not None and _first(e, step) == k:  # (a note: into the one before, or a pause)
        seq.events.remove(e)
        if before is not None:
            before.length = e.end - before.start
            return seq, "continuation"
        return seq, "pause"
    if e is not None:  # (a continuation: split off as a note of its own)
        end = e.end
        e.length = k * step - e.start
        new = copy.deepcopy(e)
        new.start, new.length, new.offset = k * step, end - k * step, Fraction(0)
        seq.events.append(new)
        seq.events.sort(key=lambda x: x.start)
        return seq, "note"
    if before is not None:  # (a pause after a note: the note one step longer)
        before.length = (k + 1) * step - before.start
        return seq, "continuation"
    return seq, "pause"


def turn_pitch(seq: Sequence, k: int, delta: int, choices: list[int]) -> Sequence | None:
    """The note at step k `delta` steps on in `choices` (from the nearest one; at the ends it stays). None: no note
    starts there (a continuation or a pause), or it would not change."""
    e = _cover(seq, k)
    if e is None or _first(e, seq.grid.step) != k or not choices:
        return None
    p = e.notes[0].pitch
    if p in choices:
        i = choices.index(p) + delta
    elif delta > 0:  # (off the list: the first step is to the next one that way)
        i = next((j for j, c in enumerate(choices) if c > p), len(choices) - 1) + delta - 1
    else:
        i = next((j for j in range(len(choices) - 1, -1, -1) if choices[j] < p), 0) + delta + 1
    want = choices[max(0, min(len(choices) - 1, i))]
    if want == p:
        return None
    seq = seq.copy()
    _cover(seq, k).notes[0].pitch = want
    return seq


def turn_velocity(seq: Sequence, k: int, delta: int) -> Sequence | None:
    """The note at step k `delta` louder (1..127). None: no note starts there, or it would not change."""
    e = _cover(seq, k)
    if e is None or _first(e, seq.grid.step) != k:
        return None
    v = e.notes[0].velocity or VELOCITY
    want = max(1, min(127, v + delta))
    if want == e.notes[0].velocity and e.notes[0].level == "normal":
        return None
    seq = seq.copy()
    n = _cover(seq, k).notes[0]
    n.velocity, n.level = want, "normal"  # (the level the knob shows is the one played)
    return seq


def lane_level(seq: Sequence) -> int | None:
    """A lane's level as its knob shows it: its hits' loudest velocity (None: no hits)."""
    vs = [e.notes[0].velocity or VELOCITY for e in seq.events if e.notes]
    return max(vs) if vs else None


def turn_lane(seq: Sequence, delta: int) -> Sequence | None:
    """Every hit of a lane `delta` louder, together: the step shrinks so that none goes past 127 or below 1 (their
    differences, accents and ghost notes, stay). None: no hits, or nothing would change."""
    hits = [e.notes[0] for e in seq.events if e.notes]
    if not hits or not delta:
        return None
    vs = [n.velocity or VELOCITY for n in hits]
    delta = min(delta, 127 - max(vs)) if delta > 0 else max(delta, 1 - min(vs))
    if not delta and all(n.level == "normal" and n.velocity for n in hits):
        return None
    out = seq.copy()
    for e in out.events:
        if e.notes:
            n = e.notes[0]
            n.velocity, n.level = (n.velocity or VELOCITY) + delta, "normal"
    return out


def set_lane(seq: Sequence, pitch: int, hits: Sequence) -> Sequence:
    """The drum clip with its `pitch` hits as loud as the lane's (their velocity and level; where they are, the
    events and their order stay): a retouch (model.retouched). merge, for a lane whose hits came or went."""
    by = {e.start: e.notes[0] for e in hits.events if e.notes}
    out = seq.copy()
    for e in out.events:
        h = by.get(e.start)
        if h is not None:
            for n in e.notes:
                if n.pitch == pitch:
                    n.velocity, n.level = h.velocity, h.level
    return out
