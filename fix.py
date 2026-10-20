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

import attribution
import buildinfo
import engines
import fixjournal
import goldberg
import jobs as jobs_mod
import log
import prep
import safepath
import steamless_unpack

# Exit codes, matching `fetch` so a caller can treat both the same way. These
# are the CLI's; a UI reads `Outcome` instead and does not need them.
OK = 0
FAILED = 2
NOTHING_TO_DO = 3
# 130, matching `fetch.STOPPED` and the shell's own code for SIGINT. The console
# already produces it for Ctrl-C through the CLI, so a queued stop and a Ctrl-C
# must not look like different events to a script.
CANCELLED_STATE_EXIT = 130

# The states an Outcome can end in. `nothing` is a success: the game does not
# need this tool. Keeping it distinct from `ok` is what lets a caller tell
# "patched" from "already fine" without parsing a message.
PATCHED = "patched"
NOTHING = "nothing"
DRY_RUN = "would"
FAILED_STATE = "failed"
# Its own state, not `FAILED_STATE`, for the same reason `fetch.Outcome` carries
# `cancelled`: a run the operator stopped is not a run that broke, and a summariser
# reading strings cannot tell them apart. It also has to survive the JSON round
# trip through `submit_many`, where a prose "; stopped" appended to `reason` would
# be the only record.
CANCELLED_STATE = "cancelled"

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

    # **`api_emulator` and `steamless` now default to True**, which is the whole
    # point of the change and the reason the CLI has to invert them.
    #
    # What stopped this being the default earlier was a false *negative*, not a
    # cost. The emulated DLL shadows Valve's and does nothing until something
    # loads it, so deploying to a game that never calls Steamworks costs a few
    # inert files. Meanwhile a Mono game using Steamworks.NET imports no Steam API
    # at all -- the import lives in the assembly's P/Invoke table -- and was told
    # *"If this game still will not start, the problem is not a Steamworks API or
    # SteamStub."* That sentence was false, the game was on this machine, and it
    # was printed with a straight face.
    #
    # There is no way to detect every way a game reaches Steamworks, so there is no
    # point asking. `False` is available and the CLI exposes it as
    # `--no-emulator` / `--no-steamless`, which is the shape an operator thinks in:
    # "make this game run offline", with the ability to take a half back.
    #
    # They stay fields rather than disappearing, because `batch` builds this same
    # object per job and a UI needs to be able to say which half it wants.
    api_emulator: bool = True
    steamless: bool = True
    # **How SteamStub is removed, not whether.** `steamless` rewrites the
    # executable on disk and keeps a backup to undo it; `steamstub` deploys a
    # proxy `winmm.dll` and leaves the executable byte-identical, so there is
    # nothing to back up and restore is a delete. They are not two qualities of
    # one thing -- one replaces a file and the other does not -- so the choice
    # is named rather than inferred, and the proxy is available because for some
    # games rewriting the shipped binary is the wrong trade to make.
    drm: str = "steamless"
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
    # Write `steam_settings/steam_interfaces.txt` even where the game's
    # `steam_api*.dll` is new enough that gbe_fork's own compiled-in defaults
    # already serve everything it asks for. The age rule is right for most
    # titles and wrong for the modern one that will not start anyway, and this is
    # how an operator says so.
    force_interfaces: bool = False

    # Where another patcher is installed, so its receipt can be found. Needed
    # because its default receipt lives in a `markers/` folder inside its own
    # tree, which nothing in the game directory points at. Empty means "not
    # configured", and the run then says so rather than reporting a clean tree.
    zakuro_dir: str = ""
    # Patch anyway when another patcher's fingerprints are here. Off by default
    # because the outcome of not asking is two emulators in one process, which
    # both tools' documentation forbids and neither can detect alone.
    force: bool = False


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
    # The journal's four states -- absent / verified / modified / foreign -- and
    # why. `verified` is the claim that every file we deployed is still exactly
    # what we put there, which is what tells a reader the patch is the patch and
    # not something edited afterwards. Its own fields because `journal` alone
    # cannot distinguish "nothing of ours here" from "ours, and it has drifted".
    journal_state: str = ""
    journal_note: str = ""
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
    # Things this game needs that were neither done nor can be, now that a run
    # does what it can instead of refusing. `unverified` says "we deployed and
    # nothing established this game wanted it"; this says the opposite and more
    # specific -- "we did what we could and here is the part we cannot do".
    #
    # It replaced a refusal, and the difference is the whole point of the change:
    # a `steamclient` game used to come back **failed** with nothing changed,
    # because doing half of what was needed and reporting success is the most
    # misleading result this could produce. It now comes back **patched** with the
    # missing half named, which a caller can show and an operator can act on.
    notes: list[str] = field(default_factory=list)
    # Another patcher's signatures found in this directory, as `(kind, path)`.
    # Its own field because "there is already a crack here and it is not ours" is
    # a fact a caller has to be able to read without parsing prose, and because a
    # refused run and a successful one must not look alike in a summary.
    foreign: list[tuple[str, str]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {"game": self.game, "state": self.state, "ok": self.ok,
                "detected": self.detected,
                "unpacked": list(self.unpacked),
                "emulated": list(self.emulated),
                "journal": self.journal, "appid": self.appid,
                "journal_state": self.journal_state,
                "journal_note": self.journal_note,
                "seconds": round(self.seconds, 1),
                "unverified": self.unverified,
                "notes": list(self.notes),
                "foreign": [list(f) for f in self.foreign],
                "detail": self.detail, "reason": self.reason,
                "log": list(self.log)}


def join_and(items: list[str]) -> str:
    """`a`, `a and b`, `a, b and c` -- for a list of things a game needs."""
    if len(items) <= 1:
        return "".join(items)
    return ", ".join(items[:-1]) + " and " + items[-1]


def _phase(name: str) -> None:
    """Move the bound job to `name`. A no-op on a console run.

    Same thread-local `fetch.run_one` reads, so a queued fix and a queued
    download report their stages the same way and a UI renders one row shape.
    Without it a `zaku fix` job sat on whatever phase the queue gave it for the
    whole Steamless unpack, which on a large game is a .NET process per
    executable and the longest silent stretch in the tool.
    """
    job = jobs_mod.current()
    if job is not None:
        job.set_phase(name)


def _stop_requested() -> bool:
    """Has the bound job been asked to stop? A console run cannot have been."""
    job = jobs_mod.current()
    return job.stop_requested() if job is not None else False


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
    # Bound before any early return, because `finish` reads them. What they hold
    # at that point is the operator's own `--appid` and nothing else.
    appid = int(opts.appid or 0)
    dlcs: list = []

    def say(message: str) -> None:
        out.log.append(message)
        emit(message)

    def finish(state: str, ok: bool, detail: str = "",
               reason: str = "") -> Outcome:
        out.state = state
        out.ok = ok
        out.detail = detail
        out.reason = reason
        out.seconds = time.time() - started
        # **The credit is written by `finish`, so every successful path has it
        # and no new return needs to remember.** A real patch only: a dry run
        # wrote nothing, and a restore just took the patch away, so crediting
        # either would be a claim about work that is not in the folder.
        #
        # **`PATCHED` alone is not that claim.** A run with both engines
        # excluded still ends `PATCHED` because nothing failed -- it simply did
        # nothing -- and writing a credit there would leave a file, and a
        # journal, in a folder the exclusion was supposed to leave untouched.
        # `emulated` and `unpacked` are what this run actually wrote; either one
        # non-empty is the patch the credit speaks for.
        if (state == PATCHED and ok and not opts.restore
                and (out.emulated or out.unpacked)):
            try:
                attribution.write(root)
            except (OSError, safepath.Outside) as exc:
                say(f"  ! could not write a {buildinfo.INFO_NAME} credit: {exc}")
        if out.journal or fixjournal.read(root):
            out.journal = str(fixjournal.path_for(root))
        out.journal_state, out.journal_note = fixjournal.state(root)
        # What is in effect, not just what was on disk: a game that shipped no
        # `steam_appid.txt` and was given one reports that number here, so an
        # outcome never says appid 0 for a game that is not running as 0.
        out.appid = goldberg.appid_of(root) or appid
        return out
    if not root.is_dir():
        return finish(FAILED_STATE, False, reason=f"{root} is not a directory")

    _phase("checking for another patcher")
    # Another patcher's work, before anything is deployed.
    #
    # Not after the scan, because the scan is not what decides this: the question
    # is whether *we* are the only tool writing here, and that is answerable
    # whether or not the game wants patching. And not after `--restore`, which
    # returns below and only ever reads a journal of ours -- a game with a foreign
    # marker and no journal of ours has nothing for it to undo, so it changes
    # nothing whether we object or not.
    out.foreign = fixjournal.foreign_findings(root, opts.zakuro_dir or None)
    if out.foreign and not opts.force and not opts.restore:
        kinds = sorted({kind for kind, _ in out.foreign})
        where = fixjournal.zakuro_store_path(root, opts.zakuro_dir or None)
        unverifiable = ("" if where is not None else
                        "\n  Its default receipt lives inside its own install "
                        "tree, which is not configured here, so that location "
                        "was not checked. Set ZAKURO_MARKER_DIR or "
                        "--zakuro-dir to check it.")
        return finish(
            FAILED_STATE, False,
            reason=f"another patcher has been here ({fixjournal.join_and(kinds)}): "
                   + ", ".join(path for _, path in out.foreign[:4])
                   + (", ..." if len(out.foreign) > 4 else "")
                   + "\n  Two emulators in one process is the one outcome both "
                   "tools forbid: whichever loads second loses, and the game is "
                   "left half-cracked with a journal describing half of it."
                   + unverifiable
                   + "\n  Undo that patch first, or pass --force.")
    if out.foreign and opts.force:
        say(f"! continuing over another patcher's work as asked: "
            + ", ".join(path for _, path in out.foreign[:4]))

    # **Settle the app id and the DLC list once, here, before either
    # deployment.** Both deployments below write the same `configs.app.ini`
    # through the same shared writer, so resolving at the point of use would mean
    # two code paths that can disagree with each other about the same folder --
    # and the disagreement would only show up as a game that unlocks its DLC in
    # one deployment and not the other.
    #
    # After the foreign-patcher check because that check can refuse the whole run,
    # and a store lookup on the way to a refusal is a lookup nobody wanted.
    appid, appid_sources = _resolve_appid(root, opts.appid)
    if appid:
        if opts.appid:
            say(f"app id {appid}, as asked for")
        else:
            say(f"app id {appid}, from {appid_sources[0]}"
                + (f" (also: {', '.join(appid_sources[1:])})"
                   if len(appid_sources) > 1 else ""))
    else:
        say("no app id anywhere: the emulator will run as appid 0. Pass --appid "
            "if this game has DLC, achievements or cloud saves.")
    dlcs = _resolve_dlcs(appid, say)

    _phase("detecting what needs fixing")
    report = prep.scan(root)
    out.detected = report.verdict
    say(report.describe())

    # Restore runs before the "nothing to do" early return, and has to. A
    # successful patch is exactly the state where detection says nothing is
    # needed -- that is what success looks like -- so returning there first would
    # make `--restore` unreachable for a game that had been patched, which is the
    # only situation in which anybody runs it.
    if opts.restore:
        _phase("restoring")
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

    if report.verdict == "nothing" and api_targets:
        # `zaku fix` on a game that appears to need nothing still does the work.
        # The emulated DLL shadows Valve's and does nothing until something loads
        # it, so deploying to a game that never calls Steamworks costs a few inert
        # files; Steamless declines before it launches anything.
        #
        # **Guarded on `api_targets`, because the sentence has to be true.** Found
        # on the same real title as the `NOTHING` branch below (app 2835570): this
        # said "Deploying anyway", the note said "before deploying", and the run
        # then deployed nothing -- three messages in a row about an action no
        # message ever claimed had been skipped. `api_targets` is computed above
        # precisely because this needs to know whether there is a DLL to swap.
        # When it is empty the branch below owns the whole explanation.
        #
        # **What stopped this was a false negative, not a cost.** A Mono title
        # using Steamworks.NET imports no Steam API -- the import is in the
        # assembly's P/Invoke table, which is not a PE import table -- and was told
        # *"If this game still will not start, the problem is not a Steamworks API
        # or SteamStub."* It is false, the game is on this machine, and it was
        # printed with a straight face. Detection's job here is to *report*, and
        # the report is `detected`; it is no longer a gate.
        say("")
        say("Nothing was detected in this folder, which is not the same as "
            "nothing being wrong with it: a game can reach Steamworks without "
            "importing it. Deploying anyway.")
        out.notes.append("nothing was detected before deploying; the emulator is "
                         "inert unless the game loads it")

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

    # `_unmet` no longer stops the run. It used to, and that was correct while the
    # answer was "do this or nothing", because a run that did half the work and
    # reported success was the worst thing this could return. The answer is now
    # "do what can be done, and name the rest", so these are notes.
    for phrase in _unmet(report, opts):
        out.notes.append(phrase)
    if out.notes:
        say("")
        say("Noted: " + join_and(out.notes) + ".")

    if opts.dry_run:
        for line in _plan(report, opts):
            say("  " + line)
        say("dry run: nothing was written.")
        return finish(DRY_RUN, True, detail=join_and(_verbs(report, opts)))

    if opts.check_engines:
        _phase("checking the engines")
        for line in engines.describe():
            say("  " + line)

    # **Every executable, not only the ones detection flagged.** The emulated
    # behaviour is already unconditional -- see below, where the API emulator is
    # deployed whether or not anything was detected -- and leaving Steamless
    # gated would make the two halves of the same operation disagree about what
    # "this game needs" means.
    #
    # It costs one `prep.scan_exe` per executable and no subprocess for the ones
    # that decline, because `unpack` refuses before it launches anything. A
    # *failure* still stops the run; a *decline* does not, because "this
    # executable is not packed" is not something wrong with the game.
    # **The proxy method is a branch, not a substitution, because the two
    # methods differ in what they leave behind.** Steamless rewrites each
    # executable in place; the proxy writes one `winmm.dll` beside the main
    # executable and touches no executable at all. So there is no per-executable
    # loop to swap the call out of -- iterating either would deploy a proxy into
    # the directory of every executable in the game, including the
    # redistributables Steam ships beside it, in places the loader never looks.
    _by_proxy = bool(opts.steamless) and opts.drm == "steamstub"
    if _by_proxy:
        _phase("removing SteamStub by proxy")
        say("removing SteamStub by proxy (the executable is not rewritten)")
        _steamstub_proxy(root, report, opts, say=say, emit=emit)

    said_unpack = False
    declines = 0
    for entry in (() if _by_proxy else report.exes):
        if not entry.readable:
            continue
        # Stopped between executables rather than inside one. `unpack` is a
        # subprocess this cannot interrupt, and a half-unpacked game is worse
        # than an untouched one: the SteamStub is gone and the emulator is not
        # deployed, which is the state `--restore` exists to undo. A stop is
        # reported, not raised, because `game` never raises for anything a game
        # does to it.
        if _stop_requested():
            say("stopped before the next executable; this game is left half-done, "
                "so `zaku fix --restore` is the way back")
            return finish(CANCELLED_STATE, False,
                          detail=join_and(out.unpacked),
                          reason="stopped between executables")
        _phase(f"unpacking {entry.path.name}")
        result = steamless_unpack.unpack(entry.path,
                                        engine=opts.engine_dir, emit=emit)
        if result.declined:
            declines += 1
            continue
        if not said_unpack:
            say("unpacking SteamStub")
            said_unpack = True
        say(result.message)
        if not result:
            return finish(FAILED_STATE, False,
                          detail=join_and(out.unpacked) or "unpack failed",
                          reason=result.message)
        out.unpacked.append(entry.path.name)
    if declines:
        # Said once rather than once per executable, because thirty identical
        # sentences is thirty lines of noise in a queue's log.
        say(f"{declines} executable(s) are not SteamStub-packed; left alone.")

    if _by_proxy:
        # **Staying packed is the whole point, so the guard below does not
        # apply.** That guard asks "did the SteamStub go away?", which is the
        # right question after a Steamless run -- the file on disk should no
        # longer be packed. Under the proxy it is still packed on disk by
        # design and the loader patches it in memory at launch, so asking would
        # fail every correct deployment and stop the run before the emulator
        # went out. What is checked instead is that the proxy is actually there,
        # which is the part that can fail.
        _verdict = report.describe()
        say(_verdict)
        if report.packed:
            say("the executable is still SteamStub-packed, which is expected: the "
                "proxy patches it in memory when the game loads, so the file on "
                "disk is not rewritten")
    elif out.unpacked:
        # Re-detect: the answer can only change now, because a SteamStub hid the
        # imports this question is about.
        _phase("re-detecting")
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
            for phrase in missing:
                out.notes.append(phrase)
            say("")
            say("The unpacked game needs " + join_and(missing) +
                ". The SteamStub is removed and nothing else was changed.")

    if not opts.api_emulator:
        if report.wants_api:
            out.notes.append("a Steamworks API is present and was left alone, "
                             "because --no-emulator was passed")
    elif api_targets:
        # Unconditional. The emulator deploys whether or not anything was detected,
        # and `api_targets` is the structural search for a DLL there is something to
        # swap -- *not* a verdict about whether the game wants Steamworks.
        #
        # `unverified` now means something narrower than it did: not "deployed
        # against detection's advice", which is the normal case and no longer worth
        # a flag, but "**there is no `steam_api` DLL in this tree to swap**", so the
        # only thing written is `steam_settings/`. See the branch below.
        if not report.wants_api:
            # No import and nothing loaded by name, but a DLL is there. Deployed
            # without detection behind it: sound, because the emulated DLL shadows
            # Valve's and is inert until loaded, and named because nothing
            # established that this game wants Steamworks.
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
        _phase("applying gbe_fork")
        say("applying gbe_fork")
        result = goldberg.apply(root, gbe=opts.gbe_dir, appid=appid,
                                force_interfaces=opts.force_interfaces,
                                dlcs=dlcs, emit=emit)
        say(result.message)
        if not result:
            return finish(FAILED_STATE, False, detail=join_and(out.unpacked),
                          reason=result.message)
        out.emulated = list(result.changed)
        # **And then check that what landed is whole.** Every step above reports
        # whether it ran; none of them reported whether the result can work. That
        # is not a distinction three titles make obvious -- the patch that shipped
        # a nine-entry `steam_interfaces.txt` applied cleanly, said `applied
        # gbe_fork to 2 DLL(s)`, and left a game whose first Steamworks call
        # could not be answered. `goldberg.verify` asks the other question, and
        # its answer goes into `notes` so a queue and a UI both see it.
        for trouble in goldberg.verify(root):
            out.notes.append(trouble)
        if out.notes:
            say("")
            say("Noted: " + join_and(out.notes) + ".")
    else:
        # **There is no `steam_api` DLL to swap, which is a different problem
        # rather than no problem.**
        #
        # `goldberg.apply` works by replacing an existing `steam_api` DLL, so with
        # none in the tree it can only write `steam_settings/` -- and doing that
        # alone would be a patch that changes nothing the game can act on,
        # reported as `patched`.
        #
        # Found on a real title (app 2835570, a Ren'Py game): `zaku fix` reported
        # `state: patched`, `detail: nothing to do`, and had written **zero
        # files**. Three fields disagreeing with each other, and the exit code
        # agreeing with the least useful of them.
        #
        # **So this branch picks between two deployments, and never both.** A
        # `steam_api` DLL in the tree is the swap, which is proven on two titles.
        # None is the proxy: the game reaches Steamworks without one, and the
        # proxy gets the emulated client loaded through a system DLL the game
        # already imports. Doing both would put two emulators in one process,
        # both answering the same calls, and the loser would be whichever loaded
        # second -- which is not a state worth shipping, so the swap always wins
        # and the proxy only runs when there is nothing to swap.
        proxy_name = _proxy_name(report)
        if proxy_name:
            say("")
            say(f"There is no steam_api DLL in {root}, so there is nothing for "
                f"gbe_fork to replace -- but this game imports {proxy_name}, which "
                f"a proxy can be loaded through. Deploying that instead.")
            out.notes.append(f"no steam_api DLL to replace, so the proxy path was "
                             f"used ({proxy_name}) rather than the DLL swap")
            _phase("deploying the proxy")
            result = goldberg.apply_proxy(root, gbe=opts.gbe_dir,
                                          appid=appid, dlcs=dlcs, emit=emit)
            say(result.message)
            if not result:
                return finish(FAILED_STATE, False, detail=join_and(out.unpacked),
                              reason=result.message)
            out.emulated = list(result.changed)
            return finish(PATCHED, True,
                          detail=join_and(_done(out)) or "nothing to do")

        say("")
        say(f"No steam_api DLL is present in {root}, so there is nothing for gbe_fork "
            f"to replace -- and no executable here imports "
            f"{' or '.join(prep.PROXY_NAMES)}, which is the only way a proxy can be "
            f"loaded. There is nothing this can do for this game. Nothing was "
            f"written.")
        out.notes.append("no steam_api DLL in the game to replace, and no "
                         "executable imports a DLL a proxy could be loaded "
                         "through; a game reaching Steamworks some other way is "
                         "outside what this detects")
        return finish(NOTHING, True, detail="nothing to do")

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


def _steamstub_proxy(root: Path, report: prep.Scan, opts: Options, *,
                     say, emit=log.note) -> list[str]:
    """Deploy the SteamStub proxy. Returns the names deployed.

    **One executable, the game's own.** Not every one detection can read, and
    not every one it flags: the proxy has to sit where the *launched* stub will
    resolve `winmm.dll`, which is beside the main executable and nowhere else.
    A game's directory commonly holds several packers -- the real one plus the
    redistributables and the uninstaller -- and a proxy beside any of those is a
    file nothing loads, which would read as a successful deployment.

    `report.facts.primary` is used where the report has one, because that is the
    executable the report itself considers the game's. Failing that, the largest
    readable executable at the root: the packer is the biggest thing in the
    directory, and choosing the *smallest* would pick a launcher that then never
    gets patched.
    """
    import steamstub_proxy                    # noqa: PLC0415 - only this path

    candidates: list[Path] = []
    primary = getattr(getattr(report, "facts", None), "primary", None)
    if primary is not None and Path(primary.path).is_file():
        candidates.append(Path(primary.path))
    else:
        readable = [e for e in report.exes
                    if e.readable and e.path.parent == root
                    and not Path(e.path).name.lower().endswith((".tmp", ".old"))]
        if readable:
            candidates.append(max(readable, key=lambda e: e.path.stat().st_size))

    if not candidates:
        say("  ! no readable executable to sit beside, so no proxy was "
            "deployed; use the steamless method for this game")
        return []

    deployed: list[str] = []
    for exe in candidates:
        if opts.dry_run:
            say(f"  would deploy {steamstub_proxy.DEPLOY_NAME} beside "
                f"{Path(exe).name}")
            continue
        result = steamstub_proxy.deploy(exe, game_dir=root, emit=emit)
        say("  " + result.message)
        if result.changed:
            deployed.append(Path(exe).name)
    return deployed


def _verbs(report: prep.Scan, opts: Options) -> list[str]:
    return _plan(report, opts)


# **Delegated rather than copied.** `zaku fix` and `zaku autopatch` are two
# commands over one folder and they must not come to disagree about what that
# folder is -- a game that unlocks its DLC through one of them and not the other
# is a defect in the *pair*, and there is no version of a second copy of this
# logic that cannot eventually drift from the first. The importer is inside the
# body rather than at the top because `autopatch` is the small command and this
# is the large one, and the dependency therefore runs the way the existing
# `_patch_with_zakuro_tool` import does -- on use, not on load.
def _resolve_appid(root: Path, supplied: int) -> tuple[int, list[str]]:
    import autopatch                                        # noqa: PLC0415
    return autopatch._resolve_appid(root, supplied)


def _resolve_dlcs(appid: int, say) -> list:
    import autopatch                                        # noqa: PLC0415
    return autopatch._resolve_dlcs(appid, say)


def _proxy_name(report: prep.Scan) -> str:
    """The name a proxy could be deployed as here, or `""` if none fits.

    Per executable and permissive: `prep.proxy_target` raises for an executable
    importing neither candidate, and one such executable must not stop the others
    from being considered -- a folder with a launcher and a game in it routinely
    has an exe that imports neither.

    Used by both the decision and the dry-run plan, so a plan cannot describe a
    run that then does something else.
    """
    for entry in report.exes:
        if not entry.readable:
            continue
        try:
            return prep.proxy_target(entry.path)
        except prep.PeError:
            continue
    return ""


def _unmet(report: prep.Scan, opts: Options) -> list[str]:
    """What this game needs that the operator excluded, or that is not implemented.

    **These are notes, not refusals.** They used to stop the run outright, and the
    reason is worth keeping: doing half of what was asked and reporting success is
    the most misleading result this could produce. That was the right call when the
    choice was "do this or touch nothing".

    It is the wrong shape now, because there is no longer a half to do on the
    common path. The emulator deploys by default, so `api_emulator=False` is the
    operator saying *no* rather than failing to say yes -- and being told your
    explicit exclusion stopped the tool doing its job is more alarming than being
    told what it did and what it skipped.

    The phrase names the flag that would change it, so a note is an instruction
    rather than a complaint.
    """
    missing = []
    if report.wants_api and not opts.api_emulator:
        missing.append("a Steamworks API emulator was detected here and left "
                       "alone, because --no-emulator was passed")
    if report.packed and not opts.steamless:
        missing.append("a SteamStub-packed executable was detected here and left "
                       "packed, because --no-steamless was passed")
    # Named rather than skipped, and by either kind of evidence. A game needing the
    # emulated steamclient needs *something* done, and quietly doing the half we
    # can and returning success is the most misleading result this could produce.
    if report.wants_client and not report.api_files:
        # The proxy path answers a client import by loading the emulated client
        # from a DLL the game already imports, so this is no longer a note about
        # something unimplemented -- it is the deployment that handles it, named
        # here so the run below can be read as having been asked for.
        missing.append(f"an emulated steamclient, which is deployed by loading it "
                       f"through {_proxy_name(report) or 'a system DLL the game imports'}")
    elif report.wants_client:
        missing.append("an emulated steamclient as well as the API swap; only the "
                       "swap is deployed, because two emulators in one process "
                       "would both answer the same calls")
    return missing


def _plan(report: prep.Scan, opts: Options) -> list[str]:
    """What a run would do, line by line, for a dry run."""
    lines = []
    # **The plan names the method the run would use, not the default one.** A
    # dry run that says "unpack" and then deploys a proxy is worse than no dry
    # run, because the operator reads it as the decision rather than as a
    # description of one. Same reason `_steamstub_proxy` uses the report's own
    # idea of the main executable: so the plan and the run agree.
    if opts.steamless and opts.drm == "steamstub":
        import steamstub_proxy                 # noqa: PLC0415 - this path only

        for entry in report.packed:
            lines.append(f"deploy {steamstub_proxy.DEPLOY_NAME} beside "
                         f"{entry.path.name} from the vendored SteamStub "
                         f"patcher (the executable is not rewritten)")
        if not report.packed:
            lines.append("deploy nothing for SteamStub: nothing here is packed")
    # **The unpack pass is described over every executable, because that is what
    # the run does.** It used to name only `report.packed`, which is the
    # detection-gated discovery this module's own `unpack_directory` docstring
    # calls the bug -- so a dry run said nothing about the executables the run
    # would then try. The count and the packed ones are enough; naming thirty
    # Unity helpers one line each is not a description anybody can read.
    # (`--drm steamstub` is excluded here because that method runs its own pass,
    # and saying so twice is worse than saying it once.)
    if opts.steamless and opts.drm != "steamstub":
        _packed = {entry.path.name for entry in report.packed}
        _readable = [entry for entry in report.exes if entry.readable]
        _named = ", ".join(sorted(_packed)) or "none of them"
        lines.append(f"unpack SteamStub from {len(_readable)} executable(s) "
                     f"via {engines.steamless_dir(opts.engine_dir)} "
                     f"(packed: {_named}; the rest decline without a subprocess)")
    if report.packed and not opts.steamless:
        lines.append("(a SteamStub here, left packed: --no-steamless)")
    if not opts.api_emulator:
        if report.wants_api:
            lines.append("(a Steamworks API here, left as it is: --no-emulator)")
    else:
        if report.wants_api:
            lines.append(f"replace steam_api DLL(s) with gbe_fork from "
                         f"{engines.gbe_dir(opts.gbe_dir)}")
        elif report.api_files:
            lines.append(f"deploy gbe_fork from {engines.gbe_dir(opts.gbe_dir)}; "
                         f"no Steamworks API was detected here, and deploying "
                         f"anyway costs inert files unless the game loads one")
        elif _proxy_name(report):
            # No `steam_api` DLL anywhere to swap, so the swap is not what this
            # run would do. Saying so in a dry run matters more than usual: the
            # plan is read as a promise, and the alternative is a plan describing
            # a deployment that does not exist.
            lines.append(f"deploy the proxy path as {_proxy_name(report)} from "
                         f"{engines.proxy_dir()}, plus our coldloader and the "
                         f"emulated client, because there is no steam_api DLL "
                         f"here to replace")
        else:
            lines.append("nothing to deploy: no steam_api DLL to replace, and no "
                         "executable imports a DLL a proxy could be loaded "
                         "through")
        lines.append("write steam_settings/ and steam_interfaces.txt")
    return lines


def plan_for(report: prep.Scan, opts: Options | None = None) -> list[str]:
    """What `fix.game` would do about this game, as lines. Nothing is touched.

    Shared with `zaku scan` so the two cannot describe a game differently. A
    scan that says one thing and a `fix` that does another is worse than either
    being silent, because the first one is read as a promise.

    **This lists what a run would do, not what it needs permission for.** It
    always has: `--api-emulator` and `--steamless` are exclusions now, so the
    lines below are a description of the work rather than a request.
    """
    return _plan(report, opts or Options())


def suggested_command(directory: Path | str, report: prep.Scan) -> str:
    """The `zaku fix` invocation that would actually do something here.

    Only returned when there is one. A game needing nothing has no useful
    command to print, and a game needing something this tool cannot deploy has
    none either -- inventing one would be an instruction that cannot be followed.

    **Now almost always empty, deliberately.** This exists because `fix` used to
    need permission, so naming the flags was how a scan handed the work over. It
    does not any more: `zaku fix <dir>` does both things, and the flags are
    exclusions. A suggestion that reads `zaku fix <dir> --api-emulator` now says
    something an operator has to decode -- that flag used to be the *request* and
    is now a no-op alias, so printing it implies it is load-bearing when it is
    not.
    """
    if report.verdict in ("nothing", "no executables"):
        return ""
    if report.wants_client:
        return ""
    return f"zaku fix \"{directory}\""


def summarise(outcomes: list[Outcome]) -> int:
    """One exit code for a whole run: the most specific thing that went wrong."""
    if not outcomes:
        return NOTHING_TO_DO
    if all(o.ok for o in outcomes):
        return OK
    # A stop is reported as a stop only when nothing actually broke, for the same
    # reason `fetch.summarise` does it: in a batch, "these are done" and "re-run
    # these" have to be different answers, and a game that failed to patch is not
    # done however the operator stopped. So a genuine failure still reports FAILED
    # even alongside a stop.
    if (all(o.state == CANCELLED_STATE or o.ok for o in outcomes)
            and any(o.state == CANCELLED_STATE for o in outcomes)):
        return CANCELLED_STATE_EXIT
    if any(o.ok for o in outcomes):
        return FAILED
    return FAILED


def _work_one(options, emit):
    """The queue body for one game: run `game`, park its outcome on the job.

    Shared by `submit_many` (which the UI drives) and `many` (which the console
    drives). A failed `game` still leaves its outcome in `job.payload`, so the
    reason survives into the report; the `SystemExit` is only so the job is marked
    failed rather than done.
    """
    def work(job: "jobs_mod.Job") -> str:
        outcome = game(Path(job.title), options, emit=emit)
        job.payload["fix"] = outcome.to_dict()
        job.payload["name"] = Path(job.title).name
        if not outcome.ok:
            raise SystemExit(outcome.reason or outcome.detail or "failed")
        return outcome.detail or "done"
    return work


def submit_many(directories: list[Path | str], options: Options | None = None, *,
                emit=log.note, max_running: int = 0,
                manager=None) -> tuple[list[jobs_mod.Job], jobs_mod.JobManager]:
    """Queue one job per directory and return without waiting.

    Returns `(jobs, manager)` so a caller can watch or cancel them. This is the
    seam a browser needs: `many` blocks until every game is done, which a UI can
    drive but cannot watch, because it never hands back the `Job` objects whose
    phase, log and cancel flag are the only progress the tool exposes.

    `manager` may be supplied so a caller that already owns a queue keeps one
    queue; a fresh `JobManager` is created when it is not. Sequential for a single
    directory is *not* special-cased here: a single game still gets a job, so a UI
    renders the same row for one game as for fifty.
    """
    dirs = [Path(d) for d in directories]
    if not dirs:
        return [], manager or jobs_mod.JobManager(max_running=1)
    limit = max(1, max_running or DEFAULT_PARALLEL)
    if manager is None:
        manager = jobs_mod.JobManager(max_running=limit)
    work = _work_one(options, emit)
    submitted = [manager.submit(index, str(directory), work)
                 for index, directory in enumerate(dirs, 1)]
    return submitted, manager


def many(directories: list[Path | str], options: Options | None = None, *,
         emit=log.note, max_running: int = 0,
         stream=None) -> list[Outcome]:
    """Fix several directories, through the same queue the downloads use.

    Sequential when `max_running` is 1 or less, concurrent otherwise. The
    concurrency itself is not new: `jobs.JobManager` is a thread pool that
    `batch.run` already drives for downloads, and `batch.Display` already renders
    a live table from any `Job` -- neither mentions an app id anywhere, so both
    transfer as they are rather than being rebuilt for the patch half.

    Blocks until every game is done and returns one outcome each, in order. The
    UI drives `submit_many` instead, which returns the jobs it can watch and
    cancel; this is that call plus the console's live table.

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

    submitted, manager = submit_many(dirs, options, emit=emit,
                                     max_running=limit)
    display = batch_mod.Display(tty=bool(getattr(stream, "isatty", lambda: False)()),
                                stream=stream)
    try:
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

    **Every field, which this used to not do.** `Outcome` had grown five fields
    since this was written -- `journal_state`, `journal_note`, `unverified`,
    `notes` and `foreign` -- and none of them was restored, so every outcome
    `fix.many` returned had them at their defaults. Two of those defaults are
    lies rather than blanks: `foreign` empty reads as "no other patcher here"
    about a run that was *refused* because another patcher had been, and
    `journal_state` empty reads as "nothing of ours here" about a run whose
    patch had drifted. `fixes_check` now round-trips the whole dataclass, so the
    next field added cannot go missing the same way.
    """
    return Outcome(
        game=payload.get("game", ""),
        state=payload.get("state", FAILED_STATE),
        ok=bool(payload.get("ok")),
        detected=payload.get("detected", ""),
        unpacked=list(payload.get("unpacked") or []),
        emulated=list(payload.get("emulated") or []),
        journal=payload.get("journal", ""),
        journal_state=payload.get("journal_state", ""),
        journal_note=payload.get("journal_note", ""),
        appid=int(payload.get("appid") or 0),
        seconds=float(payload.get("seconds") or 0.0),
        detail=payload.get("detail", ""),
        reason=payload.get("reason", ""),
        log=list(payload.get("log") or []),
        unverified=bool(payload.get("unverified")),
        notes=list(payload.get("notes") or []),
        # Back to pairs: `to_dict` writes lists so the payload stays JSON-able,
        # and the dataclass declares `(kind, path)`.
        foreign=[tuple(pair) for pair in (payload.get("foreign") or [])],
    )