"""rhythm_reshaper: a new rhythm for a line, on sixteenths (funk-like: sparse, syncopated, short), its harmony kept.

Per run:
1. the line to reshape: the track as it was before the first of this series of runs (GenContext.origin: a reshape is
   always made from the line it started from, so the harmony stays the original's), unless `reshape_from` is
   "current";
2. the pattern goes onto a 1/16 grid if its step is coarser (as long as the device has the steps for it);
3. a rhythm per bar (or one for two bars) repeated, or a new one in every bar (`repeat`): `notes_per_bar` onsets drawn
   among the bar's sixteenths, weighted by where they are in the beat: on the beat, the off-sixteenths ("e"), the
   "and", the last sixteenth before a beat ("a": the push); `syncopation` moves the weight from the beats to the "e"
   and the "a". With `keep_one` the bar's first beat always has a note;
4. each onset takes the notes sounding there in the line (a chord as one); a push (`push_pitch`: an onset on the last
   sixteenth before a beat) takes the next beat's, so the chords change a sixteenth early, as in funk;
5. lengths: `length` "short" (one sixteenth), "mixed" (one or two), "held" (up to the next onset); `ghosts` adds, with
   that probability, a soft repeat of a note on the sixteenth after it (where there is room).
Bars where the line has no notes stay silent. Muted events stay. Velocities and the device's extras go with the notes;
an accent only on a bar's first beat.
"""
from __future__ import annotations

import copy
from fractions import Fraction

from ..model import Event, Grid, Note, Sequence
from ..music import meter as MT
from .base import GenContext, GenResult, Generator, register, weighted_choice

S16 = Fraction(1, 4)  # a sixteenth, in beats (quarter notes)
CHOICES = {"length": ("short", "mixed", "held"), "repeat": ("1 bar", "2 bars", "none"),
           "reshape_from": ("original", "current")}


def slot_weight(t: Fraction, beat: Fraction, sync: float) -> float:
    """How likely an onset is at t (beats from the bar's start), by its place in the beat."""
    f = (t % beat) / beat
    if f == 0:
        return 1.0 - 0.7 * sync
    if t % beat == beat - S16:  # (the "a": the push into the next beat)
        return 0.4 + 0.9 * sync
    if f == Fraction(1, 2):
        return 0.6
    return 0.3 + 0.7 * sync  # (the "e", and in compound time the other off-sixteenths)


@register
class RhythmReshaper(Generator):
    name = "rhythm_reshaper"
    description = ("A new rhythm on sixteenths, sparse and syncopated as in funk: the notes per bar and how "
                   "syncopated you choose, each note takes the chord sounding there (a push the next one's).")
    kinds = ("melodic", "chords")
    order = 6
    asks = ("notes_per_bar", "syncopation", "length", "repeat", "ghosts")

    @classmethod
    def check(cls, cfg: dict, notes: list[str]) -> dict:
        for k, choices in CHOICES.items():
            if cfg[k] not in choices:
                notes.append(f"{k}: {cfg[k]!r} is not one of {', '.join(choices)}; using {choices[0]}")
                cfg[k] = choices[0]
        cfg["notes_per_bar"] = max(1, min(32, int(cfg["notes_per_bar"])))
        cfg["syncopation"] = max(0.0, min(1.0, float(cfg["syncopation"])))
        cfg["ghosts"] = max(0.0, min(1.0, float(cfg["ghosts"])))
        cfg["keep_one"], cfg["push_pitch"] = bool(cfg["keep_one"]), bool(cfg["push_pitch"])
        return cfg

    # ---------------------------------------------------------- the parts of a run
    def base(self, ctx: GenContext) -> Sequence:
        seq = ctx.seq
        if self.cfg["reshape_from"] != "original" or ctx.origin is None or ctx.origin.length != seq.length:
            return seq
        out = ctx.origin.copy()
        out.grid, out.meter = seq.grid, seq.meter
        return out

    @staticmethod
    def grid(seq: Sequence, max_steps: int | None) -> tuple[Grid | None, str]:
        """The 1/16 grid for the pattern (None: as it is) and why not, where it cannot."""
        g = seq.grid
        if g is None or g.step <= S16:
            return None, ""
        steps = int(seq.length / S16)
        if seq.length % S16 or (max_steps is not None and steps > max_steps):
            return None, f"the pattern stays on {g.name or g.step} steps (1/16 needs {steps} steps: too many here)"
        return Grid(S16, steps, "1/16"), f"on 1/16 steps now ({steps}; was {g.steps} of {g.name or g.step})"

    def rhythm(self, rng, bar: Fraction, beat: Fraction, q: Fraction, bars: int) -> list[Fraction]:
        """Onsets (beats from the first bar's start) for `bars` bars."""
        cfg = self.cfg
        out = []
        for b in range(bars):
            slots = [b * bar + k * q for k in range(int(bar / q))]
            fixed = [slots[0]] if cfg["keep_one"] else []
            free = [s for s in slots if s not in fixed]
            want = max(0, min(len(slots), cfg["notes_per_bar"]) - len(fixed))
            ws = [slot_weight(s - b * bar, beat, cfg["syncopation"]) for s in free]
            for _ in range(want):
                if not free:
                    break
                s = weighted_choice(rng, free, ws)
                i = free.index(s)
                del free[i], ws[i]
                fixed.append(s)
            out += sorted(fixed)
        return out

    def apply(self, ctx: GenContext) -> GenResult:
        cfg, rng = self.cfg, ctx.rng
        seq = self.base(ctx)
        line = seq.sounding()
        if not line:
            return GenResult(seq, ["no notes to reshape"], "", ctx.key)
        notes = []
        grid, why = self.grid(seq, ctx.max_steps)
        if grid is not None:
            seq.grid = grid
        if why:
            notes.append(why)
        q = max(seq.grid.step if seq.grid else S16, S16)
        m = MT.of(seq)
        bar, beat = m.bar, m.beat
        n_bars = max(1, -(-seq.length // bar))
        per = {"1 bar": 1, "2 bars": 2, "none": n_bars}[cfg["repeat"]]
        shape = self.rhythm(rng, bar, beat, q, min(per, n_bars))
        onsets = sorted({o + k * per * bar for k in range(-(-n_bars // per)) for o in shape
                         if o + k * per * bar < seq.length})

        def sounding_at(t: Fraction) -> Event | None:
            return next((e for e in line if e.start <= t < e.end), None)

        events, pushes = [], 0
        for i, t in enumerate(onsets):
            src = sounding_at(t)
            if src is None:
                continue  # (a rest in the line: it stays one)
            nxt = t + q
            if cfg["push_pitch"] and nxt % beat == 0 and nxt < seq.length:
                ahead = sounding_at(nxt)
                if ahead is not None and sorted(ahead.pitches) != sorted(src.pitches):
                    src, pushes = ahead, pushes + 1
            room = (onsets[i + 1] if i + 1 < len(onsets) else seq.length) - t
            L = {"short": q, "mixed": q * rng.choice((1, 2)), "held": room}[cfg["length"]]
            e = Event(t, min(L, room), [copy.deepcopy(n) for n in src.notes], accent=src.accent and t % bar == 0,
                      extras=copy.deepcopy(src.extras))
            events.append(e)
            if cfg["ghosts"] and room >= e.length + q and rng.random() < cfg["ghosts"]:
                g = Event(e.end, q, [Note(n.pitch, None, "ghost") for n in e.notes], extras=copy.deepcopy(src.extras))
                events.append(g)
        silent = [e for e in seq.events if not (e.notes and not e.muted)]
        seq.events = sorted(events + silent, key=lambda e: (e.start, -len(e.notes)))
        ghosts = sum(1 for e in events if all(n.level == "ghost" for n in e.notes))
        rep = "a new rhythm in every bar" if cfg["repeat"] == "none" else f"a {per}-bar rhythm repeated"
        summary = [f"{len(events) - ghosts} notes on 1/16, {rep}"
                   + (f", {pushes} pushed (the next beat's chord)" if pushes else "")
                   + (f", {ghosts} ghost notes" if ghosts else "")]
        return GenResult(seq, summary + notes, "", ctx.key)

    def plan(self, ctx: GenContext) -> dict:
        cfg = self.cfg
        seq = self.base(ctx)
        if not seq.sounding():
            return {"text": "the track has no notes to reshape"}
        _, why = self.grid(seq, ctx.max_steps)
        sync = cfg["syncopation"]
        feel = "on the beats" if sync < 0.25 else "syncopated" if sync < 0.7 else "very syncopated"
        rep = {"1 bar": "one bar's rhythm repeated", "2 bars": "a two-bar rhythm repeated",
               "none": "a new rhythm in every bar"}[cfg["repeat"]]
        src = "from the line it started from" if cfg["reshape_from"] == "original" else "from the track as it is"
        return {"text": f"{cfg['notes_per_bar']} notes a bar on 1/16, {feel}, {cfg['length']}; {rep}; "
                        f"the chords sounding there" + (", pushes take the next beat's" if cfg["push_pitch"] else "")
                        + f"; {src}" + (f"; {why}" if why else "")}
