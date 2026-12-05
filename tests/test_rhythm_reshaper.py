"""rhythm_reshaper: a new rhythm on sixteenths, the line's harmony kept (pushes take the next beat's chord)."""
import random
from fractions import Fraction as F

from ostinato import generative as G
from ostinato.model import Event, Grid, Key, Note, Sequence

C = Key(0, "major")
CHORDS = [[60, 64, 67], [57, 60, 64], [53, 57, 60], [55, 59, 62]]


def progression(bars=2, step=F(1, 4), rest_bar=None):
    """Quarter-note chords, one chord per two beats (4/4)."""
    evs = [Event(F(i), F(1), [Note(p) for p in CHORDS[(i // 2) % 4]]) for i in range(4 * bars)
           if rest_bar is None or i // 4 != rest_bar]
    return Sequence("melodic", F(4 * bars), evs, Grid(step, int(4 * bars / step), "1/16" if step == F(1, 4) else "1/8"))


def run(options, seq, seed=0, max_steps=None):
    cls = G.get("rhythm_reshaper")
    g = cls(cls.load_config(options).values)
    ctx = G.GenContext(1, seq.copy(), C, {1: C}, random.Random(seed), max_steps=max_steps)
    return g.apply(ctx), g, ctx


def chord_at(seq, t):
    return next(e.pitches for e in seq.sounding() if e.start <= t < e.end)


def test_sixteenths_per_bar_repeated_and_the_one():
    src = progression(bars=2)
    res, _, _ = run({"notes_per_bar": 5, "ghosts": 0}, src, seed=3)
    ev = res.seq.sounding()
    assert all(e.start % F(1, 4) == 0 and e.length == F(1, 4) for e in ev)  # (short sixteenths)
    bar1, bar2 = [e.start for e in ev if e.start < 4], [e.start - 4 for e in ev if e.start >= 4]
    assert len(bar1) == 5 and bar1 == bar2 and bar1[0] == 0  # (one bar's rhythm repeated, the one kept)
    assert all(a.end <= b.start for a, b in zip(ev, ev[1:]))


def test_harmony_kept_and_pushes_take_the_next_chord():
    src = progression(bars=4)
    res, _, _ = run({"notes_per_bar": 8, "syncopation": 1.0, "repeat": "none"}, src, seed=1)
    for e in res.seq.sounding():
        nxt = e.start + F(1, 4)
        want = chord_at(src, nxt) if nxt % 1 == 0 and nxt < src.length else chord_at(src, e.start)
        assert e.pitches == want
    assert any(e.start % 2 == F(7, 4) for e in res.seq.sounding())  # (a push before a chord change, at this seed)


def test_coarse_grid_rests_and_ghosts():
    src = progression(bars=2, step=F(1, 2), rest_bar=1)  # (on 1/8, the second bar silent)
    res, g, ctx = run({"ghosts": 1.0, "length": "short"}, src, seed=0)
    assert res.seq.grid.step == F(1, 4) and res.seq.grid.steps == 32 and any("1/16" in s for s in res.summary)
    assert not [e for e in res.seq.sounding() if e.start >= 4]  # (a rest in the line stays one)
    assert any(all(n.level == "ghost" for n in e.notes) for e in res.seq.sounding())
    res2, _, _ = run({}, src, max_steps=16)
    assert res2.seq.grid.step == F(1, 2)  # (the device has no room for 1/16: as it was)
    assert "notes a bar on 1/16" in g.plan(ctx)["text"]


def test_reshapes_the_original():
    src = progression(bars=2)
    cls = G.get("rhythm_reshaper")
    g = cls(cls.load_config({}).values)
    first = g.apply(G.GenContext(1, src.copy(), C, rng=random.Random(1), origin=None)).seq
    again = g.apply(G.GenContext(1, first.copy(), C, rng=random.Random(1), origin=src.copy())).seq
    assert [e.start for e in again.sounding()] == [e.start for e in first.sounding()]  # (from the same line)
