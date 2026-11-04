"""The double-clickable half: one window and no terminal.

`zaku web` stays the supported route. This exists because an exe built with no
console has nowhere to print a URL: it starts the same server on loopback, opens
the page, and gives the operator a window that can stop it. `zaku_webapp._main`
was written for the same reason -- so a launcher does not have to know the CLI's
parser -- and this is the shape that ships inside the exe.

Nothing here is a second implementation of the interface: the page, the routes
and the job handling are `zaku_webapp`'s, unchanged.
"""

from __future__ import annotations

import socket
import sys
import tempfile
import threading
import time
import webbrowser
from pathlib import Path

import zaku_webapp

TITLE = "zaku"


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
    """True once the port answers, so the browser is not opened into nothing."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.25):
                return True
        except OSError:
            time.sleep(0.1)
    return False


def _shell(url: str) -> int:
    """The window: the address, a button that opens it, and a way out.

    Tkinter rather than a browser tab alone, because a windowed process whose
    only surface is a tab cannot be stopped -- the operator closes the tab and
    the exe goes on serving to a loopback port nothing is looking at.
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


def main() -> int:
    port = _free_port()
    url = f"http://127.0.0.1:{port}/"

    def serve() -> None:
        zaku_webapp.serve(host="127.0.0.1", port=port)

    threading.Thread(target=serve, daemon=True).start()
    if not _wait_until_serving(port):
        # A windowed process would fail silently otherwise, which is the one
        # failure mode nobody can read.
        try:
            from tkinter import messagebox
            import tkinter as tk
            root = tk.Tk()
            root.withdraw()
            messagebox.showerror(
                TITLE, f"The interface did not start on {url}.\n\n"
                       "Another copy may already be running.")
            root.destroy()
        except Exception:                                  # noqa: BLE001
            print(f"the interface did not start on {url}", file=sys.stderr)
        return 1
    # **The URL is written where a person can read it.** A windowed process has
    # no console, so when the browser does not come to the front there is
    # otherwise no way to learn the address it is serving -- and no way for a
    # check to ask. Written after the port answers, so the file never names a
    # port that is not listening yet.
    try:
        (Path(tempfile.gettempdir()) / "zaku-app.url").write_text(url + "\n",
                                                                 encoding="utf-8")
    except OSError:
        pass
    webbrowser.open(url)
    return _shell(url)


if __name__ == "__main__":
    raise SystemExit(main())
