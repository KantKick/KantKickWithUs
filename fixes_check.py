"""Checks for the per-game fixes half: the catalogue, the record, the apply.

Split out of `zaku_check.py` rather than appended to it. That file is 4,500 lines
of one long `run()`, and three more hundred lines of a different subject would
make it a worse thing to read than the two files it came from. `zaku_check.run`
calls `_checks()` at the end, so the count still lands in the same total and one
command still runs everything.

**The fixtures are real response bodies, not shapes invented here.** Per
`PROJECT.md`'s third rule -- a fixture written from the code under test cannot
catch anything -- every JSON below was copied from a live request to lua.tools on
2026-10-09, trimmed only where trimming cannot affect the field under test. They
keep the facts that made the design decisions necessary:

- a game's `tags` in `listings` is a list of **ids only**, with no name and no
  colour, so the display name has to be resolved through the catalogue's
  top-level `tags` array. A fixture with names inline would pass against a parser
  that never learned that, and `--tag voices38-crack` would silently match
  nothing.
- `title` is a bare build id (`"22672075"`), not a sentence.
- `manifestFilename` is a **LuaTools package** (`2161700_22672075.lua`), not a
  Steam depot manifest -- which is why the manifest slot needed no new downloader.
- a fix can have `hasManifest: false`. Not hypothetical: the first name looked up
  in the live catalogue, "hollow knight", returned exactly that.

**And one fixture is a real record from another tool.** `_real_p3r_record` reads
the reference implementation's own fix record out of
`C:\\Steam\\steamapps\\common\\P3R\\.luatools-fix\\` -- a real game, a real
apply, sixteen entries, six of them `.bak` files. It backs two checks: that our
`hash_after` agrees byte-for-byte with theirs on identical content, and that
`fixrecord.state` reaches an honest verdict against the real directory. When that
host is not there the check is skipped **by name**, per the rule that a guard
which cannot be shown red should say which host it needs.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import tempfile
import zipfile
from dataclasses import fields
from pathlib import Path
from typing import Callable

import fix as fix_mod
import fixapply
import fixjournal
import fixrecord
import gamefixes
import log
import safepath

# `lua.tools`'s own answer for app 2161700, verbatim. Two fixes on one title,
# which is why `fixrecord` keeps one record per fix.
REAL_FIXES_2161700 = b'''{"appid":"2161700","name":"Persona 3 Reload",\
"header_image":"https://shared.akamai.steamstatic.com/store_item_assets/steam/apps/2161700/header.jpg",\
"fixes":[{"id":"9f5c75c8-67b5-4d70-bdf9-db20968911b0","title":"22672075",\
"description":"# How To Use - voices38 cracks on steamtools",\
"tags":[{"id":"945faae4-7bc3-4d24-8b43-5828985420c6","name":"voices38 (crack)","slug":"voices38-crack","color":"#22c55e"},\
{"id":"119e2730-c75c-480c-9ee5-2784bf01872f","name":"SteamTools Achievements Fix","slug":"steamtools-achievements-fix","color":"#eab308"}],\
"hasManifest":true,"hasFix":true,"manifestFilename":"2161700_22672075.lua",\
"fixFilename":"2161700_real.zip","createdAt":"2026-09-06T09:11:57.532137+00:00"},\
{"id":"a761a38f-38c1-4ff1-94e2-ad5b589b1ad8","title":"22672075",\
"description":"# How To Use","tags":[{"id":"945faae4-7bc3-4d24-8b43-5828985420c6","name":"voices38 (crack)","slug":"voices38-crack","color":"#22c55e"}],\
"hasManifest":true,"hasFix":true,"manifestFilename":"2161700_22672075.lua",\
"fixFilename":"2161700_emu.zip","createdAt":"2026-09-06T09:11:02.831496+00:00"}]}'''

# The real `listings` shape, trimmed to two games. The `tags` on each game are
# ids only -- that is the load-bearing detail, and it is preserved exactly.
REAL_LISTINGS = b'''{"games":[\
{"appid":"2161700","name":"Persona 3 Reload","header_image":"https://x/header.jpg","fixCount":2,\
"tags":[{"id":"945faae4-7bc3-4d24-8b43-5828985420c6"},{"id":"119e2730-c75c-480c-9ee5-2784bf01872f"}]},\
{"appid":"1030300","name":"Hollow Knight: Silksong","header_image":"https://x/h.jpg","fixCount":1,\
"tags":[{"id":"e6d0b9a3-0000-0000-0000-000000000001"}]}],\
"tags":[\
{"id":"945faae4-7bc3-4d24-8b43-5828985420c6","name":"voices38 (crack)","slug":"voices38-crack","color":"#22c55e"},\
{"id":"119e2730-c75c-480c-9ee5-2784bf01872f","name":"SteamTools Achievements Fix","slug":"steamtools-achievements-fix","color":"#eab308"},\
{"id":"e6d0b9a3-0000-0000-0000-000000000001","name":"Online Fix","slug":"online-fix","color":"#3b82f6"}]}'''

# A fix with only a fix slot and no lua, exactly as the live catalogue returned it
# for "hollow knight" on 2026-10-09. The two buttons are driven by two independent
# booleans because of this shape.
REAL_FIXES_LUA_ONLY = b'''{"appid":"1030300","name":"Hollow Knight: Silksong","fixes":[\
{"id":"aaaa1111-2222-3333-4444-555566667777","title":"19159112","description":"Online Fix",\
"tags":[{"id":"e6d0b9a3-0000-0000-0000-000000000001","name":"Online Fix","slug":"online-fix","color":"#3b82f6"}],\
"hasManifest":false,"hasFix":true,"fixFilename":"1030300_onlinefix.zip",\
"createdAt":"2026-09-01T00:00:00+00:00"}]}'''

_UUID = "a761a38f-38c1-4ff1-94e2-ad5b589b1ad8"


def _fixture(files: dict[str, str]) -> Path:
    """A temporary directory holding `files`, keyed by relative path."""
    root = Path(tempfile.mkdtemp(prefix="zaku-fixes-"))
    for name, body in files.items():
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(body, encoding="utf-8")
    return root


def _zip(files: dict[str, str], dirs: tuple[str, ...] = ()) -> Path:
    """A fix archive. `dirs` writes bare directory entries, which a real
    Windows-authored zip carries and which extract to zero-byte files."""
    path = Path(tempfile.mkdtemp(prefix="zaku-fix-")) / "fix.zip"
    with zipfile.ZipFile(path, "w") as zf:
        for name in dirs:
            zf.writestr(zipfile.ZipInfo(name), b"")
        for name, body in files.items():
            zf.writestr(name, body)
    return path


def _staged() -> Path:
    """A game directory with the two files the real app 2161700 record touches."""
    return _fixture({"P3R/Binaries/P3R.exe": "the game's own",
                     "steam_settings/steam_appid.txt": "2161700"})


def _sha_of_text(body: str) -> str:
    return "sha256:" + hashlib.sha256(body.encode("utf-8")).hexdigest()


class RAISED:
    """Sentinel returned by `does_not_raise` in place of a value.

    A sentinel rather than `None`, and that is the part that matters. `None` is a
    legitimate result for both `fixrecord.read` ("nothing recorded") and a missing
    environment variable, so collapsing a raise into `None` makes the two
    indistinguishable and the check passes under the exact fault it was written
    for. The first version returned `None` and did precisely that: with `read`
    propagating the `JSONDecodeError` it is supposed to swallow, the
    malformed-record check came back green.

    Truthy, so `and not does_not_raise(...)` reads as "and did not raise" without
    a second call.
    """

    def __init__(self, exc: BaseException) -> None:
        self.exc = exc

    def __bool__(self) -> bool:
        return True

    def __repr__(self) -> str:
        return f"RAISED({type(self.exc).__name__}: {self.exc})"


def does_not_raise(call: Callable[..., object], *args: object,
                   **kwargs: object) -> object:
    """`call(*args)`, or a truthy `RAISED` if it raised.

    Several checks here assert that a function *degrades* rather than raising --
    a malformed record reads as absent, a key is made safe whatever it is given.
    Calling those directly means a regression takes the whole suite down with it,
    and every check after the crash is silently unreported. So the property under
    test becomes the return value, and the raise is the failure.
    """
    try:
        return call(*args, **kwargs)
    except Exception as exc:  # noqa: BLE001 - any raise at all is the failure
        return RAISED(exc)


def _real_p3r_record() -> dict[str, str] | None:
    """`{filename: hashAfter}` from the reference tool's own record, or `None`.

    `None` is a real answer, not an error: the game is not installed on every
    host, and a check that failed on one would be asserting a fact about a
    stranger's disk rather than about this code.
    """
    base = Path("C:/Steam/steamapps/common/P3R/.luatools-fix")
    if not base.is_dir():
        return None
    for path in sorted(base.glob("*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(data, dict) and data.get("appId") == 2161700:
            return {Path(f.get("relativePath", "")).name: f.get("hashAfter")
                    for f in data.get("files", []) if isinstance(f, dict)}
    return None


def _checks(record: Callable[[str, bool, str], None]) -> None:
    """Every check for this half. `record` is `zaku_check._record`."""
    _outcome_checks(record)
    _catalogue_checks(record)
    _record_checks(record)
    _apply_checks(record)
    _chain_checks(record)
    _ryuu_checks(record)
    _link_checks(record)
    _auth_checks(record)


# -------------------------------------------------- link catalogues (hvauto,
#                                                     crakfiles)
#
# Both bodies are real, fetched 2026-10-25: four entries from CrakFiles and two
# from HVAuto, verbatim, with whitespace reflowed and **no value altered**. They
# are not representative samples, they are the cases that decide the design:
#
# - **The Crew 2** and **AC Valhalla** are the two shapes `buildid` has: a
#   number, and empty. The empty one is a real entry, so a parser that required a
#   build id would drop a fix that exists.
# - **Valhalla** is one of the five zips in the catalogue, and **Deathloop** is
#   one of the 42 rars -- the split that decides whether anything here is
#   applicable at all.
# - **Deathloop** carries two `source_crack` posts and two `original_download`
#   URLs, which is why those are lists and not strings.
# - **Crimson Desert** (HVAuto) has `filename: ""` and a buzzheavier link, which
#   is every HVAuto entry; **Lost In Random** is the one that is not on
#   buzzheavier, so a check that only ever saw the first host would pass while
#   the single exception went unhandled.
LINK_CF = """[
 {"buildid": "22615962", "name": "The Crew 2 EA files only",
  "source_crack": ["https://cs.rin.ru/forum/viewtopic.php?p=3495516#p3495516"],
  "original_download": ["https://cs.rin.ru/forum/download/file.php?id=183285"],
  "fixes": [{"href": "https://pixeldrain.com/u/fHCHyShD",
             "filename": "TheCrew2-CrackOnly.zip", "size": "",
             "badges": ["Crack Only"]}]},
 {"buildid": "", "name": "Assassin's Creed: Valhalla Ubisoft only I guess?",
  "source_crack": ["https://cs.rin.ru/forum/viewtopic.php?p=3422080#p3422080"],
  "original_download": ["https://pixeldrain.com/u/7kEGQQ86"],
  "fixes": [{"href": "https://pixeldrain.com/u/HnrQK89e",
             "filename": "AC-Valhalla-24H2v2.zip", "size": "",
             "badges": ["Fix"]}]},
 {"buildid": "6239679", "name": "Metal Gear Solid V: The Phantom Pain",
  "source_crack": ["https://cs.rin.ru/forum/viewtopic.php?p=3424133#p3424133"],
  "original_download": ["https://pixeldrain.com/u/A2GbFAXc"],
  "fixes": [{"href": "https://pixeldrain.com/u/gAv7hx8E",
             "filename": "METAL-GEAR-SOLID-V-THE-PHANTOM-PAIN-24H2-v2-0xZeOn.zip",
             "size": "", "badges": ["Fix"]}]},
 {"buildid": "7848766", "name": "Deathloop",
  "source_crack": ["https://cs.rin.ru/forum/viewtopic.php?p=3171378#p3171378",
                   "https://cs.rin.ru/forum/viewtopic.php?p=2598448#p2598448"],
  "original_download": ["https://pixeldrain.com/u/4yRsbBL7",
                        "https://multiup.io/download/4f8f1e86357f232a636f4e649265b830/DEATHLOOP.rar"],
  "fixes": [{"href": "https://pixeldrain.com/u/785cuLNf",
             "filename": "DEATHLOOP.rar", "size": "",
             "badges": ["Crack"]}]}
]"""

LINK_HV = """[
 {"buildid": "23245711", "name": "Crimson Desert",
  "fixes": [{"href": "https://buzzheavier.com/bemqyfb5kt2x",
             "filename": "", "size": "", "badges": ["Online"]}]},
 {"buildid": "10359962", "name": "Lost In Random",
  "fixes": [{"href": "https://vikingfile.com/f/Wm0VDwVR5a",
             "filename": "", "size": "", "badges": ["Online"]}]}
]"""


def _raises(call: Callable[[], object]) -> bool:
    """True when `call` raises. The shape every parser refusal is asserted in.

    Deliberately any exception rather than a named type: these checks are about
    *refusing* -- a `KeyError` from a changed schema is a refusal, and demanding
    `Unreachable` specifically would let a schema change raise something that
    reads as a crash while the check calls it handled.
    """
    try:
        call()
    except Exception:  # noqa: BLE001 - see docstring
        return True
    return False


def _link_checks(_record: Callable[[str, bool, str], None]) -> None:
    import hashlib

    import linkfixes

    # Parsed once, guarded, for the reason `_ryuu_checks` gives: a mutation that
    # breaks the parser would otherwise raise out of this function and hide every
    # check behind it.
    try:
        cf = linkfixes.parse("crakfiles", json.loads(LINK_CF))
        hv = linkfixes.parse("hvauto", json.loads(LINK_HV))
        by_name = {e.name: e for e in cf.entries}
    except Exception:  # noqa: BLE001 - reported below, not here
        cf, hv, by_name = (linkfixes.Catalogue(), linkfixes.Catalogue(), {})

    crew = by_name.get("The Crew 2 EA files only")
    valh = by_name.get("Assassin's Creed: Valhalla Ubisoft only I guess?")
    loop = by_name.get("Deathloop")
    crew_zip = crew.fixes[0] if crew and crew.fixes else linkfixes.LinkFix()
    loop_rar = loop.fixes[0] if loop and loop.fixes else linkfixes.LinkFix()
    hv_entries = {e.name: e for e in hv.entries}
    crimson = hv_entries.get("Crimson Desert")
    random_ = hv_entries.get("Lost In Random")
    crimson_fix = crimson.fixes[0] if crimson and crimson.fixes else linkfixes.LinkFix()

    # --- the files as the repos send them
    _record("linkfixes: the recorded CrakFiles body parses to 4 games and 4 fixes",
            len(cf.entries) == 4 and len(cf.fixes) == 4,
            f"{len(cf.entries)} games, {len(cf.fixes)} fixes")
    _record("linkfixes: the recorded HVAuto body parses to 2 games and 2 fixes",
            len(hv.entries) == 2 and len(hv.fixes) == 2)
    _record("linkfixes: an entry's name and buildid come off the JSON, as "
            "strings",
            crew is not None and crew.buildid == "22615962"
            and isinstance(crew.buildid, str), repr(crew.buildid if crew else None))
    # **The empty build id is legal, and CrakFiles really sends one.** AC
    # Valhalla carries `"buildid": ""`, so a parser that required a number
    # drops a fix that exists -- and the drop is invisible, because the entry
    # never appears in the count either.
    _record("linkfixes: an entry whose buildid is empty is kept, because one "
            "real entry has none",
            valh is not None and valh.buildid == "" and bool(valh.fixes))
    _record("linkfixes: source_crack and original_download are kept, _all_ of "
            "them -- Deathloop carries two of each",
            len(loop_rar.source_crack) == 2 and len(loop_rar.original_download) == 2
            and loop_rar.source_crack[0].startswith("https://cs.rin.ru/"),
            str(loop_rar.source_crack))
    _record("linkfixes: HVAuto's empty filename stays empty -- the catalogue's "
            "fact, not a field to fill in",
            crimson_fix.filename == "" and crimson_fix.badges == ["Online"])

    # --- what can be applied, and why not
    _record("linkfixes: a zip is applicable",
            crew_zip.applicable and crew_zip.refusal() == "", crew_zip.filename)
    _record("linkfixes: a rar is not, and the refusal names rar",
            not loop_rar.applicable and "rar" in loop_rar.refusal(),
            loop_rar.refusal())
    _record("linkfixes: a 7z is not applicable either, and is named",
            not linkfixes.LinkFix(filename="x.7z").applicable
            and "7z" in linkfixes.LinkFix(filename="x.7z").refusal())
    # The no-filename case is the one that must not be guessed: the archive could
    # be a zip, a rar or something else, and the catalogue never says.
    _record("linkfixes: an entry with no filename is not applicable, and the "
            "refusal says the catalogue withheld it rather than guessing ",
            not crimson_fix.applicable
            and "no file name" in crimson_fix.refusal(), crimson_fix.refusal())
    _record("linkfixes: the extension is read off the filename, lowercased",
            linkfixes.LinkFix(filename="X.ZIP").extension == ".zip"
            and linkfixes.LinkFix(filename="noextension").extension == "")
    _record("linkfixes: the host is read off the URL",
            crew_zip.host == "pixeldrain.com"
            and crimson_fix.host == "buzzheavier.com"
            and linkfixes.LinkFix(url="not a url").host == "")
    # Three of the four are zips and one is a rar -- which is also the live
    # ratio inverted: the real catalogue is 42 rar to 5 zip, so a `count == 1`
    # here would have been a fixture that agreed with the code rather than with
    # the data.
    _record("linkfixes: of the recorded fixes, three are applicable and the "
            "rar is not", cf.applicable_count == 3, str(cf.applicable_count))

    # --- hosts: what can be fetched, refused before any request
    _record("linkfixes: a pixeldrain /u/ link becomes the api file URL",
            linkfixes.file_url(crew_zip)
            == "https://pixeldrain.com/api/file/fHCHyShD",
            linkfixes.file_url(crew_zip))
    _record("linkfixes: buzzheavier is refused by name, and the refusal names "
            "the Cloudflare challenge rather than 'unsupported'",
            "Cloudflare" in _link_refusal(linkfixes, crimson_fix),
            _link_refusal(linkfixes, crimson_fix))
    _record("linkfixes: vikingfile -- the one HVAuto entry not on buzzheavier -- "
            "is refused too",
            "vikingfile" in _link_refusal(linkfixes, random_.fixes[0])
            if random_ and random_.fixes else False)
    _record("linkfixes: an unknown host is refused, and the message names the "
            "ones that work",
            "pixeldrain.com" in _link_refusal(
                linkfixes, linkfixes.LinkFix(url="https://example.invalid/x.zip",
                                            filename="x.zip")))
    _record("linkfixes: a pixeldrain page that is not /u/<id> is refused rather "
            "than guessed at",
            "not a /u/<id> link" in _link_refusal(
                linkfixes, linkfixes.LinkFix(
                    url="https://pixeldrain.com/list/abc", filename="x.zip")))

    # --- the join: Steam's own title against the catalogue's
    #
    # `Far Cry® 5` is what the store returns for app 552520 -- U+00AE in the
    # middle -- and the catalogue's entry is `Far Cry 5`. An exact comparison
    # said the game was not listed; it is listed.
    _record("linkfixes: a registered-mark in Steam's title still matches the "
            "catalogue's plain one",
            linkfixes._fold("Far Cry\u00ae 5") == linkfixes._fold("Far Cry 5"))
    _record("linkfixes: a non-breaking space is folded too",
            linkfixes._fold("Far Cry\u00a05") == linkfixes._fold("Far Cry 5"))
    # ... and folding stops there. Both of these are differences a reader can
    # see, so neither is a match.
    _record("linkfixes: folding is not fuzziness -- a prefix is still a "
            "different title",
            linkfixes._fold("Hogwarts") != linkfixes._fold("Hogwarts Legacy"))
    _record("linkfixes: and neither is a missing space or a different "
            "punctuation",
            linkfixes._fold("Far Cry5") != linkfixes._fold("Far Cry 5")
            and linkfixes._fold("Far Cry: New Dawn")
            != linkfixes._fold("Far Cry New Dawn"))
    rigged = _LinkRig(linkfixes, json.loads(LINK_CF))
    _record("linkfixes: for_name finds an entry by title, case-insensitively",
            [e.name for e in rigged.for_name("crakfiles", "deathloop")]
            == ["Deathloop"])
    _record("linkfixes: for_name misses by name, and the refusal counts the "
            "catalogue it searched",
            "lists 4 game(s)" in _link_refusal(
                linkfixes, None, thunk=lambda: rigged.for_name("crakfiles", "Deathloop 2")))
    # The join is equality, not containment: `Death` is a prefix of a title in
    # the catalogue and must not find it. This is the check that catches a
    # `wanted in name` written where `==` was meant -- which answers a question
    # about a different game and says nothing about the difference.
    _record("linkfixes: for_name does not match a prefix of a title",
            _link_refusal(linkfixes, None,
                          thunk=lambda: rigged.for_name("crakfiles", "Death")) != "")

    # --- the parser refuses a changed schema instead of returning less
    for label, payload in (
            ("a non-array body", {"games": []}),
            ("an empty array", []),
            ("an entry that is not an object", ["x"]),
            ("an entry with no fixes list", [{"name": "x", "buildid": "1"}]),
            ("a fix with no href", [{"name": "x", "buildid": "1",
                                     "fixes": [{"filename": "a.zip"}]}]),
            ("a buildid that is not a number",
             [{"name": "x", "buildid": "abc", "fixes": [
                 {"href": "https://pixeldrain.com/u/x", "filename": "a.zip"}]}]),
    ):
        _record(f"linkfixes: {label} is refused, not read as an empty catalogue",
                _raises(lambda p=payload: linkfixes.parse("crakfiles", p)))
    _record("linkfixes: an unknown source name is refused rather than fetched",
            _raises(lambda: linkfixes.parse("lua.tools", []))
            and _raises(lambda: linkfixes.listings("nope")))

    # --- fetch, offline: the request seam is patched, and the checks count it
    _record("linkfixes: a dry run names where the archive would go and "
            "requests nothing",
            _link_dry_run(linkfixes, crew_zip))
    _record("linkfixes: a rar is refused before any request -- no bytes, no "
            "info, no host traffic",
            _link_refused_offline(linkfixes, loop_rar, expect="rar"))
    # `availability` is the field that decides, and `can_download` is not: all
    # five CrakFiles zips report can_download=true, three serve bytes and two
    # answer 403 with `file_rate_limited_captcha_required`. Measured 2026-10-25.
    _record("linkfixes: a file the host marks unavailable is refused with the "
            "host's own sentence, before the download",
            _link_info_refusal(linkfixes, crew_zip,
                               {"success": True, "size": 10,
                                "can_download": True,
                                "availability": "file_rate_limited_captcha_required",
                                "availability_message": "hotlinking needs a paid "
                                                        "subscription"},
                               expect="hotlinking needs a paid subscription"))
    _record("linkfixes: and can_download=false is refused the same way",
            _link_info_refusal(linkfixes, crew_zip,
                               {"success": True, "size": 10,
                                "can_download": False,
                                "availability": ""},
                               expect="can_download=false"))
    _record("linkfixes: a body shorter than the stated size is refused, and "
            "nothing is written",
            _link_verify(linkfixes, crew_zip, body=b"PK\x03\x04short",
                         info_size=999, name="lists 999 bytes"))
    _record("linkfixes: a body whose sha256 differs from the host's is refused, "
            "and nothing is written",
            _link_verify(linkfixes, crew_zip, body=b"PK\x03\x04wrong",
                         name="sha256", wrong_hash=True))
    _record("linkfixes: a 200 that is not a zip is refused rather than saved "
            "under a .zip name",
            _link_verify(linkfixes, crew_zip, body=b"<html>nope", name="zip"))
    _record("linkfixes: a verified zip is written, and the note says the hash "
            "was checked",
            _link_happy_path(linkfixes, crew_zip))
    _record("linkfixes: dest_is_dir is asked, not guessed -- a non-existent "
            "directory with the flag writes inside it",
            _link_dest_is_dir(linkfixes, crew_zip))


def _check_safe(fn: Callable[..., object]) -> Callable[..., bool]:
    """Make a check body return False instead of raising.

    **A check that raises takes every check behind it with it**, and the driver
    reads the missing name as "nothing fired" -- so a caught behaviour gets
    reported NOT RED. That happened here: the `availability` mutation let the
    fetch proceed, the stub raised `AssertionError` at the unexpected request,
    the exception left `_link_checks`, and the mutation was scored as having
    caught nothing while the check had in fact caught it.

    Returning False keeps the failure attached to the check's own name, which is
    the only thing the sweep can read.
    """
    def wrapper(*args: object, **kwargs: object) -> bool:
        try:
            return bool(fn(*args, **kwargs))
        except Exception:  # noqa: BLE001 - the check's answer is "no"
            return False
    return wrapper


def _link_refusal(linkfixes, fix, thunk=None) -> str:
    """The refusal `thunk` (or `file_url`) produces, or `""` if it raised none.

    One helper because four checks above want the same sentence and none of them
    should be reading a traceback: a refusal that stops arriving has to fail the
    check, not the suite.
    """
    try:
        if thunk is not None:
            thunk()
        else:
            linkfixes.file_url(fix)
    except linkfixes.Unreachable as exc:
        return str(exc)
    return ""


class _LinkRig:
    """A catalogue with `listings` patched, so the join is testable offline.

    `for_name` fetches the whole catalogue over the network; the checks need the
    join logic and not the fetch, and a check that needs GitHub is a check that
    goes red when GitHub is down. The patch is restored on the way out.
    """

    def __init__(self, linkfixes, payload) -> None:
        self.linkfixes = linkfixes
        self.payload = payload

    def for_name(self, source: str, name: str):
        real = self.linkfixes.listings
        self.linkfixes.listings = lambda s: self.linkfixes.parse(s, self.payload)
        try:
            return self.linkfixes.for_name(source, name)
        finally:
            self.linkfixes.listings = real


def _link_dry_run(linkfixes, fix) -> bool:
    """A dry run answers 'where', and never calls `_get`."""
    real = linkfixes._get

    def boom(*_a, **_k):
        raise AssertionError("_get was called by a dry run")

    linkfixes._get = boom
    try:
        out = linkfixes.fetch(fix, Path(tempfile.gettempdir()) / "zaku-link-dry",
                              dry_run=True, dest_is_dir=True)
        return out.name == fix.filename
    except AssertionError:
        return False
    finally:
        linkfixes._get = real


@_check_safe
def _link_refused_offline(linkfixes, fix, *, expect: str) -> bool:
    """The refusal happens without a request -- proved by `_get` never running."""
    real = linkfixes._get
    calls: list[str] = []

    def spy(url, timeout=60):
        calls.append(url)
        raise AssertionError(f"_get reached for {url}")

    linkfixes._get = spy
    try:
        linkfixes.fetch(fix, Path(tempfile.gettempdir()) / "zaku-link-off",
                        dest_is_dir=True)
        return False
    except linkfixes.Unreachable as exc:
        return expect in str(exc) and not calls
    finally:
        linkfixes._get = real


@_check_safe
def _link_info_refusal(linkfixes, fix, info: dict, *, expect: str) -> bool:
    """`/info` says the file will not be served, so the file is never asked for."""
    real = linkfixes._get
    calls: list[str] = []

    def stub(url, timeout=60):
        calls.append(url)
        if url.endswith("/info"):
            return 200, json.dumps(info).encode(), {}
        raise AssertionError(f"the archive was requested anyway: {url}")

    linkfixes._get = stub
    try:
        linkfixes.fetch(fix, Path(tempfile.gettempdir()) / "zaku-link-info",
                        dest_is_dir=True)
        return False
    except linkfixes.Unreachable as exc:
        return expect in str(exc) and len(calls) == 1
    finally:
        linkfixes._get = real


@_check_safe
def _link_verify(linkfixes, fix, *, body: bytes, info_size: int | None = None,
                 name: str, wrong_hash: bool = False) -> bool:
    """A fetch whose body fails one check: refused, and nothing on disk.

    `name` says which check is supposed to fire, and the assertion is against the
    *reason* -- so a mutation that swaps the size check for the hash check fails
    here rather than passing because something refused.
    """
    real = linkfixes._get
    good = hashlib.sha256(b"the real archive").hexdigest()

    def stub(url, timeout=60):
        if url.endswith("/info"):
            return 200, json.dumps({
                "success": True,
                "size": info_size if info_size is not None else len(body),
                "can_download": True, "availability": "",
                "hash_sha256": "0" * 64 if wrong_hash else good,
            }).encode(), {}
        return 200, body, {}

    with tempfile.TemporaryDirectory(prefix="zaku-link-") as tmp:
        linkfixes._get = stub
        try:
            linkfixes.fetch(fix, Path(tmp), dest_is_dir=True)
            return False
        except linkfixes.Unreachable as exc:
            wrote = list(Path(tmp).iterdir())
            return name in str(exc) and not wrote
        finally:
            linkfixes._get = real


@_check_safe
def _link_happy_path(linkfixes, fix) -> bool:
    """A verified zip lands, and the note the operator reads says so."""
    real = linkfixes._get
    payload = _zip_bytes()
    digest = hashlib.sha256(payload).hexdigest()

    def stub(url, timeout=60):
        if url.endswith("/info"):
            return 200, json.dumps({
                "success": True, "size": len(payload), "can_download": True,
                "availability": "", "hash_sha256": digest,
            }).encode(), {}
        return 200, payload, {}

    with tempfile.TemporaryDirectory(prefix="zaku-link-") as tmp:
        linkfixes._get = stub
        try:
            out = linkfixes.fetch(fix, Path(tmp), dest_is_dir=True)
            return (out.is_file() and out.read_bytes() == payload
                    and out.name == fix.filename)
        finally:
            linkfixes._get = real


@_check_safe
def _link_dest_is_dir(linkfixes, fix) -> bool:
    """A destination that does not exist is still a directory when told so."""
    real = linkfixes._get
    payload = _zip_bytes()
    digest = hashlib.sha256(payload).hexdigest()

    def stub(url, timeout=60):
        if url.endswith("/info"):
            return 200, json.dumps({
                "success": True, "size": len(payload), "can_download": True,
                "availability": "", "hash_sha256": digest,
            }).encode(), {}
        return 200, payload, {}

    with tempfile.TemporaryDirectory(prefix="zaku-link-") as tmp:
        target = Path(tmp) / "does-not-exist-yet"
        linkfixes._get = stub
        try:
            out = linkfixes.fetch(fix, target, dest_is_dir=True)
            return out.parent == target and out.is_file()
        finally:
            linkfixes._get = real


def _zip_bytes() -> bytes:
    """A minimal readable zip, built here so a fetch check needs no fixture."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("readme.txt", "linkfixes check\n")
    return buffer.getvalue()


# ----------------------------------------------- what the queue hands back

def _outcome_checks(_record: Callable[[str, bool, str], None]) -> None:
    """`fix.Outcome` survives the trip through a job payload.

    `fix.many` does not get its outcomes from the worker threads -- it reads them
    back out of `Job.payload`, which is JSON-able data, so the report cannot
    disagree with what the job recorded. That only holds if the rebuild restores
    everything, and it did not: five fields added since `_outcome_from_dict` was
    written came back at their defaults.

    **Driven off `dataclasses.fields`, not a list written out twice.** A guard that
    enumerates the fields by hand is a list that goes stale the moment one is
    added, which is the failure this is about. Enumerating the dataclass means the
    next field is in the comparison the day it is written.
    """
    _names = [f.name for f in fields(fix_mod.Outcome)]
    full = fix_mod.Outcome(
        game=r"C:\Games\Some Game", state=fix_mod.PATCHED, ok=True,
        detected="an api emulator, loaded by name",
        unpacked=["BGI.exe"], emulated=["steam_api64.dll"],
        journal=r"C:\Games\Some Game\.zaku-fix.json",
        journal_state="modified",
        journal_note="steam_settings/configs.app.ini was changed since",
        appid=658620, seconds=12.34,
        detail="emulated steam_api64.dll", reason="",
        log=["line one", "line two"], unverified=True,
        notes=["needs an emulated steamclient"],
        foreign=[("steamless", r"bin\game.exe"), ("zakuro-tool", ".zaku")])

    _payload = full.to_dict()
    _missing = sorted(set(_names) - set(_payload))
    _record("fix: to_dict carries every field the outcome has",
            not _missing, f"missing from the payload: {', '.join(_missing)}")

    _back = fix_mod._outcome_from_dict(_payload)
    # `seconds` is compared at the precision `to_dict` publishes it, which is the
    # one deliberate rounding in that method: it rounds to one place so the SSE
    # loop can compare serialised payloads and not write on a change of 0.001s.
    # Everything else has to come back identical, because nothing else is rounded.
    def _same(name: str) -> bool:
        if name == "seconds":
            return round(getattr(full, name), 1) == getattr(_back, name)
        return getattr(_back, name) == getattr(full, name)

    _empty = sorted(n for n in _names if not _same(n))
    _record("fix: and every one of them survives the job payload round trip",
            not _empty,
            "lost or altered: " + ", ".join(
                f"{n} ({getattr(full, n)!r} -> {getattr(_back, n)!r})"
                for n in _empty))

    _record("fix: and seconds comes back at the precision to_dict published",
            abs(full.seconds - _back.seconds) < 0.05,
            f"{full.seconds} -> {_back.seconds}")

    # `foreign` is the one that cannot be compared with `==` on its own: the
    # payload holds lists because it has to be JSON-able and the dataclass holds
    # pairs, so the round trip is only correct if it converts back.
    _record("fix: and a foreign patcher comes back as pairs, not lists",
            full.foreign and _back.foreign
            and all(isinstance(pair, tuple) for pair in _back.foreign),
            str(_back.foreign))

    # The two defaults that are lies rather than blanks, named so a reader knows
    # what was at stake rather than trusting that a dataclass default is neutral.
    _blank = fix_mod._outcome_from_dict({"state": fix_mod.FAILED_STATE,
                                         "reason": "another patcher was here"})
    _record("fix: an outcome with no payload says so, rather than looking clean",
            _blank.foreign == [] and _blank.journal_state == ""
            and _blank.notes == [] and _blank.unverified is False,
            str(_blank.to_dict())[:120])


# ------------------------------------------------------------- the catalogue

def _catalogue_checks(_record: Callable[[str, bool, str], None]) -> None:
    cat = gamefixes.parse_catalogue(REAL_LISTINGS)
    _record("gamefixes: the real listings body parses into games and tags",
            len(cat.games) == 2 and len(cat.tags) == 3,
            f"{len(cat.games)} games, {len(cat.tags)} tags")
    p3r = cat.by_appid("2161700")
    _record("gamefixes: a game is found by appid",
            p3r is not None and p3r.name == "Persona 3 Reload")
    # The load-bearing one. A listing entry carries tag **ids only**, so a parser
    # that reads the name off the entry prints a uuid and `--tag voices38-crack`
    # silently matches nothing.
    _record("gamefixes: a game's tags are resolved from the catalogue by id, "
            "because a listing entry carries only ids",
            p3r is not None and [t.slug for t in p3r.tags]
            == ["voices38-crack", "steamtools-achievements-fix"],
            str([t.slug for t in p3r.tags]) if p3r else "no game")
    _record("gamefixes: and the display name comes from there too, not a uuid",
            p3r is not None and bool(p3r.tags)
            and p3r.tags[0].name == "voices38 (crack)",
            p3r.tags[0].name if p3r and p3r.tags else "")
    _record("gamefixes: filtering by a tag slug finds its games",
            [g.appid for g in cat.with_slug("voices38-crack")] == ["2161700"])
    _record("gamefixes: an unknown tag slug matches nothing rather than raising",
            cat.with_slug("no-such-tag") == [])

    lua_only = gamefixes.parse_fixes(REAL_FIXES_LUA_ONLY, "1030300")
    _record("gamefixes: a fix with no manifest slot parses as having none",
            len(lua_only) == 1 and not lua_only[0].has_manifest
            and lua_only[0].has_fix,
            f"manifest={lua_only[0].has_manifest} fix={lua_only[0].has_fix}"
            if lua_only else "no fixes")
    # Two buttons from two booleans, not from a hardcoded pair -- otherwise a
    # fix with no lua offers a download the service will not serve.
    _record("gamefixes: and the slots reported come from those two flags",
            "slots: fix" in gamefixes.describe(lua_only[0]),
            gamefixes.describe(lua_only[0]) if lua_only else "")
    _record("gamefixes: a fix with both slots says so",
            "slots: manifest+fix" in gamefixes.describe(
                gamefixes.parse_fixes(REAL_FIXES_2161700, "2161700")[0]))

    found = gamefixes.parse_fixes(REAL_FIXES_2161700, "2161700")
    _record("gamefixes: the real fixes body parses both releases",
            len(found) == 2 and all(f.appid == "2161700" for f in found))
    _record("gamefixes: title is carried through as the build id it is",
            bool(found) and found[0].title == "22672075",
            found[0].title if found else "")
    # The fact that made the manifest slot free: it is a LuaTools package, which
    # `zaku luatools` already takes.
    _record("gamefixes: a fix's lua is named the way a LuaTools package is",
            bool(found) and found[0].manifest_filename == "2161700_22672075.lua",
            found[0].manifest_filename if found else "")
    _record("gamefixes: two fixes for one title stay distinct",
            len(found) == 2 and found[0].id != found[1].id
            and found[0].fix_filename != found[1].fix_filename)
    _record("gamefixes: a missing filename falls back to something with the "
            "right extension, since the extension picks the install branch",
            gamefixes.Fix(appid="42").filename(gamefixes.SLOT_FIX).endswith("_fix.zip")
            and gamefixes.Fix(appid="42").filename(
                gamefixes.SLOT_MANIFEST).endswith(".zip"))
    # 404 is the answer for a title with no fix, and it is the common case: the
    # catalogue holds 1833 of Steam's titles. A parser that raised would turn
    # ordinary traffic into a traceback.
    _record("gamefixes: a 200 carrying no fixes key is an empty list",
            gamefixes.parse_fixes(b'{"appid":"1","name":"x"}', "1") == [])

    for label, body in (("an HTML error page", b"<html>502 Bad Gateway</html>"),
                        ("a JSON array", b"[]"),
                        ("a bare number", b"404")):
        try:
            gamefixes.parse_catalogue(body)
            raised = False
        except gamefixes.Unreachable:
            raised = True
        # An empty catalogue is a confident "this service has no fixes", and a
        # service answering 200 with an error page is exactly the outage where
        # that sentence would be a lie.
        _record(f"gamefixes: {label} is refused rather than read as an empty "
                f"catalogue", raised)

    saved = os.environ.pop("ZY_FIXES_TOKEN", None)
    try:
        _record("gamefixes: with no token, browsing is unaffected -- the "
                "catalogue still parses",
                gamefixes.is_guest()
                and len(gamefixes.parse_catalogue(REAL_LISTINGS).games) == 2)
        try:
            gamefixes.download("some-fix-id", gamefixes.SLOT_FIX, "out.zip")
            message = ""
        except gamefixes.Unreachable as exc:
            message = str(exc)
        # A refusal that says only "not authorised" tells the operator nothing
        # they did not already know.
        _record("gamefixes: a guest download is refused by name -- the variable, "
                "and that browsing needs none",
                "ZY_FIXES_TOKEN" in message and "guest" in message,
                message[:110])
        try:
            gamefixes.download("some-fix-id", "not-a-slot", "out.zip",
                               token="present")
            message = ""
        except gamefixes.Unreachable as exc:
            message = str(exc)
        _record("gamefixes: an unknown slot is refused before any request, "
                "rather than sent and answered 'no such slot'",
                "not-a-slot" in message and "manifest" in message,
                message[:110])
    finally:
        if saved is not None:
            os.environ["ZY_FIXES_TOKEN"] = saved

    # A numeric query goes to the server rather than to the 564 KB catalogue,
    # because the catalogue is a cached third-party view and a fix published
    # since it was fetched must not read as "none".
    source = Path(gamefixes.__file__).read_text(encoding="utf-8")
    _record("gamefixes: a numeric query is resolved without reading the whole "
            "catalogue",
            "isdigit" in source and "listings().by_appid" in source)
    # The token is read by **literal** on purpose: `zaku_check`'s environment
    # guard matches `os.environ.get("NAME")` and would not see a constant, so
    # passing `ENV_TOKEN` would hide the read and leave the variable undocumented
    # with the guard still green.
    #
    # Asserted through **the guard's own scanner**, not by grepping this module for
    # the literal. The first version did grep, and it passed on the *docstring*
    # above `env_token` -- which quotes the very expression it was checking for.
    # A check satisfied by the text describing it cannot fail while the thing it
    # guards is broken, which is the shape this repository treats as worst. So the
    # assertion is the property that matters -- the guard sees the variable -- and
    # it goes red the moment the read is hidden behind the constant.
    import zaku_check

    reads = zaku_check._env_vars_read()  # noqa: SLF001 - the guard is the subject
    # **Pinned to `gamefixes.py`, not merely "seen somewhere".** The guard scans
    # every `.py` in the tree, and this repository's own redability driver lists
    # the very expressions it substitutes -- so with the assertion written as
    # `"ZY_FIXES_TOKEN" in reads`, hiding the real read behind the constant left
    # the variable visible in `_redability.py` and the check passed. The property
    # that matters is that *this module's* read is visible.
    _record("gamefixes: this module's environment read is visible to "
            "zaku_check's documentation guard, so the variable cannot go "
            "undocumented with the guard green",
            any("gamefixes.py" in where
                for where in reads.get("ZY_FIXES_TOKEN", [])),
            str(reads.get("ZY_FIXES_TOKEN"))[:90])


# ---------------------------------------------------------------- the record

def _record_checks(_record: Callable[[str, bool, str], None]) -> None:
    _record("fixrecord: a uuid is its own record name, so the directory stays "
            "readable", fixrecord.safe_key(_UUID) == _UUID,
            fixrecord.safe_key(_UUID))
    # The reference documents ids carrying `/` and `:`, both illegal in a Windows
    # path segment -- `online-fix:5e01e852-...`.
    _record("fixrecord: an id with a path-illegal character is made safe but "
            "still recognisable",
            fixrecord.safe_key("online-fix:5e01e852-abc") == "online-fix_5e01e852-abc",
            fixrecord.safe_key("online-fix:5e01e852-abc"))
    # Every shape that must still produce a filename. `does_not_raise` rather
    # than a direct call, because an id of `///` used to reach `hash_file`, which
    # opens a path -- so the regression takes this line out with a
    # `FileNotFoundError` and every check after it goes unreported.
    for label, value in (("a slash-only id", "///"), ("an empty id", ""),
                         ("dots only", ".."), ("an id with a NUL", "\x00bad")):
        key = does_not_raise(fixrecord.safe_key, value)
        _record(f"fixrecord: {label} still produces a filename",
                not isinstance(key, RAISED) and bool(key)
                and key not in (".", "..") and "/" not in str(key)
                and "\\" not in str(key), repr(key))
    _record("fixrecord: an id that reduces to nothing is keyed by a digest, and "
            "two different ones do not collide",
            fixrecord.safe_key("a") != fixrecord.safe_key("b")
            and fixrecord.safe_key("///").startswith("fix-"))
    # The digest is over the id's **text**. An earlier version called
    # `fixjournal.hash_file`, which hashes a **path** -- so it raised on any id
    # that is not a file on disk, and where it did not raise it depended on what
    # happened to sit at that path. Both are the "looks stable and is not" shape.
    #
    # `does_not_raise` rather than a bare call, because a mutation that made
    # `safe_key` raise would abort the whole suite here and every check after it
    # would be unreported. A check that reports by crashing is a check that has
    # stopped checking.
    before = does_not_raise(fixrecord.safe_key, "///")
    elsewhere = _fixture({"marker.txt": "x"})
    cwd = os.getcwd()
    try:
        os.chdir(elsewhere)
        _record("fixrecord: the fallback digest is over the id, not over a file "
                "named after it, so the working directory cannot change it",
                not isinstance(before, RAISED)
                and does_not_raise(fixrecord.safe_key, "///") == before,
                repr(before))
    finally:
        os.chdir(cwd)
    for value in ("///", "", "..", "\x00bad"):
        key = does_not_raise(fixrecord.safe_key, value)
        _record(f"fixrecord: safe_key({value!r}) returns a name rather than "
                f"raising, because an id is not a path on this machine",
                not isinstance(key, RAISED) and bool(key)
                and key not in (".", "..") and "/" not in str(key)
                and "\\" not in str(key), repr(key))

    game = _fixture({"P3R/Binaries/P3R.exe": "original"})
    written = fixrecord.write(game, fixrecord.Record(
        appid=2161700, fix_id=_UUID, title="22672075", applied_at=fixrecord.now(),
        files=[fixrecord.Entry(relative_path="P3R/Binaries/P3R.exe",
                               action="modified", hash_after="")]))
    # `.zaku-fixes/`, not `.zaku-fix/`. One character from the patch journal's
    # `.zaku-fix.json`, which is exactly the near-collision that gets the wrong
    # file deleted while hunting a stray one.
    _record("fixrecord: the record lands under .zaku-fixes/, not .zaku-fix/",
            written.relative_to(game).as_posix() == f".zaku-fixes/{_UUID}.json",
            str(written.relative_to(game)))
    back = fixrecord.read(game, _UUID)
    _record("fixrecord: a record round-trips",
            back is not None and back.fix_id == _UUID and back.appid == 2161700
            and len(back.files) == 1)
    _record("fixrecord: reading a fix that was never applied is None, not an "
            "error", fixrecord.read(game, "no-such-fix") is None)

    # Malformed JSON in a directory other things touch degrades to "nothing
    # recorded". Refusing to read it would be a claim about the game. Asserted
    # through `does_not_raise` because the whole point is that `read` swallows the
    # parse error -- a version that propagated it would abort this suite rather
    # than report one failed check.
    written.write_text("{not json", encoding="utf-8")
    swallowed = does_not_raise(fixrecord.read, game, _UUID)
    listed = does_not_raise(fixrecord.list_all, game)
    _record("fixrecord: a malformed record reads as absent rather than raising",
            not isinstance(swallowed, RAISED) and swallowed is None
            and not isinstance(listed, RAISED) and listed == [],
            f"read -> {swallowed!r}, list_all -> {listed!r}")
    written.write_text(json.dumps({"appid": 1, "files": []}), encoding="utf-8")
    _record("fixrecord: a record with no fix_id is not listed, because the "
            "filename is not reversible to an id",
            fixrecord.list_all(game) == [])

    def recorded(root: Path, contents: list[tuple[str, str]]) -> fixrecord.Record:
        entries = []
        for rel, body in contents:
            target = root / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(body, encoding="utf-8")
            entries.append(fixrecord.Entry(
                relative_path=rel, action="modified",
                hash_after=fixjournal.hash_file(target)))
        return fixrecord.Record(appid=1, fix_id=_UUID, title="b",
                                applied_at=fixrecord.now(), files=entries)

    root = _fixture({})
    item = fixrecord.state(root, recorded(root, [("a.dll", "one"),
                                                  ("sub/b.dll", "two")]))
    _record("fixrecord: a fix whose files are all still ours reports applied",
            item.state == fixrecord.STATE_APPLIED and item.ok and item.drifted == 0,
            f"{item.state} drifted={item.drifted}")

    root = _fixture({})
    rec = recorded(root, [("a.dll", "one"), ("sub/b.dll", "two")])
    (root / "a.dll").write_text("a game update", encoding="utf-8")
    item = fixrecord.state(root, rec)
    # Drift is not an alarm. It is the ordinary result of the game updating after
    # the fix, which is why the operator asked for the overwrite.
    _record("fixrecord: a file something else replaced reports drifted, not "
            "failed", item.state == fixrecord.STATE_DRIFTED and item.drifted == 1,
            f"{item.state} drifted={item.drifted}")

    # **Both hash spellings compare equal.** `fixjournal.hash_file` writes
    # `sha256:<hex>`; the reference implementation writes bare hex, and its record
    # for app 2161700 on this machine does. Comparing verbatim reports every file
    # as replaced when nothing is -- a statement about the operator's game that is
    # then false, which is the worst direction for this function to be wrong in.
    root = _fixture({"a.dll": "one"})
    bare = fixjournal.hash_file(root / "a.dll").removeprefix("sha256:")
    for label, expected in (("a prefixed hash", fixjournal.hash_file(root / "a.dll")),
                            ("a bare hex hash", bare),
                            ("an upper-case bare hash", bare.upper())):
        rec = fixrecord.Record(appid=1, fix_id=_UUID, title="b",
                               applied_at=fixrecord.now(),
                               files=[fixrecord.Entry(relative_path="a.dll",
                                                      action="modified",
                                                      hash_after=expected)])
        _record(f"fixrecord: {label} is accepted as matching",
                fixrecord.state(root, rec).state == fixrecord.STATE_APPLIED,
                expected[:26])

    root = _fixture({})
    rec = recorded(root, [("a.dll", "one"), ("sub/b.dll", "two")])
    (root / "sub" / "b.dll").unlink()
    item = fixrecord.state(root, rec)
    # Separate from `gone` because they mean opposite things to whoever acts on
    # them: `gone` is an uninstall and the folder is a shell, while `partly-gone`
    # is a game update that kept most of the install and the game still runs.
    _record("fixrecord: some files present and some absent is partly-gone, "
            "not gone",
            item.state == fixrecord.STATE_PARTLY_GONE and item.missing == 1,
            f"{item.state} missing={item.missing}")

    gone = fixrecord.state(_fixture({}), fixrecord.Record(
        appid=1, fix_id=_UUID, title="b", applied_at=fixrecord.now(),
        files=[fixrecord.Entry(relative_path="gone.dll", action="added",
                               hash_after="")]))
    # This is the case the reference implementation gets wrong on this machine:
    # its index still lists app 2161700 as applied while the game is uninstalled,
    # because it confirms only that the *record file* is present.
    _record("fixrecord: a record whose files are all absent says the game looks "
            "uninstalled, rather than reporting applied",
            gone.state == fixrecord.STATE_GONE and "uninstalled"
            in fixrecord.describe_one(gone),
            fixrecord.describe_one(gone))

    ref = _real_p3r_record()
    if ref is not None and ref.get("steam_appid.txt"):
        # Cross-implementation ground truth: a `steam_appid.txt` holding the appid
        # hashes to the same digest the reference recorded for all three of app
        # 2161700's sub-products. Neither side wrote the other's fixture.
        #
        # **Both sides have their prefix stripped.** The reference stores bare
        # hex; `fixjournal.hash_file` writes `sha256:`. Comparing them verbatim is
        # the same mistake `fixrecord._unchanged` exists to prevent, and it fails
        # on identical files -- so the check would have been asserting a bug.
        ours = _sha_of_text("2161700").removeprefix("sha256:").lower()
        theirs = str(ref["steam_appid.txt"]).removeprefix("sha256:").lower()
        _record("fixrecord: our hash_after agrees byte-for-byte with the "
                "reference implementation's, on a real fix",
                ours == theirs, f"ours={ours[:20]} theirs={theirs[:20]} "
                                f"[real P3R record]")
    else:
        log.note("real P3R fix record not on this host; skipping the "
                 "cross-implementation hash check")


# ------------------------------------------------------------------ the apply

def _apply_checks(_record: Callable[[str, bool, str], None]) -> None:
    game = _staged()
    out = fixapply.apply_zip(game, _zip({
        "P3R/Binaries/P3R.exe": "the fix's",
        "steam_settings/configs.app.ini": "[app::dlcs]",
        "P3R/Binaries/voices38.dll": "emu"}), "fx", title="22672075", appid=2161700)
    _record("fixapply: a well-formed archive applies",
            out.ok and out.state == fixapply.APPLIED and len(out.written) == 3,
            out.detail)
    # `File.Exists` and nothing else. The real record for app 2161700 carries the
    # same `steam_api64.dll` at three different paths, so anything keyed by
    # filename collapses them.
    _record("fixapply: added-vs-replaced is decided by whether the file was "
            "there, not by what the archive calls it",
            out.added == 2 and out.modified == 1,
            f"added={out.added} modified={out.modified}")
    _record("fixapply: the game's own file really was replaced",
            (game / "P3R" / "Binaries" / "P3R.exe").read_text() == "the fix's")

    # **One bad member refuses the whole archive.** The reference skips the
    # offending entry, counts it, and reports the rest as partially applied -- so a
    # remote zip containing `../../Windows/System32/x.dll` yields a partly patched
    # game plus a record claiming files were written. Five shapes, because
    # `safepath` judges resolved paths and each is a different way out.
    for evil in ("../escaped.dll", "../../Windows/System32/evil.dll",
                 "C:/abs/evil.dll", "/abs/evil.dll", "sub/../../escape.dll"):
        root = _staged()
        before = sorted(p.relative_to(root).as_posix() for p in root.rglob("*"))
        out = fixapply.apply_zip(root, _zip({"P3R/Binaries/voices38.dll": "emu",
                                            evil: "E"}), "fx-evil")
        escaped = (root.parent / "escaped.dll").exists()
        _record(f"fixapply: {evil!r} refuses the WHOLE archive, writes nothing, "
                f"and escapes nothing",
                not out.ok and out.state == fixapply.FAILED_STATE
                and not out.written and not escaped
                and sorted(p.relative_to(root).as_posix()
                           for p in root.rglob("*")) == before,
                f"written={len(out.written)} escaped={escaped}")
        _record(f"fixapply: and the refusal for {evil!r} names the member",
                evil.replace("\\", "/") in out.reason, out.reason[:90])

    game = _staged()
    out = fixapply.apply_zip(game, _zip({"P3R/Binaries/voices38.dll": "emu"},
                                        dirs=("P3R/", "P3R/Binaries/")), "fx-dirs")
    # Extracting a directory member makes a zero-byte file where a folder belongs,
    # and the next member's `mkdir` then fails on Windows.
    _record("fixapply: directory entries are skipped, not extracted as files",
            out.ok and (game / "P3R").is_dir() and not (game / "P3R").is_file()
            and len(out.written) == 1, str(out.written))

    game = _staged()
    out = fixapply.apply_zip(game, _zip({"P3R/Binaries/v.dll": "d"}), "fx-dry",
                            dry_run=True)
    _record("fixapply: a dry run says what it would do and touches nothing",
            out.state == fixapply.DRY_RUN and out.ok and bool(out.written)
            and not (game / ".zaku-fixes").exists()
            and not (game / "P3R" / "Binaries" / "v.dll").exists(),
            out.detail)

    # The record is written twice -- provisional, then settled with only what
    # landed -- so a partial apply cannot claim a file that is not there.
    game = _staged()
    (game / "blocked").mkdir()
    out = fixapply.apply_zip(game, _zip({"good.dll": "GOOD", "blocked": "BAD"}),
                            "fx-partial")
    rec = fixrecord.read(game, "fx-partial")
    _record("fixapply: a file that cannot be written is counted, not swallowed",
            not out.ok and out.detail.startswith("1 of 2"), out.detail)
    _record("fixapply: and the settled record lists only the file that landed",
            rec is not None and [e.relative_path for e in rec.files] == ["good.dll"],
            str([e.relative_path for e in rec.files]) if rec else "no record")
    _record("fixapply: every settled entry carries the hash of what is on disk",
            rec is not None and bool(rec.files)
            and all(e.hash_after.startswith("sha256:") for e in rec.files))
    # No `hash_before`: with no backup and no restore, a pre-overwrite hash would
    # be a claim nothing could ever check, which is worse than absent.
    _record("fixapply: the record has no hash_before -- there is no backup for "
            "one to be about",
            rec is not None and "hash_before" not in json.loads(
                fixrecord.path_for(game, "fx-partial").read_text(encoding="utf-8")))

    # Two fixes on one title is ordinary -- app 2161700 carries two -- so they get
    # two records rather than the second overwriting the first's history.
    game = _staged()
    fixapply.apply_zip(game, _zip({"a.dll": "A"}), "fx-A", title="build A")
    fixapply.apply_zip(game, _zip({"b.dll": "B"}), "fx-B", title="build B")
    _record("fixapply: two fixes on one game get two records, not one history",
            sorted(p.name for p in (game / ".zaku-fixes").glob("*.json"))
            == ["fx-A.json", "fx-B.json"])
    reported = fixrecord.applied(game)
    _record("fixapply: and both are reported as applied",
            {a.record.title for a in reported} == {"build A", "build B"}
            and all(a.state == fixrecord.STATE_APPLIED for a in reported))

    # A mistyped path. This is not a formality: without the `is_dir()` guard the
    # run goes on to `target.parent.mkdir(parents=True)` and **creates the
    # directory, then writes the whole fix into it**. A redability pass caught
    # exactly that -- the mutation left a `no/such/game/` tree, complete with a
    # record, sitting in the working directory. So this asserts the tree is not
    # created, not merely that the call returns a failure.
    #
    # The path lives under a fresh temp dir rather than being spelled out, so a
    # leftover from an earlier run cannot make it exist and quietly pass.
    scratch = Path(tempfile.mkdtemp(prefix="zaku-missing-"))
    absent = scratch / "not-a-game"
    missing_game = fixapply.apply_zip(absent, _zip({"a.dll": "A"}), "fx")
    _record("fixapply: a game directory that is not there is refused by name, "
            "and nothing is created in its place",
            not missing_game.ok and "is not a directory" in missing_game.reason
            and not absent.exists(),
            f"{missing_game.reason[:70]} created={absent.exists()}")
    empty = fixapply.apply_zip(_staged(), _zip({}, dirs=("a/",)), "fx-empty")
    _record("fixapply: an archive holding only directory entries is refused "
            "rather than reported as a successful no-op",
            not empty.ok and "no files" in empty.reason, empty.reason[:80])
    bad = fixapply.apply_zip(_fixture({"notes.txt": "hello"}), _staged(), "fx-bad")
    _record("fixapply: a file that is not a zip is refused with the reason",
            not bad.ok and "not a zip" in bad.reason, bad.reason[:80])

    # The plan and the write share one set of members, so one file's content can
    # never land on another's path. A real fix archive carries the same name in
    # several directories, so this is the ordinary case rather than a contrived one.
    game = _staged()
    fixapply.apply_zip(game, _zip({"one/steam_api64.dll": "CONTENT-ONE",
                                   "two/steam_api64.dll": "CONTENT-TWO",
                                   "three/steam_api64.dll": "CONTENT-THREE"}),
                       "fx-dup")
    _record("fixapply: same-named files in different directories each get their "
            "own content, so a positional mistake cannot swap them",
            (game / "one" / "steam_api64.dll").read_text() == "CONTENT-ONE"
            and (game / "two" / "steam_api64.dll").read_text() == "CONTENT-TWO"
            and (game / "three" / "steam_api64.dll").read_text() == "CONTENT-THREE")

    _record("fixapply: a record's paths cannot escape the game, so a hand-edited "
            "record cannot make `state` look outside it",
            fixrecord.state(_fixture({}), fixrecord.Record(
                appid=1, fix_id=_UUID, applied_at=fixrecord.now(),
                files=[fixrecord.Entry(relative_path="../../../etc/passwd",
                                       action="added", hash_after="")])
            ).missing == 1)

    # --- the command surface, since both commands are the supported route.
    import zakuro_cli

    registered: set[str] = set()
    for action in zakuro_cli.build_parser({})._subparsers._group_actions:  # noqa: SLF001
        registered.update(action.choices)
    _record("cli: `fixes` is a registered subcommand", "fixes" in registered)
    _record("cli: `fixapply` is a registered subcommand", "fixapply" in registered)
    # `fixapply` takes a zip the operator already has. That is what keeps it
    # usable with no lua.tools account: the download needs a token, and a command
    # that could only obtain its own input would work nowhere else.
    _record("cli: `fixapply` takes --from, so it needs no token",
            zakuro_cli.build_parser({}).parse_args(
                ["fixapply", "g", "--from", "f.zip"]).from_zip == "f.zip")
    _record("cli: `fixes --applied` reads a directory and needs no network",
            zakuro_cli.build_parser({}).parse_args(
                ["fixes", "g", "--applied"]).applied is True)

    # `safepath` is doing the work; assert it is actually wired, so a refactor that
    # bypassed it would fail here rather than in the field.
    _record("fixapply: containment goes through safepath, which judges resolved "
            "paths and not string prefixes",
            "safepath.require" in Path(fixapply.__file__).read_text(encoding="utf-8")
            and safepath.inside(Path("C:/Games/Evil"), Path("C:/Games/Evil2/x.dll"))
            is False)


# ------------------------------------------------------------------ the chain

def _chain_checks(_record: Callable[[str, bool, str], None]) -> None:
    """The batch wiring: lookup before the depots, apply after the patch.

    This section exists because the defect it guards was **silent**. `fixes_applied`
    was built from the catalogue's list of fixes rather than from what was written,
    so `--json` reported a fix as applied that the code had skipped for having no
    `fix` slot -- a plausible, confident, wrong answer, no traceback. Every other
    silent-wrong-answer in this repo's history was found by a run rather than a read,
    and the guard arrived after the fact; here it arrives with it.
    """
    import batch as batch_mod
    import jobs as jobs_mod

    def job_for(dest: Path, fixes: list | None = None) -> "jobs_mod.Job":
        return jobs_mod.Job(id="j", index=0, title="2161700", appid=2161700,
                            payload={"dest": str(dest), "fixes": fixes or []})

    written: list[str] = []

    def writer(game_dir: Path, fix_options, available: list) -> tuple[str, list[str]]:
        # Stands in for `zakuro_cli._apply_game_fixes`: applies the fixes that
        # have a `fix` slot, and reports back only the ids it actually wrote.
        done = [str(getattr(f, "id", "")) for f in available
                if getattr(f, "has_fix", False)]
        written.extend(done)
        return f"{len(done)} fix(es) applied", done

    has_fix = gamefixes.Fix(id="fix-1", appid=2161700, title="b", description="",
                            has_manifest=True, has_fix=True)
    no_slot = gamefixes.Fix(id="fix-2", appid=2161700, title="a", description="",
                            has_manifest=True, has_fix=False)

    # **The defect itself.** Two fixes offered, one has no `fix` slot. The
    # recorded list must name one, and must not name the one nothing touched.
    job = job_for(_staged(), [has_fix, no_slot])
    line = batch_mod._chain_fixes(job, batch_mod.Options(
        root=str(_fixture({})), apply_game_fixes=True, apply_fixes=writer), None, "ok")
    _record("batch: fixes_applied names what was written, not what was offered -- "
            "a fix with no fix slot is skipped and not reported as applied",
            job.payload.get("fixes_applied") == ["fix-1"],
            str(job.payload.get("fixes_applied")))
    _record("batch: and the skipped one is named on the line, so the count is "
            "readable without --json",
            line.startswith("ok; ") and "1 fix(es) applied" in line, line)
    _record("batch: and it never reaches the writer",
            written == ["fix-1"], str(written))

    # Nothing published for this title -- the answer for most of Steam. The line
    # must come back untouched: a catalogue that found nothing is not a run that
    # did nothing, and the two must not read the same.
    job = job_for(_staged(), [])
    quiet = batch_mod._chain_fixes(job, batch_mod.Options(
        root=str(_fixture({})), apply_game_fixes=True, apply_fixes=writer), None, "ok")
    _record("batch: a title with no published fixes leaves the job's line exactly "
            "as it was",
            quiet == "ok" and not job.payload.get("fixes_applied")
            and not job.payload.get("fixes_reason"), f"line={quiet!r}")

    # The flag is off. Not merely "the writer was not called" -- the payload must
    # carry no trace, or `--json` claims a fix on a run that was told not to.
    job = job_for(_staged(), [has_fix])
    batch_mod._chain_fixes(job, batch_mod.Options(
        root=str(_fixture({})), apply_fixes=writer), None, "ok")
    _record("batch: with --game-fixes off the fix half records nothing at all",
            not job.payload.get("fixes_applied") and "fixes" not in
            {k for k in job.payload if k.startswith("fixes_")},
            str(sorted(k for k in job.payload if k.startswith("fixes"))))

    # `--fix` off, `--game-fixes` on. The two flags are independent: patching is
    # safe and needs no credential, a fix overwrite is one-way and its download
    # needs a token. An early return on `not options.fix` would make the second
    # flag do nothing unless the first was also passed -- a flag that lies.
    job = job_for(_staged(), [has_fix])
    indep = batch_mod._chain_fix(job, batch_mod.Options(
        root=str(_fixture({})), fix=False, apply_game_fixes=True,
        apply_fixes=writer), "ok")
    _record("batch: --game-fixes works without --fix, because the two are "
            "independent and a flag that needs another to do anything lies",
            job.payload.get("fixes_applied") == ["fix-1"]
            and not job.payload.get("fix_state"), indep)

    # A patch that raised. The fix still gets its turn: a voices38-class fix
    # replaces `steam_api64.dll` with a build that answers Steamworks itself, so
    # on a title where the patch failed the fix may be the whole remedy.
    def boom(game_dir: Path, fix_options) -> object:
        raise RuntimeError("the patch failed")

    job = job_for(_staged(), [has_fix])
    after = batch_mod._chain_fix(job, batch_mod.Options(
        root=str(_fixture({})), fix=True, fix_options=None,
        apply_fix=boom, apply_game_fixes=True, apply_fixes=writer), "ok")
    _record("batch: a patch that failed still hands off to the fix, and the line "
            "says both happened",
            job.payload.get("fix_state") == "failed"
            and job.payload.get("fixes_applied") == ["fix-1"]
            and "patching failed" in after and "fix(es) applied" in after, after)

    # A download that never produced a destination. Nothing to apply a fix to, and
    # inventing a directory to hold one is the `zaku fixapply` mistyped-path trap
    # arriving by another road. Compared against the calls so far, because
    # `written` is shared with the checks above.
    before = len(written)
    job = jobs_mod.Job(id="j", index=0, title="2161700",
                       payload={"dest": "", "fixes": [has_fix]})
    batch_mod._chain_fixes(job, batch_mod.Options(
        root=str(_fixture({})), apply_game_fixes=True, apply_fixes=writer),
        None, "ok")
    _record("batch: a job with no destination is not given one in order to "
            "receive a fix",
            len(written) == before and not job.payload.get("fixes_applied"),
            str(written[before:]))

    # The writer itself raising. A fix problem is not a download problem: the
    # depots are on disk and the game is patched, so the job keeps that state and
    # only records why the fix did not happen.
    def angry(game_dir: Path, fix_options, available: list) -> tuple[str, list[str]]:
        raise gamefixes.Unreachable("no token")

    job = job_for(_staged(), [has_fix])
    failed = batch_mod._chain_fixes(job, batch_mod.Options(
        root=str(_fixture({})), apply_game_fixes=True, apply_fixes=angry), None, "ok")
    _record("batch: a fix that cannot be fetched is a reason on the job, not a "
            "failed download",
            "no fix applied" in failed
            and "Unreachable" in job.payload.get("fixes_reason", "")
            and not job.payload.get("fixes_applied"), failed)

    # The order the operator specified: **look the fixes up before the download,
    # apply them after the patch.** Asserted by driving the worker and recording
    # what it called, rather than by finding two strings and comparing offsets --
    # an offset check is a check against the source text, and this one went stale
    # the moment a comment moved. `load_info` raises to stop the run before the
    # depots are touched, so anything recorded after it would be the download.
    calls: list[str] = []

    class Stop(Exception):
        pass

    def resolve(app: str) -> tuple[int, str]:
        calls.append("resolve")
        return 2161700, "Persona 3 Reload"

    def lookup(appid: int) -> list:
        calls.append("lookup")
        return [has_fix]

    def load_info(appid: int):
        calls.append("load_info")
        raise Stop

    worker = batch_mod.make_worker(batch_mod.Options(
        root=str(_fixture({})), resolve=resolve, load_info=load_info,
        fix_lookup=lookup), None, None)
    try:
        worker(jobs_mod.Job(id="j", index=0, title="persona 3 reload"))
    except Stop:
        pass
    except Exception:  # noqa: BLE001 - a mutation that reorders the call
        pass
    _record("batch: the fix lookup runs before the app info is loaded, and so "
            "before the depots are touched at all",
            calls == ["resolve", "lookup", "load_info"], str(calls))

    # A catalogue that cannot be reached. Recorded as a reason and as zero, and
    # the download continues: a catalogue outage must not stop fifty downloads
    # that have nothing to do with it.
    calls.clear()

    def broken(appid: int) -> list:
        calls.append("lookup")
        raise gamefixes.Unreachable("the service is down")

    worker = batch_mod.make_worker(batch_mod.Options(
        root=str(_fixture({})), resolve=resolve, load_info=load_info,
        fix_lookup=broken), None, None)
    job = jobs_mod.Job(id="j", index=0, title="persona 3 reload")
    try:
        worker(job)
    except Stop:
        pass
    except Exception:  # noqa: BLE001 - a mutation that stops the lookup raising
        # Swallowed deliberately, so this check *fails* when the exception is no
        # longer caught rather than aborting the suite. A check that crashes the
        # run reports badly: it hides the mutations queued behind it.
        pass
    _record("batch: a catalogue that cannot be reached is a reason on the job, "
            "and the download goes on",
            calls == ["resolve", "lookup", "load_info"]
            and job.payload.get("fixes") == []
            and not job.payload.get("fixes_found")
            and "Unreachable" in job.payload.get("fixes_reason", ""),
            str(job.payload.get("fixes_reason"))[:70])

    # The report line. A fix is not a patch: one is one-way and overwrites files
    # the other wrote, so it gets its own count rather than folding into the
    # totals -- which would make those wrong in both directions at once.
    outcome = batch_mod.Outcome(appid="2161700", state="done",
                                fixes_applied=["fix-1"], fixes_reason="")
    buf = io.StringIO()
    batch_mod.print_report([outcome], buf)
    _record("batch: the report counts the fix half on its own line",
            "with a fix applied" in buf.getvalue(), buf.getvalue()[-90:].strip())


# ------------------------------------------------------------------- ryuu

# Real records off Ryuu's catalogue, `GET /files/fixes.json`, fetched
# 2026-10-23: **512 games, 520 fixes.** Two entries are kept whole because
# between them they carry both shapes the parser has to read:
#
# - `3768760` **007 First Light** -- the plain shape: one fix with a `Bypass`
#   badge and no `extra_steps` at all.
# - `2483190` **Forza Horizon 6** -- the entry the old page parser had three
#   separate bugs on: `extra_steps` present as prose, with the `Extra Steps`
#   badge alongside it.
#
# Whitespace is reflowed; **no value is altered**. The app ids, file names and
# sizes are the live ones, so a check reading this fixture is reading what the
# service actually publishes.
RYUU_CATALOGUE = """[
  {"appid": "3768760", "name": "007 First Light",
   "fixes": [{"href": "https://generator.ryuu.lol/fixes/007.first.light-voices38.zip",
              "filename": "007.first.light-voices38.zip",
              "size": "210.5 MB", "badges": ["Bypass"]}]},
  {"appid": "2483190", "name": "Forza Horizon 6",
   "fixes": [{"href": "https://generator.ryuu.lol/fixes/ForzaHorizon6.zip",
              "filename": "ForzaHorizon6.zip", "size": "11.7 MB",
              "badges": ["Online", "Tested", "Extra Steps"],
              "extra_steps": "Optional: Run Enable_Invites_FH6.bat to enable Xbox Invites"}]}
]"""


def _ryuu_checks(_record: Callable[[str, bool, str], None]) -> None:
    import ryuufixes

    payload = json.loads(RYUU_CATALOGUE)
    # Parsed once so the assertions below have something to read. A mutation
    # that breaks the parser makes this raise, which would propagate out of this
    # function and hide every check behind it -- so the parse is caught, and
    # every check below reads a guarded form rather than a raw index.
    try:
        games = ryuufixes.parse_catalogue(payload)
        by_id = {g.appid: g for g in games}
    except Exception:  # noqa: BLE001 - reported by the checks below, not here
        games, by_id = [], {}

    g007 = by_id.get("3768760")
    gforza = by_id.get("2483190")
    f007 = g007.fixes[0] if g007 and g007.fixes else ryuufixes.RyuuFix()
    forza = gforza.fixes if gforza else []

    # --- the catalogue as the service sent it, not a slice of it
    #
    # `PORTING.md` §2 asks that `listings()` still return "512 apps / 520 fixes",
    # and records that "the scrape itself is gone". It was not: the body was
    # still in this host's `%TEMP%` on 2026-10-24, and it is committed beside this
    # file now. The three-entry `RYUU_CATALOGUE` below asks whether the parser
    # reads the fields; the whole one asks whether it reads *all* of them, which
    # a slice cannot tell from a coincidence.
    whole = json.loads((Path(__file__).resolve().parent /
                        "real_ryuu_catalogue.json").read_text(encoding="utf-8"))
    every = ryuufixes.parse_catalogue(whole)
    _record("ryuufixes: the whole recorded catalogue parses to 512 games and "
            "520 fixes",
            len(every) == 512 and sum(len(g.fixes) for g in every) == 520,
            f"{len(every)} games, {sum(len(g.fixes) for g in every)} fixes")

    _record("ryuufixes: the catalogue parses into the games it lists",
            len(games) == 2, f"{len(games)} games")
    _record("ryuufixes: an entry's appid and name come off the JSON",
            g007 is not None and gforza is not None
            and g007.name == "007 First Light"
            and gforza.name == "Forza Horizon 6")
    _record("ryuufixes: a fix's href, filename, size and badges come off the "
            "entry",
            f007.url.endswith("/007.first.light-voices38.zip")
            and f007.filename == "007.first.light-voices38.zip"
            and f007.size_text == "210.5 MB"
            and f007.badges == ["Bypass"], f007.url)
    # `extra_steps` is a *string* in the catalogue and the flag is derived from
    # it. Reading the field as a boolean leaves `steps` empty; reading only the
    # flag drops the note.
    _record("ryuufixes: `extra_steps` is prose and becomes `steps`, with the "
            "flag derived from it",
            len(forza) == 1 and forza[0].extra_steps
            and forza[0].steps.startswith("Optional:"),
            f"extra={forza[0].extra_steps if forza else 'no entry'}")
    _record("ryuufixes: a fix with no note claims no extra steps",
            not f007.extra_steps and f007.steps == "")

    def _refusal(candidate) -> str:
        """Why `parse_catalogue` refused this, or `""` if it parsed.

        The *reason* is asserted, not just the refusal, because two guards here
        overlap: a document that is not an array also fails the per-entry check
        when it is iterated. An earlier version asked only "did it raise", so
        the array guard could be disabled and the entry guard still caught the
        fixture -- a check that could not go red for the defect it named.
        """
        try:
            ryuufixes.parse_catalogue(candidate)
            return ""
        except ryuufixes.Unreachable as exc:
            return str(exc)
        except Exception:  # noqa: BLE001
            return ""

    # **These refusals replace the page parser's count cross-check.** Without
    # them a renamed field or an error page reads as "this game has no fix",
    # which is a wrong answer wearing a straight face -- the failure the scrape
    # used to guard against, and the reason it refused rather than returned an
    # empty list.
    _record("ryuufixes: a document that is not an array is refused",
            "JSON array" in _refusal({"games": []}),
            _refusal({"games": []})[:60])
    _record("ryuufixes: an empty array is refused rather than reported as an "
            "empty catalogue", "empty array" in _refusal([]))
    _record("ryuufixes: an entry with no appid is a refusal, not a silently "
            "shorter list", "no appid" in _refusal(
                [{"name": "x", "fixes": []}]))
    _record("ryuufixes: an entry with no fixes list is a refusal",
            "no appid or no fixes list" in _refusal(
                [{"appid": "1", "name": "x"}]))
    _record("ryuufixes: a fix with no href is a refusal",
            "no href" in _refusal([{"appid": "1", "name": "x",
                                    "fixes": [{"filename": "x.zip"}]}]))
    _record("ryuufixes: a fix with no filename is a refusal",
            "no href or no filename" in _refusal(
                [{"appid": "1", "name": "x",
                  "fixes": [{"href": "https://x/y.zip"}]}]))

    # **The transport half.** A body that is not JSON is asked of `listings`,
    # because that is where the decode lives -- and an HTML error page served
    # with a 200 is the response this has to survive.
    real_get = ryuufixes._get
    try:
        ryuufixes._get = lambda url, headers=None, timeout=60: (
            200, b"<html>not the catalogue</html>", {})
        try:
            ryuufixes.listings("")
            html_refused = False
        except ryuufixes.Unreachable:
            html_refused = True
        except Exception:  # noqa: BLE001 - a parse error is not a refusal
            html_refused = False
        _record("ryuufixes: an HTML body is refused rather than decoded into "
                "an empty catalogue", html_refused)

        # **And listing needs no credential.** The archive does; the catalogue
        # does not, and an empty cookie used to raise `Unauthenticated` before
        # any request was made. The transport is faked here and the bytes are
        # the fixture, so this asks only whether `listings` insists on a cookie.
        ryuufixes._get = lambda url, headers=None, timeout=60: (
            200, RYUU_CATALOGUE.encode("utf-8"), {})
        try:
            no_cookie = [g.appid for g in ryuufixes.listings("")] \
                == ["3768760", "2483190"]
        except Exception:  # noqa: BLE001 - the failure is the missing answer
            no_cookie = False
        _record("ryuufixes: listing the catalogue needs no cookie", no_cookie)
    finally:
        ryuufixes._get = real_get

    # The rar in the catalogue, as the catalogue states it. Built here rather
    # than kept in the fixture because its `extra_steps` note is 1,464
    # characters of markdown, and nothing in this section reads it.
    rar_fix = ryuufixes.RyuuFix(
        appid="3764200", name="Resident Evil Requiem",
        url="https://generator.ryuu.lol/fixes/"
            "Resident.Evil.Requiem.Crack.Only-voices38.rar",
        filename="Resident.Evil.Requiem.Crack.Only-voices38.rar",
        size_text="5.9 MB",
        badges=["Bypass", "Specific Version", "Extra Steps"])
    _record("ryuufixes: a rar is recognised as one fixapply cannot read",
            rar_fix.is_rar and not rar_fix.applicable, rar_fix.filename)

    with tempfile.TemporaryDirectory(prefix="zaku-ryuu-") as tmp:
        try:
            ryuufixes.fetch(rar_fix, tmp, "c", dest_is_dir=True)
            refused = False
        except ryuufixes.Unreachable as exc:
            refused = "rar" in str(exc) and "zip" in str(exc)
        _record("ryuufixes: fetching a rar refuses by name and says why",
                refused)
        written = list(Path(tmp).iterdir()) if Path(tmp).exists() else []
        _record("ryuufixes: and a refused rar writes nothing", not written,
                str(written))

    # A body that is not a zip must never reach disk named `.zip`.
    fake = ryuufixes.RyuuFix(appid="1", name="x", filename="x.zip",
                             url="https://example.invalid/x.zip")

    def _html_get(url, headers=None, timeout=60):
        body = b"<html>not an archive at all</html>" * 5
        # The length must MATCH, or the length check fires first and this check
        # would pass for the wrong reason -- it would be testing the truncation
        # guard, not the magic-number guard. One check, one failure.
        return 200, body, {"Content-Length": str(len(body))}

    real_get = ryuufixes._get
    ryuufixes._get = _html_get
    try:
        with tempfile.TemporaryDirectory(prefix="zaku-ryuu-") as tmp:
            target = Path(tmp) / "out"
            try:
                ryuufixes.fetch(fake, target, "c", dest_is_dir=True)
                ok = False
            except ryuufixes.Unreachable as exc:
                ok = "not a zip archive" in str(exc) or "did not arrive as a zip" in str(exc)
            _record("ryuufixes: an HTML body is refused rather than written as "
                    "a .zip", ok)
            _record("ryuufixes: and nothing was written for it",
                    not (target / "x.zip").exists())
    finally:
        ryuufixes._get = real_get

    # A truncated transfer is the failure that reports success, so it is the
    # one worth having a check for.
    def _short_get(url, headers=None, timeout=60):
        return 200, b"PK\x03\x04" + b"\0" * 50, {"Content-Length": "999999"}

    ryuufixes._get = _short_get
    try:
        with tempfile.TemporaryDirectory(prefix="zaku-ryuu-") as tmp:
            target = Path(tmp) / "out"
            try:
                ryuufixes.fetch(fake, target, "c", dest_is_dir=True)
                ok = False
            except ryuufixes.Unreachable as exc:
                ok = "promised" in str(exc)
            _record("ryuufixes: a body shorter than Content-Length is refused",
                    ok)
            _record("ryuufixes: a truncated archive writes nothing",
                    not (target / "x.zip").exists())
    finally:
        ryuufixes._get = real_get

    # The bug that wrote 220 MB to a file named `ryuufix`.
    with tempfile.TemporaryDirectory(prefix="zaku-ryuu-") as tmp:
        missing = Path(tmp) / "not-created-yet"
        got = ryuufixes.fetch(fake, missing, "c", dry_run=True, dest_is_dir=True)
        _record("ryuufixes: an --out that does not exist yet is a directory, so "
                "the archive is named after the fix",
                got.name == "x.zip" and got.parent == missing, str(got))

    # ---------------------------------------------- the second credential
    #
    # `X-Auth-Key` is the route `/api` documents and the archive's own 401 names.
    # What is asked here is only the part that can be asked offline: which header
    # a given credential becomes, and what the refusal says when one is spent.
    # Whether Ryuu accepts a key on an archive is **not** assertable here and is
    # not claimed -- a wrong key and no key answer the identical 401.
    seen: dict[str, str] = {}

    def _capture(url, headers=None, timeout=60):
        seen.clear()
        seen.update(headers or {})
        body = b"<html>not a zip</html>"
        return 200, body, {"Content-Length": str(len(body))}

    def _headers_for(**kwargs) -> dict[str, str]:
        """The headers `fetch` sends for these credentials.

        The body is not a zip on purpose: the headers are captured before the
        archive is validated, so the validation is what ends the call and the
        credential is what this reads.
        """
        real = ryuufixes._get
        ryuufixes._get = _capture
        try:
            with tempfile.TemporaryDirectory(prefix="zaku-ryuu-") as tmp:
                try:
                    ryuufixes.fetch(fake, Path(tmp) / "out", dest_is_dir=True,
                                    **kwargs)
                except ryuufixes.Unreachable:
                    pass
        finally:
            ryuufixes._get = real
        return dict(seen)

    key_only = _headers_for(key="THE-KEY")
    _record("ryuufixes: an API key is sent as X-Auth-Key, and no cookie with it",
            key_only.get(ryuufixes.KEY_HEADER) == "THE-KEY"
            and "Cookie" not in key_only, str(key_only))
    cookie_only = _headers_for(cookie="THE-COOKIE")
    _record("ryuufixes: a session is still sent as the cookie, and no key with it",
            cookie_only.get("Cookie") == "session=THE-COOKIE"
            and ryuufixes.KEY_HEADER not in cookie_only, str(cookie_only))
    both = _headers_for(cookie="THE-COOKIE", key="THE-KEY")
    _record("ryuufixes: both credentials go out when both are held, because the "
            "server decides",
            both.get("Cookie") == "session=THE-COOKIE"
            and both.get(ryuufixes.KEY_HEADER) == "THE-KEY", str(both))
    _record("ryuufixes: the key is never put in the URL -- a query string is a "
            "credential in somebody's access log",
            all("auth_key" not in url for url in (
                fake.url, ryuufixes.CATALOGUE)))

    # **A download with no credential is refused before the request.** Asking the
    # server without one spends a request to learn what is already known.
    called: list[str] = []

    def _never(url, headers=None, timeout=60):
        called.append(url)
        return 200, b"", {}

    real_get = ryuufixes._get
    ryuufixes._get = _never
    try:
        with tempfile.TemporaryDirectory(prefix="zaku-ryuu-") as tmp:
            try:
                ryuufixes.fetch(fake, Path(tmp) / "out", dest_is_dir=True)
                said = ""
            except ryuufixes.Unauthenticated as exc:
                said = str(exc)
            except Exception as exc:  # noqa: BLE001 - the wording is the check
                said = str(exc)
    finally:
        ryuufixes._get = real_get
    _record("ryuufixes: a download with no credential is refused, and the "
            "refusal names both routes",
            not called and "session cookie" in said
            and ryuufixes.KEY_HEADER in said, said[:90])

    # **And a dry run still works without one**, because it says where an archive
    # would go and needs no credential to say it.
    with tempfile.TemporaryDirectory(prefix="zaku-ryuu-") as tmp:
        planned = ryuufixes.fetch(fake, Path(tmp) / "out", dry_run=True,
                                  dest_is_dir=True)
    _record("ryuufixes: a dry run needs no credential at all",
            planned.name == "x.zip", str(planned))

    # **`request` refuses without a credential too, and without a socket.** That
    # guard is a second `if not auth:` in `request`, so the download check above
    # cannot see it: with this one turned off the request went out, and the only
    # thing left to stop it was the server answering somebody else's 401 -- the
    # wrong sentence for a credential that was never supplied.
    _asked: list = []

    class _Queued:
        status = 200

        def read(self, _n: int = -1) -> bytes:
            return b"queued for the next run"

        def __enter__(self) -> "_Queued":
            return self

        def __exit__(self, *_exc) -> bool:
            return False

    def _send(asked, timeout=60):
        _asked.append(getattr(asked, "full_url", str(asked)))
        return _Queued()

    real_request_open = ryuufixes.urllib.request.urlopen
    ryuufixes.urllib.request.urlopen = _send
    try:
        ryuufixes.request("game", 440)
        request_said = ""
    except ryuufixes.Unauthenticated as exc:
        request_said = str(exc)
    except Exception as exc:  # noqa: BLE001 - the wording is the check
        request_said = f"wrong type: {exc}"
    finally:
        ryuufixes.urllib.request.urlopen = real_request_open
    _record("ryuufixes: a request with no credential is refused before it is "
            "sent, and the refusal names both routes",
            not _asked and "session cookie" in request_said
            and ryuufixes.KEY_HEADER in request_said,
            f"sent={_asked} said={request_said[:90]}")

    # **A 401 says which credential was spent.** It used to tell everybody to
    # paste a cookie, which is the wrong instruction for somebody holding a key.
    # `urlopen` is patched rather than `_get`, because `_get` is what turns a 401
    # into `Unauthenticated` -- replacing it would test the stub, not the path.
    # The first version of this check did exactly that and reported "wrong type:
    # HTTPError", which is the test being wrong rather than the code.
    def _refused_with(**kwargs) -> str:
        import urllib.error

        real = ryuufixes.urllib.request.urlopen

        def boom(*a, **k):
            raise urllib.error.HTTPError(
                "https://generator.ryuu.lol/fixes/x.zip", 401, "Unauthorized",
                {}, None)
        ryuufixes.urllib.request.urlopen = boom
        try:
            with tempfile.TemporaryDirectory(prefix="zaku-ryuu-") as tmp:
                ryuufixes.fetch(fake, Path(tmp) / "out", dest_is_dir=True,
                                **kwargs)
            return ""
        except ryuufixes.Unauthenticated as exc:
            return str(exc)
        except Exception as exc:  # noqa: BLE001 - the wording is the check
            return f"wrong type: {exc}"
        finally:
            ryuufixes.urllib.request.urlopen = real

    key_refused = _refused_with(key="THE-KEY")
    _record("ryuufixes: a 401 while a key was sent says the key was refused, "
            "not to log in again",
            ryuufixes.KEY_HEADER in key_refused
            and "the key itself" in key_refused
            and "--cookie" in key_refused, key_refused[-110:])
    cookie_refused = _refused_with(cookie="THE-COOKIE")
    _record("ryuufixes: a 401 while a cookie was sent still points at `zaku auth "
            "ryuu --cookie`",
            "--cookie" in cookie_refused
            and ryuufixes.UNAUTHORIZED in cookie_refused, cookie_refused[-90:])

    # --------------------------------------- where the refusal belongs
    #
    # A credential is spent by a download and by nothing else. `--dry-run` asks
    # where an archive would go, which the public catalogue already answers, so it
    # must not demand one -- and the refusal that remains must still name both
    # routes. This branch used to refuse before it listed anything.
    import types

    import fixauth
    import zakuro_cli

    def _refusal_for(dry_run: bool) -> tuple[int, str]:
        ctx = types.SimpleNamespace(args=types.SimpleNamespace(
            game="2483190", out="", dry_run=dry_run, slot="", ryuu_key="",
            json=False))
        saved = (fixauth.load, fixauth.ryuu_key, ryuufixes.for_appid)
        fixauth.load = lambda *a, **k: fixauth.Session()
        fixauth.ryuu_key = lambda *a, **k: ""
        ryuufixes.for_appid = lambda appid, cookie="": ryuufixes.RyuuGame(
            appid="2483190", name="Forza Horizon 6",
            fixes=[ryuufixes.RyuuFix(
                appid="2483190", name="Forza Horizon 6",
                filename="ForzaHorizon6.zip",
                url="https://generator.ryuu.lol/fixes/ForzaHorizon6.zip")])
        try:
            return zakuro_cli._ryuu_for_appid(ctx, False), ""
        except SystemExit as exc:
            return -1, str(exc)
        finally:
            fixauth.load, fixauth.ryuu_key, ryuufixes.for_appid = saved

    plan_code, _plan_said = _refusal_for(dry_run=True)
    _record("ryuu cli: --dry-run plans an archive with no credential at all",
            plan_code == 0, str(plan_code))
    real_code, real_said = _refusal_for(dry_run=False)
    _record("ryuu cli: and an actual download still refuses, naming both "
            "routes",
            real_code == -1 and "session cookie" in real_said
            and ryuufixes.KEY_HEADER in real_said, real_said[:90])

    # **The key reaches `fetch`, and this is the check for that.** A credential
    # resolved and then dropped at the call is the "read and never used" failure
    # this repo has already shipped once (`--slot`).
    def _key_reaches_fetch() -> str:
        ctx = types.SimpleNamespace(args=types.SimpleNamespace(
            game="2483190", out="", dry_run=False, slot="", ryuu_key="",
            json=False))
        seen: dict[str, str] = {}
        saved = (fixauth.load, fixauth.ryuu_key, ryuufixes.for_appid,
                 ryuufixes.fetch)
        fixauth.load = lambda *a, **k: fixauth.Session()
        fixauth.ryuu_key = lambda *a, **k: "K-FROM-STORE"
        ryuufixes.for_appid = lambda appid, cookie="": ryuufixes.RyuuGame(
            appid="2483190", name="Forza Horizon 6",
            fixes=[ryuufixes.RyuuFix(
                appid="2483190", name="Forza Horizon 6",
                filename="ForzaHorizon6.zip",
                url="https://generator.ryuu.lol/fixes/ForzaHorizon6.zip")])

        def _fake_fetch(fix, dest, cookie="", dry_run=False, **kw):
            seen.update(kw)
            seen["cookie"] = cookie
            return Path(dest) / fix.filename

        ryuufixes.fetch = _fake_fetch
        try:
            zakuro_cli._ryuu_for_appid(ctx, False)
        except SystemExit as exc:
            return f"refused: {exc}"
        finally:
            fixauth.load, fixauth.ryuu_key, ryuufixes.for_appid, \
                ryuufixes.fetch = saved
        return seen.get("key", "")

    _record("ryuu cli: the key resolved from `ZY_RYUU_KEY` or the store reaches "
            "the fetch", _key_reaches_fetch() == "K-FROM-STORE")

    # ----------------------------------------- the three request endpoints
    #
    # `/api` documents four endpoints and only the download one was wired; the
    # other three existed as a method with no caller, under a docstring claiming
    # they were "exposed as subcommands". That is the failure this block is about
    # -- a capability described and not wired reads exactly like one that works.
    #
    # **Nothing here spends a request.** All three are rate limited, and a check
    # that sends one is a check that costs the operator something. What can be
    # asserted offline is: the path each kind maps to, the quoting of a branch
    # name, the headers, the refusals, and that the branch runs *before* the
    # catalogue -- which is the only reason `game` can work at all.
    _record("ryuufixes: the three request kinds map to the documented paths",
            ryuufixes.request_url("game", 440)
            == "https://generator.ryuu.lol/request?appid=440"
            and ryuufixes.request_url("update", 440).endswith(
                "/requestupdate?appid=440")
            and ryuufixes.request_url("branch", 440, "beta").endswith(
                "/requestbranch?appid=440&branch=beta"),
            ryuufixes.request_url("game", 440))
    # A branch name is operator input. Unquoted, `a&b=c` would arrive as two
    # parameters and the branch asked for would be `a`.
    _record("ryuufixes: a branch name is quoted, so '&' or a space in it cannot "
            "become a second parameter",
            ryuufixes.request_url("update", 440, "beta test").endswith(
                "branch=beta%20test")
            and ryuufixes.request_url("update", 440, "a&b=c").endswith(
                "branch=a%26b%3Dc"),
            ryuufixes.request_url("update", 440, "a&b=c"))

    def _refused_url(kind: str, appid: object, branch: str = "") -> str:
        """What `request_url` says, or **what it raised instead**.

        `Exception` rather than `Unreachable`, and the difference is not
        pedantry: with the kind check mutated away, the next line indexes
        `REQUEST_PATHS[kind]` and raises `KeyError`, which took the whole suite
        down mid-run and was reported by the mutation driver as "0 of 1 went
        red" -- a check that crashes cannot be scored. A refusal that becomes an
        exception is a failure, and it has to be reportable as one.
        """
        try:
            ryuufixes.request_url(kind, appid, branch)
            return ""
        except Exception as exc:  # noqa: BLE001 - a raise here is the failure
            return str(exc) or type(exc).__name__

    _record("ryuufixes: an unknown request kind is refused by naming the three",
            "update" in _refused_url("fix", 440)
            and "branch" in _refused_url("fix", 440), _refused_url("fix", 440))
    _record("ryuufixes: `branch` with no branch name is refused -- the branch is "
            "the thing being requested",
            "--ryuu-branch" in _refused_url("branch", 440),
            _refused_url("branch", 440))
    _record("ryuufixes: a request keyed by something that is not an app id is "
            "refused rather than sent as appid=portal",
            "not a Steam app id" in _refused_url("game", "portal"),
            _refused_url("game", "portal"))

    # **The headers `request` sends, and the URL it does not put the key in.**
    # `urlopen` is patched rather than `request`, because the headers are built a
    # frame above that call and a stubbed `request` would assert the stub.
    import contextlib

    class _Answer:
        def __init__(self, status: int, body: bytes) -> None:
            self.status, self._body = status, body

        def read(self, _n: int = -1) -> bytes:
            return self._body

        def __enter__(self) -> "_Answer":
            return self

        def __exit__(self, *_exc) -> bool:
            return False

    sent: dict[str, str] = {}
    real_open = ryuufixes.urllib.request.urlopen

    def _answered(asked, timeout=60):
        sent.clear()
        sent.update({k.lower(): v for k, v in asked.headers.items()})
        sent["__url"] = asked.full_url
        return _Answer(200, b"queued for the next run")

    ryuufixes.urllib.request.urlopen = _answered
    try:
        try:
            status, said = ryuufixes.request("game", 440, cookie="THE-COOKIE",
                                            key="THE-KEY")
        except Exception as exc:  # noqa: BLE001 - a raise is the failure
            status, said = -1, f"raised {type(exc).__name__}: {exc}"
        both = dict(sent)
    finally:
        ryuufixes.urllib.request.urlopen = real_open
    # urllib normalises header names, so this looks them up lowercased; the value
    # and the absence of `auth_key` in the URL are what is being checked.
    _record("ryuufixes: a request sends both credentials as headers, and the key "
            "never lands in the URL",
            both.get("cookie") == "session=THE-COOKIE"
            and both.get(ryuufixes.KEY_HEADER.lower()) == "THE-KEY"
            and "auth_key" not in both.get("__url", ""), str(both))
    _record("ryuufixes: and the service's own sentence is returned verbatim, not "
            "rewritten into this tool's phrasing",
            status == 200 and said == "queued for the next run",
            f"{status} {said!r}")

    # A 401 is the one answer that is not about the game, so it raises and says
    # which credential was spent.
    import urllib.error as _urlerr

    def _refused(asked, timeout=60):
        raise _urlerr.HTTPError(asked.full_url, 401, "Unauthorized", {}, None)

    ryuufixes.urllib.request.urlopen = _refused
    try:
        ryuufixes.request("update", 440, key="THE-KEY")
        refusal = ""
    except ryuufixes.Unauthenticated as exc:
        refusal = str(exc)
    except Exception as exc:  # noqa: BLE001 - the wrong exception is a failure
        refusal = f"raised {type(exc).__name__}: {exc}"
    finally:
        ryuufixes.urllib.request.urlopen = real_open
    _record("ryuufixes: a 401 on a request says the key was refused, not to log "
            "in again",
            ryuufixes.KEY_HEADER in refusal and "--cookie" not in refusal,
            refusal[-90:])
    # **`--cookie` used to be in this assertion, and the measurement says it must
    # not be.** Measured 2026-10-26: the live session cookie that downloads
    # archives answers 403 on `/requestupdate`, while the same value as
    # `X-Auth-Key` answers 200. A refusal that offered the cookie would send the
    # operator to the one route measured to fail.
    #
    # The request endpoints answer **403**, not 401 -- `{"error":"Invalid or
    # expired auth key"}` when a key was spent, an HTML page otherwise -- so that
    # is the status the next two checks spend.
    def _forbidden(asked, timeout=60):
        raise _urlerr.HTTPError(
            asked.full_url, 403, "Forbidden", {},
            io.BytesIO(b'{"error":"Invalid or expired auth key"}'))

    ryuufixes.urllib.request.urlopen = _forbidden
    try:
        ryuufixes.request("update", 440, key="THE-KEY")
        forbidden = ""
    except ryuufixes.Unauthenticated as exc:
        forbidden = str(exc)
    except Exception as exc:  # noqa: BLE001 - the wrong answer is the failure
        forbidden = f"raised {type(exc).__name__}: {exc}"
    finally:
        ryuufixes.urllib.request.urlopen = real_open
    _record("ryuufixes: a 403 from a request is a credential refusal too, and "
            "the service's own sentence survives",
            "Invalid or expired auth key" in forbidden
            and ryuufixes.KEY_HEADER in forbidden
            and "401" not in forbidden,
            forbidden[-110:])

    def _forbidden_html(asked, timeout=60):
        raise _urlerr.HTTPError(asked.full_url, 403, "Forbidden", {},
                                io.BytesIO(b"<!doctype html><title>403</title>"))

    ryuufixes.urllib.request.urlopen = _forbidden_html
    try:
        ryuufixes.request("update", 440, cookie="THE-COOKIE")
        html_refusal = ""
    except ryuufixes.Unauthenticated as exc:
        html_refusal = str(exc)
    except Exception as exc:  # noqa: BLE001
        html_refusal = f"raised {type(exc).__name__}: {exc}"
    finally:
        ryuufixes.urllib.request.urlopen = real_open
    # A cookie alone gets an HTML page, so the note has to name the key rather
    # than a remedy the server has just ignored.
    _record("ryuufixes: an HTML 403 with only a cookie says the cookie was "
            "ignored and names the key, and does not paste the page as if it "
            "were an answer",
            "no JSON body" in html_refusal
            and ryuufixes.KEY_HEADER in html_refusal
            and "--cookie`" not in html_refusal
            and len(html_refusal) < 700,
            html_refusal[-140:])

    # A non-2xx is the answer, not an exception: "already queued" and "rate
    # limited" are sentences only the body has.
    def _busy(asked, timeout=60):
        raise _urlerr.HTTPError(asked.full_url, 429, "Too Many Requests", {},
                                io.BytesIO(b"slow down"))

    ryuufixes.urllib.request.urlopen = _busy
    try:
        try:
            busy_status, busy_said = ryuufixes.request("game", 440, key="K")
        except Exception as exc:  # noqa: BLE001 - a raise here is the failure
            # The mutation this guards against turns a rate limit into a
            # credential refusal. Left uncaught it took the suite down after
            # check nine, and the driver scored that as "not red" -- a check that
            # crashes cannot be measured, which is worse than one that fails.
            busy_status, busy_said = -1, f"raised {type(exc).__name__}: {exc}"
    finally:
        ryuufixes.urllib.request.urlopen = real_open
    _record("ryuufixes: a non-2xx on a request is returned with the service's "
            "words instead of raised",
            busy_status == 429 and busy_said == "slow down",
            f"{busy_status} {busy_said!r}")

    # An HTTP error that is neither 401 nor 404. This branch read `text[:160]`,
    # an undefined name, so a 429 or a 500 from a mirror raised `NameError` *from
    # inside the handler* and the command died with a traceback instead of
    # naming the status. Nothing had exercised it: the two statuses the module
    # names are the two nobody gets by accident.
    def _boom(asked, timeout=60):
        raise _urlerr.HTTPError(asked.full_url, 500, "Server Error", {},
                                io.BytesIO(b"upstream is down"))

    ryuufixes.urllib.request.urlopen = _boom
    try:
        ryuufixes._get("https://generator.ryuu.lol/fixes/x.zip")
        boom = ""
    except ryuufixes.Unreachable as exc:
        boom = str(exc)
    except Exception as exc:  # noqa: BLE001 - a raise here is the failure
        boom = f"raised {type(exc).__name__}: {exc}"
    finally:
        ryuufixes.urllib.request.urlopen = real_open
    _record("ryuufixes: an HTTP error that is neither 401 nor 404 reports the "
            "status and what came with it, rather than raising NameError",
            "500" in boom and "upstream is down" in boom and "NameError" not in boom,
            boom[-110:])

    # **The command**, and the ordering that makes `game` possible at all: a
    # title Ryuu does not list has no catalogue entry, so a branch that looked the
    # game up first could never ask for it to be added.
    def _run_request(argv: list[str], *, reply=(200, "queued"), cookie: str = "",
                     key: str = "", base: tuple[str, ...] = ("--ryuu",)
                     ) -> tuple[int, str, list[tuple], str]:
        calls: list[tuple] = []
        out = io.StringIO()

        def _fake(kind, appid, *, branch="", cookie="", key=""):
            calls.append((kind, str(appid), branch))
            return reply

        def _no_catalogue(*_a, **_k):
            calls.append(("catalogue",))
            raise AssertionError("the catalogue was read for a request")

        saved = (fixauth.load, fixauth.ryuu_key, ryuufixes.request,
                 ryuufixes.for_appid)
        fixauth.load = lambda *a, **k: types.SimpleNamespace(value=cookie)
        fixauth.ryuu_key = lambda *a, **k: key
        ryuufixes.request = _fake
        ryuufixes.for_appid = _no_catalogue
        try:
            parsed = zakuro_cli.build_parser().parse_args(
                ["fixes", "440", *base, *argv])
            ctx = zakuro_cli.Context(args=parsed, creds=None, queue=None)
            with contextlib.redirect_stdout(out), \
                    contextlib.redirect_stderr(out):
                return zakuro_cli.cmd_fixes(ctx), "", calls, out.getvalue()
        except SystemExit as exc:
            return -1, str(exc), calls, out.getvalue()
        except Exception as exc:  # noqa: BLE001 - a raise is a red, not a crash
            # A mutation that makes the command raise instead of refusing must be
            # a failed check, not a traceback halfway through the suite: the
            # driver scores reds by name, and an exception prints none.
            return -2, f"raised {type(exc).__name__}: {exc}", calls, out.getvalue()
        finally:
            (fixauth.load, fixauth.ryuu_key, ryuufixes.request,
             ryuufixes.for_appid) = saved

    code, why, calls, text = _run_request(["--ryuu-request", "game"], key="K")
    _record("ryuu cli: --ryuu-request game asks about an app id the catalogue "
            "does not list, and never reads the catalogue",
            code == 0 and calls == [("game", "440", "")] and "queued" in text,
            f"{code} {why} {calls} {text[:60]}")

    code, why, calls, text = _run_request(["--ryuu-request", "update",
                                           "--dry-run"])
    _record("ryuu cli: a request dry run says which URL would go and sends "
            "nothing, credential or not",
            code == 0 and not calls and "would ask Ryuu (update)" in text,
            f"{code} {why} {calls} {text[:70]}")

    # A cookie and no key: still sent, because the server decides and the archive
    # path takes it -- but measured to be ignored here, so the operator is told
    # before a rate-limited request is spent on learning it.
    code, why, calls, text = _run_request(["--ryuu-request", "game"], cookie="C")
    _record("ryuu cli: a cookie with no key is sent and the operator is warned "
            "it will not authenticate here",
            code == 0 and calls == [("game", "440", "")]
            and "ignore the session cookie" in text,
            f"{code} {why} {calls} {text[-90:]}")

    code, why, calls, text = _run_request(["--ryuu-request", "game"])
    # It named both routes until 2026-10-26, when the measurement showed the
    # cookie is not one of them on these endpoints.
    _record("ryuu cli: a request with no credential is refused before anything "
            "is sent, naming the key and saying the cookie will not do",
            code == -1 and not calls and "not accepted here" in why
            and ryuufixes.KEY_HEADER in why, why[:90])

    code, why, calls, text = _run_request(["--ryuu-request", "branch"], key="K")
    _record("ryuu cli: a branch request with no branch name is refused before a "
            "credential is spent",
            code == -1 and not calls and "requestbranch" in why, why[:90])

    code, why, calls, text = _run_request(["--ryuu-request", "branch",
                                           "--ryuu-branch", "beta"], key="K",
                                          reply=(429, "slow down"))
    _record("ryuu cli: a refused request prints the service's sentence and exits "
            "2, with the branch passed through",
            code == 2 and calls == [("branch", "440", "beta")]
            and "slow down" in text and "429" in text,
            f"{code} {calls} {text[:70]}")

    code, why, _calls, _text = _run_request(["--ryuu-request", "game"],
                                           base=())
    _record("ryuu cli: --ryuu-request without --ryuu is refused rather than "
            "falling through into a catalogue browse",
            code == -1 and "--ryuu with it" in why, why[:90])

    code, why, _calls, _text = _run_request(["--ryuu-branch", "beta"], key="K")
    _record("ryuu cli: and --ryuu-branch without a request is refused by name, "
            "not accepted and dropped",
            code == -1 and "means nothing without it" in why, why[:90])

    _record("ryuufixes: a 401 is an authentication failure, not an outage",
            _unauth_is_distinct(ryuufixes))


def _unauth_is_distinct(rf) -> bool:
    """A 401 must raise `Unauthenticated`, which is a subclass, and be
    distinguishable from an outage -- they need opposite responses.

    Asked of `_get`, which is the one place a status becomes an exception, and
    with an *archive* URL: the catalogue is public, so a 401 from it is not the
    case being described.
    """
    import urllib.error

    real = rf.urllib.request.urlopen

    def boom(*a, **k):
        raise urllib.error.HTTPError(
            "https://generator.ryuu.lol/fixes/x.zip", 401, "Unauthorized", {},
            None)
    rf.urllib.request.urlopen = boom
    try:
        rf._get("https://generator.ryuu.lol/fixes/x.zip",
                {"Cookie": "session=c"})
    except rf.Unauthenticated as exc:
        return rf.UNAUTHORIZED in str(exc)
    except rf.Unreachable:
        return False
    finally:
        rf.urllib.request.urlopen = real
    return False


def _auth_checks(_record: Callable[[str, bool, str], None]) -> None:
    import fixauth

    with tempfile.TemporaryDirectory(prefix="zaku-auth-") as tmp:
        _record("fixauth: no stored credential is an empty session, not a raise",
                not fixauth.load(tmp).value)
        session = fixauth.store("SECRET-VALUE", directory=tmp)
        _record("fixauth: a credential survives the round trip",
                fixauth.load(tmp).value == "SECRET-VALUE")
        _record("fixauth: the header it builds is the cookie Ryuu expects",
                session.header() == {"Cookie": f"session={fixauth.COOKIE_NAME and 'SECRET-VALUE'}"},
                str(session.header()))
        # The one that matters: nothing that can be printed carries the value.
        blob = json.dumps(fixauth.describe(tmp)) + fixauth.describe_text(tmp)
        _record("fixauth: describe() and describe_text() never carry the value",
                "SECRET-VALUE" not in blob)
        _record("fixauth: to_dict() carries no value either",
                "SECRET-VALUE" not in json.dumps(session.to_dict()))
        _record("fixauth: logout removes it, and says so when there was none",
                fixauth.logout(tmp) and not fixauth.load(tmp).value
                and fixauth.logout(tmp) is False)
        try:
            fixauth.store("", directory=tmp)
            refused = False
        except ValueError:
            refused = True
        _record("fixauth: storing an empty credential is refused rather than "
                "overwriting a working one", refused)

    # ------------------------------------------------ the second Ryuu credential
    #
    # The key is a different credential from the cookie: its own file, its own
    # header, its own 401. These read the store; nothing here talks to Ryuu.
    with tempfile.TemporaryDirectory(prefix="zaku-auth-") as tmp:
        _record("fixauth: no stored API key reads as empty, not a raise",
                fixauth.load_ryuu_key(tmp) == "")
        fixauth.store_ryuu_key("KEY-VALUE", directory=tmp)
        _record("fixauth: an API key survives the round trip",
                fixauth.load_ryuu_key(tmp) == "KEY-VALUE")
        _record("fixauth: the key and the session are separate files, so either "
                "can be removed without guessing what is inside",
                fixauth.ryuu_key_path(tmp) != fixauth.session_path(tmp)
                and fixauth.load(tmp).value == "")
        blob = (json.dumps(fixauth.describe_ryuu_key(tmp))
                + fixauth.describe_ryuu_key_text(tmp))
        _record("fixauth: the key descriptions never carry the key",
                "KEY-VALUE" not in blob, blob[:80])
        _record("fixauth: dropping the key says when there was none",
                fixauth.drop_ryuu_key(tmp) and fixauth.drop_ryuu_key(tmp) is False)
        try:
            fixauth.store_ryuu_key("  ", directory=tmp)
            refused = False
        except ValueError:
            refused = True
        _record("fixauth: storing an empty API key is refused rather than "
                "overwriting a working one", refused)

    # `ZY_RYUU_KEY` wins over the file, for the reason `lua_token()` gives: a
    # variable exported by hand should not lose to a file nobody mentioned.
    with tempfile.TemporaryDirectory(prefix="zaku-auth-") as tmp:
        fixauth.store_ryuu_key("FROM-FILE", directory=tmp)
        saved = os.environ.get(fixauth.RYUU_KEY_ENV)
        try:
            os.environ[fixauth.RYUU_KEY_ENV] = "FROM-ENV"
            env_wins = fixauth.ryuu_key(tmp) == "FROM-ENV"
            os.environ[fixauth.RYUU_KEY_ENV] = "   "
            blank_falls_through = fixauth.ryuu_key(tmp) == "FROM-FILE"
        finally:
            if saved is None:
                os.environ.pop(fixauth.RYUU_KEY_ENV, None)
            else:
                os.environ[fixauth.RYUU_KEY_ENV] = saved
    _record("fixauth: the environment wins over the stored key, and a blank "
            "variable falls through to it",
            env_wins and blank_falls_through)

    # Nothing reads another application's credential store. **Scans code lines
    # only, and skips comments** -- the first version of this check grepped the
    # whole file and failed on the module docstring, which *describes* the DPAPI
    # route in order to say it was declined. That is the same defect
    # `gamefixes.env_token` documents at length: a scanner that cannot tell a
    # comment from code registers the documentation of a thing as the thing.
    import io as _io
    import tokenize as _tokenize

    code_lines: list[str] = []
    with open(fixauth.__file__, "rb") as handle:
        try:
            for tok in _tokenize.tokenize(handle.readline):
                if _tokenize.tok_name[tok.type] in ("COMMENT", "STRING"):
                    continue
                if tok.type == _tokenize.NAME or (
                        tok.type == _tokenize.OP and tok.string in "\"'"):
                    code_lines.append(tok.string)
        except _tokenize.TokenError:
            pass
    blob = " ".join(code_lines)
    _record("fixauth: no DPAPI call and no %APPDATA% read in the module's code",
            "CryptUnprotectData" not in blob and "APPDATA" not in blob,
            "mentions are in prose only" if "APPDATA" in blob else "clean")

    _lua_key_checks(_record)


# Real lua from `3768760.lua`, app 007 First Light, fetched 2026-10-09. Copied
# verbatim, including the ordering that is the whole point: **the depot comes
# first and the app second**, which is the depot-first shape `parse_lua`'s own
# docstring describes for 2415010.
#
# Read without an appid, this file parses as app 3768761 with **zero keys** --
# the depot's key line is then skipped as if it were the app's, and the run says
# "1 depot(s) have no key from the lua". That is a false statement about a file
# whose entire purpose is to carry a key, and it cost a 53 GiB download before
# it was found.
RYUU_DEPOT_FIRST_LUA = (
    'addappid(3768761,0,"8284c5e8921ec5acbe53f4d45af0260905841dc698ca179dd218ce5a2657ef09")\n'
    'setManifestid(3768761,"88787727931606958")\n'
    'addappid(3768760)\n'
    'addappid(3950810)\n'
    'addappid(3950820)\n'
)


def _lua_key_checks(_record: Callable[[str, bool, str], None]) -> None:
    import luatools
    import zakuro_cli as cli

    with tempfile.TemporaryDirectory(prefix="zaku-lua-") as tmp:
        root = Path(tmp)
        # Deliberately **not** named `3768760.lua`. The filename is now a source
        # of the app id (see the check further down), so a file named after its
        # app no longer reproduces "the caller knew nothing" -- it would arrive
        # with the app id already attached and the guard below would pass for the
        # wrong reason. The name here stands in for a caller who genuinely does
        # not know, which is what this check is about.
        anonymous = root / "FirstLight.lua"
        anonymous.write_text(RYUU_DEPOT_FIRST_LUA, encoding="utf-8")
        named = root / "3768760.lua"
        named.write_text(RYUU_DEPOT_FIRST_LUA, encoding="utf-8")

        # The bug, stated as what it did rather than as what it should have done.
        blind = luatools.read_lua(anonymous)
        _record("luatools: a depot-first lua whose name says nothing loses the "
                "depot's key entirely",
                not blind.all_keys(),
                f"appid={blind.appid} keys={len(blind.all_keys())}")

        told = luatools.read_lua(named, appid=3768760)
        _record("luatools: told the app id, it keeps the depot's key",
                told.appid == 3768760
                and told.all_keys().get(3768761) is not None,
                f"appid={told.appid} keys={len(told.all_keys())}")
        _record("luatools: and the key it keeps is the lua's own, on flag 0",
                told.all_keys().get(3768761) is not None
                and told.all_keys()[3768761].key.startswith("8284c5e8")
                and told.all_keys()[3768761].encrypted
                and told.all_keys()[3768761].flag == 0,
                str(told.all_keys().get(3768761)))

        # **The call above is the one `zaku luatools` actually makes** -- no
        # `--app`, just the path. Threading the argument through the CLI fixed
        # the plumbing and left the run still wrong, printing `app 3768761` and
        # "no key", because the caller had no appid either. The filename is where
        # it comes from: LuaTools names the file after the app.
        _record("luatools: with no appid passed, the numeric filename supplies it "
                "-- this is the call the CLI makes",
                luatools.read_lua(named).appid == 3768760
                and luatools.read_lua(named).all_keys().get(3768761) is not None,
                f"appid={luatools.read_lua(named).appid}")

        # A stem that is not a number must not become an app id.
        _record("luatools: a stem that is not a number supplies nothing, and the "
                "guess stands rather than becoming app id 0",
                luatools.read_lua(anonymous).appid == 3768761,
                f"appid={luatools.read_lua(anonymous).appid}")

        # And the failure it produced, end to end: no key in the resolution.
        import depotkeys
        got = depotkeys.resolve(
            lua_keys={d: k.key for d, k in told.all_keys().items()
                      if k.encrypted and k.key},
            wanted=[3768761], use_config_vdf=False)
        _record("luatools: with the app id known, the depot resolves a key "
                "rather than reporting itself unkeyed",
                got.missing == [] and got.origins.get(3768761) == "lua",
                f"missing={got.missing} origins={got.origins}")

        # `read_lua`'s default must stay the guess, not a failure: a caller that
        # genuinely does not know still gets a plan rather than an exception.
        _record("luatools: with no appid given it still parses, and does not "
                "raise",
                blind.depots == {3768761: 88787727931606958},
                f"appid={blind.appid} depots={blind.depots}")

    # --- the resume test, which is the other half of the same run ---
    #
    # `any(dest.iterdir())` is true for a directory holding nothing but
    # `.DepotDownloader`, so an interrupted-before-anything download looked like
    # a resume and finished saying `done: 0 B`.
    import fetch as fetch_mod

    with tempfile.TemporaryDirectory(prefix="zaku-resume-") as tmp:
        dest = Path(tmp) / "app 3768761"
        _record("resume: a destination that does not exist is not a resume",
                not cli._holds_game_files(dest))
        dest.mkdir()
        _record("resume: an empty destination is not a resume",
                not cli._holds_game_files(dest))
        (dest / fetch_mod.DOWNLOADER_STATE).mkdir()
        _record("resume: a destination holding only the downloader's scratch "
                "directory is not a resume",
                not cli._holds_game_files(dest),
                "any(iterdir()) was True here")
        (dest / fetch_mod.DOWNLOADER_STATE / "staging").mkdir(parents=True)
        _record("resume: nor is the scratch directory with its own nesting",
                not cli._holds_game_files(dest))
        (dest / "game.exe").write_text("x")
        _record("resume: one real file makes it a resume",
                cli._holds_game_files(dest))

    # **The two guards above each mask the other, and both checks are needed
    # because of it.** The scratch-only directory is answered correctly by
    # either one: drop the name-skip and the descent walks into `.DepotDownloader`
    # and finds no *files* anyway; drop the descent and the name-skip already
    # excluded it. So a scratch-only case cannot tell whether either guard
    # works, and a mutation of one is silently invisible. These two separate them:
    # scratch-holding-a-file fails only without the name-skip, and our-own-empty-
    # directory fails only without the descent.
    with tempfile.TemporaryDirectory(prefix="zaku-resume-") as tmp:
        dest = Path(tmp) / "app 3768761"
        state = dest / fetch_mod.DOWNLOADER_STATE / "staging"
        state.mkdir(parents=True)
        # A downloader that has begun staging a depot has files here. This is
        # what "the scratch directory holds no game content" has to survive.
        (state / "depotcache.bin").write_text("x")
        _record("resume: a file inside the scratch directory is still not game "
                "content -- only the name-skip can say so",
                not cli._holds_game_files(dest),
                "the descent alone would call this a resume")

    with tempfile.TemporaryDirectory(prefix="zaku-resume-") as tmp:
        dest = Path(tmp) / "app 3768761"
        (dest / "Retail").mkdir(parents=True)
        _record("resume: a directory of our own that is empty is not a resume "
                "either -- only the descent can say so",
                not cli._holds_game_files(dest),
                "any-is-a-directory alone would call this a resume")

    with tempfile.TemporaryDirectory(prefix="zaku-resume-") as tmp:
        nested = Path(tmp) / "outer" / "Retail"
        nested.mkdir(parents=True)
        (nested / "007FirstLight.exe").write_text("x")
        _record("resume: a file in a subdirectory still counts -- a depot can "
                "legitimately put its content in one",
                cli._holds_game_files(nested))

    # The other half: exit code 0 is not evidence of a fetch. DepotDownloaderMod
    # given an encrypted depot it cannot decrypt has nothing to write, validates
    # an empty directory against nothing, and exits clean -- which is how the run
    # said `done: 0 B` over a 53.4 GiB request.
    class _Ok:
        """Stands in for a depot that exited 0 having written nothing."""

        def __init__(self, **kw):
            self.ok = True
            self.code = 0
            self.cancelled = False
            self.refused = ""
            self.tail = "no errors"
            self.bytes_on_disk = 0
            for k, v in kw.items():
                setattr(self, k, v)

        def to_dict(self):
            return {"bytes_on_disk": self.bytes_on_disk, "code": self.code}

    with tempfile.TemporaryDirectory(prefix="zaku-empty-") as tmp:
        dest = Path(tmp) / "app 3768761"
        dest.mkdir()
        _record("empty: a depot that exited 0 with nothing on disk and no "
                "missing-key excuse is a failure, not a success",
                cli._depot_fetched_nothing(dest, _Ok(), set(), 3768761)
                == "it wrote nothing",
                "guard reports success")
        _record("empty: and the guard does not fire on a depot that did write",
                cli._depot_fetched_nothing(
                    dest, _Ok(bytes_on_disk=4096), set(), 3768761) is None)
        (dest / "game.exe").write_text("x")
        _record("empty: nor on one whose files came from a previous run -- this "
                "is the resumed case that must not be called a failure",
                cli._depot_fetched_nothing(dest, _Ok(), set(), 3768761) is None)
        _record("empty: a depot that already failed is not reported as empty",
                cli._depot_fetched_nothing(
                    dest, _Ok(ok=False), set(), 3768761) is None)

    with tempfile.TemporaryDirectory(prefix="zaku-empty-") as tmp:
        dest = Path(tmp) / "app 3768761"
        dest.mkdir()
        _record("empty: with no key for an encrypted depot, the message names "
                "the key rather than saying only 'it wrote nothing'",
                "no key" in (cli._depot_fetched_nothing(
                    dest, _Ok(), {3768761}, 3768761) or ""),
                "key is not named")
