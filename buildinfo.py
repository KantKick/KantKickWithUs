"""Which build is in this folder? One readable file, written after a fetch.

A depot directory has no name that says what it is. `C:\\Games\\app 3768760` is
53 GiB of content and tells a reader nothing: not which manifest produced it, not
when that build shipped, not which app name it belongs to. Everything needed to
answer that was known at fetch time and lived only in a run log under the output
root, which is somewhere else and is overwritten by the next run.

So the fetch writes it down, in the folder it describes.

**The depot and manifest ids are the authoritative identity here, and Steam's
`buildid` is deliberately not.** A `buildid` is the number the store's "public"
branch points at. It changes when a new build ships, whether or not the bytes
underneath changed, and it is *not* recorded for an archival manifest at all --
nothing on the `luatools` path fetches app info unless `--public` was passed, so
there is usually no `buildid` to write. The manifest id is stable: manifest
88787727931606958 is that exact build forever, and asking for it again is how you
verify the same bytes. A `buildid` is written when it happens to be known and is
labelled as the store's current pointer rather than as this folder's identity.

**The build date comes from DepotDownloaderMod's own log, not from a network
call.** It logs `Manifest 88787727931606958 (10/06/2026 13:55:17)` -- the
manifest's own timestamp -- which is the single most useful line in the file, and
it costs nothing because the log is already captured to decide whether the run
succeeded. Nothing here re-reads the log file; the caller passes what it already
holds in memory (see `depotdownloader.MANIFEST_LINE`).

**Why the game root and not `.zaku/`.** Two reasons, and they point the same way.
`.zaku-fixes/` is a dot-directory because it is a machine record that nothing
should trip over. This is a file a person opens -- when someone hands you a
folder and asks what build it is -- so it is named plainly and sits at the root
where it is found without knowing this tool's conventions. It contains no
credentials and no key material, so the argument that keeps scratch files out of
a game directory does not apply to it.

The cost of putting it there is real, and is paid for explicitly: it is a file in
the game directory that is not game content, so anything walking that directory
has to know to ignore it. `zakuro_cli._holds_game_files` does, for the reason
given there.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import safepath

# Bumped when the file's *shape* changes, on `fixrecord.RECORD_VERSION`'s
# reasoning: a newer build reading an older file says so rather than reporting
# missing fields as an absence of content.
INFO_VERSION = 1

# Plainly named, at the game root, on purpose. See the module docstring.
INFO_NAME = "Zakuinfo.txt"

# The machine-readable copy. Not asked for and not required, but a text format
# somebody is meant to open is a poor thing to parse, and the same data in JSON
# costs one extra file and makes `verify` able to read a record it did not write.
INFO_JSON = ".zaku/build.json"


def now() -> str:
    """UTC, ISO-8601 with an offset -- `fixrecord.now`'s format, so the two sort.

    Reused rather than re-derived so a folder's build record and its fix records
    are in the same timezone notation and `sort` reads them as times.
    """
    return datetime.now(timezone.utc).isoformat()


@dataclass
class DepotEntry:
    """One depot in the record."""

    depot_id: int = 0
    manifest_id: int = 0
    size_on_disk: int = 0
    # The manifest's own timestamp, as DepotDownloaderMod reports it:
    # "10/06/2026 13:55:17". The most useful line in the file and the reason
    # this module exists rather than a note in the run log.
    built: str = ""
    name: str = ""
    # Where the manifest came from: the sidecar, a pinned comment in the lua, a
    # mirror, or what Steam currently ships. Worth keeping because "which build"
    # has a second answer -- "the one the file pinned" and "the newest" -- and
    # this says which was fetched.
    #
    # Printed bare under the depot row. It used to be prefixed with "from ", which
    # produced "from from the .manifest file", because the value is a
    # `Resolved.why` -- already a phrase like "from the .manifest file" -- and
    # the prefix was read as part of the data rather than as a label.
    source: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {"depot": self.depot_id, "manifest": self.manifest_id,
                "size_on_disk": self.size_on_disk, "built": self.built,
                "name": self.name, "source": self.source}


@dataclass
class Record:
    """What a folder holds, as far as a fetch knew."""

    appid: int = 0
    name: str = ""
    branch: str = ""
    # Steam's store pointer for the app. Empty when app info was not fetched,
    # which is the normal case on the `luatools` route -- see the module
    # docstring on why it is not the identity.
    buildid: int = 0
    fetched_at: str = ""
    dest: str = ""
    depots: list[DepotEntry] = field(default_factory=list)
    # Bytes the finished files occupy, measured on disk rather than asserted from
    # a manifest the fetch may not have parsed.
    size_on_disk: int = 0
    # Bytes that actually crossed the network, which is lower whenever the depot
    # is compressed. Both numbers, because "the folder is 53 GiB" and "I pulled
    # 51 GiB" are both true and only one of them is a capacity question.
    transferred: int = 0
    # Where the depot keys came from, by origin and count: {"lua": 1}. Counts,
    # never values -- see `depotkeys`.
    key_origins: dict[str, int] = field(default_factory=dict)
    tool_version: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": INFO_VERSION,
            "appid": self.appid,
            "name": self.name,
            "branch": self.branch,
            "buildid": self.buildid,
            "fetched_at": self.fetched_at,
            "dest": self.dest,
            "depots": [d.to_dict() for d in self.depots],
            "size_on_disk": self.size_on_disk,
            "transferred": self.transferred,
            "key_origins": dict(self.key_origins),
            "tool_version": self.tool_version,
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "Record":
        """A record from JSON. Tolerant, because a file a person may have edited
        is not a file to raise on."""
        depots = []
        for entry in raw.get("depots") or []:
            if not isinstance(entry, dict):
                continue
            depots.append(DepotEntry(
                depot_id=int(entry.get("depot") or 0),
                manifest_id=int(entry.get("manifest") or 0),
                size_on_disk=int(entry.get("size_on_disk") or 0),
                built=str(entry.get("built") or ""),
                name=str(entry.get("name") or ""),
                source=str(entry.get("source") or ""),
            ))
        return cls(
            appid=int(raw.get("appid") or 0),
            name=str(raw.get("name") or ""),
            branch=str(raw.get("branch") or ""),
            buildid=int(raw.get("buildid") or 0),
            fetched_at=str(raw.get("fetched_at") or ""),
            dest=str(raw.get("dest") or ""),
            depots=depots,
            size_on_disk=int(raw.get("size_on_disk") or 0),
            transferred=int(raw.get("transferred") or 0),
            key_origins={str(k): int(v)
                         for k, v in (raw.get("key_origins") or {}).items()
                         if str(v).lstrip("-").isdigit()},
            tool_version=str(raw.get("tool_version") or ""),
        )


def _human(size: int) -> str:
    """Bytes as GiB/MiB, matching `fetch.human`'s one-decimal shape."""
    value = float(max(0, int(size)))
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if value < 1024 or unit == "TiB":
            if unit == "B":
                return f"{int(value)} B"
            return f"{value:.2f} {unit}"
        value /= 1024
    return f"{value:.2f} TiB"


def render(record: Record) -> str:
    """The file a person opens.

    A fixed-width table rather than JSON, because the question this file answers
    is "what is this?" and that is a question people ask. Key on the left,
    value on the right, aligned, because it is read at a glance and diffed by
    hand.
    """
    lines: list[str] = []
    title = record.name.strip() or (f"app {record.appid}" if record.appid
                                    else "this folder")
    lines.append(f"{title} -- fetched by zakuro-cli "
                 f"{record.tool_version or '(unknown version)'}")
    lines.append("")
    lines.append(f"  Fetched       {record.fetched_at or '(not recorded)'}")
    lines.append(f"  App id        {record.appid or '(none)'}")
    lines.append(f"  Branch        {record.branch or '(not recorded)'}")
    if record.buildid:
        lines.append(f"  Steam build   {record.buildid}"
                     f"   <- what the store points at now, NOT this folder's"
                     f" identity; see below")
    else:
        lines.append("  Steam build   (not fetched; app info is not read on this"
                     " route)")
    lines.append("")

    lines.append("  Build identity -- depot and manifest ids. These are what this")
    lines.append("  folder holds, and they are stable: asking for the same manifest")
    lines.append("  id again is how you get the same bytes. A Steam buildid is not,")
    lines.append("  because it moves whenever a new build ships.")
    lines.append("")
    if record.depots:
        lines.append(f"    {'depot':>10}  {'manifest':>20}  {'built':<21}  size")
        for entry in record.depots:
            built = entry.built or "(unknown)"
            lines.append(f"    {entry.depot_id:>10}  {entry.manifest_id:>20}  "
                         f"{built:<21}  {_human(entry.size_on_disk)}")
            if entry.source:
                lines.append(f"    {'':>10}  {'':>20}  {entry.source}")
            if entry.name:
                lines.append(f"    {'':>10}  {'':>20}  {entry.name}")
    else:
        lines.append("    (no depots recorded)")
    lines.append("")

    lines.append(f"  On disk       {_human(record.size_on_disk)}"
                 + (f" ({record.size_on_disk:,} bytes)" if record.size_on_disk
                    else ""))
    if record.transferred:
        lines.append(f"  Transferred   {_human(record.transferred)}"
                     f" ({record.transferred:,} bytes over the network)")
    if record.key_origins:
        where = ", ".join(f"{n} from {origin}"
                          for origin, n in sorted(record.key_origins.items()))
        lines.append(f"  Depot keys    {where}")
    lines.append("")

    if record.appid:
        lines.append("  Re-fetch or verify exactly this build with")
        lines.append(f"    zaku verify {record.appid} --folder \"{record.dest}\"")
        lines.append("  which reads this file and checks the manifests recorded")
        lines.append("  here, rather than whatever the store ships today.")
    lines.append("")
    return "\n".join(lines)


def path_for(game_dir: Path | str) -> Path:
    """Where the readable file lives, via `safepath` so it cannot escape."""
    return safepath.require(game_dir, Path(INFO_NAME), what="the build info file")


def json_path_for(game_dir: Path | str) -> Path:
    """Where the machine-readable copy lives."""
    return safepath.require(game_dir, Path(INFO_JSON), what="the build info file")


def write(game_dir: Path | str, record: Record) -> Path:
    """Write both copies and return the readable one.

    **Atomic, unlike `fixrecord.write`.** That one is a plain `write_text`
    through `safepath.write_text`, and the safety it relies on is that the
    record over-claims rather than under-claims if it is interrupted. That
    reasoning does not transfer: this file is a *claim about what is on disk*,
    and a truncated one that still parses as a record would name a build that
    was never fully fetched. So each copy goes to a `.part` beside its target and
    is `replace`d into place -- the shape `cdn._cache_manifest` uses, and
    `crackzip.build`'s, for exactly this reason.

    The JSON copy is written **first**. If the pair is interrupted the readable
    file is the one that can be wrong, and having the machine-readable copy
    already in place means `read()` never has to parse a half-written file.
    """
    target = path_for(game_dir)
    json_target = json_path_for(game_dir)
    # Both parents, not just the readable one's: the JSON copy goes into `.zaku/`,
    # which does not exist on a folder that has never been verified.
    for parent in {target.parent, json_target.parent}:
        parent.mkdir(parents=True, exist_ok=True)

    body = json.dumps(record.to_dict(), indent=2, ensure_ascii=False) + "\n"
    text = render(record)
    if not text.endswith("\n"):
        text += "\n"

    for where, payload in ((json_target, body), (target, text)):
        scratch = where.with_name(where.name + ".part")
        try:
            scratch.write_text(payload, encoding="utf-8")
            scratch.replace(where)
        except OSError:
            # A `.part` left behind by an interrupted run is not a record and
            # must not be read as one; it is not on any path `read` looks at.
            scratch.unlink(missing_ok=True)
            raise
    return target


def read(game_dir: Path | str) -> Record | None:
    """The record for a folder, or `None`.

    **`None` for missing, unreadable, malformed and empty alike, and it never
    raises** -- `fixrecord.read`'s rule, and for the same reason: every caller of
    this is a command that should keep working on a folder this tool never
    fetched, and an exception there would turn "no record" into "crash".

    **The JSON copy is preferred over the text.** The text is the one people edit
    and the one a text editor will rewrap or truncate; the JSON is the one a
    program should read. When only the text survives, it is parsed rather than
    ignored, so a folder that was copied without its `.zaku/` still answers.
    """
    raw: dict[str, Any] | None = None
    try:
        source = json_path_for(game_dir)
        if source.is_file():
            raw = json.loads(source.read_text(encoding="utf-8"))
    except (OSError, ValueError, safepath.Outside):
        raw = None

    if isinstance(raw, dict) and raw.get("depots") is not None:
        try:
            return Record.from_dict(raw)
        except (TypeError, ValueError):
            raw = None

    try:
        text_path = path_for(game_dir)
        if not text_path.is_file():
            return None
        return _from_text(text_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, safepath.Outside):
        return None


def _from_text(text: str) -> Record | None:
    """Parse the readable file back, for a folder whose `.zaku/` did not come
    along.

    Deliberately partial. It reads the ids, the date and the numbers -- the
    things `verify` needs -- and does not try to rebuild every column of a table
    that was formatted for a person. A parse that returns a record with the
    depot/manifest ids right and the rest empty is useful; one that refuses
    because a name column shifted is not.

    **A file with nothing identifiable in it is `None`, not an empty record.**
    An empty or half-written `Zakuinfo.txt` is not a claim about a build, and
    returning a `Record` with every field blank would have `verify` treat it as a
    record that simply lists no depots -- which is a different statement, and one
    that reads as "this folder has no depots" rather than "we do not know".
    """
    record = Record(fetched_at="", tool_version="")
    head = text.splitlines()
    if head:
        # "007 First Light -- fetched by zakuro-cli 0.1.0"
        first = head[0]
        if "-- fetched by zakuro-cli" in first:
            record.name = first.split("-- fetched by")[0].strip()
            record.tool_version = first.rsplit(" ", 1)[-1].strip("()")

    for line in head:
        stripped = line.strip()
        if stripped.startswith("Fetched "):
            record.fetched_at = stripped.split(" ", 1)[1].strip()
        elif stripped.startswith("App id "):
            value = stripped.split(" ", 2)[-1].strip()
            record.appid = int(value) if value.isdigit() else 0
        elif stripped.startswith("Branch "):
            record.branch = stripped.split(" ", 1)[1].strip()
        elif stripped.startswith("Steam build "):
            value = stripped.split(" ", 2)[-1].split()[0] if stripped.split() else ""
            record.buildid = int(value) if value.isdigit() else 0

    # Depot rows are the only lines with two bare integers and a manifest-sized
    # one. Column alignment is a formatting detail, so this keys on the shape of
    # the line rather than on where the columns landed.
    import re
    row = re.compile(r"^\s*(\d+)\s+(\d{6,})\s*(.*)$")
    for line in head:
        found = row.match(line)
        if not found:
            continue
        depot_id, manifest_id, rest = found.groups()
        built = rest.strip()
        record.depots.append(DepotEntry(
            depot_id=int(depot_id),
            manifest_id=int(manifest_id),
            built=built if built and built != "(unknown)" else "",
        ))
    # Nothing identifiable: an empty file, a truncated one, or a note somebody
    # left in place of this. None is the honest answer -- see the docstring.
    if not record.depots and not record.appid:
        return None
    return record


def find_depots(record: Record | None) -> list[tuple[int, int]]:
    """`(depot_id, manifest_id)` pairs from a record, for verification.

    Empty for `None`, so a caller can pass a missing record straight through and
    fall back to whatever it would have done anyway.
    """
    if record is None:
        return []
    return [(d.depot_id, d.manifest_id) for d in record.depots
            if d.depot_id and d.manifest_id]