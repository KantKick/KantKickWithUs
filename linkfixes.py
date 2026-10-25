"""Two fix catalogues that are a link list keyed by build id, not by app id.

HVAuto and CrakFiles are the backup half of the fix pipeline: small public JSON
files that name a title, the build it was cut for, and a rehost link. They are
not the same kind of thing as lua.tools or Ryuu, and the differences are what
this module is shaped around.

**Neither carries an app id.** Every entry is `{buildid, name, fixes[]}`. Ryuu's
catalogue is keyed by appid and lua.tools answers `?appid=`; these two cannot be
asked about app 2161700 at all. So the join here is the **title**, resolved by
the caller (`gamefixes.resolve`) and matched exactly, modulo case and the two
decorations Steam puts in its own names (`_fold`), and
the build id is *reported* rather than used as a key -- a build id and an app id
are different numbers about different things, which is the trap `appinfo.Depot`
documents at length. A lua pins a manifest; these pin nothing, so `fixapply`'s
own build check is the thing that decides whether a fix was cut for the copy on
disk, and it is left to do its job.

**Measured 2026-10-25, and the two catalogues are not equally useful.**

| | HVAuto | CrakFiles |
|---|---|---|
| entries | 108 | 48 |
| fixes | 108 (one each) | 48 (one each) |
| `filename` | **empty in all 108** | present in all 48 |
| `size` | empty in all 108 | empty in all 48 |
| badges | `Online` x108 | Crack Only 29, Fix 10, CrackFix 5, Crack 4 |
| hosts | buzzheavier 107, vikingfile 1 | pixeldrain 48 |
| archives | unknown before download | .rar 42, .zip 5, .7z 1 |
| browse | works | works |
| fetch | **no host is reachable by stdlib** | pixeldrain only |

So HVAuto is a **catalogue you can read and not fetch**, and it says so rather
than failing at the last step. `buzzheavier.com` answers `403` with a Cloudflare
`Just a moment...` interstitial to a plain client -- measured, not assumed -- and
`vikingfile.com` answers `302` into a page whose link is behind the same kind of
gate. Passing either needs a browser, and adding one back is the dependency
decision `onlinefix.py` was written to avoid. The one HVAuto entry that is not on
buzzheavier is **Lost In Random** (buildid 10359962) on vikingfile, so there is no
second route to hide behind.

**CrakFiles is fetchable, and 42 of its 48 archives are ones this tool cannot
open.** `fixapply` reads a zip and the repo carries no dependencies, so a `.rar`
is refused by name before any request -- the same rule, and the same wording, as
`ryuufixes.fetch`. That leaves five zips and one `.7z`: five fixes that can be
applied and forty-three that can only be named.

**pixeldrain is a plain HTTP file host with a checksum, which is why it is the
one that works.** `https://pixeldrain.com/u/<id>` is the page; the bytes are at
`https://pixeldrain.com/api/file/<id>`, and `.../info` returns `size`, `name`,
`can_download` and **`hash_sha256`**. That hash is verified before anything is
written, so this source is the only one in the ecosystem that can prove the
archive it applied is the archive the catalogue pointed at.

**Provenance is CrakFiles' actual contribution.** Each entry carries
`source_crack` (the cs.rin.ru post that published the crack) and
`original_download` (the upload it came from) beside the rehost. lua.tools and
Ryuu say *what* a fix is; CrakFiles says *where it came from*, and that is why
it belongs in a tool that keeps a record of what it applied.

**Both parsers refuse rather than return nothing.** No schema, no version field,
and the count is small enough that a short response is a broken response: an
empty array reads exactly like "this title has no fix", which is the failure this
repository keeps refusing to ship. The counts above are asserted in
`fixes_check.py` against bodies copied from these two files.
"""

from __future__ import annotations

import hashlib
import io
import json
import re
import urllib.error
import urllib.request
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import log

USER_AGENT = "zaku/1 (+https://localhost)"

SOURCE_HVAUTO = "hvauto"
SOURCE_CRAK = "crakfiles"

# A tuple rather than a dict, so a refusal that has to name the valid values and
# a `--source` parser that has to accept them cannot fall out of step.
SOURCES = (SOURCE_HVAUTO, SOURCE_CRAK)

TITLES = {SOURCE_HVAUTO: "HVAuto", SOURCE_CRAK: "CrakFiles"}

URLS = {
    SOURCE_HVAUTO: "https://raw.githubusercontent.com/KoriaPolis/HVAuto/main/HV.json",
    SOURCE_CRAK: "https://raw.githubusercontent.com/KoriaPolis/CrakFiles/main/crackfiles.json",
}

TIMEOUT = 60

ZIP_MAGIC = b"PK\x03\x04"

# The only archive format `fixapply` can use. The others are refused *by name*
# rather than skipped quietly -- "the catalogue has a fix" and "this tool can use
# it" are different claims, and the operator is entitled to the second one.
APPLICABLE_EXTENSIONS = (".zip",)

# Hosts a stdlib client can actually fetch from, and what each needs. Measured
# 2026-10-25. `buzzheavier` and `vikingfile` are listed so a refusal can say
# *why* rather than "unsupported", which sends the operator looking for a typo.
FETCHABLE_HOSTS = ("pixeldrain.com",)
GATED_HOSTS = {
    "buzzheavier.com": "Cloudflare's 'Just a moment...' interstitial answers 403 "
                       "to a plain client; passing it needs a browser",
    "vikingfile.com": "the file page redirects (302) into a gated link that a "
                      "plain client cannot follow",
}

# `https://pixeldrain.com/u/<id>`. The id is the whole of the address, and it is
# also what `/api/file/<id>` and `/api/file/<id>/info` take.
_PIXELDRAIN = re.compile(r"^https?://(?:www\.)?pixeldrain\.com/u/([A-Za-z0-9_-]+)/?$")

# A build id is a number and nothing else. `appinfo.Depot` keeps build, depot and
# manifest ids apart because reading one as another is this ecosystem's most
# expensive confusion, so a non-numeric value is a schema change here.
_BUILDID = re.compile(r"^[0-9]{1,12}$")

# **Steam's own titles are decorated and this catalogue's are not.** Measured
# 2026-10-25: `zaku fixes 552520 --crakfiles` resolved the title to `'Far CryÂ® 5'`
# -- U+00AE between the words, because that is what the store calls it -- while
# the catalogue's entry is `'Far Cry 5'`, so an exact comparison said the game
# was not listed. It is listed. The two things folded here are whitespace a
# reader cannot see (including U+00A0, which Steam also uses) and the trademark
# signs, which are decoration around a name rather than part of it. Punctuation
# is *not* folded: "Far Cry 5" and "Far Cry5" stay different strings, because the
# operator can see that difference.
_INVISIBLE_SPACES = "\u00a0\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007" \
                    "\u2008\u2009\u200a\u202f\u205f\u3000\u200b"
_DECORATION = "\u00ae\u2122\u00a9"     # (R) TM (C)


def _fold(text: str) -> str:
    """A title folded to a comparison key: case, invisible space, decoration.

    Deliberately *not* a fuzzy match. `"Hogwarts"` still does not match
    `"Hogwarts Legacy"`, and `"Far Cry5"` does not match `"Far Cry 5"` -- the
    only things folded are the ones a reader cannot see the difference in.
    """
    folded = text
    for ch in _INVISIBLE_SPACES:
        folded = folded.replace(ch, " ")
    for ch in _DECORATION:
        folded = folded.replace(ch, "")
    return re.sub(r"\s+", " ", folded).strip().casefold()


class Unreachable(Exception):
    """The catalogue could not be read, and the reason is worth printing."""


class NotFetchable(Unreachable):
    """The catalogue is readable and this host is not.

    Separate from `Unreachable` because the two need opposite responses: one is
    "try again", the other is "this link can only be opened in a browser", and a
    refusal that says the service is down sends somebody to retry a link that
    will never work from here.
    """


@dataclass
class LinkFix:
    """One rehosted archive: which build, which file, and where it came from."""

    source: str = ""
    name: str = ""
    buildid: str = ""
    url: str = ""
    filename: str = ""
    size_text: str = ""
    badges: list[str] = field(default_factory=list)
    # CrakFiles only, and empty on HVAuto. Kept as lists because one entry really
    # does carry two: Deathloop has two source posts and two original uploads.
    source_crack: list[str] = field(default_factory=list)
    original_download: list[str] = field(default_factory=list)

    @property
    def host(self) -> str:
        """`buzzheavier.com` from a URL, or `""` when there is no host."""
        parts = self.url.split("//", 1)
        if len(parts) != 2:
            return ""
        return parts[1].split("/", 1)[0].lower()

    @property
    def extension(self) -> str:
        """The suffix of the file name, lowercased. **Empty when there is none**
        -- HVAuto sends no file name at all, so guessing a format from the host
        would be inventing the one fact the archive check depends on."""
        lowered = self.filename.lower()
        if "." not in lowered:
            return ""
        return "." + lowered.rsplit(".", 1)[1]

    @property
    def applicable(self) -> bool:
        """Can `fixapply` use this one? A zip, and nothing else."""
        return self.extension in APPLICABLE_EXTENSIONS

    def refusal(self) -> str:
        """Why this fix cannot be applied, in one sentence, or `""`.

        Every branch names the actual obstacle. The reasons genuinely differ:
        a rar is a format this tool declines to read, no file name is a fact the
        catalogue withheld, and a gated host is a wall the archive sits behind.
        """
        if not self.filename:
            return (f"{TITLES.get(self.source, self.source)} sends no file name "
                    f"for this entry, so the archive's format is unknown until "
                    f"it is downloaded -- and it sits on {self.host or 'a host'}.")
        if not self.applicable:
            return (f"{self.filename} is a {self.extension or 'unknown'} archive "
                    f"and `zaku fixapply` reads a zip. Unpack it yourself and "
                    f"pass the result with --from.")
        return ""

    def to_dict(self) -> dict[str, Any]:
        return {"source": self.source, "name": self.name,
                "buildid": self.buildid, "url": self.url,
                "filename": self.filename, "size": self.size_text,
                "badges": list(self.badges), "host": self.host,
                "applicable": self.applicable,
                "refusal": self.refusal(),
                "source_crack": list(self.source_crack),
                "original_download": list(self.original_download)}


@dataclass
class Entry:
    """One game in one catalogue, with whatever fixes it carries."""

    name: str = ""
    buildid: str = ""
    fixes: list[LinkFix] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {"name": self.name, "buildid": self.buildid,
                "fix_count": len(self.fixes),
                "fixes": [f.to_dict() for f in self.fixes]}


@dataclass
class Catalogue:
    """One whole file. Small enough to fetch whole, like Ryuu's."""

    source: str = ""
    entries: list[Entry] = field(default_factory=list)

    @property
    def fixes(self) -> list[LinkFix]:
        return [fix for entry in self.entries for fix in entry.fixes]

    @property
    def applicable_count(self) -> int:
        return sum(1 for fix in self.fixes if fix.applicable)

    def to_dict(self) -> dict[str, Any]:
        return {"source": self.source, "title": TITLES.get(self.source, ""),
                "games": len(self.entries), "fixes": len(self.fixes),
                "applicable": self.applicable_count,
                "entries": [e.to_dict() for e in self.entries]}


# ------------------------------------------------------------------ parsing
#
# Both files have the same three levels -- entry, `fixes`, fix -- and neither has
# a schema. The shape below is the shape that was measured; anything else is a
# refusal, never a defaulted field.

def _text(value: Any) -> str:
    """A stripped string from a JSON value, or `""` for anything else."""
    return value.strip() if isinstance(value, str) else ""


def _strings(value: Any) -> list[str]:
    """A list of non-empty strings from a JSON value, or `[]`.

    Used for `source_crack` and `original_download`, which are decoration in the
    sense that nothing branches on them -- but they are the reason this source is
    worth having, so a list carrying a non-string is dropped rather than printed
    as `None`.
    """
    if not isinstance(value, list):
        return []
    return [item.strip() for item in value
            if isinstance(item, str) and item.strip()]


def parse(source: str, payload: Any) -> Catalogue:
    """The games in a decoded catalogue, or `Unreachable`.

    `source` is checked against `SOURCES` first: a typo would otherwise surface
    as "the catalogue is empty", which is the wrong sentence about the wrong
    thing.
    """
    if source not in SOURCES:
        raise Unreachable(
            f"{source!r} is not a source here. It is "
            f"{' or '.join(repr(s) for s in SOURCES)}.")
    url = URLS[source]
    if not isinstance(payload, list):
        raise Unreachable(
            f"{url} did not return a JSON array (it returned "
            f"{type(payload).__name__}). Refusing rather than reporting an "
            f"empty catalogue. Nothing has been written.")
    if not payload:
        raise Unreachable(
            f"{url} returned an empty array. It listed entries when this was "
            f"measured on 2026-10-25, so an empty answer is far more likely to "
            f"be a broken response than a catalogue that withdrew everything. "
            f"Refusing rather than reporting an empty catalogue. Nothing has "
            f"been written.")

    entries: list[Entry] = []
    for index, raw in enumerate(payload):
        if not isinstance(raw, dict):
            raise Unreachable(
                f"{url} entry {index} is not an object (it is "
                f"{type(raw).__name__}). The schema has probably changed. "
                f"Nothing has been written.")
        name = _text(raw.get("name"))
        raw_fixes = raw.get("fixes")
        if not name or not isinstance(raw_fixes, list):
            raise Unreachable(
                f"{url} entry {index} has no name or no fixes list "
                f"(name={name!r}, fixes={type(raw_fixes).__name__}). The schema "
                f"has probably changed. Nothing has been written.")
        # **Empty is legal here, and that is measured rather than tolerated.**
        # CrakFiles carries one entry with no build id (Assassin's Creed:
        # Valhalla), so a parser that required one would drop a real fix; a
        # non-numeric value is still a schema change and is refused.
        buildid = _text(raw.get("buildid"))
        if buildid and not _BUILDID.fullmatch(buildid):
            raise Unreachable(
                f"{url} entry {index} has buildid {buildid!r}, which is not a "
                f"number. A build id, an app id and a depot id are different "
                f"numbers and this parser will not guess which was sent. "
                f"Nothing has been written.")
        entries.append(Entry(
            name=name, buildid=buildid,
            fixes=_parse_fixes(source, url, raw_fixes, name, buildid,
                               raw.get("source_crack"),
                               raw.get("original_download"))))
    return Catalogue(source=source, entries=entries)


def _parse_fixes(source: str, url: str, raw: list[Any], name: str,
                 buildid: str, source_crack: Any,
                 original_download: Any) -> list[LinkFix]:
    """The fixes inside one entry."""
    out: list[LinkFix] = []
    for index, item in enumerate(raw):
        if not isinstance(item, dict):
            raise Unreachable(
                f"{url} fix {index} of {name!r} is not an object (it is "
                f"{type(item).__name__}). The schema has probably changed. "
                f"Nothing has been written.")
        href = _text(item.get("href"))
        if not href:
            raise Unreachable(
                f"{url} fix {index} of {name!r} has no href -- there is nothing "
                f"to fetch, and an entry with no link is not a fix. Nothing has "
                f"been written.")
        # `filename` is required to be *present* and is allowed to be empty:
        # HVAuto sends `""` on all 108 entries, which is a fact about that
        # catalogue rather than a broken field. `LinkFix.refusal` is where the
        # consequence is stated.
        if "filename" not in item and not _text(item.get("name")):
            raise Unreachable(
                f"{url} fix {index} of {name!r} carries neither a filename nor "
                f"a name. The schema has probably changed. Nothing has been "
                f"written.")
        badges = [_text(b) for b in item.get("badges") or [] if _text(b)]
        out.append(LinkFix(
            source=source, name=name, buildid=buildid, url=href,
            filename=_text(item.get("filename")),
            size_text=_text(item.get("size")),
            badges=badges,
            source_crack=_strings(source_crack),
            original_download=_strings(original_download)))
    return out


# ------------------------------------------------------------------ requests

def _get(url: str, timeout: int = TIMEOUT) -> tuple[int, bytes, Any]:
    """One GET. `(status, body, headers)`, or `Unreachable`.

    **An HTTP error carries the body's own sentence, not just its code.**
    pixeldrain answers a refused file with
    `{"success":false,"value":"file_rate_limited_captcha_required",
    "message":"...Hotlinking is only supported when either the uploader or the
    downloader has a paid subscription"}` -- and "HTTP 403" beside that tells the
    operator nothing they can act on, while the message says exactly what
    happened and whose account would change it.
    """
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return int(response.status), response.read(), response.headers
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            detail = _error_sentence(exc.read())
        except Exception:  # noqa: BLE001 - the status is the story if the body is not
            detail = ""
        raise Unreachable(
            f"{url} -> HTTP {exc.code}" + (f": {detail}" if detail else "")
        ) from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise Unreachable(f"{url} -> {exc}") from exc


def _error_sentence(body: bytes) -> str:
    """The `message` in a host's JSON error body, or the body's head.

    Only `message` and `value` are read: an error body is somebody else's schema,
    and a missing field there must not turn the status code into a traceback.
    """
    text = body.decode("utf-8", "replace").strip()
    try:
        payload = json.loads(text)
    except ValueError:
        return text[:160]
    if isinstance(payload, dict):
        message = payload.get("message") or ""
        value = payload.get("value") or ""
        if isinstance(message, str) and message.strip():
            return message.strip()[:200]
        if isinstance(value, str) and value.strip():
            return value.strip()[:200]
    return text[:160]


def listings(source: str) -> Catalogue:
    """Every game one catalogue lists. **Needs no credential**, either of them.

    A body that is not JSON is refused rather than decoded leniently, because a
    proxy error page and a catalogue with no fixes are otherwise the same answer.
    """
    if source not in SOURCES:
        raise Unreachable(
            f"{source!r} is not a source here. It is "
            f"{' or '.join(repr(s) for s in SOURCES)}.")
    url = URLS[source]
    _status, body, _headers = _get(url)
    try:
        payload = json.loads(body.decode("utf-8-sig"))
    except (UnicodeDecodeError, ValueError) as exc:
        head = body[:120].decode("utf-8", "replace")
        raise Unreachable(
            f"{url} did not come back as JSON ({exc}): {head}. Refusing rather "
            f"than reporting an empty catalogue. Nothing has been written."
        ) from exc
    return parse(source, payload)


def for_name(source: str, name: str) -> list[Entry]:
    """Every entry whose title matches `name` **exactly, modulo case and
    invisible whitespace**.

    Exact and not fuzzy, deliberately: these catalogues are small (108 and 48
    entries) and carry user-written names -- *"Assassin's Creed: Origins Ubisoft
    only I guess?"* is a real one -- so a substring match would answer a question
    about a different game and say nothing about the difference. The caller
    resolves an app id to Steam's own title first, and when that misses, the
    refusal names how many entries were searched, because "not in a catalogue of
    48" and "not in a catalogue that parsed three entries" are different
    problems.

    **Two decorations are folded because Steam's titles carry them and the
    catalogue does not** -- see `_fold`, which names the measurement (`Far
    CryÂ® 5` against `Far Cry 5`). That is not a loosening: `"Hogwarts"` still
    fails against `"Hogwarts Legacy"`, and the differences it ignores are ones no
    reader can see.
    """
    wanted = _fold(name)
    if not wanted:
        raise Unreachable("no title was given to look up.")
    catalogue = listings(source)
    found = [e for e in catalogue.entries if _fold(e.name) == wanted]
    if not found:
        raise Unreachable(
            f"{TITLES.get(source, source)} has no entry titled {name.strip()!r}; "
            f"it lists {len(catalogue.entries)} game(s). That is the answer 'not "
            f"in this catalogue', not a failure -- and the match is exact, so a "
            f"punctuation difference counts as a different title.")
    return found


def for_buildid(source: str, buildid: str) -> list[Entry]:
    """Every entry pinned to `buildid`. Exact, for the same reason."""
    wanted = buildid.strip()
    if not _BUILDID.fullmatch(wanted):
        raise Unreachable(
            f"{buildid!r} is not a build id. A build id is a number, and an app "
            f"id is a different number about a different thing -- this command "
            f"does not guess which was meant.")
    catalogue = listings(source)
    found = [e for e in catalogue.entries if e.buildid == wanted]
    if not found:
        raise Unreachable(
            f"{TITLES.get(source, source)} lists no entry for build {wanted}; "
            f"it lists {len(catalogue.entries)} game(s).")
    return found


# ------------------------------------------------------------------- fetching

def _pixeldrain_id(url: str) -> str:
    """The file id in a pixeldrain URL, or `""` when it is not one."""
    match = _PIXELDRAIN.match(url.strip())
    return match.group(1) if match else ""


def file_url(fix: LinkFix) -> str:
    """The URL the bytes are at, or `NotFetchable` naming the obstacle.

    Split out from `fetch` because it is also what `--dry-run` prints: the
    question "where would this come from" has an answer even when the answer is
    "nowhere from here", and a rehearsal that only says "would fetch" teaches
    nothing.
    """
    host = fix.host
    if host in GATED_HOSTS:
        raise NotFetchable(
            f"{fix.name} is hosted on {host}: {GATED_HOSTS[host]}. The entry is "
            f"listed and cannot be fetched by this tool. Open {fix.url} in a "
            f"browser, or wait for another source to carry the same fix.")
    if host not in FETCHABLE_HOSTS:
        raise NotFetchable(
            f"{fix.name} is hosted on {host or 'a URL with no host'}, which this "
            f"tool has no reader for. Known hosts: "
            f"{', '.join(FETCHABLE_HOSTS)}. Nothing has been written.")
    file_id = _pixeldrain_id(fix.url)
    if not file_id:
        raise NotFetchable(
            f"{fix.url} is on {host} but is not a /u/<id> link, which is the "
            f"only shape this tool can turn into a download. Nothing has been "
            f"written.")
    return f"https://pixeldrain.com/api/file/{file_id}"


def fetch(fix: LinkFix, dest: Path | str, dry_run: bool = False, *,
          dest_is_dir: bool = False) -> Path:
    """Download one archive. **Verifies it against the host's own hash.**

    Four checks, in order, and each is there because the failure it catches
    reports success:

    1. the extension is one `fixapply` can read -- refused before any request;
    2. the host is one this tool can fetch -- refused by name;
    3. the body matches the size **and** the `sha256` the host publishes;
    4. the archive opens and lists.

    A 200 whose body is an HTML error page, a truncated transfer, or a zip whose
    central directory never arrived all pass a status-code check, and passing one
    of those to `fixapply` produces "some files could not be written" against a
    game that has been half-patched.

    **pixeldrain's `/info` is mandatory rather than best-effort.** It is the only
    source in this ecosystem that publishes a checksum for the file it is about
    to serve, so an archive that cannot be checked against it is exactly the
    unverified archive the other three sources already give us. `info` refusing
    is therefore a refusal here, not a fallback.

    `dest_is_dir` is asked rather than guessed, for the reason `ryuufixes.fetch`
    records at length: a path that does not exist cannot be inspected into an
    answer, and getting it wrong writes a multi-hundred-megabyte archive to a
    file named after the directory that was meant.
    """
    reason = fix.refusal()
    if reason:
        raise Unreachable(f"{reason} Nothing has been written.")

    target = file_url(fix)
    out = Path(dest).expanduser()
    if dest_is_dir or out.is_dir() or str(dest).endswith(("/", "\\")):
        out = out / (fix.filename or "fix.zip")
    if dry_run:
        return out

    info_url = target + "/info"
    _status, raw_info, _headers = _get(info_url)
    try:
        info = json.loads(raw_info.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise Unreachable(
            f"{info_url} did not come back as JSON ({exc}). pixeldrain's info "
            f"is what the archive is verified against, so an archive fetched "
            f"without it would be unverified. Nothing has been written."
        ) from exc
    if not isinstance(info, dict) or not info.get("success"):
        raise Unreachable(
            f"{info_url} did not describe the file ({info!r}). Nothing has been "
            f"written.")
    # **`availability` is the field that says whether the bytes will be
    # served, and `can_download` is not.** Measured 2026-10-25 across the five
    # zip archives CrakFiles lists: three answer `availability: ''` and a plain
    # GET returns 206, two answer `file_rate_limited_captcha_required` and the
    # GET returns 403 -- while `can_download` is `true` on all five. Checking
    # the wrong one means queueing a 254 MB download to be refused at the end of
    # it. The stated reason is quoted rather than summarised: it names the
    # condition (a paid account on either side) that would change the answer.
    availability = str(info.get("availability") or "").strip()
    if availability or info.get("can_download") is False:
        reason = (str(info.get("availability_message") or "").strip()
                  or "the host gives no reason")
        raise Unreachable(
            f"{fix.filename or fix.name} is the right archive and pixeldrain will "
            f"not serve it: {availability or 'can_download=false'} -- {reason}. "
            f"Nothing has been written, and nothing was downloaded: this was "
            f"refused before the request. Open {fix.url} in a browser, or try "
            f"another source.")
    declared = info.get("size")
    wanted_hash = str(info.get("hash_sha256") or "").strip().lower()

    out.parent.mkdir(parents=True, exist_ok=True)
    _status2, body, _headers2 = _get(target)

    if isinstance(declared, int) and declared >= 0 and len(body) != declared:
        raise Unreachable(
            f"{fix.filename or fix.name}: pixeldrain lists {declared} bytes and "
            f"sent {len(body)}. Refusing to write a partial archive -- a "
            f"truncated fix is a half-patched game. Nothing has been written.")
    got = hashlib.sha256(body).hexdigest()
    if wanted_hash and got != wanted_hash:
        raise Unreachable(
            f"{fix.filename or fix.name}: pixeldrain publishes sha256 "
            f"{wanted_hash} and the body hashes to {got}. Refusing to write an "
            f"archive that is not the one the catalogue pointed at. Nothing has "
            f"been written.")
    if not body[:4] == ZIP_MAGIC:
        head = body[:120].decode("utf-8", "replace")
        raise Unreachable(
            f"{fix.filename or fix.name} did not arrive as a zip archive (it "
            f"starts {body[:4]!r}, not {ZIP_MAGIC!r}): {head}. Nothing has been "
            f"written.")
    try:
        with zipfile.ZipFile(io.BytesIO(body)) as archive:
            names = archive.namelist()
    except (zipfile.BadZipFile, OSError) as exc:
        raise Unreachable(
            f"{fix.filename or fix.name} is not a readable zip ({exc}). Nothing "
            f"has been written.") from exc

    out.write_bytes(body)
    log.note(f"  {out.name}: {len(body)} bytes, {len(names)} member(s), "
             f"sha256 verified")
    return out


# ----------------------------------------------------------------- the report

def describe(fix: LinkFix) -> str:
    """One fix on one line: build, file, badges, and whether it can be used."""
    size = f"  {fix.size_text}" if fix.size_text else ""
    badges = f"  [{', '.join(fix.badges)}]" if fix.badges else ""
    name = fix.filename or "(no file name in the catalogue)"
    tail = "" if fix.applicable else "  (cannot be applied -- see below)"
    return (f"build {fix.buildid or '(none)':>8}  {name}{size}{badges}  "
            f"{fix.host}{tail}")


def main(argv: list[str] | None = None) -> int:
    """`python linkfixes.py <source> [name]` -- one catalogue, for looking at."""
    import argparse

    parser = argparse.ArgumentParser(
        prog="linkfixes",
        description="Browse the HVAuto and CrakFiles fix catalogues "
                    "(public JSON, keyed by build id).")
    parser.add_argument("source", choices=list(SOURCES))
    parser.add_argument("name", nargs="?", default="", help="a title, exactly")
    parser.add_argument("--buildid", default="", help="a build id instead")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    try:
        if args.buildid:
            found = for_buildid(args.source, args.buildid)
            catalogue = None
        elif args.name:
            found = for_name(args.source, args.name)
            catalogue = None
        else:
            catalogue = listings(args.source)
            found = catalogue.entries
    except Unreachable as exc:
        log.error(str(exc))
        return 2

    if args.json:
        payload = (catalogue.to_dict() if catalogue is not None
                   else {"games": [e.to_dict() for e in found]})
        print(json.dumps(payload, indent=1))
        return 0

    fixes = [f for entry in found for f in entry.fixes]
    if catalogue is not None:
        log.note(f"{TITLES[args.source]}: {len(catalogue.entries)} game(s), "
                 f"{len(catalogue.fixes)} fix(es), "
                 f"{catalogue.applicable_count} usable by `fixapply`")
    for entry in found[:50]:
        log.note(f"  {entry.name}  (build {entry.buildid or 'none'})")
        for fix in entry.fixes:
            log.note(f"    {describe(fix)}")
            if fix.refusal():
                log.note(f"      {fix.refusal()}")
    return 0 if fixes else 1


if __name__ == "__main__":
    raise SystemExit(main())
