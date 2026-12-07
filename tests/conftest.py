import time

import pytest

from ostinato.backends.fm1_sloop.backend import SloopBackend
from ostinato.backends.fm1_sloop.sim import SimFM1


LEGACY = ["melodic", "melodic", "melodic", "drums"]  # (the four tracks of before)


def four_tracks():
    """Ostinato's sequence with the four tracks of before (1-3 melodic, 4 the drums), as many tests use it."""
    from ostinato.project import Project

    Project.legacy().save()


def wait_for(cond, timeout=60.0):  # (only a failure takes that long: a CI runner is slow)
    t0 = time.monotonic()
    while time.monotonic() - t0 < timeout:
        if cond():
            return True
        time.sleep(0.02)
    return False


@pytest.fixture(autouse=True)
def _projects_folder(tmp_path, monkeypatch):
    """Never the user's Documents/Ostinato: a projects folder of the test's own (not created: as before the offer);
    never the user's setup folder either (cfgdir: the test's own, where it looks into it)."""
    monkeypatch.setenv("OSTINATO_PROJECTS_DIR", str(tmp_path / "Documents" / "Ostinato"))
    monkeypatch.setenv("OSTINATO_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("OSTINATO_NO_CONTROLLERS", "1")  # (a controller plugged in stays the user's)


@pytest.fixture
def cfgdir(tmp_path, monkeypatch):
    monkeypatch.setenv("OSTINATO_CONFIG_DIR", str(tmp_path))
    return tmp_path


@pytest.fixture
def sloop(cfgdir):
    """The SLOOP backend on a simulated FM-1, read completely. -> (backend, simulator)"""
    sims = []

    def factory():
        s = SimFM1(latency=0.0)  # (no delay: the replies at once; test_sync keeps a real one)
        sims.append(s)
        return s

    b = SloopBackend()
    b.start(None, factory)
    assert wait_for(lambda: b.connection.not_ready() is None, 60)
    yield b, sims[-1]
    b.stop()
