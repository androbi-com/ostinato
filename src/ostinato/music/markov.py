"""Finite-length Markov chains with constraints (Pachet, Roy & Barbieri 2011), device-independent.

A chain of N positions over S states: a start distribution, a transition matrix (one for all positions, or one per
position, e.g. per chord) and per-position weights phi[i][s] (0: forbidden, 1: free, in between: discouraged).
The backward pass computes, for every position and state, the weight of all the valid continuations; sampling with
the transitions reweighted by it gives exactly the chain's own distribution restricted to (and weighted by) the
constraints, without dead ends. Constraints that cannot be met are found before anything is sampled.
`best` is the single most likely sequence under the same weights (Viterbi).

Plain Python: S x S x N products, fast enough for a few dozen states and a thousand positions.
"""
from __future__ import annotations

import random
from typing import Callable, Sequence as Seq

Matrix = Seq[Seq[float]]


class Unsatisfiable(ValueError):
    """No sequence meets the constraints; `position`: the earliest position from which none does."""

    def __init__(self, position: int, message: str = ""):
        super().__init__(message or f"the constraints cannot be met from position {position}")
        self.position = position


def normalized(rows: Matrix) -> list[list[float]]:
    """Each row scaled to sum 1 (a row of zeros stays zeros: a state with no way on)."""
    out = []
    for r in rows:
        t = sum(r)
        out.append([x / t for x in r] if t > 0 else [0.0] * len(r))
    return out


def tempered(rows: Matrix, temperature: float) -> list[list[float]]:
    """Each weight to the power 1/temperature, rows normalized: below 1 sharper (the likely more likely), above 1
    flatter. Zeros stay zeros."""
    t = max(1e-3, float(temperature))
    return normalized([[x ** (1 / t) if x > 0 else 0.0 for x in r] for r in rows])


class ConstrainedChain:
    """start: S weights; transitions: an S x S matrix, or a function i -> the matrix into position i (1..N-1);
    phi: N lists of S weights."""

    def __init__(self, start: Seq[float], transitions: Matrix | Callable[[int], Matrix], phi: Seq[Seq[float]]):
        self.start = list(start)
        self.S = len(self.start)
        self.N = len(phi)
        self.phi = [list(p) for p in phi]
        self._m = transitions if callable(transitions) else (lambda i, m=transitions: m)
        if self.N == 0:
            raise ValueError("a chain has at least one position")
        if any(len(p) != self.S for p in self.phi):
            raise ValueError("phi: one weight per state at every position")
        self._z: list[list[float]] | None = None

    def matrix(self, i: int) -> Matrix:
        """The transitions into position i."""
        return self._m(i)

    def backward(self) -> list[list[float]]:
        """z[i][a]: the weight of everything that can follow state a at position i (rows rescaled to max 1; only
        their ratios matter). Unsatisfiable when a position has no state left, or none can start."""
        if self._z is not None:
            return self._z
        S, N = self.S, self.N
        z: list[list[float]] = [[0.0] * S for _ in range(N)]
        z[N - 1] = self._scaled(list(self.phi[N - 1]), N - 1)
        for i in range(N - 2, -1, -1):
            m, nxt = self.matrix(i + 1), z[i + 1]
            row = [self.phi[i][a] * sum(m[a][b] * nxt[b] for b in range(S) if nxt[b]) if self.phi[i][a] else 0.0
                   for a in range(S)]
            z[i] = self._scaled(row, i)
        if not any(self.start[a] * z[0][a] for a in range(S)):
            raise Unsatisfiable(0, "the constraints cannot be met from the start")
        self._z = z
        return z

    @staticmethod
    def _scaled(row: list[float], i: int) -> list[float]:
        top = max(row)
        if top <= 0:
            raise Unsatisfiable(i)
        return [x / top for x in row]

    def sample(self, rng: random.Random | None = None) -> list[int]:
        """A sequence of states, drawn from the constrained distribution."""
        rng = rng or random.Random()
        z = self.backward()
        seq = [self._draw(rng, [self.start[a] * z[0][a] for a in range(self.S)])]
        for i in range(1, self.N):
            row = self.matrix(i)[seq[-1]]
            seq.append(self._draw(rng, [row[b] * z[i][b] for b in range(self.S)]))
        return seq

    @staticmethod
    def _draw(rng: random.Random, weights: list[float]) -> int:
        x = rng.random() * sum(weights)
        last = 0
        for k, w in enumerate(weights):
            if w > 0:
                last = k
                x -= w
                if x < 0:
                    return k
        return last

    def probability(self, seq: Seq[int]) -> float:
        """How likely `sample` is to give this sequence (for tests: the product of its draws)."""
        z = self.backward()
        w = [self.start[a] * z[0][a] for a in range(self.S)]
        p = w[seq[0]] / sum(w)
        for i in range(1, self.N):
            row = self.matrix(i)[seq[i - 1]]
            w = [row[b] * z[i][b] for b in range(self.S)]
            t = sum(w)
            p *= w[seq[i]] / t if t else 0.0
        return p

    def weight(self, seq: Seq[int]) -> float:
        """A sequence's unnormalized weight: start x transitions x phi."""
        w = self.start[seq[0]] * self.phi[0][seq[0]]
        for i in range(1, self.N):
            w *= self.matrix(i)[seq[i - 1]][seq[i]] * self.phi[i][seq[i]]
        return w

    def best(self) -> list[int]:
        """The sequence of the greatest weight (Viterbi; ties: the lower state). Unsatisfiable as backward."""
        S, N = self.S, self.N
        score = [self.start[a] * self.phi[0][a] for a in range(S)]
        if max(score) <= 0:
            self.backward()  # (says from where)
            raise Unsatisfiable(0, "the constraints cannot be met from the start")
        score = self._scaled(score, 0)
        back: list[list[int]] = []
        for i in range(1, N):
            m = self.matrix(i)
            nxt, bk = [0.0] * S, [0] * S
            for b in range(S):
                if not self.phi[i][b]:
                    continue
                arg, top = 0, 0.0
                for a in range(S):
                    v = score[a] * m[a][b]
                    if v > top:
                        arg, top = a, v
                nxt[b], bk[b] = top * self.phi[i][b], arg
            if max(nxt) <= 0:
                self.backward()  # (the earliest position that fails, if it is an earlier one)
                raise Unsatisfiable(i)
            score = self._scaled(nxt, i)
            back.append(bk)
        last = max(range(S), key=lambda s: (score[s], -s))
        path = [last]
        for bk in reversed(back):
            path.append(bk[path[-1]])
        return path[::-1]
