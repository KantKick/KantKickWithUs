"""Where `zaku fix` is allowed to write, and how that is decided rather than hoped for.

This tool does two things to a game: it unpacks a SteamStub, and it deploys an
emulator. Both write into a directory the operator named. **Nothing else should
ever be written**, because the same operator has a Steam install a few hundred
megabytes away from the game folder, and the difference between "this tool edits
one directory" and "this tool edits one directory *and sometimes somewhere else*"
is not visible from the outside until something has already been overwritten.

So the boundary is a function, not a convention, and it is applied at the
primitives rather than at the call sites -- a check every caller has to remember
is a check that is forgotten exactly once.

**Containment is decided by resolved paths, never by string prefixes.**
`C:\\Games\\Evil2`.startswith(`C:\\Games\\Evil`) is true, and a boundary written
that way would let a write into one game's directory land in a sibling whose name
begins the same way. `Path.resolve()` also collapses junctions, so a game folder
that is a link somewhere else is judged on where it really points.

**What this does not cover.** The registry is not a path. A loader that sets
`HKCU\\Software\\Valve\\Steam\\...` writes outside every directory boundary in the
world, and the guard here would not see it; those writes are enumerated and
journalled separately rather than pretending a path check covers them.

**Refusals name the file, the root, and where the path really pointed.** A
boundary that says "not allowed" without saying which file or why is a boundary
the operator learns to work around.
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path


class Outside(Exception):
    """A write was asked for somewhere other than the game directory.

    Raised rather than returned, so it cannot be silently dropped by a caller
    that forgot to look. The two modules that write catch it at their own edge
    and turn it into a refusal with the message intact.
    """


def _resolve(path: Path | str) -> Path:
    """`path` resolved as far as the filesystem allows, never raising.

    `resolve()` is what makes junctions and `..` visible. It can still fail on a
    path we are not allowed to look at, and a boundary that raises while deciding
    whether a write is allowed has decided nothing, so that falls back to a
    normalised absolute path -- which is weaker, and is why the message says which
    of the two it used.
    """
    p = Path(path)
    try:
        return p.resolve()
    except (OSError, RuntimeError):
        return Path(os.path.normcase(os.path.normpath(os.path.abspath(p))))


def _under(root: Path | str, candidate: Path | str) -> Path:
    """`candidate` read the way this tool writes paths.

    A relative name is taken to be **relative to the game root**, because that is
    what every path in a journal and in a `created` list means. An absolute path
    is taken as it stands, and `/` keeps an absolute right operand, so a caller
    holding a real absolute path is not quietly re-rooted.

    This is not a convenience. Resolving a bare journal entry against the
    *process's* working directory is how `zaku fix "C:\\games\\Title" --restore`
    asks whether `C:\\zaku\\steam_api64.dll` is inside the game -- true refusal,
    wrong input, and a restore that does nothing while reporting five problems.
    The boundary went live and caught that within one run, which is the argument
    for having it.
    """
    p = Path(candidate)
    return p if p.is_absolute() else Path(root) / p


def inside(root: Path | str, candidate: Path | str) -> bool:
    """Does `candidate` name something under `root`?

    True for `root` itself. False for anything that resolves elsewhere, including
    a sibling directory whose name merely starts with `root`'s.
    """
    base = _resolve(root)
    target = _resolve(_under(root, candidate))
    return target == base or base in target.parents


def why_outside(root: Path | str, candidate: Path | str) -> str:
    """The sentence explaining a refusal, or `""` when there is nothing to refuse.

    `""` rather than `None` because every caller has to decide what to do with the
    allowed case anyway, and an empty string is falsy in the same places.
    """
    if inside(root, candidate):
        return ""
    base = _resolve(root)
    target = _resolve(_under(root, candidate))
    return (f"{candidate} is not inside {root}, and resolves to {target}. "
            f"This tool writes only inside the game directory it was given, "
            f"so it will not write there.")


def require(root: Path | str, candidate: Path | str, *, what: str = "") -> Path:
    """`candidate`, checked against `root`. Raises `Outside` if it is elsewhere.

    `what` names the operation for the message -- "restore", "the emulator's
    backup" -- because the file alone does not say whether the refusal is about
    something we created or something the game shipped.
    """
    path = _under(root, candidate)
    if not inside(root, path):
        prefix = f"refusing to write {what}: " if what else ""
        raise Outside(prefix + why_outside(root, candidate))
    return path


def relative(root: Path | str, candidate: Path | str) -> str:
    """`candidate` under `root`, with forward slashes, for the journal.

    **This refuses where it used to fall back.** It returned `path.name` for a
    path it could not place, which is the worst possible failure for the thing
    that decides what an undo deletes: an entry that names no directory restores
    against the game root, and for a DLL in a subdirectory that is a file that was
    never there. A silent fallback to a shorter name is how a journal turns a
    restore into damage.
    """
    path = require(root, candidate)
    return path.relative_to(Path(root)).as_posix()


def copy(src: Path | str, root: Path | str, target: Path | str) -> Path:
    """`shutil.copy2` of `src` to `target`, with `target` checked against `root`.

    `src` is deliberately not checked: it is the vendored engine, which lives
    wherever it lives, and reading it is the whole point. Only the destination is
    ours to promise.
    """
    destination = require(root, target, what="a file copy")
    shutil.copy2(src, destination)
    return destination


def makedirs(root: Path | str, path: Path | str) -> Path:
    """Create `path` and its parents, with `path` checked against `root`."""
    made = require(root, path, what="a directory")
    made.mkdir(parents=True, exist_ok=True)
    return made


def write_text(root: Path | str, path: Path | str, text: str,
               encoding: str = "utf-8") -> Path:
    """Write `text` to `path`, with `path` checked against `root`."""
    written = require(root, path, what="a generated file")
    written.parent.mkdir(parents=True, exist_ok=True)
    written.write_text(text, encoding=encoding)
    return written


def write_bytes(root: Path | str, path: Path | str, data: bytes) -> Path:
    """Write `data` to `path`, with `path` checked against `root`.

    Exists because the one caller is the component installer, which writes a lua
    into a Steam install the operator named -- and a write into somebody's Steam
    directory is precisely the thing this module exists to make a decision about
    rather than a decision made by a hardcoded path.
    """
    written = require(root, path, what="a written file")
    written.parent.mkdir(parents=True, exist_ok=True)
    written.write_bytes(data)
    return written


def remove(root: Path | str, path: Path | str) -> bool:
    """Delete `path` -- file or tree -- with `path` checked against `root`.

    Returns whether anything was there. A path that is not there is not an error,
    because a restore run twice has to be a no-op rather than a complaint.
    """
    target = require(root, path, what="a deletion")
    if target.is_dir():
        shutil.rmtree(target)
        return True
    if not target.exists():
        return False
    target.unlink()
    return True


def move(src: Path | str, root: Path | str, target: Path | str) -> Path:
    """Rename `src` to `target`, with **both** checked against `root`.

    Both ends, not just the destination: a move is the one write here that has a
    source that can be a path this tool did not create. `src` is usually a file
    another tool left behind under a name of its own choosing -- adopting
    `steam_api.dll.zakuro.orig` into `steam_api.dll.zaku.bak` is the reason this
    exists -- and checking only the destination would allow that file to be
    pulled in from anywhere on the disk.

    `os.replace` rather than `shutil.move`, which will happily move a whole
    *directory* across volumes and would then leave a copy behind rather than a
    rename. Refuses a directory source for the same reason.
    """
    source = require(root, src, what="a move source")
    destination = require(root, target, what="a move destination")
    if source.is_dir():
        raise Outside(f"{source} is a directory; safepath.move renames files only")
    os.replace(source, destination)
    return destination


def tree(src: Path | str, root: Path | str, target: Path | str) -> Path:
    """`shutil.copytree` of `src` into `target`, with `target` checked.

    Same shape as `copy`, and same reasoning: `src` is the vendored engine's
    directory and reading it is the point; `target` is the side that can escape,
    and a template directory that is a junction out of the engine would otherwise
    be copied *through* into the game.
    """
    destination = require(root, target, what="a directory copy")
    shutil.copytree(src, destination, dirs_exist_ok=True)
    return destination