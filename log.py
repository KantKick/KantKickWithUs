"""Where output goes, and the three levels it has.

One module, because there are exactly three questions a caller has: is this a
note, is this a problem, or is this the answer. Everything else in the tool
prints through here so that redirecting output once redirects all of it, and so
that a job can capture a module's lines without that module knowing jobs
exist.

The indirection is the same one `parallel.py` uses. Nothing in the download
layer imports the thing that drives it; the driver installs a handler at start
up and the layers below stop being opinionated about consoles.

Deliberately not `logging`. The stdlib logger's defaults are wrong for a tool
that prints a progress line and interleaves warnings with it -- a two-line
warning would break the bar, and the handler that fixes that ends up
reimplementing what `clear_bar()` already does here.
"""

from __future__ import annotations

import contextlib
import os
import sys
import threading
import time

# Prefix on every environment variable this tool reads. Short because it is
# typed often, and unambiguous because there is another tool in this workspace
# that also takes environment variables.
ENV_PREFIX = "ZC_"

NOTED = "note"
WARNED = "warn"
FAILED = "error"

_lock = threading.Lock()
_started = time.time()

# `--quiet` suppresses notes only. Warnings and errors still print: the point of
# quiet is to drop the narration of a long run, not to hide the run going wrong,
# and a quiet flag that hides the one line that matters is a bad flag.
_quiet = False

# Whether colours are on. Off whenever the output is not a terminal, which is
# the case for every log file, every pipe and every job capture -- an escape
# sequence in a captured log is noise nobody asked for.
_COLOUR = sys.stderr.isatty() and os.environ.get("NO_COLOR") is None

_TAGS = {
    NOTED: ("  ..", "\033[90m"),
    WARNED: ("  !!", "\033[33m"),
    FAILED: ("  XX", "\033[31m"),
}


def set_quiet(on: bool) -> None:
    """Drop notes. Warnings and errors are unaffected."""
    global _quiet
    _quiet = bool(on)


def quiet() -> bool:
    return _quiet


def _emit(level: str, prefix: str, colour: str, message: str) -> None:
    if _quiet and level == NOTED:
        return
    with _lock:
        if _COLOUR and colour:
            sys.stderr.write(f"{colour}{prefix}\033[0m {message}\n")
        else:
            sys.stderr.write(f"{prefix} {message}\n")
        sys.stderr.flush()


def say(message: str) -> None:
    """A note. The bulk of what a run prints.

    `warn` and `error` are defined once, further down, next to the routing they
    both need. They are not here as well because a module that defines a name
    twice has two behaviours depending on which definition a reader found first,
    and that is not a thing worth having in the one module everything prints
    through.
    """
    _route(NOTED, message)


def rule(title: str = "") -> None:
    """A blank line, optionally with a heading.

    Used between pipeline stages so a long run's output can be skimmed. Written
    to stderr with everything else, so `--json` on stdout stays clean enough to
    pipe.
    """
    if _quiet:
        return
    if title:
        _route(NOTED, f"-- {title} " + "-" * max(0, 58 - len(title)))
    else:
        with _lock:
            sys.stderr.write("\n")
            sys.stderr.flush()


def elapsed() -> str:
    """How long the process has been going, as `4m12s`."""
    seconds = int(max(time.time() - _started, 0))
    if seconds < 60:
        return f"{seconds}s"
    if seconds < 3600:
        return f"{seconds // 60}m{seconds % 60:02d}s"
    return f"{seconds // 3600}h{(seconds % 3600) // 60:02d}m"


# --------------------------------------------------------------- redirecting
#
# The sink is **thread-local**, not a module global, and that is the whole
# reason this file exists rather than a `print` in each module.
#
# Two downloads run at once and each keeps its own log. A global handler would
# send whichever job installed last all of the output -- including from threads
# that never installed anything -- and the interleaving would be unrecoverable
# after the fact, because the lines look right and belong to the wrong app. A
# thread-local means each worker thread's notes go to that worker's job and the
# main thread's go to the terminal, with no coordination.
#
# A sink takes one already-formatted line (prefix included) so a job's log looks
# exactly like what the console printed. `note`/`warn`/`error` below do the
# formatting; `_route` decides where it goes.

_local = threading.local()


def set_sink(callable_or_none) -> None:
    """Point this thread's output at a callable taking one string.

    Only affects the calling thread. That is the point: `jobs.JobManager` calls
    this once per worker thread with that job's log.
    """
    _local.sink = callable_or_none


def get_sink():
    return getattr(_local, "sink", None)


def capture_sink():
    """This thread's sink, to be handed to a thread this one spawns.

    **Must be called on the parent thread.** That is the entire subtlety: a
    thread inherits nothing thread-local, so a helper that captured "the current
    sink" from *inside* the new thread would always capture nothing. The first
    version of this did exactly that and appeared to work, because the failing
    case is a log line going to the terminal instead of a job's log -- which
    looks like noise rather than like a bug.

    Pairs with `using_sink` in the spawned function.
    """
    return getattr(_local, "sink", None)


@contextlib.contextmanager
def using_sink(sink):
    """Send this thread's output to `sink` for the duration.

    Called inside the spawned thread, with what `capture_sink` returned on the
    parent. Restores whatever the thread had -- which for a freshly spawned one is
    `None`, and anything else would be a sink belonging to a different job.
    """
    previous = getattr(_local, "sink", None)
    _local.sink = sink
    try:
        yield
    finally:
        _local.sink = previous


def _route(level: str, message: str) -> None:
    prefix, colour = _TAGS[level]
    sink = get_sink()
    if sink is not None:
        # A job's log keeps everything, including notes, because the whole point
        # of the job log is that it can be read after the run instead of during
        # it. `--quiet` is about the terminal.
        sink(f"{prefix} {message}")
        return
    _emit(level, prefix, colour, message)


def note(message: str) -> None:
    """A note. The bulk of what a run prints."""
    _route(NOTED, message)


def warn(message: str) -> None:
    """Something suspicious but not fatal."""
    _route(WARNED, message)


def error(message: str) -> None:
    """Something failed. The caller decides whether to stop."""
    _route(FAILED, message)


# ------------------------------------------------------------- env accessors

def env_int(name: str, default: int) -> int:
    """A positive integer from the environment, or `default`.

    Refuses zero and refuses non-numbers rather than raising: a typo in an
    environment variable should not be the thing that kills a four-hour
    download, it should be ignored loudly by the default it falls back to.
    """
    raw = os.environ.get(ENV_PREFIX + name, "").strip()
    return int(raw) if raw.isdigit() and int(raw) > 0 else default


def env_flag(name: str, default: bool = False) -> bool:
    """A boolean from the environment, accepting the usual spellings."""
    raw = os.environ.get(ENV_PREFIX + name)
    if raw is None:
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


def env_path(name: str, default: str = "") -> str:
    return os.environ.get(ENV_PREFIX + name, "").strip() or default
