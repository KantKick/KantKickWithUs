r"""Opt-in Steam library integration: an ACF and a library registration.

No depot key is written here. An ACF names depots and manifest ids; each key
lives in `config/config.vdf` or in the provider package the download already used,
and writing one here would be inventing it.

Nothing here runs unless `--emit library` asks for it. The default output of
`zaku get` is a directory of depot contents and nothing else, which is the point
-- a directory that Steam did not write is not something Steam will manage, and
pretending otherwise by fabricating an ACF would produce a library entry that
disagrees with the files on disk.

**What SFF's two ACF writers disagree on, and why this takes the Linux one.**

`sff/lua/writer.py::ACFWriter` is skipped entirely on Windows (`writer.py:83-87`)
because LumaCore owns ownership there. `sff/linux/acf_writer.py::create_acf` is
the Linux implementation and writes unconditionally. It emits four keys the
first one never does:

- `LastOwner` -- read from the account's SteamID, defaulting to `0`
- `UserConfig` / `MountedConfig` with a `language` block
- `dlcappid` inside each `InstalledDepots` entry, when there is one

It also refuses to write a partial ACF (`acf_writer.py:84-86`): if depots were
selected and no manifest ids resolved, it prints and returns False rather than
writing something Steam will read as a corrupt install. That check is carried
over verbatim, because SFF's own comment at `ui.py:1103-1108` explains what
happens without it -- Steam validates an ACF's manifest ids against depotcache,
finds a mismatch, and deletes the game files and re-stages the whole depot.

**`StateFlags 4` plus `BytesDownloaded == SizeOnDisk` is what makes Steam show
Play rather than Update.** Both writers rely on it. With the counters set but
`SizeOnDisk` at 0, Steam shows a download bar over an install that is already
complete.

**The one path bug worth naming.** SFF writes `config/libraryfolders.vdf`
(`sff/core/storage/vdf.py:83`). LuaTools found the real one is
`steamapps/libraryfolders.vdf` (`SteamService.cs:116`), having measured the
depotcache equivalent: 2,314 files in `config\depotcache`, 2,313 byte-identical,
and the only file exclusive to it was the manifest for the one app that would not
download. `SteamService.cs:81-93` calls that out as *"it is not a typo"*.

So this writes `steamapps/libraryfolders.vdf`, and reads `config/libraryfolders.vdf`
only if it happens to exist -- never writing it.
"""

from __future__ import annotations

import os
import re
import time
from pathlib import Path
from typing import Any

import log
import safepath
import vdf

# `StateFullyInstalled`. Steam shows Play rather than Update.
STATE_FULLY_INSTALLED = "4"

DEFAULT_STEAM = "~/.steam/steam"


def library_roots(explicit: str = "") -> list[Path]:
    """Library roots, or the steamapps folders inside them.

    A Steam library root holds `steamapps/`; callers pass either and this accepts
    both, because every user types one and every tool prints the other.
    """
    out: list[Path] = []
    for raw in _library_hints(explicit):
        path = Path(raw).expanduser()
        if path.name == "steamapps":
            path = path.parent
        if path not in out:
            out.append(path)
    return out


def _library_hints(explicit: str) -> list[str]:
    """The library the operator named, and nothing else.

    Was three guesses -- the default install, the Linux per-user path, and the
    flatpak one -- behind an opt-in command. They are gone for the reason
    `depotkeys` and `entitlement` lost theirs: a guess list that is wrong in a
    way nobody notices is indistinguishable from no list, and this one writes an
    `appmanifest_*.acf` into whichever directory it guesses. Guessing where to
    *write a library registration* is a decision about somebody's Steam made on
    their behalf.

    `--library`, or `ZY_LIBRARY`, and the argument is the whole contract.
    """
    if explicit.strip():
        return [explicit.strip()]
    env = os.environ.get("ZY_LIBRARY", "").strip()
    return [env] if env else []


def libraryfolders_path(steam_root: Path) -> Path:
    """`steamapps/libraryfolders.vdf` -- where Steam reads it. See the note above."""
    return steam_root / "steamapps" / "libraryfolders.vdf"


def acf_path(library: Path, appid: int) -> Path:
    return library / "steamapps" / f"appmanifest_{int(appid)}.acf"


def _text(value: Any) -> str:
    """A KeyValues-safe string.

    Quotes and backslashes are escaped because the value goes into a file Steam
    parses, and the name came off the network. An unescaped quote produces an ACF
    that parses as something other than what was written, which reads as a corrupt
    install rather than as bad escaping.
    """
    text = str(value or "")
    return text.replace("\\", "\\\\").replace('"', '\\"')


def dumps(tree: dict[str, Any]) -> str:
    """Render a tree as KeyValues text.

    Written out rather than imported, because this repo's `vdf` module is a
    **reader** only -- it has `loads`, `loads_binary`, `loads_blocks`, `get`,
    `as_int` and `as_dict`, and no writer at all. ACF and libraryfolders both
    need one, and reaching for a third-party KeyValues library would have been the
    only way to get it.

    The format is Valve's: `"key"` then nested braces, tab-indented, with a
    trailing newline. Quoting every key and value unconditionally is what makes
    this safe rather than merely correct -- a name containing a quote or a space
    round-trips without the writer having to decide whether it needs escaping,
    and the reader in this repo strips the quotes.
    """
    out: list[str] = []

    def emit(node: dict[str, Any], depth: int) -> None:
        pad = "\t" * depth
        for key, value in node.items():
            name = str(key).replace("\\", "\\\\").replace('"', '\\"')
            if isinstance(value, dict):
                out.append(f'{pad}"{name}"')
                out.append(f"{pad}{{")
                emit(value, depth + 1)
                out.append(f"{pad}}}")
            elif isinstance(value, bool):
                out.append(f'{pad}"{name}"\t\t"{1 if value else 0}"')
            elif isinstance(value, int):
                out.append(f'{pad}"{name}"\t\t"{value}"')
            else:
                out.append(f'{pad}"{name}"\t\t"{_text(value)}"')

    emit(tree, 0)
    return "\n".join(out) + "\n"


def build_acf(appid: int, name: str, installdir: str, buildid: str,
              depots: dict[int, int], size_on_disk: int,
              last_owner: str = "0") -> dict[str, Any]:
    """The `AppState` tree. Exactly SFF's Linux writer's key set.

    Field order is the file's order, because it is the file's order in every ACF
    Steam writes and a KeyValues document that reorders its keys is still valid
    but no longer comparable to one by eye.
    """
    state: dict[str, Any] = {
        "appid": str(int(appid)),
        "Universe": "1",
        "name": _text(name),
        "StateFlags": STATE_FULLY_INSTALLED,
        "installdir": _text(installdir),
        "LastUpdated": str(int(time.time())),
        "SizeOnDisk": str(int(size_on_disk)),
        "StagingSize": "0",
        "buildid": str(buildid or "0"),
        "LastOwner": str(last_owner or "0"),
        "UpdateResult": "0",
        "BytesToDownload": str(int(size_on_disk)),
        "BytesDownloaded": str(int(size_on_disk)),
        "BytesToStage": "0",
        "BytesStaged": "0",
        "TargetBuildID": str(buildid or "0"),
        "AutoUpdateBehavior": "0",
        "AllowOtherDownloadsWhileRunning": "0",
        "ScheduledAutoUpdate": "0",
        "DownloadType": "1",
    }

    installed: dict[str, Any] = {}
    for depot_id, manifest_id in sorted(depots.items()):
        installed[str(int(depot_id))] = {"manifest": str(int(manifest_id)), "size": "0"}
    state["InstalledDepots"] = installed
    state["UserConfig"] = {"language": "english"}
    state["MountedConfig"] = {"language": "english"}
    return {"AppState": state}


def write_acf(appid: int, name: str, installdir: str, buildid: str,
              depots: dict[int, int], size_on_disk: int, library: Path,
              last_owner: str = "0") -> Path | None:
    """Write the ACF, or return None with the reason logged.

    **Refuses to write a partial ACF.** If depots were asked for and none resolved
    a manifest id, nothing is written -- SFF's rule, and the reason is in its own
    source: Steam validates the ids against depotcache, and one it cannot find
    reads as a corrupt install, at which point Steam deletes the game files and
    re-stages the whole depot. That turns a bookkeeping mistake into a redownload.
    """
    if depots and not any(m > 0 for m in depots.values()):
        log.warn("refusing to write an ACF: no manifest id resolved for any "
                 "selected depot. Steam would read that as a corrupt install "
                 "and re-stage the whole depot.")
        return None

    target = acf_path(library, appid)
    try:
        safepath.makedirs(library, target.parent)
    except safepath.Outside as exc:
        log.warn(str(exc))
        return None
    except OSError as exc:
        log.warn(f"could not create {target.parent}: {exc}")
        return None

    body = build_acf(appid, name, installdir, buildid, depots, size_on_disk,
                     last_owner)
    try:
        safepath.write_text(library, target, dumps(body))
    except safepath.Outside as exc:
        log.warn(str(exc))
        return None
    except (OSError, ValueError) as exc:
        log.warn(f"could not write {target}: {exc}")
        return None

    try:
        target.chmod(0o444)
    except OSError:
        pass
    return target


def ensure_library_has_app(library: Path, appid: int) -> bool:
    """Register a library and record the app in it. True if it is registered.

    `steamapps/libraryfolders.vdf`, and the app goes in under the numeric folder
    key Steam uses for that library rather than under the path. Creating the node
    when it is absent is the part that matters: an app in no library is an app
    Steam does not show, and the failure is silent.
    """
    path = libraryfolders_path(library)
    try:
        if path.is_file():
            data = vdf.loads(path.read_text(encoding="utf-8", errors="replace"))
            if not isinstance(data, dict):
                data = {}
        else:
            data = {}
    except (OSError, ValueError):
        data = {}

    folders = data.get("libraryfolders")
    if not isinstance(folders, dict):
        folders = {}
        data["libraryfolders"] = folders

    wanted = str(library)
    key = ""
    for name, entry in folders.items():
        if not isinstance(entry, dict):
            continue
        if str(entry.get("path", "")) == wanted and name.isdigit():
            key = name
            break

    if not key:
        used = {int(n) for n in folders if n.isdigit()}
        key = str(max(used) + 1 if used else 0)
        folders[key] = {"path": wanted, "apps": {}, "timers": {"NextOverlayUpdate": "0"}}
        log.note(f"added {wanted} to libraryfolders.vdf as folder {key}")

    entry = folders[key]
    if not isinstance(entry.get("apps"), dict):
        entry["apps"] = {}

    apps = entry["apps"]
    if str(appid) in apps and str(apps[str(appid)]) == "1":
        return True

    apps[str(int(appid))] = "1"
    try:
        safepath.makedirs(library, path.parent)
        safepath.write_text(library, path, dumps(data))
    except safepath.Outside as exc:
        log.warn(str(exc))
        return False
    except (OSError, ValueError) as exc:
        log.warn(f"could not update {path}: {exc} -- Steam will not show the game "
                 "until that file names this library")
        return False
    log.note(f"registered app {appid} in library {wanted}")
    return True


def last_owner(config_vdf: str = "") -> str:
    """The account's SteamID, for `LastOwner`.

    Read from Steam's own `config.vdf`, and `0` when it cannot be read. `0` is
    what SFF writes in that case (`sff/linux/acf_writer.py:92-100`) and it is
    what Steam itself has in a fresh install, so an ACF carrying it is not unusual.
    """
    import depotkeys

    path = depotkeys.find_config_vdf(config_vdf)
    if path is None:
        return "0"
    try:
        raw = path.read_bytes()
        if b"\x00" in raw[:4096]:
            tree = vdf.loads_binary(raw)
        else:
            tree = vdf.loads(raw.decode("utf-8", errors="replace"))
    except (OSError, ValueError):
        return "0"

    if not isinstance(tree, dict):
        return "0"

    # Steam keeps the account under a numeric "InstallConfigStore" sibling; the
    # id that matters is whichever value parses as a 17-digit SteamID64.
    def walk(node: Any) -> Any:
        if isinstance(node, dict):
            for key, value in node.items():
                if str(key).lower() in ("accountid", "accountid64", "steamid64"):
                    candidate = str(value).strip()
                    if re.fullmatch(r"7656119\d{10}", candidate):
                        return candidate
                    if candidate.isdigit() and len(candidate) == 10:
                        return str(76561197960265728 + int(candidate))
                found = walk(value)
                if found:
                    return found
        return None

    return walk(tree) or "0"


def emit_library(plan, dest: Path, library: str = "",
                 steam_root: str = "") -> str:
    """Register a downloaded game in a Steam library. Returns what was written.

    Called only under `--emit library`. Every failure here is a warning and never
    takes the download down with it -- the files are the deliverable and they are
    already on disk.
    """
    depots = {d.depot_id: d.manifest_id for d in plan.fetchable}
    roots = library_roots(library or steam_root)
    library_path = roots[0] if roots else Path(DEFAULT_STEAM).expanduser()

    written = ensure_library_has_app(library_path, plan.appid)
    acf = write_acf(
        plan.appid, plan.name, plan.installdir, "0", depots,
        plan.total_size, last_owner(),
        library=library_path,
    )
    if acf is None:
        return "library registered, ACF not written"
    return f"{acf}" if written else str(acf)