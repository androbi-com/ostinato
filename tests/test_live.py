"""Ableton Live as the device: the notes of a clip and back (render), and the backend with a session against
Ostinato's real Remote Script, run in a stand-in for Live (fake_live)."""
import json
import time
from fractions import Fraction as F

import pytest

from conftest import four_tracks, wait_for
from fake_live import FakeLive, Note as LiveNote
from ostinato.backends.ableton_live import render as R
from ostinato.model import Event, Grid, Note, Sequence


def seq(*events, steps=16, kind="melodic"):
    return Sequence(kind, F(steps, 4), list(events), Grid(F(1, 4), steps, "1/16"))


# ---------------------------------------------------------------------- render

def test_notes_round_trip_keeps_ostinatos_own():
    s = seq(Event(F(0), F(1, 4), [Note(60, level="soft")], accent=True),
            Event(F(1), F(1, 2), [Note(62, ratchet=2)]),
            Event(F(2), F(1, 4), [Note(64), Note(67)], offset=F(1, 32)),
            Event(F(3), F(1, 4), [Note(65)], muted=True),
            Event(F(0), F(1, 4), [Note(72)], offset=F(-1, 16)))  # (early: its note is at the loop's end)
    notes = R.to_notes(s)
    assert [62, 62] == [n[0] for n in notes if n[0] == 62]  # (a ratchet: two notes)
    assert any(n[0] == 72 and n[1] == pytest.approx(4 - 1 / 16) for n in notes)
    assert any(n[0] == 65 and n[4] for n in notes)  # (muted: Live's muted note)
    back = R.from_notes(s, notes, 4.0)
    assert back.events == sorted(s.events, key=lambda e: (e.start, e.offset))
    assert back.length == 4 and back.grid.steps == 16


def test_notes_edited_in_live_become_events():
    s = seq(Event(F(0), F(1, 4), [Note(60)]), Event(F(1), F(1, 4), [Note(62)]))
    notes = R.to_notes(s)
    notes[1][0] = 63  # (moved up)
    notes.append([67, 2.3, 0.5, 90, False])  # (added, a little after the step at beat 2.25)
    back = R.from_notes(s, notes, 8.0)
    assert back.length == 8 and back.grid.steps == 32
    by = {e.notes[0].pitch: e for e in back.events}
    assert by[60] is not None and 62 not in by
    assert by[63].start == 1 and by[63].offset == 0
    e = by[67]
    assert e.start == F(9, 4) and float(e.offset) == pytest.approx(0.05) and e.notes[0].velocity == 90


def test_key_ignores_order_and_float_noise():
    a = [[60, 0.0, 0.25, 100, False], [64, 1.0, 0.25, 100, False]]
    b = [[64, 1.00000001, 0.25, 100.0, False], [60, 0.0, 0.2500001, 100, False]]
    assert R.notes_key(4, a) == R.notes_key(4.0, b)


# ---------------------------------------------------------------------- with Live

@pytest.fixture
def live(cfgdir):
    fl = FakeLive()
    (cfgdir / "ableton_live").mkdir(exist_ok=True)
    lib = cfgdir / "UserLibrary"
    lib.mkdir()
    (cfgdir / "ableton_live" / "device.json").write_text(json.dumps({"port": fl.port, "user_library": str(lib)}))
    yield fl
    fl.close()


@pytest.fixture
def linked(live):
    """The backend on Live (four tracks with notes in Ostinato's project), with its session, linked."""
    from ostinato.backends.ableton_live.backend import LiveBackend
    from ostinato.session import Session

    four_tracks(notes=True)
    b = LiveBackend()
    b.start()
    s = Session(b)
    confirm(s)
    assert wait_for(lambda: s.link == "on" and all(live.clip(t) is not None for t in range(1, 5)), 20), s.link_why
    assert wait_for(lambda: len(live.clip(4).notes) == 12, 10)  # (8 hats, 2 kicks, 2 snares)
    yield live, b, s
    s.close()
    b.stop()


def confirm(s):
    """The user confirms that Live's set is given the project (it waits for that first)."""
    assert wait_for(lambda: s.link == "confirm", 20), (s.link, s.link_why)
    s.confirm_link()


def pitches(clip):
    return sorted(n.pitch for n in clip.notes)


def test_installs_the_script(live, cfgdir):
    from ostinato.backends.ableton_live import install as I

    changed, text = I.install(live.port, str(cfgdir / "UserLibrary"))
    dest = cfgdir / "UserLibrary" / "Remote Scripts" / "Ostinato"
    assert changed and (dest / "__init__.py").exists()
    assert json.loads((dest / "config.json").read_text()) == {"port": live.port}
    assert I.install(live.port, str(cfgdir / "UserLibrary"))[0] is False  # (the same: not again)


def test_not_running(cfgdir):
    from ostinato.backends.ableton_live.backend import LiveBackend
    from ostinato.session import Session
    from fake_live import free_port

    (cfgdir / "ableton_live").mkdir()
    (cfgdir / "UserLibrary").mkdir()
    (cfgdir / "ableton_live" / "device.json").write_text(json.dumps({"port": free_port(),
                                                                     "user_library": str(cfgdir / "UserLibrary")}))
    b = LiveBackend()
    b.start()
    try:
        s = Session(b)
        assert s.link == "waits" and "Ostinato" in s.link_why
        assert "control surface" in b.connection.not_ready()
    finally:
        b.stop()


def test_a_second_client_is_turned_away(linked):
    import time

    from ostinato.backends.ableton_live.link import LiveLink

    live, b, s = linked
    other = LiveLink("127.0.0.1", live.port, on_event=lambda m: None, on_up=lambda: None, on_down=lambda why: None,
                     on_error=lambda e: None)
    other.start()
    try:
        assert wait_for(lambda: other.error and "another Ostinato" in other.error, 5), other.error
        time.sleep(0.3)
        assert s.link == "on"  # (the first keeps Live)
        assert b.tracks.list_tracks()  # (and is answered)
    finally:
        other.stop()


def test_writes_the_first_row(linked):
    live, b, s = linked
    assert pitches(live.clip(1)) == sorted([60, 62, 64, 65, 67, 65, 64, 62])
    assert live.clip(1).loop_end == 4.0
    assert {36, 38, 42} == set(pitches(live.clip(4)))  # (General MIDI drum notes, as they are)
    assert all(t.clip_slots[1].clip is None for t in live.song.tracks)  # (only the first row)
    assert [x.track for x in b.tracks.list_tracks()] == [1, 2, 3, 4]
    assert b.instruments.instrument(1) == "Operator"  # (one of the favorites: by its name)
    assert b.instruments.instrument(2) == "Keys (Electric)"  # (not one: the track and its instrument)


def test_nothing_is_written_before_the_user_confirms(live):
    """Live's set is the user's: connecting (Ostinato or Live started) writes nothing into it; confirming does, and
    marks the set as the project's."""
    import time

    from fake_live import Clip, Note as LN
    from ostinato.backends.ableton_live.backend import LiveBackend
    from ostinato.session import Session

    four_tracks(notes=True)

    def mine():
        live.song.tracks[0].clip_slots[0].clip = Clip(8.0)
        live.clip(1).name = "my bass"
        live.clip(1).notes = [LN(40, 0.0, 1.0, 100, False), LN(43, 2.0, 1.0, 100, False)]
        live.song.tempo = 93.0
        live.song.tracks.pop()  # (three MIDI tracks: Ostinato has four)
    live.do(mine)
    b = LiveBackend()
    b.start()
    s = Session(b)
    try:
        assert wait_for(lambda: s.link == "confirm", 20), (s.link, s.link_why)
        time.sleep(0.5)
        assert pitches(live.clip(1)) == [40, 43] and live.clip(1).loop_end == 8.0
        assert live.clip(2) is None and live.song.tempo == 93.0 and len(live.song.tracks) == 3
        assert live.song.data == {} and live.browser.loads == []
        c = s.consent()
        assert c["relation"] == "unmarked" and c["replaced"] == [1]
        assert "'my bass', 2 notes" in c["text"] and "1 MIDI track(s) are added" in c["text"]
        assert "ostinato_connect(confirm=True)" in s.confirm_text()
        with pytest.raises(ValueError, match="not linked yet"):
            s.set_playing("play")
        s.write(1, seq(Event(F(0), F(1, 4), [Note(50)])), "an edit meanwhile")  # (Ostinato's project only)
        time.sleep(0.3)
        assert pitches(live.clip(1)) == [40, 43]

        s.confirm_link()
        assert wait_for(lambda: s.link == "on" and pitches(live.clip(1)) == [50], 20)
        assert wait_for(lambda: len(live.song.tracks) == 4 and live.clip(4) is not None, 10)
        assert live.song.tempo == s.project.tempo
        mark = json.loads(live.song.data["ostinato"])
        assert mark["project"] == s.project.name and mark["created_at"] == s.project.created_at
        assert s.consent() is None
    finally:
        s.close()
        b.stop()


def test_live_started_later_is_connected_only_when_asked(cfgdir, monkeypatch):
    """Live not running: one attempt, and none by itself after it, even once Live runs (the user presses Try
    again)."""
    import time

    import fake_live
    from ostinato.backends.ableton_live.backend import LiveBackend
    from ostinato.session import Session

    port = fake_live.free_port()
    (cfgdir / "ableton_live").mkdir()
    (cfgdir / "UserLibrary").mkdir()
    (cfgdir / "ableton_live" / "device.json").write_text(json.dumps({"port": port,
                                                                     "user_library": str(cfgdir / "UserLibrary")}))
    four_tracks(notes=True)
    b = LiveBackend()
    b.start()
    s = Session(b)
    monkeypatch.setattr(fake_live, "free_port", lambda: port)
    live = fake_live.FakeLive()  # (Live started now)
    try:
        assert s.link == "waits" and "does not try again by itself" in b.connection.not_ready()
        time.sleep(2.5)  # (it used to try every 2 s)
        assert not b.dev.connected and s.link == "waits"
        assert "Using Ableton Live" in b.connection.connect()  # (Try again)
        assert wait_for(lambda: s.link == "confirm", 10), (s.link, s.link_why)
        assert live.clip(1) is None  # (and nothing written before the user confirms)
    finally:
        s.close()
        b.stop()
        live.close()


def test_a_lost_connection_is_not_made_again_by_itself(linked):
    """The connection to Live is lost: the link waits; Ostinato connects again only when asked, and asks for the
    user's confirmation again (the set is known as the project's)."""
    import time

    live, b, s = linked
    b.dev.link._drop("Live went away")
    assert wait_for(lambda: s.not_ready() is not None, 10)
    time.sleep(2.5)
    assert not b.dev.connected and "Live went away" in s.not_ready()
    b.connection.connect()  # (Try again)
    assert wait_for(lambda: s.link == "confirm", 20), (s.link, s.link_why)
    assert s.consent()["relation"] == "same"
    s.write(1, seq(Event(F(0), F(1, 4), [Note(51)])), "while not linked")
    time.sleep(0.4)
    assert 51 not in pitches(live.clip(1))
    s.confirm_link()
    assert wait_for(lambda: pitches(live.clip(1)) == [51], 10)


def test_another_project_waits_for_the_user(linked):
    """Another project opened while linked: Live's set belongs to the one left, so it is not written over."""
    import time

    live, b, s = linked
    left = s.project.name
    before = pitches(live.clip(1))
    s.new_project("Other")
    assert s.link == "confirm"
    time.sleep(0.4)
    assert pitches(live.clip(1)) == before
    c = s.consent()
    assert c["relation"] == "other" and c["open"] == left and left in c["text"]
    s.open_project(left)  # (the set's own project: still asked, once)
    assert s.link == "confirm" and s.consent()["relation"] == "same"
    s.save_project_as("Copy")  # (not linked: nothing written)
    assert pitches(live.clip(1)) == before
    s.confirm_link()
    assert s.link == "on" and json.loads(live.song.data["ostinato"])["project"] == "Copy"
    s.save_project_as("Copy 2")  # (linked: the same work, the set goes with it)
    assert s.link == "on" and json.loads(live.song.data["ostinato"])["project"] == "Copy 2"


def test_adds_missing_tracks(live):
    from ostinato.backends.ableton_live.backend import LiveBackend
    from ostinato.session import Session

    four_tracks(notes=True)
    live.do(lambda: live.song.tracks.pop())  # (Live has three MIDI tracks...)
    live.do(lambda: live.song.add_track(__import__("fake_live").Track(live, "Audio", midi=False)))  # (... and audio)
    b = LiveBackend()
    b.start()
    s = Session(b)
    try:
        assert wait_for(lambda: s.link == "confirm", 20)
        assert len(live.song.tracks) == 4  # (none added before the user confirms)
        s.confirm_link()
        assert wait_for(lambda: s.link == "on" and live.clip(5) is not None and len(live.clip(5).notes) == 12, 20)
        assert live.song.tracks[4].name == "Drums 4" and live.song.tracks[3].clip_slots[0].clip is None
    finally:
        s.close()
        b.stop()


def test_ostinatos_write_reaches_live_and_is_not_taken_back(linked):
    live, b, s = linked
    before = len([e for e in s.log_entries if e.source == "device" and e.kind == "write"])
    s.write(1, seq(Event(F(0), F(1, 2), [Note(48)]), steps=8), "test")
    assert wait_for(lambda: pitches(live.clip(1)) == [48] and live.clip(1).loop_end == 2.0, 10)
    import time

    time.sleep(0.8)  # (Live tells of its notes; the backend reads them: Ostinato's own)
    assert len([e for e in s.log_entries if e.source == "device" and e.kind == "write"]) == before
    assert [e.notes[0].pitch for e in s.read(1).events] == [48]


def test_an_edit_in_live_is_taken(linked):
    live, b, s = linked

    def edit(notes):
        notes[0] = LiveNote(59, notes[0].start_time, notes[0].duration, notes[0].velocity, False)
        return notes
    live.do(lambda: live.clip(1).edit(edit))
    assert wait_for(lambda: s.read(1).events[0].notes[0].pitch == 59, 10)
    assert wait_for(lambda: any(e.kind == "write" and e.source == "device" for e in s.log_entries), 5)
    assert pitches(live.clip(1))[0] == 59  # (Live keeps it)
    assert s.undo(1)  # (Ostinato's undo puts it back, in Live too)
    assert wait_for(lambda: 59 not in pitches(live.clip(1)), 10)


def test_an_instrument_an_octave_away(linked, cfgdir):
    # a bass plug-in that sounds an octave below its notes: Ostinato's go to it an octave up, and come back down
    from fake_live import Device
    from ostinato.backends.ableton_live.backend import LiveSetup

    live, b, s = linked
    path = cfgdir / "ableton_live" / "device.json"
    path.write_text(json.dumps({**json.loads(path.read_text()), "transpose": {"modo bass": "+12", "Bad": "x"}}))
    assert any("transpose.Bad" in n for n in LiveSetup.load_config().notes)
    b.setup_changed(LiveSetup)
    ours = sorted(n.pitch for e in s.read(1).events for n in e.notes)
    assert pitches(live.clip(1)) == ours  # (another instrument: as they are)
    live.do(lambda: setattr(live.song.tracks[0], "devices", [Device("MODO BASS 2")]))
    assert wait_for(lambda: pitches(live.clip(1)) == [p + 12 for p in ours], 10)
    assert sorted(n.pitch for e in s.read(1).events for n in e.notes) == ours  # (Ostinato's: as they sound)

    def edit(notes):
        notes[0] = LiveNote(52, notes[0].start_time, notes[0].duration, notes[0].velocity, False)
        return notes
    live.do(lambda: live.clip(1).edit(edit))  # (an edit in Live: back an octave down)
    assert wait_for(lambda: 40 in [n.pitch for e in s.read(1).events for n in e.notes], 10)
    live.do(lambda: setattr(live.song.tracks[0], "devices", [Device("Analog")]))
    assert wait_for(lambda: 40 in pitches(live.clip(1)), 10)


def test_a_clip_removed_in_live_is_written_again(linked):
    live, b, s = linked
    live.do(lambda: live.song.tracks[1].clip_slots[0].delete_clip())
    assert wait_for(lambda: live.clip(2) is not None and len(live.clip(2).notes) == 8, 10)


def test_mix_and_tempo_both_ways(linked):
    live, b, s = linked
    s.set_track_muted(2, True)
    assert live.song.tracks[1].mute is True and s.project.track(2).muted
    b.mixer.set_level(3, -60)  # (-6 dB)
    assert live.song.tracks[2].mixer_device.volume.str_for_value(live.song.tracks[2].mixer_device.volume.value) \
        == "-6.0 dB"
    live.do(lambda: setattr(live.song.tracks[0], "mute", True))
    assert wait_for(lambda: s.project.track(1).muted, 10)
    live.do(lambda: setattr(live.song, "tempo", 97.0))
    assert wait_for(lambda: s.project.tempo == 97.0, 10)


def test_key_and_scale_both_ways(linked):
    live, b, s = linked
    song = live.song
    assert wait_for(lambda: (song.root_note, song.scale_name, song.scale_mode) == (0, "Major", True), 10)  # (linked)
    s.set_key(None, "D", "dorian")
    assert (song.root_note, song.scale_name, song.scale_mode) == (2, "Dorian", True)
    s.set_key(None, scale="diminished (half-whole)")  # (Live's name for it found by its notes)
    assert song.scale_name == "Half-whole Dim." and s.keys.shared == (2, "diminished (half-whole)")
    s.set_key(None, scale="melodic minor (ascending)")  # (a scale this Live has not: said, Live's stays)
    assert song.scale_name == "Half-whole Dim." and any("not set in Live" in e.text for e in s.log_entries)

    def mixolydian():
        song.root_note, song.scale_name = 7, "Mixolydian"
    live.do(mixolydian)  # (changed in Live: the project's key)
    assert wait_for(lambda: s.keys.shared == (7, "mixolydian"), 10)
    live.do(lambda: setattr(song, "scale_name", "Hungarian Minor"))  # (not Ostinato's: the key stays, said so)
    assert wait_for(lambda: any("Hungarian Minor is not one of Ostinato's" in e.text for e in s.log_entries), 10)
    assert s.keys.shared == (7, "mixolydian")
    live.do(lambda: setattr(song, "scale_mode", False))  # (Scale Mode off in Live: the key stays)
    live.do(lambda: setattr(song, "scale_name", "Minor"))
    time.sleep(0.5)
    assert s.keys.shared == (7, "mixolydian")
    s.set_key(None, scale="chromatic")  # (no scale: Scale Mode off in Live)
    assert song.scale_mode is False and s.keys.shared == (7, "chromatic")
    s.set_key(None, scale="minor pentatonic")
    assert (song.root_note, song.scale_name, song.scale_mode) == (7, "Minor Pentatonic", True)


def test_play_and_a_switch_at_the_bar(linked):
    live, b, s = linked
    b.transport.set_playing("play")
    assert live.song.is_playing and len(live.fired) == 4
    assert wait_for(lambda: b.position() is not None and b.position()["beat"] > 0.3, 10)
    live.fired.clear()
    with b.held("bar", 4.0) as h:
        assert h
        b.writer.write(1, seq(Event(F(0), F(1, 4), [Note(50)])), "next")
    cue = b.cue()
    assert cue is not None and cue["at"] == 4.0
    assert 50 not in pitches(live.clip(1))  # (not before the switch)
    assert wait_for(lambda: 50 in pitches(live.clip(1)), 10)
    assert live.fired and all(q == 5 for _, _, q in live.fired)  # (launched again, at the next bar)
    assert all(3.0 < at < 4.0 for at, _, _ in live.fired)
    assert wait_for(lambda: b.cue() is None, 5)
    b.transport.set_playing("stop")
    assert not live.song.is_playing


def favor(cfgdir, live, **favs):
    """Favorites in the setting (Settings, Ableton Live), the rest of it as the fixture wrote it."""
    p = cfgdir / "ableton_live" / "device.json"
    conf = json.loads(p.read_text())
    conf["favorites"] = favs
    p.write_text(json.dumps(conf))


def test_favorites_load_in_live(linked, cfgdir):
    live, b, s = linked
    favor(cfgdir, live, **{"Pad": "sounds/Pad/Warm Pad", "Synthy Bass": "plugins/VST3/Synthy | Warm Bass",
                           "909": "drums/909 Core Kit", "Bad program": "plugins/VST3/Synthy | Nothing"})
    assert [n for _, n in s.sounds(1)] == ["Pad", "Synthy Bass", "Bad program"]  # (the drum kit: drum tracks only)
    assert ("Drums", "909") in s.sounds(4) and ("Plug-ins", "Synthy Bass") in s.sounds(1)
    s.set_sound(1, "Synthy Bass")  # (a plug-in, then its program once it has opened)
    dev = live.song.tracks[0].devices[0]
    assert dev.name == "Synthy" and dev.presets[dev.selected_preset_index] == "Warm Bass"
    assert s.instrument(1) == "Synthy Bass" and s.project.track(1).sound == "Synthy Bass"
    assert live.song.view.selected_track is None  # (Live's selection as it was)
    s.set_sound(4, "909")
    assert live.song.tracks[3].devices[0].name == "909 Core Kit" and s.instrument(4) == "909"
    with pytest.raises(ValueError, match="no program 'Nothing'"):
        s.set_sound(2, "Bad program")
    with pytest.raises(ValueError, match="no favorite"):
        s.set_sound(2, "Acoustic Grand Piano")
    loads = len(live.browser.loads)
    s.attach()  # (linked again: what is there already is not loaded again)
    assert len(live.browser.loads) == loads


def test_a_program_listed_late_is_waited_for(linked, cfgdir):
    """A sample library lists only "Default" while it opens: the program asked for is chosen once it is listed."""
    live, b, s = linked
    guide_setting(cfgdir, Congas="plugins/VST3/DURO SAMPLES/Merengue Set | Quinto Y Conga",
                  Guira="plugins/VST3/DURO SAMPLES/Merengue Set | Guira - RD 1")
    s.set_sound(1, "Congas")
    dev = live.song.tracks[0].devices[0]
    assert dev.name == "Merengue Set" and dev.presets[dev.selected_preset_index] == "Quinto Y Conga"
    assert s.instrument(1) == "Congas" and b.dev.loaded[1] == ("Congas", "Merengue Set", "Quinto Y Conga")
    s.set_sound(2, "Guira")  # (the same plug-in, another program: told apart by it)
    assert s.instrument(2) == "Guira" and s.instrument(1) == "Congas"
    guide_setting(cfgdir, Nothing="plugins/VST3/DURO SAMPLES/Merengue Set | Timbales")
    with pytest.raises(ValueError, match=r"no program 'Timbales' \(after \d+ s it lists: Guira - RD 1, Quinto"):
        s.set_sound(3, "Nothing")


def test_an_instrument_chosen_in_live_is_kept(linked, cfgdir):
    from fake_live import Device

    live, b, s = linked
    favor(cfgdir, live, Pad="sounds/Pad/Warm Pad")
    s.set_sound(2, "Pad")
    assert s.instrument(2) == "Pad"
    live.do(lambda: setattr(live.song.tracks[1], "devices", [Device("Analog")]))  # (the user loads another)
    assert wait_for(lambda: s.project.track(2).sound is None, 10)
    assert s.instrument(2) == "Keys (Analog)"
    loads = len(live.browser.loads)
    s.attach()
    assert len(live.browser.loads) == loads and live.song.tracks[1].devices[0].name == "Analog"
    live.do(lambda: setattr(live.song.tracks[1], "devices", [Device("Warm Pad")]))  # (a favorite, loaded in Live)
    assert wait_for(lambda: s.project.track(2).sound == "Pad", 10)


def test_a_plugin_preset_is_known_after_a_restart(live, cfgdir):
    """A plug-in's preset is named after the plug-in in Live: which favorite it is, Ostinato keeps."""
    from ostinato.backends.ableton_live.backend import LiveBackend
    from ostinato.session import Session

    four_tracks(notes=True)
    favor(cfgdir, live, Arp="user_library/Synthy Arp")  # (the file's extension left out)
    b = LiveBackend()
    b.start()
    s = Session(b)
    try:
        confirm(s)
        assert wait_for(lambda: s.link == "on", 20), s.link_why
        s.set_sound(2, "Arp")
        assert live.song.tracks[1].devices[0].name == "Synthy" and s.instrument(2) == "Arp"
    finally:
        s.close()
        b.stop()
    loads = len(live.browser.loads)
    b = LiveBackend()  # (Ostinato started again)
    b.start()
    s = Session(b)
    try:
        confirm(s)
        assert wait_for(lambda: s.link == "on", 20), s.link_why
        assert b.instruments.instrument(2) == "Arp" and s.instrument(2) == "Arp"
        assert len(live.browser.loads) == loads  # (not loaded again)
    finally:
        s.close()
        b.stop()


def test_notes_live_shortens_are_not_taken_for_edits(linked):
    """A note moved into the next one of its pitch (a groove, an offset) is shortened by Live: written so already,
    it is not an edit, and nothing goes back and forth."""
    import time

    live, b, s = linked
    two = seq(Event(F(0), F(1, 4), [Note(29)], offset=F(1, 32)), Event(F(1, 4), F(1, 4), [Note(29)]),
              Event(F(1, 2), F(1, 2), [Note(41)], offset=F(1, 32)), Event(F(1), F(1, 4), [Note(41)]))
    s.write(2, two, "pushed notes")
    assert wait_for(lambda: len(live.clip(2).notes) == 4, 10)
    durs = sorted((n.pitch, round(n.start_time, 4), round(n.duration, 4)) for n in live.clip(2).notes)
    assert durs == [(29, 0.0312, 0.2188), (29, 0.25, 0.25), (41, 0.5312, 0.4688), (41, 1.0, 0.25)]
    v = s.version
    time.sleep(1.5)
    assert not [e for e in s.events_since(v) if e.track == 2 and e.kind in ("sequence", "write")]
    live.do(lambda: live.clip(2).edit(lambda ns: [n for n in ns if n.start_time < 1.0]))  # (a real edit: kept as such)
    assert wait_for(lambda: len(s.project.track(2).seq.events) == 3, 10)
    kept = sorted((e.start, e.offset) for e in s.project.track(2).seq.events)
    assert kept == [(F(0), F(1, 32)), (F(1, 4), F(0)), (F(1, 2), F(1, 32))]  # (their offsets as they were)


def test_the_presets_inside_a_favorite(linked, cfgdir):
    live, b, s = linked
    favor(cfgdir, live, Operator="instruments/Operator")
    got = s.sounds(1)
    assert got == [("Instruments", "Operator"), ("Operator / Bass", "Deep Bass"), ("Operator / Brass", "Analog Brass"),
                   ("Operator / Brass", "Block Brass")]
    s.set_sound(1, "Analog Brass")
    assert live.song.tracks[0].devices[0].name == "Analog Brass" and s.instrument(1) == "Analog Brass"
    assert live.browser.loads[-1] == ("Bass", "Analog Brass.adv")


def test_all_of_lives_instruments(linked, cfgdir):
    live, b, s = linked
    favor(cfgdir, live, Instruments="instruments")
    got = s.sounds(1)
    assert ("Instruments", "Operator") in got and ("Instruments", "Wavetable") in got
    assert ("Instruments / Operator / Brass", "Analog Brass") in got  # (inside an instrument: its presets)
    assert not [n for g, n in got if n == "Instruments"]  # (the folder itself cannot be loaded: not offered)
    s.set_sound(3, "Block Brass")
    assert live.song.tracks[2].devices[0].name == "Block Brass"


def guide_setting(cfgdir, **entries):
    """The instrument guide in the setting (Settings, Ableton Live), the rest of it as it was."""
    p = cfgdir / "ableton_live" / "device.json"
    conf = json.loads(p.read_text())
    conf["instrument_guide"] = entries
    p.write_text(json.dumps(conf))


def tool(b, name):
    import functools

    import anyio

    fn = next(f for f, meta in b.extra_tools() if meta["name"] == name)
    return lambda **kw: anyio.run(functools.partial(fn, **kw))


def test_finding_an_instrument_in_the_guide():
    from ostinato.backends.ableton_live.backend import GuideEntry, find_in_guide

    g = [GuideEntry("Bongos (traditional)", {"path": "plugins/X | Bongos", "aliases": ["bongo drums"]}),
         GuideEntry("Nylon guitar, lead", {"path": "plugins/Y | Lead", "aliases": ["requinto"]}),
         GuideEntry("Nylon guitar, rhythm", "plugins/Y | Rhythm")]
    names = lambda q: [e.name for e in find_in_guide(q, g)]
    assert names("bongos") == ["Bongos (traditional)"]  # (a plural, a word of the name)
    assert names("Requinto") == ["Nylon guitar, lead"]  # (an alias)
    assert names("nylon guitar") == ["Nylon guitar, lead", "Nylon guitar, rhythm"]
    assert names("nylon guitar, rhythm") == ["Nylon guitar, rhythm"]  # (the name itself: only it)
    assert names("guitar strings") == ["Nylon guitar, lead", "Nylon guitar, rhythm"]  # (one word in common)
    assert names("congas") == [] and names("  ") == []


def test_the_instrument_guide_loads_in_live(linked, cfgdir):
    live, b, s = linked
    favor(cfgdir, live, Pad="sounds/Pad/Warm Pad")
    guide_setting(cfgdir, **{"Bongos (traditional)": {"path": "plugins/VST3/Synthy | Glass Lead",
                                                      "aliases": ["bongo"], "kind": "melodic"},
                             "Latin kit": "drums/909 Core Kit"})
    assert s.sounds(1) == [("Instrument guide", "Bongos (traditional)"), ("Sounds", "Pad")]  # (the kit: drum tracks)
    assert ("Instrument guide", "Latin kit") in s.sounds(4)
    s.set_sound(1, "Bongos (traditional)")
    dev = live.song.tracks[0].devices[0]
    assert dev.name == "Synthy" and dev.presets[dev.selected_preset_index] == "Glass Lead"
    assert s.instrument(1) == "Bongos (traditional)"
    s.set_sound(4, "Latin kit")
    assert live.song.tracks[3].devices[0].name == "909 Core Kit" and s.instrument(4) == "Latin kit"


def test_the_instrument_guide_tool(linked, cfgdir):
    live, b, s = linked
    look = tool(b, "ostinato_instrument_guide")
    assert "is empty" in look()
    guide_setting(cfgdir, **{"Bongos (traditional)": {"path": "plugins/VST3/Synthy | Glass Lead",
                                                      "aliases": ["bongo"], "notes": "high drum on C3"},
                             "Congas": "plugins/VST3/Nothing here"})
    got = look(instrument="bongos")
    assert "Bongos (traditional): plugins/VST3/Synthy | Glass Lead" in got and "high drum on C3" in got
    assert "in Live: yes" in got and "Congas" not in got
    assert "not in Live's browser" in look(instrument="conga")
    assert "Nothing for 'requinto'" in look(instrument="requinto")
    every = look(check=False)
    assert "Instrument guide (2)" in every and "in Live:" not in every


def test_the_instrument_guide_is_kept_from_a_call(linked, cfgdir):
    from ostinato.backends.ableton_live.backend import guide

    live, b, s = linked
    put = tool(b, "ostinato_instrument_guide_set")
    got = put(instrument="Bongos (traditional)", path="plugins/VST3/Synthy | Glass Lead", aliases=["bongo"])
    assert "added to the instrument guide" in got
    assert "not in Live's browser" in put(instrument="Congas", path="plugins/VST3/Nothing here")
    assert "a folder" in put(instrument="Plug-ins", path="plugins/VST3")
    assert "changed in" in put(instrument="bongos (traditional)", notes="high drum on C3")  # (its path kept)
    [e] = guide()
    assert (e.name, e.text, e.aliases, e.notes) == ("Bongos (traditional)", "plugins/VST3/Synthy | Glass Lead",
                                                    ["bongo"], "high drum on C3")
    saved = json.loads((cfgdir / "ableton_live" / "device.json").read_text())["instrument_guide"]
    assert saved["Bongos (traditional)"]["path"] == "plugins/VST3/Synthy | Glass Lead"
    assert "removed" in put(instrument="Bongos (traditional)", path="")
    assert guide() == [] and "Not changed: no 'Congas'" in put(instrument="Congas", path="")
