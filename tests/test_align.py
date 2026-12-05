"""A rhythm aligned with another track's: the guide's hits scored (music/align.py), chord_melody's rhythm "follow" and
the rhythm_align algorithm."""
import random
from fractions import Fraction as F

from ostinato import generative as G
from ostinato.model import Event, Grid, Key, Meter, Note, Sequence
from ostinato.music import align as AL

C = Key(0, "major")
FUNK = [F(0), F(3, 4), F(3, 2), F(5, 2), F(15, 4)]  # (a bar of reshaped chords: the one, a push into 1, 2.5, a push into 4... )


def chords(bars=2, starts=FUNK):
    evs = []
    for b in range(bars):
        for s in starts:
            ps = [60, 64, 67] if (b * 4 + s) < F(15, 4) else [65, 69, 72]
            evs.append(Event(b * 4 + s, F(1, 4), [Note(p) for p in ps], accent=s == 0))
    return Sequence("chords", F(4 * bars), evs, Grid(F(1, 4), 16 * bars, "1/16"))


def melody(step=F(1, 2)):
    return Sequence("melodic", F(8), [Event(F(k), F(1), [Note(p)]) for k, p in enumerate([72, 74, 76, 77, 79, 77, 76, 74])],
                    Grid(step, int(8 / step), "1/8" if step == F(1, 2) else "1/16"))


def test_hits_scored():
    hs = AL.hits(chords(bars=1), F(8), Meter(4, 4))
    assert [h.t for h in hs] == FUNK + [4 + s for s in FUNK]  # (looped over the line's length)
    by = {h.t: h for h in hs}
    assert by[F(0)].why == "downbeat" and by[F(3, 4)].why == "push" and by[F(3, 2)].why == "offbeat"
    assert by[F(0)].score > by[F(3, 2)].score and by[F(3, 4)].score > by[F(5, 2)].score  # (the one, a push: strong)
    assert by[F(15, 4)].why == "offbeat"  # (the next bar's one is there: not a push)
    assert AL.hits(chords(bars=1, starts=[F(0), F(7, 4)]), F(4), Meter(4, 4))[1].why == "push"  # (beat 3: none)


def test_rhythm_anchors_and_feel():
    g = chords()
    hs = AL.hits(g, F(8), Meter(4, 4))
    on, anchors = AL.rhythm(hs, F(8), Meter(4, 4), F(1, 4), "all hits", "together", 0, random.Random(0), g)
    assert on == [h.t for h in hs] == anchors  # (all hits, nothing besides)
    on, anchors = AL.rhythm(hs, F(8), Meter(4, 4), F(1, 4), "key hits", "together", 0, random.Random(0), g)
    assert len(anchors) == 4 and F(0) in anchors and F(4) in anchors  # (two a bar: the one and the strongest push)
    for seed in range(5):
        on, anchors = AL.rhythm(hs, F(8), Meter(4, 4), F(1, 4), "key hits", "answer", 3, random.Random(seed), g)
        extra = [t for t in on if t not in anchors]
        assert set(anchors) <= set(on) and len(extra) == 6
        assert not any(e.start <= t < e.end for t in extra for e in g.events)  # (answers: in the guide's rests)


def run(name, options, seq, tracks, seed=0, origin=None):
    cls = G.get(name)
    g = cls(cls.load_config(options).values)
    ctx = G.GenContext(1, seq.copy(), C, {1: C}, random.Random(seed), max_steps=1024, tracks=tracks, origin=origin)
    return g.apply(ctx), g.plan(G.GenContext(1, seq.copy(), C, {1: C}, random.Random(seed), max_steps=1024,
                                             tracks=tracks, origin=origin))


def test_chord_melody_follows_the_harmony_track():
    blank = Sequence("melodic", F(8), [], Grid(F(1, 4), 32, "1/16"))
    res, plan = run("chord_melody", {"rhythm": "follow", "match": "all hits", "extra_notes": 0}, blank, {2: chords()})
    assert [e.start for e in res.seq.events] == [h for b in (0, 4) for h in (b + s for s in FUNK)]
    assert "following track 2's rhythm" in plan["text"] and "10 on the guide's hits" in res.summary[1]
    res, plan = run("chord_melody", {"rhythm": "follow", "harmony": "progression"}, blank, {2: chords()})
    assert "progression" in plan["error"]


def test_rhythm_align_keeps_the_pitches_in_order():
    src = melody()
    res, plan = run("rhythm_align", {"match": "all hits", "extra_notes": 0}, src, {2: chords()})
    ev = res.seq.sounding()
    assert [e.start for e in ev] == [h for b in (0, 4) for h in (b + s for s in FUNK)]
    assert res.seq.grid.name == "1/16" and any("1/16" in s for s in res.summary)  # (the pushes: between the 1/8 steps)
    line, i = [e.pitches for e in src.events], 0
    for e in ev:  # (the line's notes, in their order: each one the same as before or a later one)
        while line[i] != e.pitches:
            i += 1
    assert all(a.end <= b.start for a, b in zip(ev, ev[1:]))
    assert ev[1].pitches == [74]  # (the push into beat 1 takes beat 1's note)
    again, _ = run("rhythm_align", {"match": "key hits", "extra_notes": 2}, res.seq, {2: chords()}, seed=4, origin=src)
    assert again.seq.sounding()[0].pitches == [72] and "with track 2's rhythm" in plan["text"]  # (from the original)


def test_rhythm_align_guides():
    src = melody()
    res, plan = run("rhythm_align", {"guide": 3}, src, {2: chords()})
    assert "no other track 3" in plan["error"] and res.seq.events == src.events
    drums = Sequence("drums", F(4), [Event(F(0), F(1, 4), [Note(36)]), Event(F(5, 2), F(1, 4), [Note(36)])],
                     Grid(F(1, 4), 16, "1/16"))
    res, plan = run("rhythm_align", {"match": "all hits", "extra_notes": 0}, src, {4: drums})
    assert "no other track has notes" in plan["error"]  # (auto: no drums)
    res, _ = run("rhythm_align", {"guide": 4, "match": "all hits", "extra_notes": 0}, src, {4: drums})
    assert [e.start for e in res.seq.sounding()] == [0, F(5, 2), 4, F(13, 2)]  # (a kick pattern: chosen by number)
