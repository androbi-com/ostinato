"""A stand-in for Ableton Live, enough to run Ostinato's Remote Script (backends/ableton_live/remote_script) outside
Live: the `Live` and `_Framework` modules it imports, a song with MIDI tracks, clip slots, clips with notes, a mixer,
a transport whose time runs on, and the listeners Live calls. Everything runs on one thread, Live's: `FakeLive.do`
runs a function there (as the user's edits in Live would happen)."""
from __future__ import annotations

import importlib.util
import math
import queue
import socket
import sys
import threading
import time
import types
from pathlib import Path

SCRIPT = (Path(__file__).resolve().parents[1] / "src" / "ostinato" / "backends" / "ableton_live" / "remote_script"
          / "Ostinato" / "__init__.py")


class Obs:
    """Live's listeners: add_<prop>_listener / remove_<prop>_listener; setting a watched attribute calls them."""
    WATCH: tuple = ()

    def __getattr__(self, name):
        ls = self.__dict__.setdefault("_ls", {})
        if name.startswith("add_") and name.endswith("_listener"):
            return lambda fn, p=name[4:-9]: ls.setdefault(p, []).append(fn)
        if name.startswith("remove_") and name.endswith("_listener"):
            return lambda fn, p=name[7:-9]: ls.get(p, []).remove(fn)
        raise AttributeError(name)

    def __setattr__(self, name, value):
        old = self.__dict__.get(name, object())
        self.__dict__[name] = value
        if name in self.WATCH and old != value:
            self.notify(name)

    def notify(self, prop):
        for fn in list(self.__dict__.get("_ls", {}).get(prop, [])):
            fn()

    def listeners(self, prop) -> int:
        return len(self.__dict__.get("_ls", {}).get(prop, []))


class Param(Obs):
    WATCH = ("value",)

    def __init__(self, value, lo, hi, volume=False):
        self.value, self.min, self.max, self.volume = value, lo, hi, volume

    def str_for_value(self, v):
        if not self.volume:
            return f"{v:.2f}"
        if v <= 0:
            return "-inf dB"
        return f"{40 * math.log10(v / 0.85):.1f} dB"  # (0.85: 0 dB, as Live's fader)


class Note:
    def __init__(self, pitch, start_time, duration, velocity, mute):
        self.pitch, self.start_time, self.duration, self.velocity, self.mute = pitch, start_time, duration, velocity, mute


class Clip(Obs):
    WATCH = ("loop_end",)

    def __init__(self, length):
        self.is_midi_clip = True
        self.looping = True
        self.loop_start = self.start_marker = 0.0
        self.loop_end = self.end_marker = float(length)
        self.name = ""
        self.is_playing = False
        self.playing_position = 0.0
        self.launch_quantization = 0
        self.notes: list[Note] = []

    @property
    def length(self):
        return self.loop_end - self.loop_start

    def remove_notes_extended(self, from_pitch, span, from_time, time_span):
        keep = [n for n in self.notes if not (from_pitch <= n.pitch < from_pitch + span
                                              and from_time <= n.start_time < from_time + time_span)]
        if len(keep) != len(self.notes):
            self.notes = keep
            self.notify("notes")

    def add_new_notes(self, specs):
        for s in specs:
            self.notes.append(Note(s.pitch, s.start_time, s.duration, s.velocity, s.mute))
        by_pitch = {}  # (as Live: a note does not run into the next one of its pitch; it is shortened)
        for n in self.notes:
            by_pitch.setdefault(n.pitch, []).append(n)
        for ns in by_pitch.values():
            ns.sort(key=lambda n: n.start_time)
            for a, b in zip(ns, ns[1:]):
                if b.start_time > a.start_time and a.start_time + a.duration > b.start_time:
                    a.duration = b.start_time - a.start_time
        if specs:
            self.notify("notes")

    def get_notes_extended(self, from_pitch, span, from_time, time_span):
        return [n for n in self.notes if from_pitch <= n.pitch < from_pitch + span
                and from_time <= n.start_time < from_time + time_span]

    def edit(self, fn):
        """The user changes the notes (fn(notes) -> notes)."""
        self.notes = fn(list(self.notes))
        self.notify("notes")


class Slot(Obs):
    def __init__(self, live: "FakeLive", track: "Track"):
        self.live, self.track = live, track
        self.clip = None

    @property
    def has_clip(self):
        return self.clip is not None

    def create_clip(self, length):
        self.clip = Clip(length)
        self.notify("has_clip")

    def delete_clip(self):
        self.clip = None
        self.notify("has_clip")

    def fire(self):
        self.live.fired.append((self.live.song.current_song_time, self.track.name, self.clip.launch_quantization))
        self.clip.is_playing = True
        self.clip.playing_position = 0.0


class Device:
    def __init__(self, name, drums=False, presets=None, kind=1):
        self.name, self.type, self.can_have_drum_pads = name, kind, drums
        self.presets = list(presets or [])  # (a plug-in's programs: none until it has opened)
        self.selected_preset_index = 0


class Item:
    """An entry of Live's browser: a folder, or something to load (an instrument, a preset, a plug-in)."""

    def __init__(self, name, children=(), make=None):
        self.name, self.children, self.make = name, list(children), make
        self.is_folder = bool(children)
        self.is_loadable = make is not None


class Browser:
    """Live's browser: its folders, and load_item (onto the selected track, in place of its instrument; a plug-in
    shows its programs a few ticks later, as one that is still opening)."""

    def __init__(self, live):
        self.live = live
        synth = ["Init", "Warm Bass", "Glass Lead"]
        op = [Item("Bass", [Item("Deep Bass.adv", make=lambda: Device("Deep Bass"))]),
              Item("Brass", [Item("Analog Brass.adv", make=lambda: Device("Analog Brass")),
                             Item("Block Brass.adg", make=lambda: Device("Block Brass"))])]
        self.instruments = Item("Instruments", [Item("Operator", op, make=lambda: Device("Operator")),
                                                Item("Wavetable", make=lambda: Device("Wavetable"))])
        self.drums = Item("Drums", [Item("909 Core Kit.adg", make=lambda: Device("909 Core Kit", drums=True))])
        self.sounds = Item("Sounds", [Item("Pad", [Item("Warm Pad.adg", make=lambda: Device("Warm Pad"))])])
        # (a sample library: while it opens it lists one program, "Default", then its own)
        merengue = ["Guira - RD 1", "Quinto Y Conga", "Tambora"]
        self.plugins = Item("Plug-ins", [Item("VST3", [
            Item("Synthy", make=lambda: ("plugin", "Synthy", synth)),
            Item("DURO SAMPLES", [Item("Merengue Set", make=lambda: ("plugin", "Merengue Set", merengue, ["Default"]))])])])
        self.user_library = Item("User Library", [Item("Synthy Arp.vstpreset", make=lambda: Device("Synthy"))])
        self.packs = self.current_project = self.audio_effects = self.midi_effects = self.max_for_live = Item("x", [])
        self.loads = []  # (track name, item name)

    def load_item(self, item):
        track = self.live.song.view.selected_track
        made = item.make()
        if isinstance(made, tuple):  # (a plug-in: its programs come once it has opened)
            _, name, presets, *meanwhile = made
            made = Device(name, presets=meanwhile[0] if meanwhile else None)
            self.live.opening.append([made, presets, 10 if meanwhile else 3])
        track.devices = [made] + [d for d in track.devices if d.type != 1]
        self.loads.append((track.name, item.name))


class Mixer:
    def __init__(self):
        self.volume = Param(0.85, 0.0, 1.0, volume=True)
        self.panning = Param(0.0, -1.0, 1.0)


class Track(Obs):
    WATCH = ("mute", "solo", "devices")

    def __init__(self, live, name, midi=True, devices=()):
        self.name, self.has_midi_input, self.is_foldable = name, midi, False
        self.mute = self.solo = False
        self.mixer_device = Mixer()
        self.devices = list(devices)
        self.clip_slots = [Slot(live, self) for _ in range(4)]


# Live 12's scales (some of them), by name: their notes above the root
LIVE_SCALES = {"Major": [0, 2, 4, 5, 7, 9, 11], "Minor": [0, 2, 3, 5, 7, 8, 10], "Dorian": [0, 2, 3, 5, 7, 9, 10],
               "Mixolydian": [0, 2, 4, 5, 7, 9, 10], "Minor Pentatonic": [0, 3, 5, 7, 10],
               "Half-whole Dim.": [0, 1, 3, 4, 6, 7, 9, 10], "Hungarian Minor": [0, 2, 3, 6, 7, 8, 11]}


class Song(Obs):
    WATCH = ("tempo", "is_playing")

    def __setattr__(self, name, value):
        if name == "scale_name" and value not in LIVE_SCALES:
            raise RuntimeError(f"unknown scale {value!r}")  # (as Live refuses a name it does not have)
        super().__setattr__(name, value)

    @property
    def scale_intervals(self):
        return tuple(LIVE_SCALES[self.scale_name])

    def __init__(self, live):
        self.live = live
        self.tracks: list[Track] = []
        self.tempo = 120.0
        self.signature_numerator, self.signature_denominator = 4, 4
        self.is_playing = False
        self.current_song_time = 0.0
        self.view = types.SimpleNamespace(selected_track=None)
        self.data: dict = {}  # (Song.set_data: kept with the set)
        self.root_note, self.scale_name, self.scale_mode = 0, "Major", False

    def get_data(self, key, default):
        return self.data.get(key, default)

    def set_data(self, key, value):
        self.data[key] = value

    def create_midi_track(self, index):
        self.tracks.append(Track(self.live, f"{len(self.tracks) + 1}-MIDI"))
        self.notify("tracks")

    def add_track(self, track):
        self.tracks.append(track)
        self.notify("tracks")

    def start_playing(self):
        self.is_playing = True

    def stop_playing(self):
        self.is_playing = False
        for t in self.tracks:
            for s in t.clip_slots:
                if s.clip is not None:
                    s.clip.is_playing = False


def _modules(browser=None):
    ns = types.SimpleNamespace
    live = types.ModuleType("Live")
    live.Clip = ns(MidiNoteSpecification=lambda **kw: ns(**kw))
    live.Device = ns(DeviceType=ns(instrument=1))
    app = ns(get_major_version=lambda: 11, get_minor_version=lambda: 3, get_bugfix_version=lambda: 43, browser=browser)
    live.Application = ns(get_application=lambda: app)
    fw = types.ModuleType("_Framework")
    cs = types.ModuleType("_Framework.ControlSurface")

    class ControlSurface:
        def __init__(self, c_instance):
            self._c_instance = c_instance

        def song(self):
            return self._c_instance.song

        def log_message(self, *a):
            pass

        def update_display(self):
            pass

        def disconnect(self):
            pass

    cs.ControlSurface = ControlSurface
    fw.ControlSurface = cs
    return {"Live": live, "_Framework": fw, "_Framework.ControlSurface": cs}


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class FakeLive:
    """Live with the script loaded, its thread ticking every `tick` seconds (Live: 100 ms)."""

    def __init__(self, tracks=(("Bass", "Operator", False), ("Keys", "Electric", False), ("Lead", "Wavetable", False),
                               ("Drums", "Drum Rack", True)), tick=0.02):
        self.song = Song(self)
        for name, inst, drums in tracks:
            self.song.tracks.append(Track(self, name, devices=[Device(inst, drums)]))
        self.fired: list = []
        self.opening: list = []  # [device, its programs, ticks to go]: plug-ins still opening
        self.browser = Browser(self)
        self.port = free_port()
        self.tick = tick
        self._jobs: queue.Queue = queue.Queue()
        self._stop = threading.Event()
        saved = {k: sys.modules.get(k) for k in _modules()}
        sys.modules.update(_modules(self.browser))
        try:
            spec = importlib.util.spec_from_file_location("ostinato_live_script_under_test", SCRIPT)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
        finally:
            for k, v in saved.items():
                if v is None:
                    sys.modules.pop(k, None)
                else:
                    sys.modules[k] = v
        self.mod = mod
        mod._port = lambda: self.port
        self.surface = mod.create_instance(types.SimpleNamespace(song=self.song))
        self._thread = threading.Thread(target=self._run, name="fake-live", daemon=True)
        self._thread.start()

    def _run(self):
        last = time.monotonic()
        while not self._stop.is_set():
            now = time.monotonic()
            if self.song.is_playing:
                d = (now - last) * self.song.tempo / 60
                self.song.current_song_time += d
                for t in self.song.tracks:
                    c = t.clip_slots[0].clip
                    if c is not None and c.is_playing:
                        c.playing_position = (c.playing_position + d) % c.length
            last = now
            for o in list(self.opening):  # (a plug-in that has opened shows its programs)
                o[2] -= 1
                if o[2] <= 0:
                    o[0].presets = o[1]
                    self.opening.remove(o)
            while True:
                try:
                    fn, box = self._jobs.get_nowait()
                except queue.Empty:
                    break
                try:
                    box["result"] = fn()
                except Exception as e:  # (to the caller)
                    box["error"] = e
                box["done"].set()
            self.surface.update_display()
            time.sleep(self.tick)

    def do(self, fn):
        """fn() on Live's thread; -> its result."""
        box = {"done": threading.Event()}
        self._jobs.put((fn, box))
        assert box["done"].wait(10), "Live's thread did not run it"
        if "error" in box:
            raise box["error"]
        return box.get("result")

    def clip(self, n):
        return self.song.tracks[n - 1].clip_slots[0].clip

    def close(self):
        self._stop.set()
        self._thread.join(5)
        self.surface.disconnect()
