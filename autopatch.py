"""Put gbe_fork in a game, and say whether it worked. That is the whole job.

`zaku fix` is the careful one: it detects, it negotiates with whatever else has
touched the folder, it unpacks SteamStub, it can restore, and it reports in
seventeen fields because a queue and a UI both read them. All of that is
earned -- every branch in it exists because something was measured.

This is the other one. It is what an operator reaches for when they have a game
in front of them and want the emulator in it, and it is deliberately small:

    detect (as a reporter, never as a gate)
    -> swap every steam_api*.dll, keeping the original
    -> write steam_settings/ beside each one, carrying the app id
    -> write steam_interfaces.txt where the DLL's age calls for it
    -> ask whether the result is whole
    -> report

**What is not here, and each of them names `zaku fix` in its refusal**, because
a command that cannot do something must say which command can:

- **the proxy deployment.** A game that ships no `steam_api*.dll` reaches
  Steamworks through `steamclient` and a loaded client. That shape is served by
  `goldberg.apply_proxy` and `zaku fix` chooses it; this command does not, and
  does not write `steam_settings/` into a tree with no DLL to read it. That
  mistake has a name in this repository already -- app 2835570, which reported
  `state: patched`, `detail: nothing to do`, and had written zero files.
- **Steamless.** Unpacking is right for a SteamStub game and this has no opinion
  about whether a game is packed.
- **restore.** One-way, deliberately; `zaku fix --restore` is the way back.
- **another patcher's work.** `zaku fix` refuses rather than putting two
  emulators in one process. This one says so and stops, for the same reason and
  with the same wording, because the outcome both tools' documentation forbids is
  not made safer by which one you happen to be holding.

**Idempotency is structural rather than checked.** Every step asks whether the
folder already satisfies it and skips itself if so, which is the design decision
in `zakuro-tool`'s patcher worth copying wholesale: it makes a second run a
no-op without a state machine, a marker file, or a "already patched" branch. The
check is that the run reports the same thing twice and the journal does not grow.

**Detection is a reporter here.** `prep.scan` is called and its verdict printed
and used for nothing else. It has lied before -- `03ea88f` -- and the reason it
is safe to print and unsafe to obey is that a Mono title using Steamworks.NET
imports no Steam API at all.
"""

from __future__ import annotations

import shutil
import sys
import time
import zipfile
from pathlib import Path

import attribution
import buildinfo
import engines
import fixjournal
import goldberg
import log
import prep
import safepath
import steamless_unpack

PATCHED = "patched"
FAILED_STATE = "failed"
NOTHING = "nothing"
DRY_RUN = "would"
CANCELLED_STATE = "cancelled"

# **Who swaps the DLL.** `zakuro-tool` is the operator's own tool and deploys on
# titles this one does not; the repair pass after it is what makes the result
# whole. The names are values rather than an enum because they are two strings
# that appear on a command line, and `argparse` gives you the string.
PATCHER_OWN = "zaku"
PATCHER_ZAKURO = "zakuro-tool"
PATCHERS = (PATCHER_OWN, PATCHER_ZAKURO)
# RUNE's own backend name, as `zakuro-tool` spells it on the command line. It is
# only reachable through the delegation -- `PATCHER_OWN` is gbe_fork and has no
# RUNE equivalent -- so it is named separately from `PATCHERS` on purpose.
RUNE_BACKEND = "rune"

# Concurrency, matching `fix.DEFAULT_PARALLEL` and for the same reason: the
# expensive case is a 9 MB copy per DLL, and there is no reason to assume more
# is better.
DEFAULT_PARALLEL = 2


class Options:
    """What to do, and with which engines.

    A plain class rather than the dataclass `fix` uses, because there are eight
    fields and a dataclass would import `dataclasses` to hold them. Every field is
    a decision the caller makes rather than one inferred from the game.
    """

    def __init__(self, *, appid: int = 0, gbe_dir: str = "",
                 force_interfaces: bool = False, dry_run: bool = False,
                 restore: bool = False, force: bool = False,
                 zakuro_dir: str = "", patcher: str = PATCHER_OWN,
                 backend: str = "", rune_profile: str = "",
                 rune_drm: str = "", rune_mode: str = ""):
        self.appid = int(appid or 0)
        self.gbe_dir = gbe_dir
        self.force_interfaces = bool(force_interfaces)
        self.dry_run = bool(dry_run)
        self.restore = bool(restore)
        self.force = bool(force)
        self.zakuro_dir = zakuro_dir
        self.patcher = patcher or PATCHER_OWN
        # **Only meaningful with `--patcher zakuro-tool`.** An empty backend is
        # the native one, so every existing caller keeps the behaviour it had
        # rather than being routed through a flag nobody set.
        self.backend = backend or ""
        self.rune_profile = rune_profile or ""
        self.rune_drm = rune_drm or ""
        self.rune_mode = rune_mode or ""

    def to_dict(self) -> dict:
        return {"appid": self.appid, "gbe_dir": self.gbe_dir,
                "force_interfaces": self.force_interfaces,
                "dry_run": self.dry_run, "restore": self.restore,
                "force": self.force, "zakuro_dir": self.zakuro_dir,
                "patcher": self.patcher, "backend": self.backend,
                "rune_profile": self.rune_profile,
                "rune_drm": self.rune_drm, "rune_mode": self.rune_mode}


class Outcome:
    """What happened to one directory.

    Six fields, against `fix.Outcome`'s seventeen. The ones here are the ones an
    operator reads off a terminal; the ones that carry structure for a program --
    `journal_state`, `foreign`, `unverified`, `notes` -- are sentences in `detail`
    and `reason`, and a caller wanting them should use `zaku fix`.
    """

    def __init__(self, game: str = ""):
        self.game = game
        self.state = NOTHING
        self.ok = False
        self.detected = ""
        self.emulated: list[str] = []
        # Executables this run unpacked, on the same footing as `emulated`: a
        # caller that wants to know whether the DRM was dealt with reads a field
        # rather than counting lines in the log.
        self.unpacked: list[str] = []
        self.appid = 0
        self.detail = ""
        self.reason = ""
        self.log: list[str] = []
        self.seconds = 0.0

    def to_dict(self) -> dict:
        return {"game": self.game, "state": self.state, "ok": self.ok,
                "detected": self.detected, "emulated": list(self.emulated),
                "unpacked": list(self.unpacked),
                "appid": self.appid, "detail": self.detail,
                "reason": self.reason, "seconds": round(self.seconds, 1),
                "log": list(self.log)}

    def describe(self) -> str:
        """The two or three lines a terminal shows."""
        lines = [f"{self.game}: {self.state}"]
        if self.detected:
            lines.append(f"  detected: {self.detected}")
        if self.emulated:
            lines.append(f"  replaced: {', '.join(self.emulated)}")
        if self.unpacked:
            lines.append(f"  unpacked: {', '.join(self.unpacked)}")
        if self.appid:
            lines.append(f"  app id:   {self.appid}")
        for label, text in (("detail", self.detail), ("reason", self.reason)):
            if text:
                lines.append(f"  {label}:   {text}")
        return "\n".join(lines)


def _uses_the_other_one(root: Path, zakuro_dir: str) -> list[tuple[str, str]]:
    """Another patcher's fingerprints in `root`, as `(kind, path)`.

    Delegated rather than reimplemented: `fixjournal` owns the answer for both
    tools, and two definitions of "someone else has been here" is one of them
    wrong.
    """
    return fixjournal.foreign_findings(root, zakuro_dir or None)


def _strip_stub(root: Path, say) -> tuple[list[str], int, list[str]]:
    """Run the DRM removal over every executable here. `(changed, declined, why)`.

    **Nothing is detected first.** `steamless_unpack.unpack_directory` decides per
    file by reading the PE header, and an unpacked executable declines without a
    subprocess, so the only question this asks is "is there anything to do" --
    which is the question the header answers for free. That is why it is cheaper
    than deciding in advance and, more to the point, why it has no blind spot: a
    gate built on detection turns a detection miss into a game reported as
    patched and not starting.

    A refusal is never fatal. An unpacked game is the common case and is not an
    error, and one executable failing must not stop the others from being
    unpacked -- so each is attempted and the failures are named at the end.

    No engine-dir argument, and deliberately so: `autopatch.Options` has no
    `--engine-dir` to forward (`fix.Options` does, and `fix` does pass it). This
    command carries fewer flags than `fix` on purpose, so the vendored Steamless
    is the only one it can reach, rather than half of one the operator chose.
    """
    try:
        results = steamless_unpack.unpack_directory(root, emit=emit_to_say(say))
    except Exception as exc:                             # noqa: BLE001
        say(f"  (SteamStub removal did not run: {type(exc).__name__}: {exc})")
        return [], 0, []
    changed = [str(one) for r in results if r.ok for one in r.changed]
    declined = sum(1 for r in results if r.declined)
    broken = [r.message for r in results if not r.ok and not r.declined]
    if changed:
        say(f"removed SteamStub from {len(changed)} file(s): "
            + ", ".join(Path(one).name for one in changed))
    else:
        say(f"no executable here carries SteamStub ({declined} declined)")
    for why in broken:
        say(f"  ! {why}")
    return changed, declined, broken


def emit_to_say(say):
    """A one-argument emitter, because the steamless functions log per step."""
    def _emit(message: str = "") -> None:
        say(str(message))
    return _emit


def _resolve_appid(root: Path, supplied: int) -> tuple[int, list[str]]:
    """The app id to patch with, and where it came from. `(appid, sources)`.

    **What the operator supplied always wins**, and is never second-guessed --
    `--appid` is the one piece of knowledge in this command that comes from a
    person rather than a file, and a person who types an id has a reason.

    Everything else is read off the folder by `goldberg.infer_appid`, which
    returns every source it found rather than only the winning one, so the run
    can print the rest. That list is the difference between "we knew" and "we
    guessed", and printing it is the whole reason this is a function rather than
    a call to `infer_appid` at the point of use.
    """
    if supplied:
        return int(supplied), ["--appid"]
    try:
        appid, sources = goldberg.infer_appid(root)
    except Exception:                                      # noqa: BLE001
        # A folder nobody can read is still a folder worth patching, and the id
        # is an enrichment. A reader that raises must not cost the whole run.
        appid, sources = 0, []
    if appid:
        return int(appid), list(sources)
    # **The folder's own name, asked of the store.** This is what
    # `RUNEAutoCracker` does -- it seeds its search box with
    # `os.path.basename(folder_path)` and searches -- and it is the only source
    # left for a game that was neither installed by Steam nor fetched by us,
    # which is most of them. Last, because it is the weakest: a folder renamed by
    # whoever extracted it ("Higurashi 04 - Himatsubushi") will not resolve, and a
    # wrong answer here would be a confident id for a different game, so a miss is
    # a miss and the caller says so.
    stem = root.name.strip()
    if not stem or len(stem) < 3:
        return 0, sources
    try:
        import steamapi                                     # noqa: PLC0415
        found = steamapi.resolve(stem)
    except Exception:                                      # noqa: BLE001
        return 0, sources
    if found is not None and found.appid:
        return int(found.appid), list(sources) + [
            f"the folder name {stem!r} on the store ({found.name})"]
    return 0, sources


def _resolve_dlcs(appid: int, say) -> list:
    """The DLC list for `appid`, or `[]` -- and it is never allowed to fail a run.

    **No app id, no list, and that is a normal outcome** rather than an error: a
    game with no DLC is the common case and the store answering nothing for a
    title it has never heard of is a store's ordinary behaviour, not a fault.

    A store that is down, slow, or answering nonsense therefore yields `[]` and
    one line on the log saying so. The alternative -- refusing to patch a game
    because a *list of extra names* could not be fetched -- would make the
    patcher less reliable by being cleverer, which is the wrong direction for
    every other reason it declines to guess.
    """
    if not appid:
        return []
    import steamapi                                         # noqa: PLC0415
    try:
        entries = steamapi.dlc_entries(int(appid))
    except Exception as exc:                               # noqa: BLE001
        say(f"  (no DLC list: the store did not answer -- {exc})")
        return []
    if not entries:
        return []
    say(f"{len(entries)} DLC(s) for app {appid}: "
        + ", ".join(f"{one}" for one, _ in entries[:6])
        + (f" and {len(entries) - 6} more" if len(entries) > 6 else ""))
    return entries


def game(directory: Path | str, options: Options | None = None,
         *, emit=log.note) -> Outcome:
    """Put gbe_fork in `directory`. Idempotent. Never raises for a game."""
    started = time.time()
    root = Path(directory)
    opts = options or Options()
    out = Outcome(game=str(root))
    # Bound before any early return, because `finish` reads them. What they hold
    # at that point is what the operator asked for and nothing more, which is the
    # honest answer for a run that refused before looking.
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
        # **The credit is written by `finish`, so every patched path has it.**
        # A rehearsal wrote nothing and a restore took the patch away, so neither
        # gets a credit file claiming otherwise.
        if state == PATCHED and ok and not opts.restore:
            try:
                attribution.write(root)
            except (OSError, safepath.Outside) as exc:
                say(f"  ! could not write a {buildinfo.INFO_NAME} credit: {exc}")
        # What the emulator ended up with: the folder's own file if it has one,
        # otherwise the id this run resolved and wrote beside the DLL.
        out.appid = goldberg.appid_of(root) or appid
        return out

    if not root.is_dir():
        return finish(FAILED_STATE, False, reason=f"{root} is not a directory")

    foreign = _uses_the_other_one(root, opts.zakuro_dir)
    if foreign and not opts.force:
        kinds = sorted({kind for kind, _ in foreign})
        return finish(
            FAILED_STATE, False,
            reason=f"another patcher has been here ({', '.join(kinds)}): "
                   + ", ".join(path for _, path in foreign[:4])
                   + "\n  Two emulators in one process is the one outcome both "
                     "tools forbid: whichever loads second loses. Undo that "
                     "patch first, or pass --force.")
    if foreign and opts.force:
        say(f"continuing over another patcher's work as asked: "
            + ", ".join(path for _, path in foreign[:4]))

    # **Settle the app id before anything is written, and say where it came
    # from.** The operator naming one is the normal case and needs no help; a
    # folder that ships none is the case this exists for, and the answer is in
    # files already sitting in that folder. Resolved here rather than inside
    # `goldberg` so that the store is consulted by the *command*, and a library
    # with no network still patches -- the DLC list is an enrichment and cannot
    # be a gate, or a game that needs no DLC would fail to patch on a bad link.
    appid, sources = _resolve_appid(root, opts.appid)
    if appid:
        if opts.appid:
            say(f"app id {appid}, as asked for")
        else:
            say(f"app id {appid}, from {sources[0]}"
                + (f" (also: {', '.join(sources[1:])})" if len(sources) > 1 else ""))
    else:
        say("no app id anywhere: the emulator will run as appid 0. Pass --appid "
            "if this game has DLC, achievements or cloud saves.")
    dlcs = _resolve_dlcs(appid, say)

    # **A reporter, not a gate.** Its verdict is printed and used for nothing
    # else. It has said "nothing needed" about a game that could not start, and
    # the sentence it used to print about that was false.
    report = prep.scan(root)
    out.detected = report.verdict
    say(f"detected: {report.describe()}")

    # **SteamStub removal, run on every executable and not on the packed ones
    # only.** This is the one thing `autopatch` used to leave out, and leaving it
    # out is what made a packed game come back reported as `patched` and not
    # start -- the one outcome a patcher must not produce.
    #
    # It used to be skipped by a documented decision ("this has no opinion about
    # whether a game is packed"), and the decision was the wrong way round: the
    # alternative is not "detect it and then decide", it is "run it and let it
    # decline". `unpack_directory` walks every executable rather than the ones
    # detection named, and an executable that is not packed costs one PE-header
    # read and no subprocess -- so asking it about a clean game is nearly free and
    # asking it about *every* game is the only version with no blind spot in it.
    #
    # Same policy as `RUNEAutoCracker`, which runs `Steamless.CLI.exe` over every
    # `.exe` it finds and puts the original back when nothing comes out. Ours is
    # the cheaper and safer spelling of it: no subprocess for an unpacked file, and
    # no moving executables into the working directory to run a tool on them.
    #
    # **Skipped for `--dry-run`, which is the only thing that writes here.** It
    # runs before the dry-run return further down, so without this a rehearsal
    # would rewrite the game's executable -- which is the opposite of what a
    # rehearsal is for, and the one way this could have been caught only by
    # running it against something somebody cared about.
    if not opts.restore and not opts.dry_run:
        _changed, _declined, _broken = _strip_stub(root, say)
        out.unpacked = [Path(one).name for one in _changed]

    if opts.restore:
        result = goldberg.restore(root, emit=emit)
        say(result.message)
        return finish(PATCHED if result else FAILED_STATE, bool(result),
                      detail=result.message,
                      reason="" if result else result.message)

    targets = goldberg.api_dlls(root)
    if not targets:
        # **The refusal that names the other command.** Deploying settings into a
        # tree with no DLL to read them is the app 2835570 failure: a patch that
        # changes nothing the game can act on, reported as a patch.
        reason = (f"no steam_api.dll or steam_api64.dll anywhere under {root}, so "
                  f"there is nothing to replace.\n  A game that reaches Steamworks "
                  f"without shipping one needs the emulated client loaded through "
                  f"a proxy, which is a different deployment:\n"
                  f"    zaku fix \"{root}\"")
        try:
            clients = [d for entry in report.needs_client for d in entry.client_dlls]
        except Exception:                        # noqa: BLE001
            clients = []
        if clients:
            reason += (f"\n  This folder imports {', '.join(sorted(set(clients)))}, "
                       f"which is that shape.")
        return finish(FAILED_STATE, False, reason=reason)

    source = Path(opts.gbe_dir) if opts.gbe_dir else engines.gbe_dir()
    problem = engines.gbe_ready(source)
    if problem is not None:
        return finish(FAILED_STATE, False, reason=problem.explain())

    if opts.dry_run:
        where = sorted({str(t.parent.relative_to(root)) or "." for t in targets})
        say(f"would replace {len(targets)} DLL(s) with gbe_fork from {source}: "
            + ", ".join(t.name for t in targets))
        for directory in where:
            say(f"  would write steam_settings/ in {directory}"
                + (f", carrying app id {appid}" if appid
                   else " (no app id known; the emulator would run as appid 0)")
                + (f" and {len(dlcs)} DLC row(s)" if dlcs else ""))
        say("dry run: nothing was written.")
        return finish(DRY_RUN, True,
                      detail=f"would replace {len(targets)} DLL(s)")

    try:
        if opts.patcher == PATCHER_ZAKURO:
            result = _patch_with_zakuro_tool(root, opts, appid=appid, dlcs=dlcs,
                                         emit=emit)
        else:
            result = goldberg.apply(root, gbe=str(source), appid=appid,
                                    force_interfaces=opts.force_interfaces,
                                    dlcs=dlcs, emit=emit)
    except safepath.Outside as exc:
        return finish(FAILED_STATE, False, reason=str(exc))
    say(result.message)
    if not result:
        return finish(FAILED_STATE, False, detail=result.message,
                      reason=result.message)
    out.emulated = list(result.changed)

    # **And then ask whether what landed is whole.** `apply` reports what it did;
    # this reports whether the result can work. They are different questions and
    # only the second one has ever caught anything.
    #
    # **Which question depends on the engine.** `goldberg.verify` asks whether a
    # *gbe_fork* deployment landed -- a `steam_settings/` beside each DLL, an
    # interface list, a matching backup. A RUNE patch configures itself with
    # `steam_emu.ini` and has none of those, so asking it about a RUNE patch
    # reports a correct patch as broken, and the caller cannot tell that apart
    # from a real fault. The RUNE path already asked its own question inside
    # `_patch_with_zakuro_tool`, and asking a second one here would only produce
    # noise on top of it.
    if opts.backend == RUNE_BACKEND:
        return finish(PATCHED, True, detail=result.message)
    problems = goldberg.verify(root)
    if problems:
        for trouble in problems:
            say(f"  ! {trouble}")
        return finish(PATCHED, True,
                      detail=result.message,
                      reason="; ".join(problems))
    return finish(PATCHED, True, detail=result.message)


def _patch_with_zakuro_tool(root: Path, opts: Options, *, appid: int = 0,
                            dlcs=(), emit) -> goldberg.Result:
    """`zakuro-tool` does the swap; this module finishes it.

    Five steps and the order is the whole point, because each one repairs
    something the step before it got wrong or left out. Measured on app 410890:
    `zakuro-tool` alone leaves the game exiting after ~5 s with
    `0xC0000005`, and never reaching `Steamworks initialized`.

    1. **delegate** the deploy -- the copy, the backups, the marker, the exit
       code. That is the part it is good at, and the part with no judgement in it.
    2. **adopt** its backups into this tool's journal, so `--restore` still
       works and so `goldberg` scans Valve's DLL rather than the emulator's.
    3. **scrub** what the `steam_settings/` template brought and this tool would
       never write -- 69 KB of The Dishwasher's `achievements.json` among them.
    4. **`goldberg.apply`**, which is idempotent and is the only code that
       writes `steam_settings/` *beside each replaced DLL*, plus the interface
       list from the game's own file into every one of them. `zakuro-tool` puts
       them at the game root only, and on this title that is the copy the game
       never reads.
    5. **`goldberg.verify`**, which the caller runs and which is the only step
       that can say the result is whole.

    **A delegation that fails is not retried with our own patcher.** The caller
    asked for a specific tool; quietly producing a different patch would make the
    report a lie about what ran.

    `appid` and `dlcs` are handed in rather than re-derived, because the caller
    already settled both against this exact folder and resolving them twice would
    be two chances to disagree with itself.
    """
    import zakurotool as _zt               # noqa: PLC0415 - only when asked for

    delegated = _zt.patch(root, tool=opts.zakuro_dir,
                          gbe=opts.gbe_dir or engines.gbe_dir(),
                          appid=appid, backend=opts.backend,
                          rune_profile=opts.rune_profile,
                          rune_drm=opts.rune_drm, rune_mode=opts.rune_mode,
                          emit=emit)
    if not delegated.ok:
        return goldberg.Result(False, f"zakuro-tool did not patch this folder: "
                                       f"{delegated.message or delegated.code}")
    adopted = _zt.adopt_originals(root, emit=emit)
    if opts.backend == RUNE_BACKEND:
        # **Steps 3 to 5 are gbe_fork's, and they are wrong for a RUNE patch.**
        # The scrub would delete the `steam_emu.ini` the patch just wrote, and
        # `apply` would replace RUNE's DLLs with gbe_fork's -- turning the patch
        # the caller asked for into a different one while still reporting
        # success. So the delegation is adopted and then judged by RUNE's own
        # rules, and nothing else touches the folder.
        problems = _zt.verify_rune(root, profile=opts.rune_profile, emit=emit)
        _zt.note_rune_config_created(root, emit=emit)
        if problems:
            return goldberg.Result(False, "RUNE deployed, but the result is "
                                           "not whole: " + "; ".join(problems),
                                   changed=adopted)
        return goldberg.Result(True, f"applied RUNE ({opts.rune_profile or 'regular'})",
                               changed=adopted)
    scrubbed = _zt.scrub_foreign_settings(root, backend=opts.backend, emit=emit)
    # **And the repair, through the code that already knows how.** `apply` sees
    # the DLLs already replaced, finds the adopted backup, and therefore scans
    # Valve's file rather than the emulator's -- which is the whole reason the
    # adoption happens before this line rather than after it.
    return goldberg.apply(root, gbe=opts.gbe_dir or engines.gbe_dir(),
                           appid=appid, dlcs=dlcs,
                           force_interfaces=opts.force_interfaces, emit=emit)


def crack_zip(directory: Path | str, out_path: Path | str,
              options: Options | None = None, *, emit=log.note) -> Outcome:
    """A crack for a game that must not be touched. Ported from RUNEAutoCracker.

    `zaku crack` packages the patch of a folder that has **already been patched**,
    which means something had to patch it first. `RUNEAutoCracker` has a mode
    this does not: copy what matters to a scratch directory, patch the copy, zip
    the copy's delta, throw the copy away, and leave the real install exactly as
    it was found. That is the only way to produce a crack for a game you are not
    allowed to write to, and it is worth having.

    **What is copied, and why so little.** Not the game -- Higurashi is 505 MiB
    and a Unity title is measured in gigabytes, and none of it is part of a crack.
    Everything the patch reads or replaces: the Steamworks API DLLs at any depth,
    every executable (detection reads them), the game's own `steam_appid.txt`,
    and any `steam_settings/` already present. Relative paths are preserved, so a
    DLL's placement -- which decides which copy a Unity plugin actually loads --
    survives. Copying the whole tree would also copy the answer to "is this
    folder already patched" and make the question unaskable.

    **The scratch directory is per-run and removed even on failure.** Leaving a
    patched copy of a game behind is how a "temporary" directory becomes the
    second install nobody remembers making.

    **A refusal rather than a guess** when the folder holds no DLL: the same
    answer `game()` gives, naming the command that serves that shape, because a
    zip containing nothing is a zip that looks like a crack.
    """
    import crackzip as crackzip_mod         # noqa: PLC0415 - only when asked
    import zaku_scratch                     # noqa: PLC0415

    started = time.time()
    root = Path(directory)
    opts = options or Options()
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
        out.appid = goldberg.appid_of(root) or opts.appid
        return out

    if not root.is_dir():
        return finish(FAILED_STATE, False, reason=f"{root} is not a directory")

    targets = goldberg.api_dlls(root)
    if not targets:
        return finish(FAILED_STATE, False,
                      reason=f"no steam_api.dll or steam_api64.dll anywhere under "
                             f"{root}, so there is nothing to package.\n"
                             f"  A game that reaches Steamworks without shipping "
                             f"one needs the emulated client loaded through a "
                             f"proxy, which is a different deployment:\n"
                             f"    zaku fix \"{root}\"")

    wanted = _stage_set(root, targets)
    say(f"staging {len(wanted)} file(s) from {root} -- the Steamworks DLLs, the "
        f"executables for detection, and the app id; not the game itself")

    with zaku_scratch.scratch() as scratch:
        stage = Path(scratch) / "crack"
        copied = 0
        for relative in sorted(wanted):
            source = root / relative
            target = stage / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            try:
                shutil.copy2(source, target)
                copied += 1
            except OSError as exc:
                return finish(FAILED_STATE, False,
                              reason=f"could not stage {relative}: {exc}")
        say(f"staged {copied} file(s) to {stage}")

        if opts.dry_run:
            say("dry run: the staged copy was not patched and nothing was "
                "written.")
            return finish(DRY_RUN, True, detail=f"would stage {copied} file(s)")

        patched = game(stage, opts, emit=emit)
        out.state, out.ok = patched.state, patched.ok
        out.detected = patched.detected
        out.emulated = list(patched.emulated)
        if not patched.ok:
            return finish(patched.state, False, detail=patched.detail,
                          reason=patched.reason)

        built, message = crackzip_mod.build(stage, out_path, emit=emit)
        if not built:
            return finish(FAILED_STATE, False, detail=message, reason=message)
        destination = Path(out_path)
        size = destination.stat().st_size if destination.is_file() else 0
        with zipfile.ZipFile(destination) as archive:
            entries = len(archive.namelist())
        say(f"wrote {destination} -- {entries} entr(ies), {size:,} bytes")
        return finish(PATCHED, True,
                      detail=f"packaged {entries} file(s) into {destination}")
    # `zaku_scratch` removes the directory here, patched or not.


def _stage_set(root: Path, targets: list[Path]) -> set[str]:
    """The relative paths a crack needs, and nothing else.

    **Executables are included for detection, not for shipping.** `prep.scan`
    reads them to decide what it is looking at, and a stage with no executable in
    it would report "nothing needed" and look like a game that needs no patch.
    They are copied into the scratch directory and deleted with it; `crackzip`
    derives the zip from the journal, and the journal never mentions an
    executable this tool did not replace.
    """
    wanted: set[str] = set()
    for target in targets:
        wanted.add(target.relative_to(root).as_posix())
    for pattern in ("*.exe", "steam_appid.txt"):
        for item in root.rglob(pattern):
            if item.is_file():
                wanted.add(item.relative_to(root).as_posix())
    for settings in root.rglob("steam_settings"):
        if settings.is_dir():
            for item in settings.rglob("*"):
                if item.is_file():
                    wanted.add(item.relative_to(root).as_posix())
    return wanted


def summarise(outcomes: list[Outcome]) -> int:
    """One line per outcome and a count. The exit code.

    `0` when every directory is fine, `1` when anything needs attention. The
    same two answers `fix.summarise` gives, so a caller does not have to learn
    which command it ran to know what the number meant.

    A rehearsal is counted separately and is **not** one of the patched. It
    wrote nothing, so reporting it as a patch would be the same confident wrong
    answer this repository keeps finding: `zaku fix` on app 2835570 returned
    `state: patched`, `detail: nothing to do`, and had written zero files.
    """
    for outcome in outcomes:
        emit_outcome(outcome)
    if not outcomes:
        return 0
    rehearsal = sum(1 for o in outcomes if o.state == DRY_RUN)
    patched = sum(1 for o in outcomes if o.state == PATCHED)
    failed = [o for o in outcomes if o.state == FAILED_STATE]
    log.note("")
    summary = f"{patched} of {len(outcomes)} patched"
    if rehearsal:
        summary += f", {rehearsal} rehearsed and nothing written"
    if failed:
        summary += f", {len(failed)} needing attention"
    log.note(summary)
    return 1 if failed else 0


def emit_outcome(outcome: Outcome) -> None:
    log.note(outcome.describe())


def many(directories: list[Path | str], options: Options | None = None,
         *, emit=log.note, max_running: int = DEFAULT_PARALLEL) -> list[Outcome]:
    """Patch several directories, at most `max_running` at a time.

    Sequential when `max_running` is 1 or less, concurrent otherwise.

    Deliberately *not* built on `fix.many` or `batch`: this command exists to be
    readable end to end, and borrowing either would import the phase reporting,
    the job binding and the queue semantics that make `fix` what it is. A thread
    pool is the whole of what concurrency needs here -- `parallel.py` reaches for
    the same stdlib class rather than for `jobs.JobManager` -- and two workers
    touching two game directories share nothing, because the engines are
    read-only and each game writes only inside itself.
    """
    opts = options or Options()
    dirs = [Path(d) for d in directories]
    if not dirs:
        return []
    limit = max(1, int(max_running or DEFAULT_PARALLEL))
    if len(dirs) == 1 or limit == 1:
        return [game(d, opts, emit=emit) for d in dirs]

    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=limit) as pool:
        # `map` yields in submission order, so the outcomes line up with the
        # directories the caller passed -- which is what makes `summarise`
        # readable.
        return list(pool.map(lambda d: _one(d, opts, emit), dirs))


def _one(directory: Path, options: Options, emit) -> Outcome:
    """`game`, with an exception turned into an outcome rather than a lost run.

    `game` does not raise for anything a game does to it; this is for everything
    else, and it exists because a worker thread that raised would take the whole
    `map` with it and silently return fewer outcomes than directories -- which
    `summarise` would then report as a shorter list, not as a failure.
    """
    try:
        return game(directory, options, emit=emit)
    except BaseException as exc:                   # noqa: BLE001
        outcome = Outcome(game=str(directory))
        outcome.state = FAILED_STATE
        outcome.ok = False
        outcome.reason = f"{type(exc).__name__}: {exc}"
        return outcome


def main(argv: list[str] | None = None) -> int:
    """`python autopatch.py "<game dir>" [--appid N] [--dry-run] [--json]`"""
    import argparse
    import json as _json

    parser = argparse.ArgumentParser(
        prog="autopatch",
        description="Put gbe_fork in a game and say whether it worked. "
                    "Use `zaku fix` for SteamStub, the proxy deployment, or undo.")
    parser.add_argument("game", nargs="+", help="one or more game directories")
    parser.add_argument("--appid", type=int, default=0,
                        help="the Steam app id, for a game that ships no "
                             "steam_appid.txt of its own")
    parser.add_argument("--gbe-dir", default="",
                        help="a gbe_fork build to deploy instead of the vendored one")
    parser.add_argument("--force-interfaces", action="store_true",
                        help="always write steam_interfaces.txt, even where the "
                             "DLL's age says it is unnecessary")
    parser.add_argument("--restore", action="store_true",
                        help="undo, from the journal")
    parser.add_argument("--force", action="store_true",
                        help="patch even though another patcher's work is here")
    parser.add_argument("--max-running", type=int, default=DEFAULT_PARALLEL,
                        help=f"directories at a time (default {DEFAULT_PARALLEL})")
    parser.add_argument("--dry-run", action="store_true",
                        help="say what would be written, and stop")
    parser.add_argument("--json", action="store_true",
                        help="print one JSON object per directory")
    args = parser.parse_args(argv)

    outcomes = many(args.game,
                    Options(appid=args.appid, gbe_dir=args.gbe_dir,
                            force_interfaces=args.force_interfaces,
                            dry_run=args.dry_run, restore=args.restore,
                            force=args.force),
                    max_running=args.max_running)
    if args.json:
        for outcome in outcomes:
            _json.dump(outcome.to_dict(), sys.stdout, indent=2, default=str)
            sys.stdout.write("\n")
        return 1 if any(o.state == FAILED_STATE for o in outcomes) else 0
    return summarise(outcomes)


if __name__ == "__main__":
    raise SystemExit(main())