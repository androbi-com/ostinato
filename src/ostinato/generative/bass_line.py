"""bass_line: a bass line over the chords of another track (or of a progression), in the track's key.

As chord_melody (the chords from music/harmony.py; the key; a constrained Markov chain, music/markov.py, sampled
exactly), with a bass's own weights:
- each note's weight by its role on the chord sounding there (root, fifth, third, seventh, another scale tone, a note
  outside the key) and its place: the first note of a chord (the root, nearly always), another strong beat (root or
  fifth), a weak place (any chord tone, scale steps), and the note before a chord change, the approach: a half step
  below or above the next root (`approach` "chromatic"), a scale step to it ("diatonic"), its fifth, or the root
  itself early (an anticipation). The line loops: its last note approaches the first chord;
- the moves by `style`: repeated notes and octaves (roots), fifths and fourths (root-fifth), steps (walking), octave
  pops (funk); into a chord change after an approach, the half and whole steps (and fifths) are favoured, so the
  approach leads where it points;
- a low register (`register`);
- the rhythm (`rhythm`): the style's own pattern (roots: eighths; root-fifth: beats 1 and 3 with a pickup; walking:
  every beat; funk: sixteenths, syncopated, with dead notes), or one that follows the chords' track or the kick of a
  drum track (music/align.py: their important hits shared, as many as `match` says, `extra_notes` more a bar);
  `repeat` "1 bar" / "2 bars": that rhythm in every bar, the notes following the chords.
"""
from __future__ import annotations

import math
from fractions import Fraction

from ..model import Event, Key, Note, Sequence
from ..music import align as AL
from ..music import harmony as HM
from ..music import markov as MK
from ..music import meter as MT
from ..music import scales as SC
from .base import GenContext, GenResult, Generator, register, weighted_choice
from .chord_melody import ChordMelody, HarmonyChoices, NoHarmony, check_harmony
from .rhythm_reshaper import S16, RhythmReshaper, slot_weight

ROLES = ("root", "fifth", "third", "seventh", "scale", "outside")
# a note's weight by its role and place, per style (the approach: see APPROACH)
PLACES = {
    "roots": {"change": (1.0, 0.1, 0.05, 0.0, 0.0, 0.0), "strong": (1.0, 0.25, 0.1, 0.02, 0.02, 0.0),
              "weak": (0.9, 0.25, 0.1, 0.05, 0.05, 0.0)},
    "root-fifth": {"change": (1.0, 0.1, 0.05, 0.0, 0.0, 0.0), "strong": (0.5, 0.8, 0.15, 0.05, 0.02, 0.0),
                   "weak": (0.4, 0.6, 0.3, 0.1, 0.15, 0.02)},
    "walking": {"change": (1.0, 0.1, 0.05, 0.02, 0.01, 0.0), "strong": (0.5, 0.5, 0.5, 0.3, 0.15, 0.01),
                "weak": (0.3, 0.4, 0.45, 0.35, 0.4, 0.08)},
    "funk": {"change": (1.0, 0.1, 0.05, 0.02, 0.0, 0.0), "strong": (0.8, 0.5, 0.15, 0.25, 0.05, 0.0),
             "weak": (0.6, 0.45, 0.15, 0.35, 0.2, 0.05)},
}
# the moves (semitones, either way) by style; one not listed: OTHER; beyond an octave: none
MOVES = {
    "roots": {0: 1.0, 12: 0.5, 7: 0.25, 5: 0.25, 2: 0.15, 1: 0.1},
    "root-fifth": {7: 1.0, 5: 1.0, 0: 0.3, 12: 0.4, 2: 0.3, 1: 0.2, 3: 0.2, 4: 0.2},
    "walking": {1: 0.9, 2: 1.0, 3: 0.6, 4: 0.6, 5: 0.5, 7: 0.4, 12: 0.2, 0: 0.05},
    "funk": {12: 1.0, 0: 0.6, 7: 0.5, 5: 0.5, 10: 0.4, 2: 0.4, 1: 0.3, 3: 0.3},
}
OTHER = 0.03
# the note before a chord change, by how it leads to the next root: (half step, scale step, its fifth, the root early)
APPROACH = {"chromatic": (1.0, 0.35, 0.3, 0.2), "diatonic": (0.15, 1.0, 0.4, 0.25), "mixed": (0.7, 0.7, 0.4, 0.25),
            "none": None}
INTO = {1: 3.0, 2: 2.0, 5: 1.5, 7: 1.5}  # (moves into a change after an approach, favoured that much; others: 0.4)
LEGATO = {"roots": 0.8, "root-fifth": 0.9, "walking": 0.95, "funk": 0.5}
REGISTERS = {"standard": (28, 50), "low": (28, 45), "high": (33, 57), "5-string": (23, 48)}
KICKS = {35, 36}
CHOICES = {"style": tuple(PLACES), "rhythm": ("style", "follow chords", "follow kick"),
           "approach": tuple(APPROACH), "register": (*REGISTERS, "custom"), "repeat": ("1 bar", "2 bars", "none"),
           "match": tuple(AL.MATCH)}


def role(p: int, chord: HM.Chord | None, root: int | None, in_key) -> int:
    """The index in ROLES of a note on a chord (its root: `root`, the chord's or its bass)."""
    if chord is not None and root is not None and p % 12 in chord.pcs:
        iv = (p - root) % 12
        if iv == 0:
            return 0
        if iv in (6, 7, 8) and (iv == 7 or (root + 7) % 12 not in chord.pcs):
            return 1
        if iv in (3, 4):
            return 2
        if iv in (9, 10, 11):
            return 3
    return 4 if in_key(p) else 5


@register
class BassLine(HarmonyChoices, Generator):
    name = "bass_line"
    description = ("Replaces the sequence with a bass line over the chords of another track (or of a progression): "
                   "roots on the changes, fifths, approaches to the next chord; roots, root-fifth, walking or funk.")
    kinds = ("melodic",)
    order = 2
    initializes = True
    asks = ("harmony", "progression", "style", "approach", "register", "rhythm", "guide", "match", "extra_notes",
            "repeat")
    knobs = ("harmony", "style", "approach", "register", "rhythm", "guide", "match", "extra_notes", "repeat")

    @classmethod
    def check(cls, cfg: dict, notes: list[str]) -> dict:
        for k, choices in CHOICES.items():
            if cfg[k] not in choices:
                notes.append(f"{k}: {cfg[k]!r} is not one of {', '.join(choices)}; using {choices[0]}")
                cfg[k] = choices[0]
        check_harmony(cfg, notes)
        for k, also in (("guide", ("auto",)), ("scale_source", ("own", "auto"))):
            v = cfg[k]
            if not (v in also or (isinstance(v, int) and not isinstance(v, bool) and v >= 1)):
                notes.append(f"{k}: {v!r} is not {' / '.join(also)} / a track number, using {also[0]}")
                cfg[k] = also[0]
        cfg["extra_notes"] = max(0, min(16, int(cfg["extra_notes"])))
        cfg["dead_notes"] = max(0.0, min(1.0, float(cfg["dead_notes"])))
        cfg["variety"] = max(0.25, min(4.0, float(cfg["variety"])))
        cfg["velocity"] = max(1, min(127, int(cfg["velocity"])))
        cfg["inversions"] = bool(cfg["inversions"])
        r = cfg["note_range"]
        for k in ("low", "high"):
            r[k] = max(0, min(127, int(r[k])))
        if r["low"] > r["high"]:
            r["low"], r["high"] = r["high"], r["low"]
            notes.append("note_range: low and high were reversed, swapped")
        return cfg

    # ---------------------------------------------------------- the parts of a run
    def helper(self) -> ChordMelody:
        """chord_melody's reading of the chords and the key (its options for them: this one's)."""
        c = self.cfg
        return ChordMelody({"harmony": c["harmony"], "progression": c["progression"], "scale_source": c["scale_source"]})

    def _range(self) -> tuple[int, int]:
        c = self.cfg
        return (c["note_range"]["low"], c["note_range"]["high"]) if c["register"] == "custom" \
            else REGISTERS[c["register"]]

    def grid(self, ctx: GenContext, seq: Sequence) -> tuple[Fraction, int, str]:
        """The step for the line: 1/16 for funk and a followed rhythm, when the pattern's step is coarser (and the
        device has the steps). -> (step, steps, a note about it)."""
        why = ""
        if self.cfg["style"] == "funk" or self.cfg["rhythm"] != "style":
            g, why = RhythmReshaper.grid(seq, ctx.max_steps)
            if g is not None:
                seq.grid = g
        step, steps = ChordMelody._grid(seq)
        return step, steps, why

    def guide(self, ctx: GenContext, helper: ChordMelody) -> tuple[int, Sequence]:
        """The track the rhythm follows (only its kicks, following the kick)."""
        c, g = self.cfg, self.cfg["guide"]
        if c["rhythm"] == "follow chords":
            if g == "auto":
                src = helper.harmony_track(ctx)
                if src is None:
                    raise NoHarmony("rhythm follow chords: the chords come from a progression: choose a guide track")
                return src
        if g != "auto":
            if g == ctx.track or g not in ctx.tracks:
                raise NoHarmony(f"guide: there is no other track {g}" + (" (it is this one)" if g == ctx.track else ""))
            src = (g, ctx.tracks[g])
        else:
            drums = [(t, s) for t, s in sorted(ctx.tracks.items()) if t != ctx.track and s.kind == "drums"
                     and s.sounding()]
            if not drums:
                raise NoHarmony("rhythm follow kick: no drum track has notes: choose a guide track")
            src = drums[0]
        if c["rhythm"] == "follow kick":
            t, s = src
            hits = [e for e in s.sounding()]
            pitches = {n.pitch for e in hits for n in e.notes}
            kick = pitches & KICKS or ({min(pitches)} if pitches else set())
            k = s.copy()
            k.events = [Event(e.start, e.length, [n for n in e.notes if n.pitch in kick], e.accent)
                        for e in hits if any(n.pitch in kick for n in e.notes)]
            if not k.events:
                raise NoHarmony(f"rhythm follow kick: track {t} has no kick")
            return t, k
        return src

    def pattern(self, ctx: GenContext, step: Fraction, steps: int, m) -> list[Fraction]:
        """The style's own onsets (beats), over the whole pattern."""
        style, length, rng = self.cfg["style"], steps * step, ctx.rng
        bar, beat = m.bar, m.beat
        half = beat / 2 if (beat / 2) % step == 0 else beat
        out = []
        n_bars = max(1, -(-length // bar))
        for b in range(n_bars):
            a = b * bar
            if style == "roots":
                out += [a + k * half for k in range(int(bar / half))]
            elif style == "walking":
                out += [a + k * beat for k in range(int(bar / beat))]
            elif style == "root-fifth":
                beats = int(bar / beat)
                for k in range(0, beats, 2 if beats % 2 == 0 else 1):
                    out.append(a + k * beat)
                    pick = a + k * beat - half  # (an eighth before it, sometimes)
                    if half < beat and pick > 0 and rng.random() < 0.5:
                        out.append(pick)
            else:  # funk: sixteenths, the one kept, syncopated
                q = max(step, S16)
                slots = [a + k * q for k in range(int(bar / q))]
                chosen = {slots[0]}
                free = slots[1:]
                ws = [slot_weight(s - a, beat, 0.6) for s in free]
                for _ in range(min(len(free), max(3, round(len(slots) * 0.4)) - 1)):
                    s = weighted_choice(rng, free, ws)
                    i = free.index(s)
                    del free[i], ws[i]
                    chosen.add(s)
                out += sorted(chosen)
        return sorted({t for t in out if 0 <= t < length})

    def rhythm(self, ctx: GenContext, helper: ChordMelody, step: Fraction, steps: int, m) -> tuple[list, str]:
        """-> ([(start step, steps)], how it was made)."""
        c, length = self.cfg, steps * step
        if c["rhythm"] == "style":
            onsets, how = self.pattern(ctx, step, steps, m), f"{c['style']} rhythm"
        else:
            t, g = self.guide(ctx, helper)
            hs = AL.hits(g, length, m)
            if not hs:
                raise NoHarmony(f"rhythm {c['rhythm']}: track {t} has no notes to follow")
            onsets, _ = AL.rhythm(hs, length, m, step, c["match"], "together", c["extra_notes"], ctx.rng, g)
            how = f"following track {t}'s " + ("kick" if c["rhythm"] == "follow kick" else "rhythm") + f" ({c['match']})"
        per = {"1 bar": 1, "2 bars": 2, "none": None}[c["repeat"]]
        if per is not None and length > per * m.bar:  # (the first bars' rhythm in every bar)
            span = per * m.bar
            first = [o for o in onsets if o < span]
            onsets = sorted({o + k * span for k in range(int(-(-length // span))) for o in first if o + k * span < length})
        starts = sorted({int(o / step) for o in onsets})
        if not starts:
            raise NoHarmony("no notes in the rhythm")
        out = []
        for i, s in enumerate(starts):
            nxt = starts[i + 1] if i + 1 < len(starts) else steps
            out.append((s, max(1, round((nxt - s) * LEGATO[c["style"]]))))
        return out, how

    def chain(self, ctx: GenContext, key: Key, notes: list, chords: list, step: Fraction, m
              ) -> tuple[MK.ConstrainedChain, list[int], list[str]]:
        """-> (the chain, its states: MIDI notes, each note's place: change / strong / weak / approach)."""
        c = self.cfg
        low, high = self._range()
        mask = SC.key_mask(key)
        in_key = lambda p: (mask >> ((p - key.root) % 12)) & 1  # noqa: E731
        states = list(range(low, high + 1))
        if not states:
            raise NoHarmony("the register is empty")

        def root_of(ch):
            if ch is None:
                return None
            if c["inversions"] and ch.bass is not None:
                return ch.bass
            return ch.root if ch.root is not None else ch.bass

        at = [chords[s] if s < len(chords) else None for s, _ in notes]
        n = len(notes)
        same = lambda a, b: a is not None and b is not None and a.pcs == b.pcs  # noqa: E731
        change = [i == 0 or not same(at[i], at[i - 1]) for i in range(n)]
        approach = APPROACH[c["approach"]]
        places = []
        total = int(ctx.seq.length / step)
        for i, (s, _) in enumerate(notes):
            nxt = (i + 1) % n
            gap = ((notes[nxt][0] - s) % total or total) * step  # (to the next note: the line loops)
            if approach and n > 1 and change[nxt] and at[nxt] is not None and gap <= m.beat                     and not (i == n - 1 and same(at[i], at[0])):
                places.append("approach")
            elif change[i]:
                places.append("change")
            else:
                places.append("strong" if (s * step) % m.beat == 0 else "weak")
        table = PLACES[c["style"]]
        center = low + (high - low) * 0.4
        spread = max(6.0, (high - low) / 2)
        phi = []
        for i, (s, _) in enumerate(notes):
            ch, r = at[i], root_of(at[i])
            row = []
            for p in states:
                if places[i] == "approach":
                    nr = root_of(at[(i + 1) % n])
                    d = (p - nr) % 12
                    half, scale, fifth, early = approach
                    v = (half if d in (1, 11) else
                         scale if d in (2, 10) and in_key(p) else
                         fifth if d == 7 else
                         early if d == 0 else
                         0.15 * table["weak"][role(p, ch, r, in_key)])
                else:
                    v = table[places[i]][role(p, ch, r, in_key)] if ch is not None else (0.5 if in_key(p) else 0.02)
                v *= math.exp(-0.5 * ((p - center) / spread) ** 2)
                if i == 0 and ch is not None and r is not None and p % 12 != r:
                    v = 0.0  # (hard: the line starts on the root)
                row.append(v)
            phi.append(row)
        moves = MOVES[c["style"]]

        def w(d: int) -> float:
            d = abs(d)
            return 0.0 if d > 12 else moves.get(d, OTHER)

        base = MK.tempered([[w(b - a) for b in states] for a in states], c["variety"])
        cache: dict = {}

        def into(i: int):  # (into a change after an approach: the steps (and fifths) onto its root favoured)
            r = root_of(at[i])
            if r not in cache:
                cache[r] = [[x * (INTO.get(abs(b - a), 0.4) if r is None or b % 12 == r else 0.3)
                             for b, x in zip(states, row)] for a, row in zip(states, base)]
            return cache[r]

        if c["style"] != "walking":
            trans = lambda i: into(i) if places[i - 1] == "approach" else base  # noqa: E731
        else:  # (walking: each chord's line mostly up or mostly down, drawn per chord)
            lean = {}
            for d in (1, -1):
                lean[d] = [[x * (1.6 if (b - a) * d > 0 else 0.5 if (b - a) * d < 0 else 1.0)
                            for b, x in zip(states, row)] for a, row in zip(states, base)]
            way, d = [], 1
            for i in range(n):
                if change[i]:
                    d = ctx.rng.choice((1, -1))
                way.append(d)
            trans = lambda i: into(i) if places[i - 1] == "approach" else lean[way[i]]  # noqa: E731
        return MK.ConstrainedChain([1.0] * len(states), trans, phi), states, places

    # ---------------------------------------------------------- plan and run
    def _prepare(self, ctx: GenContext):
        helper = self.helper()
        seq = ctx.seq
        step, steps, why = self.grid(ctx, seq)
        chords, source, _ = helper.chords(ctx)  # (on the line's grid: ctx.seq is the line)
        m = MT.of(seq)
        notes, how = self.rhythm(ctx, helper, step, steps, m)
        key, scale_note = helper.key_of(ctx)
        chain, states, places = self.chain(ctx, key, notes, chords, step, m)
        return seq, step, chords, source, notes, how, key, scale_note, chain, states, places, why

    def plan(self, ctx: GenContext) -> dict:
        try:
            seq, step, chords, source, notes, how, key, _, chain, _, places, why = self._prepare(ctx)
            chain.backward()
        except NoHarmony as e:
            return {"error": str(e)}
        except MK.Unsatisfiable:
            return {"error": "no bass line fits the register: widen it"}
        names = "-".join(ch.name(key) if ch else "—" for _, _, ch in HM.segments(chords))
        low, high = self._range()
        nm = SC.namer(key)
        return {"text": f"{self.cfg['style']} bass over {source} ({names}): {len(notes)} notes, {how}; "
                        f"{places.count('approach')} approaches ({self.cfg['approach']}); {nm(low)}-{nm(high)}"
                        + (f"; {why}" if why else "")}

    def apply(self, ctx: GenContext) -> GenResult:
        c = self.cfg
        try:
            seq, step, chords, source, notes, how, key, scale_note, chain, states, places, why = self._prepare(ctx)
            picked = chain.sample(ctx.rng)
        except NoHarmony as e:
            return GenResult(ctx.seq, [str(e)])
        except MK.Unsatisfiable:
            return GenResult(ctx.seq, ["no bass line fits the register: widen it"])
        m = MT.of(seq)
        pitches = [states[k] for k in picked]
        events = []
        for (s, n), p, pl in zip(notes, pitches, places):
            strong = (s * step) % m.beat == 0
            vel = c["velocity"] if strong or pl == "change" else max(1, round(c["velocity"] * 0.85))
            events.append(Event(s * step, n * step, [Note(p, vel)]))
        dead = 0
        if c["style"] == "funk" and c["dead_notes"]:  # (dead notes: soft and short, in the gaps)
            starts = [s for s, _ in notes]
            for i, (s, n) in enumerate(notes):
                nxt = starts[i + 1] if i + 1 < len(starts) else int(seq.length / step)
                spot = s + n
                if nxt - spot >= 1 and spot < nxt and ctx.rng.random() < c["dead_notes"]:
                    events.append(Event(spot * step, step, [Note(pitches[i], 40, "ghost")]))
                    dead += 1
        seq.events = sorted(events, key=lambda e: e.start)
        nm = SC.namer(key)
        names = "-".join(ch.name(key) if ch else "—" for _, _, ch in HM.segments(chords))
        changes = [i for i, pl in enumerate(places) if pl == "change"]
        on_root = sum(1 for i in changes if chords[notes[i][0]] is not None
                      and pitches[i] % 12 == (chords[notes[i][0]].root if chords[notes[i][0]].root is not None
                                              else pitches[i] % 12))
        aps = [i for i, pl in enumerate(places) if pl == "approach"]
        chromatic = 0
        for i in aps:
            j = (i + 1) % len(pitches)
            if abs(pitches[j] - pitches[i]) == 1 or (j == 0 and (pitches[0] - pitches[i]) % 12 in (1, 11)):
                chromatic += 1
        summary = [f"{c['style']} bass over {source} ({names}): {len(notes)} notes, {how}"
                   + (f", {dead} dead notes" if dead else ""),
                   f"{on_root} of {len(changes)} chord changes on the root; {len(aps)} approaches"
                   + (f" ({chromatic} chromatic)" if chromatic else "")
                   + f"; range {nm(min(pitches))}-{nm(max(pitches))}",
                   " ".join(nm(p) for p in pitches[:32]) + (" ..." if len(pitches) > 32 else "")]
        if why:
            summary.append(why)
        return GenResult(seq, summary, scale_note, key)
