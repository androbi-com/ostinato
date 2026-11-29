"""The session: everything generic around the active backend.

- reading and writing sequences through the backend's capabilities, with undo: before each write the track's current
  Sequence is kept (up to 30 a track), and undo writes it back: any backend that can write gets undo;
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
from collections import deque
from dataclasses import dataclass, field
from fractions import Fraction
from typing import Any

from .model import (FEEL_UNIT, DeviceEvent, Grid, Groove, GrooveUse, Key, Meter, MixValue, Sequence, PoolGroove, TrackFeel,
                    TrackInfo, WriteReport)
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
        self.backend = backend
        self.history: dict[int, list[tuple[str, Sequence]]] = {}
        self.log_entries: deque[LogEntry] = deque(maxlen=500)
        self.version = 0
        if previous is not None:
            with previous._log_lock:
                self.log_entries.extend(previous.log_entries)
                self.version = previous.version
        self._lock = threading.RLock()  # writes and undo history
        self._log_lock = threading.Lock()  # the log only: the device's threads log while holding its own lock
        if backend.changes is not None:
            backend.changes.subscribe(self._on_device)
        # a saved state read from its file (ostinato.states.SavedState)
        self.loaded = previous.loaded if previous is not None else None
        self._signatures = self._load_signatures()  # track -> its fixed time signature (the others: auto)
        from .keys import KeyStore

        self.keys = KeyStore()
        if backend.keys is not None and not backend.connection.not_ready():
            self.take_device_keys()  # (the device's keys win)
        self._load_grooves()  # the groove (Ostinato's: written into the tracks as timing offsets)
        self.engine = None
        if backend.reader is not None and backend.writer is not None:
            from .generative.engine import GenerativeEngine

            self.engine = GenerativeEngine(self)

    def close(self) -> None:
        """Another device is used from now on."""
        if self.engine is not None:
            self.engine.close()

    # ---------------------------------------------------------- the log
    def log(self, kind: str, track: int | None, text: str, detail: dict | None = None, source: str = "server") -> None:
        with self._log_lock:
            self.version += 1
            self.log_entries.append(LogEntry(self.version, time.time(), kind, track, text, source, detail or {}))

    def _on_device(self, ev: DeviceEvent) -> None:
        self.log(ev.kind, ev.track, ev.text, ev.detail, source="device")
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
        return self.backend.tracks.list_tracks() if self.backend.tracks else []

    def track_info(self, track: int) -> TrackInfo:
        for t in self.tracks():
            if t.track == track:
                return t
        raise ValueError(f"no track {track} (this device has {len(self.tracks())})")

    def read(self, track: int, refresh: bool = False) -> Sequence:
        if self.backend.reader is None:
            raise NotSupported("this device cannot be read")
        self.track_info(track)
        seq = self._shifted(self.backend.reader.read(track, refresh), self._rendered.get(track), -1)
        seq.meter = self._meter_of(track, seq.length)
        return seq

    # ---------------------------------------------------------- time signatures
    # The device does not know them: they are kept here, per kind of device (<config>/signatures.json).
    def _load_signatures(self) -> dict[int, Meter]:
        from .config import config_dir

        out = {}
        try:
            data = json.loads((config_dir() / "signatures.json").read_text(encoding="utf-8"))
            for t, text in (data.get(self.backend.name) or {}).items():
                m = MT.parse(text)
                if m is not None:
                    out[int(t)] = m
        except FileNotFoundError:
            pass
        except (OSError, ValueError, AttributeError, TypeError) as e:
            log.warning("signatures.json: %s", e)
        return out

    def _save_signatures(self) -> None:
        from .config import config_dir

        path = config_dir() / "signatures.json"
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        if not isinstance(data, dict):
            data = {}
        data[self.backend.name] = {str(t): str(m) for t, m in sorted(self._signatures.items())}
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
        tmp.replace(path)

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
                    c = MT.candidates(self.backend.reader.read(t.track).length)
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
        if self.backend.writer is None:
            raise NotSupported("this device cannot be written to")
        if self.engine is not None and track in self.engine.armed:
            raise ValueError(f"generative mode is armed on track {track}: disarm it first")
        with self._lock:
            seq = self.read(track)
            lim = self.backend.writer.limits(track)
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
        k = self.keys.key(track)
        dk = self.backend.keys.key(track) if self.backend.keys else None
        if dk is not None and (dk.root % 12, dk.scale) == (k.root, k.scale):
            return dk
        return k

    def all_keys(self) -> dict[int, Key]:
        return {t: self.key(t) for t in self._melodic()}

    def shared_key(self) -> Key:
        return Key(*self.keys.shared)

    def follows_shared(self, track: int) -> bool:
        return self.keys.follows(track)

    def set_key(self, track: int | None, root=None, scale: str | None = None, shared: bool = False,
                source: str = "server") -> tuple[str, list[str]]:
        """track None: the shared key (root, scale), for every track that follows it. A track: its own key (root,
        scale; one of them alone keeps the other), or shared=True: it follows the shared key again. A device with
        keys gets them. -> (what the keys are now, notes: what the device could not take)."""
        from . import keys as KY

        if track is not None and track not in self._melodic():
            self.track_info(track)
            raise ValueError(f"track {track} is a drum track: it has no key")
        cur = self.keys.shared if track is None else self.keys.of(track)
        with self._lock:
            if track is None:
                k = KY.parse(cur[0] if root is None else root, cur[1] if scale is None else scale)
                changed = self.keys.set_shared(k)
                affected = [t for t in self._melodic() if self.keys.follows(t)]
                what = f"shared key {KY.text(k)}"
            elif shared:
                changed = self.keys.set_own(track, None)
                affected = [track]
                what = f"track {track} follows the shared key ({KY.text(self.keys.shared)})"
            else:
                k = KY.parse(cur[0] if root is None else root, cur[1] if scale is None else scale)
                changed = self.keys.set_own(track, k)
                affected = [track]
                what = f"track {track}: {KY.text(k)}"
            notes = self._push_keys(affected) if changed else []
        if changed:
            self.log("key", track, what, source=source)
        return what, notes

    def set_key_text(self) -> str:
        """The keys in words: the shared one, and the tracks' own."""
        from . import keys as KY

        own = [f"track {t} {KY.text(self.keys.of(t))}" for t in self._melodic() if not self.keys.follows(t)]
        return f"shared {KY.text(self.keys.shared)}" + (f", own: {', '.join(own)}" if own else "")

    def _push_keys(self, tracks: list[int]) -> list[str]:
        """Ostinato's keys onto a device that has keys. -> what it could not take."""
        put = getattr(self.backend.keys, "set_key", None)
        if put is None:
            return []
        notes = []
        for t in tracks:
            try:
                n = put(t, self.keys.key(t))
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
        changed = self.keys.take(got) if tracks is None else any([self.keys.take_one(t, k) for t, k in got.items()])
        if changed:
            self.log("key", None if tracks is None else tracks[0], "keys from the device", source="device")
        return changed

    def instrument(self, track: int) -> str | None:
        return self.backend.instruments.instrument(track) if self.backend.instruments else None

    def tempo(self) -> float | None:
        return self.backend.tempo.tempo() if self.backend.tempo else None

    def tempo_range(self) -> tuple[float, float, float] | None:
        """(min, max, step) in BPM; None: the tempo cannot be set."""
        c = self.backend.tempo_control
        return c.tempo_range() if c is not None else None

    def tempo_note(self) -> str | None:
        c = self.backend.tempo_control
        return c.tempo_note() if c is not None else None

    def set_tempo(self, bpm: float, relative: bool = False, source: str = "server") -> tuple[float | None, float]:
        """bpm: beats (quarter notes) per minute; relative: change the tempo by that much. Clamped to the device's
        range. -> (before, after, as the device took it)."""
        r = self.tempo_range()
        if r is None:
            raise NotSupported("this device's tempo cannot be set from here")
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
        after = self.backend.tempo_control.set_tempo(max(r[0], min(r[1], target)))
        self.log("tempo", None, f"tempo {after:g} BPM" + (f" (was {before:g})" if before is not None else ""),
                 source=source)
        return before, after

    # ---------------------------------------------------------- groove
    # The groove is Ostinato's, not the device's: one groove, and which tracks play it (model.GrooveUse: all of them,
    # or tracks chosen one by one). It is kept here, per kind of device (<config>/grooves.json), and written into the
    # tracks as per-step timing offsets (Event.offset), which every device with `WriteLimits.offset` plays (SLOOP: its
    # nudges). What is on the device is the notes' own offsets plus the groove written into that track (_rendered):
    # read() takes the groove off, write() puts the wanted one on, so everything above sees the notes without it.
    # Its steps are edited only while every track has the same step length (its length divides every track's); "all"
    # is switched on only by the user, while every track fits (a length
    # change switches it off), a track only while its length fits the groove.
    def groove_supported(self) -> bool:
        b = self.backend
        return (b.reader is not None and b.writer is not None and bool(self.tracks())
                and all(b.writer.limits(t.track).offset for t in self.tracks()))

    def _need_groove(self) -> None:
        if not self.groove_supported():
            raise NotSupported("this device cannot play timing offsets, so it has no groove")

    def _load_grooves(self) -> None:
        from .config import config_dir

        self._groove: Groove | None = None  # the one groove for all (mode "one")
        self._use = GrooveUse()
        self._mode = "one"  # "one": one groove for all (the tracks chosen); "pool": per-track grooves, from the pool
        self._pool: list[PoolGroove] = []  # the per-track grooves (mode "pool")
        # track -> what it plays in per-track mode: a pool groove (its id), or a measured preset (its name), fitted to
        # the track's steps; none: straight
        self._assign: dict[int, int | str] = {}
        self._rendered: dict[int, Groove | None] = {}  # track -> the groove written into it on the device
        self._feels: dict[int, TrackFeel] = {}  # track -> its push / lay back (the default: none)
        self._bypass = False  # every groove off for now (all kept): to compare with straight
        self._grids_seen: dict[int, tuple] | None = None  # the tracks' lengths the use was last checked against
        try:
            data = json.loads((config_dir() / "grooves.json").read_text(encoding="utf-8")).get(self.backend.name) or {}
            self._groove_from(data)
            self._rendered = {int(t): Groove.from_dict(g) if g else None for t, g in (data.get("rendered") or {}).items()}
            self._bypass = bool(data.get("bypass"))
        except FileNotFoundError:
            pass
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
            log.warning("grooves.json: %s", e)

    def _groove_data(self) -> dict:
        """The grooves as kept (grooves.json, a saved state): both modes' setups and the tracks' feels."""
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
        """The measured preset whose steps the groove has (on its step length), or None."""
        from .music import grooves as GR

        for p in GR.all_presets():
            f = GR.fit(p, g.step) if not p.user else None
            if f is not None and f.values == list(g.values) and f.res == g.res:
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
        from .config import config_dir

        path = config_dir() / "grooves.json"
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        data[self.backend.name] = {**self._groove_data(),
                                   "rendered": {str(t): g.to_dict() if g else None
                                                for t, g in sorted(self._rendered.items())},
                                   "bypass": self._bypass}
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(data, indent=1), encoding="utf-8")
        except OSError as e:
            log.warning("saving grooves.json: %s", e)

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
        key = lambda g: None if g is None else (tuple(g.values), g.step, g.res)
        return key(a) == key(b)

    def _raw_grids(self) -> dict[int, Grid | None]:
        return {t.track: self.backend.reader.read(t.track).grid for t in self.tracks()}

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
        return self._groove if self._use.plays(self._groove, track, grids) else None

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
    def _with_offset(base: Groove | None, offset: int, grid: Grid | None) -> Groove | None:
        """A groove with every step moved by `offset` (FEEL_UNIT beats), kept in its range; none: a constant one."""
        if not offset:
            return base
        if base is None:
            step = grid.step if grid is not None else Fraction(1, 4)
            v = max(-32, min(31, round(offset * FEEL_UNIT / step * 64)))
            return Groove([v, v], step, 64)
        add = round(offset * FEEL_UNIT / base.unit)
        lo, hi = -base.res // 2, base.res // 2 - 1
        return Groove([max(lo, min(hi, v + add)) for v in base.values], base.step, base.res)

    def _check_lengths(self) -> None:
        """A track's length changed (here or on the device): "all" is switched off, a track that no longer fits loses
        the groove (GrooveUse.after_lengths), and the tracks are written again where that changes them."""
        if (self._groove is None and not self._feels and not self._pool) or not self.groove_supported():
            return
        with self._lock:
            now = self._raw_grids()
            key = {t: (g.steps, g.step) if g else None for t, g in now.items()}
            if self._groove is not None and self._grids_seen is not None and key != self._grids_seen:
                old = {t: Grid(k[1], k[0]) if k else None for t, k in self._grids_seen.items()}
                use = self._use.after_lengths(self._groove, old, now)
                if use != self._use:
                    self._use = use
                    self._save_grooves()
                    self.log("groove", None, "a track's length changed: the groove is no longer applied to all tracks; "
                             "it plays on " + (", ".join(f"track {t}" for t in use.tracks) or "no track"))
            self._grids_seen = key
            self._sync()

    def _sync(self, skip: int | None = None) -> None:
        """Write the groove into every track where what is on the device is not what is wanted (not into `skip`)."""
        with self._lock:
            grids = self._raw_grids()
            changed = False
            for t in grids:
                if t == skip:
                    continue
                want = self._wanted(t, grids)
                if self._same_groove(want, self._rendered.get(t)):
                    self._rendered[t] = want  # (the same timing: only the preset's name may differ)
                    continue
                base = self.read(t)
                self.backend.writer.write(t, self._shifted(base, want, 1), "groove")
                self._rendered[t] = want
                changed = True
            self._grids_seen = {t: (g.steps, g.step) if g else None for t, g in self._raw_grids().items()}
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

    def groove_tracks(self) -> list[int]:
        """The tracks that play the groove now."""
        self._need_groove()
        self._check_lengths()
        grids = self.grids()
        return [t for t in grids if self._wanted(t, grids) is not None]

    def groove_grid(self) -> tuple[Grid | None, str | None]:
        """-> (the grid the groove is edited on, None) or (None, why its steps cannot be edited: the tracks' step
        lengths differ). The grid: the tracks' common step length, and as steps the greatest common divisor of their
        lengths (a groove's length must divide it, so that it repeats evenly on every track)."""
        grids = self.grids()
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
        grids = self.grids()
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
                new = Groove([0] * len(p.groove.values), p.groove.step, p.groove.res)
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
        (always possible). Rounded to 1/res of a step. Only when every track has the same step length, and the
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
            new = Groove.from_percents(percents, grid.step, res)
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
        return self._store(pool, g, Groove([0] * len(g.values), g.step, g.res), source)

    def set_groove_custom(self, source: str = "server", pool: int | None = None) -> Groove | None:
        """The groove stays as it is, but is no longer a preset: a custom groove. -> the groove."""
        self._need_groove()
        g = self._target(pool)
        if g is None or not g.name:
            return g
        return self._store(pool, g, Groove(list(g.values), g.step, g.res), source)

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
        return self.set_groove([p if i % 2 else 0 for i in range(n)], g.res if g is not None else 64, source, pool)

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
        return self._store(pool, g, Groove(list(g.values), g.step, g.res, p.name), source)

    def delete_groove_preset(self, name: str, source: str = "server") -> str:
        """Delete a preset of the user's; grooves set from it stay, as custom ones. -> its label."""
        from .music import grooves as GR

        p = GR.delete_user(name)
        for t in [None, *(x.id for x in self._pool)]:
            g = self._target(t)
            if g is not None and g.name == p.name:
                self._store(t, g, Groove(list(g.values), g.step, g.res), source)
        self.log("groove", None, f"groove preset {p.label!r} deleted", source=source)
        return p.label

    def step_timing(self) -> dict[int, list[float | None]]:
        """Per track, per step: how far its notes are played from the grid, in % of a step (- early, + late; the
        notes' own nudges and whatever groove the track plays now, its feel included), None where it has no note."""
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

    def set_track_feel(self, track: int, offset: int, source: str = "server") -> TrackFeel:
        """The whole track late (+, laid back) or early (-, pushed), in 1/64 of a sixteenth (-32..31), whatever groove
        it plays (in either mode). -> the feel."""
        self._need_groove()
        self.track_info(track)
        with self._lock:
            f = self._feels.get(track) or TrackFeel()
            new = TrackFeel(int(offset))
            if new == f:
                return f
            self._set_feel(track, new)
            self._sync()
        self.log("groove", track, "feel: " + (f"{'laid back' if new.offset > 0 else 'pushed'} "
                                              f"{abs(new.offset) * 100 / 64:.1f}% of a sixteenth"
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
        grids = [g for g in self.grids().values() if g is not None]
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
                    if not g.fits_all(list(grids.values())):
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

    def track_muted(self, track: int) -> bool:
        if self.backend.mixer is None:
            raise NotSupported("this device cannot mute tracks")
        self.track_info(track)
        return self.backend.mixer.muted(track)

    def set_track_muted(self, track: int, muted: bool) -> bool:
        if self.backend.mixer is None:
            raise NotSupported("this device cannot mute tracks")
        self.track_info(track)
        actual = self.backend.mixer.set_muted(track, muted)
        self.log("mute", track, f"track {'muted' if actual else 'unmuted'}")
        return actual

    def _mixer(self, track: int):
        if self.backend.mixer is None:
            raise NotSupported("this device has no track mixer")
        self.track_info(track)
        return self.backend.mixer

    def track_level(self, track: int) -> MixValue:
        return self._mixer(track).level(track)

    def track_pan(self, track: int) -> MixValue | None:
        return self._mixer(track).pan(track)

    def set_track_level(self, track: int, level: str | int | float, relative: bool = False,
                        source: str = "server") -> tuple[MixValue, MixValue]:
        """level: "-12dB" (where 0 dB is; on a scale in dB), "75%" (of the range), "off", or a number on the
        device's own scale. relative: change the level by that much ("+3dB", "-10%", "-5").
        Clamped to the range. -> (before, after)."""
        m = self._mixer(track)
        before = m.level(track)
        target = _mix_target(before, level, relative, "level")
        after = m.set_level(track, target)
        self.log("mix", track, f"level {after.text} (was {before.text})", source=source)
        return before, after

    def set_track_pan(self, track: int, pan: str | int | float, source: str = "server") -> tuple[MixValue, MixValue]:
        """pan: "center", "L30" / "R50" (percent of one side), "left" / "right", "-30%" (left) / "+50%" (right), or
        a number on the device's own scale. -> (before, after)."""
        m = self._mixer(track)
        before = m.pan(track)
        if before is None:
            raise ValueError(f"track {track} has no pan")
        target = _mix_target(before, pan, False, "pan")
        after = m.set_pan(track, target)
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

    def sounds(self, track: int) -> list[tuple[str, str]]:
        if self.backend.sounds is None:
            raise NotSupported("this device cannot change a track's sound")
        self.track_info(track)
        return self.backend.sounds.sounds(track)

    def set_sound(self, track: int, name: str, group: str | None = None) -> tuple[str | None, str]:
        """-> (the sound before, the sound now)."""
        if self.backend.sounds is None:
            raise NotSupported("this device cannot change a track's sound")
        self.track_info(track)
        before = self.instrument(track)
        now = self.backend.sounds.set_sound(track, name, group)
        self.log("sound", track, f"sound {now}" + (f" (was {before})" if before else ""))
        return before, now

    # ---------------------------------------------------------- writing, undo
    def write(self, track: int, seq: Sequence, label: str, source: str = "server", key: Key | None = None,
              record: bool = True) -> WriteReport:
        if self.backend.writer is None:
            raise NotSupported("this device cannot be written to")
        with self._lock:
            grooved = (self._groove is not None or bool(self._pool) or bool(self._feels)) and self.groove_supported()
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
            report = self.backend.writer.write(track, self._shifted(seq, want, 1), label)
            if grooved or self._rendered.get(track) is not None:
                self._rendered[track] = want
                self._sync(skip=track)
            if record and (report.changed or report.length_changed or report.grid_changed):
                h = self.history.setdefault(track, [])
                h.append((label, before))
                del h[:-MAX_UNDO]
        self.log("write", track, f"{label}: {report.changed} step(s)/event(s) changed", {"notes": report.notes},
                 source=source)
        return report

    def undo(self, track: int) -> str | None:
        """Put back what the last write to the track replaced. -> its label, or None (nothing to undo)."""
        with self._lock:
            h = self.history.get(track)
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

        if self.backend.writer is None:
            raise NotSupported("this device cannot be written to")
        if self.engine is not None and track in self.engine.armed:
            raise ValueError(f"generative mode is armed on track {track}: disarm it first")
        with self._lock:
            seq = self.read(track)
            new = seq.copy()
            if note_only is not None:
                if seq.kind == "drums":
                    names = self.backend.writer.limits(track).drum_voices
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
                    grids = self.backend.writer.limits(track).grids
                    name = "1/16" if "1/16" in grids else seq.grid.name
                    step = grids.get(name, seq.grid.step)
                    bar = self._signatures.get(track, MT.COMMON).bar
                    steps = max(1, int(bar / step))
                    new.grid = Grid(step, steps, name)
                    new.length = step * steps
            report = self.write(track, new, f"clear {what}", source=source)
        return report, removed, what

    def undo_depth(self, track: int) -> int:
        return len(self.history.get(track, []))

    # ---------------------------------------------------------- saved states
    def save_state(self, name: str, note: str | None = None, exact: bool = True,
                   overwrite: bool = True) -> tuple["object", list[str]]:
        """Everything from the device into a file. -> (the SavedState, warnings)."""
        from . import states as S

        if self.backend.reader is None:
            raise NotSupported("this device cannot be read")
        path = S.path_for(name)
        if path.exists() and not overwrite:
            raise S.StateError(f"a state {name!r} exists (overwrite replaces it)")
        with self._lock:
            data, warnings = S.build(self, path.stem if path.parent == S.states_dir() else name, note, exact)
        S.write(path, data)
        self.log("state", None, f"saved state {data['name']!r}" + (" (exact copy)" if data.get("exact") else ""))
        return S.read(str(path)), warnings

    def load_state(self, name: str):
        """Read a state file into the session (the device is not touched). -> the SavedState."""
        from . import states as S

        self.loaded = S.read(name)
        self.log("state", None, f"loaded state {self.loaded.name!r} (not applied)")
        return self.loaded

    def compare_state(self) -> list[str]:
        """What differs between the loaded state and the device, track by track."""
        from . import states as S

        s = self.loaded
        if s is None:
            raise S.StateError("no state is loaded (load one first)")
        out = []
        for t in s.data.get("tracks", []):
            n = t["track"]
            try:
                self.track_info(n)
            except ValueError:
                out.append(f"track {n}: not on this device")
                continue
            diffs = []
            if t.get("instrument") and t["instrument"] != self.instrument(n):
                diffs.append(f"sound {self.instrument(n)} -> {t['instrument']}")
            if self.backend.mixer:
                lv, pn, mu = self.track_level(n), self.track_pan(n), self.track_muted(n)
                if t.get("level") and t["level"] != lv.text:
                    diffs.append(f"level {lv.text} -> {t['level']}")
                if t.get("pan") and pn and t["pan"] != pn.text:
                    diffs.append(f"pan {pn.text} -> {t['pan']}")
                if t.get("muted") is not None and t["muted"] != mu:
                    diffs.append("muted" if t["muted"] else "unmuted")
            if t.get("signature") and t["signature"] != self.signature_setting(n):
                diffs.append(f"time signature {self.signature_setting(n)} -> {t['signature']}")
            seq = s.sequences.get(n)
            if seq is not None and self.backend.reader is not None and not S.same_notes(seq, self.read(n)):
                cur = self.read(n)
                diffs.append(f"notes differ ({len(cur.sounding())} now, {len(seq.sounding())} saved)")
            out.append(f"track {n}: " + ("; ".join(diffs) if diffs else "as saved"))
        sg = s.data.get("groove")
        if sg is not None and self.groove_supported():
            now, saved = self._groove_normal(self._groove_data()), self._groove_normal(sg)
            if now != saved:
                out.append("groove: " + self._groove_summary() + " -> " + self._groove_summary(sg) + " (with the globals)")
            else:
                out.append("groove: as saved")
        return out

    def _apply_generic(self, s, t: int, parts: list[str], foreign: bool) -> list[str]:
        """A track of a saved state, as any device can take it: the notes fitted to its limits, the sound by name;
        foreign (from another kind of device): the mix too, as far as the scales agree."""
        from .music import notes_io as NIO

        b = self.backend
        out: list[str] = []
        try:
            td = s.track(t)
        except ValueError:
            return [f"track {t}: not in the state"]
        seq = s.sequences.get(t)
        if "notes" in parts and seq is not None and b.writer:
            cur = self.read(t)
            if (seq.kind == "drums") != (cur.kind == "drums"):
                return [f"track {t}: saved as {seq.kind}, here {cur.kind}: left out"]
            seq = seq.copy()
            if foreign:
                for e in seq.events:
                    e.extras = {}  # (the other device's own data)
            try:
                seq, notes = NIO.fit(seq, b.writer.limits(t), seq.grid.name if seq.grid else None, round_to=None)
                rep = b.writer.write(t, seq, f"state {s.name}")
                self._rendered[t] = None  # (the saved notes are without the groove: _sync puts it on)
                out.append(f"track {t}: {rep.changed} step(s)" + "".join(f"; {n}" for n in notes + rep.notes))
            except ValueError as e:
                out.append(f"track {t}: notes not written ({e})")
        if "sound" in parts and b.sounds and td.get("instrument"):
            inst = td["instrument"]
            group, _, name = inst.partition(" ")
            if inst.upper().startswith("DRUMS KIT "):
                group, name = None, inst[len("DRUMS kit "):]
            try:
                self.set_sound(t, name or inst, group if name else None)
            except ValueError:
                try:
                    self.set_sound(t, inst)
                except ValueError as e:
                    out.append(f"track {t}: sound not set ({e})")
        if foreign and "mix" in parts and b.mixer:
            try:
                if td.get("level"):
                    self.set_track_level(t, "off" if td["level"] == "OFF" else td["level"])
            except ValueError as e:
                out.append(f"track {t}: level not set ({e})")
            try:
                if td.get("pan"):
                    self.set_track_pan(t, td["pan"])
            except ValueError as e:
                out.append(f"track {t}: pan not set ({e})")
            if td.get("muted") is not None:
                self.set_track_muted(t, td["muted"])
        return out

    def apply_state(self, tracks: list[int] | None = None, parts: list[str] | None = None, exact: bool = False,
                    backup: bool = True) -> list[str]:
        """Put the loaded state onto the device: `tracks` (all), `parts` (all the backend knows: notes, sound, mix,
        globals). exact: the device's own copy of its project, whole (the song must be stopped).
        Before, the device's state is saved as "before apply" (backup). Note changes can be undone per track.
        -> what was done. The time signatures go with the notes."""
        from . import states as S

        s = self.loaded
        if s is None:
            raise S.StateError("no state is loaded (load one first)")
        b = self.backend
        all_tracks = [t.track for t in self.tracks()]
        tracks = sorted(set(tracks or all_tracks))
        for t in tracks:
            self.track_info(t)
            if self.engine is not None and t in self.engine.armed:
                raise ValueError(f"generative mode is armed on track {t}: disarm it first")
        dev = (s.data.get("device") or {}).get("backend")
        foreign = bool(dev and dev != b.name)
        if foreign and exact:
            raise S.StateError(f"the state was saved from another kind of device ({dev}), this is {b.name}: only its "
                               "notes, sounds and mix can be used, not the exact copy")
        if exact and self.playing(fresh=True):
            raise ValueError("stop the song first: the exact copy can only be loaded while it is stopped")
        out: list[str] = []
        if backup:
            _, w = self.save_state("before apply", "the device before the last apply", exact=exact)
            out.append("the device's state before is saved as 'before apply'" + (f" ({'; '.join(w)})" if w else ""))
        with self._lock:
            before = {t: self.read(t) for t in all_tracks} if b.reader else {}
            if exact:
                blob = s.exact
                if blob is None:
                    raise S.StateError(f"the state {s.name!r} has no exact copy")
                if not (b.states and b.states.exact_supported()):
                    raise NotSupported("this device cannot take an exact copy")
                if self.playing(fresh=True):
                    raise ValueError("stop the song first: the exact copy can only be loaded while it is stopped")
                if set(tracks) != set(all_tracks) or (parts and set(parts) != set(b.states.parts)):
                    raise ValueError("the exact copy goes back whole: every track, every part")
                b.states.apply_exact(blob)
                out.append(f"exact copy of {s.name!r} loaded into the device")
            else:
                parts = list(parts or (b.states.parts if b.states else ("notes", "sound")))
                why = (f"saved from another kind of device, {dev}" if foreign else
                       b.states.compatible(s.data["backend"]) if b.states and s.data.get("backend") else "no data")
                if b.states and why is None:
                    out += b.states.apply(s.data["backend"], tracks, parts)
                else:  # another device / firmware: the generic part (notes, sound by name, mix, tempo)
                    out.append(f"(the device's own data cannot be used: {why}; the notes, and sounds by name)")
                    for t in tracks:
                        out += self._apply_generic(s, t, parts, foreign)
                    if foreign and "globals" in parts and s.data.get("tempo") and self.tempo_range():
                        _, now = self.set_tempo(s.data["tempo"])
                        out.append(f"tempo {now:g} BPM")
            if not exact and "globals" in (parts or ()) and s.data.get("keys"):  # (Ostinato's keys; onto a device that has keys)
                try:
                    self.keys.from_dict(s.data["keys"])
                    out.append("keys: " + "; ".join([self.set_key_text()] + self._push_keys(self._melodic())))
                except (ValueError, KeyError, TypeError) as e:
                    out.append(f"keys not set: {e}")
            sg = s.data.get("groove") or {}
            if self.groove_supported():
                rendered = {int(k): Groove.from_dict(v) if v else None for k, v in (sg.get("rendered") or {}).items()}
                if exact or (not foreign and b.states and why is None and "notes" in parts):
                    for t in (all_tracks if exact else tracks):  # (the device's own data: as it was written then)
                        self._rendered[t] = rendered.get(t)
                if (exact or "globals" in parts) and "groove" in sg:
                    self._groove_from(sg)
                    out.append("groove: " + self._groove_summary())
                self._grids_seen = None
                self._sync()
            if "notes" in (parts or ("notes",)):
                for t in tracks:  # (how they are counted goes with the notes; older states do not say)
                    sig = next((x.get("signature") for x in s.data.get("tracks", []) if x["track"] == t), None)
                    if sig:
                        try:
                            self.set_signature(t, sig)
                        except ValueError as e:
                            out.append(f"track {t}: time signature not set ({e})")
            # the notes can be undone per track (as any write)
            for t, seq in before.items():
                if not S.same_notes(seq, self.read(t)):
                    h = self.history.setdefault(t, [])
                    h.append((f"state {s.name}", seq))
                    del h[:-MAX_UNDO]
        self.log("state", None, f"applied state {s.name!r}" + (" (exact)" if exact else
                 f" to track(s) {', '.join(map(str, tracks))}: {', '.join(parts)}"))
        return out
