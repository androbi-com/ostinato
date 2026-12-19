"""Initialize a drum track with a preset beat: four on the floor (the bass drum on every beat of the track's time
signature), straight 8ths, disco, funk, bossa nova, samba, salsa... or one of the user's own (a track's beat saved as
a preset). The pattern keeps its length and grid; the beat repeats to fill it.

A preset is a line of text, a lane per drum sound: "kick x...x...x...x... | snare ....x.......x... | hat x.x.x.x.x.x.x.x."
(| or ; or a new line between lanes). In a lane: x a hit, X an accented one, o a ghost note, . or - nothing; each
character a step, a sixteenth unless the text starts with another step length ("1/8T: ..."). A lane "beats" instead
of steps hits on every beat of the track's time signature ("kick beats": four on the floor in 4/4, two dotted quarters
in 6/8). A sound is a name (kick, snare, hat, open hat, rim, clap, ride, cowbell, conga, claves...) or a GM note.
"""
from __future__ import annotations

import re
from fractions import Fraction

from ..model import Event, Meter, Note, Sequence
from ..music import drums as D
from ..music import meter as MT
from ..music.notes_io import NotesError, parse_drum
from .base import GenContext, GenResult, Generator, register, table_choice

KICK = 36  # General MIDI's bass drum
ACCENT, GHOST = 120, 50  # the velocities of X and o (x: the device's own)
STEP = Fraction(1, 4)  # a preset's step when it does not say (a sixteenth)
_STEP_RE = re.compile(r"^\s*1/(\d+)(T?)\s*:\s*", re.I)
_HITS = set("xXo.-")


def pulse(m: Meter) -> Fraction:
    """The beats the kick falls on: quarters, in 6/8 and the like dotted quarters; a 3/8 bar is one beat."""
    if m.compound:
        return m.beat
    return m.bar if m.bar < 2 else Fraction(1)


def step_beats(name: str) -> Fraction:
    """ "1/16" -> 1/4 beat, "1/8T" -> 1/3."""
    m = re.fullmatch(r"\s*1/(\d+)(T?)\s*", name, re.I)
    if not m or int(m.group(1)) == 0:
        raise ValueError(f"not a step length: {name!r} (e.g. 1/16, 1/8, 1/8T)")
    b = Fraction(4, int(m.group(1)))
    return b * Fraction(2, 3) if m.group(2) else b


def step_name(beats: Fraction) -> str:
    for n in (1, 2, 4, 8, 16, 32, 64):
        if Fraction(4, n) == beats:
            return f"1/{n}"
        if Fraction(4, n) * Fraction(2, 3) == beats:
            return f"1/{n}T"
    raise ValueError(f"a step of {beats} beats has no name")


def parse(text: str) -> tuple[Fraction, list[tuple[int, str]]]:
    """A preset -> (its step in beats, [(the GM note, its hits: a string of x X o . or "beats")]). ValueError: not one."""
    step = STEP
    m = _STEP_RE.match(text)
    if m:
        step = step_beats(f"1/{m.group(1)}{m.group(2)}")
        text = text[m.end():]
    lanes = []
    for part in re.split(r"[|;\n]", text):
        words = part.split()
        if not words:
            continue
        if words[-1].lower() == "beats":
            hits, name = "beats", words[:-1]
        else:
            k = len(words)
            while k > 0 and set(words[k - 1]) <= _HITS:
                k -= 1
            hits, name = "".join(words[k:]), words[:k]
            if not hits:
                raise ValueError(f"{part.strip()!r}: no steps (x a hit, X an accent, o a ghost note, . nothing)")
        if not name:
            raise ValueError(f"{part.strip()!r}: which sound? (e.g. kick x...x...)")
        try:
            lanes.append((parse_drum(" ".join(name)), hits))
        except NotesError as e:
            raise ValueError(str(e)) from None
    if not lanes:
        raise ValueError("an empty beat (e.g. kick x...x...x...x... | snare ....x.......x...)")
    return step, lanes


def capture(seq: Sequence) -> str:
    """A drum pattern as a preset's text: a lane per sound (lowest note first), a character per step."""
    step = seq.grid.step if seq.grid else STEP
    n = seq.grid.steps if seq.grid else max(1, int(seq.length / step))
    lanes: dict[int, list[str]] = {}
    for e in seq.events:
        if e.muted or (e.start / step).denominator != 1:
            continue
        k = int(e.start / step)
        if not 0 <= k < n:
            continue
        for note in e.notes:
            c = ("X" if note.level == "hard" or (note.velocity or 0) >= 110 else
                 "o" if note.level in ("ghost", "soft") or (note.velocity is not None and note.velocity < 70) else "x")
            row = lanes.setdefault(note.pitch, ["."] * n)
            row[k] = c
    if not lanes:
        raise ValueError("the pattern has no hits to keep")
    head = "" if step == STEP else f"{step_name(step)}: "
    return head + " | ".join(f"{D.GM_NAMES.get(p, str(p))} {''.join(row)}" for p, row in sorted(lanes.items()))


def render(text: str, seq: Sequence) -> tuple[list[Event], int]:
    """The preset's hits over the whole pattern (repeated), on the pattern's grid. -> (the events, the hits left out:
    between two of the grid's steps)."""
    pstep, lanes = parse(text)
    step = seq.grid.step if seq.grid else STEP
    m = MT.of(seq)
    at: dict[Fraction, list[Note]] = {}
    left_out = 0

    def hit(t: Fraction, pitch: int, c: str) -> None:
        nonlocal left_out
        if (t / step).denominator != 1:
            left_out += 1
            return
        notes = at.setdefault(t, [])
        if all(n.pitch != pitch for n in notes):
            notes.append(Note(pitch, ACCENT if c == "X" else GHOST if c == "o" else None))

    plen = max((len(h) for _, h in lanes if h != "beats"), default=0) * pstep
    for pitch, hits in lanes:
        if hits == "beats":  # (every beat of the track's time signature, each bar from its start)
            bar = Fraction(0)
            while bar < seq.length:
                t = bar
                while t < min(bar + m.bar, seq.length):
                    hit(t, pitch, "x")
                    t += pulse(m)
                bar += m.bar
            continue
        start = Fraction(0)
        while plen and start < seq.length:
            for k, c in enumerate(hits):
                t = start + k * pstep
                if t < seq.length and c in "xXo":
                    hit(t, pitch, c)
            start += plen
    events = [Event(t, step, sorted(notes, key=lambda n: n.pitch)) for t, notes in sorted(at.items())]
    return events, left_out


@register
class DrumBeat(Generator):
    name = "drum_beat"
    description = ("Replaces a drum pattern with a preset beat: four on the floor, straight 8ths, rock, disco, funk, "
                   "bossa nova, samba, salsa... or one of your own (a track's beat saved as a preset).")
    kinds = ("drums",)
    order = 2
    initializes = True
    asks = ("preset",)

    @classmethod
    def check(cls, cfg: dict, notes: list[str]) -> dict:
        presets = cfg["presets"]
        for name, text in list(presets.items()):
            try:
                parse(str(text))
            except ValueError as e:
                notes.append(f"presets: {name}: {e}")
        if cfg["preset"] not in presets:
            try:
                parse(str(cfg["preset"]))  # (a beat written out in a call's options)
            except ValueError:
                first = next(iter(presets), None)
                if first is not None:
                    notes.append(f"preset: {cfg['preset']!r} is not one of the presets; using {first}")
                    cfg["preset"] = first
        return cfg

    def apply(self, ctx: GenContext) -> GenResult:
        seq = ctx.seq
        if "presets" not in self.cfg:  # (made with some options only: the settings under them)
            self.cfg = self.load_config(self.cfg).values
        name, text = table_choice(self.cfg, "preset", "presets")
        try:
            events, left_out = render(str(text), seq)
        except ValueError as e:
            raise ValueError(f"{name}: {e}") from None
        seq.events = events
        what = name if name in self.cfg["presets"] else "the beat"
        say = f"{what}: {len(events)} hits ({MT.of(seq)})"
        if left_out:
            say += f"; {left_out} between the pattern's steps left out (a finer step length keeps them)"
        return GenResult(seq, [say])


def save_preset(name: str, text: str, replace: bool = False) -> str:
    """Keep a beat as a preset of drum_beat (its settings' table). -> what was done. ValueError: no name, a beat
    that is not one, or the name taken (without replace)."""
    name = name.strip()
    if not name:
        raise ValueError("a preset needs a name")
    parse(text)
    values = DrumBeat.load_config().values
    presets = dict(values["presets"])
    if name in presets and not replace:
        raise FileExistsError(f"there is a preset {name!r} already")
    done = "replaced" if name in presets else "added"
    presets[name] = text
    values["presets"] = presets
    values["preset"] = name
    DrumBeat.save(values)
    return f"preset {name!r} {done}"


def delete_preset(name: str) -> str:
    values = DrumBeat.load_config().values
    presets = dict(values["presets"])
    if name not in presets:
        raise KeyError(f"no preset {name!r}")
    if len(presets) == 1:
        raise ValueError("the last preset stays (add another one first)")
    del presets[name]
    values["presets"] = presets
    if values["preset"] == name:
        values["preset"] = next(iter(presets))
    DrumBeat.save(values)
    return f"preset {name!r} deleted"
