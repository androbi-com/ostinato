"""Measure the microtiming groove of a recording (prototype for a future ``ostinato_extract_groove``).

Beats and downbeats come from Beat This! (falls back to librosa's beat tracker), each beat interval is split into N
subdivisions (a *local* grid: tempo drift is not counted as groove), onsets (librosa) are assigned to the nearest grid
point, and their deviations (in % of the local subdivision, + late / - early) are folded onto a cycle of beats.
The result is printed as a table per cycle position and as an Ostinato groove (1/64 of a step, and percents).

Run (deps stay out of Ostinato's own environment):

    uv run --no-project --python 3.12 --with-requirements tools/groove_extract/requirements.txt \
        tools/groove_extract/groove_extract.py song.wav --cycle-beats 4

Standalone: imports nothing from ostinato.
"""
from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass, field

import numpy as np

OSTINATO_RES = 64  # Ostinato's groove unit: 1/64 of a step, values -32..31


# ---------------------------------------------------------------------------------------------------- beat tracking
@dataclass
class Beats:
    beats: np.ndarray  # seconds
    downbeats: np.ndarray  # seconds (empty: unknown)
    tracker: str  # "beat_this" or "librosa"
    note: str = ""


def track_beats(y: np.ndarray, sr: int, tracker: str = "auto", device: str = "cpu") -> Beats:
    """Beat This! if installed (tracker "auto" or "beat_this"), else librosa's beat_track (no downbeats)."""
    if tracker in ("auto", "beat_this"):
        try:
            from beat_this.inference import Audio2Beats
        except ImportError as ex:
            if tracker == "beat_this":
                raise
            note = f"Beat This! not available ({ex}); used librosa.beat.beat_track (no downbeats)."
        else:
            a2b = Audio2Beats(checkpoint_path="final0", device=device, dbn=False)
            beats, downbeats = a2b(y, sr)
            return Beats(np.asarray(beats, float), np.asarray(downbeats, float), "beat_this")
    else:
        note = "used librosa.beat.beat_track (no downbeats)."
    import librosa

    _, frames = librosa.beat.beat_track(y=y, sr=sr, hop_length=256, units="frames")
    beats = librosa.frames_to_time(frames, sr=sr, hop_length=256)
    return Beats(np.asarray(beats, float), np.array([]), "librosa", note)


def smooth_beats(beats: np.ndarray, window: int, breaks: list[float] | None = None) -> np.ndarray:
    """Each beat replaced by a local straight-line fit (beat time against beat index) over ``window`` beats around
    it: removes the tracker's frame jitter (Beat This! runs at 50 frames/s, i.e. +-10 ms) but follows tempo drift.
    window < 3: unchanged. breaks: times (s) where a new segment starts (the fit does not reach across them)."""
    if window < 3 or len(beats) < 3:
        return beats.copy()
    if breaks:
        cuts = sorted({int(np.searchsorted(beats, t + 1e-6)) for t in breaks} - {0, len(beats)})
        return np.concatenate([smooth_beats(part, window) for part in np.split(beats, cuts)])
    n, half = len(beats), window // 2
    idx = np.arange(n, dtype=float)
    out = np.empty(n)
    for i in range(n):
        lo, hi = max(0, i - half), min(n, i + half + 1)
        if hi - lo < 3:
            out[i] = beats[i]
            continue
        a, b = np.polyfit(idx[lo:hi], beats[lo:hi], 1)
        out[i] = a * i + b
    return out


def change_tempo(b: Beats, factor: float) -> Beats:
    """factor 2: a beat added halfway in each interval (the tracker counted half notes); 0.5: every second beat
    dropped, keeping the ones nearest the downbeats (the tracker counted eighths)."""
    if factor == 1:
        return b
    beats = b.beats
    if factor == 2:
        mids = (beats[:-1] + beats[1:]) / 2
        new = np.sort(np.concatenate([beats, mids]))
    elif factor == 0.5:
        keep = 0
        if len(b.downbeats):
            hits = [int(np.argmin(np.abs(beats - d))) % 2 for d in b.downbeats]
            keep = int(np.bincount(hits, minlength=2).argmax())
        new = beats[keep::2]
    else:
        raise ValueError("tempo factor is 0.5, 1 or 2")
    return Beats(new, b.downbeats, b.tracker, b.note)


@dataclass
class Cleaning:
    dropped: list[float] = field(default_factory=list)  # extra beats taken out (s)
    inserted: list[float] = field(default_factory=list)  # missing beats filled in (s)
    uncertain: list[tuple[float, float, float]] = field(default_factory=list)  # (start s, length s, in beats)

    def text(self, t0: float = 0) -> str:
        """t0: added to every time (the excerpt's start, so the times are the whole file's)."""
        def ts(xs, n=8):
            return ", ".join(f"{x + t0:.2f}" for x in xs[:n]) + (" ..." if len(xs) > n else "")
        out = [f"beat cleaning: {len(self.dropped)} extra beats dropped"
               + (f" (at {ts(self.dropped)} s)" if self.dropped else "")
               + f", {len(self.inserted)} missing beats filled in"
               + (f" (at {ts(self.inserted)} s)" if self.inserted else "")]
        for t, d, k in self.uncertain:
            out.append(f"uncertain interval at {t + t0:.2f} s: {d:.2f} s = {k:.2f} beats, counted as {max(1, round(k))}; "
                       f"the cycle count after it may be off (listen, and restart it with --first-downbeat)")
        return out[0] + "".join("\nNote: " + u for u in out[1:])


def _local_period(beats: np.ndarray, t: float, window: float = 8) -> float:
    """Median interval of the normal-looking intervals (0.75..1.33 of the overall median) within +-window beats."""
    ibi = np.diff(beats)
    g = float(np.median(ibi))
    mid = (beats[:-1] + beats[1:]) / 2
    ok = (ibi > 0.75 * g) & (ibi < 1.33 * g) & (np.abs(mid - t) < window * g)
    return float(np.median(ibi[ok])) if ok.sum() >= 3 else g


def clean_beats(beats: np.ndarray, tol: float = 0.25) -> tuple[np.ndarray, Cleaning]:
    """Fix the tracker's counting errors so the beats can be counted through the song:
    - two beats closer than 3/4 of the local period (a double beat, or a stretch tapped at twice the tempo): keep
      the one that makes the intervals around it closest to the period;
    - an interval of about k periods (k >= 2; a missed beat, or a gap): k - 1 beats filled in evenly;
    - an interval more than tol from a whole number of periods (e.g. 1.6): counted as the nearest whole number and
      reported as uncertain (an "artistic" gap, a fermata, or tracker errors around it)."""
    c = Cleaning()
    if len(beats) < 4:
        return beats.copy(), c
    kept: list[float] = []
    for i, t in enumerate(beats):
        kept.append(float(t))
        while len(kept) >= 2:
            P = _local_period(beats, kept[-1])
            if kept[-1] - kept[-2] >= 0.75 * P:
                break
            a, b = kept[-2], kept[-1]
            pp = kept[-3] if len(kept) >= 3 else None
            nxt = next((float(x) for x in beats[i + 1:] if x - b > 0.25 * P), None)

            def cost(x):
                return sum(abs((q - p) / P - 1) for p, q in ((pp, x), (x, nxt)) if p is not None and q is not None)
            if cost(a) <= cost(b):
                c.dropped.append(b)
                kept.pop()
            else:
                c.dropped.append(a)
                kept.pop(-2)
    out = [kept[0]]
    for t in kept[1:]:
        P = _local_period(np.array(kept), out[-1])
        d = t - out[-1]
        k = d / P
        n = max(1, round(k))
        if abs(k - n) > tol:
            c.uncertain.append((out[-1], d, k))
        for m in range(1, n):
            out.append(out[-1] + d / n)
            c.inserted.append(out[-1])
        out.append(t)
    return np.array(out), c


# ---------------------------------------------------------------------------------------------------- onsets
def band_filter(y: np.ndarray, sr: int, highpass: float | None, lowpass: float | None, order: int = 4) -> np.ndarray:
    """Zero-phase Butterworth filter (sosfiltfilt: no group delay, so onset times are not shifted)."""
    if not highpass and not lowpass:
        return y
    from scipy.signal import butter, sosfiltfilt

    if highpass and lowpass:
        sos = butter(order, [highpass, lowpass], btype="bandpass", fs=sr, output="sos")
    elif highpass:
        sos = butter(order, highpass, btype="highpass", fs=sr, output="sos")
    else:
        sos = butter(order, lowpass, btype="lowpass", fs=sr, output="sos")
    return sosfiltfilt(sos, y)


def detect_onsets(y: np.ndarray, sr: int, hop: int, backtrack: bool = True, delta: float = 0.07,
                  n_fft: int = 512) -> np.ndarray:
    """Onset times (s). A short FFT (n_fft 512) keeps the onset envelope sharp; small hop for time resolution."""
    import librosa

    env = librosa.onset.onset_strength(y=y, sr=sr, hop_length=hop, n_fft=n_fft, n_mels=40)
    # (wait/pre/post in frames: about 30 ms between onsets at most rates)
    wait = max(1, int(0.03 * sr / hop))
    frames = librosa.onset.onset_detect(onset_envelope=env, sr=sr, hop_length=hop, backtrack=backtrack,
                                        delta=delta, wait=wait, pre_max=wait, post_max=1,
                                        pre_avg=wait * 3, post_avg=1, units="frames")
    return librosa.frames_to_time(frames, sr=sr, hop_length=hop)


# ---------------------------------------------------------------------------------------------------- grid
@dataclass
class Grid:
    times: np.ndarray  # seconds of every grid point
    beat: np.ndarray  # global index of its beat (0 = first tracked beat)
    sub: np.ndarray  # 0..N-1
    step: np.ndarray  # local subdivision length (s) at that point
    n_sub: int


def build_grid(beats: np.ndarray, n_sub: int) -> Grid:
    """Each interval between consecutive beats split into n_sub equal parts (the last beat gets only its sub 0)."""
    times, beat, sub, step = [], [], [], []
    for i in range(len(beats) - 1):
        d = (beats[i + 1] - beats[i]) / n_sub
        for s in range(n_sub):
            times.append(beats[i] + s * d)
            beat.append(i)
            sub.append(s)
            step.append(d)
    if len(beats) >= 2:
        times.append(beats[-1])
        beat.append(len(beats) - 1)
        sub.append(0)
        step.append((beats[-1] - beats[-2]) / n_sub)
    return Grid(np.array(times), np.array(beat, int), np.array(sub, int), np.array(step), n_sub)


@dataclass
class Assigned:
    """Onsets assigned to grid points: one per grid point at most (the nearest one)."""
    point: np.ndarray  # grid point index
    time: np.ndarray  # onset time
    dev: np.ndarray  # deviation in fractions of the local step (+ late)
    n_total: int = 0
    n_outside: int = 0  # before the first / after the last beat
    n_far: int = 0  # further than max_dev from every grid point
    n_double: int = 0  # a second onset at an already taken grid point


def assign(onsets: np.ndarray, grid: Grid, max_dev: float = 0.4) -> Assigned:
    t = grid.times
    res = Assigned(np.array([], int), np.array([]), np.array([]), n_total=len(onsets))
    best: dict[int, tuple[float, float]] = {}
    for o in onsets:
        if len(t) < 2 or o < t[0] - max_dev * grid.step[0] or o > t[-1] + max_dev * grid.step[-1]:
            res.n_outside += 1
            continue
        j = int(np.searchsorted(t, o))
        cands = [k for k in (j - 1, j) if 0 <= k < len(t)]
        k = min(cands, key=lambda k: abs(o - t[k]))
        dev = (o - t[k]) / grid.step[k]
        if abs(dev) > max_dev:
            res.n_far += 1
            continue
        if k in best:
            res.n_double += 1
            if abs(dev) >= abs(best[k][1]):
                continue
        best[k] = (o, dev)
    if best:
        ks = sorted(best)
        res.point = np.array(ks, int)
        res.time = np.array([best[k][0] for k in ks])
        res.dev = np.array([best[k][1] for k in ks])
    return res


# ---------------------------------------------------------------------------------------------------- cycle
def bar_info(beats: np.ndarray, downbeats: np.ndarray) -> tuple[int | None, int | None]:
    """(beats per bar, phase: beat index mod beats per bar of the downbeats), from the downbeats; None if unknown."""
    if len(downbeats) < 2:
        return None, None
    idx = np.array([int(np.argmin(np.abs(beats - d))) for d in downbeats])
    gaps = np.diff(idx)
    gaps = gaps[gaps > 0]
    if not len(gaps):
        return None, None
    gaps = gaps[gaps > 1]  # (two downbeats on neighbouring beats: tracker noise, not a 1-beat bar)
    if not len(gaps):
        return None, None
    per_bar = int(np.bincount(gaps).argmax())
    phase = int(np.bincount(idx % per_bar, minlength=per_bar).argmax())
    return per_bar, phase


def cycle_start(beats: np.ndarray, downbeats: np.ndarray, start_offset: int) -> tuple[int, str]:
    """Global beat index (mod the cycle) where the cycle starts, and how it was found."""
    per_bar, phase = bar_info(beats, downbeats)
    if phase is None:
        return start_offset, "cycle starts at the first tracked beat (no downbeats)" + (
            f" + {start_offset} beats" if start_offset else "")
    # first downbeat of the recording as the cycle's beat 1 (for a two-bar cycle: which bar is first is a guess)
    first = int(np.argmin(np.abs(beats - downbeats[0])))
    if first % per_bar != phase:
        first = phase
    return first + start_offset, (f"downbeats: {per_bar} beats per bar; cycle starts at the first downbeat "
                                  f"(t={beats[first]:.2f}s)" + (f" + {start_offset} beats" if start_offset else ""))


@dataclass
class PositionStats:
    beat: int  # 0-based beat in the cycle
    sub: int
    n: int
    median: float  # % of a step
    mean: float
    sd: float
    median_ms: float
    mean_ms: float


@dataclass
class Result:
    tempo_bpm: float
    step_ms: float
    n_sub: int
    cycle_beats: int
    positions: list[PositionStats]
    assigned: Assigned
    beats: Beats
    notes: list[str] = field(default_factory=list)
    reference: str = "beat grid"
    grid_beats: np.ndarray = field(default_factory=lambda: np.array([]))  # the (cleaned, smoothed) beats used
    beat_labels: list[str] = field(default_factory=list)  # each grid beat's beat in the cycle: "1".."cycle"
    onset_labels: list[str] = field(default_factory=list)  # each assigned onset: "3.5 -12%"


def fold(grid: Grid, a: Assigned, cycle_beats: int, start: "int | np.ndarray", step_ms: float,
         devs: np.ndarray | None = None, points: np.ndarray | None = None) -> list[PositionStats]:
    devs = a.dev if devs is None else devs
    points = a.point if points is None else points
    n_sub = grid.n_sub
    beat = grid.beat[points]
    st = start[beat] if isinstance(start, np.ndarray) else start  # (per beat: the count restarts at given downbeats)
    pos = ((beat - st) % cycle_beats) * n_sub + grid.sub[points]
    out = []
    for p in range(cycle_beats * n_sub):
        d = devs[pos == p] * 100
        n = len(d)
        med = float(np.median(d)) if n else float("nan")
        mean = float(np.mean(d)) if n else float("nan")
        sd = float(np.std(d, ddof=1)) if n > 1 else float("nan")
        out.append(PositionStats(p // n_sub, p % n_sub, n, med, mean, sd, med * step_ms / 100, mean * step_ms / 100))
    return out


def anchor_positions(positions: list[PositionStats], how: str, step_ms: float) -> float:
    """Shift every position so that the on-beat positions average 0 ("beats") or the cycle's first position is 0
    ("downbeat"); returns the shift (% of a step) taken off. Removes a constant latency between the beat tracker
    and the onset detector (librosa's beat_track lags ~10 ms). "none": 0. A number (e.g. "-18.1"): that value (% of
    a step, as measured without an anchor) becomes 0, e.g. another track's position 1 on the same beats, so this
    track is measured against that one's 1."""
    if how == "none":
        return 0.0
    if how == "beats":
        meds = [p.median for p in positions if p.sub == 0 and p.n]
    elif how == "downbeat":
        meds = [positions[0].median] if positions and positions[0].n else []
    else:
        try:
            meds = [float(how)]
        except ValueError:
            raise ValueError(f"anchor is none, beats, downbeat or a number, not {how!r}") from None
    if not meds:
        return 0.0
    bias = float(np.mean(meds))
    for p in positions:
        p.median -= bias
        p.mean -= bias
        p.median_ms = p.median * step_ms / 100
        p.mean_ms = p.mean * step_ms / 100
    return bias


def reference_devs(grid: Grid, target: Assigned, ref: Assigned) -> tuple[np.ndarray, np.ndarray]:
    """Asynchrony to the reference band, at the grid points where both have an onset (as Poole 2021 against the
    bell): (target - reference) / local step."""
    ref_at = dict(zip(ref.point.tolist(), ref.time.tolist()))
    pts, devs = [], []
    for k, t in zip(target.point.tolist(), target.time.tolist()):
        if k in ref_at:
            pts.append(k)
            devs.append((t - ref_at[k]) / grid.step[k])
    return np.array(pts, int), np.array(devs)


def analyse(y: np.ndarray, sr: int, *, n_sub: int = 4, cycle_beats: int = 4, start_offset: int = 0,
            highpass: float | None = None, lowpass: float | None = None, hop: int = 128,
            max_dev: float = 0.4, smooth: int = 8, tempo_factor: float = 1.0, tracker: str = "auto",
            backtrack: bool = True, delta: float = 0.07, ref_highpass: float | None = None,
            ref_lowpass: float | None = None, beats: Beats | None = None, anchor: str = "auto",
            first_downbeat: float | list[float] | None = None, clean: bool = True,
            t0: float = 0) -> Result:
    """t0: where the audio starts in the whole file (s); only for the times in the notes."""
    notes = []
    b = beats if beats is not None else track_beats(y, sr, tracker)
    if b.note:
        notes.append(b.note)
    breaks: list[float] = []
    if clean:
        cleaned, cl = clean_beats(b.beats)
        b = Beats(cleaned, b.downbeats, b.tracker, b.note)
        notes.append(cl.text(t0))
        breaks = [t for t, _, _ in cl.uncertain]
    b = change_tempo(b, tempo_factor)
    if len(b.beats) < cycle_beats + 2:
        raise SystemExit(f"only {len(b.beats)} beats tracked: too short for a {cycle_beats}-beat cycle")
    sm = smooth_beats(b.beats, smooth, breaks)
    grid = build_grid(sm, n_sub)
    ibi = float(np.median(np.diff(sm)))
    tempo = 60 / ibi
    step_ms = ibi / n_sub * 1000
    onsets = detect_onsets(band_filter(y, sr, highpass, lowpass), sr, hop, backtrack, delta)
    a = assign(onsets, grid, max_dev)
    if first_downbeat is not None:  # (given by ear: overrides the tracker's downbeats)
        times = sorted([first_downbeat] if np.isscalar(first_downbeat) else list(first_downbeat))
        firsts = sorted({int(np.argmin(np.abs(sm - t))) for t in times})
        # each beat counts from the latest given downbeat at or before it (the beats before the first: from the first)
        start = np.array([max([f for f in firsts if f <= i], default=firsts[0]) + start_offset
                          for i in range(len(sm))])
        how = ("cycle starts at the given downbeat" + ("s" if len(firsts) > 1 else "") + " (beats at "
               + ", ".join(f"t={sm[f] + t0:.2f}s ({(sm[f] - t) * 1000:+.0f} ms)" for f, t in zip(firsts, times))
               + ")" + (f" + {start_offset} beats" if start_offset else ""))
    else:
        start, how = cycle_start(sm, b.downbeats, start_offset)
    notes.append(how)
    reference = "beat grid (Beat This!, smoothed over %d beats)" % smooth if b.tracker == "beat_this" else \
        "beat grid (librosa, smoothed over %d beats)" % smooth
    if ref_highpass or ref_lowpass:
        ref_on = detect_onsets(band_filter(y, sr, ref_highpass, ref_lowpass), sr, hop, backtrack, delta)
        ref = assign(ref_on, grid, max_dev)
        pts, devs = reference_devs(grid, a, ref)
        positions = fold(grid, a, cycle_beats, start, step_ms, devs, pts)
        reference = (f"onsets in the reference band ({band_text(ref_highpass, ref_lowpass)}), "
                     f"{len(pts)} pairs at shared grid points")
        anchor = "none" if anchor == "auto" else anchor
    else:
        positions = fold(grid, a, cycle_beats, start, step_ms)
    if anchor == "auto":  # (Beat This! puts its beats on the onsets; librosa's beat_track lags them)
        anchor = "beats" if b.tracker == "librosa" else "none"
    bias = anchor_positions(positions, anchor, step_ms)
    if anchor != "none":
        what = {"beats": "on-beat positions", "downbeat": "first position"}.get(anchor, f"given value {anchor}%")
        reference += f"; anchored to the {what} (shifted by {-bias:+.1f}% of a step)"
    st = start if isinstance(start, np.ndarray) else np.full(len(sm), start)
    in_cycle = (np.arange(len(sm)) - st) % cycle_beats
    beat_labels = [str(int(k) + 1) for k in in_cycle]
    onset_labels = [f"{position_label(int(in_cycle[grid.beat[k]]), int(grid.sub[k]), n_sub)} {d * 100:+.0f}%"
                    for k, d in zip(a.point, a.dev)]
    return Result(tempo, step_ms, n_sub, cycle_beats, positions, a, b, notes, reference, sm, beat_labels,
                  onset_labels)


# ---------------------------------------------------------------------------------------------------- output
def band_text(hp, lp) -> str:
    if hp and lp:
        return f"{hp:g}-{lp:g} Hz"
    if hp:
        return f"above {hp:g} Hz"
    if lp:
        return f"below {lp:g} Hz"
    return "full band"


def ostinato_groove(r: Result, min_count: int = 3) -> tuple[list[int], list[float]]:
    """One value per cycle position in 1/64 of a step (round(median% * 64 / 100), clamped -32..31; 0 where fewer
    than min_count onsets), and the same as percents (value * 100 / 64, exactly what Ostinato stores)."""
    lo, hi = -OSTINATO_RES // 2, OSTINATO_RES // 2 - 1
    vals = [max(lo, min(hi, round(p.median * OSTINATO_RES / 100))) if p.n >= min_count else 0 for p in r.positions]
    return vals, [round(v * 100 / OSTINATO_RES, 4) for v in vals]


def position_label(beat: int, sub: int, n_sub: int) -> str:
    x = beat + 1 + sub / n_sub
    return f"{x:g}"


def report(r: Result, min_count: int = 3, band: str = "full band") -> str:
    a = r.assigned
    used = len(a.point)
    lines = [
        f"Beat tracker: {r.beats.tracker}; {len(r.beats.beats)} beats, {len(r.beats.downbeats)} downbeats.",
        f"Tempo: {r.tempo_bpm:.1f} BPM (beats as tracked; may be half or double the felt tempo: "
        f"{r.tempo_bpm / 2:.1f} or {r.tempo_bpm * 2:.1f} - see --tempo-factor). "
        f"Step (1/{r.n_sub} beat) = {r.step_ms:.1f} ms.",
        f"Onsets ({band}): {a.n_total} found, {used} on the grid; {a.n_far} further than the limit from any grid "
        f"point, {a.n_double} doubles at a taken point, {a.n_outside} outside the tracked beats.",
        f"Reference: {r.reference}.",
    ] + [f"Note: {n}" for n in r.notes]
    lines.append("")
    lines.append(f"{'pos':>6} {'n':>5} {'median%':>8} {'mean%':>7} {'sd%':>6} {'median ms':>10} {'mean ms':>8}")
    for p in r.positions:
        if p.n == 0:
            lines.append(f"{position_label(p.beat, p.sub, r.n_sub):>6} {0:>5} {'-':>8} {'-':>7} {'-':>6} "
                         f"{'-':>10} {'-':>8}")
            continue
        sd = f"{p.sd:6.1f}" if p.n > 1 else f"{'-':>6}"
        lines.append(f"{position_label(p.beat, p.sub, r.n_sub):>6} {p.n:>5} {p.median:8.1f} {p.mean:7.1f} {sd} "
                     f"{p.median_ms:10.1f} {p.mean_ms:8.1f}")
    vals, pcts = ostinato_groove(r, min_count)
    lines.append("")
    lines.append(f"Ostinato groove ({len(vals)} steps of 1/{r.n_sub} beat; 1/64 of a step; "
                 f"positions with < {min_count} onsets as 0):")
    lines.append(f"  values   = {vals}")
    lines.append(f"  ostinato_set_groove(percents={pcts})")
    if r.n_sub != 4:
        lines.append(f"  (the tracks need a step of 1/{r.n_sub} beat: ostinato_set_length)")
    if not 2 <= len(vals) <= 64:
        lines.append("  (Ostinato takes 2..64 steps: shorten --cycle-beats or --subdivisions)")
    return "\n".join(lines)


def write_labels(path: str, times: np.ndarray, labels: list[str]) -> None:
    """time,label per line (CSV), as Sonic Visualiser imports and exports a labelled time instants layer."""
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        for t, lab in zip(times, labels):
            f.write(f"{t:.4f},{lab}\n")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0],
                                 formatter_class=argparse.ArgumentDefaultsHelpFormatter)
    ap.add_argument("audio", help="wav/mp3/flac file")
    ap.add_argument("--subdivisions", "-n", type=int, default=4, help="grid points per beat (4: sixteenths)")
    ap.add_argument("--cycle-beats", type=int, default=4, help="beats per cycle (4: a bar of 4/4, 8: two bars)")
    ap.add_argument("--first-downbeat", type=float, nargs="+", metavar="SECONDS",
                    help="time (s, in the whole file) of a downbeat that starts the cycle, set by ear; overrides "
                         "the tracker's downbeats. Several: the count restarts at each (e.g. after a gap)")
    ap.add_argument("--no-clean-beats", action="store_true",
                    help="use the tracker's beats as they are (default: drop double beats, fill missed ones)")
    ap.add_argument("--start-offset-beats", type=int, default=0, help="shift the cycle start by this many beats")
    ap.add_argument("--highpass", type=float, help="only onsets above this frequency (Hz), e.g. 5000 for hi-hat")
    ap.add_argument("--lowpass", type=float, help="only onsets below this frequency (Hz), e.g. 150 for kick")
    ap.add_argument("--ref-highpass", type=float, help="reference mode: deviations against onsets in this band")
    ap.add_argument("--ref-lowpass", type=float, help="reference mode: deviations against onsets in this band")
    ap.add_argument("--hop", type=int, default=128, help="onset hop in samples (128 at 44.1 kHz = 2.9 ms)")
    ap.add_argument("--start", type=float, default=0, help="analyse from this time (s)")
    ap.add_argument("--duration", type=float, help="analyse only this many seconds from --start")
    ap.add_argument("--sr", type=int, default=44100, help="sample rate to load at")
    ap.add_argument("--max-dev", type=float, default=40, help="ignore onsets further than this %% of a step")
    ap.add_argument("--min-count", type=int, default=3, help="fewer onsets at a position: 0 in the groove")
    ap.add_argument("--smooth-beats", type=int, default=8, help="local linear fit of the beats over this many "
                                                                "(removes tracker jitter); 0: raw beats")
    ap.add_argument("--tempo-factor", type=float, default=1, choices=[0.5, 1, 2],
                    help="2: tracker counted half notes (add a beat between); 0.5: it counted eighths")
    ap.add_argument("--anchor", default="auto", metavar="auto|none|beats|downbeat|PERCENT",
                    help="remove a constant offset: on-beat positions average 0 (beats), or position 1 is 0 "
                         "(downbeat); auto: beats with the librosa tracker, none with Beat This!. A number: that "
                         "value (unanchored %% of a step) becomes 0, e.g. another track's position 1 measured on "
                         "the same beats (--beats-from), to measure against that track's 1")
    ap.add_argument("--beats-from", nargs="+", metavar="FILE",
                    help="track beats/downbeats on these files (summed: e.g. all stems = the mix) instead of the "
                         "analysed one; onsets still come from the analysed file")
    ap.add_argument("--tracker", choices=["auto", "beat_this", "librosa"], default="auto")
    ap.add_argument("--no-backtrack", action="store_true", help="onset at the envelope peak, not backtracked")
    ap.add_argument("--delta", type=float, default=0.07, help="onset peak-picking threshold")
    ap.add_argument("--beats-out", help="also write the beats used (cleaned, smoothed) for Sonic Visualiser: "
                                        "time,beat in the cycle (CSV)")
    ap.add_argument("--onsets-out", help="also write the onsets on the grid for Sonic Visualiser: "
                                         "time,\"position deviation\" (CSV)")
    args = ap.parse_args(argv)

    import librosa

    y, sr = librosa.load(args.audio, sr=args.sr, mono=True, offset=args.start,
                         duration=args.duration)
    beats = None
    if args.beats_from:
        parts = [librosa.load(f, sr=args.sr, mono=True, offset=args.start, duration=args.duration)[0] for f in args.beats_from]
        n = max(len(p) for p in parts)
        mix = sum(np.pad(p, (0, n - len(p))) for p in parts)
        beats = track_beats(mix, sr, args.tracker)
        note = f"beats tracked on {len(parts)} file(s) given with --beats-from, onsets on the analysed file."
        beats.note = f"{beats.note} {note}" if beats.note else note
    r = analyse(y, sr, n_sub=args.subdivisions, cycle_beats=args.cycle_beats, start_offset=args.start_offset_beats,
                highpass=args.highpass, lowpass=args.lowpass, hop=args.hop, max_dev=args.max_dev / 100,
                smooth=args.smooth_beats, tempo_factor=args.tempo_factor, tracker=args.tracker,
                backtrack=not args.no_backtrack, delta=args.delta, ref_highpass=args.ref_highpass,
                ref_lowpass=args.ref_lowpass, anchor=args.anchor, beats=beats,
                first_downbeat=None if args.first_downbeat is None else [t - args.start for t in args.first_downbeat],
                clean=not args.no_clean_beats, t0=args.start)
    span = f"{args.start:g}-{args.start + len(y) / sr:g} s, " if args.start or args.duration else ""
    rel = "; times below are from the excerpt's start" if span else ""
    print(f"File: {args.audio} ({span}{len(y) / sr:.1f} s{rel})")
    print(report(r, args.min_count, band_text(args.highpass, args.lowpass)))
    # (Sonic Visualiser: File > Import Annotation Layer, a time instants layer; times in the whole file)
    if args.beats_out:
        write_labels(args.beats_out, r.grid_beats + args.start, r.beat_labels)
    if args.onsets_out:
        write_labels(args.onsets_out, r.assigned.time + args.start, r.onset_labels)
    return 0


if __name__ == "__main__":
    sys.exit(main())
