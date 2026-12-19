"""The virtual device with an external sound (notes only, channels, drum map) and an external clock."""
import threading
import time

import pytest

from conftest import LEGACY, four_tracks, wait_for
from ostinato import states as ST
from ostinato.backends.virtual_gm import player as PL
from ostinato.backends.virtual_gm.backend import DeviceSetup, VirtualBackend, player_config
from ostinato.session import Session
from test_virtual import FakeOut, ev, seq


class FakeIn:
    def __init__(self, name, receive):
        self.name, self.receive, self.closed = name, receive, False

    def close(self):
        self.closed = True


@pytest.fixture
def ext(tmp_path):
    """A started player with fake ports: -> (player, outputs, inputs, events)."""
    outs, ins, events = [], [], []

    def opener(name):
        outs.append(FakeOut())
        outs[-1].name = name
        return outs[-1]

    def in_opener(name, receive):
        ins.append(FakeIn(name, receive))
        return ins[-1]
    p = PL.Player(tmp_path / "project.json", "auto", events.append,
                  names=lambda: ["loopMIDI Port 4", "Microsoft GS Wavetable Synth 0"], opener=opener,
                  in_names=lambda: ["loopMIDI Port 3", "Akai Network - MIDI 0"], in_opener=in_opener)
    p.handle("tracks", {"kinds": LEGACY})
    p.start()
    yield p, outs, ins, events
    p.close()


def pattern(p, t, s):
    return p.handle("pattern", {"track": t, "seq": ST.seq_to_dict(s)})


def notes(out):
    return [m for m in out.sent if m[0] & 0xF0 == 0x90]


# ---------------------------------------------------------------------- the sound

def test_external_sound_is_notes_on_its_channels(ext):
    p, outs, _, _ = ext
    p.handle("config", {"output": "loopmidi", "sound": "external", "drum_channel": 0,
                        "drum_map": {"36": 48, "42": -1}, "mix_cc": True})
    pattern(p, 0, seq(*[ev(i, 60) for i in range(16)]))
    pattern(p, 3, seq(ev(0, 36, 42, 38), ev(8, 36), kind="drums"))
    p.handle("tempo", {"tempo": 240})
    assert p.handle("play", {})["output"] == "loopMIDI Port"
    o = outs[0]
    assert wait_for(lambda: len(notes(o)) >= 6)
    p.handle("track", {"track": 0, "program": 30})
    assert not [m for m in o.sent if m[0] & 0xF0 == 0xC0]  # (no program changes)
    assert [0xB1, 7, 100] in o.sent and [0xB0, 7, 100] in o.sent  # (the mix on the track's channel)
    chans = {m[0] & 15 for m in notes(o)}
    assert chans == {1, 0}  # (the drums on channel 1, the melodic tracks on the others: 2, 3 ...)
    drums = [m[1] for m in notes(o) if m[0] & 15 == 0]
    assert 48 in drums and 38 in drums and 36 not in drums and 42 not in drums  # (mapped; -1: not played)
    p.handle("stop", {})
    assert sorted(m[1] for m in notes(o)) == sorted(m[1] for m in o.sent if m[0] & 0xF0 == 0x80)


def test_external_sound_without_mix_and_auto(ext):
    p, outs, _, _ = ext
    p.handle("config", {"sound": "external"})
    assert p.handle("play", {})["output"] is None and not outs  # (auto is General MIDI's: never a synth by itself)
    p.handle("stop", {})
    p.handle("config", {"output": "loopMIDI Port"})  # (mix_cc: off by default)
    p.handle("play", {})
    p.handle("track", {"track": 1, "level": 50})
    assert not [m for m in outs[0].sent if m[0] & 0xF0 == 0xB0 and m[1] in (7, 10)]


def test_back_to_general_midi(ext):
    p, outs, _, _ = ext
    p.handle("config", {"output": "loopMIDI", "sound": "external", "drum_channel": 0})
    p.handle("play", {})
    p.handle("config", {"sound": "general midi"})  # (the same port, General MIDI again: channels and programs)
    o = outs[-1]
    assert len(outs) == 2 and outs[0].closed and [0xC9, 0] in o.sent and [0xC0, 0] in o.sent


@pytest.mark.parametrize("bad", [{"sound": "fm"}, {"clock": "midi"}, {"drum_channel": "a"}, {"outputs": "x"}, {"what": 1},
                                 {"drum_map": {"x": 1}}, {"latency_ms": "a"}])
def test_config_refused(bad):
    p = PL.Player(None, "none", names=lambda: [])
    with pytest.raises(ValueError):
        p.handle("config", bad)
    assert p.cfg == PL.default_config("none")


# ---------------------------------------------------------------------- the clock

def test_clock_follows_without_a_thread():
    """Clocks with times of the test: where the beat is, the tempo, start, stop, song position."""
    t = [100.0]
    p = PL.Player(None, "none", names=lambda: [], clock=lambda: t[0], in_names=lambda: ["loopMIDI Port 3"],
                  in_opener=FakeIn)
    st = p.handle("config", {"clock": "external", "clock_input": "loopMIDI Port"})
    assert st["clock"]["input"] == "loopMIDI Port" and st["clock"]["error"] is None
    with pytest.raises(ValueError, match="start the playback there"):
        p.handle("play", {})
    with pytest.raises(ValueError, match="external clock"):
        p.handle("tempo", {"tempo": 100})
    period = 60 / 150 / PL.PPQN  # 150 BPM

    def ticks(n):
        for _ in range(n):
            p.on_clock([0xF8], t[0])
            t[0] += period
    ticks(30)  # (clock before the start: the tempo, nothing played)
    assert not p.playing and p.clock_tempo() == 150
    p.on_clock([0xFA], t[0])
    assert p.playing and p._beat(t[0]) == 0
    ticks(24 * 2)
    t[0] -= period  # (at the last clock)
    assert p._beat(t[0]) == pytest.approx(2 - 1 / 24, abs=1e-5)
    assert p._beat(t[0] + period / 2) == pytest.approx(2 - 1 / 48, abs=1e-5)
    assert p._beat(t[0] + 5 * period) == pytest.approx(2)  # (never past the next clock)
    p.cfg["latency_ms"] = 100  # (100 ms at 150 BPM: a quarter of a beat ahead)
    assert p._beat(t[0]) == pytest.approx(2 - 1 / 24 + 0.25, abs=1e-5)
    p.cfg["latency_ms"] = 0
    p.on_clock([0xFC], t[0])
    assert not p.playing
    p.on_clock([0xF2, 32 & 127, 32 >> 7], t[0])  # song position: 32 16ths = beat 8
    p.on_clock([0xFB], t[0])
    t[0] += period
    p.on_clock([0xF8], t[0])
    assert p.playing and p._beat(t[0]) == pytest.approx(8, abs=1e-5)
    p.handle("config", {"clock": "internal"})
    assert not p.playing and p.handle("play", {})["playing"]  # (its own clock again)
    p.close()


def test_clock_plays_in_time(ext):
    """A clock at 125 BPM on its own thread: the notes come at its beats (and stop with it)."""
    p, outs, ins, events = ext
    p.handle("config", {"output": "loopMIDI", "sound": "external", "clock": "external", "clock_input": "loopmidi"})
    assert ins[0].name == "loopMIDI Port 3"
    pattern(p, 0, seq(*[ev(i, 60 + i) for i in range(0, 16, 2)]))  # (8ths)
    period = 60 / 125 / PL.PPQN
    got, sent = [], []
    orig = FakeOut.send

    def stamped(self, m):
        orig(self, m)
        if m[0] & 0xF0 == 0x90:
            got.append(time.perf_counter())
    FakeOut.send = stamped
    try:
        def run():
            ins[0].receive([0xFA])
            t0 = time.perf_counter()
            for k in range(24 * 4):
                while (left := t0 + k * period - time.perf_counter()) > 0:
                    time.sleep(left / 2 if left > 0.002 else 0)  # (a busy wait would keep Python's lock)
                sent.append(time.perf_counter())
                ins[0].receive([0xF8])
            time.sleep(0.05)
            ins[0].receive([0xFC])
        th = threading.Thread(target=run)
        th.start()
        th.join()
    finally:
        FakeOut.send = orig
    assert wait_for(lambda: not p.playing)
    assert [e["playing"] for e in events if e["event"] == "transport"] == [True, False]
    assert len(got) == 8  # (4 beats of 8ths)
    want = [sent[k * 12] for k in range(8)]  # (an 8th: 12 clocks)
    late = [(g - w) * 1000 for g, w in zip(got, want)]
    assert max(abs(x) for x in late) < 8, late


def test_clock_lost(ext, monkeypatch):
    p, outs, ins, events = ext
    monkeypatch.setattr(PL, "CLOCK_LOST_S", 0.2)
    p.handle("config", {"output": "loopMIDI", "sound": "external", "clock": "external", "clock_input": "loopMIDI"})
    pattern(p, 0, seq(ev(0, 60, n=16)))
    ins[0].receive([0xFA])
    for _ in range(3):
        ins[0].receive([0xF8])
        time.sleep(0.02)
    assert wait_for(lambda: notes(outs[0]))
    assert wait_for(lambda: not p.playing)  # (the clock stopped coming: stopped, the note ended)
    assert "lost" in events[-1]["text"] and [0x80, 60, 0] in outs[0].sent


def test_clock_input_missing():
    p = PL.Player(None, "none", names=lambda: [], in_names=lambda: [], in_opener=FakeIn)
    st = p.handle("config", {"clock": "external", "clock_input": "loopMIDI"})
    assert "no MIDI input 'loopMIDI'" in st["clock"]["error"]
    assert "no clock input" in p.handle("config", {"clock_input": ""})["clock"]["error"]


# ---------------------------------------------------------------------- the settings and the backend

def test_settings_to_the_player(cfgdir):
    c = DeviceSetup.load_config().values
    assert player_config(c) == PL.default_config() and "drum_keys" not in c  # (drum maps: drumkit.py's, for all)
    conf = DeviceSetup.save({**c, "sound": "external", "output": "auto", "clock": "external", "drum_channel": 17})
    v = conf.values
    assert v["drum_channel"] == 10 and any("needs its MIDI port" in n for n in conf.notes)
    assert any("needs its MIDI input" in n for n in conf.notes)
    assert player_config(v)["drum_map"] == {}  # (the session sends the drum tracks' keys)


def test_older_drum_map_is_taken_over(cfgdir):
    import json

    (cfgdir / "virtual_gm").mkdir()
    path = cfgdir / "virtual_gm" / "device.json"
    path.write_text(json.dumps({"output": "none", "drum_map": {"KICK": 24, "SNARE": 38, "HAT": -1, "RIM": 24}}))
    c = DeviceSetup.load_config()
    assert not c.notes
    d = json.loads(path.read_text())
    assert "drum_map" not in d and "drum_keys" not in d  # (on to the drums settings, as My map)
    from ostinato import drumkit as DK

    assert DK.settings()["drum_keys"] == {"24": "KICK", "38": "SNARE"}


def test_backend_with_external_sound(cfgdir):
    (cfgdir / "virtual_gm").mkdir()
    (cfgdir / "virtual_gm" / "device.json").write_text('{"output": "none", "sound": "external"}')
    four_tracks()
    b = VirtualBackend()
    b.start()
    try:
        s = Session(b)
        assert s.instrument(2) == "external, channel 2" and s.instrument(4) == "DRUMS external, channel 10"
        assert b.sounds.fixed(1) and b.connection.status()["firmware"] == "External sound"
        with pytest.raises(ValueError, match="chosen on the instrument"):
            s.set_sound(1, "vibraphone")
        assert "External sound" in b.connection.overview() and "level and pan on the instrument" in             b.connection.overview()
        assert s.track_level(1).inactive and s.track_pan(1).inactive  # (mix cc off: not sent)
        with pytest.raises(ValueError, match="mix cc is off"):
            s.set_track_level(1, "-6dB")
        assert s.set_track_muted(1, True) is True  # (muting holds back the notes: still works)
        DeviceSetup.save({**DeviceSetup.load_config().values, "mix_cc": True})
        b.setup_changed(DeviceSetup)
        assert s.track_level(1).inactive is None and s.set_track_level(1, "-6dB")[1].text == "-6.0dB"
        DeviceSetup.save({**DeviceSetup.load_config().values, "sound": "general midi"})
        b.setup_changed(DeviceSetup)  # (saved on the page: used at once)
        assert s.instrument(1) == "Acoustic Grand Piano"
    finally:
        b.stop()


def test_a_note_to_listen_to(ext, monkeypatch):
    """A key or pad of the drum map, clicked: its note on the channel, ended after a moment, the output given back."""
    p, outs, _, _ = ext
    monkeypatch.setattr(PL, "AUDITION_S", 0.05)
    monkeypatch.setattr(PL, "IDLE_CLOSE_S", 0.2)
    p.handle("config", {"output": "loopMIDI", "sound": "external"})
    assert p.handle("note", {"note": 37, "channel": 9})["output"] == "loopMIDI Port"
    o = outs[0]
    assert [0x99, 37, 100] in o.sent
    assert wait_for(lambda: [0x89, 37, 0] in o.sent) and wait_for(lambda: o.closed)  # (not playing: given back)
    p.handle("config", {"output": "none"})
    with pytest.raises(ValueError, match="no MIDI output"):
        p.handle("note", {"note": 36})
