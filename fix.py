"""Acting on what `prep` detected -- one game at a time.

`prep` answers a question and writes nothing. This module is the half that acts
on the answer, and it exists as a function with an `Options` and an `Outcome` for
one reason: **a future UI has to be able to call this**, and a function buried in
a `cmd_*` function in the CLI cannot be called by anything except the CLI.

So the shape here deliberately mirrors `fetch.py`, which is already the download
side's version of the same contract:

| | |
|---|---|
| `fetch.Options` / `fetch.Outcome` | download one app, report what happened |
| `fix.Options` / `fix.Outcome` | patch one game directory, report what happened |
| `fetch.run(appids, options)` | drive `fetch.run_one` over a list |
| `fix.many(dirs, options)` | drive `fix.game` over a list |

`cmd_fix` is a thin wrapper over `fix.game`, and the queue is a thin wrapper over
`fix.many`. Neither contains logic that is not here, which is what makes a UI
possible without a rewrite rather than a re-implementation.

**The order of operations is not arbitrary.** Unpacking happens before the API
emulator, and the game is re-detected in between, because a SteamStub hides its
imports: what the game will turn out to need is not knowable until the packing is
gone. Asking the question after unpacking instead of before is the whole reason
for the two-stage shape, and guessing would repeat the mistake that produced a
confident wrong answer about `BGI.exe` in this repository's history.

**A failure at any stage leaves the game directory alone.** Every stage either
succeeds and records itself in the journal, or refuses and changes nothing.
There is no partial state to clean up, and `--restore` remains valid afterwards.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import engines
import fixjournal
import goldberg
import log
import prep
import steamless_unpack

# Exit codes, matching `fetch` so a caller can treat both the same way. These
# are the CLI's; a UI reads `Outcome` instead and does not need them.
OK = 0
FAILED = 2
NOTHING_TO_DO = 3

# The states an Outcome can end in. `nothing` is a success: the game does not
# need this tool. Keeping it distinct from `ok` is what lets a caller tell
# "patched" from "already fine" without parsing a message.
PATCHED = "patched"
NOTHING = "nothing"
DRY_RUN = "would"
FAILED_STATE = "failed"


@dataclass
class Options:
    """What to do, and with which engines.

    Every field is a decision the caller makes rather than one inferred from the
    game, because acting on a directory is not something to do by default. A UI
    presents these as the checkboxes they are.
    """

    api_emulator: bool = False
    steamless: bool = False
    restore: bool = False
    dry_run: bool = False
    gbe_dir: str = ""
    engine_dir: str = ""
    # Skipping the engine check keeps the output short for a queue. A missing
    # engine is still reported, just once, by the stage that needed it.
    check_engines: bool = True


@dataclass
class Outcome:
    """What happened to one game directory.

    `detail` and `reason` are separate for the same reason `fetch.Outcome` has
    them separate: one is what was *done*, the other is why it *stopped*, and
    reading a success message out of the error field gives an empty string for
    every game that worked.
    """

    game: str = ""
    state: str = NOTHING
    ok: bool = False
    detected: str = ""
    unpacked: list[str] = field(default_factory=list)
    emulated: list[str] = field(default_factory=list)
    journal: str = ""
    appid: int = 0
    seconds: float = 0.0
    detail: str = ""
    reason: str = ""
    log: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {"game": self.game, "state": self.state, "ok": self.ok,
                "detected": self.detected,
                "unpacked": list(self.unpacked),
                "emulated": list(self.emulated),
                "journal": self.journal, "appid": self.appid,
                "seconds": round(self.seconds, 1),
                "detail": self.detail, "reason": self.reason,
                "log": list(self.log)}


def join_and(items: list[str]) -> str:
    """`a`, `a and b`, `a, b and c` -- for a list of things a game needs."""
    if len(items) <= 1:
        return "".join(items)
    return ", ".join(items[:-1]) + " and " + items[-1]


def game(directory: Path | str, options: Options | None = None,
         *, emit=log.note) -> Outcome:
    """Detect, then act. Never raises for anything a game can do to us.

    `emit` takes a message because the caller may want them in a run log as well
    as on the terminal, and a patch whose history only exists on a screen is a
    patch nobody can reason about afterwards.
    """
    opts = options or Options()
    started = time.time()
    root = Path(directory)
    out = Outcome(game=str(root))

    def say(message: str) -> None:
        out.log.append(message)
        emit(message)

    def finish(state: str, ok: bool, detail: str = "", reason: str = "") -> Outcome:
        out.state = state
        out.ok = ok
        out.detail = detail
        out.reason = reason
        out.seconds = time.time() - started
        if out.journal or fixjournal.read(root):
            out.journal = str(fixjournal.path_for(root))
        out.appid = goldberg.appid_of(root)
        return out

    if not root.is_dir():
        return finish(FAILED_STATE, False, reason=f"{root} is not a directory")

    report = prep.scan(root)
    out.detected = report.verdict
    say(report.describe())

    # Restore runs before the "nothing to do" early return, and has to. A
    # successful patch is exactly the state where detection says nothing is
    # needed -- that is what success looks like -- so returning there first would
    # make `--restore` unreachable for a game that had been patched, which is the
    # only situation in which anybody runs it.
    if opts.restore:
        result = goldberg.restore(root, emit=emit)
        say(result.message)
        return finish(PATCHED if result else FAILED_STATE, bool(result),
                      detail=result.message,
                      reason="" if result else result.message)

    if report.verdict == "nothing":
        say("Nothing to do. If this game still will not start, the problem is "
            "not a Steamworks API or SteamStub.")
        return finish(NOTHING, True, detail="nothing needed")

    # No readable executable is not "nothing needed" and emphatically not "patched".
    # It means the directory given is not a game directory, and in a queue that is
    # almost always a mistyped path -- so it is reported as a failure rather than
    # a success, because a success here hides a bad entry in the list. `prep`
    # already refuses to call an empty scan clean; this keeps the same answer.
    if not report.exes:
        say("")
        say(f"No executable could be read in {root}, so there is nothing here to "
            f"patch. If that is a game, its executable is probably in a "
            f"subdirectory.")
        return finish(FAILED_STATE, False,
                      reason=f"no readable executable in {root}")

    missing = _unmet(report, opts)
    if missing:
        say("")
        say("This game needs " + join_and(missing) + ", which was not requested "
            "or is not implemented, so nothing was changed.")
        return finish(FAILED_STATE, False,
                      reason="needs " + join_and(missing))

    if opts.dry_run:
        for line in _plan(report, opts):
            say("  " + line)
        say("dry run: nothing was written.")
        return finish(DRY_RUN, True, detail=join_and(_verbs(report, opts)))

    if opts.check_engines:
        for line in engines.describe():
            say("  " + line)

    if report.packed:
        say("unpacking SteamStub")
        for entry in report.packed:
            result = steamless_unpack.unpack(entry.path,
                                            engine=opts.engine_dir, emit=emit)
            say(result.message)
            if not result:
                return finish(FAILED_STATE, False,
                              detail=join_and(out.unpacked) or "unpack failed",
                              reason=result.message)
            out.unpacked.append(entry.path.name)

        # Re-detect: the answer can only change now, because a SteamStub hid the
        # imports this question is about.
        say("re-detecting")
        report = prep.scan(root)
        out.detected = report.verdict
        say(report.describe())
        if report.packed:
            say("Something is still SteamStub-packed after unpacking; stopping "
                "rather than patching around it.")
            return finish(FAILED_STATE, False,
                          detail=join_and(out.unpacked),
                          reason="still SteamStub-packed after unpacking")
        missing = _unmet(report, opts)
        if missing:
            say("")
            say("The unpacked game needs " + join_and(missing) +
                ". Nothing further was changed.")
            return finish(FAILED_STATE, False,
                          detail=join_and(out.unpacked),
                          reason="unpacked game needs " + join_and(missing))

    if report.needs_api:
        say("applying gbe_fork")
        result = goldberg.apply(root, gbe=opts.gbe_dir, emit=emit)
        say(result.message)
        if not result:
            return finish(FAILED_STATE, False, detail=join_and(out.unpacked),
                          reason=result.message)
        out.emulated = list(result.changed)

    return finish(PATCHED, True,
                  detail=join_and(_done(out)) or "nothing to do",
                  )


def _done(out: Outcome) -> list[str]:
    """What was actually changed, in words, for the outcome's `detail`."""
    said = []
    if out.unpacked:
        said.append("unpacked " + join_and(out.unpacked))
    if out.emulated:
        said.append("emulated " + join_and(out.emulated))
    return said


def _verbs(report: prep.Scan, opts: Options) -> list[str]:
    return _plan(report, opts)


def _unmet(report: prep.Scan, opts: Options) -> list[str]:
    """What this game needs that was neither requested nor is implemented.

    Returned as phrases rather than applied, so the caller decides what to do
    with them. Both families are checked after an unpack as well as before, since
    the packing is what hid them.
    """
    missing = []
    if report.needs_api and not opts.api_emulator:
        missing.append("a Steamworks API emulator (--api-emulator)")
    if report.packed and not opts.steamless:
        missing.append("a SteamStub unpack (--steamless)")
    # Named rather than skipped. A game needing the emulated steamclient needs
    # *something* done, and quietly doing the half we can and returning success
    # is the most misleading result this could produce.
    if report.needs_client:
        missing.append("an emulated steamclient, which this tool detects but "
                       "does not deploy")
    return missing


def _plan(report: prep.Scan, opts: Options) -> list[str]:
    """What a run would do, line by line, for a dry run."""
    lines = []
    for entry in report.packed:
        lines.append(f"unpack {entry.path.name} (SteamStub {entry.variant}) via "
                     f"{engines.steamless_dir(opts.engine_dir)}")
    if report.needs_api:
        lines.append(f"replace steam_api DLL(s) with gbe_fork from "
                     f"{engines.gbe_dir(opts.gbe_dir)}")
        lines.append("write steam_settings/ and steam_interfaces.txt")
    return lines


def plan_for(report: prep.Scan, opts: Options | None = None) -> list[str]:
    """What `fix.game` would do about this game, as lines. Nothing is touched.

    Shared with `zaku scan` so the two cannot describe a game differently. A
    scan that says "run `zaku fix --api-emulator`" and a `fix` that then does
    something else is worse than either being silent, because the first one is
    read as a promise.
    """
    return _plan(report, opts or Options())


def suggested_command(directory: Path | str, report: prep.Scan) -> str:
    """The `zaku fix` invocation that would actually do something here.

    Only returned when there is one. A game needing nothing has no useful
    command to print, and a game needing something this tool cannot deploy has
    none either -- inventing one would be an instruction that cannot be followed.
    """
    if report.verdict in ("nothing", "no executables"):
        return ""
    if report.needs_client:
        return ""
    flags = []
    if report.packed:
        flags.append("--steamless")
    if report.needs_api:
        flags.append("--api-emulator")
    if not flags:
        return ""
    return f"zaku fix \"{directory}\" " + " ".join(flags)


def summarise(outcomes: list[Outcome]) -> int:
    """One exit code for a whole run: the most specific thing that went wrong."""
    if not outcomes:
        return NOTHING_TO_DO
    if all(o.ok for o in outcomes):
        return OK
    if any(o.ok for o in outcomes):
        return FAILED
    return FAILED


def many(directories: list[Path | str], options: Options | None = None, *,
         emit=log.note) -> list[Outcome]:
    """Fix several directories, one at a time.

    Sequential on purpose: `fix.many` is the honest single-threaded entry point,
    and the queue in `batch` is what adds concurrency. A loop here means a caller
    with no interest in a queue still gets a list of outcomes rather than having
    to learn the job machinery to avoid it.
    """
    opts = options or Options()
    return [game(d, opts, emit=emit) for d in directories]