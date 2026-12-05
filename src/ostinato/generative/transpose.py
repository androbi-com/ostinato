"""transpose: every note of the track up or down by a number of semitones (-12..12). Rhythm, velocities, levels,
ratchets and the device's extras stay. A note that would leave the MIDI range (0..127) moves by octaves back into it.
"""
from __future__ import annotations

from dataclasses import replace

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
    description = "Moves every note of the track up or down by 1 to 12 semitones; the rhythm stays."
    kinds = ("melodic", "chords")
    order = 6
    asks = ("semitones",)

    @classmethod
    def check(cls, cfg: dict, notes: list[str]) -> dict:
        n = int(cfg["semitones"])
        if not -12 <= n <= 12:
            notes.append(f"semitones: {n} is outside -12..12, clamped")
        cfg["semitones"] = max(-12, min(12, n))
        return cfg

    def plan(self, ctx: GenContext) -> dict:
        n = self.cfg["semitones"]
        count = sum(len(e.notes) for e in ctx.seq.events)
        if not count:
            return {"error": "the track has no notes to transpose"}
        if n == 0:
            return {"error": "semitones 0: nothing would change"}
        return {"text": f"{count} notes {interval_name(n)}", "fits": True, "lengths": []}

    def apply(self, ctx: GenContext) -> GenResult:
        n, seq = self.cfg["semitones"], ctx.seq
        pitches = [x.pitch for e in seq.events for x in e.notes]
        if not pitches or n == 0:
            return GenResult(seq, ["nothing to transpose" if not pitches else "semitones 0: nothing changed"])
        folded = 0
        for e in seq.events:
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
        out = [p for e in seq.events for p in (x.pitch for x in e.notes)]
        summary = [f"{len(out)} notes {interval_name(n)}: range {nm(min(pitches))}-{nm(max(pitches))} -> "
                   f"{nm(min(out))}-{nm(max(out))}"]
        if folded:
            summary.append(f"{folded} beyond the MIDI range moved back by octaves")
        if ctx.key is not None and ctx.key.scale != "chromatic" and n % 12:
            summary.append(f"the track's key ({SC.display_name(60 + ctx.key.root, ctx.key).rstrip('-0123456789')} "
                           f"{ctx.key.scale}) stays: the notes may now be outside it")
        return GenResult(seq, summary)
