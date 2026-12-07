"""Scenes and exports (ostinato.states) with the virtual device: a scene started (the device plays it), the project
exported to a file and taken back in."""
import json

import pytest

from ostinato import states as ST
from ostinato.session import Session


def notes(b, t):
    """What the device has on the track."""
    return [e.pitches for e in b.dev.seq(t).events]


def test_export_writes_a_complete_file(device, cfgdir):
    b = device
    s = Session(b)
    p = cfgdir / "exports" / "first.json"
    saved, warnings = s.save_state(str(p), "a test")
    assert not warnings and saved.path == p and p.exists()
    data = json.loads(p.read_text(encoding="utf-8"))
    assert data["ostinato_state"] == 3 and data["name"] == "first" and data["note"] == "a test"
    assert [t["track"] for t in data["project"]["tracks"]] == [1, 2, 3, 4]
    assert data["project"]["tracks"][3]["kind"] == "drums" and data["made_with"]["backend"] == b.name
    s.save_state("second")
    assert {"second"} <= {x["name"] for x in ST.list_states(s.project)}
    with pytest.raises(ST.StateError, match="exists"):
        s.save_state(str(p), overwrite=False)
    with pytest.raises(ST.StateError, match="exists"):
        s.save_state("Scene 1", overwrite=False)


def test_a_scene_is_started_and_the_device_plays_it(device):
    b = device
    s = Session(b)
    assert s.link == "on"
    before1, before4 = notes(b, 1), notes(b, 4)
    s.save_state("song")
    s.new_sequence("other")
    assert notes(b, 1) == []
    s.set_sound(2, "Bright Acoustic Piano")
    lvl = s.set_track_level(2, "-30dB")[1].value
    assert any("has '" in x for x in s.compare_state("song"))  # (another clip: the one 'song' has)
    s.load_state("song")
    assert s.link == "on" and s.project.scene == "song"
    assert notes(b, 1) == before1 and notes(b, 4) == before4  # (on the device)
    assert b.mixer.level(2).value == lvl and s.instrument(2) == "Bright Acoustic Piano"  # (the track's: it stays)
    assert all("as in 'song'" in x for x in s.compare_state())


def test_a_stopped_track_on_the_device(device):
    """The device plays nothing on a stopped track; its clip is kept, and plays again when started."""
    b = device
    s = Session(b)
    before = notes(b, 1)
    assert before
    s.stop_track(1)
    assert notes(b, 1) == [] and s.link == "on"
    assert [list(x.pitches) for x in s.read(1).events] and s.project.track(1).stopped  # (still edited)
    s.play_sequence(1, s.project.track(1).clip.name)
    assert notes(b, 1) == before


def test_bad_names_and_files(device, cfgdir):
    b = device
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