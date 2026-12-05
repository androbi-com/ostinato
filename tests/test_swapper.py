"""melodic_swapper: variations by a constrained Markov chain (which notes change, how many, into what), and the series
of runs whose original it varies."""
import random
from fractions import Fraction

from ostinato import generative as G
from ostinato.model import Event, Grid, Key, Note, Sequence
from ostinato.music import scales as SC
from ostinato.session import Session

C = Key(0, "major")


def melody(pitches, step=Fraction(1, 2), length=None, rests=()):
    """One note per `step` (none where a rest is asked: by index)."""
    evs = [Event(step * k, step, [Note(p)]) for k, p in enumerate(pitches) if k not in rests]
    return Sequence("melodic", length or step * len(pitches), evs, Grid(Fraction(1, 4), int((length or step * len(pitches)) * 4), "1/16"))


def run(options, seq, seed=0, tracks=None, intensity=1, key=C, origin=None):
    cls = G.get("melodic_swapper")
    g = cls(cls.load_config(options).values)
    ctx = G.GenContext(1, seq.copy(), key, {1: key}, random.Random(seed), intensity, tracks=tracks or {}, origin=origin)
    return g.apply(ctx), g, ctx


def changed(a, b):
    return [i for i, (x, y) in enumerate(zip(a.events, b.events)) if x.pitches != y.pitches]


LINE = [60, 62, 64, 65, 67, 65, 64, 62, 60, 64, 67, 72, 71, 67, 65, 64]  # (two bars of eighths in 4/4)


def test_count_is_a_capped_gaussian(cfgdir):
    seq = melody(LINE)
    for seed in range(10):
        res, g, ctx = run({"variance": 0, "changes": {"mean": 2.4, "max_fraction": 1}}, seq, seed)
        assert g.count(ctx, 16, 14) == 2 and len(changed(res.seq, seq)) == 2
    _, g, ctx = run({"variance": 0, "changes": {"mean": 9, "max_fraction": 0.3}}, seq)
    assert g.count(ctx, 16, 14) == 4 and g.count(ctx, 16, 2) == 2  # (30% of 16; the notes that may change)
    _, g, ctx = run({"variance": 0, "changes": {"mean": 0, "max_fraction": 0}}, seq)
    assert g.count(ctx, 16, 14) == 1  # (at least one)
    _, g, ctx = run({"variance": 1.5, "changes": {"mean": 1, "max_fraction": 1}}, seq)
    ks = [g.count(ctx, 16, 14) for _ in range(300)]
    assert min(ks) == 1 and max(ks) >= 3


def test_count_cut_off_below_the_minimum(cfgdir):
    seq = melody(LINE)
    cut = G.get("melodic_swapper").cut_gauss
    assert cut(1, 1.5, 1, 0.0) == 1 and cut(1, 1.5, 1, 0.5) > 1  # (min = mean: the upper half only)
    assert cut(1, 0, 3, 0.5) == 3 and cut(-50, 1, 2, 0.5) == 2  # (no spread; nothing above the minimum)
    for lo in (1, 3):
        _, g, ctx = run({"variance": 1.5, "changes": {"mean": 1, "min": lo, "max_fraction": 1}}, seq)
        ks = [g.count(ctx, 16, 14) for _ in range(2000)]
        assert min(ks) == lo and max(ks) > lo + 1
    # min 1, mean 1: clamped, about 63% of the draws were 1; cut off, about a quarter are
    _, g, ctx = run({"variance": 1.5, "changes": {"mean": 1, "min": 1, "max_fraction": 1}}, seq)
    ks = [g.count(ctx, 16, 14) for _ in range(4000)]
    assert 0.18 < ks.count(1) / len(ks) < 0.34
    assert abs(sum(ks) / len(ks) - g.expected(1, 1.5, 1)) < 0.25
    _, g, ctx = run({"changes": {"mean": 2, "min": 5, "max_fraction": 0.25}}, seq)
    assert g.count(ctx, 16, 14) == 4  # (the cap wins over the minimum)


def test_positions_per_bar_and_metric(cfgdir):
    seq = melody(LINE)
    opts = {"variance": 0, "changes": {"mean": 2, "max_fraction": 1},
            "positions": {"start": 1, "middle": 0, "end": 0, "per": "bar"}, "metric": {"downbeat": 1}}
    for seed in range(10):
        res, _, _ = run(opts, seq, seed)
        assert changed(res.seq, seq) == [0, 8]  # (the first note of each bar)
    opts = {"variance": 0, "changes": {"mean": 3, "max_fraction": 1}, "metric": {"downbeat": 0, "beat": 0}}
    for seed in range(10):
        res, _, _ = run(opts, seq, seed)
        assert changed(res.seq, seq) and all(i % 2 for i in changed(res.seq, seq))  # (between the beats only)


def test_positions_per_phrase(cfgdir):
    # two phrases: notes 0-5, a rest of a beat (6, 7), notes 8-15
    seq = melody(LINE, rests=(6, 7))
    opts = {"variance": 0, "changes": {"mean": 4, "max_fraction": 1},
            "positions": {"start": 0, "middle": 0, "end": 1, "per": "phrase"}, "metric": {"downbeat": 1, "beat": 1}}
    res, g, _ = run(opts, seq, 1)
    line = seq.sounding()
    assert [i for i, w in enumerate(g.position_weights(seq, line)) if w] == [5, 13]
    assert len(changed(res.seq, seq)) == 2


def test_clustering_draws_neighbours(cfgdir):
    seq = melody(LINE)

    def adjacent(c):
        hits = 0
        for seed in range(60):
            _, g, ctx = run({"clustering": c, "metric": {"downbeat": 1, "beat": 1}}, seq, seed)
            a, b = g.choose(ctx, [0] + [1.0] * 14 + [0], 2)
            hits += b - a == 1
        return hits

    assert adjacent(1.0) > 25 > adjacent(0.0)


def test_new_notes_change_fit_the_key_and_stay_near(cfgdir):
    seq = melody(LINE)
    near, far = [], []
    for seed in range(30):
        for c, out in ((1.0, near), (0.0, far)):
            res, _, _ = run({"closeness": c, "approach": {"weight": 0}, "weights": {"outside": 0},
                             "variance": 0, "changes": {"mean": 3, "max_fraction": 1}}, seq, seed)
            for i in changed(res.seq, seq):
                p = res.seq.events[i].pitches[0]
                assert SC.in_scale(C, p) and p != LINE[i]
                out.append(abs(p - LINE[i]))
    assert sum(near) / len(near) < sum(far) / len(far) and max(near) <= 5


def test_contour_kept(cfgdir):
    seq = melody(LINE)
    sign = lambda d: (d > 0) - (d < 0)  # noqa: E731
    for seed in range(20):
        res, _, _ = run({"keep_contour": 1, "variance": 0, "changes": {"mean": 2, "max_fraction": 1}}, seq, seed)
        if any("loosened" in s for s in res.summary):
            continue
        new = [e.pitches[0] for e in res.seq.events]
        for i in changed(res.seq, seq):
            for j in (i - 1, (i + 1) % 16):
                a, b = sorted((i, j)) if abs(i - j) == 1 else (j, i)
                assert sign(new[b] - new[a]) == sign(LINE[b] - LINE[a])


def test_harmony_of_another_track(cfgdir):
    am = Sequence("chords", Fraction(8), [Event(Fraction(0), Fraction(8), [Note(57), Note(60), Note(64)])],
                  Grid(Fraction(1, 4), 32, "1/16"))
    seq = melody(LINE)
    opts = {"weights": {"chord_tone": 1, "scale_tone": 0, "scale_tone_on_beat": 0, "outside": 0},
            "approach": {"weight": 0}, "variance": 0, "changes": {"mean": 3, "max_fraction": 1}, "closeness": 0}
    for seed in range(10):
        res, _, _ = run(opts, seq, seed, tracks={2: am})
        assert any("over the chords of track 2" in s for s in res.summary)
        assert all(res.seq.events[i].pitches[0] % 12 in (9, 0, 4) for i in changed(res.seq, seq))
        assert any("a tone of Am" in s for s in res.summary)
    res, _, _ = run(dict(opts, harmony="none"), seq, 0, tracks={2: am})  # (the tonic triad: C E G)
    assert all(res.seq.events[i].pitches[0] % 12 in (0, 4, 7) for i in changed(res.seq, seq))


def test_chromatic_approach(cfgdir):
    seq = melody([64, 62, 60])
    opts = {"weights": {"chord_tone": 0, "scale_tone": 0, "scale_tone_on_beat": 0, "outside": 0},
            "approach": {"weight": 1, "targets": ["root"]}, "metric": {"downbeat": 1, "beat": 1}}
    res, _, _ = run(opts, seq)
    assert [e.pitches for e in res.seq.events] == [[64], [61], [60]]  # (C# into C; B is in the scale)
    assert "approach from above to C" in res.summary[0]


def test_chords_top_parallel_skip(cfgdir):
    seq = melody([60, 62, 64])
    seq.events[1].notes = [Note(55), Note(59), Note(62)]  # G B D
    one = {"variance": 0, "changes": {"mean": 1, "max_fraction": 1}, "metric": {"downbeat": 1, "beat": 1}}
    res, _, _ = run(dict(one, chords="top"), seq)
    assert res.seq.events[1].pitches[:2] == [55, 59] and res.seq.events[1].pitches[2] != 62
    scale = [p for p in range(128) if SC.in_scale(C, p)]
    for seed in range(10):
        res, _, _ = run(dict(one, chords="parallel", approach={"weight": 0}, weights={"outside": 0}), seq, seed)
        new = res.seq.events[1].pitches
        d = scale.index(new[2]) - scale.index(62)
        assert d and [scale.index(p) - scale.index(o) for p, o in zip(new, [55, 59, 62])] == [d, d, d]
    res, _, _ = run(dict(one, chords="skip"), seq)
    assert res.summary == ["no note may change (positions, metric, chords)"]


def test_nothing_fits(cfgdir):
    seq = melody([60] * 6)
    res, _, _ = run({"range": {"below": 0, "above": 0}}, seq)
    assert res.summary[0] == "nothing changed this time" and "kept: no other note fits there" in res.summary[1]
    assert changed(res.seq, seq) == []
    # a tight max_leap is loosened rather than nothing changing
    seq = melody([60, 66, 72])  # (no note is a semitone from both 60 and 72)
    res, _, _ = run({"max_leap": 1, "metric": {"downbeat": 1, "beat": 1}}, seq)
    assert changed(res.seq, seq) and any("loosened" in s for s in res.summary)


def test_vary_from_the_original(cfgdir):
    seq = melody(LINE)
    origin = seq.copy()
    one = {"changes": {"mean": 1}, "variance": 0}
    cur = seq
    for seed in range(6):  # (each run on the last result, the original kept: one note from it at most)
        res, _, _ = run(one, cur, seed, origin=origin)
        assert len(changed(res.seq, origin)) == 1
        cur = res.seq
    res, _, _ = run(dict(one, vary_from="current"), cur, 0, origin=origin)
    assert len(changed(res.seq, cur)) == 1
    other = melody(LINE[:8])  # (another rhythm: as it is)
    res, _, _ = run(one, cur, 0, origin=other)
    assert "the original's rhythm is not the track's any more" in res.summary[-1]


def test_the_engine_keeps_a_series(sloop):
    b, sim = sloop
    s = Session(b)
    before = s.read(1)
    pitches = lambda q: [e.pitches for e in q.sounding()]  # noqa: E731
    one = {"changes": {"mean": 1}, "variance": 0}
    for _ in range(5):
        s.engine.run_once(1, "melodic_swapper", one)
        diff = [i for i, (x, y) in enumerate(zip(pitches(s.read(1)), pitches(before))) if x != y]
        assert len(diff) <= 1
    s.undo(1)  # (an undo stays in the series)
    s.engine.run_once(1, "melodic_swapper", one)
    assert s.engine._series[1][1].events == before.events
    s.engine.run_once(1, "transpose", {"semitones": 2})  # (another algorithm: a new series)
    moved = s.read(1)
    s.engine.run_once(1, "melodic_swapper", one)
    assert s.engine._series[1][1].events == moved.events
