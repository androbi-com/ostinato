"""The browser UI of the device server: its page (ostinato/ui/) and a JSON API on the same session as the MCP tools.

Security (the device server listens on 127.0.0.1 only):
- every request: the Host header must be this server's own (127.0.0.1:<port> / localhost:<port>): DNS rebinding;
- /mcp and the shim's /api/status, /api/tools, /api/shutdown: the token as "Authorization: Bearer <token>";
- the page and /api/ui/*: that header, or the session cookie, which /ui/login?key=<token> sets (HttpOnly,
  SameSite=Strict: no other site's page gets it sent) before sending the browser on to the clean address;
- writes with the cookie also need the header "X-Ostinato: 1" and, when the browser sends one, an Origin of this
  server: a page on another site cannot send that header without a CORS preflight, which is never allowed.
`ostinato-device ui` opens the login link in the browser.
"""
from __future__ import annotations

import functools
import json
import secrets
from http.cookies import SimpleCookie
from pathlib import Path
from urllib.parse import parse_qs

import anyio

UI_DIR = Path(__file__).resolve().parent / "ui"
COOKIE = "ostinato_session"
TYPES = {".html": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8",
         ".js": "text/javascript; charset=utf-8", ".mjs": "text/javascript; charset=utf-8", ".svg": "image/svg+xml"}
# the page's files: path below /ui/ -> its type (only these are served)
STATIC = {p.relative_to(UI_DIR).as_posix(): TYPES[p.suffix] for p in UI_DIR.rglob("*") if p.suffix in TYPES}
SHIM_PATHS = ("/mcp", "/api/status", "/api/tools", "/api/shutdown")


async def _send(send, status: int, body: bytes, ctype: str = "text/plain; charset=utf-8", extra=()) -> None:
    await send({"type": "http.response.start", "status": status,
                "headers": [(b"content-type", ctype.encode()), (b"cache-control", b"no-store"),
                            (b"x-content-type-options", b"nosniff"), (b"referrer-policy", b"no-referrer"),
                            *extra]})
    await send({"type": "http.response.body", "body": body})


class Gate:
    """ASGI middleware in front of everything (see the module's doc)."""

    def __init__(self, app, token: str, port: int):
        self.app = app
        self.token = token
        self.bearer = f"Bearer {token}".encode()
        self.hosts = {f"127.0.0.1:{port}".encode(), f"localhost:{port}".encode()}
        self.origins = {f"http://127.0.0.1:{port}".encode(), f"http://localhost:{port}".encode()}

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        h = dict(scope.get("headers") or [])
        path = scope.get("path", "")
        if h.get(b"host", b"") not in self.hosts:
            return await _send(send, 421, b"ostinato device server: wrong host\n")
        has_bearer = secrets.compare_digest(h.get(b"authorization", b""), self.bearer)
        if path == "/ui/login":  # the link with the key: set the cookie, go to the clean address
            key = (parse_qs(scope.get("query_string", b"").decode()).get("key") or [""])[0]
            if not secrets.compare_digest(key.encode(), self.token.encode()):
                return await _send(send, 403, b"ostinato: this link is not valid (any more). Open the UI with "
                                              b"`ostinato-device ui`.\n")
            cookie = f"{COOKIE}={self.token}; HttpOnly; SameSite=Strict; Path=/"
            return await _send(send, 303, b"", extra=[(b"location", b"/"), (b"set-cookie", cookie.encode())])
        if path.startswith(SHIM_PATHS) or not (path == "/" or path.startswith(("/ui/", "/api/ui/"))):
            if not has_bearer:
                return await _send(send, 401, b"ostinato device server: missing or wrong token\n")
            return await self.app(scope, receive, send)
        # the page and its API: the header, or the cookie
        jar = SimpleCookie()
        try:
            jar.load(h.get(b"cookie", b"").decode())
        except Exception:
            pass
        has_cookie = COOKIE in jar and secrets.compare_digest(jar[COOKIE].value.encode(), self.token.encode())
        if not (has_bearer or has_cookie):
            if path == "/":
                return await _send(send, 401, _NEEDS_LOGIN, "text/html; charset=utf-8")
            return await _send(send, 401, b'{"error": "not logged in: open the UI with `ostinato-device ui`"}',
                               "application/json")
        if scope["method"] not in ("GET", "HEAD") and not has_bearer:
            origin = h.get(b"origin")
            if h.get(b"x-ostinato") != b"1" or (origin is not None and origin not in self.origins):
                return await _send(send, 403, b'{"error": "refused"}', "application/json")
        return await self.app(scope, receive, send)


_NEEDS_LOGIN = b"""<!doctype html><meta charset="utf-8"><title>Ostinato</title>
<body style="font:16px system-ui;margin:3em;max-width:40em">
<h1>Ostinato</h1><p>Open this page with the command</p><pre>ostinato-device ui</pre>
<p>(it opens the link with the device server's key, valid while this device server runs).</p></body>"""


# ---------------------------------------------------------------------- the API

GATHER_S = 0.03  # an event: what changed within this time (a knob turned quickly: one event, not one per tick)
PING_S = 15.0  # an event stream with nothing to tell: a comment this often


def _note_namer(session, track: int, seq, rows: list[dict] | None):
    """A note's name as the page shows it: a drum voice with its pad's name (the map's), else in the track's key."""
    from .music import drums as D
    from .music import scales as SC

    if seq.kind != "drums":
        return SC.namer(session.key(track))
    by = {r["pitch"]: r for r in rows or []}

    def drum_label(p: int) -> str:
        r = by.get(p)
        if r is None:
            return D.name(p)
        return f"{r['name']} · {r['label']}" if r.get("label") else r["name"]
    return drum_label


def _notes_json(seq, name) -> list[list[dict]]:
    """The events' notes, the events in time order (as _seq_json's "events")."""
    return [[{"pitch": n.pitch, "name": name(n.pitch), "velocity": n.velocity, "level": n.level, "ratchet": n.ratchet}
             for n in e.notes] for e in sorted(seq.events, key=lambda e: e.start)]


def notes_patch(session, track: int) -> dict:
    """A retouched clip's notes, for the page to put into the events it has ("notes" events: Session.retouch). The
    events are the same (where, how long): "starts" lets the page make sure; where they differ it loads the track."""
    seq = session.read(track)
    rows = session.drum_rows(track, seq) if seq.kind == "drums" else None
    return {"starts": [float(e.start) for e in sorted(seq.events, key=lambda e: e.start)],
            "notes": _notes_json(seq, _note_namer(session, track, seq, rows)),
            "clip": session.project.track(track).active, "undo": session.undo_depth(track)}


def _seq_json(session, track: int) -> dict:
    from .model import device_data
    from .music import drums as D
    from .music import scales as SC

    seq = session.read(track)
    key = session.key(track) if seq.kind != "drums" else None
    nm = SC.namer(key)
    rows = None
    if seq.kind == "drums":  # (its layout's sounds, then the pattern's others: with the map's keys' names)
        rows = session.drum_rows(track, seq)
        for r in rows:
            r["played"] = r["key"] is not None
    step = seq.grid.step if seq.grid else None
    name = _note_namer(session, track, seq, rows)
    order = sorted(seq.events, key=lambda e: e.start)
    evs = []
    for e, notes in zip(order, _notes_json(seq, name)):
        evs.append({
            "start": float(e.start), "length": float(e.length),
            "step": int(e.start / step) if step else None, "steps": float(e.length / step) if step else None,
            "notes": notes,
            "accent": e.accent, "slide": e.slide, "muted": e.muted, "offset": float(e.offset),
            "extras": {k: v for d in device_data(e).values() for k, v in d.items()},  # (shown: the device's own)
        })
    used = sorted({n["pitch"] for e in evs for n in e["notes"]})
    if seq.kind == "drums":  # (all its layout's rows, then the pattern's others)
        voices = rows
    else:
        voices = [{"pitch": v, "name": nm(v)} for v in used]
    m = seq.meter
    lim = session.backend.writer.limits(track) if session.backend.writer is not None else None
    return {"track": track, "kind": seq.kind, "length": float(seq.length),
            "meter": {"name": str(m), "bar": float(m.bar), "beat": float(m.beat)} if m else None,
            "signature": session.signature_setting(track),
            "limits": {"grids": list(lim.grids), "max_steps": lim.max_steps} if lim else None,
            "instrument": session.instrument(track),
            "grid": {"steps": seq.grid.steps, "step": float(seq.grid.step), "name": seq.grid.name} if seq.grid else None,
            "key": SC.key_name(key) if key and key.scale != "chromatic" else None,
            "key_note": key.note if key else None,
            "voices": voices,
            **({"layout": rows, "drum_layout": session.drum_layout(track), "drum_map": session.drum_map(track)}
               if rows is not None else {}),
            "events": evs}


def hub_of(manager):
    """The controllers' hub (also where each track's algorithm and options are kept): one per manager."""
    h = getattr(manager, "hub", None)
    if h is None:
        from .surfaces.hub import Hub

        h = manager.hub = Hub(manager)
    return h


def _setup_classes(manager) -> list:
    from . import generative as G
    from .drumkit import DrumSetup
    from .settings import Settings
    from .surfaces.hub import controller_classes

    out = [Settings, DrumSetup] + [G.REGISTRY[n] for n in G.names()] + controller_classes()
    if manager.backend is not None:
        out += manager.backend.setups()
    return out


def _setup_id(cls) -> str:
    return f"{cls.folder}:{cls.name}"


def register(mcp, manager) -> None:
    """Add the page and /api/ui/* to the device server's app (`manager`: its DeviceManager)."""
    from starlette.requests import Request
    from starlette.responses import JSONResponse, Response

    async def run(fn, *a):
        return await anyio.to_thread.run_sync(lambda: fn(*a))

    def session_or_error():
        s = manager.session
        if s is None:
            return None, JSONResponse({"error": "no device detected yet"}, status_code=409)
        e = s.not_ready()
        if e:
            return None, JSONResponse({"error": e}, status_code=409)
        return s, None

    async def body(request: Request) -> dict:
        try:
            d = await request.json()
            return d if isinstance(d, dict) else {}
        except Exception:
            return {}

    def track_arg(request: Request, s) -> int:
        t = int(request.path_params["track"])
        n = len(s.tracks())
        if not 1 <= t <= n:
            raise ValueError(f"track must be 1..{n}")
        return t

    def clip_of(v) -> int | None:
        # the clip (its id) a track route works on, from the grid; None: the one the track has active
        if v is None or v == "":
            return None
        try:
            return int(v)
        except (TypeError, ValueError):
            raise ValueError(f"not a clip id: {v!r}")

    def on_clip(s, t, clip, fn, *args, **kw):
        with s.on_clip(t, clip):
            return fn(*args, **kw)

    # ---- the page
    @mcp.custom_route("/", methods=["GET"])
    async def page(request: Request):
        return Response((UI_DIR / "index.html").read_bytes(), media_type=STATIC["index.html"], headers=NO_CACHE)

    @mcp.custom_route("/ui/{name:path}", methods=["GET"])
    async def static(request: Request):
        name = request.path_params["name"]
        if name not in STATIC:
            return Response("not found", status_code=404)
        return Response((UI_DIR / name).read_bytes(), media_type=STATIC[name], headers=NO_CACHE)

    def _devices() -> list[dict]:
        """The devices to choose from: [{"id" (the setting "device"), "title", "current"}]."""
        from . import settings as S
        from .backends import DEVICES, by_name

        now = S.get("device")
        out = []
        for d in S.DEVICES:
            cls = by_name(DEVICES.get(d, ""))
            if cls is not None:
                out.append({"id": d, "title": cls.title, "current": d == now})
        return out

    # ---- state
    def mix_values(tracks: list[int]) -> dict:
        """The mix of these tracks, as the state has it (an event carries it: the page needs no other request)."""
        s = manager.session
        if s is None or s.not_ready() or not s.backend.mixer:
            return {}
        have = {t.track for t in s.tracks()}
        return {str(t): {"muted": s.track_muted(t), "solo": s.track_soloed(t),
                         "level": _mix_json(s.track_level(t)), "pan": _mix_json(s.track_pan(t))}
                for t in tracks if t in have}

    def notes_values(tracks: list[int]) -> dict:
        """The retouched tracks' notes (notes_patch)."""
        s = manager.session
        if s is None or s.not_ready():
            return {}
        have = {t.track for t in s.tracks()}
        return {str(t): notes_patch(s, t) for t in tracks if t in have}

    @mcp.custom_route("/api/ui/events", methods=["GET"])
    async def events(request: Request):
        # Server-Sent Events: {"version", "other": the page asks for its state again, "mix": {track: values},
        # "notes": {track: notes_patch}, "steps": the sequencer's state (None: off)}, as
        # soon as something changed (what came within GATHER_S: one event)
        import asyncio

        from starlette.responses import StreamingResponse

        from .events import EVENTS

        sub = EVENTS.subscribe()

        async def stream():
            try:
                yield "retry: 1000\n\n"
                while True:
                    if not await sub.wait(PING_S):
                        yield ": ping\n\n"  # (a closed page is noticed when this cannot be written)
                        continue
                    await asyncio.sleep(GATHER_S)
                    c = sub.take()
                    if c.closing:
                        return
                    data = {"version": c.version, "other": c.other}
                    if c.tracks:
                        try:
                            data["mix"] = await run(mix_values, sorted(c.tracks))
                        except Exception:
                            data["other"] = True
                    if c.notes and not c.other:  # (a full read comes anyway: it loads the notes)
                        try:
                            data["notes"] = await run(notes_values, sorted(c.notes))
                        except Exception:
                            data["other"] = True
                    if c.steps and not c.other:
                        data["steps"] = await run(hub_of(manager).steps_state, False)
                    yield f"data: {json.dumps(data)}\n\n"
            finally:
                EVENTS.unsubscribe(sub)

        return StreamingResponse(stream(), media_type="text/event-stream",
                                 headers={"cache-control": "no-store", "x-content-type-options": "nosniff"})

    @mcp.custom_route("/api/ui/state", methods=["GET"])
    async def state(request: Request):
        from . import __version__
        from .music import meter as MT

        m = manager
        s, cls = m.session, m.backend_cls
        st = m.status()
        out = {"version": __version__, "status": st, "backend": cls.title if cls else None,
               "capabilities": st.get("capabilities", []), "log_version": 0, "notes_version": 0, "tracks": [], "tempo": None,
               "tempo_range": None, "tempo_note": None, "signatures": list(MT.CHOICES),
               "algorithms": [], "playing": None, "groove": None, "devices": _devices()}
        if s is not None and s is m.session:  # (else the device was changed just now: the next poll has it)
            out["log_version"] = s.version
            out["notes_version"] = s.notes_version
            # (not connected: as without a device; the last known state is Claude's to ask for)
            if st.get("connected") and not s.not_ready():
                out["playing"] = s.playing()

                hub = hub_of(m)

                def collect():
                    from . import generative as G

                    tracks = []
                    for t in s.tracks():
                        k = s.key(t.track) if t.kind != "drums" else None
                        from .music import scales as SC

                        fixed = getattr(s.backend.sounds, "fixed", None)  # (why no sound can be chosen here now)
                        tracks.append({"track": t.track, "name": t.name, "kind": t.kind, "instrument": t.instrument,
                                       "sound_fixed": fixed(t.track) if fixed else None,
                                       "key": SC.key_name(k) if k and k.scale != "chromatic" else None,
                                       "undo": s.undo_depth(t.track),
                                       "sequences": [c.name for c in s.project.track(t.track).clips],
                                       "active": s.project.track(t.track).clip.name,
                                       "stopped": s.project.track(t.track).stopped,
                                       "muted": s.track_muted(t.track) if s.backend.mixer else None,
                                       "solo": s.track_soloed(t.track) if s.backend.mixer else None,
                                       "level": _mix_json(s.track_level(t.track)) if s.backend.mixer else None,
                                       "pan": _mix_json(s.track_pan(t.track)) if s.backend.mixer else None,
                                       "selection": hub.selection(t.track)})
                    algos = [{"name": n, "description": G.REGISTRY[n].description, "kinds": list(G.REGISTRY[n].kinds),
                              "initializes": G.REGISTRY[n].initializes, "asks": list(G.REGISTRY[n].asks),
                              "knobs": knob_layout(G.REGISTRY[n])}
                             for n in G.names()]
                    r = s.tempo_range()
                    groove = None
                    if s.groove_supported():
                        grid, why = s.groove_grid()
                        g, use, grids = s.groove(), s.groove_use(), s.grids()
                        timing = s.step_timing()  # (per step: a note's timing, in % of a step; None: no note)
                        groove = {"groove": _groove_json(g), "blocked": why,
                                  "grid": {"steps": grid.steps, "step": float(grid.step), "name": grid.name}
                                  if grid else None,
                                  "use": use.to_dict(), "playing": s.groove_tracks(),
                                  "fits_all": bool(g) and g.fits_all(list(s.playing_grids().values())),
                                  "lengths": [{"track": t, "steps": gr.steps if gr else None,
                                               "step": float(gr.step) if gr else None, "name": gr.name if gr else None,
                                               "beats": float(gr.steps * gr.step) if gr else None,
                                               "fits": bool(g) and g.fits(gr), "timing": timing.get(t, []),
                                               "stopped": s.project.track(t).stopped}
                                              for t, gr in grids.items()]}
                        from .music import grooves as GR

                        presets = s.groove_presets()
                        names = {p.name for p, _, _ in presets}
                        groove["preset"] = g.name if g is not None and g.name in names else None
                        groove["presets"] = [{"name": p.name, "label": p.label, "description": p.description,
                                              "source": p.source, "fits": fits, "compat": compat, "user": p.user}
                                             for p, fits, compat in presets]
                        groove["swing"] = GR.is_swing(g)  # (a pure swing: the swing control works on it)
                        groove["bypass"] = s.groove_bypassed()  # (every groove off for now, all kept)
                        groove["feels"] = {str(t): {"offset": float(f.offset)} for t, f in s.track_feels().items()}
                        groove["mode"] = s.groove_mode()  # ("one": one groove for all; "pool": per-track grooves)
                        shipped = {p.name for p, _, _ in presets if not p.user}
                        pool = []
                        for e in s.groove_pool():
                            pg = s.pool_grid(e.id)
                            pool.append({"id": e.id, "title": e.title, "groove": _groove_json(e.groove),
                                         "measured": e.groove.name in shipped,  # (else: the user's, or custom)
                                         "preset": e.groove.name if e.groove.name in names else None,
                                         "swing": GR.is_swing(e.groove),
                                         "grid": {"steps": pg.steps, "step": float(pg.step), "name": pg.name},
                                         "fits": [t for t, gr in grids.items() if e.groove.fits(gr)]})
                        groove["pool"] = pool
                        assign = s.groove_assign()
                        groove["assign"] = {str(t): i for t, i in assign.items() if not isinstance(i, str)}
                        groove["assign_preset"] = {str(t): i for t, i in assign.items() if isinstance(i, str)}
                        if groove["mode"] == "pool":  # (per track: the measured presets that go onto it)
                            for row in groove["lengths"]:
                                row["measured"] = s.measured_for(row["track"])
                    from . import drumkit as DK

                    sk = s.shared_key()
                    keys = {"shared": {"root": sk.root, "scale": sk.scale, "name": SC.key_name(sk)},
                            "roots": list(SC.NOTE_NAMES), "scales": list(SC.SCALES)}
                    # (the live link to the device: "on" / "waits" / "off" / "confirm": what the device has, to confirm)
                    link = {"link": s.link, "why": s.link_why,
                            "consent": s.consent() if s.link == "confirm" else None}
                    return {"active_track": hub.choices.active, "choices_version": hub.choices.version,
                            "steps": hub.steps_state(playing=False),
                            "drums": {"layouts": list(DK.layouts()), "maps": DK.map_names()},
                            "project": s.project_info(), "tracks": tracks, "keys": keys, "groove": groove, "link": link, "algorithms": algos,
                            "tempo": s.tempo(), "tempo_note": s.tempo_note(),
                            "tempo_range": {"min": r[0], "max": r[1], "step": r[2]} if r else None}
                out.update(await run(collect))
                # (last: as close to the reply as it can be; the page counts on from here)
                out["playhead"] = await run(s.playhead) if out["playing"] else None
        return JSONResponse(out)

    @mcp.custom_route("/api/ui/log", methods=["GET"])
    async def log(request: Request):
        s = manager.session
        if s is None:
            return JSONResponse({"version": 0, "events": []})
        since = int(request.query_params.get("since", 0))
        evs = s.events_since(since)[-200:]
        return JSONResponse({"version": s.version, "events": [
            {"version": e.version, "at": e.at, "kind": e.kind, "track": e.track, "source": e.source, "text": e.text}
            for e in evs]})

    @mcp.custom_route("/api/ui/track/{track}", methods=["GET"])
    async def track(request: Request):
        s, err = session_or_error()
        if err:
            return err
        try:
            t = track_arg(request, s)
            return JSONResponse(await run(on_clip, s, t, clip_of(request.query_params.get("clip")), _seq_json, s, t))
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=400)

    @mcp.custom_route("/api/ui/track/{track}/staff.svg", methods=["GET"])
    async def staff(request: Request):
        from .music import notation as N

        s, err = session_or_error()
        if err:
            return err

        def make(t):
            seq = s.read(t)
            inst = s.instrument(t)
            names = s.backend.writer.limits(t).drum_voices if s.backend.writer and seq.kind == "drums" else None
            sc, _ = N.build_score([N.Part(f"T{t} {inst}" if inst else f"Track {t}", seq,
                                          s.key(t) if seq.kind != "drums" else None, names, inst)], s.tempo())
            return N.render_svg_one(N.to_musicxml(sc), sc.ostinato_bars, 1100, 40)  # (the whole sequence, wrapped)
        try:
            t = track_arg(request, s)
            svg = await run(on_clip, s, t, clip_of(request.query_params.get("clip")), make, t)
        except Exception as e:
            return Response(f"could not draw the staff: {e!r}", status_code=500)
        return Response(svg, media_type="image/svg+xml")

    # ---- actions
    @mcp.custom_route("/api/ui/virtual", methods=["POST"])
    async def use_virtual(request: Request):
        """Start the device the settings choose (the virtual device, or Ableton Live); {"device": ...}: that one
        (kept in the settings)."""
        try:
            body = await request.json()
        except Exception:
            body = {}
        device = body.get("device") if isinstance(body, dict) else None
        try:
            await run(manager.connect, device)
        except Exception as e:
            return JSONResponse({"error": str(e)}, status_code=400)
        cls = manager.backend_cls
        return JSONResponse({"text": f"Using {cls.title if cls else 'no device'}"})

    @mcp.custom_route("/api/ui/link/confirm", methods=["POST"])
    async def confirm_link(request: Request):
        """The user confirmed: the device (Ableton Live's set) is given the project in use."""
        try:
            text = await run(manager.confirm)
        except Exception as e:
            return JSONResponse({"error": str(e)}, status_code=400)
        return JSONResponse({"text": text.splitlines()[0] if text else ""})

    @mcp.custom_route("/api/ui/disconnect", methods=["POST"])
    async def disconnect(request: Request):
        return JSONResponse({"text": await run(manager.disconnect)})

    def needs(s, cap: str):
        if getattr(s.backend, cap) is None:
            raise ValueError(f"this device cannot do that ({cap})")

    @mcp.custom_route("/api/ui/track/{track}/generate", methods=["POST"])
    async def generate(request: Request):
        s, err = session_or_error()
        if err:
            return err
        d = await body(request)
        try:
            needs(s, "writer")
            t = track_arg(request, s)
            steps = d.get("steps")
            if d.get("algorithm"):
                hub_of(manager).keep(t, d["algorithm"], d.get("options"))
            clip = clip_of(d.get("clip"))
            r = await run(lambda: on_clip(s, t, clip, s.engine.run_once, t, d.get("algorithm") or "melodic_swapper",
                                          d.get("options") or None, steps=None if steps is None else int(steps)))
            return JSONResponse({"text": f"{r['algorithm']}: " + "; ".join(r["changes"]), "scale": r["scale"]})
        except (KeyError, ValueError, TypeError) as e:
            return JSONResponse({"error": str(e)}, status_code=400)

    @mcp.custom_route("/api/ui/track/{track}/drum_preset", methods=["POST"])
    async def drum_preset(request: Request):
        # drum_beat's presets: {op: "save", name, replace, clip} keeps the clip's beat as a preset (a name taken: 409
        # unless replace); {op: "delete", name} deletes one
        s, err = session_or_error()
        if err:
            return err
        from .generative import drum_beat as DB

        d = await body(request)
        try:
            t = track_arg(request, s)
            name = str(d.get("name") or "")
            if d.get("op") == "delete":
                text = await run(DB.delete_preset, name)
            else:
                clip = clip_of(d.get("clip"))
                beat = await run(lambda: on_clip(s, t, clip, lambda: DB.capture(s.read(t))))
                text = await run(DB.save_preset, name, beat, bool(d.get("replace")))
            # (the preset to show now: the one saved, or after a delete the default)
            return JSONResponse({"text": text, "preset": DB.DrumBeat.load_config().values["preset"]})
        except FileExistsError as e:
            return JSONResponse({"error": str(e), "exists": True}, status_code=409)
        except (KeyError, ValueError, TypeError) as e:
            return JSONResponse({"error": str(e).strip("'\"")}, status_code=400)

    @mcp.custom_route("/api/ui/track/{track}/selection", methods=["POST"])
    async def selection(request: Request):
        # the track's algorithm and its options before a run, as chosen on the page ({algorithm, options}); kept on
        # the server, where a controller's knobs change them too
        s, err = session_or_error()
        if err:
            return err
        d = await body(request)
        try:
            t = track_arg(request, s)
            if not d.get("algorithm"):
                raise ValueError("algorithm?")
            await run(hub_of(manager).keep, t, str(d["algorithm"]), d.get("options"))
            return JSONResponse({"selection": hub_of(manager).selection(t)})
        except (KeyError, ValueError, TypeError) as e:
            return JSONResponse({"error": str(e)}, status_code=400)

    @mcp.custom_route("/api/ui/track/{track}/active", methods=["POST"])
    async def track_active(request: Request):
        # the active track (one at a time: what a controller's option knobs and actions work on); {active: bool}
        s, err = session_or_error()
        if err:
            return err
        d = await body(request)
        try:
            t = track_arg(request, s)
            ch = hub_of(manager).choices
            ch.set_active(t if d.get("active", True) else (None if ch.active == t else ch.active))
            return JSONResponse({"active_track": ch.active})
        except (KeyError, ValueError) as e:
            return JSONResponse({"error": str(e)}, status_code=400)

    @mcp.custom_route("/api/ui/steps/{op}", methods=["POST"])
    async def steps(request: Request):
        # the sequencer (the active track's clip as an analog sequencer, as on a controller): "mode" {on, track, page,
        # page_delta}; "press" {i (0-7 on the page), shift}; "turn" {i, what: "pitch" / "velocity", delta}; "sound" {delta or pitch} (a drum track's sound shown)
        s, err = session_or_error()
        if err:
            return err
        d = await body(request)
        h = hub_of(manager)
        op = request.path_params["op"]
        try:
            if op == "mode":
                await run(h.steps_set, d.get("on"), d.get("page"), int(d.get("page_delta", 0)), d.get("track"))
            elif op == "press":
                await run(h.steps_press, int(d["i"]), bool(d.get("shift")), "ui")
            elif op == "turn":
                if d.get("what") not in ("pitch", "velocity", "volume"):
                    raise ValueError("what: pitch, velocity or volume (a drum track's sound: all its hits)")
                await run(h.steps_turn, int(d["i"]), d["what"], int(d["delta"]), "ui")
            elif op == "sound":  # (a drum track: the sound shown, {delta} on or {pitch})
                await run(h.steps_sound, int(d.get("delta", 0)), None if d.get("pitch") is None else int(d["pitch"]))
            else:
                return JSONResponse({"error": f"no {op}"}, status_code=404)
            # (the controllers and the other pages are told by the hub: steps_changed)
            return JSONResponse({"steps": await run(h.steps_state, False), "message": h.message})
        except (KeyError, ValueError, TypeError) as e:
            return JSONResponse({"error": str(e)}, status_code=400)

    @mcp.custom_route("/api/ui/controllers", methods=["GET"])
    async def controllers(request: Request):
        return JSONResponse(await run(hub_of(manager).status))

    @mcp.custom_route("/api/ui/controllers/learn", methods=["POST"])
    async def controllers_learn(request: Request):
        # {controller, action}: the next control touched on it is bound to the action; {} stops learning;
        # {controller, action, clear: true} unbinds it
        d = await body(request)
        h = hub_of(manager)
        if d.get("clear") and d.get("controller") and d.get("action"):
            await run(h.unbind, str(d["controller"]), str(d["action"]))
            return JSONResponse({"text": f"{d['action']}: not bound"})
        h.learn(d.get("controller"), d.get("action"))
        return JSONResponse({"learning": list(h.learning) if h.learning else None})

    @mcp.custom_route("/api/ui/track/{track}/preview", methods=["POST"])
    async def generate_preview(request: Request):
        # what a run with these options would do (its plan: text, fits, lengths; or error): nothing is written
        s, err = session_or_error()
        if err:
            return err
        d = await body(request)
        try:
            t = track_arg(request, s)
            return JSONResponse(await run(on_clip, s, t, clip_of(d.get("clip")), s.engine.preview, t,
                                          d.get("algorithm") or "melodic_swapper", d.get("options") or None))
        except (KeyError, ValueError) as e:
            return JSONResponse({"error": str(e)}, status_code=400)

    @mcp.custom_route("/api/ui/track/{track}/mute", methods=["POST"])
    async def mute(request: Request):
        s, err = session_or_error()
        if err:
            return err
        d = await body(request)
        try:
            needs(s, "mixer")
            t = track_arg(request, s)
            muted = await run(s.set_track_muted, t, bool(d.get("muted", True)))
            return JSONResponse({"muted": muted, "text": f"track {t} {'muted' if muted else 'unmuted'}"})
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=400)

    @mcp.custom_route("/api/ui/track/{track}/solo", methods=["POST"])
    async def solo(request: Request):
        s, err = session_or_error()
        if err:
            return err
        d = await body(request)
        try:
            needs(s, "mixer")
            t = track_arg(request, s)
            on = await run(s.set_track_solo, t, bool(d.get("solo", True)), bool(d.get("exclusive", False)))
            return JSONResponse({"solo": on, "text": f"track {t} {'soloed' if on else 'not soloed'}"})
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=400)

    @mcp.custom_route("/api/ui/track/{track}/sounds", methods=["GET"])
    async def sounds(request: Request):
        s, err = session_or_error()
        if err:
            return err
        try:
            needs(s, "sounds")
            t = track_arg(request, s)
            choices = await run(s.sounds, t)
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=400)
        return JSONResponse({"track": t, "current": s.instrument(t),
                             "sounds": [{"group": g, "name": n} for g, n in choices]})

    @mcp.custom_route("/api/ui/track/{track}/sound", methods=["POST"])
    async def set_sound(request: Request):
        s, err = session_or_error()
        if err:
            return err
        d = await body(request)
        try:
            needs(s, "sounds")
            t = track_arg(request, s)
            before, now = await run(s.set_sound, t, str(d.get("name") or ""), d.get("group") or None)
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=400)
        return JSONResponse({"instrument": now, "text": f"track {t}: {now}" + (f" (was {before})" if before else "")})

    @mcp.custom_route("/api/ui/transport", methods=["POST"])
    async def transport(request: Request):
        """{"action": "play" | "stop" | "toggle"}"""
        s, err = session_or_error()
        if err:
            return err
        d = await body(request)
        try:
            now = await run(s.set_playing, str(d.get("action") or "toggle"))
        except (ValueError, RuntimeError) as e:
            return JSONResponse({"error": str(e)}, status_code=400)
        return JSONResponse({"playing": now, "text": "playing" if now else "stopped"})

    @mcp.custom_route("/api/ui/tempo", methods=["POST"])
    async def tempo(request: Request):
        """{"bpm": n, "relative": bool}"""
        s, err = session_or_error()
        if err:
            return err
        d = await body(request)
        try:
            needs(s, "tempo_control")
            _, now = await run(s.set_tempo, d.get("bpm"), bool(d.get("relative")))
        except (ValueError, RuntimeError) as e:
            return JSONResponse({"error": str(e)}, status_code=400)
        return JSONResponse({"tempo": now, "text": f"tempo {now:g} BPM"})

    @mcp.custom_route("/api/ui/track/{track}/mix", methods=["POST"])
    async def mix(request: Request):
        """{"level": n, "relative": bool} and / or {"pan": n}: numbers on the device's scale, or text ("-6dB")."""
        s, err = session_or_error()
        if err:
            return err
        d = await body(request)
        try:
            needs(s, "mixer")
            t = track_arg(request, s)
            out = []
            if d.get("level") is not None:
                _, a = await run(s.set_track_level, t, d["level"], bool(d.get("relative")))
                out.append(f"level {a.text}")
            if d.get("pan") is not None:
                _, a = await run(s.set_track_pan, t, d["pan"])
                out.append(f"pan {a.text}")
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=400)
        return JSONResponse({"text": f"track {t}: " + ", ".join(out) if out else "nothing to change"})

    @mcp.custom_route("/api/ui/groove", methods=["POST"])
    async def groove(request: Request):
        """{"percents": [x, ...]} (per step, % of a step, exactly) or {"values": [n, ...], "res": 64} (in 1/res of a
        step), {"straight": true}, {"custom": true},
        {"swing": %}, {"preset": name}, {"save_as": name}, {"delete_preset": name}: the one groove for all, or with
        "pool": id that groove of the pool. {"reset": true}: every groove away (the tracks' feels too).
        {"mode": "one" | "pool"}: one groove for all, or per-track grooves. {"pool_add": preset name, or "" for a
        straight one}, {"pool_remove": id}: the pool."""
        s, err = session_or_error()
        if err:
            return err
        d = await body(request)
        try:
            res = int(d.get("res") or 64)
            values = d.get("values")
            track = int(d["pool"]) if d.get("pool") is not None else None  # (the pool's groove edited; None: the one)
            if d.get("mode"):
                mode = await run(s.set_groove_mode, str(d["mode"]))
                return JSONResponse({"mode": mode, "text": "one groove for all" if mode == "one" else
                                     "per-track grooves"})
            if "pool_add" in d:
                e = await run(s.pool_add, d["pool_add"] or None)
                return JSONResponse({"pool": e.id, "text": f"{e.title} added to the pool"})
            if d.get("pool_remove") is not None:
                e = await run(s.pool_remove, int(d["pool_remove"]))
                return JSONResponse({"text": f"{e.title} removed from the pool"})
            if d.get("reset"):
                await run(s.reset_grooves)
                return JSONResponse({"groove": None, "text": "grooves reset: every track straight"})
            if "bypass" in d:
                on = await run(s.set_groove_bypass, bool(d["bypass"]))
                return JSONResponse({"bypass": on, "text": "grooves off: straight" if on else "grooves on"})
            if d.get("straight") and s.groove() is not None if track is None else d.get("straight"):
                after = await run(s.set_groove_straight, "server", track)
                return JSONResponse({"groove": _groove_json(after), "text": "every step at 0%"})
            if d.get("custom"):
                after = await run(s.set_groove_custom, "server", track)
                return JSONResponse({"groove": _groove_json(after), "text": "custom groove"})
            if d.get("swing") is not None:
                _, after = await run(s.set_groove_swing, float(d["swing"]), "server", track)
                return JSONResponse({"groove": _groove_json(after), "text": f"swing {float(d['swing']):g}%"})
            if d.get("save_as"):
                after = await run(s.save_groove_preset, str(d["save_as"]), "server", track)
                return JSONResponse({"groove": _groove_json(after), "text": f"saved as preset {d['save_as']!r}"})
            if d.get("delete_preset"):
                label = await run(s.delete_groove_preset, str(d["delete_preset"]))
                return JSONResponse({"text": f"preset {label!r} deleted"})
            if d.get("preset"):
                _, after = await run(s.set_groove_preset, str(d["preset"]), "server", track)
                return JSONResponse({"groove": _groove_json(after), "text": "groove preset set"})
            exact = d.get("percents")  # (the page: exact percents; a step it moved, on its grid)
            if d.get("straight") or (not values and not exact):
                percents = None
            elif isinstance(exact, list) and all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in exact):
                percents = list(exact)
            elif isinstance(values, list) and all(isinstance(v, int) and not isinstance(v, bool) for v in values):
                percents = [v * 100 / res for v in values]
            else:
                raise ValueError("percents: numbers (% of a step), or values: whole numbers (1/res of a step)")
            _, after = await run(s.set_groove, percents, res, "server", track)
        except (ValueError, RuntimeError, TypeError) as e:
            return JSONResponse({"error": str(e)}, status_code=400)
        return JSONResponse({"groove": _groove_json(after), "text": "groove set" if after else "straight"})

    @mcp.custom_route("/api/ui/groove/feel", methods=["POST"])
    async def groove_feel(request: Request):
        """{"track": n, "offset": n (1/64 of a sixteenth, + laid back, - pushed)}: a track's push / lay back;
        {"track": n, "assign": id or null}: per-track grooves, the pool's groove it plays (null: straight);
        {"track": n, "assign_preset": name}: a measured preset, played as it is."""
        s, err = session_or_error()
        if err:
            return err
        d = await body(request)
        try:
            t = int(d["track"])
            if d.get("assign_preset"):
                what = await run(s.assign_groove, t, None, str(d["assign_preset"]))
                return JSONResponse({"text": f"track {t}: {what}"})
            if "assign" in d:
                what = await run(s.assign_groove, t, int(d["assign"]) if d["assign"] is not None else None)
                return JSONResponse({"text": f"track {t}: " + (what or "straight")})
            f = await run(s.set_track_feel, t, int(d["offset"]))
        except (ValueError, RuntimeError, TypeError, KeyError) as e:
            return JSONResponse({"error": str(e)}, status_code=400)
        return JSONResponse({"feel": f.to_dict(), "text": f"track {t}: feel set"})

    @mcp.custom_route("/api/ui/groove/use", methods=["POST"])
    async def groove_use(request: Request):
        """{"all": bool} and / or {"track": n, "on": bool}: which tracks play the groove; {"none": true}: none (the
        groove is kept)."""
        s, err = session_or_error()
        if err:
            return err
        d = await body(request)
        try:
            all_tracks = bool(d["all"]) if "all" in d else None
            tracks = {int(d["track"]): bool(d.get("on"))} if "track" in d else None
            if d.get("none"):
                all_tracks, tracks = False, {t.track: False for t in s.tracks()}
            use = await run(s.set_groove_use, all_tracks, tracks)
        except (ValueError, RuntimeError, TypeError) as e:
            return JSONResponse({"error": str(e)}, status_code=400)
        return JSONResponse({"use": use.to_dict(), "text": "groove on all tracks" if use.all else
                             "groove on " + (", ".join(f"track {t}" for t in use.tracks) or "no track")})

    @mcp.custom_route("/api/ui/track/{track}/undo", methods=["POST"])
    async def undo(request: Request):
        s, err = session_or_error()
        if err:
            return err
        try:
            needs(s, "writer")
            d = await body(request)
            t = track_arg(request, s)
            label = await run(on_clip, s, t, clip_of(d.get("clip")), s.undo, t)
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=400)
        return JSONResponse({"text": f"undid {label}" if label else "nothing to undo"})

    @mcp.custom_route("/api/ui/audition", methods=["POST"])
    async def audition(request: Request):
        """{"note": 36, "channel": 10, "velocity": 100}: one note to listen to (a device that can: the virtual one)."""
        fn = getattr(manager.backend, "audition", None)
        if fn is None:
            return JSONResponse({"error": "this device cannot play a single note"}, status_code=400)
        d = await body(request)
        try:
            out = await run(fn, int(d["note"]), int(d.get("channel") or 10), int(d.get("velocity") or 100))
        except (ValueError, TypeError, KeyError, OSError) as e:
            return JSONResponse({"error": str(e)}, status_code=400)
        return JSONResponse({"output": out})

    @mcp.custom_route("/api/ui/key", methods=["POST"])
    async def key(request: Request):
        """{"root": "D", "scale": "dorian"}: the project's key; with "track": n, the key of the clip it plays (its
        own), or "shared": true for that clip to have the project's key again."""
        s, err = session_or_error()
        if err:
            return err
        d = await body(request)
        try:
            t = d.get("track")
            if t is not None:
                t = int(t)
            what, notes = await run(s.set_key, t, d.get("root"), d.get("scale"), bool(d.get("shared")))
        except (ValueError, TypeError, OSError) as e:
            return JSONResponse({"error": str(e)}, status_code=400)
        return JSONResponse({"text": what + "".join(f" ({n})" for n in notes)})

    @mcp.custom_route("/api/ui/track/{track}/drums", methods=["POST"])
    async def drums(request: Request):
        """A drum track's {"layout"} and / or {"map"} ("default": the drums settings')."""
        s, err = session_or_error()
        if err:
            return err
        d = await body(request)
        try:
            t = track_arg(request, s)
            text = await run(s.set_drums, t, d.get("layout"), d.get("map"), "ui")
        except (ValueError, KeyError) as e:
            return JSONResponse({"error": str(e)}, status_code=400)
        hub_of(manager).call(lambda: None)  # (the controllers: the sequencer's sounds)
        return JSONResponse({"text": text})

    @mcp.custom_route("/api/ui/track/{track}/signature", methods=["POST"])
    async def signature(request: Request):
        """{"signature": "auto" | "6/8" ...}"""
        s, err = session_or_error()
        if err:
            return err
        d = await body(request)
        try:
            t = track_arg(request, s)
            clip = clip_of(d.get("clip"))

            def go():
                with s.on_clip(t, clip):
                    _, now = s.set_signature(t, str(d.get("signature") or ""))
                    return s.signature_setting(t), now
            setting, now = await run(go)
        except (ValueError, OSError) as e:
            return JSONResponse({"error": str(e)}, status_code=400)
        return JSONResponse({"signature": setting, "meter": str(now), "text": f"track {t}: {now}"})

    @mcp.custom_route("/api/ui/track/{track}/length", methods=["POST"])
    async def length(request: Request):
        """{"steps": n} and / or {"div": "1/16"}"""
        s, err = session_or_error()
        if err:
            return err
        d = await body(request)
        try:
            needs(s, "writer")
            t = track_arg(request, s)
            clip = clip_of(d.get("clip"))

            def go():
                with s.on_clip(t, clip):
                    _, removed = s.set_length(t, d.get("steps"), d.get("div") or None)
                    return removed, s.read(t).grid
            removed, g = await run(go)
        except (ValueError, RuntimeError) as e:
            return JSONResponse({"error": str(e)}, status_code=400)
        return JSONResponse({"text": f"track {t}: {g.steps} steps of {g.name}"
                             + (f" ({removed} note(s) past the end removed: Undo brings them back)" if removed else "")})

    @mcp.custom_route("/api/ui/track/{track}/clip_key", methods=["POST"])
    async def clip_key(request: Request):
        """{"clip": id, "root": "D", "scale": "dorian"}: the clip's own key (one of them alone keeps the other);
        {"clip": id, "own": false}: it has the project's key again."""
        s, err = session_or_error()
        if err:
            return err
        d = await body(request)
        try:
            t = track_arg(request, s)
            clip = clip_of(d.get("clip"))
            if clip is None:
                raise ValueError("clip?")
            what, notes = await run(s.set_clip_key, t, clip, d.get("root"), d.get("scale"), d.get("own", True) is not False)
        except (ValueError, TypeError, OSError) as e:
            return JSONResponse({"error": str(e)}, status_code=400)
        return JSONResponse({"text": what + "".join(f" ({n})" for n in notes)})

    @mcp.custom_route("/api/ui/track/{track}/clear", methods=["POST"])
    async def clear(request: Request):
        s, err = session_or_error()
        if err:
            return err
        d = await body(request)
        try:
            needs(s, "writer")
            t = track_arg(request, s)
            clip = clip_of(d.get("clip"))
            rep, removed, what = await run(on_clip, s, t, clip, s.clear, t, bool(d.get("keep_length", True)),
                                           d.get("note_only") or None)
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=400)
        return JSONResponse({"text": f"cleared {what}: {removed} note(s) removed"})

    # ---- settings
    # ---- saved sequences
    def loaded_json(s) -> dict | None:
        x = s.loaded
        if x is None:
            return None
        return {"name": x.name, "path": str(x.path), "summary": x.summary()}

    @mcp.custom_route("/api/ui/states", methods=["GET"])
    async def states_list(request: Request):
        from . import states as ST

        s = manager.session
        xs = await run(ST.list_states, s.project if s is not None else None)
        return JSONResponse({"dir": str(ST.states_dir()), "states": xs,
                             "project": await run(s.project_info) if s is not None else None,
                             "loaded": await run(loaded_json, s) if s is not None else None})

    @mcp.custom_route("/api/ui/states/{op}", methods=["POST"])
    async def states_op(request: Request):
        """save {name, note, overwrite} (a scene; a file path: an export of the project), load {name} (a scene
        is started; a file is taken in as a scene first), show {name} (what it holds, against what plays now),
        delete {name} (a scene, or a file)."""
        from . import states as ST

        s, err = session_or_error()
        if err:
            return err
        d = await body(request)
        op = request.path_params["op"]
        name = str(d.get("name") or "")
        try:
            if op == "save":
                x, w = await run(s.save_state, name, d.get("note") or None, bool(d.get("overwrite")))
                return JSONResponse({"text": f"saved {x.name!r}" + (f" ({'; '.join(w)})" if w else "")})
            if op == "load":
                out = await run(s.load_state, name)
                return JSONResponse({"text": f"loaded {name!r}: " + "; ".join(out[1:] or out), "lines": out,
                                     "loaded": await run(loaded_json, s)})
            if op == "show":
                x = await run(ST.read, name, s.project)
                return JSONResponse({"name": x.name, "summary": x.summary(),
                                     "compare": await run(s.compare_state, name)})
            if op == "delete":
                if not ST.is_file(name):
                    out = await run(s.delete_sequence, name, "ui")
                    return JSONResponse({"text": out[0], "lines": out})
                p = await run(ST.delete, name)
                return JSONResponse({"text": f"deleted {p.name}"})
        except (ST.StateError, ValueError, OSError) as e:
            return JSONResponse({"error": str(e)}, status_code=400)
        return JSONResponse({"error": f"no such operation: {op}"}, status_code=404)

    @mcp.custom_route("/api/ui/project/{op}", methods=["POST"])
    async def project_op(request: Request):
        """open_sequence {name, launch?} (a scene is started; launch: the playback too, while nothing plays), new_sequence {name?} (a scene of empty sequences, started),
        save {} (what the tracks play becomes the current scene), rename {name, new}, duplicate {new} (what the
        tracks play, as copies, saved as a new scene, which becomes the current one), delete_sequence {name},
        move_sequence {name, to} (to place `to`, 1-based), new {name?} (an empty project),
        open {name} (another project), save_as {name?, scenes?} (the project, or only some of its scenes, as a new
        project, which is then in use), adopt_folder {} (create the projects folder and move the projects there),
        add_track {kind: melodic / drums}, remove_track {track} (the ones after it move up one),
        track_sequence {track, action: play {name, launch?} / stop / new {name?} / duplicate {name?} / rename {name, new} /
        delete {name} / move {name, to}} (a track's own sequences),
        move_track {track, to} (it becomes track `to`; the ones between move one place),
        cell {scene | new_row: true, track, action: new {name?} / clear / paste {src_track, src} / delete} (the grid:
        what a scene starts in a track), empty_sequence {name?} (a scene that starts nothing yet, not started),
        duplicate_scene {name} (copies of its clips in the next free row, not started)."""
        from . import projects as PJ
        from . import states as ST

        s, err = session_or_error()
        if err:
            return err
        d = await body(request)
        op = request.path_params["op"]
        name = str(d.get("name") or "").strip() or None
        try:
            if op == "open_sequence":
                out = await run(s.load_state, name or "")
                if d.get("launch"):  # (the grid's ▶: while nothing plays, the playback starts)
                    out += [x for x in [await run(s.launch_playback, "ui")] if x]
                return JSONResponse({"text": f"scene {name!r}", "lines": out})
            if op == "new_sequence":
                out = await run(s.new_sequence, name)
                return JSONResponse({"text": out[0], "lines": out})
            if op == "save":
                x, w = await run(s.save_state, None, None, True)
                return JSONResponse({"text": f"{x.name!r} saved"})
            if op == "rename":
                return JSONResponse({"text": await run(s.rename_sequence, name or "", str(d.get("new") or ""))})
            if op == "duplicate":  # (no name: what plays, as a new scene, if it is not the current one's)
                new = PJ.check_name(str(d.get("new")), "scene") if d.get("new") else None
                if new and s.project.has_scene(new):
                    raise ST.StateError(f"a scene {new!r} exists")
                x, _ = await run(s.save_state, new, None, False)
                return JSONResponse({"text": f"saved as {x.name!r}"})
            if op == "move_sequence":
                return JSONResponse({"text": await run(s.move_sequence, name or "", int(d.get("to") or 0), "ui")})
            if op == "delete_sequence":
                out = await run(s.delete_sequence, name or "")
                return JSONResponse({"text": out[0], "lines": out})
            if op == "adopt_folder":
                return JSONResponse({"text": await run(s.adopt_folder)})
            if op == "track_sequence":
                n, action = int(d.get("track") or 0), str(d.get("action") or "")
                seq_name = str(d.get("name") or "")
                if action == "play":
                    out = await run(s.play_sequence, n, seq_name, "ui")
                    if d.get("launch"):  # (a grid cell: while nothing plays, the playback starts)
                        out += [x for x in [await run(s.launch_playback, "ui")] if x]
                elif action == "stop":
                    out = await run(s.stop_track, n, "ui")
                elif action in ("new", "duplicate"):
                    out = await run(s.new_track_sequence, n, seq_name or None, action == "duplicate", "ui")
                elif action == "rename":
                    out = [await run(s.rename_track_sequence, n, seq_name, str(d.get("new") or ""), "ui")]
                elif action == "delete":
                    out = await run(s.delete_track_sequence, n, seq_name, "ui")
                elif action == "move":
                    out = [await run(s.move_track_sequence, n, seq_name, int(d.get("to") or 0), "ui")]
                else:
                    return JSONResponse({"error": f"no such action: {action!r}"}, status_code=400)
                return JSONResponse({"text": out[0], "lines": out})
            if op == "cell":
                out = await run(s.cell, None if d.get("new_row") else str(d.get("scene") or ""), int(d.get("track") or 0),
                                str(d.get("action") or ""), name, d.get("src_track"), d.get("src"), "ui")
                return JSONResponse({"text": out[0], "lines": out})
            if op == "duplicate_scene":
                return JSONResponse({"text": await run(s.duplicate_scene, name or "", "ui")})
            if op == "empty_sequence":
                return JSONResponse({"text": await run(s.new_empty_scene, name, "ui")})
            if op == "add_track":
                kind = "drums" if d.get("kind") == "drums" else "melodic"
                n = await run(s.add_track, kind, "ui")
                return JSONResponse({"text": f"track {n} added ({kind})", "track": n})
            if op == "remove_track":
                n = int(d.get("track") or 0)
                text = await run(s.remove_track, n, "ui")
                hub_of(manager).choices.removed(n)
                return JSONResponse({"text": text})
            if op == "move_track":
                from .project import moved_to

                n, to = int(d.get("track") or 0), int(d.get("to") or 0)
                text = await run(s.move_track, n, to, "ui")
                if n != to:
                    hub_of(manager).choices.renumbered(lambda x: moved_to(x, n, to))
                return JSONResponse({"text": text})
            if op == "new":
                out = await run(s.new_project, name)
                return JSONResponse({"text": out[0], "lines": out})
            if op == "save_as":
                sc = d.get("scenes")
                out = await run(s.save_project_as, name, [str(x) for x in sc] if isinstance(sc, list) else None, "ui")
                return JSONResponse({"text": out[0], "lines": out})
            if op == "open":
                out = await run(s.open_project, name or "")
                return JSONResponse({"text": out[0], "lines": out})
        except (PJ.ProjectError, ST.StateError, ValueError, OSError) as e:
            return JSONResponse({"error": str(e)}, status_code=400)
        return JSONResponse({"error": f"no such operation: {op}"}, status_code=404)

    @mcp.custom_route("/api/ui/setups", methods=["GET"])
    async def setups(request: Request):
        def collect():
            out = []
            for cls in _setup_classes(manager):
                d = cls.describe()
                d["id"] = _setup_id(cls)
                d["title"] = {":settings": "Ostinato", "virtual_gm:device": "Virtual device",
                               "ableton_live:device": "Ableton Live"}.get(d["id"], cls.name.replace("_", " "))
                if d["id"].startswith("controllers:"):
                    d["title"] = cls.title
                d["group"] = ("General" if d["id"] == ":settings" else "Controllers" if d["id"].startswith("controllers:") else "Algorithms" if d["id"].startswith("generators:")
                              else "Device")
                out.append(d)
            return out
        return JSONResponse({"setups": await run(collect)})

    def find_setup(sid: str):
        return next((c for c in _setup_classes(manager) if _setup_id(c) == sid), None)

    @mcp.custom_route("/api/ui/setups/{sid}", methods=["GET", "PUT", "DELETE"])
    async def setup_save(request: Request):
        cls = find_setup(request.path_params["sid"])
        if cls is None:
            return JSONResponse({"error": "no such setup"}, status_code=404)
        if request.method == "GET":  # (one setup: e.g. for an algorithm's options before a run)
            d = await run(cls.describe)
            d["id"] = request.path_params["sid"]
            return JSONResponse(d)
        if request.method == "DELETE":
            conf = await run(cls.reset)
        else:
            d = await body(request)
            conf = await run(cls.save, d.get("values") or {})
        from .settings import Settings

        if cls is Settings:  # (another device chosen: used at once)
            try:
                await run(manager.follow_settings)
            except Exception as e:
                conf.notes.append(f"the device: {e}")
        from .drumkit import DrumSetup

        if cls is DrumSetup and manager.session is not None:  # (the drum tracks' map may have changed: sent again)
            try:
                await run(manager.session.resend_drums)
            except Exception as e:
                conf.notes.append(f"the drum tracks: {e}")
        applied = getattr(manager.backend, "setup_changed", None)  # (a backend that uses its settings at once)
        if applied is not None:
            try:
                await run(applied, cls)
            except Exception as e:
                conf.notes.append(f"not applied: {e}")
        return JSONResponse({"values": conf.values, "notes": conf.notes, "source": conf.source,
                             "exists": conf.path.exists()})


# the page's files are asked for again on every load (a browser keeps none from an older version of Ostinato)
NO_CACHE = {"Cache-Control": "no-cache"}


def _groove_json(g) -> dict | None:
    # name: the preset it is (None: a custom groove)
    # values: on the page's editing grid (1/64 of a step, the sliders); percents: exactly
    return {"values": [round(v * 64) for v in g.values], "res": 64, "percents": g.percents, "step": float(g.step),
            "name": g.name} if g else None


def _mix_json(m) -> dict | None:
    if m is None:
        return None
    return {"value": m.value, "min": m.min, "max": m.max, "text": m.text, "db": m.to_db(), "db_zero": m.db_zero,
            "db_step": m.db_step, "inactive": m.inactive}


def ui_url(info: dict) -> str:
    return f"{info['url']}/ui/login?key={info['token']}"


@functools.cache
def knob_layout(cls) -> list[str | None]:
    """An algorithm's option at each of a controller's 16 knobs (the page numbers its options so): fixed, as shipped."""
    from .surfaces.params import layout

    return layout(cls.defaults(), cls.asks, cls.knobs)
