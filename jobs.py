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

        Bytes alone would sit at nothing through app info and depot discovery and
        then jump, so the phases before the download get a small share each. The
        weights are guesses about what is slow, and being wrong only makes the
        bar slightly wrong -- it never makes it stuck.

        A failed job is held just short of full. One that died at 17% is not
        done, and a bar that says otherwise costs somebody an afternoon -- but
        stopping just short of 1.0 is the clearest signal there is that this one
        will not finish.
        """
        if self.state == DONE:
            return 1.0
        if self.state == CANCELLED:
            return min(0.99, self.done / self.total) if self.total else 0.0
        if self.total and self.done:
            reach = min(0.92, 0.08 + 0.84 * (self.done / self.total))
        else:
            reach = {"queued": 0.0, "running": 0.04}.get(self.state, 0.0)
        if self.state == FAILED:
            reach = min(0.99, reach)
        return reach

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

    def append(self, line: str) -> None:
        with self._lock:
            self.log.append(line)
            if len(self.log) > MAX_LOG_LINES:
                del self.log[: len(self.log) // 2]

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

    def submit(self, index: int, title: str,
               work: Callable[[Job], str], appid: int = 0) -> Job:
        job = Job(id=uuid.uuid4().hex[:12], index=index, title=title, appid=appid)
        with self._lock:
            self._jobs[job.id] = job
            self._order.append(job.id)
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
                    job.state = CANCELLED
                    job.append("stopped before it started")
                    return
                acquired = self._slots.acquire(timeout=0.2)
            if job.cancelled:
                job.state = CANCELLED
                job.append("stopped before it started")
                return
            job.state = RUNNING
            job.started = time.time()
            token = bind(job)
            # Thread-local, so a second job running alongside this one keeps its
            # own lines to itself.
            log.set_sink(job.append)
            try:
                job.result = work(job) or ""
                job.state = CANCELLED if job.cancelled else DONE
            except JobCancelled:
                job.state = CANCELLED
                job.append("stopped")
            except _downloader_cancelled():
                # The downloader has its own stop exception, raised from a
                # worker thread rather than from a phase boundary. It is the same
                # event, so it has to land the same way -- as a stop, not a
                # failure.
                job.state = CANCELLED
                job.append("stopped during the download")
            except BaseException as exc:                  # noqa: BLE001
                # `BaseException`, not `Exception`: this tool signals everything
                # the user should read with `SystemExit`, which is not an
                # `Exception`, and letting one of those escape here would mark
                # the job failed and lose the message that was the whole point.
                job.state = FAILED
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

