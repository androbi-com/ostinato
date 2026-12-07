"""Running generative algorithms on tracks, on request (the page's Apply, ostinato_generate).

Device-independent: sequences are read and written through the session (ostinato.session).
"""
from __future__ import annotations

import copy
import random
import threading
from collections.abc import Iterator, Mapping

from . import get
from .base import GenContext
from ..model import Grid, Sequence


class OtherTracks(Mapping):
    """A run's view of the other tracks' patterns: read (a copy, with its time signature) when an algorithm asks for
    one, once per run."""

    def __init__(self, session, track: int):
        self._s, self._numbers = session, [t.track for t in session.tracks() if t.track != track]
        self._read: dict[int, Sequence] = {}

    def __getitem__(self, track: int) -> Sequence:
        if track not in self._numbers:
            raise KeyError(track)
        if track not in self._read:
            self._read[track] = self._s.read(track)
        return self._read[track]

    def __iter__(self) -> Iterator[int]:
        return iter(self._numbers)

    def __len__(self) -> int:
        return len(self._numbers)


class GenerativeEngine:
    def __init__(self, session):
        self.session = session
        # track -> (algorithm, the track before its first run, the track after each run): a series of runs
        self._series: dict[int, tuple[str, Sequence, list]] = {}
        self._lock = threading.RLock()

    def close(self) -> None:
        """The end of the session."""

    # ---------------------------------------------------------- one run
    def _context(self, track: int, cls, conf, intensity: int = 1, steps: int | None = None,
                 refresh: bool = False) -> tuple[Sequence, GenContext]:
        """-> (the track's sequence, the context of a run on it; with `steps`: on a pattern of that many steps, the
        same step length and time signature, the notes past its end left out)."""
        s = self.session
        seq = s.read(track, refresh=refresh)
        if seq.kind not in cls.kinds:
            raise ValueError(f"{cls.name} works on {' / '.join(cls.kinds)} tracks; track {track} is {seq.kind}")
        lim = s.limits(track)
        work = seq.copy()
        if steps is not None and seq.grid is not None and steps != seq.grid.steps:
            if isinstance(steps, bool) or not isinstance(steps, int) or steps < 1 or \
                    (lim.max_steps is not None and steps > lim.max_steps):
                raise ValueError(f"a pattern has 1..{lim.max_steps or 'any number of'} steps, not {steps!r}")
            work.grid = Grid(seq.grid.step, steps, seq.grid.name)
            work.length = seq.grid.step * steps
            work.events = [e for e in work.events if e.start < work.length]
            for e in work.events:
                e.length = min(e.length, work.length - e.start)
        seed = conf.values.get("seed")
        ctx = GenContext(track, work, s.key(track), s.all_keys(),
                         random.Random(seed) if seed is not None else random.Random(), max(1, intensity),
                         lim.max_notes, lim.max_steps, OtherTracks(s, track))
        return seq, ctx

    @staticmethod
    def _mark(seq: Sequence) -> tuple:
        return copy.deepcopy((seq.length, seq.events))

    def _origin(self, track: int, algorithm: str, seq: Sequence, start: bool = True) -> tuple[Sequence, list]:
        """-> (the track before the first run of this series, the list to add the track after this run to). The
        series goes on while the track is as one of its runs (or its start) left it, and the algorithm the same;
        else a new one starts here (start=False: only says so)."""
        ser = self._series.get(track)
        if ser is None or ser[0] != algorithm or self._mark(seq) not in ser[2]:
            ser = (algorithm, seq.copy(), [self._mark(seq)])
            if start:
                self._series[track] = ser
        return ser[1].copy(), ser[2]

    def preview(self, track: int, algorithm: str, override: dict | None = None) -> dict:
        """What a run would do, for the options form (the algorithm's plan); nothing is written."""
        cls = get(algorithm)
        conf = cls.load_config(override)
        seq, ctx = self._context(track, cls, conf)
        ctx.origin, _ = self._origin(track, algorithm, seq, start=False)
        plan = cls(conf.values).plan(ctx) or {}
        return {"track": track, "algorithm": algorithm, **plan, "config_notes": conf.notes}

    def run_once(self, track: int, algorithm: str, override: dict | None = None, label: str | None = None,
                 intensity: int = 1, refresh: bool = True, steps: int | None = None) -> dict:
        """One run, written to the track (one undo step). steps: first make the pattern that long (e.g. what the
        algorithm's plan offers); an "auto" time signature that the new length would change is kept."""
        cls = get(algorithm)
        s = self.session
        with self._lock:
            conf = cls.load_config(override)
            seq, ctx = self._context(track, cls, conf, intensity, steps, refresh)
            ctx.origin, after = self._origin(track, algorithm, seq)
            res = cls(conf.values).apply(ctx)
            resized = res.seq.grid != seq.grid
            changed = res.seq.events != seq.events or resized
            auto = s.signature_setting(track) == "auto"
            report = s.write(track, res.seq, label or algorithm, source="generator", key=res.key) if changed else None
            if resized and auto and seq.meter is not None and s.read(track).meter != seq.meter:
                s.set_signature(track, str(seq.meter), source="generator")  # (the one the run counted in)
                res.summary.append(f"time signature kept at {seq.meter}")
            if resized and report is not None:
                res.summary.insert(0, f"length {res.seq.grid.steps} steps (was {seq.grid.steps})")
            if report is not None:
                after.append(self._mark(s.read(track)))
        s.log("generate", track, f"{algorithm}" + (f" (intensity {intensity})" if intensity > 1 else "") + ": "
              + "; ".join(res.summary), {"scale": res.scale_note})
        return {"track": track, "algorithm": algorithm, "scale": res.scale_note, "changes": res.summary,
                "intensity": intensity, "written": bool(report and (report.changed or report.length_changed)),
                "config": conf.source, "config_notes": conf.notes}
