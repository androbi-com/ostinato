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
    assert player_config(c) == PL.default_config()
    assert c["drum_preset"] == "General MIDI" and c["drum_keys"]["36"] == "KICK"
    keys = {k: v for k, v in c["drum_keys"].items() if k != "36"}  # (the kick from 36 to 24)
    conf = DeviceSetup.save({**c, "sound": "external", "output": "auto", "clock": "external",
                             "drum_channel": 17, "drum_keys": {**keys, "24": "KICK"}})
    v = conf.values
    assert v["drum_channel"] == 10 and any("needs its MIDI port" in n for n in conf.notes)
    assert any("needs its MIDI input" in n for n in conf.notes)
    assert v["drum_preset"] == "General MIDI"  # (changed, still from that preset)
    assert player_config(v)["drum_map"] == {"36": 24}  # (only what differs from General MIDI)


def test_drum_presets_and_keys(cfgdir):
    from ostinato.backends.virtual_gm import drummaps as DM

    mpc = DM.presets()["MPC classic (bank A)"]
    assert mpc["keys"][37] == "RIM" and mpc["keys"][82] == "SHAKER" and mpc["labels"][36] == "A02" and len(mpc["keys"]) == 16
    chrom = DM.presets()["MPC chromatic C1 (bank A)"]
    assert chrom["keys"][36] == "RIM" and chrom["keys"][37] == "KICK" and chrom["labels"][51] == "A16"
    # a voice on no key is not played; the patterns' General MIDI notes go to the pads
    m = DM.to_player(chrom["keys"])
    assert m["36"] == 37 and m["37"] == 36 and m["70"] == 39 and m["81"] == -1
    conf = DeviceSetup.save({**DeviceSetup.load_config().values, "drum_keys": DM.as_setting(chrom["keys"])})
    assert conf.values["drum_preset"] == "MPC chromatic C1 (bank A)"
    notes = []  # (a voice twice, an unknown one, a note out of range: left out)
    assert DM.check({"40": "KICK", "36": "KICK", "37": "BELL", "300": "RIM", "38": ""}, notes) == {36: "KICK"}
    assert len(notes) == 3
    ui = DeviceSetup.describe()["schema"]["_ui"]
    assert list(ui["presets"]["drum_keys"])[0] == "General MIDI" and "KICK" in ui["voices"]["drum_keys"]


def test_older_drum_map_is_taken_over(cfgdir):
    import json

    (cfgdir / "virtual_gm").mkdir()
    path = cfgdir / "virtual_gm" / "device.json"
    path.write_text(json.dumps({"output": "none", "drum_map": {"KICK": 24, "SNARE": 38, "HAT": -1, "RIM": 24}}))
    c = DeviceSetup.load_config()
    assert c.values["drum_keys"] == {"24": "KICK", "38": "SNARE"} and not c.notes
    assert "drum_map" not in json.loads(path.read_text())


def test_backend_with_external_sound(cfgdir):
    (cfgdir / "virtual_gm").mkdir()
    (cfgdir / "virtual_gm" / "device.json").write_text('{"output": "none", "sound": "external"}')
    four_tracks()
    b = VirtualBackend()
    b.start(None)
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


def test_impulse_slots_told_one_by_one(cfgdir):
    """Live's Impulse: its 8 slots on C3-C4 (Live's names), empty until the user says what each one is."""
    from ostinato.backends.virtual_gm import drummaps as DM
    from ostinato.backends.virtual_gm.backend import drum_map

    imp = DM.presets()["Live Impulse (C3-C4)"]
    assert imp["pads"] == [60, 62, 64, 65, 67, 69, 71, 72] and imp["labels"][60] == "Slot 1" and not imp["keys"]
    text = drum_map("live impulse")
    assert "'Live Impulse (C3-C4)'" in text and "C4 (60) Slot 1: -" in text and "0 of 47" in text
    c = DeviceSetup.load_config()
    assert c.values["drum_keys"] == {} and not c.notes  # (an empty map is kept: nothing played yet)
    text = drum_map(assign={"Slot 1": "muted conga", "slot 2": "conga", "C5": "tambourine", "Slot 4": "tom"})
    assert "Slot 1: MUTE CONGA" in text and "Slot 2: CONGA" in text and "C5 (72) Slot 8: TAMBOURINE" in text
    assert "which one?" in text and ", changed" in text  # (tom: which of them; the rest is done)
    text = drum_map(assign={"Slot 3": "muted conga"})  # (a voice on one key: it moves)
    assert "Slot 1: -" in text and "Slot 3: MUTE CONGA" in text
    v = DeviceSetup.load_config().values
    assert v["drum_preset"] == "Live Impulse (C3-C4)" and v["drum_keys"] == {"62": "CONGA", "64": "MUTE CONGA",
                                                                             "72": "TAMBOURINE"}
    assert player_config(v)["drum_map"]["62"] == 64 and player_config(v)["drum_map"]["36"] == -1
    with pytest.raises(ValueError, match="no preset"):
        drum_map("nothing like it")


def test_drum_presets_from_files(cfgdir):
    """The shipped presets file, and one of the user's: it adds presets, replaces those of the same name; what is
    wrong in it is left out and said."""
    import json

    from ostinato.backends.virtual_gm import drummaps as DM

    shipped = json.loads(DM.SHIPPED.read_text(encoding="utf-8"))
    assert [p["name"] for p in shipped["presets"]] == list(DM.presets())  # (all of them come from the file)
    (cfgdir / "virtual_gm").mkdir(exist_ok=True)
    DM.user_path().write_text(json.dumps({"presets": [
        {"name": "my sampler", "cols": 2, "keys": [{"note": 48, "label": "P1", "voice": "KICK"},
                                                   {"note": 49, "label": "P2"}]},
        {"name": "general midi", "keys": [{"note": 36, "voice": "KICK"}]},
        {"name": "broken", "keys": [{"note": 36, "voice": "BELL"}]}]}), encoding="utf-8")
    ps, problems = DM.load()
    assert ps["my sampler"] == {"keys": {48: "KICK"}, "labels": {48: "P1", 49: "P2"}, "pads": [48, 49], "cols": 2}
    assert ps["General MIDI"]["keys"] == {36: "KICK"} and "broken" not in ps and "BELL" in problems[0]
    assert "MPC classic (bank A)" in ps  # (the shipped ones stay)
    assert any("BELL" in n for n in DeviceSetup.describe()["notes"])


def test_drum_rows_follow_the_drum_map(cfgdir):
    """With a drum map, the drum track's rows are its sounds in key order, with the keys' names; a sound of the pattern
    on no key is shown as not played (the page's data and Claude's view)."""
    from ostinato.backends.virtual_gm.backend import drum_map
    from ostinato.ui_server import _seq_json

    (cfgdir / "virtual_gm").mkdir()
    (cfgdir / "virtual_gm" / "device.json").write_text('{"output": "none", "sound": "external"}')
    drum_map("live impulse", {"Slot 1": "kick", "Slot 2": "snare", "Slot 7": "hi-hat"})
    four_tracks()
    b = VirtualBackend()
    b.start(None)
    try:
        s = Session(b)
        s.write(4, seq(ev(0, 36), ev(2, 42), ev(4, 38), ev(6, 46), kind="drums"), "beat")
        d = _seq_json(s, 4)
        assert [(v["name"], v.get("label"), v["played"]) for v in d["voices"]] == [
            ("KICK", "Slot 1", True), ("SNARE", "Slot 2", True), ("HAT", "Slot 7", True), ("OPEN HAT", None, False)]
        assert d["events"][0]["notes"][0]["name"] == "KICK · Slot 1"
    finally:
        b.stop()


def test_drum_rows_eight_around_the_used_ones():
    """Fewer than 8 sounds in use: 8 rows of the lanes' order holding them; more, or too far apart: the used ones."""
    from ostinato.ui_server import drum_rows

    lanes = [{"pitch": p} for p in range(35, 82)]  # (General MIDI's drum voices, by note)
    rows = lambda used: [x["pitch"] for x in drum_rows(lanes, used, lambda p: {"pitch": p, "off": True})]
    assert rows([36, 38, 42]) == list(range(36, 44))  # (from the first used one: kick, rim, snare ... hat)
    assert rows([80, 81]) == list(range(74, 82))  # (at the end: back as far as needed)
    assert rows([]) == list(range(35, 43))
    assert rows([36, 42, 49]) == [36, 42, 49]  # (too far apart for 8 rows: only the used ones)
    used = [35, 36, 37, 38, 39, 40, 41, 42, 43]
    assert rows(used) == used  # (8 or more in use: all of them, no others)
    assert rows([36, 38, 90]) == list(range(36, 43)) + [90]  # (one on no key: last, 7 rows of the lanes before it)
