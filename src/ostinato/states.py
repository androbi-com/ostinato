"""Scenes as files, and files as scenes: an export of the project in use, and the sequence files of before.

A scene of the project in use is shown as such a file would be (read with its name: a SavedState of what its tracks
play in it). A file is JSON, anywhere:

    ostinato_state   3 (an export: the whole project); 2 or 1: a sequence as kept before tracks had sequences of
                     their own (all the tracks' patterns, sounds and mix; 1: a device's state, saved before that)
    name, note, saved_at
    made_with        {backend, title, firmware}: the device it was made with (information only)
    project          (3) the project (ostinato.project.Project); sequence (2): the sequence
    keys             Ostinato's keys (ostinato.keys)
    exact            optional: the device's own copy of its project (base64), byte for byte

Opening a file (Session.load_state) takes what it plays into the project in use as a new scene. It does not depend on
a device.
"""
from __future__ import annotations

import base64
import json
import re
import time
from dataclasses import asdict, dataclass
from fractions import Fraction
from pathlib import Path
from typing import Any

from .model import Event, Grid, Key, Note, Sequence

FORMAT = 3


class StateError(ValueError):
    pass


def states_dir() -> Path:
    """The folder of the project in use."""
    from . import projects as PJ

    return PJ.project_dir(PJ.current())


def is_file(name: str) -> bool:
    """A file path (with a folder, or .json), not the name of a scene."""
    name = (name or "").strip()
    return "/" in name or "\\" in name or name.lower().endswith(".json")


def path_for(name: str) -> Path:
    """A file path, as a .json file."""
    name = (name or "").strip()
    if not name:
        raise StateError("give the file a name")
    p = Path(name).expanduser()
    return p if p.suffix.lower() == ".json" else p.with_suffix(".json")


# ---------------------------------------------------------------- Sequence <-> JSON
def _frac(x: Fraction) -> str:
    return str(Fraction(x))


def seq_to_dict(seq: Sequence) -> dict:
    return {
        "kind": seq.kind, "length": _frac(seq.length),
        "grid": {"step": _frac(seq.grid.step), "steps": seq.grid.steps, "name": seq.grid.name} if seq.grid else None,
        "events": [{
            "start": _frac(e.start), "length": _frac(e.length),
            "notes": [asdict(n) for n in e.notes],
            "accent": e.accent, "slide": e.slide, "muted": e.muted, "offset": _frac(e.offset),
            "extras": e.extras,
        } for e in sorted(seq.events, key=lambda e: (e.start, -len(e.notes)))],
    }


def seq_from_dict(d: dict) -> Sequence:
    g = d.get("grid")
    return Sequence(d["kind"], Fraction(d["length"]), [
        Event(Fraction(e["start"]), Fraction(e["length"]), [Note(**n) for n in e["notes"]], e.get("accent", False),
              e.get("slide", False), e.get("muted", False), Fraction(e.get("offset", "0")), e.get("extras") or {})
        for e in d.get("events", [])], Grid(Fraction(g["step"]), g["steps"], g.get("name", "")) if g else None)


def same_notes(a: Sequence, b: Sequence) -> bool:
    """The same notes (start, length, pitches, articulation) and grid; the device's extras aside."""
    def key(s: Sequence):
        return (s.kind == "drums", s.grid.steps if s.grid else None, s.grid.step if s.grid else None,
                sorted((e.start, e.length, tuple(sorted((n.pitch, n.velocity, n.level, n.ratchet) for n in e.notes)),
                        e.accent, e.slide, e.muted, e.offset) for e in s.events))
    return key(a) == key(b)


# ---------------------------------------------------------------- the files
@dataclass
class SavedState:
    path: Path
    data: dict[str, Any]
    project: Any = None  # ostinato.project.Project: one scene, what its tracks play in it
    whole: Any = None  # an export: the whole project

    @property
    def name(self) -> str:
        return self.data.get("name") or self.path.stem

    @property
    def sequences(self) -> dict[int, Sequence]:
        return {t.track: t.seq for t in self.project.tracks}

    @property
    def keys(self) -> dict | None:
        return self.data.get("keys")

    @property
    def groove(self) -> dict | None:
        return self.project.grooves

    @property
    def signatures(self) -> dict[int, str]:
        return dict(self.project.signatures or {})

    @property
    def made_with(self) -> dict:
        return self.data.get("made_with") or self.data.get("device") or {}

    @property
    def exact(self) -> bytes | None:
        x = self.data.get("exact")
        return base64.b64decode(x["base64"]) if x and x.get("base64") else None

    def summary(self) -> str:
        d, m = self.data, self.made_with
        p = self.project
        if self.whole is None and not d.get("ostinato_state"):  # (a scene of the project in use)
            lines = [f"Scene {self.name!r}, tempo {p.tempo:g}"]
        else:
            lines = [f"{'Project' if self.whole is not None else 'Sequence'} {self.name!r}: saved "
                     f"{d.get('saved_at', '?')}, made with {m.get('title') or '?'} ({m.get('firmware') or '?'}), tempo "
                     f"{p.tempo:g}" + (" [the device's exact copy included]" if d.get("exact") else ""),
                     f"File: {self.path}"]
        if d.get("note"):
            lines.append(f"Note: {d['note']}")
        from .project import db_text

        for t in p.tracks:
            lines.append(f"  track {t.track} ({t.kind}): {t.clip.name!r}; {t.sound or 'the device sound'}; level "
                         + db_text(t.level_db) + (f", pan {'L' if t.pan < 0 else 'R'}{abs(t.pan)}" if t.pan else "")
                         + (" (muted)" if t.muted else "") + f"; {len(t.seq.sounding())} notes/hits over "
                         + f"{t.seq.grid.steps if t.seq.grid else '?'} steps"
                         + (f" of {t.seq.grid.name}" if t.seq.grid and t.seq.grid.name else ""))
        if self.groove:
            from .session import Session

            lines.append("  grooves: " + Session.groove_summary_of(self.groove, feels=True))
        return "\n".join(lines)


def build(session, name: str, note: str | None, exact: bool) -> tuple[dict, list[str]]:
    """The project in use into an export's data (exact: the device's own copy too, where it can give one).
    -> (data, warnings)."""
    b = session.backend
    warnings = []
    ex = None
    if exact and b.states and b.states.exact_supported():
        try:
            blob = b.states.capture_exact()
            ex = {"format": b.name + "-project", "length": len(blob), "base64": base64.b64encode(blob).decode()}
        except Exception as e:  # (the rest is still a complete project)
            warnings.append(f"no exact copy: {e}")
    st = b.connection.status()
    p = session.project
    data = {"ostinato_state": FORMAT, "name": name, "note": note or "",
            "saved_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "made_with": {"backend": b.name, "title": b.title, "firmware": st.get("firmware")},
            "project": {**p.to_dict(), "grooves": session._groove_data(), "keys": session.keys.to_dict()},
            "keys": session.keys.to_dict(), "exact": ex}
    return data, warnings


def write(path: Path, data: dict, overwrite: bool = True) -> None:
    if path.exists() and not overwrite:
        raise StateError(f"{path} exists (overwrite=true replaces it)")
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
    tmp.replace(path)


def read(name: str, project=None) -> SavedState:
    """A scene of the project (by name: the project in use, unless given), or a file (a path)."""
    if not is_file(name):
        if project is None:
            from . import projects as PJ

            project = PJ.load()
        if not project.has_scene(name):
            raise StateError(f"no scene {name!r} in the project")
        sc = project.find_scene(name)
        from . import projects as PJ

        return SavedState(PJ.project_dir(project.name or PJ.current()) / "project.json",
                          {"name": name, "note": sc.note, "keys": project.keys}, project.scene_project(name))
    path = path_for(name)
    if not path.exists():
        raise StateError(f"no file {path}")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise StateError(f"cannot read {path}: {e}") from e
    if not isinstance(data, dict) or data.get("ostinato_state") not in (1, 2, FORMAT):
        raise StateError(f"{path} is not an Ostinato file")
    from .project import Project

    whole = None
    try:
        if data["ostinato_state"] == FORMAT:
            whole = Project.from_dict(data["project"])
            scene = whole.scene if whole.scene else (whole.scene_names() or [None])[0]
            project = whole.scene_project(scene) if scene else whole.copy()
        elif data["ostinato_state"] == 2:
            project = Project.from_sequence_dict(data["sequence"], path.stem)
        else:
            project = _from_format1(data)
            project.rename_scene(project.scene, path.stem)
        if project.signatures_unset:  # (kept beside the sequence by the first files of format 2)
            project.signatures = {int(t): str(v) for t, v in (data.get("signatures") or {}).items()}
        if project.grooves is None:
            project.grooves = data.get("groove")
    except (KeyError, TypeError, ValueError) as e:
        raise StateError(f"{path}: it cannot be read ({e})") from e
    return SavedState(path, data, project, whole)


def _from_format1(data: dict):
    """A format 1 file (a device's state): the sequence it holds. Its sound names, its mix as the device showed it
    (-4.0dB, L20); the virtual device's own data where it was saved from that."""
    from .model import old_level_db
    from .project import DRUMS, NTRK, Project, clamp_db, empty_seq

    p = Project.legacy()
    p.signatures_unset = False
    p.tempo = float(data.get("tempo") or 120.0)
    sigs = {}
    vproj = (data.get("backend") or {}).get("project") if (data.get("device") or {}).get("backend") == "virtual_gm" else None
    for x in data.get("tracks") or []:
        n = int(x["track"])
        if not 1 <= n <= NTRK:
            continue
        t = p.track(n)
        t.kind = "drums" if x.get("kind") == "drums" or n == DRUMS and x.get("kind") is None else "melodic"
        t.seq = seq_from_dict(x["sequence"]) if x.get("sequence") else empty_seq(t.kind == "drums")
        t.seq.meter = None
        t.sound = x.get("instrument") or None
        lv = str(x.get("level") or "")
        m = re.fullmatch(r"\s*([+-]?\d+(?:\.\d+)?)\s*dB\s*", lv, re.I)
        if m:
            t.level_db = clamp_db(float(m.group(1)))
        elif lv.strip().upper() == "OFF":
            t.level_db = None
        pn = str(x.get("pan") or "C").strip().upper()
        m = re.fullmatch(r"([LR])\s*(\d+)", pn)
        t.pan = (-1 if m.group(1) == "L" else 1) * min(100, int(m.group(2))) if m else 0
        t.muted = bool(x.get("muted"))
        if vproj:  # (the virtual device's own numbers: exact)
            v = vproj["tracks"][n - 1]
            t.level_db, t.pan, t.muted = old_level_db(v["level"]), int(v["pan"]), bool(v["muted"])
        if x.get("signature"):
            sigs[n] = str(x["signature"])
    p.signatures = sigs
    return p


def list_states(project=None) -> list[dict]:
    """The scenes of the project (the one in use, unless given), in its order."""
    if project is None:
        from . import projects as PJ

        project = PJ.load()
    out = []
    for sc in project.scenes:
        tracks = []
        for t in project.tracks:
            if t.id in sc.slots and sc.slots[t.id] is None:
                tracks.append(f"{t.track}: stops")
            c = sc.slots.get(t.id)
            if c is not None and t.has(c):
                tracks.append(f"{t.track}: {t.find(c).name}")
        out.append({"name": sc.name, "saved_at": None, "note": sc.note, "device": None, "firmware": None,
                    "backend": None, "exact": False, "size": 0, "tracks": tracks})
    return out


def delete(name: str) -> Path:
    """A file (an export, a sequence of before); a scene is deleted by the session (Session.delete_sequence)."""
    if not is_file(name):
        raise StateError(f"{name!r} is not a file: a scene is deleted with the project's own operations")
    path = path_for(name)
    if not path.exists():
        raise StateError(f"no file {path}")
    path.unlink()
    return path


def key_from(d: dict | None) -> Key | None:
    return Key(**d) if d else None
