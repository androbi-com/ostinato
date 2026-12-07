"""Novation Launch Control 3 (programmer's reference guide v1.1), in its DAW mode on the DAW port.

DAW Mixer mode: upper row of encoders = pan of the bank's 8 tracks, lower row = level, the 8 buttons = mute (or solo,
or the active track: one at a time, by the buttons' function chosen with the side buttons; Shift + a button: that track
active). DAW Control mode: the first encoder = the active track's algorithm, the others its options (upper row 1-7, lower
row 8-15), the buttons = actions (settings: control_buttons; with Shift held: shift_buttons), e.g. scenes 1-8. The screen names what the encoders do and shows each value as it
turns; an action's result comes up on it."""
from __future__ import annotations

from .base import Controller, View, canonical, parse_spec, relative, spec_of

HDR = [0xF0, 0x00, 0x20, 0x29, 0x02, 0x16]
ROW1, ROW2 = range(13, 21), range(21, 29)  # absolute encoder CCs (ch 16); also the encoder lights' indices
REL1, REL2 = range(77, 85), range(85, 93)  # relative ones
BUTTONS = range(37, 45)  # (ch 1)
MIXER, CONTROL = 1, 2  # mode values (ch 7, CC 30)
STATIONARY, OVERLAY = 0x35, 0x36

OFF, DIM, WHITE, RED, ORANGE, YELLOW, GREEN, CYAN, BLUE, MAGENTA = 0, 1, 3, 5, 9, 13, 21, 37, 45, 53
ACTION_COLOUR = {"generate": GREEN, "undo": YELLOW, "clear": RED, "algorithm_prev": CYAN, "algorithm_next": CYAN,
                 "save_default": MAGENTA, "play": GREEN, "active_prev": WHITE, "active_next": WHITE,
                 "bank_prev": BLUE, "bank_next": BLUE}


def text(s: str, n: int = 16) -> list[int]:
    return [b if 0x20 <= b <= 0x7E else 0x3F for b in (s or "").encode("ascii", "replace")[:n]]


class LaunchControl3(Controller):
    name = "launch_control_3"
    title = "Novation Launch Control 3"
    description = "DAW Mixer mode: pan, level, mute / solo / active track. DAW Control mode: the active track's options and actions."
    learn_table = "side_buttons"

    def __init__(self, hub, cfg):
        super().__init__(hub, cfg)
        self.mode = MIXER
        self.buttons = "mute"  # what the buttons do in mixer mode: mute / solo / active
        self.shift = False
        self.sent: dict = {}  # what the controller shows now (sent only when it changes)
        self.shown_message = ""
        self.turned: int | None = None  # the encoder turned last (its value is shown on the screen)

    # ------------------------------------------------------------ life
    def start(self) -> None:
        self.sent.clear()
        self.send([0x9F, 0x0C, 0x7F])  # DAW mode
        self.send([0x9F, 0x0B, 0x7F])  # feature controls (Shift reports, mode, relative rows)
        self.send([0xB6, 0x45, 0x7F])  # row 1 relative
        self.send([0xB6, 0x48, 0x7F])  # row 2 relative
        self.send([0xB6, 0x1E, self.mode])
        self.shown_message = self.hub.message

    def stop(self) -> None:
        self.send([0x9F, 0x0C, 0x00])

    def status(self) -> str:
        return ("DAW Mixer mode (buttons: " + self.buttons + ")" if self.mode == MIXER else
                "DAW Control mode" if self.mode == CONTROL else f"mode {self.mode} (not Ostinato's: a custom mode)")

    # ------------------------------------------------------------ from the controller
    def receive(self, msg: list[int]) -> None:
        sv = spec_of(msg)
        if sv is None:
            return
        spec, v = sv
        st, num = msg[0], msg[1]
        if st == 0xB6 and num == 0x1E:  # (the mode changed on the controller)
            self.mode = v
            self.sent.clear()
            return
        if st == 0xB6 and num == 0x3F:
            self.shift = v > 0
            return
        if st == 0xB6:  # (other feature reports)
            return
        if v and self.hub.learned(self, spec):
            return
        side = next((a for a, s in self.cfg.get("side_buttons", {}).items() if parse_spec(s) and s.replace(" ", "") ==
                     spec.replace(" ", "")), None)
        if side:
            if v:
                self.side(side)
                self.hub.note(self, msg, side)
            return
        if st == 0xBF and (num in REL1 or num in REL2 or num in ROW1 or num in ROW2):
            self.encoder(num, v)
            return
        if st == 0xB0 and num in BUTTONS:
            if v:
                self.button(num - BUTTONS.start)
            return
        if v:
            self.hub.note(self, msg)  # (unknown: the Settings tab lists it, to learn)

    def side(self, action: str) -> None:
        if action.startswith("buttons_"):
            want = action[len("buttons_"):]
            self.buttons = "mute" if self.buttons == want and want != "mute" else want
            self.hub.message = f"buttons: {self.buttons}"
            if self.mode != MIXER:
                self.mode = MIXER
                self.send([0xB6, 0x1E, MIXER])
                self.sent.clear()
        else:
            self.hub.act(action)

    def encoder(self, num: int, v: int) -> None:
        rel = num >= REL1.start
        i = num - (REL1.start if rel else ROW1.start)  # 0-15
        delta, pos = (relative(v, "64"), None) if rel else (0, v / 127)
        self.turned = i
        if self.mode == CONTROL:
            if i == 0:
                self.hub.turn_algorithm(delta, pos)
            else:
                self.hub.turn_param(i - 1, delta, pos)
        elif self.mode == MIXER:
            track = self.hub.slot(i % 8)
            if i < 8:
                self.hub.turn_mix(track, "pan", delta * self.cfg["pan_step"], pos)
            else:
                self.hub.turn_mix(track, "level", delta * self.cfg["level_step"], pos)

    def button(self, i: int) -> None:
        if self.mode == MIXER:
            self.hub.press_track(self.hub.slot(i), "active" if self.shift else self.buttons)
        elif self.mode == CONTROL:
            a = self.action(i)
            if a == "clear" and not self.shift:
                self.hub.message = "Shift + the button clears the track"
            elif a != "none":
                self.hub.act(a)

    def action(self, i: int) -> str:
        """Control mode: what button i (0-based) does now (with Shift held: its shift action, if it has one)."""
        if self.shift:
            a = self.cfg.get("shift_buttons", {}).get(str(i + 1), "none")
            if a != "none":
                return canonical(a)
        return canonical(self.cfg["control_buttons"].get(str(i + 1), "none"))

    # ------------------------------------------------------------ to the controller
    def put(self, key, msg: list[int]) -> None:
        if self.sent.get(key) != msg:
            self.sent[key] = msg
            self.send(msg)

    def screen(self, target: int, arrangement: int, fields: list[str], key=None) -> None:
        key = key or ("screen", target)
        want = (arrangement, tuple(fields))
        if self.sent.get(key) == want:
            return
        self.sent[key] = want
        self.send(HDR + [0x04, target, arrangement, 0xF7])
        for f, s in enumerate(fields):
            self.send(HDR + [0x06, target, f] + text(s) + [0xF7])

    def show(self, view: View) -> None:
        if self.mode not in (MIXER, CONTROL):
            return  # (a custom mode: the controller's own)
        bank = [next((t for t in view.tracks if t.track == view.bank + i), None) for i in range(8)]
        if self.mode == MIXER:
            for i, t in enumerate(bank):
                self.put(("led", ROW1[i]), [0xB0, ROW1[i], (RED if t.active else BLUE) if t else OFF])
                self.put(("led", ROW2[i]), [0xB0, ROW2[i], (RED if t.active else ORANGE) if t else OFF])
                c = OFF
                if t:
                    if self.buttons == "mute":
                        c = ORANGE if t.muted else DIM
                    elif self.buttons == "solo":
                        c = YELLOW if t.solo else DIM
                    else:
                        c = RED if t.active else DIM
                self.put(("led", BUTTONS[i]), [0xB0, BUTTONS[i], c])
            last = view.bank + 7
            self.screen(STATIONARY, 3, [f"Mix {view.bank}-{last} {self.buttons}"]
                        + [f"{t.track} {t.name}"[:9] if t else "" for t in bank])
            for i, t in enumerate(bank):
                for row, what in ((ROW1, "pan"), (ROW2, "level")):
                    mv = (t.pan if what == "pan" else t.level) if t else None
                    self.screen(row[i], 0x62, [f"Track {t.track}" if t else "", what,
                                               mv.text if mv else "-"])
        else:
            title = (f"T{view.active} {(view.algorithm or '').replace('_', ' ')}" if view.active
                     else "No track active")
            names = ["algorithm"] + [p.label for p in view.params[:7]] + [""] * 8
            self.screen(STATIONARY, 3, [title] + names[:8])
            algo = (view.algorithm or "").replace("_", " ")
            self.put(("led", ROW1[0]), [0xB0, ROW1[0], WHITE if view.active else OFF])
            self.screen(ROW1[0], 0x62, [f"Track {view.active}" if view.active else "No track active",
                                        "algorithm", algo or "-"])
            for i in range(1, 16):  # (encoder i: the option i-1)
                k = i - 1
                p = view.params[k] if k < len(view.params) else None
                cc = (ROW1 if i < 8 else ROW2)[i % 8]
                self.put(("led", cc), [0xB0, cc, (CYAN if i < 8 else GREEN) if p else OFF])
                self.screen(cc, 0x62, [title, p.label if p else "", p.text(view.values[k]) if p else ""])
            for i in range(8):
                a = self.action(i)
                c = ACTION_COLOUR.get(a, OFF)
                if a.startswith("scene "):  # (green: it plays; yellow: it starts at the switch; dim: there)
                    n = int(a.split()[1])
                    name = view.scenes[n - 1] if n <= len(view.scenes) else None
                    c = (OFF if name is None else YELLOW if name == view.cued else
                         GREEN if name == view.scene and not view.cued else DIM)
                if a == "undo" and not view.undo:
                    c = DIM
                if a in ("generate", "undo", "clear", "algorithm_prev", "algorithm_next", "save_default") \
                        and not view.active:
                    c = DIM
                self.put(("led", BUTTONS[i]), [0xB0, BUTTONS[i], c])
        if view.message and view.message != self.shown_message:
            self.shown_message = view.message
            words = view.message
            self.send(HDR + [0x04, OVERLAY, 0x01, 0xF7])
            self.send(HDR + [0x06, OVERLAY, 0] + text(words[:16]) + [0xF7])
            self.send(HDR + [0x06, OVERLAY, 1] + text(words[16:32]) + [0xF7])
            self.send(HDR + [0x04, OVERLAY, 0x7F, 0xF7])
