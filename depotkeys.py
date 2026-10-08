"""Deciding which depot keys are available, and where they came from.

This is the question the whole LuaTools pathway turns on, and it is worth being
precise about what answers it, because the honest answer is not "did you own
this game".

**A depot key is what proves ownership, not an account check.** DepotDownloader
can be run anonymously -- it logs on as an anonymous SteamKit session and asks
the CDN for content directly, with no licence check anywhere in the path. What
it cannot do without a key is *decrypt* a depot: the key is a 256-bit AES key
that Steam hands the Steam client for the depots of titles the account is
entitled to, and the client writes it to disk. So possession of the key is both
necessary and sufficient, and the two ways to have it are:

- **The lua file.** `addappid(<depot>, 1, "<64 hex>")` carries the key
  explicitly. This is what a LuaTools package supplies.
- **`config/config.vdf`.** The Steam client records the keys it has been given
  here, and it has one for every depot of every title the account owns -- which
  is the case the lua does not cover, and the case this module exists for.

**The lua wins where they disagree.** A key is per-depot and does not change
between builds of that depot, so this is not usually a conflict of truth; where
it is, the key in the package is the one the package was built to be used with,
and `config.vdf` is the fallback for the depots the package says nothing about.
Reversing that would silently substitute a key the requester did not supply.

**Nothing here decides whether a download is permitted.** Reading a key off a
local disk is not a licence check and this module does not pretend to be one: it
reports what keys are present so a download can proceed or fail with a reason,
and a key that is absent is reported as absent.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterator

import log
import vdf

# A depot key is AES-256, hex-encoded, so exactly 64 hex characters. Steam writes
# them in lower case and so does everything that has ever read them, so the
# pattern is anchored on hex only and case is left to whoever uses the match.
_KEY = re.compile(r"^[0-9a-fA-F]{64}$")

# Depot ids are 1 to 10 digits. The upper bound is not arbitrary: a value that
# long is not a depot id, and a key filed under it would be a misparse of some
# other part of config.vdf that happened to have a `DecryptionKey` in it.
_DEPOT = re.compile(r"^\d{1,10}$")

# The name of the depot table, matched case-insensitively because Steam spells it
# lowercase and comparing against a capitalised `"Depots"` matches every fixture
# written to agree with that comparison and no file the client has ever produced.
# It cost this module a real bug: on a machine with Steam installed, `zaku luatools`
# found no keys at all and said "held no depot keys", which reads as a statement
# about the account rather than as a spelling mismatch. `keys.py` carries the same
# constant and got it right, which is why that module walks the tree itself
# instead of delegating here.
_DEPOTS_NODE = "depots"

# **There is no list of places this tool looks.** That is the decision, not an
# omission, and it is a reversal of the eight paths this used to carry.
#
# The argument for the list was that a machine with Steam installed plainly has
# keys, and a search that misses them reports "held no depot keys", which reads
# as a statement about the account rather than about the search. True, and it is
# the wrong trade:
#
# - **Keys are per account.** Two PCs, same game, different accounts, different
#   answers. A search that finds a `config.vdf` makes the tool's behaviour depend
#   on who is logged in on the machine it happens to be on, which is exactly what
#   makes a result impossible to reproduce or explain later.
# - **The search cannot be right.** The list was `Program Files (x86)`, `Program
#   Files`, five Linux layouts and the macOS one. The machine this was built on
#   has Steam at `C:\Steam`, which is in none of them, so the search had never
#   once found a real install here -- the safety was accidental, and the bug was
#   real. A list that is wrong in a way nobody notices is worse than no list.
# - **The lua package carries the keys it needs**, and the community keydb covers
#   most of the rest. App 4019220 resolved from the lua, offline, on a machine
#   whose Steam this tool had never opened.
#
# So: `--config-vdf <path>`, or `ZC_STEAM_CONFIG_VDF`, and nothing else. Naming a
# file is a decision by the operator about their own machine. Guessing is a
# decision made on their behalf.
_CONFIG_VDF_PLACES: tuple[str, ...] = ()


@dataclass
class Resolution:
    """What was found, and what was wanted and not found."""

    keys: dict[int, str] = field(default_factory=dict)
    origins: dict[int, str] = field(default_factory=dict)
    config_vdf: str = ""
    config_vdf_error: str = ""
    missing: list[int] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        """What was found, **without the keys**.

        The values are decryption keys for depots the account is entitled to, and
        this dict goes on stdout under `--json`, where it can end up in a log, a
        pipe or a bug report. Which depots have a key, and where each came from,
        is what a reader or a script needs; the values only ever need to reach
        the `-depotkeys` file, and `lines()` is the only path that does that.
        """
        return {
            "depots": sorted(self.keys),
            "origins": {str(k): v for k, v in sorted(self.origins.items())},
            "config_vdf": self.config_vdf,
            "config_vdf_error": self.config_vdf_error,
            "missing": sorted(self.missing),
        }

    def lines(self) -> list[str]:
        """The `depot;key` lines a `-depotkeys` file holds.

        Deliberately not the key values in anything a caller is likely to print
        or log. `describe` and the result dict expose which depots have keys;
        the values themselves go in a file that is deleted after the run.
        """
        return [f"{depot};{key}" for depot, key in sorted(self.keys.items())]


def find_config_vdf(hint: str = "") -> Path | None:
    """A `config.vdf` to read, or `None`.

    `hint` first, so somebody whose Steam lives somewhere unusual can say so
    rather than this guessing. `--config-vdf` and `ZC_STEAM_CONFIG_VDF` both
    arrive here; a hint that does not exist is an error rather than a silent
    fallback, because falling back would answer a different question than the
    one asked and report it as though it were the answer.
    """
    if hint:
        path = Path(hint).expanduser()
        return path if path.is_file() else None
    env = os.environ.get("ZC_STEAM_CONFIG_VDF", "").strip()
    if env:
        path = Path(env).expanduser()
        return path if path.is_file() else None
    for place in _CONFIG_VDF_PLACES:
        candidate = Path(place).expanduser()
        if candidate.is_file():
            return candidate
    return None


def _walk(node: Any) -> Iterator[tuple[str, Any]]:
    """Every `(name, value)` in the tree, depth first."""
    if not isinstance(node, dict):
        return
    for name, value in node.items():
        yield name, value
        if isinstance(value, dict):
            yield from _walk(value)


def from_config_vdf(path: Path | str) -> tuple[dict[int, str], str]:
    """Depot keys recorded in a `config.vdf`, and a note about what happened.

    Returns `({}, reason)` rather than raising for every failure, because
    "there are no keys here" and "this file is unreadable" are different
    answers and the caller has to be able to say which. A missing key for a
    depot the lua *did* supply is not a failure at all, which is why this is
    additive rather than authoritative.

    The rule is Steam's shape: a `depots` object whose child keys are depot ids
    and whose value is a `DecryptionKey`. Matched by that shape rather than by
    a path from the root, so a Steam install with a different nesting still
    works, and so an unrelated object elsewhere in the file that happens to
    hold a `DecryptionKey` is not mistaken for one. The node name is compared
    case-insensitively -- see `_DEPOTS_NODE`, and the bug it was added for.
    """
    p = Path(path).expanduser()
    try:
        raw = p.read_bytes()
    except OSError as exc:
        return {}, f"cannot read {p}: {exc}"

    # Both encodings are accepted because both exist in the wild: the Steam
    # client writes binary, and a config.vdf that has been through a text-mode
    # tool or a hand edit may be text. `loads_binary` refuses a document with no
    # null bytes and says so, which is exactly the discrimination wanted here.
    try:
        if b"\x00" in raw[:4096]:
            tree = vdf.loads_binary(raw)
            encoding = "binary"
        else:
            tree = vdf.loads(raw.decode("utf-8", errors="replace"))
            encoding = "text"
    except (vdf.VdfError, UnicodeDecodeError) as exc:
        return {}, f"{p} is not readable KeyValues: {exc}"

    keys: dict[int, str] = {}
    tables = 0
    for name, value in _walk(tree):
        if str(name).strip().lower() != _DEPOTS_NODE or not isinstance(value, dict):
            continue
        tables += 1
        for depot_id, entry in value.items():
            if not _DEPOT.match(depot_id) or not isinstance(entry, dict):
                continue
            key = entry.get("DecryptionKey")
            if not isinstance(key, str) or not _KEY.match(key):
                continue
            keys.setdefault(int(depot_id), key)

    if not keys:
        # A depot table that yielded nothing usable is a different answer from no
        # depot table at all, and the reader has to be able to tell them apart:
        # the first means this file is not shaped the way the code expects, the
        # second means the account genuinely holds no keys here. Reporting both
        # as "held no depot keys" is how the casing bug above stayed invisible --
        # it looked like an empty account rather than a failed match.
        if tables:
            return {}, (f"{p} ({encoding}) has a depot table but no usable "
                        f"DecryptionKey in it")
        return {}, f"{p} ({encoding}) held no depot keys"
    return keys, f"{p} ({encoding})"


def resolve(*, lua_keys: dict[int, str] | None = None,
            wanted: list[int] | None = None,
            config_vdf: str = "",
            use_config_vdf: bool = True) -> Resolution:
    """The keys to use, from the lua first and `config.vdf` for the rest.

    `wanted` is advisory: it decides what gets reported as missing, and every
    key found is kept whether or not it was asked for, because an unasked-for
    key for a depot in the same app is free to use and cheaper to keep than to
    re-derive.
    """
    out = Resolution()
    out.keys.update(lua_keys or {})
    out.origins.update({depot: "lua" for depot in out.keys})

    if use_config_vdf:
        found_path = find_config_vdf(config_vdf)
        if config_vdf and found_path is None:
            out.config_vdf_error = (
                f"no config.vdf at {config_vdf}; pass a path Steam actually has")
        elif found_path is None:
            # Names no places, because there are none to name. An earlier version
            # listed eight paths here; every one of them was a guess about
            # somebody else's machine, and the message read as though failing to
            # find a `config.vdf` were a problem to be solved by installing Steam
            # somewhere else.
            out.config_vdf_error = (
                "no config.vdf was consulted, because this tool does not go "
                "looking for one. Keys come from the lua package, or from the "
                "key database. If you want your own Steam's keys, pass "
                "--config-vdf <path> or set ZC_STEAM_CONFIG_VDF.")
        else:
            out.config_vdf = str(found_path)
            found, note = from_config_vdf(found_path)
            for depot, key in found.items():
                if depot not in out.keys:
                    out.keys[depot] = key
                    out.origins[depot] = "config.vdf"
            if found:
                log.note(f"depot keys: {len(found)} from {note}")
            else:
                out.config_vdf_error = note

    out.missing = [d for d in (wanted or []) if d not in out.keys]
    return out