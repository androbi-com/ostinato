"""melodic_swapper: a variation of a melodic line: some notes change, the rhythm stays.

Per run:
1. the melody to vary: with `vary_from` "original" the track as it was before the first of this series of runs
   (GenContext.origin), else as it is;
2. how many notes change: a Gaussian draw around `changes.mean` (times 1 + intensity_gain x (intensity - 1)), width
   `variance` (its standard deviation), cut off below `changes.min` (drawn from the part above it), rounded; at most
   `changes.max_fraction` of the notes (at least 1) and the notes that may change;
3. which: drawn one after the other without replacement, each sounding event (not muted) weighted by its place in its
   group (`positions`: start / middle / end of the pattern, of its bar or of its phrase) times where it starts
   (`metric`: downbeat / beat / offbeat), and with `clustering` towards the ones already drawn;
4. the new notes: one constrained Markov chain (music/markov.py) over the whole line, read from a note that stays
   round the loop back to it. A note that stays is fixed (phi: its pitch only); a note that changes may be any pitch
   of the range but its old one, weighted by how it fits there (`weights`: a tone of the chord at that place, a scale
   tone on or between beats) and how near the old one it is (`closeness`). The transitions weigh each interval by the
   `style` mixed with the melody's own intervals (`self_similarity`), the original's direction (`keep_contour`),
   `max_leap`, and a note outside the key by whether it is a chromatic approach to the next note (`approach`). The
   chain is sampled exactly (backward weights): each new note leads from the note before it and into the one after.
   Nothing fits: max_leap and keep_contour are loosened, then the notes that still cannot change are kept.
The chords: those of another track (`harmony`), or the key's tonic triad. Chord events: the top note changes (and with
"parallel" the others move by as many scale steps), or they are skipped. Start, length, accent, slide, velocities,
levels and ratchets stay; so do the device's extras.
"""
from __future__ import annotations

import math
from fractions import Fraction

from ..model import Event, Sequence
from ..music import harmony as HM
from ..music import markov as MK
from ..music import meter as MT
from ..music import scales as SC
from .base import GenContext, GenResult, Generator, register, resolve_scale
from .chord_melody import FUNCTION, STYLES, interval_weight, scale_step, steps_between
from .variation import PER, Variation, check_counting, unit

CHOICES = {"vary_from": ("original", "current"), "style": tuple(STYLES), "chords": ("top", "parallel", "skip"),
           "fallback_scale": ("pattern", "chromatic")}
TARGETS = ("root", "third", "fifth")


@register
class MelodicSwapper(Variation, Generator):
    name = "melodic_swapper"
    description = ("A variation of the line: a few notes change (drawn by their place), the rhythm stays; the new "
                   "notes come from a Markov chain that fits them between the notes that stay, to the chords and "
                   "the key, near the old ones.")
    kinds = ("melodic", "chords")
    order = 5
    asks = ("variance", "closeness", "vary_from", "harmony")

    @classmethod
    def check(cls, cfg: dict, notes: list[str]) -> dict:
        for k, choices in CHOICES.items():
            if cfg[k] not in choices:
                notes.append(f"{k}: {cfg[k]!r} is not one of {', '.join(choices)}; using {choices[0]}")
                cfg[k] = choices[0]
        for k, extra in (("scale_source", ("own", "auto")), ("harmony", ("auto", "none"))):
            v = cfg[k]
            if not (v in extra or (isinstance(v, int) and not isinstance(v, bool) and v >= 1)):
                notes.append(f"{k}: {v!r} is not {' / '.join(extra)} / a track number, using auto")
                cfg[k] = "auto"
        check_counting(cfg, notes)
        for k in cfg["weights"]:
            cfg["weights"][k] = max(0.0, float(cfg["weights"][k]))
        for k in ("closeness", "keep_contour", "self_similarity"):
            unit(cfg, k)
        ap = cfg["approach"]
        ap["weight"] = max(0.0, float(ap["weight"]))
        for k in ("below", "above"):
            ap[k] = max(0.0, float(ap[k]))
        bad = [t for t in ap["targets"] if t not in TARGETS]
        if bad:
            notes.append(f"approach.targets: {bad} unknown (root, third, fifth), ignored")
            ap["targets"] = [t for t in ap["targets"] if t in TARGETS]
        cfg["max_leap"] = max(1, min(24, int(cfg["max_leap"])))
        for k in ("below", "above"):
            cfg["range"][k] = max(0, min(24, int(cfg["range"][k])))
        return cfg

    # ---------------------------------------------------------- the parts of a run
    def base(self, ctx: GenContext) -> tuple[Sequence, str]:
        """-> (the sequence to vary, a note on it): the original of the series when asked and it still has the
        track's rhythm, else the track as it is."""
        seq = ctx.seq
        if self.cfg["vary_from"] != "original" or ctx.origin is None or ctx.origin.events == seq.events:
            return seq, ""
        shape = lambda s: (s.length, [(e.start, e.length, e.muted, len(e.notes)) for e in s.events])  # noqa: E731
        if shape(ctx.origin) != shape(seq):
            return seq, "the original's rhythm is not the track's any more: varied as it is"
        out = ctx.origin.copy()
        out.grid, out.meter = seq.grid, seq.meter
        return out, "varied from the original"

    def skips(self, e: Event) -> bool:
        return self.cfg["chords"] == "skip" and len(e.notes) > 1

    def harmony(self, ctx: GenContext, seq: Sequence, key, line: list[Event]) -> tuple[list[HM.Chord | None], str]:
        """The chord at each event's start (None: none known; then the tonic triad, if the key has one)."""
        h = self.cfg["harmony"]
        step = seq.grid.step if seq.grid else Fraction(1, 4)
        steps = seq.grid.steps if seq.grid else max(1, round(seq.length / step))
        found, where = None, ""
        if h != "none":
            numbers = [h] if isinstance(h, int) else sorted(ctx.tracks)
            for t in numbers:
                other = ctx.tracks.get(t)
                if other is None or other.kind == "drums":
                    continue
                ch = HM.chords_by_step(other, step, steps)
                if any(ch):
                    found, where = ch, f"the chords of track {t}"
                    break
        if found is not None:
            return [found[min(steps - 1, int(e.start / step))] for e in line], where
        rel = [i for i in range(12) if (SC.key_mask(key) >> i) & 1]
        third = next((x for x in (4, 3) if x in rel), None)
        fifth = next((x for x in (7, 6, 8) if x in rel), None)
        pcs = {(key.root + x) % 12 for x in (0, third, fifth) if x is not None}
        why = "no chords on " + (f"track {h}" if isinstance(h, int) else "another track") if h != "none" else ""
        if len(pcs) < 2:
            return [None] * len(line), why
        tonic = HM.name_chord(pcs, key.root % 12)
        return [tonic] * len(line), "the tonic triad" + (f" ({why})" if why else "")

    def chain(self, seq: Sequence, key, line: list[Event], orig: list[int], changed: set[int],
              chords: list[HM.Chord | None], loose: bool = False) -> tuple[MK.ConstrainedChain, list[int], list[int]]:
        """-> (the chain, its states: MIDI notes, its positions: indices into the line). Read from a note that stays
        round the loop back to it (the pattern loops); every note changes: from the first to the last."""
        cfg, w, ap = self.cfg, self.cfg["weights"], self.cfg["approach"]
        n = len(line)
        kept = [i for i in range(n) if i not in changed]
        order = [(kept[0] + j) % n for j in range(n)] + [kept[0]] if kept else list(range(n))
        lo = max(0, min(orig) - cfg["range"]["below"])
        hi = min(127, max(orig) + cfg["range"]["above"])
        states = list(range(lo, hi + 1))
        mask = SC.key_mask(key)
        in_key = lambda p: (mask >> ((p - key.root) % 12)) & 1  # noqa: E731
        inside = lambda p, c: in_key(p) or (c is not None and p % 12 in c.pcs)  # noqa: E731
        m = MT.of(seq)
        sigma = 1.0 + 11.0 * (1.0 - cfg["closeness"])
        phi = []
        for j, i in enumerate(order):
            if i not in changed:
                phi.append([1.0 if p == orig[i] else 0.0 for p in states])
                continue
            c, strong = chords[i], line[i].start % m.beat == 0
            others = {x.pitch for x in line[i].notes} - {orig[i]}
            row = []
            for p in states:
                if p == orig[i] or p in others:
                    row.append(0.0)
                    continue
                if c is not None and p % 12 in c.pcs:
                    v = w["chord_tone"]
                elif in_key(p):
                    v = w["scale_tone_on_beat"] if strong else w["scale_tone"]
                else:
                    v = 1.0 if j < len(order) - 1 else w["outside"]  # (judged by where it goes: the transitions)
                row.append(v * math.exp(-0.5 * ((p - orig[i]) / sigma) ** 2))
            phi.append(row)

        # the intervals: the style's, mixed with the melody's own (both ways, round the loop)
        own = [0.0] * 25
        for i in range(n if n > 1 else 0):
            d = abs(orig[(i + 1) % n] - orig[i])
            if d <= 24:
                own[d] += 1
        top = max(own) or 1.0
        s = cfg["self_similarity"]
        iv = [(1 - s) * interval_weight(cfg["style"], d) + s * (own[d] + 0.1) / (top + 0.1) * (d <= 12 or own[d] > 0)
              for d in range(25)]
        leap = 24 if loose else cfg["max_leap"]
        contour = 0.0 if loose else cfg["keep_contour"]
        targets_of = {}
        for i in set(order):
            c = chords[i]
            targets_of[i] = {pc for pc in (c.pcs if c is not None and c.root is not None else ())
                             if FUNCTION[(pc - c.root) % 12] in ap["targets"]}
        ones = [[1.0] * len(states) for _ in states]
        cache: dict[tuple[int, int], list[list[float]]] = {}

        def into(j: int):
            a_i, b_i = order[j - 1], order[j]
            if a_i not in changed and b_i not in changed:
                return ones
            if (a_i, b_i) in cache:
                return cache[(a_i, b_i)]
            want = orig[b_i] - orig[a_i]
            ca, tb = chords[a_i], targets_of[b_i]
            rows = []
            for a in states:
                out_a = not inside(a, ca)
                row = []
                for b in states:
                    d = b - a
                    if abs(d) > leap:
                        row.append(0.0)
                        continue
                    v = iv[abs(d)]
                    if (d > 0) - (d < 0) != (want > 0) - (want < 0):
                        v *= 1 - contour
                    if out_a:
                        v *= ap["weight"] * (ap["below"] if d > 0 else ap["above"]) \
                            if abs(d) == 1 and b % 12 in tb else w["outside"]
                    row.append(v)
                rows.append(row)
            cache[(a_i, b_i)] = rows
            return rows

        return MK.ConstrainedChain([1.0] * len(states), into, phi), states, order

    def plan(self, ctx: GenContext) -> dict:
        """What a run would do: how many notes, of which, from what, over which chords."""
        key, _ = resolve_scale(ctx, self.cfg["scale_source"], self.cfg["fallback_scale"])
        seq, note = self.base(ctx)
        line = seq.sounding()
        if not line:
            return {"text": "the track has no notes to vary"}
        available = sum(1 for x in self.position_weights(seq, line) if x > 0)
        if not available:
            return {"text": "no note may change (positions, metric, chords)"}
        cap, mean = self.cap(len(line), available), self.mean_count(len(line), available)
        _, harmony = self.harmony(ctx, seq, key, line)
        src = ("the original of this series" if note == "varied from the original" else "the track as it is")             if self.cfg["vary_from"] == "original" else "the track as it is"
        return {"text": f"about {mean:g} of {len(line)} notes change (at most {cap}; {available} may), in "
                        f"{src}, fitting {harmony or 'the key'}"}

    def _why(self, p: int, i: int, nxt: int | None, key, chords, nm) -> str:
        c = chords[i]
        if c is not None and p % 12 in c.pcs:
            return f"a tone of {c.name(key)}"
        if SC.in_scale(key, p):
            return "in the scale"
        if nxt is not None and abs(nxt - p) == 1:
            return f"approach from {'below' if nxt > p else 'above'} to {nm(nxt)}"
        return "outside the key"

    def apply(self, ctx: GenContext) -> GenResult:
        cfg, rng = self.cfg, ctx.rng
        key, scale_note = resolve_scale(ctx, cfg["scale_source"], cfg["fallback_scale"])
        nm = SC.namer(key)
        seq, base_note = self.base(ctx)
        line = seq.sounding()  # (the same Event objects as in seq.events: changing them changes seq)
        if not line:
            return GenResult(seq, ["no notes to change"], scale_note, key)
        weights = self.position_weights(seq, line)
        available = sum(1 for x in weights if x > 0)
        if not available:
            return GenResult(seq, ["no note may change (positions, metric, chords)"], scale_note, key)
        chosen = set(self.choose(ctx, weights, self.count(ctx, len(line), available)))
        top = lambda e: max(e.notes, key=lambda x: x.pitch)  # noqa: E731 (the melodic line: the top note of each event)
        orig = [top(e).pitch for e in line]
        chords, harmony_note = self.harmony(ctx, seq, key, line)
        notes = [x for x in (base_note,) if x]
        notes += [f"over {harmony_note}"] if harmony_note.startswith("the chords") else []

        new, loose = None, False
        while chosen:
            mc, states, order = self.chain(seq, key, line, orig, chosen, chords, loose)
            try:
                path = mc.sample(rng)
            except MK.Unsatisfiable as e:
                if not loose:
                    loose = True
                    continue
                i = order[min(e.position, len(order) - 1)]
                drop = min(chosen, key=lambda c: (min(abs(c - i), len(line) - abs(c - i)), c))
                chosen.discard(drop)
                notes.append(f"beat {float(line[drop].start) + 1:g} kept: no other note fits there")
                continue
            new = {order[j]: states[s] for j, s in enumerate(path)}
            break
        if loose and new:
            notes.append("max_leap / keep_contour loosened: nothing fitted otherwise")

        scale = [p for p in range(128) if SC.in_scale(key, p)]
        summary = []
        for i in sorted(chosen):
            e, note = line[i], top(line[i])
            old, p = note.pitch, new[i]
            if cfg["chords"] == "parallel" and len(e.notes) > 1:
                d = steps_between(scale, old, p)
                for x in e.notes:
                    if x is not note:
                        q = scale_step(scale, x.pitch, d) if d is not None and SC.in_scale(key, x.pitch) \
                            else x.pitch + (p - old)
                        x.pitch = max(0, min(127, q))
            note.pitch = p
            nxt = new.get((i + 1) % len(line), orig[(i + 1) % len(line)]) if len(line) > 1 else None
            summary.append(f"beat {float(e.start) + 1:g}: {nm(old)} -> {nm(p)} "
                           f"({self._why(p, i, nxt, key, chords, nm)})")
        out = summary or ["nothing changed this time"]
        return GenResult(seq, out + notes, scale_note, key)
