"""Reading a LuaTools `stplug-in` lua file into a download plan.

LuaTools hands out a small lua file that pins an app to specific depot
manifests. It is the readable half of what that ecosystem produces, and it is
what somebody given an archived build actually has: a depot id and the exact
manifest id to fetch, which is the one thing SteamCMD cannot ask for.

A real one, verbatim, from a Dark and Darker depot:

```lua
addappid(658620)
addappid(658621,0,"302911e178f6741460eb3404ad1fc88eaeae4650cd71719b39f6f845aaba9310")
setManifestid(658621,"2378265908064537538")
```

The second argument of `addappid` is the part that matters and the part that is
easiest to throw away. DepotDownloaderMod reads it:

    addappid(<depotid>, 1, "<depot key>")     -- 1: this depot is encrypted, and
                                                --    that hex is its key
    addappid(<depotid>, 0, "<content hash>")  -- 0: not encrypted; the hex is a
                                                --    content hash, not a key

The file above uses `0`, so that depot is not encrypted and the hex is not a
key. A parser that kept the hex and forgot the flag would hand the same value to
`-depotkeys` and produce a download that fails on the first encrypted chunk with
a message about keys -- pointing at the one thing in the file that was never a
key. So the flag and the value are kept together or not at all.

**`addtoken(<appid>, "<access token>")`** is a separate directive, and it is
only needed by the handful of titles that use access tokens. Silently ignoring it
gives a download that fails with no explanation, so it is recorded and reported
rather than skipped as unknown.

Reading that is easy. Reading *whatever* is the point, because these files are
hand-edited, machine-written by several tools that disagree, and occasionally
truncated mid-download -- and the wrong answer here is a download of the wrong
build that reports success.

**The directives are matched by name, not by position, and anything unknown is
recorded rather than ignored.** A directive this parser does not understand is
either a newer feature or a typo, and the two need different answers from a
person. Silently skipping both is how a plan comes out missing the one depot
that mattered.

**No lua is executed.** These files are data. Evaluating them would mean running
whatever is in a file that arrived over the internet in a zip, and there is no
reason on earth to do that to read three function calls' worth of information.
The parser is a scanner for `name(args)` and nothing else.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

# `name` then a balanced argument list. Deliberately not a lua parser: the goal
# is to find four function calls and read their string/number arguments.
_CALL = re.compile(r"(?P<name>[A-Za-z_][A-Za-z0-9_]*)\s*\((?P<args>[^()]*)\)",
                   re.DOTALL)
_STRING = re.compile(r'"([^"]*)"|\'([^\']*)\'')
_NUMBER = re.compile(r"-?\d+")

# A directive that is commented out. LuaTools ships these on purpose -- "Auto
# Update Apps" rewrites a pinned `setManifestid` into a commented one so Steam
# tracks the current build instead of a fixed one -- so a commented line is
# data, not an absence. It is the only record of a build for a depot that has no
# public manifest at all.
_COMMENTED_CALL = re.compile(
    r"^[ \t]*(?:--+[ \t]*\[?\[?|--)\s*"
    r"(?P<name>[A-Za-z_][A-Za-z0-9_]*)\s*\((?P<args>[^()]*)\)",
    re.MULTILINE)

# `addappid(2784470) -- 9 Kings`. The trailing comment is the depot's human name,
# which is the only thing in the file that says which of twenty numeric depots is
# the game rather than a language pack. Matched on the raw text, line by line,
# because `_strip_comments` exists precisely to throw this away.
_NAMED_ADDAPPID = re.compile(
    r"^[ \t]*addappid[ \t]*\([^()]*\)[ \t]*--[ \t]*(?P<name>\S.*?)[ \t]*$",
    re.MULTILINE | re.IGNORECASE)

# Hubcap appends `(658621)` and a depot label to the name comment; the id is
# already known from the directive itself, so the tail is noise.
_COMMENT_TAIL = re.compile(r"\s*\(\d+\)\s*\S*\s*$")

# The id out of the `addappid(...)` half of a named line, kept separate so the
# name is taken from the comment and the id from the call, in that order.
_NAMED_ADDAPPID_CALL = re.compile(r"addappid[ \t]*\([ \t]*(\d+)", re.IGNORECASE)

# The depot id that appears in `658621_2378265908064537538.manifest`. Those files
# travel alongside the lua and their *names* carry the answer, which is worth
# reading even when the contents are not parseable -- see `from_manifest_name`.
_MANIFEST_NAME = re.compile(r"(?P<depot>\d+)_(?P<manifest>\d+)\.manifest\s*$",
                            re.IGNORECASE)


def _strip_comments(text: str) -> str:
    """Remove lua comments, leaving quotes alone.

    A commented-out `addappid(658621)` is ordinary in a file people hand-edit, and
    scanning past it adds a depot to the plan that nothing asked for -- silently,
    because the plan still looks complete. It is also the one kind of lua this
    parser would otherwise read that a human would not, which is the worst
    combination available.

    Line comments (`--` to end of line) and long comments (`--[[ ... ]]`) are both
    removed. Quote state is tracked by hand rather than with a regex because a
    `--` inside a string is data: a sha256 digest can easily contain it, and a
    regex would truncate the rest of the line along with the hash.
    """
    out: list[str] = []
    in_long = False
    quote = ""

    for line in text.splitlines(keepends=True):
        if in_long:
            end = line.find("]]")
            if end < 0:
                continue
            line = line[end + 2:]
            in_long = False
        cleaned: list[str] = []
        at = 0
        while at < len(line):
            char = line[at]
            if quote:
                cleaned.append(char)
                if char == "\\" and at + 1 < len(line):
                    cleaned.append(line[at + 1])
                    at += 2
                    continue
                if char == quote:
                    quote = ""
            elif char in "\"'":
                quote = char
                cleaned.append(char)
            elif char == "-" and line[at:at + 2] == "--":
                if line[at + 2:at + 4] == "[[":
                    in_long = True
                    at += 4
                    break
                break          # rest of the line is a comment
            else:
                cleaned.append(char)
            at += 1
        out.append("".join(cleaned))
    return "".join(out)


def _arguments(raw: str) -> list[str | int | None]:
    """A call's arguments, in order, keeping quotes.

    Order and quoting both matter, and getting either wrong produces a plausible
    wrong answer. `setManifestid(658621,"2378265908064537538")` puts the depot in
    the clear and the manifest **inside quotes**, so a parser that strips strings
    and then hunts for numbers finds exactly one number -- the depot -- and
    decides the call is malformed. That is not hypothetical: it is what this
    parser did to a real file, and the result was a plan with no manifest in it
    and a warning that the directive was unrecognised.

    So arguments are split on top-level commas and each one is typed on its own.
    A quoted token is a string even when its contents are digits, because in this
    format that distinction is real and carries meaning.
    """
    out: list[str | int | None] = []
    depth = 0
    current: list[str] = []
    quote: str = ""

    for char in raw:
        if quote:
            current.append(char)
            if char == quote:
                quote = ""
            continue
        if char in "\"'":
            quote = char
            current.append(char)
            continue
        if char in "([{":
            depth += 1
        elif char in ")]}":
            depth -= 1
        if char == "," and depth == 0:
            out.append(_argument("".join(current)))
            current = []
            continue
        current.append(char)
    out.append(_argument("".join(current)))
    return out


def _argument(token: str) -> str | int | None:
    """One argument, typed."""
    text = token.strip()
    if not text or text == "nil":
        return None
    quoted = _STRING.fullmatch(text)
    if quoted:
        return quoted.group(1) or quoted.group(2) or ""
    if _NUMBER.fullmatch(text):
        return int(text)
    return None


def _is_number(value: Any) -> bool:
    """Is this argument a number -- including zero?

    Separate from `_as_int` because that one answers "what number is it" and
    cannot answer "is it one at all": a non-numeric argument and a literal `0`
    both come back as `0`. A flag of `0` is the entire subject of this function
    existing.
    """
    if isinstance(value, bool):
        return False
    if isinstance(value, int):
        return True
    if isinstance(value, float):
        return True
    if isinstance(value, str):
        text = value.strip().lstrip("-")
        return bool(text) and text.isdigit()
    return False


def _as_int(value: Any) -> int:
    """An argument as a number, whether it arrived quoted or not."""
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.strip().lstrip("-").isdigit():
        return int(value.strip())
    return 0


@dataclass
class DepotKey:
    """One depot's decryption key.

    `flag` is the lua's second argument, recorded for provenance and nothing
    else. It was once believed to decide whether `key` was usable at all -- `0`
    meaning a content hash rather than a key -- and that belief was wrong: a
    filename-encrypted manifest decrypts its paths under either flag, measured
    over thirteen real depots in `probe_flag0.py`. So the flag is kept because it
    is what the file said, not because anything reads it.

    `encrypted` stays because `keys_file_lines()` and the depotdownloader driver
    filter on it, and those filters are about which depots were *declared* with a
    key rather than about whether the value is one.
    """

    depot_id: int = 0
    key: str = ""
    encrypted: bool = False
    flag: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return {"depot": self.depot_id, "encrypted": self.encrypted,
                "flag": self.flag, "key": self.key}


@dataclass
class Resolved:
    """One depot's manifest, and where that answer came from."""

    depot_id: int = 0
    manifest_id: int = 0
    why: str = ""
    # An active pin that disagrees with what public currently ships. Not an
    # error -- it is exactly what pinning means -- but it is the one thing in
    # this table a person should see before a long download, because it is the
    # difference between the build that was asked for and the build that is
    # current.
    superseded: bool = False

    @property
    def fetchable(self) -> bool:
        return self.manifest_id > 0

    def to_dict(self) -> dict[str, Any]:
        return {"depot": self.depot_id, "manifest": self.manifest_id,
                "why": self.why, "superseded": self.superseded}


@dataclass
class LuaPlan:
    """What a lua file asks for."""

    appid: int = 0
    # depot id -> pinned manifest id. A depot added without a manifest is in
    # `unpinned` rather than here, because "this depot is part of the app" and
    # "fetch this exact build of it" are different instructions.
    depots: dict[int, int] = field(default_factory=dict)
    unpinned: list[int] = field(default_factory=list)
    # Depot keys, kept apart from plain hashes because only these go in the
    # `-depotkeys` file. Mixing them means a download fails on the first
    # encrypted chunk with a message about keys.
    keys: dict[int, DepotKey] = field(default_factory=dict)
    # A hex argument from a `0` addappid: a content hash. Recorded because it is
    # in the file, never used, because nothing in the download path consumes it.
    hashes: dict[int, str] = field(default_factory=dict)
    # `addtoken(appid, token)`. Needed by some titles; absent means the download
    # of one of them fails with nothing to point at.
    tokens: dict[int, str] = field(default_factory=dict)
    # A depot's human name, from the `-- Name` comment on its `addappid` line.
    # Purely descriptive, and the only way to tell twenty numeric depots apart.
    names: dict[int, str] = field(default_factory=dict)
    # `setManifestid(depot, "gid", size)`'s third argument: the depot's size on
    # disk. LuaTools-specific and optional, and the only size available for a
    # depot Steam's app info never mentions.
    sizes: dict[int, int] = field(default_factory=dict)
    # Commented-out directives, which LuaTools writes deliberately. A depot here
    # is one the file knows about but is not asking for.
    disabled_depots: dict[int, int] = field(default_factory=dict)
    disabled_keys: dict[int, DepotKey] = field(default_factory=dict)
    unknown: list[str] = field(default_factory=list)
    source: str = ""

    @property
    def encrypted_depots(self) -> list[int]:
        return sorted(d for d, k in self.keys.items() if k.encrypted)

    def keys_file_lines(self) -> list[str]:
        """The `depot;key` lines DepotDownloaderMod's `-depotkeys` wants.

        Only depots that actually carry a key. An earlier version of this also
        dropped flag-`0` depots, on the belief that their value was a content
        hash; that belief was wrong (`probe_flag0.py`) and the filter would have
        thrown away the keys for most depots in a real provider package.
        """
        return [f"{d};{k.key}" for d, k in sorted(self.keys.items()) if k.key]

    def all_keys(self) -> dict[int, DepotKey]:
        """Keys from active lines and from commented ones.

        A depot switched off in the file still has a key that is correct for it,
        and depot keys do not change between builds of a depot -- so a key from a
        commented line is as usable as one from an active line. Active wins.
        """
        out = dict(self.disabled_keys)
        out.update(self.keys)
        return out

    def depot_ids(self) -> list[int]:
        """Every depot this file mentions, active or not, in a stable order.

        **Never the app itself.** `names` and `sizes` are swept in so that a depot
        mentioned only by a trailing `-- Name` comment is still found -- but a lua
        may carry a trailing comment on its own app-level line, and Hubcap does
        exactly that:

            addappid(2415010, 1, "475302b0...") -- A Date with Death

        The comment put the app id into `names`, `names` is swept in here, and the
        app id reached `build_plan`'s wanted set as though it were a depot. The
        plan then built a row for it, found no key for it, and reported
        `depot 2415010: ... Not using it without --allow-suspect-key` -- a depot
        that does not exist, blocking a title whose five real depots all resolved.
        An app id and a depot id are separate id spaces and `plan.appid` is by
        definition not a depot, so it is dropped in one place here rather than
        filtered out of four call sites.
        """
        seen = set(self.depots) | set(self.keys) | set(self.hashes) \
            | set(self.disabled_depots) | set(self.disabled_keys) \
            | set(self.names) | set(self.sizes)
        if self.appid:
            seen.discard(self.appid)
        return sorted(seen)

    def resolve_manifests(self, public: dict[int, int] | None = None
                          ) -> list[Resolved]:
        """Which manifest to fetch for each depot, and why that one.

        Three sources, in this order, and the order is the whole content of the
        function:

        1. **an active `setManifestid`** wins outright. The file asked for this
           exact build and silently upgrading it would fetch a different game
           state than the one that was requested.
        2. **the public branch's manifest** next. A commented pin means the file
           was deliberately set to track the current build, so the build it
           shipped with is the wrong one to fetch.
        3. **a commented `setManifestid`** last, and only where there is nothing
           else. For a beta-branch depot with no public manifest this is the only
           build id the file knows of, and a depot with no known manifest cannot
           be fetched by id at all.

        Step 3 after step 2 is what makes this safe: LuaTools' own reason for
        allowing the commented fallback is that depot keys are per-depot and
        stable across builds, so the key already in hand decrypts whatever build
        is chosen.
        """
        public = public or {}
        out: list[Resolved] = []
        for depot in self.depot_ids():
            pin = self.depots.get(depot)
            commented = self.disabled_depots.get(depot)
            current = public.get(depot) or 0
            if pin:
                out.append(Resolved(depot, pin, "pinned in the lua", bool(current)
                                    and current != pin))
            elif current:
                out.append(Resolved(depot, current, "current on public", False))
            elif commented:
                out.append(Resolved(depot, commented,
                                    "only in a commented line", False))
            else:
                out.append(Resolved(depot, 0, "no manifest anywhere", False))
        return out

    def to_dict(self) -> dict[str, Any]:
        return {
            "appid": self.appid,
            "depots": {str(k): v for k, v in sorted(self.depots.items())},
            "unpinned": sorted(self.unpinned),
            "keys": {str(k): v.to_dict() for k, v in sorted(self.keys.items())},
            "encrypted_depots": self.encrypted_depots,
            "hashes": {str(k): v for k, v in sorted(self.hashes.items())},
            "tokens": {str(k): v for k, v in sorted(self.tokens.items())},
            "names": {str(k): v for k, v in sorted(self.names.items())},
            "sizes": {str(k): v for k, v in sorted(self.sizes.items())},
            "disabled_depots": {str(k): v for k, v in
                                sorted(self.disabled_depots.items())},
            "unknown": list(self.unknown),
            "source": self.source,
        }

    def describe(self) -> str:
        bits = [f"app {self.appid or '(none)'}"]
        for depot, manifest in sorted(self.depots.items()):
            mark = " (encrypted, key present)" if depot in self.keys else ""
            bits.append(f"depot {depot} manifest {manifest}{mark}")
        if self.unpinned:
            bits.append(f"unpinned: {', '.join(str(d) for d in sorted(self.unpinned))}")
        if self.tokens:
            bits.append(f"token for app {', '.join(str(a) for a in sorted(self.tokens))}")
        return "; ".join(bits)


def parse_lua(text: str, source: str = "", appid: int = 0) -> LuaPlan:
    """Read the plan out of a lua file. Never raises on malformed input.

    Tolerant by design. A file that has been hand-edited, or cut short by an
    interrupted download, still yields whatever directives it did contain -- and
    an empty result plus a list of unrecognised names is a far more useful
    failure than an exception, because it tells the reader which of the two
    happened.

    `appid` is the app the caller is asking about. It matters because **which
    `addappid` names the app is not a rule, it is a coincidence of how a given
    file happens to be ordered.** This used to take the first `addappid` in the
    file as the app and treat every other one as a depot, which is right for a
    file written app-first:

        addappid(658620)
        addappid(658621,0,"3029...")

    and wrong for a file written depot-first, which is what Morrenus/ManifestHub3
    emit and what 2415010's package ships:

        addappid(2415011,0,"613d...")
        setManifestid(2415011,"3810...")
        ...
        addappid(2415010)

    On that file the guess made depot 2415011 the app, and because the depot
    branch is `if appid != plan.appid`, 2415011's own key line was skipped as if
    it were the app's. The largest content depot in the package -- 4,417 files,
    1.48 GB -- came out unkeyed and blocked, while the real app id was filed as an
    unpinned depot. A positional guess that silently drops the biggest depot is
    worse than no guess, so a caller who knows the answer passes it and this only
    falls back to the guess when nobody does.
    """
    plan = LuaPlan(source=source, appid=int(appid or 0))

    for match in _CALL.finditer(_strip_comments(text)):
        name = match.group("name")
        args_raw = match.group("args")
        args = _arguments(args_raw)
        # Which arguments are numbers, decided on the **argument** and not on its
        # converted value. `_as_int` maps anything non-numeric to 0, so filtering
        # on the result cannot tell "the number zero" from "not a number at all",
        # and the old `if _as_int(a)` filter picked the second -- silently
        # deleting a flag of `0` from `addappid(depot, 0, "<hex>")`. Every
        # downstream "what is the flag" test was then reading an argument that no
        # longer existed, which is where the belief that flag `0` meant "content
        # hash" came from. See `DepotKey.flag` for what was actually measured.
        numbers = [_as_int(a) for a in args if _is_number(a)]

        if name == "addappid":
            # addappid(appid)
            # addappid(depot, 1, "<depot key>")     -- encrypted
            # addappid(depot, 0, "<content hash>")  -- not encrypted
            if not numbers:
                plan.unknown.append(f"{name}({args_raw.strip()[:40]})")
                continue
            appid = numbers[0]
            if plan.appid == 0:
                plan.appid = appid
            # A second addappid is a depot being added to the app.
            if appid != plan.appid:
                plan.unpinned.append(appid)
                hexarg = next((a for a in args
                               if isinstance(a, str) and len(a) == 64), None)
                # The third argument is the depot key on **either** flag, and
                # this was verified rather than assumed.
                #
                # A manifest whose metadata sets `filenames_encrypted` stores
                # each path as base64(AES-ECB-wrapped-IV || CBC body), decrypted
                # by the depot key behind a PKCS#7 check. That makes such a
                # manifest a free oracle: correct key -> every path decrypts,
                # wrong key -> none do. Measured across Portal, Portal 2 and
                # others: 13 filename-encrypted depots, every flag-`0` value
                # decrypted all of them, `0`*64 decrypted none.
                #
                # An earlier version of this comment asserted the opposite --
                # that flag `0` meant a content hash rather than a key -- on the
                # strength of four implementations that all discard argument 2
                # and none of which had ever been tested. See `probe_flag0.py`.
                # The flag is kept, because it costs nothing and because it
                # records what the file actually said.
                flag = numbers[1] if len(numbers) > 1 else None
                if hexarg:
                    plan.keys[appid] = DepotKey(
                        depot_id=appid, key=hexarg, encrypted=True, flag=flag)
                    plan.hashes.pop(appid, None)
                elif flag is not None:
                    # A flag with no hex: record it, but there is nothing to keep.
                    plan.unknown.append(f"addappid({appid}, {flag}) has no key")
            continue

        if name == "addtoken":
            if len(numbers) >= 1 and args:
                token = args[-1]
                if isinstance(token, str) and token:
                    plan.tokens[numbers[0]] = token
                else:
                    plan.unknown.append(f"{name}({args_raw.strip()[:40]})")
            else:
                plan.unknown.append(f"{name}({args_raw.strip()[:40]})")
            continue

        if name == "setManifestid":
            depot, manifest = (_as_int(args[0]) if args else 0,
                               _as_int(args[1]) if len(args) > 1 else 0)
            if depot > 0 and manifest > 0:
                plan.depots[depot] = manifest
                plan.unpinned = [d for d in plan.unpinned if d != depot]
                # The optional third argument is the depot's size on disk. It
                # belongs to the *pinned* build, so it is kept beside the pin and
                # never used as an estimate for a different manifest.
                if len(args) > 2:
                    size = _as_int(args[2])
                    if size > 0:
                        plan.sizes[depot] = size
            else:
                # Recorded rather than dropped. A setManifestid this parser could
                # not read is the single most important line in the file -- it is
                # the build being pinned -- so it must never pass unnoticed.
                plan.unknown.append(f"{name}({args_raw.strip()[:40]})")
            continue

        # Directives that carry no download meaning but are not mistakes either.
        # Recorded as known so they do not show up as a problem to look up.
        if name in ("addappid_auto", "setManifestPassword", "oslist",
                    "addlanguage", "setDlcFlag", "noVerifySignatures",
                    "setFreeLicense", "login", "sha"):
            continue
        plan.unknown.append(f"{name}({args_raw.strip()[:40]})")

    _read_disabled(plan, text)
    _read_names(plan, text)
    return plan


def _read_disabled(plan: LuaPlan, text: str) -> None:
    """Commented-out directives, which are data rather than absence.

    LuaTools' own "Auto Update Apps" turns a pinned `setManifestid` into a
    commented one on purpose, so a commented line is a decision the file made and
    not an accident. Recording it is what makes the third fallback in
    `resolve_manifests` possible: a beta-branch depot with no public manifest has
    a commented pin as its only known build, and without this the file would
    offer to download it and then have nothing to ask for.

    Read from the **raw** text, because `_strip_comments` exists to throw exactly
    these lines away. That is why this is a separate pass and not a flag on the
    main scan: the main scan cannot see them at all.
    """
    for match in _COMMENTED_CALL.finditer(text):
        name = match.group("name")
        args = _arguments(match.group("args"))
        numbers = [_as_int(a) for a in args if _is_number(a)]
        if not numbers:
            continue
        if name == "setManifestid":
            depot = numbers[0]
            manifest = _as_int(args[1]) if len(args) > 1 else 0
            if depot > 0 and manifest > 0:
                plan.disabled_depots[depot] = manifest
        elif name == "addappid":
            depot = numbers[0]
            if depot == plan.appid:
                continue          # the app line itself, commented out
            hexarg = next((a for a in args
                           if isinstance(a, str) and len(a) == 64), None)
            # Either flag, for the same reason as the active lines above.
            if hexarg:
                plan.disabled_keys[depot] = DepotKey(
                    depot_id=depot, key=hexarg, encrypted=True,
                    flag=numbers[1] if len(numbers) > 1 else None)


def _read_names(plan: LuaPlan, text: str) -> None:
    """`addappid(N) -- Some Depot` -- the depot's human name.

    Purely descriptive and never used to decide anything, which is why it is
    worth reading at all: a package for a six-depot game is twenty lines of bare
    numbers otherwise, and the person watching a download start has no way to tell
    whether depot 658622 is the game or the German language pack.
    """
    for line in text.splitlines():
        match = _NAMED_ADDAPPID.match(line)
        if not match:
            continue
        head = _COMMENT_TAIL.sub("", match.group("name")).strip()
        if not head:
            continue
        numbers = _NAMED_ADDAPPID_CALL.findall(line)
        if not numbers:
            continue
        depot = _as_int(numbers[0])
        if depot > 0:
            plan.names[depot] = head


def read_lua(path: Path | str, appid: int = 0) -> LuaPlan:
    """Read a lua from disk. Pass `appid` when the caller knows it.

    **The `appid` argument is not a convenience, it is the fix for a bug this
    function had for its whole life.** It passed none, so `parse_lua` fell back
    to "the first `addappid` is the app" -- and on a depot-first lua that guess
    makes the *depot* the app. Everything keyed off `if appid != plan.appid`
    then skips the depot's own key line as if it were the app's, so:

        addappid(3768761,0,"8284c5e8...")      <- depot, listed first
        setManifestid(3768761,"88787727931606958")
        addappid(3768760)                       <- the app, listed second

    parses as **appid 3768761, zero keys** -- and the run says "1 depot(s) have
    no key from the lua", which is false in a way that costs a 53 GiB download.
    Found by running `zaku luatools` against app 3768760, which is the same
    class as the 2415010 case `parse_lua`'s docstring already describes.

    So every caller that knows the app passes it. `_stage_package` and
    `cmd_luatools` both do; the guess remains only for a caller who genuinely
    does not know, where it is the best available answer.

    **Where the caller does not know, the filename does.** Threading `appid`
    through the CLI was not enough on its own: `zaku luatools <file>.lua` with
    no `--app` still printed `app 3768761` and still said the depot had no key,
    because nothing had told the parser anything. LuaTools names a package
    `<appid>.lua` -- that is where the zip it serves got its name -- so a purely
    numeric stem is the app id by convention, and it is used here only when the
    caller passed nothing and the guess would otherwise be taken. A stem that is
    not a number changes nothing: the guess stands.
    """
    p = Path(path).expanduser()
    try:
        text = p.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        raise OSError(f"cannot read {p}: {exc}") from exc
    if not appid and p.stem.isdigit():
        appid = int(p.stem)
    return parse_lua(text, source=str(p), appid=appid)


def from_manifest_name(name: str) -> tuple[int, int]:
    """Depot and manifest out of a `<depot>_<manifest>.manifest` filename.

    Because the contents of that file are not something this tool reads. It is an
    opaque serialised listing in a layout that has not been identified here, and
    parsing a format by guessing at it is how you get a download of the wrong
    build that reports success -- so the name is used, which is unambiguous, and
    the contents are left alone.
    """
    match = _MANIFEST_NAME.search(str(name).replace("\\", "/").rsplit("/", 1)[-1])
    if not match:
        raise ValueError(
            f"{name!r} does not look like <depot>_<manifest>.manifest, so "
            f"there is no depot or manifest id in it to read"
        )
    return int(match.group("depot")), int(match.group("manifest"))
