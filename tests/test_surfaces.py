"""MIDI controllers: the options as turnable params, the hub (on the virtual device), the Launch Control 3 driver and the
generic mapped one (fed bytes, their output caught)."""
import pytest

from conftest import four_tracks
from ostinato.backends.virtual_gm.backend import VirtualBackend
from ostinato.session import Session
from ostinato.surfaces import launch_control_3 as L
from ostinato.surfaces.base import parse_spec, relative, spec_of
from ostinato.surfaces.hub import Choices, Hub
from ostinato.surfaces.mapped import Mapped
from ostinato.surfaces.params import Param, describe, layout


# ---------------------------------------------------------------------- params

def test_param_steps():
    p = Param("amount", "amount", "range", lo=1, hi=4, step=1, nullable="the last amount", integer=True)
    assert p.stepped(None, 1) == 1 and p.stepped(1, -1) is None and p.stepped(4, 3) == 4
    assert p.text(None) == "the last amount" and p.from_position(0.0) is None and p.from_position(1.0) == 4
    c = Param("variance", "variance", "choice", [0.5, 1.5, 2.5], {"1.5": "± 1 note"})
    assert c.stepped(1.5, 5) == 2.5 and c.stepped(1.5, -5) == 0.5 and c.text(1.5) == "± 1 note"
    assert c.from_position(0.5) == 1.5
    f = Param("x", "x", "range", lo=0, hi=1, step=0.05)
    assert f.stepped(0.3, 1) == 0.35 and f.text(0.35) == "0.35"
    assert Param("b", "b", "bool").stepped(False, 1) is True


def test_describe_follows_the_form():
    schema = {"mode": "a", "deep": {"x": 1, "y": 0.5}, "seed": None, "names": ["p"],
              "_ui": {"choices": {"mode": ["a", "b"], "follow": ["#track"]}, "ranges": {"deep.*": [0, 10, 1]},
                      "show_if": {"deep.y": {"mode": "b"}}, "placeholders": {"seed": "empty: random"}}}
    slots = layout(schema, ("mode", "deep", "names"))
    assert slots[:3] == ["mode", "deep.x", "deep.y"] and slots[3:] == [None] * 13  # (a list: the page only)
    ps = describe(schema, slots, {"mode": "a", "deep": {"x": 1, "y": 0.5}})
    assert [p.path for p in ps[:3]] == ["mode", "deep.x", "deep.y"] and ps[3] is None
    assert ps[2].off == "only with mode b" and not ps[1].off  # (y: there all the same, out of use with mode a)
    assert not describe(schema, slots, {"mode": "b", "deep": {}})[2].off
    assert layout(schema, ("mode", "deep"), ("deep.y", None, "mode"))[:4] == ["deep.y", None, "mode", None]


def test_knobs_stay_put(rig):
    # an option's knob is the same whatever the others' values: bass line's approach stays on knob 3
    hub, s = rig
    for rhythm in ("style", "follow kick"):
        hub.choices.set_options(1, "bass_line", {"rhythm": rhythm})
        params, _, _ = hub.options(1, "bass_line")
        assert [p.path if p else None for p in params[:9]] == ["harmony", "style", "approach", "register", "rhythm",
                                                               "guide", "match", "extra_notes", "repeat"]
        assert bool(params[5].off) == (rhythm == "style")
    hub.choices.set_active(1)
    hub.choices.choose(1, "bass_line")
    hub.choices.set_options(1, "bass_line", {"rhythm": "style"})
    hub.turn_param(5, 1)  # (guide: out of use with the style's own rhythm)
    assert hub.message.startswith("guide: only with rhythm") and hub.options(1, "bass_line")[1][5] == "auto"
    hub.turn_param(12, 1)
    assert hub.message == "knob 13: nothing on it"
    names = hub.options(1, "bass_line")[0][0].choices  # (harmony: the progressions by name, then custom)
    assert names[0] == "auto" and "ii-V7-I" in names and names[-1] == "custom"


def test_messages():
    assert spec_of([0xBF, 77, 65]) == ("cc 16/77", 65) and spec_of([0x89, 36, 0]) == ("note 10/36", 0)
    assert parse_spec("CC 1 / 20") == ("cc", 1, 20) and parse_spec("") is None and parse_spec("cc 17/1") is None
    assert relative(65, "64") == 1 and relative(127, "twos") == -1 and relative(66, "sign") == -2


# ---------------------------------------------------------------------- the hub

class Manager:
    def __init__(self, session):
        self.session = session


@pytest.fixture
def rig(cfgdir):
    (cfgdir / "virtual_gm").mkdir()
    (cfgdir / "virtual_gm" / "device.json").write_text('{"output": "none"}')
    four_tracks()
    b = VirtualBackend()
    b.start()
    s = Session(b)
    hub = Hub(Manager(s), Choices(cfgdir / "choices.json"))
    yield hub, s
    s.save_pending()  # (a knob's save still to come: not into the next test's folder)
    b.stop()


def lc3(hub):
    d = L.LaunchControl3(hub, L.LaunchControl3.load_config().values)
    d.out = []
    d.send = d.out.append
    hub.controllers[d.name] = d
    d.start()
    return d


def feed(hub, d, *msgs):
    for m in msgs:
        d.receive(list(m))
    while not hub._q.empty():  # (what the hub's thread would run: e.g. the knobs' turns, gathered)
        item = hub._q.get()
        if item:
            item[0](*item[1])
    hub._show()


def test_lc3_mixer(rig):
    hub, s = rig
    d = lc3(hub)
    assert [0x9F, 0x0C, 0x7F] in d.out and [0xB6, 0x45, 0x7F] in d.out and [0xB6, 0x48, 0x7F] in d.out
    pan, level = s.track_pan(1).value, s.track_level(2).value
    feed(hub, d, [0xBF, 85, 65], [0xBF, 78, 62])  # (second row of CCs: pan of track 1; first row: level of track 2)
    assert s.track_pan(1).value == pan + 2 and s.track_level(2).value == level - 2
    feed(hub, d, [0xB0, 37, 127])
    assert s.track_muted(1)
    assert [0xB0, 37, L.ORANGE] in d.out  # (its light: muted)
    feed(hub, d, [0xB6, 0x3F, 127], [0xB0, 38, 127], [0xB0, 40, 127], [0xB6, 0x3F, 0])  # (Shift: the active track)
    assert hub.choices.active == 4 and not s.track_muted(2)  # (one at a time)
    assert any(m[:7] == L.HDR + [0x06] for m in d.out)  # (the screen named the tracks)
    d.out.clear()
    d.stop()
    assert d.out == [[0x9F, 0x0C, 0x00]]


def test_lc3_control_mode_and_actions(rig):
    hub, s = rig
    d = lc3(hub)
    feed(hub, d, [0xB6, 0x1E, 2], [0xB0, 37, 127])
    assert "no track active" in hub.message
    hub.choices.set_active(1)
    algo = hub.algorithm(1)
    params, values, _ = hub.options(1, algo)
    assert params
    feed(hub, d, [0xBF, 77, 65])  # (encoder 1: the first option)
    p, v = hub.options(1, algo)[0][0], hub.options(1, algo)[1][0]
    assert v == p.stepped(values[0], 1) and hub.choices.options(1, algo)  # (kept for the track)
    assert any(m[:9] == L.HDR + [0x06, L.ROW1[0], 1] for m in d.out)  # (encoder 1's display: its option)
    feed(hub, d, [0xB0, 37, 127])  # (Generate)
    assert s.undo_depth(1) == 1
    feed(hub, d, [0xB0, 39, 127])  # (Clear: needs Shift)
    assert "Shift" in hub.message and s.undo_depth(1) == 1
    feed(hub, d, [0xB0, 38, 127])  # (Undo)
    assert s.undo_depth(1) == 0
    algos = hub.algorithms(1)
    feed(hub, d, [0xB0, 107, 127])  # (Page down: the next algorithm)
    assert hub.algorithm(1) == algos[algos.index(algo) + 1]
    feed(hub, d, *[[0xB0, 106, 127]] * (len(algos) + 2))  # (Page up, far back: the first, no wrap)
    assert hub.algorithm(1) == algos[0]
    feed(hub, d, [0xB6, 0x1E, 1], [0xB0, 107, 127])  # (in Mixer mode, Page is the bank again)
    assert hub.algorithm(1) == algos[0]


def test_lc3_learns_a_side_button(rig):
    hub, s = rig
    d = lc3(hub)
    hub.learn("launch_control_3", "buttons_solo")
    feed(hub, d, [0xB0, 106, 127])
    assert hub.learning is None and L.LaunchControl3.load_config().values["side_buttons"]["buttons_solo"] == "cc 1/106"
    feed(hub, d, [0xB0, 106, 0], [0xB0, 106, 127], [0xB0, 38, 127])
    assert d.buttons == "solo" and s.track_soloed(2)
    feed(hub, d, [0xB0, 99, 127])
    assert hub.recent[0][2] == "cc 1/99 = 127"  # (not known: listed, to learn)


def test_mapped(rig):
    hub, s = rig
    cfg = Mapped.load_config().values
    cfg["mapping"] = {"level 1": "cc 1/20", "algorithm": "cc 1/21", "generate": "note 10/36", "mute 2": "note 10/37"}
    cfg["feedback"] = True
    d = Mapped(hub, cfg)
    d.out = []
    d.send = d.out.append
    hub.controllers[d.name] = d
    feed(hub, d, [0xB0, 20, 127])
    assert s.track_level(1).value == s.track_level(1).max
    hub.choices.set_active(2)
    feed(hub, d, [0xB0, 21, 127])  # (the algorithm knob, absolute: the last one)
    assert hub.algorithm(2) == hub.algorithms(2)[-1]
    feed(hub, d, [0xB0, 21, 0], [0x99, 36, 100], [0x89, 36, 0])
    assert s.undo_depth(2) == 1
    feed(hub, d, [0x99, 37, 100])
    assert s.track_muted(2) and [0x99, 37, 127] in d.out


def test_choices_kept_and_tracks_removed(cfgdir):
    c = Choices(cfgdir / "choices.json")
    c.choose(2, "art_dice")
    c.set_options(3, "melodic_swapper", {"variance": 2.5})
    c.set_active(3)
    c2 = Choices(cfgdir / "choices.json")
    assert c2.algorithm(2) == "art_dice" and c2.options(3, "melodic_swapper") == {"variance": 2.5}
    c2.removed(2)
    assert c2.algorithm(2) is None and c2.options(2, "melodic_swapper") == {"variance": 2.5}
    assert c2.active == 2


def test_sequence_buttons_and_mutes_carry_over(rig):
    hub, s = rig
    s.new_sequence("one")
    s.new_sequence("two")
    first, second = s.project.scene_names()[0], s.project.scene_names()[1]
    s.load_state(first)
    s.set_track_muted(1, True)
    d = lc3(hub)
    feed(hub, d, [0xB6, 0x1E, 2])
    assert [0xB0, 37 + 3, L.GREEN] in d.out and [0xB0, 37 + 4, L.DIM] in d.out  # (scene 1 plays, 2 is there)
    feed(hub, d, [0xB0, 37 + 4, 127])  # (button 5: scene 2; not playing: at once)
    assert s.project.scene == second and s.track_muted(1)  # (the mute: a track's, it carries over)
    feed(hub, d, [0xB6, 0x3F, 127], [0xB0, 37 + 3, 127], [0xB6, 0x3F, 0])  # (Shift + 4: scene 6)
    assert "no scene 6" in hub.message


def test_actions_of_before_are_scenes():
    """A setup file of before says "sequence N": it is "scene N" now (keys and values of its tables)."""
    from ostinato.surfaces.base import Controller, canonical

    assert canonical("sequence 3") == "scene 3" and canonical("scene 3") == "scene 3" and canonical("undo") == "undo"
    cfg = Controller.check({"control_buttons": {"1": "sequence 2", "2": "undo"}, "mapping": {"sequence 1": "cc 1/20"},
                            "enabled": True}, [])
    assert cfg == {"control_buttons": {"1": "scene 2", "2": "undo"}, "mapping": {"scene 1": "cc 1/20"}, "enabled": True}


def test_lc3_turns_gathered(rig, monkeypatch):
    hub, s = rig
    d = lc3(hub)
    level = s.track_level(1).value
    calls = []
    real = s.set_track_level
    monkeypatch.setattr(s, "set_track_level", lambda *a, **k: (calls.append(a), real(*a, **k))[1])
    feed(hub, d, *[[0xBF, 77, 65]] * 10)  # (ten ticks of track 1's level knob while the device is busy)
    assert len(calls) == 1 and s.track_level(1).value == level + 10


def test_lc3_absolute_knob_no_jump(rig):
    # the controller sends absolute values (its own, e.g. 1 for a new track's knob): a step, never a jump
    hub, s = rig
    d = lc3(hub)
    n = s.add_track("melodic")
    feed(hub, d)
    level = s.track_level(n).value
    cc = L.LEVEL_ROW[n - 1]
    x = round((level - s.track_level(n).min) * 127 / (s.track_level(n).max - s.track_level(n).min))
    assert [0xBF, cc, x] in d.out  # (the knob is told where the track is)
    feed(hub, d, [0xBF, cc, x - 1])
    assert s.track_level(n).value == level - 1
    d.knob.clear()  # (a controller that kept its own value: the first message only sets where it is)
    feed(hub, d, [0xBF, cc, 1], [0xBF, cc, 0])
    assert s.track_level(n).value == level - 2


def test_lc3_function_page_track(rig):
    # as in Live: Function cycles the buttons (mute -> solo -> active track -> mute), Track < > the active track
    hub, s = rig
    d = lc3(hub)
    feed(hub, d, [0xB0, 66, 127], [0xB0, 66, 0])
    assert d.buttons == "solo"
    feed(hub, d, [0xB0, 38, 127])
    assert s.track_soloed(2)
    feed(hub, d, [0xB0, 66, 127], [0xB0, 37, 127])
    assert d.buttons == "active" and hub.choices.active == 1
    feed(hub, d, [0xB0, 102, 127])  # (Track >)
    assert hub.choices.active == 2
    feed(hub, d, [0xB0, 103, 127])  # (Track <)
    assert hub.choices.active == 1
    feed(hub, d, [0xB0, 66, 127])
    assert d.buttons == "mute"


def test_lc3_title_follows_function(rig):
    # the stationary display names the buttons' function, and is triggered so the new title is drawn
    hub, s = rig
    d = lc3(hub)
    feed(hub, d)
    d.out.clear()
    feed(hub, d, [0xB0, 66, 127])
    title = L.HDR + [0x06, L.STATIONARY, 0] + L.text("Mix 1-8 solo") + [0xF7]
    assert title in d.out
    assert d.out.index(L.HDR + [0x04, L.STATIONARY, 0x7F, 0xF7]) > d.out.index(title)
