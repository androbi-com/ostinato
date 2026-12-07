"""Projects (ostinato.projects, ostinato.project): tracks with sequences of their own, scenes that start them
together; kept in the project's folder as they change. Projects of before (a folder of sequences, each with all the
tracks) become projects of now when first read; the saved sequences from before projects become the project "Demo"."""
import json

import pytest

from ostinato import projects as PJ
from ostinato import states as ST
from ostinato.backends.virtual_gm.backend import VirtualBackend
from ostinato.project import Project, empty_seq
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


def pitches(s: Session, track: int):
    return [e.pitches for e in s.read(track).sounding()]


# ---------------------------------------------------------------- as kept before tracks had sequences of their own
def old_track(n, kind="melodic", notes=(), sound=None, **kw):
    drums = kind == "drums"
    return {"track": n, "kind": kind, "sound": sound, "level_db": 0.0, "pan": 0, "muted": False,
            "seq": ST.seq_to_dict(seq(*[ev(i * 4, p) for i, p in enumerate(notes)], kind="drums" if drums else
                                      "melodic")), **kw}


def old_file(name, tracks, at="2026-01-01 10:00:00", tempo=120.0, keys=None, signatures=None):
    return {"ostinato_state": 2, "name": name, "note": "", "saved_at": at, "made_with": {},
            "sequence": {"format": 1, "tempo": tempo, "tracks": tracks, "signatures": signatures or {},
                         "grooves": None, "device_tracks": {}},
            "keys": keys or {"shared": [0, "major"], "tracks": {}}, "exact": None}


def old_project(cfgdir, name, files: dict, order, current):
    d = cfgdir / "projects" / name
    (d / "sequences").mkdir(parents=True)
    for n, data in files.items():
        (d / "sequences" / f"{n}.json").write_text(json.dumps(data))
    (d / "project.json").write_text(json.dumps({"ostinato_project": 1, "name": name, "created_at": "2026-01-01",
                                                "order": order, "current": current, "song": []}))
    return d


def test_old_saved_sequences_become_the_demo_project(cfgdir):
    (cfgdir / "states").mkdir()
    for name, at, p in (("newer", "2026-02-01 10:00:00", 64), ("older", "2026-01-01 10:00:00", 60)):
        (cfgdir / "states" / f"{name}.json").write_text(json.dumps(old_file(name, [old_track(1, notes=[p])], at)))
    assert PJ.current() == "Demo" and not (cfgdir / "states").exists()
    p = PJ.load("Demo")
    assert p.scene_names() == ["older", "newer"] and p.scene == "older"  # (oldest first)
    assert [c.name for c in p.track(1).clips] == ["older", "newer"]
    assert (cfgdir / "projects" / "Demo" / "sequences.old" / "older.json").exists()
    assert json.loads((cfgdir / "projects" / "Demo" / "project.json").read_text())["ostinato_project"] == 2


def test_a_fresh_start_has_one_project(cfgdir):
    assert PJ.current() == "Project 1" and PJ.list_projects() == ["Project 1"]
    p = PJ.load()
    assert p.scene_names() == ["Scene 1"] and [t.kind for t in p.tracks] == ["melodic"]


def test_a_project_of_sequences_becomes_tracks_with_sequences(cfgdir):
    """Each sequence a scene; a track's patterns its sequences (a clip in each row: the grid); a track of another
    kind at that place: a track of its own; the sounds, mix, tempo, keys the current sequence's (the others' noted)."""
    a = old_file("A", [old_track(1, notes=[60], sound="Piano"), old_track(2, "drums", [36])], keys=None)
    b = old_file("B", [old_track(1, notes=[60], sound="Flute"), old_track(2, "drums", [38])], tempo=90,
                 signatures={"2": "6/8"})
    c = old_file("C", [old_track(1, "drums", [36])])
    d = old_project(cfgdir, "Old", {"A": a, "B": b, "C": c}, ["A", "B", "C"], "A")
    p = PJ.load("Old")
    assert [(t.track, t.kind, t.sound) for t in p.tracks] == [(1, "melodic", "Piano"), (2, "drums", None),
                                                              (3, "drums", None)]
    assert [c.name for c in p.track(1).clips] == ["A", "B"]  # (B's the same pattern: a clip of its own)
    assert [c.name for c in p.track(2).clips] == ["A", "B"] and p.track(2).find("B").signature == "6/8"
    assert [c.name for c in p.track(3).clips] == ["C"]
    assert p.scene_names() == ["A", "B", "C"] and p.scene == "A" and p.tempo == 120
    ids = {t.track: t.id for t in p.tracks}
    assert p.find_scene("B").slots == {ids[1]: p.track(1).find("B").id, ids[2]: p.track(2).find("B").id, ids[3]: None}
    assert p.find_scene("C").slots == {ids[1]: None, ids[2]: None, ids[3]: p.track(3).find("C").id}
    text = (d / "converted.txt").read_text()
    assert "'B': track 1's sound (Flute) left for the track's (Piano)" in text and "'B': its tempo" in text
    assert "'C': its track 1 (drums) is the new track 3" in text
    assert (d / "sequences.old").is_dir() and not (d / "sequences").exists()
    assert PJ.load("Old") == p  # (kept as it is now)


def test_ostinatos_working_copy_is_the_current_sequence(cfgdir, virtual):
    """In the project in use, the current sequence is what Ostinato held (its working copy: edits not kept yet)."""
    old_project(cfgdir, "Old", {"S": old_file("S", [old_track(1, notes=[60])])}, ["S"], "S")
    (cfgdir / "current_project.json").write_text(json.dumps({"project": "Old"}))
    (cfgdir / "project.json").write_text(json.dumps(old_file("S", [old_track(1, notes=[64])])["sequence"]))
    s = Session(virtual)
    assert s.project.name == "Old" and pitches(s, 1) == [[64]] and s.project.scene == "S"
    assert not (cfgdir / "project.json").exists() and (cfgdir / "project.json.old").exists()


# ---------------------------------------------------------------- scenes
def test_switching_scenes_keeps_the_edits(virtual):
    s = Session(virtual)
    first = s.project.scene
    assert first == "Scene 1" and s.project.scene_names() == ["Scene 1"]
    s.write(1, seq(ev(0, 60)), "a")
    s.new_sequence("B")
    assert s.project.scene == "B" and s.read(1).sounding() == []
    s.write(1, seq(ev(4, 64)), "b")
    s.load_state(first)
    assert pitches(s, 1) == [[60]] and s.project.scene == first
    s.load_state("B")
    assert pitches(s, 1) == [[64]]
    s.write(1, seq(ev(8, 67)), "c")
    s.load_state("B")  # (the current one again: as it is)
    assert pitches(s, 1) == [[67]]
    assert [c.name for c in s.project.track(1).clips] == ["Track 1 1", "Track 1 2"]  # (after the instrument)
    assert PJ.load().track(1).find("Track 1 2").seq.sounding()[0].pitches == [67]  # (kept as it changes)


def test_a_new_track_is_in_the_current_scene(virtual):
    s = Session(virtual)
    s.new_sequence("B")
    n = s.add_track("drums")
    t = s.project.track(n)
    assert s.project.find_scene("B").slots[t.id] == t.active and t.clip.name == "Drums 1"
    assert s.project.find_scene("Scene 1").slots[t.id] is None  # (an empty cell)
    s.load_state("Scene 1")  # (its cell is empty: the track stops)
    assert s.project.track(n).clip.name == "Drums 1" and s.project.track(n).stopped


def test_moving_a_scene(virtual):
    s = Session(virtual)
    s.new_sequence("B")
    s.new_sequence("C")
    assert s.project.scene_names() == ["Scene 1", "B", "C"]
    assert s.move_sequence("C", 1) == "'C' is now scene 1: 1 C, 2 Scene 1, 3 B"
    assert s.move_sequence("C", 2).endswith("1 Scene 1, 2 C, 3 B") and s.project.scene == "C"
    assert s.move_sequence("C", 2) == "'C' is scene 2 already"
    with pytest.raises(PJ.ProjectError, match="no place 4"):
        s.move_sequence("B", 4)
    with pytest.raises(PJ.ProjectError, match="no scene 'X'"):
        s.move_sequence("X", 1)
    s.load_state("B")  # (starting one keeps the order)
    assert s.project.scene_names() == ["Scene 1", "C", "B"]


def test_rename_and_delete_scenes(virtual):
    s = Session(virtual)
    s.write(1, seq(ev(0, 60)), "a")
    s.save_state("Verse")  # (save as: copies, which the tracks play from now on)
    assert s.project.track(1).clip.name == "Track 1 2"
    s.new_sequence("Chorus")
    assert s.project.scene_names() == ["Scene 1", "Verse", "Chorus"]
    s.rename_sequence("Verse", "Intro")
    assert s.project.scene_names() == ["Scene 1", "Intro", "Chorus"] and ST.read("Intro", s.project).name == "Intro"
    assert [c.name for c in s.project.track(1).clips] == ["Track 1 1", "Track 1 2", "Track 1 3"]
    with pytest.raises(ST.StateError, match="exists"):
        s.rename_sequence("Intro", "Chorus")
    out = s.delete_sequence("Chorus")  # (the current one: the one next to it starts)
    assert s.project.scene == "Intro" and s.project.scene_names() == ["Scene 1", "Intro"] and "deleted" in out[0]
    assert [c.name for c in s.project.track(1).clips] == ["Track 1 1", "Track 1 2"]  # (its sequences went with it)
    assert pitches(s, 1) == [[60]]
    s.delete_sequence("Scene 1")
    with pytest.raises(ST.StateError, match="only scene"):
        s.delete_sequence("Intro")


def test_saving_what_plays_never_shares_a_clip(virtual):
    """Saving what plays: as it is when the tracks play the current scene's clips; else a new row of copies under
    it, which they then play. Deleting a row deletes its clips; a track playing one stops, a track's only clip stays
    (in another row)."""
    s = Session(virtual)
    n = s.add_track("drums")
    s.write(1, seq(ev(0, 60)), "a")
    s.new_sequence("B")
    p, t = s.project, s.project.track(1)
    s.save_state()
    assert p.scene_names() == ["Scene 1", "B"]  # (it plays B's clips: as it is)
    s.play_sequence(1, "Track 1 1")  # (Scene 1's)
    s.save_state()
    assert p.scene_names() == ["Scene 1", "B", "Scene 2"] and p.scene == "Scene 2"
    copy = p.slot("Scene 2", 1)
    assert copy.name == "Track 1 3" and t.active == copy.id and pitches(s, 1) == [[60]]
    assert p.slot("Scene 1", 1).name == "Track 1 1" and p.slot("B", 1).name == "Track 1 2"
    ids = [c.id for x in p.tracks for c in x.clips]
    assert len(ids) == len(set(ids)) == 6  # (a clip in one cell)
    s.load_state("Scene 1")
    s.play_sequence(1, "Track 1 2")
    out = s.delete_sequence("B")
    assert out[0].startswith("deleted 'B'") and "track 1 stopped" in out and t.stopped
    assert [c.name for c in t.clips] == ["Track 1 1", "Track 1 3"]
    s.delete_track_sequence(n, p.track(n).clips[0].name)
    s.delete_sequence("Scene 2")  # (track 2's only clip: kept, in a row of its own column)
    assert len(p.track(n).clips) == 1 and p.slot("Scene 1", n) is p.track(n).clips[0]
    with pytest.raises(ST.StateError, match="export"):
        s.save_state("x", exact=True)


# ---------------------------------------------------------------- a track's own sequences
def test_a_track_plays_its_own_sequence(virtual):
    """One track starts another of its sequences; the others go on; the tools edit what it plays; undo is each
    sequence's own."""
    s = Session(virtual)
    s.add_track("drums")
    s.write(1, seq(ev(0, 60)), "a")
    s.write(2, seq(ev(0, 36), kind="drums"), "kick")
    out = s.new_track_sequence(1, "B")
    assert out[0] == "track 1: new clip 'B'" and s.read(1).sounding() == [] and virtual.dev.seq(1).events == []
    assert s.undo_depth(1) == 0 and pitches(s, 2) == [[36]]
    s.write(1, seq(ev(4, 64)), "b")
    s.write(1, seq(ev(4, 65)), "b2")
    assert s.play_sequence(1, "Track 1 1")[0] == "track 1 plays 'Track 1 1'"
    assert pitches(s, 1) == [[60]] and [e.pitches for e in virtual.dev.seq(1).events] == [[60]]
    assert s.undo_depth(1) == 1 and s.undo(1) == "a" and s.read(1).sounding() == []  # (its own undo)
    s.play_sequence(1, "B")
    assert pitches(s, 1) == [[65]] and s.undo_depth(1) == 2 and s.undo(1) == "b2" and pitches(s, 1) == [[64]]
    assert s.play_sequence(1, "B") == ["track 1 plays 'B' already"]
    assert any("has 'Track 1 1'" in x for x in s.compare_state("Scene 1"))
    with pytest.raises(ValueError, match="no clip 'X'"):
        s.play_sequence(1, "X")


def test_a_stopped_track(virtual):
    """Stopped: the device plays nothing on it; its active sequence is kept, still edited (not played), and plays
    again when started. A scene can stop a track, and saving what plays keeps it stopped."""
    s = Session(virtual)
    s.write(1, seq(ev(0, 60)), "a")
    assert s.stop_track(1)[0] == "track 1 stopped" and virtual.dev.seq(1).events == []
    assert pitches(s, 1) == [[60]] and s.project_info()["tracks"][0]["stopped"]
    s.write(1, seq(ev(4, 64)), "b")  # (edited, not played)
    assert virtual.dev.seq(1).events == [] and pitches(s, 1) == [[64]]
    assert s.stop_track(1) == ["track 1 is stopped already"]
    s.save_state("quiet")
    assert s.project.find_scene("quiet").slots == {s.project.track(1).id: None}
    assert "1: stops" in ST.list_states(s.project)[-1]["tracks"]
    s.play_sequence(1, "Track 1 1")
    assert [e.pitches for e in virtual.dev.seq(1).events] == [[64]]
    s.load_state("quiet")
    assert s.project.track(1).stopped and virtual.dev.seq(1).events == []
    assert s.compare_state("quiet") == ["track 1: stopped, as in 'quiet'"]
    s.load_state("Scene 1")
    assert not s.project.track(1).stopped and [e.pitches for e in virtual.dev.seq(1).events] == [[64]]
    assert PJ.load().track(1).stopped is False


# ---------------------------------------------------------------- the grid: a scene's cell in a track
def test_duplicating_a_scene(virtual):
    """Copies of its clips go into the next free row: the first empty one under it (its name stays), else a new row
    at the end; not started."""
    s = Session(virtual)
    n = s.add_track("drums")
    s.write(1, seq(ev(0, 60)), "a")
    p = s.project
    s.new_empty_scene("Empty")
    assert s.duplicate_scene("Scene 1") == "'Scene 1' duplicated as 'Empty'"
    a, b = p.slot("Scene 1", 1), p.slot("Empty", 1)
    assert b.id != a.id and b.name == "Track 1 2" and b.seq.events == a.seq.events
    assert p.slot("Empty", n).id != p.slot("Scene 1", n).id and p.scene == "Scene 1"
    assert s.duplicate_scene("Scene 1") == "'Scene 1' duplicated as 'Scene 2'"
    assert p.scene_names() == ["Scene 1", "Empty", "Scene 2"] and p.track(1).clip is a
    ids = [c.id for t in p.tracks for c in t.clips]
    assert len(ids) == len(set(ids)) == 6


def test_clips_of_several_scenes_are_mixed(virtual):
    """project_info says when the tracks play clips of several scenes; saving with no name keeps that as a scene."""
    s = Session(virtual)
    s.add_track("drums")
    s.write(1, seq(ev(0, 60)), "a")
    s.save_state("B")
    assert s.project_info()["mixed"] is False
    s.play_sequence(1, "Track 1 1")  # (Scene 1's, while B is the current one)
    assert s.project_info()["mixed"] is True
    s.save_state()
    assert s.project_info()["mixed"] is False and s.project.scene == "Scene 2"


def test_a_new_clip_in_the_current_scene_of_a_stopped_track(virtual):
    """The current scene's cell is empty (the track stopped): a clip put there is the one shown and edited (the
    track stays stopped); in another scene's cell, the track's active clip stays."""
    s = Session(virtual)
    s.write(1, seq(ev(0, 60)), "a")
    s.save_state("B")
    p, t = s.project, s.project.track(1)
    s.cell("B", 1, "delete")
    assert t.stopped and p.slot("B", 1) is None and t.clip.name == "Track 1 1"
    s.cell("Scene 1", 1, "clear")
    assert t.clip.name == "Track 1 1"  # (not the current scene's: as it was)
    out = s.cell("B", 1, "new")
    assert out[0] == "'B', track 1: new clip 'Track 1 2'"
    assert t.clip is p.slot("B", 1) and t.stopped and virtual.dev.seq(1).events == []


def test_grid_cells(virtual):
    """A cell holds one of its track's clips, or nothing (a clip is in one cell): new (in an empty cell), clear and
    paste (in place, with the clip's own undo; into an empty cell: a new clip), delete (the cell is empty; the
    track's active clip: it stops; not its only clip)."""
    s = Session(virtual)
    s.add_track("drums")
    s.write(1, seq(ev(0, 60)), "a")
    s.write(2, seq(ev(0, 36), kind="drums"), "kick")
    assert s.new_empty_scene("B").startswith("new scene 'B'")
    p = s.project
    assert p.find_scene("B").slots == {p.track(1).id: None, p.track(2).id: None} and p.scene == "Scene 1"
    info = s.project_info()
    assert [c["row"] for c in info["tracks"][0]["clips"]] == [0] and info["scenes"][1]["slots"] == {"1": None, "2": None}
    # clear: in place, the playing one too (undo brings it back)
    mine = p.slot("Scene 1", 1)
    assert s.cell("Scene 1", 1, "clear")[0] == f"'Scene 1', track 1: {mine.name!r} cleared"
    assert p.slot("Scene 1", 1) is mine and virtual.dev.seq(1).events == []
    assert s.undo(1) == "clear the clip" and pitches(s, 1) == [[60]]
    # paste into an empty cell: a new clip; a drum track's into a melodic one: no
    s.cell("B", 2, "paste", src_track=2, src="Drums 1")
    assert p.slot("B", 2).name == "Drums 2" and [e.pitches for e in p.slot("B", 2).seq.events] == [[36]]
    with pytest.raises(ValueError, match="drums track's clip cannot go into a melodic"):
        s.cell("B", 1, "paste", src_track=2, src="Drums 1")
    # new: in an empty cell only; a paste into it: in place, with its own undo
    s.cell("B", 1, "new", name="fresh")
    fresh = p.slot("B", 1)
    assert fresh.name == "fresh" and fresh.seq.events == [] and p.track(1).active == mine.id
    with pytest.raises(ValueError, match="holds 'fresh'"):
        s.cell("B", 1, "new")
    s.cell("B", 1, "paste", src_track=1, src=mine.name)
    assert p.slot("B", 1) is fresh and [e.pitches for e in fresh.seq.events] == [[60]]
    assert s.history[fresh.id][-1][0] == f"paste {mine.name}"
    # delete: the cell is empty; the track played that clip: it stops
    s.cell("Scene 1", 2, "delete")
    assert p.slot("Scene 1", 2) is None and p.track(2).stopped and virtual.dev.seq(2).events == []
    s.load_state("B")
    assert p.track(1).active == fresh.id and not p.track(2).stopped and pitches(s, 2) == [[36]]
    with pytest.raises(ValueError, match="only clip"):
        s.cell("B", 2, "delete")
    with pytest.raises(ValueError, match="action: one of"):
        s.cell("B", 1, "explode")
    with pytest.raises(ST.StateError, match="no scene 'X'"):
        s.cell("X", 1, "clear")
    assert PJ.load().slot("B", 1).id == fresh.id  # (kept)
    # the row under the last scene: a paste there makes it a scene (it stops the other tracks); a refused one: not
    names = p.scene_names()
    out = s.cell(None, 2, "paste", src_track=2, src="Drums 2")
    row = p.scene_names()[-1]
    assert p.scene_names() == names + [row] and out[0].startswith(f"new scene {row!r}: ")
    assert p.slot(row, 2).seq.events and p.slot(row, 1) is None and p.scene == "B"  # (not started)
    with pytest.raises(ValueError, match="cannot go into"):
        s.cell(None, 1, "paste", src_track=2, src="Drums 2")
    with pytest.raises(ValueError, match="new row"):
        s.cell(None, 1, "clear")
    assert p.scene_names() == names + [row]


def test_a_tracks_sequences_new_rename_move_delete(virtual):
    s = Session(virtual)
    s.write(1, seq(ev(0, 60), steps=12), "a")
    s.new_track_sequence(1, copy=True)
    t = s.project.track(1)
    assert t.clip.name == "Track 1 1 copy" and pitches(s, 1) == [[60]] and s.read(1).grid.steps == 12
    s.new_track_sequence(1)
    assert t.clip.name == "Track 1 2" and s.read(1).grid.steps == 12 and s.read(1).sounding() == []
    with pytest.raises(ValueError, match="has a clip"):
        s.new_track_sequence(1, "Track 1 2")
    assert s.project.scene_names() == ["Scene 1", "Scene 2", "Scene 3"]  # (each new clip: a free cell, a new row)
    assert s.rename_track_sequence(1, "Track 1 2", "Fill") == "track 1: 'Track 1 2' is now 'Fill'"
    assert s.move_track_sequence(1, "Fill", 1).endswith("Fill, Track 1 1 copy, Track 1 1")  # (changes places)
    assert s.project.slot("Scene 1", 1).name == "Fill" and s.project.slot("Scene 3", 1).name == "Track 1 1"
    out = s.delete_track_sequence(1, "Fill")  # (the active one: the track stops)
    assert out[:2] == ["track 1: deleted 'Fill'", "track 1 stopped"] and t.stopped
    s.delete_track_sequence(1, "Track 1 1")
    assert s.project.find_scene("Scene 1").slots == {t.id: None} and t.clip.name == "Track 1 1 copy"
    with pytest.raises(ValueError, match="only clip"):
        s.delete_track_sequence(1, "Track 1 1 copy")
    with pytest.raises(ValueError, match="no row 9"):
        s.move_track_sequence(1, "Track 1 1 copy", 9)


def test_the_tool(virtual):
    import asyncio

    from mcp.server.mcpserver import MCPServer

    from ostinato import tools as T

    s = Session(virtual)
    mcp = MCPServer("t")
    T.register(mcp, s)
    call = lambda **kw: asyncio.run(mcp.call_tool("ostinato_clips", kw)).content[0].text
    assert call(track=1) == "Track 1 plays 'Track 1 1'; its clips: Track 1 1 (0 notes, 16 steps)"
    assert "plays 'Verse'" in call(track=1, action="new", name="Verse")
    assert "Track 1 is stopped" in call(track=1, action="stop")
    assert call(track=1, action="play", name="nope").startswith("Not done")


# ---------------------------------------------------------------- projects
def test_new_and_open_projects(virtual):
    s = Session(virtual)
    s.write(1, seq(ev(0, 60)), "a")
    s.set_tempo(90)
    home = PJ.current()
    s.new_project("Gig")
    assert PJ.current() == "Gig" and s.project.scene_names() == ["Scene 1"] and s.read(1).sounding() == []
    assert s.tempo() == 120
    with pytest.raises(PJ.ProjectError, match="exists"):
        s.new_project("gig")
    s.open_project(home)
    assert pitches(s, 1) == [[60]] and s.tempo() == 90  # (kept when it was left)
    assert s.project_info()["projects"] == sorted([home, "Gig"], key=str.lower)


def test_save_a_project_as(virtual):
    """Save as: the whole project, or some of its scenes with only their clips (tracks none of them plays go); the
    new one is in use, the one left stays as it was."""
    s = Session(virtual)
    s.add_track("melodic")
    s.add_track("drums")
    s.write(1, seq(ev(0, 60)), "a")
    s.write(2, seq(ev(0, 50)), "b")
    s.write(3, seq(ev(0, 36), kind="drums"), "kick")
    s.save_state()  # Scene 1: all three
    s.new_empty_scene("Song B")
    s.cell("Song B", 1, "new", name="B tune")
    s.cell("Song B", 3, "paste", src_track=3, src="Drums 1")
    s.load_state("Song B")
    s.write(1, seq(ev(2, 67)), "b tune")
    left = s.project.name
    out = s.save_project_as("Whole")
    assert out[0] == f"project {left!r} saved as 'Whole'" and s.project.name == "Whole" and PJ.current() == "Whole"
    assert s.project.scene_names() == ["Scene 1", "Song B"] and len(s.project.tracks) == 3
    s.open_project(left)
    out = s.save_project_as("B only", ["Song B"])
    p = s.project
    assert p.name == "B only" and p.scene_names() == ["Song B"] and p.scene == "Song B"
    assert [t.kind for t in p.tracks] == ["melodic", "drums"]  # (track 2: no clip in Song B, it went)
    assert [c.name for c in p.track(1).clips] == ["B tune"] and pitches(s, 1) == [[67]]
    assert [c.name for c in p.track(2).clips] == ["Drums 2"] and pitches(s, 2) == [[36]]
    assert PJ.load(left).scene_names() == ["Scene 1", "Song B"] and len(PJ.load(left).tracks) == 3  # (as it was)
    assert PJ.load("B only").scene_names() == ["Song B"]
    with pytest.raises(PJ.ProjectError, match="exists"):
        s.save_project_as("Whole")
    with pytest.raises(PJ.ProjectError, match="no scene 'X'"):
        s.save_project_as("Other", ["X"])
    with pytest.raises(ValueError, match="at least one scene"):
        s.save_project_as("Other", [])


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
    assert ST.states_dir() == target / "Gig"
    s.open_project("Project 1")
    assert pitches(s, 1) == [[60]]


def test_moving_to_the_folder_keeps_the_project_in_use(virtual, cfgdir):
    """The project in use was once kept in projects/current.json (the old place): the move keeps it in use."""
    s = Session(virtual)
    s.new_project("Xmas")
    (cfgdir / "current_project.json").unlink()
    (cfgdir / "projects" / "current.json").write_text(json.dumps({"project": "Xmas"}))
    assert PJ.current() == "Xmas"
    s.adopt_folder()
    assert PJ.current() == "Xmas" and s.project_info()["name"] == "Xmas"


def test_a_project_is_kept_where_it_belongs(virtual, cfgdir):
    """Even when the files name another project as in use meanwhile, the project in use is kept in its own folder."""
    s = Session(virtual)
    s.new_project("A")
    s.write(1, seq(ev(0, 60)), "a")
    s.new_project("B")
    (cfgdir / "current_project.json").write_text(json.dumps({"project": "A"}))  # (out of step with Ostinato)
    s.write(1, seq(ev(4, 64)), "b")
    assert [e.pitches for e in PJ.load("A").track(1).seq.sounding()] == [[60]]
    assert [e.pitches for e in PJ.load("B").track(1).seq.sounding()] == [[64]]


def test_a_new_project_starts_as_empty_as_can_be(virtual):
    """One melodic track with a piano, no key, nothing to undo from the project left."""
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
    s.open_project("Project 1")
    assert s.shared_key().scale == "major" and s.shared_key().root == 2  # (the keys: the project's)


def test_a_file_from_elsewhere_is_taken_into_the_project(virtual, tmp_path):
    s = Session(virtual)
    s.write(1, seq(ev(0, 60)), "a")
    p = tmp_path / "outside" / "tune.json"
    s.save_state(str(p))
    assert s.project.scene == "Scene 1"  # (an export: the current one stays)
    assert json.loads(p.read_text())["ostinato_state"] == 3
    out = s.load_state(str(p))
    assert s.project.scene == "tune" and "taken into the project" in out[0]
    assert s.project.track(1).clip.name == "tune"  # (a clip of its own, in the new row)
    old = tmp_path / "old.json"  # (a sequence of before: a scene too)
    old.write_text(json.dumps(old_file("old", [old_track(1, notes=[72]), old_track(2, "drums", [36])])))
    s.load_state(str(old))
    assert s.project.scene == "old" and pitches(s, 1) == [[72]] and len(s.tracks()) == 2


def test_track_ids_survive_moves_and_removals():
    p = Project.legacy()
    ids = [t.id for t in p.tracks]
    p.move_track(4, 1)
    assert [t.id for t in p.tracks] == [ids[3], *ids[:3]]
    assert p.find_scene("Scene 1").slots == {i: p.track_by_id(i).active for i in ids}
    p.remove_track(2)
    assert ids[0] not in p.find_scene("Scene 1").slots and len(p.tracks) == 3
    q = Project.from_dict(p.to_dict())
    assert q == p and q.new_id() > max(ids)
    with pytest.raises(ValueError, match="ids"):
        d = p.to_dict()
        d["tracks"][1]["id"] = d["tracks"][0]["id"]
        Project.from_dict(d)
    assert empty_seq(True).kind == "drums"


def test_a_clip_with_a_key_of_its_own(virtual):
    """A melodic clip may have a key of its own: in force while its track has it active (the algorithms, the staff);
    the project's key otherwise. It survives saving, and goes with a copy."""
    s = Session(virtual)
    s.write(1, seq(ev(0, 60)), "a")
    s.new_track_sequence(1, "Chorus")  # (now active: empty)
    first = s.project.track(1).clips[0]
    s.play_sequence(1, first.name)
    base = s.key(1)
    what, _ = s.set_clip_key(1, "Chorus", "A", "dorian")
    assert "A " in what and s.clip_key(1, "Chorus") == (9, "dorian")
    assert s.key(1) == base  # (the track plays its first clip: the project's key)
    with s.on_clip(1, "Chorus"):
        assert (s.key(1).root, s.key(1).scale) == (9, "dorian")
    s.play_sequence(1, "Chorus")
    assert (s.key(1).root, s.key(1).scale) == (9, "dorian")
    info = s.project_info()["tracks"][0]
    assert next(c for c in info["clips"] if c["name"] == "Chorus")["key"]["scale"] == "dorian"
    s.new_track_sequence(1, copy=True)  # (a copy of Chorus: its key too)
    assert s.project.track(1).clip.key == (9, "dorian")
    s.set_clip_key(1, "Chorus", own=False)
    assert s.clip_key(1, "Chorus") is None
    with pytest.raises(ValueError):
        s.add_track("drums")
        s.set_clip_key(2, 1, "C", "major")


def test_the_tracks_keys_of_before_go_to_their_clips(virtual):
    """A project of before with a track's own key: that track's clips without a key of their own get it; the project
    keeps its key only."""
    s = Session(virtual)
    s.new_track_sequence(1)
    d = s.project.to_dict()
    d["keys"] = {"shared": ["C", "major"], "tracks": {"1": ["D", "dorian"]}}
    q = Project.from_dict(d)
    assert [c.key for c in q.track(1).clips] == [(2, "dorian")] * 2
    assert q.keys == {"shared": ["C", "major"]} and "their clips' now" in q.converted[-1]


def test_clips_are_named_after_the_instrument(virtual):
    """A new clip: "<the track's instrument> N"; a new sound renames the clips named after the old one; a project
    of before gets its automatic clip names (after scenes) renamed so, once."""
    s = Session(virtual)
    n = s.add_track("melodic")
    t = s.project.track(n)
    inst = t.clip_base()
    assert inst != f"Track {n}" and t.clip.name == f"{inst} 1"  # (the plainest sound: a piano)
    s.new_track_sequence(n)
    s.new_track_sequence(n, "Mine")
    assert [c.name for c in t.clips] == [f"{inst} 1", f"{inst} 2", "Mine"]
    other = next(name for _, name in s.sounds(n) if name != t.sound)
    s.set_sound(n, other)
    assert [c.name for c in t.clips] == [f"{t.clip_base()} 1", f"{t.clip_base()} 2", "Mine"]
    # a project of before: clips named after scenes; renamed once (a name chosen later stays)
    d = s.project.to_dict()
    del d["clips_named"]
    d["tracks"][n - 1]["sequences"][0]["name"] = "Scene 1"
    d["tracks"][n - 1]["sequences"][1]["name"] = "Clip 2"
    p = Project.from_dict(d)
    assert p.name_clips_once() and [c.name for c in p.track(n).clips][:2] == [f"{t.clip_base()} 1", f"{t.clip_base()} 2"]
    p.track(n).clips[0].name = "Scene 1"
    assert not p.name_clips_once() and p.track(n).clips[0].name == "Scene 1"


def test_a_grid_of_before_becomes_positional():
    """A project of before: a clip two scenes shared gets a copy of its own in the second; a cell that left a track
    as it was is empty (it stops the track); a clip of no scene goes into a free cell of its column (none: a new
    row); the clips in row order."""
    from ostinato.states import seq_to_dict

    p = Project.legacy()
    t1, t2 = p.track(1), p.track(2)
    a = t1.clips[0]
    p.add_sequence(1, "loose")
    d = p.to_dict()
    d["scenes"] = [{"name": "A", "slots": {str(t1.id): a.id}},  # (tracks 2-4: as they are)
                   {"name": "B", "slots": {str(t1.id): a.id, str(t2.id): None}}]
    q = Project.from_dict(d)
    u1 = q.track(1)
    assert q.scene_names() == ["A", "B", "Scene 1"]  # (track 1's loose clip: no free cell, a new row)
    b = q.slot("B", 1)
    assert q.slot("A", 1).id == a.id and b.id != a.id and seq_to_dict(b.seq) == seq_to_dict(a.seq)
    assert q.slot("Scene 1", 1).name == "loose"
    assert [q.slot(n, 2) for n in ("A", "B")] == [q.track(2).clips[0], None]  # (its clip of no scene: into A)
    rows = [q.row_of(u1, c.id) for c in u1.clips]
    assert rows == [0, 1, 2]  # (every clip in a cell, in row order)
    assert any("own copy" in x for x in q.converted) and any("empty now" in x for x in q.converted)
    ids = [c.id for t in q.tracks for c in t.clips]
    assert len(ids) == len(set(ids)) and q.normalize() == []  # (as it must be now: nothing more to do)
