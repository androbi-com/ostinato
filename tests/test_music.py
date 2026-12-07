"""The generic music level: scales and spelling, notes in, fitting to a device's limits, text views, staffs."""
from fractions import Fraction

import pytest

from ostinato.model import Event, Grid, Key, Note, Sequence, WriteLimits
from ostinato.music import notation as N
from ostinato.music import notes_io as NIO
from ostinato.music import scales as SC
from ostinato.music import views as V

STEP_DEVICE = WriteLimits(grids={"1/4": Fraction(1), "1/8": Fraction(1, 2), "1/16": Fraction(1, 4),
                                "8T": Fraction(1, 3)}, max_steps=64, max_notes=4, levels=True, ratchet=True,
                         accent=True, slide=True, muted=True)


def names(root, scale, flats=None):
    return " ".join(SC.name(s) for s in SC.spell_scale(root, SC.mask_of(scale), flats))


def test_spelling():
    assert names(1, "major") == "Db Eb F Gb Ab Bb C"
    assert names(6, "major") == "F# G# A# B C# D# E#"
    assert names(7, "harmonic minor") == "G A Bb C D Eb F#"
    assert SC.scale_notes(Key(0, "minor pentatonic")) == "C Eb F G Bb"
    assert SC.scale_notes(Key(0, "minor blues")) == "C Eb F Gb G Bb"
    assert SC.display_name(63, Key(0, "natural minor")) == "Eb4" and SC.display_name(63, None) == "D#4"
    assert SC.display_name(65, Key(6, "major")) == "E#4"
    assert SC.key_name(Key(0, "natural minor")) == "C natural minor"
    k = Key(0, "pattern", mask=0b10010010001)  # its own pitch classes
    assert SC.in_scale(k, 60) and not SC.in_scale(k, 61)


def test_parse():
    assert [NIO.parse_pitch(x) for x in ("C4", "Eb4", "F#3", "Bb2", "E-4", 60)] == [60, 63, 54, 46, 63, 60]
    assert NIO.parse_drum("kick") == 36 and NIO.parse_drum("open hat") == 46 and NIO.parse_drum("HH") == 42
    assert NIO.parse_drum("LOW TOM", {43: "LOW TOM"}) == 43
    with pytest.raises(NIO.NotesError):
        NIO.parse_pitch("H4")


def test_from_json_and_fit_steps():
    seq = NIO.from_json([{"note": ["C4", "E4", "G4"], "start": 1, "length": 3},
                         {"note": "D4", "start": 3, "length": 2, "accent": True}], "melodic")
    fitted, notes = NIO.fit(seq, STEP_DEVICE, "1/16")
    assert fitted.kind == "chords" and fitted.grid.name == "1/16" and fitted.grid.steps == 4
    assert fitted.events[0].length == Fraction(3, 4)


def test_fit_beats_picks_grid():
    seq = NIO.from_json([{"note": "E4", "start": 1 + k} for k in range(32)], "melodic", unit="beats")
    fitted, _ = NIO.fit(seq, STEP_DEVICE, "1/16")
    assert fitted.grid.name == "1/8" and fitted.grid.steps == 64  # 32 beats: 128 sixteenths do not fit
    trip = NIO.from_json([{"note": "C4", "start": Fraction(1) + Fraction(k, 3), "length": "1/3"} for k in range(3)],
                         "melodic", unit="beats")
    assert NIO.fit(trip, STEP_DEVICE, "1/16")[0].grid.name == "8T"


def test_fit_drops_what_the_device_cannot():
    lim = WriteLimits(grids={"1/16": Fraction(1, 4)}, max_steps=16, max_notes=2)  # no levels, accents ...
    seq = Sequence("melodic", Fraction(1), [Event(Fraction(0), Fraction(1, 4), [Note(60, level="hard"), Note(64),
                                                                                 Note(67)], accent=True)])
    fitted, notes = NIO.fit(seq, lim)
    e = fitted.events[0]
    assert len(e.notes) == 2 and not e.accent and e.notes[0].level == "normal"
    assert any("kept the first 2" in n for n in notes)


def bassline():
    return Sequence("melodic", Fraction(4), [
        Event(Fraction(0), Fraction(1, 4), [Note(45)], accent=True),
        Event(Fraction(1, 4), Fraction(3, 4), [Note(48)]),
        Event(Fraction(2), Fraction(1, 4), [Note(51)], slide=True),
        Event(Fraction(3), Fraction(1, 4), [Note(52)], muted=True),
    ], Grid(Fraction(1, 4), 16, "1/16"))


def test_views():
    seq = bassline()
    g = V.grid_view(seq, Key(0, "natural minor"))
    assert "A2!" in g and "C3" in g and "Eb3>" in g and "(E3)" in g and "~" in g
    lst = V.list_view(seq)
    assert "3 steps" in lst and "muted" in lst and "vel default" in lst
    assert "#" in V.roll_view(seq) and "=" in V.roll_view(seq)
    drums = Sequence("drums", Fraction(1), [Event(Fraction(0), Fraction(1, 4), [Note(36), Note(42, level="hard")])],
                     Grid(Fraction(1, 4), 4, "1/16"))
    dg = V.drum_grid(drums)
    assert "KICK" in dg and "CLOSED HA" in dg and "X" in dg


def test_staff_degrades_without_key_or_name():
    seq = bassline()
    sc, remarks = N.build_score([N.Part("Track 1", seq)])  # no key, no instrument, no tempo
    xml = N.to_musicxml(sc)
    assert "<key>" not in xml and remarks[0] == "4/4"
    png = N.render_png(xml, sc.ostinato_bars)[0]
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    sc, remarks = N.build_score([N.Part("T1 ANALOG BASS", seq, Key(0, "natural minor"))], tempo=90)
    xml = N.to_musicxml(sc)
    assert "<fifths>-3</fifths>" in xml and "Tempo 90 BPM" in remarks[0] and "key C natural minor" in remarks[1]


def test_staff_drums_two_voices():
    drums = Sequence("drums", Fraction(4), [Event(Fraction(k), Fraction(1, 4), [Note(36), Note(42)]) for k in range(4)],
                     Grid(Fraction(1, 4), 16, "1/16"))
    sc, remarks = N.build_score([N.Part("Track 4", drums)])
    m1 = sc.parts[0].getElementsByClass("Measure").first()
    assert len(m1.voices) == 2 and "Staff positions: kick F4, closed hat G5 (x)" in remarks[1]


def test_staff_in_another_thread():
    """verovio keeps its fonts per thread: the device server renders in worker threads."""
    import threading

    sc, _ = N.build_score([N.Part("x", bassline())])
    xml = N.to_musicxml(sc)
    out = {}
    t = threading.Thread(target=lambda: out.setdefault("png", N.render_png(xml, 1)))
    t.start()
    t.join(60)
    assert out["png"][0][:8] == b"\x89PNG\r\n\x1a\n"


def test_the_staff_shows_the_whole_sequence(monkeypatch):
    """No bar limit: a 12-bar 6/8 sequence (72 steps of 1/8) is drawn whole, wrapped onto lines; several verovio
    pages are stacked into one image."""
    from fractions import Fraction as F

    from ostinato.model import Event, Grid, Note, Sequence
    from ostinato.music import meter as MT
    from ostinato.music import notation as N

    q = F(1, 2)
    seq = Sequence("melodic", q * 72, [Event(i * q, q, [Note(62 + i % 5)]) for i in range(72)], Grid(q, 72, "1/8"),
                   meter=MT.parse("6/8"))
    sc, remarks = N.build_score([N.Part("T1", seq, None, None)], 90)
    assert sc.ostinato_bars == 12 and not any("cut" in r for r in remarks)
    assert N.build_score([N.Part("T1", seq, None, None)], 90, max_bars=4)[0].ostinato_bars == 4  # (a cap still works)
    pages = ['<?xml version="1.0"?><svg width="100px" height="40px"><g/></svg>', '<svg width="120px" height="50px"><g/></svg>']
    monkeypatch.setattr(N, "render_svg", lambda *a, **k: pages)
    one = N.render_svg_one("<xml/>")
    assert one.startswith('<svg xmlns="http://www.w3.org/2000/svg" width="120px" height="90px"')
    assert '<svg y="0" width="100px"' in one and '<svg y="40" width="120px"' in one and "<?xml" not in one


def test_a_piano_playing_more_than_a_line_gets_a_grand_staff():
    """A keyboard with chords or both sides of middle C: two staves (treble from middle C up, bass below), braced, one
    MusicXML part; a single line on a piano, or another instrument, keeps one staff."""
    from fractions import Fraction as F

    from ostinato.model import Event, Grid, Note, Sequence
    from ostinato.music import notation as N

    q = F(1, 2)
    oom_pah = Sequence("chords", q * 8, [Event(0, 2 * q, [Note(38)]), Event(2 * q, 2 * q, [Note(62), Note(65), Note(69)]),
                                         Event(4 * q, 2 * q, [Note(45)]), Event(6 * q, q, [Note(62), Note(65), Note(69)])],
                       Grid(q, 8, "1/8"))
    line = Sequence("melodic", q * 8, [Event(i * q, q, [Note(67 + i)]) for i in range(8)], Grid(q, 8, "1/8"))
    piano = N.Part("T2 Acoustic Grand Piano", oom_pah, None, None, "Acoustic Grand Piano")
    assert N.grand_staff(piano) and not N.grand_staff(N.Part("T1 Clarinet", oom_pah, None, None, "Clarinet"))
    assert not N.grand_staff(N.Part("T2 Piano", line, None, None, "Acoustic Grand Piano"))  # (a single line, high)
    sc, _ = N.build_score([piano], 72)
    upper, lower = sc.parts
    assert type(upper).__name__ == "PartStaff" and len(sc.getElementsByClass("StaffGroup")) == 1
    up = {p.midi for n in upper.recurse().notes if n.duration.quarterLength for p in n.pitches}
    low = {p.midi for n in lower.recurse().notes if n.duration.quarterLength for p in n.pitches}
    assert up == {62, 65, 69} and low == {38, 45}
    xml = N.to_musicxml(sc)
    assert xml.count("<part ") == 1 and "<staves>2</staves>" in xml and "<clef number=\"2\">" in xml


def test_chord_names_over_the_staff(monkeypatch):
    """Chords as written get their names as MusicXML <harmony> (spelled as in the summaries: Ab, not G#), where the
    chord changes and at each pass; their notes outside the key spelled the same; the PNG writes ♭ as text."""
    import re
    from fractions import Fraction as F

    from ostinato.model import Event, Grid, Key, Note, Sequence
    from ostinato.music import harmony as H
    from ostinato.music import notation as N

    chords = [(57, 60, 64), (57, 60, 64), (56, 60, 63), (55, 58, 63), (55, 59, 62, 65)]  # Am Am Ab Eb/G G7
    seq = Sequence("chords", F(10), [Event(F(2 * i), F(2), [Note(p) for p in c]) for i, c in enumerate(chords)],
                   Grid(F(1, 4), 40, "1/16"))
    assert [(s, c.name(Key(0, "major"))) for s, c in H.event_chords(seq)] == [
        (0, "Am"), (4, "Ab"), (6, "Eb/G"), (8, "G7")]
    p = N.Part("T1", seq, Key(0, "major"))
    assert [(o, n) for o, n, _ in N.chord_symbols(p, F(20))] == [
        (0, "Am"), (4, "Ab"), (6, "Eb/G"), (8, "G7"), (10, "Am"), (14, "Ab"), (16, "Eb/G"), (18, "G7")]
    sc, _ = N.build_score([p], chords=True)
    xml = N.to_musicxml(sc)
    assert xml.count("<harmony") == 4 and "<root-alter>-1</root-alter>" in xml and "<bass-step>G</bass-step>" in xml
    assert '<kind text="7">dominant</kind>' in xml or '<kind text="7">dominant-seventh</kind>' in xml
    steps = re.findall(r"<step>(\w)</step>\s*<alter>(-?\d)</alter>", xml)
    assert ("A", "-1") in steps and ("E", "-1") in steps and ("G", "1") not in steps and ("D", "1") not in steps
    assert "<harmony" not in N.to_musicxml(N.build_score([p], chords=False)[0])
    monkeypatch.setenv("OSTINATO_CHORD_SYMBOLS", "0")
    assert "<harmony" not in N.to_musicxml(N.build_score([p])[0])
    # a single line, and drums: none
    line = Sequence("melodic", F(4), [Event(F(i), F(1), [Note(60 + i)]) for i in range(4)], Grid(F(1, 4), 16, "1/16"))
    assert N.chord_symbols(N.Part("T1", line, Key(0, "major")), F(4)) == []
    # the PNG renderer has no music font for text: plain ♭
    assert N._plain_accidentals('<tspan font-family="Leipzig" font-size="720px"></tspan>') == \
        '<tspan font-size="405px">♭</tspan>'
