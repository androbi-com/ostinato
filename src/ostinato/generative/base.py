"""The generative framework, device-independent: what an algorithm gets (GenContext: a Sequence and the keys of
the tracks), returns (GenResult: the new Sequence), and how its setup is loaded (ostinato.setup: defaults shipped here,
the user's JSON in <setup folder>/generators/<name>.json).

Adding an algorithm: a module in ostinato/generative/ with a Generator subclass decorated @register, and its defaults in
ostinato/generative/defaults/<name>.json (also the schema); optionally `check` to clamp values the JSON types cannot,
and `asks`: the few settings the Tracks view asks for before each run (the rest stay in the Settings tab), and
`knobs`: where they are on a controller's knobs.
"""
from __future__ import annotations

import random
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, ClassVar, Mapping

from ..model import Key, Sequence
from ..music import scales as SC
from ..setup import LoadedConfig, Setup  # noqa: F401 (re-exported)

DEFAULTS_DIR = Path(__file__).resolve().parent / "defaults"
REGISTRY: dict[str, type["Generator"]] = {}


def register(cls: type["Generator"]) -> type["Generator"]:
    REGISTRY[cls.name] = cls
    return cls


@dataclass
class GenContext:
    track: int  # 1-based
    seq: Sequence  # a copy: the algorithm may change it
    key: Key | None  # the track's key (None: the device has no key capability)
    keys: dict[int, Key] = field(default_factory=dict)  # every track's key (to borrow a scale)
    rng: random.Random = field(default_factory=random.Random)
    intensity: int = 1  # how hard the user asked (1 = one ordinary run; a longer knob turn gives more)
    max_notes: int = 16  # notes the track can start together (the device's limit)
    max_steps: int | None = None  # steps a pattern can have (the device's limit; None: any number)
    tracks: Mapping[int, Sequence] = field(default_factory=dict)  # the other tracks' patterns (copies, read when asked)
    # the track before the first of this series of runs of the algorithm (a series ends when the track changes
    # otherwise: an edit, another algorithm; an undo stays in it): to vary the original, not the last variation
    origin: Sequence | None = None


@dataclass
class GenResult:
    seq: Sequence  # the new sequence (unchanged events stay as they were, extras included)
    summary: list[str]  # one line per change
    scale_note: str = ""  # which scale was used and why
    key: Key | None = None  # the scale used (to spell the summary and the written notes)


class Generator(Setup):
    folder = "generators"
    defaults_dir = DEFAULTS_DIR
    description: ClassVar[str] = ""
    kinds: ClassVar[tuple[str, ...]] = ("melodic", "chords")  # the sequence kinds it works on
    initializes: ClassVar[bool] = False  # it makes a new pattern rather than varying the one there is
    order: ClassVar[int] = 100  # where lists show it (the first that fits a track is the UI's default)
    asks: ClassVar[tuple[str, ...]] = ()  # the settings (paths) to choose before a run in the Tracks view: its dialog
    # the option on each of a controller's 16 knobs (two rows of 8, in groups of 4; None: none there), the page's
    # numbers too; empty: the turnable ones among `asks`, in order (surfaces/params.py layout)
    knobs: ClassVar[tuple[str | None, ...]] = ()

    def __init__(self, cfg: dict):
        self.cfg = cfg

    def apply(self, ctx: GenContext) -> GenResult:
        raise NotImplementedError

    def plan(self, ctx: GenContext) -> dict | None:
        """Before a run, for the options form: {"text": what a run would do, "fits": whether the pattern suits it,
        "lengths": [{"steps", "text"}] the pattern lengths that would}, or {"error": why it cannot run}; None: nothing
        to say. The sequence is not changed."""
        return None


def table_choice(cfg: dict, key: str, table: str, custom: str = "custom") -> tuple[str, str]:
    """A setting that names an entry of a table, or "custom" for the text the user writes in the setting `custom`
    (the form shows that one only then: _ui "show_if"). -> (the name, the text). A name not in the table is taken
    as the text itself (e.g. written out in a call's options)."""
    name = cfg[key]
    if name == "custom":
        return "custom", cfg[custom]
    return name, cfg[table].get(name, name)


def pattern_size(steps: int, step, meter) -> str:
    """"48 steps (6 bars of 4/4)"; not whole bars: in beats."""
    beats = steps * step
    bars = beats / meter.bar
    if bars.denominator == 1:
        return f"{steps} steps ({bars} bar{'s' if bars != 1 else ''} of {meter})"
    if beats.denominator == 1:
        return f"{steps} steps ({beats} beat{'s' if beats != 1 else ''})"
    return f"{steps} steps"


def fit_lengths(steps: int, cycle: int, step, meter, max_steps: int | None, repeat: bool = True,
                others: dict[int, str] | None = None, most: int = 4) -> dict:
    """For a plan: does a pattern of `steps` hold a whole number of passes of `cycle` steps (with repeat; else exactly
    one)? -> {"fits", "text" (about the pattern), "lengths": [{"steps", "text"}]: the nearest lengths below and above
    that would (whole passes), and `others` (steps -> what they give, e.g. "quarter notes": lengths that suit another
    way) after them, at most `most`, within the device's limit}."""
    limit = max_steps or 10 ** 6
    cycle = max(1, cycle)
    others = {k: v for k, v in (others or {}).items() if 1 <= k <= limit}
    fits = steps % cycle == 0 if repeat else steps == cycle
    passes_at = sorted(k for k in ({cycle * j for j in range(1, limit // cycle + 1)} if repeat else {cycle})
                       if k <= limit)
    near = sorted(set(passes_at) | set(others))
    pick = [k for k in near if k < steps][-1:] + [k for k in near if k > steps][:1]
    pick += sorted((k for k in others if k != steps and k not in pick), key=lambda k: abs(k - steps))
    pick = sorted(pick[:most])
    passes = steps // cycle
    if fits:
        text = f"the pattern ({steps} steps) holds it " + (f"{passes} times" if passes > 1 else "once")
    else:
        text = f"the pattern has {steps} steps: " + ("it ends in the middle of a pass" if steps > cycle
                                                     else "too short for one pass")
    if cycle > limit:
        text += f" (one pass is longer than this device's {limit} steps)"
    return {"fits": fits, "text": text, "lengths": [
        {"steps": k, "text": pattern_size(k, step, meter) + (f": {others[k]}" if k in others else "")} for k in pick]}


def names() -> list[str]:
    """The registered algorithms, in their listing order."""
    return sorted(REGISTRY, key=lambda n: (REGISTRY[n].order, n))


def weighted_choice(rng: random.Random, items: list, weights: list[float]):
    tot = sum(max(0.0, w) for w in weights)
    if tot <= 0:
        return rng.choice(items)
    x = rng.random() * tot
    for it, w in zip(items, weights):
        x -= max(0.0, w)
        if x <= 0:
            return it
    return items[-1]


def resolve_scale(ctx: GenContext, source: Any, fallback: str) -> tuple[Key, str]:
    """-> (the Key to use, how it was chosen).

    source: "own" (the track's key), "auto" (own, or borrowed from the first other track that has a scale), or a
    track number (borrow that one's). A chromatic key is no scale here; then `fallback`: "pattern" (the pitch classes
    the sequence uses, rooted on its lowest note) or "chromatic"."""
    def usable(k: Key | None) -> bool:
        return k is not None and k.scale != "chromatic"

    def why(k: Key) -> str:
        return SC.key_name(k) + (f" ({k.note})" if k.note else "")

    if isinstance(source, int) and not isinstance(source, bool):
        k = ctx.keys.get(source)
        if usable(k):
            return k, f"{why(k)}, borrowed from track {source}"
    elif source == "own":
        if usable(ctx.key):
            return ctx.key, f"{why(ctx.key)} (the track's own)"
    else:
        if usable(ctx.key):
            return ctx.key, f"{why(ctx.key)} (the track's own)"
        for t, k in sorted(ctx.keys.items()):
            if t != ctx.track and usable(k):
                return k, f"{why(k)}, borrowed from track {t}"
    pitches = [n.pitch for e in ctx.seq.sounding() for n in e.notes]
    if fallback == "pattern" and len({p % 12 for p in pitches}) >= 3:
        root = min(pitches) % 12
        mask = sum(1 << ((p - root) % 12) for p in {p % 12 for p in pitches})
        name = next((n for n, (m, _) in SC.SCALES.items() if m == mask), None)
        if name:
            k = Key(root, name)
            return k, f"{why(k)} (the notes of the pattern; no scale on any track)"
        return Key(root, "pattern", mask=mask), "the pitch classes of the pattern (no scale on any track)"
    return Key(0, "chromatic"), "chromatic (no scale on any track)"
