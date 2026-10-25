"""Which depots, which manifests, which keys -- decided before anything moves.

Pure. No network, no disk writes, no subprocess. `build_plan` takes a `Package`,
an optional `AppInfo` and a handful of flags and returns a `Plan`. That is what
makes `--dry-run` a genuine rehearsal rather than a second code path: it is the
same function, and the JSON a dry run prints is the JSON a real run emits before
it starts.

The interesting decisions, and why each is made where it is.

**Manifest precedence is inherited, not reinvented.** An active `setManifestid`
wins over the public branch's current manifest, which wins over a *commented*
pin. The middle step is the one people get wrong: a commented pin is not a stale
accident, it is LuaTools' deliberate way of saying "track the current build", so
its manifest id is the wrong one to fetch. The commented value is still the only
build known for a beta depot with no public manifest, which is why it is a
fallback rather than discarded. `luatools.LuaPlan.resolve_manifests` owns that
ordering and this module calls it rather than restating it.

A pin that disagrees with public is **flagged, never overridden**. Pinning is
the point of a pin; silently fetching the newer build would hand the operator a
different game state than the one they asked for. `superseded` says so in the
plan and the run proceeds with the pin.

**Depot selection is the `-os` decision.** This is what makes a Linux host able
to fetch Windows content: the question is never "can this machine run it" but
"which depots hold the build I want". `oslist` is the primary signal and it is
often absent -- Steam stopped declaring it years ago -- so absence is `unknown`,
never `false`. A depot that says nothing is left in with a visible reason rather
than dropped, because guessing it wrong in either direction is expensive:
dropping a content depot yields a directory missing the game, and keeping a
foreign-platform one yields a directory three times the size.

Where `oslist` *is* present it is authoritative, and a depot whose `oslist` does
not mention the target is skipped. Where it is absent, a `[win]`/`[linux]`/
`[mac osx]` name tag is consulted, and when even that is missing the depot is
kept -- an unlabelled depot in a lua the operator chose is more likely wanted
than not.

**The depot's own manifest is the last tier, and it is the one that settles it.**
Both of the tiers above read metadata somebody else wrote *about* the depot, and
the last of them is empty on a modern app: Steam stopped declaring `oslist`, and
app 410890 (Higurashi Ch.2) publishes all three of its depots with no name at
all, so all three were planned `role: unknown, os_match: true` and all three were
downloaded into the Windows tree. What actually distinguishes them is inside the
manifest -- the listing of paths, which no naming table can reach.
`platform_from_listing` is that test, and `build_plan` reaches it through an
**injected** `listing` callable rather than importing `cdn`, because this module's
first line says it does no network and no disk and that has to stay true:
`fetch.py` owns both. With no `listing` supplied -- every library caller and every
check -- the behaviour is byte-identical to what it was before this tier existed.

**A depot that is refused here is refused with its evidence attached**, on the
same `skipped_reason` line `os_matches` writes, because a download that quietly
lost two thirds of its depots reads as a success until the game will not start.

**Keys are reported, never applied here.** `Plan` carries the key *state* per
depot so `--dry-run` can say "this will not decrypt and here is why" before
anything is spent, and `cdn.py` asks `keys.Resolution.usable()` at the moment it
actually needs one.

**A refused depot is a result.** Steam declining a manifest is an ordinary
outcome, not an exception, and it is reported with Steam's own wording rather
than a paraphrase -- by the driver that heard it, on the depot's own row. See
`depotdownloader.Result.refused`, reached from here through
`fetch.Outcome.depots_failed`. This module deliberately carries no `refused`
field: a plan is built before anything is requested, so it cannot know what
Steam will say, and an empty string under a key named `refused` reads as
"nothing was refused" rather than as "nothing has been asked yet".
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable

import appinfo as appinfo_mod
import keys as keys_mod
import log
import luatools
import manifest as manifest_mod
import provider as provider_mod

DEFAULT_OS = "windows"
DEFAULT_BRANCH = appinfo_mod.DEFAULT_BRANCH

# Name tags SFF uses for the fallback when `oslist` is absent
# (`sff/downloads/depot_downloader.py:633-655`). The safe condition there is
# "has another platform's tag and not ours" -- a depot tagged for both is kept,
# because being tagged `[win]` on a title that also lists `[linux]` does not mean
# the Linux half is missing.
PLATFORM_TAGS = {
    "windows": ("[win]", "[win32]", "[win64]", "[windows]"),
    "linux": ("[linux]", "[steamos]", "[linux64]"),
    "macos": ("[mac osx]", "[macosx]", "[macos]", "[mac]"),
}

# Bare, unbracketed platform words, matched as **whole tokens** rather than as
# substrings. `PLATFORM_TAGS` above can afford substring matching because the
# brackets delimit the tag; a bare word cannot, and the difference is the whole
# point of the separate table. `mac` inside `Mac - App` is a platform; `mac`
# inside a word that merely starts with those three letters is not evidence of
# anything, and treating it as such would drop content.
#
# Taken from the depot names in all 42 lua.tools packages under
# `C:\Steam\config\stplug-in\`, because `PLATFORM_TAGS` alone matched **none** of
# them. Seven of those packages carry a base plus a Windows, a macOS and a Linux
# depot -- 1034940, 1451940, 410890, 472870, 526490, 577480, 632470 -- and before
# this table `--os windows` kept all four of every one of them.
#
# Tokenizing on non-alphanumerics is what makes `data_windows_lang_en` a Windows
# depot while `data_lang_en` stays a language depot: `_` splits like a space does.
BARE_PLATFORM_TOKENS = {
    "windows": ("win", "win32", "win64", "windows"),
    "linux": ("linux", "linux64", "steamos"),
    "macos": ("mac", "mac64", "macos", "macosx", "osx"),
}

# Depots below this are Steam's own runtime and shared config, never game content
# and never a manifest worth fetching. `appinfo.FIRST_APP_DEPOT`.
RUNTIME_DEPOTS = frozenset({1, 2, 3, 4, 5, 6})

CONTENT = "content"
LANGUAGE = "language"
SHARED = "shared"
RUNTIME = "runtime"
UNKNOWN = "unknown"


@dataclass
class DepotPlan:
    """One depot's decision. The unit a download is attempted against."""

    depot_id: int = 0
    manifest_id: int = 0
    role: str = UNKNOWN
    # **The `True` default is fail-open and it is deliberate, but it is worth
    # saying what it means.** It is written only for a depot that was skipped
    # before the platform question was asked -- `--only`, `--exclude`, a Steam
    # runtime, a language pack -- because `build_plan` assigns it in the branch
    # that does ask. So on its own it reads "not excluded on platform grounds",
    # which is true of such a depot for a different reason, and `skipped` plus
    # `skipped_reason` is where the real one is recorded. Nothing else in this
    # repository constructs a `DepotPlan`, so nothing else can reach the default
    # with the question genuinely unanswered.
    os_match: bool = True
    # **What placed this depot, strongest first, or `none`.** `os_match` says the
    # verdict; this says whether there was anything to reach it from. They are
    # different questions and the difference is the whole point: a depot kept with
    # `none` was not confirmed, it was kept because there was no reason to drop
    # it, and a plan that reports the two identically turns "we did not look" into
    # "we looked and it was fine". Stated as the evidence actually consulted --
    # `oslist`, a name tag, the manifest listing -- so a reader can argue with it.
    os_evidence: str = "none"
    reason: str = ""
    superseded: bool = False
    key_origin: str = ""
    key_state: str = keys_mod.MISSING
    sidecar: Path | None = None
    size_on_disk: int = 0
    filenames_encrypted: bool = False
    skipped: bool = False
    skipped_reason: str = ""

    def note_size(self, info) -> None:
        """Fill size and the filename-encryption flag from a manifest header.

        `size_on_disk` from the sidecar is the only figure here that is measured
        rather than estimated, so it replaces a lua-supplied size: the third
        argument of `setManifestid` belongs to the *pinned* build and is kept
        beside the pin, never used as an estimate for a different manifest.
        """
        if info is None:
            return
        if getattr(info, "size_on_disk", 0):
            self.size_on_disk = int(info.size_on_disk)
        self.filenames_encrypted = bool(getattr(info, "filenames_encrypted", False))

    @property
    def fetchable(self) -> bool:
        """Can this depot be fetched as things stand?

        Deliberately independent of `--allow-suspect-key`: a suspect key is
        *listed* as fetchable because a run that opted in will attempt it, and
        `Plan.fetchable` is the list of depots a run would touch. Whether any one
        of them will actually decrypt is `cdn.py`'s question, asked at the moment
        it needs the key.
        """
        return not self.skipped and self.manifest_id > 0

    @property
    def needs_key(self) -> bool:
        return not self.skipped and self.manifest_id > 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "depot": self.depot_id,
            "manifest": self.manifest_id,
            "role": self.role,
            "os_match": self.os_match,
            "os_evidence": self.os_evidence,
            "reason": self.reason,
            "superseded": self.superseded,
            "key_origin": self.key_origin,
            "key_state": self.key_state,
            "size_on_disk": self.size_on_disk,
            "filenames_encrypted": self.filenames_encrypted,
            "skipped": self.skipped,
            "skipped_reason": self.skipped_reason,
            "sidecar": str(self.sidecar or ""),
            "fetchable": self.fetchable,
        }


@dataclass
class Plan:
    appid: int = 0
    name: str = ""
    source: str = ""
    installdir: str = ""
    os_target: str = DEFAULT_OS
    branch: str = DEFAULT_BRANCH
    depots: list[DepotPlan] = field(default_factory=list)
    tokens: dict[int, str] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)

    def depot(self, depot_id: int) -> DepotPlan | None:
        for entry in self.depots:
            if entry.depot_id == depot_id:
                return entry
        return None

    @property
    def fetchable(self) -> list[DepotPlan]:
        return [d for d in self.depots if d.fetchable]

    @property
    def blocked(self) -> list[DepotPlan]:
        """Depots with a manifest but no usable key.

        Separated from `skipped` because these are the ones worth retrying: a
        depot that was skipped for platform reasons is finished, while one that
        has a manifest and no key is waiting on `entitlement.py` or on the
        operator supplying one.
        """
        return [d for d in self.depots if d.needs_key and d.key_state == keys_mod.MISSING]

    @property
    def suspect(self) -> list[DepotPlan]:
        return [d for d in self.depots if d.key_state == keys_mod.SUSPECT]

    @property
    def total_size(self) -> int:
        return sum(d.size_on_disk for d in self.fetchable)

    def describe(self) -> str:
        out = [f"app {self.appid} {self.name!r}", f"-> {self.installdir or '(no installdir)'}"]
        if self.source:
            out.append(f"from {self.source}")
        out.append(f"os {self.os_target}, branch {self.branch}")
        for entry in self.depots:
            bits = [f"depot {entry.depot_id} {entry.role}"]
            bits.append(f"manifest {entry.manifest_id}" if entry.manifest_id
                        else "no manifest")
            bits.append(entry.reason)
            if entry.superseded:
                bits.append("(superseded)")
            if entry.skipped:
                bits.append(f"skipped: {entry.skipped_reason}")
            elif entry.key_state == keys_mod.OK:
                bits.append(f"key from {entry.key_origin}")
            elif entry.key_state == keys_mod.CORROBORATED:
                bits.append(f"key from {entry.key_origin}, corroborated by "
                            "ManifestHub")
            elif entry.key_state == keys_mod.SUSPECT:
                bits.append(f"key from {entry.key_origin} is suspect")
            else:
                bits.append("NO KEY")
            if entry.size_on_disk:
                bits.append(human_size(entry.size_on_disk))
            out.append("  " + "  ".join(bits))
        return "\n".join(out)

    def to_dict(self) -> dict[str, Any]:
        return {
            "appid": self.appid,
            "name": self.name,
            "source": self.source,
            "installdir": self.installdir,
            "os": self.os_target,
            "branch": self.branch,
            "depots": [d.to_dict() for d in self.depots],
            "fetchable": [d.depot_id for d in self.fetchable],
            "blocked": [d.depot_id for d in self.blocked],
            "suspect": [d.depot_id for d in self.suspect],
            "total_size": self.total_size,
            "tokens": {str(a): t for a, t in sorted(self.tokens.items())},
            "notes": list(self.notes),
        }


def human_size(count: int) -> str:
    if count <= 0:
        return "0 B"
    value = float(count)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024 or unit == "TB":
            return f"{value:.1f} {unit}" if unit != "B" else f"{int(value)} B"
        value /= 1024
    return f"{count} B"


# ---------------------------------------------------------------- platform

def _tokens(name: str) -> set[str]:
    """The whole words in a depot name, lowercased. `OSX Depot` -> {osx, depot}."""
    return set(re.findall(r"[a-z0-9]+", (name or "").lower()))


def _verdict(ours: list[str], theirs: list[tuple[str, str]],
             target: str) -> tuple[bool | None, str]:
    """`(keep, why)` from the tags found, or `(None, "")` when nothing matched.

    `None` rather than a default of "keep" so the caller can tell "no evidence"
    apart from "evidence said keep" and go looking in the next vocabulary. That
    distinction is the whole reason the bare-token table is consulted second
    rather than merged into the first.

    `ours` is the tag itself; `theirs` is `(platform, tag)` because the skip has
    to name both -- "named [linux]; not windows" says which depot and which
    target, and naming only the platform would not.
    """
    if ours and theirs:
        return True, f"named {ours[0]} and {theirs[0][1]}; kept for {target}"
    if ours:
        return True, f"named {ours[0]}"
    if theirs:
        return False, f"named {theirs[0][1]}; not {target}"
    return None, ""


def os_matches(oslist: str, name: str, target: str) -> tuple[bool, str]:
    """Does this depot hold content for `target`? `(answer, why)`.

    Three tiers, and the order is the content of the function. `oslist` when it
    says something, a name tag when it does not, and "keep it" when there is
    neither -- with the reason reported in each case so a plan shows its work.

    The name tier consults two vocabularies in order: the bracketed forms SFF
    uses, then the bare tokens lua.tools uses. The first is asked first so a
    bracketed name keeps the reason it always reported, and the second is only
    reached when the first found nothing -- which is what keeps every existing
    answer byte-identical while giving the 42 real packages a vocabulary that
    actually matches them.
    """
    if target not in PLATFORM_TAGS:
        return True, f"unknown target {target!r}; not filtering"

    # Normalised first, because the same field is written `windows,linux`,
    # `win64 linux32 + macos` and `Windows,OSX`. A substring test happened to
    # pass the space form and answered no for `OSX` on a macOS target, which is
    # a depot silently dropped from the plan.
    listing = appinfo_mod.normalize_oslist(oslist)
    if listing:
        if target in listing.split(","):
            return True, f"oslist has {target}"
        return False, f"oslist is {listing!r} and does not have {target}"

    # No oslist, so a name tag is the only evidence. A depot tagged for another
    # platform and not for this one is skipped -- SteaMidra's condition at
    # `depot_downloader.py:640` is "has another and not ours", so a depot
    # carrying both keeps the target's half too, which is what a shared depot
    # looks like.
    lowered = (name or "").lower()
    ours = [t for t in PLATFORM_TAGS[target] if t in lowered]
    theirs = [(os_name, tag) for os_name, values in PLATFORM_TAGS.items()
              if os_name != target for tag in values if tag in lowered]
    keep, why = _verdict(ours, theirs, target)
    if keep is not None:
        return keep, why

    words = _tokens(name)
    ours = [t for t in BARE_PLATFORM_TOKENS[target] if t in words]
    theirs = [(os_name, tok) for os_name, values
              in BARE_PLATFORM_TOKENS.items()
              if os_name != target for tok in values if tok in words]
    keep, why = _verdict(ours, theirs, target)
    if keep is not None:
        return keep, why

    return True, "no oslist and no platform tag; kept"


def os_evidence_of(oslist: str, name: str) -> str:
    """Which tier decided this depot's platform: `oslist`, `name`, or `none`.

    The companion to `os_matches`, and it exists so a plan can say *why* a keep
    happened rather than only *that* one did. `os_matches` returns a verdict and a
    sentence; a sentence is for reading and this is for machines and for the
    summary line, which has to tell apart two keeps that read alike:

    - a depot whose `oslist` names this platform, or whose name carries this
      platform's tag, was **placed** -- the tier said yes;
    - a depot with an empty `oslist` and a name carrying no tag anywhere was not
      placed by anything. `os_matches` keeps it, correctly (a false negative puts
      a Linux depot in a Windows folder), but "kept" there means "no reason to
      drop it", and reporting that as though a tier had confirmed it is the
      defect this returns `none` to name.

    Reuses `PLATFORM_TAGS`, `_tokens` and `BARE_PLATFORM_TOKENS` rather than
    re-deriving the vocabularies, so this cannot drift from the verdict it
    describes: if a tag is added to `os_matches` and not here the two disagree,
    which is why the checks read both.
    """
    if (oslist or "").strip():
        return "oslist"
    lowered = (name or "").lower()
    if any(tag in lowered for values in PLATFORM_TAGS.values() for tag in values):
        return "name"
    words = _tokens(name)
    if any(tok in words for values in BARE_PLATFORM_TOKENS.values()
           for tok in values):
        return "name"
    return "none"


def _key_is_the_reason(missed: str) -> bool:
    """Did a listing fail because the depot key is wrong or absent?

    `cdn.parse_manifest` names that case in its own words -- "the depot key may
    be wrong" / "the key may be wrong" -- and this keys on those phrases rather
    than re-deriving the condition, because the condition lives in the parser and
    a copy of it here would be a second opinion about the same bytes. Kept
    narrow on purpose: a mirror that 404'd, a manifest that is malformed, and a
    sidecar that would not open are all unreadable listings too, and none of them
    is fixed by supplying a key, so none of them should say so.
    """
    return "key may be wrong" in missed


# ------------------------------------------------------- the manifest's answer

# The path shapes that only one platform's build carries. **Kept per platform
# rather than in one flat list, because "foreign" is relative to the target.** A
# Linux depot is made almost entirely of `.so` files and a macOS one of `*.app/`
# bundles, so a single table of "foreign things" would mark the very depot being
# targeted as foreign and skip it. Per-platform, `--os windows` is asked about
# Linux's and macOS's shapes and `--os macos` only about Linux's.
#
# Suffixes, matched on the tail of a path.
FOREIGN_SUFFIXES: dict[str, tuple[str, ...]] = {
    "linux": (".so",),
    "macos": (".dylib", ".nib"),
}
# Segment shapes. A manifest lists these once per *file* inside them and
# `cdn._read_payload` drops the directory records, so there is no `Foo.app/` entry
# to match -- the 903 paths of depot 410893 are all `HigurashiEp02.app/...`. Hence
# a segment test rather than a suffix one.
FOREIGN_SEGMENT_SUFFIXES: dict[str, tuple[str, ...]] = {
    "macos": (".app", ".bundle"),
}
# Two-segment shapes, as `(segment, segment)`, lowercased.
FOREIGN_SEGMENT_PAIRS: dict[str, tuple[tuple[str, str], ...]] = {
    "macos": (("contents", "macos"),),
}


def _foreign_hit(path: str, target: str) -> str:
    """The foreign shape this path carries for `target`, or `""` for none.

    The shape is returned rather than the path because the shape is what belongs
    in a reason: "carries `.so`" is a statement anybody can argue with, and
    "carries `Foo/Data/x86_64/libc++.so`" is one they have to look up.
    """
    lowered = path.lower()
    for owner, suffixes in FOREIGN_SUFFIXES.items():
        if owner == target:
            continue
        for suffix in suffixes:
            if lowered.endswith(suffix):
                return suffix
    for owner, shapes in FOREIGN_SEGMENT_SUFFIXES.items():
        if owner == target:
            continue
        for shape in shapes:
            if any(part.endswith(shape) for part in lowered.split("/")):
                return f"*{shape}/"
    for owner, pairs in FOREIGN_SEGMENT_PAIRS.items():
        if owner == target:
            continue
        parts = lowered.split("/")
        for shape in pairs:
            if any(parts[i:i + 2] == list(shape) for i in range(len(parts) - 1)):
                return "/".join(shape)
    return ""


def _own_executable(path: str, target: str) -> bool:
    """Is this path the *target* platform's own loadable binary?

    **Measured on app 410890's three depots, and the numbers are why this is a
    path test and not an extension test:**

    | depot | `.exe`/`.dll` | foreign shape | answer |
    |---|---|---|---|
    | 410891 Windows | 20, and an executable at the root | none | keep |
    | 410892 Linux | 15, all Unity `*_Data/Managed/*.dll` | 10 `.so` | skip |
    | 410893 macOS | 15, **every one inside `HigurashiEp02.app/`** | 903 `*.app/` | skip |

    So "has a `.dll`" is true of all three and decides nothing -- a naive rule on
    it keeps both of the depots that broke the game -- and "has a `.dll` outside
    a `.app`" is what separates the first from the second. **The root is the rest
    of it**: a Windows depot that bundles a `.so` beside its `.exe` has both, and
    it is kept, which is the conservative direction this rule has to take.
    """
    lowered = path.lower()
    parts = lowered.split("/")
    root = len(parts) == 1

    if target == "windows":
        return root and parts[0].endswith((".exe", ".dll"))
    if target == "linux":
        # An extensionless ELF at the root, or the `.x86`/`.x86_64` suffix a
        # Unity headless player uses. Root only, for the same reason.
        return root and (parts[0].endswith((".x86", ".x86_64"))
                         or "." not in parts[0])
    # macOS: **not** at the root, and this is the one place the rule cannot be
    # "at the root". A macOS depot's root holds a `.app` bundle, and Steam lists
    # the bundle directory itself as a zero-length mapping -- `cdn._read_payload`
    # drops a mapping flagged as a directory, so depot 410893 carries
    # `HigurashiEp02.app` at its root as a plain path alongside the 903 files
    # inside it. Both are accepted, and the bundle's own binary is the one that
    # does not depend on how that flag happens to be set.
    root_mac = root and parts[0].endswith((".app", ".bundle"))
    for index in range(len(parts) - 2):
        if parts[index].endswith((".app", ".bundle")) \
                and parts[index + 1] == "contents" and parts[index + 2] == "macos":
            return True
    return root_mac


def platform_from_listing(paths: Iterable[str], target: str) -> tuple[bool, str]:
    """Does this depot's own file listing mark it as another platform's build?

    `(foreign, why)`. The rule is a conjunction and **both halves are
    load-bearing**: a depot is foreign when its manifest carries a shape no build
    for `target` carries *and* ships no executable of `target`'s own. Either half
    alone is wrong in a direction that costs something real -- signature alone
    drops a Windows depot that ships a `.so` beside its `.exe`, and "ships
    nothing for us" alone drops every depot whose root executable this cannot
    recognise.

    Fails **open**, in every direction. An empty listing, an unknown target, or
    one unreadable path cannot produce a skip, because the cost of a false
    negative here is a depot of the wrong platform in a folder (the bug this
    exists for) and the cost of a false positive is a directory with no game in
    it.
    """
    if target not in PLATFORM_TAGS:
        return False, ""
    paths = list(paths or ())
    if not paths:
        return False, ""

    foreign = own = ""
    for path in paths:
        if not foreign:
            foreign = _foreign_hit(path, target)
        if not own and _own_executable(path, target):
            own = path
        if foreign and own:
            break
    if not foreign:
        return False, ""
    if own:
        return False, (f"manifest carries {foreign} but also {own}, which is "
                       f"{target}'s; kept")
    return True, (f"manifest carries {foreign} and no {target} executable; "
                  f"not {target}")


def listing_paths(listing: Callable[[int, int, str], tuple[Iterable[str], str]] | None,
                  depot: int, manifest: int, key: str) -> tuple[list[str], str]:
    """Ask the injected `listing` for one depot's paths. `(paths, why)`.

    A raised exception is a failure to read, not a failure to decide, and this
    module has no opinion about why a mirror was unreachable -- the caller
    reports the reason on the plan rather than this guessing at one. An empty
    answer with a reason is what `build_plan` records; an empty answer with no
    reason means there was no `listing` to ask.
    """
    if listing is None:
        return [], ""
    try:
        paths, why = listing(int(depot), int(manifest), key)
    except Exception as exc:  # noqa: BLE001 - a listing is an enrichment, not a gate
        return [], f"{type(exc).__name__}: {exc}"
    return list(paths or ()), str(why or "")


def classify(depot_id: int, oslist: str, name: str, *, pinned: bool = False,
             language: str = "", content_below: bool = False) -> str:
    """Content, language, shared, runtime, or unknown.

    `unknown` is a real answer. App info frequently omits `oslist` and a depot
    that says nothing is left visible and unexplained rather than guessed --
    guessing this wrong in the direction of "content" is what turns a 5 GB
    download into 40 GB, and guessing the other way produces a directory
    missing the game.

    **A pinned manifest outranks the low-depot-number rule.** That rule says
    Steam numbers a game's own depots from 1000 upwards and keeps the low block
    for platform runtimes, which is true for most apps and false for older
    Source-engine titles: Half-Life 2's depots are 221-234, so on its real
    package every one of them was classified `runtime` and skipped, and the run
    reported success having fetched 407 MiB of soundtrack DLC and none of the
    game.    Nothing else in a plan trusts a heuristic over a statement the package
    makes about itself -- a verified sidecar already beats a lua pin, and a pin
    beats a commented line -- and a depot somebody pinned a *build* for, with a
    key beside it, is not a platform runtime.

    `language` and `content_below` are the two facts app info carries and the
    package cannot: a language pack's `config/language`, and an old title that
    numbers its own content below the shared block. Both were read in
    `appinfo.Depot` first; this is the same answer reaching the path that plans
    from a lua, so the two readers cannot disagree.
    """
    if depot_id in RUNTIME_DEPOTS:
        return RUNTIME
    # Name evidence first, and it outranks the depot's number. A depot the lua
    # calls "Russian" is a language pack whatever it is numbered, and a first cut
    # that consulted the number first turned Half-Life 2's eight language depots
    # into eight *unknown* depots -- fetched, 5.73 GiB of the wrong language.
    if language or _looks_like_language(name, oslist):
        return LANGUAGE
    if oslist or name:
        return CONTENT
    # Nothing says what this depot is, so its number is the last thing left.
    # Below the threshold that means a platform runtime -- unless the app numbers
    # all of its content there (Portal's 402/403/404, Half-Life 2's 221-234), or
    # the package pinned a build for it, which is a statement and a number is not.
    if depot_id < appinfo_mod.FIRST_APP_DEPOT:
        if content_below:
            return CONTENT
        # Visible and unexplained beats silently skipped: unknown is fetched, and
        # says so in the table rather than disappearing behind "runtime".
        return UNKNOWN if pinned else RUNTIME
    return UNKNOWN


def _looks_like_language(name: str, oslist: str) -> bool:
    """A language depot, if its name says so.

    DepotDownloaderMod's documentation is blunt that mixing language and content
    depots under one `-dir` is a problem, so language packs are off by default
    and recognised by name. `appinfo._LANGUAGE_WORDS` already holds the word list;
    this is the same test applied to the depot name.
    """
    lowered = (name or "").lower()
    if not lowered:
        return False
    return any(word in lowered for word in appinfo_mod._LANGUAGE_WORDS)


# ------------------------------------------------------------------- build

def build_plan(package: provider_mod.Package, *,
               os_target: str = DEFAULT_OS,
               branch: str = DEFAULT_BRANCH,
               app_info: appinfo_mod.AppInfo | None = None,
               resolution: keys_mod.Resolution | None = None,
               keys_file: str = "",
               depotkey: str = "",
               config_vdf: str = "",
               use_config_vdf: bool = True,
               use_keydb: bool = True,
               use_manifesthub: bool = True,
               allow_suspect: bool = False,
               only: list[int] | None = None,
               exclude: list[int] | None = None,
               include_language: bool = False,
               listing: Callable[[int, int, str], tuple[Iterable[str], str]] | None = None) -> Plan:
    """Everything a download would do, decided without doing any of it.

    `listing` is `(depot_id, manifest_id, key_hex) -> (paths, why)`: where to get
    one depot's own file listing, and why not when it cannot be had. It is the
    **only** way this module reaches outside itself, which is what keeps the first
    line of the file true -- no network, no disk -- while still letting the
    platform decision be made from the manifest rather than from a depot's name.
    `None` means "no listing available", every depot is then decided exactly as it
    was before this parameter existed, and `fetch.py` is the caller that supplies
    one.
    """
    lua = package.parsed()
    sidecar_manifests = package.depot_manifests()
    depots = _depots(app_info)

    plan = Plan(
        appid=package.appid or lua.appid,
        name=package.name,
        source=package.source,
        os_target=(os_target or DEFAULT_OS).lower(),
        branch=branch or DEFAULT_BRANCH,
        tokens=dict(lua.tokens),
        notes=list(package.notes),
    )
    # Depots whose listing could not be read, so the plan can say the platform
    # was decided by name alone rather than leaving "kept" to look like a verdict.
    # **Two buckets, not one.** The single list said every one of these "rests on
    # the depot name alone", which is true of the first and false of the second:
    # a depot kept with no `oslist`, no name tag and no readable listing has no
    # name to rest on, and the message reassured the operator about exactly the
    # depot that had nothing behind it.
    unread: list[int] = []
    no_evidence: list[int] = []

    public = _public_manifests(app_info)
    depots = _depots(app_info)
    resolution = resolution or keys_mod.resolve(
        plan=lua,
        keys_file=keys_file or (str(package.keys_file) if package.keys_file else ""),
        wanted=sorted(set(sidecar_manifests) | set(lua.depot_ids())),
        config_vdf=config_vdf,
        use_config_vdf=use_config_vdf,
        use_keydb=use_keydb,
        use_manifesthub=use_manifesthub,
        allow_suspect=allow_suspect,
    )
    keys_mod.attach_flag_key(
        resolution, depotkey, sorted(set(depots) & set(lua.depot_ids())))

    for entry in lua.depot_ids():
        info = depots.get(entry, None)
        depot_name = getattr(info, "name", "") or lua.names.get(entry, "")
        oslist = getattr(info, "oslist", "") or ""
        language = getattr(info, "language", "") or ""
        content_below = bool(getattr(info, "content_below_threshold", False))
        # Resolved first: whether this depot is pinned decides how it is
        # classified, so classifying before resolving would consult the wrong
        # question.
        resolved = _resolve_one(lua, sidecar_manifests, public, entry)
        role = classify(entry, oslist, depot_name,
                        pinned=bool(resolved["manifest"]),
                        language=language, content_below=content_below)

        row = DepotPlan(
            depot_id=entry,
            manifest_id=resolved["manifest"],
            role=role,
            reason=resolved["reason"],
            superseded=resolved["superseded"],
            key_origin=resolution.origins.get(entry, ""),
            key_state=resolution.state(entry),
            sidecar=package.manifests.get(entry),
            size_on_disk=resolved["size_on_disk"],
            filenames_encrypted=resolved["filenames_encrypted"],
        )
        if row.sidecar is not None:
            row.note_size(manifest_mod.read(row.sidecar))

        if only and entry not in only:
            row.skipped = True
            row.skipped_reason = "not in --only"
        elif exclude and entry in exclude:
            row.skipped = True
            row.skipped_reason = "excluded"
        elif role == RUNTIME:
            row.skipped = True
            row.skipped_reason = "Steam runtime depot"
        elif role == LANGUAGE and not include_language:
            row.skipped = True
            row.skipped_reason = "language pack (--include-language to add)"
        else:
            matched, why = os_matches(oslist, depot_name, plan.os_target)
            row.os_match = matched
            # **What placed it, said before the verdict.** A keep can come from a
            # tier that decided or from no tier at all, and the summary has to tell
            # them apart -- see `os_evidence_of`.
            row.os_evidence = os_evidence_of(oslist, depot_name)
            if not matched:
                row.skipped = True
                row.skipped_reason = why
            elif listing is not None and row.manifest_id > 0:
                # The manifest tier, asked only where the name tier had nothing to
                # say. A depot whose `oslist` or name already placed it for another
                # platform is gone by this point, and one that named *this* platform
                # would be asking whether Steam's own naming is to be disbelieved --
                # which is a decision, not a repair, and not this one's.
                #
                # The key is the one `build_plan` has already resolved, so an
                # encrypted-filename depot is read rather than skipped for want of
                # one. A depot with no usable key gets the same empty listing every
                # unencrypted depot gets, and is kept.
                paths, missed = listing_paths(
                    listing, entry, row.manifest_id,
                    resolution.keys.get(entry, ""))
                if paths:
                    # The listing is the strongest evidence there is: it is the
                    # build's own file list, not a label on it. Whichever tier had
                    # placed the depot before, this is what placed it now.
                    row.os_evidence = "listing"
                    is_foreign, why_foreign = platform_from_listing(
                        paths, plan.os_target)
                    if is_foreign:
                        row.os_match = False
                        row.skipped = True
                        row.skipped_reason = why_foreign
                elif missed:
                    # **A depot with a manifest and no usable key is its own
                    # reason.** The listing cannot be read because the key is
                    # wrong or absent, which is a different fact from "the mirror
                    # had nothing" and is the one worth acting on -- it is
                    # `entitlement.py`'s or the operator's to fix. Reported on the
                    # row before the bucket summary, so the specific depot carries
                    # the specific cause and the summary carries the count.
                    if _key_is_the_reason(missed) and row.key_state not in (
                            keys_mod.OK, keys_mod.CORROBORATED):
                        row.reason = (row.reason + "; " if row.reason else "") + \
                            f"manifest present but no usable key: {missed}"
                    if row.os_evidence == "none":
                        no_evidence.append(entry)
                    else:
                        unread.append(entry)

        if row.manifest_id == 0 and not row.skipped:
            row.skipped = True
            row.skipped_reason = "no manifest id anywhere"

        plan.depots.append(row)

    plan.installdir = _installdir(plan.appid, plan.name)
    # `config_vdf_error` is the reason no keys came from Steam, and on a box with
    # no Steam installed it is set on every single run -- it is what carries the
    # hint to pass `--config-vdf`. This line used to be
    #
    #     plan.notes.extend(resolution.config_vdf_error.split("; ")[:0] or [])
    #
    # and `[:0]` is `[]`, so the note was discarded on every run and the hint went
    # with it. A dry run is supposed to be "a genuine rehearsal rather than a
    # different code path" (README, Design notes); it was the one place that could
    # not say why a depot had no key.
    if resolution.config_vdf_error:
        plan.notes.append(resolution.config_vdf_error)
    # Said once, for the depots whose platform was decided by name alone because
    # their own listing could not be read. Silence here would be the same defect
    # the tier exists to fix: a plan that looks as though it weighed the manifest
    # and found the depot acceptable, when it never saw it.
    #
    # **Two notes, because two different things happened.** A depot with a name or
    # an `oslist` genuinely rests on that: the label placed it, the manifest just
    # could not add to it. A depot with neither has nothing to rest on -- it was
    # kept because there was no reason to drop it, and the old single note said
    # "their platform rests on the depot name alone" about it, which named a thing
    # that does not exist. The second note is deliberately louder, because that is
    # the case worth a second look, and the three fixes are named so it can be
    # acted on rather than only read.
    if unread:
        plan.notes.append(
            f"{len(unread)} depot(s) kept with no readable manifest, so their "
            f"platform rests on the depot name alone: "
            + ", ".join(str(d) for d in sorted(unread)))
    if no_evidence:
        plan.notes.append(
            f"**{len(no_evidence)} depot(s) kept with no evidence at all** -- no "
            f"oslist, no platform tag in the name, and no readable manifest, so "
            f"nothing placed their platform and they are kept only because nothing "
            f"argued against them. This is not a confirmation: a name is the "
            f"cheapest fix, app info (`--app-info`) the next, and a sidecar or a "
            f"working key the last. Depots: "
            + ", ".join(str(d) for d in sorted(no_evidence)))
    return plan


def _depots(app_info: appinfo_mod.AppInfo | None) -> dict[int, Any]:
    if app_info is None:
        return {}
    return {d.depot_id: d for d in app_info.depots}


def _resolve_one(lua: luatools.LuaPlan, sidecars: dict[int, int],
                 public: dict[int, int], depot: int) -> dict[str, Any]:
    """One depot's manifest id, size and provenance.

    A **verified sidecar wins over the lua's pin**, which inverts
    `resolve_manifests`. The sidecar is content-addressed: its bytes *are* the
    listing for that exact build, whereas the pin is a number somebody wrote in a
    text file. When a package has been renamed or mis-extracted the sidecar is
    the thing that can prove which build it really is, and `provider._collect`
    has already checked that its contents agree with its name.
    """
    pin = lua.depots.get(depot)
    commented = lua.disabled_depots.get(depot)
    current = public.get(depot) or 0
    sidecar = sidecars.get(depot)

    out: dict[str, Any] = {
        "manifest": 0, "reason": "", "superseded": False,
        "size_on_disk": 0, "filenames_encrypted": False,
    }

    if sidecar:
        out["manifest"] = sidecar
        out["reason"] = "from the .manifest file"
        out["superseded"] = bool(pin) and pin != sidecar
    elif pin:
        out["manifest"] = pin
        out["reason"] = "pinned in the lua"
        out["superseded"] = bool(current) and current != pin
    elif current:
        out["manifest"] = current
        out["reason"] = "current on public"
    elif commented:
        out["manifest"] = commented
        out["reason"] = "only in a commented line"
    else:
        out["reason"] = "no manifest anywhere"

    size = lua.sizes.get(depot)
    if size:
        out["size_on_disk"] = int(size)
    return out


def _public_manifests(app_info: appinfo_mod.AppInfo | None) -> dict[int, int]:
    """depot id -> the highest public manifest index, for each.

    Collapses through `appinfo.latest_per_depot`, which is the single rule for
    "which manifest is this depot at". Calling it here rather than reading
    `AppInfo.depots` directly is the point: that list holds *every* manifest
    because it is the archival record, and a plan built from it fetches a depot
    twice -- old build, then current -- while reporting success.
    """
    if app_info is None:
        return {}
    return {d.depot_id: d.manifest_id
            for d in appinfo_mod.latest_per_depot(app_info.depots)}


def _installdir(appid: int, name: str) -> str:
    """A safe directory name for the game's files.

    This arrives from a remote provider and goes straight into a path, so it is
    sanitised rather than trusted. Steam's own `installdir` never contains a
    separator, so a value that does is not a Steam value -- falling back to
    `app_<id>` is both safe and honest, where rewriting `../../etc` into a
    folder called `etc` would be inventing a name nobody asked for.
    """
    raw = (name or "").strip().replace("'", "").replace('"', "")
    # A separator is checked on the **original**, before anything is stripped. No
    # real Steam `installdir` contains one, so a value that does is not a Steam
    # value -- and silently turning `../../etc` into a folder called `etc` would
    # be inventing a name nobody asked for while looking like it had worked.
    if not raw or "/" in raw or "\\" in raw or raw in (".", ".."):
        return f"app_{int(appid)}" if appid else "app"
    cleaned = re.sub(r'[<>:"|?*\x00-\x1f]', "", raw).strip(" .")
    cleaned = re.sub(r"\s+", " ", cleaned)
    if not cleaned:
        return f"app_{int(appid)}" if appid else "app"
    return cleaned[:120]