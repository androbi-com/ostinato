"""Any number of tracks (1..model.MAX_TRACKS): adding and removing them (the ones after a removed track move up one,
with all that is theirs), the virtual device playing them on channels of one or more ports, and a device with tracks
of its own (the FM-1) playing the tracks chosen for it."""
import json

import pytest

from ostinato.backends.virtual_gm import player as PL
from ostinato.backends.virtual_gm.backend import DeviceSetup, VirtualBackend
from ostinato.model import MAX_TRACKS
from ostinato.project import Project
from ostinato.session import Session
from test_virtual import ev, seq


@pytest.fixture
def virtual(cfgdir):
    (cfgdir / "virtual_gm").mkdir()
    (cfgdir / "virtual_gm" / "device.json").write_text('{"output": "none"}')
    b = VirtualBackend()
    b.start(None)
    yield b
    b.stop()


# ---------------------------------------------------------------------- the sequence

def test_an_empty_sequence_has_one_track():
    p = Project.default()
    assert [(t.track, t.kind) for t in p.tracks] == [(1, "melodic")]
    with pytest.raises(ValueError, match="at least one"):
        p.remove_track(1)


def test_tracks_added_and_removed_are_renumbered():
    p = Project.default()
    for k in ("drums", "melodic", "melodic"):
        p.add_track(k)
    p.signatures = {2: "7/8", 4: "3/4"}
    p.device_tracks = {"fm1_sloop": [1, 2, 4]}
    p.remove_track(3)
    assert [(t.track, t.kind) for t in p.tracks] == [(1, "melodic"), (2, "drums"), (3, "melodic")]
    assert p.signatures == {2: "7/8", 3: "3/4"} and p.device_tracks == {"fm1_sloop": [1, 2, 3]}
    q = Project.from_dict(json.loads(json.dumps(p.to_dict())))
    assert [t.kind for t in q.tracks] == ["melodic", "drums", "melodic"] and q.device_tracks == p.device_tracks
    while len(p.tracks) < MAX_TRACKS:
        p.add_track("melodic")
    with pytest.raises(ValueError, match=str(MAX_TRACKS)):
        p.add_track("drums")


def test_the_session_adds_and_removes_tracks(virtual):
    s = Session(virtual)
    assert [t.kind for t in s.tracks()] == ["melodic"]
    assert s.add_track("drums") == 2 and s.add_track() == 3 and s.add_track() == 4
    assert virtual.dev.kinds() == ["melodic", "drums", "melodic", "melodic"]  # (the virtual device takes them)
    assert "Standard" in s.instrument(2) and s.instrument(3) == "Acoustic Grand Piano"
    s.write(3, seq(ev(0, 60)), "three")
    s.write(4, seq(ev(0, 67)), "four")
    s.write(4, seq(ev(0, 69)), "four again")
    s.set_signature(4, "3/4")
    s.set_key(4, "D", "dorian")
    s.set_track_muted(4, True)
    s.set_sound(4, "Vibraphone")
    s.set_track_feel(4, 0.1)
    out = s.remove_track(3)
    assert "moved up one" in out and [t.kind for t in s.tracks()] == ["melodic", "drums", "melodic"]
    assert [e.pitches for e in s.read(3).sounding()] == [[69]] and s.undo_depth(3) == 2
    assert str(s.read(3).meter) == "3/4" and s.key(3).scale == "dorian" and s.track_muted(3)
    assert s.instrument(3) == "Vibraphone" and s.track_feels().get(3) is not None
    assert virtual.dev.kinds() == ["melodic", "drums", "melodic"]
    assert [e.pitches for e in s.undo(3) and s.read(3).sounding()] == [[67]]
    s.remove_track(2)
    s.remove_track(2)
    with pytest.raises(ValueError, match="at least one"):
        s.remove_track(1)
    assert Session(virtual).track_kinds() == ["melodic"]  # (kept)


def test_moved_to():
    from ostinato.project import moved_to

    assert [moved_to(n, 3, 4) for n in (1, 2, 3, 4, 5)] == [1, 2, 4, 3, 5]  # (one down: a swap)
    assert [moved_to(n, 4, 3) for n in (1, 2, 3, 4, 5)] == [1, 2, 4, 3, 5]  # (one up: the same)
    assert [moved_to(n, 1, 4) for n in (1, 2, 3, 4, 5)] == [4, 1, 2, 3, 5]
    assert [moved_to(n, 5, 2) for n in (1, 2, 3, 4, 5)] == [1, 3, 4, 5, 2]


def test_the_session_moves_a_track(virtual):
    s = Session(virtual)
    s.add_track()
    s.add_track("drums")
    s.add_track()
    s.write(3, seq(ev(0, 36)), "kick")
    s.write(3, seq(ev(0, 38)), "snare")
    s.write(4, seq(ev(0, 67)), "four")
    s.set_signature(4, "3/4")
    s.set_key(4, "D", "dorian")
    s.set_track_muted(3, True)
    s.set_track_feel(3, 0.1)
    s.project.device_tracks = {"fm1_sloop": [1, 3]}
    out = s.move_track(3, 4)  # (the drums from 3 to 4)
    assert out == "track 3 (drums) moved to 4; track 4 moved to 3"
    assert [t.kind for t in s.tracks()] == ["melodic", "melodic", "melodic", "drums"]
    assert virtual.dev.kinds() == ["melodic", "melodic", "melodic", "drums"]  # (the device plays them so)
    assert [e.pitches for e in s.read(4).sounding()] == [[38]] and s.undo_depth(4) == 2 and s.track_muted(4)
    assert s.track_feels().get(4) is not None and s.track_feels().get(3) is None
    assert [e.pitches for e in s.read(3).sounding()] == [[67]] and str(s.read(3).meter) == "3/4"
    assert s.key(3).scale == "dorian" and s.project.device_tracks == {"fm1_sloop": [1, 4]}
    assert [e.pitches for e in s.undo(4) and s.read(4).sounding()] == [[36]]
    assert "tracks 1-3 renumbered (+1)" in s.move_track(4, 1)
    assert [t.kind for t in s.tracks()] == ["drums", "melodic", "melodic", "melodic"]
    assert s.move_track(1, 1) == "track 1 stays where it is"
    with pytest.raises(ValueError, match="cannot move to 5"):
        s.move_track(1, 5)
    assert Session(virtual).track_kinds() == ["drums", "melodic", "melodic", "melodic"]  # (kept)


def test_the_choices_follow_a_move(tmp_path):
    from ostinato.project import moved_to
    from ostinato.surfaces.hub import Choices

    c = Choices(tmp_path / "choices.json")
    c.choose(3, "rhythm_align")
    c.choose(4, "transpose")
    c.set_active(3)
    c.renumbered(lambda n: moved_to(n, 3, 4))
    assert c.algorithm(4) == "rhythm_align" and c.algorithm(3) == "transpose" and c.active == 4


# ---------------------------------------------------------------------- the virtual device

def test_routes_over_channels_and_ports():
    kinds = ["melodic"] * 17 + ["drums", "drums"]
    r = PL.routes(kinds, 9, ports=2)
    assert r[:3] == [(0, 0), (0, 1), (0, 2)] and r[9] == (0, 10) and r[14] == (0, 15)  # (channel 10 skipped)
    assert r[15] == (1, 0) and r[16] == (1, 1)  # (the next port)
    assert r[17] == (0, 9) and r[18] == (1, 9)  # (the drums: channel 10 of each port)
    assert PL.routes(kinds, 9, ports=1)[15] == (0, 0)  # (past the last port: shared)


def test_the_player_takes_any_tracks(tmp_path):
    from test_virtual import FakeOut

    outs = []

    def opener(name):
        outs.append(FakeOut())
        outs[-1].name = name
        return outs[-1]
    p = PL.Player(None, "loopMIDI A", names=lambda: ["loopMIDI A 1", "loopMIDI B 2"], opener=opener)
    p.start()
    assert p.kinds() == ["melodic"]
    p.handle("track", {"track": 0, "program": 5})
    st = p.handle("tracks", {"kinds": ["melodic"] * 16 + ["drums"]})
    assert st["project"]["tracks"][0]["program"] == 5 and st["routes"][15] == [0, 0]  # (one port: shared)
    p.handle("config", {"outputs": ["loopMIDI B"]})
    st = p.handle("tracks", {"kinds": ["melodic"] * 16 + ["drums"]})
    assert st["routes"][15] == [1, 0] and st["routes"][16] == [0, 9]
    p.handle("pattern", {"track": 15, "seq": PL.seq_to_dict(seq(ev(0, 60)))})
    p.handle("tempo", {"tempo": 240})
    p.handle("play", {})
    from conftest import wait_for

    assert len(outs) == 2 and wait_for(lambda: [0x90, 60, 100] in outs[1].sent)  # (track 16 on the second port)
    p.handle("stop", {})
    with pytest.raises(ValueError):
        p.handle("tracks", {"kinds": []})
    p.close()


def test_the_channels_of_before_become_the_drum_channel(cfgdir):
    (cfgdir / "virtual_gm").mkdir()
    path = cfgdir / "virtual_gm" / "device.json"
    path.write_text(json.dumps({"output": "none", "channels": {"track_1": 1, "track_2": 2, "track_3": 3, "track_4": 11}}))
    c = DeviceSetup.load_config()
    assert c.values["drum_channel"] == 11 and not c.notes and "channels" not in json.loads(path.read_text())


# ---------------------------------------------------------------------- a device with tracks of its own

def test_the_fm1_plays_the_tracks_chosen(virtual, sloop):
    s, (b, sim) = Session(virtual), sloop
    for k in ("drums", "melodic", "melodic", "melodic", "drums"):
        s.add_track(k)
    for t, pitch in ((1, 60), (3, 62), (4, 64), (5, 65)):
        s.write(t, seq(ev(0, pitch)), "m")
    s.write(2, seq(ev(0, 36), kind="drums"), "d")
    s.write(6, seq(ev(0, 38), kind="drums"), "d")
    f = Session(b, previous=s)
    ch = f.device_choice_info()
    assert ch["max"] == {"melodic": 3, "drums": 1} and ch["default"]
    assert ch["chosen"] == [1, 2, 3, 4] and ch["map"] == {"1": 1, "3": 2, "4": 3, "2": 4}  # (the drums on track 4)
    assert not any(f.fit_report().values())  # (track 5 and 6: not played, not in the way)
    f.send_to_device()
    assert [e.pitches for e in b.reader.read(2).sounding()] == [[62]] and \
        [e.pitches for e in b.reader.read(4).sounding()] == [[36]]
    f.set_device_tracks([5, 6])
    assert f.backend.to_device() == {5: 1, 6: 4} and f.link == "on"
    assert [e.pitches for e in b.reader.read(1).sounding()] == [[65]] and b.reader.read(2).sounding() == [] and \
        [e.pitches for e in b.reader.read(4).sounding()] == [[38]]  # (the device's tracks left over: emptied)
    with pytest.raises(ValueError, match="1 drum track"):
        f.set_device_tracks([2, 6])
    assert f.track_level(1).text and f.read(1).sounding()  # (a track not played: Ostinato's own mix and notes)
    f.remove_track(1)  # (the choice follows: 4, 5)
    assert f.project.device_tracks["fm1_sloop"] == [4, 5]
    f.set_device_tracks(None)
    assert f.device_choice_info()["default"]
