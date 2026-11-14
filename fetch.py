"""The `get` command: an app id in, depot contents on disk.

Thin on purpose. Everything it decides lives in `plan.py`, every judgement about
a key in `keys.py`, every manifest question in `cdn.py`, and every byte of the
transfer in `depotdownloader.py`. What is left here is argument handling, the
order of operations, and the report -- which means `zaku plan` and `zaku get`
run the identical decision path and a dry run is a rehearsal rather than a
parallel implementation that drifts.

The order matters and is worth stating, because getting it wrong costs gigabytes:

1. Fetch the package. Nothing else can be decided without it.
2. Build the plan. This reports which depots have no usable key *before* any
   download starts, which is the only cheap moment to say so.
3. If depots are blocked and `--entitlement auto`, try to key them. This is the
   step that can need a Steam restart, so it happens before the CDN is touched
   rather than halfway through a download.
4. Re-resolve keys, because step 3 may have added some.
5. Resolve each depot's manifest -- provider sidecar, else the mirror in
   `cdn.py` -- and hand the file to DepotDownloaderMod.
6. One DepotDownloaderMod process per depot.

`--dry-run` stops between 2 and 3 and prints the plan a real run would act on.

**Why the transfer is a subprocess.** Chunks are addressed by a CDN auth token
that only a Steam CM session can issue. DepotDownloaderMod opens that session;
`cdn.py` cannot, and its own header says so rather than pretending. So one
process per depot, `-manifestfile` each, which is also why they cannot be
batched: that flag takes a single manifest, and passing several files would hand
every depot the same one.

**Exit codes are distinct** because a script needs to tell them apart: `0` all
fine, `2` something failed, `3` nothing was fetchable, `4` a depot has a manifest
but no usable key, `130` stopped.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import stat
import threading
import time
from dataclasses import dataclass, field
from functools import wraps
from pathlib import Path
from typing import Any, Callable, Sequence

import appinfo as appinfo_mod
import buildinfo
import cdn
import checkpoint as checkpoint_mod
import depotdownloader as dd
import entitlement
import gmrc
import jobs as jobs_mod
import keys as keys_mod
import library
import log
import plan as plan_mod
import provider as provider_mod
import safepath
import steamapi
import steamcmd

OK = 0
FAILED = 2
NOTHING_FETCHABLE = 3
NO_KEY = 4
STOPPED = 130

# DepotDownloaderMod's own default. Kept for reference only -- nothing substitutes
# it for the operator's answer any more. `Options.connections` is 0 when nobody
# asked, and 0 means the tool's default stands, so this number is never applied on
# their behalf.
DEFAULT_CONNECTIONS = 4


@dataclass
class Options:
    provider: str = ""
    out: str = ""
    os_target: str = plan_mod.DEFAULT_OS
    branch: str = plan_mod.DEFAULT_BRANCH
    emit: str = "files"
    only: list[int] = field(default_factory=list)
    exclude: list[int] = field(default_factory=list)
    include_language: bool = False
    include_shared: bool = False
    # App info is off by default. It is one network round trip to Steam and one
    # more dependency (steamcmd, which on Linux needs a 32-bit self-install before
    # its first run), and the package usually already carries everything needed to
    # fetch the right thing. It buys depot names and `oslist`, which is what
    # platform filtering falls back on, so a box without steamcmd gets a plan that
    # says which depots it could not classify rather than an error.
    use_app_info: bool = False
    allow_suspect: bool = False
    use_config_vdf: bool = True
    use_keydb: bool = True
    # Cross-check a community-pool key against ManifestHub's separate upload.
    # This never adds a key the pool lacked and never replaces a disagreement;
    # `--no-manifesthub` is for a box that cannot reach GitHub or for an operator
    # who wants the older behaviour exactly.
    use_manifesthub: bool = True
    config_vdf: str = ""
    depotkey: str = ""
    keys_file: str = ""
    entitlement_mode: str = "auto"
    steam_root: str = ""
    library: str = ""
    connections: int = 0
    # Where a manifest is fetched from when the package does not carry one.
    # `auto` is the default. It asks the mirror first and leaves it only when the
    # mirror *answered* that it does not have that build; a mirror that could not
    # answer is still reported rather than routed around. That is what keeps a
    # third party out of the path in the ordinary case, and it is the whole of
    # what the ladder is for -- `fetch_manifest` has the long form.
    manifest_source: str = "auto"
    # Flags handed straight to DepotDownloaderMod, already resolved by
    # `zakuro_cli.depots_extra_flags`. This is what makes `-cellid` and
    # `-use-lancache` reachable from `zaku get` at all: `_run_depot` builds its
    # argv through `download_depot`, which takes no `extra` until this route and
    # the `luatools` route needed one. Same shape and same reason as
    # `batch.Options.extra` -- carrying the finished list keeps this module out of
    # the CLI's argparse shape, and a flag added there reaches both without a
    # field here.
    extra: Sequence[str] = ()
    dry_run: bool = False
    keep_going: bool = False
    validate: bool = True
    # DepotDownloaderMod. It needs a .NET 9 runtime, which `tools.py` installs on
    # request; the path is exposed so a second install can be pointed at.
    depotdownloader: str = ""
    max_threads: int = 0
    username: str = ""
    password: str = ""
    # One JSONL line per depot. Off by default because it records *what* was
    # fetched, and a log of everything you have downloaded is a list worth keeping
    # private. Key values are never written -- see `run_log`.
    log_run: bool = False


@dataclass
class Outcome:
    appid: int = 0
    name: str = ""
    ok: bool = False
    dest: str = ""
    package_source: str = ""
    files: int = 0
    bytes_on_disk: int = 0
    depots_ok: list[int] = field(default_factory=list)
    would_fetch: list[int] = field(default_factory=list)
    depots_failed: list[dict[str, Any]] = field(default_factory=list)
    depots_blocked: list[int] = field(default_factory=list)
    depots_suspect: list[int] = field(default_factory=list)
    note: str = ""
    error: str = ""
    run_log: str = ""
    downloader_state_removed: bool = False
    # Set when the run was stopped rather than finishing or failing. This is its
    # own field because `note` is prose -- "; stopped" appended to it is how the
    # stop used to be recorded, and a summariser reading strings cannot tell a
    # stop from a failure that happens to have said so.
    cancelled: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {"appid": self.appid, "name": self.name, "ok": self.ok,
                "dest": self.dest, "package_source": self.package_source,
                "files": self.files,
                "bytes_on_disk": self.bytes_on_disk,
                "depots_ok": list(self.depots_ok),
                "would_fetch": list(self.would_fetch),
                "depots_failed": list(self.depots_failed),
                "depots_blocked": list(self.depots_blocked),
                "depots_suspect": list(self.depots_suspect),
                "run_log": self.run_log,
                "downloader_state_removed": self.downloader_state_removed,
                "cancelled": self.cancelled,
                "note": self.note, "error": self.error}


# ------------------------------------------------------------------ helpers

def resolve_appid(text: str) -> int:
    """An app id from an id or a name. Steam's own endpoints, no scraping.

    The store is the authority on what an app id is called; SteamDB is not
    consulted, because it is a scraping target behind an anti-bot front and a name
    is not worth that. 658620 answers as "Wonderful Everyday Down the Rabbit-Hole"
    on both, and the store is the one that costs nothing.
    """
    text = (text or "").strip()
    if text.isdigit():
        return int(text)
    found = steamapi.resolve(text)
    if found is None:
        raise SystemExit(f"could not turn {text!r} into an app id; "
                         "Steam's store did not know it")
    log.note(f"{text!r} is app {found.appid} ({found.name})")
    return int(found.appid)


def fetch_package(appid: int, options: Options) -> provider_mod.Package:
    """The lua and its sidecars. A local path is tried before any network."""
    spec = options.provider
    package = _fetch_package(appid, options)
    # Said out loud, now, before any bytes move. `Package.notes` reaches the
    # operator through the plan and `--json`, but nothing on the plain-text path
    # read it: a run that downloaded the wrong game because a folder held two luas
    # recorded the reason in the one place nobody was looking, and reported
    # success. `log` rather than a print, because `log` is the sink both the
    # terminal and a bound job's log read, so a UI sees it without a second path.
    for warning in package.warnings:
        log.warn(f"{spec or package.source}: {warning}")
    return package


def _fetch_package(appid: int, options: Options) -> provider_mod.Package:
    """Resolve a package, refusing by name. See `fetch_package` for the warnings."""
    spec = options.provider
    if spec.startswith((".", "/", "C:", "~")) or spec.endswith((".zip", ".lua", ".manifest")):
        local = provider_mod.Local(spec)
        package = local.fetch(appid)
        # The same refusal as the network path, and for the same reason: a package
        # that does not carry this appid is an ordinary answer, not a crash.
        #
        # `Local.fetch` returns None from five branches and logs why in each, so
        # the operator already has the reason on screen -- what was missing was
        # anything acting on it. Returning the None straight through produced
        # `AttributeError: 'NoneType' object has no attribute 'parsed'` at
        # `build_plan`, several frames from the sentence written for exactly this
        # case, one line below. A `.manifest` whose name does not parse as
        # `<depot>_<manifest>.manifest` lands here too, which is the easiest way to
        # reach it by accident.
        if package is None:
            raise SystemExit(
                f"{spec} holds nothing usable for app {appid}. It needs a "
                f"<appid>.lua, or a <depot>_<manifest>.manifest named for a build "
                f"of this app. `zaku describe <path>` reads either one without "
                f"downloading anything, and says which app it thinks it is.")
        return package

    chosen = provider_mod.get(spec)
    package = chosen.fetch(appid, branch=options.branch)
    if package is None:
        raise SystemExit(
            f"{chosen.name} did not return a package for {appid}. A local "
            "directory works too: --provider ./path/to/package")
    return package


def build(package: provider_mod.Package, options: Options,
          app_info=None) -> plan_mod.Plan:
    return plan_mod.build_plan(
        package,
        os_target=options.os_target,
        branch=options.branch,
        app_info=app_info,
        keys_file=options.keys_file,
        depotkey=options.depotkey,
        # Forwarded because the plan is what `--dry-run` prints. It used to be
        # dropped here, so a named config.vdf was consulted only by the second
        # resolution at run_one, and a dry run could report depots as unkeyed that
        # the real run then keyed -- which is the one thing a dry run must not do.
        config_vdf=options.config_vdf,
        use_config_vdf=options.use_config_vdf,
        use_keydb=options.use_keydb,
        use_manifesthub=options.use_manifesthub,
        allow_suspect=options.allow_suspect,
        only=options.only,
        exclude=options.exclude,
        include_language=options.include_language,
        listing=manifest_listing(options.out, package.manifests,
                                  options.manifest_source, package.appid),
    )


# ---------------------------------------------------------- where a manifest comes from
#
# There is more than one place a manifest can be fetched from, and which one is
# used is the operator's choice. The default is `auto` -- the mirror, then the
# two routes behind it -- and a later route is reached only where the one before
# it said it did not have the build, so an ordinary fetch is still one HTTPS GET
# to a host that needs no key and puts no third party in the path.
MANIFEST_SOURCES = ("mirror", "archive", "cdn", "auto")


def fetch_manifest(depot_id: int, manifest_id: int, out: str = "",
                   source: str = "auto",
                   app_id: int = 0) -> tuple[bytes | None, str]:
    """Manifest bytes for one build, from the source the operator chose.

    `(raw, where)`, where is "" on failure.

    | source | what it does |
    |---|---|
    | `mirror` | the mirror, and nothing else. Byte-for-byte what this tool has always done, and one host with no fallback |
    | `archive` | the Internet Archive's snapshot of the ManifestHub repository -- a second host, no key, no account, no token. **It needs the app id**, because a depot id does not imply the app that owns it |
    | `cdn` | the request-code route: a code from a third-party service, then the manifest from Valve's own content host. `gmrc.py` has the long form, and the reasons it is not the default |
    | `auto` | **The default.** The mirror, then the archive, then the content host, each only when the one before it said it did not have the build |

    **`auto` falls back only on an absence, not on a fault.** A mirror that
    answered and did not have the build is an absence, and the next route is
    worth trying. A mirror that is *broken* is a fault, and it is reported
    rather than worked around -- and the reason is not tidiness: **the routes do
    not all serve the same bytes.** The mirror's copy and the archive's copy are
    pre-decrypted and need no depot key; the content host's copy is the
    original, with the filenames encrypted, and needs the key. Falling back on a
    mirror fault
    would silently turn a listing that needs no key into one that does, and the
    operator would find out from a depot that refuses to decrypt rather than
    from a line that says where the bytes came from.

    The archive route is tried before the content host because it needs no third
    party beyond the archive itself and it serves the *same* pre-decrypted
    bytes the mirror does -- so it can stand in for the mirror without
    changing anything about the result.
    """
    if source == "cdn":
        return gmrc.fetch_manifest(depot_id, manifest_id, out=out)
    if source == "archive":
        raw, where, _may_try = _try_archive(depot_id, manifest_id, out, app_id)
        return raw, where
    raw, where, may_try = _try_mirror(depot_id, manifest_id, out)
    if raw:
        return raw, where
    if source != "auto" or not may_try:
        return raw, where
    raw, where, may_try = _try_archive(depot_id, manifest_id, out, app_id)
    if raw:
        return raw, where
    if not may_try:
        return raw, where
    return _try_cdn(depot_id, manifest_id, out)


def _try_mirror(depot_id: int, manifest_id: int, out: str
                ) -> tuple[bytes | None, str, bool]:
    """`(raw, where, may_try_the_next_route)` for the mirror.

    `may_try_the_next_route` is the absence/fault distinction, and it is the
    whole of what `auto` is built on.
    """
    note: list[str] = []
    raw, where = cdn.fetch_manifest(depot_id, manifest_id, out=out, outcome=note)
    if raw:
        return raw, where, False
    absent = bool(note) and note[0] == cdn.MIRROR_MISSING
    return None, where, absent


def _try_archive(depot_id: int, manifest_id: int, out: str, app_id: int
                 ) -> tuple[bytes | None, str, bool]:
    """`(raw, where, may_try_the_next_route)` for the archive route.

    With no app id there is no archive URL to build -- the route is keyed by
    the app, and a depot id does not imply it. That is **not** an absence, so
    the flag is `True`: a caller with another route should try it, rather than
    stopping because a route it could not even attempt had nothing.
    """
    if not app_id:
        return None, "", True
    note: list[str] = []
    raw, where = cdn.fetch_manifest(depot_id, manifest_id, out=out,
                                    mirrors=cdn.ARCHIVE_MIRRORS, outcome=note,
                                    app_id=app_id)
    if raw:
        return raw, where, False
    absent = bool(note) and note[0] == cdn.MIRROR_MISSING
    return None, where, absent


def _try_cdn(depot_id: int, manifest_id: int, out: str
             ) -> tuple[bytes | None, str]:
    """The content host. The last route, and the only one with a request code in it."""
    log.note(f"no route had depot {depot_id} manifest {manifest_id}; "
             "asking the content host instead")
    return gmrc.fetch_manifest(depot_id, manifest_id, out=out)


def _route(source: str, app_id: int = 0
           ) -> Callable[[int, int, str], tuple[bytes | None, str]]:
    """The chosen route, as the `(depot, manifest, out)` callable `cdn` wants."""

    def get(depot: int, manifest: int, out: str = "") -> tuple[bytes | None, str]:
        return fetch_manifest(depot, manifest, out, source, app_id)

    return get


def manifest_listing(out: str, sidecars: dict[int, Path] | None = None,
                     source: str = "auto", app_id: int = 0,
                     ) -> Callable[[int, int, str], tuple[list[str], str]]:
    """A depot's own file listing, for `plan.build_plan` to weigh.

    **This is the whole of the module's half of the platform fix**, and it lives
    here rather than in `plan.py` because that module's first line says it does no
    network and no disk. `plan` decides; `fetch` reads.

    A sidecar beside the package wins, then `<out>/.zaku/depotcache/`, then the
    mirror -- so a run that has fetched a depot once never asks again. Nothing but
    the manifest is fetched: the listing is paths and sizes, so a foreign-platform
    depot is identified before a single content byte moves.

    **`sidecars` is the package's own manifests, keyed by depot.** It is the one
    that was missing: the download path had always preferred the package's
    manifest (`_manifest_for`), so a package that shipped its manifests was
    fetched from them -- but the *listing* that decides which depots are for
    another platform went to the mirror instead, and a mirror that is down or
    slow answers "I do not have it", which reads as "this depot's contents are
    unknown" and keeps a depot that the package could have placed exactly. That
    is the 1.26 GiB of Higurashi Ch.3 content that came down for a Windows
    folder, and the fix is to read what was shipped before asking anyone.

    **No `out`, no listing.** `cdn.read_manifest` resolves a sidecar as
    `<out>/<depot>_<manifest>.manifest`, and `Path("")` is `.`, so an empty
    `out` would adopt a manifest sitting in the working directory and then reach
    the network with no cache to put the answer in. Every CLI path defaults
    `--out`, so this is the library caller and nothing else; it gets the
    fail-open answer instead.

    **That branch is the one guard in this change that cannot be shown red, and
    the reason is worth recording rather than papering over.** Every mutation of
    it turns a sidecar lookup into a mirror request, and on a host where the
    mirror has no such build the answer is the same empty listing -- so the
    checks either stay green or, worse, quietly start using the network. The
    check on it asserts the answer and the reason; what is not proved by mutation
    is the *absence of the network call*, which needs a host with a matching
    manifest in the working directory to be observable at all.
    """
    if not out:
        return lambda depot, manifest, key: ([], "no --out, so no manifest")

    by_depot = dict(sidecars or {})
    route = _route(source, app_id)

    def listing(depot: int, manifest: int, key_hex: str) -> tuple[list[str], str]:
        entries, why = cdn.read_manifest(
            depot, manifest, key_hex, out, sidecar=by_depot.get(int(depot)),
            fetch=route)
        return [entry.path for entry in entries.values()], why

    return listing


def _try_entitlement(package: provider_mod.Package, options: Options) -> str:
    """Attempt to key the blocked depots. Returns what happened, for the report.

    Never fatal. The whole point is that a depot without a key is reported rather
    than attempted, so this returning False must not abort the run -- it just
    means those depots stay blocked.
    """
    if options.entitlement_mode == "off":
        return "skipped (--entitlement off)"
    ok, why = entitlement.ensure(
        package,
        install_missing=(options.entitlement_mode == "on"),
        steam_root=options.steam_root,
    )
    return why


def _destination(root: Path, plan: plan_mod.Plan) -> Path:
    """Where this game's files go. `<out>/<installdir>`, sanitised twice.

    `plan.installdir` has already refused anything with a separator in it; the
    `safe_segment` call here is the belt to that braces, because this value came
    off the network and goes straight into a path that a download then writes tens
    of gigabytes into.
    """
    from zakuro_cli import safe_component
    folder = safe_component(plan.installdir, f"app_{plan.appid}")
    return Path(root) / folder


# --------------------------------------------------------------------- run

def _stopped(cancel) -> bool:
    """Has a stop been asked for? Accepts an Event, a callable, or nothing.

    `Context.cancel` is a `threading.Event`; the download layers poll a plain
    callable. Normalising once here is cheaper than remembering which is which at
    each call site -- and the mismatch is invisible until the first depot, which is
    after the key has been resolved and the destination created.

    A job bound on this thread counts as a stop even when `cancel` is None. The UI
    submits through `JobManager`, which keeps its stop flag on the job rather than
    in the `cancel` argument, so a fetch driven from a queued job would otherwise
    run its full download past a cancel the job had already accepted.
    """
    if cancel is not None and _call_cancel(cancel):
        return True
    job = jobs_mod.current()
    return job.stop_requested() if job is not None else False


def _call_cancel(cancel) -> bool:
    """Read one stop source that may be an Event or a plain callable."""
    if hasattr(cancel, "is_set"):
        return bool(cancel.is_set())
    try:
        return bool(cancel())
    except TypeError:
        return False


def _job():
    """The job bound to this thread, or None.

    Read rather than passed down. `run_one` is reached from three callers: `zaku
    get` in the foreground, `zaku plan`, and a queued job. Threading a `Job`
    argument through all three to serve the last one is how a second caller ends up
    with a fetch that reports nothing. `jobs.current` is the thread-local the queue
    already binds, so the console path resolves to None and changes nothing.
    """
    return jobs_mod.current()


# A package downloaded from Ryuu or Hubcap, or a local `.zip`, is unpacked into a
# directory this tool made. `Package.release` is what removes it, and the caller
# has to call it: `package.manifests` holds paths *into* that directory, so
# cleaning up as the provider returns deletes the sidecars the download is about
# to plan against. That is why this is a release at the *end* of the run and not
# a `finally` around the unpack.
#
# Thread-local rather than threaded through, for the same reason as `_job` above:
# `run_one` is reached from three callers and a fifth positional argument is how a
# second caller ends up with a fetch that leaks. `functools.wraps` because two
# checks read `run_one`'s source and `inspect.getsource` follows `__wrapped__`,
# so the decorator is invisible to them and the body they are matching on does
# not move.
_held = threading.local()


def _hold(package: provider_mod.Package) -> None:
    """Hand a package to the enclosing `run_one` to release when it finishes."""
    stack = getattr(_held, "packages", None)
    if stack is None:
        stack = _held.packages = []
    stack.append(package)


def _releases_package(fn):
    @wraps(fn)
    def wrapper(appid, options, *, emit=None, cancel=None):
        try:
            return fn(appid, options, emit=emit, cancel=cancel)
        finally:
            stack = getattr(_held, "packages", None)
            while stack:
                stack.pop().release()
    return wrapper


def _phase(job, name: str) -> None:
    """Move a bound job to `name`. A no-op with no job."""
    if job is not None:
        job.set_phase(name)


def _progress(job, done: int, total: int) -> None:
    """Report bytes against a total. A no-op with no job."""
    if job is not None:
        job.set_progress(int(done), int(total))


@_releases_package
def run_one(appid: int, options: Options, *, emit=None,
            cancel=None) -> Outcome:
    """One app, start to finish. Never raises; the outcome carries the reason."""
    outcome = Outcome(appid=appid)
    job = _job()
    _phase(job, "fetching the package")
    package = fetch_package(appid, options)
    _hold(package)

    # App info is optional, and silently falling back is worse than trying.
    # The manifest id and the sidecar already decide the download; app info only
    # adds the depot names, `oslist` and the current public manifest, and the
    # sidecar supersedes the last of those. So its absence is a note, not a failure
    # -- but "could not reach Steam" and "Steam is not installed" are different
    # answers and the second one means `oslist` filtering will be guesswork.
    app_info = None
    try:
        if not options.use_app_info:
            raise steamcmd.SteamCmdMissing(
                "not asked for; pass --app-info to use it")
        app_info = steamcmd.app_info_print(appid)
    except steamcmd.SteamCmdMissing as exc:
        log.note(f"no app info for {appid}: {exc}. Planning from the package "
                 "alone, so platform filtering falls back to depot names.")
    except Exception as exc:  # noqa: BLE001 - appinfo is an enrichment here
        log.note(f"no app info for {appid} ({exc}); planning from the package "
                 "alone, so platform filtering is guesswork")

    _phase(job, "building the plan")
    plan = build(package, options, app_info)
    outcome.name = plan.name
    outcome.dest = str(_destination(Path(options.out), plan))
    outcome.package_source = package.source

    # Said once, out loud, and on the plan rather than only in the child's argv.
    # `--connections` and `--max-threads` are one knob under two names, and a
    # silent choice between them is the thing to avoid: the operator set a number
    # and needs to know which one the process is using.
    limit = thread_limit(options)
    if limit > 0:
        named = "--max-threads" if options.max_threads > 0 else "--connections"
        outcome.note = (f"{limit} concurrent download(s), from {named}")
        log.note(f"concurrency: {limit} (-max-downloads, from {named})")

    if options.dry_run:
        outcome.ok = True
        _phase(job, "would download")
        _progress(job, 0, plan.total_size)
        # Appended, not assigned: a dry run is a rehearsal, so it reports what a
        # real run would do -- including the concurrency the real run would use.
        outcome.note = "; ".join(x for x in
                                 (outcome.note, "dry run; nothing was downloaded")
                                 if x)
        outcome.depots_blocked = [d.depot_id for d in plan.blocked]
        outcome.depots_suspect = [d.depot_id for d in plan.suspect]
        # `would_fetch` rather than `depots_ok`: on a dry run nothing was fetched,
        # and reusing the success field is how "0 files, 0 B" ends up printed as
        # though it were a result.
        outcome.would_fetch = [d.depot_id for d in plan.fetchable]
        if emit:
            emit({"kind": "plan", "package": package.to_dict(),
                  "plan": plan.to_dict(), "outcome": outcome.to_dict()})
        return outcome

    # Step 3, before the CDN is touched.
    blocked = [d.depot_id for d in plan.blocked]
    if blocked:
        _phase(job, "asking Steam for depot keys")
        log.warn(f"{len(blocked)} depot(s) have a manifest but no usable key: "
                 + ", ".join(str(d) for d in blocked))
        why = _try_entitlement(package, options)
        log.note(f"entitlement: {why}")
        outcome.note = why
        # Re-resolve: the entitlement step may have written keys.
        if "already keyed" in why:
            plan = build(package, options, app_info)

    outcome.depots_blocked = [d.depot_id for d in plan.blocked]
    outcome.depots_suspect = [d.depot_id for d in plan.suspect]

    _phase(job, "resolving depot keys")
    resolution = keys_mod.resolve(
        plan=package.parsed(),
        keys_file=options.keys_file or (str(package.keys_file) if package.keys_file else ""),
        depotkey=options.depotkey,
        wanted=[d.depot_id for d in plan.depots],
        config_vdf=options.config_vdf,
        use_config_vdf=options.use_config_vdf,
        use_keydb=options.use_keydb,
        use_manifesthub=options.use_manifesthub,
        allow_suspect=options.allow_suspect,
    )
    keys_mod.attach_flag_key(resolution, options.depotkey,
                             [d.depot_id for d in plan.fetchable])

    target = _destination(Path(options.out), plan)
    try:
        target.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        outcome.error = f"could not create {target}: {exc}"
        if emit:
            emit({"kind": "result", "outcome": outcome.to_dict()})
        return outcome

    log.rule(f"downloading into {target}")
    journal = run_log(Path(options.out), appid) if options.log_run else None
    if journal:
        outcome.run_log = str(journal)
    log_event(journal, {"at": time.time(), "event": "start", "appid": appid,
                        "name": plan.name, "dest": str(target),
                        "package": package.source})

    # Every depot gets one process. `-manifestfile` is single-valued, so batching
    # them would hand each depot the same manifest.
    keys_file: Path | None = None
    wanted = [row for row in plan.depots
              if not row.skipped
              and resolution.usable(row.depot_id,
                                    allow_suspect=options.allow_suspect)]
    if wanted:
        keys_file = _write_keys(Path(options.out), plan, resolution, options, package)

    # The denominator is set before the first depot so the bar is measured against
    # something from the first frame rather than sitting at zero and then jumping.
    # `report` hands back the whole destination's size, which accumulates across
    # depots because they all write into the same `target`, so one counter serves
    # the whole run instead of resetting per depot.
    total = plan.total_size
    _phase(job, f"downloading {len(wanted)} depot(s)")
    _progress(job, 0, total)
    report = (lambda size: _progress(job, size, total or size)) if job else None

    # Each depot's own report, keyed by depot id, and only for the depots that came
    # back clean. This is what the build record is written from once the run
    # finishes, so it is collected here rather than reconstructed afterwards from a
    # log file the next run will overwrite.
    fetched: dict[int, dict[str, Any]] = {}
    # Depots this run actually handed to the downloader. Counted separately from
    # `depots_ok`, which also holds the ones a previous run finished -- a build
    # record is written by a fetch, and re-writing it on a visit would put a second
    # line in `library.jsonl` for a run that moved no bytes.
    downloaded = 0

    for row in plan.depots:
        if row.skipped:
            log.note(f"depot {row.depot_id}: skipped, {row.skipped_reason}")
            log_event(journal, {"at": time.time(), "event": "skipped",
                                "depot": row.depot_id, "why": row.skipped_reason})
            continue
        if _stopped(cancel):
            outcome.cancelled = True
            outcome.note = (outcome.note + "; stopped").strip("; ")
            log_event(journal, {"at": time.time(), "event": "stopped"})
            break
        if not resolution.usable(row.depot_id, allow_suspect=options.allow_suspect):
            log.warn(f"depot {row.depot_id}: no usable key "
                     f"({resolution.state(row.depot_id)}); not downloaded")
            log_event(journal, {"at": time.time(), "event": "no_key",
                                "depot": row.depot_id,
                                "state": resolution.state(row.depot_id)})
            continue

        # Step 5: the manifest, before the process. Fetching it first means a
        # depot nobody can read is reported in a second rather than after a
        # multi-gigabyte download of nothing.
        manifest_file, manifest_source = _manifest_for(row, Path(options.out),
                                                       options.manifest_source,
                                                       appid)
        if not manifest_file:
            why = (f"depot {row.depot_id}: no manifest for build "
                   f"{row.manifest_id} from the package or the mirror")
            log.warn(why)
            outcome.depots_failed.append({"depot": row.depot_id, "why": why})
            log_event(journal, {"at": time.time(), "event": "no_manifest",
                                "depot": row.depot_id,
                                "manifest": row.manifest_id})
            if not options.keep_going:
                outcome.error = why
                break
            continue

        # **Finished in a previous run, at this same build?** Checked after the
        # manifest and before the process, because the record is not trusted on
        # its own: what decides the skip is a *census* of every file the manifest
        # names, and that needs the manifest. One `stat` per file, no hashing --
        # "recorded as done" and "still on disk" are different claims and only the
        # second is worth anything after a folder has been edited by hand.
        #
        # `--validate` turns it off. That flag is what somebody types when they do
        # not believe the folder, and a skip that ignored it would answer a
        # question nobody asked.
        #
        # `expected` has to be non-zero too: a manifest this run could not read
        # names no files, and "nothing is missing" out of no files is not a
        # finished depot.
        if not options.validate:
            done = checkpoint_mod.completed(options.out, appid, row.depot_id,
                                            row.manifest_id)
            if done is not None:
                census = cdn.tally(row.depot_id, row.manifest_id,
                                   resolution.keys.get(row.depot_id) or "",
                                   target, out=Path(options.out),
                                   verify=False)
                # Two terms, and they are enough. `files` counts the manifest
                # paths present at their recorded size; `expected` is how many
                # the manifest names. A missing file, a truncated one and an
                # `unsafe` path -- one the manifest's own escaping rules refuse
                # -- all leave `files` short, so an equality that holds means
                # every path is really there. `expected` on its own is the trap:
                # an unreadable manifest names nothing, and "nothing is missing"
                # out of no files is not a finished depot.
                if (census["expected"]
                        and census["files"] == census["expected"]):
                    outcome.depots_ok.append(row.depot_id)
                    outcome.files += census["files"]
                    outcome.bytes_on_disk += census["bytes"]
                    # Shaped like `_run_depot`'s report so the build record and the
                    # run log read the same for a depot that was already there as
                    # for one that arrived: `checkpoint` is what says which it was.
                    # `source` stays the manifest's own provenance rather than
                    # becoming "checkpoint", because that column answers where the
                    # build was read from, not who wrote the files.
                    fetched[row.depot_id] = {
                        "depot": row.depot_id, "manifest": row.manifest_id,
                        "role": row.role, "ok": True,
                        "files": census["files"], "bytes": census["bytes"],
                        "seconds": 0.0, "transferred": 0, "refused": "",
                        "code": 0, "cancelled": False, "attempts": 0,
                        "built": str(done.get("built") or ""),
                        "checkpoint": True, "source": manifest_source}
                    log.note(f"depot {row.depot_id}: already complete at "
                             f"manifest {row.manifest_id} "
                             f"({census['files']} files, "
                             f"{human(census['bytes'])}); not fetched")
                    log_event(journal, {"at": time.time(),
                                        "event": "already_done",
                                        "depot": row.depot_id,
                                        "manifest": row.manifest_id})
                    continue
                if census["expected"]:
                    stale = (f"{len(census['missing'])} file(s) are not on disk "
                             f"at their manifest sizes")
                else:
                    stale = ("its manifest could not be read, so the folder "
                             "could not be checked")
                log.note(f"depot {row.depot_id}: recorded as complete, but "
                         f"{stale}; fetching it again")

        origin = resolution.origins.get(row.depot_id) or "unknown"
        log.note(f"depot {row.depot_id} manifest {row.manifest_id} [{row.role}] "
                 f"key from {origin}; manifest from {manifest_source}")
        log_event(journal, {"at": time.time(), "event": "depot_start",
                            "depot": row.depot_id, "manifest": row.manifest_id,
                            "role": row.role, "key_origin": origin,
                            "manifest_source": manifest_source})

        _phase(job, f"depot {row.depot_id} ({row.role})")
        result = _run_depot(row, plan, target, manifest_file, keys_file,
                            resolution.keys.get(row.depot_id) or "", options,
                            cancel, Path(options.out), report)

        downloaded += 1
        outcome.files += result.get("files", 0)
        outcome.bytes_on_disk += result.get("bytes", 0)
        log_event(journal, {"at": time.time(), "event": "depot_done", **result})

        if result["ok"]:
            outcome.depots_ok.append(row.depot_id)
            # Written from what the census measured, not from what the child
            # reported: a resumed run transfers 0 bytes into a depot that is
            # complete, and a record saying so would be skipped forever after.
            checkpoint_mod.mark(options.out, appid, row.depot_id,
                                row.manifest_id, dest=target,
                                files=int(result.get("files") or 0),
                                bytes=int(result.get("bytes") or 0),
                                built=str(result.get("built") or ""))
            # `source` is where the manifest came from -- the package's own
            # sidecar, or the mirror -- which is the fact the record carries about
            # it. Everything else in `result` is what the depot itself reported.
            fetched[row.depot_id] = {**result, "source": manifest_source}
            log.note(f"depot {row.depot_id}: {result['files']} files, "
                     f"{human(result['bytes'])} in {result['seconds']:.1f}s")
            continue

        why = result["why"]
        # A depot the operator stopped is not a depot that failed, and the two have
        # to stay apart: `depotdownloader` reports a cancelled child as `ok: False`,
        # so without this a Ctrl-C during a multi-gigabyte download reads exactly
        # like a corrupt depot -- which is the difference between "press Ctrl-C
        # again" and "re-verify 3 GB you already have". Marked on the entry, and
        # excluded from `outcome.error` below.
        stopped_here = bool(result.get("cancelled"))
        entry: dict[str, Any] = {"depot": row.depot_id, "why": why}
        if stopped_here:
            entry["cancelled"] = True
            outcome.cancelled = True
        outcome.depots_failed.append(entry)
        log.warn(f"depot {row.depot_id}: {why}")
        if not options.keep_going:
            if not stopped_here:
                outcome.error = why
            break

    if job is not None:
        _phase(job, "done")
        final = outcome.bytes_on_disk or job.done
        _progress(job, final, total or final)
    outcome.ok = (not outcome.depots_failed and not outcome.depots_blocked
                  and bool(outcome.depots_ok))
    # Counted over the failures that were not cancellations, for the reason above.
    if not outcome.error and any(not d.get("cancelled")
                                 for d in outcome.depots_failed):
        outcome.error = f"{len(outcome.depots_failed)} depot(s) failed"

    # DepotDownloaderMod's scratch directory goes once the run has actually
    # succeeded, and stays when it has not.
    #
    # It is created under `-dir`, which is the game's own directory, so it is the
    # one thing this tool cannot put under `<out>/.zaku/` with everything else.
    # What is in it is not worth having there: a `depot.config` of 19 bytes for a
    # 249-chunk depot and 90 bytes for a 5,470-chunk one -- so it is a header, not
    # a per-chunk ledger, and a re-run without it re-validates by hashing what is
    # already on disk rather than trusting a record of it. And `staging/`, which is
    # the other half, is nothing but empty directories -- 226 of them for depot
    # 2415011, mirroring the manifest's own directory entries, including the macOS
    # `.app` tree and the Linux-only paths that are not part of a Windows install.
    #
    # Kept on any failure, cancellation or stop, because that is the case it is
    # for: an interrupted run's state belongs to the next attempt. This is also
    # what LuaTools does -- `SteamService.cs` removes the same directory once a
    # download succeeds.
    if outcome.ok:
        outcome.downloader_state_removed = _drop_downloader_state(target)
    else:
        log.note(f"left {target / '.DepotDownloader'} in place: the run did not "
                 f"finish, so the next attempt may want it")

    # Which build this folder now holds. After the run has been decided and only
    # if it succeeded, for the reason in `_write_record`: a record written over a
    # half-finished download is read by `verify` as authority.
    if outcome.ok and downloaded:
        _write_record(appid, outcome, plan, resolution, options, fetched)
        log_event(journal, {"at": time.time(), "event": "record",
                            "appid": appid, "dest": outcome.dest,
                            "depots": list(outcome.depots_ok)})
    elif outcome.ok:
        # Every depot came from the checkpoint. `_write_record` is for the fetch
        # that produced the bytes, and this run moved none: the record already
        # says what the folder holds, and `library.jsonl` is a history of fetches
        # rather than of visits.
        log.note("every depot was already complete, so the build record was left "
                 "as it was")

    # After `outcome.ok` is settled, not before. Written earlier it always logged
    # `ok: false` -- the field's default, because at that point nothing had
    # decided it -- which puts a wrong answer at the end of every successful
    # run's log. A log that contradicts the exit code is worse than no log.
    log_event(journal, {"at": time.time(), "event": "end", "ok": outcome.ok,
                        "error": outcome.error,
                        "depots_ok": outcome.depots_ok,
                        "depots_blocked": outcome.depots_blocked,
                        "failed": outcome.depots_failed})

    if emit and options.emit == "library" and outcome.ok:
        try:
            import acf
            written = acf.emit_library(plan, target, options.library,
                                       steam_root=options.steam_root)
            log.note(f"wrote {written}")
        except Exception as exc:  # noqa: BLE001 - never lose a good download
            log.warn(f"the files are on disk but the library entry failed: {exc}")

    if emit:
        emit({"kind": "result", "package": package.to_dict(),
              "plan": plan.to_dict(), "outcome": outcome.to_dict()})
    return outcome


def run(appids: list[int], options: Options, *, emit=None,
        cancel=None) -> tuple[list[Outcome], int]:
    """Several apps. Each fails alone; the rest carry on.

    A refusal, an unknown id, a provider outage, a missing key -- each fails that
    app alone. A batch that stops at the first problem is a batch that has to be
    re-run to find out how many of the others worked.
    """
    outcomes: list[Outcome] = []
    for index, appid in enumerate(appids, 1):
        log.rule(f"[{index}/{len(appids)}] app {appid}")
        try:
            outcomes.append(run_one(appid, options, emit=emit, cancel=cancel))
        except SystemExit as exc:
            # The tool's own "here is what you should read" channel.
            message = str(exc).strip() or "no message"
            log.error(f"app {appid}: {message}")
            outcomes.append(Outcome(appid=appid, ok=False, error=message))
        except Exception as exc:  # noqa: BLE001 - one app must not end the batch
            log.error(f"app {appid}: {type(exc).__name__}: {exc}")
            outcomes.append(Outcome(appid=appid, ok=False,
                                    error=f"{type(exc).__name__}: {exc}"))

    return outcomes, summarise(outcomes)


def summarise(outcomes: list[Outcome]) -> int:
    """One exit code for a whole batch, most specific thing that went wrong."""
    if any(o.ok for o in outcomes) and all(o.ok for o in outcomes):
        return OK
    # A stop is reported as `STOPPED` only when nothing actually went wrong, for
    # the same reason `depotdownloader` treats `cancelled` as subordinate to `ok`:
    # in a batch, "re-run these" and "these are done" have to be different answers,
    # and a depot that failed is not "done" however the operator stopped. So a
    # genuine failure still reports FAILED even alongside a stop.
    #
    # This branch is why `Outcome.cancelled` exists. A stop used to be recorded
    # only as "; stopped" appended to `note`, which no summariser could read --
    # so `STOPPED = 130` was documented in this module's docstring and in the
    # README, and never returned by anything.
    if any(o.cancelled for o in outcomes) and not _anything_failed(outcomes):
        return STOPPED
    if any(o.depots_blocked for o in outcomes) and any(o.depots_failed for o in outcomes):
        return FAILED
    if any(o.depots_blocked for o in outcomes):
        return NO_KEY
    # Over `any(o.error)`, because `summarise` reads `Outcome`s rather than running
    # them: a caller that builds one itself -- a UI, which is what this contract
    # exists for -- can hold a failed depot without having set `error` for it.
    # Answering 3 there would say "nothing was fetchable" about a run that fetched
    # something and lost it.
    if _anything_failed(outcomes):
        return FAILED
    return NOTHING_FETCHABLE


def _anything_failed(outcomes: list[Outcome]) -> bool:
    """Did anything go wrong, as opposed to merely being stopped?

    Deliberately narrow. A depot blocked for want of a key is not a failure, it is
    the documented `NO_KEY` case. A depot marked `cancelled` is not a failure
    either -- the operator asked for that -- so a run stopped part-way through a
    depot still reads as stopped rather than as broken.
    """
    return (any(o.error for o in outcomes)
            or any(not d.get("cancelled")
                   for o in outcomes for d in o.depots_failed))


def human(count: int) -> str:
    """A size a person can read. Kept local rather than imported from the CLI,
    because `zakuro_cli` imports this module and a cycle is worse than six
    lines."""
    step = 1024.0
    value = float(max(int(count), 0))
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if value < step or unit == "TiB":
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.2f} {unit}"
        value /= step
    return f"{value:.2f} TiB"


def free_bytes(path: Path) -> int | None:
    """Free space on the volume holding `path`. None when it cannot be told."""
    probe = Path(path)
    while not probe.exists() and probe.parent != probe:
        probe = probe.parent
    try:
        return shutil.disk_usage(probe).free
    except OSError:
        return None


def env_connections() -> int:
    """`ZY_CONNECTIONS`, or 0 when it is not set.

    0 rather than `DEFAULT_CONNECTIONS`, and that is the whole point of it: 0 is
    the one value that means "the operator did not ask", so it can be told apart
    from "asked for 4" and the downloader's own default left alone. Returning 4
    here made the flag indistinguishable from its own default.
    """
    raw = os.environ.get("ZY_CONNECTIONS", "").strip()
    return int(raw) if raw.isdigit() and int(raw) > 0 else 0


def thread_limit(options: Options) -> int:
    """The concurrency one download asks for, or 0 to leave it alone.

    `--connections` and `--max-threads` are the same knob under two names: both
    reach DepotDownloaderMod's `-max-downloads` (or `-maxthreads` on upstream,
    chosen by `Version.thread_flag`), so they are resolved here rather than each
    trying to set it.

    `--connections` used to be parsed, stored in `Options.connections` and then
    never forwarded to anything at all. A flag that silently does nothing is
    never the outcome this repo ships -- the operator sets a number, watches the
    download run at the default speed, and has no way to tell that the number was
    ignored.

    `--max-threads` wins when both are given, and the caller is expected to say
    which one it used rather than picking quietly.
    """
    if options.max_threads > 0:
        return options.max_threads
    try:
        return max(0, int(options.connections or 0))
    except (TypeError, ValueError):
        return 0


# ------------------------------------------------------------------ run log

def _work_dir(out: Path | str, *parts: str) -> Path:
    """`<out>/.zaku/...` -- everything a run needs that is not a game file.

    One function, so the three places that used to disagree cannot drift again.
    The run log, the manifest cache and the downloader's own per-depot logs all
    belong under the `--out` root, and none of them belongs inside the game
    directory: a depot's contents are what the operator pointed `--out` at, and
    anything else written there is something they have to delete before handing
    the folder to a launcher, a patcher or anybody else. The keys file matters
    most -- it holds every depot key in the run, in plaintext, and a game's own
    directory is the one place it gets copied to a USB stick or a screenshot.

    `out` is the `--out` root rather than the game's directory, so two games
    downloaded into one library share the cache without sharing a namespace.
    """
    return Path(out).expanduser().joinpath(".zaku", *parts)


def _depot_log(out_root: Path | str, depot_id: int) -> Path:
    """Where DepotDownloaderMod writes its own log for one depot.

    Named by depot rather than stamped, because `-log_to` overwrites: one file per
    depot holds this attempt, and the run log beside it holds every attempt.
    """
    return _work_dir(out_root, "logs", f"dd-{int(depot_id)}.log")


DOWNLOADER_STATE = ".DepotDownloader"


def _drop_downloader_state(target: Path | str) -> bool:
    """Remove DepotDownloaderMod's scratch directory from a finished game folder.

    Returns whether anything was removed. Called only once a run has succeeded --
    see the note at the call site for why that is the condition, and what is
    actually in the directory.

    `shutil.rmtree` on a path this tool did not create is the one genuinely
    destructive thing in the download path, so it is narrow on purpose: the name
    is fixed, the caller has already established the run succeeded, and a failure
    is reported rather than raised. A game folder that legitimately contained a
    `.DepotDownloader` of its own would be the one thing this could destroy, and
    nothing in Steam's depot layout uses that name for anything else.
    """
    path = Path(target).expanduser() / DOWNLOADER_STATE
    if not path.is_dir():
        return False
    try:
        shutil.rmtree(path)
    except OSError as exc:
        log.warn(f"could not remove {path}: {exc}")
        return False
    log.note(f"removed {path}: the download finished, so the downloader's "
             f"resume state is not needed")
    return True


def run_log(out: Path | str, appid: int) -> Path | None:
    """A per-app JSONL log under `<out>/.zaku/logs`, `0600` on POSIX.

    Named with a timestamp so a re-run does not overwrite the record of the last
    one -- the point of a log is that it survives the next attempt, and a download
    that failed and was retried is exactly the pair you want to compare.

    `0600` because the file records which depots, manifests and builds were
    fetched for this account, which is a history rather than a credential. Key
    *values* are never written.

    `None` if it cannot be opened -- not `Path("")`, which is `Path(".")`, truthy
    and existing, so `if journal:` would write a log into the current directory.
    """
    stamp = time.strftime("%Y%m%d-%H%M%S")
    target = _work_dir(out, "logs", f"{appid}-{stamp}.jsonl")
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.touch()
        if os.name != "nt":
            os.chmod(target, stat.S_IRUSR | stat.S_IWUSR)
    except OSError as exc:
        log.warn(f"could not open a run log at {target}: {exc}")
        return None
    return target


def log_event(path: Path | str | None, event: dict[str, Any]) -> None:
    """Append one event. Never fatal: a run log that breaks a download is worse
    than no run log, so every failure here is swallowed after a warning."""
    if not path:
        return
    try:
        with Path(path).open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(event, default=str) + "\n")
    except (OSError, TypeError, ValueError) as exc:
        log.warn(f"could not write to the run log: {exc}")


# --------------------------------------------------------------- one depot

def _manifest_for(row: plan_mod.DepotPlan, out: Path,
                  source: str = "auto",
                  app_id: int = 0) -> tuple[Path | None, str]:
    """The manifest file for one depot, from a sidecar or from the mirror.

    `(None, "")` when there is no manifest anywhere. `None` and not `Path("")`:
    `Path("")` is `Path(".")`, which is truthy and `exists()`, so a sentinel built
    from it passes every `if not path` check in this file and then hands the
    downloader a directory.

    The sidecar wins when both exist: it came with the package and is what the
    plan was built against, so its manifest id and the one being fetched are
    guaranteed to be the same build. A mirror is only consulted when the provider
    shipped nothing -- and "a mirror" here is whichever route the operator chose,
    so the download and the plan that produced it cannot disagree about where a
    manifest came from.
    """
    if row.sidecar is not None and Path(row.sidecar).is_file():
        return Path(row.sidecar), f"package {Path(row.sidecar).name}"

    raw, where = fetch_manifest(row.depot_id, row.manifest_id, str(out), source,
                                app_id)
    if not raw:
        return None, ""
    cached = Path(cdn.cache_dir(out)) / cdn.manifest_name(row.depot_id,
                                                          row.manifest_id)
    return cached, where


def _depot_for(row: plan_mod.DepotPlan, appid: int) -> appinfo_mod.Depot:
    """The `appinfo.Depot` shape DepotDownloaderMod's argv builder wants.

    Built from the plan rather than from Steam, because the plan is the
    authority here: it holds the manifest id the package asked for, which is the
    one being fetched.
    """
    return appinfo_mod.Depot(depot_id=int(row.depot_id),
                             manifest_id=int(row.manifest_id),
                             name=row.role,
                             oslist="",
                             branch="")


def _write_keys(out_root: Path, plan: plan_mod.Plan, resolution, options,
                package: provider_mod.Package) -> Path | None:
    """The `-depotkeys` file for this run, `0600` where that means anything.

    One file for every depot in the run rather than one per depot, because the
    flag is single-valued. Written in DepotDownloaderMod's own `depot;key` line
    format, not as a VDF -- a VDF is what the first version of this wrote, and
    the downloader accepted the flag and then failed per-depot with "Invalid
    depot key line", which is a very late place to learn the format.

    Only depots this run is actually going to download get a line. A key for a
    depot that is not being fetched widens what a single process can reach for no
    benefit, and the point of writing the file per run is that it contains
    exactly this run's keys.

    `None` when there is nothing to write -- never `Path("")`, which is
    `Path(".")`: truthy, existing, and a directory.

    Under `<out>/.zaku/keys` rather than a temp dir because a resumed run has to
    find the same file, and because that directory is created `0700` on POSIX.
    It used to go under the **game's** own directory, which put every depot key
    in the run in plaintext inside the folder the operator is going to patch,
    launch and hand around. `_work_dir` is why that cannot come back.
    """
    lines = []
    for row in plan.depots:
        if row.skipped:
            continue
        if not resolution.usable(row.depot_id,
                                 allow_suspect=options.allow_suspect):
            continue
        key = resolution.keys.get(row.depot_id) or ""
        if key:
            lines.append(f"{int(row.depot_id)};{key}")
    if not lines:
        return None
    try:
        secret = _work_dir(out_root, "keys", f"keys-{plan.appid}.txt")
        secret.parent.mkdir(parents=True, exist_ok=True)
        dd.write_keys_file(secret, lines)
        if os.name != "nt":
            os.chmod(secret.parent, stat.S_IRUSR | stat.S_IWUSR | stat.S_IXUSR)
            os.chmod(secret, stat.S_IRUSR | stat.S_IWUSR)
    except OSError as exc:
        log.warn(f"could not write a depotkeys file: {exc}")
        return None
    return secret


def _write_record(appid: int, outcome: Outcome, plan: plan_mod.Plan,
                  resolution: keys_mod.Resolution, options: Options,
                  fetched: dict[int, dict[str, Any]]) -> None:
    """Say which build this folder holds, in the folder and in the history.

    **`Zakuinfo.txt` and one line of `library.jsonl`, from the fetch that
    produced the bytes.** This function used not to exist, and its absence was a
    silent failure on this whole route: `zaku get` and `zaku auto` are the primary
    ways a game arrives, and neither wrote a build record, so a folder fetched by
    either had nothing for `zaku verify` to check, nothing for the page's Games
    panel to list -- that panel reads `library.latest()` -- and nothing in
    `zaku library` to show. The record was written only by `zaku luatools`, whose
    loop does not come through here.

    **Only after a clean run, and only the depots that came back `ok`.** A record
    is a claim about what is on disk; written after a partial fetch it would name a
    build that is not there and be read by `verify` as authority. A missing file
    says nothing and costs one re-download.

    **Never fatal.** Same rule as the `luatools` half: a filesystem that will not
    take the write must not turn a download that succeeded into a failed command.
    Every failure is a warning naming the path, and the run still reports success,
    because it did.

    The sizes come from `cdn.tally` against what is on disk, not from a manifest
    the fetch may not have parsed -- "the folder is 53 GiB" and "the manifest says
    53 GiB" are different claims and only the first survives a resume. `transferred`
    is what the downloader reported crossing the network, which is lower whenever
    the depot is compressed; both numbers are kept because one answers "how much
    room" and the other answers "how much bandwidth".
    """
    entries: list[buildinfo.DepotEntry] = []
    transferred = 0
    for row in plan.depots:
        result = fetched.get(row.depot_id)
        if result is None:
            continue
        transferred += int(result.get("transferred") or 0)
        entries.append(buildinfo.DepotEntry(
            depot_id=row.depot_id,
            manifest_id=row.manifest_id,
            # The sidecar's own header when the package carried one, else what the
            # census measured -- the same precedence `luatools` uses, so the two
            # routes produce records that can be read the same way.
            size_on_disk=int(row.size_on_disk or result.get("bytes") or 0),
            built=str(result.get("built") or ""),
            # Empty, and correctly so: a depot's name comes from app info, which
            # this route does not read unless `--app-info` was passed. A blank
            # column says "not known", which is the truth; a guessed one would not
            # be.
            name="",
            source=str(result.get("source") or ""),
        ))
    if not entries:
        return

    # **Counted over the depots this run used, and only those.**
    # `Resolution.origins` is keyed by depot and covers everything the key
    # database holds -- 190,459 entries on this machine -- so counting it
    # wholesale puts a figure in a record that describes a 6-depot fetch as having
    # taken its keys from 190,465 sources. A record is a claim about this fetch,
    # and that one was wrong by five orders of magnitude in its largest term while
    # looking entirely plausible. Found by running the tool; the fixture that
    # should have caught it passes `use_keydb=False`, which is exactly the
    # condition under which the database is never consulted.
    used = {entry.depot_id for entry in entries}
    by_origin: dict[str, int] = {}
    for depot_id, origin in (resolution.origins or {}).items():
        if int(depot_id) not in used:
            continue
        by_origin[origin] = by_origin.get(origin, 0) + 1

    try:
        from zakuro_cli import VERSION           # late: the CLI imports this module
    except Exception:                             # noqa: BLE001
        VERSION = ""
    record = buildinfo.Record(
        appid=appid,
        name=outcome.name or plan.name or "",
        branch=options.branch or appinfo_mod.DEFAULT_BRANCH,
        # 0, and deliberately so: app info is not read on this route unless
        # `--app-info` was passed, and a depot/manifest pair is the identity. See
        # `buildinfo`'s note on why a buildid is not it.
        buildid=0,
        fetched_at=buildinfo.now(),
        dest=outcome.dest,
        depots=entries,
        size_on_disk=outcome.bytes_on_disk,
        transferred=transferred,
        key_origins=by_origin,
        tool_version=VERSION,
    )
    try:
        written = buildinfo.write(Path(outcome.dest), record)
    except (OSError, safepath.Outside) as exc:
        log.warn(f"could not write the build record {outcome.dest}/"
                 f"{buildinfo.INFO_NAME}: {exc}. The download is unaffected; "
                 f"only the note saying which build it is.")
        return
    log.note(f"wrote {written.name}: {appid}, {len(entries)} depot(s), manifest "
             + ", ".join(str(e.manifest_id) for e in entries[:4]))

    # The folder-local record is the identity of the build; this is the history of
    # the machine that fetched it, which is what the page's Games panel reads and
    # what survives the folder being moved or deleted. Separate, and never above
    # the line that writes the folder's own record.
    try:
        library.append(library.Entry.from_buildinfo(record))
    except Exception as exc:                             # noqa: BLE001
        log.warn(f"could not append to the build history: {type(exc).__name__}: "
                 f"{exc}. The download and its own record are unaffected.")


def _tool_name(options: Options) -> str:
    """The downloader's own name, for a message about the downloader.

    Falls back to locating it, because most runs do not pass
    `--depotdownloader` and `Path("").name` is the empty string -- which would
    produce a message that starts with a space and then a verb.
    """
    if options.depotdownloader:
        return Path(options.depotdownloader).name
    try:
        return " + ".join(Path(part).name for part in dd.locate_any() if part)
    except dd.DepotDownloaderMissing:
        return "DepotDownloaderMod"


def _attempt_depot(row: plan_mod.DepotPlan, plan: plan_mod.Plan, target: Path,
                   manifest_file: Path, keys_file: Path | None, key_hex: str,
                   options: Options, cancel, out_root: Path,
                   on_bytes=None, force_validate: bool = False) -> dict[str, Any]:
    """One *attempt* at one depot through DepotDownloaderMod, never raising.

    The return is one dict rather than the driver's own dataclass because it goes
    straight into the run log, and a dataclass would have to be converted at the
    one place where a serialization bug would be invisible.

    `out_root` is the `--out` root, and it is here for two reasons that used to
    be one wrong one: it is where the manifest cache lives, so the census reads
    the build this run already fetched, and it is where the downloader's own log
    goes. That log used to be written into the game's directory.

    `on_bytes` is the caller's byte-progress hook, forwarded to the downloader so a
    bound job watches the transfer rather than sitting still until the depot ends.
    It receives the destination's size, which accumulates across depots because
    they share a target directory. Named `on_bytes` rather than `report` because
    the local return value below is the report and a same-named parameter would be
    shadowed by it: the downloader would then have been handed the dict and every
    progress tick would have raised `TypeError: 'dict' object is not callable`,
    which is exactly what happened the first time.

    **The depot key never reaches this function as an argument.** It goes in the
    keys file and the child reads it from there, so the key is not in this
    process's argv, not in the child's argv, and not in `ps` output for any user
    on the box.

    `force_validate` turns `-validate` on for this attempt whatever the operator
    asked for, and the retry path is the only caller that sets it. A child this
    code stopped mid-file leaves it at full length and part-written -- depot files
    are preallocated -- and without `-validate` the next attempt sees the right
    size, skips the file, and reports success over a hole. The census would catch
    that afterwards, as a failure, which is the wrong verdict for a stall that one
    more pass fixes.
    """
    report: dict[str, Any] = {"depot": int(row.depot_id),
                              "manifest": int(row.manifest_id),
                              "role": row.role,
                              "ok": False, "files": 0, "bytes": 0,
                              "seconds": 0.0, "why": "", "refused": "",
                              "code": 0, "cancelled": False, "argv": [],
                              # Set by the three failures a retry cannot fix -- a
                              # missing binary, one the OS will not execute, and
                              # a manifest comparison that disagreed with the
                              # bytes on disk. `_retry_reason` reads it instead
                              # of matching on the message, so improving the
                              # wording cannot silently turn a fatal failure
                              # into a retried one.
                              "fatal": False, "raised": False, "log": "",
                              # Set when the child produced nothing for
                              # `depotdownloader.STUCK_TIMEOUT` and was stopped.
                              # Read by `_retry_reason` instead of matching a
                              # message: a stall is retryable and its tail says
                              # nothing about why.
                              "stuck": False}

    started = time.time()
    try:
        # Resolved here so `--username` actually reaches the child. Left to
        # `download_depot` it would fall through to the environment and the file,
        # and the flag would be one more thing accepted and silently ignored --
        # which is worse than not having it, because the operator would believe
        # they were fetching as one account and would be fetching as another.
        creds = steamcmd.Credentials.read(options.username, options.password)
        result = dd.download_depot(
            int(plan.appid), _depot_for(row, plan.appid), target,
            manifest_file=manifest_file,
            keys_file=keys_file,
            creds=creds,
            app_token=plan.tokens.get(int(row.depot_id), ""),
            exe=Path(options.depotdownloader) if options.depotdownloader else None,
            # One knob, two flag names, resolved in `thread_limit`.
            max_threads=thread_limit(options),
            # `-validate` on a resume is not an optimisation, it is the whole
            # mechanism: with `-manifestfile` the tool compares what is on disk
            # against the manifest it was just handed, and without the flag a
            # resumed run skips every existing file, finds nothing wrong, and
            # exits 0 over a half-written directory.
            validate=bool(options.validate) or force_validate,
            cancel=None if cancel is None else cancel,
            # `-cellid` and `-use-lancache` had no route here until
            # `download_depot` grew `extra`. See `Options.extra`.
            extra=options.extra,
            report=on_bytes,
            log_to=str(_depot_log(out_root, row.depot_id)),
        )
    except dd.DepotDownloaderMissing as exc:
        report["why"] = str(exc)
        report["fatal"] = True
        report["seconds"] = time.time() - started
        return report
    except PermissionError as exc:
        # A binary the OS will not execute. Named separately from a generic
        # OSError because the fix is entirely different: nothing about the depot,
        # the key or the manifest is wrong.
        #
        # The name is read off the *located* tool, not off `--depotdownloader`,
        # because that flag is usually empty and `Path("").name` is `""` -- which
        # would produce a message beginning " will not run:".
        report["why"] = (f"{_tool_name(options)} will not run: {exc}. "
                         f"A downloaded executable is the likely cause -- "
                         f"Unblock-File on it, or point --depotdownloader at a "
                         f"build you trust")
        report["fatal"] = True
        report["seconds"] = time.time() - started
        return report
    except Exception as exc:  # noqa: BLE001 - one depot must not end the run
        report["why"] = f"{type(exc).__name__}: {exc}"
        # Not Steam's answer: the spawn, the pipe or this process failed. That
        # is the other half of the transient bucket, so `_retry_reason` retries
        # it -- a `refused` string is only ever set from the child's own output.
        report["raised"] = True
        report["seconds"] = time.time() - started
        return report

    report.update(ok=bool(result.ok), cancelled=bool(result.cancelled),
                  stuck=bool(result.stuck),
                  code=int(result.code), refused=result.refused,
                  argv=list(result.argv), log=result.log_path,
                  seconds=round(result.seconds, 1),
                  transferred=int(result.transferred))
    # The build's own date, read out of the lines already in memory rather than
    # off the log file -- the next run of the same depot overwrites that, so a
    # record built from it would be describing whatever ran last. See
    # `depotdownloader.manifest_dates`, and `Zakuinfo.txt` for what it is for.
    report["built"] = dd.manifest_dates(result.all_lines or []).get(
        int(row.manifest_id or 0), "")

    if result.ok:
        # Counted from the manifest against the directory, not from the child's
        # own summary. The child reports bytes *transferred*, which is 0 for a
        # resumed run that found everything already present -- and "0 files, 0 B"
        # printed over a complete 3.4 GB depot is the same lie as reporting it as
        # a failure. `tally` hashes, so `verified` is a real claim.
        counted = cdn.tally(row.depot_id, row.manifest_id, key_hex, target,
                            out=out_root)
        report["files"] = counted["verified"] or counted["files"]
        report["bytes"] = counted["bytes"]
        report["expected_files"] = counted["expected"]
        report["verified"] = counted["verified"]
        report["missing"] = len(counted["missing"])
        report["wrong"] = len(counted["wrong"])
        if counted["missing"] or counted["wrong"]:
            report["ok"] = False
            report["fatal"] = True
            report["why"] = (
                f"{len(counted['missing'])} file(s) absent and "
                f"{len(counted['wrong'])} present but not matching the manifest, "
                f"after the downloader reported success")
    elif result.stuck:
        # The stall is the reason, and the tail is misleading here: a child that
        # went quiet mid-file ends on whatever it last printed, which is usually a
        # progress line that reads like a working download.
        report["why"] = (f"produced nothing for {dd.STUCK_TIMEOUT:g}s (no output "
                         f"and no new bytes), so it was stopped")
    else:
        report["why"] = result.refused or _tail_reason(result.tail)
    return report


# **How many tries one depot gets, and how long the gaps are.**
#
# DepotDL's shape -- three attempts with `2 s x attempt` between them -- kept
# because it covers the failures that a second ask actually fixes: a chunk stream
# that drops mid-file, a CDN host that answers 502 once, a manifest request that
# times out. All of those arrive as a non-zero exit with no recognised refusal,
# which is the bucket `depotdownloader._refusal` leaves in `why`.
#
# The other direction is the one worth stating: **a refusal is never retried.**
# Steam declining a key, a build or a request code says the same sentence every
# time, so attempts two and three only postpone the message the operator needs,
# and `-validate` re-hashes whatever did arrive in between.
RETRY_ATTEMPTS = 3
RETRY_BACKOFF = 2.0


def _retry_reason(report: dict[str, Any]) -> str:
    """Why this failure may be tried again, or `""` when it must not be.

    Read off the *report*, because `depotdownloader` has already classified the
    child and the classification is the policy:

    - `fatal`, `ok` or `cancelled` -- nothing a second attempt changes.
    - `stuck` -- the child produced nothing for two minutes and was stopped. The
      one failure this code caused on purpose, and the one a second attempt has
      the best chance with: the connection that went quiet is not the one the
      retry opens.
    - a **recognised refusal** (`refused` holding one of Steam's own lines) --
      said the same way every time, so retrying only buries it.
    - an **unrecognised** failure (`why` starting with
      `depotdownloader.UNRECOGNISED`) or one that never reached the child at all
      (`raised`) -- a dropped stream, a 502, a spawn that failed. This is the
      bucket the retry exists for.
    - anything else -- no reason at all, which is what a stand-in result looks
      like rather than what the tool produces (`_refusal` always returns a line
      for a non-zero exit). Reported, not retried.
    """
    if report.get("ok") or report.get("cancelled") or report.get("fatal"):
        return ""
    if report.get("stuck"):
        # Above the refusal check, deliberately. A refusal exits at once and says
        # so, so a run that went silent for two minutes was not refused anything;
        # any refusal-shaped line still in its output is from earlier in the same
        # run, and retrying would be withheld over a message about something that
        # did not stop it.
        return str(report.get("why") or "the downloader stalled")
    why = str(report.get("why") or "")
    if report.get("raised"):
        return why or "the downloader could not be run"
    if why.startswith(dd.UNRECOGNISED):
        return why
    return ""


def _wait_between_attempts(seconds: float, cancel) -> bool:
    """Sleep in slices, so a stop during the wait is still honoured.

    Returns False when the caller stopped, so the loop does not start another
    child process for a run the operator has already cancelled. A plain
    `time.sleep` would have held a Ctrl-C for two seconds and then retried anyway,
    which is the one thing a stop must never do.
    """
    waited = 0.0
    while waited < seconds:
        if cancel is not None and cancel():
            return False
        time.sleep(min(0.25, seconds - waited))
        waited += 0.25
    return True


def _run_depot(row: plan_mod.DepotPlan, plan: plan_mod.Plan, target: Path,
               manifest_file: Path, keys_file: Path | None, key_hex: str,
               options: Options, cancel, out_root: Path,
               on_bytes=None) -> dict[str, Any]:
    """One depot through DepotDownloaderMod, tried again while a retry can help.

    `_attempt_depot` is one pass; this is the policy around it. The signature and
    the return value are unchanged, so every caller and every check that stands
    in for `download_depot` keeps working -- the report simply carries `attempt`
    and `attempts` now, which is how a run log says "this one took three tries".

    A stopping run is checked between attempts as well as inside the child: a
    cancel that arrives while this is waiting must not be followed by another
    process, and the depot's report is returned as it stands.
    """
    report: dict[str, Any] = {}
    attempt = 0
    for attempt in range(1, RETRY_ATTEMPTS + 1):
        # `-validate` is forced on after a stall, and only after one: the stopped
        # child left full-length files that are not finished, and the next attempt
        # would otherwise skip every one of them by size and call the depot done.
        # See `_attempt_depot`'s `force_validate`.
        report = _attempt_depot(row, plan, target, manifest_file, keys_file,
                                key_hex, options, cancel, out_root, on_bytes,
                                force_validate=bool(report.get("stuck")))
        report["attempt"] = attempt
        if attempt >= RETRY_ATTEMPTS:
            break
        reason = _retry_reason(report)
        if not reason:
            break
        wait = RETRY_BACKOFF * attempt
        log.warn(f"depot {report['depot']}: {reason} -- trying again in "
                 f"{wait:.0f}s (attempt {attempt + 1} of {RETRY_ATTEMPTS})")
        if not _wait_between_attempts(wait, cancel):
            break
    report["attempts"] = attempt
    return report


def _tail_reason(tail: str) -> str:
    """A reason from the tail of the child's output.

    DepotDownloaderMod's refusal vocabulary is already mapped by
    `depotdownloader._refusal`, so anything that reaches here is either a crash
    or a message it does not recognise. Reporting the last non-empty line beats
    "exit 1": the difference between "the CDN has no chunk for this build" and
    "that manifest does not exist" is the difference between waiting and moving
    on.
    """
    for line in reversed((tail or "").splitlines()):
        stripped = line.strip()
        if stripped:
            return stripped[:200]
    return "the downloader exited non-zero with no message"


# ------------------------------------------------------------------- raw

def parse_raw_depots(text: str) -> list[tuple[int, int]]:
    """Read a list of `depot:manifest` pairs, one per line or comma-separated.

    This is the whole of the raw route's input. It exists because a depot id and
    a manifest id are the two numbers a download actually needs, and a caller who
    has them -- from a forum post, a manifest dump, another tool -- should not
    have to manufacture a lua to be allowed to use them. Everything the lua would
    have supplied for a *public* fetch is either given here (the pair) or
    optional (a name, a size, `oslist`).

    Accepted, because all four are how these get pasted around:
        4783782:2652132447606849432
        4783782 ; 2652132447606849432
        4783782 2652132447606849432

    `#` starts a comment, so a pasted block with headers survives. Blank lines are
    skipped. A line that is not exactly two positive integers is refused by
    returning nothing for it rather than guessing a split: a misread pair is a
    download of the wrong build, and the caller cannot tell that from a success.
    """
    pairs: list[tuple[int, int]] = []
    seen: set[int] = set()
    for raw_line in (text or "").splitlines():
        line = raw_line.split("#", 1)[0].strip()
        if not line:
            continue
        numbers = re.findall(r"\d+", line)
        if len(numbers) != 2:
            log.warn(f"raw depot line {raw_line.strip()!r} is not a "
                     f"<depot> <manifest> pair; skipped")
            continue
        depot_id, manifest_id = int(numbers[0]), int(numbers[1])
        if depot_id <= 0 or manifest_id <= 0:
            log.warn(f"raw depot line {raw_line.strip()!r} has a zero id; "
                     f"skipped")
            continue
        if depot_id in seen:
            log.warn(f"depot {depot_id} is listed twice; fetching it once")
            continue
        seen.add(depot_id)
        pairs.append((depot_id, manifest_id))
    return pairs


def run_raw(appid: int, depots: list[tuple[int, int]], options: Options, *,
            emit=None, cancel=None) -> Outcome:
    """Fetch explicit `(depot, manifest)` pairs, with no package and no lua.

    **Why this is separate from `run_one` and shares nothing with it.** `run_one`
    builds a `Package`, asks a provider for a lua, builds a `Plan` and resolves
    keys through the whole precedence chain. None of that can answer the question
    "I already have depot 4783782 at manifest 2652132447606849432, fetch it",
    because there is no lua to enumerate from and no package to attach a sidecar
    to. The two numbers *are* the request.

    So this skips straight to the last step `run_one` reaches -- one
    DepotDownloaderMod process per depot -- and reuses `depotdownloader.download`
    unchanged, which is the same driver every other route uses. A depot key, when
    the operator has one, is written to the keys file the same way
    (`--depotkey`, repeatable); without one, an encrypted depot fails with the
    child's own message rather than being pre-emptively refused, because whether a
    depot is encrypted is not knowable before Steam answers.

    Returns an `Outcome` shaped like `run_one`'s so the caller's reporting does
    not need a second code path. `depots_blocked` is always empty here: this route
    has no key resolution to have blocked anything.
    """
    outcome = Outcome(appid=appid)
    if options.dry_run:
        outcome.ok = True
        outcome.would_fetch = [d for d, _ in depots]
        outcome.note = "dry run; nothing was downloaded"
        if emit:
            emit({"kind": "plan", "raw": [[d, m] for d, m in depots],
                  "outcome": outcome.to_dict()})
        return outcome

    dest = Path(options.out).expanduser()
    try:
        dest.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        outcome.error = f"could not create {dest}: {exc}"
        if emit:
            emit({"kind": "result", "outcome": outcome.to_dict()})
        return outcome
    outcome.dest = str(dest)

    keys_file = _write_raw_keys(dest, options, depots)
    creds = steamcmd.Credentials.read(options.username, options.password)
    exe = Path(options.depotdownloader) if options.depotdownloader else None

    ok = 0
    for depot_id, manifest_id in depots:
        if cancel is not None and cancel():
            outcome.cancelled = True
            break
        row = plan_mod.DepotPlan(depot_id=depot_id, manifest_id=manifest_id,
                                 role="content")
        report = _run_depot(row, _RawPlan(appid, options), dest, None,
                            keys_file, "", options, cancel, dest)
        if report.get("ok"):
            ok += 1
            outcome.depots_ok.append(depot_id)
            outcome.files += int(report.get("files", 0))
            outcome.bytes_on_disk += int(report.get("bytes", 0))
        else:
            outcome.depots_failed.append(
                {"depot": depot_id, "manifest": manifest_id,
                 "why": report.get("why", ""), "refused": report.get("refused", "")})
            if not options.keep_going:
                break
        if emit:
            emit({"kind": "depot", "depot": depot_id, "manifest": manifest_id,
                  "ok": bool(report.get("ok"))})

    outcome.ok = ok == len(depots) and not outcome.cancelled
    if not outcome.ok and not outcome.depots_failed and outcome.cancelled:
        outcome.note = "stopped"
    if emit:
        emit({"kind": "result", "outcome": outcome.to_dict()})
    return outcome


class _RawPlan:
    """The handful of attributes `_run_depot` reads off a `Plan`.

    `_run_depot` and `depotdownloader.download_depot` take a `Plan` only to reach
    `plan.appid` and `plan.tokens`; nothing else on it is touched on this path.
    Handing them the real `Plan` would mean building one from a lua this route
    does not have -- which is the thing being avoided -- so this carries the two
    values and no more. Deliberately not a `Plan` subclass: a subclass would
    inherit fields that read as populated (`fetchable`, `blocked`) and would be
    wrong here, and a reader who saw `isinstance(x, Plan)` would be entitled to
    believe them.
    """

    def __init__(self, appid: int, options: Options) -> None:
        self.appid = int(appid)
        self.tokens: dict[int, str] = {}


def _write_raw_keys(dest: Path, options: Options,
                    depots: list[tuple[int, int]]) -> Path | None:
    """A keys file from `--depotkey`/`--keys-file`, or `None`.

    The same two sources `keys.resolve` reads first, without the chain behind
    them: a raw fetch has no lua to draw fallback keys from, so the operator's own
    answer is the whole of what is available. `--depotkey` is a single
    `depot:KEY` or a bare `KEY` applied to every depot the list does not name
    individually -- see `_raw_key_lines`.
    """
    lines = _raw_key_lines(options, depots)
    if not lines:
        return None
    try:
        secret = _work_dir(dest, "keys", "keys-raw.txt")
        secret.parent.mkdir(parents=True, exist_ok=True)
        dd.write_keys_file(secret, lines)
    except OSError as exc:
        log.warn(f"could not write a depotkeys file: {exc}")
        return None
    return secret


def _raw_key_lines(options: Options,
                   depots: list[tuple[int, int]]) -> list[str]:
    """`depot;key` lines for the raw route.

    `--keys-file` is read the same way the lua path reads one, via
    `keys.from_keys_file`, so a key.vdf written for another route works here
    unchanged. `--depotkey` on this route accepts either `depot;HEX`/`depot:HEX`
    (that one depot) or a bare 64-hex key (every depot in the list), because a
    raw list often shares one key and retyping it four times is how a typo gets in.
    """
    resolved: dict[int, str] = {}
    if options.keys_file:
        resolved.update(keys_mod.from_keys_file(options.keys_file))
    flag = (options.depotkey or "").strip()
    if flag:
        if re.fullmatch(r"[0-9a-fA-F]{64,}", flag):
            for depot_id, _ in depots:
                resolved.setdefault(depot_id, flag)
        else:
            parts = re.split(r"[;:]", flag, maxsplit=1)
            if len(parts) == 2 and parts[0].strip().isdigit():
                resolved[int(parts[0].strip())] = parts[1].strip()
            else:
                log.warn(f"--depotkey {flag!r} is neither a depot;KEY pair nor a "
                         f"64-hex key; ignored")
    return [f"{depot_id};{resolved[depot_id]}"
            for depot_id, _ in depots if depot_id in resolved]
