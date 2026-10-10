"""Which app is this? -- asked of a folder on disk.

The download half of this tool needs an app id, and there are two ways to get
one: ask the store for it from a name (`steamapi`), or prove it from files
that are already here. This is the second route, and it exists because a folder
of game files is a much stronger answer than a search result.

The sources, most trustworthy first, each recorded with what it is so a wrong
id can be traced:

| source | weight |
|---|---|
| a marker the caller supplies | strongest; it is an assertion |
| `steam_appid.txt` | the standard place for it; written by emulators and by hand |
| `appmanifest_<appid>.acf` matching this folder's name | Steam's own record, matched on `installdir` |
| `appinfo.vdf` beside the files | only from a Goldberg-style deployment |
| the executable's stem | a guess, and marked as one |

The `installdir` match is the one that matters and the one that is easy to get
wrong. A library folder holds many manifests; picking the first one and reading
its appid gives you whatever game happens to sort first. So a manifest is only
believed when its `installdir` equals this folder's name, with a single-manifest
library as the only fallback -- and the fallback is marked, because "the only
game in this library" is a much weaker statement than "this folder's manifest".

**This is discovery, not a licence check.** It says which app a folder came
from. Whether an account may download that app's manifests is Steam's own
question, answered by the download attempt.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

import appinfo as appinfo_mod

# Where an app id is written down, in the places that are actually used. The
# first is the conventional location for a Goldberg-fork deployment; the second
# is what a loose `steam_appid.txt` in the game root is for.
APPID_FILENAMES = ("steam_appid.txt", "appid.txt", "SteamAppId.txt")

STEAM_SETTINGS_DIR = "steam_settings"
APPCACHE_NAMES = ("appinfo.vdf", "appcache/appinfo.vdf")

# A folder whose name is one of these is not evidence of anything. Every game
# has a launcher and most have a `Game` folder, and `win64-shipping` names a
# binary rather than an app.
GENERIC_STEMS = frozenset({
    "launcher", "start", "game", "main", "win64-shipping", "setup", "play",
    "app", "bin", "x64", "x86",
})

# A Steam library root holds this, and so does anything a few levels above a
# game folder. Checking the parents rather than only the folder is what makes
# this work when handed a directory one level off.
STEAMAPPS_DIR = "steamapps"
COMMON_DIR = "common"

# How far up to look for `steamapps/`. Four is deliberate: the layouts are
# `<lib>/steamapps`, `<lib>/steamapps/common/<Game>` and
# `<lib>/SteamApps` (older), and past four the folder is somebody's Documents
# directory, where some other folder called `common` will eventually exist.
MAX_PARENTS = 4

_APPID_RE = re.compile(r'"appid"\s+"(\d+)"')
_INstalldir_RE = re.compile(r'"installdir"\s+"([^"]+)"')
_NAME_RE = re.compile(r'"name"\s+"([^"]+)"')
_INI_APPID_RE = re.compile(r"^\s*appid\s*=\s*(\d+)", re.MULTILINE)


@dataclass
class Found:
    """What discovery concluded, and how it concluded it.

    `sources` is a list rather than a single string because the interesting case
    is agreement: two files naming the same id is worth showing, and two files
    naming different ids is worth refusing on.
    """

    appid: int = 0
    name: str = ""
    folder: str = ""
    sources: list[str] = field(default_factory=list)
    candidates: list[tuple[int, str]] = field(default_factory=list)
    steamapps: str = ""

    @property
    def confident(self) -> bool:
        """Is this proved, or inferred?

        True when at least two sources agree, or when the single source is a
        caller assertion. One `steam_appid.txt` alone is good enough to act on
        and is worth marking, because a stale file from a previous patch is
        exactly how the wrong app gets downloaded.
        """
        return len(self.sources) > 1 or self.sources[:1] in (["marker"],)

    @property
    def contested(self) -> bool:
        return len({a for a, _ in self.candidates}) > 1

    def to_dict(self) -> dict[str, Any]:
        return {
            "appid": self.appid,
            "name": self.name,
            "folder": self.folder,
            "sources": list(self.sources),
            "candidates": [{"appid": a, "source": s} for a, s in self.candidates],
            "confident": self.confident,
            "contested": self.contested,
            "steamapps": self.steamapps,
        }


def _record(found: Found, value: Any, source: str) -> bool:
    """Take an id as evidence, keeping every source that produced one."""
    text = str(value or "").strip()
    if not text:
        return False
    # A steam_appid.txt written bare, or with a stray newline or a UTF-16 BOM.
    # UTF-16 is worth handling: editors on Windows write it by default, and the
    # bytes then read as an id with embedded NULs that `isdigit` rejects.
    text = text.replace("\x00", "").lstrip("\ufeff").strip()
    if not text.isdigit():
        return False
    appid = int(text)
    if appid <= 0:
        return False
    found.candidates.append((appid, source))
    if source not in found.sources:
        found.sources.append(source)
    if not found.appid:
        found.appid = appid
    return True


def find_steamapps(root: Path) -> Path | None:
    """The `steamapps` folder that governs `root`, if there is one.

    Checked at `root` itself and then upwards, because the caller may hand over
    a game folder, the `common` folder, or the library root, and all three are
    reasonable things to point at.
    """
    candidates: list[Path] = [root, *list(root.parents[:MAX_PARENTS])]
    for base in candidates:
        steamapps = base / STEAMAPPS_DIR
        if steamapps.is_dir():
            return steamapps
        # Older installs and some wine prefixes capitalise it.
        upper = base / "SteamApps"
        if upper.is_dir():
            return upper
    return None


def read_installed(steamapps: Path) -> list[appinfo_mod.InstalledApp]:
    """Every app this library says it has installed.

    This is the input to `--owned`, `harvest` and "is this already here?". A
    manifest that will not parse is skipped rather than fatal: one bad file in a
    library of sixty is a normal state, and refusing the whole listing over it
    would make the command useless for its one job.

    An app whose *id* is known but whose body was not read is kept and marked,
    because silently dropping it would make a library look emptier than it is
    with no indication why. `unreadable()` finds those for a warning.
    """
    out: list[appinfo_mod.InstalledApp] = []
    for acf in sorted(steamapps.glob("appmanifest_*.acf")):
        try:
            app = appinfo_mod.read_appmanifest(acf)
        except OSError:
            continue
        if app.appid:
            out.append(app)
    return out


def unreadable(installed: Iterable[appinfo_mod.InstalledApp]) -> list[int]:
    """App ids whose manifest body could not be read.

    Worth surfacing. An entry with an id, no name and no depots is not a
    sparsely-populated app, it is a parse that returned nothing -- and a listing
    that shows it without comment reads as though Steam knows nothing about the
    game either.
    """
    return [a.appid for a in installed if not a.body_read]


def manifest_for_folder(steamapps: Path, folder: str) -> appinfo_mod.InstalledApp | None:
    """The manifest whose `installdir` is `folder`.

    Falls back to the only manifest in the library when none names this folder,
    and says so through the returned object's `source`.
    """
    wanted = folder.strip().lower()
    manifests = []
    for acf in sorted(steamapps.glob("appmanifest_*.acf")):
        try:
            app = appinfo_mod.read_appmanifest(acf)
        except OSError:
            continue
        if app.appid:
            manifests.append(app)
    for app in manifests:
        if app.installdir.strip().lower() == wanted:
            return app
    if len(manifests) == 1:
        only = manifests[0]
        only.source = f"{only.source} (only manifest in this library)"
        return only
    return None


def probe_folder(root: Path | str, appid: str = "") -> Found:
    """Work out which app `root` is, from whatever is written down in it."""
    root = Path(root).expanduser()
    found = Found(folder=str(root))
    if not root.is_dir():
        return found

    if appid:
        _record(found, appid, "marker")

    steam_settings = root / STEAM_SETTINGS_DIR
    for name in APPID_FILENAMES:
        for base in (root, steam_settings if steam_settings.is_dir() else root):
            candidate = base / name
            if not candidate.is_file():
                continue
            try:
                _record(found, candidate.read_text(encoding="utf-8", errors="ignore"),
                        f"file:{name}")
            except OSError:
                continue

    if steam_settings.is_dir():
        for rel in APPCACHE_NAMES:
            vdf_file = steam_settings / rel
            if not vdf_file.is_file():
                continue
            try:
                text = vdf_file.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            match = _APPID_RE.search(text)
            if _record(found, match.group(1) if match else None,
                       f"{STEAM_SETTINGS_DIR}/{rel}"):
                name_match = _NAME_RE.search(text)
                if name_match and not found.name:
                    found.name = name_match.group(1)

    configs_app = steam_settings / "configs.app.ini"
    if configs_app.is_file():
        try:
            text = configs_app.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            text = ""
        match = _INI_APPID_RE.search(text)
        _record(found, match.group(1) if match else None, "configs.app.ini")

    steamapps = find_steamapps(root)
    if steamapps is not None:
        found.steamapps = str(steamapps)
        # The folder a manifest's `installdir` names is the game folder, so when
        # the caller points at `common/` itself the name to match is its child.
        wanted = root.name
        if root.name.lower() == COMMON_DIR:
            kids = [p for p in root.iterdir() if p.is_dir()]
            wanted = kids[0].name if len(kids) == 1 else wanted
        app = manifest_for_folder(steamapps, wanted)
        if app is not None:
            label = Path(app.source).name if app.source else "appmanifest"
            if _record(found, app.appid, label) and app.name and not found.name:
                found.name = app.name

    if not found.name:
        stem = _exe_stem(root)
        if stem and stem.lower() not in GENERIC_STEMS:
            found.name = stem

    return found


def _exe_stem(root: Path) -> str:
    """The most plausible executable's stem, or "".

    Shallow first and biggest second: a launcher at the top is usually the real
    entry point, and within one directory the largest executable is the game
    rather than a redistributable stub someone dropped alongside it.
    """
    best: tuple[int, str] | None = None
    try:
        entries = sorted(root.glob("*.exe"))
    except OSError:
        return ""
    for exe in entries:
        try:
            size = exe.stat().st_size
        except OSError:
            continue
        if best is None or size > best[0]:
            best = (size, exe.stem)
    return best[1] if best else ""


# ------------------------------------------------- what the client already has

def steam_root(library: Path) -> Path:
    """The Steam root above a library, or the library itself.

    A library root *is* `<Steam>/steamapps`, so the client directory is its
    parent. There are things worth finding only there -- `config/stplug-in/*.lua`
    and `depotcache/` -- which a library-relative search would never reach.
    """
    lib = Path(library)
    return lib.parent if lib.name.lower() == "steamapps" else lib


def find_stplugin(steam_home: Path, appid: int) -> Path | None:
    """`config/stplug-in/<appid>.lua`, if the client has one.

    That is where a LuaTools-style pinning lua is installed, and it is worth
    looking for because it is a local statement about which depots belong to an
    app. Read only -- nothing here writes to a Steam directory, and
    `zakuro_cli.guard_destination` is what stops a download landing in one.
    """
    candidate = steam_home / "config" / "stplug-in" / f"{int(appid)}.lua"
    return candidate if candidate.is_file() else None


def stplugin_plan(steam_home: Path | str, appid: int) -> dict:
    """What the client's pinning lua for this app says, or why there is nothing.

    **This is the answer to "which build should I download", and it is a local
    fact that was sitting unread.** LuaTools installs a fix's `manifest` slot --
    the lua pinning the exact manifests the fix was cut against -- at
    `config/stplug-in/<appid>.lua`, which is what its own fix description tells
    you to do ("put the .lua file in steam/config/st-plugin"). For app 3768760
    that file pins manifest `7322178669849310269`, while a freshly generated
    download package pins `88787727931606958`; applying one fix to the other
    crashed the game with a fault at a fixed offset, and the two luas disagreeing
    was the entire cause.

    Never raises. Returns a dict either way, so a caller that is printing a
    listing does not have to guard every lookup:

        {"found": bool, "path": str, "appid": int, "depots": {depot: manifest},
         "note": str}

    `note` is why there is nothing, in words fit to print. It is a *missing* lua
    rather than an unreadable one on purpose: an unreadable one is a real finding
    and is named differently by the caller that cares.
    """
    import luatools

    empty = {"found": False, "path": "", "appid": int(appid), "depots": {},
             "note": ""}
    root = Path(steam_home).expanduser()
    path = find_stplugin(root, appid)
    if path is None:
        empty["note"] = (f"no lua at {root / 'config' / 'stplug-in' / f'{int(appid)}.lua'}")
        return empty
    try:
        plan = luatools.read_lua(path)
    except (OSError, ValueError) as exc:
        empty["path"] = str(path)
        empty["note"] = f"{path} could not be read: {exc}"
        return empty
    empty.update(found=True, path=str(path), appid=plan.appid or int(appid),
                 depots=dict(plan.depots))
    if not plan.depots:
        empty["note"] = (f"{path} pins no manifest -- it names depots but no "
                         f"build, so it will not say which one to fetch")
    return empty


def _manifest_of(path: Path) -> int:
    import luatools

    try:
        return luatools.from_manifest_name(path.name)[1]
    except ValueError:
        return 0


def cached_manifest_paths(steam_home: Path) -> dict[int, list[Path]]:
    """depot id -> every cached manifest file for it.

    Only the filenames are read. The contents are an opaque serialised listing --
    see `luatools.from_manifest_name` for why guessing at that layout is worse
    than handing the file to the tool that understands it.
    """
    import luatools

    out: dict[int, list[Path]] = {}
    cache = steam_home / "depotcache"
    if not cache.is_dir():
        return out
    for entry in sorted(cache.glob("*.manifest")):
        try:
            depot, _manifest = luatools.from_manifest_name(entry.name)
        except ValueError:
            continue
        out.setdefault(depot, []).append(entry)
    return out


def depotcache_manifests(steam_home: Path) -> dict[int, int]:
    """depot id -> a manifest id, from the manifests Steam has cached.

    Steam writes each manifest it fetches into `depotcache/` as
    `<depot>_<manifest>.manifest`, which makes that folder a record of builds this
    account has *already obtained* -- the closest local answer to "which builds
    can I still get", and the input that makes a re-fetch possible for a version
    Steam no longer advertises.

    A depot can have several cached manifests whose ids are not ordered by time,
    so one is returned per depot and `cached_manifest_paths` is there for when all
    of them matter.
    """
    out: dict[int, int] = {}
    for depot, paths in cached_manifest_paths(steam_home).items():
        if paths:
            out[depot] = _manifest_of(paths[-1])
    return out
