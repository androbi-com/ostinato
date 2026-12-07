"""The virtual device itself: its memory (patterns, sounds, mix, tempo), its clock and its MIDI output. A process of
its own: the device server draws staffs and generates while it plays, and would make the clock uneven (measured: notes
up to 46 ms late in the same process).

    ostinato virtual-player <project file> [--output auto|none|<part of a MIDI port's name>]

It plays any number of tracks (1..model.MAX_TRACKS, melodic or drums: cmd "tracks"), each on a MIDI channel of an
output port (routes): the melodic tracks on the channels other than the drum channel, the drum tracks on the drum
channel, 16 channels to a port; more tracks than that go to the next port of the settings (outputs), and past the
last one share channels from the first port on. Its sound is General MIDI (program changes, the drums on channel 10),
or external: notes only, the drums on the drum channel of the settings through a drum map, for a DAW, a sampler or a
synth. Its clock is its own, or external: it follows
the MIDI clock, start, stop, continue and song position of an input port.

It talks JSON lines: requests on stdin {"id": n, "cmd": "...", ...}, replies on stdout {"id": n, "ok": true, ...} or
{"id": n, "error": text}, and, unasked, {"event": "..."}. The end of stdin (the device server ended, also when it was
killed) ends it: notes off, project saved.

Sequencer (no I/O, no real time: tests run it with their own clock) is driven by Player's clock thread.
"""
from __future__ import annotations

import heapq
import itertools
import json
import logging
import math
import re
import signal
import sys
import threading
import time
from collections import deque
from fractions import Fraction
from pathlib import Path
from typing import Callable

from ...model import Grid, Sequence
from ...states import seq_from_dict, seq_to_dict

log = logging.getLogger("ostinato.virtual")

from ...model import MAX_STEPS, MAX_TRACKS  # (Ostinato's: the player plays any sequence of Ostinato's)
DRUM_CHANNEL = 9  # General MIDI's drums (0-based)
MAX_OUTPUTS = 15  # more output ports than the first
TEMPO_RANGE = (40.0, 240.0)
LEVEL_0DB = 112  # level 0..127 in half dB steps, as SLOOP's; 0: off
VELOCITY = 100  # of a note that has none
LEVEL_SCALE = {"ghost": 0.45, "soft": 0.7, "normal": 1.0, "hard": 1.25}
ACCENT_SCALE = 1.2
GATE = 0.95  # of a note's length
SLIDE_OVERLAP = 0.03  # beats a slid note reaches into the next one
IDLE_CLOSE_S = 3.0  # the MIDI output is given back this long after the stop (the notes ring out until then)
SAVE_AFTER_S = 1.0
# the synths "auto" may use: never another instrument's port that happens to be there
SYNTHS = re.compile(r"gs wavetable|fluid\s*synth|timidity|general midi", re.I)
PPQN = 24  # MIDI clocks per beat
CLOCK_LOST_S = 1.0  # no clock this long while playing: stopped
LATENCY_MAX_MS = 500
AUDITION_S = 0.5  # how long a note listened to sounds


def default_config(output: str = "auto") -> dict:
    return {"output": output, "outputs": [], "sound": "general midi", "drum_channel": DRUM_CHANNEL, "mix_cc": False,
            "drum_map": {}, "clock": "internal", "clock_input": "", "latency_ms": 0}


def check_config(d: dict, base: dict | None = None) -> dict:
    """A configuration (any of its keys, the rest from `base`) -> the whole one, or ValueError.
    outputs: the output ports after the first (for more tracks than 16 channels hold); drum_channel: 0-based (an
    external sound's; General MIDI's is 9); drum_map: {played note: sent note, -1: not sent}."""
    c = dict(base or default_config())
    for k, v in d.items():
        if k in ("cmd", "id"):
            continue
        if k not in c:
            raise ValueError(f"no setting {k!r}")
        c[k] = v
    c["output"] = str(c["output"]).strip() or "auto"
    c["clock_input"] = str(c["clock_input"]).strip()
    if c["sound"] not in ("general midi", "external"):
        raise ValueError(f"sound is general midi or external, not {c['sound']!r}")
    if c["clock"] not in ("internal", "external"):
        raise ValueError(f"clock is internal or external, not {c['clock']!r}")
    if not isinstance(c["outputs"], (list, tuple)) or not all(isinstance(x, str) for x in c["outputs"]):
        raise ValueError("outputs: a list of MIDI ports")
    c["outputs"] = [x.strip() for x in c["outputs"] if x.strip()][:MAX_OUTPUTS]
    c["drum_channel"] = _int(c["drum_channel"], 0, 15)
    if not isinstance(c["drum_map"], dict):
        raise ValueError("drum_map: {note: note}")
    c["drum_map"] = {_int(int(k), 0, 127): _int(v, -1, 127) for k, v in c["drum_map"].items()}
    c["mix_cc"] = bool(c["mix_cc"])
    c["latency_ms"] = _int(c["latency_ms"], 0, LATENCY_MAX_MS)
    return c


def level_cc(level: int) -> int:
    """Level -> MIDI volume (controller 7; General MIDI: 40 log10(v / 127) dB). 0 dB is 100, General MIDI's usual
    volume; above +4 dB it is at its most."""
    if level <= 0:
        return 0
    db = (level - LEVEL_0DB) * 0.5
    return max(1, min(127, round(100 * 10 ** (db / 40))))


def pan_cc(pan: int) -> int:  # -100..100
    return max(0, min(127, round(64 + pan * 63 / 100)))


# ---------------------------------------------------------------------- the memory

def routes(kinds: list[str], drum_channel: int = DRUM_CHANNEL, ports: int = 1) -> list[tuple[int, int]]:
    """Each track's (output port, channel), 0-based: the melodic tracks on the channels other than the drum channel,
    the drum tracks on the drum channel, one port after another; past the last port, from the first one on again
    (sharing a channel)."""
    mel = [c for c in range(16) if c != drum_channel]
    out, m, d = [], 0, 0
    for k in kinds:
        if k == "drums":
            out.append((d % ports, drum_channel))
            d += 1
        else:
            out.append(((m // len(mel)) % ports, mel[m % len(mel)]))
            m += 1
    return out


def empty_seq(drum: bool) -> Sequence:
    return Sequence("drums" if drum else "melodic", Fraction(4), [], Grid(Fraction(1, 4), 16, "1/16"))


def new_track(kind: str) -> dict:
    """An empty track: a piano, the standard kit."""
    kind = "drums" if kind == "drums" else "melodic"
    return {"kind": kind, "program": 0, "level": LEVEL_0DB, "pan": 0, "muted": False,
            "seq": seq_to_dict(empty_seq(kind == "drums"))}


def new_project(kinds: list[str] | tuple = ("melodic",)) -> dict:
    return {"virtual_gm": 2, "tempo": 120.0, "tracks": [new_track(k) for k in kinds]}


def check_kinds(kinds) -> list[str]:
    if not isinstance(kinds, list) or not 1 <= len(kinds) <= MAX_TRACKS or \
            any(k not in ("melodic", "drums") for k in kinds):
        raise ValueError(f"kinds: 1..{MAX_TRACKS} of melodic / drums")
    return list(kinds)


def _int(v, lo: int, hi: int) -> int:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        raise ValueError(f"not a number: {v!r}")
    return max(lo, min(hi, int(v)))


def check_seq(kind: str, d: dict, track: int = 0) -> Sequence:
    """A pattern as JSON for a track of this kind (track: 0-based, for the message) -> the Sequence, or ValueError
    when the device cannot hold it."""
    try:
        s = seq_from_dict(d)
    except (KeyError, TypeError, AttributeError, ValueError, ZeroDivisionError) as e:
        raise ValueError(f"not a pattern: {e!r}") from e
    if (s.kind == "drums") != (kind == "drums"):
        raise ValueError(f"track {track + 1} is a {'drum' if kind == 'drums' else 'melodic'} track")
    if s.grid is None or not 1 <= s.grid.steps <= MAX_STEPS or s.grid.step <= 0:
        raise ValueError(f"a pattern has 1..{MAX_STEPS} steps")
    if s.length != s.grid.step * s.grid.steps:
        raise ValueError("a pattern's length is its steps")
    for e in s.events:
        if not 0 <= e.start < s.length or e.length <= 0:
            raise ValueError("an event is outside the pattern")
        for n in e.notes:
            if not 0 <= n.pitch <= 127 or not 1 <= n.ratchet <= 8:
                raise ValueError(f"not a note: {n}")
    return s


def load_project(path: Path | None) -> tuple[dict, str | None]:
    """-> (the project, what was wrong with its file). A broken part is replaced by a new one; the broken file is
    kept next to it."""
    p = new_project()
    if path is None or not path.exists():
        return p, None
    wrong = []
    try:
        d = json.loads(path.read_text(encoding="utf-8"))
        if d["virtual_gm"] not in (1, 2):
            raise ValueError("another version's")
        tracks = d["tracks"][:MAX_TRACKS]
        # (version 1: tracks 1-3 melodic, track 4 the drums)
        kinds = [x.get("kind") or ("drums" if d["virtual_gm"] == 1 and t == 3 else "melodic")
                 for t, x in enumerate(tracks)] or ["melodic"]
        p["tracks"] = [new_track(k) for k in kinds]
        for t, x in enumerate(tracks):
            try:
                check_seq(kinds[t], x["seq"], t)
                p["tracks"][t] = {"kind": kinds[t], "program": _int(x["program"], 0, 127),
                                  "level": _int(x["level"], 0, 127), "pan": _int(x["pan"], -100, 100),
                                  "muted": bool(x["muted"]), "seq": x["seq"]}
            except (KeyError, IndexError, TypeError, ValueError, AttributeError) as e:
                wrong.append(f"track {t + 1}: {e!r}")
        p["tempo"] = max(TEMPO_RANGE[0], min(TEMPO_RANGE[1], float(d["tempo"])))
    except (OSError, ValueError, KeyError, TypeError) as e:
        wrong.append(repr(e))
    if not wrong:
        return p, None
    try:
        path.replace(path.with_suffix(".broken.json"))
    except OSError:
        pass
    return p, f"{path.name} could not be read ({'; '.join(wrong)})"


# ---------------------------------------------------------------------- the sequencer

def compile_hits(seq: Sequence) -> list[tuple[float, float, int, int]]:
    """The notes of one turn of the loop: (start in beats within it, length, pitch, velocity), in time order."""
    L = float(seq.length)
    hits = []
    for e in seq.events:
        if e.muted:
            continue
        start, length = float(e.start + e.offset) % L, float(e.length)
        for n in e.notes:
            v = (n.velocity or VELOCITY) * LEVEL_SCALE.get(n.level, 1.0) * (ACCENT_SCALE if e.accent else 1.0)
            vel = max(1, min(127, round(v)))
            part = length / n.ratchet
            for k in range(n.ratchet):
                last = k == n.ratchet - 1
                dur = part + SLIDE_OVERLAP if e.slide and last else part * GATE
                hits.append(((start + k * part) % L, dur, n.pitch, vel))
    return sorted(hits)


class Sequencer:
    """Beats in, MIDI messages out. Every track loops over its own length, counted from its own origin: the start,
    or where the last switch of its sequence was (a scene's switch: every track's, the origin). A pattern changed while
    it plays is heard from here on, in its place."""

    def __init__(self, send: Callable[[int, list[int]], None]):
        self.send = send  # (port, message)
        self.drum_map: dict[int, int] = {}  # (the drum tracks' notes: played -> sent, -1: not sent)
        self.pos = 0.0  # beats played so far (what starts before this is done)
        self.origin = 0.0  # the beat the patterns start from (0, or where a scene was switched)
        self.origins: list[float] = []  # per track: where its pattern starts from (its own switch, else the origin)
        self._due: list = []  # heap: (beat, 0 off / 1 on, order, (port, channel), pitch, velocity or id, length)
        self._on: dict[tuple, int] = {}  # sounding ((port, channel), pitch) -> the id of its note-on
        self._n = itertools.count()
        self.set_tracks(["melodic"], routes(["melodic"]))

    def set_tracks(self, kinds: list[str], route: list[tuple[int, int]]) -> None:
        """The tracks: their kinds and (port, channel); the patterns of tracks that stay are kept (set them again
        where their sound changed)."""
        self.silence()
        n = len(kinds)
        self.drums = [k == "drums" for k in kinds]
        self.routes = [tuple(r) for r in route]
        self.hits = (getattr(self, "hits", []) + [[] for _ in range(n)])[:n]
        self.loop = (getattr(self, "loop", []) + [4.0] * n)[:n]
        self.muted = (getattr(self, "muted", []) + [False] * n)[:n]
        self.solo = {t for t in getattr(self, "solo", set()) if t < n}  # (soloed tracks: only they sound)
        self.origins = (self.origins + [self.origin] * n)[:n]

    def silent(self, t: int) -> bool:
        """Muted, or another track is soloed."""
        return self.muted[t] or (bool(self.solo) and t not in self.solo)

    def set_pattern(self, t: int, seq: Sequence) -> None:
        hits = compile_hits(seq)
        if self.drums[t] and self.drum_map:
            hits = [(b, d, self.drum_map.get(p, p), v) for b, d, p, v in hits if self.drum_map.get(p, p) >= 0]
        self.hits[t] = hits
        self.loop[t] = float(seq.length)

    def rewind(self) -> None:
        self.set_origin(0.0)
        self.seek(0.0)

    def set_origin(self, beat: float, tracks: set[int] | None = None) -> None:
        """The patterns of these tracks (None: all; 0-based) start from this beat."""
        if tracks is None:
            self.origin = beat
            self.origins = [beat] * len(self.origins)
        else:
            for t in tracks:
                if 0 <= t < len(self.origins):
                    self.origins[t] = beat

    def boundary(self, how: str, bar: float, tracks: set[int] | None = None) -> float:
        """The next beat (from here on) a switch may happen at: "pattern" the end of the longest pattern (counted
        from the origin); for some tracks (0-based), the end of their own patterns (each from its own origin; the
        latest of them), "bar" (`bar` beats long, from the origin), "beat", "now"."""
        if how == "now":
            return self.pos
        if how == "pattern" and tracks:
            ends = []
            for t in tracks:
                if 0 <= t < len(self.loop):
                    L, o = (self.loop[t] if self.loop[t] > 0 else 1.0), self.origins[t]
                    ends.append(o + math.ceil((self.pos - o) / L - 1e-9) * L)
            if ends:
                return max(ends)
        if how == "pattern":
            L = max((self.loop[t] for t in range(len(self.hits)) if self.hits[t]), default=bar)
        else:
            L = bar if how == "bar" else 1.0
        L = L if L > 0 else 1.0
        return self.origin + math.ceil((self.pos - self.origin) / L - 1e-9) * L

    def seek(self, beat: float) -> None:
        """Go on from this beat (what sounds should be silenced first)."""
        self.pos = beat
        self._due.clear()

    def _between(self, t: int, a: float, b: float):
        """The track's hits with a <= beat < b."""
        L, o = self.loop[t], self.origins[t]
        for start, dur, pitch, vel in self.hits[t]:
            k = max(0, math.floor((a - o - start) / L) - 1)
            while (beat := o + k * L + start) < b:
                if beat >= a:
                    yield beat, dur, pitch, vel
                k += 1

    def advance(self, beat: float) -> list[float]:
        """Play what is due before `beat`. -> the beats of the note-ons (to see how late they were)."""
        if beat <= self.pos:
            return []
        for t in range(len(self.hits)):
            if self.silent(t):
                continue
            for b, dur, pitch, vel in self._between(t, self.pos, beat):
                heapq.heappush(self._due, (b, 1, next(self._n), self.routes[t], pitch, vel, dur))
        self.pos = beat
        played = []
        while self._due and self._due[0][0] < beat:
            b, on, _, r, pitch, x, dur = heapq.heappop(self._due)
            port, ch = r
            if on:
                if (r, pitch) in self._on:  # (still sounding: end it first, its own end is then void)
                    self.send(port, [0x80 | ch, pitch, 0])
                nid = next(self._n)
                self._on[(r, pitch)] = nid
                self.send(port, [0x90 | ch, pitch, x])
                played.append(b)
                heapq.heappush(self._due, (b + dur, 0, nid, r, pitch, nid, 0.0))
            elif self._on.get((r, pitch)) == x:
                del self._on[(r, pitch)]
                self.send(port, [0x80 | ch, pitch, 0])
        return played

    def next_beat(self, horizon: float) -> float:
        """When something is due next, at most `horizon` beats from here."""
        end = self.pos + horizon
        if self._due:
            end = min(end, self._due[0][0])
        for t in range(len(self.hits)):
            if not self.silent(t):
                for b, *_ in self._between(t, self.pos, end):
                    end = min(end, b)
        return end

    def silence(self, t: int | None = None) -> None:
        """End what sounds (on one track)."""
        for r, pitch in list(self._on):
            if t is None or r == self.routes[t]:
                del self._on[(r, pitch)]
                self.send(r[0], [0x80 | r[1], pitch, 0])


# ---------------------------------------------------------------------- the MIDI ports

def _base(name: str) -> str:
    from ...midi import base_name

    return base_name(name)


def find_port(want: str, names: list[str]) -> str | None:
    """A port by its name without the index, else by part of its name."""
    w = want.lower()
    return next((n for n in names if _base(n).lower() == w), None) or next((n for n in names if w in n.lower()), None)


def find_output(want: str, names: list[str], external: bool = False) -> str | None:
    """The output port for the setting: "auto" (a synth we know; for an external sound none: it is chosen), "none",
    or part of a port's name."""
    if want == "none" or (want == "auto" and external):
        return None
    if want == "auto":
        return next((n for n in names if SYNTHS.search(n)), None)
    return find_port(want, names)


def port_names() -> list[str]:
    from ...midi import list_ports

    return list_ports()["outputs"]


def input_names() -> list[str]:
    from ...midi import list_ports

    return list_ports()["inputs"]


def open_port(name: str):
    """-> an object with send(bytes) and close()."""
    from ...midi import _mido, _never_free

    mido = _mido()
    port = mido.open_output(name)

    class Out:
        def send(self, data: list[int]) -> None:
            port.send(mido.Message.from_bytes(data))

        def close(self) -> None:
            try:
                port.close()
            except Exception as e:
                log.info("closing the MIDI output failed: %s", e)
                _never_free(port)
    return Out()


CLOCK_TYPES = {"clock", "start", "stop", "continue", "songpos"}


def open_input(name: str, receive: Callable[[list[int]], None]):
    """-> an object with close(); receive(bytes) gets the clock's messages (on RtMidi's thread)."""
    from ...midi import _mido, _never_free

    mido = _mido()

    def cb(msg):
        if msg.type in CLOCK_TYPES:
            try:
                receive(msg.bytes())
            except Exception:  # (never into RtMidi's thread)
                log.exception("the clock input")
    port = mido.open_input(name, callback=cb)

    class In:
        def close(self) -> None:
            try:
                port.close()
            except Exception as e:
                log.info("closing the MIDI input failed: %s", e)
                _never_free(port)
    return In()


# ---------------------------------------------------------------------- the device

class Player:
    def __init__(self, path: Path | None = None, output: str = "auto", emit: Callable[[dict], None] | None = None,
                 names: Callable[[], list[str]] = port_names, opener: Callable[[str], object] = open_port,
                 clock: Callable[[], float] = time.perf_counter, in_names: Callable[[], list[str]] = input_names,
                 in_opener: Callable[[str, Callable], object] = open_input):
        self.path = path
        self.cfg = default_config(output)
        self.emit = emit or (lambda d: None)
        self._names, self._opener, self._clock = names, opener, clock
        self._in_names, self._in_opener = in_names, in_opener
        self.cv = threading.Condition(threading.RLock())  # everything below
        self.project, self.warning = load_project(path)
        self.out = None  # the first output port
        self.out_name: str | None = None
        self.out_error: str | None = None
        self.more: dict[int, object] = {}  # port (1..) -> the output open there (cfg["outputs"])
        self.more_names: dict[int, str] = {}
        self.seq = Sequencer(self._send)
        self._reroute()
        self.playing = False
        self._t0 = 0.0  # when beat 0 was (at this tempo)
        # the external clock: its input, the last clock (when, which beat), the time between clocks
        self.clock_in = None
        self.clock_name: str | None = None
        self.clock_error: str | None = None
        self._tick_t: float | None = None
        self._tick_beat: float | None = None  # (None: started, the first clock is still to come)
        self._period: float | None = None
        self._ticks = 0  # clocks measured since the period was reset
        self._start_at = 0.0  # the beat the next start (or continue) begins at
        self._told = (0.0, 0.0)  # the clock's tempo last reported, when
        self._close_at: float | None = None
        self._save_at: float | None = clock() if self.warning else None  # (what could be read, to its file again)
        self._stop = False
        self._sent_at = 0.0
        self.late: deque = deque(maxlen=2000)  # ms, per note
        # a sequence switch on its way: the next sequence's sounds, patterns, tempo... held back until the beat `at`
        # (None: not released yet: more to come) {"at", "acts": [what to do then], "tracks": its tracks change}
        self.pending: dict | None = None
        self._thread = threading.Thread(target=self._run, name="virtual-clock", daemon=True)

    @property
    def want(self) -> str:
        return self.cfg["output"]

    @property
    def external(self) -> bool:
        return self.cfg["sound"] == "external"

    @property
    def follows(self) -> bool:
        return self.cfg["clock"] == "external"

    def start(self) -> None:
        self._thread.start()

    # ---- the tracks
    def kinds(self) -> list[str]:
        return [x["kind"] for x in self.project["tracks"]]

    def _reroute(self) -> None:
        """The tracks onto the sequencer: their ports and channels, patterns and mutes."""
        drum = self.cfg["drum_channel"] if self.external else DRUM_CHANNEL
        self.seq.set_tracks(self.kinds(), routes(self.kinds(), drum, 1 + len(self.cfg["outputs"])))
        self.seq.drum_map = dict(self.cfg["drum_map"]) if self.external else {}
        for t, x in enumerate(self.project["tracks"]):
            self.seq.set_pattern(t, seq_from_dict(x["seq"]))
            self.seq.muted[t] = x["muted"]

    # ---- output
    def _send(self, port: int, data: list[int] | None = None) -> None:
        if data is None:  # (the first port)
            port, data = 0, port
        if port:
            out = self.more.get(port)
            if out is None:
                return
            try:
                out.send(data)
            except Exception as e:
                log.warning("the MIDI output %s failed: %s", self.more_names.get(port), e)
                self.more.pop(port, None)
                self.out_error = f"{self.more_names.get(port)} failed: {e}"
                try:
                    out.close()
                except Exception:
                    pass
            return
        if self.out is None:
            return
        try:
            self.out.send(data)
        except Exception as e:  # (the port is gone: it goes on silently)
            log.warning("the MIDI output failed: %s", e)
            name, out, self.out = self.out_name, self.out, None
            self.out_error = f"{name} failed: {e}"
            try:
                out.close()
            except Exception:
                pass
            self.emit({"event": "output", "text": self.out_error})

    def _resolve(self) -> str | None:
        try:
            return find_output(self.want, self._names(), self.external)
        except Exception as e:
            log.warning("listing the MIDI outputs: %s", e)
            return None

    def _open(self) -> None:
        self._close_at = None
        if self.out is not None:
            return
        self.out_error = None
        name = self._resolve()
        if name is None:
            if self.want not in ("auto", "none"):
                raise ValueError(f"no MIDI output {self.want!r} (Settings, virtual device)")
            self.out_name = None
            return
        self.out_name = _base(name)
        try:
            self.out = self._opener(name)
        except Exception as e:
            raise ValueError(f"the MIDI output {self.out_name} cannot be opened (another program may be using it): "
                             f"{e}") from e
        self._open_more()
        for t in range(len(self.project["tracks"])):
            self._channel(t)

    def _open_more(self) -> None:
        """The output ports after the first that tracks play on (the others are not opened)."""
        used = {p for p, _ in self.seq.routes if p}
        try:
            names = self._names() if used else []
        except Exception as e:
            log.warning("listing the MIDI outputs: %s", e)
            names = []
        for port in sorted(used):
            if port in self.more:
                continue
            want = self.cfg["outputs"][port - 1]
            name = find_port(want, names)
            if name is None:
                self.out_error = f"no MIDI output {want!r} (Settings, virtual device: more outputs)"
                continue
            try:
                self.more[port] = self._opener(name)
                self.more_names[port] = _base(name)
            except Exception as e:
                self.out_error = f"the MIDI output {_base(name)} cannot be opened: {e}"
        for t, (port, _) in enumerate(self.seq.routes):
            if port:
                self._channel(t)

    def _channel(self, t: int) -> None:
        """The track's sound (General MIDI only) and mix, to the synth."""
        port, ch = self.seq.routes[t]
        if not self.external:
            self._send(port, [0xC0 | ch, self.project["tracks"][t]["program"]])
        self._mix(t)

    def _mix(self, t: int) -> None:
        if self.external and not self.cfg["mix_cc"]:
            return
        x, (port, ch) = self.project["tracks"][t], self.seq.routes[t]
        self._send(port, [0xB0 | ch, 7, level_cc(x["level"])])
        self._send(port, [0xB0 | ch, 10, pan_cc(x["pan"])])

    def _close_out(self) -> None:
        self._close_at = None
        for port, ch in sorted(set(self.seq.routes)):
            self._send(port, [0xB0 | ch, 123, 0])
            self._send(port, [0xB0 | ch, 120, 0])
        more, self.more, self.more_names = self.more, {}, {}
        for out in more.values():
            try:
                out.close()
            except Exception:
                pass
        out, self.out = self.out, None
        if out is not None:
            out.close()

    # ---- the external clock
    def _open_clock(self) -> None:
        """The clock input of the settings, when the clock is external (else none)."""
        self._close_clock()
        if not self.follows:
            return
        want = self.cfg["clock_input"]
        try:
            name = find_port(want, self._in_names()) if want else None
        except Exception as e:
            log.warning("listing the MIDI inputs: %s", e)
            name = None
        if name is None:
            self.clock_error = (f"no MIDI input {want!r}" if want else "no clock input chosen") + \
                " (Settings, virtual device: clock input)"
            return
        try:
            self.clock_in = self._in_opener(name, lambda data: self.on_clock(data))
        except Exception as e:
            self.clock_error = f"the MIDI input {_base(name)} cannot be opened: {e}"
            return
        self.clock_name = _base(name)

    def _close_clock(self) -> None:
        cin, self.clock_in = self.clock_in, None
        self.clock_name = self.clock_error = None
        self._tick_t = self._tick_beat = self._period = None
        if cin is not None:
            cin.close()

    def on_clock(self, data: list[int], now: float | None = None) -> None:
        """A message of the clock input: clock, start, continue, stop, song position."""
        with self.cv:
            now = self._clock() if now is None else now
            if not self.follows or not data:
                return
            st = data[0]
            if st == 0xF8:
                if self._tick_t is not None:
                    dt = now - self._tick_t
                    if self._period is None or not 0 < dt < 3 * self._period:
                        self._period, self._ticks = (dt if 0 < dt < 0.1 else None), 1  # (after a gap: anew)
                    else:
                        self._ticks += 1
                        self._period += (dt - self._period) * max(0.05, 1 / self._ticks)
                self._tick_t = now
                tempo = self.clock_tempo()
                if tempo and abs(tempo - self._told[0]) >= 0.5 and now - self._told[1] > 0.5:
                    self._told = (tempo, now)
                    self.emit({"event": "clock", "tempo": tempo})
                if self.playing:
                    self._tick_beat = self._start_at if self._tick_beat is None else self._tick_beat + 1 / PPQN
                self.cv.notify_all()
            elif st == 0xF2 and len(data) >= 3:
                self._start_at = (data[1] | data[2] << 7) / 4  # (in 16ths)
            elif st in (0xFA, 0xFB):
                if st == 0xFA:
                    self._start_at = 0.0
                    self.seq.set_origin(0.0)
                self._begin()
            elif st == 0xFC:
                self._start_at = self.seq.pos
                self._end("stopped")

    def _begin(self) -> None:
        """Started by the external clock: from its first clock on."""
        self.seq.silence()
        try:
            self._open()
        except ValueError as e:
            self.out_error = str(e)
        self.seq.seek(self._start_at)
        self._tick_beat = None
        self.late.clear()
        self.playing = True
        self.emit({"event": "transport", "playing": True, "text": f"started by {self.clock_name or 'the clock'}"})
        self.cv.notify_all()

    def _end(self, why: str) -> None:
        if not self.playing:
            return
        self.playing = False
        self.seq.silence()
        if self.pending is not None:
            self.pending["at"] = None
            self._switch()
        self._close_at = self._clock() + IDLE_CLOSE_S
        self.emit({"event": "transport", "playing": False, "text": f"{why} by {self.clock_name or 'the clock'}"})
        self.cv.notify_all()

    def clock_tempo(self) -> float | None:
        return round(60 / (PPQN * self._period), 1) if self.follows and self._period else None

    # ---- the clock
    def _beat(self, now: float) -> float:
        if self.follows:
            if self._tick_beat is None:
                return self.seq.pos
            late = self.cfg["latency_ms"] / 1000
            if self._period is None:  # (what is due at this clock is played: just past it)
                return self._tick_beat + 1e-6
            # between two clocks at the measured tempo, but never past the next one; latency: that much ahead
            return min(self._tick_beat + 1e-6 + (now - self._tick_t) / (PPQN * self._period),
                       self._tick_beat + 1 / PPQN) + late / (PPQN * self._period)
        return (now - self._t0) * self.project["tempo"] / 60

    def _anchor(self, beat: float) -> None:
        self._t0 = self._clock() - beat * 60 / self.project["tempo"]

    def _run(self) -> None:
        with self.cv:
            while not self._stop:
                now = self._clock()
                wait = 3600.0
                if self._save_at is not None:
                    if now >= self._save_at:
                        self._save()
                    else:
                        wait = min(wait, self._save_at - now)
                if self._close_at is not None:
                    if now >= self._close_at:
                        self._close_out()
                    else:
                        wait = min(wait, self._close_at - now)
                if self.playing and self.follows:
                    wait = min(wait, self._follow(now))
                elif self.playing:
                    spb = 60 / self.project["tempo"]
                    if (self._beat(now) - self.seq.pos) * spb > 1.0:  # (the computer slept: go on from where it was)
                        self._anchor(self.seq.pos)
                    beat = self._beat(self._clock())
                    at = self._switch_at()
                    if at is not None and beat >= at:  # (the old sequence up to the switch, then the new one)
                        for b in self.seq.advance(at):
                            self.late.append((beat - b) * spb * 1000)
                        self._switch()
                        continue
                    for b in self.seq.advance(beat):
                        self.late.append((beat - b) * spb * 1000)
                    due = self._t0 + self.seq.next_beat(0.5 / spb) * spb
                    if at is not None:
                        due = min(due, self._t0 + at * spb)
                    left = due - self._clock()
                    if left <= 0.003:  # (a wait ends a millisecond or two late: the last bit is slept)
                        if left > 0:
                            self.cv.release()
                            try:
                                time.sleep(left)
                            finally:
                                self.cv.acquire()
                        continue
                    wait = min(wait, left - 0.002)
                self.cv.wait(wait)

    def _follow(self, now: float) -> float:
        """Play along the external clock. -> how long to wait at most (a clock wakes it up earlier)."""
        if self._tick_beat is None:  # (started: the first clock is beat 0)
            return CLOCK_LOST_S
        if now - self._tick_t > CLOCK_LOST_S:
            self._end("lost")
            return 3600.0
        beat = self._beat(now)
        at = self._switch_at()
        if at is not None and beat >= at:
            self.seq.advance(at)
            self._switch()
        self.seq.advance(beat)
        if self._period is None:
            return CLOCK_LOST_S
        bps = 1 / (PPQN * self._period)  # beats per second
        late = self.cfg["latency_ms"] / 1000 * bps
        nxt = self.seq.next_beat(0.5)
        if nxt - late >= self._tick_beat + 1 / PPQN:  # (past the next clock: it is waited for)
            return CLOCK_LOST_S
        return max(0.0005, self._tick_t + (nxt - late - self._tick_beat) / bps - self._clock())

    # ---- a sequence switch (cmd hold, then cmd release)
    def _switch_at(self) -> float | None:
        p = self.pending
        return p["at"] if p is not None else None

    def _defer(self, fn: Callable[[], None]) -> None:
        """Do it now, or, while a switch is on its way, at the switch."""
        if self.pending is not None:
            self.pending["acts"].append(fn)
        else:
            fn()

    def _switch(self) -> None:
        """The switch's beat: the next sequence from here (its patterns from their start)."""
        p, self.pending = self.pending, None
        if p is None:
            return
        tempo = self.project["tempo"]
        for fn in p["acts"]:
            fn()
        if p["at"] is not None:
            self.seq.set_origin(p["at"], p.get("only"))
        if self.project["tempo"] != tempo and not self.follows and self.playing:
            self._anchor(self.seq.pos)
        self.emit({"event": "switched", "at": p["at"]})
        self.cv.notify_all()

    def cmd_hold(self, d):
        """What comes next (patterns, sounds, mix, tempo, tracks) is held back until the switch (cmd release).
        d["tracks"]: only these tracks (1-based) switch (they start from there; the others go on); none: all.
        Not playing: nothing is held (it is all done at once)."""
        if not self.playing:
            return {"held": False}
        only = d.get("tracks")
        only = None if only is None else {int(t) - 1 for t in only}
        if self.pending is None:
            self.pending = {"at": None, "acts": [], "tracks": False, "only": only}
        elif self.pending.get("only") is not None:  # (a switch on its way: these join it)
            self.pending["only"] = None if only is None else self.pending["only"] | only
        return {"held": True}

    def cmd_release(self, d):
        """What was held is done at the switch: at the next "pattern" end (the longest one's, from the origin),
        "bar" (d["bar"] beats), "beat" or "now". A switch already on its way keeps its beat. -> {at, in_s}."""
        p = self.pending
        if p is None:
            return {"at": None}
        if not self.playing:
            self._switch()
            return {"at": None}
        how = d.get("at", "pattern")
        if how not in ("pattern", "bar", "beat", "now"):
            raise ValueError(f"at: pattern, bar, beat or now, not {how!r}")
        if p["at"] is None:
            bar = float(d.get("bar") or 4.0)
            p["at"] = self.seq.boundary(how, bar if math.isfinite(bar) and bar > 0 else 4.0, p.get("only"))
        self.cv.notify_all()
        left = max(0.0, p["at"] - self.seq.pos) * 60 / self.project["tempo"]
        self.emit({"event": "cued", "at": p["at"], "in_s": left})
        return {"at": p["at"], "in_s": left}

    # ---- the project
    def _changed(self) -> None:
        if self.path is not None and self._save_at is None:
            self._save_at = self._clock() + SAVE_AFTER_S
        self.cv.notify_all()

    def _save(self) -> None:
        self._save_at = None
        if self.path is None:
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.project, indent=1), encoding="utf-8")
            tmp.replace(self.path)
        except OSError as e:
            log.warning("saving %s: %s", self.path, e)
            self.emit({"event": "warning", "text": f"the patterns could not be saved: {e}"})

    def close(self) -> None:
        with self.cv:
            self._stop = True
            self.playing = False
            self.seq.silence()
            self._close_out()
            self._close_clock()
            if self._save_at is not None:
                self._save()
            self.cv.notify_all()

    # ---- the requests
    def state(self) -> dict:
        name = self.out_name
        if self.out is None:
            found = self._resolve()
            name = _base(found) if found else None
        return {"project": self.project, "playing": self.playing, "output": name, "output_error": self.out_error,
                "warning": self.warning, "sound": self.cfg["sound"], "mix_cc": self.cfg["mix_cc"],
                "routes": [list(r) for r in self.seq.routes], "outputs": dict(self.more_names),
                "solo": sorted(t + 1 for t in self.seq.solo),
                "clock": {"mode": self.cfg["clock"], "input": self.clock_name, "error": self.clock_error,
                          "tempo": self.clock_tempo()}}

    def handle(self, cmd: str, d: dict) -> dict:
        fn = getattr(self, "cmd_" + cmd, None)
        if fn is None:
            raise ValueError(f"no command {cmd!r}")
        with self.cv:
            return fn(d) or {}

    def _track(self, d: dict) -> tuple[int, dict]:
        t, n = d.get("track"), len(self.project["tracks"])
        if isinstance(t, bool) or not isinstance(t, int) or not 0 <= t < n:
            raise ValueError(f"track must be 0..{n - 1}")
        return t, self.project["tracks"][t]

    def cmd_tracks(self, d):
        """The tracks' kinds (melodic / drums), track 1 first: a track of the same kind keeps its pattern, sound and
        mix; one of another kind (or a new one) starts empty."""
        kinds = check_kinds(d.get("kinds"))
        old = self.project["tracks"]
        if kinds == self.kinds():
            return self.state()
        self.project["tracks"] = [old[t] if t < len(old) and old[t]["kind"] == k else new_track(k)
                                  for t, k in enumerate(kinds)]

        def retrack():
            self._reroute()
            if self.out is not None:
                self._open_more()
                for t in range(len(self.kinds())):
                    self._channel(t)
        if self.pending is not None:
            self.pending["tracks"] = True
        self._defer(retrack)
        self._changed()
        return self.state()

    def cmd_state(self, d):
        return self.state()

    def cmd_output(self, d):
        return self.cmd_config({"output": d["output"]})

    def cmd_config(self, d):
        """Any of the configuration's settings (check_config)."""
        old, new = self.cfg, check_config(d, self.cfg)
        if new == old:
            return self.state()
        sound = any(new[k] != old[k] for k in ("output", "outputs", "sound", "drum_channel", "drum_map", "mix_cc"))
        if sound:
            self.seq.silence()
            self._close_out()
        if new["clock"] != old["clock"] and self.playing:  # (another clock: stopped)
            self.playing = False
            self.seq.silence()
            self.seq.rewind()
        self.cfg = new
        if sound:
            self._reroute()
            if self.playing:
                try:
                    self._open()
                except ValueError as e:
                    self.out_error = str(e)
        if (new["clock"], new["clock_input"]) != (old["clock"], old["clock_input"]) or \
                (self.follows and self.clock_in is None):
            self._open_clock()
        self.cv.notify_all()
        return self.state()

    def cmd_pattern(self, d):
        t, x = self._track(d)
        s = check_seq(x["kind"], d["seq"], t)
        x["seq"] = seq_to_dict(s)
        self._defer(lambda: self.seq.set_pattern(t, s))
        self._changed()
        return {"track": x}

    def cmd_track(self, d):
        """Any of program, level, pan, muted."""
        t, x = self._track(d)
        new = {}
        if "program" in d:
            new["program"] = _int(d["program"], 0, 127)
        if "level" in d:
            new["level"] = _int(d["level"], 0, 127)
        if "pan" in d:
            new["pan"] = _int(d["pan"], -100, 100)
        if "muted" in d:
            new["muted"] = bool(d["muted"])
        x.update(new)
        p = self.pending
        if "program" in new and not self.external:
            prog = x["program"]

            def program():
                port, ch = self.seq.routes[t]
                self._send(port, [0xC0 | ch, prog])
            self._defer(program)
        if "level" in new or "pan" in new:
            if p is not None and not p["tracks"]:
                self._mix(t)  # (now, and again at the switch: after the next sequence's own)
            self._defer(lambda: self._mix(t))
        if "muted" in new:  # (a track's setting: it carries over a switch, so at once)
            muted = x["muted"]

            def mute():
                self.seq.muted[t] = muted
                if muted:
                    self.seq.silence(t)
            if p is not None and not p["tracks"]:
                mute()
            self._defer(mute)
        self._changed()
        return {"track": x}

    def cmd_solo(self, d):
        """The soloed tracks (numbered from 1; none: all sound as their mutes say); their mutes stay as they are."""
        n = len(self.project["tracks"])
        tracks = d.get("tracks") or []
        if not isinstance(tracks, list) or any(isinstance(t, bool) or not isinstance(t, int) or not 1 <= t <= n
                                               for t in tracks):
            raise ValueError(f"tracks must be a list of 1..{n}")
        self.seq.solo = {t - 1 for t in tracks}
        for t in range(n):
            if self.seq.silent(t):
                self.seq.silence(t)
        self._changed()
        return self.state()

    def cmd_tempo(self, d):
        if self.follows:
            raise ValueError("the tempo is the external clock's (Settings, virtual device: clock)")
        v = float(d["tempo"])
        if not math.isfinite(v):
            raise ValueError(f"not a tempo: {v}")
        v = max(TEMPO_RANGE[0], min(TEMPO_RANGE[1], round(v)))
        if self.pending is not None:  # (the next sequence's: at the switch)
            self.pending["acts"].append(lambda: self.project.__setitem__("tempo", v))
            return {"tempo": v}
        beat = self._beat(self._clock())
        self.project["tempo"] = v
        self._anchor(beat)
        self._changed()
        return {"tempo": self.project["tempo"]}

    def cmd_play(self, d):
        if self.follows:
            if self.clock_in is None:
                self._open_clock()
            if not self.playing:
                self._open()  # (its errors now, not at the start)
                raise ValueError(f"the virtual device follows the external clock of "
                                 f"{self.clock_name or 'its clock input'}: start the playback there")
            return self.state()
        if not self.playing:
            self._open()
            self.seq.rewind()
            self.late.clear()
            self._anchor(0.0)
            self.playing = True
            self.cv.notify_all()
        return self.state()

    def cmd_stop(self, d):
        if self.playing:
            self.playing = False
            self.seq.silence()
            if self.pending is not None:  # (stopped before the switch: the next sequence at once)
                self.pending["at"] = None
                self._switch()
            if not self.follows:
                self.seq.rewind()
            self._close_at = self._clock() + IDLE_CLOSE_S
            self.cv.notify_all()
        return self.state()

    def cmd_note(self, d):
        """One note to listen to (e.g. which drum sound a key plays): note, channel 0-15, velocity; ended after a
        moment. The output is opened for it, and given back as after a stop."""
        note, ch, vel = _int(d["note"], 0, 127), _int(d.get("channel", 9), 0, 15), _int(d.get("velocity", VELOCITY), 1, 127)
        self._open()
        if self.out is None:
            raise ValueError("no MIDI output to play it on (Settings, virtual device: output)")
        self._send([0x90 | ch, note, vel])
        if not self.playing:
            self._close_at = self._clock() + IDLE_CLOSE_S

        def off():
            with self.cv:
                self._send([0x80 | ch, note, 0])
        t = threading.Timer(AUDITION_S, off)
        t.daemon = True
        t.start()
        self.cv.notify_all()
        return {"output": self.out_name}

    def cmd_position(self, d):
        """Where it plays now (for the page's playhead): the beat (from the start), the origin the patterns start
        from (they loop over their own length from there) and each track's own (origins), the tempo, the beat of a
        switch on its way and its tracks (switch_tracks, 1-based; None: all)."""
        if not self.playing:
            return {"playing": False}
        tempo = (self.clock_tempo() if self.follows else None) or self.project["tempo"]
        p = self.pending
        only = p.get("only") if p is not None else None
        return {"playing": True, "beat": self._beat(self._clock()), "origin": self.seq.origin, "tempo": tempo,
                "origins": list(self.seq.origins), "switch_at": self._switch_at(),
                "switch_tracks": None if only is None else sorted(t + 1 for t in only)}

    def cmd_stats(self, d):
        """How late the notes were sent (ms)."""
        x = sorted(self.late)
        n = len(x)
        return {"notes": n, **({"median": x[n // 2], "p99": x[min(n - 1, int(n * 0.99))], "max": x[-1]} if n else {})}


def main(argv: list[str]) -> int:
    import argparse
    import os

    ap = argparse.ArgumentParser(prog="ostinato virtual-player")
    ap.add_argument("project", type=Path, nargs="?")  # (none: it keeps nothing; the session gives it all)
    ap.add_argument("--output", default="auto")
    args = ap.parse_args(argv)
    logging.basicConfig(stream=sys.stderr, level=os.environ.get("OSTINATO_LOG", "INFO").upper(),
                        format="%(asctime)s %(name)s %(levelname)s %(message)s")
    signal.signal(signal.SIGINT, signal.SIG_IGN)  # (Ctrl+C is the device server's: it then closes stdin)
    lines_out = sys.stdout
    sys.stdout = sys.stderr  # (nothing else may write there)
    wlock = threading.Lock()

    def say(d: dict) -> None:
        try:
            with wlock:
                lines_out.write(json.dumps(d) + "\n")
                lines_out.flush()
        except (OSError, ValueError):
            pass  # (the device server is gone: stdin ends too)

    player = Player(args.project, args.output, say)
    player.start()
    try:
        for line in sys.stdin:
            try:
                d = json.loads(line)
                rid = d.get("id")
            except (ValueError, AttributeError):
                continue
            try:
                say({"id": rid, "ok": True, **player.handle(str(d.get("cmd")), d)})
            except Exception as e:
                if not isinstance(e, ValueError):
                    log.exception("%s failed", d.get("cmd"))
                say({"id": rid, "error": str(e) or repr(e)})
    finally:
        player.close()
    return 0
