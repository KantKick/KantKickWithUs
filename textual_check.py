"""The checks for the Textual front end, `zaku_textual.py`.

**This file needs `textual` and `zaku_check` must not.** That is the whole reason
it is a module of its own rather than another seam in the main suite: the plain
front end exists so this tool runs on a machine with nothing installed, and a
suite that could not start without four packages would be a check on the
installer rather than on the code. So the dependency-free checks live in
`zaku_check.py` and these run where `textual` is:

    python textual_check.py

They drive the real widgets through Textual's own pilot -- a headless terminal
that presses keys and clicks buttons -- because the interesting claims here are
about what a keystroke reaches, and a claim about a widget tested by calling its
method is a claim about the method.

`Server.start` is stood in for, and only that: the argv a run gets is
`zaku_webapp._argv`'s business and the page's checks pin it. What is being
checked here is that the box, the lists and the buttons hand the right kind,
target and flags to the front end's one entry point -- and the recording is what
makes that visible without a multi-gigabyte download.
"""
from __future__ import annotations

import asyncio
import os
import tempfile
import threading

from textual.widgets import Input, OptionList, RichLog, TabbedContent

import zaku_textual
import zaku_tui
import zaku_webapp

RESULTS: list[tuple[str, bool, str]] = []


def record(name: str, passed: bool, detail: str = "") -> None:
    RESULTS.append((name, bool(passed), detail))


async def _settle(pilot, check, tries: int = 60) -> bool:
    """Wait for something a worker thread will do, bounded."""
    for _ in range(tries):
        if check():
            return True
        await pilot.pause(0.05)
    return check()


class Fixture:
    """A server that records what it was asked to run, and a gate to hold it."""

    def __init__(self) -> None:
        self.root = tempfile.mkdtemp(prefix="zaku-textual-")
        self.gate = threading.Event()
        self.started: list[tuple[str, str, dict]] = []
        self.stored: dict[str, str] = {}
        self.server = zaku_webapp.Server(root=self.root, auth_dir=self.root,
                                         max_running=1)
        self.server.status = lambda: {
            "root": self.root, "suggested_root": self.root, "max_running": 1,
            "os_choices": ["windows", "linux"], "providers": [],
            "credentials": self.server.credentials()}
        self.server.start = self._start
        self.server.fixes = lambda game, source: {
            "ok": True, "appid": "4019220", "game": game, "label": "lua.tools",
            "count": 1,
            "fixes": [{"name": "A.fix.zip", "build": "1234", "size": "2 MB",
                       "slots": ["fix"]}]}
        self.server.store_credential = self._store
        self.server.clear_credential = self._forget

    def _start(self, kind: str, target: str, options: dict | None = None):
        self.started.append((kind, target, dict(options or {})))

        def work(job):
            job.set_phase("downloading 1 depot")
            job.append("a line the page would have carried")
            self.gate.wait(15)
            return "ok"

        return self.server.jobs.submit(0, f"{kind} {target}", work)

    def _store(self, service: str, value: str) -> dict:
        self.stored[service] = value
        return {"credentials": self.server.credentials()}

    def _forget(self, service: str) -> dict:
        self.stored.pop(service, None)
        return {"removed": True, "credentials": self.server.credentials()}


async def _checks() -> None:
    os.environ["ZAKURO_LIBRARY_DIR"] = tempfile.mkdtemp(prefix="zaku-tui-lib-")
    fixture = Fixture()
    app = zaku_textual.Zaku(fixture.server)
    async with app.run_test(size=(140, 40)) as pilot:
        await pilot.pause()
        await _settle(pilot, lambda: bool(app.model.creds))
        model = app.model

        # --- the four starters, from the page's own list
        subjects = app.query_one("#subjects", OptionList)
        record("textual: the get pane opens on the page's four ways to start",
               subjects.option_count == 4,
               f"{subjects.option_count} rows")
        record("textual: the first is a download, not the library, which is what "
               "the plain front end had to fix once",
               (app._rows.get("subjects") or [None])[0].key == "app",
               str([row.key for row in app._rows.get("subjects") or []]))

        # --- the actions are KINDS' for that subject, not a list written here
        wanted = zaku_tui.action_rows("app")
        record("textual: the actions offered are the server's kinds for this "
               "subject, and nothing hand-written",
               [row.key for row in app._rows.get("actions") or []]
               == [row.key for row in wanted],
               str([row.key for row in app._rows.get("actions") or []]))

        # --- a game started from the box, with the flags its label promises
        app.query_one("#target", Input).focus()
        await pilot.pause()
        await pilot.press(*"4019220")
        await pilot.press("enter")
        await _settle(pilot, lambda: bool(fixture.started))
        record("textual: typing an id and pressing enter starts it",
               len(fixture.started) == 1 and fixture.started[0][:2] == ("auto", "4019220"),
               str(fixture.started))
        record("textual: and `auto` carries --api-emulator, because a kind "
               "labelled download-patch-fix that skipped the patch would be a lie",
               bool(fixture.started) and fixture.started[0][2].get("api_emulator") is True,
               str(fixture.started[0][2] if fixture.started else "not started"))

        # --- the tab followed the run. This is the defect `action_view` records.
        await pilot.pause(0.1)
        record("textual: starting a run moves to the queue and stays there",
               app.query_one(TabbedContent).active == "runs",
               app.query_one(TabbedContent).active)

        # --- the log is the streamed reading, in the pane
        await _settle(pilot, lambda: bool(app.query_one("#runs_list",
                                                        OptionList).option_count))
        pane = app.query_one("#log", RichLog)
        await _settle(pilot, lambda: len(pane.lines) > 1)
        drawn = "\n".join(str(line) for line in pane.lines)
        record("textual: the run's own log line reaches the log pane",
               "a line the page would have carried" in drawn,
               drawn[:80].replace("\n", " / "))

        # --- the stop key reaches the server, and is not reported as a finish
        app.query_one("#runs_list", OptionList).focus()
        await pilot.pause()
        await pilot.press("x")
        await pilot.pause()
        record("textual: x asks the queue to stop the selected run",
               "stop asked" in model.message, repr(model.message))
        fixture.gate.set()
        await _settle(pilot, lambda: app.model.server.jobs.all()[0].state
                      != "running")
        record("textual: and it ends cancelled rather than done",
               app.model.server.jobs.all()[0].state == "cancelled",
               app.model.server.jobs.all()[0].state)

        # --- several ids in one box are several jobs, one each
        fixture.gate.clear()
        fixture.started.clear()
        app.query_one("#target", Input).value = ""
        app.query_one("#target", Input).focus()
        await pilot.pause()
        await pilot.press(*"4019220 736260")
        await pilot.press("enter")
        await _settle(pilot, lambda: len(fixture.started) == 2)
        record("textual: two ids in the box are two runs, not one",
               [run[1] for run in fixture.started] == ["4019220", "736260"],
               str(fixture.started))
        record("textual: and each carries the default flag",
               all(run[2].get("api_emulator") for run in fixture.started),
               str([run[2] for run in fixture.started]))
        record("textual: the pane says how many it queued",
               model.message == "2 queued", repr(model.message))

        # --- a boolean flag toggles, and the run carries it
        app.query_one("#flags", OptionList).focus()
        await pilot.pause()
        names = [row.key for row in app._rows.get("flags") or []]
        record("textual: the flags panel is the kind's own flags",
               "dry_run" in names and "api_emulator" in names, str(names))
        app.query_one("#flags", OptionList).highlighted = names.index("dry_run")
        await pilot.pause()
        await pilot.press("space")
        await pilot.pause()
        record("textual: space turns a boolean flag on",
               model.options.get("dry_run") is True, str(model.options))
        fixture.started.clear()
        fixture.gate.set()
        await pilot.click("#run")
        await _settle(pilot, lambda: bool(fixture.started))
        record("textual: and the run that follows carries it",
               bool(fixture.started) and fixture.started[0][2].get("dry_run") is True,
               str(fixture.started[0][2] if fixture.started else "no run"))

        # --- a value flag takes what is typed into the dialog
        app.query_one("#flags", OptionList).focus()
        await pilot.pause()
        app.query_one("#flags", OptionList).highlighted = names.index("branch")
        await pilot.pause()
        await pilot.press("enter")
        await pilot.pause()
        app.screen.query_one("#dialog-input", Input).value = "public"
        await pilot.press("enter")
        await pilot.pause()
        record("textual: a value flag is typed into a dialog and kept",
               model.options.get("branch") == "public", str(model.options))

        # --- the fix panel: a lookup through the server, listed as rows
        app.action_view("fixes")
        await pilot.pause()
        app._lookup()
        await _settle(pilot, lambda: bool(model.answers))
        rows = app._rows.get("fix_results") or []
        record("textual: a catalogue lookup fills the results list",
               [row.label for row in rows] == ["A.fix.zip"],
               str([row.label for row in rows]))
        record("textual: and the four catalogues are the server's own four",
               app.query_one("#fix_sources", OptionList).option_count
               == len(zaku_webapp.FIX_SOURCES),
               f"{app.query_one('#fix_sources', OptionList).option_count}")

        # --- a secret: stored through a masked dialog, never echoed
        app.action_view("creds")
        await pilot.pause()
        record("textual: one row per storable secret",
               app.query_one("#cred_list", OptionList).option_count
               == len(zaku_webapp.CREDENTIALS),
               f"{app.query_one('#cred_list', OptionList).option_count}")
        app.query_one("#cred_list", OptionList).highlighted = 0
        await pilot.pause()
        await pilot.click("#store")
        await pilot.pause()
        first = list(zaku_webapp.CREDENTIALS)[0]
        field = app.screen.query_one("#dialog-input", Input)
        record("textual: the secret dialog masks what is pasted",
               field.password is True, str(field.password))
        field.value = "a-value-nobody-should-see"
        await pilot.press("enter")
        await _settle(pilot, lambda: bool(fixture.stored))
        record("textual: and the value reaches the store",
               fixture.stored.get(first) == "a-value-nobody-should-see",
               str(list(fixture.stored)))

        record("textual: nothing in the screen draws that value back",
               "a-value-nobody-should-see"
               not in str([row.label + row.detail + row.note
                           for row in app._rows.get("cred_list") or []]),
               "the value is in the row list")

    app.model.stream.close()


def run() -> list[tuple[str, bool, str]]:
    asyncio.run(_checks())
    return RESULTS


if __name__ == "__main__":
    checks = run()
    failed = [name for name, ok, _ in checks if not ok]
    for name, ok, detail in checks:
        print(f"  {'ok  ' if ok else 'FAIL'} {name}"
              + (f"  [{detail}]" if detail and not ok else ""))
    print(f"{len(checks) - len(failed)} passed, {len(failed)} failed")
    raise SystemExit(1 if failed else 0)
