"""An algorithm's options before a run (its `asks`) as parameters a controller can turn: each a list of choices, a
number in a range (one notch per step; a setting that may be empty has one more notch below its range: empty), an
on / off, or a number without a range (by its default's kind). The same rules as the page's form (ui/form.js):
choices "#track" (the device's tracks but the run's own), "@name" (the names in the setup's table `name`), ranges by
path or by the table ("a.*"), labels, and show_if (a setting that matters only with another's value: its knob stays
where it is, out of use until then).

The knobs: 16 places (two rows of 8, in groups of 4), each an option or empty, the same for an algorithm whatever its
values: its `knobs` (in that order), else the options among its `asks` that a knob can turn, one after another."""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any


@dataclass
class Param:
    path: str  # "changes.mean"
    label: str  # "changes mean" (for a screen: short)
    kind: str  # "choice" / "range" / "bool" / "number"
    choices: list = field(default_factory=list)
    labels: dict = field(default_factory=dict)  # choice -> how it is shown
    lo: float = 0.0
    hi: float = 1.0
    step: float = 1.0
    nullable: str | None = None  # a range that may be empty: what empty means (the notch below lo)
    integer: bool = False
    off: str = ""  # why it is out of use now ("only with rhythm follow"; empty: in use)

    # ---- the value as text, as a position (0..1, for a ring of lights), and one step on
    def text(self, v: Any) -> str:
        if v is None:
            return self.nullable or "empty"
        if self.kind == "choice":
            s = self.labels.get(str(v))
            return s if s else f"track {v}" if isinstance(v, int) and not isinstance(v, bool) else str(v)
        if self.kind == "bool":
            return "on" if v else "off"
        if isinstance(v, float) and not self.integer:
            digits = max(0, -math.floor(math.log10(self.step))) if 0 < self.step < 1 else 0
            return f"{v:.{digits}f}"
        return str(v)

    def notches(self) -> int:
        return max(1, round((self.hi - self.lo) / self.step)) if self.step > 0 else 1

    def position(self, v: Any) -> float:
        if self.kind == "choice":
            n = len(self.choices)
            i = self._index(v)
            return 0.0 if n < 2 or i is None else i / (n - 1)
        if self.kind == "bool":
            return 1.0 if v else 0.0
        if self.kind == "range":
            if v is None:
                return 0.0
            return max(0.0, min(1.0, (float(v) - self.lo) / ((self.hi - self.lo) or 1)))
        return 0.5

    def _index(self, v: Any) -> int | None:
        return next((i for i, c in enumerate(self.choices) if str(c) == str(v)), None)

    def stepped(self, v: Any, delta: int) -> Any:
        """The value `delta` notches on (negative: back), clamped (lists do not wrap)."""
        if delta == 0:
            return v
        if self.kind == "choice":
            if not self.choices:
                return v
            i = self._index(v)
            i = (0 if delta > 0 else len(self.choices) - 1) if i is None else i + delta
            return self.choices[max(0, min(len(self.choices) - 1, i))]
        if self.kind == "bool":
            return delta > 0
        if self.kind == "range":
            if v is None:  # (the empty notch: up goes to the range's start)
                return self._num(self.lo + (delta - 1) * self.step) if delta > 0 else None
            n = round((float(v) - self.lo) / self.step) + delta
            if n < 0 and self.nullable is not None:
                return None
            n = max(0, min(self.notches(), n))
            return self._num(self.lo + n * self.step)
        # a number without a range: by its kind, never below 0
        x = (v or 0) + delta * (1 if self.integer else 0.1)
        return self._num(max(0, x))

    def _num(self, x: float):
        if self.integer:
            return int(round(x))
        return round(x, 6)

    def from_position(self, pos: float, v: Any = None) -> Any:
        """The value at a knob's position (0..1), for controls that send where they are."""
        pos = max(0.0, min(1.0, pos))
        if self.kind == "choice":
            return self.choices[round(pos * (len(self.choices) - 1))] if self.choices else v
        if self.kind == "bool":
            return pos >= 0.5
        if self.kind == "range":
            n = self.notches() + (1 if self.nullable is not None else 0)
            k = round(pos * n)
            if self.nullable is not None:
                if k == 0:
                    return None
                k -= 1
            return self._num(self.lo + k * self.step)
        return v


def get_path(d: dict, path: str):
    for k in path.split("."):
        if not isinstance(d, dict) or k not in d:
            return None
        d = d[k]
    return d


def set_path(d: dict, path: str, v) -> None:
    ks = path.split(".")
    for k in ks[:-1]:
        d = d.setdefault(k, {})
    d[ks[-1]] = v


def _range(ui: dict, path: str):
    r = ui.get("ranges", {})
    if path in r:
        return r[path]
    parent = path.rsplit(".", 1)[0] if "." in path else ""
    return r.get(parent + ".*") if parent else None


def _choices(ui: dict, path: str, values: dict, tracks: list[int], own: int | None):
    c = ui.get("choices", {}).get(path)
    if not c:
        return None
    out = []
    for x in c:
        if x == "#track":
            out += [t for t in tracks if t != own]
        elif isinstance(x, str) and x.startswith("@"):
            out += [k for k in (values.get(x[1:]) or {}) if not k.startswith("_")]
        else:
            out.append(x)
    return out


def _leaves(schema: dict, prefix: str = ""):
    for k, dv in schema.items():
        if k.startswith("_"):
            continue
        path = f"{prefix}.{k}" if prefix else k
        if isinstance(dv, dict) and not dv.get("_open"):
            yield from _leaves(dv, path)
        else:
            yield path, dv


def shown(ui: dict, path: str, values: dict) -> bool:
    """show_if: {path: {other path: a value or a list of them}}."""
    cond = ui.get("show_if", {}).get(path)
    if not cond:
        return True
    for other, want in cond.items():
        v = get_path(values, other)
        if v not in (want if isinstance(want, list) else [want]):
            return False
    return True


KNOBS = 16


def why_off(ui: dict, path: str, values: dict) -> str:
    """"" when the setting matters with these values; else when it would (show_if), for a screen."""
    if shown(ui, path, values):
        return ""
    cond = ui.get("show_if", {}).get(path, {})
    return "only with " + " and ".join(
        f"{o.replace('_', ' ')} {' / '.join(map(str, w if isinstance(w, list) else [w]))}" for o, w in cond.items())


def layout(schema: dict, asks: tuple[str, ...], knobs: tuple = ()) -> list[str | None]:
    """The option at each of the 16 knobs (None: none there): `knobs` as given, else the turnable leaves of `asks`
    in the setup's order."""
    if knobs:
        out = list(knobs)[:KNOBS]
    else:
        out = [path for path, dv in _leaves(schema) if any(path == a or path.startswith(a + ".") for a in asks)
               and _turnable(schema.get("_ui", {}), path, dv)][:KNOBS]
    return out + [None] * (KNOBS - len(out))


def _turnable(ui: dict, path: str, dv) -> bool:
    if isinstance(dv, (list, dict)):
        return False  # (several choices at once, a table: the page only)
    if path in ui.get("choices", {}) or isinstance(dv, bool) or _range(ui, path):
        return True
    return isinstance(dv, (int, float))  # (a text: the page only)


def describe(schema: dict, slots: list[str | None], values: dict, tracks: list[int] = (),
             own: int | None = None) -> list[Param | None]:
    """The parameter at each knob (`slots`: layout's), None where there is none; one that does not matter with these
    values (show_if) is there all the same, `off` saying when it would."""
    ui = schema.get("_ui", {})
    leaves = dict(_leaves(schema))
    return [_param(ui, path, leaves[path], values, tracks, own) if path in leaves else None for path in slots]


def _param(ui: dict, path: str, dv, values: dict, tracks: list[int], own: int | None) -> Param | None:
    if not _turnable(ui, path, dv):
        return None
    label = path.replace("_", " ").replace(".", " ")
    choices = _choices(ui, path, values, list(tracks), own)
    rng = _range(ui, path)
    if choices is not None:
        p = Param(path, label, "choice", choices, dict(ui.get("labels", {}).get(path, {})))
    elif isinstance(dv, bool):
        p = Param(path, label, "bool")
    elif rng:
        nullable = None
        if dv is None:
            nullable = ui.get("placeholders", {}).get(path) or "empty"
            nullable = nullable[len("empty: "):] if nullable.startswith("empty: ") else nullable
        integer = all(float(x).is_integer() for x in rng) and not isinstance(dv, float)
        p = Param(path, label, "range", lo=float(rng[0]), hi=float(rng[1]), step=float(rng[2]),
                  nullable=nullable, integer=integer)
    else:
        p = Param(path, label, "number", integer=isinstance(dv, int))
    p.off = why_off(ui, path, values)
    return p
