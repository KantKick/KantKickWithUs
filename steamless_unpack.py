"""Removing Valve's SteamStub packing from an executable.

SteamStub is the wrapper Valve's Steamworks DRM tool puts around the game
binary itself: a `.bind` section holds a stub that runs before the entry point,
verifies ownership through the live Steam client, and decrypts `.text` on the way
in. A game carrying one will not start without Steam running.

Steamless removes it. This module drives the vendored Steamless CLI to do that,
and -- the part that matters -- decides whether it actually worked.

    python steamless_unpack.py "<game dir>"
    python steamless_unpack.py "<game dir>" --dry-run

**Success is not "a new file appeared".** Steamless has two exit codes and every
plugin wraps its work in a catch-and-return-false, so "no plugin matched" and "a
plugin matched and then threw" are indistinguishable from the exit code and
nearly from the console text. The acceptance test here is therefore to re-run
`prep` on the unpacked binary and require that the SteamStub is *gone* --
`prep` reads the decoded header, not a byte pattern, so it is an independent
opinion rather than a restatement of what Steamless claimed.

**The output filename is `{filename}.unpacked.exe`, not `{stem}.unpacked.exe`.**
`BGI.exe` unpacks to `BGI.exe.unpacked.exe`. This is worth stating because the
obvious spelling is wrong, and getting it wrong is invisible: the unpack
succeeds, the expected file is not there, and the caller concludes Steamless
failed. The tool this was ported from makes exactly that mistake, which means
its unpack step never succeeds for any title.

Windows only, and it says so rather than failing obscurely. The upstream tool
also runs under `dotnet` on Linux .NET 9 or `wine`, and those branches are not
ported here rather than stubbed into something that has never been run. The check
is inherited from `engines.steamless_runnable`, which refuses a non-Windows host
with a sentence naming the reason -- without it the exec fails from inside the
subprocess module with "not a valid Win32 application", several frames away from
anything the operator can act on.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import engines
import fixjournal
import log
import prep
import safepath

BACKUP_SUFFIX = ".steamstub.bak"

# Steamless writes beside its input, so this is relative to the executable.
OUTPUT_SUFFIX = ".unpacked.exe"

TIMEOUT = 180

# The flag set Steamless documents. `--realign` and `--recalcchecksum` rebuild
# section alignment and the PE checksum after `.text` is decrypted in place;
# `--exp` enables variants that have not been promoted to the main code path,
# which is what a 3.1 build on an older kit needs.
FLAGS = ("--exp", "--realign", "--recalcchecksum")

_CREATE_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0


class Result:
    def __init__(self, ok: bool, message: str, *, changed: list[str] | None = None,
                 declined: bool = False):
        self.ok = ok
        self.message = message
        self.changed = changed or []
        # **`ok` is false and this is still not a failure.**
        #
        # "This binary is not SteamStub-packed" and "I tried to unpack it and it
        # went wrong" are different answers, and returning `False` for both is what
        # stops `zaku fix` running Steamless on an arbitrary set of executables: a
        # game with thirty of them would come back with thirty problems, which is
        # a failure of the tool rather than of the game, and a queue over a whole
        # library would report every title as broken.
        #
        # So the gate inside `unpack` is its own answer, and a caller iterating over
        # executables counts declines separately from failures. RUNEAutoCracker
        # arrives at the same shape by a different route: it moves the executable
        # back and `continue`s when Steamless writes no file, with no distinction
        # drawn at all.
        self.declined = declined

    def __bool__(self) -> bool:
        return self.ok

    def __str__(self) -> str:
        return self.message


def not_packed(target: Path, report: prep.ExeReport) -> Result:
    """`Result` for an executable that is not SteamStub-packed.

    One place, so the wording and the `declined` flag cannot drift apart -- and
    they did drift once already, which is why this is not a literal at the call
    site. The `.bind` clause is kept because a binary carrying one that is *not*
    SteamStub is the one case where "not packed" is a surprising thing to be told,
    and a surprising answer is worth its evidence.
    """
    detail = (f" ({report.bind_size:,}-byte .bind section, but "
              f"{report.variant_why})") if report.bind else ""
    return Result(False,
                  f"{target.name} is not SteamStub-packed as far as prep can "
                  f"tell{detail}",
                  declined=True)


def output_path(exe: Path) -> Path:
    """Where Steamless writes the unpacked binary for `exe`.

    `{name}.unpacked.exe` -- the whole filename, extension included. Steamless
    appends to the name rather than replacing the stem.
    """
    return exe.with_name(exe.name + OUTPUT_SUFFIX)


def local_path(root: Path | str, entry: str) -> Path:
    """A journal entry as a path on the running platform.

    `fixjournal` writes entries with forward slashes on every platform, so they
    have to be converted before they name a file. This hardcoded `"\\"` until
    recently, which is right on Windows and wrong everywhere else: on a POSIX host
    `steam_settings/configs.app.ini` became a filename containing a backslash, it
    never existed, and `restore`'s `if not path.exists(): continue` swallowed it --
    so the entry was silently not restored. `os.sep` is what `goldberg.restore`
    already used, and the two have to agree.

    Named rather than inlined because a conversion this easy gets inlined twice
    and diverges, which is exactly how it went wrong here.
    """
    return Path(root) / entry.replace("/", os.sep)


def _run(argv: list[str], cwd: Path) -> subprocess.CompletedProcess:
    """Run Steamless with no console window of its own.

    `creationflags` rather than `startupinfo`: it is one named argument, so it
    cannot be splatted in as a bare int, and building a STARTUPINFO just to hide
    a window is more code than the problem deserves.
    """
    return subprocess.run(argv, capture_output=True, text=True, timeout=TIMEOUT,
                          cwd=str(cwd), creationflags=_CREATE_NO_WINDOW)


def unpack(exe: Path | str, *, engine: Path | str = "", emit=log.note) -> Result:
    """Unpack one SteamStub executable in place, keeping a backup.

    Returns a failure without touching anything unless the unpacked binary is
    independently confirmed clean, so a Steamless run that produces garbage
    leaves the game exactly as it was.

    A write that lands outside the executable's own directory comes back as a
    refusal, for the same reason `goldberg` refuses one: the boundary is in
    `safepath` and raising is how it stays in one place.
    """
    try:
        return _unpack(exe, engine=engine, emit=emit)
    except safepath.Outside as exc:
        return Result(False, str(exc))


def _unpack(exe: Path | str, *, engine: Path | str = "", emit=log.note) -> Result:
    target = Path(exe)
    if not target.is_file():
        return Result(False, f"{target} is not a file")

    engine_dir = Path(engine) if engine else engines.steamless_dir()
    problem = engines.steamless_ready(engine_dir)
    if problem is not None:
        return Result(False, problem.explain())
    cli = engine_dir / "Steamless.CLI.exe"
    if not cli.is_file():
        return Result(False, f"{cli} is missing")

    # Gate on our own detection rather than trusting Steamless to decline. Not
    # only does it cost nothing, it is the only way to tell "nothing to do here"
    # apart from "tried all eight plugins and every one failed".
    before = prep.scan_exe(target)
    if not before.needs_steamless:
        return not_packed(target, before)

    produced = output_path(target)
    if produced.exists():
        # A leftover from an interrupted run would be mistaken for this run's
        # output. Removing it first is what makes "did Steamless write a file"
        # mean something.
        emit(f"removing stale {produced.name} from an earlier run")
        safepath.remove(target.parent, produced)

    argv = [str(cli), *FLAGS, str(target)]
    emit("running " + " ".join(argv))
    try:
        done = _run(argv, engine_dir)
    except subprocess.TimeoutExpired:
        return Result(False, f"Steamless did not finish within {TIMEOUT}s")
    except OSError as exc:
        return Result(False, f"could not run {cli}: {exc}")

    if not produced.is_file():
        detail = (done.stdout or done.stderr or "").strip().splitlines()
        tail = detail[-1] if detail else "no output"
        return Result(False,
                      f"Steamless produced no {produced.name} (exit "
                      f"{done.returncode}): {tail}")

    # The independent check. `prep` decodes the SteamStub header; if the header
    # is gone, so is the packing.
    after = prep.scan_exe(produced)
    if after.needs_steamless:
        return Result(False,
                      f"Steamless wrote {produced.name} but prep still reads a "
                      f"SteamStub in it ({after.variant_why}); leaving "
                      f"{target.name} untouched")

    # What `prep` found, in words. This used to read
    # `after.verdict if hasattr(after, 'verdict') else 'clean'` -- `ExeReport` has
    # no `verdict` (only `Scan` does), so the guard always took the else branch and
    # this line reported "clean" no matter what had been detected. A success
    # message should not assert something nobody measured.
    if after.needs_nothing:
        state = "clean"
    elif after.api_dlls:
        state = "importing " + ", ".join(after.api_dlls)
    elif after.client_dlls:
        state = "importing " + ", ".join(after.client_dlls)
    else:
        state = after.error or (f"a {after.bind_size:,}-byte .bind section that is "
                                f"not SteamStub")
    emit(f"verified: prep now reports {produced.name} as {state}")

    backup = target.with_name(target.name + BACKUP_SUFFIX)
    if backup.exists():
        emit(f"backup already present for {target.name}, keeping it")
    else:
        safepath.copy(target, target.parent, backup)
        emit(f"backed up {target.name} -> {backup.name}")

    try:
        # The destination checked before the move. `produced` is Steamless's own
        # output and lands beside the executable it replaces, so this is the only
        # thing that overwrites the binary the game will execute.
        safepath.require(target.parent, target, what="the executable being replaced")
        shutil.move(str(produced), str(target))
    except OSError as exc:
        if exc.errno in (13, 32):        # EACCES / sharing violation
            return Result(False,
                          f"could not replace {target.name}, which is probably "
                          f"running. Close the game and run this again -- the "
                          f"backup at {backup.name} is intact.")
        return Result(False, f"could not replace {target}: {exc}")

    fixjournal.record(target.parent, created=[f"{target.name}{BACKUP_SUFFIX}"],
                      steamstub={"file": target.name, "before": before.variant,
                                 "after": "none", "engine": str(engine_dir),
                                 "backup_suffix": BACKUP_SUFFIX})
    fixjournal.note_replacement(target.parent, target.name,
                                f"{target.name}{BACKUP_SUFFIX}")

    # **This used to append** "The unpacked binary imports no steam_api DLL, so no
    # API emulator is needed -- the unpack is the whole fix." It was false by
    # construction the moment `fix` stopped needing permission: the emulator is
    # deployed whether or not anything imports it, so a run that unpacks and then
    # emulates is the *normal* outcome and the sentence contradicted it. And it
    # was wrong before that too, for the reason `03ea88f` exists -- a Mono game
    # using Steamworks.NET imports no `steam_api` DLL and still needs one, because
    # the import is in a P/Invoke table rather than a PE import table.
    #
    # So it is gone rather than reworded. There is no version of "nothing else is
    # needed" that `fix` can assert from inside an unpack, because whether anything
    # else is needed is not a question this function has an answer to.
    return Result(True, f"unpacked {target.name} (was SteamStub "
                        f"{before.variant}, now clean)",
                  changed=[target.name])


def unpack_directory(game_dir: Path | str, *, engine: Path | str = "",
                     emit=log.note) -> list[Result]:
    """Try every executable under a game directory. Not only the packed ones.

    **This used to iterate `report.packed`**, which made detection load-bearing for
    *discovery* -- so a detection blind spot became an unpacked-nothing game rather
    than a loud failure. The same shape as the one `ee87555` fixed for the API
    DLL, arriving in the other half of the module.

    Walking everything is affordable because `unpack` declines cheaply: it reads
    the PE header and returns before spawning anything, so an executable that is
    not packed costs one `prep.scan_exe` and no subprocess. What is *not*
    affordable is a Steamless run per executable per game in a library sweep,
    which is the real reason to keep the gate inside `unpack` rather than remove
    it.

    A game with no packed executable at all yields one decline rather than an
    error, which is the answer it is.
    """
    root = Path(game_dir)
    report = prep.scan(root)
    if not report.exes:
        return [Result(False,
                       f"no readable executable under {root}, so there is "
                       f"nothing to try", declined=True)]
    return [unpack(entry.path, engine=engine, emit=emit) for entry in report.exes]


def restore(game_dir: Path | str, *, emit=log.note) -> Result:
    """Put back everything this tool replaced in `game_dir`.

    Reads the shared journal rather than scanning for `*.steamstub.bak`, so a
    backup this tool did not write is never restored, and a file the game shipped
    is never deleted. Entries with no matching backup are reported rather than
    skipped silently -- a journal claiming a replacement whose backup has gone is
    a directory that cannot be put back, and that needs saying out loud.
    """
    root = Path(game_dir)
    journal = fixjournal.read(root)
    if not journal:
        return Result(False,
                      f"no journal in {root}, so there is nothing of ours to "
                      f"undo. Files this tool did not write are not touched.")

    created = journal.get("created") or []
    pairs = fixjournal.replacements(root)

    undone: list[str] = []
    problems: list[str] = []
    for name, backup_name in pairs:
        guess = backup_name or (name + BACKUP_SUFFIX)
        try:
            target = safepath.require(root, name, what=f"the restored {name}")
            backup = safepath.require(root, guess,
                                      what=f"the backup for {name}")
        except safepath.Outside as exc:
            problems.append(str(exc))
            continue
        if not backup.is_file():
            problems.append(f"{name}: backup {guess} is missing")
            continue
        try:
            safepath.copy(backup, root, target)
            undone.append(name)
        except OSError as exc:
            problems.append(f"{name}: {exc}")

    for entry in created:
        path = local_path(root, entry)
        try:
            if safepath.remove(root, path):
                undone.append(entry)
        except safepath.Outside as exc:
            problems.append(str(exc))
        except OSError as exc:
            problems.append(f"{entry}: {exc}")

    # The journal goes last, and only when nothing failed. While it is present a
    # restore can be retried; removing it first would make an interrupted undo
    # unrecoverable, because the evidence of what was changed would be gone.
    if not problems:
        fixjournal.forget(root)

    for note in problems:
        emit(f"  ! {note}")
    message = (f"restored {len(undone)} path(s)" if not problems
               else f"restored {len(undone)} path(s), {len(problems)} problem(s)")
    return Result(not problems, message, changed=undone)


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(
        description="Remove SteamStub packing from a game's executables.")
    parser.add_argument("game", help="the game's directory, or one .exe")
    parser.add_argument("--dry-run", action="store_true",
                        help="say what would be done and stop")
    parser.add_argument("--restore", action="store_true",
                        help="undo a previous unpack")
    parser.add_argument("--engine-dir", default="", metavar="PATH",
                        help="where Steamless lives (default: vendor/steamless, "
                             "or $ZAKU_STEAMLESS_DIR)")
    args = parser.parse_args(argv)

    report = prep.scan(args.game)
    log.say(report.describe())

    if args.restore:
        result = restore(args.game, emit=log.note)
        log.say(result.message)
        return 0 if result else 2

    if not report.packed:
        return 0 if report.verdict == "nothing" else 1

    if args.dry_run:
        for entry in report.packed:
            log.say(f"  would unpack {entry.path.name} "
                    f"(SteamStub {entry.variant}) via "
                    f"{engines.steamless_dir(args.engine_dir)}")
        return 0

    worst = 0
    for entry in report.packed:
        result = unpack(entry.path, engine=args.engine_dir)
        log.say(result.message)
        if not result:
            worst = 1
    return worst


if __name__ == "__main__":
    raise SystemExit(main())