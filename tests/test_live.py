"""Ableton Live as the device: the notes of a clip and back (render), and the backend with a session against
Ostinato's real Remote Script, run in a stand-in for Live (fake_live)."""
import json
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
    assert wait_for(lambda: s.link == "on" and all(live.clip(t) is not None for t in range(1, 5)), 20), s.link_why
    assert wait_for(lambda: len(live.clip(4).notes) == 12, 10)  # (8 hats, 2 kicks, 2 snares)
    yield live, b, s
    s.close()
    b.stop()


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
    assert b.instruments.instrument(1) == "Bass (Operator)"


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
