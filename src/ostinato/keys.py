"""The keys of the tracks: Ostinato's, whatever device plays them (kept in the project: ostinato.project.Project.keys;
before they were the project's, in <config>/keys.json, which a project without keys of its own starts from).

One key, the project's, which every melodic track follows; a clip may have a key of its own
(ostinato.project.Clip.key), in force while its track plays it. The algorithms keep to the key in force, and the staff
shows its key signature. A device with keys of its own is kept in step by the session: its keys come over when it is
read or changed there, and a key changed here is written to it.
"""
from __future__ import annotations

import json
import logging
import threading
from pathlib import Path

from .config import config_dir
from .model import Key
from .music import scales as SC

log = logging.getLogger("ostinato.keys")

DEFAULT = (0, "major")


def parse(root, scale: str) -> tuple[int, str]:
    """("F#" | "Bb" | 6, "dorian") -> (pitch class, scale), or ValueError."""
    if isinstance(root, bool):
        raise ValueError(f"not a root note: {root!r}")
    if isinstance(root, int):
        r = root % 12
    else:
        text = str(root).strip().upper()
        flats = {"DB": "C#", "EB": "D#", "GB": "F#", "AB": "G#", "BB": "A#", "CB": "B", "FB": "E", "E#": "F",
                 "B#": "C"}
        text = flats.get(text, text)
        if text not in SC.NOTE_NAMES:
            raise ValueError(f"not a root note: {root!r} (C, C#, Db ... B)")
        r = SC.NOTE_NAMES.index(text)
    s = str(scale).strip().lower()
    if s not in SC.SCALES:
        raise ValueError(f"no scale {scale!r} (ostinato_scales with list_scales lists them)")
    return r, s


def text(k: tuple[int, str]) -> str:
    return "no key (chromatic)" if k[1] == "chromatic" else SC.key_name(Key(*k))


class KeyStore:
    """The project's key (shared by every melodic track; a clip may have one of its own: ostinato.project.Clip.key)."""

    def __init__(self, path: Path | None = None, holder=None):
        """holder: the project it is kept in (its keys; None there: the file's, as kept before); none: the file."""
        self.path = path or config_dir() / "keys.json"
        self.holder = holder
        self.lock = threading.RLock()
        self.shared: tuple[int, str] = DEFAULT
        d = getattr(holder, "keys", None)
        if d:
            try:
                self.shared = parse(*d["shared"])
                return
            except (ValueError, KeyError, TypeError) as e:
                log.warning("the project's key: %s (the default key)", e)
                return
        self._load()
        if holder is not None:
            holder.keys = self.to_dict()

    # ---- the file
    def _load(self) -> None:
        try:
            d = json.loads(self.path.read_text(encoding="utf-8"))
            self.shared = parse(*d["shared"])
        except FileNotFoundError:
            self.shared = _from_virtual_settings() or DEFAULT  # (the key the virtual device's settings had)
        except (OSError, ValueError, KeyError, TypeError) as e:
            log.warning("%s: %s (the default key)", self.path, e)

    def save(self) -> None:
        with self.lock:
            d = {"shared": [SC.NOTE_NAMES[self.shared[0]], self.shared[1]]}
        if self.holder is not None:
            self.holder.keys = d
            self.holder.save()
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(d, indent=1), encoding="utf-8")
            tmp.replace(self.path)
        except OSError as e:
            log.warning("saving %s: %s", self.path, e)

    def key(self) -> Key:
        return Key(*self.shared)

    def set_shared(self, k: tuple[int, str]) -> bool:
        """-> whether it changed."""
        with self.lock:
            if k == self.shared:
                return False
            self.shared = k
        self.save()
        return True

    def to_dict(self) -> dict:
        with self.lock:
            return {"shared": list(self.shared)}


def _from_virtual_settings() -> tuple[int, str] | None:
    """The key that older versions kept in the virtual device's settings (root, scale); they are taken out there."""
    path = config_dir() / "virtual_gm" / "device.json"
    try:
        d = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(d, dict) or "root" not in d:
        return None
    try:
        k = parse(d.get("root", "C"), d.get("scale", "major"))
    except ValueError:
        k = None
    for x in ("root", "scale", "_root", "_scale"):
        d.pop(x, None)
    try:
        path.write_text(json.dumps(d, indent=2) + "\n", encoding="utf-8")
    except OSError:
        pass
    return k
