"""The build history: every fetch this machine has done, append-only.

`buildinfo.py` answers "what build is *this folder*", and it answers it by writing
`Zakuinfo.txt` inside the folder. That is the right place for the answer and the
wrong place for the history: a folder can be moved, renamed, copied to another
machine or deleted, and each of those takes its record with it. A history that
lives only inside its own subject is not a history.

So this is a second record, and it is deliberately *not* a replacement:

- **Inside the folder**: which depot and manifest ids are on disk. Those are the
  stable identity of a build, they are what `zaku verify` re-checks against, and
  they belong with the files they describe. Deliberately sparse: no game name,
  because the name is Steam's to change and a folder should not need rewriting
  when it does.
- **Here**: what this machine fetched, when, from where, and what became of it.
  Cross-folder, survives the folder, and is the only place a Steam build id can
  live, since the folder has no way to learn one.

**Append-only JSONL, one object per line.** Not a rewritten JSON document,
because every write has to be able to lose everything rather than the history: a
`library.json` that is half-written by a crash is a library with no records, and a
line that was appended is either wholly there or wholly absent. A reader skips
what it cannot parse instead of failing, so one bad line costs one record rather
than the file. Not a database, because the read side is "the latest entry for
each app id", which is a fold, and a fold over a text file is a thing that works.

**The latest entry per app id wins**, and the earlier ones stay. That is the
whole point of appending: re-fetching an app does not overwrite the fact that it
was fetched before, under a different manifest, and a question like "have I ever
had the version where that depot was 1.2 GiB" is answerable only if the old line
is still there.

**No key values, ever.** `buildinfo.Record` already holds depot *origins* as
counts and never keys, and that is carried through rather than re-derived.
"""

from __future__ import annotations

import json
import os
import stat
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import buildinfo

# The data directory, not the config one. `keys.DEFAULT_CACHE` and
# `fixauth.LUA_SESSION_FILE` already live under `~/.local/share/zaku/`, and a
# second data directory is worse than a first one chosen badly.
DEFAULT_DIR = Path.home() / ".local" / "share" / "zaku"

# Bumped only for a change a reader would have to care about. Additive changes do
# not need it: an unknown key is ignored rather than refused, so a newer line in
# an older file is not an error.
LIBRARY_VERSION = 1

FILENAME = "library.jsonl"


def data_dir() -> Path:
    """Where the history lives. `ZAKURO_LIBRARY_DIR` moves it for a test or a
    portable install."""
    override = os.environ.get("ZAKURO_LIBRARY_DIR", "").strip()
    return Path(override).expanduser() if override else DEFAULT_DIR


def path() -> Path:
    return data_dir() / FILENAME


@dataclass
class Entry:
    """One fetch, as this machine recorded it."""

    appid: int = 0
    name: str = ""
    dest: str = ""
    branch: str = ""
    fetched_at: str = ""
    tool_version: str = ""
    size_on_disk: int = 0
    transferred: int = 0
    key_origins: dict[str, int] = field(default_factory=dict)
    # Copied from the folder's own record rather than re-derived, so the two
    # cannot disagree about what was fetched.
    depots: list[dict[str, Any]] = field(default_factory=list)

    # **Where the Steam build id came from, and `none` when nothing was asked.**
    # Steam's build id moves whenever a new build ships, so it is not the identity
    # of a folder -- depot and manifest ids are, and they are above. It is
    # recorded anyway because it is the one number a person recognises, and because
    # "we do not know it" is a real answer that has to survive rather than
    # becoming a zero read as a build id.
    buildid: int = 0
    build_source: str = "none"

    # What became of the folder afterwards: the fix applied to it, its state, and
    # whether it is still where this entry says it is. Appended by `note_fix` and
    # `note_status`; absent on the fetch line itself rather than defaulted to a
    # claim.
    fix: dict[str, Any] = field(default_factory=dict)
    status: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": LIBRARY_VERSION,
            "appid": self.appid,
            "name": self.name,
            "dest": self.dest,
            "branch": self.branch,
            "fetched_at": self.fetched_at,
            "tool_version": self.tool_version,
            "size_on_disk": self.size_on_disk,
            "transferred": self.transferred,
            "key_origins": dict(self.key_origins),
            "depots": [dict(d) for d in self.depots],
            "buildid": self.buildid,
            "build_source": self.build_source,
            "fix": dict(self.fix),
            "status": dict(self.status),
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "Entry":
        return cls(
            appid=int(raw.get("appid") or 0),
            name=str(raw.get("name") or ""),
            dest=str(raw.get("dest") or ""),
            branch=str(raw.get("branch") or ""),
            fetched_at=str(raw.get("fetched_at") or ""),
            tool_version=str(raw.get("tool_version") or ""),
            size_on_disk=int(raw.get("size_on_disk") or 0),
            transferred=int(raw.get("transferred") or 0),
            key_origins={str(k): int(v)
                         for k, v in (raw.get("key_origins") or {}).items()},
            depots=[dict(d) for d in (raw.get("depots") or [])
                    if isinstance(d, dict)],
            buildid=int(raw.get("buildid") or 0),
            # Absent means an older line, which predates the field. That is not
            # the same as "asked and got nothing", so it does not become `none`.
            build_source=str(raw.get("build_source") or ""),
            fix=dict(raw.get("fix") or {}),
            status=dict(raw.get("status") or {}),
        )

    @classmethod
    def from_buildinfo(cls, record: buildinfo.Record) -> "Entry":
        """A history line from the record a fetch just wrote to the folder."""
        return cls(
            appid=int(record.appid or 0),
            name=str(record.name or ""),
            dest=str(record.dest or ""),
            branch=str(record.branch or ""),
            fetched_at=str(record.fetched_at or ""),
            tool_version=str(record.tool_version or ""),
            size_on_disk=int(record.size_on_disk or 0),
            transferred=int(record.transferred or 0),
            key_origins=dict(record.key_origins or {}),
            depots=[d.to_dict() for d in record.depots],
            buildid=int(record.buildid or 0),
            # A build id of zero means app info was not fetched on this route, and
            # that is the overwhelmingly common case for `luatools`. Recorded as
            # its own answer rather than as a zero a reader has to interpret.
            build_source="appinfo" if int(record.buildid or 0) else "none",
        )


def append(entry: Entry) -> Path:
    """Add one line. Returns the file it was written to.

    Opened in append mode and flushed, so the line is on disk before this
    returns: the caller has just finished a multi-gigabyte download, and a
    history that loses its last record when the next thing goes wrong is a history
    that is wrong exactly when it is needed.

    `O_APPEND` is what makes a concurrent append safe rather than a hope: the write
    goes to the end of the file without seeking, so two processes appending at
    once produce two lines rather than one line written twice.

    Never raises. A history is a convenience, and a read-only home or a full disk
    must not turn a successful download into a failed command.
    """
    target = path()
    line = json.dumps(entry.to_dict(), default=str, sort_keys=True)
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        if os.name != "nt":
            os.chmod(target.parent, stat.S_IRUSR | stat.S_IWUSR | stat.S_IXUSR)
        with target.open("a", encoding="utf-8") as handle:
            handle.write(line + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        if os.name != "nt":
            os.chmod(target, stat.S_IRUSR | stat.S_IWUSR)
    except OSError:
        import log
        log.warn(f"could not append to the build history at {target}")
        return target
    return target


def read_all() -> list[Entry]:
    """Every line, oldest first. Unparseable lines are skipped, not fatal.

    A half-written line from an interrupted append is the expected shape of the
    failure this file is designed around, so treating one as an error would make
    the reader refuse to answer because of the last record.
    """
    try:
        text = path().read_text(encoding="utf-8")
    except OSError:
        return []
    out: list[Entry] = []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            raw = json.loads(line)
        except (json.JSONDecodeError, ValueError):
            continue
        if isinstance(raw, dict):
            out.append(Entry.from_dict(raw))
    return out


def latest() -> dict[int, Entry]:
    """The newest entry per app id. One fetch per game, however many it took."""
    seen: dict[int, Entry] = {}
    for entry in read_all():
        if entry.appid:
            seen[entry.appid] = entry
    return seen


def history(appid: int) -> list[Entry]:
    """Every fetch of one app, oldest first. The reason the file is append-only."""
    return [e for e in read_all() if e.appid == int(appid)]


def note_fix(appid: int, *, fix_id: str = "", state: str = "",
             detail: str = "", applied_at: str = "") -> Path:
    """Record that a fix was applied to one app's folder.

    A second line rather than an edit of the fetch line, for the same reason the
    file appends: the fetch happened, and it happened before the fix, and a reader
    asking "when did I fetch this" should not have that answer depend on whether
    a patch has been applied since.

    A no-op when the app was never fetched here. An unrecognised app id is not an
    error -- `zaku fix` runs against folders this tool did not download, which is
    the normal case for somebody who copied a game in -- so it records nothing
    rather than inventing a history for a fetch that did not happen.
    """
    entries = latest()
    known = entries.get(int(appid))
    if known is None:
        return path()
    merged = Entry.from_dict(known.to_dict())
    merged.fix = {
        "fix_id": str(fix_id or ""),
        "state": str(state or ""),
        "detail": str(detail or ""),
        "applied_at": str(applied_at or buildinfo.now()),
    }
    return append(merged)


def note_status(appid: int, *, exists: bool | None = None,
                state: str = "", note: str = "", at: str = "") -> Path:
    """Record whether the folder is still there and how it last went.

    `exists` is `None` when nobody looked, rather than `False`: "not checked" and
    "the folder is gone" are different, and a reader acting on the difference is
    exactly what this file is for.
    """
    known = latest().get(int(appid))
    if known is None:
        return path()
    merged = Entry.from_dict(known.to_dict())
    merged.status = {
        "exists": exists,
        "state": str(state or ""),
        "note": str(note or ""),
        "at": str(at or buildinfo.now()),
    }
    return append(merged)
