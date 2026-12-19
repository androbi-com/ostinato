"""The connection to Ostinato's Remote Script inside Ableton Live: JSON lines over TCP on this computer (see
remote_script/Ostinato/__init__.py for the other end).

It connects only when asked (`connect`: one attempt), never by itself: not when Live is started meanwhile, not after
the connection was lost (the user asks again: see connection.md). `on_up` is called when it is connected, `on_down`
when it is lost. `request` waits for the reply; `send` does not (writes: the script takes
requests in order, so a later request sees them); the replies of either may carry an error, which `on_error` gets.
Events from the script go to `on_event`.
"""
from __future__ import annotations

import itertools
import json
import logging
import socket
import threading
import time
from typing import Any, Callable

log = logging.getLogger("ostinato.live")

GREETING_S = 3.0  # the script greets within a tick (100 ms); Live may be busy loading a set


class LiveGone(RuntimeError):
    pass


class LiveLink:
    def __init__(self, host: str, port: int, on_event: Callable[[dict], None], on_up: Callable[[], None],
                 on_down: Callable[[str], None], on_error: Callable[[str], None] | None = None):
        self.host, self.port = host, port
        self.on_event, self.on_up, self.on_down = on_event, on_up, on_down
        self.on_error = on_error or (lambda text: log.warning("Live: %s", text))
        self._sock: socket.socket | None = None
        self._wlock = threading.Lock()
        self._ids = itertools.count(1)
        self._waiting: dict[int, dict] = {}  # id -> {"done": Event, "reply": dict | None}
        self._wanted = False
        self._clock = threading.Lock()  # (one attempt at a time)
        self.error: str | None = None  # why it is not connected (the last attempt, or why it was lost)

    @property
    def connected(self) -> bool:
        return self._sock is not None

    # ---- life: one attempt each time it is asked (connect); never again by itself (Live started meanwhile, or
    # the connection lost: the user asks again)
    def connect(self) -> bool:
        """Connect now, if it is not connected: one attempt (Live answers at once, or it is not there). -> whether
        it is connected. on_up is called (on this thread) when it is."""
        with self._clock:
            self._wanted = True
            if self._sock is not None:
                return True
            try:
                s = socket.create_connection((self.host, self.port), timeout=1.0)
                s.settimeout(None)
                s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            except OSError as e:
                self.error = (f"Ableton Live does not answer on port {self.port}: is Live running, with the "
                              f"control surface \"Ostinato\" chosen in its settings? ({e.strerror or e})")
                return False
            first, rest, why = self._greeting(s)
            if why:
                self.error = why
                s.close()
                return False
            self.error = None
            self._sock = s
            threading.Thread(target=self._read, args=(s, rest), name="ostinato-live-read", daemon=True).start()
        try:
            self.on_up()
        except Exception:
            log.exception("Live connected: taking it")
        return True

    start = connect  # (the same: one attempt)

    def stop(self) -> None:
        self._wanted = False
        self._drop("closed")

    def _greeting(self, s: socket.socket) -> tuple[dict | None, bytes, str | None]:
        """The script's first line: hello, or busy (it has another client and closes this connection).
        -> (that message, what came after it, why not connected or None)."""
        buf = b""
        s.settimeout(GREETING_S)
        try:
            while b"\n" not in buf:
                data = s.recv(1 << 16)
                if not data:
                    return None, b"", "Ableton Live closed the connection"
                buf += data
            line, rest = buf.split(b"\n", 1)
            msg = json.loads(line.decode("utf-8"))
        except (OSError, ValueError) as e:
            return None, b"", f"Ableton Live does not greet on port {self.port} ({e})"
        finally:
            s.settimeout(None)
        if msg.get("event") == "busy":
            return msg, b"", str(msg.get("text") or "Ableton Live is used by another client")
        return msg, rest, None

    def _read(self, s: socket.socket, buf: bytes = b"") -> None:
        why = "Ableton Live closed the connection"
        try:
            while True:
                while b"\n" in buf:
                    line, buf = buf.split(b"\n", 1)
                    if line.strip():
                        self._take(json.loads(line.decode("utf-8")))
                data = s.recv(1 << 16)
                if not data:
                    break
                buf += data
        except (OSError, ValueError) as e:
            why = f"the connection to Ableton Live ended ({e})"
        if self._sock is s:
            self._drop(why)

    def _drop(self, why: str) -> None:
        s, self._sock = self._sock, None
        if s is None:
            return
        try:
            s.close()
        except OSError:
            pass
        for w in list(self._waiting.values()):
            w["done"].set()
        self._waiting.clear()
        self.error = why
        if self._wanted:
            try:
                self.on_down(why)
            except Exception:
                log.exception("Live gone")

    def _take(self, msg: dict) -> None:
        if "event" in msg:
            try:
                self.on_event(msg)
            except Exception:
                log.exception("an event from Live: %s", msg.get("event"))
            return
        w = self._waiting.pop(msg.get("id"), None)
        if w is None:
            if not msg.get("ok", True):
                self.on_error(str(msg.get("error")))
            return
        w["reply"] = msg
        w["done"].set()

    # ---- talking
    def _send(self, msg: dict) -> None:
        s = self._sock
        if s is None:
            raise LiveGone(self.error or "Ableton Live is not connected")
        try:
            with self._wlock:
                s.sendall((json.dumps(msg) + "\n").encode("utf-8"))
        except OSError as e:
            self._drop(f"the connection to Ableton Live ended ({e})")
            raise LiveGone(self.error) from e

    def send(self, cmd: str, **args: Any) -> None:
        """A request whose reply is not waited for (an error in it goes to on_error)."""
        self._send({"id": next(self._ids), "cmd": cmd, **args})

    def request(self, cmd: str, timeout: float = 5.0, **args: Any) -> dict:
        """A request, and its result. LiveGone: not connected (or lost meanwhile); RuntimeError: Live refused it."""
        i = next(self._ids)
        w = {"done": threading.Event(), "reply": None}
        self._waiting[i] = w
        try:
            self._send({"id": i, "cmd": cmd, **args})
            if not w["done"].wait(timeout):
                raise LiveGone(f"Ableton Live did not answer {cmd!r} in {timeout:g} s")
        finally:
            self._waiting.pop(i, None)
        r = w["reply"]
        if r is None:
            raise LiveGone(self.error or "the connection to Ableton Live ended")
        if not r.get("ok"):
            raise RuntimeError(f"Ableton Live: {r.get('error')}")
        return r.get("result") or {}
