"""Projects: a project holds sequences; one of them is Ostinato's current sequence (the one the Tracks tab edits).

    <projects folder>/<name>/project.json   ostinato_project (this format), name, created_at, order (the sequences'
                                             order), current (the current sequence), song
    <projects folder>/<name>/sequences/     one saved sequence per file (ostinato.states: its format)
    <config>/current_project.json           {"project": "<name>"}: the project in use

The projects folder is the user's: the setting projects_folder (ostinato.settings), by default Documents/Ostinato. Until
it exists, the projects are kept in <config>/projects, and the page offers to create it (adopt_folder moves them
there). A project is deleted by deleting its folder.

A song (sequences in some order, each repeated so many times) is planned: `song` is kept as a list and not used yet.

The first time, the sequences saved before there were projects (<config>/states/) become the project "Demo"; with none,
the first project is "Project 1". (ostinato.project.Project, despite its name, is Ostinato's working copy of the
current sequence: <config>/project.json.)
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


def sequences_dir(name: str | None = None) -> Path:
    return project_dir(name or current()) / "sequences"


def _write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
    tmp.replace(path)


def _meta_path(name: str) -> Path:
    return project_dir(name) / "project.json"


def read_meta(name: str) -> dict:
    try:
        d = json.loads(_meta_path(name).read_text(encoding="utf-8"))
        if not isinstance(d, dict):
            raise ValueError("not an object")
    except FileNotFoundError:
        d = {}
    except (OSError, ValueError) as e:
        log.warning("%s: %s", _meta_path(name), e)
        d = {}
    return {"ostinato_project": FORMAT, "name": name, "created_at": d.get("created_at") or "",
            "order": [str(x) for x in d.get("order") or []], "current": d.get("current"),
            "song": d.get("song") or []}


def write_meta(name: str, meta: dict) -> None:
    _write_json(_meta_path(name), {**meta, "ostinato_project": FORMAT, "name": name})


def _is_project(p: Path) -> bool:
    return p.is_dir() and (p / "project.json").exists()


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
    old = config_dir() / "states"
    files = sorted(old.glob("*.json")) if old.exists() else []
    if not files:
        create(FIRST)
        return
    create(DEMO)
    dest = sequences_dir(DEMO)
    dated = []
    for f in files:
        try:
            saved = json.loads(f.read_text(encoding="utf-8")).get("saved_at") or ""
        except (OSError, ValueError, AttributeError):
            saved = ""
        f.replace(dest / f.name)
        dated.append((saved, f.stem))
    meta = read_meta(DEMO)
    meta["order"] = [n for _, n in sorted(dated)]
    write_meta(DEMO, meta)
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


def set_current(name: str) -> None:
    name = check_name(name)
    if not _is_project(projects_dir() / name):
        raise ProjectError(f"no project {name!r}")
    _write_json(_pointer(), {"project": name})


def list_projects() -> list[str]:
    root = projects_dir()
    return sorted((p.name for p in root.iterdir() if _is_project(p)), key=str.lower) if root.exists() else []


def create(name: str) -> str:
    """A new, empty project (no sequences yet). -> its name."""
    name = check_name(name)
    if any(n.lower() == name.lower() for n in list_projects()):
        raise ProjectError(f"a project {name!r} exists")
    (project_dir(name) / "sequences").mkdir(parents=True, exist_ok=True)
    write_meta(name, {"created_at": time.strftime("%Y-%m-%d %H:%M:%S"), "order": [], "current": None, "song": []})
    return name


def unique_project_name(base: str = "Project") -> str:
    names = {n.lower() for n in list_projects()}
    i = 1
    while f"{base} {i}".lower() in names:
        i += 1
    return f"{base} {i}"


# ---------------------------------------------------------------- its sequences
def sequences(name: str | None = None) -> list[str]:
    """The project's sequences, in its order (files not in it after, by name)."""
    name = name or current()
    d = sequences_dir(name)
    have = {p.stem for p in d.glob("*.json")} if d.exists() else set()
    order = [n for n in read_meta(name)["order"] if n in have]
    return order + sorted(have - set(order), key=str.lower)


def current_sequence(name: str | None = None) -> str | None:
    """The project's current sequence (the one Ostinato holds while the project is in use); None: none yet."""
    name = name or current()
    cur = read_meta(name)["current"]
    return cur if cur and (sequences_dir(name) / f"{cur}.json").exists() else None


def set_current_sequence(seq: str, name: str | None = None) -> None:
    name = name or current()
    meta = read_meta(name)
    meta["current"] = seq
    if seq not in meta["order"]:
        meta["order"].append(seq)
    write_meta(name, meta)


def rename_in_order(old: str, new: str, name: str | None = None) -> None:
    name = name or current()
    meta = read_meta(name)
    meta["order"] = [new if n == old else n for n in meta["order"]]
    if meta["current"] == old:
        meta["current"] = new
    write_meta(name, meta)


def move_sequence(seq: str, to: int, name: str | None = None) -> list[str]:
    """Sequence `seq` to place `to` (1-based: the controllers' sequence buttons); the ones between move one place.
    -> the new order."""
    name = name or current()
    order = sequences(name)
    if seq not in order:
        raise ProjectError(f"no sequence {seq!r} in the project")
    if not 1 <= to <= len(order):
        raise ProjectError(f"no place {to} (the project has {len(order)} sequences)")
    order.remove(seq)
    order.insert(to - 1, seq)
    meta = read_meta(name)
    meta["order"] = order
    write_meta(name, meta)
    return order


def forget_sequence(seq: str, name: str | None = None) -> None:
    name = name or current()
    meta = read_meta(name)
    meta["order"] = [n for n in meta["order"] if n != seq]
    if meta["current"] == seq:
        meta["current"] = None
    write_meta(name, meta)


def unique_sequence_name(base: str = "Sequence", name: str | None = None) -> str:
    have = {n.lower() for n in sequences(name)}
    if base.lower() not in have and base != "Sequence":
        return base
    i = 1
    while f"{base} {i}".lower() in have:
        i += 1
    return f"{base} {i}"
