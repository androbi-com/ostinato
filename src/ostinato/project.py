"""Ostinato's sequence: what Ostinato holds and edits, whatever device plays it (<config>/project.json).

Tracks 1..n (1 to model.MAX_TRACKS; melodic or drums, in any order), each with its pattern (up to model.MAX_STEPS
steps), its sound by name, its level (in dB), pan and mute; the tempo; the tracks' time signatures; the grooves (both
modes, the pool, the tracks' push / lay back: the session's _groove_data, with "bypass"); for a device with tracks of
its own (e.g. the FM-1), which tracks it plays (device_tracks). The keys are Ostinato's too (keys.json). Nothing here
depends on a device.

A device plays it: the session writes it there over the live link (ostinato.session), within the device's limits,
which are Ostinato's while that device is connected. A saved sequence (ostinato.states) is this, in a file.
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field

from .model import GRIDS, LEVEL_DB_MAX, LEVEL_DB_MIN, MAX_TRACKS, Grid, Sequence, old_level_db

log = logging.getLogger("ostinato.project")

NTRK, DRUMS = 4, 4  # the layout before tracks could be added and removed (1-3 melodic, 4 drums): older files
DEFAULT_STEPS, DEFAULT_GRID = 16, "1/16"


@dataclass
class TrackState:
    track: int
    kind: str  # "melodic" / "drums" (the pattern's own kind may say "chords")
    seq: Sequence
    sound: str | None = None  # its sound by name (None: whatever the device has)
    sound_group: str | None = None  # where the device lists that sound (e.g. a synth engine), if it says
    level_db: float | None = 0.0  # its level in dB (LEVEL_DB_MIN .. LEVEL_DB_MAX); None: off
    pan: int = 0  # -100..100
    muted: bool = False

    @property
    def name(self) -> str:
        return f"Track {self.track}"

    def to_dict(self) -> dict:
        from .states import seq_to_dict

        return {"track": self.track, "kind": self.kind, "sound": self.sound, "sound_group": self.sound_group,
                "level_db": self.level_db, "pan": self.pan, "muted": self.muted, "seq": seq_to_dict(self.seq)}

    @classmethod
    def from_dict(cls, d: dict) -> "TrackState":
        from .states import seq_from_dict

        return cls(int(d["track"]), str(d.get("kind") or "melodic"), seq_from_dict(d["seq"]), d.get("sound"),
                   d.get("sound_group"), clamp_db(d["level_db"] if "level_db" in d else old_level_db(d.get("level", 112))),
                   max(-100, min(100, int(d.get("pan") or 0))), bool(d.get("muted")))


def empty_seq(drum: bool, steps: int = DEFAULT_STEPS, grid: str = DEFAULT_GRID) -> Sequence:
    q = GRIDS[grid]
    return Sequence("drums" if drum else "melodic", q * steps, [], Grid(q, steps, grid))


@dataclass
class Project:
    tempo: float = 120.0
    tracks: list[TrackState] = field(default_factory=list)
    signatures: dict[int, str] | None = None  # track -> its fixed time signature ("6/8"; the others: auto)
    grooves: dict | None = None  # the grooves (ostinato.session: _groove_data); None: not set yet
    # a device with tracks of its own: backend name -> the tracks it plays (chosen on the Transfer tab)
    device_tracks: dict[str, list[int]] = field(default_factory=dict)

    @classmethod
    def default(cls) -> "Project":
        """An empty sequence: one melodic track."""
        return cls(120.0, [TrackState(1, "melodic", empty_seq(False))])

    @classmethod
    def legacy(cls) -> "Project":
        """The four tracks of before (1-3 melodic, 4 drums): for older files."""
        return cls(120.0, [TrackState(t, "drums" if t == DRUMS else "melodic", empty_seq(t == DRUMS))
                           for t in range(1, NTRK + 1)])

    def add_track(self, kind: str) -> TrackState:
        """A new, empty track at the end."""
        if len(self.tracks) >= MAX_TRACKS:
            raise ValueError(f"a sequence has at most {MAX_TRACKS} tracks")
        kind = "drums" if kind == "drums" else "melodic"
        t = TrackState(len(self.tracks) + 1, kind, empty_seq(kind == "drums"))
        self.tracks.append(t)
        return t

    def remove_track(self, track: int) -> TrackState:
        """Take a track out; the ones after it move up one (their time signatures and device places with them)."""
        t = self.track(track)
        if len(self.tracks) < 2:
            raise ValueError("a sequence has at least one track")
        self.tracks.remove(t)
        for x in self.tracks:
            if x.track > track:
                x.track -= 1
        if self.signatures is not None:
            self.signatures = {renumber(n, track): v for n, v in self.signatures.items() if n != track}
        self.device_tracks = {b: [renumber(n, track) for n in xs if n != track] for b, xs in self.device_tracks.items()}
        return t

    def move_track(self, track: int, to: int) -> None:
        """Track `track` becomes track `to`; the ones between move one place to make room (their time signatures and
        device places with them)."""
        self.track(track)
        if not 1 <= to <= len(self.tracks):
            raise ValueError(f"no place {to} (Ostinato's sequence has {len(self.tracks)} tracks)")
        for x in self.tracks:
            x.track = moved_to(x.track, track, to)
        self.tracks.sort(key=lambda x: x.track)
        if self.signatures is not None:
            self.signatures = {moved_to(n, track, to): v for n, v in self.signatures.items()}
        self.device_tracks = {b: [moved_to(n, track, to) for n in xs] for b, xs in self.device_tracks.items()}

    def track(self, track: int) -> TrackState:
        for t in self.tracks:
            if t.track == track:
                return t
        raise ValueError(f"no track {track} (Ostinato's sequence has {len(self.tracks)})")

    def copy(self) -> "Project":
        return Project.from_dict(self.to_dict())

    def to_dict(self) -> dict:
        return {"format": 1, "tempo": self.tempo, "tracks": [t.to_dict() for t in self.tracks],
                "signatures": None if self.signatures is None else {str(t): v for t, v in sorted(self.signatures.items())},
                "grooves": self.grooves, "device_tracks": {b: list(xs) for b, xs in self.device_tracks.items()}}

    @classmethod
    def from_dict(cls, d: dict) -> "Project":
        tracks = [TrackState.from_dict(x) for x in d.get("tracks") or []]
        if not 1 <= len(tracks) <= MAX_TRACKS or [t.track for t in tracks] != list(range(1, len(tracks) + 1)):
            raise ValueError(f"an Ostinato sequence has tracks 1..n (n: 1 to {MAX_TRACKS})")
        sigs = d.get("signatures")
        dev = {str(b): [int(n) for n in xs if 1 <= int(n) <= len(tracks)]
               for b, xs in (d.get("device_tracks") or {}).items() if isinstance(xs, list)}
        return cls(float(d.get("tempo") or 120.0), tracks,
                   None if sigs is None else {int(t): str(v) for t, v in sigs.items()}, d.get("grooves"), dev)

    # ---- the file
    @staticmethod
    def path():
        from .config import config_dir

        return config_dir() / "project.json"

    @classmethod
    def load(cls) -> "Project | None":
        """The project as last kept, or None (there is none yet: the first start)."""
        try:
            return cls.from_dict(json.loads(cls.path().read_text(encoding="utf-8")))
        except FileNotFoundError:
            return None
        except (OSError, ValueError, KeyError, TypeError) as e:
            log.warning("project.json: %s", e)
            return None

    @classmethod
    def from_virtual_device(cls) -> "Project | None":
        """What the virtual device kept in its own file before it was a player of Ostinato's sequence
        (<config>/virtual_gm/project.json): its patterns (without the grooves written into them, grooves.json's
        "rendered"), sounds, mix and tempo, as Ostinato's sequence. None: none."""
        from .backends.virtual_gm import gm
        from .config import backend_dir
        from .states import seq_from_dict

        from .config import config_dir
        from .model import Groove

        path = backend_dir("virtual_gm") / "project.json"
        try:  # (the grooves written into its patterns then: taken off, Ostinato applies its grooves itself)
            rendered = (json.loads((config_dir() / "grooves.json").read_text(encoding="utf-8"))
                        .get("virtual_gm") or {}).get("rendered") or {}
        except (OSError, ValueError, AttributeError):
            rendered = {}
        try:
            d = json.loads(path.read_text(encoding="utf-8"))
            p = cls.legacy()
            p.tempo = float(d["tempo"])
            for t, x in zip(p.tracks, d["tracks"]):
                t.seq = seq_from_dict(x["seq"])
                g = Groove.from_dict(rendered[str(t.track)]) if rendered.get(str(t.track)) else None
                for e in t.seq.events if g is not None else ():
                    e.offset -= g.lag(e.start)
                prog = int(x["program"])
                t.sound = (f"DRUMS kit {next((n for q, n in gm.KITS if q == prog), prog)}" if t.track == DRUMS
                           else gm.SOUNDS[prog][1])
                t.level_db, t.pan, t.muted = old_level_db(x["level"]), int(x["pan"]), bool(x["muted"])
            return p
        except FileNotFoundError:
            return None
        except (OSError, ValueError, KeyError, TypeError, IndexError) as e:
            log.warning("the virtual device's patterns (%s): %s", path, e)
            return None

    def save(self) -> None:
        path = self.path()
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.to_dict(), indent=1), encoding="utf-8")
            tmp.replace(path)
        except OSError as e:
            log.warning("saving project.json: %s", e)


def renumber(n: int, removed: int) -> int:
    """A track's number after track `removed` was taken out (the ones after it move up one)."""
    return n - 1 if n > removed else n


def moved_to(n: int, track: int, to: int) -> int:
    """A track's number after track `track` became track `to` (the ones between move one place)."""
    if n == track:
        return to
    if track < n <= to:
        return n - 1
    if to <= n < track:
        return n + 1
    return n


def clamp_db(db) -> float | None:
    """A level in dB within Ostinato's range (None, or below it: off)."""
    if db is None:
        return None
    db = float(db)
    return None if db < LEVEL_DB_MIN else min(LEVEL_DB_MAX, round(db, 2))


def db_text(db: float | None) -> str:
    return "off" if db is None else f"{db:+.1f}dB".replace("+0.0dB", "0.0dB")
