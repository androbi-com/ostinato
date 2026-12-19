"""Novation Launch Control 3 (programmer's reference guide v1.1), in its DAW mode on the DAW port.

DAW Mixer mode: upper row of encoders = level of the bank's 8 tracks, lower row = pan, the 8 buttons = mute (or solo,
or the active track: one at a time, by the buttons' function: Function cycles it; Shift + a button: that track
active); Track < > the active track, Page up/down the bank. DAW Control mode: Page up/down = the active track's algorithm, the 16 encoders its options (upper row 1-8, lower
row 9-16), the buttons = actions (settings: control_buttons; with Shift held: shift_buttons), e.g. scenes 1-8. The screen names what the encoders do and shows each value as it
turns; an action's result comes up on it.

The sequencer (the button action "sequencer"; in Control mode): the active track's clip as an analog sequencer
(steps.py), 8 steps at a time (Page up/down: the 8 before, after): a button per step (a note <-> a pause; Shift + it:
a continuation of the step before), the upper encoders the notes' pitches, the lower their levels. On a drum track, a
sound at a time: the first upper encoder chooses it (kick, snare, toms... a TR-909's), the second turns all its hits
louder or quieter together, the others do nothing. Another
mode on the controller (or the action again) leaves it."""
from __future__ import annotations

from .base import Controller, View, canonical, parse_spec, relative, spec_of

HDR = [0xF0, 0x00, 0x20, 0x29, 0x02, 0x16]
ROW1, ROW2 = range(13, 21), range(21, 29)  # absolute encoder CCs (ch 16); also the encoder lights' indices
REL1, REL2 = range(77, 85), range(85, 93)  # relative ones
LEVEL_ROW, PAN_ROW = ROW1, ROW2  # mixer mode: the first row of CCs sets the levels, the second pans
BUTTONS = range(37, 45)  # (ch 1)
MIXER, CONTROL = 1, 2  # mode values (ch 7, CC 30)
CONTROL_SIDE = {"bank_prev": "algorithm_prev", "bank_next": "algorithm_next"}  # (Page up/down in Control mode)
STATIONARY, OVERLAY = 0x35, 0x36

OFF, DIM, WHITE, RED, ORANGE, YELLOW, GREEN, CYAN, BLUE, MAGENTA = 0, 1, 3, 5, 9, 13, 21, 37, 45, 53
ACTION_COLOUR = {"generate": GREEN, "undo": YELLOW, "clear": RED, "algorithm_prev": CYAN, "algorithm_next": CYAN,
                 "save_default": MAGENTA, "play": GREEN, "active_prev": WHITE, "active_next": WHITE,
                 "bank_prev": BLUE, "bank_next": BLUE}


def level_colour(velocity: int) -> int:
    """A note's light in the sequencer by its level, quiet to loud (the palette's colour; +2 is its dim one)."""
    return BLUE if velocity <= 40 else CYAN if velocity <= 70 else GREEN if velocity <= 100 else \
        YELLOW if velocity <= 115 else ORANGE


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
        self.knob: dict[int, int] = {}  # absolute encoder CC -> the value the controller has for it (sent or received)
        self._step_leds: list[int] = []  # the sequencer: each button's light but for the step sounding now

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
            if v != CONTROL and self.hub.steps_on:  # (another mode chosen: the sequencer is left)
                self.hub.steps_set(on=False)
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

    @property
    def stepping(self) -> bool:
        """In the sequencer: the buttons and knobs are the active track's steps (the controller in its Control mode)."""
        return self.hub.steps_on and self.mode == CONTROL

    def sequencer(self, on: bool) -> None:
        self.hub.steps_set(on=on)
        if on and self.mode != CONTROL:
            self.mode = CONTROL
            self.send([0xB6, 0x1E, CONTROL])
            self.sent.clear()

    def side(self, action: str) -> None:
        if action == "sequencer":
            self.sequencer(not self.stepping)
            return
        if self.stepping and action in ("bank_prev", "bank_next"):  # (Page up/down: the 8 steps before, after)
            self.hub.steps_set(page_delta=1 if action == "bank_next" else -1)
            return
        if action.startswith("buttons_"):
            if self.hub.steps_on:
                self.hub.steps_set(on=False)
            want = action[len("buttons_"):]
            if want == "cycle":  # (Function, as in Live: mute -> solo -> active track -> mute)
                order = ["mute", "solo", "active"]
                self.buttons = order[(order.index(self.buttons) + 1) % 3] if self.buttons in order else "mute"
            else:
                self.buttons = "mute" if self.buttons == want and want != "mute" else want
            self.hub.message = f"buttons: {self.buttons}"
            if self.mode != MIXER:
                self.mode = MIXER
                self.send([0xB6, 0x1E, MIXER])
                self.sent.clear()
        else:
            if self.mode == CONTROL:  # (Page up/down there: the active track's algorithm)
                action = CONTROL_SIDE.get(action, action)
            self.hub.act(action)

    def encoder(self, num: int, v: int) -> None:
        rel = num >= REL1.start
        i = num - (REL1.start if rel else ROW1.start)  # 0-15
        pos = None
        if rel:
            delta = relative(v, "64")
        else:  # (the controller sends absolute values, its own: a step from the last one, never a jump to it)
            last = self.knob.get(num)
            self.knob[num] = v
            delta = 0 if last is None else v - last
            if delta == 0:
                return
        self.turned = i
        if self.stepping:  # (upper row: the steps' pitches, lower row: their levels)
            self.hub.steps_turn_later(i % 8, "pitch" if i < 8 else "velocity", delta)  # (ticks gathered)
        elif self.mode == CONTROL:
            self.hub.turn_param(i, delta, pos)  # (upper row: options 1-8, lower row: 9-16)
        elif self.mode == MIXER:
            track = self.hub.slot(i % 8)
            what = "level" if (ROW1 if i < 8 else ROW2) is LEVEL_ROW else "pan"
            self.hub.turn_mix(track, what, delta * self.cfg[f"{what}_step"], pos)

    def button(self, i: int) -> None:
        if self.stepping:  # (a note <-> a pause; with Shift: a continuation)
            self.hub.steps_press(i, self.shift)
        elif self.mode == MIXER:
            self.hub.press_track(self.hub.slot(i), "active" if self.shift else self.buttons)
        elif self.mode == CONTROL:
            a = self.action(i)
            if a == "sequencer":
                self.sequencer(True)
            elif a == "clear" and not self.shift:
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
    def put(self, key, msg: list[int]) -> bool:
        if self.sent.get(key) != msg:
            self.sent[key] = msg
            self.send(msg)
            return True
        return False

    def screen(self, target: int, arrangement: int, fields: list[str], key=None) -> None:
        key = key or ("screen", target)
        want = (arrangement, tuple(fields))
        if self.sent.get(key) == want:
            return
        self.sent[key] = want
        self.send(HDR + [0x04, target, arrangement, 0xF7])
        for f, s in enumerate(fields):
            self.send(HDR + [0x06, target, f] + text(s) + [0xF7])
        if target == STATIONARY:  # (new text is drawn when the display is triggered: else the old one stays)
            self.send(HDR + [0x04, target, 0x7F, 0xF7])

    def show_steps(self, st: dict) -> None:
        """The sequencer: a button per step of the page (a note lit in its level's colour, a continuation dim in its
        note's, a pause dark; the step sounding now white), the upper knobs the notes' pitches, the lower their
        levels; the screen names the steps."""
        els = st["elements"]
        track = st["track"]
        drums = st.get("drums", False)
        if st["why"]:
            title = f"T{track} sequencer" if track else "Sequencer"
            self.screen(STATIONARY, 3, [title, "cannot show", st["why"][:9], st["why"][9:18], st["why"][18:27],
                                        "", "", "", ""])
        else:
            last = st["first"] + len(els)
            title = (f"T{track} {st['sound_short']} {st['first'] + 1}-{last}/{st['steps']}" if drums
                     else f"T{track} steps {st['first'] + 1}-{last}/{st['steps']}")
            self.screen(STATIONARY, 3, [title] + [
                f"{st['first'] + k + 1} " + (e["name"] if e["kind"] == "note" else "~" if e["kind"] == "hold" else "-")
                if k < len(els) else "" for k, e in enumerate(els + [None] * (8 - len(els)))])
        self._step_leds = []
        for i in range(8):
            e = els[i] if i < len(els) and not st["why"] else None
            note = e is not None and e["kind"] == "note"
            c = OFF if e is None or e["kind"] == "rest" else level_colour(e["velocity"]) + (0 if note else 2)
            self._step_leds.append(c)
            k = st["first"] + i + 1
            what = ("(pause)" if e and e["kind"] == "rest" else f"(holds {e['name']})" if e and e["kind"] == "hold"
                    else None)
            if drums:  # (upper knob 1: the sound; 2: all its hits' level; the others: nothing)
                lv = st.get("sound_level")
                self.put(("led", ROW1[i]), [0xB0, ROW1[i], MAGENTA if i == 0 else
                                            (level_colour(lv) if lv is not None else DIM) if i == 1 else OFF])
                self.screen(ROW1[i], 0x62, ["", "sound", st["sound_name"]] if i == 0 else
                            ["", f"{st['sound_short']} level", str(lv) if lv is not None else "no hits"] if i == 1
                            else ["", "", ""])
            else:
                self.put(("led", ROW1[i]), [0xB0, ROW1[i], CYAN if note else OFF])
                self.screen(ROW1[i], 0x62, [title if not st["why"] else "", f"{k} pitch",
                                            (what or e["name"]) if e else "-"])
            self.put(("led", ROW2[i]), [0xB0, ROW2[i], GREEN if note else OFF])
            self.screen(ROW2[i], 0x62, [title if not st["why"] else "", f"{k} level",
                                        (what or str(e["velocity"])) if e else "-"])
        self.tick_steps(st["playing"] if not st["why"] else None, st["first"])

    def tick_steps(self, now: int | None, first: int | None = None) -> None:
        """The step sounding now lit white (the others as show_steps left them)."""
        if not self.stepping or not getattr(self, "_step_leds", None):
            return
        if first is None:
            first = self.hub.steps_page * 8
        for i, c in enumerate(self._step_leds):
            self.put(("led", BUTTONS[i]), [0xB0, BUTTONS[i], WHITE if now == first + i else c])

    def show(self, view: View) -> None:
        if self.mode not in (MIXER, CONTROL):
            return  # (a custom mode: the controller's own)
        bank = [next((t for t in view.tracks if t.track == view.bank + i), None) for i in range(8)]
        if self.stepping and view.steps is not None:
            self.show_steps(view.steps)
        elif self.mode == MIXER:
            for i, t in enumerate(bank):
                self.put(("led", PAN_ROW[i]), [0xB0, PAN_ROW[i], (RED if t.active else BLUE) if t else OFF])
                self.put(("led", LEVEL_ROW[i]), [0xB0, LEVEL_ROW[i], (RED if t.active else ORANGE) if t else OFF])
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
                for row, what in ((PAN_ROW, "pan"), (LEVEL_ROW, "level")):
                    mv = (t.pan if what == "pan" else t.level) if t else None
                    if mv is not None and mv.max > mv.min:  # (the encoder's value: where the track is)
                        x = round((mv.value - mv.min) * 127 / (mv.max - mv.min))
                        if self.put(("value", row[i]), [0xBF, row[i], x]):
                            self.knob[row[i]] = x
                    self.screen(row[i], 0x62, [f"Track {t.track}" if t else "", what,
                                               mv.text if mv else "-"])
        else:
            title = (f"T{view.active} {(view.algorithm or '').replace('_', ' ')}" if view.active
                     else "No track active")
            params = list(view.params[:16]) + [None] * (16 - len(view.params[:16]))
            names = [(f"{k + 1} {p.label}" if p else f"{k + 1} -") for k, p in enumerate(params[:8])]
            self.screen(STATIONARY, 3, [title] + names)  # (the upper row's options, by number)
            for k, p in enumerate(params):  # (encoder k: knob k+1, always the same option; Page up/down: the algorithm)
                cc = (ROW1 if k < 8 else ROW2)[k % 8]
                self.put(("led", cc), [0xB0, cc, OFF if not p else DIM if p.off else CYAN if k < 8 else GREEN])
                self.screen(cc, 0x62, [title, f"{k + 1} {p.label}" if p else f"{k + 1} -",
                                       ("(not in use)" if p.off else p.text(view.values[k])) if p else ""])  # (why: when turned)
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
