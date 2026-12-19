import pytest
"""The sequencer (a clip as an analog sequencer's steps): the elements and their edits, the hub's mode (pages, undo),
the Launch Control 3 in it."""
from fractions import Fraction as F

from ostinato.model import Event, Grid, Key, Note, Sequence
from ostinato.surfaces import launch_control_3 as L
from ostinato.surfaces import steps as S
from test_surfaces import feed, lc3, rig  # noqa: F401 (the fixture)


def seq(*evs, steps=8):
    """Steps of an eighth: (first step, steps long, pitch)."""
    return Sequence("melodic", F(steps, 2), [Event(F(a, 2), F(n, 2), [Note(p)]) for a, n, p in evs],
                    Grid(F(1, 2), steps, "1/8"))


def kinds(s):
    return "".join({"note": "N", "hold": "~", "rest": "."}[e.kind] for e in S.elements(s))


def test_elements_and_why_not():
    s = seq((0, 2, 50), (3, 1, 43), (5, 3, 48))
    assert S.why_not(s, False) is None and kinds(s) == "N~.N.N~~"
    assert S.elements(s)[1].pitch == 50
    assert S.why_not(seq((0, 2, 50), (1, 1, 52)), False) == "notes overlap"
    chord = seq((0, 1, 50))
    chord.events[0].notes.append(Note(54))
    assert S.why_not(chord, False) == "it has chords"
    off = seq((0, 1, 50))
    off.events[0].start = F(1, 4)
    assert S.why_not(off, False) == "a note starts between steps"
    short = seq((2, 1, 50))
    short.events[0].length = F(1, 8)  # (shorter than a step: still that step's note)
    assert kinds(short) == "..N....."


def test_press_and_shift():
    s = seq((0, 2, 50), (3, 1, 43))
    s2, what = S.press(s, 0, 60)  # (a note: a pause, its continuation too)
    assert what == "pause" and kinds(s2) == "...N...."
    s2, _ = S.press(s, 1, 60)  # (a continuation: the note ends before it)
    assert kinds(s2) == "N..N...." and s2.events[0].length == F(1, 2)
    s2, what = S.press(s, 5, 60)  # (a pause: a note, the root, level 100)
    assert what == "note" and kinds(s2) == "N~.N.N.." and S.elements(s2)[5].pitch == 60
    assert S.elements(s2)[5].velocity == S.VELOCITY
    s2, what = S.shift(s, 2)  # (a pause after a note: the note one step longer)
    assert what == "continuation" and kinds(s2) == "N~~N...."
    s2, what = S.shift(s, 3)  # (a note after a pause: the pause goes on)
    assert what == "pause" and kinds(s2) == "N~......"
    s3 = seq((0, 1, 50), (1, 3, 52))
    s2, what = S.shift(s3, 1)  # (a note after a note: into it, with its continuations)
    assert what == "continuation" and kinds(s2) == "N~~~...." and S.elements(s2)[3].pitch == 50
    s2, what = S.shift(s, 1)  # (a continuation: a note of its own, the same pitch)
    assert what == "note" and kinds(s2) == "NN.N...." and S.elements(s2)[1].pitch == 50
    s2, what = S.shift(s, 0)  # (the first step: nothing before it, a pause)
    assert what == "pause" and kinds(s2) == "...N...."
    assert kinds(s) == "N~.N...."  # (the clip given is never changed)


def test_pitch_and_level():
    key = Key(9, "natural minor")  # (A minor)
    root = S.anchor(seq((0, 1, 50), (1, 1, 55)), key)
    assert root == 57 and S.anchor(seq(), key) == 57  # (nearest the notes; none: nearest C4)
    ps = S.pitches(key, 57)
    assert ps[0] == 45 and ps[-1] == 69 and 46 not in ps and len(ps) == 15  # (an octave either side, in the scale)
    s = seq((0, 1, 57), (2, 2, 61))
    assert S.elements(S.turn_pitch(s, 0, 2, ps))[0].pitch == 60
    assert S.elements(S.turn_pitch(s, 0, 30, ps))[0].pitch == 69  # (the end: it stays there)
    assert S.elements(S.turn_pitch(s, 2, 1, ps))[2].pitch == 62  # (off the scale: the next one that way)
    assert S.elements(S.turn_pitch(s, 2, -1, ps))[2].pitch == 60
    assert S.turn_pitch(s, 1, 1, ps) is None and S.turn_pitch(s, 3, 1, ps) is None  # (a pause, a continuation)
    assert S.elements(S.turn_velocity(s, 0, 5))[0].velocity == 105
    assert S.elements(S.turn_velocity(s, 0, 100))[0].velocity == 127


def test_hub_pages_and_undo(rig):  # noqa: F811
    hub, s = rig
    s.write(1, seq((0, 1, 60), (9, 2, 62), steps=12), "test")
    base = s.undo_depth(1)
    hub.steps_set(on=True, track=1)
    st = hub.steps_state()
    assert hub.choices.active == 1 and st["pages"] == 2 and st["first"] == 0 and len(st["elements"]) == 8
    assert st["elements"][0]["name"] == "C4" and st["root"] == 60
    hub.steps_set(page_delta=5)  # (never past the last page)
    st = hub.steps_state()
    assert st["page"] == 1 and st["first"] == 8 and [e["kind"] for e in st["elements"]] == ["rest", "note", "hold", "rest"]
    hub.steps_press(0)
    assert s.undo_depth(1) == base + 1 and S.elements(s.read(1))[8].kind == "note"
    for _ in range(3):  # (one knob's turns on one note: one undo step)
        hub.steps_turn(1, "pitch", 1)
    assert S.elements(s.read(1))[9].pitch == 67 and s.undo_depth(1) == base + 2
    hub.steps_turn(1, "velocity", -10)
    assert S.elements(s.read(1))[9].velocity == 90 and s.undo_depth(1) == base + 3
    hub.steps_turn(3, "pitch", 1)  # (a pause: nothing)
    assert "pause" in hub.message and s.undo_depth(1) == base + 3
    s.undo(1)
    s.undo(1)
    assert S.elements(s.read(1))[9].pitch == 62  # (the three turns, undone at once)
    hub.steps_set(on=False)
    assert hub.steps_state() is None


def test_hub_cannot_show(rig):  # noqa: F811
    hub, s = rig
    c = seq((0, 1, 50))
    c.events[0].notes.append(Note(54))
    s.write(1, c, "test")
    hub.steps_set(on=True, track=1)
    assert hub.steps_state()["why"] == "it has chords"
    hub.steps_press(0)
    assert hub.message == "no sequencer: it has chords"


def drums(*hits, steps=16):
    """Sixteenths: (step, GM notes...)."""
    q = F(1, 4)
    return Sequence("drums", q * steps, [Event(q * k, q, [Note(p) for p in ps]) for k, *ps in hits],
                    Grid(q, steps, "1/16"))


def test_drum_lanes():
    d = drums((0, 36, 42), (2, 42), (4, 38, 42), (6, 42), (8, 36, 42), (9, 36), (12, 38))
    kick = S.lane(d, 36)
    assert kinds(kick) == "N.......NN......" and S.why_not(kick, True) is None
    new, what = S.press(kick, 4, 36)
    out = S.merge(d, 36, new)
    assert [e.pitches for e in out.events if e.start == 1] == [[36, 38, 42]]  # (joins the snare and the hat)
    assert kinds(S.lane(out, 42)) == kinds(S.lane(d, 42)) and kinds(S.lane(out, 36)) == "N...N...NN......"
    out = S.merge(d, 36, S.press(kick, 0, 36)[0])
    assert [e.pitches for e in out.events if e.start == 0] == [[42]]
    long = drums((0, 46), (4, 46))
    long.events[0].length = F(3)  # (sounds on into the next hit: up to it)
    assert kinds(S.lane(long, 46)) == "N~~~N..........." and S.why_not(S.lane(long, 46), True) is None
    off = drums((0, 36))
    off.events[0].start = F(1, 8)
    assert S.why_not(S.lane(off, 36), True) == "a hit starts between steps"
    hard = drums((0, 36))
    hard.events[0].notes[0].level = "hard"
    v = S.turn_velocity(S.lane(hard, 36), 0, -10)
    assert v.events[0].notes[0].velocity == 90 and v.events[0].notes[0].level == "normal"


def test_hub_drums(rig):  # noqa: F811
    hub, s = rig
    s.write(4, drums((0, 36, 42), (4, 38), (8, 36)), "test")
    hub.steps_set(on=True, track=4)
    st = hub.steps_state()
    assert st["why"] is None and st["drums"] and st["sound"] == 36 and st["sound_short"] == "BD"
    assert [e["kind"] for e in st["elements"]] == ["note", "rest", "rest", "rest", "rest", "rest", "rest", "rest"]
    hub.steps_set(page_delta=1)
    # (the sound knob goes up the rows as the page draws them, the first at the bottom: the 909 layout's)
    assert [x["pitch"] for x in st["sounds"]] == [r["pitch"] for r in s.drum_rows(4)]
    assert [x["short"] for x in st["sounds"]][:4] == ["BD", "RS", "SD", "CP"]
    hub.steps_turn(0, "pitch", 2)  # (upper knob 1: the sound, two rows up; the page stays)
    st = hub.steps_state()
    assert st["sound"] == 38 and st["page"] == 1 and st["elements"][0]["kind"] == "rest"
    hub.steps_turn(3, "pitch", 1)  # (the other upper knobs: nothing)
    assert hub.steps_state()["sound"] == 38
    hub.steps_press(4)  # (step 13: a snare hit)
    assert 38 in next(e for e in s.read(4).events if e.start == 3).pitches and "SD hit" in hub.message
    hub.steps_turn(4, "velocity", 5)
    hub.steps_turn(4, "velocity", 5)
    assert next(e for e in s.read(4).events if e.start == 3).notes[0].velocity == 110
    s.undo(4)  # (the two turns: one undo step)
    assert next(e for e in s.read(4).events if e.start == 3).notes[0].velocity == 100
    hub.steps_sound(pitch=42)  # (an empty row: chosen all the same, a hit entered)
    assert hub.steps_state()["sound"] == 42 and hub.message == "sound: closed hat"
    hub.steps_press(1)
    assert 42 in next(e for e in s.read(4).events if e.start == F(9, 4)).pitches
    s.set_drums(4, layout="Latin")  # (another layout: its rows; a sound of the pattern outside it, on top)
    st = hub.steps_state()
    assert st["sounds"][3]["short"] == "LB" and st["sound"] == 42
    s.write(4, drums((0, 36), (4, 81)), "t")
    assert hub.steps_state()["sounds"][-1]["pitch"] == 81


def test_lc3_sequencer(rig):  # noqa: F811
    hub, s = rig
    s.write(1, seq((0, 2, 60), (3, 1, 62)), "test")
    hub.choices.set_active(1)
    d = lc3(hub)
    feed(hub, d, [0xB6, 0x1E, L.CONTROL])  # (Control mode: there Shift + button 2 is the sequencer)
    feed(hub, d, [0xB6, 0x3F, 127], [0xB0, 38, 127], [0xB6, 0x3F, 0])
    assert hub.steps_on and d.stepping
    assert [0xB0, L.BUTTONS[0], L.GREEN] in d.out and [0xB0, L.BUTTONS[1], L.GREEN + 2] in d.out  # (note, continuation)
    assert [0xB0, L.BUTTONS[2], L.OFF] in d.out
    feed(hub, d, [0xB0, 39, 127])  # (button 3: a pause becomes a note)
    assert S.elements(s.read(1))[2].kind == "note"
    feed(hub, d, [0xB6, 0x3F, 127], [0xB0, 41, 127], [0xB6, 0x3F, 0])  # (Shift + button 5: a continuation)
    assert [e.kind for e in S.elements(s.read(1))][3:6] == ["note", "hold", "rest"]
    feed(hub, d, [0xBF, 77, 66])  # (upper encoder 1: the pitch, 2 steps up the scale)
    assert S.elements(s.read(1))[0].pitch == 64
    feed(hub, d, [0xBF, 85, 60])  # (lower encoder 1: the level)
    assert S.elements(s.read(1))[0].velocity == 96
    assert any(m[:9] == L.HDR + [0x06, L.ROW1[0], 1] for m in d.out)
    d._step_leds = [L.GREEN] * 8
    d.tick_steps(3, 0)
    assert d.sent[("led", L.BUTTONS[3])][2] == L.WHITE
    feed(hub, d, [0xB6, 0x1E, L.MIXER])  # (the mode button: the sequencer is left)
    assert not hub.steps_on and not d.stepping



def test_a_sounds_level(rig):  # noqa: F811
    """A drum track: upper knob 2 turns all the sound's hits louder or quieter together, in the whole clip; the
    loudest stops at 127, the quietest at 1 (their differences stay); one knob's turns, one undo step."""
    lane = S.lane(drums((0, 36), (4, 36), (8, 36)), 36)
    lane.events[0].notes[0].velocity, lane.events[1].notes[0].velocity = 120, 40  # (an accent, a ghost; one: none)
    up = S.turn_lane(lane, 20)
    assert [e.notes[0].velocity for e in up.events] == [127, 47, 107] and S.lane_level(up) == 127
    assert S.turn_lane(up, 5) is None  # (at 127 already)
    down = S.turn_lane(up, -100)
    assert [e.notes[0].velocity for e in down.events] == [81, 1, 61]
    assert S.turn_lane(S.lane(drums((0, 38)), 36), 5) is None  # (no hits)

    hub, s = rig
    s.write(4, drums((0, 36, 42), (4, 38), (8, 36), (20, 36), steps=32), "t")
    before = s.read(4)
    hub.steps_set(on=True, track=4)
    hub.steps_turn(1, "pitch", 3)  # (upper knob 2 of the controller: the kick's level)
    hub.steps_turn(1, "pitch", 3)
    kicks = [n.velocity for e in s.read(4).events for n in e.notes if n.pitch == 36]
    assert kicks == [106, 106, 106] and hub.steps_state()["sound_level"] == 106  # (step 21 too: on page 3)
    assert [n.velocity for e in s.read(4).events for n in e.notes if n.pitch != 36] == [None, None]
    s.undo(4)
    assert s.read(4) == before  # (the two turns: one undo step)
    d = lc3(hub)
    feed(hub, d, [0xB6, 0x1E, L.CONTROL])
    feed(hub, d, [0xBF, 78, 63])  # (upper encoder 2, one to the left)
    assert hub.steps_state()["sound_level"] == 99 and "BD: level 99" in hub.message


def test_a_knobs_ticks_gathered(rig):  # noqa: F811
    """The controller's ticks that come while the hub is busy: one write for all of them, one undo step."""
    hub, s = rig
    s.write(4, drums((0, 36), (4, 36), steps=16), "t")
    hub.steps_set(on=True, track=4)
    d = lc3(hub)
    feed(hub, d, [0xB6, 0x1E, L.CONTROL])
    writes = []
    real = s.retouch
    s.retouch = lambda *a, **k: (writes.append(a[2]), real(*a, **k))[1]
    feed(hub, d, *([[0xBF, 78, 65]] * 10))  # (upper encoder 2: ten ticks up, before the hub gets to them)
    assert writes == ["BD level"] and hub.steps_state()["sound_level"] == 110


def test_a_knob_saves_the_project_a_moment_later(rig):  # noqa: F811
    """A knob's ticks: the project is saved once they stop for a moment (a save each tick held them up); a save
    still to come is made when the device closes or another project is opened."""
    hub, s = rig
    s.write(4, drums((0, 36), (4, 36), steps=16), "t")
    hub.steps_set(on=True, track=4)
    saves = []
    real = s.project.save
    s.project.save = lambda *a, **k: (saves.append(1), real(*a, **k))[1]
    s.SAVE_SOON_S = 0.2
    for _ in range(3):
        hub.steps_turn(1, "volume", 1)
    assert saves == [] and s._save_timer is not None
    import time

    time.sleep(0.5)
    assert saves == [1] and s._save_timer is None
    hub.steps_turn(1, "volume", 1)
    s.save_pending()
    assert saves == [1, 1] and s._save_timer is None


def test_a_knob_is_a_retouch(rig):  # noqa: F811
    """A knob changes notes only (pitch, velocity, level): a retouch, told as "notes" and "steps" (the events carry
    them: the page reads nothing again); a button adds or takes away notes: a write (the page reads its state)."""
    from ostinato.events import EVENTS, Change
    from ostinato.model import retouched

    hub, s = rig
    s.write(4, drums((0, 36, 42), (4, 38), (8, 36), steps=16), "t")
    seq = s.read(4)
    louder = S.set_lane(seq, 36, S.turn_lane(S.lane(seq, 36), 5))
    assert retouched(seq, louder) and not retouched(seq, S.merge(seq, 38, S.lane(seq, 36)))
    moved = seq.copy()
    moved.events[0].start += 1
    assert not retouched(seq, moved)
    with pytest.raises(ValueError):
        s.retouch(4, moved, "x")
    seen = []
    real = EVENTS.changed
    EVENTS.changed = lambda kind=None, track=None, version=0: (seen.append((kind, track)), real(kind, track, version))
    try:
        hub.steps_set(on=True, track=4)
        seen.clear()
        hub.steps_turn(1, "volume", 3)
        assert seen == [("notes", 4), ("steps", None)]
        c = Change()
        for k, t in seen:
            c.merge(k, t, 1)
        assert c.notes == {4} and c.steps and not c.other
        seen.clear()
        hub.steps_press(1)
        assert ("write", 4) in seen
    finally:
        EVENTS.changed = real
    assert [n.velocity for e in s.read(4).events for n in e.notes if n.pitch == 36] == [103, 100, 103]  # (+ the new hit)
