"""Applying a per-game fix to a game directory -- one-way, recorded, contained.

Mirrors `fix.py`'s contract so a UI can drive both the same way, and so `batch`
can chain onto it the same way:

| | |
|---|---|
| `fix.Options` / `fix.Outcome` | patch one game with gbe_fork and Steamless |
| `fixapply.Options` / `fixapply.Outcome` | drop one fix's files into one game |

**The order is patch, then this.** `zaku fix` answers the Steamworks API and
unpacks SteamStub; a fix supplies what Steamworks never carried. Where they
overlap -- which is measurable, not theoretical: the reference record for app
2161700 lists six `steam_api64.dll` replacements and nine `steam_settings/`
additions -- **the fix wins**, and this module is written on that assumption
rather than around it.

**One-way. No backups, no restore.** That is the operator's decision, and it is
the right one for a fix: replacing `steam_api64.dll` with a build that
understands the game's own protection is the entire point of it, so preserving
Valve's copy to be restored later would be preserving the thing the fix exists
to replace. What is kept is `fixrecord`: a statement of what was written, and
`hash_after` per file so `zaku fixes --applied` can still say whether it is
there.

**One bad zip entry refuses the whole archive.** Not the entry. The reference
implementation skips the offending member, counts it, and reports the rest as
*partially applied* -- so a remote archive containing `../../../Windows/System32/x.dll`
produces a game directory that is partly patched, plus a toast, plus a record
claiming files were written. An archive that names its way out of the game folder
is not an archive to be half-extracted: it is a refusal, it happens before the
first write, and it names the member.

**`added` vs `modified` is decided by `File.Exists` and nothing else** -- not by
the archive's directory structure, and not by a name that looks like a config
file. A fix routinely ships several files of the same name in different
directories (three `steam_api64.dll`, three `configs.user.ini` in the record
above), so anything keyed by filename collapses them.
"""

from __future__ import annotations

import time
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import fixjournal
import fixrecord
import gamefixes
import log
import safepath

OK = 0
FAILED = 2
NOTHING_TO_DO = 3

APPLIED = "applied"
NOTHING = "nothing"
DRY_RUN = "would"
FAILED_STATE = "failed"


@dataclass
class Options:
    """What to apply, and where it came from.

    `archive` is a **path**, not a provider name. That is deliberate and it is
    the difference between this being testable today and not: a fix download
    needs a token, and a function that could only fetch its own input would be
    untestable on a machine that is not signed in. Passing a zip the operator
    already has keeps every path here offline -- `zaku fixapply --from` works,
    and `gamefixes.download()` is an *additional* way to produce the same file,
    not the only one.
    """

    archive: str = ""
    fix_id: str = ""
    title: str = ""
    appid: int = 0
    dry_run: bool = False
    # Write the record even though nothing was extracted. Never set by the CLI;
    # it exists so a dry run can be compared against the record a real run leaves.
    force_record: bool = False


@dataclass
class Outcome:
    """What happened to one game directory."""

    game: str = ""
    state: str = NOTHING
    ok: bool = False
    fix_id: str = ""
    title: str = ""
    appid: int = 0
    record: str = ""
    written: list[str] = field(default_factory=list)
    added: int = 0
    modified: int = 0
    skipped: int = 0
    seconds: float = 0.0
    detail: str = ""
    reason: str = ""
    log: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "game": self.game, "state": self.state, "ok": self.ok,
            "fix_id": self.fix_id, "title": self.title, "appid": self.appid,
            "record": self.record, "written": list(self.written),
            "added": self.added, "modified": self.modified, "skipped": self.skipped,
            "seconds": round(self.seconds, 1), "detail": self.detail,
            "reason": self.reason, "log": list(self.log),
        }


class Refused(Exception):
    """The archive will not be applied, and the reason is the answer.

    Raised rather than returned so a caller cannot apply half of it. It carries
    the message intact for the same reason `safepath.Outside` does.
    """


@dataclass
class Member:
    """One file the archive will write, resolved against the game directory."""

    info: zipfile.ZipInfo
    relative_path: str = ""
    target: Path | None = None
    action: str = "added"

    @property
    def is_dir(self) -> bool:
        return self.info.is_dir()


def _relative(name: str) -> str:
    """An archive member name as a record path.

    Forward slashes, always. A zip written on Windows can carry backslashes, and
    a record that mixes them with the posix separators `safepath.relative`
    produces is a record whose paths stop matching what `state()` looks for.
    """
    return name.replace("\\", "/")


def plan(game_dir: Path | str, archive: Path | str) -> list[Member]:
    """Every file member, resolved and checked. **Writes nothing.**

    The refusal happens here, before the first byte moves. Every member goes
    through `safepath.require`, which resolves `..`, collapses junctions, and
    refuses an absolute or drive-qualified path -- and one refusal aborts the
    whole plan, which is what makes "no partial extraction" true rather than
    aspirational.

    The action is `modified` when the target already exists and `added` when it
    does not. There is no third answer and no inference: a file the game shipped
    is `modified` whether or not the archive says so, and a file it did not is
    `added`.

    `Member` carries the `ZipInfo` through, so the caller writes the file it
    planned rather than re-deriving it from a second walk of the archive. Two
    walks filtered the same way are the same list today and could stop being the
    same list tomorrow, and then this would write one file's content to another
    file's path -- which no check written against a well-formed archive would
    ever see.
    """
    root = Path(game_dir)
    if not root.is_dir():
        raise Refused(f"{root} is not a directory, so there is no game to apply "
                      f"a fix to")

    try:
        handle = zipfile.ZipFile(archive)
    except (OSError, zipfile.BadZipFile) as exc:
        raise Refused(f"{archive} is not a zip this can read: {exc}") from exc

    with handle as zf:
        out: list[Member] = []
        for info in zf.infolist():
            if info.is_dir():
                continue
            rel = _relative(info.filename)
            try:
                target = safepath.require(root, rel,
                                          what=f"a fix entry ({info.filename})")
            except safepath.Outside as exc:
                # Closed, not skipped. See the module docstring.
                raise Refused(str(exc)) from exc
            out.append(Member(info=info, relative_path=rel, target=target,
                              action="modified" if target.exists() else "added"))
    if not out:
        raise Refused(f"{archive} holds no files -- only directory entries, "
                      f"which extract to nothing")
    return out


def apply(game_dir: Path | str, options: Options) -> Outcome:
    """Apply one fix to one game directory.

    Four phases, and the middle two are the record:

    1. **Plan** -- resolve and check every member. A refusal here has changed
       nothing at all.
    2. **Commit** -- write the record describing what is *about* to happen. If
       this fails, nothing has been written, so stopping is free.
    3. **Extract** -- write the files, recording `hash_after` for each as it
       lands.
    4. **Settle** -- rewrite the record with only what actually landed.

    Phases 2 and 4 are why the record is trustworthy. A single write at the end
    means a crash mid-extract leaves files in the game and no record of them, and
    `zaku fixes --applied` then reports a game nobody has written anything into.
    The provisional record is overwritten rather than appended to, so a partial
    run ends up claiming exactly the files that are there.
    """
    started = time.time()
    root = Path(game_dir)
    out = Outcome(game=str(root), fix_id=options.fix_id, title=options.title,
                  appid=options.appid)

    if not options.archive:
        out.state = FAILED_STATE
        out.reason = "no archive given; --from is required"
        return _finish(out, started)
    archive = Path(options.archive).expanduser()

    try:
        members = plan(root, archive)
    except Refused as exc:
        out.state = FAILED_STATE
        out.reason = str(exc)
        out.detail = "nothing was written"
        return _finish(out, started)

    for member in members:
        if member.action == "added":
            out.added += 1
        else:
            out.modified += 1

    if options.dry_run:
        out.state = DRY_RUN
        out.ok = True
        out.written = [m.relative_path for m in members]
        out.detail = (f"would write {len(members)} file(s): {out.added} added, "
                      f"{out.modified} replaced")
        return _finish(out, started)

    record = fixrecord.Record(appid=options.appid, fix_id=options.fix_id,
                              title=options.title, applied_at=fixrecord.now(),
                              source=str(archive))
    record.files = [fixrecord.Entry(relative_path=m.relative_path,
                                    action=m.action, hash_after="")
                    for m in members]

    # Phase 2. Nothing on disk has changed yet, so failing here costs nothing.
    try:
        out.record = str(fixrecord.write(root, record))
    except (OSError, safepath.Outside) as exc:
        out.state = FAILED_STATE
        out.reason = f"could not write the fix record, so nothing was applied: {exc}"
        out.detail = "nothing was written"
        return _finish(out, started)

    # Phase 3. The same `Member` objects the record was built from, so each entry
    # is written from the archive member it was planned against.
    landed: list[fixrecord.Entry] = []
    failed = 0
    with zipfile.ZipFile(archive) as zf:
        for member, entry in zip(members, record.files):
            try:
                target = member.target
                assert target is not None  # plan() sets it or raises
                target.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(member.info) as src, target.open("wb") as dst:
                    while True:
                        chunk = src.read(1 << 20)
                        if not chunk:
                            break
                        dst.write(chunk)
                entry.hash_after = fixjournal.hash_file(target)
                landed.append(entry)
                out.written.append(entry.relative_path)
            except (OSError, ValueError, zipfile.BadZipFile) as exc:
                # The entry stays out of `landed`, so the settled record will not
                # claim a file that is not there. Counted and named rather than
                # swallowed, because a silently dropped file is a game that will
                # not start for a reason nobody was told.
                failed += 1
                log.warn(f"{member.relative_path}: {exc}")

    # Phase 4.
    record.files = landed
    try:
        fixrecord.write(root, record)
    except (OSError, safepath.Outside) as exc:
        # The provisional record stands: it over-claims, which is the safe
        # direction, since every entry it names really was attempted.
        log.warn(f"could not settle the fix record ({exc}); the provisional one "
                 f"stands and over-claims {len(record.files)} file(s)")

    if failed:
        out.state = FAILED_STATE
        out.detail = f"{len(out.written)} of {len(members)} file(s) written"
        out.reason = (f"{failed} file(s) could not be written and are named in "
                      f"the log above; the record lists only the "
                      f"{len(out.written)} that are there")
    else:
        out.state = APPLIED
        out.ok = True
        out.detail = (f"wrote {len(out.written)} file(s) into {root.name}: "
                      f"{out.added} added, {out.modified} replaced")
    return _finish(out, started)


def _finish(out: Outcome, started: float) -> Outcome:
    out.seconds = time.time() - started
    return out


def apply_zip(game_dir: Path | str, archive: Path | str, fix_id: str,
              *, title: str = "", appid: int = 0,
              dry_run: bool = False) -> Outcome:
    """The whole call in one line, for a caller that has no options to tune."""
    return apply(game_dir, Options(archive=str(archive), fix_id=fix_id,
                                   title=title, appid=appid, dry_run=dry_run))


def from_download(game_dir: Path | str, fix: gamefixes.Fix, appid: int,
                  *, dest: Path | str = "", token: str = "") -> Outcome:
    """Fetch a fix's zip and apply it. The one path that needs a token.

    Separate from `apply_zip` so that every other caller -- including every
    check -- is offline, and so the refusal for a missing token comes from
    `gamefixes.download` with the whole reason attached rather than from here.
    """
    target = Path(dest).expanduser() if dest else Path(game_dir).parent / \
        fix.filename(gamefixes.SLOT_FIX)
    try:
        gamefixes.download(fix.id, gamefixes.SLOT_FIX, target, token=token)
    except gamefixes.Unreachable as exc:
        out = Outcome(game=str(game_dir), fix_id=fix.id, title=fix.title,
                      appid=appid, state=FAILED_STATE)
        out.reason = str(exc)
        return out
    return apply_zip(game_dir, target, fix.id, title=fix.title, appid=appid)


def summarise(outcomes: list[Outcome]) -> str:
    """The batch line, from the same vocabulary `fix.summarise` uses."""
    done = [o for o in outcomes if o.state == APPLIED]
    failed = [o for o in outcomes if o.state == FAILED_STATE]
    dry = [o for o in outcomes if o.state == DRY_RUN]
    lines = [f"{len(done)} applied, {len(failed)} failed, {len(dry)} dry "
             f"of {len(outcomes)}"]
    for out in failed:
        lines.append(f"  {Path(out.game).name}: {out.reason or out.detail}")
    return "\n".join(lines)
