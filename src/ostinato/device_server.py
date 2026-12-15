"""`ostinato-device`: the device server, the one process that talks to the device.

    ostinato-device                    run it here (a terminal window; Ctrl+C stops it and releases the device)
    ostinato-device stop               stop the one that runs
    ostinato-device ui                 open its browser UI (http://127.0.0.1:<port>/)
    ostinato-device status             is it running, is the device connected

It runs the device, the virtual device (ostinato.backends.virtual_gm: a sequencer inside this computer), with a session
(ostinato.session): the generic tools its capabilities allow (ostinato.tools) and its own are served next to the
device server's (ostinato_status, ostinato_connect, ostinato_disconnect, ostinato_list_midi_ports). It starts with the
device server; ostinato_disconnect closes it (its patterns are kept), ostinato_connect starts it again.
(Hardware devices were found on the MIDI ports by probing once: see DeviceFM-1.md.)

MCP over HTTP at http://127.0.0.1:<port>/mcp (default port 5317, OSTINATO_HTTP_PORT or --port), on this computer only.
Every request needs the token from `device.json` in the setup folder (ostinato.config; written at start, removed at the
end); Host and Origin must be this computer's, so web pages cannot reach it. The tool list is also saved to
`tools.json` there, for the `ostinato-mcp` shim to show while the device server is not running. One device server at a
time: a second start says where the first one runs.

Settings: `settings.json` in the setup folder (ostinato.settings; the page's Settings tab), each also an environment
variable that wins over the file: OSTINATO_HTTP_PORT, OSTINATO_LOG, OSTINATO_STAFF_NAMES. Only in the environment: OSTINATO_CONFIG_DIR.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import secrets
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

from . import __version__
from .config import config_dir

log = logging.getLogger("ostinato.device")

DEFAULT_PORT = 5317

INSTRUCTIONS = """\
Ostinato: an Ableton-inspired session player for experimenting with generative algorithms, through the ostinato
device server. Its project (tracks, clips, scenes) plays on the device the settings choose: the virtual device, a
sequencer inside this computer, or Ableton Live (ostinato_connect switches).
Start with ostinato_status: it says whether the device runs, and gives an overview (tracks are numbered from 1).
ostinato_disconnect closes the device (the project stays); ostinato_connect starts it again.
The device server starts with no device and an empty project (kept as a new project once it is changed): the user
chooses the device (ask them, then ostinato_connect(device=...)). Ableton Live is written to only once the user
confirms it (ostinato_connect(confirm=True)).
"""


def info_path() -> Path:
    return config_dir() / "device.json"


def tools_cache_path() -> Path:
    return config_dir() / "tools.json"


def read_info() -> dict | None:
    """The running device server's address and token (None: none was started, or it ended)."""
    try:
        return json.loads(info_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _api(info: dict, path: str, method: str = "GET", timeout: float = 5.0) -> dict:
    req = urllib.request.Request(info["url"] + path, method=method,
                                 headers={"Authorization": f"Bearer {info['token']}"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


# ---------------------------------------------------------------------- the device in use

class DeviceManager:
    """Runs the device (the virtual device) with a session, and registers the generic tools its capabilities allow
    (ostinato.tools) plus its own on `mcp`. It starts with the device server; closed (disconnect) and started again
    (connect) while it runs.

    Without a device the tools are the virtual device's, each answering that none is connected: a client that does
    not read a changed tool list again (Claude Code) then has them when it runs again."""

    def __init__(self, mcp):
        self.mcp = mcp
        self.backend = None
        self.backend_cls = None
        self.session = None
        self.closed = False  # the user closed the device (or it could not start)
        self.tools_version = 0
        self._lock = threading.RLock()  # starting and closing
        self._stop = threading.Event()
        self._last_session = None  # (the next one takes over its log)
        self._tool_names: list[str] = []
        self._seen_device = None  # the setting "device" as last acted on (follow_settings: only a change of it)
        self.fresh = False  # no device chosen yet since the device server started

    # ---- the device server's life
    def start(self) -> None:
        """At the device server's start: no device, an empty project (in its folder once it is changed). The user
        chooses the device (the page, or ostinato_connect): it is given this project (Ableton Live only once the
        user confirms it)."""
        from . import settings as S

        self._seen_device = S.get("device")
        self._idle(empty=True)
        self.closed = True
        self.fresh = True

    def stop(self) -> None:
        self._stop.set()
        with self._lock:
            self._end(self.backend, self.session)

    @staticmethod
    def _end(backend, session) -> None:
        if session is not None:
            session.close()  # (the patterns stay)
        if backend is not None:
            try:
                backend.stop()
            except Exception:
                log.exception("stopping the backend")

    def is_virtual(self) -> bool:
        cls = self.backend_cls
        return cls is not None and cls.virtual

    # ---- the device in use
    def _load(self, cls) -> None:
        """Use this backend from now on, instead of the one in use (if any)."""
        from .session import Session

        with self._lock:
            log.info("using %s", cls.title)
            backend = cls()
            backend.start()  # (first: if it fails, what is in use stays in use)
            old = (self.backend, self.session)
            session = Session(backend, previous=self._last_session)
            self.backend, self.backend_cls, self.session = backend, cls, session
            session.log("connection", None, f"using {cls.title}")
            self._use_tools(session)
            self._end(*old)

    def _idle(self, empty: bool = False) -> None:
        """No device (any more). empty: the first time, with an empty project (Session's empty)."""
        from .backends import virtual_class
        from .session import Session

        with self._lock:
            old = (self.backend, self.session)
            self.backend = self.backend_cls = self.session = None
            from .events import EVENTS

            EVENTS.changed()  # (the page: no device now)
            cls = virtual_class()
            if cls is not None:
                idle = Session(cls(), previous=self._last_session, empty=empty)  # (never started: its tools say so)
                self._use_tools(idle)
                idle.close()
            self._end(*old)

    def _use_tools(self, session) -> None:
        from . import tools

        for n in self._tool_names:
            self.mcp.remove_tool(n)
        self._tool_names = tools.register(self.mcp, session)
        self._last_session = session
        self.save_tools()

    # ---- the tool list, for the shim
    def tool_list(self) -> dict:
        tools = asyncio.run(self.mcp.list_tools())  # (a worker thread: no event loop here)
        instr = INSTRUCTIONS + ("\n" + self.backend.instructions if self.backend is not None else "")
        return {"version": __version__, "backend": self.backend_cls.name if self.backend_cls else None,
                "capabilities": self.backend.capabilities() if self.backend else [],
                "instructions": instr, "tools": [t.model_dump(mode="json", by_alias=True, exclude_none=True)
                                                 for t in tools]}

    def save_tools(self) -> None:
        try:
            data = self.tool_list()
            self.tools_version = hash(json.dumps(data, sort_keys=True)) & 0x7FFFFFFF
            data["tools_version"] = self.tools_version
            p = tools_cache_path()
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(json.dumps(data, indent=1), encoding="utf-8")
        except Exception:
            log.exception("saving the tool list")

    # ---- what the device-level tools say
    def status_text(self) -> str:
        from . import tools

        backend, cls, session = self.backend, self.backend_cls, self.session
        if backend is not None and session is not None:
            wait = ("\n\nNOT LINKED YET: " + session.confirm_text()) if session.link == "confirm" else ""
            return (f"{cls.title}: {backend.connection.status().get('firmware') or cls.firmware}.\n\n"
                    + backend.connection.overview() + tools.status_lines(session) + wait)
        if self.fresh:
            return ("No device is connected yet (the project in use is empty). Ask the user which device plays it: "
                    "ostinato_connect(device=\"virtual\") (General MIDI sounds on this computer) or "
                    "ostinato_connect(device=\"ableton live\"); or they choose it on the page.")
        return "The device is closed (its patterns are kept): ostinato_connect starts it."

    def connect(self, device: str | None = None) -> str:
        """Start the device the settings choose (device: choose this one first, "virtual" / "ableton live"), or
        connect it again."""
        from . import settings as S
        from .backends import configured_class

        if device is not None:
            device = device.strip().lower()
            if device not in S.DEVICES:
                raise ValueError(f"no device {device!r} (devices: {', '.join(S.DEVICES)})")
            if S.Settings.load_config().values["device"] != device:
                S.Settings.save({**S.Settings.load_config().values, "device": device})
        with self._lock:
            self.closed = self.fresh = False
            self._seen_device = S.get("device")
            cls = configured_class()
            if cls is None:
                raise RuntimeError("no device is available")
            if self.backend_cls is not cls:
                try:
                    self._load(cls)
                except Exception:
                    self.closed = self.backend is None
                    raise
            out = self.backend.connection.connect()
            s = self.session
            if s is not None and s.link == "confirm":
                out += "\n\n" + s.confirm_text()
            return out

    def follow_settings(self) -> None:
        """The settings were saved: where they choose another device than before, that one (other settings
        saved are no choice of a device: the one in use stays)."""
        from . import settings as S
        from .backends import configured_class

        with self._lock:
            if S.get("device") == self._seen_device:
                return
            if not self.closed and self.backend_cls is not None and configured_class() is not self.backend_cls:
                self.connect()
            self._seen_device = S.get("device")

    def use_virtual(self) -> str:
        """Work with the virtual device from now on."""
        return self.connect("virtual")

    def confirm(self) -> str:
        """The user confirmed that the device (Ableton Live's set) is given Ostinato's project."""
        with self._lock:
            s = self.session
            if s is None:
                return "The device is closed: ostinato_connect starts it."
            return "\n".join(s.confirm_link())

    def disconnect(self) -> str:
        with self._lock:
            if self.backend is None:
                return "The device is closed already."
            self._idle()
            self.closed = True
            return "The device is closed; its patterns are kept. ostinato_connect starts it again."

    def status(self) -> dict:
        backend, cls = self.backend, self.backend_cls
        d = {"backend": cls.name if cls else None,
             "capabilities": backend.capabilities() if backend else [],
             "closed": self.closed, "fresh": self.fresh, "virtual": bool(cls and cls.virtual),
             "started": cls is not None,
             "tools_version": self.tools_version}
        if backend is not None:
            d.update(backend.connection.status())
        else:
            d.update({"connected": False, "port": None, "firmware": None, "sync": "closed"})
        return d


def build_mcp(manager_ref: dict):
    """The device server's MCP endpoint with its device-level tools (the backend's are added on detection)."""
    import anyio
    from mcp.server.mcpserver import MCPServer
    from mcp.types import ToolAnnotations

    mcp = MCPServer("ostinato", instructions=INSTRUCTIONS, version=__version__)
    ro = ToolAnnotations(readOnlyHint=True, openWorldHint=False)

    async def run(fn, *a):
        return await anyio.to_thread.run_sync(lambda: fn(*a))

    @mcp.tool(annotations=ro)
    async def ostinato_status() -> str:
        """Does the device run, and an overview of it (its tracks, tempo...)."""
        return await run(manager_ref["m"].status_text)

    @mcp.tool()
    async def ostinato_connect(device: str | None = None, confirm: bool = False) -> str:
        """Start the device, or start it again. All other tools then work on it.
        device: choose it first (kept in the settings): "virtual" (a sequencer inside this computer that plays with
        General MIDI sounds, or sends the notes to an instrument of yours: as many tracks as the project has, melodic
        or drums, up to 1024 steps each) or "ableton live" (Ableton Live plays the project with its own tracks and
        instruments, through Ostinato's Remote Script: Live's n-th MIDI track, its first clip slot). Without it: the
        device the settings choose.
        Ableton Live is not written to until the user confirms it: this answers what Live's set has and what would
        be replaced. Tell the user; only after they agree, call again with confirm=True (Ostinato's project is then
        written into Live's set, and the set is marked as that project's)."""
        def use():
            try:
                m = manager_ref["m"]
                if confirm and device is None and m.session is not None and m.session.link == "confirm":
                    return m.confirm()
                out = m.connect(device)
                if confirm:
                    out += "\n\n" + m.confirm()
                return out
            except Exception as e:
                log.exception("the device")
                return f"The device could not be started: {e}"
        return await run(use)

    @mcp.tool()
    async def ostinato_disconnect() -> str:
        """Close the device (e.g. to free its MIDI output for another program). Ostinato's project stays as it is.
        ostinato_connect starts it again."""
        return await run(manager_ref["m"].disconnect)

    @mcp.tool(annotations=ro)
    async def ostinato_list_midi_ports() -> str:
        """List the MIDI input and output ports this computer has (e.g. for the virtual device's output)."""
        from .midi import list_ports

        try:
            p = await run(list_ports)
        except Exception as e:
            return f"Could not list MIDI ports: {e}"
        return "Inputs:\n" + "\n".join(f"  {x}" for x in p["inputs"]) + "\nOutputs:\n" + "\n".join(
            f"  {x}" for x in p["outputs"])

    return mcp


# ---------------------------------------------------------------------- the commands

def run(port: int) -> int:
    from .owner import OwnerLock

    lock = OwnerLock(name="device", label=f"port {port}")
    if not lock.acquire():
        info = read_info()
        where = f" at {info['url']}" if info else ""
        print(f"An ostinato device server is already running{where} ({lock.holder_text()}). "
              "Stop it with: ostinato-device stop", file=sys.stderr)
        return 1

    import uvicorn
    from mcp.server.transport_security import TransportSecuritySettings
    from starlette.requests import Request
    from starlette.responses import JSONResponse

    token = secrets.token_urlsafe(24)
    url = f"http://127.0.0.1:{port}"
    ref: dict = {}
    mcp = build_mcp(ref)
    manager = DeviceManager(mcp)
    ref["m"] = manager
    holder: dict = {}
    started = time.time()

    @mcp.custom_route("/api/status", methods=["GET"])
    async def api_status(request: Request):
        return JSONResponse({"pid": os.getpid(), "url": url, "since": started, "version": __version__,
                             **manager.status()})

    @mcp.custom_route("/api/tools", methods=["GET"])
    async def api_tools(request: Request):
        try:
            return JSONResponse(json.loads(tools_cache_path().read_text(encoding="utf-8")))
        except (OSError, ValueError):
            return JSONResponse({"tools": [], "instructions": INSTRUCTIONS, "tools_version": 0})

    @mcp.custom_route("/api/shutdown", methods=["POST"])
    async def api_shutdown(request: Request):
        srv = holder.get("server")
        if srv is not None:
            from .events import EVENTS

            EVENTS.close()  # (the pages' event streams end: else the server waits for them)
            srv.should_exit = True
        return JSONResponse({"stopping": True})

    from . import ui_server

    ui_server.register(mcp, manager)  # (the page and /api/ui/*: before the app is built)
    hosts = [f"127.0.0.1:{port}", f"localhost:{port}"]
    app = mcp.streamable_http_app(
        stateless_http=True, json_response=True,
        transport_security=TransportSecuritySettings(
            enable_dns_rebinding_protection=True, allowed_hosts=hosts,
            allowed_origins=[f"http://{h}" for h in hosts]))
    app = ui_server.Gate(app, token, port)
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning", lifespan="on",
                                           timeout_graceful_shutdown=3))  # (Ctrl+C: open event streams not waited for)
    holder["server"] = server

    manager.start()
    ui_server.hub_of(manager).start()  # (MIDI controllers: their ports opened when they are there)

    def warm():  # music21's first import takes a few seconds: not on the first staff request
        try:
            from .music import notation

            notation.warm()  # (under notation.LOCK: a staff request meanwhile waits for it)
        except Exception:
            log.exception("warming up the notation failed")
    threading.Thread(target=warm, name="ostinato-warm", daemon=True).start()
    path = info_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"url": url, "port": port, "token": token, "pid": os.getpid(), "since": started}),
                    encoding="utf-8")
    print(f"ostinato device server on {url}  (Ctrl+C or `ostinato-device stop` to stop)", flush=True)
    print(f"setup folder: {path.parent}", flush=True)
    print(f"browser UI: `ostinato-device ui` (or open {url}/ui/login?key=...)", flush=True)
    print(f"device: {manager.backend_cls.title if manager.backend_cls else 'none'}", flush=True)
    try:
        server.run()
        if not server.started:
            print(f"Could not listen on port {port} (another program uses it?). Try --port.", file=sys.stderr)
            return 1
    finally:
        print("stopping: closing the device ...", flush=True)
        ui_server.hub_of(manager).stop()
        manager.stop()
        try:
            if (read_info() or {}).get("pid") == os.getpid():
                path.unlink()
        except OSError:
            pass
        lock.release()
        print("stopped.", flush=True)
    return 0


def _process_exe(pid: int) -> str | None:
    """The program file of a running process (Windows; elsewhere /proc), None when not known."""
    try:
        if sys.platform == "win32":
            import ctypes
            from ctypes import wintypes

            k = ctypes.windll.kernel32
            h = k.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
            if not h:
                return None
            try:
                buf = ctypes.create_unicode_buffer(32768)
                n = wintypes.DWORD(len(buf))
                return buf.value if k.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n)) else None
            finally:
                k.CloseHandle(h)
        return os.path.realpath(f"/proc/{pid}/exe")
    except OSError:
        return None


def stop(if_mine: bool = False) -> int:
    """Stop the running device server. if_mine: only one that is this program (the installer's uninstall must not
    stop a developer's own device server)."""
    info = read_info()
    if not info:
        print("No ostinato device server is running.")
        return 0
    if if_mine:
        exe = _process_exe(int(info.get("pid") or 0))
        if exe is None or os.path.normcase(os.path.dirname(exe)) != os.path.normcase(os.path.dirname(sys.executable)):
            print(f"The running device server is another program ({exe or 'not known'}): left alone.")
            return 0
    try:
        _api(info, "/api/shutdown", "POST")
    except (urllib.error.URLError, OSError) as e:
        print(f"No ostinato device server answers at {info['url']} ({e}); it is not running.")
        return 0
    for _ in range(50):  # (it releases the device, then ends)
        time.sleep(0.2)
        try:
            _api(info, "/api/status", timeout=0.5)
        except (urllib.error.URLError, OSError):
            print("The ostinato device server stopped.")
            return 0
    print("The ostinato device server was asked to stop but still answers.", file=sys.stderr)
    return 1


def open_ui() -> int:
    """Open the running device server's browser UI (the link with its key sets the browser's session cookie)."""
    import webbrowser

    from .ui_server import ui_url

    info = read_info()
    if not info:
        print("No ostinato device server is running: start it with `ostinato-device`.")
        return 1
    url = ui_url(info)
    if not webbrowser.open(url):
        print(f"Open this in your browser: {url}")
    else:
        print(f"Opened {info['url']}/ in your browser.")
    return 0


def status() -> int:
    info = read_info()
    if not info:
        print("No ostinato device server is running.")
        return 1
    try:
        s = _api(info, "/api/status")
    except (urllib.error.URLError, OSError) as e:
        print(f"No ostinato device server answers at {info['url']} ({e}).")
        return 1
    since = time.strftime("%H:%M", time.localtime(s.get("since", 0)))
    if s.get("connected"):
        dev = f"{'virtual device' if s.get('virtual') else s.get('firmware')} ({s.get('port')})"
    elif s.get("backend"):
        dev = f"device not connected ({s.get('sync')})"
    elif s.get("fresh"):
        dev = "no device yet (choose one on the page, or ostinato_connect)"
    else:
        dev = "the device is closed (ostinato_connect starts it)"
    ver = s.get("version")
    if ver and ver != __version__:
        dev += f"  [it runs ostinato {ver}, this is {__version__}: restart it to use this version]"
    print(f"ostinato device server on {s['url']} (pid {s.get('pid')}, since {since}): {dev}")
    return 0


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="ostinato-device", description="The ostinato device server: the one process that talks "
                                                                 "to the device.")
    ap.add_argument("command", nargs="?", default="run", choices=["run", "stop", "status", "ui"])
    from . import settings as S

    ap.add_argument("--port", type=int, default=S.get("http_port"), help="the HTTP port (default 5317)")
    ap.add_argument("--if-mine", action="store_true",
                    help="stop: only a device server that is this program (e.g. the installed one)")
    args = ap.parse_args(argv)
    logging.basicConfig(stream=sys.stderr, level=S.get("log_level"),
                        format="%(asctime)s %(name)s %(levelname)s %(message)s")
    if args.command == "stop":
        sys.exit(stop(args.if_mine))
    if args.command == "status":
        sys.exit(status())
    if args.command == "ui":
        sys.exit(open_ui())
    sys.exit(run(args.port))


if __name__ == "__main__":
    main()
