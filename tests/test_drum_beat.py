"""drum_beat: its presets (the beats, the text they are written in), a track's beat kept as one, replaced, deleted;
and the old name initialize_fotf."""
from fractions import Fraction as F

import pytest

from ostinato import generative as G
from ostinato.generative import drum_beat as DB
from ostinato.generative.base import GenContext
from ostinato.model import Event, Grid, Note, Sequence
from ostinato.music import meter as MT


def drums(steps=16, step=F(1, 4), sig="4/4", events=()):
    return Sequence("drums", step * steps, list(events), Grid(step, steps, "x"), MT.parse(sig))


def run(preset, seq):
    return G.get("drum_beat")({"preset": preset}).apply(GenContext(4, seq, None))


def hits(seq, pitch):
    return [int(e.start / seq.grid.step) for e in seq.events if pitch in e.pitches]


def test_every_preset_is_a_beat(cfgdir):
    presets = DB.DrumBeat.load_config().values["presets"]
    assert list(presets)[0] == "four on the floor"
    assert {"straight 8ths", "disco", "funk", "bossa nova", "samba", "salsa"} <= set(presets)
    for name in presets:
        res = run(name, drums(32))
        assert res.seq.events and name in res.summary[0], name


def test_beats_repeat_and_keep_the_pattern(cfgdir):
    res = run("disco", drums(32))
    s = res.seq
    assert s.grid.steps == 32 and hits(s, 36) == list(range(0, 32, 4)) and hits(s, 46) == list(range(2, 32, 4))
    assert hits(s, 38) == [4, 12, 20, 28]
    salsa = run("salsa", drums(16)).seq  # (a 2-bar beat in a bar: its first bar)
    assert hits(salsa, 75) == [4, 8]
    coarse = run("straight 16ths", drums(8, F(1, 2)))  # (eighths: the sixteenths in between left out)
    assert hits(coarse.seq, 42) == list(range(8)) and "left out" in coarse.summary[0]
    shuffle = run("shuffle", drums(12, F(1, 3)))
    assert hits(shuffle.seq, 42) == [0, 2, 3, 5, 6, 8, 9, 11]


def test_text_and_levels():
    step, lanes = DB.parse("1/8: Kick x.x. | open hat ..X. ; 38 o...")
    assert step == F(1, 2) and lanes == [(36, "x.x."), (46, "..X."), (38, "o...")]
    seq = drums(8, F(1, 2))
    events, _ = DB.render("1/8: kick X... | snare ..o.", seq)
    assert events[0].notes[0].velocity == DB.ACCENT and events[1].notes[0].velocity == DB.GHOST
    for bad in ("", "kick", "bongo-drum x...", "x..."):
        with pytest.raises(ValueError):
            DB.parse(bad)


def test_capture_round_trip():
    seq = drums(16, events=[Event(F(k, 4), F(1, 4), [Note(36, 120, "hard")]) for k in (0, 8)]
                + [Event(F(k, 4), F(1, 4), [Note(42)]) for k in range(0, 16, 2)]
                + [Event(F(3, 4), F(1, 4), [Note(38, 40)])])
    text = DB.capture(seq)
    assert text == "kick X.......X....... | snare ...o............ | closed hat x.x.x.x.x.x.x.x."
    again, _ = DB.render(text, drums(16))
    want = {}
    for e in seq.events:
        want.setdefault(e.start, []).extend(e.pitches)
    assert [(e.start, e.pitches) for e in again] == [(t, sorted(p)) for t, p in sorted(want.items())]
    assert DB.capture(drums(6, F(1, 3), events=[Event(F(0), F(1, 3), [Note(36)])])) == "1/8T: kick x....."


def test_save_replace_delete(cfgdir):
    assert "added" in DB.save_preset("mine", "kick x.x.")
    cfg = DB.DrumBeat.load_config().values
    assert cfg["presets"]["mine"] == "kick x.x." and cfg["preset"] == "mine"
    with pytest.raises(FileExistsError):
        DB.save_preset("mine", "kick x...")
    assert "replaced" in DB.save_preset("mine", "kick x...", replace=True)
    assert "replaced" in DB.save_preset("disco", "kick xxxx", replace=True)  # (a preset of its own: replaced too)
    assert DB.DrumBeat.load_config().values["presets"]["disco"] == "kick xxxx"
    with pytest.raises(ValueError):
        DB.save_preset("nonsense", "kick")
    assert "deleted" in DB.delete_preset("disco")  # (the one chosen: the first is chosen then)
    cfg = DB.DrumBeat.load_config().values
    assert "disco" not in cfg["presets"] and cfg["preset"] == "four on the floor"
    assert "deleted" in DB.delete_preset("mine")
    with pytest.raises(KeyError):
        DB.delete_preset("mine")


def test_old_name(cfgdir):
    assert G.get("initialize_fotf") is G.get("drum_beat")
