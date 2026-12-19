"""Ostinato's sequences as the notes of a Live clip, and back.

A Live note is [pitch, start, duration, velocity, mute] (beats from the clip's start, as floats). An event becomes its
notes the way the virtual device plays it (ostinato.backends.virtual_gm.player.compile_hits): level and accent scale
the velocity, a ratchet is that many shorter notes, the timing offset moves the start (wrapped into the loop), a slid
note reaches a little into the next one. Live holds notes at their full length (no gate), and a muted event's notes
are Live's muted notes.

Back from Live: the events whose notes are all still there are kept as they were (their level, ratchet, accent,
exact offset); the other notes become plain events, each on its nearest step with the rest as its timing offset.
"""
from __future__ import annotations

from collections import Counter
from fractions import Fraction

from ...model import Event, Grid, Note, Sequence

VELOCITY = 100  # of a note that has none
LEVEL_SCALE = {"ghost": 0.45, "soft": 0.7, "normal": 1.0, "hard": 1.25}
ACCENT_SCALE = 1.2
SLIDE_OVERLAP = Fraction(3, 100)  # beats a slid note reaches into the next one
MIN_LENGTH = Fraction(1, 128)
DIGITS = 4  # notes are compared to this many decimals of a beat (Live keeps floats)

LiveNote = list  # [pitch, start, duration, velocity, mute]


def event_notes(e: Event, length: Fraction) -> list[LiveNote]:
    """One event as Live notes (in a loop of `length` beats)."""
    out = []
    start = (e.start + e.offset) % length
    for n in e.notes:
        v = (n.velocity or VELOCITY) * LEVEL_SCALE.get(n.level, 1.0) * (ACCENT_SCALE if e.accent else 1.0)
        vel = max(1, min(127, round(v)))
        r = max(1, n.ratchet)
        part = e.length / r
        for k in range(r):
            dur = part + (SLIDE_OVERLAP if e.slide and k == r - 1 else 0)
            out.append([n.pitch, float((start + k * part) % length), float(max(MIN_LENGTH, dur)), vel, bool(e.muted)])
    return out


def rendered(events: list[Event], length: Fraction) -> list[tuple[int, LiveNote]]:
    """The events' notes as Live holds them: (the event's index, the note). Live lets no note run into the next one
    of the same pitch (it shortens it): Ostinato's notes are shortened the same way before they are written (a groove
    or an offset can move a note into the next), so that what Live keeps is what was written."""
    out = [(i, n) for i, e in enumerate(events) if e.notes for n in event_notes(e, length)]
    by_pitch: dict[int, list[LiveNote]] = {}
    for _, n in out:
        by_pitch.setdefault(n[0], []).append(n)
    for ns in by_pitch.values():
        ns.sort(key=lambda n: n[1])
        for a, b in zip(ns, ns[1:]):
            gap = b[1] - a[1]
            if gap > 1e-9 and a[2] > gap:
                a[2] = gap
    return out


def to_notes(seq: Sequence) -> list[LiveNote]:
    """A sequence as the notes of a Live clip of seq.length beats, in time order."""
    return sorted((n for _, n in rendered(seq.events, seq.length)), key=lambda n: (n[1], n[0]))


def note_key(n) -> tuple:
    return (int(n[0]), round(float(n[1]), DIGITS), round(float(n[2]), DIGITS), int(round(float(n[3]))), bool(n[4]))


def notes_key(length, notes) -> tuple:
    """What a clip holds, comparable: its length and its notes (as a sorted tuple)."""
    return (round(float(length), DIGITS), tuple(sorted(note_key(n) for n in notes)))


def from_notes(base: Sequence, notes: list[LiveNote], length: float) -> Sequence:
    """A clip's notes (and loop length) as a sequence, on `base`'s grid: base's events whose notes are all in the clip
    stay as they are, the clip's other notes become new events."""
    q = base.grid.step if base.grid is not None else Fraction(1, 4)
    steps = max(1, round(Fraction(length).limit_denominator(1 << 16) / q))
    L = q * steps
    pool = Counter(note_key(n) for n in notes)
    kept = []
    inside = [e for e in base.events if e.notes and 0 <= e.start < L]
    per_event: dict[int, Counter] = {}
    for i, n in rendered(inside, L):  # (as Ostinato wrote them: shortened as Live shortens them)
        per_event.setdefault(i, Counter())[note_key(n)] += 1
    for i, e in enumerate(inside):
        keys = per_event.get(i, Counter())
        if all(pool[k] >= c for k, c in keys.items()):
            pool -= keys
            kept.append(e)
    new: dict[tuple, Event] = {}
    for k, c in sorted(pool.items(), key=lambda kc: (kc[0][1], kc[0][0])):
        pitch, start, dur, vel, mute = k
        x = Fraction(start).limit_denominator(1 << 16)
        step = round(x / q)
        offset = x - step * q
        at = (step % steps) * q
        for _ in range(c):
            ev = new.get((at, offset, dur, mute))
            if ev is None:
                ev = new[(at, offset, dur, mute)] = Event(at, Fraction(dur).limit_denominator(1 << 16), [],
                                                          muted=mute, offset=offset)
            ev.notes.append(Note(pitch, velocity=vel))
    events = kept + list(new.values())
    events.sort(key=lambda e: (e.start, e.offset))
    grid = Grid(q, steps, base.grid.name if base.grid is not None else "1/16")
    return Sequence(base.kind, L, events, grid, base.meter)
