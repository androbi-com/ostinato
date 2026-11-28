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


def test_clean_beats():
    """Double beats, a stretch tapped at twice the tempo and a missed beat come back as the true grid."""
    P = 0.654
    true = 1.0 + np.arange(60) * P
    b = list(true)
    b.insert(11, true[10] + 0.14)  # a double beat just after a real one
    b.insert(21, true[20] - 0.12)  # and one just before
    b = [x for x in b if not np.isclose(x, true[30])]  # a missed beat
    b += list(true[40:46] + P / 2)  # 6 beats tapped at twice the tempo
    b = np.sort(b)
    got, c = ge.clean_beats(b)
    assert len(got) == len(true) and np.max(np.abs(got - true)) < 1e-9
    assert len(c.dropped) == 8 and len(c.inserted) == 1 and not c.uncertain


def test_clean_beats_uncertain_gap():
    P = 0.654
    b = np.concatenate([1.0 + np.arange(20) * P, 1.0 + 19 * P + 1.6 * P + np.arange(20) * P])
    got, c = ge.clean_beats(b)
    assert len(c.uncertain) == 1 and abs(c.uncertain[0][2] - 1.6) < 0.01
    assert len(got) == 41  # (counted as 2 beats: one filled in)


def test_downbeat_restart():
    """Downbeats +10% late, then a gap of 2.5 beats (an 'artistic' gap, not a whole number of bars): without a
    restart the count after the gap is off and the +10% smears over other positions; with a second
    --first-downbeat after the gap it is back on position 1."""
    step = 0.5 / 4
    def part(t0):
        return [t0 + i * step + (0.1 * step if i % 16 == 0 else 0) for i in range(16 * 8)]  # 8 bars of 16ths
    t1 = part(0.5)
    t2 = part(0.5 + 16 * 8 * step + 2.5 * 0.5)
    y = np.zeros(int((t2[-1] + 1) * SR))
    for i, t in enumerate(t1 + t2):
        c = click(SR, 400 if i % 4 == 0 else 3000, 0.6)
        y[int(t * SR):int(t * SR) + len(c)] += c
    beats = np.concatenate([0.5 + np.arange(32) * 0.5, t2[0] - 0.1 * step + np.arange(32) * 0.5])
    bt = ge.Beats(beats, np.array([]), "given")
    kw = dict(beats=bt, anchor="none", smooth=0)
    good = ge.analyse(y, SR, first_downbeat=[0.5, t2[0]], **kw)
    bad = ge.analyse(y, SR, first_downbeat=[0.5], **kw)
    assert abs(good.positions[0].median - 10) < 2
    assert all(abs(p.median) < 2 for p in good.positions[1:])
    assert abs(bad.positions[0].mean - 10) > 3  # (half the bars are counted from the wrong beat)
    assert any("uncertain interval" in n for n in good.notes)
