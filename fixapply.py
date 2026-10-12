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
    # Apply a fix that ships its own Steam API over a game `zaku fix` has already
    # patched. Off by default because the combination produces a game with two
    # Steam API implementations in one process, which is a crash with no message
    # -- see `_conflict`, where this was found. On means "I know, and I want it".
    force: bool = False
    # The lua whose pinned manifest this fix was built against. Optional: when
    # empty, `build_mismatch` looks beside the archive and in the game directory.
    # See that function for why comparing the two is the check this tool needed.
    for_lua: str = ""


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


# The DLL names a fix uses to supply its own Steam API, matched case-insensitively
# against the *last path component*, so `Retail/steam_api64.dll` and
# `steam_api.dll` both count and a file merely named in a directory called
# `steam_api64` does not.
STEAM_API_NAMES = frozenset({"steam_api64.dll", "steam_api.dll",
                             "steamclient64.dll", "steamclient.dll"})


def steam_api_members(members: Sequence[Member]) -> list[str]:
    """Which of a fix's files are a Steam API implementation, if any."""
    found: list[str] = []
    for member in members:
        name = Path(member.relative_path).name.lower()
        if name in STEAM_API_NAMES:
            found.append(member.relative_path)
    return found


def _deployed_steam_stack(root: Path, api_member: str) -> list[str]:
    """What `zaku fix` put here that would fight a fix's own Steam API.

    `zaku fix` deploys more than one Steam DLL. `gbe_fork` replaces
    `steam_api64.dll`, and the coldloader-proxy path adds `coldloader.dll`, an
    emulated `steamclient64.dll`, and a `winmm.dll`/`version.dll` proxy that
    loads the loader. A fix that ships its own `steam_api64.dll` overwrites
    **only that one file**. The emulated client, the loader and the proxy are
    separate files the fix does not contain, so they survive -- and the process
    ends up with two implementations of the same API.

    **Only `coldloader.dll` and `steamclient64.dll` count, and the proxy's own
    name deliberately does not.** The first version of this checked `winmm.dll`
    and `version.dll` too, and refused app 3768760 for a *game-supplied*
    `winmm.dll` on a folder `zaku fix` had never touched -- that game ships its
    own, dated months before anything here ran. A refusal that fires on a clean
    game is worse than no refusal: the operator learns to pass `--force`, and
    then it never fires at all.

    What is left are two names this repo vendors (`engines.LOADER_NAME` is
    `coldloader.dll`, and the emulated client beside it is `steamclient64.dll`),
    so their presence means *this* tool put them there.

    Looked for in the directory the fix's own API DLL is landing in, because
    that is the same directory the game's Steam DLLs are in and therefore the
    same one ours would have been deployed into.
    """
    folder = (root / api_member).parent
    present: list[str] = []
    for name in ("steamclient64.dll", "steamclient.dll", "coldloader.dll"):
        if (folder / name).is_file():
            present.append(name)
    return present


def _conflict(root: Path, members: Sequence[Member]) -> str:
    """Why this fix must not be applied over a patched game, or "".

    Found on app 3768760, where the sequence was correct as documented and the
    game still would not start. `zaku fix` ran first, as instructed, and deployed
    gbe_fork plus the coldloader proxy, our loader and an emulated
    `steamclient64.dll` into `Retail/`. The fix was applied second and replaced
    `Retail/steam_api64.dll` -- which is all `cmd_fixapply`'s docstring claims it
    does, and which is the part that is true. The other files are not in the fix
    and so are untouched. Result: the game loaded a crack's `steam_api64.dll`
    *and* our coldloader pulled an emulated `steamclient64.dll` into the same
    process, and it crashed on launch with nothing in any log.

    "The fix wins" was right about the one file and wrong about the stack. This
    is the check that says so before anything is written, while it is still free
    to refuse.
    """
    api = steam_api_members(members)
    if not api:
        return ""
    # Every API member is checked, not just the first: a fix carrying both a
    # 64-bit and a 32-bit DLL lands in two directories, and either may sit
    # beside a deployed stack.
    deployed: list[str] = []
    for member in api:
        for name in _deployed_steam_stack(root, member):
            if name not in deployed:
                deployed.append(name)
    if not deployed:
        return ""
    return (
        f"this fix supplies its own Steam API ({', '.join(api)}), and `zaku fix` "
        f"has already deployed another one here ({', '.join(deployed)}). The fix "
        f"would replace steam_api64.dll but the emulated client and the "
        f"coldloader would both survive -- two Steam API implementations in one "
        f"process, which is how app 3768760 crashed on launch with nothing in "
        f"any log. Run `zaku fix --restore {root}` first, then apply this fix on "
        f"its own; it needs no emulator, because it is one."
    )


def _folder_manifests(game_dir: Path | str) -> list[int]:
    """The depot manifests this folder holds, per its own build record.

    Empty when the folder has no `Zakuinfo.txt` -- a game this tool never
    downloaded, or one downloaded before the record existed. That is "not known"
    and the record says so, rather than claiming a build it cannot name.

    Never raises: this runs inside `apply`, and a fix that is about to be
    written must not be lost to an unreadable record beside it.
    """
    try:
        import buildinfo
        return [manifest for _depot, manifest
                in buildinfo.find_depots(buildinfo.read(game_dir))]
    except Exception:                      # noqa: BLE001 - never fatal here
        return []


def build_mismatch(archive: Path | str, game_dir: Path | str,
                   for_lua: Path | str = "") -> str:
    """Why this fix and this folder disagree about the build, or "".

    **A lua.tools fix ships its build with it, and the two halves have to agree.**
    The fix carries two slots, and the first is a lua pinning the exact depot
    manifests the fix was cut against -- LuaTools installs it at
    `config/stplug-in/<appid>.lua` and its own fix description tells you to put
    it there. The second is the zip being applied here. Applying the second
    without honouring the first is how app 3768760 crashed: the crack is built
    for manifest `7322178669849310269`, a freshly generated download package
    pinned `88787727931606958`, and the game died with `0xc0000005` at a fixed
    offset inside the exe's own image -- the same offset on every launch, and the
    same with and without anything else deployed alongside it.

    Nothing in the tool compared the two numbers. Both were known the whole time:
    the folder's build is in its `Zakuinfo.txt`, and the fix's is in the lua.

    **Where the lua comes from:** the `for_lua` path, then a `<appid>.lua` beside
    the archive, then any `*.lua` in the game directory. Deliberately those and
    no search -- a lua turned up by globbing a 53 GiB tree is a file somebody put
    there, and this is a check, not a discovery.

    **No lua found is not a mismatch.** Half the ecosystem has no manifest slot at
    all, Ryuu included, and refusing every fix that ships without one would make
    this check useless rather than careful. Same when the folder has no
    `Zakuinfo.txt`: nothing to compare against is not disagreement.

    Returns a printable reason, or "". Never raises.
    """
    import buildinfo
    import luatools

    game = Path(game_dir).expanduser()
    try:
        record = buildinfo.read(game)
    except Exception:                      # noqa: BLE001 - never fatal here
        record = None
    pinned = buildinfo.find_depots(record)
    if not pinned:
        return ""
    ours = {manifest for _depot, manifest in pinned}

    names = [f"{record.appid}.lua"] if record is not None else []
    archive_path = Path(archive).expanduser()
    candidates: list[Path] = []
    if for_lua:
        candidates.append(Path(for_lua).expanduser())
    candidates += [archive_path.parent / n for n in names]
    candidates += [game / n for n in names]
    candidates += sorted(game.glob("*.lua"))

    for candidate in candidates:
        if not candidate.is_file():
            continue
        try:
            plan = luatools.read_lua(candidate)
        except (OSError, ValueError):
            continue
        if not plan.depots:
            continue
        theirs = set(plan.depots.values())
        if ours <= theirs:
            # Every manifest this folder holds is one the fix's lua names. A lua
            # naming more depots than the folder has is a superset, not a
            # disagreement -- DLC depots nobody downloaded.
            return ""
        return (
            f"this fix's lua ({candidate}) pins "
            + ", ".join(f"depot {d} manifest {m}"
                        for d, m in sorted(plan.depots.items()))
            + ", and this folder holds "
            + ", ".join(f"depot {d} manifest {m}" for d, m in pinned)
            + ". The fix is built for the build its lua names, so applying it "
              "here is what crashed app 3768760. Download that build first -- "
              f"`zaku luatools \"{candidate}\"` -- or pass --force to apply it "
              "anyway."
        )
    return ""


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

    # Phase 1.5: refuse the arrangement that crashes the game, while refusing is
    # still free. `--force` is the operator saying they know; the message names
    # the restore command rather than only describing the problem, because a
    # refusal nobody can act on is a refusal they will work around by deleting
    # things.
    clash = "" if options.force else _conflict(root, members)
    if clash:
        out.state = FAILED_STATE
        out.reason = clash
        out.detail = "nothing was written"
        return _finish(out, started)

    # And the build check, which is the one that would have caught app 3768760.
    # Same phase and same reasoning: refusing is free until something is written.
    if not options.force and options.archive:
        wrong_build = build_mismatch(options.archive, root, options.for_lua)
        if wrong_build:
            out.state = FAILED_STATE
            out.reason = wrong_build
            out.detail = "nothing was written"
            return _finish(out, started)

    if options.dry_run:
        out.state = DRY_RUN
        out.ok = True
        out.written = [m.relative_path for m in members]
        out.detail = (f"would write {len(members)} file(s): {out.added} added, "
                      f"{out.modified} replaced")
        return _finish(out, started)

    record = fixrecord.Record(appid=options.appid, fix_id=options.fix_id,
                              title=options.title, applied_at=fixrecord.now(),
                              source=str(archive),
                              # **Which build this went onto**, read out of the
                              # folder's own build record. A fix is built for one
                              # build, so this is what makes a stale application
                              # visible later instead of only at launch time.
                              manifests=_folder_manifests(root))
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

    # The machine's history, not the folder's. The folder already has the fix
    # record above, which is what `--restore` and `zaku fix` read; this is the
    # cross-folder answer to "what have I done to this game", and it is what a UI
    # lists. A no-op for a folder this tool never fetched, which is the ordinary
    # case for a game somebody copied in by hand.
    _note_history(root, out, options.fix_id, options.appid)
    return _finish(out, started)


def _note_history(root: Path, out: Outcome, fix_id: str, appid: int) -> None:
    """Append this fix to the machine's build history, if the app is in it.

    Imported inside the function because `library` and `fixapply` would otherwise
    be imported for each other. Never fatal: a history that cannot be appended
    must not turn an applied fix into a failed one, and the folder's own record
    has already been written either way.

    A no-op for a folder this tool never fetched, which is the ordinary case for
    a game somebody copied in by hand: the history records fetches, and inventing
    one for a fetch that did not happen would make the file a list of folders
    rather than a list of what this machine downloaded.
    """
    try:
        import library
        resolved = int(appid or 0)
        if not resolved:
            import goldberg
            resolved = int(goldberg.appid_of(root) or 0)
        if not resolved:
            return
        library.note_fix(resolved, fix_id=fix_id, state=out.state,
                         detail=out.detail)
    except Exception as exc:                             # noqa: BLE001
        log.warn(f"could not note the fix in the build history: "
                 f"{type(exc).__name__}: {exc}")


def _finish(out: Outcome, started: float) -> Outcome:
    out.seconds = time.time() - started
    return out


def apply_zip(game_dir: Path | str, archive: Path | str, fix_id: str,
              *, title: str = "", appid: int = 0,
              dry_run: bool = False, for_lua: str = "") -> Outcome:
    """The whole call in one line, for a caller that has no options to tune."""
    return apply(game_dir, Options(archive=str(archive), fix_id=fix_id,
                                   title=title, appid=appid, dry_run=dry_run,
                                   for_lua=for_lua))


def manifest_slot_name(fix: gamefixes.Fix) -> str:
    """The lua's filename, guaranteed to end `.lua`.

    `Fix.filename`'s fallback for the manifest slot is `<appid>.zip`, because
    that is what LuaTools' own client writes the download to. **Here the file has
    to be a lua**, because the whole point of it is to be parsed for the manifest
    it pins -- so a name that does not end `.lua` is replaced rather than kept.

    A manifest slot served as `3768760.lua` is the normal case and is used as
    given; only a nameless listing falls through to the substitution.
    """
    name = fix.filename(gamefixes.SLOT_MANIFEST)
    if name.lower().endswith(".lua"):
        return name
    app = fix.appid or "unknown"
    return name[:-4] + ".lua" if name.lower().endswith(".zip") else f"{app}.lua"


def from_download(game_dir: Path | str, fix: gamefixes.Fix, appid: int,
                  *, dest: Path | str = "", token: str = "",
                  lua_dest: Path | str = "", for_lua: str = "") -> Outcome:
    """Fetch a fix's lua **and** its zip, and apply it. Needs a token.

    **The lua slot is fetched, not just the zip, and that is the whole point.**
    It used to download `SLOT_FIX` alone and apply it, which is how
    `zaku batch --fix --game-fixes` would take a title whose newest fix is older
    than the current build, drop the fix onto the current build, and report
    success -- the identical crash `build_mismatch` exists to refuse, arriving
    through a command the guard could not see, because a downloaded archive sits
    in a temp directory with no lua beside it and none in the game folder.

    So: fetch the manifest slot if the fix has one, keep it next to the archive,
    and hand it to `apply` as `for_lua`. **A fix with no manifest slot is not
    refused** -- Ryuu has none, and refusing would make this path unusable for
    half the ecosystem; there is simply nothing to check against.

    **A fix that has one, and cannot be fetched, is refused.** This used to log
    a note and carry on, on the reasoning that an unchecked apply is better than
    none. It is not: an unchecked apply is the exact crash this function exists
    to prevent, reached again through the one command that had no guard on it.
    The distinction that matters is already computed and is the one that carries
    meaning -- a fix with no manifest slot was never checkable and is not made
    worse by saying so, while a fix with one that could not be retrieved is
    exactly the case where proceeding is guessing.

    Separate from `apply_zip` so that every other caller -- including every
    check -- is offline, and so the refusal for a missing token comes from
    `gamefixes.download` with the whole reason attached rather than from here.
    """
    target = Path(dest).expanduser() if dest else Path(game_dir).parent / \
        fix.filename(gamefixes.SLOT_FIX)
    lua_path = ""
    if for_lua:
        lua_path = str(for_lua)
    elif fix.has_slot(gamefixes.SLOT_MANIFEST):
        where = Path(lua_dest).expanduser() if lua_dest else target.parent
        lua_file = where / manifest_slot_name(fix)
        try:
            gamefixes.download(fix.id, gamefixes.SLOT_MANIFEST, lua_file,
                               token=token)
            lua_path = str(lua_file)
        except gamefixes.Unreachable as exc:
            out = Outcome(game=str(game_dir), fix_id=fix.id, title=fix.title,
                          appid=appid, state=FAILED_STATE)
            out.reason = (
                f"this fix pins a build ({fix.manifest_filename}), and the lua "
                f"saying which one could not be fetched ({exc}); applying it "
                f"without checking the build it was made for is the crash the "
                f"check exists to prevent, so it is not applied")
            return out

    try:
        gamefixes.download(fix.id, gamefixes.SLOT_FIX, target, token=token)
    except gamefixes.Unreachable as exc:
        out = Outcome(game=str(game_dir), fix_id=fix.id, title=fix.title,
                      appid=appid, state=FAILED_STATE)
        out.reason = str(exc)
        return out
    return apply_zip(game_dir, target, fix.id, title=fix.title, appid=appid,
                     for_lua=lua_path)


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
