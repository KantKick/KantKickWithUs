"""A terminal front end, in Shino's clothes and none of its code.

**What is borrowed is a shape, not a line.** `Bink-lab/Shino`'s `internal/tui` is
AGPL-3.0, so `renderGradientText` and `thumbnailLines` cannot be pasted here; what
[`shino.md`](shino.md) records is behaviour -- a seven-stop per-character
gradient, a box-drawn frame, a five-row block-letter wordmark, per-stage frame
rates, an `easeOutCubic` intro, a compact layout under 52x14 -- and that is what
this file reimplements, from the description, in Python. The terms are in
[`PORTING.md`](PORTING.md) item 8 and `shino.md` section 10.

**It is a front end and nothing else.** The argv a run gets and the return code a
run gives are `zaku_webapp.Server`'s -- the same object the browser page drives,
the same `KINDS` table, the same `jobs.JobManager`. There is no pipeline logic
here and there must not be: a second copy of "how a fetch is started" drifts from
the first one quietly and is right until it is not, which is the sentence
`zaku_webapp.py` opens with. The action menu is *derived* from `KINDS`, so a kind
the server cannot run cannot appear here either.

**It carries the page's surface, not a subset of it.** Four views, which are the
page's tabs condensed where they are the same question: `sources` is Get / By
depot / A folder on disk / Library (one list, because all four end in "this
target, one of these actions"), `fixes` is the Fix sources panel, `runs` is the
queue, and `creds` is the four secrets the fix tabs and Hubcap need. A run may
name several app ids at once and becomes one job each -- the page's "Run them
all" -- because the argv per job is still the server's. What is deliberately not
here is the file picker on the Get panel: a browser cannot read a local file, a
terminal already can, so `package` takes a path and skips `Server.upload`
entirely.

**Standard library only.** No `rich`, no `curses` -- `curses` is not on Windows
and the rest of the tool installs nothing. Colour, the alternate screen and cursor
hiding are ANSI escapes, with VT turned on through `ctypes` in a Windows console;
keys come from `msvcrt` there, from `termios`/`select` on a POSIX tty, and from a
reader thread when Windows hands over a pty -- Git Bash's `mintty` is one --
because `msvcrt` reads a console and nothing else. A console that refuses VT gets
the same interface in ASCII rather than an error.

**Nothing above `Terminal` touches a terminal**, on purpose. `App` is a state
machine over `(stage, cursor, rows, job)`, `frame(t)` is a pure function of it, and
`--render-once` prints one frame to a pipe -- which is how `zaku_check` asserts the
layout, the gradient, the compact mode and the key handling with no
pseudo-terminal, and why a bar that looked finished at 90% could be caught on a
machine with no console at all.

**The runs view is fed, not polled.** A queue re-read on a clock shows what the
queue looked like at the last tick: a line that landed a millisecond after one
reading waited out the tick to be drawn, and a job that appeared in between was
drawn as though it had not. The page does not work that way -- it opens a stream
per running job and is handed a snapshot when the job moves -- so this reads the
same `jobs.stream`, and the page's log tail is what the runs view shows under its
rows. There is one reading of a job in the tool and both front ends take it.

**A question that waits on a service is asked off the drawing thread.** A
catalogue lookup, a credential test and a Ryuu request each run the real command,
which waits on the network; on the page that is an `await` and the interface keeps
painting. Here it is an `Ask` -- a thread and an answer taken by `poll` -- so a
panel that is waiting says so while the clock keeps moving, instead of a terminal
that looks hung for thirty seconds. Writing is still a job, never an `Ask`: a
fetch, an apply and a scan go through `JobManager` with a bar and a log.

**It cannot show cover art, and that is the one thing Shino has that this does
not.** Its art is a JPEG decoded to two pixels per cell and drawn as `▀` with the
top pixel as foreground and the bottom as background. Nothing in the standard
library decodes JPEG, so the wordmark below is the substitute, and a dependency
for six rows of a header is not worth the property the rest of the tool keeps.
"""
from __future__ import annotations

import codecs
import os
import queue
import re
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path

import jobs
import library
import parallel
import zaku_webapp

# ---------------------------------------------------------------- the palette
#
# Seven stops. **Per character, not per line**: one SGR at the start of a line is
# a line that is one colour, and that is the thing that reads as a terminal rather
# than as a designed header.
GRADIENT = (
    (255, 99, 132),
    (255, 159, 90),
    (255, 214, 102),
    (150, 235, 120),
    (90, 220, 200),
    (100, 170, 255),
    (180, 130, 255),
)
STOPS = len(GRADIENT)

# How often a stage may repaint. A download moves once a second at best and a key
# press is instant; 33 ms is the fast one because it is the bar. The queue is the
# slowest: it is a list of jobs whose own numbers move at the download's pace.
STAGE_MS = {"sources": 50, "actions": 50, "options": 50, "run": 33, "done": 80,
            "fixes": 80, "runs": 100, "creds": 100}

# The intro: the gradient slides into place over this long, eased. Half a second
# is long enough to see and short enough that a second key press is not waiting.
INTRO_SECONDS = 0.45

COMPACT_W, COMPACT_H = 52, 14
MIN_W, MIN_H = 34, 8

# Five rows, drawn by hand. Only the letters the wordmark needs -- a general block
# font is a font file, and this is not that.
BANNER = {
    "Z": ("█████", "   ██", "  ██ ", " ██  ", "█████"),
    "A": (" ███ ", "█   █", "█████", "█   █", "█   █"),
    "K": ("█   █", "█  █ ", "███  ", "█  █ ", "█   █"),
    "U": ("█   █", "█   █", "█   █", "█   █", " ███ "),
}
WORDMARK = "ZAKU"

RESET = "\x1b[0m"
BOLD = "\x1b[1m"
DIM = "\x1b[2m"

def utf8_stdout() -> None:
    """Make stdout able to take a box character.

    Windows decides a stream's encoding from the console code page when the
    stream is a pipe, so `zaku tui --render-once | grep` died with `cp1252
    cannot encode` on the first `╭` -- a drawing failure rather than a layout
    one, and the kind of thing that only appears in a pipe. `errors="replace"`
    is the fallback for a console that cannot do it at all: one wrong glyph
    beats a traceback, and the box is drawn in ASCII when VT is unavailable
    anyway.
    """
    reconfigure = getattr(sys.stdout, "reconfigure", None)
    if reconfigure is None:
        return
    try:
        reconfigure(encoding="utf-8", errors="replace")
    except (OSError, ValueError):
        pass


_SGR = re.compile(r"\x1b\[[0-9;]*m")


# ------------------------------------------------------------------- geometry

def ease_out_cubic(t: float) -> float:
    """Eased 0..1. Fast at the start, settled at the end, never overshoots."""
    clamped = min(max(t, 0.0), 1.0)
    return 1.0 - (1.0 - clamped) ** 3


def mix(a: tuple[int, int, int], b: tuple[int, int, int],
        t: float) -> tuple[int, int, int]:
    """One colour between two, `t` from 0..1."""
    share = min(max(t, 0.0), 1.0)
    return (round(a[0] + (b[0] - a[0]) * share),
            round(a[1] + (b[1] - a[1]) * share),
            round(a[2] + (b[2] - a[2]) * share))


def ramp_at(position: float) -> tuple[int, int, int]:
    """The colour at a point along the ramp, wrapping rather than clamping.

    Wrapping is what makes the intro a *slide*: the gradient moves along the text
    instead of the text glowing brighter, and scrolling a ramp is the only
    animation that needs no state of its own.
    """
    point = (position % 1.0) * STOPS
    index = int(point) % STOPS
    return mix(GRADIENT[index], GRADIENT[(index + 1) % STOPS], point - int(point))


def sgr(rgb: tuple[int, int, int], background: bool = False) -> str:
    r, g, b = rgb
    return f"\x1b[{48 if background else 38};2;{r};{g};{b}m"


def visible(text: str) -> str:
    """`text` without its escapes: what the terminal actually shows."""
    return _SGR.sub("", text)


def gradient(text: str, start: float = 0.0, span: float = 1.0) -> str:
    """`text` with one truecolour escape per character, across `span` of the ramp.

    Empty text stays empty: a bare `\\x1b[0m` in the middle of a line is invisible
    on a terminal and noise in a diff of what this prints.
    """
    if not text:
        return ""
    last = max(len(text) - 1, 1)
    out = []
    for index, char in enumerate(text):
        out.append(sgr(ramp_at(start + span * index / last)))
        out.append(char)
    out.append(RESET)
    return "".join(out)


def clip(text: str, width: int) -> str:
    """At most `width` cells, with an ellipsis when something was cut.

    Called on plain text, always: clipping a string that already carries escapes
    would count them as cells and cut in the wrong place, so every colouring
    function here takes text that has been clipped first.
    """
    if width <= 0:
        return ""
    if len(text) <= width:
        return text
    if width == 1:
        return "…"
    return text[: width - 1] + "…"


def fit(text: str, width: int) -> str:
    """Exactly `width` cells as the terminal counts them, escapes excluded."""
    return text + " " * max(width - len(visible(text)), 0)


def bar(fraction: float, width: int, colour: bool = True,
        shift: float = 0.0) -> str:
    """A bar of `width` cells. `fraction` 1.0 is the only full one.

    The clamping is not defensive tidiness, it is the same rule
    `jobs.Job.fraction` is built on: a bar that fills is a claim that the work
    finished, so 0.999 leaves a cell empty and one that failed or was stopped can
    never look complete.
    """
    width = max(width, 1)
    share = min(max(fraction, 0.0), 1.0)
    # **`int()`, not `round()`.** Truncation is what makes 0.999 a bar with a cell
    # left in it: rounding puts `0.999 * 10` at 10 and a failed job at 96% looks
    # finished. There is no clamp under this and there was one until it was shown
    # to be dead -- a mutation pointed at it could not go red, which is the same
    # statement as "nothing depends on it".
    filled = int(share * width)
    out = []
    for index in range(width):
        if index < filled:
            out.append(sgr(ramp_at(shift + index / width)) + "█" if colour
                       else "#")
        else:
            out.append("░" if colour else "-")
    if colour:
        out.append(RESET)
    return "".join(out)


def banner_lines() -> list[str]:
    """The wordmark, five rows, assembled from `BANNER`."""
    return [" ".join(BANNER[char][index] for char in WORDMARK if char in BANNER)
            for index in range(5)]


# -------------------------------------------------------------------- records

@dataclass
class Row:
    """One line of a stage. `key` is what the row *is*, not what it says."""

    key: str
    label: str
    detail: str = ""
    note: str = ""
    toggle: bool | None = None      # options only: on, off, or neither


# The row a target was typed into, and the `subject` its actions are asked for.
# Four input rows and four subjects; a library row is the fifth case and carries
# its subject in its own key (`folder:<path>`). A row missing from here used to be
# silently an app, which is how a folder typed into the wrong box would have been
# offered `auto`.
SUBJECT_OF = {"directory": "folder", "app": "app", "package": "package",
              "pairs": "pairs", "file": "file"}

# The views `tab` cycles, in the page's order: what to run, the fix catalogues,
# the queue, the secrets. `sources` is four of the page's tabs at once because
# they are one question -- a target and the actions that fit it -- and a terminal
# that made the operator pick a tab before a path is a terminal that copied the
# tabs rather than the work.
VIEWS = ("sources", "fixes", "runs", "creds")


# **The rule is the server's, not this file's.** It was written here first, and
# the page kept its own copy -- which split on any whitespace, so `Hollow Knight`
# went in as two jobs. One function, asked by both front ends: the page through
# `/api/targets`, this through the name below.
targets = zaku_webapp.split_targets


def sources_rows(entries: list[dict]) -> list[Row]:
    """The four things you can start, and then the library.

    **The four are first, and they were not.** They came last, under every row of
    the library, so on a machine with ten fetches `zaku tui` opened on a wall of
    old downloads with the four ways to start a new one below the fold -- a front
    end that looked as though it had no way to download a game at all. The page
    puts **Get a game** first for the same reason. The library is history: reachable,
    below, and it says `gone` on a folder that is no longer there.

    The labels are the page's own words rather than the name of the input:
    `app id or name` answers "what do I type" and not "where do I download a
    game", which is the question this row exists for.

    The library arrives as a parameter rather than being read here, so a check can
    hand it a fixed list -- a suite that read the operator's real library would
    pass or fail by machine.

    **`a folder on disk` is the page's whole third tab**, and it is here as one
    row because it is one thing: a path the library has never seen, which is every
    game that was already installed. Without it the terminal could only patch what
    it had fetched itself.
    """
    rows = [
        # The page's "Get a game" box, which is `auto` -- download, patch, fix.
        # Several ids or names at once, one job each, because the page's box is a
        # textarea that says "one per line" and with nowhere to say so this row
        # looked like it took one.
        Row(key="app", label="download a game",
            detail="an app id or a name; several at once, separated"),
        Row(key="pairs", label="download by depot",
            detail="depot:manifest pairs; no lua, no package"),
        Row(key="package", label="download a package",
            detail="a .lua whose depots are downloaded"),
        Row(key="directory", label="a folder on disk",
            detail="scan, patch or pack any path"),
        # The archive a Pack wrote, or one from anywhere else. A row rather than
        # a stage: it is the same question the rows above ask -- "this path" --
        # and the actions behind it come from `KINDS` like every other subject.
        Row(key="file", label="upload an archive",
            detail="send a file to the public hosts, and get the links back"),
    ]
    rows += [
        Row(key=f"folder:{row['dest']}",
            label=row.get("name") or str(row.get("appid") or "?"),
            detail=" · ".join(b for b in (
                str(row.get("appid") or "?"),
                parallel.human(row.get("size_on_disk") or 0),
                str(row.get("branch") or "")) if b),
            note="" if row.get("there") else "gone")
        for row in entries
    ]
    return rows


def action_rows(subject: str) -> list[Row]:
    """Every kind that fits this subject, straight out of `KINDS`.

    **Derived, never listed.** The browser page's buttons are built from `KINDS`
    for the reason `zaku_webapp` gives -- a control naming a kind the server does
    not have is a button that dies -- and a hand-written menu here would be that
    bug with a worse blast radius, because the terminal is where somebody goes
    when the page is the thing that is not working.
    """
    return [Row(key=kind, label=kind, detail=spec.get("about", ""))
            for kind, spec in sorted(zaku_webapp.KINDS.items())
            if spec.get("subject") == subject]


def folder_extra_rows(subject: str) -> list[Row]:
    """The one thing to do with a folder that is not a run: remember it.

    The page's Add button sits beside Scan / Fix / Pack because that is the same
    question -- "this folder" -- and the library is a record of what this machine
    fetched, so a game from anywhere else needs one row that puts it in. It is not
    a `KINDS` entry and must not become one: adding writes no download and runs no
    command, which is exactly why `action_rows` stays derived from `KINDS` alone.
    """
    if subject != "folder":
        return []
    return [Row(key="add", label="add it to the library",
                detail="remember this folder, so it appears above")]


def default_options(kind: str) -> dict:
    """What a kind starts with, which is almost nothing.

    The one exception is `auto`: the page sets `--api-emulator` because a kind
    described as "download, patch and fix" that silently skips the patch is a
    download behind a label that promised more. The same reasoning applies here,
    and it is still a toggle the operator can turn off.
    """
    return {"api_emulator": True} if kind == "auto" else {}


def option_rows(kind: str, chosen: dict,
                hints: dict[str, str] | None = None) -> list[Row]:
    """The flags of one kind: booleans first, then values, `--out` among them.

    **`--out` is editable, and empty means the server's root.** It was shown as a
    read-only row because the server appends its own root for every download kind
    -- but that is the *default*, not the only answer: the page has a folder box
    for exactly the machine whose configured root is a Steam library, where every
    download is refused until the operator points somewhere else. A terminal
    without that box can only patch into one folder forever.

    `hints` is what the server declares for a value -- `--os` and `--provider` are
    closed lists, and a terminal with no dropdown shows them in the row rather
    than leaving the operator to guess at a spelling `parse_args` will refuse.

    **An empty value says what empty means, and it used to say "the server's
    root" for every flag.** That is `--out`'s answer; on `--branch`, `--fix-id` and
    the rest it was a sentence about a folder standing in for "not set", which is
    both wrong and, on a row the operator is about to type into, convincing.
    """
    spec = zaku_webapp.KINDS.get(kind, {})
    hints = hints or {}
    rows = [Row(key=name, label=f"--{name.replace('_', '-')}",
                note="on" if chosen.get(name) else "off",
                toggle=bool(chosen.get(name)))
            for name in sorted(spec.get("flags", {}))]
    for name in sorted(spec.get("value_flags", {})):
        typed = chosen.get(name)
        # Only `--out` falls back to the server's root, because only `--out` has
        # a default decided somewhere else. Everything else is empty until it is
        # typed, and a blank row says that; a wrong sentence in the row does not.
        if typed:
            detail = str(typed)
        elif name == "out":
            detail = "the server's root"
        else:
            detail = hints.get(name) or ""
        rows.append(Row(key=name, label=f"--{name.replace('_', '-')}",
                        detail=detail, note="value" if typed else ""))
    # A download kind that did not declare `--out` would be a kind whose folder is
    # decided somewhere this file cannot see. Named here rather than assumed, so
    # adding a fourth download kind is a visible omission and not a silent one.
    if kind in zaku_webapp.DOWNLOAD_KINDS and "out" not in spec.get("value_flags", {}):
        rows.append(Row(key="", label="--out", detail="the server's root",
                        note="added"))
    return rows


def fixes_menu(game: str, source: str, out: str, answers: dict | None,
               branch: str = "") -> list[Row]:
    """The fix panel's rows: what to ask, of which catalogue, and what it said.

    One list rather than a form with a field per control, because a terminal has
    one cursor -- so "the game", "the catalogue", "look it up" and "fetch that
    one" are rows, in the order they are used. The sources come from
    `FIX_SOURCES`, for the reason the actions come from `KINDS`: a tab the
    command has no flag for is a button that dies in `parse_args`.

    `request:` rows exist only under Ryuu, because the three asks are Ryuu's --
    `requestupdate`, `request`, `requestbranch` -- and each spends one of a
    rate-limited allowance, so they are rows the operator chooses rather than
    anything a redraw can trigger.
    """
    rows = [
        Row(key="game", label="game",
            detail=game or "an app id or a game name", note="type"),
        Row(key="out", label="fetch into",
            detail=out or "the server's root", note="type"),
    ]
    for ident, spec in zaku_webapp.FIX_SOURCES.items():
        rows.append(Row(key=f"source:{ident}", label=spec["label"],
                        note="<" if ident == source else ""))
    rows.append(Row(key="lookup", label="look up",
                    detail="what this catalogue publishes, and nothing is written",
                    note="enter"))
    if source == "ryuu":
        rows += [
            Row(key="request:update", label="ask Ryuu for an update",
                detail="the fix for the build Steam serves now", note="one request"),
            Row(key="request:game", label="ask Ryuu to add this title",
                detail="for a title its catalogue does not list", note="one request"),
            Row(key="request:branch", label="ask Ryuu to package a branch",
                detail=branch or "type a branch name", note="one request"),
        ]
    answer = answers or {}
    fixes = answer.get("fixes") or []
    for index, fix in enumerate(fixes):
        bits = [b for b in (fix.get("build"), fix.get("size"),
                            fix.get("host")) if b]
        slots = fix.get("slots") or []
        if slots:
            bits.append(" + ".join(str(s) for s in slots))
        obstacle = fix.get("obstacle") or ""
        rows.append(Row(key=f"fix:{index}",
                        label=fix.get("name") or "(the catalogue names no file)",
                        detail=" · ".join(str(b) for b in bits),
                        note=obstacle or ", ".join(fix.get("badges") or []) or
                             ("" if fix.get("applicable", True) else "not usable here")))
    if answer and not fixes:
        rows.append(Row(key="", label="(no entry for this title)",
                        detail="answered, and has nothing to fetch"))
    return rows


def runs_rows(jobs: list[dict]) -> list[Row]:
    """The queue, newest first, the way the page's Runs tab reads.

    `jobs.Job.to_dict` is the only source of these numbers -- this is a rendering
    of the same reading the page polls, so the two front ends cannot disagree
    about what a job is doing.
    """
    rows = []
    for job in reversed(jobs):
        fraction = float(job.get("fraction") or 0.0)
        bits = [str(job.get("phase") or ""), f"{fraction * 100:.0f}%"]
        if job.get("total"):
            bits.append(parallel.human_rate(float(job.get("rate") or 0.0)))
        detail = " · ".join(bit for bit in bits if bit)
        rows.append(Row(key=str(job.get("id") or ""),
                        label=str(job.get("title") or "?"), detail=detail,
                        note=str(job.get("state") or "")))
    return rows


def creds_rows(entries: list[dict]) -> list[Row]:
    """One row per storable secret, and whether a request would carry it.

    `ready` and "works" are different claims -- Hubcap answers 401 to a key it
    calls ready -- so the note says stored-or-not and `v` spends the one request
    that can tell them apart. A value never appears here: the server answers with
    booleans, and this file has nothing to print.
    """
    rows = []
    for entry in entries:
        note = ("from the environment" if entry.get("from_env")
                else "stored here" if entry.get("ready") else "not set")
        rows.append(Row(key=f"cred:{entry.get('id') or ''}",
                        label=str(entry.get("label") or entry.get("id") or "?"),
                        detail=str(entry.get("about") or ""), note=note))
    return rows


class Ask:
    """One question asked off the drawing thread, and the answer taken later.

    **A network call must not run inside a keystroke.** `Server.fixes` runs the
    real command, which waits on a catalogue; on the page that is an `await` and
    the interface keeps painting. A terminal that stopped drawing while a service
    timed out would look like a hung tool, which is the one thing a front end must
    never look like. So the call happens on a thread, `poll` takes the result when
    it is there, and `after` decides what it means -- including what a refusal
    means, which is the service's own sentence and not one invented here.
    """

    def __init__(self, what: str, fn, after) -> None:
        self.what = what
        self.answer = None
        self.error = ""
        self.done = False
        self.after = after
        self._fn = fn
        self._thread = threading.Thread(target=self._work, daemon=True)

    def start(self) -> "Ask":
        self._thread.start()
        return self

    def _work(self) -> None:
        try:
            self.answer = self._fn()
        except (SystemExit, Exception) as exc:             # noqa: BLE001
            # `SystemExit` because that is how this tool says "here is what you
            # should read", and a service refusal arrives that way.
            self.error = str(exc).strip() or type(exc).__name__
        finally:
            self.done = True

    def join(self, timeout: float = 5.0) -> None:
        """Wait for the answer. For checks and for nothing else.

        The interface never calls this: `poll` takes the answer when it is ready
        and the frame keeps flowing until then.
        """
        self._thread.join(timeout)


class JobStream:
    """The queue, followed over the same stream the page reads.

    **The runs view used to re-read every job on a 400 ms clock**, which is a
    reading taken *at the front end*: news waited out the tick to be drawn, and a
    list that changed between two readings was drawn as it had been. `jobs.stream`
    is how the browser is told instead, so this is the terminal's end of it --
    one mechanism, woken by a line, with an interval that is the *worst* case for
    the numbers that move without one (bytes, rate, ETA) rather than the only
    case.

    A thread, not a comparison of the queue's revision each frame, because a
    comparison still has to decide when to look; the point is that a line wakes a
    reader, and only a blocked reader can be woken.

    **Readings are published with the revision they were taken at.** The rows come
    from two places -- this thread, and `_read_jobs` for a key that wants the
    queue now -- and a slow frame must not carry an older list over a newer one.
    """

    def __init__(self, manager) -> None:
        self._manager = manager
        self._lock = threading.Lock()
        self._rows: list[dict] = []
        self._revision = 0
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> "JobStream":
        """Follow the queue, if it is one that can be followed.

        The terminal seam drives a stub with `all()` and nothing else, and a stub
        given a revision of its own would be a fake that makes the check pass
        without the mechanism. Such a manager is read on demand instead, which is
        all it was ever asked for.
        """
        if self._manager is not None and hasattr(self._manager, "wait_for_change"):
            self._thread = threading.Thread(target=self._follow, daemon=True)
            self._thread.start()
        return self

    def _follow(self) -> None:
        try:
            for revision, rows in jobs.stream_jobs(self._manager):
                self.publish(revision, rows)
                if self._stop.is_set():
                    # Returning closes the generator, which is what ends the
                    # thread: `jobs.stream_jobs` never ends by itself, because a
                    # queue is never finished.
                    return
        except (Exception, SystemExit):                   # noqa: BLE001
            return                      # a manager that has gone is not an error

    def publish(self, revision: int, rows: list[dict]) -> None:
        with self._lock:
            if revision < self._revision:
                return
            self._revision, self._rows = revision, rows

    def read(self) -> list[dict]:
        with self._lock:
            return list(self._rows)

    def close(self) -> None:
        """Stop following. The reader ends on its next wake, within one interval."""
        self._stop.set()


# ----------------------------------------------------------------- the state

class App:
    """Stages, a cursor and a job. No terminal, and no clock it was not handed."""

    def __init__(self, server, *, colour: bool = True, size: tuple[int, int] = (100, 30),
                 entries: list[dict] | None = None) -> None:
        self.server = server
        self.colour = colour
        self.size = size
        self.stage = "sources"
        # Where `esc` goes when a run is being watched. A fetch started from the
        # fix panel goes back there, and one started from the list goes back to
        # the list -- "back" meaning the place the thing was started from is the
        # only reading that does not lose the operator's place.
        self.focus_from = "sources"
        self.cursor = 0
        self.message = ""
        self.subject = ""
        self.target = ""
        self.targets: list[str] = []
        self.kind = ""
        self.options: dict = {}
        self.job = None
        self.live: dict = {}
        self.status: dict = {}
        self.scroll = 0
        self.editing = False
        self.edit = ""
        self.edit_field = ""
        self.mask = False
        self.stage_since = 0.0
        self.entries = entries if entries is not None else self._library()
        # The fix panel's own state lives here rather than in its rows, for the
        # reason the page keeps `fixLast` and `fixBranch` outside its renderer: a
        # repaint must not erase what was typed, and its rows are rebuilt on every
        # frame.
        self.fix_game = ""
        self.fix_source = next(iter(zaku_webapp.FIX_SOURCES), "")
        self.fix_out = ""
        self.fix_branch = ""
        self.answers: dict | None = None
        self.creds: list[dict] = []
        # Questions in flight, oldest first. More than one, because the
        # server's own description is one of them: a lookup pressed while it
        # is still being answered must not be refused because the panel was
        # waiting on something else.
        self.tasks: list[Ask] = []
        # The queue is followed, not re-read: `JobStream` is the reader.
        self.stream = JobStream(getattr(server, "jobs", None)).start()
        self._local()
        self._read_jobs()
        self._describe()

    # -- reading -------------------------------------------------------

    def _library(self) -> list[dict]:
        """The machine's fetches, in the shape `sources_rows` takes.

        Every failure becomes a message rather than an exception: a front end that
        dies on a library file it could not parse is a front end that cannot tell
        you the library file is the problem.
        """
        try:
            rows = []
            for appid, entry in library.latest().items():
                raw = entry.to_dict()
                dest = str(raw.get("dest") or "")
                rows.append({
                    "appid": appid,
                    "name": raw.get("name") or "",
                    "dest": dest,
                    "there": bool(dest) and Path(dest).is_dir(),
                    "size_on_disk": raw.get("size_on_disk") or 0,
                    "branch": raw.get("branch") or "",
                })
            rows.sort(key=lambda row: (not row["there"], row["name"], row["appid"]))
            return rows
        except (Exception, SystemExit) as exc:            # noqa: BLE001
            self.message = f"the library could not be read: {exc}"
            return []

    def _local(self) -> None:
        """What the server already knows about itself, without asking anybody.

        **`Server.status()` is a network call.** `provider.list_providers()`
        asks Hubcap for its allowance, which is why the page pays it once on
        load and from an `await`. A terminal that paid it on every tab press --
        or every two seconds, which is what `poll` first did -- would freeze
        for as long as a dead service takes to time out, in front of a screen
        that has stopped moving. So the cheap half is read here, and the rest
        arrives through `_describe` on a thread.
        """
        manager = getattr(self.server, "jobs", None)
        self.status["root"] = str(getattr(self.server, "root", "") or
                                  self.status.get("root") or "")
        self.status["suggested_root"] = str(
            getattr(self.server, "suggested_root", "") or
            self.status.get("suggested_root") or self.status["root"])
        self.status["max_running"] = getattr(manager, "max_running", 0) or 0
        if not self.fix_out:
            # The page pre-fills the box with the *suggested* root, not the
            # configured one: on this machine the configured root is a Steam
            # library, where every download is refused, and a control whose
            # default is guaranteed to fail is a control that needs an
            # explanation before it can be used.
            self.fix_out = str(self.status.get("suggested_root") or "")

    def _describe(self) -> None:
        """The rest of `status()`, asked off the drawing thread.

        Its answers are the closed lists -- the OS choices, the providers, the
        four fix sources -- and the credential booleans. None of them is
        needed to draw the first frame, which is the whole point: the screen
        appears immediately and the pickers fill in when the server has
        answered.
        """
        def after(answer, error) -> None:
            if error:
                self.message = f"the server could not describe itself: {error}"
                return
            answer = answer or {}
            self.status.update(answer)
            self.creds = answer.get("credentials") or self.creds
            if not self.fix_out:
                self.fix_out = str(answer.get("suggested_root") or "")

        self._ask("the server", self.server.status, after)

    def _read_jobs(self) -> None:
        """Take the queue's reading now, rather than waiting for the stream.

        The stream is what keeps the view current. This is for the keys that act
        *on* the queue -- `x`, `s`, `c`, `enter` -- where the operator pressed
        something about a list and the answer belongs in the next frame rather
        than whenever the reader wakes. A manager that has gone is not an error.
        """
        manager = getattr(self.server, "jobs", None)
        if manager is None:
            return
        try:
            # The revision **before** the rows, so a reading is never published
            # under a number newer than itself: a stale list stamped as current
            # would survive every later snapshot until the next change.
            seen = getattr(manager, "revision", 0)
            self.stream.publish(seen, [job.to_dict() for job in manager.all()])
        except (Exception, SystemExit):                   # noqa: BLE001
            return

    @property
    def jobs(self) -> list[dict]:
        """The last reading the stream published -- not a read of the queue.

        One name, because there is one reading: `poll` does not go and look, and a
        second copy of the list here is how the two would come to disagree.
        """
        return self.stream.read()

    def refresh(self) -> None:
        """Re-read everything local. No network: see `_local`."""
        if self.stage == "sources":
            self.entries = self._library()
        self._local()
        self._read_jobs()

    def rows(self) -> list[Row]:
        if self.stage == "sources":
            return sources_rows(self.entries)
        if self.stage == "actions":
            return action_rows(self.subject) + folder_extra_rows(self.subject)
        if self.stage == "options":
            return option_rows(self.kind, self.options, self._hints())
        if self.stage == "fixes":
            return fixes_menu(self.fix_game, self.fix_source, self.fix_out,
                              self.answers, self.fix_branch)
        if self.stage == "runs":
            return runs_rows(self.jobs)
        if self.stage == "creds":
            return creds_rows(self.creds)
        return []

    def _hints(self) -> dict[str, str]:
        """The closed lists the server declares, for the flags that are one."""
        choices = [str(value) for value in self.status.get("os_choices") or []]
        providers = [str(item.get("name")) for item in self.status.get("providers") or []
                     if isinstance(item, dict) and item.get("name")]
        return {"os": "|".join(choices), "provider": "|".join(providers)}

    def selected(self) -> Row | None:
        rows = self.rows()
        if not rows:
            return None
        return rows[min(self.cursor, len(rows) - 1)]

    def footer(self) -> str:
        if self.editing:
            return "typing · enter to take it · esc to abandon"
        if self.stage == "sources":
            return "up/down · enter choose or type · tab views · r rescan · q quit"
        if self.stage == "actions":
            return "up/down · enter flags · r run now · esc back · tab views · q quit"
        if self.stage == "options":
            return "up/down · space toggle · e edit · enter run · esc back · q quit"
        if self.stage == "run":
            return "x stop · l log · esc back (the run keeps going) · q quit"
        if self.stage == "done":
            return "enter back to the list · r run it again · q quit"
        if self.stage == "runs":
            return "up/down · enter open · x stop · s stop all · c clear · tab · q quit"
        if self.stage == "fixes":
            return "up/down · enter type/choose/fetch · r ask again · a secrets · q quit"
        return "up/down · enter store · v verify · d forget · tab views · q quit"

    # -- keys ----------------------------------------------------------

    def on_key(self, key: str) -> str | None:
        """Act on one key. Returns `"quit"` when the interface should close."""
        if self.editing:
            if key == "ctrl-c":
                return "quit"
            return self._typing(key)
        if key in ("ctrl-c", "q"):
            return "quit"
        if key == "tab":
            self._cycle()
            return None

        rows = self.rows()
        if key in ("up", "k") and rows:
            self.cursor = max(self.cursor - 1, 0)
            self.message = ""
        elif key in ("down", "j") and rows:
            self.cursor = min(self.cursor + 1, len(rows) - 1)
            self.message = ""
        elif key == "esc":
            self._back()
        elif self.stage == "sources":
            return self._sources_key(key)
        elif self.stage == "actions":
            return self._actions_key(key)
        elif self.stage == "options":
            return self._options_key(key)
        elif self.stage == "runs":
            return self._runs_key(key)
        elif self.stage == "fixes":
            return self._fixes_key(key)
        elif self.stage == "creds":
            return self._creds_key(key)
        elif self.stage == "run":
            if key == "x":
                self._stop()
            elif key == "l":
                self.scroll = 0 if self.scroll else 1
        elif self.stage == "done":
            if key == "enter":
                self._back()
            elif key == "r":
                return self._start()
        return None

    def _sources_key(self, key: str) -> str | None:
        row = self.selected()
        if key == "r":
            self.entries = self._library()
            self.message = f"{len(self.entries)} in the library"
            return None
        if row is None or key != "enter":
            return None
        if ":" in row.key:
            dest = row.key.split(":", 1)[1]
            if row.note == "gone":
                self.message = f"that folder is not there any more: {dest}"
                return None
            self._chosen("folder", dest)
            return None
        # An input row opens a field rather than choosing an empty target, which
        # would become `zaku auto ""`. **Only `enter` opens one**: `q` is quit, so
        # a printable key cannot also be the thing that starts typing without the
        # same key meaning two things in the same stage.
        self.editing = True
        self.edit = ""
        self.mask = False
        self.message = ""
        return None

    def _actions_key(self, key: str) -> str | None:
        row = self.selected()
        if key == "r":
            return self._run_now(row)
        if key != "enter":
            return None
        if row is not None and row.key == "add":
            self._add_to_library()
            return None
        self._choose_kind()
        return None

    def _typing(self, key: str) -> str | None:
        if key == "enter":
            text = self.edit.strip()
            self.editing = False
            self.mask = False
            if not text:
                self.message = "nothing typed"
                return None
            if self.stage == "options":
                self.options[self.edit_field] = text
                if self.edit_field == "out":
                    self.message = self._folder_note(text)
                self.edit_field = ""
                return None
            if self.stage == "fixes":
                field, self.edit_field = self.edit_field, ""
                if field == "game":
                    self.fix_game = text
                    # The rows below belong to the old title, so they go.
                    self.answers, self.cursor = None, 0
                elif field == "out":
                    self.fix_out = text
                elif field == "branch":
                    self.fix_branch = text
                return None
            if self.stage == "creds":
                field, self.edit_field = self.edit_field, ""
                self._store(field, text)
                return None
            row = self.selected()
            subject = SUBJECT_OF.get(row.key if row is not None and ":"
                                     not in row.key else "", "app")
            self._chosen(subject, text)
            return None
        if key == "esc":
            self.editing, self.edit, self.edit_field, self.mask = False, "", "", False
            self.message = ""
            return None
        if key == "backspace":
            self.edit = self.edit[:-1]
            return None
        if len(key) == 1 and key.isprintable():
            self.edit += key
        return None

    def _chosen(self, subject: str, target: str) -> None:
        self.subject, self.target = subject, target
        # **One job per target.** The page's "Run them all" loops over the id box
        # and submits each one; the composition is `auto`'s, so this is a split
        # and not a second pipeline. A folder, a package and a paste are single
        # targets by nature and are never split.
        self.targets = targets(target) if subject == "app" else [target]
        self.stage, self.cursor = "actions", 0
        self.message = (f"{len(self.targets)} targets, one run each"
                        if len(self.targets) > 1 else "")

    def _choose_kind(self) -> None:
        row = self.selected()
        if row is None or not row.key:
            return
        self.kind = row.key
        self.options = default_options(row.key)
        self.stage, self.cursor = "options", 0
        self.message = ""

    def _run_now(self, row: Row | None) -> str | None:
        """Start the selected action with the flags it would open with.

        **The options screen is a detour when there are no options to set**, and
        the page has no equivalent of it: a browser's Get box is a box and a
        button. `enter` still opens the flags -- that is where they are set -- but
        a download should not cost three keypresses to say "the defaults".

        The default flags are not nothing, which is the part worth stating: `auto`
        starts with `--api-emulator`, so this starts *that* rather than an empty
        dict. Flags already chosen for this kind are kept, because the screen that
        shows them is the one `enter` opens -- a key that quietly dropped a
        `--branch` somebody had typed would be worse than the keypress it saves.
        Choosing a different kind starts it fresh, since those flags are not this
        kind's.
        """
        if row is None or row.key not in zaku_webapp.KINDS:
            # `add` on a folder is a server call rather than a run, so it has no
            # argv to start and no flags to start it with.
            self.message = "that row is not a run: enter for it"
            return None
        if row.key != self.kind:
            self.kind, self.options = row.key, default_options(row.key)
        return self._start()

    def _options_key(self, key: str) -> str | None:
        row = self.selected()
        if key == "enter":
            return self._start()
        if row is None or not row.key:
            return None
        if key == "space":
            if row.toggle is None:
                self.message = f"--{row.key.replace('_', '-')} takes a value: e"
                return None
            self.options[row.key] = not row.toggle
            return None
        if key == "e" and row.toggle is None:
            self.editing = True
            self.mask = False
            self.edit_field = row.key
            self.edit = str(self.options.get(row.key) or "")
            return None
        return None

    def _runs_key(self, key: str) -> str | None:
        row = self.selected()
        manager = getattr(self.server, "jobs", None)
        if key == "enter" and row is not None and row.key:
            job = manager.get(row.key) if manager is not None else None
            if job is None:
                self.message = "that run is no longer in the queue"
                self._read_jobs()
                return None
            self._focus(job, from_stage="runs")
            return None
        if key == "x" and row is not None and row.key:
            self._cancel(row.key)
            return None
        if key == "s":
            self._stop_all()
        elif key == "c":
            gone = manager.clear_finished() if manager is not None else 0
            self.message = (f"cleared {gone} finished run(s)" if gone
                            else "nothing to clear")
            self._read_jobs()
        return None

    def _fixes_key(self, key: str) -> str | None:
        row = self.selected()
        if key == "a":
            # The secrets are the fix panel's other half: a lua.tools fetch needs
            # a token and a Ryuu fetch needs a cookie or a key, so the way to the
            # panel that stores one is one key from the panel that spends it.
            self.stage, self.cursor, self.message = "creds", 0, ""
            return None
        if key == "r":
            self._lookup()
            return None
        if key != "enter" or row is None:
            return None
        if row.key in ("game", "out", "branch"):
            self.editing, self.mask = True, False
            self.edit_field = row.key
            self.edit = {"game": self.fix_game, "out": self.fix_out,
                         "branch": self.fix_branch}.get(row.key, "")
            return None
        if row.key.startswith("source:"):
            self.fix_source = row.key.split(":", 1)[1]
            self.answers, self.cursor = None, 0
            label = zaku_webapp.FIX_SOURCES.get(self.fix_source, {}).get(
                "label", self.fix_source)
            self.message = f"asking {label}: enter on look up"
            return None
        if row.key == "lookup":
            self._lookup()
            return None
        if row.key.startswith("request:"):
            self._request(row.key.split(":", 1)[1])
            return None
        if row.key.startswith("fix:"):
            self._fetch(int(row.key.split(":", 1)[1]))
            return None
        return None

    def _creds_key(self, key: str) -> str | None:
        row = self.selected()
        if row is None or not row.key.startswith("cred:"):
            return None
        service = row.key.split(":", 1)[1]
        if not service:
            return None
        if key == "enter":
            self.editing, self.mask, self.edit_field, self.edit = True, True, service, ""
            self.message = ("typing a value · it goes to a 0600 file and is never "
                            "read back")
        elif key == "v":
            self._verify(service)
        elif key == "d":
            self._forget(service)
        return None

    # -- doing ---------------------------------------------------------

    def _add_to_library(self) -> None:
        try:
            answer = self.server.add_library(self.target)
        except (KeyError, OSError, ValueError, SystemExit) as exc:
            self.message = str(exc) or "not added"
            return
        self.message = f"added {answer.get('added') or self.target}"
        self.entries = self._library()

    def _folder_note(self, text: str) -> str:
        """Whether the folder just typed would be refused, asked of the real guard.

        The same question the page asks `/api/check-folder`, so the terminal
        cannot offer the `--allow-in-steam-library` toggle on a folder that does
        not need it -- nor hide it on the one that does.
        """
        try:
            answer = self.server.folder_answer(text) or {}
        except (Exception, SystemExit) as exc:            # noqa: BLE001
            return f"{text}: {exc}"
        if answer.get("refuses"):
            return (f"{text} is refused ({answer.get('code')}); "
                    "turn on --allow-in-steam-library to override")
        return ""

    def _lookup(self) -> None:
        """Ask one catalogue about one title, through the server's own argv.

        `/api/fixes` is `--json --dry-run` with the source's flag, so a lookup
        cannot download -- which is what makes it safe to press twice.
        """
        game = self.fix_game.strip()
        if not game and self.subject == "app":
            game = self.target.strip()
        if not game:
            self.message = "type an app id or a name first"
            return
        source = self.fix_source
        if source not in zaku_webapp.FIX_SOURCES:
            self.message = "no fix source to ask"
            return
        label = zaku_webapp.FIX_SOURCES[source]["label"]

        def after(answer, error) -> None:
            if error:
                self.answers = None
                self.message = error
                return
            answer = answer or {}
            if not answer.get("ok"):
                self.answers = None
                self.message = str(answer.get("error") or
                                   "the catalogue could not be read")
                return
            self.answers = answer
            if answer.get("appid"):
                self.fix_game = str(answer["appid"])
            count = int(answer.get("count") or 0)
            self.cursor = 0
            # An empty catalogue is stated as an absence, never as a success with
            # no rows -- which is `DESIGN.md` rule 1 exactly.
            self.message = (f"{answer.get('label') or label}: {count} fix(es)"
                            if count else
                            f"{answer.get('label') or label} has no entry for "
                            f"{answer.get('game') or game}")

        self._ask(label, lambda: self.server.fixes(game, source), after)

    def _request(self, kind: str) -> None:
        """One of Ryuu's three asks. Each spends a rate-limited request."""
        game = self.fix_game.strip() or self.target.strip()
        if not game:
            self.message = "type an app id first"
            return
        branch = self.fix_branch.strip()
        if kind == "branch" and not branch:
            self.message = "a branch ask needs a branch name"
            return

        def after(answer, error) -> None:
            if error:
                self.message = error
                return
            answer = answer or {}
            # The service's own sentence, exactly as the route handed it over:
            # "already queued" and "slow down" are different answers and only the
            # body knows which it sent.
            self.message = str(answer.get("detail") or
                               (f"Ryuu answered {answer.get('status')}"
                                if answer.get("status") else "no answer"))

        self._ask(f"Ryuu ({kind})",
                  lambda: self.server.ryuu_request(game, kind, branch), after)

    def _fetch(self, index: int) -> None:
        """Start the archive fetch for one catalogue entry, as a job.

        The options are the source's own flag from `FIX_SOURCES`, so a source
        added to the server's table reaches this without a second list. `lua` is
        the one whose fetch is a workflow, and the panel asks for the narrow half
        of it -- `--fetch --slot fix`, the archive and not the build -- because
        downloading a whole game from a Fetch button is not what the button said.
        """
        answer = self.answers or {}
        fixes = answer.get("fixes") or []
        if not 0 <= index < len(fixes):
            return
        fix = fixes[index]
        if fix.get("obstacle"):
            self.message = str(fix["obstacle"])
            return
        if not fix.get("applicable", True):
            self.message = "that entry is not usable here"
            return
        spec = zaku_webapp.FIX_SOURCES.get(self.fix_source, {})
        options: dict = {}
        flag = str(spec.get("flag") or "")
        if flag:
            options[flag.lstrip("-").replace("-", "_")] = True
        if self.fix_source == "lua":
            if "fix" not in (fix.get("slots") or []):
                self.message = ("that release has no archive: only a manifest slot, "
                                "which `zaku fixes --fetch` fetches with the game")
                return
            options["fetch"] = True
            options["slot"] = "fix"
        if self.fix_out:
            options["out"] = self.fix_out
        target = str(answer.get("appid") or self.fix_game or self.target)
        try:
            job = self.server.start("fixes", target, options)
        except (SystemExit, Exception) as exc:            # noqa: BLE001
            self.message = str(exc) or "the fetch could not be started"
            return
        self._focus(job, from_stage="fixes")

    def _store(self, service: str, value: str) -> None:
        """Store one pasted secret. The value goes to `fixauth`, never to a job."""
        try:
            answer = self.server.store_credential(service, value)
        except (KeyError, OSError, ValueError, SystemExit) as exc:
            self.message = str(exc).strip("'") or "not stored"
            return
        self.creds = (answer or {}).get("credentials") or self.creds
        self.status["credentials"] = self.creds
        label = next((entry.get("label") for entry in self.creds
                      if entry.get("id") == service), service)
        self.message = f"{label} stored. The value is never read back."

    def _verify(self, service: str) -> None:
        """Ask the service whether what would be sent still works."""
        def after(answer, error) -> None:
            if error:
                self.message = error
                return
            answer = answer or {}
            self.message = str(answer.get("detail") or
                               ("works" if answer.get("ok") else "no answer"))
        self._ask(service, lambda: self.server.test_credential(service), after)

    def _forget(self, service: str) -> None:
        try:
            answer = self.server.clear_credential(service) or {}
        except (KeyError, OSError, SystemExit) as exc:
            self.message = str(exc).strip("'") or "not removed"
            return
        self.creds = answer.get("credentials") or self.creds
        self.status["credentials"] = self.creds
        self.message = (f"{service} forgotten" if answer.get("removed")
                        else f"{service} had nothing stored")

    def _ask(self, what: str, fn, after) -> None:
        # Four is arbitrary and it is a cap: every ask is a thread waiting on a
        # service, and a hand on an arrow key can start one per press.
        if len(self.tasks) >= 4:
            self.message = "too many questions in flight: wait for one"
            return
        self.tasks.append(Ask(what, fn, after).start())
        self.message = f"asking {what}…"

    def _start(self) -> str | None:
        self.message = ""
        started = []
        for target in (self.targets or [self.target]):
            try:
                started.append(self.server.start(self.kind, target,
                                                 dict(self.options)))
            except (SystemExit, Exception) as exc:        # noqa: BLE001
                # A refusal from the argv builder *is* the message --
                # `Server.start` raises `KeyError` naming the kinds it has -- so
                # it is reported rather than swallowed into a screen that just
                # did nothing.
                self.message = str(exc) or f"{self.kind} could not be started"
                break
        if not started:
            return None
        if len(started) == 1:
            self._focus(started[0], from_stage="options")
            return None
        # More than one is the queue's business: the cap decides how many are in
        # flight, and watching one of several would be the terminal telling the
        # operator a number it cannot see.
        self.stage, self.cursor, self.scroll = "runs", 0, 0
        self.message = f"{len(started)} queued"
        self._read_jobs()
        return None

    def _focus(self, job, from_stage: str) -> None:
        self.job = job
        self.live = job.to_dict() if job is not None else {}
        self.focus_from = from_stage if from_stage in ("runs", "fixes") else "sources"
        self.stage, self.cursor, self.scroll = "run", 0, 0

    def _stop(self) -> None:
        if self.job is None:
            return
        self._cancel(getattr(self.job, "id", ""))

    def _cancel(self, job_id: str) -> None:
        manager = getattr(self.server, "jobs", None)
        ok = manager.cancel(job_id) if manager is not None and job_id else False
        self.message = "stop asked for" if ok else "it has already finished"
        self._read_jobs()

    def _stop_all(self) -> None:
        manager = getattr(self.server, "jobs", None)
        if manager is None:
            self.message = "no queue to stop"
            return
        asked = sum(1 for job in manager.active() if manager.cancel(job.id))
        self.message = (f"stop asked for {asked} run(s)" if asked
                        else "nothing is running")
        self._read_jobs()

    def _cycle(self) -> None:
        """`tab`: the next view. One key, because there is one hand."""
        here = self.stage if self.stage in VIEWS else "sources"
        self.stage = VIEWS[(VIEWS.index(here) + 1) % len(VIEWS)]
        self.cursor, self.scroll, self.message = 0, 0, ""
        if self.stage == "sources":
            self.entries = self._library()
        else:
            self.refresh()

    def _back(self) -> None:
        self.message = ""
        if self.stage == "actions":
            self.stage, self.cursor = "sources", 0
        elif self.stage == "options":
            self.stage, self.cursor = "actions", 0
        elif self.stage in ("run", "done"):
            # Back to the list while the job runs: the job belongs to the server,
            # so leaving the stage does not stop it, and the footer says so.
            self.stage, self.cursor = self.focus_from, 0
            self.job, self.live, self.scroll = None, {}, 0
            self.refresh()
        else:
            self.stage, self.cursor = "sources", 0
            self.entries = self._library()
        self.cursor = min(self.cursor, max(len(self.rows()) - 1, 0))

    # -- the job -------------------------------------------------------

    def poll(self) -> None:
        """Take the answers that are in, and notice when a job ends.

        No queue reading here: `JobStream` is woken by the queue, so the frame
        draws whatever has arrived by the time it is drawn. What is left is the
        two things that are not the queue -- a question answered on a thread, and
        the job this view is following reaching a state with nothing after it.
        """
        for ask in [ask for ask in self.tasks if ask.done]:
            self.tasks.remove(ask)
            ask.after(ask.answer, ask.error)
            # **"asking X…" is a claim about the clock, so it stops when the
            # answer arrives.** `after` usually replaces it with what the
            # question meant -- a row count, a service's sentence -- but the
            # one ask with no message of its own (`status()`) left the panel
            # saying it was still asking after it had answered.
            if self.message == f"asking {ask.what}…":
                self.message = ""
        if self.job is not None:
            try:
                self.live = self.job.to_dict()
            except Exception:                             # noqa: BLE001
                self.live = {}
            if self.stage == "run" and self.live.get("state") in ("done", "failed",
                                                                 "cancelled"):
                self.stage, self.cursor = "done", 0

    def settle(self, timeout: float = 3.0) -> None:
        """Wait for the questions in flight. For `--render-once` and checks.

        The interface never calls this -- `poll` takes each answer when it is
        ready and the frame keeps moving until then -- but one frame printed
        to a pipe has no next frame, so the only honest thing it can show is
        the answer it already has. Bounded, because a pipe must not wait out
        a service that is not answering: the frame is worth having either way.
        """
        deadline = time.monotonic() + timeout
        while self.tasks and time.monotonic() < deadline:
            self.poll()
            if self.tasks:
                time.sleep(0.02)

    # -- drawing -------------------------------------------------------

    def _rhythm(self) -> str:
        """`running/cap` for the compact header, where there is no room for more."""
        cap = self.status.get("max_running") or 0
        running = sum(1 for job in self.jobs if job.get("state") == "running")
        if not cap:
            return f"{running} running" if running else ""
        return f"{running}/{cap}"

    def _dials(self, width: int) -> str:
        """The page's three dials, as one line.

        Energy, Rhythm and Motion are the page's header, and they are one line
        here because a terminal has no room for three cards. The numbers are the
        same ones: a rate across running jobs, how many are in flight against the
        cap, how many are waiting, and where the leading run has got to.
        """
        if width < 60:
            return ""
        running = [job for job in self.jobs if job.get("state") == "running"]
        queued = sum(1 for job in self.jobs if job.get("state") == "queued")
        rate = sum(float(job.get("rate") or 0.0) for job in running
                   if job.get("total"))
        cap = self.status.get("max_running") or 0
        bits = [parallel.human_rate(rate) + "/s" if running else "no throughput",
                (f"{len(running)}/{cap} running" if cap
                 else f"{len(running)} running"),
                f"{queued} waiting" if queued else ""]
        lead = running[-1] if running else None
        if lead:
            bits.append(f"{lead.get('phase') or 'starting'} "
                        f"{float(lead.get('fraction') or 0) * 100:.0f}%"
                        f" · {lead.get('title') or ''}")
        return clip("  ".join(bit for bit in bits if bit), width)

    def frame(self, now: float) -> list[str]:
        """The whole screen, as lines. Pure: `now` is the only clock."""
        width, height = max(self.size[0], MIN_W), max(self.size[1], MIN_H)
        compact = width < COMPACT_W or height < COMPACT_H
        intro = ease_out_cubic((now - self.stage_since) / INTRO_SECONDS)
        body = self._body(width - (0 if compact else 4), height, compact, intro)
        if compact:
            lines = [self._compact_head(width, intro)] + body[: max(height - 2, 1)]
            lines += [""] * (height - 1 - len(lines))
            return lines + [clip(self.footer(), width)]
        return self._framed(body, width, height, intro)

    def _compact_head(self, width: int, intro: float) -> str:
        rhythm = self._rhythm()
        tail = f" · {self.stage}" + (f" · {rhythm}" if rhythm else "")
        if self.colour:
            return gradient("zaku", start=0.15 * intro) + DIM + tail + RESET
        return "zaku" + tail

    def _framed(self, body: list[str], width: int, height: int,
                intro: float) -> list[str]:
        inner = width - 4
        if self.colour:
            rule = max(width - 12 - len(self.stage), 2)
            top = (f"╭─ {gradient('zaku', start=0.15 * intro)} "
                   + "─" * rule + f" {DIM}{self.stage}{RESET} ─╮")
            side, blank, bottom = "│", " " * inner, "╰" + "─" * (width - 2) + "╯"
        else:
            rule = max(width - 14 - len(self.stage), 2)
            top = f"+-- zaku " + "-" * rule + f" {self.stage} --+"
            side, blank, bottom = "|", " " * inner, "+" + "-" * (width - 2) + "+"
        keys = self.footer()
        lines = [top]
        for line in body[: height - 3]:
            lines.append(f"{side} {fit(line, inner)} {side}")
        while len(lines) < height - 2:
            lines.append(f"{side} {blank} {side}")
        # The keys get the last row inside the frame rather than a line of
        # pixels under it: on a 20-row terminal a footer outside the box is the
        # first thing to scroll off.
        if self.colour:
            lines.append(f"{side} {DIM}{fit(clip(keys, inner), inner)}{RESET} {side}")
        else:
            lines.append(f"{side} {fit(clip(keys, inner), inner)} {side}")
        lines.append(bottom)
        return lines

    def _body(self, width: int, height: int, compact: bool,
              intro: float) -> list[str]:
        dials = "" if compact else self._dials(width)
        room = height - (1 if dials else 0)
        lines = [dials] if dials else []
        if self.stage in ("run", "done"):
            lines += self._job_body(width, room, compact, intro)
        else:
            lines += self._list_body(width, room, compact, intro)
        return lines

    def _list_body(self, width: int, height: int, compact: bool,
                   intro: float) -> list[str]:
        rows = self.rows()
        extra = self._runs_log(width, height) if self.stage == "runs" else []
        room = max(height - (6 if compact else 9) - len(extra), 1)
        start = 0
        if len(rows) > room:
            start = min(max(self.cursor - room // 2, 0), len(rows) - room)
        lines = []
        # No banner without colour: it is drawn in block characters, and a
        # console that refused VT is a console to draw plainly for.
        if not compact and height >= 20 and self.colour:
            for banner in banner_lines():
                pad = max((width - len(banner)) // 2, 0)
                lines.append(" " * pad + gradient(banner, start=0.1 * intro))
        lines.append(self._list_head(width, len(rows)))
        for offset, row in enumerate(rows[start: start + room]):
            lines.append(self._row_line(row, start + offset == self.cursor, width))
        lines += extra
        if self.editing:
            lines.append(self._edit_line())
        if self.message:
            lines.append(clip(self.message, width))
        return lines[: max(height - 3, 1)]

    def _runs_log(self, width: int, height: int) -> list[str]:
        """The selected run's last lines, the way the page's card carries them.

        A run's log is a sentence per line, and a queue row is a phase and a
        percentage -- so the lines belong under the list rather than inside a
        row. **Six of them, and none at all on a short frame**: the list is what
        the view is for, and a log that pushed two of three runs off the bottom
        would be the tail wagging the dog.

        The lines are `to_dict`'s tail, which the stream republishes on every
        change, so this is the live log rather than the one the run ended with.
        """
        if height < 18:
            return []
        row = self.selected()
        if row is None or not row.key:
            return []
        job = next((item for item in self.jobs
                    if str(item.get("id") or "") == row.key), None)
        if job is None:
            return []
        lines = [str(line) for line in (job.get("log") or []) if str(line).strip()]
        shown = [clip("  " + line, width) for line in lines[-6:]]
        if self.colour:
            return [DIM + line + RESET for line in shown]
        return shown

    def _list_head(self, width: int, count: int) -> str:
        if self.stage == "sources":
            where = "what to run"
        elif self.stage == "actions":
            where = f"{self.subject} · {self.target}"
        elif self.stage == "options":
            where = f"{self.kind} · {self.target}"
        elif self.stage == "fixes":
            where = (f"fix sources · {self.fix_source} · "
                     f"{self.fix_game or 'no title yet'}")
        elif self.stage == "runs":
            where = "the queue"
        else:
            where = "the secrets a fetch needs"
        tail = f"  {count} row(s)" if count else "  nothing here"
        if self.colour:
            return (BOLD + clip(where, max(width - len(tail), 1)) + RESET
                    + DIM + tail + RESET)
        return clip(where, max(width - len(tail), 1)) + tail

    def _row_line(self, row: Row, chosen: bool, width: int) -> str:
        """One row, always inside `width`.

        **The note is what gets clipped last but it is not allowed to squeeze the
        label to nothing.** A catalogue's obstacle can be a sentence, and the old
        arithmetic subtracted its whole length from the label's room -- so a row
        with an obstacle read as one character and an ellipsis. The label keeps at
        least six cells, then the detail, then whatever the note has left.
        """
        note = row.note if row.note else ""
        detail = row.detail if row.detail and width > 60 else ""
        keep = width - (len(note) + 2 if note else 0)
        label_width = max(min(keep, max(width // 2, 8)), 6)
        text = clip(row.label, label_width)
        if detail and len(text) + 2 < keep:
            text += "  " + clip(detail, keep - len(text) - 2)
        if note:
            text += "  " + clip(note, max(width - len(text) - 2, 0))
        marker = ("▌ " if self.colour else "> ") if chosen else "  "
        # The width is a property, not an intention: `zaku_check` asserts no
        # line is wider than the frame at seven sizes, and a note that was one
        # character too long is exactly the kind of thing only a property finds.
        line = clip(marker + text, width)
        if chosen and self.colour:
            return BOLD + sgr(ramp_at(0.0)) + line + RESET
        return line

    def _edit_line(self) -> str:
        """What is being typed. A credential shows its length and nothing else."""
        shown = "•" * len(self.edit) if self.mask else self.edit
        if self.colour:
            return gradient("  typing", start=0.5) + f" {shown}▏"
        return f"  typing: {shown}▏"

    def _job_body(self, width: int, height: int, compact: bool,
                  intro: float) -> list[str]:
        live = self.live or {}
        state = live.get("state") or "queued"
        fraction = float(live.get("fraction") or 0.0)
        done, total = int(live.get("done") or 0), int(live.get("total") or 0)
        rate = float(live.get("rate") or 0.0)
        eta = live.get("eta")
        bar_w = max(min(width - 24, 40), 8)
        # The title the manager gave the job, so a run opened from the queue
        # still says which one it is -- `kind · target` is only known when this
        # front end started it.
        title = str(live.get("title") or "") or f"{self.kind} · {self.target}"
        lines = [
            clip(title, width),
            clip(str(live.get("phase") or ""), width),
            f"{bar(fraction, bar_w, colour=self.colour, shift=0.2 * intro)} "
            f"{fraction * 100:5.1f}%",
        ]
        sized = (f"{parallel.human(done)}/{parallel.human(total)}"
                 if total else parallel.human(done))
        tail = (f"{sized}  {parallel.human_rate(rate)}  "
                f"{parallel.duration(float(live.get('seconds') or 0.0))}")
        if eta:
            tail += f"  ETA {parallel.duration(float(eta))}"
        lines.append(clip(tail, width))
        if self.stage == "done":
            verdict = {"done": "[ ok ]", "failed": "[fail]",
                       "cancelled": "[stop]"}.get(state, f"[{state}]")
            lines.append(clip(f"{verdict} {live.get('error') or live.get('result') or ''}",
                              width))
        tail_log = live.get("log") or []
        room = max(height - (6 if compact else 12), 1)
        if self.scroll:
            room = max(height - 4, 1)
        for line in tail_log[-room:]:
            lines.append(clip("  " + line, width))
        if self.message:
            lines.append(clip(self.message, width))
        return lines[: max(height - 3, 1)]


# ------------------------------------------------------------------ terminal

KEYS = {
    "\r": "enter", "\n": "enter", "\x1b": "esc", " ": "space",
    "\t": "tab", "\x7f": "backspace", "\b": "backspace", "\x03": "ctrl-c",
}

ARROWS = {"H": "up", "P": "down", "K": "left", "M": "right"}
CSI = {"A": "up", "B": "down", "C": "right", "D": "left"}


def key_from(chunk: str) -> str:
    """One chunk of input as a key name. Pure, so the mapping is checkable.

    The three encodings are three platforms' conventions and all three are here
    on purpose: `\\x1b[A` is xterm, `\\x00H` is what `msvcrt` reports on an old
    Windows console, and `\\xe0H` is what it reports on a newer one.
    """
    if chunk in KEYS:
        return KEYS[chunk]
    if len(chunk) == 2 and chunk[0] in ("\x00", "\xe0"):
        return ARROWS.get(chunk[1], "")
    if len(chunk) >= 3 and chunk[0] == "\x1b" and chunk[1] == "[":
        return CSI.get(chunk[2], "")
    if len(chunk) == 1 and chunk not in ("\x00", "\xe0"):
        return chunk
    return ""


class _StreamKeys:
    """Keys off a stream that is not a Windows console, read on a thread.

    **`msvcrt` reads a console and nothing else, and `select` does not work on a
    pipe or a pty on this platform.** So a terminal that is a pty -- Git Bash's
    `mintty` is the common one, and it is where this repository is developed --
    had no key source at all: `kbhit()` answers 0 for ever, so the interface
    painted and every key including `q` was ignored, which is a screen that can
    only be left by closing the window. A thread blocking on `read` is the one
    portable answer, and it costs a daemon thread that dies with the process.
    """

    def __init__(self, stream) -> None:
        self._chars: queue.Queue = queue.Queue()
        # **The raw descriptor, not the buffered object.** A daemon thread parked
        # inside `BufferedReader.read` holds that object's lock, and CPython's
        # shutdown wants it to finalise the buffer -- so quitting the interface on
        # a live pty died with `_enter_buffered_busy ... at interpreter shutdown`
        # and a segmentation fault. `os.read` takes no Python-level lock, so a
        # thread left in it is simply abandoned when the process goes, which is
        # what a daemon thread is for. A stream with no descriptor (a check's
        # `BytesIO`) is read directly and is never left blocked.
        try:
            self._fd = stream.fileno()
        except (AttributeError, OSError, ValueError):
            self._fd = None
        self._stream = getattr(stream, "buffer", stream)
        self._decoder = codecs.getincrementaldecoder("utf-8")("replace")
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self) -> None:
        while True:
            try:
                raw = (os.read(self._fd, 1) if self._fd is not None
                       else self._stream.read(1))
            except (OSError, ValueError):
                break
            if not raw:
                break
            text = raw if isinstance(raw, str) else self._decoder.decode(
                raw, final=False)
            for char in text:
                self._chars.put(char)
        # **Sticky.** A stream at EOF stays at EOF, so `take` returns "" rather
        # than waiting out its whole timeout for a key that cannot arrive.
        self._chars.put(None)

    def take(self, timeout: float) -> str:
        """One key, or `""` when nothing arrived inside `timeout`."""
        try:
            char = self._chars.get(timeout=max(timeout, 0.0))
        except queue.Empty:
            return ""
        if char is None:
            self._chars.put(None)
            return ""
        if char != "\x1b":
            return char
        # An escape sequence arrives one character at a time, so only what is
        # already there is collected: a bare escape must stay a bare escape,
        # which is the `esc` key. The same rule as the `termios` branch below.
        rest = ""
        while len(rest) < 2:
            try:
                more = self._chars.get(timeout=0.005)
            except queue.Empty:
                break
            if more is None:
                self._chars.put(None)
                break
            rest += more
        return char + rest


_STDIN, _STDOUT = -10, -11


def windows_console(handle: int) -> bool:
    """Whether that standard handle is a Windows console, not a pty or a pipe.

    **`sys.stdin.isatty()` is not this question on this platform.** An MSYS
    terminal hands Python a pty, so `isatty()` is true, `os.name` is `"nt"` and
    there is still no console handle behind it -- which is why the two branches
    that used to be "Windows or not" are "a console or not" here.
    """
    try:
        import ctypes
        kernel = ctypes.windll.kernel32
        mode = ctypes.c_uint32()
        return bool(kernel.GetConsoleMode(kernel.GetStdHandle(handle),
                                          ctypes.byref(mode)))
    except (OSError, AttributeError, ImportError):
        return False


class Terminal:
    """The only class here that knows a screen exists."""

    def __init__(self, colour: bool = True) -> None:
        self.colour = colour
        self._saved = None
        self._stream: _StreamKeys | None = None

    def enable(self) -> None:
        """VT on Windows; cbreak elsewhere. Idempotent by construction."""
        if os.name == "nt":
            if windows_console(_STDOUT):
                try:
                    import ctypes
                    kernel = ctypes.windll.kernel32
                    handle = kernel.GetStdHandle(_STDOUT)
                    mode = ctypes.c_uint32()
                    if not kernel.GetConsoleMode(handle, ctypes.byref(mode)) or \
                            not kernel.SetConsoleMode(handle, mode.value | 0x0004):
                        # ENABLE_VIRTUAL_TERMINAL_PROCESSING. An old console: the
                        # interface still runs, in ASCII, rather than refusing.
                        self.colour = False
                except (OSError, AttributeError, ImportError):
                    self.colour = False
            # **No console but a tty is a pty, and a pty speaks ANSI.** Dropping
            # the colour here is what made this interface plain in the terminal
            # it is developed in; there is no mode to set and nothing to give up.
            if not windows_console(_STDIN):
                self._stream = _StreamKeys(sys.stdin)
            return
        try:
            import termios
            import tty
            fileno = sys.stdin.fileno()
            self._saved = termios.tcgetattr(fileno)
            tty.setcbreak(fileno)
        except (OSError, ValueError, AttributeError):
            # There is no termios to change: stdin is a pipe or a file rather
            # than a tty. Keys still arrive, so they are read as a stream, the
            # same way a Windows pty is -- and that is what lets a check drive
            # the whole loop through a pipe on a machine with no pty at all.
            self._stream = _StreamKeys(sys.stdin)

    def restore(self) -> None:
        if self._saved is not None:
            import termios
            termios.tcsetattr(sys.stdin.fileno(), termios.TCSADRAIN, self._saved)
            self._saved = None

    def __enter__(self) -> "Terminal":
        self.enable()
        if self.colour:
            sys.stdout.write("\x1b[?1049h\x1b[?25l\x1b[2J")
            sys.stdout.flush()
        return self

    def __exit__(self, *_exc) -> None:
        if self.colour:
            sys.stdout.write(RESET + "\x1b[?25h\x1b[?1049l")
            sys.stdout.flush()
        self.restore()

    def size(self) -> tuple[int, int]:
        try:
            columns, lines = os.get_terminal_size()
        except OSError:
            columns, lines = 100, 30
        return max(columns, MIN_W), max(lines, MIN_H)

    def write(self, lines: list[str]) -> None:
        body = "\r\n".join(lines)
        if self.colour:
            sys.stdout.write("\x1b[H\x1b[2J" + body)
        else:
            sys.stdout.write(body + "\r\n")
        sys.stdout.flush()

    def read_key(self, timeout: float) -> str:
        """One key, or `""` when nothing was pressed inside `timeout`."""
        if self._stream is not None:
            return key_from(self._stream.take(timeout))
        deadline = time.monotonic() + timeout
        while True:
            chunk = self._poll()
            if chunk:
                return key_from(chunk)
            if time.monotonic() >= deadline:
                return ""
            time.sleep(0.008)

    def _poll(self) -> str:
        if os.name == "nt":
            import msvcrt
            if not msvcrt.kbhit():
                return ""
            first = msvcrt.getwch()
            if first in ("\x00", "\xe0"):
                return first + (msvcrt.getwch() if msvcrt.kbhit() else "")
            return first
        import select
        ready, _, _ = select.select([sys.stdin], [], [], 0)
        if not ready:
            return ""
        first = os.read(sys.stdin.fileno(), 1).decode("utf-8", "replace")
        if first != "\x1b":
            return first
        # An escape sequence arrives one byte at a time, so the rest is collected
        # only when it is already there: a bare escape must stay a bare escape,
        # which is the `esc` key.
        rest = ""
        while len(rest) < 2:
            more, _, _ = select.select([sys.stdin], [], [], 0.005)
            if not more:
                break
            rest += os.read(sys.stdin.fileno(), 1).decode("utf-8", "replace")
        return first + rest


# ----------------------------------------------------------------- entrypoint

def at_a_terminal() -> bool:
    """Whether there is a terminal to draw into.

    Its own function, not an inline `isatty()`: a check has to be able to say no
    without a pseudo-terminal, and a check that can only run where a console
    exists is a check that never runs on CI or in a pipe.
    """
    return bool(sys.stdin.isatty() and sys.stdout.isatty())


def run(server, *, colour: bool = True) -> int:
    """The loop. Only this function and `Terminal` need a console."""
    utf8_stdout()
    if not at_a_terminal():
        print("zaku tui needs a terminal: stdin or stdout is redirected.\n"
              "`zaku tui --render-once` prints one frame instead, which is what\n"
              "a pipe or a test can read.", file=sys.stderr)
        return 2
    app = App(server, colour=colour)
    with Terminal(colour=colour) as terminal:
        app.colour = terminal.colour
        app.stage_since = time.monotonic()
        previous: list[str] = []
        while True:
            started = time.monotonic()
            app.size = terminal.size()
            key = terminal.read_key(STAGE_MS.get(app.stage, 50) / 1000.0)
            if key:
                if app.on_key(key) == "quit":
                    app.stream.close()
                    return 0
                app.stage_since = time.monotonic()
            app.poll()
            frame = app.frame(time.monotonic())
            if frame != previous:
                terminal.write(frame)
                previous = frame
            left = STAGE_MS.get(app.stage, 50) / 1000.0 - (time.monotonic() - started)
            if left > 0:
                time.sleep(left)


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(
        prog="zaku_tui",
        description="A terminal front end. `zaku tui` starts it; this is the "
                    "same thing, and it also renders one frame for a pipe.")
    parser.add_argument("--root", default="",
                       help="where downloads go (default: the CLI's root)")
    parser.add_argument("--render-once", action="store_true",
                       help="print one frame and exit, for a pipe or a test")
    parser.add_argument("--size", default="",
                       help="COLSxROWS to lay the frame out for")
    parser.add_argument("--view", default="sources",
                       choices=VIEWS,
                       help="which view a single rendered frame shows")
    parser.add_argument("--no-colour", "--no-color", dest="colour",
                       action="store_false", default=True,
                       help="no SGR at all: ascii box, no gradient")
    parser.add_argument("--auth-dir", default="",
                       help="where a stored credential lives; a test points "
                            "this at a temporary directory")
    # `zaku web` has this and it is the cap the page's dial reads, so a `tui`
    # that accepted it and dropped it would be the flag-that-does-nothing this
    # repository has recorded four times.
    parser.add_argument("--max-running", type=int, default=0,
                       help="runs in flight at once (default: the CLI's)")
    args = parser.parse_args(argv)

    utf8_stdout()
    colour = args.colour and not os.environ.get("NO_COLOR")
    server = zaku_webapp.Server(root=args.root or None,
                                auth_dir=args.auth_dir or "",
                                max_running=args.max_running)
    if not args.render_once:
        return run(server, colour=colour)

    size = (100, 30)
    if args.size:
        width, _, height = args.size.partition("x")
        try:
            size = (int(width), int(height))
        except ValueError:
            print(f"--size wants COLSxROWS, not {args.size!r}", file=sys.stderr)
            return 2
    app = App(server, colour=colour, size=size)
    app.stage = args.view if args.view in VIEWS else "sources"
    app.settle()
    for line in app.frame(INTRO_SECONDS if app.colour else 0.0):
        print(line)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
