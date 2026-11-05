"""The double-clickable half: one window and no terminal.

`zaku web` stays the supported route. This exists because an exe built with no
console has nowhere to print a URL: it starts the same server on loopback and
puts the page in a window of its own.

The window is the browser engine this machine already has, started in app mode
(`--app=`). That is a real window with no tabs, no address bar and no history,
using a profile of its own, so the exe behaves like an application rather than
handing the interface to whatever the default browser happens to be. It needs
no extra package: a bundled engine would add tens of megabytes and a runtime
that has to be present anyway, and the engines used here are the ones Windows
and Chrome already install.

Closing that window is how the application quits. The launcher waits on the
process it started, so the server goes away with the window instead of serving
a loopback port to nobody.

**A browser that hands off is not a closed window.** App mode started against a
profile an instance already holds returns at once, and the window showing the
page belongs to that other process -- so an immediate exit with a zero code is
read as a handoff and the launcher keeps serving behind the small window rather
than exiting and leaving an open page pointed at a dead port.

`--serve` starts the server and no window at all, which is what a script or a
check wants: the same `zaku_webapp` on the same loopback address, with the URL
still written where it can be read and no browser lifetime to wait on.

Nothing here is a second implementation of the interface: the page, the routes
and the job handling are `zaku_webapp`'s, unchanged.
"""

from __future__ import annotations

import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import webbrowser
from pathlib import Path

import zaku_webapp

TITLE = "zaku"

# Chromium renders the page the same way in app mode as in a tab, so the engine
# is only a choice of which installed browser to drive. Edge first because it
# ships with Windows, which is the machine this exe is built for.
_ENGINES = (
    (("PROGRAMFILES(X86)", "PROGRAMFILES", "LOCALAPPDATA"),
     ("Microsoft", "Edge", "Application", "msedge.exe")),
    (("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA"),
     ("Google", "Chrome", "Application", "chrome.exe")),
)


def _free_port() -> int:
    """A loopback port nobody is holding.

    `serve` binds the port it is given and reports it only by printing, which a
    windowed process has no console for. Asking the operating system for a free
    one first is the smallest way to learn the URL without changing `serve`.
    """
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def _wait_until_serving(port: int, timeout: float = 20.0) -> bool:
    """True once the port answers, so the window is not opened into nothing."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.25):
                return True
        except OSError:
            time.sleep(0.1)
    return False


def _window_engine() -> str | None:
    """The browser to run in app mode, or None if this machine has neither."""
    for name in ("msedge.exe", "chrome.exe", "chrome", "msedge"):
        found = shutil.which(name)
        if found:
            return found
    for roots, parts in _ENGINES:
        for root in roots:
            base = os.environ.get(root)
            if not base:
                continue
            candidate = Path(base).joinpath(*parts)
            if candidate.is_file():
                return str(candidate)
    return None


def _profile_dir() -> Path:
    """A profile of its own, kept between runs.

    Its own, so the app window cannot merge into a browser the operator is
    using: with a shared profile the launch would land as a tab in the running
    instance, which is the behaviour this replaces. Kept rather than thrown
    away, because the page stores which tab you were on.
    """
    base = os.environ.get("LOCALAPPDATA") or tempfile.gettempdir()
    for path in (Path(base) / "Zaku" / "window",
                 Path(tempfile.gettempdir()) / "zaku-window"):
        try:
            path.mkdir(parents=True, exist_ok=True)
            return path
        except OSError:
            continue
    return Path(tempfile.gettempdir())


def _app_window(url: str) -> subprocess.Popen | None:
    """Start the interface as an application window, or None if impossible."""
    engine = _window_engine()
    if not engine:
        return None
    command = [
        engine,
        f"--app={url}",
        f"--user-data-dir={_profile_dir()}",
        "--window-size=1440,940",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-extensions",
        # Quitting is closing the window, and the launcher exits when this
        # process does -- so the browser must not stay resident afterwards
        # holding the server open. Unknown switches are ignored, so asking for
        # both spellings costs nothing on either engine.
        "--disable-background-mode",
        "--disable-features=msEdgeStartupBoost",
    ]
    try:
        return subprocess.Popen(command)
    except OSError:
        return None


def _shell(url: str) -> int:
    """The fallback window: the address, a button that opens it, and a way out.

    Used only when there is no engine to put the page in. A windowed process
    whose only surface is a tab cannot be stopped -- the operator closes the tab
    and the exe goes on serving to a loopback port nothing is looking at.
    """
    import tkinter as tk

    window = tk.Tk()
    window.title(TITLE)
    window.geometry("380x130")
    window.resizable(False, False)
    tk.Label(window, text="zaku is serving",
             font=("Segoe UI", 11, "bold")).pack(pady=(14, 2))
    tk.Label(window, text=url, font=("Consolas", 9)).pack()
    row = tk.Frame(window)
    row.pack(pady=14)
    tk.Button(row, text="Open the interface", width=18,
              command=lambda: webbrowser.open(url)).pack(side="left", padx=5)
    tk.Button(row, text="Quit", width=8,
              command=window.destroy).pack(side="left", padx=5)
    window.mainloop()
    return 0


def _failed(url: str) -> int:
    """Say so where a windowless process can still be read."""
    try:
        from tkinter import messagebox
        import tkinter as tk
        root = tk.Tk()
        root.withdraw()
        messagebox.showerror(
            TITLE, f"The interface did not start on {url}.\n\n"
                   "Another copy may already be running.")
        root.destroy()
    except Exception:                                      # noqa: BLE001
        print(f"the interface did not start on {url}", file=sys.stderr)
    return 1


def main() -> int:
    serve_only = "--serve" in sys.argv[1:]
    port = _free_port()
    url = f"http://127.0.0.1:{port}/"

    def serve() -> None:
        zaku_webapp.serve(host="127.0.0.1", port=port)

    threading.Thread(target=serve, daemon=True).start()
    if not _wait_until_serving(port):
        return _failed(url)
    # **The URL is written where a person can read it.** A windowed process has
    # no console, so when the window does not come to the front there is
    # otherwise no way to learn the address it is serving -- and no way for a
    # check to ask. Written after the port answers, so the file never names a
    # port that is not listening yet.
    try:
        (Path(tempfile.gettempdir()) / "zaku-app.url").write_text(url + "\n",
                                                                 encoding="utf-8")
    except OSError:
        pass

    if serve_only:
        # **Headless is not quitting.** Returning here would end the process and
        # take the daemon server thread with it before anything could ask it a
        # question, so this blocks instead. Stopping it is Ctrl-C's job, or the
        # operator's.
        try:
            threading.Event().wait()
        except KeyboardInterrupt:
            return 0
        return 0

    window = _app_window(url)
    if window is None:
        webbrowser.open(url)
        return _shell(url)

    try:
        window.wait(timeout=8.0)
    except subprocess.TimeoutExpired:
        # Still open after the startup window: this is the ordinary case, and
        # the operator quits by closing it.
        window.wait()
        return 0
    if window.returncode:
        # It gave up during startup -- a missing runtime, a policy that blocks
        # app mode. The tab and the small window are better than nothing.
        webbrowser.open(url)
        return _shell(url)
    # **A zero code here is a handoff, not a close.** The browser exited inside
    # the startup wait, which is what app mode does when an instance already
    # holds this profile: the URL is handed over and the window showing the page
    # is that other process, so this one ending says nothing about whether
    # anybody is still looking. Exiting would kill the server under a page that
    # is still open -- the dead loopback port this file exists to avoid. The
    # small window keeps the page and a way to quit in the same place, and
    # closing it still ends the application.
    return _shell(url)


if __name__ == "__main__":
    raise SystemExit(main())
