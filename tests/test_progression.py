"""chord_progression: reading roman numerals, chord lengths by the pattern's length and meter, voicings, voice leading,
the register and the device's note limit; and a run through the session (SLOOP, 4 notes a step)."""
import random
from fractions import Fraction

import pytest

from ostinato import generative as G
from ostinato.generative import chord_progression as CP
from ostinato.model import Grid, Key, Meter, Sequence
from ostinato.session import Session

C_MAJOR = Key(0, "major")


def empty(steps: int, meter: Meter | None = None, step=Fraction(1, 4)) -> Sequence:
    return Sequence("chords", steps * step, [], Grid(step, steps, "1/16"), meter)


def run(opts: dict | None = None, steps: int = 16, key: Key = C_MAJOR, max_notes: int = 4, meter=None, keys=None):
    cls = G.get("chord_progression")
    cfg = cls.load_config(opts)
    res = cls(cfg.values).apply(G.GenContext(1, empty(steps, meter), key, keys if keys is not None else {1: key},
                                             random.Random(0), 1, max_notes))
    return res, cfg


def chords_of(res):
    """(start, length, pitch classes) of each event."""
    return [(e.start, e.length, sorted({n.pitch % 12 for n in e.notes})) for e in res.seq.events]


# ---------------------------------------------------------------- reading

def test_parse_roman_numerals():
    mode, ch = CP.parse("ii7 V7 Imaj7:2")
    assert mode == "major" and [c.degree for c in ch] == [2, 5, 1]
    assert [(c.quality, c.top, c.units) for c in ch] == [("min", 10, 1), ("maj", 10, 1), ("maj", 11, 2)]
    mode, ch = CP.parse("i–VI–III–VII")
    assert mode == "minor" and [c.quality for c in ch] == ["min", "maj", "maj", "maj"]
    _, ch = CP.parse("iiø7 vii°7 bVII #iv° V7sus4 III+ I6")
    assert (ch[0].quality, ch[0].top) == ("dim", 10) and (ch[1].quality, ch[1].top) == ("dim", 9)
    assert (ch[2].acc, ch[2].degree) == (-1, 7) and (ch[3].acc, ch[3].quality) == (1, "dim")
    assert (ch[4].quality, ch[4].top) == ("sus4", 10) and ch[5].quality == "aug" and ch[6].top == 9
    assert CP.parse("minor: ii V i")[0] == "minor" and CP.parse("major: i IV")[0] == "major"
    assert CP.parse("i I IV")[0] == "major"  # (a major tonic too: major)
    for bad in ("", "IIV", "Vi", "X7", "I:0", "C G Am"):
        with pytest.raises(ValueError):
            CP.parse(bad)


def test_unknown_progression_falls_back_with_a_note(cfgdir):
    _, cfg = run({"progression": "nonsense"})
    assert cfg.values["progression"] == "ii-V7-I" and any("progression" in n for n in cfg.notes)
    _, cfg = run({"voicing": "jazz", "velocity": 500, "tonic": "H"})
    assert cfg.values["voicing"] == "triad" and cfg.values["velocity"] == 127 and cfg.values["tonic"] == "key"


# ---------------------------------------------------------------- the roots in the key

def test_roots_in_major_and_minor(cfgdir):
    res, _ = run({"progression": "I-IV-V-I"}, key=Key(7, "major"))  # (G major)
    assert [c[2] for c in chords_of(res)] == [[2, 7, 11], [0, 4, 7], [2, 6, 9], [2, 7, 11]]
    res, _ = run({"progression": "i-VI-III-VII"}, key=Key(9, "natural minor"))  # Am F C G
    assert [c[2] for c in chords_of(res)] == [[0, 4, 9], [0, 5, 9], [0, 4, 7], [2, 7, 11]]
    assert "Am-F-C-G in A natural minor" in res.summary[0]
    res, _ = run({"progression": "iiø7-V7-i", "voicing": "as written"}, key=Key(0, "natural minor"))
    assert [c[2] for c in chords_of(res)] == [[0, 2, 5, 8], [2, 5, 7, 11], [0, 3, 7]]  # Dø7 G7 (B natural) Cm
    assert "Dø7-G7-Cm" in res.summary[0]


def test_minor_progression_on_a_major_key_and_tonic(cfgdir):
    res, _ = run({"progression": "i-VI-III-VII"})
    assert "minor progression" in res.scale_note and [0, 3, 7] == chords_of(res)[0][2]
    res, _ = run({"progression": "I-IV-V-I", "tonic": "D"})
    assert chords_of(res)[0][2] == [2, 6, 9] and "asked for" in res.scale_note
    res, _ = run({"progression": "I-IV-V-I"}, key=Key(5, "chromatic"), keys={})
    assert chords_of(res)[0][2] == [0, 5, 9]  # (F: the root of a chromatic key)
    res, _ = run({"progression": "I-IV-V-I"}, key=Key(0, "chromatic"), keys={2: Key(2, "major")})
    assert chords_of(res)[0][2] == [2, 6, 9] and "borrowed from track 2" in res.scale_note


def test_bVII_is_spelled_with_a_flat(cfgdir):
    res, _ = run({"progression": "I-bVII-IV-I"})
    assert "C-Bb-F-C" in res.summary[0]


# ---------------------------------------------------------------- time

@pytest.mark.parametrize("steps,length", [(16, Fraction(1)), (32, Fraction(2)), (64, Fraction(4)), (8, Fraction(1, 2))])
def test_auto_chord_length_fills_the_pattern(cfgdir, steps, length):
    res, _ = run({"progression": "I-IV-V-I"}, steps=steps)
    ev = res.seq.events
    assert [e.start for e in ev] == [k * length for k in range(4)] and all(e.length == length for e in ev)
    assert res.seq.length == Fraction(steps, 4) and res.seq.grid.steps == steps


def test_weighted_chords_and_repeat(cfgdir):
    res, _ = run({}, steps=64)  # ii7 V7 Imaj7:2 -> 4 whole notes, I for two
    assert [(e.start, e.length) for e in res.seq.events] == [(0, 4), (4, 4), (8, 8)]
    res, _ = run({"progression": "I-IV-V-I", "chord_length": "quarter"}, steps=32)
    assert len(res.seq.events) == 8 and "2 time(s)" in res.summary[1]
    res, _ = run({"progression": "I-IV-V-I", "chord_length": "quarter", "repeat": False}, steps=32)
    assert len(res.seq.events) == 4 and res.seq.events[-1].end == 4


def test_three_four_and_every_beat(cfgdir):
    res, _ = run({"progression": "I-IV-V-I"}, steps=48, meter=Meter(3, 4))
    assert [e.length for e in res.seq.events] == [3] * 4 and "a bar each" in res.summary[1]
    res, _ = run({"progression": "I-IV-V-I", "rhythm": "every beat"}, steps=32)
    assert [e.start for e in res.seq.events] == list(range(8)) and all(e.length == 1 for e in res.seq.events)
    res, _ = run({"progression": "I-IV-V-I", "legato": 0.5}, steps=32)
    assert all(e.length == 1 for e in res.seq.events)


# ---------------------------------------------------------------- voicings

def test_voicings(cfgdir):
    def first(voicing, prog="ii-V7-I", **kw):
        res, _ = run({"progression": prog, "voicing": voicing, **kw})
        return res.seq.events

    assert sorted(n.pitch % 12 for n in first("triad")[1].notes) == [2, 7, 11]  # G, no F
    assert sorted(n.pitch % 12 for n in first("as written")[1].notes) == [2, 5, 7, 11]  # G7
    assert sorted(n.pitch % 12 for n in first("seventh", "I-IV-V-I")[0].notes) == [0, 4, 7, 11]  # Cmaj7
    assert sorted(n.pitch % 12 for n in first("seventh", "I-IV-V-I")[2].notes) == [2, 5, 7, 11]  # G7
    assert sorted(n.pitch % 12 for n in first("shell")[0].notes) == [0, 2, 5]  # Dm7: D F C
    assert sorted(n.pitch % 12 for n in first("no fifth")[1].notes) == [5, 7, 11]  # G7 without D
    ev = first("fifth in bass", "I-IV-V-I")
    assert all(min(n.pitch for n in e.notes) % 12 == r for e, r in zip(ev, [7, 0, 2, 7]))
    ev = first("power", "I-IV-V-I")
    assert [n.pitch - ev[0].notes[0].pitch for n in ev[0].notes] == [0, 7, 12]


def test_device_note_limit(cfgdir):
    res, _ = run({"progression": "I-IV-V-I", "voicing": "seventh", "bass_octave": True}, max_notes=4)
    assert all(len(e.notes) <= 4 for e in res.seq.events)
    assert sorted({n.pitch % 12 for n in res.seq.events[0].notes}) == [0, 4, 11]  # (the fifth went)
    res, _ = run({"progression": "I-IV-V-I", "voicing": "seventh", "bass_octave": True}, max_notes=16)
    assert len(res.seq.events[0].notes) == 5


# ---------------------------------------------------------------- voice leading and register

def total_movement(res):
    ev = res.seq.events
    return sum(CP.movement(tuple(a.pitches), tuple(b.pitches)) for a, b in zip(ev, ev[1:] + ev[:1]))


@pytest.mark.parametrize("prog", ["ii-V7-I", "I-IV-V-I", "I-V-vi-IV", "circle of fifths", "i-VI-III-VII"])
def test_smooth_moves_less_than_root_position(cfgdir, prog):
    smooth, _ = run({"progression": prog, "voicing": "seventh"})
    rooted, _ = run({"progression": prog, "voicing": "seventh", "voice_leading": "root position"})
    assert total_movement(smooth) < total_movement(rooted)


def test_root_position_and_bass_on_root(cfgdir):
    for vl in ("root position", "smooth, bass on root"):
        res, _ = run({"progression": "I-IV-V-I", "voice_leading": vl})
        assert [min(e.pitches) % 12 for e in res.seq.events] == [0, 5, 7, 0]


@pytest.mark.parametrize("register,low,high", [("low", 40, 64), ("middle", 52, 76), ("high", 64, 88)])
def test_register(cfgdir, register, low, high):
    for prog in ("ii-V7-I", "Pachelbel", "12-bar blues"):
        res, _ = run({"progression": prog, "register": register, "voicing": "seventh"}, steps=64)
        assert all(low <= p <= high for e in res.seq.events for p in e.pitches)
    res, _ = run({"register": "custom", "note_range": {"low": 72, "high": 90}})
    assert all(72 <= p <= 90 for e in res.seq.events for p in e.pitches)


# ---------------------------------------------------------------- through the session

def test_run_on_the_device(sloop):
    b, sim = sloop
    s = Session(b)
    r = s.engine.run_once(1, "chord_progression", {"progression": "I-IV-V-I", "voicing": "seventh",
                                                   "bass_octave": True})
    assert r["written"] and "I-IV-V-I" in r["changes"][0]
    seq = s.read(1)
    assert seq.events and all(len(e.notes) <= 4 for e in seq.events)
    assert s.undo(1) == "chord_progression"
