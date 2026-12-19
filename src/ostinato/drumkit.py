"""Drum tracks' layouts and maps, whatever the device.

Inside Ostinato a drum hit holds a voice, named by its General MIDI note (36 the kick, 42 the closed hat: gm.DRUMS).
Two choices of a drum track sit on that:
- its layout: which voices it shows and in which order (its rows in the page, the first at the bottom; the sequencer's
  sound knob goes up them), each with a short name (BD, SD, CH) for a controller's screen;
- its map (drummaps.py): which key, a MIDI note of the instrument, each voice is sent as. The session turns the voices
  into keys on the way to the device (the virtual one's sound or an external instrument, Ableton Live), and the keys an
  edit on the device brings back into voices. A voice on no key of the map is sent on its own note when no other voice
  is there (and so comes back as itself), else not at all.
A track that chose none has the drums settings' (DrumSetup: Settings, Drums).
"""
from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from pathlib import Path

from . import drummaps as DM
from .backends.virtual_gm import gm
from .model import Sequence
from .setup import Setup

log = logging.getLogger("ostinato.drums")

SHIPPED = Path(__file__).resolve().parent / "defaults" / "drumlayouts.json"
ALL = "General MIDI (all)"  # the layout of every voice (made here, not in a file)
MINE = "My map"  # the map of the drums settings' own keys
# The drum configuration in use: the layouts, the maps (each with its tables) and the drums settings, as loaded from
# the files of one setup folder (reload(): at the first use, when Ostinato changes them, when the settings page is
# opened). A write to a drum track looks them up here: no file is read on the way.
_state: dict = {}


def short_name(voice: str) -> str:
    """A voice's name for a controller's screen (up to 6 letters): "OPEN HAT" -> "OHAT", "LOW FLOOR TOM" -> "LFTOM"."""
    words = voice.split()
    if len(words) == 1:
        return words[0][:6]
    return ("".join(w[0] for w in words[:-1]) + words[-1][:3])[:6]


# ---------------------------------------------------------------------------- layouts
def user_layouts_path() -> Path:
    from .config import config_dir

    return config_dir() / "drumlayouts.json"


def _read_layouts(path: Path, problems: list[str]) -> list[tuple[str, list[tuple[str, int]]]]:
    try:
        items = json.loads(path.read_text(encoding="utf-8"))["layouts"]
        if not isinstance(items, list):
            raise TypeError("layouts: a list")
    except FileNotFoundError:
        return []
    except (OSError, ValueError, KeyError, TypeError) as e:
        problems.append(f"{path.name}: {e}")
        return []
    out = []
    for i, x in enumerate(items):
        try:
            name = str(x["name"]).strip()
            if not name:
                raise ValueError("no name")
            rows, seen = [], set()
            for r in x["rows"]:
                v = DM.parse_voice(str(r["voice"]))
                if gm.NOTES[v] in seen:
                    raise ValueError(f"{v} twice")
                seen.add(gm.NOTES[v])
                rows.append((str(r.get("short") or short_name(v))[:6], gm.NOTES[v]))
            if not rows:
                raise ValueError("no rows")
            out.append((name, rows))
        except (KeyError, TypeError, ValueError) as e:
            problems.append(f"{path.name}, layout {i + 1}: {e}, left out")
    return out


def _read_all_layouts() -> tuple[dict[str, list[tuple[str, int]]], list[str]]:
    """The layouts by name ({name: [(short name, voice)], the first row at the bottom}): the shipped ones, the user's
    (a name of the shipped: replaced), General MIDI's; and what was wrong in the files."""
    problems: list[str] = []
    out: dict[str, list[tuple[str, int]]] = {}
    for q in (SHIPPED, user_layouts_path()):
        for name, rows in _read_layouts(q, problems):
            same = next((n for n in out if n.lower() == name.lower()), None)
            out[same or name] = rows
    out[ALL] = [(short_name(v), p) for p, v in sorted(gm.DRUMS.items())]
    for msg in problems:
        log.warning("drum layouts: %s", msg)
    return out, problems


def load_layouts() -> tuple[dict[str, list[tuple[str, int]]], list[str]]:
    st = _get()
    return st["layouts"], st["layout_problems"]


def layouts() -> dict[str, list[tuple[str, int]]]:
    return _get()["layouts"]


# ---------------------------------------------------------------------------- loading
@dataclass(frozen=True)
class Map:
    """A drum map as a write uses it: voice -> key, key -> voice (a voice on no key: on its own note, if no other
    voice is there), the keys' pad names; identity: every voice on its own note (nothing to turn)."""
    keys: dict  # {note: voice name}, as the map gives them
    labels: dict  # {note: pad name}
    to_key: dict
    to_voice: dict
    identity: bool


def _resolve(keys: dict[int, str], labels: dict[int, str]) -> Map:
    out = {gm.NOTES[v]: n for n, v in keys.items()}
    for p in range(128):
        if p not in out and p not in keys:
            out[p] = p
    back = {k: p for p, k in out.items()}
    return Map(dict(keys), dict(labels), out, back, all(k == p for p, k in out.items()))


def _get() -> dict:
    from .config import config_dir

    if _state.get("dir") != config_dir():
        reload()
    return _state


def reload() -> None:
    """Load the drum configuration from its files: the map presets, the layouts, the drums settings (My map)."""
    from .config import config_dir

    DM.reload()
    lay, problems = _read_all_layouts()
    maps = {name: _resolve(p["keys"], p["labels"]) for name, p in DM.presets().items()}
    _state.clear()
    # (first what the settings are checked against: the layouts and the maps' names)
    _state.update(dir=config_dir(), layouts=lay, layout_problems=problems, maps={**maps, MINE: maps[DM.DEFAULT]})
    c = DrumSetup.load_config().values
    labels = DM.presets().get(c["drum_preset"], {}).get("labels", {})
    _state["maps"][MINE] = _resolve({int(n): v for n, v in c["drum_keys"].items()}, labels)
    _state["settings"] = c


# ---------------------------------------------------------------------------- the settings
class DrumSetup(Setup):
    name = "drums"
    folder = ""
    defaults_dir = Path(__file__).resolve().parent / "defaults"

    @classmethod
    def check(cls, cfg: dict, notes: list[str]) -> dict:
        keys = DM.check(cfg["drum_keys"], notes)
        cfg["drum_keys"] = DM.as_setting(keys)
        cfg["drum_preset"] = DM.which(keys, cfg["drum_preset"])
        if cfg["layout"] not in layouts():
            notes.append(f"layout: no layout {cfg['layout']!r}; using {next(iter(layouts()))}")
            cfg["layout"] = next(iter(layouts()))
        if cfg["map"] not in map_names():
            notes.append(f"map: no map {cfg['map']!r}; using {DM.DEFAULT}")
            cfg["map"] = DM.DEFAULT
        return cfg

    @classmethod
    def load_config(cls, override: dict | None = None):
        cls._migrate()
        return super().load_config(override)

    @classmethod
    def save(cls, values: dict):
        conf = super().save(values)
        reload()  # (in use from now on)
        return conf

    @classmethod
    def reset(cls):
        conf = super().reset()
        reload()
        return conf

    @classmethod
    def _migrate(cls) -> None:
        cls.migrate_from_device()

    @classmethod
    def migrate_from_device(cls) -> None:
        """The drum keys the virtual device's settings had (before there were drum maps for every device) become
        My map; with its external sound on, the drum tracks' map. Once: while the drums settings have no file."""
        from .config import backend_dir

        path = cls.user_path()
        if path.exists():
            return
        old = backend_dir("virtual_gm") / "device.json"
        try:
            d = json.loads(old.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if not isinstance(d, dict) or not isinstance(d.get("drum_keys"), dict):
            return
        notes: list[str] = []
        keys = DM.check(d["drum_keys"], notes)
        base = d.get("drum_preset") if isinstance(d.get("drum_preset"), str) else DM.DEFAULT
        out = {"drum_keys": DM.as_setting(keys), "drum_preset": base}
        if d.get("sound") == "external" and keys != DM.presets().get(DM.DEFAULT, {}).get("keys"):
            out["map"] = MINE
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(out, indent=2) + "\n", encoding="utf-8")
            log.info("the virtual device's drum keys are now My map (%s)", path)
        except OSError as e:
            log.warning("%s: %s", path, e)

    @classmethod
    def describe(cls) -> dict:
        """(The settings page opened: the files read again, a change made by hand to them is in use from now on.)"""
        reload()
        d = super().describe()
        ui = d["schema"]["_ui"]
        ui["choices"]["layout"] = list(layouts())
        ui["choices"]["map"] = map_names()
        ui["presets"] = {"drum_keys": {name: {"keys": DM.as_setting(p["keys"]),
                                              "labels": {str(n): x for n, x in p["labels"].items()},
                                              "pads": list(p["pads"]), "cols": p["cols"]}
                                       for name, p in DM.presets().items()}}
        ui["voices"] = {"drum_keys": [v for _, v in sorted(gm.DRUMS.items())]}
        d["notes"] = d["notes"] + [f"drum map presets: {p}" for p in DM.load()[1]] \
            + [f"drum layouts: {p}" for p in load_layouts()[1]]
        return d


def settings() -> dict:
    """The drums settings in use (the layout and map of a track that chose none; My map's keys)."""
    st = _get()
    if "settings" not in st:  # (asked while they are being loaded: their defaults)
        return DrumSetup.defaults()
    return st["settings"]


# ---------------------------------------------------------------------------- maps
def map_names() -> list[str]:
    return list(_get()["maps"])


def get_map(name: str) -> Map:
    """A map by name (an unknown name: General MIDI's)."""
    maps = _get()["maps"]
    return maps.get(name) or maps[DM.DEFAULT]


def map_of(name: str) -> dict:
    """A map by name: {"keys": {note: voice}, "labels": {note: pad name}}; an unknown name: General MIDI's."""
    m = get_map(name)
    return {"keys": m.keys, "labels": m.labels}


def _tables(name: str) -> tuple[dict[int, int], dict[int, int]]:
    m = get_map(name)
    return m.to_key, m.to_voice


def is_identity(name: str) -> bool:
    return get_map(name).identity


def to_device(seq: Sequence, name: str) -> Sequence:
    """A drum pattern's voices as the map's keys (a voice it cannot send: left out)."""
    m = get_map(name)
    if m.identity:
        return seq
    out = m.to_key
    s = seq.copy()
    events = []
    for e in s.events:
        e.notes = [n for n in e.notes if n.pitch in out]
        for n in e.notes:
            n.pitch = out[n.pitch]
        if e.notes:
            events.append(e)
    s.events = events
    return s


def from_device(seq: Sequence, name: str) -> Sequence:
    """The device's keys back as voices."""
    m = get_map(name)
    if m.identity:
        return seq
    back = m.to_voice
    s = seq.copy()
    for e in s.events:
        for n in e.notes:
            n.pitch = back.get(n.pitch, n.pitch)
    return s


# ---------------------------------------------------------------------------- a track's rows
def rows(layout: str, map_name: str, used: list[int]) -> list[dict]:
    """A drum track's sounds in order (the first at the bottom): the layout's, then the pattern's others.
    [{"pitch" (the voice), "short", "name" (General MIDI's), "key" (the note sent; None: not sent), "label" (the
    key's pad name, if the map has one), "in_layout"}]."""
    lay = layouts().get(layout) or layouts()[ALL]
    m = get_map(map_name)
    out_t = m.to_key
    have = [p for _, p in lay]
    more = [(short_name(gm.DRUMS.get(p, str(p))), p) for p in sorted(set(used) - set(have))]
    return [{"pitch": p, "short": sh, "name": gm.DRUMS.get(p, str(p)), "key": out_t.get(p),
             "label": m.labels.get(out_t.get(p)), "in_layout": i < len(lay)}
            for i, (sh, p) in enumerate(lay + more)]


def edit_my_map(preset: str | None = None, assign: dict | None = None) -> str:
    """Read or change My map (the drums settings' keys): load a preset, then give keys their voices.
    -> the map in words (and what could not be done)."""
    from .music.scales import note_name

    c = settings()
    base = c["drum_preset"]
    keys = {int(n): v for n, v in c["drum_keys"].items()}
    notes: list[str] = []
    ps = DM.presets()
    if preset:
        want = preset.strip().lower()
        name = next((p for p in ps if p.lower() == want), None) or \
            next((p for p in ps if want in p.lower()), None)
        if name is None:
            raise ValueError(f"no preset {preset!r} (presets: {', '.join(ps)})")
        base, keys = name, dict(ps[name]["keys"])
    labels = ps.get(base, {}).get("labels", {})
    for spec, voice in (assign or {}).items():
        try:
            n = DM.parse_key(spec, labels)
            v = DM.parse_voice(voice) if voice and str(voice).strip() not in ("-", "—", "none", "off") else None
        except ValueError as e:
            notes.append(str(e))
            continue
        keys = {k: x for k, x in keys.items() if k != n and x != v}  # (a voice on one key at most)
        if v:
            keys[n] = v
    if preset or assign:
        conf = DrumSetup.save({**c, "drum_keys": DM.as_setting(keys), "drum_preset": base})
        notes += conf.notes
        c = conf.values
        base, keys = c["drum_preset"], {int(n): v for n, v in c["drum_keys"].items()}
    p = ps.get(base, {})
    shown = sorted(set(keys) | set(p.get("labels", {})))
    lines = [f"My map, from preset {base!r}" + (", changed" if DM.edited(keys, base) else "")
             + f": {len(keys)} of {len(gm.DRUMS)} drum voices on keys (a voice on no key is sent on its General MIDI "
             "note, if no other voice is there)."]
    for n in shown:
        lab = p.get("labels", {}).get(n)
        lines.append(f"  {note_name(n)} ({n})" + (f" {lab}" if lab else "") + f": {keys.get(n, '-')}")
    if c["map"] != MINE:
        lines.append(f"(The drum tracks use My map only where it is chosen: the default map is {c['map']}.)")
    return "\n".join(lines + [f"Note: {x}" for x in notes])
