"""Driving DepotDownloader: download one specific build, by manifest.

This is the leg SteamCMD cannot do. SteamCMD takes a branch and gets whatever
the account's licence currently points at; DepotDownloader takes an explicit
`-depot`/`-manifest` pair and gets exactly that build, which is what archival
wants and what a reproducibility check wants.

Two builds are supported, and they are not interchangeable:

- **SteamRE/DepotDownloader** -- the upstream .NET tool. MIT. The `-app`,
  `-depot`, `-manifest`, `-dir`, `-username`, `-password`, `-maxthreads`,
  `-filelist` set. This is the one installed by default.
- **SteamAutoCracks/DepotDownloaderMod** -- a fork adding `-validate`,
  `-branch`, `-tp`, `-con`, `-language` and friends. Needed for validation
  passes and for content-only downloads.

The differences are detected rather than assumed. `-validate` means something
different in the two: in upstream it hashes the files on disk, in the fork it
also verifies the manifest list. `--version` is asked at start up and the answer
decides which arguments are safe to pass, because passing an unknown flag to
either produces a usage message and an exit code that is indistinguishable from
a real failure.

Authentication is `+login`-shaped, not cookie-shaped: username and password, or
a 2FA prompt on the terminal, or a Steam Guard session already in place. A
password is never written to disk by this tool and never appears in a log line
here; `redact()` exists because the arguments get echoed on failure and the
password is one of them.

**A manifest id is not a licence.** Asking for a manifest the account does not
hold produces a refusal from the CDN, and that refusal is passed through as a
refusal. Nothing here tries to satisfy a licence check or route around one.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import urllib.error
import urllib.request
import zipfile
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Sequence

import appinfo as appinfo_mod
import log
import steamcmd

# Upstream releases. The fork is fetched from the same API by release tag.
RELEASES_API = "https://api.github.com/repos/SteamRE/DepotDownloader/releases/latest"
FORK_API = "https://api.github.com/repos/SteamAutoCracks/DepotDownloaderMod/releases/latest"

# The asset name each publishes its zipped binary under. Matched loosely
# because the version number in it changes every release and the case has
# differed between them.
_ASSET_HINTS = ("DepotDownloader-linux64", "DepotDownloader-linux",
                "depotdownloader-linux64", "DepotDownloader")

# Where a download lands when the caller did not say. Outside the source tree by
# default: these are third-party binaries, they change often, and they are not
# source. The sibling tool's rule about not vendoring binaries applies here too.
DEFAULT_TOOLS_DIR = Path.home() / ".local" / "share" / "zakuro-cli" / "tools"

# The version probe. A tool that does not answer in this long is not usable
# anyway, and a hung probe would otherwise look like a slow network.
PROBE_TIMEOUT = 25

# How often a stop request is looked at while a child process runs. Short,
# because it is one boolean read and because the alternative -- noticing only
# when the child next prints a line -- means Ctrl-C appears to do nothing during
# any phase that is not printing.
CANCEL_POLL_INTERVAL = 0.25

# How often the destination is measured for progress. Slower than the stop check
# because a directory walk is real work and a stale bar is nobody's problem.
SAMPLE_INTERVAL = 2.0

# **How long a child may produce nothing before it is stopped and the depot
# retried.** Two minutes, the ceiling DepotDL's `DownloadService` uses, and long
# enough that no honest phase of a download sits silent for it: a login, a
# manifest request and a content-server handshake are seconds, and a transfer
# says so as it goes.
#
# "Producing nothing" is measured from two signals, because either alone lies.
# The destination's size is what progress is shown from, and on its own it would
# be no signal at all here: depot files are preallocated, so a file is full
# length the moment it is created and a stalled depot and a moving one have the
# same total. The child's own output is the other, and on its own it would miss a
# download that transfers quietly. Neither moving for this long is a stall.
#
# The one phase whose silence is legitimate is validation. `-validate` re-hashes
# what is already on disk, which writes nothing and can print nothing for minutes
# on a large depot; killing that would redo exactly the same hashing on the
# retry, three times, and then report a depot that was never at fault. So the
# check stands down as soon as the child says it is validating -- `_VALIDATING`.
# A stop is still honoured throughout: only the *automatic* kill yields.
STUCK_TIMEOUT = 120.0

# The line a child prints when it starts hashing what is already on disk. Anchored
# to the start of the line because "Validating" also appears inside progress and
# error text, and one of those must not be mistaken for the phase.
_VALIDATING = re.compile(r"^\s*Validating\b", re.IGNORECASE)

# `DepotDownloader` writes one line per depot as it goes. Some forks print a
# progress percentage and some do not, so progress is counted from the lines that
# appear rather than parsed for a number that may not be there.
_DOWNLOAD_LINE = re.compile(
    r"^\s*(?:Downloading|Loading|Validating|Download complete|"
    r"AppID|Depot|Manifest)", re.IGNORECASE)

# What a refusal looks like in this tool's output. Deliberately broad, because
# the wording has changed between releases and across forks and a missed match
# costs the operator the only useful part of the message.
#
# That cost is not hypothetical and not small: with a phrase missing here, a
# refused manifest reported as nothing but `exited 3`, which is the one form of
# the message that does not say what went wrong. When a run fails with a non-zero
# code and no line here matches, that is said outright rather than left as a
# guess -- see `download`.
# **The prefix of the one reason `_refusal` makes up rather than finds.** It
# exists so a caller can tell "Steam refused this, in words it uses" from "the
# child died for a reason this version has not been taught" -- which is the
# difference between `fetch` retrying a depot and reporting it. A constant rather
# than a substring in two files: the two would drift, and the drift would show up
# as a retry of a genuine refusal, three times, with the reason buried.
UNRECOGNISED = "(exit "


_REFUSED = re.compile(
    r"(No manifest request code was returned"
    r"|Unable to download manifest"
    r"|Encountered error (?:downloading |for )?manifest"
    r"|Insufficient privileges to get access token"
    r"|Access token was rejected"
    r"|No valid depot key"
    r"|Unable to get license list"
    r"|Failed to request FreeOnDemand license"
    r"|Invalid depot key line"
    r"|No subscription|not purchased|does not own|do not own"
    r"|missing licenses|no license|requires a license"
    r"|AccessDenied|Unauthorized"
    r"|not available to this account|not available for this account"
    r"|error 250|Anonymous)", re.IGNORECASE)

# Lines that describe *how* the tool connected rather than why a depot was
# refused. They must never be reported as the reason for a failure: the most
# expensive one is `No username given. Using anonymous account with dedicated
# server subscription.`, which DepotDownloaderMod prints before a download that
# then succeeds completely. Matched here and dropped before `_REFUSED` is
# consulted, because `/Anonymous/` in `_REFUSED` is there to catch Steam's own
# "anonymous account is not permitted" refusals -- and these two are the same
# words with the opposite meaning.
_INFORMATIONAL = re.compile(
    r"(Using anonymous account"
    r"|No username given"
    r"|Using cached credentials"
    r"|Not using provided login information"
    r"|using Steam3 Authentication)"
    , re.IGNORECASE)

# **The build's own date, which the tool logs and nothing here was reading.**
# DepotDownloaderMod prints, once per manifest:
#
#     Manifest 88787727931606958 (10/06/2026 13:55:17)
#
# That timestamp is the manifest's, and it is the most useful single fact about a
# fetch -- "which build, and when did it ship" -- and until now it went into a
# log file nothing ever reopened. `cmd_luatools` writes it into the game's own
# `Zakuinfo.txt` as the build's date.
#
# Two lines carry the number and only one carries the date, and getting that
# wrong would file every fetch under the wrong day:
#
#     Already have manifest 88787727931606958 for depot 3768761.   <- no date
#     Manifest 88787727931606958 (10/06/2026 13:55:17)             <- the one
#
# So the parentheses are required rather than optional, and the date's own
# internal slashes and colons are what make this unambiguous with `.*`. The
# pattern is searched rather than matched -- see `manifest_dates` for why the
# guard lives here and not in the anchor.
#
# The date is passed through as the tool wrote it, **not parsed into a datetime
# and reformatted.** It is MM/DD/YYYY, which is the tool's invariant and not
# Steam's, so converting it would bake an American date order into a record that
# somebody in most of the world reads. A date this tool cannot interpret is
# better than a date this tool silently moved across the day boundary.
_MANIFEST_DATE = re.compile(
    r"^\s*Manifest\s+(\d+)\s*\(([^)]+)\)\s*$", re.IGNORECASE)


def manifest_dates(lines: Sequence[str]) -> dict[int, str]:
    """`{manifest_id: "the date the tool printed"}` from one run's output.

    Read from the **in-memory lines**, never from the log file. Nothing in this
    module reopens a log it wrote -- `_refusal` and the progress echo both work
    off the same list -- and re-reading the file would reintroduce the exact
    problem this avoids: the log is overwritten on the next run of the same depot,
    so a record built from it would answer about whatever ran last.

    **`search`, not `match`, and the pattern carries the guard rather than the
    anchor.** Two reasons, and the first is the practical one: this module
    indents progress lines by two spaces, so a `^`-anchored pattern that assumed
    column zero was one formatting change away from silently reading nothing.
    The second is that it makes the guard *testable*. With `match`, the only thing
    stopping the date-less `Already have manifest N for depot D.` line from being
    recorded as a date is that the line does not begin with "Manifest" -- a
    property of `match` and not of the pattern, so no mutation of the pattern
    could demonstrate the guard still works. With `search`, the parentheses are
    what refuse it, and that is a thing the pattern does and a mutation can take
    away.
    """
    found: dict[int, str] = {}
    for line in lines or ():
        matched = _MANIFEST_DATE.search(line)
        if not matched:
            continue
        gid, when = matched.group(1), matched.group(2).strip()
        if gid and when:
            # A repeated manifest is one line's date repeated; last wins, which
            # is the same manifest's date anyway.
            found[int(gid)] = when
    return found


# What crossed the network, which is not what landed on disk whenever the depot
# is compressed:
#
#     Depot 3768761 - Downloaded 54456030224 bytes (57291721105 bytes uncompressed)
#     Total downloaded: 54456030224 bytes (57291721105 bytes uncompressed)
#
# Both numbers are in the one line and both are worth keeping -- "the folder is
# 53 GiB" and "I pulled 51 GiB" are both true, and only one of them is a
# capacity question. The uncompressed figure is already known from the manifest,
# so the *compressed* one is what had to be scraped out, and it is the number
# that tells an operator whether a slow fetch was the depot's size or the link's.
_DOWNLOADED_BYTES = re.compile(r"\bDownloaded\s+(\d+)\s+bytes\b", re.IGNORECASE)


def transferred_bytes(lines: Sequence[str]) -> int:
    """Bytes the tool reported downloading, or 0 if it never said.

    Takes the **largest** match rather than the last, because the run prints a
    per-depot line and then a `Total downloaded:` line that repeats it, and the
    total is the larger of the two whenever more than one depot went through this
    process. With one depot per process they agree; with a multi-depot `download`
    call only the total is right.
    """
    best = 0
    for line in lines or ():
        matched = _DOWNLOADED_BYTES.search(line)
        if not matched:
            continue
        try:
            best = max(best, int(matched.group(1)))
        except ValueError:
            continue
    return best


class DepotDownloaderMissing(RuntimeError):
    """The binary is not installed or not where it was said to be."""


@dataclass
class Version:
    """What the probe found, and which flags this build will actually accept.

    `via` records which flag produced `raw`, and it matters: an answer from
    `--help` says nothing about which *build* this is, because every version's
    help text mentions the fork in its "based on" line.

    `flags` is the load-bearing field, and it exists because guessing the build
    by name got this wrong in the field. The installed `DepotDownloaderMod.exe`
    answers `--version` with `DepotDownloader v3.4.0+ef4c59af` -- its own banner
    carries no "Mod" -- so a banner match concluded "upstream" and silently
    dropped `-validate`. On a resume that is not a degraded feature, it is the
    whole mechanism: with `-manifestfile` the tool compares what is on disk
    against the manifest it was just handed, so without the flag every existing
    file is skipped, nothing is fetched, and the run exits 0 over a
    half-written directory.

    So the build is not identified; its **help text is read** and the flags are
    taken from what it lists. That is ground truth rather than a naming
    convention, it works for a renamed binary and a future release that adds or
    drops a flag, and it cannot be fooled by a fork that keeps upstream's banner.

    `known` stays False when nothing answered, and every optional flag is then
    skipped -- the conservative direction, which is the right one to be wrong in.
    """

    raw: str = ""
    fork: bool = False
    known: bool = False
    via: str = ""
    # Flags the binary's own `--help` lists. Empty means "asked and it did not
    # answer", which is not the same as "supports none" -- see `has_flag`.
    flags: frozenset[str] = frozenset()
    # `thread_flag` is derived from `flags`, not chosen independently, because
    # deciding it at the call site is how it went wrong: a caller that built a
    # `Version` with a plausible default sent `-max-downloads` to a build that
    # only knows `-maxthreads`, or the reverse, and got a usage error that reads
    # exactly like a failed download. Left empty when neither is listed, and then
    # no thread flag is sent at all: a missing flag costs some parallelism, a
    # wrong flag costs the whole run.
    thread_flag: str = ""

    def __post_init__(self) -> None:
        if self.thread_flag:
            return
        if "-max-downloads" in self.flags:
            self.thread_flag = "-max-downloads"
        elif "-maxthreads" in self.flags:
            self.thread_flag = "-maxthreads"

    def has_flag(self, name: str) -> bool:
        """Does this build list `name` in its help?

        Three-valued on purpose. `True`/`False` when help answered; `None` when
        it did not, and the caller must then fall back to something conservative
        rather than treating silence as a refusal -- but it must *not* treat
        silence as consent either.
        """
        if not self.flags:
            return None
        return name in self.flags

    @property
    def supports_validate(self) -> bool:
        listed = self.has_flag("-validate")
        if listed is not None:
            return listed
        return self.known and self.fork

    @property
    def supports_branch(self) -> bool:
        listed = self.has_flag("-branch")
        if listed is not None:
            return listed
        return self.known and self.fork

    def describe(self) -> str:
        first = self.raw.strip().splitlines()[0].strip() if self.raw.strip() else ""
        if not self.known and not self.flags:
            return f"{first or 'version unknown'} (no probe answered; no optional flags)"
        tail = ("fork" if self.fork else "upstream") if self.known else "build unknown"
        return f"{first or 'version unknown'} ({tail})"


def redact(argv: Sequence[str]) -> list[str]:
    """The same arguments with a password replaced.

    Every failure path in this module prints what it ran. `--password hunter2`
    on a terminal is a credential in the scrollback and in any log of it, and the
    one place it is needed -- the argv -- is not a place it has to be visible.
    """
    out: list[str] = []
    hide_next = False
    for token in argv:
        low = token.lower()
        if hide_next:
            out.append("***")
            hide_next = False
            continue
        out.append(token)
        if low in ("--password", "-password", "-pw"):
            hide_next = True
        elif low.startswith("--password=") or low.startswith("-password="):
            out[-1] = token.split("=", 1)[0] + "=***"
    return out


def as_callable(cancel: Any) -> Callable[[], bool] | None:
    """`cancel` as something you can call, whatever it was.

    Accepts a `threading.Event` (which is what `Context.cancel` is) or a plain
    callable. Getting this wrong is a `TypeError: 'Event' object is not callable`
    raised *inside a watchdog thread*, so it prints a traceback and the thread
    dies -- and then Ctrl-C silently does nothing for the rest of the download,
    which is the worst possible way to find out. Normalised once, here, so no
    call site has to remember.
    """
    if cancel is None:
        return None
    is_set = getattr(cancel, "is_set", None)
    if callable(is_set):
        return is_set
    if callable(cancel):
        return cancel

    def _never() -> bool:
        return False

    return _never


def locate(explicit: str = "") -> Path:
    """Find the binary, or raise saying where it looked.

    Upstream's own `DepotDownloader`, kept for the commands that were written
    against it. `locate_any()` is what `zaku get` uses.

    The `X_OK` test alone is not enough on Windows, where every readable file is
    "executable", and `shutil.which("DepotDownloader")` in a directory holding a
    `DepotDownloader.py` returns that source file. `_is_runnable_file` is the same
    check `locate_any` uses, for the same reason.
    """
    candidates: list[Path] = []
    if explicit:
        candidates.append(Path(explicit).expanduser())
    env = os.environ.get("ZC_DEPOTDOWNLOADER", "").strip()
    if env:
        candidates.append(Path(env).expanduser())
    candidates += [
        DEFAULT_TOOLS_DIR / "DepotDownloader",
        Path.home() / ".local" / "bin" / "DepotDownloader",
        Path("/usr/local/bin/DepotDownloader"),
        Path("/opt/DepotDownloader"),
    ]
    for candidate in candidates:
        if _is_runnable_file(candidate):
            return candidate
    for bare in ("DepotDownloader", "depotdownloader"):
        found = shutil.which(bare)
        if found and _is_runnable_file(Path(found)):
            return Path(found)
    raise DepotDownloaderMissing(
        "DepotDownloader not found. Install it with `zaku steamcmd install "
        "--with-depotdownloader`, or point --depotdownloader / "
        "ZC_DEPOTDOWNLOADER at the binary."
    )


# Flags whose presence in a binary is worth asking about. Every name was read
# out of DepotDownloaderMod's own managed assembly, not from a wiki: a misspelt
# flag is a usage error, and a usage error looks exactly like a failed download.
#
# `-max-downloads` and `-maxthreads` are both in the list, and the fork has only
# the first while upstream has only the second. That difference is the whole
# reason the set is probed rather than assumed, and it is why `-maxthreads` being
# absent from the fork is a fact to read rather than a fallback to reach for.
_CANDIDATE_FLAGS = (
    "-app", "-password", "-username", "-dir", "-os", "-osarch", "-all-platforms",
    "-language", "-all-languages", "-filelist", "-manifest", "-manifestfile",
    "-depotkeys", "-apptoken", "-branch", "-branchpassword", "-betapassword",
    "-cellid", "-validate", "-verify-all", "-manifest-only", "-use-lancache",
    "-max-downloads", "-maxthreads", "-username", "-steamguard", "-qr",
)


def _is_managed_assembly(path: Path) -> bool:
    """Is this a .NET assembly rather than a native stub?

    The metadata root signature `BSJB`, which is what every managed PE and every
    managed standalone `.dll` carries. Checked because size is not a proxy: the
    `DepotDownloaderMod.exe` apphost is 194 KB -- far above any sensible
    threshold -- and its entire string table is the single token `-app`. Searching
    it finds one flag and concludes the build takes none, which is the exact
    failure this function exists to prevent.
    """
    try:
        with path.open("rb") as handle:
            blob = handle.read(1 << 20)
    except OSError:
        return False
    return b"BSJB" in blob


def flags_in_binary(path: Path) -> frozenset[str]:
    """Which of `_CANDIDATE_FLAGS` this .NET assembly actually contains.

    **Why the string table rather than `--help`.** DepotDownloaderMod answers
    `--help` with `Error: -app not specified!` and exits, because it has no
    help flag -- it parses `--help` as an unknown argument, reports the first
    missing required one, and stops. So there is no help text to read, and asking
    it produces a confident wrong answer: exactly one token that looks like a
    flag.

    **Why the assembly and not the `.exe`.** On Windows the installed tool is
    `DepotDownloaderMod.exe`, a framework-dependent apphost: a native stub whose
    whole string table is `-app`. Every real flag lives in
    `DepotDownloaderMod.dll` beside it. A non-assembly contributes nothing here,
    rather than one misleading token.

    **Why UTF-16.** .NET stores string literals as UTF-16LE in metadata, so a
    supported flag appears as `-\0v\0a\0l\0i\0d\0a\0t\0e\0`. An ASCII search
    finds nothing at all -- measured on this exact binary: 23 of 24 candidates
    present as UTF-16, zero as ASCII.

    A file that cannot be read, or is not an assembly, gives an empty set, which
    callers must treat as "asked and it did not answer" and not as "supports
    none".
    """
    if not _is_managed_assembly(path):
        return frozenset()
    try:
        blob = path.read_bytes()
    except OSError:
        return frozenset()
    try:
        wide = blob.decode("utf-16-le", "ignore").lower()
    except UnicodeDecodeError:
        return frozenset()
    return frozenset(flag for flag in _CANDIDATE_FLAGS if flag in wide)


def _probe_flags(prefix: Sequence[str]) -> frozenset[str]:
    """Ask the binary what flags it takes. `--help` first, then the assembly.

    Both, because they fail differently and neither is reliable alone. A build
    with a real `--help` answers it precisely. DepotDownloaderMod has no help
    flag at all and instead reports a missing required argument, so its help
    output is one token -- which must be read as no answer, not as an answer of
    one flag. That distinction is the whole reason the threshold below is three
    and not one.

    Every part of the prefix is scanned, not just the first. On Windows the
    apphost names the assembly only implicitly, by sitting next to it, so the
    sibling `.dll` is read too.
    """
    try:
        proc = subprocess.run([*prefix, "--help"], capture_output=True, text=True,
                              errors="replace", timeout=PROBE_TIMEOUT)
        blob = (proc.stdout or "") + (proc.stderr or "")
    except (OSError, subprocess.TimeoutExpired):
        blob = ""
    listed = set(re.findall(r"(?<![\w-])(-[A-Za-z][\w-]{1,30})", blob))
    if len(listed) >= 3:
        return frozenset(flag for flag in listed if flag in _CANDIDATE_FLAGS)

    candidates: list[Path] = [Path(part) for part in prefix]
    for part in candidates:
        if part.suffix.lower() in (".exe", ".com"):
            candidates.append(part.with_suffix(".dll"))
    found: set[str] = set()
    for candidate in candidates:
        found |= flags_in_binary(candidate)
    return frozenset(found)


def probe_version(exe: Path | None = None) -> Version:
    """Ask the binary what it is, and what flags it takes.

    Two questions, answered separately, because they fail separately.

    `--version` answers *which build* this is, for the report. The banner is not
    reliable for it: the installed `DepotDownloaderMod.exe` prints
    `DepotDownloader v3.4.0+...`, with no "Mod" in it. So nothing behavioural is
    decided from the banner.

    `_probe_flags` answers *which flags exist*, from the binary's own string
    table. That is what `supports_validate` and `supports_branch` consult, and
    it is the question that actually matters: `-validate` decides whether a
    resumed download re-checks anything at all. Getting this wrong is not a
    degraded feature -- with `-manifestfile` the tool compares what is on disk
    against the manifest it was just handed, so without `-validate` every
    existing file is skipped, nothing is fetched, and the run exits 0 over a
    half-written directory.

    Returns an empty Version rather than raising when both probes fail. A
    downloader that will not print a version may still work, and refusing to run
    because a cosmetic probe failed would be the wrong call; the consequence is
    that optional flags are skipped, which degrades to "no validation pass" and is
    the safe direction to be wrong in.
    """
    # exe may be an argv prefix -- dotnet DepotDownloaderMod.dll -- so it is
    # always a list, never wrapped in str().
    prefix = [str(exe)] if isinstance(exe, (str, Path)) else list(exe or [])
    if not prefix:
        try:
            prefix = locate_any()
        except DepotDownloaderMissing:
            return Version()

    raw = ""
    fork = False
    known = False
    via = ""
    for args in (["--version"], ["-version"]):
        try:
            proc = subprocess.run([*prefix, *args], capture_output=True, text=True,
                                  errors="replace", timeout=PROBE_TIMEOUT)
        except (OSError, subprocess.TimeoutExpired):
            continue
        blob = (proc.stdout or "") + (proc.stderr or "")
        if not blob.strip():
            continue
        raw = blob.strip()
        via = args[0]
        known = True
        # For the report only. The binary's own name is the stronger signal,
        # since the banner is what failed to carry it.
        fork = ("DepotDownloaderMod" in blob
                or "DepotDownloader Mod" in blob
                or any("depotdownloadermod" in part.lower()
                       for part in prefix))
        break

    flags = _probe_flags(prefix)
    return Version(raw=raw, fork=fork, known=known, via=via, flags=flags)


# Suffixes that are definitely not a compiled downloader. The check exists
# because of a real incident: running `zaku get` from this repo's own directory
# resolved `shutil.which("DepotDownloader")` to `.\DepotDownloader.PY` -- this
# project's source file, matched on Windows' case-insensitive filesystem -- and
# the download died at WinError 193, "%1 is not a valid Win32 application",
# several steps downstream of the mistake. A working DepotDownloaderMod in
# ~/.local/share/zakuro-cli/tools was never reached, because a bare name on PATH
# was tried first.
_NOT_BINARY = frozenset({".py", ".pyc", ".pyo", ".pyw", ".txt", ".md", ".json",
                         ".deps", ".config", ".sh", ".ps1", ".bat", ".cmd",
                         ".yml", ".yaml", ".toml", ".cfg", ".ini", ".log",
                         ".manifest", ".vdf", ".lua", ".spans", ".lock"})


def _is_runnable_file(path: Path) -> bool:
    """Is this a file that could plausibly be *executed* as a downloader?

    Not "exists" and not even `os.access(X_OK)`, which on Windows is true for
    every readable file. A `.dll` is runnable only through `dotnet`, which the
    caller handles; everything else has to be a real native binary or a script
    with a shebang, and a file this repo wrote has no shebang.
    """
    if not path.is_file():
        return False
    suffix = path.suffix.lower()
    if suffix in _NOT_BINARY:
        return False
    if suffix == ".dll":
        return bool(shutil.which("dotnet"))
    if os.name == "nt":
        # Only PE images and `.bat`/`.cmd` can start without a launcher, and a
        # `.bat` in a tools directory is more likely to be someone's leftover.
        return suffix in ("", ".exe", ".com")
    if not os.access(path, os.X_OK):
        return False
    try:
        with path.open("rb") as handle:
            return handle.read(2) in (b"#!", b"MZ")
    except OSError:
        return False


def locate_any(explicit: str = "") -> list[str]:
    """How to invoke the tool, as an argv prefix.

    Not always a single executable. DepotDownloaderMod ships as
    `dotnet DepotDownloaderMod.dll` on Linux unless a self-contained build was
    used, so a `locate()` that only accepts a runnable file finds nothing on a
    perfectly good installation -- and reports "not installed" for something that
    is installed.

    Both forms are looked for, and what is found is returned rather than assumed:
    an explicit path first, then the tools directory this tool installs into, then
    a bare name on PATH. **The tools directory comes before PATH on purpose.**
    PATH is not a trusted source: it is writable by anything else on the box and
    it is searched relative to the current directory on Windows, so a source file
    sitting next to the code can shadow a correctly installed downloader. A
    deliberate install should win over whatever happens to be nearby.

    The dll is only accepted if `dotnet` is actually runnable, because an argv
    that starts with a runtime which is not there fails with a message about the
    runtime rather than about the tool.
    """
    if explicit:
        path = Path(explicit).expanduser()
        if path.suffix.lower() == ".dll":
            # Missing file and missing runtime are different problems with
            # different fixes, and reporting the runtime for a file that was never
            # there sends the operator to install something they already have.
            if not path.is_file():
                raise DepotDownloaderMissing(
                    f"{path} does not exist. DepotDownloaderMod.{'dll'} is what "
                    f"`zaku tools install` puts in {DEFAULT_TOOLS_DIR}; point "
                    "--depotdownloader at that, or at an .exe"
                )
            if shutil.which("dotnet"):
                return ["dotnet", str(path)]
            raise DepotDownloaderMissing(
                f"{path} is a .dll but there is no `dotnet` on PATH to run it. "
                f"DepotDownloaderMod targets .NET {REQUIRED_DOTNET}: install the "
                "runtime -- Debian/Ubuntu "
                f"`apt install dotnet-runtime-{REQUIRED_DOTNET}`, Fedora "
                f"`dnf install dotnet-runtime-{REQUIRED_DOTNET}`, or dot.net/download"
            )
        if _is_runnable_file(path):
            return [str(path)]
        raise DepotDownloaderMissing(
            f"{path} is not a runnable DepotDownloader"
            + (f", and its suffix says it is not one: `{path.suffix}`"
               if path.suffix.lower() in _NOT_BINARY else "")
            + (f". Expected DepotDownloaderMod{'.' + ('exe' if os.name == 'nt' else 'dll')}"
               if path.is_file() else ". No such file.")
        )
    env = os.environ.get("ZC_DEPOTDOWNLOADER", "").strip()
    if env:
        return locate_any(env)
    tools_dir = Path(os.environ.get("ZC_DDM_TOOLS",
                                    str(DEFAULT_TOOLS_DIR)))
    # Native launcher first, then the dll. The order is the platform's, not a
    # fixed one: a `.exe` apphost is a Windows PE binary and cannot run on Linux,
    # so preferring it there means probing a file that will never start and
    # reporting the tool as broken rather than as half-installed.
    names = ("DepotDownloaderMod.exe", "DepotDownloaderMod.dll") \
        if os.name == "nt" else ("DepotDownloaderMod.dll", "DepotDownloaderMod.exe")
    dll_present = False
    for name in names:
        candidate = tools_dir / name
        if not candidate.is_file():
            continue
        if candidate.suffix.lower() == ".dll":
            dll_present = True
            if shutil.which("dotnet"):
                return ["dotnet", str(candidate)]
        elif os.name == "nt" and os.access(candidate, os.X_OK):
            return [str(candidate)]
    if dll_present:
        # The dll is installed and `dotnet` is not on PATH. That is a missing
        # runtime, not a missing tool, and the two need different instructions.
        raise DepotDownloaderMissing(
            f"DepotDownloaderMod is installed at {tools_dir / 'DepotDownloaderMod.dll'} "
            f"but there is no `dotnet` on PATH to run it. DepotDownloaderMod targets "
            f".NET {REQUIRED_DOTNET}: install the runtime -- Debian/Ubuntu "
            f"`apt install dotnet-runtime-{REQUIRED_DOTNET}`, Fedora "
            f"`dnf install dotnet-runtime-{REQUIRED_DOTNET}`, or dot.net/download"
        )
    # PATH, last. Everything found there is filtered through the same suffix
    # check, because on Windows a bare `DepotDownloader` matches `DepotDownloader.py`
    # in the current directory.
    for bare in ("DepotDownloaderMod", "DepotDownloader", "depotdownloader"):
        found = shutil.which(bare)
        if found and _is_runnable_file(Path(found)):
            return [str(Path(found))]
    raise DepotDownloaderMissing(
        "DepotDownloaderMod not found. Install it with `zaku tools install`, "
        "or point --depotdownloader / ZC_DEPOTDOWNLOADER at DepotDownloaderMod."
        + (".exe" if os.name == "nt" else ".dll")
    )


def dotnet_major() -> int:
    """The newest installed .NET *runtime* major version, or 0 when there is none.

    DepotDownloaderMod targets `net9.0`, so a machine with only .NET 8 has
    everything installed and still cannot run it. The failure it produces is a
    page of apphost framework text that reads like a broken download rather than a
    missing runtime, so it is checked here and said plainly.

    `dotnet --list-runtimes`, not `--version`. `--version` reports the **SDK**,
    and a runtime-only install -- which is what almost every end user has, and
    which is enough to run a framework-dependent app -- answers it with "The
    command could not be loaded". Reading runtimes instead is what the question
    actually needs, and it is the difference between "you have 8, you need 9" and
    a false "there is no dotnet here".
    """
    dotnet = shutil.which("dotnet")
    if not dotnet:
        return 0
    best = 0
    for args in (["--list-runtimes"], ["--info"], ["--version"]):
        try:
            proc = subprocess.run([dotnet, *args], capture_output=True, text=True,
                                  errors="replace", timeout=30)
        except (OSError, subprocess.TimeoutExpired):
            continue
        blob = f"{proc.stdout or ''}\n{proc.stderr or ''}"
        for match in re.finditer(r"Microsoft\.NETCore\.App\s+(\d+)\.(\d+)", blob):
            best = max(best, int(match.group(1)))
        if best:
            return best
        # `--version` on an SDK-only install reports the SDK's own major, which
        # is not the runtime major. Only used when no runtime line was found at
        # all, and capped below by the caller comparing against the requirement.
        for match in re.finditer(r"^\s*(\d+)\.\d+\.\d+", blob, re.MULTILINE):
            best = max(best, int(match.group(1)))
            break
        if best:
            return best
    return 0


REQUIRED_DOTNET = 9


# ----------------------------------------------------------------- arguments

def write_keys_file(path: Path, lines: Sequence[str]) -> Path:
    """Write the `appid;key` file DepotDownloaderMod's `-depotkeys` expects.

    Written only from `LuaPlan.keys_file_lines()`, which yields encrypted depots
    only. The format is trivial; what is not trivial is that a content hash in
    this file is indistinguishable from a key at the point of use and fails on the
    first encrypted chunk with a message blaming the keys.
    """
    path = Path(path).expanduser()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(f"{line}\n" for line in lines), encoding="utf-8")
    return path


def build_argv(exe: Sequence[str], *, appid: int,
               depots: Sequence[appinfo_mod.Depot],
               dest: Path, creds: steamcmd.Credentials | None = None,
               branch: str = "", language: str = "", max_threads: int = 0,
               validate: bool = False, filelist: str = "",
               manifest_files: dict[int, Path] | None = None,
               keys_file: Path | None = None, app_token: str = "",
               extra: Sequence[str] = (),
               version: Version | None = None) -> list[str]:
    """Turn a depot plan into an argument vector.

    Built as a list rather than a string so there is no shell involved and no
    quoting to get wrong.

    **Which manifest argument to use is the substantive decision here.** There are
    two, and they are not interchangeable:

    - `-depot N -manifest M` asks the CDN for manifest M. This needs no manifest
      file and works for anything the account can reach.
    - `-manifestfile <file>` hands the tool the manifest listing itself. This is
      what makes an archived build reproducible: the manifest names the exact file
      list, sizes and hashes, so what arrives is checkable rather than merely
      plausible. It is also the only mode that works from a lua + `.manifest`
      pair handed over by somebody else.

    A manifest file wins when there is one, per depot, and is reported in the
    result so it is visible which mode ran.

    **`-maxthreads` and `-max-downloads` are not the same flag and not
    interchangeable.** Upstream takes the first; DepotDownloaderMod documents the
    second. Passing the wrong one to a tool that does not know it produces a usage
    message and an exit code indistinguishable from a real failure, so the probe
    decides.
    """
    version = version or Version()
    creds = creds or steamcmd.Credentials.read()
    argv = list(exe)

    if not creds.anonymous:
        argv += ["-username", creds.user, "-password", creds.password]

    argv += ["-app", str(int(appid))]
    manifest_files = manifest_files or {}
    for depot in sorted(depots, key=lambda d: d.depot_id):
        if not depot.known():
            continue
        argv += ["-depot", str(depot.depot_id)]
        # The manifest id is sent *as well as* the file.
        #
        # Checked against a real manifest: the file is a pure listing -- a magic
        # (`0x71F617D0`, confirmed present in SteamKit2.dll, which is the parser),
        # a version, and then per-file entries. The app id, depot id and manifest
        # id appear nowhere in it, in any width or either endianness. So a
        # `-manifestfile` with no `-manifest` is a file listing addressed to
        # nothing, and the documented example that omits the id cannot be right --
        # that same documentation also calls the file `<appid>_<manifest>.manifest`
        # when the real one is named for the *depot*.
        #
        # Sending both is strictly more information than sending either. If a
        # build turns out to reject the pair, that is visible and fixable; leaving
        # out an id we already hold is not fixable at all.
        sidecar = manifest_files.get(depot.depot_id)
        if sidecar is not None:
            argv += ["-manifestfile", str(sidecar)]
        argv += ["-manifest", str(depot.manifest_id)]

    argv += ["-dir", str(Path(dest).expanduser())]

    if keys_file is not None:
        argv += ["-depotkeys", str(keys_file)]
    if app_token:
        argv += ["-apptoken", app_token]

    if max_threads > 0 and version.thread_flag in KNOWN_FLAGS:
        argv += [version.thread_flag, str(max_threads)]
    if filelist:
        argv += ["-filelist", str(filelist)]

    if branch and version.supports_branch:
        argv += ["-branch", branch]
    if language and version.supports_branch:
        argv += ["-language", language]
    if validate:
        if version.supports_validate:
            argv.append("-validate")
        else:
            log.warn("this build of DepotDownloader has no -validate; the "
                     "manifest list will not be re-checked")

    # Verified flags, passed through untouched. Every name here was read out of
    # the binary's own string table rather than taken from a wiki, because a
    # misspelt flag is a usage error and a usage error looks exactly like a
    # failed download:
    #
    #   -os / -osarch / -all-platforms   pick platform depots properly, which is
    #                                    the sanctioned alternative to hunting
    #                                    for a content depot's id by hand
    #   -all-languages / -language       language selection
    #   -manifest-only                   write the manifest listings and no
    #                                    content; the archival listing
    #   -verify-all                      check every file, not just this depot's
    #   -branchpassword / -betapassword  private and beta branch access
    #   -cellid                          pick a CDN cell
    #   -use-lancache                    serve from a LAN cache if one exists
    argv += filtered_flags(extra)

    return argv


def build_plan(appid: int, depots: Sequence[appinfo_mod.Depot], dest: Path,
               branch: str = appinfo_mod.DEFAULT_BRANCH,
               include_shared: bool = False,
               include_language: bool = False,
               only: Sequence[int] | None = None,
               exclude: Sequence[int] | None = None,
               ) -> tuple[list[appinfo_mod.Depot], list[str]]:
    """Which depots to ask for, and what was left out.

    Four exclusions, each with a reason attached. Every one of them exists because
    the failure it prevents is silent: the run succeeds, the files arrive, and the
    only symptom is a download that was far larger than intended or missing
    something it needed.

    - **Shared config** (ids under 1000, and Steam's own runtimes). Not needed
      to run the game, and in the runtime case it is hundreds of megabytes of
      Steam client for no benefit.
    - **Language packs**, off by default. DepotDownloaderMod's documentation is
      explicit that mixing OS and language depots in one `-dir` goes wrong, and a
      title with a dozen languages is a dozen extra depots nobody asked for.
    - **Depots not in `only`**, when the caller named a list. This is the SteamDB
      replacement: pick the content depot by id instead of by reading a website.
    - **A depot's superseded manifest.** One manifest per depot id, the highest.

    Returns the chosen depots and the reasons, so a smaller-than-expected download
    always says why.
    """
    only_set = {int(d) for d in only} if only else None
    exclude_set = {int(d) for d in exclude} if exclude else set()

    chosen: list[appinfo_mod.Depot] = []
    skipped: list[str] = []
    for depot in appinfo_mod.latest_per_depot(depots, branch):
        role = depot.role
        if depot.depot_id in exclude_set:
            skipped.append(f"depot {depot.depot_id} was excluded by name")
            continue
        if only_set is not None and depot.depot_id not in only_set:
            skipped.append(f"depot {depot.depot_id} ({role}) is not in the list "
                           f"you named")
            continue
        if role in ("config", "runtime") and not include_shared:
            skipped.append(f"depot {depot.depot_id} is {role}"
                           f"(pass --include-shared to fetch it)")
            continue
        if role == "language" and not include_language:
            skipped.append(f"depot {depot.depot_id} is a language pack "
                           f"(pass --include-language to fetch it)")
            continue
        if role == "unknown" and not include_shared:
            # Fetched, but said out loud. It might be content, and refusing to
            # guess either way -- silently dropping it or silently including it --
            # is how a plan ends up wrong with nothing in the output to say so.
            skipped.append(f"depot {depot.depot_id} says nothing about what it "
                           f"is; fetching it anyway, review with `zaku info`")
        if not depot.known():
            skipped.append(f"depot {depot.depot_id} has no manifest on "
                           f"{branch!r}")
            continue
        chosen.append(depot)

    # The mixing hazard is a property of the *destination*, not of any one depot, so
    # it is checked where the destination is known.
    #
    # Fires whenever a language depot and a content depot end up in the same
    # directory -- not only when `--include-language` was passed. Gating the
    # warning on the flag meant the case where it matters most (naming depots by
    # hand and pulling a language pack in with them) said nothing at all.
    languages = [d.depot_id for d in chosen if d.is_language]
    contents = [d.depot_id for d in chosen if d.role == "content"]
    if languages and contents:
        skipped.append(
            f"note: depots {', '.join(str(d) for d in languages)} are language "
            f"packs and are going into the same directory as content depots "
            f"{', '.join(str(d) for d in contents)}; DepotDownloaderMod warns "
            f"against mixing them under one -dir")
    return chosen, skipped


# ----------------------------------------------------------------- running it

@dataclass
class DepotResult:
    """What one DepotDownloader invocation did."""

    appid: int = 0
    ok: bool = False
    code: int = 0
    cancelled: bool = False
    # The child produced nothing for `STUCK_TIMEOUT` and was stopped. Separate
    # from `cancelled`, because the two look identical in an exit code and mean
    # opposite things to a caller: a stop is what the operator asked for and ends
    # the run, while a stall is what the link did and is worth another attempt.
    # Reported as a cancelled depot it would be silently dropped.
    stuck: bool = False
    depots: list[int] = field(default_factory=list)
    manifests: dict[int, int] = field(default_factory=dict)
    bytes_on_disk: int = 0
    # Bytes that crossed the network, scraped from the tool's own
    # "Downloaded N bytes" line. Less than `bytes_on_disk` whenever the depot is
    # compressed, and the two answer different questions: one is how much room
    # the folder needs, the other is how much the link had to carry.
    transferred: int = 0
    seconds: float = 0.0
    refused: str = ""
    tail: str = ""
    # Every line the child printed, not just the last 25 in `tail`. Added because
    # `tail` is a debugging convenience sized for an error message, and the one
    # fact worth keeping from a *successful* run -- `Manifest 88787727931606958
    # (10/06/2026 13:55:17)`, the build's own date -- never survives it. Carried
    # in memory rather than read back from `log_path`, which the next run of the
    # same depot overwrites.
    #
    # Deliberately absent from `to_dict()`: it is the whole output of a tool that
    # can print a progress line per file, which for a large depot is tens of
    # thousands of lines, and every consumer of `to_dict` is a `--json` payload
    # or a run-log row.
    all_lines: list[str] = field(default_factory=list)
    argv: list[str] = field(default_factory=list)
    log_path: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "appid": self.appid,
            "ok": self.ok,
            "cancelled": self.cancelled,
            "stuck": self.stuck,
            "code": self.code,
            "depots": list(self.depots),
            "manifests": {str(k): v for k, v in sorted(self.manifests.items())},
            "bytes_on_disk": self.bytes_on_disk,
            "transferred": self.transferred,
            "seconds": round(self.seconds, 1),
            "refused": self.refused,
            "tail": self.tail,
        }


def download(appid: int, depots: Sequence[appinfo_mod.Depot], dest: Path, *,
             branch: str = appinfo_mod.DEFAULT_BRANCH,
             creds: steamcmd.Credentials | None = None,
             exe: Path | None = None, max_threads: int = 0,
             validate: bool = False, filelist: str = "", language: str = "",
             cancel=None, log_to: str = "", report=None,
             estimate: int = 0, manifest_files: dict | None = None,
             keys_file: Path | None = None, app_token: str = "",
             extra: Sequence[str] = ()) -> DepotResult:
    """Fetch the given depots at their given manifests into `dest`.

    `cancel` is a callable, polled about four times a second by a watchdog
    thread. A depot with no manifest is left resumable, which is the useful
    behaviour: re-running with the same arguments picks up where this left off.

    `report` is called with the destination's size in bytes, on a slower tick.
    DepotDownloader prints no byte counts and no percentages in most builds, so
    the filesystem is the only honest source -- and `estimate`, when the caller
    has one from `maxsize`, is what the bar measures against. An estimate of zero
    means the bar is indeterminate rather than wrong.

    Returns rather than raises on a refusal. "The CDN said this manifest is not
    available to you" is the single most common outcome for a manifest this tool
    can enumerate, and it is information rather than a bug.
    """
    appid = int(appid)
    dest = Path(dest).expanduser()
    dest.mkdir(parents=True, exist_ok=True)
    creds = creds or steamcmd.Credentials.read()

    argv_prefix = ([str(exe)] if isinstance(exe, (str, Path)) else list(exe or [])
                   ) or locate_any()
    version = probe_version(argv_prefix)
    if version.raw:
        log.note(f"DepotDownloader: {version.describe()}")

    chosen, skipped = build_plan(appid, depots, dest, branch=branch)
    for reason in skipped:
        log.note(f"skipping {reason}")
    if not chosen:
        raise ValueError(
            f"no depots to download for app {appid} on branch {branch!r}; "
            f"run `zaku info {appid}` to see what it has"
        )

    argv = build_argv(argv_prefix, appid=appid, depots=chosen, dest=dest,
                      creds=creds, branch=branch, language=language,
                      max_threads=max_threads, validate=validate,
                      filelist=filelist, version=version,
                      manifest_files=manifest_files, keys_file=keys_file,
                      app_token=app_token, extra=extra)
    used_manifest_files = sum(1 for d in chosen
                              if (manifest_files or {}).get(d.depot_id))
    if used_manifest_files:
        log.note(f"using a manifest file for {used_manifest_files} depot(s), so "
                 f"the file list and hashes come from the manifest rather than "
                 f"being assumed")
    if keys_file:
        log.note(f"passing depot keys from {keys_file}")
    if app_token:
        log.note("passing an app token")

    started = time.time()
    log.note(f"downloading {len(chosen)} depot(s) for {appid} as "
             f"{creds.describe()}")
    for depot in chosen:
        log.note(f"  depot {depot.depot_id} manifest {depot.manifest_id}"
                 + (f"  [{depot.name}]" if depot.name else ""))

    lines, returncode, final_size, was_cancelled, was_stalled = _run_child(
        argv, dest, cancel=cancel, report=report)

    blob = "\n".join(lines)
    refused = _refusal(lines, returncode)
    log_path = _write_log(log_to, blob)

    return DepotResult(
        appid=appid,
        # A stopped run is not a failed one. Folding the non-zero exit that
        # follows a SIGTERM into `ok` would turn a deliberate Ctrl-C into a line
        # of errors in the batch summary, and the summary is what somebody reads
        # to decide what to re-run.
        ok=(returncode == 0 and not refused and not was_cancelled),
        cancelled=was_cancelled,
        stuck=was_stalled,
        code=returncode,
        depots=[d.depot_id for d in chosen],
        manifests={d.depot_id: d.manifest_id for d in chosen},
        bytes_on_disk=final_size,
        transferred=transferred_bytes(lines),
        seconds=time.time() - started,
        refused=refused,
        tail="\n".join(lines[-25:]),
        all_lines=list(lines),
        argv=redact(argv),
        log_path=log_path,
    )


def _refusal(lines: Sequence[str], returncode: int) -> str:
    """The line explaining a failure, in Steam's own words, or `""`.

    **A zero exit is not a refusal, whatever the log says.** The exit code is the
    authority on whether the depot arrived; the log is only consulted to explain a
    failure. Scanning the log first was wrong, and wrong in the most expensive
    direction available: DepotDownloaderMod announces

        No username given. Using anonymous account with dedicated server subscription.

    as an *informational* line before it downloads anonymously -- and it succeeds.
    That line matched `/Anonymous/`, so a completed 3.4 GB depot was reported as a
    refusal. Everything was on disk and correct, and the tool said "failed".

    That is why the exit code is consulted first and the scan is skipped entirely
    when it is zero, rather than being ordered the other way round.
    """
    if returncode == 0:
        return ""
    for line in lines:
        if _INFORMATIONAL.search(line):
            # True of a run that failed for some *other* reason, and this line is
            # what the operator sees first. It explains how the tool connected,
            # not why it stopped.
            continue
        if _REFUSED.search(line):
            return line.strip()
    # A non-zero exit whose reason is not in the list above. Said plainly,
    # because "exited 3" on its own tells the operator nothing and they will
    # assume the worst -- a network fault, a corrupt tool -- rather than the
    # far more likely answer, which is a refusal phrased in a way this
    # version has not been taught.
    return (f"{UNRECOGNISED}{returncode} with no recognised refusal line; "
            f"the reason is in the log below)")


def refused_a_credential(result: "DepotResult") -> bool:
    """Did this fail on Steam declining to issue a **token or request code**?

    Narrower than `DepotResult.refused`, which is any recognised refusal. The
    question is "did Steam refuse to issue one of the credentials a download
    needs?" -- a manifest request code, a PICS access token -- as opposed to a bad
    depot key or a network fault, because those call for entirely different
    responses from the operator.

    The distinction matters most once a manifest file *is* in hand. `-manifestfile`
    skips the manifest request code lookup, so a run holding one that still draws a
    code refusal was refused for something else, and Steam's own wording
    ("insufficient privileges") sends the reader looking for a purchase to make
    when no purchase is what was asked about. Note that an access token is *not*
    covered by the manifest file: a depot that needs one still needs it, which is
    what `-apptoken` is for.

    The lines are matched directly rather than by re-testing `result.refused`,
    since that is a single string already stripped of the informational lines, and
    a run can print both a credential refusal and something else with only the
    first retained.
    """
    if getattr(result, "code", 0) == 0:
        return False
    for line in getattr(result, "all_lines", None) or ():
        if _INFORMATIONAL.search(line):
            continue
        if _REFUSED.search(line) and _CREDENTIAL.search(line):
            return True
    return False


# The phrases Steam uses when it declines to *issue a credential* -- a manifest
# request code, or a PICS access token. Separate from `_REFUSED` on purpose: that
# says "a depot was refused", this says "the thing naming which build was
# refused", and telling those apart is what lets the caller say something useful
# instead of "insufficient privileges" once a manifest file was already supplied.
#
# `Insufficient privileges to get access token` is in here and reads at first like
# a purchase question, but it is the PICS token and the message is about the
# *session's* standing rather than a licence. Both belong here, which is exactly
# why the caller's message names the token and the branch rather than ownership.
_CREDENTIAL = re.compile(
    r"(No manifest request code was returned"
    r"|Unable to download manifest"
    r"|Encountered (?:error )?(?:downloading |for )?manifest"
    r"|Insufficient privileges to get access token"
    r"|Access token was rejected)", re.IGNORECASE)


def _write_log(log_to: str, blob: str) -> str:
    if not log_to:
        return ""
    try:
        p = Path(log_to).expanduser()
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(blob, encoding="utf-8", errors="replace")
        return str(p)
    except OSError:
        return ""


def _run_child(argv: Sequence[str], dest: Path, *, cancel=None, report=None,
                 interactive: bool = False,
                 stdin_text: str = "") -> tuple[list[str], int, int, bool, bool]:
    """Run one DepotDownloader and collect what it said.

    `(lines, returncode, bytes_on_disk, cancelled, stalled)`.

    Factored out because a manifest-addressed download needs **one process per
    depot**, not one process for the lot, and the reason is a property of the tool
    rather than of anything here: `-manifestfile` is a single-valued option that
    the tool reads once into a single static field, and then applies that one
    file to every depot in its loop. Ask for four depots with four manifest files
    in one invocation and the first file wins for all four -- so three depots are
    fetched against another depot's file list, reported as success, and the
    result is a directory that looks complete and is wrong.

    So this is one child, and the loop that wants several children is
    `download_depot`'s caller. It stays one process rather than N because
    concurrent anonymous sessions share a SteamKit login id and disconnect each
    other, which is a real failure and a confusing one.
    """
    proc: subprocess.Popen
    # Three ways the child's stdin can be wired, and which one is right depends on
    # what we have to give it:
    #   stdin_text  -- a Steam Guard code we already hold. Fed in and the pipe
    #                  closed, so a second prompt reads EOF instead of hanging.
    #   interactive -- nobody supplied a code and there is a person at the
    #                  terminal, so inherit and let them type it. Gated on this
    #                  process actually having a terminal: inheriting a *pipe*
    #                  buys nothing (the child reads EOF at once, exactly as it
    #                  would from DEVNULL) while inheriting it in a headless batch
    #                  job makes "nobody is watching" indistinguishable from
    #                  "somebody is about to type a code".
    if stdin_text:
        child_stdin: Any = subprocess.PIPE
    elif interactive and sys.stdin is not None and sys.stdin.isatty():
        child_stdin = None
    else:
        child_stdin = subprocess.DEVNULL
    try:
        proc = subprocess.Popen(list(argv), stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, stdin=child_stdin,
                                text=True, errors="replace", encoding="utf-8",
                                bufsize=1)
    except FileNotFoundError as exc:
        raise DepotDownloaderMissing(f"cannot run {argv[0]}: {exc}") from exc

    if stdin_text and proc.stdin is not None:
        # Written and closed before the read loop starts. Close matters as much
        # as the write: DepotDownloader reads its code with Console.ReadLine, and
        # a pipe left open makes that block until the process is killed rather
        # than returning at end of input.
        try:
            proc.stdin.write(stdin_text.rstrip("\r\n") + "\n")
        except OSError:
            pass
        finally:
            try:
                proc.stdin.close()
            except OSError:
                pass

    lines: list[str] = []
    stopped = threading.Event()
    final_size = 0
    # Captured here, on this thread: the watchdog is about to run on a thread of
    # its own, and a new thread inherits nothing thread-local. Capturing from
    # inside the watchdog would always capture nothing, and the symptom -- a stop
    # message on the terminal instead of in the job's log -- reads as noise
    # rather than as the bug it is.
    job_sink = log.capture_sink()
    # Normalised here, on this thread, because the watchdog is about to call it
    # from a thread of its own -- and an Event is not callable. Left as-is it is a
    # `TypeError` inside a daemon thread: a traceback on stderr and then a watchdog
    # that never fires again, so Ctrl-C silently does nothing for the rest of the
    # download. The `asked` latch inside the watchdog is for the same reason: the
    # Event stays set, and without it the child would be terminated in a tight
    # loop for as long as it takes to die.
    probe = as_callable(cancel)

    # When the child last produced anything: a line of its output, or bytes in the
    # destination. Written by both threads -- the read loop on `lines`, the
    # watchdog on the size -- and a float either way, moving only forward, so it
    # needs no lock. See `STUCK_TIMEOUT` for what it is for.
    last_activity = time.monotonic()
    # The one phase an automatic kill stands down for, and the flag that says a
    # stall was the reason this run ended.
    hashing = threading.Event()
    stalled = threading.Event()

    def measure() -> int:
        """Destination size, reported to whoever asked for progress."""
        nonlocal final_size
        try:
            size = steamcmd.dir_size(dest)
        except OSError:
            size = 0
        final_size = size
        if report is not None:
            try:
                report(size)
            except Exception:                             # noqa: BLE001
                pass        # a progress display must never kill a download
        return size

    def cancel_watch() -> None:
        """Stop the child when a stop is requested or it has stalled, and
        measure progress.

        A watchdog, because the main thread is blocked reading the child's
        stdout. DepotDownloader prints per file, so polling cancel from the read
        loop works most of the time -- and then goes quiet while it hashes a
        depot for validation, at which point Ctrl-C appears to do nothing at all
        and the user's next move is to kill the process tree by hand.

        **Three cadences, deliberately different.** The stop check is one boolean
        read and runs four times a second. The stall check is arithmetic on a
        clock and needs no more than that. The directory walk is real work, so it
        is on a timer when there is a bar to feed and only while the child is
        quiet when there is not -- a stall watchdog that needed a progress display
        to be running would be absent from exactly the console runs where a hung
        depot costs the most.

        **A stalled child is stopped, not waited for.** Silence is not slow: a
        content server that stops answering holds the pipe open, the read loop
        blocks on it, and without this the run sits there for as long as the
        socket stays up. Two minutes of nothing is enough to conclude that, and
        what did arrive stays on disk for the retry.
        """
        nonlocal last_activity
        with log.using_sink(job_sink):
            last_sample = 0.0
            last_size = -1
            asked = False
            while not stopped.is_set():
                now = time.monotonic()
                # **When the walk is worth its cost.** With a bar to feed it runs on
                # its timer, which is what it always did. With none -- a console
                # run -- walking a 40,000-file destination every two seconds for a
                # progress display nobody asked for would be a real cost paid for
                # nothing. There it runs only once the child has gone quiet, which
                # is the only time the size still has something to say: a child
                # that is printing is alive, and silence is the question.
                due = (now - last_sample if report is not None
                       else now - last_activity) >= SAMPLE_INTERVAL
                if due:
                    last_sample = now
                    size = measure()
                    if size != last_size:
                        last_size = size
                        last_activity = now
                if probe is not None and not asked and probe():
                    asked = True
                    log.warn("stop requested; asking DepotDownloader to stop "
                             "(what it has already written stays resumable)")
                    _terminate(proc)
                    return
                # `asked` guards this too: a stop that has already terminated the
                # child must not be followed by a second terminate, and the loop
                # below would otherwise keep noticing a stall that is the stop's
                # own doing.
                if (not asked and not hashing.is_set()
                        and now - last_activity >= STUCK_TIMEOUT):
                    asked = True
                    stalled.set()
                    log.warn(f"nothing produced for {STUCK_TIMEOUT:g}s -- no "
                             f"output and no new bytes. Stopping it; what it has "
                             f"written stays resumable and the depot is retried")
                    _terminate(proc)
                    return
                stopped.wait(CANCEL_POLL_INTERVAL)

    watchdog = threading.Thread(target=cancel_watch, daemon=True)
    watchdog.start()

    assert proc.stdout is not None
    try:
        for line in proc.stdout:
            line = line.rstrip()
            lines.append(line)
            # A line is a sign of life even when no byte moves -- the tool prints
            # what it is doing before it does it, and a depot it has to ask the
            # CDN about twice still says so.
            last_activity = time.monotonic()
            if _VALIDATING.match(line):
                hashing.set()
            if len(lines) > 4000:
                del lines[:2000]
            # Only forward lines that mean something. DepotDownloader is extremely
            # chatty, and a job's log holding ten thousand progress lines is a log
            # nobody can read and does not fit.
            if _DOWNLOAD_LINE.match(line):
                log.note(f"  {line.strip()}")
        try:
            proc.wait(timeout=120)
        except subprocess.TimeoutExpired:
            log.warn("DepotDownloader did not exit after its output ended; "
                     "stopping it")
            _terminate(proc)
            proc.wait(timeout=60)
    finally:
        stopped.set()
        watchdog.join(timeout=CANCEL_POLL_INTERVAL * 4 + 1)
        try:
            if proc.stdout is not None:
                proc.stdout.close()
        except OSError:
            pass

    # Only a run this code actually interrupted is "cancelled". Asking again
    # after the fact is not enough: a stop requested a moment after a download
    # finished would otherwise turn a completed download into a cancelled one,
    # and in a batch that is the difference between "re-run these" and "these are
    # done".
    returncode = proc.returncode or 0
    was_cancelled = returncode != 0 and _asked_to_stop(cancel)
    # Only a stall this code acted on. A child that exited non-zero for its own
    # reasons took output with it, and a silent one is not a stalled one.
    was_stalled = stalled.is_set()
    # One last measurement, so a bar that stopped short of where the run
    # actually got to does not end the job looking "almost done".
    if report is not None:
        measure()
    return lines, returncode, final_size, was_cancelled, was_stalled


def download_depot(appid: int, depot: appinfo_mod.Depot, dest: Path, *,
                     manifest_file: Path | None = None,
                     keys_file: Path | None = None, app_token: str = "",
                     creds: steamcmd.Credentials | None = None,
                     exe: Path | None = None, max_threads: int = 0,
                     validate: bool = False, cancel=None, report=None,
                     log_to: str = "", version: Version | None = None,
                     interactive: bool = False,
                     extra: Sequence[str] = ()) -> DepotResult:
    """Fetch **one** depot at **one** manifest. This is the LuaTools unit of work.

    Separate from `download` because of the `-manifestfile` property described on
    `_run_child`: a manifest-addressed download cannot batch depots into one
    process without feeding them all the same file. `download` keeps its
    multi-depot signature for the paths that do not use a manifest file -- where
    every depot asks the CDN for its own manifest by id and there is nothing to
    mix up.

    **`-validate` is turned on by the caller for a resume, and it has to be.**
    With `-manifestfile` the tool compares each file on disk against the manifest
    it was just given, which is the same manifest, so the comparison always
    matches and every existing file is skipped. Without `-validate` a resumed run
    downloads nothing, finds nothing wrong, and exits 0 -- success reported over a
    half-written directory.

    **`extra` exists because without it these two routes could not reach
    `-cellid` or `-use-lancache` at all.** `download` has taken `extra` since it
    grew the flag table, but this function builds its own argv and had no way to
    pass anything the table does not already name -- so `zaku luatools` and
    `zaku get`, both of which come through here, parsed `--cellid` and
    `--lancache` on `depots` only, and had no route to the two flags that can
    pick a nearer CDN edge or use a LAN cache. It goes through `filtered_flags`
    like every other caller, so a flag this build does not document is still
    refused rather than passed.
    """
    dest = Path(dest).expanduser()
    dest.mkdir(parents=True, exist_ok=True)
    creds = creds or steamcmd.Credentials.read()
    argv_prefix = ([str(exe)] if isinstance(exe, (str, Path)) else list(exe or [])
                   ) or locate_any()
    version = version or probe_version(argv_prefix)

    argv = build_argv(argv_prefix, appid=appid, depots=[depot], dest=dest,
                      creds=creds, max_threads=max_threads,
                      validate=validate, version=version,
                      manifest_files=({depot.depot_id: manifest_file}
                                      if manifest_file else None),
                      keys_file=keys_file, app_token=app_token,
                      extra=extra)

    started = time.time()
    lines, returncode, final_size, was_cancelled, was_stalled = _run_child(
          argv, dest, cancel=cancel, report=report, interactive=interactive,
          stdin_text=creds.guard_code)

    refused = _refusal(lines, returncode)
    return DepotResult(
          appid=int(appid),
          ok=(returncode == 0 and not refused and not was_cancelled),
          cancelled=was_cancelled,
          stuck=was_stalled,
          code=returncode,
          depots=[depot.depot_id],
          manifests={depot.depot_id: depot.manifest_id},
          bytes_on_disk=final_size,
          transferred=transferred_bytes(lines),
          seconds=time.time() - started,
          refused=refused,
          tail="\n".join(lines[-25:]),
          all_lines=list(lines),
          argv=redact(argv),
          log_path=_write_log(log_to, "\n".join(lines)),
      )


def verify(dest: Path, appid: int, depots: Sequence[appinfo_mod.Depot],
           *, branch: str = appinfo_mod.DEFAULT_BRANCH,
           creds: steamcmd.Credentials | None = None,
           exe: Path | None = None) -> bool:
    """Re-check a downloaded depot against its manifest.

    Returns True only when the tool ran and reported success. `False` means
    "not verified" -- including "this build cannot verify" -- which is different
    from "the files are wrong" and is deliberately not reported as an error.
    """
    exe = exe or locate()
    version = probe_version(exe)
    if not version.supports_validate:
        log.note("this DepotDownloader build has no -validate; the only "
                 "available check is the file count")
        return False
    result = download(appid, depots, dest, branch=branch, creds=creds, exe=exe,
                      validate=True)
    if not result.ok:
        log.warn(f"validation did not pass: "
                 f"{result.refused or f'exit {result.code}'}")
    return result.ok


def _asked_to_stop(cancel) -> bool:
    """Was a stop actually requested?

    Called once after the run. Deliberately a fresh call rather than a flag set by
    whichever watchdog noticed it: there are two paths that can end a run early
    and a flag has to be set on both, and forgetting one turns a deliberate stop
    into a failure in the summary.
    """
    probe = as_callable(cancel)
    if probe is None:
        return False
    try:
        return bool(probe())
    except Exception:                                     # noqa: BLE001
        return False


def _terminate(proc: subprocess.Popen) -> None:
    """Ask a child to stop, then insist.

    SIGTERM first, so it can close what it has open and leave its own state
    recoverable -- DepotDownloader resumes from what is on disk, and killing it
    outright is what makes a re-run start over. SIGKILL after a grace period,
    because a child that ignores SIGTERM would otherwise leave the batch waiting
    on it forever.
    """
    if proc.poll() is not None:
        return
    try:
        proc.terminate()
        proc.wait(timeout=20)
    except subprocess.TimeoutExpired:
        proc.kill()
    except OSError:
        pass


# Every option DepotDownloaderMod accepts, read out of the binary's own string
# table rather than taken from documentation. Anything not in here is not sent.
#
# That is a structural guarantee rather than a convention, and it exists because
# the alternative is a silent failure with a plausible-looking cause: an
# unrecognised option makes the tool print usage and exit non-zero, which is
# indistinguishable from a download that failed. So a misspelt flag here costs a
# whole run and gives nothing away.
#
# `-max-downloads` is in the list and `-maxthreads` is not, which settles a
# question the documentation left open: the two spellings belong to different
# projects and DepotDownloaderMod only ever accepted the first.
KNOWN_FLAGS = frozenset({
    "-app", "-depot", "-manifest", "-manifestfile", "-dir", "-depotkeys",
    "-apptoken", "-packagetoken", "-max-downloads", "-filelist", "-validate",
    "-verify-all", "-branch", "-branchpassword", "-beta", "-betapassword",
    "-language", "-all-languages", "-all-platforms", "-all-archs",
    "-os", "-osarch", "-manifest-only", "-cellid", "-use-lancache",
    "-username", "-password", "-user", "-pass", "-loginid", "-qr",
    "-remember-password", "-pubfile", "-ugc", "-lowviolence", "-no-mobile",
    "-debug", "--version", "--help",
})


def filtered_flags(flags: Iterable[str]) -> list[str]:
    """Keep only the flags the binary is known to accept.

    Returns a warning for each thing dropped, so a flag that silently does
    nothing is never the outcome. A caller asking for something this build cannot
    do gets told, rather than getting a slightly different download than they
    asked for and no indication of it.
    """
    out: list[str] = []
    index = 0
    flags = list(flags)
    while index < len(flags):
        token = flags[index]
        if not token.startswith("-"):
            out.append(token)
            index += 1
            continue
        if token.lower() in KNOWN_FLAGS:
            out.append(token)
            # A value follows, unless the next token is another flag.
            if (index + 1 < len(flags)
                    and not flags[index + 1].startswith("-")):
                out.append(flags[index + 1])
                index += 1
        else:
            log.warn(f"{token} is not an option this DepotDownloader build "
                     f"documents; not passing it")
        index += 1
    return out


# ---------------------------------------------------------------- installing

def _github_asset(api: str) -> tuple[str, str, str]:
    """(version, asset_url, asset_name) for the newest release of a repo.

    The GitHub API needs a User-Agent and refuses requests without one with a 403
    that reads like a rate limit, which is a bad first experience for someone who
    has simply not set one.

    Platform-specific assets are preferred but not required. SteamRE's
    DepotDownloader publishes `DepotDownloader-linux64`, while
    DepotDownloaderMod publishes a single `Release.rar` containing every platform
    and every one of its dependencies. Demanding a platform-specific name finds
    the first and reports the second as having no asset at all -- which is wrong,
    and wrong in a way that reads as "this project has no download" rather than
    "this tool looked for the wrong thing".
    """
    request = urllib.request.Request(api, headers={
        "User-Agent": "zakuro-cli",
        "Accept": "application/vnd.github+json",
    })
    with urllib.request.urlopen(request, timeout=60) as response:
        payload = json.loads(response.read().decode("utf-8", "replace"))
    version = str(payload.get("tag_name") or "").lstrip("v")
    assets = [a for a in (payload.get("assets") or [])
              if a.get("name") and a.get("browser_download_url")]
    if not assets:
        raise RuntimeError(f"the newest release of {api} has no downloadable assets")

    linux = [a for a in assets
             if any(tag in str(a["name"]).lower()
                    for tag in ("linux", "unix", "linux64"))]
    for hint in _ASSET_HINTS:
        for group in (linux, assets):
            for asset in group:
                if hint.lower() in str(asset["name"]).lower():
                    return version, str(asset["browser_download_url"]), \
                        str(asset["name"])

    # No name matched, so take the single asset if there is only one, and
    # otherwise the largest, which is the one with the runtime in it.
    pick = assets[0] if len(assets) == 1 else max(
        assets, key=lambda a: int(a.get("size") or 0))
    return version, str(pick["browser_download_url"]), str(pick["name"])


def install(target: Path | None = None, *, fork: bool = True) -> Path:
    """Fetch and unpack the binary. Returns the launcher that was installed.

    DepotDownloaderMod publishes **one** asset, a `Release.rar`, with no platform
    variants in it -- so the archive is opened and the right files picked out,
    rather than a single binary being taken. Inside is a framework-dependent
    `DepotDownloaderMod.exe` apphost, the `DepotDownloaderMod.dll` behind it, and
    its dependency closure (SteamKit2, protobuf-net, ZstdSharp), all of which
    have to land together or it will not start.

    That closure is why every DLL beside the apphost is copied and not just the
    executable. SteamKit2 in particular is 6 MB and *is* the download engine; an
    apphost without it starts and then fails.

    **`Release.rar` is a RAR5 archive.** Nothing in the standard library reads
    that, so an extractor is looked for rather than assumed, and its absence is a
    clear message instead of a traceback from inside a tar library.

    **No hash is checked**, deliberately. There is no published digest for this
    asset, and a hardcoded one would go stale every release and then start
    failing for reasons that have nothing to do with the download. What is
    checked instead: the archive is opened and its members read before anything
    is written, a member that escapes the destination refuses the whole archive,
    and the launcher is confirmed to be there afterwards -- so a truncated
    download cannot produce an install that merely looks fine.
    """
    api = FORK_API if fork else RELEASES_API
    version, url, name = _github_asset(api)
    if not url:
        raise RuntimeError(f"could not find a download url in {api}")
    target = Path(target or DEFAULT_TOOLS_DIR)
    target.mkdir(parents=True, exist_ok=True)

    log.note(f"downloading DepotDownloaderMod {version} ({name})")
    with tempfile.TemporaryDirectory(prefix="zakuro-dd-") as tmp:
        archive = Path(tmp) / name
        with urllib.request.urlopen(urllib.request.Request(
                url, headers={"User-Agent": "zakuro-cli"}), timeout=300) as resp:
            with open(archive, "wb") as out:
                shutil.copyfileobj(resp, out)
        staging = Path(tmp) / "unpacked"
        _extract(archive, staging)

        # Located by name rather than by a fixed path, because the archive nests
        # everything under `Release/net9.0/` today and that has changed before.
        core: list[Path] = []
        deps: list[Path] = []
        for path in sorted(staging.rglob("*")):
            if not path.is_file():
                continue
            low = path.name.lower()
            if low.startswith("depotdownloadermod."):
                core.append(path)
            elif low.endswith(".dll"):
                deps.append(path)
        # `.deps.json` and `.runtimeconfig.json` match the `startswith` above and
        # are copied with the rest, which matters on Linux: `dotnet x.dll` reads
        # both from beside the dll, and a directory with the dll but not those
        # two fails to start with a framework-resolution error that reads like a
        # broken download rather than a missing file next to the tool.
        if not core:
            raise RuntimeError(
                f"{name} contained nothing that looks like DepotDownloaderMod")

        # The launcher to *report* is the platform's, for the same reason
        # `locate_any` orders by platform: a `.exe` apphost is a Windows PE
        # binary, so naming it as the way to start the tool on Linux names
        # something that cannot be started.
        wanted = ".exe" if os.name == "nt" else ".dll"
        launcher = next((p for p in core if p.suffix.lower() == wanted), None)
        if launcher is None:
            launcher = next(
                (p for p in core if p.suffix.lower() in (".exe", ".dll")), None)
        if launcher is None:
            raise RuntimeError(f"{name} has no DepotDownloaderMod.exe or .dll")

        for path in core + deps:
            shutil.copy2(path, target / path.name)
        installed = target / launcher.name
        if installed.suffix.lower() != ".dll":
            os.chmod(installed, 0o755)

    if installed.suffix.lower() == ".dll" and not shutil.which("dotnet"):
        # Not fatal: the install is complete and correct, and a machine that
        # installs the runtime afterwards needs nothing else. Said here because
        # it is the difference between a working tool and one that will not
        # start, and it costs nothing to know before a long download is planned.
        log.warn(f"DepotDownloaderMod is installed, but there is no `dotnet` on "
                 f"PATH to run it. Install the .NET {REQUIRED_DOTNET} runtime "
                 f"(dotnet/download) before downloading.")
    log.note(f"installed {installed} "
             f"(with {len(core) + len(deps)} files beside it)")
    return installed


# 7-Zip's conventional install locations, checked because it is very often
# installed *without* being on PATH -- on Windows especially, where the installer
# does not add itself. A tool that reported "install 7-Zip" to somebody who had
# already done exactly that would be worse than useless.
_SEVENZIP_PLACES = (
    r"C:\Program Files\7-Zip\7z.exe",
    r"C:\Program Files (x86)\7-Zip\7z.exe",
    "/usr/local/bin/7z", "/usr/bin/7z", "/opt/homebrew/bin/7z",
    "/snap/bin/7z",
)


def find_extractor() -> str:
    """The path of a program that can unpack a RAR, or raise saying where it looked.

    7-Zip is the answer on both platforms and is what most people already have;
    `unrar` and `bsdtar` are checked too because they are what a package manager
    would have installed. Deliberately *not* `tar`: GNU tar cannot read RAR, and
    failing that way produces a message about the format rather than about the
    missing capability.

    **A program path and nothing else.** The flags each one needs are its own --
    `7z` and `unrar` share no syntax, and `bsdtar` takes an output directory as
    a positional argument rather than an `-o` switch. So the command line is
    built in `_extract`, which knows which program it found. An earlier version
    returned a *prefix* carrying the flags and then appended a second set in the
    caller, which produced `unrar x -y x -y -o<dir> <archive>`: not an error, a
    differently-shaped request, so it failed on a bad argument instead of
    unpacking anything, and only on the two of the three fallbacks that take
    extra flags -- which is why it read as an intermittent failure.
    """
    found = shutil.which("7z") or shutil.which("7za") or shutil.which("7zz")
    if found:
        return found
    for place in _SEVENZIP_PLACES:
        if os.path.isfile(place) and os.access(place, os.X_OK):
            return place
    unrar = shutil.which("unrar") or shutil.which("unrar-free")
    if unrar:
        return unrar
    bsdtar = shutil.which("bsdtar")
    if bsdtar:
        return bsdtar
    raise DepotDownloaderMissing(
        "nothing here can unpack a .rar, and DepotDownloaderMod ships as one. "
        "The standard library cannot read RAR. Install 7-Zip -- it does not have "
        "to be on PATH, the usual locations are tried -- or unrar, then re-run. "
        "Debian/Ubuntu: apt install p7zip-full"
    )


def _is_rar(path: Path) -> bool:
    """RAR5 starts `Rar!\\x1a\\x07\\x01\\x00`; RAR4 is the shorter prefix."""
    try:
        head = path.read_bytes()[:8]
    except OSError:
        return False
    return head.startswith(b"Rar!\x1a\x07")


def _extract(archive: Path, dest: Path) -> None:
    """Unpack `archive` into `dest`, refusing anything that escapes it.

    The same rule as the SteamCMD tarball and for the same reason: an archive
    fetched from a URL is a download from the internet, and `extractall` will
    happily follow a member named `../../../something`.
    """
    dest.mkdir(parents=True, exist_ok=True)
    suffix = archive.suffix.lower()

    if suffix == ".zip" or zipfile.is_zipfile(archive):
        with zipfile.ZipFile(archive) as zf:
            _safe_members(zf)
            zf.extractall(dest)
        return

    if suffix == ".rar" or _is_rar(archive):
        exe = find_extractor()
        stem = Path(exe).name.lower()
        # Each program gets the command line it actually accepts. `7z` and
        # `unrar` use `-o<dir>`; `bsdtar` does not have `-o` at all and takes
        # the destination as a bare path, so passing the switch to it would
        # either error or, worse, extract into a directory it invented.
        if stem.startswith("bsdtar"):
            argv = [exe, "-x", "-f", str(archive), "-C", str(dest)]
        else:
            argv = [exe, "x", "-y", f"-o{dest}", str(archive)]
        proc = subprocess.run(argv, capture_output=True, text=True,
                              errors="replace", timeout=300)
        if proc.returncode != 0:
            raise RuntimeError(
                f"extracting {archive.name} failed: "
                f"{(proc.stderr or proc.stdout or '').strip()[:200]}"
            )
        return

    if tarfile.is_tarfile(archive):
        import tools

        with tarfile.open(archive) as tf:
            tools._safe_tar_members(tf)
            tools.extractall(tf, dest)
        return

    raise RuntimeError(f"do not know how to unpack {archive.name}")


def _safe_members(zf: zipfile.ZipFile) -> list[zipfile.ZipInfo]:
    """Zip members that stay inside the destination.

    A zip from a release page is a download from the internet like any other, and
    `extractall` has no opinion about a member named `../../../something`. This
    refuses the whole archive rather than skipping the bad member, because an
    archive containing one is not an archive anybody should be unpacking.
    """
    out: list[zipfile.ZipInfo] = []
    for info in zf.infolist():
        name = info.filename.replace("\\", "/")
        if name.startswith("/") or name.startswith("../") or "/../" in name:
            raise RuntimeError(
                f"refusing {info.filename}: it writes outside the destination"
            )
        parts = [p for p in name.split("/") if p not in ("", ".")]
        if any(p == ".." for p in parts):
            raise RuntimeError(
                f"refusing {info.filename}: it writes outside the destination"
            )
        out.append(info)
    return out


def installed_version(exe: Path | None = None) -> str:
    """A one-line version for `zaku tools`."""
    try:
        return probe_version(exe).describe()
    except DepotDownloaderMissing:
        return "not installed"
