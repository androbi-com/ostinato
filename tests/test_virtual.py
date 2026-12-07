"""The virtual device: its sequencer (on a clock of the tests' own), its player (with a fake MIDI output), and the
backend on the real process (silent: output none)."""
import json
import time
from fractions import Fraction as F

import pytest

from conftest import LEGACY, four_tracks, wait_for
from ostinato import states as ST
from ostinato.backends.virtual_gm import player as PL
from ostinato.backends.virtual_gm.backend import DeviceSetup, VirtualBackend
from ostinato.model import Event, Grid, GrooveUse, Note, Sequence
from ostinato.session import Session



def project_file():
    """The project in use, in its folder."""
    from ostinato import projects as PJ

    return PJ.project_dir(PJ.current()) / "project.json"

def q64(values) -> list[int]:
    """Groove values (exact fractions of a step) in whole 1/64 of a step, rounded: as an FM-1 plays them."""
    return [round(v * 64) for v in values]


def g64(*ks):
    """A groove from whole 1/64 of a step."""
    from ostinato.model import Groove

    return Groove([F(k, 64) for k in ks])


def seq(*events, steps=16, step=F(1, 4), kind="melodic"):
    return Sequence(kind, step * steps, list(events), Grid(step, steps, "1/16"))


def ev(step, *pitches, n=1, **kw):
    notes = [p if isinstance(p, Note) else Note(p) for p in pitches]
    return Event(F(step, 4), F(n, 4), notes, **kw)


class Rig:
    """A Sequencer whose messages are kept with the beat they were sent at (played in small pieces)."""

    def __init__(self):
        self.now, self.sent = 0.0, []
        self.s = PL.Sequencer(lambda port, m: self.sent.append((round(self.now, 3), *m)))
        self.s.set_tracks(LEGACY, PL.routes(LEGACY))

    def play(self, until, d=1 / 64):
        while self.now < until:
            self.now += d
            self.s.advance(self.now)

    def ons(self, ch=None):
        return [(b, k) for b, st, k, v in self.sent if st & 0xF0 == 0x90 and (ch is None or st & 15 == ch)]


# ---------------------------------------------------------------------- the sequencer

def test_every_note_once_and_ended():
    r = Rig()
    r.s.set_pattern(0, seq(ev(0, 60), ev(4, 62, 65), ev(15, 64)))
    r.play(8)
    assert [k for _, k in r.ons()] == [60, 62, 65, 64] * 2
    assert all(abs(b - x) <= 0.03 for (b, _), x in zip(r.ons(), [0, 1, 1, 3.75, 4, 5, 5, 7.75]))
    r.play(8.3)
    r.s.silence()
    assert not r.s._on and len([m for m in r.sent if m[1] & 0xF0 == 0x80]) == len(r.ons())


def test_pieces_do_not_matter():
    """However unevenly the clock wakes up, the same notes are played."""
    import random

    p = seq(*[ev(i, 60 + i) for i in range(16)], steps=16)
    want = None
    for d in (0.001, 0.013, 1 / 3, 1.7):
        r = Rig()
        r.s.set_pattern(0, p)
        r.s.set_pattern(1, seq(*[ev(i, 30 + i) for i in range(7)], steps=7))
        rng = random.Random(1)
        while r.now < 14:
            r.now = min(14, r.now + d * rng.uniform(0.3, 1.7))
            r.s.advance(r.now)
        got = ([k for _, k in r.ons(0)], [k for _, k in r.ons(1)])
        want = want or got
        assert got == want and len(got[0]) == 56 and len(got[1]) == 56


def test_tracks_loop_their_own_length():
    r = Rig()
    r.s.set_pattern(0, seq(ev(0, 60), steps=16))
    r.s.set_pattern(1, seq(ev(0, 40), steps=12))
    r.s.set_pattern(3, seq(ev(0, 36), steps=4, kind="drums"))
    r.play(12)
    assert len(r.ons(0)) == 3 and len(r.ons(1)) == 4 and len(r.ons(9)) == 12  # (drums on channel 10)


def test_articulation():
    hits = PL.compile_hits(seq(ev(0, Note(60, 100, "ghost")), ev(2, Note(61, 100, "hard"), accent=True),
                               ev(4, Note(62, 80, ratchet=4), n=2), ev(8, 63, muted=True),
                               ev(10, 64, slide=True), ev(11, 65), ev(0, 66, offset=F(-1, 16))))
    by = {}
    for start, dur, pitch, vel in hits:
        by.setdefault(pitch, []).append((start, dur, vel))
    assert by[60][0][2] == 45 and by[61][0][2] == 127
    assert [x[0] for x in by[62]] == [1.0, 1.125, 1.25, 1.375]
    assert 63 not in by
    assert by[64][0][0] + by[64][0][1] > by[65][0][0]  # the slide reaches into the next note
    assert by[66][0][0] == pytest.approx(4 - 1 / 16)  # early on the first step: at the end of the loop


def test_same_note_again_is_ended_first():
    r = Rig()
    r.s.set_pattern(0, seq(ev(0, 60, n=4, slide=True), ev(4, 60)))
    r.play(1.5)
    kinds = [m[1] & 0xF0 for m in r.sent]
    assert kinds[:3] == [0x90, 0x80, 0x90]
    r.play(2)
    assert not r.s._on  # (the first one's own end did not cut the second, and nothing hangs)


def test_changed_while_it_plays():
    r = Rig()
    r.s.set_pattern(0, seq(ev(0, 60, n=16)))
    r.play(1)
    r.s.set_pattern(0, seq(ev(8, 72)))
    r.play(4.2)
    assert [k for _, k in r.ons()] == [60, 72]
    assert any(m[1] == 0x80 and m[2] == 60 for m in r.sent)  # (the old note ends)


def test_mute_and_next_beat():
    r = Rig()
    r.s.set_pattern(0, seq(ev(4, 60)))
    assert r.s.next_beat(0.5) == 0.5 and r.s.next_beat(3) == 1.0
    r.s.muted[0] = True
    assert r.s.next_beat(3) == 3
    r.play(4)
    assert not r.sent
    r.s.muted[0] = False
    r.s.solo = {1}  # (another track soloed: silent too)
    assert r.s.next_beat(3) == r.s.pos + 3
    r.s.solo = {0}
    assert r.s.next_beat(3) < r.s.pos + 3


def test_origin_and_boundary():
    r = Rig()
    r.s.set_pattern(0, seq(ev(0, 60), ev(4, 62), steps=8))  # (2 beats)
    r.s.set_pattern(1, seq(ev(0, 64), steps=24))  # (6 beats: the longest)
    r.play(1.5)
    assert r.s.boundary("pattern", 4) == 6 and r.s.boundary("bar", 4) == 4 and r.s.boundary("beat", 4) == 2
    assert r.s.boundary("now", 4) == r.s.pos
    r.play(6)
    r.s.set_origin(6.5)  # (a switch at 6.5: the patterns start there)
    r.s.set_pattern(0, seq(ev(0, 72), steps=8))
    r.sent.clear()
    r.play(9)
    assert [b for b, k in r.ons(0)] == [6.516, 8.516]  # (from the switch on: 6.5 and 8.5, in 1/64 pieces)
    assert r.s.boundary("pattern", 4) == 12.5


def test_a_track_of_its_own():
    """A track's sequence started on its own: it starts at the end of its own pattern, and loops from there; the
    others go on as they were."""
    r = Rig()
    r.s.set_pattern(0, seq(ev(0, 60), steps=12))  # (3 beats)
    r.s.set_pattern(1, seq(ev(0, 64), steps=16))  # (4 beats)
    r.play(4.5)
    assert r.s.boundary("pattern", 4, {0}) == 6 and r.s.boundary("pattern", 4, {1}) == 8
    assert r.s.boundary("pattern", 4, {0, 1}) == 8  # (the latest of them)
    r.s.set_origin(5.0, {0})
    assert r.s.origins[:2] == [5.0, 0.0] and r.s.origin == 0.0
    assert r.s.boundary("pattern", 4, {0}) == 5  # (from its own origin now: it starts there)
    r.s.set_pattern(0, seq(ev(0, 72), steps=8))  # (2 beats, from 5)
    r.sent.clear()
    r.play(10)
    assert [round(b) for b, k in r.ons(0)] == [5, 7, 9] and {k for _, k in r.ons(0)} == {72}
    assert [round(b) for b, k in r.ons(1)] == [8]  # (track 2 as before)


def test_track_switch(rig):
    p, outs, events = rig
    pattern(p, 0, seq(ev(0, 60), steps=12))  # (3 beats)
    pattern(p, 1, seq(ev(0, 64), steps=16))  # (4 beats)
    p.handle("tempo", {"tempo": 240})
    p.handle("play", {})
    assert wait_for(lambda: outs and any(m[0] == 0x90 for m in outs[0].sent))
    assert p.handle("hold", {"tracks": [1]}) == {"held": True}
    pattern(p, 0, seq(ev(0, 72), steps=8))
    r = p.handle("release", {"at": "pattern"})
    assert r["at"] % 3 == 0
    pos = p.handle("position", {})
    assert pos["switch_at"] == r["at"] and pos["switch_tracks"] == [1]
    assert wait_for(lambda: any(e.get("event") == "switched" for e in events))
    assert p.seq.origins[0] == r["at"] and p.seq.origins[1] == 0.0 and p.seq.origin == 0.0
    assert p.handle("position", {})["origins"][:2] == [r["at"], 0.0]
    # two tracks on their way: the second joins the first's switch
    p.handle("hold", {"tracks": [1]})
    p.handle("hold", {"tracks": [2]})
    assert p.pending["only"] == {0, 1}
    p.handle("hold", {})
    assert p.pending["only"] is None  # (then all)
    p.handle("stop", {})


def test_sequence_switch(rig):
    p, outs, events = rig
    pattern(p, 0, seq(*[ev(i, 60) for i in range(0, 16, 2)]))  # (a note every half beat, 4 beats)
    p.handle("tempo", {"tempo": 240})
    p.handle("play", {})
    assert wait_for(lambda: outs and any(m[0] == 0x90 for m in outs[0].sent))
    assert p.handle("hold", {}) == {"held": True}
    pattern(p, 0, seq(ev(0, 72)))
    p.handle("track", {"track": 0, "program": 5})
    p.handle("track", {"track": 1, "muted": True})  # (a mute: at once)
    p.handle("tempo", {"tempo": 200})
    assert p.state()["project"]["tempo"] == 240 and p.seq.muted[1]  # (the tempo at the switch)
    r = p.handle("release", {"at": "pattern"})
    assert r["at"] % 4 == 0 and r["at"] > 0
    assert p.handle("release", {"at": "now"})["at"] == r["at"]  # (on its way: its beat stays)
    o = outs[0]
    assert wait_for(lambda: any(e.get("event") == "switched" for e in events))
    assert p.seq.origin == r["at"] and p.project["tempo"] == 200
    assert wait_for(lambda: any(m[:2] == [0x90, 72] for m in o.sent))
    i_prog, i_new = o.sent.index([0xC0, 5]), next(i for i, m in enumerate(o.sent) if m[:2] == [0x90, 72])
    assert i_prog < i_new and not any(m[:2] == [0x90, 60] for m in o.sent[i_new:])  # (the old pattern: no more)
    assert p.handle("hold", {}) == {"held": True}
    pattern(p, 0, seq(ev(0, 74)))
    p.handle("stop", {})  # (stopped before the switch: the next one at once)
    assert p.pending is None and p.seq.hits[0][0][2] == 74
    assert p.handle("hold", {}) == {"held": False}


def test_position(rig):
    p, outs, events = rig
    assert p.handle("position", {}) == {"playing": False}
    pattern(p, 0, seq(ev(0, 60)))
    p.handle("tempo", {"tempo": 240})
    p.handle("play", {})
    time.sleep(0.3)
    pos = p.handle("position", {})
    assert pos["playing"] and pos["origin"] == 0 and pos["tempo"] == 240 and pos["switch_at"] is None
    assert 0.8 < pos["beat"] < 3  # (0.3 s at 4 beats a second, and the start)
    p.handle("hold", {})
    pattern(p, 0, seq(ev(0, 62)))
    at = p.handle("release", {"at": "pattern"})["at"]
    assert p.handle("position", {})["switch_at"] == at  # (the origin from then on)
    p.handle("stop", {})
    assert p.handle("position", {}) == {"playing": False}


def test_playhead(virtual):
    s = Session(virtual)
    assert s.playhead() is None  # (not playing)
    s.set_playing("play")
    try:
        assert wait_for(lambda: s.playhead() is not None)
        a = s.playhead()
        time.sleep(0.2)
        b = s.playhead()
        assert set(a) == {"beat", "origin", "origins", "tempo", "switch_at", "switch_tracks"}
        assert b["beat"] > a["beat"] and set(a["origins"]) == {1, 2, 3, 4}
    finally:
        s.set_playing("stop")
    assert wait_for(lambda: s.playhead() is None)


def test_a_track_switches_alone(virtual, monkeypatch):
    """While it plays, a track's other sequence starts at the end of that track's own pattern; the others go on."""
    monkeypatch.setenv("OSTINATO_SEQUENCE_SWITCH", "pattern")
    s = Session(virtual)
    s.set_tempo(240)
    s.new_track_sequence(2, "B", copy=True)
    s.set_playing("play")
    try:
        assert wait_for(lambda: s.playhead() is not None)
        out = s.play_sequence(2, s.project.track(2).clips[0].name)
        assert any("it starts in" in x for x in out)
        c = s.cued()
        assert c is not None and c["tracks"] == [2]
        ph = s.playhead()
        assert ph["switch_tracks"] == [2] and ph["switch_at"] is not None
        assert wait_for(lambda: s.playhead()["origins"][2] == ph["switch_at"])
        assert s.playhead()["origins"][1] == 0.0  # (track 1 goes on from where it was)
    finally:
        s.set_playing("stop")


def test_starting_a_clip_or_scene_starts_the_playback(virtual, monkeypatch):
    """While nothing plays, starting a clip or a scene starts the playback (the setting launch_starts_playback);
    playing already, or the setting off: nothing more."""
    s = Session(virtual)
    first = s.project.track(1).clip.name
    s.new_track_sequence(1, "B")
    s.play_sequence(1, first)
    assert not s.playing()
    monkeypatch.setenv("OSTINATO_LAUNCH_STARTS", "0")
    assert s.launch_playback() is None and not s.playing()
    monkeypatch.setenv("OSTINATO_LAUNCH_STARTS", "1")
    s.play_sequence(1, "B")
    try:
        assert s.launch_playback() == "the playback starts" and wait_for(lambda: s.playing())
        assert s.launch_playback() is None  # (playing already)
    finally:
        s.set_playing("stop")


def test_solo(virtual):
    s = Session(virtual)
    assert s.track_soloed(1) is False
    s.set_track_muted(2, True)
    s.set_track_muted(3, True)
    assert s.set_track_solo(3, True) is True  # (unmuted)
    assert not s.track_muted(3) and s.track_muted(2) and not s.track_muted(1)  # (the others' mutes stay)
    assert [s.track_soloed(t) for t in (1, 2, 3, 4)] == [False, False, True, False]
    assert s.set_track_solo(1, True) and virtual.mixer.soloed() == {1, 3}
    assert s.set_track_solo(3, False) is False and virtual.mixer.soloed() == {1}
    assert s.set_track_solo(2, True, exclusive=True) and virtual.mixer.soloed() == {2}  # (the others' solo goes)
    s.set_track_solo(2, False)
    s.set_track_solo(1, True)
    s.set_track_solo(1, False)
    assert virtual.mixer.soloed() == set()
    with pytest.raises(ValueError):
        s.set_track_solo(9, True)



# ---------------------------------------------------------------------- the player

class FakeOut:
    def __init__(self):
        self.sent, self.closed, self.fail = [], False, False

    def send(self, m):
        if self.fail:
            raise OSError("unplugged")
        self.sent.append(list(m))

    def close(self):
        self.closed = True


@pytest.fixture
def rig(tmp_path):
    outs, events = [], []

    def opener(name):
        outs.append(FakeOut())
        outs[-1].name = name
        return outs[-1]
    p = PL.Player(tmp_path / "project.json", "auto", events.append,
                  names=lambda: ["loopMIDI Port 4", "Microsoft GS Wavetable Synth 0"], opener=opener)
    p.handle("tracks", {"kinds": LEGACY})
    p.start()
    yield p, outs, events
    p.close()


def pattern(p, t, s):
    return p.handle("pattern", {"track": t, "seq": ST.seq_to_dict(s)})


def test_plays_on_the_synth_and_gives_it_back(rig, monkeypatch):
    p, outs, _ = rig
    monkeypatch.setattr(PL, "IDLE_CLOSE_S", 0.1)
    pattern(p, 0, seq(*[ev(i, 60 + i) for i in range(16)]))
    p.handle("track", {"track": 0, "program": 11, "level": 0})
    p.handle("tempo", {"tempo": 240})
    assert not outs  # (only held while it plays)
    st = p.handle("play", {})
    assert st["playing"] and st["output"] == "Microsoft GS Wavetable Synth"
    o = outs[0]
    assert o.name == "Microsoft GS Wavetable Synth 0"  # (not the other port that is there)
    assert [0xC0, 11] in o.sent and [0xB0, 7, 0] in o.sent and [0xB9, 7, 100] in o.sent
    assert wait_for(lambda: len([m for m in o.sent if m[0] == 0x90]) >= 6)
    p.handle("track", {"track": 0, "muted": True})
    on = [m[1] for m in o.sent if m[0] == 0x90]
    off = [m[1] for m in o.sent if m[0] == 0x80]
    assert sorted(on) == sorted(off)  # (muted: what sounded ended)
    assert not p.handle("stop", {})["playing"]
    assert wait_for(lambda: o.closed)
    p.handle("play", {})
    assert len(outs) == 2 and [0xC0, 11] in outs[1].sent


def test_output_settings():
    names = ["loopMIDI Port 4", "Felucca 2", "FluidSynth 1"]
    assert PL.find_output("auto", names) == "FluidSynth 1"
    assert PL.find_output("auto", names[:2]) is None  # (another instrument is never taken by itself)
    assert PL.find_output("none", names) is None
    assert PL.find_output("loopmidi", names) == "loopMIDI Port 4"


def test_output_in_use_or_missing(tmp_path):
    def busy(name):
        raise OSError("already open")
    p = PL.Player(None, "auto", names=lambda: ["Microsoft GS Wavetable Synth 0"], opener=busy)
    with pytest.raises(ValueError, match="another program"):
        p.handle("play", {})
    assert not p.playing
    p = PL.Player(None, "nothing like it", names=lambda: [])
    with pytest.raises(ValueError, match="no MIDI output"):
        p.handle("play", {})
    p = PL.Player(None, "auto", names=lambda: [])  # no synth at all: silently
    assert p.handle("play", {})["playing"] and p.state()["output"] is None
    p.close()


def test_output_fails_while_playing(rig):
    p, outs, events = rig
    pattern(p, 0, seq(*[ev(i, 60) for i in range(16)]))
    p.handle("play", {})
    outs[0].fail = True
    assert wait_for(lambda: events)
    assert "unplugged" in events[0]["text"] and p.playing and outs[0].closed


def test_project_is_kept(rig, tmp_path):
    p, _, _ = rig
    pattern(p, 2, seq(ev(3, 67), steps=64))
    p.handle("tempo", {"tempo": 97})
    p.handle("track", {"track": 3, "program": 25, "pan": -200})
    p.close()
    q = PL.Player(tmp_path / "project.json", "none", names=lambda: [])
    x = q.state()["project"]
    assert q.warning is None and x["tempo"] == 97 and x["tracks"][3]["program"] == 25 and x["tracks"][3]["pan"] == -100
    assert ST.seq_from_dict(x["tracks"][2]["seq"]).events[0].pitches == [67]


def test_broken_project_file(tmp_path):
    path = tmp_path / "project.json"
    d = PL.new_project(LEGACY)
    d["tracks"][1]["seq"]["grid"]["steps"] = 999
    d["tracks"][0]["program"] = 5
    path.write_text(json.dumps(d))
    p = PL.Player(path, "none", names=lambda: [])
    assert "track 2" in p.warning and p.project["tracks"][0]["program"] == 5  # (the rest is kept)
    assert (tmp_path / "project.broken.json").exists()
    p.close()
    assert path.exists()
    path.write_text("not json")
    assert PL.Player(path, "none", names=lambda: []).warning


@pytest.mark.parametrize("bad", [
    lambda d: d.pop("grid"), lambda d: d["grid"].update(steps=65), lambda d: d.update(length="9"),
    lambda d: d["events"][0].update(start="99"), lambda d: d["events"][0]["notes"][0].update(pitch=300),
    lambda d: d.update(kind="drums"), lambda d: d["events"][0].update(length="1/0")])
def test_refuses_what_it_cannot_hold(bad):
    p = PL.Player(None, "none", names=lambda: [])
    d = ST.seq_to_dict(seq(ev(0, 60)))
    bad(d)
    with pytest.raises(ValueError):
        p.handle("pattern", {"track": 0, "seq": d})
    with pytest.raises(ValueError):
        p.handle("track", {"track": 7})
    assert not p.project["tracks"][0]["seq"]["events"]


def test_tempo_changes_without_a_jump():
    t = [0.0]
    p = PL.Player(None, "none", names=lambda: [], clock=lambda: t[0])
    p.handle("play", {})
    t[0] = 10.0
    b = p._beat(t[0])
    p.handle("tempo", {"tempo": 60})
    assert p._beat(t[0]) == pytest.approx(b) == pytest.approx(20)
    t[0] = 11.0
    assert p._beat(t[0]) == pytest.approx(21)


def test_levels():
    assert PL.level_cc(0) == 0 and PL.level_cc(PL.LEVEL_0DB) == 100 and PL.level_cc(127) == 127
    assert PL.pan_cc(0) == 64 and PL.pan_cc(-100) == 1 and PL.pan_cc(100) == 127


# ---------------------------------------------------------------------- the backend, on the real process

@pytest.fixture
def virtual(cfgdir):
    (cfgdir / "virtual_gm").mkdir()
    (cfgdir / "virtual_gm" / "device.json").write_text('{"output": "none"}')
    four_tracks()
    b = VirtualBackend()
    b.start(None)
    yield b
    b.stop()


def test_backend_basics(virtual, cfgdir):
    b = virtual
    s = Session(b)
    assert b.connection.not_ready() is None and [t.kind for t in s.tracks()] == ["melodic"] * 3 + ["drums"]
    assert s.instrument(1) == "Acoustic Grand Piano" and s.instrument(4) == "DRUMS kit Standard"
    assert s.set_sound(1, "vibraphone")[1] == "Vibraphone" and s.set_sound(4, "tr808")[1] == "DRUMS kit TR-808"
    with pytest.raises(ValueError, match="did you mean: Marimba"):
        s.set_sound(1, "Marimbas")
    assert len(s.sounds(2)) == 128 and len({n for _, n in s.sounds(2)}) == 128
    assert s.set_track_level(1, "-12dB")[1].text == "-12.0dB" and s.set_track_level(1, "off")[1].text == "OFF"
    assert s.set_track_pan(2, "L30")[1].text == "L30" and s.set_track_muted(3, True) is True
    assert s.set_tempo(300) == (120.0, 240.0)
    assert s.set_playing("play") is True and s.playing() and s.set_playing("toggle") is False
    b.stop()
    c = VirtualBackend()
    c.start(None)
    try:
        assert Session(c).instrument(1) == "Vibraphone" and Session(c).tempo() == 240  # (kept)
    finally:
        c.stop()


def test_write_read_undo(virtual):
    s = Session(virtual)
    rep = s.write(1, seq(ev(0, 60, 64, 67, 71, 74, n=8), ev(4, 62), steps=32), "test")
    assert rep.changed == 2 and rep.length_changed and rep.notes == []  # (Ostinato's chords: up to 16 notes)
    assert len(s.read(1).events[0].notes) == 5
    big = s.write(3, seq(ev(0, *range(40, 57))), "seventeen")
    assert "kept the first 16" in big.notes[0] and len(s.read(3).events[0].notes) == 16
    s.undo(3)
    got = s.read(1, refresh=True)
    assert got.kind == "chords" and got.grid.steps == 32 and got.events[0].length == 1  # (cut at the next note)
    assert s.write(1, got, "same").changed == 0
    s.undo(1)
    assert s.read(1).events == [] and s.read(1).grid.steps == 16
    from ostinato.model import MAX_STEPS

    assert s.write(1, seq(steps=MAX_STEPS), "the longest").length_changed  # (Ostinato's own limit: the virtual device's)
    with pytest.raises(ValueError, match=f"{MAX_STEPS} steps"):
        s.write(1, seq(steps=MAX_STEPS + 1), "too long")
    s.undo(1)
    s.write(4, seq(ev(0, 36, 42, n=4), kind="drums"), "beat")
    assert s.read(4).kind == "drums" and s.read(4).events[0].length == F(1, 4)
    assert s.clear(4, note_only="HAT")[1] == 1 and s.read(4).events[0].pitches == [36]
    g = s.engine.run_once(2, "chord_progression")
    assert g["written"] and s.read(2).events


def test_keys_are_ostinatos(virtual, cfgdir):
    """The project's key, or a clip's own (set through its track: the clip it plays); kept by Ostinato, not by the
    device."""
    s = Session(virtual)
    assert virtual.keys is None and "keys" not in virtual.capabilities()
    assert (s.key(1).root, s.key(1).scale) == (0, "major") and s.key(4) is None
    assert "major" in s.engine.run_once(1, "chord_progression")["scale"]
    assert all(p % 12 in (0, 2, 4, 5, 7, 9, 11) for e in s.read(1).events for p in e.pitches)
    s.set_key(None, "Bb", "dorian")
    assert (s.key(2).root, s.key(2).scale) == (10, "dorian") and not s.own_key(2)
    assert "dorian" in s.engine.run_once(3, "chord_progression")["scale"]
    s.set_key(3, scale="lydian")  # (the clip it plays: its own; the root stays)
    assert (s.key(3).root, s.key(3).scale) == (10, "lydian") and s.own_key(3)
    assert s.project.track(3).clip.key == (10, "lydian")
    s.set_key(None, "D")  # (the project's root: track 3's clip keeps its own)
    assert (s.key(1).root, s.key(1).scale, s.key(3).root) == (2, "dorian", 10)
    assert "clips with their own: track 3" in s.set_key_text()
    with pytest.raises(ValueError, match="not a root"):
        s.set_key(None, "H")
    with pytest.raises(ValueError, match="drum track"):
        s.set_key(4, "C")
    assert (Session(virtual).key(3).scale, Session(virtual).key(1).root) == ("lydian", 2)  # (kept)
    s.set_key(3, shared=True)
    assert not s.own_key(3) and s.key(3).scale == "dorian"
    assert "scale" not in DeviceSetup.describe()["schema"]


def test_key_of_older_settings(cfgdir):
    """The key older versions kept in the virtual device's settings becomes the shared key (and leaves them)."""
    from ostinato.keys import KeyStore

    (cfgdir / "virtual_gm").mkdir()
    (cfgdir / "virtual_gm" / "device.json").write_text('{"output": "none", "root": "A", "scale": "natural minor"}')
    assert KeyStore().shared == (9, "natural minor")
    assert "root" not in json.loads((cfgdir / "virtual_gm" / "device.json").read_text())
    assert not DeviceSetup.load_config().notes


def test_scenes(virtual):
    """A scene starts a sequence of each track: its notes come back; the sounds, tempo and keys are the tracks' and
    the project's, and stay. The device plays it."""
    s = Session(virtual)
    s.write(1, seq(ev(0, 60, accent=True), ev(3, Note(62, 90, "ghost", 2))), "a")
    s.set_sound(1, "Flute")
    s.save_state("sketch")
    s.new_sequence("other")
    assert s.read(1).events == [] and s.instrument(1) == "Flute"
    s.write(1, seq(ev(4, 64)), "b")
    s.set_sound(1, "Oboe")
    s.set_tempo(150)
    s.set_key(2, "E", "phrygian")
    out = s.load_state("sketch")
    assert out[-1] == "playing on the device (linked)"
    assert all("as in 'sketch'" in x for x in s.compare_state())
    assert s.instrument(1) == "Oboe" and s.tempo() == 150 and s.read(1).events[0].accent
    assert virtual.dev.seq(1).events[0].accent and virtual.dev.state["project"]["tempo"] == 150  # (played)
    assert (s.key(2).root, s.key(2).scale) == (0, "major")  # (the key was "other"'s clip's own)
    s.load_state("other")
    assert (s.key(2).root, s.key(2).scale) == (4, "phrygian")
    s.load_state("sketch")
    assert s.undo_depth(1) == 0  # (another sequence: its own undo)
    s.load_state("other")
    assert [e.pitches for e in s.read(1).sounding()] == [[64]]
    with pytest.raises(ValueError):
        s.restore_exact("sketch")


def test_a_sketch_goes_to_the_fm1_and_back(virtual, sloop):
    """A sequence made with one kind of device, loaded while another is connected: it is Ostinato's, and that device
    plays it (the notes, the mix, the tempo; a sound it does not have is left as it is)."""
    s, (b, sim) = Session(virtual), sloop
    s.write(1, seq(ev(0, 60), ev(4, 62, 65, n=2)), "a")
    s.write(4, seq(ev(0, 36), ev(4, 38), kind="drums"), "b")
    s.set_sound(1, "Vibraphone")  # (a General MIDI sound: the FM-1 has none of that name)
    s.set_track_level(2, "-20dB")
    s.set_tempo(99)
    s.save_state("from virtual", exact=False)
    f = Session(b, previous=s)  # (as after a switch: Ostinato's sequence stays)
    assert f.link == "waits" and "something else" in f.link_why  # (the FM-1 holds its own)
    with pytest.raises(ST.StateError, match="no exact copy"):
        f.restore_exact("from virtual")
    out = "\n".join(f.load_state("from virtual", backup=False))
    assert "linked" in out and f.link == "on"
    assert [e.pitches for e in b.reader.read(1).sounding()] == [[60], [62, 65]]  # (on the FM-1)
    assert [e.pitches for e in f.read(4).sounding()] == [[36], [38]]
    assert f.track_level(2).text == "-20.0dB" and f.tempo() == 99 and b.tempo.tempo() == 99
    assert any("not on the device" in e.text for e in f.log_entries if e.kind == "link")  # (no grand piano there)
    f.save_state("from fm1")
    s.load_state("from fm1", backup=False)
    assert [e.pitches for e in s.read(2).sounding()] == [e.pitches for e in f.read(2).sounding()]


def test_groove_is_kept_by_ostinato(virtual, cfgdir):
    """The groove is Ostinato's (in its project, project.json), not the device's: a new session has it, and knows
    what is written into the device's tracks (that device's rendered.json)."""
    from ostinato.session import Session

    s = Session(virtual)
    for t in (1, 2, 3):
        s.write(t, seq(*[ev(i, 60) for i in range(16)]), "sixteenths")
    s.write(4, seq(*[ev(i, 42) for i in range(16)], kind="drums"), "hats")
    s.set_groove_preset("samba")
    assert json.loads(project_file().read_text())["grooves"]["groove"]["name"] == "samba"
    assert json.loads((cfgdir / "virtual_gm" / "rendered.json").read_text())["1"]["name"] == "samba"
    assert not (cfgdir / "grooves.json").exists()
    t = Session(virtual)
    assert t.groove().name == "samba" and t.groove_tracks() == [1, 2, 3, 4]
    assert all(e.offset == 0 for e in t.read(1).events)
    assert "groove" not in json.dumps(virtual.dev.state["project"])  # (the device knows only offsets)


def test_groove_goes_to_the_fm1_and_back(virtual, sloop):
    """A sequence with a groove, from the virtual device to the FM-1 (its nudges) and back."""
    s, (b, sim) = Session(virtual), sloop
    for t in (1, 2, 3):
        s.write(t, seq(*[ev(i, 60 + t) for i in range(16)]), "sixteenths")
    s.write(4, seq(*[ev(i, 42) for i in range(16)], kind="drums"), "hats")
    s.set_groove_preset("samba")
    s.save_state("samba sketch", exact=False)
    f = Session(b, previous=s)
    assert f.groove_supported()  # (SLOOP's nudges)
    f.load_state("samba sketch", backup=False)
    assert f.groove().name == "samba" and f.groove_tracks() == [1, 2, 3, 4]
    with b.dev.state.lock:
        micro = list(b.dev.state.tracks[0].micro[:4])
    assert micro == [0, 0, -8, -6]  # (written into the FM-1's nudges)
    assert all(e.offset == 0 for e in f.read(1).events)
    # and back: the sequence saved with the FM-1, onto the virtual device
    f.save_state("from fm1", exact=False)
    s.load_state("from fm1", backup=False)
    assert s.groove().name == "samba" and [round(e.offset * 4 * 64) for e in virtual.dev.seq(1).events[:4]] \
        == [0, 0, -8, -6]
    assert all(e.offset == 0 for e in s.read(1).events)


def test_fm1_nudges_come_over_as_offsets(virtual, sloop):
    """A nudge set on the FM-1 (no groove) arrives on the virtual device as the note's own offset."""
    s, (b, sim) = Session(virtual), sloop
    f = Session(b, previous=s)
    f.write(1, seq(ev(0, 60), ev(4, 62)), "notes")
    n = f.read(1)
    n.events[1].offset = F(5, 64) / 4
    f.write(1, n, "nudge")
    assert f.read(1).events[1].offset == F(5, 256)
    f.save_state("nudged", exact=False)
    s.load_state("nudged", backup=False)
    assert s.read(1).events[1].offset == F(5, 256) and virtual.dev.seq(1).events[1].offset == F(5, 256)


def test_the_process_ends(virtual):
    b = virtual
    s = Session(b)
    s.write(1, seq(ev(0, 60)), "a")
    time.sleep(PL.SAVE_AFTER_S + 0.5)  # (saved by then)
    b.dev.link.proc.kill()
    assert wait_for(lambda: not b.connection.status()["connected"])
    assert "ostinato_connect" in b.connection.not_ready() and s.playing() is False
    with pytest.raises(ValueError, match="not running"):
        s.set_track_muted(1, True)
    assert any("process ended" in e.text for e in s.events_since(0))
    assert "Using the virtual device" in b.connection.connect() and s.read(1).events[0].pitches == [60]
    assert s.set_track_muted(1, True)


def test_never_started():
    """Its tools while no device is connected."""
    b = VirtualBackend()
    assert "No device connected" in b.connection.not_ready() and b.tracks.list_tracks() == []
    Session(b).close()


# ---------------------------------------------------------------------- grooves

def test_groove_model():
    """A groove holds its values exactly, as fractions of a step; old data in 1/res of a step reads as it was."""
    from ostinato.model import Groove

    g = Groove.from_percents([0, 10, -10, 0])
    assert g.values == [0, F(1, 10), -F(1, 10), 0]  # (exactly: no 1/64 grid)
    assert g.lag(F(1, 4)) == F(1, 40) and g.lag(F(1, 4) + 1) == g.lag(F(1, 4))  # (repeats every 4 steps)
    assert g.lag(F(3, 8)) == 0  # (halfway from +10% to -10%)
    assert g.resample(F(1, 4), 8).values == [0, F(1, 10), -F(1, 10), 0] * 2
    assert g.resample(F(1, 8), 4).values == [0, F(1, 10), F(1, 5), 0]  # (on 1/32: the same lag, in the shorter step)
    assert Groove.from_percents([10.4, 0]).values == [F(13, 125), 0]  # (a decimal stays exact)
    assert Groove.from_percents([90, 0]).values[0] < F(1, 2)  # (kept within the range)
    for bad in ([F(1, 2), 0], [F(-33, 64), 0], ["x", 0], [], [0]):  # (one step: no groove)
        with pytest.raises(ValueError):
            Groove(bad)
    assert Groove.from_dict(g.to_dict()) == g and g.to_dict()["values"] == ["0", "1/10", "-1/10", "0"]
    assert Groove.from_dict({"values": [0, 6], "step": "1/4", "res": 64}).values == [0, F(6, 64)]  # (as kept before)


def test_groove_timing_at_120(virtual):
    """Four sixteenths at 120 BPM, groove 0 / +10% / -10% / 0: 0, 137.5, 237.5, 375 ms, exactly (the virtual device
    plays offsets as they are). The session writes the groove into the notes' offsets; the device only plays them."""
    from ostinato.session import Session

    s = Session(virtual)
    for t in (1, 2, 3):
        s.write(t, seq(*[ev(i, 60) for i in range(4)], steps=4), "sixteenths")
    s.write(4, seq(*[ev(i, 42) for i in range(4)], steps=4, kind="drums"), "hats")
    s.set_groove([0, 10, -10, 0])
    raw = virtual.dev.seq(1)  # (what is on the device)
    assert [e.offset * 4 for e in raw.events] == [0, F(1, 10), -F(1, 10), 0]
    assert all(e.offset == 0 for e in s.read(1).events)  # (what everything above sees)
    ms = [h[0] * 500 for h in PL.compile_hits(raw)]
    for got, want in zip(ms, [0, 137.5, 237.5, 375]):
        assert abs(got - want) < 1e-9
    # a nudge of the notes' own is kept apart from the groove
    own = s.read(2)
    own.events[1].offset = F(1, 64)
    s.write(2, own, "nudge")
    assert s.read(2).events[1].offset == F(1, 64)
    assert virtual.dev.seq(2).events[1].offset == F(1, 64) + F(1, 40)
    s.set_groove(None)
    assert [e.offset for e in virtual.dev.seq(2).events] == [0, F(1, 64), 0, 0]


def test_groove_on_tracks_of_different_lengths(virtual):
    """Tracks of 64 and 32 steps: the groove's steps can be edited (up to 32 of them), and it goes onto all of them;
    another step length blocks editing."""
    from ostinato.session import Session

    s = Session(virtual)
    for t in (1, 2, 3):
        s.write(t, seq(*[ev(i, 60) for i in range(64)], steps=64), "64")
    s.write(4, seq(*[ev(i, 42) for i in range(32)], steps=32, kind="drums"), "32")
    grid, why = s.groove_grid()
    assert why is None and grid.steps == 32 and grid.step == F(1, 4)
    s.set_groove([0, 10, -10, -10])
    assert s.groove_tracks() == [1, 2, 3, 4]
    assert [round(e.offset * 4 * 64) for e in virtual.dev.seq(4).events[:4]] == [0, 6, -6, -6]
    with pytest.raises(ValueError, match="must divide 32"):
        s.set_groove([0] * 64)
    # straight: every step to 0, the length and the tracks stay
    s.set_groove_preset("samba")
    s.set_groove_use(False, {2: False})
    g = s.set_groove_straight()
    assert g.values == [0, 0, 0, 0] and g.name == "" and s.groove_tracks() == [1, 3, 4]
    assert all(e.offset == 0 for e in virtual.dev.seq(1).events)
    s.set_groove([0, 10, -10, -10])
    s.set_groove_use(True)
    assert any(ok for p, ok, _ in s.groove_presets() if p.name == "samba")
    with pytest.raises(ValueError, match="2..64 steps"):  # (one step would only move the whole track)
        s.set_groove([10])
    s.set_length(4, steps=33)  # (64 and 33 steps: no common divisor of 2 or more)
    assert s.groove_grid()[0] is None and "common divisor" in s.groove_grid()[1]
    s.set_length(4, steps=32, div="1/8")
    assert s.groove_grid()[0] is None and "same step length" in s.groove_grid()[1]
    with pytest.raises(ValueError, match="same step length"):
        s.set_groove([0, 10])


def test_a_groove_counts_only_the_tracks_that_play(virtual):
    """A stopped track plays nothing: the groove's grid, "all" and what plays the groove leave it out; it keeps its
    place in the groove. A track that starts to play a clip the groove does not fit switches "all" off."""
    from ostinato.session import Session

    s = Session(virtual)
    for t in (1, 2, 3):
        s.write(t, seq(*[ev(i, 60) for i in range(16)]), "16")
    s.write(4, seq(*[ev(i, 42) for i in range(16)], kind="drums"), "16")
    s.set_groove([0, 10, -10, -10])
    s.set_length(2, steps=6)  # (now: not all; 1, 3, 4)
    s.set_groove_use(None, {3: False})
    assert s.groove_use() == GrooveUse(False, [1, 4])
    s.stop_track(2)
    grid, why = s.groove_grid()
    assert why is None and grid.steps == 16  # (2's 6 steps no longer count)
    assert s.set_groove_use(True).all and s.groove_tracks() == [1, 3, 4]
    s.stop_track(3)  # (stopping changes nothing)
    assert s.groove_use().all and s.groove_tracks() == [1, 4]
    s.play_sequence(3, s.project.track(3).clip.name)  # (it fits: still all)
    assert s.groove_use().all and s.groove_tracks() == [1, 3, 4]
    s.play_sequence(2, s.project.track(2).clip.name)  # (6 steps: all goes off, the tracks that fit keep it)
    assert s.groove_use() == GrooveUse(False, [1, 3, 4]) and s.groove_tracks() == [1, 3, 4]
    for t in (1, 2, 3, 4):
        s.stop_track(t)
    assert s.groove_grid() == (None, "no track plays a clip") and s.groove_tracks() == []


def test_groove_use_rules():
    from ostinato.model import Groove, GrooveUse

    g = Groove([0, F(6, 64), F(-10, 64), F(-10, 64)])
    a, b = Grid(F(1, 4), 16, "1/16"), Grid(F(1, 4), 32, "1/16")
    odd, eighths = Grid(F(1, 4), 6, "1/16"), Grid(F(1, 2), 16, "1/8")
    assert g.fits(a) and g.fits(b) and not g.fits(odd) and not g.fits(eighths)
    assert g.fits_all([a, a]) and g.fits_all([a, b]) and not g.fits_all([a, odd])  # (lengths may differ)
    grids = {1: a, 2: a, 3: a, 4: a}
    use = GrooveUse()
    assert all(use.plays(g, t, grids) for t in grids) and use.after_lengths(g, grids, dict(grids)) is use
    # a length changes: "all" is off; the tracks that still fit keep it, one by one
    new = {**grids, 2: odd}
    u = use.after_lengths(g, grids, new)
    assert u == GrooveUse(False, [1, 3, 4]) and not u.plays(g, 2, new) and u.plays(g, 1, new)
    # back to the same length: nothing comes back by itself
    assert u.after_lengths(g, new, grids) == GrooveUse(False, [1, 3, 4])
    # one by one: a track that no longer fits loses it, one that still fits keeps it
    assert u.after_lengths(g, grids, {**grids, 1: b, 3: eighths}) == GrooveUse(False, [1, 4])
    assert GrooveUse.from_dict(u.to_dict()) == u and GrooveUse.from_dict(None) == GrooveUse()


def test_one_groove_and_its_tracks(virtual):
    from ostinato.session import Session

    s = Session(virtual)
    assert s.groove() is None
    for t in (1, 2, 3):
        s.write(t, seq(*[ev(i, 60) for i in range(16)]), "sixteenths")
    s.write(4, seq(*[ev(i, 42) for i in range(16)], kind="drums"), "hats")
    with pytest.raises(ValueError, match="must divide"):
        s.set_groove([0, 10, 0])
    before, after = s.set_groove([0, 15, -15, -15])
    assert before is None and after.values == [0, F(3, 20), -F(3, 20), -F(3, 20)] and after.step == F(1, 4)
    assert s.groove_use().all and s.groove_tracks() == [1, 2, 3, 4]
    # a length changes: no longer on all tracks; the ones that fit keep it, one by one
    s.set_length(2, steps=6)
    assert s.groove_use() == GrooveUse(False, [1, 3, 4]) and s.groove_tracks() == [1, 3, 4]
    assert any("no longer applied to all" in e.text for e in s.events_since(0))
    with pytest.raises(ValueError, match="must divide 2"):  # (16 and 6 steps: a groove of 2 steps)
        s.set_groove([0, 10, -10, -10])
    with pytest.raises(ValueError, match="does not fit"):
        s.set_groove_use(True)
    with pytest.raises(ValueError, match="does not fit"):
        s.set_groove_use(None, {2: True})
    assert s.set_groove_use(None, {3: False}).tracks == [1, 4] and s.groove_tracks() == [1, 4]
    # the same length again: nothing is switched on by itself; then all, by the user
    s.set_length(2, steps=16)
    assert s.groove_tracks() == [1, 4]
    assert s.set_groove_use(None, {2: True}).tracks == [1, 2, 4]
    assert s.set_groove_use(True).all and s.groove_tracks() == [1, 2, 3, 4]
    off2 = s.set_groove_use(None, {2: False})  # (one by one from "all": every track that fits, then 2 off)
    assert not off2.all and off2.tracks == [1, 3, 4]
    s.set_groove_use(True)
    # the project's: starting a scene leaves it as it is
    s.set_groove_use(False, {3: False})
    s.save_state("swung")
    s.new_sequence("other")
    s.load_state("swung")
    assert s.groove().values == [0, F(3, 20), -F(3, 20), -F(3, 20)] and s.groove_use() == GrooveUse(False, [1, 2, 4])
    with pytest.raises(ValueError):
        s.set_groove([0, "late"])
    # straight: no track plays it, the groove is kept; all brings it back
    assert s.set_groove_use(False, {t: False for t in (1, 2, 3, 4)}) == GrooveUse(False, [])
    assert s.groove_tracks() == [] and s.groove().values == [0, F(3, 20), -F(3, 20), -F(3, 20)]
    assert s.set_groove_use(True).all and s.groove_tracks() == [1, 2, 3, 4]
    s.set_length(2, steps=7)
    assert s.set_groove(None)[1] is None  # (straight: always)


def test_groove_presets():
    from ostinato.music import grooves as GR

    assert q64(GR.fit(GR.BY_NAME["samba"], F(1, 4)).values) == [0, 0, -8, -6]
    assert GR.fit(GR.BY_NAME["samba"], F(1, 4)).values[2:] == [-F(89, 750), -F(73, 750)]  # (exactly: the bands' mean)
    assert GR.fit(GR.BY_NAME["jazz_swing_medium"], F(1, 4)) is None  # (would need more than half a step)
    assert GR.fit(GR.BY_NAME["jembe_manjanin"], F(1, 4)) is None  # (ternary: not on a binary grid)
    assert GR.fit(GR.BY_NAME["jembe_woloso"], F(1, 6)) is None  # (binary: not on a ternary grid)
    assert len(GR.fit(GR.BY_NAME["viennese_waltz"], F(1, 2)).values) == 6
    for p in GR.PRESETS:  # (every preset goes onto its own grid, and is found again)
        assert GR.matching(GR.fit(p, p.step)) is p


def test_groove_preset_on_the_device(virtual):
    from ostinato.session import Session

    s = Session(virtual)
    for t in (1, 2, 3):
        s.write(t, seq(*[ev(i, 60) for i in range(16)]), "sixteenths")
    s.write(4, seq(*[ev(i, 42) for i in range(16)], kind="drums"), "hats")
    fits = {p.name: ok for p, ok, _ in s.groove_presets()}
    assert fits["samba"] and fits["breakbeat_swing"] and not fits["jazz_swing_medium"]
    _, g = s.set_groove_preset("Samba")
    assert q64(g.values) == [0, 0, -8, -6] and g.name == "samba" and s.groove_tracks() == [1, 2, 3, 4]
    # custom: the same steps, no longer the preset; a moved step is custom too
    g = s.set_groove_custom()
    assert q64(g.values) == [0, 0, -8, -6] and g.name == "" and s.groove().name == ""
    s.set_groove_preset("samba")
    assert s.groove().name == "samba"
    s.set_groove([0, 0, -12.5, 0])
    assert s.groove().name == ""
    with pytest.raises(ValueError, match="does not go onto"):
        s.set_groove_preset("jazz swing medium")
    with pytest.raises(ValueError, match="no groove preset"):
        s.set_groove_preset("polka")


def test_groove_preset_compatibility():
    from ostinato.model import GRIDS
    from ostinato.music import grooves as GR

    assert GR.compat_text(GR.BY_NAME["viennese_waltz"], GRIDS) == "1/4, length N×3; 1/8, length N×6"
    assert GR.compatible(GR.BY_NAME["jazz_swing_fast"], GRIDS) == [("1/8", 2), ("1/16", 4)]  # (49% of a 16th)
    assert GR.compatible(GR.BY_NAME["jazz_swing_medium"], GRIDS) == [("1/8", 2)]  # (on 16ths: 2/3 of a step)
    assert GR.compatible(GR.BY_NAME["jembe_manjanin"], GRIDS) == [("8T", 3), ("16T", 6)]


def test_swing_and_your_own_groove_presets(virtual, cfgdir):
    """The swing knob: only on a pure swing (straight is one), every second step late, the length kept. A groove
    saved as a preset of the user's: listed with the others, set again, deleted (the groove stays, custom)."""
    from ostinato.model import Groove
    from ostinato.music import grooves as GR

    assert GR.is_swing(None) and GR.is_swing(g64(0, 6, 0, 6)) and GR.is_swing(Groove([0, 0]))
    assert not GR.is_swing(g64(0, 6, 0, 4)) and not GR.is_swing(g64(3, 6)) and not GR.is_swing(g64(0, 6, 0))
    s = Session(virtual)
    for t in (1, 2, 3):
        s.set_length(t, steps=16)
    s.write(4, seq(ev(0, 36), kind="drums"), "kick")
    s.set_groove_swing(9.375)  # (no groove yet: 2 steps)
    assert s.groove().values == [0, F(6, 64)]
    s.set_groove([0, 0, 0, 0])
    s.set_groove_swing(25)  # (the length stays)
    assert s.groove().values == [0, F(1, 4), 0, F(1, 4)]
    s.set_groove([0, 9.375, 0, 9.375, 3.125, 9.375, 0, 9.375])  # (percents: 6/64 and 2/64)
    with pytest.raises(ValueError, match="not a pure swing"):
        s.set_groove_swing(10)
    s.save_groove_preset("My late two")
    p = GR.by_name()["user_my_late_two"]
    assert p.user and q64(p.values) == [0, 6, 0, 6, 2, 6, 0, 6] and s.groove().name == "user_my_late_two"
    assert any(x.name == "user_my_late_two" and fits for x, fits, _ in s.groove_presets())
    s.set_groove_straight()
    s.set_groove_preset("My late two")  # (by its name, as the user called it)
    assert q64(s.groove().values) == [0, 6, 0, 6, 2, 6, 0, 6]
    with pytest.raises(ValueError, match="shipped"):
        s.save_groove_preset("Samba")
    with pytest.raises(ValueError, match="cannot be deleted"):
        s.delete_groove_preset("samba")
    assert s.delete_groove_preset("user_my_late_two") == "My late two"
    assert "user_my_late_two" not in GR.by_name() and s.groove().name == "" and s.groove().values[4] == F(2, 64)


def test_track_feel_push_and_per_track_grooves(virtual, cfgdir):
    """Per track: a push / lay back added to whatever it plays (either mode). Per-track grooves: a pool of grooves,
    each track playing one of them (on its grid, e.g. two bars) or none. What the tools read stays without them; on
    the device they are in the offsets."""
    from ostinato.model import TrackFeel

    s = Session(virtual)
    for t in (1, 2, 3):
        s.set_length(t, steps=32)
    s.write(4, seq(*[ev(i, 36) for i in range(0, 32, 4)], steps=32, kind="drums"), "kicks")
    s.write(1, seq(ev(4, 45), ev(12, 50), steps=32), "bass")  # (beats 2 and 4 of bar 1)
    raw = lambda t: {e.start: e.offset for e in virtual.dev.seq(t).events}
    s.set_groove([0, 9.375])  # (the one groove: 16th swing; on beats it is 0)
    assert raw(1) == {F(1): 0, F(3): 0}
    f = s.set_track_feel(1, offset=-6)  # (pushed: 6/64 of a sixteenth early)
    assert f == TrackFeel(-6) and raw(1) == {F(1): F(-6, 256), F(3): F(-6, 256)}
    assert s.read(1).events[0].offset == 0  # (read: without it)
    s.set_groove_use(tracks={1: False})  # (one by one, from "all": the others keep it)
    assert s.groove_use().tracks == [2, 3, 4] and raw(1) == {F(1): F(-6, 256), F(3): F(-6, 256)}
    s.set_groove_use(tracks={1: True})
    # per-track grooves: the first switch puts the one groove into the pool, for the tracks that played it
    assert s.set_groove_mode("per_track") == "pool"
    pool = s.groove_pool()
    assert [(p.id, p.title, p.groove.values) for p in pool] == [(1, "Groove", [0, F(6, 64)])]
    assert s.groove_assign() == {1: 1, 2: 1, 3: 1, 4: 1}
    clave = s.pool_add()  # (a straight one, 2 steps)
    assert clave.title == "Groove 2" and clave.groove.values == [0, 0]
    own = [0] * 32
    own[12] = 8 * 100 / 64  # (late on beat 4 of the two-side only)
    s.set_groove(own, pool=clave.id)
    s.assign_groove(1, clave.id)
    assert raw(1) == {F(1): F(-6, 256), F(3): F(2, 256)}  # (beat 4: +8 its groove, -6 pushed)
    assert raw(4)[F(0)] == 0  # (the others: the first groove)
    with pytest.raises(ValueError, match="divide 32"):
        s.set_groove([0, 1, 2], pool=clave.id)
    samba = s.pool_add("samba_low")  # (a copy of a measured preset, to change it: its short name)
    assert samba.title == "Samba: low band" and samba.groove.name == "samba_low"
    assert s.find_pool("samba: LOW band").id == samba.id  # (by its title too)
    assert "samba_mid" in s.measured_for(3) and "jazz_swing_medium" not in s.measured_for(3)  # (1/16 steps: not 1/8)
    assert s.assign_groove(3, preset="samba_mid") == "Samba: mid band (pandeiro, cavaquinho)"  # (as it is)
    assert s.groove_assign()[3] == "samba_mid" and s.groove_pool()[-1].id == samba.id  # (not into the pool)
    with pytest.raises(ValueError, match="does not go onto"):
        s.assign_groove(3, preset="jazz_swing_medium")
    s2 = Session(virtual)  # (kept)
    assert s2.groove_mode() == "pool" and s2.track_feels()[1].offset == -6
    assert [p.title for p in s2.groove_pool()] == ["Groove", "Groove 2", "Samba: low band"]
    assert s2.groove_assign()[1] == clave.id and s2.groove_assign()[3] == "samba_mid"
    s.assign_groove(1, None)  # (straight, still pushed)
    assert raw(1) == {F(1): F(-6, 256), F(3): F(-6, 256)}
    s.assign_groove(1, clave.id)
    s.pool_remove(clave.id)  # (its tracks: straight)
    assert 1 not in s.groove_assign() and raw(1) == {F(1): F(-6, 256), F(3): F(-6, 256)}
    assert s.set_groove_mode("one") == "one"  # (each mode keeps its own setup)
    assert s.groove().values == [0, F(6, 64)] and s.groove_tracks() == [1, 2, 3, 4]
    s.set_groove_bypass(True)
    s.reset_grooves()  # (everything away: the one groove, the pool, the feels, the bypass)
    assert s.groove() is None and s.track_feels() == {} and not s.groove_bypassed() and s.groove_pool() == []
    assert raw(1) == {F(1): 0, F(3): 0} and Session(virtual).track_feels() == {}
    with pytest.raises(ValueError):
        s.set_track_feel(1, offset=40)


def test_own_grooves_kept_before_the_pool_become_pool_grooves(virtual, cfgdir):
    """grooves.json from before the pool (and before the grooves were the sequence's: per kind of device): a track's
    own groove that is a measured preset is played as it is, any other becomes a groove of the pool; by its track
    where it was on; per-track grooves mode. Taken into Ostinato's sequence the first time."""
    import json

    own = {"values": [0, 0, -7, -7], "step": "1/4", "res": 64, "name": "samba_low"}
    old = {"groove": {"values": [0, 6], "step": "1/4", "res": 64}, "use": {"all": True, "tracks": []},
           "feels": {"1": {"offset": -6, "groove": own, "plays": True},
                     "2": {"offset": 0, "groove": {**own, "values": [0, 3, -2, 1], "name": ""}, "plays": False},
                     "3": {"offset": 0, "groove": {**own, "name": ""}}},  # (samba_low, unnamed)
           "rendered": {"1": None}}
    (cfgdir / "grooves.json").write_text(json.dumps({"fm1_sloop": {}, virtual.name: old}), encoding="utf-8")
    (cfgdir / "signatures.json").write_text(json.dumps({virtual.name: {"1": "6/8", "2": "auto"}}), encoding="utf-8")
    s2 = Session(virtual)
    assert s2.signature_setting(1) == "6/8" and s2.signature_setting(2) == "auto"
    assert json.loads(project_file().read_text())["tracks"][0]["sequences"][0]["signature"] == "6/8"
    assert s2.groove_mode() == "pool"
    assert [p.title for p in s2.groove_pool()] == ["Track 2"]
    assert s2.groove_assign() == {1: "samba_low", 3: "samba_low"}  # (by its steps too: saved before it had a name)
    assert s2.track_feels()[1].offset == -6 and 2 not in s2.track_feels()


def test_samba_band_presets():
    """Naveda et al.'s offsets per band, exactly (beats; a sixteenth is a quarter of a beat); their mean is the
    Samba preset; on an FM-1 (1/64 of a step) they round to the figures GROOVES.md gives."""
    from ostinato.music import grooves as GR

    bands = {"samba_low": ("-0.026", "-0.028"), "samba_mid": ("-0.031", "-0.018"), "samba_high": ("-0.032", "-0.027")}
    for name, (third, fourth) in bands.items():
        assert GR.BY_NAME[name].values == (0, 0, F(third) * 4, F(fourth) * 4)
    mean = [sum(GR.BY_NAME[n].values[i] for n in bands) / 3 for i in range(4)]
    assert mean == list(GR.BY_NAME["samba"].values)
    assert [q64(GR.BY_NAME[n].values) for n in ("samba", *bands)] == [
        [0, 0, -8, -6], [0, 0, -7, -7], [0, 0, -8, -5], [0, 0, -8, -7]]


def test_son_salsa_presets_per_instrument(virtual, cfgdir):
    """The son/salsa presets are Poole's HCD figures exactly (ms vs the bell at 200 BPM: a sixteenth is 75 ms), each
    a track's groove (per-track grooves) over the two-bar clave cycle; the bell, with no groove, stays straight."""
    from ostinato.music import grooves as GR

    ms = {"son_salsa_bass": {5: -6, 13: -19, 21: -16, 23: 5, 29: -9},
          "son_salsa_piano": {1: -35, 5: -20, 9: -22, 13: -10, 15: 15, 21: -6, 23: 23, 29: -22, 31: 4}}
    for name, at in ms.items():
        p = GR.BY_NAME[name]
        assert len(p.values) == 32 and p.step == F(1, 4)
        assert {i + 1: v for i, v in enumerate(p.values) if v} == {s: F(x, 75) for s, x in at.items()}
    s = Session(virtual)
    for t in (1, 2, 3):
        s.set_length(t, steps=32)
    s.write(4, seq(*[ev(i, 56) for i in range(0, 32, 2)], steps=32, kind="drums"), "bell")
    s.write(1, seq(ev(4, 45), ev(12, 50), steps=32), "bass")
    s.write(2, seq(ev(0, 57, 60, 64), ev(14, 57, 60, 64), steps=32), "piano")
    s.set_groove_mode("per_track")
    s.assign_groove(1, preset="son_salsa_bass")  # (measured: played as it is)
    s.assign_groove(2, preset="Son/salsa piano (2:3 clave, HCD band)")  # (by its label too)
    raw = lambda t: {e.start: e.offset for e in virtual.dev.seq(t).events}
    assert raw(1) == {F(1): F(-6, 300), F(3): F(-19, 300)}  # (beat 2, the ponche on beat 4: -6, -19 ms, exactly)
    assert raw(2) == {F(0): F(-35, 300), F(7, 2): F(15, 300)}  # (beat 1 early, the "and" of 4 late)
    assert set(raw(4).values()) == {0}  # (the bell straight)


def test_grooves_off_and_on_again(virtual, cfgdir):
    """Bypass: every track straight for now, the groove and the tracks' feels kept (also edits made meanwhile); off
    again: as they were. Kept over a restart too."""
    s = Session(virtual)
    for t in (1, 2, 3):
        s.set_length(t, steps=32)
    s.write(4, seq(*[ev(i, 36) for i in range(0, 32, 4)], steps=32, kind="drums"), "kicks")
    s.write(1, seq(ev(2, 45), ev(12, 50), steps=32), "bass")
    raw = lambda t: {e.start: e.offset for e in virtual.dev.seq(t).events}
    s.set_groove([0, 9.375])
    s.set_track_feel(1, offset=-6)
    swung = raw(1)
    assert swung[F(1, 2)] != 0
    assert s.set_groove_bypass(True) and s.groove_tracks() == []
    assert set(raw(1).values()) == {0} and set(raw(4).values()) == {0}
    s.set_track_feel(1, offset=-10)  # (edited while off: kept, not heard)
    assert set(raw(1).values()) == {0} and s.track_feels()[1].offset == -10
    assert Session(virtual).groove_bypassed()
    assert not s.set_groove_bypass(False)
    assert raw(1)[F(3)] == F(-10, 256) and s.groove().values == [0, F(6, 64)]


def test_step_timing_for_the_groove_view(virtual, cfgdir):
    """Per step: no note (None), or how far the note is played from the grid in % of a step: the shared groove, a
    track's own and its push, the notes' own nudges; with the grooves off, only the nudges."""
    s = Session(virtual)
    for t in (1, 2, 3):
        s.set_length(t, steps=16)
    s.write(1, seq(ev(0, 45), ev(1, 45), ev(2, 47, offset=F(1, 64))), "bass")  # (step 3: its own nudge, +6.25%)
    s.write(4, seq(ev(1, 36), kind="drums"), "kick")
    s.set_groove([0, 9.375])  # (every second step late)
    s.set_track_feel(4, offset=-6)  # (the drums pushed: 6/64 of a sixteenth)
    t = s.step_timing()
    assert t[1][:4] == [0.0, 9.4, 6.2, None] and t[1][4:] == [None] * 12
    assert t[4][1] == round((6 - 6) / 64 * 100, 1) and t[4][0] is None  # (late by the groove, pushed back by the feel)
    assert t[2] == [None] * 16
    s.set_groove_bypass(True)
    assert s.step_timing()[1][:3] == [0.0, 0.0, 6.2]


def test_grooves_and_signatures_are_the_sequences_whatever_the_device(virtual, sloop):
    """Grooves and time signatures belong to Ostinato's sequence: another device (here the FM-1, a session of its
    own as after a restart) finds them as they were."""
    s, (b, sim) = Session(virtual), sloop
    for t in (1, 2, 3):
        s.write(t, seq(*[ev(i, 60) for i in range(16)]), "sixteenths")
    s.set_groove_preset("samba")
    s.set_track_feel(2, -6)
    s.set_signature(3, "6/8")
    f = Session(b)
    assert f.groove().name == "samba" and f.track_feels()[2].offset == -6 and f.signature_setting(3) == "6/8"


def test_exact_grooves_are_rounded_only_on_the_fm1(sloop):
    """Ostinato keeps a groove exactly; the FM-1 gets it rounded to its nudges (1/64 of a step). Read back, the
    rounded steps are Ostinato's exact ones (the link stays on, the notes get no stray offsets); a nudge changed on
    the device is the device's edit (its own timing, the groove taken off)."""
    b, sim = sloop
    s = Session(b)
    s.write(1, seq(*[ev(i, 60) for i in range(16)]), "sixteenths")
    s.set_groove_mode("per_track")
    s.assign_groove(1, preset="samba_low")  # (-0.026 / -0.028 beats: -13/125, -14/125 of a sixteenth)
    with b.dev.state.lock:
        micro = list(b.dev.state.tracks[0].micro[:4])
    assert micro == [0, 0, -7, -7]  # (rounded, on the device)
    assert s.attach() == "on" and all(e.offset == 0 for e in s.read(1).events)
    s._take_track(1)  # (as after an edit made on the device: read back)
    assert all(e.offset == 0 for e in s.read(1).events)
    nudged = [0, 0, -7, 5] + micro[4:] + [0] * (len(b.dev.state.tracks[0].micro) - len(micro) - 4)
    b.dev.write_micro(0, nudged[:len(b.dev.state.tracks[0].micro)])
    s._take_track(1)
    assert s.read(1).events[3].offset == F(5, 64) / 4 + F(14, 125) / 4  # (the device's nudge, the exact groove off)


def test_the_virtual_devices_old_patterns_without_its_grooves(cfgdir):
    """Before it was a player, the virtual device kept its patterns (virtual_gm/project.json) with the groove written
    into the notes' offsets (grooves.json's "rendered"): Ostinato's sequence takes them without it."""
    from ostinato.project import Project

    (cfgdir / "virtual_gm").mkdir()
    seq_d = {"kind": "melodic", "length": "1", "grid": {"step": "1/4", "steps": 4, "name": "1/16"},
             "events": [{"start": str(F(i, 4)), "length": "1/4", "notes": [{"pitch": 60, "velocity": None,
                                                                            "level": "normal", "ratchet": 1}],
                         "offset": ["0", "0", "-7/256", "-7/256"][i]} for i in range(4)]}
    tracks = [{"program": 0, "level": 112, "pan": 0, "muted": False, "seq": seq_d} for _ in range(4)]
    (cfgdir / "virtual_gm" / "project.json").write_text(json.dumps({"virtual_gm": 1, "tempo": 100, "tracks": tracks}))
    g = {"values": [0, 0, -7, -7], "step": "1/4", "res": 64}
    (cfgdir / "grooves.json").write_text(json.dumps({"virtual_gm": {"rendered": {"1": g, "2": None}}}))
    p = Project.from_virtual_device()
    assert [e.offset for e in p.track(1).seq.events] == [0, 0, 0, 0]  # (the groove taken off)
    assert [e.offset for e in p.track(2).seq.events] == [0, 0, F(-7, 256), F(-7, 256)]  # (none written: its own)


def test_the_mix_is_in_db(virtual, sloop):
    """A track's level is Ostinato's in dB (older files: 0..127 in half dB, 0 dB at 112); each device's scale is
    converted when it is written there."""
    from ostinato.project import Project

    from ostinato.project import empty_seq
    from ostinato.states import seq_to_dict

    def t(n, **kw):  # (a sequence as kept before tracks had sequences of their own)
        return {"track": n, "kind": "melodic", "seq": seq_to_dict(empty_seq(False)), **kw}

    old = Project.from_dict({"tempo": 120, "tracks": [t(1, level_db=0.0), t(2, level=104), t(3, level=0)]})
    assert old.track(2).level_db == -4.0 and old.track(3).level_db is None and old.track(1).level_db == 0.0
    s, (b, sim) = Session(virtual), sloop
    s.set_track_level(2, "-6dB")
    assert s.project.track(2).level_db == -6.0 and s.track_level(2).text == "-6.0dB"
    f = Session(b, previous=s)
    f.send_to_device()
    assert f.track_level(2).text == "-6.0dB"  # (on the FM-1's own scale)


def test_transfer_report_and_tool(virtual, sloop):
    """What transfer would do: on the virtual device everything fits and the timing is exact; a sequence longer than
    the FM-1 takes waits there (said per track), and its timing is rounded to the FM-1's nudges."""
    import asyncio

    from mcp.server.mcpserver import MCPServer
    from ostinato import tools as T

    s, (b, sim) = Session(virtual), sloop
    s.write(1, seq(*[ev(i, 60) for i in range(16)]), "sixteenths")
    s.set_groove_mode("per_track")
    s.assign_groove(1, preset="samba_low")
    r = s.transfer_report()
    assert r["link"] == "on" and not r["device"]["feedback"] and not r["can_take"] and r["can_send"]
    assert r["tracks"][0]["timing"] is None and r["tracks"][0]["limits"]["offset_unit"] is None  # (exact)
    s.write(2, seq(*[ev(i, 60) for i in range(0, 128, 4)], steps=128), "long")
    f = Session(b, previous=s)
    r = f.transfer_report()
    assert r["link"] == "waits" and "128 steps" in r["tracks"][1]["fits"] and not r["can_send"]
    assert 0 < r["tracks"][0]["timing"] < 100 / 128  # (samba low on 1/64 nudges: at most half a nudge off)
    mcp = MCPServer("t")
    assert "ostinato_transfer" in T.register(mcp, f)
    out = asyncio.run(mcp.call_tool("ostinato_transfer", {})).content[0].text
    assert "Link: waits" in out and "track 2 (melodic): 128 x 1/16; 128 steps, it takes 64 at most" in out
    out = asyncio.run(mcp.call_tool("ostinato_transfer", {"action": "send"})).content[0].text
    assert out.startswith("Not done:") and "does not fit" in out
