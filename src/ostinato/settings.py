"""Ostinato's own settings: `settings.json` in the setup folder (ostinato.config), a form in the page's Settings tab.

Each setting may also come from an environment variable, which wins over the file (and a command-line option of
ostinato-device over both). Not here: OSTINATO_CONFIG_DIR (it says where this file is), and the ostinato-mcp shim's own OSTINATO_LOG (another program, started by Claude).
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from .config import env_flag
from .setup import Setup

# setting -> the environment variable that wins over it
ENV = {
    "device": "OSTINATO_DEVICE",
    "projects_folder": "OSTINATO_PROJECTS_DIR",
    "staff_names": "OSTINATO_STAFF_NAMES",
    "chord_symbols": "OSTINATO_CHORD_SYMBOLS",
    "http_port": "OSTINATO_HTTP_PORT",
    "log_level": "OSTINATO_LOG",
    "sequence_switch": "OSTINATO_SEQUENCE_SWITCH",
    "launch_starts_playback": "OSTINATO_LAUNCH_STARTS",
}
LOG_LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR")
SWITCH_AT = ("pattern", "bar", "beat", "now")
DEVICES = ("virtual", "ableton live")


class Settings(Setup):
    name = "settings"
    folder = ""  # (at the top of the setup folder)
    defaults_dir = Path(__file__).resolve().parent / "defaults"

    @classmethod
    def check(cls, cfg: dict, notes: list[str]) -> dict:
        d = cls.defaults()
        if not isinstance(cfg["http_port"], int) or not 1024 <= cfg["http_port"] <= 65535:
            notes.append(f"http_port: a port is 1024-65535; using {d['http_port']}")
            cfg["http_port"] = d["http_port"]
        cfg["projects_folder"] = cfg["projects_folder"].strip()
        cfg["log_level"] = cfg["log_level"].strip().upper()
        if cfg["log_level"] not in LOG_LEVELS:
            notes.append(f"log_level: one of {', '.join(LOG_LEVELS)}; using {d['log_level']}")
            cfg["log_level"] = d["log_level"]
        cfg["device"] = cfg["device"].strip().lower()
        if cfg["device"] not in DEVICES:
            notes.append(f"device: one of {', '.join(DEVICES)}; using {d['device']}")
            cfg["device"] = d["device"]
        if cfg["sequence_switch"] not in SWITCH_AT:
            notes.append(f"sequence_switch: one of {', '.join(SWITCH_AT)}; using {d['sequence_switch']}")
            cfg["sequence_switch"] = d["sequence_switch"]
        return cfg

    @classmethod
    def describe(cls) -> dict:
        d = super().describe()
        for k, var in ENV.items():
            if os.environ.get(var) is not None:
                d["notes"].append(f"{k}: {var}={os.environ[var]} is set and wins over this")
        return d


def get(key: str) -> Any:
    """A setting in force: its environment variable if set, else the user's file, else the default."""
    values = Settings.load_config().values
    value = values[key]
    var = ENV.get(key)
    if var and os.environ.get(var) is not None:
        if isinstance(value, bool):
            return env_flag(var, value)
        if isinstance(value, int):
            try:
                return int(os.environ[var])
            except ValueError:
                return value
        return os.environ[var].strip() if key != "log_level" else os.environ[var].strip().upper()
    return value
