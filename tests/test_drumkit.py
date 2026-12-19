"""Drum layouts and maps (drumkit.py, drummaps.py): the presets, a layout's rows, a map between the patterns' voices and
the keys a device gets, on every device; My map and its tool; the virtual device's drum keys of before."""
import json
from fractions import Fraction as F

import pytest

from conftest import four_tracks
from ostinato import drumkit as DK
from ostinato import drummaps as DM
from ostinato.backends.virtual_gm.backend import VirtualBackend
from ostinato.model import Event, Grid, Note, Sequence
from ostinato.session import Session


def drums(*hits, steps=16):
    """Sixteenths: (step, notes...)."""
    q = F(1, 4)
    return Sequence("drums", q * steps, [Event(q * k, q, [Note(p) for p in ps]) for k, *ps in hits],
                    Grid(q, steps, "1/16"))


@pytest.fixture
def dev(cfgdir):
    (cfgdir / "virtual_gm").mkdir(exist_ok=True)
    (cfgdir / "virtual_gm" / "device.json").write_text('{"output": "none"}')
    four_tracks()
    b = VirtualBackend()
    b.start()
    yield b, Session(b)
    b.stop()


# ---------------------------------------------------------------------- the presets
def test_map_presets(cfgdir):
    mpc = DM.presets()["MPC classic (bank A)"]
    assert mpc["keys"][37] == "RIM" and mpc["keys"][82] == "SHAKER" and mpc["labels"][36] == "A02" and len(mpc["keys"]) == 16
    chrom = DM.presets()["MPC chromatic C1 (bank A)"]
    assert chrom["keys"][36] == "RIM" and chrom["keys"][37] == "KICK" and chrom["labels"][51] == "A16"
    notes = []  # (a voice twice, an unknown one, a note out of range: left out)
    assert DM.check({"40": "KICK", "36": "KICK", "37": "BELL", "300": "RIM", "38": ""}, notes) == {36: "KICK"}
    assert len(notes) == 3
    shipped = json.loads(DM.SHIPPED.read_text(encoding="utf-8"))
    assert [p["name"] for p in shipped["presets"]] == list(DM.presets())


def test_map_presets_of_the_user(cfgdir):
    """The user's file adds presets and replaces those of the same name; the virtual device's file of before too."""
    (cfgdir / "virtual_gm").mkdir(exist_ok=True)
    DM.old_user_path().write_text(json.dumps({"presets": [
        {"name": "old sampler", "keys": [{"note": 50, "voice": "SNARE"}]}]}), encoding="utf-8")
    DM.user_path().write_text(json.dumps({"presets": [
        {"name": "my sampler", "cols": 2, "keys": [{"note": 48, "label": "P1", "voice": "KICK"},
                                                   {"note": 49, "label": "P2"}]},
        {"name": "general midi", "keys": [{"note": 36, "voice": "KICK"}]},
        {"name": "broken", "keys": [{"note": 36, "voice": "BELL"}]}]}), encoding="utf-8")
    ps, problems = DM.load()
    assert ps["my sampler"] == {"keys": {48: "KICK"}, "labels": {48: "P1", 49: "P2"}, "pads": [48, 49], "cols": 2}
    assert ps["General MIDI"]["keys"] == {36: "KICK"} and "broken" not in ps and "BELL" in problems[0]
    assert "old sampler" in ps and "MPC classic (bank A)" in ps
    assert "my sampler" in DK.map_names() and DK.map_names()[-1] == DK.MINE
    assert any("BELL" in n for n in DK.DrumSetup.describe()["notes"])


def test_layouts(cfgdir):
    ls = DK.layouts()
    assert list(ls)[:3] == ["909 kit", "808 kit", "Latin"] and DK.ALL in ls
    assert [sh for sh, _ in ls["909 kit"]] == ["BD", "RS", "SD", "CP", "LT", "MT", "HT", "CH", "OH", "CY", "RD", "SP"]
    assert ls["909 kit"][0][1] == 36 and len(ls["808 kit"]) == 16 and len(ls[DK.ALL]) == 47
    assert DK.short_name("OPEN HAT") == "OHAT" and DK.short_name("LOW FLOOR TOM") == "LFTOM"
    DK.user_layouts_path().write_text(json.dumps({"layouts": [
        {"name": "mine", "rows": [{"voice": "kick"}, {"voice": "hi-hat", "short": "HH"}]},
        {"name": "909 KIT", "rows": [{"voice": "KICK"}]},
        {"name": "twice", "rows": [{"voice": "KICK"}, {"voice": "kick"}]}]}), encoding="utf-8")
    assert "mine" not in DK.layouts()  # (loaded once: read again when told, as the settings page does)
    DK.reload()
    ls, problems = DK.load_layouts()
    assert ls["mine"] == [("KICK", 36), ("HH", 42)] and ls["909 kit"] == [("KICK", 36)]
    assert "twice" not in ls and "twice" in problems[0]


# ---------------------------------------------------------------------- a map: voices <-> keys
def test_to_and_from_the_device(cfgdir):
    beat = drums((0, 36, 42), (4, 38), (6, 81), (8, 50))
    assert DK.to_device(beat, "General MIDI") is beat  # (General MIDI: the same notes)
    chrom = "MPC chromatic C1 (bank A)"  # (RIM 36, KICK 37, ... HIGH TOM nowhere, 50 another pad)
    keys = DM.presets()[chrom]["keys"]
    out = DK.to_device(beat, chrom)
    sent = [sorted(e.pitches) for e in out.events]
    assert sent[0] == sorted([37, next(n for n, v in keys.items() if v == "HAT")])
    assert 81 not in keys and [81] in sent  # (on no key, and its own note free: sent on it)
    assert len(out.events) == 3  # (HIGH TOM: on no key, and its note 50 is a pad's: not sent)
    back = DK.from_device(out, chrom)
    assert [sorted(e.pitches) for e in back.events] == [[36, 42], [38], [81]]
    assert [sorted(e.pitches) for e in beat.events][3] == [50]  # (the pattern given is never changed)


def test_rows(cfgdir):
    rows = DK.rows("909 kit", "MPC classic (bank A)", [36, 56])
    assert [r["short"] for r in rows][:3] == ["BD", "RS", "SD"] and rows[-1]["pitch"] == 56 and not rows[-1]["in_layout"]
    kick = rows[0]
    assert kick["key"] == 36 and kick["label"] == "A02" and kick["name"] == "KICK"
    assert next(r for r in rows if r["short"] == "HT")["key"] == 50  # (on no pad, its own note free: sent there)
    chrom = DK.rows("909 kit", "MPC chromatic C1 (bank A)", [])
    assert next(r for r in chrom if r["short"] == "HT")["key"] is None  # (its note 50 is another pad's: not sent)


# ---------------------------------------------------------------------- the session: each track's
def test_a_tracks_layout_and_map(dev):
    b, s = dev
    s.write(4, drums((0, 36), (4, 38), (8, 42)), "beat")
    assert s.drum_layout(4) == "909 kit" and s.drum_map(4) == "General MIDI"
    assert [e.pitches for e in b.dev.seq(4).events] == [[36], [38], [42]]
    assert "map MPC chromatic C1 (bank A)" in s.set_drums(4, map="MPC chromatic C1 (bank A)")
    assert [e.pitches for e in b.dev.seq(4).events][0] == [37]  # (the device has the pads' keys now)
    assert [e.pitches for e in s.read(4).events] == [[36], [38], [42]]  # (Ostinato's pattern: the voices)
    s.set_drums(4, layout="Latin")
    assert s.project.track(4).drum_layout == "Latin" and s.drum_rows(4)[3]["short"] == "LB"
    s.set_drums(4, layout="default", map="default")
    assert s.project.track(4).drum_layout is None and s.drum_map(4) == "General MIDI"
    assert [e.pitches for e in b.dev.seq(4).events][0] == [36]
    with pytest.raises(ValueError, match="not a drum track"):
        s.set_drums(1, layout="Latin")
    with pytest.raises(ValueError, match="no drum layout"):
        s.set_drums(4, layout="nothing")
    d = s.project.track(4)
    d.drum_layout, d.drum_map = "Latin", "My map"
    from ostinato.project import TrackState

    again = TrackState.from_dict(d.to_dict())
    assert (again.drum_layout, again.drum_map) == ("Latin", "My map")


def test_an_edit_on_the_device_comes_back_as_voices(dev):
    b, s = dev
    s.write(4, drums((0, 36)), "beat")
    s.set_drums(4, map="MPC chromatic C1 (bank A)")
    seq = s._from_dev(4, drums((0, 37), (4, 36)))  # (Live's clip: pad keys)
    assert [e.pitches for e in seq.events] == [[36], [37]]  # (KICK, RIM)


def test_my_map_and_its_tool(dev):
    b, s = dev
    text = DK.edit_my_map("live impulse")
    assert "'Live Impulse (C3-C4)'" in text and "C4 (60) Slot 1: -" in text and "0 of 47" in text
    text = DK.edit_my_map(assign={"Slot 1": "kick", "slot 2": "snare", "C5": "tambourine", "Slot 4": "tom"})
    assert "Slot 1: KICK" in text and "C5 (72) Slot 8: TAMBOURINE" in text and "which one?" in text
    v = DK.settings()
    assert v["drum_preset"] == "Live Impulse (C3-C4)" and v["drum_keys"] == {"60": "KICK", "62": "SNARE",
                                                                             "72": "TAMBOURINE"}
    s.write(4, drums((0, 36), (4, 38)), "beat")
    s.set_drums(4, map=DK.MINE)
    assert [e.pitches for e in b.dev.seq(4).events] == [[60], [62]]
    rows = s.drum_rows(4)
    assert rows[0]["label"] == "Slot 1" and rows[0]["key"] == 60
    with pytest.raises(ValueError, match="no preset"):
        DK.edit_my_map("nothing like it")


def test_the_virtual_devices_drum_keys_become_my_map(cfgdir):
    (cfgdir / "virtual_gm").mkdir()
    (cfgdir / "virtual_gm" / "device.json").write_text(json.dumps(
        {"output": "none", "sound": "external", "drum_preset": "MPC classic (bank A)",
         "drum_keys": {"37": "KICK", "38": "SNARE"}}))
    v = DK.settings()
    assert v["drum_keys"] == {"37": "KICK", "38": "SNARE"} and v["map"] == DK.MINE  # (its external sound used them)
    assert v["drum_preset"] == "MPC classic (bank A)"

