"""Projects: where they are kept, which one is in use, and those kept as before tracks had sequences of their own.

    <projects folder>/<name>/project.json   the project (ostinato.project.Project: its tracks, their sequences, the
                                             scenes...), with its name
    <config>/current_project.json           {"project": "<name>"}: the project in use

The projects folder is the user's: the setting projects_folder (ostinato.settings), by default Documents/Ostinato. Until
it exists, the projects are kept in <config>/projects, and the page offers to create it (adopt_folder moves them
there). A project is deleted by deleting its folder.

A song (scenes in some order, each repeated so many times) is planned: `song` is kept as a list and not used yet.

The first time, the sequences saved before there were projects (<config>/states/) become the project "Demo"; with none,
the first project is "Project 1" (what Ostinato held then, if anything).

Before tracks had sequences of their own, a project was a folder of sequences (sequences/<name>.json, each with all the
tracks' patterns, sounds and mix; project.json: their order and the current one), and Ostinato kept a working copy of
the current one (<config>/project.json). Such a project becomes one of now when it is first read (convert): each
sequence a scene, each pattern a sequence of its track; the tracks' sounds, mix, the tempo, keys and grooves are the
current sequence's (what differs is noted: converted.txt). Its sequences/ folder is kept, as sequences.old/.
"""
from __future__ import annotations

import json
import logging
import re
import shutil
import time
from pathlib import Path

from .config import config_dir

log = logging.getLogger("ostinato.projects")

FORMAT = 1
DEMO, FIRST = "Demo", "Project 1"
NAME_RE = r"[\w .,+()\-]{1,80}"


class ProjectError(ValueError):
    pass


def folder() -> Path:
    """Where the projects are meant to be: the setting, or Documents/Ostinato."""
    from . import settings as S
    from .config import documents_dir

    custom = S.get("projects_folder")
    return Path(custom).expanduser() if custom else documents_dir() / "Ostinato"


def legacy_dir() -> Path:
    return config_dir() / "projects"


def projects_dir() -> Path:
    """Where the projects are: the projects folder once it exists, else the setup folder's."""
    f = folder()
    return f if f.is_dir() else legacy_dir()


def folder_offer() -> str | None:
    """The projects folder to create (None: it exists)."""
    f = folder()
    return None if f.is_dir() else str(f)


def adopt_folder() -> tuple[Path, list[str]]:
    """Create the projects folder and move the projects kept in the setup folder there. -> (it, the moved ones)."""
    f = folder()
    cur = _read_current()
    if cur is not None:  # (the project in use stays: its pointer may still be the one kept in the old place)
        _write_json(_pointer(), {"project": cur})
    f.mkdir(parents=True, exist_ok=True)
    moved = []
    old = legacy_dir()
    for p in sorted(old.iterdir()) if old.is_dir() else []:
        if not _is_project(p):
            continue
        if (f / p.name).exists():
            raise ProjectError(f"{f / p.name} exists already: move or rename one of them first")
        shutil.move(str(p), str(f / p.name))
        moved.append(p.name)
    for leftover in ("current.json",):
        try:
            (old / leftover).unlink()
        except OSError:
            pass
    try:
        old.rmdir()
    except OSError:
        pass
    return f, moved


def _pointer() -> Path:
    return config_dir() / "current_project.json"


def check_name(name: str, what: str = "project") -> str:
    name = (name or "").strip()
    if not name:
        raise ProjectError(f"give the {what} a name")
    if not re.fullmatch(NAME_RE, name) or name.startswith("."):
        raise ProjectError(f"not a usable {what} name: {name!r} (letters, digits, spaces, . , - _ + ( ))")
    return name


def project_dir(name: str) -> Path:
    return projects_dir() / check_name(name)


def _write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
    tmp.replace(path)


def _file(name: str) -> Path:
    return project_dir(name) / "project.json"


def _is_project(p: Path) -> bool:
    return p.is_dir() and (p / "project.json").exists()


def _working_copy() -> Path:
    """Ostinato's copy of the current sequence, as kept before tracks had sequences of their own."""
    return config_dir() / "project.json"


_FRESH: set[str] = set()  # projects made from nothing just now (the first start)


# ---------------------------------------------------------------- the projects
def ensure() -> None:
    """At least one project, and a current one (the first time: the sequences saved before become "Demo")."""
    root = projects_dir()
    old = legacy_dir()
    if (root != old and old.is_dir() and any(_is_project(p) for p in old.iterdir())
            and not any(_is_project(p) for p in root.iterdir())):
        adopt_folder()  # (the projects folder was made by hand, still empty: the projects go there)
    if not root.exists() or not any(_is_project(p) for p in root.iterdir()):
        _first()
    cur = _read_current()
    if cur is None or not _is_project(root / cur):
        _write_json(_pointer(), {"project": list_projects()[0]})


def _first() -> None:
    from .project import Project

    old = config_dir() / "states"
    files = sorted(old.glob("*.json")) if old.exists() else []
    if not files:
        wc = _read_working_copy()
        if wc is not None:
            p = Project.from_sequence_dict(wc, "Sequence 1")
        else:
            p = Project.from_virtual_device()
            if p is None:
                p = Project.default()
                _FRESH.add(FIRST)
        create(FIRST, p)
        _retire_working_copy()
        _write_json(_pointer(), {"project": FIRST})
        return
    dest = project_dir(DEMO) / "sequences"  # (as projects were then: converted when it is read)
    dest.mkdir(parents=True, exist_ok=True)
    dated = []
    for f in files:
        try:
            saved = json.loads(f.read_text(encoding="utf-8")).get("saved_at") or ""
        except (OSError, ValueError, AttributeError):
            saved = ""
        f.replace(dest / f.name)
        dated.append((saved, f.stem))
    _write_json(_file(DEMO), {"ostinato_project": 1, "name": DEMO, "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                              "order": [n for _, n in sorted(dated)], "current": None, "song": []})
    _write_json(_pointer(), {"project": DEMO})
    try:
        old.rmdir()  # (only if nothing else is left there)
    except OSError:
        pass
    log.info("the %d saved sequences of %s are now the project %r", len(files), old, DEMO)


def _read_current() -> str | None:
    for path in (_pointer(), legacy_dir() / "current.json"):  # (where it was kept at first)
        try:
            name = json.loads(path.read_text(encoding="utf-8")).get("project")
            return check_name(name) if isinstance(name, str) else None
        except (OSError, ValueError, AttributeError):
            continue
    return None


def current() -> str:
    """The project in use."""
    ensure()
    return _read_current()


def last() -> str | None:
    """The project used last (the pointer's), if it is still there; nothing is created for it."""
    name = _read_current()
    return name if name is not None and _is_project(projects_dir() / name) else None


def set_current(name: str) -> None:
    name = check_name(name)
    if not _is_project(projects_dir() / name):
        raise ProjectError(f"no project {name!r}")
    _write_json(_pointer(), {"project": name})


def list_projects() -> list[str]:
    root = projects_dir()
    return sorted((p.name for p in root.iterdir() if _is_project(p)), key=str.lower) if root.exists() else []


def create(name: str, project=None) -> str:
    """A new project (empty: one melodic track, one scene; or the one given). -> its name."""
    from .project import Project

    name = check_name(name)
    if any(n.lower() == name.lower() for n in list_projects()):
        raise ProjectError(f"a project {name!r} exists")
    p = project if project is not None else Project.default()
    p.created_at = p.created_at or time.strftime("%Y-%m-%d %H:%M:%S")
    project_dir(name).mkdir(parents=True, exist_ok=True)
    write(name, p)
    p.name = name
    return name


def unique_project_name(base: str = "Project") -> str:
    names = {n.lower() for n in list_projects()}
    i = 1
    while f"{base} {i}".lower() in names:
        i += 1
    return f"{base} {i}"


def write(name: str, project) -> None:
    _write_json(_file(name), {**project.to_dict(), "name": name})


def load(name: str | None = None):
    """A project (None: the one in use); one kept as before tracks had sequences of their own is converted first."""
    from .project import Project

    name = check_name(name) if name else current()
    try:
        d = json.loads(_file(name).read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ProjectError(f"no project {name!r}") from None
    except (OSError, ValueError) as e:
        raise ProjectError(f"{_file(name)}: {e}") from e
    if not isinstance(d, dict):
        raise ProjectError(f"{_file(name)} is not a project")
    if "tracks" in d:
        try:
            p = Project.from_dict(d)
        except (KeyError, TypeError, ValueError) as e:
            raise ProjectError(f"{_file(name)}: the project cannot be read ({e})") from e
    else:
        p = convert(name, d)
    p.name = name
    if name in _FRESH:
        _FRESH.discard(name)
        p.fresh = True
    return p


# ---------------------------------------------------------------- projects of before
def _read_working_copy() -> dict | None:
    try:
        d = json.loads(_working_copy().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return d if isinstance(d, dict) and "tracks" in d and "scenes" not in d else None


def _retire_working_copy() -> None:
    try:
        _working_copy().replace(_working_copy().with_name("project.json.old"))
    except OSError:
        pass


def convert(name: str, meta: dict):
    """A project kept as before tracks had sequences of their own (a folder of sequences) -> one of now, written
    in its place: each sequence a scene, in their order; the tracks, their sounds and mix, the tempo, keys and
    grooves the current sequence's (in the project in use: what Ostinato held, its working copy); what differs in
    the other sequences is noted (converted.txt, and the project's `converted`)."""
    from . import states as S
    from .project import Project

    folder_ = project_dir(name)
    seqs = folder_ / "sequences"
    have = {p.stem: p for p in seqs.glob("*.json")} if seqs.is_dir() else {}
    order = [str(n) for n in meta.get("order") or [] if str(n) in have]
    order += sorted(set(have) - set(order), key=str.lower)
    cur = meta.get("current") if meta.get("current") in have else None
    read: dict[str, tuple] = {}  # name -> (one-scene project, keys)
    notes: list[str] = []
    for n in order:
        try:
            s = S.read(str(have[n]))
        except S.StateError as e:
            notes.append(f"{n!r} left out: {e}")
            continue
        read[n] = (s.project, s.keys)
    wc = _read_working_copy() if name == _read_current() else None
    if wc is not None:  # (Ostinato's sequence then: the current one as it was last, edits not kept yet included)
        cur = cur or "Sequence 1"
        try:
            read[cur] = (Project.from_sequence_dict(wc, cur), None)  # (its keys: Ostinato's then, keys.json)
            if cur not in order:
                order.append(cur)
        except (KeyError, TypeError, ValueError) as e:
            notes.append(f"what Ostinato held then is left out: {e}")
    if cur not in read:
        cur = next((n for n in order if n in read), None)
    if cur is None:
        p = Project.default()
    else:
        p, keys = read[cur]
        p.keys = keys
        places = {(t.track, "drums" if t.kind == "drums" else "melodic"): t.id for t in p.tracks}
        for n in order:
            if n == cur or n not in read:
                continue
            q, keys = read[n]
            p.take_scene(q, n, notes, places)
            for what, a, b in (("tempo", p.tempo, q.tempo), ("grooves", p.grooves, q.grooves),
                               ("keys", p.keys, keys)):
                if a is not None and b is not None and a != b:
                    notes.append(f"{n!r}: its {what} left for the project's (the current sequence's, {cur!r})")
        rank = {n: i for i, n in enumerate(order)}
        p.scenes.sort(key=lambda sc: rank.get(sc.name, len(rank)))
        p.scene = cur
    p.created_at = str(meta.get("created_at") or "")
    p.song = list(meta.get("song") or [])
    p.converted = notes
    write(name, p)
    if notes:
        try:
            (folder_ / "converted.txt").write_text(
                "Made from a project of sequences (before tracks had sequences of their own):\n"
                + "".join(f"- {x}\n" for x in notes), encoding="utf-8")
        except OSError:
            pass
    if seqs.is_dir():
        try:
            seqs.rename(folder_ / "sequences.old")
        except OSError as e:
            log.warning("%s: %s", seqs, e)
    if wc is not None:
        _retire_working_copy()
    log.info("the project %r: its %d sequences are scenes now%s", name, len(read),
             "".join(f"\n  {x}" for x in notes))
    return p
