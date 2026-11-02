"""The terminal front end with a real widget toolkit: Textual.

**Why this file exists next to `zaku_tui.py` and not in place of it.**
`zaku_tui.py` is ANSI escapes plus `msvcrt` because this repository installs
nothing, and that property is why the tool runs on a machine with no packages at
all -- the sentence `zaku_webapp.py` opens with. Textual is four packages
(`textual`, `rich`, `markdown-it-py`, `mdurl`) and it is the right tool for this
job: real scrolling, a real input line with a cursor and word editing, mouse
support, focus management, a table that can be sorted and a log pane that does
not have to be re-wrapped by hand. So the zero-dependency front end stays and
this is the one you get when you ask for it:

    python zakuro_cli.py tui --textual

**It is a front end, and the model is the checked one.** Every panel here reads
and writes `zaku_webapp.Server` -- the same object the page drives, the same
`KINDS` table, the same `jobs.JobManager` -- and the row model is *imported from
`zaku_tui`* rather than written again: `sources_rows`, `action_rows`,
`option_rows`, `default_options`, `fixes_menu`, `creds_rows`, `runs_rows`,
`targets`, `Row`. That is not tidiness. The last time a rule was written twice
in this repository -- splitting a paste of app ids -- the page split on any
whitespace and `Hollow Knight` went in as two jobs. A label, a default flag and a
"what does empty mean" sentence are the same kind of rule, so there is one copy
of them and both renderers take it.

**The stage machine is `zaku_tui.App` too**, driven rather than re-implemented:
`_chosen`, `_start`, `_run_now`, `_lookup`, `_fetch`, `_request`, `_store`,
`_verify`, `_forget`, `_add_to_library`, `_cancel`, `_stop_all`. Those are where
the messages live -- the refusal naming the kinds the server has, the catalogue's
own sentence, the `--api-emulator` default that makes `auto` mean what its label
says -- and a second copy would be a second set of messages to keep true. What
this file adds is widgets: a target box, three lists, a live log and buttons,
instead of a cursor and a keystroke interpreter.

**The runs view is still fed, not polled.** `zaku_tui.JobStream` is the reader and
the only reading of a job in the tool; the subclass below wakes the Textual event
loop when a reading is published, through `call_from_thread`. There is no timer
that re-reads the queue, and the log pane is drawn from the same streamed rows the
list is -- `_draw_log` looks the job up in `self.model.jobs`, never in the
manager, so the list and the log cannot disagree about a job.

**A network call still cannot block a keystroke.** `Server.status`, `Server.fixes`
and a Ryuu ask each wait on a service; `zaku_tui.Ask` already puts them on a
thread and `App.poll` takes the answer when it is there, so the pane says what it
is waiting for and the rest of the screen keeps moving.
"""
from __future__ import annotations

import re
import threading
from typing import Any

from rich.markup import escape
from rich.text import Text
from textual import on, work
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.screen import ModalScreen
from textual.widgets import (Button, Footer, Header, Input, Label, OptionList,
                             RichLog, Static, TabbedContent, TabPane)
from textual.widgets.option_list import Option

import cover
import parallel
import zaku_tui
import zaku_webapp

# The four panes, in the page's order: what to run, the catalogues, the queue,
# the secrets. Named here because a binding and a `TabPane` have to agree, and a
# typo in either is an empty screen rather than an error.
VIEWS = ("sources", "fixes", "runs", "creds")

# The subject rows are the page's four "start a download" panels, and they come
# from the same builder the plain front end uses minus its library half.
SUBJECTS = zaku_tui.sources_rows([])


class _Woken(zaku_tui.JobStream):
    """`JobStream` that tells the UI a reading landed.

    The plain front end draws on its own clock and finds the newest reading there;
    Textual wants to be told. So the stream keeps doing the reading and this adds
    one callback per accepted publish -- after `super().publish`, so a reading
    dropped for being older than the one already held does not repaint anything.
    """

    def __init__(self, manager, wake) -> None:
        super().__init__(manager)
        self._wake = wake

    def publish(self, revision: int, rows: list[dict]) -> None:
        held = self._revision
        super().publish(revision, rows)
        if self._revision != held:
            try:
                self._wake()
            except Exception:                              # noqa: BLE001
                pass            # the app is closing; nothing to wake


class Model(zaku_tui.App):
    """The checked state machine, with a stream that wakes the screen.

    Everything except the stream is the parent class. It is constructed with
    `colour=False` and a large nominal size because this file draws with widgets
    and never calls `frame` -- the plain renderer's colour and geometry are not
    reachable from here, and asking for them would be a second layout to keep.
    """

    def __init__(self, server, wake) -> None:
        super().__init__(server, colour=False, size=(160, 50), entries=None)
        # The parent started a reader of its own. It is closed and replaced rather
        # than left running: two threads following the same queue would both call
        # `publish`, and the one without the callback would be the one whose
        # readings the UI never heard about.
        try:
            self.stream.close()
        except Exception:                                  # noqa: BLE001
            pass
        self.stream = _Woken(getattr(server, "jobs", None), wake).start()


# ------------------------------------------------------------------- rows → text

def _prompt(row: zaku_tui.Row) -> str:
    """One `Option` prompt: the label, then what it means, then its state.

    Escaped because a label here can be a Windows path and Rich reads `[` as
    markup -- `C:\\Games\\[FitGirl]` would otherwise either vanish or raise.
    """
    bits = [escape(row.label)]
    if row.detail:
        bits.append(f"[dim]{escape(row.detail)}[/dim]")
    if row.note:
        bits.append(f"[#8fa3b0]{escape(row.note)}[/#8fa3b0]")
    return "  ".join(bits)


# ---------------------------------------------------------------- the dialogs

class TextModal(ModalScreen[str]):
    """One line of text, for a flag that takes a value.

    A dialog rather than an inline editor because a flag value is a small
    question -- `--os windows`, `--branch public` -- and an inline editor has to
    decide what `esc` means for the whole pane.
    """

    def __init__(self, title: str, value: str = "", *, secret: bool = False) -> None:
        super().__init__()
        self.title_text = title
        self.value = value
        self.secret = secret

    def compose(self) -> ComposeResult:
        with Vertical(id="dialog"):
            yield Label(escape(self.title_text), id="dialog-title")
            yield Input(value=self.value, password=self.secret, id="dialog-input")
            with Horizontal(id="dialog-buttons"):
                yield Button("take it", id="dialog-ok", variant="primary")
                yield Button("abandon", id="dialog-cancel")

    def on_mount(self) -> None:
        self.query_one("#dialog-input", Input).focus()

    @on(Input.Submitted, "#dialog-input")
    def _submitted(self) -> None:
        self.dismiss(self.query_one("#dialog-input", Input).value)

    @on(Button.Pressed, "#dialog-ok")
    def _ok(self) -> None:
        self.dismiss(self.query_one("#dialog-input", Input).value)

    @on(Button.Pressed, "#dialog-cancel")
    def _cancel(self) -> None:
        self.dismiss("")

    BINDINGS = [Binding("escape", "abandon", "abandon")]

    def action_abandon(self) -> None:
        self.dismiss("")


# ------------------------------------------------------------------- the screen

class Zaku(App[None]):
    """Four panes over one `Server`, drawn with Textual."""

    TITLE = "zaku"
    SUB_TITLE = "download, patch and fix"

    CSS = """
    #status { height: 1; padding: 0 1; background: $boost; color: $text-muted; }
    TabbedContent { height: 1fr; }
    TabPane { padding: 0 1; height: 1fr; }
    .heading { height: 1; color: $text-muted; }
    .hall { height: 1fr; }
    .hut { width: 1fr; height: 1fr; margin: 0 1 0 0; }
    OptionList { height: 1fr; border: round $primary 40%; }
    #target { height: 3; border: tall $accent; }
    .foot { height: 15; }
    #library { height: 1fr; border: round $primary 25%; }
    #art { width: 64; height: 15; padding: 0 1; }
    #log { height: 1fr; border: round $secondary 40%; }
    #fix-fields { height: 5; }
    #fix-fields Input { width: 1fr; }
    .buttons { height: 3; }
    Button { margin: 0 2 0 0; min-width: 14; }
    #dialog { width: 60; height: auto; padding: 1 2; border: thick $accent;
              background: $surface; }
    #dialog-buttons { height: 3; }
    """

    BINDINGS = [
        # The four views, on the number row, because the page has four tabs and
        # `ctrl+n` cycling is a keystroke nobody finds.
        Binding("1", "view('sources')", "get"),
        Binding("2", "view('fixes')", "fixes"),
        Binding("3", "view('runs')", "runs"),
        Binding("4", "view('creds')", "secrets"),
        Binding("r", "run_now", "run"),
        Binding("space", "toggle_flag", "toggle"),
        Binding("x", "stop_run", "stop"),
        Binding("X", "stop_all", "stop all"),
        Binding("c", "clear_runs", "clear"),
        Binding("f5", "rescan", "rescan"),
        Binding("q", "close", "quit"),
    ]

    def __init__(self, server) -> None:
        super().__init__()
        self._live = False
        self._rows: dict[str, list[zaku_tui.Row]] = {}
        self._sigs: dict[str, Any] = {}
        self._log_sig: tuple = ()
        self._art_id = ""
        self._art_timer: Any = None
        self.model = Model(server, self._woken_from_thread)

    # -- wiring ---------------------------------------------------------

    def compose(self) -> ComposeResult:
        yield Header()
        yield Static(id="status")
        with TabbedContent(initial="sources"):
            with TabPane("get", id="sources"):
                yield Static("1. what to download -- 2. what to do with it -- "
                             "3. its flags", classes="heading")
                with Horizontal(classes="hall"):
                    with Vertical(classes="hut"):
                        yield OptionList(id="subjects")
                    with Vertical(classes="hut"):
                        yield OptionList(id="actions")
                    with Vertical(classes="hut"):
                        yield OptionList(id="flags")
                yield Input(placeholder="an app id or a name; several at once, "
                                        "separated by spaces, commas or lines",
                            id="target")
                with Horizontal(classes="buttons"):
                    yield Button("run", id="run", variant="primary")
                    yield Button("add to the library", id="add")
                    yield Button("rescan", id="rescan")
                with Horizontal(classes="foot"):
                    with Vertical(classes="hut"):
                        yield Static("the library -- enter fills the box",
                                     classes="heading")
                        yield OptionList(id="library")
                    # The cover art for whatever the box or the library is
                    # pointing at, drawn by `cover.py` from a PNG and `zlib`.
                    yield Static(id="art")
            with TabPane("fixes", id="fixes"):
                yield Static("a catalogue, read-only until you fetch",
                             classes="heading")
                with Horizontal(id="fix-fields"):
                    with Vertical(classes="hut"):
                        yield Label("game")
                        yield Input(id="fix_game", placeholder="app id or name")
                    with Vertical(classes="hut"):
                        yield Label("fetch into")
                        yield Input(id="fix_out")
                    with Vertical(classes="hut"):
                        yield Label("branch, for a branch ask")
                        yield Input(id="fix_branch")
                with Horizontal(classes="hall"):
                    with Vertical(classes="hut"):
                        yield Static("catalogue", classes="heading")
                        yield OptionList(id="fix_sources")
                    with Vertical(classes="hut"):
                        yield Static("what it publishes", classes="heading")
                        yield OptionList(id="fix_results")
                with Horizontal(classes="buttons"):
                    yield Button("look up", id="lookup", variant="primary")
                    yield Button("fetch", id="fetch")
                    yield Button("ask: update", id="ask_update")
                    yield Button("ask: add the title", id="ask_title")
                    yield Button("ask: branch", id="ask_branch")
            with TabPane("runs", id="runs"):
                with Horizontal(classes="hall"):
                    with Vertical(classes="hut"):
                        yield Static("the queue, newest first", classes="heading")
                        yield OptionList(id="runs_list")
                    with Vertical(classes="hut"):
                        yield Static(id="log_heading", classes="heading")
                        yield RichLog(id="log", highlight=False, wrap=True)
                with Horizontal(classes="buttons"):
                    yield Button("stop", id="stop")
                    yield Button("stop all", id="stop_all")
                    yield Button("clear finished", id="clear")
            with TabPane("secrets", id="creds"):
                yield Static("stored here or in the environment; never shown",
                             classes="heading")
                yield OptionList(id="cred_list")
                with Horizontal(classes="buttons"):
                    yield Button("store", id="store", variant="primary")
                    yield Button("verify", id="verify")
                    yield Button("forget", id="forget")
        yield Footer()

    def on_mount(self) -> None:
        self._live = True
        model = self.model
        # Filled through `_fill`, not passed to `OptionList(...)` in `compose`:
        # every other list here is described by a row list this file can look
        # back up, and a subjects list built inside `compose` was the one that
        # could not be -- the check that reads the first row got nothing.
        self._fill("subjects", SUBJECTS)
        self.query_one("#subjects", OptionList).highlighted = 0
        self._pick_subject("app")
        self.query_one("#fix_out", Input).value = model.fix_out
        self.query_one("#fix_sources", OptionList).highlighted = 0
        self._sync()
        self._art_later()
        self.set_interval(0.25, self._tick)

    def on_unmount(self) -> None:
        self._live = False
        try:
            self.model.stream.close()
        except Exception:                                  # noqa: BLE001
            pass

    def _woken_from_thread(self) -> None:
        """A reading landed on the stream thread. Hand it to the event loop."""
        if not self._live:
            return
        try:
            self.call_from_thread(self._sync)
        except Exception:                                  # noqa: BLE001
            pass                     # between `exit` and `on_unmount`

    # -- rows -----------------------------------------------------------

    def _row_at(self, name: str, index: int | None) -> zaku_tui.Row | None:
        rows = self._rows.get(name) or []
        if index is None or not 0 <= index < len(rows):
            return None
        return rows[index]

    def _fill(self, name: str, rows: list[zaku_tui.Row]) -> None:
        """Replace one list, if it changed, keeping the cursor on the same row.

        **Unchanged rows are not redrawn**, and that is not an optimisation: a
        `clear_options` on a list somebody is holding an arrow key on is a cursor
        that jumps to the top every quarter second. The signature is what a row
        *shows*, so a note that changes from `queued` to `running` does redraw.
        """
        signature = [(row.key, row.label, row.detail, row.note, row.toggle)
                     for row in rows]
        if self._sigs.get(name) == signature:
            return
        held = self._row_at(name, self.query_one(f"#{name}", OptionList).highlighted)
        self._rows[name] = rows
        self._sigs[name] = signature
        target = self.query_one(f"#{name}", OptionList)
        target.clear_options()
        target.add_options([Option(_prompt(row), id=str(index))
                            for index, row in enumerate(rows)])
        if not rows:
            return
        keys = [row.key for row in rows]
        if held is not None and held.key and held.key in keys:
            target.highlighted = keys.index(held.key)
        else:
            target.highlighted = 0

    def _pick_subject(self, subject: str) -> None:
        model = self.model
        model.subject = subject
        self._fill("actions", zaku_tui.action_rows(subject)
                   + zaku_tui.folder_extra_rows(subject))
        self._fill("flags", [])

    def _select_action(self, row: zaku_tui.Row) -> None:
        if row.key == "add":
            self._add()
            return
        if row.key not in zaku_webapp.KINDS:
            return
        model = self.model
        if row.key != model.kind:
            # A different kind's flags are not this kind's. The plain front end
            # makes the same call, for the same reason: a `--branch` typed for
            # `auto` has no meaning to `scan`.
            model.kind, model.options = row.key, zaku_tui.default_options(row.key)
        self._fill("flags", zaku_tui.option_rows(model.kind, model.options,
                                                 model._hints()))

    def _toggle_flag(self, row: zaku_tui.Row | None) -> None:
        if row is None or not row.key:
            return
        model = self.model
        if row.toggle is None:
            self._edit_value(row)
            return
        model.options[row.key] = not row.toggle
        self._fill("flags", zaku_tui.option_rows(model.kind, model.options,
                                                 model._hints()))

    def _edit_value(self, row: zaku_tui.Row) -> None:
        model = self.model
        current = str(model.options.get(row.key) or "")
        title = f"--{row.key.replace('_', '-')}"

        def take(value: str) -> None:
            if value == "":
                # Empty clears the flag. `--out` is the one whose empty means
                # "the server's root", and the server appends that itself.
                model.options.pop(row.key, None)
            else:
                model.options[row.key] = value
            self._fill("flags", zaku_tui.option_rows(model.kind, model.options,
                                                     model._hints()))
            if row.key == "out" and value:
                self._say(model._folder_note(value))

        self.push_screen(TextModal(title, current), take)

    # -- drawing --------------------------------------------------------

    def _say(self, message: str) -> None:
        self.model.message = message
        self._status()

    def _status(self) -> None:
        model = self.model
        running = [job for job in model.jobs if job.get("state") == "running"]
        waiting = sum(1 for job in model.jobs if job.get("state") == "queued")
        cap = model.status.get("max_running") or 0
        rate = sum(float(job.get("rate") or 0.0) for job in running
                   if job.get("total"))
        bits = [escape(str(model.status.get("root") or ""))]
        bits.append(f"{len(running)}/{cap} running" if cap
                    else f"{len(running)} running")
        if rate:
            bits.append(parallel.human_rate(rate) + "/s")
        if waiting:
            bits.append(f"{waiting} waiting")
        if model.message:
            bits.append(escape(str(model.message)))
        self.query_one("#status", Static).update("  ·  ".join(bits))

    def _draw_log(self) -> None:
        """The selected run's log, from the streamed reading and not a re-read."""
        model = self.model
        row = self._row_at("runs_list",
                           self.query_one("#runs_list", OptionList).highlighted)
        live = None
        if row is not None and row.key:
            live = next((job for job in model.jobs
                         if str(job.get("id") or "") == row.key), None)
        if live is None:
            heading, lines = ("nothing selected -- pick a run, and its log is "
                              "under it", [])
        else:
            heading = (f"{live.get('title') or '?'}  {live.get('state') or ''}"
                       f"  {live.get('phase') or ''}")
            lines = list(live.get("log") or [])
            if live.get("error"):
                lines.append(str(live["error"]))
        signature = (heading, len(lines), lines[-1] if lines else "")
        if signature == self._log_sig:
            return
        self._log_sig = signature
        self.query_one("#log_heading", Static).update(escape(heading))
        pane = self.query_one("#log", RichLog)
        pane.clear()
        for line in lines:
            pane.write(Text(line))

    def _sync(self) -> None:
        """Bring every list up to date from the model. Cheap when nothing moved."""
        model = self.model
        self._fill("actions", zaku_tui.action_rows(model.subject or "app")
                   + zaku_tui.folder_extra_rows(model.subject or "app"))
        if model.kind:
            self._fill("flags", zaku_tui.option_rows(model.kind, model.options,
                                                     model._hints()))
        self._fill("library", [
            zaku_tui.Row(key=f"folder:{row['dest']}",
                         label=row.get("name") or str(row.get("appid") or "?"),
                         detail=" · ".join(b for b in (
                             str(row.get("appid") or "?"),
                             parallel.human(row.get("size_on_disk") or 0),
                             str(row.get("branch") or "")) if b),
                         note="" if row.get("there") else "gone")
            for row in model.entries])
        self._fill("runs_list", zaku_tui.runs_rows(model.jobs))
        self._fill("cred_list", zaku_tui.creds_rows(model.creds))
        self._fill("fix_sources", [
            zaku_tui.Row(key=ident, label=spec["label"],
                         detail=spec.get("about", ""),
                         note="<" if ident == model.fix_source else "")
            for ident, spec in zaku_webapp.FIX_SOURCES.items()])
        menu = zaku_tui.fixes_menu(model.fix_game, model.fix_source,
                                   model.fix_out, model.answers, model.fix_branch)
        self._fill("fix_results",
                   [row for row in menu if row.key.startswith("fix:") or not row.key])
        self._draw_log()
        self._status()

    def _tick(self) -> None:
        """Take the answers that arrived, then redraw what moved."""
        self.model.poll()
        self._sync()

    # -- the get pane ---------------------------------------------------

    def _target_text(self) -> str:
        return self.query_one("#target", Input).value.strip()

    def _add(self) -> None:
        model = self.model
        model.target = self._target_text()
        model._add_to_library()
        self._status()

    def action_run_now(self) -> None:
        model = self.model
        row = self._row_at("actions", self.query_one("#actions",
                                                     OptionList).highlighted)
        if row is None:
            self._say("pick what to do with it first")
            return
        if row.key == "add":
            self._add()
            return
        if row.key not in zaku_webapp.KINDS:
            self._say("that row is not a run")
            return
        text = self._target_text()
        if not text:
            self._say("type an app id, a name or a path first")
            return
        if row.key != model.kind:
            model.kind, model.options = row.key, zaku_tui.default_options(row.key)
        # `_chosen` is the split rule the page uses as well: several ids become
        # one job each, and a folder is never split.
        model._chosen(model.subject or "app", text)
        model._start()
        self._sync()
        if model.stage == "runs":
            self.action_view("runs")
            self._say(f"{len(model.targets)} queued")
        elif model.job is not None:
            self.action_view("runs")
            self._say("started")
            self._highlight_run(getattr(model.job, "id", ""))

    def _highlight_run(self, job_id: str) -> None:
        rows = self._rows.get("runs_list") or []
        keys = [row.key for row in rows]
        if job_id and job_id in keys:
            self.query_one("#runs_list", OptionList).highlighted = keys.index(job_id)
        self._draw_log()

    def action_rescan(self) -> None:
        self.model.refresh()
        self._sync()
        self._say(f"{len(self.model.entries)} in the library")

    # -- the queue ------------------------------------------------------

    def action_stop_run(self) -> None:
        row = self._row_at("runs_list",
                           self.query_one("#runs_list", OptionList).highlighted)
        if row is None or not row.key:
            self._say("pick a run to stop")
            return
        self.model._cancel(row.key)
        self._sync()

    def action_stop_all(self) -> None:
        self.model._stop_all()
        self._sync()

    def action_clear_runs(self) -> None:
        manager = getattr(self.model.server, "jobs", None)
        gone = manager.clear_finished() if manager is not None else 0
        self.model._read_jobs()
        self._say(f"cleared {gone} finished run(s)" if gone else "nothing to clear")
        self._sync()

    # -- the fix panel --------------------------------------------------

    def _read_fix_fields(self) -> None:
        model = self.model
        model.fix_game = self.query_one("#fix_game", Input).value.strip()
        model.fix_out = self.query_one("#fix_out", Input).value.strip()
        model.fix_branch = self.query_one("#fix_branch", Input).value.strip()

    def _lookup(self) -> None:
        self._read_fix_fields()
        self.model._lookup()
        self._status()

    def _fetch(self, index: int) -> None:
        self._read_fix_fields()
        self.model._fetch(index)
        self._status()

    def _fetch_selected(self) -> None:
        row = self._row_at("fix_results", self.query_one("#fix_results",
                                                         OptionList).highlighted)
        if row is None or not row.key.startswith("fix:"):
            self._say("pick an entry to fetch")
            return
        self._fetch(int(row.key.split(":", 1)[1]))

    def _request(self, kind: str) -> None:
        self._read_fix_fields()
        self.model._request(kind)
        self._status()

    # -- the secrets ----------------------------------------------------

    def _cred_id(self) -> str:
        row = self._row_at("cred_list",
                           self.query_one("#cred_list", OptionList).highlighted)
        if row is None or not row.key.startswith("cred:"):
            return ""
        return row.key.split(":", 1)[1]

    def _store(self) -> None:
        service = self._cred_id()
        if not service:
            self._say("pick a secret")
            return
        label = next((entry.get("label") for entry in self.model.creds
                      if entry.get("id") == service), service)

        def take(value: str) -> None:
            if not value.strip():
                self._say("nothing stored")
                return
            self.model._store(service, value)
            self._sync()

        self.push_screen(TextModal(f"{label}: paste the value", secret=True), take)

    def _verify(self) -> None:
        service = self._cred_id()
        if not service:
            self._say("pick a secret")
            return
        self.model._verify(service)
        self._status()

    def _forget(self) -> None:
        service = self._cred_id()
        if not service:
            self._say("pick a secret")
            return
        self.model._forget(service)
        self._sync()

    # -- the cover art --------------------------------------------------

    def _candidate_appid(self) -> str:
        """Which game the pane should be drawing, if any.

        The highlighted library row first, because that is a game the operator
        has; then the first number in the box, because that is a game they just
        typed. A folder path has no art and returns nothing, which is the honest
        answer rather than the last game's logo still sitting there.
        """
        row = self._row_at("library",
                           self.query_one("#library", OptionList).highlighted)
        if row is not None and row.key.startswith("folder:") and row.detail:
            first = row.detail.split(" · ")[0].strip()
            if first.isdigit():
                return first
        for token in re.split(r"[\s,;]+", self._target_text()):
            if token.isdigit():
                return token
        return ""

    def _art_later(self) -> None:
        """Ask for art once the box has stopped moving.

        Debounced because the box is typed into one character at a time and
        `4019220` passes through five other ids on the way in; a fetch per
        keystroke would be six requests for five images nobody sees.
        """
        if self._art_timer is not None:
            self._art_timer.stop()
        self._art_timer = self.set_timer(0.35, self._art_now)

    def _art_now(self) -> None:
        self._art_timer = None
        appid = self._candidate_appid()
        if not appid:
            if self._art_id:
                self._art_id = ""
                self.query_one("#art", Static).update("")
            return
        if appid == self._art_id:
            return
        self._art_id = appid
        self.query_one("#art", Static).update(
            f"[dim]cover art · {escape(appid)} …[/dim]")
        self._fetch_art(appid)

    @work(thread=True, exclusive=True, group="art")
    def _fetch_art(self, appid: str) -> None:
        """Fetch on a thread: a store front that takes eight seconds to 404 must
        not stop the pane drawing, and `exclusive` means the id last typed wins."""
        data = cover.fetch(appid)
        try:
            self.call_from_thread(self._show_art, appid, data)
        except Exception:                                  # noqa: BLE001
            pass                      # between `exit` and `on_unmount`

    def _show_art(self, appid: str, data: bytes | None) -> None:
        """Draw what came back, or say why there is nothing to draw."""
        if appid != self._art_id:
            return                    # the operator moved on while this was out
        panel = self.query_one("#art", Static)
        if not data:
            panel.update(f"[dim]{escape(appid)} has no cover art on the store"
                         "[/dim]")
            return
        try:
            picture = cover.decode(data)
        except Exception as exc:                           # noqa: BLE001
            # Any failure at all, because the alternative is a front end that
            # dies on an asset it could not read -- and the sentence is more
            # useful than a traceback over a picture nobody needs.
            panel.update(f"[dim]cover art could not be read: {escape(str(exc))}"
                         "[/dim]")
            return
        width = max((panel.size.width or 0) - 2, 24)
        height = max(panel.size.height or 0, 10)
        panel.update(Text("\n").join(cover.cells(picture, width, height)))

    # -- keys and events ------------------------------------------------

    def action_view(self, which: str) -> None:
        """Go to a pane, and take the keyboard with it.

        **`TabbedContent` follows focus, and that cost this file an afternoon.**
        Setting `active` alone and leaving the keyboard on the old pane flips
        straight back on the next message: the widget with focus lives in a tab,
        so Textual activates *that* tab again. The first version did exactly this
        -- a run started, the tab read `runs` for one frame and `get` for the
        next, and the operator never saw their download go.

        So the focus moves into the pane being opened, and only when it is not
        there already: a tab switch is a change of place, and a place you cannot
        type in is half a switch.
        """
        if which not in VIEWS:
            return
        self.query_one(TabbedContent).active = which
        pane = self.query_one(f"#{which}", TabPane)
        held = self.focused
        # The parent chain rather than a helper: `is_ancestor_of` is not on
        # `TabPane` in Textual 8, and a walk up the tree is two lines that do
        # not depend on which version is installed.
        node = held
        while node is not None:
            if node is pane:
                return
            node = getattr(node, "parent", None)
        for list_widget in pane.query(OptionList):
            list_widget.focus()
            return
        for field in pane.query(Input):
            field.focus()
            return

    def action_toggle_flag(self) -> None:
        self._toggle_flag(self._row_at("flags", self.query_one("#flags",
                                                              OptionList).highlighted))

    def action_close(self) -> None:
        self.exit()

    @on(OptionList.OptionHighlighted)
    def _highlighted(self, event: OptionList.OptionHighlighted) -> None:
        if event.option_list.id == "runs_list":
            self._draw_log()
        elif event.option_list.id == "library":
            self._art_later()

    @on(OptionList.OptionSelected)
    def _selected(self, event: OptionList.OptionSelected) -> None:
        which = event.option_list.id or ""
        row = self._row_at(which, event.option_index)
        if row is None:
            return
        if which == "subjects":
            self._pick_subject(row.key)
            self.query_one("#target", Input).focus()
        elif which == "actions":
            self._select_action(row)
        elif which == "flags":
            self._toggle_flag(row)
        elif which == "library":
            if row.note == "gone":
                self._say(f"that folder is not there any more: {row.key[7:]}")
                return
            self.query_one("#target", Input).value = row.key.split(":", 1)[1]
            self._pick_subject("folder")
            self.query_one("#subjects", OptionList).highlighted = 3
        elif which == "fix_sources":
            self.model.fix_source = row.key
            self.model.answers = None
            self._sync()
            self._say(f"asking {row.label}: look up")
        elif which == "fix_results":
            if row.key.startswith("fix:"):
                self._fetch(int(row.key.split(":", 1)[1]))
        elif which == "runs_list":
            self._draw_log()

    @on(Input.Submitted, "#target")
    def _target_entered(self) -> None:
        self.action_run_now()

    @on(Input.Changed, "#target")
    def _target_changed(self) -> None:
        self._art_later()

    @on(Button.Pressed)
    def _button(self, event: Button.Pressed) -> None:
        which = event.button.id or ""
        if which == "run":
            self.action_run_now()
        elif which == "add":
            self._add()
        elif which == "rescan":
            self.action_rescan()
        elif which == "lookup":
            self._lookup()
        elif which == "fetch":
            self._fetch_selected()
        elif which == "ask_update":
            self._request("update")
        elif which == "ask_title":
            self._request("game")
        elif which == "ask_branch":
            self._request("branch")
        elif which == "stop":
            self.action_stop_run()
        elif which == "stop_all":
            self.action_stop_all()
        elif which == "clear":
            self.action_clear_runs()
        elif which == "store":
            self._store()
        elif which == "verify":
            self._verify()
        elif which == "forget":
            self._forget()


# ----------------------------------------------------------------- entrypoint

def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(
        prog="zaku_textual",
        description="The terminal front end with real widgets. `zaku tui "
                    "--textual` starts this; it needs the `textual` package.")
    parser.add_argument("--root", default="",
                       help="where downloads go (default: the CLI's root)")
    parser.add_argument("--auth-dir", default="",
                       help="where a stored credential lives")
    parser.add_argument("--max-running", type=int, default=0,
                       help="runs in flight at once (default: the CLI's)")
    args = parser.parse_args(argv)
    # The same call the plain front end makes: this draws `▀` for every cell of a
    # logo, and a Windows console whose code page is not UTF-8 would raise on the
    # first one instead of drawing it.
    zaku_tui.utf8_stdout()
    server = zaku_webapp.Server(root=args.root or None,
                                auth_dir=args.auth_dir or "",
                                max_running=args.max_running)
    Zaku(server).run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
