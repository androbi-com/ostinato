# Ostinato's Remote Script for Ableton Live (11 and later): lets Ostinato's device server use Live as its device.
#
# Installed by Ostinato into the User Library's "Remote Scripts" folder; chosen in Live's Settings, Link, Tempo & MIDI:
# Control Surface "Ostinato" (no input or output port needed).
#
# Ostinato's track n is Live's n-th MIDI track (audio and group tracks are skipped), and the first clip slot of each
# (the first scene's row) is Ostinato's: it writes the pattern of the clip a track plays there, and reads it back when
# it is edited in Live. Every other clip is left alone.
#
# It listens on 127.0.0.1 (the port in config.json next to this file, else 9888) for one client at a time, JSON
# lines both ways: requests {"id": n, "cmd": "...", ...}, replies {"id": n, "ok": true, "result": {...}} or
# {"id": n, "ok": false, "error": "..."}, and, unasked, events {"event": "...", ...}. Live's objects are only touched on
# Live's own thread: the socket is looked at there too, without blocking, every update_display
# (about every 100 ms).
#
# Live 11 runs Python 3.7: nothing newer here.
from __future__ import absolute_import, print_function, unicode_literals

import json
import math
import os
import socket

import Live
from _Framework.ControlSurface import ControlSurface

PROTOCOL = 1
VERSION = "1.2.0"  # (Ostinato installs a newer copy when this changes)
DEFAULT_PORT = 9888
BIG = 100000.0  # beats: "the whole clip" for note queries

# Clip.launch_quantization
Q_NONE, Q_BAR, Q_HALF, Q_BEAT, Q_EIGHTH, Q_SIXTEENTH = 1, 5, 6, 8, 10, 12
Q_BEATS = {Q_HALF: 2.0, Q_BEAT: 1.0, Q_EIGHTH: 0.5, Q_SIXTEENTH: 0.25}
APPLY_LEAD_S = 0.17  # a switch is made this long before its beat (a tick is 100 ms)


def create_instance(c_instance):
    return Ostinato(c_instance)


def _port():
    try:
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "config.json")) as f:
            return int(json.load(f).get("port", DEFAULT_PORT))
    except Exception:
        return DEFAULT_PORT


def _db(param):
    """A mixer volume as Live shows it, in dB (None: -inf)."""
    text = param.str_for_value(param.value)
    try:
        return float(text.replace("dB", "").strip())
    except ValueError:
        return None


class Ostinato(ControlSurface):
    def __init__(self, c_instance):
        ControlSurface.__init__(self, c_instance)
        self._song = self.song()
        self._client = None
        self._inbuf = b""
        self._outbuf = b""
        self._bound = []  # (remove function, listener)
        self._rebind = False
        self._dirty = {"notes": set(), "mix": set()}
        self._tracks_changed = False
        self._scheduled = []  # [{"at", "q", "writes", "fire", "job"}]
        self._last = {"playing": None, "tempo": None}
        self._song.add_tracks_listener(self._on_tracks)
        self._song.add_is_playing_listener(self._noop)
        self._bind()
        self._port = _port()
        self._server = None
        try:
            srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            srv.bind(("127.0.0.1", self._port))
            srv.listen(1)
            srv.setblocking(False)
            self._server = srv
            self.log_message("Ostinato %s: listening on 127.0.0.1:%d" % (VERSION, self._port))
        except Exception as e:
            self.log_message("Ostinato: cannot listen on port %d: %s" % (self._port, e))

    def disconnect(self):
        self._unbind()
        for remove, fn in ((self._song.remove_tracks_listener, self._on_tracks),
                           (self._song.remove_is_playing_listener, self._noop)):
            try:
                remove(fn)
            except Exception:
                pass
        self._drop()
        if self._server is not None:
            try:
                self._server.close()
            except Exception:
                pass
            self._server = None
        ControlSurface.disconnect(self)

    def _noop(self):
        pass

    # ------------------------------------------------------------------ the connection
    # All on Live's thread, without blocking: Live gives other Python threads little time, so the socket is looked at
    # in every tick (accept, read what came, write what can go).
    def _accept(self):
        if self._server is None:
            return
        try:
            conn, _ = self._server.accept()
        except (BlockingIOError, socket.error):
            return
        if self._client is not None:
            # One client at a time, the first: a newest-wins rule would have two clients that reconnect by themselves
            # (two Ostinatos) take Live from each other every few seconds.
            try:
                conn.sendall((json.dumps({"event": "busy", "text": "Live is already used by another Ostinato "
                                          "(or another program on port %d)" % self._port}) + "\n").encode("utf-8"))
            except Exception:
                pass
            try:
                conn.close()
            except Exception:
                pass
            return
        conn.setblocking(False)
        try:
            conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        except Exception:
            pass
        self._client, self._inbuf, self._outbuf = conn, b"", b""
        self._say({"event": "hello", "version": VERSION, "protocol": PROTOCOL})

    def _drop(self):
        c, self._client = self._client, None
        self._inbuf = self._outbuf = b""
        if c is not None:
            try:
                c.close()
            except Exception:
                pass

    def _receive(self):
        """The requests that came (complete lines)."""
        c = self._client
        if c is None:
            return []
        while True:
            try:
                data = c.recv(1 << 16)
            except (BlockingIOError, socket.timeout):
                break
            except socket.error:
                self._drop()
                return []
            if not data:
                self._drop()
                return []
            self._inbuf += data
        out = []
        while b"\n" in self._inbuf:
            line, self._inbuf = self._inbuf.split(b"\n", 1)
            if line.strip():
                try:
                    out.append(json.loads(line.decode("utf-8")))
                except ValueError:
                    self._say({"event": "error", "text": "not JSON: %r" % line[:80]})
        return out

    def _send(self):
        c = self._client
        while c is not None and self._outbuf:
            try:
                n = c.send(self._outbuf)
            except (BlockingIOError, socket.timeout):
                return
            except socket.error:
                self._drop()
                return
            self._outbuf = self._outbuf[n:]

    def _say(self, msg):
        if self._client is not None:
            self._outbuf += (json.dumps(msg) + "\n").encode("utf-8")

    # ------------------------------------------------------------------ Live's thread
    def update_display(self):
        ControlSurface.update_display(self)
        try:
            self._tick()
        except Exception as e:
            self.log_message("Ostinato: %s" % e)

    def _tick(self):
        self._accept()
        if self._rebind:
            self._rebind = False
            self._bind()
        for msg in self._receive():
            self._handle(msg)
        self._run_scheduled()
        self._events()
        self._send()

    def _handle(self, msg):
        cmd = msg.get("cmd")
        fn = getattr(self, "_cmd_" + str(cmd), None)
        try:
            if fn is None:
                raise ValueError("no command %r" % cmd)
            self._say({"id": msg.get("id"), "ok": True, "result": fn(msg)})
        except Exception as e:
            self._say({"id": msg.get("id"), "ok": False, "error": "%s: %s" % (type(e).__name__, e)})

    def _events(self):
        if self._tracks_changed:
            self._tracks_changed = False
            self._say({"event": "tracks"})
        for kind in ("notes", "mix"):
            if self._dirty[kind]:
                self._say({"event": kind, "tracks": sorted(self._dirty[kind])})
                self._dirty[kind] = set()
        s = self._song
        if s.is_playing != self._last["playing"]:
            self._last["playing"] = s.is_playing
            if not s.is_playing:
                self._flush_scheduled()  # (stopped in Live: a switch on its way is not left for later)
            self._say({"event": "transport", "playing": s.is_playing})
        if s.tempo != self._last["tempo"]:
            self._last["tempo"] = s.tempo
            self._say({"event": "tempo", "tempo": s.tempo})
        if s.is_playing:
            self._say({"event": "pos", **self._position()})

    # ------------------------------------------------------------------ listeners
    def _on_tracks(self):
        self._tracks_changed = True
        self._rebind = True

    def _listen(self, obj, prop, fn):
        getattr(obj, "add_%s_listener" % prop)(fn)
        self._bound.append((getattr(obj, "remove_%s_listener" % prop), fn))

    def _unbind(self):
        for remove, fn in self._bound:
            try:
                remove(fn)
            except Exception:
                pass
        self._bound = []

    def _bind(self):
        self._unbind()
        for i, t in enumerate(self._midi_tracks()):
            n = i + 1
            mix = lambda n=n: self._dirty["mix"].add(n)
            notes = lambda n=n: self._dirty["notes"].add(n)
            self._listen(t, "mute", mix)
            self._listen(t, "solo", mix)
            self._listen(t.mixer_device.volume, "value", mix)
            self._listen(t.mixer_device.panning, "value", mix)
            if len(t.clip_slots):
                slot = t.clip_slots[0]
                self._listen(slot, "has_clip", lambda n=n: self._clip_changed(n))
                if slot.has_clip and slot.clip.is_midi_clip:
                    self._listen(slot.clip, "notes", notes)
                    self._listen(slot.clip, "loop_end", notes)

    def _clip_changed(self, n):
        self._dirty["notes"].add(n)
        self._rebind = True

    # ------------------------------------------------------------------ tracks
    def _midi_tracks(self):
        return [t for t in self._song.tracks if t.has_midi_input and not t.is_foldable]

    def _track(self, n):
        tracks = self._midi_tracks()
        if not 1 <= int(n) <= len(tracks):
            raise ValueError("no MIDI track %s (Live has %d)" % (n, len(tracks)))
        return tracks[int(n) - 1]

    def _clip(self, n):
        t = self._track(n)
        if not len(t.clip_slots):
            raise ValueError("the set has no scene")
        slot = t.clip_slots[0]
        return t, slot, (slot.clip if slot.has_clip else None)

    @staticmethod
    def _instrument(t):
        devs = list(t.devices)
        inst = next((d for d in devs if d.type == Live.Device.DeviceType.instrument), None)
        d = inst or (devs[0] if devs else None)
        return (d.name if d is not None else None), bool(d is not None and d.can_have_drum_pads)

    def _track_info(self, n, t):
        inst, drums = self._instrument(t)
        slot = t.clip_slots[0] if len(t.clip_slots) else None
        clip = slot.clip if slot is not None and slot.has_clip else None
        return {"track": n, "name": t.name, "instrument": inst, "drum_rack": drums, "mute": t.mute, "solo": t.solo,
                "db": _db(t.mixer_device.volume), "pan": t.mixer_device.panning.value,
                "clip": None if clip is None else {"length": clip.loop_end, "playing": clip.is_playing,
                                                   "midi": clip.is_midi_clip, "name": clip.name}}

    def _position(self):
        s = self._song
        pp = {}
        for i, t in enumerate(self._midi_tracks()):
            if len(t.clip_slots) and t.clip_slots[0].has_clip:
                c = t.clip_slots[0].clip
                if c.is_playing:
                    pp[str(i + 1)] = c.playing_position
        return {"playing": s.is_playing, "beat": s.current_song_time, "tempo": s.tempo,
                "signature": [s.signature_numerator, s.signature_denominator], "clips": pp}

    # ------------------------------------------------------------------ commands
    def _cmd_hello(self, m):
        app = Live.Application.get_application()
        return {"version": VERSION, "protocol": PROTOCOL,
                "live": "%d.%d.%d" % (app.get_major_version(), app.get_minor_version(), app.get_bugfix_version())}

    def _cmd_state(self, m):
        s = self._song
        return {"tempo": s.tempo, "signature": [s.signature_numerator, s.signature_denominator],
                "playing": s.is_playing, "beat": s.current_song_time,
                "tracks": [self._track_info(i + 1, t) for i, t in enumerate(self._midi_tracks())]}

    def _cmd_ensure_tracks(self, m):
        """At least m["count"] MIDI tracks: new ones at the end, named from m["names"]."""
        names = m.get("names") or []
        made = 0
        while len(self._midi_tracks()) < int(m["count"]):
            n = len(self._midi_tracks())
            self._song.create_midi_track(-1)
            t = self._song.tracks[len(self._song.tracks) - 1]
            if n < len(names):
                t.name = names[n]
            made += 1
        self._rebind = True
        return {"made": made, **self._cmd_state(m)}

    @staticmethod
    def _set_length(clip, length):
        clip.looping = True
        if length >= clip.loop_end:
            clip.end_marker = length
            clip.loop_end = length
        else:
            clip.loop_end = length
            clip.end_marker = length
        if clip.loop_start != 0.0:
            clip.loop_start = 0.0
        if clip.start_marker != 0.0:
            clip.start_marker = 0.0

    def _write(self, w):
        t, slot, clip = self._clip(w["track"])
        length = float(w["length"])
        if clip is None:
            slot.create_clip(length)
            clip = slot.clip
            self._rebind = True
        if not clip.is_midi_clip:
            raise ValueError("track %s's first clip is not a MIDI clip" % w["track"])
        self._set_length(clip, length)
        clip.remove_notes_extended(0, 128, 0.0, BIG)
        specs = [Live.Clip.MidiNoteSpecification(pitch=int(p), start_time=float(st), duration=float(d),
                                                 velocity=float(v), mute=bool(mu))
                 for p, st, d, v, mu in w["notes"]]
        if specs:
            clip.add_new_notes(tuple(specs))
        if w.get("name"):
            clip.name = w["name"]
        return len(specs)

    def _cmd_write(self, m):
        return {"notes": self._write(m)}

    def _cmd_read(self, m):
        t, slot, clip = self._clip(m["track"])
        if clip is None or not clip.is_midi_clip:
            return {"length": None, "notes": []}
        notes = clip.get_notes_extended(0, 128, 0.0, BIG)
        return {"length": clip.loop_end, "loop_start": clip.loop_start, "name": clip.name,
                "notes": [[n.pitch, n.start_time, n.duration, n.velocity, n.mute] for n in notes]}

    def _fire(self, tracks, q):
        for n in tracks:
            try:
                t, slot, clip = self._clip(n)
            except ValueError:
                continue
            if clip is None:
                continue
            if q is not None:
                try:
                    clip.launch_quantization = q
                except Exception as e:
                    self.log_message("Ostinato: launch quantization %s: %s" % (q, e))
            slot.fire()

    def _cmd_play(self, m):
        """From the first beat: the first clip of these tracks."""
        s = self._song
        self._flush_scheduled()
        if s.is_playing:
            s.stop_playing()
        s.current_song_time = 0.0
        self._fire(m.get("fire") or [], Q_NONE)
        s.start_playing()
        return {"playing": True}

    def _cmd_stop(self, m):
        self._song.stop_playing()
        self._flush_scheduled()
        return {"playing": False}

    def _flush_scheduled(self):
        """Switches on their way: their writes now (nothing is launched)."""
        jobs, self._scheduled = self._scheduled, []
        for job in jobs:
            self._apply(job, fire=False)

    def _cmd_schedule(self, m):
        """Writes and launches made together at a beat ("at"; None: now), the launches quantized by "q"."""
        job = {"at": m.get("at"), "q": m.get("q"), "writes": m.get("writes") or [], "fire": m.get("fire") or [],
               "job": m.get("job")}
        if job["at"] is None or not self._song.is_playing:
            self._apply(job, fire=self._song.is_playing)
            return {"at": None}
        self._scheduled.append(job)
        return {"at": job["at"]}

    def _run_scheduled(self):
        if not self._scheduled:
            return
        s = self._song
        now = s.current_song_time
        lead = APPLY_LEAD_S * s.tempo / 60.0
        due = []
        for job in self._scheduled:
            qb = Q_BEATS.get(job["q"], 4.0 * s.signature_numerator / s.signature_denominator)
            if job["q"] == Q_NONE:
                qb = lead
            if now >= job["at"] - min(lead, 0.8 * qb):
                due.append(job)
        for job in due:
            self._scheduled.remove(job)
            self._apply(job)

    def _apply(self, job, fire=True):
        errors = []
        for w in job["writes"]:
            try:
                self._write(w)
            except Exception as e:
                errors.append("track %s: %s" % (w.get("track"), e))
        if fire:
            self._fire(job["fire"], job.get("q"))
        self._say({"event": "switched", "at": job.get("at"), "job": job.get("job"), "errors": errors})

    def _cmd_tempo(self, m):
        self._song.tempo = float(m["tempo"])
        return {"tempo": self._song.tempo}

    def _cmd_mix(self, m):
        t = self._track(m["track"])
        if "mute" in m:
            t.mute = bool(m["mute"])
        if "solo" in m:
            t.solo = bool(m["solo"])
        if "pan" in m:
            t.mixer_device.panning.value = max(-1.0, min(1.0, float(m["pan"])))
        if "db" in m:
            self._set_db(t.mixer_device.volume, m["db"])
        return self._track_info(int(m["track"]), t)

    @staticmethod
    def _set_db(param, db):
        if db is None:
            param.value = param.min
            return
        lo, hi = param.min, param.max
        for _ in range(30):
            mid = (lo + hi) / 2.0
            text = param.str_for_value(mid)
            try:
                v = float(text.replace("dB", "").strip())
            except ValueError:
                v = -math.inf
            if v < float(db):
                lo = mid
            else:
                hi = mid
        param.value = (lo + hi) / 2.0

    def _cmd_position(self, m):
        return self._position()
