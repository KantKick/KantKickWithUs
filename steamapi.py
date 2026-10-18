"""App id <-> game name, from the public store. Stdlib only, best effort.

Adapted from the sibling tool's lookup of the same thing. The endpoint order and
the two failure modes worth remembering both come from there:

- `/api/storesearch/` is the primary, and the only search endpoint that still
  answers JSON.
- `/search/suggest` is the fallback and answers **HTML** now. A client that
  expects JSON from it gets a parse error and, if it is quiet about that, no
  results at all -- so the ids are pulled out of `data-ds-appid` attributes.
- `appdetails` does not always answer under the key that was asked for.
  Hollow Knight (367520) comes back keyed `"916000"`, one of its own DLC, with
  the real id in the body as `steam_appid`. Reading `data[str(appid)]` alone
  therefore discards real games.

What this is for here is narrower than it was there. A depot download only needs
an id; the name exists so a person can be told what they are about to download,
and so `--search` can turn a remembered name into one. Everything negative is
cached, because a library of similarly named games re-asks about the same ids
constantly and the store does not need the traffic.

**This only reads public store metadata.** It is not an ownership check and
nothing here should be used as one -- whether an account may download a manifest
is answered by Steam's own CDN handshake, and the only honest answer this tool
can give about that is what the download attempt says.
"""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from typing import Any

import log

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/122.0 Safari/537.36"
)
STORE = "https://store.steampowered.com"
STORE_SEARCH = f"{STORE}/api/storesearch/"
SUGGEST = f"{STORE}/search/suggest"
APPDETAILS = f"{STORE}/api/appdetails"
TIMEOUT = 20

# The store reports a type per app. Only "game" is a game proper; DLC,
# soundtracks, demos, tools and mods come back as their own types. An empty
# type is accepted, because that is what plenty of real entries return and
# refusing them loses the game.
GAME_TYPES = ("game", "")
DEMO_TYPES = ("demo",)

# Both spellings appear in store markup; data-ds-appid is the one Steam puts on
# every match row, so it is tried first.
_APPID_PATTERNS = (
    re.compile(r'data-ds-appid="(\d+)"'),
    re.compile(r"/app/(\d+)"),
)

# Validating a candidate costs one request and a search looks at several, so
# answers are kept -- including the negative ones.
_details_cache: dict[int, "StoreApp | None"] = {}


@dataclass
class StoreApp:
    appid: int
    name: str = ""
    type: str = ""
    is_free: bool = False
    developers: list[str] = field(default_factory=list)
    extra: dict[str, Any] = field(default_factory=dict, repr=False)

    @property
    def is_game(self) -> bool:
        return self.type in GAME_TYPES

    @property
    def is_demo(self) -> bool:
        return self.type in DEMO_TYPES

    def describe(self) -> str:
        bits = [f"{self.appid}"]
        if self.name:
            bits.append(self.name)
        if self.type:
            bits.append(self.type)
        if self.is_free:
            bits.append("free")
        return " - ".join(bits)


def _get_text(url: str, timeout: int = TIMEOUT) -> str | None:
    request = urllib.request.Request(
        url, headers={"User-Agent": USER_AGENT,
                      "Accept": "application/json,text/html"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.read().decode("utf-8", "replace")
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError,
            OSError) as exc:
        log.warn(f"store request failed: {exc}")
        return None


def _get_json(url: str, timeout: int = TIMEOUT) -> dict[str, Any] | None:
    body = _get_text(url, timeout=timeout)
    if not body:
        return None
    try:
        payload = json.loads(body)
    except json.JSONDecodeError:
        log.note("store answered with something that is not JSON")
        return None
    return payload if isinstance(payload, dict) else None


def _entry_for(data: dict[str, Any], appid: int) -> dict[str, Any] | None:
    """The `success` entry out of an appdetails response.

    Steam does not always answer under the id that was asked for, so the
    requested key is used when it is there and otherwise the single successful
    entry is taken and believed. `data[str(appid)]` alone throws away real
    games.
    """
    entry = data.get(str(appid))
    if isinstance(entry, dict) and entry.get("success"):
        return entry
    found = [v for v in data.values()
             if isinstance(v, dict) and v.get("success")]
    return found[0] if found else None


def store_app_from(data: dict[str, Any], appid: int) -> "StoreApp | None":
    """One `StoreApp` out of a decoded `appdetails` payload. No cache, no request.

    Split out of `app_details` so a **captured** response can be replayed: the
    endpoint's shape is not ours to spell, and a check that builds its own payload
    proves only that the parser agrees with itself. `real_620_appdetails.json` is
    a real Portal 2 answer and this is what reads it.

    `None` for a payload the store declined, which is not an error -- the caller
    decides whether "unknown" matters.
    """
    if not isinstance(data, dict):
        return None
    entry = _entry_for(data, appid)
    body = entry.get("data") if entry else None
    if not isinstance(body, dict):
        return None
    overview = body.get("price_overview") or {}
    return StoreApp(
        # steam_appid is the id the store says this entry really is,
        # which is not always the one that was asked for.
        appid=int(body.get("steam_appid") or appid),
        name=body.get("name") or "",
        type=body.get("type", "") or "",
        is_free=bool(overview.get("is_free") or body.get("is_free")),
        developers=[str(d) for d in (body.get("developers") or [])],
        extra=body,
    )


def app_details(appid: int) -> StoreApp | None:
    """What the store says about one app, or None if it does not know it."""
    try:
        appid = int(appid)
    except (TypeError, ValueError):
        return None
    if appid in _details_cache:
        return _details_cache[appid]
    data = _get_json(f"{APPDETAILS}?appids={appid}&filters=basic,price_overview")
    info = store_app_from(data or {}, appid)
    _details_cache[appid] = info
    return info


def dlc_ids(appid: int) -> list[int]:
    """The DLC app ids the store lists for this app, in the order it lists them.

    **Free, because the answer is already in hand.** `appdetails` carries `dlc`
    inside the `basic` filter, which is the filter `app_details` already asks for
    and caches -- so this costs no request at all on a machine that has looked
    the app up before, and exactly one on one that has not. Checked against two
    real titles rather than assumed: with `filters=basic,price_overview`, Portal 2
    (620) answers `"dlc":[323180]` and Stardew Valley (413150) `"dlc":[440820]`.

    **Ids only, because the store sends no names.** A DLC arrives as a bare
    number whatever filters are asked for -- `dlc` is `[{"id":..,"name":..}]` in
    some clients and here it is `[323180]` in all of them -- so `dlc_entries` has
    to ask about each DLC separately. That is why this is a list of ints and the
    two are separate functions: the ids are cheap, the names are not.

    A title the store answers `success: false` for has no entry here, which is an
    answer and not a failure: `[]`, like every title with no DLC.
    """
    info = app_details(int(appid))
    if info is None:
        return []
    raw = info.extra.get("dlc")
    if not isinstance(raw, list):
        return []
    out: list[int] = []
    for value in raw:
        try:
            number = int(value)
        except (TypeError, ValueError):
            continue
        if number > 0 and number not in out:
            out.append(number)
    return out


def dlc_entries(appid: int) -> list[tuple[int, str]]:
    """`(dlc_appid, name)` for every DLC, in the store's order.

    **A name that cannot be had is empty, and the row is still written.** The
    entry is the fact that matters -- Goldberg reports the DLC to the game
    either way, and a row that is merely unnamed still unlocks it -- whereas a
    *missing* row is read by an operator as "this game has no DLC", which is the
    wrong answer written down in the one file they would open to check. Dropping
    it to look tidy is the wrong direction for this one.

    The names come from `app_details`, so they are cached like everything else and
    a game with thirty DLCs costs one request per DLC once, and none after.
    """
    out: list[tuple[int, str]] = []
    for dlc in dlc_ids(appid):
        info = app_details(dlc)
        out.append((dlc, (info.name if info is not None else "") or ""))
    return out


def is_valid_game_candidate(appid: int | str) -> bool:
    """Does this id name something the store recognises as a game?"""
    try:
        info = app_details(int(appid))
    except (TypeError, ValueError):
        return False
    return info is not None and info.is_game


def _as_game(appid: int, fallback_name: str = "") -> StoreApp | None:
    """A candidate as a real store entry, or None if it is not a game."""
    info = app_details(appid)
    if info is None or not info.is_game:
        return None
    if not info.name and fallback_name:
        info.name = fallback_name
    return info


def _from_store_search(query: str, limit: int) -> list[StoreApp]:
    params = {"term": query, "l": "en", "cc": "US"}
    data = _get_json(f"{STORE_SEARCH}?{urllib.parse.urlencode(params)}")
    if not data:
        return []
    results: list[StoreApp] = []
    for entry in (data.get("items") or [])[: limit * 3]:
        raw_id = entry.get("id")
        if not raw_id or not str(raw_id).isdigit():
            continue
        found = _as_game(int(raw_id), entry.get("name") or "")
        if found is not None:
            results.append(found)
        if len(results) >= limit:
            break
    return results


def _appids_from_markup(body: str) -> list[int]:
    """Pull app ids out of the suggest endpoint's HTML.

    Order is kept and duplicates dropped, so the ranking Steam chose survives.
    """
    found: list[int] = []
    for pattern in _APPID_PATTERNS:
        for match in pattern.finditer(body):
            appid = int(match.group(1))
            if appid not in found:
                found.append(appid)
        if found:
            break
    return found


def _from_suggest_markup(query: str, limit: int) -> list[StoreApp]:
    """The suggest endpoint, read as markup.

    It used to answer `{"ids": [...]}` and now answers with a row of anchors, so
    the ids come out of `href`/`data-ds-appid`. The JSON shape is still handled
    in case it returns for some queries.
    """
    params = {"term": query, "f": "games", "cc": "US", "l": "en"}
    body = _get_text(f"{SUGGEST}?{urllib.parse.urlencode(params)}")
    if not body:
        return []
    candidates: list[int] = []
    if body.lstrip()[:1] in "{[":
        try:
            data = json.loads(body)
        except json.JSONDecodeError:
            data = None
        if isinstance(data, dict):
            for entry in (data.get("ids") or [])[: limit * 3]:
                raw = entry.get("id") if isinstance(entry, dict) else None
                if raw and str(raw).isdigit():
                    candidates.append(int(raw))
    if not candidates:
        candidates = _appids_from_markup(body)[: limit * 3]

    results: list[StoreApp] = []
    for appid in candidates:
        found = _as_game(appid)
        if found is not None:
            results.append(found)
        if len(results) >= limit:
            break
    return results


def search(query: str, limit: int = 8) -> list[StoreApp]:
    """Name -> candidate app ids, best match first."""
    query = (query or "").strip()
    if not query:
        return []
    results = _from_store_search(query, limit)
    if results:
        return results
    log.note("store search returned nothing usable; trying the suggest endpoint")
    return _from_suggest_markup(query, limit)


def resolve(query: str) -> StoreApp | None:
    """Accept either an app id or a game name; return the best match.

    An all-digits query is tried as an app id first, so pasting an id is never
    read as a name and searched for.
    """
    query = (query or "").strip()
    if not query:
        return None
    if re.fullmatch(r"\d+", query):
        info = app_details(int(query))
        if info is not None and info.is_game:
            return info
        if info is not None:
            log.warn(f"app id {query} is a {info.type or 'unknown'} entry, "
                     f"not a game")
        else:
            log.warn(f"app id {query} is not on the store")
    candidates = search(query)
    if not candidates:
        return None
    for candidate in candidates:
        if candidate.name and candidate.name.lower() == query.lower():
            return candidate
    return candidates[0]
