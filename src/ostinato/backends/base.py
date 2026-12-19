"""What a backend is: a device (or program) the generic levels read sequences from and write them to.

A backend implements only what it can. Each capability is a small interface; a backend sets the attribute to an
object implementing it, or leaves it None. The levels above check and degrade: without `instruments` a staff has no
part names, without `writer` the writing tools are not offered at all.

| attribute     | interface        | what it gives                                              |
| ------------- | ---------------- | ---------------------------------------------------------- |
| connection    | Connection       | connect / disconnect / status (always present)             |
| tracks        | Tracks           | the tracks, with their kind                                |
| writer        | SequenceWriter   | write a Sequence (within the device's WriteLimits)         |
| reader        | SequenceReader   | a track's sequence as edited on the device ("sequence")    |
| instruments   | InstrumentInfo   | a track's sound name                                       |
| tempo         | TempoInfo        | tempo and time signature                                   |
| tempo_control | TempoControl     | set the tempo                                              |
| keys          | KeyControl       | a key of the device's own (Live 12's scale), read and set  |
| changes       | ChangeFeed       | notices of edits made on the device                        |
| mixer         | TrackMixer       | read / set a track's mute state, level and pan             |
| sounds        | SoundSelector    | the sounds a track can take (presets, kits) and set one    |
| transport     | TransportControl | play / stop, and whether it plays                          |

The device plays each of Ostinato's tracks on its track of the same number: it is given their kinds
(`set_track_kinds`) before the sequence is written. A device that can be edited itself (Ableton Live) says so with a
"sequence" event for the track, and `reader` gives what it has then. Extra tools only one backend has come from
`extra_tools()`.
(Capabilities a hardware device had once, and how it was found on the MIDI ports: see DeviceFM-1.md.)
"""
from __future__ import annotations

from typing import Any, Callable, ClassVar, Protocol

from ..model import DeviceEvent, MixValue, Sequence, TrackInfo, WriteLimits, WriteReport


# ---------------------------------------------------------------------- capabilities

class Connection(Protocol):
    def connect(self, port_hint: str | None = None) -> str: ...  # -> a text for the user
    def disconnect(self) -> str: ...  # release the device; no reconnecting by itself until connect()
    def status(self) -> dict[str, Any]: ...  # {"connected", "port", "firmware", "sync"}
    def overview(self) -> str: ...  # a readable overview of the device (ostinato_status)
    def not_ready(self) -> str | None: ...  # why the device cannot be read now (None: it can)


class Tracks(Protocol):
    def list_tracks(self) -> list[TrackInfo]: ...


class SequenceWriter(Protocol):
    def limits(self, track: int) -> WriteLimits: ...
    def write(self, track: int, seq: Sequence, label: str = "") -> WriteReport: ...  # the whole track's sequence


class SequenceReader(Protocol):
    def read(self, track: int) -> Sequence | None: ...  # as the device has it now (grooves in); None: it has none


class InstrumentInfo(Protocol):
    def instrument(self, track: int) -> str | None: ...


class TempoInfo(Protocol):
    def tempo(self) -> float | None: ...
    def time_signature(self) -> tuple[int, int]: ...


class TempoControl(Protocol):
    def tempo_range(self) -> tuple[float, float, float] | None: ...  # (min, max, step) in BPM; None: cannot be set now
    def set_tempo(self, bpm: float) -> float: ...  # (within the range) -> the tempo as the device took it
    def tempo_note(self) -> str | None: ...  # why the tempo may not be heard (e.g. an external clock), or None


class KeyControl(Protocol):
    def available(self) -> bool: ...  # whether the device has a key now (Live 12; not Live 11)
    def device_key(self) -> tuple[int, str] | None: ...  # its key as Ostinato's (root, scale); None: not one of them
    def device_key_text(self) -> str: ...  # the device's, in its own words
    def set_device_key(self, root: int, scale: str) -> None: ...  # ("chromatic": none); ValueError: it cannot


class ChangeFeed(Protocol):
    def subscribe(self, fn: Callable[[DeviceEvent], None]) -> None: ...


class TrackMixer(Protocol):
    def muted(self, track: int) -> bool: ...
    def set_muted(self, track: int, muted: bool) -> bool: ...  # -> the state reported by the device
    def level(self, track: int) -> MixValue: ...
    def set_level(self, track: int, value: int) -> MixValue: ...  # value on level()'s scale; -> as the device took it
    def pan(self, track: int) -> MixValue | None: ...  # None: the track has no pan
    def set_pan(self, track: int, value: int) -> MixValue: ...
    # optional: solo (only the soloed tracks sound; the mutes stay as they are)
    # def soloed(self) -> set[int]: ...
    # def set_soloed(self, tracks: set[int]) -> set[int]: ...  # -> the soloed tracks now


class SoundSelector(Protocol):
    def sounds(self, track: int) -> list[tuple[str, str]]: ...  # (group, e.g. the synth engine; sound name)
    def set_sound(self, track: int, name: str, group: str | None = None) -> str: ...  # -> the track's sound now


class TransportControl(Protocol):
    def available(self) -> bool: ...  # (the connected firmware can be started / stopped)
    def playing(self, fresh: bool = False) -> bool | None: ...  # None: not known; fresh: ask the device now
    def set_playing(self, how: str) -> bool: ...  # "play" / "stop" / "toggle" -> playing afterwards
    def details(self) -> dict: ...  # e.g. song mode, as the device reports it


# ---------------------------------------------------------------------- the backend

class Backend:
    name: ClassVar[str] = ""  # short: also its setup folder (ostinato.config.backend_dir)
    title: ClassVar[str] = ""
    firmware: ClassVar[str] = ""
    virtual: ClassVar[bool] = False  # not a device but a program standing in for one
    instructions: str = ""  # for Claude: what is special about this device

    connection: Connection
    tracks: Tracks | None = None
    writer: SequenceWriter | None = None
    reader: SequenceReader | None = None
    instruments: InstrumentInfo | None = None
    tempo: TempoInfo | None = None
    tempo_control: TempoControl | None = None
    keys: KeyControl | None = None
    changes: ChangeFeed | None = None
    mixer: TrackMixer | None = None
    sounds: SoundSelector | None = None
    transport: TransportControl | None = None

    # ---- life
    def start(self) -> None:
        raise NotImplementedError

    def stop(self) -> None:
        raise NotImplementedError

    def capabilities(self) -> list[str]:
        return [n for n in ("tracks", "writer", "reader", "instruments", "tempo", "tempo_control", "keys", "changes",
                            "mixer", "sounds", "transport") if getattr(self, n) is not None]

    def setups(self) -> list:
        """The backend's own JSON setups (ostinato.setup.Setup subclasses), for settings forms."""
        return []

    def extra_tools(self) -> list[tuple[Callable, dict]]:
        """Tools only this backend has: (async function, {"name", "description", "annotations"})."""
        return []
