"""Where a lua and its `.manifest` sidecars come from.

Three providers, one interface. A provider hands back a `Package` -- a lua file,
whatever manifest sidecars it could find, and a note about what it did -- and
nothing downstream ever learns which one ran. That is the whole reason this is a
module rather than three functions in the command layer: the provider is the one
part of this pipeline whose implementation is the operator's business, not the
tool's, and swapping it must not touch a line of the download logic.

**A local directory is a first-class provider, not a test fixture.** It is what
makes the rest of the pipeline verifiable: the same `Package` that Ryuu produces
can be produced from `~/Downloads/658620/`, and everything downstream is
identical. The live test and the offline test run the same code.

Three response shapes are in the wild and all three are handled here rather than
by the caller guessing:

- a bare lua (`file_type=lua`, DepotBox) -- text/plain
- a zip holding the lua plus `<depot>_<manifest>.manifest` -- Ryuu, Hubcap
- a `key.vdf` alongside them, which is **not** a VDF. It is `depot;key` lines
  with a misleading extension. SFF names its own copy `mistwalker_keys.vdf`
  while writing exactly that format; LuaTools calls the same thing
  `depotkeys_<guid>.txt`. Reading it as KeyValues yields an empty document and a
  later failure that blames the keys, so it is parsed as what it is.

**No provider is trusted to be right about what a depot key is.** See `keys.py`
for why that matters more than it sounds; the short version is that half of these
ecosystem's data sources cannot distinguish a key from a content hash.

Keys and tokens are read from the environment and never appear in a `Package`,
in `--json`, or in a log line. A `Provider` that fails returns `None` with a
human reason on stderr -- an outage at a third party is an ordinary outcome here,
not an exception.
"""

from __future__ import annotations

import io
import json
import os
import re
import shutil
import time
import urllib.error
import urllib.request
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

import fixauth
import log
import luatools
import manifest as manifest_mod
import steamapi

USER_AGENT = "zaku/1 (+https://localhost)"

RYUU_BASE = "https://generator.ryuu.lol"
HUBCAP_BASE = "https://hubcapmanifest.com/api/v1"

TIMEOUT = 60
HUBCAP_TIMEOUT = 120

# Ryuu answers a zip for the default and a bare lua for `file_type=lua`. Both
# were verified against a live key, and they are not the same content: the
# default pins `setManifestid` while `file_type=lua` comments it out. That
# difference is load-bearing rather than cosmetic -- see `plan.py`'s manifest
# precedence -- so the default is what a fetch asks for unless asked otherwise.
FILE_TYPE_ZIP = ""
FILE_TYPE_LUA = "lua"
FILE_TYPE_MANIFEST = "manifest"

_KEY_LINE = re.compile(r"^\s*(\d{1,10})\s*;\s*([0-9a-fA-F]{64})\s*$")


def env_ryuu_key() -> str:
    return os.environ.get("ZY_RYUU_KEY", "").strip()


def env_hubcap_key() -> str:
    return os.environ.get("ZY_HUBCAP_KEY", "").strip()


@dataclass
class Package:
    """What a provider hands back. Paths point at real files on disk."""

    lua: Path | None = None
    manifests: dict[int, Path] = field(default_factory=dict)
    appid: int = 0
    name: str = ""
    source: str = ""
    keys_file: Path | None = None
    notes: list[str] = field(default_factory=list)
    # Separate from `notes` because the two answer different questions and one
    # list cannot hold both honestly. `notes` is the inventory -- which sidecars
    # were found, what each claims -- and it reaches the operator through the plan
    # and `--json`. `warnings` is the small set of things that went sideways, and
    # it is what gets said out loud.
    #
    # They were one list, and that is how "more than one lua in
    # C:\Users\Mfree\Downloads; used 1481080.lua" came to be written down at the
    # exact moment it was the only thing that mattered, and then read by nobody.
    warnings: list[str] = field(default_factory=list)
    # Set **only** where the tool unpacked a downloaded body into a directory it
    # made itself. A `Local` provider pointed at a directory the operator owns
    # leaves it None, and that distinction is the whole safety property here:
    # `release` deletes what the tool made and nothing anyone else did.
    #
    # It is not cleaned up when the provider returns, because `manifests` holds
    # paths *into* it and the caller has not read them yet. A `finally` around
    # the unpack is the same bug with a smaller blast radius -- the sidecars are
    # gone and the download silently plans against manifests that are not there.
    workdir: Path | None = None

    def release(self) -> None:
        """Remove the directory this package was unpacked into, if we made one.

        Idempotent, and deliberately does nothing when `workdir` is None. Call it
        once the consumer is finished reading `manifests` and `lua`.
        """
        if self.workdir is None:
            return
        shutil.rmtree(self.workdir, ignore_errors=True)
        self.workdir = None

    def lua_text(self) -> str:
        if self.lua is None:
            return ""
        try:
            return self.lua.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            log.warn(f"could not read {self.lua}: {exc}")
            return ""

    def parsed(self) -> luatools.LuaPlan:
        return luatools.parse_lua(self.lua_text(), str(self.lua or ""), self.appid)

    def depot_manifests(self) -> dict[int, int]:
        """depot id -> manifest id, from the sidecars on disk.

        Read from the sidecar metadata, not from its filename, and only where the
        two agree. A sidecar whose contents contradict its name is a successful
        download of a build nobody asked for, which is the one outcome worth
        being paranoid about -- so a disagreement is reported and skipped rather
        than resolved in either direction.
        """
        out: dict[int, int] = {}
        for depot, path in sorted(self.manifests.items()):
            info = manifest_mod.read(path)
            if info is None:
                self.notes.append(
                    f"{path.name} does not parse; it cannot be checked against its name"
                )
                continue
            if info.depot_id != depot or info.manifest_id <= 0:
                self.notes.append(
                    f"{path.name} claims depot {info.depot_id} manifest "
                    f"{info.manifest_id}; not using it"
                )
                continue
            out[depot] = info.manifest_id
        return out

    def describe(self) -> str:
        return (f"app {self.appid} {self.name!r} from {self.source}: "
                f"{len(self.manifests)} manifest sidecar(s), "
                f"lua {'yes' if self.lua else 'no'}")

    def to_dict(self) -> dict[str, Any]:
        """No key values and no tokens. See `depotkeys.Resolution` for why."""
        return {
            "appid": self.appid,
            "name": self.name,
            "source": self.source,
            "lua": str(self.lua or ""),
            "manifests": {str(d): str(p) for d, p in sorted(self.manifests.items())},
            "depot_manifests": {str(d): m for d, m in sorted(self.depot_manifests().items())},
            "keys_file": str(self.keys_file or ""),
            "notes": list(self.notes),
            "warnings": list(self.warnings),
        }


class Provider(Protocol):
    name: str

    def fetch(self, appid: int, *, branch: str = "") -> Package | None: ...


class ProviderUnavailable(RuntimeError):
    """No usable provider: no key, or none configured."""


# ------------------------------------------------------------------ helpers

def _get(url: str, headers: dict[str, str], timeout: int = TIMEOUT) -> tuple[int, bytes] | None:
    """One GET. `(status, body)`, or None with the reason already logged.

    `None` is a normal answer throughout this module. A third party being down,
    rate-limiting, or answering 402 is an ordinary outcome of asking, and the
    caller needs to try the next provider rather than unwind.
    """
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, **headers})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return int(response.status), response.read()
    except urllib.error.HTTPError as exc:
        body = b""
        try:
            body = exc.read()
        except Exception:  # noqa: BLE001 - a failed error-body read is not the story
            pass
        log.warn(f"{url} -> HTTP {exc.code} {_snippet(body)}")
        return int(exc.code), body
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        log.warn(f"{url} -> {exc}")
        return None


def _snippet(body: bytes, limit: int = 160) -> str:
    text = body.decode("utf-8", "replace").strip()
    return text[:limit].replace("\n", " ")


def _looks_like_html(body: bytes) -> bool:
    """Cloudflare interstitials come back HTTP 200 with markup.

    Hubcap sits behind Cloudflare, so a 200 is not evidence of success. Sniffing
    the first characters is the only cheap check, and it is worth having: a JSON
    or zip parser handed markup produces a confusing message several layers away
    from the cause.
    """
    head = body[:256].lstrip().lower()
    return head.startswith(b"<!doctype") or head.startswith(b"<html")


def _read_key_lines(body: bytes) -> list[str]:
    """`depot;key` lines from a `key.vdf`, which is not a VDF.

    Deliberately not routed through `vdf.loads`. The extension says KeyValues and
    the contents say otherwise; parsing it as KeyValues returns an empty document
    with no error, and the failure then surfaces as an undecryptable first chunk
    with a message blaming the keys.
    """
    out: list[str] = []
    for line in body.decode("utf-8", "replace").splitlines():
        if _KEY_LINE.match(line):
            out.append(line.strip())
    return out


def _collect(root: Path, prefer: Path | None = None) -> Package:
    """Build a Package from a directory holding whatever a provider returned.

    Shared by every HTTP provider and by the local one, so what counts as a lua,
    a manifest or a keys file is defined once. `root` is not cleaned up here --
    the caller owns its lifetime, because `local` points at a directory the
    operator made and must survive.

    `prefer` is a lua the operator named explicitly, and it wins over whatever
    else the directory holds. It used to go the other way: naming
    `4019220.lua` in a folder that also held `1481080.lua` downloaded app
    1481080, wrote "more than one lua ... used 1481080.lua" into `notes`, and
    finished successfully. A guess dressed as a choice, on the one input the
    operator did not leave open.
    """
    # `workdir` is deliberately *not* set here. `_collect` cannot tell a
    # directory this tool unpacked a download into from one the operator pointed
    # at, and setting it for both made `Package.release` a candidate for
    # deleting somebody's own package folder -- which the check
    # "a directory the operator owns is never marked for removal" now pins.
    # The three providers that make the directory set it themselves.
    package = Package(source=str(root))

    found = sorted(root.glob("*.lua"))
    package.lua = prefer if prefer is not None else (found[0] if found else None)
    others = [p for p in found if p != package.lua]
    if others:
        package.warnings.append(
            f"{len(others)} more lua in {root} "
            f"({', '.join(p.name for p in others)}); used {package.lua.name}")

    for path in sorted(root.glob("*.manifest")):
        try:
            depot, manifest_id = luatools.from_manifest_name(path.name)
        except ValueError:
            package.notes.append(f"{path.name} is not named <depot>_<manifest>.manifest")
            continue
        if not manifest_mod.name_matches(path):
            package.notes.append(f"{path.name} is not named the way a manifest is named")
            continue
        package.manifests[depot] = path
        package.notes.append(f"sidecar {depot}_{manifest_id} ({manifest_id})")

    for name in ("key.vdf", "keys.vdf", "depotkeys.txt", "depotkeys.vdf"):
        candidate = root / name
        if candidate.is_file():
            package.keys_file = candidate
            break

    if package.lua is not None:
        stem = package.lua.stem
        if stem.isdigit():
            package.appid = int(stem)

    return package


def _unpack_zip(body: bytes, root: Path) -> tuple[Path, Path] | None:
    """Extract a provider zip into `root`, refusing traversal first.

    A provider zip arrives over HTTP and `extractall` will happily follow
    `../../etc/cron.d/whatever`. Members are checked first and the whole archive
    refused if one is wrong -- an archive containing a traversal is not an archive
    to be unpacking at all. Links and devices are refused too; neither has any
    business being in a manifest package.
    """
    root.mkdir(parents=True, exist_ok=True)
    try:
        archive = zipfile.ZipFile(io.BytesIO(body))
    except (zipfile.BadZipFile, OSError) as exc:
        log.warn(f"answer was not a readable zip: {exc}")
        return None

    with archive:
        for member in archive.infolist():
            name = member.filename.replace("\\", "/")
            if name.startswith("/") or name.startswith("../") or "/../" in name:
                log.warn(f"refusing {name}: it writes outside the destination")
                return None
            if any(part == ".." for part in name.split("/")):
                log.warn(f"refusing {name}: it writes outside the destination")
                return None
            # 0xA000 is S_IFLNK; the high 16 bits are the unix mode.
            mode = member.external_attr >> 16
            if mode and (mode & 0xF000) == 0xA000:
                log.warn(f"refusing {name}: links are not expected in a manifest package")
                return None
        try:
            archive.extractall(root)
        except (OSError, zipfile.BadZipFile) as exc:
            log.warn(f"could not unpack the archive: {exc}")
            return None

    lua = next(iter(sorted(root.glob("*.lua"))), None)
    if lua is None:
        log.warn("the archive held no .lua")
        return None
    return lua, root


def _discard(root: Path) -> None:
    """Remove a temporary package directory that no `Package` ever owned.

    The refusal paths in the providers. The success paths do not use this: they
    hand the directory to `Package.workdir`, because whoever asked for the
    package still has to read the sidecars out of it.
    """
    shutil.rmtree(root, ignore_errors=True)


# ------------------------------------------------------------------- ryuu

class Ryuu:
    """Ryuu's generator: `X-Auth-Key`, lua or zip, optional branch.

    Two response shapes and both are handled by `_collect` after unpacking:
    `file_type=lua` is bare text, the default is a zip. They are not the same
    content -- verified against a live key, the default pins `setManifestid` and
    the lua form comments it out -- so the default is what a plain fetch asks for.

    The three `/request*` endpoints are the escape hatch for a title whose current
    build is not on offer. They are exposed as subcommands rather than called
    automatically: requesting a build is an action with a cost and a rate limit,
    and something that ran unasked during a batch would be a surprise.
    """

    name = "ryuu"

    def __init__(self, key: str = "") -> None:
        # **Three sources, and the store is the third.** `fixauth.ryuu_key()`
        # reads `ZY_RYUU_KEY` and then the file, so an explicit argument still
        # wins, an exported variable still beats a file nobody remembers, and a
        # key pasted into the page -- which has no environment to export into --
        # is finally used by the driver rather than written and ignored.
        self.key = (key or fixauth.ryuu_key()).strip()

    def configured(self) -> bool:
        return bool(self.key)

    def _headers(self) -> dict[str, str]:
        return {"X-Auth-Key": self.key}

    def fetch(self, appid: int, *, branch: str = "",
              file_type: str = FILE_TYPE_ZIP) -> Package | None:
        if not self.key:
            log.warn("ryuu needs a key: set ZY_RYUU_KEY or pass --ryuu-key")
            return None

        url = f"{RYUU_BASE}/api/download/{int(appid)}"
        # `branch` is only sent when it is not public. Ryuu answers a public
        # download with `{"error":"Game not found"}` when the parameter is present
        # and empty -- which is what `branch=public` produces from a default of
        # `""` -- and that 404 reads exactly like "this title is not on offer".
        # A wrong branch and a missing game are different problems.
        query: list[str] = []
        if file_type:
            query.append(f"file_type={file_type}")
        if branch and branch != "public":
            query.append(f"branch={branch}")
        if query:
            url += "?" + "&".join(query)

        got = _get(url, self._headers())
        if got is None:
            return None
        status, body = got
        if status != 200:
            return None

        import tempfile

        root = Path(tempfile.mkdtemp(prefix="zaku-ryuu-"))
        if body[:2] == b"PK":
            if _unpack_zip(body, root) is None:
                _discard(root)
                return None
        else:
            text = body.decode("utf-8", "replace")
            if "addappid" not in text:
                log.warn(f"ryuu answer held no lua: {_snippet(body)}")
                _discard(root)
                return None
            (root / f"{int(appid)}.lua").write_text(text, encoding="utf-8")

        package = _collect(root)
        package.workdir = root
        package.appid = int(appid)
        package.source = "ryuu"
        package.name = _store_name(int(appid))
        return package

    def request(self, endpoint: str, appid: int, branch: str = "") -> str:
        """`request_update`, `request_game`, `request_branch`. Text result."""
        if not self.key:
            raise ProviderUnavailable("ryuu needs a key")
        url = f"{RYUU_BASE}/{endpoint}?appid={int(appid)}"
        if branch:
            url += f"&branch={branch}"
        got = _get(url, self._headers())
        if got is None:
            return ""
        status, body = got
        return body.decode("utf-8", "replace").strip() if status == 200 else ""

    def quota(self) -> str:
        return ""


# ----------------------------------------------------------------- hubcap

class Hubcap:
    """Hubcap's manifest library: `Bearer smm_...`, one ZIP per app.

    Quota-probed before a fetch, because a daily-limited endpoint that answers
    403 halfway through a batch is worse than one that says so up front. The quota
    is reported in `--dry-run` rather than discovered by failing.
    """

    name = "hubcap"

    def __init__(self, key: str = "") -> None:
        # `fixauth.hubcap_key()` is `ZY_HUBCAP_KEY` then the stored file, the
        # same order `ryuu_key()` documents. There was no store at all until the
        # page gained a field for it, which is why this class used to be
        # environment-only and says so when it has no key.
        self.key = (key or fixauth.hubcap_key()).strip()

    def configured(self) -> bool:
        return bool(self.key)

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.key}"}

    def check(self) -> dict[str, Any]:
        """Is this key good? Today's allowance when it is, the refusal when not.

        `/user/stats` is the one endpoint that answers without spending a manifest,
        which is why the quota probe and this are the same request. It differs
        from `quota()` in what a failure becomes: `quota()` returns `""`, because
        a picker has nothing useful to say about a rejected key, and this returns
        the server's own sentence, because a button that was pressed asking
        "does this work" has to answer.
        """
        if not self.key:
            return {"ok": False, "detail": "no Hubcap key is set, so there is "
                                            "nothing to ask"}
        got = _get(f"{HUBCAP_BASE}/user/stats", self._headers(), timeout=30)
        if got is None:
            return {"ok": False, "detail": f"could not reach {HUBCAP_BASE}"}
        status, body = got
        if _looks_like_html(body):
            return {"ok": False,
                    "detail": "Hubcap answered a web page rather than JSON, "
                              "which is Cloudflare rather than the API"}
        try:
            data = json.loads(body.decode("utf-8", "replace"))
        except ValueError:
            data = {}
        if not isinstance(data, dict):
            data = {}
        if status == 200:
            used, limit = data.get("daily_usage"), data.get("daily_limit")
            if used is None and limit is None:
                return {"ok": True, "detail": "the key is accepted"}
            return {"ok": True,
                    "detail": "accepted; today "
                              f"{used if used is not None else '?'}"
                              f"/{limit if limit is not None else '?'}"}
        said = str(data.get("detail") or data.get("error") or "")
        return {"ok": False,
                "detail": f"refused: HTTP {status}" + (f" {said}" if said else "")}

    def quota(self) -> str:
        """A one-line summary of today's allowance, or "" if unavailable."""
        if not self.key:
            return ""
        got = _get(f"{HUBCAP_BASE}/user/stats", self._headers(), timeout=30)
        if got is None:
            return ""
        status, body = got
        if status != 200 or _looks_like_html(body):
            return ""
        try:
            data = json.loads(body.decode("utf-8", "replace"))
        except ValueError:
            return ""
        if not isinstance(data, dict):
            return ""
        used, limit = data.get("daily_usage"), data.get("daily_limit")
        if used is None and limit is None:
            return ""
        return f"hubcap daily: {used if used is not None else '?'}/{limit if limit is not None else '?'}"

    def fetch(self, appid: int, *, branch: str = "") -> Package | None:
        if not self.key:
            log.warn("hubcap needs a key: set ZY_HUBCAP_KEY or pass --hubcap-key")
            return None

        got = _get(f"{HUBCAP_BASE}/manifest/{int(appid)}", self._headers(),
                   timeout=HUBCAP_TIMEOUT)
        if got is None:
            return None
        status, body = got
        if status != 200:
            return None
        if _looks_like_html(body):
            log.warn("hubcap returned a web page rather than an archive")
            return None

        import tempfile

        root = Path(tempfile.mkdtemp(prefix="zaku-hubcap-"))
        if _unpack_zip(body, root) is None:
            _discard(root)
            return None

        package = _collect(root)
        package.workdir = root
        package.appid = int(appid)
        package.source = "hubcap"
        package.name = _store_name(int(appid))
        return package


# ------------------------------------------------------------------ local

class Local:
    """A directory the operator already has. The reference implementation.

    Accepts the shapes a person actually ends up holding: the unzipped folder, a
    bare `.lua`, a single `.manifest`, or a `.zip`. This is what the 658620 test
    uses, and it is the reason the local and the live paths can be the same code
    path rather than two that merely look alike.
    """

    name = "local"

    def __init__(self, root: str = "") -> None:
        self.root = root

    def configured(self) -> bool:
        return bool(self.root)

    def quota(self) -> str:
        return ""

    def fetch(self, appid: int, *, branch: str = "") -> Package | None:
        spec = self.root or str(appid)
        source = Path(spec).expanduser()
        if not source.exists():
            log.warn(f"{source} does not exist")
            return None

        import tempfile

        if source.is_file() and zipfile.is_zipfile(source):
            root = Path(tempfile.mkdtemp(prefix="zaku-local-"))
            try:
                with zipfile.ZipFile(source) as archive:
                    for member in archive.infolist():
                        name = member.filename.replace("\\", "/")
                        if name.startswith("/") or "/../" in name or ".." in name.split("/"):
                            log.warn(f"refusing {name}: it writes outside the destination")
                            _discard(root)
                            return None
                    archive.extractall(root)
            except (zipfile.BadZipFile, OSError) as exc:
                log.warn(f"could not unpack {source}: {exc}")
                _discard(root)
                return None
            package = _collect(root)
            # The archive is the operator's; the directory it was unpacked into is
# ours. Only the second is ever removed.
            package.workdir = root
        elif source.is_dir():
            package = _collect(source)
        elif source.suffix.lower() == ".lua":
            # The named file, not the first one the folder happens to contain.
            # `_collect` still runs, because a package directory holds sidecars
            # and keys files that belong with this lua.
            package = _collect(source.parent, prefer=source)
        elif manifest_mod.name_matches(source):
            root = source.parent
            package = _collect(root)
            try:
                depot, manifest_id = luatools.from_manifest_name(source.name)
            except ValueError:
                log.warn(f"{source.name} is not named <depot>_<manifest>.manifest")
                return None
            package.manifests[depot] = source
        else:
            log.warn(f"{source} is not a lua, a manifest or a zip")
            return None

        if not package.appid:
            package.appid = int(appid)
        package.source = "local"
        if not package.name:
            package.name = _store_name(package.appid)
        return package


# ------------------------------------------------------------------ lookup

def _store_name(appid: int) -> str:
    """The store's name for an app id, or "" .

    Used only so a person can be told what they are about to download. The store
    is the authority on names; SteamDB is not consulted here because it is a
    scraping target with an anti-bot front, and a name is not worth that.
    """
    try:
        info = steamapi.app_details(int(appid))
    except Exception:  # noqa: BLE001 - a name is never worth an exception
        return ""
    return getattr(info, "name", "") if info else ""


def get(spec: str = "") -> Provider:
    """A provider by name, or the first configured one.

    `spec` of "" means "pick one": the first configured in the order the
    operator would reach for, which is ryuu then hubcap then local. An explicit
    name that has no key raises rather than silently falling back, because
    `--provider hubcap` with no key should say so rather than quietly do something
    else.
    """
    name = (spec or "").strip().lower()

    if name == "local":
        return Local()
    if name == "ryuu":
        provider = Ryuu()
        if not provider.configured():
            raise ProviderUnavailable("ryuu needs a key: set ZY_RYUU_KEY")
        return provider
    if name == "hubcap":
        provider = Hubcap()
        if not provider.configured():
            raise ProviderUnavailable("hubcap needs a key: set ZY_HUBCAP_KEY")
        return provider

    if name:
        raise ProviderUnavailable(
            f"unknown provider {name!r}; known: local, ryuu, hubcap")

    for candidate in (Ryuu(), Hubcap()):
        if candidate.configured():
            return candidate
    return Local()


def list_providers() -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for provider in (Ryuu(), Hubcap(), Local()):
        out.append({
            "name": provider.name,
            "configured": provider.configured(),
            "quota": provider.quota() or "",
        })
    return out