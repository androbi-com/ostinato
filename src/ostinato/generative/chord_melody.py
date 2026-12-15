"""A melody that fits the chords of another track (or of a progression), in the track's key.

A constrained Markov chain (music/markov.py) over the notes of the key within the register (and the chord tones
outside it, e.g. the leading tone of V7 in minor): its transitions are the melodic style (weights by interval,
tempered by `variety`); each note's weight at each place says how it fits there: a chord tone, a scale tone on a beat
or between beats, a note outside the key, near the middle of the register or not. Hard: the first note is a chord tone,
the last one as `ending` says. Then a draw from exactly that distribution (`sample`), or the most likely melody
(`best`). The rhythm is chosen first (`rhythm`): the track's own, or quarters, eighths, a mix, or one that follows the
harmony track's (music/align.py: its important hits shared, as many as `match` says, `extra_notes` more a bar
together with it or in its rests, `feel`).

The chords: those sounding at each note's start on the harmony track (music/harmony.py; its pattern loops under the
melody), or those chord_progression would write for a progression over the melody's length (harmony: one of its
progressions by name, or "custom": the roman numerals in `progression`).

repeat_part (its own algorithm, the same reading of the chords and the key): a part of the track's own melody (steps
repeat_from..repeat_to) played again at repeat_at, adapted to the chords there. Its rhythm is copied; each note's role on its chord (a chord tone: root, third, fifth, seventh;
else so many scale steps from the nearest chord tone) gives the note with the same role on the new chord (`adapt`).
The chain then pulls each note towards that goal (phi) and each move towards the original's interval (per-position
transitions), both as tight as `fidelity` says (1: exactly the goals).
"""
from __future__ import annotations

import bisect
import copy
import math
from fractions import Fraction

from ..model import Event, Key, Note, Sequence
from ..music import align as AL
from ..music import harmony as HM
from ..music import markov as MK
from ..music import meter as MT
from ..music import scales as SC
from .base import REGISTRY, GenContext, GenResult, Generator, fit_lengths, pattern_size, register, resolve_scale

REGISTERS = {"low": (45, 69), "middle": (57, 81), "high": (64, 88)}
# weight of a melodic interval (semitones, either way) by style; one not listed: OTHER; beyond an octave: none
STYLES = {
    "smooth": {0: 0.25, 1: 1.0, 2: 1.0, 3: 0.35, 4: 0.3, 5: 0.15, 7: 0.08, 12: 0.02},
    "singable": {0: 0.3, 1: 0.9, 2: 1.0, 3: 0.7, 4: 0.6, 5: 0.4, 7: 0.3, 8: 0.1, 9: 0.1, 12: 0.08},
    "wide": {0: 0.2, 1: 0.6, 2: 0.7, 3: 0.7, 4: 0.7, 5: 0.6, 7: 0.6, 8: 0.3, 9: 0.3, 12: 0.3},
}
OTHER = 0.03
CHOICES = {"rhythm": ("eighths", "quarters", "mixed", "keep", "follow"),
           "match": tuple(AL.MATCH), "feel": AL.FEELS, "style": ("singable", "smooth", "wide"),
           "register": ("middle", "low", "high", "custom"), "ending": ("tonic", "chord tone", "free"),
           "method": ("sample", "best")}


def progression_names() -> list[str]:
    """The progressions chord_progression knows by name (its table, the user's included)."""
    table = REGISTRY["chord_progression"].load_config().values["progressions"]
    return [k for k in table if not k.startswith("_")]


class HarmonyChoices:
    """For an algorithm whose chords come from `harmony`: auto, a track, one of chord_progression's progressions by
    name, or "custom" (the roman numerals in `progression`): the choice "#progression" in its _ui is those names."""

    @classmethod
    def defaults(cls) -> dict:
        d = super().defaults()
        for k, c in d.get("_ui", {}).get("choices", {}).items():
            if "#progression" in c:
                i = c.index("#progression")
                c[i:i + 1] = progression_names()
        return d


def check_harmony(cfg: dict, notes: list[str]) -> None:
    """harmony: auto / a track number / a progression's name / custom. Also taken: "progression" (as before: the name
    or the numerals in `progression`), and roman numerals written out (custom)."""
    h = cfg["harmony"]
    if (isinstance(h, int) and not isinstance(h, bool) and h >= 1) or h in ("auto", "custom"):
        return
    names = progression_names()
    if h == "progression":
        p = cfg["progression"]
        cfg["harmony"] = p if p in names else "custom"
    elif isinstance(h, str) and h in names:
        return
    elif isinstance(h, str) and h.strip():
        cfg["harmony"], cfg["progression"] = "custom", h
    else:
        notes.append(f"harmony: {h!r} is not auto / a track number / a progression / custom, using auto")
        cfg["harmony"] = "auto"


# a chord tone's function by its interval above the root (a sixth takes the seventh's place, as in C6)
FUNCTION = {0: "root", 1: "ninth", 2: "ninth", 3: "third", 4: "third", 5: "fourth", 6: "fifth", 7: "fifth", 8: "fifth",
            9: "seventh", 10: "seventh", 11: "seventh"}


def nearest(pitch: int, pcs, prefer_up: bool = True) -> int:
    """The pitch nearest `pitch` whose pitch class is one of `pcs` (a tie: up)."""
    best = None
    for pc in pcs:
        below = pitch - (pitch - pc) % 12
        for q in (below, below + 12):
            key = (abs(q - pitch), (q < pitch) if prefer_up else (q > pitch))
            if best is None or key < best[0]:
                best = (key, q)
    return best[1]


def scale_step(scale: list[int], pitch: int, d: int) -> int:
    """`d` steps of `scale` (sorted pitches) from `pitch` (not in it: from where it would be)."""
    if d == 0:
        return pitch
    i = bisect.bisect_left(scale, pitch)
    on = i < len(scale) and scale[i] == pitch
    j = i + d if on or d < 0 else i + d - 1
    j = max(0, min(len(scale) - 1, j))
    return scale[j]


def steps_between(scale: list[int], a: int, b: int) -> int | None:
    """Scale steps from a to b, both in the scale; None when one is not."""
    i, j = bisect.bisect_left(scale, a), bisect.bisect_left(scale, b)
    if i >= len(scale) or j >= len(scale) or scale[i] != a or scale[j] != b:
        return None
    return j - i


def adapt(pitch: int, was: HM.Chord | None, now: HM.Chord | None, scale: list[int]) -> int:
    """The note playing on `now` the role `pitch` played on `was`: the same chord function nearby, or as many scale
    steps from it as the note was from its chord tone."""
    if was is None or now is None or was.root is None or now.root is None:
        return pitch
    if pitch % 12 in was.pcs:
        ref, d, off = pitch, 0, 0
    else:
        ref = nearest(pitch, was.pcs, prefer_up=False)
        d, off = steps_between(scale, ref, pitch), pitch - ref
    f = FUNCTION[(ref - was.root) % 12]
    pcs = [pc for pc in now.pcs if FUNCTION[(pc - now.root) % 12] == f] or list(now.pcs)
    target = nearest(ref, pcs)
    if d is None:  # (a note outside the key: the same distance in semitones)
        return max(0, min(127, target + off))
    return max(0, min(127, scale_step(scale, target, d)))


def interval_weight(style: str, d: int) -> float:
    d = abs(d)
    if d > 12:
        return 0.0
    return STYLES[style].get(d, OTHER)


class NoHarmony(ValueError):
    pass


class TooShort(ValueError):
    def __init__(self, steps: int):
        super().__init__(f"needs {steps} steps")
        self.steps = steps


@register
class ChordMelody(HarmonyChoices, Generator):
    name = "chord_melody"
    description = ("Replaces the sequence with a melody that fits the chords of another track (or of a progression) "
                   "in the track's key: chord tones on the beats, scale tones between them, in a singable line.")
    kinds = ("melodic", "chords")
    order = 1
    initializes = True
    asks = ("harmony", "progression", "rhythm", "match", "feel", "extra_notes", "style", "register", "ending", "method")
    knobs = ("harmony", "style", "register", "ending", "rhythm", "match", "feel", "extra_notes", "method")

    @classmethod
    def check(cls, cfg: dict, notes: list[str]) -> dict:
        for k, choices in CHOICES.items():
            if cfg[k] not in choices:
                notes.append(f"{k}: {cfg[k]!r} is not one of {', '.join(choices)}; using {choices[0]}")
                cfg[k] = choices[0]
        check_harmony(cfg, notes)
        src = cfg["scale_source"]
        if not (src in ("own", "auto") or (isinstance(src, int) and not isinstance(src, bool) and src >= 1)):
            notes.append(f"scale_source: {src!r} is not own / auto / a track number, using auto")
            cfg["scale_source"] = "auto"
        cfg["density"] = max(0.0, min(1.0, float(cfg["density"])))
        cfg["extra_notes"] = max(0, min(16, int(cfg["extra_notes"])))
        cfg["variety"] = max(0.25, min(4.0, float(cfg["variety"])))
        cfg["legato"] = max(0.05, min(1.0, float(cfg["legato"])))
        cfg["velocity"] = max(1, min(127, int(cfg["velocity"])))
        for k in cfg["weights"]:
            cfg["weights"][k] = max(0.0, float(cfg["weights"][k]))
        r = cfg["note_range"]
        for k in ("low", "high"):
            r[k] = max(0, min(127, int(r[k])))
        if r["low"] > r["high"]:
            r["low"], r["high"] = r["high"], r["low"]
            notes.append("note_range: low and high were reversed, swapped")
        return cfg

    # ---------------------------------------------------------- the parts of a run
    def harmony_track(self, ctx: GenContext) -> tuple[int, Sequence] | None:
        """The track the chords come from and its pattern (None: a progression). NoHarmony when there is none."""
        self.chords(ctx)
        return self._from

    def chords(self, ctx: GenContext) -> tuple[list[HM.Chord | None], str, int | None]:
        """-> (the chord at each step of the melody, where they come from, the harmony's length in the melody's
        steps (None: it fits by itself)). NoHarmony when there are none."""
        cfg, seq = self.cfg, ctx.seq
        step, steps = self._grid(seq)
        h = cfg["harmony"]
        self._from = None
        if isinstance(h, str) and h != "auto":  # (a progression: by name, or the custom one)
            text = cfg["progression"] if h == "custom" else h
            return self._progression_chords(ctx, text), f"the progression {text}", None
        numbers = [h] if isinstance(h, int) else sorted(ctx.tracks)
        if isinstance(h, int) and h not in ctx.tracks:
            raise NoHarmony(f"harmony: there is no other track {h}" + (" (it is this one)" if h == ctx.track else ""))
        for t in numbers:
            other = ctx.tracks[t]
            if other.kind == "drums":
                if isinstance(h, int):
                    raise NoHarmony(f"track {t} is a drum track: choose a track with chords")
                continue
            ch = HM.chords_by_step(other, step, steps)
            if any(ch):
                self._from = (t, other)
                cycle = other.length / step
                return ch, f"track {t}", int(cycle) if cycle.denominator == 1 else None
            if isinstance(h, int):
                raise NoHarmony(f"track {t} has no chords (two or more notes together): choose another track, or "
                                "a progression as the harmony")
        raise NoHarmony("no other track has chords: put chords on one (e.g. chord_progression), or choose a "
                        "progression as the harmony")

    def _progression_chords(self, ctx: GenContext, name: str) -> list[HM.Chord | None]:
        """The chords chord_progression writes for the progression (a name in its table, or roman numerals) over this
        pattern (triads, chord length auto)."""
        cp = REGISTRY["chord_progression"]
        conf = cp.load_config({"progression": name, "voicing": "triad", "chord_length": "auto", "repeat": True,
                               "rhythm": "held"})
        if conf.values["progression"] != name:  # (neither a name in its table nor roman numerals)
            raise NoHarmony(next((n for n in conf.notes if n.startswith("chord_progression.progression") or
                                  n.startswith("progression")), f"progression: {name!r} is not a progression"))
        gen = cp(conf.values)
        try:
            gen.progression()
        except ValueError as e:
            raise NoHarmony(str(e)) from None
        blank = ctx.seq.copy()
        blank.events = []
        res = gen.apply(GenContext(ctx.track, blank, ctx.key, ctx.keys, ctx.rng, 1, 16, ctx.max_steps, ctx.tracks))
        step, steps = self._grid(ctx.seq)
        return HM.chords_by_step(res.seq, step, steps)

    @staticmethod
    def _grid(seq: Sequence) -> tuple[Fraction, int]:
        step = seq.grid.step if seq.grid else Fraction(1, 4)
        steps = seq.grid.steps if seq.grid else max(1, round(seq.length / step))
        return step, steps

    def rhythm(self, ctx: GenContext) -> list[tuple[int, int]]:
        """-> (start step, steps) of each note."""
        cfg, seq = self.cfg, ctx.seq
        step, steps = self._grid(seq)
        m = MT.of(seq)
        if cfg["rhythm"] == "keep":
            starts = sorted({int(e.start / step) for e in seq.events if e.notes and not e.muted
                             and (e.start / step).denominator == 1 and e.start < seq.length})
            if not starts:
                raise NoHarmony("rhythm keep: the track has no notes; choose quarters, eighths or mixed")
            lengths = {}
            for e in seq.events:
                if e.notes and not e.muted and (e.start / step).denominator == 1:
                    k = int(e.start / step)
                    lengths[k] = max(lengths.get(k, 0), max(1, round(e.length / step)))
            return [(s, lengths[s]) for s in starts]
        if cfg["rhythm"] == "follow":
            return self.follow(ctx)
        beat = max(1, round(m.beat / step))
        half = max(1, beat // 2)
        if cfg["rhythm"] == "quarters":
            starts = list(range(0, steps, beat))
        elif cfg["rhythm"] == "eighths":
            starts = list(range(0, steps, half))
        else:  # mixed: the beats, and half beats by density
            starts = [s for s in range(0, steps, half) if s % beat == 0 or ctx.rng.random() < cfg["density"]]
        out = []
        for i, s in enumerate(starts):
            nxt = starts[i + 1] if i + 1 < len(starts) else steps
            out.append((s, max(1, round((nxt - s) * cfg["legato"]))))
        return out

    def follow(self, ctx: GenContext) -> list[tuple[int, int]]:
        """The rhythm of the harmony track, its important hits shared (music/align.py). -> (start step, steps)."""
        cfg, seq = self.cfg, ctx.seq
        src = self.harmony_track(ctx)
        if src is None:
            raise NoHarmony("rhythm follow: the chords come from a progression, not a track: choose a harmony track, "
                            "or another rhythm")
        t, guide = src
        step, steps = self._grid(seq)
        m = MT.of(seq)
        hs = AL.hits(guide, seq.length, m)
        if not hs:
            raise NoHarmony(f"rhythm follow: track {t} has no notes to follow")
        onsets, anchors = AL.rhythm(hs, seq.length, m, step, cfg["match"], cfg["feel"], cfg["extra_notes"], ctx.rng,
                                    guide)
        self._followed = AL.summary(onsets, anchors, hs) + f" of track {t}"
        starts = [int(o / step) for o in onsets]
        out = []
        for i, s in enumerate(starts):
            nxt = starts[i + 1] if i + 1 < len(starts) else steps
            out.append((s, max(1, round((nxt - s) * cfg["legato"]))))
        return out

    def _range(self) -> tuple[int, int]:
        cfg = self.cfg
        return (cfg["note_range"]["low"], cfg["note_range"]["high"]) if cfg["register"] == "custom" \
            else REGISTERS[cfg["register"]]

    def chain(self, ctx: GenContext, key: Key, notes: list[tuple[int, int]], chords: list[HM.Chord | None]
              ) -> tuple[MK.ConstrainedChain, list[int]]:
        """-> (the chain, its states: MIDI notes)."""
        cfg, w = self.cfg, self.cfg["weights"]
        low, high = self._range()
        mask = SC.key_mask(key)
        in_key = lambda p: (mask >> ((p - key.root) % 12)) & 1  # noqa: E731
        chord_pcs = set().union(*(c.pcs for c in chords if c))
        states = [p for p in range(low, high + 1) if in_key(p) or p % 12 in chord_pcs]
        if not states:
            raise NoHarmony("no note of the register belongs to the key or the chords: widen the register")
        m = MT.of(ctx.seq)
        step, _ = self._grid(ctx.seq)
        center, spread = (low + high) / 2, max(6.0, (high - low) / 2)
        phi = []
        last = len(notes) - 1
        for i, (s, _) in enumerate(notes):
            chord = chords[s] if s < len(chords) else None
            strong = ((s * step) % m.beat) == 0
            row = []
            for p in states:
                v = self._fit(p, chord, strong, in_key)
                v *= math.exp(-w["center_pull"] * ((p - center) / spread) ** 2)
                if i == 0 and chord is not None and p % 12 not in chord.pcs:
                    v = 0.0  # (hard: start on a chord tone)
                if i == last and cfg["ending"] == "tonic" and p % 12 != key.root % 12:
                    v = 0.0
                if i == last and cfg["ending"] == "chord tone" and chord is not None and p % 12 not in chord.pcs:
                    v = 0.0
                row.append(v)
            phi.append(row)
        trans = MK.tempered([[interval_weight(cfg["style"], b - a) for b in states] for a in states], cfg["variety"])
        return MK.ConstrainedChain([1.0] * len(states), trans, phi), states

    def _fit(self, p: int, chord: HM.Chord | None, strong: bool, in_key) -> float:
        """How a note fits its place: a chord tone, a scale tone on a beat or between beats, a note outside the key."""
        w = self.cfg["weights"]
        if chord is not None and p % 12 in chord.pcs:
            return w["chord_tone"]
        if in_key(p):
            return w["scale_tone_strong"] if strong else w["scale_tone_weak"]
        return w["outside"]

    # ---------------------------------------------------------- repeat_part's (below)
    def part(self, ctx: GenContext) -> tuple[int, int, int, list[Event]]:
        """-> (the part's first step, its steps, the step it is repeated at (0-based), its notes: the events that
        start in it). NoHarmony when it cannot be repeated."""
        cfg, seq = self.cfg, ctx.seq
        step, steps = self._grid(seq)
        s0, n = cfg["repeat_from"] - 1, cfg["repeat_to"] - cfg["repeat_from"] + 1
        t0 = cfg["repeat_at"] - 1 if cfg["repeat_at"] else s0 + n
        if s0 >= steps:
            raise NoHarmony(f"repeat: the pattern has {steps} steps, the part starts at step {s0 + 1}")
        n = min(n, steps - s0)
        if t0 < s0 + n and s0 < t0 + n:
            raise NoHarmony(f"repeat: steps {s0 + 1}-{s0 + n} cannot be repeated at step {t0 + 1}: the two overlap")
        a, b = s0 * step, (s0 + n) * step
        events = sorted((e for e in seq.events if e.notes and not e.muted and a <= e.start < b), key=lambda e: e.start)
        if not events:
            raise NoHarmony(f"repeat: steps {s0 + 1}-{s0 + n} have no notes to repeat")
        return s0, n, t0, events

    def repeat_chain(self, ctx: GenContext, key: Key, source: list[int], goals: list[int],
                     chords: list[HM.Chord | None], at: list[int]) -> tuple[MK.ConstrainedChain, list[int]]:
        """The chain of the repeated part: near the goals and moving as the source did, as tightly as `fidelity`."""
        cfg = self.cfg
        fid = cfg["fidelity"]
        loose = 1.0 - fid
        mask = SC.key_mask(key)
        in_key = lambda p: (mask >> ((p - key.root) % 12)) & 1  # noqa: E731
        low, high = max(0, min(source + goals) - 7), min(127, max(source + goals) + 7)
        chord_pcs = set().union(*(c.pcs for c in chords if c))
        states = sorted({p for p in range(low, high + 1) if in_key(p) or p % 12 in chord_pcs} | set(goals))
        m = MT.of(ctx.seq)
        step, _ = self._grid(ctx.seq)
        sigma = 0.6 + 3.0 * loose
        phi = []
        for i, g in enumerate(goals):
            s = at[i]
            chord = chords[s] if s < len(chords) else None
            strong = ((s * step) % m.beat) == 0
            if fid >= 0.999:
                phi.append([1.0 if p == g else 0.0 for p in states])
                continue
            phi.append([math.exp(-0.5 * ((p - g) / sigma) ** 2) * max(1e-3, self._fit(p, chord, strong, in_key)) ** loose
                        for p in states])
        tau = 0.75 + 3.0 * loose
        cache: dict[int, list[list[float]]] = {}

        def into(i: int):
            want = source[i] - source[i - 1]
            if want not in cache:
                rows = [[math.exp(-0.5 * (((b - a) - want) / tau) ** 2)
                         * max(0.01, interval_weight(cfg["style"], b - a)) ** loose for b in states] for a in states]
                cache[want] = MK.tempered(rows, cfg["variety"])
            return cache[want]

        return MK.ConstrainedChain([1.0] * len(states), into, phi), states

    def repeat(self, ctx: GenContext) -> tuple[dict, list[HM.Chord | None], str]:
        """Everything a repeat needs, before the chain is run: -> (the parts, the chords, where they come from)."""
        step, _ = self._grid(ctx.seq)
        s0, n, t0, events = self.part(ctx)
        _, steps = self._grid(ctx.seq)
        if t0 + n > steps:
            raise TooShort(t0 + n)
        chords, source, _ = self.chords(ctx)
        key, scale_note = self.key_of(ctx)
        mask = SC.key_mask(key)
        scale = [p for p in range(128) if (mask >> ((p - key.root) % 12)) & 1]
        shift = t0 - s0
        src = [max(x.pitch for x in e.notes) for e in events]
        at = [int(e.start / step) for e in events]
        goals = [adapt(p, chords[s], chords[s + shift], scale) for p, s in zip(src, at)]
        return {"s0": s0, "n": n, "t0": t0, "events": events, "source": src, "goals": goals,
                "at": [s + shift for s in at], "key": key, "scale_note": scale_note}, chords, source

    def _repeat_text(self, r: dict, chords, source: str) -> str:
        key = r["key"]
        part = HM.segments(chords[r["t0"]:r["t0"] + r["n"]])
        names = "-".join(c.name(key) if c else "—" for _, _, c in part)
        return (f"repeat steps {r['s0'] + 1}-{r['s0'] + r['n']} at {r['t0'] + 1}-{r['t0'] + r['n']}, over {source} "
                f"({names}): {len(r['events'])} notes, fidelity {self.cfg['fidelity']:g}")

    def _apply_repeat(self, ctx: GenContext) -> GenResult:
        cfg, seq = self.cfg, ctx.seq
        step, _ = self._grid(seq)
        try:
            r, chords, source = self.repeat(ctx)
            chain, states = self.repeat_chain(ctx, r["key"], r["source"], r["goals"], chords, r["at"])
            picked = chain.best() if cfg["method"] == "best" else chain.sample(ctx.rng)
        except TooShort as e:
            return GenResult(seq, [f"repeat: the part needs {e.steps} steps; the pattern has {self._grid(seq)[1]}"])
        except NoHarmony as e:
            return GenResult(seq, [str(e)])
        except MK.Unsatisfiable as e:
            return GenResult(seq, [f"repeat: no melody fits from note {e.position + 1}: lower the fidelity"])
        pitches = [states[k] for k in picked]
        a, b = r["t0"] * step, (r["t0"] + r["n"]) * step
        shift = (r["t0"] - r["s0"]) * step
        kept = []
        for e in seq.events:
            if a <= e.start < b:
                continue
            if e.start < a < e.end:  # (a note held into the part: up to it)
                e = copy.deepcopy(e)
                e.length = a - e.start
            kept.append(e)
        new = []
        for e, p in zip(r["events"], pitches):
            ne = copy.deepcopy(e)
            delta = p - max(x.pitch for x in e.notes)
            for x in ne.notes:
                x.pitch = max(0, min(127, x.pitch + delta))
            ne.start = e.start + shift
            ne.length = min(e.length, b - ne.start)
            new.append(ne)
        seq.events = sorted(kept + new, key=lambda e: e.start)
        key = r["key"]
        nm = SC.namer(key)
        same = sum(1 for p, g in zip(pitches, r["goals"]) if p == g)
        fit = sum(1 for p, s in zip(pitches, r["at"]) if chords[s] and p % 12 in chords[s].pcs)
        summary = [self._repeat_text(r, chords, source) + (", the most likely" if cfg["method"] == "best" else ""),
                   f"{same} of {len(pitches)} as adapted, {fit} on chord tones",
                   "was: " + " ".join(nm(p) for p in r["source"][:24]) + (" ..." if len(pitches) > 24 else ""),
                   "now: " + " ".join(nm(p) for p in pitches[:24]) + (" ..." if len(pitches) > 24 else "")]
        return GenResult(seq, summary, r["scale_note"], key)

    def _plan_repeat(self, ctx: GenContext) -> dict:
        try:
            r, chords, source = self.repeat(ctx)
            chain, _ = self.repeat_chain(ctx, r["key"], r["source"], r["goals"], chords, r["at"])
            chain.backward()
        except TooShort as e:
            step, steps = self._grid(ctx.seq)
            ok = ctx.max_steps is None or e.steps <= ctx.max_steps
            lengths = [{"steps": e.steps, "text": pattern_size(e.steps, step, MT.of(ctx.seq))}] if ok else []
            return {"fits": False, "lengths": lengths,
                    "text": f"the repeat needs {e.steps} steps; the pattern has {steps}" +
                            ("" if ok else f" (this device: at most {ctx.max_steps})")}
        except NoHarmony as e:
            return {"error": str(e)}
        except MK.Unsatisfiable as e:
            return {"error": f"repeat: no melody fits from note {e.position + 1}: lower the fidelity"}
        return {"text": self._repeat_text(r, chords, source), "fits": True, "lengths": []}

    def key_of(self, ctx: GenContext) -> tuple[Key, str]:
        key, note = resolve_scale(ctx, self.cfg["scale_source"], "chromatic")
        if key.scale == "chromatic" and ctx.key is not None:  # (no scale: every note, the track's root the tonic)
            key = Key(ctx.key.root % 12, "chromatic")
        return key, note

    # ---------------------------------------------------------- plan and run
    def plan(self, ctx: GenContext) -> dict:
        try:
            chords, source, cycle = self.chords(ctx)
            notes = self.rhythm(ctx)
            key, _ = self.key_of(ctx)
            chain, _ = self.chain(ctx, key, notes, chords)
            chain.backward()
        except NoHarmony as e:
            return {"error": str(e)}
        except MK.Unsatisfiable as e:
            return {"error": self._why(e, notes)}
        step, steps = self._grid(ctx.seq)
        names = "-".join(c.name(key) if c else "—" for _, _, c in HM.segments(chords))
        rh = f"following track {self._from[0]}'s rhythm ({self.cfg['match']}, {self.cfg['feel']})" \
            if self.cfg["rhythm"] == "follow" else self.cfg["rhythm"]
        text = f"over {source} ({names}): {'about ' if self.cfg['rhythm'] in ('mixed', 'follow') else ''}{len(notes)} notes, {rh}; ends: {self.cfg['ending']}"
        if cycle is None:
            return {"text": text, "fits": True, "lengths": []}
        fit = fit_lengths(steps, cycle, step, MT.of(ctx.seq), ctx.max_steps)
        fit["text"] = text + "; " + (f"its chords {cycle} steps long: " + fit["text"])
        return fit

    def _why(self, e: MK.Unsatisfiable, notes) -> str:
        if e.position == 0 or e.position >= len(notes) - 1:
            what = "the first note (a chord tone)" if e.position == 0 else f"the ending ({self.cfg['ending']})"
            return f"no melody can meet {what} within the register: widen the register or change the ending"
        return f"no melody fits from note {e.position + 1}: widen the register or choose another style"

    def apply(self, ctx: GenContext) -> GenResult:
        cfg, seq = self.cfg, ctx.seq
        try:
            chords, source, _ = self.chords(ctx)
            notes = self.rhythm(ctx)
            key, scale_note = self.key_of(ctx)
            chain, states = self.chain(ctx, key, notes, chords)
            picked = chain.best() if cfg["method"] == "best" else chain.sample(ctx.rng)
        except NoHarmony as e:
            return GenResult(seq, [str(e)])
        except MK.Unsatisfiable as e:
            return GenResult(seq, [self._why(e, notes)])
        step, _ = self._grid(seq)
        pitches = [states[k] for k in picked]
        seq.events = [Event(s * step, n * step, [Note(p, cfg["velocity"])]) for (s, n), p in zip(notes, pitches)]
        nm = SC.namer(key)
        names = "-".join(c.name(key) if c else "—" for _, _, c in HM.segments(chords))
        fit = sum(1 for (s, _), p in zip(notes, pitches) if chords[s] and p % 12 in chords[s].pcs)
        rh = f"following track {self._from[0]}'s rhythm" if cfg["rhythm"] == "follow" else cfg["rhythm"]
        summary = [f"melody over {source} ({names}): {len(pitches)} notes, {rh}, {cfg['style']}"
                   + (", the most likely" if cfg["method"] == "best" else ""),
                   *([self._followed] if cfg["rhythm"] == "follow" else []),
                   f"{fit} of {len(pitches)} on chord tones; range {nm(min(pitches))}-{nm(max(pitches))}; "
                   f"ends on {nm(pitches[-1])}",
                   " ".join(nm(p) for p in pitches[:32]) + (" ..." if len(pitches) > 32 else "")]
        return GenResult(seq, summary, scale_note, key)


@register
class RepeatPart(ChordMelody):
    """A part of the track's own melody played again elsewhere, adapted to the chords there (see the module's doc)."""
    name = "repeat_part"
    description = ("Plays a part of the track's own melody again elsewhere in the pattern, adapted to the chords there "
                   "(of another track, or of a progression): the rhythm and the shape kept, as closely as fidelity "
                   "says.")
    kinds = ("melodic", "chords")
    order = 3
    initializes = False
    asks = ("repeat_from", "repeat_to", "repeat_at", "fidelity", "harmony", "progression", "style", "method")
    knobs = ("repeat_from", "repeat_to", "repeat_at", "fidelity", "harmony", "style", "method")

    @classmethod
    def check(cls, cfg: dict, notes: list[str]) -> dict:
        for k in ("style", "method"):
            if cfg[k] not in CHOICES[k]:
                notes.append(f"{k}: {cfg[k]!r} is not one of {', '.join(CHOICES[k])}; using {CHOICES[k][0]}")
                cfg[k] = CHOICES[k][0]
        check_harmony(cfg, notes)
        src = cfg["scale_source"]
        if not (src in ("own", "auto") or (isinstance(src, int) and not isinstance(src, bool) and src >= 1)):
            notes.append(f"scale_source: {src!r} is not own / auto / a track number, using auto")
            cfg["scale_source"] = "auto"
        cfg["fidelity"] = max(0.0, min(1.0, float(cfg["fidelity"])))
        cfg["repeat_from"] = max(1, int(cfg["repeat_from"]))
        cfg["repeat_to"] = max(1, int(cfg["repeat_to"]))
        cfg["repeat_at"] = max(0, int(cfg["repeat_at"]))
        if cfg["repeat_to"] < cfg["repeat_from"]:
            cfg["repeat_from"], cfg["repeat_to"] = cfg["repeat_to"], cfg["repeat_from"]
            notes.append("repeat_from / repeat_to were reversed, swapped")
        cfg["variety"] = max(0.25, min(4.0, float(cfg["variety"])))
        for k in cfg["weights"]:
            cfg["weights"][k] = max(0.0, float(cfg["weights"][k]))
        return cfg

    def plan(self, ctx: GenContext) -> dict:
        return self._plan_repeat(ctx)

    def apply(self, ctx: GenContext) -> GenResult:
        return self._apply_repeat(ctx)
