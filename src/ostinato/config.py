"""Where ostinato keeps its files: the setup folder.

    OSTINATO_CONFIG_DIR, else %APPDATA%\\ostinato (Windows) or ~/.config/ostinato

Device-level files sit at the top (device.json, device.lock, tools.json); each backend has its own folder
(<backend name>/: its settings, what was written into it); the algorithms' setups are in generators/.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path


def config_dir() -> Path:
    if os.environ.get("OSTINATO_CONFIG_DIR"):
        return Path(os.environ["OSTINATO_CONFIG_DIR"]).expanduser()
    if sys.platform == "win32" and os.environ.get("APPDATA"):
        return Path(os.environ["APPDATA"]) / "ostinato"
    return Path.home() / ".config" / "ostinato"


def backend_dir(backend: str) -> Path:
    """A backend's own setup folder."""
    return config_dir() / backend


def documents_dir() -> Path:
    """The user's Documents folder (on Windows where it really is, e.g. moved to OneDrive)."""
    if sys.platform == "win32":
        try:
            import ctypes
            from ctypes import wintypes

            class GUID(ctypes.Structure):
                _fields_ = [("d1", wintypes.DWORD), ("d2", wintypes.WORD), ("d3", wintypes.WORD),
                            ("d4", ctypes.c_ubyte * 8)]

            docs = GUID(0xFDD39AD0, 0x238F, 0x46AF, (ctypes.c_ubyte * 8)(0xAD, 0xB4, 0x6C, 0x85, 0x48, 0x03, 0x69, 0xC7))
            out = ctypes.c_wchar_p()
            if ctypes.windll.shell32.SHGetKnownFolderPath(ctypes.byref(docs), 0, None, ctypes.byref(out)) == 0:
                path = Path(out.value)
                ctypes.windll.ole32.CoTaskMemFree(out)
                return path
        except (OSError, AttributeError):
            pass
    return Path.home() / "Documents"


def env_flag(name: str, default: bool) -> bool:
    v = os.environ.get(name)
    return default if v is None else v.strip().lower() not in ("0", "false", "no", "off", "")
