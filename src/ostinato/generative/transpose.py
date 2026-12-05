"""transpose: the notes of the track up or down by a number of semitones (-12..12): all of them, or those of a part of
the pattern (`part`: the first or the second half, or bars `from_bar`..`to_bar`; a note belongs where it starts).
Rhythm, velocities, levels, ratchets and the device's extras stay. A note that would leave the MIDI range (0..127)
moves by octaves back into it.
"""
from __future__ import annotations

from dataclasses import replace

from fractions import Fraction

from ..music import meter as MT
from ..music import scales as SC
from .base import GenContext, GenResult, Generator, register


def interval_name(n: int) -> str:
    if n == 0:
        return "no change"
    way = "up" if n > 0 else "down"
    n = abs(n)
    return f"{way} an octave" if n == 12 else f"{way} {n} semitone{'s' if n > 1 else ''}"


@register
class Transpose(Generator):
    name = "transpose"
    description = ("Moves the notes of the track up or down by 1 to 12 semitones: all of them, or a part of the pattern "
                   "(a half, some bars); the rhythm stays.")
    kinds = ("melodic", "chords")
    order = 6
    asks = ("semitones", "part", "from_bar", "to_bar")
    PARTS = ("all", "first half", "second half", "bars")

    @classmethod
    def check(cls, cfg: dict, notes: list[str]) -> dict:
        n = int(cfg["semitones"])
        if not -12 <= n <= 12:
            notes.append(f"semitones: {n} is outside -12..12, clamped")
        cfg["semitones"] = max(-12, min(12, n))
        if cfg["part"] not in cls.PARTS:
            notes.append(f"part: {cfg['part']!r} is not one of {', '.join(cls.PARTS)}; using all")
            cfg["part"] = "all"
        cfg["from_bar"] = max(1, int(cfg["from_bar"]))
        cfg["to_bar"] = None if cfg["to_bar"] is None else max(1, int(cfg["to_bar"]))
        return cfg

    def span(self, seq) -> tuple[Fraction, Fraction, str]:
        """The part of the pattern whose notes move: [from, to) in beats, and its name ("" for all of it)."""
        part, L = self.cfg["part"], seq.length
        if part == "first half":
            return Fraction(0), L / 2, "in the first half"
        if part == "second half":
            return L / 2, L, "in the second half"
        if part == "bars":
            bar = MT.of(seq).bar
            bars = max(1, -(-L // bar))
            a = min(self.cfg["from_bar"], bars)
            b = max(a, min(self.cfg["to_bar"] or bars, bars))
            return (a - 1) * bar, min(L, b * bar), (f"in bar {a}" if a == b else f"in bars {a}-{b}") + f" of {bars}"
        return Fraction(0), L, ""

    def chosen(self, seq) -> list:
        a, b, _ = self.span(seq)
        return [e for e in seq.events if a <= e.start < b]

    def plan(self, ctx: GenContext) -> dict:
        n = self.cfg["semitones"]
        if not any(e.notes for e in ctx.seq.events):
            return {"error": "the track has no notes to transpose"}
        _, _, where = self.span(ctx.seq)
        count = sum(len(e.notes) for e in self.chosen(ctx.seq))
        if not count:
            return {"error": f"no notes {where} to transpose"}
        if n == 0:
            return {"error": "semitones 0: nothing would change"}
        return {"text": f"{count} notes {where + ' ' if where else ''}{interval_name(n)}", "fits": True, "lengths": []}

    def apply(self, ctx: GenContext) -> GenResult:
        n, seq = self.cfg["semitones"], ctx.seq
        events = self.chosen(seq)
        _, _, where = self.span(seq)
        pitches = [x.pitch for e in events for x in e.notes]
        if not pitches or n == 0:
            return GenResult(seq, [f"no notes {where} to transpose".replace("  ", " ") if not pitches
                                   else "semitones 0: nothing changed"])
        folded = 0
        for e in events:
            new = []
            for x in e.notes:
                p = x.pitch + n
                while p > 127:
                    p, folded = p - 12, folded + 1
                while p < 0:
                    p, folded = p + 12, folded + 1
                new.append(replace(x, pitch=p))
            e.notes = new
        nm = SC.namer(ctx.key)
        out = [p for e in events for p in (x.pitch for x in e.notes)]
        summary = [f"{len(out)} notes {where + ' ' if where else ''}{interval_name(n)}: range {nm(min(pitches))}-{nm(max(pitches))} -> "
                   f"{nm(min(out))}-{nm(max(out))}"]
        if folded:
            summary.append(f"{folded} beyond the MIDI range moved back by octaves")
        if ctx.key is not None and ctx.key.scale != "chromatic" and n % 12:
            summary.append(f"the track's key ({SC.display_name(60 + ctx.key.root, ctx.key).rstrip('-0123456789')} "
                           f"{ctx.key.scale}) stays: the notes may now be outside it")
        return GenResult(seq, summary)
