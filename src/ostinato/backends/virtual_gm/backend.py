"""The virtual device as a backend (ostinato.backends.base.Backend): its capabilities, over the link to its process.

A player of Ostinato's sequence: the session writes the sequence to it over the live link (the patterns with the
grooves applied, the sounds, the mix, the tempo), and it plays them. It keeps nothing of its own (no file, nothing to
read back): it starts empty and is given the sequence when it connects. Here is a mirror of what it was given, kept by
the replies to our own requests. It takes any number of tracks (flexible_tracks: the session gives it their kinds,
set_track_kinds), each on a channel of an output port (player.routes); its limits are Ostinato's own
(model.ostinato_limits: model.MAX_STEPS steps, the step lengths model.GRIDS).
"""
from __future__ import annotations

import difflib
import logging
import re
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable

from ...config import backend_dir
from ...midi import Transport
from ...model import DeviceEvent, MixValue, Sequence, TrackInfo, WriteLimits, WriteReport, ostinato_limits
from ...music import fit as FIT
from ...setup import Setup
from ...states import seq_from_dict, seq_to_dict
from ..base import Backend
from ...music import scales as SC
from . import drummaps as DM
from . import gm
from .link import PlayerGone, PlayerLink

log = logging.getLogger("ostinato.virtual")

NOT_OPEN = "No device connected. Plug one in by USB, or use the virtual device (ostinato_use_virtual_device)."


class DeviceSetup(Setup):
    name = "device"
    folder = "virtual_gm"
    defaults_dir = Path(__file__).resolve().parent / "defaults"

    @classmethod
    def check(cls, cfg: dict, notes: list[str]) -> dict:
        cfg["output"] = cfg["output"].strip() or "auto"
        for k, ok in (("sound", ("general midi", "external")), ("clock", ("internal", "external"))):
            if cfg[k] not in ok:
                notes.append(f"{k}: one of {', '.join(ok)}; using {ok[0]}")
                cfg[k] = ok[0]
        if not isinstance(cfg["drum_channel"], int) or not 1 <= cfg["drum_channel"] <= 16:
            notes.append("drum_channel: a channel is 1-16; using 10")
            cfg["drum_channel"] = 10
        cfg["more_outputs"] = [x.strip() for x in cfg["more_outputs"] if isinstance(x, str) and x.strip()]
        keys = DM.check(cfg["drum_keys"], notes)
        cfg["drum_keys"] = DM.as_setting(keys)
        cfg["drum_preset"] = DM.which(keys, cfg["drum_preset"])  # (the preset they come from: its labels, pads)
        if not 0 <= cfg["latency_ms"] <= 500:
            notes.append("latency_ms: 0-500")
            cfg["latency_ms"] = max(0, min(500, int(cfg["latency_ms"])))
        cfg["latency_ms"] = int(cfg["latency_ms"])
        cfg["clock_input"] = cfg["clock_input"].strip()
        if cfg["sound"] == "external" and cfg["output"] == "auto":
            notes.append("output: an external sound needs its MIDI port (auto is General MIDI's)")
        if cfg["clock"] == "external" and not cfg["clock_input"]:
            notes.append("clock_input: an external clock needs its MIDI input")
        return cfg

    @classmethod
    def load_config(cls, override: dict | None = None):
        cls._migrate()
        return super().load_config(override)

    @classmethod
    def _migrate(cls) -> None:
        """An older drum map (voice -> note) in the user's file becomes the drum keys (note -> voice); the channels of
        the four tracks of before, the drum channel (track 4's)."""
        import json

        path = cls.user_path()
        try:
            d = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if isinstance(d, dict) and isinstance(d.get("channels"), dict):
            ch = d.pop("channels").get("track_4")
            d.pop("_channels", None)
            if "drum_channel" not in d and isinstance(ch, int):
                d["drum_channel"] = ch
            if "drum_map" not in d:
                try:
                    path.write_text(json.dumps(d, indent=2) + "\n", encoding="utf-8")
                except OSError as e:
                    log.warning("%s: %s", path, e)
                return
        if not isinstance(d, dict) or "drum_map" not in d:
            return
        old = d.pop("drum_map")
        d.pop("_drum_map", None)
        if "drum_keys" not in d and isinstance(old, dict):
            keys: dict[int, str] = {}
            for v, n in sorted(old.items(), key=lambda x: gm.NOTES.get(x[0], 999)):
                if v in gm.NOTES and isinstance(n, int) and 0 <= n <= 127 and n not in keys:
                    keys[n] = v
            d["drum_keys"] = DM.as_setting(keys)
        try:
            path.write_text(json.dumps(d, indent=2) + "\n", encoding="utf-8")
        except OSError as e:
            log.warning("%s: %s", path, e)

    @classmethod
    def describe(cls) -> dict:
        """With the choices there are now: this computer's MIDI ports; the drum maps' presets and voices."""
        from ...midi import base_name, list_ports

        d = super().describe()
        try:
            found = list_ports()
            ports, ins = [base_name(n) for n in found["outputs"]], [base_name(n) for n in found["inputs"]]
        except Exception as e:
            log.info("listing the MIDI ports: %s", e)
            ports, ins = [], []
        choices = d["schema"]["_ui"]["choices"]
        choices["output"] = list(dict.fromkeys(["auto", "none", *ports, d["values"]["output"]]))
        choices["more_outputs"] = list(dict.fromkeys([*ports, *d["values"]["more_outputs"]]))
        choices["clock_input"] = list(dict.fromkeys(["", *ins, d["values"]["clock_input"]]))
        ui = d["schema"]["_ui"]
        ui["presets"] = {"drum_keys": {name: {"keys": DM.as_setting(p["keys"]),
                                              "labels": {str(n): x for n, x in p["labels"].items()},
                                              "pads": list(p["pads"]), "cols": p["cols"]}
                                       for name, p in DM.presets().items()}}
        ui["voices"] = {"drum_keys": [v for _, v in sorted(gm.DRUMS.items())]}
        d["notes"] = d["notes"] + [f"drum map presets: {p}" for p in DM.load()[1]]
        return d


def drum_map(preset: str | None = None, assign: dict | None = None) -> str:
    """Read or change the drum keys of the settings: load a preset, then give keys their voices.
    -> the map in words (and what could not be done)."""
    c = DeviceSetup.load_config().values
    base = c["drum_preset"]
    keys = {int(n): v for n, v in c["drum_keys"].items()}
    notes: list[str] = []
    ps = DM.presets()
    if preset:
        want = preset.strip().lower()
        name = next((p for p in ps if p.lower() == want), None) or \
            next((p for p in ps if want in p.lower()), None)
        if name is None:
            raise ValueError(f"no preset {preset!r} (presets: {', '.join(ps)})")
        base, keys = name, dict(ps[name]["keys"])
    labels = ps.get(base, {}).get("labels", {})
    for spec, voice in (assign or {}).items():
        try:
            n = DM.parse_key(spec, labels)
            v = DM.parse_voice(voice) if voice and str(voice).strip() not in ("-", "—", "none", "off") else None
        except ValueError as e:
            notes.append(str(e))
            continue
        keys = {k: x for k, x in keys.items() if k != n and x != v}  # (a voice on one key at most)
        if v:
            keys[n] = v
    if preset or assign:
        conf = DeviceSetup.save({**c, "drum_keys": DM.as_setting(keys), "drum_preset": base})
        notes += conf.notes
        c = conf.values
        base, keys = c["drum_preset"], {int(n): v for n, v in c["drum_keys"].items()}
    p = ps.get(base, {})
    shown = sorted(set(keys) | set(p.get("labels", {})))
    name = lambda n: f"{SC.note_name(n)} ({n})"
    lines = [f"Drum keys from preset {base!r}" + (", changed" if DM.edited(keys, base) else "")
             + f": {len(keys)} of {len(gm.DRUMS)} drum voices on keys (a voice on no key is not played)."]
    for n in shown:
        lab = p.get("labels", {}).get(n)
        lines.append(f"  {name(n)}" + (f" {lab}" if lab else "") + f": {keys.get(n, '-')}")
    if c["sound"] != "external":
        lines.append("(The drum keys are used with an external sound; the sound is General MIDI now.)")
    return "\n".join(lines + [f"Note: {x}" for x in notes])


def player_config(c: dict) -> dict:
    """The settings, as the player takes them."""
    return {"output": c["output"], "outputs": list(c["more_outputs"]), "sound": c["sound"],
            "drum_channel": c["drum_channel"] - 1, "mix_cc": c["mix_cc"],
            "drum_map": DM.to_player({int(n): v for n, v in c["drum_keys"].items()}),
            "clock": c["clock"], "clock_input": c["clock_input"], "latency_ms": c["latency_ms"]}


def _norm(s: str) -> str:
    return re.sub(r"[\s_\-/.()]", "", s.upper())


class _Device:
    """The mirror, and the requests that change the device."""

    def __init__(self):
        self.lock = threading.RLock()
        self.link: PlayerLink | None = None
        self.state: dict | None = None  # the player's state (project, playing, output ...)
        self.listeners: list[Callable[[DeviceEvent], None]] = []
        self.wanted = False
        self._seqs: dict[int, Sequence] = {}
        self.cue: dict | None = None  # a sequence switch on its way: {"at" (beat), "in_s", "since"}

    def emit(self, ev: DeviceEvent) -> None:
        for fn in list(self.listeners):
            fn(ev)

    # ---- life
    def open(self) -> None:
        with self.lock:
            self.wanted = True
            if self.link is not None and not self.link.ended:
                self.sync_output()
                return
            conf = DeviceSetup.load_config().values
            link = PlayerLink(None, conf["output"], self._on_event, lambda: self._on_end(link))  # (no memory)
            try:
                link.request("state", timeout=30)
                st = link.request("config", **player_config(conf))
            except Exception:
                link.close()
                raise
            self.link = link
            self._take(st)
        if st.get("warning"):
            self.emit(DeviceEvent("connection", None, st["warning"]))
        self.emit(DeviceEvent("connection", None, "ready"))  # (empty: the session gives it Ostinato's sequence)

    def close(self) -> None:
        with self.lock:
            self.wanted = False
            link, self.link = self.link, None
        if link is not None:
            link.close()

    def _on_event(self, d: dict) -> None:
        if d["event"] == "transport":  # (the external clock started or stopped it)
            with self.lock:
                if self.state is not None:
                    self.state["playing"] = bool(d.get("playing"))
            self.emit(DeviceEvent("transport", None, d.get("text", ""), d))
            return
        if d["event"] in ("cued", "switched"):  # (a sequence switch: on its way, done; no lock: a request may wait)
            self.cue = ({"at": d.get("at"), "in_s": d.get("in_s"), "since": time.monotonic()}
                        if d["event"] == "cued" else None)
            if d["event"] == "switched":
                self.emit(DeviceEvent("switched", None, "the next sequence plays", d))
            return
        if d["event"] == "clock":  # (its tempo)
            with self.lock:
                if self.state is not None and self.state.get("clock"):
                    self.state["clock"]["tempo"] = d.get("tempo")
            return
        self.emit(DeviceEvent("connection", None, d.get("text") or d["event"]))

    def _on_end(self, link) -> None:
        with self.lock:
            if self.link is not link:
                return
            self.link = None
            if self.state is not None:
                self.state["playing"] = False
        self.emit(DeviceEvent("connection", None, "the virtual device's process ended"))

    @property
    def connected(self) -> bool:
        link = self.link
        return link is not None and not link.ended

    # ---- requests
    def _take(self, st: dict) -> None:
        self.state = {k: st.get(k) for k in ("project", "playing", "output", "output_error", "warning", "sound",
                                              "mix_cc", "routes", "outputs", "clock", "solo")}
        self._seqs.clear()

    @property
    def external(self) -> bool:
        return bool(self.state and self.state.get("sound") == "external")

    @property
    def mix_off(self) -> str | None:
        """Why level and pan are not used (an external sound without mix_cc), else None."""
        if self.external and not self.state.get("mix_cc"):
            return "level and pan are the instrument's own (Settings, virtual device: mix cc is off)"
        return None

    @property
    def follows(self) -> bool:
        return bool(self.state and (self.state.get("clock") or {}).get("mode") == "external")

    def rq(self, cmd: str, **args) -> dict:
        link = self.link
        if link is None:
            raise PlayerGone("the virtual device is not running (ostinato_connect starts it again)")
        return link.request(cmd, **args)

    def track(self, track: int) -> dict:
        if self.state is None:
            raise ValueError(NOT_OPEN)
        n = len(self.state["project"]["tracks"])
        if not 1 <= track <= n:
            raise ValueError(f"track must be 1..{n}")
        return self.state["project"]["tracks"][track - 1]

    def kinds(self) -> list[str]:
        return [x["kind"] for x in self.state["project"]["tracks"]] if self.state else []

    def is_drums(self, track: int) -> bool:
        k = self.kinds()
        return 1 <= track <= len(k) and k[track - 1] == "drums"

    def set_kinds(self, kinds: list[str]) -> None:
        with self.lock:
            if kinds == self.kinds():
                return
            self._take(self.rq("tracks", kinds=list(kinds)))

    def set_track(self, track: int, **values) -> dict:
        self.track(track)
        with self.lock:
            x = self.rq("track", track=track - 1, **values)["track"]
            self.state["project"]["tracks"][track - 1] = x
            return x

    def seq(self, track: int) -> Sequence:
        with self.lock:
            x = self.track(track)
            if track not in self._seqs:
                self._seqs[track] = seq_from_dict(x["seq"])
            return self._seqs[track].copy()

    def set_seq(self, track: int, seq: Sequence) -> None:
        with self.lock:
            x = self.rq("pattern", track=track - 1, seq=seq_to_dict(seq))["track"]
            self.state["project"]["tracks"][track - 1] = x
            self._seqs.pop(track, None)

    @contextmanager
    def held(self, at: str, bar: float, tracks: list[int] | None = None):
        """While playing: what is written inside (patterns, sounds, mix, tempo, tracks) is heard from the switch on
        (at: "pattern" / "bar" / "beat" / "now"; tracks: only these switch, at the end of their own patterns, and
        start from there; None: all); the mirror has it at once. -> yields whether it is held."""
        held = bool(self.rq("hold", **({} if tracks is None else {"tracks": list(tracks)}))["held"])  # (not under the lock: the player's events come meanwhile)
        try:
            yield held
        finally:
            if held:
                r = self.rq("release", at=at, bar=bar)
                if r.get("at") is not None:
                    self.cue = {"at": r["at"], "in_s": r.get("in_s"), "since": time.monotonic()}

    def set_tempo(self, bpm: float) -> float:
        with self.lock:
            v = self.rq("tempo", tempo=bpm)["tempo"]
            self.state["project"]["tempo"] = v
            return v

    def sync_output(self) -> None:
        """The sound and clock of the settings, if they were changed there."""
        with self.lock:
            self._take(self.rq("config", **player_config(DeviceSetup.load_config().values)))

    def audition(self, note: int, channel: int, velocity: int = 100) -> str | None:
        """One note to listen to (channel 1-16). -> the output it was played on."""
        with self.lock:
            self.sync_output()
            return self.rq("note", note=int(note), channel=int(channel) - 1, velocity=int(velocity)).get("output")

    def play(self, on: bool) -> bool:
        with self.lock:
            if on:
                self.sync_output()
            self._take(self.rq("play" if on else "stop"))
            return self.state["playing"]


class _Part:
    def __init__(self, dev: _Device):
        self.dev = dev


# ---------------------------------------------------------------------- capabilities

class _Connection(_Part):
    def connect(self, port_hint: str | None = None) -> str:
        try:
            self.dev.open()
        except (OSError, ValueError) as e:
            return f"The virtual device could not be started: {e}"
        return "Using the virtual device.\n\n" + self.overview()

    def disconnect(self) -> str:
        self.dev.close()
        return "The virtual device is closed; its patterns are kept."

    def status(self) -> dict[str, Any]:
        d = self.dev
        st = d.state or {}
        out = st.get("output")
        firmware = ("External sound" if d.external else VirtualBackend.firmware) +             (", external clock" if d.follows else "")
        return {"connected": d.connected, "port": out or "no sound output", "firmware": firmware,
                "sync": "ready" if d.connected else "the virtual device's process ended" if d.wanted
                else "not started", "output_error": st.get("output_error")}

    def overview(self) -> str:
        d = self.dev
        if d.state is None:
            return NOT_OPEN
        with d.lock:
            p = d.state["project"]
            clock = d.state.get("clock") or {}
            out = d.state["output"]
            if d.external:
                lines = [f"External sound through {out}: notes only, each track on its channel; the sounds are "
                         "chosen on the instrument" if out else
                         "External sound, but no MIDI output chosen: it plays silently. Settings, virtual device: output."]
            else:
                lines = [("Sounds through " + out) if out else "No General MIDI synth found (or output none): it "
                         "plays silently. Settings, virtual device: output."]
            if d.follows:
                tempo = f"tempo {clock['tempo']:g} BPM" if clock.get("tempo") else "tempo of the clock"
                lines.append(f"Follows the external clock of {clock.get('input') or '(no input)'} ({tempo}), "
                             f"{'playing' if d.state['playing'] else 'stopped'}: started and stopped there")
            else:
                lines.append(f"Tempo {p['tempo']:g} BPM, {'playing' if d.state['playing'] else 'stopped'}")
            if d.state.get("output_error"):
                lines.append(f"Output: {d.state['output_error']}")
            if clock.get("error"):
                lines.append(f"Clock: {clock['error']}")
            for t in range(1, len(p["tracks"]) + 1):
                x, seq = p["tracks"][t - 1], d.seq(t)
                mix = "level and pan on the instrument" if d.mix_off else                     f"level {_level(x['level']).text}, pan {_pan(x['pan']).text}"
                lines.append(f"Track {t} ({seq.kind}): {_instrument(x, t, d)}; {seq.grid.steps} steps of {seq.grid.name}, "
                             f"{len(seq.sounding())} notes/hits; {mix}" + (" (muted)" if x["muted"] else ""))
            if not d.connected:
                lines.append("(Not running: the last known state; ostinato_connect starts it again.)")
            return "\n".join(lines)

    def not_ready(self) -> str | None:
        d = self.dev
        if d.state is None:
            return NOT_OPEN
        if not d.connected:
            return "The virtual device is not running: ostinato_connect starts it again."
        return None



def _instrument(x: dict, track: int, dev: "_Device | None" = None) -> str:
    drums = x.get("kind") == "drums"
    if dev is not None and dev.external:
        routes = (dev.state or {}).get("routes") or []  # (the player's, 0-based: not the file again)
        port, ch = routes[track - 1] if track <= len(routes) else (0, 0)
        return f"{'DRUMS ' if drums else ''}external, channel {ch + 1}" + (f", output {port + 1}" if port else "")
    if drums:
        name = next((n for p, n in gm.KITS if p == x["program"]), f"{x['program']}")
        return f"DRUMS kit {name}"
    return gm.SOUNDS[x["program"]][1]


class _Tracks(_Part):
    def list_tracks(self) -> list[TrackInfo]:
        d = self.dev
        if d.state is None:
            return []
        return [TrackInfo(t, f"Track {t}", d.track(t)["kind"], _instrument(d.track(t), t, d))
                for t in range(1, len(d.kinds()) + 1)]


class _Writer(_Part):
    def limits(self, track: int) -> WriteLimits:
        drum = self.dev.is_drums(track)
        return ostinato_limits(drum, dict(gm.DRUMS) if drum else None)  # (Ostinato's own: it plays any sequence)

    def write(self, track: int, seq: Sequence, label: str = "") -> WriteReport:
        old = self.dev.seq(track)
        new, notes = FIT.fit(seq, self.limits(track), self.dev.is_drums(track))
        rep = WriteReport(FIT.changed(old, new), notes, length_changed=new.grid.steps != old.grid.steps,
                          grid_changed=new.grid.step != old.grid.step)
        if new != old:
            self.dev.set_seq(track, new)
        return rep


class _Instruments(_Part):
    def instrument(self, track: int) -> str | None:
        return _instrument(self.dev.track(track), track, self.dev)


class _Sounds(_Part):
    def fixed(self, track: int) -> str | None:
        """Why the sound cannot be chosen here now (an external sound), else None."""
        return "the sound is chosen on the external instrument" if self.dev.external else None

    def sounds(self, track: int) -> list[tuple[str, str]]:
        return self.sounds_of_kind("drums" if self.dev.is_drums(track) else "melodic")

    @staticmethod
    def sounds_of_kind(kind: str) -> list[tuple[str, str]]:
        return [("KIT", n) for _, n in gm.KITS] if kind == "drums" else list(gm.SOUNDS)

    def set_sound(self, track: int, name: str, group: str | None = None) -> str:
        if self.dev.external:
            raise ValueError("the sound is external: it is chosen on the instrument (a DAW's track, an MPC's "
                             "program...), not here; the virtual device's settings switch to General MIDI")
        choices = self.sounds(track)
        drums = self.dev.is_drums(track)
        name = re.sub(r"^\s*DRUMS\s+kit\s+", "", name, flags=re.I) if drums else name
        key, g = _norm(name), _norm(group) if group else None
        hits = [i for i, (gr, n) in enumerate(choices)
                if (g is None or _norm(gr) == g) and key in (_norm(n), _norm(gr + n))]
        if not hits:
            names = {_norm(n): n for _, n in choices}
            close = difflib.get_close_matches(key, names, 5, 0.6)
            raise ValueError(f"no sound {name!r}" + (f" in {group}" if group else "") + " on this track"
                             + (f"; did you mean: {', '.join(names[c] for c in close)}?" if close else
                                " (ostinato_instruments lists them)"))
        program = gm.KITS[hits[0]][0] if drums else hits[0]
        return _instrument(self.dev.set_track(track, program=program), track)


def _level(v: int, inactive: str | None = None) -> MixValue:
    from .player import LEVEL_0DB

    return MixValue(v, 0, 127, "OFF" if v <= 0 else f"{(v - LEVEL_0DB) * 0.5:.1f}dB", LEVEL_0DB, 0.5, inactive)


def _pan(v: int, inactive: str | None = None) -> MixValue:
    return MixValue(v, -100, 100, "C" if v == 0 else f"L{-v}" if v < 0 else f"R{v}", inactive=inactive)


class _Mixer(_Part):
    def muted(self, track: int) -> bool:
        return bool(self.dev.track(track)["muted"])

    def set_muted(self, track: int, muted: bool) -> bool:
        return bool(self.dev.set_track(track, muted=bool(muted))["muted"])

    def soloed(self) -> set[int]:
        return set((self.dev.state or {}).get("solo") or [])

    def set_soloed(self, tracks: set[int]) -> set[int]:
        for t in tracks:
            self.dev.track(t)
        with self.dev.lock:
            self.dev._take(self.dev.rq("solo", tracks=sorted(tracks)))
        return self.soloed()

    def level(self, track: int) -> MixValue:
        return _level(self.dev.track(track)["level"], self.dev.mix_off)

    def set_level(self, track: int, value: int) -> MixValue:
        self._refuse()
        return _level(self.dev.set_track(track, level=int(value))["level"])

    def pan(self, track: int) -> MixValue | None:
        return _pan(self.dev.track(track)["pan"], self.dev.mix_off)

    def set_pan(self, track: int, value: int) -> MixValue:
        self._refuse()
        return _pan(self.dev.set_track(track, pan=int(value))["pan"])

    def _refuse(self) -> None:
        if self.dev.mix_off:
            raise ValueError(f"not sent: {self.dev.mix_off}")


class _Tempo(_Part):
    def tempo(self) -> float | None:
        if not self.dev.state:
            return None
        if self.dev.follows:
            v = (self.dev.state.get("clock") or {}).get("tempo")
            return float(v) if v else None
        return float(self.dev.state["project"]["tempo"])

    def time_signature(self) -> tuple[int, int]:
        return (4, 4)

    def tempo_range(self) -> tuple[float, float, float] | None:
        from .player import TEMPO_RANGE

        return (*TEMPO_RANGE, 1.0)

    def set_tempo(self, bpm: float) -> float:
        return float(self.dev.set_tempo(bpm))

    def tempo_note(self) -> str | None:
        return "the external clock's tempo (set it there)" if self.dev.follows else None


class _Transport(_Part):
    def available(self) -> bool:
        return True

    def playing(self, fresh: bool = False) -> bool | None:
        return bool(self.dev.state and self.dev.connected and self.dev.state["playing"])

    def set_playing(self, how: str) -> bool:
        return self.dev.play(how == "play" or (how == "toggle" and not self.playing()))

    def details(self) -> dict:
        st = self.dev.state or {}
        return {"playing": self.playing(), "output": st.get("output"), "clock": st.get("clock")}


class _Changes(_Part):
    def subscribe(self, fn: Callable[[DeviceEvent], None]) -> None:
        self.dev.listeners.append(fn)


# ---------------------------------------------------------------------- the backend

class VirtualBackend(Backend):
    name = "virtual_gm"
    title = "Virtual device"
    firmware = "General MIDI"
    virtual = True
    instructions = """\
The virtual device is in use: no hardware, this computer plays it with General MIDI sounds (or, set to an external
sound, sends the notes to an instrument of the user's: a DAW, a sampler, a synth). It plays Ostinato's sequence
as it is: any number of tracks (melodic or drums, as Ostinato's sequence has them), every pattern up to 1024 steps on
a grid (1/16 by default), a step up to 4 notes started together (16 drum hits)."""
    flexible_tracks = True  # (it takes the sequence's tracks: set_track_kinds)

    def __init__(self):
        d = self.dev = _Device()
        self.connection = _Connection(d)
        self.tracks = _Tracks(d)
        self.writer = _Writer(d)
        self.instruments = _Instruments(d)
        self.sounds = _Sounds(d)
        self.mixer = _Mixer(d)
        self.tempo = self.tempo_control = _Tempo(d)
        self.transport = _Transport(d)
        self.changes = _Changes(d)

    def start(self, port_hint: str | None, transport_factory: Callable[[], Transport] | None = None) -> None:
        self.dev.open()

    def stop(self) -> None:
        self.dev.close()

    def setups(self) -> list:
        return [DeviceSetup]

    def held(self, at: str, bar: float, tracks: list[int] | None = None):
        """A switch (of a scene; of some tracks, its own numbers): what is written inside is heard from the switch on
        (see _Device.held)."""
        return self.dev.held(at, bar, tracks)

    def position(self) -> dict | None:
        """Where it plays now (see the player's cmd_position), with "at": time.monotonic() of the answer; None:
        not playing (or not running)."""
        if not self.dev.connected:
            return None
        p = self.dev.rq("position")
        return {**p, "at": time.monotonic()} if p.get("playing") else None

    def cue(self) -> dict | None:
        """A sequence switch on its way: {"at": beat, "in_s": seconds from "since"}, else None."""
        return self.dev.cue

    def set_track_kinds(self, kinds: list[str]) -> None:
        """Its tracks: as many, and of the kinds, as Ostinato's sequence has (track 1 first)."""
        self.dev.set_kinds(kinds)

    def audition(self, note: int, channel: int, velocity: int = 100) -> str | None:
        """A note to listen to, e.g. from the drum map in the settings."""
        return self.dev.audition(note, channel, velocity)

    def drum_lanes(self, track: int) -> list[dict] | None:
        """With an external sound, the drum track's sounds as the drum map has them: [{pitch (the voice's General
        MIDI note, as the patterns hold it), name, key (the note sent), label (the key's pad or slot name)}], in key
        order. None: no drum map in use (General MIDI sound, or not the drum track)."""
        if not self.dev.is_drums(track) or not self.dev.external:
            return None
        c = DeviceSetup.load_config().values
        labels = DM.presets().get(c["drum_preset"], {}).get("labels", {})
        return [{"pitch": gm.NOTES[v], "name": v, "key": int(n), "label": labels.get(int(n))}
                for n, v in sorted(c["drum_keys"].items(), key=lambda kv: int(kv[0]))]

    def extra_tools(self) -> list[tuple[Callable, dict]]:
        import anyio
        from mcp.types import ToolAnnotations

        backend = self

        async def ostinato_drum_map(preset: str | None = None, assign: dict[str, str] | None = None) -> str:
            """The virtual device's drum keys for an external sound (a DAW's drum rack or sampler, an MPC): which drum
            voice of the drum track each key (MIDI note) of the instrument plays. Without arguments: the map.
            preset: load one first: "General MIDI", "MPC classic (bank A)", "MPC chromatic C1 (bank A)", "Live
            Impulse (C3-C4)" (its 8 slots start empty: ask the user what each slot holds).
            assign: {key: voice}; key = a MIDI note (36), a note name (C2; 60 = C4, Ableton calls it C3) or a key's
            name in the preset ("A01", "Slot 1"); voice = a drum voice ("KICK", "muted conga", "hi-hat") or "" to
            leave the key empty. A voice is on one key at most. Saved in the settings and used at once."""
            def run():
                text = drum_map(preset, assign)
                if (preset or assign) and backend.dev.connected:
                    backend.dev.sync_output()
                    backend.dev.emit(DeviceEvent("parameter", None, "drum keys set"))
                return text
            try:
                return await anyio.to_thread.run_sync(run)
            except ValueError as e:
                return f"Not changed: {e}"

        return [(ostinato_drum_map, {"name": "ostinato_drum_map", "annotations": ToolAnnotations(
            readOnlyHint=False, destructiveHint=False, idempotentHint=True, openWorldHint=False)})]

    def setup_changed(self, cls) -> None:
        """The settings were saved: the sound and clock from now on."""
        if cls is DeviceSetup and self.dev.connected:
            self.dev.sync_output()
            self.dev.emit(DeviceEvent("parameter", None, "settings applied"))
