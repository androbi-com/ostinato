"""The hub between controllers and the session: what each track's algorithm and options are (shared with the page),
which track is active, and the actions a controller's knobs and buttons call. It opens the enabled controllers' MIDI
ports when they appear (and closes them when they go), runs what they send one after the other on its own thread,
and shows the result on them (and, through the state the page polls, on the page)."""
from __future__ import annotations

import copy
import json
import logging
import os
import queue
import threading
import time
from collections import deque
from fractions import Fraction
from pathlib import Path

from ..config import config_dir
from .base import Controller, TrackView, View, cc_text
from .params import Param, describe, get_path, layout, set_path

log = logging.getLogger("ostinato.surfaces")

SCAN_S = 2.0  # how often the ports are looked at
SLOW_S = 0.15  # a controller's action or showing slower than this is logged
REFRESH_S = 0.5  # how often the controllers are shown the state (changes made elsewhere: the page, Claude)
TICK_S = 0.04  # in the step mode: how often the step sounding now is lit
PLAYHEAD_S = 0.5  # (the step mode: the device asked where it plays this often; in between, moved on by the clock)
BANK = 8


class Choices:
    """Per track: the algorithm chosen and, per algorithm, its options before a run (only the settings it asks);
    and the active track (one at a time). Kept in the setup folder (choices.json); `version` moves on every change
    (the page then takes them)."""

    def __init__(self, path: Path | None = None):
        self.path = path or config_dir() / "choices.json"
        self.lock = threading.RLock()
        self.version = 0
        try:
            d = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            d = {}
        self.tracks: dict[str, dict] = d.get("tracks") if isinstance(d.get("tracks"), dict) else {}
        a = d.get("active")
        self.active: int | None = a if isinstance(a, int) and not isinstance(a, bool) else None

    def _save(self) -> None:
        self.version += 1
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps({"tracks": self.tracks, "active": self.active}, indent=1),
                                 encoding="utf-8")
        except OSError:
            log.exception("keeping the algorithm choices")
        from ..events import EVENTS

        EVENTS.changed("choices")  # (the page: the active track, a track's algorithm or options; not in the log)

    def algorithm(self, track: int) -> str | None:
        return (self.tracks.get(str(track)) or {}).get("algorithm")

    def options(self, track: int, algorithm: str) -> dict:
        return copy.deepcopy(((self.tracks.get(str(track)) or {}).get("options") or {}).get(algorithm) or {})

    def choose(self, track: int, algorithm: str) -> None:
        with self.lock:
            t = self.tracks.setdefault(str(track), {})
            if t.get("algorithm") != algorithm:
                t["algorithm"] = algorithm
                self._save()

    def set_options(self, track: int, algorithm: str, options: dict) -> None:
        with self.lock:
            t = self.tracks.setdefault(str(track), {})
            opts = t.setdefault("options", {})
            if opts.get(algorithm) != options:
                opts[algorithm] = copy.deepcopy(options)
                self._save()

    def set_active(self, track: int | None) -> None:
        with self.lock:
            if self.active != track:
                self.active = track
                self._save()

    def removed(self, track: int) -> None:
        """Track `track` was removed: the ones after it move down."""
        self.renumbered(lambda n: None if n == track else n - 1 if n > track else n)

    def renumbered(self, where) -> None:
        """The tracks have new numbers: where(old) -> new, or None (removed)."""
        with self.lock:
            out = {}
            for k, v in self.tracks.items():
                n = where(int(k))
                if n is not None:
                    out[str(n)] = v
            self.tracks = out
            if self.active is not None:
                self.active = where(self.active)
            self._save()


def controller_classes() -> list[type[Controller]]:
    from .launch_control_3 import LaunchControl3
    from .mapped import MpcOne, Mapped

    return [LaunchControl3, MpcOne, Mapped]


class Hub:
    def __init__(self, manager, choices: Choices | None = None):
        self.manager = manager
        self.choices = choices or Choices()
        self.bank = 1
        self.message = ""
        self.controllers: dict[str, Controller] = {}  # running, by setup name
        self._ports: dict[str, tuple] = {}  # setup name -> (input, output, cfg as opened)
        self.state: dict[str, str] = {}  # setup name -> what it is doing ("connected to ...", "not found")
        self.recent: deque = deque(maxlen=30)  # (time, controller, message text, what it did)
        self.learning: tuple[str, str] | None = None  # (controller, action): the next message binds it
        self._q: queue.Queue = queue.Queue()
        self._stop = threading.Event()
        self._lock = threading.RLock()
        self._mix_pending: dict = {}  # (track, pan/level): (delta, position), the turns not set yet
        self._mix_flush_queued = False
        self._steps_pending: dict = {}  # (knob i, what): the step mode's ticks not set yet
        self._steps_flush_queued = False
        # the step mode (steps.py): the active track's clip as an analog sequencer, on the controllers and the page
        self.steps_on = False
        self.steps_page = 0  # (the page of 8 elements the buttons and knobs are on; no page turns by itself)
        self._steps_root: tuple[int, int] | None = None  # (track, the root its pitch knobs turn around)
        self._steps_lock = threading.RLock()
        self._steps_sound: dict[int, int] = {}  # (a drum track: the sound shown, its GM note)
        # (where the device plays, asked for by the scanning thread, not the controllers' queue: the device may take
        # a while to answer, and the knobs' turns would wait; (monotonic time, Session.playhead()))
        self._playhead: tuple[float, dict | None] | None = None

    # ------------------------------------------------------------ life
    def start(self, scan: bool = True) -> None:
        threading.Thread(target=self._work, name="ostinato-controllers", daemon=True).start()
        if scan and not os.environ.get("OSTINATO_NO_CONTROLLERS"):  # (the tests: never the user's controllers)
            threading.Thread(target=self._scan_loop, name="ostinato-controller-scan", daemon=True).start()

    def stop(self) -> None:
        self._stop.set()
        self._q.put(None)
        for name in list(self._ports):
            self._close(name)

    def _work(self) -> None:
        while not self._stop.is_set():
            item = self._q.get()
            if item is None:
                continue
            fn, args, show = item if len(item) == 3 else (*item, True)
            t0 = time.monotonic()
            try:
                fn(*args)
            except Exception as e:
                log.exception("controller action")
                self.message = str(e)
            t1 = time.monotonic()
            if show and self._q.empty():
                self._show()
            t2 = time.monotonic()
            if t2 - t0 > SLOW_S:  # (to find what makes a controller slow)
                log.warning("controllers: %s took %.0f ms, showing %.0f ms (%d waiting)",
                            getattr(fn, "__name__", fn), (t1 - t0) * 1000, (t2 - t1) * 1000, self._q.qsize())

    def call(self, fn, *args) -> None:
        """Run fn(*args) on the hub's thread (one thing after the other; the controllers are shown the result)."""
        self._q.put((fn, args))

    def _scan_loop(self) -> None:
        last = shown = 0.0
        while not self._stop.is_set():
            now = time.monotonic()
            if now - last >= SCAN_S:
                last = now
                try:
                    self.scan()
                except Exception:
                    log.exception("looking for controllers")
            if self._q.empty() and self.controllers and now - shown >= REFRESH_S:
                shown = now
                self.call(lambda: None)  # (shown again: changes made elsewhere)
            elif self.steps_on and self._q.empty() and self.controllers:
                if self._playhead is None or now - self._playhead[0] >= PLAYHEAD_S:
                    s = self.manager.session
                    try:
                        self._playhead = (time.monotonic(), s.playhead() if s is not None else None)
                    except Exception:
                        self._playhead = (time.monotonic(), None)
                self._q.put((self._tick_steps, (), False))  # (only the step sounding now)
            self._stop.wait(TICK_S if self.steps_on else REFRESH_S)

    def _tick_steps(self) -> None:
        """The step mode while it plays: the controllers light the step sounding now (nothing else is looked at)."""
        track = self.choices.active
        if not self.steps_on or track is None or self.manager.session is None:
            return
        try:
            now = self.steps_playing(track)
        except Exception:
            return
        for d in list(self.controllers.values()):
            fn = getattr(d, "tick_steps", None)
            if fn is not None:
                try:
                    fn(now)
                except Exception:
                    log.exception("the step sounding now, on %s", d.name)

    # ------------------------------------------------------------ the ports
    def scan(self, ports: dict | None = None) -> None:
        """Open the enabled controllers whose ports are there; close those that went or were turned off."""
        if ports is None:
            from ..midi import list_ports

            try:
                ports = list_ports()
            except Exception as e:
                for cls in controller_classes():
                    self.state[cls.name] = f"MIDI not available: {e}"
                return
        for cls in controller_classes():
            cfg = cls.load_config().values
            name = cls.name
            if not cfg["enabled"]:
                self._close(name)
                self.state[name] = "off"
                continue
            drv_ports = cls(self, cfg).ports(ports["inputs"], ports["outputs"])
            have = self._ports.get(name)
            if have and have[3] != drv_ports:
                self._close(name)
                have = None
            if have and name in self.controllers:  # (settings changed in the Settings tab: used at once)
                self.controllers[name].cfg = cfg
            if drv_ports[0] is None:
                if have:
                    self._close(name)
                self.state[name] = "not found (no MIDI input matching " + repr(cfg["input"]) + ")"
                continue
            if not have:
                self._open(cls, cfg, drv_ports)

    def _open(self, cls, cfg: dict, ports: tuple[str | None, str | None]) -> None:
        from ..midi import _mido

        mido = _mido()
        drv = cls(self, cfg)
        inp = out = None
        try:
            if ports[1]:
                out = mido.open_output(ports[1])
                drv.send = lambda m, o=out: o.send(mido.Message.from_bytes(m))
            inp = mido.open_input(ports[0], callback=lambda msg, d=drv: self._from(d, msg.bytes()))
        except Exception as e:
            for p in (inp, out):
                try:
                    p and p.close()
                except Exception:
                    pass
            self.state[cls.name] = f"could not open {ports[0]}: {e} (another program uses it?)"
            return
        drv.port_in, drv.port_out = ports
        with self._lock:
            self._ports[cls.name] = (inp, out, cfg, ports)
            self.controllers[cls.name] = drv
        self.state[cls.name] = f"connected: {ports[0]}" + (f" / {ports[1]}" if ports[1] and ports[1] != ports[0] else "")
        self.call(drv.start)

    def attach(self, drv: Controller) -> None:
        """A driver without ports (tests): its messages come by receive(), what it sends goes to drv.send."""
        with self._lock:
            self.controllers[drv.name] = drv
        self.call(drv.start)

    def _close(self, name: str) -> None:
        with self._lock:
            drv = self.controllers.pop(name, None)
            ports = self._ports.pop(name, None)
        if drv is not None:
            try:
                drv.stop()
            except Exception:
                log.exception("giving the controller back")
        for p in (ports or ())[:2]:
            try:
                p and p.close()
            except Exception:
                pass

    def _from(self, drv: Controller, msg: list[int]) -> None:
        if not msg or msg[0] in (0xF8, 0xFE, 0xFA, 0xFB, 0xFC):  # (clock, active sensing, transport)
            return
        self.call(drv.receive, msg)

    def note(self, drv: Controller, msg: list[int], did: str = "") -> None:
        """What came from a controller (the Settings tab lists the last ones: to see what an unknown control sends)."""
        self.recent.appendleft((time.time(), drv.name, cc_text(msg), did))

    # ------------------------------------------------------------ what there is
    @property
    def session(self):
        s = self.manager.session
        if s is None:
            raise RuntimeError("no device")
        return s

    def track_numbers(self) -> list[int]:
        try:
            return [t.track for t in self.session.tracks()]
        except Exception:
            return []

    def algorithms(self, track: int) -> list[str]:
        from .. import generative as G

        try:
            kind = next(t.kind for t in self.session.tracks() if t.track == track)
        except (StopIteration, RuntimeError):
            return []
        names = [n for n in G.names() if kind in G.REGISTRY[n].kinds]
        return [n for n in names if G.REGISTRY[n].initializes] + [n for n in names if not G.REGISTRY[n].initializes]

    def algorithm(self, track: int) -> str | None:
        algos = self.algorithms(track)
        chosen = self.choices.algorithm(track)
        return chosen if chosen in algos else (algos[0] if algos else None)

    def options(self, track: int, algorithm: str) -> tuple[list[Param | None], list, dict]:
        """-> (the param at each knob (None: none there), their values, the options to run with: the settings it asks,
        as chosen on the track, else as set in the Settings tab)."""
        from .. import generative as G

        cls = G.get(algorithm)
        values = cls.load_config().values
        chosen = self.choices.options(track, algorithm)
        for p in cls.asks:
            v = get_path(chosen, p)
            if v is not None or _has(chosen, p):
                set_path(values, p, copy.deepcopy(v))
        schema = cls.defaults()
        params = describe(schema, layout(schema, cls.asks, cls.knobs), values, self.track_numbers(), own=track)
        opts = {}
        for p in cls.asks:
            set_path(opts, p, copy.deepcopy(get_path(values, p)))
        return params, [get_path(values, p.path) if p else None for p in params], opts

    def view(self) -> View:
        s = self.session
        tracks = []
        solo_ok = getattr(s, "can_solo", lambda: False)()
        active = self.choices.active
        for t in s.tracks():
            tracks.append(TrackView(
                t.track, _short(t.instrument or t.name), t.kind, s.track_pan(t.track), s.track_level(t.track),
                s.track_muted(t.track),
                s.track_soloed(t.track) if solo_ok else None, t.track == active))
        if active is not None and active not in [t.track for t in tracks]:
            self.choices.set_active(None)
            active = None
        algo = self.algorithm(active) if active else None
        params, values = ([], [])
        if algo:
            params, values, _ = self.options(active, algo)
        from .base import SCENES

        cued = s.cued()
        return View(tracks, self.bank, active, algo, params, values, s.playing(), s.undo_depth(active) if active else 0,
                    self.message, s.project.scene_names()[:SCENES], s.project.scene, cued["name"] if cued else None,
                    self.steps_state())

    def _show(self) -> None:
        if not self.controllers or self.manager.session is None:
            return
        try:
            v = self.view()
        except Exception:
            log.exception("the controllers' view")
            return
        for d in list(self.controllers.values()):
            try:
                d.show(v)
            except Exception:
                log.exception("showing on %s", d.name)

    # ------------------------------------------------------------ actions (on the hub's thread)
    def slot(self, i: int) -> int | None:
        """The track in the bank's slot i (0-based), or None."""
        n = self.bank + i
        return n if n in self.track_numbers() else None

    def turn_mix(self, track: int | None, what: str, delta: int = 0, position: float | None = None) -> None:
        """A knob turned: gathered with the turns that come before it is set (a device such as Live takes a while
        for each change: one change for all the ticks that came meanwhile, not one per tick)."""
        if track is None:
            return
        key = (track, what)
        d, pos = self._mix_pending.get(key, (0, None))
        self._mix_pending[key] = (delta, position) if position is not None else (d + delta, pos)
        if not self._mix_flush_queued:
            self._mix_flush_queued = True
            self.call(self._flush_mix)

    def _flush_mix(self) -> None:
        self._mix_flush_queued = False
        pending, self._mix_pending = self._mix_pending, {}
        for (track, what), (delta, position) in pending.items():
            self._set_mix(track, what, delta, position)

    def _set_mix(self, track: int, what: str, delta: int, position: float | None) -> None:
        s = self.session
        cur = s.track_pan(track) if what == "pan" else s.track_level(track)
        if cur is None:
            return
        v = round(cur.min + position * (cur.max - cur.min)) if position is not None else cur.value
        v = max(cur.min, min(cur.max, v + delta))
        if v == cur.value:
            return
        if what == "pan":
            _, after = s.set_track_pan(track, v, source="controller")
        else:
            _, after = s.set_track_level(track, v, source="controller")
        self.message = f"track {track} {what} {after.text}"

    def press_track(self, track: int | None, what: str) -> None:
        if track is None:
            return
        s = self.session
        if what == "mute":
            s.set_track_muted(track, not s.track_muted(track))
        elif what == "solo":
            if s.track_soloed(track) is not None:
                s.set_track_solo(track, not s.track_soloed(track), exclusive=True)  # (one at a time, as on a DAW)
        elif what == "active":
            self.choices.set_active(None if self.choices.active == track else track)
            self.message = f"track {track} active" if self.choices.active == track else "no track active"

    def start_scene(self, n: int) -> None:
        """The project's n-th scene (1-based): while playing, from the switch on (the settings' sequence_switch:
        the end of the pattern...), gapless on the virtual device."""
        names = self.session.project.scene_names()
        if not 1 <= n <= len(names):
            self.message = f"no scene {n} (the project has {len(names)})"
            return
        name = names[n - 1]
        cued = self.session.cued()
        if name == self.session.project.scene and not cued:
            self.message = f"{name} plays already"
            return
        self.session.load_state(name, source="controller")
        started = self.session.launch_playback("controller")
        cued = self.session.cued()
        self.message = (f"next: {name} in {cued['in_s']:.1f}s" if cued else f"scene {name}"
                        + (" (playing)" if started == "the playback starts" else ""))

    def turn_algorithm(self, delta: int = 0, position: float | None = None) -> None:
        """The active track's algorithm: `delta` on in its list (creating ones first, then varying; no wrap), or
        the one at a knob's position (0..1)."""
        track = self.choices.active
        algos = self.algorithms(track) if track else []
        if not algos:
            self.message = "no track active: press R on a track"
            return
        algo = self.algorithm(track)
        if position is not None:
            i = round(max(0.0, min(1.0, position)) * (len(algos) - 1))
        else:
            i = max(0, min(len(algos) - 1, (algos.index(algo) if algo in algos else 0) + delta))
        self.choices.choose(track, algos[i])
        self.message = algos[i].replace("_", " ")

    def turn_param(self, i: int, delta: int = 0, position: float | None = None) -> None:
        track = self.choices.active
        algo = self.algorithm(track) if track else None
        if not algo:
            self.message = "no track active: press R on a track"
            return
        params, values, opts = self.options(track, algo)
        p = params[i] if i < len(params) else None
        if p is None:
            self.message = f"knob {i + 1}: nothing on it"
            return
        if p.off:
            self.message = f"{p.label}: {p.off}"
            return
        v = p.from_position(position, values[i]) if position is not None else p.stepped(values[i], delta)
        set_path(opts, p.path, v)
        self.choices.choose(track, algo)
        self.choices.set_options(track, algo, opts)
        self.message = f"{p.label}: {p.text(v)}"

    def act(self, name: str) -> None:
        from .base import canonical

        name = canonical(name)
        s = self.session
        track = self.choices.active
        if name in ("active_next", "active_prev"):
            nums = self.track_numbers()
            if nums:
                i = nums.index(track) if track in nums else -1
                i = (i + (1 if name == "active_next" else -1)) % len(nums)
                self.choices.set_active(nums[i])
                self.message = f"track {nums[i]} active"
            return
        if name in ("bank_next", "bank_prev"):
            n = len(self.track_numbers())
            self.bank = max(1, min(max(1, n - BANK + 1), self.bank + (BANK if name == "bank_next" else -BANK)))
            self.message = f"tracks {self.bank}-{min(n, self.bank + BANK - 1)}"
            return
        if name == "play":
            self.message = "playing" if s.set_playing("toggle") else "stopped"
            return
        if name.startswith("scene "):
            self.start_scene(int(name.split()[1]))
            return
        if track is None:
            self.message = "no track active: press R on a track"
            return
        algo = self.algorithm(track)
        if name in ("algorithm_next", "algorithm_prev"):
            self.turn_algorithm(1 if name == "algorithm_next" else -1)
        elif name == "generate" and algo:
            _, _, opts = self.options(track, algo)
            self.choices.choose(track, algo)
            r = s.engine.run_once(track, algo, opts)
            self.message = "; ".join(r["changes"]) or "nothing changed"
        elif name == "undo":
            label = s.undo(track)
            self.message = f"undone: {label}" if label else "nothing to undo"
        elif name == "clear":
            s.clear(track, source="controller")
            self.message = f"track {track} cleared (Undo brings it back)"
        elif name == "save_default" and algo:
            from .. import generative as G

            cls = G.get(algo)
            _, _, opts = self.options(track, algo)
            values = cls.load_config(opts).values
            cls.save(values)
            self.message = f"{algo.replace('_', ' ')}: saved as the default"

    # ------------------------------------------------------------ the step mode (steps.py)
    def _steps_where(self) -> dict | None:
        """The step mode's selection on the active track's clip as it is now: what an action needs (no view).
        None: off. {"track", "seq" (its clip), "why" (it cannot be shown so: why; else None), "drums", "steps",
        "pages", "page", "first"; melodic "key", "root" (the pitch knobs' middle, chosen once per track); drums
        "rows" ([(pitch, short)]: the track's rows, the first at the bottom: the sound knob goes up and down them),
        "sound", "sound_short", "sound_name", "hits" (the sound's lane)}."""
        from . import steps as S
        from ..music import drums as D

        if not self.steps_on:
            return None
        track = self.choices.active
        w = {"track": track, "seq": None, "why": None, "drums": False, "steps": 0, "pages": 0, "page": 0, "first": 0}
        if track is None or track not in self.track_numbers():
            w["why"] = "no track active"
            return w
        s = self.session
        seq = w["seq"] = s.read(track)
        if self._steps_root is None or self._steps_root[0] != track:  # (another track active: its first page)
            if self._steps_root is not None:
                self.steps_page = 0
            self._steps_root = (track, None)
        if s.track_info(track).kind == "drums":
            rows = [(r["pitch"], r["short"]) for r in s.drum_rows(track, seq)]
            sound = self._steps_sound.get(track)
            if sound not in dict(rows):
                sound = rows[0][0]
            hits = S.lane(seq, sound)
            w.update(drums=True, rows=rows, sound=sound, sound_short=dict(rows).get(sound, str(sound)),
                     sound_name=D.GM_NAMES.get(sound, str(sound)), hits=hits)
            why = S.why_not(hits, drum=True)
            w["why"] = f"{w['sound_name']}: {why}" if why else None
        else:
            w["why"] = S.why_not(seq)
            if not w["why"]:
                key = s.key(track)
                if self._steps_root[1] is None:
                    self._steps_root = (track, S.anchor(seq, key))
                w.update(key=key, root=self._steps_root[1])
        if not w["why"]:
            n = seq.grid.steps
            pages = -(-n // S.PAGE)
            self.steps_page = max(0, min(pages - 1, self.steps_page))
            w.update(steps=n, pages=pages, page=self.steps_page, first=self.steps_page * S.PAGE)
        return w

    def steps_state(self, playing: bool = True) -> dict | None:
        """The step mode as the controllers and the page show it; None: off. {"track" (the active one, or None),
        "why" (it cannot be shown so: why; else None), "steps", "page", "pages", "first" (the page's first step,
        0-based), "elements" (the page's: {"kind", "pitch", "name", "velocity"}), "root" (the pitch knobs' middle,
        its name), "low" / "high" (their ends), "playing" (the step sounding now, or None); a drum track also
        "drums": True, "sound" (the GM note shown), "sound_name", "sound_short", "sounds" ([{"pitch", "short",
        "name"}]: what the first upper knob chooses from), "sound_level" (upper knob 2: its loudest hit)}."""
        from . import steps as S
        from ..music import drums as D
        from ..music.scales import display_name

        w = self._steps_where()
        if w is None:
            return None
        out = {"track": w["track"], "why": w["why"], "steps": w["steps"], "page": w["page"], "pages": w["pages"],
               "first": w["first"], "elements": [], "root": None, "root_name": "", "low": None, "high": None,
               "playing": None, "drums": w["drums"]}
        if w["drums"]:
            out.update(sound=w["sound"], sound_short=w["sound_short"], sound_name=w["sound_name"],
                       sounds=[{"pitch": p, "short": sh, "name": D.GM_NAMES.get(p, str(p))} for p, sh in w["rows"]],
                       sound_level=S.lane_level(w["hits"]))
        if w["why"]:
            return out
        if w["drums"]:
            els, name = S.elements(w["hits"]), (lambda p: w["sound_short"])
        else:
            key, choices = w["key"], S.pitches(w["key"], w["root"])
            out.update(root=w["root"], root_name=display_name(w["root"], key),
                       low=choices[0] if choices else None, high=choices[-1] if choices else None)
            els, name = S.elements(w["seq"]), (lambda p: display_name(p, key))
        first = w["first"]
        out["elements"] = [{"kind": e.kind, "pitch": e.pitch, "velocity": e.velocity or S.VELOCITY,
                            "name": name(e.pitch) if e.pitch is not None else ""}
                           for e in els[first:first + S.PAGE]]
        if playing:
            out["playing"] = self.steps_playing(w["track"], w["seq"])
        return out

    def _steps_changed(self, everything: bool = False) -> None:
        """The step mode changed. Its state only (a knob, the sound, the page): the pages get it with the event
        ("steps"), the controllers show it (only what changed is sent to them). everything (the mode on or off,
        another track): the pages read their state again, the controllers show all."""
        from ..events import EVENTS

        if everything:
            EVENTS.changed("choices")
            self.call(lambda: None)
        else:
            EVENTS.changed("steps")
            self._q.put((self._show_steps, (), False))

    def _show_steps(self) -> None:
        """(On the hub's thread.) The controllers in the step mode show its state."""
        if not self.controllers or self.manager.session is None:
            return
        try:
            st = self.steps_state()
        except Exception:
            log.exception("the step mode's state")
            return
        if st is None:
            return
        for d in list(self.controllers.values()):
            if getattr(d, "stepping", False) and hasattr(d, "show_steps"):
                try:
                    d.show_steps(st)
                except Exception:
                    log.exception("showing the steps on %s", d.name)

    def steps_sound(self, delta: int = 0, pitch: int | None = None) -> None:
        """A drum track: the sound shown `delta` on in its rows (or `pitch`); the page stays."""
        from ..music import drums as D

        with self._steps_lock:
            w = self._steps_where()
            if not w or not w["drums"]:
                return
            ps = [p for p, _ in w["rows"]]
            if pitch is None:
                pitch = ps[max(0, min(len(ps) - 1, ps.index(w["sound"]) + delta))]
            if pitch not in ps:
                return
            self._steps_sound[w["track"]] = pitch
            self.message = f"sound: {D.GM_NAMES.get(pitch, str(pitch))}"
        self._steps_changed()

    def steps_playing(self, track: int, seq=None) -> int | None:
        """The step of the track's clip sounding now (None: not playing). While the step mode is on, from the
        position the scanning thread asked for (moved on by the time since)."""
        s = self.session
        held = self._playhead
        if self.steps_on and held is not None and time.monotonic() - held[0] < 2 * PLAYHEAD_S:
            p = held[1]
            if p:
                p = {**p, "beat": p["beat"] + (time.monotonic() - held[0]) * p["tempo"] / 60}
        else:
            try:
                p = s.playhead()
            except Exception:
                return None
        if not p:
            return None
        seq = seq or s.read(track)
        if seq.grid is None or not seq.length:
            return None
        pos = (Fraction(p["beat"]) - Fraction(p["origins"].get(track, p["origin"]))) % seq.length
        return int(pos / seq.grid.step) % seq.grid.steps

    def steps_set(self, on: bool | None = None, page: int | None = None, page_delta: int = 0,
                  track: int | None = None) -> None:
        """The mode on or off (on: for `track`, made the active one, if given), its page (or `page_delta` pages on;
        never past the ends)."""
        with self._steps_lock:
            everything = False
            if track is not None and track != self.choices.active:
                self.choices.set_active(track)
                self.steps_page, everything = 0, True
            if on is not None and on != self.steps_on:
                self.steps_on, self.steps_page, self._steps_root = on, 0, None
                self.message = "sequencer" if on else "sequencer off"
                everything = True
            w = self._steps_where()
            if w and not w["why"]:
                want = page if page is not None else self.steps_page + page_delta
                self.steps_page = max(0, min(w["pages"] - 1, want))
                last = min(w["steps"], (self.steps_page + 1) * 8)
                self.message = f"steps {self.steps_page * 8 + 1}-{last} of {w['steps']}"
        self._steps_changed(everything)

    def steps_press(self, i: int, shift: bool = False, source: str = "controller") -> None:
        """Button i (0-7) of the page: a note <-> a pause; with Shift a continuation of what comes before. (Notes
        come or go: a write, which tells the pages to read their state again.)"""
        from . import steps as S

        with self._steps_lock:
            w = self._steps_where()
            if not w:
                return
            if w["why"]:
                self.message = f"no sequencer: {w['why']}"
                return
            k = w["first"] + i
            if k >= w["steps"]:
                return
            track, s, seq = w["track"], self.session, w["seq"]
            if w["drums"]:
                hits = w["hits"]
                new, what = S.shift(hits, k) if shift else S.press(hits, k, w["sound"])
                new = S.merge(seq, w["sound"], new)
                what = {"note": "hit", "pause": "pause", "continuation": "continuation"}[what]
                what = f"{w['sound_short']} {what}"
            else:
                new, what = S.shift(seq, k) if shift else S.press(seq, k, w["root"])
            s.write(track, new, f"step {k + 1}: {what}", source=source)
            self.message = f"step {k + 1}: {what}"
        self._steps_changed()

    def steps_turn(self, i: int, what: str, delta: int, source: str = "controller") -> None:
        """Knob i (0-7) of the page turned: "pitch" (in the scale) or "velocity". A drum track: upper knob 1 the
        sound, upper knob 2 ("volume") the level of all the sound's hits in the clip. Only notes' pitch or level
        change: a retouch (Session.retouch: at once, the event carries the notes); one knob's turns one after the
        other, one undo step."""
        with self._steps_lock:
            w = self._steps_where()
            if not w or not delta:
                return
            if w["drums"] and (what == "sound" or (what == "pitch" and i == 0)):  # (upper knob 1: the sound)
                self.steps_sound(delta)  # (it tells what changed)
                return
            if w["why"]:
                return
            if w["drums"] and (what == "volume" or (what == "pitch" and i == 1)):  # (2: all its hits' level)
                self._steps_volume(w, delta, source)
            elif w["drums"] and what == "pitch":  # (the other upper knobs of a drum track: nothing)
                return
            elif w["first"] + i < w["steps"]:
                self._steps_knob(w, w["first"] + i, what, delta, source)
            else:
                return
        self._steps_changed()

    def _steps_knob(self, w: dict, k: int, what: str, delta: int, source: str) -> None:
        """Step k's knob: its note's pitch (in the scale) or level."""
        from . import steps as S
        from ..music.scales import display_name

        track, s, seq = w["track"], self.session, w["seq"]
        if w["drums"]:
            hit = S.turn_velocity(w["hits"], k, delta)
            new = None if hit is None else S.set_lane(seq, w["sound"], hit)
        else:
            hit = new = (S.turn_pitch(seq, k, delta, S.pitches(w["key"], w["root"])) if what == "pitch"
                         else S.turn_velocity(seq, k, delta))
        if new is None:
            e = S.elements(w["hits"] if w["drums"] else seq)[k]
            name = w["sound_short"] if w["drums"] else display_name(e.pitch, w["key"]) if e.pitch is not None else ""
            self.message = (f"step {k + 1}: a {'pause' if e.kind == 'rest' else 'continuation'}"
                            if e.kind != "note" else
                            f"step {k + 1}: {name if what == 'pitch' else e.velocity or S.VELOCITY}")
            return
        s.retouch(track, new, f"step {k + 1} {'pitch' if what == 'pitch' else 'level'}", source=source,
                  gesture=("step", k, what))
        n = S._cover(hit, k).notes[0]
        self.message = f"step {k + 1}: " + (display_name(n.pitch, w["key"]) if what == "pitch"
                                            else f"level {n.velocity}")

    def _steps_volume(self, w: dict, delta: int, source: str) -> None:
        """A drum track's sound shown: all its hits `delta` louder, together (none past 127 or below 1)."""
        from . import steps as S

        hits = S.turn_lane(w["hits"], delta)
        if hits is None:
            now = S.lane_level(w["hits"])
            self.message = f"{w['sound_short']}: " + ("no hits" if now is None else
                                                     f"level {now}, as {'loud' if delta > 0 else 'quiet'} as it goes")
            return
        self.session.retouch(w["track"], S.set_lane(w["seq"], w["sound"], hits), f"{w['sound_short']} level",
                             source=source, gesture=("volume", w["sound"]))
        self.message = f"{w['sound_short']}: level {S.lane_level(hits)}"

    def steps_turn_later(self, i: int, what: str, delta: int) -> None:
        """A controller's knob turned in the step mode: gathered with the ticks that come before the controllers'
        thread gets to it (one change for all of them, not one per tick), as turn_mix."""
        key = (i, what)
        self._steps_pending[key] = self._steps_pending.get(key, 0) + delta
        if not self._steps_flush_queued:
            self._steps_flush_queued = True
            self._q.put((self._flush_steps, (), False))  # (steps_turn shows what changed)

    def _flush_steps(self) -> None:
        self._steps_flush_queued = False
        pending, self._steps_pending = self._steps_pending, {}
        for (i, what), delta in pending.items():
            if delta:
                self.steps_turn(i, what, delta)

    # ------------------------------------------------------------ the page's choices
    def keep(self, track: int, algorithm: str, options: dict | None) -> None:
        """The page chose (or ran) an algorithm with these options before a run: kept as the controllers' too."""
        from .. import generative as G

        cls = G.get(algorithm)  # (KeyError: no such algorithm)
        self.choices.choose(track, algorithm)
        if isinstance(options, dict):
            opts = {}
            for p in cls.asks:
                v = get_path(options, p)
                if v is not None or _has(options, p):
                    set_path(opts, p, copy.deepcopy(v))
            self.choices.set_options(track, algorithm, opts)

    def selection(self, track: int) -> dict:
        """For the page: the track's algorithm and the options kept for it (only what was chosen on the track)."""
        algo = self.algorithm(track)
        chosen = self.choices.options(track, algo) if algo else {}
        if chosen:  # (as they run: checked, e.g. an older harmony "progression" as the choice it is now)
            from .. import generative as G

            values = G.get(algo).load_config(chosen).values
            chosen = {p: copy.deepcopy(get_path(values, p)) for p in chosen}
        return {"algorithm": algo, "options": chosen}

    # ------------------------------------------------------------ learning (the generic mapping)
    def learn(self, controller: str | None, action: str | None) -> None:
        self.learning = (controller, action) if controller and action else None

    def unbind(self, controller: str, action: str) -> None:
        cls = next(c for c in controller_classes() if c.name == controller)
        values = cls.load_config().values
        table = dict(values.get(cls.learn_table) or {})
        if action in table:
            table[action] = ""
            values[cls.learn_table] = table
            cls.save(values)
            drv = self.controllers.get(controller)
            if drv is not None:
                drv.cfg[cls.learn_table] = table

    def learned(self, drv: Controller, spec: str) -> bool:
        """A driver got a message while learning: bind it (in the driver's settings). -> whether it was taken."""
        if not self.learning or self.learning[0] != drv.name:
            return False
        action = self.learning[1]
        cls = type(drv)
        table = cls.learn_table
        values = cls.load_config().values
        norm = lambda x: (x or "").replace(" ", "").lower()  # noqa: E731
        mapping = {k: ("" if norm(v) == norm(spec) else v) for k, v in values[table].items()}  # (one control, one job)
        mapping[action] = spec
        values[table] = mapping
        cls.save(values)
        drv.cfg[table] = mapping
        self.learning = None
        self.message = f"{action}: {spec}"
        return True

    # ------------------------------------------------------------ for the page
    def status(self) -> dict:
        from ..midi import list_ports

        try:
            ports = list_ports()
        except Exception as e:
            ports = {"inputs": [], "outputs": [], "error": str(e)}
        return {"controllers": [{"name": c.name, "title": c.title, "description": c.description,
                                 "state": self.state.get(c.name, "not looked for yet"),
                                 "connected": c.name in self.controllers,
                                 "detail": (self.controllers[c.name].status() if c.name in self.controllers else ""),
                                 "learn": c.learn_actions() if c.learn_table else [],
                                 "bound": (c.load_config().values.get(c.learn_table) or {}) if c.learn_table else {}}
                                for c in controller_classes()],
                "ports": ports, "learning": list(self.learning) if self.learning else None,
                "recent": [{"t": t, "controller": c, "message": m, "did": d} for t, c, m, d in self.recent],
                "active": self.choices.active, "bank": self.bank, "message": self.message}


def _has(d: dict, path: str) -> bool:
    *head, last = path.split(".")
    for k in head:
        d = d.get(k) if isinstance(d, dict) else None
    return isinstance(d, dict) and last in d


def _short(name: str) -> str:
    import re

    return re.sub(r"^\s*DRUMS\s+kit\s+", "", name or "", flags=re.I)[:16]
