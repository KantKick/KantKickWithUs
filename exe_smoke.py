"""Ask the packaged exe a question, and get an answer back.

`python exe_smoke.py [path/to/Zaku.exe]` -- exit 0 if the bundle serves the page
that was built into it, 2 if it does not.

**Why this exists is the launcher's lifetime.** A launched exe lives exactly as
long as the browser window it opened, and on a machine where app mode hands the
URL to an instance that already holds the profile that is a fraction of a
second -- so probing a launched copy is a race, not a check. `zaku_app --serve`
is the same server on the same loopback address with no window to wait on, which
turns the race into a question with an answer.

**The page is compared byte for byte**, because "the exe starts" and "the exe
serves the page that was packed into it" are different claims and only the
second one is worth an exit code. `/api/status` is asked next, and its upload
host table is compared with this directory's `upload.HOSTS`: the bundle has to
agree with the source it was built from, or the exe is exercising a copy of
something that has since moved.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
PAGE = HERE / "static" / "index.html"
URL_FILE = Path(tempfile.gettempdir()) / "zaku-app.url"
DEFAULT_EXE = HERE.parent / "zaku-exe" / "dist" / "Zaku.exe"


def _kill(proc: subprocess.Popen) -> None:
    """The whole tree: onefile runs a launcher whose child holds the server."""
    if os.name == "nt":
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                       capture_output=True)
    elif proc.poll() is None:
        proc.terminate()


def _wait_for_url(started: float, timeout: float = 120.0) -> str:
    """The URL the exe wrote, once it is fresh rather than a leftover's."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            fresh = URL_FILE.stat().st_mtime >= started - 1
        except OSError:
            fresh = False
        if fresh:
            try:
                text = URL_FILE.read_text(encoding="utf-8").strip()
            except OSError:
                text = ""
            if text:
                return text
        time.sleep(0.25)
    return ""


def _get(url: str, timeout: float = 30.0) -> tuple[int, bytes]:
    with urllib.request.urlopen(url, timeout=timeout) as answer:
        return int(answer.status), answer.read()


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    exe = Path(args[0]) if args else DEFAULT_EXE
    if not exe.is_file():
        print(f"no exe at {exe}; build it first")
        return 2

    started = time.time()
    try:
        URL_FILE.unlink()
    except OSError:
        pass
    output = tempfile.TemporaryFile()
    proc = subprocess.Popen([str(exe), "--serve"], stdout=output,
                            stderr=output)
    failures: list[str] = []
    url = ""
    try:
        url = _wait_for_url(started)
        if not url:
            failures.append("the exe never wrote a URL where it could be read")
        else:
            code, body = _get(url)
            want = PAGE.read_bytes()
            if code != 200:
                failures.append(f"{url} answered {code}, not 200")
            elif body != want:
                failures.append(
                    f"the served page is {len(body)} bytes and the built one is "
                    f"{len(want)}; it is not the file that was packed")
            code, payload = _get(url + "api/status")
            status = json.loads(payload)
            import upload

            served = status.get("upload_hosts") or []
            if code != 200:
                failures.append(f"/api/status answered {code}, not 200")
            elif [h.get("key") for h in served] != [h.key for h in upload.HOSTS]:
                failures.append(
                    f"the bundle's upload hosts are "
                    f"{[h.get('key') for h in served]} and the source's are "
                    f"{[h.key for h in upload.HOSTS]}")
    except Exception as exc:                                    # noqa: BLE001
        # A smoke is the place to say what broke, not to raise: the traceback
        # would arrive without the exe's own output, which is the half that
        # explains a bundle that cannot import something.
        failures.append(f"{type(exc).__name__}: {exc}")
    finally:
        _kill(proc)
        output.seek(0)
        tail = output.read().decode("utf-8", "replace").strip()
        output.close()
        try:
            URL_FILE.unlink()
        except OSError:
            pass

    if failures:
        print("FAIL  " + "\nFAIL  ".join(failures))
        if tail:
            print("--- the exe said ---")
            print(tail[-2000:])
        return 2
    print(f"ok    {exe.name} served the packed page ({len(want)} bytes) at {url}")
    print(f"ok    its upload table matches this directory's "
          f"({len(served)} hosts)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
