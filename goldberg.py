"""Putting gbe_fork in a game: the Steamworks API answered locally.

A game that imports `steam_api.dll` will not start without something answering
it. This module puts gbe_fork's copy of that DLL in place and writes the
`steam_settings/` directory that tells it what to report. That is the whole
job, and it is the ordinary case -- most Steam titles are unpacked and merely
need the API answered.

    python goldberg.py "<game dir>"          # apply
    python goldberg.py "<game dir>" --restore

**What gets deployed** is the DLL for the bitness the game actually ships, plus
a `steam_settings/` seeded from the vendored template, plus
`steam_interfaces.txt` regenerated from the game's own original DLL.

**The original DLL is kept as `<name>.bak`, written once and never
overwritten.** Two runs must produce the same result, and a second run that
copied the backup over the top would be one `zaku fix` away from a game that no
longer has a Steam API at all.
"""

from __future__ import annotations

import os
import re
import shutil
import time
from pathlib import Path

import engines
import fixjournal
import log
import prep
import safepath

BACKUP_SUFFIX = ".zaku.bak"

# Interface version strings, for steam_interfaces.txt. Read out of the DLLs
# rather than hard-coded per title, because the number of them varies and a
# title that asks for an interface the file does not mention gets a null pointer
# inside the emulator instead of an answer.
_INTERFACE_NAMES = (
    b"SteamClient", b"SteamGameServer", b"SteamGameServerStats", b"SteamUser",
    b"SteamFriends", b"SteamUtils", b"SteamMatchMaking",
    b"SteamMatchMakingServers", b"SteamUserStats", b"SteamApps",
    b"SteamNetworking", b"SteamRemoteStorage", b"SteamScreenshots",
    b"SteamHTTP", b"SteamController", b"SteamUGC", b"SteamAppList",
    b"SteamMusic", b"SteamMusicRemote", b"SteamHTMLSurface",
    b"SteamInventory", b"SteamVideo", b"SteamParentalSettings",
    b"SteamInput", b"SteamParties", b"SteamRemotePlay",
    b"SteamNetworkingMessages", b"SteamNetworkingSockets",
    b"SteamNetworkingUtils", b"SteamGameSearch", b"SteamTimeline",
)

INTERFACE_REGEX = re.compile(rb"((?:" + b"|".join(_INTERFACE_NAMES) + rb")\d{3})")

# Copied out of the vendored steam_settings/ because they contain nothing
# app-specific. Everything else in that directory is either an example or
# belongs to another game -- see the comment in apply().
GENERIC_CONFIG_FILES = ("configs.main.ini",)

GENERIC_ASSET_DIRS = ("controller", "sounds", "fonts")

# Written from the app id rather than copied. `[app::dlcs]` is populated from
# whatever the caller knows about the title; an empty section is correct for a
# game with no DLC, which is the common case and is a truthful answer rather
# than a missing one.
APP_CONFIG = """\
; Written by zaku fix. Goldberg's per-application settings.
[app::general]
is_beta_branch = 0
branch_name = public

[app::dlcs]
unlock_all = 0

[app::controller]
steam_input = 0
type = XBOX360

[app::cloud_save::general]
create_default_dir = 0
create_specific_dirs = 0
"""


class Result:
    """What an apply or a restore did. Carries the exit code the CLI returns."""

    def __init__(self, ok: bool, message: str, *, changed: list[str] | None = None):
        self.ok = ok
        self.message = message
        self.changed = changed or []

    def __bool__(self) -> bool:
        return self.ok

    def __str__(self) -> str:
        return self.message


def _retry_copy(src: Path | str, target: Path | str, description: str = "file",
                attempts: int = 4, root: Path | str = "") -> None:
    """`shutil.copy2`, retried through the file lock a running game holds.

    Windows refuses to write over a mapped image with `[WinError 32]`, and the
    overwhelmingly common reason is that the operator has the game open. Four
    tries over ~1.8s covers a game that is still closing; past that the failure
    is real and the message names the file rather than raising a bare errno.

    `root` is the game directory, and when given the destination is checked
    against it before the first attempt rather than after the last failure --
    there is no point retrying a write that was never allowed.
    """
    if root:
        safepath.require(root, target, what=description)
    delays = (0.1, 0.2, 0.5, 1.0)
    for attempt in range(attempts):
        try:
            shutil.copy2(src, target)
            return
        except (OSError, PermissionError) as exc:
            if attempt == attempts - 1:
                raise OSError(
                    f"could not write {target} ({description}): {exc}. If the "
                    f"game is running, close it and run this again."
                ) from exc
            time.sleep(delays[min(attempt, len(delays) - 1)])


def scan_interfaces(dll: Path | str) -> list[str]:
    """Interface names in a `steam_api` DLL: `SteamUser021`, `SteamUtils009`...

    Read from the DLL rather than supplied by us, because the game's own copy is
    the authoritative statement of what it will ask for.
    """
    try:
        data = Path(dll).read_bytes()
    except OSError as exc:
        log.warn(f"could not read {dll} to scan interfaces: {exc}")
        return []
    return sorted({m.group(1).decode("ascii", "replace")
                   for m in INTERFACE_REGEX.finditer(data)})


def api_dlls(game_dir: Path | str) -> list[Path]:
    """Every `steam_api*.dll` belonging to this game, in a stable order.

    **Containment is structural, not detector-derived.** Two rules, and the first
    one is the one that matters:

    - If the directory named **holds an executable directly**, it is one game, and
      the search descends into it while pruning any subdirectory that also holds
      an executable -- the shape a nested game has. `gamedirs.under` already
      claims directories exactly that way, for the same reason, so the two cannot
      disagree about what counts as a separate game.
    - If it **holds no executable directly**, it is a library, and nothing below
      it is searched at all.

    The second rule is what stops ``zaku fix C:\\Games`` writing into every game in
    the library, and it is unchanged from before. Dropping it is what the
    regression guards caught when this was first written: a temp directory holding
    several games, one of which had no executable in it, was descended into and
    patched.

    Depth is bounded by pruning rather than by a number, so there is no arbitrary
    limit to be wrong about.

    `rglob` returns directory-traversal order, which is not stable across
    platforms; sorting means a run's log reads the same way twice, and means the
    journal's order is reproducible.

    Delegates to `prep.steam_dlls`. The walk used to live here alone, which meant
    detection and deployment each had a copy: `prep` could conclude a Unity title
    had no Steamworks API in it while this found the DLL, and the one that says
    "nothing needed" is the one the operator believes.
    """
    return prep.steam_dlls(game_dir, prep.API_DLLS)


def appid_of(game_dir: Path | str) -> int:
    """The app id the game itself declares, or 0.

    Read from the game's own `steam_appid.txt` rather than only passed in,
    because the file is what the emulator will read and a caller-supplied id that
    disagrees with it is a bug that shows up as the wrong game reporting the wrong
    achievements. `apply` reconciles the two and refuses the disagreement rather
    than writing over the game's.
    """
    try:
        raw = (Path(game_dir) / "steam_appid.txt").read_text(
            encoding="utf-8", errors="replace").strip()
        return int(raw)
    except (OSError, ValueError):
        return 0


def read_journal(game_dir: Path | str) -> dict:
    """The journal for a game, or an empty one. Never raises.

    Kept as a name here because `zaku_check` and callers read it; the journal
    itself is shared with `steamless_unpack` and lives in `fixjournal`.
    """
    return fixjournal.read(game_dir)


def apply(game_dir: Path | str, *, gbe: Path | str = "", appid: int = 0,
          emit=log.note) -> Result:
    """Put gbe_fork in `game_dir`. Idempotent.

    A write outside the game directory comes back as a refusal carrying the
    sentence `safepath` wrote, not a traceback. The check raises from a few frames
    down so no call site can forget it; this is where that becomes something a
    caller can read and act on.
    """
    try:
        return _apply(game_dir, gbe=gbe, appid=appid, emit=emit)
    except safepath.Outside as exc:
        return Result(False, str(exc))


def _seed_settings(root: Path, source: Path, appid: int, emit,
                   created: list[str], journal_root: Path | None = None) -> Path:
    """Create and fill `steam_settings/`, and settle the app id. Returns it.

    Shared by both deployments, and it has to be shared rather than copied: the
    two differ in *which DLL* reaches the game, and are identical in what the
    emulator reads once it is there. A second copy of this block would be a second
    copy of the `1337` allowlist decision below, which is the single most
    important judgement in this module.

    `created` is the caller's list of paths we brought into existence; everything
    written here is appended to it so one journal covers both deployments.

    **`journal_root` is not always `root`.** `root` is where the emulator's
    configuration goes, which is the *executable's* directory, and the proxy
    deployment is per-directory -- so it is `bin/`, or
    `Massage/Binaries/Win64/`, not the game. The journal, on the other hand, is
    one file at the game root and every entry in it is resolved against that root
    by `restore`. Recording `steam_settings/steam_appid.txt` here therefore names
    a path at the game root that was never written, and says nothing at all about
    the file that was: `--restore` deletes the three DLLs it does know about,
    reports success, and leaves forty files and a live `steam_settings/` behind
    in `bin/`. That is not a hypothetical -- it is what both of the games this was
    written for did. The same note is at the DLL swap, which had the identical
    bug and the identical fix; this block is shared by two deployments and only
    one of them passed its directory in.
    """
    home = journal_root or root
    settings = root / "steam_settings"
    if not settings.is_dir():
        safepath.makedirs(root, settings)
        created.append(_relative(settings, home))

    # Seed from the vendored template -- but only the parts that are genuinely
    # generic, and this is the single most important judgement in this module.
    #
    # The vendored steam_settings/ is gbe_fork's *example* directory, not a
    # neutral starting point, and copying it wholesale produces a crack that
    # looks right and behaves wrongly. What is actually in there:
    #
    #   steam_appid.txt          "1337"  -- a placeholder app id
    #   depots.txt               Steam's own shared depots, unrelated to you
    #   installed_app_ids.txt    a readme telling you to edit it
    #   configs.app.ini          [app::dlcs] 1234=DLCNAME, 56789=example
    #                            [app::paths] 1337=, 556760=../DLCRoot0
    #                            [app::cloud_save] publisher_name/some_game
    #   achievements.json        69 KB belonging to The Dishwasher
    #
    # A wrong `steam_appid.txt` under steam_settings/ outranks the one at the
    # game root, so copying it would make the game report itself as app 1337 and
    # break every appid-dependent call while the crack otherwise looked fine.
    # `configs.app.ini` would report DLCs that do not exist and point cloud saves
    # at `publisher_name/some_game`, scattering save files outside the game.
    #
    # So: an explicit allowlist of files with no app-specific content, and the
    # rest written by us from what we actually know.
    seeded = 0
    template = source / "steam_settings"
    for name in GENERIC_CONFIG_FILES:
        item = template / name
        destination = settings / name
        if not item.is_file() or destination.exists():
            continue
        safepath.copy(item, root, destination)
        created.append(_relative(destination, home))
        seeded += 1
    for name in GENERIC_ASSET_DIRS:
        item = template / name
        if not item.is_dir() or (settings / name).is_dir():
            continue
        safepath.tree(item, root, settings / name)
        # The directory, not its files: it is ours whole -- the guard above skips
        # any that already exists -- and one entry removes the tree. Recording
        # every glyph and font individually would be 40 journal entries that all
        # say the same thing.
        created.append(_relative(settings / name, home))
        seeded += 1
    if seeded:
        emit(f"seeded {seeded} generic file(s)/dir(s) from the vendored template")

    # The per-app config, written rather than copied, for the reason the seed
    # list explains. `steam_appid.txt` at the game root is deliberately left
    # alone: the depot ships it, and Goldberg falls back to it when
    # steam_settings/steam_appid.txt is absent.
    app_config = settings / "configs.app.ini"
    if not app_config.exists():
        safepath.write_text(root, app_config, APP_CONFIG)
        created.append(_relative(app_config, home))

    # The app id, in the three states it can be in. Only the middle one is new,
    # and it is new because the first is a property of the *depot*, not of the
    # format: DRAMAtical ships a 7-byte `steam_appid.txt` and 1481081 is
    # SHA-1-verified against it, Dressmaker ships none, and until this a game
    # with none ran the emulator as appid 0 with nothing said. Achievements,
    # cloud and DLC all need it; most other calls do not, so the deployment is
    # still worth doing and the answer is to say so rather than to refuse.
    declared = appid_of(root)
    supplied = int(appid or 0)
    if declared and supplied and declared != supplied:
        # A disagreement is the caller's mistake and the game's file is right:
        # it is what the emulator reads, and 1481081 is verified against it.
        emit(f"  ! asked for appid {supplied} but the game declares {declared}; "
             f"the game's own file wins and nothing was written")
    elif declared:
        emit(f"game declares appid {declared} in steam_appid.txt")
    elif supplied:
        target = settings / "steam_appid.txt"
        safepath.write_text(root, target, f"{supplied}\n")
        created.append(_relative(target, home))
        emit(f"wrote steam_settings/steam_appid.txt = {supplied} "
             f"(the game shipped none of its own)")
    else:
        emit("  ! no steam_appid.txt in the game and none was supplied, so the "
             "emulator runs as appid 0: achievements, cloud saves and DLC will "
             "not work. Pass --appid, or use download-and-patch in one step so "
             "the package's appid carries across.")
    return settings


def _apply(game_dir: Path | str, *, gbe: Path | str = "", appid: int = 0,
           emit=log.note) -> Result:
    """Put gbe_fork in `game_dir`. Idempotent.

    `appid` is what the caller already knows about the title -- from the lua
    package that downloaded it, or `--appid`. It is only used when the game
    declares none itself; see the write below.

    `emit` takes a message because the caller may want them in the run log as
    well as on the terminal, and a crack that prints to stdout is a crack whose
    history nobody can read afterwards.

    Every write below goes through `safepath`, which raises `safepath.Outside`
    rather than writing somewhere else. `apply` catches it; this does not, so a
    refusal raised here cannot be mistaken for a partial success.
    """
    root = Path(game_dir)
    if not root.is_dir():
        return Result(False, f"{root} is not a directory")

    source = Path(gbe) if gbe else engines.gbe_dir()
    problem = engines.gbe_ready(source)
    if problem is not None:
        return Result(False, problem.explain())

    targets = api_dlls(root)
    if not targets:
        # Say *why* there is nothing to do, because "nothing to do" and "the
        # wrong tool for this game" look identical from outside and only one of
        # them is true. A game that links `steamclient.dll` needs something
        # answered just as much as one that links `steam_api.dll`, but the fix is
        # a different shape -- the client DLL plus a loader beside it -- and this
        # module only performs the DLL swap.
        try:
            # `prep` is imported at module level now. This block only reads it, and
            # detection must never be the thing that stops a patch -- so it stays a
            # refusal in the exception's own terms rather than a crash.
            clients = [d for entry in prep.scan(root).needs_client
                       for d in entry.client_dlls]
        except Exception as exc:  # noqa: BLE001 - never fail on a nicer message
            clients = []
            log.warn(f"could not check for a steamclient import: {exc}")
        if clients:
            return Result(False,
                          f"{root} imports {', '.join(sorted(set(clients)))}, "
                          f"which needs the emulated steamclient plus a loader. "
                          f"That is a different deployment from the steam_api "
                          f"DLL swap this module performs, and this tool does "
                          f"not implement it.")
        return Result(False,
                      f"no steam_api.dll or steam_api64.dll in {root}, so there "
                      f"is no Steamworks API here to answer")

    journal = read_journal(root)
    created: list[str] = list(journal.get("created") or [])

    # **One `steam_settings/` per directory that holds a DLL being replaced, and
    # it goes in that directory rather than at the game root.**
    #
    # `api_dlls` finds a game's Steamworks DLLs *at any depth* -- that is what a
    # Unity plugin is -- and this swaps every one it finds. But gbe_fork reads
    # `steam_settings/` and `steam_appid.txt` from **its own directory**, the way a
    # DLL finds anything, so a swapped DLL in a subdirectory was being given an
    # emulator with no configuration beside it: the game loads it, the emulator
    # finds no `steam_settings`, and runs as appid 0 with achievements, cloud and
    # DLC all silently off.
    #
    # **Measured on Higurashi app 410890, where it is not theoretical.**
    # `HigurashiEp02.exe` imports no Steam API at all and does not contain the
    # string "steam_api"; it `LoadLibrary`s a plugin out of `HigurashiEp02_Data\
    # Plugins\`, and `HigurashiEp02_Data\Plugins\CSteamworks.dll` -- which Valve
    # ships in both copies -- imports `steam_api.dll` directly. A PE's imports
    # resolve through its own directory first, so the DLL that actually loads is
    # the one in `Plugins\`, and that is the one that needs the settings beside it.
    # The published patch of this title ships `steam_settings/` and
    # `steam_appid.txt` at *both* levels for exactly this reason.
    #
    # `_seed_settings`'s `journal_root` parameter already exists for this shape --
    # it was added because the proxy deployment is per-directory -- so this is the
    # swap path finally passing it what the proxy path was already passing.
    settings_dirs: list[Path] = []
    for directory in dict.fromkeys(target.parent for target in targets):
        settings_dirs.append(_seed_settings(directory, source, appid, emit,
                                            created, journal_root=root))

    # The interfaces file is regenerated from the game's own DLL every run, and
    # before the DLL is replaced -- scanning the copy we are about to overwrite
    # would describe gbe_fork's interfaces rather than the game's. **Into every
    # settings directory**, because each holds a copy of the emulator that will
    # read it, and only the copy in the same directory as a DLL is the one that
    # will be asked.
    #
    # **And from the backup where there is one, which is the second half of the
    # same rule.** "Before the DLL is replaced" only holds on the first run. A
    # second `zaku fix` finds the target already replaced, scans *that*, and
    # writes the emulator's own interface list into the file that is supposed to
    # describe the game -- 212 interfaces where the game's own DLL declares nine.
    # The `.zaku.bak` beside it is Valve's, untouched, so it is the right thing to
    # read. Found by running the tool twice on app 410890, where the first run
    # wrote 9 and the second wrote 212.
    interfaces: list[str] = []
    for target in targets:
        # What is *in* the target, or what was: a run that has already replaced it
        # must still describe the game rather than the emulator it just deployed.
        original = target.with_name(target.name + BACKUP_SUFFIX)
        scanned = original if original.is_file() else target
        interfaces = scan_interfaces(scanned)
        if not interfaces:
            continue
        for settings in settings_dirs:
            if settings.parent != target.parent:
                continue
            safepath.write_text(root, settings / "steam_interfaces.txt",
                                "\n".join(interfaces) + "\n")
            created.append(_relative(settings / "steam_interfaces.txt", root))
        emit(f"steam_interfaces.txt: {len(interfaces)} interface(s) "
             f"read from {scanned.name}"
             + (" (the game's own, from the backup)"
                if scanned is not original else ""))
        break

    done: list[str] = []
    swapped: list[Path] = []
    for target in targets:
        bitness = "64" if target.name.lower() == "steam_api64.dll" else "32"
        donor = source / target.name
        if not donor.is_file():
            emit(f"skipped {target.name}: gbe_fork has no {bitness}-bit build "
                 f"of it at {donor}")
            continue
        backup = target.with_name(target.name + BACKUP_SUFFIX)
        if backup.exists():
            emit(f"backup already present for {target.name}, keeping it")
        else:
            _retry_copy(target, backup, f"backup of {target.name}", root=root)
            # The *backup* is what we created. Recording the target instead is
            # what made a restore delete the file it had just put back, which is
            # the sort of thing a round-trip finds in one second and a reading
            # misses for ever.
            created.append(_relative(backup, root))
            emit(f"backed up {target.name} -> {backup.name}")
        _retry_copy(donor, target, f"replacement of {target.name}", root=root)
        done.append(target.name)
        swapped.append(target)

    if not done:
        return Result(False, "nothing was replaced")

    fixjournal.record(root, created=created, gbe_dir=str(source))
    # **The path relative to the game, not the bare name.** A DLL in a
    # subdirectory -- a Unity plugin, which is the common case now that the
    # search descends -- has its backup beside it *in that subdirectory*, and a
    # journal holding the basename sends a restore to the game root for a file
    # that was never there. That is not theoretical: it is what `--restore` did
    # to Dressmaker, and the round-trip caught it, not a check.
    #
    # `done` stays basenames on purpose, because that is what `Result.changed`
    # and `fix.Outcome.emulated` have always carried and what a report names
    # recognisably. The journal is where correctness needs the path.
    for target in swapped:
        rel = _relative(target, root)
        fixjournal.note_replacement(root, rel, f"{rel}{BACKUP_SUFFIX}")
    return Result(True,
                  f"applied gbe_fork to {len(done)} DLL(s): {', '.join(done)}",
                  changed=done)


def _place(source: Path, target: Path, root: Path, description: str,
           created: list[str], mine: set[str]) -> str:
    """Put `source` at `target`, backing up whatever was there if it was not ours.

    Returns "created", "replaced" or "ours".

    **A file already at `target` is not ours by default.** `winmm.dll` and
    `version.dll` are both plausible things for a game or its launcher to ship --
    `version.dll` especially, it is the DLL half the industry hijacks for
    exactly this reason -- and overwriting one without a backup would leave a
    game that cannot be put back the way it was. So: if the journal already
    records this path as something we created, overwrite it; otherwise back it up
    and record the replacement, which is what `restore` needs to put it back.

    That is the same rule `steamless_unpack` and the DLL swap use, and the reason
    it is a function rather than inline: three deployments each re-deciding
    "was that file mine?" is how one of them eventually decides differently.
    """
    rel = _relative(target, root)
    if target.exists():
        if rel in mine:
            _retry_copy(source, target, f"refresh of {description}", root=root)
            return "ours"
        backup = target.with_name(target.name + BACKUP_SUFFIX)
        if not backup.exists():
            _retry_copy(target, backup, f"backup of {target.name}", root=root)
            if _relative(backup, root) not in created:
                created.append(_relative(backup, root))
        _retry_copy(source, target, f"replacement of {description}", root=root)
        return "replaced"
    _retry_copy(source, target, description, root=root)
    if rel not in created:
        created.append(rel)
    return "created"


def apply_proxy(game_dir: Path | str = "", *, proxy: Path | str = "",
                loader: Path | str = "", gbe: Path | str = "",
                appid: int = 0, emit=log.note) -> Result:
    """Deploy the proxy path: no `steam_api` DLL exists, so load one in.

    The DLL swap above cannot help a game that ships no `steam_api*.dll`,
    because it works by replacing one -- and that is not a rare shape, it is the
    shape every Mono/Unity title using Steamworks.NET has, and every title whose
    SteamStub resolves the API at runtime. This is the other deployment:

        <chosen name>      the proxy, under whichever of winmm.dll / version.dll
                           this executable imports (`prep.proxy_target`)
        coldloader.dll     ours, from loader/coldloader.c, which the proxy
                           LoadLibrarys and calls nothing in
        steamclient*.dll   the emulated client, which our loader loads

    Beside the **executable**, not at the game root: a DLL is found through the
    importing module's own directory, so a proxy in the wrong directory is a
    proxy that is never loaded, and it fails silently -- the proxy logs nothing
    and the game runs unpatched.

    Every write goes through `safepath` and into the shared journal, so `restore`
    is the same function it always was: a journal that lists what was created and
    what was replaced undoes both, with no code here for it.

    Refuses rather than deploys when the proxy would not forward a function the
    game imports. That is a load-time `GetProcAddress` failure -- the process does
    not start, with an error naming nothing useful -- so it is checked here where
    the message can name the function.
    """
    try:
        return _apply_proxy(game_dir, proxy=proxy, loader=loader, gbe=gbe,
                            appid=appid, emit=emit)
    except safepath.Outside as exc:
        return Result(False, str(exc))


def _apply_proxy(game_dir: Path | str, *, proxy: Path | str,
                 loader: Path | str, gbe: Path | str,
                 appid: int, emit) -> Result:
    root = Path(game_dir)
    if not root.is_dir():
        return Result(False, f"{root} is not a directory")

    proxy_root = Path(proxy) if proxy else engines.proxy_dir()
    loader_root = Path(loader) if loader else engines.loader_dir()
    client_root = Path(gbe) if gbe else engines.gbe_dir()

    for name, directory, check in (
            ("coldloader-proxy", proxy_root, engines.proxy_ready),
            ("coldloader", loader_root, engines.loader_ready),
            ("gbe_fork", client_root, engines.gbe_ready)):
        problem = check(directory)
        if problem is not None:
            return Result(False, problem.explain())

    report = prep.scan(root)
    exes = [entry for entry in report.exes if entry.readable]
    if not exes:
        return Result(False,
                      f"no readable executable in {root}, so there is nothing to "
                      f"load a proxy into")

    # Which name, per executable, and what to say about the ones that have none.
    # `prep.proxy_target` raises for those rather than guessing, and the reasons
    # are collected rather than raised from: one launcher with no `winmm` import
    # in a folder with three executables must not stop the other two.
    targets: list[tuple[prep.ExeReport, str, str]] = []   # (report, name, arch)
    refused: list[str] = []
    for entry in exes:
        try:
            name = prep.proxy_target(entry.path)
        except prep.PeError as exc:
            refused.append(f"{entry.path.name}: {exc}")
            continue
        arch = "x64" if entry.arch == "x64" else "x86"
        targets.append((entry, name, arch))

    if not targets:
        return Result(False,
                      f"no executable in {root} imports "
                      f"{' or '.join(prep.PROXY_NAMES)}, and a proxy can only be "
                      f"loaded through one of them:\n  "
                      + "\n  ".join(refused))

    # One deployment per directory, however many executables are in it.
    plans: dict[Path, str] = {}
    for entry, name, arch in targets:
        plans.setdefault(entry.path.parent, name)

    journal = read_journal(root)
    created: list[str] = list(journal.get("created") or [])
    mine = set(created)

    # Coverage, twice, because there are two questions. The first is the
    # machine's: does the proxy forward everything the local System32 exports?
    # `proxy_ready` says yes or the engine is not usable at all. The second is
    # this title's: does it forward what *these* executables import? A proxy can
    # be complete for Windows and still miss one function a game wants.
    for directory, name in sorted(plans.items(), key=lambda kv: str(kv[0])):
        arch = "x64" if any(a == "x64" and e.path.parent == directory
                            for e, _n, a in targets) else "x86"
        gap = engines.proxy_unforwarded(proxy_root, arch)
        if gap:
            return Result(False,
                          f"the {arch} proxy does not forward {len(gap)} export(s) "
                          f"the local system DLL has, so it is not usable here: "
                          + ", ".join(gap))
        have = set(prep.PeFile.load(
            proxy_root / arch / "coldloader-proxy.dll").exports())
        for entry, entry_name, entry_arch in targets:
            if entry.path.parent != directory or entry_arch != arch:
                continue
            try:
                pe = prep.PeFile.load(entry.path)
            except prep.PeError as exc:
                return Result(False, f"{entry.path} unreadable as a PE: {exc}")
            wanted = set(pe.import_functions(entry_name))
            uncovered = sorted(wanted - have)
            if uncovered:
                return Result(False,
                              f"{entry.path.name} imports {len(uncovered)} "
                              f"function(s) from {entry_name} that the proxy does "
                              f"not forward, which is a load-time failure with an "
                              f"error naming nothing useful: "
                              + ", ".join(uncovered))

    done: list[str] = []
    replaced: list[str] = []
    for directory, name in sorted(plans.items(), key=lambda kv: str(kv[0])):
        arch = "x64" if any(a == "x64" and e.path.parent == directory
                            for e, _n, a in targets) else "x86"
        emit(f"{directory}: deploying the proxy as {name} ({arch})")
        client_name = "steamclient64.dll" if arch == "x64" else "steamclient.dll"

        for source, target, description in (
                (proxy_root / arch / "coldloader-proxy.dll", directory / name,
                 f"the {arch} proxy as {name}"),
                (loader_root / arch / engines.LOADER_NAME,
                 directory / engines.LOADER_NAME,
                 f"our {arch} coldloader"),
                (client_root / client_name, directory / client_name,
                 f"the emulated {arch} client")):
            outcome = _place(source, target, root, description, created, mine)
            if outcome == "replaced":
                replaced.append(_relative(target, root))
            done.append(target.name)
        # The emulator's configuration goes beside the DLLs that read it, which
        # is the executable's directory -- the same place the loader looks for
        # `steam_appid.txt` and writes its log. The journal is at the game root,
        # which is not that directory; see `_seed_settings`.
        _seed_settings(directory, client_root, appid, emit, created,
                       journal_root=root)

    for rel in replaced:
        fixjournal.note_replacement(root, rel, f"{rel}{BACKUP_SUFFIX}")
    fixjournal.record(root, created=created, proxy_dir=str(proxy_root),
                      loader_dir=str(loader_root), proxy_deployment=True)

    said = f"applied the proxy path in {len(plans)} director(y/ies): " \
           + ", ".join(sorted(plans.values()))
    if replaced:
        said += f"; replaced {len(replaced)} file(s) the game already had, backed up"
    if refused:
        said += f"; {len(refused)} executable(s) import neither proxy name and were left alone"
    return Result(True, said, changed=done)


def _relative(path: Path, root: Path) -> str:
    """`path` under `root`, with forward slashes, for the journal.

    Forward slashes because the journal is read on whatever platform is
    restoring it, and `os.sep` on the machine that wrote it would be a
    backslash in a filename on the other.

    **Refuses a path it cannot place**, where it used to return the bare name.
    That fallback was the dangerous kind: the journal decides what an undo
    deletes, so an entry that quietly lost its directory becomes an instruction
    to delete or overwrite a file at the game root that was never in question.
    """
    return safepath.relative(root, path)


def restore(game_dir: Path | str, *, emit=log.note) -> Result:
    """Undo an apply, using the journal rather than a guess.

    Anything the journal does not mention is left alone, which is what keeps a
    depot-shipped `steam_appid.txt` from being deleted as collateral.
    """
    root = Path(game_dir)
    journal = read_journal(root)
    created = journal.get("created") or []
    pairs = fixjournal.replacements(root)

    if not created and not pairs:
        return Result(False,
                      f"no journal in {root}, so there is nothing of ours to "
                      f"undo. Files this tool did not write are not touched.")

    undone: list[str] = []
    problems: list[str] = []

    # Put the originals back before deleting the backups.
    for name, backup_name in pairs:
        # The journal may hold a path in a subdirectory, and it is written with
        # forward slashes so a journal written on one platform reads on another.
        # A journal naming something outside this directory is refused rather than
        # obeyed: the journal is a file on disk, and a file on disk is data, not
        # an instruction.
        try:
            # `replacements` leaves the backup name `None` when it found no known
            # suffix on disk. Guessing one only affects the sentence below, and
            # guessing it here rather than in the message would be the kind of
            # quiet default this module keeps being bitten by.
            guess = backup_name or (name + BACKUP_SUFFIX)
            target = safepath.require(root, name.replace("/", os.sep),
                                      what=f"the restored {name}")
            backup_path = safepath.require(root, guess.replace("/", os.sep),
                                           what=f"the backup for {name}")
        except safepath.Outside as exc:
            problems.append(str(exc))
            continue
        backup = backup_path
        if not backup.is_file():
            problems.append(f"{name}: backup {guess} is missing")
            continue
        try:
            _retry_copy(backup, target, f"restore of {name}", root=root)
            undone.append(name)
        except OSError as exc:
            problems.append(f"{name}: {exc}")

    for entry in created:
        try:
            path = safepath.require(root, entry.replace("/", os.sep),
                                    what=f"the removal of {entry}")
        except safepath.Outside as exc:
            problems.append(str(exc))
            continue
        try:
            if safepath.remove(root, path):
                undone.append(entry)
        except OSError as exc:
            problems.append(f"{entry}: {exc}")

    settings = root / "steam_settings"
    if settings.is_dir() and not any(settings.iterdir()):
        settings.rmdir()

    # Only forget the journal once the directory is back. While it is present a
    # restore can be retried; removing it first would make an interrupted undo
    # unrecoverable, because the evidence of what was changed would be gone.
    if not problems:
        fixjournal.forget(root)

    for note in problems:
        emit(f"  ! {note}")
    message = (f"restored {len(undone)} path(s)" if not problems
               else f"restored {len(undone)} path(s), {len(problems)} problem(s)")
    return Result(not problems, message, changed=undone)