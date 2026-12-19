"""chord_melody: a melody over the chords of another track (or of a progression): chord tones on the beats, the
ending, the register, the rhythm, repeatable runs, where the harmony comes from, the plan; settings that take a track
number; and a run through the session (the virtual device)."""
import random
from fractions import Fraction

import pytest

from ostinato import generative as G
from ostinato.music import harmony as HM
from ostinato.model import Event, Grid, Key, Note, Sequence
from ostinato.session import Session

C_MAJOR = Key(0, "major")


def blank(steps: int, kind="melodic", step=Fraction(1, 4)) -> Sequence:
    return Sequence(kind, steps * step, [], Grid(step, steps, "1/16"))


def chords(prog="ii-V7-I", steps=32, voicing="seventh") -> Sequence:
    cp = G.get("chord_progression")
    cfg = cp.load_config({"progression": prog, "voicing": voicing}).values
    return cp(cfg).apply(G.GenContext(2, blank(steps, "chords"), C_MAJOR, {2: C_MAJOR}, random.Random(0), 1, 4)).seq


def ctx(steps=32, tracks=None, seed=1, seq=None, track=1):
    seq = seq if seq is not None else blank(steps)
    return G.GenContext(track, seq, C_MAJOR, {track: C_MAJOR}, random.Random(seed), 1, 4, 64,
                        tracks if tracks is not None else {2: chords()})


def make(opts=None):
    cls = G.get("chord_melody")
    cfg = cls.load_config(opts)
    return cls(cfg.values), cfg


def run(opts=None, **kw):
    g, _ = make(opts)
    c = ctx(**kw)
    return g.apply(c), c


def pitches(res):
    return [e.notes[0].pitch for e in res.seq.events]


# ---------------------------------------------------------------- the melody

def test_chord_tones_on_the_beats(cfgdir):
    on_beat = off_beat = n_on = n_off = 0
    harmony = HM.chords_by_step(chords(), Fraction(1, 4), 32)
    for seed in range(20):
        res, _ = run(seed=seed)
        for e in res.seq.events:
            s = int(e.start / Fraction(1, 4))
            fits = e.notes[0].pitch % 12 in harmony[s].pcs
            if s % 4 == 0:
                on_beat, n_on = on_beat + fits, n_on + 1
            else:
                off_beat, n_off = off_beat + fits, n_off + 1
    assert on_beat / n_on > 0.85 and on_beat / n_on > off_beat / n_off
    res, _ = run()
    assert len(res.seq.events) == 16 and res.seq.events[1].start == Fraction(1, 2)  # (eighths)
    assert pitches(res)[0] % 12 in harmony[0].pcs  # (starts on a chord tone)
    assert "melody over track 2 (Dm7/C-G7/B-Cmaj7/B)" in res.summary[0]


@pytest.mark.parametrize("ending,ok", [
    ("tonic", lambda p, last: p % 12 == 0),
    ("chord tone", lambda p, last: p % 12 in last.pcs),
])
def test_ending(cfgdir, ending, ok):
    last = HM.chords_by_step(chords(), Fraction(1, 4), 32)[-1]
    for seed in range(10):
        res, _ = run({"ending": ending}, seed=seed)
        assert ok(pitches(res)[-1], last)


@pytest.mark.parametrize("register,low,high", [("low", 45, 69), ("middle", 57, 81), ("high", 64, 88)])
def test_register(cfgdir, register, low, high):
    for seed in range(5):
        res, _ = run({"register": register, "style": "wide"}, seed=seed)
        assert all(low <= p <= high for p in pitches(res))
    res, _ = run({"register": "custom", "note_range": {"low": 72, "high": 60}})  # (reversed: swapped)
    assert all(60 <= p <= 72 for p in pitches(res))


def test_smooth_moves_less_than_wide(cfgdir):
    def leaps(style):
        tot = 0
        for seed in range(10):
            p = pitches(run({"style": style}, seed=seed)[0])
            tot += sum(abs(a - b) for a, b in zip(p, p[1:]))
        return tot
    assert leaps("smooth") < leaps("wide")


def test_rhythms(cfgdir):
    res, _ = run({"rhythm": "quarters"})
    assert [e.start for e in res.seq.events] == [Fraction(i) for i in range(8)]
    assert res.seq.events[0].length == Fraction(1)  # (legato 0.9 of 4 steps: 4)
    own = blank(16)
    own.events = [Event(Fraction(0), Fraction(3, 4), [Note(50)]), Event(Fraction(1), Fraction(1, 4), [Note(52)]),
                  Event(Fraction(5, 2), Fraction(1, 2), [Note(53)])]
    res, _ = run({"rhythm": "keep"}, seq=own)
    assert [(e.start, e.length) for e in res.seq.events] == [(Fraction(0), Fraction(3, 4)),
                                                            (Fraction(1), Fraction(1, 4)),
                                                            (Fraction(5, 2), Fraction(1, 2))]
    res, _ = run({"rhythm": "keep"})
    assert res.seq.events == [] and "rhythm keep: the track has no notes" in res.summary[0]
    starts = [e.start for e in run({"rhythm": "mixed", "density": 0})[0].seq.events]
    assert starts == [Fraction(i) for i in range(8)]
    assert len(run({"rhythm": "mixed", "density": 1})[0].seq.events) == 16


def test_seed_and_best_repeat(cfgdir):
    a = pitches(run({"seed": 7})[0])
    assert a == pitches(run({"seed": 7})[0])
    b = [pitches(run({"method": "best"}, seed=s)[0]) for s in range(3)]
    assert b[0] == b[1] == b[2] and "the most likely" in run({"method": "best"})[0].summary[0]
    assert len({tuple(pitches(run(seed=s)[0])) for s in range(5)}) > 1


# ---------------------------------------------------------------- where the chords come from

def test_harmony_sources(cfgdir):
    drums = Sequence("drums", Fraction(8), [Event(Fraction(0), Fraction(1, 4), [Note(36), Note(42)])],
                     Grid(Fraction(1, 4), 32, "1/16"))
    lead = blank(32)
    lead.events = [Event(Fraction(i), Fraction(1), [Note(60 + i)]) for i in range(8)]
    # auto: the first other track with chords (not a drum track, not single notes)
    res, _ = run(tracks={2: drums, 3: lead, 4: chords("I-V-vi-IV")})
    assert "over track 4 (Cmaj7-G7/D-C6-Fmaj7/C)" in res.summary[0]
    res, _ = run({"harmony": 4}, tracks={2: chords(), 4: chords("I-V-vi-IV")})
    assert "over track 4" in res.summary[0]
    for h, tracks, msg in [(2, {2: drums}, "track 2 is a drum track"), (3, {3: lead}, "track 3 has no chords"),
                           (5, {2: chords()}, "there is no other track 5"),
                           (1, {2: chords()}, "there is no other track 1 (it is this one)"),
                           ("auto", {2: drums, 3: lead}, "no other track has chords")]:
        res, _ = run({"harmony": h}, tracks=tracks)
        assert res.seq.events == [] and msg in res.summary[0], (h, res.summary)


def test_harmony_from_a_progression(cfgdir):
    res, _ = run({"harmony": "progression", "progression": "I-IV-V-I"}, tracks={})
    assert "over the progression I-IV-V-I (C-F/C-G/B-C)" in res.summary[0] and len(res.seq.events) == 16
    res, _ = run({"harmony": "progression", "progression": "ii V7 I"}, tracks={})  # (roman numerals)
    assert res.seq.events and "Dm" in res.summary[0]
    res, _ = run({"harmony": "progression", "progression": "ii Q"}, tracks={})
    assert res.seq.events == [] and "not a chord" in res.summary[0]


# ---------------------------------------------------------------- the plan

def plan(opts=None, **kw):
    g, _ = make(opts)
    return g.plan(ctx(**kw))


def test_plan(cfgdir):
    p = plan()
    assert p["fits"] and p["text"].startswith("over track 2 (Dm7/C-G7/B-Cmaj7/B): 16 notes, eighths; ends: tonic")
    p = plan(steps=16, tracks={2: chords("I-IV-V-I", 64)})  # (the chords last 64 steps: offer 64)
    assert not p["fits"] and [x["steps"] for x in p["lengths"]] == [64] and "its chords 64 steps long" in p["text"]
    p = plan({"harmony": "ii-V7-I"}, tracks={})
    assert p["fits"] and p["lengths"] == [] and "the progression ii-V7-I" in p["text"]
    assert "about" in plan({"rhythm": "mixed"})["text"]
    assert plan(tracks={})["error"].startswith("no other track has chords")
    p = plan({"register": "custom", "note_range": {"low": 62, "high": 62}})  # (only D: no tonic to end on)
    assert "the ending (tonic)" in p["error"]
    p = plan({"register": "custom", "note_range": {"low": 61, "high": 61}})  # (C#: no chord tone to start on)
    assert "error" in p


def test_settings_take_track_numbers(cfgdir):
    _, cfg = make({"harmony": 3, "scale_source": 2})
    assert cfg.values["harmony"] == 3 and cfg.values["scale_source"] == 2 and not cfg.notes
    _, cfg = make({"harmony": True, "style": "jazz"})
    assert cfg.values["harmony"] == "auto" and cfg.values["style"] == "singable" and cfg.notes
    for name in ("melodic_swapper", "chord_progression", "chord_melody"):
        cfg = G.get(name).load_config({"scale_source": 2})
        assert cfg.values["scale_source"] == 2, (name, cfg.notes)


# ---------------------------------------------------------------- through the session

def test_run_on_the_device(device):
    b = device
    s = Session(b)
    s.engine.run_once(1, "chord_progression", {"progression": "I-V-vi-IV", "voicing": "triad"})
    p = s.engine.preview(2, "chord_melody", {})
    assert "over track 1" in p["text"]
    before = s.read(2).events
    r = s.engine.run_once(2, "chord_melody", {"method": "best"})
    assert r["written"] and "over track 1" in r["changes"][0]
    seq = s.read(2)
    assert seq.events and all(len(e.notes) == 1 for e in seq.events)
    assert s.undo(2) == "chord_melody" and s.read(2).events == before


def test_harmony_names_a_progression(cfgdir):
    cls = G.get("chord_melody")
    assert cls.load_config({"harmony": "progression", "progression": "I-IV-V-I"}).values["harmony"] == "I-IV-V-I"
    v = cls.load_config({"harmony": "progression", "progression": "ii V7 I"}).values  # (as before: numerals)
    assert (v["harmony"], v["progression"]) == ("custom", "ii V7 I")
    v = cls.load_config({"harmony": "I vi IV V7"}).values  # (numerals as the harmony: custom)
    assert (v["harmony"], v["progression"]) == ("custom", "I vi IV V7")
    choices = cls.defaults()["_ui"]["choices"]["harmony"]
    assert choices[:2] == ["auto", "#track"] and "12-bar blues" in choices and choices[-1] == "custom"
    res, _ = run({"harmony": "I-IV-V-I"}, tracks={})
    assert "the progression I-IV-V-I" in res.summary[0]


# ---------------------------------------------------------------- repeat_part

def tune(steps=32):
    """A melody over I-vi-ii-V7 (half notes): its first half to repeat over ii-V7."""
    seq = blank(steps)
    pitches = [72, 71, 72, 71, 69, 67, 69, 67] + [60] * 8
    seq.events = [Event(Fraction(i, 2), Fraction(1, 2), [Note(p, 80 + i)]) for i, p in enumerate(pitches)]
    return seq


def test_adapt_maps_roles():
    from ostinato.generative import chord_melody as CM
    c_major = [p for p in range(128) if p % 12 in (0, 2, 4, 5, 7, 9, 11)]
    C, Dm7, G7 = (HM.name_chord(x, x[0] % 12) for x in ([60, 64, 67], [62, 65, 69, 72], [55, 59, 62, 65]))
    assert CM.adapt(72, C, Dm7, c_major) == 74  # (root -> root)
    assert CM.adapt(64, C, G7, c_major) == 59  # (third -> third, the nearest)
    assert CM.adapt(62, C, Dm7, c_major) == 64  # (a step above the root: a step above the new root)
    assert CM.adapt(71, C, Dm7, c_major) == 72  # (a step below the root: a step below the new root)
    assert CM.adapt(66, C, Dm7, c_major) == 68  # (outside the key: the same semitones from the role)
    assert CM.adapt(60, None, Dm7, c_major) == 60


def repeat(opts=None, seq=None, tracks=None, seed=1):
    cls = G.get("repeat_part")
    g = cls(cls.load_config(opts).values)
    c = ctx(seq=seq if seq is not None else tune(), tracks=tracks or {2: chords("I-vi-ii-V7")}, seed=seed)
    return g.apply(c), g.plan(c)


def test_repeat_exactly_at_fidelity_1(cfgdir):
    res, plan = repeat({"fidelity": 1})
    assert plan["fits"] and plan["text"].startswith("repeat steps 1-16 at 17-32, over track 2 (Dm7/C-G7/B): 8 notes")
    ev = res.seq.events
    assert [x.notes[0].pitch for x in ev[:8]] == [72, 71, 72, 71, 69, 67, 69, 67]  # (the part stays)
    assert [x.notes[0].pitch for x in ev[8:]] == [74, 72, 74, 72, 67, 65, 67, 65]  # (a sequence: same roles)
    assert [(x.start, x.length, x.notes[0].velocity) for x in ev[8:]] == [
        (e.start + 4, e.length, e.notes[0].velocity) for e in ev[:8]]  # (the rhythm and velocities copied)
    assert "8 of 8 as adapted" in res.summary[1]


def test_repeat_loosely_keeps_rhythm_and_shape(cfgdir):
    for seed in range(5):
        res, _ = repeat({"fidelity": 0.5}, seed=seed)
        now = [e.notes[0].pitch for e in res.seq.events[8:]]
        assert len(now) == 8 and all(60 <= p <= 82 for p in now)
    b = [repeat({"method": "best", "fidelity": 0.5}, seed=s)[0].seq.events for s in range(2)]
    assert b[0] == b[1]


def test_repeat_where(cfgdir):
    res, plan = repeat({"repeat_at": 9})
    assert "overlap" in plan["error"] and res.seq.events == tune().events
    res, plan = repeat({"repeat_at": 25})  # (needs 40 steps: the plan offers them)
    assert not plan["fits"] and [x["steps"] for x in plan["lengths"]] == [40] and "needs 40 steps" in res.summary[0]
    res, plan = repeat({"repeat_from": 17, "repeat_to": 20, "repeat_at": 1})  # (backwards, over what is there)
    assert plan["fits"] and [e.notes[0].pitch for e in res.seq.events[:2]] != [72, 71]
    assert len(res.seq.events) == 16
    res, plan = repeat({"repeat_from": 40, "repeat_to": 48})
    assert "starts at step 40" in plan["error"]
    res, plan = repeat(seq=blank(32))
    assert "no notes to repeat" in plan["error"]


def test_repeat_cuts_a_note_held_into_the_part(cfgdir):
    seq = tune()
    seq.events = seq.events[:8] + [Event(Fraction(3, 2) + 2, Fraction(1), [Note(60)])]  # (from step 15 to 19)
    res, _ = repeat({"fidelity": 1}, seq=seq)
    held = [e for e in res.seq.events if e.start == Fraction(7, 2)]
    assert held and held[0].length == Fraction(1, 2)


def test_repeat_through_the_session(device):
    b = device
    s = Session(b)
    s.engine.run_once(1, "chord_progression", {"progression": "I-vi-ii-V7", "voicing": "triad", "chord_length":
                                               "quarter"})
    s.engine.run_once(2, "chord_melody", {"method": "best"})
    before = s.read(2).events
    r = s.engine.run_once(2, "repeat_part", {"repeat_from": 1, "repeat_to": 8})
    assert r["written"] and r["changes"][0].startswith("repeat steps 1-8 at 9-16")
    assert s.read(2).events[:4] == before[:4]
    assert s.undo(2) == "repeat_part" and s.read(2).events == before
