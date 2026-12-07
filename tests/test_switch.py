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


@pytest.fixture
def manager(cfgdir):
    m = _manager(cfgdir)
    yield m
    m.stop()


def tools(m):
    return {t.name for t in asyncio.run(m.mcp.list_tools())}


def call(m, name, **kw):
    return asyncio.run(m.mcp.call_tool(name, kw)).content[0].text


BASE = {"ostinato_status", "ostinato_connect", "ostinato_disconnect", "ostinato_list_midi_ports"}


def test_it_starts_with_the_virtual_device(manager):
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
    assert "C major" in call(m, "ostinato_set_key", root="C")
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


def test_the_player_cannot_be_started(cfgdir, monkeypatch):
    from ostinato.backends.virtual_gm import link

    monkeypatch.setattr(link, "player_command", lambda: ["no-such-program-ostinato"])
    m = _manager(cfgdir)
    try:
        assert m.backend is None and m.status()["closed"]
        assert "ostinato_connect" in call(m, "ostinato_play")
        assert "could not be started" in call(m, "ostinato_connect")
    finally:
        m.stop()
