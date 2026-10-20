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

import appinfo
import buildinfo

BACKUP_SUFFIX = ".zaku.bak"

# Interface version strings, for steam_interfaces.txt. Read out of the DLLs
# rather than hard-coded per title, because the number of them varies and a
# title that asks for an interface the file does not mention gets a null pointer
# inside the emulator instead of an answer.
#
# **These are prefixes, and which strings a DLL actually contains is not a
# matter of taste.** Valve spells the core interfaces in CamelCase and the rest
# as ALL-CAPS preprocessor macros, and a prefix table holding the CamelCase
# *interface names* matches none of the second kind:
#
#     SteamUser018                              <- in the DLL, matched
#     STEAMUSERSTATS_INTERFACE_VERSION011       <- in the DLL, NOT matched by
#                                                  `SteamUserStats\d{3}`
#
# That table was here from the start and shipped for three titles, and the nine
# entries it produced for app 410890 were the whole of what that title was
# pinned to -- with no UserStats in them at all, which is the interface
# `Assets.Scripts.Core.SteamWorks.SteamController` calls first. Measured against
# that game's own `steam_api.dll`: this table finds **9**; the table below finds
# **23**; the published patch of the same title ships **23**, and they are the
# same 23.
#
# Order is not load-bearing. `re` backtracks through the alternation, so
# `SteamMatchMakingServers002` is matched by the second alternative even though
# the first is a prefix of it -- verified on the real DLL rather than assumed.
_INTERFACE_PREFIXES = (
    b"SteamClient", b"SteamGameServer", b"SteamGameServerStats", b"SteamUser",
    b"SteamFriends", b"SteamUtils", b"SteamMatchMaking",
    b"SteamMatchMakingServers", b"SteamNetworking",
    b"SteamMasterServerUpdater",
    b"STEAMUSERSTATS_INTERFACE_VERSION", b"STEAMAPPS_INTERFACE_VERSION",
    b"STEAMREMOTESTORAGE_INTERFACE_VERSION",
    b"STEAMSCREENSHOTS_INTERFACE_VERSION",
    b"STEAMHTTP_INTERFACE_VERSION",
    b"STEAMUNIFIEDMESSAGES_INTERFACE_VERSION",
    b"STEAMUGC_INTERFACE_VERSION", b"STEAMAPPLIST_INTERFACE_VERSION",
    b"STEAMMUSIC_INTERFACE_VERSION", b"STEAMMUSICREMOTE_INTERFACE_VERSION",
    # These three end in a separator rather than running straight into the
    # digits, so the prefix carries it: `STEAMHTMLSURFACE_INTERFACE_VERSION_003`
    # is not `STEAMHTMLSURFACE_INTERFACE_VERSION` followed by `_003`, and a
    # prefix without the underscore finds nothing.
    b"STEAMHTMLSURFACE_INTERFACE_VERSION_", b"STEAMINVENTORY_INTERFACE_V",
    b"STEAMVIDEO_INTERFACE_V",
)

INTERFACE_REGEX = re.compile(rb"((?:" + b"|".join(_INTERFACE_PREFIXES) + rb")\d{3})")

# `STEAMCONTROLLER_INTERFACE_VERSION` carries **no version digits at all** --
# Valve never numbered it, and the vendored template ships it bare -- so the
# `\d{3}` above cannot reach it and it needs a pattern of its own. Only added
# when the versioned form is absent, which on a real DLL it always is.
_CONTROLLER_TOKEN = b"STEAMCONTROLLER_INTERFACE_VERSION"
_CONTROLLER_REGEX = re.compile(_CONTROLLER_TOKEN)

# **The published patch of app 410890, kept as the ground truth for a check
# rather than as a source.** Read from
# `C:\Users\Mfree\Downloads\ABDM\Compressed\Higurashi When They Cry Hou -
# Ch.2 Watanagashi - Kryoto\steam_settings\steam_interfaces.txt`. It is not
# merged into what we write -- see `interfaces_for` for why a union would be
# worse than either source alone -- but it is what a scan of that game's DLL is
# *supposed* to produce, so a check can be written against it instead of against
# the code that does the scanning.
#
# It is a path and not a copy on purpose: a copy is a second thing to keep
# correct, and this one is evidence, not configuration.
KRYOTO_410890_INTERFACES = frozenset({
    b"STEAMAPPLIST_INTERFACE_VERSION001", b"STEAMAPPS_INTERFACE_VERSION007",
    b"SteamClient017", b"STEAMCONTROLLER_INTERFACE_VERSION", b"SteamFriends015",
    b"SteamGameServerStats001", b"SteamGameServer012",
    b"STEAMHTMLSURFACE_INTERFACE_VERSION_003", b"STEAMHTTP_INTERFACE_VERSION002",
    b"STEAMINVENTORY_INTERFACE_V001", b"SteamMatchMakingServers002",
    b"SteamMatchMaking009", b"STEAMMUSIC_INTERFACE_VERSION001",
    b"STEAMMUSICREMOTE_INTERFACE_VERSION001", b"SteamNetworking005",
    b"STEAMREMOTESTORAGE_INTERFACE_VERSION012",
    b"STEAMSCREENSHOTS_INTERFACE_VERSION002", b"STEAMUGC_INTERFACE_VERSION007",
    b"SteamUser018", b"STEAMUSERSTATS_INTERFACE_VERSION011", b"SteamUtils007",
    b"STEAMVIDEO_INTERFACE_V001", b"STEAMUNIFIEDMESSAGES_INTERFACE_VERSION001",
})

# The vendored template, read at run time rather than copied in here. It is a
# *file on disk* that ships with the emulator, and a table in this module that
# duplicated it would be a second copy to keep in step with an upstream release.
# Read through `_template_interfaces()`.

# **The date after which gbe_fork's own defaults are new enough on their own.**
# Both published sources that address this use May 2016 as the line, and the
# reason is that Valve's `steam_api.dll` carries a signature from before it and a
# version token from after it, so a post-2016 DLL asks for interfaces a current
# emulator already serves without being told. Below it, the game asks for
# versions the emulator's defaults are newer than, and the answer is to pin.
INTERFACES_NEEDED_BEFORE = (2016, 5, 1)

# Copied out of the vendored steam_settings/ because they contain nothing
# app-specific. Everything else in that directory is either an example or
# belongs to another game -- see the comment in apply().
GENERIC_CONFIG_FILES = ("configs.main.ini",)

GENERIC_ASSET_DIRS = ("controller", "sounds", "fonts")

# Written from the app id rather than copied. `[app::dlcs]` is generated from
# what the store lists for the title; an empty section is correct for a game with
# no DLC, which is the common case and is a truthful answer rather than a missing
# one. **It was previously never populated at all**, which made every patched
# game report no DLC to the game -- see `dlc_lines`.
APP_CONFIG = """\
; Written by {tool} {version}. Goldberg's per-application settings.
[app::general]
is_beta_branch = 0
branch_name = public

[app::dlcs]
unlock_all = 0
{dlcs}
[app::controller]
steam_input = 0
type = XBOX360

[app::cloud_save::general]
create_default_dir = 0
create_specific_dirs = 0
"""


def app_config(dlcs=(), *, version: str = "") -> str:
    """Render `configs.app.ini`, naming the tool and its version in the header.

    The version is read from `fixjournal.tool_version()` rather than passed at
    every call site, so the file an operator opens cannot disagree with
    `zaku --version`. A caller may override it for a check that wants a fixed
    string; `""` means "ask the CLI".
    """
    return APP_CONFIG.format(
        tool=fixjournal.TOOL_NAME,
        version=version or fixjournal.tool_version() or "(unknown version)",
        dlcs=dlc_lines(dlcs))


def dlc_lines(dlcs) -> str:
    """`ID=name` rows for `[app::dlcs]`, each terminated, ready to drop into a slot.

    **The spelling is the one the emulator's own template documents**, not one that
    looked tidier. `vendor/gbe_fork/steam_settings/configs.app.ini` -- the file
    Goldberg ships beside this one, and the only authority on its grammar -- writes
    `# format: ID=name` above two worked examples. This section is read by another
    project's parser, so its format is theirs.

    Every row ends in a newline, so an empty list leaves the blank line the
    template already had and a populated one does not run `[app::controller]` into
    the last row.

    Junk is dropped rather than written: an entry that is not a positive integer is
    not a DLC, and a row the emulator cannot parse would cost it the whole file.
    """
    out = []
    for entry in dlcs or ():
        appid, name = entry if isinstance(entry, (tuple, list)) else (entry, "")
        try:
            number = int(appid)
        except (TypeError, ValueError):
            continue
        if number <= 0:
            continue
        out.append(f"{number}={name or ''}\n")
    return "".join(out)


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
    """Interface names in a `steam_api` DLL: `SteamUser018`, `SteamUtils007`...

    Read from the DLL rather than supplied by us, because the game's own copy is
    the authoritative statement of what it will ask for.

    **Every prefix in `_INTERFACE_PREFIXES` is a string the DLL is known to
    contain**, and the two naming conventions are not interchangeable: the core
    nine are CamelCase and everything else is an ALL-CAPS macro name. A table of
    the CamelCase names alone is the defect this docstring now spends more words
    on than the function does: it produced nine entries where the game's own
    published patch has twenty-three, and dropped UserStats entirely.
    """
    try:
        data = Path(dll).read_bytes()
    except OSError as exc:
        log.warn(f"could not read {dll} to scan interfaces: {exc}")
        return []
    found = {m.group(1) for m in INTERFACE_REGEX.finditer(data)}
    if _CONTROLLER_REGEX.search(data) and not any(
            token.startswith(_CONTROLLER_TOKEN) for token in found):
        # Only when unversioned. A DLL that *does* carry digits has been matched
        # above, and adding the bare token beside a versioned one would be two
        # answers for one interface.
        found.add(_CONTROLLER_TOKEN)
    return sorted(token.decode("ascii", "replace") for token in found)


def interfaces_for(dll: Path | str, *, force: bool = False) -> tuple[bool, str]:
    """Should `steam_interfaces.txt` be written for this DLL, and why.

    Returns `(write, reason)`. The reason is a sentence a run prints, because a
    decision this consequential that cannot be argued with is the same defect as
    a detection that reports without saying how it reached the answer.

    **Write it when the DLL predates the emulator's own defaults, and not
    otherwise.** gbe_fork carries a compiled-in table of the versions it can
    serve, so for a current `steam_api.dll` the file is not needed at all and
    writing one only gives the emulator a chance to be told something narrower
    than it would have chosen. For an old one the game asks for versions the
    defaults are newer than, and the answer is to pin.

    **Fails open, and the direction matters.** No signature, no certificate
    table, a truncated one, a DER walk that gives up: **write**. The two failure
    modes are not symmetric -- writing an unnecessary file is a file gbe_fork
    reads and honours, while failing to write a necessary one is a null pointer
    inside the emulator -- so an unanswered question is answered the way that
    cannot crash a game. That is the opposite of the download-side rule, where a
    false positive leaves a folder with nothing in it, and both are right because
    each side's false positive is the other's harmless outcome.

    `force` is the operator's override, for a modern DLL whose game still will
    not start: it writes the file unconditionally and says that is what it did.
    """
    if force:
        return True, "written because it was asked for, not because the DLL's age called for it"
    try:
        import authtime
        signed = authtime.signing_time(dll)
    except Exception as exc:                       # noqa: BLE001
        # Never fail a patch on a date. The question is an optimisation and an
        # unanswered one is safe in the direction that is written above.
        log.warn(f"could not read the signing time of {dll} ({exc}); writing "
                 f"steam_interfaces.txt anyway, because not writing it is the "
                 f"answer that can crash a game")
        return True, "written because the DLL's signing time could not be read"
    if signed is None:
        return True, ("written because the DLL carries no readable signature, "
                      "and an unsigned original is the case the file exists for")
    before = signed < authtime.when(*INTERFACES_NEEDED_BEFORE)
    if before:
        return True, (f"written because the DLL was signed {signed.date()}, "
                      f"before {INTERFACES_NEEDED_BEFORE[0]}-{INTERFACES_NEEDED_BEFORE[1]:02d}"
                      f"-{INTERFACES_NEEDED_BEFORE[2]:02d}, and the emulator's "
                      f"own defaults are newer than this game can ask for")
    return False, (f"not written: the DLL was signed {signed.date()}, so the "
                   f"emulator's own defaults already serve everything it asks "
                   f"for, and a file here could only narrow them")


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


# A folder's own `appinfo.vdf` and `configs.app.ini` state the id in two
# different vocabularies, and both shapes are read here rather than one of them
# guessed at.
_APPINFO_APPID = re.compile(r'"appid"\s+"(\d+)"')
_INI_APPID = re.compile(r"^\s*appid\s*=\s*(\d+)", re.MULTILINE)


def infer_appid(game_dir: Path | str) -> tuple[int, list[str]]:
    """`(appid, sources)` -- what this folder proves about its app id, and from where.

    `appid_of` answers a different and narrower question -- what does the game
    *declare* -- and stays exactly as it is, because the deployment compares a
    declared id against a supplied one and refuses the disagreement. This answers
    what can be *established* about a folder that may declare nothing at all,
    which is the ordinary case for a game this tool downloaded rather than one
    Steam installed.

    **Sources are collected, and the first that answers wins**, in this order:
    `steam_appid.txt` at the root, then under `steam_settings/`, then that
    folder's `appinfo.vdf`, then an `appid =` line in a `configs.app.ini` an
    earlier patch already wrote, then our own `.zaku/build.json`, and last the
    Steam library manifest. The order is trust, not convenience: a file the *game*
    ships outranks a file *we* wrote, and our own record outranks nothing but is
    the only source that survives a folder somebody else patched.

    **The library lookup matches on `installdir` and not on "some manifest
    exists".** A library holds a manifest for every game the account owns, so
    taking whichever one parsed first reports the wrong app -- and that is worse
    than reporting none, because everything downstream of a wrong id is then
    confidently about a different game. A library holding exactly one game is the
    one case where a loose match is allowed, and the reason says so.

    **`(0, [...])` when nothing proves one**, and the sources come back anyway so
    a caller can say what it looked at rather than just that it found nothing.
    """
    root = Path(game_dir)
    found: list[str] = []
    appid = 0

    def record(value, source: str) -> bool:
        nonlocal appid
        try:
            number = int(str(value).strip())
        except (TypeError, ValueError):
            return False
        if number <= 0:
            return False
        if source not in found:
            found.append(source)
        if not appid:
            appid = number
        return True

    def read(path: Path) -> str:
        try:
            return path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return ""

    declared = appid_of(root)
    if declared:
        record(declared, "steam_appid.txt")

    settings = root / "steam_settings"
    if settings.is_dir():
        nested = settings / "steam_appid.txt"
        if nested.is_file():
            record(read(nested), "steam_settings/steam_appid.txt")
        for relative in (Path("appinfo.vdf"), Path("appcache") / "appinfo.vdf"):
            vdf_file = settings / relative
            if vdf_file.is_file():
                match = _APPINFO_APPID.search(read(vdf_file))
                if match:
                    record(match.group(1), f"steam_settings/{relative.as_posix()}")
        written = settings / "configs.app.ini"
        if written.is_file():
            match = _INI_APPID.search(read(written))
            if match:
                record(match.group(1), "steam_settings/configs.app.ini")

    record_info = buildinfo.read(root)
    if record_info is not None and getattr(record_info, "appid", 0):
        record(record_info.appid, "the build record this tool wrote")

    for parent in (root, *list(root.parents)[:4]):
        steamapps = parent / "steamapps"
        if not steamapps.is_dir():
            continue
        manifests = sorted(steamapps.glob("appmanifest_*.acf"))
        wanted = root.name.strip().lower()
        claimed = None
        for acf in manifests:
            try:
                installed = appinfo.read_appmanifest(acf)
            except Exception:                              # noqa: BLE001
                continue
            if installed and (installed.installdir or "").strip().lower() == wanted:
                claimed = (acf.name, installed)
                break
        if claimed is not None:
            record(claimed[1].appid, f"the library manifest {claimed[0]}")
        elif len(manifests) == 1:
            try:
                only = appinfo.read_appmanifest(manifests[0])
            except Exception:                              # noqa: BLE001
                only = None
            if only is not None and only.appid:
                record(only.appid, f"the library's only game, {manifests[0].name}")
        break
    return appid, found


def read_journal(game_dir: Path | str) -> dict:
    """The journal for a game, or an empty one. Never raises.

    Kept as a name here because `zaku_check` and callers read it; the journal
    itself is shared with `steamless_unpack` and lives in `fixjournal`.
    """
    return fixjournal.read(game_dir)


def apply(game_dir: Path | str, *, gbe: Path | str = "", appid: int = 0,
          force_interfaces: bool = False, dlcs=(), emit=log.note) -> Result:
    """Put gbe_fork in `game_dir`. Idempotent.

    `force_interfaces` writes `steam_interfaces.txt` even where the DLL's age
    says it is unnecessary, and is the operator's way out of the age rule for a
    modern game whose emulator defaults still do not reach what it asks for.

    `dlcs` is `(appid, name)` pairs for the game's downloadable content, rendered
    into `configs.app.ini` by `dlc_lines`. **The caller resolves them**, and this
    module asks for nothing: a deployment that went to the network for a DLC list
    would be a deployment that can fail on a link, and the only thing the DLC
    section changes is what the emulator reports -- never whether the patch lands.

    A write outside the game directory comes back as a refusal carrying the
    sentence `safepath` wrote, not a traceback. The check raises from a few frames
    down so no call site can forget it; this is where that becomes something a
    caller can read and act on.
    """
    try:
        return _apply(game_dir, gbe=gbe, appid=appid,
                      force_interfaces=force_interfaces, dlcs=dlcs, emit=emit)
    except safepath.Outside as exc:
        return Result(False, str(exc))


def _seed_settings(root: Path, source: Path, appid: int, emit,
                   created: list[str], journal_root: Path | None = None,
                   dlcs=()) -> Path:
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
    app_config_path = settings / "configs.app.ini"
    if not app_config_path.exists():
        safepath.write_text(root, app_config_path, app_config(dlcs))
        created.append(_relative(app_config_path, home))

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
           force_interfaces: bool = False, dlcs=(), emit=log.note) -> Result:
    """Put gbe_fork in `game_dir`. Idempotent.

    `appid` is what the caller already knows about the title -- from the lua
    package that downloaded it, `--appid`, or `infer_appid` on the folder itself.
    It is only used when the game declares none itself; see the write below.

    `dlcs` is threaded to `_seed_settings` untouched; see `apply` for why the
    caller resolves it rather than this module.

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
                                            created, journal_root=root,
                                            dlcs=dlcs))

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
    # describe the game -- 212 interfaces where the game's own DLL declares
    # twenty-three. The `.zaku.bak` beside it is Valve's, untouched, so it is the
    # right thing to read. Found by running the tool twice on app 410890, where
    # the first run wrote 9 and the second wrote 212.
    #
    # **And only when the DLL's age says the file is wanted.** See
    # `interfaces_for`: gbe_fork serves a current `steam_api.dll` from its own
    # compiled-in table, so writing a file there is not free -- it can only tell
    # the emulator something narrower than it would have chosen for itself.
    # App 410890 is on the other side of that line, signed 2015-07-25, and is
    # precisely the case the file exists for.
    for target in targets:
        # What is *in* the target, or what was: a run that has already replaced it
        # must still describe the game rather than the emulator it just deployed.
        original = target.with_name(target.name + BACKUP_SUFFIX)
        scanned = original if original.is_file() else target
        wanted, why = interfaces_for(scanned, force=force_interfaces)
        if not wanted:
            emit(f"steam_interfaces.txt {why}")
            break
        interfaces = scan_interfaces(scanned)
        if not interfaces:
            emit(f"steam_interfaces.txt {why}, but {scanned.name} names no "
                 f"interface version this can read, so nothing was written")
            break
        for settings in settings_dirs:
            if settings.parent != target.parent:
                continue
            _written = _relative(settings / "steam_interfaces.txt", root)
            safepath.write_text(root, settings / "steam_interfaces.txt",
                                "\n".join(interfaces) + "\n")
            # **Deduplicated, because `steam_api.dll` and `steam_api64.dll` can
            # share a directory** and the journal is a list of paths, not a list
            # of writes.
            if _written not in created:
                created.append(_written)
        emit(f"steam_interfaces.txt: {len(interfaces)} interface(s) "
             f"read from {scanned.name}"
             + (" (the game's own, from the backup)"
                if scanned is not original else "")
             + f"; {why}")
        # **No `break` here, and its absence is the fix.** This loop used to end
        # on `break`, so with two DLLs only the *first* target's settings
        # directory received the file -- while the comment above this block says
        # "into every settings directory", because each holds a copy of the
        # emulator that will read it. On app 410890 that meant the root
        # `steam_settings/` got an app id and no interface list at all, and the
        # game calls the root DLL first. The published patch of that title ships
        # the file at both levels, which is how it was noticed: this is a
        # patch that applies, reports success, passes `verify`, and fails at the
        # first achievement the game asks for. Only the `not wanted` and
        # `not interfaces` branches above break, and those are a decision about
        # the file itself rather than about which directory it goes in.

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


# **The file gbe_fork writes when it cannot bind an interface the game asked
# for.** It is a string in `steam_api.dll` and `steam_api64.dll` -- found in the
# vendored build by reading its printable strings -- and nothing in this
# repository looked for it until 2026-10-17. It is the only signal the emulator
# itself produces about a patch that is technically complete and functionally
# short, which is exactly the class of defect `steam_interfaces.txt` turned out
# to be: nine entries written where twenty-three were needed is a patch that
# applies cleanly, reports success, and fails at the first call the game makes.
MISSING_INTERFACE_FILE = "EMU_MISSING_INTERFACE.txt"


def verify(game_dir: Path | str) -> list[str]:
    """Problems with a deployed patch, or `[]` when there are none.

    **Asks the question "is the patch whole?" rather than "did we write it?"**
    -- the two are different, and the second is what every check before this one
    asked. A settings directory can be created and the app id written into it and
    the interface file omitted, and every one of those steps reports success;
    only the third is a defect and only this can see it.

    Three things, all checkable from the disk:

    - every replaced DLL's directory holds a `steam_settings/` carrying the app
      id, because gbe_fork reads them from its **own** directory and a DLL in a
      subdirectory given a root-level settings directory is an emulator running
      as appid 0 with achievements and cloud silently off;
    - `steam_interfaces.txt`, where one was written, is **not empty** -- the
      second bullet used to be promised here and not implemented, which is how a
      file holding nothing at all could be written and reported as a patch;
    - no `EMU_MISSING_INTERFACE.txt` beside any replaced DLL, which is the
      emulator saying so itself rather than this module inferring it.

    All three are asked of **every** replacement, none skipped because an earlier
    one failed. See the loop for why that was worth its own note.

    Read-only. `[]` means "nothing wrong that can be seen from here", which is
    not the same as "the game will start" -- a patch can be whole and the game
    still need a redistributable. The return value is a list of sentences
    because a caller prints them.
    """
    root = Path(game_dir)
    problems: list[str] = []
    if not root.is_dir():
        return [f"{root} is not a directory"]

    journal = read_journal(root)
    # **`rpartition`, not `rsplit`.** A replaced DLL at the game root is
    # journalled as a bare `steam_api.dll`, and `"steam_api.dll".rsplit("/", 1)`
    # is `["steam_api.dll"]` -- the *whole name*, not a directory. Taking `[0]`
    # of that looked in `<root>/steam_api.dll/steam_settings`, which cannot
    # exist, so every root-level replacement was reported as having no settings
    # at all while the settings were sitting in the right place. Found by
    # running this against a tree holding a DLL at the root and one in a
    # subdirectory; the subdirectory one had always been right, which is why it
    # took a two-location fixture to show.
    replaced = [(name, name.rpartition("/")[0] or ".")
                for name, _backup in fixjournal.replacements(root)]
    if not replaced and journal.get("gbe_dir") is None:
        return problems          # nothing of ours here, nothing to complain about

    for name, directory in replaced:
        here = root / directory

        # **Every question asked of every replacement, none of them skipped
        # because an earlier one failed.** This loop used to `continue` out of
        # the whole body when `steam_settings/` was absent, which meant a folder
        # missing its settings also silently hid the emulator's own
        # `EMU_MISSING_INTERFACE.txt` sitting right beside it -- so a patch with
        # two faults reported one. A report that stops at the first problem is
        # the silent-failure case this repository keeps paying for.
        settings = here / "steam_settings"
        if not settings.is_dir():
            problems.append(
                f"{name}: no steam_settings/ beside it, so gbe_fork would load "
                f"with no app id and no interface list")
        else:
            appid_file = settings / "steam_appid.txt"
            declared = appid_of(root)
            if not appid_file.is_file():
                if declared:
                    problems.append(
                        f"{name}: no steam_settings/steam_appid.txt; the emulator "
                        f"falls back to the game root, so it will read {declared} "
                        f"from there")
                # No file and no declared id is the appid-0 case, which `apply`
                # already warns about at the time. Not a problem with the patch.
            elif not appid_file.read_text(encoding="utf-8", errors="replace").strip():
                problems.append(
                    f"{name}: steam_settings/steam_appid.txt is empty, so the "
                    f"emulator runs as appid 0")

            interfaces = settings / "steam_interfaces.txt"
            if interfaces.is_file() and not interfaces.read_text(
                    encoding="utf-8", errors="replace").strip():
                # An empty interface file is worse than an absent one: gbe_fork
                # reads it, finds nothing to serve, and has no fallback to its
                # compiled-in defaults.
                problems.append(
                    f"{name}: steam_settings/steam_interfaces.txt is empty, so "
                    f"the emulator serves no interfaces at all -- delete the file "
                    f"rather than leave it blank")

            # **And an absent one, where the DLL's age says it is wanted.** This
            # is the check that was missing for a week: `_apply` broke out of
            # its interface loop after the first target, so with two DLLs only
            # one settings directory got a file -- and `verify`, which only ever
            # looked at a file that existed, called the result whole. Deciding
            # whether the file is wanted means asking the age gate about *this*
            # DLL, which is why it reads the backup beside it rather than
            # trusting the journal or the presence of the other directory's copy.
            backup = here / (name + BACKUP_SUFFIX)
            if not interfaces.is_file() and backup.is_file():
                # **Both** of `_apply`'s conditions, not one. It writes the file
                # only when the age gate wants it *and* the game's own DLL names
                # something this can read -- a file holding nothing is worse
                # than no file. A `steam_api.dll` that is not really a PE names
                # no interface at all, so nothing could have been written and
                # that is not a fault in the patch. Mirroring the writer is the
                # only way a checker can agree with it.
                wanted, _why = interfaces_for(backup)
                if wanted and scan_interfaces(backup):
                    problems.append(
                        f"{name}: {name}{BACKUP_SUFFIX} is old enough that "
                        f"gbe_fork's own defaults are newer than this game can "
                        f"ask for, and it names "
                        f"{len(scan_interfaces(backup))} interface(s) -- and "
                        f"there is no steam_interfaces.txt beside this DLL, so "
                        f"it serves none")

        missing = here / MISSING_INTERFACE_FILE
        if missing.is_file():
            problems.append(
                f"{name}: the emulator wrote {MISSING_INTERFACE_FILE} beside "
                f"itself, which is how it says an interface this game asked for "
                f"was not available -- {missing.read_text(errors='replace')[:200].strip() or 'no detail'}")
    return problems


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
                appid: int = 0, dlcs=(), emit=log.note) -> Result:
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

    `dlcs` is the same `(appid, name)` list `apply` takes, for the same reason
    and with the same reasoning: the caller resolves it, and the proxy deployment
    ends up writing the same `configs.app.ini` through the same shared writer, so
    a game reached this way gets its DLC section too rather than an empty one.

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
                            appid=appid, dlcs=dlcs, emit=emit)
    except safepath.Outside as exc:
        return Result(False, str(exc))


def _apply_proxy(game_dir: Path | str, *, proxy: Path | str,
                 loader: Path | str, gbe: Path | str,
                 appid: int, dlcs=(), emit) -> Result:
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
                       journal_root=root, dlcs=dlcs)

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