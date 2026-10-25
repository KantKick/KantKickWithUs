"""What a Steam app is made of: its depots, branches, and manifests.

This is the layer that answers the question everything downstream depends on --
"which depot ids, on which branch, at which manifest" -- because a manifest id
is the only thing that identifies one immutable build of one depot. SteamCMD
downloads "the current version"; DepotDownloader downloads a specific manifest.
Both are asked for by numbers, and neither will tell you the numbers, so they
come from app metadata.

Three sources, in the order they are trusted:

1. **`steamcmd +app_info_print`** (`discover_via_app_info_print`). The
   authoritative answer, from Valve's own servers, and the only one that lists
   branches. Its one weakness is that it needs a working steamcmd and a login,
   including the anonymous one.
2. **A Steam install's `appmanifest_<appid>.acf`** (`parse_appmanifest`). Says
   what is *installed*, which is not the same thing as what exists -- it is
   worth having and it cannot be asked "what are the latest manifests", so it
   is a cross-check and a starting point, never the answer.
3. **Nothing else.** `appcache/appinfo.vdf` is binary KeyValues, and
   `vdf.loads_binary` can read it — this module still does not, which is now a
   decision about that file rather than about the format. `app_info_print`
   covers the same ground in text, and authenticated; the only thing wanted from
   the local cache is the app list, which Steam also writes in plain text. See
   `depotkeys` for the one place a binary KeyValues file *is* read.

The distinction the whole module turns on: **a depot is a container, a branch
is a line of builds, a manifest is one build.** Nearly every confusing answer
in this area is a manifest id read as a depot id, so `Depot` keeps all three
apart and `plan_lines()` refuses to emit a `-manifest` without the branch it
belongs to.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable

import vdf

# The default branch, when a depot lists manifests and says nothing about
# which branch they are under. Valve's own client treats `public` as the
# default and so does every downloader.
DEFAULT_BRANCH = "public"

# Depot ids below this are not real depots. Steam numbers the game's own depots
# from the app id upwards and reserves the low numbers for platform runtimes --
# 1 is the Steam client itself, 2 the Linux runtime, and so on. Every app also
# has a depot whose id equals the app id holding shared config.
FIRST_APP_DEPOT = 1000

# `app_info_print` splits its depots into a few named sub-blocks, and only one
# of them is the game's own content:
#
#   "depots" { "999" { "manifests" {...} } }   <- config, language, encrypted
#   "depots" { "1000" { "manifests" {...} } }  <- actual game content
#
# The split is `SharedDepots` = anything under 1000, `ContentDepots` = the rest.
# Downloading a content depot without naming it is the easy mistake; downloading
# *all* of them including the Steam client runtime is the expensive one, so both
# are classified here and the caller decides.
CONFIG_DEPOT_MAX = FIRST_APP_DEPOT - 1

# Steam's own runtimes, which are referenced by every app and are not part of any
# of them. Depot 1 is the client itself, 2 the Linux runtime, and the rest of the
# low block is shared platform content. Naming them means a plan that includes
# them says so, rather than listing a 300 MB "depot" with no explanation.
RUNTIME_DEPOTS = frozenset({1, 2, 3, 4, 5, 6})

# `oslist` is a platform list, and Steam writes it three ways in the wild:
# comma-separated (`windows,linux`), space- or plus-separated
# (`win64 linux32 + macos`), and with legacy spellings (`OSX`, `win`, `win64`).
# An exact-member test against the raw string sees one token for the first
# spelling and no platform at all for the other two -- so `windows,osx` on a
# macOS target answered "no", and a macOS depot could be planned into a Windows
# download. Fold first, then compare.
_OSLIST_ALIASES = {
    "windows": "windows", "win": "windows", "win32": "windows",
    "win64": "windows",
    "linux": "linux", "linux32": "linux", "linux64": "linux",
    "macos": "macos", "macosx": "macos", "osx": "macos", "mac": "macos",
    "mac64": "macos",
}


def normalize_oslist(value: str) -> str:
    """`windows,linux` -- aliases folded, first-seen order kept, junk dropped.

    `steamos` is not a real oslist value (Steam spells the platform `linux`), so
    it is dropped rather than mapped. An unknown token is not evidence of a
    platform, and inventing one here is how a depot for the wrong OS gets kept.
    """
    tokens: list[str] = []
    for chunk in (value or "").lower().replace("+", " ").split(","):
        tokens.extend(chunk.split())
    folded: list[str] = []
    for token in tokens:
        canonical = _OSLIST_ALIASES.get(token)
        if canonical and canonical not in folded:
            folded.append(canonical)
    return ",".join(folded)

# Depot names that mean "this is a language pack". Checked against the name only,
# because that is the whole of the signal app info gives -- and a name that says
# nothing leaves the depot classified `unknown`, which is the safe direction.
_LANGUAGE_WORDS = (
    "language", "languages", "lang", "localization", "localisation",
    "english", "french", "german", "spanish", "italian", "portuguese",
    "russian", "polish", "japanese", "korean", "chinese", "dutch", "swedish",
    "norwegian", "danish", "finnish", "czech", "hungarian", "turkish",
    "arabic", "brazilian", "latam", "latino", "schinese", "tchinese",
)


@dataclass
class Depot:
    """One depot on one branch at one manifest.

    `depot_id` and `manifest_id` are different numbers about different things
    and are kept apart everywhere. `branch` is not decoration: manifest `0` on
    `public` and manifest `0` on `beta` are unrelated builds.
    """

    depot_id: int
    manifest_id: int = 0
    branch: str = DEFAULT_BRANCH
    # Which manifest slot this is within its branch. Steam numbers the manifests
    # under a branch from 0 upwards and the higher number is the newer build, so
    # this is what makes "the current manifest" answerable at all. Without it a
    # depot with three public builds is three equally-candidate answers and the
    # code picks whichever came first in the dump -- which is the *oldest*.
    index: int = 0
    name: str = ""
    maxsize: int = 0
    oslist: str = ""
    # `config/osarch`. "64" on the 64-bit depot of a title that ships both
    # architectures, empty on everything that does not say so. Without it zaku
    # could pass `--osarch` through to DepotDownloaderMod but could not say which
    # depot that flag was going to pick -- see `PORTING.md` §6.
    osarch: str = ""
    # `config/language` on a language pack. `role` used to infer this from the
    # depot's *name* alone, which reads "English Language" correctly and reads a
    # pack whose name says nothing as content.
    language: str = ""
    encrypted: bool = False
    language_source: str = ""
    #: Set by `parse_depots`: every manifest this app has is numbered below
    #: `FIRST_APP_DEPOT`. True of a handful of old Valve titles and of nothing
    #: current -- see `role`. It is a fact about the app rather than about one
    #: depot, which is why it is carried here instead of recomputed per caller.
    content_below_threshold: bool = False

    @property
    def is_content(self) -> bool:
        """Is this one of the game's own depots rather than shared config?

        The number decides, with the one exception the app itself declares: a
        title whose every depot is numbered below the threshold keeps its
        content there, and `parse_depots` marks that on each depot it builds.
        Steam's own runtimes stay excluded whatever the app does.
        """
        if self.depot_id in RUNTIME_DEPOTS:
            return False
        return (self.depot_id >= FIRST_APP_DEPOT
                or self.content_below_threshold)

    @property
    def role(self) -> str:
        """What this depot is *for*, as far as app info allows it to be known.

        The distinction that matters in practice is content versus language, and
        DepotDownloaderMod's own documentation is blunt about getting it wrong:
        "If you're using -dir, make sure not to mix OS depots and language
        depots." Pulling every depot of a large title because none of them said
        what they were is a hundred gigabytes and an hour, and the fix is a column
        here rather than a trip to a website's depots tab.

        `unknown` is a real answer and is returned whenever the evidence is not
        there. App info frequently omits `oslist` entirely, and the depot's name is
        the only other signal -- so a depot that says nothing is left visible and
        unexplained rather than guessed into content and downloaded without being
        asked. Guessing here is exactly what makes a download 40x larger than
        intended.

        `dlc` is deliberately absent from this list. Whether a depot is DLC lives
        in the *local* `appmanifest_*.acf` as `dlcappid` and is not in app info at
        all; `harvest` reports that split from what is actually on disk.

        **A low id is shared config unless the whole app is numbered there.**
        Steam numbers a game's own depots from 1000 upwards, and a few old titles
        predate the convention: Portal's content is 402/403/404 and Half-Life 2's
        is 221-234. The number alone called every one of those config, so a
        default run selected no content depot at all and reported success. The
        exception is the app's own claim (`content_below_threshold`), not a lower
        threshold, and it is only set when *nothing* the app manifests is
        numbered above the block.
        """
        if self.depot_id in RUNTIME_DEPOTS:
            return "runtime"
        if self.language or _looks_like_language(self.name):
            return "language"
        if self.depot_id < FIRST_APP_DEPOT:
            return "content" if self.content_below_threshold else "config"
        return "content" if (self.oslist or self.name) else "unknown"

    @property
    def is_language(self) -> bool:
        return self.role == "language"

    @property
    def is_linux(self) -> bool:
        """Does this depot declare Linux support?

        Steam stopped declaring `oslist` on most app info a few years ago, so an
        empty answer means "not stated", not "Windows only" -- hence
        `oslist_unknown` rather than a bool that lies.

        The raw string is normalised first: `win64 linux32 + macos` is one field
        holding three platforms, and an exact-member test saw none of them.
        """
        return "linux" in normalize_oslist(self.oslist).split(",")

    @property
    def oslist_unknown(self) -> bool:
        return not self.oslist.strip()

    def known(self) -> bool:
        """Is this depot fetchable as it stands?

        A depot with no manifest is a config or runtime depot this app merely
        references, or a branch with no public build. Either way there is
        nothing to ask the CDN for, and passing it on produces a confusing
        error from the downloader rather than a clear skip here.
        """
        return self.manifest_id > 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "depot": self.depot_id,
            "manifest": self.manifest_id,
            "branch": self.branch,
            "index": self.index,
            "name": self.name,
            "maxsize": self.maxsize,
            "oslist": self.oslist,
            "osarch": self.osarch,
            "language": self.language,
            "content": self.is_content,
            "known": self.known(),
        }


@dataclass
class AppInfo:
    """An app and the depots under it."""

    appid: int = 0
    name: str = ""
    type: str = ""
    installdir: str = ""
    branches: list[str] = field(default_factory=list)
    depots: list[Depot] = field(default_factory=list)
    buildid: int = 0
    source: str = ""

    def _latest(self, branch: str | None = None) -> list[Depot]:
        """One Depot per depot id: the highest manifest index on that branch.

        Delegates to `latest_per_depot`, which is the same rule the download plan
        uses. Kept as a method only because `AppInfo` is the natural place to ask
        the question.
        """
        return latest_per_depot(self.depots, branch)

    def content_depots(self, branch: str | None = None) -> list[Depot]:
        return [d for d in self._latest(branch) if d.is_content and d.known()]

    def shared_depots(self, branch: str | None = None) -> list[Depot]:
        return [d for d in self._latest(branch) if not d.is_content and d.known()]

    def manifests_on(self, branch: str | None = None) -> list[Depot]:
        """Every manifest this branch has ever had, oldest first.

        The archival view. `content_depots` is what you download; this is what
        you keep, because the old manifests stop being listed the moment Valve
        ships a new one and a build that has fallen off `public` is only
        reachable by an id somebody wrote down earlier.
        """
        rows = [d for d in self.depots if d.known()]
        if branch:
            rows = [d for d in rows if d.branch == branch]
        return sorted(rows, key=lambda d: (d.branch, d.depot_id, d.index))

    def manifest_for(self, depot_id: int, branch: str = DEFAULT_BRANCH) -> int:
        """The current manifest for one depot, or 0.

        The *highest* index, not the first found. Every depot that has shipped
        more than once carries several manifests and the later one is the
        current build; taking the first would answer with the previous version
        and download it without saying so.
        """
        best: Depot | None = None
        for depot in self.depots:
            if depot.depot_id != depot_id or depot.branch != branch:
                continue
            if best is None or depot.index > best.index:
                best = depot
        return best.manifest_id if best else 0

    def total_size(self, branch: str | None = None) -> int:
        """Every depot's `maxsize`, added up.

        `maxsize` is the uncompressed download size for that depot, so this is
        the number to check free disk against before starting. It is an
        over-estimate of the compressed download, which is the safe direction.
        """
        return sum(d.maxsize for d in self.content_depots(branch))

    def to_dict(self) -> dict[str, Any]:
        return {
            "appid": self.appid,
            "name": self.name,
            "type": self.type,
            "installdir": self.installdir,
            "branches": list(self.branches),
            "buildid": self.buildid,
            "source": self.source,
            "depots": [d.to_dict() for d in sorted(
                self.depots, key=lambda d: (d.branch, d.depot_id))],
        }


# --------------------------------------------------------------- app_info_print

def _looks_like_language(name: str) -> bool:
    """Does a depot name say it is a language pack?

    Word-boundary matched, not a substring: "Slovak" and "Swedlish" aside, the
    reason this is a list and not a pattern is that substring matching classifies
    a depot called "English Language Audio" correctly and one called "Changes"
    correctly too, but a game called "Interpreter" would not be a depot name and
    a depot called "Metal" would be matched by a bare "meta". The list is
    exhaustive rather than clever, because a wrong classification here is a wrong
    download rather than a wrong word.
    """
    low = str(name or "").lower()
    return any(word in low for word in _LANGUAGE_WORDS)


def parse_app_info_print(text: str, appid: int = 0) -> AppInfo | None:
    """Read the output of `steamcmd +app_info_print <appid>`.

    The output is one or more sibling blocks headed by a bare `AppID <id> "<name>"`
    before the opening brace. `vdf.loads` reads that as an ordinary key and
    throws the identity away, so `loads_blocks` is used instead -- and its block
    names keep the app id, which is how a multi-app dump gets split.

    A dump can be a refusal as easily as an answer: steamcmd answers
    "No app info for AppID <n>" and still exits 0, and an unrecognised app
    produces an empty `{}`. Both come back as None so the caller can tell "no
    such app" from "here is your app", which matter differently.

    Text that is not KeyValues at all -- which is what a refusal is -- is caught
    here rather than raised. This function's whole job is "give me an app or
    nothing", its input is whatever steamcmd printed, and a parser that can only
    answer when handed exactly the shape it expects is a parser that turns a
    routine "that app does not exist" into a traceback.
    """
    try:
        blocks = vdf.loads_blocks(text)
    except vdf.VdfError:
        return None
    if not blocks:
        return None

    chosen_key = ""
    body: dict[str, Any] = {}
    for key, value in blocks.items():
        if not isinstance(value, dict) or not value:
            continue
        # Prefer a block whose header named an app, and prefer the requested one.
        # Without this a dump of five apps hands back the first block's config
        # for all of them, which is the wrong app's depots rather than an error.
        if appid and key.startswith(f"AppID {appid} "):
            chosen_key, body = key, value
            break
        if not chosen_key and key.startswith("AppID "):
            chosen_key, body = key, value

    if not body:
        return None

    info = AppInfo(
        appid=appid or _appid_from_header(chosen_key),
        name=_first_str(vdf.get(body, "common", "name")),
        type=_first_str(vdf.get(body, "common", "type")),
        installdir=_first_str(vdf.get(body, "config", "installdir")),
        buildid=(vdf.as_int(vdf.get(body, "common", "buildid"))
                 or _branch_buildid(vdf.get(body, "depots"))),
        source="app_info_print",
    )
    info.depots = parse_depots(vdf.get(body, "depots"), info.appid)
    info.branches = discover_branches(vdf.get(body, "depots"))
    return info


def _branch_buildid(depots: Any) -> int:
    """The shipping build id, from where current app info keeps it.

    `common/buildid` exists on old dumps and on the store API; a live app info
    carries it **per branch**, under `depots/branches/<branch>/buildid`. Measured
    on app 480, 2026-10-24: `common` has no `buildid` at all and
    `depots/branches/public/buildid` is 3538192, so `AppInfo.buildid` was 0 for
    every app that was not old enough to still have the common one.

    `public` is the answer to "which build is shipping" and is tried first; any
    other branch is better than zero, because a number from the wrong branch is
    visibly wrong while 0 reads as "no build id".
    """
    branches = vdf.as_dict(vdf.get(depots, "branches"))
    for branch in (DEFAULT_BRANCH, "public", *branches):
        build = vdf.as_int(vdf.get(branches, branch, "buildid"))
        if build > 0:
            return build
    return 0


def _appid_from_header(header: str) -> int:
    """Pull the number out of `AppID 1145360 "Dota 2"`."""
    parts = header.split()
    if len(parts) >= 2 and parts[0].upper() == "APPID":
        return vdf.as_int(parts[1])
    return 0


def _first_str(value: Any) -> str:
    """A KeyValues value that may be duplicated across several blocks.

    `+app_info_print` prints an app once per architecture region on some Steam
    versions, and the `common/name` keys then hold identical strings, so the
    last one is fine. Only the first is taken, so a later block's shorter
    spelling cannot rename the app.
    """
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return value[0] if value else ""
    return ""


def discover_branches(depots: Any) -> list[str]:
    """Every branch name any depot under this app declares.

    Collected across all depots rather than from one, because the branch a
    depot's manifests live under is not the app's only branch: a game with a
    `public` and a `beta` often lists `beta` on one depot and `public` on
    another. Reading branches off a single depot loses half the answer.

    Filtered through the same `_is_branch` test `parse_depots` uses, and that
    matters: `manifests` carries sibling settings of its own -- `timeupdated`,
    `allow_eula`, `password` -- and without the filter `zaku info` lists
    `allow_eula` as a branch it could fetch, and offers to download it.

    `public` is always included, even when no depot mentions it, because that is
    the branch Steam itself defaults to and a depots block whose only manifests
    are unlabeled means exactly that.
    """
    found: list[str] = []
    for branch_name in _manifest_branches(depots):
        if branch_name not in found:
            found.append(branch_name)
    if DEFAULT_BRANCH not in found:
        found.insert(0, DEFAULT_BRANCH)
    return found


def _manifest_branches(depots: Any) -> Iterable[str]:
    for depot in vdf.as_dict(depots).values():
        for key, value in vdf.as_dict(vdf.get(depot, "manifests")).items():
            if is_branch(value):
                yield key


def _content_below_threshold(depots: Any, appid: int) -> bool:
    """Does this app number its own content below the shared block?

    Steam numbers a game's own depots from 1000 upwards, keeping the block below
    it for the client, the runtimes, shared config and language packs. A handful
    of old Valve titles predate the convention -- Portal's depots are 401-410 and
    Half-Life 2's are 221-234 -- so a rule keyed on the number alone classifies
    the entire game as config, selects nothing, and reports success.

    **The test is the app's own numbering, not a lower threshold.** A single
    manifest-bearing depot above the block -- which is every modern app, and the
    app's own shared-config depot in particular -- leaves this False and the
    threshold exactly as it was. The app id has to be below the block as well:
    a current app that happens to manifest only a low shared depot is not an old
    title with its content down there, it is an app with no content, and calling
    that depot content would download config for a game that has none here.
    """
    if not 0 < appid < FIRST_APP_DEPOT:
        return False
    numbered = [vdf.as_int(key) for key, body in vdf.as_dict(depots).items()
                if vdf.as_dict(vdf.get(body, "manifests"))]
    return bool(numbered) and all(0 < d < FIRST_APP_DEPOT for d in numbered)


def parse_depots(depots: Any, appid: int = 0) -> list[Depot]:
    """Every (depot, branch, manifest) triple under a `depots` block.

    A depot's manifests are nested one level deeper than they first look:

        "depots" { "1001" { "manifests" { "public" { "12345" "67890" } } } }

    ...and `manifests` also carries sibling keys of its own -- `timeupdated`,
    `allow_eula`, and per-platform blocks -- which are *not* branches. They are
    skipped by requiring the candidate branch to be a nested dict, and by
    checking that the entries under it look like manifests.

    The `oslist` for a depot lives in the sibling `depots/<id>/` block only on
    older dumps; newer ones drop it. Both are tried and a miss is recorded as
    unknown rather than invented (see `Depot.oslist_unknown`). `osarch` and
    `language` live in the same `config` block, and neither has ever been written
    at the depot's top level, so they are read the same way -- top level first,
    for a dump old enough to disagree.

    `appid` is only used for `_content_below_threshold`, which decides whether a
    low depot id is this app's content or its shared config.
    """
    out: list[Depot] = []
    content_below = _content_below_threshold(depots, appid)
    for depot_key, depot_body in vdf.as_dict(depots).items():
        depot_id = vdf.as_int(depot_key)
        if depot_id <= 0:
            continue
        body = vdf.as_dict(depot_body)
        if not body:
            continue
        name = _first_str(body.get("name"))
        maxsize = vdf.as_int(body.get("maxsize"))
        # Two homes, and the second is the one that is populated. Older dumps put
        # `oslist` on the depot itself; current ones put it under the depot's
        # `config` block -- measured on app 480's live PICS answer, 2026-10-24,
        # where the shared depot 229006 carries `config/oslist "windows"` and
        # nothing at the top level. Reading only the top level is why every depot
        # came back with an unknown platform, which `Depot.role` and
        # `plan.os_matches` then had to guess around.
        oslist = (_first_str(body.get("oslist"))
                  or _first_str(vdf.get(body, "config", "oslist")))
        # `config/osarch` is "64" or "32" and is absent on a title that ships one
        # architecture, which is not the same as "32" -- an empty answer means
        # not stated, exactly as it does for `oslist`.
        osarch = (_first_str(body.get("osarch"))
                  or _first_str(vdf.get(body, "config", "osarch")))
        # A language pack's `config/language` is the language's name; a content
        # depot's is the empty string, which is why empty has to mean "not a
        # language pack" rather than "English".
        language = (_first_str(body.get("language"))
                    or _first_str(vdf.get(body, "config", "language")))
        manifests = vdf.as_dict(body.get("manifests"))
        if not manifests:
            continue
        for branch, entries in manifests.items():
            if not is_branch(entries):
                continue
            # Modern app info *names* the manifest fields instead of numbering
            # them:
            #
            #     "public" { "gid" "3183..." "size" "1906055" "download" "797632" }
            #
            # Read as counters, that shape yields three depots per branch, two of
            # them carrying a size and a download count as if they were manifest
            # ids -- measured against app 480's live app info on 2026-10-24, which
            # came back as six depots where there are two. A plan built from that
            # asks DepotDownloader for manifest 797632 and is answered with
            # silence, so this is the branch that matters for anything current;
            # the counter form below stays, because older dumps still use it.
            gid = vdf.as_int(entries.get("gid")) if isinstance(entries, dict) else 0
            if gid > 0:
                out.append(Depot(
                    depot_id=depot_id,
                    manifest_id=gid,
                    branch=branch or DEFAULT_BRANCH,
                    index=0,
                    name=name,
                    # The named form carries the size with the manifest; the
                    # depot-level `maxsize` only exists on the older dumps.
                    maxsize=vdf.as_int(entries.get("size")) or maxsize,
                    oslist=oslist,
                    osarch=osarch,
                    language=language,
                    content_below_threshold=content_below,
                ))
                continue
            for manifest_key, value in entries.items():
                manifest_id = _manifest_of(manifest_key, value)
                if manifest_id <= 0:
                    continue
                out.append(Depot(
                    depot_id=depot_id,
                    manifest_id=manifest_id,
                    branch=branch or DEFAULT_BRANCH,
                    index=vdf.as_int(manifest_key, 0),
                    name=name,
                    maxsize=maxsize,
                    oslist=oslist,
                    osarch=osarch,
                    language=language,
                    content_below_threshold=content_below,
                ))
    return out


def is_branch(value: Any) -> bool:
    """Is this a branch's manifest map, or one of `manifests`' own settings?

    A depot's manifests sit one level deeper than they look:

        "depots" { "1001" { "manifests" { "public" { "0" "12345" } } } }

    ...and `manifests` also carries flat settings of its own alongside the
    per-branch blocks: `timeupdated`, `allow_eula`, and occasionally `password`.
    Those are strings. A branch is a dict whose entries are manifest numbers.

    Getting this wrong is not cosmetic. Treating `allow_eula` as a branch means
    `zaku info` advertises a branch called `allow_eula`, and asking for it
    produces a download of manifest 0 -- which every tool answers with silence.
    So the test is structural (is it a dict?) *and* semantic (does it hold a
    usable manifest?), never one alone: a `password` block is a dict too.
    """
    if not isinstance(value, dict):
        return False
    return any(_manifest_of(key, item) > 0 for key, item in value.items())


def _manifest_of(key: Any, value: Any) -> int:
    """The manifest id for one branch's entry.

    The key is an incrementing counter (`"0"`, `"1"`) and the value is the
    manifest id -- so the *key* is never the manifest. Reading it as one is how
    a download ends up asked for manifest 0, which every tool answers with
    silence. There is also a form where the key is a GCD id and the value is
    still the manifest, and one where the value is itself a nested block with
    `"manifest"` in it; both are handled so an odd dump degrades to "no
    manifests" rather than to manifest 1.
    """
    if isinstance(value, dict):
        return vdf.as_int(value.get("manifest"))
    if vdf.as_int(value) > 0:
        return vdf.as_int(value)
    return 0


# ----------------------------------------------------------------- appmanifest

@dataclass
class DepotEntry:
    """One installed depot, as the manifest records it.

    `size` and `dlcappid` are both worth keeping and both are the reason this is a
    class rather than a `depot -> manifest` dict.

    `dlcappid` marks a depot belonging to downloadable content rather than to the
    base game. Fallout: New Vegas's own manifest lists seventeen depots and
    eleven of them are DLC -- Dead Money, Lonesome Road, and so on. A re-download
    that treats all seventeen as the base game pulls every expansion the account
    has ever bought, which is not what "fetch this game" means and not obvious
    from the depot ids.
    """

    depot_id: int = 0
    manifest_id: int = 0
    size: int = 0
    # Set on DLC depots. The value is the depot's own id, not a separate DLC
    # appid -- so its *presence* is the signal, not what it holds. Fallout: New
    # Vegas is the case that settles it: fourteen depots, and the eleven that
    # belong to Dead Money, Lonesome Road and the rest each carry
    # `dlcappid` equal to their own depot id. A parser that treated "differs from
    # the depot id" as the test for DLC therefore classified every one of them
    # as base game and reported 17 base depots where there are 6.
    dlcappid: int = 0

    @property
    def is_dlc(self) -> bool:
        return self.dlcappid > 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "depot": self.depot_id,
            "manifest": self.manifest_id,
            "size": self.size,
            "dlcappid": self.dlcappid,
            "dlc": self.is_dlc,
        }


@dataclass
class InstalledApp:
    """What a Steam install says it has.

    Read from `steamapps/appmanifest_<appid>.acf`. This is a statement about
    the past -- which manifests were installed, and when -- so it is never the
    source for "what is the latest manifest". It is the source for three other
    things, though: what app a folder holds, what is already on disk so a
    download can be skipped, and what build a redownload is trying to replace.

    `depots` is the depot -> manifest map. `depot_details` is the same thing with
    the size and the DLC flag attached; both are kept because most callers want
    only the map and a dict of dataclasses is a nuisance for that.
    """

    appid: int = 0
    name: str = ""
    installdir: str = ""
    state_flags: int = 0
    buildid: int = 0
    size_on_disk: int = 0
    last_updated: int = 0
    last_played: int = 0
    depots: dict[int, int] = field(default_factory=dict)
    depot_details: dict[int, DepotEntry] = field(default_factory=dict)
    # depot id -> the app that owns it. Recorded but not resolved: knowing a depot
    # is shared with app 228980 is a hint, and resolving that app's name needs a
    # store lookup this function deliberately does not make.
    shared_depots: dict[int, int] = field(default_factory=dict)
    source: str = ""
    # Whether the *body* was understood, as opposed to the appid being rescued
    # from the filename. False with a nonzero appid is the dangerous combination:
    # the caller has an entry, it lists, and every field in it is zero because
    # the parse silently produced nothing. Anything downstream that trusts
    # `name` or `depots` has to be able to tell that from a real, empty app.
    body_read: bool = True

    # `StateFlags` is a bitfield. 1024 is `UserConfig` and 2048 is
    # `UpdateRunning`; their absence with 4 (`Installed`) present is what "fully
    # installed" means to a human reading the file. This is used for reporting
    # only -- a download does not refuse a title Steam thinks is mid-update.
    INSTALLED = 4
    UPDATE_RUNNING = 2048

    @property
    def fully_installed(self) -> bool:
        flags = self.state_flags
        if not flags:
            return False
        return bool(flags & self.INSTALLED) and not (flags & self.UPDATE_RUNNING)

    @property
    def dlc_depots(self) -> list[int]:
        """Depot ids belonging to downloadable content, not the base game."""
        return sorted(d for d, e in self.depot_details.items() if e.is_dlc)

    @property
    def base_depots(self) -> list[int]:
        return sorted(d for d, e in self.depot_details.items() if not e.is_dlc)

    def to_dict(self) -> dict[str, Any]:
        return {
            "appid": self.appid,
            "name": self.name,
            "installdir": self.installdir,
            "state_flags": self.state_flags,
            "buildid": self.buildid,
            "size_on_disk": self.size_on_disk,
            "last_updated": self.last_updated,
            "last_played": self.last_played,
            "depots": {str(k): v for k, v in sorted(self.depots.items())},
            "depot_details": {str(k): v.to_dict()
                              for k, v in sorted(self.depot_details.items())},
            "base_depots": self.base_depots,
            "dlc_depots": self.dlc_depots,
            "shared_depots": {str(k): v
                              for k, v in sorted(self.shared_depots.items())},
            "source": self.source,
            "fully_installed": self.fully_installed,
            "body_read": self.body_read,
        }


def parse_installed_depots(state: dict[str, Any]) -> dict[int, DepotEntry]:
    """Read an `InstalledDepots` block in either of the two shapes Steam writes.

    Named apart from `parse_depots`, which reads the *advertised* depots out of
    an app info dump. Two unrelated things that wanted the same name once, and
    the collision was silent: this one, defined later in the file, took over the
    calls in `parse_app_info_print` and every download came back with no depots
    at all -- while the app still had a name, so nothing looked broken.

        "InstalledDepots" { "1000" "6640953520957777328" }

    Nested, what current Steam actually writes -- found on a real library, and the
    reason this function exists:
        "InstalledDepots"
        {
            "72840"
            {
                "manifest"   "6228338984629967746"
                "size"       "132288070"
                "dlcappid"   "72840"
            }
        }

    Both are read, because both are in the wild and the format changed without
    notice. The nested one carries the depot size and the DLC flag, which the flat
    one does not -- so a parser that only understands flat reports a game with no
    depots at all when shown a real manifest, and there is nothing in the output
    that looks like an error.

    Unrecognised shapes yield nothing rather than a guess. A depot id whose value
    is a dict with no `manifest` key is not a depot; it is a future format, and
    reading the id as if it were a manifest would produce a download request for a
    number that means nothing.
    """
    out: dict[int, DepotEntry] = {}
    for key, value in vdf.as_dict(state.get("InstalledDepots")).items():
        depot_id = vdf.as_int(key)
        if depot_id <= 0:
            continue
        if isinstance(value, dict):
            manifest = vdf.as_int(value.get("manifest"))
            if manifest <= 0:
                continue
            out[depot_id] = DepotEntry(
                depot_id=depot_id,
                manifest_id=manifest,
                size=vdf.as_int(value.get("size")),
                dlcappid=vdf.as_int(value.get("dlcappid")),
            )
            continue
        manifest = vdf.as_int(value)
        if manifest > 0:
            out[depot_id] = DepotEntry(depot_id=depot_id, manifest_id=manifest)
    return out


def parse_shared_depots(state: dict[str, Any]) -> dict[int, int]:
    """The `SharedDepots` block: depot id -> the app that owns it.

    Recorded rather than acted on. A shared depot is one this app does not own
    uniquely, which matters when deciding whether a manifest id is this app's
    business at all -- but resolving the other app's name needs a store lookup, and
    this function deliberately makes none.
    """
    out: dict[int, int] = {}
    for key, value in vdf.as_dict(state.get("SharedDepots")).items():
        depot_id, owner = vdf.as_int(key), vdf.as_int(value)
        if depot_id > 0 and owner > 0:
            out[depot_id] = owner
    return out


def parse_appmanifest(text: str, source: str = "") -> InstalledApp:
    """Read one `appmanifest_*.acf`.

    The file is a KeyValues tree, so this is `vdf` plus the field names. The
    two shapes `InstalledDepots` comes in -- flat and nested -- are both handled
    by `parse_depots`, which is where the real format lives and the reason this
    function is not ten lines.

    Returns an entry with `body_read` False rather than raising when the text is
    not a manifest. `read_appmanifest` then fills in the appid from the filename,
    which is genuinely useful, but the flag is what stops a caller reporting a
    nameless, depot-less "installed app" as fact.
    """
    try:
        tree = vdf.loads(text)
    except vdf.VdfError:
        return InstalledApp(source=source, body_read=False)
    state = vdf.as_dict(tree.get("AppState") if isinstance(tree, dict) else {})
    if not state:
        # Some files are written with the AppState wrapper omitted, so a tree
        # with no wrapper is accepted -- but only if it actually looks like app
        # state. Accepting any non-empty tree as the state is what lets
        # "this is not keyvalues at all" come back as an installed app with an
        # id, a blank name and no depots, rather than as the failure it is.
        bare = tree if isinstance(tree, dict) else {}
        if _looks_like_app_state(bare):
            state = bare
        else:
            return InstalledApp(source=source, body_read=False)
    details = parse_installed_depots(state)
    return InstalledApp(
        appid=vdf.as_int(state.get("appid")),
        name=str(state.get("name") or ""),
        installdir=str(state.get("installdir") or ""),
        state_flags=vdf.as_int(state.get("StateFlags")),
        buildid=vdf.as_int(state.get("buildid")),
        size_on_disk=vdf.as_int(state.get("SizeOnDisk")),
        last_updated=vdf.as_int(state.get("LastUpdated")),
        last_played=vdf.as_int(state.get("LastPlayed")),
        depots={d: e.manifest_id for d, e in details.items()},
        depot_details=details,
        shared_depots=parse_shared_depots(state),
        source=source,
    )


def _looks_like_app_state(state: dict[str, Any]) -> bool:
    """Does this tree hold anything a manifest would hold?

    One recognised key is enough, and that is deliberately loose: a truncated
    manifest may have only `appid`, and demanding all of them would reject the
    file exactly when it is most worth reporting. What is being excluded is text
    that merely happened to parse -- prose, a settings file, a login error.
    """
    return any(key in state for key in (
        "appid", "installdir", "name", "StateFlags", "InstalledDepots",
        "buildid", "SizeOnDisk", "Universe", "LastUpdated", "LastPlayed",
    ))


def read_appmanifest(path: Any) -> InstalledApp:
    from pathlib import Path

    p = Path(path)
    try:
        text = p.read_text(encoding="utf-8", errors="ignore")
    except OSError as exc:
        raise OSError(f"cannot read {p}: {exc}") from exc
    app = parse_appmanifest(text, source=str(p))
    if not app.body_read:
        # The filename carries the app id even when the body does not, which
        # happens with a truncated file or one saved with an encoding this cannot
        # read -- and that is exactly when the id is most wanted. Rescuing it is
        # worth doing; reporting the rest of the entry as fact is not, so the
        # caller is handed `body_read = False` to check.
        tail = p.stem[len("appmanifest_"):]
        if tail.isdigit():
            app.appid = int(tail)
        app.source = f"{app.source} (name and depots unreadable)"
    elif not app.appid and p.stem.startswith("appmanifest_"):
        tail = p.stem[len("appmanifest_"):]
        if tail.isdigit():
            app.appid = int(tail)
    return app


# --------------------------------------------------------------------- planning

def safe_segment(name: str) -> str:
    """A folder name that is one plain path segment, or "" if it cannot be.

    `installdir` arrives from Steam's servers and goes straight into a path.
    A value containing a separator, a drive letter or `..` would write outside
    the download root -- the same traversal the sibling tool refuses when reading
    an archive, just arriving from a different direction.

    **Refused rather than rewritten.** An earlier version took the last path
    segment, which is also safe, and turned `../../etc` into a folder called
    `etc` -- inside the root, yes, and named after something Steam never asked
    for. No real `installdir` contains a separator, so a value that does is not a
    Steam value at all, and returning "" makes the caller fall back to `app_<id>`
    and say so. Inventing a folder name is worse than declining to.

    Deliberately *not* rewriting separators away, and deliberately not trying to
    preserve exotic-but-real characters: a folder name that Steam would not
    produce is not worth guessing at, and `app_<id>` is always usable.
    """
    text = str(name or "").strip()
    if not text or text in (".", ".."):
        return ""
    if any(bad in text for bad in ("/", "\\", ":", "\x00", "*", "?", '"',
                                   "<", ">", "|")):
        return ""
    if text.startswith("."):
        return ""
    return text


def destination(root: Any, appid: int, installdir: str = "", name: str = "") -> Any:
    """Where one app's files go under `root`.

    The single place that decision is made, because both drivers need it and the
    two must not disagree -- a `zaku app` run and a `zaku depots` run for the same
    title have to land in the same folder or the next stage of the pipeline is
    looking in the wrong place.

    The name is Steam's own `installdir` when app info gave one, because that is
    the name the game will look for and the name a launcher will be told. Failing
    that the store's name, and failing that `app_<id>` -- which is ugly, always
    safe, and always says which app it belongs to.

    Note this is *not* `root/steamapps/common/<name>`. That layout is for a real
    Steam client, and putting a SteamCMD download inside it would make the next
    `app_update` think the game is already installed and skip it.
    """
    from pathlib import Path

    folder = (safe_segment(installdir) or safe_segment(name)
              or f"app_{int(appid)}")
    return Path(root).expanduser() / folder


def latest_per_depot(depots: Iterable[Depot],
                     branch: str | None = None) -> list[Depot]:
    """One Depot per depot id: the highest manifest index on that branch.

    Collapsed rather than filtered, because a depot with three public builds is
    three `Depot` objects and only one of them is current.

    This is the single rule for "which manifest is this depot at", and it is a
    free function rather than a method so that the download plan and the app info
    accessors cannot disagree about it. When they did, a plan was built straight
    from `AppInfo.depots` -- which holds every manifest, because that is the
    archival record -- and a depot with two public manifests was fetched twice:
    once at the old manifest, then again at the current one. DepotDownloader
    processes `-depot`/`-manifest` pairs in order, so the run *succeeded*,
    downloaded more than asked for, and wasted the bandwidth.
    """
    best: dict[int, Depot] = {}
    for depot in depots:
        if branch and depot.branch != branch:
            continue
        current = best.get(depot.depot_id)
        if current is None or depot.index > current.index:
            best[depot.depot_id] = depot
    return sorted(best.values(), key=lambda d: d.depot_id)


def plan_lines(app: AppInfo, depots: Iterable[Depot] | None = None,
               branch: str = DEFAULT_BRANCH) -> list[str]:
    """The `-depot`/`-manifest` pairs to hand a downloader.

    Built here rather than in each downloader so the two agree about what a
    valid pair is. A depot with no manifest is dropped: passing one produces a
    downloader error about manifest 0, which reads like a network problem and
    is not one.

    The branch is *not* encoded in the pair -- it is a separate argument -- so
    the caller has to pass the same branch it got the manifests from. That is
    why `branch` defaults off `Depot.branch` when a caller passes explicit
    depots: taking the branch from each depot would silently produce a mix of
    branches, which is a download of the wrong thing rather than an error.
    """
    chosen = list(depots) if depots is not None else app.content_depots(branch)
    out: list[str] = []
    for depot in sorted(chosen, key=lambda d: d.depot_id):
        if not depot.known():
            continue
        if depot.branch != branch:
            continue
        out.append(f"{depot.depot_id} {depot.manifest_id}")
    return out
