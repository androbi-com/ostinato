import time

import pytest



LEGACY = ["melodic", "melodic", "melodic", "drums"]  # (the four tracks of before)


def four_tracks(notes: bool = False):
    """Ostinato's sequence with the four tracks of before (1-3 melodic, 4 the drums), as many tests use it. notes:
    a pattern of 16 sixteenths on each (a line in C major on 1-3, kick / snare / hats on 4)."""
    from fractions import Fraction as F

    from ostinato.model import Event, Grid, Note, Sequence
    from ostinato.project import Project

    p = Project.legacy()
    if notes:
        grid = Grid(F(1, 4), 16, "1/16")
        line = [60, 62, 64, 65, 67, 65, 64, 62]
        for t, base in ((1, 0), (2, -12), (3, 12)):
            p.track(t).seq = Sequence("melodic", F(4), [Event(F(i, 2), F(1, 4), [Note(line[i] + base)])
                                                        for i in range(8)], grid)
        drums = [Event(F(i, 4), F(1, 4), [Note(n) for n in ([36] if i % 8 == 0 else [38] if i % 8 == 4 else [])
                                          + ([42] if i % 2 == 0 else [])]) for i in range(16)]
        p.track(4).seq = Sequence("drums", F(4), [e for e in drums if e.notes], grid)
    p.save()


def seed(session, seqs: dict) -> None:
    """A new session's project made to hold these patterns (track -> Sequence; tracks added as needed), without undo
    steps: a test device's starting point (Ostinato does not read a device's patterns)."""
    for t, q in sorted(seqs.items()):
        while len(session.project.tracks) < t:
            session.add_track("drums" if seqs.get(len(session.project.tracks) + 1, q).kind == "drums" else "melodic")
        session.write(t, q, "setup", record=False)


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
def device(cfgdir):
    """The virtual device (silent) with the four tracks of before (1-3 melodic, 4 the drums), with notes (four_tracks)."""
    from ostinato.backends.virtual_gm.backend import VirtualBackend

    (cfgdir / "virtual_gm").mkdir(exist_ok=True)
    (cfgdir / "virtual_gm" / "device.json").write_text('{"output": "none"}')
    four_tracks(notes=True)
    b = VirtualBackend()
    b.start()
    assert wait_for(lambda: b.connection.not_ready() is None, 60)
    yield b
    b.stop()
