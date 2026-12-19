"""What changed, told to the page at once (Server-Sent Events on /api/ui/events: ui_server).

Every change goes through Session.log (the page, Claude, a controller, the device itself), which calls changed(); the
device manager calls it when the device goes. Each open page has a Subscriber: changed() wakes it from any thread, and
the page's stream gathers what came within a moment into one event (a knob turned quickly: not one event per tick).
"""
from __future__ import annotations

import asyncio
import threading
from dataclasses import dataclass, field

MIX_KINDS = {"mix", "mute", "solo"}  # (the changes an event carries the values of: the page needs no other request)
# ... and these: "notes" (a clip's notes retouched, Session.retouch: the event carries the track's notes), "steps"
# (the sequencer's state: the event carries it). Anything else: the page reads its state again.


@dataclass
class Change:
    version: int = 0  # the session's log version (0: none)
    tracks: set[int] = field(default_factory=set)  # the tracks whose mix changed (MIX_KINDS)
    notes: set[int] = field(default_factory=set)  # the tracks whose notes were retouched ("notes")
    steps: bool = False  # the sequencer's state changed ("steps")
    other: bool = False  # something else changed: the page asks for its state again
    closing: bool = False  # the device server stops: the stream ends

    def merge(self, kind: str | None, track: int | None, version: int) -> None:
        self.version = max(self.version, version)
        if kind in MIX_KINDS and track is not None:
            self.tracks.add(track)
        elif kind == "notes" and track is not None:
            self.notes.add(track)
        elif kind == "steps":
            self.steps = True
        else:
            self.other = True


class Subscriber:
    """One page's stream: what changed since it last took it (take), and a wake-up for its loop (wait)."""

    def __init__(self, hub: "Events", loop: asyncio.AbstractEventLoop):
        self.hub, self.loop = hub, loop
        self.change = Change()
        self.pending = False
        self.flag = asyncio.Event()

    def _put(self, kind: str | None, track: int | None, version: int, closing: bool) -> None:
        with self.hub.lock:
            self.change.merge(kind, track, version)
            self.change.closing |= closing
            if self.pending:
                return
            self.pending = True
        try:
            self.loop.call_soon_threadsafe(self.flag.set)
        except RuntimeError:  # (its loop is closed)
            pass

    async def wait(self, timeout: float) -> bool:
        """Until something changed (True), or timeout (False)."""
        try:
            await asyncio.wait_for(self.flag.wait(), timeout)
            return True
        except asyncio.TimeoutError:
            return False

    def take(self) -> Change:
        with self.hub.lock:
            c, self.change, self.pending = self.change, Change(), False
            self.flag.clear()
            return c


class Events:
    def __init__(self):
        self.lock = threading.Lock()
        self.subs: set[Subscriber] = set()
        self.closing = False

    def subscribe(self) -> Subscriber:
        s = Subscriber(self, asyncio.get_running_loop())
        with self.lock:
            self.subs.add(s)
        if self.closing:
            s._put(None, None, 0, True)
        return s

    def unsubscribe(self, s: Subscriber) -> None:
        with self.lock:
            self.subs.discard(s)

    def changed(self, kind: str | None = None, track: int | None = None, version: int = 0) -> None:
        """Something changed (any thread; nothing to do while no page listens)."""
        with self.lock:
            subs = list(self.subs)
        for s in subs:
            s._put(kind, track, version, False)

    def close(self) -> None:
        """The device server stops: every stream ends (else the server waits for them)."""
        self.closing = True
        with self.lock:
            subs = list(self.subs)
        for s in subs:
            s._put(None, None, 0, True)


EVENTS = Events()
