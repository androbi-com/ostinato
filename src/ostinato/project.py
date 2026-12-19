"""A project: what Ostinato holds and edits, whatever device plays it (<projects folder>/<name>/project.json).

Tracks 1..n (1 to model.MAX_TRACKS; melodic or drums, in any order). A track has what is its own whatever it plays:
its sound by name, its level (in dB), pan and mute; and its sequences (as clips in a column of Ableton's session view):
patterns (up to model.MAX_STEPS steps), each with its time signature, one of which is the track's active sequence, the
one it plays and the tools edit. A scene is a row of that grid: a cell in every track, holding one of the track's
clips or nothing (launching the row stops that track); a clip is in exactly one cell (no clip is shared between
rows: copies are copies). The controllers' scene buttons 1-8 start the first eight rows. The project also has the tempo, the keys (the shared
key and the tracks' own), the grooves (both modes, the pool, the tracks' push / lay back: the session's _groove_data,
with "bypass").
Nothing here depends on a device.

Tracks and sequences have ids that do not change (a scene refers to them by id); a track's number is its place.
normalize() keeps the grid so (and makes it so in projects of before, where a scene could share a clip with another,
or leave a track as it was).

A device plays the active sequences: the session writes them there over the live link (ostinato.session), within the
device's limits, which are Ostinato's while that device is connected.

Before tracks had sequences of their own, a project was a folder of sequences (all the tracks' patterns, sounds and mix
together, one file each) and Ostinato kept a working copy of the current one (<config>/project.json): ostinato.projects
makes such a project one of these (each sequence a scene: from_sequence_dict, take_scene).
"""
from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field

from .model import GRIDS, LEVEL_DB_MAX, LEVEL_DB_MIN, MAX_TRACKS, Grid, Sequence, old_level_db

log = logging.getLogger("ostinato.project")

FORMAT = 2  # (1: a single sequence of all the tracks, as kept before tracks had sequences of their own)
NTRK, DRUMS = 4, 4  # the layout before tracks could be added and removed (1-3 melodic, 4 drums): older files
DEFAULT_STEPS, DEFAULT_GRID = 16, "1/16"
FIRST_SCENE = "Scene 1"


@dataclass
class Clip:
    """One of a track's sequences: a pattern, named (unique within its track), its time signature (None: auto) and
    its key (None: the track's; a melodic track's clip only)."""
    id: int
    name: str
    seq: Sequence
    signature: str | None = None
    key: tuple[int, str] | None = None  # (pitch class, scale)

    def to_dict(self) -> dict:
        from .states import seq_to_dict

        return {"id": self.id, "name": self.name, "signature": self.signature,
                **({"key": list(self.key)} if self.key else {}), "seq": seq_to_dict(self.seq)}

    @classmethod
    def from_dict(cls, d: dict) -> "Clip":
        from .states import seq_from_dict

        sig, key = d.get("signature"), d.get("key")
        return cls(int(d["id"]), str(d["name"]), seq_from_dict(d["seq"]), str(sig) if sig else None,
                   (int(key[0]) % 12, str(key[1])) if key else None)


@dataclass
class TrackState:
    track: int  # its place, 1-based
    kind: str  # "melodic" / "drums" (a pattern's own kind may say "chords")
    clips: list[Clip]  # its sequences (at least one)
    active: int  # the id of the one it plays (and the tools edit)
    sound: str | None = None  # its sound by name (None: whatever the device has)
    sound_group: str | None = None  # where the device lists that sound (e.g. a synth engine), if it says
    level_db: float | None = 0.0  # its level in dB (LEVEL_DB_MIN .. LEVEL_DB_MAX); None: off
    pan: int = 0  # -100..100
    muted: bool = False
    id: int = 0  # fixed (scenes refer to it)
    stopped: bool = False  # it plays none of its sequences (the active one is still the one the tools edit)
    drum_layout: str | None = None  # a drum track's layout and map (drumkit.py); None: the drums settings'
    drum_map: str | None = None

    @property
    def name(self) -> str:
        return f"Track {self.track}"

    @property
    def clip(self) -> Clip:
        """The active sequence."""
        return self.find(self.active)

    @property
    def seq(self) -> Sequence:
        """The active sequence's pattern."""
        return self.clip.seq

    @seq.setter
    def seq(self, seq: Sequence) -> None:
        self.clip.seq = seq

    def find(self, ref: int | str) -> Clip:
        """One of its sequences, by id or name."""
        for c in self.clips:
            if (c.id == ref) if isinstance(ref, int) else (c.name == ref):
                return c
        raise ValueError(f"track {self.track} has no clip {ref!r}")

    def has(self, ref: int | str) -> bool:
        try:
            self.find(ref)
            return True
        except ValueError:
            return False

    def device_seq(self) -> Sequence:
        """What the device plays: the active sequence's pattern; stopped, an empty one of its length."""
        seq = self.seq
        return Sequence(seq.kind, seq.length, [], seq.grid, seq.meter) if self.stopped else seq

    def clip_base(self) -> str:
        """What its clips are named after: its sound (its instrument), as a clip's name may be; else its kind."""
        s = re.sub(r"\s+", " ", re.sub(r"[^\w .,+()\-]", " ", self.sound or "")).strip(" .")[:70]
        return s or ("Drums" if self.kind == "drums" else f"Track {self.track}")

    def next_clip_name(self) -> str:
        """A new clip's name: "<its instrument> N", the lowest N not taken."""
        have = {c.name.lower() for c in self.clips if c.name}
        b, n = self.clip_base(), 1
        while f"{b} {n}".lower() in have:
            n += 1
        return f"{b} {n}"

    def unique_name(self, base: str) -> str:
        have = {c.name.lower() for c in self.clips}
        if base.lower() not in have:
            return base
        i = 2
        while f"{base} {i}".lower() in have:
            i += 1
        return f"{base} {i}"

    def to_dict(self) -> dict:
        return {"id": self.id, "track": self.track, "kind": self.kind, "sound": self.sound,
                "sound_group": self.sound_group, "level_db": self.level_db, "pan": self.pan, "muted": self.muted,
                "active": self.active, "sequences": [c.to_dict() for c in self.clips],
                **({"stopped": True} if self.stopped else {}),
                **({"drum_layout": self.drum_layout} if self.drum_layout else {}),
                **({"drum_map": self.drum_map} if self.drum_map else {})}

    @classmethod
    def from_dict(cls, d: dict) -> "TrackState":
        clips = [Clip.from_dict(x) for x in d.get("sequences") or []]
        if not clips:
            raise ValueError(f"track {d.get('track')} has no clip")
        active = int(d.get("active", clips[0].id))
        if not any(c.id == active for c in clips):
            active = clips[0].id
        return cls(int(d["track"]), str(d.get("kind") or "melodic"), clips, active, d.get("sound"),
                   d.get("sound_group"), clamp_db(d.get("level_db", 0.0)),max(-100, min(100, int(d.get("pan") or 0))),
                   bool(d.get("muted")), int(d.get("id") or 0), bool(d.get("stopped")),
                   d.get("drum_layout") if isinstance(d.get("drum_layout"), str) else None,
                   d.get("drum_map") if isinstance(d.get("drum_map"), str) else None)


@dataclass
class Scene:
    """A row: track id -> the id of the clip in its cell, or None: an empty cell (launching the row stops the track).
    Every track has a cell in every row (normalize)."""
    name: str
    slots: dict[int, int | None] = field(default_factory=dict)
    note: str = ""

    def to_dict(self) -> dict:
        return {"name": self.name, "slots": {str(t): c for t, c in self.slots.items()},
                **({"note": self.note} if self.note else {})}

    @classmethod
    def from_dict(cls, d: dict) -> "Scene":
        return cls(str(d["name"]), {int(t): None if c is None else int(c) for t, c in (d.get("slots") or {}).items()},
                   str(d.get("note") or ""))


def empty_seq(drum: bool, steps: int = DEFAULT_STEPS, grid: str = DEFAULT_GRID) -> Sequence:
    q = GRIDS[grid]
    return Sequence("drums" if drum else "melodic", q * steps, [], Grid(q, steps, grid))


@dataclass
class Project:
    tempo: float = 120.0
    tracks: list[TrackState] = field(default_factory=list)
    grooves: dict | None = None  # the grooves (ostinato.session: _groove_data); None: not set yet
    scenes: list[Scene] = field(default_factory=list)
    scene: str | None = None  # the scene started last (None: none)
    keys: dict | None = None  # ostinato.keys.KeyStore.to_dict(); None: not set yet
    created_at: str = ""
    song: list = field(default_factory=list)  # (planned: scenes in some order, each repeated so many times)
    next_id: int = 1
    signatures_unset: bool = False  # (the time signatures kept before they were Ostinato's: not taken yet)
    clips_named: bool = True  # (False: its clips' automatic names of before not yet after the instruments)
    name: str | None = field(default=None, compare=False)  # its folder (None: the project in use)
    fresh: bool = field(default=False, compare=False)  # made from nothing just now (the first start)
    converted: list[str] = field(default_factory=list, compare=False)  # made from a project of before: what to know
    # not in its folder yet (the empty project Ostinato starts with): written there, as a new project under `name`,
    # once it differs from `pristine` (what it was when the session was made), or when it must be (save(force))
    unsaved: bool = field(default=False, compare=False)
    pristine: dict | None = field(default=None, compare=False, repr=False)

    def new_id(self) -> int:
        n = self.next_id
        self.next_id += 1
        return n

    def _new_track(self, kind: str, clip_name: str, seq: Sequence | None = None) -> TrackState:
        kind = "drums" if kind == "drums" else "melodic"
        tid = self.new_id()
        c = Clip(self.new_id(), clip_name, seq if seq is not None else empty_seq(kind == "drums"))
        t = TrackState(len(self.tracks) + 1, kind, [c], c.id, id=tid)
        c.name = t.next_clip_name() if clip_name is None else clip_name
        return t

    @classmethod
    def default(cls) -> "Project":
        """An empty project: one melodic track, one scene."""
        p = cls(120.0, signatures_unset=True)
        p.tracks.append(p._new_track("melodic", None))
        p.scenes = [Scene(FIRST_SCENE, {p.tracks[0].id: p.tracks[0].active})]
        p.scene = FIRST_SCENE
        return p

    @classmethod
    def legacy(cls) -> "Project":
        """The four tracks of before (1-3 melodic, 4 drums): for older files."""
        p = cls(120.0, signatures_unset=True)
        for t in range(1, NTRK + 1):
            p.tracks.append(p._new_track("drums" if t == DRUMS else "melodic", None))
        p.scenes = [Scene(FIRST_SCENE, {t.id: t.active for t in p.tracks})]
        p.scene = FIRST_SCENE
        return p

    # ---- tracks
    def add_track(self, kind: str) -> TrackState:
        """A new, empty track at the end (its sequence in the current scene)."""
        if len(self.tracks) >= MAX_TRACKS:
            raise ValueError(f"a project has at most {MAX_TRACKS} tracks")
        sc = self.current_scene()
        t = self._new_track(kind, None)
        self.tracks.append(t)
        if sc is not None:
            sc.slots[t.id] = t.active
        return t

    def remove_track(self, track: int) -> TrackState:
        """Take a track out; the ones after it move up one (their device places with them)."""
        t = self.track(track)
        if len(self.tracks) < 2:
            raise ValueError("a project has at least one track")
        self.tracks.remove(t)
        for x in self.tracks:
            if x.track > track:
                x.track -= 1
        for sc in self.scenes:
            sc.slots.pop(t.id, None)
        return t

    def move_track(self, track: int, to: int) -> None:
        """Track `track` becomes track `to`; the ones between move one place to make room (their device places with
        them; scenes refer to tracks by id: nothing to change there)."""
        self.track(track)
        if not 1 <= to <= len(self.tracks):
            raise ValueError(f"no place {to} (the project has {len(self.tracks)} tracks)")
        for x in self.tracks:
            x.track = moved_to(x.track, track, to)
        self.tracks.sort(key=lambda x: x.track)

    def track(self, track: int) -> TrackState:
        for t in self.tracks:
            if t.track == track:
                return t
        raise ValueError(f"no track {track} (the project has {len(self.tracks)})")

    def track_by_id(self, tid: int) -> TrackState | None:
        return next((t for t in self.tracks if t.id == tid), None)

    @property
    def signatures(self) -> dict[int, str] | None:
        """The active sequences' time signatures: track -> "6/8" (the others: auto); None: not taken yet from what
        was kept before they were Ostinato's."""
        if self.signatures_unset:
            return None
        return {t.track: t.clip.signature for t in self.tracks if t.clip.signature}

    @signatures.setter
    def signatures(self, sigs: dict[int, str] | None) -> None:
        if sigs is None:
            self.signatures_unset = True
            return
        self.signatures_unset = False
        for t in self.tracks:
            v = sigs.get(t.track)
            t.clip.signature = str(v) if v and str(v) != "auto" else None

    # ---- a track's sequences
    def add_sequence(self, track: int, name: str | None = None, copy: bool = False) -> Clip:
        """A new sequence in a track: empty (the length of the active one), or a copy of the active one; named so,
        else "<the active one's name> copy" / "<instrument> <n>". It goes into a free cell of the track's column
        (place). It becomes the active one (it plays, unless the track is stopped)."""
        t = self.track(track)
        if name is not None:
            if t.has(name):
                raise ValueError(f"track {track} has a clip {name!r}")
        else:
            name = t.unique_name(f"{t.clip.name} copy") if copy else t.next_clip_name()
        cur = t.seq
        seq = cur.copy() if copy else Sequence(cur.kind, cur.length, [], cur.grid)
        c = Clip(self.new_id(), name, seq, t.clip.signature if copy else None, t.clip.key if copy else None)
        t.clips.append(c)
        self.place(t, c)
        t.active = c.id
        return c

    def place(self, t: TrackState, c: Clip) -> Scene:
        """A clip of no cell into the track's column: the current scene's cell if it is empty, else the first empty
        one below it, else above, else a new row at the end. -> the row."""
        if not self.scenes:
            self.scenes.append(Scene(self.unique_scene_name(), {x.id: None for x in self.tracks}))
        cur = next((i for i, sc in enumerate(self.scenes) if sc.name == self.scene), 0)
        order = self.scenes[cur:] + self.scenes[:cur]
        sc = next((x for x in order if x.slots.get(t.id) is None), None)
        if sc is None:
            sc = Scene(self.unique_scene_name(), {x.id: None for x in self.tracks})
            self.scenes.append(sc)
        sc.slots[t.id] = c.id
        return sc

    def row_of(self, t: TrackState, clip: int) -> int | None:
        """The row (0-based) of a clip's cell."""
        return next((i for i, sc in enumerate(self.scenes) if sc.slots.get(t.id) == clip), None)

    def normalize(self) -> list[str]:
        """The grid as it must be: every track has a cell in every row (a missing one: empty, which stops the
        track); a clip is in one cell (one in several: copies of its own in the others; one in none: into the first
        free cell of its column, or a new row); a track's clips in the order of their rows. -> what changed."""
        notes = []
        seen: dict[int, set[int]] = {t.id: set() for t in self.tracks}
        filled = 0
        for sc in self.scenes:
            slots = {}
            for t in self.tracks:
                if t.id not in sc.slots:
                    filled += 1
                c = sc.slots.get(t.id)
                if c is not None and not t.has(c):
                    c = None
                if c is not None and c in seen[t.id]:  # (shared: a copy of its own here)
                    o = t.find(c)
                    nc = Clip(self.new_id(), t.next_clip_name(), o.seq.copy(), o.signature, o.key)
                    t.clips.append(nc)
                    notes.append(f"{sc.name!r}, track {t.track}: its own copy of {o.name!r} ({nc.name!r})")
                    c = nc.id
                if c is not None:
                    seen[t.id].add(c)
                slots[t.id] = c
            sc.slots = slots
        if filled:
            notes.append(f"{filled} cell(s) that left a track as it was are empty now (they stop it)")
        for t in self.tracks:
            for c in [x for x in t.clips if x.id not in seen[t.id]]:
                sc = self.place(t, c)
                seen[t.id].add(c.id)
                notes.append(f"track {t.track}: {c.name!r} into the scene {sc.name!r}")
        for t in self.tracks:
            rows = {sc.slots.get(t.id): i for i, sc in enumerate(self.scenes)}
            t.clips.sort(key=lambda c: rows.get(c.id, len(self.scenes)))
        return notes

    def rename_sequence(self, track: int, ref: int | str, new: str) -> Clip:
        t = self.track(track)
        c = t.find(ref)
        if new != c.name and any(x.name.lower() == new.lower() for x in t.clips if x is not c):
            raise ValueError(f"track {track} has a clip {new!r}")
        c.name = new
        return c

    def delete_sequence(self, track: int, ref: int | str) -> Clip:
        """Take a sequence out of a track (not its only one); its cell is empty then (the row stops the track). The
        active one: the one next to it becomes active."""
        t = self.track(track)
        c = t.find(ref)
        if len(t.clips) < 2:
            raise ValueError(f"it is track {track}'s only clip")
        i = t.clips.index(c)
        t.clips.remove(c)
        if t.active == c.id:
            t.active = t.clips[min(i, len(t.clips) - 1)].id
        for sc in self.scenes:
            if sc.slots.get(t.id) == c.id:
                sc.slots[t.id] = None
        return c

    def move_sequence(self, track: int, ref: int | str, to: int) -> list[str]:
        """A clip to row `to` (1-based) of its column, changing places with what is there. -> the track's clips in
        their new order."""
        t = self.track(track)
        c = t.find(ref)
        if not 1 <= to <= len(self.scenes):
            raise ValueError(f"no row {to} (the project has {len(self.scenes)} scenes)")
        frm = self.scenes[self.row_of(t, c.id)]
        dst = self.scenes[to - 1]
        frm.slots[t.id], dst.slots[t.id] = dst.slots.get(t.id), c.id
        self.normalize()
        return [x.name for x in t.clips]

    # ---- scenes
    def scene_names(self) -> list[str]:
        return [sc.name for sc in self.scenes]

    def name_clips_once(self) -> bool:
        """A project of before: its clips' automatic names after the instruments, once. -> whether it did."""
        if self.clips_named:
            return False
        self.rename_auto_clips()
        self.clips_named = True
        return True

    def rename_auto_clips(self, track: TrackState | None = None, was: str | None = None) -> int:
        """Clips with the names they were given by themselves (after a scene: "Scene 1", "Verse (B)"; "Clip 2";
        after the sound the track had before, was: "Piano 3") get their track's: "<its instrument> N" (the number
        kept where it had one). -> how many were renamed."""
        scenes = {sc.name.lower() for sc in self.scenes} | {FIRST_SCENE.lower()}
        n = 0
        for t in [track] if track is not None else self.tracks:
            b = t.clip_base()
            for c in t.clips:
                low = c.name.lower()
                m = re.fullmatch(rf"{re.escape(was.lower())} (\d+)", low) if was else None
                auto = low in scenes or re.fullmatch(r"clip( \d+)?|track \d+ \d+|drums \d+", low) \
                    or (re.fullmatch(r"(.+) \((.+)\)", low) and re.fullmatch(r"(.+) \((.+)\)", low)[2] in scenes) \
                    or any(re.fullmatch(rf"{re.escape(s)} \d+", low) for s in scenes)
                if not (m or auto) or re.fullmatch(rf"{re.escape(b.lower())} \d+", low):
                    continue
                want = f"{b} {m[1]}" if m else None
                c.name = "\0"  # (its own old name is not in the way)
                c.name = want if want and want.lower() not in {x.name.lower() for x in t.clips} else t.next_clip_name()
                n += 1
        return n

    def find_scene(self, name: str) -> Scene:
        for sc in self.scenes:
            if sc.name == name:
                return sc
        raise ValueError(f"no scene {name!r} in the project")

    def has_scene(self, name: str) -> bool:
        return any(sc.name == name for sc in self.scenes)

    def current_scene(self) -> Scene | None:
        return next((sc for sc in self.scenes if sc.name == self.scene), None)

    def unique_scene_name(self, base: str = "Scene") -> str:
        have = {n.lower() for n in self.scene_names()}
        if base.lower() not in have and base != "Scene":
            return base
        i = 1
        while f"{base} {i}".lower() in have:
            i += 1
        return f"{base} {i}"

    def launch(self, name: str) -> list[int]:
        """A scene's sequences become their tracks' active ones; it becomes the current scene. -> the tracks whose
        active sequence changed."""
        sc = self.find_scene(name)
        changed = []
        for t in self.tracks:
            if t.id not in sc.slots:
                continue
            c = sc.slots[t.id]
            if c is None:
                if not t.stopped:
                    t.stopped = True
                    changed.append(t.track)
            elif t.has(c) and (c != t.active or t.stopped):
                t.active, t.stopped = c, False
                changed.append(t.track)
        self.scene = sc.name
        return changed

    def playing_differs(self, name: str) -> list[int]:
        """The tracks that play another sequence than the scene says."""
        sc = self.find_scene(name)
        return [t.track for t in self.tracks if t.id in sc.slots and sc.slots[t.id] != self.playing(t)]

    @staticmethod
    def playing(t: TrackState) -> int | None:
        """The id of the sequence a track plays (None: stopped)."""
        return None if t.stopped else t.active

    def capture(self, name: str, note: str = "") -> Scene:
        """What the tracks play now, as row `name`: copies of the clips they play, which they then play (what changes
        from now on changes in them), a stopped track's cell empty. A new row goes under the current one; a row of
        that name is replaced (its clips that nothing plays go). It becomes the current scene."""
        sc = next((x for x in self.scenes if x.name == name), None)
        if sc is None:
            sc = Scene(name, {}, note)
            cur = next((i for i, x in enumerate(self.scenes) if x.name == self.scene), len(self.scenes) - 1)
            self.scenes.insert(cur + 1, sc)
        else:
            sc.note = note or sc.note
        for t in self.tracks:
            old = sc.slots.get(t.id)
            if t.stopped:
                new = None
            elif old == t.active:
                continue  # (it plays this row's clip already)
            else:
                c = Clip(self.new_id(), t.next_clip_name(), t.seq.copy(), t.clip.signature, t.clip.key)
                t.clips.append(c)
                t.active, new = c.id, c.id
            sc.slots[t.id] = new
            if old is not None and old != t.active and t.has(old):
                t.clips = [x for x in t.clips if x.id != old]
        self.scene = name
        self.normalize()
        return sc

    def new_scene(self, name: str) -> Scene:
        """A scene of new, empty sequences (one in every track, named after it); not started."""
        if self.has_scene(name):
            raise ValueError(f"a scene {name!r} exists")
        slots = {}
        for t in self.tracks:
            c = Clip(self.new_id(), t.next_clip_name(), empty_seq(t.kind == "drums"))
            t.clips.append(c)
            slots[t.id] = c.id
        sc = Scene(name, slots)
        self.scenes.append(sc)
        return sc

    def duplicate_scene(self, name: str) -> Scene:
        """Copies of a scene's clips, in the next free row: the first row under it with no clip at all (it keeps its
        name), else a new row at the end. Not started."""
        src = self.find_scene(name)
        at = self.scenes.index(src)
        sc = next((x for x in self.scenes[at + 1:] if all(v is None for v in x.slots.values())), None)
        if sc is None:
            sc = Scene(self.unique_scene_name(), {})
            self.scenes.append(sc)
        for t in self.tracks:
            c = src.slots.get(t.id)
            if c is None or not t.has(c):
                sc.slots[t.id] = None
                continue
            orig = t.find(c)
            copy = Clip(self.new_id(), t.next_clip_name(), orig.seq.copy(), orig.signature, orig.key)
            t.clips.append(copy)
            sc.slots[t.id] = copy.id
        self.normalize()
        return sc

    def rename_scene(self, old: str, new: str) -> None:
        sc = self.find_scene(old)
        if new != old and any(n.lower() == new.lower() for n in self.scene_names() if n != old):
            raise ValueError(f"a scene {new!r} exists")
        sc.name = new
        if self.scene == old:
            self.scene = new

    # ---- the grid: a scene's slot in a track (a cell)
    def slot(self, scene: str, track: int) -> Clip | None:
        """The clip in a cell (None: an empty cell)."""
        sc, t = self.find_scene(scene), self.track(track)
        c = sc.slots.get(t.id)
        return t.find(c) if c is not None and t.has(c) else None

    def set_slot(self, scene: str, track: int, clip: int | None) -> None:
        """What a cell holds: one of the track's clips (by id; it leaves the cell it was in), or None: empty."""
        sc, t = self.find_scene(scene), self.track(track)
        if clip is not None:
            t.find(clip)
            for x in self.scenes:
                if x.slots.get(t.id) == clip:
                    x.slots[t.id] = None
        sc.slots[t.id] = clip

    def empty_scene(self, name: str) -> Scene:
        """A scene that starts nothing: it stops every track (its cells are filled one by one); not started."""
        if self.has_scene(name):
            raise ValueError(f"a scene {name!r} exists")
        sc = Scene(name, {t.id: None for t in self.tracks})
        self.scenes.append(sc)
        return sc

    def delete_scene(self, name: str) -> list[str]:
        """Take a row out, with its clips: a track's active one too (the track stops; the one next to it is its
        active one); a track's only one stays (in the first free cell of its column). -> what went."""
        sc = self.find_scene(name)
        if len(self.scenes) < 2:
            raise ValueError("it is the project's only scene")
        self.scenes.remove(sc)
        gone = []
        for t in self.tracks:
            c = sc.slots.get(t.id)
            if c is None or not t.has(c) or len(t.clips) < 2:
                continue
            gone.append(f"track {t.track}: {t.find(c).name!r}")
            i = [x.id for x in t.clips].index(c)
            t.clips = [x for x in t.clips if x.id != c]
            if t.active == c:
                t.active, t.stopped = t.clips[min(i, len(t.clips) - 1)].id, True
        if self.scene == name:
            self.scene = None
        self.normalize()
        return gone

    def move_scene(self, name: str, to: int) -> list[str]:
        """Scene `name` to place `to` (1-based: the controllers' sequence buttons); the ones between move one place.
        -> the new order."""
        sc = self.find_scene(name)
        if not 1 <= to <= len(self.scenes):
            raise ValueError(f"no place {to} (the project has {len(self.scenes)} scenes)")
        self.scenes.remove(sc)
        self.scenes.insert(to - 1, sc)
        return self.scene_names()

    def keep_only(self, names: list[str]) -> list[int]:
        """Only these rows stay (in their order), with their clips. -> the tracks (numbers) with no clip in them:
        every row stops them."""
        keep = [sc for sc in self.scenes if sc.name in names]
        if not keep:
            raise ValueError("keep at least one scene")
        self.scenes = keep
        silent = []
        for t in self.tracks:
            used = {sc.slots[t.id] for sc in keep if sc.slots.get(t.id) is not None}
            used &= {c.id for c in t.clips}
            if not used:
                silent.append(t.track)
                continue
            t.clips = [c for c in t.clips if c.id in used]
            if t.active not in used:
                t.active = t.clips[0].id
        if self.scene not in [sc.name for sc in keep]:
            self.scene = keep[0].name
        return silent

    def scene_project(self, name: str) -> "Project":
        """A copy with the scene started, and only it: what the tracks play in it (as kept before: one sequence of
        all the tracks)."""
        p = self.copy()
        p.launch(name)
        for t in p.tracks:
            t.clips = [t.clip]
        p.scenes = [s for s in p.scenes if s.name == name]
        return p

    def take_scene(self, other: "Project", name: str, notes: list[str] | None = None,
                   places: dict[tuple[int, str], int] | None = None) -> Scene:
        """Another project's active sequences as a new row of this one: its track i into this one's track i where
        it is of the same kind (else one of that kind added for its place before, or a new one at the end, with the
        other's sound and mix), as new clips. The sound and mix stay this project's: where the other's differ, notes
        says so. places: (place, kind) -> track id, kept over several calls."""
        places = {} if places is None else places
        notes = [] if notes is None else notes
        name = self.unique_scene_name(name)
        slots: dict[int, int] = {}
        for ot in other.tracks:
            kind = "drums" if ot.kind == "drums" else "melodic"
            t = None
            if (ot.track, kind) in places:
                t = self.track_by_id(places[(ot.track, kind)])
            if t is None and ot.track <= len(self.tracks):
                x = self.track(ot.track)
                if x.kind == kind and x.id not in slots:
                    t = x
            if t is None or t.id in slots:
                if len(self.tracks) >= MAX_TRACKS:
                    notes.append(f"{name!r}: track {ot.track} left out (at most {MAX_TRACKS} tracks)")
                    continue
                t = self._new_track(kind, name, ot.seq.copy())
                t.sound, t.sound_group, t.level_db, t.pan, t.muted = (ot.sound, ot.sound_group, ot.level_db,
                                                                      ot.pan, ot.muted)
                t.clip.signature = ot.clip.signature
                self.tracks.append(t)
                places[(ot.track, kind)] = t.id
                slots[t.id] = t.active
                notes.append(f"{name!r}: its track {ot.track} ({kind}) is the new track {t.track}, with its sound "
                             "and mix")
                continue
            places[(ot.track, kind)] = t.id
            same = Clip(self.new_id(), t.unique_name(name), ot.seq.copy(), ot.clip.signature, ot.clip.key)
            t.clips.append(same)
            slots[t.id] = same.id
            differ = [w for w, a, b in (("sound", t.sound, ot.sound), ("level", t.level_db, ot.level_db),
                                         ("pan", t.pan, ot.pan)) if (a or None) != (b or None)]
            if differ:
                notes.append(f"{name!r}: track {ot.track}'s {', '.join(differ)} ("
                             + ", ".join(_prop_text(w, ot) for w in differ) + ") left for the track's ("
                             + ", ".join(_prop_text(w, t) for w in differ) + ")")
        sc = Scene(name, slots)
        self.scenes.append(sc)
        self.normalize()
        return sc

    # ---- as a file
    def copy(self) -> "Project":
        p = Project.from_dict(self.to_dict())
        p.name = self.name
        return p

    def to_dict(self) -> dict:
        return {"ostinato_project": FORMAT, "created_at": self.created_at, "tempo": self.tempo,
                "tracks": [t.to_dict() for t in self.tracks], "scenes": [s.to_dict() for s in self.scenes],
                "scene": self.scene, "grooves": self.grooves, "keys": self.keys,
                "song": list(self.song),
                "next_id": self.next_id, **({"signatures_unset": True} if self.signatures_unset else {}),
                "clips_named": self.clips_named}

    @classmethod
    def from_dict(cls, d: dict, scene: str = FIRST_SCENE) -> "Project":
        """A project; or a sequence as kept before tracks had sequences of their own (from_sequence_dict, its
        sequences named `scene`)."""
        if "scenes" not in d:
            return cls.from_sequence_dict(d, scene)
        tracks = [TrackState.from_dict(x) for x in d.get("tracks") or []]
        if not 1 <= len(tracks) <= MAX_TRACKS or [t.track for t in tracks] != list(range(1, len(tracks) + 1)):
            raise ValueError(f"a project has tracks 1..n (n: 1 to {MAX_TRACKS})")
        ids = [t.id for t in tracks] + [c.id for t in tracks for c in t.clips]
        if len(set(ids)) != len(ids) or min(ids) < 1:
            raise ValueError("a project's tracks and sequences have ids of their own")
        scenes = [Scene.from_dict(x) for x in d.get("scenes") or []]
        p = cls(float(d.get("tempo") or 120.0), tracks, d.get("grooves"), scenes, d.get("scene"),
                d.get("keys"), str(d.get("created_at") or ""), list(d.get("song") or []),
                max(int(d.get("next_id") or 1), max(ids) + 1), bool(d.get("signatures_unset")),
                bool(d.get("clips_named", False)))
        if p.scene is not None and not p.has_scene(p.scene):
            p.scene = None
        notes = p.normalize()
        if notes:
            p.converted.append("the grid has a clip in a cell at most, each clip in one: " + "; ".join(notes[:12])
                               + (f" (and {len(notes) - 12} more)" if len(notes) > 12 else ""))
        moved = p.track_keys_to_clips()
        if moved:
            p.converted.append("the tracks' own keys are their clips' now: " + "; ".join(moved))
        return p

    def track_keys_to_clips(self) -> list[str]:
        """Tracks had keys of their own before (keys["tracks"]: track number -> [root, scale]); a key is the project's
        or a clip's now: such a track's clips without a key of their own get its key. -> what moved."""
        from . import keys as KY

        own = (self.keys or {}).get("tracks") if isinstance(self.keys, dict) else None
        if not own:
            return []
        out = []
        for n, k in sorted(own.items(), key=lambda x: int(x[0])):
            try:
                key = KY.parse(*k)
                t = self.track(int(n))
            except (ValueError, KeyError, TypeError, IndexError):
                continue
            if t.kind == "drums":
                continue
            got = [c for c in t.clips if c.key is None]
            for c in got:
                c.key = key
            if got:
                out.append(f"track {t.track} ({KY.text(key)}): {len(got)} clip(s)")
        self.keys = {k: v for k, v in self.keys.items() if k != "tracks"}
        return out

    @classmethod
    def from_sequence_dict(cls, d: dict, name: str = FIRST_SCENE) -> "Project":
        """A sequence as kept before tracks had sequences of their own (format 1: every track's pattern, sound and
        mix, the tempo, the time signatures, the grooves): a project of one scene, `name`, its sequences named so."""
        from .states import seq_from_dict

        raw = d.get("tracks") or []
        if not 1 <= len(raw) <= MAX_TRACKS or [int(x["track"]) for x in raw] != list(range(1, len(raw) + 1)):
            raise ValueError(f"an Ostinato sequence has tracks 1..n (n: 1 to {MAX_TRACKS})")
        sigs = d.get("signatures")
        sigs = None if sigs is None else {int(t): str(v) for t, v in sigs.items()}
        p = cls(float(d.get("tempo") or 120.0), grooves=d.get("grooves"))
        for x in raw:
            t = p._new_track(str(x.get("kind") or "melodic"), name, seq_from_dict(x["seq"]))
            t.sound, t.sound_group = x.get("sound"), x.get("sound_group")
            t.level_db = clamp_db(x["level_db"] if "level_db" in x else old_level_db(x.get("level", 112)))
            t.pan, t.muted = max(-100, min(100, int(x.get("pan") or 0))), bool(x.get("muted"))
            p.tracks.append(t)
        p.signatures = sigs
        p.scenes = [Scene(name, {t.id: t.active for t in p.tracks})]
        p.scene = name
        return p

    # ---- the file
    @classmethod
    def load(cls, name: str | None = None) -> "Project":
        """A project (None: the one in use), as last kept; one kept as before tracks had sequences of their own
        becomes one of these (ostinato.projects)."""
        from . import projects as PJ

        return PJ.load(name)

    @classmethod
    def from_virtual_device(cls) -> "Project | None":
        """What the virtual device kept in its own file before it was a player of Ostinato's sequence
        (<config>/virtual_gm/project.json): its patterns (without the grooves written into them, grooves.json's
        "rendered"), sounds, mix and tempo. None: none."""
        from .backends.virtual_gm import gm
        from .config import backend_dir, config_dir
        from .model import Groove
        from .states import seq_from_dict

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

    def save(self, force: bool = False) -> None:
        """Into its folder (the project in use, when it has no name yet). One not in its folder yet (unsaved) is
        created there only once it was changed (or force)."""
        from . import projects as PJ

        if self.unsaved:
            self.normalize()
            if not force and (self.pristine is None or self.to_dict() == self.pristine):
                return  # (as it started: nothing to keep)
            name = self.name if self.name and self.name.lower() not in {
                n.lower() for n in PJ.list_projects()} else PJ.unique_project_name("Untitled")
            try:
                PJ.create(name, self)
                PJ.set_current(name)
            except (OSError, ValueError) as e:
                log.warning("creating the project %r: %s", name, e)
                return
            self.unsaved, self.pristine = False, None
            log.info("the new project %r is kept in its folder now", name)
            return
        if self.name is None:
            self.name = PJ.current()
        self.normalize()
        try:
            PJ.write(self.name, self)
        except (OSError, ValueError) as e:
            log.warning("saving the project %r: %s", self.name, e)


def _prop_text(what: str, t: TrackState) -> str:
    if what == "sound":
        return t.sound or "the device's"
    if what == "level":
        return db_text(t.level_db)
    return "C" if t.pan == 0 else f"{'L' if t.pan < 0 else 'R'}{abs(t.pan)}"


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
