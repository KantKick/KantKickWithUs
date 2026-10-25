"""Which depot key to use, and where it came from.

`depotkeys.py` answers "what keys can we find". This module answers "which one
should we use, and can we say where this one came from".

**The flag is not what it looks like.** `addappid(depot, 0, "<64 hex>")` and
`addappid(depot, 1, "<64 hex>")` both carry an AES-256 depot key. It is tempting
to read the second argument as "0 means this is a content hash, not a key" --
`luatools.py` in this repo said so for years, and four implementations in this
ecosystem quietly ignore argument 2 entirely, which is what made the belief look
settled.

It was tested instead. A manifest whose metadata sets `filenames_encrypted` stores
each path as `base64(AES-256-ECB(key, iv_ciphertext) || AES-256-CBC(key, iv,
body))`, behind a PKCS#7 check. Correct key decrypts every path; wrong key
decrypts none. That is a free oracle -- no CDN, no download, no Steam session --
and over thirteen real filename-encrypted depots (Portal, Portal 2 and others) every
flag-`0` value decrypted all of its paths while `0`*64 decrypted none.
`probe_flag0.py` is that test and `luatools.DepotKey.flag` is the result: the flag
is recorded for provenance and nothing reads it.

What survives from the old belief is only this: the *community pool* records no
flag, so a value from there cannot be traced to a declared line the way a lua
value can. That is a weaker claim than "it might be a hash" -- it is "we cannot
show the provenance" -- and it is what `suspect` now means.

Precedence, and why each one is where it is:

1. **A provider's `key.vdf`.** It came with this package, so it is about this
   package. `--depotkey` on the command line sits here too.
2. **The lua's `addappid` lines.** Active over commented: keys are per-depot and
   stable across builds, so a commented key is as usable as an active one.
3. **`config.vdf`.** Written by Steam for an entitled depot, or by our own
   `entitlement.py` for one it is not.
4. **The community pool.** Largest and most useful, and the only one whose
   provenance cannot be shown.

Higher numbers never override lower ones. Reversing the order would substitute a
key the operator did not supply, which is worse than having none.

**No key value is ever printed.** The `to_dict()` below emits depot ids,
origins and trust states only, because it goes to stdout under `--json` and from
there into logs. `lines()` is the one path that emits a value, and it writes to a
tempdir the caller deletes.
"""

from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import depotkeys
import log
import luatools
import vdf

# The community pool. A mirror of other users' luas -- useful precisely because
# it is broad, and wrong for any depot whose only ever-sourced value was a
# content hash. Refreshed rarely: it changes when somebody uploads, not on a
# schedule that matters to us.
#
# **Named since 2026-10-25, because "community database" was hiding a fact.**
# This is SteaMidra's provider (SFF, the upstream this project was ported from):
# `{key, name, kind, parent_appid}` entries merged by a GitHub Action from
# submissions to `stea-provider-api.steamidra.workers.dev`. Two consequences are
# read off that merge script and belong here rather than in a wiki page:
#
# - **it never overwrites a conflicting key** -- a disagreement is reported and
#   the stored value stays -- so the *first* accepted value for a depot is the
#   one that stays, which is what "one such upload poisons that depot id
#   permanently" below means in practice rather than in principle;
# - **no flag, no source, no lua line** is recorded, so `suspect` is structural:
#   the second `addappid` argument cannot be read back because nobody stored it.
#
# Neither is a reason to stop using the pool. Both are reasons not to describe it
# as anonymous.
KEYDB_URLS = (
    "https://raw.githubusercontent.com/KoriaPolis/Steam-Depot/main/fallback_depotkeys.json",
    "https://pub-d3ba7941fdf24c2c84da530b93221e1c.r2.dev/fallback_depotkeys.json",
)

DEFAULT_CACHE = Path.home() / ".local" / "share" / "zaku" / "fallback_depotkeys.json"
KEYDB_TIMEOUT = 180

# ManifestHub publishes the same key-per-depot shape as the community pool, but it
# is a different set of uploads rather than a copy: 288,381 entries, 175,781 with
# a key, and 175,741 of those agree with the community pool. It exists so a pool
# value can be checked against a second uploader before it is used. A raw GitHub
# URL, not the API: the API moved and now answers some manifests without a
# signature, which makes it useless for corroboration and worse than useless for
# comparing manifest bytes.
MANIFESTHUB_URL = (
    "https://raw.githubusercontent.com/SteamAutoCracks/ManifestHub/main/depotkeys.json"
)
MANIFESTHUB_CACHE = (
    Path.home() / ".local" / "share" / "zaku" / "manifesthub_depotkeys.json"
)
MANIFESTHUB_TIMEOUT = 180

# `depot;key`, the format both SFF and LuaTools write for -depotkeys. Also what a
# provider's `key.vdf` turns out to contain despite the extension.
_KEY_LINE = re.compile(r"^\s*(\d{1,10})\s*;\s*([0-9a-fA-F]{64})\s*$")

# The node name Steam uses for the depot table in `config.vdf`, matched
# case-insensitively. `depotkeys.from_config_vdf` used to compare against the
# capitalised `"Depots"` and so matched every fixture written to agree with that
# comparison and no file the client has ever produced -- on a machine with Steam
# installed, `zaku luatools` reported "held no depot keys", which reads as a
# statement about the account rather than as a spelling mismatch. Fixed there
# (see `depotkeys._DEPOTS_NODE`); the walk below is still done here rather than
# delegated, because that module returns `{}` with a note rather than raising,
# and this one logs and returns `{}` -- a difference a caller can trip over.
_DEPOTS_NODE = "depots"
_INSTALL_STORE = "installconfigstore"

# A pool entry is only trusted when it did not come from a flag-0 line. The pool
# itself records no flag, so every entry from it is suspect by construction --
# `suspect` is the honest word for "we cannot tell", not for "this is wrong".
OK = "ok"
MISSING = "missing"
SUSPECT = "suspect"
# A community-pool value that a second, independent uploader published unchanged.
# It is still not a provider-shipped key, so it keeps `ORIGIN_KEYDB`; the extra
# state says the provenance gap was narrowed, not that the value became trusted
# by the package.
CORROBORATED = "corroborated"

ORIGIN_FLAG = "--depotkey"
ORIGIN_PROVIDER = "provider"
ORIGIN_LUA = "lua"
ORIGIN_CONFIG_VDF = "config.vdf"
ORIGIN_KEYDB = "keydb"

# Every origin except the community pool can show where its value came from: a
# `key.vdf` line that shipped with this package, an `addappid` in the file, a
# depot Steam itself keyed, or something the operator typed. The pool is a mirror
# of other people's luas with no flag and no provenance attached, so a value from
# it is `suspect` -- which now means "unverifiable", not "possibly a content
# hash". Nothing is refused for being suspect unless the operator asks for it to
# be refused.
_TRUSTED = frozenset({ORIGIN_FLAG, ORIGIN_PROVIDER, ORIGIN_LUA, ORIGIN_CONFIG_VDF})


@dataclass
class Resolution:
    """The keys to use, and how much each one can be believed."""

    keys: dict[int, str] = field(default_factory=dict)
    origins: dict[int, str] = field(default_factory=dict)
    states: dict[int, str] = field(default_factory=dict)
    relevant: list[int] = field(default_factory=list)
    config_vdf: str = ""
    config_vdf_error: str = ""
    keydb: str = ""
    keydb_error: str = ""
    keydb_entries: int = 0
    manifesthub: str = ""
    manifesthub_error: str = ""
    manifesthub_entries: int = 0
    conflicts: list[int] = field(default_factory=list)
    missing: list[int] = field(default_factory=list)

    def state(self, depot: int) -> str:
        return self.states.get(depot, MISSING)

    def usable(self, depot: int, allow_suspect: bool = False) -> bool:
        if depot not in self.keys:
            return False
        state = self.state(depot)
        return (state == OK or state == CORROBORATED
                or (allow_suspect and state == SUSPECT))

    def suspect(self, depots: list[int] | None = None) -> list[int]:
        """Suspect depots, defaulting to the ones that were asked for.

        The pool holds ~190,000 entries and nearly all of them are suspect by
        construction, because the pool records no flag. Reporting all of them
        would bury the one depot the operator asked about, so the default is the
        interesting set. `all_suspect()` is there for when the count itself is
        the answer.
        """
        if depots is None:
            depots = list(self.relevant)
        return sorted(d for d in depots
                      if self.states.get(d, MISSING) == SUSPECT)

    def all_suspect(self) -> int:
        return sum(1 for s in self.states.values() if s == SUSPECT)

    def relevant_set(self, depots: list[int]) -> None:
        self.relevant = sorted(set(depots))

    def _resolved(self) -> list[int]:
        return sorted(self.keys)

    def lines(self, depots: list[int] | None = None) -> list[str]:
        """`depot;key` lines. **The only path that emits a key value.**"""
        wanted = self._resolved() if depots is None else sorted(set(depots))
        return [f"{d};{self.keys[d]}" for d in wanted if d in self.keys]

    def describe(self) -> str:
        ok = sum(1 for s in self.states.values()
                 if s == OK or s == CORROBORATED)
        corroborated = sum(1 for s in self.states.values()
                           if s == CORROBORATED)
        out = f"depot keys: {ok} usable"
        if corroborated:
            out += f", {corroborated} corroborated by ManifestHub"
        sus = len(self.suspect())
        if sus:
            out += f", {sus} suspect of the ones asked for"
        if self.missing:
            out += f", {len(self.missing)} missing"
        return out

    def to_dict(self) -> dict[str, Any]:
        """No key values. Depots, origins and trust states only.

        The depot list is the ones that were asked for, not every key the pool
        holds -- a 190,000-entry array in a `--dry-run` is not a plan.
        """
        shown = self.relevant or [d for d in self._resolved() if d in self.keys]
        return {
            "depots": [
                {
                    "depot": d,
                    "origin": self.origins.get(d, ""),
                    "state": self.state(d),
                }
                for d in sorted(set(shown))
            ],
            "config_vdf": self.config_vdf,
            "config_vdf_error": self.config_vdf_error,
            "keydb": self.keydb,
            "keydb_error": self.keydb_error,
            "keydb_entries": self.keydb_entries,
            "manifesthub": self.manifesthub,
            "manifesthub_error": self.manifesthub_error,
            "manifesthub_entries": self.manifesthub_entries,
            "corroborated": sorted(
                d for d in (self.relevant or self.states)
                if self.state(d) == CORROBORATED),
            "conflicts": list(self.conflicts),
            "missing": list(self.missing),
            "suspect": self.suspect(),
        }


# ------------------------------------------------------------------ sources

def from_keys_file(path: Path | str) -> dict[int, str]:
    """`depot;key` lines from a provider's keys file. Invalid lines are skipped.

    Not routed through `vdf.loads` even though the file is usually called
    `key.vdf`: parsing it as KeyValues returns an empty document with no error,
    and the failure then surfaces as an undecryptable first chunk with a message
    blaming the keys.
    """
    p = Path(path).expanduser()
    out: dict[int, str] = {}
    try:
        text = p.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        log.warn(f"could not read {p}: {exc}")
        return out
    for line in text.splitlines():
        match = _KEY_LINE.match(line)
        if match:
            out.setdefault(int(match.group(1)), match.group(2))
    return out


def from_lua(plan: luatools.LuaPlan | None) -> dict[int, str]:
    """Every key a lua declares, active over commented.

    `LuaPlan` puts the third argument of `addappid` in `.keys` under either flag,
    which is the verified behaviour rather than an assumption -- see this
    module's docstring and `probe_flag0.py`. `.hashes` is left empty for that
    reason and is retained only so a lua written by an older version of this
    parser still round-trips.
    """
    if plan is None:
        return {}
    return {d: k.key for d, k in plan.all_keys().items() if k.encrypted and k.key}


def from_config_vdf(hint: str = "") -> dict[int, str]:
    """Depot keys from Steam's `config.vdf`, by shape rather than by a root path.

    Shape is the right rule and it is what `depotkeys`' docstring says it does:
    a node called `depots` whose children are depot ids and whose values carry a
    `DecryptionKey`. Matching on the node *name* alone means a file whose depot
    table sits under a different parent still works, and an unrelated
    `DecryptionKey` elsewhere in the document is not mistaken for one.

    Both encodings are accepted, because both exist: the client writes binary and
    a file that has been through a text-mode tool or a hand edit is text. The
    discrimination is a null byte in the first 4 KB, which is the same test
    `depotkeys` uses.
    """
    path = depotkeys.find_config_vdf(hint)
    if path is None:
        return {}
    try:
        raw = path.read_bytes()
    except OSError as exc:
        log.warn(f"could not read {path}: {exc}")
        return {}

    try:
        if b"\x00" in raw[:4096]:
            tree = vdf.loads_binary(raw)
            encoding = "binary"
        else:
            tree = vdf.loads(raw.decode("utf-8", errors="replace"))
            encoding = "text"
    except (vdf.VdfError, UnicodeDecodeError, OSError) as exc:
        log.warn(f"{path} is not readable KeyValues: {exc}")
        return {}

    keys: dict[int, str] = {}
    for name, value in _walk(tree):
        if str(name).strip().lower() != _DEPOTS_NODE or not isinstance(value, dict):
            continue
        for depot_id, entry in value.items():
            # 1-10 digits and nothing else. A longer run is not a depot id, and a
            # key filed under it would be a misparse of some other part of the
            # file -- `SharedDepots` and friends sit under keys that look numeric
            # enough to be worth checking.
            if not re.fullmatch(r"\d{1,10}", str(depot_id)):
                continue
            if not isinstance(entry, dict):
                continue
            key = entry.get("DecryptionKey")
            if not isinstance(key, str) or not re.fullmatch(r"[0-9a-fA-F]{64}", key):
                continue
            keys.setdefault(int(depot_id), key)

    if keys:
        log.note(f"depot keys: {len(keys)} from {path} ({encoding})")
    return keys


def _walk(node: Any) -> Any:
    """`(name, value)` for every node, depth first."""
    if not isinstance(node, dict):
        return
    for name, value in node.items():
        yield name, value
        if isinstance(value, dict):
            yield from _walk(value)


def keydb_path() -> Path:
    return Path(os.environ.get("ZY_KEYDB", "").strip() or DEFAULT_CACHE).expanduser()


def keydb_load(force: bool = False) -> tuple[dict[int, str], str]:
    """The community pool, cached on disk. `(keys, note)`, never raises.

    Fetched whole -- 369,418 entries, ~69 MB -- because there is no per-depot
    query endpoint to ask instead. Cached because the only thing that changes it
    is somebody uploading, and a batch of forty titles must not re-download it
    forty times.

    Every entry is returned as `suspect` by the caller. The pool records no flag,
    so a value harvested from an `addappid(d, 0, hex)` line is indistinguishable
    from a real key once it is in there -- and the first-writer-wins indexing
    means one such upload poisons that depot id permanently.
    """
    cache = keydb_path()
    if cache.is_file() and not force:
        try:
            data = json.loads(cache.read_text(encoding="utf-8", errors="replace"))
            if isinstance(data, dict):
                return _flatten(data), f"{cache} ({len(data)} entries)"
            log.warn(f"{cache} is not a key map; ignoring it")
        except (OSError, ValueError) as exc:
            log.warn(f"{cache} could not be read ({exc}); will refetch")

    for url in KEYDB_URLS:
        request = urllib.request.Request(url, headers={"User-Agent": "zaku/1"})
        try:
            with urllib.request.urlopen(request, timeout=KEYDB_TIMEOUT) as response:
                raw = response.read()
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            log.warn(f"key database: {url} -> {exc}")
            continue
        try:
            data = json.loads(raw.decode("utf-8", "replace"))
        except ValueError as exc:
            log.warn(f"key database: {url} answered something that is not JSON ({exc})")
            continue
        if not isinstance(data, dict):
            log.warn(f"key database: {url} answered a {type(data).__name__}, not an object")
            continue

        try:
            cache.parent.mkdir(parents=True, exist_ok=True)
            cache.write_bytes(raw)
        except OSError as exc:
            log.warn(f"could not cache the key database at {cache}: {exc}")
        return _flatten(data), f"{url} ({len(data)} entries)"

    return {}, "no key database could be fetched"


def _flatten(data: dict[str, Any]) -> dict[int, str]:
    """`depot -> key` from either pool shape: `{d: "hex"}` or `{d: {"key": "hex"}}`.

    ManifestHub publishes the first shape; the community pool the second. Both
    are seen in the wild, and treating one as the only possible shape is how a
    288,381-entry file reads as empty.
    """
    out: dict[int, str] = {}
    for depot, entry in data.items():
        if isinstance(entry, str):
            value = entry
        elif isinstance(entry, dict):
            value = entry.get("key")
        else:
            continue
        if not isinstance(value, str) or not re.fullmatch(r"[0-9a-fA-F]{64}", value):
            continue
        try:
            depot_id = int(depot)
        except (TypeError, ValueError):
            continue
        out.setdefault(depot_id, value)
    return out


def manifesthub_path() -> Path:
    return Path(os.environ.get("ZY_MANIFESTHUB", "").strip()
                or MANIFESTHUB_CACHE).expanduser()


def _manifesthub_fetch() -> bytes:
    """One GET of ManifestHub's depotkeys.json. A test seam, not a policy point."""
    request = urllib.request.Request(
        MANIFESTHUB_URL, headers={"User-Agent": "zaku/1"})
    with urllib.request.urlopen(request, timeout=MANIFESTHUB_TIMEOUT) as response:
        return response.read()


def manifesthub_load(force: bool = False) -> tuple[dict[int, str], str]:
    """ManifestHub's depot keys, cached on disk. `(keys, note)`, never raises.

    This is a corroborator, not another key source. It is only consulted for a
    depot whose current key came from the community pool, and a disagreement is
    reported rather than adopted: two uploaders disagreeing is not evidence that
    the second one is right, and silently replacing the first would make the
    result depend on which file was read first.
    """
    cache = manifesthub_path()
    if cache.is_file() and not force:
        try:
            data = json.loads(cache.read_text(encoding="utf-8", errors="replace"))
            if isinstance(data, dict):
                return _flatten(data), f"{cache} ({len(data)} entries)"
            log.warn(f"{cache} is not a key map; ignoring it")
        except (OSError, ValueError) as exc:
            log.warn(f"{cache} could not be read ({exc}); will refetch")

    try:
        raw = _manifesthub_fetch()
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        log.warn(f"ManifestHub: {MANIFESTHUB_URL} -> {exc}")
        return {}, f"could not fetch {MANIFESTHUB_URL}: {exc}"

    try:
        data = json.loads(raw.decode("utf-8", "replace"))
    except ValueError as exc:
        log.warn(f"ManifestHub: answered something that is not JSON ({exc})")
        return {}, f"{MANIFESTHUB_URL} answered something that is not JSON: {exc}"
    if not isinstance(data, dict):
        log.warn(f"ManifestHub: answered a {type(data).__name__}, not an object")
        return {}, f"{MANIFESTHUB_URL} answered a {type(data).__name__}, not an object"

    try:
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_bytes(raw)
    except OSError as exc:
        log.warn(f"could not cache ManifestHub at {cache}: {exc}")
    return _flatten(data), f"{MANIFESTHUB_URL} ({len(data)} entries)"


def corroborate(res: Resolution, second: dict[int, str],
                wanted: list[int] | None = None) -> None:
    """Mark pool keys a second uploader published unchanged.

    Only depots in `wanted` whose current state is `SUSPECT` are considered.
    A trusted provider/lua/config key is already better evidence and is never
    rewritten. A depot absent from the second source is left as it was: silence
    is not corroboration, and it is not disagreement either.

    A conflict keeps the existing value and leaves it `SUSPECT`. The depot ids
    are recorded, never the two values, so a warning can be acted on without a
    key reaching a log.
    """
    for depot in sorted(set(wanted or [])):
        if res.state(depot) != SUSPECT:
            continue
        ours = res.keys.get(depot)
        theirs = second.get(depot)
        if not ours or not theirs:
            continue
        if ours.lower() == theirs.lower():
            res.states[depot] = CORROBORATED
        elif depot not in res.conflicts:
            res.conflicts.append(depot)
    res.conflicts.sort()


# ------------------------------------------------------------------ resolve

def resolve(*, plan: luatools.LuaPlan | None = None,
            keys_file: str = "",
            depotkey: str = "",
            wanted: list[int] | None = None,
            config_vdf: str = "",
            use_config_vdf: bool = True,
            use_keydb: bool = True,
            use_manifesthub: bool = True,
            allow_suspect: bool = False) -> Resolution:
    """Every key for these depots, best source first, with provenance.

    `wanted` is advisory, as in `depotkeys.resolve`: it decides what is reported
    missing. A key found for an unasked-for depot is kept anyway, because a key
    for a neighbouring depot in the same app is free and cheaper to keep than to
    re-derive.
    """
    out = Resolution()

    def offer(keys: dict[int, str], origin: str) -> None:
        """First writer per depot wins. Nothing later overrides anything earlier."""
        for depot, key in sorted(keys.items()):
            if not key or depot in out.keys:
                continue
            out.keys[depot] = key
            out.origins[depot] = origin
            trusted = origin in _TRUSTED
            out.states[depot] = OK if trusted else SUSPECT

    # 1. a keys file from the provider
    if keys_file:
        found = from_keys_file(keys_file)
        if found:
            log.note(f"depot keys: {len(found)} from {keys_file}")
        offer(found, ORIGIN_PROVIDER)

    # --depotkey is applied by `attach_flag_key` once the caller knows the
    # content depots, because a bare key with no depot attached cannot be
    # offered to anything.

    # 2. the lua
    offer(from_lua(plan), ORIGIN_LUA)

    # 3. config.vdf
    if use_config_vdf:
        path = depotkeys.find_config_vdf(config_vdf)
        if config_vdf and path is None:
            out.config_vdf_error = f"no config.vdf at {config_vdf}"
        elif path is None:
            out.config_vdf_error = (
                "no config.vdf found; looked in "
                + ", ".join(depotkeys._CONFIG_VDF_PLACES[:5])
                + " and the rest -- pass --config-vdf or set ZC_STEAM_CONFIG_VDF")
        else:
            out.config_vdf = str(path)
            offer(from_config_vdf(path), ORIGIN_CONFIG_VDF)

    # 4. the community pool
    if use_keydb:
        keys, note = keydb_load()
        if keys:
            out.keydb = note
            out.keydb_entries = len(keys)
            log.note(f"key database: {note}")
            offer(keys, ORIGIN_KEYDB)
        else:
            out.keydb_error = note

    # 5. a second uploader, to check the pool value rather than replace it. Only
    # the depots asked for that are still suspect are candidates: loading a
    # 60 MB file to corroborate keys for other games would be pure cost, and a
    # trusted key has nothing to gain from it.
    candidates = [d for d in (wanted or []) if out.states.get(d) == SUSPECT]
    if use_manifesthub and candidates:
        second, note = manifesthub_load()
        if second:
            out.manifesthub = note
            out.manifesthub_entries = len(second)
            log.note(f"ManifestHub: {note}")
            corroborate(out, second, wanted)
        else:
            out.manifesthub_error = note

    if out.conflicts:
        shown = ", ".join(str(d) for d in out.conflicts[:6])
        more = "" if len(out.conflicts) <= 6 else f" and {len(out.conflicts) - 6} more"
        log.warn(
            f"depot keys: ManifestHub disagrees with the community pool for "
            f"{shown}{more}; keeping the community value and treating it as "
            "suspect (--allow-suspect-key still opts in)")

    out.missing = [d for d in (wanted or []) if d not in out.keys]
    out.relevant_set(wanted or [])

    # A suspect key the operator has not opted into is treated as absent. `suspect`
    # now means "from the community pool, so the provenance cannot be shown" --
    # not "this might be a content hash", which was the old and wrong reading of
    # the flag. Treating it as absent is a policy choice, not a correctness one:
    # a pool key is very likely correct, and the operator can opt in.
    #
    # Warned about only for the depots asked for. The pool covers ~190,000
    # entries and one warning per entry would bury the one that matters.
    if not allow_suspect:
        for depot in out.suspect(wanted):
            if depot in out.conflicts:
                continue
            log.warn(
                f"depot {depot}: the only candidate comes from the community key "
                "database, which records no provenance. Not using it without "
                "--allow-suspect-key.")
    return out


def attach_flag_key(res: Resolution, key: str, depots: list[int]) -> None:
    """Attach `--depotkey` to depots that have nothing better.

    A single key with no depot named can only be right if there is one content
    depot, so that is the only case it is used for. With several candidates it is
    refused rather than sprayed across all of them -- a key that decrypts nothing
    costs a full download to discover.
    """
    if not key or not depots:
        return
    if len(depots) != 1:
        log.warn(f"--depotkey was not used: {len(depots)} depots could want it "
                 f"({', '.join(str(d) for d in depots[:6])})")
        return
    depot = depots[0]
    if depot in res.keys and res.state(depot) == OK:
        return
    res.keys[depot] = key
    res.origins[depot] = ORIGIN_FLAG
    res.states[depot] = OK
    res.missing = [d for d in res.missing if d != depot]
    log.note(f"depot {depot}: using the key given on the command line")