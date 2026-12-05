"""A track's pattern made to fit limits (model.WriteLimits): Ostinato's own (model.ostinato_limits), or a connected
device's, which are then Ostinato's (ostinato.project). Its notes on the grid, one chord per step, at most so many
notes a step, each lasting to the next step that plays at most; what had to be adapted is said in words."""
from __future__ import annotations

import copy
import math
from fractions import Fraction

from ..model import Event, Grid, Sequence, WriteLimits


def fit(seq: Sequence, limits: WriteLimits, drum: bool) -> tuple[Sequence, list[str]]:
    """-> (the pattern as it fits, what was adapted). ValueError where it cannot: no step grid, a step length the
    limits do not have, more steps than they allow."""
    if seq.grid is None:
        raise ValueError("a pattern needs a step grid (fit the sequence to its limits first)")
    q, L = seq.grid.step, seq.grid.steps
    name = next((n for n, b in limits.grids.items() if b == q), None)
    if name is None:
        raise ValueError(f"no step length of {q} beats here (step lengths: {', '.join(limits.grids)})")
    if not 1 <= L or (limits.max_steps is not None and L > limits.max_steps):
        raise ValueError(f"a pattern has 1..{limits.max_steps or 'any number of'} steps, not {L}")
    notes: list[str] = []
    at: dict[Fraction, Event] = {}
    for e in copy.deepcopy(seq.events):
        pos = e.start / q
        if pos.denominator != 1 or not 0 <= pos < L:
            notes.append(f"an event at beat {float(e.start) + 1:g} is off the {name} grid or past the end: left out")
        elif not e.notes:
            continue
        elif e.start in at:  # (two events on one step: one step holds one chord)
            o = at[e.start]
            o.notes += e.notes
            o.length = max(o.length, e.length)
            o.accent, o.slide, o.muted = o.accent or e.accent, o.slide or e.slide, o.muted and e.muted
        else:
            at[e.start] = e
    order = [at[k] for k in sorted(at)]
    most = limits.max_notes
    for k, e in enumerate(order):
        by_pitch = {}
        for n in e.notes:
            by_pitch.setdefault(n.pitch, n)
        e.notes = list(by_pitch.values())
        if len(e.notes) > most:
            notes.append(f"step {int(e.start / q) + 1}: {len(e.notes)} notes, a step holds {most}: kept the first {most}")
            e.notes = e.notes[:most]
        end = order[k + 1].start if k + 1 < len(order) else L * q  # (a note lasts to the next one at most)
        e.length = q if drum else min(max(q, math.ceil(e.length / q) * q), end - e.start)
    kind = "drums" if drum else "chords" if any(len(e.notes) > 1 for e in order) else "melodic"
    return Sequence(kind, L * q, order, Grid(q, L, name)), notes


def device_offset(offset: Fraction, step: Fraction, limits: WriteLimits) -> Fraction:
    """A timing offset (beats) as a device with these limits plays it: rounded to its unit (a fraction of a step),
    within its range; exactly where it has no unit."""
    if limits.offset_unit is None:
        return Fraction(offset)
    u = limits.offset_unit
    n = round(Fraction(offset) / step / u)
    lo, hi = -limits.offset_max / u, limits.offset_max / u - 1
    return max(lo, min(hi, n)) * u * step


def changed(a: Sequence, b: Sequence) -> int:
    """How many steps differ between two patterns."""
    key = lambda e: (e.start, e.length, tuple((n.pitch, n.velocity, n.level, n.ratchet) for n in e.notes), e.accent,
                     e.slide, e.muted, e.offset)
    x, y = {key(e) for e in a.events}, {key(e) for e in b.events}
    return len({k[0] for k in x ^ y})


def fits(seq: Sequence, limits: WriteLimits) -> str | None:
    """Why the pattern does not go onto these limits as it is (None: it does). For a transfer: nothing is adapted."""
    if seq.grid is None:
        return "it has no step grid"
    if not any(b == seq.grid.step for b in limits.grids.values()):
        return f"no {seq.grid.name or str(seq.grid.step) + '-beat'} steps there (it has {', '.join(limits.grids)})"
    if limits.max_steps is not None and seq.grid.steps > limits.max_steps:
        return f"{seq.grid.steps} steps, it takes {limits.max_steps} at most"
    most = max((len(e.notes) for e in seq.events), default=0)
    if most > limits.max_notes:
        return f"{most} notes on one step, it takes {limits.max_notes}"
    return None
