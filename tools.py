"""The external binaries, and getting them installed without hand-holding.

Three things this tool shells out to:

| tool | what for | how it is installed |
|---|---|---|
| `steamcmd` | app info, `app_update` | Valve's own archive, fetched here: the Linux tarball on POSIX, `steamcmd.zip` on Windows |
| `DepotDownloader` | manifest-addressed depot fetches | GitHub release, fetched here |
| `dotnet` | only if the DepotDownloader build needs it | not installed here |

**Install is idempotent and it says what it would do first.** `steamcmd
install` with nothing to do prints the versions and returns; `--force` re-fetches
anyway. A script that silently reinstalls a 500 MB client because a version
string did not parse is worse than one that does nothing.

SteamCMD has no version endpoint and no package on most distributions. Valve's
own archive is what everyone installs, so that is what is fetched from, and it
self-updates on first run -- which is why `steamcmd --version` is not a thing and
why `locate()` succeeding does not mean steamcmd is ready. The readiness check
below actually runs it. **The archive is picked by platform**, because fetching
the Linux tarball on Windows installs a `steamcmd.sh` that no Windows command can
run and that `locate()` refuses -- the `WinError 193` bug this file used to have.

DepotDownloader's install unpacks to a temporary directory and moves into place
only after the zip has been read end to end, so an interrupted install does not
leave a truncated binary that `locate()` will happily find and run. See
`depotdownloader.install` for why there is no hash check.

Nothing here runs as root, writes outside a user directory, or installs a system
package. Everything lands under `~/.local/share/zakuro-cli/` by default and the
path is reported, because "it downloaded something somewhere" is not an answer
somebody can act on.
"""

from __future__ import annotations

import hashlib
import os
import platform
import shutil
import stat
import struct
import subprocess
import sys
import tarfile
import tempfile
import urllib.error
import urllib.request
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import depotdownloader
import log
import steamcmd

# Valve's own installers. Two builds, two archives, and the platform picks one --
# the Linux tarball on POSIX, the Windows zip on `nt`. Stable URLs, changing
# contents. **Fetching the Linux tarball on Windows and looking for `steamcmd.sh`
# was the bug this split fixes**: the install succeeded, `locate()` (which now
# only accepts a `.exe` on Windows) never matched it, and every app-info command
# died with a `WinError 193` traceback instead of a missing-tool refusal.
STEAMCMD_URL = "https://steamcdn-a.akamaihd.net/client/installer/steamcmd_linux.tar.gz"
STEAMCMD_WINDOWS_URL = "https://steamcdn-a.akamaihd.net/client/installer/steamcmd.zip"

# The one file each build is judged by, per platform. Used by both the
# installed-check and the post-extract verification so the two cannot disagree.
STEAMCMD_BINARY = {"nt": "steamcmd.exe", "posix": "steamcmd.sh"}

# Where things go when nothing else is said. Under the user's home rather than
# beside this source tree: these are third-party binaries that change often and
# are not source, and a repository is the wrong place for them.
DEFAULT_ROOT = Path.home() / ".local" / "share" / "zakuro-cli"

# The tarball is a few megabytes and this is generous.
DOWNLOAD_TIMEOUT = 300

# `steamcmd` answering at all means its own self-install finished, but running it
# to find that out *performs* the install. Only `status --deep` does this.
DEEP_TIMEOUT = 600


@dataclass
class Status:
    """What is installed, what is not, and what is missing for what."""

    steamcmd: str = "not installed"
    steamcmd_path: str = ""
    depotdownloader: str = "not installed"
    depotdownloader_path: str = ""
    dotnet: str = ""
    platform: str = ""
    python: str = ""
    problems: list[str] = field(default_factory=list)
    checked: bool = True

    @property
    def ready_for_appinfo(self) -> bool:
        return self.steamcmd != "not installed"

    @property
    def ready_for_depots(self) -> bool:
        return self.depotdownloader != "not installed"

    def to_dict(self) -> dict[str, Any]:
        return {
            "steamcmd": self.steamcmd,
            "steamcmd_path": self.steamcmd_path,
            "depotdownloader": self.depotdownloader,
            "depotdownloader_path": self.depotdownloader_path,
            "dotnet": self.dotnet,
            "platform": self.platform,
            "python": self.python,
            "ready_for_appinfo": self.ready_for_appinfo,
            "ready_for_depots": self.ready_for_depots,
            "checked": self.checked,
            "problems": list(self.problems),
        }


def steamcmd_ready(root: str = "") -> bool:
    """Has SteamCMD finished installing its own client?

    Checked by looking for what the self-install lays down, rather than by
    running it. SteamCMD on a fresh Linux install downloads and unpacks a
    client -- tens of megabytes, minutes -- and `tools status` is a question
    somebody asks *because* something is not working. Having the status command
    be the thing that hangs for ten minutes while it performs an install is the
    wrong answer to that. `tools status --deep` will run it on request.
    """
    home = steamcmd_dir(root)
    return any((home / marker).exists()
               for marker in ("linux32/steamcmd", "linux64/steamcmd",
                              "steamapps", "package"))


def _run_quiet(argv: list[str], timeout: int = 60) -> tuple[int, str]:
    try:
        proc = subprocess.run(argv, capture_output=True, text=True, errors="replace",
                              timeout=timeout)
        return proc.returncode, (proc.stdout or "") + (proc.stderr or "")
    except (OSError, subprocess.TimeoutExpired) as exc:
        return 1, str(exc)


def status(root: str = "", deep: bool = False) -> Status:
    """Report on everything this tool shells out to.

    Worth a function of its own because "it silently did nothing" is the worst
    failure mode an external dependency has: every command that needs steamcmd
    reports the same missing-tool error rather than one of them being wrong, and
    the operator has no way to tell which. This is the thing to paste into a bug
    report.

    `deep` runs steamcmd to confirm it can actually start. It is off by default
    because that run performs a first-time self-install when there has not been
    one, and a status command that silently installs a client is a surprise in
    the wrong direction.
    """
    st = Status(
        platform=f"{platform.system()} {platform.release()} ({platform.machine()})",
        python=f"{platform.python_version()} at {os.sys.executable}",
        checked=deep,
    )

    try:
        exe = steamcmd.locate()
        st.steamcmd_path = str(exe)
        if steamcmd_ready(root):
            st.steamcmd = "ready"
        elif deep:
            code, out = _run_quiet([str(exe), "-i", "+quit"], DEEP_TIMEOUT)
            st.steamcmd = "ready" if code == 0 else f"present but exits {code}"
            if code != 0:
                st.problems.append(
                    f"steamcmd is at {exe} but exits {code}. On Linux the usual "
                    f"cause is a missing 32-bit loader: apt install libc6-i386. "
                    f"Last line: "
                    f"{out.strip().splitlines()[-1] if out.strip() else '(none)'}"
                )
        else:
            st.steamcmd = "present, not yet self-installed"
            st.problems.append(
                f"steamcmd is unpacked at {exe} but has not finished its own "
                f"first-run install. `zaku tools install` completes it, or "
                f"`zaku tools status --deep` to watch it happen."
            )
    except steamcmd.SteamCmdMissing as exc:
        st.problems.append(str(exc))

    try:
        exe = depotdownloader.locate_any()
        st.depotdownloader_path = " ".join(exe)
        st.depotdownloader = depotdownloader.installed_version(exe)
        major = depotdownloader.dotnet_major()
        if major and major < depotdownloader.REQUIRED_DOTNET:
            # Said here rather than left to fail at the apphost. A .NET 8 machine
            # with everything else installed cannot run a net9.0 tool, and what it
            # prints in that case is a page of framework text that reads like a
            # broken download rather than a missing runtime.
            st.problems.append(
                f"DepotDownloaderMod needs .NET {depotdownloader.REQUIRED_DOTNET} "
                f"and this machine has {major}. It will not start until the "
                f"runtime is updated -- dot.net/download"
            )
    except depotdownloader.DepotDownloaderMissing as exc:
        st.problems.append(str(exc))

    # Read through the same helper the requirement check uses, so the two cannot
    # disagree. `dotnet --version` answers for the *SDK*, and a runtime-only
    # install -- the normal case for an end user, and enough to run a
    # framework-dependent app -- reports it as a load failure.
    major = depotdownloader.dotnet_major()
    st.dotnet = (f"runtime {major} installed"
                 if major else "not installed (only needed by a "
                                "framework-dependent build)")
    if major and major < depotdownloader.REQUIRED_DOTNET:
        st.dotnet += f", but DepotDownloaderMod needs {depotdownloader.REQUIRED_DOTNET}"

    return st


# ----------------------------------------------------------------- steamcmd

def steamcmd_dir(root: str = "") -> Path:
    """Where SteamCMD is told to keep its library in.

    Delegates to `steamcmd.install_dir` rather than repeating it. This used to
    answer the path itself, which is harmless right up until the two disagree
    -- and they did: this said `~/.local/share/zakuro-cli/steamcmd` and
    `steamcmd.locate` did not know the directory existed, so nothing looked
    there, nothing was found, and the operator got a `WinError 193` traceback
    instead of a refusal naming what to install. `tools` imports `steamcmd`, so
    the shared function belongs in `steamcmd` and this is the caller.

    `root` is kept for callers that mean somewhere else.
    """
    if root:
        return Path(root).expanduser() / "steamcmd"
    return steamcmd.install_dir()


def steamcmd_installed(root: str = "") -> bool:
    """Is the platform's own SteamCMD binary unpacked here?

    **Checked against the platform's binary, not `steamcmd.sh` always.** The
    old test looked only for `steamcmd.sh`, so a Windows install reported "not
    installed" forever -- the file it wanted never existed on that platform, and
    `install_steamcmd` never had a reason to skip a re-fetch it should have
    skipped. `steamcmd_binary()` is the one place that name is decided.
    """
    return (steamcmd_dir(root) / steamcmd_binary()).is_file()


def steamcmd_binary() -> str:
    """The SteamCMD executable's name on this platform.

    The single source of truth for "what file is SteamCMD here". `locate`,
    `steamcmd_installed` and the post-extract check all read it, because the bug
    this whole area fixes was *two modules disagreeing about where steamcmd
    lives* and a third shape of that disagreement is two functions disagreeing
    about what it is called.
    """
    return STEAMCMD_BINARY["nt"] if os.name == "nt" else STEAMCMD_BINARY["posix"]


def _binary_matches_platform(path: Path) -> bool:
    """Does this file carry the magic of a program this platform can run?

    Not a general validator -- it reads the first bytes and answers one question.
    A Windows build is a PE (`MZ`, and a `PE\\0\\0` at `e_lfanew`); a Linux build
    is an ELF (`\\x7fELF`). Used to refuse a wrong-platform binary **by name at
    install time**, rather than letting `subprocess` raise `WinError 193` three
    frames down on the first real command -- which is exactly how the original
    bug surfaced.

    A file too short to carry a signature, or carrying neither, is refused: an
    HTML error page saved as `steamcmd.exe` is the other way this could succeed
    and be wrong.
    """
    try:
        with path.open("rb") as handle:
            head = handle.read(64)
    except OSError:
        return False
    if len(head) < 4:
        return False
    if os.name == "nt":
        if head[:2] != b"MZ":
            return False
        if len(head) < 0x40:
            return False
        (e_lfanew,) = struct.unpack_from("<I", head, 0x3C)
        # The PE signature lives at e_lfanew, which is usually just past the
        # DOS stub -- beyond the 64 bytes read above. A file that small is not a
        # real PE; seek and read rather than widen the buffer for the common case.
        try:
            with path.open("rb") as handle:
                handle.seek(e_lfanew)
                return handle.read(4) == b"PE\x00\x00"
        except OSError:
            return False
    return head[:4] == b"\x7fELF"


def install_steamcmd(root: str = "", force: bool = False) -> Path:
    """Put SteamCMD in place, if it is not already there.

    **The archive is chosen by platform.** On Windows that is Valve's
    `steamcmd.zip`, which unpacks to a single `steamcmd.exe`; on POSIX it is the
    Linux tarball, which unpacks to `steamcmd.sh` and `linux32/steamcmd`. Both
    are unpacked into the target directory directly rather than into a temporary
    one, because SteamCMD's installer expects to be run from the directory it was
    unpacked into and writes its own `steamapps/` there. So the safety that
    matters is not "extract somewhere else first" -- it is checking the archive's
    members before extracting, which the tarball path does with
    `_safe_tar_members` and the zip path does with `_safe_zip_members`, and then
    verifying the extracted binary is one this platform can actually run.
    """
    dest = steamcmd_dir(root)
    binary = steamcmd_binary()
    target = dest / binary
    if steamcmd_installed(root) and not force:
        log.note(f"steamcmd already at {target}; not fetching again "
                 f"(pass --force to redo it)")
        return target

    dest.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        _install_steamcmd_windows(dest)
    else:
        _install_steamcmd_posix(dest)

    if not target.is_file():
        raise RuntimeError(
            f"{dest} has no {binary} in it; is that a SteamCMD archive for "
            f"{platform.system()}?"
        )
    if not _binary_matches_platform(target):
        raise RuntimeError(
            f"{target} is not a {platform.system()} executable (its first bytes "
            f"are not a {'PE' if os.name == 'nt' else 'ELF'} signature). The "
            f"download may have landed on an error page, or the wrong "
            f"platform's archive was fetched."
        )

    # A POSIX shell script has to be executable; on Windows the PE bit is an ACL
    # and `chmod` is a no-op for this purpose, so only rows that apply are run.
    for name in (binary, "linux32/steamcmd", "linux64/steamcmd"):
        candidate = dest / name
        if candidate.is_file():
            candidate.chmod(candidate.stat().st_mode | stat.S_IXUSR
                            | stat.S_IXGRP | stat.S_IXOTH)

    log.note("running steamcmd once so it installs its own client; "
             "this takes a minute")
    code, out = _run_quiet([str(target), "-i", "+quit"], DEEP_TIMEOUT)
    if code != 0:
        loader_hint = ("if it keeps failing the usual cause is a missing 32-bit "
                       "loader -- install libc6-i386."
                       if os.name != "nt" else
                       "check that the install directory is writable and not "
                       "blocked by antivirus.")
        log.warn(f"steamcmd's first run exited {code}. It is unpacked and the "
                 f"next run will try again; {loader_hint}")
        for line in out.strip().splitlines()[-5:]:
            log.warn(f"  {line}")
    else:
        log.note(f"steamcmd ready at {target}")
    return target


def _install_steamcmd_windows(dest: Path) -> None:
    """Fetch and unpack Valve's `steamcmd.zip` into `dest`.

    The zip holds one member, `steamcmd.exe`, at its root -- measured against
    the live URL, not assumed -- so the extraction lands it directly in `dest`.
    Members are checked first for the same reason the tarball's are: a zip from a
    URL is a download from the internet, and `extractall` will follow a member
    named `..\\..\\whatever`.
    """
    log.note(f"downloading SteamCMD for Windows from Valve "
             f"({STEAMCMD_WINDOWS_URL})")
    with tempfile.TemporaryDirectory(prefix="zakuro-steamcmd-") as tmp:
        archive = Path(tmp) / "steamcmd.zip"
        _fetch(STEAMCMD_WINDOWS_URL, archive)
        if not zipfile.is_zipfile(archive):
            raise RuntimeError(
                "the download is not a zip; it probably landed on an error page "
                "rather than the file"
            )
        with zipfile.ZipFile(archive) as zf:
            _safe_zip_members(zf)
            zf.extractall(dest)


def _install_steamcmd_posix(dest: Path) -> None:
    """Fetch and unpack Valve's `steamcmd_linux.tar.gz` into `dest`."""
    log.note(f"downloading SteamCMD from Valve ({STEAMCMD_URL})")
    with tempfile.TemporaryDirectory(prefix="zakuro-steamcmd-") as tmp:
        archive = Path(tmp) / "steamcmd_linux.tar.gz"
        _fetch(STEAMCMD_URL, archive)
        if not tarfile.is_tarfile(archive):
            raise RuntimeError(
                "the download is not a tarball; it probably landed on an error "
                "page rather than the file"
            )
        with tarfile.open(archive) as tf:
            _safe_tar_members(tf)
            extractall(tf, dest)


def _fetch(url: str, dest: Path) -> None:
    """Download `url` to `dest`, with the tool's user agent.

    Shared by both platform installs so the fetch, its timeout and its error
    message are one implementation rather than two that drift.
    """
    try:
        with urllib.request.urlopen(urllib.request.Request(
                url, headers={"User-Agent": "zakuro-cli"}),
                timeout=DOWNLOAD_TIMEOUT) as resp:
            with open(dest, "wb") as out:
                shutil.copyfileobj(resp, out)
    except (urllib.error.URLError, OSError) as exc:
        raise RuntimeError(f"could not fetch SteamCMD: {exc}") from exc
    size = dest.stat().st_size
    digest = hashlib.sha256(dest.read_bytes()).hexdigest()[:16]
    log.note(f"got {size} bytes (sha256:{digest}...)")


def _safe_zip_members(zf: zipfile.ZipFile) -> None:
    """Refuse a zip with a member that writes outside the destination.

    The zip twin of `_safe_tar_members`, and it exists for the same reason: the
    archive is fetched from a URL, and `extractall` on `..\\evil` or an absolute
    path will write wherever it says. Refuses the whole archive rather than the
    offending member, because an archive containing a traversal is not one to be
    unpacking at all.
    """
    for info in zf.infolist():
        name = info.filename.replace("\\", "/")
        parts = [p for p in name.split("/") if p not in ("", ".")]
        if name.startswith("/") or any(p == ".." for p in parts):
            raise RuntimeError(f"refusing {info.filename}: it writes outside "
                               f"the destination")


def extractall(tf: tarfile.TarFile, dest: Path) -> None:
    """Unpack `tf` into `dest`, using the safe filter when the runtime has one.

    `filter="data"` arrived in Python 3.12 and is the version that refuses
    absolute paths, `..` and device nodes. On 3.10 and 3.11 -- which is what
    Ubuntu 22.04 and Debian 12 ship, and what the README's "Python 3.10 or newer"
    promises -- the keyword does not exist and `extractall` raises `TypeError:
    extractall() got an unexpected keyword argument 'filter'`.

    That is the whole failure: a `TypeError` from inside the stdlib, on the very
    first `zaku tools install`, on a supported Python, saying nothing about tar
    or SteamCMD or what to do instead. So the filter is passed when it is
    available and omitted when it is not.

    Omitting it is only acceptable because `_safe_tar_members` has already run
    and refused the whole archive if any member escapes `dest`, is a link, is a
    device or carries a setuid bit -- which is the set of things `filter="data"`
    would have refused. `_safe_tar_members` is not optional on this path; this
    function is what lets the runtime's own check be an extra layer rather than
    the only one.
    """
    if sys.version_info >= (3, 12):
        tf.extractall(dest, filter="data")
    else:
        tf.extractall(dest)


def _safe_tar_members(tf: tarfile.TarFile) -> None:
    """Refuse a tarball with a member that writes outside the destination.

    A tar fetched from a URL is a download from the internet. `extractall` will
    happily follow `../../etc/cron.d/whatever`, so the members are checked first
    and the whole archive is refused if one is wrong -- an archive containing a
    traversal is not an archive to be unpacking at all.

    Also refuses links, devices and anything with a setuid bit, none of which a
    SteamCMD tarball has any reason to contain.
    """
    for member in tf.getmembers():
        name = member.name.replace("\\", "/")
        parts = [p for p in name.split("/") if p not in ("", ".")]
        if name.startswith("/") or any(p == ".." for p in parts):
            raise RuntimeError(f"refusing {member.name}: it writes outside "
                               f"the destination")
        if member.issym() or member.islnk() or member.isdev():
            raise RuntimeError(f"refusing {member.name}: links and devices are "
                               f"not expected in a SteamCMD tarball")
        if member.mode & (stat.S_ISUID | stat.S_ISGID):
            raise RuntimeError(f"refusing {member.name}: setuid bits are not "
                               f"expected in a SteamCMD tarball")


def steamcmd_install_dir(root: str = "") -> Path:
    """The home directory SteamCMD is told to keep its library in.

    Passed as `+force_install_dir` on the app info run, so `app_info_print`
    writes its library metadata somewhere harmless rather than into whatever
    the caller's `force_install_dir` for the actual download happens to be.
    """
    return steamcmd_dir(root)


# ------------------------------------------------------------------ combined

def install_all(root: str = "", *, steamcmd_too: bool = True,
                depotdownloader_too: bool = True, force: bool = False) -> Status:
    """Install whatever is missing, then report the result either way.

    Both installs run even if the first one fails, so a machine missing both
    comes away with whichever succeeded rather than neither. The failure is
    re-reported at the end instead of aborting, because "SteamCMD would not
    install" is not a reason to refuse to install DepotDownloader.

    **`root` is passed to the final `status()` too.** It was not, and that made
    an install into a custom `ZC_HOME` report itself as a failure: the installs
    above used `root`, and the report that follows looked in the default
    location, found nothing, and printed "not installed" for the tools that had
    just been installed correctly a line earlier.
    """
    problems: list[str] = []
    if steamcmd_too:
        try:
            install_steamcmd(root, force=force)
        except Exception as exc:                            # noqa: BLE001
            problems.append(f"steamcmd: {type(exc).__name__}: {exc}")
            log.warn(f"steamcmd install failed: {exc}")
    if depotdownloader_too:
        try:
            depotdownloader.install(Path(root or DEFAULT_ROOT) / "tools",
                                    fork=True)
        except Exception as exc:                            # noqa: BLE001
            problems.append(f"DepotDownloader: {type(exc).__name__}: {exc}")
            log.warn(f"DepotDownloader install failed: {exc}")

    st = status(root)
    st.problems = problems + st.problems
    return st
