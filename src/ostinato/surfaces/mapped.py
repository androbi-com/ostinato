"""Any MIDI controller by a mapping (an action -> the control bound to it, "cc 1/20" or "note 10/36"), learned in the
Settings tab: the generic driver, and presets of it (the MPC One in its MIDI controller mode).

Actions: "pan N", "level N", "mute N", "solo N", "active N" (the bank's N-th track), "algorithm" (a knob: the active
track's algorithm), "param N" (the active track's N-th option), "shift" (held: Clear works), and the hub's actions (generate, undo, clear, ...). Knobs send where they are
(absolute) or a turn (relative, by one of the usual codings); buttons and pads act when pressed."""
from __future__ import annotations

import re

from .base import ACTIONS, Controller, canonical, View, parse_spec, relative, spec_message, spec_of

SLOTTED = ("pan", "level", "mute", "solo", "active", "param")


def action_names() -> list[str]:
    return ([f"{a} {i}" for a in ("pan", "level", "mute", "solo", "active") for i in range(1, 9)]
            + ["algorithm"] + [f"param {i}" for i in range(1, 17)] + list(ACTIONS) + ["shift"])


class Mapped(Controller):
    name = "midi_controller"
    title = "MIDI controller (any)"
    description = "Any controller: bind its knobs and buttons to what they should do (Learn)."
    learn_table = "mapping"

    def __init__(self, hub, cfg):
        super().__init__(hub, cfg)
        self.shift = False
        self.sent: dict = {}

    @classmethod
    def learn_actions(cls) -> list[str]:
        return action_names()

    def bound(self) -> dict[str, str]:
        """spec (normalized) -> action."""
        return {re.sub(r"\s+", "", s.lower()): canonical(a) for a, s in self.cfg.get("mapping", {}).items()
                if parse_spec(s)}

    def start(self) -> None:
        self.sent.clear()

    def receive(self, msg: list[int]) -> None:
        sv = spec_of(msg)
        if sv is None:
            return
        spec, v = sv
        if v and self.hub.learned(self, spec):
            return
        action = self.bound().get(re.sub(r"\s+", "", spec))
        if action is None:
            if v:
                self.hub.note(self, msg)
            return
        if action == "shift":
            self.shift = v > 0
            return
        kind, _, n = action.partition(" ")
        knob = kind in ("pan", "level", "param", "algorithm") and spec.startswith("cc")
        if knob:
            how = self.cfg["knobs"]
            delta, pos = (0, v / 127) if how == "absolute" else (relative(v, how), None)
            if kind == "algorithm":
                self.hub.turn_algorithm(delta, pos)
                return
            i = int(n) - 1
            if kind == "param":
                self.hub.turn_param(i, delta, pos)
            else:
                step = self.cfg["pan_step" if kind == "pan" else "level_step"]
                self.hub.turn_mix(self.hub.slot(i), kind, delta * step, pos)
            return
        if not v:
            return  # (a button let go)
        self.hub.note(self, msg, action)
        if kind in SLOTTED and n.isdigit():
            self.hub.press_track(self.hub.slot(int(n) - 1), kind)
        elif action == "clear" and not self.shift and self.cfg["mapping"].get("shift"):
            self.hub.message = "Shift + Clear clears the track"
        elif action in ACTIONS:
            self.hub.act(action)

    def show(self, view: View) -> None:
        if not self.cfg.get("feedback"):
            return
        bank = {t.track: t for t in view.tracks}
        for action, spec in self.cfg.get("mapping", {}).items():
            action = canonical(action)
            kind, _, n = action.partition(" ")
            on = None
            if kind in ("mute", "solo", "active") and n.isdigit():
                t = bank.get(view.bank + int(n) - 1)
                on = bool(t and (t.muted if kind == "mute" else t.solo if kind == "solo" else t.active))
            elif action == "play":
                on = bool(view.playing)
            elif kind == "scene" and n.isdigit():
                k = int(n)
                name = view.scenes[k - 1] if k <= len(view.scenes) else None
                on = bool(name) and name in (view.cued, view.scene)
            if on is None:
                continue
            m = spec_message(spec, 127 if on else 0)
            if m and self.sent.get(action) != m:
                self.sent[action] = m
                self.send(m)


class MpcOne(Mapped):
    name = "mpc_one"
    title = "Akai MPC One / One+ (controller mode)"
    description = "The MPC in its MIDI controller mode: pads, Q-Links and buttons, bound by Learn."
