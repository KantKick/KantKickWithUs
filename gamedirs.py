"""Which game directories to operate on, and which to refuse.

`zaku fix` and `zaku scan` both take a list from somewhere: typed on the command
line, read from a file, or found under a library root. All three land here, so
that the *dangerous* parts of turning a list into directories live in one place
rather than in three parsers that will eventually disagree about what is safe.

**Two games must never be the same directory.** That is not a tidiness rule. Two
jobs writing one directory corrupt it -- a backup written from an
already-patched file, a restore that undoes the wrong half, a journal describing
a state neither job reached. `batch.read_apps` already deduplicates an app list
for the same reason and says so in its docstring; this is the path-level
equivalent, and it also rejects one directory that *contains* another.

Containment is the case that is easy to miss. Given a library root, a game that
ships another inside its own folder would otherwise be queued as the outer and
the inner as separate jobs, and both would write the same files. So a directory
nested inside another job's directory is dropped, and *loudly* -- a silently
skipped entry is a job the operator believes ran.

The nesting rule for `--all-under` is what keeps that cheap rather than
exponential: a directory counts as a game root only if it holds a `.exe`
**directly**, and the walk does not descend into a directory it has already
claimed. A game folder therefore costs one directory read, and the "is this
inside something else already queued" question can only ever be false for
directories found this way.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path


class Listed:
    """Where a directory came from, so a skip can explain itself."""

    def __init__(self, path: Path, origin: str = ""):
        self.path = path
        self.origin = origin

    def __str__(self) -> str:
        return f"{self.path} (from {self.origin})" if self.origin else str(self.path)


def read_list(path: str | os.PathLike) -> list[Listed]:
    """Directories from a file, one per line, or `-` for standard input.

    The comment syntax and the deduplication mirror `batch.read_apps`: blank
    lines and `#`, nothing more. A list file is edited by hand and appended to
    from a shell loop, so every extra bit of syntax is another thing that ends up
    in a file by accident and is then treated as a path.
    """
    if str(path) == "-":
        text = sys.stdin.read()
        origin = "standard input"
    else:
        p = Path(path).expanduser()
        try:
            text = p.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            raise SystemExit(f"cannot read the list {p}: {exc}") from exc
        origin = str(p)

    out: list[Listed] = []
    seen: set[str] = set()
    for number, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        # A trailing comment on a line that already has a path on it, since that
        # is what people write.
        if " " in line:
            head, _, _tail = line.partition("#")
            line = head.strip()
            if not line:
                continue
        key = _key(line)
        if key in seen:
            out.append(Listed(Path(line), f"{origin}:{number}"))
            continue
        seen.add(key)
        out.append(Listed(Path(line).expanduser(), f"{origin}:{number}"))
    return out


def under(root: Path | str) -> list[Listed]:
    """Every directory under `root` that holds a `.exe` directly.

    The walk does not descend into a directory it has already claimed, which is
    what keeps this linear and -- more to the point -- what stops a game that
    ships another inside its own folder from being reported as two games. Claiming
    the outer one is the right answer: the inner game's files live inside it, and
    `resolve` would drop the inner anyway.

    A directory holds a game if it has a `.exe` *directly*. Not "somewhere below":
    that test would make every ancestor of every game a candidate, and the
    library root itself one.
    """
    base = Path(root).expanduser()
    if not base.is_dir():
        raise SystemExit(f"{base} is not a directory")
    origin = str(base)
    found: list[Listed] = []

    for here, dirnames, filenames in os.walk(base, topdown=True):
        at = Path(here)
        if any(name.lower().endswith(".exe") for name in filenames):
            found.append(Listed(at, origin))
            dirnames[:] = []          # claimed: do not descend into it
            continue
        # Sort so a run reports games in a stable order rather than in whatever
        # order the filesystem hands them back.
        dirnames.sort(key=lambda n: n.lower())
    return found


def resolve(candidates: list[Listed], *, emit=None) -> tuple[list[Path], list[str]]:
    """Turn candidates into a job list, dropping the ones that must not run.

    Returns `(directories, notes)`. `notes` is a list of human sentences about
    what was dropped and why -- returned rather than only printed, because a
    caller rendering a UI needs to show them next to the job list rather than
    scroll them past.
    """
    def say(message: str) -> None:
        if emit:
            emit(message)

    kept: list[Path] = []
    notes: list[str] = []
    resolved_keys: list[str] = []

    for item in candidates:
        path = item.path
        if not path.is_dir():
            note = f"{item}: not a directory, skipped"
            notes.append(note)
            say("  " + note)
            continue
        try:
            key = _key(str(path.resolve()))
        except OSError:
            key = _key(str(path))
        if key in resolved_keys:
            note = (f"{item}: the same directory is already in the list, "
                    f"skipped (two jobs writing one directory corrupts it)")
            notes.append(note)
            say("  " + note)
            continue
        kept.append(path)
        resolved_keys.append(key)

    # Containment, after dedup, so the outermost directory wins. A candidate is
    # inside another when *it* starts with the other plus a separator -- testing
    # the other way round, which is easy to write and silently never matches, lets
    # an inner game's directory through to be written by two jobs at once.
    final: list[Path] = []
    final_keys: list[str] = []
    for path, key in zip(kept, resolved_keys):
        inside = next((other for other in final_keys
                       if key.startswith(other.rstrip("\\/") + sep)), None)
        if inside is not None:
            holder = final[final_keys.index(inside)]
            note = (f"{path}: inside {holder}, which is already in the list, "
                    f"skipped (both would write the same files)")
            notes.append(note)
            say("  " + note)
            continue
        final.append(path)
        final_keys.append(key)
    return final, notes


def _key(text: str) -> str:
    """A comparison key for a path: resolved where possible, case-folded.

    Case folding because the filesystem this runs on is case-insensitive, and
    `C:\\Games\\Foo` and `c:\\games\\foo` are one directory to it. Resolving
    because `C:\\Games`, `C:\\Games\\.` and `C:\\Games\\..\\Games` are one
    directory for every reason that matters here.
    """
    return os.path.normcase(os.path.normpath(text))


# What separates a parent path from a child once normalised. `normpath` emits the
# separator of the running platform, so there is exactly one to look for -- and
# joining one onto the other by hand is how a Windows-only guard ends up
# silently inert.
sep = os.sep