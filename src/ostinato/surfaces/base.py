"""A controller driver: a Setup (its settings file under `controllers/`, shown in the Settings tab) that finds its
MIDI ports, turns what the controller sends into the hub's actions, and shows the hub's view on the controller (lights,
a screen) where it can.

The hub (hub.py) knows what is there to control: the tracks' mix (pan, level, mute, solo), the active track (one at a
time: the controller's record / arm button), the active track's algorithm and its options before a run (params.py),
and the actions (Apply, Undo, Clear...). A driver only maps; a new controller is a new driver (or a mapping for the
generic one, mapped.py)."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Callable, ClassVar

from ..model import MixValue
from ..setup import Setup
from .params import Param

if TYPE_CHECKING:
    from .hub import Hub

DEFAULTS_DIR = Path(__file__).parent / "defaults"

# what a control can do (the generic mapping's names; a driver may use them too)
TRACK_ACTIONS = ("pan", "level", "mute", "solo", "active")  # + the slot: "pan 1" (the bank's first track)
SCENES = 8  # the project's first 8 scenes can be started from a controller ("scene 1".."scene 8")
ACTIONS = ("generate", "undo", "clear", "algorithm_next", "algorithm_prev", "save_default", "play",
           "active_next", "active_prev", "bank_next", "bank_prev") + tuple(f"scene {i}" for i in range(1, SCENES + 1))


def canonical(action: str) -> str:
    """An action's name of now: "sequence N" (before scenes had their name) is "scene N"."""
    kind, _, n = action.partition(" ")
    return f"scene {n}" if kind == "sequence" and n.isdigit() else action


@dataclass
class TrackView:
    track: int
    name: str  # short: the instrument or the track's name
    kind: str
    pan: MixValue | None
    level: MixValue | None
    muted: bool
    solo: bool | None  # None: the device has no solo
    active: bool


@dataclass
class View:
    """What a controller shows: the bank of tracks, the active track and its algorithm's options."""
    tracks: list[TrackView]  # all of them (a driver shows its bank)
    bank: int  # the first track of the bank (1-based)
    active: int | None
    algorithm: str | None
    params: list[Param | None] = field(default_factory=list)  # the option at each knob (16; None: none there)
    values: list = field(default_factory=list)  # (the params' values)
    playing: bool | None = None
    undo: int = 0
    message: str = ""  # the last action's result, for a screen
    scenes: list[str] = field(default_factory=list)  # the project's first 8 (what "scene N" starts)
    scene: str | None = None  # the one started last
    cued: str | None = None  # the one that starts at the switch
    steps: dict | None = None  # the step mode (Hub.steps_state; None: off)


class Controller(Setup):
    """Subclass: name (the settings file), title, the defaults file `defaults/<name>.json` with at least `enabled`,
    `input` and `output` (patterns: parts of the port names, | between alternatives)."""
    folder = "controllers"
    defaults_dir = DEFAULTS_DIR
    title: ClassVar[str] = ""
    description: ClassVar[str] = ""
    learn_table: ClassVar[str | None] = None  # the settings table (action -> "cc 1/20") that Learn fills

    @classmethod
    def check(cls, cfg: dict, notes: list[str]) -> dict:
        """Actions of before ("sequence N") under their name of now ("scene N"), as keys and as values of its
        tables (the buttons, the mapping)."""
        for k, v in list(cfg.items()):
            if isinstance(v, dict):
                cfg[k] = {canonical(a): canonical(x) if isinstance(x, str) else x for a, x in v.items()}
        return cfg

    @classmethod
    def learn_actions(cls) -> list[str]:
        """What can be learned (the table's keys)."""
        t = cls.defaults().get(cls.learn_table or "", {})
        return [k for k in t if not k.startswith("_")]

    def __init__(self, hub: "Hub", cfg: dict):
        self.hub, self.cfg = hub, cfg
        self.send: Callable[[list[int]], None] = lambda m: None
        self.port_in = self.port_out = None

    # ---- the ports
    @staticmethod
    def match(pattern: str, names: list[str]) -> str | None:
        """The first port whose name has one of the pattern's parts (| between them; case and spaces ignored)."""
        norm = lambda s: re.sub(r"\s+", "", s.lower())  # noqa: E731
        for part in (p for p in pattern.split("|") if p.strip()):
            want = norm(part)
            hit = next((n for n in names if want in norm(n)), None)
            if hit:
                return hit
        return None

    def ports(self, inputs: list[str], outputs: list[str]) -> tuple[str | None, str | None]:
        return self.match(self.cfg["input"], inputs), self.match(self.cfg["output"], outputs)

    # ---- its life (send: writes to its output port; None when it has none)
    def start(self) -> None:
        """Opened: set the controller up (e.g. its DAW mode)."""

    def stop(self) -> None:
        """Closing: give the controller back as it was."""

    def receive(self, msg: list[int]) -> None:
        """A message from the controller (a list of bytes)."""

    def show(self, view: View) -> None:
        """Show the hub's view (called after every change and now and then); send only what changed."""

    def status(self) -> str:
        return ""


def cc_text(msg: list[int]) -> str:
    """A message as the mapping writes it: "cc 1/16 = 64", "note 10/36 on"."""
    if not msg:
        return ""
    st, ch = msg[0] & 0xF0, (msg[0] & 0x0F) + 1
    if st == 0xB0 and len(msg) >= 3:
        return f"cc {ch}/{msg[1]} = {msg[2]}"
    if st in (0x90, 0x80) and len(msg) >= 3:
        return f"note {ch}/{msg[1]} {'on' if st == 0x90 and msg[2] else 'off'}"
    if msg[0] == 0xF0:
        return "sysex " + " ".join(f"{b:02X}" for b in msg[:12]) + (" ..." if len(msg) > 12 else "")
    return " ".join(f"{b:02X}" for b in msg)


def spec_of(msg: list[int]) -> tuple[str, int] | None:
    """A control change or a note as a mapping names it ("cc 1/20", "note 10/36") and its value (a note off: 0).
    None: something else."""
    if len(msg) < 3:
        return None
    st, ch = msg[0] & 0xF0, (msg[0] & 0x0F) + 1
    if st == 0xB0:
        return f"cc {ch}/{msg[1]}", msg[2]
    if st == 0x90:
        return f"note {ch}/{msg[1]}", msg[2]
    if st == 0x80:
        return f"note {ch}/{msg[1]}", 0
    return None


def parse_spec(spec: str) -> tuple[str, int, int] | None:
    """"cc 1/20" -> ("cc", 1, 20); anything else (an empty one: not bound) -> None."""
    m = re.fullmatch(r"\s*(cc|note)\s*(\d+)\s*/\s*(\d+)\s*", spec or "", re.I)
    if not m:
        return None
    kind, ch, num = m.group(1).lower(), int(m.group(2)), int(m.group(3))
    return (kind, ch, num) if 1 <= ch <= 16 and 0 <= num <= 127 else None


def spec_message(spec: str, value: int) -> list[int] | None:
    """The message that sets a bound control's light (the same CC, or the note with a velocity)."""
    p = parse_spec(spec)
    if p is None:
        return None
    kind, ch, num = p
    return [(0xB0 if kind == "cc" else 0x90) | (ch - 1), num, max(0, min(127, value))]


def relative(value: int, how: str) -> int:
    """A relative knob's turn: "64" (64 is still: 65 = +1, 63 = -1), "twos" (1..63 = +, 127..65 = -: 127 = -1),
    "sign" (1..63 = +, 65..127 = - (64 + n = -n))."""
    if how == "twos":
        return value if value < 64 else value - 128
    if how == "sign":
        return value if value < 64 else -(value - 64)
    return value - 64
