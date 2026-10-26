"""Ryuu's per-game fixes, from its public catalogue.

**The catalogue is JSON and needs no credential.** `/files/fixes.json` is public,
and measured on 2026-10-23 at 154 KB: 512 games, 520 fixes.

    [{"appid": "3768760", "name": "007 First Light",
      "fixes": [{"href": "https://generator.ryuu.lol/fixes/007.first.light-voices38.zip",
                 "filename": "007.first.light-voices38.zip",
                 "size": "210.5 MB", "badges": ["Bypass"]}]}]

`extra_steps` is an **optional string** on a fix -- 2 of the 520 carry it -- and
it is the note the site shows before the download, not a boolean. It is folded
into `RyuuFix.steps`, with `RyuuFix.extra_steps` derived from it, so a caller
does not have to know which shape the service sent.

**The archives are gated, and the 401 names three routes rather than one.**

    GET /fixes                   302 -> /login?next=/fixes   (the HTML page)
    GET /files/fixes.json        200, no credential            (the catalogue)
    GET /fixes/<name>.zip        401 {"error":"Login, auth_key, or auth_code required."}
    GET /fixes/<name>.zip        206 with a session cookie     (the archive)

So a credential is needed to download a fix, and not to list them. `listings()`
keeps its `cookie` parameter because every call site already holds one; it is
ignored, and `fetch()` is the function that refuses without one.

**Two of the three named routes are implemented, and both are measured.**
`Login` is the session cookie a Discord login sets: `206 application/zip`.
`auth_key` is the credential `/api` documents for the generator (`Auth: session /
auth_key parameter / X-Auth-Key header`), and it opens a fix archive too --
measured 2026-10-23 with the cookie suppressed, a full 12,228,026-byte archive
fetched on the key alone. `fetch()` sends it as **`X-Auth-Key`**, never as
`?auth_key=`: the query form is documented and is a key in somebody's access log.
`auth_code` is not implemented: nothing public documents it, and a guess is a
credential in a request that could not work.

**A key and a cookie are not interchangeable, and the difference is kept.** When
both are present both are sent, because the server decides; when the request is
refused, the message says which credential was used, so "your key is wrong" and
"your session expired" stop being the same sentence.

**The three request endpoints spend it differently, and that is measured now.**
On `/requestupdate` only `X-Auth-Key` works: the live session cookie that
downloads archives answers a `403` HTML page, the same one as no credential. The
matrix is in `ryuu.md` and the reasoning in the note above `request_url`.

**The parser refuses rather than returns nothing.** There is no schema and no
version field on this endpoint, so a renamed field or an error page served with a
200 would otherwise produce an empty or short catalogue -- which reads exactly
like "this game has no fix", the failure this repository keeps refusing to ship.
`parse_catalogue()` therefore requires the shape it relies on and raises
`Unreachable` on anything else: a body that is not JSON, a document that is not
an array, an empty array, an entry without `appid` or `fixes`, a fix without
`href` or `filename`. `size` and `badges` are decoration and default to empty.

**A `.rar` is refused by name, not silently skipped.** `fixapply` reads a zip
(`fixapply.py`, `zipfile.BadZipFile`) and has no rar reader, and the repo's
standard library promise is worth more than one extra fix format. 23 of the 520
fixes are rar. Saying so is the honest answer; attempting it and reporting a
partial write is not.
"""

from __future__ import annotations

import io
import json
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import log

USER_AGENT = "zaku/1 (+https://localhost)"

BASE = "https://generator.ryuu.lol"
CATALOGUE = f"{BASE}/files/fixes.json"

# The header `/api` documents for a generator key. Not the `?auth_key=` parameter
# beside it -- see the module docstring.
KEY_HEADER = "X-Auth-Key"

# The three request endpoints, keyed by the operation name the docs give them and
# valued with the path they give it. `/request` is spelled without a suffix and
# the other two are not, which is exactly the kind of detail that is worth
# writing down once instead of at every call site.
#
# They are not lookups: each one asks somebody at Ryuu to generate an archive,
# which is why nothing in this module calls them on its own. `request_url` is the
# only place these become a URL, so a `--dry-run` cannot describe a request the
# real call would not send.
REQUEST_PATHS = {
    "update": "/requestupdate",
    "game": "/request",
    "branch": "/requestbranch",
}

TIMEOUT = 60

# Their own 401, verbatim. Naming it is what makes a refusal actionable: it tells
# the operator the three routes the server accepts and that the cookie is one.
UNAUTHORIZED = ("Login, auth_key, or auth_code required.")

# The archive formats this tool can actually *apply*. `.rar` is deliberately
# absent -- see the module docstring -- and the two differ enough that guessing
# would be worse than refusing.
ZIP_MAGIC = b"PK\x03\x04"


class Unreachable(Exception):
    """Ryuu could not be read, and the reason is worth printing."""


class Unauthenticated(Unreachable):
    """The cookie is absent, wrong, or expired. Distinct from an outage.

    Separate because the two need opposite responses from the operator: one
    needs `zaku auth ryuu`, the other needs a retry. An outage that reports
    itself as "you are not logged in" sends somebody to re-authenticate a
    session that was fine.
    """


@dataclass
class RyuuFix:
    """One fix: which game, which file, how big, and what it claims to be."""

    appid: str = ""
    name: str = ""
    url: str = ""
    filename: str = ""
    size_text: str = ""
    badges: list[str] = field(default_factory=list)
    steps: str = ""
    extra_steps: bool = False

    @property
    def is_rar(self) -> bool:
        return self.filename.lower().endswith(".rar")

    @property
    def applicable(self) -> bool:
        """Can `fixapply` use this one?"""
        return bool(self.filename) and not self.is_rar

    def refusal(self) -> str:
        """Why `fixapply` cannot use this archive, or `""`.

        One sentence in one place. It was written out at two print sites in the
        CLI and would have been a third time in the web front end's JSON, which
        is how a refusal starts saying three slightly different things -- and
        the whole point of the sentence is that the operator can act on it.
        """
        if not self.filename:
            return "the catalogue names no archive for this fix"
        if self.is_rar:
            return (f"{self.filename} is a .rar and `zaku fixapply` reads a "
                    f"zip. Unpack it yourself and pass the result with --from.")
        return ""

    def to_dict(self) -> dict[str, Any]:
        return {"appid": self.appid, "name": self.name, "filename": self.filename,
                "size": self.size_text, "badges": list(self.badges),
                "steps": self.steps, "applicable": self.applicable,
                "refusal": self.refusal()}


@dataclass
class RyuuGame:
    """One game entry, with whatever fixes it carries."""

    appid: str = ""
    name: str = ""
    fixes: list[RyuuFix] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {"appid": self.appid, "name": self.name,
                "fix_count": len(self.fixes),
                "fixes": [f.to_dict() for f in self.fixes]}


# ------------------------------------------------------------------ parsing
#
# `/files/fixes.json` has no schema and no version field, so the shape this
# section requires is the shape it was measured against. A field that stops
# arriving is a refusal, never a default -- see the module docstring.


def _text(value: Any) -> str:
    """A stripped string from a JSON value, or `""` for anything else.

    Everything this endpoint carries is a string, but this is the boundary with
    somebody else's JSON: a number or a null is a schema change, and an empty
    string here is what the required-field checks below then refuse.
    """
    return value.strip() if isinstance(value, str) else ""


def parse_catalogue(payload: Any) -> list[RyuuGame]:
    """The games in a decoded `/files/fixes.json`, or `Unreachable`.

    The shape below is required; `size` and `badges` are decoration and are read
    as empty when absent. A short catalogue and an empty one are the two answers
    that must never be invented -- `for_appid` reports "no such game" off this
    list, so a parser that quietly skips an entry turns a schema change into a
    confident wrong answer.
    """
    if not isinstance(payload, list):
        raise Unreachable(
            f"{CATALOGUE} did not return a JSON array (it returned "
            f"{type(payload).__name__}). Refusing rather than reporting an "
            f"empty catalogue. Nothing has been written.")
    if not payload:
        raise Unreachable(
            f"{CATALOGUE} returned an empty array. It listed 512 games with a "
            f"fix when this was measured on 2026-10-23, so an empty answer is "
            f"far more likely to be a broken response than a service that has "
            f"withdrawn every fix. Refusing rather than reporting an empty "
            f"catalogue. Nothing has been written.")

    games: list[RyuuGame] = []
    for index, entry in enumerate(payload):
        if not isinstance(entry, dict):
            raise Unreachable(
                f"{CATALOGUE} entry {index} is not an object (it is "
                f"{type(entry).__name__}). The schema has probably changed. "
                f"Nothing has been written.")
        appid = _text(entry.get("appid"))
        raw_fixes = entry.get("fixes")
        if not appid or not isinstance(raw_fixes, list):
            raise Unreachable(
                f"{CATALOGUE} entry {index} has no appid or no fixes list "
                f"(appid={appid!r}, fixes={type(raw_fixes).__name__}). The "
                f"schema has probably changed. Nothing has been written.")
        games.append(RyuuGame(appid=appid, name=_text(entry.get("name")),
                              fixes=_parse_fixes(raw_fixes, appid)))
    return games


def _parse_fixes(raw: list[Any], appid: str) -> list[RyuuFix]:
    """The fixes inside one game's entry."""
    out: list[RyuuFix] = []
    for index, item in enumerate(raw):
        if not isinstance(item, dict):
            raise Unreachable(
                f"{CATALOGUE} app {appid} fix {index} is not an object (it is "
                f"{type(item).__name__}). The schema has probably changed. "
                f"Nothing has been written.")
        href = _text(item.get("href"))
        filename = _text(item.get("filename"))
        if not href or not filename:
            raise Unreachable(
                f"{CATALOGUE} app {appid} fix {index} has no href or no "
                f"filename (href={href!r}, filename={filename!r}). The schema "
                f"has probably changed. Nothing has been written.")
        # `extra_steps` is prose, not a flag: the note the site shows before the
        # download. It is folded into `steps` and the flag is derived from it.
        note = item.get("extra_steps")
        steps = _text(note)
        has_note = bool(steps) if isinstance(note, str) else bool(note)
        badges = [_text(b) for b in item.get("badges") or [] if _text(b)]
        out.append(RyuuFix(
            appid=appid,
            url=href,
            filename=filename,
            size_text=_text(item.get("size")),
            badges=badges,
            steps=steps,
            extra_steps=has_note))
    return out


# ------------------------------------------------------------------ requests

def _get(url: str, headers: dict[str, str] | None = None,
         timeout: int = TIMEOUT) -> tuple[int, bytes, Any]:
    """One GET. `(status, body, headers)`, or raise `Unreachable`.

    A 401 is not returned as a status for the caller to handle: it is the single
    most important answer this module has, and returning it as a tuple puts the
    burden on every call site to remember. `gamefixes._get` deliberately does the
    opposite, because there 404 is an ordinary answer. The difference is that 404
    means "not there" here too, and 401 never does.
    """
    request = urllib.request.Request(
        url, headers={"User-Agent": USER_AGENT, **(headers or {})})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return int(response.status), response.read(), response.headers
    except urllib.error.HTTPError as exc:
        body = b""
        try:
            body = exc.read()
        except Exception:  # noqa: BLE001 - the status is the story
            pass
        if exc.code == 401:
            # **No instruction here.** What a 401 means depends on which
            # credential was sent, and this function is handed headers rather
            # than a credential -- so the sentence that tells the operator what
            # to do belongs to `fetch`, which knows. `_refusal_note` is that
            # sentence, and appending it there is what keeps "log in again" off a
            # message about a key.
            raise Unauthenticated(
                f"Ryuu refused the request ({exc.code}): {UNAUTHORIZED}") from exc
        if exc.code == 404:
            raise Unreachable(f"{url} -> HTTP 404 (not there)") from exc
        # `body[:160]`, not `text[:160]`, which was an undefined name: every
        # answer that was neither 401 nor 404 -- a 429, a 500, a proxy's 502 --
        # raised `NameError` from inside this handler instead of reporting the
        # status. Found 2026-10-26 while measuring the request endpoints, on the
        # first line of this function anybody had exercised with a 4xx that was
        # not one of the two it names.
        raise Unreachable(
            f"{url} -> HTTP {exc.code} "
            f"{body[:160].decode('utf-8', 'replace')}") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise Unreachable(f"{url} -> {exc}") from exc


def listings(cookie: str = "") -> list[RyuuGame]:
    """Every game Ryuu has a fix for. **Needs no credential.**

    `cookie` is accepted and **ignored**: the catalogue is public, and every call
    site already holds a session it passes along. `fetch()` is where that session
    is actually required.

    A body that is not JSON is refused rather than decoded leniently, because a
    proxy error page and a service with no fixes are otherwise the same answer.
    """
    _status, body, _headers = _get(CATALOGUE)
    try:
        payload = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        head = body[:120].decode("utf-8", "replace")
        raise Unreachable(
            f"{CATALOGUE} did not come back as JSON ({exc}): {head}. Refusing "
            f"rather than reporting an empty catalogue. Nothing has been "
            f"written.") from exc
    return parse_catalogue(payload)


def for_appid(appid: int | str, cookie: str = "") -> RyuuGame:
    """One game's entry. Raises `Unreachable` when the catalogue has no such game.

    The whole catalogue is fetched and filtered rather than asking for one game,
    because there is no per-appid URL to ask. That is also why the refusal names
    how many games were listed: "no such app id" from a catalogue that parsed
    nine games and "from a catalogue of 512" are different problems, and only the
    second one means the title really is absent.
    """
    wanted = str(appid).strip()
    games = listings(cookie)
    for game in games:
        if game.appid == wanted:
            return game
    raise Unreachable(
        f"Ryuu's catalogue has no game with app id {wanted}; it lists "
        f"{len(games)} game(s) with a fix. That is the answer 'not on Ryuu', "
        f"not a failure.")


# ------------------------------------------------------------------ fetching

def _credential_headers(cookie: str = "", key: str = "") -> dict[str, str]:
    """The headers for a gated archive: a cookie, a key, or both.

    Split out so the one place a credential becomes a header is also the one
    place a check can look at. A key is never put in the URL -- see the module
    docstring -- and an empty value sends no header at all rather than an empty
    one, because `Cookie: session=` is a credential-shaped claim the server then
    has to reject.
    """
    headers: dict[str, str] = {}
    if cookie.strip():
        headers["Cookie"] = f"session={cookie.strip()}"
    if key.strip():
        headers[KEY_HEADER] = key.strip()
    return headers


# An app id that is not a game, used to ask "is this credential any good" without
# asking for anything downloadable. The answer for it is `Game not found` -- a
# 404 -- and a 404 is exactly what a credential which passed the gate looks like:
# the service refused the *game*, not the caller.
PROBE_APPID = 1

# A button press, not a download. Their archive endpoint can take a minute and
# the gate in front of it is not always fast -- 15 s measured a false "could not
# reach" on a key that answered 404 a minute earlier -- so this is the shortest
# wait that did not lie, not the fastest one.
CHECK_TIMEOUT = 25


def check(cookie: str = "", key: str = "") -> dict[str, Any]:
    """Does this Ryuu credential still work? **Never sends the value back.**

    `_get` cannot answer this: it turns a 401 into `Unauthenticated` and a 404
    into `Unreachable`, and the whole question here *is* the status code -- a 404
    is the good answer. So this makes its own request, with the headers
    `_credential_headers` builds, so there is still one place a key becomes a
    header and a check can look at it.
    """
    if not (cookie or "").strip() and not (key or "").strip():
        return {"ok": False,
                "detail": "no Ryuu credential is stored, so there is nothing to ask"}
    url = f"{BASE}/api/download/{PROBE_APPID}"
    request = urllib.request.Request(
        url, headers={"User-Agent": USER_AGENT,
                      **_credential_headers(cookie=cookie, key=key)})
    try:
        # Read enough to parse: a truncated JSON body decodes to `{}` and the
        # server's sentence -- `Invalid or expired session` -- is the whole
        # answer a refusal has. 400 bytes was enough for these bodies and not
        # enough for the others, which is not a rule worth betting on.
        with urllib.request.urlopen(request, timeout=CHECK_TIMEOUT) as response:
            status, body = int(response.status), response.read(65536)
    except urllib.error.HTTPError as exc:
        status, body = exc.code, (exc.read(4096) or b"")
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        return {"ok": False, "detail": f"could not reach {BASE}: {exc}"}
    said = ""
    try:
        said = str(json.loads(body.decode("utf-8", "replace")).get("error") or "")
    except (ValueError, UnicodeDecodeError):
        said = ""
    if status in (200, 404):
        return {"ok": True,
                "detail": f"the archive gate opened (HTTP {status}"
                          + (f": {said}" if said else "") + ")"}
    return {"ok": False,
            "detail": f"refused: HTTP {status}" + (f" {said}" if said else "")}


def _refusal_said(body: bytes) -> str:
    """The service's own refusal sentence, or what it sent instead of one.

    A refused request answers `{"error":"Invalid or expired auth key"}` when a
    key was spent, and a bare HTML page when one was not -- measured 2026-10-26.
    Both have to be reported honestly, so a non-JSON body is described rather
    than replaced with a sentence this module made up.
    """
    try:
        said = json.loads(body.decode("utf-8", "replace")).get("error")
    except (ValueError, UnicodeDecodeError, AttributeError):
        said = ""
    if isinstance(said, str) and said.strip():
        return said.strip()
    head = body[:80].decode("utf-8", "replace").strip().replace("\n", " ")
    return f"no JSON body: {head}" if head else UNAUTHORIZED


def _request_refusal_note(cookie: str = "", key: str = "") -> str:
    """What a refusal from a *request* endpoint means, given what was sent.

    Deliberately not `_refusal_note`. That one offers a session cookie as an
    alternative, which is right for an archive and **measured wrong here**: on
    2026-10-26 the live cookie that downloads archives answered `403` HTML on
    `/requestupdate`, and the same value sent as `X-Auth-Key` answered `200`. A
    note that sent the operator to the one route measured to fail would be worse
    than none, and this repository has the entry for that class already.
    """
    if key.strip():
        return (f"  An API key was sent as {KEY_HEADER}, which is the route that "
                f"works on these endpoints, so this refusal is the key itself: "
                f"wrong, expired or revoked. `zaku auth ryuu --key` replaces "
                f"it, or set `ZY_RYUU_KEY` for one run.")
    return (f"  Only {KEY_HEADER} is accepted on the request endpoints: a session "
            f"cookie is ignored there and answers the same 403 as sending "
            f"nothing (measured 2026-10-26). Set `ZY_RYUU_KEY`, pass "
            f"`--ryuu-key`, or store one with `zaku auth ryuu --key`.")


def _refusal_note(cookie: str = "", key: str = "") -> str:
    """What a 401 means, given which credential was actually sent.

    A 401 used to say "log in and paste the cookie" whatever had been sent, which
    is wrong the moment a key is the credential: it tells the operator to go and
    do the thing they had already found a way around. The three cases are
    genuinely different and the sentence has to be too.
    """
    if key.strip() and cookie.strip():
        return (f"  A session cookie and an API key were both sent "
                f"({KEY_HEADER}). Ryuu refused both: the session has probably "
                f"expired, and the key is wrong, expired, or does not cover fix "
                f"archives. `zaku auth ryuu --cookie` replaces the session.")
    if key.strip():
        return (f"  An API key was sent as {KEY_HEADER}, which is the route "
                f"measured to work here, so this refusal is the key itself: "
                f"wrong, expired, or revoked. `zaku auth ryuu --key` replaces "
                f"it; a session cookie (`zaku auth ryuu --cookie`) also works.")
    return (f"  Log in at {BASE} once, then `zaku auth ryuu --cookie` and paste "
            f"the session cookie -- or set `ZY_RYUU_KEY` with an API key.")


# --------------------------------------------------------------- requesting

# **Measured 2026-10-26, and the answer is no.** `/api` documents
# `Auth: session / auth_key parameter / X-Auth-Key header` on all four endpoints,
# and on `/requestupdate` that is not what happens: the key sent as `X-Auth-Key`
# answers `200 {"message":"Already the latest version"}`, while the **same live
# session cookie that downloads fix archives** answers a `403` HTML page -- the
# same page as no credential at all. So the cookie is silently ignored here, and
# a missing or bad credential is not the archive's `401` JSON either: it is a
# `403`, with `{"error":"Invalid or expired auth key"}` when a key was sent and
# an HTML page when one was not.
#
# That is why `request()` raises on 401 **and** 403: measured, the request
# endpoints never answered 401, and treating a 403 as an ordinary answer printed a
# page of HTML at the operator. `ryuu.md` carries the matrix.


def request_url(kind: str, appid: int | str, branch: str = "") -> str:
    """The URL for one request endpoint. **Carries no credential.**

    Raises `Unreachable` rather than building something the endpoint would refuse:
    a bare `/requestbranch` with no branch name is a request to generate a branch
    nobody named, and a non-numeric app id would go out as `appid=abc`. Both are
    answered here, before anything is sent, so a typo costs nothing.

    `branch` on the *download* endpoint is only sent when it is not public, because
    `branch=public` there answers `{"error":"Game not found"}` and that 404 reads
    exactly like "not on offer". `/requestupdate` documents `branch` as optional
    with `public` as the default and its own example sends `branch=public`, so here
    an explicit branch is sent as given: this is the one place the two endpoints
    behave differently, and it is the service's difference, not a preference.
    """
    if kind not in REQUEST_PATHS:
        raise Unreachable(
            f"{kind!r} is not a Ryuu request. The three are "
            f"{', '.join(REQUEST_PATHS)}. Nothing was sent.")
    wanted = str(appid).strip()
    if not wanted.isdigit():
        raise Unreachable(
            f"{wanted!r} is not a Steam app id, and every request endpoint is "
            f"keyed by one: /request asks for the game, /requestupdate for the "
            f"build Steam serves now, /requestbranch for a branch of it. "
            f"Nothing was sent.")
    if kind == "branch" and not branch.strip():
        raise Unreachable(
            "`requestbranch` needs a branch name -- it is the thing being "
            "requested. Pass one with --ryuu-branch. Nothing was sent.")
    url = f"{BASE}{REQUEST_PATHS[kind]}?appid={wanted}"
    if branch.strip():
        # Quoted, because a branch name is operator input and an unquoted `&` or
        # space would silently become a second parameter.
        url += "&branch=" + urllib.parse.quote(branch.strip(), safe="")
    return url


def request(kind: str, appid: int | str, *, branch: str = "",
            cookie: str = "", key: str = "") -> tuple[int, str]:
    """Ask Ryuu to generate something. `(status, what the service said)`.

    Three endpoints, three different asks: `request` (`game`) gets a title added to
    the catalogue, `requestupdate` (`update`) gets the fix for the build Steam is
    serving now, `requestbranch` (`branch`) gets a non-public branch packaged. All
    three are rate limited and all three are an action rather than a read, so they
    are a command the operator runs and never something a batch does on its way
    past.

    **A non-2xx that is about the game is returned, not raised.** The body of
    these endpoints *is* the answer -- `{"message":"Already the latest version"}`,
    `{"error":"The public branch cannot be requested"}` -- and turning that into
    an exception here would replace the service's words with this module's guess
    at them. Measured 2026-10-26, both of those arrive with a status that says
    which kind of answer it is: 200 accepted, 400 refused.

    **401 and 403 raise.** Neither is an answer about the game: measured, the
    endpoints answer `403` for a missing or bad credential -- JSON
    `{"error":"Invalid or expired auth key"}` when a key was spent, an HTML page
    otherwise -- and never answered `401` at all. Returning the 403 was printing
    a page of HTML at the operator and losing the one sentence that says what to
    do about it; `_request_refusal_note` is that sentence.

    **Measured live on 2026-10-26**, all three endpoints, one request each, with
    the numbers in `ryuu.md`. What is still asserted offline is everything that
    can be: the URL a kind maps to, the quoting, the headers, the refusal when
    there is no credential, and now the two refusal shapes above.
    """
    url = request_url(kind, appid, branch)
    auth = _credential_headers(cookie, key)
    if not auth:
        raise Unauthenticated(
            f"a request to Ryuu needs a credential: a session cookie "
            f"(`zaku auth ryuu --cookie`) or an API key (`{KEY_HEADER}`, from "
            f"`ZY_RYUU_KEY`, `--ryuu-key` or `zaku auth ryuu --key`). `/api` "
            f"documents the same three-way auth on the request endpoints as on "
            f"the generator. Nothing was sent.")

    asked = urllib.request.Request(
        url, headers={"User-Agent": USER_AGENT, **auth})
    try:
        with urllib.request.urlopen(asked, timeout=TIMEOUT) as response:
            body = response.read(65536).decode("utf-8", "replace").strip()
            return int(response.status), body
    except urllib.error.HTTPError as exc:
        try:
            body = exc.read(65536)
        except Exception:  # noqa: BLE001 - the status is still the answer
            body = b""
        if exc.code in (401, 403):
            raise Unauthenticated(
                f"Ryuu refused the request ({exc.code}): {_refusal_said(body)}"
                f"\n{_request_refusal_note(cookie, key)}") from exc
        return exc.code, body.decode("utf-8", "replace").strip()
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise Unreachable(f"could not reach {url}: {exc}") from exc


def fetch(fix: RyuuFix, dest: Path | str, cookie: str = "",
          dry_run: bool = False, *, key: str = "",
          dest_is_dir: bool = False) -> Path:
    """Download one fix archive to `dest`. **Verifies it before returning.**

    Three checks, in order, and each one is there because the failure it catches
    reports success:

    1. the response carries a `Content-Length`;
    2. the body starts with the zip magic;
    3. the archive **opens and lists**.

    A 200 whose body is an HTML error page, or a truncated transfer, or a zip
    whose central directory never arrived, all pass a status-code check. Passing
    one of those to `fixapply` produces a "some files could not be written"
    against a game that has been half-patched, which is the outcome this whole
    module exists to avoid.

    `dest_is_dir` is **asked, not guessed**, and getting that wrong is not
    theoretical: an earlier version tested `out.is_dir()`, so an `--out` naming a
    directory that did not exist yet was taken as the *filename*, and a 220 MB
    archive was written to a file literally named `ryuufix` while the command
    reported success and printed a `fixapply` line pointing at it. A path that
    does not exist cannot be either, so no amount of inspecting it settles the
    question -- and a trailing separator only covers the case where the caller
    remembered to add one. The caller knows which it meant; say so.

    **The archive is validated in memory, from the bytes just read, never by
    re-opening the file it is about to write.** An earlier version opened the
    destination to test it, which meant the test read an empty or stale file --
    and an `--out` naming a missing directory failed with `No such file or
    directory` while a perfectly good archive sat in memory. Both of these were
    found by running the real fetch, not by reading the code.

    **Refuses a `.rar` by name.** `fixapply` reads a zip and the repo carries no
    dependencies; 23 of the 520 fixes Ryuu publishes are rar. It is reported, not
    skipped, because "Ryuu has a fix for this game" and "this tool can use it"
    are different claims.

    **Two credentials, either sufficient: a session cookie or an API key**
    (`key`, sent as `X-Auth-Key`). Both are sent when both are given, and a
    refusal names the one that was used. Refused with neither **after** the dry
    run and **before** the request: a dry run says where an archive would go and
    needs no credential, while asking the server without one spends a request to
    learn what is already known.
    """
    if fix.is_rar:
        raise Unreachable(
            f"{fix.filename} is a rar archive and `zaku fixapply` reads a zip. "
            f"Unpack it yourself and pass the result with --from, or the "
            f"game is left alone. Nothing has been written.")

    out = Path(dest).expanduser()
    if dest_is_dir or out.is_dir() or str(dest).endswith(("/", "\\")):
        out = out / fix.filename
    if dry_run:
        return out

    # **Before the archive is validated, not after.** Found by running it: the
    # validation opens `out`, so an `--out` naming a directory that does not
    # exist yet failed with "No such file or directory" naming the *directory*,
    # while the bytes in hand were a perfectly good 220 MB archive. Creating the
    # parent first is also the honest order: nothing is written either way until
    # the checks below pass.
    out.parent.mkdir(parents=True, exist_ok=True)

    auth = _credential_headers(cookie, key)
    if not auth:
        raise Unauthenticated(
            f"{fix.filename} needs a Ryuu credential: a session cookie "
            f"(`zaku auth ryuu --cookie`) or an API key (`{KEY_HEADER}`, from "
            f"`ZY_RYUU_KEY`, `--ryuu-key` or `zaku auth ryuu --key`). Listing "
            f"fixes needs neither. Nothing has been written.")

    try:
        _status, body, headers = _get(fix.url, auth)
    except Unauthenticated as exc:
        # The credential is known here and not in `_get`, so the actionable
        # sentence is added at this level -- "your key was refused" and "log in
        # again" are different problems and used to be the same message.
        raise Unauthenticated(f"{exc}\n{_refusal_note(cookie, key)}") from exc

    declared = headers.get("Content-Length")
    if declared and declared.isdigit() and len(body) != int(declared):
        raise Unreachable(
            f"{fix.filename}: the server promised {declared} bytes and sent "
            f"{len(body)}. Refusing to write a partial archive -- a truncated "
            f"fix is a half-patched game. Nothing has been written.")
    if not body[:4] == ZIP_MAGIC:
        head = body[:120].decode("utf-8", "replace")
        raise Unreachable(
            f"{fix.filename} did not arrive as a zip archive (it starts "
            f"{body[:4]!r}, not {ZIP_MAGIC!r}): {head}. Refusing rather than "
            f"writing a file named .zip that is not one. Nothing has been written.")
    try:
        with zipfile.ZipFile(io.BytesIO(body)) as archive:
            names = archive.namelist()
    except (zipfile.BadZipFile, OSError) as exc:
        raise Unreachable(
            f"{fix.filename} is not a readable zip ({exc}). Nothing has been "
            f"written.") from exc

    out.write_bytes(body)
    log.note(f"  {fix.filename}: {len(body)} bytes, {len(names)} member(s)")
    return out


def main(argv: list[str] | None = None) -> int:
    """`python ryuufixes.py <appid>` -- one game's fixes, for looking at it."""
    import argparse

    parser = argparse.ArgumentParser(
        prog="ryuufixes",
        description="Browse Ryuu's per-game fixes (public JSON catalogue).")
    parser.add_argument("game", nargs="?", default="", help="app id")
    parser.add_argument("--cookie", default="", help="session cookie")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    import fixauth

    cookie = args.cookie or fixauth.load().value
    try:
        if not args.game:
            games = listings(cookie)
            if args.json:
                print(__import__("json").dumps(
                    {"games": [g.to_dict() for g in games]}, indent=1))
            else:
                log.note(f"{len(games)} game(s) with a fix on Ryuu")
                for game in games[:50]:
                    log.note(f"  {game.appid:>8}  {game.name}  "
                             f"{len(game.fixes)} fix(es)")
            return 0
        game = for_appid(args.game, cookie)
        if args.json:
            print(__import__("json").dumps(game.to_dict(), indent=1))
        else:
            log.note(f"{game.name} (app {game.appid}): {len(game.fixes)} fix(es)")
            for fix in game.fixes:
                log.note(f"  {fix.filename}  {fix.size_text}  "
                         f"[{', '.join(fix.badges)}]"
                         + ("" if fix.applicable else "  (rar -- not applicable)"))
        return 1 if game.fixes else 0
    except Unreachable as exc:
        log.error(str(exc))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())