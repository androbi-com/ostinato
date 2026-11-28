"""The keys of the tracks: Ostinato's, whatever device plays them (<config>/keys.json).

One shared key, which every melodic track follows unless it has a key of its own. The algorithms keep to a track's
key, and its staff shows its key signature. A device with keys of its own (the FM-1) is kept in step by the session:
its keys come over when it is read or changed there, and a key changed here is written to it.
"""
from __future__ import annotations

import json
import logging
import threading
from collections import Counter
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
    """The shared key and the tracks' own keys (track -> (root, scale); a track not in it follows the shared key)."""

    def __init__(self, path: Path | None = None):
        self.path = path or config_dir() / "keys.json"
        self.lock = threading.RLock()
        self.shared: tuple[int, str] = DEFAULT
        self.own: dict[int, tuple[int, str]] = {}
        self._load()

    # ---- the file
    def _load(self) -> None:
        try:
            d = json.loads(self.path.read_text(encoding="utf-8"))
            self.shared = parse(*d["shared"])
            self.own = {int(t): parse(*k) for t, k in (d.get("tracks") or {}).items()}
        except FileNotFoundError:
            self.shared = _from_virtual_settings() or DEFAULT  # (the key the virtual device's settings had)
        except (OSError, ValueError, KeyError, TypeError) as e:
            log.warning("%s: %s (the default key)", self.path, e)

    def save(self) -> None:
        with self.lock:
            d = {"shared": [SC.NOTE_NAMES[self.shared[0]], self.shared[1]],
                 "tracks": {str(t): [SC.NOTE_NAMES[k[0]], k[1]] for t, k in sorted(self.own.items())}}
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(d, indent=1), encoding="utf-8")
            tmp.replace(self.path)
        except OSError as e:
            log.warning("saving %s: %s", self.path, e)

    # ---- reading
    def of(self, track: int) -> tuple[int, str]:
        with self.lock:
            return self.own.get(track, self.shared)

    def follows(self, track: int) -> bool:
        with self.lock:
            return track not in self.own

    def key(self, track: int) -> Key:
        return Key(*self.of(track))

    # ---- changing (-> whether anything changed)
    def set_shared(self, k: tuple[int, str]) -> bool:
        with self.lock:
            if k == self.shared:
                return False
            self.shared = k
        self.save()
        return True

    def set_own(self, track: int, k: tuple[int, str] | None) -> bool:
        """k: the track's own key; None: it follows the shared key."""
        with self.lock:
            old = self.own.get(track)
            if k is None:
                self.own.pop(track, None)
            else:
                self.own[track] = k
            if old == self.own.get(track):
                return False
        self.save()
        return True

    def take(self, keys: dict[int, tuple[int, str]]) -> bool:
        """A device's keys, all its melodic tracks at once: the most common one becomes the shared key (the first
        track's on a tie), the tracks that have it follow it, the others keep their own."""
        if not keys:
            return False
        count = Counter(keys.values())
        top = max(count.values())
        shared = next(k for _, k in sorted(keys.items()) if count[k] == top)
        with self.lock:
            before = (self.shared, dict(self.own))
            self.shared = shared
            for t, k in keys.items():
                if k == shared:
                    self.own.pop(t, None)
                else:
                    self.own[t] = k
            changed = before != (self.shared, self.own)
        if changed:
            self.save()
        return changed

    def take_one(self, track: int, k: tuple[int, str]) -> bool:
        """One track's key from a device: following the shared key when it is that one, else its own."""
        return self.set_own(track, None if k == self.shared else k)

    def to_dict(self) -> dict:
        with self.lock:
            return {"shared": list(self.shared), "tracks": {str(t): list(k) for t, k in self.own.items()}}

    def from_dict(self, d: dict) -> None:
        """A saved state's keys."""
        shared = parse(*d["shared"])
        own = {int(t): parse(*k) for t, k in (d.get("tracks") or {}).items()}
        with self.lock:
            self.shared, self.own = shared, own
        self.save()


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
