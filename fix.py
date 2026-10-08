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

# Concurrency ceiling for `many`. Two, matching `batch`, because the expensive
# case -- Steamless -- starts a .NET process per executable rather than moving
# bytes, and there is no reason to assume more is better.
DEFAULT_PARALLEL = 2

# From `batch`, so the live table repaints at the same rate in both queues.
REDRAW_INTERVAL = 0.25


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
    # The app id, for a game whose install does not declare one. Read from the
    # lua package when the download and the patch happen together, or given as
    # `--appid`. Only used when the game ships no `steam_appid.txt` of its own,
    # because that file is what the emulator reads and it outranks this.
    appid: int = 0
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
    # Set when the emulator was deployed to a game that detection said nothing
    # about. The swap is sound and `ok` is true, but nothing established that
    # this game wants Steamworks, and a caller -- a queue, a UI -- has to be able
    # to tell that from a patch detection backed. Its own field, because folding
    # it into `detail` as prose leaves a summariser unable to see it, which is
    # the mistake `cd1800ef` fixed for a stopped run.
    unverified: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {"game": self.game, "state": self.state, "ok": self.ok,
                "detected": self.detected,
                "unpacked": list(self.unpacked),
                "emulated": list(self.emulated),
                "journal": self.journal, "appid": self.appid,
                "seconds": round(self.seconds, 1),
                "unverified": self.unverified,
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
        # What is in effect, not just what was on disk: a game that shipped no
        # `steam_appid.txt` and was given one reports that number here, so an
        # outcome never says appid 0 for a game that is not running as 0.
        out.appid = goldberg.appid_of(root) or int(opts.appid or 0)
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

    # What there is to swap, found directly rather than inferred from a verdict.
    # Only walked when the emulator was asked for, and after `--restore`, which
    # returns above and has no use for it.
    api_targets: list[Path] = []
    if opts.api_emulator:
        api_targets = goldberg.api_dlls(root)

    if report.verdict == "nothing":
        # `--api-emulator` asked for on a game detection has no opinion about.
        # The DLL swap does not need detection: the emulated DLL shadows Valve's
        # and does nothing until something loads it, so deploying to a game that
        # never calls Steamworks costs a few inert files and costs nothing else.
        # What detection *does* decide is whether there is anything to swap, and
        # the honest answer to that is to look for it rather than to trust a
        # verdict about an import table.
        #
        # This is what a Unity title using Steamworks.NET needs: it P/Invokes
        # `steam_api64.dll` from `Game_Data/Plugins/`, the exe imports no Steam
        # API, and before this it was told the problem was not a Steamworks API.
        if opts.api_emulator and api_targets:
            say("")
            say("Detection says this game imports no Steam API and is not "
                "SteamStub-packed. There is still a Steamworks API in the "
                "install, so --api-emulator is deploying to it.")
        else:
            say("Nothing to do. If this game still will not start, the problem "
                "is not a Steamworks API or SteamStub.")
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

    if report.wants_api or api_targets:
        if not report.wants_api:
            # Deployed without detection behind it. The swap itself is sound --
            # the emulated DLL shadows Valve's and is inert until loaded -- but
            # nothing here established that this game wants Steamworks, so the
            # outcome says so rather than claiming a patch it cannot justify.
            say("")
            say("Deploying gbe_fork anyway: detection found no Steam API import, "
                "but the Steamworks API is in the install and something may be "
                "loading it at runtime.")
            out.unverified = True
        elif report.loaded_by_name:
            # Evidence, and weaker than an import. Said rather than assumed,
            # because the operator is about to have this game behave differently
            # and will want to know which sentence justified it.
            say("")
            say(f"Found a Steamworks API that no executable imports: "
                f"{', '.join(str(p.relative_to(root)) for p in report.api_by_name)}. "
                f"A Mono game using Steamworks.NET loads it by name out of "
                f"Game_Data/Plugins/, which is not a PE import, so the executable "
                f"looks clean. Deploying to it.")
        say("applying gbe_fork")
        result = goldberg.apply(root, gbe=opts.gbe_dir, appid=opts.appid,
                                emit=emit)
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
    if report.wants_api and not opts.api_emulator:
        missing.append("a Steamworks API emulator (--api-emulator)")
    if report.packed and not opts.steamless:
        missing.append("a SteamStub unpack (--steamless)")
    # Named rather than skipped, and by either kind of evidence. A game needing the
    # emulated steamclient needs *something* done, and quietly doing the half we
    # can and returning success is the most misleading result this could produce.
    if report.wants_client:
        missing.append("an emulated steamclient, which this tool detects but "
                       "does not deploy")
    return missing


def _plan(report: prep.Scan, opts: Options) -> list[str]:
    """What a run would do, line by line, for a dry run."""
    lines = []
    for entry in report.packed:
        lines.append(f"unpack {entry.path.name} (SteamStub {entry.variant}) via "
                     f"{engines.steamless_dir(opts.engine_dir)}")
    if report.wants_api:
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
    if report.wants_client:
        return ""
    flags = []
    if report.packed:
        flags.append("--steamless")
    if report.wants_api:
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
         emit=log.note, max_running: int = 0,
         stream=None) -> list[Outcome]:
    """Fix several directories, through the same queue the downloads use.

    Sequential when `max_running` is 1 or less, concurrent otherwise. The
    concurrency itself is not new: `jobs.JobManager` is a thread pool that
    `batch.run` already drives for downloads, and `batch.Display` already renders
    a live table from any `Job` -- neither mentions an app id anywhere, so both
    transfer as they are rather than being rebuilt for the patch half.

    Two threads touching two different game directories share nothing: the
    engines are read-only, and each game writes only inside itself. The reason
    this is safe at all is `gamedirs.resolve`, which guarantees no two jobs are
    the same directory or nested inside one another.

    The default is 2, matching downloads. Steamless is heavier than a download --
    it starts a .NET process per executable and holds the file in memory -- so
    this is a ceiling on doing something expensive, not a free knob.
    """
    dirs = [Path(d) for d in directories]
    if not dirs:
        return []
    limit = max(1, max_running or DEFAULT_PARALLEL)

    if len(dirs) == 1 or limit == 1:
        return [game(d, options, emit=emit) for d in dirs]

    import batch as batch_mod
    import jobs as jobs_mod

    manager = jobs_mod.JobManager(max_running=limit)
    display = batch_mod.Display(tty=bool(getattr(stream, "isatty", lambda: False)()),
                                stream=stream)

    def work(job: "jobs_mod.Job") -> str:
        outcome = game(Path(job.title), options, emit=emit)
        job.payload["fix"] = outcome.to_dict()
        job.payload["name"] = Path(job.title).name
        if not outcome.ok:
            raise SystemExit(outcome.reason or outcome.detail or "failed")
        return outcome.detail or "done"

    submitted: list[jobs_mod.Job] = []
    try:
        for index, directory in enumerate(dirs, 1):
            job = manager.submit(index, str(directory), work)
            submitted.append(job)
            while len(manager.active()) >= limit:
                display.update(submitted)
                time.sleep(REDRAW_INTERVAL)
            display.update(submitted)
        while manager.active():
            display.update(submitted)
            time.sleep(REDRAW_INTERVAL)
        display.update(submitted)
    finally:
        display.clear()

    outcomes: list[Outcome] = []
    for job, directory in zip(submitted, dirs):
        payload = job.payload.get("fix")
        if isinstance(payload, dict):
            outcomes.append(_outcome_from_dict(payload))
            continue
        # A job that raised before producing one: Steamless blowing up, say.
        # Reported as a failure with its reason rather than dropped, so the count
        # in the summary still matches the number of games asked for.
        outcome = Outcome(game=str(directory))
        outcome.state = FAILED_STATE
        outcome.ok = False
        outcome.reason = job.error or "the job stopped before reporting"
        outcome.seconds = job.seconds
        outcome.log = list(job.log)
        outcomes.append(outcome)
    return outcomes


def _outcome_from_dict(payload: dict) -> Outcome:
    """Rebuild an Outcome from the dict a job carried back.

    The job passes it as JSON-able data because `Job.payload` is what survives
    between the worker thread and the report. Round-tripping through a dict costs
    a little and buys that the report cannot disagree with what the job recorded.
    """
    out = Outcome()
    out.game = payload.get("game", "")
    out.state = payload.get("state", FAILED_STATE)
    out.ok = bool(payload.get("ok"))
    out.detected = payload.get("detected", "")
    out.unpacked = list(payload.get("unpacked") or [])
    out.emulated = list(payload.get("emulated") or [])
    out.journal = payload.get("journal", "")
    out.appid = int(payload.get("appid") or 0)
    out.seconds = float(payload.get("seconds") or 0.0)
    out.detail = payload.get("detail", "")
    out.reason = payload.get("reason", "")
    out.log = list(payload.get("log") or [])
    return out