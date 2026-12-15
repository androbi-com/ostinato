"""The device while the device server runs: the virtual device starts with it, is closed and started again; without
it the tools are there and say what to do. No real MIDI port is looked at."""
import asyncio

import pytest

from conftest import wait_for
from ostinato import device_server as DS


def _manager(cfgdir):
    (cfgdir / "virtual_gm").mkdir(exist_ok=True)
    (cfgdir / "virtual_gm" / "device.json").write_text('{"output": "none"}')
    ref = {}
    m = DS.DeviceManager(DS.build_mcp(ref))
    ref["m"] = m
    m.start()
    return m


def _connected(cfgdir):
    m = _manager(cfgdir)
    m.connect("virtual")  # (the user's choice: no device is connected at the start)
    return m


@pytest.fixture
def manager(cfgdir):
    m = _connected(cfgdir)
    yield m
    m.stop()


def tools(m):
    return {t.name for t in asyncio.run(m.mcp.list_tools())}


def call(m, name, **kw):
    return asyncio.run(m.mcp.call_tool(name, kw)).content[0].text


BASE = {"ostinato_status", "ostinato_connect", "ostinato_disconnect", "ostinato_list_midi_ports"}


def test_it_starts_with_no_device(cfgdir):
    """No device is connected at the start: the user chooses it. The tools are there and say so."""
    m = _manager(cfgdir)
    try:
        st = m.status()
        assert m.backend is None and st["fresh"] and st["closed"] and not st["connected"]
        assert BASE <= tools(m) and "ostinato_write_notes" in tools(m)
        assert 'ostinato_connect(device="virtual")' in call(m, "ostinato_status")
        m.follow_settings()  # (settings saved: still none)
        assert m.backend is None
        call(m, "ostinato_connect", device="virtual")
        assert m.is_virtual() and not m.status()["fresh"] and m.session.project.unsaved
    finally:
        m.stop()


def test_the_virtual_device_once_chosen(manager):
    m = manager
    assert wait_for(lambda: m.is_virtual() and m.status()["connected"])
    st = m.status()
    assert st["virtual"] and st["backend"] == "virtual_gm" and not st["closed"]
    assert BASE | {"ostinato_write_notes", "ostinato_play", "ostinato_set_key"} <= tools(m)
    assert "ostinato_use_virtual_device" not in tools(m)
    assert "Virtual device" in call(m, "ostinato_status")


def test_write_close_start_again(manager):
    m = manager
    assert wait_for(lambda: m.is_virtual() and m.status()["connected"])
    before = tools(m)
    assert "Wrote track 1" in call(m, "ostinato_write_notes", track=1, notes=[{"note": "C4", "start": 1}])
    assert "C major" in call(m, "ostinato_set_key", root="C", scale="major")
    assert call(m, "ostinato_play") == "Playing."
    v = m.session.version
    proc = m.backend.dev.link.proc
    assert "patterns are kept" in call(m, "ostinato_disconnect")
    assert m.backend is None and m.status()["closed"] and proc.poll() is not None
    assert tools(m) == before  # (the tools stay, and say what to do)
    assert "ostinato_connect" in call(m, "ostinato_play")
    assert "ostinato_connect" in call(m, "ostinato_status")
    assert "closed already" in call(m, "ostinato_disconnect")
    call(m, "ostinato_connect")
    assert m.is_virtual() and not m.status()["closed"]
    assert m.session.version > v and [e.pitches for e in m.session.read(1).events] == [[60]]


def test_it_starts_empty_whatever_was_used_last(cfgdir):
    """The device server starts with the virtual device and an empty project, even when Ableton Live and another
    project were used last: nothing of the user's is opened or written to. The empty project is kept once changed."""
    from conftest import four_tracks
    from ostinato import projects as PJ
    from ostinato import settings as S

    four_tracks(notes=True)  # (the project used last: "Project 1")
    S.Settings.save({**S.Settings.load_config().values, "device": "ableton live"})
    m = _manager(cfgdir)
    try:
        assert m.backend is None  # (not Ableton Live, used last: none until the user chooses)
        m.connect("virtual")
        assert m.is_virtual() and m.status()["connected"]
        p = m.session.project
        assert p.unsaved and p.name == "Untitled 1" and len(p.tracks) == 1 and p.tracks[0].seq.sounding() == []
        assert "Piano" in (p.tracks[0].sound or "")
        info = m.session.project_info()
        assert info["unsaved"] and info["last"] == "Project 1"
        assert PJ.list_projects() == ["Project 1"] and PJ.last() == "Project 1"
        m.session.set_tempo(100)  # (a change: kept now, as a project of its own)
        assert PJ.list_projects() == ["Project 1", "Untitled 1"] and PJ.current() == "Untitled 1"
        assert not m.session.project.unsaved
    finally:
        m.stop()


def test_an_untouched_empty_project_is_not_kept(cfgdir):
    from conftest import four_tracks
    from ostinato import projects as PJ

    four_tracks()
    m = _connected(cfgdir)
    try:
        assert m.session.project.unsaved
        m.disconnect()
        m.connect()  # (another session, the same project: still not changed)
        assert m.session.project.unsaved
        m.session.open_project("Project 1")
        assert PJ.list_projects() == ["Project 1"] and m.session.project.name == "Project 1"
    finally:
        m.stop()


def test_the_player_cannot_be_started(cfgdir, monkeypatch):
    from ostinato.backends.virtual_gm import link

    monkeypatch.setattr(link, "player_command", lambda: ["no-such-program-ostinato"])
    m = _manager(cfgdir)
    try:
        assert "could not be started" in call(m, "ostinato_connect")
        assert m.backend is None and m.status()["closed"]
        assert "ostinato_connect" in call(m, "ostinato_play")
        assert "could not be started" in call(m, "ostinato_connect")
    finally:
        m.stop()
