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

**Standard library only.** No `rich`, no `curses` -- `curses` is not on Windows
and the rest of the tool installs nothing. Colour, the alternate screen and cursor
hiding are ANSI escapes, with VT turned on through `ctypes` on Windows; keys come
from `msvcrt` there and `termios`/`select` elsewhere. A console that refuses VT
gets the same interface in ASCII rather than an error.

**Nothing above `Terminal` touches a terminal**, on purpose. `App` is a state
machine over `(stage, cursor, rows, job)`, `frame(t)` is a pure function of it, and
`--render-once` prints one frame to a pipe -- which is how `zaku_check` asserts the
layout, the gradient, the compact mode and the key handling with no
pseudo-terminal, and why a bar that looked finished at 90% could be caught on a
machine with no console at all.

**It cannot show cover art, and that is the one thing Shino has that this does
not.** Its art is a JPEG decoded to two pixels per cell and drawn as `▀` with the
top pixel as foreground and the bottom as background. Nothing in the standard
library decodes JPEG, so the wordmark below is the substitute, and a dependency
for six rows of a header is not worth the property the rest of the tool keeps.
"""
from __future__ import annotations

import os
import re
import sys
import time
from dataclasses import dataclass
from pathlib import Path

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
# press is instant; 33 ms is the fast one because it is the bar.
STAGE_MS = {"sources": 50, "actions": 50, "options": 50, "run": 33, "done": 80}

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


def sources_rows(entries: list[dict]) -> list[Row]:
    """The library, then the three things that are not a folder on disk.

    The library arrives as a parameter rather than being read here, so a check can
    hand it a fixed list -- a suite that read the operator's real library would
    pass or fail by machine.
    """
    rows = [
        Row(key=f"folder:{row['dest']}",
            label=row.get("name") or str(row.get("appid") or "?"),
            detail=f"{row.get('appid') or '?'} · "
                   f"{parallel.human(row.get('size_on_disk') or 0)}",
            note="" if row.get("there") else "gone")
        for row in entries
    ]
    rows += [
        Row(key="app", label="app id or name",
            detail="download, patch, or ask about one title"),
        Row(key="package", label=".lua package",
            detail="a package file whose depots are downloaded"),
        Row(key="pairs", label="depot:manifest pairs",
            detail="paste pairs; no lua, no package"),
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


def default_options(kind: str) -> dict:
    """What a kind starts with, which is almost nothing.

    The one exception is `auto`: the page sets `--api-emulator` because a kind
    described as "download, patch and fix" that silently skips the patch is a
    download behind a label that promised more. The same reasoning applies here,
    and it is still a toggle the operator can turn off.
    """
    return {"api_emulator": True} if kind == "auto" else {}


def option_rows(kind: str, chosen: dict) -> list[Row]:
    """The flags of one kind: booleans first, then values, then `--out`.

    `--out` is not editable here because the server appends it for every download
    kind -- offering it twice would be two places deciding where a download lands,
    which is how one of them ends up stale.
    """
    spec = zaku_webapp.KINDS.get(kind, {})
    rows = [Row(key=name, label=f"--{name.replace('_', '-')}",
                note="on" if chosen.get(name) else "off",
                toggle=bool(chosen.get(name)))
            for name in sorted(spec.get("flags", {}))]
    rows += [Row(key=name, label=f"--{name.replace('_', '-')}",
                 detail=str(chosen.get(name) or ""), note="value")
             for name in sorted(spec.get("value_flags", {})) if name != "out"]
    if kind in zaku_webapp.DOWNLOAD_KINDS:
        rows.append(Row(key="", label="--out", detail="the server's root",
                        note="added"))
    return rows


# ----------------------------------------------------------------- the state

class App:
    """Stages, a cursor and a job. No terminal, and no clock it was not handed."""

    def __init__(self, server, *, colour: bool = True, size: tuple[int, int] = (100, 30),
                 entries: list[dict] | None = None) -> None:
        self.server = server
        self.colour = colour
        self.size = size
        self.stage = "sources"
        self.cursor = 0
        self.message = ""
        self.subject = ""
        self.target = ""
        self.kind = ""
        self.options: dict = {}
        self.job = None
        self.live: dict = {}
        self.scroll = 0
        self.editing = False
        self.edit = ""
        self.edit_field = ""
        self.stage_since = 0.0
        self.entries = entries if entries is not None else self._library()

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
                })
            rows.sort(key=lambda row: (not row["there"], row["name"], row["appid"]))
            return rows
        except (Exception, SystemExit) as exc:            # noqa: BLE001
            self.message = f"the library could not be read: {exc}"
            return []

    def refresh(self) -> None:
        if self.stage == "sources":
            self.entries = self._library()

    def rows(self) -> list[Row]:
        if self.stage == "sources":
            return sources_rows(self.entries)
        if self.stage == "actions":
            return action_rows(self.subject)
        if self.stage == "options":
            return option_rows(self.kind, self.options)
        return []

    def selected(self) -> Row | None:
        rows = self.rows()
        if not rows:
            return None
        return rows[min(self.cursor, len(rows) - 1)]

    def footer(self) -> str:
        if self.editing:
            return "typing · enter to take it · esc to abandon"
        if self.stage == "sources":
            return ("up/down move · enter choose or type · r rescan · q quit")
        if self.stage == "actions":
            return "up/down move · enter next · esc back · q quit"
        if self.stage == "options":
            return "up/down move · space toggle · e edit · enter run · esc back"
        if self.stage == "run":
            return "x stop · l log · esc back (the run keeps going) · q quit"
        return "enter back to the list · r run it again · q quit"

    # -- keys ----------------------------------------------------------

    def on_key(self, key: str) -> str | None:
        """Act on one key. Returns `"quit"` when the interface should close."""
        if key in ("ctrl-c", "q") and not self.editing:
            return "quit"
        if self.editing:
            return self._typing(key)

        rows = self.rows()
        if key in ("up", "k") and rows:
            self.cursor = max(self.cursor - 1, 0)
            self.message = ""
        elif key in ("down", "j") and rows:
            self.cursor = min(self.cursor + 1, len(rows) - 1)
            self.message = ""
        elif key == "esc":
            self._back()
        elif key == "r" and self.stage in ("sources", "done"):
            if self.stage == "done":
                return self._start()
            self.refresh()
        elif self.stage == "sources":
            return self._sources_key(key)
        elif self.stage == "actions":
            if key == "enter":
                self._choose_kind()
        elif self.stage == "options":
            return self._options_key(key)
        elif self.stage == "run":
            if key == "x":
                self._stop()
            elif key == "l":
                self.scroll = 0 if self.scroll else 1
        elif self.stage == "done":
            if key == "enter":
                self.stage, self.cursor = "sources", 0
                self.refresh()
        return None

    def _sources_key(self, key: str) -> str | None:
        row = self.selected()
        if row is None:
            return None
        if key != "enter":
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
        self.message = ""
        return None

    def _typing(self, key: str) -> str | None:
        if key == "enter":
            text = self.edit.strip()
            self.editing = False
            if not text:
                self.message = "nothing typed"
                return None
            if self.stage == "options":
                self.options[self.edit_field] = text
                self.edit_field = ""
                return None
            row = self.selected()
            subject = row.key if row is not None and ":" not in row.key else "app"
            self._chosen(subject, text)
            return None
        if key == "esc":
            self.editing, self.edit, self.edit_field = False, "", ""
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
        self.stage, self.cursor = "actions", 0
        self.message = ""

    def _choose_kind(self) -> None:
        row = self.selected()
        if row is None or not row.key:
            return
        self.kind = row.key
        self.options = default_options(row.key)
        self.stage, self.cursor = "options", 0
        self.message = ""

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
            self.edit_field = row.key
            self.edit = str(self.options.get(row.key) or "")
            return None
        return None

    def _start(self) -> str | None:
        self.message = ""
        try:
            self.job = self.server.start(self.kind, self.target, self.options)
        except (SystemExit, Exception) as exc:            # noqa: BLE001
            # A refusal from the argv builder *is* the message -- `Server.start`
            # raises `KeyError` naming the kinds it has -- so it is reported
            # rather than swallowed into a screen that just did nothing.
            self.message = str(exc) or f"{self.kind} could not be started"
            return None
        self.stage = "run"
        self.live = self.job.to_dict()
        return None

    def _stop(self) -> None:
        if self.job is None:
            return
        self.message = ("stop asked for" if self.server.jobs.cancel(self.job.id)
                        else "it has already finished")

    def _back(self) -> None:
        self.message = ""
        self.editing = False
        if self.stage == "actions":
            self.stage, self.cursor = "sources", 0
        elif self.stage == "options":
            self.stage, self.cursor = "actions", 0
        elif self.stage in ("run", "done"):
            # Back to the list while the job runs: the job belongs to the server,
            # so leaving the stage does not stop it, and the footer says so.
            self.stage, self.cursor = "sources", 0
            self.refresh()
        self.cursor = min(self.cursor, max(len(self.rows()) - 1, 0))

    # -- the job -------------------------------------------------------

    def poll(self) -> None:
        """Take one reading of the running job, and notice when it ends."""
        if self.job is None:
            return
        try:
            self.live = self.job.to_dict()
        except Exception:                                # noqa: BLE001
            return
        if self.stage == "run" and self.live.get("state") in ("done", "failed",
                                                             "cancelled"):
            self.stage, self.cursor = "done", 0

    # -- drawing -------------------------------------------------------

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
        if self.colour:
            return gradient("zaku", start=0.15 * intro) + DIM + f" · {self.stage}" + RESET
        return f"zaku · {self.stage}"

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
        if self.stage in ("sources", "actions", "options"):
            return self._list_body(width, height, compact, intro)
        return self._job_body(width, height, compact, intro)

    def _list_body(self, width: int, height: int, compact: bool,
                   intro: float) -> list[str]:
        rows = self.rows()
        room = max(height - (6 if compact else 9), 1)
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
        if self.editing:
            lines.append(self._edit_line())
        if self.message:
            lines.append(clip(self.message, width))
        return lines[: max(height - 3, 1)]

    def _list_head(self, width: int, count: int) -> str:
        if self.stage == "sources":
            where = "what to run"
        elif self.stage == "actions":
            where = f"{self.subject} · {self.target}"
        else:
            where = f"{self.kind} · {self.target}"
        tail = f"  {count} row(s)" if count else "  nothing here"
        if self.colour:
            return (BOLD + clip(where, max(width - len(tail), 1)) + RESET
                    + DIM + tail + RESET)
        return clip(where, max(width - len(tail), 1)) + tail

    def _row_line(self, row: Row, chosen: bool, width: int) -> str:
        note = f"  {row.note}" if row.note else ""
        detail = f"  {row.detail}" if row.detail and width > 60 else ""
        marker = ("▌ " if self.colour else "> ") if chosen else "  "
        line = (clip(marker + row.label,
                     max(width - len(note) - len(detail), 1))
                + detail + note)
        if chosen and self.colour:
            return BOLD + sgr(ramp_at(0.0)) + line + RESET
        return line

    def _edit_line(self) -> str:
        if self.colour:
            return gradient("  typing", start=0.5) + f" {self.edit}▏"
        return f"  typing: {self.edit}▏"

    def _job_body(self, width: int, height: int, compact: bool,
                  intro: float) -> list[str]:
        live = self.live or {}
        state = live.get("state") or "queued"
        fraction = float(live.get("fraction") or 0.0)
        done, total = int(live.get("done") or 0), int(live.get("total") or 0)
        rate = float(live.get("rate") or 0.0)
        eta = live.get("eta")
        bar_w = max(min(width - 24, 40), 8)
        lines = [
            clip(f"{self.kind} · {self.target}", width),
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
    "\x7f": "backspace", "\b": "backspace", "\x03": "ctrl-c",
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


class Terminal:
    """The only class here that knows a screen exists."""

    def __init__(self, colour: bool = True) -> None:
        self.colour = colour
        self._saved = None

    def enable(self) -> None:
        """VT on Windows; cbreak elsewhere. Idempotent by construction."""
        if os.name == "nt":
            try:
                import ctypes
                handle = ctypes.windll.kernel32.GetStdHandle(-11)
                mode = ctypes.c_uint32()
                if not ctypes.windll.kernel32.GetConsoleMode(handle,
                                                             ctypes.byref(mode)):
                    self.colour = False
                elif not ctypes.windll.kernel32.SetConsoleMode(
                        handle, mode.value | 0x0004):     # ENABLE_VT
                    self.colour = False
            except (OSError, AttributeError, ImportError):
                # An old console or a console-less process: the interface still
                # runs, in ASCII, rather than refusing to start.
                self.colour = False
            return
        import termios
        import tty
        self._saved = termios.tcgetattr(sys.stdin.fileno())
        tty.setcbreak(sys.stdin.fileno())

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
    for line in app.frame(INTRO_SECONDS if app.colour else 0.0):
        print(line)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
