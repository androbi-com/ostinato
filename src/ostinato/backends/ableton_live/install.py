"""Ostinato's Remote Script into Live's User Library ("Remote Scripts/Ostinato"), where Live finds it.

Copied when it is not there or differs from this version's, with config.json (the port it listens on). Live reads a
Remote Script when it starts, or when the control surface is chosen again in its settings.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent / "remote_script" / "Ostinato"
NAME = "Ostinato"


def user_library(setting: str = "") -> Path:
    """Live's User Library: the setting's, else where Live puts it by default."""
    if setting.strip():
        return Path(os.path.expanduser(setting.strip()))
    home = Path.home()
    if sys.platform == "darwin":
        return home / "Music" / "Ableton" / "User Library"
    return home / "Documents" / "Ableton" / "User Library"


def target(setting: str = "") -> Path:
    return user_library(setting) / "Remote Scripts" / NAME


def install(port: int, setting: str = "") -> tuple[bool, str]:
    """-> (changed: Live must read it again, what was done)."""
    lib = user_library(setting)
    if not lib.is_dir():
        return False, (f"Live's User Library was not found at {lib}: set user_library in the settings (Ableton Live) "
                       "to where it is (Live: Settings, Library)")
    dest = target(setting)
    changed = False
    try:
        dest.mkdir(parents=True, exist_ok=True)
        for src in SCRIPT_DIR.glob("*.py"):
            out = dest / src.name
            data = src.read_bytes()
            if not out.exists() or out.read_bytes() != data:
                out.write_bytes(data)
                changed = True
        cfg = dest / "config.json"
        want = json.dumps({"port": int(port)}) + "\n"
        if not cfg.exists() or cfg.read_text(encoding="utf-8") != want:
            cfg.write_text(want, encoding="utf-8")
            changed = True
    except OSError as e:
        return False, f"Ostinato's Remote Script could not be copied to {dest}: {e}"
    if changed:
        # (start Live again: choosing the control surface again keeps the script Live has read already)
        return True, (f"Ostinato's Remote Script was installed in {dest}: start Live again (it reads the script when "
                      "it starts), with Control Surface \"Ostinato\" chosen in Live's Settings, Link, Tempo & MIDI")
    return False, f"Ostinato's Remote Script is installed in {dest}"
