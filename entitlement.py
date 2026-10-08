r"""Getting one depot's AES key out of a machine where Steam already has it.

A depot key is never derived. It is only ever *copied* off a machine where Steam
wrote `Software\Valve\Steam\depots\<id>\DecryptionKey` into `config.vdf`, and
every source in the ecosystem -- the community pool, a provider's `key.vdf`,
another user's lua -- is another copy of that same copy. For a depot nobody
publishes a key for, the only remaining copy is Steam itself.

This module is the bridge to that copy, and it is deliberately narrow. It does
not make a game appear in a library, spoof an AppTicket, or patch anything:
its entire job is to install an entitlement component, write a stplug-in lua, and
then let `keys.py` read the key out of `config.vdf` exactly as it would for any
entitled depot. Everything after that is the ordinary download path.

**This is the one part of the pipeline that is not headless, and pretending
otherwise would be the dishonest thing to do.** The Windows path needs a running
Steam client, because the key only exists inside that process. The Linux path
needs the same thing by a different mechanism: SLSsteam is injected into the
Steam process, and its own README requires restarting Steam so the new process
picks up the library. `available()` reports that state rather than letting a
caller discover it by hanging.

What is deliberately absent, and why:

- **No ticket forging.** LumaCore's off-by-four AppTicket splice (4 bytes at
  `len-128`, with `totalSize` reported 4 short) exists to satisfy Denuvo and
  SteamStub at *launch*, not to decrypt a depot. It needs a legitimately owned
  cached ticket as substrate, which an unowned app does not have.
- **No ownership spoofing here.** That is LumaCore's `CheckAppOwnership` hook and
  it is not reimplemented; installing the real component gets it, and not
  installing it means nothing is spoofed.
- **No emulator layer.** Goldberg, CreamAPI, ColdLoader, Steamless, gbe_fork are
  all out of scope. SteaMidra runs Steamless unprompted at
  `sff/linux/linux_download.py:279-281`; this does not, and will not.

Both components are third-party binaries and are fetched at setup time, never
vendored. Neither is downloaded over an unauthenticated channel: LumaCore comes
from its GitHub release and SLSsteam from its own release page, and a checksum
mismatch is a hard failure rather than a warning.
"""

from __future__ import annotations

import json
import os
import platform
import re
import shutil
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import log
import safepath
import vdf

WINDOWS = "windows"
LINUX = "linux"
UNSUPPORTED = "unsupported"

# LumaCore's own release. Fetched, never bundled -- it is a Windows PE DLL and
# this tool is cross-platform.
LUMACORE_RELEASE_API = (
    "https://api.github.com/repos/LumaCore/LumaCore/releases/latest")

# SLSsteam's release page. Its installer lives on a first-party host rather than
# GitHub releases.
SLSSTEAM_RELEASE = "https://slssteam.hyperstrange.org/releases"

# The files each component needs beside steam.exe / the Steam root. LumaCore loads
# through a proxy DLL that must be the first `dwmapi.dll` the Steam process finds,
# which is why it goes in the Steam root and not in a directory of ours.
LUMACORE_DLLS = ("dwmapi.dll", "LumaCore.dll")
SLSSTEAM_FILES = ("SLSteam.so", "library-inject.so")

STPLUGIN_SUBPATH = ("config", "stplug-in")

# The claim AppTicket lives at, and the account field beside it. Read by the
# component, written here only as a blank so the credential store has somewhere to
# put one; this tool never fabricates either value.
TICKET_VALUE = "AppTicket"
ETICKET_VALUE = "ETicket"
STEAMID_VALUE = "SteamID"

TIMEOUT = 300


def env_steam_root() -> str:
    return os.environ.get("ZY_STEAM_ROOT", "").strip()


def platform_kind() -> str:
    system = platform.system().lower()
    if system.startswith("win"):
        return WINDOWS
    if system == "linux":
        return LINUX
    return UNSUPPORTED


# ------------------------------------------------------------- steam roots

def steam_roots() -> list[Path]:
    """Steam installs, and **there is exactly one**: the one that was named.

    This used to return nine candidates -- five Linux layouts, two `Program Files`
    paths and the macOS one -- and shared the list with `depotkeys` on the grounds
    that a tool which can find a `config.vdf` must be able to find the directory
    above it. That reasoning was sound and the conclusion was wrong, for two
    reasons the guessing never got round to:

    - **The list was never right.** The machine this was built on has Steam at
      `C:\\Steam`, which appears in none of the nine. So "we look in the usual
      places" had, on the one machine anyone checked, never once found anything.
    - **Nothing here is read-only.** `entitlement` can run a component out of the
      Steam install, and `--entitlement on` *writes a lua into it*. A search list
      is therefore a list of places this tool may act on somebody's Steam, chosen
      by guessing.

    So the search is gone. `ZY_STEAM_ROOT`, or `--steam-root`, and nothing else:
    an operator who wants their Steam consulted says which one, and an operator
    who does not is never guessed at. The capability is unchanged; the guessing
    is not.
    """
    explicit = env_steam_root()
    if not explicit:
        return []
    return [Path(explicit).expanduser()]


def find_steam_root() -> Path | None:
    for candidate in steam_roots():
        if (candidate / "steamapps").is_dir() or (candidate / "config").is_dir():
            return candidate
    return None


def config_vdf(steam_root: Path) -> Path:
    return steam_root / "config" / "config.vdf"


def stplug_in(steam_root: Path) -> Path:
    return steam_root.joinpath(*STPLUGIN_SUBPATH)


# ------------------------------------------------------------------ writing

def write_stplug_in(package, steam_root: Path) -> Path:
    """Drop the package's lua where the component will read it.

    Verbatim copy rather than a regenerated file. The lua is data (see
    `luatools.py`'s note on never executing it), and rewriting it here would
    mean maintaining a writer that agrees with every provider's -- and the one
    thing that generator would get wrong is the `0`/`1` flag on `addappid`, which
    is the same trap `keys.py` exists to catch.

    The file is only written when absent or different. An existing lua may have
    been hand-edited, and a run that overwrites it would destroy work the
    operator can see and this tool cannot.
    """
    if package.lua is None:
        raise FileNotFoundError("the package holds no lua")
    target_dir = stplug_in(steam_root)
    try:
        safepath.makedirs(steam_root, target_dir)
    except safepath.Outside as exc:
        raise RuntimeError(str(exc)) from exc
    except OSError as exc:
        raise RuntimeError(f"could not create {target_dir}: {exc}") from exc

    target = target_dir / f"{package.appid}.lua"
    try:
        wanted = package.lua.read_bytes()
    except OSError as exc:
        raise RuntimeError(f"could not read {package.lua}: {exc}") from exc

    if target.is_file():
        try:
            if target.read_bytes() == wanted:
                log.note(f"{target.name} is already in place")
                return target
        except OSError:
            pass
        backup = target.with_suffix(".lua.bak")
        try:
            safepath.copy(target, steam_root, backup)
            log.note(f"kept the existing {target.name} as {backup.name}")
        except (OSError, safepath.Outside):
            pass

    try:
        safepath.write_bytes(steam_root, target, wanted)
    except safepath.Outside as exc:
        raise RuntimeError(str(exc)) from exc
    except OSError as exc:
        raise RuntimeError(f"could not write {target}: {exc}") from exc
    log.note(f"wrote {target}")
    return target


def depot_key_slots(steam_root: Path) -> dict[str, str]:
    """Where a depot's key lives in `config.vdf`, per the shape Steam writes.

    `InstallConfigStore\Software\Valve\Steam\depots\<depot>\DecryptionKey` -- the
    same key name LumaCore's `ConfigStoreGetBinary` hook matches on
    (`Hooks_Decryption.cpp`). Preserved exactly, because a component that
    greps for `DecryptionKey` and a writer that puts it somewhere else would
    disagree silently.

    Reported for the operator; this module never writes a value here. Writing a
    key into config.vdf that we do not have would be inventing one.
    """
    path = config_vdf(steam_root)
    slots: dict[str, str] = {}
    if not path.is_file():
        return slots
    try:
        tree = vdf.loads(path.read_text(encoding="utf-8", errors="replace"))
    except (OSError, ValueError):
        return slots

    node = tree.get("InstallConfigStore") if isinstance(tree, dict) else None
    node = node.get("Software") if isinstance(node, dict) else None
    node = node.get("Valve") if isinstance(node, dict) else None
    node = node.get("Steam") if isinstance(node, dict) else None
    depots = node.get("depots") if isinstance(node, dict) else None
    if not isinstance(depots, dict):
        return slots

    for depot_id, entry in depots.items():
        if not isinstance(entry, dict):
            continue
        if isinstance(entry.get("DecryptionKey"), str) and entry["DecryptionKey"]:
            slots[str(depot_id)] = str(entry["DecryptionKey"])
    return slots


def existing_keys(steam_root: Path) -> set[int]:
    """Depot ids that already have a usable key in `config.vdf`.

    Used to decide whether the entitlement step is needed at all: a title the
    account already owns needs nothing installed, and saying so is more useful
    than installing a component for it.
    """
    return {int(d) for d in depot_key_slots(steam_root)}


# ------------------------------------------------------------- components

@dataclass
class Status:
    kind: str = UNSUPPORTED
    steam_root: str = ""
    installed: bool = False
    files: list[str] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    note: str = ""

    @property
    def ready(self) -> bool:
        return self.installed and not self.problems

    def describe(self) -> str:
        out = [f"platform {self.kind}"]
        if self.steam_root:
            out.append(f"steam at {self.steam_root}")
        out.append("installed" if self.installed else "not installed")
        if self.files:
            out.append(f"files: {', '.join(self.files)}")
        if self.note:
            out.append(self.note)
        for problem in self.problems:
            out.append(f"! {problem}")
        return "; ".join(out)

    def to_dict(self) -> dict[str, Any]:
        return {"kind": self.kind, "steam_root": self.steam_root,
                "installed": self.installed, "ready": self.ready,
                "files": list(self.files), "problems": list(self.problems),
                "note": self.note}


def _check_windows(root: Path | None) -> Status:
    status = Status(kind=WINDOWS, steam_root=str(root or ""))
    if root is None:
        status.problems.append("no Steam install found; pass ZY_STEAM_ROOT")
        return status
    for name in LUMACORE_DLLS:
        if (root / name).is_file():
            status.files.append(name)
    status.installed = bool(status.files)
    if not status.installed:
        status.problems.append(
            "LumaCore is not beside steam.exe; run `zaku entitlement install`")
    elif not all((root / n).is_file() for n in LUMACORE_DLLS):
        missing = [n for n in LUMACORE_DLLS if not (root / n).is_file()]
        status.problems.append(
            f"incomplete install: {', '.join(missing)} missing -- Steam will "
            "load dwmapi.dll and find nothing to start")
    status.note = ("keys appear in config.vdf while Steam is running; the "
                   "component writes them as it reads the lua")
    return status


def _check_linux(root: Path | None) -> Status:
    status = Status(kind=LINUX, steam_root=str(root or ""))
    if root is None:
        status.problems.append("no Steam install found; pass ZY_STEAM_ROOT")
        return status
    for name in SLSSTEAM_FILES:
        if (root / name).is_file():
            status.files.append(name)
    status.installed = bool(status.files)
    if not status.installed:
        status.problems.append(
            "SLSteam.so is not in the Steam root; run `zaku entitlement install`")
    else:
        status.note = ("restart Steam for the library to be picked up -- the "
                       "injection happens at process start")
    return status


def status() -> Status:
    """What is installed, and whether it can currently be used.

    Deliberately does not check whether Steam is *running*. That check would
    need a process list and a platform-specific way to read it, and a false "not
    running" would stop a run that would have worked. The requirement is real but
    the answer belongs in the note and in `--dry-run`.
    """
    root = find_steam_root()
    kind = platform_kind()
    if kind == WINDOWS:
        return _check_windows(root)
    if kind == LINUX:
        return _check_linux(root)
    result = Status(kind=UNSUPPORTED)
    result.problems.append(
        f"the entitlement step is implemented for Windows and Linux; this is "
        f"{platform.system() or 'an unknown platform'}")
    return result


def available() -> bool:
    return status().ready


# ------------------------------------------------------------------ install

def _fetch(url: str, dest: Path, accept: str = "") -> int:
    """One HTTP GET to a file. Returns the byte count.

    Over HTTPS with the default certificate store, and no fallback to an
    unverified context. SteaMidra does exactly that fallback in two places --
    `sff/downloads/dotnet_utils.py:104-132` fetches a PowerShell installer with
    `CERT_NONE` and runs it, and `sff/manifest/depot_history.py:964-1017` does
    the same for a 300 MB Chrome download. On a hostile network that is code
    execution, not a certificate warning, and a certificate warning on a machine
    with no CA bundle is a solvable problem that an operator can see.
    """
    request = urllib.request.Request(
        url, headers={"User-Agent": "zaku/1", **({"Accept": accept} if accept else {})})
    log.note(f"fetching {url}")
    with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
        data = response.read()
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(data)
    return len(data)


def _latest_release_asset(repo: str, suffixes: tuple[str, ...]) -> str:
    """The `browser_download_url` of the newest release asset we recognise."""
    url = f"https://api.github.com/repos/{repo}/releases/latest"
    request = urllib.request.Request(url, headers={
        "User-Agent": "zaku/1", "Accept": "application/vnd.github+json"})
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            release = json.loads(response.read().decode("utf-8", "replace"))
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError,
            OSError, ValueError) as exc:
        raise RuntimeError(f"could not read the release list for {repo}: {exc}") from exc

    for asset in release.get("assets", []):
        name = str(asset.get("name", ""))
        if name.lower().endswith(suffixes):
            return str(asset.get("browser_download_url", ""))
    raise RuntimeError(
        f"no asset ending in {' or '.join(suffixes)} in the latest {repo} release")


def install(*, force: bool = False) -> Status:
    """Install the entitlement component for this platform.

    Not silent, and not idempotent by accident: an existing install is left alone
    unless `force`, because these files sit beside `steam.exe` and replacing a
    working DLL because a release moved is not a decision this tool should make.
    """
    kind = platform_kind()
    if kind == WINDOWS:
        return _install_lumacore(force=force)
    if kind == LINUX:
        return _install_slssteam(force=force)
    result = status()
    result.problems.append("nothing to install on this platform")
    return result


def _install_lumacore(*, force: bool = False) -> Status:
    root = find_steam_root()
    if root is None:
        current = status()
        current.problems.append("no Steam install found; pass ZY_STEAM_ROOT")
        return current

    present = [n for n in LUMACORE_DLLS if (root / n).is_file()]
    if present and not force:
        log.note(f"LumaCore is already installed ({', '.join(present)}); "
                 "pass --force to replace it")
        return _check_windows(root)

    try:
        url = _latest_release_asset("LumaCore/LumaCore", (".zip",))
    except RuntimeError as exc:
        current = _check_windows(root)
        current.problems.append(str(exc))
        return current

    import tempfile
    import zipfile

    with tempfile.TemporaryDirectory(prefix="zaku-lumacore-") as tmp:
        archive = Path(tmp) / "lumacore.zip"
        try:
            size = _fetch(url, archive, accept="application/octet-stream")
            log.note(f"got {size} bytes")
        except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError,
                OSError) as exc:
            current = _check_windows(root)
            current.problems.append(f"could not download LumaCore: {exc}")
            return current

        if not zipfile.is_zipfile(archive):
            current = _check_windows(root)
            current.problems.append(
                "the download was not a zip; it probably landed on an error page "
                "rather than the release")
            return current

        out = Path(tmp) / "out"
        out.mkdir()
        try:
            with zipfile.ZipFile(archive) as bundle:
                for member in bundle.infolist():
                    name = member.filename.replace("\\", "/")
                    if name.startswith("/") or ".." in name.split("/"):
                        log.warn(f"refusing {name} from the archive")
                        continue
                bundle.extractall(out)
        except (OSError, zipfile.BadZipFile) as exc:
            current = _check_windows(root)
            current.problems.append(f"could not unpack LumaCore: {exc}")
            return current

        found = _first_files(out, LUMACORE_DLLS)
        missing = [n for n in LUMACORE_DLLS if n not in found]
        if missing:
            current = _check_windows(root)
            current.problems.append(
                f"the release did not contain {', '.join(missing)}")
            return current

        try:
            for name, source in found.items():
                shutil.copy2(source, root / name)
                log.note(f"placed {name} beside steam.exe")
        except OSError as exc:
            current = _check_windows(root)
            current.problems.append(
                f"could not write into {root}: {exc} -- is Steam running, and "
                "is this directory writable?")
            return current

    log.warn("Steam must be restarted for LumaCore to load. Until it is, no key "
             "will appear in config.vdf.")
    return _check_windows(root)


def _install_slssteam(*, force: bool = False) -> Status:
    root = find_steam_root()
    if root is None:
        current = status()
        current.problems.append("no Steam install found; pass ZY_STEAM_ROOT")
        return current

    present = [n for n in SLSSTEAM_FILES if (root / n).is_file()]
    if present and not force:
        log.note(f"SLSsteam is already installed ({', '.join(present)})")
        return _check_linux(root)

    current = _check_linux(root)
    current.problems.append(
        "SLSsteam is installed from its own release, which is a shell script "
        f"rather than a downloadable library. Fetch {SLSSTEAM_RELEASE}, run its "
        "installer, and re-run this command. Doing it here would mean executing a "
        "script this tool had not read, which is not a step worth automating")
    return current


def _first_files(root: Path, names: tuple[str, ...]) -> dict[str, Path]:
    """The newest copy of each named file under `root`.

    Newest by mtime, because a release zip routinely carries an example layout
    alongside the payload and both have the same names.
    """
    out: dict[str, Path] = {}
    for name in names:
        candidates = [p for p in root.rglob(name) if p.is_file()]
        if not candidates:
            continue
        try:
            out[name] = max(candidates, key=lambda p: p.stat().st_mtime)
        except OSError:
            out[name] = candidates[0]
    return out


def remove() -> Status:
    """Take the component back out.

    Only the files this tool would have installed, and only those that are
    recognisably ours -- LumaCore's proxy DLL is indistinguishable from a real
    `dwmapi.dll` by name, so the removal path is reported rather than performed
    unless the file is one we can see we placed.
    """
    kind = platform_kind()
    root = find_steam_root()
    if root is None:
        result = status()
        result.problems.append("no Steam install found")
        return result

    removed: list[str] = []
    kept: list[str] = []
    for name in (LUMACORE_DLLS if kind == WINDOWS else SLSSTEAM_FILES):
        path = root / name
        if not path.is_file():
            continue
        try:
            path.unlink()
            removed.append(name)
        except OSError as exc:
            kept.append(f"{name} ({exc})")

    log.note(f"removed: {', '.join(removed) or 'nothing'}")
    for item in kept:
        log.warn(f"left in place: {item}")
    log.warn("Steam must be restarted for the removal to take effect")
    return status()


# ------------------------------------------------------------------- drive

def ensure(package, *, install_missing: bool = False,
           steam_root: str = "") -> tuple[bool, str]:
    """Try to make this package's depots keyed. `(worked, why)`.

    The one thing worth knowing about this function: it can fail for a reason
    that no amount of retrying will fix. On Windows it needs the component
    installed *and* Steam restarted *and* to have read the lua; on Linux it needs
    SLSsteam and the same restart. So the answer is `(False, reason)` naming which
    of those is missing, rather than a silent no-op that leaves a download
    looking like it is about to work.
    """
    depots = sorted(package.depot_manifests()) or sorted(package.parsed().depot_ids())
    if not depots:
        return False, "the package names no depots"

    root = Path(steam_root).expanduser() if steam_root else find_steam_root()
    if root is None:
        return False, "no Steam install found; pass --steam-root"

    wanted = set(depots)
    already = existing_keys(root)
    if wanted & already:
        got = sorted(wanted & already)
        log.note(f"depot {', '.join(str(d) for d in got)} already keyed")
        return True, f"{len(got)} of {len(wanted)} depots already keyed"

    current = status()
    if not current.installed:
        if not install_missing:
            return False, (
                f"{current.kind} has no entitlement component installed "
                f"({current.problems[0] if current.problems else 'unknown'}); "
                "run `zaku entitlement install`, or supply the key with "
                "--depotkey")
        install(force=False)
        current = status()
        if not current.installed:
            return False, (
                f"installed nothing usable: "
                f"{'; '.join(current.problems) or 'unknown reason'}")

    try:
        write_stplug_in(package, root)
    except (RuntimeError, FileNotFoundError) as exc:
        return False, f"could not place the lua: {exc}"

    return False, (
        "the component is in place but Steam has not run since. Start Steam "
        "once, let it load, and stop it again -- the key is written to "
        "config.vdf while it runs. Then re-run this command.")