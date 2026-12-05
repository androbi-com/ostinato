"""Initialize a sequence with a known chord progression (ii-V7-I, I-IV-V-I, i-VI-III-VII...) in the track's key.

Progressions are roman numerals (see `parse`), relative to the tonic of the track's key; a progression with i (and no
I) counts in the natural minor scale, else in the major. A minor progression on a major key (or the reverse) goes on
its relative key (`other_mode` "relative": A minor in C major, the key's notes) or on the same tonic ("parallel"). The pattern keeps its length and grid: "auto" gives every chord
the longest note value that fits the whole progression, and the progression repeats until the pattern is full.

Voicing chooses the chord tones (triads, sevenths, shells 1-3-7, no fifth, fifth in the bass, power chords); voice
leading places them: stacked from the root, or the inversions that move the notes least from chord to chord (the
progression is a loop: its last chord leads to its first too), always within the register.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from fractions import Fraction

from ..model import Event, Key, Note
from ..music import meter as MT
from ..music import scales as SC
from .base import (GenContext, GenResult, Generator, fit_lengths, pattern_size, register, resolve_scale,
                   table_choice)

MAJOR_STEPS = (0, 2, 4, 5, 7, 9, 11)
MINOR_STEPS = (0, 2, 3, 5, 7, 8, 10)
ROMAN = {"i": 1, "ii": 2, "iii": 3, "iv": 4, "v": 5, "vi": 6, "vii": 7}
TOKEN = re.compile(r"^(?P<acc>[b#♭♯]?)(?P<num>[ivIV]+)(?P<q>°|o|dim|ø|\+|aug)?(?P<ext>maj7|M7|7|6)?"
                   r"(?P<sus>sus2|sus4)?(?::(?P<len>\d+(?:[./]\d+)?))?$")
SEPARATORS = re.compile(r"[\s,|–—-]+")
THIRD = {"maj": 4, "min": 3, "dim": 3, "aug": 4, "sus2": 2, "sus4": 5}
FIFTH = {"maj": 7, "min": 7, "dim": 6, "aug": 8, "sus2": 7, "sus4": 7}
REGISTERS = {"low": (40, 64), "middle": (52, 76), "high": (64, 88)}
LENGTHS = {"bar": None, "2 bars": None, "half": Fraction(2), "quarter": Fraction(1), "eighth": Fraction(1, 2)}
DRIFT = Fraction(1, 2)  # cost of a semitone between a chord's middle and the register's, against one of movement

VOICINGS = ("triad", "as written", "seventh", "shell", "no fifth", "fifth in bass", "power")
LEADINGS = ("smooth", "smooth, bass on root", "root position")
CHOICES = {"chord_length": ("auto", "2 bars", "bar", "half", "quarter", "eighth"), "voicing": VOICINGS,
           "voice_leading": LEADINGS, "register": ("low", "middle", "high", "custom"), "rhythm": ("held", "every beat")}


@dataclass
class Chord:
    text: str
    degree: int  # 1..7
    acc: int  # -1 flat, +1 sharp
    quality: str  # maj / min / dim / aug / sus2 / sus4
    top: int | None  # a written seventh (or sixth), semitones above the root
    units: Fraction  # how many chord lengths it lasts
    root: int = 0  # pitch class (set for a tonic)


def parse(text: str) -> tuple[str, list[Chord]]:
    """"ii7 V7 Imaj7:2" -> ("major", the chords). ValueError for anything not a roman numeral.

    Upper case: major, lower case: minor; °/o/dim diminished, ø half-diminished (with its seventh), +/aug augmented;
    7 (a dominant on a major chord, m7 on a minor one, °7 on a diminished one), maj7/M7, 6, sus2, sus4; b or # in front;
    :n lasts n chord lengths. "minor:" or "major:" in front sets the scale the degrees count in; else minor when the
    progression has i and no I."""
    s = text.strip()
    mode = None
    m = re.match(r"^(major|minor)\s*:\s*", s, re.I)
    if m:
        mode = m.group(1).lower()
        s = s[m.end():]
    chords = []
    for tok in (t for t in SEPARATORS.split(s) if t):
        m = TOKEN.match(tok)
        num = m and m.group("num")
        if not m or num.lower() not in ROMAN or not (num.isupper() or num.islower()):
            raise ValueError(f"not a chord: {tok!r} (roman numerals: I ii V7 bVII iiø7 Imaj7:2 ...)")
        q, ext = m.group("q"), m.group("ext")
        quality = ("dim" if q in ("°", "o", "dim", "ø") else "aug" if q in ("+", "aug")
                   else "maj" if num.isupper() else "min")
        top = None
        if q == "ø":
            top = 10
        if ext in ("maj7", "M7"):
            top = 11
        elif ext == "7":
            top = 9 if quality == "dim" and q != "ø" else 10
        elif ext == "6":
            top = 9
        if m.group("sus"):
            quality = m.group("sus")
        units = Fraction(m.group("len")) if m.group("len") else Fraction(1)
        if units <= 0:
            raise ValueError(f"{tok!r}: a chord lasts more than 0")
        chords.append(Chord(tok, ROMAN[num.lower()], {"b": -1, "♭": -1, "#": 1, "♯": 1}.get(m.group("acc"), 0),
                            quality, top, units))
    if not chords:
        raise ValueError("no chords")
    if mode is None:
        tonics = {c.quality for c in chords if c.degree == 1 and c.acc == 0}
        mode = "minor" if "min" in tonics and "maj" not in tonics else "major"
    return mode, chords


def chord_name(c: Chord, tonic_letter: int, power: bool = False) -> str:
    """Dm7, G7, Cmaj7, Bø7, Bb, C5 (spelled by the degree's letter)."""
    L = (tonic_letter + c.degree - 1) % 7
    alter = ((c.root - SC.LETTER_PC[L] + 6) % 12) - 6
    name = SC.LETTERS[L] + SC.ACC.get(alter, "?")
    if power:
        return name + "5"
    third = {"maj": "", "min": "m", "dim": "°", "aug": "+", "sus2": "", "sus4": ""}[c.quality]
    if c.top is None:
        suffix = third
    elif c.top == 9:
        suffix = "°7" if c.quality == "dim" else third + "6"
    elif c.quality == "dim":
        suffix = "ø7"
    elif c.top == 10:
        suffix = third + "7" if c.quality != "maj" else "7"
    else:
        suffix = {"maj": "maj7", "min": "m(maj7)", "aug": "+maj7"}.get(c.quality, "maj7")
    return name + suffix + (c.quality if c.quality.startswith("sus") else "")


def voiced_name(c: Chord, notes: tuple, tonic_letter: int, tonic_pc: int, steps, voicing: str, key: Key) -> str:
    """The chord as it sounds: its seventh as the voicing has it, and the bass when it is not the root (C/E)."""
    top = {"triad": None, "power": None, "seventh": added_seventh(c, tonic_pc, steps),
           "shell": added_seventh(c, tonic_pc, steps)}.get(voicing, c.top)
    name = chord_name(Chord(c.text, c.degree, c.acc, c.quality, top, c.units, c.root), tonic_letter,
                      voicing == "power")
    bass = min(notes)
    if bass % 12 != c.root:
        name += "/" + SC.display_name(bass, key).rstrip("-0123456789")
    return name


def added_seventh(c: Chord, tonic_pc: int, steps) -> int:
    """The seventh a chord gets when the voicing wants one and none is written: the scale's, on a degree of the scale
    (Imaj7, ii7, V7, viiø7), else by its quality."""
    if c.top is not None:
        return c.top
    if c.acc == 0:
        iv = (tonic_pc + steps[(c.degree + 5) % 7] - c.root) % 12
        if c.quality == "maj" and c.degree == 5:
            iv = 10  # (V in minor too: the dominant)
        if iv in (10, 11) and not (c.quality == "min" and iv == 11):
            return iv
    return 11 if c.quality == "maj" and (c.root - tonic_pc) % 12 != 7 else 10


def tones(c: Chord, voicing: str, tonic_pc: int, steps) -> tuple[list[int], int | None]:
    """-> (the intervals above the root, in chord order; the one that must be the bass, or None)."""
    third, fifth = THIRD[c.quality], FIFTH[c.quality]
    written = [c.top] if c.top is not None else []
    if voicing == "triad":
        return [0, third, fifth], None
    if voicing == "as written":
        return [0, third, fifth] + written, None
    if voicing == "seventh":
        return [0, third, fifth, added_seventh(c, tonic_pc, steps)], None
    if voicing == "shell":
        return [0, third, added_seventh(c, tonic_pc, steps)], None
    if voicing == "no fifth":
        return [0, third] + written, None
    if voicing == "fifth in bass":
        return [0, third, fifth] + written, fifth
    return [0, fifth, 12], 0  # power


def trim(ivs: list[int], bass: int | None, room: int) -> list[int]:
    """At most `room` notes: the fifth goes first, then the root, the seventh, the third (never the bass)."""
    ivs = list(ivs)
    for drop in (lambda i: i in (6, 7, 8), lambda i: i % 12 == 0, lambda i: i in (9, 10, 11), lambda i: True):
        while len(ivs) > max(1, room):
            cand = [i for i in ivs if drop(i) and i != bass and not (bass == 0 and i == 12)]
            if not cand:
                break
            ivs.remove(cand[-1])
    return ivs


def candidates(root: int, ivs: list[int], bass: int | None, rotate: bool, low: int, high: int) -> list[tuple]:
    """Every close-position placement of the tones within low..high: each inversion (only those over the bass, if
    one is set; only root position when not `rotate`), at every octave."""
    if 12 in ivs:  # (a power chord: root, fifth, octave)
        orders = [ivs]
    else:
        n = len(ivs)
        orders = [ivs[k:] + ivs[:k] for k in range(n)] if rotate else [ivs]
        if bass is not None:
            orders = [o for o in orders if o[0] == bass] or [sorted(ivs, key=lambda i: i != bass)]
    out = []
    for order in orders:
        first = (root + order[0]) % 12
        for b in range(low, high + 1):
            if b % 12 != first:
                continue
            notes = [b]
            for iv in order[1:]:
                if iv == 12:
                    notes.append(notes[0] + 12)
                    continue
                pc = (root + iv) % 12
                p = notes[-1] + 1
                while p % 12 != pc:
                    p += 1
                notes.append(p)
            if notes[-1] <= high:
                out.append(tuple(notes))
    return out


def movement(a: tuple, b: tuple) -> int:
    """How far the notes move from one chord to the next: voice by voice when they have as many, else each note to
    the nearest of the other chord."""
    if len(a) == len(b):
        return sum(abs(x - y) for x, y in zip(sorted(a), sorted(b)))
    return (sum(min(abs(x - y) for y in b) for x in a) + sum(min(abs(x - y) for y in a) for x in b)) // 2 + 1


def drift(c: tuple, center: Fraction) -> Fraction:
    return DRIFT * abs(Fraction(sum(c), len(c)) - center)


def lead(cands: list[list[tuple]], center: Fraction, smooth: bool) -> list[tuple]:
    """One placement per chord: the nearest the register's middle, or (smooth) the least movement around the loop."""
    if not smooth or len(cands) == 1:
        return [min(cs, key=lambda c: drift(c, center)) for cs in cands]
    best = None
    for start in cands[0]:
        cost = {start: drift(start, center)}
        back: list[dict] = []
        for cs in cands[1:]:
            nxt, bk = {}, {}
            for c in cs:
                prev = min(cost, key=lambda p: cost[p] + movement(p, c))
                nxt[c] = cost[prev] + movement(prev, c) + drift(c, center)
                bk[c] = prev
            cost = nxt
            back.append(bk)
        last = min(cost, key=lambda c: cost[c] + movement(c, start))
        total = cost[last] + movement(last, start)
        if best is None or total < best[0]:
            path = [last]
            for bk in reversed(back):
                path.append(bk[path[-1]])
            best = (total, path[::-1])
    return best[1]


def unit_values(m, step: Fraction) -> list[Fraction]:
    """The chord lengths "auto" chooses from, longest first: bars, half notes (where a bar holds them), beats, eighths,
    a step; on the grid."""
    vals = [4 * m.bar, 2 * m.bar, m.bar]
    if not m.compound and m.bar % 2 == 0:
        vals.append(Fraction(2))
    vals += [m.beat, m.beat / 2, step]
    out = []
    for v in vals:
        if v >= step and (v / step).denominator == 1 and v not in out:
            out.append(v)
    return sorted(out, reverse=True)


def length_text(u: Fraction, m) -> str:
    named = {Fraction(4): "whole notes", Fraction(2): "half notes", Fraction(1): "quarter notes",
             Fraction(1, 2): "eighth notes", Fraction(1, 4): "sixteenth notes", Fraction(3, 2): "dotted quarters"}
    if u == m.bar and u not in named:
        return "a bar each"
    if u in named:
        return named[u]
    if (u / m.bar).denominator == 1:
        return f"{u / m.bar} bars each"
    return f"{u} beats each"


@register
class ChordProgression(Generator):
    name = "chord_progression"
    description = ("Replaces the sequence with a known chord progression (ii-V7-I, I-IV-V-I, i-VI-III-VII...) in the "
                   "track's key: triads, sevenths or shells, with smooth voice leading, one chord per beat, half or "
                   "whole note as the pattern's length allows.")
    kinds = ("melodic", "chords")
    order = 0
    initializes = True
    asks = ("progression", "custom", "chord_length", "voicing", "voice_leading", "register", "rhythm")

    @classmethod
    def check(cls, cfg: dict, notes: list[str]) -> dict:
        for k, choices in CHOICES.items():
            if cfg[k] not in choices:
                notes.append(f"{k}: {cfg[k]!r} is not one of {', '.join(choices)}; using {choices[0]}")
                cfg[k] = choices[0]
        cfg["velocity"] = max(1, min(127, int(cfg["velocity"])))
        cfg["legato"] = max(0.05, min(1.0, float(cfg["legato"])))
        r = cfg["note_range"]
        for k in ("low", "high"):
            r[k] = max(0, min(127, int(r[k])))
        if r["low"] > r["high"]:
            r["low"], r["high"] = r["high"], r["low"]
            notes.append("note_range: low and high were reversed, swapped")
        if r["high"] - r["low"] < 12:
            notes.append("note_range: less than an octave; chords may leave it")
        if cfg["tonic"] != "key" and cfg["tonic"] not in SC.NOTE_NAMES:
            notes.append(f"tonic: {cfg['tonic']!r} is not key or a note name (C, C#... B); using key")
            cfg["tonic"] = "key"
        if cfg["other_mode"] not in ("relative", "parallel"):
            notes.append(f"other_mode: {cfg['other_mode']!r} is not relative / parallel, using relative")
            cfg["other_mode"] = "relative"
        src = cfg["scale_source"]
        if not (src in ("own", "auto") or (isinstance(src, int) and not isinstance(src, bool) and src >= 1)):
            notes.append(f"scale_source: {src!r} is not own / auto / a track number, using auto")
            cfg["scale_source"] = "auto"
        progs = cfg["progressions"]
        if cfg["progression"] not in progs and cfg["progression"] != "custom":
            try:
                parse(cfg["progression"])
            except ValueError as e:
                first = next(iter(progs))
                notes.append(f"progression: {cfg['progression']!r} is neither a name in progressions nor roman "
                             f"numerals ({e}); using {first}")
                cfg["progression"] = first
        return cfg

    def progression(self) -> tuple[str, str, list[Chord]]:
        """-> (its name, its mode, its chords): the one chosen, the custom one, or numerals written out.
        ValueError when the numerals are not."""
        name, text = table_choice(self.cfg, "progression", "progressions")
        if name == "custom" and not text.strip():
            raise ValueError("custom: write a progression first (e.g. I vi IV V7)")
        try:
            return (name if name == "custom" or name in self.cfg["progressions"] else "progression"), *parse(text)
        except ValueError as e:
            raise ValueError(f"{name}: {e}") from None

    def timing(self, chords: list[Chord], seq, steps: int | None = None) -> dict:
        """The chord length and the steps one pass of the progression takes, in a pattern of `steps` (default: the
        sequence's)."""
        m = MT.of(seq)
        step = seq.grid.step if seq.grid else Fraction(1, 4)
        total = steps * step if steps else (seq.length if seq.length > 0 else
                                            (seq.grid.steps * step if seq.grid else 4 * m.bar))
        units = sum(c.units for c in chords)
        choice = self.cfg["chord_length"]
        if choice == "auto":
            vals = unit_values(m, step)
            u = next((v for v in vals if units * v <= total), vals[-1])
        else:
            u = {"bar": m.bar, "2 bars": 2 * m.bar}.get(choice) or LENGTHS[choice]

        def q(x: Fraction) -> Fraction:  # (on the grid, at least a step)
            return max(step, round(x / step) * step)

        cycle = sum(int(q(c.units * u) / step) for c in chords)
        return {"meter": m, "step": step, "total": total, "units": units, "u": u, "q": q, "cycle": cycle,
                "steps": int(total / step)}

    def plan(self, ctx: GenContext) -> dict:
        """Before a run: the progression, how long one pass is, and whether the pattern holds it a whole number of
        times (else the lengths nearest that do; with chord length auto also those one pass fills with another
        note value)."""
        cfg = self.cfg
        try:
            _, mode, chords = self.progression()
        except ValueError as e:
            return {"error": str(e)}
        tonic, _ = self.tonic(ctx, mode)
        scale = MINOR_STEPS if mode == "minor" else MAJOR_STEPS
        pkey = Key(tonic, "natural minor" if mode == "minor" else "major")
        tl = SC.LETTERS.index(SC.key_spelling(pkey)[tonic][0])
        for c in chords:
            c.root = (tonic + scale[c.degree - 1] + c.acc) % 12
        t = self.timing(chords, ctx.seq)
        m, step = t["meter"], t["step"]
        others = {}
        if cfg["chord_length"] == "auto":  # (another length, another note value)
            others = {int(t["units"] * v / step): length_text(v, m) for v in unit_values(m, step)
                      if (t["units"] * v / step).denominator == 1}
        fit = fit_lengths(t["steps"], t["cycle"], step, m, ctx.max_steps, cfg["repeat"], others)
        fit["text"] = (f"{'-'.join(chord_name(c, tl) for c in chords)}: {len(chords)} chord(s), "
                       f"{length_text(t['u'], m)}; one pass is {pattern_size(t['cycle'], step, m)}; {fit['text']}")
        return fit

    def tonic(self, ctx: GenContext, mode: str) -> tuple[int, str]:
        """-> (the tonic's pitch class, how it was chosen)."""
        cfg = self.cfg
        key, scale_note = resolve_scale(ctx, cfg["scale_source"], "chromatic")
        if cfg["tonic"] != "key":
            tonic = SC.NOTE_NAMES.index(cfg["tonic"])
            scale_note = f"tonic {cfg['tonic']} (asked for)"
        elif key.scale == "chromatic":
            tonic = ctx.key.root % 12 if ctx.key is not None else 0
            scale_note = f"tonic {SC.NOTE_NAMES[tonic]} (no scale on any track: the root of the track's key)"
        else:
            tonic = key.root % 12
            km = SC.mode_of(key.scale)
            kminor = km in ("minor", "dorian", "phrygian", "locrian")
            if km and kminor != (mode == "minor"):
                if cfg["other_mode"] == "relative" and km in ("major", "minor"):
                    tonic = (tonic + (9 if mode == "minor" else 3)) % 12
                    scale_note += (f"; a {mode} progression: on the relative {mode}, {SC.NOTE_NAMES[tonic]} {mode} "
                                   "(the key's notes)")
                else:
                    scale_note += (f"; a {mode} progression: its chords are from {SC.NOTE_NAMES[tonic]} {mode} "
                                   f"(notes outside the key: set the key to {SC.NOTE_NAMES[tonic]} {mode} to match)")
        return tonic, scale_note

    def apply(self, ctx: GenContext) -> GenResult:
        cfg = self.cfg
        seq = ctx.seq
        try:
            name, mode, chords = self.progression()
        except ValueError as e:
            return GenResult(seq, [str(e)])
        tonic, scale_note = self.tonic(ctx, mode)
        steps = MINOR_STEPS if mode == "minor" else MAJOR_STEPS
        pkey = Key(tonic, "natural minor" if mode == "minor" else "major")
        tl = SC.LETTERS.index(SC.key_spelling(pkey)[tonic][0])
        for c in chords:
            c.root = (tonic + steps[c.degree - 1] + c.acc) % 12
        names = [chord_name(c, tl) for c in chords]

        # the tones and their places
        low, high = (cfg["note_range"]["low"], cfg["note_range"]["high"]) if cfg["register"] == "custom" \
            else REGISTERS[cfg["register"]]
        center = Fraction(low + high, 2)
        room = max(1, ctx.max_notes - (1 if cfg["bass_octave"] else 0))
        rotate = cfg["voice_leading"] != "root position"
        cands = []
        for c in chords:
            ivs, bass = tones(c, cfg["voicing"], tonic, steps)
            if cfg["voice_leading"] == "smooth, bass on root" and bass is None:
                bass = 0
            ivs = trim(ivs, bass, room)
            cs = []
            for widen in range(4):
                cs = candidates(c.root, ivs, bass, rotate, low - 12 * widen, high + 12 * widen)
                if cs:
                    break
            cands.append(cs or [tuple(sorted(60 + (c.root + i - 60) % 12 for i in ivs))])
        voiced = lead(cands, center, rotate)
        if cfg["bass_octave"]:
            voiced = [(min(v) - 12,) + v if min(v) >= 12 else v for v in voiced]

        # the time: a chord length, then the progression until the pattern is full
        t = self.timing(chords, seq)
        m, total, u, q = t["meter"], t["total"], t["u"], t["q"]

        events = []
        at, k, cycles = Fraction(0), 0, 0
        while at < total:
            c, v = chords[k], voiced[k]
            span = min(q(c.units * u), total - at)
            hits = [(at, span)]
            if cfg["rhythm"] == "every beat":
                beat = q(m.beat)
                hits = [(at + j * beat, min(beat, span - j * beat)) for j in range(-(-span // beat))]
            for start, length in hits:
                events.append(Event(start, min(length, q(length * Fraction(cfg["legato"]))),
                                    [Note(p, cfg["velocity"]) for p in v]))
            at += span
            k += 1
            if k == len(chords):
                k, cycles = 0, cycles + 1
                if not cfg["repeat"]:
                    break
        seq.events = events
        nm = SC.namer(pkey)
        how = {"root position": "root position", "smooth": "smooth voice leading",
               "smooth, bass on root": "smooth voice leading over the root"}[cfg["voice_leading"]]
        times = f"{cycles} time(s)" + (" and part" if k else "")
        summary = [f"{name}: {'-'.join(names)} in "
                   f"{SC.key_name(pkey)}",
                   f"{len(events)} chord(s), {length_text(u, m)}"
                   + (", struck on every beat" if cfg["rhythm"] == "every beat" else "")
                   + f"; the progression {times}; {cfg['voicing']}, {how}"]
        summary += [f"{voiced_name(c, v, tl, tonic, steps, cfg['voicing'], pkey)}: {' '.join(nm(p) for p in v)}"
                    for c, v in list(zip(chords, voiced))[:16]]
        return GenResult(seq, summary, scale_note, pkey)
