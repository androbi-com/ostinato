"""The browser UI's routes on a running device server (the virtual device, silent): login, cookie, security checks, the API."""
import http.client
import json
import re
import time
from urllib.parse import urljoin

import pytest

from ostinato import device_server as daemon
from conftest import wait_for
from test_daemon import free_port, start_daemon


class Client:
    def __init__(self, port, cookie=None):
        self.port, self.cookie = port, cookie

    def req(self, method, path, body=None, headers=None, host=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=60)
        hd = {"Host": host or f"127.0.0.1:{self.port}"}
        if self.cookie:
            hd["Cookie"] = self.cookie
        if body is not None:
            hd["Content-Type"] = "application/json"
        hd.update(headers or {})
        c.request(method, path, body=json.dumps(body) if body is not None else None, headers=hd)
        r = c.getresponse()
        data = r.read()
        c.close()
        return r.status, {k.lower(): v for k, v in r.getheaders()}, data

    def json(self, method, path, body=None, write=True):
        hd = {"X-Ostinato": "1"} if method != "GET" and write else {}
        st, _, data = self.req(method, path, body, hd)
        return st, json.loads(data) if data and data[:1] in (b"{", b"[") else data


@pytest.fixture
def ui(tmp_path, monkeypatch):
    monkeypatch.setenv("OSTINATO_CONFIG_DIR", str(tmp_path))
    port = free_port()
    p = start_daemon(tmp_path, port)
    info = daemon.read_info()
    st, hd, _ = Client(port).req("GET", f"/ui/login?key={info['token']}")
    assert st == 303 and hd["location"] == "/"
    cookie = hd["set-cookie"]
    assert "HttpOnly" in cookie and "SameSite=Strict" in cookie
    yield Client(port, cookie.split(";")[0]), port, info
    daemon.stop()
    p.wait(15)


def test_login_and_checks(ui):
    c, port, info = ui
    anon = Client(port)
    st, _, body = anon.req("GET", "/")
    assert st == 401 and b"ostinato-device ui" in body
    assert anon.req("GET", "/ui/login?key=wrong")[0] == 403
    assert anon.req("GET", "/api/ui/state")[0] == 401
    st, hd, body = c.req("GET", "/")
    assert st == 200 and b"Ostinato" in body
    assert c.req("GET", "/ui/app.js")[0] == 200 and c.req("GET", "/ui/../device_server.py")[0] == 404
    assert c.req("GET", "/api/ui/state", host="evil.example:80")[0] == 421  # DNS rebinding
    assert c.req("GET", "/api/status")[0] == 401  # (the shim's routes: the bearer token only)
    assert c.req("POST", "/api/ui/track/1/undo", {})[0] == 403  # (a write without X-Ostinato)
    st, _, _ = c.req("POST", "/api/ui/track/1/undo", {}, {"X-Ostinato": "1", "Origin": "http://evil.example"})
    assert st == 403


def test_page_modules(ui):
    """Every module the page loads is served, as JavaScript: the import map's, and what each file imports."""
    c, _, _ = ui
    _, _, page = c.req("GET", "/")
    names = json.loads(re.search(r'<script type="importmap">(.*?)</script>', page.decode(), re.S).group(1))["imports"]
    todo, seen = ["/ui/app.js", *names.values()], set()
    while todo:
        path = todo.pop()
        if path in seen:
            continue
        seen.add(path)
        st, hd, body = c.req("GET", path)
        assert st == 200 and hd["content-type"].startswith("text/javascript"), path
        for m in re.findall(r"""\bfrom\s*"([^"]+)";""", body.decode()):
            todo.append(names[m] if m in names else urljoin(path, m))
            assert m in names or m.startswith("./"), f"{path} imports {m}"
    assert {"/ui/store.js", "/ui/grid.js", "/ui/clip.js", "/ui/mainmenu.js", "/ui/vendor/preact.mjs"} <= seen
    # the Session tab is the first, shown at the start (the Tracks tab of before is gone)
    html = page.decode()
    assert re.search(r'data-tab="session" aria-selected="true">Session<', html) and 'data-tab="tracks"' not in html
    assert re.search(r'<section id="tab-session" class="tab">', html)
    assert c.req("GET", "/ui/vendor/README.md")[0] == 404 and c.req("GET", "/ui/vendor/../../tools.py")[0] == 404
    assert Client(c.port).req("GET", "/ui/vendor/preact.mjs")[0] == 401


def test_state_tracks_staff(ui):
    c, _, _ = ui
    st, s = c.json("GET", "/api/ui/state")
    assert st == 200 and s["backend"].startswith("Virtual device") and len(s["tracks"]) == 4
    assert {"writer", "mixer"} <= set(s["capabilities"]) and "controls" not in s
    assert all(t["muted"] is False for t in s["tracks"])
    assert [a["name"] for a in s["algorithms"]][:10] == ["chord_progression", "chord_melody", "bass_line",
                                                    "drum_beat", "repeat_part", "melodic_swapper", "rhythmic_swapper",
                                                    "rhythm_align", "rhythm_reshaper", "transpose"]
    assert [a["name"] for a in s["algorithms"] if a["initializes"]] == ["chord_progression", "chord_melody",
                                                                              "bass_line", "drum_beat"]
    assert [a["name"] for a in s["algorithms"] if "drums" in a["kinds"]][0] == "drum_beat"
    st, t = c.json("GET", "/api/ui/track/1")
    assert st == 200 and t["grid"]["steps"] == 16 and t["events"][0]["notes"][0]["name"] == "C4"
    st, d = c.json("GET", "/api/ui/track/4")
    assert d["kind"] == "drums" and any(v["name"] == "KICK" for v in d["voices"])
    st, hd, svg = c.req("GET", "/api/ui/track/1/staff.svg")
    assert st == 200 and hd["content-type"].startswith("image/svg") and b"<svg" in svg
    assert c.json("GET", "/api/ui/track/9")[0] == 400


def test_choosing_the_device(ui, tmp_path):
    """The devices to choose from are in the state; starting one chooses it (and keeps it in the settings)."""
    c, _, _ = ui
    (tmp_path / "ableton_live").mkdir(exist_ok=True)  # (Live on a port where nothing answers: never the user's Live)
    (tmp_path / "ableton_live" / "device.json").write_text(json.dumps({"port": free_port(),
                                                                       "user_library": str(tmp_path / "lib")}))
    (tmp_path / "lib").mkdir()
    _, s = c.json("GET", "/api/ui/state")
    assert [(d["id"], d["current"]) for d in s["devices"]] == [("virtual", True), ("ableton live", False)]
    assert [d["title"] for d in s["devices"]] == ["Virtual device", "Ableton Live"]
    st, r = c.json("POST", "/api/ui/virtual", {"device": "ableton live"})
    assert st == 200 and r["text"] == "Using Ableton Live"
    _, s = c.json("GET", "/api/ui/state")
    assert s["backend"] == "Ableton Live" and not s["status"]["connected"]
    assert [d["id"] for d in s["devices"] if d["current"]] == ["ableton live"]
    assert c.json("POST", "/api/ui/virtual", {"device": "nothing"})[0] == 400
    st, r = c.json("POST", "/api/ui/virtual", {"device": "virtual"})
    assert st == 200 and r["text"] == "Using Virtual device"
    assert wait_for(lambda: c.json("GET", "/api/ui/state")[1]["status"]["connected"], 10)


def test_generate_undo_arm(ui):
    c, _, _ = ui
    _, before = c.json("GET", "/api/ui/track/1")
    st, r = c.json("POST", "/api/ui/track/1/generate", {"algorithm": "melodic_swapper",
                                                         "options": {"changes": {"mean": 2}, "variance": 0}})
    assert st == 200 and "melodic_swapper" in r["text"]
    _, after = c.json("GET", "/api/ui/track/1")
    assert [e["notes"] for e in after["events"]] != [e["notes"] for e in before["events"]]
    st, r = c.json("POST", "/api/ui/track/1/undo", {})
    assert st == 200 and "undid" in r["text"]
    _, back = c.json("GET", "/api/ui/track/1")
    assert [e["notes"] for e in back["events"]] == [e["notes"] for e in before["events"]]
    st, r = c.json("POST", "/api/ui/track/1/arm", {"algorithm": "melodic_swapper"})
    assert st == 404  # (no generative mode)
    _, lg = c.json("GET", "/api/ui/log?since=0")
    assert "generate" in {e["kind"] for e in lg["events"]}


def test_clear(ui):
    c, _, _ = ui
    _, before = c.json("GET", "/api/ui/track/1")
    assert before["events"]
    st, r = c.json("POST", "/api/ui/track/1/clear", {})
    assert st == 200 and "cleared all notes" in r["text"]
    _, after = c.json("GET", "/api/ui/track/1")
    assert not after["events"]
    c.json("POST", "/api/ui/track/1/undo", {})
    st, r = c.json("POST", "/api/ui/track/4/clear", {"note_only": "HAT"})
    assert st == 200 and "cleared HAT" in r["text"]
    st, r = c.json("POST", "/api/ui/track/1/clear", {"note_only": "nope"})
    assert st == 400


def test_mute_track(ui):
    c, _, _ = ui
    st, r = c.json("POST", "/api/ui/track/2/mute", {"muted": True})
    assert st == 200 and r["muted"] and "muted" in r["text"]
    _, state = c.json("GET", "/api/ui/state")
    assert next(t for t in state["tracks"] if t["track"] == 2)["muted"] is True
    st, r = c.json("POST", "/api/ui/track/2/mute", {"muted": False})
    assert st == 200 and not r["muted"]


def test_sounds(ui):
    c, _, _ = ui
    st, r = c.json("GET", "/api/ui/track/2/sounds")
    assert st == 200 and {"group": "Piano", "name": "Electric Piano 1"} in r["sounds"]
    st, r = c.json("POST", "/api/ui/track/2/sound", {"name": "Electric Piano 1", "group": "Piano"})
    assert st == 200 and "Electric Piano 1" in r["text"]
    _, s = c.json("GET", "/api/ui/state")
    assert s["tracks"][1]["instrument"] == "Electric Piano 1"
    st, r = c.json("POST", "/api/ui/track/2/sound", {"name": "NOPE"})
    assert st == 400
    st, r = c.json("GET", "/api/ui/track/4/sounds")
    assert st == 200 and all(x["group"] == "KIT" for x in r["sounds"])


def test_events(ui):
    # the page is told at once: a mix change with its values, anything else as "other"; an open stream does not keep
    # the device server from stopping (the fixture stops it)
    c, port, _ = ui
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    conn.request("GET", "/api/ui/events", headers={"Host": f"127.0.0.1:{port}", "Cookie": c.cookie})
    r = conn.getresponse()
    assert r.status == 200 and r.getheader("content-type").startswith("text/event-stream")

    def next_event():
        while True:
            line = r.readline().decode().strip()
            if line.startswith("data: "):
                return json.loads(line[6:])

    assert r.readline().startswith(b"retry:")
    assert c.json("POST", "/api/ui/track/1/mix", {"level": 90, "pan": 20})[0] == 200
    e = next_event()
    assert e["mix"]["1"]["level"]["value"] == 90 and e["mix"]["1"]["pan"]["value"] == 20 and not e["other"]
    assert c.json("POST", "/api/ui/tempo", {"bpm": 97})[0] == 200
    assert next_event()["other"]
    assert c.json("POST", "/api/ui/track/2/active", {"active": True})[0] == 200  # (not in the log: told all the same)
    assert next_event()["other"]


def test_mix(ui):
    c, _, _ = ui
    _, s = c.json("GET", "/api/ui/state")
    t1 = s["tracks"][0]
    assert t1["level"]["max"] == 127 and t1["level"]["db_zero"] == 112 and t1["pan"]["min"] == -100
    st, r = c.json("POST", "/api/ui/track/1/mix", {"level": 100, "pan": -32})
    assert st == 200 and r["text"] == "track 1: level -6.0dB, pan L32"
    _, s = c.json("GET", "/api/ui/state")
    assert s["tracks"][0]["level"]["value"] == 100 and s["tracks"][0]["pan"]["value"] == -32
    st, r = c.json("POST", "/api/ui/track/4/mix", {"level": "-3dB"})
    assert st == 200 and "-3.0dB" in r["text"]  # (the drums too: in dB)


def test_groove(ui):
    """The groove is Ostinato's: presets and custom on the page."""
    c, _, _ = ui
    _, s = c.json("GET", "/api/ui/state")
    g = s["groove"]
    assert g is not None and g["groove"] is None and g["blocked"] is None
    assert any(p["name"] == "samba" and p["fits"] for p in g["presets"])
    st, r = c.json("POST", "/api/ui/groove", {"preset": "samba"})
    assert st == 200
    _, s = c.json("GET", "/api/ui/state")
    assert s["groove"]["preset"] == "samba" and s["groove"]["playing"] == [1, 2, 3, 4]
    st, r = c.json("POST", "/api/ui/groove", {"custom": True})
    _, s = c.json("GET", "/api/ui/state")
    assert st == 200 and s["groove"]["preset"] is None and s["groove"]["groove"]["values"] == [0, 0, -8, -6]
    st, r = c.json("POST", "/api/ui/groove", {"straight": True})
    _, s = c.json("GET", "/api/ui/state")
    assert st == 200 and s["groove"]["groove"]["values"] == [0, 0, 0, 0] and s["groove"]["playing"] == [1, 2, 3, 4]
    st, r = c.json("POST", "/api/ui/groove/use", {"none": True})
    _, s = c.json("GET", "/api/ui/state")
    assert st == 200 and s["groove"]["playing"] == [] and s["groove"]["groove"] is not None


def test_states_routes(ui):
    c, _, _ = ui
    st, r = c.json("POST", "/api/ui/states/save", {"name": "ui test", "note": "n"})
    assert st == 200 and "saved" in r["text"]
    _, r = c.json("GET", "/api/ui/states")
    assert "ui test" in [x["name"] for x in r["states"]] and r["loaded"]["name"] == "ui test"
    assert r["project"]["sequence"] == "ui test"  # (saved as: the current one)
    st, r = c.json("POST", "/api/ui/project/new_sequence", {"name": "other"})
    assert st == 200
    st, r = c.json("POST", "/api/ui/states/show", {"name": "ui test"})
    assert st == 200 and re.fullmatch(r"track 1: plays '.+' \('ui test' has '.+'\)", r["compare"][0])
    st, r = c.json("POST", "/api/ui/states/load", {"name": "ui test"})
    assert st == 200 and r["loaded"]["name"] == "ui test"
    _, r = c.json("POST", "/api/ui/states/show", {"name": "ui test"})
    assert re.fullmatch(r"track 1: plays '.+', as in 'ui test'", r["compare"][0])
    st, r = c.json("POST", "/api/ui/states/load", {"name": "nope"})
    assert st == 400
    st, r = c.json("POST", "/api/ui/states/delete", {"name": "ui test"})  # (the current one: the next one starts)
    assert st == 200
    _, s = c.json("GET", "/api/ui/state")
    assert s["project"]["sequence"] == "other" and "ui test" not in s["project"]["sequences"]
    other = next(x for x in s["project"]["scenes"] if x["name"] == "other")
    assert s["project"]["tracks"][0]["active_id"] == other["slots"]["1"]


def test_project_routes(ui):
    c, _, _ = ui
    _, s = c.json("GET", "/api/ui/state")
    first = s["project"]["name"]
    st, r = c.json("POST", "/api/ui/project/new", {"name": "ui project"})
    assert st == 200
    _, s = c.json("GET", "/api/ui/state")
    assert s["project"]["name"] == "ui project" and s["project"]["sequences"] == ["Scene 1"]
    st, r = c.json("POST", "/api/ui/project/delete", {"name": "ui project"})
    assert st == 404  # (no such operation: a project is deleted by deleting its folder)
    st, r = c.json("POST", "/api/ui/project/rename", {"name": "Scene 1", "new": "Verse"})
    assert st == 200
    st, r = c.json("POST", "/api/ui/project/duplicate", {"new": "Verse 2"})
    _, s = c.json("GET", "/api/ui/state")
    assert st == 200 and s["project"]["sequences"] == ["Verse", "Verse 2"] and s["project"]["sequence"] == "Verse 2"
    st, r = c.json("POST", "/api/ui/project/delete_sequence", {"name": "Verse 2"})
    _, s = c.json("GET", "/api/ui/state")
    assert st == 200 and s["project"]["sequence"] == "Verse"
    st, r = c.json("POST", "/api/ui/project/open", {"name": first})
    assert st == 200
    st, r = c.json("POST", "/api/ui/project/adopt_folder", {})
    _, s = c.json("GET", "/api/ui/state")
    assert st == 200 and s["project"]["offer_folder"] is None and s["project"]["name"] == first
    assert sorted(s["project"]["projects"]) == sorted([first, "ui project"])


def test_grid_routes(ui):
    c, _, _ = ui
    st, r = c.json("POST", "/api/ui/project/empty_sequence", {"name": "B"})
    assert st == 200 and "new scene 'B'" in r["text"]
    st, r = c.json("POST", "/api/ui/project/cell", {"scene": "B", "track": 1, "action": "new", "name": "b1"})
    assert st == 200
    _, s = c.json("GET", "/api/ui/state")
    t1 = s["project"]["tracks"][0]
    b1 = next(x for x in t1["clips"] if x["name"] == "b1")
    assert b1["notes"] == 0 and b1["row"] == 1 and s["project"]["scenes"][1]["slots"]["1"] == b1["id"]
    st, r = c.json("POST", "/api/ui/project/cell", {"scene": "B", "track": 1, "action": "paste", "src_track": 1,
                                                     "src": t1["active"]})
    assert st == 200 and "pasted" in r["text"]
    # an algorithm on a clip the track does not play (the grid's dialog): that clip changes, what plays does not
    notes = lambda d: [e["notes"] for e in d["events"]]
    _, playing = c.json("GET", "/api/ui/track/1")
    _, mine = c.json("GET", f"/api/ui/track/1?clip={b1['id']}")
    assert notes(mine) == notes(playing)  # (the paste)
    st, r = c.json("POST", "/api/ui/track/1/preview", {"algorithm": "melodic_swapper", "clip": b1["id"]})
    assert st == 200 and "error" not in r
    st, r = c.json("POST", "/api/ui/track/1/generate", {"algorithm": "melodic_swapper", "clip": b1["id"],
                                                         "options": {"changes": {"mean": 2}, "variance": 0}})
    assert st == 200 and "melodic_swapper" in r["text"]
    _, mine2 = c.json("GET", f"/api/ui/track/1?clip={b1['id']}")
    _, playing2 = c.json("GET", "/api/ui/track/1")
    assert notes(mine2) != notes(mine) and notes(playing2) == notes(playing)
    _, s = c.json("GET", "/api/ui/state")
    t1 = s["project"]["tracks"][0]
    assert t1["active_id"] != b1["id"] and next(x for x in t1["clips"] if x["id"] == b1["id"])["undo"] == 2
    st, r = c.json("POST", "/api/ui/track/1/undo", {"clip": b1["id"]})
    assert st == 200 and "undid" in r["text"]
    _, mine3 = c.json("GET", f"/api/ui/track/1?clip={b1['id']}")
    assert notes(mine3) == notes(mine)
    st, _, svg = c.req("GET", f"/api/ui/track/1/staff.svg?clip={b1['id']}")
    assert st == 200 and svg.startswith(b"<")
    # its length, time signature and key: the clip's, not what plays
    st, r = c.json("POST", "/api/ui/track/1/length", {"steps": 8, "clip": b1["id"]})
    assert st == 200 and "8 steps" in r["text"]
    st, r = c.json("POST", "/api/ui/track/1/signature", {"signature": "6/8", "clip": b1["id"]})
    assert st == 200 and r["signature"] == "6/8"
    st, r = c.json("POST", "/api/ui/track/1/clip_key", {"clip": b1["id"], "root": "D", "scale": "dorian"})
    assert st == 200 and "D dorian" in r["text"]
    _, mine4 = c.json("GET", f"/api/ui/track/1?clip={b1['id']}")
    _, playing3 = c.json("GET", "/api/ui/track/1")
    assert mine4["grid"]["steps"] == 8 and mine4["signature"] == "6/8" and mine4["key"] == "D dorian"
    assert playing3["grid"] == playing["grid"] and playing3["signature"] == playing["signature"]
    assert playing3["key"] == playing["key"]
    _, s = c.json("GET", "/api/ui/state")
    assert next(x for x in s["project"]["tracks"][0]["clips"] if x["id"] == b1["id"])["key"]["name"] == "D dorian"
    st, r = c.json("POST", "/api/ui/track/1/clip_key", {"clip": b1["id"], "own": False})
    assert st == 200 and "the project's key" in r["text"]
    st, r = c.json("POST", "/api/ui/track/4/clip_key", {"clip": 1, "scale": "major"})
    assert st == 400
    # Clear (the Edit view): that clip's notes go, what plays keeps its own
    st, r = c.json("POST", "/api/ui/track/1/clear", {"clip": b1["id"]})
    assert st == 200 and "cleared" in r["text"]
    _, mine5 = c.json("GET", f"/api/ui/track/1?clip={b1['id']}")
    _, playing4 = c.json("GET", "/api/ui/track/1")
    assert not any(notes(mine5)) and notes(playing4) == notes(playing)
    st, r = c.json("POST", "/api/ui/project/cell", {"scene": "B", "track": 1, "action": "nope"})
    assert st == 400 and "action: one of" in r["error"]


def test_save_as_route(ui):
    c, _, _ = ui
    c.json("POST", "/api/ui/project/empty_sequence", {"name": "B"})
    st, r = c.json("POST", "/api/ui/project/save_as", {"name": "only B", "scenes": ["B"]})
    assert st == 200 and "saved as 'only B'" in r["text"]
    _, s = c.json("GET", "/api/ui/state")
    assert s["project"]["name"] == "only B" and s["project"]["sequences"] == ["B"]
    st, r = c.json("POST", "/api/ui/project/save_as", {"name": "only B"})
    assert st == 400 and "exists" in r["error"]


def test_not_connected_looks_like_no_device(ui):
    c, _, _ = ui
    _, s = c.json("GET", "/api/ui/state")
    assert len(s["tracks"]) == 4 and s["tempo"] == 120
    assert c.json("POST", "/api/ui/disconnect", {})[0] == 200
    _, s = c.json("GET", "/api/ui/state")
    assert s["tracks"] == [] and s["tempo"] is None and s["playing"] is None and not s["status"]["connected"]
    assert s["status"]["sync"] == "closed" and s["status"]["closed"]  # (the page offers to start it again)
    assert c.json("POST", "/api/ui/virtual", {})[0] == 200  # (Start the virtual device)
    _, s = c.json("GET", "/api/ui/state")
    assert len(s["tracks"]) == 4 and s["status"]["connected"]


def test_transport(ui):
    c, _, _ = ui
    _, s = c.json("GET", "/api/ui/state")
    assert s["playing"] in (False, None)
    st, r = c.json("POST", "/api/ui/transport", {"action": "play"})
    assert st == 200 and r["playing"] is True
    _, s = c.json("GET", "/api/ui/state")
    assert s["playing"] is True
    st, r = c.json("POST", "/api/ui/transport", {"action": "stop"})
    assert st == 200 and r["playing"] is False
    st, r = c.json("POST", "/api/ui/transport", {"action": "jump"})
    assert st == 400


def test_tempo(ui):
    c, _, _ = ui
    _, s = c.json("GET", "/api/ui/state")
    assert s["tempo"] == 120 and s["tempo_range"] == {"min": 40, "max": 240, "step": 1} and s["tempo_note"] is None
    st, r = c.json("POST", "/api/ui/tempo", {"bpm": 124})
    assert st == 200 and r["tempo"] == 124 and r["text"] == "tempo 124 BPM"
    _, s = c.json("GET", "/api/ui/state")
    assert s["tempo"] == 124
    st, r = c.json("POST", "/api/ui/tempo", {"bpm": -4, "relative": True})
    assert st == 200 and r["tempo"] == 120
    for bad in ({}, {"bpm": "fast"}, {"bpm": [1]}):
        assert c.json("POST", "/api/ui/tempo", bad)[0] == 400
    assert c.json("POST", "/api/ui/tempo", {"bpm": 100}, write=False)[0] == 403
    _, lg = c.json("GET", "/api/ui/log?since=0")
    assert "tempo 124 BPM (was 120)" in [e["text"] for e in lg["events"]]


def test_settings(ui, tmp_path):
    c, _, _ = ui
    st, r = c.json("GET", "/api/ui/setups")
    ids = {s["id"] for s in r["setups"]}
    assert {"generators:melodic_swapper", "virtual_gm:device"} <= ids and "generators:gesture" not in ids
    ms = next(s for s in r["setups"] if s["id"] == "generators:melodic_swapper")
    assert ms["schema"]["_ui"]["choices"]["chords"] == ["top", "parallel", "skip"] and not ms["exists"]
    vals = dict(ms["values"], max_leap="far", intensity_gain=1.5, changes={"mean": 2.5, "max_fraction": 0.4}, variance=0.5)
    st, r = c.json("PUT", "/api/ui/setups/generators:melodic_swapper", {"values": vals})
    assert st == 200 and r["exists"] and r["values"]["intensity_gain"] == 1.5 and r["values"]["max_leap"] == 7
    assert r["values"]["changes"] == {"mean": 2.5, "min": 1, "max_fraction": 0.4} and r["values"]["variance"] == 0.5 and any("max_leap" in n for n in r["notes"])
    saved = json.loads((tmp_path / "generators" / "melodic_swapper.json").read_text())
    assert saved["intensity_gain"] == 1.5 and "_intensity_gain" in saved  # (the defaults' comments kept)
    st, r = c.json("DELETE", "/api/ui/setups/generators:melodic_swapper")
    assert st == 200 and not r["exists"] and r["values"]["intensity_gain"] == 0.5


def test_algorithm_options_before_a_run(ui):
    c, _, _ = ui
    _, s = c.json("GET", "/api/ui/state")
    cp = next(a for a in s["algorithms"] if a["name"] == "chord_progression")
    assert cp["asks"][:4] == ["progression", "custom", "chord_length", "voicing"]
    assert next(a for a in s["algorithms"] if a["name"] == "melodic_swapper")["asks"] == ["variance", "closeness", "vary_from",
                                                                                      "harmony"]
    # one setup, for the options form: its schema (the choices of progression: the names in its table) and values
    st, su = c.json("GET", "/api/ui/setups/generators:chord_progression")
    assert st == 200 and su["id"] == "generators:chord_progression" and su["values"]["progression"] == "ii-V7-I"
    assert su["schema"]["_ui"]["choices"]["progression"] == ["@progressions", "custom"] and "I-IV-V-I" in su["values"]["progressions"]
    assert c.json("GET", "/api/ui/setups/generators:nothing")[0] == 404
    # a run with the options chosen (the setup itself unchanged)
    st, r = c.json("POST", "/api/ui/track/1/generate", {"algorithm": "chord_progression", "options": {
        "progression": "I-IV-V-I", "voicing": "seventh", "chord_length": "quarter"}})
    assert st == 200 and "I-IV-V-I: C-F-G-C" in r["text"] and "seventh" in r["text"]
    _, t = c.json("GET", "/api/ui/track/1")
    assert [e["start"] for e in t["events"]][:4] == [0, 1, 2, 3] and all(len(e["notes"]) == 4 for e in t["events"])
    assert c.json("GET", "/api/ui/setups/generators:chord_progression")[1]["values"]["voicing"] == "triad"
    assert cp["asks"][1] == "custom" and su["schema"]["_ui"]["show_if"] == {"custom": {"progression": "custom"}}
    # the plan before a run: does the pattern suit the progression, and which lengths would
    st, p = c.json("POST", "/api/ui/track/1/preview", {"algorithm": "chord_progression",
                                                        "options": {"progression": "I-IV-V-I", "chord_length": "half"}})
    assert st == 200 and p["fits"] is False and [x["steps"] for x in p["lengths"]] == [32]
    st, p = c.json("POST", "/api/ui/track/1/preview", {"algorithm": "chord_progression",
                                                        "options": {"progression": "custom", "custom": "I Z"}})
    assert st == 200 and "not a chord" in p["error"]
    st, p = c.json("POST", "/api/ui/track/1/preview", {"algorithm": "melodic_swapper"})
    assert st == 200 and "fits" not in p  # (no plan)
    # generate at the length offered: one write, one undo
    st, r = c.json("POST", "/api/ui/track/1/generate", {"algorithm": "chord_progression", "steps": 32, "options": {
        "progression": "I-IV-V-I", "chord_length": "half"}})
    assert st == 200 and "length 32 steps (was 16)" in r["text"]
    assert c.json("GET", "/api/ui/track/1")[1]["grid"]["steps"] == 32
    c.json("POST", "/api/ui/track/1/undo", {})
    assert c.json("GET", "/api/ui/track/1")[1]["grid"]["steps"] == 16
    assert c.json("POST", "/api/ui/track/1/generate", {"algorithm": "chord_progression", "steps": 9999})[0] == 400


def test_length_and_signature(ui):
    c, _, _ = ui
    _, s = c.json("GET", "/api/ui/state")
    assert "6/8" in s["signatures"]
    _, t = c.json("GET", "/api/ui/track/1")
    assert t["signature"] == "auto" and t["meter"] == {"name": "4/4", "bar": 4, "beat": 1}
    assert t["limits"]["max_steps"] == 1024 and "1/16" in t["limits"]["grids"]
    st, r = c.json("POST", "/api/ui/track/1/length", {"steps": 12})
    assert st == 200 and "12 steps of 1/16" in r["text"]
    _, t = c.json("GET", "/api/ui/track/1")
    assert t["grid"]["steps"] == 12 and t["meter"]["name"] == "3/4"
    st, r = c.json("POST", "/api/ui/track/1/signature", {"signature": "6/8"})
    assert st == 200 and r["signature"] == "6/8"
    _, t = c.json("GET", "/api/ui/track/1")
    assert t["meter"] == {"name": "6/8", "bar": 3, "beat": 1.5}
    st, _, svg = c.req("GET", "/api/ui/track/1/staff.svg")
    assert st == 200 and b"<svg" in svg
    for path, body in (("length", {"steps": 9999}), ("length", {"steps": "x"}), ("length", {"div": "1/7"}),
                       ("signature", {"signature": "5/3"}), ("signature", {})):
        st, r = c.json("POST", f"/api/ui/track/1/{path}", body)
        assert st == 400 and r["error"]
    assert c.json("POST", "/api/ui/track/1/undo", {})[0] == 200
    assert c.json("GET", "/api/ui/track/1")[1]["grid"]["steps"] == 16


def test_tab_icon(ui):
    """The page names its icon (the browser's tab shows it), and the icon is served as SVG, to the page only."""
    c, _, _ = ui
    _, _, page = c.req("GET", "/")
    href = re.search(r'<link rel="icon" type="image/svg\+xml" href="([^"]+)">', page.decode()).group(1)
    st, hd, body = c.req("GET", href)
    assert st == 200 and hd["content-type"] == "image/svg+xml" and body.startswith(b"<svg")
    assert Client(c.port).req("GET", href)[0] == 401


def test_the_link(ui):
    """The virtual device is given the project: linked; the Transfer tab is gone."""
    c, _, _ = ui
    st, r = c.json("GET", "/api/ui/transfer")
    assert st == 404
    _, s = c.json("GET", "/api/ui/state")
    assert s["link"] == {"link": "on", "why": None, "consent": None}  # (the virtual device: nothing to confirm)

def test_drum_presets(ui):
    c, _, _ = ui
    assert c.json("POST", "/api/ui/track/4/generate", {"algorithm": "drum_beat", "options": {"preset": "disco"}})[0] == 200
    st, r = c.json("POST", "/api/ui/track/4/drum_preset", {"op": "save", "name": "my disco"})
    assert st == 200 and "added" in r["text"] and r["preset"] == "my disco"
    st, r = c.json("POST", "/api/ui/track/4/drum_preset", {"op": "save", "name": "my disco"})
    assert st == 409 and r["exists"]
    st, r = c.json("POST", "/api/ui/track/4/drum_preset", {"op": "save", "name": "my disco", "replace": True})
    assert st == 200 and "replaced" in r["text"]
    st, su = c.json("GET", "/api/ui/setups/generators:drum_beat")
    assert su["values"]["presets"]["my disco"].startswith("kick x...x...x...x...")
    st, r = c.json("POST", "/api/ui/track/4/drum_preset", {"op": "delete", "name": "my disco"})
    assert st == 200 and r["preset"] == "four on the floor"
    assert c.json("POST", "/api/ui/track/4/drum_preset", {"op": "delete", "name": "my disco"})[0] == 400


def test_drum_layout_and_map(ui):
    c, _, _ = ui
    st, s = c.json("GET", "/api/ui/state")
    assert s["drums"]["layouts"][0] == "909 kit" and "My map" in s["drums"]["maps"]
    _, d = c.json("GET", "/api/ui/track/4")
    assert d["drum_layout"] == "909 kit" and [r["short"] for r in d["layout"]][:3] == ["BD", "RS", "SD"]
    assert [v["pitch"] for v in d["voices"]][:12] == [r["pitch"] for r in d["layout"]][:12]  # (all its rows shown)
    c.json("POST", "/api/ui/track/4/drums", {"layout": "808 kit"})
    _, d = c.json("GET", "/api/ui/track/4")
    assert len([v for v in d["voices"] if v.get("in_layout")]) == 16  # (used or not)
    c.json("POST", "/api/ui/track/4/drums", {"layout": "General MIDI (all)"})
    _, d = c.json("GET", "/api/ui/track/4")
    assert len(d["voices"]) >= 47  # (all of General MIDI's, used or not)
    st, r = c.json("POST", "/api/ui/track/4/drums", {"layout": "Latin", "map": "MPC classic (bank A)"})
    assert st == 200 and "layout Latin" in r["text"] and "map MPC classic" in r["text"]
    _, d = c.json("GET", "/api/ui/track/4")
    assert d["drum_map"] == "MPC classic (bank A)" and d["layout"][3]["short"] == "LB"
    assert d["layout"][0]["label"] == "A02"  # (the kick: the MPC's pad)
    assert c.json("POST", "/api/ui/track/1/drums", {"layout": "Latin"})[0] == 400
    st, su = c.json("GET", "/api/ui/setups/%3Adrums")
    assert st == 200 and "909 kit" in su["schema"]["_ui"]["choices"]["layout"]
