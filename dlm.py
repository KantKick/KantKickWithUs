"""The download queue, and the engines that can drain it.

Three engines, in this order, and the order is the decision:

| engine | what it is | why it is here |
|---|---|---|
| `aria2` | `aria2c`, if it is installed | a plain batch file format, a `header=` line per job, and `out=` per URL -- the one external engine that can be handed this tool's whole queue without renaming anything |
| `surge` | [Surge](https://github.com/SurgeDM/Surge), if it is installed | faster on some links, and its headless form (`surge server --exit-when-done`) is a batch job rather than a TUI |
| `builtin` | `parallel.fetch_parallel`, in this repo | always present, no dependency, resumable, and the only engine that can name a file the URL does not |

**Why not just always use one of them.** `aria2c` and `surge` are both better at
a large file over a flaky link than anything here, and they are both *external*:
one is a package that may not be installed, the other is a Go binary that may not
be installed either. A tool whose download path is missing on a fresh machine is
a tool that reports "cannot download" for a reason the operator cannot fix from
inside it. So the built-in engine is the floor, and the two others are used when
they are there.

**Falling back is a decision that gets said out loud.** `choose()` returns the
engine it picked *and* why; `--engine aria2` on a machine without `aria2c` is a
line saying so and a run on the built-in path, not a refusal and not a silent
substitution.

**A surge job must already be named like its URL.** Surge takes a directory and
a list of URLs and derives each filename from the URL; it has no per-file `out=`
the way aria2 does. So an attachment at `download/file.php?id=913` -- a board
serving a `.rar` under a name that appears only in the link text -- cannot be
handed to Surge without renaming it `file.php`. Those jobs go to the built-in
engine, the external mirrors go to Surge, and `Result.engine` says which did
what. Pretending otherwise would download the right bytes under the wrong name.

**Nothing here writes outside the destination.** `Job.dest` is built by the
caller, names are sanitised by the caller (`csrin.safe_name`), header values are
refused if they carry a newline (a header is a line, and a value with a line
break in it is a second header), and the built-in engine writes through
`parallel`, which only ever writes the one path it was given.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

import log
import parallel

ENGINES = ("aria2", "surge", "builtin")
DEFAULT_ENGINE = "auto"
DEFAULT_CONNECTIONS = 4

# How many downloads the external engines may have open at once. Higher than the
# built-in default because these engines are built for it -- `aria2c -j` is a
# documented concurrency control, not a guess.
DEFAULT_PARALLEL = 3

ARIA2_NAMES = ("aria2c", "aria2c.exe")
SURGE_NAMES = ("surge", "surge.exe")

# The same desktop UA `csrin` sends: a board that gates attachments on a session
# also tends to gate them on looking like a browser, and a request from the same
# run should not look like two different clients.
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36")
TIMEOUT = 60
ATTEMPTS = 3
CHUNK = 1 << 20


@dataclass
class Job:
    """One file to fetch, and everything its request needs.

    `name` is only used for reporting; `dest` decides where the bytes land. The
    two are separate because a board attachment's real filename comes from the
    page and not from the URL -- `download/file.php?id=9` has no useful name at
    all.
    """

    url: str
    dest: Path
    referer: str = ""
    cookie: str = ""
    name: str = ""
    skip_existing: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {"url": self.url, "dest": str(self.dest), "name": self.name,
                "referer": self.referer}

    @property
    def label(self) -> str:
        return self.name or self.dest.name


@dataclass
class Result:
    """What became of one job. `skipped` is not a failure and not a download."""

    url: str = ""
    dest: str = ""
    name: str = ""
    ok: bool = False
    engine: str = ""
    size: int = 0
    skipped: bool = False
    reason: str = ""
    seconds: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {"url": self.url, "dest": self.dest, "name": self.name,
                "ok": self.ok, "engine": self.engine, "size": self.size,
                "skipped": self.skipped, "reason": self.reason,
                "seconds": round(self.seconds, 2)}


# ------------------------------------------------------------------- engines

def locate(engine: str) -> str:
    """The path to the engine's binary, or `""`.

    A directory on `PATH` named like the binary is skipped by `shutil.which`
    itself only when it is not executable, so a stale `.exe` copy is still
    reported -- and running it is what the first job will do, which is when the
    difference between "installed" and "runnable" shows up.
    """
    names = {"aria2": ARIA2_NAMES, "surge": SURGE_NAMES}.get(engine, ())
    for name in names:
        found = shutil.which(name)
        if found:
            return found
    return ""


def available() -> dict[str, str]:
    """Every external engine that is installed, with its path.

    `builtin` is in the map and always empty: it is not a binary, and reporting
    it as a path would invite something to try to run it.
    """
    found = {engine: locate(engine) for engine in ENGINES if engine != "builtin"}
    found["builtin"] = ""
    return found


def choose(engine: str = DEFAULT_ENGINE,
           emit: Callable[[str], None] | None = None) -> str:
    """Which engine a run will use. Never raises, never returns nothing.

    `auto` prefers `aria2` then `surge`, because the external engines are faster
    on the links this tool fetches when they are available. An explicit engine
    that is not installed degrades to `builtin` **and says so** -- the alternative
    is a `--engine aria2` that fails on a machine where a perfectly good built-in
    downloader exists, which is a worse answer than the one it wanted.
    """
    say = emit or (lambda _line: None)
    wanted = (engine or DEFAULT_ENGINE).strip().lower()
    if wanted in ("", "auto"):
        for candidate in ("aria2", "surge"):
            if locate(candidate):
                return candidate
        return "builtin"
    if wanted not in ENGINES:
        say(f"unknown download engine {wanted!r}; using the built-in one "
            f"(known: {', '.join(ENGINES)})")
        return "builtin"
    if wanted == "builtin":
        return "builtin"
    if locate(wanted):
        return wanted
    say(f"{wanted} is not installed, so the built-in downloader is used "
        f"instead (`zaku tools status` reports what is missing)")
    return "builtin"


def _check_header(value: str, what: str) -> str:
    """Refuse a header value that is two headers.

    A `Cookie` or `Referer` pasted out of a browser is one line. A value with a
    newline in it is somebody's request-body smuggling attempt or a corrupted
    paste, and either way it must not become a second header line in a
    generated aria2 batch file -- that file is a list of lines, so this is the
    boundary where a value becomes structure.
    """
    text = value or ""
    if "\n" in text or "\r" in text or "\x00" in text:
        raise ValueError(f"{what} contains a line break or a NUL, which would "
                         f"become a second line in the generated request")
    return text


# --------------------------------------------------------------------- aria2

def aria2_input(jobs: list[Job]) -> str:
    """The `--input-file` body for `jobs`.

    The format is one URI per line with its options indented beneath it. Every
    option that matters is set per job rather than globally: `out=` because the
    destination name is ours, `continue=true` because a resumed run is the normal
    case for a multi-gigabyte file, and `auto-file-renaming=false` because
    aria2's own answer to an existing file is `name.1` -- which is a second copy
    nobody asked for, sitting beside the partial one it was supposed to resume.
    """
    lines: list[str] = []
    for job in jobs:
        url = _check_header(job.url, "the URL").replace(" ", "%20")
        lines.append(url)
        lines.append(f"  dir={Path(job.dest).parent}")
        lines.append(f"  out={Path(job.dest).name}")
        lines.append("  continue=true")
        lines.append("  allow-overwrite=false")
        lines.append("  auto-file-renaming=false")
        if job.referer:
            lines.append(f"  header=Referer: {_check_header(job.referer, 'the referer')}")
        if job.cookie:
            lines.append(f"  header=Cookie: {_check_header(job.cookie, 'the cookie')}")
    return "\n".join(lines) + "\n" if lines else ""


def aria2_argv(exe: str, input_path: Path, connections: int = DEFAULT_CONNECTIONS,
               parallel_jobs: int = DEFAULT_PARALLEL) -> list[str]:
    """The argument line for one batch run of `jobs`.

    `--file-allocation=none` because preallocating a 50 GiB file on a share
    before the first byte arrives looks like a hang and gives back nothing on a
    failed run. `--summary-interval=0` because this tool prints its own summary
    and aria2's would be a second, unrelated one.
    """
    connections = max(1, min(int(connections or 1), 16))
    return [
        exe,
        f"--input-file={input_path}",
        f"-x{connections}",
        f"-s{connections}",
        f"-j{max(1, int(parallel_jobs or 1))}",
        "--continue=true",
        "--file-allocation=none",
        "--auto-file-renaming=false",
        "--allow-overwrite=false",
        "--max-tries=3",
        "--retry-wait=2",
        "--console-log-level=warn",
        "--summary-interval=0",
    ]


def _aria2(jobs: list[Job], exe: str, connections: int,
           emit: Callable[[str], None]) -> dict[str, Result]:
    """Run one aria2 batch and map its outcome back onto the jobs.

    aria2's exit code is about the batch, not about a file: `0` means it believes
    it did everything, and a destination that is still missing after a `0` is
    exactly the failure this maps to a per-job error rather than a success. Its
    own output goes to the emitted lines on a failure, because its message names
    the HTTP status and this tool cannot.
    """
    results: dict[str, Result] = {}
    body = aria2_input(jobs)
    if not body:
        return results
    with tempfile.TemporaryDirectory(prefix="zaku-aria2-") as work:
        batch = Path(work) / "jobs.txt"
        batch.write_text(body, encoding="utf-8")
        argv = aria2_argv(exe, batch, connections)
        started = time.time()
        try:
            done = subprocess.run(argv, capture_output=True, text=True,
                                  errors="replace", timeout=None)
            code, output = done.returncode, (done.stdout or "") + (done.stderr or "")
        except OSError as exc:
            code, output = 1, f"{type(exc).__name__}: {exc}"
        elapsed = time.time() - started
        for job in jobs:
            dest = Path(job.dest)
            size = dest.stat().st_size if dest.is_file() else 0
            ok = bool(size)
            reason = ""
            if not ok:
                reason = (f"aria2 exited {code} and wrote nothing to {dest}"
                          if code == 0 else
                          f"aria2 exited {code}: {_tail(output)}")
            results[job.url] = Result(
                url=job.url, dest=str(dest), name=job.label, ok=ok,
                engine="aria2", size=size, reason=reason, seconds=elapsed)
        if code != 0:
            emit(f"aria2 exited {code}")
            for line in _tail(output, 6).splitlines():
                if line.strip():
                    emit(f"  {line.strip()}")
    return results


# --------------------------------------------------------------------- surge

def _url_name(url: str) -> str:
    """The filename Surge would derive from `url`."""
    return urllib.parse.unquote(
        Path(urllib.parse.urlsplit(url).path).name) or ""


def surge_eligible(job: Job) -> bool:
    """Can Surge land this job at the exact path it was asked for?

    Surge derives each filename from its URL, so a job is only handed over when
    that derivation *is* the destination name. A board attachment
    (`download/file.php?id=9`) fails this by construction, which is the point.
    """
    return _url_name(job.url) == Path(job.dest).name and bool(_url_name(job.url))


def surge_argv(exe: str, batch_path: Path, out_dir: Path,
               connections: int = DEFAULT_CONNECTIONS) -> list[str]:
    """The argument line for one headless Surge batch.

    `server` and `--exit-when-done` rather than the root command: the root
    command is the TUI, and a tool cannot download a file by opening a terminal
    dashboard and hoping. `--batch` takes a file of URLs, one per line.

    **No `--max-connections`.** Surge's concurrency is a setting
    (`Network.Max_Concurrent_Downloads`), not a server flag; the flag this used
    to pass is not in its documented surface, and an unknown persistent flag in
    a cobra command is a startup failure. The engine gets the queue and its
    output directory, and the rest is Surge's own configuration — which is what
    "use Surge" means.
    """
    return [
        exe, "server",
        "--output", str(out_dir),
        "--batch", str(batch_path),
        "--exit-when-done",
    ]


def _surge(jobs: list[Job], exe: str, connections: int,
           emit: Callable[[str], None]) -> dict[str, Result]:
    """Run Surge per destination directory and map its outcome onto the jobs.

    Grouped by directory because `--output` is one directory per run, and the
    queue this tool builds can span two (`--out` and wherever a mirror was told
    to go). Each group is one process, so one group failing does not stop the
    other.
    """
    results: dict[str, Result] = {}
    groups: dict[Path, list[Job]] = {}
    for job in jobs:
        groups.setdefault(Path(job.dest).parent, []).append(job)
    for out_dir, group in groups.items():
        out_dir.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="zaku-surge-") as work:
            batch = Path(work) / "urls.txt"
            batch.write_text("".join(f"{job.url}\n" for job in group),
                             encoding="utf-8")
            started = time.time()
            try:
                done = subprocess.run(surge_argv(exe, batch, out_dir, connections),
                                      capture_output=True, text=True,
                                      errors="replace", timeout=None)
                code, output = (done.returncode,
                                (done.stdout or "") + (done.stderr or ""))
            except OSError as exc:
                code, output = 1, f"{type(exc).__name__}: {exc}"
            elapsed = time.time() - started
        for job in group:
            dest = Path(job.dest)
            size = dest.stat().st_size if dest.is_file() else 0
            ok = bool(size)
            reason = "" if ok else (
                f"surge exited {code} and wrote nothing to {dest}" if code == 0
                else f"surge exited {code}: {_tail(output)}")
            results[job.url] = Result(url=job.url, dest=str(dest),
                                      name=job.label, ok=ok, engine="surge",
                                      size=size, reason=reason,
                                      seconds=elapsed)
        if code != 0:
            emit(f"surge exited {code}")
            for line in _tail(output, 6).splitlines():
                if line.strip():
                    emit(f"  {line.strip()}")
    return results


def _tail(output: str, lines: int = 3) -> str:
    """The last few lines of an engine's output, whitespace-collapsed."""
    kept = [line.strip() for line in (output or "").strip().splitlines()
            if line.strip()]
    return " | ".join(kept[-lines:])


# ------------------------------------------------------------------- builtin

def _single(url: str, dest: Path, *, referer: str = "", cookie: str = "",
            emit: Callable[[str], None] = lambda _line: None,
            cancel: Callable[[], bool] | None = None) -> int:
    """One connection, resuming from whatever is already at `dest`.

    The resume is a `Range` request from the file's current length, and a server
    that ignores it (answers 200 with the whole body) is handled by starting the
    file again rather than appending the whole file onto a prefix -- which would
    produce something exactly twice the size and openable by nothing.
    """
    dest.parent.mkdir(parents=True, exist_ok=True)
    have = dest.stat().st_size if dest.is_file() else 0
    last = ""
    for attempt in range(ATTEMPTS):
        try:
            headers = {"User-Agent": UA, "Accept": "*/*"}
            if referer:
                headers["Referer"] = referer
            if cookie:
                headers["Cookie"] = cookie
            if have:
                headers["Range"] = f"bytes={have}-"
            request = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
                status = getattr(response, "status", 200) or 200
                if have and status != 206:
                    have = 0
                mode = "ab" if have else "wb"
                with dest.open(mode) as handle:
                    while True:
                        if cancel is not None and cancel():
                            raise parallel.DownloadCancelled()
                        block = response.read(CHUNK)
                        if not block:
                            break
                        handle.write(block)
                        have += len(block)
            if dest.is_file() and dest.stat().st_size:
                return dest.stat().st_size
            last = "empty response"
        except parallel.DownloadCancelled:
            raise
        except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError,
                OSError) as exc:
            last = f"{type(exc).__name__}: {exc}"
        if attempt < ATTEMPTS - 1:
            time.sleep(2.0 * (attempt + 1))
    raise OSError(f"download failed after {ATTEMPTS} attempts: {last}")


def _builtin(jobs: list[Job], connections: int,
             emit: Callable[[str], None],
             cancel: Callable[[], bool] | None) -> dict[str, Result]:
    """The engine that is always there: ranges, resume, and a single fallback.

    `parallel.fetch_parallel` when the host serves ranges, `_single` when it does
    not (or when `parallel` gives up on a throttled host). The two together are
    why this is a real download manager rather than a loop around `urlopen`.
    """
    results: dict[str, Result] = {}
    for job in jobs:
        dest = Path(job.dest)
        started = time.time()
        try:
            supports, total = parallel.probe(job.url, referer=job.referer,
                                             timeout=TIMEOUT, cookie=job.cookie)
            if supports and total:
                progress = parallel.Progress(
                    total=total, stream=sys.stdout if _tty() else None)
                parallel.fetch_parallel(
                    job.url, dest, total, connections=connections,
                    timeout=TIMEOUT, referer=job.referer, cancel=cancel,
                    progress=progress, cookie=job.cookie, report=emit)
                if progress.stream is not None:
                    progress.finish()
            else:
                _single(job.url, dest, referer=job.referer, cookie=job.cookie,
                        emit=emit, cancel=cancel)
            size = dest.stat().st_size if dest.is_file() else 0
            ok = bool(size)
            results[job.url] = Result(
                url=job.url, dest=str(dest), name=job.label, ok=ok,
                engine="builtin", size=size, seconds=time.time() - started,
                reason="" if ok else "nothing was written")
        except parallel.DownloadCancelled:
            results[job.url] = Result(
                url=job.url, dest=str(dest), name=job.label, engine="builtin",
                reason="stopped", seconds=time.time() - started)
            raise
        except (parallel.Throttled, OSError, urllib.error.URLError,
                urllib.error.HTTPError, TimeoutError) as exc:
            size = dest.stat().st_size if dest.is_file() else 0
            results[job.url] = Result(
                url=job.url, dest=str(dest), name=job.label, engine="builtin",
                size=size, reason=f"{type(exc).__name__}: {exc}",
                seconds=time.time() - started)
        emit(f"  {job.label}: {_human(results[job.url].size)}"
             + ("" if results[job.url].ok
                else f"  !! {results[job.url].reason}"))
    return results


def _tty() -> bool:
    stream = sys.stdout
    isatty = getattr(stream, "isatty", None)
    return bool(isatty and isatty())


def _human(count: int) -> str:
    """A size in something a person can read."""
    value = float(max(0, count))
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if value < 1024 or unit == "TiB":
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.2f} {unit}"
        value /= 1024
    return f"{value:.2f} TiB"


# ----------------------------------------------------------------------- run

def run(jobs: list[Job], engine: str = DEFAULT_ENGINE,
        connections: int = DEFAULT_CONNECTIONS,
        emit: Callable[[str], None] | None = None,
        cancel: Callable[[], bool] | None = None,
        force: bool = False) -> list[Result]:
    """Drain the queue. One job's failure never stops the rest.

    Jobs already on disk are skipped unless `force`, and a skip is reported as a
    skip rather than as a download: "already there" and "just fetched" are
    different claims, and a queue that conflates them makes a re-run look like it
    moved bytes it did not touch. The check is the file existing with a size,
    because the *expected* size is only known for some URLs and a rule that
    demanded it would skip nothing.
    """
    say = emit or (lambda _line: None)
    queue = [job for job in jobs if job.url]
    out: list[Result] = []
    pending: list[Job] = []
    for job in queue:
        dest = Path(job.dest)
        if job.skip_existing and not force and dest.is_file() and dest.stat().st_size:
            out.append(Result(url=job.url, dest=str(dest), name=job.label,
                              ok=True, engine="", skipped=True,
                              size=dest.stat().st_size,
                              reason="already on disk"))
        else:
            pending.append(job)
    if not pending:
        return out

    picked = choose(engine, say)
    if picked == "builtin":
        results = _builtin(pending, connections, say, cancel)
    elif picked == "aria2":
        results = _aria2(pending, locate("aria2"), connections, say)
    else:
        eligible = [job for job in pending if surge_eligible(job)]
        leftover = [job for job in pending if not surge_eligible(job)]
        if leftover:
            say(f"{len(leftover)} file(s) cannot be named from their URL, so "
                f"the built-in downloader takes them: "
                + ", ".join(job.label for job in leftover[:4])
                + (" ..." if len(leftover) > 4 else ""))
        results = _surge(eligible, locate("surge"), connections, say) if eligible else {}
        # A Surge server that would not start is not a dead end. Its most likely
        # failure on a working machine is that its daemon is already running and
        # holding the port, and "the file is not downloaded because another
        # program was using 8080" is not an answer to a download request. So a
        # Surge job that produced nothing is handed to the built-in engine.
        stranded = [job for job in eligible
                    if not results.get(job.url) or not results[job.url].ok]
        if stranded:
            say(f"surge left {len(stranded)} file(s) unfetched; finishing them "
                f"on the built-in downloader")
            for job in stranded:
                results.pop(job.url, None)
            results.update(_builtin(stranded + leftover, connections, say, cancel))
        elif leftover:
            results.update(_builtin(leftover, connections, say, cancel))
    for job in pending:
        found = results.get(job.url)
        if found is None:
            found = Result(url=job.url, dest=str(job.dest), name=job.label,
                           engine=picked, reason="the engine returned nothing")
        out.append(found)
    return out


def summarise(results: list[Result]) -> str:
    """One line an operator can read, with the failures named."""
    ok = [r for r in results if r.ok and not r.skipped]
    skipped = [r for r in results if r.skipped]
    failed = [r for r in results if not r.ok]
    moved = sum(r.size for r in ok)
    parts = [f"{len(ok)} downloaded ({_human(moved)})"]
    if skipped:
        parts.append(f"{len(skipped)} already there")
    if failed:
        parts.append(f"{len(failed)} failed")
    return ", ".join(parts)
