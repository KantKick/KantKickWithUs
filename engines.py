"""Where the two third-party engines live, and whether they are actually there.

`zaku fix` drives two binaries it does not build and this module is the only
place that knows how to find them:

| engine | what it does | what must be present |
|---|---|---|
| **gbe_fork** | answers the Steamworks API in place of `steam_api.dll` | `steam_api.dll`, `steam_api64.dll`, `steam_settings/` |
| **Steamless** | removes Valve's SteamStub packing from an executable | `Steamless.CLI.exe`, `Plugins/` |

Both are vendored under `vendor/` beside this source rather than downloaded at
run time, and the reason is worth stating because it is not obvious. The obvious
alternative is to fetch them on demand the way `tools.py` fetches SteamCMD, and
for gbe_fork that is the design SteaMidra uses. Vendoring wins here for two
reasons: a crack has to work when the network does not and when the upstream
release moves, and the vendored copy is the one whose unpack correctness we have
actually read. A tool that silently downloads a different binary on a different
day is a tool whose behaviour nobody can reproduce.

**Resolution order, most explicit first:** the CLI flag, then the environment
variable, then `vendor/`. The environment variable is the escape hatch for a
checkout that keeps its binaries elsewhere, which is the normal arrangement for
anyone who already has these on disk.

**A missing engine is reported as a missing engine.** Every check here names the
file it wanted and the three places it looked, because "preparing to patch"
followed by an unhelpful failure twenty seconds later is the worse outcome.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

import log

# `vendor/` sits beside this module, so a checkout is self-contained.
VENDOR = Path(__file__).resolve().parent / "vendor"

STEAMLESS_DIR = VENDOR / "steamless"
GBE_DIR = VENDOR / "gbe_fork"


@dataclass
class Missing:
    """One engine that is not usable, and why."""

    name: str
    directory: str
    wanted: tuple[str, ...]

    def explain(self) -> str:
        lines = [
            f"{self.name}: not usable at {self.directory}",
            f"  missing {', '.join(self.wanted)}",
        ]
        return "\n".join(lines)


def _explicit(*candidates: Path | str | None) -> Path | None:
    """The first candidate that was actually *given*, or None.

    Kept separate from the default below because an explicit override must be
    honoured even when it is wrong. Falling back to `vendor/` when `--gbe-dir`
    points somewhere that does not exist would be the most dangerous kind of
    quiet: the crack would be built from a different engine than the one
    asked for, and nothing would say so. A wrong path has to be *reported* as a
    wrong path, and `Missing` names it.
    """
    for candidate in candidates:
        if candidate:
            return Path(candidate).expanduser()
    return None


def steamless_dir(flag: str = "") -> Path:
    """The Steamless directory, from flag, environment, then `vendor/`."""
    given = _explicit(flag, log.env_path("ZAKU_STEAMLESS_DIR", ""))
    return given if given is not None else STEAMLESS_DIR


def gbe_dir(flag: str = "") -> Path:
    """The gbe_fork directory, from flag, environment, then `vendor/`."""
    given = _explicit(flag, log.env_path("ZAKU_GBE_DIR", ""))
    return given if given is not None else GBE_DIR


def steamless_ready(directory: Path | str = "") -> Missing | None:
    """`None` when Steamless can actually be run, else what is absent.

    Presence is not readiness. Steamless.CLI.exe is a .NET Framework 4.5.2
    executable, and on a machine without that runtime it is a file that exists
    and cannot start -- so this asks it for `--help` and looks for its banner
    rather than trusting `is_file()`. The banner, not the exit code: `--help`
    exits 1 on success, the same code it would use for a real failure, which is
    precisely the kind of exit code that cannot be read as an answer.

    This is the same rule `tools.py` already applies to DepotDownloader -- "`locate()`
    succeeding does not mean steamcmd is ready" -- for the same reason.
    """
    path = Path(directory) if directory else steamless_dir()
    cli = path / "Steamless.CLI.exe"
    if not cli.is_file():
        return Missing("Steamless", str(path), ("Steamless.CLI.exe",))
    if not (path / "Plugins").is_dir():
        return Missing("Steamless", str(path), ("Plugins",))
    return steamless_runnable(cli)


def steamless_runnable(cli: Path | str) -> Missing | None:
    """`None` when the CLI starts and prints its banner."""
    import subprocess
    import sys

    exe = Path(cli)
    if not hasattr(sys, "win32") and os.name != "nt":
        # The vendored CLI is a Windows PE. Saying so is better than letting the
        # exec fail with an opaque "not a valid Win32 application" from a depth
        # of the subprocess module.
        return Missing("Steamless", str(exe.parent),
                       ("a Windows build -- Steamless.CLI.exe is a Windows "
                        "executable and this host is not Windows",))

    flag = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    try:
        done = subprocess.run([str(exe), "--help"], capture_output=True,
                              text=True, timeout=30, creationflags=flag)
    except (OSError, subprocess.SubprocessError) as exc:
        return Missing("Steamless", str(exe.parent),
                       (f"a CLI that starts ({type(exc).__name__}: {exc})",))
    banner = f"{done.stdout or ''}{done.stderr or ''}"
    if "Steamless" not in banner:
        return Missing("Steamless", str(exe.parent),
                       (f"a CLI that prints its banner (got {banner.strip()[:80]!r}, "
                        f"exit {done.returncode})",))
    return None


def gbe_ready(directory: Path | str = "") -> Missing | None:
    """`None` when gbe_fork is complete, else what is absent.

    Both `steam_api.dll` and `steam_api64.dll` are required even though any one
    game needs exactly one of them. Checking only for the one in use would mean
    the 32-bit and 64-bit branches of the applier were each first exercised on
    the title most likely to be wrong about which it wants, and a broken
    vendored copy would look fine until the day a 64-bit title arrived.

    The DLLs are also asked to *prove* they export `SteamAPI_Init`, rather than
    merely to be there. A DLL of the right name and the wrong content is the
    failure a size or existence check cannot see, and it is the whole of what the
    applier depends on.
    """
    path = Path(directory) if directory else gbe_dir()
    absent = tuple(w for w in ("steam_settings",) if not (path / w).exists())
    if absent:
        return Missing("gbe_fork", str(path), absent)

    import prep

    for name in ("steam_api.dll", "steam_api64.dll"):
        dll = path / name
        if not dll.is_file():
            return Missing("gbe_fork", str(path), (name,))
        try:
            names = prep.PeFile.load(dll).exports()
        except prep.PeError as exc:
            return Missing("gbe_fork", str(path), (f"{name} readable as a PE ({exc})",))
        if "SteamAPI_Init" not in names:
            return Missing("gbe_fork", str(path),
                           (f"{name} to export SteamAPI_Init",))
    return None


def describe() -> list[str]:
    """One line per engine, for `zaku fix --engines` and for error messages."""
    out = []
    for name, directory, check in (
            ("steamless", steamless_dir(), steamless_ready),
            ("gbe_fork", gbe_dir(), gbe_ready)):
        problem = check(directory)
        mark = "ok" if problem is None else "INCOMPLETE"
        size = _tree_bytes(directory) if directory.is_dir() else 0
        line = f"{name:<10} {mark:<11} {directory}  ({_human(size)})"
        if problem is not None:
            line += f"  -- {', '.join(problem.wanted)}"
        out.append(line)
    return out


def _tree_bytes(root: Path) -> int:
    total = 0
    for path in root.rglob("*"):
        try:
            if path.is_file():
                total += path.stat().st_size
        except OSError:
            continue
    return total


def _human(count: int) -> str:
    if count >= 1 << 20:
        return f"{count / (1 << 20):.1f} MiB"
    if count >= 1 << 10:
        return f"{count / (1 << 10):.1f} KiB"
    return f"{count} B"