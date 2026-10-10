"""Running a list of apps through the download pipeline, a few at a time.

One app on its own is `zaku depots 620`. Fifty of them is a different problem:
the output has to stay readable, one app failing must not take the rest with it,
a stop has to be honoured without killing work that is already on disk, and the
end of it has to say plainly what happened to every app.

Those four requirements are what this module is, and each of them has a specific
hardening in it.

**One app's failure does not stop the batch.** A refusal, a missing app id, an
unknown branch, a tool that is not installed -- each fails that app alone. The
alternative, which is what a naive loop does, is that the first app with a
non-zero exit ends the run and the remaining forty-nine never start. The summary
reports every outcome, including the ones that failed and why.

**Output is not interleaved.** Each job's log lines go into that job, not the
terminal. Two downloads writing to one stream produce a log in which no line can
be attributed to a run, and the only useful response to that is to stop reading.
Live progress goes to one redrawn table; the detail behind any app that failed is
printed once, at the end, under that app.

**The table only draws on a terminal.** Redirected, it emits one line per state
change instead. A progress bar repainting with carriage returns turns one batch
into a single unreadable line in a log file, or into thousands of them.

**Stopping is two-stage.** A stop stops *submitting* first; whatever is already
downloading is asked to stop through its own driver, which leaves its partial
work resumable. What it does not do is `kill` the process tree and leave a depot
half-written with no record of how far it got. A second stop gives up
immediately, because at that point the user is telling us the wait is worse than
the mess.
"""

from __future__ import annotations

import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Sequence

import appinfo as appinfo_mod
import depotdownloader
import jobs as jobs_mod
import log
import steamcmd

# How often the live table redraws. Every draw replaces the previous block, so
# this is the cost of the display and nothing else.
REDRAW_INTERVAL = 0.4

# How many log lines of a failed job to show. Enough to see what happened, few
# enough that one app's failure does not bury the other forty-nine outcomes.
FAILURE_LOG_LINES = 12

# The width of the state column, so the table does not jitter as states change
# length between "running" and "cancelled".
STATE_WIDTH = 9


def read_apps(path: str) -> list[str]:
    """App ids or names, one per line. `#` comments and blank lines skipped.

    Blank lines and `#` are the whole comment syntax, on purpose. A list file is
    something people edit by hand and by appending to from a shell loop, and every
    extra bit of syntax is another thing that ends up in a file by accident and
    is then treated as an app id.

    Duplicates are dropped, keeping the first. Asking for the same app twice in
    one batch means two jobs writing the same directory at once, which is a
    corruption bug and not a harmless repeat.
    """
    if path == "-":
        text = sys.stdin.read()
        origin = "standard input"
    else:
        p = Path(path).expanduser()
        try:
            text = p.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            raise SystemExit(f"cannot read the app list {p}: {exc}") from exc
        origin = str(p)

    out: list[str] = []
    seen: set[str] = set()
    for number, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        # A trailing comment on a line with an app on it, since that is what
        # people write. Only when the line does not *start* with a name.
        if " " in line:
            head, _, tail = line.partition("#")
            line = head.strip()
            if not line:
                continue
        key = line.lower()
        if key in seen:
            log.warn(f"{origin}:{number}: {line!r} is already in the list; "
                     f"skipping it (two jobs writing one directory corrupts it)")
            continue
        seen.add(key)
        out.append(line)
    return out


@dataclass
class Options:
    """Everything one batch run needs to know, in one object.

    Passed whole into every job rather than unpacked into a worker's signature.
    Passing fourteen names by hand is how a helper ends up receiving thirteen,
    and nothing notices until the code path that uses the missing one runs.
    """

    via: str = "depots"
    branch: str = appinfo_mod.DEFAULT_BRANCH
    root: Path = field(default_factory=lambda: Path.home() / "zakuro-depots")
    include_shared: bool = False
    validate: bool = False
    max_threads: int = 0
    dry_run: bool = False
    # Flags handed straight to DepotDownloaderMod, already resolved by
    # `zakuro_cli.depots_extra_flags`. **One field rather than eleven, and the
    # reason is a bug.** `zaku batch` declared `--cellid`, `--lancache`, `--os`,
    # `--osarch`, `--all-platforms`, `--all-languages`, `--all-archs`,
    # `--manifest-only`, `--verify-all`, `--branch-password` and `--beta-password`,
    # and read **none** of them: `Options` had no field for any, so every one was
    # accepted, validated as a real flag, and dropped. A flag that is accepted and
    # ignored is worse than a flag that is missing, because the operator has
    # evidence the tool heard them.
    #
    # Carrying the finished list keeps this module independent of the CLI's
    # argparse shape, and means a flag added to `depots_extra_flags` reaches batch
    # without touching this dataclass -- which is what stops the drift recurring.
    extra: Sequence[str] = ()
    # The executables, or None to let each driver search. Carried here rather
    # than read from a global because a batch is exactly the case where "the one
    # I meant" and "the one on PATH" must not be confused: fifty apps all
    # launching the wrong binary is fifty wasted downloads.
    steamcmd_exe: Any = None
    depotdownloader_exe: Any = None
    resolve: Callable[[str], tuple[int, str]] | None = None
    load_info: Callable[[int], appinfo_mod.AppInfo] | None = None
    free_space: Callable[[Path, int], None] | None = None
    # 0 means "unknown", which the display renders as indeterminate rather than
    # as a bar stuck at nothing.
    estimate: Callable[[appinfo_mod.AppInfo, Sequence[appinfo_mod.Depot]], int] \
        | None = None
    # Patch the downloaded game before the job reports success. Off by default so
    # `zaku batch` keeps doing exactly what it did, and this flag is the only
    # thing that can turn the path on.
    fix: bool = False
    # `fix.Options`, carried whole rather than unpacked into a signature here, for
    # the same reason as everything else in this object.
    fix_options: Any = None
    # Called as (game_dir, fix.Options) and returning a `fix.Outcome`. Injected
    # rather than imported so this module does not depend on the patch half, and so
    # the chain can be driven in a test without either engine present.
    apply_fix: Callable[[Path, Any], Any] | None = None
    # The per-game fixes half, same reasoning and same shape.
    #
    # `fix_lookup` is called as `(appid) -> list`, **before** the depots: the
    # operator asked for the fixes to be looked up first and applied after the
    # patch, and doing the lookup early is what makes the order observable --
    # a multi-gigabyte download that starts without the operator being able to
    # ask what fix exists for it is the arrangement the plan rules out.
    #
    # `apply_fixes` is called as `(game_dir, fix.Options, fixes) -> (str, list)`
    # and returns the phrase for the job's line **and the ids it actually wrote**.
    # Both, rather than the phrase alone, because the ids cannot be derived here
    # and guessing them was wrong: a fix carrying no `fix` slot is skipped, and a
    # list taken from the catalogue names it as applied anyway. The phrase was
    # honest and the `--json` field beside it was not, which is the arrangement
    # this repo treats as the serious kind of wrong. It runs **after** `apply_fix`,
    # because where the two overlap the fix wins: a voices38-class fix replaces
    # `steam_api64.dll` outright, and that is what it is for.
    fix_lookup: Callable[[int], list] | None = None
    apply_fixes: Callable[[Path, Any, list], tuple[str, list[str]]] | None = None
    # True when the operator wants the fixes applied as part of the same queue.
    # Separate from `fix` because the two are independent: patching a game is
    # always safe and needs nothing from the network, while a fix overwrite is
    # one-way and needs a token to fetch, so the default is off for both.
    apply_game_fixes: bool = False

    def __post_init__(self) -> None:
        self.root = Path(self.root).expanduser()


@dataclass
class Outcome:
    """What happened to one app.

    `detail` and `reason` are separate on purpose. A job carries two pieces of
    text: what it *did* on success, and why it *stopped* on failure -- and they
    live in different fields (`Job.result` and `Job.error`). Reading a success
    summary out of `Job.error` gave an empty string for every app that worked,
    which is how the batch report ended up saying nothing at all about the runs
    that were fine.
    """

    app: str = ""
    appid: int = 0
    name: str = ""
    state: str = jobs_mod.QUEUED
    dest: str = ""
    depots: list[int] = field(default_factory=list)
    bytes_on_disk: int = 0
    seconds: float = 0.0
    detail: str = ""
    reason: str = ""
    log: list[str] = field(default_factory=list)
    # The patching half, kept separate from `state` rather than folded into it.
    #
    # A download that succeeded and a patch that failed is a real and common
    # outcome, and one field cannot hold it honestly: mark the job failed and the
    # operator thinks the download is gone; mark it done and the operator thinks
    # the game works. So `state` stays the download's answer and `fix_state` is
    # the patch's, and the report shows them in separate columns.
    fix_state: str = ""
    fix_detail: str = ""
    fix_reason: str = ""
    detected: str = ""
    unpacked: list[str] = field(default_factory=list)
    emulated: list[str] = field(default_factory=list)
    # The per-game fixes half, in its own fields for the same reason
    # `fix_state` is: a download, a patch and a fix can each succeed or fail
    # independently, and one column cannot hold three answers honestly. What a fix
    # did is not part of what a patch did, and folding it in would make a game
    # patched-then-fixed indistinguishable from one patched alone.
    fixes_found: int = 0
    fixes_applied: list[str] = field(default_factory=list)
    fixes_reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "app": self.app,
            "appid": self.appid,
            "name": self.name,
            "state": self.state,
            "dest": self.dest,
            "depots": list(self.depots),
            "bytes_on_disk": self.bytes_on_disk,
            "seconds": round(self.seconds, 1),
            "detail": self.detail,
            "reason": self.reason,
            "fix_state": self.fix_state,
            "fix_detail": self.fix_detail,
            "fix_reason": self.fix_reason,
            "detected": self.detected,
            "unpacked": list(self.unpacked),
            "emulated": list(self.emulated),
            "fixes_found": self.fixes_found,
            "fixes_applied": list(self.fixes_applied),
            "fixes_reason": self.fixes_reason,
            "log": list(self.log),
        }


# --------------------------------------------------------------- the workers

def make_worker(options: Options, creds: steamcmd.Credentials,
                cancel) -> Callable[[jobs_mod.Job], str]:
    """Build the function each job runs.

    Returns a function rather than taking one, because a `JobManager.submit`
    signature takes `(index, title, work)` and the per-run state -- credentials,
    the cancel flag, the options -- would otherwise be closed over by hand in
    two places that could then disagree.
    """

    def work(job: jobs_mod.Job) -> str:
        started = time.time()
        app = job.title
        if options.resolve is None or options.load_info is None:
            raise SystemExit("batch has no way to resolve an app; this is a bug")
        appid, name = options.resolve(app)
        if not appid:
            raise SystemExit(
                f"{app!r} does not resolve to an app id. Pass a numeric id, or "
                f"give the game name the store knows it by."
            )
        job.appid = appid
        job.payload["name"] = name
        jobs_mod.checkpoint("app info")

        # **The fix lookup, before a single byte moves.** 404 -- "this title has
        # no published fix" -- is the answer for most of Steam and is recorded as
        # zero rather than as a failure. A service that cannot be reached is
        # recorded as a reason and also as zero, because a catalogue outage must
        # not stop fifty downloads that have nothing to do with it.
        if options.fix_lookup is not None:
            try:
                found = options.fix_lookup(appid)
            except Exception as exc:  # noqa: BLE001 - a catalogue is not a download
                job.payload["fixes"] = []
                job.payload["fixes_reason"] = f"{type(exc).__name__}: {exc}"
                log.note(f"{appid}: could not ask about fixes ({exc})")
            else:
                job.payload["fixes"] = list(found)
                if found:
                    job.payload["fixes_found"] = len(found)
                    log.note(f"{appid}: {len(found)} published fix(es)")

        info = options.load_info(appid)
        if name and not info.name:
            info.name = name

        if options.via == "depots":
            line = _work_depots(job, options, creds, cancel, info, started)
        else:
            line = _work_app(job, options, creds, cancel, info, started)
        return _chain_fix(job, options, line)

    return work


def _chain_fix(job: "jobs_mod.Job", options: Options, download_line: str) -> str:
    """Patch what was just downloaded, if `--fix` was asked for.

    The patch runs after the download has finished, never before, and never
    instead of it: a failure here leaves the downloaded game exactly where it is
    and is recorded on the job rather than raised. The download is the expensive
    half and the one the operator definitely wanted, so a patching problem must
    not be able to throw it away or be mistaken for it.

    A job that failed to download is not patched -- there is nothing at
    `job.payload["dest"]` -- and the failure is left as the job's outcome.

    **Both early returns still hand off to `_chain_fixes`.** `--fix` and
    `--game-fixes` are independent: patching is safe and needs no credential,
    while a fix overwrite is one-way and its download needs a token, so the
    default is off for both but neither implies the other. Returning straight
    through on `not options.fix` would have made `--game-fixes` a flag that does
    nothing unless `--fix` was also passed, which is a flag that lies.
    """
    if not options.fix:
        return _chain_fixes(job, options, None, download_line)
    dest = job.payload.get("dest")
    # `not dest` is the whole guard. This also read `job.state == jobs_mod.FAILED`,
    # which can never be true here: `JobManager._run` sets RUNNING before it calls
    # `work()`, and only assigns a terminal state after `work` returns -- so `_chain_fix`
    # runs while the job is still RUNNING. It read like protection that was not there.
    #
    # `not dest` is sufficient, not merely the remainder. Both workers raise
    # `JobCancelled` or `SystemExit` before returning on a failure, so a failed
    # download never reaches this line at all; and `_work_app` sets `dest` before
    # downloading, so `not dest` is not what catches that path either -- the raise is.
    if not dest:
        return _chain_fixes(job, options, None, download_line)

    job.set_phase("patching")
    carried: Any = None
    try:
        # The appid from the lua that just downloaded this game, carried across
        # rather than re-derived. A depot does not always ship `steam_appid.txt`
        # (DRAMAtical's does, Dressmaker's does not), and here the number is
        # already known because the job that fetched the game was told it. The
        # copy is because `fix_options` is shared by every job in the queue: two
        # games in one batch must not inherit each other's appid.
        import dataclasses

        fix_options = options.fix_options
        if fix_options is not None and job.appid:
            fix_options = dataclasses.replace(fix_options, appid=job.appid)
        # Carried out of the `try` so the fixes half can still use it. A patch
        # that failed is not a reason to skip the fix: a voices38-class fix
        # replaces `steam_api64.dll` with a build that answers Steamworks itself,
        # so on a title where the patch failed the fix may be the whole remedy.
        carried = fix_options
        outcome = options.apply_fix(Path(dest), fix_options)
    except Exception as exc:  # noqa: BLE001 - a patch problem is not a download one
        job.payload["fix_state"] = "failed"
        job.payload["fix_reason"] = f"{type(exc).__name__}: {exc}"
        # The patch failed; the fix still gets its turn, and the line says both,
        # because "patching failed" alone would read as "nothing was tried".
        return _chain_fixes(job, options, carried,
                            download_line + "; patching failed")

    data = outcome.to_dict() if hasattr(outcome, "to_dict") else {}
    job.payload["fix_state"] = data.get("state", "")
    job.payload["fix_detail"] = data.get("detail", "")
    job.payload["fix_reason"] = data.get("reason", "")
    job.payload["detected"] = data.get("detected", "")
    job.payload["unpacked"] = data.get("unpacked", [])
    job.payload["emulated"] = data.get("emulated", [])
    if not data.get("ok", True):
        return download_line + f"; patching did not finish ({data.get('reason')})"
    return _chain_fixes(job, options, fix_options, download_line
                        + "; " + (data.get("detail") or "nothing to patch"))


def _chain_fixes(job: "jobs_mod.Job", options: Options, fix_options: Any,
                 line: str) -> str:
    """Apply a per-game fix, after the patch. Separate from `_chain_fix` on purpose.

    **After**, and not instead of. `zaku fix` answers the Steamworks API and
    unpacks SteamStub; a fix supplies what Steamworks never carried. Where they
    overlap -- which is measurable, not theoretical: the reference implementation's
    own record for app 2161700 lists six `steam_api64.dll` replacements and nine
    `steam_settings/` additions -- **the fix wins**, and it is meant to. Running it
    first would mean gbe_fork overwrote the fix's own build seconds later.

    **Never instead of the patch, and never before the download.** A fix that fails
    is appended to the line and recorded on the job; the download's `state` is not
    touched, because a downloaded game with an unapplied fix is still a successful
    download and marking it otherwise would throw away the expensive half.

    Separate function rather than a few more lines in `_chain_fix` because the two
    have different guards, different failure vocabulary and different injection
    points, and one function doing both is how a reader stops being able to tell
    which half refused.
    """
    if not options.apply_game_fixes or options.apply_fixes is None:
        return line
    available = job.payload.get("fixes") or []
    if not available:
        return line
    dest = job.payload.get("dest")
    if not dest:
        return line

    try:
        phrase, applied = options.apply_fixes(Path(dest), fix_options, available)
    except Exception as exc:  # noqa: BLE001 - a fix problem is not a download one
        job.payload["fixes_reason"] = f"{type(exc).__name__}: {exc}"
        return line + "; no fix applied"

    # The ids the caller says it wrote, not the ids the catalogue offered. A fix
    # with no `fix` slot, or one whose download could not be keyed, is named in
    # the phrase as not applied and must not appear here.
    job.payload["fixes_applied"] = [str(i) for i in applied]
    if not applied:
        job.payload.setdefault("fixes_reason", "no fix applied")
    return line + (f"; {phrase}" if phrase else "")


def _work_depots(job: jobs_mod.Job, options: Options, creds, cancel,
                 info: appinfo_mod.AppInfo, started: float) -> str:
    branch = options.branch or appinfo_mod.DEFAULT_BRANCH
    if branch not in info.branches:
        raise SystemExit(
            f"app {info.appid} has no branch {branch!r}. It has: "
            f"{', '.join(info.branches)}"
        )

    chosen, skipped = depotdownloader.build_plan(
        info.appid, info.depots, options.root, branch=branch,
        include_shared=options.include_shared)
    for reason in skipped:
        job.append(f"  skipping {reason}")
    if not chosen:
        raise SystemExit(
            f"nothing to download for {info.appid} on branch {branch!r}. "
            f"`zaku info {info.appid} --all` shows what it has."
        )

    dest = appinfo_mod.destination(options.root, info.appid,
                                  info.installdir, info.name)
    total = sum(d.maxsize for d in chosen)
    # Set the denominator before anything else, so the bar is measured against
    # something from the first frame rather than sitting at zero and then
    # jumping.
    job.set_progress(0, total or 0)
    job.set_phase(f"{len(chosen)} depot(s) on {branch}")

    if options.dry_run:
        return f"would fetch {len(chosen)} depot(s), about {human(total)}"

    if options.free_space is not None:
        options.free_space(dest, total)
    jobs_mod.checkpoint()

    result = depotdownloader.download(
        info.appid, chosen, dest, branch=branch, creds=creds,
        exe=options.depotdownloader_exe,
        max_threads=options.max_threads, validate=options.validate,
        extra=options.extra,
        cancel=cancel,
        report=lambda size: job.set_progress(size, total or 0),
        log_to=str(options.root / "logs" / f"depots-{info.appid}.log"))
    jobs_mod.checkpoint()

    job.payload["depots"] = result.depots
    job.payload["dest"] = str(dest)
    job.set_progress(result.bytes_on_disk, total or result.bytes_on_disk)

    if result.cancelled:
        raise jobs_mod.JobCancelled()
    if not result.ok:
        raise SystemExit(result.refused or f"DepotDownloader exited {result.code}")
    return (f"{len(result.depots)} depot(s), {human(result.bytes_on_disk)} "
            f"in {time.time() - started:.0f}s")


def _work_app(job: jobs_mod.Job, options: Options, creds, cancel,
              info: appinfo_mod.AppInfo | None, started: float) -> str:
    appid = job.appid
    name = (info.name if info else "") or str(job.payload.get("name") or "")
    dest = appinfo_mod.destination(options.root, appid,
                                  info.installdir if info else "", name)
    job.set_phase("app_update")
    job.payload["dest"] = str(dest)

    if options.dry_run:
        return f"would app_update {appid} into {dest.name}"

    if options.free_space is not None and info is not None:
        options.free_space(dest, info.total_size())
    jobs_mod.checkpoint()

    result = steamcmd.app_update(
        appid, dest, branch=options.branch, validate=options.validate,
        creds=creds, exe=options.steamcmd_exe, cancel=cancel,
        report=lambda size: job.set_progress(size, job.total or size),
        log_to=str(options.root / "logs" / f"app-{appid}.log"))
    jobs_mod.checkpoint()

    job.set_progress(result.bytes_on_disk, result.bytes_on_disk)
    if result.cancelled:
        raise jobs_mod.JobCancelled()
    if not result.ok:
        raise SystemExit(result.refused or f"steamcmd exited {result.code}")
    return (f"{human(result.bytes_on_disk)} in {time.time() - started:.0f}s")


# ----------------------------------------------------------------- rendering

def human(count: int) -> str:
    """A size a person can read."""
    step = 1024.0
    value = float(max(int(count), 0))
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if value < step or unit == "TiB":
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.2f} {unit}"
        value /= step
    return f"{value:.2f} TiB"


def bar(fraction: float, width: int = 18) -> str:
    """A bar, or a moving marker when there is no denominator.

    An indeterminate download is not a bar stuck at zero. A bar at 0% for an hour
    reads as "hung"; a marker that moves says "working, size unknown", which is
    the truth -- SteamCMD does not say how big a title is until it has written
    it.
    """
    if fraction < 0:
        spin = "|/-\\"[int(time.time() * 8) % 4]
        return spin.center(width, " ")
    filled = int(max(0.0, min(fraction, 1.0)) * width)
    return "#" * filled + "-" * (width - filled)


def _state_word(job: jobs_mod.Job) -> str:
    return job.state[:STATE_WIDTH].ljust(STATE_WIDTH)


def render_table(jobs: Sequence[jobs_mod.Job], width: int) -> str:
    """The live block. One string, so a test can assert on it."""
    rows = [f"  {_state_word(j)}  {bar(j.fraction)}  "
            f"{_title(j)}  {_detail(j)}" for j in jobs]
    done = sum(1 for j in jobs
               if j.state not in (jobs_mod.QUEUED, jobs_mod.RUNNING))
    header = f"  {done}/{len(jobs)} finished"
    return "\n".join([header, *rows])


def _title(job: jobs_mod.Job) -> str:
    name = str(job.payload.get("name") or "")
    return (name or job.title)[:32]


def _detail(job: jobs_mod.Job) -> str:
    if job.state == jobs_mod.RUNNING:
        phase = job.phase or "working"
        if job.total:
            return f"{phase}  {human(job.done)}/{human(job.total)}"
        return f"{phase}  {human(job.done)}"
    if job.state == jobs_mod.DONE:
        return job.result or "done"
    if job.state == jobs_mod.FAILED:
        return (job.error or "failed")[:80]
    if job.state == jobs_mod.CANCELLED:
        return "stopped"
    return job.phase or ""


class Display:
    """The live table, or one line per state change.

    `tty` decides which, and it is not a style setting. The table repaints with
    carriage returns, which in a redirected stream or a CI log is one enormous
    unreadable line -- so a non-tty gets line-per-change, which is the thing that
    is actually useful when nobody is watching.
    """

    def __init__(self, tty: bool, stream=None) -> None:
        self.tty = tty
        self.stream = stream
        self._painted = 0
        self._seen: dict[str, str] = {}

    def update(self, jobs: Sequence[jobs_mod.Job]) -> None:
        if self.stream is None:
            return
        if self.tty:
            self._table(jobs)
        else:
            self._changes(jobs)

    def _table(self, jobs: Sequence[jobs_mod.Job]) -> None:
        block = render_table(jobs, 80)
        pad = " " * max(0, self._painted - len(block) + 1)
        self.stream.write("\r" + block + pad)
        self.stream.flush()
        self._painted = block.count("\n") + 1

    def _changes(self, jobs: Sequence[jobs_mod.Job]) -> None:
        for job in jobs:
            state = f"{job.state}:{job.phase}"
            if self._seen.get(job.id) == state:
                continue
            self._seen[job.id] = state
            self.stream.write(f"{job.state:>9}  {_title(job)}"
                              f"{'  ' + _detail(job) if job.state not in (jobs_mod.QUEUED,) else ''}\n")
        self.stream.flush()

    def clear(self) -> None:
        if self.stream is None or not self.tty or not self._painted:
            return
        self.stream.write("\r" + " " * 200 + "\r")
        self.stream.flush()
        self._painted = 0


# ------------------------------------------------------------------- running

def run(apps: Sequence[str], options: Options, creds: steamcmd.Credentials,
        max_running: int = 2, cancel=None, stream=None,
        tty: bool = False) -> list[Outcome]:
    """Run every app through the queue. Returns one outcome per app, in order.

    `cancel` is a callable. Stopping sets whatever it watches, which stops new
    submissions and asks the running drivers to stop; already-downloaded bytes
    stay where they are.
    """
    if not apps:
        raise SystemExit("the app list is empty")

    cancel = cancel or (lambda: False)
    manager = jobs_mod.JobManager(max_running=max_running)
    work = make_worker(options, creds, cancel)
    display = Display(tty=tty, stream=stream)

    submitted: list[jobs_mod.Job] = []
    index = 0
    try:
        while index < len(apps):
            if cancel():
                remaining = len(apps) - index
                if remaining:
                    log.warn(f"stop requested; not starting the remaining "
                             f"{remaining} app(s)")
                break
            job = manager.submit(index + 1, apps[index], work)
            submitted.append(job)
            index += 1
            # Wait for room rather than submitting everything at once. The queue
            # enforces the cap anyway, but a queue of five hundred is five
            # hundred jobs holding a reference to their options; and a job that
            # has not started yet should not have started its own resolution.
            while len(manager.active()) >= max(1, max_running):
                display.update(submitted)
                time.sleep(REDRAW_INTERVAL)
            display.update(submitted)

        while manager.active():
            display.update(submitted)
            time.sleep(REDRAW_INTERVAL)
        display.update(submitted)
    finally:
        display.clear()

    return [outcome_for(job, apps[index]) for index, job in enumerate(submitted)]


def outcome_for(job: jobs_mod.Job, app: str) -> Outcome:
    """One job as an outcome, with the log kept for a failure.

    The log is *kept* rather than printed live for every app -- it is only
    printed for the ones that failed, at the end. Two apps downloading at once
    cannot both have their logs interleaved into a readable stream, so the
    detail is attached to the app it belongs to and shown under it.
    """
    return Outcome(
        app=app,
        appid=job.appid,
        name=str(job.payload.get("name") or ""),
        state=job.state,
        dest=str(job.payload.get("dest") or ""),
        depots=list(job.payload.get("depots") or []),
        bytes_on_disk=job.done,
        seconds=job.seconds,
        detail=job.result,
        reason=job.error,
        fix_state=str(job.payload.get("fix_state") or ""),
        fix_detail=str(job.payload.get("fix_detail") or ""),
        fix_reason=str(job.payload.get("fix_reason") or ""),
        fixes_found=int(job.payload.get("fixes_found") or 0),
        fixes_applied=list(job.payload.get("fixes_applied") or []),
        fixes_reason=str(job.payload.get("fixes_reason") or ""),
        detected=str(job.payload.get("detected") or ""),
        unpacked=list(job.payload.get("unpacked") or []),
        emulated=list(job.payload.get("emulated") or []),
        log=list(job.log[-FAILURE_LOG_LINES:]) if job.state != jobs_mod.DONE else [],
    )


def summarise(outcomes: Sequence[Outcome]) -> dict[str, int]:
    """Counts per state. The first line of the report."""
    counts = {state: 0 for state in (jobs_mod.DONE, jobs_mod.FAILED,
                                     jobs_mod.CANCELLED, jobs_mod.QUEUED,
                                     jobs_mod.RUNNING)}
    for outcome in outcomes:
        counts[outcome.state] = counts.get(outcome.state, 0) + 1
    return counts


def print_report(outcomes: Sequence[Outcome], stream=None) -> None:
    """What happened, one line per app, then the failures in full.

    Ordered by state rather than by input order, because the point of this
    section is to answer "what do I need to deal with", and burying a refusal
    under forty successes is how a refusal gets re-run by hand.
    """
    out = stream
    if out is None:
        return
    counts = summarise(outcomes)
    for outcome in outcomes:
        if outcome.state == jobs_mod.DONE:
            mark = "ok"
            detail = outcome.detail or human(outcome.bytes_on_disk)
        elif outcome.state == jobs_mod.FAILED:
            mark, detail = "FAIL", outcome.reason
        elif outcome.state == jobs_mod.CANCELLED:
            mark, detail = "stopped", outcome.detail
        else:
            mark, detail = outcome.state, outcome.reason
        label = f"{outcome.appid or outcome.app}"
        if outcome.name:
            label += f"  {outcome.name}"
        out.write(f"{mark:>9}  {label}\n")
        if detail:
            out.write(f"{'':>9}  {detail[:100]}\n")

    for outcome in outcomes:
        if outcome.state != jobs_mod.FAILED or not outcome.log:
            continue
        out.write(f"\n--- {outcome.appid or outcome.app} "
                  f"{outcome.name or ''} ".rstrip() + "-" * 20 + "\n")
        for line in outcome.log:
            out.write(f"  {line}\n")

    out.write(
        f"\n{counts.get(jobs_mod.DONE, 0)} ok, "
        f"{counts.get(jobs_mod.FAILED, 0)} failed, "
        f"{counts.get(jobs_mod.CANCELLED, 0)} stopped, "
        f"{len(outcomes)} total\n")

    # The patching half, counted separately from the download half, because a
    # downloaded game that would not patch is not a failed download. Rolling the
    # two into one total would either hide the games that need attention or claim
    # more went wrong than did.
    patched = [o for o in outcomes if o.fix_state]
    if patched:
        unfixed = [o for o in patched if o.fix_state != "patched"]
        out.write(f"{len(patched) - len(unfixed)} patched, "
                  f"{len(unfixed)} not patched, of {len(outcomes)} total\n")
        for outcome in unfixed:
            out.write(f"{'':>9}  {outcome.appid or outcome.app}  "
                      f"{outcome.detected or outcome.fix_state}"
                      f"{'  ' + outcome.fix_reason if outcome.fix_reason else ''}"
                      "\n")
    # The fixes half, counted on its own line again. A fix is not a patch: it is
    # one-way, it overwrites files the patch wrote, and a game whose fix failed is
    # still a successfully downloaded and patched game. Folding it into the totals
    # above would make those totals wrong in both directions at once.
    applied = [o for o in outcomes if o.fixes_applied]
    if applied:
        missed = [o for o in applied if o.fixes_reason]
        out.write(f"{len(applied) - len(missed)} with a fix applied, "
                  f"{len(missed)} not, of {len(outcomes)} total\n")
        for outcome in missed:
            out.write(f"{'':>9}  {outcome.appid or outcome.app}  "
                      f"{outcome.fixes_reason}\n")
    out.flush()


def free_space_for(dest: Path, needed: int) -> None:
    """Refuse to start when the disk plainly cannot hold the download.

    Raises rather than warning, because this is the one failure that gets worse
    the longer it is left alone -- it fills a filesystem, and the next thing that
    runs on that filesystem fails for an unrelated reason. A `None` answer means
    "could not tell" and is not a reason to stop.
    """
    if needed <= 0:
        return
    free = steamcmd.free_bytes(dest)
    if free is None:
        return
    if free < needed:
        raise SystemExit(
            f"{dest} has {human(free)} free and this wants about "
            f"{human(needed)}"
        )
