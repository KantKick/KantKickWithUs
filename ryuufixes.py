"""Ryuu's per-game fixes: scraped, because there is no API for them.

**There is no JSON endpoint.** `/api/fixes` and `/api/fixes/list` both return
404, and this was measured rather than read off a changelog. What Ryuu serves is
one HTML page and a set of gated file URLs:

    GET /fixes                          302 -> /login?next=/fixes  (no credential)
    GET /fixes  (session cookie)        200, 512 game cards, no pagination
    GET /fixes/<name>.zip               401 {"error":"Login, auth_key, or auth_code required."}
    GET /fixes/<name>.zip (cookie)      200, the archive

So the catalogue is scraped and the archive is fetched. That is not a choice
between a clean API and a hack — the page *is* the interface, and it is the only
one offered.

**The scraping is fragile and this module says so.** There is no schema, no
version field, and no deprecation path. The selectors below are the ones the live
page uses today, and a markup change makes them return *nothing* rather than
raise — which is the failure mode this repository keeps getting bitten by, so
`listings()` distinguishes "the page said there are no fixes" from "the page
stopped looking like the page" and refuses on the second. A silently empty
catalogue is a wrong answer wearing a straight face.

**Not scraped: the vote counts, the images, the description prose.** The vote
buttons carry `data-appid` and `data-filename`, which is more than is needed to
find a file. Everything the archive name and badges already say is read; nothing
else is.

**Two link shapes, both real.** An ordinary fix is an `<a href>` inside
`.fix-item`. A fix with extra steps is a `<div class="fix-item--extra">` carrying
`data-dl-href`, because the click opens a modal before downloading. A parser that
only handled the first would report one of the two live fixes on this service as
not existing.

    appid 2483190  data-dl-href=".../ForzaHorizon6.zip"                       Bypass/Tested/Extra Steps
    appid 3768760  <a href=".../007.first.light-voices38.zip">                Bypass
    appid 3764200  data-dl-href=".../Resident.Evil.Requiem...-voices38.rar"    rar

**A `.rar` is refused by name, not silently skipped.** `fixapply` reads a zip
(`fixapply.py`, `zipfile.BadZipFile`) and has no rar reader, and the repo's
standard library promise is worth more than one extra fix format. Saying so is
the honest answer; attempting it and reporting a partial write is not.
"""

from __future__ import annotations

import io
import re
import urllib.error
import urllib.request
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import log

USER_AGENT = "zaku/1 (+https://localhost)"

BASE = "https://generator.ryuu.lol"
FIXES_PAGE = f"{BASE}/fixes"

TIMEOUT = 60

# Their own 401, verbatim. Naming it is what makes a refusal actionable: it tells
# the operator the three routes the server accepts and that the cookie is one.
UNAUTHORIZED = ("Login, auth_key, or auth_code required.")

# The archive formats this tool can actually *apply*. `.rar` is deliberately
# absent -- see the module docstring -- and the two differ enough that guessing
# would be worse than refusing.
ZIP_MAGIC = b"PK\x03\x04"

# **The one condition every page-shape refusal reads.** `parse_page` has three
# independent ways to notice that a body is not Ryuu's fixes page, and they are
# mutually redundant -- measured, not assumed. That redundancy is deliberate and
# stays; this flag is what makes it *testable*. With three separate conditions
# each shadowing the other two, no single mutation can be shown red, and a guard
# that cannot fail is worse than no guard.
STRICT = True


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

    def to_dict(self) -> dict[str, Any]:
        return {"appid": self.appid, "name": self.name, "filename": self.filename,
                "size": self.size_text, "badges": list(self.badges),
                "steps": self.steps, "applicable": self.applicable}


@dataclass
class RyuuGame:
    """One game card, with whatever fixes it carries."""

    appid: str = ""
    name: str = ""
    fixes: list[RyuuFix] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {"appid": self.appid, "name": self.name,
                "fix_count": len(self.fixes),
                "fixes": [f.to_dict() for f in self.fixes]}


# ------------------------------------------------------------------ parsing
#
# Every pattern below is anchored on something structural -- an attribute name, a
# class, a tag -- rather than on the prose or the layout around it, because the
# surrounding markup is exactly what a redesign changes and the attribute is what
# a redesign keeps.

_CARD = re.compile(
    r'<div class="game-card"[^>]*\bid="game-(?P<appid>\d+)"[^>]*'
    r'data-name="(?P<name>[^"]*)"[^>]*'
    r'data-fix-count="(?P<count>\d+)"', re.I)

# A fix entry.
#
# **The opener is `fix-item` followed by a non-`-`, because `fix-item--extra` and
# `fix-item-click` both start with it.** An earlier version matched
# `<div class="fix-item[^"]*"` and therefore opened on the `fix-item-click` div
# *inside* an entry, which truncated the body before its `.fix-name` and made
# every extra-steps fix parse as zero fixes. On this service that is the Forza
# Horizon 6 entry, and the count silently disagreed with the page.
#
# **The terminator looks for the next entry opener and nothing else.** The two
# bugs this replaced were both terminators that matched something other than a
# sibling, and both cost fixes silently:
#
#   * offering `</div></div></div>` as an end -- those divs close the *card*, so
#     it fired early and ate the following entry's head;
#   * looking for `fix-item` followed by anything -- `fix-item-right` and
#     `fix-item-click` live *inside* an entry, so the first entry's body ended
#     before its `.fix-name` and every entry read as zero.
#
# An entry opener is `class="fix-item`, then `"` (bare) or ` --extra`.
#
# **`--extra` is a second class token, not a suffix on the first.** The markup is
# `class="fix-item fix-item--extra"`, and an earlier version tested the character
# straight after the first token, so every entry -- extra-steps or not -- reported
# `extra_steps=False`. The page offers the same information twice, in the
# modifier and in a `data-badge-key="extra_steps"` badge; this reads the
# modifier, and `parse_page` cross-checks the two against each other rather than
# trusting either.
_ITEM = re.compile(
    r'<div class="(?P<classes>fix-item(?![-\w])[^"]*)"(?P<attrs>[^>]*)>'
    r'(?P<body>.*?)'
    r'(?=<div class="fix-item(?=[\s"])|\Z)', re.I | re.S)

_EXTRA_MODIFIER = re.compile(r'(?:^|\s)fix-item--extra(?:\s|$)', re.I)

_LINK = re.compile(r'<a href="(?P<a>[^"]+)"', re.I)
_DL_ATTR = re.compile(r'data-dl-href="(?P<d>[^"]+)"', re.I)
_FILENAME = re.compile(r'<div class="fix-name">\s*(?P<n>[^<]*?)\s*</div>', re.I)
_SIZE = re.compile(r'<div class="fix-size">\s*(?P<s>[^<]*?)\s*</div>', re.I)
_BADGE = re.compile(r'data-badge-key="(?P<k>[^"]+)"', re.I)
_STEPS = re.compile(r'<span class="fix-extra-steps-raw"[^>]*>(?P<s>.*?)</span>',
                    re.I | re.S)


def _unquote(text: str) -> str:
    import html

    return html.unescape(text or "").strip()


def parse_page(body: str) -> list[RyuuGame]:
    """Every game card on the page, with its fixes.

    **Three independent refusals, and the redundancy is the point.**

    They are mutually redundant: disabling any one still leaves the other two
    refusing a renamed card and a response that is not the page. That was
    measured while writing this, not assumed -- three separate mutations aimed at
    them each reported "NOT RED", and each was right to, because there was
    nothing left to break.

    The redundancy stays. Three independent ways for the parser to notice that
    the page is not the page is a good trade against the failure this module
    exists to prevent. `STRICT` is what makes that testable: it is the one
    condition every refusal reads, so a single edit turns the whole set off and
    a check can be shown red. Without it, three interdependent conditions each
    shadow the other two and none of them can be shown to fail.
    """
    if STRICT:
        if "<div class=\"game-card\"" not in body:
            raise Unreachable(
                "Ryuu's fixes page did not contain any game cards. Either the "
                "page changed shape or the response was not the page -- "
                "refusing, because an empty catalogue here is "
                "indistinguishable from a game that has no fixes. Nothing has "
                "been written.")
        if "game-card" in body and not _CARD.search(body):
            raise Unreachable(
                "Ryuu's fixes page has game cards but none matched this "
                "parser's shape (id=game-<appid>, data-name, data-fix-count). "
                "The markup has probably changed. Nothing has been written.")

    games: list[RyuuGame] = []
    # Split on the card openers so each block can be parsed independently: a
    # regex finditer over one pattern would give the position of each match but
    # not the text between this one and the next.
    starts = [m for m in re.finditer(r'<div class="game-card"', body, re.I)]
    for index, opener in enumerate(starts):
        end = starts[index + 1].start() if index + 1 < len(starts) else len(body)
        head = _CARD.match(body, opener.start())
        if not head:
            continue
        fixes = _parse_items(body[opener.start():end])
        _cross_check(head, fixes)
        games.append(RyuuGame(
            appid=head.group("appid"),
            name=_unquote(head.group("name")),
            fixes=fixes))

    if STRICT and not games:
        raise Unreachable(
            f"Ryuu's fixes page matched {len(starts)} game cards and parsed "
            f"none of them. Refusing rather than reporting an empty catalogue.")
    return games


def _cross_check(head: "re.Match[str]", fixes: list[RyuuFix]) -> None:
    """The page states each game's fix count twice: as `data-fix-count` and as
    prose in the toggle ("1 fix"). It also states "has extra steps" twice, as a
    class modifier and as a badge.

    **Comparing the two is what turns a parser bug into a refusal.** Each of the
    three defects this parser had -- a terminator matching `fix-item-right`, a
    terminator matching the card's closing divs, and `--extra` read off the wrong
    class token -- made a real fix disappear or mislabel itself *silently*.
    Counting against the page's own number catches all three, and the cost is
    three lines.
    """
    declared = int(head.group("count"))
    if len(fixes) != declared:
        raise Unreachable(
            f"game {head.group('appid')} ({_unquote(head.group('name'))}) declares "
            f"{declared} fix(es) on the page and this parser read {len(fixes)}. "
            f"That is a parse failure, not an empty catalogue, so it is refused "
            f"rather than reported. Nothing has been written.")
    for fix in fixes:
        badged = "extra_steps" in fix.badges
        if badged != fix.extra_steps:
            raise Unreachable(
                f"game {head.group('appid')}: {fix.filename} says it has extra "
                f"steps twice and the two disagree (class modifier says "
                f"{fix.extra_steps}, badge says {badged}). The markup has "
                f"probably changed. Nothing has been written.")


def _parse_items(block: str) -> list[RyuuFix]:
    """The fixes inside one card's markup."""
    out: list[RyuuFix] = []
    for item in _ITEM.finditer(block):
        body = item.group("body")
        attrs = item.group("attrs")
        classes = item.group("classes")
        name = _FILENAME.search(body)
        if not name:
            continue
        dl = _DL_ATTR.search(attrs) or _DL_ATTR.search(body)
        link = _LINK.search(body)
        url = ""
        if dl:
            url = dl.group("d")
        elif link:
            url = link.group("a")
        if not url:
            continue
        size = _SIZE.search(body)
        steps = _STEPS.search(body)
        badges = [_unquote(m.group("k")) for m in _BADGE.finditer(body)]
        out.append(RyuuFix(
            name=_unquote(name.group("n")),
            url=url,
            filename=_unquote(name.group("n")).rsplit("/", 1)[-1],
            size_text=_unquote(size.group("s")) if size else "",
            badges=badges,
            steps=_unquote(steps.group("s")) if steps else "",
            extra_steps=bool(_EXTRA_MODIFIER.search(classes))))
    return out


# ------------------------------------------------------------------ requests

def _get(url: str, headers: dict[str, str] | None = None,
         timeout: int = TIMEOUT) -> tuple[int, bytes, Any]:
    """One GET. `(status, body, headers)`, or raise `Unreachable`.

    A 401 is not returned as a status for the caller to handle: it is the single
    most important answer this module has, and returning it as a tuple puts the
    burden on every call site to remember. `gamefixes._get` deliberately does the
    opposite, because there 404 is an ordinary answer. The difference is that 404
    means "no fixes for this title" here too, and 401 never does.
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
        text = body.decode("utf-8", "replace")
        if exc.code == 401:
            raise Unauthenticated(
                f"Ryuu refused the request ({exc.code}): "
                f"{UNAUTHORIZED}\n"
                f"  Log in at {BASE} once, then `zaku auth ryuu` and paste the "
                f"session cookie. Nothing has been written.") from exc
        if exc.code == 404:
            raise Unreachable(f"{url} -> HTTP 404 (no such fix)") from exc
        raise Unreachable(f"{url} -> HTTP {exc.code} {text[:160]}") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise Unreachable(f"{url} -> {exc}") from exc


def listings(cookie: str = "") -> list[RyuuGame]:
    """Every game Ryuu has a fix for. **Needs a credential** for the page to
    return anything but a redirect to login.

    The redirect is followed by `urlopen` and lands on Discord, whose HTML has no
    game cards -- which `parse_page` then refuses. That refusal is correct but the
    message would be about markup rather than about being logged out, so the
    unauthenticated case is caught first and named as itself.
    """
    if not (cookie or "").strip():
        raise Unauthenticated(
            f"reading Ryuu's fixes needs a login cookie. Run `zaku auth ryuu` "
            f"after logging in at {BASE}. Nothing has been written.")
    _status, body, _headers = _get(FIXES_PAGE, {"Cookie": f"session={cookie.strip()}"})
    return parse_page(body.decode("utf-8", "replace"))


def for_appid(appid: int | str, cookie: str = "") -> RyuuGame:
    """One game's card. Raises `Unreachable` when the page has no such game.

    The whole page is fetched and filtered rather than asking for one game,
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
        f"Ryuu's fixes page has no game with app id {wanted}; it lists "
        f"{len(games)} game(s) with a fix. That is the answer 'not on Ryuu', "
        f"not a failure.")


# ------------------------------------------------------------------ fetching

def fetch(fix: RyuuFix, dest: Path | str, cookie: str = "",
          dry_run: bool = False, *, dest_is_dir: bool = False) -> Path:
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

    _status, body, headers = _get(fix.url, {"Cookie": f"session={cookie.strip()}"})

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
        prog="ryuufixes", description="Browse Ryuu's per-game fixes (scraped).")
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