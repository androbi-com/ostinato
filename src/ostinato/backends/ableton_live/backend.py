"""Ableton Live as a backend (ostinato.backends.base.Backend), through Ostinato's Remote Script inside Live.

Ostinato's track n plays on Live's n-th MIDI track (audio and group tracks are not counted), in that track's first
clip slot: the first scene's row is Ostinato's playback register. The session writes the pattern of the clip each track
plays into it (grooves applied, as Live notes: render.py) and Live plays it with its own instruments; scenes and clips
are switched in Ostinato, which rewrites the row and launches it again at the switch (`held`). Live's other clips are
left alone.

An edit made in Live to one of these clips is read back (Live tells the script its notes changed): what differs from
what was written is taken into Ostinato's project (`reader`, and a "sequence" event). So are Live's mute, solo, level,
pan and tempo ("mix" and "parameter" events), and Live 12's scale (`keys`: the project's key, kept in step both ways
by the session; Ostinato's scales by Live's names, LIVE_SCALES, each checked in Live by its notes). The setting
"transpose" moves the notes of a track whose instrument sounds an octave away from them (`shift`, `moved`).

Live is not started from here: the backend connects whenever Live runs with the control surface "Ostinato" chosen,
and says why not meanwhile (not_ready). Nothing is written into Live's set before the user confirms it, for each
connection (consent: what the set has; give_consent marks the set as the project's, in the set itself, kept when it
is saved): a set of the user's is never overwritten unasked, when Live or Ostinato starts, or another set is opened. The script is installed into Live's User Library (install.py) when this
backend starts.
"""
from __future__ import annotations

import itertools
import json
import logging
import math
import os
import queue
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable

from ...model import DeviceEvent, MixValue, Sequence, TrackInfo, WriteLimits, WriteReport, ostinato_limits
from ...music import fit as FIT
from ...music import scales as SC
from ...setup import Setup
from ..base import Backend
from . import install as INSTALL
from .link import LiveGone, LiveLink
from .render import from_notes, notes_key, to_notes

log = logging.getLogger("ostinato.live")

HOST = "127.0.0.1"
QUIET_S = 0.35  # an edit in Live is read once its notes have been still this long (a drag sends many)
SWITCH_LEAD_S = 0.3  # a switch is put at a beat at least this far ahead (Live takes it in 100 ms ticks)
Q_NONE, Q_BAR, Q_HALF, Q_BEAT, Q_EIGHTH, Q_SIXTEENTH = 1, 5, 6, 8, 10, 12  # (Live's Clip.launch_quantization)
LOAD_TIMEOUT_S = 30.0  # a big instrument (a sampler, a plug-in) takes Live a while to load
# Ostinato's scales by the names Live 12 may give them (tried in turn: each checked by its notes in Live). "chromatic":
# no scale, Scale Mode off. Live's other scales (Hungarian Minor...) are not Ostinato's: read, they leave its key be.
LIVE_SCALES = {
    "major": ["Major"], "natural minor": ["Minor"], "dorian": ["Dorian"], "mixolydian": ["Mixolydian"],
    "lydian": ["Lydian"], "phrygian": ["Phrygian"], "locrian": ["Locrian"],
    "major pentatonic": ["Major Pentatonic"], "minor pentatonic": ["Minor Pentatonic"],
    "harmonic minor": ["Harmonic Minor"], "melodic minor (ascending)": ["Melodic Minor"],
    "minor blues": ["Minor Blues", "Blues"], "whole tone": ["Whole Tone"],
    "diminished (half-whole)": ["Half-whole Dim.", "Half-Whole Dim.", "Half-whole Diminished", "Diminished Half-Whole"],
    "diminished (whole-half)": ["Whole-half Dim.", "Whole-Half Dim.", "Whole-half Diminished", "Diminished Whole-Half"],
}


def scale_notes(scale: str) -> list[int]:
    """An Ostinato scale's notes as semitones above the root ([0, 2, 4, 5, 7, 9, 11])."""
    mask = SC.SCALES[scale][0]
    return [i for i in range(12) if mask >> i & 1]


def key_of(sc: dict | None) -> tuple[int, str] | None:
    """Live's scale (the Remote Script's) as Ostinato's key, by its notes: Scale Mode off is "chromatic" (no scale);
    None: no scale at all (Live 11), or one Ostinato does not have."""
    if not sc:
        return None
    if not sc.get("mode"):
        return int(sc["root"]) % 12, "chromatic"
    notes = [int(x) % 12 for x in sc.get("intervals") or []]
    mask = sum(1 << n for n in set(notes))
    name = next((n for n, (m, _) in SC.SCALES.items() if m == mask and n != "chromatic"), None)
    return (int(sc["root"]) % 12, name) if name else None


LEVEL_MIN, LEVEL_MAX = -701, 60  # tenths of a dB (Live: -inf .. +6 dB); at LEVEL_MIN: off


class LiveSetup(Setup):
    name = "device"
    folder = "ableton_live"
    defaults_dir = Path(__file__).resolve().parent / "defaults"

    @classmethod
    def check(cls, cfg: dict, notes: list[str]) -> dict:
        if not isinstance(cfg["port"], int) or not 1024 <= cfg["port"] <= 65535:
            notes.append("port: a port is 1024-65535; using 9888")
            cfg["port"] = 9888
        cfg["user_library"] = cfg["user_library"].strip()
        shifts = {}
        for name, v in cfg["transpose"].items():
            if name.startswith("_"):
                continue
            try:
                n = int(str(v).strip().replace(" ", ""))
            except ValueError:
                notes.append(f"transpose.{name}: {v!r} is not a number of semitones (+12, -12...); left out")
                continue
            if not name.strip() or not -48 <= n <= 48:
                notes.append(f"transpose.{name}: {v!r} is not -48..48 semitones for a name; left out")
                continue
            shifts[name] = n
        cfg["shifts"] = shifts  # (the transpose table, checked: name -> semitones)
        return cfg


def _empty(kind: str) -> Sequence:
    from ...project import empty_seq

    return empty_seq(kind == "drums")


def _level(db: float | None, inactive: str | None = None) -> MixValue:
    if db is not None and not math.isfinite(db):  # (-inf dB: the fader all the way down)
        db = None
    v = LEVEL_MIN if db is None else max(LEVEL_MIN + 1, min(LEVEL_MAX, round(db * 10)))
    text = "-inf dB" if db is None else f"{db:.1f}dB"
    return MixValue(v, LEVEL_MIN, LEVEL_MAX, text, 0, 0.1, inactive)


def _pan(p: float) -> MixValue:
    v = round(p * 50)
    return MixValue(v, -50, 50, "C" if v == 0 else f"{abs(v)}{'L' if v < 0 else 'R'}")


def _multiple(x: float, unit: float) -> bool:
    return abs(x / unit - round(x / unit)) < 1e-3


class _Live:
    """The connection, what Live has (its tracks, tempo, playing), and what Ostinato wrote there."""

    def __init__(self):
        self.lock = threading.RLock()
        self.listeners: list[Callable[[DeviceEvent], None]] = []
        self.conf = LiveSetup.load_config().values
        self.link: LiveLink | None = None
        self.hello: dict | None = None
        self.state: dict | None = None  # Live's: tempo, signature, playing, tracks
        self.kinds: list[str] = []  # Ostinato's tracks' kinds (set_track_kinds)
        # track -> (favorite, instrument, program): loaded from Ostinato (kept: a preset of a plug-in is named after
        # the plug-in, not after itself, so only this says which favorite it is)
        self.loaded: dict[int, tuple] = read_loaded()
        self.expanded: dict[tuple, list] = {}  # favorite -> it and the presets inside it (expand), this connection's
        self.seqs: dict[int, Sequence] = {}  # track -> its sequence as written (grooves in), or as read back
        self.live: dict[int, tuple] = {}  # track -> what its clip in Live holds (render.notes_key), as far as known
        self.writes: dict[int, int] = {}  # track -> writes sent (a read that crossed one is not taken)
        self.hold: dict | None = None  # writes kept for a switch (held)
        self.pending: dict[int, tuple[int, tuple]] = {}  # track -> (switch job, what its clip holds after it)
        self.switch: dict | None = None  # a switch on its way: {"at", "tracks", "job"}
        self.cue: dict | None = None
        self.pos: dict | None = None  # Live's last position (its "pos" event), with "at": time.monotonic()
        self.tempo_told: float | None = None  # the tempo Ostinato knows Live has (set, or told)
        self.note: str | None = None  # about the script's installation
        # the project the user confirmed this connection's set for ({"project", "created_at"}); None: nothing is
        # written into Live (each connection, another set too, is confirmed again)
        self.consented: dict | None = None
        self.wanted = False
        self._jobs: queue.Queue = queue.Queue()
        self._job_ids = itertools.count(1)
        threading.Thread(target=self._work, name="ostinato-live", daemon=True).start()

    def emit(self, ev: DeviceEvent) -> None:
        for fn in list(self.listeners):
            fn(ev)

    # ---- life
    def open(self) -> None:
        self.wanted = True
        self.conf = LiveSetup.load_config().values
        changed, self.note = INSTALL.install(self.conf["port"], self.conf["user_library"])
        log.info("%s", self.note)
        if self.link is not None and self.link.port != self.conf["port"]:
            self.link.stop()
            self.link = None
        if self.link is None:
            self.link = LiveLink(HOST, self.conf["port"], self._on_event, lambda: self._jobs.put(("up", None)),
                                 lambda why: self._jobs.put(("down", why)),
                                 lambda text: self.emit(DeviceEvent("connection", None, f"Live: {text}")))
        self.link.connect()  # (one attempt: not again by itself, see connection.md)

    def close(self) -> None:
        self.wanted = False
        if self.link is not None:
            self.link.stop()

    @property
    def connected(self) -> bool:
        return self.link is not None and self.link.connected and self.state is not None

    def rq(self, cmd: str, **args) -> dict:
        if self.link is None:
            raise LiveGone("Ableton Live is not connected (ostinato_connect)")
        return self.link.request(cmd, **args)

    # ---- the events (Live's reader thread): what needs a request is done on our own thread
    def _on_event(self, m: dict) -> None:
        e = m["event"]
        if e == "pos":
            self.pos = {**m, "at": time.monotonic()}
        elif e == "notes":
            for t in m.get("tracks") or []:
                self._jobs.put(("notes", int(t)))
        elif e in ("mix", "tracks", "tempo", "scale", "transport", "switched"):
            self._jobs.put((e, m))
        elif e == "error":
            log.warning("Live: %s", m.get("text"))

    def _work(self) -> None:
        dirty: dict[int, float] = {}  # track -> when its notes last changed
        while True:
            wait = min((t + QUIET_S for t in dirty.values()), default=None)
            try:
                job = self._jobs.get(timeout=None if wait is None else max(0.01, wait - time.monotonic()))
            except queue.Empty:
                job = None
            try:
                if job is not None and job[0] == "notes":
                    dirty[job[1]] = time.monotonic()
                elif job is not None:
                    getattr(self, "_on_" + job[0])(job[1])
                now = time.monotonic()
                for t in [t for t, at in dirty.items() if now - at >= QUIET_S]:
                    del dirty[t]
                    self._check(t)
            except Exception:
                log.exception("Live: %s", job[0] if job else "an edit")

    def _on_up(self, _) -> None:
        with self.lock:
            self.expanded = {}  # (Live may have other presets now)
        try:
            self.hello = self.rq("hello")
            st = self.rq("state")
        except (LiveGone, RuntimeError) as e:
            log.warning("Live connected, but: %s", e)
            return
        with self.lock:
            self.state = st
            self.tempo_told = st["tempo"]
            self.live.clear()  # (what its clips hold is not known: written again)
            self.pending.clear()
            self.switch = self.cue = None
            self.consented = None  # (maybe another set: the user confirms it first)
        self.emit(DeviceEvent("connection", None, f"Ableton Live {self.hello.get('live', '')} connected"))
        if self.hello.get("version") != INSTALL_VERSION():
            self.emit(DeviceEvent("connection", None, "Live runs an older Ostinato Remote Script: start Live again "
                                                      "to use the installed one"))
        self.emit(DeviceEvent("connection", None, "ready"))  # (the session asks for the user's confirmation)

    def _on_down(self, why: str) -> None:
        with self.lock:
            self.state = None
            self.consented = None
            self.pos = None
            self.pending.clear()
            self.switch = self.cue = None
        if self.wanted:
            self.emit(DeviceEvent("connection", None, why))

    def _refresh(self) -> dict | None:
        try:
            st = self.rq("state")
        except (LiveGone, RuntimeError):
            return None
        with self.lock:
            old, self.state = self.state, st
        return old

    def _on_tracks(self, _) -> None:
        old = self._refresh()
        names = lambda s: [t["name"] for t in (s or {}).get("tracks", [])]
        if old is None or names(old) == names(self.state):
            return
        with self.lock:
            self.live.clear()
        self.emit(DeviceEvent("reload", None, "Live's MIDI tracks changed: Ostinato's sequence is written again"))

    def _on_mix(self, m: dict) -> None:
        old = self._refresh()
        if old is None:
            return
        key = lambda x: (x["mute"], x["solo"], x["db"], round(x["pan"], 3))
        inst = lambda x: (x.get("instrument"), x.get("program"))
        before = {x["track"]: (key(x), inst(x)) for x in old["tracks"]}
        for x in self.state["tracks"]:  # (any track: a refresh for another one may have seen this one's change)
            t = x["track"]
            if t > len(self.kinds) or t not in before:
                continue
            if before[t][0] != key(x):
                self.emit(DeviceEvent("mix", t, f"track {t}'s mix changed in Live"))
            if before[t][1] != inst(x):
                self.reshift()  # (another instrument: maybe in another octave)
                self.emit(DeviceEvent("sound", t, f"track {t}'s instrument in Live: {_instrument(x)}"
                                      + (f", program {x['program']}" if x.get("program") else "")))

    def _on_tempo(self, m: dict) -> None:
        with self.lock:
            if self.state is None or self.tempo_told is not None and abs(self.tempo_told - m["tempo"]) < 1e-6:
                return
            self.state["tempo"] = self.tempo_told = m["tempo"]
        self.emit(DeviceEvent("parameter", None, f"tempo {m['tempo']:g} BPM in Live", {"tempo": m["tempo"]}))

    def _on_scale(self, m: dict) -> None:
        sc = {k: m[k] for k in ("root", "name", "intervals", "mode")}
        with self.lock:
            if self.state is None or self.state.get("scale") == sc:
                return
            self.state["scale"] = sc
        what = f"{SC.NOTE_NAMES[sc['root'] % 12]} {sc['name']}" if sc["mode"] else "Scale Mode off"
        self.emit(DeviceEvent("parameter", None, f"scale in Live: {what}", {"scale": sc}))

    def set_scale(self, root: int | None, scale: str | None) -> dict:
        """Live's scale as Ostinato's key (scale None or "chromatic": Scale Mode off, the scale left as it is)."""
        if scale in (None, "chromatic"):
            sc = self.rq("scale", mode=False)
        else:
            sc = self.rq("scale", root=root, names=LIVE_SCALES.get(scale, [scale.title()]),
                         intervals=scale_notes(scale), mode=True)
        with self.lock:
            if self.state is not None:
                self.state["scale"] = sc
        return sc

    def _on_transport(self, m: dict) -> None:
        with self.lock:
            if self.state is not None:
                self.state["playing"] = bool(m["playing"])
            if not m["playing"]:
                self.pos = None
        self.emit(DeviceEvent("transport", None, "Live plays" if m["playing"] else "Live stopped",
                              {"playing": bool(m["playing"])}))

    def _on_switched(self, m: dict) -> None:
        job = m.get("job")
        with self.lock:
            for t, (j, key) in list(self.pending.items()):
                if j == job:
                    self.live[t] = key
                    del self.pending[t]
            if self.switch is not None and self.switch["job"] == job:
                self.switch = self.cue = None
        for x in m.get("errors") or []:
            self.emit(DeviceEvent("connection", None, f"Live: {x}"))
        self.emit(DeviceEvent("switched", None, "the next sequence plays", {"at": m.get("at")}))

    def _check(self, t: int) -> None:
        """Track t's clip changed in Live: what differs from what Ostinato wrote is taken back."""
        with self.lock:
            if t in self.pending or t not in self.live or not self.connected:
                return  # (a switch on its way rewrites it; not written yet: it will be)
            n0 = self.writes.get(t, 0)
        try:
            r = self.rq("read", track=t)
        except (LiveGone, RuntimeError) as e:
            log.info("reading track %d from Live: %s", t, e)
            return
        with self.lock:
            if self.writes.get(t, 0) != n0 or t in self.pending:
                return  # (written meanwhile: Live tells again)
            if r["length"] is None:
                self.live.pop(t, None)
                text, detail = f"track {t}'s clip was removed in Live: Ostinato writes it again", {"removed": True}
            else:
                key = notes_key(r["length"], r["notes"])
                if key == self.live.get(t):
                    return  # (Ostinato's own write)
                kind = self.kinds[t - 1] if t <= len(self.kinds) else "melodic"
                base = self.seqs.get(t) or _empty(kind)
                self.seqs[t] = from_notes(base, moved(r["notes"], -self.shift(t)), r["length"])
                self.live[t] = key
                text, detail = f"track {t}'s clip was edited in Live", {}
        self.emit(DeviceEvent("sequence", t, text, detail))

    # ---- tracks
    def count(self) -> int:
        """Ostinato's tracks that Live has."""
        st = self.state
        return min(len(self.kinds), len(st["tracks"])) if st else 0

    def info(self, track: int) -> dict:
        st = self.state
        if st is None:
            raise ValueError(self.why() or "Ableton Live is not connected")
        if not 1 <= track <= self.count():
            raise ValueError(f"track must be 1..{self.count()}")
        return st["tracks"][track - 1]

    def set_kinds(self, kinds: list[str]) -> None:
        with self.lock:
            self.kinds = list(kinds)
        if self.connected and self.consented is not None:
            self._ensure_tracks()

    # ---- the user's confirmation: nothing is written into Live's set before it (this connection's)
    def consent(self, project: dict) -> dict | None:
        """While this connection's set is not confirmed: what Live's set has, against the project to be written
        (project: {"project", "created_at"}): {"why", "text", "relation" ("same": the set was written from this
        project before; "other": from another one, "marker" says which; "empty": nothing in Ostinato's row;
        "unmarked": clips of its own there), "marker", "replaced": the tracks whose clip would be replaced, "tracks":
        Live's MIDI tracks as far as Ostinato's go}. None: confirmed, or not connected."""
        with self.lock:
            st = self.state
            if self.consented is not None or st is None or not self.connected:
                return None
            marker = st.get("marker") if isinstance(st.get("marker"), dict) else None
            n = len(self.kinds)
            rows = []
            for x in st["tracks"][:max(n, 1)]:
                c = x.get("clip")
                rows.append({"track": x["track"], "name": x["name"], "instrument": x.get("instrument"),
                             "clip": None if c is None else {"name": c.get("name") or "", "length": c.get("length"),
                                                             "notes": c.get("notes")}})
        replaced = [r["track"] for r in rows if r["clip"] is not None and r["track"] <= n]
        name = project.get("project")
        if marker and marker.get("project") == name and marker.get("created_at") == project.get("created_at"):
            relation = "same"
            text = (f"This Live set was written from the project {name!r} before"
                    + (f" (last on {marker['written_at']})" if marker.get("written_at") else "") + ".")
        elif marker and marker.get("project"):
            relation = "other"
            text = (f"This Live set belongs to another of Ostinato's projects: {marker['project']!r} (Ostinato uses "
                    f"{name!r}).")
        elif replaced:
            relation = "unmarked"
            text = "This Live set has clips of its own in the first row, which Ostinato's tracks use."
        else:
            relation = "empty"
            text = "This Live set has nothing in the first row Ostinato uses."
        if replaced:
            text += " Confirming replaces the first clip of Live's MIDI track " + ", ".join(
                f"{r['track']} ({r['name']}: {(r['clip']['name'] or 'a clip')!r}"
                + (f", {r['clip']['notes']} notes" if r['clip'].get('notes') is not None else "") + ")"
                for r in rows if r["track"] in replaced) + "."
        missing = n - len(st["tracks"])
        if missing > 0 and self.conf.get("create_tracks"):
            text += f" {missing} MIDI track(s) are added in Live."
        text += (" Ostinato's sounds, mix, tempo and key (Live 12: its scale) are set in Live too. Live's other clips "
                 "are left alone." if n else "")
        return {"why": "Ableton Live is connected; Ostinato writes into its set once you confirm it",
                "text": text, "relation": relation, "marker": marker, "replaced": replaced, "tracks": rows,
                "live": (self.hello or {}).get("live")}

    def give_consent(self, project: dict) -> None:
        """The user confirmed this connection's set for the project: it is marked in the set as that project's (kept
        with the set when it is saved), and written to from now on."""
        if not self.connected:
            raise RuntimeError(self.why() or "Ableton Live is not connected")
        mark = {**project, "written_at": time.strftime("%Y-%m-%d %H:%M")}
        try:
            self.rq("mark", data=mark)
        except LiveGone:
            raise
        except RuntimeError as e:  # (an older Remote Script: the set is not marked)
            log.info("Live: the set could not be marked: %s", e)
        with self.lock:
            self.consented = dict(project)
            if self.state is not None:
                self.state["marker"] = mark
        if self.kinds:
            self._ensure_tracks()

    def withdraw_consent(self) -> None:
        with self.lock:
            self.consented = None

    def _ensure_tracks(self) -> None:
        if self.consented is None or not self.conf["create_tracks"] or self.state is None \
                or len(self.state["tracks"]) >= len(self.kinds):
            return
        names = [f"{'Drums' if k == 'drums' else 'Track'} {i + 1}" for i, k in enumerate(self.kinds)]
        try:
            st = self.rq("ensure_tracks", count=len(self.kinds), names=names)
        except (LiveGone, RuntimeError) as e:
            self.emit(DeviceEvent("connection", None, f"MIDI tracks could not be added in Live: {e}"))
            return
        with self.lock:
            self.state = {**{k: st[k] for k in ("tempo", "signature", "playing", "beat", "tracks")},
                          "scale": st.get("scale"),
                          "marker": st.get("marker", (self.state or {}).get("marker"))}
        self.emit(DeviceEvent("connection", None, f"{st['made']} MIDI track(s) added in Live"))

    def why(self) -> str | None:
        if self.connected:
            return None
        why = (self.link.error if self.link is not None and self.link.error else None) or \
            "Ableton Live is not connected yet"
        return why + " (Ostinato does not try again by itself: Try again on the page, or ostinato_connect)"

    # ---- the octave an instrument sounds in (the setting "transpose")
    def shift(self, track: int) -> int:
        """The semitones track's notes are moved on their way to Live: by the instrument Live has on it."""
        st = self.state
        if not st or track > len(st["tracks"]):
            return 0
        x = st["tracks"][track - 1]
        names = " ".join(_norm(str(v)) for v in (x.get("instrument"), x.get("program")) if v)
        return next((n for k, n in self.conf.get("shifts", {}).items() if _norm(k) and _norm(k) in names), 0)

    def reshift(self) -> None:
        """The tracks whose instrument's shift changed (another instrument, the setting): written again."""
        with self.lock:
            seqs = dict(self.seqs)
        for t, s in seqs.items():
            self.set_seq(t, s)  # (as it is in Live already: nothing sent)

    # ---- sequences
    def seq(self, track: int) -> Sequence:
        with self.lock:
            s = self.seqs.get(track)
            kind = self.kinds[track - 1] if track <= len(self.kinds) else "melodic"
            return s.copy() if s is not None else _empty(kind)

    def set_seq(self, track: int, seq: Sequence) -> None:
        notes = moved(to_notes(seq), self.shift(track))
        key = notes_key(seq.length, notes)
        payload = {"track": track, "length": float(seq.length), "notes": notes}
        with self.lock:
            self.seqs[track] = seq.copy()
            if self.hold is not None:
                self.hold["writes"][track] = (payload, key)
                return
            if self.live.get(track) == key and track not in self.pending:
                return
            self.writes[track] = self.writes.get(track, 0) + 1
            self.live[track] = key
        try:
            self.link.send("write", **payload)
        except LiveGone:
            with self.lock:
                self.live.pop(track, None)
            raise

    def read(self, track: int) -> Sequence | None:
        with self.lock:
            return self.seqs[track].copy() if track in self.live and track in self.seqs else None

    # ---- switches
    def now(self) -> dict | None:
        """Where Live plays now: {"beat", "tempo", "signature", "clips": {track: position in its clip}}, or None."""
        p = self.pos
        if p is None or not p.get("playing"):
            return None
        d = (time.monotonic() - p["at"]) * p["tempo"] / 60
        return {"beat": p["beat"] + d, "tempo": p["tempo"], "signature": p["signature"],
                "clips": {int(t): v + d for t, v in (p.get("clips") or {}).items()}}

    @contextmanager
    def held(self, at: str, bar: float, tracks: list[int] | None = None):
        """While Live plays: the writes inside are made at the switch (at: "pattern" / "bar" / "beat" / "now";
        tracks: only these switch, else all), where the tracks' clips are launched again; the mirror has them at once.
        -> yields whether it is held."""
        playing = self.connected and bool(self.state.get("playing")) and self.now() is not None
        if not playing:
            yield False
            return
        with self.lock:
            self.hold = {"writes": {}, "lengths": {t: float(s.length) for t, s in self.seqs.items()}}
        try:
            yield True
        finally:
            with self.lock:
                h, self.hold = self.hold, None
            self._release(h, at, bar, tracks)

    def _release(self, h: dict, how: str, bar: float, tracks: list[int] | None) -> None:
        fire = sorted(t for t in (tracks if tracks is not None else range(1, self.count() + 1))
                      if 1 <= t <= self.count())
        p = self.now()
        at_beat, q = None, Q_NONE
        with self.lock:
            if self.switch is not None and self.switch["at"] is not None and how != "now":
                at_beat, q = self.switch["at"], self.switch["q"]  # (a switch on its way keeps its beat)
        if at_beat is None and how != "now" and p is not None:
            at_beat = self._boundary(how, bar, p, fire, h["lengths"])
            q = self._quantization(at_beat, p["signature"])
        job = next(self._job_ids)
        writes = []
        with self.lock:
            for t, (payload, key) in h["writes"].items():
                writes.append(payload)
                self.pending[t] = (job, key)
                self.writes[t] = self.writes.get(t, 0) + 1
            self.switch = {"at": at_beat, "q": q, "tracks": tracks, "job": job}
            self.cue = None if at_beat is None else {"at": at_beat, "since": time.monotonic(),
                                                     "in_s": max(0.0, (at_beat - p["beat"]) * 60 / p["tempo"])}
        self.link.send("schedule", at=at_beat, q=q, writes=writes, fire=fire, job=job)

    @staticmethod
    def _boundary(how: str, bar: float, p: dict, tracks: list[int], lengths: dict[int, float]) -> float:
        beat = p["beat"]
        b = beat + SWITCH_LEAD_S * p["tempo"] / 60
        bar = bar if bar and math.isfinite(bar) and bar > 0 else 4.0
        if how == "beat":
            return float(math.ceil(b - 1e-6))
        if how == "pattern":
            ends = []
            for t in tracks:
                L, pp = lengths.get(t), p["clips"].get(t)
                if not L or pp is None:
                    continue
                end = beat + (L - pp % L)
                while end < b:
                    end += L
                ends.append(end)
            if ends:
                return max(ends)
        return math.ceil((b - 1e-6) / bar) * bar

    @staticmethod
    def _quantization(at: float, signature: list[int]) -> int:
        live_bar = 4 * signature[0] / signature[1]
        for unit, q in ((live_bar, Q_BAR), (2.0, Q_HALF), (1.0, Q_BEAT), (0.5, Q_EIGHTH), (0.25, Q_SIXTEENTH)):
            if _multiple(at, unit):
                return q
        return Q_NONE

    # ---- mix, tempo, transport
    def mix(self, track: int, **values) -> dict:
        self.info(track)
        x = self.rq("mix", track=track, **values)
        with self.lock:
            if self.state is not None and track <= len(self.state["tracks"]):
                self.state["tracks"][track - 1] = x
        return x

    def set_tempo(self, bpm: float) -> float:
        v = float(self.rq("tempo", tempo=float(bpm))["tempo"])
        with self.lock:
            self.tempo_told = v
            if self.state is not None:
                self.state["tempo"] = v
        return v

    def play(self, on: bool) -> bool:
        if on:
            self.rq("play", fire=list(range(1, self.count() + 1)))
        else:
            self.rq("stop")
        with self.lock:
            if self.state is not None:
                self.state["playing"] = on
            for t, (_, key) in self.pending.items():  # (Live makes a switch on its way at once)
                self.live[t] = key
            self.pending.clear()
            self.switch = self.cue = None
            if not on:
                self.pos = None
        return on


def INSTALL_VERSION() -> str:
    """The version of the Remote Script this Ostinato installs."""
    import re

    text = (INSTALL.SCRIPT_DIR / "__init__.py").read_text(encoding="utf-8")
    m = re.search(r'^VERSION = "([^"]+)"', text, re.M)
    return m.group(1) if m else ""


class _Part:
    def __init__(self, dev: _Live):
        self.dev = dev


# ---------------------------------------------------------------------- capabilities

class _Connection(_Part):
    def connect(self, port_hint: str | None = None) -> str:
        self.dev.open()
        if self.dev.link is not None and self.dev.link.connected:
            for _ in range(20):  # (its state comes on our thread)
                if self.dev.connected:
                    break
                time.sleep(0.05)
        return ("Using Ableton Live (nothing is written into its set before the user confirms it).\n\n"
                if self.dev.connected else "Ableton Live is chosen as the device, but: "
                + (self.dev.why() or "") + "\n\n") + self.overview()

    def disconnect(self) -> str:
        self.dev.close()
        return "Ableton Live is no longer used; Ostinato's project is kept (and so are Live's clips)."

    def status(self) -> dict[str, Any]:
        d = self.dev
        live = (d.hello or {}).get("live")
        return {"connected": d.connected, "port": f"Ableton Live ({HOST}:{d.conf['port']})",
                "firmware": f"Ableton Live {live}" if live else "Ableton Live",
                "sync": ("ready" if d.consented is not None else "waits for your confirmation") if d.connected
                else (d.why() or "not started")}

    def overview(self) -> str:
        d = self.dev
        lines = [d.note] if d.note else []
        st = d.state
        if st is None:
            lines.append(d.why() or "Ableton Live is not connected.")
            return "\n".join(lines)
        lines.append(f"Ableton Live {(d.hello or {}).get('live', '')}: tempo {st['tempo']:g} BPM, "
                     f"{st['signature'][0]}/{st['signature'][1]}, {'playing' if st['playing'] else 'stopped'}. "
                     "Ostinato's track n plays in the first clip slot of Live's n-th MIDI track.")
        for t in range(1, len(d.kinds) + 1):
            if t > d.count():
                lines.append(f"Track {t} ({d.kinds[t - 1]}): Live has no MIDI track {t} (not played)")
                continue
            x = st["tracks"][t - 1]
            seq = d.seq(t)
            mix = f"level {_level(x['db']).text}, pan {_pan(x['pan']).text}" + (" (muted)" if x["mute"] else "")
            lines.append(f"Track {t} ({d.kinds[t - 1]}): Live track {x['name']!r}"
                         + (f" ({x['instrument']})" if x["instrument"] else " (no instrument)")
                         + f"; {float(seq.length):g} beats, {len(seq.sounding())} notes/hits; {mix}")
        return "\n".join(lines)

    def not_ready(self) -> str | None:
        return self.dev.why()

    def consent(self, project: dict) -> dict | None:
        return self.dev.consent(project)

    def give_consent(self, project: dict) -> None:
        self.dev.give_consent(project)

    def withdraw_consent(self) -> None:
        self.dev.withdraw_consent()


class _Tracks(_Part):
    def list_tracks(self) -> list[TrackInfo]:
        d = self.dev
        return [TrackInfo(t, f"Track {t}", d.kinds[t - 1], _instrument(d.state["tracks"][t - 1]))
                for t in range(1, d.count() + 1)]


def moved(notes: list, semitones: int) -> list:
    """Live notes moved by so many semitones (within 0..127)."""
    if not semitones:
        return notes
    return [[max(0, min(127, n[0] + semitones)), *n[1:]] for n in notes]


def _instrument(x: dict) -> str:
    inst = x.get("instrument")
    return x["name"] if not inst or inst == x["name"] else f"{x['name']} ({inst})"


class _Writer(_Part):
    def limits(self, track: int) -> WriteLimits:
        from ..virtual_gm import gm

        drum = track <= len(self.dev.kinds) and self.dev.kinds[track - 1] == "drums"
        return ostinato_limits(drum, dict(gm.DRUMS) if drum else None)  # (Ostinato's own: Live plays any)

    def write(self, track: int, seq: Sequence, label: str = "") -> WriteReport:
        d = self.dev
        old = d.seq(track)
        drum = track <= len(d.kinds) and d.kinds[track - 1] == "drums"
        new, notes = FIT.fit(seq, self.limits(track), drum)
        rep = WriteReport(FIT.changed(old, new), notes, length_changed=new.grid.steps != old.grid.steps,
                          grid_changed=new.grid.step != old.grid.step)
        d.set_seq(track, new)
        return rep


class _Reader(_Part):
    def read(self, track: int) -> Sequence | None:
        return self.dev.read(track)


class _Instruments(_Part):
    def instrument(self, track: int) -> str | None:
        """The track's instrument: the favorite it is (as loaded from Ostinato, or matching one), else Live's name."""
        x = self.dev.info(track)
        fav = favorite_of(x, self.dev.loaded.get(track), choices(self.dev))
        return fav.name if fav is not None else _instrument(x)


class Favorite:
    """An instrument of the setting "favorites": a name, the browser path of what to load, and for a plug-in one of
    its programs (as it shows them to Live)."""

    def __init__(self, name: str, text: str):
        path, _, program = str(text).partition("|")
        self.name = name.strip()
        self.path = [p.strip() for p in path.strip().strip("/").split("/") if p.strip()]
        self.program = program.strip() or None
        root = _norm(self.path[0]).replace(" ", "_").replace("-", "_") if self.path else ""
        self.group = ROOT_TITLES.get(root, self.path[0] if self.path else "?")
        self.drums_only = root == "drums"

    def inner(self, rel: list[str]) -> "Favorite":
        """A preset inside this favorite's folder (rel: the folders below it, then its file): named after its file,
        listed under this favorite's name and its folders ("Operator / Brass")."""
        f = Favorite(_stem(rel[-1]), "/".join(self.path + rel))
        f.group = " / ".join([self.name] + rel[:-1])
        f.drums_only = self.drums_only
        return f

    @property
    def device_name(self) -> str:
        """The name Live gives the device it loads (a preset's or rack's file name, a plug-in's name)."""
        return _stem(self.path[-1]) if self.path else ""

    def matches(self, x: dict) -> bool:
        if not x.get("instrument") or _norm(x["instrument"]) != _norm(self.device_name):
            return False
        return self.program is None or _norm(x.get("program") or "") == _norm(self.program)


ROOT_TITLES = {"instruments": "Instruments", "drums": "Drums", "sounds": "Sounds", "plugins": "Plug-ins",
               "plug_ins": "Plug-ins", "user_library": "User Library", "packs": "Packs",
               "current_project": "Current Project", "max_for_live": "Max for Live"}


def _norm(s: str) -> str:
    return " ".join(str(s).replace("_", " ").lower().split())


def _stem(name: str) -> str:
    """A file's name without its extension (Warm Pad.adg -> Warm Pad); a plug-in's as it is."""
    base, ext = os.path.splitext(name)
    return base if ext[1:].isalnum() and len(ext) <= 12 else name  # (.adv, .adg, .vstpreset, .fxp...)


def favorites() -> list[Favorite]:
    """The setting "favorites" (Settings, Ableton Live)."""
    conf = LiveSetup.load_config().values
    return [Favorite(k, v) for k, v in (conf.get("favorites") or {}).items()
            if not str(k).startswith("_") and isinstance(v, str) and v.strip()]


GUIDE_GROUP = "Instrument guide"
KINDS = ("melodic", "drums")


class GuideEntry(Favorite):
    """An entry of the setting "instrument_guide": a generic instrument ("Bongos (traditional)") and what to load for
    it, written as a favorite; as an object also its aliases, notes and the kind of track it is for."""

    def __init__(self, name: str, value: str | dict):
        x = value if isinstance(value, dict) else {"path": value}
        super().__init__(name, str(x.get("path") or ""))
        aliases = x.get("aliases") or []
        self.aliases = [str(a).strip() for a in (aliases if isinstance(aliases, list) else [aliases]) if str(a).strip()]
        self.notes = str(x.get("notes") or "").strip()
        kind = str(x.get("kind") or "").strip().lower()
        self.kind = kind if kind in KINDS else ("drums" if self.drums_only else None)
        self.drums_only = self.kind == "drums" and self.drums_only  # (a drum kit; a melodic one: any track)
        self.group = GUIDE_GROUP
        self.text = str(x.get("path") or "").strip()

    def as_setting(self) -> str | dict:
        if not (self.aliases or self.notes or self.kind and not self.drums_only):
            return self.text
        out: dict = {"path": self.text}
        if self.aliases:
            out["aliases"] = self.aliases
        if self.notes:
            out["notes"] = self.notes
        if self.kind:
            out["kind"] = self.kind
        return out


def _guide_table(conf: dict | None = None) -> dict:
    conf = conf if conf is not None else LiveSetup.load_config().values
    g = conf.get("instrument_guide")
    return g if isinstance(g, dict) else {}


def guide() -> list[GuideEntry]:
    """The setting "instrument_guide" (Settings, Ableton Live)."""
    out = []
    for k, v in _guide_table().items():
        if str(k).startswith("_") or not str(k).strip():
            continue
        if not (isinstance(v, str) and v.strip() or isinstance(v, dict) and str(v.get("path") or "").strip()):
            log.info("Live: instrument guide %s: no path, ignored", k)
            continue
        out.append(GuideEntry(str(k), v))
    return out


def _words(s: str) -> set[str]:
    """A name's words, lower case, a plural's s dropped ("Bongos (traditional)" -> bongo, traditional)."""
    out = set()
    for w in "".join(c if c.isalnum() else " " for c in str(s).lower()).split():
        out.add(w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith("ss") else w)
    return out


def find_in_guide(query: str, entries: list[GuideEntry]) -> list[GuideEntry]:
    """The entries for an instrument, best first: its name or an alias; else those having every word of it; else
    those having one of its words."""
    want, words = _norm(query), _words(query)
    if not words:
        return []
    scored = []
    for e in entries:
        names = [e.name] + e.aliases
        have = set().union(*(_words(n) for n in names))
        if any(_norm(n) == want for n in names):
            score = 3
        elif words <= have:
            score = 2
        elif words & have:
            score = 1
        else:
            continue
        scored.append((score, e))
    best = max((s for s, _ in scored), default=0)
    return [e for s, e in scored if s == best]


def in_browser(dev: "_Live", f: Favorite) -> str:
    """Whether Live's browser has what a favorite loads: "yes", or why not, or why it was not asked."""
    if not dev.connected:
        return "not checked (Ableton Live is not connected)"
    try:
        tree = dev.rq("tree", path=f.path, depth=1, max=1, timeout=LOAD_TIMEOUT_S)
    except LiveGone:
        return "not checked (Ableton Live is not connected)"
    except RuntimeError as e:
        return "not checked (an older Remote Script)" if "no command" in str(e) else f"not in Live's browser: {e}"
    if not tree.get("loadable"):
        return "a folder in Live's browser, not something to load"
    return "yes" + (f" (its program {f.program!r} is checked when it is loaded)" if f.program else "")


def set_guide(dev: "_Live", name: str, path: str | None, aliases: list[str] | None = None,
              notes: str | None = None, kind: str | None = None) -> str:
    """Add, change (path None: keep it) or remove (path "") an entry of the instrument guide, in the user's settings."""
    name = " ".join(str(name).split())
    if not name or name.startswith("_"):
        raise ValueError("an instrument's name is needed")
    conf = LiveSetup.load_config().values
    table = dict(_guide_table(conf))
    old_key = next((k for k in table if _norm(k) == _norm(name)), None)
    old = GuideEntry(old_key, table[old_key]) if old_key is not None else None
    if path is not None and not path.strip():
        if old is None:
            raise ValueError(f"no {name!r} in the instrument guide")
        del table[old_key]
        LiveSetup.save({**conf, "instrument_guide": table})
        return f"{old_key} removed from the instrument guide."
    if path is None and old is None:
        raise ValueError(f"no {name!r} in the instrument guide yet: give its path")
    if kind is not None and kind not in KINDS:
        raise ValueError(f"kind: one of {', '.join(KINDS)}")
    name = old_key if old_key is not None else name  # (an entry keeps its name as the user wrote it, and its place)
    e = GuideEntry(name, {"path": path if path is not None else old.text,
                          "aliases": aliases if aliases is not None else (old.aliases if old else []),
                          "notes": notes if notes is not None else (old.notes if old else ""),
                          "kind": kind if kind is not None else (old.kind if old else None)})
    if not e.path:
        raise ValueError("an empty path")
    found = in_browser(dev, e)
    if found.startswith(("not in", "a folder")):
        raise ValueError(f"{e.text}: {found}")
    table[name] = e.as_setting()
    LiveSetup.save({**conf, "instrument_guide": table})
    verb = "changed in" if old is not None else "added to"
    return f"{name} {verb} the instrument guide: {e.text}" + ("" if found == "yes" else f" ({found})") + "."


def describe_guide(dev: "_Live", entries: list[GuideEntry], check: bool = True) -> list[str]:
    out = []
    for e in entries:
        line = f"- {e.name}: {e.text}"
        extra = []
        if e.aliases:
            extra.append("also: " + ", ".join(e.aliases))
        if e.kind:
            extra.append(f"for a {e.kind} track")
        if e.notes:
            extra.append("notes: " + e.notes)
        if check:
            extra.append("in Live: " + in_browser(dev, e))
        out.append(line + "".join(f"\n    {x}" for x in extra))
    return out


EXPAND_MAX = 10000  # presets taken from a favorite's folders (Live's browser can hold many thousands)
EXPAND_DEPTH = 4


def expand(dev: "_Live", f: Favorite) -> list[Favorite]:
    """A favorite and, where Live's browser has items inside it (a folder, an instrument with its presets), every
    item that can be loaded in there, by Live's browser (asked once a connection: see _Live.expanded)."""
    key = (f.name, tuple(f.path), f.program)
    with dev.lock:
        if key in dev.expanded:
            return dev.expanded[key]
    if f.program or not dev.connected:
        return [f]
    try:
        tree = dev.rq("tree", path=f.path, depth=EXPAND_DEPTH, max=EXPAND_MAX, timeout=LOAD_TIMEOUT_S)
        out = [f] if tree.get("loadable") else []  # (a folder itself is not offered: what is in it is)
        if tree.get("cut"):
            log.info("Live: favorite %s: only its first %d items are offered", f.name, EXPAND_MAX)

        def walk(items: list, rel: list[str]) -> None:
            for it in items:
                if it["loadable"]:  # (an instrument, and its presets inside it)
                    out.append(f.inner(rel + [it["name"]]))
                walk(it.get("items") or [], rel + [it["name"]])

        walk(tree.get("items") or [], [])
    except LiveGone:
        return [f]
    except RuntimeError as e:
        if "no command" not in str(e):  # (not in Live's browser: the favorite as it is, its error when loaded)
            log.info("Live: favorite %s: %s", f.name, e)
            out = [f]
        else:
            out = _expand_by_folders(dev, f)  # (an older script: a folder a request)
    with dev.lock:
        dev.expanded[key] = out
    return out


def _expand_by_folders(dev: "_Live", f: Favorite) -> list[Favorite]:
    out, todo = [f], [[]]
    try:
        while todo and len(out) < EXPAND_MAX:
            rel = todo.pop(0)
            for it in dev.rq("browse", path=f.path + rel)["items"]:
                if it["loadable"]:
                    out.append(f.inner(rel + [it["name"]]))
                if it["folder"] and len(rel) + 1 < EXPAND_DEPTH:
                    todo.append(rel + [it["name"]])
    except RuntimeError as e:
        log.info("Live: favorite %s: %s", f.name, e)
    return out


def choices(dev: "_Live") -> list[Favorite]:
    """The instrument guide's entries, then the favorites, each with what is inside it in Live's browser."""
    return [*guide(), *(x for f in favorites() for x in expand(dev, f))]


def _loaded_path() -> Path:
    return LiveSetup.user_path().parent / "loaded.json"


def read_loaded() -> dict[int, tuple]:
    """What Ostinato loaded on Live's tracks (write_loaded), as it was the last time."""
    try:
        data = json.loads(_loaded_path().read_text(encoding="utf-8"))
        return {int(k): tuple(v) for k, v in data.items() if isinstance(v, list) and len(v) == 3}
    except (OSError, ValueError, TypeError):
        return {}


def write_loaded(loaded: dict[int, tuple]) -> None:
    try:
        p = _loaded_path()
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps({str(k): list(v) for k, v in sorted(loaded.items())}, indent=1), encoding="utf-8")
    except OSError as e:
        log.warning("Live: what was loaded could not be kept: %s", e)


def favorite_of(x: dict, loaded: tuple | None, favs: list[Favorite]) -> Favorite | None:
    """The favorite a track's instrument is: the one Ostinato loaded there if it is still there (loaded: (name,
    instrument, program) as Live had them after loading it), else the first whose name and program it has."""
    if loaded and (x.get("instrument"), x.get("program")) == tuple(loaded[1:]):
        hit = next((f for f in favs if f.name == loaded[0]), None)
        if hit is not None:
            return hit
    return next((f for f in favs if f.matches(x)), None)


class _Sounds(_Part):
    """The favorites as the tracks' sounds: choosing one loads it in Live (in place of the track's instrument)."""

    def fixed(self, track: int) -> str | None:
        return None

    def sounds(self, track: int) -> list[tuple[str, str]]:
        kinds = self.dev.kinds
        drums = 0 < track <= len(kinds) and kinds[track - 1] == "drums"
        return [(f.group, f.name) for f in choices(self.dev) if drums or not f.drums_only]

    def set_sound(self, track: int, name: str, group: str | None = None) -> str:
        favs = [f for f in choices(self.dev)
                if _norm(f.name) == _norm(name) and (group is None or _norm(f.group) == _norm(group))]
        if not favs:
            names = ", ".join(f.name for f in [*guide(), *favorites()]) or "none yet: Settings, Ableton Live: favorites"
            raise ValueError(f"no favorite {name!r} (instrument guide and favorites: {names})")
        f, d = favs[0], self.dev
        try:
            res = d.rq("load", track=track, path=f.path, program=f.program, timeout=LOAD_TIMEOUT_S)
        except LiveGone:
            raise
        except RuntimeError as e:
            raise ValueError(f"{f.name}: {e}") from e
        d.loaded[track] = (f.name, res.get("instrument"), res.get("program"))
        write_loaded(d.loaded)
        d._refresh()
        return f.name


class _Mixer(_Part):
    def muted(self, track: int) -> bool:
        return bool(self.dev.info(track)["mute"])

    def set_muted(self, track: int, muted: bool) -> bool:
        return bool(self.dev.mix(track, mute=bool(muted))["mute"])

    def soloed(self) -> set[int]:
        d = self.dev
        return {t for t in range(1, d.count() + 1) if d.state["tracks"][t - 1]["solo"]} if d.state else set()

    def set_soloed(self, tracks: set[int]) -> set[int]:
        for t in range(1, self.dev.count() + 1):
            if bool(self.dev.info(t)["solo"]) != (t in tracks):
                self.dev.mix(t, solo=t in tracks)
        return self.soloed()

    def level(self, track: int) -> MixValue:
        return _level(self.dev.info(track)["db"])

    def set_level(self, track: int, value: int) -> MixValue:
        db = None if value <= LEVEL_MIN else max(LEVEL_MIN + 1, min(LEVEL_MAX, int(value))) / 10
        return _level(self.dev.mix(track, db=db)["db"])

    def pan(self, track: int) -> MixValue | None:
        return _pan(self.dev.info(track)["pan"])

    def set_pan(self, track: int, value: int) -> MixValue:
        return _pan(self.dev.mix(track, pan=max(-50, min(50, int(value))) / 50)["pan"])


class _Tempo(_Part):
    def tempo(self) -> float | None:
        st = self.dev.state
        return float(st["tempo"]) if st else None

    def time_signature(self) -> tuple[int, int]:
        st = self.dev.state
        return tuple(st["signature"]) if st else (4, 4)

    def tempo_range(self) -> tuple[float, float, float] | None:
        return (20.0, 999.0, 0.01) if self.dev.connected else None

    def set_tempo(self, bpm: float) -> float:
        return self.dev.set_tempo(bpm)

    def tempo_note(self) -> str | None:
        return None


class _Keys(_Part):
    """Live 12's scale (one for the set) and Ostinato's project key, kept in step by the session."""

    def available(self) -> bool:
        st = self.dev.state
        return bool(st and st.get("scale") is not None)

    def device_key(self) -> tuple[int, str] | None:
        st = self.dev.state
        return key_of(st.get("scale")) if st else None

    def device_key_text(self) -> str:
        sc = (self.dev.state or {}).get("scale")
        if not sc:
            return "no scale (Live 12 has scales)"
        return f"{SC.NOTE_NAMES[sc['root'] % 12]} {sc['name']}" + ("" if sc["mode"] else " (Scale Mode off)")

    def set_device_key(self, root: int, scale: str) -> None:
        try:
            self.dev.set_scale(root, scale)
        except RuntimeError as e:
            raise ValueError(str(e)) from None


class _Transport(_Part):
    def available(self) -> bool:
        return self.dev.connected

    def playing(self, fresh: bool = False) -> bool | None:
        st = self.dev.state
        return bool(st and st.get("playing")) if self.dev.connected else False

    def set_playing(self, how: str) -> bool:
        if not self.dev.connected:
            raise RuntimeError(self.dev.why() or "Ableton Live is not connected")
        return self.dev.play(how == "play" or (how == "toggle" and not self.playing()))

    def details(self) -> dict:
        return {"playing": self.playing()}


class _Changes(_Part):
    def subscribe(self, fn: Callable[[DeviceEvent], None]) -> None:
        self.dev.listeners.append(fn)


# ---------------------------------------------------------------------- the backend

class LiveBackend(Backend):
    name = "ableton_live"
    title = "Ableton Live"
    firmware = "Ableton Live"
    virtual = False
    instructions = """\
Ableton Live is the device: Ostinato's track n plays on Live's n-th MIDI track (audio and group tracks are not
counted), in its first clip slot (the first scene's row), with the instrument loaded there in Live. A track's sound can be
chosen here from the user's favorites (Settings, Ableton Live: favorites; ostinato_instruments lists them, ostinato_set_instrument loads one): it is
loaded in Live in place of the track's instrument, for a plug-in with one of its programs; any other instrument is
chosen in Live itself, and an instrument changed in Live is kept. Ostinato writes the clip each of its tracks plays into that row and launches it
(scenes and clips are started in Ostinato); Live's other clips are left alone. Edits made in Live to that row's clips,
and Live's mute, solo, level, pan, tempo and scale (Live 12: the project's key), come back into Ostinato's project. Drum tracks send General MIDI drum notes
(36 kick, 38 snare, 42 closed hat ...), as Live's Drum Racks have them.
Nothing is written into Live's set before the user confirms it (each time Live connects, and after another project is
opened): ostinato_status then says what the set has and what would be replaced. Tell the user, and only once they
agree call ostinato_connect(confirm=True).
Choosing sounds: for each instrument a piece needs (bongos, nylon guitar, bass...), look it up first with
ostinato_instrument_guide (the user's choice of plug-in and preset for it, whatever the style) and load its entry with
ostinato_set_instrument; don't load instruments for Ostinato's tracks with other tools that load into Live. Only for
an instrument the guide doesn't have, choose from ostinato_instruments, and offer to add the choice to the guide
(ostinato_instrument_guide_set)."""

    def __init__(self):
        d = self.dev = _Live()
        self.connection = _Connection(d)
        self.tracks = _Tracks(d)
        self.writer = _Writer(d)
        self.reader = _Reader(d)
        self.instruments = _Instruments(d)
        self.sounds = _Sounds(d)
        self.mixer = _Mixer(d)
        self.tempo = self.tempo_control = _Tempo(d)
        self.keys = _Keys(d)
        self.transport = _Transport(d)
        self.changes = _Changes(d)

    def start(self) -> None:
        self.dev.open()

    def stop(self) -> None:
        self.dev.close()

    def setups(self) -> list:
        return [LiveSetup]

    def extra_tools(self) -> list[tuple[Callable, dict]]:
        import anyio
        from mcp.types import ToolAnnotations

        dev = self.dev

        async def ostinato_instrument_guide(instrument: str | None = None, check: bool = True) -> str:
            """The instrument guide (Settings, Ableton Live): what the user wants loaded in Live for a generic
            instrument, whatever the style ("Bongos (traditional)" -> a plug-in and its program). Look an instrument
            up here before choosing a sound for it: instrument = what the music needs ("bongos", "requinto", "nylon
            guitar", "upright bass"), matched by the entries' names and aliases; omitted: every entry. Each entry
            says the kind of track it is for (if given), the user's notes, and whether Live's browser has it now
            (check=False: not asked). Load an entry with ostinato_set_instrument(track, its name). Nothing found:
            choose from ostinato_instruments, and offer the user to add the choice (ostinato_instrument_guide_set)."""
            def run() -> str:
                entries = guide()
                if not entries:
                    return ("The instrument guide is empty (Settings, Ableton Live: instrument guide). Choose from "
                            "ostinato_instruments; ostinato_instrument_guide_set adds an entry.")
                if instrument is None or not str(instrument).strip():
                    return "\n".join([f"Instrument guide ({len(entries)}):"] + describe_guide(dev, entries, check))
                hits = find_in_guide(instrument, entries)
                if not hits:
                    return (f"Nothing for {instrument!r} in the instrument guide (it has: "
                            f"{', '.join(e.name for e in entries)}). Choose from ostinato_instruments.")
                return "\n".join([f"Instrument guide for {instrument!r}:"] + describe_guide(dev, hits, check)
                                 + ["Load one with ostinato_set_instrument(track, its name)."])
            return await anyio.to_thread.run_sync(run)

        async def ostinato_instrument_guide_set(instrument: str, path: str | None = None,
                                                aliases: list[str] | None = None, notes: str | None = None,
                                                kind: str | None = None) -> str:
            """Add or change an entry of the instrument guide (saved in the user's settings): instrument = a generic
            name ("Bongos (traditional)"); path = where it is in Live's browser, as a favorite is written
            ("plugins/VST3/Vendor/Percussion | Bongos Natural": a plug-in and one of its programs;
            "drums/Latin Kit"; "user_library/Presets/Instruments/My Pad"); omitted: kept as it is; "" removes the
            entry. aliases: other names it is asked for by ("bongo"); notes: for whoever writes its notes (range,
            which keys); kind: "melodic" or "drums" (the kind of Ostinato track it is for). Only when the user asks
            or agrees. While Live is connected, a path its browser does not have is refused."""
            def run() -> str:
                return set_guide(dev, instrument, path, aliases, notes, kind)
            try:
                return await anyio.to_thread.run_sync(run)
            except ValueError as e:
                return f"Not changed: {e}"

        return [(ostinato_instrument_guide, {"name": "ostinato_instrument_guide", "annotations": ToolAnnotations(
                    readOnlyHint=True, openWorldHint=False)}),
                (ostinato_instrument_guide_set, {"name": "ostinato_instrument_guide_set", "annotations": ToolAnnotations(
                    readOnlyHint=False, destructiveHint=False, idempotentHint=True, openWorldHint=False)})]

    def held(self, at: str, bar: float, tracks: list[int] | None = None):
        return self.dev.held(at, bar, tracks)

    def position(self) -> dict | None:
        """Where Live plays now (see Session.playhead), with "at": time.monotonic(); None: not playing."""
        d = self.dev
        p = d.pos
        if p is None or not p.get("playing") or not d.connected:
            return None
        n = d.count()
        clips = {int(t): v for t, v in (p.get("clips") or {}).items()}
        origins = [p["beat"] - clips[t] if t in clips else p["beat"] for t in range(1, n + 1)]
        sw = d.switch
        return {"playing": True, "beat": p["beat"], "tempo": p["tempo"], "at": p["at"],
                "origin": origins[0] if origins else 0.0, "origins": origins,
                "switch_at": sw["at"] if sw else None, "switch_tracks": sw["tracks"] if sw else None}

    def cue(self) -> dict | None:
        return self.dev.cue

    def set_track_kinds(self, kinds: list[str]) -> None:
        self.dev.set_kinds(kinds)

    def setup_changed(self, cls) -> None:
        if cls is LiveSetup and self.dev.wanted and self.dev.connected:  # (not connected: only when asked)
            self.dev.open()
            self.dev.reshift()  # (the setting "transpose": the tracks it moves now)
            self.dev.emit(DeviceEvent("connection", None, "settings applied"))
