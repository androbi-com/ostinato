"""What the variation algorithms (melodic_swapper, rhythmic_swapper) share: how many places change per run (a
Gaussian cut off below a minimum, capped) and which (by their place in a group and their metric place, drawn without
replacement, clustered or not). Not an algorithm itself: no @register."""
from __future__ import annotations

import math
from statistics import NormalDist

from ..model import Event, Sequence
from ..music import meter as MT
from .base import GenContext, weighted_choice

PER = ("pattern", "bar", "phrase")


def unit(cfg: dict, key: str) -> float:
    cfg[key] = max(0.0, min(1.0, float(cfg[key])))
    return cfg[key]


def check_counting(cfg: dict, notes: list[str]) -> None:
    """The shared settings: changes (mean, min, max_fraction), variance, intensity_gain, positions, metric,
    clustering."""
    ch = cfg["changes"]
    ch["mean"] = max(0.0, min(64.0, float(ch["mean"])))
    ch["min"] = max(1, min(64, int(ch["min"])))
    cfg["variance"] = max(0.0, min(16.0, float(cfg["variance"])))
    unit(ch, "max_fraction")
    cfg["intensity_gain"] = max(0.0, min(4.0, float(cfg["intensity_gain"])))
    pos = cfg["positions"]
    for k in ("start", "middle", "end"):
        pos[k] = max(0.0, float(pos[k]))
    if pos["per"] not in PER:
        notes.append(f"positions.per: {pos['per']!r} is not one of {', '.join(PER)}; using pattern")
        pos["per"] = "pattern"
    for k in cfg["metric"]:
        cfg["metric"][k] = max(0.0, float(cfg["metric"][k]))
    unit(cfg, "clustering")


class Variation:
    """Mixed into a Generator whose cfg has the settings check_counting checks."""
    cfg: dict

    def skips(self, e: Event) -> bool:
        """An event that never changes (whatever its place)."""
        return False

    def cap(self, n: int, available: int) -> int:
        return min(max(1, math.floor(self.cfg["changes"]["max_fraction"] * n + 1e-9)), available)

    def mean_count(self, n: int, available: int) -> float:
        """What the plan says: the expected count (before rounding), capped."""
        ch = self.cfg["changes"]
        return min(self.cap(n, available), round(self.expected(ch["mean"], self.cfg["variance"], ch["min"]), 1))

    def count(self, ctx: GenContext, n: int, available: int) -> int:
        ch = self.cfg["changes"]
        mean = ch["mean"] * (1 + self.cfg["intensity_gain"] * (max(1, ctx.intensity) - 1))
        lo, sd = ch["min"], self.cfg["variance"]
        k = max(lo, round(self.cut_gauss(mean, sd, lo, ctx.rng.random())))
        return min(k, max(1, math.floor(ch["max_fraction"] * n + 1e-9)), available)

    @staticmethod
    def cut_gauss(mean: float, sd: float, lo: float, u: float) -> float:
        """A Gaussian draw cut off below lo (u: uniform in [0, 1)): only the part at or above lo, its shape kept."""
        if sd <= 0:
            return max(mean, lo)
        nd = NormalDist(mean, sd)
        p = nd.cdf(lo)
        if p > 1 - 1e-9:  # (lo far above the mean: nothing left to draw from)
            return lo
        return nd.inv_cdf(min(1 - 1e-12, max(1e-12, p + (1 - p) * u)))

    @staticmethod
    def expected(mean: float, sd: float, lo: float) -> float:
        """The cut-off Gaussian's mean."""
        if sd <= 0:
            return max(mean, lo)
        a = (lo - mean) / sd
        tail = 1 - NormalDist().cdf(a)
        return lo if tail < 1e-9 else mean + sd * math.exp(-a * a / 2) / math.sqrt(2 * math.pi) / tail

    def position_weights(self, seq: Sequence, line: list[Event]) -> list[float]:
        """Each event's weight to be changed: its place in its group (pattern, bar, phrase) times its metric place."""
        cfg = self.cfg
        pos, met = cfg["positions"], cfg["metric"]
        m = MT.of(seq)
        if pos["per"] == "bar":
            group = [int(e.start // m.bar) for e in line]
        elif pos["per"] == "phrase":
            group, g = [], 0
            for i, e in enumerate(line):
                if i and e.start - line[i - 1].end >= m.beat:
                    g += 1
                group.append(g)
        else:
            group = [0] * len(line)
        out = []
        for i, e in enumerate(line):
            first = i == 0 or group[i - 1] != group[i]
            last = i == len(line) - 1 or group[i + 1] != group[i]
            w = pos["start"] if first else pos["end"] if last else pos["middle"]
            w *= met["downbeat"] if e.start % m.bar == 0 else met["beat"] if e.start % m.beat == 0 else met["offbeat"]
            if self.skips(e):
                w = 0.0
            out.append(w)
        return out

    def choose(self, ctx: GenContext, weights: list[float], k: int) -> list[int]:
        """k positions, drawn one after the other without replacement; clustering pulls towards those drawn."""
        n, c = len(weights), self.cfg["clustering"]
        chosen: list[int] = []
        for _ in range(k):
            w = []
            for j, x in enumerate(weights):
                if j in chosen or x <= 0:
                    w.append(0.0)
                    continue
                if chosen and c > 0:
                    d = min(min(abs(j - i), n - abs(j - i)) for i in chosen)
                    x *= (1 - c) + c * 0.5 ** (d - 1)
                w.append(x)
            if not any(w):
                break
            chosen.append(weighted_choice(ctx.rng, list(range(n)), w))
        return sorted(chosen)

