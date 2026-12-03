"""Saved sequences: Ostinato's sequence in a file on this computer, and back into Ostinato.

A file is JSON, in the current project's folder (ostinato.projects: <config>/projects/<project>/sequences/<name>.json),
or any path:

    ostinato_state   2 (this format; 1: older files, read as well)
    name, note, saved_at
    made_with        {backend, title, firmware}: the device it was made with (information only)
    sequence         Ostinato's sequence (ostinato.project.Project): per track its pattern, sound by name, level, pan
                     and mute; the tempo; the time signatures; the grooves (both modes, the pool, the tracks' push /
                     lay back)
    keys             Ostinato's keys (ostinato.keys)
    exact            optional: the device's own copy of its project (base64), byte for byte

A sequence does not depend on a device: loading one makes it Ostinato's sequence (the session then plays it on the
device as far as it fits). Format 1 files (the device's state, saved before) are read as the sequence they hold.
"""
from __future__ import annotations

import base64
import json
import re
import time
from dataclasses import asdict, dataclass, field
from fractions import Fraction
from pathlib import Path
from typing import Any

from .model import Event, Grid, Key, Note, Sequence
from .music import meter as MT

FORMAT = 2


class StateError(ValueError):
    pass


def states_dir() -> Path:
    """The current project's sequences."""
    from . import projects as PJ

    return PJ.sequences_dir()


def path_for(name: str) -> Path:
    """A name ("before gig") -> <config>/states/before gig.json; a path (with a folder or .json) as it is."""
    name = (name or "").strip()
    if not name:
        raise StateError("give the sequence a name")
    if "/" in name or "\\" in name or name.lower().endswith(".json"):
        p = Path(name).expanduser()
        return p if p.suffix.lower() == ".json" else p.with_suffix(".json")
    if not re.fullmatch(r"[\w .,+()\-]{1,80}", name):
        raise StateError(f"not a usable name: {name!r} (letters, digits, spaces, . , - _ + ( ))")
    return states_dir() / f"{name}.json"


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
    project: Any = None  # ostinato.project.Project: the sequence (its time signatures and grooves too)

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
        lines = [f"Sequence {self.name!r}: saved {d.get('saved_at', '?')}, made with {m.get('title') or '?'} "
                 f"({m.get('firmware') or '?'}), tempo {p.tempo:g}" + (" [the device's exact copy included]" if d.get("exact") else ""),
                 f"File: {self.path}"]
        if d.get("note"):
            lines.append(f"Note: {d['note']}")
        from .project import db_text

        for t in p.tracks:
            lines.append(f"  track {t.track} ({t.kind}): {t.sound or 'the device sound'}; level "
                         + db_text(t.level_db) + (f", pan {'L' if t.pan < 0 else 'R'}{abs(t.pan)}" if t.pan else "")
                         + (" (muted)" if t.muted else "") + f"; {len(t.seq.sounding())} notes/hits over "
                         + f"{t.seq.grid.steps if t.seq.grid else '?'} steps"
                         + (f" of {t.seq.grid.name}" if t.seq.grid and t.seq.grid.name else ""))
        if self.groove:
            from .session import Session

            lines.append("  grooves: " + Session.groove_summary_of(self.groove, feels=True))
        return "\n".join(lines)


def build(session, name: str, note: str | None, exact: bool) -> tuple[dict, list[str]]:
    """Ostinato's sequence into a file's data (exact: the device's own copy too, where it can give one).
    -> (data, warnings)."""
    b = session.backend
    warnings = []
    ex = None
    if exact and b.states and b.states.exact_supported():
        try:
            blob = b.states.capture_exact()
            ex = {"format": b.name + "-project", "length": len(blob), "base64": base64.b64encode(blob).decode()}
        except Exception as e:  # (the rest is still a complete sequence)
            warnings.append(f"no exact copy: {e}")
    st = b.connection.status()
    data = {"ostinato_state": FORMAT, "name": name, "note": note or "",
            "saved_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "made_with": {"backend": b.name, "title": b.title, "firmware": st.get("firmware")},
            "sequence": {**session.project.to_dict(), "grooves": session._groove_data()},  # (not "straight for now")
            "keys": session.keys.to_dict(), "exact": ex}
    return data, warnings


def empty_data(name: str, tempo: float = 120.0, sounds: dict[int, tuple[str | None, str]] | None = None) -> dict:
    """A sequence with as little in it as can be: empty patterns, the default mix, no key (chromatic), no grooves;
    sounds: track -> (group, name) to set (a piano, the standard kit), the others as the device has them."""
    from .project import Project

    p = Project.default()
    p.tempo = float(tempo)
    for t, (group, sound) in (sounds or {}).items():
        p.track(t).sound, p.track(t).sound_group = sound, group
    return {"ostinato_state": FORMAT, "name": name, "note": "", "saved_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "made_with": {}, "sequence": p.to_dict(), "keys": {"shared": [0, "chromatic"], "tracks": {}},
            "exact": None}


def write(path: Path, data: dict, overwrite: bool = True) -> None:
    if path.exists() and not overwrite:
        raise StateError(f"{path} exists (overwrite=true replaces it)")
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
    tmp.replace(path)


def read(name: str) -> SavedState:
    path = path_for(name)
    if not path.exists():
        raise StateError(f"no saved sequence {name!r} ({path})")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise StateError(f"cannot read {path}: {e}") from e
    if not isinstance(data, dict) or data.get("ostinato_state") not in (1, FORMAT):
        raise StateError(f"{path} is not an Ostinato sequence file")
    from .project import Project

    try:
        if data["ostinato_state"] == FORMAT:
            project = Project.from_dict(data["sequence"])
        else:
            project, sigs = _from_format1(data)
            project.signatures = sigs
        if project.signatures is None:  # (kept beside the sequence by the first files of this format)
            project.signatures = {int(t): str(v) for t, v in (data.get("signatures") or {}).items()}
        if project.grooves is None:
            project.grooves = data.get("groove")
    except (KeyError, TypeError, ValueError) as e:
        raise StateError(f"{path}: the sequence cannot be read ({e})") from e
    return SavedState(path, data, project)


def _from_format1(data: dict):
    """A format 1 file (a device's state): the sequence it holds. Its sound names, its mix as the device showed it
    (-4.0dB, L20); the virtual device's own data where it was saved from that."""
    from .model import old_level_db
    from .project import DRUMS, NTRK, Project, clamp_db, empty_seq

    p = Project.default()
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
    return p, sigs


def list_states() -> list[dict]:
    """The current project's sequences, in its order (format 1 files too)."""
    from . import projects as PJ

    out = []
    d = states_dir()
    for p in [d / f"{n}.json" for n in PJ.sequences()]:
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(data, dict) or data.get("ostinato_state") not in (1, FORMAT):
            continue
        made = data.get("made_with") or data.get("device") or {}
        if data["ostinato_state"] == FORMAT:
            tracks = [f"{t['track']}: {t.get('sound') or t.get('kind')}" for t in (data.get("sequence") or {}).get("tracks", [])]
        else:
            tracks = [f"{t['track']}: {t.get('instrument') or t['kind']}" for t in data.get("tracks", [])]
        out.append({"name": p.stem, "saved_at": data.get("saved_at"), "note": data.get("note") or "",
                    "device": made.get("title"), "firmware": made.get("firmware"), "backend": made.get("backend"),
                    "exact": bool(data.get("exact")), "size": p.stat().st_size, "tracks": tracks})
    return out


def delete(name: str) -> Path:
    """A sequence of the current project (not its current one), or a file."""
    from . import projects as PJ

    path = path_for(name)
    if not path.exists():
        raise StateError(f"no saved sequence {name!r}")
    inside = path.parent == states_dir()
    if inside and path.stem == PJ.current_sequence():
        raise StateError(f"{path.stem!r} is the current sequence: open another one first")
    path.unlink()
    if inside:
        PJ.forget_sequence(path.stem)
    return path


def key_from(d: dict | None) -> Key | None:
    return Key(**d) if d else None
