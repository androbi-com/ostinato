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
from pathlib import Path

from ..config import config_dir
from .base import Controller, TrackView, View, cc_text
from .params import Param, describe, get_path, layout, set_path

log = logging.getLogger("ostinato.surfaces")

SCAN_S = 2.0  # how often the ports are looked at
SLOW_S = 0.15  # a controller's action or showing slower than this is logged
REFRESH_S = 0.5  # how often the controllers are shown the state (changes made elsewhere: the page, Claude)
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
            fn, args = item
            t0 = time.monotonic()
            try:
                fn(*args)
            except Exception as e:
                log.exception("controller action")
                self.message = str(e)
            t1 = time.monotonic()
            if self._q.empty():
                self._show()
            t2 = time.monotonic()
            if t2 - t0 > SLOW_S:  # (to find what makes a controller slow)
                log.warning("controllers: %s took %.0f ms, showing %.0f ms (%d waiting)",
                            getattr(fn, "__name__", fn), (t1 - t0) * 1000, (t2 - t1) * 1000, self._q.qsize())

    def call(self, fn, *args) -> None:
        """Run fn(*args) on the hub's thread (one thing after the other; the controllers are shown the result)."""
        self._q.put((fn, args))

    def _scan_loop(self) -> None:
        last = 0.0
        while not self._stop.is_set():
            now = time.monotonic()
            if now - last >= SCAN_S:
                last = now
                try:
                    self.scan()
                except Exception:
                    log.exception("looking for controllers")
            if self._q.empty() and self.controllers:
                self.call(lambda: None)  # (shown again: changes made elsewhere)
            self._stop.wait(REFRESH_S)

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
                    self.message, s.project.scene_names()[:SCENES], s.project.scene, cued["name"] if cued else None)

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
