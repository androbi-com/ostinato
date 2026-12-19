"""The generic music model: what every level above the backends works with.

A Sequence is a list of events, not a grid: each event has a start and a length in beats (quarter notes), one or
more notes, and a few articulations. A step sequencer reports its grid (step length, number of steps) as an
optional Grid; a clip-based backend (e.g. Ableton) would have none. Drum notes are General MIDI drum voices
(36 kick, 38 snare, 42 closed hat ...): each backend maps them to its own sounds.

A device's own data about a step (what Ostinato does not model) rides along in `Event.extras`, filed under that
device's backend name ({"<backend>": {...}}), untouched by the generic levels: shown (device_data), never played
elsewhere.
"""
from __future__ import annotations

import copy
from dataclasses import dataclass, field
from dataclasses import replace as _dc_replace
from fractions import Fraction
from typing import Any, Literal

Kind = Literal["melodic", "chords", "drums"]
LEVELS = ("ghost", "soft", "normal", "hard")  # a note's dynamic level, quietest first


@dataclass
class Note:
    pitch: int  # MIDI note (60 = C4); on a drum track a GM drum voice
    velocity: int | None = None  # 1..127; None: the device's default
    level: str = "normal"  # ghost / soft / normal / hard
    ratchet: int = 1  # hits within the event (1 = once)


@dataclass
class Event:
    start: Fraction  # beats from the start of the sequence
    length: Fraction  # beats
    notes: list[Note]  # several = a chord (or several drum voices hit together)
    accent: bool = False
    slide: bool = False
    muted: bool = False  # present but silent (a rest that keeps its notes)
    offset: Fraction = Fraction(0)  # timing offset in beats (+ late, - early), relative to start
    extras: dict[str, Any] = field(default_factory=dict)  # devices' own data, by device: {"<backend>": {...}}

    @property
    def pitches(self) -> list[int]:
        return [n.pitch for n in self.notes]

    @property
    def end(self) -> Fraction:
        return self.start + self.length


@dataclass(frozen=True)
class Meter:
    """A time signature. Lengths are in beats as everywhere (quarter notes)."""
    count: int  # 6 of 6/8
    unit: int  # 8 of 6/8

    def __str__(self) -> str:
        return f"{self.count}/{self.unit}"

    @property
    def bar(self) -> Fraction:
        return Fraction(4 * self.count, self.unit)

    @property
    def compound(self) -> bool:
        """Counted in threes: 6/8, 9/8, 12/8 (a beat is a dotted quarter)."""
        return self.unit >= 8 and self.count > 3 and self.count % 3 == 0

    @property
    def beat(self) -> Fraction:
        return Fraction(4, self.unit) * (3 if self.compound else 1)


@dataclass
class Grid:
    step: Fraction  # beats per step (1/4 = sixteenths)
    steps: int  # steps in the pattern
    name: str = ""  # the device's name for the step length ("1/16", "8T"...)


GROOVE_MIN, GROOVE_MAX = Fraction(-1, 2), Fraction(1, 2)  # a groove's range, in steps: -half a step ..< +half a step


def _to_step_fraction(v, res: int | None = None) -> Fraction:
    """A groove value: a fraction of a step (a Fraction, an int / float / "13/125" string), or a whole number of
    1/res of a step (as kept before grooves were exact)."""
    if isinstance(v, bool):
        raise ValueError(f"not a groove value: {v!r}")
    if res is not None:
        return Fraction(int(v), int(res))
    if isinstance(v, float):
        return Fraction(repr(v))
    return Fraction(v)


def clamp_lag(v: Fraction) -> Fraction:
    """Within a groove's range (just under half a step late at most: the steps never pass each other)."""
    return max(GROOVE_MIN, min(GROOVE_MAX - Fraction(1, 1024), v))


@dataclass
class Groove:
    """A track's feel: per step, how late (+) or early (-) it is played, as an exact fraction of a step (-10.4% of a
    sixteenth: -13/125). Between the steps the lag is interpolated linearly (where a finer grid has steps of its own),
    and it repeats every len(values) steps, so a 16-step groove serves a 32-step pattern too. It is defined on its
    own step length (beats): on a pattern of another step length it is sampled where that pattern's steps fall.
    Kept as fractions of steps, never as milliseconds: the tempo does not change it. Ostinato keeps it exactly; a
    device that plays timing offsets more coarsely rounds it when it is written there (WriteLimits.offset_unit).

    Values are within -1/2 ..< +1/2 of a step: the steps never pass each other."""
    values: list[Fraction]
    step: Fraction = Fraction(1, 4)  # beats per step of the groove (1/4: sixteenths)
    name: str = ""  # the preset it was set from (music.grooves); "": a custom groove

    def __post_init__(self) -> None:
        if not 2 <= len(self.values) <= 64:  # (one step would only move the whole track: no groove)
            raise ValueError("a groove has 2..64 steps")
        vals = []
        for v in self.values:
            try:
                x = _to_step_fraction(v)
            except (TypeError, ValueError, ZeroDivisionError):
                raise ValueError(f"a groove's values are fractions of a step, not {v!r}") from None
            if not GROOVE_MIN <= x < GROOVE_MAX:
                raise ValueError(f"a groove's values are within -1/2 ..< 1/2 of a step (-50% ..< +50%), not {v!r}")
            vals.append(x)
        self.values = vals
        self.step = Fraction(self.step)
        if self.step <= 0:
            raise ValueError("a groove's step is longer than 0")

    @classmethod
    def from_percents(cls, percents: list[float], step: Fraction = Fraction(1, 4)) -> "Groove":
        """Percent of a step (+10: a tenth of a step late), exactly as given, kept within the range."""
        return cls([clamp_lag(_to_step_fraction(p) / 100) for p in percents], Fraction(step))

    @property
    def percents(self) -> list[float]:
        return [float(v * 100) for v in self.values]

    @property
    def length(self) -> Fraction:
        return self.step * len(self.values)

    def lag(self, beat: Fraction) -> Fraction:
        """The time lag (beats) at a position (beats from the pattern's start), exactly."""
        n = len(self.values)
        pos = (Fraction(beat) % self.length) / self.step
        i = int(pos)
        a, b = self.values[i], self.values[(i + 1) % n]
        return (a + (b - a) * (pos - i)) * self.step

    def resample(self, step: Fraction, steps: int) -> "Groove":
        """The same lag, for `steps` steps of `step` beats (repeated or interpolated)."""
        step = Fraction(step)
        return Groove([clamp_lag(self.lag(i * step) / step) for i in range(steps)], step)

    def fits(self, grid: "Grid | None") -> bool:
        """Can a track of this grid play it? The groove's step length, and a whole number of grooves in the pattern."""
        return grid is not None and grid.step == self.step and grid.steps % len(self.values) == 0

    def fits_all(self, grids: list["Grid | None"]) -> bool:
        """Can it be applied to every track: every track's length fits it (lengths may differ)."""
        return bool(grids) and all(self.fits(g) for g in grids)

    def to_dict(self) -> dict:
        return {"values": [str(v) for v in self.values], "step": str(self.step),
                **({"name": self.name} if self.name else {})}

    @classmethod
    def from_dict(cls, d: dict) -> "Groove":
        """Also as kept before grooves were exact: whole numbers of 1/res of a step ("res": 64)."""
        res = d.get("res")
        return cls([_to_step_fraction(v, res) for v in d["values"]], Fraction(d.get("step", "1/4")),
                   str(d.get("name") or ""))

    def text(self) -> str:
        return (f"groove of {len(self.values)} steps of {float(self.step):g} beats: "
                + " ".join(f"{p:+.2f}%".replace(".00%", "%") for p in self.percents))


def device_data(e: "Event") -> dict[str, dict]:
    """An event's device data, by device ({"<backend>": {...}}); an older flat entry under "device"."""
    out, flat = {}, {}
    for k, v in (e.extras or {}).items():
        if isinstance(v, dict):
            if v:
                out[k] = dict(v)
        elif k != "step":  # (kept before it was filed per device)
            flat[k] = v
    if flat:
        out["device"] = flat
    return out


# ---------------------------------------------------------------------- Ostinato's own limits
# What an Ostinato sequence can hold, whatever device plays it (a device with smaller limits, e.g. fewer steps, makes
# them Ostinato's while it is connected: ostinato.session). Change MAX_STEPS here, and only here.
MAX_STEPS = 1024  # steps per track's pattern
MAX_TRACKS = 256  # tracks in a sequence (at least one)
MAX_NOTES, MAX_HITS = 16, 32  # notes started together on a melodic step; hits on a drum step
GRIDS = {"1/4": Fraction(1), "1/8": Fraction(1, 2), "1/16": Fraction(1, 4), "1/32": Fraction(1, 8),
         "8T": Fraction(1, 3), "16T": Fraction(1, 6), "1/2": Fraction(2), "1BAR": Fraction(4), "2BAR": Fraction(8)}
# a track's level in dB (None: off), within LEVEL_DB_MIN .. LEVEL_DB_MAX; its pan -100 (left) .. 100 (right). A
# device's own scales are converted when the sequence is written to it, or read from it (ostinato.session).
LEVEL_DB_MIN, LEVEL_DB_MAX = -60.0, 12.0


def old_level_db(level: int) -> float | None:
    """A level kept before it was in dB (0..127 in half dB, 0 dB at 112, 0 off) -> dB (None: off)."""
    return None if int(level) <= 0 else (int(level) - 112) * 0.5

FEEL_UNIT = Fraction(1, 256)  # a track's push / lay back, in beats: 1/64 of a sixteenth, as a groove's unit
FEEL_MAX = 32  # at most half a sixteenth either way (as a groove's range)


@dataclass
class TrackFeel:
    """How one track sits against the others: offset, the whole track late (laid back, +) or early (pushed, -), in
    1/64 of a sixteenth (FEEL_UNIT beats; exactly: 5/2 is 2.5/64), added to whatever groove it plays (0: the default,
    changes nothing)."""
    offset: Fraction = Fraction(0)

    def __post_init__(self) -> None:
        try:
            x = _to_step_fraction(self.offset)
        except (TypeError, ValueError, ZeroDivisionError):
            x = None
        if x is None or not -FEEL_MAX <= x < FEEL_MAX:
            raise ValueError(f"a track's push / lay back is within {-FEEL_MAX} ..< {FEEL_MAX} (1/64 of a sixteenth), "
                             f"not {self.offset!r}")
        self.offset = x

    @property
    def default(self) -> bool:
        return self.offset == 0

    def to_dict(self) -> dict:
        o = self.offset
        return {"offset": int(o) if o.denominator == 1 else str(o)}

    @classmethod
    def from_dict(cls, d: dict | None) -> "TrackFeel":
        return cls(Fraction((d or {}).get("offset") or 0))


@dataclass
class PoolGroove:
    """A groove of the pool (per-track grooves mode): any track can play it (where it fits the track), and every
    track that plays it changes with it. id: fixed, title: what it is called (a preset's label at first; a preset's
    groove changed keeps its title, as a custom groove: groove.name "")."""
    id: int
    title: str
    groove: Groove

    def to_dict(self) -> dict:
        return {"id": self.id, "title": self.title, "groove": self.groove.to_dict()}

    @classmethod
    def from_dict(cls, d: dict) -> "PoolGroove":
        return cls(int(d["id"]), str(d["title"]), Groove.from_dict(d["groove"]))


@dataclass
class GrooveUse:
    """Which tracks play the groove: all of them (only while every track's length fits it), or the
    tracks chosen one by one (each only while its own length fits). Nothing is switched on by itself: a change of a
    track's length switches "all" off (the tracks that still fit keep the groove, one by one) and takes the groove
    off a track that no longer fits."""
    all: bool = True
    tracks: list[int] = field(default_factory=list)  # 1-based; used when not all

    def plays(self, groove: "Groove | None", track: int, grids: dict[int, "Grid | None"]) -> bool:
        if groove is None or not groove.fits(grids.get(track)):
            return False
        return groove.fits_all(list(grids.values())) if self.all else track in self.tracks

    def after_lengths(self, groove: "Groove | None", old: dict[int, "Grid | None"],
                      new: dict[int, "Grid | None"]) -> "GrooveUse":
        """What it becomes when the tracks' grids change from old to new."""
        def key(g):
            return (g.steps, g.step) if g else None
        if groove is None or all(key(old.get(t)) == key(g) for t, g in new.items()):
            return self
        if self.all:
            return GrooveUse(False, sorted(t for t, g in new.items() if groove.fits(g)))
        return GrooveUse(False, sorted(t for t in self.tracks if groove.fits(new.get(t))))

    def to_dict(self) -> dict:
        return {"all": self.all, "tracks": list(self.tracks)}

    @classmethod
    def from_dict(cls, d: dict | None) -> "GrooveUse":
        if not d:
            return cls()
        tracks = d.get("tracks") or []
        if not isinstance(tracks, list) or not all(isinstance(t, int) and not isinstance(t, bool) for t in tracks):
            raise ValueError(f"not a list of tracks: {tracks!r}")
        return cls(bool(d.get("all", True)), sorted(set(tracks)))


@dataclass
class Sequence:
    kind: Kind
    length: Fraction  # beats: where the sequence loops
    events: list[Event] = field(default_factory=list)
    grid: Grid | None = None
    meter: Meter | None = field(default=None, compare=False)  # how it is counted (the session's: not the device's)

    def sorted(self) -> "Sequence":
        s = self.copy()
        s.events.sort(key=lambda e: (e.start, -len(e.notes)))
        return s

    def sounding(self) -> list[Event]:
        """The events that play (not muted, with notes), in time order."""
        return sorted((e for e in self.events if e.notes and not e.muted), key=lambda e: e.start)

    def copy(self) -> "Sequence":
        """A deep copy, made by hand: deepcopy took tens of ms on a long clip (a knob turn makes several)."""
        return Sequence(self.kind, self.length, [_copy_event(e) for e in self.events],
                        None if self.grid is None else _dc_replace(self.grid), self.meter)


def retouched(old: Sequence, new: Sequence) -> bool:
    """Whether `new` differs from `old` only in its notes' pitch, velocity or level: the same events (where, how long,
    their marks and offsets; compared in time order), as many notes each, a step's pitches still all different. Such a
    change keeps all a write checks and adapts (the grid, the steps, the notes a step, their lengths, the timing): it
    can be made on its own, at once (Session.retouch)."""
    if old.kind != new.kind or old.length != new.length or old.grid != new.grid or len(old.events) != len(new.events):
        return False
    by_time = lambda s: sorted(s.events, key=lambda e: e.start)
    for a, b in zip(by_time(old), by_time(new)):
        if (a.start, a.length, a.accent, a.slide, a.muted, a.offset, a.extras) != \
                (b.start, b.length, b.accent, b.slide, b.muted, b.offset, b.extras) or len(a.notes) != len(b.notes):
            return False
        if any(m.ratchet != n.ratchet for m, n in zip(a.notes, b.notes)):
            return False
        if len({n.pitch for n in b.notes}) != len(b.notes) or not all(0 <= n.pitch <= 127 for n in b.notes):
            return False
        if any(n.velocity is not None and not 1 <= n.velocity <= 127 for n in b.notes):
            return False
    return True


def _copy_event(e: Event) -> Event:
    return Event(e.start, e.length, [Note(n.pitch, n.velocity, n.level, n.ratchet) for n in e.notes], e.accent,
                 e.slide, e.muted, e.offset, copy.deepcopy(e.extras) if e.extras else {})


@dataclass
class TrackInfo:
    track: int  # 1-based, as the user and Claude count
    name: str  # "Track 1"
    kind: Kind
    instrument: str | None = None  # (only with the instrument capability)


@dataclass
class Key:
    root: int  # pitch class 0..11
    scale: str  # generic scale name (ostinato.music.scales: "major", "natural minor", "chromatic"...)
    note: str = ""  # how the device arrived at it ("CHORD mode on chromatic: natural minor")
    source: str = ""  # the device's own name for it ("MIN")
    mask: int | None = None  # its own pitch classes (bit i = i semitones above the root), when not a named scale


@dataclass
class WriteLimits:
    """What a backend's sequence writer can take: the generic level fits a Sequence to this before writing."""
    grids: dict[str, Fraction]  # step-length names -> beats ({"1/16": 1/4, ...}); empty: no grid (free timing)
    max_steps: int | None = None  # steps per pattern (with a grid)
    max_notes: int = 128  # notes per event
    velocity: bool = True
    levels: bool = False  # Note.level
    ratchet: bool = False
    accent: bool = False
    slide: bool = False
    muted: bool = False
    offset: bool = False  # timing offsets (Event.offset: grooves, the notes' own)
    offset_unit: Fraction | None = None  # ... as a fraction of a step, rounded to this (None: exactly)
    offset_max: Fraction = Fraction(1, 2)  # ... within -offset_max ..< +offset_max of a step
    drum_voices: dict[int, str] | None = None  # GM voices it can play (drums) -> its name for them


def ostinato_limits(drum: bool, drum_voices: dict[int, str] | None = None) -> WriteLimits:
    """What an Ostinato sequence's track can hold (its own limits: MAX_STEPS, GRIDS...)."""
    return WriteLimits(grids=dict(GRIDS), max_steps=MAX_STEPS, max_notes=MAX_HITS if drum else MAX_NOTES,
                       velocity=True, levels=True, ratchet=True, accent=not drum, slide=not drum, muted=True,
                       offset=True, drum_voices=drum_voices)


@dataclass
class WriteReport:
    changed: int  # events (or steps) that changed on the device
    notes: list[str] = field(default_factory=list)  # what had to be adapted ("4 notes at step 3, kept 4")
    length_changed: bool = False
    grid_changed: bool = False


@dataclass
class MixValue:
    """A track's level or pan on the device's own scale (the mixer capability)."""
    value: int
    min: int
    max: int
    text: str  # as the device shows it ("-18.0dB", "+25%")
    db_zero: int | None = None  # a level in dB: the value of 0 dB...
    db_step: float | None = None  # ...and dB per unit (value <= min: off); None: no dB scale
    inactive: str | None = None  # why it is not used now (e.g. not sent to an external instrument); None: it is

    def to_db(self, v: int | None = None) -> float | None:
        v = self.value if v is None else v
        if self.db_zero is None or not self.db_step or v <= self.min:
            return None
        return (v - self.db_zero) * self.db_step


@dataclass
class DeviceEvent:
    """Something that changed on the device (from the changes capability), for the change log and the engine."""
    kind: str  # "sequence", "parameter", "selection", "reload", "connection"
    track: int | None = None  # 1-based
    text: str = ""
    detail: dict[str, Any] = field(default_factory=dict)
