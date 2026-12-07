"""Scenes and exports (ostinato.states) with the simulated FM-1 connected: a scene started (the linked FM-1 plays
it), the project exported to a file and taken back in, the FM-1's exact copy in an export."""
import json

import pytest

from ostinato import states as ST
from ostinato.backends.fm1_sloop import protocol as P
from ostinato.session import Session


def notes(sim, t):
    return [list(s.active_notes) for s in sim.tracks[t]["steps"]]


def test_export_writes_a_complete_file(sloop, cfgdir):
    b, sim = sloop
    s = Session(b)
    p = cfgdir / "exports" / "first.json"
    saved, warnings = s.save_state(str(p), "a test", exact=True)
    assert not warnings and saved.path == p and p.exists()
    data = json.loads(p.read_text(encoding="utf-8"))
    assert data["ostinato_state"] == 3 and data["name"] == "first" and data["note"] == "a test"
    assert [t["track"] for t in data["project"]["tracks"]] == [1, 2, 3, 4]
    assert data["project"]["tracks"][3]["kind"] == "drums" and data["made_with"]["backend"] == b.name
    assert data["exact"] and data["exact"]["length"] > 0  # (the FM-1's own copy, asked for)
    assert s.save_state("second")[0].exact is None  # (a scene: no exact copy)
    assert {"second"} <= {x["name"] for x in ST.list_states(s.project)}
    with pytest.raises(ST.StateError, match="exists"):
        s.save_state(str(p), overwrite=False)
    with pytest.raises(ST.StateError, match="exists"):
        s.save_state("Scene 1", overwrite=False)
    with pytest.raises(ST.StateError, match="export"):
        s.save_state("third", exact=True)


def test_a_scene_is_started_and_the_fm1_plays_it(sloop):
    b, sim = sloop
    s = Session(b)
    assert s.link == "on"
    before1, before4 = notes(sim, 0), [d.on for d in sim.dsteps]
    s.save_state("song")
    s.new_sequence("other")
    assert not any(notes(sim, 0)[:16])
    s.set_sound(2, "WURLI")
    s.set_track_level(2, "-30dB")
    lvl = sim.tracks[1]["p"][0]
    assert any("has '" in x for x in s.compare_state("song"))  # (another clip: the one 'song' has)
    s.load_state("song")
    assert s.link == "on" and s.project.scene == "song"
    assert notes(sim, 0) == before1 and [d.on for d in sim.dsteps] == before4  # (on the FM-1)
    assert sim.tracks[1]["p"][0] == lvl and "WURLI" in s.instrument(2)  # (the track's: it stays)
    assert all("as in 'song'" in x for x in s.compare_state())
    b.dev._read_tracks_header()  # (as a late RELOAD push of the preset does, at any time after)
    assert all("as in 'song'" in x for x in s.compare_state())


def test_a_stopped_track_on_the_fm1(sloop):
    """The FM-1 plays nothing on a stopped track; taking the device's sequence leaves the stopped one as it is."""
    b, sim = sloop
    s = Session(b)
    before = notes(sim, 0)
    assert any(before[:16])
    s.stop_track(1)
    assert not any(notes(sim, 0)[:16]) and s.link == "on"
    s.take_from_device()
    assert [list(x.pitches) for x in s.read(1).events] and s.project.track(1).stopped
    s.attach()
    assert s.link == "on"  # (the device holds what Ostinato plays: nothing on track 1)
    s.play_sequence(1, s.project.track(1).clip.name)
    assert notes(sim, 0) == before


def test_too_long_for_the_fm1(sloop, cfgdir):
    """A sequence longer than the FM-1 takes is Ostinato's when started; the FM-1 keeps what it had, the link
    waits."""
    b, sim = sloop
    s = Session(b)
    before = notes(sim, 0)
    p = cfgdir / "long.json"
    s.save_state(str(p))
    data = json.loads(p.read_text(encoding="utf-8"))
    g = data["project"]["tracks"][0]["sequences"][0]["seq"]
    g["grid"]["steps"], g["length"] = 256, str(256 * 0.25)
    g["length"] = "64"
    p.write_text(json.dumps(data), encoding="utf-8")
    out = s.load_state(str(p))
    assert "not on the device" in out[-1] and "256 steps" in out[-1] and s.link == "waits"
    assert s.read(1).grid.steps == 256 and notes(sim, 0) == before  # (Ostinato's; the FM-1 untouched)
    assert s.fit_report()[1] and not s.fit_report()[2]


def test_restore_exact(sloop, cfgdir):
    b, sim = sloop
    s = Session(b)
    before = notes(sim, 0)
    p = str(cfgdir / "x.json")
    s.save_state(p, exact=True)
    s.clear(1)
    sim.playing = True
    with pytest.raises(ValueError, match="stop the song"):
        s.restore_exact(p)
    sim.playing = False
    out = s.restore_exact(p)
    assert notes(sim, 0) == before and "linked" in out[-1]
    assert [list(x.active_notes) for x in b.dev.state.tracks[0].steps] == before  # re-read after loading
    assert [e.pitches for e in s.read(1).sounding()] != []  # (taken into Ostinato)


def test_bad_names_and_files(sloop, cfgdir):
    b, sim = sloop
    s = Session(b)
    with pytest.raises(ST.StateError, match="no scene 'nothing'"):
        s.load_state("nothing")
    (cfgdir / "junk.json").write_text("{}")
    with pytest.raises(ST.StateError, match="not an Ostinato file"):
        s.load_state(str(cfgdir / "junk.json"))
    with pytest.raises(ValueError, match="usable"):
        s.save_state("a:b*")
    p = cfgdir / "elsewhere" / "mine.json"
    s.save_state(str(p))
    assert p.exists() and ST.read(str(p)).name == "mine"


def test_protocol_encoders():
    assert P.u35dec(P.u35enc(0xDEADBEEF)) == 0xDEADBEEF
    cmd, args = P.req.lock_set(1, 2, 3)
    assert cmd == P.Cmd.LOCK_SET and args == [1, 2, 3]
    assert P.req.micro_set(0, 4, -40)[1] == [0, 4, 32]
    assert P.parse_bk_get([0, 0, *P.u35enc(256), 3, 0, *P.pack7(b"abc")])["data"] == b"abc"
