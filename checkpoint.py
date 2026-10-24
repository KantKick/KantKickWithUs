"""Which depots a previous run finished, so a later one does not fetch them again.

**Modelled on DepotDL's `DepotCheckpoint.cs`, with two deliberate differences.**

**Keyed on the manifest, not the depot id.** A depot id does not say which build:
the same depot is a different set of files every time Valve ships, and a record
that matched on the id alone would skip a depot whose build changed. That is not
a slower run, it is a folder holding the old content while the plan says the new
one -- and nothing downstream would notice, because the files are all there and
all the right size.

**Kept once the app is finished, rather than cleared.** Upstream clears because its
file is one app's resume state and a complete app needs none. This file lives under
`--out` and covers every app fetched into that root, which is what makes a second
`zaku get` of a finished title a no-op instead of a re-validation of every byte in
it. Nothing in the file is ever trusted on its own -- see `fetch.run_one`, which
re-reads the manifest and stats every file it names before skipping anything, and
`--validate`, which turns the skip off entirely.

**Nothing here is fatal.** A record that cannot be read is treated as absent, and a
record that cannot be written is a warning: a filesystem that will not take a note
about a download must not turn that download into a failure.
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any

import log

# Alongside the manifest cache and the key file, so everything this tool remembers
# about one `--out` root is in one directory that can be deleted as a unit.
NAME = "completed.json"

# Bumped only when the shape changes in a way an older reader would misread. An
# unknown version is ignored rather than rewritten -- see `load`.
VERSION = 1


def path(out: Path | str) -> Path:
    """Where the record for one `--out` root lives."""
    return Path(out).expanduser() / ".zaku" / NAME


def _empty() -> dict[str, Any]:
    return {"version": VERSION, "apps": {}}


def _as_int(value: Any, default: int = 0) -> int:
    """An id from JSON, where anything can be anything.

    A file on disk is not a typed interface: it can hold a string where this
    expects a number, and `int()` raising on it would turn a corrupt note about an
    old download into a failed run.
    """
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def load(out: Path | str) -> dict[str, Any]:
    """The whole record, or an empty one. Never raises, and never rewrites."""
    target = path(out)
    try:
        raw = target.read_text(encoding="utf-8")
    except FileNotFoundError:
        return _empty()
    except OSError as exc:
        log.warn(f"could not read {target}: {exc}; every depot will be fetched")
        return _empty()
    try:
        data = json.loads(raw)
    except (json.JSONDecodeError, ValueError):
        log.warn(f"{target} is not JSON; the completed-depot record is ignored")
        return _empty()
    if not isinstance(data, dict) or not isinstance(data.get("apps"), dict):
        log.warn(f"{target} does not hold a depot record; it is ignored")
        return _empty()
    if _as_int(data.get("version")) != VERSION:
        # Written by a different version of this tool. Ignored rather than
        # rewritten, because rewriting is how a reader destroys a newer file it
        # cannot interpret; the next `mark` will replace it deliberately.
        log.warn(f"{target} is version {data.get('version')!r}, not {VERSION}; "
                 f"the completed-depot record is ignored")
        return _empty()
    return data


def completed(out: Path | str, appid: int, depot: int,
              manifest: int) -> dict[str, Any] | None:
    """The record for this exact app, depot and build -- or `None`.

    The manifest has to match. That is the whole reason this is not keyed on the
    depot id: a new build is a new download, and the caller must not be told an
    older one is done.
    """
    app = (load(out)["apps"] or {}).get(str(int(appid))) or {}
    entry = (app.get("depots") or {}).get(str(int(depot)))
    if not isinstance(entry, dict):
        return None
    if _as_int(entry.get("manifest")) != int(manifest):
        return None
    return entry


def mark(out: Path | str, appid: int, depot: int, manifest: int, *,
         dest: Path | str = "", files: int = 0, bytes: int = 0,
         built: str = "") -> bool:
    """Record one depot as complete at this build. Returns whether it was written.

    `dest` is kept because it names the folder the record is about: the same
    `--out` can hold two apps, and reading a record beside the wrong folder is the
    kind of mistake that has no symptom until the run is declared complete.
    """
    data = load(out)
    apps = data.setdefault("apps", {})
    app = apps.setdefault(str(int(appid)), {"dest": str(dest), "depots": {}})
    if not isinstance(app, dict) or not isinstance(app.get("depots"), dict):
        app = {"dest": str(dest), "depots": {}}
        apps[str(int(appid))] = app
    app["dest"] = str(dest)
    app["depots"][str(int(depot))] = {
        "manifest": int(manifest),
        # Informational: the log line and anything reading the file by hand. The
        # skip decision is made by re-reading the manifest, never from these.
        "files": int(files),
        "bytes": int(bytes),
        "built": str(built),
        "at": round(time.time(), 3),
    }
    return save(out, data)


def save(out: Path | str, data: dict[str, Any]) -> bool:
    """Write the record atomically. A failure is a warning, never an exception.

    Written to a sibling and renamed over the target, so a run killed mid-write
    leaves the previous record intact rather than half of a new one. Losing the
    record costs one re-download; reading half of one costs a depot that is
    skipped at the wrong build.
    """
    target = path(out)
    temporary = target.with_name(target.name + ".tmp")
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary.write_text(json.dumps(data, indent=1, sort_keys=True) + "\n",
                             encoding="utf-8")
        os.replace(temporary, target)
        return True
    except OSError as exc:
        log.warn(f"could not record the finished depots in {target}: {exc}; the "
                 f"run is unaffected and the next one will fetch them again")
        try:
            temporary.unlink()
        except OSError:
            pass
        return False


def forget(out: Path | str, appid: int, depot: int | None = None) -> int:
    """Drop one depot's record, or a whole app's. Returns how many were removed.

    Not called by a download: a depot that is no longer on disk is caught by the
    size census, which is cheaper than keeping this file perfectly in step. It
    exists for a caller that knows the folder was replaced -- and for the tests,
    which have to start from a known state.
    """
    data = load(out)
    apps = data.get("apps") or {}
    app = apps.get(str(int(appid)))
    if not isinstance(app, dict):
        return 0
    depots = app.get("depots") or {}
    if depot is None:
        removed = len(depots)
        apps.pop(str(int(appid)), None)
    else:
        removed = 1 if depots.pop(str(int(depot)), None) is not None else 0
    if not removed:
        return 0
    return removed if save(out, data) else 0
