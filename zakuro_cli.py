"""Zakuro-CLI -- download Steam depot contents, addressed by app id or manifest.

Stage one of a three-stage pipeline. This does the downloading: it resolves an
app id, works out which depots and manifests that app has, and fetches them
with SteamCMD or DepotDownloader. Stages two (patch) and three (repack) are
separate programs that take the directory this one produces.

    zaku info 1145360                 # what depots and manifests does it have
    zaku search "hollow knight"       # name -> app id
    zaku probe ./Dota2                # which app is this folder?
    zaku app 1145360                  # SteamCMD: what my licence points at
    zaku depots 1145360               # DepotDownloader: the public manifests
    zaku luatools ./658620.zip        # a LuaTools package, one process per depot
    zaku owned                        # what is in this library
    zaku tools install                # fetch steamcmd + DepotDownloader

**What this will and will not do.** It downloads content that a Steam account is
entitled to. That is the only thing it does: `app_update` and
DepotDownloader both ask Steam whether the session may have a given manifest,
and when the answer is no, that refusal is what gets reported. There is no
licence bypass here, no key redemption, no token forgery, and nothing that
tries to satisfy a check the account fails. If a title will not download, the
useful output is *why*, and this tool's job is to make the reason legible rather
than to work around it.

Structure, and why:

- Every command is `(Context) -> int`. The context carries the flags, the
  credentials, the job queue and the cancel flag. An earlier version of the
  sibling tool in this workspace passed fourteen names down by hand and dropped
  two of them, so nothing failed until a code path that used them ran three
  phases later. One object cannot be half-passed.
- Every phase begins with `step()`, which announces the phase *and* is the one
  place a stop request is honoured. That is what makes Ctrl-C during a
  three-hour depot download take effect at the next boundary instead of after
  the whole job.
- `SystemExit` is how anything the user should read is reported. It is a
  `BaseException`, so every `except` clause in this file that could swallow one
  catches `BaseException` deliberately and says why.
- `--json` writes to stdout and everything else writes to stderr, so the two can
  be separated with a pipe.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import signal
import sys
import tempfile
import threading
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Sequence

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import acf                                # noqa: E402
import appinfo as appinfo_mod            # noqa: E402
import archive as archive_mod            # noqa: E402
import autopatch as autopatch_mod         # noqa: E402
import batch as batch_mod                # noqa: E402
import buildinfo                         # noqa: E402
import cdn                                # noqa: E402
import crackzip                           # noqa: E402
import depotdownloader                    # noqa: E402
import depotkeys                          # noqa: E402
import entitlement                       # noqa: E402
import engines                            # noqa: E402
import fetch                              # noqa: E402
import fix as fix_mod                     # noqa: E402
import fixapply                           # noqa: E402
import fixauth                            # noqa: E402
import csrin                              # noqa: E402
import dlm                                # noqa: E402
import fixjournal                         # noqa: E402
import fixrecord                          # noqa: E402
import gamefixes                          # noqa: E402
import gamedirs                           # noqa: E402
import goldberg                           # noqa: E402
import jobs as jobs_mod                   # noqa: E402
import keys as keys_mod                   # noqa: E402
import library                            # noqa: E402
import linkfixes                          # noqa: E402
import log                                # noqa: E402
import luatools                           # noqa: E402
import manifest as manifest_mod           # noqa: E402
import onlinefix                          # noqa: E402
import probe                               # noqa: E402
import safepath                           # noqa: E402
import parallel                           # noqa: E402
import plan as plan_mod                   # noqa: E402
import prep                               # noqa: E402
import probe as probe_mod                 # noqa: E402
import provider as provider_mod          # noqa: E402
import ryuufixes                          # noqa: E402
import steamapi                           # noqa: E402
import steamcmd                             # noqa: E402
import steamcmd_pics                        # noqa: E402import steamless_unpack                  # noqa: E402
import tools as tools_mod                 # noqa: E402
import upload as upload_mod               # noqa: E402

from luatools import Resolved             # noqa: E402

VERSION = "0.1.0"

# Where downloads land when nothing says otherwise. Beside the user, not inside
# this source tree -- a depot is tens of gigabytes and this is a program.
DEFAULT_ROOT = Path.home() / "zakuro-depots"

# Enough for `git` to not choke on a half-written manifest sidecar and enough
# that a small depot is fully cached.
MIN_FREE_BYTES = 2 << 30


@dataclass
class Context:
    """Everything a command needs, in one object.

    Built once in `main()` and threaded through. The alternative -- passing the
    flags, the credentials, the destination, the job and the cancel flag as
    separate arguments -- is how a helper ends up receiving thirteen of
    fourteen and nobody notices until the path that uses the missing one.
    """

    args: argparse.Namespace
    creds: steamcmd.Credentials
    queue: jobs_mod.JobManager
    cancel: threading.Event = field(default_factory=threading.Event)

    @property
    def root(self) -> Path:
        """Where downloads go. Guarded, because this is the one path we write.

        The check runs on every access rather than once at start up, so a
        config file or a flag cannot put a whole batch inside somebody's Steam
        library -- the batch builds one destination per app, and each goes
        through here.
        """
        return guard_destination(self.args.out,
                                 getattr(self.args, "allow_in_steam_library",
                                         False))

    @property
    def steam_home(self) -> str:
        """Where SteamCMD keeps its own library metadata.

        Passed as `+force_install_dir` on the app info run so `app_info_print`
        writes somewhere harmless, rather than into the destination of the actual
        download -- which is where a second `force_install_dir` would otherwise
        put a client's library next to a game's files.
        """
        return getattr(self.args, "steam_home", "") or str(
            tools_mod.steamcmd_install_dir())

    @property
    def steamcmd_exe(self):
        """The steamcmd to run, or None to let the driver find it.

        `None` is meaningful and not the same as "the default path": the driver
        falls back to its own search order, which includes `PATH`. Passing the
        flag through is the whole point of the flag -- an earlier version parsed
        `--steamcmd` and then never handed it to anything, so the driver found
        whatever was on `PATH` instead and the operator's argument was silently
        ignored. On a machine with both installed that is the difference between
        the one you meant and the one you got.
        """
        explicit = getattr(self.args, "steamcmd", "")
        return Path(explicit).expanduser() if explicit else None

    @property
    def depotdownloader_exe(self):
        """The DepotDownloader to run, or None. Same reasoning as above."""
        explicit = getattr(self.args, "depotdownloader", "")
        return Path(explicit).expanduser() if explicit else None

    def stop_requested(self) -> bool:
        """A callable for the downloaders. See `jobs.Job.stop_requested` for why
        this returns the result and not the method."""
        if self.cancel.is_set():
            return True
        job = jobs_mod.current()
        return job.stop_requested() if job is not None else False

    def checkpoint(self) -> None:
        """Honour a stop request at a phase boundary. A no-op when none is asked.

        Raises the *job* cancel exception when on a job thread, and
        `KeyboardInterrupt` in the foreground.

        The distinction matters because of where each is handled: `main` turns
        `KeyboardInterrupt` into "stopped, exit 130", while `JobManager`
        recognises `JobCancelled` and nothing else. A `KeyboardInterrupt` arriving
        on a job thread falls through to its `BaseException` handler and marks a
        deliberately stopped job as **failed** -- so a cancelled batch reports an
        error for every app that was interrupted on purpose, which is the most
        misleading thing this tool could print.

        Getting the *no-op* case right is just as important, and it was wrong
        once: the first version's `else` branch raised unconditionally, so every
        command that called this "stopped" itself before doing any work. It is
        easy to write, and it looks entirely correct in a test that never has a
        stop pending -- which is why there is now a test that calls it with
        nothing set.
        """
        if not self.cancel.is_set():
            return
        if jobs_mod.current() is not None:
            jobs_mod.checkpoint()
            raise jobs_mod.JobCancelled()
        raise KeyboardInterrupt

    def emit(self, payload: Any) -> None:
        """A machine-readable result, on stdout, and only when asked for."""
        if getattr(self.args, "json", False):
            json.dump(payload, sys.stdout, indent=2, sort_keys=False, default=str)
            sys.stdout.write("\n")


def step(name: str) -> None:
    """Announce a phase, and honour a stop request on the way in.

    The one place both happen, deliberately. Splitting them means a phase gets
    added without the stop check, and the first time that matters is a Ctrl-C
    that is ignored for the rest of a long run.
    """
    jobs_mod.checkpoint(name)
    if jobs_mod.current() is None:
        log.rule(name)
    else:
        jobs_mod.checkpoint(name)


def human(count: int) -> str:
    """A size a person can read. Borrowed from the downloader rather than
    imported, because it is six lines and a cycle is worse."""
    step_size = 1024.0
    value = float(max(int(count), 0))
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if value < step_size or unit == "TiB":
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.2f} {unit}"
        value /= step_size
    return f"{value:.2f} TiB"


def safe_component(name: str, fallback: str = "") -> str:
    """One plain path segment, or `fallback`.

    Kept as a name because callers pass a fallback they have already chosen;
    the policy itself -- what counts as a usable segment, and why a hostile value
    is refused rather than rewritten -- lives in `appinfo.safe_segment`, because
    the same rule governs where downloads land and what Steam's metadata is
    allowed to say.
    """
    return appinfo_mod.safe_segment(name) or fallback


# ------------------------------------------------------------------ resolving

def resolve_appid(ctx: Context, query: str, folder: str = "") -> tuple[int, str]:
    """An app id and a name, from whatever the caller had to hand.

    Flags first, then a folder (which can *prove* an id), then the store (which
    can only guess at one). The order matters: an explicit id is an assertion, a
    manifest whose `installdir` matches a folder is proof, and a search result is
    a suggestion that happens to be right most of the time.

    **A numeric query is answered from the number alone, with no name.** The name
    is not needed at this point -- every caller goes on to ask steamcmd for app
    info, which carries `common/name` from Valve's own servers and is therefore a
    better answer than the store's. Looking it up here as well meant a batch of
    fifty ids made fifty store requests to learn names it already had a better
    source for, each one a chance to be throttled, and each one slow enough to be
    visible. An empty name here is filled in from app info a moment later.
    """
    query = (query or "").strip()
    if query.isdigit():
        return int(query), ""
    if folder:
        found = probe_mod.probe_folder(folder, appid="")
        if found.appid:
            if found.contested:
                log.warn(f"{folder} names more than one app "
                         f"({', '.join(str(a) for a, _ in found.candidates)}); "
                         f"using {found.appid} from {found.sources[0]}")
            return found.appid, found.name
    info = steamapi.resolve(query)
    if info is None:
        raise SystemExit(
            f"cannot work out which app {query!r} is. Pass a numeric app id, "
            f"or --folder with a directory the game is in."
        )
    log.note(f"{query!r} -> {info.describe()}")
    return info.appid, info.name


def _appinfo_route() -> str:
    """Which route to take: `auto`, `steamcmd` or `pics`.

    A bad value is an error rather than a silent `auto`, for the reason every
    other setting in this tool is: `ZC_APPINFO=pic` reading as "work it out
    yourself" means a run on a host without steamcmd fails with the wrong advice.
    """
    wanted = os.environ.get("ZC_APPINFO", "").strip().lower() or "auto"
    if wanted not in ("auto", "steamcmd", "pics"):
        raise SystemExit(
            f"ZC_APPINFO={wanted!r} is not one of auto, steamcmd, pics")
    return wanted


def load_appinfo(ctx: Context, appid: int) -> appinfo_mod.AppInfo:
    """App info for an app id, or a clear failure.

    SteamCMD is asked first: it is Valve's own tool, it is authoritative, and on
    this platform it is free. What it is not is always installable, so the
    fallback is PICS -- the same answers over a Steam CM, anonymously, which is
    what `steamcmd/api` does in Python (`steamcmd_pics` explains the shape).

    The local `appcache/appinfo.vdf` is still not a source: it is binary
    KeyValues, which this tool does not parse (`vdf.loads_binary` explains why),
    so an answer from there would be a second format and a second set of ways to
    be wrong. PICS renders the *text* `parse_app_info_print` already reads, which
    is the difference that makes it a route rather than a second format.

    `ZC_APPINFO=pics` forces the fallback, `ZC_APPINFO=steamcmd` refuses it, and
    anything else tries steamcmd first -- see `_appinfo_route`.
    """
    wanted = _appinfo_route()
    missing = ""
    if wanted != "pics":
        try:
            return steamcmd.discover(appid, creds=ctx.creds, home=ctx.steam_home,
                                     exe=ctx.steamcmd_exe)
        except steamcmd.SteamCmdMissing as exc:
            if wanted == "steamcmd":
                raise SystemExit(str(exc)) from exc
            missing = str(exc)
        except steamcmd.SteamCmdRefused as exc:
            # A refusal is an answer: steamcmd ran and Valve said no. Falling
            # through to PICS would ask the same server a second time and report
            # whichever error came last.
            raise SystemExit(str(exc)) from exc

    try:
        info = steamcmd_pics.fetch(appid)
    except steamcmd_pics.PicsUnavailable as exc:
        prefix = f"{missing} " if missing else ""
        raise SystemExit(
            f"{prefix}PICS is the fallback for this and it cannot run: {exc}") from exc
    except steamcmd_pics.PicsRefused as exc:
        raise SystemExit(str(exc)) from exc
    log.note(f"app info for {appid} came from PICS, anonymously")
    return info


# ------------------------------------------------------------------ printing

def print_app_summary(info: appinfo_mod.AppInfo, *, show_all: bool = False) -> None:
    """The depot table, grouped by branch.

    Grouped rather than sorted flat because the same depot id appears under
    several branches with a different manifest each time, and one flat list
    reads as a contradiction -- the same number twice with two values.
    """
    log.say(f"{info.name or f'App {info.appid}'}  (appid {info.appid})")
    if info.type:
        log.say(f"  type         {info.type}")
    if info.installdir:
        log.say(f"  install dir  {info.installdir}")
    if info.buildid:
        log.say(f"  build        {info.buildid}")
    log.say(f"  branches     {', '.join(info.branches)}")
    log.say(f"  depots       {len(info.depots)} across branches, "
            f"{human(info.total_size())} to download")
    log.say("")

    for branch in info.branches:
        rows = [d for d in info.depots if d.branch == branch]
        if not rows:
            continue
        log.say(f"  [{branch}]  {len(rows)} depot(s)")
        log.say(f"    {'depot':>8}  {'manifest':>18}  {'role':>9}  {'size':>10}  notes")
        for depot in sorted(rows, key=lambda d: (d.role, d.depot_id)):
            role = depot.role
            marker = "!" if role == "unknown" else " "
            log.say(f"    {depot.depot_id:>8}  {depot.manifest_id:>18}  "
                    f"{role:>9}{marker} {human(depot.maxsize):>10}  "
                    f"{depot.name or depot.oslist}")
        log.say("")

    # The one question `zaku info` exists to answer without a website: which of
    # these do I actually want.
    public = info.content_depots(branch)
    content = [d for d in public if d.role == "content"]
    language = [d for d in public if d.is_language]
    unknown = [d for d in public if d.role == "unknown"]
    log.say(f"  on {branch}: {len(content)} content depot(s), "
            f"{len(language)} language, {len(unknown)} unlabelled")
    if content:
        biggest = max(content, key=lambda d: d.maxsize)
        total = sum(d.maxsize for d in content)
        log.say(f"    content only: {human(total)} across "
                f"{', '.join(str(d.depot_id) for d in content)}")
        log.note(f"    `zaku depots {info.appid} --depot-ids "
                f"{','.join(str(d.depot_id) for d in content)}` fetches exactly "
                f"that (the largest is {biggest.depot_id}, {human(biggest.maxsize)})")
    if unknown:
        log.warn(f"    {len(unknown)} depot(s) say nothing about what they are; "
                 f"they are fetched unless named, because refusing to guess "
                 f"either way is the only safe answer")
    if language:
        log.note(f"    language packs {', '.join(str(d.depot_id) for d in language)} "
                 f"are skipped unless --include-language")


# ------------------------------------------------------------------ commands

def _int_list(raw: str) -> list[int]:
    """A comma-separated list of depot ids, ignoring anything that is not one.

    Tolerating junk rather than refusing it: this is a convenience flag typed by
    hand, and a stray space or a trailing comma should not stop a download. A
    non-numeric entry that looks like it was meant to be a depot is reported, so
    "1001,,abc" does not quietly fetch only 1001.
    """
    out: list[int] = []
    for piece in str(raw or "").replace(" ", "").split(","):
        if not piece:
            continue
        if piece.isdigit():
            out.append(int(piece))
        else:
            log.warn(f"{piece!r} is not a depot id; ignoring it")
    return out


class Refusal(SystemExit):
    """A refusal a caller can read, not only print.

    Subclasses `SystemExit` on purpose. This tool signals everything the user
    should read with `SystemExit` -- `jobs.Job.set_failure` treats one as *the*
    message and anything else as a bug, and `main` prints one as a sentence
    instead of a traceback. A plain `Exception` would change all of that, and a
    subclass changes none of it while giving a caller something to branch on.

    A UI has to distinguish "you pointed at a Steam library" from every other
    refusal to show the right advice, and parsing the sentence to find out is the
    kind of coupling that breaks the first time the wording is improved. So the
    two facts that decide the advice travel on the exception: which code, and
    which paths.
    """

    def __init__(self, message: str, *, code: str = "refused",
                 dest: str = "", library: str = "", what: str = "download"):
        super().__init__(message)
        self.code = code
        self.dest = str(dest)
        self.library = str(library)
        self.what = what
        self.message = message

    def to_dict(self) -> dict:
        """The shape a `--json` caller reads. `code` is the stable part."""
        return {"error": "refused", "code": self.code, "what": self.what,
                "dest": self.dest, "library": self.library,
                "message": self.message}


def guard_destination(dest: Path, allow: bool = False,
                      *, what: str = "download") -> Path:
    """Refuse to write into a Steam library, unless explicitly told to.

    Not because this tool could corrupt an install -- it cannot: every path it
    writes is under `--out`, and a download lands in `<out>/<installdir>`, never
    in `steamapps/common/<installdir>` where Steam would then find a directory it
    believes it owns. But `--out ~/SteamLibrary` is an easy mistake to make and
    the consequences would be confusing rather than obvious: files appearing
    beside `steamapps/`, or a `steamapps/` of our own appearing where a library
    is expected, and Steam's client later disagreeing with what is on disk.

    The check is structural rather than a list of known paths, so it catches a
    library anywhere and does not care where it is: if the destination, or any
    directory above it, contains a `steamapps`, it is a library and the run stops.
    An ordinary download directory has no `steamapps` in it, so there is nothing
    to false-positive on.

    `--allow-in-steam-library` turns it off, and it is a separate flag rather
    than a relaxation because the mistake above is silent when it happens: the
    files are all correct and the only symptom is Steam and the disk disagreeing
    weeks later. Someone who types it has decided they want that, and the flag
    says so in `--help` where the next person will read it.

    Raises `Refusal`, which is a `SystemExit`: every existing handler still sees
    the same exception and the same sentence, and a caller that wants to tell
    this refusal apart from another reads `code` instead of matching on prose.
    """
    dest = Path(dest).expanduser()
    if allow:
        return dest
    for candidate in [dest, *dest.parents]:
        if (candidate / "steamapps").is_dir():
            # **Two callers, two different mistakes.** This was written for
            # `getplan --out`, where the folder is a download destination, so the
            # advice is "point --out somewhere else". `zaku fix` writes into a game
            # directory instead: there the folder is a live install, and the advice
            # is to copy it out first. Reusing the download wording would tell
            # someone to redirect `--out` when they never passed one, and would
            # leave the actual mistake -- patching a Steam-managed copy -- unnamed.
            if what == "fix":
                raise Refusal(
                    f"{dest} is inside the Steam library at {candidate}, so that is "
                    f"an install Steam manages rather than a folder this tool "
                    f"put there. `zaku fix` edits the game it is pointed at, and "
                    f"that is not a copy: Steam can reinstall over it, verify "
                    f"reports it as modified, and nothing here will undo what "
                    f"Steam does next. Copy the game folder somewhere outside the "
                    f"library and patch the copy -- a download is the usual way. "
                    f"If you know this library is not managed by Steam and you "
                    f"want the game patched in place anyway, pass "
                    f"--allow-in-steam-library.",
                    code="steam_library_fix", dest=dest, library=candidate,
                    what=what)
            raise Refusal(
                f"{dest} is inside the Steam library at {candidate}. This tool "
                f"writes downloads, not installs, and putting one there makes "
                f"Steam's view of the library and the disk disagree. Point --out "
                f"somewhere else -- a plain empty directory is fine. If you "
                f"know the existing library is not managed by Steam and you "
                f"want the game beside it anyway, pass "
                f"--allow-in-steam-library; nothing is written inside "
                f"steamapps/ either way.",
                code="steam_library_download", dest=dest, library=candidate,
                what=what)
    return dest


def cmd_info(ctx: Context) -> int:
    """Resolve an app id and show its depots, branches and manifests."""
    step("resolving")
    appid, name = resolve_appid(ctx, ctx.args.app, ctx.args.folder or "")
    ctx.checkpoint()

    step("app info")
    info = load_appinfo(ctx, appid)
    if name and not info.name:
        info.name = name

    if info.appid and info.appid != appid:
        log.note(f"steam answered for {info.appid}, not {appid}")
    print_app_summary(info, show_all=ctx.args.all)
    ctx.emit(info.to_dict())
    return 0


def cmd_search(ctx: Context) -> int:
    """Name -> app id, from the public store."""
    step("searching")
    results = steamapi.search(ctx.args.query, limit=ctx.args.limit)
    if not results:
        log.warn(f"nothing on the store matched {ctx.args.query!r}")
        ctx.emit([])
        return 1
    for info in results:
        marker = "  (free)" if info.is_free else ""
        log.say(f"{info.appid:>9}  {info.name}{marker}")
    ctx.emit([{"appid": i.appid, "name": i.name, "type": i.type,
               "free": i.is_free} for i in results])
    return 0


def cmd_probe(ctx: Context) -> int:
    """Which app is this folder?

    No `app` argument on purpose -- this command exists to *discover* the id, so
    there is nothing for the caller to assert one with. Reading `ctx.args.app`
    here used to raise `AttributeError` at runtime, because the subcommand does
    not inherit the parent that declares it, and the parser is perfectly happy to
    build either way.
    """
    step("probing")
    folder = ctx.args.folder
    if not folder:
        raise SystemExit("probe needs a directory: zaku probe ./SomeGame")
    found = probe_mod.probe_folder(folder)
    if not found.appid:
        log.warn(f"no app id could be proved from {folder}. Steam's own record "
                 f"is the only reliable source here -- point at the folder "
                 f"Steam installed into, or pass the id yourself.")
        if found.candidates:
            for appid, source in found.candidates:
                log.say(f"  {appid}  from {source}")
        ctx.emit(found.to_dict())
        return 1

    log.say(f"{found.appid}  {found.name or '(no name found)'}")
    log.say(f"  from   {', '.join(found.sources)}")
    if found.contested:
        log.warn(f"  other candidates: "
                 f"{', '.join(f'{a} ({s})' for a, s in found.candidates[1:])}")
    if not found.confident:
        log.warn("  only one source; pass the id explicitly if this is wrong")
    ctx.emit(found.to_dict())
    return 0


def cmd_owned(ctx: Context) -> int:
    """List the apps a Steam library says are installed."""
    step("reading library")
    root = Path(ctx.args.library or ctx.root).expanduser()
    steamapps = root if root.name == "steamapps" else root / "steamapps"
    if not steamapps.is_dir():
        raise SystemExit(
            f"no steamapps folder at {steamapps}. Point --library at a Steam "
            f"library root, or at its steamapps folder."
        )
    installed = probe_mod.read_installed(steamapps)
    if not installed:
        log.warn(f"{steamapps} holds no readable app manifests")
        ctx.emit([])
        return 1

    total = sum(a.size_on_disk for a in installed)
    for app in installed:
        flag = "" if app.fully_installed else "  (incomplete)"
        if not app.body_read:
            flag = "  (name and depots unreadable)"
        label = app.name or app.installdir or "(no name in the manifest)"
        log.say(f"{app.appid:>9}  {label}{flag}")
    log.say("")
    log.say(f"{len(installed)} app(s), {human(total)} on disk")
    blank = probe_mod.unreadable(installed)
    if blank:
        # Said out loud, because a row with an id and nothing else is a parse
        # that returned nothing, and it reads as an app Steam knows nothing about.
        log.warn(f"{len(blank)} manifest(s) had a readable app id but an "
                 f"unreadable body ({', '.join(str(a) for a in blank)}). "
                 f"Names, sizes and depot manifests for those are unknown, not "
                 f"zero.")
    ctx.emit({
        "library": str(steamapps),
        "apps": len(installed),
        "bytes": total,
        "incomplete": [a.appid for a in installed if not a.fully_installed],
        "unreadable_bodies": blank,
        "installed": [a.to_dict() for a in installed],
    })
    return 0


def cmd_licenses(ctx: Context) -> int:
    """What the logged-in account holds. Informational."""
    step("reading licences")
    if ctx.creds.anonymous:
        log.warn("running anonymously, so there are no licences to read. Set "
                 "ZC_STEAM_USER and ZC_STEAM_PASS to see them.")
        ctx.emit({"anonymous": True, "licenses": ""})
        return 1
    text = steamcmd.licences_print(home=ctx.steam_home)
    for line in text.splitlines():
        log.say(line)
    ctx.emit({"anonymous": False, "licenses": text})
    return 0


def _free_space_check(dest: Path, needed: int) -> None:
    """Refuse to start when the disk plainly cannot hold the download.

    `free_bytes` returns None when it cannot tell, and None is not 0 -- an
    unknown answer must not stop the run, or a filesystem the tool cannot
    measure becomes a tool that never downloads anything.
    """
    if needed <= 0:
        return
    free = steamcmd.free_bytes(dest)
    if free is None:
        log.warn("could not read free space; going ahead anyway")
        return
    if free < max(needed, MIN_FREE_BYTES):
        raise SystemExit(
            f"{dest} has {human(free)} free and this wants about "
            f"{human(needed)}. Free some up, or point --out somewhere with "
            f"room."
        )
    log.note(f"{human(free)} free at {dest}, needing about {human(needed)}")


def _manifest_sidecar(depot_id: int, manifest_id: int, lua: Path,
                      out_dir: Path, source: str = "mirror",
                      app_id: int = 0) -> Path | None:
    """A usable `<depot>_<manifest>.manifest`, fetched if need be. Or `None`.

    **Two ways to get one, and the order matters.** Beside the lua first: a file
    the user shipped is the one they mean, and re-fetching it would be a way to
    silently swap a build out from under them. Only when there is nothing beside
    the lua does this reach the network, and then it says so on the way past,
    because "why did this take thirty seconds" is a question a silent fetch makes
    unanswerable.

    `source` is which route the network fetch uses, and it is the same choice
    the appid route makes -- see `fetch.MANIFEST_SOURCES`. `app_id` is for the
    routes that are keyed by app, because a depot id does not imply the app
    that owns it.

    The fetched bytes are checked by `fetch.fetch_manifest` against the depot and
    manifest actually asked for, and re-read here as well. That check is not
    defensive padding: fetching a mirror's idea of a *different* build is a
    successful download of a depot nobody asked for, and the only moment it can be
    caught is before the bytes reach the downloader.

    A manifest id is a `uint64` and a depot id is small, but both arrive here from
    a parsed lua, so they are coerced rather than trusted. A negative or absurd
    value would otherwise produce a filename and a URL that are both wrong in
    different ways, and the error would surface as a download failure.
    """
    depot_id, manifest_id = int(depot_id), int(manifest_id)
    if depot_id <= 0 or manifest_id <= 0:
        raise SystemExit(
            f"depot {depot_id} manifest {manifest_id} is not a pair of ids this "
            f"can fetch; the lua should pin a depot and a manifest")

    beside = lua.parent / cdn.manifest_name(depot_id, manifest_id)
    if beside.is_file():
        return beside

    log.note(f"no {beside.name} beside the lua; fetching the manifest listing "
             f"for depot {depot_id} manifest {manifest_id} rather than asking "
             f"Steam for it, which needs an entitlement this session may not "
             f"have")
    target = cdn.cache_dir(out_dir) / cdn.manifest_name(depot_id, manifest_id)
    raw, where = fetch.fetch_manifest(depot_id, manifest_id, str(out_dir), source,
                                      app_id)
    if not raw:
        log.warn(f"could not fetch the manifest listing for depot {depot_id} "
                 f"manifest {manifest_id} ({where or 'no source answered'}); "
                 f"the download will have to ask Steam for it, which fails "
                 f"with HTTP 401 on a build this session does not own")
        return None
    # `fetch_manifest` verifies the ids itself; this is the second read of the
    # same fact, and it is deliberate. It is the check that keeps a mirror's
    # answer from becoming a download, so it is worth being certain rather than
    # trusting that the other one ran.
    info = manifest_mod.read_from_bytes(raw)
    if info is None or info.depot_id != depot_id or info.manifest_id != manifest_id:
        got = (f"depot {info.depot_id} manifest {info.manifest_id}"
               if info is not None else "an unreadable manifest")
        raise SystemExit(
            f"{where} answered with {got}, not depot {depot_id} manifest "
            f"{manifest_id}. Refusing to download a build that was not asked "
            f"for.")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(raw)
    log.note(f"manifest listing: {len(raw):,} bytes from {where}")
    return target


def _plan_from_lua(ctx: Context, lua: Path, out_root: Path | str = ""):
    """A depot plan built from a LuaTools lua rather than from live app info.

    The archival path, and the one somebody handed you a zip for. It deliberately
    does **not** ask steamcmd what the app looks like: the whole point is to fetch
    the build the lua pins, which is precisely the build app info no longer
    advertises. Asking anyway would be the difference between fetching an archived
    build and fetching the current one while appearing to do the former.

    The manifest file beside the lua is used when it is there, so the download is
    driven by the manifest listing -- file names, sizes, hashes -- rather than
    trusting the CDN to serve what that manifest described.

    **When it is not there, one is fetched** (see `_manifest_sidecar`), and this is
    not a convenience. Asking DepotDownloader for a manifest *by number* makes it
    request a manifest request code from Steam, and Steam refuses for a build the
    session has no entitlement to:

        No manifest request code was returned for depot 3768761 from app 3768760,
          manifest 7322178669849310269
        Encountered 401 for depot manifest 3768761 7322178669849310269.

    That is app 3768760's real failure, and it is why a fix could not be installed
    despite holding both the depot key and the lua naming the exact build. Handing
    the tool `-manifestfile` skips the code lookup altogether -- DepotDownloaderMod
    documents the requirement as "This Tool require a manifest file to work Due to
    GetManifestRequestCode Verification" -- so the CDN serves the listing directly
    and no Steam-side entitlement is consulted.

    The lua is a *pin*, not a package: it names a depot and a manifest and nothing
    about that build's file list. Fetching the listing is how the pin becomes a
    download, and the mirror serves it without a token.

    Returns `(appid, name, depots, manifest_files, keys_path, token)`.
    """
    plan = luatools.read_lua(lua)
    if not plan.appid:
        raise SystemExit(f"{lua} names no app; nothing to fetch")
    if not plan.depots:
        raise SystemExit(
            f"{lua} pins no depot to a manifest. It has "
            f"{len(plan.unpinned)} unpinned depot(s), which means the current "
            f"build rather than a specific one -- use `zaku depots "
            f"{plan.appid}` for that."
        )
    branch = ctx.args.branch or appinfo_mod.DEFAULT_BRANCH
    depots = [appinfo_mod.Depot(depot_id=d, manifest_id=m, branch=branch,
                                index=i, name="(from a lua file)")
              for i, (d, m) in enumerate(sorted(plan.depots.items()))]

    manifest_files: dict[int, Path] = {}
    for depot_id, manifest in sorted(plan.depots.items()):
        # Fetched when absent, not merely reported missing: see the docstring
        # above for what asking Steam by number costs.
        sidecar = _manifest_sidecar(depot_id, manifest, lua, out_root,
                                    getattr(ctx.args, "manifest_source", "auto"),
                                    plan.appid)
        if sidecar is not None:
            manifest_files[depot_id] = sidecar

    keys_path: Path | None = None
    if plan.keys_file_lines():
        keys_path = depotdownloader.write_keys_file(
            lua.parent / f"{plan.appid}-depotkeys.txt",
            plan.keys_file_lines())
    elif plan.hashes:
        # Worth saying, because the file looks the same either way: a hex
        # argument next to `0` is a content hash, and passing it as a key fails on
        # the first encrypted chunk blaming the keys.
        log.note(f"{len(plan.hashes)} hex value(s) in the lua are content "
                 f"hashes, not depot keys (the flag is 0, not 1), so no keys "
                 f"file is written")

    token = plan.tokens.get(plan.appid, "")
    if not token and plan.tokens:
        log.warn(f"the lua carries a token for app "
                 f"{', '.join(str(a) for a in sorted(plan.tokens))}, not for "
                 f"{plan.appid}; if this title needs one the download will fail")
    return plan.appid, f"app {plan.appid}", depots, manifest_files, keys_path, token


def depots_extra_flags(ctx: Context) -> list[str]:
    """Flags for DepotDownloaderMod, passed through only when real.

    Every name here was read out of the binary's own string table rather than
    taken from a wiki, because the binary is the authority and a misspelt flag is
    a usage message that looks exactly like a failed download.

    `--os` and `--all-platforms` matter more than they look: DepotDownloaderMod's
    documentation warns against mixing OS depots and language depots under one
    `-dir`, and selecting the platform properly is the sanctioned way to avoid
    that -- better than identifying a content depot's id by hand.

    **Every attribute is read with a default, because four commands share this
    and they do not declare the same flags.** It was written as `ctx.args.cellid`
    on the strength of one caller, which made it usable only by commands declaring
    the whole set -- and the two that most need `-cellid` and `-use-lancache`
    declared none of them. `luatools` and `get`/`plan` were the routes that could
    not reach either flag at all. `getattr` rather than declaring the full set on
    every parser: a parser that grows a flag nobody reads is a flag nobody
    documents, and the set genuinely differs per command.
    """
    def asked(name: str, default: str = "") -> str:
        return str(getattr(ctx.args, name, default) or "")

    def flag(name: str) -> bool:
        return bool(getattr(ctx.args, name, False))

    extra: list[str] = []
    if asked("os"):
        extra += ["-os", asked("os")]
    if asked("osarch"):
        extra += ["-osarch", asked("osarch")]
    if flag("all_platforms"):
        extra.append("-all-platforms")
    if flag("all_languages"):
        extra.append("-all-languages")
    if flag("all_archs"):
        extra.append("-all-archs")
    if flag("manifest_only"):
        extra.append("-manifest-only")
    if flag("verify_all"):
        extra.append("-verify-all")
    if asked("branch_password"):
        extra += ["-branchpassword", asked("branch_password")]
    if asked("beta_password"):
        extra += ["-betapassword", asked("beta_password")]
    if asked("cellid"):
        extra += ["-cellid", asked("cellid")]
    if flag("lancache"):
        extra.append("-use-lancache")
    if asked("package_token"):
        extra += ["-packagetoken", asked("package_token")]
    return extra


def cmd_depots(ctx: Context) -> int:
    """Fetch specific depot manifests with DepotDownloader."""
    _check_cellid(ctx)
    branch = ctx.args.branch or appinfo_mod.DEFAULT_BRANCH
    keys_path = None
    token = ""
    manifest_files: dict = {}

    if ctx.args.source:
        # From a lua + manifest pair, not from live app info. App info is not
        # consulted on this path at all: it lists current builds, and the build
        # an archived lua pins is by definition not one of them.
        step("reading the lua")
        lua = Path(ctx.args.source).expanduser()
        if not lua.is_file():
            raise SystemExit(f"no such file: {lua}")
        appid, _name, chosen, manifest_files, keys_path, token = \
            _plan_from_lua(ctx, lua, out_root=ctx.root)
        skipped: list[str] = []
        info = None
    else:
        step("resolving")
        appid, _name = resolve_appid(ctx, ctx.args.app, ctx.args.folder or "")

        step("app info")
        info = load_appinfo(ctx, appid)
        if branch not in info.branches:
            raise SystemExit(
                f"app {appid} has no branch {branch!r}. It has: "
                f"{', '.join(info.branches)}"
            )

        chosen, skipped = depotdownloader.build_plan(
            appid, info.depots, ctx.root, branch=branch,
            include_shared=ctx.args.include_shared,
            include_language=ctx.args.include_language,
            only=_int_list(ctx.args.depot_ids), exclude=_int_list(ctx.args.skip_depot))
        for reason in skipped:
            log.note(f"skipping {reason}")
        if not chosen:
            raise SystemExit(
                f"nothing to download for {appid} on branch {branch!r}. "
                f"`zaku info {appid} --all` shows what it has."
            )

    # Extra depots and manifests by hand, for the case the app info is missing
    # or the caller wants a build the default branch does not name.
    for pair in ctx.args.depot or []:
        parts = pair.replace(":", " ").split()
        if len(parts) != 2 or not all(p.isdigit() for p in parts):
            raise SystemExit(f"--depot wants DEPOT:MANIFEST, got {pair!r}")
        depot = appinfo_mod.Depot(depot_id=int(parts[0]), manifest_id=int(parts[1]),
                                  branch=branch, name="(requested by hand)")
        chosen.append(depot)
    for pair in ctx.args.manifest or []:
        parts = pair.replace(":", " ").split()
        if len(parts) != 2 or not all(p.isdigit() for p in parts):
            raise SystemExit(f"--manifest wants DEPOT:MANIFEST, got {pair!r}")
        depot_id, manifest_id = int(parts[0]), int(parts[1])
        for depot in chosen:
            if depot.depot_id == depot_id:
                depot.manifest_id = manifest_id
                break
        else:
            chosen.append(appinfo_mod.Depot(
                depot_id=depot_id, manifest_id=manifest_id, branch=branch,
                name="(requested by hand)"))

    dest = appinfo_mod.destination(
        ctx.root, appid,
        info.installdir if info else "", info.name if info else _name)
    total = sum(d.maxsize for d in chosen)
    log.say(f"{len(chosen)} depot(s), {branch} branch, about {human(total)}")
    ctx.emit({"plan": {
        "appid": appid, "branch": branch, "dest": str(dest),
        "depots": [d.to_dict() for d in sorted(chosen, key=lambda d: d.depot_id)],
        "estimated_bytes": total,
    }})
    if ctx.args.dry_run:
        log.note("--dry-run: stopping before the download")
        return 0

    _free_space_check(dest, total)
    ctx.checkpoint()

    step("downloading")
    result = depotdownloader.download(
        appid, chosen, dest, branch=branch, creds=ctx.creds,
        exe=ctx.depotdownloader_exe,
        max_threads=_thread_limit(ctx), validate=ctx.args.validate,
        filelist=ctx.args.filelist, language=ctx.args.language,
        cancel=ctx.stop_requested,
        report=lambda size: None,
        manifest_files=manifest_files, keys_file=keys_path, app_token=token,
        extra=depots_extra_flags(ctx),
        log_to=str(ctx.root / "logs" / f"depots-{appid}.log"))

    if not result.ok:
        if result.refused:
            log.error(f"refused: {result.refused}")
        else:
            log.error(f"DepotDownloader exited {result.code}")
        for line in result.tail.splitlines()[-8:]:
            log.note(f"  {line}")
        ctx.emit(result.to_dict())
        return 1

    log.say(f"done: {human(result.bytes_on_disk)} in {dest}")
    ctx.emit(result.to_dict())
    return 0


def cmd_app(ctx: Context) -> int:
    """Fetch what the account's licence points at, with SteamCMD."""
    step("resolving")
    appid, name = resolve_appid(ctx, ctx.args.app, ctx.args.folder or "")

    step("app info")
    info = None
    try:
        info = load_appinfo(ctx, appid)
    except SystemExit as exc:
        # The name is known and the id came from the caller; carry on and let
        # app_update be the judge rather than requiring metadata we do not need.
        # The reason still gets shown, though: with two routes there are two
        # different fixes -- install steamcmd, or install the `steam` package --
        # and a generic warning that names neither is how a stopped fallback ends
        # up looking like a bug in the download.
        if exc.code:
            log.note(str(exc.code))
        log.warn("no app info; going straight to app_update")

    dest = appinfo_mod.destination(
        ctx.root, appid,
        info.installdir if info else "", info.name if info else name)
    if info is not None:
        _free_space_check(dest, info.total_size())
    ctx.emit({"plan": {"appid": appid, "dest": str(dest),
                       "branch": ctx.args.branch or "",
                       "name": info.name if info else name}})
    if ctx.args.dry_run:
        log.note("--dry-run: stopping before the download")
        return 0
    ctx.checkpoint()

    step("downloading")
    result = steamcmd.app_update(
        appid, dest, branch=ctx.args.branch or "", validate=ctx.args.validate,
        creds=ctx.creds, home=ctx.steam_home, exe=ctx.steamcmd_exe,
        log_to=str(ctx.root / "logs" / f"app-{appid}.log"),
        cancel=ctx.stop_requested)

    if not result.ok:
        if result.refused:
            # Passed on verbatim. This is the honest answer to "why will this
            # not download", and dressing it up would be worse than useless.
            log.error(f"steamcmd refused: {result.refused}")
        else:
            log.error(f"steamcmd exited {result.code}")
        if result.log_path:
            log.note(f"  full output: {result.log_path}")
        for line in result.tail.splitlines()[-8:]:
            log.note(f"  {line}")
        ctx.emit(result.to_dict())
        return 1

    log.say(f"done: {human(result.bytes_on_disk)} in {dest}")
    ctx.emit(result.to_dict())
    return 0


def _find_build_record(ctx: Context, appid: int, dest: Path) -> tuple[Path, Any]:
    """Where a folder's `Zakuinfo.txt` is, and what it says.

    **Searched rather than derived, because the two commands do not derive the
    same folder.** `cmd_luatools` only reads app info when `--public` is passed,
    so a normal LuaTools download lands in `<out>/app 3768760` -- the fallback
    name -- while `cmd_verify` always reads app info and derives
    `<out>/007 First Light`, the real install directory. Asking one for the
    other's folder name is not a thing that works.

    Three places, in order of how much they can be trusted:

    1. `--folder`, when given. That is a path the operator proved, and it is
       exactly what the flag is for.
    2. The derived `dest`.
    3. One level under `--out`, matched by **the appid recorded inside each
       file** rather than by folder name. Bounded on purpose: `iterdir()`, not
       `rglob`, so this cannot walk a 53 GiB tree; and matching on the record's
       own `appid` rather than the folder's name, because the folder name is
       precisely what is in doubt.

    Returns `(folder, record)`, and `(dest, None)` when nothing was found --
    which is the ordinary case for a folder this tool did not fetch, and leaves
    `verify` doing exactly what it did before.
    """
    seen: list[Path] = []

    def at(folder: Path) -> Any:
        folder = Path(folder).expanduser()
        if folder in seen:
            return None
        seen.append(folder)
        if not folder.is_dir():
            return None
        return buildinfo.read(folder)

    if ctx.args.folder:
        record = at(Path(ctx.args.folder))
        if record is not None:
            return seen[-1], record

    record = at(dest)
    if record is not None:
        return seen[-1], record

    try:
        children = sorted(ctx.root.iterdir())
    except OSError:
        children = []
    for child in children:
        if not child.is_dir():
            continue
        record = at(child)
        if record is not None and record.appid == appid:
            return seen[-1], record
    return dest, None


def cmd_verify(ctx: Context) -> int:
    """Re-check downloaded depot contents against their manifests.

    **Checks the build the folder holds, not the build the store ships.** It used
    to derive every manifest from current Steam app info, which answers "is this
    folder still current?" -- so verifying a folder of an older build compared it
    against a manifest it was never fetched from, and reported the result as
    though it were about the bytes on disk. For an archival download, which is
    the entire reason `zaku luatools` pins manifests, that is the wrong question
    and it cannot be made to give the right answer.

    So the folder's own `Zakuinfo.txt` is read first -- see `_find_build_record`
    for why it has to be searched for -- and the depot/manifest pairs in it are
    what get verified, against the folder it was found in. When the store has
    moved on since, that is said outright rather than silently validating the
    wrong build. An explicit `--depot-ids`/`--skip-depot` still wins, because an
    operator who named depots has already answered the question. No record means
    today's behaviour, unchanged.

    **SteamCMD is not asked when the record decides the depots.** `load_appinfo`
    is the command's only steamcmd dependency, and on a host where steamcmd is a
    Linux build it fails with `WinError 193` -- for a folder whose own
    `Zakuinfo.txt` already names every depot and manifest the command exists to
    verify. The record is searched for first, and app info is loaded only where
    its answer is actually used: no record found, an explicit `--depot-ids` /
    `--skip-depot`, or `--public`. See README §Backlog and `load_appinfo` below.
    """
    step("resolving")
    appid, _name = resolve_appid(ctx, ctx.args.app, ctx.args.folder or "")

    branch = ctx.args.branch or appinfo_mod.DEFAULT_BRANCH
    explicit = bool(str(getattr(ctx.args, "depot_ids", "") or "").strip()
                    or str(getattr(ctx.args, "skip_depot", "") or "").strip())
    want_public = bool(getattr(ctx.args, "public", False))

    # **The record is looked for before the directory is required to exist.** The
    # folder this tool wrote it into is not always the folder `verify` derives --
    # `luatools` without `--public` writes `app 3768760` where this derives the
    # real install name -- so checking first would refuse a folder that is right
    # there under `--out`, one level down, with its own record naming it.
    #
    # The derived `dest` handed to the search is the *fallback* name
    # (`app_<id>`), because the real install name is a product of app info, which
    # is exactly what is being avoided here. Step 3 of `_find_build_record` finds
    # the folder by the app id recorded inside it, so a real install name is
    # found without app info; and when no record exists at all, `dest` is
    # recomputed below from app info, which is the case app info is still needed.
    dest = appinfo_mod.destination(ctx.root, appid)
    dest, recorded = _find_build_record(ctx, appid, dest)
    from_record = buildinfo.find_depots(recorded)
    use_record = bool(from_record) and not explicit

    # **`load_appinfo` is called only where its answer is used.** The whole point
    # of the reorder: a folder with its own record decides its own depots, so app
    # info is a prefetch whose result would be thrown away -- and on this host it
    # also fails, because steamcmd is a Linux build. `--public` is the third
    # reason to ask, alongside "no record" and "explicit depots": it means the
    # operator wants the store-moved-on comparison, which is app info's only
    # remaining use.
    info = None
    if not use_record:
        step("app info")
        info = load_appinfo(ctx, appid)
        if from_record:
            log.note(f"{buildinfo.INFO_NAME} records a build, but --depot-ids / "
                     f"--skip-depot were given, so those win over it")

    if use_record:
        chosen = [appinfo_mod.Depot(depot_id=d, manifest_id=m, branch=branch,
                                    name=entry.name or "")
                  for (d, m), entry in zip(from_record, recorded.depots)]
        log.say(f"verifying the build recorded in {buildinfo.INFO_NAME} at "
                f"{dest}: "
                + ", ".join(f"depot {d} manifest {m}" for d, m in from_record))
        if not want_public:
            log.note("not asking steamcmd: the record names every depot and "
                     "manifest, so it is what decides this check")
    else:
        dest = appinfo_mod.destination(ctx.root, appid, info.installdir,
                                       info.name)
        # Re-search with the real name: step 2 of `_find_build_record` may now
        # match a folder the fallback name could not, and the found folder is the
        # one required to exist.
        dest, recorded = _find_build_record(ctx, appid, dest)
        chosen, _skipped = depotdownloader.build_plan(
            appid, info.depots, ctx.root, branch=branch,
            include_shared=ctx.args.include_shared,
            include_language=ctx.args.include_language,
            only=_int_list(ctx.args.depot_ids),
            exclude=_int_list(ctx.args.skip_depot))

    if not dest.is_dir():
        raise SystemExit(f"nothing downloaded at {dest}")

    # **The store-moved-on note is best-effort**, and it is the reason `--public`
    # exists. It is computed whenever app info was actually loaded -- which is the
    # non-record path, or the record path with `--public` -- and suppressed, not
    # turned into an error, when app info could not be read.
    if info is None and want_public:
        step("app info")
        try:
            info = load_appinfo(ctx, appid)
        except SystemExit:
            raise
        except Exception as exc:                           # noqa: BLE001
            log.warn(f"could not read app {appid} info ({exc}); not comparing "
                     f"against the store")
            info = None
    if info is not None:
        current = {d.depot_id: d.manifest_id for d in info.depots
                   if d.manifest_id}
        compared = from_record if use_record else [
            (d.depot_id, d.manifest_id) for d in chosen]
        for depot_id, manifest_id in compared:
            if current.get(depot_id) not in (None, manifest_id):
                log.note(f"depot {depot_id}: manifest {manifest_id} is on "
                         f"disk, but the store now ships {current[depot_id]}. "
                         f"Checking what is here, which is the point.")

    step("verifying")
    ok = depotdownloader.verify(dest, appid, chosen, branch=branch, creds=ctx.creds)
    log.say("verified" if ok else "not verified -- see the note above")
    ctx.emit({"appid": appid, "verified": ok, "dest": str(dest),
              "from_record": use_record,
              "store_compared": info is not None})
    return 0 if ok else 1


def _apply_game_fixes(game_dir: Path, fix_options, available: list) -> tuple[str, list[str]]:
    """Fetch and apply the published fixes for one downloaded game.

    Called by `batch` once per job, **after** the patch, and returning the phrase
    that goes on the job's line together with the ids it actually wrote. Every fix
    carrying a `fix` slot is applied, in the order the service lists them --
    newest first, as served, so the last one applied is the oldest build, which is
    the one a version-pinned lua names. Nothing here is undoable, so the order is
    reported rather than assumed to be the only one that works.

    **The returned ids are the ones written, not the ones offered.** A fix with no
    `fix` slot, or one whose bytes could not be fetched, is named in the phrase as
    not applied and is kept out of the list `batch` records. Building that list
    from `available` instead was a field that said "applied" about a file this
    function never touched.

    **The fix's lua slot is fetched alongside its zip**, which is load-bearing
    here rather than tidier: `batch` has already put a build on disk by the time
    this runs, so a fix built against an older one is applied to the wrong build
    and the game dies at launch. See `fixapply.from_download`.

    A `Unreachable` from the tokenless catalogue, or from the authenticated
    download, becomes the job's reason and not an exception: a batch of fifty
    games with no token must still download and patch all fifty.
    """
    done: list[tuple[str, str]] = []
    skipped: list[str] = []
    # `fixauth.lua_token` rather than `gamefixes.env_token`, for the reason on
    # `_fetch_one_fix`: a stored session renews itself, and resolving it here
    # keeps the lookup out of `gamefixes`.
    token = fixauth.lua_token()
    for item in available:
        if not getattr(item, "has_fix", False):
            skipped.append(f"{item.title or item.id[:8]} (no fix slot)")
            continue
        outcome = fixapply.from_download(game_dir, item, fix_options.appid
                                         if fix_options else 0,
                                         token=token)
        if outcome.ok:
            label = f"{item.title or item.id[:8]}"
            done.append((str(getattr(item, "id", "")), f"{label}: {outcome.detail}"))
        else:
            skipped.append(f"{item.title or item.id[:8]}: {outcome.reason}")

    for _, line in done:
        log.note(f"  fix applied -- {line}")
    for line in skipped:
        log.warn(f"  fix not applied -- {line}")
    if not done:
        return "no fix applied", []
    applied = [fix_id for fix_id, _ in done]
    return (f"{len(done)} fix(es) applied: " + "; ".join(line for _, line in done),
            applied)


def _thread_limit(ctx: Context) -> int:
    """The concurrency one download asks for, or 0 to leave the tool's default.

    **`--max-threads` and `--max-downloads` are one knob under two names.** Both
    reach DepotDownloaderMod's `-max-downloads`, or `-maxthreads` on upstream --
    chosen by `Version.thread_flag`, which is derived by probing the binary rather
    than guessed here. `--max-downloads` is the newer spelling and matches the
    flag's real name; `--max-threads` is older and stays, because an existing
    command line has to keep meaning what it meant.

    `--max-threads` wins when both are given, **and this says so rather than
    picking quietly** -- the same rule `fetch.thread_limit` already followed on
    the `get` route, lifted here so all four commands agree.

    0 is a real answer, not "unset": it means send no thread flag at all and let
    DepotDownloaderMod's own default stand. `fetch.DEFAULT_CONNECTIONS` is
    deliberately not substituted for the operator's answer.
    """
    threads = int(getattr(ctx.args, "max_threads", 0) or 0)
    downloads = int(getattr(ctx.args, "max_downloads", 0) or 0)
    if threads > 0 and downloads > 0 and threads != downloads:
        log.warn(f"--max-threads {threads} and --max-downloads {downloads} are "
                 f"the same setting; using --max-threads {threads}")
    return threads or downloads


def _check_cellid(ctx: Context) -> None:
    """Refuse a `--cellid` that is not a cell number, here rather than downstream.

    **There was no validation at all.** `--cellid` was `default=""` with no
    `type=`, and the value was stringified straight into argv, so `--cellid abc`
    became `-cellid abc`, passed `filtered_flags` (the flag is documented, and
    `abc` does not start with `-`, so it rode along as the value), and reached
    DepotDownloaderMod. The result would be a usage message from the tool or a
    silent fall back to the suggested cell -- neither of which says "that was not
    a number".

    Checked once here for every command that declares the flag, because the
    failure mode being guarded against is a typo reaching a subprocess, and the
    cheapest place to catch a typo is before the subprocess exists.
    """
    raw = str(getattr(ctx.args, "cellid", "") or "").strip()
    if not raw:
        return
    if not raw.isdigit():
        raise SystemExit(
            f"--cellid must be a CDN cell number, not {raw!r}. Leave it out to "
            f"use the cell Steam suggests, which is what a run reported in its "
            f"log as 'Using Steam3 suggested CellID: N'."
        )


def cmd_batch(ctx: Context) -> int:
    """Run a list of apps through the queue.

    The per-app work is `batch`'s, not this function's. What lives here is only
    what a single run knows and a batch does not: the credentials, the root, the
    cancel flag, and which stream the display draws on.
    """
    step("reading the list")
    _check_cellid(ctx)
    apps = batch_mod.read_apps(ctx.args.list)
    if not apps:
        raise SystemExit(
            f"{ctx.args.list} lists no apps. One app id or game name per line; "
            f"`#` starts a comment."
        )
    log.say(f"{len(apps)} app(s) from {ctx.args.list}")

    via = ctx.args.via
    if via not in ("depots", "app"):
        raise SystemExit(f"--via must be 'depots' or 'app', not {via!r}")
    if ctx.args.dry_run:
        log.note("--dry-run: nothing will be downloaded")

    options = batch_mod.Options(
        via=via,
        branch=ctx.args.branch or appinfo_mod.DEFAULT_BRANCH,
        root=ctx.root,
        include_shared=ctx.args.include_shared,
        validate=ctx.args.validate,
        max_threads=_thread_limit(ctx),
        # The eleven DepotDownloader flags `batch` declared and silently dropped,
        # resolved once here. See `batch.Options.extra` for why this was a bug
        # and not a simplification.
        extra=depots_extra_flags(ctx),
        dry_run=ctx.args.dry_run,
        steamcmd_exe=ctx.steamcmd_exe,
        depotdownloader_exe=ctx.depotdownloader_exe,
        resolve=lambda q: resolve_appid(ctx, q, ctx.args.folder or ""),
        load_info=lambda appid: load_appinfo(ctx, appid),
        free_space=batch_mod.free_space_for,
        fix=bool(getattr(ctx.args, "fix", False)),
        fix_options=fix_mod.Options(
            api_emulator=bool(getattr(ctx.args, "api_emulator", False)),
            steamless=bool(getattr(ctx.args, "steamless", False)),
            # The engines are checked once per job here rather than skipped: a
            # queue that has silently patched nothing for fifty apps because a
            # vendor directory was missing is the worst possible outcome, and
            # saying it fifty times is the cheapest way to notice.
            check_engines=True,
        ),
        apply_fix=fix_mod.game,
        # The per-game fixes half, wired the same way `apply_fix` is: injected, so
        # `batch` depends on neither module and a test can drive the chain with
        # neither present. The lookup is guest-safe -- 404 means "no fix for this
        # title", which is the answer for most of Steam and is not a failure.
        fix_lookup=lambda appid: gamefixes.fixes(appid),
        apply_game_fixes=bool(getattr(ctx.args, "game_fixes", False)),
        apply_fixes=_apply_game_fixes,
    )

    step("downloading")
    tty = bool(getattr(sys.stderr, "isatty", lambda: False)())
    # The display draws on stderr, not stdout, so that `--json` on stdout is not
    # polluted by a table that repaints four times a second.
    outcomes = batch_mod.run(
        apps, options, ctx.creds,
        max_running=ctx.args.max_running or log.env_int("ZC_MAX_RUNNING", 2),
        cancel=ctx.stop_requested, stream=sys.stderr, tty=tty)

    step("report")
    batch_mod.print_report(outcomes, sys.stderr)
    counts = batch_mod.summarise(outcomes)
    ctx.emit({
        "via": via,
        "root": str(ctx.root),
        "counts": counts,
        "outcomes": [o.to_dict() for o in outcomes],
    })

    failed = counts.get(jobs_mod.FAILED, 0)
    stopped = counts.get(jobs_mod.CANCELLED, 0)
    if failed or stopped:
        # Non-zero, but distinct: a caller can tell "some of these did not
        # download" from "the batch was stopped" from "everything is fine".
        return 2 if failed else 130
    return 0


def cmd_describe(ctx: Context) -> int:
    """Read a lua or a manifest file and print the download plan it implies.

    Takes the two things somebody handed over -- a LuaTools `.lua`, or a
    `<depot>_<manifest>.manifest` file -- and says what they ask for. No network,
    no account, no tools: it is the step that works on a machine with nothing
    installed, which is the step you want before installing anything.

    The `.manifest` file itself is not parsed. Its contents are an opaque
    serialised listing whose layout is not identified here, and guessing at a
    binary format is how you end up requesting the wrong build; its *filename*
    carries the depot and manifest unambiguously, so that is what is read. The
    lua is the authoritative half and is parsed in full.
    """
    step("reading")
    target = Path(ctx.args.file).expanduser()
    if not target.is_file():
        raise SystemExit(f"no such file: {target}")
    if target.is_dir():
        raise SystemExit(f"{target} is a directory; give me the .lua or the "
                         f".manifest file")

    if target.suffix.lower() == ".manifest" or _MANIFEST_LOOKALIKE(target.name):
        depot, manifest = luatools.from_manifest_name(target.name)
        appid = 0
        # A sibling lua usually names the app the depot belongs to.
        for sibling in sorted(target.parent.glob("*.lua")):
            try:
                appid = luatools.read_lua(sibling).appid or appid
            except OSError:
                continue
        plan = {
            "appid": appid,
            "depots": {str(depot): manifest},
            "unpinned": [],
            "source": str(target),
            "note": "depot and manifest read from the filename; the file "
                    "contents are not parsed",
        }
        log.say(f"app {appid or '(unknown)'}  depot {depot}  manifest {manifest}")
        log.say(f"  from   {target.name} (contents not parsed)")
        ctx.emit(plan)
        return 0

    parsed = luatools.read_lua(target)
    if not parsed.appid and not parsed.depots:
        raise SystemExit(
            f"{target} names no app and no depots. If it is a lua file, it "
            f"needs at least an addappid() line."
        )
    for line in parsed.describe().split("; "):
        log.say(f"  {line}")
    if parsed.hashes:
        log.note(f"{len(parsed.hashes)} content hash(es) recorded, not verified")
    if parsed.unknown:
        # Never silently skipped: an unrecognised directive is either a newer
        # feature or a typo, and those need different answers.
        log.warn("unrecognised directive(s), which may change the plan: "
                 + ", ".join(sorted(set(parsed.unknown))))
    log.note(f"to fetch: zaku depots {parsed.appid or '<appid>'} "
             + " ".join(f"--depot {d}:{m}"
                        for d, m in sorted(parsed.depots.items())).strip())
    ctx.emit(parsed.to_dict())
    return 0


def _MANIFEST_LOOKALIKE(name: str) -> bool:
    """A file named like a manifest even if it has no extension."""
    return bool(re.search(r"\d+_\d+\.manifest$", name, re.IGNORECASE))


@dataclass
class Package:
    """A LuaTools package, unpacked and read.

    What somebody is actually handed is one of four things: the `<appid>.zip`
    the LuaTools site serves, an already-unpacked folder, a bare `.lua`, or a
    single `<depot>_<manifest>.manifest` with no lua beside it. All four are
    accepted here rather than only the first, because all four turn up -- a zip
    is what a download gives you, and the other three are what is left after
    somebody has dragged the contents out of it onto the desktop.
    """

    root: Path = Path()
    lua: Path | None = None
    manifests: dict[int, Path] = field(default_factory=dict)
    stray: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


def _as_appid(text: str) -> int:
    """An `--app` flag as a number, or 0 when it is not one."""
    value = str(text or "").strip()
    return int(value) if value.isdigit() else 0


def _holds_game_files(dest: Path) -> bool:
    """Does this destination hold content, or only the downloader's own scratch?

    **`any(dest.iterdir())` said yes to a directory holding nothing but
    `.DepotDownloader`** -- the scratch directory DepotDownloaderMod creates
    under `-dir`, which we cannot redirect and cannot ask it not to create. So a
    run stopped before writing a single byte left exactly that behind, and the
    next run read it as a resume: `-validate` went on, compared an empty
    directory against the manifest, found nothing wrong, and finished saying

        (resuming, validating first)
        done: 0 B in C:\\zaku-test\\app 3768761

    which is a successful download of nothing over a 53 GiB request. Found by
    running it, on app 3768760.

    So the question is asked of **content**, not of directory entries: any entry
    that is not the downloader's scratch directory, at any depth, because a depot
    can legitimately put its files in a subdirectory and a directory holding only
    subdirectories is still a partial download worth resuming.

    **`Zakuinfo.txt` is skipped for the same reason, and this one bites.** The
    build record this tool writes into the game root is not content, and counting
    it would make the *second* run after a clean fetch announce itself as a
    resume and pay for a full `-validate` pass over 53 GiB that was already
    verified when it was written. So it is skipped at any depth alongside the
    scratch directory -- and the `.zaku/` directory holding its machine-readable
    twin, because `zaku verify` writes nothing there but a folder copied out of
    a game brings it along.
    """
    if not dest.is_dir():
        return False
    not_content = {fetch.DOWNLOADER_STATE, buildinfo.INFO_NAME, ".zaku"}
    stack = [dest]
    while stack:
        here = stack.pop()
        try:
            entries = list(here.iterdir())
        except OSError:
            continue
        for entry in entries:
            if entry.name in not_content:
                continue
            if entry.is_dir():
                stack.append(entry)
            else:
                return True
    return False


# Set when a depot claims success while having written nothing. Read by the
# checks; assigned in `cmd_luatools`.
DEPOT_FETCHED_NOTHING = False


def _depot_fetched_nothing(dest: Path, result: object, missing: set,
                           depot_id: int = 0) -> str | None:
    """Did this depot claim success without fetching anything? Returns why.

    **DepotDownloaderMod's exit code is not evidence that a fetch happened.** Given
    an encrypted depot whose filename list it cannot decrypt -- no key, the wrong
    key, or a key the run never had -- it has nothing to write, validates an empty
    directory against nothing, and exits 0. Reporting that as success is how a run
    printed

        (resuming, validating first)
        done: 0 B in C:\\zaku-test\\app 3768761

    over a 53.4 GiB request, with a missing key warned about three lines above it.

    Two conditions, both required: the depot claims success, and the destination
    holds no game files. The second is what stops a **resumed** depot that wrote
    nothing *this* run but is a legitimate completion of an earlier one from being
    called a failure -- the destination check is the only thing that can tell those
    apart, which is why `_holds_game_files` exists and why the scratch directory
    does not count toward it.

    Returns `None` when there is nothing wrong. `missing` is the set of depots
    known to have no key, so the message can name the cause rather than leaving
    the operator to work out which of the two it was.
    """
    if not getattr(result, "ok", False):
        return None
    if getattr(result, "bytes_on_disk", 0):
        return None
    if _holds_game_files(dest):
        return None
    if depot_id and depot_id in set(missing):
        return "no key for an encrypted depot, so there was nothing to write"
    return "it wrote nothing"


def _stage_package(spec: str, appid: int = 0) -> Package:
    """Read a package that is not a zip: a folder, a `.lua`, or a `.manifest`.

    The zip case is handled by `cmd_luatools` rather than here, because that
    function has to be able to delete the temporary directory afterwards on every
    exit path including the failing ones. An earlier version unpacked here and
    returned, which left a directory of the operator's package in `/tmp` with no
    way for the caller to know it was there.

    **A bare `.manifest` is accepted without a lua.** The sidecar's own metadata
    names the depot and the manifest, so the fetch is fully determined by it --
    what is missing is the app id, and a sibling `.lua` in the same folder
    usually supplies that. Where neither is available, `--app` says so and the
    failure names the flag rather than reporting the file as unusable.

    `appid` is what `--app` said, and it is threaded into every lua read so a
    depot-first file is not parsed with its own depot as the app. That mistake
    silently drops every key the file carries.
    """
    src = Path(spec).expanduser()
    if not src.exists():
        raise SystemExit(f"no such file or directory: {src}")
    if src.is_dir():
        return _read_package_dir(src, appid=appid)

    if src.suffix.lower() == ".lua":
        package = _read_package_dir(src.parent, appid=appid)
        package.lua = src
        return package
    if src.suffix.lower() == ".manifest" or _MANIFEST_LOOKALIKE(src.name):
        depot_id, manifest_id = luatools.from_manifest_name(src.name)
        package = _read_package_dir(src.parent, appid=appid)
        package.manifests[depot_id] = src
        return package

    raise SystemExit(
        f"{src} is not a .zip, a .lua, a .manifest or a directory. A LuaTools "
        f"package is the <appid>.zip it serves; anything else should be "
        f"unpacked first, and a folder of them works too."
    )


def _read_package_dir(root: Path, appid: int = 0) -> Package:
    """The lua and the `.manifest` files in a directory.

    `appid` is passed through to `luatools.read_lua` for the reason its docstring
    gives: without it a depot-first lua parses with the *depot* as the app and
    every key it carries is then skipped as the app's.
    """
    pkg = Package(root=root)

    for candidate in sorted(root.glob("*.lua")):
        try:
            plan = luatools.read_lua(candidate, appid=appid)
        except OSError:
            continue
        if plan.appid:
            pkg.lua = candidate
            break
        pkg.stray.append(candidate.name)

    for candidate in sorted(root.glob("*.manifest")):
        try:
            depot_id, manifest_id = luatools.from_manifest_name(candidate.name)
        except ValueError:
            pkg.stray.append(candidate.name)
            continue
        pkg.manifests[depot_id] = candidate

    if not pkg.lua and not pkg.manifests:
        raise SystemExit(
            f"nothing usable in {root}: no .lua that names an app and no "
            f"file named <depot>_<manifest>.manifest"
        )
    return pkg


def _sidecars(pkg: Package,
              pinned: set[int] | None = None
              ) -> tuple[dict[int, Path], list[Resolved], list[str]]:
    """The usable `.manifest` files, the depots they verify, and what did not.

    **A sidecar is only used when its contents agree with its name.** The name is
    a convention; the depot id and the manifest id are both in the metadata as
    well, so comparing them is free and catches a package that was renamed, was
    extracted with the wrong files beside each other, or was truncated. Fetching
    a mismatched sidecar is not a failure -- DepotDownloader is handed the
    manifest id separately and uses that -- it is a download of a build nobody
    asked for, reported as a success.

    **And a sidecar for a depot the lua does not pin is not used at all.** That is
    the second, quieter half of the same trap `46e3dd5` recorded for luas: a
    directory holding `4019220.lua` and `1481080.lua` used to download app
    1481080, and the answer was to keep one package per directory. Sidecars were
    never guarded, and a folder of downloaded packages is exactly where they
    accumulate.

    Measured, 2026-10-11, against `C:\\Users\\Mfree\\Downloads`, which holds twelve
    packages in one directory. `3768761_88787727931606958.manifest` sat beside
    `1574820.lua`, and `zaku luatools` queued **007 First Light's 53.36 GiB** into
    an Until Then download, for an app the lua never mentions:

        depot 3768761 manifest 88787727931606958 (from the .manifest file)
        estimated bytes: 7,192,224,328

    It passed every guard above, because it *is* depot 3768761 manifest
    88787727931606958 -- a perfectly valid sidecar for a different game. The
    name-matches-contents invariant cannot catch that, and neither can a warning:
    the run reported the size as 6.70 GiB and would have moved 60.

    `pinned` is the lua's depot set, and `None` means **there is no lua to pin
    against** -- a manifest-only package, which is a legitimate way to be handed
    a build. Filtering is skipped there rather than refusing it, because refusing
    would break the one shape where the manifests genuinely are the only source.
    """
    files: dict[int, Path] = {}
    resolved: list[Resolved] = []
    problems: list[str] = []
    for depot_id, path in sorted(pkg.manifests.items()):
        info = manifest_mod.read(path)
        if info is None:
            problems.append(
                f"depot {depot_id}: {path.name} could not be read, so it is not "
                f"used as a file list; the manifest id will be asked for by number")
            continue
        if info.depot_id != depot_id or info.manifest_id <= 0:
            problems.append(
                f"depot {depot_id}: {path.name} says it is depot "
                f"{info.depot_id} manifest {info.manifest_id}, so it does not "
                f"match its name and is not used")
            continue
        if pinned is not None and depot_id not in pinned:
            # **Dropped, not refused.** The warning names the file and the reason
            # so the operator can see it, and the run continues: a stray file in a
            # folder of packages should not stop a download that is otherwise
            # exactly what was asked for. Refusing the whole package would be
            # louder and would also refuse a correct download, which is the wrong
            # direction for a tool whose stated bias is to keep content rather
            # than drop it.
            problems.append(
                f"depot {depot_id}: {path.name} is not a depot this lua pins, so "
                f"it belongs to another package and is not used here. A lua and "
                f"its sidecars want their own directory -- one package per folder.")
            continue
        files[depot_id] = path
        resolved.append(Resolved(depot_id, info.manifest_id, "from the .manifest file",
                                 False))
    return files, resolved, problems


def _write_build_info(ctx: Context, *, appid: int, dest: Path, info, plan,
                      depots, results, files, built_by_manifest,
                      resolution) -> None:
    """Write `Zakuinfo.txt` into the folder that was just fetched.

    **Never fatal.** A record is a convenience and a means to verifying the right
    build later; a filesystem that will not accept the write must not turn a
    53 GiB download that succeeded into a failed command. Every failure is a
    warning naming the path, and the run still reports success -- because it did.

    The sizes come from the results rather than from the manifests. `bytes_on_disk`
    is what DepotDownloaderMod measured, and `transferred` is what it reported
    crossing the network; a size read out of a manifest would be the size of the
    build that *should* be there, which is a different claim and would go stale
    the moment a resume leaves some files alone.
    """
    # **Keyed by manifest id, because `DepotResult.to_dict()` has no `depot_id`
    # key at all** -- it carries `appid`, `depots` as a list and `manifests` as a
    # `{depot: manifest}` mapping. The first version keyed this on
    # `r.get("depot_id")`, which is 0 for every result, so every lookup missed,
    # every result came back `None`, and the record was written with no transfer
    # total and no measured size -- while looking entirely correct.
    by_manifest: dict[int, dict] = {}
    for entry in results:
        for manifest_id in (entry.get("manifests") or {}).values():
            try:
                by_manifest[int(manifest_id)] = entry
            except (TypeError, ValueError):
                continue
    names = plan.names if plan is not None else {}
    entries: list[buildinfo.DepotEntry] = []
    transferred = 0
    # **The fetched list, not `resolved`.** `resolved` also carries the depots
    # that were named and then skipped -- a depot with no manifest anywhere, a
    # sidecar that did not match its name -- and a record listing those would be
    # claiming this folder holds builds it does not. The first version passed
    # `resolved` and listed four depots for a two-depot fetch; the check that
    # caught it asserted the count and the ids, which is the only reason it was
    # caught at all.
    for row in depots:
        result = by_manifest.get(row.manifest_id) or {}
        size = 0
        sidecar = files.get(row.depot_id) if files else None
        if sidecar is not None:
            try:
                header = manifest_mod.read(sidecar)
                size = int(header.size_on_disk) if header else 0
            except (OSError, ValueError):
                size = 0
        entries.append(buildinfo.DepotEntry(
            depot_id=row.depot_id,
            manifest_id=row.manifest_id,
            size_on_disk=size or int(result.get("bytes_on_disk") or 0),
            built=built_by_manifest.get(row.manifest_id, ""),
            name=str(row.name or names.get(row.depot_id, "") or ""),
            source=str(result.get("why") or ""),
        ))
        transferred += int(result.get("transferred") or 0)

    # **Counted over the depots this record lists, and only those.**
    # `Resolution.origins` is keyed by depot and covers everything the key
    # database holds -- 190,459 entries on this machine -- so counting it
    # wholesale describes a six-depot fetch as having taken its keys from 190,465
    # sources. Found by running the tool on 2026-10-16; `fetch._write_record` had
    # it independently and both now filter, so the two routes cannot disagree
    # about what a number in a record means.
    _used = {entry.depot_id for entry in entries}
    by_origin: dict[str, int] = {}
    for depot_id, origin in (resolution.origins or {}).items():
        if int(depot_id) not in _used:
            continue
        by_origin[origin] = by_origin.get(origin, 0) + 1

    record = buildinfo.Record(
        appid=appid,
        name=(info.name if info is not None else "") or "",
        branch=(ctx.args.branch or appinfo_mod.DEFAULT_BRANCH),
        buildid=(info.buildid if info is not None else 0) or 0,
        fetched_at=buildinfo.now(),
        dest=str(dest),
        depots=entries,
        size_on_disk=steamcmd.dir_size(dest),
        transferred=transferred,
        key_origins=by_origin,
        tool_version=VERSION,
    )
    try:
        written = buildinfo.write(dest, record)
    except (OSError, safepath.Outside) as exc:
        log.warn(f"could not write the build record {dest / buildinfo.INFO_NAME}: "
                 f"{exc}. The download is unaffected; only the note saying which "
                 f"build it is.")
        return
    log.note(f"wrote {written.name}: {appid}, "
             f"{len(entries)} depot(s), manifest "
             f"{', '.join(str(e.manifest_id) for e in entries[:4])}")

    # The folder-local record is the identity of the build; this is the history of
    # the machine that fetched it. Separate because the folder can be moved,
    # copied or deleted, and a history that lives only inside its own subject is
    # not one. Never fatal, and never above the line that writes the folder's own
    # record: a home directory that cannot be written to must not turn a
    # successful download into a failed command.
    try:
        library.append(library.Entry.from_buildinfo(record))
    except Exception as exc:                             # noqa: BLE001
        log.warn(f"could not append to the build history: {type(exc).__name__}: "
                 f"{exc}. The download and its own record are unaffected.")


def cmd_luatools(ctx: Context) -> int:
    """Download a LuaTools package: one `.manifest` and one key per depot.

    This is the command that takes what LuaTools hands you and fetches it. It is
    separate from `depots --source` because the two do genuinely different work:
    that one reads a lua and asks for the manifests the lua pins, and this one
    reads a whole package -- lua plus sidecars plus the depot keys the lua only
    sometimes carries -- resolves what each depot's manifest should be, and runs
    **one DepotDownloader process per depot**.

    That last part is not a style choice. `-manifestfile` is single-valued in the
    tool: it is read once into one field and then applied to every depot in its
    loop. Passing four depots with four manifest files in a single invocation
    gives every depot the first file, exits 0, and leaves a directory that looks
    complete. So this command never batches.

    **Anonymous by default, like LuaTools.** No `-username`, no `-password`; the
    depot keys come from the lua and from Steam's own `config.vdf`, and possession
    of a key is what makes a depot decryptable. `--login` switches to the logged
    in account for the depots that need an entitlement rather than just a key.
    """
    _check_cellid(ctx)
    spec = ctx.args.package
    staging: Path | None = None
    # What `--app` said, read **before** the package is parsed. It has to reach
    # `read_lua`: a depot-first lua otherwise takes its own depot as the app, and
    # every key the file carries is then skipped as the app's -- which reads as
    # "1 depot(s) have no key" on a file whose whole purpose is to carry one.
    asked_appid = _as_appid(ctx.args.app)
    try:
        step("reading the package")
        src = Path(spec).expanduser()
        if src.is_file() and zipfile.is_zipfile(src):
            # The temporary directory is made here rather than inside
            # `_stage_package` because this function has to be able to delete it
            # again on every exit path, including the failure ones.
            staging = Path(tempfile.mkdtemp(prefix="zakuro-luatools-"))
            with zipfile.ZipFile(src) as zf:
                depotdownloader._safe_members(zf)          # noqa: SLF001
                zf.extractall(staging)
            pkg = _read_package_dir(staging, appid=asked_appid)
            pkg.notes.append(f"unpacked {src.name}")
        else:
            pkg = _stage_package(spec, appid=asked_appid)

        if pkg.stray:
            log.note(f"ignored {len(pkg.stray)} file(s) that are neither a "
                     f"usable lua nor a named manifest: "
                     f"{', '.join(pkg.stray[:6])}")
        if pkg.notes:
            for note in pkg.notes:
                log.note(note)

        plan: luatools.LuaPlan | None = None
        if pkg.lua:
            # Same reason as above, and this is the read whose result reaches
            # `depotkeys.resolve`. Passing nothing here is what produced
            # "no key from the lua" for app 3768760.
            plan = luatools.read_lua(pkg.lua, appid=asked_appid)
            log.say(f"{pkg.lua.name}: app {plan.appid or '(none)'}, "
                    f"{len(plan.depots)} pinned depot(s), "
                    f"{len(plan.disabled_depots)} commented out")
            if plan.unknown:
                log.warn("unrecognised directive(s) in the lua, which may change "
                         "the plan: " + ", ".join(sorted(set(plan.unknown))))
        else:
            log.warn("no lua in the package; the manifests will have to speak "
                     "for themselves")

        # **The lua's own depots are what a sidecar has to earn its place in.**
        # `None` when there is no lua, and that is not the same as an empty set:
        # a manifest-only package has nothing to pin against, and filtering it
        # against an empty set would refuse the one shape where the manifests
        # genuinely are the only description of the build.
        files, from_sidecar, problems = _sidecars(
            pkg, set(plan.depots) if plan else None)
        for problem in problems:
            log.warn(problem)

        appid = asked_appid or (plan.appid if plan else 0)
        if not appid:
            raise SystemExit(
                f"the package names no app id, and a .manifest file does not "
                f"carry one -- pass --app so the tool knows which app these "
                f"depots belong to"
            )

        # The public branch's current manifests, when asked for. Off by default so
        # the command works with no network and no steamcmd, which is also what
        # makes a lua's own pins authoritative: the file said which build, and
        # asking Steam would have been a way of quietly asking for a different
        # one.
        public: dict[int, int] = {}
        info = None
        if ctx.args.public and plan:
            step("app info")
            try:
                info = load_appinfo(ctx, appid)
            except SystemExit:
                raise
            except Exception as exc:                       # noqa: BLE001
                log.warn(f"could not read app {appid} info ({exc}); falling back "
                         f"to what the package says")
            else:
                public = {d.depot_id: d.manifest_id
                          for d in info.depots
                          if d.branch == (ctx.args.branch
                                          or appinfo_mod.DEFAULT_BRANCH)
                          and d.known()}

        step("resolving")
        if plan:
            resolved = plan.resolve_manifests(public)
            # A sidecar is authoritative about its own build: the file's metadata
            # names a manifest id, which beats a pin that may have been edited.
            by_depot = {r.depot_id: r for r in resolved}
            for entry in from_sidecar:
                by_depot[entry.depot_id] = entry
            resolved = [by_depot[d] for d in sorted(by_depot)]
        else:
            resolved = from_sidecar


        # **Platform filtering, by the depot's own name.** `--os` did not
        # exist on this command, so `zaku fixes <appid> --fetch` -- which
        # composes it -- had **no platform filter at all** and fetched whatever
        # the lua pinned. A lua carrying a `[(linux, 64-bit)]` depot beside its
        # windows one got both, and the cost is the operator's: bandwidth,
        # disk, and one of the service's 25 fetches a day.
        #
        # Filtered by **name only**: this command deliberately does not ask
        # steamcmd what the app looks like by default, and asking would be the
        # difference between fetching an archived build and fetching the
        # current one while appearing to do the former. `os_matches` falls
        # through to its name tier with an empty oslist -- bracketed forms
        # first, bare lua.tools tokens second.
        #
        # **The conservative direction is what makes this safe.** A depot whose
        # name carries no platform word is *kept*, and every drop is reported
        # with its reason. Dropping a depot the naming cannot place is how a
        # package silently loses the German language pack, and `names` is
        # descriptive data the file carries for the opposite purpose -- telling
        # twenty numeric depots apart.
        target_os = str(getattr(ctx.args, "os", "") or "").strip()
        if getattr(ctx.args, "all_platforms", False):
            # Named rather than inferred: "--os windows --all-platforms" is a
            # contradiction, and the flag saying "I meant both" has to win
            # rather than depend on which the parser happened to see last.
            if target_os:
                log.note("--all-platforms overrides --os; keeping every "
                         "platform")
            target_os = ""
        if target_os and plan:
            _kept = []
            for r in resolved:
                _name = plan.names.get(r.depot_id, "")
                _ok, _why = plan_mod.os_matches("", _name, target_os)
                if not _ok:
                    log.note(f"depot {r.depot_id} ({_name or 'no name'}) "
                             f"skipped: {_why}")
                    continue
                _kept.append(r)
            if not _kept:
                raise SystemExit(
                    f"no depot in this package is for {target_os}. Its depots "
                    f"are named: "
                    + ", ".join(f"{r.depot_id}={plan.names.get(r.depot_id, '?')}"
                                for r in resolved[:8])
                    + ". Pass --all-platforms if you want them anyway.")
            log.note(f"{len(_kept)} of {len(resolved)} depot(s) kept for "
                     f"{target_os}")
            resolved = _kept
        wanted = [r.depot_id for r in resolved if r.fetchable]

        dead = [r for r in resolved if not r.fetchable]
        for entry in dead:
            log.warn(f"depot {entry.depot_id} has no manifest anywhere -- not "
                     f"pinned, not on public, not even in a commented line -- so "
                     f"there is nothing to ask for and it is skipped")
        if not wanted:
            raise SystemExit(
                f"no depot in this package has a manifest to fetch. "
                f"`zaku describe` on the lua will say what it does contain."
            )

        for entry in resolved:
            if not entry.fetchable:
                continue
            mark = "  ** older than what public ships" if entry.superseded else ""
            name = plan.names.get(entry.depot_id, "") if plan else ""
            log.say(f"  depot {entry.depot_id} manifest {entry.manifest_id} "
                    f"({entry.why})"
                    + (f"  [{name}]" if name else "") + mark)
            # **Fetch the listing when the package did not ship one.** This is
            # the same fix as `_plan_from_lua`'s, and it had to be made twice: the
            # two commands resolve a lua by entirely separate code, so fixing the
            # one under `zaku depots --source` left `zaku luatools` -- which is
            # what `zaku fixes --fetch` actually calls -- still asking Steam for
            # the build by number, and still 401ing. The check for it was written
            # against the first path and passed while the second was untouched.
            if not files.get(entry.depot_id) and pkg.lua is not None:
                fetched = _manifest_sidecar(entry.depot_id, entry.manifest_id,
                                            pkg.lua, ctx.root,
                                            getattr(ctx.args, "manifest_source",
                                                    "auto"),
                                            (plan.appid if plan else 0)
                                            or asked_appid)
                if fetched is not None:
                    files[entry.depot_id] = fetched
            sidecar = files.get(entry.depot_id)
            if sidecar is not None:
                header = manifest_mod.read(sidecar)
                if header and header.size_on_disk:
                    log.note(f"    {sidecar.name}: "
                             f"{human(header.size_on_disk)} on disk"
                             + ("  (filenames encrypted)"
                                if header.filenames_encrypted else ""))

        # ---- keys
        step("depot keys")
        lua_keys = {d: k.key for d, k in
                    (plan.all_keys().items() if plan else [])
                    if k.encrypted and k.key}
        resolution = depotkeys.resolve(
            lua_keys=lua_keys, wanted=wanted,
            config_vdf=ctx.args.config_vdf,
            use_config_vdf=not ctx.args.no_config_vdf)
        by_origin: dict[str, int] = {}
        for depot, origin in resolution.origins.items():
            by_origin[origin] = by_origin.get(origin, 0) + 1
        if by_origin:
            log.note("depot keys: "
                     + ", ".join(f"{n} from {where}"
                                 for where, n in sorted(by_origin.items())))
        if resolution.config_vdf:
            log.note(f"read {resolution.config_vdf}")
        elif resolution.config_vdf_error:
            log.warn(resolution.config_vdf_error)

        if resolution.missing:
            # Not fatal. A depot with no key may still be unencrypted, in which
            # case it fetches fine and the key was never needed. Said rather than
            # refused, because refusing here would block a download that would
            # have worked.
            log.warn(f"{len(resolution.missing)} depot(s) have no key from the lua "
                     f"or config.vdf: "
                     f"{', '.join(str(d) for d in resolution.missing[:10])}"
                     f" -- each must be unencrypted to fetch, and the download "
                     f"will say so if not")

        # ---- destination
        dest = appinfo_mod.destination(
            ctx.root, appid,
            info.installdir if info else "",
            info.name if info else f"app {appid}")
        depots = [appinfo_mod.Depot(depot_id=r.depot_id,
                                    manifest_id=r.manifest_id,
                                    branch=ctx.args.branch
                                    or appinfo_mod.DEFAULT_BRANCH,
                                    name=plan.names.get(r.depot_id, "")
                                    if plan else "")
                  for r in resolved if r.fetchable]
        # **Every depot in `depots` has to contribute.** See `_estimate_total`,
        # which is a function rather than an inline loop precisely so that a
        # check can call the real one: a check that re-implements this is a
        # check of its own arithmetic, and a mutation aimed here would report
        # "nothing fired at all" -- indistinguishable from a blind check.
        total, _unsized = _estimate_total(plan, depots, files,
                                          log_say=log.warn)

        ctx.emit({"plan": {
            "appid": appid,
            "package": str(pkg.root),
            "dest": str(dest),
            "depots": [r.to_dict() for r in resolved],
            "manifest_files": {str(d): str(p) for d, p in
                               sorted(files.items())},
            "keys": resolution.to_dict(),
            "estimated_bytes": total,
            "login": bool(ctx.args.login),
        }})
        if ctx.args.dry_run:
            log.note("--dry-run: stopping before the download")
            return 0

        _free_space_check(dest, total)
        ctx.checkpoint()

        # ---- download
        creds = ctx.creds if ctx.args.login else steamcmd.Credentials()
        if not ctx.args.login:
            log.note("downloading anonymously with depot keys, like LuaTools "
                     "(--login to use the account instead)")

        keys_path: Path | None = None
        keys_dir: Path | None = None
        if resolution.keys:
            # Deliberately **not** inside `dest`. Two reasons, and the first is
            # a correctness one rather than a tidiness one: a keys file in the
            # destination makes the directory non-empty, and the resume test
            # below is "does this directory already hold a download" -- so every
            # first run would look like a resume and pay for a full validation
            # pass it does not need. The second is that the destination is the
            # game, and a file of decryption keys does not belong inside it.
            keys_dir = Path(tempfile.mkdtemp(prefix="zakuro-keys-"))
            keys_path = depotdownloader.write_keys_file(
                keys_dir / "depotkeys.txt", resolution.lines())
        try:
            step("downloading")
            results = []
            failed = 0
            why_by_depot = {r.depot_id: r.why for r in resolved}
            # Snapshot **once**, before the loop. Whether this is a resume is a
            # property of the destination as the operator left it, not of what
            # this run has already put there -- and the depots share one `-dir`,
            # so asking per depot makes every depot after the first look like a
            # resume and pay for a validation pass over files it just wrote.
            resuming = _holds_game_files(dest)
            # `{manifest_id: the date the downloader printed for it}`. Filled
            # from each depot's own output as it comes back, so the build date in
            # `Zakuinfo.txt` is the one belonging to the manifest that was
            # actually fetched -- not a date looked up now, which would be
            # today's answer to a different question.
            built_by_manifest: dict[int, str] = {}
            for index, depot in enumerate(depots, start=1):
                ctx.checkpoint()
                log.say(f"[{index}/{len(depots)}] depot {depot.depot_id} "
                        f"manifest {depot.manifest_id}"
                        + ("  (resuming, validating first)" if resuming else ""))
                sidecar = files.get(depot.depot_id)
                result = depotdownloader.download_depot(
                    appid, depot, dest,
                    manifest_file=sidecar,
                    keys_file=keys_path,
                    app_token=plan.tokens.get(appid, "") if plan else "",
                    creds=creds, exe=ctx.depotdownloader_exe,
                    max_threads=_thread_limit(ctx),
                    validate=ctx.args.validate or resuming,
                    # `-cellid` and `-use-lancache` reached no depot before this:
                    # `download_depot` had no `extra` parameter, so this route --
                    # the one LuaTools packages come through -- could not ask for
                    # a nearer CDN edge or a LAN cache even with the flags
                    # declared. See its docstring.
                    extra=depots_extra_flags(ctx),
                    cancel=ctx.stop_requested, report=lambda size: None,
                    log_to=str(ctx.root / "logs"
                               / f"luatools-{appid}-{depot.depot_id}.log"),
                    interactive=bool(getattr(ctx.args, "login", False)))
                results.append({**result.to_dict(),
                                "why": why_by_depot.get(depot.depot_id, "")})
                # The build's date, read out of the output we already hold. See
                # `depotdownloader.manifest_dates`; it costs nothing because the
                # lines are in memory either way.
                built_by_manifest.update(
                    depotdownloader.manifest_dates(result.all_lines or []))
                if not result.ok:
                    failed += 1
                    log.error(f"depot {depot.depot_id}: "
                              + (result.refused or f"exited {result.code}"))
                    # **A manifest request code refused, when we had a manifest
                    # file to hand, is a different failure from the same message
                    # with none.** `-manifestfile` skips the code lookup, so if it
                    # was passed and Steam still refused a code, the refusal is
                    # about something other than entitlement and the bare
                    # "insufficient privileges" is actively misleading: it points
                    # at owning the game, and the answer here is that ownership is
                    # not what was being asked about.
                    if sidecar is not None and depotdownloader.refused_a_credential(result):
                        # **Ownership is not what was refused here.** The manifest
                        # file removes the request-code lookup, so the credential
                        # Steam declined is the app access token -- which
                        # `-manifestfile` does *not* supply and which `-apptoken`
                        # exists to provide. Steam's own wording ("insufficient
                        # privileges") sends the reader after a purchase, and that
                        # is the wrong next step.
                        log.error(
                            f"depot {depot.depot_id}: a manifest file was handed to "
                            f"the downloader ({sidecar.name}), so the manifest "
                            f"request code was never asked for. What Steam "
                            f"refused is the app access token, which a manifest "
                            f"file does not supply -- this lua pins manifest "
                            f"{depot.manifest_id} and carries "
                            f"{'a' if plan and plan.tokens.get(appid) else 'no'} "
                            f"token for app {appid}. If this depot needs one, it "
                            f"has to come from the lua via addtoken(); owning the "
                            f"game is not the question being asked here.")
                    for line in result.tail.splitlines()[-6:]:
                        log.note(f"  {line}")
                    if result.cancelled:
                        break
                    if not ctx.args.keep_going:
                        break

                # **Exit code 0 is not evidence that anything was fetched.**
                # DepotDownloaderMod, given an encrypted depot whose filename
                # list it cannot decrypt -- no key, wrong key, or a key this run
                # never had -- has nothing to write, validates an empty directory
                # against nothing and exits clean. That is how a run printed
                # `done: 0 B` over a 53.4 GiB request. See `_depot_fetched_nothing`.
                else:
                    empty = _depot_fetched_nothing(
                        dest, result, resolution.missing, depot.depot_id)
                    if empty:
                        failed += 1
                        global DEPOT_FETCHED_NOTHING
                        DEPOT_FETCHED_NOTHING = True
                        log.error(f"depot {depot.depot_id}: exited "
                                  f"{result.code} and fetched nothing -- {empty}. "
                                  f"Nothing was downloaded; this is not a "
                                  f"success.")
                        for line in result.tail.splitlines()[-6:]:
                            log.note(f"  {line}")
                        if not ctx.args.keep_going:
                            break

            ctx.emit({"appid": appid, "dest": str(dest),
                      "depots": results,
                      "failed": failed,
                      "ok": failed == 0})
            if failed:
                return 2

            # ---- record which build this is
            #
            # **Only after a clean run, and that ordering is the whole design.**
            # A `Zakuinfo.txt` is a claim about what is on disk; written after a
            # partial fetch it would name a build that is not there, and it would
            # be read by `zaku verify` as authority. A missing file says nothing
            # and costs one re-download; a wrong one is the failure this tool
            # spends its effort avoiding.
            _write_build_info(ctx, appid=appid, dest=dest, info=info,
                              plan=plan, depots=depots, results=results,
                              files=files, built_by_manifest=built_by_manifest,
                              resolution=resolution)

            log.say(f"done: {human(steamcmd.dir_size(dest))} in {dest}")
            return 0
        finally:
            # The keys file holds decryption keys for the depots this account is
            # entitled to. It exists only for the length of the run and is removed
            # whether the run succeeded, failed or was interrupted.
            if keys_dir is not None:
                shutil.rmtree(keys_dir, ignore_errors=True)
    finally:
        if staging is not None:
            shutil.rmtree(staging, ignore_errors=True)


def cmd_scan(ctx: Context) -> int:
    """Say what is in a game folder. Write nothing, and ask for nothing.

    The read-only counterpart to `fix`, and the one a UI's "inspect" button wants.
    `prep.py` has always been able to do this, but only as a script with its own
    argument parsing and its own exit codes; this puts it on the same footing as
    every other command.

    **It used to also print the command that would do the work.** That was the
    point of the command when `fix` needed permission: the scan's job was to find
    out what was needed and hand back the invocation. It does not any more, and
    keeping the two together made a read-only inspection read like a menu Ã¢â‚¬â€ so
    the evidence is here and the decision is the operator's.

    The exit code is unchanged and still means "something was found", because that
    is a fact about the folder rather than a recommendation. `0` for a folder with
    nothing Steam-shaped in it, `1` for one with something, `2` if a file could not
    be read at all.
    """
    step("scanning")
    directories = _game_dirs(ctx, "game")
    payloads = [_scan_one(d) for d in directories]
    unreadable = sum(p["unreadable"] for p in payloads)
    needed = any(p["verdict"] != "nothing" for p in payloads)

    if len(payloads) > 1:
        log.say("")
    if ctx.args.json:
        import json

        document = payloads[0] if len(payloads) == 1 else payloads
        print(json.dumps(document, indent=1))
    else:
        for payload in payloads:
            log.say(_scan_text(payload))

    if unreadable:
        return 2
    return 1 if needed else 0


def _scan_one(directory: Path) -> dict:
    """One game directory, as a JSON-able document.

    Separated from the printing so the same structure serves `--json`, the human
    rendering, and a caller driving this from a UI -- three consumers that
    previously would each have walked the report themselves.
    """
    import prep as _prep

    report = _prep.scan(directory)
    # Detection answers "what does this game import", never "what has been done
    # to it". A patched game still imports steam_api.dll -- the DLL was replaced,
    # not the import table -- so a re-scan of an already-patched game reports the
    # same verdict as a fresh one. Reading the journal is the only way to tell
    # them apart, and without this a queue over a library would keep claiming to
    # fix games it has already fixed.
    journal = fixjournal.read(directory)
    patched = bool(journal)
    return {
        "game": str(directory),
        "verdict": report.verdict,
        "patched": patched,
        "journal": str(fixjournal.path_for(directory)) if patched else "",
        "unreadable": report.unreadable,
        "api_by_name": [str(p) for p in report.api_by_name],
        "client_by_name": [str(p) for p in report.client_by_name],
        "exes": [{"path": str(e.path), "arch": e.arch, "readable": e.readable,
                  "why": e.why, "error": e.error,
                  "api_dlls": list(e.api_dlls),
                  "client_dlls": list(e.client_dlls),
                  "bind": e.bind, "bind_size": e.bind_size,
                  "variant": e.variant, "variant_why": e.variant_why,
                  "needs_steamless": e.needs_steamless,
                  "needs_api_emulator": e.needs_api_emulator,
                  "needs_client_emulator": e.needs_client_emulator,
                  "note": e.note}
                 for e in report.exes],
        "would_do": fix_mod.plan_for(report),
        "command": fix_mod.suggested_command(directory, report),
    }


def _scan_text(payload: dict) -> str:
    """The human rendering of one scan document.

    **This describes what is in a folder. It no longer tells the operator what to
    do about it.** It used to, and that was the whole reason the command existed:
    `prep` could name a verdict, `fix` needed permission, and the scan's job was to
    print the command that supplied it. `fix` no longer needs permission, so the
    two halves of that sentence -- "here is what I found" and "run this" -- have
    different owners, and keeping them in one place made a read-only inspection
    read like a menu.

    What survives deliberately: the evidence, in full, including *how* each verdict
    was reached. A report that cannot distinguish proof from evidence cannot be
    argued with, and this is the command an operator uses to look before deciding.
    """
    lines = [f"{payload['game']}: {len(payload['exes'])} executable(s), "
             f"{payload['unreadable']} unreadable -- {payload['verdict']}"]
    if payload.get("patched"):
        lines.append("  already patched by this tool "
                     f"(journal: {payload['journal']}); `zaku fix --restore` "
                     f"undoes it")
    by_name = payload.get("api_by_name") or []
    for exe in payload["exes"]:
        bits = [f"  {Path(exe['path']).name} ({exe['arch']})"]
        if exe["variant"]:
            bits.append(f"SteamStub {exe['variant']} -- {exe['variant_why']}")
        if exe["api_dlls"]:
            bits.append("imports " + ", ".join(exe["api_dlls"]))
        if exe["client_dlls"]:
            bits.append("imports " + ", ".join(exe["client_dlls"])
                        + ", which needs the emulated client")
        if not exe["readable"]:
            bits.append(f"not a readable PE -- {exe['why']}")
        elif not (exe["variant"] or exe["api_dlls"] or exe["client_dlls"]):
            # Not "nothing needed". That phrase is a claim about the *game*, and
            # when a Steamworks API is sitting in the tree with no import behind it
            # the game demonstrably needs something -- so a per-file line saying it
            # needs nothing is how this read "nothing needed" at folder level in the
            # first place. Says what was checked instead.
            bits.append("imports no Steam API"
                        if by_name else "nothing needed")
        lines.append("; ".join(bits))
    if by_name:
        lines.append("  a Steamworks API is present and no executable imports it, "
                     "so something loads it by name:")
        for item in by_name:
            lines.append("    " + _under(payload["game"], item))
        lines.append("  that is what a Mono game using Steamworks.NET does -- it "
                     "P/Invokes the DLL out of Game_Data/Plugins/, which is not a "
                     "PE import. Evidence, not proof; it is treated as needing the "
                     "emulator.")
    for item in payload.get("client_by_name") or []:
        lines.append("  an emulated steamclient is present and nothing imports it: "
                     + _under(payload["game"], item))
    if payload["would_do"]:
        lines.append("  a fix would do:")
        lines += ["    " + line for line in payload["would_do"]]
    if any(e["needs_client_emulator"] for e in payload["exes"]) or \
            payload.get("client_by_name"):
        lines.append("  ! this game also links steamclient, which needs a "
                     "different deployment this tool does not implement")
    return "\n".join(lines)


def _under(root: str, item: str) -> str:
    """`item` relative to `root` where it is, and unchanged where it is not.

    Windows paths compared as strings, so `relative_to` is the wrong tool for the
    general case; the fallback keeps the sentence readable rather than raising
    inside a rendering function.
    """
    try:
        return str(Path(item).relative_to(Path(root)))
    except ValueError:
        return item


def _fix_options(ctx: Context) -> "fix_mod.Options":
    """The `fix` flags, translated from opt-out back into what `fix` asks for.

    `fix.Options` still says "do this" -- `api_emulator`, `steamless` -- because
    that is what the library contract means and `batch` builds the same object.
    The CLI inverts it, so the flags read the way an operator thinks about them:
    `zaku fix <dir>` does both things, and `--no-emulator` / `--no-steamless` take
    one of them back.

    The legacy `--api-emulator` / `--steamless` spellings are **accepted and
    ignored**, not turned into exclusions. They used to mean "do this", so an
    old command line carrying them should keep doing what it always did. An
    invocation is never silently reinterpreted into its opposite, whatever the
    reason.
    """
    args = ctx.args
    no_emulator = bool(getattr(args, "no_emulator", False))
    no_steamless = bool(getattr(args, "no_steamless", False))
    # Read through `getattr` like the rest, because `fix` is built by `batch` and
    # by tests that do not go through this parser at all, and an attribute error
    # here would be a crash in a path that has nothing to do with DRM method.
    drm = getattr(args, "drm", "") or "steamless"
    # The env fallback is here rather than in `fix.Options`, because a default is
    # a decision a caller makes and `batch` builds this object too -- reading the
    # environment inside the library would make the same object mean two different
    # things depending on who built it.
    zakuro_dir = (getattr(args, "zakuro_dir", "") or ""
                 or os.environ.get("ZAKURO_DIR", ""))
    return fix_mod.Options(
        api_emulator=not no_emulator,
        steamless=not no_steamless,
        drm=drm,
        restore=args.restore,
        dry_run=args.dry_run,
        gbe_dir=args.gbe_dir,
        engine_dir=args.engine_dir,
        zakuro_dir=zakuro_dir,
        # Read with a default for the same reason as the appid below: `batch`'s
        # parser has no `--force`, and a flag it cannot spell must not be able to
        # crash it.
        force=bool(getattr(args, "force", False)),
        # Read with a default because `batch` builds the same object and its
        # parser has no such flag: there the appid comes from the lua package
        # per job, carried across by `_chain_fix`.
appid=int(getattr(args, "appid", 0) or 0),
          # Read with a default for the same reason: `batch`'s parser has no such
          # flag. It reaches the emulator through `goldberg.apply`, and it is the
          # operator's way out of the age rule for a modern game whose emulator
          # defaults still do not reach what it asks for.
          force_interfaces=bool(getattr(args, "force_interfaces", False)),
      )


def _game_dirs(ctx: Context, arg_name: str) -> list[Path]:
    """The game directories a `fix`/`scan` invocation names.

    Three sources -- explicit arguments, a list file, and a library root -- all
    resolved through `gamedirs`, because the two things that must never happen
    (two jobs on one directory, one job inside another) are not about where the
    paths came from.
    """
    candidates: list[gamedirs.Listed] = []
    given = list(getattr(ctx.args, arg_name, None) or [])
    candidates.extend(gamedirs.Listed(Path(p), "command line") for p in given)
    if getattr(ctx.args, "list", ""):
        candidates.extend(gamedirs.read_list(ctx.args.list))
    if getattr(ctx.args, "all_under", ""):
        candidates.extend(gamedirs.under(ctx.args.all_under))

    if not candidates:
        raise SystemExit("no game directory given: pass one as an argument, or "
                         "--list FILE, or --all-under DIR")

    kept, notes = gamedirs.resolve(candidates, emit=log.note)
    if not kept:
        raise SystemExit("none of the given paths is a directory:\n  "
                         + "\n  ".join(notes))
    if len(kept) > 1 and getattr(ctx.args, "restore", False):
        # Restoring a list is legitimate, but the journal decides what is undone,
        # so a wrong entry here is unrecoverable in a way a wrong entry on apply
        # is not. Said out loud rather than refused.
        log.warn("restoring several directories at once: each is undone from "
                 "its own journal, and only what those journals record will be "
                 "touched")
    return kept


def cmd_fix(ctx: Context) -> int:
    """Act on what `zaku prep` detected, or undo it.

    Detection and action are separate commands on purpose. `prep` never writes
    -- that is what makes its answer safe to run against a game somebody cares
    about -- so `fix` reads the same verdict and then does something about it,
    and `--dry-run` shows what it would do without doing it.

    All of it is `fix.game` (or `fix.many`, when several directories are named).
    This builds an `Options` and prints an `Outcome`, which is the same contract
    `fetch` offers the download side -- so a UI can drive the pipeline by calling
    the function, without going through argparse.
    """
    quiet = bool(getattr(ctx.args, "quiet", False))
    as_json = bool(getattr(ctx.args, "json", False))
    directories = _game_dirs(ctx, "game")
    options = _fix_options(ctx)

    # **Every game directory is checked, not just the first, and before anything
    # is opened for writing.** `safepath` bounds a run to the root it was handed;
    # it cannot tell that the root is a Steam install, because "inside a library"
    # is a property of the tree above the root, not of the root. So a caller that
    # pointed `fix` at its own Steam library -- or at a batch list that had picked
    # one up -- would patch it perfectly legally, which is the one thing the
    # boundary is supposed to make impossible. Refused here, where the message can
    # name the library, and before `step("fixing")` so a refusal reads as a refusal
    # rather than as a run that found nothing.
    allow_in_library = bool(getattr(ctx.args, "allow_in_steam_library", False))
    for one_dir in directories:
        guard_destination(one_dir, allow_in_library, what="fix")

    step("fixing")
    if len(directories) == 1:
        outcome = fix_mod.game(directories[0], options,
                               emit=_quiet_if(quiet or as_json))
        outcomes = [outcome]
    else:
        outcomes = fix_mod.many(directories, options,
                                emit=_quiet_if(quiet or as_json),
                                max_running=ctx.args.max_running,
                                stream=sys.stdout if not (quiet or as_json) else None)

    if as_json:
        import json

        print(json.dumps([o.to_dict() for o in outcomes], indent=1))
    elif quiet:
        for one in outcomes:
            print(one.detail or one.reason)
    else:
        for level, line in _fix_text(outcomes):
            (log.warn if level == log.WARNED else log.say)(line)
    return fix_mod.summarise(outcomes)


def _fix_text(outcomes: list) -> list[tuple[str, str]]:
    """The human rendering of a `zaku fix` run, as `(level, line)` pairs.

    Separated from the printing for the same reason `_scan_text` is: the one
    decision in this command nothing could reach was the condition below that
    offers an undo. The three restore guards in `zaku_check.py` pin the *data*
    it reads -- a successful restore reports `patched` with nothing changed --
    but they drive `fix.game`, so a revert of the condition itself would have
    left the suite green and put "Launch it, and `--restore` undoes it" after an
    undo again.

    The level is part of the answer rather than decoration. A refusal is a
    warning and a summary is a note, and returning pre-formatted strings would
    have made that choice untestable for the sake of a shorter return type.

    The undo offer is made once, from `outcomes[0]`, which is what the inline
    version did: under `--all-under` with several games it reads oddly either
    way, and narrowing it to one is not a decision to change while adding a
    guard to it.
    """
    lines: list[tuple[str, str]] = [(log.NOTED, "")]
    for one in outcomes:
        label = one.game if len(outcomes) > 1 else ""
        if one.appid:
            lines.append((log.NOTED,
                          f"{label + '  ' if label else ''}appid {one.appid}"))
        if not one.ok and one.reason:
            lines.append((log.WARNED, one.reason))

    first = outcomes[0] if outcomes else None
    # Only for a real patch. A dry run changed nothing, and telling someone to
    # launch a game and then offering to undo it would be advice about an event
    # that did not happen. A successful **restore** also reports `patched`, so the
    # state alone was not enough of a test -- after an undo this offered to undo
    # the undo.
    if (first is not None and first.state == fix_mod.PATCHED
            and (first.emulated or first.unpacked)):
        lines.append((log.NOTED, "Launch it. `zaku fix <dir> --restore` undoes "
                                 "everything above."))
    return lines


def _quiet_if(quiet: bool):
    """`log.note` normally, a silent collector when the caller wants quiet.

    The per-stage chatter goes to `log.note` while the CLI prints its own
    summary, so a quiet run must not lose the stage lines -- they are the record
    of what was done, and `Outcome.log` already holds a copy for a UI.
    """
    if not quiet:
        return log.note
    collected: list[str] = []
    return collected.append


def cmd_autopatch(ctx: Context) -> int:
    """`zaku autopatch` -- the small patcher.

    **A command beside `fix`, not a mode of it.** Everything that makes `fix`
    trustworthy is also what makes it long: seventeen outcome fields, a phase for
    the queue, the proxy deployment, Steamless, restore, and a refusal that
    negotiates with whatever else has touched the folder. All earned, all worth
    having -- and none of it what an operator wants when they have a folder and
    want the emulator in it.

    So the whole of this handler is: build the options, hand them to
    `autopatch.many`, print the outcomes, return the count. There is no pipeline
    logic here at all, exactly as `cmd_crack` has none -- the module decides what
    a patch is, and this decides how to say it.

    **The exit code is `1` when anything needs attention**, not only when
    something threw. A directory with no `steam_api` DLL, a folder another
    patcher owns and `--force` was not given, and an engine that is not installed
    are all "nothing was written and here is why", and all three are `1`.
    """
    directories = _game_dirs(ctx, "game")
    if not directories:
        log.warn("nothing to patch; name a game directory")
        return 2

    options = autopatch_mod.Options(
        appid=int(getattr(ctx.args, "appid", 0) or 0),
        gbe_dir=getattr(ctx.args, "gbe_dir", "") or "",
        force_interfaces=bool(getattr(ctx.args, "force_interfaces", False)),
        dry_run=bool(getattr(ctx.args, "dry_run", False)),
        restore=bool(getattr(ctx.args, "restore", False)),
        force=bool(getattr(ctx.args, "force", False)),
        patcher=getattr(ctx.args, "patcher", autopatch_mod.PATCHER_OWN)
                or autopatch_mod.PATCHER_OWN,
        zakuro_dir=(getattr(ctx.args, "zakuro_dir", "") or ""
                    or os.environ.get("ZAKURO_TOOL", "")),
        backend=getattr(ctx.args, "backend", "") or "",
        rune_profile=getattr(ctx.args, "rune_profile", "") or "",
        rune_drm=getattr(ctx.args, "rune_drm", "") or "",
        rune_mode=getattr(ctx.args, "rune_mode", "") or "",
    )
    # **A RUNE flag without the delegation that carries it is refused.** These
    # belong to `zakuro-tool`'s command line; with `--patcher zaku` there is no
    # command line to put them on, so accepting and ignoring them would report a
    # RUNE patch and produce a gbe_fork one. The refusal names both halves of
    # the command that works.
    _rune_used = [f"--{n}" for n in ("backend", "rune_profile", "rune_drm",
                                     "rune_mode")
                  if getattr(ctx.args, n, "")]
    if _rune_used and options.patcher != autopatch_mod.PATCHER_ZAKURO:
        log.warn(f"{', '.join(_rune_used)} only applies to "
                 f"--patcher {autopatch_mod.PATCHER_ZAKURO}; the default "
                 f"patcher is gbe_fork and has no RUNE equivalent. Nothing was "
                 f"written. Use: --patcher "
                 f"{autopatch_mod.PATCHER_ZAKURO} --backend rune")
        return 2
    if options.backend and not options.backend == autopatch_mod.RUNE_BACKEND:
        log.warn(f"unknown backend {options.backend!r}")
        return 2
    quiet = bool(getattr(ctx.args, "quiet", False))
    as_json = bool(getattr(ctx.args, "json", False))
    emit = (lambda *_a, **_k: None) if quiet else log.note

    _to_zip = (getattr(ctx.args, "to_zip", "") or "").strip()
    if _to_zip:
        # **Before `many`, and that ordering is the whole feature.** This branch
        # exists so the game is never written to, so calling `many` first -- which
        # patches the real folder -- would defeat it silently: the zip would come
        # out right and the install would come out modified.
        #
        # One zip, so one directory. A `--to-zip` naming one path cannot serve
        # several games: the names would collide and the second would overwrite
        # the first, which is how a "share my patch" step ships the wrong title.
        if len(directories) > 1:
            log.warn("--to-zip names one file, so it takes one game directory; "
                     f"{len(directories)} were given. Run it once per game.")
            return 2
        one = autopatch_mod.crack_zip(directories[0], _to_zip, options,
                                      emit=emit)
        autopatch_mod.emit_outcome(one)
        return 0 if one.ok else 1

    outcomes = autopatch_mod.many(
        directories, options, emit=emit,
        max_running=int(getattr(ctx.args, "max_running", 0) or 0))
    if as_json:
        for outcome in outcomes:
            json.dump(outcome.to_dict(), sys.stdout, indent=2, default=str)
            sys.stdout.write("\n")
    else:
        autopatch_mod.summarise(outcomes)
    return 1 if any(o.state == autopatch_mod.FAILED_STATE for o in outcomes) else 0


def cmd_crack(ctx: Context) -> int:
    """Package a patched game as a zip: the patch, without the game.

    A separate command rather than a `fix` flag, because it needs a *patched*
    directory and reading one is not the same act as writing one. `fix` changes a
    game; `crack` only looks at the journal and copies what it names, so it cannot
    patch anything by accident and needs none of the engine flags, the app id or
    the Steam-library guard.

    The zip is the inverse of the journal, so it holds exactly what this tool
    wrote -- never a file the depot shipped, which is the same rule the undo obeys
    for the same reason.
    """
    quiet = bool(getattr(ctx.args, "quiet", False))
    as_json = bool(getattr(ctx.args, "json", False))
    directory = Path(getattr(ctx.args, "game"))
    destination = getattr(ctx.args, "zip_path", "") or ""

    crack = crackzip.collect(directory)
    if not crack.ok:
        message = crack.describe()
        if as_json:
            print(json.dumps({"ok": False, "game": str(directory),
                              "problems": crack.problems}, indent=2))
        else:
            print(message, file=sys.stderr)
        return 1

    if getattr(ctx.args, "dry_run", False):
        if as_json:
            print(json.dumps({"ok": True, "game": str(directory),
                              "appid": crack.appid,
                              "summary": crack.describe(),
                              "files": crackzip.manifest(crack)["files"]},
                             indent=2))
        else:
            step(f"{crack.describe()} for appid {crack.appid or 'unknown'}")
            for entry in crack.entries:
                print(f"  {entry.arcname}  {entry.size:,} bytes"
                      + ("  (replaces the game's own)" if entry.replaces else ""))
            step("dry run: no zip was written")
        return 0

    if not destination:
        # Outside the game directory by default, and `build` refuses one inside it
        # -- a zip written over the install it describes is a patch that deletes
        # the game.
        destination = str(directory.parent / f"crack-{crack.appid or 'unknown'}.zip")

    ok, message = crackzip.build(directory, destination,
                                 emit=_quiet_if(quiet or as_json))
    if as_json:
        print(json.dumps({"ok": ok, "game": str(directory),
                          "zip": destination, "appid": crack.appid,
                          "message": message}, indent=2))
    elif not ok:
        print(message, file=sys.stderr)
    elif not quiet:
        step(message)
    return 0 if ok else 1


def _sub_args(ctx: Context, argv: list[str]):
    """Swap in another command's flags for the length of one call.

    **`--fetch` composes two commands, and each needs its own argparse
    namespace.** Reusing `ctx.args` and poking attributes into it fails
    immediately -- `cmd_luatools` reads `ctx.args.public` and the `fixes` parser
    has no such flag -- and the alternative, making every command tolerate every
    other command's flags, turns two parsers into one shared bag where a missing
    attribute is a crash rather than a refusal.

    So the sub-command is parsed properly, and `ctx.args` is put back afterwards
    whatever happens, including when the sub-command raises.
    """
    saved = ctx.args
    ctx.args = build_parser().parse_args(argv)
    return ctx


def _pick_fix(found: list):
    """Which fix to act on when a title has several: the one with a `fix` slot.

    Newest first, which is the order the service serves them in, and so the last
    one a title applies is the oldest build -- which is the one a version-pinned
    lua names. The first with a `fix` slot rather than simply the first, because
    a fix carrying only a lua is a manifest and nothing to apply.
    """
    for item in found:
        if getattr(item, "has_fix", False):
            return item
    return found[0]


def _fetch_one_fix(ctx: Context, target, found: list, out_dir: Path) -> int:
    """Download the build a fix was made for, then apply it. One command.

    **The order is the content of this function**, and it is the order LuaTools'
    own client uses: a fix's `manifest` slot is a lua pinning the exact depot
    manifests the fix was cut against, and the `fix` slot is a zip that goes over
    the game folder. Fetch the lua, download *that* build, then apply the zip --
    never the other way round, which is how app 3768760 ended up with a crack
    built for `7322178669849310269` sitting on a download of `88787727931606958`
    and dying with `0xc0000005` at the same address on every launch.

    **Every input can come from disk or from the service, and the service ones
    need a token.** In order of preference:

    - the lua: `--for-lua`, else the Steam client's `config/stplug-in/<appid>.lua`,
      else fetched (token)
    - the zip: `--from`, else fetched (token)

    So a machine with no token can still do this whole thing for any title whose
    lua it already has -- the common case, since LuaTools installs that lua as
    part of using the fix at all. What a token adds is starting from nothing.

    `--dry-run` prints the plan and stops, with no token spent and no byte moved.
    """
    appid = int(target.appid)
    if not found:
        raise SystemExit(f"no fix is published for {target.name or appid}")
    fix = _pick_fix(found)
    # **`--slot` here means "fetch this one and stop", not "which of the two
    # this command fetches anyway".** It exists because a front end asking for
    # the fix archive does not want the build: `zaku fixes --fetch` downloads the
    # game the fix was cut for and then applies the zip, which is right for a
    # terminal and wrong for a button labelled Fetch on one catalogue row. The
    # default path is untouched, ordering rule and all.
    only = (getattr(ctx.args, "slot", "") or "").strip().lower()
    if only and only not in gamefixes.SLOTS:
        raise SystemExit(
            f"--slot {only!r} is not a slot. It is "
            + " or ".join(repr(s) for s in gamefixes.SLOTS) + ".")
    if only and not fix.has_slot(only):
        raise SystemExit(
            f"this fix has no {only} slot. It carries "
            + (", ".join(s for s in gamefixes.SLOTS if fix.has_slot(s))
               or "neither slot") + ".")
    # **`fixauth.lua_token`, not `gamefixes.env_token`** -- environment first,
    # then the stored session, renewed on the way past if it is about to
    # expire. Resolved here, once, and passed down as the parameter every
    # `download` already takes, which is what keeps `gamefixes` reading the
    # environment and nothing else: a store lookup inside it would make a
    # signed-in machine behave differently from a guest one, and its checks
    # assert guest behaviour.
    token = fixauth.lua_token()
    out_dir = Path(out_dir).expanduser()
    args = ctx.args
    # Read once here and consulted at each fetch, rather than only being passed
    # down to `cmd_luatools` where the gate used to live. A rehearsal that stops
    # at the *last* step has already done the first two.
    dry_run = bool(getattr(args, "dry_run", False))

    # ---- 0. one slot, and nothing else ----
    if only == gamefixes.SLOT_MANIFEST:
        named = out_dir / fixapply.manifest_slot_name(fix)
        if dry_run:
            step(f"would fetch the lua pinning the build: {named} "
                 f"(1 of {gamefixes.DAILY_LIMIT} today)")
            return 0
        if not token:
            raise SystemExit(
                f"the lua is fetched with a lua.tools token and none is set. "
                f"Either set {gamefixes.ENV_TOKEN}, run `zaku auth luatools "
                f"--token <TOKEN>`, or point at a lua you have with --for-lua.")
        step("fetching the lua pinning the build")
        gamefixes.download(fix.id, gamefixes.SLOT_MANIFEST, named, token=token)
        log.note(f"  it names the build: pass it on with --for-lua \"{named}\"")
        return 0
    if only == gamefixes.SLOT_FIX:
        given = (getattr(args, "from_zip", "") or "").strip()
        archive = Path(given).expanduser() if given else \
            out_dir / fix.filename(gamefixes.SLOT_FIX)
        if given:
            step(f"using the fix you named: {archive}")
        elif dry_run:
            # Before the token gate, not after: a rehearsal sends no request, so
            # requiring a credential to print the plan would make `--dry-run`
            # fail on exactly the machine that needs it most -- the one with no
            # account yet, reading what the fetch would do before signing in.
            step(f"would fetch the fix: {archive} "
                 f"(1 of {gamefixes.DAILY_LIMIT} today)")
            return 0
        elif not token:
            # The same refusal `gamefixes.download` would raise, but said before
            # a directory is created, and naming the two things that fix it.
            raise SystemExit(
                f"fetching the fix's own zip needs a lua.tools token, and none "
                f"is set. Either set {gamefixes.ENV_TOKEN}, store one with "
                f"`zaku auth luatools --token <TOKEN>`, or point at a zip you "
                f"already have with --from.")
        else:
            step("fetching the fix")
            gamefixes.download(fix.id, gamefixes.SLOT_FIX, archive, token=token)
        log.note("  apply it with:")
        log.note(f"    zaku fixapply \"<game dir>\" --from \"{archive}\" "
                 f"--fix-id {fix.id}" + (f" --title {fix.title}" if fix.title else ""))
        return 0

    # ---- 1. the lua ----
    lua = Path(args.for_lua).expanduser() if getattr(args, "for_lua", "") else None
    if lua is None:
        root = _named_steam_root(ctx)
        if root is not None:
            local = probe.stplugin_plan(root, appid)
            if local["found"]:
                lua = Path(local["path"])
                step(f"using the lua already installed: {lua}")
            elif fix.has_slot(gamefixes.SLOT_MANIFEST):
                log.note(f"{local['note']}, so the build cannot be pinned from "
                         f"what is on this machine")
    if lua is None and fix.has_slot(gamefixes.SLOT_MANIFEST):
        if not token:
            raise SystemExit(
                f"this fix pins the build it was made for in a lua, and this "
                f"machine has neither that lua nor a lua.tools token. Point at "
                f"it with --for-lua, or set {gamefixes.ENV_TOKEN} to fetch it. "
                f"Applying the fix without it is what crashed app 3768760.")
        if dry_run:
            # **A rehearsal must not spend the quota.** `--dry-run` is documented
            # as "which lua, which build, which zip -- and stop", and every part
            # of that is answerable from the catalogue: the lua and the zip are
            # named by `fix`, and the build is whatever the lua pins. None of it
            # requires the bytes.
            #
            # This used to fetch both anyway -- 217 MB and two of the server's
            # 25/day, on a run advertised as writing nothing. The gate lived in
            # `cmd_luatools`, which is the *third* step, so everything ahead of it
            # had already happened by the time the rehearsal stopped.
            named = out_dir / fixapply.manifest_slot_name(fix)
            step(f"would fetch the lua pinning the build: {named} "
                 f"(1 of {gamefixes.DAILY_LIMIT} today)")
            log.note(f"    its name comes from the catalogue: "
                     f"{fix.manifest_filename}. The build it pins is inside it, "
                     f"so a rehearsal cannot say which build that is without "
                     f"fetching it -- point at one with --for-lua, or accept "
                     f"that the real run is where the build gets named.")
            lua = named
        else:
            step("fetching the lua pinning the build")
            lua = out_dir / fixapply.manifest_slot_name(fix)
            gamefixes.download(fix.id, gamefixes.SLOT_MANIFEST, lua, token=token)
    if lua is None:
        log.warn(f"this fix ships no lua, so the build it wants is unknown. It "
                 f"will be applied to whatever is there -- which is what Ryuu's "
                 f"archives require, and cannot be checked.")
    elif lua.is_file():
        try:
            plan = luatools.read_lua(lua)
        except (OSError, ValueError) as exc:
            raise SystemExit(f"{lua} could not be read: {exc}")
        if plan.depots:
            step("this fix is for "
                 + ", ".join(f"depot {d} manifest {m}"
                             for d, m in sorted(plan.depots.items())))

    # ---- 2. the zip ----
    archive = Path(args.from_zip).expanduser() if getattr(args, "from_zip", "") else None
    if archive is None:
        if not token:
            raise SystemExit(
                f"fetching the fix's own zip needs a lua.tools token, and none "
                f"is set. Either set {gamefixes.ENV_TOKEN}, or point at a zip "
                f"you already have with --from.")
        archive = out_dir / fix.filename(gamefixes.SLOT_FIX)
        if dry_run:
            step(f"would fetch the fix: {archive} "
                 f"(1 of {gamefixes.DAILY_LIMIT} today)")
        else:
            step("fetching the fix")
            gamefixes.download(fix.id, gamefixes.SLOT_FIX, archive, token=token)

    # ---- 3. the build, from the lua ----
    if lua is not None and lua.is_file():
        step(f"downloading the build it names, via {lua}")
        argv = ["luatools", str(lua), "--out", str(out_dir), "--app", str(appid)]
        # **Forwarded, and this block used to forward nothing.** `cmd_luatools`
        # reads `ctx.args.login` and `ctx.depotdownloader_exe`, neither of which
        # this hand-built argv could set -- so `--fetch` ran its download
        # anonymously no matter what the operator asked for, and a depot needing
        # an app token failed with the same 401 as one needing no login at all.
        # The credentials themselves are not forwarded and must not be: they
        # already live on `ctx.creds`, which `_sub_args` leaves alone, so the
        # password never passes through an argv and never reaches a log.
        if getattr(args, "login", False):
            argv.append("--login")
        # **The platform, forwarded.** `--os` never reached `cmd_luatools` at
        # all -- the flag did not exist there -- so `--fetch` downloaded
        # whatever the lua pinned, and a fix's manifest slot commonly pins a
        # `[(linux, 64-bit)]` depot beside the windows one. That cost
        # bandwidth, disk, and one of the service's 25 fetches a day.
        if (getattr(args, "os", "") or "").strip():
            argv += ["--os", str(args.os).strip()]
        if getattr(args, "all_platforms", False):
            argv.append("--all-platforms")
        for flag, name in (("--config-vdf", "config_vdf"),
                           ("--depotdownloader", "depotdownloader")):
            value = (getattr(args, name, "") or "").strip()
            if value:
                argv += [flag, value]
        if getattr(args, "dry_run", False):
            argv.append("--dry-run")
        try:
            code = cmd_luatools(_sub_args(ctx, argv))
        finally:
            ctx.args = args
        if code:
            log.error(f"the download failed (exit {code}); nothing was applied")
            return code

    # ---- 4. apply ----
    dest = appinfo_mod.destination(out_dir, appid, "", f"app {appid}")
    argv = ["fixapply", str(dest), "--from", str(archive),
            "--appid", str(appid), "--fix-id", str(fix.id)]
    if fix.title:
        argv += ["--title", str(fix.title)]
    if lua is not None:
        argv += ["--for-lua", str(lua)]

    if getattr(args, "dry_run", False):
        # **A rehearsal has to finish, or it rehearses nothing.** `fixapply`
        # refuses a directory that is not there, which is right for a real run and
        # wrong here: nothing has been downloaded because that is what a dry run
        # means. So the step is reported rather than attempted where the folder is
        # absent -- and **where it does exist, its exit code is returned**, not
        # swallowed. This block discarded it, so a rehearsal found a real problem
        # and still exited 0.
        argv.append("--dry-run")
        step(f"applying {archive.name} to {dest}")
        applied = 0
        if dest.is_dir():
            try:
                applied = cmd_fixapply(_sub_args(ctx, argv))
            finally:
                ctx.args = args
        else:
            log.note(f"{dest} does not exist -- nothing was downloaded, because "
                     f"this was a dry run. Without --dry-run it is created by "
                     f"the step above.")
        ctx.emit({"fetched": False, "dry_run": True, "appid": appid,
                  "lua": str(lua or ""), "archive": str(archive),
                  "dest": str(dest), "ok": applied == 0})
        return applied

    try:
        return cmd_fixapply(_sub_args(ctx, argv))
    finally:
        ctx.args = args


def _estimate_total(plan, depots, files: dict[int, Path],
                    log_say=None) -> tuple[int, list[str]]:
    """How big this download is, and which depots the figure does not cover.

    **Every depot in `depots` has to contribute, and the lua only sizes the ones
    it knows about.** `plan.sizes` comes from the lua's *optional* third argument
    to `setManifestid`, so a lua that pins a depot without giving its size leaves
    that depot worth nothing in the total -- while it is still downloaded at its
    full weight. The old form was

        sum(plan.sizes.get(d.depot_id, 0) for d in depots if plan) or ...

    where such a depot came out as **0**, and the `or` fallback only fired when
    the lua total was zero *overall*. So a run could quote 6.70 GiB and move 60
    -- and `_free_space_check` passes happily on a number that wrong, which is
    worse than no check because it reads as one.

    Returns `(total, unsized)`. **A depot whose size cannot be read is a floor,
    not a ceiling**: the caller is handed the list so it can say the figure is a
    floor rather than invent a number, because an invented number would put the
    same wrong answer back into the free-space check.

    A separate function rather than inline, because the check has to be able to
    call the real thing: a check that re-implements this loop is a check of its
    own arithmetic, and a mutation aimed here would find nothing fired -- which
    is indistinguishable from a blind check.
    """
    total = 0
    unsized: list[str] = []
    for depot in depots:
        known = plan.sizes.get(depot.depot_id, 0) if plan else 0
        if known:
            total += known
            continue
        header = manifest_mod.read(files[depot.depot_id]) \
            if depot.depot_id in files else None
        if header and header.size_on_disk:
            total += header.size_on_disk
        else:
            unsized.append(str(depot.depot_id))
    if unsized and log_say:
        log_say(f"{len(unsized)} depot(s) have no readable manifest file, so "
                f"their size is not in this estimate: "
                f"{', '.join(unsized[:10])}. What is quoted is therefore a "
                f"floor, and the free-space check can only be as good as it is.")
    return total, unsized


# The four fix sources, as the flags that select them. `ryuu` is its own branch
# because it needs a credential; the other two are `linkfixes` sources and share
# a branch because they are the same shape -- a public JSON link list keyed by
# build id. One tuple, so the "pick one" refusal and the parser cannot drift.
_FIX_SOURCE_FLAGS = ("ryuu",) + linkfixes.SOURCES


def cmd_fixes(ctx: Context) -> int:
    """What fixes exist for a title, or for a tag, and which are applied here.

    **Read-only, and guest-safe.** Both catalogue endpoints are public and both
    were verified live, so this command works on a machine with no lua.tools
    account at all. Only the *download* needs a token, and that lives on
    `fixapply` / `gamefixes.download` rather than here.

    Three shapes, because they answer three different questions and one flag
    cannot answer all three:

    - `zaku fixes 2161700` -- this title. Asked of the **server**, not the cached
      catalogue, so a fix published since the catalogue was fetched is not
      reported as "none". That is the difference between a cached third-party view
      and the thing that knows.
    - `zaku fixes --tag voices38-crack` -- everything carrying a tag. The only
      shape that needs the whole catalogue, and the one that is a browse.
    - `zaku fixes <game dir> --applied` -- what is applied *in this folder*, read
      from `fixrecord`. No network at all.

    Exit codes mirror `scan`, which is the sibling read-only command: **0**
    nothing to do, **1** something to do, **2** could not read. So a script can
    branch on it without parsing prose -- and `scan`'s meaning is preserved
    rather than inverted, which would have made `--applied` on a clean game look
    like a failure.
    """
    as_json = bool(getattr(ctx.args, "json", False))
    quiet = bool(getattr(ctx.args, "quiet", False))
    # No `emit = _quiet_if(...)` here, unlike `cmd_crack`: every branch below
    # gates on `as_json` / `quiet` itself, because the three shapes write to
    # different streams. Binding it to a name and never reading it would have
    # looked like the quiet flag worked while doing nothing.
    query = (getattr(ctx.args, "game", "") or "").strip()
    tag = (getattr(ctx.args, "tag", "") or "").strip()
    search = (getattr(ctx.args, "search", "") or "").strip()

    # **Four fix sources, and three of them leave before the lua.tools shapes
    # are considered.** Each is a different service with a different credential,
    # a different key and a different answer to "is it fetchable at all", so they
    # are separate branches rather than one branch with a flag. Choosing two at
    # once is refused by name instead of silently picking one: `--ryuu
    # --crakfiles` is a question about which catalogue answered, and a run that
    # quietly preferred the first one would look like the other was empty.
    picked = [flag for flag in _FIX_SOURCE_FLAGS
              if getattr(ctx.args, flag, False)]
    if len(picked) > 1:
        raise SystemExit(
            f"{' and '.join('--' + f for f in picked)} ask two different "
            f"catalogues. Pick one: " + ", ".join('--' + f for f in _FIX_SOURCE_FLAGS)
            + ".")
    # `--ryuu-request` is a *kind*, not a source: it selects one of Ryuu's three
    # request endpoints, so it needs `--ryuu` to say which service is being asked.
    # Left alone it would fall through into the catalogue browse below, which is
    # the opposite of what it asks for -- and would look like it had worked.
    asked = (getattr(ctx.args, "ryuu_request", "") or "").strip()
    if asked and not getattr(ctx.args, "ryuu", False):
        raise SystemExit(
            f"--ryuu-request asks Ryuu, so it needs --ryuu with it: "
            f"zaku fixes <appid> --ryuu --ryuu-request {asked}.")
    if (getattr(ctx.args, "ryuu_branch", "") or "").strip() and not asked:
        raise SystemExit(
            "--ryuu-branch names the branch `--ryuu-request branch` asks for and "
            "means nothing without it. Nothing was sent.")
    if picked:
        if not query:
            raise SystemExit(
                f"`--{picked[0]}` needs a game: zaku fixes <appid> --{picked[0]}")
        if picked[0] == "ryuu":
            if asked:
                return _ryuu_request(ctx, asked)
            return _ryuu_for_appid(ctx, as_json)
        return _link_for_appid(ctx, as_json, picked[0])

    # Ã¢â€â‚¬Ã¢â€â‚¬ what is applied in a directory. No network, so it runs first and alone.
    if getattr(ctx.args, "applied", False):
        directory = Path(query)
        if not directory.is_dir():
            print(f"{directory} is not a directory", file=sys.stderr)
            return 2
        found = fixrecord.applied(directory)
        if as_json:
            print(json.dumps({"game": str(directory),
                              "applied": [a.to_dict() for a in found]}, indent=1))
        elif not found:
            step(f"no fix has been applied to {directory} by this tool")
        else:
            step(f"{len(found)} fix record(s) in {directory}")
            for item in found:
                print(fixrecord.describe_one(item), file=sys.stderr)
        # 1 when something is applied and still there, 0 when there is nothing to
        # do or only records whose files are gone -- a leftover record is not work
        # waiting to be done.
        return 1 if any(a.state == fixrecord.STATE_APPLIED
                        or a.state == fixrecord.STATE_DRIFTED for a in found) else 0

    # Ã¢â€â‚¬Ã¢â€â‚¬ a browse. Needs the catalogue, and the catalogue is the whole catalogue.
    if tag or search or not query:
        try:
            catalogue = gamefixes.listings()
        except gamefixes.Unreachable as exc:
            if as_json:
                print(json.dumps({"ok": False, "error": str(exc)}, indent=1))
            else:
                print(str(exc), file=sys.stderr)
            return 2

        if tag:
            rows = catalogue.with_slug(tag)
            if not rows:
                known = ", ".join(t.slug for t in catalogue.tags)
                message = f"no game carries the tag {tag!r}. Known: {known}"
                if as_json:
                    print(json.dumps({"ok": True, "tag": tag, "games": [],
                                      "tags": [t.to_dict() for t in catalogue.tags]},
                                     indent=1))
                else:
                    print(message, file=sys.stderr)
                return 0
        else:
            rows = catalogue.search(search) if search else catalogue.games

        if as_json:
            print(json.dumps({"ok": True, "games": [g.to_dict() for g in rows],
                              "tags": [t.to_dict() for t in catalogue.tags]},
                             indent=1))
        elif not quiet:
            step(f"{len(rows)} game(s) of {len(catalogue.games)} in the "
                 f"fix catalogue")
            for game in rows:
                names = ", ".join(t.name for t in game.tags)
                print(f"  {game.appid:>8}  {game.name}  [{names}]  "
                      f"{game.fix_count} fix(es)", file=sys.stderr)
        return 1 if rows else 0

    # Ã¢â€â‚¬Ã¢â€â‚¬ one title, asked of the server.
    try:
        target = gamefixes.resolve(query)
        if not target.appid:
            print(target.note or f"could not resolve {query!r}", file=sys.stderr)
            return 1
        found = gamefixes.fixes(target.appid)
    except gamefixes.Unreachable as exc:
        if as_json:
            print(json.dumps({"ok": False, "error": str(exc)}, indent=1))
        else:
            print(str(exc), file=sys.stderr)
        return 2

    label = f"{target.name} (app {target.appid})" if target.name \
        else f"app {target.appid}"

    # Ã¢â€â‚¬Ã¢â€â‚¬ the whole workflow in one command, in the only order that works.
    if getattr(ctx.args, "fetch", False):
        out_dir = Path(getattr(ctx.args, "out", "") or DEFAULT_ROOT)
        return _fetch_one_fix(ctx, target, found, out_dir)

    if as_json:
        print(json.dumps({"ok": True, "resolved": target.to_dict(),
                          "game": target.name, "appid": target.appid,
                          "fixes": [f.to_dict() for f in found]}, indent=1))
    elif not quiet:
        if not found:
            step(f"{label}: no fixes published")
            if target.note:
                step(target.note)
            step("a fix is applied with `zaku fixapply`, and needs a zip you "
                 "already have -- see README for the token")
        else:
            step(f"{label}: {len(found)} fix(es)")
            for item in found:
                print(f"  {gamefixes.describe(item)}", file=sys.stderr)
                if item.description:
                    first = item.description.strip().splitlines()[0].lstrip("# ").strip()
                    if first:
                        print(f"      {first[:110]}", file=sys.stderr)
                # **The manifest slot is the build, and `slots: manifest+fix` does
                # not say so.** The lua it carries pins the exact manifests the
                # fix was cut against -- it is the download descriptor, not
                # documentation -- and LuaTools installs it at
                # `config/stplug-in/<appid>.lua`. For app 3768760 that file pins
                # 7322178669849310269 while a freshly generated download package
                # pins 88787727931606958, and applying the fix to the wrong build
                # crashed the game with a fault at a fixed offset. The tool had
                # both numbers and compared neither.
                if item.has_slot(gamefixes.SLOT_MANIFEST):
                    _say_local_pinning_lua(ctx, int(target.appid))
    return 1 if found else 0


def _named_steam_root(ctx: Context) -> Path | None:
    """The Steam install this run was pointed at, or `None`.

    **`--steam-root` first, then `ZY_STEAM_ROOT`, and nothing else** --
    `entitlement.steam_roots()`'s rule, applied here because that function reads
    the environment only and a flag saying the same thing should win over it.

    The shape check is the same one `entitlement.find_steam_root` does, kept
    rather than deferred to that function because it already returned the wrong
    answer once: given a path that is not a Steam install, a lua lookup against
    it is a silent "nothing found", which reads as "you have no lua" when the
    truth is "you pointed me somewhere else".
    """
    named = (str(getattr(ctx.args, "steam_root", "") or "").strip()
             or entitlement.env_steam_root())
    if not named:
        return None
    root = Path(named).expanduser()
    if (root / "steamapps").is_dir() or (root / "config").is_dir():
        return root
    return None


def _say_local_pinning_lua(ctx: Context, appid: int) -> None:
    """Where this machine's pinning lua for `appid` is, and what it pins.

    **Token-free and entirely local**, which is why it is worth having at all
    while the fix catalogue can be browsed but not downloaded: the lua is either
    already installed or it is not, and if it is, the correct build is knowable
    without a token.

    The Steam root is not guessed. `entitlement.steam_roots()` returns exactly
    what `--steam-root` or `ZY_STEAM_ROOT` named, and says so when neither has --
    which is the right behaviour here, because the alternative is a search list
    of places to go looking inside somebody's Steam installation.
    """
    root = _named_steam_root(ctx)
    if root is None:
        print("  this fix ships a lua pinning the build it was made for; name "
              "your Steam install to see whether you have it:",
              file=sys.stderr)
        print("      ZY_STEAM_ROOT=C:\\Steam   (or --steam-root)", file=sys.stderr)
        return
    plan = probe.stplugin_plan(root, appid)
    if not plan["found"]:
        print(f"  this fix ships a lua pinning the build it was made for, and "
              f"you do not have it: {plan['note']}",
              file=sys.stderr)
        print(f"      fetching it needs a lua.tools token ({gamefixes.ENV_TOKEN}"
              f"); without one, `zaku luatools` will fetch whatever manifest "
              f"whatever lua you use pins --", file=sys.stderr)
        print("      so use the fix's own lua, not a freshly generated "
              "download package.", file=sys.stderr)
        return
    pinned = ", ".join(f"depot {d} manifest {m}"
                       for d, m in sorted(plan["depots"].items()))
    print(f"  this fix ships a lua pinning the build it was made for, and you "
          f"have it: {plan['path']}", file=sys.stderr)
    if pinned:
        print(f"      pins {pinned}", file=sys.stderr)
    if plan["note"]:
        print(f"      {plan['note']}", file=sys.stderr)
    print(f"      download that build with:  zaku luatools \"{plan['path']}\"",
          file=sys.stderr)


def cmd_auth(ctx: Context) -> int:
    """Report on, store, or remove the credentials the fix sources need.

    Three actions, and the default is the one that cannot do harm: `status`
    reports whether a credential exists and **never prints it**. `ryuu` stores
    one the operator pastes; `logout` deletes it.

    **Nothing here reads another application's files.** The DPAPI route --
    decrypting LuaTools' `%AppData%\\LuaToolsGui\\auth.dat` -- was designed,
    written down in `PLAN.md`, and then declined, because it means lifting a
    session token out of somebody else's credential store. What this tool reads
    is what the operator hands it.
    """
    action = getattr(ctx.args, "action", "status")
    as_json = bool(getattr(ctx.args, "json", False))

    if action == "ryuu":
        value = (getattr(ctx.args, "cookie", "") or "").strip()
        api_key = (getattr(ctx.args, "key", "") or "").strip()
        if not value and not api_key:
            # Neither is required to *browse* -- `zaku fixes` works as a guest --
            # and only a download needs one, so the refusal names the two and
            # says which of them has actually been measured.
            print("store one of the two Ryuu credentials:", file=sys.stderr)
            print(f"  session cookie: log in at {fixauth.RYUU_BASE} once, then "
                  f"F12 -> Application -> Cookies -> {fixauth.RYUU_BASE} -> copy "
                  f"'{fixauth.COOKIE_NAME}'", file=sys.stderr)
            print("      zaku auth ryuu --cookie <VALUE>", file=sys.stderr)
            print(f"  API key: from the generator, or already in "
                  f"{fixauth.RYUU_KEY_ENV}", file=sys.stderr)
            print("      zaku auth ryuu --key <KEY>", file=sys.stderr)
            print("  the cookie is the one measured to download a fix archive; "
                  "the key is documented for the generator API and named by the "
                  "archive's 401, and has not been measured here",
                  file=sys.stderr)
            return 2
        where: list[str] = []
        try:
            if value:
                session = fixauth.store(value, origin="ryuu")
                where.append(str(fixauth.session_path()))
            if api_key:
                where.append(str(fixauth.store_ryuu_key(api_key)))
        except (ValueError, OSError) as exc:
            print(str(exc), file=sys.stderr)
            return 2
        if as_json:
            print(json.dumps({"stored": True, **fixauth.describe(),
                              "key": fixauth.describe_ryuu_key()}, indent=1))
        else:
            for path in where:
                log.note(f"stored at {path}")
            log.note("  the values are not printed and never will be. "
                     "`zaku auth logout` removes them.")
        return 0

    if action == "luatools":
        code = (getattr(ctx.args, "code", "") or "").strip()
        pasted = (getattr(ctx.args, "token", "") or "").strip()
        if pasted:
            # **The token route: no network, no exchange, no refresh token.**
            # It exists because a token somebody already has in hand is a
            # credential, and the only other way in was a Discord login code --
            # which is fine until the bot is unreachable or the session has no
            # refresh and expires. Stored beside the session and used until the
            # service refuses it; `lua_token` orders the four sources.
            try:
                where_token = fixauth.store_lua_token(pasted)
            except (OSError, ValueError) as exc:
                print(str(exc), file=sys.stderr)
                return 2
            if as_json:
                print(json.dumps({"stored": True,
                                  **fixauth.describe_lua_token()}, indent=1))
            else:
                log.note(f"stored at {where_token}")
                log.note("  the value is never printed. It has no refresh token, "
                         "so it works until the service refuses it; "
                         "`zaku auth logout --service luatools` removes it.")
            return 0
        if not code:
            print("a login code goes after --code, or a token after --token",
                  file=sys.stderr)
            print("  run `/login` in the LuaTools Discord bot; it answers with a "
                  "6-character code that is valid for five minutes",
                  file=sys.stderr)
            print("  then: zaku auth luatools --code ABC123", file=sys.stderr)
            print("  or paste a token you already have: zaku auth luatools "
                  "--token <TOKEN>", file=sys.stderr)
            print("  browsing needs none of this: `zaku fixes` works as a guest",
                  file=sys.stderr)
            return 2
        import luatoolsauth as _lta
        try:
            session = _lta.sign_in(code)
            path = fixauth.store_lua(session)
        except _lta.LoginFailed as exc:
            print(str(exc), file=sys.stderr)
            return 2
        except (OSError, ValueError) as exc:
            print(str(exc), file=sys.stderr)
            return 2
        if as_json:
            print(json.dumps({"stored": True, **fixauth.describe_lua()}, indent=1))
        else:
            log.note(f"signed in{(' as ' + session.email) if session.email else ''}")
            log.note(f"  at {path}")
            log.note("  the value is never printed, and this session renews "
                     "itself. `zaku auth logout --service luatools` removes it.")
        return 0

    if action == "csrin":
        value = (getattr(ctx.args, "cookie", "") or "").strip()
        if not value:
            # There is no login route here and the refusal says why: the board's
            # form is a POST with a token and a captcha, so what can be stored is
            # what a browser already sent, not a password this tool would replay.
            print("store the Cookie header from a signed-in cs.rin.ru request:",
                  file=sys.stderr)
            print(f"  log in at {csrin.BASE}/ once, then F12 -> Network -> any "
                  f"viewtopic request -> Request Headers -> Cookie",
                  file=sys.stderr)
            print("      zaku auth csrin --cookie '<name>=<value>; <name>=<value>'",
                  file=sys.stderr)
            print(f"  or export {fixauth.CSRIN_ENV}; the value is never printed",
                  file=sys.stderr)
            print("  browsing a member forum needs one: the index is public and "
                  "f=20/f=22 answer 401 without it", file=sys.stderr)
            return 2
        try:
            where = fixauth.store_csrin(value)
        except (ValueError, OSError) as exc:
            print(str(exc), file=sys.stderr)
            return 2
        if as_json:
            print(json.dumps({"stored": True, **fixauth.describe_csrin()},
                             indent=1))
        else:
            log.note(f"stored at {where}")
            log.note("  the value is never printed. `zaku auth logout --service "
                     "csrin` removes it.")
        return 0

    if action == "logout":
        wanted = (getattr(ctx.args, "service", "") or "").strip()
        removed = fixauth.logout()
        # The key goes with the cookie: they are one service's credentials, and a
        # logout that left a live key behind would report a removal it did not do.
        removed_key = fixauth.drop_ryuu_key()
        removed_lua = False
        removed_lua_token = False
        # The Hubcap key joins the two with an empty `--service`: a logout that
        # left one of the four credentials behind would report a removal it did
        # not do, which is the rule the two lines below are already written to.
        removed_hubcap = (fixauth.drop_hubcap_key()
                          if wanted in ("", "hubcap") else False)
        # The upload token joins them for the same reason, with one difference:
        # no `--service` names it, because it is not a service's credential. A
        # bare logout is the only thing that can remove it, so it is removed
        # there and nowhere else rather than being left behind silently.
        removed_upload = (fixauth.drop_upload_token()
                          if wanted == "" else False)
        # cs.rin.ru joins the named ones: a bare logout removes it with the rest,
        # because a removal that leaves a session behind reports a removal it did
        # not do -- the rule this whole branch is written to.
        removed_csrin = (fixauth.drop_csrin()
                         if wanted in ("", "csrin") else False)
        if wanted in ("", "luatools"):
            # The pasted token goes with the session: both are lua.tools
            # credentials, and a logout that left one behind would report a
            # removal it did not do -- the same rule the Ryuu key follows.
            removed_lua = fixauth.drop_lua()
            removed_lua_token = fixauth.drop_lua_token()
        if as_json:
            print(json.dumps({"removed": removed, "key_removed": removed_key,
                              "luatools_removed": removed_lua,
                              "hubcap_removed": removed_hubcap,
                              "upload_removed": removed_upload,
                              "csrin_removed": removed_csrin,
                              **fixauth.describe(),
                              "key": fixauth.describe_ryuu_key(),
                              "luatools": fixauth.describe_lua(),
                              "hubcap": fixauth.describe_hubcap_key(),
                              "upload_token":
                                  fixauth.describe_upload_token(),
                              "csrin": fixauth.describe_csrin()}, indent=1))
        elif removed:
            log.note(f"removed {fixauth.session_path()}")
        if removed_key:
            log.note(f"removed {fixauth.ryuu_key_path()}")
        # All four are consulted, not the Ryuu pair alone: `--service hubcap` on a
        # machine with no hubcap key used to print "no stored credential to
        # remove" *after* removing one, because the first two were the only ones
        # this condition knew about.
        if not (removed or removed_key or removed_lua or removed_lua_token
                or removed_hubcap or removed_upload or removed_csrin):
            log.note("no stored credential to remove")
        if removed_lua:
            log.note(f"removed {fixauth.lua_session_path()}")
        if removed_lua_token:
            log.note(f"removed {fixauth.lua_token_path()}")
        if removed_hubcap:
            log.note(f"removed {fixauth.hubcap_key_path()}")
        if removed_csrin:
            log.note(f"removed {fixauth.csrin_cookie_path()}")
        if removed_upload:
            log.note(f"removed {fixauth.upload_token_path()}")
        return 0

    info = fixauth.describe()
    key = fixauth.describe_ryuu_key()
    hubcap = fixauth.describe_hubcap_key()
    if as_json:
        print(json.dumps({**info, "key": key,
                          "luatools": fixauth.describe_lua(),
                          "luatools_token": fixauth.describe_lua_token(),
                          "hubcap": hubcap,
                          "upload_token":
                              fixauth.describe_upload_token()},
                         indent=1))
    else:
        print(fixauth.describe_text())
        print("")
        print(fixauth.describe_ryuu_key_text())
        print("")
        print(fixauth.describe_lua_text())
        print("")
        # **Reported but not settable here**: the store exists so the page's field
        # has somewhere to write, and a `zaku auth hubcap --key` would be a second
        # way to do what `ZY_HUBCAP_KEY` already does. Saying it exists is the
        # part that matters -- a status that omits one of the four credentials is
        # a status that reads as "nothing stored" while a download works.
        print(f"hubcap key: {'stored' if hubcap['present'] else 'none stored'} "
              f"({hubcap['path']})"
              + (f", and {fixauth.HUBCAP_KEY_ENV} is set" if hubcap["from_env"] else "")
              + ". The value is never printed.")
        print("")
        # The fifth credential, and the only one no service owns: the page's
        # Keys view stores it, `zaku upload` spends it, and a status that stops
        # at four reads as "nothing stored" while an upload works.
        upload_token = fixauth.describe_upload_token()
        if upload_token["from_env"] and upload_token["present"]:
            print(f"upload token: stored at {upload_token['path']}, but "
                  f"{fixauth.UPLOAD_TOKEN_ENV} is set and wins. The value is "
                  f"never printed.")
        elif upload_token["from_env"]:
            print(f"upload token: none stored; {fixauth.UPLOAD_TOKEN_ENV} is what "
                  f"an upload would send. A stored one would live at "
                  f"{upload_token['path']}.")
        elif upload_token["present"]:
            print(f"upload token: stored at {upload_token['path']}. The value is "
                  f"never printed.")
        else:
            print(f"upload token: none stored (expected at "
                  f"{upload_token['path']}). Paste one in the page's Keys "
                  f"view, or set {fixauth.UPLOAD_TOKEN_ENV}.")
        # cs.rin.ru is reported with the rest: a credential nobody can see the
        # state of is a credential people re-paste over a working one.
        csrin = fixauth.describe_csrin()
        if csrin["from_env"]:
            print(f"csrin: {fixauth.CSRIN_ENV} is set and wins over anything "
                  f"stored. The value is never printed.")
        elif csrin["present"]:
            print(f"csrin: a session cookie is stored at {csrin['path']}. The "
                  f"value is never printed.")
        else:
            print(f"csrin: no session cookie (expected at {csrin['path']}). "
                  f"The board's member forums answer 401 without one; "
                  f"`zaku auth csrin --cookie` stores it.")
    return 1 if not (info["present"] or key["present"]
                     or key["from_env"]
                     or fixauth.describe_lua()["present"]
                     or fixauth.describe_lua_token()["present"]
                     or hubcap["present"] or hubcap["from_env"]
                     or upload_token["present"]
                     or upload_token["from_env"]
                     or fixauth.describe_csrin()["present"]
                     or fixauth.describe_csrin()["from_env"]) else 0


def _ryuu_for_appid(ctx: Context, as_json: bool) -> int:
    """`zaku fixes <appid> --ryuu`: Ryuu's fix for one game, downloaded.

    Separate from `cmd_fixes`'s lua.tools branch because Ryuu's catalogue is
    public (`/files/fixes.json`, no credential) and only the *archive* needs a
    login cookie, where lua.tools needs a bearer throughout. Merging them would
    give one command two unrelated credentials and one exit code for three
    distinct failures.

    **Two credentials download an archive, and both are measured**: a session
    cookie, and an `X-Auth-Key` API key, which needs no browser and is therefore
    the easier of the two.
    """
    out = (getattr(ctx.args, "out", "") or "").strip()
    destination = Path(out).expanduser() if out else Path.cwd()
    dry_run = bool(getattr(ctx.args, "dry_run", False))
    wanted_slot = (getattr(ctx.args, "slot", "") or "").strip().lower()

    # **Read, checked, and used -- this was read and never used, so `--slot` did
    # nothing at all.** A flag the tool accepts, validates and drops is worse than
    # a flag that is missing: the operator has evidence it was heard. Ryuu's page
    # publishes exactly one downloadable thing per game, the archive, which is
    # the `fix` slot; there is no `manifest` slot to ask for, because Ryuu's
    # fixes do not pin a build. So `fix` and no-slot are the same fetch, and
    # `manifest` is refused with the reason rather than silently doing the other
    # thing.
    if wanted_slot and wanted_slot not in gamefixes.SLOTS:
        raise SystemExit(
            f"--slot {wanted_slot!r} is not a slot. It is "
            f"{' or '.join(repr(s) for s in gamefixes.SLOTS)}.")
    if wanted_slot == gamefixes.SLOT_MANIFEST:
        raise SystemExit(
            "Ryuu publishes no `manifest` slot. Its fixes are archives with no "
            "lua pinning a build, so there is no manifest to fetch -- which also "
            "means the build a Ryuu fix was made for is unknown, and `fixapply` "
            "will say so rather than guess. Use `--slot fix`, or nothing, to "
            "fetch the archive.")

    # **Two credentials, both measured on the archive.** The key is the easier
    # one: no browser, no cookie to copy, and `ZY_RYUU_KEY` is a line in a shell
    # profile rather than a secret pasted once. Both are sent when both are held,
    # because the server decides.
    key = (getattr(ctx.args, "ryuu_key", "") or "").strip() or fixauth.ryuu_key()
    session = fixauth.load()
    # **A credential is spent by a download and by nothing else.** This branch
    # used to refuse before it listed anything, so `--dry-run` -- and the answer
    # to "what fixes exist for this game" -- demanded a login that `listings()`
    # never uses. The refusal is at the fetch instead, which is the only place it
    # describes something that is actually about to happen.

    try:
        game = ryuufixes.for_appid(ctx.args.game, session.value)
    except ryuufixes.Unreachable as exc:
        print(str(exc), file=sys.stderr)
        return 2

    if not game.fixes:
        if as_json:
            print(json.dumps({"ok": True, "appid": game.appid, "game": game.name,
                              "fixes": []}, indent=1))
        else:
            step(f"{game.name} (app {game.appid}): Ryuu has no fix for this game")
        return 1

    usable = [f for f in game.fixes if f.applicable]
    skipped = [f for f in game.fixes if not f.applicable]

    if as_json:
        print(json.dumps({"ok": True, "appid": game.appid, "game": game.name,
                          "fixes": [f.to_dict() for f in game.fixes]}, indent=1))

    if not usable:
        step(f"{game.name} (app {game.appid}): {len(skipped)} fix(es), all of "
             f"them archives this tool cannot apply")
        for fix in skipped:
            # The sentence is `RyuuFix.refusal()`'s, because the same claim is
            # printed here, below, and carried in `--json` for the page -- and
            # three copies of a refusal is how it starts saying three things.
            log.warn(f"  {fix.refusal()}")
        return 2

    if not dry_run and not session.value and not key:
        raise SystemExit(
            "no Ryuu credential is stored. Either log in at "
            f"{fixauth.RYUU_BASE} once and run `zaku auth ryuu --cookie` (a "
            f"session cookie), or set `{fixauth.RYUU_KEY_ENV}` (or pass "
            f"`--ryuu-key`) with an API key, which goes out as the "
            f"{ryuufixes.KEY_HEADER} header. Either one downloads an archive, "
            f"and both are measured; the key needs no browser.")

    written: list[Path] = []
    if not dry_run:
        # Which credential is about to be spent, never the value. `fetch` sends
        # both when both are held, so naming both is the honest answer.
        log.note("  credential: " + (
            "session cookie and API key" if session.value and key
            else "session cookie" if session.value
            else "API key (X-Auth-Key)"))
    for fix in usable:
        if dry_run:
            step(f"would fetch {fix.filename} to {destination}")
            continue
        try:
            path = ryuufixes.fetch(fix, destination, session.value,
                                   dest_is_dir=True, key=key)
        except ryuufixes.Unreachable as exc:
            print(str(exc), file=sys.stderr)
            return 2
        written.append(path)

    for fix in skipped:
        log.warn(f"  not fetched: {fix.refusal()} Nothing else was left out.")

    if not dry_run and written:
        step(f"{len(written)} fix archive(s) in {destination}")
        log.note("  apply one with:")
        for path in written:
            log.note(f"    zaku fixapply \"<game dir>\" --from "
                     f"\"{path}\" --fix-id ryuu:{game.appid}")
    return 0


def _ryuu_request(ctx: Context, kind: str) -> int:
    """`zaku fixes <appid> --ryuu --ryuu-request update|game|branch`.

    **Before the catalogue, deliberately.** `game` exists for a title Ryuu does not
    list -- that is precisely what it asks for -- so a branch that resolved the
    game first could never send it: `ryuufixes.for_appid` raises "not on Ryuu" for
    the one app id this endpoint is meant to be about. That ordering is the
    difference between a working escape hatch and a flag that only works when it
    is not needed.

    **A request costs something.** All three endpoints are rate limited and each
    one is an ask to a person, so `--dry-run` says which URL would be sent and
    stops, and nothing here is called from a batch.

    **Exit 0 means the service accepted it, 2 means it did not.** There is no
    third meaning: the service's own sentence is printed either way, because
    "already requested" and "rate limited" are answers only the body has.
    """
    wanted = (ctx.args.game or "").strip()
    branch = (getattr(ctx.args, "ryuu_branch", "") or "").strip()
    dry_run = bool(getattr(ctx.args, "dry_run", False))
    as_json = bool(getattr(ctx.args, "json", False))

    try:
        url = ryuufixes.request_url(kind, wanted, branch)
    except ryuufixes.Unreachable as exc:
        raise SystemExit(str(exc)) from exc

    # Two credentials, same order as `--ryuu`: the argument, then the store. The
    # key is the one the *request* endpoints accept -- measured 2026-10-26 -- and
    # the cookie is still sent when it exists, because the server decides and
    # because the archive path takes it. What is not done is *promising* it: a
    # cookie alone spends a request to learn what `ryuufixes._request_refusal_note`
    # already says, so the operator is told before it is spent.
    key = (getattr(ctx.args, "ryuu_key", "") or "").strip() or fixauth.ryuu_key()
    session = fixauth.load()
    if not dry_run and not session.value and not key:
        raise SystemExit(
            "no Ryuu credential is stored. These endpoints take an API key, sent "
            f"as the {ryuufixes.KEY_HEADER} header -- set "
            f"`{fixauth.RYUU_KEY_ENV}`, pass `--ryuu-key`, or store one with "
            f"`zaku auth ryuu --key`. A session cookie is not accepted here: "
            f"measured 2026-10-26, a live cookie that downloads archives answers "
            f"403 on `/requestupdate`. Nothing was sent.")

    if dry_run:
        step(f"would ask Ryuu ({kind}): {url}")
        log.note("  A dry run sends nothing. Each of the three requests is "
                 "rate limited, and none of them is called automatically.")
        return 0

    log.note("  credential: " + (
        "session cookie and API key" if session.value and key
        else "session cookie" if session.value
        else "API key (X-Auth-Key)"))
    if session.value and not key:
        log.warn("  there is no API key here, and these endpoints ignore the "
                 "session cookie: measured 2026-10-26, a live cookie that "
                 "downloads archives answers 403 on `/requestupdate`. Each "
                 "request is rate limited, so this one is likely to be spent on "
                 "that refusal. `zaku auth ryuu --key` is the route.")
    try:
        status, said = ryuufixes.request(kind, wanted, branch=branch,
                                        cookie=session.value, key=key)
    except ryuufixes.Unreachable as exc:
        if as_json:
            print(json.dumps({"ok": False, "appid": wanted, "request": kind,
                              "error": str(exc)}, indent=1))
        else:
            print(str(exc), file=sys.stderr)
        return 2

    accepted = 200 <= status < 300
    if as_json:
        print(json.dumps({"ok": accepted, "appid": wanted, "request": kind,
                          "status": status, "detail": said}, indent=1))
    else:
        # The service's words, verbatim and unprefixed. "Already queued" and
        # "refused" are different sentences and only the body knows which it is;
        # wrapping either in the tool's own phrasing is how a check that passed
        # starts reading like a check that failed.
        said = said or f"HTTP {status} with no body"
        if accepted:
            step(said)
        else:
            log.warn(f"Ryuu answered HTTP {status}: {said}")
    if accepted and kind in ("update", "game"):
        log.note(f"  what it produces is collected with: zaku fixes {wanted} --ryuu")
    return 0 if accepted else 2


def _link_for_appid(ctx: Context, as_json: bool, source: str) -> int:
    """`zaku fixes <appid> --hvauto|--crakfiles`: a build-keyed link catalogue.

    Two things make this branch unlike `--ryuu`. **There is no app id in either
    catalogue** -- both files are `{buildid, name, fixes[]}` -- so the join is the
    title `gamefixes.resolve` already produced, matched exactly and
    case-insensitively, and the build id is reported rather than used as a key.

    And **fetchability is a property of the entry, not of a credential.** Every
    CrakFiles archive is on pixeldrain, which is a plain HTTP GET with a
    published sha256; 107 of HVAuto's 108 are on buzzheavier, behind a Cloudflare
    interstitial no stdlib client can pass, and every HVAuto entry ships no file
    name at all. So "listed, but this tool cannot use it" is a normal answer
    here, and it is reported per entry with the actual obstacle rather than as
    one failure for the run -- the operator asked what exists, and "exists and
    is not for you" is a different answer from "nothing exists".
    """
    out = (getattr(ctx.args, "out", "") or "").strip()
    destination = Path(out).expanduser() if out else Path.cwd()
    dry_run = bool(getattr(ctx.args, "dry_run", False))
    wanted_slot = (getattr(ctx.args, "slot", "") or "").strip().lower()
    label = linkfixes.TITLES.get(source, source)

    if wanted_slot and wanted_slot not in gamefixes.SLOTS:
        raise SystemExit(
            f"--slot {wanted_slot!r} is not a slot. It is "
            f"{' or '.join(repr(s) for s in gamefixes.SLOTS)}.")
    if wanted_slot == gamefixes.SLOT_MANIFEST:
        raise SystemExit(
            f"{label} publishes no `manifest` slot. Its entries are archives "
            f"with a build id and no lua, so there is no manifest to fetch -- "
            f"the build id is what `fixapply` compares against, and it is "
            f"reported rather than downloaded. Use `--slot fix`, or nothing, to "
            f"fetch the archive.")

    try:
        target = gamefixes.resolve(ctx.args.game)
    except gamefixes.Unreachable as exc:
        print(str(exc), file=sys.stderr)
        return 2
    if not target.appid:
        print(target.note or f"could not resolve {ctx.args.game!r}", file=sys.stderr)
        return 1
    # **A name is required, and its absence is reported as itself.** Found by
    # running app 1151340: the title lookup failed, the app id resolved, and
    # `for_name("")` answered "no title was given to look up" -- which names the
    # caller's mistake rather than the service's, and sends the operator looking
    # for a missing argument they never had. These catalogues are keyed by title
    # and carry no app id, so without a name there is no join at all, and saying
    # so is the only useful answer.
    if not target.name:
        print(f"app {target.appid} has no title from the store, and "
              f"{label} is keyed by title -- there is no app id in it to look up "
              f"instead. Try the title: zaku fixes \"<game name>\" "
              f"--{source}",
              file=sys.stderr)
        return 1

    # **The title is the join, and it is exact.** See `linkfixes.for_name`: these
    # catalogues are 108 and 48 entries with user-written names, so a substring
    # match would answer about a different game and say nothing about the
    # difference.
    try:
        entries = linkfixes.for_name(source, target.name)
    except linkfixes.Unreachable as exc:
        print(str(exc), file=sys.stderr)
        return 2

    fixes = [fix for entry in entries for fix in entry.fixes]

    def blocked(fix):
        """Why this fix cannot be used, or `""`. Asks both questions.

        `fix.refusal()` is about the archive (a rar, or no file name at all);
        `linkfixes.file_url` is about the host. They are separate because they
        fail for different reasons and the sentence has to say which one -- "a
        rar this tool does not open" and "a link behind a browser challenge"
        lead an operator to two different next steps.
        """
        return fix.refusal() or _unfetchable(fix)

    usable = [fix for fix in fixes if not blocked(fix)]
    blocked_fixes = [fix for fix in fixes if blocked(fix)]

    if as_json:
        # **`obstacle` is the *union* of the two reasons an entry cannot be
        # used**, and it is here because a front end cannot work it out for
        # itself: `LinkFix.refusal()` is about the archive (a rar, no file name)
        # and `linkfixes.file_url` is about the host (a browser challenge), and a
        # page that asked only the first would offer a Fetch button on a
        # buzzheavier link. The CLI's own `blocked()` is the only place that
        # knows both, so it is what the JSON carries.
        print(json.dumps({"ok": True, "source": source, "game": target.name,
                          "appid": target.appid,
                          "buildid": fixes[0].buildid if fixes else "",
                          "fixes": [dict(f.to_dict(), obstacle=blocked(f))
                                    for f in fixes]}, indent=1))

    if not fixes:
        step(f"{target.name} (app {target.appid}): {label} has an entry and no "
             f"fix in it")
        return 1

    if not dry_run:
        step(f"{target.name} (app {target.appid}): {len(fixes)} fix(es) on "
             f"{label}, {len(usable)} usable here")
    for fix in blocked_fixes:
        log.warn(f"  {linkfixes.describe(fix)}")
        log.warn(f"    {blocked(fix)}")

    if not usable:
        step(f"{target.name}: nothing on {label} can be applied from here. "
             f"Every entry above names its own obstacle -- open the link in a "
             f"browser, or try another source.")
        return 2

    written: list[Path] = []
    for fix in usable:
        if dry_run:
            step(f"would fetch {fix.filename or fix.name} to {destination}")
            continue
        try:
            written.append(linkfixes.fetch(fix, destination, dest_is_dir=True))
        except linkfixes.Unreachable as exc:
            print(str(exc), file=sys.stderr)
            return 2

    if not dry_run and written:
        step(f"{len(written)} fix archive(s) in {destination}")
        log.note("  apply one with:")
        for path, fix in zip(written, usable):
            log.note(f"    zaku fixapply \"<game dir>\" --from \"{path}\" "
                     f"--fix-id {source}:{fix.buildid or fix.name}")
    return 0


def _unfetchable(fix) -> str:
    """`linkfixes.file_url`'s refusal as a sentence, or `""`.

    A one-line wrapper rather than a try/except at two call sites, because the
    dry run and the summary both have to answer "is this fetchable" and the two
    answers must not be able to disagree.
    """
    try:
        linkfixes.file_url(fix)
    except linkfixes.NotFetchable as exc:
        return str(exc)
    except linkfixes.Unreachable as exc:  # pragma: no cover - defensive
        return str(exc)
    return ""


def cmd_fixapply(ctx: Context) -> int:
    """Drop a fix's files into a game directory. One-way, recorded, contained.

    A separate command from `fix` rather than a flag on it, for the reason the
    two are separate acts: `fix` answers Steamworks and unpacks SteamStub, while
    a fix supplies what Steamworks never carried. **This runs after `fix`, not
    before** -- where the two overlap, and they do (a voices38-class fix replaces
    `steam_api64.dll` outright), the fix wins, and it is meant to.

    `--from` takes a zip the operator already has, which is what makes this
    command usable with no lua.tools account at all: the download needs a token,
    and a command that could only obtain its own input would be untestable
    everywhere except a signed-in machine. `gamefixes.download` is an extra way to
    produce that file, not the only one.

    Nothing here is undoable, by decision. No backups are kept and no restore
    exists -- see `fixapply`'s docstring -- and what is left behind is a
    `fixrecord` saying what was written, which `zaku fixes --applied` reads back.
    """
    as_json = bool(getattr(ctx.args, "json", False))
    quiet = bool(getattr(ctx.args, "quiet", False))
    directory = Path(ctx.args.game)
    archive = getattr(ctx.args, "from_zip", "") or ""
    fix_id = (getattr(ctx.args, "fix_id", "") or "").strip()

    outcome = fixapply.apply(directory, fixapply.Options(
        archive=archive, fix_id=fix_id,
        title=getattr(ctx.args, "fix_title", "") or "",
        appid=int(getattr(ctx.args, "appid", 0) or 0),
        dry_run=bool(getattr(ctx.args, "dry_run", False)),
        force=bool(getattr(ctx.args, "force", False)),
        for_lua=str(getattr(ctx.args, "for_lua", "") or "")))

    if as_json:
        print(json.dumps(outcome.to_dict(), indent=1))
    elif outcome.ok or outcome.state == fixapply.DRY_RUN:
        if not quiet:
            step(outcome.detail)
            for rel in outcome.written:
                print(f"  {rel}", file=sys.stderr)
    else:
        print(outcome.reason or outcome.detail, file=sys.stderr)
        if outcome.detail and outcome.reason:
            print(outcome.detail, file=sys.stderr)

    if outcome.state == fixapply.DRY_RUN:
        return 0
    return fixapply.OK if outcome.ok else fixapply.FAILED


def cmd_onlinefix(ctx: Context) -> int:
    """Install a prebuilt online fix from online-fix.me.

    The translation of DepotDL's `OnlineFixService`: search, take the best title
    match, follow the download link to the file host, fetch the archive, unpack it
    with the site's password, undo a STAR emulator, and copy the result in.

    `--dry-run` stops before anything is written but still unpacks, because the
    only honest answer to "what would this write" is the archive's own file list.
    """
    as_json = bool(getattr(ctx.args, "json", False))
    dry_run = bool(getattr(ctx.args, "dry_run", False))
    query = (getattr(ctx.args, "search", "") or "").strip()
    if query:
        step("searching online-fix.me")
        hits = sorted(onlinefix.search(query), key=lambda hit: -hit.ratio)
        if as_json:
            print(json.dumps([hit.to_dict() for hit in hits], indent=2))
        else:
            for hit in hits[:10]:
                log.say(f"{hit.ratio:5.0%}  {hit.title}  {hit.url}")
        return 0
    if not getattr(ctx.args, "game", ""):
        raise SystemExit("onlinefix needs a game directory, or --search TEXT")
    step("searching online-fix.me")
    result = onlinefix.install(
        Path(ctx.args.game),
        getattr(ctx.args, "name", "") or "",
        dry_run=dry_run,
        keep=getattr(ctx.args, "keep", "") or "",
        emit=lambda line: log.note(line),
    )
    if as_json:
        print(json.dumps(result.to_dict(), indent=2))
    elif result.ok:
        verb = "would write" if dry_run else "wrote"
        step(f"{result.title}: {verb} {len(result.written)} file(s)")
        if result.removed:
            log.say("removed the STAR emulator: "
                    + ", ".join(result.removed[:6]))
        if result.marker:
            log.say(f"marker: {result.marker}")
    else:
        print(result.reason, file=sys.stderr)
    if not result.ok:
        return 2
    return 0


def cmd_csrin(ctx: Context) -> int:
    """Browse cs.rin.ru, and queue what a thread points at.

    Four actions, and the three read-only ones are the reason this is usable
    without deciding anything: `search` by thread title, `latest` in a forum,
    `topic` for one thread's attachments and mirrors, and `get` to fetch one.

    **`get` goes through `dlm`, not through its own loop**, so a board queue and
    `zaku download` share the engine choice, the resume behaviour and the
    reporting. A second downloader written for this command is how the two come
    to disagree about what "already downloaded" means.

    Nothing here logs in. The cookie is the operator's, stored by
    `zaku auth csrin --cookie`, and a member forum without one is a refusal that
    names it rather than an empty list.
    """
    as_json = bool(getattr(ctx.args, "json", False))
    action = (getattr(ctx.args, "action", "") or "search").lower()
    target = (getattr(ctx.args, "target", "") or "").strip()
    forum_id = str(getattr(ctx.args, "forum", "") or "")
    limit = max(1, int(getattr(ctx.args, "limit", 20) or 20))

    try:
        if action == "latest":
            topics = csrin.forum(forum_id or target)
            if as_json:
                print(json.dumps([t.to_dict() for t in topics[:limit]], indent=1))
            else:
                for topic in topics[:limit]:
                    log.say(f"{topic.topic_id:>8}  {topic.replies:>5}  "
                            f"{topic.title}")
                if not forum_id and not target:
                    log.note("that is the board index; `--forum 22` lists "
                             "Steam Content Sharing, `--forum 20` the Developer "
                             "Forum")
            return 0 if topics else 3

        if action == "search":
            if not target:
                print("a search term goes after the action: "
                      'zaku csrin search "hollow knight"', file=sys.stderr)
                return 2
            step(f"searching cs.rin.ru for {target!r}")
            found = csrin.search(target, forum_id=forum_id)
            if as_json:
                print(json.dumps(found.to_dict(), indent=1))
            else:
                for topic in found.topics[:limit]:
                    log.say(f"{topic.topic_id:>8}  {topic.replies:>5}  "
                            f"{topic.title}")
                if not found.topics:
                    log.note("no threads matched. The board is searched by title, "
                             "so the game's name alone is the better query")
            return 0 if found.topics else 3

        if action == "topic":
            if not target:
                print("a topic id goes after `topic`: zaku csrin topic 123456",
                      file=sys.stderr)
                return 2
            found = csrin.thread(target)
            if as_json:
                print(json.dumps(found.to_dict(), indent=1))
            else:
                log.say(f"{found.title}")
                log.note(f"  {found.url}  ({found.pages} page(s))")
                for item in found.downloads:
                    log.say(f"  attachment {item.attachment_id:>10}  "
                            f"{item.name}")
                for mirror in found.links:
                    log.say(f"  {mirror.host:<28}  {mirror.url}")
                if not found.downloads and not found.links:
                    log.note("  nothing on the first page points at a file")
            return 0

        return _csrin_get(ctx, target, as_json)
    except csrin.Refused as exc:
        print(str(exc), file=sys.stderr)
        return 2


def _csrin_get(ctx: Context, target: str, as_json: bool) -> int:
    """The `get` half: turn a thread into a queue and drain it."""
    import urllib.parse

    if not target:
        print("a topic id goes after `get`: zaku csrin get 123456 --out DIR",
              file=sys.stderr)
        return 2
    found = csrin.thread(target)
    out = ctx.root
    cookie = csrin.cookie()
    jobs: list[dlm.Job] = []
    taken: set[str] = set()

    def _unique(name: str, seed: str) -> str:
        if name not in taken:
            taken.add(name)
            return name
        stem, suffix = Path(name).stem, Path(name).suffix
        return _unique(f"{stem}-{seed}{suffix}", seed)

    for item in found.downloads:
        name = _unique(csrin.safe_name(item.name,
                                       f"attachment-{item.attachment_id}"),
                       item.attachment_id)
        jobs.append(dlm.Job(url=item.url, dest=out / name, referer=found.url,
                            cookie=cookie, name=name))
    if getattr(ctx.args, "links", False):
        for index, mirror in enumerate(found.links, start=1):
            base = Path(urllib.parse.urlsplit(mirror.url).path).name
            name = _unique(csrin.safe_name(urllib.parse.unquote(base),
                                           f"link-{index}"), str(index))
            jobs.append(dlm.Job(url=mirror.url, dest=out / name,
                                referer=found.url, cookie=cookie, name=name))

    if not jobs:
        said = "no attachments" if getattr(ctx.args, "links", False) else \
               "no attachments (and --links was not given)"
        print(f"{found.title}: {said}, so there is nothing to fetch",
              file=sys.stderr)
        return 3

    step(f"{found.title}: {len(jobs)} file(s) into {out}")
    results = dlm.run(jobs, engine=getattr(ctx.args, "engine", "auto"),
                      connections=int(getattr(ctx.args, "connections",
                                              dlm.DEFAULT_CONNECTIONS) or 1),
                      emit=log.note, cancel=ctx.stop_requested,
                      force=bool(getattr(ctx.args, "force", False)))
    if as_json:
        print(json.dumps({"thread": found.to_dict(),
                          "results": [r.to_dict() for r in results]}, indent=1))
    else:
        for item in results:
            where = "skipped" if item.skipped else (
                item.engine or "engine") + f" {item.size} bytes"
            log.say(f"  {item.name}: {where}"
                    + ("" if item.ok else f"  !! {item.reason}"))
        log.note(dlm.summarise(results))
    return 0 if all(item.ok for item in results) else 2


def cmd_download(ctx: Context) -> int:
    """Fetch arbitrary URLs with aria2, Surge, or the built-in engine.

    The download manager as its own command, because the manager is not a detail
    of the cs.rin.ru browser: the manifests, the sidecars and the fix archives
    this tool already fetches are the same shape of work, and a queue that can be
    pointed at any URL is the part worth being able to use directly.
    """
    import urllib.parse

    as_json = bool(getattr(ctx.args, "json", False))
    out = ctx.root
    only_name = (getattr(ctx.args, "name", "") or "").strip()
    urls = [str(url).strip() for url in getattr(ctx.args, "url", []) or []
            if str(url).strip()]
    if only_name and len(urls) != 1:
        print("--name names one file, so it only makes sense with one URL",
              file=sys.stderr)
        return 2
    jobs: list[dlm.Job] = []
    for index, url in enumerate(urls, start=1):
        base = urllib.parse.unquote(
            Path(urllib.parse.urlsplit(url).path).name)
        name = csrin.safe_name(only_name or base, f"download-{index}")
        jobs.append(dlm.Job(url=url, dest=out / name, name=name))
    if not jobs:
        print("nothing to download", file=sys.stderr)
        return 2
    step(f"{len(jobs)} file(s) into {out} "
         f"(engine: {dlm.choose(getattr(ctx.args, 'engine', 'auto'))})")
    results = dlm.run(jobs, engine=getattr(ctx.args, "engine", "auto"),
                      connections=int(getattr(ctx.args, "connections",
                                              dlm.DEFAULT_CONNECTIONS) or 1),
                      emit=log.note, cancel=ctx.stop_requested,
                      force=bool(getattr(ctx.args, "force", False)))
    if as_json:
        print(json.dumps([r.to_dict() for r in results], indent=1))
    else:
        for item in results:
            log.say(f"  {item.name}: "
                    + ("skipped, already there" if item.skipped
                       else f"{item.engine} {item.size} bytes")
                    + ("" if item.ok else f"  !! {item.reason}"))
        log.note(dlm.summarise(results))
    return 0 if all(item.ok for item in results) else 2


def cmd_tools(ctx: Context) -> int:
    """Report on, or install, the external binaries."""
    action = ctx.args.action
    if action == "manifest":
        return _tools_manifest(ctx)
    if action == "install":
        step("installing")
        st = tools_mod.install_all(
            force=ctx.args.force, steamcmd_too=not ctx.args.no_steamcmd,
            depotdownloader_too=not ctx.args.no_depotdownloader)
    else:
        step("checking")
        st = tools_mod.status()

    log.say(f"platform   {st.platform}")
    log.say(f"python     {st.python}")
    log.say(f"steamcmd   {st.steamcmd}"
            + (f"  ({st.steamcmd_path})" if st.steamcmd_path else ""))
    log.say(f"depotdl    {st.depotdownloader}"
            + (f"  ({st.depotdownloader_path})" if st.depotdownloader_path else ""))
    log.say(f"dotnet     {st.dotnet}")
    for problem in st.problems:
        log.warn(problem)
    ctx.emit(st.to_dict())
    return 1 if st.problems else 0


def _tools_manifest(ctx: Context) -> int:
    """`zaku tools manifest` -- what is vendored, and whether it has drifted.

    **The inverse of an updater, and that is the whole idea.** RUNE keeps its
    payload current by downloading it, from a manifest that supplies both the
    URL and the expected hash, and then downloads and *runs* a separate
    `Updater.exe` with nothing tying those bytes to anything. This reports
    whether the committed bytes are the committed bytes, over no network at all,
    so a swapped or truncated payload is a visible diff rather than a surprise
    in the middle of patching a game.

    `1` when something has drifted, because that is a thing to look at rather
    than a thing to be reported and ignored -- and a manifest that has never been
    written is drift too, since the alternative to hashing is deploying whatever
    happens to be in the folder.
    """
    import rune as rune_mod                       # noqa: PLC0415 - this action

    step("vendored payload")
    for line in rune_mod.describe():
        log.say(line)
    drift = rune_mod.verify()
    log.say("")
    if drift:
        log.warn(f"{len(drift)} file(s) do not match the pinned manifest:")
        for item in drift:
            log.warn("  " + item.describe())
    else:
        log.say("every vendored file matches its pinned sha256")
    as_json = bool(getattr(ctx.args, "json", False))
    payload = {"drift": [d.to_dict() for d in drift],
               "profiles": {p: rune_mod.complete(p)[1]
                            for p in sorted(rune_mod.PROFILES)},
               "ok": not drift}
    if as_json:
        json.dump(payload, sys.stdout, indent=2, default=str)
        sys.stdout.write("\n")
    return 1 if drift else 0


def _ids_from_arg(text: str) -> list[int]:
    """A comma-separated id list, tolerating spaces and junk."""
    out: list[int] = []
    for chunk in str(text or "").replace(" ", ",").split(","):
        chunk = chunk.strip()
        if chunk.isdigit():
            out.append(int(chunk))
        elif chunk:
            log.warn(f"ignoring {chunk!r}: not a depot id")
    return out


def _fetch_options(ctx: Context, *, dry_run: bool = False,
                   guard: bool = True) -> "fetch.Options":
    """`fetch.Options` from the shared `get`/`plan` flags.

    **`guard` is the destination check, and it lives here as well as in `_main`
    so the commands that validate their own arguments can speak first.** `zaku
    get` with no app id and `zaku getraw` with no `--app-id` were answered with
    "Point --out somewhere else" about a destination neither had reached,
    because the startup check runs before a command says a word. Moving the two
    out of that startup tuple keeps the refusal before any fetch, and puts it
    after the argument error a typo deserves.

    `plan` passes `guard=False`: it rehearses a download and makes none, so
    there is no library for a destination to endanger.
    """
    out = (guard_destination(ctx.args.out,
                             getattr(ctx.args, "allow_in_steam_library", False))
           if guard else ctx.args.out)
    return fetch.Options(
        provider=ctx.args.provider,
        out=out,
        os_target=ctx.args.os,
        branch=ctx.args.branch or plan_mod.DEFAULT_BRANCH,
        emit=getattr(ctx.args, "emit", "files"),
        only=_ids_from_arg(ctx.args.only),
        exclude=_ids_from_arg(ctx.args.exclude),
        include_language=ctx.args.include_language,
        allow_suspect=ctx.args.allow_suspect_key,
        use_config_vdf=not ctx.args.no_config_vdf,
        use_keydb=not ctx.args.no_keydb,
        use_manifesthub=not getattr(ctx.args, "no_manifesthub", False),
        depotkey=ctx.args.depotkey,
        keys_file=ctx.args.keys_file,
        entitlement_mode=ctx.args.entitlement,
        manifest_source=getattr(ctx.args, "manifest_source", "auto") or "auto",
        use_app_info=ctx.args.app_info,
        steam_root=ctx.args.steam_root,
        library=getattr(ctx.args, "library", ""),
        connections=ctx.args.connections or fetch.env_connections(),
        # `--max-downloads` is the third spelling of this knob on the get route
        # (`--connections`, `--max-threads`, and now the binary's own name), so
        # it is folded into `connections` for `fetch.thread_limit` rather than
        # becoming a fourth field on `fetch.Options`.
        max_threads=max(int(getattr(ctx.args, "max_threads", 0) or 0),
                        int(getattr(ctx.args, "max_downloads", 0) or 0)),
        extra=depots_extra_flags(ctx),
        dry_run=dry_run or ctx.args.dry_run,
        keep_going=ctx.args.keep_going,
        validate=not ctx.args.no_validate,
        depotdownloader=getattr(ctx.args, "depotdownloader", "") or "",
        username=getattr(ctx.args, "username", "") or "",
        password=getattr(ctx.args, "password", "") or "",
        log_run=getattr(ctx.args, "log_run", False),
    )


def _appids_from(text: str) -> list[int]:
    """One app id, or a list of them from a file. `-` reads stdin.

    A name is looked up on the store, so `zaku get "Hollow Knight"` works. An id is
    never searched for as a name, because a store search for a numeric string
    returns unrelated games.
    """
    text = (text or "").strip()
    if not text:
        return []

    source = text
    if text == "-":
        import sys as _sys
        source = _sys.stdin.read()
    elif Path(text).expanduser().is_file():
        source = Path(text).expanduser().read_text(encoding="utf-8",
                                                    errors="replace")

    out: list[int] = []
    seen: set[int] = set()
    for line in source.splitlines():
        line = line.split("#", 1)[0].strip()
        if not line:
            continue
        try:
            appid = fetch.resolve_appid(line)
        except SystemExit as exc:
            log.warn(str(exc))
            continue
        if appid in seen:
            log.warn(f"app {appid} is listed twice; fetching it once")
            continue
        seen.add(appid)
        out.append(appid)
    return out


def cmd_get(ctx: Context) -> int:
    """App ids in, depot contents on disk."""
    _check_cellid(ctx)
    appids = _appids_from(ctx.args.app)
    if not appids:
        raise SystemExit("no app id given; try `zaku get 658620`, or pass a file "
                         "of ids, or `-` to read stdin")

    options = _fetch_options(ctx)
    step("resolving the plan")

    def emit(payload: Any) -> None:
        ctx.emit(payload)

    outcomes, code = fetch.run(appids, options, emit=emit,
                              cancel=ctx.cancel)
    if getattr(ctx.args, "json", False):
        return code

    for outcome in outcomes:
        if ctx.args.dry_run:
            # "0 files, 0 B" would be a lie on a dry run: nothing was measured
            # because nothing was fetched. The blocked list is the useful half.
            wanted = ", ".join(str(d) for d in outcome.would_fetch) or "nothing"
            log.note(f"app {outcome.appid}: would fetch {wanted}"
                     + (f", {len(outcome.depots_blocked)} blocked" if outcome.depots_blocked else ""))
            continue
        if outcome.ok:
            log.note(f"app {outcome.appid}: {outcome.files} files, "
                     f"{fetch.human(outcome.bytes_on_disk)} in {outcome.dest}")
        elif outcome.error:
            log.warn(f"app {outcome.appid}: {outcome.error}")
        else:
            log.warn(f"app {outcome.appid}: nothing was fetched")
    return code


def _raw_depot_text(args: Any) -> str:
    """Every `depot:manifest` pair from `--depot` and `--depot-file`, together.

    Both spellings feed one parse so ordering and duplicate handling live in one
    place (`fetch.parse_raw_depots`). A file that cannot be read is a refusal, not
    a warning: the operator named it, and silently ignoring it would fetch less
    than they asked for while reporting success.
    """
    parts = list(getattr(args, "depot", []) or [])
    path = getattr(args, "depot_file", "") or ""
    if path:
        try:
            parts.append(Path(path).expanduser().read_text(encoding="utf-8",
                                                           errors="replace"))
        except OSError as exc:
            raise SystemExit(f"cannot read --depot-file {path}: {exc}") from None
    return "\n".join(parts)


def cmd_getraw(ctx: Context) -> int:
    """Explicit `depot:manifest` pairs in, depot contents on disk.

    **The route for when the two numbers are already in hand.** `zaku get` needs a
    lua or a package to enumerate depots from and `zaku info` needs steamcmd; a
    caller holding a list like

        4783782:2652132447606849432
        4783783:6266261563234905629

    has neither and does not need either -- a depot id and a manifest id are the
    whole of the request. This command builds no `Package`, no `Plan` and no lua,
    and shares no code with `get`/`plan`/`auto`/`luatools` beyond the
    DepotDownloaderMod driver all four already use, so none of them changes
    behaviour when this route is added.

    The app id is required and separate (`--app-id`): DepotDownloaderMod addresses
    the CDN session by app, and a depot id does not imply its app. `--depotkey`
    takes `depot:HEX` for one depot or a bare 64-hex key for all of them, and
    `--keys-file` takes the same `key.vdf` the other routes read. Without a key an
    encrypted depot fails with the child's own message rather than being refused
    here, because whether a depot is encrypted is not knowable before Steam
    answers.
    """
    _check_cellid(ctx)
    appid = int(getattr(ctx.args, "app_id", 0) or 0)
    if appid <= 0:
        raise SystemExit("--app-id is required; a depot id does not imply its "
                         "app. `zaku getraw --app-id 4783782 --depot "
                         "4783782:2652132447606849432`")
    pairs = fetch.parse_raw_depots(_raw_depot_text(ctx.args))
    if not pairs:
        raise SystemExit(
            "no depot:manifest pairs given; `--depot 4783782:2652132447606849432` "
            "(repeatable, or one `depot:manifest` per line in a file with "
            "--depot-file)")

    options = _fetch_options(ctx)
    if ctx.args.dry_run:
        log.note(f"would fetch {len(pairs)} depot(s) for app {appid}: "
                 + ", ".join(f"{d}:{m}" for d, m in pairs))

    def emit(payload: Any) -> None:
        ctx.emit(payload)

    outcome = fetch.run_raw(appid, pairs, options, emit=emit, cancel=ctx.cancel)
    if getattr(ctx.args, "json", False):
        ctx.emit(outcome.to_dict())
        return 0 if outcome.ok else fetch.FAILED
    if outcome.cancelled:
        log.warn("stopped")
        return fetch.STOPPED
    if ctx.args.dry_run:
        return 0
    if outcome.ok:
        log.note(f"app {appid}: {outcome.files} files, "
                 f"{fetch.human(outcome.bytes_on_disk)} in {outcome.dest}")
        return 0
    for failure in outcome.depots_failed:
        why = failure.get("refused") or failure.get("why") or "failed"
        log.warn(f"depot {failure['depot']} (manifest {failure['manifest']}): {why}")
    if not outcome.depots_failed:
        log.warn(f"app {appid}: nothing was fetched")
    return fetch.FAILED


def _auto_step(ctx: Context, verb: str, argv: list[str], what: str) -> int:
    """Run one step of `auto`, by name, and report what it refused.

    The sub-command is parsed properly, and `ctx.args` is put back afterwards
    whatever happens -- including when the sub-command raises, which is the
    half `_sub_args`'s own docstring promises and its body does not do. Each
    of these commands reads flags the others do not declare, so reusing
    `ctx.args` and poking attributes into it fails immediately.

    `what` is the step's name in a sentence, because a failure three commands
    into a pipeline has to say *which* step without the reader counting.
    """
    saved = ctx.args
    step(what)
    try:
        code = int(globals()[f"cmd_{verb}"](_sub_args(ctx, argv)) or 0)
    finally:
        ctx.args = saved
    if code:
        log.error(f"{what} failed (exit {code}); nothing after it was run")
    return code


def cmd_auto(ctx: Context) -> int:
    """One app id or game name in, a game that runs without Steam on disk.

    Three commands in a fixed order, and **the order is the content of this
    function**:

    1. `zaku get <appid> --out <root>`       -- the package's depots
    2. `zaku fix <dest> --api-emulator`      -- answer the Steamworks API
    3. `zaku fixapply <dest> --from <zip>`   -- the title's own fix, if any

    Step 3 is last because a fix is a third party's answer to a problem that
    is not Steam DRM -- OnlineFix, Rockstar, voices38 -- and so it goes *on
    top of* the emulator rather than instead of it. Our patch answers
    Steamworks; the fix supplies what Steamworks never covered. LuaTools' own
    client draws the same line by asking whether the game is installed
    (`CanDownloadFix => GameInstalled && !IsApplied`) while a `manifest` slot
    does not.

    **Why this exists rather than the page calling three commands.** It was a
    `auto` kind in `zaku_webapp.py`, emitting `zaku batch <appid> --fix`. `batch`
    reads its positional as a *file* of app ids, so every run died on
    `cannot read the app list`. The guard beside it compared three tokens of
    argv and stayed green. A front end that holds the sequence would have the
    same problem in a place with no test suite at all, so the sequence lives
    here where the other composed command -- `fixes --fetch` -- already lives.

    **Step 1 is `fetch.run`, not `cmd_get` re-invoked**, because the destination
    is the one thing this needs that `cmd_get` does not return. `fetch`
    resolves it against `plan.installdir`, which is *not* the same function as
    `appinfo.destination` and does not always give the same answer for the same
    app -- so `outcome.dest` is where the bytes actually went, and asking this
    command to guess would risk pointing `fix` at a folder that was never
    written to. The download itself is the call `cmd_get` makes, unchanged.
    """
    appids = _appids_from(ctx.args.app)
    if not appids:
        raise SystemExit(
            "no app given. `zaku auto 658620`, or `zaku auto \"Hollow Knight\"`, "
            "or a file of them, or `-` to read stdin.")
    if len(appids) > 1 and not ctx.args.game_fixes and not ctx.args.api_emulator:
        # Not a refusal -- a warning about the shape of the request. Three apps
        # with no patch asked for is three downloads and nothing else, which is
        # `zaku get`, and saying so before several gigabytes move is the only
        # useful moment to say it.
        log.note(f"{len(appids)} apps; nothing will be patched unless "
                 "--api-emulator is given")

    options = _fetch_options(ctx)

    def emit(payload: Any) -> None:
        ctx.emit(payload)

    outcomes, code = fetch.run(appids, options, emit=emit, cancel=ctx.cancel)
    if code:
        return code

    root = Path(ctx.root)
    dry = bool(ctx.args.dry_run)
    failed = 0
    for outcome in outcomes:
        if not outcome.dest or not outcome.ok:
            why = outcome.error or "nothing was fetched"
            log.warn(f"app {outcome.appid}: {why}; it is not patched")
            failed += 1
            continue

        # The name is printed here and it was resolved at step 1, before any
        # byte moved -- `outcome.name` is the one the plan built, which is a
        # better answer than a store search would be. That ordering is the
        # whole content of the per-game-fixes rule too: ask what a title has
        # *before* deciding what to do about it.
        step(f"app {outcome.appid} {outcome.name!r} in {outcome.dest}")

        if ctx.args.api_emulator or ctx.args.steamless:
            what = ", ".join(
                n for n, on in (("the API emulator", ctx.args.api_emulator),
                                ("SteamStub unpacking", ctx.args.steamless))
                if on)
            if dry:
                # **Not run.** A rehearsal's destination folder does not exist,
                # so handing it to `zaku fix --dry-run` would have that command
                # refuse the run and the rehearsal would report a failure for a
                # step that was never going to touch the disk anyway. Naming the
                # folder and the work is the honest answer at this point.
                step(f"would patch {outcome.dest}: {what}")
            else:
                argv = ["fix", str(outcome.dest), "--appid", str(outcome.appid)]
                if ctx.args.api_emulator:
                    argv.append("--api-emulator")
                if ctx.args.steamless:
                    argv.append("--steamless")
                if _auto_step(ctx, "fix", argv, "patching"):
                    failed += 1
                    continue

        if not ctx.args.game_fixes:
            continue

        # A fix that needs an account this machine has not got is a note, not
        # a failure. The download and the patch are already on disk and good;
        # reporting exit 2 here would tell a script the whole run failed when
        # the part that failed was optional.
        session = fixauth.load()
        if not session.value:
            log.note("no Ryuu credential is stored, so this title's own fix "
                     "was not looked up. The game is downloaded and patched.")
            continue
        try:
            game = ryuufixes.for_appid(outcome.appid, session.value)
        except ryuufixes.Unreachable as exc:
            log.warn(f"app {outcome.appid}: Ryuu could not be asked ({exc}); "
                     f"the game is downloaded and patched")
            continue
        usable = [f for f in game.fixes if f.applicable]
        if not usable:
            log.note(f"app {outcome.appid}: {game.name}: Ryuu has no fix for "
                     f"this game, or not one this tool can apply")
            continue
        archive = root / "fixes" / usable[0].filename
        if dry:
            step(f"would fetch {usable[0].filename} and apply it to "
                 f"{outcome.dest}")
            continue
        try:
            archive = Path(ryuufixes.fetch(usable[0], archive, session.value,
                                           dest_is_dir=False))
        except (ryuufixes.Unreachable, OSError) as exc:
            log.warn(f"app {outcome.appid}: the fix could not be fetched ({exc}); "
                     f"the game is downloaded and patched")
            continue
        argv = ["fixapply", str(outcome.dest), "--from", str(archive),
                "--appid", str(outcome.appid)]
        if _auto_step(ctx, "fixapply", argv, "applying the title's fix"):
            failed += 1

    return 2 if failed else 0


def cmd_plan(ctx: Context) -> int:
    """What `get` would do. Same code, stopped before the CDN."""
    appids = _appids_from(ctx.args.app)
    if not appids:
        raise SystemExit("no app id given")

    options = _fetch_options(ctx, dry_run=True, guard=False)

    def emit(payload: Any) -> None:
        ctx.emit(payload)

    if getattr(ctx.args, "json", False):
        fetch.run(appids, options, emit=emit)
        return fetch.OK

    # Human output goes to stderr like every other line, so `zaku plan 658620`
    # looks the same piped as it does in a terminal.
    for appid in appids:
        step(f"app {appid}")

        def show(payload: Any, _appid: int = appid) -> None:
            if payload.get("kind") == "plan":
                log.say(f"app {_appid} {payload['plan'].get('name', '')!r} -> "
                        f"{payload['plan'].get('installdir') or '(no installdir)'}")
                describe_plan(payload["plan"])
                if payload["plan"].get("source"):
                    log.note(f"from {payload['plan']['source']}")
            else:
                emit(payload)

        outcome = fetch.run_one(appid, options, emit=show)
        if outcome.note:
            log.note(outcome.note)
    return fetch.OK


def describe_plan(payload: dict[str, Any]) -> None:
    """One line per depot, from a `plan.to_dict()`.

    Reads the JSON rather than the `Plan` object because that is what arrived, and
    re-deciding anything here would make `plan` and `get` able to disagree about
    the same app. Every branch mirrors `plan.DepotPlan` and carries the same words,
    so the two commands say the same things in the same way.
    """
    for row in payload.get("depots", []):
        bits = [f"depot {row['depot']} {row['role']}"]
        bits.append(f"manifest {row['manifest']}" if row["manifest"] else "no manifest")
        bits.append(row.get("reason", ""))
        if row.get("superseded"):
            bits.append("(superseded)")
        if row.get("skipped"):
            bits.append(f"skipped: {row.get('skipped_reason', '')}")
        elif row.get("key_state") == "ok":
            bits.append(f"key from {row.get('key_origin', '')}")
        elif row.get("key_state") == "suspect":
            bits.append(f"key from {row.get('key_origin', '')} is suspect")
        else:
            bits.append("NO KEY")
        if row.get("size_on_disk"):
            bits.append(fetch.human(row["size_on_disk"]))
        log.say("  " + "  ".join(bits))


def cmd_provider(ctx: Context) -> int:
    """Which manifest sources exist, and whether each is usable right now."""
    rows = provider_mod.list_providers()
    ctx.emit({"providers": rows})
    if not getattr(ctx.args, "json", False):
        for row in rows:
            state = "ready" if row["configured"] else "no key"
            extra = f"  {row['quota']}" if row["quota"] else ""
            log.note(f"{row['name']:8} {state}{extra}")
        log.note("")
        log.note("a local directory works with no key at all: "
                 "--provider ./path/to/package")
        # Where a manifest is fetched from, and what each choice costs. This is
        # the one place the choice is visible without a download, because the
        # other two sources are not "providers" in this sense -- they are
        # routes to the same bytes.
        _source = getattr(ctx.args, "manifest_source", "auto") or "auto"
        log.note("")
        log.note(f"manifest source: {_source}")
        if _source == "mirror":
            log.note("  the mirror, and nothing else. One HTTPS GET, no third "
                     "party in the path")
        elif _source == "archive":
            log.note("  the Internet Archive's snapshot of ManifestHub -- a "
                     "second host with no key, keyed by app id, and uneven "
                     "per-depot coverage")
        elif _source == "cdn":
            log.note("  a request code from a third-party service, then the "
                     "manifest from Valve's own content host. The service "
                     "learns which manifests you ask for")
        else:
            log.note("  the default, and the mirror, then the archive, then the "
                     "content host -- "
                     "each later one only when the one before it said it did "
                     "not have the build. The archive is skipped when the app "
                     "id is not known, and a route that could not answer is "
                     "reported rather than worked around")
    return fetch.OK


def cmd_entitlement(ctx: Context) -> int:
    """Install, report, or remove the entitlement component."""
    action = ctx.args.action
    if action == "install":
        status = entitlement.install(force=ctx.args.force)
    elif action == "remove":
        status = entitlement.remove()
    else:
        status = entitlement.status()
    ctx.emit(status.to_dict())
    if not getattr(ctx.args, "json", False):
        log.note(status.describe())
        if action == "install" and status.installed:
            log.warn("restart Steam before expecting a key to appear in "
                     "config.vdf -- the component reads the lua at process start")
    return fetch.OK if status.ready else fetch.FAILED


def cmd_harvest(ctx: Context) -> int:
    """Every app in a library, with its installed manifests, as JSON.

    This is the archival view: not "download this", but "here is everything
    this machine has, in the form needed to fetch any of it again". The output
    is a plan per app, so `zaku depots $(appid)` can be driven straight from it.
    """
    step("reading library")
    root = Path(ctx.args.library or ctx.root).expanduser()
    steamapps = root if root.name == "steamapps" else root / "steamapps"
    installed = probe_mod.read_installed(steamapps)
    if not installed:
        raise SystemExit(f"no readable app manifests under {steamapps}")

    # Two more local sources, both read-only, both things the client already has:
    # the manifest files Steam cached from builds it has fetched, and any pinning
    # lua installed under config/stplug-in. Together with InstalledDepots these
    # answer "which builds of this can I still fetch" without asking Steam for
    # anything -- which matters because the answer is not in app info, which only
    # lists current builds.
    home_dir = probe_mod.steam_root(steamapps)
    cached = probe_mod.cached_manifest_paths(home_dir)
    pinned: dict[int, str] = {}
    for app in installed:
        lua = probe_mod.find_stplugin(home_dir, app.appid)
        if lua is None:
            continue
        try:
            luatools.read_lua(lua)
        except OSError:
            continue
        pinned[app.appid] = str(lua)

    if cached:
        log.say(f"{sum(len(v) for v in cached.values())} cached manifest(s) in "
                f"{home_dir / 'depotcache'} across {len(cached)} depot(s)")
    if pinned:
        log.say(f"{len(pinned)} pinning lua(s) in {home_dir / 'config' / 'stplug-in'}")
    log.say("")

    rows: list[dict[str, Any]] = []
    for app in installed:
        plan_depots: dict[str, Any] = {}
        lua_path = pinned.get(app.appid)
        if lua_path:
            try:
                parsed = luatools.read_lua(lua_path)
            except OSError:
                parsed = None
            if parsed is not None and parsed.depots:
                plan_depots = {str(d): m for d, m in sorted(parsed.depots.items())}
                for line in parsed.describe().split("; "):
                    log.say(f"            {line}")
                if parsed.keys_file_lines():
                    log.say(f"            {len(parsed.keys_file_lines())} depot "
                            f"key(s) available")
                if parsed.encrypted_depots:
                    log.say(f"            encrypted depots: "
                            f"{', '.join(str(d) for d in parsed.encrypted_depots)}")

        rows.append({
            "appid": app.appid,
            "name": app.name,
            "installdir": app.installdir,
            "buildid": app.buildid,
            "size_on_disk": app.size_on_disk,
            "fully_installed": app.fully_installed,
            "body_read": app.body_read,
            "installed_manifests": {
                str(depot): manifest
                for depot, manifest in sorted(app.depots.items())
            },
            "depot_details": {str(d): e.to_dict()
                              for d, e in sorted(app.depot_details.items())},
            # Split out because "re-download this game" and "re-download every
            # expansion too" are different requests, and a manifest gives no
            # other hint which is which: Fallout: New Vegas lists seventeen
            # depots and eleven of them are DLC.
            "base_depots": app.base_depots,
            "dlc_depots": app.dlc_depots,
            "shared_depots": {str(d): v
                              for d, v in sorted(app.shared_depots.items())},
            # What a pinning lua would fetch, if one is installed.
            "stplug_in": lua_path,
            "pinned_manifests": plan_depots,
        })
        label = app.name if app.body_read else "(body unreadable)"
        extra = ""
        if app.dlc_depots:
            extra = (f"  [{len(app.base_depots)} base + "
                     f"{len(app.dlc_depots)} dlc depots]")
        log.say(f"{app.appid:>9}  {label}  "
                f"({len(app.depots)} depots, build {app.buildid}){extra}")
    blank = probe_mod.unreadable(installed)
    if blank:
        log.warn(f"{len(blank)} manifest(s) had a readable id but an unreadable "
                 f"body; their `installed_manifests` are empty because they are "
                 f"unknown, not because the app has no depots.")
    ctx.emit({
        "library": str(steamapps),
        "steam_root": str(home_dir),
        # Every manifest this client has cached, keyed by depot. The only local
        # record of builds the account has already obtained, and the input to
        # re-fetching one Steam no longer advertises.
        "cached_manifests": {str(d): [p.name for p in v]
                             for d, v in sorted(cached.items())},
        "apps": rows,
        "unreadable_bodies": blank,
    })
    return 0


# ------------------------------------------------------------------- signals

def _install_signal_handlers(ctx: Context) -> None:
    """Make Ctrl-C stop at the next phase boundary instead of mid-write.

    Two handlers, because two different interruptions mean two different things:

    - **SIGINT** (Ctrl-C) sets the cancel flag. The current phase finishes what
      it is doing and the run stops cleanly, leaving a resumable partial download.
      A second one gives up immediately.
    - **SIGTERM** is a request from something else -- a supervisor, a container
      -- and gets the same graceful path. Killing a depot download outright
      leaves DepotDownloader's own state to recover from.

    A handler that raises out of a subprocess read loop would leave the child
    running, so nothing here raises. The flag is polled instead.
    """
    state = {"interrupts": 0}

    def graceful(signum, _frame):
        state["interrupts"] += 1
        if state["interrupts"] == 1:
            log.warn("stop requested; finishing this phase then stopping "
                     "(press Ctrl-C again to give up now)")
            ctx.cancel.set()
        else:
            log.warn("giving up now")
            ctx.cancel.set()
            raise KeyboardInterrupt

    for sig in (signal.SIGINT, getattr(signal, "SIGTERM", None)):
        if sig is None:
            continue
        try:
            signal.signal(sig, graceful)
        except (ValueError, OSError):
            # Not the main thread, or not this platform. The flag can still be
            # set by a caller; only the keypress is unavailable.
            pass


# ------------------------------------------------------------------- parsing

def config_home_for(nt: bool, override: str, appdata: str,
                     xdg: str) -> Path:
    """The pure decision behind `config_home`, so both platforms are reachable.

    Windows has no `XDG_CONFIG_HOME` and Linux has no meaningful `%APPDATA%`, so
    the two lookups cannot be one expression. Split out as a pure function so a
    test can ask "what would this be on the other platform" and get an answer,
    rather than only ever measuring the host. A branch that can only be checked on
    the one OS it runs on is a branch nobody checks.
    """
    override = (override or "").strip()
    if override:
        return Path(override).expanduser()
    if nt:
        base = (appdata or "").strip()
        return Path(base).expanduser() / "zaku" if base else (
            Path.home() / "AppData" / "Roaming" / "zaku")
    base = (xdg or "").strip()
    return Path(base).expanduser() / "zaku" if base else (
        Path.home() / ".config" / "zaku")


def config_home() -> Path:
    """Where this tool's own configuration belongs, per platform.

    `%APPDATA%\\zaku` on Windows, `$XDG_CONFIG_HOME/zaku` (falling back to
    `~/.config/zaku`) elsewhere, overridable with `ZAKURO_CONFIG_HOME`. The
    decision itself is `config_home_for`.

    **This is not `tools.DEFAULT_ROOT` and must not be folded into it.** That one
    is `~/.local/share/zakuro-cli` and holds third-party binaries downloaded at
    runtime: versioned by what is installed, not chosen by the user, and the
    wrong place to look for a file somebody edits. This one holds settings, so it
    goes where the platform says settings go, and a user looking for it finds it
    where every other application put theirs.

    A Windows box that also has `XDG_CONFIG_HOME` set (WSL, Git Bash) must not be
    sent to a POSIX path, which is why the platform is an argument and not a
    lookup.
    """
    return config_home_for(
        os.name == "nt",
        os.environ.get("ZAKURO_CONFIG_HOME", ""),
        os.environ.get("APPDATA", ""),
        os.environ.get("XDG_CONFIG_HOME", ""),
    )


def config_file() -> Path:
    """The config file this run would read, whether or not it exists."""
    return config_home() / "config.json"


def load_config(argv: Sequence[str]) -> dict[str, Any]:
    """Defaults out of a JSON config file, if one was named.

    Only *defaults*. `parser.set_defaults` is used, so anything given on the
    command line still wins, which is the ordering a config file is only useful
    if it follows: the file says what is usually true, the flags say what is true
    now.

    Credentials are deliberately **not** read from it. A password in a file
    beside a source tree is a password that eventually gets committed, and a
    config file is exactly the kind of thing that ends up in a repository.
    Credentials come from the environment or `~/.steam/credentials`, both of
    which are already outside the tree. A field for them exists in the example
    file only to say where they should go instead.

    A malformed file is a hard error rather than a warning. Silently falling back
    to defaults would mean a typo in `root` sends fifty gigabytes to the wrong
    place, and the run would look fine until the disk filled.

    **Searched, not defaulted to the cwd.** `./config.json` alone meant the config
    depended on the directory a command happened to be run from, which is fine for
    a shell and wrong for everything else: a desktop launcher and a browser
    server both have a working directory nobody chose, so the same install read a
    different file depending on how it was started. The order is an explicit
    `--config`, then `ZAKURO_CONFIG`, then the platform config home, and only
    then `./config.json` -- last, so an existing checkout keeps working and the
    per-directory behaviour becomes the fallback rather than the rule.
    """
    path = ""
    for i, token in enumerate(argv):
        if token == "--config" and i + 1 < len(argv):
            path = argv[i + 1]
        elif token.startswith("--config="):
            path = token.split("=", 1)[1]
    if not path:
        named = os.environ.get("ZAKURO_CONFIG", "").strip()
        if named:
            path = named
    if not path:
        platform_default = config_file()
        if platform_default.is_file():
            path = str(platform_default)
    if not path:
        cwd_default = Path.cwd() / "config.json"
        path = str(cwd_default) if cwd_default.is_file() else ""
    if not path:
        return {}

    try:
        raw = json.loads(Path(path).expanduser().read_text(encoding="utf-8"))
    except OSError as exc:
        raise SystemExit(f"cannot read config {path}: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise SystemExit(f"{path} is not valid JSON: {exc}") from exc
    if not isinstance(raw, dict):
        raise SystemExit(f"{path} must hold a JSON object, not "
                         f"{type(raw).__name__}")

    # Flattened to the flag destinations, skipping anything starting with `_`
    # (which is how the example file carries its own comments).
    def section(name: str) -> dict[str, Any]:
        value = raw.get(name)
        return value if isinstance(value, dict) else {}

    out: dict[str, Any] = {}
    if raw.get("root"):
        out["out"] = raw["root"]
    for source, dest in (("steam.steamcmd", "steamcmd"),
                         ("steam.home", "steam_home"),
                         ("depotdownloader.path", "depotdownloader"),
                         ("library.path", "library"),
                         ("defaults.branch", "branch"),
                         ("defaults.include_shared", "include_shared"),
                         ("defaults.validate", "validate"),
                         ("defaults.max_threads", "max_threads"),
                         ("defaults.max_running", "max_running"),
                         ("defaults.manifest_source", "manifest_source")):
        group, _, key = source.partition(".")
        value = section(group).get(key)
        if value not in (None, ""):
            out[dest] = value
    return out


CONFIG_EXAMPLE = '''{
  "_comment": [
    "Defaults for every zaku command. Command-line flags always win.",
    "Credentials do not belong here: they come from ZC_STEAM_USER/ZC_STEAM_PASS",
    "or ~/.steam/credentials, never from a file somebody might commit."
  ],
  "root": "C:/Games",
  "steam": { "home": "", "steamcmd": "" },
  "depotdownloader": { "path": "" },
  "library": { "path": "" },
  "defaults": { "branch": "public", "max_threads": 0, "max_running": 2 }
}
'''


def cmd_library(ctx: Context) -> int:
    """What this machine has fetched, and what became of it.

    Three views, because they answer different questions. The default is one line
    per app, which is "what do I have". `--app` is every fetch of one game, which
    is the only way to see that a depot was a different size before. `--paths`
    resolves each folder and says whether it is still there, which is the question
    that actually bites: the history is a record of downloads, not a promise that
    the downloads still exist.
    """
    entries = library.latest()
    if getattr(ctx.args, "app", ""):
        wanted = int(ctx.args.app)
        rows = library.history(wanted)
        if not rows:
            log.warn(f"nothing recorded for app {wanted}")
            return 1
        if getattr(ctx.args, "json", False):
            ctx.emit([e.to_dict() for e in rows])
            return 0
        for entry in rows:
            print(_library_line(entry))
            for depot in entry.depots:
                print(f"        depot {depot.get('depot')} manifest "
                      f"{depot.get('manifest')} {human(int(depot.get('size_on_disk') or 0))}")
            if entry.fix:
                print(f"        fix: {entry.fix.get('state') or ''} "
                      f"{entry.fix.get('detail') or ''}".rstrip())
        return 0

    if getattr(ctx.args, "paths", False):
        rows = []
        for appid, entry in sorted(entries.items()):
            exists = bool(entry.dest) and Path(entry.dest).is_dir()
            rows.append({**entry.to_dict(), "exists": exists,
                         "on_disk": (steamcmd.dir_size(entry.dest)
                                    if exists else 0)})
            if not getattr(ctx.args, "json", False):
                print(f"{'ok  ' if exists else 'gone'}  {_library_line(entry)}")
        if getattr(ctx.args, "json", False):
            ctx.emit(rows)
        return 0

    if getattr(ctx.args, "json", False):
        ctx.emit([e.to_dict() for e in entries.values()])
        return 0
    if not entries:
        log.note(f"nothing recorded yet; the history is {library.path()}")
        return 0
    for appid, entry in sorted(entries.items()):
        print(_library_line(entry))
    return 0


def _library_line(entry: library.Entry) -> str:
    parts = [f"{entry.appid:>9}  {entry.name or '(unnamed)'}"]
    bits = [f"fetched {entry.fetched_at or '?'}"]
    if entry.buildid:
        bits.append(f"build {entry.buildid} ({entry.build_source})")
    else:
        # Said rather than omitted: a zero build id is the normal case on the
        # `luatools` route, and a reader who cannot tell "no build id" from "not
        # looked" will assume the worse one.
        bits.append("build id not recorded")
    if entry.size_on_disk:
        bits.append(human(entry.size_on_disk))
    return parts[0] + "  " + ", ".join(bits)


def cmd_web(ctx: Context) -> int:
    """Serve the browser interface.

    A subcommand rather than a separate script so that `zaku web` sits beside
    everything else it can do, and so `--help` lists it. The server itself is
    `zaku_webapp`, which is where DESIGN.md's decisions about it are written
    down; this only passes the four arguments through.

    It binds loopback unless told otherwise, and says so twice when it does not:
    what this serves can patch a game and strip SteamStub packing out of an
    executable, and the two warnings are the difference between a convenience
    and an accident.
    """
    import zaku_webapp

    zaku_webapp.serve(host=getattr(ctx.args, "host", "127.0.0.1"),
                        port=int(getattr(ctx.args, "port", 8074)),
                        token=getattr(ctx.args, "token", ""),
                        root=getattr(ctx.args, "out", "") or None,
                        max_running=int(getattr(ctx.args, "max_running", 0) or 0))
    return 0


def cmd_tui(ctx: Context) -> int:
    """The terminal front end.

    **The same backend as `zaku web`**, not a second one: `zaku_webapp.Server`
    builds every argv and `jobs.JobManager` runs it, so a run started here is the
    run the page would have started and the run `zaku <verb> <target>` would have
    run. The rendering is `zaku_tui`'s; this only passes the flags through, the
    way `cmd_web` does, and for the same reason -- an argument resolved here
    rather than in the parser that owns it is an argument that can disagree.

    **`--render-once` is not a debugging leftover.** It is how the interface is
    checked: a suite has no terminal to draw into, so a front end that cannot
    render one frame to a pipe is a front end nothing can assert anything about.
    """
    import zaku_tui

    # **`--textual` is the widget front end, and it is a flag rather than the
    # default.** `zaku_tui.py` is ANSI escapes so that this tool runs on a machine
    # with nothing installed; Textual is four packages. A default that depended on
    # what happened to be importable is a front end that differs by machine and a
    # suite that passes or fails by one, so the plain one stays the default and
    # this asks for the other.
    if getattr(ctx.args, "textual", False):
        import zaku_textual

        ui: list[str] = []
        if getattr(ctx.args, "out", ""):
            ui += ["--root", str(ctx.args.out)]
        if getattr(ctx.args, "max_running", 0):
            ui += ["--max-running", str(ctx.args.max_running)]
        return zaku_textual.main(ui)

    argv: list[str] = []
    if getattr(ctx.args, "out", ""):
        argv += ["--root", str(ctx.args.out)]
    if getattr(ctx.args, "max_running", 0):
        argv += ["--max-running", str(ctx.args.max_running)]
    if not getattr(ctx.args, "colour", True):
        argv += ["--no-colour"]
    if getattr(ctx.args, "render_once", False):
        argv += ["--render-once"]
    if getattr(ctx.args, "size", ""):
        argv += ["--size", ctx.args.size]
    if getattr(ctx.args, "view", ""):
        argv += ["--view", ctx.args.view]
    return zaku_tui.main(argv)


def cmd_archive(ctx: Context) -> int:
    """Pack a patched game folder so it can be sent to somebody.

    `zaku crack` packages the *patch* -- 1.3 MB, for somebody who already has
    the game. This packages the **whole patched folder**, which is tens of
    gigabytes and for somebody who does not. They are different commands
    because they are different things, and a `--whole-game` flag on `crack`
    would have made a flag that is either safe to send or impossible to.

    Refuses a folder with no patch in it: an archive of an unpatched game is a
    copy of the game, and that is worth saying rather than producing.
    """
    args = ctx.args
    if args.tools_list:
        rows = archive_mod.available()
        step("archivers")
        for row in rows:
            mark = "ok" if row["installed"] else "--"
            where = row["path"] or ", ".join(archive_mod.CANDIDATES[row["tool"]])
            log.note(f"{mark}  {row['tool']:<4} {where}")
        return 0

    targets = [t for t in (ctx.args.game or []) if t]
    if not targets:
        raise SystemExit(
            "nothing to pack. `zaku archive \"<game dir>\"`, or `--tools` to "
            "see which archivers are installed.")
    code = 0
    for target in targets:
        try:
            made = archive_mod.build(
                target, getattr(args, "zip", ""),
                tool=getattr(args, "format", ""),
                dry_run=bool(getattr(args, "dry_run", False)),
                tag=getattr(args, "tag", "") or "",
                extras=getattr(args, "add", None) or [])
        except (archive_mod.ArchiverMissing, archive_mod.ExtrasError,
                FileNotFoundError) as exc:
            log.error(str(exc))
            code = 2
            continue
        if getattr(args, "json", False):
            print(json.dumps(made.to_dict(), indent=1))
        else:
            log.note(f"{made.archive} - {made.files} files, {made.bytes_in:,} "
                     f"bytes in, packed by {made.tool}")

        # **The archive is the thing worth sending, so one flag sends it.**
        # `--upload` is a convenience over `zaku upload <path>`, not a second
        # uploader: it calls the same `send`, so the limits, the refusal for an
        # unknown host and the per-host failure rule are the same ones.
        if (getattr(args, "upload", "") and not getattr(args, "dry_run", False)
                and getattr(made, "archive", "")):
            send_token = (getattr(args, "upload_token", "")
                          or fixauth.upload_token())
            _warn_upload_keys(args.upload, send_token)
            try:
                sent = upload_mod.send(
                    made.archive, hosts=args.upload, token=send_token)
            except upload_mod.Refused as exc:
                log.error(f"packed, but not uploaded: {exc}")
                code = 2
            else:
                for row in sent:
                    if row.ok:
                        log.note(f"{row.host}: {row.url}")
                    else:
                        log.error(f"{row.host}: {row.error}")
                        code = 2
    return code


def _warn_upload_keys(hosts: str, token: str) -> None:
    '''Say which hosts will refuse for a missing key, before the bytes go.

    **The rule is the uploader's, not a list kept here.** `upload.Host.needs_key`
    is what the sender enforces, so a host that starts requiring a key is warned
    about in this front end and in the page without either naming it -- the same
    reason the page reads the flag off the status rather than spelling FilesYard
    out. A warning and not a refusal: the other hosts still take the file, and
    one host's missing key is not a reason to send nothing.

    `Refused` is swallowed here. `send` raises the same refusal with the message
    that explains it a few lines later, and a host name typed wrongly should not
    fail twice.
    '''
    if token:
        return
    try:
        picked = upload_mod.wanted(hosts)
    except upload_mod.Refused:
        return
    for host in picked:
        if host.needs_key:
            log.warn(f"{host.key} needs a key and none is stored, so it will "
                     f"refuse. Paste one in the page's Keys view, or pass "
                     f"`--token`.")


def cmd_upload(ctx: Context) -> int:
    """Send a file to one or more public hosts and print the links.

    The uploader is a separate command from `archive` for the same reason
    `archive` is separate from `crack`: packing and sending are two decisions,
    and the second one is about somebody else's server. `archive --upload`
    composes them for the common case; this exists for a file that is already
    on disk.

    **A failure is per host.** The whole point of three hosts is that one may
    be down, so each is attempted and its answer is a row; the exit code is 2
    if any of them failed, and 0 only if every link came back.

    `--status` is a different question from `--hosts`: not "where can this go"
    but "is it up right now", answered by somebody else's watcher, because a
    host refusing this machine and a host that is down look identical from here.
    **A feed that could not be read exits 2** -- a script must not be able to
    read "no data" as "all fine" -- while a host that is merely down exits 0 and
    says so, since that *is* the answer to the question asked.
    """
    args = ctx.args
    if getattr(args, "hosts_list", False) or getattr(args, "status", False):
        rows = upload_mod.available()
        live: dict[str, Any] = {}
        if getattr(args, "status", False):
            step("upload hosts")
            log.say(f"asking {upload_mod.STATUS_SOURCE} whether they are up; "
                    f"its own page says the feed takes a while")
            for seen in upload_mod.liveness():
                live[seen.key] = seen
            if live and any(seen.feed for seen in live.values()):
                return 2
        else:
            step("upload hosts")
        if getattr(args, "json", False):
            payload = []
            for row in rows:
                entry = dict(row)
                if live:
                    entry["state"] = live[row["key"]].to_dict()
                payload.append(entry)
            print(json.dumps(payload, indent=1))
        for row in rows:
            mark = "ok" if row["implemented"] else "--"
            seen = live.get(row["key"])
            head = f"{mark}  {row['key']:<10}"
            if seen is not None:
                head += f" {seen.state:<8}"
            log.note(f"{head} {row['url']}")
            if seen is not None:
                log.note(f"    {seen.describe()}")
            if row["why"]:
                log.note(f"    {row['why']}")
        return 0

    targets = [t for t in (getattr(args, "file", None) or []) if t]
    if not targets:
        raise SystemExit(
            "nothing to upload. `zaku upload <file>`, or `--hosts` to see "
            "where it can go.")

    # `fixauth.upload_token()` is the environment first and the key the page
    # stored second, which is what makes the Keys view's box mean something for
    # a command that runs in a job and never sees the page.
    token = getattr(args, "token", "") or fixauth.upload_token()
    _warn_upload_keys(getattr(args, "to", "") or "", token)
    code = 0
    rows: list[dict[str, Any]] = []
    for target in targets:
        step(f"upload {Path(target).name}")
        try:
            sent = upload_mod.send(
                target, hosts=getattr(args, "to", "") or "",
                token=token,
                dry_run=bool(getattr(args, "dry_run", False)),
                timeout=int(getattr(args, "timeout", upload_mod.TIMEOUT)),
                parallel=int(getattr(args, "parallel", upload_mod.PARALLEL)))
        except upload_mod.Refused as exc:
            log.error(str(exc))
            code = 2
            continue
        if getattr(args, "json", False):
            rows.extend(row.to_dict() for row in sent)
        for row in sent:
            if row.ok:
                if row.url:
                    log.note(f"{row.host}: {row.url}")
                if row.deletion:
                    log.note(f"  delete with: {row.deletion}")
            else:
                log.error(f"{row.host}: {row.error}")
        if any(not row.ok for row in sent):
            code = 2
    if getattr(args, "json", False):
        print(json.dumps(rows[0] if len(rows) == 1 else rows, indent=1))
    return code


def cmd_config(ctx: Context) -> int:
    """Say where the configuration is, and optionally create it.

    Two jobs. `zaku config` on its own answers "why did it not read my settings",
    which is the question every hardcoded-path tool eventually gets asked and
    answers badly. `--init` writes a commented starting point, and refuses to
    overwrite anything, because a config file is settings somebody chose and
    clobbering it loses work nothing else would recover.
    """
    target = config_file()
    if getattr(ctx.args, "init", False):
        if target.exists():
            raise SystemExit(f"{target} already exists; edit it rather than "
                             f"having it replaced")
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(CONFIG_EXAMPLE, encoding="utf-8")
        except OSError as exc:
            raise SystemExit(f"could not write {target}: {exc}") from exc
        log.note(f"wrote {target}")
    log.say(str(target))
    ctx.emit({"path": str(target), "exists": target.is_file(),
              "home": str(config_home())})
    return 0


def build_parser(defaults: dict[str, Any] | None = None) -> argparse.ArgumentParser:
    """The whole command surface.

    `defaults` is applied to **every** parser built here, not just the top one.
    That is not tidiness: `argparse` merges a parent parser's actions into the
    real parser at `parse_args` time, so `main_parser.set_defaults(...)` iterates
    an action list that does not contain `--out`, `--branch` or anything else
    declared on a shared parent. Setting them on the top parser alone is
    silently a no-op -- `zaku depots --out /from/flag` would beat the config
    file, and so would the *default*, so the file would never apply at all and
    nothing would say so.
    """
    defaults = dict(defaults or {})
    made: list[argparse.ArgumentParser] = []

    parser = argparse.ArgumentParser(
        prog="zaku",
        description="Download Steam depot contents by app id or manifest.",
        epilog="Downloads only what the logged-in account is entitled to. "
               "Credentials come from --steam-user/--steam-pass, "
               "ZC_STEAM_USER/ZC_STEAM_PASS, or ~/.steam/credentials -- never "
               "from the config file.",
    )
    parser.add_argument("--version", action="version", version=f"zaku {VERSION}")
    parser.add_argument("--config", default="",
                        help="JSON file of defaults. Searched for when not given: "
                             "ZAKURO_CONFIG, then the platform config home "
                             "(see `zaku config`), then ./config.json. "
                             "Command-line flags always win.")
    made.append(parser)

    def shared(*args, **kwargs) -> argparse.ArgumentParser:
        """A parent parser, registered so defaults reach it too."""
        made.append(argparse.ArgumentParser(*args, **kwargs))
        return made[-1]

    common = shared(add_help=False)
    common.add_argument("app", nargs="?", default="",
                        help="an app id, or a game name to look up")
    common.add_argument("--folder", default="",
                        help="a directory the game is installed in; proved "
                             "from rather than searched for")
    common.add_argument("--branch", default="",
                        help="branch to fetch (default: public)")
    common.add_argument("--out", default=str(DEFAULT_ROOT),
                        help=f"where downloads go (default: {DEFAULT_ROOT})")
    common.add_argument("--include-shared", action="store_true",
                        help="also fetch shared config depots (ids under "
                             "1000), which are not needed to run the game")
    common.add_argument("--validate", action="store_true",
                        help="re-check every file against its manifest "
                             "(slow)")
    common.add_argument("--dry-run", action="store_true",
                        help="work out the plan and stop")

    auth = shared(add_help=False)
    auth.add_argument("--steam-user", default=os.environ.get("ZC_STEAM_USER", ""),
                      help="Steam username; blank means anonymous")
    auth.add_argument("--steam-pass", default=os.environ.get("ZC_STEAM_PASS", ""),
                      help="Steam password; leave blank to let Steam Guard "
                           "prompt")
    auth.add_argument("--steamcmd", default="", help="path to steamcmd")
    auth.add_argument("--depotdownloader", default="",
                      help="path to DepotDownloader")
    auth.add_argument("--steam-home", default="",
                      help="where steamcmd keeps its own library metadata")

    out = shared(add_help=False)
    out.add_argument("--json", action="store_true",
                     help="machine-readable result on stdout; everything "
                          "else stays on stderr")
    out.add_argument("--quiet", action="store_true", help="less output")
    out.add_argument("--max-running", type=int, default=0,
                     help="how many downloads at once (default: 2)")

    # `--library` is only meaningful to the commands that read an existing
    # install, so it lives apart from `common`. Repeating it in `common` would
    # put it on `info` and `depots` too, where it would be silently ignored --
    # and a flag that is accepted and does nothing is worse than a flag that is
    # missing.
    lib = shared(add_help=False)
    lib.add_argument("--library", default="",
                     help="a Steam library root, or its steamapps folder")

    # **Where a manifest is fetched from.** Its own shared parent, because the
    # routes that download depots are separate parsers -- `getplan` for
    # `get`/`getraw`/`plan`/`auto`, and `luatools` -- and a flag declared on one
    # of them would leave the other unable to reach it. One parent, so a further
    # route cannot inherit the same drift.
    #
    # It is not on `common` or `out` for the reason `--library` is not: every
    # command that uses those reaches further than a manifest, and a flag
    # accepted and ignored is worse than a flag that is missing.
    manifestsrc = shared(add_help=False)
    manifestsrc.add_argument("--manifest-source", default="auto",
                              choices=list(fetch.MANIFEST_SOURCES),
                              help="where to fetch a manifest the package does "
                                   "not carry: 'mirror' (one HTTPS GET, no "
                                   "fallback), "
                                   "'archive' (the Internet Archive's "
                                   "snapshot of ManifestHub -- a second host "
                                   "with no key, keyed by app id), 'cdn' (a "
                                   "request code from a third-party service, "
                                   "then the manifest from Valve's own content "
                                   "host), or 'auto' (the default -- the mirror, "
                                   "then the "
                                   "archive, then the content host, and each "
                                   "later one only when the one before it said "
                                   "it did not have that build rather than that "
                                   "it could not answer)")
    # **The three that tune how bytes arrive, and nothing else.** They were
    # declared on `depots` alone, which left the two routes that do the most
    # downloading -- `luatools` and `get` -- unable to reach `-cellid` or
    # `-use-lancache` at all, and left `batch` declaring `--cellid` and
    # `--lancache` and dropping them on the floor. Three symptoms of one cause:
    # the flags were repeated per parser instead of shared. One parent now, so a
    # fourth command cannot inherit the same drift.
    #
    # They are here rather than in `common` for the reason `--library` is: every
    # command that uses `common` here reaches DepotDownloaderMod, and a flag
    # accepted and ignored is worse than a flag that is missing.
    tuning = shared(add_help=False)
    tuning.add_argument("--cellid", default="",
                        help="CDN cell to fetch from. Omit for the one Steam "
                             "suggests; set it to pick a nearer edge, which is "
                             "the one download setting that can change the "
                             "speed materially on a fast line")
    tuning.add_argument("--lancache", action="store_true",
                        help="use a LAN cache if one is configured. No effect "
                             "on a first fetch -- it only has something to "
                             "serve on a re-download")
    # A second spelling of `depots`'s existing `--max-threads`, which reaches
    # DepotDownloaderMod's `-max-downloads` (or `-maxthreads` on upstream, chosen
    # by `Version.thread_flag`, never guessed here). Aliased rather than renamed
    # because an existing command line has to keep meaning what it meant.
    tuning.add_argument("--max-downloads", type=int, default=0,
                        metavar="N",
                        help="same knob as --max-threads, under the name the "
                             "flag has on the binary. Whichever is given, this "
                             "command says which it used")

    sub = parser.add_subparsers(dest="command", metavar="COMMAND")

    p = sub.add_parser("info", parents=[common, auth, out],
                       help="show depots and manifests")
    p.add_argument("--all", action="store_true",
                   help="include shared config depots in the table")
    p.set_defaults(func=cmd_info, auth=True)

    p = sub.add_parser("search", parents=[out],
                       help="find an app id from a game name")
    p.add_argument("query")
    p.add_argument("--limit", type=int, default=8)
    p.set_defaults(func=cmd_search, auth=False)

    p = sub.add_parser("probe", parents=[out],
                       help="work out which app a folder is")
    p.add_argument("folder")
    p.set_defaults(func=cmd_probe, auth=False)

    p = sub.add_parser("owned", parents=[lib, out], help="list installed apps")
    p.set_defaults(func=cmd_owned, auth=False)

    p = sub.add_parser("harvest", parents=[lib, out],
                       help="dump installed manifests as JSON")
    p.set_defaults(func=cmd_harvest, auth=False)

    p = sub.add_parser("licenses", parents=[auth, out],
                       help="what the logged-in account holds")
    p.set_defaults(func=cmd_licenses, auth=True)

    p = sub.add_parser("depots", parents=[common, auth, out, tuning],
                       help="fetch specific depot manifests (DepotDownloader)")
    p.add_argument("--depot", action="append", metavar="DEPOT:MANIFEST",
                   help="add one by hand; repeatable")
    p.add_argument("--manifest", action="append", metavar="DEPOT:MANIFEST",
                   help="override the manifest for a depot; repeatable")
    p.add_argument("--filelist", default="", help="only these files")
    p.add_argument("--language", default="", help="language, where supported")
    p.add_argument("--include-language", action="store_true",
                   help="also fetch language depots. Off by default: a title with"
                        " a dozen languages is a dozen depots nobody asked for, and"
                        " DepotDownloaderMod warns against mixing them with content"
                        " under one --dir")
    p.add_argument("--depot-ids", default="", metavar="A,B,C",
                   help="fetch only these depot ids, so a content depot can be"
                        " picked without reading anyone\'s website")
    p.add_argument("--skip-depot", default="", metavar="A,B,C",
                   help="skip these depot ids")
    p.add_argument("--source", default="", metavar="LUA",
                   help="take the plan from a LuaTools .lua instead of from "
                        "live app info, and use the .manifest file and depot "
                        "keys beside it when they are there")
    p.add_argument("--max-threads", type=int, default=0,
                   help="parallel file fetches inside DepotDownloader, passed as"
                        " its -max-downloads")
    p.add_argument("--os", default="", help="target OS (windows, linux, ...)")
    p.add_argument("--osarch", default="", help="target architecture")
    p.add_argument("--all-platforms", action="store_true",
                   help="every platform depot. Prefer this or --os over naming"
                        " depot ids by hand")
    p.add_argument("--all-languages", action="store_true",
                   help="every language depot, not just the default")
    p.add_argument("--all-archs", action="store_true",
                   help="every architecture variant")
    p.add_argument("--manifest-only", action="store_true",
                   help="write the manifest listings and no content -- the"
                        " archival listing of what a build contains")
    p.add_argument("--verify-all", action="store_true",
                   help="verify every file, not only the depots named")
    p.add_argument("--branch-password", default="", help="private branch password")
    p.add_argument("--beta-password", default="", help="beta branch password")
    p.add_argument("--package-token", default="", help="package access token")
    p.set_defaults(func=cmd_depots, auth=True)

    p = sub.add_parser("app", parents=[common, auth, out],
                       help="fetch what the licence points at (SteamCMD)")
    p.set_defaults(func=cmd_app, auth=True)

    p = sub.add_parser("verify", parents=[common, auth, out],
                       help="re-check a downloaded depot")
    # The same depot-selection flags as depots. Verification has to cover the
    # depots that were actually fetched, and reading --depot-ids here while not
    # declaring it is the exact class of bug the parser test exists to catch.
    p.add_argument("--include-language", action="store_true",
                   help="also check language depots")
    p.add_argument("--depot-ids", default="", metavar="A,B,C",
                   help="check only these depot ids")
    p.add_argument("--skip-depot", default="", metavar="A,B,C",
                   help="do not check these depot ids")
    p.add_argument("--public", action="store_true",
                   help="also ask steamcmd what the app currently ships, so a "
                        "folder whose build has moved on says so; needs steamcmd "
                        "and network, and is off by default because a folder "
                        "carrying its own build record is verified without it")
    p.set_defaults(func=cmd_verify, auth=True)

    p = sub.add_parser("batch", parents=[common, auth, out, tuning],
                       help="run a list of apps through the queue")
    p.add_argument("list",
                   help="a file of app ids or names, one per line, or - for "
                        "standard input")
    p.add_argument("--via", default="depots", choices=["depots", "app"],
                   help="which driver to use: DepotDownloader by manifest "
                        "(default), or SteamCMD by licence")
    p.add_argument("--max-threads", type=int, default=0,
                   help="parallel file fetches inside DepotDownloader, passed as"
                        " its -max-downloads")
    p.add_argument("--os", default="", help="target OS (windows, linux, ...)")
    p.add_argument("--osarch", default="", help="target architecture")
    p.add_argument("--all-platforms", action="store_true",
                   help="every platform depot. Prefer this or --os over naming"
                        " depot ids by hand")
    p.add_argument("--all-languages", action="store_true",
                   help="every language depot, not just the default")
    p.add_argument("--all-archs", action="store_true",
                   help="every architecture variant")
    p.add_argument("--manifest-only", action="store_true",
                   help="write the manifest listings and no content -- the"
                        " archival listing of what a build contains")
    p.add_argument("--verify-all", action="store_true",
                   help="verify every file, not only the depots named")
    p.add_argument("--branch-password", default="", help="private branch password")
    p.add_argument("--beta-password", default="", help="beta branch password")
    p.add_argument("--fix", action="store_true",
                   help="patch each game after it is downloaded: answer its "
                        "Steamworks API, and unpack it if it is SteamStub "
                        "packed. Needs --api-emulator or --steamless to change "
                        "anything; without either it is still detected and "
                        "reported")
    p.add_argument("--api-emulator", action="store_true",
                   help="with --fix: deploy gbe_fork for the Steamworks API")
    p.add_argument("--steamless", action="store_true",
                   help="with --fix: remove SteamStub packing with Steamless")
    p.add_argument("--game-fixes", action="store_true",
                   help="after the patch, apply this title's published fix from "
                        "lua.tools if it has one. Off by default: a fix "
                        "overwrites the files the patch just wrote, which is the "
                        "point of a fix and also not something to do unasked. "
                        "Fetching one needs ZY_FIXES_TOKEN; asking whether one "
                        "exists needs nothing")
    p.add_argument("--package-token", default="", help="package access token")
    p.set_defaults(func=cmd_batch, auth=True)

    p = sub.add_parser("describe", parents=[out],
                       help="read a .lua or .manifest and print its plan")
    p.add_argument("file")
    p.set_defaults(func=cmd_describe, auth=False)

    # `auth=True` so `--steam-user`/`--steam-pass` exist, but the credentials are
    # only *sent* when `--login` is given. The default is LuaTools' own: an
    # anonymous session plus depot keys, which needs no login and no Steam Guard.
    p = sub.add_parser("luatools", parents=[auth, out, tuning, manifestsrc],
                       help="download a LuaTools package (a .zip, a folder, a "
                            ".lua or a .manifest), one process per depot")
    p.add_argument("package", help="the <appid>.zip LuaTools serves, or an "
                                   "unpacked folder, a .lua or a .manifest")
    p.add_argument("--os", default="",
                   help="keep only the depots whose name says they hold "
                        "content for this platform (windows, linux, macos). "
                        "Empty keeps everything, which is what it did "
                        "until this flag existed -- so `fixes --fetch` "
                        "fetched whatever the lua pinned, including a "
                        "`[(linux, 64-bit)]` depot, at the cost of "
                        "bandwidth, disk and one of the service's 25 "
                        "fetches a day. A depot whose name carries no "
                        "platform word is KEPT; only one the name "
                        "positively places elsewhere is dropped")
    p.add_argument("--all-platforms", action="store_true",
                   help="keep every platform's depots, whatever --os says")
    p.add_argument("--app", default="", help="app id, when the package has no "
                                            "lua that names one")
    p.add_argument("--out", default=str(DEFAULT_ROOT),
                   help=f"where downloads go (default: {DEFAULT_ROOT})")
    p.add_argument("--branch", default="",
                   help="branch to read the current manifest from, with --public")
    p.add_argument("--public", action="store_true",
                   help="ask steamcmd what the app currently ships and prefer "
                        "that over a commented pin; needs steamcmd and network")
    p.add_argument("--login", action="store_true",
                   help="download as the logged-in account instead of "
                        "anonymously; for depots needing an entitlement rather "
                        "than only a key")
    p.add_argument("--config-vdf", default="", metavar="PATH",
                   help="a Steam config/config.vdf to read depot keys from "
                        "(default: looked for in the usual places)")
    p.add_argument("--no-config-vdf", action="store_true",
                   help="use only the keys in the lua")
    p.add_argument("--keep-going", action="store_true",
                   help="carry on with the next depot after one fails")
    p.add_argument("--validate", action="store_true",
                   help="re-check every file even on a fresh destination")
    p.add_argument("--max-threads", type=int, default=0,
                   help="concurrent chunk downloads per depot")
    p.add_argument("--dry-run", action="store_true",
                   help="work out the plan and stop")
    p.set_defaults(func=cmd_luatools, auth=True)

    # `get` and `plan` are the two entry points of the appid path, and they share
    # every flag deliberately: `plan` calls the same `fetch.build` and stops before
    # the CDN, so a dry run is a rehearsal of the real thing rather than a second
    # implementation that drifts from it. Any flag one needs and the other does not
    # would be a sign the two have parted ways.
    getplan = shared(add_help=False, parents=[manifestsrc])
    getplan.add_argument("app", nargs="?", default="",
                         help="an app id, or a game name to look up")
    getplan.add_argument("--provider", default="",
                         help="ryuu, hubcap, local, or a path to a package "
                              "directory / .zip / .lua (default: the first "
                              "configured of ryuu then hubcap)")
    getplan.add_argument("--out", default=str(DEFAULT_ROOT),
                         help=f"where downloads go (default: {DEFAULT_ROOT})")
    getplan.add_argument("--allow-in-steam-library", action="store_true",
                         help="allow --out inside a directory that has a "
                              "steamapps/. Nothing is ever written inside "
                              "steamapps/ -- a download lands in "
                              "<out>/<installdir> -- but Steam and the disk "
                              "will disagree about what the library contains, "
                              "so this is opt-in")
    getplan.add_argument("--os", default="windows",
                         choices=["windows", "linux", "macos"],
                         help="which platform's content to fetch (default: "
                              "windows, so a Linux host can fetch Windows builds)")
    getplan.add_argument("--branch", default="",
                         help="branch to fetch (default: public)")
    getplan.add_argument("--emit", default="files", choices=["files", "library"],
                         help="files: depot contents only. library: also write "
                              "an appmanifest and register it in a Steam "
                              "library (default: files)")
    getplan.add_argument("--only", default="",
                         help="comma-separated depot ids to fetch")
    getplan.add_argument("--exclude", default="",
                         help="comma-separated depot ids to skip")
    getplan.add_argument("--include-language", action="store_true",
                         help="also fetch language depots")
    getplan.add_argument("--depotkey", default="", metavar="HEX",
                         help="a 64-hex depot key, for a package whose lua "
                              "carries none")
    getplan.add_argument("--keys-file", default="", metavar="PATH",
                         help="a key.vdf of 'depot;key' lines")
    getplan.add_argument("--allow-suspect-key", action="store_true",
                         help="use a key from the community database even "
                              "though it cannot be told apart from a content "
                              "hash")
    getplan.add_argument("--no-config-vdf", action="store_true",
                         help="do not read depot keys from Steam's config.vdf")
    getplan.add_argument("--no-keydb", action="store_true",
                         help="do not read the community key database")
    getplan.add_argument("--no-manifesthub", action="store_true",
                         help="do not cross-check community keys against "
                              "ManifestHub. By default a pool key that "
                              "ManifestHub also publishes is usable without "
                              "--allow-suspect-key; a disagreement keeps the "
                              "pool value and stays suspect")
    getplan.add_argument("--entitlement", default="off",
                         choices=["auto", "on", "off"],
                         help="consult the Steam install for a depot key this "
                              "package does not carry. off (the default): never. "
                              "auto: use the component if it is already installed. "
                              "on: install it first, which writes a lua into the "
                              "Steam install")
    getplan.add_argument("--app-info", action="store_true",
                         help="ask Steam for the app's depot metadata. Buys "
                              "depot names and oslist, which platform filtering "
                              "otherwise has to guess at, at the cost of a "
                              "round trip and a working steamcmd")
    getplan.add_argument("--steam-root", default="",
                         help="the Steam install to write the lua into")
    getplan.add_argument("--library", default="",
                         help="a Steam library root for --emit library")
    getplan.add_argument("--connections", type=int, default=0,
                         help="concurrent chunk downloads per depot. This and "
                              "--max-threads are the same knob: both reach "
                              "DepotDownloaderMod's -max-downloads, and "
                              "--max-threads wins if both are given. Omit both "
                              "to leave the tool's own default alone")
    getplan.add_argument("--depotdownloader", default="",
                         metavar="PATH",
                         help="a DepotDownloaderMod executable, for a second "
                              "install or a build this did not download. One "
                              "process is started per depot: its -manifestfile "
                              "takes a single manifest, so depots cannot be "
                              "batched into one process")
    getplan.add_argument("--max-threads", type=int, default=0,
                         metavar="N",
                         help="DepotDownloaderMod's own thread count; 0 leaves "
                              "its default alone")
    # `--connections` predates `--max-threads` on this route and is documented as
    # an alias of it above. `--max-downloads` now comes from the shared `tuning`
    # parent, so this route carries three spellings of one knob; `_thread_limit`
    # resolves them the same way for every command, and says which it used.
    getplan.add_argument("--username", default="",
                         help="Steam account to authenticate with. Omit to use "
                              "the credentials already on this machine")
    getplan.add_argument("--password", default="",
                         help="Steam password. Prefer ZC_STEAM_PASS or "
                              "~/.steam/credentials: a flag is visible to every "
                              "process on the box")
    getplan.add_argument("--log-run", action="store_true",
                         help="append one JSONL line per depot to "
                              "<out>/.zaku/logs/<appid>-<time>.jsonl. Records "
                              "which depots and builds were fetched; never "
                              "records key values")
    getplan.add_argument("--no-validate", action="store_true",
                         help="trust a file of the right size without re-hashing "
                              "it. Faster on a resume, and wrong on a partial "
                              "one: depot files are preallocated, so size proves "
                              "nothing")
    getplan.add_argument("--keep-going", action="store_true",
                         help="carry on with the next depot after one fails")
    getplan.add_argument("--dry-run", action="store_true",
                         help="print the plan and stop")
    getplan.add_argument("--json", action="store_true",
                         help="machine-readable result on stdout; everything "
                              "else stays on stderr")
    getplan.add_argument("--quiet", action="store_true", help="less output")

    p = sub.add_parser("get", parents=[getplan, tuning],
                       help="app id -> depot contents on disk")
    p.set_defaults(func=cmd_get, auth=False)

    # The raw route shares `getplan`'s flags so that `--out`, `--dry-run`,
    # `--depotkey`, `--keys-file`, `--depotdownloader`, `--username` and the rest
    # resolve through the same `_fetch_options` every download route uses -- one
    # flag set, not a second that drifts. What it adds is the request itself: an
    # app id, and the depot:manifest pairs, neither of which a lua would supply.
    p = sub.add_parser("getraw", parents=[getplan, tuning],
                       help="explicit depot:manifest pairs -> contents on disk, "
                            "no lua or package needed")
    p.add_argument("--app-id", type=int, default=0, metavar="N",
                   help="the app these depots belong to. Required: "
                        "DepotDownloaderMod addresses the CDN session by app, "
                        "and a depot id does not imply its app")
    p.add_argument("--depot", action="append", default=[], metavar="DEPOT:MANIFEST",
                   help="a depot:manifest pair, repeatable, e.g. "
                        "4783782:2652132447606849432")
    p.add_argument("--depot-file", default="", metavar="PATH",
                   help="a file of depot:manifest pairs, one per line")
    p.set_defaults(func=cmd_getraw, auth=False)

    p = sub.add_parser("plan", parents=[getplan, tuning],
                       help="print what `get` would do, and stop")
    p.set_defaults(func=cmd_plan, auth=False)

    p = sub.add_parser("auto", parents=[getplan, tuning],
                       help="download, patch and fix, in that order, for one app")
    p.add_argument("--api-emulator", action="store_true",
                   help="with the download: deploy gbe_fork for the Steamworks API")
    p.add_argument("--steamless", action="store_true",
                   help="with the download: remove SteamStub packing with Steamless")
    p.add_argument("--game-fixes", action="store_true",
                   help="after the patch, apply this title's published fix if it "
                        "has one. Needs a Ryuu credential, and is a note rather "
                        "than a failure when one is not stored")
    p.set_defaults(func=cmd_auto, auth=False)

    p = sub.add_parser("provider", parents=[out, manifestsrc],
                       help="list manifest sources and their state")
    p.add_argument("action", nargs="?", default="list",
                   choices=["list", "status"])
    p.set_defaults(func=cmd_provider, auth=False)

    p = sub.add_parser("entitlement", parents=[out],
                       help="the entitlement component: install, report, remove")
    p.add_argument("action", nargs="?", default="status",
                   choices=["status", "install", "remove"])
    p.add_argument("--force", action="store_true", help="replace an existing install")
    p.add_argument("--steam-root", default="",
                   help="the Steam install to act on")
    p.set_defaults(func=cmd_entitlement, auth=False)

    # `parents=[auth]` so `--login` reaches the `luatools` call inside `--fetch`,
    # and `--steam-user`/`--steam-pass` exist here as they do on `luatools`.
    # **This was missing and it is why `--fetch` could never authenticate.** The
    # parser declared no auth flags and `set_defaults(auth=False)`, so `main()`
    # built anonymous credentials -- and `Credentials.read()` still finds
    # `~/.steam/credentials` and `ZC_STEAM_USER`, so `ctx.creds` was already
    # correct and the credentials were sitting there unused. `cmd_luatools` reads
    # `ctx.args.login`, which this parser had no way to set, so every composed
    # download ran anonymous and failed with the same 401 no flag could change.
    # Diagnosed from the symptom and left unfixed for a session.
    p = sub.add_parser("fixes", parents=[auth],
                       help="what fixes exist for a title or a tag "
                            "(read-only, needs no account)")
    p.add_argument("game", nargs="?", default="",
                   help="an app id or a game name; or, with --applied, a game "
                        "directory to read applied fixes out of")
    p.add_argument("--tag", default="", metavar="SLUG",
                   help="every game carrying this tag slug, e.g. online-fix, "
                        "ubisoft, voices38-crack")
    p.add_argument("--search", default="", metavar="TEXT",
                   help="substring of name or appid, across the whole catalogue")
    p.add_argument("--applied", action="store_true",
                   help="read this game directory's fix records instead of "
                        "asking the service. Writes nothing and uses no network")
    # With `--fetch`, which composes `luatools`. It had no such flag, which
    # is why that route fetched whatever the fix's lua pinned -- usually a
    # windows depot beside a `[(linux, 64-bit)]` one, at the cost of
    # bandwidth, disk and one of the service's 25 fetches a day.
    p.add_argument("--os", default="",
                   help="with --fetch: keep only the depots whose name "
                        "says they hold content for this platform. A depot "
                        "whose name carries no platform word is kept")
    p.add_argument("--all-platforms", action="store_true",
                   help="with --fetch: keep every platform's depots")
    p.add_argument("--ryuu", action="store_true",
                   help="ask Ryuu instead of lua.tools, and download the fix it "
                        "has for this app id, from its public catalogue. The "
                        "catalogue needs no login; the archive does, so this "
                        "needs a session cookie (`zaku auth ryuu --cookie`) or "
                        "an API key (`ZY_RYUU_KEY`, `--ryuu-key`)")
    p.add_argument("--ryuu-key", dest="ryuu_key", default="", metavar="KEY",
                   help="with --ryuu: an API key, sent as X-Auth-Key instead of "
                        "(or beside) the session cookie. Defaults to "
                        f"`{fixauth.RYUU_KEY_ENV}` in the environment, then a "
                        "key stored with `zaku auth ryuu --key`. Never printed")
    p.add_argument("--ryuu-request", dest="ryuu_request", default="",
                   choices=list(ryuufixes.REQUEST_PATHS), metavar="KIND",
                   help="with --ryuu: ask Ryuu to generate instead of "
                        "downloading. 'update' asks for the fix of the build "
                        "Steam serves now, 'game' asks for a title it does not "
                        "list, 'branch' asks for a non-public branch "
                        "(--ryuu-branch). All three are rate limited and sent "
                        "only when asked for; --dry-run says which URL would go")
    p.add_argument("--ryuu-branch", dest="ryuu_branch", default="", metavar="NAME",
                   help="with --ryuu-request: the branch name, for 'branch'. A "
                        "branch is not a build id and not a platform tag")
    p.add_argument("--hvauto", action="store_true",
                   help="ask KoriaPolis/HVAuto instead: a public JSON catalogue "
                        "keyed by build id, as a backup source. Readable with no "
                        "credential, and **not fetchable** -- 107 of its 108 "
                        "links are on buzzheavier, behind a Cloudflare "
                        "interstitial. It lists them and says so")
    p.add_argument("--crakfiles", action="store_true",
                   help="ask KoriaPolis/CrakFiles instead: a public JSON catalogue "
                        "keyed by build id, with the cs.rin.ru post each fix came "
                        "from. Fetches from pixeldrain and verifies the host's "
                        "sha256; 43 of its 48 archives are rar/7z, which this "
                        "tool names rather than opens")
    p.add_argument("--out", default="", metavar="DIR",
                   help="where --ryuu/--hvauto/--crakfiles writes the archive "
                        "(default: this directory). Only used with those")
    p.add_argument("--slot", default="", metavar="NAME",
                   help="with a fix source, only this slot: 'fix' or 'manifest'. "
                        "Ryuu, HVAuto and CrakFiles publish archives and no lua "
                        "pinning a build, so only 'fix' is fetchable and "
                        "'manifest' is refused with the reason rather than "
                        "quietly fetching the other one. With --fetch it means "
                        "'fetch this one and stop': 'fix' grabs the archive "
                        "without downloading the build it was made for, and "
                        "'manifest' grabs the lua alone")
    p.add_argument("--dry-run", action="store_true",
                   help="with --ryuu/--hvauto/--crakfiles, say which archive "
                        "would be fetched and where; with --fetch, rehearse the "
                        "whole workflow -- which lua, which build, which zip -- "
                        "and stop. Every other shape of this command writes "
                        "nothing already")
    p.add_argument("--json", action="store_true")
    p.add_argument("--quiet", action="store_true")
    # A fix's `manifest` slot is a lua pinning the exact build it was cut
    # against, and LuaTools installs it into the Steam client at
    # `config/stplug-in/<appid>.lua`. Reading it is how `zaku fixes` can name the
    # build to download. Not guessed and not searched for -- see
    # `entitlement.steam_roots`, which is a list of places this tool may act
    # inside somebody's Steam and so is only ever what the operator named.
    p.add_argument("--steam-root", default=entitlement.env_steam_root(),
                   help="the Steam install holding config/stplug-in/, if it is "
                        "not named by ZY_STEAM_ROOT")
    p.add_argument("--fetch", action="store_true",
                   help="with a game: download the build this fix was made for, "
                        "then apply it, in that order. Takes the fix's lua from "
                        "--for-lua, from config/stplug-in/, or from the service; "
                        "and the zip from --from or the service")
    p.add_argument("--login", action="store_true",
                   help="with --fetch, download as the logged-in account instead "
                        "of anonymously. For a depot whose manifest file is not "
                        "enough on its own -- which is an app access token, not "
                        "an entitlement. Credentials come from --steam-user/"
                        "--steam-pass, ZC_STEAM_USER/ZC_STEAM_PASS, or "
                        "~/.steam/credentials; a flag is visible to every process "
                        "on the box, so prefer the file or the environment")
    p.add_argument("--for-lua", dest="for_lua", default="", metavar="LUA",
                   help="the fix's own lua, pinning the build it was made for. "
                        "Used by --fetch and by `zaku fixapply`")
    p.add_argument("--from", dest="from_zip", default="", metavar="ZIP",
                   help="a fix archive you already have, for --fetch")
    p.set_defaults(func=cmd_fixes, auth=True)

    p = sub.add_parser("auth", help="the credentials the fix sources need: "
                                    "status, store one, remove one")
    p.add_argument("action", nargs="?", default="status",
                   choices=["status", "ryuu", "luatools", "csrin", "logout"])
    p.add_argument("--cookie", default="", metavar="VALUE",
                   help="the session cookie to store, for `zaku auth ryuu`. "
                        "Never echoed back")
    p.add_argument("--key", default="", metavar="KEY",
                   help="an API key to store, for `zaku auth ryuu --key`. Sent "
                        "as X-Auth-Key for a fix archive; the cookie is the "
                        "credential proven to work there. Never echoed back")
    p.add_argument("--code", default="", metavar="CODE",
                   help="the 6-character code `/login` gives you, for "
                        "`zaku auth luatools`. Single-use and valid for five "
                        "minutes; exchanging it stores a session that renews "
                        "itself. Never echoed back")
    p.add_argument("--token", default="", metavar="TOKEN",
                   help="a lua.tools access token you already have, for "
                        "`zaku auth luatools --token`. Stored beside the "
                        "session and used until the service refuses it -- it "
                        "carries no refresh token, which is the difference "
                        "between this and `--code`. Never echoed back")
    p.add_argument("--service", default="", metavar="NAME",
                   choices=["", "luatools", "hubcap", "csrin"],
                   help="with `logout`, remove only this service's credential. "
                        "Omitted removes every stored credential, including the "
                        "upload token, which no service name covers")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_auth, auth=False)

    p = sub.add_parser("fixapply", help="drop a fix's files into a game "
                                        "directory. One-way, and recorded")
    p.add_argument("game", help="a game directory the fix applies to")
    p.add_argument("--from", dest="from_zip", default="", metavar="ZIP",
                   help="the fix archive to apply. Required -- a fix is applied "
                        "from a file you have, so this works with no account")
    p.add_argument("--fix-id", dest="fix_id", default="", metavar="ID",
                   help="which fix this is, for the record under .zaku-fixes/. "
                        "Whatever `zaku fixes <appid>` printed")
    p.add_argument("--title", dest="fix_title", default="", metavar="TEXT",
                   help="the fix's build id, kept in the record for display")
    p.add_argument("--appid", type=int, default=0, metavar="N")
    p.add_argument("--dry-run", action="store_true",
                   help="say what would be written, and stop")
    p.add_argument("--force", action="store_true",
                   help="apply even though this fix supplies its own Steam API "
                        "and `zaku fix` has already patched this game. The two "
                        "together leave two Steam API implementations in one "
                        "process; the refusal names the `zaku fix --restore` "
                        "that resolves it")
    p.add_argument("--for-lua", dest="for_lua", default="", metavar="LUA",
                   help="the fix's own lua, pinning the build it was made for. "
                        "Refuses to apply over a folder holding a different "
                        "build. Omitted, one beside the archive or in the game "
                        "directory is used if there is one")
    p.add_argument("--quiet", action="store_true")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_fixapply, auth=False)

    p = sub.add_parser("onlinefix", help="install a prebuilt online fix from "
                                          "online-fix.me: search, download, "
                                          "unpack, and put it in a game folder")
    p.add_argument("game", nargs="?", default="",
                   help="the game directory to install into")
    p.add_argument("--name", default="", metavar="TITLE",
                   help="title to search for. Default: the folder's own name, "
                        "which is right when it was named after the game")
    p.add_argument("--search", default="", metavar="TEXT",
                   help="only search, and list the ranked matches")
    p.add_argument("--keep", default="", metavar="PATH",
                   help="copy the downloaded archive here before it is deleted")
    p.add_argument("--dry-run", action="store_true",
                   help="unpack and list what would be written, then stop")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_onlinefix, auth=False)

    p = sub.add_parser("csrin", parents=[out],
                       help="browse cs.rin.ru: search threads, read one, and "
                            "queue its attachments and mirrors")
    p.add_argument("action", nargs="?", default="search",
                   choices=["search", "latest", "topic", "get"])
    p.add_argument("target", nargs="?", default="",
                   help="a search term (search), a forum id (latest), or a "
                        "topic id or URL (topic, get)")
    p.add_argument("--forum", default="", metavar="ID",
                   help="restrict a search, or list one forum: 22 is Steam "
                        "Content Sharing, 20 the Developer Forum. Needs a "
                        "session -- see `zaku auth csrin`")
    p.add_argument("--links", action="store_true",
                   help="with `get`, queue the external mirrors in the thread "
                        "as well as the board's own attachments")
    p.add_argument("--engine", default="auto", choices=list(dlm.ENGINES) + ["auto"],
                   help="which downloader drains the queue: aria2 and surge "
                        "are used if installed, otherwise the built-in one")
    p.add_argument("--connections", type=int, default=dlm.DEFAULT_CONNECTIONS,
                   help=f"connections per file (default "
                        f"{dlm.DEFAULT_CONNECTIONS})")
    p.add_argument("--force", action="store_true",
                   help="fetch files that are already on disk")
    p.add_argument("--limit", type=int, default=20,
                   help="how many threads to list (default 20)")
    # `--json` is on the `out` parent this inherits, which is why it is not
    # declared again here -- argparse refuses a duplicate, and it did.
    p.set_defaults(func=cmd_csrin, auth=False)

    p = sub.add_parser("download", parents=[out],
                       help="fetch URLs with aria2, Surge or the built-in "
                            "engine: a queue, resumed, one failure never "
                            "stopping the rest")
    p.add_argument("url", nargs="+", metavar="URL")
    p.add_argument("--engine", default="auto", choices=list(dlm.ENGINES) + ["auto"])
    p.add_argument("--connections", type=int, default=dlm.DEFAULT_CONNECTIONS)
    p.add_argument("--name", default="", metavar="FILE",
                   help="the output filename, for a single URL")
    p.add_argument("--force", action="store_true",
                   help="fetch even when the destination already has bytes")
    p.set_defaults(func=cmd_download, auth=False)

    p = sub.add_parser("tools", parents=[out], help="install or report on tools")
    p.add_argument("action", nargs="?", default="status",
                   choices=["status", "install", "manifest"])
    p.add_argument("--force", action="store_true", help="re-fetch even if present")
    p.add_argument("--no-steamcmd", action="store_true")
    p.add_argument("--no-depotdownloader", action="store_true")
    p.set_defaults(func=cmd_tools, auth=False)

    p = sub.add_parser("library", help="what this machine has fetched")
    p.add_argument("--app", default="", metavar="APPID",
                   help="every fetch of one app, oldest first, rather than the "
                        "latest one")
    p.add_argument("--paths", action="store_true",
                   help="resolve each recorded folder and say whether it is "
                        "still there")
    p.add_argument("--json", action="store_true",
                   help="machine-readable on stdout; everything else on stderr")
    p.set_defaults(func=cmd_library, auth=False, out="")

    p = sub.add_parser("config", help="where this tool reads its settings from")
    p.add_argument("--init", action="store_true",
                   help="write a commented starting point, refusing to "
                        "overwrite an existing file")
    p.add_argument("--json", action="store_true",
                   help="machine-readable on stdout; everything else on stderr")
    p.set_defaults(func=cmd_config, auth=False, out="")

    p = sub.add_parser("upload", parents=[out],
                       help="send a file to one or more public file hosts")
    p.add_argument("file", nargs="*", metavar="PATH",
                   help="one or more files, usually what `zaku archive` made")
    p.add_argument("--to", default="", metavar="HOSTS",
                   help="comma-separated hosts: fileditch, 0807, dropdrive, "
                        "vikingfile, filesyard, origrid. Default: every host "
                        "this can "
                        "send to, which is the point of having more than one")
    p.add_argument("--token", default="", metavar="TOKEN",
                   help="login token for hosts that take one; otherwise the key "
                        "stored in the page's Keys view, or "
                        "$ZAKU_UPLOAD_TOKEN. Sent in a header only, never in a "
                        "URL")
    p.add_argument("--timeout", type=int, default=upload_mod.TIMEOUT,
                   help=f"seconds per socket operation (default: {upload_mod.TIMEOUT})")
    p.add_argument("--parallel", type=int, default=upload_mod.PARALLEL,
                   metavar="N",
                   help=f"parts in flight at once, where a host hands out one "
                        f"URL per part (default: {upload_mod.PARALLEL}; 1 sends "
                        f"them one at a time, {upload_mod.MAX_PARALLEL} is the "
                        f"ceiling)")
    p.add_argument("--hosts", dest="hosts_list", action="store_true",
                   help="list the hosts and whether they can be uploaded to")
    p.add_argument("--status", action="store_true",
                   help="ask matchaup.my whether each host is up right now, and "
                        "print it beside the host table. One slow request "
                        "covers every host; one it published no check for is "
                        "`unknown`, not `down`, and a feed that cannot be read "
                        "exits 2")
    p.add_argument("--dry-run", action="store_true",
                   help="resolve the hosts and check the limits, and stop")
    p.set_defaults(func=cmd_upload, auth=False, out="")

    p = sub.add_parser("archive", parents=[out],
                       help="pack a patched game folder into an archive")
    p.add_argument("game", nargs="*",
                   help="one or more game directories that have been patched")
    p.add_argument("--zip", dest="zip", default="", metavar="PATH",
                   help="where to write the archive (default: "
                        "`<Game Name> [ZAKURO].<ext>` beside the game)")
    p.add_argument("--format", dest="format", default="",
                   choices=["", "7z", "rar"],
                   help="which archiver to use. A filter, not a hint: asking "
                        "for one that is not installed is refused rather than "
                        "silently using the other. Default: 7-Zip, then WinRAR")
    p.add_argument("--add", dest="add", action="append", default=[],
                   metavar="PATH",
                   help="a file or folder to copy into the game folder before "
                        "packing, so it travels inside the archive. Repeat it, "
                        f"up to {archive_mod.MAX_EXTRAS} times. The copies stay "
                        "in the folder afterwards, so a second run is a no-op.")
    p.add_argument("--tag", dest="tag", default="",
                   help="the tag on the default name, replacing the "
                        f"{archive_mod.TAG} in `<Game Name> {archive_mod.TAG}.<ext>`. "
                        "Ignored when --zip names the output.")
    p.add_argument("--tools", dest="tools_list", action="store_true",
                   help="list the archivers and whether they are installed")
    p.add_argument("--upload", default="", metavar="HOSTS",
                   help="send the archive once it is packed: a comma-separated "
                        "list, or `all` for every host. Same uploader as "
                        "`zaku upload`, so the same limits and refusals")
    p.add_argument("--upload-token", default="", metavar="TOKEN",
                   help="login token for the upload; $ZAKU_UPLOAD_TOKEN otherwise")
    p.add_argument("--dry-run", action="store_true",
                   help="say what would be packed and where, and stop")
    p.set_defaults(func=cmd_archive, auth=False, out="")

    p = sub.add_parser("web", parents=[out],
                       help="serve the browser interface on loopback")
    p.add_argument("--host", default="127.0.0.1",
                   help="address to bind (default: loopback only, which is "
                        "the only safe default for something that patches games)")
    p.add_argument("--port", type=int, default=8074,
                   help="port to bind; 0 takes any free one (default: 8074)")
    p.add_argument("--token", default=os.environ.get("ZAKU_TOKEN", ""),
                   help="require this token on every request; $ZAKU_TOKEN "
                        "otherwise. Worth setting for anything but loopback")
    p.add_argument("--out", default=str(DEFAULT_ROOT),
                   help="where downloads started from this page should go. "
                        "Inherited rather than declared, and that is the whole "
                        "fix: `build_parser` applies a config file's defaults "
                        "to every parser it *builds*, and a subparser created "
                        "straight with `sub.add_parser` is not one of them -- "
                        "only the top-level parser and every parent from "
                        "`shared()` are. A flag declared on the subparser alone "
                        "would therefore never see the config, so the server "
                        "would hand every job `~/zakuro-depots` while the "
                        "command line wrote to `C:/Games`, and nothing would "
                        "say so. `--max-running` rides in on the `out` parent, "
                        "and that is the cap the page's RHYTHM dial reads.")
    # Registered, because this command really does write a download and is
    # therefore entitled to the config file's `root`. `library` and `config`
    # are deliberately *not* registered, for the same reason they carry
    # `set_defaults(out="")`: neither writes anything, and honouring a root on
    # a read-only command is a flag that is accepted and does nothing.
    made.append(p)
    p.set_defaults(func=cmd_web, auth=False)

    p = sub.add_parser("tui", parents=[out],
                       help="the same front end in a terminal, with no browser")
    # Declared here because it is declared on `web`, not on the `out` parent:
    # `--json` and `--quiet` ride in on that parent and this command has no
    # result to make machine-readable, but `--out` is where a download lands and
    # a terminal front end starts downloads.
    p.add_argument("--out", default=str(DEFAULT_ROOT),
                   help="where downloads started from the interface should go")
    p.add_argument("--no-colour", "--no-color", dest="colour",
                   action="store_false", default=True,
                   help="no colour at all: an ascii box and no gradient, which "
                        "is also what a console without VT gets regardless")
    p.add_argument("--textual", action="store_true",
                   help="the widget front end: real scrolling, mouse and a "
                        "live log. Needs the `textual` package installed")
    p.add_argument("--render-once", action="store_true",
                   help="print one frame and exit, for a pipe or a check")
    p.add_argument("--size", default="",
                   help="COLSxROWS to lay the frame out for, with --render-once")
    p.add_argument("--view", default="",
                   choices=["", "sources", "fixes", "runs", "creds"],
                   help="which view to draw, with --render-once: the "
                        "page's tabs, which the terminal cycles with tab")
    # Registered like `web`: this command writes downloads, so the config file's
    # root belongs to it.
    made.append(p)
    p.set_defaults(func=cmd_tui, auth=False)

    p = sub.add_parser("scan", help="report what a game needs, and change nothing")
    p.add_argument("game", nargs="*", help="one or more game directories")
    p.add_argument("--list", default="",
                   help="a file of game directories, one per line, or - for "
                        "standard input")
    p.add_argument("--all-under", default="", metavar="DIR",
                   help="every directory under DIR that holds an executable "
                        "directly")
    p.add_argument("--json", action="store_true",
                   help="machine-readable on stdout; everything else on stderr")
    p.add_argument("--quiet", action="store_true", help="less output")
    p.set_defaults(func=cmd_scan, auth=False)

    p = sub.add_parser("fix", help="act on what `zaku prep` detected, or undo it")
    p.add_argument("game", nargs="*",
                   help="one or more game directories")
    p.add_argument("--list", default="",
                   help="a file of game directories, one per line, or - for "
                        "standard input")
    p.add_argument("--all-under", default="", metavar="DIR",
                   help="every directory under DIR that holds an executable "
                        "directly")
    p.add_argument("--max-running", type=int, default=0,
                   help=f"games to work on at once (default: "
                        f"{fix_mod.DEFAULT_PARALLEL})")
    # **These two used to be opt-*in* and are now opt-*out*, which is the whole
    # behavioural change.** `--api-emulator` off by default was defensible while
    # deployment was gated on detection, and `8f485fa` had already taken the gate
    # off the apply -- so the flag was on its way to being decoration. What ended
    # it: a false *negative*, not a cost. A Mono game using Steamworks.NET imports
    # no Steam API, was told *"the problem is not a Steamworks API or SteamStub"*
    # with a straight face, and was never patched. There is no way to detect
    # every way a game reaches Steamworks, and no reason to keep asking.
    #
    # The names survive as *exclusions* so an existing command line keeps working
    # and keeps meaning what the operator meant: `--api-emulator` used to say "do
    # this", and an invocation carrying it should not silently become "do not do
    # this".
    p.add_argument("--no-emulator", "--no-api-emulator", dest="no_emulator",
                   action="store_true",
                   help="do NOT deploy gbe_fork, even if there is a Steamworks "
                        "API here to answer. Everything else still happens")
    p.add_argument("--no-steamless", dest="no_steamless", action="store_true",
                   help="do NOT run Steamless, even if an executable is "
                        "SteamStub-packed. Everything else still happens")
    p.add_argument("--drm", dest="drm", default="steamless",
                   choices=["steamless", "steamstub"], metavar="METHOD",
                   help="how to remove SteamStub. `steamless` (default) "
                        "rewrites the executable and keeps a backup to undo it; "
                        "`steamstub` deploys a proxy winmm.dll from the "
                        "vendored RUNE payload and leaves the executable "
                        "byte-identical, so nothing needs backing up. Ignored "
                        "with --no-steamless")
    p.add_argument("--force-interfaces", dest="force_interfaces",
                   action="store_true",
                   help="always write steam_settings/steam_interfaces.txt, even "
                        "where the game's steam_api.dll is new enough for the "
                        "emulator's own defaults. For a current game that still "
                        "will not start")
    p.add_argument("--api-emulator", dest="legacy_api_emulator",
                   action="store_true", help=argparse.SUPPRESS)
    p.add_argument("--steamless", dest="legacy_steamless",
                   action="store_true", help=argparse.SUPPRESS)
    p.add_argument("--restore", action="store_true",
                   help="undo a previous fix, using its journal")
    p.add_argument("--dry-run", action="store_true",
                   help="say what would be done and stop")
    # **Present on `fix` because `fix` is the command that writes into a game.**
    # `--allow-in-steam-library` existed only on `getplan`, where the folder being
    # refused is a download destination -- which is the safer half of the problem,
    # because a download into a library is merely wrong while a *patch* into one
    # rewrites an install Steam believes it owns. Same check, same wording about
    # opting in, and here it is the difference between a refusal and quietly
    # editing `steamapps/common/<game>`.
    p.add_argument("--allow-in-steam-library", action="store_true",
                   help="patch a game even though it sits inside a Steam "
                        "library, instead of copying it out first")
    p.add_argument("--gbe-dir", default="", metavar="PATH",
                   help="where gbe_fork lives (default: vendor/gbe_fork, or "
                        "$ZAKU_GBE_DIR)")
    p.add_argument("--engine-dir", default="", metavar="PATH",
                   help="where Steamless lives (default: vendor/steamless, or "
                        "$ZAKU_STEAMLESS_DIR)")
    p.add_argument("--appid", type=int, default=0, metavar="N",
                   help="the Steam app id, for a game whose install ships no "
                        "steam_appid.txt. Without it the emulator runs as appid "
                        "0, so achievements, cloud and DLC do not work. Ignored "
                        "when the game declares one, which always wins")
    p.add_argument("--zakuro-dir", default="", metavar="PATH",
                   help="where zakuro-tool is installed, so a patch it made here "
                        "is recognised before this one adds a second emulator to "
                        "the same directory (default: $ZAKURO_DIR, or "
                        "$ZAKURO_MARKER_DIR for its receipts alone). Its default "
                        "receipt lives inside its own tree, so without this only "
                        "the in-game fingerprints are checked")
    p.add_argument("--force", action="store_true",
                   help="patch even though another patcher has already been "
                        "here. Two emulators in one process is the one outcome "
                        "both tools forbid -- whichever loads second loses -- so "
                        "this is an override of a refusal, not a preference")
    p.add_argument("--quiet", action="store_true",
                   help="print the outcome only, not the per-stage narration")
    p.add_argument("--json", action="store_true",
                   help="print the outcome as JSON on stdout; everything else "
                        "stays on stderr")
    p.set_defaults(func=cmd_fix, auth=False)

    p = sub.add_parser("crack",
                       help="package a patched game as a zip: the patch, not "
                            "the 3.65 GB")
    p.add_argument("game", help="a game directory that `zaku fix` has patched")
    p.add_argument("--zip", dest="zip_path", default="", metavar="PATH",
                   help="where to write the zip. Default: crack-<appid>.zip "
                        "beside the game, outside it")
    p.add_argument("--dry-run", action="store_true",
                   help="say what would go in it, and write nothing")
    p.add_argument("--quiet", action="store_true",
                   help="print the outcome only, not the per-file narration")
    p.add_argument("--json", action="store_true",
                   help="machine-readable on stdout; everything else on stderr")
    p.set_defaults(func=cmd_crack, auth=False)

    # `autopatch` is a second patcher-shaped command beside `fix`, not a mode of
    # it, and the two are deliberately not merged. `fix` reports in seventeen
    # fields, unpacks SteamStub, can undo, and picks between two deployments;
    # this one swaps the DLLs, writes the settings and says whether the result is
    # whole. Its own parser rather than flags on `fix`, because a flag set that
    # can only ever disable most of what `fix` does is a command wearing a
    # disguise, and an operator who reaches for it deserves to get the small one.
    p = sub.add_parser("autopatch",
                       help="put gbe_fork in a game and say whether it worked. "
                            "`zaku fix` is the one that unpacks SteamStub, loads "
                            "the client through a proxy, or undoes")
    p.add_argument("game", nargs="*", help="one or more game directories")
    p.add_argument("--appid", type=int, default=0, metavar="N",
                   help="the Steam app id, for a game that ships no "
                        "steam_appid.txt of its own")
    p.add_argument("--patcher", default=autopatch_mod.PATCHER_OWN,
                   choices=list(autopatch_mod.PATCHERS), metavar="WHO",
                   help=f"who swaps the DLL. `{autopatch_mod.PATCHER_OWN}` is "
                        f"this tool; `{autopatch_mod.PATCHER_ZAKURO}` delegates "
                        f"the deploy to zakuro-tool and then repairs what it "
                        f"leaves -- it alone produces a game that does not "
                        f"start, because it copies the emulator's whole "
                        f"steam_settings template and writes it at the game "
                        f"root only. Default {autopatch_mod.PATCHER_OWN}")
    p.add_argument("--zakuro-dir", default="", metavar="DIR",
                   help="where zakuro-tool is; else $ZAKURO_TOOL, then the "
                        "usual documents folders, then PATH")
    # The RUNE group. `--backend rune` only exists on the delegation, so these
    # are refused without `--patcher zakuro-tool` rather than silently ignored:
    # a flag that is accepted and does nothing is worse than one that says so.
    group = p.add_argument_group(
        "RUNE", "which RUNE profile to deploy. Needs --patcher "
                f"{autopatch_mod.PATCHER_ZAKURO} --backend rune. The payload is "
                "the vendored, hash-pinned copy; nothing is fetched")
    group.add_argument("--backend", default="", choices=["", "rune"],
                       help=f"`rune` deploys RUNE from the vendored payload "
                            f"instead of gbe_fork")
    group.add_argument("--rune-profile", default="",
                       choices=["", "regular", "steakclient", "steamclient"],
                       help="RUNE's emulator profile (default: regular, which "
                            "is RUNE's name for the steam_api*.dll layout; "
                            "steakclient deploys winmm.dll and needs a 64-bit "
                            "game; steamclient patches SHELL32 in place)")
    group.add_argument("--rune-drm", default="", choices=["", "steamless",
                                                           "steamstub"],
                       help="how to remove SteamStub (default: steamless, "
                            "which is a local pass over the file; steamstub "
                            "deploys RUNE's proxy patcher instead)")
    group.add_argument("--rune-mode", default="",
                       choices=["", "crack", "crackonly", "both"],
                       help="RUNE's own output mode (default: its setting, "
                            "crack)")
    p.add_argument("--force-interfaces", dest="force_interfaces",
                   action="store_true",
                   help="always write steam_settings/steam_interfaces.txt, even "
                        "where the game's steam_api.dll is new enough for the "
                        "emulator's own defaults")
    p.add_argument("--restore", action="store_true",
                   help="undo, from the journal")
    p.add_argument("--force", action="store_true",
                   help="patch even though another patcher's work is here")
    p.add_argument("--max-running", type=int, default=0, metavar="N",
                   help=f"games at a time (default "
                        f"{autopatch_mod.DEFAULT_PARALLEL})")
    p.add_argument("--dry-run", action="store_true",
                   help="say what would be written, and stop")
    p.add_argument("--to-zip", default="", metavar="ZIP",
                   help="write a crack for this game WITHOUT touching it: the "
                        "Steamworks DLLs, the executables and the app id are "
                        "copied to a scratch directory, the copy is patched, the "
                        "copy is zipped and the copy is deleted. For a game you "
                        "are not allowed to write to. From RUNEAutoCracker, "
                        "which has this mode and `zaku crack` did not")
    p.add_argument("--quiet", action="store_true",
                   help="print the outcome only, not the per-file narration")
    p.add_argument("--json", action="store_true",
                   help="machine-readable on stdout; everything else on stderr")
    p.set_defaults(func=cmd_autopatch, auth=False)

    # Applied last, to every parser -- see the docstring for why the top one
    # alone is not enough.
    for made_parser in made:
        known = {a.dest for a in made_parser._actions}          # noqa: SLF001
        usable = {k: v for k, v in defaults.items() if k in known}
        if usable:
            made_parser.set_defaults(**usable)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args_in = list(argv) if argv is not None else sys.argv[1:]
    parser = build_parser(load_config(args_in))
    args = parser.parse_args(args_in)

    if not getattr(args, "func", None):
        parser.print_help()
        return 2

    # **`log`'s quiet flag is saved and restored around the whole run.** It is
    # global state, and a command that set it did not put it back -- so a second
    # `main()` in the same process inherited `--quiet` from the first and every
    # later `log.note` was dropped into nothing.
    #
    # Found by a check that calls `main()` twice, which is what makes this a
    # defect rather than a curiosity: for a console user one run is one process
    # and nothing follows. For a check, a library caller, or a test it means the
    # second run is silently quieter than the first, and anything that captures
    # the log after it captures an empty string. Four `fixes --fetch` checks were
    # asserting on captured output and failing for this reason alone.
    #
    # The same shape as `jobs.JobManager._run` saving and restoring the sink.
    _was_quiet = log.quiet()
    try:
        return _main(parsed_args=args, parser=parser, args_in=args_in)
    finally:
        log.set_quiet(_was_quiet)


def _main(*, parsed_args, parser, args_in) -> int:
    """The body of `main()`, past argument parsing and the quiet save.

    Split out rather than wrapped in a `try`/`finally` inline because the command
    body is three hundred lines and indenting all of it to reach one `finally`
    would make the diff for this fix unreadable -- and an unreadable diff is how
    the next change to `main()` quietly drops the restore.
    """
    args = parsed_args

    # The downloader's own log lines go through the job, so a queued run and a
    # foreground one produce the same text. Set here rather than in the command
    # so `parallel` never has to know about jobs.
    parallel.report = jobs_mod.report

    # `getattr` rather than `args.quiet`: a command that takes no download
    # options -- `fix` operates on one directory and offers no --json or
    # --max-running -- legitimately inherits neither flag, and main() reading a
    # flag it did not check for is a crash in an unrelated command.
    if getattr(args, "quiet", False):
        log.set_quiet(True)

    creds = (steamcmd.Credentials.read(args.steam_user, args.steam_pass)
             if getattr(args, "auth", False)
             else steamcmd.Credentials.read())

    # `getplan` declares its own `--out`, `--json` and `--quiet` rather than
    # reusing `common`/`out`, and those parents carry `--max-running`. So this
    # reads it with a default: the queue is what `batch` and the job-bound
    # downloaders use, and `get` does its own sequencing, so "not declared" is a
    # fact about the parser rather than a bug to report. Reaching for the
    # attribute unguarded is exactly the `AttributeError` the existing comment
    # above this block warns about for `--out`.
    queue = jobs_mod.JobManager(getattr(args, "max_running", 0) or 0)
    ctx = Context(args=args, creds=creds, queue=queue)
    _install_signal_handlers(ctx)

    # Checked here, before any command does any work, rather than where the
    # destination is first built. It was checked there and that was too late:
    # `depots` resolves the app and asks steamcmd for its metadata before it ever
    # looks at `--out`, so a run pointed at a Steam library spent a network round
    # trip and started a child process before the one check that exists to prevent
    # exactly that. A guard that fires last is not a guard.
    #
    # Only for commands that *have* `--out`. The ones that only read -- `owned`,
    # `harvest`, `probe`, `describe`, `search`, `tools`, `licenses` -- never
    # declare it, and reaching for it unconditionally was an `AttributeError` on
    # every one of them.
    #
    # **`web` and `tui` are exempt, and they have to be.** Each inherits the
    # configured root, so
    # on a machine whose config names a Steam library this check refused to
    # start the server -- which stops `scan` and `fix` and `crack` from being
    # reachable at all, and none of those three write a download. The guard that
    # protects the library still runs, one level down: every job the page starts
    # is a real command with its own `Context.root`, and that is where
    # `guard_destination` runs and refuses with its code. Refusing per job
    # rather than at startup is also what lets the page *show* the refusal
    # instead of refusing to exist.
    #
    # **Reported from here, because this call is above the `try` below.** A
    # `Refusal` assigns `self.code`, and `SystemExit.code` is the attribute the
    # interpreter prints for an uncaught one -- so raised outside a handler it
    # printed `steam_library_download` and stopped: no destination, no library,
    # and none of the three sentences that say what to do next. Measured
    # 2026-10-23 on a config whose `out` was a library, where `zaku getraw
    # --dry-run` answered with the label alone and exit 1.
    # `cmd_tui` is in the tuple for the same reason as `cmd_web` and with the same
    # consequence measured: on this machine the configured root is `C:\Games`, so
    # a startup guard made `zaku tui` exit before it drew anything -- an interface
    # that cannot start on the machine whose root is the reason to point somewhere
    # else. The guard still runs per job, which is where it refuses with its code.
    # **`info`, `verify` and `plan` are exempt for the opposite reason: they
    # write nothing at all.** They inherit `--out` from `getplan` and from
    # `common`, and `load_config` maps the config's `root` onto every `--out`. On
    # a machine whose root holds a `steamapps/` -- this one does, `C:\Games` --
    # that made the guard refuse a metadata dump, a hash re-check and a preview
    # before either could speak: `zaku info 0` answered "Point --out somewhere
    # else" about a destination it never touches, and `zaku plan` could not
    # rehearse a download it was never going to make. Measured 2026-11-03; the
    # read-only half of the CLI was dead on the host that configures the root.
    # The commands that *do* write keep the guard here (`get`, `getraw`, `auto`,
    # `batch`, `luatools`, `depots`, `app`), and `getraw --dry-run` against a
    # library out is still refused: a check in `_guard_refusal_checks` pins that,
    # because for a command that would write, the refusal is the right answer.
    # **`get` and `getraw` are exempt too, and still guarded -- one level
    # down.** Both validate their own arguments first (`no app id given`,
    # `--app-id is required`) and then build `fetch.Options` through
    # `_fetch_options`, which is where the guard runs now. A typo gets the
    # message it earned; a real run is still refused before the first request.
    if getattr(args, "out", "") and args.func not in (
            cmd_web, cmd_tui, cmd_info, cmd_verify, cmd_plan,
            cmd_get, cmd_getraw):
        try:
            guard_destination(args.out,
                              getattr(args, "allow_in_steam_library", False))
        except Refusal as exc:
            log.error(str(exc))
            return 1

    log.say(f"zaku {VERSION} -- {log.elapsed()}")
    if not creds.anonymous:
        log.say(f"logged in as {creds.describe()}")

    try:
        return int(args.func(ctx) or 0)
    except KeyboardInterrupt:
        log.warn("stopped")
        return 130
    except SystemExit as exc:
        # The tool's own "here is what the user should read" channel. Caught so
        # it prints as a sentence rather than a traceback, and so --json output
        # already written stays valid on stdout.
        message = str(exc).strip()
        # A `Refusal` carries the machine-readable half too, so `--json` gets the
        # same answer a UI reads from the exception rather than only the sentence
        # written for a terminal. Additive: `code`, `dest` and `library` are new
        # keys and no existing one moves.
        if isinstance(exc, Refusal) and getattr(args, "json", False):
            import json as _json
            _json.dump(exc.to_dict(), sys.stdout, indent=2, default=str)
            sys.stdout.write("\n")
        if message:
            log.error(message)
        return 1
    except (steamcmd.SteamCmdMissing, depotdownloader.DepotDownloaderMissing) as exc:
        log.error(str(exc))
        return 1
    except BrokenPipeError:
        # `zaku info 620 | head` closes the pipe. Not an error.
        return 0
    except BaseException as exc:                          # noqa: BLE001
        # Last resort, deliberately `BaseException`: everything the user should
        # read is a `SystemExit` or a deliberate raise, and anything landing here
        # is a bug that deserves the traceback rather than a one-liner.
        import traceback
        log.error(f"{type(exc).__name__}: {exc}")
        for line in traceback.format_exc().splitlines()[-12:]:
            log.note("  " + line)
        return 1


if __name__ == "__main__":
    sys.exit(main())
