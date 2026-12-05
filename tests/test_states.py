"""Saved sequences (ostinato.states) with the simulated FM-1 connected: Ostinato's sequence to a file, loaded back
(it becomes Ostinato's sequence, and the linked FM-1 plays it), the FM-1's exact copy, undo."""
import json

import pytest

from ostinato import states as ST
from ostinato.backends.fm1_sloop import protocol as P
from ostinato.session import Session


def notes(sim, t):
    return [list(s.active_notes) for s in sim.tracks[t]["steps"]]


def test_save_writes_a_complete_file(sloop, cfgdir):
    b, sim = sloop
    s = Session(b)
    saved, warnings = s.save_state("first", "a test", exact=True)
    assert not warnings
    p = ST.states_dir() / "first.json"
    assert saved.path == p and p.exists()
    data = json.loads(p.read_text(encoding="utf-8"))
    assert data["ostinato_state"] == 2 and data["name"] == "first" and data["note"] == "a test"
    assert [t["track"] for t in data["sequence"]["tracks"]] == [1, 2, 3, 4]
    assert data["sequence"]["tracks"][3]["kind"] == "drums" and data["made_with"]["backend"] == b.name
    assert data["exact"] and data["exact"]["length"] > 0  # (the FM-1's own copy, asked for)
    assert not s.save_state("second")[0].data["exact"]  # (not unless asked)
    assert {"first", "second"} <= {x["name"] for x in ST.list_states()}
    with pytest.raises(ST.StateError, match="exists"):
        s.save_state("first", overwrite=False)


def test_load_makes_it_ostinatos_and_the_fm1_plays_it(sloop):
    b, sim = sloop
    s = Session(b)
    assert s.link == "on"
    before1, before4 = notes(sim, 0), [d.on for d in sim.dsteps]
    lvl_before = sim.tracks[1]["p"][0]
    sound2 = s.instrument(2)
    s.save_state("song")
    s.clear(1)
    s.clear(4, note_only="HAT")
    s.set_sound(2, "WURLI")
    s.set_track_level(2, "-30dB")
    s.set_tempo(140)
    diff = "\n".join(s.compare_state("song"))
    assert "track 1: notes differ" in diff and "sound" in diff and "mix differs" in diff and "tempo" in diff
    out = s.load_state("song")
    assert s.link == "on"  # ("song" is the current sequence: back to it as kept)
    assert notes(sim, 0) == before1 and [d.on for d in sim.dsteps] == before4  # (on the FM-1)
    assert sim.tracks[1]["p"][0] == lvl_before and s.instrument(2) == sound2 and s.tempo() == b.tempo.tempo()
    assert [x for x in s.compare_state() if not x.endswith("as saved")] == []
    b.dev._read_tracks_header()  # (as a late RELOAD push of the preset does, at any time after)
    assert [x for x in s.compare_state() if not x.endswith("as saved")] == []
    assert s.undo(1) == "load song" and not any(notes(sim, 0)[:16])  # (the notes can be undone per track)
    from ostinato import projects as PJ

    assert PJ.current_sequence() == "song"


def test_too_long_for_the_fm1(sloop):
    """A sequence longer than the FM-1 takes is Ostinato's when loaded; the FM-1 keeps what it had, the link waits."""
    from ostinato.project import Project

    b, sim = sloop
    s = Session(b)
    before = notes(sim, 0)
    s.save_state("short")
    data = json.loads((ST.states_dir() / "short.json").read_text(encoding="utf-8"))
    p = Project.from_dict(data["sequence"])
    t = p.track(1)
    t.seq.grid.steps, t.seq.length = 256, t.seq.grid.step * 256
    data["sequence"] = p.to_dict()
    (ST.states_dir() / "long.json").write_text(json.dumps(data), encoding="utf-8")
    out = s.load_state("long", backup=False)
    assert "not on the device" in out[-1] and "256 steps" in out[-1] and s.link == "waits"
    assert s.read(1).grid.steps == 256 and notes(sim, 0) == before  # (Ostinato's; the FM-1 untouched)
    assert s.fit_report()[1] and not s.fit_report()[2]


def test_restore_exact(sloop):
    b, sim = sloop
    s = Session(b)
    before = notes(sim, 0)
    s.save_state("x", exact=True)
    s.clear(1)
    sim.playing = True
    with pytest.raises(ValueError, match="stop the song"):
        s.restore_exact("x")
    sim.playing = False
    out = s.restore_exact("x")
    assert notes(sim, 0) == before and "linked" in out[-1]
    assert [list(x.active_notes) for x in b.dev.state.tracks[0].steps] == before  # re-read after loading
    assert [e.pitches for e in s.read(1).sounding()] != []  # (taken into Ostinato)


def test_bad_names_and_files(sloop, cfgdir):
    b, sim = sloop
    s = Session(b)
    with pytest.raises(ST.StateError):
        ST.path_for("a:b*")  # (not a usable file name)
    with pytest.raises(ST.StateError, match="no saved sequence"):
        s.load_state("nothing")
    (ST.states_dir() / "junk.json").write_text("{}")
    with pytest.raises(ST.StateError, match="not an Ostinato sequence"):
        s.load_state("junk")
    p = cfgdir / "elsewhere" / "mine.json"
    s.save_state(str(p))
    assert p.exists() and ST.read(str(p)).name == str(p)


def test_protocol_encoders():
    assert P.u35dec(P.u35enc(0xDEADBEEF)) == 0xDEADBEEF
    cmd, args = P.req.lock_set(1, 2, 3)
    assert cmd == P.Cmd.LOCK_SET and args == [1, 2, 3]
    assert P.req.micro_set(0, 4, -40)[1] == [0, 4, 32]
    assert P.parse_bk_get([0, 0, *P.u35enc(256), 3, 0, *P.pack7(b"abc")])["data"] == b"abc"
