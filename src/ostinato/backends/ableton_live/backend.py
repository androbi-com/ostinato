"""Ableton Live as a backend (ostinato.backends.base.Backend), through Ostinato's Remote Script inside Live.

Ostinato's track n plays on Live's n-th MIDI track (audio and group tracks are not counted), in that track's first
clip slot: the first scene's row is Ostinato's playback register. The session writes the pattern of the clip each track
plays into it (grooves applied, as Live notes: render.py) and Live plays it with its own instruments; scenes and clips
are switched in Ostinato, which rewrites the row and launches it again at the switch (`held`). Live's other clips are
left alone.

An edit made in Live to one of these clips is read back (Live tells the script its notes changed): what differs from
what was written is taken into Ostinato's project (`reader`, and a "sequence" event). So are Live's mute, solo, level,
pan and tempo ("mix" and "parameter" events).

Live is not started from here: the backend connects whenever Live runs with the control surface "Ostinato" chosen,
and says why not meanwhile (not_ready). The script is installed into Live's User Library (install.py) when this
backend starts.
"""
from __future__ import annotations

import itertools
import logging
import math
import queue
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable

from ...model import DeviceEvent, MixValue, Sequence, TrackInfo, WriteLimits, WriteReport, ostinato_limits
from ...music import fit as FIT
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
        return cfg


def _empty(kind: str) -> Sequence:
    from ...project import empty_seq

    return empty_seq(kind == "drums")


def _level(db: float | None, inactive: str | None = None) -> MixValue:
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
        self.link.try_now(1.5)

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
        elif e in ("mix", "tracks", "tempo", "transport", "switched"):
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
        self.emit(DeviceEvent("connection", None, f"Ableton Live {self.hello.get('live', '')} connected"))
        if self.hello.get("version") != INSTALL_VERSION():
            self.emit(DeviceEvent("connection", None, "Live runs an older Ostinato Remote Script: start Live again "
                                                      "to use the installed one"))
        if self.kinds:
            self._ensure_tracks()
        self.emit(DeviceEvent("connection", None, "ready"))  # (the session gives it Ostinato's sequence)

    def _on_down(self, why: str) -> None:
        with self.lock:
            self.state = None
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
        before = {x["track"]: key(x) for x in old["tracks"]}
        for x in self.state["tracks"]:  # (any track: a refresh for another one may have seen this one's change)
            t = x["track"]
            if t <= len(self.kinds) and before.get(t) != key(x):
                self.emit(DeviceEvent("mix", t, f"track {t}'s mix changed in Live"))

    def _on_tempo(self, m: dict) -> None:
        with self.lock:
            if self.state is None or self.tempo_told is not None and abs(self.tempo_told - m["tempo"]) < 1e-6:
                return
            self.state["tempo"] = self.tempo_told = m["tempo"]
        self.emit(DeviceEvent("parameter", None, f"tempo {m['tempo']:g} BPM in Live", {"tempo": m["tempo"]}))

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
                self.seqs[t] = from_notes(base, r["notes"], r["length"])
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
        if self.connected:
            self._ensure_tracks()

    def _ensure_tracks(self) -> None:
        if not self.conf["create_tracks"] or self.state is None or len(self.state["tracks"]) >= len(self.kinds):
            return
        names = [f"{'Drums' if k == 'drums' else 'Track'} {i + 1}" for i, k in enumerate(self.kinds)]
        try:
            st = self.rq("ensure_tracks", count=len(self.kinds), names=names)
        except (LiveGone, RuntimeError) as e:
            self.emit(DeviceEvent("connection", None, f"MIDI tracks could not be added in Live: {e}"))
            return
        with self.lock:
            self.state = {k: st[k] for k in ("tempo", "signature", "playing", "beat", "tracks")}
        self.emit(DeviceEvent("connection", None, f"{st['made']} MIDI track(s) added in Live"))

    def why(self) -> str | None:
        if self.connected:
            return None
        return (self.link.error if self.link is not None and self.link.error else None) or \
            "Ableton Live is not connected yet"

    # ---- sequences
    def seq(self, track: int) -> Sequence:
        with self.lock:
            s = self.seqs.get(track)
            kind = self.kinds[track - 1] if track <= len(self.kinds) else "melodic"
            return s.copy() if s is not None else _empty(kind)

    def set_seq(self, track: int, seq: Sequence) -> None:
        notes = to_notes(seq)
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
        return ("Using Ableton Live.\n\n" if self.dev.connected else "Ableton Live is chosen as the device, but: "
                + (self.dev.why() or "") + "\n\n") + self.overview()

    def disconnect(self) -> str:
        self.dev.close()
        return "Ableton Live is no longer used; Ostinato's project is kept (and so are Live's clips)."

    def status(self) -> dict[str, Any]:
        d = self.dev
        live = (d.hello or {}).get("live")
        return {"connected": d.connected, "port": f"Ableton Live ({HOST}:{d.conf['port']})",
                "firmware": f"Ableton Live {live}" if live else "Ableton Live",
                "sync": "ready" if d.connected else (d.why() or "not started")}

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


class _Tracks(_Part):
    def list_tracks(self) -> list[TrackInfo]:
        d = self.dev
        return [TrackInfo(t, f"Track {t}", d.kinds[t - 1], _instrument(d.state["tracks"][t - 1]))
                for t in range(1, d.count() + 1)]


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
        return _instrument(self.dev.info(track))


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
counted), in its first clip slot (the first scene's row), with the instrument the user loaded there in Live: the
sounds are chosen in Live, not here. Ostinato writes the clip each of its tracks plays into that row and launches it
(scenes and clips are started in Ostinato); Live's other clips are left alone. Edits made in Live to that row's clips,
and Live's mute, solo, level, pan and tempo, come back into Ostinato's project. Drum tracks send General MIDI drum notes
(36 kick, 38 snare, 42 closed hat ...), as Live's Drum Racks have them."""

    def __init__(self):
        d = self.dev = _Live()
        self.connection = _Connection(d)
        self.tracks = _Tracks(d)
        self.writer = _Writer(d)
        self.reader = _Reader(d)
        self.instruments = _Instruments(d)
        self.mixer = _Mixer(d)
        self.tempo = self.tempo_control = _Tempo(d)
        self.transport = _Transport(d)
        self.changes = _Changes(d)

    def start(self) -> None:
        self.dev.open()

    def stop(self) -> None:
        self.dev.close()

    def setups(self) -> list:
        return [LiveSetup]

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
        if cls is LiveSetup and self.dev.wanted:
            self.dev.open()
            self.dev.emit(DeviceEvent("connection", None, "settings applied"))
