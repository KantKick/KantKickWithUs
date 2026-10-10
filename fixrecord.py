"""What a per-game fix wrote into a game folder, and whether it is still there.

**This is a record, not an undo.** There are no backups and no restore, and that
is a decision rather than an omission: `zaku fix` already owns the patch half's
undo through `.zaku-fix.json`, and a second undo for a second kind of write is
two answers to "what did you change" with one of them going stale. A fix is a
one-way operation -- the operator's words were that the fix replacing files is
what it is *for* -- so what is kept here is the part that is still worth
keeping: a statement of what was written, and the ability to tell whether it is
still in place.

**So there is no `hash_before`.** The reference implementation records two hashes
per file, and the second is what makes its *revert* prove a restored backup is
the original rather than a corrupt copy. With no backup and no restore, a
pre-overwrite hash would be a claim nothing could ever check -- worse than
absent, because it reads as verification that was performed. Only `hash_after`
is written, and it earns its place: `state()` uses it to answer whether a game
update has since overwritten what a fix put there.

**One record per fix, not one per game.** `<game>/.zaku-fixes/<safeKey>.json`,
where `safeKey` is the fix id sanitised for a path segment. Per-fix because two
fixes on one title is ordinary -- app 2161700 carries two, differing in tags and
in which zip they install -- and a single per-game record would have the second
apply silently rewrite the first's history, leaving no way to say what either
one did.

**`.zaku-fixes/`, and the reason it is not `.zaku-fix/`.** One character from the
patch journal's `.zaku-fix.json`, which is exactly the kind of near-collision
that makes somebody delete the wrong thing while hunting a stray file. `README`
records the same judgement for `steam_settings/`, whose `1337` template silently
re-declares the game's appid.

**Three states, and `GONE` is the one this exists for.** `fixjournal.state`
answers verified / modified / foreign for the patch half, where a replaced file
is a *suspicion*. Here a replaced file is not suspicious at all -- it is what a
game update does, and the operator asked for the overwrite. What is worth
saying is the other direction: a record whose files are **all** gone describes a
game that is no longer installed, and reporting that as "applied" is a confident
wrong answer. The reference client's index has exactly this bug on this machine:
`%AppData%\\LuaToolsGui\\applied-fixes.json` still lists app 2161700 as applied
while `C:\\Steam\\steamapps\\common\\P3R` holds nothing but its 1.78 GB of
orphaned `.bak` files, because `AppliedFixIndexService.RecordExists` confirms
only that the *record file* is present.
"""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import fixjournal
import safepath

# Plural, and deliberately unlike `.zaku-fix.json`. See the module docstring.
RECORD_DIR = ".zaku-fixes"

# Bumped when the record's *shape* changes, on `fixjournal.JOURNAL_VERSION`'s
# reasoning: a newer build reading an older record says so rather than reporting
# missing fields as an absence of files.
#
# **2 adds `manifests` and `build_id`, and the reason is app 3768760.** A fix
# is built for one build, and applying it to another crashed the game with a
# fault at a fixed offset -- so which build was it applied *to* stopped being a
# display concern. `title` already carried the publisher's build id and was
# documented as never matched on; these two record what is on disk, which is the
# half that can be checked against something. A v1 record reads with both empty,
# which is honest: nothing was known about its build.
RECORD_VERSION = 2

# A fix id is a uuid on the live catalogue, but the reference implementation
# documents ids carrying `/` and `:` (`"online-fix:5e01e852-..."`), both illegal
# in a Windows path segment. Allow only what is plainly safe and replace the
# rest, so the sanitised form is still recognisable as the id.
_UNSAFE = re.compile(r"[^A-Za-z0-9._-]")

# `state()` answers, in the order a person reading `--applied` wants them.
STATE_APPLIED = "applied"      # written by us, and still byte-identical
STATE_DRIFTED = "drifted"      # written by us, and something has replaced it
STATE_GONE = "gone"            # the record is real; the files are not there
STATE_PARTLY_GONE = "partly-gone"  # some files there, some not -- see `state`


def safe_key(fix_id: str) -> str:
    """`fix_id` made safe to be a path segment.

    An id is kept intact where it can be, so `a761a38f-38c1-...` stays readable
    in a directory listing. An id that reduces to nothing cannot become a
    filename, so it falls back to a digest rather than to `""` -- and a hash
    rather than a counter, because a counter would make the second fix's record
    depend on which fix happened to be applied first.

    The digest is over the id's **text**, not over a file: `fixjournal.hash_file`
    hashes a path, and handing it an id would hash whatever file that string
    happens to name on this machine, which is a different answer every time the
    working directory changes.
    """
    cleaned = unicodedata.normalize("NFC", _UNSAFE.sub("_", fix_id.strip())).strip("._")
    if cleaned:
        return cleaned
    return "fix-" + hashlib.sha256(fix_id.encode("utf-8")).hexdigest()[:16]


@dataclass
class Entry:
    """One file a fix wrote. `action` is `added` or `modified`, decided by
    whether the file existed when the fix was applied -- not by the archive."""

    relative_path: str = ""
    action: str = ""
    hash_after: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {"relative_path": self.relative_path, "action": self.action,
                "hash_after": self.hash_after}


@dataclass
class Record:
    """What one applied fix wrote, and which build it went onto.

    **Written twice; see `apply`'s phases.**
    """

    appid: int = 0
    fix_id: str = ""
    title: str = ""
    applied_at: str = ""
    source: str = ""
    files: list[Entry] = field(default_factory=list)
    # The depot manifests the folder held when this fix was applied, taken from
    # its `Zakuinfo.txt`. **This is the field that makes a stale fix detectable.**
    # `title` is the publisher's build id and describes the fix; these describe
    # what is on disk, and the two disagreeing is the crash -- a voices38 fix
    # built against 23388781 landing on a folder of a later manifest, which
    # produced `0xc0000005` at the same address on every launch.
    #
    # Empty for a v1 record, and empty whenever the folder had no build record
    # to read. That is "not known", not "matched".
    manifests: list[int] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {"version": RECORD_VERSION, "appid": self.appid,
                "fix_id": self.fix_id, "title": self.title,
                "applied_at": self.applied_at, "source": self.source,
                "manifests": sorted(set(self.manifests)),
                "files": [e.to_dict() for e in self.files]}


def now() -> str:
    """UTC, ISO-8601 with an offset, which is what `sort` reads as a time.

    The same format `fixjournal` and the reference record both use, so the two
    sort together and a human reading one does not have to learn two.
    """
    return datetime.now(timezone.utc).isoformat()


# ------------------------------------------------------------------ locations

def dir_for(game_dir: Path | str) -> Path:
    """The record directory for a game, via `safepath` so it cannot escape.

    `require` on the *directory name* rather than on a file inside it: this is
    the outermost thing a fix writes, so if it is ever going to be refused it
    has to be refused here, where the refusal can still say what it was.
    """
    return safepath.require(game_dir, Path(RECORD_DIR), what="the fix record directory")


def path_for(game_dir: Path | str, fix_id: str) -> Path:
    """Where one fix's record lives."""
    return dir_for(game_dir) / f"{safe_key(fix_id)}.json"


def read(game_dir: Path | str, fix_id: str) -> Record | None:
    """One record, or `None`. Never raises on a malformed file.

    Same reasoning as `fixjournal.read`: a record is hand-editable JSON in a
    directory other things touch, and refusing to read it because it is
    malformed turns "the evidence is unreadable" into "the fix is not there" --
    which is a claim about a game rather than about a file.
    """
    try:
        path = path_for(game_dir, fix_id)
        if not path.is_file():
            return None
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    # **`read` delegates to `_record_from` rather than parsing a second time.**
    # It used to have its own Record construction beside the one `list_all` uses,
    # and adding a field to the record updated only one of them: `read` saw the
    # manifests, `list_all` dropped them, and so `zaku fixes --applied` reported
    # "the build it was applied to was not recorded" for a record that carried it.
    # Two parsers of one shape is the defect; there is now one.
    return _record_from(data)


def list_all(game_dir: Path | str) -> list[Record]:
    """Every record in a game folder, newest first.

    A record whose own `fix_id` is missing is skipped rather than guessed at,
    because `safe_key` is not reversible: reconstructing an id from a filename
    would be right for a uuid and wrong for `online-fix:5e01...`, and a record
    attributed to the wrong fix is worse than one not listed.
    """
    try:
        entries = sorted(dir_for(game_dir).glob("*.json"))
    except (OSError, safepath.Outside):
        return []
    out: list[Record] = []
    for path in entries:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(data, dict) and data.get("fix_id"):
            out.append(_record_from(data))
    return sorted(out, key=lambda r: r.applied_at, reverse=True)


def _as_int(value: Any) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _record_from(data: dict[str, Any]) -> Record:
    """The one place a record file becomes a `Record`.

    `manifests` is v2+. A v1 record has none, which reads as an empty list --
    "not recorded" -- and every caller treats empty as unknown rather than as a
    match. Coerced per element through `_as_int` for the same reason `appid` is:
    a record file is data on disk and may have been hand-edited.
    """
    files = data.get("files") if isinstance(data.get("files"), list) else []
    manifests = (data.get("manifests")
                 if isinstance(data.get("manifests"), list) else [])
    return Record(
        appid=_as_int(data.get("appid")), fix_id=str(data.get("fix_id") or ""),
        title=str(data.get("title") or ""),
        applied_at=str(data.get("applied_at") or ""),
        source=str(data.get("source") or ""),
        manifests=[m for m in (_as_int(x) for x in manifests) if m],
        files=[Entry(relative_path=str(f.get("relative_path") or ""),
                     action=str(f.get("action") or ""),
                     hash_after=str(f.get("hash_after") or ""))
               for f in files if isinstance(f, dict)])


# ------------------------------------------------------------------- reporting

@dataclass
class Applied:
    """One record and what the disk says about it now."""

    record: Record
    state: str = ""
    present: int = 0
    drifted: int = 0
    missing: int = 0

    @property
    def ok(self) -> bool:
        return self.state == STATE_APPLIED

    def to_dict(self) -> dict[str, Any]:
        return {"fix_id": self.record.fix_id, "title": self.record.title,
                "appid": self.record.appid, "applied_at": self.record.applied_at,
                "state": self.state, "files": len(self.record.files),
                "present": self.present, "drifted": self.drifted,
                "missing": self.missing,
                "manifests": sorted(set(self.record.manifests))}


def _unchanged(target: Path, expected: str) -> bool:
    """Does `target` still hash to `expected`?

    **Both sides are reduced to bare hex before comparing.** `fixjournal.hash_file`
    writes `sha256:<hex>`, because a record that cannot say how a digest was
    computed is not verifiable by a later reader -- but a record written by
    anything else holds the hex alone, and the reference implementation on this
    machine does. Comparing the two verbatim reports every file as replaced when
    nothing has been, which is the worst direction for this function to be wrong
    in: `drifted` is a statement about the operator's game that is then false.

    So the prefix is optional on both sides, and the case is folded -- both are
    conventions rather than data, and neither is a fact about the file.
    """
    bare = expected.strip().removeprefix("sha256:").strip().lower()
    if not bare:
        return True
    actual = fixjournal.hash_file(target).removeprefix("sha256:").lower()
    return actual == bare


def state(game_dir: Path | str, record: Record) -> Applied:
    """Is a recorded fix still in place?

    Four answers, and the order of the questions is the point. The reference
    implementation reports "applied" whenever the *record* is present, which on
    this machine is true for app 2161700 -- a title whose directory holds
    nothing but the backups of a fix and one orphaned DLL, because the game was
    uninstalled and Steam removed everything the manifest listed. So the files
    are counted first, and a record whose files are all missing says so.

    `partly-gone` is separate from `gone` rather than folded in, because the two
    mean opposite things to whoever has to act on them. `gone` is an uninstall:
    the folder is a shell and the game will not run whatever is done to the
    record. `partly-gone` is a game update that kept most of the install and
    replaced the rest, and the fix is genuinely half applied to a game that still
    runs.

    A drifted file is **not** a problem to report loudly. It is the normal result
    of the game updating after the fix, and it is counted so the operator can
    see how much of the fix survived.
    """
    out = Applied(record=record)
    root = Path(game_dir)
    for entry in record.files:
        try:
            target = safepath.require(root, entry.relative_path)
        except safepath.Outside:
            # A record naming a path outside the game is not a file to look for.
            # It is counted as missing, which is what it is: nothing there that
            # belongs to this install.
            out.missing += 1
            continue
        if not target.is_file():
            out.missing += 1
            continue
        out.present += 1
        if entry.hash_after and not _unchanged(target, entry.hash_after):
            out.drifted += 1

    total = len(record.files)
    if total and out.present == 0:
        out.state = STATE_GONE
    elif out.missing:
        out.state = STATE_PARTLY_GONE
    elif out.drifted:
        out.state = STATE_DRIFTED
    else:
        out.state = STATE_APPLIED
    return out


def applied(game_dir: Path | str) -> list[Applied]:
    """Every recorded fix in a game, newest first, each with its current state."""
    return [state(game_dir, r) for r in list_all(game_dir)]


def describe_one(item: Applied) -> str:
    """One line per record, stating the state and the counts behind it."""
    record = item.record
    label = record.title or record.fix_id[:8]
    counts = f"{item.present} of {len(record.files)} file(s) present"
    if item.state == STATE_APPLIED:
        detail = "unchanged since it was applied"
    elif item.state == STATE_DRIFTED:
        detail = (f"{item.drifted} replaced since -- a game update, most "
                  f"likely. Re-applying the fix puts them back")
    elif item.state == STATE_GONE:
        detail = ("the record is here but none of its files are -- this game "
                  "looks uninstalled, and the record is left over from it")
    else:
        detail = (f"{item.missing} missing, {item.drifted} replaced -- the "
                  f"install is only partly there")
    # The build this went onto, when it is known. The sentence that makes the
    # record actionable rather than archival: a fix is built for one build, and
    # without this a stale application is indistinguishable from a good one.
    if record.manifests:
        detail += (f"; applied to manifest {', '.join(str(m) for m in sorted(set(record.manifests)))}")
    else:
        detail += "; the build it was applied to was not recorded"
    return f"{label}  [{item.state}]  {counts}  {detail}"


# ---------------------------------------------------------------------- writing

def write(game_dir: Path | str, record: Record) -> Path:
    """Write one record, indented because people open these by hand."""
    path = path_for(game_dir, record.fix_id)
    safepath.makedirs(game_dir, Path(RECORD_DIR))
    body = json.dumps(record.to_dict(), indent=2, ensure_ascii=False)
    return safepath.write_text(game_dir, path.relative_to(Path(game_dir)),
                               body + "\n")
