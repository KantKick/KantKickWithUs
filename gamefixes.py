"""Per-game fixes from lua.tools: the catalogue, and one fix's two slots.

**A fix is not part of `zaku fix`, and lands after it.** Our patch answers the
Steamworks API and unpacks SteamStub. A fix is a per-game bundle for problems
Steamworks never covered -- OnlineFix, Rockstar, Ubisoft, "SteamTools
Achievements Fix", voices38. So the order is patch, then fix, and where the two
overlap the fix wins.

That overlap is real and it is measured, not assumed. A voices38-class fix
replaces `steam_api64.dll` and writes a `steam_settings/` of its own: the
reference client's own record for app 2161700 on this machine lists six
`modified` DLLs and nine `added` config files, three sub-products of one game
carrying the same `steam_api64.dll`. Applying one over a zaku-patched game is
therefore the *intended* outcome, and it means the DLL `zaku fix` deployed is
gone. `zaku fix --restore` will then decline to put it back -- correctly, since
`fixjournal.state` refuses to overwrite a file something else has replaced -- but
the fix, not a game update, is the reason. That is `fixjournal`'s problem to
name, not this module's to prevent.

**Guest-safe by construction.** Both catalogue endpoints are public, and both
were verified against the live service rather than read off the client's source:

- `/api/denuvo/listings` -> 564,401 bytes, 1833 games, 7 tags, no credential
- `/api/denuvo/fixes?appid=` -> 200 with the fixes, or **404**

404 is the answer "this title has no fix", which is the common case and not a
failure -- 1833 games carry 1990 fixes between them, so a title outside that
set is normal traffic. A module that raised on it would turn the most frequent
outcome into a traceback, and `zaku fixes` would exit non-zero on a title that
simply has nothing.

**Only the download is gated**, because only the download needs a token and
spends one of 25 per day server-side. `download()` refuses as a guest *by name*:
it says which endpoint, what it would cost, and how to authenticate. A refusal
that only says "not authorised" tells the operator nothing they did not know.

**The endpoint is called `denuvo` and the data is not Denuvo.** Measured across
the live catalogue: 1670 of 1833 games are tagged `online-fix`, 141 `generic`,
35 `ubisoft`, 31 `voices38-crack`, and 3 are `DenuvOwO`. The route name is a
historical artefact of the server, so nothing here says "Denuvo" to the operator
and the tag slugs are what gets printed.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import log

# The client's own `AppConfig.ApiBaseUrl`. Read out of
# `madoiscool/LuaTools` at `9461259`; it is a plain constant in
# `src/LuaToolsGui/AppConfig.cs` and not an environment setting.
API_BASE = "https://lua.tools"

# Long enough for the 564 KB catalogue on a slow link, which is the only
# response here large enough to need saying. Their client uses 5 minutes for the
# same reason and for the manifest zips beside it.
TIMEOUT = 60

USER_AGENT = "zaku/1 (+https://localhost)"

# The two slots, exactly as the server names them in `?slot=`. Kept as constants
# rather than free strings because a typo reaches the server and comes back as
# "no such slot", which reads like a broken endpoint.
SLOT_MANIFEST = "manifest"
SLOT_FIX = "fix"

# A tuple rather than a hand-written list at each call site, so a refusal that has
# to name the valid values cannot fall out of step with the constants above it.
SLOTS = (SLOT_MANIFEST, SLOT_FIX)

# Hardcoded here for the same reason their `AppConfig.cs` hardcodes it: the web
# app enforces the cap inline and no API field exposes it. `--json` reports it so
# a caller can tell "25 left" from "the limit moved".
DAILY_LIMIT = 25

# The token's name, for the refusal message and for anything that has to talk
# about it. **It is not used to read the environment** -- see `env_token`.
ENV_TOKEN = "ZY_FIXES_TOKEN"


class Unreachable(Exception):
    """The catalogue could not be read, and the reason is worth printing."""


def env_token() -> str:
    """The configured token, or `""`.

    **The name is spelled out here rather than read from `ENV_TOKEN` on
    purpose.** `zaku_check` scans the source for environment reads so it can hold
    `README`'s variable table to account, and it finds them by matching a *string
    literal* passed to `os.environ.get`. Passing the constant instead makes the
    read invisible to it, so a variable this tool depends on goes undocumented and
    the guard passes while being unable to see the one thing it exists to catch.
    A guard that silently cannot see a variable is worse than no guard.

    **And this docstring deliberately does not quote that call verbatim.** An
    earlier version did, to illustrate the point -- and it defeated the guard a
    second way: the scanner matches line by line and does not know what a comment
    is, so the illustration registered as a read of its own. The variable then
    stayed visible with the real read hidden behind the constant, which is the
    exact failure the guard exists to prevent, wearing the guard's own green.
    A redability pass is what caught it; the check that catches it now asserts
    what the guard *sees* rather than grepping for the literal.
    """
    return os.environ.get("ZY_FIXES_TOKEN", "").strip()


def is_guest() -> bool:
    """True when no token is configured. Never raises -- browsing is the point."""
    return not env_token()


# ------------------------------------------------------------------ the shapes

@dataclass
class Tag:
    """One catalogue tag. `slug` is what a filter takes; `name` is what prints."""

    id: str = ""
    name: str = ""
    slug: str = ""
    color: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {"id": self.id, "name": self.name, "slug": self.slug,
                "color": self.color}


@dataclass
class Game:
    """A title that has at least one fix. The grid row."""

    appid: str = ""
    name: str = ""
    header_image: str = ""
    fix_count: int = 0
    tags: list[Tag] = field(default_factory=list)

    @property
    def appid_int(self) -> int:
        """The appid as a number, or 0. A listing entry that cannot be one is
        reported, not silently dropped by a caller holding an `int`."""
        try:
            return int(self.appid)
        except (TypeError, ValueError):
            return 0

    @property
    def slugs(self) -> list[str]:
        return [t.slug for t in self.tags]

    def matches(self, query: str) -> bool:
        """Name or appid, case-insensitively. The client's own `Matches`."""
        q = query.strip()
        if not q:
            return True
        return q.lower() in self.name.lower() or q in self.appid

    def to_dict(self) -> dict[str, Any]:
        return {"appid": self.appid, "name": self.name, "fix_count": self.fix_count,
                "tags": [t.to_dict() for t in self.tags]}


@dataclass
class Fix:
    """One fix (the client calls it a *release*) for one title.

    `has_manifest` and `has_fix` are independent, and so are the two buttons they
    drive: the manifest slot installs a lua and works whether or not the game is
    on disk, while the fix slot extracts a zip into the game folder and so needs
    the folder. A title can carry either, both, or neither -- 1818 of the 1833
    listed games have exactly one fix, and any single one may have only the lua.
    """

    id: str = ""
    appid: str = ""
    title: str = ""
    description: str = ""
    tags: list[Tag] = field(default_factory=list)
    has_manifest: bool = False
    has_fix: bool = False
    manifest_filename: str = ""
    fix_filename: str = ""
    created_at: str = ""

    def has_slot(self, slot: str) -> bool:
        return self.has_manifest if slot == SLOT_MANIFEST else self.has_fix

    def filename(self, slot: str) -> str:
        """The server's own filename for a slot, or a sane fallback.

        The fallback is what `RunDownload` uses, and it matters only when a
        listing omits the name: the file is written to a temp path under a name
        this tool chooses, and a name that loses its extension changes which
        branch of the install takes it.
        """
        given = self.manifest_filename if slot == SLOT_MANIFEST else self.fix_filename
        if given:
            return given
        app = self.appid or "unknown"
        return f"{app}.zip" if slot == SLOT_MANIFEST else f"{app}_fix.zip"

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "appid": self.appid,
            # `title` is the build id on the wire (a voices38 fix for build
            # 22672075 carries title "22672075"). It is displayed and never
            # matched on: the record carries no build field, so nothing upstream
            # can match one either.
            "title": self.title,
            "description": self.description,
            "tags": [t.to_dict() for t in self.tags],
            "has_manifest": self.has_manifest,
            "has_fix": self.has_fix,
            "manifest_filename": self.manifest_filename,
            "fix_filename": self.fix_filename,
            "created_at": self.created_at,
        }


@dataclass
class Catalogue:
    """The whole `listings` response: every game with a fix, and the tag set."""

    games: list[Game] = field(default_factory=list)
    tags: list[Tag] = field(default_factory=list)

    def by_appid(self, appid: str) -> Game | None:
        return next((g for g in self.games if g.appid == str(appid)), None)

    def with_slug(self, slug: str) -> list[Game]:
        """Games carrying a tag. Unknown slug gives an empty list, not a raise --
        a typo in a filter is a filter that matches nothing."""
        return [g for g in self.games if slug in g.slugs]

    def search(self, query: str) -> list[Game]:
        return [g for g in self.games if g.matches(query)]

    def to_dict(self) -> dict[str, Any]:
        return {"games": [g.to_dict() for g in self.games],
                "tags": [t.to_dict() for t in self.tags],
                "game_count": len(self.games),
                "tag_count": len(self.tags)}


# -------------------------------------------------------------------- parsing
#
# Everything below is separated from the request so it can be checked against a
# real body offline. `selftest.py` fakes at the `urlopen` boundary for anything
# else, and a parser is exactly the thing a fake body written by the same author
# cannot check.

def _tag(raw: Any) -> Tag:
    if not isinstance(raw, dict):
        return Tag()
    return Tag(id=_text(raw.get("id")), name=_text(raw.get("name")),
               slug=_text(raw.get("slug")), color=_text(raw.get("color")))


def _text(value: Any) -> str:
    return value if isinstance(value, str) else ""


def _flag(value: Any) -> bool:
    """A boolean the server spells several ways. Anything unrecognised is False."""
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes")
    if isinstance(value, (int, float)):
        return bool(value)
    return False


def parse_catalogue(body: bytes) -> Catalogue:
    """`/api/denuvo/listings` -> a `Catalogue`.

    Raises `Unreachable` rather than returning an empty one when the body is not
    the object this expects. The difference matters: an empty catalogue is a
    confident "this service has no fixes", and a service that answered 200 with
    an error page is exactly the outage where that sentence would be a lie.
    """
    data = _object(body)
    games = [g for g in (data.get("games") if isinstance(data.get("games"), list) else [])
             if isinstance(g, dict)]
    tags = [_tag(t) for t in (data.get("tags") if isinstance(data.get("tags"), list) else [])]
    out = Catalogue(games=[_game(g, tags) for g in games], tags=tags)
    return out


def parse_fixes(body: bytes, appid: str) -> list[Fix]:
    """/api/denuvo/fixes?appid= -> a list of `Fix`.

    A well-formed body with no `fixes` key is an empty list, because the server
    omits the key rather than sending `[]` for a title with nothing -- but that
    arrives as a 404, which never reaches here. A body that is not an object at
    all still raises, for the reason in `parse_catalogue`.
    """
    data = _object(body)
    raw = data.get("fixes")
    if not isinstance(raw, list):
        return []
    named = _text(data.get("appid")) or str(appid)
    return [_fix(f, named) for f in raw if isinstance(f, dict)]


def _object(body: bytes) -> dict[str, Any]:
    try:
        data = json.loads(body.decode("utf-8", errors="replace"))
    except (ValueError, UnicodeError) as exc:
        raise Unreachable(f"the fix catalogue did not answer with JSON ({exc})") from exc
    if not isinstance(data, dict):
        raise Unreachable(f"the fix catalogue answered with "
                          f"{type(data).__name__}, not an object")
    return data


def _game(raw: dict[str, Any], catalogue_tags: list[Tag]) -> Game:
    # A listing entry carries its tags **by id only** -- verified against the live
    # 564 KB response, where a game's `tags` is a list of `{"id": "..."}` with no
    # name or colour. The catalogue's top-level `tags` array is the id -> name map,
    # so the name is looked up there rather than invented, and an id the catalogue
    # does not know keeps the raw tag so it still filters (a tag that prints as a
    # uuid is better than a tag that silently matches nothing).
    ids = raw.get("tags") if isinstance(raw.get("tags"), list) else []
    by_id = {t.id: t for t in catalogue_tags if t.id}
    tags: list[Tag] = []
    for entry in ids:
        if not isinstance(entry, dict):
            continue
        raw_tag = _tag(entry)
        tags.append(by_id.get(raw_tag.id) or raw_tag)
    return Game(appid=_text(raw.get("appid")), name=_text(raw.get("name")),
                header_image=_text(raw.get("header_image")),
                fix_count=_as_int(raw.get("fixCount")), tags=tags)


def _as_int(value: Any) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _fix(raw: dict[str, Any], appid: str) -> Fix:
    ids = raw.get("tags") if isinstance(raw.get("tags"), list) else []
    return Fix(
        id=_text(raw.get("id")), appid=appid,
        title=_text(raw.get("title")), description=_text(raw.get("description")),
        tags=[_tag(t) for t in ids if isinstance(t, dict)],
        has_manifest=_flag(raw.get("hasManifest")), has_fix=_flag(raw.get("hasFix")),
        manifest_filename=_text(raw.get("manifestFilename")),
        fix_filename=_text(raw.get("fixFilename")),
        created_at=_text(raw.get("createdAt")))


# ----------------------------------------------------------------- the requests

def _get(url: str, *, token: str = "") -> tuple[int, bytes]:
    """GET `url`; return `(status, body)`.

    Raises `Unreachable` on anything that is not an HTTP answer, because
    "no answer" and "an answer of 404" are different facts and only one of them
    is worth printing a reason for. The status is returned rather than raised for
    every code so the caller can treat 404 as the ordinary outcome it is.
    """
    headers = {"User-Agent": USER_AGENT}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
            return int(response.status), response.read()
    except urllib.error.HTTPError as exc:
        # An HTTPError *is* an answer. Reading its body is what turns "404" into
        # "no fixes for 4019220", which is the difference between a sentence and
        # a code.
        try:
            return int(exc.code), exc.read()
        except OSError:
            return int(exc.code), b""
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise Unreachable(f"{url} -> {exc}") from exc


# Memoised per process, not cached to disk. A batch of fifty apps asks for the
# catalogue once rather than fifty times, and a CLI invocation that asks twice
# gets the same answer. Nothing survives the process, so there is no staleness
# question and nothing on disk to invalidate.
_catalogue: Catalogue | None = None


def listings(*, refresh: bool = False) -> Catalogue:
    """Every game with at least one fix, plus the tag catalogue.

    Public. Takes no token, because the service does not want one for it, and
    asking for one would fail on a machine that has no credential at all -- which
    is the machine this most needs to browse from.
    """
    global _catalogue
    if _catalogue is not None and not refresh:
        return _catalogue
    status, body = _get(f"{API_BASE}/api/denuvo/listings")
    if status != 200:
        raise Unreachable(f"the fix catalogue answered HTTP {status}")
    _catalogue = parse_catalogue(body)
    return _catalogue


def fixes(appid: int | str) -> list[Fix]:
    """The fixes for one title. Empty means "none published", not "failed".

    404 is the documented answer for a title with no fix, and it is by a wide
    margin the common case -- most Steam titles are not in a catalogue of 1833.
    Returning `[]` for it is what lets `zaku fixes` print "no fixes for X" and
    exit 0 on a title nobody has ever made a fix for.
    """
    app = str(appid).strip()
    if not app:
        raise Unreachable("no app id given")
    status, body = _get(f"{API_BASE}/api/denuvo/fixes?appid={app}")
    if status == 404:
        return []
    if status != 200:
        raise Unreachable(f"the fix list for app {app} answered HTTP {status}")
    return parse_fixes(body, app)


def find_game(query: str) -> Game | None:
    """Resolve a name to one catalogue entry, searching the whole catalogue.

    Only for a **name**. An app id does not come through here -- `resolve`
    sends it straight to the server instead, because the catalogue is a cached
    third-party view of who has a fix and the server is the thing that answers
    the question.
    """
    q = query.strip()
    if not q:
        return None
    for game in listings().search(q):
        # An exact appid match wins over a name substring, so "2161700" cannot
        # land on a game called "Persona 3 Reload (2161700 Edition)".
        if game.appid == q:
            return game
    return next(iter(listings().search(q)), None)


@dataclass
class Resolved:
    """What the operator asked about, once it has been turned into an app id.

    `name` is empty when the id was not in the catalogue, which is the normal
    case rather than a failure: only 1833 of Steam's catalogue has a fix, and
    `in_catalogue` says so rather than leaving an empty name to be read as a
    title nobody has heard of.
    """

    appid: str = ""
    name: str = ""
    in_catalogue: bool = False
    note: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {"appid": self.appid, "name": self.name,
                "in_catalogue": self.in_catalogue, "note": self.note}


def resolve(query: str) -> Resolved:
    """Turn an app id **or a name** into an app id, preferring the direct route.

    A numeric query goes to the server immediately. That is both cheaper and more
    correct than reading the catalogue first: the catalogue is a 564 KB cached
    view, and a title whose fix was published since it was fetched would be
    reported as having none -- which is the one answer this function exists to
    avoid giving wrongly. The name is then looked up in the catalogue for display,
    and a miss there costs nothing because the fixes themselves came from the
    server.
    """
    q = query.strip()
    if not q:
        return Resolved(note="no app id or name given")
    if q.isdigit():
        found = listings().by_appid(q)
        return Resolved(appid=q, name=found.name if found else "",
                        in_catalogue=found is not None,
                        note="" if found else
                        f"app {q} is not in the fix catalogue "
                        f"({len(listings().games)} games)")
    game = find_game(q)
    if game is None:
        return Resolved(note=f"no game in the catalogue is called {q!r}")
    return Resolved(appid=game.appid, name=game.name, in_catalogue=True)



def download(fix_id: str, slot: str, dest: Path | str,
             *, token: str = "") -> Path:
    """Fetch one slot of a fix. **Requires a token**, and refuses as a guest.

    Two requests, because the server does it that way and it is not
    interchangeable with one: `/api/denuvo/download` is authenticated and spends
    a slot of the server's 25/day, and answers with a short-lived signed R2 URL.
    The file itself is then fetched from that URL with **no** auth header --
    sending one is not merely unnecessary, it is what the client's own
    `DownloadFromUrlAsync` exists to avoid, since the signed URL carries its own
    credentials and the bearer is not wanted by a different host.

    So the token never reaches R2, which is the whole reason the split exists and
    the reason this function must not be collapsed into a single request.
    """
    bearer = (token or env_token()).strip()
    if not bearer:
        raise Unreachable(
            f"downloading a fix's {slot} needs a lua.tools access token, and "
            f"this run is a guest -- none is configured. Run `/login` in the "
            f"LuaTools Discord bot, then `zaku auth luatools --code <CODE>`; "
            f"the session that stores renews itself. Setting "
            f"{ENV_TOKEN} directly also works. Browsing needs no token: `zaku "
            f"fixes` works as a guest. Downloads are capped at {DAILY_LIMIT} "
            f"per day server-side.")

    fix = fix_id.strip()
    if not fix:
        raise Unreachable("no fix id given")
    if slot not in (SLOT_MANIFEST, SLOT_FIX):
        raise Unreachable(f"{slot!r} is not a slot; it is "
                          f"{SLOT_MANIFEST!r} or {SLOT_FIX!r}")

    status, body = _get(
        f"{API_BASE}/api/denuvo/download?fix={fix}&slot={slot}", token=bearer)
    if status == 401:
        raise Unreachable(f"lua.tools rejected the token (HTTP 401); it has "
                          f"expired or been revoked. Refresh it and try again.")
    if status != 200:
        raise Unreachable(f"the fix download answered HTTP {status}")

    try:
        url = _text(json.loads(body.decode("utf-8", errors="replace")).get("url"))
    except (ValueError, AttributeError, UnicodeError) as exc:
        raise Unreachable(f"the fix download did not answer with a URL ({exc})") from exc
    if not url:
        raise Unreachable("the fix download answered with an empty URL")

    # No bearer on this leg, and it must not go through `_get`'s header path --
    # the token belongs to lua.tools, not to wherever the file is hosted.
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    out = Path(dest).expanduser()
    out.parent.mkdir(parents=True, exist_ok=True)
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
            out.write_bytes(response.read())
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise Unreachable(f"{url} -> {exc}") from exc
    return out


def describe(fix: Fix) -> str:
    """One line for a fix, naming the slots it actually has.

    The slot list is derived rather than hardcoded to "lua + zip", because a fix
    with only a manifest is real and a line promising a zip that 404s later reads
    as a broken service rather than an absent slot.

    **The title is a build id, and it is labelled as one.** `title` is the build
    the fix was cut against -- a voices38 fix for build 22672075 carries title
    "22672075" -- and it used to print bare, as an unlabelled number in a column
    of prose. That reads as an id of the fix, which is what the fix's own `id`
    is for, and the whole point of the number is that it names a *build* rather
    than a release. `zaku fixes 3768760` printed `23388781` for an hour of
    somebody's time before anyone noticed it was a Steam build id at all.

    The manifest slot, when present, is worth naming in words rather than as the
    word `manifest` in a `slots:` list -- see `cmd_fixes`, which says more,
    because it can also say whether the lua is already on this machine.
    """
    slots = [s for s in (SLOT_MANIFEST, SLOT_FIX) if fix.has_slot(s)]
    tags = ", ".join(t.name for t in fix.tags) or "untagged"
    build = f"build {fix.title}" if fix.title else "no build id"
    return (f"{build}  [{tags}]  slots: {'+'.join(slots) or 'none'}")


def main(argv: list[str] | None = None) -> int:
    """`python gamefixes.py <appid|name>` -- the catalogue, for looking at it.

    A script entry point rather than a command, because `zaku fixes` is the
    supported route and this exists so the module can be exercised without
    argparse in the way.
    """
    import argparse

    parser = argparse.ArgumentParser(
        prog="gamefixes",
        description="Browse the lua.tools per-game fix catalogue.")
    parser.add_argument("game", nargs="?", default="", help="app id or name")
    parser.add_argument("--tag", default="", help="only games carrying this tag slug")
    parser.add_argument("--search", default="", help="substring of name or appid")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    # One title asked about by id or name. Takes the direct route -- see
    # `resolve` -- and the catalogue is consulted only to put a name next to the
    # number, so a title absent from it still gets a real answer.
    if args.game and not args.tag and not args.search:
        try:
            target = resolve(args.game)
            if not target.appid:
                log.warn(target.note or f"could not resolve {args.game!r}")
                return 1
            found = fixes(target.appid)
        except Unreachable as exc:
            log.error(str(exc))
            return 2

        # The name is only worth printing when the catalogue had one. Repeating
        # "app 4019220 (app 4019220)" for a title outside the catalogue is noise
        # on the path where the name genuinely is unknown.
        label = f"{target.name} (app {target.appid})" if target.name \
            else f"app {target.appid}"
        if args.json:
            print(json.dumps({"resolved": target.to_dict(),
                              "fixes": [f.to_dict() for f in found]}, indent=2))
        elif not found:
            log.note(f"{label}: no fixes published")
            if target.note:
                log.note(target.note)
        else:
            log.note(f"{label}: {len(found)} fix(es)")
            for item in found:
                log.note(f"  {describe(item)}")
        # 0 = listed, 1 = none, 2 = could not read. Mirrors `zaku scan`, which is
        # the sibling read-only command: "something to do" and "nothing to do"
        # have to be distinguishable by a script without parsing prose.
        return 1 if not found else 0

    try:
        catalogue = listings(refresh=True)
        if args.tag:
            rows = catalogue.with_slug(args.tag)
            if not rows:
                log.warn(f"no game in the catalogue carries the tag {args.tag!r}. "
                         f"Known: {', '.join(t.slug for t in catalogue.tags)}")
        elif args.search:
            rows = catalogue.search(args.search)
        else:
            rows = catalogue.games

        if args.json:
            print(json.dumps([g.to_dict() for g in rows], indent=2))
        else:
            log.rule(f"{len(rows)} game(s) of {len(catalogue.games)}")
            for g in rows:
                tags = ", ".join(t.name for t in g.tags)
                log.note(f"{g.appid}  {g.name}  [{tags}]  {g.fix_count} fix(es)")
        return 0 if rows else 1
    except Unreachable as exc:
        log.error(str(exc))
        return 2



if __name__ == "__main__":
    raise SystemExit(main())
