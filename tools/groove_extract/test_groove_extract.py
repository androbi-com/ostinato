"""Synthetic check: clicks on a 16th grid at 120 BPM with a known groove come back within ~2% of a step.

    uv run --no-project --python 3.12 --with-requirements tools/groove_extract/requirements.txt --with pytest \
        pytest tools/groove_extract -q

Skipped when librosa is missing (as in Ostinato's own test environment).
"""
import sys
from pathlib import Path

import numpy as np
import pytest

pytest.importorskip("librosa")
sys.path.insert(0, str(Path(__file__).parent))
import groove_extract as ge  # noqa: E402

SR = 44100
BPM = 120.0
BARS = 24


def expected_offset(beat_in_bar: int, sub: int) -> float:
    """Known groove, % of a sixteenth: every second 16th +10%, beat 2 +5%."""
    if sub % 2 == 1:
        return 10.0
    if beat_in_bar == 1 and sub == 0:
        return 5.0
    return 0.0


def click(sr: int, freq: float, amp: float, length: float = 0.03, seed: int = 0) -> np.ndarray:
    n = int(length * sr)
    t = np.arange(n) / sr
    rng = np.random.default_rng(seed)
    env = np.exp(-t / 0.006)
    return amp * env * (0.6 * np.sin(2 * np.pi * freq * t) + 0.4 * rng.standard_normal(n))


def synth(jitter_ms: float = 1.0, seed: int = 1) -> tuple[np.ndarray, np.ndarray]:
    """Audio and the true onset times. Downbeats loudest and lowest, beats middle, 16ths soft and high."""
    beat = 60 / BPM
    step = beat / 4
    rng = np.random.default_rng(seed)
    y = np.zeros(int((BARS * 4 + 2) * beat * SR))
    truth = []
    for bar in range(BARS):
        for b in range(4):
            for s in range(4):
                t = 0.5 + (bar * 4 + b) * beat + s * step + expected_offset(b, s) / 100 * step
                t += rng.normal(0, jitter_ms / 1000)
                if s == 0 and b == 0:
                    c = click(SR, 120, 1.0, 0.06)
                elif s == 0:
                    c = click(SR, 400, 0.7, 0.04)
                else:
                    c = click(SR, 3000, 0.35)
                i = int(round(t * SR))
                y[i:i + len(c)] += c
                truth.append(t)
    return y / np.max(np.abs(y)), np.array(truth)


@pytest.fixture(scope="module")
def audio():
    return synth()


def test_onsets_are_precise(audio):
    y, truth = audio
    on = ge.detect_onsets(y, SR, hop=128)
    near = np.array([on[np.argmin(np.abs(on - t))] - t for t in truth])
    assert np.mean(np.abs(near) < 0.010) > 0.95
    assert abs(np.median(near)) < 0.004  # (librosa's onset latency)


@pytest.mark.parametrize("tracker", ["beat_this", "librosa"])
def test_recovers_known_groove(audio, tracker):
    if tracker == "beat_this":
        pytest.importorskip("beat_this")
    y, _ = audio
    r = ge.analyse(y, SR, n_sub=4, cycle_beats=4, tracker=tracker)
    print(ge.report(r))
    assert abs(r.tempo_bpm - BPM) < 1
    # the grid's reference is the averaged pulse, so compare relative to the mean of the on-beat positions
    got = np.array([p.median for p in r.positions])
    want = np.array([expected_offset(p.beat, p.sub) for p in r.positions])
    on_beat = [i for i, p in enumerate(r.positions) if p.sub == 0]
    bias = np.mean(got[on_beat]) - np.mean(want[on_beat])
    print("bias of the grid (% of a step):", round(bias, 2))
    assert all(p.n >= BARS - 3 for p in r.positions)
    assert np.max(np.abs(got - bias - want)) < 2.0, list(zip(got.round(1), want))
    # with downbeats (Beat This!) the bar phase is known; librosa's beats start on the first beat, which is a bar
    # start here. Either way beat 2 is the late one, and the grid's offset is small (librosa's: anchored away)
    assert abs(bias) < 3.0
    vals, pcts = ge.ostinato_groove(r)
    assert len(vals) == 16 and all(-32 <= v <= 31 for v in vals)


def test_reference_band(audio):
    """A band measured against itself as reference: every onset pairs with itself, asynchrony 0."""
    y, _ = audio
    beats = ge.Beats(0.5 + np.arange(BARS * 4 + 1) * 60 / BPM, 0.5 + np.arange(BARS + 1) * 240 / BPM, "given")
    r = ge.analyse(y, SR, beats=beats, highpass=2000, ref_highpass=2000)
    for p in r.positions:
        if p.n:
            assert abs(p.median) < 0.5


def test_groove_rounding():
    r = ge.Result(120, 125, 4, 1, [ge.PositionStats(0, s, n, m, m, 0, 0, 0)
                                   for s, (n, m) in enumerate([(5, 10.0), (2, 30.0), (5, -80.0), (5, 60.0)])],
                  ge.Assigned(np.array([]), np.array([]), np.array([])), ge.Beats(np.array([]), np.array([]), "x"))
    vals, pcts = ge.ostinato_groove(r, min_count=3)
    assert vals == [6, 0, -32, 31]
    assert pcts == [9.375, 0.0, -50.0, 48.4375]


def test_cli(audio, tmp_path, capsys):
    import soundfile as sf

    y, _ = audio
    wav = tmp_path / "clicks.wav"
    sf.write(wav, y, SR)
    assert ge.main([str(wav), "--tracker", "librosa", "--beats-out", str(tmp_path / "b.txt")]) == 0
    out = capsys.readouterr().out
    assert "ostinato_set_groove(percents=[" in out and (tmp_path / "b.txt").exists()
