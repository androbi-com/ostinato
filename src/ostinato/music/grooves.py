"""Groove presets: timing feels measured in recordings (see GROOVES.md for the studies and how the numbers were derived).

A preset is a Groove on its own grid: per step an exact fraction of a step, computed from the figures the study gives
(beats, milliseconds at its tempo, a swing ratio, proportions: see GROOVES.md), never rounded here (a device that
plays offsets more coarsely rounds them when they are written there). It can be applied to tracks of that step length, or of
a finer one that divides it (a 1/4 waltz on 1/8 steps: the lag is sampled between the beats), as long as no step needs
more than the groove's range. Ternary feels never go onto binary grids and vice versa.

The user's own presets (grooves saved from the page or by Claude) are kept in <config>/groove_presets.json and listed
after the shipped ones (all_presets, by_name); only they can be deleted.
"""
from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction

from ..model import GROOVE_MAX, GROOVE_MIN, Groove


@dataclass(frozen=True)
class Preset:
    name: str  # the id: "samba"
    label: str  # "Samba"
    step: Fraction  # beats per step of the grid it was measured on
    values: tuple[Fraction, ...]  # per step, its offset as a fraction of that step
    description: str  # what it is, in a line
    source: str  # the study, short
    user: bool = False  # saved by the user (groove_presets.json), not shipped

    @property
    def groove(self) -> Groove:
        return Groove(list(self.values), self.step, self.name)


F = Fraction


def _beats(*xs) -> tuple[Fraction, ...]:
    """Offsets given in beats, on sixteenth steps: x 4."""
    return tuple(F(str(x)) * 4 for x in xs)


def _ratio(r) -> Fraction:
    """A swing ratio r (long : short): the off-beat moves 2r / (1 + r) - 1 of a step."""
    r = F(str(r))
    return 2 * r / (1 + r) - 1


def _ms(at: dict[int, int], steps: int = 32, ms_per_step: int = 75) -> tuple[Fraction, ...]:
    """Milliseconds at given steps (1-based), at a tempo where a step lasts ms_per_step (200 BPM: 75 ms)."""
    return tuple(F(at.get(i + 1, 0), ms_per_step) for i in range(steps))


def _proportions(*ps) -> tuple[Fraction, ...]:
    """A beat divided A : B : C ...: each part's onset, against the even ones, in steps (one part a step)."""
    ps = [F(str(x)) for x in ps]
    total, n, out, at = sum(ps), len(ps), [], F(0)
    for i, x in enumerate(ps):
        out.append(at / total * n - i)
        at += x
    return tuple(out)


_LOW, _MID, _HIGH = (-0.026, -0.028), (-0.031, -0.018), (-0.032, -0.027)  # (Naveda et al.: 3rd and 4th, beats)

PRESETS: tuple[Preset, ...] = (
    Preset("samba", "Samba", F(1, 4), (F(0), F(0), *(sum(F(str(b[k])) for b in (_LOW, _MID, _HIGH)) * 4 / 3
                                                      for k in (0, 1))),
           "3rd and 4th sixteenth of each beat early (about 12% and 10% of a sixteenth)",
           "Naveda, Gouyon, Guedes & Leman 2011: 106 samba recordings, mean 103 BPM (the mean of the three bands)"),
    # samba per frequency band (each one track's groove; the bands are roughly instruments): beats x 4
    Preset("samba_low", "Samba: low band (surdo)", F(1, 4), (F(0), F(0), *_beats(*_LOW)),
           "a low instrument's own groove (surdo): 3rd and 4th sixteenth early, about equally",
           "Naveda, Gouyon, Guedes & Leman 2011: low band, -0.026 / -0.028 beats"),
    Preset("samba_mid", "Samba: mid band (pandeiro, cavaquinho)", F(1, 4), (F(0), F(0), *_beats(*_MID)),
           "a middle instrument's own groove: 3rd sixteenth early, the 4th less",
           "Naveda, Gouyon, Guedes & Leman 2011: mid band, -0.031 / -0.018 beats"),
    Preset("samba_high", "Samba: high band (shaker, tamborim)", F(1, 4), (F(0), F(0), *_beats(*_HIGH)),
           "a high instrument's own groove (shaker, tamborim): 3rd and 4th sixteenth early",
           "Naveda, Gouyon, Guedes & Leman 2011: high band, -0.032 / -0.027 beats"),
    Preset("jazz_swing_medium", "Jazz swing (medium tempo)", F(1, 2), (F(0), _ratio(2)),
           "swing ratio 2:1, off-beat eighth a third of an eighth late; for about 120-150 BPM",
           "Datseris et al. 2019: ratios 1.9-2.1 at 130-140 BPM; Friberg & Sundström 2002"),
    Preset("jazz_swing_fast", "Jazz swing (fast tempo)", F(1, 2), (F(0), _ratio(1.65)),
           "swing ratio about 1.65:1, the swing flattens as the tempo rises; for about 160-200 BPM",
           "Datseris et al. 2019: ratios 1.6-1.7 at 160-190 BPM; Friberg & Sundström 2002"),
    Preset("breakbeat_swing", "Breakbeat sixteenth swing", F(1, 4), (F(0), _ratio(1.2)),
           "even sixteenths slightly late (ratio 1.2:1): the subtle swing of funk and soul drum breaks",
           "Frane 2017: 30 classic hip-hop drum breaks, median ratio 1.2:1"),
    Preset("breakbeat_swing_late2", "Breakbeat sixteenth swing with delayed 2", F(1, 4),
           tuple(_ratio(1.2) if i % 2 else (F("0.2521") - F(1, 4)) * 16 if i == 4 else F(0) for i in range(16)),
           "the breakbeat swing over a bar, beat 2 (the backbeat snare) slightly late: beat 1 lasts 25.21% of the bar",
           "Frane 2017: median ratio 1.2:1; backbeat delay at beat 2, not at beat 4"),
    # son / salsa: one groove per instrument (one track's groove), over the two-bar 2:3 son clave cycle (the two-side
    # first), against a straight bell; Poole's ms at 200 BPM (a sixteenth 75 ms)
    Preset("son_salsa_bass", "Son/salsa bass (2:3 clave, HCD band)", F(1, 4),
           _ms({5: -6, 13: -19, 21: -16, 23: 5, 29: -9}),
           "a bass track's own groove: two bars of 2:3 son clave, the tumbao against a straight bell; "
           "the ponche (beat 4 of the two-side) early",
           "Poole 2021: HCD band, montuno, bass vs bell (Tables 7, 8), at 200 BPM"),
    Preset("son_salsa_piano", "Son/salsa piano (2:3 clave, HCD band)", F(1, 4),
           _ms({1: -35, 5: -20, 9: -22, 13: -10, 15: 15, 21: -6, 23: 23, 29: -22, 31: 4}),
           "a piano track's own groove: two bars of 2:3 son clave, the montuno against a straight bell; "
           "on-beats early, off-beats late",
           "Poole 2021: HCD band, montuno, piano vs bell (Tables 7, 8), at 200 BPM"),
    Preset("viennese_waltz", "Viennese waltz", F(1), _proportions(1, 1.4, 1.3),
           "short-long-medium beats (1 : 1.4 : 1.3): the second beat comes early",
           "Yang 2022: 34 recordings of The Blue Danube, Viennese orchestras"),
    Preset("jembe_manjanin", "Jembe: Manjanin (Mali)", F(1, 3), _proportions(27, 33, 40),
           "beat of three uneven pulses, short-medium-long (27 : 33 : 40); on triplet steps (8T)",
           "Polak 2010: jembe ensembles in Bamako, about 190 BPM"),
    Preset("jembe_woloso", "Jembe: Woloso (Mali)", F(1, 2), _proportions(58, 42),
           "long-short pairs (58 : 42) on a binary grid",
           "Polak 2010: second jembe part, range 53:47 to 58:42"),
)

BY_NAME = {p.name: p for p in PRESETS}  # (the shipped ones; by_name() has the user's too)


# ---------------------------------------------------------------------- the user's presets

def user_path():
    from ..config import config_dir

    return config_dir() / "groove_presets.json"


_cache: dict = {}


def user_presets() -> list[Preset]:
    """The user's saved grooves (a broken entry is left out); read again when the file changed (the page asks
    often)."""
    path = user_path()
    try:
        stamp = (str(path), path.stat().st_mtime_ns)
    except OSError:
        stamp = (str(path), None)
    if _cache.get("stamp") != stamp:
        _cache.update(stamp=stamp, presets=_read_user(path))
    return list(_cache["presets"])


def _read_user(path) -> list[Preset]:
    import json
    import logging

    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []
    except (OSError, ValueError) as e:
        logging.getLogger("ostinato.grooves").warning("groove_presets.json: %s", e)
        return []
    out = []
    for x in data.get("presets", []) if isinstance(data, dict) else []:
        try:
            res = x.get("res", 64 if all(isinstance(v, int) for v in x["values"]) else None)  # (before: 1/64)
            p = Preset(str(x["name"]), str(x["label"]), Fraction(x["step"]),
                       tuple(Fraction(int(v), res) if res else Fraction(v) for v in x["values"]),
                       str(x.get("description") or ""), str(x.get("source") or "saved by you"), user=True)
            p.groove  # (checked: lengths, range)
            if p.name not in BY_NAME:
                out.append(p)
        except (KeyError, TypeError, ValueError, ZeroDivisionError) as e:
            logging.getLogger("ostinato.grooves").warning("groove_presets.json: %r left out: %s", x, e)
    return out


def all_presets() -> list[Preset]:
    return [*PRESETS, *user_presets()]


def by_name() -> dict[str, Preset]:
    return {p.name: p for p in all_presets()}


def _write_user(presets: list[Preset]) -> None:
    import json

    path = user_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    data = {"presets": [{"name": p.name, "label": p.label, "step": str(p.step), "values": [str(v) for v in p.values],
                         "description": p.description, "source": p.source} for p in presets]}
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
    tmp.replace(path)


def save_user(label: str, groove: Groove, description: str = "") -> Preset:
    """The groove as a preset of the user's, named `label` (one of the same name is replaced), exactly. ValueError
    for a name a shipped preset has."""
    import re

    label = " ".join(str(label).split())
    if not label:
        raise ValueError("a preset needs a name")
    name = "user_" + (re.sub(r"[^a-z0-9]+", "_", label.lower()).strip("_") or "groove")
    if name in BY_NAME or any(p.label.lower() == label.lower() for p in PRESETS):
        raise ValueError(f"{label!r} is the name of a shipped preset")
    values = tuple(groove.values)
    p = Preset(name, label, groove.step, values, description or ("swing: " if is_swing(groove) else "")
               + " ".join(f"{float(v) * 100:+.1f}%" for v in values), "saved by you", user=True)
    p.groove  # (checked)
    _write_user([*(x for x in user_presets() if x.name != name), p])
    return p


def delete_user(name: str) -> Preset:
    """Delete a preset of the user's. ValueError for a shipped one or none."""
    if name in BY_NAME:
        raise ValueError("the shipped presets cannot be deleted")
    ps = user_presets()
    p = next((x for x in ps if x.name == name), None)
    if p is None:
        raise ValueError(f"no preset {name!r} of yours")
    _write_user([x for x in ps if x.name != name])
    return p


def is_swing(groove: Groove | None) -> bool:
    """A pure swing: an even number of steps, the odd ones (1st, 3rd ...) straight, the even ones all equally late
    (0: straight, a swing too)."""
    if groove is None:
        return True
    v = groove.values
    return len(v) % 2 == 0 and all(x == 0 for x in v[0::2]) and len(set(v[1::2])) == 1 and v[1] >= 0


def fit(preset: Preset, step: Fraction) -> Groove | None:
    """The preset on steps of `step` beats: one cycle of it, or None when it does not go there (another kind of grid,
    a coarser one, or a step that would need more than the range)."""
    step = Fraction(step)
    k = preset.step / step
    if k.denominator != 1 or k.numerator & (k.numerator - 1):  # (finer by 2, 4, 8...: never binary onto ternary)
        return None
    g = preset.groove
    n = len(g.values) * int(k)
    values = [g.lag(i * step) / step for i in range(n)]
    if any(not GROOVE_MIN <= v < GROOVE_MAX for v in values) or not any(values):
        return None
    return Groove(values, step, preset.name)


def compatible(preset: Preset, grids: dict[str, Fraction]) -> list[tuple[str, int]]:
    """The step lengths (the device's names -> beats) the preset goes onto, each with the number of steps of one
    cycle: a pattern's length must be a multiple of it. Coarsest first."""
    out = []
    for name, beats in sorted(grids.items(), key=lambda x: -x[1]):
        g = fit(preset, beats)
        if g is not None:
            out.append((name, len(g.values)))
    return out


def compat_text(preset: Preset, grids: dict[str, Fraction]) -> str:
    """ "1/4, length N×3; 1/8, length N×6" """
    return "; ".join(f"{name}, length N×{n}" for name, n in compatible(preset, grids)) or "no step length here"


def matching(groove: Groove | None) -> Preset | None:
    """The preset this groove is (on its grid), if any."""
    if groove is None:
        return None
    for p in all_presets():
        g = fit(p, groove.step)
        if g is not None and list(g.values) == list(groove.values):
            return p
    return None
