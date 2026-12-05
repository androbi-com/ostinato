"""Note staffs from Sequences: a music21 score -> MusicXML -> verovio SVG -> PNG. Device-independent.

- Melodic / chord parts: each sounding event is a note or chord lasting its length (cut at the next event); muted
  events and gaps are rests. Accent: an accent mark; a "hard" note: a strong accent; a "ghost" note is
  parenthesised; a ratchet (2..4 hits) gets tremolo strokes; a slide a slur to the next note. Key signature and
  spelling from the part's Key (if there is one), the clef from the range used. A keyboard (piano, electric piano,
  harpsichord, organ...) playing more than a single line (chords, or both sides of middle C) gets a grand staff: the
  notes from middle C up on a treble staff, those below on a bass staff, braced.
- Drum parts: a percussion staff in two voices, hands (stems up) and feet (kick, pedal: stems down), GM voices at
  their usual positions (music.drums); a hit lasts until the voice's next hit or the next beat.
- Several parts loop their own lengths up to the longest one (as they play), at most `max_bars` bars. Each has its
  own time signature (Sequence.meter) where the bars are equally long (3/4 with 6/8); else the score is in the one
  most parts have (a score's bars are shared), and the caption says so.
Chords as written (an event of two or more pitch classes) get their names over the staff (music.harmony: Am, G7,
Ab/C), where the chord changes and at the start of each pass; as MusicXML <harmony>, so notation programs read them as
chord symbols. Optional: a part's name (e.g. the instrument), the key, the tempo. Without them the staff simply has none.

music21 and verovio (C++) are not made for several threads at once, and verovio keeps its fonts per thread: all of
it runs under LOCK, and every toolkit is given the font path (see _render_png).
"""
from __future__ import annotations

import math
import os
import threading
from dataclasses import dataclass
from fractions import Fraction

from ..model import Key, Meter, Sequence
from . import drums as D
from . import harmony as HM
from . import meter as MT
from . import scales as SC

LOCK = threading.RLock()


@dataclass
class Part:
    title: str  # "T1 ANALOG MONO BASS" (or just "Track 1")
    seq: Sequence
    key: Key | None = None
    drum_names: dict[int, str] | None = None  # the device's names for its drum voices (for the legend)
    instrument: str | None = None  # its sound by name (a keyboard may get a grand staff)


KEYBOARDS = ("piano", "rhodes", "wurli", "harpsichord", "clav", "organ", "celesta", "keys", "e.piano", "epiano")
MIDDLE_C = 60


def grand_staff(p: Part) -> bool:
    """A keyboard playing more than a single line: chords, or notes on both sides of middle C."""
    name = (p.instrument or p.title or "").lower()
    if p.seq.kind == "drums" or not any(k in name for k in KEYBOARDS):
        return False
    events = p.seq.sounding()
    pitches = [n.pitch for e in events for n in e.notes]
    return bool(pitches) and (any(len(e.notes) > 1 for e in events)
                              or (min(pitches) < MIDDLE_C <= max(pitches)))


def _hand(p: Part, upper: bool) -> Part:
    """The notes of one hand: from middle C up (upper), or below it; an event without notes there goes."""
    seq = p.seq.copy()
    out = []
    for e in seq.events:
        ns = [n for n in e.notes if (n.pitch >= MIDDLE_C) == upper]
        if ns:
            e.notes = ns
            out.append(e)
    seq.events = out
    return Part(p.title if upper else "", seq, p.key, p.drum_names, p.instrument)


def warm() -> None:
    """Import music21 and verovio and make one toolkit (a few seconds), under the lock."""
    with LOCK:
        import music21  # noqa: F401
        import verovio

        verovio.toolkit()


def _off(x: Fraction):
    return float(x) if x.denominator == 1 else x


def _key_signature(key: Key | None):
    from music21 import key as m21key

    if key is None or not SC.mode_of(key.scale):
        return None
    letter, alter, _ = SC.spelled(key.root + 60, key)
    try:
        return m21key.Key(letter + {-1: "-", 0: "", 1: "#"}.get(alter, ""), SC.mode_of(key.scale))
    except Exception:
        return None


def key_caption(key: Key | None) -> str | None:
    if key is None or key.scale == "chromatic":
        return None
    return "key " + SC.key_name(key) + (f" ({key.note})" if key.note else "")


def _note_name(midi: int, key: Key | None, chord=None) -> str:
    """For music21; a note outside the key in a chord: as the chord spells it."""
    sp = chord.tone_spelling(midi % 12, key) if chord is not None and not SC.in_scale(key, midi) else None
    if sp is None or abs(sp[1]) > 2:
        return SC.music21_name(midi, key)
    return f"{sp[0]}{ {-2: '--', -1: '-', 0: '', 1: '#', 2: '##'}[sp[1]]}{SC.octave_of(midi, sp)}"


def _melodic_part(p: Part, total: Fraction, staff: str | None = None, whole: Sequence | None = None):
    """staff: "treble" / "bass" (one staff of a grand staff: that clef, a PartStaff; whole: both hands' sequence),
    else a part of its own."""
    from music21 import articulations, chord, clef, expressions, note, spanner, stream

    part = stream.PartStaff() if staff else stream.Part()
    part.partName = p.title
    seq = p.seq
    events = seq.sounding()
    reps = max(1, math.ceil(total / seq.length)) if seq.length > 0 else 1
    prev_slide = None
    slurs = []
    pitches = [n.pitch for e in events for n in e.notes]
    spell = {}  # (a chord's notes outside the key: spelled as its name, Ab C Eb rather than G# C D#)
    for e in (whole or seq).sounding():  # (a hand of a grand staff: the chord of both)
        ps = [n.pitch for n in e.notes]
        if len({x % 12 for x in ps}) >= 2 and not all(SC.in_scale(p.key, x) for x in ps):
            spell[e.start] = HM.name_chord(ps, min(ps) % 12)
    for r in range(reps):
        base = r * seq.length
        for k, e in enumerate(events):
            off = base + e.start
            if off >= total:
                break
            nxt = events[k + 1].start if k + 1 < len(events) else seq.length
            ql = min(e.length, nxt - e.start, total - off)
            if ql <= 0:
                continue
            ns = []
            for n in e.notes:
                x = note.Note(_note_name(n.pitch, p.key, spell.get(e.start)))
                if n.level == "ghost":
                    x.noteheadParenthesis = True
                ns.append(x)
            el = ns[0] if len(ns) == 1 else chord.Chord(ns)
            el.quarterLength = ql
            if e.accent:
                el.articulations.append(articulations.Accent())
            if any(n.level == "hard" for n in e.notes):
                el.articulations.append(articulations.StrongAccent())
            rat = max(n.ratchet for n in e.notes)
            if rat > 1:
                trem = expressions.Tremolo()
                trem.numberOfMarks = min(3, rat - 1)
                el.expressions.append(trem)
            if prev_slide is not None:
                slurs.append((prev_slide, el))
            prev_slide = el if e.slide else None
            part.insert(_off(off), el)
        prev_slide = None
    for a, b in slurs:
        part.insert(0, spanner.Slur(a, b))
    if staff:
        c = clef.TrebleClef() if staff == "treble" else clef.BassClef()
    elif pitches:
        lo, hi = min(pitches), max(pitches)
        mid = (lo + hi) / 2
        c = (clef.Bass8vbClef() if lo < 31 else clef.BassClef()) if mid < 57 else (
            clef.Treble8vaClef() if hi > 88 else clef.TrebleClef())
    else:
        c = clef.TrebleClef()
    part.insert(0, c)
    k = _key_signature(p.key)
    if k is not None:
        part.insert(0, k)
    return part


def _finish(s, total: Fraction, mt: Meter):
    """Fill the gaps with rests up to total, cut into measures, tie / beam as notation wants."""
    from music21 import meter, note

    s.insert(0, meter.TimeSignature(str(mt)))
    if mt.compound:
        _split_notes_at_beats(s, mt)
    s.makeRests(fillGaps=True, inPlace=True, timeRangeFromBarDuration=False)
    end = Fraction(s.highestTime)
    if end < total:
        s.insert(_off(end), note.Rest(quarterLength=total - end))
    out = s.makeNotation()
    _split_rests_at_beats(out, mt)
    _fix_accidentals(out)
    return out


def _split_notes_at_beats(s, mt: Meter) -> None:
    """In 6/8 and the like: a note that lasts past its beat (a dotted quarter) is tied over it, unless it fills whole
    beats."""
    for el in list(s.notes):
        off, ql = Fraction(el.offset), Fraction(el.quarterLength)
        to_beat = (math.floor(off / mt.beat) + 1) * mt.beat - off
        while ql > to_beat and not (to_beat == mt.beat and (ql / mt.beat).denominator == 1):
            first, rest = el.splitAtQuarterLength(_off(to_beat), retainOrigin=True, addTies=True)
            rest.articulations, rest.expressions = [], []
            off, ql = off + to_beat, ql - to_beat
            s.insert(_off(off), rest)
            el, to_beat = rest, mt.beat


def _rest_pieces(off: Fraction, ql: Fraction, mt: Meter) -> list[tuple[Fraction, Fraction]]:
    """A rest at an offset in its measure -> the rests it is written as, (offset, length)."""
    pieces = []
    cur, left = off, ql
    if off == 0 and ql == mt.bar and mt.bar in (Fraction(3, 2), 2, 3, 4):
        return [(off, ql)]  # (an empty bar)
    while left > 0:
        on_beat = (cur / mt.beat).denominator == 1
        if on_beat and left >= mt.beat:  # whole beats: together in 4/4 (and 2/4), else one by one
            take = math.floor(left / mt.beat) * mt.beat if mt in (Meter(4, 4), Meter(2, 4)) else mt.beat
        elif on_beat:
            take = left
        else:  # up to the next beat (6/8: of eighths)
            unit = Fraction(4, mt.unit) if mt.compound else mt.beat
            take = min(left, (math.floor(cur / unit) + 1) * unit - cur)
        pieces.append((cur, take))
        cur, left = cur + take, left - take
    return pieces


def _split_rests_at_beats(measured, mt: Meter) -> None:
    """music21 leaves rests across beats: split a rest at the next beat when it starts off the beat, and an on-beat
    rest into whole beats + the remainder."""
    from music21 import note

    for m in measured.getElementsByClass("Measure"):
        for c in list(m.voices) or [m]:
            for r in list(c.getElementsByClass(note.Rest)):
                pieces = _rest_pieces(Fraction(r.offset), Fraction(r.quarterLength), mt)
                if len(pieces) == 1:
                    continue
                c.remove(r)
                for o, q in pieces:
                    c.insert(_off(o), note.Rest(quarterLength=q))


def _fix_accidentals(measured) -> None:
    """Accidentals as a score has them: shown once per measure and pitch, cancelled by naturals."""
    from music21 import key, pitch

    ks = next(iter(measured.recurse().getElementsByClass(key.KeySignature)), None)
    for m in measured.getElementsByClass("Measure"):
        seen: dict[str, int] = {}
        for n in m.recurse().notes:
            for p in getattr(n, "pitches", ()):
                if not isinstance(p, pitch.Pitch) or n.isRest:
                    continue
                k = f"{p.step}{p.octave}"
                alter = int(p.alter)
                ks_alter = int(ks.accidentalByStep(p.step).alter) if ks and ks.accidentalByStep(p.step) else 0
                show = alter != seen.get(k, ks_alter)
                if p.accidental is None and show:
                    p.accidental = pitch.Accidental("natural")
                if p.accidental is not None:
                    p.accidental.displayStatus = show
                seen[k] = alter


def _drum_voice(hits, feet: bool, total: Fraction, min_len: Fraction, stem: str, mt: Meter):
    """One drum voice: the hits whose voices are (not) feet, each until the voice's next hit or the next beat."""
    from music21 import articulations, expressions, note, percussion, stream

    v = stream.Stream()
    mine = [(off, [n for n in e.notes if (n.pitch in D.FEET) == feet]) for off, e in hits]
    mine = [(off, ns) for off, ns in mine if ns]
    for k, (off, ns) in enumerate(mine):
        nxt = mine[k + 1][0] if k + 1 < len(mine) else total
        end = min(nxt, (math.floor(off / mt.beat) + 1) * mt.beat, total)
        ql = max(end - off, min(min_len, total - off))
        us = []
        for n in ns:
            pos, head = D.staff(n.pitch)
            u = note.Unpitched(displayName=pos)
            if head != "normal":
                u.notehead = head
            if n.level == "ghost":
                u.noteheadParenthesis = True
            us.append(u)
        el = us[0] if len(us) == 1 else percussion.PercussionChord(us)
        el.quarterLength = ql
        el.stemDirection = stem
        if any(n.level == "hard" for n in ns):
            el.articulations.append(articulations.Accent())
        rat = max(n.ratchet for n in ns)
        if rat > 1:
            trem = expressions.Tremolo()
            trem.numberOfMarks = min(3, rat - 1)
            el.expressions.append(trem)
        v.insert(_off(off), el)
    return v


def _drum_part(p: Part, total: Fraction, mt: Meter):
    """The percussion staff: hands (stems up) and feet (stems down) as two voices in each measure."""
    from music21 import clef, instrument, meter, stream

    seq = p.seq
    events = seq.sounding()
    reps = max(1, math.ceil(total / seq.length)) if seq.length > 0 else 1
    hits = [(r * seq.length + e.start, e) for r in range(reps) for e in events if r * seq.length + e.start < total]
    min_len = seq.grid.step if seq.grid else Fraction(1, 4)
    used = {n.pitch for _, e in hits for n in e.notes}
    voices = []
    for feet, stem in ((False, "up"), (True, "down")):
        if any((v in D.FEET) == feet for v in used):
            voices.append(_finish(_drum_voice(hits, feet, total, min_len, stem, mt), total, mt))
    if not voices:
        voices = [_finish(stream.Stream(), total, mt)]
    part = stream.Part()
    part.partName = p.title
    part.insert(0, instrument.Percussion())
    vmeasures = [list(vs.getElementsByClass("Measure")) for vs in voices]
    for mi in range(len(vmeasures[0])):
        m = stream.Measure(number=mi + 1)
        if mi == 0:
            m.insert(0, clef.PercussionClef())
            m.insert(0, meter.TimeSignature(str(mt)))
        for vi, ms in enumerate(vmeasures):
            if mi < len(ms):
                voice = stream.Voice(id=str(vi + 1))
                for el in ms[mi].notesAndRests:
                    voice.insert(el.offset, el)
                m.insert(0, voice)
        part.append(m)
    return part


def _score_meters(parts: list[Part]) -> tuple[list[Meter], Meter | None]:
    """The signature each part is written in, and the one they all got although theirs differ (None: their own).
    Bars are shared by all parts of a score, so they must be equally long."""
    own = [MT.of(p.seq) for p in parts]
    if len({m.bar for m in own}) <= 1:
        return own, None
    best = max(own, key=lambda m: (sum(1 for x in own if x == m),
                                   max(p.seq.length for p, x in zip(parts, own) if x == m)))
    return [m if m.bar == best.bar else best for m in own], best


# our chord suffixes (music.harmony) -> MusicXML's kinds; the text written is ours
KINDS = {"": "major", "m": "minor", "7": "dominant-seventh", "m7": "minor-seventh", "maj7": "major-seventh",
         "°": "diminished", "ø7": "half-diminished-seventh", "°7": "diminished-seventh", "+": "augmented",
         "sus4": "suspended-fourth", "m(maj7)": "minor-major-seventh", "6": "major-sixth", "sus2": "suspended-second",
         "7sus4": "suspended-fourth-seventh", "5": "power"}


def _m21_name(sp: tuple[str, int]) -> str:
    letter, alter = sp
    return letter + ("-" * -alter if alter < 0 else "#" * alter)


def chord_symbols(p: Part, total: Fraction) -> list[tuple[Fraction, str, object]]:
    """The part's chords as symbols over the staff: (offset, its name, a music21 ChordSymbol) where the written
    chord changes, and at the start of each pass of the loop. None for drums or a part without chords."""
    from music21 import harmony

    seq = p.seq
    if seq.kind == "drums" or seq.length <= 0:
        return []
    changes = HM.event_chords(seq)
    out = []
    for r in range(max(1, math.ceil(total / seq.length))):
        for start, c in changes:
            off = r * seq.length + start
            if off >= total or c.root is None or c.suffix not in KINDS:
                continue
            bass = c.bass_spelling(p.key)
            cs = harmony.ChordSymbol(root=_m21_name(c.root_spelling(p.key)), kind=KINDS[c.suffix],
                                     **({"bass": _m21_name(bass)} if bass else {}))
            cs.chordKindStr = c.suffix
            cs.writeAsChord = False
            out.append((off, c.name(p.key), cs))
    return out


def _add_symbols(measured, symbols) -> None:
    """Chord symbols into the measures (after the notes are cut and tied: a symbol is no note to them)."""
    measures = list(measured.getElementsByClass("Measure"))
    for off, _, cs in symbols:
        m = next((m for m in reversed(measures) if Fraction(m.offset) <= off), None)
        if m is not None:
            m.insert(_off(off - Fraction(m.offset)), cs)


def show_chords() -> bool:
    """Chord names over the staves of chords? (ostinato.settings; on by default)"""
    from .. import settings as S

    return S.get("chord_symbols")


def staff_names() -> bool:
    """Write each staff's name (the track and its instrument) at its start? (ostinato.settings; off by default)"""
    from .. import settings as S

    return S.get("staff_names")


def build_score(parts: list[Part], tempo: float | None = None, max_bars: int | None = None,
                names: bool | None = None, chords: bool | None = None):
    """-> (music21 Score, remarks for the caption); score.ostinato_bars = the number of bars. max_bars: cut after so
    many bars (None: the whole sequence; it wraps onto as many lines as it needs). names: write the part names at
    the staves' start (None: staff_names()). chords: the chord names over the staves of chords (None:
    show_chords())."""
    if names is None:
        names = staff_names()
    if chords is None:
        chords = show_chords()
    with LOCK:
        from music21 import metadata, stream

        total = max((p.seq.length for p in parts), default=Fraction(4))
        meters, common = _score_meters(parts)
        bar = meters[0].bar if meters else Fraction(4)
        if max_bars is not None:
            total = min(total, bar * max_bars)
        total = Fraction(math.ceil(total * 4), 4) or Fraction(4)
        score = stream.Score()
        score.metadata = metadata.Metadata()
        score.metadata.title = ""
        for p, mt in zip(parts, meters):
            if grand_staff(p):  # (a keyboard: two staves, braced)
                from music21 import layout

                upper = _finish(_melodic_part(_hand(p, True), total, "treble", p.seq), total, mt)
                lower = _finish(_melodic_part(_hand(p, False), total, "bass", p.seq), total, mt)
                if chords:
                    _add_symbols(upper, chord_symbols(p, total))
                score.insert(0, upper)
                score.insert(0, lower)
                if not names:
                    upper.partName = lower.partName = None
                score.insert(0, layout.StaffGroup([upper, lower], name=p.title if names else None, symbol="brace",
                                                  barTogether=True))
                continue
            part = _drum_part(p, total, mt) if p.seq.kind == "drums" else _finish(_melodic_part(p, total), total, mt)
            if chords and p.seq.kind != "drums":
                _add_symbols(part, chord_symbols(p, total))
            if not names:
                part.partName = None
            score.insert(0, part)
        sigs = ", ".join(dict.fromkeys(str(m) for m in meters)) or "4/4"
        quarters = " (quarter notes)" if any(m.unit != 4 for m in meters) else ""
        remarks = [f"Tempo {tempo:g} BPM{quarters}, {sigs}" if tempo else sigs]
        if common is not None:
            remarks[0] += f" (the score is in {common}; the tracks are " + ", ".join(
                f"{p.title.split(' ')[0] if p.title.startswith('T') else p.title} {MT.of(p.seq)}" for p in parts) + ")"
        for p in parts:
            g = p.seq.grid
            r = f"{p.title}: {float(p.seq.length):g} beats" + (f" ({g.steps} steps of {g.name or g.step})" if g else "")
            kc = key_caption(p.key) if p.seq.kind != "drums" else None
            if kc:
                r += f", {kc}"
            if p.seq.kind == "drums":
                voices = sorted({n.pitch for e in p.seq.sounding() for n in e.notes})
                if voices:
                    r += f". Staff positions: {D.legend(voices, p.drum_names)}"
            remarks.append(r)
        if max_bars is not None and any(p.seq.length > bar * max_bars for p in parts):
            remarks.append(f"(cut at {max_bars} bars)")
        score.ostinato_bars = math.ceil(total / bar)
        return score, remarks


def to_musicxml(score) -> str:
    with LOCK:
        from music21.musicxml.m21ToXml import GeneralObjectExporter

        return GeneralObjectExporter(score).parse().decode("utf-8")


def render_png(musicxml: str, bars: int = 1, width_px: int | None = None, scale: int = 45) -> list[bytes]:
    """MusicXML -> verovio SVG page(s) -> PNG bytes (white background). Width: about 380 px a bar plus the part
    names, at most 1500 px (then the systems wrap)."""
    import resvg_py

    with LOCK:
        return [bytes(resvg_py.svg_to_bytes(svg_string=_plain_accidentals(svg), background="white"))
                for svg in _render_svg(musicxml, bars, width_px, scale)]


# the music font's accidentals verovio writes in text (chord symbols: Ab, F#) -> plain characters
TEXT_ACCIDENTALS = {"": "𝄫", "": "♭", "": "♮", "": "♯",
                    "": "𝄪"}


def _plain_accidentals(svg: str) -> str:
    """The SVG's text accidentals in a text font: the PNG renderer reads no embedded font (a browser does)."""
    import re

    def plain(m):
        return f'<tspan font-size="{round(int(m.group(1)) * 0.5625)}px">{TEXT_ACCIDENTALS[m.group(2)]}</tspan>'

    return re.sub(r'<tspan font-family="Leipzig" font-size="(\d+)px">([-])</tspan>', plain, svg)


def render_svg(musicxml: str, bars: int = 1, width_px: int | None = None, scale: int = 45) -> list[str]:
    """MusicXML -> verovio SVG page(s) (for a browser: no background, scales with its box)."""
    with LOCK:
        return _render_svg(musicxml, bars, width_px, scale)


def render_svg_one(musicxml: str, bars: int = 1, width_px: int | None = None, scale: int = 45) -> str:
    """MusicXML -> one SVG: verovio's pages (a long sequence may need several) stacked, for a browser."""
    import re

    pages = render_svg(musicxml, bars, width_px, scale)
    if len(pages) == 1:
        return pages[0]

    def size(svg: str) -> tuple[float, float]:
        head = svg[svg.index("<svg"):]
        head = head[:head.index(">")]
        w = re.search(r'width="([\d.]+)', head)
        h = re.search(r'height="([\d.]+)', head)
        return float(w.group(1)) if w else 0.0, float(h.group(1)) if h else 0.0

    parts, y, width = [], 0.0, 0.0
    for svg in pages:
        body = re.sub(r"^\s*<\?xml[^>]*>", "", svg)
        w, h = size(body)
        parts.append(re.sub(r"^\s*<svg", f'<svg y="{y:g}"', body, count=1))
        y += h
        width = max(width, w)
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{width:g}px" height="{y:g}px" '
            f'viewBox="0 0 {width:g} {y:g}">' + "".join(parts) + "</svg>")


def _render_svg(musicxml: str, bars: int, width_px: int | None, scale: int) -> list[str]:
    import verovio

    if width_px is None:
        width_px = min(1500, 260 + 380 * max(1, bars))
    tk = verovio.toolkit()
    # verovio keeps its fonts per thread: the package points only the importing thread at them, so a toolkit made in
    # any other thread (every tool call in the device server) has none and refuses all music, without a log line
    tk.setResourcePath(os.path.join(os.path.dirname(verovio.__file__), "data"))
    tk.setOptions({"pageWidth": int(width_px * 100 / scale), "pageHeight": 60000, "adjustPageHeight": True,
                   "scale": scale, "pageMarginTop": 40, "pageMarginBottom": 40, "pageMarginLeft": 60,
                   "pageMarginRight": 60, "header": "none", "footer": "none", "breaks": "auto",
                   "spacingSystem": 12, "minLastJustification": 0})
    if not tk.loadData(musicxml):
        vlog = (tk.getLog() or "").strip().replace("\n", " | ")[:400]
        raise RuntimeError(f"verovio could not read the MusicXML ({len(musicxml)} chars; verovio: {vlog or 'no log'})")
    return [tk.renderToSVG(page) for page in range(1, tk.getPageCount() + 1)]
