"""rhythmic_swapper: the pitches stay in their order, the rhythm varies; and it chains with melodic_swapper."""
import random
from fractions import Fraction

import pytest

from ostinato import generative as G
from ostinato.generative.rhythmic_swapper import OPS, _Rhythm, length_name
from ostinato.model import Event, Grid, Key, Note, Sequence
from ostinato.session import Session

C = Key(0, "major")
LINE = [60, 62, 64, 65, 67, 65, 64, 62, 60, 64, 67, 72, 71, 67, 65, 64]  # (two bars of eighths in 4/4)


def melody(pitches, step=Fraction(1, 2)):
    evs = [Event(step * k, step, [Note(p)]) for k, p in enumerate(pitches)]
    n = step * len(pitches)
    return Sequence("melodic", n, evs, Grid(Fraction(1, 4), int(n * 4), "1/16"))


def run(options, seq, seed=0, origin=None):
    cls = G.get("rhythmic_swapper")
    g = cls(cls.load_config(options).values)
    ctx = G.GenContext(1, seq.copy(), C, {1: C}, random.Random(seed), origin=origin)
    return g.apply(ctx), g, ctx


def only(op, **more):
    """The options that leave this operation alone (weight 1, the others 0)."""
    ops = {k: (1.0 if k == op else 0.0) for k in OPS}
    return dict({"operations": ops, "style": "subtle", "absorb": op == "absorb",
                 "variance": 0, "changes": {"mean": 3, "max_fraction": 1}, "anchor": "none"}, **more)


def valid(seq):
    ev = seq.sounding()
    q = seq.grid.step
    assert all(a.end <= b.start for a, b in zip(ev, ev[1:])), "notes overlap"
    assert ev[0].start >= 0 and ev[-1].end <= seq.length
    assert all(e.length >= q and e.start % q == 0 and e.length % q == 0 for e in ev), "off the grid or too short"
    return ev


def squash(ps):
    """The pitch line without repeats (a split repeats a pitch, a merge joins two)."""
    return [p for i, p in enumerate(ps) if not i or ps[i - 1] != p]


@pytest.mark.parametrize("style", ["subtle", "syncopated", "dotted", "breathe", "ornamental"])
def test_every_style_keeps_the_pitch_line(cfgdir, style):
    seq = melody(LINE)
    for seed in range(15):
        res, _, _ = run({"style": style, "changes": {"mean": 3, "max_fraction": 0.5}}, seq, seed)
        ev = valid(res.seq)
        assert squash([e.pitches[0] for e in ev]) == squash(LINE)
        assert res.summary and res.summary[0] != "nothing changed this time"


def test_shift_trade_syncopate_gap_keep_the_count(cfgdir):
    seq = melody(LINE)
    for op in ("shift", "trade", "syncopate", "gap"):
        for seed in range(8):
            res, _, _ = run(only(op), seq, seed)
            ev = valid(res.seq)
            assert [e.pitches[0] for e in ev] == LINE
            assert [(e.start, e.length) for e in ev] != [(e.start, e.length) for e in seq.events], op
    res, _, _ = run(only("syncopate"), seq, 1)
    assert any("anticipated by 1/16, held over the beat" in s for s in res.summary)


def test_split_merge_absorb_change_the_count(cfgdir):
    seq = melody(LINE)
    res, _, _ = run(only("split"), seq, 0)
    assert len(valid(res.seq)) > 16 and any("split into" in s for s in res.summary)
    rep = melody([60, 60, 62, 62, 64, 64, 65, 65])
    res, _, _ = run(only("merge"), rep, 0)
    assert len(valid(res.seq)) < 8 and any("merged with the" in s and s.endswith(": 1/4") for s in res.summary)
    res, _, _ = run(only("absorb"), seq, 0)
    ev = valid(res.seq)
    assert len(ev) < 16 and any("left out" in s for s in res.summary)
    res, _, _ = run(only("absorb", absorb=False), seq, 0)  # (absorb off: nothing else may run)
    assert len(res.seq.sounding()) == 16


def test_keep_count_and_density(cfgdir):
    seq = melody(LINE)
    for seed in range(20):
        res, _, _ = run({"keep_count": True, "style": "ornamental", "changes": {"mean": 4, "max_fraction": 1}}, seq, seed)
        assert [e.pitches[0] for e in valid(res.seq)] == LINE

    def notes_after(density):
        return sum(len(run({"density": density, "style": "ornamental", "variance": 0,
                            "changes": {"mean": 4, "max_fraction": 1}}, seq, s)[0].seq.sounding()) for s in range(30))

    assert notes_after("busier") > notes_after("sparser")


def test_anchors_keep_their_start(cfgdir):
    seq = melody(LINE)
    for anchor, keep in (("downbeat", {0, 4}), ("beat", {0, 1, 2, 3, 4, 5, 6, 7})):
        for seed in range(20):
            res, _, _ = run({"anchor": anchor, "style": "syncopated", "changes": {"mean": 5, "max_fraction": 1}},
                            seq, seed)
            starts = {e.start for e in res.seq.sounding()}
            assert all(Fraction(b) in starts for b in keep), (anchor, seed)


def test_phrase_ends_and_min_length(cfgdir):
    seq = melody([60, 62, 64, 65])  # (four eighths, then a rest of two beats: a phrase end at beat 2)
    seq.length = Fraction(4)
    seq.grid = Grid(Fraction(1, 4), 16, "1/16")
    for seed in range(20):
        res, _, _ = run({"keep_phrase_ends": True, "anchor": "none", "changes": {"mean": 3, "max_fraction": 1},
                         "keep_count": True}, seq, seed)
        assert valid(res.seq)[-1].end == 2
    for seed in range(10):
        res, _, _ = run(dict(only("split"), min_length=2), seq, seed)  # (an eighth cannot split into sixteenths)
        assert len(res.seq.sounding()) == 4


def test_chords_move_as_one_and_muted_stay(cfgdir):
    seq = melody([60, 62, 64, 65])
    seq.events[1].notes = [Note(55), Note(59), Note(62)]
    seq.events[3].muted = True
    for seed in range(10):
        res, _, _ = run(dict(only("shift")), seq, seed)
        assert any(sorted(e.pitches) == [55, 59, 62] for e in res.seq.events)
        assert [e for e in res.seq.events if e.muted] == [seq.events[3]]


def test_plan_and_names(cfgdir):
    seq = melody(LINE)
    _, g, ctx = run({}, seq)
    assert g.plan(ctx)["text"].startswith("about 2.2 of 16 notes vary (at most 4), subtle; the bars' first beats stay")
    _, g, ctx = run({"keep_count": True}, seq)
    assert "the count of notes stays" in g.plan(ctx)["text"]
    assert [length_name(Fraction(x)) for x in ("1/4", "1/2", "3/4", "1", "3/2", "5/4")] == \
        ["1/16", "1/8", "dotted 1/8", "1/4", "dotted 1/4", "5/16"]
    assert length_name(Fraction(3, 2)) == "dotted 1/4"
    r = _Rhythm(seq, run({}, seq)[1].cfg)
    assert r.anchored(seq.events[0]) and not r.anchored(seq.events[2])


def test_chains_with_the_melodic_swapper(sloop):
    b, _ = sloop
    s = Session(b)
    before = s.read(1)
    if len(before.sounding()) < 4:
        pytest.skip("the simulated track has too few notes")
    one = {"changes": {"mean": 2}, "variance": 0}
    s.engine.run_once(1, "rhythmic_swapper", dict(one, keep_count=True))
    rhythm = s.read(1)
    s.engine.run_once(1, "melodic_swapper", one)  # (a new series: it varies the new rhythm)
    both = s.read(1)
    shape = lambda q: [(e.start, e.length) for e in q.sounding()]  # noqa: E731
    assert shape(both) == shape(rhythm)
    assert [e.pitches for e in both.sounding()] != [e.pitches for e in rhythm.sounding()]
    s.engine.run_once(1, "rhythmic_swapper", one)  # (and back: the melodic variation's pitches stay in order)
    again = s.read(1)
    assert squash([max(e.pitches) for e in again.sounding()]) == squash([max(e.pitches) for e in both.sounding()])


def test_sixteenth_short_pushes_and_amount():
    quarters = melody([60, 60, 57, 57, 53, 53, 55, 55], step=Fraction(1))
    res, g, ctx = run(dict(only("syncopate"), style="syncopated", push="1/16 short", amount="most", changes={"mean": 1, "max_fraction": 0.3}),
                      quarters, seed=2)
    assert g.cap(8, 8) == 8 and g.mean_count(8, 8) >= 6  # (most: not the changes' cap of 2)
    pushed = [e for e in res.seq.sounding() if e.start % 1 == Fraction(3, 4)]
    assert pushed and all(e.length == Fraction(1, 4) for e in pushed)  # (a sixteenth early, a sixteenth long)
    valid(res.seq)
    assert "1/16 short pushes" in g.plan(ctx)["text"]


def test_sparser_leaves_rests():
    quarters = melody([60, 62, 64, 65, 67, 65, 64, 62], step=Fraction(1))
    res, g, _ = run(dict(only("gap"), density="sparser", changes={"mean": 4, "max_fraction": 1}), quarters, seed=1)
    ev = res.seq.sounding()
    assert sum(1 for e in ev if e.length < 1) >= 3 and all(e.length <= 1 for e in ev)  # (never filled)
    assert g.weights()["absorb"] == 0  # (only gap here; sparser allows absorb otherwise)
    assert run({"density": "sparser"}, quarters)[1].weights()["absorb"] > 0
