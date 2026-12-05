"""rhythmic_swapper: a variation of a line's rhythm: the pitches stay, in their order, and a few notes move, change
length, split into repeats or merge.

Per run:
1. the line to vary: with `vary_from` "original" the track as it was before the first of this series of runs
   (GenContext.origin), else as it is. Another algorithm starts a new series, so melodic_swapper and this one chain:
   each varies the other's last result;
2. how many places and which: as melodic_swapper (variation.py): a Gaussian count (`changes`, `variance`), places
   weighted by `positions` and `metric`, `clustering`;
3. at each place one operation, drawn by weight (`style` preset times `operations`, `density` tilting split against
   merge / absorb) among those that fit there:
   - shift: the note moves by 1..max_shift grid steps, its length kept (the note before follows if it was joined);
   - trade: the border with the next note moves: one gets longer, the other shorter (dotted figures);
   - syncopate: a note on a beat starts earlier (`push`: an eighth or a sixteenth, or less where there is no room),
     held over it, or short (a sixteenth push: the rest of the note a rest);
   - gap / fill: the note is shortened and leaves a rest, or a rest after it is filled;
   - split: the note becomes 2 or 3 repeats of its pitch, even or dotted;
   - merge: the note and the next one, of the same pitch, become one;
   - absorb (with `absorb`, or `density` "sparser"): a short note goes, the note before it holds on (its pitch is lost).
   `density` "sparser" also shortens notes more (long rests after them) and never fills a rest.
How many places: `amount` "a few" as `changes` says, "about half" or "most" of the notes.
   With `keep_count` the count of notes stays: no split, merge or absorb.
The rules: `anchor` notes (on the bar's first beat, or on every beat) keep their start; no note gets shorter than
`min_length` grid steps; notes never overlap; the pattern's length stays; with `keep_phrase_ends` a note before a rest
of a beat or more keeps its end. A chord moves as one. Muted events stay where they are. Velocities, levels, accents,
ratchets and the device's extras go with the notes (a split's accent and slide: on its first part).
"""
from __future__ import annotations

import copy
import math
from fractions import Fraction

from ..model import Event, Sequence
from ..music import meter as MT
from ..music import scales as SC
from .base import GenContext, GenResult, Generator, register, weighted_choice
from .variation import Variation, check_counting

OPS = ("shift", "trade", "syncopate", "gap", "split", "merge", "absorb")
COUNTING = ("split", "merge", "absorb")  # (they change how many notes there are)
STYLES = {
    "subtle": {"shift": 1.0, "trade": 1.0, "syncopate": 0.3, "gap": 0.5, "split": 0.3, "merge": 0.3, "absorb": 0.3},
    "syncopated": {"shift": 0.8, "trade": 0.4, "syncopate": 3.0, "gap": 0.3, "split": 0.3, "merge": 0.3,
                   "absorb": 0.2},
    "dotted": {"shift": 0.3, "trade": 3.0, "syncopate": 0.3, "gap": 0.3, "split": 1.0, "merge": 0.3, "absorb": 0.2},
    "breathe": {"shift": 0.3, "trade": 0.5, "syncopate": 0.2, "gap": 3.0, "split": 0.2, "merge": 1.5, "absorb": 1.0},
    "ornamental": {"shift": 0.3, "trade": 0.5, "syncopate": 0.3, "gap": 0.3, "split": 3.0, "merge": 0.2,
                   "absorb": 0.1},
}
DENSITY = {"as it is": {}, "sparser": {"split": 0.25, "merge": 3.0, "absorb": 3.0, "gap": 3.0},
           "busier": {"split": 3.0, "merge": 0.25, "absorb": 0.25}}
PUSHES = ("1/8 held", "1/16 held", "1/16 short", "mixed")
# how many places per run: "a few" as `changes` says; else a share of the notes (the mean) and the most there may be
AMOUNTS = {"a few": None, "about half": (0.5, 0.7), "most": (0.8, 1.0)}
CHOICES = {"vary_from": ("original", "current"), "style": tuple(STYLES), "density": tuple(DENSITY),
           "anchor": ("downbeat", "beat", "none"), "push": PUSHES, "amount": tuple(AMOUNTS)}


def length_name(beats: Fraction) -> str:
    """A length as a note value: 1/16, dotted 1/8, 1/4, 3/16 ..."""
    w = Fraction(beats) / 4
    if w.numerator == 1:
        return f"1/{w.denominator}"
    if w.numerator == 3 and w.denominator % 2 == 0:
        return f"dotted 1/{w.denominator // 2}"
    return f"{w.numerator}/{w.denominator}"


@register
class RhythmicSwapper(Variation, Generator):
    name = "rhythmic_swapper"
    description = ("A variation of the rhythm: the pitches stay in their order; a few notes move, trade length with "
                   "the next, are syncopated, leave a rest, split into repeats or merge.")
    kinds = ("melodic", "chords")
    order = 5
    asks = ("amount", "variance", "style", "push", "density", "anchor", "vary_from")

    @classmethod
    def check(cls, cfg: dict, notes: list[str]) -> dict:
        for k, choices in CHOICES.items():
            if cfg[k] not in choices:
                notes.append(f"{k}: {cfg[k]!r} is not one of {', '.join(choices)}; using {choices[0]}")
                cfg[k] = choices[0]
        check_counting(cfg, notes)
        ops = cfg["operations"]
        for k in OPS:
            ops[k] = max(0.0, float(ops.get(k, 1.0)))
        cfg["max_shift"] = max(1, min(16, int(cfg["max_shift"])))
        cfg["min_length"] = max(1, min(16, int(cfg["min_length"])))
        for k in ("keep_count", "absorb", "keep_phrase_ends"):
            cfg[k] = bool(cfg[k])
        return cfg

    # ---------------------------------------------------------- how many places (amount over `changes`)
    def changes(self, n: int) -> dict:
        a = AMOUNTS[self.cfg["amount"]]
        ch = self.cfg["changes"]
        return ch if a is None else {"mean": a[0] * n, "min": ch["min"], "max_fraction": a[1]}

    def cap(self, n: int, available: int) -> int:
        return min(max(1, math.floor(self.changes(n)["max_fraction"] * n + 1e-9)), available)

    def mean_count(self, n: int, available: int) -> float:
        ch = self.changes(n)
        return min(self.cap(n, available), round(self.expected(ch["mean"], self.cfg["variance"], ch["min"]), 1))

    def count(self, ctx: GenContext, n: int, available: int) -> int:
        ch = self.changes(n)
        mean = ch["mean"] * (1 + self.cfg["intensity_gain"] * (max(1, ctx.intensity) - 1))
        k = max(ch["min"], round(self.cut_gauss(mean, self.cfg["variance"], ch["min"], ctx.rng.random())))
        return min(k, self.cap(n, available))

    # ---------------------------------------------------------- the parts of a run
    def base(self, ctx: GenContext) -> tuple[Sequence, str]:
        seq = ctx.seq
        if self.cfg["vary_from"] != "original" or ctx.origin is None or ctx.origin.events == seq.events:
            return seq, ""
        if ctx.origin.length != seq.length:
            return seq, "the original's length is not the track's any more: varied as it is"
        out = ctx.origin.copy()
        out.grid, out.meter = seq.grid, seq.meter
        return out, "varied from the original"

    def weights(self) -> dict[str, float]:
        cfg = self.cfg
        tilt = DENSITY[cfg["density"]]
        w = {k: STYLES[cfg["style"]][k] * cfg["operations"][k] * tilt.get(k, 1.0) for k in OPS}
        if cfg["keep_count"]:
            for k in COUNTING:
                w[k] = 0.0
        if not cfg["absorb"] and cfg["density"] != "sparser":  # (sparser: notes may be left out)
            w["absorb"] = 0.0
        return w

    def apply(self, ctx: GenContext) -> GenResult:
        cfg, rng = self.cfg, ctx.rng
        seq, base_note = self.base(ctx)
        notes = [x for x in (base_note,) if x]
        line = seq.sounding()
        if not line:
            return GenResult(seq, ["no notes to vary"], "", ctx.key)
        r = _Rhythm(seq, cfg)
        places = self.position_weights(seq, line)
        available = sum(1 for x in places if x > 0)
        if not available:
            return GenResult(seq, ["no note may change (positions, metric)"], "", ctx.key)
        # every place that may vary, in the order drawn: the first `count` where an operation fits are varied
        drawn = [line[i] for i in self.choose(ctx, places, available)]
        k = self.count(ctx, len(line), available)
        weights = self.weights()
        nm = SC.namer(ctx.key)
        done_at: list[tuple[Fraction, str]] = []
        for e in drawn:
            if len(done_at) >= k:
                break
            at = next((j for j, x in enumerate(r.line) if x is e), None)
            if at is None:
                continue  # (merged into another meanwhile)
            start, name = e.start, nm(max(e.pitches))
            ops = [o for o in OPS if weights[o] > 0]
            done = None
            while ops and done is None:
                op = weighted_choice(rng, ops, [weights[o] for o in ops])
                ops.remove(op)
                done = getattr(r, op)(at, rng)
            if done:
                done_at.append((start, f"beat {float(start) + 1:g}: {name} {done}"))
        r.write_back()
        out = [t for _, t in sorted(done_at)] or ["nothing changed this time: no operation fits (operations, anchor)"]
        return GenResult(seq, out + notes, "", ctx.key)

    def plan(self, ctx: GenContext) -> dict:
        seq, note = self.base(ctx)
        line = seq.sounding()
        if not line:
            return {"text": "the track has no notes to vary"}
        available = sum(1 for x in self.position_weights(seq, line) if x > 0)
        if not available:
            return {"text": "no note may change (positions, metric)"}
        cap, mean = self.cap(len(line), available), self.mean_count(len(line), available)
        cfg = self.cfg
        src = ("the original of this series" if note == "varied from the original" else "the track as it is") \
            if cfg["vary_from"] == "original" else "the track as it is"
        anchor = {"downbeat": "the bars' first beats stay", "beat": "notes on the beats stay",
                  "none": "any note may move"}[cfg["anchor"]]
        count = "the count of notes stays" if cfg["keep_count"] else (
            "notes may split or merge" + ("" if cfg["density"] == "as it is" else f", {cfg['density']}"))
        push = f" ({cfg['push']} pushes)" if cfg["style"] == "syncopated" else ""
        return {"text": f"about {mean:g} of {len(line)} notes vary (at most {cap}), {cfg['style']}{push}; {anchor}; "
                        f"{count}; in {src}"}


class _Rhythm:
    """The sounding events in time order, edited in place (muted events stay where they are)."""

    def __init__(self, seq: Sequence, cfg: dict):
        self.seq, self.cfg = seq, cfg
        self.line = seq.sounding()
        self.q = seq.grid.step if seq.grid else Fraction(1, 4)
        self.min = self.q * cfg["min_length"]
        m = MT.of(seq)
        self.bar, self.beat = m.bar, m.beat

    def write_back(self) -> None:
        silent = [e for e in self.seq.events if not (e.notes and not e.muted)]
        self.seq.events = sorted(self.line + silent, key=lambda e: (e.start, -len(e.notes)))

    # ---- where a note may go
    def anchored(self, e: Event) -> bool:
        a = self.cfg["anchor"]
        return (a == "downbeat" and e.start % self.bar == 0) or (a == "beat" and e.start % self.beat == 0)

    def limit(self, i: int) -> Fraction:
        """Where the room after note i ends: the next note's start, or the pattern's end."""
        return self.line[i + 1].start if i + 1 < len(self.line) else self.seq.length

    def end_fixed(self, i: int) -> bool:
        """With keep_phrase_ends: a note before a rest of a beat or more (or the last) keeps its end."""
        return self.cfg["keep_phrase_ends"] and self.limit(i) - self.line[i].end >= self.beat

    def _steps(self, rng) -> list[int]:
        return sorted(range(1, self.cfg["max_shift"] + 1), key=lambda k: k + rng.random())  # (nearer first, mostly)

    # ---- the operations: each -> what it did (text), or None when it does not fit
    def shift(self, i: int, rng) -> str | None:
        e = self.line[i]
        if self.anchored(e) or self.end_fixed(i):
            return None
        prev = self.line[i - 1] if i else None
        for k in self._steps(rng):
            for d in ((-k, k) if rng.random() < 0.5 else (k, -k)):
                s = e.start + d * self.q
                if s < 0 or s + e.length > self.limit(i) or (prev is not None and s - prev.start < self.min):
                    continue
                if prev is not None and (prev.end > s or prev.end == e.start):  # (overlapped, or joined: follows)
                    prev.length = s - prev.start
                e.start = s
                return f"{'earlier' if d < 0 else 'later'} by {length_name(abs(d) * self.q)}"
        return None

    def trade(self, i: int, rng) -> str | None:
        if i + 1 >= len(self.line):
            return None
        e, n = self.line[i], self.line[i + 1]
        if self.anchored(n):
            return None
        if e.end != n.start:
            return None  # (only notes that join: the border between them moves)
        for k in self._steps(rng):
            for d in ((-k, k) if rng.random() < 0.5 else (k, -k)):
                b = n.start + d * self.q
                if b - e.start < self.min or n.end - b < self.min:
                    continue
                e.length, n.length, n.start = b - e.start, n.end - b, b
                return f"trades length with the next: {length_name(e.length)} + {length_name(n.length)}"
        return None

    def syncopate(self, i: int, rng) -> str | None:
        """A note on a beat starts earlier (`push`: an eighth or a sixteenth, else as much as there is room for: whole
        grid steps), held over the beat, or short (a sixteenth, the rest of its length a rest)."""
        e = self.line[i]
        if self.anchored(e) or e.start % self.beat != 0:
            return None
        push = self.cfg["push"]
        if push == "mixed":
            push = rng.choice(PUSHES[:3])
        by = Fraction(1, 2) if push.startswith("1/8") else Fraction(1, 4)
        short = push.endswith("short")
        prev = self.line[i - 1] if i else None
        k = int(by / self.q)
        while k >= 1:
            s = e.start - k * self.q
            if s >= 0 and (prev is None or s - prev.start >= self.min):
                break
            k -= 1
        if k < 1:
            return None
        if prev is not None and prev.end > s:
            prev.length = s - prev.start
        if short:
            e.length = max(self.min, min(k * self.q, e.end - s))
            e.start = s
            return f"pushed a {length_name(k * self.q)} early, short ({length_name(e.length)})"
        e.length += e.start - s
        e.start = s
        return f"anticipated by {length_name(k * self.q)}, held over the beat"

    def gap(self, i: int, rng) -> str | None:
        e = self.line[i]
        if self.end_fixed(i):
            return None
        room = self.limit(i) - e.end
        sparser = self.cfg["density"] == "sparser"
        if room >= self.q and not sparser and rng.random() < 0.5:  # (a rest after it: fill it)
            e.length += room
            return f"held on to the next note (+{length_name(room)})"
        cut = [k for k in range(1, int(e.length / self.q)) if e.length - k * self.q >= self.min]
        if not cut:
            if room >= self.q and not sparser:
                e.length += room
                return f"held on to the next note (+{length_name(room)})"
            return None
        k = (max if sparser else min)(cut, key=lambda x: x + rng.random() * 2)  # (sparser: short notes, long rests)
        e.length -= k * self.q
        return f"shortened: a {length_name(k * self.q)} rest after it"

    def split(self, i: int, rng) -> str | None:
        e = self.line[i]
        L = e.length
        shapes = []
        for parts in ((Fraction(1, 2), Fraction(1, 2)), (Fraction(3, 4), Fraction(1, 4)),
                      (Fraction(1, 4), Fraction(3, 4)), (Fraction(1, 2), Fraction(1, 4), Fraction(1, 4))):
            ls = [L * p for p in parts]
            if all(x >= self.min and x % self.q == 0 for x in ls):
                shapes.append(ls)
        if not shapes:
            return None
        style = self.cfg["style"]
        pref = [2.0 if (style == "dotted" and len(s) == 2 and s[0] != s[1])
                or (style == "ornamental" and len(s) == 3) or (style not in ("dotted", "ornamental") and len(s) == 2
                                                               and s[0] == s[1]) else 1.0 for s in shapes]
        ls = weighted_choice(rng, shapes, pref)
        out, t = [], e.start
        for j, x in enumerate(ls):
            p = copy.deepcopy(e)
            p.start, p.length = t, x
            if j:
                p.accent = p.slide = False
            out.append(p)
            t += x
        self.line[i:i + 1] = out
        return f"split into {len(ls)} repeats ({' + '.join(length_name(x) for x in ls)})"

    def merge(self, i: int, rng) -> str | None:
        """With the next note of the same pitch(es), else with the one before."""
        line = self.line
        for a, b in ((i, i + 1), (i - 1, i)) if rng.random() < 0.5 else ((i - 1, i), (i, i + 1)):
            if a < 0 or b >= len(line):
                continue
            e, n = line[a], line[b]
            if sorted(e.pitches) != sorted(n.pitches) or self.anchored(n):
                continue
            e.length = n.end - e.start
            del line[b]
            return f"merged with the {'next' if a == i else 'note before'}: {length_name(e.length)}"
        return None

    def absorb(self, i: int, rng) -> str | None:
        e = self.line[i]
        if not i or self.anchored(e) or e.length > self.beat:
            return None
        prev = self.line[i - 1]
        if prev.end != e.start:
            return None
        prev.length = e.end - prev.start
        del self.line[i]
        return "left out: the note before holds on"
