"""An HTTP front end: start a run, watch it, stop it.

Standard library only, and that is a decision rather than a constraint -- the
whole API is one page and a handful of routes, so a framework would outweigh the
code it replaces, and would have to be installed on a machine that otherwise
needs nothing. It used to say "nine routes", which was wrong in a way that aged:
this vault counted ten dispatcher paths then, and twenty-five subcommands became
thirty. No count here now, for the reason `PROJECT.md` gives about figures. `ThreadingHTTPServer` rather than a framework for the same reason.

Progress is pushed over SSE where the browser supports it, and every route also
answers plain JSON, so a script can drive this without a browser at all.

**It drives the same pipeline the command line does, by building a command line
and calling `zakuro_cli.main`.** Not the library functions -- the CLI. The
argument resolution, the safety defaults and the `--dry-run` semantics are all in
there, and a second code path that reimplemented them would drift from them
quietly and be right until it was not. This file contains no pipeline logic at
all; it turns a request into argv and a return code into a job state.

Bound to loopback unless told otherwise. What it can do -- patch games on disk
and remove SteamStub packing from executables -- is not something to put on a
network by accident, and the token below is a second lock on the same door.

Ported from `uc-archiver`'s `webapp.py`, which is the same shape. What was fixed
in the port is listed in DESIGN.md; the two that are this file's rather than the
page's are marked where they happen.
"""

from __future__ import annotations

import contextlib
import io
import json
import mimetypes
import os
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import appinfo
import buildinfo as buildinfo_mod
import fixauth
import jobs
import library
import luatoolsauth
import provider
import ryuufixes
import zakuro_cli

HERE = Path(__file__).resolve().parent
STATIC = HERE / "static"
DEFAULT_PORT = 8074

# What the page may ask for, and which options each one takes.
#
# `subject` is the thing the target names: a directory that already exists on
# this machine, or an app id that does not. It is what lets the page offer the
# right actions per row without knowing the difference in JavaScript.
#
# The options are the CLI's own flags and nothing else. Two were here first and
# were **not** in the parser: `scan --dry-run` (scan writes nothing, so there is
# nothing to rehearse) and `crack --out` (it writes the zip where the journal
# says). A flag this file emits that the parser does not know is the exact defect
# class this repository has recorded twice already -- accepted, validated, and
# dropped -- so `zaku_check` parses everything in this table against the real
# argument parser and fails on anything it will not take.
#
# `scan` is first and is read-only. A browser must not become a way around that.
#
# `auto` is the whole pipeline for one app id **or game name**, and it is one
# command rather than a sequence the page holds: `zaku auto` composes
# resolve -> download the package -> patch -> apply the title's fix, in that
# order, each step parsed by the parser that owns it. The page's job is to start
# it, which is what this file is for.
#
# The previous version of this table had an `auto` here emitting
# `zaku batch <appid> --fix`. `batch` reads its positional as a *file* of app
# ids, so every run died on `cannot read the app list 4019220` and the guard
# beside it stayed green, because it compared three tokens of argv rather than
# asking the command whether it would accept them. The composition moved into
# `zaku auto`, where it can be tested.
KINDS = {
    "scan": {
        "verb": "scan",
        "about": "report what a game needs",
        "subject": "folder",
        "flags": {
            "json": ("--json", False),
            "quiet": ("--quiet", False),
        },
        "value_flags": {},
    },
    "fix": {
        "verb": "fix",
        "about": "patch it so it runs without Steam",
        "subject": "folder",
        "flags": {
            "api_emulator": ("--api-emulator", False),
            "no_steamless": ("--no-steamless", False),
            "restore": ("--restore", False),
            "dry_run": ("--dry-run", False),
            "force": ("--force", False),
        },
        "value_flags": {
            "appid": "--appid",
        },
    },
    "crack": {
        "verb": "crack",
        "about": "package the patch as a zip",
        "subject": "folder",
        "flags": {
            "dry_run": ("--dry-run", False),
        },
        # `--zip` takes a PATH. It is not `--out`; `crack` has no `--out`, and
        # its default is `crack-<appid>.zip` beside the game, outside it.
        "value_flags": {
            "zip_path": "--zip",
        },
    },
    "archive": {
        "verb": "archive",
        "about": "pack the whole patched folder to send it on",
        "subject": "folder",
        "flags": {
            "dry_run": ("--dry-run", False),
            "tools_list": ("--tools", False),
        },
        # `--zip` is where it lands, and it is a PATH -- `archive` has no
        # `--out`, and its own default is `<Game Name> [ZAKURO].<ext>` beside
        # the game. `--add` is repeatable: the page sends a list and `_argv`
        # emits one `--add` per item. `--tag` overrides the name's tag.
        "value_flags": {
            "zip_path": "--zip",
            "format": "--format",
            "tag": "--tag",
            "extras": "--add",
        },
    },
    "verify": {
        "verb": "verify",
        "about": "re-check a download against its manifest",
        "subject": "app",
        "flags": {
            "validate": ("--validate", False),
            "dry_run": ("--dry-run", False),
        },
        "value_flags": {
            "out": "--out",
        },
    },
    "luatools": {
        "verb": "luatools",
        "about": "download a package's depots",
        "subject": "package",
        "flags": {
            "validate": ("--validate", False),
            "dry_run": ("--dry-run", False),
        },
        "value_flags": {
            "out": "--out",
        },
    },
    # The raw route: a list of `depot:manifest` pairs and the app they belong to,
    # with no lua, package or steamcmd lookup anywhere in it. It is here rather
    # than left to the command line because the numbers arrive from exactly the
    # places a person pastes -- a post, a manifest dump, another tool -- and a
    # page that cannot take a two-column paste is a page that sends them to a
    # terminal for the one job they already have the answer to.
    #
    # `target_flag` is the difference from every other kind: the pairs are not a
    # path or an app id, so they are not a positional. `_argv` sees it and emits
    # `<flag> <target>` instead of `<verb> <target>`; a kind without it is
    # unchanged, which is what keeps `get`, `scan`, `fix` and the rest byte-for-
    # byte on the argv they built before this kind existed. `--depot` is
    # `append`-typed, and one multi-line value parses into every pair it holds
    # (`fetch.parse_raw_depots` splits on lines), so the whole paste rides in one
    # flag and no second route is needed.
    "getraw": {
        "verb": "getraw",
        "about": "download explicit depot:manifest pairs (no lua needed)",
        "subject": "pairs",
        "target_flag": "--depot",
        "flags": {
            "dry_run": ("--dry-run", False),
            "keep_going": ("--keep-going", False),
        },
        "value_flags": {
            "out": "--out",
            "app_id": "--app-id",
            "depotkey": "--depotkey",
            "keys_file": "--keys-file",
        },
    },
    "auto": {
        "verb": "auto",
        "about": "download, patch and fix, in that order",
        "subject": "app",
        "flags": {
            # `--api-emulator` is on by default here and the page is what sets
            # it: a kind named `auto` that silently stops patching is a
            # download behind a button labelled "do it all". It is still a
            # checkbox, because the operator can always turn it off, but the
            # default is the thing the label promises.
            "api_emulator": ("--api-emulator", False),
            "steamless": ("--steamless", False),
            "game_fixes": ("--game-fixes", False),
            "dry_run": ("--dry-run", False),
            "include_language": ("--include-language", False),
            "allow_in_steam_library": ("--allow-in-steam-library", False),
        },
        # `--provider` is declared but the page sends it only when the operator picks
# one. Left unset, `zaku get`'s own default applies -- "the first configured of
# ryuu then hubcap" -- so the page inherits the CLI's precedence instead of
# re-deciding it, and `provider.list_providers()` is what the picker is built
# from.
        "value_flags": {
            "os": "--os",
            "branch": "--branch",
            "provider": "--provider",
            # The page's folder box. It wins over the server's root, which is
            # what makes the page usable on a machine whose configured root is
            # a Steam library -- where every download is refused, correctly,
            # until the operator points somewhere else.
            "out": "--out",
        },
    },
    # What a title's published fixes are, from one of four catalogues. `subject`
    # is `app` because that is the shape of the question -- an app id, or a name
    # -- even though two of the four catalogues are keyed by build id and are
    # joined to the title inside the command.
    #
    # **The browse route does not use this kind**: it runs the same command with
    # `--json --dry-run` and hands the page the normalised answer, because a
    # panel is a question and a job is work. This kind is the Fetch button --
    # `--out` and no dry run -- and the reason it is a kind at all is that a
    # fetch is a download like any other: it belongs in the queue, with a bar
    # and a log, rather than in a request that the browser waits on.
    "fixes": {
        "verb": "fixes",
        "about": "ask one of the four fix catalogues about a title",
        "subject": "app",
        "flags": {
            "ryuu": ("--ryuu", False),
            "hvauto": ("--hvauto", False),
            "crakfiles": ("--crakfiles", False),
            "dry_run": ("--dry-run", False),
            # lua.tools is the one source whose fetch is a *workflow*: the fix's
            # lua pins a build, and `--fetch` downloads that build and then
            # applies the zip. `--slot` narrows it to one slot, which is what
            # the panel's Fetch button sends: `--fetch --slot fix` grabs the
            # archive and stops, so the operator gets a file to apply rather
            # than a game downloaded to their queue without being asked.
            "fetch": ("--fetch", False),
        },
        "value_flags": {
            "out": "--out",
            # `--slot` is `fix` or `manifest`, and only lua.tools has both: Ryuu
            # and the two link catalogues publish an archive and no lua, and
            # asking them for a manifest is refused with that reason. Sent only
            # when the operator picks one, so the default stays the command's.
            "slot": "--slot",
        },
    },
    # The second half of the fix story, and a separate command on purpose: a fix
    # is applied from an archive the operator has, after `fix` has patched the
    # game. It takes the folder *and* a file, which is why it is the only kind
    # whose target is a folder and whose required value is not `--out`.
    # Sending the archive. `zaku archive` makes a file whose only use is being
    # sent, and until this kind existed the page and the terminal could make it
    # and not send it.
    #
    # **The subject is `file`, and it is the only kind that has it.** The target
    # is an archive rather than the folder it was packed from -- so putting it
    # under `folder` would hand `zaku upload` a directory and get the refusal it
    # deserves. A separate subject is what makes both front ends offer it in the
    # one place a file belongs, without either of them listing it by hand.
    #
    # **`--token` is deliberately not here.** A token in this table becomes a
    # value in the argv of a queued job, and a job's argv is written into the
    # queue's record and its log -- which is the opposite of the promise
    # `upload.py` makes about it. The environment variable is the way in from a
    # browser, and `zaku upload --token` from a terminal.
    "upload": {
        "verb": "upload",
        "about": "send an archive to the public hosts, and print the links",
        "subject": "file",
        "flags": {
            "dry_run": ("--dry-run", False),
        },
        "value_flags": {
            "to": "--to",
        },
    },
    "fixapply": {
        "verb": "fixapply",
        "about": "apply a fix archive to a game folder. One-way, and recorded",
        "subject": "folder",
        "flags": {
            "dry_run": ("--dry-run", False),
            "force": ("--force", False),
        },
        "value_flags": {
            "from": "--from",
            "fix_id": "--fix-id",
            "fix_title": "--title",
            "appid": "--appid",
        },
    },
}

# The kinds that make sense for a folder already on disk, in the order the page
# offers them. `auto`, `verify` and `luatools` are not here: the first names an
# app, the second an app, the third a package, and offering them on a directory
# would be offering something that cannot work. `fixes` is not here either: it
# names a title, and its archive is fetched into a folder rather than applied to
# one. `fixapply` is the one that takes the folder *and* a file.
FOLDER_KINDS = ("scan", "fix", "crack", "archive", "fixapply")

# The kinds whose target is one file rather than a folder or an app. `upload`
# takes the archive `archive` produced, which is a file that exists before the
# run and is unchanged by it -- so it is not a folder kind (the guard on a
# Steam library has nothing to say about it) and not a download kind (nothing is
# written where the server's root would point).
FILE_KINDS = ("upload",)

# The kinds that read or write a download, and so are told where it goes. Named
# as a constant rather than written inline at the one place it is tested so that
# adding a fourth download kind is a visible omission rather than a silent one.
# `fixes` is here because a fetch through it writes an archive -- the browse
# route adds `--dry-run` so a GET cannot, which is `Server.fixes_argv`'s job.
DOWNLOAD_KINDS = ("auto", "luatools", "verify", "getraw", "fixes")

# The four fix sources, in the order the page offers them, and the flag each one
# adds to `zaku fixes`. **`lua` is the one with no flag**, which is the fact the
# whole table hangs on: lua.tools is what `zaku fixes` asks when nothing is
# named, and the other three are services that have to be named. The label is
# here rather than in the page for the same reason `os_choices` and `providers`
# are: a tab the CLI cannot answer is a button that dies in `parse_args`, so the
# page draws what the server declares.
FIX_SOURCES = {
    "lua": {"label": "lua.tools", "flag": ""},
    "ryuu": {"label": "Ryuu", "flag": "--ryuu"},
    "hvauto": {"label": "HVAuto", "flag": "--hvauto"},
    "crakfiles": {"label": "CrakFiles", "flag": "--crakfiles"},
}

# The secrets this page may store, one entry per secret and one file each.
#
# **A credential is not a fix source**, which is why this table exists next to
# `FIX_SOURCES` rather than inside it: lua.tools has one token, Ryuu has two
# (a session cookie and an API key, either enough), and Hubcap is not a fix
# source at all -- it is a *manifest* provider, so its key belongs on the
# download panel rather than under a fix tab. The page draws its fields from
# here for the reason the tabs are drawn from the server: a field for a secret
# nothing stores is a box that eats what is typed into it.
#
# `env` is the variable that can also supply each one. An environment variable
# wins over the file in every reader in this tree, so a page that invited a paste
# while one was exported would be offering to store something that is shadowed --
# it says "set in the environment" instead.
CREDENTIALS: dict[str, dict] = {
    "lua": {
        "label": "lua.tools token",
        "about": "the fix archive, and the lua pinning the build it was cut for",
        "env": fixauth.LUA_ENV_TOKEN,
    },
    "ryuu_cookie": {
        "label": "Ryuu session cookie",
        "about": "a fix archive from Ryuu -- the credential measured to work there",
        "env": "",
    },
    "ryuu_key": {
        "label": "Ryuu API key",
        "about": "sent as X-Auth-Key; the archive's own 401 names it",
        "env": fixauth.RYUU_KEY_ENV,
    },
    "hubcap": {
        "label": "Hubcap API key",
        "about": "manifest downloads through the hubcap provider",
        "env": fixauth.HUBCAP_KEY_ENV,
    },
    # The first credential here that is not a download route: `upload` sends an
    # archive, and FilesYard is the one host in that table with no anonymous
    # upload. The rest of the upload hosts take the same string as a bearer, so
    # one stored key serves all of them and each sender decides where it goes.
    "upload": {
        "label": "FilesYard API key",
        "about": "sending an archive to FilesYard, the one upload host with no "
                 "anonymous upload. The other hosts take the same key where "
                 "they take one at all",
        "env": fixauth.UPLOAD_TOKEN_ENV,
    },
}

# What `getplan`'s `--os` accepts, in the order the page offers them. Declared
# here so the page's picker and the command's `choices=` are one list and not
# two that drift: a page offering an OS the parser refuses is a button that
# dies in `parse_args`, and the operator reads a usage error for a value the
# page itself handed them.
OS_CHOICES = ("windows", "linux", "macos")

# What separates one target from the next in the id box, and what does not.
#
# **A comma, a semicolon or a line break always splits; a space does not.** The
# page split on any whitespace once, which turned `Hollow Knight` into two jobs
# that both failed to resolve -- a name with a space in it is the ordinary case,
# and `4019220 4783782` is the paste people actually make. So a space is a
# separator only when every token is a number, which is the one reading where it
# cannot be a name.
#
# It lives here, and not in either front end, because both need it: `zaku tui`'s
# app box calls this function and the page asks the `/api/targets` route for its
# answer. Two copies of this rule is how the page and the terminal came to
# disagree about a name in the first place.
_TARGET_SEPARATORS = str.maketrans({";": ",", "\r": ",", "\n": ",", "\t": ","})


def split_targets(text: str) -> list[str]:
    """The targets in a box of ids or names, one job each."""
    parts: list[str] = []
    for piece in str(text or "").translate(_TARGET_SEPARATORS).split(","):
        tokens = piece.split()
        if len(tokens) > 1 and all(token.isdigit() for token in tokens):
            parts.extend(tokens)
        elif piece.strip():
            parts.append(piece.strip())
    # The same target twice is one job: two jobs for one id are two downloads
    # into one folder, and the page deduplicated this before the split moved
    # here -- so the rule it had is kept rather than dropped in the move.
    return list(dict.fromkeys(parts))


# Exit codes the CLI documents. Anything non-zero is a failure -- see `_work`.
EXIT_NEEDS_ATTENTION = 1

# The largest package upload. A package is a `.lua` naming the build, or a
# `.manifest` beside it, and the service's own `<appid>.zip` -- all of them
# kilobytes. A megabyte is generous by two orders of magnitude and exists to
# stop this route being a way to write something large onto the disk from a web
# page, not because a real package needs the room.
MAX_UPLOAD_BYTES = 8 * 1024 * 1024

# The policy the page is served under, and the only place its one external
# origin is named.
#
# **The page is one file with its CSS and JavaScript inline**, and there is no
# build step to hang a nonce on -- so `'unsafe-inline'` is not a hole opened
# here, it is the page that already exists. What the policy does buy is real: no
# `eval`, no plugin or object embedding, no framing, and cover art restricted to
# the host the page already asks rather than "whatever URL was injected". The
# one host is `cdn.cloudflare.steamstatic.com`, which `static/index.html` names
# for the game rail's `header.jpg`.
#
# Aether's `tauri.conf.json` is the reminder that this server sent no policy at
# all, and its shape -- one constant, pinned by a check that fails when it
# changes -- is the one taken here.
CSP = (
    "default-src 'self'; "
    "script-src 'self' 'unsafe-inline'; "
    "style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data: https://cdn.cloudflare.steamstatic.com; "
    "connect-src 'self'; "
    "font-src 'self'; "
    "object-src 'none'; "
    "base-uri 'none'; "
    "form-action 'none'; "
    "frame-ancestors 'none'"
)


class CommandFailed(Exception):
    """A command line returned non-zero. Raised, not returned.

    `JobManager._run` marks a job `DONE` when its work callable returns
    normally, so returning an exit code would file a failed run as a finished
    one. The port source does exactly that. Raising is the fix, and `SystemExit`
    is the class to raise because this repository signals "here is what you
    should read" that way throughout -- `Job.set_failure` then reports the
    message without a class name in front of it.
    """


class Server:
    """The pieces the request handler needs, in one place to be testable."""

    def __init__(self, token: str = "", root: str | None = None,
                 max_running: int = 0, auth_dir: str = "") -> None:
        self.token = token
        # Where a credential the page is handed gets stored. Empty means
        # `fixauth.DEFAULT_DIR`, which is what the CLI uses -- and a check passes
        # a temporary directory instead, because a suite that wrote a token into
        # the operator's real credential store would be a suite that changes the
        # machine it runs on.
        self.auth_dir = auth_dir
        # `zakuro_cli.DEFAULT_ROOT`, not `appinfo.destination`: the question here
        # is what a run will be told to write into, and that default is chosen in
        # the argument parser where every other command's is.
        self.root = root or str(zakuro_cli.DEFAULT_ROOT)
        self.jobs = jobs.JobManager(max_running)
        self.suggested_root = self._usable_root()

    def _usable_root(self) -> str:
        """A root the page should offer, when the configured one would refuse.

        **This exists because pre-filling the box with a folder every download
        is refused in is worse than not offering a box at all.** On this machine
        the configured root is `C:\\Games`, a Steam library, so the page
        pre-filled the one value that always answers
        `steam_library_download` -- and the button failed until the operator
        read a chat message and worked out that they were meant to retype it.
        A control whose default is guaranteed to fail is a control that needs
        an explanation before it can be used, and the explanation belongs in the
        code rather than in a message.

        So: ask the real guard. If the configured root would be refused, offer
        `DEFAULT_ROOT` instead, which is an ordinary empty directory. The guard
        is asked rather than a list of paths being consulted, so this cannot
        drift from what a run will actually do -- the same reason it is
        structural.
        """
        try:
            zakuro_cli.guard_destination(self.root, False)
        except SystemExit:
            return str(zakuro_cli.DEFAULT_ROOT)
        return self.root

    def status(self) -> dict:
        """What the page needs to draw the header, the dials and the pickers.

        A method on `Server` rather than the request handler, because everything
        in it is derived from what this server *is* -- its root, its job manager,
        the flags its kinds declare -- and none of it from the request. Keeping
        it off the handler is also what lets a check call it directly and state
        that the pickers the page draws are the lists the server sends, rather
        than reading the source and hoping.
        """
        # Imported here rather than at module scope: this is the only key on the
        # status that needs the uploader, the same reason `test_credential`
        # imports it inline.
        import upload as upload_mod                                    # noqa: PLC0415
        active = self.jobs.active()
        return {
            "tool": "zaku",
            "root": self.root,
            # What the page offers. Equal to `root` when the configured one is
            # usable, and a working folder when it is not -- so the page never
            # pre-fills a value that is guaranteed to refuse.
            "suggested_root": self.suggested_root,
            "root_refused": self.suggested_root != self.root,
            "auth": bool(self.token),
            # What the page's pickers are built from, sent rather than hardcoded
            # so the page cannot offer a value the command would refuse. `--os`
            # is `getplan`'s `windows`/`linux`/`macos`, and `--provider` is the
            # list the tool itself would choose between -- so a page that shows a
            # provider the CLI does not know is a page that offers a run that
            # dies in the parser.
            "os_choices": list(OS_CHOICES),
            "providers": provider.list_providers(),
            # The four fix sources, as ids and labels. The page's tabs are drawn
            # from this rather than from a list in the HTML, for the reason the
            # two pickers above are: a tab naming a source the command has no
            # flag for is a button that dies in `parse_args`.
            # `option` is the key the page sets on a Fetch job, derived from the
            # flag rather than written down twice: a source whose flag is
            # `--crakfiles` is the option `crakfiles` and nothing can drift.
            "fix_sources": [{"id": k, "label": v["label"],
                             "option": v["flag"].lstrip("-").replace("-", "_")}
                            for k, v in FIX_SOURCES.items()],
            # Every secret the page can store, with whether each one is already
            # available -- a boolean per entry and never a value, which is
            # `fixauth.describe`'s rule applied at the HTTP boundary. One list
            # rather than a key per service: the page draws its credential rows
            # from it, and a service added here reaches the page without a second
            # list, the same contract as `fix_sources` and `providers`.
            "credentials": self.credentials(),
            # Which upload hosts cannot take a file without a stored key. The
            # page warns from this before it queues a job, so the operator hears
            # it while nothing has been sent rather than reading one host's
            # refusal after the other three uploads went up. Read from
            # `upload.HOSTS` -- the host table is the one place that knows.
            "upload_hosts": upload_mod.available(),
            "kinds": [{"id": k, "verb": KINDS[k]["verb"], "about": KINDS[k]["about"],
                       "options": sorted([*KINDS[k]["flags"],
                                          *KINDS[k]["value_flags"]])}
                      for k in sorted(KINDS)],
            "running": sum(1 for j in active if j.state == jobs.RUNNING),
            "queued": sum(1 for j in active if j.state == jobs.QUEUED),
            "max_running": self.jobs.max_running,
            "rate": round(sum(j.rate for j in active
                              if j.state == jobs.RUNNING), 1),
        }

    def folder_answer(self, raw: str) -> dict:
        """Whether `raw` would be refused, as a run's own guard would rule.

        The one place the page's folder question is answered, so the route and
        the check that guards it ask the same function rather than two copies of
        the same rule. An empty path is not a refusal -- there is no folder to
        refuse -- which is what keeps the override off an untouched page.

        The guard is `zakuro_cli.guard_destination`, the same one `main()` runs
        before any download, so this cannot report a folder as fine that a run
        would then reject, nor the reverse.
        """
        if not raw:
            return {"refuses": False, "code": "", "path": ""}
        target = Path(raw).expanduser()
        code = ""
        try:
            zakuro_cli.guard_destination(target, False)
        except SystemExit as exc:
            code = str(getattr(exc, "code", "") or "")
        return {"refuses": bool(code), "code": code, "path": str(target)}

    # -- the secrets the page is handed --------------------------------

    def credentials(self) -> list[dict]:
        """Every storable secret, and whether it is already available.

        Read by the page to draw its credential rows and by nothing else. Each
        entry reports `ready` -- "a request would carry this now" -- which is the
        question the Fetch buttons ask, and `from_env`, which is the reason a
        field can be populated-in-effect and yet have no file behind it.
        """
        return [{"id": name, "label": spec["label"], "about": spec["about"],
                 "env": spec["env"],
                 "from_env": bool(spec["env"]
                                  and os.environ.get(spec["env"], "").strip()),
                 "ready": self.credential_ready(name)}
                for name, spec in CREDENTIALS.items()]

    def credential_ready(self, service: str) -> bool:
        """Whether that secret would be sent now. **Never returns a value.**

        Each service has its own precedence and this asks it rather than
        restating it: `fixauth.lua_token` orders environment, pasted token and
        signed-in session, `fixauth.ryuu_key` orders environment then file, and a
        Ryuu download accepts either the cookie or the key.
        """
        if service == "lua":
            return bool(os.environ.get(fixauth.LUA_ENV_TOKEN, "").strip()
                        or fixauth.load_lua_token(self.auth_dir)
                        or fixauth.load_lua(self.auth_dir).access)
        if service == "ryuu_cookie":
            return bool(fixauth.load(self.auth_dir).value)
        if service == "ryuu_key":
            return bool(fixauth.ryuu_key(self.auth_dir))
        if service == "hubcap":
            return bool(fixauth.hubcap_key(self.auth_dir))
        if service == "upload":
            return bool(fixauth.upload_token(self.auth_dir))
        raise KeyError(f"no such credential: {service!r}. It is one of: "
                       f"{', '.join(CREDENTIALS)}.")

    def store_credential(self, service: str, value: str) -> dict:
        """Store one secret the operator pasted. **Never returns it.**

        The one place in this file that writes something other than a job, and
        it does it here rather than through an argv on purpose: `fixauth`'s rule
        is that a credential never touches anything that can print it, and an
        argv lands in `ps`, in a job's log and in a shell history. So the value
        goes body -> this function -> a `0600` file, and the answer is the new
        state of `credentials()`, which is booleans.

        A key that turns out to be wrong is not caught here -- nothing is sent to
        the service, because the only place that can tell is a request, and
        failing at the first one with the server's own 401 is a better answer
        than a second request that guesses.
        """
        if service not in CREDENTIALS:
            raise KeyError(f"no such credential: {service!r}. It is one of: "
                           f"{', '.join(CREDENTIALS)}.")
        pasted = (value or "").strip()
        if not pasted:
            raise ValueError("no value given")
        if service == "lua":
            fixauth.store_lua_token(pasted, directory=self.auth_dir)
        elif service == "ryuu_cookie":
            fixauth.store(pasted, origin="ryuu", directory=self.auth_dir)
        elif service == "ryuu_key":
            fixauth.store_ryuu_key(pasted, directory=self.auth_dir)
        elif service == "hubcap":
            fixauth.store_hubcap_key(pasted, directory=self.auth_dir)
        elif service == "upload":
            fixauth.store_upload_token(pasted, directory=self.auth_dir)
        else:                              # pragma: no cover -- `CREDENTIALS`
            raise KeyError(f"no store for {service!r}")
        return {"stored": True, "service": service,
                "credentials": self.credentials()}

    def test_credential(self, service: str) -> dict:
        """Ask the service whether the credential it would send still works.

        **`ready` and "works" are different claims and only this can tell them
        apart.** Hubcap answers `401 {"detail":"API key not found or expired"}`
        for a key that `credential_ready` calls ready, so a panel that stops at
        "stored" is vouching for something it has never asked about.

        The request each service gets is the cheapest one that needs the
        credential and changes nothing: Supabase's `/auth/v1/user` for lua.tools,
        an archive request for a game that does not exist on Ryuu, and Hubcap's
        `/user/stats`. The value itself never comes back -- each probe returns a
        boolean and the service's own sentence, which is what the page shows.
        """
        if service not in CREDENTIALS:
            raise KeyError(f"no such credential: {service!r}. It is one of: "
                           f"{', '.join(CREDENTIALS)}.")
        if service == "lua":
            answer = luatoolsauth.check_token(fixauth.lua_token(self.auth_dir))
        elif service == "ryuu_cookie":
            answer = ryuufixes.check(cookie=fixauth.load(self.auth_dir).value)
        elif service == "ryuu_key":
            answer = ryuufixes.check(key=fixauth.ryuu_key(self.auth_dir))
        elif service == "hubcap":
            answer = provider.Hubcap(
                key=fixauth.hubcap_key(self.auth_dir)).check()
        elif service == "upload":
            import upload as upload_mod
            answer = upload_mod.check_token(
                fixauth.upload_token(self.auth_dir))
        else:                              # pragma: no cover -- `CREDENTIALS`
            raise KeyError(f"no probe for {service!r}")
        return {"service": service, **answer}

    def clear_credential(self, service: str) -> dict:
        """Forget one stored secret. Anything it outranks is untouched.

        "Anything it outranks" is the whole point: forgetting a pasted lua.tools
        token leaves a signed-in session alone, and forgetting a Ryuu key leaves
        the cookie alone, because those are two credentials with two lifetimes
        and one `Forget` button must not sign anybody out.
        """
        if service not in CREDENTIALS:
            raise KeyError(f"no such credential: {service!r}. It is one of: "
                           f"{', '.join(CREDENTIALS)}.")
        if service == "lua":
            removed = fixauth.drop_lua_token(self.auth_dir)
        elif service == "ryuu_cookie":
            removed = fixauth.logout(self.auth_dir)
        elif service == "ryuu_key":
            removed = fixauth.drop_ryuu_key(self.auth_dir)
        elif service == "hubcap":
            removed = fixauth.drop_hubcap_key(self.auth_dir)
        elif service == "upload":
            removed = fixauth.drop_upload_token(self.auth_dir)
        else:                              # pragma: no cover -- `CREDENTIALS`
            raise KeyError(f"nothing to clear for {service!r}")
        return {"removed": removed, "service": service,
                "credentials": self.credentials()}

    # -- asking what fixes exist ---------------------------------------

    def fixes_argv(self, game: str, source: str) -> list[str]:
        """The command the browse route runs: one catalogue, read-only.

        **`--dry-run` is what makes the route read-only, and it is structural
        rather than a promise.** With a source flag and no rehearsal, `zaku
        fixes <game> --crakfiles` downloads the archive it finds into the folder
        it was given -- so a page that redraws a panel would be fetching 254 MB
        on a refresh. The rehearsal lists every entry and its obstacle and
        requests no bytes, which is exactly what a panel shows. Writing is the
        job's business, where the operator pressed Fetch.

        `--json` for the same reason: the panel renders one table, and the
        alternative is parsing prose that three catalogues word differently.
        """
        argv = ["fixes", str(game), "--json"]
        flag = FIX_SOURCES[source]["flag"]
        if flag:
            argv.append(flag)
        argv.append("--dry-run")
        return argv

    def fixes(self, game: str, source: str) -> dict:
        """Run that command and answer in one shape, or say why it could not.

        The command's own refusal is the answer when it has one -- an unreachable
        catalogue, a title the store does not know, a name the catalogue does not
        carry -- so this never invents a sentence of its own for a failure the
        tool already describes. Two streams are captured because `--json` goes to
        stdout and every refusal goes to stderr, which is the split the CLI
        documents.
        """
        out, err = io.StringIO(), io.StringIO()
        said = ""
        try:
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = zakuro_cli.main(self.fixes_argv(game, source))
        except SystemExit as exc:
            code, said = 2, str(exc)
        text = out.getvalue().strip()
        payload: dict = {}
        if text.startswith("{"):
            try:
                payload = json.loads(text)
            except ValueError:
                payload = {}
        if not payload or payload.get("ok") is False:
            return {"ok": False, "source": source,
                    "error": (said or err.getvalue().strip() or str(payload.get("error") or "")
                              or f"`zaku fixes` exited {code}")}
        return self._fix_rows(source, payload)

    def _fix_rows(self, source: str, payload: dict) -> dict:
        """One table from three payload shapes, and nothing invented.

        The catalogues really do answer differently: lua.tools sends a release
        with two independent slots, Ryuu sends `applicable` and no build, the two
        link catalogues send a build id, a host and an obstacle. A page with a
        renderer per source would be three places to keep five columns in step,
        and the first one to drift would be the one nobody was looking at. So the
        mapping lives here -- one function, driven by `zaku_check` with a
        recorded body per source -- and a field a catalogue does not carry is
        `""` rather than a guess.
        """
        label = FIX_SOURCES.get(source, {}).get("label", source)
        rows = []
        for fix in payload.get("fixes") or []:
            tags = [t.get("name", "") for t in fix.get("tags") or []]
            rows.append({
                "name": (fix.get("filename") or fix.get("name")
                         or fix.get("title") or ""),
                "build": fix.get("buildid") or fix.get("title") or "",
                "filename": fix.get("filename") or "",
                "size": fix.get("size") or "",
                "host": fix.get("host") or label,
                "badges": [b for b in (fix.get("badges") or tags) if b],
                "slots": [s for s in ("manifest", "fix") if fix.get(f"has_{s}")],
                # lua.tools carries no `applicable`: it says what exists by slot.
                "applicable": bool(fix.get("applicable", True)),
                "obstacle": fix.get("obstacle") or fix.get("refusal") or "",
            })
        return {"ok": True, "source": source, "label": label,
                "game": payload.get("game") or "",
                "appid": payload.get("appid") or "",
                "count": len(rows),
                "usable": sum(1 for r in rows
                              if r["applicable"] and not r["obstacle"]),
                "fixes": rows}

    # -- asking Ryuu to generate something ------------------------------

    def ryuu_request_argv(self, game: str, kind: str, branch: str = "") -> list[str]:
        """The command one `--ryuu-request` runs.

        **Not a `KINDS` entry, and `--dry-run` must never appear in it.** A job
        exists so a bar and a log can be watched; a request is one HTTP call
        answering one sentence, so it is answered while the button is pressed and
        queued nowhere. The argv is built here rather than at the call site for
        the reason the `KINDS` table exists: one place to look, and a check that
        hands it to the real parser.
        """
        argv = ["fixes", str(game), "--ryuu", "--ryuu-request", kind, "--json"]
        if branch.strip():
            argv += ["--ryuu-branch", branch.strip()]
        return argv

    def ryuu_request(self, game: str, kind: str, branch: str = "") -> dict:
        """Ask Ryuu for an update or for a title, and hand back what it said.

        The answer is the command's own `--json` -- `{ok, appid, request, status,
        detail}` -- where `detail` is the service's words untouched. That is the
        whole reason this route exists: "already queued" and "slow down" are
        sentences only the body has, and a page that paraphrased either would be
        guessing at an allowance it has just spent.

        **`game` works for a title the catalogue does not list**, because the
        command asks before it reads the catalogue. Asking the catalogue first
        here would answer "not on Ryuu" to the one question this is for.
        """
        out, err = io.StringIO(), io.StringIO()
        said = ""
        try:
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = zakuro_cli.main(self.ryuu_request_argv(game, kind, branch))
        except SystemExit as exc:
            return {"ok": False, "request": kind, "error": str(exc)}
        text = out.getvalue().strip()
        payload: dict = {}
        if text.startswith("{"):
            try:
                payload = json.loads(text)
            except ValueError:
                payload = {}
        if not payload:
            # The command's own refusal, verbatim -- the same rule `fixes()`
            # follows, and for the same reason: this file does not invent a
            # sentence for a failure the tool already describes.
            said = err.getvalue().strip()
            return {"ok": False, "request": kind,
                    "error": said or f"`zaku fixes` exited {code}"}
        return payload

    # -- starting a run ------------------------------------------------

    def start(self, kind: str, target: str,
              options: dict | None = None) -> jobs.Job:
        """Queue one run and hand back the job immediately."""
        if kind not in KINDS:
            raise KeyError(f"no such thing to run: {kind!r}. "
                           f"It is one of: {', '.join(sorted(KINDS))}.")
        argv = self._argv(kind, target, options or {})
        if kind == "getraw":
            # The target is a paste of pairs, not a path: `Path(target).name`
            # would put the last line of it in the job list. The app id is the one
            # short, stable thing to name the job by.
            name = str((options or {}).get("app_id") or "") or "raw"
            appid = int((options or {}).get("app_id") or 0)
        else:
            name = Path(target).name or target
            appid = 0
        return self.jobs.submit(0, f"{kind} {name}",
                                self._work(kind, argv), appid)

    def _argv(self, kind: str, target: str, options: dict) -> list[str]:
        """The command line for one run.

        Synthesised rather than reimplemented, which is the point of the whole
        file: the argument validation and the safety defaults are the CLI's, so
        a run started here is the run `zaku <kind> <target>` would have done.

        Built from the `KINDS` table rather than by hand so that every flag
        this can emit is declared in one place, and so that `zaku_check` can ask
        the real parser whether it will accept all of them.
        """
        spec = KINDS[kind]
        # Most kinds take the target as a positional. `getraw` does not: its
        # "target" is a list of `depot:manifest` pairs, which is a flag value.
        # `target_flag` is how a kind says so, and its absence is the old
        # behaviour exactly -- `<verb> <target>` for everything that predates it.
        target_flag = spec.get("target_flag")
        if target_flag:
            argv = [spec["verb"], target_flag, str(target)]
        else:
            argv = [spec["verb"], str(target)]
        for key, value in options.items():
            flag = spec["flags"].get(key)
            if flag is not None:
                if value:
                    argv.append(flag[0])
                continue
            value_flag = spec["value_flags"].get(key)
            if value_flag is None:
                continue
            # A list value means a repeatable flag: `--add a --add b`, not
            # `--add [a, b]`. `archive`'s extras arrive as a list from the page
            # and each has to become its own flag, which one `str(value)` would
            # not do -- it would spell the Python list and argparse would take it
            # as one bogus path.
            if isinstance(value, (list, tuple)):
                for item in value:
                    if item not in (None, "", 0, False):
                        argv += [value_flag, str(item)]
                continue
            if value not in (None, "", 0, False):
                argv += [value_flag, str(value)]
        # The kinds that read or write a download are told where it is. **The
        # page may name the folder, and that wins**; with nothing named, the
        # root this server was started with applies rather than whatever the
        # parser's default is.
        #
        # The check is `kind in DOWNLOAD_KINDS`, not `kind in KINDS[kind]
        # ["value_flags"]`, so a kind that declares `out` is still covered and
        # cannot be half-handled by adding the key. And it is one `--out`, never
        # two: the earlier version appended it unconditionally and the page
        # added its own, which left argparse taking the last of two identical
        # flags and nothing able to say so.
        if kind in DOWNLOAD_KINDS and "--out" not in argv:
            argv += ["--out", str(self.root)]
        return argv

    def _work(self, kind: str, argv: list[str]):
        """The callable the job runs, closing over the argv.

        Three things happen in here that are worth naming, because each one was a
        defect in the source this was ported from.
        """

        def run(job: jobs.Job) -> str:
            # Nothing here captures stdout, and that is a decision rather than an
            # omission. It was written, measured and removed: `JobManager._run`
            # already calls `log.set_sink(job.append)`, and every line a run
            # produces goes through `log` -- the only `print` left in the scan
            # path is its `--json` output, which this front end never asks for.
            # A redirect that was supposed to catch `print` was catching nothing,
            # and a guard for it could only be written against a synthetic print
            # rather than against anything the tool does.
            job.set_phase(f"{kind} running")
            code = zakuro_cli.main(argv)
            if code != 0:
                # Not `return f"exited {code}"`: that lands in `result` with the
                # state `done`, so a refused patch is reported as a successful
                # one. See CommandFailed.
                raise SystemExit(
                    f"{kind} exited {code}"
                    + (f" ({EXIT_NEEDS_ATTENTION}: something needs attention)"
                       if code == EXIT_NEEDS_ATTENTION else ""))
            return ""

        return run


    def packages_dir(self) -> Path:
        """Where an uploaded package is kept.

        Under the root rather than in a temp directory, because a package is
        not scratch: it is the thing the operator gave us, and `zaku luatools`
        will be pointed at it again for the next run.
        """
        return Path(self.root) / "packages"

    def upload(self, raw: bytes, name: str) -> str:
        """Write an uploaded package to disk and return its path.

        The filename is reduced to its last component before it is joined. That
        is the whole of the containment: a name of
        `../../windows/system32/x.dll` becomes `x.dll`, and it lands in
        `packages/` either way.
        """
        safe = Path(name or "").name.strip() or "package"
        # `.lua`, `.manifest`, or the `<appid>.zip` the service serves. Anything
        # else is refused by name rather than written and found confusing later.
        if Path(safe).suffix.lower() not in (".lua", ".manifest", ".zip"):
            raise ValueError(
                f"{safe} is not a package. zaku takes a <appid>.lua, a "
                f".manifest, or the <appid>.zip lua.tools serves.")
        if not raw:
            raise ValueError(f"{safe} is empty")
        if len(raw) > MAX_UPLOAD_BYTES:
            raise ValueError(
                f"{safe} is {len(raw):,} bytes; the limit is "
                f"{MAX_UPLOAD_BYTES:,}. A package is a lua or a manifest -- the "
                f"depots themselves are downloaded, not uploaded.")
        target = self.packages_dir() / safe
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(raw)
        except OSError as exc:
            raise ValueError(f"could not write {target}: {exc}") from None
        return str(target)


    def add_library(self, raw: str) -> dict:
        """Remember a folder the interface was pointed at, or say why not.

        **The library is a record of what this machine fetched, and nothing
        else**, which is the right rule and the reason a panel could not see
        the games already on disk. Adding a folder writes an entry with no
        depots and no sizes, and `library.latest()` will show it as such.

        A refusal is a `ValueError` naming which of the two mistakes it was: a
        path that does not exist and a path that is a file are different, and
        a bare "no such folder" is not an answer to either.

        It lives on `Server` rather than in the request handler because there
        are two front ends: the page posts to the route and `zaku tui` calls
        this. A rule written once in the handler and once in the terminal is
        the second copy this file opens by warning about.
        """
        raw = (raw or "").strip()
        if not raw:
            raise ValueError("no path given")
        target = Path(raw).expanduser()
        if not target.exists():
            raise ValueError(f"{target} does not exist")
        if not target.is_dir():
            raise ValueError(f"{target} is a file, not a folder")
        entry = library.Entry(
            name=target.name,
            dest=str(target),
            fetched_at=buildinfo_mod.now(),
            tool_version="added by hand")
        library.append(entry)
        return {"added": entry.name, "dest": entry.dest}


class Handler(BaseHTTPRequestHandler):
    server_version = "zaku"
    app: Server = None            # set by serve()

    # -- plumbing ------------------------------------------------------

    def log_message(self, *_args):
        pass                       # the job log is the log

    def _send(self, code: int, body: bytes, ctype: str,
              extra: dict | None = None):
        self.send_response(code)
        self.send_header("Content-Security-Policy", CSP)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        for key, value in (extra or {}).items():
            self.send_header(key, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, data, code: int = 200):
        self._send(code, json.dumps(data, indent=2).encode("utf-8"),
                   "application/json; charset=utf-8",
                   {"Cache-Control": "no-store"})

    def _authorised(self, *, from_query: bool = False) -> bool:
        """Is this request allowed to do anything?

        `from_query` is for the event stream and nothing else. A browser's
        `EventSource` cannot set an `Authorization` header -- there is no
        argument for one -- so a token in the header means the stream 401s and
        every progress tick falls back to polling, silently, forever. Taking the
        token from the query string for that one route makes SSE work.

        The cost is a credential in a URL, where it lands in browser history and
        in any proxy log between here and loopback. It is accepted because the
        alternative is cookie auth, which is more machinery than a loopback-only
        tool should carry, and because this is recorded rather than discovered.
        Design.md, "the port source and the seven defects not to copy".
        """
        token = self.app.token
        if not token:
            return True
        given = self.headers.get("Authorization", "")
        if given.startswith("Bearer "):
            given = given[7:]
        if from_query:
            query = urllib.parse.parse_qs(
                urllib.parse.urlparse(self.path).query)
            given = (query.get("token") or [""])[0] or given
        if given != token:
            self._send(401, b"a token is needed: send Authorization: Bearer <token>",
                       "text/plain; charset=utf-8",
                       {"WWW-Authenticate": 'Bearer realm="zaku"'})
            return False
        return True

    def _body(self) -> dict:
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        if not length:
            return {}
        try:
            return json.loads(self.rfile.read(length).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return {}

    # -- routes --------------------------------------------------------

    def do_GET(self):
        path = urllib.parse.urlparse(self.path).path
        # The event stream is authorised from the query string; everything else
        # from the header. See `_authorised`.
        if not self._authorised(from_query=path.endswith("/events")):
            return
        if path in ("/", "/index.html"):
            return self._static("index.html")
        if path.startswith("/static/"):
            return self._static(path[len("/static/"):])
        if path == "/api/status":
            return self._json(self._status())
        if path == "/api/check-folder":
            return self._json(self._check_folder())
        if path == "/api/library":
            return self._json(self._library())
        if path == "/api/fixes":
            return self._fixes()
        if path == "/api/jobs":
            return self._json([j.to_dict() for j in self.app.jobs.all()])
        if path.startswith("/api/jobs/"):
            rest = path[len("/api/jobs/"):]
            if rest.endswith("/events"):
                return self._events(rest[:-len("/events")])
            return self._job(rest)
        self._json({"error": "no such route"}, 404)

    def do_HEAD(self):
        self.do_GET()

    def do_POST(self):
        if not self._authorised():
            return
        path = urllib.parse.urlparse(self.path).path
        if path == "/api/jobs":
            return self._start()
        if path.startswith("/api/jobs/") and path.endswith("/cancel"):
            job_id = path[len("/api/jobs/"):-len("/cancel")]
            ok = self.app.jobs.cancel(job_id)
            return self._json({"cancelled": ok}, 202 if ok else 409)
        if path == "/api/jobs/clear":
            return self._json({"cleared": self.app.jobs.clear_finished()})
        if path == "/api/credential":
            return self._credential()
        if path == "/api/credential/test":
            return self._credential_test()
        if path == "/api/credential/clear":
            return self._credential_clear()
        if path == "/api/ryuu/request":
            return self._ryuu_request()
        if path == "/api/upload":
            return self._upload()
        if path == "/api/library":
            return self._add_library()
        if path == "/api/targets":
            return self._targets()
        self._json({"error": "no such route"}, 404)

    def _targets(self):
        """Split a box of ids or names into the jobs it is asking for.

        **The page asks, rather than splitting in JavaScript**, because the
        terminal splits the same box and two implementations of one rule is how
        they came to disagree: the page turned `Hollow Knight` into two jobs and
        the terminal did not. `POST` rather than `GET` because a name may carry a
        `&` or a `?`, and a query string would need escaping to hand over text
        this file then unescapes.
        """
        return self._json({"targets": split_targets(
            str(self._body().get("text") or ""))})

    def _add_library(self):
        """Remember a folder the page was pointed at, so it appears in Games.

        **The library is a record of what this machine fetched, and nothing
        else**, which is the right rule and the reason the panel could not see
        the games already on disk. Adding a folder here writes an entry with no
        depots and no sizes, and `library.latest()` will show it as such.

        It refuses a path that is not a directory, and says which of the two it
        was: a path that does not exist and a path that is a file are different
        mistakes and a bare "no such folder" is not an answer to either.
        """
        try:
            answer = self.app.add_library(str(self._body().get("path") or ""))
        except ValueError as exc:
            return self._json({"error": str(exc)}, 400)
        return self._json(answer, 201)

    def _upload(self):
        """Take a `.lua`, a `.manifest` or a package zip from the page.

        The body is the raw file and the name rides in the query string, so
        there is no multipart parser here. That is a deliberate choice: the
        alternative is a dependency or a few dozen lines of boundary handling to
        carry a file that is at most a few kilobytes, and `fetch()` can post a
        `File` as a body directly.
        """
        length = int(self.headers.get("Content-Length") or 0)
        if length > MAX_UPLOAD_BYTES:
            # Refused before the body is read, so an oversized upload is never
            # held in memory to find out that it is too big.
            return self._json({"error":
                               f"that is {length:,} bytes; the limit is "
                               f"{MAX_UPLOAD_BYTES:,}"}, 413)
        raw = self.rfile.read(length) if length else b""
        name = urllib.parse.parse_qs(
            urllib.parse.urlparse(self.path).query).get("name", [""])[0]
        try:
            path = self.app.upload(raw, name)
        except ValueError as exc:
            return self._json({"error": str(exc)}, 400)
        except SystemExit as exc:
            return self._json({"error": str(exc)}, 400)
        return self._json({"path": path,
                           "name": Path(path).name,
                           "bytes": len(raw)}, 201)

    def _start(self):
        body = self._body()
        kind = str(body.get("kind") or "")
        options = body.get("options") or {}
        try:
            # One target, or a list. A list is how a whole library is started:
            # every one becomes a queued job and the manager runs a few at a
            # time, so submitting forty is forty jobs in order rather than forty
            # patches at once against the same disk.
            targets = body.get("targets")
            if isinstance(targets, list) and targets:
                started = [self.app.start(kind, str(t), options).to_dict()
                           for t in targets]
                return self._json({
                    "started": len(started),
                    "max_running": self.app.jobs.max_running,
                    "jobs": started,
                }, 202)
            job = self.app.start(kind, str(body.get("target") or ""), options)
        except KeyError as exc:
            return self._json({"error": str(exc)}, 400)
        except (TypeError, ValueError) as exc:
            return self._json({"error": f"not a usable request: {exc}"}, 400)
        except SystemExit as exc:
            # The tool's own "stop with a message" path. BaseException, so an
            # `except Exception` would miss it and the client would get a closed
            # socket instead of the reason.
            return self._json({"error": str(exc)}, 400)
        except Exception as exc:                       # noqa: BLE001
            return self._json({"error": f"{type(exc).__name__}: {exc}"}, 500)
        return self._json(job.to_dict(), 202)

    # -- handlers ------------------------------------------------------

    def _status(self):
        """What the page needs to draw the header and the RHYTHM dial."""
        return self.app.status()

    def _check_folder(self):
        """Whether a folder the page typed would be refused, and why.

        **The page may not decide this for itself.** The rule for a folder that
        would refuse a download -- a Steam library, or a folder inside one -- is
        `guard_destination`'s, and it is the same rule a run will apply. A page
        that carried its own copy of that rule would offer the
        `--allow-in-steam-library` checkbox on folders that do not need it, or
        hide it on the one that does, and either way the operator meets the
        refusal after the click rather than before it.

        So the page asks this route, which asks the real guard through
        `Server.folder_answer`. The answer is the refusal code the tool would
        print, or nothing when the folder is fine. It is a `GET` with the path in
        the query string, because the only thing being done is a question.
        """
        raw = urllib.parse.parse_qs(
            urllib.parse.urlparse(self.path).query).get("path", [""])[0].strip()
        return self.app.folder_answer(raw)

    def _credential(self):
        """Take one secret from the page, store it, and answer the new state.

        A `POST` with both the service and the value in the **body**, never the
        query string: a credential in a URL lands in browser history and in any
        access log in front of the socket, which is the same reason the event
        stream is the only route that takes one that way -- and there it is the
        job's token, not a third party's.
        """
        body = self._body()
        service = str(body.get("service") or "").strip().lower()
        value = str(body.get("value") or "")
        if not service:
            return self._json({"error": "a service is required: "
                                        f"{', '.join(CREDENTIALS)}"}, 400)
        try:
            answer = self.app.store_credential(service, value)
        except KeyError as exc:
            return self._json({"error": exc.args[0]}, 400)
        except (OSError, ValueError) as exc:
            return self._json({"error": str(exc)}, 400)
        return self._json(answer, 201)

    def _credential_test(self):
        """Ask the service whether one stored secret works.

        A `POST` because it makes the service do something -- one authenticated
        request -- rather than answering a question about this machine. Nothing is
        written and nothing is downloaded; a `GET` would invite a proxy to cache
        the answer, which for a credential is a stale verdict at best.
        """
        service = str(self._body().get("service") or "").strip().lower()
        try:
            return self._json(self.app.test_credential(service))
        except KeyError as exc:
            return self._json({"error": exc.args[0]}, 400)
        except (OSError, ValueError) as exc:
            return self._json({"error": str(exc)}, 400)

    def _credential_clear(self):
        """Forget one stored secret. The body names which, and nothing else."""
        service = str(self._body().get("service") or "").strip().lower()
        try:
            answer = self.app.clear_credential(service)
        except KeyError as exc:
            return self._json({"error": exc.args[0]}, 400)
        except OSError as exc:
            return self._json({"error": str(exc)}, 400)
        return self._json(answer)

    def _fixes(self):
        """What one of the four fix catalogues publishes for one title.

        A `GET` because the only thing being done is a question -- and the
        command it asks is given `--dry-run`, so the question cannot become a
        download (`Server.fixes_argv`). The source is validated here rather than
        inside the command because an unknown one is a caller's mistake, not one
        of the zero or more services being down.
        """
        query = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
        game = (query.get("game") or [""])[0].strip()
        source = ((query.get("source") or ["lua"])[0] or "lua").strip().lower()
        if not game:
            return self._json(
                {"error": "a game is required: /api/fixes?game=<appid or name>"},
                400)
        if source not in FIX_SOURCES:
            return self._json(
                {"error": f"no such fix source: {source!r}. It is one of: "
                          + ", ".join(FIX_SOURCES)}, 400)
        return self._json(self.app.fixes(game, source))

    def _ryuu_request(self):
        """Ask Ryuu to generate something: an update, or a title it does not list.

        **A `POST`, because it is an action**, and one of a rate-limited
        allowance: on a `GET` the panel would spend requests every time it
        redrew, which is the defect `_fixes`'s `--dry-run` exists to prevent on
        the other side. The kind is validated here rather than inside the command
        for the reason the source is in `_fixes`: an unknown one is a caller's
        mistake, not one of the services being down.

        `branch` is `requestbranch`'s one argument, and it is a name the operator
        has and the catalogue does not: the panel draws a field beside the third
        button and keeps the button disabled until something is in it. A caller
        posting `branch` with no name is refused here rather than handed to the
        command, for the reason an unknown kind is -- it is a mistake in the
        request, not an answer from the service.
        """
        body = self._body()
        game = str(body.get("game") or "").strip()
        kind = str(body.get("request") or "").strip().lower()
        branch = str(body.get("branch") or "").strip()
        if not game:
            return self._json(
                {"error": "a game is required: POST {game, request, branch?}"}, 400)
        if kind not in ryuufixes.REQUEST_PATHS:
            return self._json(
                {"error": f"no such request: {kind!r}. It is one of: "
                          + ", ".join(ryuufixes.REQUEST_PATHS)}, 400)
        if kind == "branch" and not branch:
            return self._json(
                {"error": "a branch ask needs a branch name: POST {game, "
                          "request: \"branch\", branch: NAME}"}, 400)
        return self._json(self.app.ryuu_request(game, kind, branch))

    def _library(self):
        """The games this machine has fetched, or a reason there are none.

        The whole body is inside the try on purpose. Anything that escapes a
        request handler does not produce an error page -- the connection is
        closed and the browser reports a network failure, which is why "cannot
        load the library" would say nothing about what went wrong. A handler that
        always answers something is worth a great deal more than one that is
        usually right.
        """
        try:
            rows = library.latest()
            entries = []
            for appid, entry in rows.items():
                row = entry.to_dict()
                # Whether the folder is *still there*. The library is a record
                # of downloads, not a promise that they exist, and `zaku library
                # --paths` says so for the reason that it is the question that
                # actually bites: a Steam tidy moves or removes a game, and a
                # page offering to patch a path that is not there is offering
                # something that cannot work.
                dest = str(row.get("dest") or "")
                entries.append({
                    "appid": appid,
                    "name": row.get("name") or "",
                    "dest": dest,
                    "there": bool(dest) and Path(dest).is_dir(),
                    "size_on_disk": row.get("size_on_disk") or 0,
                    "branch": row.get("branch") or "",
                    "fetched_at": row.get("fetched_at") or "",
                    "fix": row.get("fix") or {},
                })
            entries.sort(key=lambda r: (not r["there"], r["name"], r["appid"]))
            return {"count": len(entries), "entries": entries}
        except (Exception, SystemExit) as exc:            # noqa: BLE001
            return {"error": str(exc) or type(exc).__name__}

    def _job(self, job_id: str):
        job = self.app.jobs.get(job_id)
        if job is None:
            return self._json({"error": "no such job"}, 404)
        return self._json(job.to_dict())

    def _events(self, job_id: str):
        """Server-sent events for one job.

        Sends the state on connect and then only when it changes, so an idle
        job costs nothing and a progress bar updates without polling.

        **The reading itself is `jobs.stream`, not a loop of this route's own.**
        It wakes on a line rather than on the clock, and the interval in it is
        only the ceiling for the numbers that move without one -- so a log line
        reaches the page when it is written instead of up to 400 ms later. The
        terminal's runs view reads the same generator, which is what keeps the two
        front ends from disagreeing about what a job is doing.
        """
        job = self.app.jobs.get(job_id)
        if job is None:
            return self._json({"error": "no such job"}, 404)
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Content-Security-Policy", CSP)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "keep-alive")
        self.end_headers()
        try:
            for state in jobs.stream(job):
                self.wfile.write(f"data: {json.dumps(state)}\n\n".encode("utf-8"))
                self.wfile.flush()
            # Ending the stream has to end the socket with it. The
            # Connection header above says keep-alive but is only
            # advisory: close_connection is set from the *request*, and
            # an HTTP/1.1 request without "Connection: close" leaves it
            # False. So returning here used to leave the socket open
            # with the client still waiting for the stream to finish.
            # A browser's EventSource does not notice -- it reconnects
            # on its own -- but any script reading to the end hangs
            # until it times out, which is the client the plain JSON
            # routes are for.
            #
            # `jobs.stream` ends on the terminal state, so there is no
            # check for one here: the loop below cannot leave the socket
            # open for a job that is still running.
            self.close_connection = True
        except (BrokenPipeError, ConnectionResetError, OSError):
            return                        # the browser went away; fine

    def _static(self, name: str):
        # Resolved and checked inside STATIC: a name from the URL must not be
        # able to walk out of it.
        target = (STATIC / name).resolve()
        try:
            target.relative_to(STATIC.resolve())
        except ValueError:
            return self._send(403, b"no", "text/plain")
        if not target.is_file():
            return self._send(404, b"not found", "text/plain")
        ctype = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype == "application/javascript":
            ctype += "; charset=utf-8"
        self._send(200, target.read_bytes(), ctype, {"Cache-Control": "no-cache"})


def serve(host: str = "127.0.0.1", port: int = DEFAULT_PORT, token: str = "",
          root: str | None = None, max_running: int = 0) -> None:
    Handler.app = Server(token=token, root=root, max_running=max_running)
    httpd = ThreadingHTTPServer((host, port), Handler)
    httpd.daemon_threads = True
    where = f"http://{host}:{httpd.server_address[1]}/"
    print(f"zaku on {where}", flush=True)
    print(f"  depots land in {Handler.app.root}", flush=True)
    if not token:
        print("  no token set, so anything that can reach this address can "
              "patch games", flush=True)
    if host not in ("127.0.0.1", "localhost", "::1"):
        print(f"  bound to {host}, which is every interface -- set a token if "
              f"this is not a machine only you can reach", flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nstopping", flush=True)
    finally:
        httpd.server_close()


def _main(argv: list[str] | None = None) -> int:
    """`python zaku_webapp.py`, for the app-mode launcher.

    `zaku web` is the supported route and is what this normally gets started
    by. This exists so `zaku-ui.cmd` has something to point at that does not
    have to know about the CLI's argument parser.
    """
    import argparse

    parser = argparse.ArgumentParser(
        prog="zaku_webapp",
        description="serve the zaku interface on loopback")
    parser.add_argument("--host", default="127.0.0.1",
                        help="address to bind (default: loopback only)")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT,
                        help=f"port to bind, 0 for any free one "
                             f"(default: {DEFAULT_PORT})")
    parser.add_argument("--token", default=os.environ.get("ZAKU_TOKEN", ""),
                        help="require this token; $ZAKU_TOKEN otherwise")
    # `--out`, not `--root`, because `load_config` maps the config file's `root`
    # onto the dest `out` and `build_parser` applies that default to every
    # parser it builds. A flag spelled anything else is never reached by the
    # injection, so the running server and every command line on this machine
    # would disagree about where a download lands -- silently, and with
    # gigabytes involved. `zaku-ui.cmd` runs this path, not the subcommand.
    parser.add_argument("--out", default=str(zakuro_cli.DEFAULT_ROOT),
                        help="where downloads should be told to go "
                             "(default: the same root the command line uses)")
    args = parser.parse_args(argv)
    serve(host=args.host, port=args.port, token=args.token,
          root=args.out or None)
    return 0


if __name__ == "__main__":
    raise SystemExit(_main())