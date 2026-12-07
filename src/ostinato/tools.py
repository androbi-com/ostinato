"""The generic MCP tools: on Ostinato's project (ostinato.project: tracks, their clips, scenes), whatever the device; those on the device itself
are registered according to the active backend's capabilities (a tool is offered only when the device can do it),
plus the backend's own extra tools. Device-independent: they work on ostinato.model through the session; nothing here
knows a firmware.

    the project:           ostinato_show_track, ostinato_show_all_tracks, ostinato_show_staff, ostinato_export_musicxml,
                           ostinato_track_data, ostinato_refresh, ostinato_changes, ostinato_set_signature,
                           ostinato_scales, ostinato_set_key, ostinato_mute_track, ostinato_set_level,
                           ostinato_set_tempo, ostinato_set_groove, the project, clips and scenes (ostinato_project ...),
                           ostinato_write_notes, ostinato_write_midi, ostinato_set_length, ostinato_clear_track,
                           ostinato_undo, ostinato_generators, ostinato_generate
    parameters:            ostinato_parameters
    sounds:                ostinato_instruments, ostinato_set_instrument
    transport:             ostinato_play
    + controls:            ostinato_generative_mode
The device server's own tools (ostinato_status, ostinato_connect, ostinato_disconnect, ostinato_list_midi_ports) are in device_server.
"""
from __future__ import annotations

import json
import logging
import time
from fractions import Fraction
from pathlib import Path
from typing import Literal

import anyio
from mcp.types import ToolAnnotations

from .model import Sequence, device_data
from .music import meter as MT
from .music import notes_io as NIO
from .music import scales as SC
from .music import views as V

log = logging.getLogger("ostinato.tools")

RO = ToolAnnotations(readOnlyHint=True, openWorldHint=False)
WRITE = ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=False, openWorldHint=False)
FILE = ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=False)


async def _run(fn, *a, **kw):
    return await anyio.to_thread.run_sync(lambda: fn(*a, **kw))


def register(mcp, session) -> list[str]:
    """Add the tools the session's backend supports to `mcp`. -> their names."""
    b = session.backend
    names: list[str] = []

    def tool(annotations=None):
        def deco(fn):
            mcp.add_tool(fn, name=fn.__name__, description=fn.__doc__, annotations=annotations)
            names.append(fn.__name__)
            return fn
        return deco

    def ready(track: int | None = None) -> str | None:
        e = session.not_ready()
        if e:
            return e
        if track is not None:
            n = len(session.tracks())
            if not 1 <= track <= n:
                return f"track must be 1..{n}"
        return None

    def head(track: int, seq: Sequence) -> str:
        ti = session.track_info(track)
        inst = session.instrument(track)
        return f"Track {track} ({seq.kind})" + (f": {inst}" if inst else "") + "\n" + V.pattern_line(seq)

    def drum_names(track: int) -> dict[int, str] | None:
        """The drum rows' names; with a drum map (an external sound): its keys' names, and what is on no key."""
        if b.writer is None:
            return None
        names = b.writer.limits(track).drum_voices
        lanes = getattr(b, "drum_lanes", lambda t: None)(track)
        if names is None or lanes is None:
            return names
        on = {x["pitch"]: x for x in lanes}
        return {p: (f"{n} · {on[p]['label']}" if on[p]["label"] else n) if p in on else f"{n} (not played)"
                for p, n in names.items()}

    def show(track: int, view: str = "grid", steps: int | None = None, refresh: bool = False) -> str:
        seq = session.read(track, refresh)
        key = session.key(track) if seq.kind != "drums" else None
        return head(track, seq) + "\n\n" + V.view(seq, view, key, steps, drum_names(track))

    # ------------------------------------------------------------------ reading
    if True:  # (Ostinato's sequence: whatever the device)
        @tool(RO)
        async def ostinato_show_track(track: int, view: Literal["grid", "list", "roll"] = "grid",
                                 steps: int | None = None) -> str:
            """Show a track's clip (the one it plays, or edits while stopped) as text. view: "grid" (compact: 16 steps a row; drums: a voice x step grid),
            "list" (one line per note / chord with every detail: length, muted, accent, slide, velocity, per-note
            level and ratchet, timing offset, and a device's own data about the step), "roll" (piano roll).
            steps: how many steps to show (default: the pattern's length)."""
            if (e := ready(track)):
                return e
            return await _run(show, track, view, steps)

        @tool(RO)
        async def ostinato_show_all_tracks(view: Literal["grid", "list", "roll"] = "grid") -> str:
            """Show the clip of every track (the ones they play; see ostinato_show_track for the views)."""
            if (e := ready()):
                return e
            return "\n\n".join([await _run(show, t.track, view) for t in session.tracks()])

        def score(track: int | None, max_bars: int | None):
            from .music import notation as N

            tracks = [track] if track else [t.track for t in session.tracks()
                                            if session.read(t.track).sounding()] or [1]
            parts = []
            for t in tracks:
                seq = session.read(t)
                inst = session.instrument(t)
                parts.append(N.Part(f"T{t} {inst}" if inst else f"Track {t}", seq,
                                    session.key(t) if seq.kind != "drums" else None, drum_names(t), inst))
            return N.build_score(parts, session.tempo(), None if max_bars is None else max(1, min(64, max_bars)))

        @tool(RO)
        async def ostinato_show_staff(track: int | None = None, max_bars: int | None = None) -> list:
            """Show sequences as music notation (an image). track: one track, or omit it for a score of every track
            with notes (each loops its own length, as they play). Ties become longer notes, chords are stacked;
            accents, slides, ghost notes and ratchets are marked; drums are a two-voice percussion staff; key
            signature and note spelling follow the track's key. The whole sequence, on as many lines as it needs;
            max_bars (1-64): only the first so many bars."""
            from mcp.server.mcpserver import Image

            from .music import notation as N

            if (e := ready(track)):
                return [e]
            try:
                sc, remarks = await _run(score, track, max_bars)
                xml = await _run(N.to_musicxml, sc)
                pngs = await _run(N.render_png, xml, sc.ostinato_bars)
            except Exception as ex:
                return [f"Could not render the staff: {ex!r}"]
            return ["\n".join(remarks), *[Image(data=p, format="png") for p in pngs]]

        @tool(FILE)
        async def ostinato_export_musicxml(track: int | None = None, path: str | None = None,
                                           max_bars: int | None = None) -> str:
            """Save sequences as a MusicXML file (MuseScore, Sibelius, Dorico...). track: one, or omit for every
            track with notes. path: the file (default: Documents/Ostinato/ostinato-<time>.musicxml). Writes a local file only.
            The whole sequence (max_bars: only the first so many bars)."""
            from .music import notation as N

            if (e := ready(track)):
                return e
            if path:
                out = Path(path).expanduser()
                if out.suffix.lower() not in (".musicxml", ".xml"):
                    out = out.with_suffix(".musicxml")
            else:
                out = Path.home() / "Documents" / "Ostinato" / (
                    "ostinato-" + time.strftime("%Y%m%d-%H%M%S") + (f"-track{track}" if track else "") + ".musicxml")
            try:
                sc, remarks = await _run(score, track, max_bars)
                xml = await _run(N.to_musicxml, sc)
                out.parent.mkdir(parents=True, exist_ok=True)
                out.write_text(xml, encoding="utf-8")
            except Exception as ex:
                return f"Could not export: {ex!r}"
            return f"Saved {out}\n" + "\n".join(remarks)

        @tool(RO)
        async def ostinato_track_data(track: int) -> dict:
            """A track's clip (the one it plays) as structured data (for analysis or transformation): its kind, length and grid,
            and per event its start and length (in beats and steps), notes (MIDI number, name spelled in the
            track's key, velocity, level, ratchet), accent, slide, muted, timing offset and a device's own data."""
            if (e := ready(track)):
                return {"error": e}
            seq = await _run(session.read, track)
            key = session.key(track) if seq.kind != "drums" else None
            nm = SC.namer(key)
            from .music import drums as D

            step = seq.grid.step if seq.grid else None
            evs = []
            for ev in sorted(seq.events, key=lambda x: x.start):
                d = {"start_beat": float(ev.start) + 1, "length_beats": float(ev.length)}
                if step:
                    d["step"] = int(ev.start / step) + 1
                    d["steps"] = float(ev.length / step)
                d["notes"] = [{"note": n.pitch, "name": D.name(n.pitch) if seq.kind == "drums" else nm(n.pitch),
                               **({"velocity": n.velocity} if n.velocity else {}),
                               **({"level": n.level} if n.level != "normal" else {}),
                               **({"ratchet": n.ratchet} if n.ratchet > 1 else {})} for n in ev.notes]
                for f in ("accent", "slide", "muted"):
                    if getattr(ev, f):
                        d[f] = True
                if ev.offset:
                    d["offset_beats"] = float(ev.offset)
                if device_data(ev):
                    d["device"] = device_data(ev)  # (a device's own data about the step, by device)
                evs.append(d)
            return {"track": track, "kind": seq.kind, "instrument": session.instrument(track),
                    "length_beats": float(seq.length),
                    "grid": {"steps": seq.grid.steps, "step_beats": float(seq.grid.step), "name": seq.grid.name}
                    if seq.grid else None,
                    "signature": str(seq.meter) if seq.meter else None,
                    "signature_setting": session.signature_setting(track),
                    "key": SC.key_name(key) if key else None,
                    **({"groove": (g := session.groove()) and
                        {"percents": g.percents, "step_beats": float(g.step)}}
                       if session.groove_supported() else {}),
                    "events": evs}

        @tool(RO)
        async def ostinato_refresh(track: int | None = None) -> str:
            """Re-read from the device: one track or every track (for changes the device does not report)."""
            if (e := ready(track)):
                return e
            tracks = [track] if track else [t.track for t in session.tracks()]
            for t in tracks:
                await _run(session.read, t, True)
            return "Refreshed.\n\n" + "\n\n".join([await _run(show, t) for t in tracks])

        @tool(RO)
        async def ostinato_changes(since_version: int = 0, limit: int = 50) -> dict:
            """What changed since a version (from a previous call): edits made on the device (steps, parameters,
            track selection, loads), and this session's writes, generative runs, undos. Use it to follow what the
            user does on the device."""
            evs = session.events_since(since_version)[-max(1, min(500, limit)):]
            return {"version": session.version,
                    "events": [{"version": e.version, "at": time.strftime("%H:%M:%S", time.localtime(e.at)),
                                "kind": e.kind, "track": e.track, "source": e.source, "text": e.text} for e in evs]}

        @tool(FILE)
        async def ostinato_set_signature(track: int | None = None, signature: str | None = None) -> str:
            """A track's time signature: how its steps are counted in staffs, bar lines and the text views (the notes and
            the playback do not change; the number of steps is ostinato_set_length's). Without signature: what
            every track (or this one) has.
            signature: "auto" (by the pattern's length in beats: threes are 3/4, fours 4/4) or 2/4, 3/4, 4/4, 5/4, 6/4,
              7/4, 3/8, 6/8, 7/8, 9/8, 12/8. 6/8 must be set: it is as long as 3/4, so auto never chooses it.
            Kept on this computer. With a fixed signature ostinato_write_notes rounds patterns up to whole bars."""
            if (e := ready(track)):
                return e

            def line(t: int) -> str:
                seq = session.read(t)
                auto = " (auto)" if session.signature_setting(t) == "auto" else ""
                steps = f", {seq.grid.steps} steps of {seq.grid.name}" if seq.grid else ""
                bars = float(seq.length / seq.meter.bar)
                return f"Track {t}: {seq.meter}{auto}{steps}, {bars:.4g} bar(s)"
            if signature is None:
                return "\n".join([await _run(line, t) for t in ([track] if track else [x.track for x in session.tracks()])])
            if track is None:
                return "Which track? (track is needed to set a signature)"
            try:
                before, _ = await _run(session.set_signature, track, signature)
            except ValueError as ex:
                return f"Not changed: {ex}"
            return (await _run(line, track)) + f" (was {before})."

    # ------------------------------------------------------------------ keys
    if True:  # (Ostinato's sequence: whatever the device)
        @tool(RO)
        async def ostinato_scales(track: int | None = None, list_scales: bool = False) -> str:
            """The key and scale of the tracks (the scale's notes spelled; the project's key, or the own key of
            the clip a track plays; a device's own settings such as quantise or chord mode), and which notes of the pattern fall
            outside the scale. track: one, or omit for all. list_scales: also every scale there is, with its notes
            (on a device with keys of its own: those it offers)."""
            if (e := ready(track)):
                return e

            def one(t: int) -> str:
                seq = session.read(t)
                inst = session.instrument(t)
                lines = [f"Track {t}" + (f" ({inst})" if inst else "")]
                if seq.kind == "drums":
                    return lines[0] + ": drums, no key"
                key = session.key(t)
                if key is not None:
                    lines.append(f"  Key: {SC.key_name(key)}" + (f" ({key.note})" if key.note else "")
                                 + ("" if key.scale == "chromatic" else f": {SC.scale_notes(key)}")
                                 + (" (its clip's own)" if session.own_key(t) else " (the project's)"))
                if b.keys is not None:
                    lines += ["  " + x for x in b.keys.describe(t).splitlines()]
                used = sorted({n.pitch for e in seq.sounding() for n in e.notes})
                if used:
                    nm = SC.namer(key)
                    lines.append("  Pattern notes: " + " ".join(nm(p) for p in used))
                    if key is not None and key.scale != "chromatic":
                        out = [p for p in used if not SC.in_scale(key, p)]
                        lines.append("  All in the scale" if not out else "  Outside the scale: "
                                     + " ".join(nm(p) for p in out) + " (the pattern keeps its notes when the scale "
                                     "changes)")
                else:
                    lines.append("  Pattern: no notes")
                return "\n".join(lines)

            tracks = [track] if track else [x.track for x in session.tracks()]
            text = f"The project's key: {SC.key_name(session.shared_key())}\n\n" + \
                "\n\n".join([await _run(one, t) for t in tracks])
            if list_scales:
                k0 = session.key(track) if track else session.shared_key()
                root = k0.root if k0 else 0
                offered = b.keys.offered_scales() if b.keys is not None else [(n, n) for n in SC.SCALES]
                rows = [f"Scales{' the device offers' if b.keys is not None else ''}, notes from "
                        f"{SC.NOTE_NAMES[root]}:"]
                from .model import Key

                for code, generic in offered:
                    k = Key(root, generic)
                    rows.append(f"  {code:<6} {generic:<26} {SC.intervals_text(SC.mask_of(generic)):<16} "
                                f"{SC.scale_notes(k)}")
                text += "\n\n" + "\n".join(rows)
            return text

        @tool(WRITE)
        async def ostinato_set_key(root: str | None = None, scale: str | None = None, track: int | None = None,
                                   shared: bool = False) -> str:
            """Set a key: the algorithms keep to it and staffs get its key signature; notes already there do not
            change. Without track: the project's key, which every clip has unless it has its own. With a track: the
            own key of the clip it plays (in force while it plays it), or shared=true for that clip to have the
            project's key again.
            root: "C", "F#", "Bb"...; scale: "major", "natural minor", "dorian"... ("chromatic": no key); either one
            alone keeps the other. A device with keys of its own gets them too."""
            if (e := ready(track)):
                return e
            if root is None and scale is None and not shared:
                return "Give a root and / or a scale (or, for a track, shared=true)."
            try:
                what, notes = await _run(session.set_key, track, root, scale, shared)
            except ValueError as ex:
                return f"Not changed: {ex}"
            return what[0].upper() + what[1:] + "." + "".join(f" Note: {n}." for n in notes)

    # ------------------------------------------------------------------ parameters
    if b.parameters is not None:
        @tool(RO)
        async def ostinato_parameters(track: int | None = None, only_changed: bool = False) -> str:
            """The device's parameters with names and values: a track's (sound, sequencer...) or, with track
            omitted, the global settings. only_changed: only those that differ from their defaults."""
            if (e := ready(track)):
                return e
            return await _run(b.parameters.parameters, track, only_changed)

    # ------------------------------------------------------------------ mixer
    if True:  # (Ostinato's sequence: whatever the device)
        @tool(WRITE)
        async def ostinato_mute_track(track: int, muted: bool = True) -> str:
            """Mute or unmute one track without changing its notes. muted: true mutes it, false unmutes it."""
            if (e := ready(track)):
                return e
            actual = await _run(session.set_track_muted, track, muted)
            lv = await _run(session.track_level, track)
            return f"Track {track} is {'muted' if actual else 'unmuted'} " +                 (f"({lv.inactive})." if lv.inactive else f"(level {lv.text}).")

        def mix_line(t: int) -> str:
            lv, pn = session.track_level(t), session.track_pan(t)
            if lv.inactive:
                return f"track {t}: {lv.inactive}" + (" (muted)" if session.track_muted(t) else "")
            return (f"track {t}: level {lv.text}" + (f", pan {pn.text}" if pn else "")
                    + (" (muted)" if session.track_muted(t) else ""))

        @tool(WRITE)
        async def ostinato_set_level(track: int | None = None, level: str | int | float | None = None,
                                     pan: str | int | float | None = None, relative: bool = False) -> str:
            """A track's volume (level) and stereo position (pan); with no level and no pan (or no track): the mix
            of every track, unchanged.

            level: "-12dB" (0dB is unity), "75%" (of the range), "off", or a number on the scale shown (the linked
              device's own, else Ostinato's: tenths of a dB). Where a device's level has no dB scale, use a percentage
              or a number (the device's instructions say).
            relative: change the level by that much instead ("+3dB", "-10%").
            pan: "center", "L30" / "R50" (percent toward one side), "left" / "right", or "-30%" / "+50%" (- = left).
            Clamped to the device's range; the reply gives the values before and after. Not undoable with
            ostinato_undo (set the old value again)."""
            if (e := ready(track)):
                return e
            if track is None or (level is None and pan is None):
                ts = [track] if track else [t.track for t in session.tracks()]
                return "Mix: " + "; ".join([await _run(mix_line, t) for t in ts])
            out = []
            try:
                if level is not None:
                    before, after = await _run(session.set_track_level, track, level, relative)
                    out.append(f"level {after.text} (was {before.text})")
                if pan is not None:
                    before, after = await _run(session.set_track_pan, track, pan)
                    out.append(f"pan {after.text} (was {before.text})")
            except ValueError as ex:
                return (f"Track {track}: " + "; ".join(out) + ". " if out else "") + f"Not changed: {ex}"
            return f"Track {track}: " + "; ".join(out) + "."

    # ------------------------------------------------------------------ sounds
    if b.sounds is not None:
        @tool(RO)
        async def ostinato_instruments(track: int | None = None) -> str:
            """The sounds (instruments) a track can be set to with ostinato_set_instrument, grouped (on a synth: by
            engine). track omitted: the list of every kind of track (synth tracks share theirs), with the current
            sound of each track."""
            if (e := ready(track)):
                return e
            tracks = session.tracks()
            if track is None:
                seen: dict[str, int] = {}
                for t in tracks:  # one list per kind of track
                    seen.setdefault(t.kind if t.kind == "drums" else "synth", t.track)
                wanted = list(seen.values())
            else:
                wanted = [track]
            out = ["Current: " + "; ".join(f"track {t.track}: {session.instrument(t.track) or '?'}" for t in tracks)]
            for t in wanted:
                try:
                    choices = await _run(session.sounds, t)
                except ValueError as ex:
                    out.append(f"\nTrack {t}: {ex}")
                    continue
                groups: dict[str, list[str]] = {}
                for g, n in choices:
                    groups.setdefault(g, []).append(n)
                kind = "drums" if session.track_info(t).kind == "drums" else "synth"
                who = (f"Track {t}" if track is not None else
                       ("The drum track" if kind == "drums" else
                        "Synth tracks " + ", ".join(str(x.track) for x in tracks if x.kind != "drums")))
                out.append(f"\n{who} ({len(choices)} sounds):")
                out += [f"  {g}: {', '.join(ns)}" for g, ns in groups.items()]
            return "\n".join(out)

        @tool(WRITE)
        async def ostinato_set_instrument(track: int, instrument: str, group: str | None = None) -> str:
            """Set a track's sound (instrument): a name from ostinato_instruments, e.g. "RHODES", "DIGITAL / RHODES"
            (engine / preset) or, on the drum track, a kit ("LATIN"). group: the engine, when the name is in
            several. Changes the sound only (the notes, mix and key stay). Not undoable
            with ostinato_undo: the reply names the previous sound, set it again to go back."""
            if (e := ready(track)):
                return e
            try:
                before, now = await _run(session.set_sound, track, instrument, group)
            except ValueError as ex:
                return f"Sound not changed: {ex}"
            return f"Track {track} is now {now}" + (f" (was {before})." if before else ".")

    # ------------------------------------------------------------------ playback
    if b.transport is not None:
        @tool(WRITE)
        async def ostinato_play(action: Literal["play", "stop", "toggle", "status"] = "play") -> str:
            """Start or stop the device's playback (as its PLAY button): "play", "stop", "toggle", or "status"
            (only say whether it plays). Some firmware cannot be driven from here (the device's instructions say)."""
            if (e := ready()):
                return e
            if action == "status":
                p = session.playing()
                d = b.transport.details() if b.transport.available() else {}
                return ("Not known (this firmware does not report it)." if p is None else
                        ("Playing" if p else "Stopped") + (" (song mode)" if d.get("song_mode") else "") + ".")
            try:
                now = await _run(session.set_playing, action)
            except (ValueError, RuntimeError) as ex:
                return f"Not changed: {ex}"
            return "Playing." if now else "Stopped."

    if True:  # (Ostinato's sequence: whatever the device)
        @tool(WRITE)
        async def ostinato_set_tempo(bpm: float | None = None, relative: bool = False) -> str:
            """Set the device's tempo in BPM (120), or with relative=true change it by that much (5, -10). Without
            bpm: say the tempo and its range. Works while playing. A tempo outside the device's range is clamped, and
            rounded to what the device can hold: the answer says what it took."""
            if (e := ready()):
                return e
            r = session.tempo_range()
            rng = f"range {r[0]:g}..{r[1]:g} BPM" if r else "cannot be set from here"
            if bpm is None:
                now = session.tempo()
                text = (f"Tempo {now:g} BPM" if now is not None else "Tempo not known") + f" ({rng})."
            else:
                try:
                    before, after = await _run(session.set_tempo, bpm, relative)
                except (ValueError, RuntimeError) as ex:
                    return f"Not changed: {ex}"
                asked = bpm + before if relative else bpm
                text = (f"Tempo {after:g} BPM" + (f" (was {before:g})" if before is not None else "") + "."
                        + (f" Asked for {asked:g}; {rng}." if after != asked else ""))
            note = session.tempo_note()
            return text + (f" Note: {note}." if note else "")

    # ------------------------------------------------------------------ groove
    if True:  # (Ostinato's sequence: whatever the device)
        @tool(WRITE)
        async def ostinato_set_groove(percents: list[float] | None = None,
                                      straight: bool = False, apply_to: str | list[int] | None = None,
                                      remove: bool = False, preset: str | None = None, swing: float | None = None,
                                      save_as: str | None = None, delete_preset: str | None = None,
                                      track: int | None = None, offset: float | None = None,
                                      mode: str | None = None, pool: str | int | None = None,
                                      pool_add: str | None = None, pool_remove: str | int | None = None,
                                      assign: str | int | None = None,
                                      bypass: bool | None = None, reset: bool = False) -> str:
            """The groove: per step, how late (+) or early (-) it is played, in % of a step (with 1/16 steps, +10 is a
            tenth of a sixteenth late). Two modes (mode=): "one", one groove for all (described first), and
            "per_track", per-track grooves (below). In mode "one" there is one groove. Its steps can be set only while every track has the
            same step length (ostinato_set_length), and its length (2 steps or more) must divide every track's length
            (64 and 32 steps: 2 to 32): else it is refused. The list repeats over the pattern ([0, 15]: swung
            sixteenths). In steps, not milliseconds: it follows the tempo. Ostinato keeps it exactly and writes it
            into the steps' timing offsets on the device, rounded as finely as the device plays them; the notes and
            their own timing offsets do not change (what the tools show is without the groove).
            Which tracks play it: "all" (a new groove starts so; possible only while every track's length fits) or
            chosen tracks, e.g. [1, 4] (each only while its length fits: the groove's step length and a multiple of
            its steps). Changing a track's length switches "all" off (the tracks that still fit keep
            the groove) and takes it off a track that no longer fits; nothing is switched back on by itself.
            percents: e.g. [0, 10.4, -16, -16]; each within -50 ..< +50, kept exactly as given.
            straight=true: every step of the groove to 0% (as many steps as before; the tracks that play it stay).
              To stop the groove on tracks but keep its steps, use apply_to.
            apply_to: "all", or the list of tracks to play it (the others play straight).
            remove=true: delete the groove itself (its steps are lost; always possible).
            preset="custom": keep the steps, but as a custom groove (no longer the preset's).
            swing: a drum machine's swing, in % of a step: every second step that much late, the others on time (its
              length stays; a new groove has 2 steps). Only while the groove is a pure swing (or straight).
            mode: "one" or "per_track". Each mode keeps its own setup; the first switch to "per_track" puts the one
              groove into the pool, played by the tracks that played it.
            Per-track grooves: each track plays a measured preset as it is (where it goes onto the track), a groove
              of the pool (the user's grooves, changeable), or none (straight). A pool groove changed changes on every
              track that plays it.
            pool_add: a copy of a preset (by name; a measured one to change it) into the pool, or "" for a straight
              one of 2 steps (named "Groove").
            pool_remove: a groove out of the pool, by its title or id (its tracks play straight).
            pool: the pool's groove (title or id) that percents, straight, preset (its steps from a preset), swing,
              save_as and remove (every step to 0) work on, instead of the one groove. Its length must divide the
              lengths of the tracks that play it, e.g. 32 sixteenths for a two-bar clave cycle.
            assign: with track, what it plays: a pool groove (title or id), or a measured preset (name or label);
              "" or "none": straight. Only where it fits the track (the step length, a length dividing the track's).
            offset: with track, the whole track late (+, laid back) or early (-, pushed), in % of a sixteenth
              (-50..+48; 1 ms at 100 BPM is 0.67%), in either mode.
            reset=true: every groove away (the one groove, the pool and the tracks' push / lay back); every track
              plays straight (the user's presets stay; the mode too).
            bypass: true plays every track straight for now (the groove, its tracks and the tracks' feels are
              kept), false brings them back: to compare a groove with straight.
            save_as: save the groove as a preset of the user's under this name (listed with the shipped ones; the
              groove is that preset from then on). delete_preset: delete one of the user's presets (by its name).
            preset: a feel measured in recordings (see GROOVES.md), fitted to the tracks' step length: "samba",
              "jazz_swing_medium", "jazz_swing_fast" (both on 1/8 steps), "breakbeat_swing", "breakbeat_swing_late2"
              (a bar of 1/16 steps), "viennese_waltz" (1/4 or
              1/8 steps), "jembe_manjanin" (8T steps), "jembe_woloso"; per instrument, each as one track's
              groove (two bars of 1/16 steps, 2:3 son clave, the bell straight): "son_salsa_bass",
              "son_salsa_piano"; samba per frequency band, each as one track's groove (per_track): "samba_low" (surdo),
              "samba_mid" (pandeiro, cavaquinho), "samba_high" (shaker, tamborim). Same conditions as percents.
            Without any of them: the groove, which tracks play it, the presets that go onto the tracks now, and what
            can be changed now."""
            if (e := ready()):
                return e
            if not await _run(session.groove_supported):
                return "This device cannot play timing offsets, so it cannot play a groove."

            def now() -> str:
                if session.groove_mode() == "pool":
                    return pooled()
                g = session.groove()
                if g is None:
                    _, why = session.groove_grid()
                    return " ".join(["Groove: straight (no groove)." + (f" One cannot be set now: {why}." if why else ""),
                                     *feels()])
                use, grids, playing = session.groove_use(), session.grids(), session.groove_tracks()
                off = ["Grooves are OFF for now (bypass): every track plays straight; what follows is kept."] \
                    if session.groove_bypassed() else []
                lines = off + ["Groove: " + g.text() + ".",
                         "Applied to: " + ("all tracks" if use.all else
                                           ", ".join(f"track {t}" for t in use.tracks) or "no track")
                         + "; heard on " + (", ".join(f"track {t}" for t in playing) or "no track") + "."]
                fit = [t for t, gr in grids.items() if g.fits(gr)]
                lines.append("Tracks whose length fits it: " + (", ".join(map(str, fit)) or "none")
                             + ("; all tracks can take it" if g.fits_all(list(grids.values())) else "") + ".")
                _, why = session.groove_grid()
                if why:
                    lines.append(f"Its steps cannot be changed now: {why}.")
                from .music import grooves as GR

                if (p := GR.by_name().get(g.name)) is not None:
                    lines.append(f"It is the preset {p.label!r} ({p.source}).")
                else:
                    lines.append("It is a custom groove (not a preset).")
                lines += feels()
                return "\n".join(lines)

            def feels() -> list[str]:
                return [f"Track {t}: {'laid back' if f.offset > 0 else 'pushed'} {abs(f.offset) * 100 / 64:.1f}% of a "
                        "sixteenth." for t, f in sorted(session.track_feels().items())]

            def pooled() -> str:
                from .music import grooves as GR

                lines = ["Grooves are OFF for now (bypass): every track plays straight; what follows is kept."] \
                    if session.groove_bypassed() else []
                lines.append("Mode: per-track grooves (each track plays a groove of the pool, or none).")
                pool, assign, grids = session.groove_pool(), session.groove_assign(), session.grids()
                for t, a in sorted(assign.items()):
                    if isinstance(a, str) and (p := GR.by_name().get(a)) is not None:
                        lines.append(f"Track {t} plays the measured preset {p.label!r} ({a}).")
                for e in pool:
                    p = GR.by_name().get(e.groove.name)
                    users = [t for t, i in assign.items() if i == e.id]
                    lines.append(f"Pool groove {e.id} {e.title!r}: {e.groove.text()}"
                                 + (f" (the preset {p.label!r})" if p else " (custom)")
                                 + "; played by " + (", ".join(f"track {t}" for t in sorted(users)) or "no track")
                                 + "; fits " + (", ".join(f"track {t}" for t, gr in grids.items()
                                                          if e.groove.fits(gr)) or "no track") + ".")
                if not pool:
                    lines.append("The pool is empty: pool_add puts a preset (or a straight groove) into it.")
                straight = [t for t in grids if t not in assign]
                if straight:
                    lines.append("Straight: " + ", ".join(f"track {t}" for t in straight) + ".")
                return "\n".join(lines + feels())

            def presets() -> str:
                ps = session.groove_presets()
                ok = [f"{p.name} ({p.label}: {p.description})" for p, fits, _ in ps if fits]
                every = [f"{p.name}: {compat}" for p, _, compat in ps]
                return (("Presets for the tracks now: " + "; ".join(ok) + "." if ok else
                         "No preset goes onto the tracks now.")
                        + " Each preset goes onto (step length, pattern length): " + " | ".join(every) + ".")
            if percents is None and not straight and apply_to is None and not remove and preset is None and \
                    swing is None and not save_as and not delete_preset and offset is None and mode is None and \
                    pool is None and pool_add is None and pool_remove is None and assign is None and bypass is None \
                    and not reset:
                return "\n".join([await _run(now), await _run(presets)])
            out = []
            try:
                if reset:
                    await _run(session.reset_grooves)
                    return "Grooves reset: no groove, no track feel; every track plays straight."
                if bypass is not None:
                    on = await _run(session.set_groove_bypass, bypass)
                    out.append("Grooves off: every track plays straight (all kept)." if on else "Grooves on again.")
                if mode is not None:
                    m = await _run(session.set_groove_mode, mode)
                    out.append("Mode: " + ("one groove for all." if m == "one" else "per-track grooves."))
                if pool_add is not None:
                    e = await _run(session.pool_add, pool_add or None)
                    out.append(f"Into the pool: {e.title!r} (id {e.id}).")
                if pool_remove is not None:
                    e = await _run(session.pool_remove, pool_remove)
                    out.append(f"Out of the pool: {e.title!r}.")
                if track is not None and offset is not None:
                    await _run(session.set_track_feel, track, Fraction(repr(float(offset))) * 64 / 100)
                    out.append(f"Track {track}: push / lay back set.")
                if track is not None and assign is not None:
                    a = None if str(assign).strip().lower() in ("", "none", "straight") else assign
                    try:  # (a groove of the pool, or else a measured preset)
                        what = await _run(session.assign_groove, track, a)
                    except ValueError as ex:
                        if a is None or "no groove" not in str(ex):
                            raise
                        what = await _run(session.assign_groove, track, None, str(a))
                    out.append(f"Track {track} plays " + (repr(what) if what else "straight") + ".")
                target = None if pool is None else (await _run(session.find_pool, pool)).id  # (None: the one)
                if delete_preset:
                    out.append(f"Preset {await _run(session.delete_groove_preset, delete_preset)!r} deleted.")
                if swing is not None:
                    await _run(session.set_groove_swing, swing, "server", target)
                if straight and not remove:
                    after = await _run(session.set_groove_straight, "server", target)
                    out.append("Groove: every step at 0%." if after else "There is no groove.")
                elif preset is not None and preset.strip().lower() == "custom" and not remove:
                    await _run(session.set_groove_custom, "server", target)
                elif preset is not None and not remove:
                    before, after = await _run(session.set_groove_preset, preset, "server", target)
                    out.append(f"Groove set from the preset; was {before.text() if before else 'straight'}.")
                elif remove or percents is not None:
                    before, after = await _run(session.set_groove, None if remove else percents, 64,
                                               "server", target)
                    text = "Groove: " + (after.text() if after else "straight (no groove)")
                    out.append(text + f"; was {before.text() if before else 'straight'}.")
                if apply_to is not None and not remove:
                    if isinstance(apply_to, str) and apply_to.strip().lower() == "all":
                        await _run(session.set_groove_use, True)
                    elif isinstance(apply_to, list):
                        tr = [x.track for x in session.tracks()]
                        await _run(session.set_groove_use, False, {t: t in apply_to for t in tr})
                    else:
                        return 'apply_to: "all" or a list of tracks, e.g. [1, 4]'
                if save_as:
                    await _run(session.save_groove_preset, save_as, "server", target)
                    out.append(f"Saved as the preset {save_as!r}.")
            except (ValueError, RuntimeError) as ex:
                return "\n".join(out + [f"Not changed: {ex}."])
            return "\n".join(out + [await _run(now)])

    # ------------------------------------------------------------------ transfer
    if True:  # (Ostinato's sequence and the device)
        @tool(WRITE)
        async def ostinato_transfer(action: Literal["status", "send", "take", "restore", "tracks"] = "status",
                                    name: str | None = None, tracks: list[int] | None = None) -> str:
            """Ostinato's project and the device. Ostinato holds the project; the device plays the clips its tracks
            play. While linked, every change is written to the device at once; the link waits where a clip does not
            fit the device
            (its limits: steps, step lengths, notes on a step), where the device is not ready, or where a device that
            can be read holds something else. action: "status" (the device, the link, and per track whether it
            fits and how far the device rounds the timing), "send" (what the tracks play onto the device: what it
            held is replaced; linked), "take" (the device's patterns into the clips the tracks play: what they held
            is replaced, undo per track; linked; only a device that can be read), "restore" with name (the exact
            copy of the device, from a file: an export of the project (ostinato_save_scene with a file path and exact), back
            onto it byte for byte, then taken; the song must be stopped), "tracks" (a
            device with tracks of its own, e.g. the FM-1 with three melodic tracks and one drum track: which tracks
            of the project it plays; tracks: their numbers, at most as many of each kind as it has; none: the
            default, the first melodic tracks and the first drum track)."""
            from . import states as ST

            try:
                if action == "send":
                    out = await _run(session.send_to_device)
                elif action == "take":
                    out = await _run(session.take_from_device)
                elif action == "restore":
                    if not name:
                        return "restore needs the file (an export of the project) with the device's exact copy"
                    out = "; ".join(await _run(session.restore_exact, name))
                elif action == "tracks":
                    out = await _run(session.set_device_tracks, tracks)
                else:
                    out = None
            except (ST.StateError, ValueError, RuntimeError) as ex:
                return f"Not done: {ex}"
            r = await _run(session.transfer_report)
            dv = r["device"]
            lines = ([out] if out else []) + [
                f"Device: {dv['title']} ({dv['firmware'] or '?'})" + ("" if dv["ready"] else f", not ready: {dv['why_not']}")
                + "; " + ("gives its edits back" if dv["feedback"] else "plays what it is given (gives nothing back)"),
                "Link: " + {"on": "on (changes are written at once)", "waits": f"waits: {r['why']}",
                            "off": f"off: {r['why']}"}.get(r["link"], r["link"])]
            ch = r.get("choice")
            if ch:
                lines.append(f"The device has {ch['max']['melodic']} melodic and {ch['max']['drums']} drum track(s); "
                             "it plays " + (", ".join(f"track {o} (on its track {d})" for o, d in ch["map"].items())
                                            or "none of the project's tracks")
                             + (" (the default)" if ch["default"] else " (chosen)") + "; action tracks chooses them")
            for t in r["tracks"]:
                lim = t["limits"]
                lines.append(f"  track {t['track']} ({t['kind']}): {t['steps']} x {t['grid']}"
                             + (f"; {t['fits']}" if t["fits"] else "; fits" if lim else "; not played on this device")
                             + (f" (the device takes {lim['max_steps']} steps, {lim['max_notes']} notes a step)" if lim else "")
                             + (f"; timing rounded by up to {t['timing']}% of a step" if t["timing"] else ""))
            if r["backups"]:
                lines.append("Files with this device's exact copy: " + ", ".join(r["backups"]))
            return "\n".join(lines)

    # ------------------------------------------------------------------ the project: tracks, clips, scenes
    if True:  # (Ostinato's sequence: whatever the device)
        from . import states as ST

        @tool(RO)
        async def ostinato_project() -> str:
            """The project in use: its tracks, each with clips of its own (patterns; one of them active: the one it
            plays and the other tools edit), and its scenes (a row of the page's grid: at most one clip of each
            track, started together; the current one: the one started last); and the other projects. See
            ostinato_clips (a track's clips), ostinato_scene_clip (a scene's clip in a track), ostinato_start_scene,
            ostinato_new_scene, ostinato_open_project, ostinato_new_project, ostinato_save_project_as."""
            from . import projects as PJ

            info = await _run(session.project_info)
            lines = [f"Project {info['name']!r} ({PJ.project_dir(info['name'])}), current scene: "
                     f"{info['sequence']!r}", "Scenes: " + ", ".join(
                         f"{n} (current)" if n == info["sequence"] else n for n in info["sequences"]),
                     *[f"Track {t['track']}: " + ("stopped" if t["stopped"] else f"plays {t['active']!r}")
                       + "; its clips: " + ", ".join(t["sequences"]) for t in info["tracks"]],
                     "Other projects: " + (", ".join(n for n in info["projects"] if n != info["name"]) or "none")]
            return "\n".join(lines)

        @tool(WRITE)
        async def ostinato_open_project(name: str) -> str:
            """Use another project: its tracks play what they played when it was left (the project left is kept)."""
            from . import projects as PJ

            try:
                out = await _run(session.open_project, name)
            except (PJ.ProjectError, ST.StateError, ValueError) as ex:
                return f"Not opened: {ex}"
            return "\n".join(out)

        @tool(WRITE)
        async def ostinato_new_project(name: str | None = None) -> str:
            """A new, empty project (one melodic track, one scene); it becomes the project in use (the project left
            is kept). name: default "Project <n>"."""
            from . import projects as PJ

            try:
                out = await _run(session.new_project, name)
            except (PJ.ProjectError, ST.StateError, ValueError) as ex:
                return f"Not created: {ex}"
            return "\n".join(out)

        @tool(WRITE)
        async def ostinato_save_project_as(name: str | None = None, scenes: list[str] | None = None) -> str:
            """The project in use as a new project, which becomes the project in use (the one left is kept as it
            is). scenes: only these scenes (by name; default all), with only the clips they start; tracks that none
            of them plays go (e.g. to make several projects of one that holds several songs). name: default
            "<project> copy <n>"."""
            from . import projects as PJ

            try:
                out = await _run(session.save_project_as, name, scenes)
            except (PJ.ProjectError, ST.StateError, ValueError) as ex:
                return f"Not saved: {ex}"
            return "\n".join(out)

        @tool(WRITE)
        async def ostinato_add_track(kind: Literal["melodic", "drums"] = "melodic") -> str:
            """Add a track at the end of the project (a project has 1 to 256 tracks), with one empty clip: melodic (a
            piano to start with) or drums (the standard kit)."""
            try:
                n = await _run(session.add_track, kind)
            except ValueError as ex:
                return f"Not added: {ex}"
            return f"Track {n} added ({kind}); the project has {len(session.project.tracks)} tracks."

        @tool(WRITE)
        async def ostinato_remove_track(track: int) -> str:
            """Remove a track from the project: its clips, sound, mix, key and groove go; the tracks after
            it move up one (track 5 becomes track 4...), with all that is theirs. Not the last track; not while the
            generative mode is armed. Undo does not bring it back."""
            try:
                return await _run(session.remove_track, track)
            except ValueError as ex:
                return f"Not removed: {ex}"

        @tool(WRITE)
        async def ostinato_clips(track: int,
                                 action: Literal["list", "play", "stop", "new", "duplicate", "rename", "delete",
                                                 "move"] = "list",
                                 name: str | None = None, new: str | None = None, to: int | None = None) -> str:
            """A track's clips (its patterns: a column of the page's grid, as in Ableton's session view, a clip in a
            cell of its own, one per scene at most): a track has one or more, in the order of their rows, and plays
            one of them, its active one, which the other tools (ostinato_write_notes,
            ostinato_generate, ostinato_show_track...) edit and show; its sound, mix, key and groove stay whatever it
            plays. action: "list"; "play" with name (it becomes the active one; while nothing plays, the playback
            starts (the setting launch_starts_playback); while playing, from the switch on:
            the end of the track's own pattern; the other tracks go on); "stop" (it plays none; the active one is
            still the one edited; "play" starts it again); "new" (an empty one, as long as the active one; name
            optional) or "duplicate" (a copy of the active one): it goes into a free cell of the track's column (the
            current scene's, else the next free one, else a new scene) and becomes the active one; "rename" name to
            new; "delete" name (not the only one; its cell is empty then: its scene stops the track; the active one:
            the track stops); "move" name to row `to` (1-based: a scene), changing places with the clip there. A
            scene starts the clips of its row together: ostinato_start_scene; a cell: ostinato_scene_clip."""
            try:
                if action == "play":
                    out = await _run(session.play_sequence, track, name or "")
                    out += [x for x in [await _run(session.launch_playback)] if x]
                elif action == "stop":
                    out = await _run(session.stop_track, track)
                elif action in ("new", "duplicate"):
                    out = await _run(session.new_track_sequence, track, name, action == "duplicate")
                elif action == "rename":
                    out = [await _run(session.rename_track_sequence, track, name or "", new or "")]
                elif action == "delete":
                    out = await _run(session.delete_track_sequence, track, name or "")
                elif action == "move":
                    out = [await _run(session.move_track_sequence, track, name or "", int(to or 0))]
                else:
                    out = []
            except ValueError as ex:
                return f"Not done: {ex}"
            t = session.project.track(track)
            lines = out + [f"Track {track} " + ("is stopped" if t.stopped else f"plays {t.clip.name!r}")
                           + "; its clips: " + ", ".join(
                               f"{c.name} ({len(c.seq.sounding())} notes, {c.seq.grid.steps if c.seq.grid else '?'} "
                               f"steps{', ' + c.signature if c.signature else ''})" for c in t.clips)]
            return "\n".join(lines)

        @tool(WRITE)
        async def ostinato_move_track(track: int, to: int) -> str:
            """Move a track to another place in the project (e.g. the drums from 3 to 4): it becomes track
            `to` with all that is its own (clips, sound, mix, key, groove, undo); the tracks between move one place
            to make room. Not while the generative mode is armed."""
            try:
                return await _run(session.move_track, track, to)
            except ValueError as ex:
                return f"Not moved: {ex}"

        @tool(WRITE)
        async def ostinato_new_scene(name: str | None = None, empty: bool = False) -> str:
            """A new scene of the project in use: a new, empty clip in every track (the tracks' sounds and mix stay),
            started; or (empty) a scene that starts no clip yet (it stops every track; fill it with
            ostinato_scene_clip), not started. name: default "Scene <n>"."""
            from . import projects as PJ

            try:
                if empty:
                    return await _run(session.new_empty_scene, name)
                out = await _run(session.new_sequence, name)
            except (PJ.ProjectError, ST.StateError, ValueError) as ex:
                return f"Not created: {ex}"
            return "\n".join(out)

        @tool(WRITE)
        async def ostinato_move_scene(name: str, to: int) -> str:
            """Move a scene of the project in use to another place in its order (to: 1-based: its row in the page's
            grid; a MIDI controller's scene buttons 1-8 start the first eight); the ones between move one place."""
            from . import projects as PJ

            try:
                return await _run(session.move_sequence, name, to)
            except (PJ.ProjectError, ValueError) as ex:
                return f"Not moved: {ex}"

        @tool(WRITE)
        async def ostinato_rename_scene(name: str, new: str) -> str:
            """Rename a scene of the project in use (a row of the page's grid)."""
            try:
                return await _run(session.rename_sequence, name, new)
            except (ST.StateError, ValueError) as ex:
                return f"Not renamed: {ex}"

        @tool(WRITE)
        async def ostinato_scene_clip(scene: str, track: int,
                                      action: Literal["new", "clear", "paste", "delete"],
                                      clip: str | None = None, from_track: int | None = None) -> str:
            """A cell of the page's grid (row: scene `scene`; column: a track): it holds one of the track's clips,
            or is empty (the scene stops the track); a clip is in one cell only. action: "new" (a new empty clip, in
            an empty cell; clip: its name, optional); "clear" (the cell's clip loses its notes; the length stays);
            "paste" clip of from_track (a copy of it: into the cell's clip, or a new one in an empty cell; a drum
            track's only into a drum track); "delete" (the cell's clip goes; not a track's only one). Undo
            (ostinato_undo) is each clip's own."""
            try:
                if action == "paste" and not from_track:
                    from_track = track
                out = await _run(session.cell, scene, track, action, clip, from_track, clip)
            except (ST.StateError, ValueError) as ex:
                return f"Not done: {ex}"
            return "\n".join(out)

        @tool(FILE)
        async def ostinato_save_scene(name: str | None = None, note: str | None = None, exact: bool = False,
                                      overwrite: bool = False) -> str:
            """The project is kept as it changes. This keeps what the tracks play now as a scene of it (a row of
            copies of the clips they play, which they play and the tools edit from now on: a clip is in one row
            only). name: none: nothing to do if they play the current scene's clips, else a new scene under it;
            another name: a new scene of that name (overwrite: replace that scene's clips); or a file path (.json): an
            export of the whole project, anywhere (exact: with the device's own copy of its project, byte for byte,
            where the device can give one). note: a description. overwrite: replace a scene or file of that name."""
            if not name:
                overwrite = True
            try:
                s, warnings = await _run(session.save_state, name, note, exact, overwrite)
            except (ST.StateError, ValueError, OSError) as ex:
                return f"Not saved: {ex}"
            return "Saved.\n" + s.summary() + "".join(f"\nnote: {w}" for w in warnings)

        @tool(RO)
        async def ostinato_list_scenes() -> str:
            """The scenes of the project in use, in their order (the page grid's rows): name, note, the clip of each
            track it starts (or a stop); which one is current."""
            from . import projects as PJ

            xs = await _run(ST.list_states, session.project)
            cur = session.project.scene
            name = session.project.name or PJ.current()
            if not xs:
                return f"No scenes yet in the project {name!r}."
            lines = [f"Scenes of the project {name!r} ({ST.states_dir()}), current: {cur!r}:"]
            for x in xs:
                lines.append(f"- {x['name']}" + (f": {x['note']}" if x["note"] else "") + "\n    tracks "
                             + "; ".join(x["tracks"]))
            loaded = session.loaded
            return "\n".join(lines) + (f"\n\nLast started: {loaded.name!r}" if loaded else "")

        @tool(WRITE)
        async def ostinato_start_scene(name: str) -> str:
            """Start a scene of the project in use (a name from ostinato_list_scenes): its tracks play its clips,
            which the other tools then edit (a track whose cell is empty stops); while nothing
            plays, the playback starts (the setting launch_starts_playback); the tracks' sounds and mix, the tempo, keys and
            grooves stay. A file path (an export, or a sequence file of before): what it plays is taken into the
            project as a new scene first. While playing, it starts at the switch (Settings: sequence_switch). It is
            played on the device as far as it fits: where it does not (e.g. more steps than the device has), the
            device keeps what it had and the link waits."""
            try:
                out = await _run(session.load_state, name)
                out += [x for x in [await _run(session.launch_playback)] if x]
            except (ST.StateError, ValueError) as ex:
                return f"Not started: {ex}"
            return "Started.\n" + "\n".join(f"  {x}" for x in out) + "\n\n" + session.loaded.summary()

        @tool(RO)
        async def ostinato_show_scene(name: str | None = None, track: int | None = None,
                                      view: Literal["grid", "list", "roll"] = "grid") -> str:
            """Show the notes of a scene's clips (name, default the one started last) or of a file, one track or all
            (views as ostinato_show_track), and how it differs from what plays now. Nothing is started."""
            try:
                s = await _run(ST.read, name, session.project) if name else session.loaded
            except ST.StateError as ex:
                return f"Not read: {ex}"
            if s is None:
                return "No scene is started: give its name."
            ts = [track] if track else sorted(s.sequences)
            out = [s.summary(), "Compared with what plays now:\n" + "\n".join(
                "  " + x for x in await _run(session.compare_state, name))]
            keys = s.keys or {}
            for t in ts:
                seq = s.sequences.get(t)
                if seq is None:
                    out.append(f"Track {t}: no clip in {s.name!r}")
                    continue
                kt = (keys.get("tracks") or {}).get(str(t)) or keys.get("shared")
                key = None
                if seq.kind != "drums" and isinstance(kt, list) and len(kt) == 2:
                    from .model import Key

                    key = Key(int(kt[0]), str(kt[1]))
                out.append(f"Track {t} ({seq.kind}) in {s.name!r}: {s.project.track(t).sound or ''}\n"
                           + V.pattern_line(seq) + "\n\n" + V.view(seq, view, key, None,
                                                                    drum_names(t) if seq.kind == "drums" else None))
            return "\n\n".join(out)

        @tool(FILE)
        async def ostinato_delete_scene(name: str) -> str:
            """Delete a scene of the project in use (a row of the grid), with its clips (a track's only clip stays,
            moved to another row; a track playing one of them stops; the current scene: the next one is started
            first); or a file."""
            try:
                if not ST.is_file(name):
                    return "\n".join(await _run(session.delete_sequence, name))
                p = await _run(ST.delete, name)
            except (ST.StateError, ValueError) as ex:
                return f"Not deleted: {ex}"
            return f"Deleted {p}."

    # ------------------------------------------------------------------ writing
    if True:  # (Ostinato's sequence: whatever the device)
        def write_notes(track, notes_json, unit, div, mode, length, start_at, label, beats_only=False, round_to=None):
            seq_now = session.read(track)
            limits = b.writer.limits(track)
            kind = "drums" if seq_now.kind == "drums" else "melodic"
            cur_name = seq_now.grid.name if seq_now.grid else None
            if mode == "merge" and div is None:
                div = cur_name
            step = limits.grids.get(div) if div else (seq_now.grid.step if seq_now.grid else Fraction(1, 4))
            new = NIO.from_json(notes_json, kind, "beats" if beats_only else unit, step or Fraction(1, 4),
                                max(0, start_at - 1), limits.drum_voices)
            if mode == "merge":
                new.length = max(new.length, seq_now.length)
            fitted, notes = NIO.fit(new, limits, cur_name, div, length,
                                    round_to=(round_to or session.round_unit(track)) if mode == "replace" else None)
            if mode == "merge":
                fitted = NIO.merge(seq_now, fitted)
            rep = session.write(track, fitted, label)
            lines = [f"Wrote track {track}: {rep.changed} step(s) changed"
                     + (f", now {fitted.grid.steps} steps of {fitted.grid.name}" if fitted.grid and
                        (rep.length_changed or rep.grid_changed) else "") + ". Undo with ostinato_undo."]
            lines += [f"note: {x}" for x in (notes + rep.notes)[:10]]
            return "\n".join(lines) + "\n\n" + show(track, "list")

        @tool(WRITE)
        async def ostinato_write_notes(track: int, notes: list[dict], unit: Literal["steps", "beats"] = "steps",
                                  div: str | None = None, mode: Literal["replace", "merge"] = "replace",
                                  length: int | None = None, start_at: int = 1) -> str:
            """Write notes onto a track of the device (e.g. a melody you composed); ostinato_undo reverts.

            notes: [{"note": "E4" | 64 | ["C4","E4","G4"], "start": 1, "length": 2, "accent": false,
                     "slide": false, "velocity": 100, "level": "ghost|soft|normal|hard", "ratchet": 1-4}]
              drum tracks: {"lane": "KICK" | "SNARE" | "CLAP" | "HAT" | "OPEN HAT" | ... | GM note, "start": 1, ...}
            unit: "steps" (start / length in steps of the track's grid; start 1 = the first step) or "beats" (quarter
              notes; start 1 = the first beat: the step length is then chosen to hold every position).
            div: the step length to use (as the device names it, e.g. 1/16, 1/8, 8T).
            mode: "replace" (the pattern becomes exactly these notes, its length rounded up to whole beats, or to whole
              bars of the track's time signature when one is set) or "merge" (notes over the existing pattern;
              overlapped notes give way).
            length: the pattern's length in steps: give it when the last bar ends with a rest. start_at: shift everything to start at this step.
            The device's limits apply (notes at once, steps per pattern...): what had to be adapted is reported."""
            if (e := ready(track)):
                return e
            try:
                return await _run(write_notes, track, notes, unit, div, mode, length, start_at, "write notes")
            except (NIO.NotesError, ValueError) as ex:
                return f"Nothing written: {ex}"

        @tool(WRITE)
        async def ostinato_write_midi(track: int, path: str, midi_track: int | None = None, channel: int | None = None,
                                 div: str | None = None, mode: Literal["replace", "merge"] = "replace",
                                 length: int | None = None) -> str:
            """Write the notes of a Standard MIDI File (.mid) onto a track; ostinato_undo reverts. midi_track (0-based) /
            channel (1-16) choose which notes (default all; a drum track takes channel 10 if the file has it). The
            file starts on the bar of its first note; the step length is chosen to hold the notes unless `div`. The
            file's time signature is taken over when the track's is auto."""
            if (e := ready(track)):
                return e
            try:
                drums = (await _run(session.read, track)).kind == "drums"
                evs, info = await _run(NIO.midi_events, path, midi_track, channel, drums)
                sig, meter = info["signature"], None
                if sig in MT.CHOICES and mode == "replace" and session.signature_setting(track) == MT.AUTO:
                    meter = MT.parse(sig)

                def write():
                    out = write_notes(track, evs, "beats", div, mode, length, 1, f"midi {Path(path).name}", True,
                                      meter.bar if meter else None)
                    if meter and session.read(track).meter != meter:
                        session.set_signature(track, sig)
                    return out
                out = await _run(write)
                return (f"From {path}: {info['notes']} notes (channels {info['channels']}, from beat "
                        f"{info['from_beat']:g}" + (f", {sig}" if sig else "") + ").\n" + out)
            except FileNotFoundError:
                return f"No such file: {path}"
            except (NIO.NotesError, ValueError, OSError, EOFError) as ex:
                return f"Nothing written: {ex}"

        @tool(WRITE)
        async def ostinato_set_length(track: int, steps: int | None = None, div: str | None = None) -> str:
            """The pattern's number of steps and / or step length (div, as the device names it: 1/16, 1/8, 8T);
            ostinato_undo reverts. E.g. 12 or 24 steps of 1/16 for 3/4 or 6/8 (see ostinato_set_signature). The notes
            stay on their steps: another div makes them faster or slower. Notes past the new end are removed.
            Refused while generative mode is armed on the track (disarm it first)."""
            if (e := ready(track)):
                return e
            if steps is None and div is None:
                return "Give steps and / or div."
            try:
                rep, removed = await _run(session.set_length, track, steps, div)
            except (ValueError, RuntimeError) as ex:
                return f"Not changed: {ex}"
            seq = await _run(session.read, track)
            return (f"Track {track}: {V.pattern_line(seq)}."
                    + (f" {removed} note(s) past the end removed." if removed else "")
                    + (" Undo with ostinato_undo." if rep.changed or rep.length_changed or rep.grid_changed else
                       " (as it was)") + "".join(f" Note: {n}." for n in rep.notes[:5]))

        @tool(WRITE)
        async def ostinato_clear_track(track: int, keep_length: bool = True, note_only: str | None = None) -> str:
            """Clear a track: remove all its notes; ostinato_undo reverts.

            keep_length: keep the pattern's length and step length (default); false: back to one bar of 1/16 (of 4/4, or of
              the time signature set).
            note_only: remove only this note, wherever it occurs (e.g. "A3", "F#2", "57"); in chords only that note
              goes. On a drum track it names the lane to empty: "HAT", "KICK", "SNARE", "OPEN HAT", "CLAP"... (or a
              GM note). With note_only the length is always kept.
            Refused while generative mode is armed on the track (disarm it first)."""
            if (e := ready(track)):
                return e
            try:
                rep, removed, what = await _run(session.clear, track, keep_length, note_only)
            except (NIO.NotesError, ValueError) as ex:
                return f"Nothing cleared: {ex}"
            if not rep.changed and not rep.length_changed and not rep.grid_changed:
                return f"Track {track}: nothing to clear ({what})."
            return (f"Cleared {what} on track {track}: {removed} note(s) removed, {rep.changed} step(s) changed. "
                    "Undo with ostinato_undo.\n\n" + await _run(show, track, "list"))

        @tool(WRITE)
        async def ostinato_undo(track: int) -> str:
            """Undo the last write to a track (written notes, a generative run, a restore). Repeat for earlier ones."""
            if (e := ready(track)):
                return e
            label = await _run(session.undo, track)
            if label is None:
                return f"Nothing to undo on track {track}."
            return (f"Undid \"{label}\" on track {track}; {session.undo_depth(track)} more undo step(s).\n\n"
                    + await _run(show, track, "list"))

        @tool(RO)
        async def ostinato_generators(algorithm: str | None = None, create_config: bool = False) -> str:
            """The generative algorithms, their setup files and the values in force; the gestures of generative
            mode; the controls this device offers. create_config: write the setup files from the defaults (if they
            do not exist yet) to edit them; a missing or broken file means the defaults, a wrong value its default."""
            from . import generative as G
            from .generative.engine import GestureSetup

            names = [algorithm] if algorithm else G.names()
            out = []
            for n in names:
                try:
                    cls = G.get(n)
                except KeyError as ex:
                    return str(ex)
                if create_config:
                    await _run(cls.write_user_config)
                conf = cls.load_config()
                out.append(f"{n}: {cls.description} (works on {' / '.join(cls.kinds)} tracks)")
                out.append(f"  setup: {conf.path} ({'exists' if conf.path.exists() else 'not created: defaults in use'}"
                           f"; values from {conf.source})")
                out += [f"  ! {x}" for x in conf.notes]
                if cls.asks:
                    choices = cls.defaults().get("_ui", {}).get("choices", {})

                    def offered(path):
                        c = choices.get(path)
                        if c and str(c[0]).startswith("@"):  # (the names in one of its tables)
                            c = list(conf.values.get(c[0][1:], {}))
                        return f"{path} ({' / '.join(map(str, c))})" if c else path
                    out.append("  options to choose for a run (ostinato_generate options): "
                               + "; ".join(offered(p) for p in cls.asks))
                if algorithm:
                    out.append("  values: " + json.dumps(conf.values, indent=2).replace("\n", "\n  "))
            if create_config:
                await _run(GestureSetup.write_user_config)
            g = GestureSetup.load_config()
            out.append(f"\ngestures (generative mode): {g.path} "
                       f"({'exists' if g.path.exists() else 'defaults in use'}): {json.dumps(g.values)}")
            if b.controls is not None:
                out.append("controls of this device: " + "; ".join(f"{n} ({k}): {d}" for n, k, d in b.controls.sources()))
            armed = ", ".join(f"track {a.track}: {a.algorithm} on {a.source} ({a.runs} runs)"
                              for a in session.engine.armed.values())
            out.append("armed: " + (armed or "none"))
            return "\n".join(out)

        @tool(WRITE)
        async def ostinato_generate(track: int, algorithm: str = "melodic_swapper", times: int = 1,
                               options: dict | None = None, steps: int | None = None, preview: bool = False) -> str:
            """Run a generative algorithm on a track now (times: 1-16 runs in a row) and write the result; ostinato_undo
            reverts one run at a time. options: values that override the setup for this call, e.g.
            {"changes": {"mean": 2}, "scale_source": 2}.
            preview=true: write nothing; say what a run would do and whether the pattern's length suits it (e.g.
            chord_progression: how many steps one pass of the progression takes) and which lengths would.
            steps: make the pattern that long first (same step length; one undo reverts both)."""
            if (e := ready(track)):
                return e
            if preview:
                try:
                    p = await _run(session.engine.preview, track, algorithm, options)
                except (KeyError, ValueError) as ex:
                    return f"Not previewed: {ex}"
                if p.get("error"):
                    return f"{algorithm} on track {track} would not run: {p['error']}"
                out = [f"{algorithm} on track {track}: " + (p.get("text") or "(no plan: it runs on the pattern as it is)")]
                out += [f"  ! {x}" for x in p.get("config_notes", [])]
                if p.get("fits") is False:
                    out.append("  lengths that suit it (steps=...): " + "; ".join(x["text"] for x in p.get("lengths", [])))
                return "\n".join(out)
            lines = []
            try:
                for k in range(max(1, min(16, times))):
                    r = await _run(session.engine.run_once, track, algorithm, options, steps=steps if k == 0 else None)
                    if k == 0:
                        lines.append(f"{algorithm} on track {track}" + (f", scale: {r['scale']}" if r["scale"] else "")
                                     + f" (setup: {r['config']})")
                        lines += [f"  ! {x}" for x in r["config_notes"]]
                    lines.append(f"  run {k + 1}: " + "; ".join(r["changes"]))
            except (KeyError, ValueError) as ex:
                return f"Not run: {ex}"
            return "\n".join(lines) + "\n\n" + await _run(show, track, "list")

        if b.controls is not None:
            @tool(WRITE)
            async def ostinato_generative_mode(track: int, on: bool, algorithm: str = "melodic_swapper",
                                          control: str | None = None, restore: bool = False,
                                          options: dict | None = None) -> str:
                """Arm (on=true) or disarm a track for generative mode: a control on the device runs the algorithm
                over the track's current pattern and writes the changes, while it plays.
                control: which of the device's controls (ostinato_generators lists them; default: its encoder, e.g. a
                knob). An encoder: turn clockwise to vary (a longer turn changes more), counter-clockwise to undo the
                runs. A button: each press runs once.
                Disarm (on=false) keeps the pattern as it is; restore=true brings back the one from before arming.
                options: setup overrides for this session (as ostinato_generate)."""
                if (e := ready(track)):
                    return e
                eng = session.engine
                if not on:
                    a = await _run(eng.disarm, track, restore)
                    if a is None:
                        return f"Track {track} was not armed."
                    return (f"Track {track} disarmed after {a.runs} run(s) of {a.algorithm}; "
                            + ("the pattern from before arming is back." if restore else "the pattern stays as it is.")
                            + "\n\n" + await _run(show, track, "list"))
                try:
                    a = await _run(eng.arm, track, algorithm, control, options)
                except (KeyError, ValueError) as ex:
                    return f"Not armed: {ex}"
                desc = next((d for n, k, d in b.controls.sources() if n == a.source), a.source)
                how = (f"turn {desc}: clockwise varies (longer turn = more notes), counter-clockwise "
                       + ("undoes runs." if a.gesture["left"] == "undo" else "varies too.")
                       if a.kind == "encoder" else f"press {desc}: one run per press.")
                return (f"Track {track} armed with {algorithm}: {how}\n" + "".join(f"! {w}\n" for w in a.warnings)
                        + f"Disarm with ostinato_generative_mode(track={track}, on=false); restore=true brings back the "
                          "original.")

    # ------------------------------------------------------------------ the backend's own
    for fn, meta in b.extra_tools():
        mcp.add_tool(fn, name=meta.get("name", fn.__name__), description=meta.get("description", fn.__doc__),
                     annotations=meta.get("annotations"))
        names.append(meta.get("name", fn.__name__))
    return names


def status_lines(session) -> str:
    """Generic additions to ostinato_status: the keys, what the session runs (generative mode)."""
    text = ""
    try:
        melodic = session._melodic()
        if melodic:
            text = f"\nKey: {session.set_key_text()}"
    except Exception as e:  # (not read yet)
        log.debug("keys: %s", e)
    eng = session.engine
    if not eng or not eng.armed:
        return text
    text += "\n\nGenerative mode: " + "; ".join(
        f"track {a.track} {a.algorithm} on {a.source} ({a.runs} runs, {a.depth} undoable)"
        + (f", last: {'; '.join(a.last)}" if a.last else "") for a in eng.armed.values())
    if eng.errors:
        text += "\nGenerative errors: " + "; ".join(eng.errors[-3:])
    return text
