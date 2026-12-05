"""Projects (ostinato.projects): sequences in a project, one of them the current one (Ostinato's sequence); the saved
sequences from before become the project "Demo"."""
import json

import pytest

from ostinato import projects as PJ
from ostinato import states as ST
from ostinato.backends.virtual_gm.backend import VirtualBackend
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


def test_old_saved_sequences_become_the_demo_project(cfgdir):
    (cfgdir / "states").mkdir()
    for name, at in (("newer", "2026-02-01 10:00:00"), ("older", "2026-01-01 10:00:00")):
        (cfgdir / "states" / f"{name}.json").write_text(json.dumps({"ostinato_state": 2, "saved_at": at}))
    assert PJ.current() == "Demo" and PJ.sequences() == ["older", "newer"]  # (oldest first)
    assert not (cfgdir / "states").exists() and (cfgdir / "projects" / "Demo" / "sequences" / "older.json").exists()


def test_a_fresh_start_has_one_project(cfgdir):
    assert PJ.current() == "Project 1" and PJ.sequences() == [] and PJ.list_projects() == ["Project 1"]


def test_switching_sequences_keeps_the_edits(virtual):
    s = Session(virtual)
    first = PJ.current_sequence()
    assert first == "Sequence 1" and PJ.sequences() == ["Sequence 1"]  # (Ostinato's sequence became one)
    s.write(1, seq(ev(0, 60)), "a")
    out = s.new_sequence("B")
    assert PJ.current_sequence() == "B" and s.read(1).sounding() == [] and any("kept" in x for x in out)
    s.write(1, seq(ev(4, 64)), "b")
    s.load_state(first)  # (B kept, Sequence 1 as it was left)
    assert [e.start for e in s.read(1).sounding()] == [0] and PJ.current_sequence() == first
    s.load_state("B")
    assert [e.pitches for e in s.read(1).sounding()] == [[64]]
    assert PJ.sequences() == ["Sequence 1", "B"]
    s.write(1, seq(ev(8, 67)), "c")
    s.load_state("B")  # (the current one again: back to it as kept)
    assert [e.pitches for e in s.read(1).sounding()] == [[64]]
    with pytest.raises(ST.StateError, match="current sequence"):
        ST.delete("B")
    ST.delete(first)
    assert PJ.sequences() == ["B"]


def test_moving_a_sequence(virtual):
    s = Session(virtual)
    s.new_sequence("B")
    s.new_sequence("C")
    assert PJ.sequences() == ["Sequence 1", "B", "C"]
    assert s.move_sequence("C", 1) == "'C' is now sequence 1: 1 C, 2 Sequence 1, 3 B"
    assert s.move_sequence("C", 2).endswith("1 Sequence 1, 2 C, 3 B") and PJ.current_sequence() == "C"
    assert s.move_sequence("C", 2) == "'C' is sequence 2 already"
    with pytest.raises(PJ.ProjectError, match="no place 4"):
        s.move_sequence("B", 4)
    with pytest.raises(PJ.ProjectError, match="no sequence 'X'"):
        s.move_sequence("X", 1)
    s.load_state("B")  # (switching keeps the order)
    assert PJ.sequences() == ["Sequence 1", "C", "B"]


def test_new_and_open_projects(virtual):
    s = Session(virtual)
    s.write(1, seq(ev(0, 60)), "a")
    s.set_tempo(90)
    home = PJ.current()
    s.new_project("Gig")
    assert PJ.current() == "Gig" and PJ.sequences() == ["Sequence 1"] and s.read(1).sounding() == []
    assert s.tempo() == 120
    with pytest.raises(PJ.ProjectError, match="exists"):
        s.new_project("gig")
    s.open_project(home)
    assert [e.start for e in s.read(1).sounding()] == [0] and s.tempo() == 90  # (kept when it was left)
    assert s.project_info()["projects"] == sorted([home, "Gig"], key=str.lower)


def test_the_projects_folder_is_offered_then_used(virtual, cfgdir, tmp_path):
    s = Session(virtual)
    target = tmp_path / "Documents" / "Ostinato"  # (conftest: the test's own Documents/Ostinato)
    info = s.project_info()
    assert info["offer_folder"] == str(target) and info["folder"] == str(cfgdir / "projects")
    s.write(1, seq(ev(0, 60)), "a")
    s.new_project("Gig")
    s.adopt_folder()
    assert sorted(p.name for p in target.iterdir()) == ["Gig", "Project 1"] and not (cfgdir / "projects").exists()
    info = s.project_info()
    assert info["offer_folder"] is None and info["folder"] == str(target) and info["name"] == "Gig"
    assert ST.states_dir() == target / "Gig" / "sequences"
    s.open_project("Project 1")
    assert [e.start for e in s.read(1).sounding()] == [0]


def test_moving_to_the_folder_keeps_the_project_in_use(virtual, cfgdir):
    """The project in use was once kept in projects/current.json (the old place): the move keeps it in use."""
    s = Session(virtual)
    s.new_project("Xmas")
    (cfgdir / "current_project.json").unlink()
    (cfgdir / "projects" / "current.json").write_text(json.dumps({"project": "Xmas"}))
    assert PJ.current() == "Xmas"
    s.adopt_folder()
    assert PJ.current() == "Xmas" and s.project_info()["name"] == "Xmas"


def test_a_switch_keeps_the_sequence_where_it_belongs(virtual, cfgdir):
    """Even when the files name another project as in use meanwhile, the sequence left goes into its own file."""
    s = Session(virtual)
    s.new_project("A")
    s.write(1, seq(ev(0, 60)), "a")
    s.new_project("B")
    s.write(1, seq(ev(4, 64)), "b")
    (cfgdir / "current_project.json").write_text(json.dumps({"project": "A"}))  # (out of step with Ostinato)
    s.new_sequence("Other")  # (in A now: B's sequence is kept in B, not over A's)
    assert [e.pitches for e in ST.seq_from_dict(json.loads(
        (cfgdir / "projects" / "A" / "sequences" / "Sequence 1.json").read_text())["sequence"]["tracks"][0]["seq"])
        .sounding()] == [[60]]
    assert [e.pitches for e in ST.seq_from_dict(json.loads(
        (cfgdir / "projects" / "B" / "sequences" / "Sequence 1.json").read_text())["sequence"]["tracks"][0]["seq"])
        .sounding()] == [[64]]


def test_rename_and_delete_sequences(virtual):
    s = Session(virtual)
    s.write(1, seq(ev(0, 60)), "a")
    s.save_state("Verse")  # (save as: the current one)
    s.new_sequence("Chorus")
    assert PJ.sequences() == ["Sequence 1", "Verse", "Chorus"]
    s.rename_sequence("Verse", "Intro")
    assert PJ.sequences() == ["Sequence 1", "Intro", "Chorus"] and ST.read("Intro").data["name"] == "Intro"
    with pytest.raises(ST.StateError, match="exists"):
        s.rename_sequence("Intro", "Chorus")
    out = s.delete_sequence("Chorus")  # (the current one: the one next to it opens)
    assert PJ.current_sequence() == "Intro" and PJ.sequences() == ["Sequence 1", "Intro"] and "deleted" in out[0]
    assert [e.start for e in s.read(1).sounding()] == [0]
    s.delete_sequence("Sequence 1")
    with pytest.raises(ST.StateError, match="only sequence"):
        s.delete_sequence("Intro")


def test_a_new_project_starts_as_empty_as_can_be(virtual):
    """One melodic track with a piano, no key, nothing to undo from the sequence left."""
    s = Session(virtual)
    s.write(1, seq(ev(0, 60)), "a")
    s.set_sound(1, "Vibraphone")
    s.add_track("drums")
    s.set_key(None, "D", "major")
    assert s.undo_depth(1) == 1
    s.new_project("Fresh")
    assert [(t.kind, t.instrument) for t in s.tracks()] == [("melodic", "Acoustic Grand Piano")]
    assert s.shared_key().scale == "chromatic" and s.undo_depth(1) == 0
    s.write(1, seq(ev(0, 60)), "b")
    s.new_sequence("Second")
    assert s.instrument(1) == "Acoustic Grand Piano" and s.undo_depth(1) == 0 and len(s.tracks()) == 1
    assert "Standard" in s.instrument(s.add_track("drums"))  # (a new drum track: the standard kit)


def test_a_file_from_elsewhere_is_copied_into_the_project(virtual, tmp_path):
    s = Session(virtual)
    s.write(1, seq(ev(0, 60)), "a")
    p = tmp_path / "outside" / "tune.json"
    s.save_state(str(p))
    assert PJ.current_sequence() == "Sequence 1"  # (an export: the current one stays)
    out = s.load_state(str(p))
    assert PJ.current_sequence() == "tune" and "copied into the project" in out[0]
