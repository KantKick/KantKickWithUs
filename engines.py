"""Where the engines live, and whether they are actually there.

`zaku fix` drives binaries it does not build, and this module is the only place
that knows how to find them:

| engine | what it does | what must be present |
|---|---|---|
| **gbe_fork** | answers the Steamworks API in place of `steam_api.dll` | `steam_api.dll`, `steam_api64.dll`, `steam_settings/` |
| **Steamless** | removes Valve's SteamStub packing from an executable | `Steamless.CLI.exe`, `Plugins/` |
| **coldloader-proxy** | loads our loader through a system DLL the game already imports | `x86/`, `x64/`, and full forward coverage of the local `System32` |
| **coldloader** | loads the emulated *client* into the process once the proxy is there | `x86/coldloader.dll`, `x64/coldloader.dll` |

The first three are vendored under `vendor/` beside this source rather than
downloaded at run time, and the reason is worth stating because it is not
obvious. The obvious alternative is to fetch them on demand the way `tools.py`
fetches SteamCMD, and for gbe_fork that is the design SteaMidra uses. Vendoring
wins here for two reasons: a crack has to work when the network does not and when
the upstream release moves, and the vendored copy is the one whose unpack
correctness we have actually read. A tool that silently downloads a different
binary on a different day is a tool whose behaviour nobody can reproduce.

**The fourth is ours, and that is a different kind of promise.** `coldloader` is
built from `loader/coldloader.c` in this repository by `loader/build.py`, and the
vendored binaries are the output of that source. Everything else in `vendor/` is
somebody else's code; this is the one engine whose source can be read, changed
and rebuilt here, and `loader/build.py --check` re-asserts the property that
matters about it -- that it imports `kernel32` and nothing else.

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
PROXY_DIR = VENDOR / "coldloader_proxy"
LOADER_DIR = VENDOR / "loader"

# Not ours to choose: the proxy hardcodes this name and joins it against its own
# directory. See `loader_ready`.
LOADER_NAME = "coldloader.dll"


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


def proxy_dir(flag: str = "") -> Path:
    """The coldloader-proxy directory, from flag, environment, then `vendor/`."""
    given = _explicit(flag, log.env_path("ZAKU_PROXY_DIR", ""))
    return given if given is not None else PROXY_DIR


def loader_dir(flag: str = "") -> Path:
    """The coldloader directory, from flag, environment, then `vendor/`."""
    given = _explicit(flag, log.env_path("ZAKU_LOADER_DIR", ""))
    return given if given is not None else LOADER_DIR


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


def proxy_ready(directory: Path | str = "", *,
                native: Path | str | None = None) -> Missing | None:
    """`None` when the proxy pair is present, loadable and complete, else why not.

    Presence is not readiness, and for this engine the gap is bigger than it
    looks. The vendored `coldloader-proxy` is a **single combined binary** that
    exports the whole of both `winmm` and `version` -- 198 names, being 180 winmm
    exports, 17 version exports and its own `DllMain`. It is deployed under
    whichever name the target actually imports, which is why one file serves both
    roles and why nothing here may check for a file called `winmm.dll`.

    **The 32-bit build is not complete, and that is checked rather than assumed.**
    `SysWOW64/winmm.dll` exports 192 names; the proxy exports 180. The twelve it
    lacks are all WOW32 32-to-64 thunk entry points -- `mci32Message`,
    `wod32Message`, `NotifyCallbackData`, `WOW32DriverCallback` and friends --
    which the 64-bit layer calls and applications never do. A game importing
    `mciSendString` is covered; a game importing `mci32Message` would fail to
    load with a `GetProcAddress` error that names nothing useful. So coverage is
    measured against the *local* System32 copy rather than assumed from the
    upstream build, because the local copy is what the loader will resolve
    against.

    **Completeness is refused, not reported.** A proxy that loads and forwards
    everything it declares still breaks a game the moment Windows adds an export
    to `winmm.dll` that the proxy predates: the game imports it, the loader finds
    nothing, and it gets a null return from a function that has to work. That is
    silent, it happens on *this* PC after an update rather than on the build the
    proxy was measured against, and no test fixture catches it -- so it is
    `proxy_unforwarded` refusing here, per arch, at the point a deploy would ask.
    The check is against the local DLLs on purpose: "the upstream build measured
    180/180" is a statement about a moment, and this is a statement about the
    machine.

    This checks the binaries exist and are readable PEs of the right
    architecture. It cannot check what a *given game* imports -- that depends on
    the game, and `fix` measures it per-title with
    `prep.PeFile.import_functions`.

    `native` overrides the directory the coverage rule is measured against. It
    exists so a test can point the rule at a DLL that is missing something and
    watch the refusal fire; a deploy never sets it, because the whole point of
    the rule is that it reads this machine's DLL rather than a remembered answer.
    """
    path = Path(directory) if directory else proxy_dir()

    if os.name != "nt":
        # Coverage is the whole of this check, and it is measured against the
        # local System32 and SysWOW64. A host that has neither cannot answer it,
        # and "cannot answer" is not "ready" -- the same rule as
        # `steamless_runnable`, and for the same reason.
        return Missing("coldloader-proxy", str(path),
                       ("a Windows host -- forward coverage is measured "
                        "against the local System32 and SysWOW64, and this "
                        "host has neither",))

    absent: list[str] = []
    for arch in ("x86", "x64"):
        dll = path / arch / "coldloader-proxy.dll"
        if not dll.is_file():
            absent.append(f"{arch}/coldloader-proxy.dll")
    if absent:
        return Missing("coldloader-proxy", str(path), tuple(absent))

    import prep

    for arch in ("x86", "x64"):
        dll = path / arch / "coldloader-proxy.dll"
        try:
            pe = prep.PeFile.load(dll)
        except prep.PeError as exc:
            return Missing("coldloader-proxy", str(path),
                           (f"{arch}/coldloader-proxy.dll readable as a PE "
                            f"({exc})",))
        want_64 = arch == "x64"
        if pe.is_64 != want_64:
            return Missing("coldloader-proxy", str(path),
                           (f"{arch}/coldloader-proxy.dll to be "
                            f"{'64' if want_64 else '32'}-bit, but it is "
                            f"{'64' if pe.is_64 else '32'}-bit",))
        # A proxy with no exports forwards nothing, and would load happily while
        # breaking every call. The loader resolves imports by name against the
        # real DLL, so an empty or shrunken export table is the failure that
        # existence cannot see.
        names = set(pe.exports())
        if "DllMain" not in names:
            return Missing("coldloader-proxy", str(path),
                           (f"{arch}/coldloader-proxy.dll to export DllMain",))
        for real in ("winmm.dll", "version.dll"):
            if not any(n in names for n in _exports_of(real, want_64)):
                return Missing("coldloader-proxy", str(path),
                               (f"{arch}/coldloader-proxy.dll to export the "
                                f"functions of {real}",))
        unforwarded = proxy_unforwarded(path, arch, native=native)
        if unforwarded:
            return Missing("coldloader-proxy", str(path),
                           (f"{arch}: {len(unforwarded)} export(s) the local "
                            f"system DLL has and this proxy does not forward, "
                            f"so a game importing one would load and then get "
                            f"nothing: " + ", ".join(unforwarded),))
        blind = proxy_unmeasurable(path, arch, native=native)
        if blind:
            return Missing("coldloader-proxy", str(path),
                           tuple(f"{arch}: {reason}" for reason in blind))
    return None


def loader_ready(directory: Path | str = "") -> Missing | None:
    """`None` when our coldloader pair is present and fit, else what is wrong.

    Three properties, and the second and third are the ones that would not be
    obvious from the file being present:

    **It must be named `coldloader.dll`.** The proxy hardcodes
    `const DLLS: [&str; 1] = ["coldloader.dll"]` and joins it against its own
    directory. A loader called anything else is never loaded, and the failure is
    silent: the proxy logs "Failed to load library" nowhere and carries on
    forwarding winmm, so the game starts and behaves as unpatched. The name is
    part of the interface, so it is checked like one.

    **It must import `kernel32` and nothing else.** It gets loaded into somebody's
    game on a machine we do not control, and a missing `vcruntime140.dll` is a
    game that will not start for a reason that has nothing to do with the crack.
    `loader/build.py` links the CRT statically for exactly this, and this check is
    what makes that a property rather than an intention.

    **It must not export anything Steam-shaped.** The loader's whole job is to
    load the emulated *client*; the API is answered by gbe_fork, in one process
    only. An export named `Steam*` or `ISteam*` here would mean two emulators
    answering the same calls, which is the conflict C15 exists to avoid -- so it
    is refused at the door rather than discovered in a game.

    No export table at all is expected and fine: the proxy `LoadLibrary`s this and
    calls nothing, so `DllMain` side effects are the entire contract.
    """
    path = Path(directory) if directory else loader_dir()

    absent: list[str] = []
    for arch in ("x86", "x64"):
        dll = path / arch / LOADER_NAME
        if not dll.is_file():
            absent.append(f"{arch}/{LOADER_NAME}")
    if absent:
        return Missing("coldloader", str(path), tuple(absent))

    # A file of the right build under the wrong name is the silent case above, so
    # it is worth reporting even when the right name is also present.
    strays = [str(p.relative_to(path)) for p in sorted(path.glob("*/*.dll"))
              if p.name != LOADER_NAME]
    if strays:
        return Missing("coldloader", str(path),
                       (f"only {LOADER_NAME} may be in {path} -- the proxy "
                        f"loads that name and nothing else; also present: "
                        + ", ".join(strays),))

    import prep

    for arch in ("x86", "x64"):
        dll = path / arch / LOADER_NAME
        try:
            pe = prep.PeFile.load(dll)
        except prep.PeError as exc:
            return Missing("coldloader", str(path),
                           (f"{arch}/{LOADER_NAME} readable as a PE ({exc})",))
        want_64 = arch == "x64"
        if pe.is_64 != want_64:
            return Missing("coldloader", str(path),
                           (f"{arch}/{LOADER_NAME} to be "
                            f"{'64' if want_64 else '32'}-bit, but it is "
                            f"{'64' if pe.is_64 else '32'}-bit",))
        external = [d for d in pe.imports() if d != "kernel32.dll"]
        if external:
            return Missing("coldloader", str(path),
                           (f"{arch}/{LOADER_NAME} to import kernel32 and "
                            f"nothing else, but it imports "
                            f"{', '.join(external)}",))
        steamish = [n for n in pe.exports()
                    if n.lower().lstrip("i").startswith("steam")]
        if steamish:
            return Missing("coldloader", str(path),
                           (f"{arch}/{LOADER_NAME} to export nothing "
                            f"Steam-shaped -- the API is answered by gbe_fork, "
                            f"in one process only; found "
                            f"{', '.join(steamish)}",))
    return None


_EXPORT_CACHE: dict[tuple[str, int, int], frozenset[str]] = {}


def _exports_cached(path: Path) -> frozenset[str]:
    """`prep`'s export table for `path`, cached on identity, mtime and size.

    Coverage reads four System32 PEs per readiness check, and readiness is
    consulted once per title per run -- so without this, a `--all-under` sweep
    over a library pays for the same two DLLs once per game. Windows replaces
    those DLLs in place, which is exactly the case where a stale cache would
    matter, so the key carries mtime and size rather than the path alone: a
    replaced `winmm.dll` is a different key and is re-read. That is the only
    correctness question here, and it is the one the guard exists to answer.

    Not cached across processes, deliberately: a long-lived cache that outlives
    the file it describes is the failure mode, and an in-process one cannot.
    """
    import prep

    stat = Path(path).stat()
    key = (str(path), stat.st_mtime_ns, stat.st_size)
    cached = _EXPORT_CACHE.get(key)
    if cached is None:
        cached = frozenset(prep.PeFile.load(Path(path)).exports())
        _EXPORT_CACHE[key] = cached
    return cached


def proxy_gaps(directory: Path | str = "", arch: str = "x86",
               *, system: Path | str | None = None) -> list[str]:
    """Every function the arch's own system DLL exports that the proxy does not.

    Unclassified, and the answer is expected to be non-empty for 32-bit `winmm`
    -- see `proxy_ready`. Exposing it rather than only asserting on it is the
    point: the set is WOW32 thunk entry points today, and a future proxy build
    that also lost a real one would be visible as a *different* name rather than
    hidden inside an unchanged count.

    For the answer that decides whether a deploy is allowed, ask
    `proxy_unforwarded`. Entries beginning `# ` are not gaps: they are the
    reasons coverage could not be measured at all.
    """
    gaps, problems = _measure(directory, arch, basis="view", system=system)
    return gaps + problems


def proxy_unforwarded(directory: Path | str = "", arch: str = "x86", *,
                      native: Path | str | None = None) -> list[str]:
    """Exports of the native system DLL that this proxy does not forward.

    **The rule is one sentence: the proxy must forward everything
    `System32/<dll>` exports, for both architectures.** Nothing else decides
    whether a deploy is allowed.

    It is stated against the 64-bit DLL rather than the arch's own view because
    that is the set a game can actually *use*. The 32-bit view of `winmm.dll`
    exports 192 names to System32's 180, and the extra twelve are WOW64 thunk
    entry points -- `mci32Message`, `WOW32DriverCallback` and friends -- which the
    64-bit layer calls and applications never do. Measured here: all twelve are
    in `SysWOW64/winmm.dll` and absent from `System32/winmm.dll`, and all 180
    native exports are forwarded.

    So the check needs no list of thunk names, which matters because a hardcoded
    list would be the worse answer twice: it pins today's Windows build, and it
    keeps passing if a proxy build loses `mciSendString` while still lacking all
    twelve. This survives an update in both directions -- a new application
    export lands in System32 and is refused; a new thunk lands only in SysWOW64,
    is still allowed, and shows up in `proxy_gaps`.

    Empty means *measured and complete*. It does not mean *could not tell*: that
    answer is `proxy_unmeasurable`, and they are separate on purpose, because an
    empty list is exactly what a broken measurement also returns.
    """
    gaps, _ = _measure(directory, arch, basis="native", native=native)
    return gaps


def proxy_unmeasurable(directory: Path | str = "", arch: str = "x86", *,
                       native: Path | str | None = None) -> list[str]:
    """Why coverage could not be measured for `arch`, or `[]` if it could."""
    _, problems = _measure(directory, arch, basis="native", native=native)
    return problems


def _measure(directory: Path | str, arch: str, *,
             basis: str = "native",
             system: Path | str | None = None,
             native: Path | str | None = None) -> tuple[list[str], list[str]]:
    """Compare the proxy's exports with the local DLLs: `(gaps, problems)`.

    One reader for both public answers, so they cannot drift apart: a name
    reported as unforwarded is a name `proxy_gaps` also reports, and a `# `
    problem is the reason the answer is empty rather than a gap.

    `basis` picks which local DLL is the reference -- the arch's own view for the
    raw measurement, the native 64-bit one for the rule. Split out as a parameter
    rather than a flag on the caller because the two answers are asked about
    *different files*, and a flag would let a caller pass the 32-bit directory
    where the rule needs the 64-bit one without anything noticing.

    Two lists because the empty case is ambiguous otherwise: "nothing is missing"
    and "the DLL was not there to compare against" both come back empty, and only
    one of them is a licence to deploy.
    """
    import prep

    root = Path(directory) if directory else proxy_dir()
    if basis == "native":
        source = Path(native) if native else _system_dir("x64")
    else:
        source = Path(system) if system else _system_dir(arch)

    def exports(path: Path) -> frozenset[str]:
        try:
            return _exports_cached(path)
        except prep.PeError as exc:
            raise _Unreadable(str(path), exc) from exc

    gaps: list[str] = []
    problems: list[str] = []
    try:
        have = exports(root / arch / "coldloader-proxy.dll")
    except _Unreadable as exc:
        return [], [f"# the {arch} proxy is unreadable ({exc})"]
    for real in ("winmm.dll", "version.dll"):
        local = source / real
        if not local.is_file():
            problems.append(f"# {real} is not present at {local}")
            continue
        try:
            gaps.extend(sorted(exports(local) - have))
        except _Unreadable as exc:
            problems.append(f"# {exc}")
    return gaps, problems


class _Unreadable(Exception):
    """A PE `prep` would not read, carried with the path that named it."""



def _system_dir(arch: str) -> Path:
    """Where the real System32 / SysWOW64 DLLs are on this Windows host.

    From `%SystemRoot%`, not from the interpreter: `sys._base_executable` is the
    *Python* install, and `sys.prefix` its site-packages. Both were wrong answers
    here and both pointed at a directory with no `winmm.dll` in it, which turned
    "12 exports are missing" into "winmm.dll is not present at all" -- a much
    worse answer, because it reports the wrong problem.
    """
    root = Path(os.environ.get("SystemRoot") or r"C:\Windows")
    return root / "System32" if arch == "x64" else root / "SysWOW64"


def _exports_of(dll: str, want_64: bool) -> list[str]:
    """A couple of names known to be in `dll`, used only to spot an empty table."""
    return _PROXY_MARKERS.get((dll, want_64), [])


# The markers are the least exotic exports of each real DLL: if the proxy has
# these it almost certainly has the rest, and if it has none of them the export
# table is empty or the binary is not a proxy at all. Checking the *local* copy's
# full set is `proxy_gaps`' job, not a readiness check's -- doing it on every
# `zaku fix` would mean reading two System32 PEs per title per run.
_PROXY_MARKERS = {
    ("winmm.dll", True): ("timeGetTime", "mciSendStringA"),
    ("winmm.dll", False): ("timeGetTime", "mciSendStringA"),
    ("version.dll", True): ("GetFileVersionInfoA", "VerQueryValueA"),
    ("version.dll", False): ("GetFileVersionInfoA", "VerQueryValueA"),
}


def describe() -> list[str]:
    """One line per engine, for `zaku fix --engines` and for error messages."""
    out = []
    for name, directory, check in (
            ("steamless", steamless_dir(), steamless_ready),
            ("gbe_fork", gbe_dir(), gbe_ready),
            # Listed because it is vendored and loadable now, not because
            # anything deploys it yet. A line saying `ok` for a component the
            # patcher cannot use is worse than no line, so it goes in with the
            # others and the deployment decision stays in `fix`.
            ("proxy", proxy_dir(), proxy_ready),
            # Ours, built from `loader/coldloader.c`. Listed because it is
            # vendored and checked now, and for the same reason as the proxy
            # above: it is not deployed by anything yet, and a line saying `ok`
            # for a component the patcher cannot use is worse than no line.
            ("loader", loader_dir(), loader_ready)):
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