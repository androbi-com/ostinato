"""Drum maps: which drum voice each MIDI note (key) of an instrument plays, and ready-made ones (presets). A drum
track's map (drumkit.py) turns the voices its patterns hold (General MIDI notes, gm.DRUMS) into the keys sent to the
device, whatever the device: the virtual one's sound, an external instrument, Ableton Live; and the keys an edit on the
device brings back into voices.

A map is {note: voice name}. The presets are in defaults/drummaps.json (and a drummaps.json of the user's in the setup
folder, which adds presets or replaces those of the same name; the one next to the virtual device's settings, of
before, too): name; cols (pads to a row, the first row at the bottom; 0: a piano); keys in pad order, each a note, an
optional label (the pad's name: A01, Slot 1) and an optional voice.

Shipped: General MIDI; "MPC classic (bank A)", the note map of the classic MPCs (Pad Note Map preset "Classic MPC"),
which uses General MIDI's drum notes; "MPC chromatic C1 (bank A)", the same sounds on the same pads, the pads sending
36 upwards (Pad Note Map preset "Chromatic C1"; Akai calls 36 C1); "Live Impulse (C3-C4)", Ableton Live's Impulse,
which plays its 8 sample slots on the white keys C3..C4 (Live's names; 60-72): which sound a slot holds depends on the
kit, so its keys start empty and the user says what each "Slot n" is.
"""
from __future__ import annotations

import json
import logging
from pathlib import Path

from .backends.virtual_gm import gm

log = logging.getLogger("ostinato.drums")

DEFAULT = "General MIDI"
SHIPPED = Path(__file__).resolve().parent / "defaults" / "drummaps.json"
_loaded: dict = {}  # (the presets as loaded from the files of one setup folder: load(), reload())


def user_path() -> Path:
    from .config import config_dir

    return config_dir() / "drummaps.json"


def old_user_path() -> Path:
    """Where the user's presets were when only the virtual device had drum maps (still read)."""
    from .config import backend_dir

    return backend_dir("virtual_gm") / "drummaps.json"


def _read(path: Path, problems: list[str]) -> list[dict]:
    """A file's presets as {"name", "keys": {note: voice}, "labels": {note: label}, "pads": [notes], "cols"}."""
    try:
        d = json.loads(path.read_text(encoding="utf-8"))
        items = d["presets"]
        if not isinstance(items, list):
            raise TypeError("presets: a list")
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
            cols = int(x.get("cols") or 0)
            keys, labels, pads = {}, {}, []
            for k in x["keys"]:
                n = int(k["note"])
                if not 0 <= n <= 127 or n in pads:
                    raise ValueError(f"note {n}: 0-127, once")
                pads.append(n)
                if k.get("label"):
                    labels[n] = str(k["label"])
                v = k.get("voice")
                if v:
                    if v not in gm.NOTES:
                        raise ValueError(f"no drum voice {v!r}")
                    if v in keys.values():
                        raise ValueError(f"{v} on two keys")
                    keys[n] = v
            out.append({"name": name, "keys": keys, "labels": labels, "pads": pads if cols > 0 else [],
                        "cols": max(0, cols)})
        except (KeyError, TypeError, ValueError) as e:
            problems.append(f"{path.name}, preset {i + 1}: {e!r}, left out")
    return out


def load() -> tuple[dict[str, dict], list[str]]:
    """The presets, by name (the shipped ones, then the user's), and what was wrong in the files: as loaded (the
    first time, or after reload()) from the setup folder in use."""
    from .config import config_dir

    if _loaded.get("dir") != config_dir():
        reload()
    return _loaded["presets"], _loaded["problems"]


def reload() -> None:
    """Read the preset files again (the drums settings page is opened, or Ostinato changed them)."""
    from .config import config_dir

    problems: list[str] = []
    presets: dict[str, dict] = {}
    for q in (SHIPPED, old_user_path(), user_path()):
        for x in _read(q, problems):
            name = x.pop("name")
            same = next((n for n in presets if n.lower() == name.lower()), None)  # (replaced, whatever the case)
            presets[same or name] = x
    if DEFAULT not in presets:
        presets = {DEFAULT: {"keys": dict(gm.DRUMS), "labels": {}, "pads": [], "cols": 0}, **presets}
    for msg in problems:
        log.warning("drum map presets: %s", msg)
    _loaded.clear()
    _loaded.update(dir=config_dir(), presets=presets, problems=problems)


def presets() -> dict[str, dict]:
    return load()[0]


def as_setting(keys: dict[int, str]) -> dict[str, str]:
    return {str(n): v for n, v in sorted(keys.items())}


def which(keys: dict[int, str], base: str = DEFAULT) -> str:
    """The preset a map goes with (its labels and pads): the one it is exactly, else `base` (the one it was loaded
    from), else General MIDI."""
    ps = presets()
    if base in ps and ps[base]["keys"] == keys:
        return base
    exact = next((name for name, p in ps.items() if p["keys"] == keys and p["keys"]), None)
    return exact or (base if base in ps else DEFAULT)


def edited(keys: dict[int, str], base: str) -> bool:
    """Changed since the preset was loaded."""
    ps = presets()
    return base not in ps or ps[base]["keys"] != keys


def parse_key(spec, labels: dict[int, str]) -> int:
    """A key as the user says it: a MIDI note (36), a note name (C2, F#3, Bb1; 60 = C4), or a label of the preset
    ("A01", "Slot 1"). -> the note, or ValueError."""
    import re

    if isinstance(spec, int) and not isinstance(spec, bool):
        n = spec
    else:
        text = str(spec).strip()
        by_label = {v.lower().replace(" ", ""): n for n, v in labels.items()}
        if text.lower().replace(" ", "") in by_label:
            return by_label[text.lower().replace(" ", "")]
        if text.lstrip("-").isdigit():
            n = int(text)
        elif m := re.fullmatch(r"([A-Ga-g])([#b]?)(-?\d)", text):
            pc = "C D EF G A B".index(m.group(1).upper()) + {"#": 1, "b": -1, "": 0}[m.group(2)]
            n = (int(m.group(3)) + 1) * 12 + pc
        else:
            raise ValueError(f"not a key: {spec!r} (a MIDI note, a note name such as C2, or a label such as "
                             + (", ".join(sorted(set(labels.values()))[:2]) or "A01") + ")")
    if not 0 <= n <= 127:
        raise ValueError(f"a key is a MIDI note 0-127, not {n}")
    return n


# other names for the drum voices (letters and digits only, upper case)
ALIASES = {"HIHAT": "HAT", "HH": "HAT", "CLOSEDHAT": "HAT", "CLOSEDHIHAT": "HAT", "CHH": "HAT", "OPENHIHAT": "OPEN HAT",
           "OHH": "OPEN HAT", "PEDALHIHAT": "PEDAL", "PEDALHAT": "PEDAL", "KICKDRUM": "KICK", "BASSDRUM": "KICK",
           "BD": "KICK", "SNAREDRUM": "SNARE", "SD": "SNARE", "SIDESTICK": "RIM", "RIMSHOT": "RIM", "HANDCLAP": "CLAP",
           "MUTEDCONGA": "MUTE CONGA", "OPENCONGA": "CONGA"}


def parse_voice(text: str) -> str:
    """A drum voice as the user says it ("muted conga", "hi hat") -> its name, or ValueError (with close ones)."""
    import difflib
    import re

    norm = lambda s: re.sub(r"[^A-Z0-9]", "", s.upper())
    names = {norm(v): v for v in gm.NOTES}
    key = norm(text)
    if key in names:
        return names[key]
    if key in ALIASES:
        return ALIASES[key]
    part = [v for k, v in names.items() if key and key in k]  # ("tom": one of the toms)
    if len(part) == 1:
        return part[0]
    if len(part) > 1:
        raise ValueError(f"{text!r} is one of {', '.join(part)}: which one?")
    close = difflib.get_close_matches(key, names, 3, 0.8)
    if len(close) == 1 or (close and difflib.SequenceMatcher(None, key, close[0]).ratio() >= 0.9):
        return names[close[0]]
    raise ValueError(f"no drum voice {text!r}" + (f"; did you mean {', '.join(names[c] for c in close)}?" if close
                                                    else " (ostinato_drum_map lists them)"))


def check(keys: dict, notes: list[str]) -> dict[int, str]:
    """A map as the settings have it ({"36": "KICK"}) -> {36: "KICK"}: notes 0-127, known voices, each voice on one
    key at most (the lowest); what was wrong goes to notes."""
    out: dict[int, str] = {}
    seen: set[str] = set()
    for k, v in sorted(keys.items(), key=lambda kv: int(kv[0]) if str(kv[0]).lstrip("-").isdigit() else 999):
        try:
            n = int(k)
        except (TypeError, ValueError):
            notes.append(f"drum_keys.{k}: not a note number, left out")
            continue
        if not v:
            continue
        if not 0 <= n <= 127:
            notes.append(f"drum_keys.{k}: a note is 0-127, left out")
        elif v not in gm.NOTES:
            notes.append(f"drum_keys.{k}: no drum voice {v!r}, left out")
        elif v in seen:
            notes.append(f"drum_keys.{k}: {v} is on a lower key already, left out")
        else:
            seen.add(v)
            out[n] = v
    return out


def to_player(keys: dict[int, str]) -> dict[str, int]:
    """{note: voice} -> what the player takes: {General MIDI note: note sent, -1: not sent}, only where it differs."""
    sent = {gm.NOTES[v]: n for n, v in keys.items()}
    return {str(g): sent.get(g, -1) for g in gm.DRUMS if sent.get(g, -1) != g}
