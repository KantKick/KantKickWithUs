"""Jobs: one app's download, made observable and stoppable.

The pipeline in `zakuro_cli` is not rebuilt here. It is *listened* to. Every
phase of it announces itself with `step()`, narrates itself through `log`, and
the downloaders report bytes, so a job is those three things collected:

  - the phase name, from `step()`, which also gives the natural place to check
    for cancellation. Every phase begins with one, so a stop requested during a
    three-hour depot download is honoured at the next boundary rather than
    after the whole job.
  - the log, from every module's `note`/`warn`.
  - bytes, speed and ETA, from the downloader's own progress object.

That means the console and any future browser are reading the same model rather
than one of them being a translation of the other, so a fix in the pipeline shows
up everywhere for free.

A job runs on its own thread. The active job is kept in a thread-local, so two
apps downloading at once cannot have one app's log lines land in the other's.

**The concurrency limit is disk, not the network.** The sibling tool's limit
exists because a file-share host throttles per IP; here the limit is that each
run wants room for its own depot contents, and ten of those at once on one disk
is how a run fills the filesystem instead of downloading. Depot contents for
modern titles are tens of gigabytes, so the default is small and deliberately
so.
"""

from __future__ import annotations

import fnmatch
import threading
import time
import traceback
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable

import log

QUEUED = "queued"
RUNNING = "running"
DONE = "done"
FAILED = "failed"
CANCELLED = "cancelled"

# How many runs may be in flight at once, unless told otherwise. Two, because
# each holds a whole game's worth of files on the same filesystem and the point
# of running them concurrently is overlapping network waits, not overlapping
# writes.
DEFAULT_MAX_RUNNING = 2


def _env_int(name: str, default: int) -> int:
    import os
    raw = os.environ.get(name, "").strip()
    return int(raw) if raw.isdigit() and int(raw) > 0 else default


# How much log a job keeps. A depot download redraws a progress line constantly
# and the downloader itself is filtered (see `depotdownloader.download`, which
# forwards only meaningful lines), but an unbounded log is still a memory leak.
MAX_LOG_LINES = 500

# How much of it a serialiser carries. `fix.Outcome` sends the whole thing and
# `batch` sends a tail only on failure; this is the third serialiser, and it is
# the one both front ends read on every change, so it carries a bounded tail.
LOG_TAIL_LINES = 80

# The ceiling on a quiet stream. A line wakes a reader, but bytes do not --
# `set_progress` deliberately does not touch, because a depot download advances in
# chunks and a wake per chunk would serialise a snapshot a few hundred times a
# second. So a stream that has heard nothing for this long sends the reading
# anyway, which is what keeps a bar moving through a long download. It is the
# same number the browser route used to sleep for; the difference is that it is
# now the *worst* case rather than the only case.
STREAM_INTERVAL = 0.4

# The bar, as a position in the job rather than as a byte ratio.
#
# **Two ladders, because a job can be either half of the pipeline and the halves
# do not take the same time.** One merged ladder was tried and it is wrong in a
# way a check caught: `zaku batch --fix` runs the download and the patch inside
# *one* job, so a single ladder would have to put the patch phases after the
# download phases, and a fix-only job would then open at a quarter done having
# done none of it. The reverse mistake is worse: merging the other way sends the
# bar from 0.88 back to 0.04 in front of the operator, which is the one thing a
# progress bar must never do.
#
# So each half gets its own 0..1, chosen by which half owns the phase the job is
# currently in. A `batch` job crosses from the first to the second at `patching`,
# which is where `batch.py` hands over, so the reset is always accompanied by the
# phase name changing to say why.
#
# The names are the ones the pipeline actually passes to `set_phase`, written
# with `*` where the emitter interpolates something -- `fix` announces
# `unpacking <file>` and `batch` announces `depot <id> (<role>)`. A name that is
# not matched by any of these falls back rather than erroring, but that is the
# kind of drift that makes a bar quietly wrong, so `zaku_check` derives the
# emitted set from the call sites and fails on anything undeclared.

_LADDER_DOWNLOAD = (
    ("building the plan", 0.03),
    # `zaku scan`, which is what the web front end runs first. It reads and
    # writes nothing, so it is one rung and then it is over.
    ("scanning", 0.05),
    ("fetching the package", 0.06),
    ("resolving depot keys", 0.10),
    ("asking Steam for depot keys", 0.12),
    ("would download", 0.14),
    # The download itself: the one phase with a byte count, so the only one that
    # slides. It gets most of the bar because it is most of the time.
    ("downloading * depot(s)", 0.18),
    ("depot * (*)", 0.88),
    ("verifying", 0.90),
    ("app_update", 0.94),
    ("* depot(s) on *", 0.96),
    # Deliberately at 1.0. The last rung is *meant* to be the end, and
    # `_NOT_DONE` is what stops a job that fails while announcing it from
    # claiming completion. With the table topping out below the ceiling instead
    # the clamp never bound and was dead code -- a guard that could not be shown
    # red, which is the thing this repository deletes rather than keeps.
    ("done", 1.0),
)

_LADDER_FIX = (
    # `zaku fix`'s own entry phase, from the CLI rather than from `fix.py`.
    ("fixing", 0.02),
    ("checking for another patcher", 0.04),
    ("detecting what needs fixing", 0.12),
    ("checking the engines", 0.20),
    # Unpacking a packed executable is minutes of work and reports no bytes at
    # all, so it is given a wide span of its own rather than a point.
    ("unpacking *", 0.30),
    # `zaku fix --drm steamstub`. Its own rung rather than sharing "unpacking",
    # because the two methods do different work at very different costs: this one
    # copies a 300 KB DLL and never rewrites an executable, so giving it the
    # span reserved for minutes of unpacking would leave the bar crawling while a
    # copy finishes.
    ("removing SteamStub by proxy", 0.34),
    ("re-detecting", 0.62),
    ("applying gbe_fork", 0.72),
    ("deploying the proxy", 0.90),
    ("restoring", 0.92),
    # `zaku crack`. Its phase is the summary of what it is about to package, so
    # the shape is "<describe()> for appid <id>" and the describe() is a count
    # and a byte total that change with the game.
    ("* for appid *", 0.94),
    ("dry run: no zip was written", 0.96),
)

# The handover, and the end. `patching` is where `batch` gives up its own phases
# and calls into `fix`, so it belongs to neither ladder and is what switches.
# It is exported because a check has to be able to say "this one is mapped to
# nothing on purpose", which is a different claim from "this one was forgotten".
HANDOFF = "patching"

# Where each declared phase puts the job, and how much of its ladder's bar the
# phase may slide across. A span of 0 means the phase is a point rather than a
# range: the bar moves when the phase changes and nowhere inside it.
PHASE_AT: dict[str, float] = {}
PHASE_SPAN: dict[str, float] = {}
PHASE_LADDER: dict[str, str] = {}
for _ladder_name, _table in (("download", _LADDER_DOWNLOAD),
                             ("fix", _LADDER_FIX)):
    for _index, (_name, _at) in enumerate(_table):
        PHASE_AT[_name] = _at
        PHASE_LADDER[_name] = _ladder_name
        _next = _table[_index + 1][1] if _index + 1 < len(_table) else 1.0
        PHASE_SPAN[_name] = max(0.0, _next - _at)

# Where a phase nobody declared sits: the floor, which reads as "not far yet"
# rather than as "nothing has happened". Never 0 for a running job.
_FALLBACK_AT = 0.04

# The ceiling for everything that is not `DONE`. A bar that reaches 1.0 is a
    # claim that the work finished, and only one state can make that claim -- so
    # the last rung of each ladder sits at 1.0 and this clamps it back for every
    # state that has not earned it.
_NOT_DONE = 0.99

# Most specific first, so `unpacking steamless.exe` cannot be claimed by a
# shorter pattern and an exact name is never shadowed by a wildcard.
_BY_SPECIFICITY = sorted(PHASE_AT, key=lambda n: (n.count("*"), -len(n)))


def _match(phase: str) -> str | None:
    """The declared pattern a phase name belongs to, or None.

    Exact first, then glob. `fnmatch` rather than a hand-rolled prefix test
    because four of the emitted names interpolate a number into the *middle* of
    the string -- `depot 1234 (public)` -- and a prefix rule cannot express that.
    """
    if phase in PHASE_AT:
        return phase
    for pattern in _BY_SPECIFICITY:
        if "*" in pattern and fnmatch.fnmatchcase(phase, pattern):
            return pattern
    return None


def _phase_at(phase: str) -> float:
    """Where a phase name sits on its own ladder, 0..1."""
    pattern = _match(phase)
    return PHASE_AT[pattern] if pattern else _FALLBACK_AT


def _phase_span(phase: str) -> float:
    """How much of the bar a phase may slide across. 0.0 for an unknown one."""
    pattern = _match(phase)
    return PHASE_SPAN[pattern] if pattern else 0.0


def _ladder_of(phase: str) -> str | None:
    """Which half of the pipeline a phase belongs to.

    The handover answers `fix`, not `download`: it is the phase that *is* the
    patch, and a job announcing it has already left the download half behind.
    """
    if phase == HANDOFF:
        return "fix"
    pattern = _match(phase)
    return PHASE_LADDER[pattern] if pattern else None


class JobCancelled(Exception):
    """Raised at a phase boundary when the job has been asked to stop."""


@dataclass
class Job:
    id: str
    index: int
    title: str
    appid: int = 0
    state: str = QUEUED
    phase: str = ""
    done: int = 0
    total: int = 0
    started: float = 0.0
    finished: float = 0.0
    error: str = ""
    result: str = ""
    log: list[str] = field(default_factory=list)
    payload: dict[str, Any] = field(default_factory=dict)
    _cancel: threading.Event = field(default_factory=threading.Event, repr=False)
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)
    # **Something changed, counted and announced.** A front end does not poll for
    # this: it reads the reading it wants, remembers `revision`, and waits for the
    # number to move. That is what the browser's `/events` stream is made of, and
    # what `zaku tui`'s queue view is made of, from one mechanism rather than two.
    revision: int = field(default=0, compare=False)
    _changed: threading.Condition = field(
        default_factory=threading.Condition, repr=False, compare=False)
    # Set by `JobManager.submit`, and called after every touch with the condition
    # released. It is how a front end watching the *queue* gets one number to
    # compare while jobs come and go.
    _on_change: Callable[[], None] | None = field(
        default=None, repr=False, compare=False)

    # -- progress ------------------------------------------------------

    @property
    def seconds(self) -> float:
        if not self.started:
            return 0.0
        return (self.finished or time.time()) - self.started

    @property
    def rate(self) -> float:
        return self.done / max(self.seconds, 0.001)

    @property
    def eta(self) -> float | None:
        if self.state in (DONE, FAILED, CANCELLED):
            return 0.0
        left = self.total - self.done
        if left <= 0:
            return 0.0
        return left / self.rate if self.rate > 0 else None

    @property
    def fraction(self) -> float:
        """How far along, 0..1, for the bar.

        **Phase-weighted, and it was not always.** This was `0.08 +
        0.84 * (done / total)`: eight percent for everything before the
        download and eighty-four for the download, which is a two-phase guess
        written for a download and applied to a fourteen-phase pipeline. The
        consequence was that most of a patch sat at 4% and then jumped, because
        `applying gbe_fork` and `unpacking steamless.exe` report no byte count
        at all and `done` never moves through either.

        So the bar advances when the **phase** changes, and bytes drive it only
        inside a phase that has some. Two tables, because the two paths are
        genuinely different: `PHASE_AT` is where a named phase puts the job, and
        the download phases -- the ones with a byte count -- additionally slide
        across the span their phase occupies.

        The invariants are unchanged, and they are the part that matters:

        - `DONE` is 1.0, and **nothing else ever reaches it**. A bar that fills
          is a claim that the work finished.
        - `FAILED` and `CANCELLED` stop just short of 1.0. One that died at 17%
          is not done, and a bar that says otherwise costs somebody an
          afternoon.
        - An unknown phase is not zero-progress. It is the *last known* place,
          so a phase nobody declared cannot make a job appear to restart.

        The weights are guesses about what is slow. Being wrong makes the bar
        slightly wrong; it never makes it stuck, and that is the property worth
        protecting, not the numbers.
        """
        if self.state == DONE:
            return 1.0

        if self.total and self.done and _ladder_of(self.phase) == "download":
            # Inside the one phase that has a byte count: slide across that
            # phase's own span, so a large title and a small one both look right
            # and the phases around it still get their declared share.
            low = _phase_at(self.phase)
            span = _phase_span(self.phase)
            share = min(1.0, max(0.0, self.done / self.total))
            return round(min(_NOT_DONE, low + span * share), 4)

        base = _phase_at(self.phase)
        if self.state == CANCELLED or self.state == FAILED:
            return round(min(_NOT_DONE, base), 4)

        # Queued, or running a phase nobody declared. `running` gets a sliver so
        # a job that has started is visibly distinct from one that has not.
        if base == 0.0 and self.state == RUNNING:
            base = 0.04
        return round(min(_NOT_DONE, base), 4)

    # -- announcing ----------------------------------------------------

    def _touch(self) -> None:
        """Count one change, wake the readers, tell the queue.

        **`set_progress` deliberately does not call this.** A depot download
        advances in chunks, so a touch per chunk would wake every reader -- and a
        browser's stream, which would then serialise and write a snapshot -- a
        few hundred times a second to redraw a bar that is already redrawn on a
        clock. A *line* is not on a clock; a byte count is.
        """
        with self._changed:
            self.revision += 1
            self._changed.notify_all()
        callback = self._on_change
        if callback is not None:
            # Outside the condition, and outside any lock this file owns: the
            # manager takes its own, and a callback that raised into a downloader
            # would stop a job over a redraw.
            callback()

    def wait_for_change(self, seen: int, timeout: float) -> int:
        """Block until this job changes past `seen`. Returns the revision.

        A timeout rather than a promise, because bytes move without a line to
        announce them: a reader that only ever woke on a change would leave the
        bar still for as long as a large depot takes. The timeout is what makes
        this the same reading a poll would have had, sooner.
        """
        with self._changed:
            if self.revision == seen:
                self._changed.wait(timeout)
            return self.revision

    def set_state(self, state: str) -> None:
        """Move to a state and announce it. The only way a job's state moves.

        A method rather than an assignment because the queue and the page's
        stream both learn about a finished run from this one place; a `job.state
        = DONE` that skipped it is a finished job a list would never notice.
        """
        self.state = state
        self._touch()

    # -- control -------------------------------------------------------

    def cancel(self) -> None:
        self._cancel.set()

    @property
    def cancelled(self) -> bool:
        return self._cancel.is_set()

    def stop_requested(self) -> bool:
        """Has a stop been asked for? A callable, for the downloaders.

        It is handed to something that re-asks between chunks, so passing the
        `cancelled` property would be passing a value and the first call would
        fail with "'bool' object is not callable" -- at the start of every
        download. Note the call on the last line: returning the bound method
        instead of its result looks identical in a test and is not, because a
        bound method is truthy, so the downloader is cancelled the instant it
        begins.
        """
        return self._cancel.is_set()

    def checkpoint(self) -> None:
        if self._cancel.is_set():
            raise JobCancelled()

    # -- reporting -----------------------------------------------------

    def set_phase(self, name: str, announce: bool = True) -> None:
        with self._lock:
            self.phase = name
        if announce:
            self.append(f"== {name} ==")
        else:
            self._touch()

    def append(self, line: str) -> None:
        with self._lock:
            self.log.append(line)
            if len(self.log) > MAX_LOG_LINES:
                del self.log[: len(self.log) // 2]
        self._touch()

    def set_progress(self, done: int, total: int) -> None:
        with self._lock:
            self.done = done
            if total:
                self.total = total

    def set_failure(self, exc: BaseException) -> None:
        """Record why this job failed, in the shape a reader wants.

        Two different things are recorded for two different kinds of failure, and
        the difference is not cosmetic:

        - A `SystemExit` **is** the message. This tool raises it for every "here
          is what you should read" -- a refusal from Steam, an app id that does not
          exist, a branch that is not there. Prefixing it with `SystemExit:` and
          then appending a traceback underneath puts a stack trace under a
          sentence that was already the answer, and in a fifty-app batch it buries
          the other forty-nine outcomes.
        - Anything else is a bug. There the traceback is the whole value: a
          one-line `ValueError: invalid literal` is not debuggable and
          `AttributeError: 'Namespace' object has no attribute 'app'` without the
          line that asked for it is a coin flip.
        """
        if isinstance(exc, SystemExit):
            self.error = str(exc).strip() or "stopped with no message"
            self.append(self.error)
            return
        self.error = f"{type(exc).__name__}: {exc}".strip()
        self.append(self.error)
        for line in traceback.format_exc().splitlines()[-8:]:
            self.append("  " + line)

    def to_dict(self) -> dict[str, Any]:
        with self._lock:
            return {
                "id": self.id,
                "index": self.index,
                "title": self.title,
                "appid": self.appid,
                "state": self.state,
                "phase": self.phase,
                "done": self.done,
                "total": self.total,
                "rate": round(self.rate, 1),
                "eta": round(self.eta, 1) if self.eta is not None else None,
                "fraction": round(self.fraction, 4),
                "seconds": round(self.seconds, 1),
                "error": self.error,
                "result": self.result,
                # A tail, not the whole log: this is what a browser re-reads
                # every few hundred milliseconds, and it is compared against the
                # previous one to decide whether to write at all. `fix.Outcome`
                # carries the full log and `batch` carries a tail on failure, so
                # this is the third serialiser agreeing rather than the first.
                "log": list(self.log[-LOG_TAIL_LINES:]),
                "cancellable": self.state in (QUEUED, RUNNING),
            }


class JobManager:
    """Holds the jobs and runs them, a couple at a time.

    `max_running` is how many may be in flight together. A queue of everything at
    once would have every app competing for the same disk, so submissions beyond
    the cap wait their turn and a cancelled one leaves the queue without ever
    starting.
    """

    def __init__(self, max_running: int = 0) -> None:
        self._jobs: dict[str, Job] = {}
        self._order: list[str] = []
        self._lock = threading.Lock()
        self.max_running = max(1, int(max_running or _env_int(
            "ZC_MAX_RUNNING", DEFAULT_MAX_RUNNING)))
        self._slots = threading.Semaphore(self.max_running)
        # **The queue's own revision**, bumped by every job's change and by the
        # two things only the queue can do: take a job in, and drop one out. A
        # front end watching the list compares one number instead of re-reading
        # a list whose membership changes underneath it.
        #
        # The condition shares `_lock` rather than taking a second one, so a
        # reader cannot see a revision increment it was not woken for: the bump
        # and the notify are one critical section.
        self.revision = 0
        self._changed = threading.Condition(self._lock)

    def _bump(self) -> None:
        """Count a change to the queue, and wake its readers.

        Locked, not just cheap: a `+=` from two job threads can lose a count, and
        a lost count is a front end that waits out its timeout for news it
        already had.
        """
        with self._lock:
            self.revision += 1
            self._changed.notify_all()

    def wait_for_change(self, seen: int, timeout: float) -> int:
        """Block until the queue changes past `seen`. Returns the revision.

        The queue's half of `Job.wait_for_change`, and the reason a front end
        watching the list needs one number rather than one condition per job.
        """
        with self._lock:
            if self.revision == seen:
                self._changed.wait(timeout)
            return self.revision

    def submit(self, index: int, title: str,
               work: Callable[[Job], str], appid: int = 0) -> Job:
        job = Job(id=uuid.uuid4().hex[:12], index=index, title=title, appid=appid)
        # The job announces its own changes to the queue, so a caller watching
        # the list does not have to watch every job in it.
        job._on_change = self._bump
        with self._lock:
            self._jobs[job.id] = job
            self._order.append(job.id)
        self._bump()
        thread = threading.Thread(target=self._run, args=(job, work), daemon=True)
        thread.start()
        return job

    def _run(self, job: Job, work: Callable[[Job], str]) -> None:
        # Wait for a slot before doing anything at all, so a queue of a hundred
        # is a hundred jobs in order rather than a hundred depot downloads each
        # wanting tens of gigabytes. Each job still waits out its own rate limit;
        # this is about how many are in flight at once.
        acquired = self._slots.acquire(timeout=0.2)
        try:
            while not acquired:
                if job.cancelled:
                    job.set_state(CANCELLED)
                    job.append("stopped before it started")
                    return
                acquired = self._slots.acquire(timeout=0.2)
            if job.cancelled:
                job.set_state(CANCELLED)
                job.append("stopped before it started")
                return
            job.set_state(RUNNING)
            job.started = time.time()
            token = bind(job)
            # Thread-local, so a second job running alongside this one keeps its
            # own lines to itself.
            log.set_sink(job.append)
            try:
                job.result = work(job) or ""
                job.set_state(CANCELLED if job.cancelled else DONE)
            except JobCancelled:
                job.set_state(CANCELLED)
                job.append("stopped")
            except _downloader_cancelled():
                # The downloader has its own stop exception, raised from a
                # worker thread rather than from a phase boundary. It is the same
                # event, so it has to land the same way -- as a stop, not a
                # failure.
                job.set_state(CANCELLED)
                job.append("stopped during the download")
            except BaseException as exc:                  # noqa: BLE001
                # `BaseException`, not `Exception`: this tool signals everything
                # the user should read with `SystemExit`, which is not an
                # `Exception`, and letting one of those escape here would mark
                # the job failed and lose the message that was the whole point.
                job.set_state(FAILED)
                job.set_failure(exc)
            finally:
                log.set_sink(None)
                job.finished = time.time()
                unbind(token)
        finally:
            if acquired:
                self._slots.release()

    def get(self, job_id: str) -> Job | None:
        with self._lock:
            return self._jobs.get(job_id)

    def all(self) -> list[Job]:
        with self._lock:
            return [self._jobs[i] for i in self._order if i in self._jobs]

    def active(self) -> list[Job]:
        return [j for j in self.all() if j.state in (QUEUED, RUNNING)]

    def cancel(self, job_id: str) -> bool:
        job = self.get(job_id)
        if job is None or job.state not in (QUEUED, RUNNING):
            return False
        job.cancel()
        return True

    def clear_finished(self) -> int:
        with self._lock:
            gone = [i for i in self._order
                    if self._jobs[i].state in (DONE, FAILED, CANCELLED)]
            for i in gone:
                self._jobs.pop(i, None)
            self._order = [i for i in self._order if i not in gone]
        if gone:
            # A reading that stops listing a job is a change like any other, and
            # the only one no job can announce: after the pop there is no job
            # left to touch. Without this the runs view would keep drawing a
            # run the queue had already dropped, until something else moved.
            self._bump()
        return len(gone)

    def wait(self, timeout: float | None = None) -> bool:
        """Block until nothing is queued or running.

        Returns False if it gave up. The caller decides whether a timeout is
        fatal -- the console wants a prompt back, a script wants to know the run
        did not finish.
        """
        deadline = None if timeout is None else time.time() + timeout
        while True:
            if not self.active():
                return True
            if deadline is not None and time.time() >= deadline:
                return False
            time.sleep(0.2)


# ----------------------------------------------------------------- the streams
#
# **One streaming mechanism, two front ends.** The browser's `/events` route and
# the terminal's runs view are the same reading of the same model, delivered the
# same way: a snapshot when there is news, and a timeout when there is not, for
# the numbers that move without a line. Both used to work it out themselves --
# the route with `sleep(0.4)` and its own comparison, the terminal by re-reading
# the whole queue on a clock -- which is two places for the interval to drift and
# two chances for one front end to show something the other does not.


def stream(job: Job, interval: float = STREAM_INTERVAL):
    """Snapshots of one job, as they change. A generator that ends when it does.

    Identical consecutive snapshots are not yielded: a reader woken by a change
    it has already drawn has nothing to write, and this is where that is decided
    rather than in each front end.

    The revision is read **before** the snapshot, so a change that lands while
    the snapshot is being taken is not missed -- the revision no longer matches
    what was passed to the wait, so the next round does not block.
    """
    last = None
    while True:
        seen = job.revision
        state = job.to_dict()
        if state != last:
            yield state
            last = state
        if state["state"] in (DONE, FAILED, CANCELLED):
            return
        job.wait_for_change(seen, interval)


def stream_jobs(manager: JobManager, interval: float = STREAM_INTERVAL):
    """The whole queue, as a list of readings, whenever anything in it moves.

    Yields `(revision, rows)`: the revision the reading was taken at. A reader
    that republishes these needs it, because the readings come from a thread and
    a slow frame can carry an older list over a newer one -- with the number
    attached, the older one is dropped instead.
    """
    last = None
    while True:
        seen = manager.revision
        rows = [job.to_dict() for job in manager.all()]
        if rows != last:
            yield seen, rows
            last = rows
        manager.wait_for_change(seen, interval)


# --------------------------------------------------------------- the binding
#
# A thread-local, not a global. Two jobs at once is the normal case here, and a
# plain module global would send the second job's log lines to the first.

_local = threading.local()


def bind(job: Job) -> Job:
    previous = getattr(_local, "job", None)
    _local.job = job
    return previous


def unbind(previous: Job | None) -> None:
    _local.job = previous


def current() -> Job | None:
    return getattr(_local, "job", None)


def report(line: str) -> None:
    """A line for the job, and for the terminal when there is no job.

    Used by the console path so one run's output looks the same whether it is
    running in the foreground or under the queue.
    """
    job = current()
    if job is not None:
        job.append(line)
    else:
        log.say(line)


def checkpoint(phase: str = "") -> None:
    """Called at every phase boundary, to honour a stop request.

    Takes the phase name as well because `step()` is already the one place every
    phase announces itself. Without the name a job's phase would be set once, to
    "starting", and never move again -- so a real run reported "starting" from
    the first lookup to the finished download.
    """
    job = current()
    if job is None:
        return
    if phase:
        # The pipeline announces the phase itself, one line later, so this only
        # moves the field. Announcing here too would put every phase in the
        # log twice.
        job.set_phase(phase, announce=False)
    job.checkpoint()


def _downloader_cancelled():
    """parallel's stop exception, or a stand-in if it cannot be imported.

    Only ever used in an `except` clause, so a plain class works: a class in an
    except tuple is matched with isinstance, not called.
    """
    try:
        import parallel
        return parallel.DownloadCancelled
    except Exception:                                    # noqa: BLE001
        return JobCancelled


def bind_progress(job: Job) -> "Any | None":
    """A progress object wired to `job`, for the downloader.

    Imported here rather than at the top because `parallel` has no idea jobs
    exist, and this is the only place the two meet.
    """
    import parallel

    bar = parallel.Progress()

    class _Wired:
        """Forwards the downloader's numbers onto the job.

        Delegating rather than subclassing, so anything the downloader gains
        later is picked up without touching this. `total` is a real property
        rather than a class attribute: a class attribute would be found before
        `__getattr__` is ever asked, so setting the total would land on the
        wrapper and the bar would show 0 against 0 forever.
        """

        def __init__(self, inner):
            self._inner = inner

        @property
        def total(self) -> int:
            return self._inner.total

        @total.setter
        def total(self, value: int) -> None:
            self._inner.total = value

        def advance(self, n: int) -> None:
            self._inner.advance(n)
            job.set_progress(self._inner.done, self._inner.total)

        def __getattr__(self, name):
            return getattr(self._inner, name)

    return _Wired(bar)

