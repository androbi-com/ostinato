"""The session: Ostinato's sequence (ostinato.project), and the device that plays it.

- Ostinato's sequence is what is read and written here (the tools, the page, generative mode), with undo: before each
  write the track's pattern is kept (up to 30 a track), and undo writes it back;
- the live link: what Ostinato's sequence holds is written to the device (its patterns with the grooves applied, its
  sounds, mix and tempo), at once, while the sequence fits the device; a device that can be read and tells of its own
  edits gives those edits back while linked. The device's limits are Ostinato's while it is connected. Where
  the device holds something else when it is connected, the link waits: send Ostinato's sequence to it, or take the
  device's (send_to_device / take_from_device);
- the change log: the device's own notices (changes capability) and this session's writes, generative runs ...;
- the generative engine (ostinato.generative.engine), when the backend can write;
- the keys of the tracks (ostinato.keys), kept in step with a device that has keys of its own (its keys win when it
  is read or changed there; a key changed here is written to it).
"""
from __future__ import annotations

import json
import logging
import math
import threading
import time
from collections import Counter, deque
from contextlib import contextmanager
from dataclasses import dataclass, field
from fractions import Fraction
from typing import Any

from .model import (FEEL_UNIT, LEVEL_DB_MAX, LEVEL_DB_MIN, clamp_lag, DeviceEvent, Grid, Groove, GrooveUse, Key, Meter,
                    MixValue, PoolGroove, Sequence, TrackFeel, TrackInfo, WriteLimits, WriteReport, ostinato_limits)
from .music import fit as FIT
from .project import Clip
from .music import meter as MT

log = logging.getLogger("ostinato.session")

MAX_UNDO = 30


@dataclass
class LogEntry:
    version: int
    at: float
    kind: str
    track: int | None
    text: str
    source: str
    detail: dict[str, Any] = field(default_factory=dict)


class NotSupported(RuntimeError):
    pass


_NUM = r"([+-]?\d+(?:[.,]\d+)?)"


def _mix_target(cur: MixValue, spec, relative: bool, what: str) -> int:
    """A level / pan as the user says it -> a value on the device's scale (clamped)."""
    import re

    clamp = lambda v: max(cur.min, min(cur.max, int(round(v))))
    if isinstance(spec, bool):
        raise ValueError(f"not a {what}: {spec!r}")
    if isinstance(spec, (int, float)):
        return clamp(cur.value + spec if relative else spec)
    s = str(spec).strip().lower().replace(" ", "")
    num = lambda x: float(x.replace(",", "."))
    if what == "pan":
        side = max(abs(cur.min), abs(cur.max))  # 100% of one side
        if s in ("c", "center", "centre", "mid", "middle"):
            return clamp(0)
        if s in ("l", "left", "r", "right"):
            return clamp(-side if s[0] == "l" else side)
        if m := re.fullmatch(r"([lr])(\d+(?:[.,]\d+)?)%?", s):
            pct = num(m.group(2))
            return clamp((-pct if m.group(1) == "l" else pct) * side / 100)
        if m := re.fullmatch(_NUM + "%", s):
            return clamp(num(m.group(1)) * side / 100)
        if m := re.fullmatch(_NUM, s):
            return clamp(num(m.group(1)))
        raise ValueError(f"not a pan: {spec!r} (e.g. center, L30, R50, -30%, +50%)")
    if s in ("off", "mute", "silent") and not relative:
        return clamp(cur.min)
    if m := re.fullmatch(_NUM + "db", s):
        if cur.db_zero is None or not cur.db_step:
            raise ValueError("this track's level has no dB scale: give a percentage (e.g. 75%)")
        d = num(m.group(1))
        if relative:
            base = cur.value if cur.value > cur.min else cur.db_zero - 24 / cur.db_step  # (from OFF: from -24 dB)
            return clamp(base + d / cur.db_step)
        return clamp(cur.db_zero + d / cur.db_step)
    if m := re.fullmatch(_NUM + "%", s):
        v = num(m.group(1)) * (cur.max - cur.min) / 100
        return clamp(cur.value + v if relative else cur.min + v)
    if m := re.fullmatch(_NUM, s):
        return clamp(cur.value + num(m.group(1)) if relative else num(m.group(1)))
    raise ValueError(f"not a level: {spec!r} (e.g. -12dB, 75%, off; relative: +3dB, -10%)")


class Session:
    def __init__(self, backend, previous: "Session | None" = None):
        """previous: the session of the device used before: its log goes on (so does its numbering, which the page
        and ostinato_changes follow), and the state loaded from a file stays loaded. Undo does not."""
        from .devicemap import MappedBackend

        self.backend = MappedBackend(backend, self)  # (Ostinato's track numbers: ostinato.devicemap)
        backend = self.backend
        self.history: dict[int, list[tuple[str, Sequence]]] = {}  # a sequence's id -> its undo (newest last)
        self._aside: set[int] = set()  # tracks edited on a clip they do not play (on_clip): kept off the device
        self.log_entries: deque[LogEntry] = deque(maxlen=500)
        self.version = 0
        if previous is not None:
            with previous._log_lock:
                self.log_entries.extend(previous.log_entries)
                self.version = previous.version
        self._lock = threading.RLock()  # writes and undo history
        self._log_lock = threading.Lock()  # the log only: the device's threads log while holding its own lock
        import queue

        self._device_jobs: queue.Queue = queue.Queue()  # (the device's notices, taken on our own thread)
        threading.Thread(target=self._device_worker, name="session-device", daemon=True).start()
        if backend.changes is not None:
            backend.changes.subscribe(self._on_device)
        # the scene started last, as a SavedState (ostinato.states)
        self.loaded = previous.loaded if previous is not None else None
        from .project import Project

        # the project in use (kept over a change of device; on the first start, what the virtual device kept before
        # it was a player, if anything, else empty: ostinato.projects), and the link to the device
        self.project = previous.project if previous is not None else Project.load()
        if self.project.name_clips_once():
            self.project.save()
        first = self.project.fresh
        self.project.fresh = False
        for x in self.project.converted:
            self.log("state", None, f"project {self.project.name!r} converted: {x}")
        self.project.converted = []
        self.link, self.link_why = "off", None  # "on": written to the device as it changes; "waits": see link_why
        self._take_old_files()  # (signatures and grooves kept per kind of device, before they were the sequence's)
        self._signatures = self._load_signatures()  # track -> its fixed time signature (the others: auto)
        from .keys import KeyStore

        self.keys = KeyStore(holder=self.project)
        if backend.keys is not None and not backend.connection.not_ready():
            self.take_device_keys()  # (the device's keys win)
        self._load_grooves()  # the groove (Ostinato's: written into the tracks as timing offsets)
        # the first start (no sequence of Ostinato's yet): what the device holds, once it can be read; else empty
        self._fresh = first and backend.reader is not None
        if first:
            self.project.save()
        self.attach()
        from .generative.engine import GenerativeEngine

        self.engine = GenerativeEngine(self)
        if self.loaded is None and self.project.scene:
            try:
                self.loaded = self._scene_state(self.project.scene)
            except ValueError as e:
                log.warning("the project's current scene: %s", e)

    def close(self) -> None:
        """Another device is used from now on."""
        self._device_jobs.put(None)
        if self.engine is not None:
            self.engine.close()

    # ---------------------------------------------------------- the log
    def log(self, kind: str, track: int | None, text: str, detail: dict | None = None, source: str = "server") -> None:
        with self._log_lock:
            self.version += 1
            self.log_entries.append(LogEntry(self.version, time.time(), kind, track, text, source, detail or {}))

    def _on_device(self, ev: DeviceEvent) -> None:
        """A notice from the device (on its own thread, which may hold the device's lock: what it asks of the
        session is done on the session's own thread, _device_worker, so neither waits for the other)."""
        self.log(ev.kind, ev.track, ev.text, ev.detail, source="device")
        self._device_jobs.put(ev)

    def _device_worker(self) -> None:
        while True:
            ev = self._device_jobs.get()
            if ev is None:
                return
            try:
                self._take_device_event(ev)
            except Exception:
                log.exception("a notice from the device")

    def _take_device_event(self, ev: DeviceEvent) -> None:
        if ev.kind == "switched":
            self.cued_name = None
            return
        try:
            if ev.kind == "reload" or (ev.kind == "connection" and ev.text in ("everything read", "ready")):
                self.attach()
            elif self.link == "on" and self.backend.reader is not None and ev.kind in ("sequence", "parameter") \
                    and ev.track:  # (an edit made on the device: into Ostinato's sequence)
                with self._lock:
                    self._take_track(ev.track)
                    self.project.save()
            elif self.link == "on" and ev.kind == "parameter" and not ev.track and self.backend.tempo is not None:
                bpm = self.backend.tempo.tempo()  # (a global: the tempo may have been turned there)
                if bpm and bpm != self.project.tempo:
                    self.project.tempo = float(bpm)
                    self.project.save()
        except Exception:
            log.exception("taking the device's edit")
        if self.backend.keys is None:
            return
        try:  # (a device's own keys: theirs win)
            params = getattr(self.backend.keys, "params", ())  # (the device's parameters that change its keys)
            if ev.kind == "parameter" and ev.track and (ev.detail or {}).get("label") in params:
                self.take_device_keys([ev.track])
            elif ev.kind == "reload" or (ev.kind == "connection" and ev.text == "everything read"):
                self.take_device_keys()
        except Exception:
            log.exception("the device's keys")

    def events_since(self, version: int) -> list[LogEntry]:
        with self._log_lock:
            return [e for e in self.log_entries if e.version > version]

    # ---------------------------------------------------------- reading
    def not_ready(self) -> str | None:
        return self.backend.connection.not_ready()

    def tracks(self) -> list[TrackInfo]:
        return [TrackInfo(t.track, t.name, t.kind, self.instrument(t.track)) for t in self.project.tracks]

    def track_info(self, track: int) -> TrackInfo:
        for t in self.tracks():
            if t.track == track:
                return t
        raise ValueError(f"no track {track} (Ostinato's sequence has {len(self.tracks())})")

    # ---------------------------------------------------------- adding and removing tracks
    def add_track(self, kind: str = "melodic", source: str = "server") -> int:
        """A new, empty track at the end (melodic or drums; the plainest sound: a piano, the standard kit). -> its
        number."""
        kind = "drums" if kind == "drums" else "melodic"
        with self._lock:
            t = self.project.add_track(kind)
            hit = self._plain_sound(kind)
            if hit:
                t.sound_group, t.sound = hit
            t.clip.name = "\0"
            t.clip.name = t.next_clip_name()  # (after its sound)
            self._grids_seen = None
            self.project.save()
            self._after_tracks_changed()
        self.log("tracks", t.track, f"track {t.track} added ({'drums' if kind == 'drums' else 'melodic'})",
                 source=source)
        return t.track

    def remove_track(self, track: int, source: str = "server") -> str:
        """Take a track out of the project (its pattern, sound, mix, key, groove); the ones after it move up
        one, with all that is theirs. Not the last one. -> what was done."""
        self.track_info(track)
        self._check_disarmed()
        if len(self.project.tracks) < 2:
            raise ValueError("a project has at least one track")
        with self._lock:
            kind = self.project.track(track).kind
            self._drop_track(track)
            self.project.save()
            self._after_tracks_changed()
        what = f"track {track} ({'drums' if kind == 'drums' else 'melodic'}) removed" + (
            f"; tracks {track + 1}.. moved up one" if track <= len(self.project.tracks) else "")
        self.log("tracks", None, what, source=source)
        return what

    def move_track(self, track: int, to: int, source: str = "server") -> str:
        """Track `track` becomes track `to` (e.g. one up: to = track - 1), with all that is its own (pattern, sound,
        mix, key, groove, undo); the ones between move one place to make room. -> what was done."""
        self.track_info(track)
        self._check_disarmed()
        n = len(self.project.tracks)
        if not 1 <= to <= n:
            raise ValueError(f"track {track} cannot move to {to} (the sequence has tracks 1-{n})")
        if to == track:
            return f"track {track} stays where it is"
        from .project import moved_to

        with self._lock:
            kind = self.project.track(track).kind
            self.project.move_track(track, to)
            self._renumber(lambda t: moved_to(t, track, to))
            self.project.save()
            self._after_tracks_changed()
        lo, hi, by = (to, track - 1, "+1") if to < track else (track + 1, to, "-1")
        what = f"track {track} ({'drums' if kind == 'drums' else 'melodic'}) moved to {to}" + (
            f"; track {to} moved to {track}" if lo == hi else f"; tracks {lo}-{hi} renumbered ({by})")
        self.log("tracks", to, what, source=source)
        return what

    def _drop_track(self, track: int) -> None:
        """A track out, and everything kept per track renumbered with it (project.renumber)."""
        from .project import renumber

        self.project.remove_track(track)
        self._renumber(lambda t: None if t == track else renumber(t, track))

    def _renumber(self, where) -> None:
        """Everything kept per track (but the project's tracks) to its new number: where(old) -> new, or None (gone)."""
        def moved(d: dict) -> dict:
            return {where(t): v for t, v in d.items() if where(t) is not None}

        self._assign = moved(self._assign)
        self._rendered = moved(self._rendered)
        self._feels = moved(self._feels)
        self._use = GrooveUse(self._use.all, sorted(where(t) for t in self._use.tracks if where(t) is not None))
        self._grids_seen = None
        self._signatures = moved(self._signatures)
        self.project.signatures = {t: str(m) for t, m in sorted(self._signatures.items())}
        eng = getattr(self, "engine", None)
        if eng is not None:
            with eng._lock:
                eng._series = moved(eng._series)
        self._save_grooves()

    def _after_tracks_changed(self) -> None:
        """Tracks added or removed: while linked, the device gets Ostinato's sequence again (where it fits)."""
        if self.link == "on":
            bad = {t: w for t, w in self.fit_report().items() if w}
            if bad:
                self.link, self.link_why = "waits", "Ostinato's sequence does not fit the device: " + "; ".join(
                    f"track {t}: {w}" for t, w in bad.items())
            else:
                self._push_all()

    def read(self, track: int, refresh: bool = False) -> Sequence:
        """The track's pattern in Ostinato's sequence (without the groove: that is applied on the device)."""
        self.track_info(track)
        seq = self.project.track(track).seq.copy()
        seq.meter = self._meter_of(track, seq.length)
        return seq

    def track_kinds(self) -> list[str]:
        """Each track's kind ("melodic" / "drums"), track 1 first."""
        project = getattr(self, "project", None)
        return [t.kind for t in project.tracks] if project is not None else []

    def device_choice(self, device_tracks: list | None = None) -> list[int]:
        """The tracks a device with tracks of its own plays (Project.device_tracks; by default the first melodic
        tracks and the first drum track: ostinato.devicemap)."""
        from . import devicemap as DM

        dev = device_tracks if device_tracks is not None else self.backend.device_tracks()
        kinds = self.track_kinds()
        chosen = self.project.device_tracks.get(self.backend.name)
        if chosen is None:
            return DM.default_choice(kinds, dev)
        try:
            return DM.check_choice(chosen, kinds, dev)
        except ValueError:
            return DM.default_choice(kinds, dev)

    def plays_on_device(self, track: int) -> bool:
        return self.backend.device_track(track) is not None

    def device_choice_info(self) -> dict | None:
        """For a device with tracks of its own (not one that takes any number): its tracks, how many of each kind
        it plays, the tracks of Ostinato's it plays (chosen or by default) and on which of its tracks. None: it plays
        them all."""
        b = self.backend
        if b.tracks is None or getattr(b.real, "flexible_tracks", False):
            return None
        dev = b.device_tracks()
        return {"device": [{"track": t.track, "kind": t.kind} for t in dev],
                "max": {"melodic": sum(1 for t in dev if t.kind != "drums"),
                        "drums": sum(1 for t in dev if t.kind == "drums")},
                "chosen": self.device_choice(dev), "default": self.project.device_tracks.get(b.name) is None,
                "map": {str(o): d for o, d in b.to_device().items()}}

    def set_device_tracks(self, tracks: list[int] | None, source: str = "server") -> str:
        """The tracks of Ostinato's sequence a device with tracks of its own plays (e.g. the FM-1: three melodic
        and one drum track), on its tracks of their kind in order; None: the default (the first melodic tracks, the
        first drum track). While linked, the device gets them at once. -> in words."""
        from . import devicemap as DM

        b = self.backend
        if b.tracks is None or getattr(b.real, "flexible_tracks", False):
            raise ValueError("this device plays every track of the sequence: there is nothing to choose")
        with self._lock:
            if tracks is None:
                self.project.device_tracks.pop(b.name, None)
            else:
                self.project.device_tracks[b.name] = DM.check_choice(list(tracks), self.track_kinds(),
                                                                     b.device_tracks())
            self.project.save()
            self._after_tracks_changed()
        m = b.to_device()
        what = ("the device plays " + (", ".join(f"track {o} (on its track {d})" for o, d in sorted(m.items()))
                                       or "no track"))
        self.log("link", None, what, source=source)
        return what

    def limits(self, track: int) -> WriteLimits:
        """What a track's pattern can be: the connected device's limits (they are Ostinato's while it is connected),
        or Ostinato's own (model.ostinato_limits)."""
        if self.backend.writer is not None:
            return self.backend.writer.limits(track)
        return ostinato_limits(self.track_info(track).kind == "drums")

    # ---------------------------------------------------------- the live link
    # Ostinato's sequence is written to the device as it changes, while linked ("on"). The link waits where the
    # sequence does not fit the device, where the device is not ready, or where a device that can be read holds
    # something else (send_to_device / take_from_device then). A device that cannot be read (the virtual device) holds
    # nothing of its own: it is given the sequence when it connects.
    def link_state(self) -> dict:
        return {"link": self.link, "why": self.link_why, "fits": self.fit_report()}

    def transfer_report(self) -> dict:
        """For the Transfer section: the device and what it gives back, the link, and per track whether Ostinato's
        pattern fits the device (its limits), and how far the device rounds the timing (grooves, the notes' own
        offsets: the largest difference, in % of a step; None where it plays them exactly)."""
        from . import states as S
        from .music import fit as FIT

        b = self.backend
        st = b.connection.status()
        ready = not b.connection.not_ready()
        fits = self.fit_report()
        grids = self._raw_grids()
        on = self._on_device_tracks()
        tracks = []
        for t in self.project.tracks:
            lim = b.writer.limits(t.track) if b.writer is not None and t.track in on else None
            timing = None
            if lim is not None and lim.offset and lim.offset_unit is not None and t.seq.grid is not None:
                want = self._wanted(t.track, grids) if self.groove_supported() else None
                q = t.seq.grid.step
                worst = Fraction(0)
                for e in t.seq.events:
                    exact = e.offset + (want.lag(e.start) if want is not None else 0)
                    worst = max(worst, abs(FIT.device_offset(exact, q, lim) - exact))
                timing = round(float(worst / q) * 100, 2)
            tracks.append({
                "track": t.track, "kind": t.kind, "sound": self.instrument(t.track),
                "steps": t.seq.grid.steps if t.seq.grid else None, "grid": t.seq.grid.name if t.seq.grid else None,
                "notes_max": max((len(e.notes) for e in t.seq.events), default=0),
                "on_device": t.track in on, "device_track": b.device_track(t.track), "fits": fits.get(t.track),
                "timing": timing,
                "limits": None if lim is None else {
                    "max_steps": lim.max_steps, "grids": list(lim.grids), "max_notes": lim.max_notes,
                    "offset_unit": None if lim.offset_unit is None else float(lim.offset_unit * 100)}})
        exact = bool(b.states and b.states.exact_supported())
        backups = []  # (the device's exact copies are in exports: files, not listed)
        return {"device": {"title": b.title, "firmware": st.get("firmware"), "virtual": bool(getattr(b, "virtual", False)),
                           "ready": ready, "why_not": b.connection.not_ready(), "writes": b.writer is not None,
                           "reads": b.reader is not None, "feedback": b.reader is not None and b.changes is not None,
                           "exact": exact},
                "link": self.link, "why": self.link_why, "tracks": tracks, "choice": self.device_choice_info(),
                "can_send": ready and b.writer is not None and not any(fits.values()),
                "can_take": ready and b.reader is not None, "backups": backups}

    def fit_report(self) -> dict[int, str | None]:
        """Per track: why its pattern does not fit the device (None: it does)."""
        b = self.backend
        if b.writer is None:
            return {t.track: "this device cannot be written to" for t in self.project.tracks}
        dev = {t.track: t.kind for t in b.tracks.list_tracks()} if b.tracks else {}
        out = {}
        for t in self.project.tracks:
            if dev and t.track not in dev:
                out[t.track] = None  # (not played on the device: chosen on the Transfer tab)
            elif dev and (dev[t.track] == "drums") != (t.kind == "drums"):
                out[t.track] = f"the device's track {t.track} is a {'drum' if dev[t.track] == 'drums' else 'melodic'} track"
            else:
                out[t.track] = FIT.fits(t.seq, b.writer.limits(t.track))
        return out

    def attach(self) -> str:
        """(Re)consider the link to the device: on where it can be, else why it waits. -> the link."""
        b = self.backend
        with self._lock:
            self.link, self.link_why = "off", None
            if self._fresh and not b.connection.not_ready():  # (the first start: the device's sequence is Ostinato's)
                self._fresh = False
                self._take_all()
                self.project.save()
            if b.writer is None:
                self.link_why = "this device cannot be written to"
            elif b.connection.not_ready():
                self.link, self.link_why = "waits", b.connection.not_ready()
            elif any(self.fit_report().values()):
                bad = {t: w for t, w in self.fit_report().items() if w}
                self.link, self.link_why = "waits", "Ostinato's sequence does not fit the device: " + "; ".join(
                    f"track {t}: {w}" for t, w in bad.items())
            elif b.reader is not None and not self._device_same():
                self.link, self.link_why = "waits", ("the device holds something else: send Ostinato's sequence to it, "
                                                     "or take the device's")
            else:
                self.link = "on"
                if b.reader is None:
                    self._push_all()
                else:
                    self._push_settings()
        return self.link

    def _device_same(self) -> bool:
        """Does the device (one that can be read) hold Ostinato's patterns?"""
        from .states import same_notes

        b = self.backend
        if getattr(b.real, "flexible_tracks", False) and [t.kind for t in b.device_tracks()] != self.track_kinds():
            return False
        on = self._on_device_tracks()
        for t in self.project.tracks:
            if t.track not in on:
                continue
            dev = self._from_device(t.track, b.reader.read(t.track))
            if not same_notes(dev, t.device_seq()) or dev.grid != t.seq.grid:
                return False
        real = b.real
        for d in self._unused_device_tracks():
            if real.reader.read(d).sounding():
                return False
        return True

    def _unused_device_tracks(self) -> list[int]:
        """The device's tracks that play none of Ostinato's (its numbers)."""
        used = set(self.backend.to_device().values())
        return [t.track for t in self.backend.device_tracks() if t.track not in used]

    def _fit_tracks_to_device(self) -> None:
        """Before taking the device's sequence: enough tracks of each kind for all of the device's (a device that
        takes any number of tracks: its tracks, as many and of the kinds it has)."""
        b = self.backend
        dev = b.device_tracks()
        if not dev:
            return
        if getattr(b.real, "flexible_tracks", False):
            kinds = ["drums" if t.kind == "drums" else "melodic" for t in dev]
            while len(self.project.tracks) > len(kinds):
                self._drop_track(len(self.project.tracks))
            for t, k in zip(self.project.tracks, kinds):
                t.kind = k
            for k in kinds[len(self.project.tracks):]:
                self.project.add_track(k)
            return
        if self.project.device_tracks.get(b.name) is not None:
            return  # (the tracks chosen for it)
        for want in ("melodic", "drums"):
            need = sum(1 for t in dev if (t.kind == "drums") == (want == "drums"))
            have = sum(1 for k in self.track_kinds() if k == want)
            for _ in range(need - have):
                self.project.add_track(want)

    def send_to_device(self, source: str = "server") -> str:
        """Ostinato's sequence onto the device (what it held is replaced), and the link on. ValueError where the
        sequence does not fit it. -> what was done."""
        bad = {t: w for t, w in self.fit_report().items() if w}
        if bad:
            raise ValueError("Ostinato's sequence does not fit the device: "
                             + "; ".join(f"track {t}: {w}" for t, w in bad.items()))
        with self._lock:
            self._push_all()
            self.link, self.link_why = "on", None
        self.log("link", None, "Ostinato's sequence sent to the device; linked", source=source)
        return "sent to the device; linked"

    def take_from_device(self, source: str = "server") -> str:
        """The device's patterns, sounds, mix and tempo into Ostinato's sequence (undo per track brings the notes
        back), and the link on. -> what was done."""
        if self.backend.reader is None:
            raise NotSupported("this device has nothing to take: it holds no sequence of its own")
        with self._lock:
            for t in self.project.tracks:
                h = self.history.setdefault(t.active, [])
                h.append(("take from the device", t.seq.copy()))
                del h[:-MAX_UNDO]
            self._take_all()
            self.project.save()
            self.link, self.link_why = "on", None
            self._sync()
        self.log("link", None, "the device's sequence taken into Ostinato; linked", source=source)
        return "taken from the device; linked"

    def _on_device_tracks(self) -> list[int]:
        """The tracks of Ostinato's sequence the device has."""
        b = self.backend
        dev = {t.track for t in b.tracks.list_tracks()} if b.tracks else None
        return [t.track for t in self.project.tracks if dev is None or t.track in dev]

    def _take_all(self) -> None:
        b = self.backend
        self._fit_tracks_to_device()
        for t in self._on_device_tracks():
            self._take_track(t)
        if b.tempo is not None and b.tempo.tempo():
            self.project.tempo = float(b.tempo.tempo())

    def _take_track(self, track: int) -> None:
        """The device's pattern (without the groove on it), sound and mix of a track into Ostinato's sequence."""
        b = self.backend
        t = self.project.track(track)
        kind = next((x.kind for x in b.tracks.list_tracks() if x.track == track), None) if b.tracks else None
        if kind is not None:  # (the device's kind of track)
            t.kind = "drums" if kind == "drums" else "melodic"
        if b.reader is not None and not t.stopped:  # (stopped: the device's is empty, the sequence stays)
            seq = self._from_device(track, b.reader.read(track))
            seq.meter = None
            t.seq = seq
        if b.instruments is not None and not self._sound_fixed(track):
            old = t.clip_base()
            t.sound = b.instruments.instrument(track) or t.sound
            if t.clip_base() != old:
                self.project.rename_auto_clips(t, was=old)  # (named after its sound: the device's)
        if b.mixer is not None:
            t.muted = bool(b.mixer.muted(track))
            t.level_db = self._to_level(b.mixer.level(track))
            pan = b.mixer.pan(track)
            t.pan = self._to_pan(pan) if pan is not None else t.pan

    def _push_all(self) -> None:
        """Everything of Ostinato's sequence onto the device: patterns (grooves applied), sounds, mix, tempo."""
        b = self.backend
        set_kinds = getattr(b.real, "set_track_kinds", None)
        if set_kinds is not None:
            set_kinds(self.track_kinds())
        grids = self._raw_grids()
        on = self._on_device_tracks()
        if b.writer is not None:
            from .project import empty_seq

            kinds = {t.track: t.kind for t in b.device_tracks()}
            for d in self._unused_device_tracks():
                b.real.writer.write(d, empty_seq(kinds.get(d) == "drums"), "not used by Ostinato's sequence")
        for t in self.project.tracks:
            if t.track not in on:
                continue
            want = self._wanted(t.track, grids) if self.groove_supported() else None
            b.writer.write(t.track, self._shifted(t.device_seq(), want, 1), "Ostinato's sequence")
            self._rendered[t.track] = want
        self._push_settings()
        self._save_grooves()
        self.log("link", None, f"Ostinato's sequence written to the device ({', '.join(f'track {t}' for t in on)})")

    def _push_settings(self) -> None:
        """Sounds, mix and tempo of Ostinato's sequence onto the device, where it differs and the device has them."""
        b = self.backend
        on = self._on_device_tracks()
        for t in self.project.tracks:
            if t.track not in on:
                continue
            try:
                if b.sounds is not None and t.sound and b.instruments is not None \
                        and not self._sound_fixed(t.track) and b.instruments.instrument(t.track) != t.sound:
                    b.sounds.set_sound(t.track, t.sound, t.sound_group)
            except (ValueError, RuntimeError) as e:
                self.log("link", t.track, f"sound {t.sound!r} not on the device: {e}")
            if b.mixer is not None:
                try:
                    if b.mixer.muted(t.track) != t.muted:
                        b.mixer.set_muted(t.track, t.muted)
                    lv = b.mixer.level(t.track)
                    if self._from_level(lv, t.level_db) != lv.value and not lv.inactive:
                        b.mixer.set_level(t.track, self._from_level(lv, t.level_db))
                    pn = b.mixer.pan(t.track)
                    if pn is not None and self._to_pan(pn) != t.pan and not pn.inactive:
                        b.mixer.set_pan(t.track, self._from_pan(pn, t.pan))
                except (ValueError, RuntimeError) as e:
                    self.log("link", t.track, f"mix not on the device: {e}")
        c = b.tempo_control
        if c is not None and c.tempo_range() is not None and b.tempo is not None and not c.tempo_note():
            r = c.tempo_range()
            want = max(r[0], min(r[1], self.project.tempo))
            if b.tempo.tempo() != want:
                c.set_tempo(want)

    # ---- the mix: Ostinato's (a level in dB, a pan -100..100), and a device's own scales
    @staticmethod
    def _to_level(v: MixValue) -> float | None:
        """A device's level in dB (None: off); a scale without dB, as a fader's share (40 log10)."""
        from .project import clamp_db

        if v.value <= v.min:
            return None
        db = v.to_db()
        if db is None:
            share = (v.value - v.min) / ((v.max - v.min) or 1)
            db = 40 * math.log10(share) if share > 0 else None
        return clamp_db(db)

    @staticmethod
    def _from_level(v: MixValue, db: float | None) -> int:
        """A level in dB on a device's scale (its nearest value)."""
        if db is None:
            return v.min
        if v.db_zero is None or not v.db_step:
            return max(v.min + 1, min(v.max, round(v.min + (v.max - v.min) * 10 ** (db / 40))))
        return max(v.min + 1, min(v.max, v.db_zero + round(db / v.db_step)))

    @staticmethod
    def _to_pan(v: MixValue) -> int:
        mid = (v.min + v.max) / 2
        half = (v.max - v.min) / 2 or 1
        return max(-100, min(100, round((v.value - mid) * 100 / half)))

    @staticmethod
    def _from_pan(v: MixValue, pan: int) -> int:
        mid = (v.min + v.max) / 2
        half = (v.max - v.min) / 2
        return round(mid + pan * half / 100)

    @staticmethod
    def _level_value(db: float | None) -> MixValue:
        """A level on Ostinato's own scale: tenths of a dB, LEVEL_DB_MIN (off) .. LEVEL_DB_MAX, 0 dB at 0."""
        from .project import db_text

        lo, hi = round(LEVEL_DB_MIN * 10) - 1, round(LEVEL_DB_MAX * 10)
        return MixValue(lo if db is None else round(db * 10), lo, hi, db_text(db), 0, 0.1)

    @staticmethod
    def _pan_value(pan: int) -> MixValue:
        return MixValue(pan, -100, 100, "C" if pan == 0 else f"{'L' if pan < 0 else 'R'}{abs(pan)}")

    # ---------------------------------------------------------- time signatures
    # Ostinato's: kept in its sequence (the device does not know them).
    def _load_signatures(self) -> dict[int, Meter]:
        out = {}
        for t, text in (self.project.signatures or {}).items():
            try:
                m = MT.parse(text)
            except ValueError:
                m = None
            if m is not None:
                out[int(t)] = m
        return out

    def _save_signatures(self) -> None:
        self.project.signatures = {t: str(m) for t, m in sorted(self._signatures.items())}
        self.project.save()

    def _take_old_files(self) -> None:
        """Before they were the sequence's, the time signatures (signatures.json) and the grooves (grooves.json) were
        kept per kind of device: the first time, they are taken into Ostinato's sequence (the section of the device
        in use, else the virtual device's, else any), and what was written into this device stays its own
        (_rendered: <its folder>/rendered.json)."""
        from .config import config_dir

        def section(name: str) -> dict | None:
            try:
                data = json.loads((config_dir() / name).read_text(encoding="utf-8"))
            except (OSError, ValueError):
                return None
            if not isinstance(data, dict) or not data:
                return None
            return data.get(self.backend.name) or data.get("virtual_gm") or next(iter(data.values()))

        changed = False
        if self.project.signatures is None:
            sigs = {}
            try:
                for t, v in (section("signatures.json") or {}).items():
                    if MT.parse(str(v)) is not None:
                        sigs[int(t)] = str(v)
            except (AttributeError, TypeError, ValueError) as e:  # (a broken file: none taken)
                log.warning("signatures.json: %s", e)
                sigs = {}
            self.project.signatures = sigs
            changed = True
        if self.project.grooves is None:
            old = section("grooves.json")
            old = dict(old) if isinstance(old, dict) else {}
            old.pop("rendered", None)
            self.project.grooves = old
            changed = True
        if changed:
            self.project.save()

    def _meter_of(self, track: int, length) -> Meter:
        fixed = self._signatures.get(track)
        if fixed is not None:
            return fixed
        others = []
        if len(MT.candidates(length)) > 1:  # (only then do the other tracks matter)
            for t in self.tracks():
                if t.track == track:
                    continue
                m = self._signatures.get(t.track)
                if m is None:
                    c = MT.candidates(self.project.track(t.track).seq.length)
                    m = c[0] if len(c) == 1 else None
                if m is not None:
                    others.append(m)
        return MT.guess(length, others)

    def signature_setting(self, track: int) -> str:
        """"auto", or the fixed signature ("6/8")."""
        return str(self._signatures.get(track, MT.AUTO))

    def set_signature(self, track: int, signature: str, source: str = "server") -> tuple[str, Meter]:
        """signature: "auto" or one of meter.CHOICES. The notes do not change. -> (the setting before, the signature
        now in force)."""
        self.track_info(track)
        m = MT.parse(signature)
        with self._lock:
            before = self.signature_setting(track)
            if m is None:
                self._signatures.pop(track, None)
            else:
                self._signatures[track] = m
            if before != self.signature_setting(track):
                self._save_signatures()
        now = self.read(track).meter
        if before != self.signature_setting(track):
            self.log("signature", track, f"time signature {now}" + (" (auto)" if m is None else ""), source=source)
        return before, now

    def round_unit(self, track: int) -> Fraction:
        """How far a written pattern is rounded up: whole bars of a fixed signature, else whole beats."""
        m = self._signatures.get(track)
        return m.bar if m is not None else Fraction(1)

    def set_length(self, track: int, steps: int | None = None, div: str | None = None,
                   source: str = "server") -> tuple[WriteReport, int]:
        """The pattern's number of steps and / or step length (a name of the device's, "1/16"). The notes stay on
        their steps (another step length makes them faster or slower); those past the new end go (undo brings them
        back). -> (the write report, the notes removed)."""
        if self.engine is not None and track in self.engine.armed:
            raise ValueError(f"generative mode is armed on track {track}: disarm it first")
        with self._lock:
            seq = self.read(track)
            lim = self.limits(track)
            if seq.grid is None:
                raise NotSupported("this device's patterns have no steps")
            name = div or seq.grid.name
            step = seq.grid.step if div is None else lim.grids.get(div)
            if step is None:
                raise ValueError(f"no step length {div!r}: use one of {', '.join(lim.grids)}")
            if isinstance(steps, bool) or (steps is not None and not isinstance(steps, int)):
                raise ValueError(f"not a number of steps: {steps!r}")
            n = seq.grid.steps if steps is None else steps
            if n < 1 or (lim.max_steps is not None and n > lim.max_steps):
                raise ValueError(f"a pattern has 1..{lim.max_steps or 'any number of'} steps, not {n}")
            new, removed = seq.copy(), 0
            k = step / seq.grid.step
            new.grid, new.length = Grid(step, n, name), step * n
            new.events = []
            for e in seq.copy().events:
                e.start, e.length, e.offset = e.start * k, e.length * k, e.offset * k
                if e.start >= new.length:
                    removed += len(e.notes)
                    continue
                e.length = min(e.length, new.length - e.start)
                new.events.append(e)
            report = self.write(track, new, f"length {n} steps of {name}", source=source)
        return report, removed

    # ---------------------------------------------------------- keys
    def _melodic(self) -> list[int]:
        return [t.track for t in self.tracks() if t.kind != "drums"]

    def key(self, track: int) -> Key | None:
        """The track's key (None: drums). Where the device has the same key, as it says it (e.g. how CHORD mode
        made it natural minor)."""
        if track not in self._melodic():
            return None
        k = self._key_in_force(track)
        dk = self.backend.keys.key(track) if self.backend.keys else None
        if dk is not None and (dk.root % 12, dk.scale) == (k.root, k.scale):
            return dk
        return k

    def _key_in_force(self, track: int) -> Key:
        """The key of the clip the track has active, where it has one of its own; else the project's."""
        own = self.project.track(track).clip.key
        return Key(*own) if own else self.keys.key()

    def clip_key(self, track: int, clip: int | str) -> tuple[int, str] | None:
        """A clip's own key (None: it has the project's)."""
        return self.project.track(track).find(clip).key

    def set_clip_key(self, track: int, clip: int | str, root=None, scale: str | None = None, own: bool = True,
                     source: str = "server") -> tuple[str, list[str]]:
        """A clip's own key (root, scale; one of them alone keeps the other), or own=False: it has the project's key
        again. A device with keys gets it while the track has the clip active. -> (what it is now, notes: what the
        device could not take)."""
        from . import keys as KY

        if track not in self._melodic():
            self.track_info(track)
            raise ValueError(f"track {track} is a drum track: its clips have no key")
        with self._lock:
            t = self.project.track(track)
            c = t.find(clip)
            if own:
                cur = c.key or self.keys.shared
                new = KY.parse(cur[0] if root is None else root, cur[1] if scale is None else scale)
            else:
                new = None
            what = (f"clip {c.name!r} of track {track}: " + (KY.text(new) if new
                    else f"the project's key ({KY.text(self.keys.shared)})"))
            if new == c.key:
                return what, []
            c.key = new
            self.project.save()
            notes = self._push_keys([track]) if c.id == t.active and track not in self._aside else []
        self.log("key", track, what, source=source)
        return what, notes

    def all_keys(self) -> dict[int, Key]:
        return {t: self.key(t) for t in self._melodic()}

    def shared_key(self) -> Key:
        return Key(*self.keys.shared)

    def own_key(self, track: int) -> bool:
        """Whether the clip the track plays has a key of its own (else: the project's)."""
        return track in self._melodic() and self.project.track(track).clip.key is not None

    def set_key(self, track: int | None, root=None, scale: str | None = None, shared: bool = False,
                source: str = "server") -> tuple[str, list[str]]:
        """track None: the project's key (root, scale), for every clip without a key of its own. A track: the key of
        the clip it plays (set_clip_key: root, scale; one of them alone keeps the other), or shared=True: that clip
        has the project's key again. A device with keys gets them. -> (what the key is now, notes: what the device
        could not take)."""
        from . import keys as KY

        if track is not None:
            if track not in self._melodic():
                self.track_info(track)
                raise ValueError(f"track {track} is a drum track: it has no key")
            return self.set_clip_key(track, self.project.track(track).active, root, scale, not shared, source)
        cur = self.keys.shared
        with self._lock:
            k = KY.parse(cur[0] if root is None else root, cur[1] if scale is None else scale)
            changed = self.keys.set_shared(k)
            affected = [t for t in self._melodic() if self.project.track(t).clip.key is None]
            what = f"the project's key: {KY.text(k)}"
            notes = self._push_keys(affected) if changed else []
        if changed:
            self.log("key", None, what, source=source)
        return what, notes

    def set_key_text(self) -> str:
        """The keys in words: the project's, and the playing clips' own."""
        from . import keys as KY

        own = [f"track {t} {KY.text(self.project.track(t).clip.key)}" for t in self._melodic() if self.own_key(t)]
        return f"{KY.text(self.keys.shared)}" + (f"; clips with their own: {', '.join(own)}" if own else "")

    def _push_keys(self, tracks: list[int]) -> list[str]:
        """Ostinato's keys onto a device that has keys. -> what it could not take."""
        put = getattr(self.backend.keys, "set_key", None)
        if put is None:
            return []
        notes = []
        for t in tracks:
            try:
                n = put(t, self._key_in_force(t))
            except (ValueError, RuntimeError) as e:
                n = f"not written to the device: {e}"
            if n:
                notes.append(f"track {t}: {n}")
        return notes

    def take_device_keys(self, tracks: list[int] | None = None) -> bool:
        """The keys of a device that has its own (all its melodic tracks, or these): they win. -> changed."""
        if self.backend.keys is None:
            return False
        got = {}
        for t in (tracks or self._melodic()):
            k = self.backend.keys.key(t)
            if k is not None:
                got[t] = (k.root % 12, k.scale)
        if not got:
            return False
        # all its tracks: the most common key is the project's (the first track's on a tie); a key that differs from
        # the project's goes to the clip the track plays, as its own (one with a key of its own takes the device's)
        changed = False
        if tracks is None:
            count = Counter(k for t, k in got.items() if self.project.track(t).clip.key is None)
            if count:
                top = max(count.values())
                changed |= self.keys.set_shared(next(k for _, k in sorted(got.items()) if count.get(k) == top))
        for t, k in got.items():
            c = self.project.track(t).clip
            new = c.key if c.key == k else (None if c.key is None and k == self.keys.shared else k)
            if new != c.key:
                c.key, changed = new, True
        if changed:
            self.project.save()
            self.log("key", None if tracks is None else tracks[0], "keys from the device", source="device")
        return changed

    def instrument(self, track: int) -> str | None:
        """The track's sound by name: Ostinato's sequence's, or else what the device has."""
        t = self.project.track(track)
        if t.sound and not self._sound_fixed(track):
            return t.sound
        return self.backend.instruments.instrument(track) if self.backend.instruments else None

    def _sound_fixed(self, track: int) -> str | None:
        """Why the device's sound is not chosen from here (e.g. an external instrument), else None."""
        fixed = getattr(self.backend.sounds, "fixed", None)
        return fixed(track) if fixed is not None else None

    def tempo(self) -> float | None:
        """Ostinato's tempo; while linked to a device that follows an external clock, that clock's."""
        if self.link == "on" and self.tempo_note() and self.backend.tempo is not None:
            return self.backend.tempo.tempo()
        return self.project.tempo

    def tempo_range(self) -> tuple[float, float, float] | None:
        """(min, max, step) in BPM: the device's (Ostinato's: 20..300)."""
        c = self.backend.tempo_control
        r = c.tempo_range() if c is not None else None
        return r if r is not None else (20.0, 300.0, 1.0)

    def tempo_note(self) -> str | None:
        c = self.backend.tempo_control
        return c.tempo_note() if c is not None else None

    def set_tempo(self, bpm: float, relative: bool = False, source: str = "server") -> tuple[float | None, float]:
        """bpm: beats (quarter notes) per minute; relative: change the tempo by that much. Clamped to the device's
        range. -> (before, after, as the device took it)."""
        r = self.tempo_range()
        try:
            target = float("nan") if isinstance(bpm, bool) else float(bpm)
        except (TypeError, ValueError):
            target = float("nan")
        if not math.isfinite(target):
            raise ValueError(f"not a tempo: {bpm!r} (a number of BPM, e.g. 120)")
        before = self.tempo()
        if relative:
            if before is None:
                raise ValueError("the current tempo is not known: give the tempo itself")
            target += before
        after = round(max(r[0], min(r[1], target)), 2)
        c = self.backend.tempo_control
        if self.link == "on" and c is not None and c.tempo_range() is not None:
            after = c.set_tempo(after)
        self.project.tempo = float(after)
        self.project.save()
        self.log("tempo", None, f"tempo {after:g} BPM" + (f" (was {before:g})" if before is not None else ""),
                 source=source)
        return before, after

    # ---------------------------------------------------------- groove
    # The groove is Ostinato's, not the device's: one groove, and which tracks play it (model.GrooveUse: all of them,
    # or tracks chosen one by one). It is kept here, per kind of device (<config>/grooves.json), and written into the
    # tracks as per-step timing offsets (Event.offset), which every device with `WriteLimits.offset` plays (as finely
    # as its offset_unit). What is on the device is the notes' own offsets plus the groove written into that track (_rendered):
    # read() takes the groove off, write() puts the wanted one on, so everything above sees the notes without it.
    # Its steps are edited only while every track has the same step length (its length divides every track's); "all"
    # is switched on only by the user, while every track fits (a length
    # change switches it off), a track only while its length fits the groove.
    def groove_supported(self) -> bool:
        """Grooves are Ostinato's; a device plays them where it plays timing offsets (all of them, every track)."""
        b = self.backend
        return b.writer is None or all(b.writer.limits(t.track).offset for t in self.project.tracks)

    def _need_groove(self) -> None:
        if not self.groove_supported():
            raise NotSupported("this device cannot play timing offsets, so it has no groove")

    def _load_grooves(self) -> None:
        self._groove: Groove | None = None  # the one groove for all (mode "one")
        self._use = GrooveUse()
        self._mode = "one"  # "one": one groove for all (the tracks chosen); "pool": per-track grooves, from the pool
        self._pool: list[PoolGroove] = []  # the per-track grooves (mode "pool")
        # track -> what it plays in per-track mode: a pool groove (its id), or a measured preset (its name), fitted to
        # the track's steps; none: straight
        self._assign: dict[int, int | str] = {}
        self._rendered: dict[int, Groove | None] = {}  # track -> the groove written into it on this device
        self._feels: dict[int, TrackFeel] = {}  # track -> its push / lay back (the default: none)
        self._bypass = False  # every groove off for now (all kept): to compare with straight
        self._grids_seen: dict[int, tuple] | None = None  # the tracks' lengths the use was last checked against
        data = self.project.grooves or {}
        try:
            self._groove_from(data)
            self._bypass = bool(data.get("bypass"))
        except (ValueError, KeyError, TypeError, AttributeError) as e:
            log.warning("the sequence's grooves: %s", e)
        self._rendered = self._load_rendered()

    def _rendered_path(self):
        from .config import backend_dir

        return backend_dir(self.backend.name) / "rendered.json"

    def _load_rendered(self) -> dict[int, Groove | None]:
        """What was written into this device's tracks as grooves (to take it off what is read back from it)."""
        from .config import config_dir

        try:
            data = json.loads(self._rendered_path().read_text(encoding="utf-8"))
        except FileNotFoundError:  # (kept in grooves.json before)
            try:
                data = (json.loads((config_dir() / "grooves.json").read_text(encoding="utf-8"))
                        .get(self.backend.name) or {}).get("rendered") or {}
            except (OSError, ValueError, AttributeError):
                data = {}
        except (OSError, ValueError) as e:
            log.warning("rendered.json: %s", e)
            data = {}
        try:
            return {int(t): Groove.from_dict(g) if g else None for t, g in data.items()}
        except (ValueError, KeyError, TypeError) as e:
            log.warning("rendered.json: %s", e)
            return {}

    def _groove_data(self) -> dict:
        """The grooves as kept (Ostinato's sequence, a saved one): both modes' setups and the tracks' feels."""
        return {"groove": self._groove.to_dict() if self._groove else None, "use": self._use.to_dict(),
                "mode": self._mode, "pool": [p.to_dict() for p in self._pool],
                "assign": {str(t): i for t, i in sorted(self._assign.items())},
                "feels": {str(t): f.to_dict() for t, f in sorted(self._feels.items())}}

    def _groove_from(self, data: dict) -> None:
        """The grooves from _groove_data (not the rendered ones, nor the bypass); older data too (_groove_normal)."""
        d = self._groove_normal(data)
        self._groove = Groove.from_dict(d["groove"]) if d.get("groove") else None
        self._use = GrooveUse.from_dict(d.get("use"))
        self._mode = d["mode"]
        self._pool = [PoolGroove.from_dict(x) for x in d["pool"]]
        self._assign = {int(t): i for t, i in d["assign"].items()}
        self._feels = {int(t): TrackFeel.from_dict(f) for t, f in d["feels"].items()
                       if not TrackFeel.from_dict(f).default}

    @classmethod
    def _groove_normal(cls, data: dict) -> dict:
        """Grooves as _groove_data keeps them, from data of this version or an older one. Kept before the pool (a
        track's own groove, with "plays"): a measured preset (by its name, or else by its steps: saved before the
        preset had a name) is played as it is, any other own groove becomes a groove of the pool; by its track, where
        it was on. Per-track grooves then."""
        from .music import grooves as GR

        mode = "pool" if data.get("mode") == "pool" else "one"
        pool = [dict(x) for x in data.get("pool") or []]
        assign = {str(t): i if isinstance(i, str) else int(i) for t, i in (data.get("assign") or {}).items()}
        feels = {}
        for t, f in (data.get("feels") or {}).items():
            feels[str(t)] = {"offset": int((f or {}).get("offset") or 0)}
            if not (isinstance(f, dict) and f.get("groove")):
                continue
            g = Groove.from_dict(f["groove"])
            p = GR.by_name().get(g.name) or cls._measured_like(g)
            on = f.get("plays", True)
            if p is not None and not p.user:  # (a measured preset: played as it is)
                if on:
                    assign[str(t)] = p.name
            else:
                titles = {x["title"].lower() for x in pool}
                title, n = cls._short(p.label) if p else f"Track {t}", 2
                base = title
                while title.lower() in titles:
                    title, n = f"{base} {n}", n + 1
                pid = max((int(x["id"]) for x in pool), default=0) + 1
                pool.append(PoolGroove(pid, title, g).to_dict())
                if on:
                    assign[str(t)] = pid
            mode = "pool"
        ids = {int(x["id"]) for x in pool}
        assign = {t: i for t, i in assign.items() if isinstance(i, str) or i in ids}
        return {"groove": data.get("groove"), "use": data.get("use") or GrooveUse().to_dict(), "mode": mode,
                "pool": pool, "assign": assign, "feels": {t: f for t, f in feels.items() if f["offset"]}}

    @staticmethod
    def _measured_like(g: Groove):
        """The measured preset whose steps the groove has (on its step length), or None. A groove kept before grooves
        were exact (whole 1/64 of a step) is the preset it rounds to."""
        from .music import grooves as GR

        coarse = all((v * 64).denominator == 1 for v in g.values)
        for p in GR.all_presets():
            f = GR.fit(p, g.step) if not p.user else None
            if f is not None and (f.values == list(g.values)
                                  or coarse and [round(v * 64) for v in f.values] == [v * 64 for v in g.values]):
                return p
        return None

    def _groove_summary(self, data: dict | None = None) -> str:
        """In a few words: the mode and its grooves (now, or as in data from _groove_data, of any version)."""
        return self.groove_summary_of(self._groove_data() if data is None else data)

    @classmethod
    def groove_summary_of(cls, data: dict, feels: bool = False) -> str:
        """In a few words: the mode and its grooves as in data from _groove_data (of any version); feels: the
        tracks' push / lay back too."""
        from .music import grooves as GR

        d = cls._groove_normal(data)
        pushed = "; ".join(f"track {t} {'laid back' if f['offset'] > 0 else 'pushed'} {abs(f['offset']) * 100 / 64:.1f}%"
                           for t, f in sorted(d["feels"].items(), key=lambda x: int(x[0]))) if feels else ""
        return cls._groove_words(d, GR) + (f"; {pushed}" if pushed else "")

    @classmethod
    def _groove_words(cls, d: dict, GR) -> str:
        if d["mode"] == "pool":
            names = [x["title"] for x in d["pool"] if int(x["id"]) in d["assign"].values()]
            names += sorted({cls._short(GR.by_name()[i].label) for i in d["assign"].values()
                             if isinstance(i, str) and i in GR.by_name()})
            return "per-track grooves (" + (", ".join(names) or "every track straight") + ")"
        g = Groove.from_dict(d["groove"]) if d.get("groove") else None
        return g.text() if g else "straight"

    def _save_grooves(self) -> None:
        """The grooves into Ostinato's sequence; what was written into this device, into its own file."""
        self.project.grooves = {**self._groove_data(), "bypass": self._bypass}
        self.project.save()
        path = self._rendered_path()
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps({str(t): g.to_dict() if g else None for t, g in sorted(self._rendered.items())},
                                       indent=1), encoding="utf-8")
        except OSError as e:
            log.warning("saving %s: %s", path, e)

    def _from_device(self, track: int, dev: Sequence) -> Sequence:
        """A track as the device holds it, back in Ostinato's terms: the groove written into it taken off, and where
        a step's timing is what Ostinato's exact timing rounds to on this device (its offset_unit), Ostinato's exact
        timing (an edit made on the device: its own timing, the groove taken off)."""
        from .music import fit as FIT

        want = self._rendered.get(track)
        lim = self.backend.writer.limits(track) if self.backend.writer is not None else None
        mine = {e.start: e for e in self.project.track(track).seq.events}
        out = dev.copy()
        q = dev.grid.step if dev.grid is not None else Fraction(1, 4)
        for e in out.events:
            lag = want.lag(e.start) if want is not None else Fraction(0)
            p = mine.get(e.start)
            if p is not None and lim is not None and FIT.device_offset(p.offset + lag, q, lim) == e.offset:
                e.offset = p.offset
            else:
                e.offset = e.offset - lag
        return out

    @staticmethod
    def _shifted(seq: Sequence, groove: Groove | None, sign: int) -> Sequence:
        """The sequence with the groove's lag added (sign 1) or taken off (-1) its events' offsets."""
        if groove is None:
            return seq
        out = seq.copy()
        for e in out.events:
            e.offset = e.offset + sign * groove.lag(e.start)
        return out

    @staticmethod
    def _same_groove(a: Groove | None, b: Groove | None) -> bool:
        """The same timing (a preset's name aside)."""
        key = lambda g: None if g is None else (tuple(g.values), g.step)
        return key(a) == key(b)

    def _raw_grids(self) -> dict[int, Grid | None]:
        return {t.track: t.seq.grid for t in self.project.tracks}

    def _live_grids(self) -> dict[int, Grid | None]:
        """The grids of the tracks that play a clip (a stopped track plays none: a groove does not have to fit it)."""
        return {t.track: t.seq.grid for t in self.project.tracks if not t.stopped}

    def _wanted(self, track: int, grids: dict[int, Grid | None]) -> Groove | None:
        """What the track plays: the one groove for all (where it plays it), or in per-track mode the pool's groove
        chosen for it (where it fits the track), with the track's push / lay back added. Bypassed: straight."""
        if self._bypass:
            return None
        f = self._feels.get(track)
        base = self._played(track, grids)
        return self._with_offset(base, f.offset if f is not None else 0, grids.get(track))

    def _played(self, track: int, grids: dict[int, Grid | None]) -> Groove | None:
        """The groove the track plays (its push / lay back aside; the bypass aside)."""
        if self._mode == "pool":
            a = self._assign.get(track)
            if isinstance(a, str):  # (a measured preset, on the track's steps)
                return self._preset_on(a, grids.get(track))
            p = self._pool_entry(a)
            return p.groove if p is not None and p.groove.fits(grids.get(track)) else None
        # ("all": while it fits every track that plays a clip, and this one)
        live = {t: g for t, g in grids.items() if not self.project.track(t).stopped}
        live[track] = grids.get(track)
        return self._groove if self._use.plays(self._groove, track, live) else None

    @staticmethod
    def _preset_on(name: str, grid: Grid | None) -> Groove | None:
        """The preset fitted to the grid's step length, where it goes onto that track (else None)."""
        from .music import grooves as GR

        p = GR.by_name().get(name)
        g = GR.fit(p, grid.step) if p is not None and grid is not None else None
        return g if g is not None and g.fits(grid) else None

    def measured_for(self, track: int) -> list[str]:
        """The measured presets that go onto the track as it is (its step length and length): per-track grooves."""
        from .music import grooves as GR

        grid = self.grids().get(track)
        return [p.name for p in GR.all_presets() if not p.user and self._preset_on(p.name, grid) is not None]

    @staticmethod
    def _with_offset(base: Groove | None, offset: Fraction, grid: Grid | None) -> Groove | None:
        """A groove with every step moved by `offset` (FEEL_UNIT beats), exactly, kept in its range; none: a constant
        one."""
        if not offset:
            return base
        if base is None:
            step = grid.step if grid is not None else Fraction(1, 4)
            v = clamp_lag(offset * FEEL_UNIT / step)
            return Groove([v, v], step)
        add = offset * FEEL_UNIT / base.step
        return Groove([clamp_lag(v + add) for v in base.values], base.step)

    def _check_lengths(self) -> None:
        """A track's length changed (here or on the device): "all" is switched off, a track that no longer fits loses
        the groove (GrooveUse.after_lengths), and the tracks are written again where that changes them."""
        if (self._groove is None and not self._feels and not self._pool) or not self.groove_supported():
            return
        with self._lock:
            now = self._live_grids()
            key = {t: (g.steps, g.step) if g else None for t, g in now.items()}
            seen = self._grids_seen
            old = {t: Grid(k[1], k[0]) if k else None for t, k in seen.items()} if seen is not None else None
            if old is not None and self._groove is not None and self._plays_otherwise(old, now):
                # (every track's grid: a stopped track keeps its place in the groove while its clip fits)
                use = self._use.after_lengths(self._groove, old, self._raw_grids())
                if use != self._use:
                    self._use = use
                    self._save_grooves()
                    self.log("groove", None, "a track's length changed: the groove is no longer applied to all tracks; "
                             "it plays on " + (", ".join(f"track {t}" for t in use.tracks) or "no track"))
            self._grids_seen = key
            self._sync()

    def _plays_otherwise(self, before: dict[int, Grid | None], now: dict[int, Grid | None]) -> bool:
        """Between two _live_grids: does it change the groove's use? A playing track's length changed, or a track
        started to play a clip the groove does not fit (one it fits changes nothing; a track that stops neither)."""
        def key(g):
            return (g.steps, g.step) if g else None
        return any(t in before and key(before[t]) != key(g) for t, g in now.items()) or             any(t not in before and not self._groove.fits(g) for t, g in now.items())

    def _sync(self, skip: int | None = None) -> None:
        """Write the groove into every track where what is on the device is not what is wanted (not into `skip`;
        only while linked)."""
        with self._lock:
            if self.link != "on":
                self._save_grooves()
                return
            grids = self._raw_grids()
            changed = False
            on = self._on_device_tracks()
            for t in grids:
                if t == skip or t not in on:
                    continue
                want = self._wanted(t, grids)
                if self._same_groove(want, self._rendered.get(t)):
                    self._rendered[t] = want  # (the same timing: only the preset's name may differ)
                    continue
                base = self.project.track(t).device_seq()
                self.backend.writer.write(t, self._shifted(base, want, 1), "groove")
                self._rendered[t] = want
                changed = True
            self._grids_seen = {t: (g.steps, g.step) if g else None for t, g in self._live_grids().items()}
            self._save_grooves()
            if changed:
                self.log("groove", None, "groove written into " + (", ".join(
                    f"track {t}" for t in grids if self._rendered.get(t) is not None) or "no track (all straight)"))

    def groove(self) -> Groove | None:
        self._need_groove()
        return self._groove

    def groove_use(self) -> GrooveUse:
        self._need_groove()
        self._check_lengths()
        return self._use

    def grids(self) -> dict[int, Grid | None]:
        return {t.track: self.read(t.track).grid for t in self.tracks()}

    def playing_grids(self) -> dict[int, Grid | None]:
        """The grids of the tracks that play a clip: what a groove has to fit (a stopped track plays nothing)."""
        return {t: g for t, g in self.grids().items() if not self.project.track(t).stopped}

    def groove_tracks(self) -> list[int]:
        """The tracks that play the groove now (a stopped track plays nothing)."""
        self._need_groove()
        self._check_lengths()
        grids = self.grids()
        return [t for t in self.playing_grids() if self._wanted(t, grids) is not None]

    def groove_grid(self) -> tuple[Grid | None, str | None]:
        """-> (the grid the groove is edited on, None) or (None, why its steps cannot be edited: the tracks' step
        lengths differ). The grid: the tracks' common step length, and as steps the greatest common divisor of their
        lengths (a groove's length must divide it, so that it repeats evenly on every track). Only the tracks that play
        a clip count."""
        grids = self.playing_grids()
        if not grids:
            return None, "no track plays a clip"
        if any(g is None for g in grids.values()):
            return None, "a groove needs a step grid on every track"
        if len({g.step for g in grids.values()}) > 1:
            return None, ("a groove needs every track to have the same step length; now "
                          + ", ".join(f"track {t}: {g.steps} × {g.name}" for t, g in grids.items()))
        first = next(iter(grids.values()))
        common = math.gcd(*(g.steps for g in grids.values()))
        if common < 2:
            return None, ("a groove repeats evenly on every track only if their lengths have a common divisor of 2 or "
                          "more; now " + ", ".join(f"track {t}: {g.steps} × {g.name}" for t, g in grids.items()))
        return Grid(first.step, common, first.name), None

    # The groove edited: the one for all (pool None), or a groove of the pool (its id; on its own grid).
    def _target(self, pool: int | None) -> Groove | None:
        if pool is None:
            return self._groove
        return self._need_pool(pool).groove

    def _target_grid(self, pool: int | None) -> Grid:
        """The grid the edited groove is on: the tracks' common one; a pool's groove, its step length, and as steps
        the greatest common divisor of the lengths of the tracks that play it (none: of every track with that step
        length; none either: 64). ValueError when there is none."""
        if pool is None:
            grid, why = self.groove_grid()
            if why:
                raise ValueError(why)
            return grid
        g = self._need_pool(pool).groove
        grids = self.playing_grids()
        same = {t: gr for t, gr in grids.items() if gr is not None and gr.step == g.step}
        users = [gr for t, gr in same.items() if self._assign.get(t) == pool] or list(same.values())
        if not users:
            return Grid(g.step, 64, f"{float(g.step):g} beats")
        return Grid(g.step, math.gcd(*(gr.steps for gr in users)), users[0].name)

    def _store(self, pool: int | None, before: Groove | None, new: Groove | None, source: str) -> Groove | None:
        if pool is None:
            return self._put_groove(before, new, source)
        with self._lock:
            p = self._need_pool(pool)
            if new is None:
                new = Groove([0] * len(p.groove.values), p.groove.step)
            p.groove = new
            self._sync()
        self.log("groove", None, f"{p.title}: " + new.text() + (f" (preset {new.name})" if new.name else ""),
                 source=source)
        return new

    def _set_feel(self, track: int, f: TrackFeel) -> None:
        if f.default:
            self._feels.pop(track, None)
        else:
            self._feels[track] = f

    def set_groove(self, percents: list[float] | None, res: int = 64, source: str = "server",
                   pool: int | None = None) -> tuple[Groove | None, Groove | None]:
        """percents: per step, % of a step late (+) or early (-), repeated over the pattern; None or []: straight
        (always possible), exactly (res: unused; kept for callers). Only when every track has the same step length, and the
        groove's steps divide every track's length (ValueError otherwise). A new groove (none before) is applied to all
        tracks; changed steps keep the tracks it is applied to. pool: that groove of the pool instead (on its grid;
        None or []: none (a pool's groove: every step at 0)). -> (before, after)."""
        self._need_groove()
        before = self._target(pool)
        new = None
        if percents:
            grid = self._target_grid(pool)
            if grid.steps % len(percents):
                where = "every track" if pool is None else "the tracks that play it"
                raise ValueError(f"a groove of {len(percents)} steps does not repeat evenly on {where}: its "
                                 f"length must divide {grid.steps} ("
                                 + ", ".join(str(n) for n in range(2, min(grid.steps, 64) + 1) if grid.steps % n == 0)
                                 + ")")
            new = Groove.from_percents(percents, grid.step)
        return before, self._store(pool, before, new, source)

    def _put_groove(self, before: Groove | None, new: Groove | None, source: str) -> Groove | None:
        with self._lock:
            self._check_lengths()
            self._groove = new
            if new is not None and before is None:
                self._use = GrooveUse(True, [])
            self._sync()
        self.log("groove", None, (new.text() + (f" (preset {new.name})" if new.name else "")) if new
                 else "groove off (straight)", source=source)
        return new

    def set_groove_straight(self, source: str = "server", pool: int | None = None) -> Groove | None:
        """Every step of the groove (or the pool's) to 0: its length and the tracks that play it stay. Always
        possible. -> the groove (None: there is none)."""
        self._need_groove()
        g = self._target(pool)
        if g is None or not any(g.values):
            return g
        return self._store(pool, g, Groove([0] * len(g.values), g.step), source)

    def set_groove_custom(self, source: str = "server", pool: int | None = None) -> Groove | None:
        """The groove stays as it is, but is no longer a preset: a custom groove. -> the groove."""
        self._need_groove()
        g = self._target(pool)
        if g is None or not g.name:
            return g
        return self._store(pool, g, Groove(list(g.values), g.step), source)

    def groove_presets(self) -> list[tuple[object, bool, str]]:
        """Every preset (music.grooves.Preset), whether it goes onto the tracks now (their common step length and a
        multiple of its cycle), and the sequences it goes onto ("1/4, length N×3; 1/8, length N×6")."""
        from .music import grooves as GR

        grid, _ = self.groove_grid()
        tracks = self.tracks()
        names = self.backend.writer.limits(tracks[0].track).grids if self.backend.writer and tracks else {}
        out = []
        for p in GR.all_presets():
            g = GR.fit(p, grid.step) if grid is not None else None
            out.append((p, g is not None and grid.steps % len(g.values) == 0, GR.compat_text(p, names)))
        return out

    def set_groove_preset(self, name: str, source: str = "server", pool: int | None = None
                          ) -> tuple[Groove | None, Groove | None]:
        """The groove (or the pool's) becomes a preset (music.grooves), fitted to the step length. ValueError when
        the tracks differ in length or the preset does not go onto their steps. -> (before, after)."""
        from .music import grooves as GR

        self._need_groove()
        presets = GR.by_name()
        key = str(name).strip()
        p = presets.get(key) or presets.get(key.lower().replace(" ", "_").replace("-", "_")) or \
            next((x for x in presets.values() if x.label.lower() == key.lower()), None)
        if p is None:
            raise ValueError(f"no groove preset {name!r} (presets: {', '.join(presets)})")
        grid = self._target_grid(pool)
        g = GR.fit(p, grid.step)
        if g is None:
            raise ValueError(f"the preset {p.label!r} does not go onto {grid.name} steps (it was measured on steps of "
                             f"{p.step} beats)")
        if grid.steps % len(g.values):
            raise ValueError(f"the preset {p.label!r} needs a pattern length of a multiple of {len(g.values)} steps")
        before = self._target(pool)
        return before, self._store(pool, before, g, source)

    def set_groove_swing(self, percent: float, source: str = "server", pool: int | None = None
                         ) -> tuple[Groove | None, Groove | None]:
        """A drum machine's swing: every second step of the groove late by `percent` of a step (0: straight), the
        others on time. Only on a pure swing (music.grooves.is_swing: straight is one); its length stays, a new one
        has 2 steps. ValueError otherwise. -> (before, after)."""
        from .music import grooves as GR

        self._need_groove()
        g = self._target(pool)
        if not GR.is_swing(g):
            raise ValueError("the groove is not a pure swing (every second step equally late, the others on time): "
                             "make it straight first")
        n = len(g.values) if g is not None else 2
        p = float(percent)
        if not 0 <= p <= 48.5:
            raise ValueError("a swing is 0% (straight) to 48% of a step late")
        return self.set_groove([p if i % 2 else 0 for i in range(n)], 64, source, pool)

    def save_groove_preset(self, label: str, source: str = "server", pool: int | None = None) -> Groove:
        """The groove (or the pool's) as a preset of the user's (music.grooves.save_user); it is that preset from
        now on. ValueError without a groove. -> the groove."""
        from .music import grooves as GR

        self._need_groove()
        g = self._target(pool)
        if g is None:
            raise ValueError("there is no groove to save (set one first)")
        p = GR.save_user(label, g)
        self.log("groove", None, f"groove saved as preset {p.label!r}", source=source)
        return self._store(pool, g, Groove(list(g.values), g.step, p.name), source)

    def delete_groove_preset(self, name: str, source: str = "server") -> str:
        """Delete a preset of the user's; grooves set from it stay, as custom ones. -> its label."""
        from .music import grooves as GR

        p = GR.delete_user(name)
        for t in [None, *(x.id for x in self._pool)]:
            g = self._target(t)
            if g is not None and g.name == p.name:
                self._store(t, g, Groove(list(g.values), g.step), source)
        self.log("groove", None, f"groove preset {p.label!r} deleted", source=source)
        return p.label

    def step_timing(self) -> dict[int, list[float | None]]:
        """Per track, per step: how far its notes are played from the grid, in % of a step (- early, + late; the
        notes' own offsets and whatever groove the track plays now, its feel included), None where it has no note."""
        self._need_groove()
        out: dict[int, list[float | None]] = {}
        grids = self.grids()
        for t, grid in grids.items():
            if grid is None:
                out[t] = []
                continue
            want = self._wanted(t, grids)
            cells: list[float | None] = [None] * grid.steps
            for e in self.read(t).events:
                i = int(e.start / grid.step)
                if e.muted or not e.notes or not 0 <= i < grid.steps or cells[i] is not None:
                    continue
                lag = e.offset + (want.lag(e.start) if want is not None else 0)
                cells[i] = round(float(lag / grid.step) * 100, 1)
            out[t] = cells
        return out

    def groove_bypassed(self) -> bool:
        return self._bypass

    def set_groove_bypass(self, on: bool, source: str = "server") -> bool:
        """on: every track straight for now (the groove, which tracks play it and the tracks' feels are all kept);
        off: as they were. -> bypassed now."""
        self._need_groove()
        with self._lock:
            if bool(on) == self._bypass:
                return self._bypass
            self._bypass = bool(on)
            self._sync()
        self.log("groove", None, "grooves off: every track straight (kept)" if on else "grooves on again",
                 source=source)
        return self._bypass

    def reset_grooves(self, source: str = "server") -> None:
        """Every groove away: the one for all, the pool and the tracks' push / lay back; grooves on again (no bypass).
        Every track plays straight; the mode stays. (The user's presets stay.)"""
        self._need_groove()
        with self._lock:
            if self._groove is None and not self._feels and not self._bypass and not self._pool:
                return
            self._groove, self._feels, self._use, self._bypass = None, {}, GrooveUse(), False
            self._pool, self._assign = [], {}
            self._sync()
        self.log("groove", None, "grooves reset: every track straight", source=source)

    # ---------------------------------------------------------- per-track feel: push / lay back
    def track_feels(self) -> dict[int, TrackFeel]:
        """The tracks pushed or laid back (the others: on time)."""
        self._need_groove()
        return dict(self._feels)

    def set_track_feel(self, track: int, offset, source: str = "server") -> TrackFeel:
        """The whole track late (+, laid back) or early (-, pushed), in 1/64 of a sixteenth (-32 ..< 32; exactly: a
        Fraction, "5/2"), whatever groove it plays (in either mode). -> the feel."""
        self._need_groove()
        self.track_info(track)
        with self._lock:
            f = self._feels.get(track) or TrackFeel()
            new = TrackFeel(Fraction(offset) if not isinstance(offset, float) else Fraction(repr(offset)))
            if new == f:
                return f
            self._set_feel(track, new)
            self._sync()
        self.log("groove", track, "feel: " + (f"{'laid back' if new.offset > 0 else 'pushed'} "
                                              f"{float(abs(new.offset)) * 100 / 64:.2f}% of a sixteenth"
                                              if new.offset else "on time"), source=source)
        return new

    # ---------------------------------------------------------- the mode, and the pool (per-track grooves)
    def groove_mode(self) -> str:
        """"one": one groove for all (each track plays it or not); "pool": per-track grooves (each track plays a
        measured preset, one of the pool's (the user's grooves), or none)."""
        return self._mode

    def set_groove_mode(self, mode: str, source: str = "server") -> str:
        """Switch between the modes; each keeps its own setup. The first time per-track grooves are chosen (the pool
        empty), the one groove for all goes into the pool, played by the tracks that played it. -> the mode."""
        self._need_groove()
        mode = {"one": "one", "pool": "pool", "per_track": "pool", "per-track": "pool"}.get(str(mode).strip().lower())
        if mode is None:
            raise ValueError('the groove mode is "one" (one groove for all) or "per_track" (grooves from the pool)')
        with self._lock:
            if mode == self._mode:
                return mode
            if mode == "pool" and not self._pool and not self._assign and self._groove is not None:
                from .music import grooves as GR

                grids = self.grids()
                users = [t for t in grids if self._use.plays(self._groove, t, grids)]
                p = GR.by_name().get(self._groove.name)
                if p is not None and not p.user:  # (a measured preset: played as it is)
                    self._assign = {t: p.name for t in users}
                else:
                    self._pool = [PoolGroove(1, self._pool_title(self._short(p.label) if p else "Groove"),
                                             self._groove)]
                    self._assign = {t: 1 for t in users}
            self._mode = mode
            self._sync()
        self.log("groove", None, "one groove for all" if mode == "one" else "per-track grooves", source=source)
        return mode

    def groove_pool(self) -> list[PoolGroove]:
        self._need_groove()
        return list(self._pool)

    def pool_grid(self, pool: int) -> Grid:
        """The grid a groove of the pool is edited on (its step length; as steps, what the tracks playing it allow)."""
        return self._target_grid(pool)

    def groove_assign(self) -> dict[int, int | str]:
        """Per-track grooves: track -> the id of the pool's groove it plays, or the measured preset's name (the
        others: straight)."""
        self._need_groove()
        return dict(self._assign)

    def _pool_entry(self, pool: int | None) -> PoolGroove | None:
        return next((p for p in self._pool if p.id == pool), None)

    def _need_pool(self, pool: int) -> PoolGroove:
        p = self._pool_entry(pool)
        if p is None:
            raise ValueError(f"no groove {pool} in the pool (it has: "
                             + (", ".join(f"{x.id} {x.title!r}" for x in self._pool) or "none") + ")")
        return p

    def find_pool(self, key: int | str) -> PoolGroove:
        """A groove of the pool by its id or its title (case aside). ValueError when there is none."""
        if isinstance(key, int) or str(key).strip().isdigit():
            return self._need_pool(int(key))
        p = next((x for x in self._pool if x.title.lower() == str(key).strip().lower()), None)
        if p is None:
            raise ValueError(f"no groove {key!r} in the pool (it has: "
                             + (", ".join(repr(x.title) for x in self._pool) or "none") + ")")
        return p

    def _next_pool_id(self) -> int:
        return max((p.id for p in self._pool), default=0) + 1

    def _pool_title(self, base: str) -> str:
        """base, or "base 2", "base 3"... where the pool has it already."""
        titles = {p.title.lower() for p in self._pool}
        if base.lower() not in titles:
            return base
        n = 2
        while f"{base} {n}".lower() in titles:
            n += 1
        return f"{base} {n}"

    @staticmethod
    def _short(label: str) -> str:
        """A preset's label without what it says in brackets: "Samba: low band (surdo)" -> "Samba: low band"."""
        return label.split(" (")[0].strip() or label

    @staticmethod
    def _preset_label(g: Groove | None) -> str | None:
        from .music import grooves as GR

        p = GR.by_name().get(g.name) if g is not None and g.name else None
        return p.label if p else None

    def pool_add(self, preset: str | None = None, source: str = "server") -> PoolGroove:
        """A groove of the user's into the pool: a copy of a preset (by name or label; a measured one, to change it),
        fitted to the tracks' step length (where they differ: the first one it goes onto, the most used first), or
        None: a straight one of 2 steps. -> it."""
        from .music import grooves as GR

        self._need_groove()
        grids = [g for g in self.playing_grids().values() if g is not None] or             [g for g in self.grids().values() if g is not None]
        if not grids:
            raise ValueError("a groove needs a track with a step grid")
        steps = sorted({g.step for g in grids}, key=lambda st: -sum(g.step == st for g in grids))
        if preset is None or not str(preset).strip():
            g, title = Groove([0, 0], steps[0], 64), "Groove"
        else:
            presets = GR.by_name()
            key = str(preset).strip()
            p = presets.get(key) or presets.get(key.lower().replace(" ", "_").replace("-", "_")) or \
                next((x for x in presets.values() if x.label.lower() == key.lower()), None)
            if p is None:
                raise ValueError(f"no groove preset {preset!r} (presets: {', '.join(presets)})")
            g = next((x for x in (GR.fit(p, st) for st in steps) if x is not None), None)
            if g is None:
                raise ValueError(f"the preset {p.label!r} does not go onto the tracks' steps (it was measured on "
                                 f"steps of {p.step} beats)")
            title = self._short(p.label)
        with self._lock:
            entry = PoolGroove(self._next_pool_id(), self._pool_title(title), g)
            self._pool.append(entry)
            self._save_grooves()
        self.log("groove", None, f"into the pool: {entry.title} ({g.text()})", source=source)
        return entry

    def pool_remove(self, pool: int | str, source: str = "server") -> PoolGroove:
        """A groove out of the pool; the tracks that played it play straight. -> it."""
        self._need_groove()
        with self._lock:
            p = self.find_pool(pool)
            self._pool = [x for x in self._pool if x.id != p.id]
            self._assign = {t: i for t, i in self._assign.items() if i != p.id or isinstance(i, str)}
            self._sync()
        self.log("groove", None, f"out of the pool: {p.title}", source=source)
        return p

    def assign_groove(self, track: int, pool: int | str | None = None, preset: str | None = None,
                      source: str = "server") -> str | None:
        """Per-track grooves: the track plays a groove of the pool (by id or title), or a measured preset (by name or
        label: preset=, played as it is, on the track's steps), or none (both None: straight). Only where it fits the
        track. -> what it plays (the pool groove's title, the preset's label), or None."""
        from .music import grooves as GR

        self._need_groove()
        self.track_info(track)
        with self._lock:
            grid = self.grids().get(track)
            where = f"track {track}" + (f" ({grid.steps} × {grid.name})" if grid else " (no step grid)")
            if preset is not None and str(preset).strip():
                presets = GR.by_name()
                key = str(preset).strip()
                p = presets.get(key) or presets.get(key.lower().replace(" ", "_").replace("-", "_")) or \
                    next((x for x in presets.values() if x.label.lower() == key.lower()), None)
                if p is None or p.user:
                    raise ValueError(f"no measured preset {preset!r} (the user's grooves are in the pool)")
                if self._preset_on(p.name, grid) is None:
                    raise ValueError(f"the preset {p.label!r} does not go onto {where}")
                self._assign[track], what = p.name, p.label
            elif pool is not None and pool != "":
                e = self.find_pool(pool)
                if not e.groove.fits(grid):
                    raise ValueError(f"{e.title!r} ({len(e.groove.values)} steps of {float(e.groove.step):g} beats) "
                                     f"does not fit {where}")
                self._assign[track], what = e.id, e.title
            else:
                self._assign.pop(track, None)
                what = None
            self._sync()
        self.log("groove", track, f"plays {what}" if what else "plays straight", source=source)
        return what

    def set_groove_use(self, all_tracks: bool | None = None, tracks: dict[int, bool] | None = None,
                       source: str = "server") -> GrooveUse:
        """all_tracks: apply the groove to every track (only when every track's length fits it), or not
        (the tracks that fit keep it, one by one). tracks: {track: on} one by one (only with all_tracks off; on only
        where the track's length fits). ValueError when not possible. -> what plays it now."""
        self._need_groove()
        with self._lock:
            self._check_lengths()
            g, use, grids = self._groove, self._use, self.grids()
            if g is None:
                raise ValueError("there is no groove (set one first)")
            new = GrooveUse(use.all, list(use.tracks))
            if all_tracks is not None and all_tracks != use.all:
                if all_tracks:
                    if not g.fits_all(list(self.playing_grids().values())):
                        _, why = self.groove_grid()
                        raise ValueError(why or f"the groove ({len(g.values)} steps of {float(g.step):g} beats) does "
                                                f"not fit the tracks' length")
                    new = GrooveUse(True, [])
                else:
                    new = GrooveUse(False, [t for t in grids if g.fits(grids[t])])
            if tracks and new.all:  # (one by one from "all": every track that fits, then those given)
                new = GrooveUse(False, [t for t in grids if g.fits(grids[t])])
            for t, on in (tracks or {}).items():
                if t not in grids:
                    raise ValueError(f"no track {t}")
                if on and not g.fits(grids[t]):
                    gr = grids[t]
                    raise ValueError(f"track {t} ({gr.steps} × {gr.name}) does not fit the groove ({len(g.values)} "
                                     f"steps of {float(g.step):g} beats): it needs that step length and a multiple "
                                     f"of its steps")
                new.tracks = sorted(set(new.tracks) | {t}) if on else [x for x in new.tracks if x != t]
            if new != use:
                self._use = new
                self._sync()
                self.log("groove", None, "groove on all tracks" if new.all else
                         "groove on " + (", ".join(f"track {t}" for t in new.tracks) or "no track"), source=source)
            return self._use

    def groove_state(self) -> dict:
        """For a saved state: the groove, its tracks, and what is written into each track on the device."""
        return {**self._groove_data(),
                "rendered": {str(t): g.to_dict() if g else None for t, g in sorted(self._rendered.items())}}

    def _linked_mixer(self, track: int):
        """The device's mixer for a track it plays, while linked (else None: Ostinato's own mix)."""
        return self.backend.mixer if self.link == "on" and self.plays_on_device(track) else None

    def track_muted(self, track: int) -> bool:
        return self.project.track(track).muted

    def set_track_muted(self, track: int, muted: bool) -> bool:
        t = self.project.track(track)
        m = self._linked_mixer(track)
        with self._lock:
            t.muted = bool(m.set_muted(track, muted)) if m is not None else bool(muted)
            self.project.save()
        self.log("mute", track, f"track {'muted' if t.muted else 'unmuted'}")
        return t.muted

    def can_solo(self) -> bool:
        return self.link == "on" and hasattr(self.backend.mixer, "set_soloed")

    def track_soloed(self, track: int) -> bool | None:
        """None: the device has no solo."""
        return track in self.backend.mixer.soloed() if self.can_solo() else None

    def set_track_solo(self, track: int, on: bool, exclusive: bool = False) -> bool:
        """Solo a track (unmuted, if it was muted) or take its solo back; the other tracks' mutes stay. exclusive:
        it is the only soloed track then (the others' solo goes)."""
        if not self.can_solo():
            raise ValueError("this device has no solo")
        self.project.track(track)
        if on and self.track_muted(track):
            self.set_track_muted(track, False)
        m = self.backend.mixer
        with self._lock:
            now = m.set_soloed(({track} if exclusive else m.soloed() | {track}) if on else (m.soloed() - {track}))
        self.log("solo", track, f"track {'soloed' if track in now else 'not soloed'}"
                 + (f" (soloed: {', '.join(map(str, sorted(now)))})" if now else ""))
        return track in now

    def track_level(self, track: int) -> MixValue:
        """On the linked device's scale (it may say the level is not used now), else on Ostinato's."""
        m = self._linked_mixer(track)
        if m is not None:
            return m.level(track)
        return self._level_value(self.project.track(track).level_db)

    def track_pan(self, track: int) -> MixValue | None:
        m = self._linked_mixer(track)
        if m is not None:
            return m.pan(track)
        return self._pan_value(self.project.track(track).pan)

    def set_track_level(self, track: int, level: str | int | float, relative: bool = False,
                        source: str = "server") -> tuple[MixValue, MixValue]:
        """level: "-12dB" (where 0 dB is; on a scale in dB), "75%" (of the range), "off", or a number on the
        scale shown (the linked device's, else Ostinato's). relative: change the level by that much ("+3dB", "-10%",
        "-5"). Clamped to the range. -> (before, after)."""
        t = self.project.track(track)
        m = self._linked_mixer(track)
        before = self.track_level(track)
        target = _mix_target(before, level, relative, "level")
        with self._lock:
            if m is not None:
                after = m.set_level(track, target)
                t.level_db = self._to_level(after)
            else:
                from .project import clamp_db

                t.level_db = clamp_db(None if target <= self._level_value(None).min else target / 10)
                after = self._level_value(t.level_db)
            self.project.save()
        self.log("mix", track, f"level {after.text} (was {before.text})", source=source)
        return before, after

    def set_track_pan(self, track: int, pan: str | int | float, source: str = "server") -> tuple[MixValue, MixValue]:
        """pan: "center", "L30" / "R50" (percent of one side), "left" / "right", "-30%" (left) / "+50%" (right), or
        a number on the scale shown. -> (before, after)."""
        t = self.project.track(track)
        m = self._linked_mixer(track)
        before = self.track_pan(track)
        if before is None:
            raise ValueError(f"track {track} has no pan")
        target = _mix_target(before, pan, False, "pan")
        with self._lock:
            if m is not None:
                after = m.set_pan(track, target)
                t.pan = self._to_pan(after)
            else:
                t.pan = max(-100, min(100, int(target)))
                after = self._pan_value(t.pan)
            self.project.save()
        self.log("mix", track, f"pan {after.text} (was {before.text})", source=source)
        return before, after

    def playing(self, fresh: bool = False) -> bool | None:
        t = self.backend.transport
        return t.playing(fresh) if t is not None and t.available() else None

    def set_playing(self, how: str) -> bool:
        """"play" / "stop" / "toggle" -> playing afterwards."""
        t = self.backend.transport
        if t is None or not t.available():
            raise NotSupported("this device cannot be started / stopped from here")
        if how not in ("play", "stop", "toggle"):
            raise ValueError(f"not play / stop / toggle: {how!r}")
        now = t.set_playing(how)
        self.log("transport", None, "playing" if now else "stopped")
        return now

    def launch_playback(self, source: str = "server") -> str | None:
        """A clip or a scene was started by the user (the grid, a controller, a tool): while nothing plays, the
        playback starts, from the first beat (the setting launch_starts_playback). -> what came of it; None: nothing
        to do (playing already, the setting is off, or the device cannot be started from here)."""
        from . import settings as SE

        if not SE.get("launch_starts_playback") or self.playing(True):
            return None
        t = self.backend.transport
        if t is None or not t.available():
            return None
        try:
            self.set_playing("play")
        except (ValueError, NotSupported) as e:  # (e.g. the virtual device follows a DAW's clock)
            return f"the playback was not started: {e}"
        self.log("transport", None, "playing (a clip or scene was started)", source=source)
        return "the playback starts"

    def sounds(self, track: int) -> list[tuple[str, str]]:
        """The sounds the device offers the track (sounds are named as the device names them)."""
        if self.backend.sounds is None:
            raise NotSupported("this device offers no sounds to choose")
        self.track_info(track)
        return self.backend.sounds.sounds(track)

    def set_sound(self, track: int, name: str, group: str | None = None) -> tuple[str | None, str]:
        """The track's sound, by name (one the device offers; set on it while linked). -> (before, now)."""
        if self.backend.sounds is None:
            raise NotSupported("this device offers no sounds to choose")
        t = self.project.track(track)
        before = self.instrument(track)
        with self._lock:
            if self.link == "on":
                now = self.backend.sounds.set_sound(track, name, group)
            else:
                names = {n.lower(): (g, n) for g, n in self.backend.sounds.sounds(track)}
                if name.lower() not in names:
                    raise ValueError(f"no sound {name!r} on this device")
                group, now = names[name.lower()]
            old = t.clip_base()
            t.sound, t.sound_group = now, group
            self.project.rename_auto_clips(t, was=old)  # (its clips named after its sound: after the new one)
            self.project.save()
        self.log("sound", track, f"sound {now}" + (f" (was {before})" if before else ""))
        return before, now

    # ---------------------------------------------------------- writing, undo
    def write(self, track: int, seq: Sequence, label: str, source: str = "server", key: Key | None = None,
              record: bool = True) -> WriteReport:
        with self._lock:
            drum = self.track_info(track).kind == "drums"
            seq, adapted = FIT.fit(seq, self.limits(track), drum)
            aside = track in self._aside  # (a clip the track does not play: only Ostinato's copy changes)
            grooved = (self._groove is not None or bool(self._pool) or bool(self._feels)) and self.groove_supported() \
                and not aside
            if grooved:
                self._check_lengths()  # (lengths changed on the device first)
            before = self.read(track)
            want = None
            if grooved:  # (the new length may switch "all" off, or take the groove off this track)
                old = self._raw_grids()
                new = {**old, track: seq.grid}
                use = self._use.after_lengths(self._groove, old, new)
                if use != self._use:
                    self._use = use
                    self.log("groove", None, f"track {track}'s length changed: the groove is no longer applied to all "
                             "tracks; it plays on " + (", ".join(f"track {t}" for t in use.tracks) or "no track"))
                want = self._wanted(track, new)  # (in either mode, its push / lay back too)
            old = self.project.track(track).seq
            report = WriteReport(FIT.changed(old, seq), adapted, length_changed=seq.grid.steps != old.grid.steps,
                                 grid_changed=seq.grid.step != old.grid.step)
            self.project.track(track).seq = seq
            self.project.save()
            if self.link == "on" and track in self._on_device_tracks() and not self.project.track(track).stopped \
                    and not aside:
                dev = self.backend.writer.write(track, self._shifted(seq, want, 1), label)
                report.notes += [n for n in dev.notes if n not in report.notes]
                self._rendered[track] = want
                if self.backend.reader is not None:  # (as the device took it)
                    self._take_track(track)
                    self.project.save()
            if grooved or (self._rendered.get(track) is not None and not aside):
                self._sync(skip=track)
            if record and (report.changed or report.length_changed or report.grid_changed):
                h = self.history.setdefault(self._undo_key(track), [])
                h.append((label, before))
                del h[:-MAX_UNDO]
        self.log("write", track, f"{label}: {report.changed} step(s)/event(s) changed", {"notes": report.notes},
                 source=source)
        return report

    def undo(self, track: int) -> str | None:
        """Put back what the last write to the track replaced. -> its label, or None (nothing to undo)."""
        with self._lock:
            h = self.history.get(self._undo_key(track))
            if not h:
                return None
            label, seq = h.pop()
            self.write(track, seq, f"undo {label}", source="undo", record=False)
            return label

    def clear(self, track: int, keep_length: bool = True, note_only: str | int | None = None,
              source: str = "server") -> tuple[WriteReport, int, str]:
        """Remove the notes of a track (ostinato_undo / undo() put them back).

        keep_length: keep the pattern's length and step length (else: one bar of the default step length).
        note_only: remove only this note ("A3", 57), every occurrence; on a drum track a drum sound ("HAT", "KICK",
          a GM note): its lane. The length is then always kept.
        -> (the write report, the notes removed, what was cleared: "all notes" / "A3" / "HAT")."""
        from .music import notes_io as NIO
        from .music.scales import note_name

        if self.engine is not None and track in self.engine.armed:
            raise ValueError(f"generative mode is armed on track {track}: disarm it first")
        with self._lock:
            seq = self.read(track)
            new = seq.copy()
            if note_only is not None:
                if seq.kind == "drums":
                    names = self.limits(track).drum_voices
                    pitch = NIO.parse_drum(note_only, names)
                    if names is not None and pitch not in names:
                        raise ValueError(f"this drum track has no {note_only!r} lane")
                    what = (names or {}).get(pitch) or str(note_only)
                else:
                    pitch = NIO.parse_pitch(note_only)
                    what = note_name(pitch)
                removed = 0
                kept = []
                for e in new.events:
                    left = [n for n in e.notes if n.pitch != pitch]
                    removed += len(e.notes) - len(left)
                    if left:
                        e.notes = left
                        kept.append(e)
                    elif not e.notes:
                        kept.append(e)  # (an event without notes was there before: not ours to drop)
                new.events = kept
            else:
                what = "all notes"
                removed = sum(len(e.notes) for e in seq.events)
                new.events = []
                if not keep_length and seq.grid is not None:
                    grids = self.limits(track).grids
                    name = "1/16" if "1/16" in grids else seq.grid.name
                    step = grids.get(name, seq.grid.step)
                    bar = self._signatures.get(track, MT.COMMON).bar
                    steps = max(1, int(bar / step))
                    new.grid = Grid(step, steps, name)
                    new.length = step * steps
            report = self.write(track, new, f"clear {what}", source=source)
        return report, removed, what

    def undo_depth(self, track: int) -> int:
        return len(self.history.get(self._undo_key(track), []))

    def _undo_key(self, track: int) -> int:
        """Undo is a sequence's own: the id of the track's active one."""
        return self.project.track(track).active

    @contextmanager
    def on_clip(self, track: int, clip: int | str | None):
        """Within: the track's reads, writes and undo are one of its clips' (by id or name), which it need not play:
        what it plays goes on as it is (the device is not written; the grooves' use stays). None, or the clip it has
        active: as always. Holds the lock throughout (nothing else sees the swap)."""
        if clip is None:
            yield
            return
        self.track_info(track)
        with self._lock:
            t = self.project.track(track)
            c = t.find(clip)
            if c.id == t.active or track in self._aside:
                yield
                return
            keep, keep_sig = t.active, self._signatures
            t.active = c.id
            self._aside.add(track)
            self._signatures = self._load_signatures()  # (its own time signature)
            try:
                yield
            finally:
                t.active = keep
                self._aside.discard(track)
                self._signatures = keep_sig
                self.project.save()

    # ---------------------------------------------------------- the project: its scenes, files, other projects
    # The project (self.project) is kept in its folder as it changes. Each track has sequences of its own and plays
    # one of them (its active one); a scene starts a sequence of each of its tracks together. The page, the tools and
    # the controllers still call a scene a "sequence" (load_state, the sequence buttons 1-8).
    def _scene_state(self, name: str):
        from . import states as S

        return S.read(name, self.project)

    def save_state(self, name: str | None = None, note: str | None = None, exact: bool = False,
                   overwrite: bool = True) -> tuple["object", list[str]]:
        """name: None (or the current scene's): the tracks play the current scene's clips: it is as it plays (the
        project itself is kept as it changes anyway); else what they play is kept as a new scene under it, of copies
        (a clip is in one row only); a scene's name: what the tracks play now, as copies, as that scene (a new one
        under the current one; an existing one only with overwrite: its clips are replaced), which becomes the
        current one (the copies are played and edited from now on); a file path (.json): an export of the whole
        project, anywhere (exact: with the device's own copy, where it can give one). -> (the SavedState,
        warnings)."""
        from . import projects as PJ
        from . import states as S

        if name and S.is_file(name):
            path = S.path_for(name)
            if path.exists() and not overwrite:
                raise S.StateError(f"{path} exists (overwrite replaces it)")
            with self._lock:
                data, warnings = S.build(self, path.stem, note, exact)
            S.write(path, data)
            self.log("state", None, f"project exported to {path}" + (" (with the device's exact copy)"
                                                                     if data.get("exact") else ""))
            return S.read(str(path)), warnings
        if exact:
            raise S.StateError("the device's exact copy is kept only in an export of the project (a file path)")
        with self._lock:
            p = self.project
            name = PJ.check_name(name, "scene") if name else None
            if name is None or name == p.scene:
                if p.scene is not None and p.has_scene(p.scene) and not p.playing_differs(p.scene):
                    name = p.scene
                    if note is not None:
                        p.find_scene(name).note = note
                else:  # (other clips play: kept as a scene of their own)
                    name = p.unique_scene_name()
                    p.capture(name, note=note or "")
            else:
                if p.has_scene(name) and not overwrite:
                    raise S.StateError(f"a scene {name!r} exists (overwrite replaces it)")
                p.capture(name, note=note or "")
            p.save()
            self.loaded = self._scene_state(name)
        self.log("state", None, f"saved scene {name!r}")
        return self.loaded, []

    def keep_current(self) -> str | None:
        """The project into its folder, as it is now. -> the current scene (None: none)."""
        with self._lock:
            self.project.save()
        return self.project.scene

    def project_info(self) -> dict:
        with self._lock:  # (never in the middle of on_clip)
            return self._project_info()

    def _project_info(self) -> dict:
        from . import projects as PJ

        p = self.project
        return {"name": p.name or PJ.current(), "sequence": p.scene, "sequences": p.scene_names(),
                # the tracks play clips of several scenes (not just the current one's)
                "mixed": bool(p.scene and p.has_scene(p.scene) and p.playing_differs(p.scene)),
                "cued": self.cued(), "projects": PJ.list_projects(), "folder": str(PJ.projects_dir()),
                "offer_folder": PJ.folder_offer(),
                "tracks": [{"track": t.track, "kind": t.kind, "sequences": [c.name for c in t.clips],
                            "active": t.clip.name, "stopped": t.stopped,
                            "clips": [{"id": c.id, "name": c.name, "notes": sum(len(e.notes) for e in c.seq.events),
                                       "steps": c.seq.grid.steps if c.seq.grid else None,
                                       "row": p.row_of(t, c.id),
                                       "undo": len(self.history.get(c.id, [])),
                                       "key": self._key_json(c.key)} for c in t.clips],
                            "active_id": t.active} for t in p.tracks],
                # the grid: per scene (a row), track -> the id of the clip in its cell (None: empty, it stops it)
                "scenes": [{"name": sc.name, "slots": {str(t.track): sc.slots[t.id] for t in p.tracks
                                                       if t.id in sc.slots}} for sc in p.scenes]}

    @staticmethod
    def _key_json(k: tuple[int, str] | None) -> dict | None:
        from . import keys as KY

        return {"root": k[0], "scale": k[1], "name": KY.text(k)} if k else None

    def move_sequence(self, name: str, to: int, source: str = "server") -> str:
        """A scene of the project to place `to` (1-based: sequence button `to`); the ones between move one place."""
        from . import projects as PJ

        with self._lock:
            before = self.project.scene_names()
            if name not in before:
                raise PJ.ProjectError(f"no scene {name!r} in the project")
            if not 1 <= to <= len(before):
                raise PJ.ProjectError(f"no place {to} (the project has {len(before)} scenes)")
            order = self.project.move_scene(name, to)
            if order == before:
                return f"{name!r} is scene {to} already"
            self.project.save()
        self.log("state", None, f"scene {name!r} moved to {to}", source=source)
        return f"{name!r} is now scene {to}: " + ", ".join(f"{i} {n}" for i, n in enumerate(order, 1))

    def rename_sequence(self, old: str, new: str) -> str:
        """A scene of the project under another name (its sequences named after it, used by no other scene, too)."""
        from . import projects as PJ
        from . import states as S

        new = PJ.check_name(new, "scene")
        with self._lock:
            if not self.project.has_scene(old):
                raise S.StateError(f"no scene {old!r} in the project")
            if new == old:
                return f"{old!r} is its name already"
            if any(n.lower() == new.lower() for n in self.project.scene_names() if n != old):
                raise S.StateError(f"a scene {new!r} exists")
            self.project.rename_scene(old, new)
            self.project.save()
            if self.loaded is not None and self.loaded.name == old:
                self.loaded = self._scene_state(new)
        self.log("state", None, f"scene {old!r} renamed to {new!r}")
        return f"{old!r} is now {new!r}"

    def delete_sequence(self, name: str, source: str = "server") -> list[str]:
        """Delete a scene of the project (a row of the grid), with its clips (a track's only one stays, in another
        row); the current one too (the one next to it is started first; the last one of a project cannot go)."""
        from . import states as S

        out = []
        names = self.project.scene_names()
        if name not in names:
            raise S.StateError(f"no scene {name!r} in the project")
        if name == self.project.scene:
            if len(names) < 2:
                raise S.StateError("it is the project's only scene")
            i = names.index(name)
            out += self.load_state(names[i + 1] if i + 1 < len(names) else names[i - 1], source=source)
        with self._lock:
            before = {t.track: (t.active, t.stopped) for t in self.project.tracks}
            grids = self._live_grids()
            gone = self.project.delete_scene(name)
            self.project.save()
            for t in self.project.tracks:
                if (t.active, t.stopped) != before[t.track]:  # (it played a clip of that row)
                    out += [f"track {t.track} stopped"] + self._after_active_changed(t.track, grids,
                                                                                    f"track {t.track}: stop")
        self.log("state", None, f"deleted scene {name!r}", source=source)
        return [f"deleted {name!r}" + (f" ({'; '.join(gone)})" if gone else "")] + out

    def adopt_folder(self) -> str:
        from . import projects as PJ

        f, moved = PJ.adopt_folder()
        return f"projects are kept in {f}" + (f" ({', '.join(moved)} moved there)" if moved else "")

    def new_sequence(self, name: str | None = None, source: str = "server") -> list[str]:
        """A scene of new, empty sequences (one in every track; the tracks' sounds and mix stay); it is started."""
        from . import projects as PJ
        from . import states as S

        self._check_disarmed()
        with self._lock:
            name = PJ.check_name(name, "scene") if name else self.project.unique_scene_name()
            if any(n.lower() == name.lower() for n in self.project.scene_names()):
                raise S.StateError(f"a scene {name!r} exists")
            self.project.new_scene(name)
            self.project.save()
        return [f"new scene {name!r}"] + self.load_state(name, source=source)

    def new_project(self, name: str | None = None, source: str = "server") -> list[str]:
        """An empty project (one melodic track with the plainest sound, one scene, no key); it becomes the project
        in use (the one left is kept)."""
        from . import projects as PJ
        from .project import Project

        self._check_disarmed()
        p = Project.default()
        p.signatures_unset = False
        p.keys = {"shared": [0, "chromatic"], "tracks": {}}
        hit = self._plain_sound("melodic")
        if hit:
            p.tracks[0].sound_group, p.tracks[0].sound = hit
        name = PJ.create(name or PJ.unique_project_name(), p)
        self.keep_current()
        PJ.set_current(name)
        out = [f"new project {name!r}"] + self._open(PJ.load(name), source)
        with self._lock:
            self.history = {}  # (another project: no undo into the one left)
        return out

    def save_project_as(self, name: str | None = None, scenes: list[str] | None = None,
                        source: str = "server") -> list[str]:
        """The project in use as a new project (the one left is kept as it is), which becomes the project in use.
        scenes: only these (by name; None: all), with only the clips they start; the tracks none of them plays go
        (sound, mix, key and groove with them). -> what was done."""
        from . import projects as PJ

        self._check_disarmed()
        with self._lock:
            p = self.project.copy()
        if scenes is not None:
            missing = [n for n in scenes if not p.has_scene(n)]
            if missing:
                raise PJ.ProjectError("no scene " + ", ".join(repr(n) for n in missing) + " in the project")
            silent = p.keep_only(list(scenes))
        else:
            silent = []
        left = self.project.name or PJ.current()
        p.created_at = None
        name = PJ.create(name or PJ.unique_project_name(f"{left} copy" if left else "Project"), p)
        self.keep_current()
        PJ.set_current(name)
        out = [f"project {left!r} saved as {name!r}" + (f" ({len(p.scenes)} scene(s))" if scenes is not None else "")]
        out += self._open(PJ.load(name), source)
        with self._lock:
            self.history = {}  # (another project: no undo into the one left)
        for n in sorted(silent, reverse=True):  # (the tracks no scene plays)
            if len(self.project.tracks) > 1:
                out.append(self.remove_track(n, source))
        if self.project.scene:
            out += self.load_state(self.project.scene, source=source)
        self.log("state", None, out[0], source=source)
        return out

    def open_project(self, name: str, source: str = "server") -> list[str]:
        """Another project: it becomes the project in use, its tracks playing what they played when it was left."""
        from . import projects as PJ

        name = PJ.check_name(name)
        if name not in PJ.list_projects():
            raise PJ.ProjectError(f"no project {name!r}")
        if name == (self.project.name or PJ.current()):
            return [f"{name!r} is the project in use"]
        self._check_disarmed()
        p = PJ.load(name)
        self.keep_current()
        PJ.set_current(name)
        out = [f"project {name!r}"] + self._open(p, source)
        with self._lock:
            self.history = {}  # (another project: no undo into the one left)
        return out

    def _open(self, p, source: str = "server") -> list[str]:
        """A project becomes the one in use: its tracks, sounds, mix, tempo, keys and grooves; then played on the
        device as far as it fits. -> what was done."""
        from .keys import KeyStore

        out = []
        with self._lock:
            self.project = p
            if p.name_clips_once():
                p.save()
            self._signatures = self._load_signatures()
            self.keys = KeyStore(holder=p)
            out.append("keys: " + "; ".join([self.set_key_text()] + self._push_keys(self._melodic())))
            self._groove_from(p.grooves or {})
            self._bypass = bool((p.grooves or {}).get("bypass"))
            self._rendered = {}
            self._grids_seen = None
            self._save_grooves()  # (and the project)
            self.loaded = self._scene_state(p.scene) if p.scene else None
            for x in p.converted:
                self.log("state", None, f"project {p.name!r} converted: {x}")
            p.converted = []
            out.append(f"the project in use is {p.name!r}; grooves: {self._groove_summary()}")
            out.append(self._replay())
        self.log("state", None, f"opened project {p.name!r}", source=source)
        return out

    def _plain_sound(self, kind: str) -> tuple[str | None, str] | None:
        """The plainest sound the device offers for a kind of track: a piano for a melodic track, the standard kit
        for the drums (None: none such)."""
        import re

        try:
            options = self.backend.kind_sounds(kind)
        except Exception:
            return None
        want = r"standard|std" if kind == "drums" else r"\bpiano\b|\bpno\b"
        return next(((g, n) for g, n in options if re.search(want, n, re.I)), None)

    def _check_disarmed(self) -> None:
        if self.engine is not None and self.engine.armed:
            raise ValueError("generative mode is armed: disarm it first")

    def load_state(self, name: str, backup: bool = True, source: str = "server") -> list[str]:
        """Start a scene of the project: its tracks play its sequences (the others go on; the sounds, mix, tempo,
        keys and grooves are the tracks' and the project's: they stay). A file (a path: an export, or a sequence as
        kept before tracks had sequences of their own) is taken into the project first, as a new scene of what it
        plays (a pattern a track has already is that one; tracks it has more of are added). While playing, the
        switch comes at the setting sequence_switch (gapless). backup: unused (the project is kept as it changes).
        -> what was done."""
        from . import projects as PJ
        from . import states as S

        self._check_disarmed()
        out = []
        with self._lock:
            if S.is_file(name):
                s = S.read(name)
                notes: list[str] = []
                n0 = len(self.project.tracks)
                sc = self.project.take_scene(s.project, PJ.check_name(s.path.stem, "scene"), notes)
                out.append(f"{s.path} taken into the project as the scene {sc.name!r}")
                out += notes
                name = sc.name
                if len(self.project.tracks) != n0:
                    self._grids_seen = None
                    self.project.save()
                    self._after_tracks_changed()
            elif not self.project.has_scene(name):
                raise S.StateError(f"no scene {name!r} in the project")
            before = self._live_grids()
            self.project.launch(name)
            self._signatures = self._load_signatures()
            self._lengths_changed(before)
            self.project.save()
            self.loaded = self._scene_state(name)
            out.append(f"Ostinato plays the scene {name!r} now")
            out += self._switch(None, name)
        self.log("state", None, f"started scene {name!r}", source=source)
        return out

    def _switch(self, tracks: list[int] | None, cue_name: str) -> list[str]:
        """The tracks (None: all) onto the device as they are now; while it plays, from the switch on (the setting
        sequence_switch; gapless where the device can hold what changes until then). -> what was done."""
        out = []
        push = self._replay if tracks is None else (lambda: self._replay_tracks(tracks))
        held = getattr(self.backend.real, "held", None)
        if held is not None and self.link == "on" and self.playing():  # (gapless: at the switch's beat)
            from . import settings as SE

            try:
                m = self.read(self.project.tracks[0].track).meter  # (a bar of the first track)
            except (ValueError, IndexError):
                m = None
            dev = None
            if tracks is not None:  # (only these switch, at the end of their own patterns: the device's numbers)
                dev = [d for d in (self.backend.device_track(t) for t in tracks) if d is not None]
            with held(SE.get("sequence_switch"), float(m.bar) if m else 4.0, dev) as h:
                out.append(push())
            cue = self.backend.real.cue() if h else None
            if cue is not None:
                self.cued_name, self.cued_tracks = cue_name, None if tracks is None else list(tracks)
                out.append(f"it starts in {cue['in_s']:.1f} s (at the {SE.get('sequence_switch')} switch)")
        else:
            out.append(push())
        return out

    def _replay_tracks(self, tracks: list[int]) -> str:
        """Some tracks (another sequence, or stopped) onto the device, where linked and they fit; else as _replay."""
        on = self._on_device_tracks()
        tracks = [t for t in tracks if t in on]
        if self.link != "on" or any(self.fit_report().get(t) for t in tracks):
            return self._replay()
        grids = self._raw_grids()
        for n in tracks:
            want = self._wanted(n, grids) if self.groove_supported() else None
            self.backend.writer.write(n, self._shifted(self.project.track(n).device_seq(), want, 1),
                                      "another clip")
            self._rendered[n] = want
        self._save_grooves()
        return "playing on the device (linked)" if tracks else "not played on this device"

    # ---------------------------------------------------------- a track's sequences
    def _clip_name(self, name: str | None) -> str | None:
        from . import projects as PJ

        return PJ.check_name(name, "clip") if name else None

    def _after_active_changed(self, track: int, before: dict, cue: str) -> list[str]:
        """The track plays (or edits) another sequence, or none: its time signature, the grooves' use, the device."""
        self._signatures = self._load_signatures()
        self._lengths_changed(before)
        self.project.save()
        t = self.project.track(track)
        notes = self._push_keys([track]) if track in self._melodic() and any(c.key for c in t.clips) else []
        return self._switch([track], cue) + notes

    def play_sequence(self, track: int, name: str, source: str = "server") -> list[str]:
        """A track plays one of its sequences (by name): it becomes the active one, which the tools edit; while it
        plays, from the switch on. The other tracks go on. -> what was done."""
        self.track_info(track)
        self._check_disarmed()
        with self._lock:
            t = self.project.track(track)
            c = t.find(name)
            if c.id == t.active and not t.stopped:
                return [f"track {track} plays {c.name!r} already"]
            before = self._live_grids()
            t.active, t.stopped = c.id, False
            out = [f"track {track} plays {c.name!r}"] + self._after_active_changed(track, before,
                                                                                f"track {track}: {c.name}")
        self.log("state", track, f"track {track} plays {c.name!r}", source=source)
        return out

    def stop_track(self, track: int, source: str = "server") -> list[str]:
        """A track plays none of its sequences (its active one is kept, and still the one the tools edit); while it
        plays, from the switch on. play_sequence starts it again. -> what was done."""
        self.track_info(track)
        self._check_disarmed()
        with self._lock:
            t = self.project.track(track)
            if t.stopped:
                return [f"track {track} is stopped already"]
            t.stopped = True
            out = [f"track {track} stopped"] + self._after_active_changed(track, self._live_grids(),
                                                                       f"track {track}: stop")
        self.log("state", track, f"track {track} stopped", source=source)
        return out

    def new_track_sequence(self, track: int, name: str | None = None, copy: bool = False,
                           source: str = "server") -> list[str]:
        """A new sequence in a track: empty (as long as the active one), or a copy of the active one (copy); it
        becomes the active one (it plays, unless the track is stopped). -> what was done."""
        self.track_info(track)
        self._check_disarmed()
        with self._lock:
            before = self._live_grids()
            c = self.project.add_sequence(track, self._clip_name(name), copy)
            out = [f"track {track}: new clip {c.name!r}" + (" (a copy)" if copy else "")]
            out += self._after_active_changed(track, before, f"track {track}: {c.name}")
        self.log("state", track, out[0], source=source)
        return out

    def rename_track_sequence(self, track: int, name: str, new: str, source: str = "server") -> str:
        self.track_info(track)
        new = self._clip_name(new)
        if not new:
            raise ValueError("give the clip a name")
        with self._lock:
            old = self.project.track(track).find(name).name
            self.project.rename_sequence(track, name, new)
            self.project.save()
        what = f"track {track}: {old!r} is now {new!r}"
        self.log("state", track, what, source=source)
        return what

    def delete_track_sequence(self, track: int, name: str, source: str = "server") -> list[str]:
        """Take a clip out of a track (not its only one): its cell is empty (its row stops the track); the active
        one: the track stops (the one next to it is the one edited). -> what was done."""
        self.track_info(track)
        self._check_disarmed()
        with self._lock:
            t = self.project.track(track)
            active = t.find(name).id == t.active
            before = self._live_grids()
            c = self.project.delete_sequence(track, name)
            self.history.pop(c.id, None)
            out = [f"track {track}: deleted {c.name!r}"]
            if active:
                was_stopped, t.stopped = t.stopped, True
                out.append(f"track {track} stopped" if not was_stopped else f"track {track} edits {t.clip.name!r}")
                out += self._after_active_changed(track, before, f"track {track}: stop")
            else:
                self.project.save()
        self.log("state", track, out[0], source=source)
        return out

    def move_track_sequence(self, track: int, name: str, to: int, source: str = "server") -> str:
        """A clip to another row of its column (1-based), changing places with the clip there, if any."""
        self.track_info(track)
        with self._lock:
            order = self.project.move_sequence(track, name, to)
            self.project.save()
        what = f"track {track}: {name!r} is now in row {to} ({self.project.scenes[to - 1].name!r}): " + ", ".join(order)
        self.log("state", track, what, source=source)
        return what

    # ---------------------------------------------------------- the grid: a scene's cell in a track
    # A cell (a row: a scene; a column: a track) holds one of the track's clips, or nothing (the row stops the track);
    # a clip is in one cell only. Clear and paste change the cell's clip in place (undo: the clip's own).
    CELL_ACTIONS = ("new", "clear", "paste", "delete")

    def cell(self, scene: str | None, track: int, action: str, name: str | None = None, src_track: int | None = None,
             src: str | None = None, source: str = "server") -> list[str]:
        """A cell of the grid (row `scene`, track `track`): new {name?} (a new empty clip, in an empty cell), clear
        (its clip's notes go; the length stays), paste {src_track, src} (a copy of that track's clip `src`, a drum
        track's only into a drum track: into the cell's clip, or a new one), delete (its clip goes: the cell is
        empty; not a track's only clip). scene None: the row under the last one, which becomes a new scene (new,
        paste). -> what was done."""
        from . import states as S

        action = "delete" if action == "remove" else action  # (as it was called before)
        if scene is None:
            if action not in ("new", "paste"):
                raise ValueError("a new row takes a new clip or a paste")
            self.track_info(track)
            with self._lock:
                row = self.project.unique_scene_name()
                self.new_empty_scene(row, source)
                try:
                    out = self.cell(row, track, action, name, src_track, src, source)
                except Exception:
                    self.project.scenes = [x for x in self.project.scenes if x.name != row]  # (as it was)
                    self.project.save()
                    raise
            return [f"new scene {row!r}: " + out[0]] + out[1:]

        if action not in self.CELL_ACTIONS:
            raise ValueError(f"action: one of {', '.join(self.CELL_ACTIONS)}, not {action!r}")
        self.track_info(track)
        self._check_disarmed()
        with self._lock:
            p = self.project
            if not p.has_scene(scene):
                raise S.StateError(f"no scene {scene!r} in the project")
            t = p.track(track)
            was = p.slot(scene, track)
            where = f"{scene!r}, track {track}"
            before = self._live_grids()
            if action == "delete":
                if was is None:
                    return [f"{where}: the cell is empty"]
                return self.delete_track_sequence(track, was.id, source)
            if action == "new":
                if was is not None:
                    raise ValueError(f"{where} holds {was.name!r}: clear it, or delete it first")
                cur = t.seq
                c = Clip(p.new_id(), self._clip_name(name) or t.next_clip_name(),
                         Sequence(cur.kind, cur.length, [], cur.grid))
                if t.has(c.name):
                    raise ValueError(f"track {track} has a clip {c.name!r}")
                t.clips.append(c)
                p.set_slot(scene, track, c.id)
                out = [f"{where}: new clip {c.name!r}"]
            elif action == "clear":
                if was is None:
                    return [f"{where}: no clip to clear"]
                seq = was.seq.copy()
                seq.events = []
                self._set_clip(track, was, seq, "clear the clip", source)
                out = [f"{where}: {was.name!r} cleared"]
            else:  # paste
                st = p.track(int(src_track or 0))
                if (st.kind == "drums") != (t.kind == "drums"):
                    raise ValueError(f"a {st.kind} track's clip cannot go into a {t.kind} track")
                sc = st.find(src or "")
                if was is not None and sc.id == was.id:
                    return [f"{where}: it is {sc.name!r} already"]
                if was is not None:
                    was.signature, was.key = sc.signature, sc.key
                    self._set_clip(track, was, sc.seq.copy(), f"paste {sc.name}", source)
                    out = [f"{where}: {sc.name!r} of track {st.track} pasted into {was.name!r}"]
                else:
                    c = Clip(p.new_id(), t.next_clip_name(), sc.seq.copy(), sc.signature, sc.key)
                    t.clips.append(c)
                    p.set_slot(scene, track, c.id)
                    out = [f"{where}: {sc.name!r} of track {st.track} pasted as {c.name!r}"]
            if was is None and scene == p.scene and t.stopped:  # (the current scene's: the one shown and edited)
                t.active = p.slot(scene, track).id
                out += self._after_active_changed(track, before, f"track {track}: stop")
            p.save()
        self.log("state", track, out[0], source=source)
        return out

    def _set_clip(self, track: int, c: Clip, seq: Sequence, label: str, source: str) -> None:
        """New notes for one of a track's sequences (undo keeps the old ones); the active one: as any write."""
        t = self.project.track(track)
        if c.id == t.active:
            self.write(track, seq, label, source=source)
            return
        h = self.history.setdefault(c.id, [])
        h.append((label, c.seq))
        del h[:-MAX_UNDO]
        c.seq = seq

    def duplicate_scene(self, name: str, source: str = "server") -> str:
        """Copies of a scene's clips in the next free row (the first empty row under it, else a new one at the end);
        not started. -> what was done."""
        with self._lock:
            sc = self.project.duplicate_scene(name)
            self.project.save()
        what = f"{name!r} duplicated as {sc.name!r}"
        self.log("state", None, what, source=source)
        return what

    def new_empty_scene(self, name: str | None = None, source: str = "server") -> str:
        """A scene (a row of the grid) that starts nothing yet: it stops every track; not started."""
        from . import projects as PJ
        from . import states as S

        with self._lock:
            name = PJ.check_name(name, "scene") if name else self.project.unique_scene_name()
            if any(n.lower() == name.lower() for n in self.project.scene_names()):
                raise S.StateError(f"a scene {name!r} exists")
            self.project.empty_scene(name)
            self.project.save()
        self.log("state", None, f"new empty scene {name!r}", source=source)
        return f"new scene {name!r} (empty: fill its cells)"

    def _lengths_changed(self, before: dict[int, Grid | None]) -> None:
        """The playing tracks' lengths were `before` (_live_grids; another clip started, or none): the groove's use
        follows (as _check_lengths; the device gets the tracks afterwards)."""
        if self._groove is None:
            return
        now = self._live_grids()
        if not self._plays_otherwise(before, now):
            self._grids_seen = None
            return
        # (every track's grid: a stopped track keeps its place in the groove while its clip fits)
        use = self._use.after_lengths(self._groove, before, self._raw_grids())
        if use != self._use:
            self._use = use
            self.log("groove", None, "a track's length changed: the groove is no longer applied to all tracks; "
                     "it plays on " + (", ".join(f"track {t}" for t in use.tracks) or "no track"))
        self._grids_seen = None
        self._save_grooves()

    cued_name: str | None = None  # (a switch on its way: the scene that comes, or "track n: <sequence>")
    cued_tracks: list[int] | None = None  # (... the tracks that switch then; None: all)

    def playhead(self) -> dict | None:
        """Where the device plays now, for the page to show the notes sounding: {"beat" (now), "origin" (the patterns
        loop from it), "origins" (each track's own, where its sequence was started: {track: beat}), "tempo",
        "switch_at" (a switch's beat: the origin of its tracks from then on), "switch_tracks" (they; None: all)};
        None: not playing, or the device does not say."""
        fn = getattr(self.backend.real, "position", None)
        try:
            p = fn() if fn is not None else None
        except Exception:  # (the device went away meanwhile)
            return None
        if not p:
            return None
        beat = p["beat"] + (time.monotonic() - p["at"]) * p["tempo"] / 60
        to_dev = self.backend.to_device()
        dev_origins = p.get("origins") or []
        origins = {o: dev_origins[d - 1] for o, d in to_dev.items() if 1 <= d <= len(dev_origins)}
        sw = p.get("switch_tracks")
        if sw is not None:
            sw = sorted(o for o, d in to_dev.items() if d in sw)
        return {"beat": beat, "origin": p["origin"], "origins": origins, "tempo": p["tempo"],
                "switch_at": p.get("switch_at"), "switch_tracks": sw}

    def cued(self) -> dict | None:
        """A switch on its way: {"name" (the scene; a track's: "track n: <sequence>"), "tracks" (that switch;
        None: all), "in_s" (from now)}, else None."""
        fn = getattr(self.backend.real, "cue", None)
        cue = fn() if fn is not None else None
        if cue is None or self.cued_name is None:
            return None
        return {"name": self.cued_name, "tracks": self.cued_tracks,
                "in_s": max(0.0, (cue.get("in_s") or 0) - (time.monotonic() - cue["since"]))}

    def _replay(self) -> str:
        """Ostinato's sequence (new) onto the device, where it fits; else the link waits. -> in words."""
        bad = {t: w for t, w in self.fit_report().items() if w}
        if self.backend.writer is None:
            return "this device cannot play it"
        if self.backend.connection.not_ready():
            self.attach()
            return f"the device is not ready ({self.link_why}); it gets the sequence when it is"
        if bad:
            self.link, self.link_why = "waits", "Ostinato's sequence does not fit the device: " + "; ".join(
                f"track {t}: {w}" for t, w in bad.items())
            return "not on the device: " + self.link_why
        self._push_all()
        self.link, self.link_why = "on", None
        return "playing on the device (linked)"

    def compare_state(self, name: str | None = None) -> list[str]:
        """A scene (the one started last), against what the tracks play now, track by track; a file: what it holds
        against the project."""
        from . import states as S

        if name and S.is_file(name):
            s = S.read(name)
            out = []
            for t in s.project.tracks:
                n = t.track
                if n > len(self.project.tracks):
                    out.append(f"track {n}: not in the project")
                    continue
                cur = self.project.track(n)
                diffs = []
                if (t.sound or None) != (cur.sound or None):
                    diffs.append(f"sound {cur.sound or '-'} -> {t.sound or '-'}")
                if (t.level_db, t.pan, t.muted) != (cur.level_db, cur.pan, cur.muted):
                    diffs.append("mix differs")
                if not S.same_notes(t.seq, cur.seq):
                    diffs.append(f"notes differ ({len(cur.seq.sounding())} now, {len(t.seq.sounding())} there)")
                out.append(f"track {n}: " + ("; ".join(diffs) if diffs else "the same"))
            if s.project.tempo != self.project.tempo:
                out.append(f"tempo {self.project.tempo:g} -> {s.project.tempo:g}")
            return out
        name = name or (self.loaded.name if self.loaded is not None else self.project.scene)
        if name is None:
            raise S.StateError("no scene is started (start one first)")
        if not self.project.has_scene(name):
            raise S.StateError(f"no scene {name!r} in the project")
        sc = self.project.find_scene(name)
        out = []
        for t in self.project.tracks:
            now = "stopped" if t.stopped else f"plays {t.clip.name!r}"
            c = sc.slots.get(t.id)
            if t.id in sc.slots and c is None:
                out.append(f"track {t.track}: {now}" + (f", as in {name!r}" if t.stopped else f" ({name!r} stops it)"))
            elif c is None or not t.has(c):
                out.append(f"track {t.track}: not in {name!r}; {now}")
            elif c == t.active and not t.stopped:
                out.append(f"track {t.track}: {now}, as in {name!r}")
            else:
                out.append(f"track {t.track}: {now} ({name!r} has {t.find(c).name!r})")
        return out

    def restore_exact(self, name: str, source: str = "server") -> list[str]:
        """The device's own copy kept in a saved sequence, back onto the device byte for byte (the song must be
        stopped), then taken into Ostinato. -> what was done."""
        from . import states as S

        s = S.read(name)
        b = self.backend
        if s.exact is None:
            raise S.StateError(f"{s.name!r} has no exact copy of a device")
        if not (b.states and b.states.exact_supported()):
            raise NotSupported("this device cannot take an exact copy")
        if (s.made_with or {}).get("backend") != b.name:
            raise S.StateError(f"the exact copy is of another kind of device ({s.made_with.get('title')})")
        if self.playing(fresh=True):
            raise ValueError("stop the song first: the exact copy can only be loaded while it is stopped")
        b.states.apply_exact(s.exact)
        out = [f"the device's exact copy of {s.name!r} is back on the device", self.take_from_device(source)]
        return out
