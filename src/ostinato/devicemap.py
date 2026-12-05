"""Ostinato's tracks on a device: which of Ostinato's tracks the device plays, and on which of its own tracks.

A sequence has any number of tracks (1..model.MAX_TRACKS); a device has its own:

- A device that takes any number of tracks (Backend.flexible_tracks, e.g. the virtual device) plays them all, each on
  its track of the same number (the session gives it the tracks' kinds: Backend.set_track_kinds).
- A device with tracks of its own (the FM-1: three melodic tracks and a drum track) plays the tracks chosen for it
  (Project.device_tracks, chosen on the Transfer tab; by default the first melodic tracks and the first drum track):
  the chosen melodic tracks on its melodic tracks in order, the chosen drum track on its drum track.

MappedBackend stands in for the backend in the session: the same capabilities, with Ostinato's track numbers. For a
track the device does not play, writes to the device are left out, its limits are Ostinato's own, its sounds to
choose from are those of a device track of its kind; the device's notices about its own tracks come back with
Ostinato's numbers (about a device track that plays none of Ostinato's: dropped).
"""
from __future__ import annotations

import dataclasses
import inspect
from typing import Any

from .model import DeviceEvent, TrackInfo, WriteReport, ostinato_limits


def default_choice(kinds: list[str], device: list[TrackInfo]) -> list[int]:
    """The tracks a device with tracks of its own plays by default: the first melodic tracks (as many as it has
    melodic tracks), the first drum track (if it has one). kinds: Ostinato's tracks' kinds, track 1 first."""
    n_mel = sum(1 for t in device if t.kind != "drums")
    n_drum = sum(1 for t in device if t.kind == "drums")
    mel = [i + 1 for i, k in enumerate(kinds) if k != "drums"][:n_mel]
    drum = [i + 1 for i, k in enumerate(kinds) if k == "drums"][:n_drum]
    return sorted(mel + drum)


def check_choice(choice: list[int], kinds: list[str], device: list[TrackInfo]) -> list[int]:
    """A choice of tracks for a device with tracks of its own (ValueError where it cannot play them)."""
    out = []
    for n in choice:
        n = int(n)
        if not 1 <= n <= len(kinds):
            raise ValueError(f"no track {n}")
        if n not in out:
            out.append(n)
    n_mel = sum(1 for t in device if t.kind != "drums")
    n_drum = sum(1 for t in device if t.kind == "drums")
    mel = [n for n in out if kinds[n - 1] != "drums"]
    drum = [n for n in out if kinds[n - 1] == "drums"]
    if len(mel) > n_mel:
        raise ValueError(f"the device has {n_mel} melodic track{'s' if n_mel != 1 else ''}: choose at most {n_mel}")
    if len(drum) > n_drum:
        raise ValueError(f"the device has {n_drum} drum track{'s' if n_drum != 1 else ''}: choose at most {n_drum}")
    return sorted(out)


def mapping(choice: list[int], kinds: list[str], device: list[TrackInfo]) -> dict[int, int]:
    """Ostinato's track -> the device's track, for the chosen tracks (melodic onto melodic in order, drums onto
    drums)."""
    out = {}
    for want_drums in (False, True):
        mine = [n for n in choice if (kinds[n - 1] == "drums") == want_drums]
        theirs = [t.track for t in device if (t.kind == "drums") == want_drums]
        out.update(zip(mine, theirs))
    return out


class _Unmapped(Exception):
    pass


class MappedBackend:
    """The backend, with Ostinato's track numbers (see the module's doc). session: the Session (its tracks, and the
    device's tracks chosen for it)."""

    def __init__(self, backend, session):
        self._b = backend
        self._s = session
        for cap in ("tracks", "reader", "writer", "keys", "instruments", "changes", "parameters", "controls", "mixer",
                    "sounds"):
            obj = getattr(backend, cap, None)
            setattr(self, cap, None if obj is None else _Capability(cap, obj, self))

    @property
    def real(self):
        return self._b

    def __getattr__(self, name: str) -> Any:  # (everything else as the backend has it)
        return getattr(self._b, name)

    # ---- the mapping
    def device_tracks(self) -> list[TrackInfo]:
        """The device's own tracks (its numbers)."""
        t = self._b.tracks
        return t.list_tracks() if t is not None else []

    def to_device(self) -> dict[int, int]:
        """Ostinato's track -> the device's track it plays on (only the tracks the device plays)."""
        kinds = self._s.track_kinds()
        if self._b.tracks is None:
            return {n: n for n in range(1, len(kinds) + 1)}
        dev = self.device_tracks()
        if getattr(self._b, "flexible_tracks", False):  # (each on its own number, once the device has it so)
            have = {t.track: t.kind for t in dev}
            return {n: n for n, k in enumerate(kinds, 1)
                    if n in have and (have[n] == "drums") == (k == "drums")}
        return mapping(self._s.device_choice(dev), kinds, dev)

    def device_track(self, track: int) -> int | None:
        return self.to_device().get(track)

    def ost(self, device_track: int) -> int | None:
        return next((o for o, d in self.to_device().items() if d == device_track), None)

    def kind(self, track: int) -> str:
        kinds = self._s.track_kinds()
        return kinds[track - 1] if 1 <= track <= len(kinds) else "melodic"

    def kind_sounds(self, kind: str) -> list:
        """The sounds the device offers for a kind of track ("melodic" / "drums"): [(group, name)]."""
        if self.sounds is None:
            return []
        n = next((i + 1 for i, k in enumerate(self._s.track_kinds()) if k == kind), None)
        if n is not None:
            return self.sounds.sounds(n)
        of_kind = getattr(self._b.sounds, "sounds_of_kind", None)
        if of_kind is not None:
            return of_kind(kind)
        stand = next((t.track for t in self.device_tracks() if (t.kind == "drums") == (kind == "drums")), None)
        return self._b.sounds.sounds(stand) if stand is not None else []

    def stand_in(self, track: int) -> int | None:
        """A device track of the track's kind (for what it offers: its sounds), for a track the device does not
        play."""
        drum = self.kind(track) == "drums"
        return next((t.track for t in self.device_tracks() if (t.kind == "drums") == drum), None)


class _Capability:
    """A capability of the backend, its methods taking Ostinato's track numbers."""

    # for a track the device does not play: what the method gives instead (a callable of (mapped, track, args))
    def __init__(self, name: str, obj, mb: MappedBackend):
        self._name, self._obj, self._mb = name, obj, mb

    def __getattr__(self, attr: str) -> Any:
        v = getattr(self._obj, attr)
        if not callable(v):
            return v
        if self._name == "tracks" and attr == "list_tracks":
            return self._list_tracks
        if self._name == "changes" and attr == "subscribe":
            return self._subscribe
        try:
            params = list(inspect.signature(v).parameters)
        except (TypeError, ValueError):
            return v
        if not params or params[0] != "track":
            if self._name == "controls" and attr == "open":
                return self._wrap(v, 1)
            return v
        return self._wrap(v, 0)

    def _wrap(self, fn, pos: int):
        mb, cap, name = self._mb, self._name, fn.__name__

        def call(*args, **kw):
            args = list(args)
            track = args[pos] if len(args) > pos else kw.get("track")
            if track is None:  # (e.g. parameters(None): the globals)
                return fn(*args, **kw)
            d = mb.device_track(int(track))
            if d is None:
                return _not_played(mb, cap, name, int(track), fn, args, kw, pos)
            if len(args) > pos:
                args[pos] = d
            else:
                kw["track"] = d
            return fn(*args, **kw)
        return call

    def _list_tracks(self) -> list[TrackInfo]:
        """The tracks the device plays, by Ostinato's numbers."""
        back = {d: o for o, d in self._mb.to_device().items()}
        return sorted((TrackInfo(back[t.track], f"Track {back[t.track]}", t.kind, t.instrument)
                       for t in self._obj.list_tracks() if t.track in back), key=lambda t: t.track)

    def _subscribe(self, fn) -> None:
        mb = self._mb

        def relay(ev: DeviceEvent) -> None:
            if ev.track:
                o = mb.ost(ev.track)
                if o is None:
                    return  # (a device track that plays none of Ostinato's)
                if o != ev.track:
                    ev = dataclasses.replace(ev, track=o)
            fn(ev)
        self._obj.subscribe(relay)


def _not_played(mb: MappedBackend, cap: str, name: str, track: int, fn, args, kw, pos):
    """A call about a track the device does not play."""
    if cap == "writer" and name == "limits":
        drum = mb.kind(track) == "drums"
        from .backends.virtual_gm import gm

        return ostinato_limits(drum, dict(gm.DRUMS) if drum else None)
    if cap == "writer" and name == "write":
        return WriteReport(0, ["not played on this device"])
    if cap == "sounds" and name in ("sounds", "set_sound"):
        stand = mb.stand_in(track)
        if stand is None:
            if name == "sounds":
                return []
            raise ValueError("the device has no sounds for this kind of track")
        if name == "sounds":
            return fn(stand)
        sound, group = (args[pos + 1] if len(args) > pos + 1 else kw.get("name")), \
            (args[pos + 2] if len(args) > pos + 2 else kw.get("group"))
        names = {n.lower(): n for g, n in mb.real.sounds.sounds(stand) if group is None or g == group}
        if str(sound).lower() not in names:
            raise ValueError(f"no sound {sound!r} on this device")
        return names[str(sound).lower()]
    if cap == "sounds" and name == "fixed":
        return None
    if cap in ("instruments", "keys") and name in ("instrument", "key", "set_key"):
        return None
    if cap == "keys" and name == "describe":
        return "not played on this device"
    if cap == "parameters":
        return "this track is not played on the device"
    raise ValueError(f"track {track} is not played on the device (choose it on the Transfer tab)")
