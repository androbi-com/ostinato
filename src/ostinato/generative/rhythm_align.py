"""rhythm_align: a line's rhythm aligned with another track's (the guide's), its pitches kept in their order.

Per run:
1. the line: the track as it was before the first of this series of runs (GenContext.origin: every run a new
   alignment of the same line), unless `align_from` is "current";
2. the guide: `guide` a track number, or "auto" (the first other track with chords, else with notes; not drums);
3. the pattern goes onto a 1/16 grid when the guide's hits fall between its steps (as long as the device has the steps
   for it);
4. the rhythm (music/align.py): the guide's important hits, as many as `match` says (the bar's first beat, pushes
   before a beat, accents, chord changes count most), always; `extra_notes` more a bar: with `feel` "together" on its
   other hits, with "answer" in its rests;
5. each new note takes the line's note sounding there (else the last one before it): the pitches stay in their order,
   a long note may be heard twice, a short one between two onsets is left out. A push (an onset just before a beat)
   takes the note the line has on that beat, as it does in funk (`push_pitch`);
6. lengths: `length` "held" (up to the next note), "short" (one step, rests between), "mixed".
Muted events stay. Velocities, levels and the device's extras go with the notes; an accent only on a bar's first beat.
"""
from __future__ import annotations

import copy
from fractions import Fraction

from ..model import Event, Sequence
from ..music import align as AL
from ..music import meter as MT
from .base import GenContext, GenResult, Generator, register
from .rhythm_reshaper import S16, RhythmReshaper

CHOICES = {"match": tuple(AL.MATCH), "feel": AL.FEELS, "length": ("held", "short", "mixed"),
           "align_from": ("original", "current")}


class NoGuide(Exception):
    pass


@register
class RhythmAlign(Generator):
    name = "rhythm_align"
    description = ("Aligns the line's rhythm with another track's: the important hits shared (the bar's first beat, "
                   "pushes, chord changes), notes of its own besides; the pitches stay in their order.")
    kinds = ("melodic", "chords")
    order = 6
    asks = ("guide", "match", "feel", "extra_notes", "length")

    @classmethod
    def check(cls, cfg: dict, notes: list[str]) -> dict:
        for k, choices in CHOICES.items():
            if cfg[k] not in choices:
                notes.append(f"{k}: {cfg[k]!r} is not one of {', '.join(choices)}; using {choices[0]}")
                cfg[k] = choices[0]
        g = cfg["guide"]
        if not (g == "auto" or (isinstance(g, int) and not isinstance(g, bool) and g >= 1)):
            notes.append(f"guide: {g!r} is not auto or a track number, using auto")
            cfg["guide"] = "auto"
        cfg["extra_notes"] = max(0, min(16, int(cfg["extra_notes"])))
        cfg["push_pitch"] = bool(cfg["push_pitch"])
        return cfg

    # ---------------------------------------------------------- the parts of a run
    def line(self, ctx: GenContext) -> Sequence:
        seq = ctx.seq
        if self.cfg["align_from"] != "original" or ctx.origin is None or ctx.origin.length != seq.length:
            return seq
        out = ctx.origin.copy()
        out.grid, out.meter = seq.grid, seq.meter
        return out

    def guide(self, ctx: GenContext) -> tuple[int, Sequence]:
        g = self.cfg["guide"]
        if isinstance(g, int):
            if g == ctx.track or g not in ctx.tracks:
                raise NoGuide(f"guide: there is no other track {g}" + (" (it is this one)" if g == ctx.track else ""))
            if not ctx.tracks[g].sounding():
                raise NoGuide(f"guide: track {g} has no notes to align with")
            return g, ctx.tracks[g]
        others = [(t, s) for t, s in sorted(ctx.tracks.items()) if t != ctx.track and s.kind != "drums" and s.sounding()]
        if not others:
            raise NoGuide("no other track has notes to align with: choose a guide track (a drum track too)")
        chords = [(t, s) for t, s in others if any(len(e.notes) > 1 for e in s.sounding())]
        return (chords or others)[0]

    def apply(self, ctx: GenContext) -> GenResult:
        cfg, rng = self.cfg, ctx.rng
        seq = self.line(ctx)
        line = seq.sounding()
        if not line:
            return GenResult(seq, ["the track has no notes to align"], "", ctx.key)
        try:
            t, guide = self.guide(ctx)
        except NoGuide as e:
            return GenResult(seq, [str(e)], "", ctx.key)
        notes = []
        m = MT.of(seq)
        hs = AL.hits(guide, seq.length, m)
        step = seq.grid.step if seq.grid else S16
        if any(h.t % step for h in hs):  # (the guide's hits between the steps: onto 1/16, if it can)
            grid, why = RhythmReshaper.grid(seq, ctx.max_steps)
            if grid is not None:
                seq.grid, step = grid, grid.step
            if why:
                notes.append(why)
        onsets, anchors = AL.rhythm(hs, seq.length, m, step, cfg["match"], cfg["feel"], cfg["extra_notes"], rng, guide)
        bar, beat = m.bar, m.beat

        def at(x: Fraction) -> Event:  # (the line's note there, else the last one before, else the first)
            return (next((e for e in line if e.start <= x < e.end), None)
                    or next((e for e in reversed(line) if e.start <= x), None) or line[0])

        events, pushes, used = [], 0, set()
        for i, x in enumerate(onsets):
            src = at(x)
            nb = x - x % beat + beat
            if cfg["push_pitch"] and x % beat and nb - x <= beat / 4 and nb < seq.length:
                ahead = next((e for e in line if e.start == nb), None)
                if ahead is not None and sorted(ahead.pitches) != sorted(src.pitches):
                    src, pushes = ahead, pushes + 1
            used.add(id(src))
            room = (onsets[i + 1] if i + 1 < len(onsets) else seq.length) - x
            L = {"held": room, "short": step, "mixed": step * rng.choice((1, 2, 3))}[cfg["length"]]
            events.append(Event(x, max(step, min(L, room)) if room >= step else room,
                                [copy.deepcopy(n) for n in src.notes], accent=src.accent and x % bar == 0,
                                extras=copy.deepcopy(src.extras)))
        silent = [e for e in seq.events if not (e.notes and not e.muted)]
        seq.events = sorted(events + silent, key=lambda e: (e.start, -len(e.notes)))
        summary = [AL.summary(onsets, anchors, hs) + f" of track {t} ({cfg['match']}, {cfg['feel']})"
                   + (f", {pushes} pushes take the next beat's note" if pushes else ""),
                   f"the line's notes in their order: {len(used)} of {len(line)} heard"]
        return GenResult(seq, summary + notes, "", ctx.key)

    def plan(self, ctx: GenContext) -> dict:
        cfg = self.cfg
        seq = self.line(ctx)
        if not seq.sounding():
            return {"text": "the track has no notes to align"}
        try:
            t, guide = self.guide(ctx)
        except NoGuide as e:
            return {"error": str(e)}
        hs = AL.hits(guide, seq.length, MT.of(seq))
        feel = "with its other hits" if cfg["feel"] == "together" else "in its rests"
        src = "from the line it started from" if cfg["align_from"] == "original" else "from the track as it is"
        return {"text": f"with track {t}'s rhythm ({len(hs)} hits): its {cfg['match']} shared, {cfg['extra_notes']} "
                        f"more a bar {feel}; the pitches in their order, {cfg['length']}; {src}"}
