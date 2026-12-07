"""The backends the device server knows: the virtual device, and Ableton Live (through Ostinato's Remote Script); the
setting "device" says which one is used (hardware ones were found by probing the MIDI ports: see DeviceFM-1.md)."""
from __future__ import annotations

import importlib
import logging

from .base import Backend

log = logging.getLogger("ostinato.backends")

# (module, class): imported only when needed
BACKENDS: list[tuple[str, str]] = [
    ("ostinato.backends.virtual_gm.backend", "VirtualBackend"),
    ("ostinato.backends.ableton_live.backend", "LiveBackend"),
]

# the setting "device" -> the backend's name
DEVICES = {"virtual": "virtual_gm", "ableton live": "ableton_live"}


def backend_classes() -> list[type[Backend]]:
    out = []
    for mod, cls in BACKENDS:
        try:
            out.append(getattr(importlib.import_module(mod), cls))
        except Exception:
            log.exception("backend %s could not be loaded", mod)
    return out


def by_name(name: str) -> type[Backend] | None:
    return next((c for c in backend_classes() if c.name == name), None)


def virtual_class() -> type[Backend] | None:
    """The device inside this computer, used when the user asks for it."""
    return next((c for c in backend_classes() if c.virtual), None)


def names() -> list[str]:
    return [c.name for c in backend_classes()]


def configured_class() -> type[Backend] | None:
    """The device the settings choose (the setting "device"); the virtual device if that one is not there."""
    from .. import settings as S

    return by_name(DEVICES.get(S.get("device"), "")) or virtual_class()
