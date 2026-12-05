"""bass_line: roots on the chord changes, approaches before them, the register, the styles' rhythms, following the
kick."""
import random
from fractions import Fraction as F

import pytest

from ostinato import generative as G
from ostinato.model import Event, Grid, Key, Note, Sequence

C = Key(0, "major")


def chords():
    """Two bars: C (1/16 hits 1 6 9 12 14), then F7."""
    evs = []
    for b, ps in ((0, [60, 64, 67]), (1, [65, 69, 75])):
        for s in (0, 5, 8, 11, 13):
            evs.append(Event(F(b * 16 + s, 4), F(1, 2), [Note(p) for p in ps]))
    return Sequence("chords", F(8), evs, Grid(F(1, 4), 32, "1/16"))


def drums():
    kick = [Event(F(s, 4), F(1, 4), [Note(36)]) for s in (0, 8, 11, 16, 24, 27, 29)]
    snare = [Event(F(s, 4), F(1, 4), [Note(38)]) for s in (4, 12, 20, 28)]
    return Sequence("drums", F(8), kick + snare, Grid(F(1, 4), 32, "1/16"))


def blank(beats=8, step=F(1, 4)):
    return Sequence("melodic", F(beats), [], Grid(step, int(beats / step), "1/16" if step == F(1, 4) else "1/8"))


def run(options, seq=None, tracks=None, seed=0):
    cls = G.get("bass_line")
    g = cls(cls.load_config(options).values)
    mk = lambda: G.GenContext(2, (seq or blank()).copy(), C, {}, random.Random(seed), max_steps=1024,  # noqa: E731
                              tracks={1: chords(), 3: drums()} if tracks is None else tracks)
    return g.apply(mk()), g.plan(mk())


@pytest.mark.parametrize("style", ["roots", "root-fifth", "walking", "funk"])
def test_roots_on_the_changes_in_the_register(style):
    on_f = 0
    for seed in range(20):
        res, plan = run({"style": style}, seed=seed)
        ev = [e for e in res.seq.events if e.notes[0].level != "ghost"]
        first_c = next(e for e in ev if e.start < 4)
        first_f = next(e for e in ev if e.start >= 4)
        assert first_c.start == 0 and first_c.notes[0].pitch % 12 == 0  # (the line starts on the root)
        assert first_f.start == 4
        on_f += first_f.notes[0].pitch % 12 == 5  # (F7: on F)
        assert all(28 <= e.notes[0].pitch <= 50 for e in res.seq.events)  # (standard: E1-D3)
        assert f"{style} bass over track 1" in plan["text"]
    assert on_f >= 18  # (the root, nearly always: now and then another chord tone)


def test_the_styles_rhythms():
    starts = lambda r: [e.start for e in r.seq.events if e.notes[0].level != "ghost"]  # noqa: E731
    assert starts(run({"style": "roots"})[0]) == [F(k, 2) for k in range(16)]  # (eighths)
    assert starts(run({"style": "walking"})[0]) == [F(k) for k in range(8)]  # (every beat)
    rf = starts(run({"style": "root-fifth"}, seed=2)[0])
    assert {0, 2, 4, 6} <= set(rf) and all(s % F(1, 2) == 0 for s in rf)  # (beats 1 and 3, pickups)
    funk, _ = run({"style": "funk", "dead_notes": 1.0}, seed=1)
    assert any(e.start % F(1, 2) for e in funk.seq.events)  # (sixteenths)
    assert any(e.notes[0].level == "ghost" for e in funk.seq.events)  # (dead notes)


def test_approaches_lead_to_the_next_root():
    hits = 0
    for seed in range(12):
        res, _ = run({"style": "walking", "approach": "chromatic"}, seed=seed)
        ev = res.seq.events
        before = next(e for e in ev if e.start == 3)  # (beat 4: before F7)
        hits += (before.notes[0].pitch - ev[4].notes[0].pitch) in (1, -1)
    assert hits >= 8  # (mostly a half step to F)
    res, plan = run({"style": "walking", "approach": "none"})
    assert "0 approaches" in plan["text"]


def test_follow_the_kick_and_the_chords():
    res, plan = run({"style": "funk", "rhythm": "follow kick", "match": "all hits", "extra_notes": 0,
                     "dead_notes": 0, "repeat": "none"})
    assert [e.start for e in res.seq.events] == [F(s, 4) for s in (0, 8, 11, 16, 24, 27, 29)]
    assert "following track 3's kick" in plan["text"]
    res, plan = run({"rhythm": "follow chords", "match": "all hits", "extra_notes": 0})
    assert [e.start for e in res.seq.events] == [e.start for e in chords().events]
    res, plan = run({"rhythm": "follow kick"}, tracks={1: chords()})
    assert "no drum track" in plan["error"]


def test_a_progression_and_errors():
    res, plan = run({"style": "walking", "harmony": "progression", "progression": "ii-V7-I"}, seq=blank(16), tracks={})
    assert "the progression ii-V7-I" in plan["text"] and res.seq.events[0].notes[0].pitch % 12 == 2  # (Dm: D)
    res, plan = run({}, tracks={})
    assert "no other track has chords" in plan["error"]
    cls = G.get("bass_line")
    conf = cls.load_config({"style": "reggae", "guide": "x"})
    assert conf.values["style"] == "roots" and conf.values["guide"] == "auto" and len(conf.notes) == 2
