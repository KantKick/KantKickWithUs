"""Prove each new fixes check can go red, by reverting the fix it guards.

A check that cannot fail is worse than no check (PROJECT.md, rule 1). This
mutates one behaviour at a time, runs only the fixes half, and reports which
check names fired. A mutation that leaves the suite green is a check that is not
looking at what it claims to.

Run:  python _redability.py
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import zaku_scratch  # noqa: E402

CHECKS: list[tuple[str, bool]] = []


def _record(name: str, passed: bool, detail: str = "") -> None:
    CHECKS.append((name if not detail else f"{name} [{detail}]", bool(passed)))


# Every remote request a run tried to make, once each, in order. Read after a
# baseline and printed, so "the suite is offline" is a number rather than a
# claim -- it was false: a green baseline made **67** requests to
# store.steampowered.com, lua.tools, manifest.luastools.xyz and
# hubcapmanifest.com before this existed.
REFUSED: list[str] = []

# **The one line the measuring child prints before any check name.** The parent
# reads the child's stdout for the substring a mutation is supposed to fire; a
# child that dies on the way prints nothing, and "nothing fired" was reported as
# "the check cannot fail" -- which is the worst verdict this driver can give and
# looks identical to a genuinely blind check. This prefix is what makes a suite
# that ran and passed distinguishable from a child that never got there.
_RAN_PREFIX = "## ran "

# What `urlopen` is still allowed to reach. The web seam starts a real server on
# a loopback port and fetches its own page, which is local I/O and not a network
# dependency; everything else is somebody's server and a 20-second timeout.
_LOCAL_HOSTS = ("127.0.0.1", "localhost", "[::1]", "::1")


@contextlib.contextmanager
def _offline():
    """Refuse every request that leaves this machine, for the length of a run.

    **The baseline hung on the store, and the hang was arithmetic.** The checks
    reach the live services in a dozen places -- `steamapi.search` from the
    autopatch, interface and fix-queue seams, `gamefixes.listings()` from the
    fetch harnesses, the lua.tools and hubcap endpoints from the link seams --
    and every one of those calls carries `TIMEOUT = 20`. A green baseline made
    67 such calls here; on a machine whose network blackholes rather than
    refuses, 67 x 20 s is twenty-two minutes, the driver's own 600 s child
    timeout fires first, and the sweep dies at the baseline with a marker left
    in the tree. That is `PLAN.md` 0.1's original defect, arriving from a third
    direction: a measurement that could not run.

    So the driver measures a tree with no network, deliberately. A remote call
    raises `URLError` immediately, which is the failure every one of those call
    sites already handles -- `steamapi._get_text` logs and returns `None`,
    `gamefixes._get` raises `Unreachable`, both of which the checks assert on. A
    loopback request is let through, because the web seam serves on 127.0.0.1 and
    that is the thing under test rather than a dependency.

    The cost is stated rather than hidden: a check whose **pass** depends on a
    live answer cannot be measured here, and would be flaky in a sweep anyway.
    `REFUSED` records what was asked for, so the count is visible per run instead
    of being assumed zero.
    """
    real = urllib.request.urlopen

    def refuse(request, *args, **kwargs):
        url = getattr(request, "full_url", None) or str(request)
        if not any(host in url for host in _LOCAL_HOSTS):
            REFUSED.append(url)
            raise urllib.error.URLError(f"the driver runs offline: {url}")
        return real(request, *args, **kwargs)

    urllib.request.urlopen = refuse
    try:
        yield
    finally:
        urllib.request.urlopen = real


def run_fixes_checks() -> list[tuple[str, bool]]:
    """Import fresh and run only `fixes_check`, so module-level state resets.

    A mutation that makes the code **raise** counts as red, and loudly: a crash
    is a stronger signal than a failed assertion, and letting it escape would
    abort the whole run and silently skip every mutation after it.

    **`batch` and `zakuro_cli` are on the reset list too, and leaving them off
    makes eleven mutations blind.** They were not named here when this was first
    written, because nothing in `fixes_check` imported them; the chain checks
    added both, and a cached `batch` means the mutated file is never read -- every
    check passes against the unmutated module and the mutation is reported as
    "nothing fired at all". That is the worst report this driver can give, because
    it looks exactly like a check that cannot fail.
    **`fixauth` and `ryuufixes` are on the reset list, and the reason is the
    one above generalised.** A module that is not popped stays cached, so the
    mutated source is never read and every check passes against the unmutated
    one -- reported as "nothing fired at all", which looks exactly like a check
    that cannot fail.

    **`buildinfo` and `buildinfo_check` are here for the same reason, and
    `buildinfo_check` is the more important of the two.** A check module that is
    not popped is not merely stale, it is *absent*: `zaku_check.run` would call
    the copy already in memory, which was imported before the mutation, and every
    one of its checks would pass against the unmutated source. The first version
    of this list left both off and every mutation aimed at the build record would
    have reported "nothing fired" while looking like a rigorous suite.
    """
    del CHECKS[:]
    del REFUSED[:]
    # `luatoolsauth` joins the list for the token route, and it joins for the
    # reason the rest of this list exists: a module that is not popped stays
    # cached, so a mutation aimed at it is measured against the *unmutated*
    # source and every check passes. The symptom is "nothing fired at all",
    # which is indistinguishable from a blind check -- which is how this file
    # has twice reported a rigorous suite while testing nothing.
    for name in ("fixes_check", "gamefixes", "fixrecord", "fixapply", "fixjournal",
                 "batch", "zakuro_cli", "jobs", "fixauth", "ryuufixes",
                 "luatoolsauth",
                 "buildinfo", "buildinfo_check",
                  # `zaku_check` and `plan` join the list for the platform
                  # mutations. `plan` is the mutated file, so it has to be popped
                  # for the new source to be read; `zaku_check` carries the
                  # `_platform_checks` seam they are measured through. Without
                  # both, a `plan.py` mutation passes against the module already
                  # in memory and reports "nothing fired at all".
                  #
                  # `fetch` and `cdn` join it for the job-binding mutations. `fetch`
                  # is the mutated file, and `zaku_check._fetch_job_checks` is the
                  # seam they are measured through -- a mutation of `fetch.py` that
                  # is not popped would be read against the copy already imported,
                  # and one that is popped but not *called* is the "nothing fired at
                  # all" case documented above.
                  "plan", "zaku_check", "fetch", "cdn", "fix", "library",
                    # `gmrc` joins it for the request-code route. It is the module
                    # the mutations aim at, so it has to be popped for the new
                    # source to be read -- and it is popped *with* `cdn`, because
                    # `gmrc` imports it, and a `cdn` that stays cached is a `gmrc`
                    # measured against the unmutated primitives.
                    "gmrc",
                    # `goldberg` and `authtime` join it for the interface
                    # mutations, and `autopatch` for its own: a second deployment
                    # is measured by `zaku_check._autopatch_checks`, and a
                    # mutation of it that is not popped reads the copy already in
                    # memory and reports "nothing fired at all".
                    "goldberg", "authtime", "autopatch",
                    # `zaku_webapp` joins it for the fix-panel mutations. It is
                    # the module they edit, and `zaku_check._fetch_job_checks`
                    # is the seam they are measured through -- a mutation of it
                    # that is not popped reads the copy already imported and
                    # reports "nothing fired at all", which is the failure this
                    # list exists to make impossible.
                    "zaku_webapp"):
        sys.modules.pop(name, None)
    import fixes_check  # noqa: PLC0415
    import buildinfo_check  # noqa: PLC0415
    import zaku_check  # noqa: PLC0415

    # **Both check modules are called, and popping them from `sys.modules` is not
    # the same thing as calling them.** Eleven of the thirteen mutations added
    # with the build record reported NOT RED with a perfectly correct reset list
    # -- `buildinfo` and `buildinfo_check` were both popped, so the mutated source
    # *was* being read, and every check still passed. The cause was one line
    # above: this driver called `fixes_check._checks` and nothing else, so
    # `buildinfo_check`'s checks never ran at all and there was nothing for a
    # mutation of `buildinfo.py` or `fixapply.py` to fail.
    #
    # A reset list prevents a *stale* module. It cannot make an *uncalled* one
    # run. Both halves are needed, and the symptom of getting only one is
    # "nothing fired at all" -- indistinguishable, from the output alone, from a
    # check that genuinely cannot fail.
    #
    # **`zaku_check._platform_checks` is called here for the same reason.**
    # Five mutations aimed at `plan.os_matches` reported NOT RED with nothing
    # fired, because this driver runs `fixes_check` and `buildinfo_check` and
    # nothing else -- `zaku_check.run()` holds the other 1071 checks and was
    # never entered. The seam exists so one function can be called without
    # dragging in a suite that wants a checkout and a Steam install.
    for module in (fixes_check, buildinfo_check):
        try:
            with _offline():
                module._checks(_record)
        except BaseException as exc:                       # noqa: BLE001
            CHECKS.append((f"CRASH {type(exc).__name__}: {exc}", False))
    # **`BaseException`, not `Exception`, from here down.** This codebase signals
    # everything the user should read with `SystemExit`, so a seam that reaches one
    # unhandled aborts `run_fixes_checks` outright -- the subprocess prints nothing,
    # the driver reports "nothing fired at all", and that is indistinguishable from a
    # check that cannot fail. It is not a theory: the four `zakuro_cli` config
    # mutations all reported "nothing fired at all" for exactly this reason, because
    # `cmd_config`'s "refuses to overwrite" guard raises `SystemExit` and the
    # wrapper let it through. A crashing mutation is red, and the loudest possible
    # red is fine; silently losing the other 130 checks is not.
    for seam, label in ((zaku_check._scratch_checks, "scratch"),
                          # The temp-dir runner and the residue sweep. Its own seam
                          # because the `zaku_scratch` mutation reported NOT RED with
                          # nothing fired at all while these checks lived inline in
                          # `run()`: the driver calls seams, and an inline check is
                          # not one.
                        (zaku_check._platform_checks, "platform"),
                        (zaku_check._manifest_source_checks, "manifestsource"),
                        (zaku_check._keypool_checks, "keypool"),
                        (zaku_check._fetch_job_checks, "fetchjobs"),
                          # The completed-depot record under `--out`. Its own seam
                          # because the claims are about a file on disk and about
                          # `run_one` skipping a depot *before* it starts a
                          # process: the `fetchjobs` seam stubs the same
                          # downloader and watches phases, so a record that
                          # matched on the depot id rather than the build, or a
                          # skip that ignored `--validate`, leaves every check in
                          # it green.
                        (zaku_check._checkpoint_checks, "checkpoint"),
                          # The stall watch, which stops a child that produces
                          # nothing for two minutes and retries the depot. Its own
                          # seam because the claims are about wall clock and about
                          # a kill that must **not** happen -- a child writing
                          # without printing, and one hashing what is already on
                          # disk -- and both are measured by running real child
                          # processes with the timeout shortened.
                        (zaku_check._watchdog_checks, "watchdog"),
                        (zaku_check._fix_queue_checks, "fixjobs"),
                          # What `zaku fix` prints, and the one line it must not
                          # print. Its own seam because the mutation target is
                          # `zakuro_cli._fix_text`, a pure function over
                          # `Outcome` values: every check in it constructs the
                          # four states rather than building a game, and the
                          # `fixjobs` seam cannot see a printer it never calls.
                          (zaku_check._fix_render_checks, "fixrender"),
                        (zaku_check._guard_refusal_checks, "guard"),
                        (zaku_check._config_home_checks, "confighome"),
                          # The SteamCMD install path: the archive and the
                          # installed binary are chosen by platform, and a
                          # wrong-platform one is refused by name. Its own seam
                          # because the claim is that BOTH platform branches do
                          # the right thing, which is only checkable by forcing
                          # `os.name` -- a seam that reads the host's cannot see
                          # the branch this machine does not run.
                          (zaku_check._steamcmd_install_checks, "steamcmdinstall"),
                          # The page's own controls and the server data that
                          # fills them. Its own seam because the claim is about
                          # `static/index.html` -- text on disk -- and the
                          # server's `/api/status`, and the seam that checks the
                          # argv a request becomes never reads either. An option
                          # the page offers but never sends is invisible to a
                          # check that only asks whether `_argv` builds it.
                          (zaku_check._web_page_checks, "webpage"),
                          # `zaku getraw`: two numbers pasted in, turned into the
                          # same DepotDownloaderMod argv every other route builds,
                          # with no lua and no `plan.build_plan`. Its own seam
                          # because the route's whole point is the path it does
                          # *not* take -- a mutation that quietly reintroduced a
                          # `Package` or a lua lookup would still fetch the right
                          # build and go green under a seam that only watched the
                          # download.
                          (zaku_check._getraw_checks, "getraw"),
                          # `zaku verify` without steamcmd: a folder with its own
                          # build record must verify without `load_appinfo` ever
                          # being called. Its own seam because every claim is an
                          # absence -- a dependency not reached -- and it can only
                          # be measured by making the dependency raise, which a
                          # seam sharing a fixture with the app-info paths cannot
                          # do.
                          (zaku_check._verify_checks, "verify"),
                          # The credit a patched folder carries. Its own seam
                          # because the file shares `Zakuinfo.txt` with `fetch`'s
                          # build record, and the failure that matters is a
                          # credit that works while damaging that record.
                          (zaku_check._attribution_checks, "attribution"),
                        (zaku_check._library_checks, "library"),
                        (zaku_check._provider_checks, "provider"),
                        (zaku_check._auto_checks, "auto"),
                          # `steam_interfaces.txt`: which names a scan finds, and
                          # whether the file is written at all. A seam of its own
                          # because these are the checks that say whether a patch
                          # is whole, and eleven titles were patched against a
                          # list of nine interface versions for a week.
                          (zaku_check._interface_checks, "interface"),
                          # `main()` called twice in a process. The quiet flag it
                          # leaked was invisible at a terminal and cost four
                          # `fixes --fetch` checks their capture.
(zaku_check._cli_reuse_checks, "clireuse"),
                          # The small patcher, `zaku autopatch`.
                          (zaku_check._autopatch_checks, "autopatch"),
                          # The delegation, `zaku autopatch --patcher
                          # zakuro-tool`: the search, the argument line, the
                          # adoption, the scrub, the order of the repair.
                          (zaku_check._zakurotool_checks, "zakurotool"),
                          # A crack for a game that is never written to.
                          (zaku_check._crack_export_checks, "crackexport"),
                          # The vendored RUNE payload: pinned, whole, and unable to
                          # fetch a replacement for itself. Its own seam because
                          # the claims are about bytes on disk -- a mutation that
                          # stops the hash check cannot be seen by a seam whose
                          # fixture never hashes anything.
                          (zaku_check._rune_checks, "rune"),
                          # The RUNE backend through `autopatch`: the argument
                          # line, the refusals, and the two things it must not do
                          # to a RUNE patch.
                          (zaku_check._rune_backend_checks, "runebackend"),
                          # `zaku fix --drm steamstub`: the proxy deployment, and
                          # the ways it must decline rather than write.
                          (zaku_check._steamstub_checks, "steamstub"),
                          # The patcher with nothing to ask about: an app id and a
                          # DLC list read off the folder and the store. Its own
                          # seam because every claim in it is about an absence --
                          # a folder that declares nothing, a library that must
                          # yield no id, a DLC whose name is not there -- and a
                          # seam sharing a fixture with the patching seams cannot
                          # state an absence it laid out itself.
                            # `_onlinefix_checks` joins the list because the
                          # mutation above aims at `onlinefix.install`. Without
                          # it the driver calls every seam but this one, the
                          # mutated install is never exercised, and the summary
                          # says "nothing fired at all" -- the exact confusion
                          # this section's own comments are about.
                          # The cs.rin.ru browser. Its own seam because its
                          # claims are about phpBB's markup and about a refusal
                          # that has to name a credential -- neither of which a
                          # seam holding a fixture for another site can state.
                          (zaku_check._csrin_checks, "csrin"),
                          # The download queue. Separate from `csrin` because the
                          # engine choice and the batch file are claims about
                          # *this* tool, not about the board it was pointed at.
                          (zaku_check._dlm_checks, "dlm"),
                        (zaku_check._onlinefix_checks, "onlinefix"),
                        (zaku_check._autocrack_checks, "autocrack"),
                          # The terminal front end. Its own seam because the
                          # claims are about a *frame* -- exact width at every
                          # size, a bar that is not full at 0.999, one rule about
                          # which key opens a field -- and none of them can be
                          # seen from a seam that renders nothing.
                          (zaku_check._upload_checks, "upload"),
                          (zaku_check._tui_checks, "tui")):
        try:
            with _offline():
                seam(_record)
        except BaseException as exc:                       # noqa: BLE001
            CHECKS.append((f"CRASH {label} {type(exc).__name__}: {exc}", False))
    return list(CHECKS)


# (label, file, old, new, a substring the guard check must contain)
MUTATIONS = [
    (
        "origrid: the completion names no parts, so the session is finished with "
        "nothing the storage node can assemble and the file it serves is short",
        "upload.py",
        "    done = call(\"complete\", {\"fileId\": file_id, \"uploadId\": upload_id,\n"
        "                             \"parts\": named})",
        "    done = call(\"complete\", {\"fileId\": file_id, \"uploadId\": upload_id,\n"
        "                             \"parts\": []})",
        "upload: the completion names every part with the ETag its PUT "
        "answered",
    ),
    (
        "upload: every part is sent one at a time, so several in flight is a "
        "flag that changes nothing and a 40 GB archive waits on every round "
        "trip in turn -- which is what the parallelism was added to stop",
        "upload.py",
        "    workers = max(1, min(_clamp_parallel(parallel), len(tasks)))\n",
        "    workers = 1\n",
        "upload: four parts are in flight at once where the host hands out "
        "one URL per part",
    ),
    (
        "upload: the completion names parts in the order they finished rather "
        "than the order they belong in, so a slow part's ETag lands on another "
        "part and the host stores the file with two parts swapped",
        "upload.py",
        "            etags[index] = etag",
        "            etags[len(etags)] = etag",
        "upload: the completion still names the parts in file order",
    ),
    (
        "upload: each part is read into memory whole before it goes out, so "
        "four in flight costs four parts of RAM and a 1 GiB part plan is 4 GiB "
        "before a byte reaches the network",
        "upload.py",
        "        body = _Meter(handle, length,\n"
        "                      (lambda done, _total: progress(offset + done, size))\n"
        "                      if progress else None,\n"
        "                      limit=length)",
        "        body = handle.read(length)\n"
        "        if progress:\n"
        "            progress(offset + length, size)",
        "upload: nothing is sliced into memory",
    ),
    (
        "upload: DropDrive's `last=1` part is sent beside the others, so the "
        "node is told the file is finished while parts are still arriving",
        "upload.py",
        "    _in_parallel([(index, task(index, offset, length))\n"
        "                  for index, offset, length in plan[:-1]], parallel, host.name)\n"
        "    task(*plan[-1])()",
        "    _in_parallel([(index, task(index, offset, length))\n"
        "                  for index, offset, length in plan], parallel, host.name)",
        "upload: DropDrive's parts overlap but the `last=1` part is sent "
        "alone",
    ),
    (
        "dlm: `auto` stops preferring the external engines, so an installed "
        "aria2 is never used and the built-in path is taken every time",
        "dlm.py",
        '    if wanted in ("", "auto"):\n'
        '        for candidate in ("aria2", "surge"):\n'
        '            if locate(candidate):\n'
        '                return candidate\n'
        '        return "builtin"',
        '    if wanted in ("", "auto"):\n'
        '        return "builtin"',
        "dlm: auto picks aria2 when it is installed",
    ),
    (
        "dlm: the aria2 batch drops the cookie, so every attachment from a "
        "session-gated board is fetched as a guest and refused by the board",
        "dlm.py",
        '        if job.cookie:\n'
        '            lines.append(f"  header=Cookie: {_check_header(job.cookie, \'the cookie\')}")',
        '        if job.cookie:\n'
        '            pass',
        "dlm: the cookie and referer travel into the aria2 batch",
    ),
    (
        "csrin: duplicate attachment links are queued twice, so one file is "
        "fetched twice and the second copy is written under a suffixed name",
        "csrin.py",
        '        if not attachment_id or attachment_id in seen:\n'
        '            continue',
        '        if not attachment_id:\n'
        '            continue',
        "csrin: one attachment, deduplicated by its id",
    ),
    (
        "csrin: a login page answers 200 and is read as a result page, so a "
        "member forum reports no topics instead of asking for a session",
        "csrin.py",
        '    if status in (401, 403):\n'
        '        return True\n'
        '    lowered = (html or "").lower()\n'
        '    return any(phrase in lowered for phrase in LOGIN_PHRASES)',
        '    return False',
        "csrin: a 200 page that says you must be logged in is a wall too",
    ),
    (
        "web: the page is served with no Content-Security-Policy again, so a "
        "local page holding a game patcher can load any origin an injected "
        "string names",
        "zaku_webapp.py",
        '        self.send_response(code)\n'
        '        self.send_header("Content-Security-Policy", CSP)',
        '        self.send_response(code)',
        "web: the page and the API carry a Content-Security-Policy",
    ),
    (
        "onlinefix: an archive that unpacks to no files is reported as "
        "installed, so a run that deleted files and wrote none says it "
        "succeeded",
        "onlinefix.py",
        "            if not written:\n"
        "                return Result(ok=False, title=winner.title, page=page_url,\n"
        "                              archive=archive_url, tool=tool,\n"
        "                              removed=removed, dry_run=dry_run,\n"
        '                              reason="the archive unpacked to no files, so "\n'
        '                                     "there was nothing to apply")',
        "            if False:\n"
        "                pass",
        "onlinefix: an archive that unpacks to no files is not an install",
    ),
    (
        "autocrack: the patcher drops every DLC the store did not name, so the "
        "emulator is told a game has fewer DLCs than it has",
        "autopatch.py",
        "        entries = steamapi.dlc_entries(int(appid))",
        "        entries = [entry for entry in steamapi.dlc_entries(int(appid))\n"
        "                   if entry[1]]",
        "autocrack: the store's DLC list reaches [app::dlcs] through the "
        "patcher's own resolver",
    ),
    # ---- what the live measurement of Ryuu's three request endpoints changed.
    #
    # Measured 2026-10-26: these endpoints answer `403` for a missing or bad
    # credential, never `401`, and only `X-Auth-Key` opens them -- the live
    # session cookie that downloads archives is ignored. Before that, a refusal
    # printed an HTML page at the operator and the note offered the cookie as a
    # remedy.
    (
        "ryuu request: a 403 is returned as an ordinary answer again, so a "
        "refused request prints a page of HTML and loses the sentence saying "
        "what to do",
        "ryuufixes.py",
        "        if exc.code in (401, 403):",
        "        if exc.code == 401:",
        "a 403 from a request is a credential refusal too",
    ),
    (
        "ryuu request: a non-JSON refusal body is replaced with the archive's "
        "own 401 sentence, so an HTML 403 reads as an answer about credentials "
        "it does not contain",
        "ryuufixes.py",
        '    return f"no JSON body: {head}" if head else UNAUTHORIZED',
        '    return UNAUTHORIZED',
        "an HTML 403 with only a cookie",
    ),
    (
        "ryuu request: the refusal offers a session cookie as the remedy, "
        "which is the one route measured not to authenticate these endpoints",
        "ryuufixes.py",
        '    return (f"  Only {KEY_HEADER} is accepted on the request endpoints: a session "',
        '    return (f"  Log in at {BASE} once, then `zaku auth ryuu --cookie` and paste "\n'
        '            f"the session cookie -- a session is also accepted here. "',
        "an HTML 403 with only a cookie",
    ),
    (
        "ryuu request: an HTTP error that is neither 401 nor 404 says nothing "
        "about the body, which is the branch that used to name an undefined "
        "variable and raise NameError",
        "ryuufixes.py",
        '            f"{body[:160].decode(\'utf-8\', \'replace\')}") from exc',
        '            f"") from exc',
        "reports the status and what came with it",
    ),
    (
        "ryuu request: a stored cookie and no key is spent silently, so a "
        "rate-limited request goes on a refusal the tool already knows about",
        "zakuro_cli.py",
        "    if session.value and not key:",
        "    if False:",
        "a cookie with no key is sent and the operator is warned",
    ),
    (
        "ryuu request: the CLI offers a session cookie as a route again, which "
        "sends somebody to re-authenticate a credential the endpoint ignores",
        "zakuro_cli.py",
        '            f"`zaku auth ryuu --key`. A session cookie is not accepted here: "',
        '            f"`zaku auth ryuu --key`. A session cookie is also accepted here: "',
        "saying the cookie will not do",
    ),
    # ---- what `zaku fix` prints.
    #
    # The condition these four aim at lived inside `cmd_fix` as an `if` no check
    # touched: the restore guards proved the *data* said "nothing changed" and
    # the printer asked its own question. A revert put "Launch it, and
    # `--restore` undoes it" after an undo -- advice about an event that did not
    # happen -- with the suite green.
    (
        "fix render: the undo offer ignores whether anything changed, so a "
        "successful --restore is told to launch the game and offered an undo of "
        "the undo",
        "zakuro_cli.py",
        "    if (first is not None and first.state == fix_mod.PATCHED\n"
        "            and (first.emulated or first.unpacked)):",
        "    if first is not None and first.state == fix_mod.PATCHED:",
        "a restore is not, though it reports the same state",
    ),
    (
        "fix render: the offer is made whatever the state, so a failed run is "
        "told to launch a game that was not patched",
        "zakuro_cli.py",
        "    if (first is not None and first.state == fix_mod.PATCHED\n"
        "            and (first.emulated or first.unpacked)):",
        "    if first is not None:",
        "a failed run is not told to launch anything",
    ),
    (
        "fix render: a refusal is printed as a note, so the one line that "
        "matters reads like the summary around it",
        "zakuro_cli.py",
        "            lines.append((log.WARNED, one.reason))",
        "            lines.append((log.NOTED, one.reason))",
        "a refusal is rendered as a warning",
    ),
    (
        "fix render: the appid line loses its label, so a run over several games "
        "cannot say which game an id belongs to",
        "zakuro_cli.py",
        '        label = one.game if len(outcomes) > 1 else ""',
        '        label = ""',
        "labelled with its game",
    ),
    (
        "fix render: a game with no appid is printed as `appid 0`, which is a "
        "number the game does not have",
        "zakuro_cli.py",
        "        if one.appid:",
        "        if one.appid is not None:",
        "a game with no appid gets no appid line",
    ),
    (
        "os: the bare-token tier finds nothing, so every lua.tools depot name "
        "goes back to being kept -- this is the fault the bare table was added for",
        "plan.py",
        "    words = _tokens(name)",
        "    words = set()",
        "real depot name",
    ),
    (
        "os: bare tokens matched as substrings, so any word merely beginning "
        "with `mac` claims a macOS depot",
        "plan.py",
        "    ours = [t for t in BARE_PLATFORM_TOKENS[target] if t in words]",
        "    ours = [t for t in BARE_PLATFORM_TOKENS[target] if t in lowered]",
        "mac only matches the whole word",
    ),
    (
        "os: a depot with no evidence at all is dropped rather than kept, which "
        "is the over-eager direction PLAN.md warns about",
        "plan.py",
        '    return True, "no oslist and no platform tag; kept"',
        '    return False, "no oslist and no platform tag; kept"',
        "no untagged real depot name is dropped",
    ),
    (
        "os: another platform's bare token keeps the depot instead of skipping "
        "it, so --os windows downloads the macOS half",
        "plan.py",
        '    if theirs:\n        return False, f"named {theirs[0][1]}; not {target}"',
        '    if theirs:\n        return True, f"named {theirs[0][1]}; not {target}"',
        "real depot name",
    ),
    (
        "os: a depot naming two platforms is dropped for one of them, which is "
        "the shared-content case the rule exists to protect",
        "plan.py",
        "    if ours and theirs:\n"
        '        return True, f"named {ours[0]} and {theirs[0][1]}; kept for {target}"',
        "    if ours and theirs:\n"
        '        return False, f"named {ours[0]} and {theirs[0][1]}; not {target}"',
        "a name naming two platforms is kept",
    ),
    (
        "os: a skip names the bare platform instead of the tag that was actually "
        "matched, so the reason reads 'named linux' where it used to say "
        "'named [linux]'",
        "plan.py",
        '        return False, f"named {theirs[0][1]}; not {target}"',
        '        return False, f"named {theirs[0][0]}; not {target}"',
        "a bracketed tag is reported as itself",
    ),
    # ---- the evidence split on the `unread` bucket.
    #
    # The single bucket said every depot kept-without-a-listing "rests on the
    # depot name alone". True for a depot that has a name; false for one that has
    # neither a name nor an `oslist`, and the falsehood was in the reassuring
    # direction -- it dressed the one unplaced depot as a confirmed one. These
    # mutations put each half of the split back.
    (
        "os evidence: the no-evidence depots are folded back into the name bucket, "
        "so a depot kept with nothing behind it is once again told its platform "
        "rests on a name it does not have",
        "plan.py",
        '                    if row.os_evidence == "none":\n'
        "                        no_evidence.append(entry)\n"
        "                    else:\n"
        "                        unread.append(entry)",
        "                    unread.append(entry)",
        "no evidence at all",
    ),
    (
        "os evidence: every depot is recorded as having no evidence, so a depot "
        "whose name placed it is reported as unplaced and the two buckets collapse "
        "the wrong way",
        "plan.py",
        "            row.os_evidence = os_evidence_of(oslist, depot_name)",
        '            row.os_evidence = "none"',
        "rested on the name",
    ),
    (
        "os evidence: a manifest that is present but whose key is missing is "
        "reported as a plain unreadable listing, hiding the one cause the operator "
        "can fix",
        "plan.py",
        "                    if _key_is_the_reason(missed) and row.key_state not in (\n"
        "                            keys_mod.OK, keys_mod.CORROBORATED):\n"
        "                        row.reason = (row.reason + \"; \" if row.reason else \"\") + \\\n"
        '                            f"manifest present but no usable key: {missed}"',
        "                    if False:\n"
        "                        row.reason = (row.reason + \"; \" if row.reason else \"\") + \\\n"
        '                            f"manifest present but no usable key: {missed}"',
        "whose key is missing",
    ),
    # ---- the credit: six claims -- write-if-absent, journalling, grammar,
    # the ini header, the `autopatch` call site, and the run that wrote
    # nothing. Each is measured through `_attribution_checks` or
    # `_autopatch_checks`.
    (
        "attribution: the credit is rewritten over an existing Zakuinfo.txt, so a "
        "fetched folder loses the build identity the same filename holds",
        "attribution.py",
        "    if target.exists():\n        return None",
        "    if False:\n        return None",
        "leaves an existing Zakuinfo.txt alone",
    ),
    (
        "attribution: the credit is written but not journalled, so --restore "
        "leaves it behind as litter in an otherwise restored folder",
        "attribution.py",
        "    fixjournal.record(root, created=[buildinfo.INFO_NAME])",
        "    pass  # mutated: written but not journalled",
        "journal's created list",
    ),
    (
        "attribution: the credit is written in the build record's own grammar, so "
        "verify reads a patched folder as a build with an app id it never had",
        "attribution.py",
        '        f"Patched by zaku{stamp} on {today}.\\n"',
        '        f"Patched by zaku{stamp} on {today}.\\nApp id 658621\\n"',
        "not mistaken for a build record",
    ),
    (
        "attribution: the ini header keeps the tool name but drops the version, "
        "so the two files a patch leaves disagree about which build wrote them",
        "goldberg.py",
        "; Written by {tool} {version}. Goldberg's per-application settings.",
        "; Written by {tool}. Goldberg's per-application settings.",
        "names the tool and version",
    ),
    (
        "attribution: a real autopatch run completes without ever calling the "
        "credit writer, which is the gap the request was about",
        "autopatch.py",
        "                attribution.write(root)",
        "                pass  # mutated: no credit",
        "real patch leaves a Zakuinfo.txt credit",
    ),
    (
        "attribution: a `PATCHED` run that wrote nothing still gets a credit, so a "
        "run whose engines were all excluded leaves a file in the folder it was "
        "told to leave alone",
        "fix.py",
        "        if (state == PATCHED and ok and not opts.restore\n"
        "                and (out.emulated or out.unpacked)):",
        "        if state == PATCHED and ok and not opts.restore:",
        "excluded every engine writes no credit",
    ),
    # ---- the automatic patcher: four claims, four guards, four probes.
    #
    # Each mutation below is aimed at the *decision*, not at a helper's spelling,
    # because the guard that matters is the outcome and a mutation that only
    # renames a message would pass for the right reason. Two of them are here for
    # a reason worth writing down rather than working out again:
    #
    # - The DLC section was a fixed template holding `unlock_all = 0` and nothing
    #   else, so every game this tool patched reported no DLC to itself. That is
    #   the fault `_autocrack_checks` exists for, and it was invisible because
    #   nothing asserted the section had contents.
    # - The appid chain's last step has to *refuse*. A library holds a manifest
    #   for every game the account owns, so the mutation that takes "whichever
    #   parsed first" produces a perfectly plausible id for a different game --
    #   which is worse than none, and is the one failure here where a green run
    #   would have looked like success.
    (
        "autocrack: the DLC rows are computed and then thrown away, which is "
        "what the fixed `unlock_all = 0` template looked like",
        "goldberg.py",
        '        out.append(f"{number}={name or \'\'}\\n")',
        "        pass  # mutated: the row is computed and discarded",
        "a DLC renders as ID=name",
    ),
    (
        "autocrack: the store's `dlc` field is not read, so no game ever reports "
        "its downloadable content again",
        "steamapi.py",
        '    raw = info.extra.get("dlc")',
        "    raw = None  # mutated: the store's dlc field is ignored",
        "the real store answer gives this game's DLC id",
    ),
    (
        "autocrack: our own build record is not consulted, so a folder that "
        "declares no app id is identified as appid 0",
        "goldberg.py",
        "    record_info = buildinfo.read(root)",
        "    record_info = None  # mutated: the build record is not consulted",
        "a folder that declares nothing is identified",
    ),
    (
        "autocrack: the library lookup takes whichever manifest parsed first, so "
        "a folder is confidently reported as whichever game it was not -- the one "
        "failure here that looks exactly like success",
        "goldberg.py",
        "        elif len(manifests) == 1:",
        "        elif manifests:  # mutated: any manifest will do",
        "a library of several games yields no app id",
    ),
    # ---- the SteamStub pass, which is the defect the whole change is for.
    #
    # `autopatch` used to skip DRM removal entirely, on the reasoning that it
    # "has no opinion about whether a game is packed" -- so a SteamStub 3.1 game
    # (SIGNALIS, app 1262350) came back reported as `patched` and did not start.
    #
    # These two are aimed at the two halves that matter and both are here because
    # the obvious third mutation is *not* one: making the pass conditional on
    # `report.packed` would go green on every check in this seam and reintroduce
    # the exact bug, because every fixture used here is a clean game and a gate
    # over nothing is indistinguishable from no gate. That is why the guards are
    # about the **decline** path and the fix is not about detection at all.
    (
        "autocrack: the DRM pass is gated on detection, which is the original defect "
        "reinstated: `unpacked` stays empty and the state stays `patched` for "
        "every clean game in the suite, so only the run's own voice gives it away",
        "autopatch.py",
        "    if not opts.restore and not opts.dry_run:\n"
        '        _changed, _declined, _broken = _strip_stub(root, say)',
        "    if not opts.restore and not opts.dry_run and report.packed:\n"
        '        _changed, _declined, _broken = _strip_stub(root, say)',
        "the run reports having asked about every executable",
    ),
    (
        "autocrack: a declined executable is reported as a failure, so every "
        "unpacked game in a library sweep comes back broken -- the reason "
        "`Result.declined` exists and the reason RUNEAutoCracker keeps no "
        "distinction at all and simply continues",
        "autopatch.py",
        "    broken = [r.message for r in results if not r.ok and not r.declined]",
        "    broken = [r.message for r in results if not r.ok]",
        "a clean game reports nothing unpacked and no failures",
    ),
    (
        "autocrack: the --appid short-circuit is gone, so the folder-name lookup "
        "answers instead and a correct id the operator typed is overridden by "
        "whatever the directory happens to be called -- the one input in this "
        "command that comes from a person rather than a file",
        # An earlier version of this mutated `if appid:` into
        # `if appid and sources:`, which is reported NOT RED -- correctly, and for
        # a reason worth keeping here: `appid` is only ever non-zero because a
        # source was found, so the two conditions are the same condition and the
        # mutation cannot fail anything. A probe that cannot go red is not a probe.
        "autopatch.py",
        "    if supplied:\n        return int(supplied), [\"--appid\"]",
        "    if False:\n        return int(supplied), [\"--appid\"]",
        "an --appid is never second-guessed by the store",
    ),
    (
        "fixrecord: the prefix is no longer stripped off the EXPECTED digest, so "
        "a `sha256:`-prefixed hash stops matching",
        "fixrecord.py",
        'bare = expected.strip().removeprefix("sha256:").strip().lower()',
        'bare = expected.strip().lower()',
        "a prefixed hash",
    ),
    (
        "fixrecord: the prefix is no longer stripped off the ACTUAL digest, so a "
        "bare-hex record stops matching",
        "fixrecord.py",
        '    actual = fixjournal.hash_file(target).removeprefix("sha256:").lower()',
        '    actual = fixjournal.hash_file(target).lower()',
        "a bare hex hash",
    ),
    (
        "fixrecord: case folding dropped, so an upper-case digest no longer matches",
        "fixrecord.py",
        '.removeprefix("sha256:").lower()\n    return actual == bare',
        '.removeprefix("sha256:").lower()\n    return actual == bare.upper()',
        "upper-case bare hash",
    ),
    (
        "fixrecord: the fallback digest now hashes a PATH, not the id text",
        "fixrecord.py",
        'return "fix-" + hashlib.sha256(fix_id.encode("utf-8")).hexdigest()[:16]',
        'return "fix-" + fixjournal.hash_file(fix_id)[7:23]',
        "still produces a filename",
    ),
    (
        "fixrecord: the record directory is renamed to the patch journal's name",
        "fixrecord.py",
        'RECORD_DIR = ".zaku-fixes"',
        'RECORD_DIR = ".zaku-fix"',
        "not .zaku-fix/",
    ),
    (
        "fixrecord: state() always reports applied, whatever is on disk",
        "fixrecord.py",
        "    if total and out.present == 0:\n        out.state = STATE_GONE",
        "    if False:\n        out.state = STATE_GONE",
        "uninstalled",
    ),
    (
        "fixrecord: state() cannot see drift, because the hash is never compared",
        "fixrecord.py",
        "        if entry.hash_after and not _unchanged(target, entry.hash_after):",
        "        if False:",
        "reports drifted",
    ),
    (
        "fixrecord: a malformed record raises instead of reading as absent",
        "fixrecord.py",
        "    except (OSError, ValueError):\n        return None\n    if not isinstance(data, dict):\n        return None",
        "    except OSError:\n        return None\n    if not isinstance(data, dict):\n        return None",
        "reads as absent rather than raising",
    ),
    (
        "gamefixes: a game's tags are no longer resolved through the catalogue",
        "gamefixes.py",
        "        tags.append(by_id.get(raw_tag.id) or raw_tag)",
        "        tags.append(raw_tag)",
        "resolved from the catalogue by id",
    ),
    (
        "gamefixes: hasManifest is ignored, so a fix with no lua is read as "
        "having one",
        "gamefixes.py",
        'has_manifest=_flag(raw.get("hasManifest")), has_fix=_flag(raw.get("hasFix")),',
        'has_manifest=True, has_fix=_flag(raw.get("hasFix")),',
        "parses as having none",
    ),
    (
        "gamefixes: the slots line is hardcoded rather than derived from the flags",
        "gamefixes.py",
        "    slots = [s for s in (SLOT_MANIFEST, SLOT_FIX) if fix.has_slot(s)]",
        '    slots = [SLOT_MANIFEST, SLOT_FIX]',
        "slots reported come from those two flags",
    ),
    (
        "gamefixes: a non-object body is read as an empty catalogue instead",
        "gamefixes.py",
        "    if not isinstance(data, dict):\n"
        '        raise Unreachable(f"the fix catalogue answered with "\n'
        '                          f"{type(data).__name__}, not an object")\n'
        "    return data",
        "    return data if isinstance(data, dict) else {}",
        "read as an empty",
    ),
    (
        "gamefixes: a guest is no longer refused, and the request is attempted",
        "gamefixes.py",
        "    bearer = (token or env_token()).strip()\n    if not bearer:",
        '    bearer = (token or env_token()).strip()\n    if False:',
        "refused by name",
    ),
    (
        "gamefixes: an unknown slot is no longer refused before the request",
        "gamefixes.py",
        '    if slot not in (SLOT_MANIFEST, SLOT_FIX):',
        '    if False:',
        "refused before any request",
    ),
    (
        "gamefixes: the token is read through the constant, so the documentation "
        "guard cannot see this module's read",
        "gamefixes.py",
        '    return os.environ.get("ZY_FIXES_TOKEN", "").strip()',
        '    return os.environ.get(ENV_TOKEN, "").strip()',
        "environment read is visible to zaku_check's documentation guard",
    ),
    (
        "fixapply: a traversal entry is skipped instead of refusing the archive",
        "fixapply.py",
        "            except safepath.Outside as exc:\n"
        "                # Closed, not skipped. See the module docstring.\n"
        "                raise Refused(str(exc)) from exc",
        "            except safepath.Outside as exc:\n"
        "                log.warn(str(exc))\n"
        "                continue",
        "refuses the WHOLE archive",
    ),
    (
        "fixapply: the refusal no longer names the member that caused it",
        "fixapply.py",
        'raise Refused(str(exc)) from exc\n            out.append(Member(',
        'raise Refused("refused") from exc\n            out.append(Member(',
        "names the member",
    ),
    (
        "fixapply: directory entries are extracted as files",
        "fixapply.py",
        "            if info.is_dir():\n                continue",
        "            if False:\n                continue",
        "directory entries are skipped",
    ),
    (
        "fixapply: a dry run now writes the files it was only going to describe",
        "fixapply.py",
        "    if options.dry_run:\n        out.state = DRY_RUN",
        "    if False:\n        out.state = DRY_RUN",
        "touches nothing",
    ),
    (
        "fixapply: the record is never settled, so a partial apply claims the "
        "file that failed",
        "fixapply.py",
        "    record.files = landed\n    try:\n        fixrecord.write(root, record)",
        "    try:\n        fixrecord.write(root, record)",
        "lists only the file that landed",
    ),
    (
        "fixapply: a file that cannot be written is swallowed instead of counted",
        "fixapply.py",
        "                failed += 1\n                log.warn(f\"{member.relative_path}: {exc}\")",
        "                log.warn(f\"{member.relative_path}: {exc}\")",
        "counted, not swallowed",
    ),
    (
        "fixapply: added-vs-replaced is decided by the archive, not by existence",
        "fixapply.py",
        'action="modified" if target.exists() else "added"',
        'action="modified"',
        "decided by whether the file was there",
    ),
    (
        "fixrecord: two fixes on one game share one record",
        "fixrecord.py",
        "    return dir_for(game_dir) / f\"{safe_key(fix_id)}.json\"",
        "    return dir_for(game_dir) / \"record.json\"",
        "two records, not one history",
    ),
    (
        "fixapply: the write is paired off by one, so a member's content lands "
        "on another member's path",
        "fixapply.py",
        "                target = member.target",
        "                target = members[(members.index(member) + 1) % len(members)].target",
        "each get their own content",
    ),
    (
        "fixapply: a game directory that is not there is accepted silently",
        "fixapply.py",
        '        raise Refused(f"{root} is not a directory, so there is no game to apply "\n'
        '                      f"a fix to")',
        "        pass",
        "refused by name",
    ),
    # The chain. Ten mutations for the ten checks `_chain_checks` holds, and the
    # first is the defect this section was written after: `fixes_applied` built
    # from the catalogue rather than from what was written, so `--json` reported a
    # fix as applied that nothing had touched.
    (
        "batch: fixes_applied is rebuilt from the catalogue rather than from what "
        "was written",
        "batch.py",
        '    job.payload["fixes_applied"] = [str(i) for i in applied]',
        '    job.payload["fixes_applied"] = [str(getattr(f, "id", "")) for f in available]',
        "names what was written",
    ),
    (
        "batch: --fix off returns straight through, so --game-fixes needs --fix",
        "batch.py",
        "    if not options.fix:\n        return _chain_fixes(job, options, None, download_line)",
        "    if not options.fix:\n        return download_line",
        "works without --fix",
    ),
    (
        "batch: a patch that raised returns without giving the fix its turn",
        "batch.py",
        '        return _chain_fixes(job, options, carried,\n'
        '                            download_line + "; patching failed")',
        '        return download_line + "; patching failed"',
        "still hands off to the fix",
    ),
    (
        "batch: the fix lookup moved after the app info, so it is after the "
        "download rather than before it",
        "batch.py",
        "        if options.fix_lookup is not None:\n"
        "            try:\n"
        "                found = options.fix_lookup(appid)\n"
        "            except Exception as exc:  # noqa: BLE001 - a catalogue is not a download\n"
        "                job.payload[\"fixes\"] = []\n"
        "                job.payload[\"fixes_reason\"] = f\"{type(exc).__name__}: {exc}\"\n"
        "                log.note(f\"{appid}: could not ask about fixes ({exc})\")\n"
        "            else:\n"
        "                job.payload[\"fixes\"] = list(found)\n"
        "                if found:\n"
        "                    job.payload[\"fixes_found\"] = len(found)\n"
        "                    log.note(f\"{appid}: {len(found)} published fix(es)\")\n"
        "\n"
        "        info = options.load_info(appid)\n",
        "        info = options.load_info(appid)\n"
        "\n"
        "        if options.fix_lookup is not None:\n"
        "            try:\n"
        "                found = options.fix_lookup(appid)\n"
        "            except Exception as exc:  # noqa: BLE001 - a catalogue is not a download\n"
        "                job.payload[\"fixes\"] = []\n"
        "                job.payload[\"fixes_reason\"] = f\"{type(exc).__name__}: {exc}\"\n"
        "                log.note(f\"{appid}: could not ask about fixes ({exc})\")\n"
        "            else:\n"
        "                job.payload[\"fixes\"] = list(found)\n"
        "                if found:\n"
        "                    job.payload[\"fixes_found\"] = len(found)\n"
        "                    log.note(f\"{appid}: {len(found)} published fix(es)\")\n",
        "before the app info is loaded",
    ),
    (
        "batch: a catalogue that cannot be reached raises out of the worker "
        "instead of becoming the job's reason",
        "batch.py",
        "            except Exception as exc:  # noqa: BLE001 - a catalogue is not a download\n",
        "            except ValueError as exc:  # noqa: BLE001 - a catalogue is not a download\n",
        "a reason on the job",
    ),
    (
        "batch: a fix that cannot be fetched records no reason",
        "batch.py",
        '        job.payload["fixes_reason"] = f"{type(exc).__name__}: {exc}"\n'
        '        return line + "; no fix applied"',
        '        job.payload["fixes_reason"] = ""\n'
        '        return line + "; no fix applied"',
        "a reason on the job, not a",
    ),
    (
        "batch: --game-fixes off no longer stops the fix half",
        "batch.py",
        "    if not options.apply_game_fixes or options.apply_fixes is None:\n        return line",
        "    if options.apply_fixes is None:\n        return line",
        "records nothing at all",
    ),
    (
        "batch: a title with no published fixes still runs the fix half, so the "
        "line no longer reads as it did",
        "batch.py",
        '    available = job.payload.get("fixes") or []\n    if not available:\n        return line',
        '    available = job.payload.get("fixes") or []\n    if False:\n        return line',
        "leaves the job's line exactly",
    ),
    (
        "batch: a job with no destination is handed one so a fix has somewhere "
        "to go",
        "batch.py",
        '    dest = job.payload.get("dest")\n    if not dest:\n        return line',
        '    dest = job.payload.get("dest")\n    if False:\n        return line',
        "not given one in order to",
    ),
    (
        "batch: the report no longer counts the fix half on its own line",
        "batch.py",
        "    applied = [o for o in outcomes if o.fixes_applied]\n    if applied:",
        "    applied = [o for o in outcomes if o.fixes_applied]\n    if False:",
        "counts the fix half on its own line",
    ),

    # ---- ryuufixes. The catalogue is JSON now, so these are the refusals that
    # replaced the scrape's count cross-check: each turns one schema guard off
    # and must make the matching check red. The page-parser mutations went with
    # the parser; a mutation for code that no longer exists reports "stale",
    # not "red", and that is a different failure from a check that cannot fail.
    (
        "ryuufixes: the array guard stops naming what arrived, so a document "
        "that is not a catalogue is refused for the wrong reason",
        "ryuufixes.py",
        "    if not isinstance(payload, list):",
        "    if False:",
        "not an array",
    ),
    (
        "ryuufixes: an empty array is accepted, so a broken response reads as "
        "a service with no fixes",
        "ryuufixes.py",
        "    if not payload:",
        "    if False:",
        "empty array is refused",
    ),
    (
        "ryuufixes: an entry without an appid is kept, so the catalogue comes "
        "back silently shorter",
        "ryuufixes.py",
        "        if not appid or not isinstance(raw_fixes, list):",
        "        if False:",
        "no appid",
    ),
    (
        "ryuufixes: a fix without href or filename is kept, so a file that "
        "cannot be fetched looks fetchable",
        "ryuufixes.py",
        "        if not href or not filename:",
        "        if False:",
        "no href",
    ),
    (
        "ryuufixes: `extra_steps` is dropped, so the note the site shows "
        "before the download disappears",
        "ryuufixes.py",
        "            steps=steps,",
        "            steps=\"\",",
        "becomes `steps`",
    ),
    (
        "ryuufixes: the extra-steps flag is never set, so a fix that needs "
        "steps looks like a plain one",
        "ryuufixes.py",
        "            extra_steps=has_note))",
        "            extra_steps=False))",
        "becomes `steps`",
    ),

    # ---- the second Ryuu credential. `X-Auth-Key` is the route `/api`
    # documents and the archive's 401 names; none of these claims that Ryuu
    # accepts it, only that this tool sends it as asked and says so when refused.
    (
        "ryuufixes: the API key is never put in a header, so a key-only fetch "
        "goes out with no credential at all",
        "ryuufixes.py",
        "    if key.strip():\n        headers[KEY_HEADER] = key.strip()",
        "    if False:\n        headers[KEY_HEADER] = key.strip()",
        "sent as X-Auth-Key",
    ),
    (
        "ryuufixes: the cookie is dropped when a key is present, so holding "
        "both spends the unproven one",
        "ryuufixes.py",
        '    if cookie.strip():\n        headers["Cookie"] = f"session={cookie.strip()}"',
        '    if cookie.strip() and not key.strip():\n        headers["Cookie"] = f"session={cookie.strip()}"',
        "both credentials go out",
    ),
    (
        "ryuufixes: a download with no credential asks the server anyway, so "
        "a refusal arrives as somebody else's 401",
        "ryuufixes.py",
        "    if not auth:",
        "    if False:",
        "no credential is refused",
    ),
    (
        "ryuufixes: a 401 while a key was spent tells the operator to log in "
        "again, which is the wrong instruction for the credential they used",
        "ryuufixes.py",
        '    if key.strip():\n        return (f"  An API key was sent as {KEY_HEADER}, which is the route "',
        '    if False:\n        return (f"  An API key was sent as {KEY_HEADER}, which is the route "',
        "key was refused",
    ),
    (
        "fixauth: the environment stops winning over the stored API key, so a "
        "key exported for one run silently loses to a file",
        "fixauth.py",
        '    from_env = os.environ.get(RYUU_KEY_ENV, "").strip()\n    if from_env:',
        '    from_env = ""\n    if from_env:',
        "environment wins over the stored key",
    ),
    (
        "fixauth: storing an empty API key is allowed, which wipes a working "
        "one and reports success",
        "fixauth.py",
        '    if not token:\n        raise ValueError("refusing to store an empty API key: that would "',
        '    if False:\n        raise ValueError("refusing to store an empty API key: that would "',
        "empty API key is refused",
    ),

    (
        "ryuu cli: the credential is demanded before the listing again, so "
        "--dry-run needs a login it never uses",
        "zakuro_cli.py",
        "    if not dry_run and not session.value and not key:",
        "    if not session.value and not key:",
        "dry-run plans an archive",
    ),
    (
        "ryuu cli: the key is resolved and then not passed to the fetch, so a "
        "stored key buys nothing",
        "zakuro_cli.py",
        "            path = ryuufixes.fetch(fix, destination, session.value,\n"
        "                                   dest_is_dir=True, key=key)",
        "            path = ryuufixes.fetch(fix, destination, session.value,\n"
        "                                   dest_is_dir=True)",
        "reaches the fetch",
    ),

    # ---- the three request endpoints. They are documented and unmeasured, so
    # what these redden is the wiring: the path a kind maps to, the quoting, and
    # the two refusals that keep a rate-limited request from being spent by a
    # typo. One of them was a method with no caller for a day, described in a
    # docstring as "exposed as subcommands" -- that is the failure this block is
    # for.
    (
        "ryuufixes: `game` is sent to the update path, so asking for a title to "
        "be added requests the fix of a game nobody named",
        "ryuufixes.py",
        '    "game": "/request",',
        '    "game": "/requestupdate",',
        "three request kinds map",
    ),
    (
        "ryuufixes: a branch name goes out unquoted, so '&' in it becomes a "
        "second parameter",
        "ryuufixes.py",
        '        url += "&branch=" + urllib.parse.quote(branch.strip(), safe="")',
        '        url += "&branch=" + branch.strip()',
        "branch name is quoted",
    ),
    (
        "ryuufixes: a request keyed by something that is not an app id is sent "
        "anyway, as appid=portal",
        "ryuufixes.py",
        "    if not wanted.isdigit():",
        "    if False:",
        "not an app id is refused",
    ),
    (
        "ryuufixes: an unknown request kind is accepted instead of refused, so "
        "the URL names a path that does not exist",
        "ryuufixes.py",
        "    if kind not in REQUEST_PATHS:",
        "    if False:",
        "unknown request kind is refused",
    ),
    (
        "ryuufixes: every non-2xx on a request is treated as a refused "
        "credential, so a rate limit is reported as a bad key",
        "ryuufixes.py",
        '        if exc.code in (401, 403):\n            raise Unauthenticated(\n'
        '                f"Ryuu refused the request ({exc.code}): {_refusal_said(body)}"',
        '        if True:\n            raise Unauthenticated(\n'
        '                f"Ryuu refused the request ({exc.code}): {_refusal_said(body)}"',
        "non-2xx on a request is returned",
    ),
    (
        "ryuu cli: a request with no credential is sent anyway, spending one of "
        "a rate-limited allowance to learn what is already known",
        "zakuro_cli.py",
        "    session = fixauth.load()\n    if not dry_run and not session.value and not key:",
        "    session = fixauth.load()\n    if not dry_run and False:",
        "a request with no credential is refused",
    ),
    (
        "ryuu cli: --ryuu-request is accepted without --ryuu, so it falls "
        "through into a catalogue browse that looks like it worked",
        "zakuro_cli.py",
        '    if asked and not getattr(ctx.args, "ryuu", False):',
        "    if False:",
        "without --ryuu is refused",
    ),
    (
        "ryuu request: the branch is accepted and dropped, so the third "
        "endpoint is asked about no branch at all",
        "zaku_webapp.py",
        '        if branch.strip():\n            argv += ["--ryuu-branch", branch.strip()]',
        "        if False:\n            argv += [\"--ryuu-branch\", branch.strip()]",
        "the branch ask carries its branch",
    ),

    # ---- asking Ryuu from the page. These are measured through the web seam:
    # the claim is about a route, an argv and an ordering, and all three are
    # things the panel would report as working while doing nothing.
    (
        "ryuu request: the route is never registered, so the panel's two asks "
        "post to a 404 and the note reads as a service failure",
        "zaku_webapp.py",
        '        if path == "/api/ryuu/request":\n            return self._ryuu_request()',
        '        if False:\n            return self._ryuu_request()',
        "an ask reaches the command",
    ),
    (
        "ryuu request: the ask is sent with --dry-run, so the route reports a "
        "rehearsal as a request that was spent",
        "zaku_webapp.py",
        '        argv = ["fixes", str(game), "--ryuu", "--ryuu-request", kind, "--json"]',
        '        argv = ["fixes", str(game), "--ryuu", "--ryuu-request", kind, "--json", "--dry-run"]',
        "neither a rehearsal nor an --out",
    ),
    (
        "ryuu request: an unknown kind is passed to the command, so a caller's "
        "mistake comes back as a usage error from three frames down",
        "zaku_webapp.py",
        "        if kind not in ryuufixes.REQUEST_PATHS:",
        "        if False:",
        "an unknown request is refused by name",
    ),
    (
        "ryuu request: a branch ask with no branch name is handed to the "
        "command, so the page's third ask can post a request for a branch "
        "nobody named",
        "zaku_webapp.py",
        '        if kind == "branch" and not branch:',
        "        if False:",
        "a branch ask with no branch name is refused",
    ),
    (
        "ryuu request: the command runs the catalogue first, so 'add this title' "
        "is answered with 'not on Ryuu' for the one app id it exists for",
        "zakuro_cli.py",
        "            if asked:\n                return _ryuu_request(ctx, asked)",
        "            if False:\n                return _ryuu_request(ctx, asked)",
        "never reads the catalogue",
    ),

    # ---- fixauth. The last of these is the one that matters most, and it is
    # the reason `describe()` returns a dict rather than the session.
    (
        "fixauth: describe() hands back the credential, so `zaku auth status` "
        "prints it",
        "fixauth.py",
        '    out = {"service": "ryuu", "path": str(path), "exists": path.is_file(),\n           "present": bool(session.value), "origin": session.origin,\n           "stored": session.stored, "expires": session.expires,\n           "mode": oct(mode) if mode else ""}',
        '    out = {"service": "ryuu", "path": str(path), "exists": path.is_file(),\n           "present": bool(session.value), "origin": session.origin,\n           "stored": session.stored, "expires": session.expires,\n           "mode": oct(mode) if mode else "", "value": session.value}',
        "never carry the value",
    ),
    (
        "fixauth: an empty credential is stored over a working one",
        "fixauth.py",
        '    if not token:\n        raise ValueError("refusing to store an empty credential: that would "\n                         "overwrite a working one and report success")',
        "    if False:\n        raise ValueError(\"unreachable\")",
        "storing an empty credential is refused",
    ),
    (
        "fixauth: logout no longer removes the file",
        "fixauth.py",
        "        path.unlink()\n        return True",
        "        return True",
        "logout removes it",
    ),
    (
        "fixauth: the cookie header is built with the wrong name",
        "fixauth.py",
        '        return {"Cookie": f"{COOKIE_NAME}={self.value}"} if self.value else {}',
        '        return {"Cookie": f"auth={self.value}"} if self.value else {}',
        "header it builds is the cookie Ryuu expects",
    ),
    (
        "fixauth: the credential no longer survives the round trip",
        "fixauth.py",
        '    token = raw.get("value", "")',
        '    token = ""',
        "survives the round trip",
    ),

    # ---- the two defects that made `zaku luatools` download nothing. Both found
    # by running it against app 3768760, and both are the *false statement* kind:
    # the first says a lua holds no key when it holds one, the second says a
    # 53 GiB download succeeded having fetched nothing.
    (
        "luatools: read_lua stops being told the app id, so a depot-first lua "
        "is parsed with its own depot as the app and its key is dropped",
        "luatools.py",
        "    return parse_lua(text, source=str(p), appid=appid)",
        "    return parse_lua(text, source=str(p))",
        "told the app id, it keeps the depot's key",
    ),
    (
        "luatools: the numeric filename stops supplying the app id, so a "
        "depot-first lua named after its app is back to being read as its depot",
        "luatools.py",
        "    if not appid and p.stem.isdigit():\n        appid = int(p.stem)\n",
        "",
        "the numeric filename supplies it",
    ),
    (
        "empty: the destination check goes away, so a resumed depot that wrote "
        "nothing this run is called a failure and a finished download is refused",
        "zakuro_cli.py",
        "    if _holds_game_files(dest):\n        return None\n",
        "",
        "came from a previous run",
    ),
    (
        "empty: the bytes_on_disk test is dropped, so a depot that reported no "
        "bytes is judged only by what is on disk",
        "zakuro_cli.py",
        '    if getattr(result, "bytes_on_disk", 0):\n        return None\n',
        "",
        "the guard does not fire on a depot that did write",
    ),
    (
        "resume: the downloader's scratch directory counts as content again, so "
        "an empty download reports itself as a finished resume",
        "zakuro_cli.py",
        '    not_content = {fetch.DOWNLOADER_STATE, buildinfo.INFO_NAME, ".zaku"}',
        '    not_content = {buildinfo.INFO_NAME, ".zaku"}',
        "inside the scratch directory is still not game",
    ),
    (
        "resume: any directory counts as content, so an empty Retail folder is a "
        "finished resume",
        "zakuro_cli.py",
        "            if entry.is_dir():\n                stack.append(entry)",
        "            if entry.is_dir():\n                return True",
        "that is empty is not a resume",
    ),

    # ---- A1: a fetch under a queued job. The UI's only control is the stop
    # button, and each of these mutations turns it back into a dead control.
    (
        "job: the bound job's cancel is ignored, so a UI stop does nothing",
        "fetch.py",
        "    job = jobs_mod.current()\n"
        "    return job.stop_requested() if job is not None else False",
        "    return False",
        "a bound job's cancel is a stop even with no Event",
    ),
    (
        "job: the phases stop being announced, so a UI shows a run that never moves",
        "fetch.py",
        '    _phase(job, "building the plan")\n',
        "",
        "a bound job is told which phase it is in",
    ),
    (
        "job: the phase stays on 'downloading' forever, so a finished run looks live",
        "fetch.py",
        '    if job is not None:\n        _phase(job, "done")',
        "    if job is not None:\n        _phase(job, \"downloading\")",
        "it lands on done rather than staying on a phase",
    ),
    (
        "job: the byte callback is not forwarded, so a UI bar sits at nothing for a "
        "3 GB download",
        "fetch.py",
        "            report=on_bytes,\n",
        "",
        "forwards the progress callback to the downloader",
    ),
    (
        "job: _run_depot hands the downloader its own report dict as the progress "
        "callback, so every tick raises and the depot fails",
        "fetch.py",
        "            report=on_bytes,\n",
        "            report=report,\n",
        "forwards the progress callback to the downloader",
    ),
    (
        "job: the denominator is never set, so the bar reads against nothing",
        "fetch.py",
        "    _progress(job, 0, total)\n",
        "",
        "is given the plan's total before any bytes move",
    ),

    # ---- A2: the queue a UI drives. A browser can start a patch but cannot stop
    # one, and a job that never reports a phase is a job the UI shows as idle.
    (
        "fix: the phases are never announced, so a queued patch shows no progress",
        "fix.py",
        '    _phase("detecting what needs fixing")\n',
        "",
        "a queued fix reports its phases to the job",
    ),
    (
        "fix: submit_many hands back its own jobs but the caller's queue is "
        "replaced, so a cancel aimed at it hits nothing",
        "fix.py",
        "    if manager is None:\n        manager = jobs_mod.JobManager(max_running=limit)",
        "    manager = jobs_mod.JobManager(max_running=limit)",
        "a caller that supplies the queue gets that queue back",
    ),
    (
        "fix: the outcome is no longer parked on the job, so a UI's report reads "
        "a stopped run instead of its result",
        "fix.py",
        '        job.payload["fix"] = outcome.to_dict()\n',
        "",
        "the job carries the outcome back for the report",
    ),
    (
        "fix: a single directory is no longer queued, so a one-game UI request has "
        "no job to watch",
        "fix.py",
        "    submitted = [manager.submit(index, str(directory), work)\n"
        "                 for index, directory in enumerate(dirs, 1)]",
        "    submitted = ([manager.submit(1, str(dirs[0]), work)]\n"
        "                 if len(dirs) == 1 else [])",
        "submit_many queues every directory, not just the first",
    ),
    (
        "fix: a stop is reported as an ordinary failure, so a script cannot tell "
        "a stopped patch from a broken one",
        "fix.py",
        'CANCELLED_STATE_EXIT = 130',
        'CANCELLED_STATE_EXIT = FAILED',
        "it gets its own exit code, matching a Ctrl-C",
    ),
    (
        "fix: a failure alongside a stop downgrades to a stop, so 're-run these' "
        "and 'these are done' answer the same thing",
        "fix.py",
        "    if (all(o.state == CANCELLED_STATE or o.ok for o in outcomes)\n"
        "            and any(o.state == CANCELLED_STATE for o in outcomes)):\n"
        "        return CANCELLED_STATE_EXIT",
        "    if any(o.state == CANCELLED_STATE for o in outcomes):\n"
        "        return CANCELLED_STATE_EXIT",
        "a failure alongside a stop is still a failure",
    ),
    (
        "fix: the stop check is never consulted, so a cancelled job runs every "
        "executable to the end",
        "fix.py",
        "        if _stop_requested():\n"
        "            say(\"stopped before the next executable; this game is left "
        "half-done, \"\n"
        "                \"so `zaku fix --restore` is the way back\")\n"
        "            return finish(CANCELLED_STATE, False,\n"
        "                          detail=join_and(out.unpacked),\n"
        "                          reason=\"stopped between executables\")\n",
        "",
        "the stop check is never consulted",
    ),
    (
        "refusal: the fix and download refusals share one code, so a UI shows the "
        "download advice for an in-place patch",
        "zakuro_cli.py",
        'code="steam_library_fix", dest=dest, library=candidate,',
        'code="steam_library_download", dest=dest, library=candidate,',
        "the download refusal has its own code, so the two are distinct",
    ),
    (
        "refusal: the library is not carried, so a UI cannot say which library was "
        "found",
        "zakuro_cli.py",
        "code=\"steam_library_fix\", dest=dest, library=candidate,",
        "code=\"steam_library_fix\", dest=dest, library=\"\",",
        "the library it found, which is a different path",
    ),
    (
        "refusal: the destination is not carried, so a UI cannot name what it "
        "refused",
        "zakuro_cli.py",
        "code=\"steam_library_fix\", dest=dest, library=candidate,",
        "code=\"steam_library_fix\", dest=\"\", library=candidate,",
        "the refusal names the destination it refused",
    ),
    (
        "checkpoint: the record matches on the depot id alone, so a new build is "
        "served by the old one's note",
        "checkpoint.py",
        '    if _as_int(entry.get("manifest")) != int(manifest):',
        '    if False:',
        "another build of the same depot is not covered by that record",
    ),
    (
        "checkpoint: a file written by another version is read anyway, so an "
        "unrecognised shape is trusted",
        "checkpoint.py",
        '    if _as_int(data.get("version")) != VERSION:',
        '    if False:',
        "a file from another version is ignored rather than misread",
    ),
    (
        "checkpoint: a record is trusted over the folder, so a depot whose files "
        "were deleted is never fetched again",
        "fetch.py",
        '                        and census["files"] == census["expected"]):',
        '                        and True):',
        "a folder that lost a file is fetched again",
    ),
    (
        "checkpoint: --validate is ignored and the depot is skipped anyway, which "
        "is the flag doing nothing",
        "fetch.py",
        "        if not options.validate:",
        "        if True:",
        "--validate ignores the record and fetches the depot again",
    ),
    (
        "watchdog: a child that produces nothing is waited on forever, which is "
        "the hung content server the watch exists for",
        "depotdownloader.py",
        "                if (not asked and not hashing.is_set()\n"
        "                        and now - last_activity >= STUCK_TIMEOUT):",
        "                if False:",
        "a child that says nothing and writes nothing is stopped instead of "
        "waited on",
    ),
    (
        "watchdog: a child that is hashing is killed for it, so every retry "
        "redoes the same hashing from the start",
        "depotdownloader.py",
        "                if (not asked and not hashing.is_set()\n"
        "                        and now - last_activity >= STUCK_TIMEOUT):",
        "                if (not asked and now - last_activity >= STUCK_TIMEOUT):",
        "a child that says it is validating is not stopped, because hashing "
        "prints nothing and kills nothing but time",
    ),
    (
        "watchdog: bytes on disk are not treated as production, so a download "
        "that has no per-file output is killed for being quiet",
        "depotdownloader.py",
        "                    if size != last_size:\n"
        "                        last_size = size\n"
        "                        last_activity = now",
        "                    if size != last_size:\n"
        "                        last_size = size",
        "a child that writes without printing is left alone, because bytes "
        "moving is production even when nothing is said",
    ),
    (
        "watchdog: a stall is reported as the operator's stop, so the depot is "
        "dropped instead of retried",
        "depotdownloader.py",
        "    was_cancelled = returncode != 0 and _asked_to_stop(cancel)",
        "    was_cancelled = returncode != 0",
        "and it is not reported as the operator's stop, which is what makes it "
        "retryable rather than dropped",
    ),
    (
        "watchdog: a stall is not retried, so a dropped connection costs the "
        "whole depot",
        "fetch.py",
        "    if report.get(\"stuck\"):",
        "    if False:",
        "so the depot is tried again rather than dropped",
    ),
    (
        "watchdog: the retry after a stall does not validate, so the files the "
        "killed child left at full length are skipped and reported complete",
        "fetch.py",
        "            validate=bool(options.validate) or force_validate,",
        "            validate=bool(options.validate),",
        "a retry after a stall is a validating one, so the full-length files it "
        "left get hashed instead of skipped",
    ),
    (
        "watchdog: the stall is never carried to the next try, so the forced "
        "validation never happens",
        "fetch.py",
        "                                force_validate=bool(report.get(\"stuck\")))",
        "                                force_validate=False)",
        "the first try does not validate, and every try after a stall does",
    ),
    (
        "watchdog: a refusal-shaped line from earlier in a stalled run becomes "
        "the reported reason, so the retry is withheld",
        "fetch.py",
        "    elif result.stuck:",
        "    elif False:",
        "the stall is the reported reason, not a refusal the same run printed "
        "earlier",
    ),
    (
        "retry: a genuine refusal is retried three times, so the one sentence "
        "saying why is buried under two delays",
        "fetch.py",
        "    if why.startswith(dd.UNRECOGNISED):",
        "    if True:",
        "a refusal is not retried, because Steam says the same thing every time",
    ),
    (
        "retry: every gap is the same length, so a host that is down is asked "
        "again as quickly as one that dropped a single chunk",
        "fetch.py",
        "        wait = RETRY_BACKOFF * attempt",
        "        wait = RETRY_BACKOFF",
        "and each gap is longer than the one before it",
    ),
    (
        "retry: there is one attempt and no loop, so a depot lost to a dropped "
        "stream stays lost",
        "fetch.py",
        "RETRY_ATTEMPTS = 3",
        "RETRY_ATTEMPTS = 1",
        "a dropped connection is tried again, and the retry is what made the "
        "depot arrive",
    ),
    (
        # Single line on purpose: `zakuro_cli.py` arrives with CRLF endings
        # from a checkout, so a multi-line pattern here would SKIP rather than
        # measure. This one restores the defect exactly -- the early `--out`
        # guard stops being reported, the `Refusal` escapes `main()` again, and
        # the interpreter prints `SystemExit.code` (the label) instead of the
        # sentence the operator needs.
        "refusal: the early --out refusal escapes main() again, so the process "
        "prints its code and not the sentence",
        "zakuro_cli.py",
        "        except Refusal as exc:",
        "        except ZeroDivisionError as exc:",
        "is refused by the startup guard",
    ),
    (
        "refusal: what was refused is not recorded, so 'fix' and 'download' are "
        "indistinguishable to a caller",
        "zakuro_cli.py",
        "code=\"steam_library_fix\", dest=dest, library=candidate,\n"
        "                    what=what)",
        "code=\"steam_library_fix\", dest=dest, library=candidate,\n"
        "                    what=\"\")",
        "records which operation was refused",
    ),
    (
        "refusal: the code is dropped from the payload, so a UI is back to parsing "
        "the sentence",
        "zakuro_cli.py",
        'return {"error": "refused", "code": self.code, "what": self.what,',
        'return {"error": "refused", "what": self.what,',
        "carries a stable code, not only a sentence",
    ),
    (
        "config: the override is ignored, so a test or a portable install cannot "
        "move the config",
        "zakuro_cli.py",
        '    override = (override or "").strip()\n'
        '    if override:\n        return Path(override).expanduser()\n',
        "",
        "ZAKURO_CONFIG_HOME wins outright, on either platform",
    ),
    (
        "config: Windows is sent to a POSIX path, so a Git Bash user gets "
        "~/.config/zaku",
        "zakuro_cli.py",
        "    if nt:\n        base = (appdata or \"\").strip()",
        "    if not nt:\n        base = (appdata or \"\").strip()",
        "on Windows it is under %APPDATA%, named zaku",
    ),
    (
        "config: Windows honours XDG_CONFIG_HOME, so Git Bash redirects the config "
        "to a POSIX path",
        "zakuro_cli.py",
        "    if nt:\n        base = (appdata or \"\").strip()\n"
        "        return Path(base).expanduser() / \"zaku\" if base else (\n"
        "            Path.home() / \"AppData\" / \"Roaming\" / \"zaku\")",
        "    if nt:\n        base = (xdg or appdata or \"\").strip()\n"
        "        return Path(base).expanduser() / \"zaku\" if base else (\n"
        "            Path.home() / \"AppData\" / \"Roaming\" / \"zaku\")",
        "Windows ignores XDG_CONFIG_HOME",
    ),
    (
        "config: no XDG_CONFIG_HOME raises instead of falling back, so a bare "
        "Linux login cannot start",
        "zakuro_cli.py",
        "    base = (xdg or \"\").strip()\n"
        "    return Path(base).expanduser() / \"zaku\" if base else (\n"
        "        Path.home() / \".config\" / \"zaku\")",
        "    base = (xdg or \"\").strip()\n"
        "    return Path(base).expanduser() / \"zaku\"",
        "no XDG_CONFIG_HOME falls back to ~/.config/zaku",
    ),
    (
        "config: the platform file is consulted only after ./config.json, so a "
        "run from a checkout still reads the wrong one",
        "zakuro_cli.py",
        "        platform_default = config_file()\n"
        "        if platform_default.is_file():\n"
        "            path = str(platform_default)\n"
        "    if not path:\n"
        "        cwd_default = Path.cwd() / \"config.json\"\n"
        "        path = str(cwd_default) if cwd_default.is_file() else \"\"",
        "        cwd_default = Path.cwd() / \"config.json\"\n"
        "        path = str(cwd_default) if cwd_default.is_file() else \"\"\n"
        "    if not path:\n"
        "        platform_default = config_file()\n"
        "        if platform_default.is_file():\n"
        "            path = str(platform_default)",
        "the platform file beats ./config.json",
    ),
    (
        "config: ./config.json stops being found at all, so a checkout that "
        "configured itself the old way goes back to defaults",
        "zakuro_cli.py",
        "        cwd_default = Path.cwd() / \"config.json\"\n"
        "        path = str(cwd_default) if cwd_default.is_file() else \"\"",
        "        path = \"\"",
        "./config.json is still found when it is the only one there",
    ),
    (
        "config: ZAKURO_CONFIG is dropped, so a second install cannot point at a "
        "config file without --config",
        "zakuro_cli.py",
        "        named = os.environ.get(\"ZAKURO_CONFIG\", \"\").strip()\n"
        "        if named:\n            path = named\n",
        "        named = \"\"\n        if named:\n            path = named\n",
        "ZAKURO_CONFIG beats the platform home",
    ),
    (
        "config: an explicit --config is ignored, so the flag prints in --help and "
        "does nothing",
        "zakuro_cli.py",
        "        if token == \"--config\" and i + 1 < len(argv):\n"
        "            path = argv[i + 1]\n"
        "        elif token.startswith(\"--config=\"):\n"
        "            path = token.split(\"=\", 1)[1]",
        "        if token.startswith(\"--config=\"):\n"
        "            path = token.split(\"=\", 1)[1]",
        "an explicit --config beats the environment",
    ),
    (
        "config: --init overwrites an existing file, so a user's settings are lost "
        "to a typo",
        "zakuro_cli.py",
        "        if target.exists():\n"
        "            raise SystemExit(f\"{target} already exists; edit it rather than \"\n"
        "                             f\"having it replaced\")\n",
        "",
        "--init will not replace a file somebody chose",
    ),
    (
        "library: a re-fetch overwrites the previous line, so the build this "
        "machine had before is gone",
        "library.py",
        "def append(entry: Entry) -> Path:",
        "def append(entry: Entry) -> Path:\n"
        "    # MUTATION: rewrite rather than append\n"
        "    _t = path()\n"
        "    _lines = [l for l in _t.read_text(encoding='utf-8').splitlines()\n"
        "              if l.strip()] if _t.exists() else []\n"
        "    _lines = [l for l in _lines\n"
        "               if not l.strip().startswith('{')\n"
        "               or json.loads(l).get('appid') != entry.appid]\n"
        "    _lines.append(json.dumps(entry.to_dict(), default=str, sort_keys=True))\n"
        "    _t.parent.mkdir(parents=True, exist_ok=True)\n"
        "    _t.write_text('\\n'.join(_lines) + '\\n', encoding='utf-8')\n"
        "    return _t",
        "a re-fetch appends rather than replacing",
    ),
    (
        "library: the build source is dropped, so a zero build id is "
        "indistinguishable from one that was never asked for",
        "library.py",
        '            build_source="appinfo" if int(record.buildid or 0) else "none",',
        '            build_source="",',
        "no build id is 'none', not a zero read as one",
    ),
    (
        "library: a truncated line aborts the read, so one interrupted append "
        "hides the entire history",
        "library.py",
        "        except (json.JSONDecodeError, ValueError):\n            continue",
        "        except (json.JSONDecodeError, ValueError):\n"
        "            return out",
        "a truncated line costs that line, not the history",
    ),
    (
        "library: a fix note rewrites the fetch line instead of appending, so "
        "fetching the app loses the record that it was fetched before patching",
        "library.py",
        "        \"applied_at\": str(applied_at or buildinfo.now()),\n"
        "    }\n    return append(merged)",
        "        \"applied_at\": str(applied_at or buildinfo.now()),\n"
        "    }\n    merged.fix = {}\n    return append(merged)",
        "and it carries what was done",
    ),
    (
        "library: a fix is recorded for an app this machine never fetched, so "
        "the history becomes a list of folders instead of downloads",
        "library.py",
        "    known = entries.get(int(appid))\n    if known is None:\n        return path()",
        "    known = entries.get(int(appid))\n    if known is None:\n"
        "        return append(Entry(appid=int(appid)))",
        "noting a fix for an app never fetched here records nothing",
    ),
    (
        "library: key origins are written as raw values rather than counts, so "
        "the history becomes a key store",
        "library.py",
        "            key_origins={str(k): int(v)\n"
        "                         for k, v in (raw.get(\"key_origins\") or {}).items()},",
        "            key_origins=dict(raw.get(\"key_origins\") or {}),",
        "a key pasted into key origins does not survive as a key",
    ),
    (
        "library: the depot and manifest ids are not carried, so the history "
        "cannot say which build a folder holds",
        "library.py",
        "            depots=[dict(d) for d in (raw.get(\"depots\") or [])\n"
        "                    if isinstance(d, dict)],",
        "            depots=[],",
        "the depot and manifest ids travel with it",
    ),
    (
        "library: an unchecked folder is recorded as missing, so 'not looked' and "
        "'gone' become the same answer",
        "library.py",
        "        \"exists\": exists,",
        "        \"exists\": bool(exists),",
        "nobody having looked is not recorded as missing",
    ),
    (
        "library: a missing history is an error rather than an empty answer, so "
        "a machine that has fetched nothing cannot be asked what it has",
        "library.py",
        "    try:\n        text = path().read_text(encoding=\"utf-8\")\n"
        "    except OSError:\n        return []",
        "    if not path().exists():\n"
        "        raise FileNotFoundError(path())\n"
        "    text = path().read_text(encoding=\"utf-8\")",
        "an empty history reads as no entries, not an error",
    ),

    # ---- the download-tuning flags. Each of these was a flag that looked real
    # in --help and did nothing, or a parameter that did not exist.
    (
        "tuning: download_depot stops forwarding extra, so luatools and get lose "
        "-cellid and -use-lancache again",
        "depotdownloader.py",
        "                      keys_file=keys_file, app_token=app_token,\n"
        "                      extra=extra)",
        "                      keys_file=keys_file, app_token=app_token)",
        "forwards extra to build_argv",
    ),
    (
        "tuning: batch stops passing its flags to the downloader, so the eleven "
        "it declares are dropped a second time",
        "batch.py",
        "        extra=options.extra,\n",
        "",
        "batch passes it to the downloader",
    ),
    (
        "tuning: --cellid is passed through unvalidated again, so a typo reaches "
        "the downloader as -cellid abc",
        "zakuro_cli.py",
        "    if not raw.isdigit():",
        "    if False:",
        "'abc' is refused by name",
    ),
    (
        "tuning: --max-threads stops winning over --max-downloads, so two "
        "spellings of one knob silently pick the newer",
        "zakuro_cli.py",
        "    return threads or downloads",
        "    return downloads or threads",
        "both given resolves to --max-threads",
    ),

    # ---- the build record
    (
        "buildinfo: Zakuinfo.txt counts as content again, so every re-run after "
        "a clean fetch re-validates 53 GiB",
        "zakuro_cli.py",
        "    not_content = {fetch.DOWNLOADER_STATE, buildinfo.INFO_NAME, \".zaku\"}",
        "    not_content = {fetch.DOWNLOADER_STATE}",
        "holding only the record is not a resume",
    ),
    (
        "buildinfo: the manifest's own date is no longer read, so the build's "
        "date is missing from the file that exists to record it",
        "depotdownloader.py",
        r'r"^\s*Manifest\s+(\d+)\s*\(([^)]+)\)\s*$", re.IGNORECASE)',
        r'r"^\s*Manifest\s+(\d+)\s*$", re.IGNORECASE)',
        "the manifest's own date is read",
    ),
    (
        "buildinfo: the date's parentheses stop being required and the line "
        "stops being anchored, so the date-less 'Already have manifest N for "
        "depot D' line is filed as a date and every fetch is recorded under a "
        "wrong day",
        "depotdownloader.py",
        r'r"^\s*Manifest\s+(\d+)\s*\(([^)]+)\)\s*$", re.IGNORECASE)',
        r'r"Manifest\s+(\d+)\s*\(?([^)]*)\)?", re.IGNORECASE)',
        "no date, is not mistaken for it",
    ),
    (
        "buildinfo: the record is written non-atomically, so a truncated "
        "Zakuinfo.txt can name a build that was never fetched",
        "buildinfo.py",
        "            scratch.write_text(payload, encoding=\"utf-8\")\n"
        "            scratch.replace(where)",
        "            where.write_text(payload, encoding=\"utf-8\")",
        "writes through a .part beside its target",
    ),
    (
        "buildinfo: an unreadable record raises instead of reading as absent, "
        "so every command on such a folder crashes",
        "buildinfo.py",
        "    except (OSError, ValueError, safepath.Outside):\n        raw = None",
        "    except AttributeError:\n        raw = None",
        "never raises",
    ),
    (
        "buildinfo: an empty Zakuinfo.txt reads as a record with no depots, so "
        "verify concludes the folder has no depots rather than that it does not "
        "know",
        "buildinfo.py",
        "    if not record.depots and not record.appid:\n        return None",
        "    if False:\n        return None",
        "empty readable file with no JSON reads as None",
    ),

    # ---- the two-Streams guard
    (
        "conflict: a fix shipping its own Steam API is applied over a game zaku "
        "fix already patched, which is how 007 First Light crashed on launch",
        "fixapply.py",
        '    clash = "" if options.force else _conflict(root, members)',
        '    clash = ""',
        "supplying its own Steam API over a game",
    ),
    (
        "conflict: a game-supplied winmm.dll is taken for our proxy, so a clean "
        "game is refused and the operator learns to pass --force",
        "fixapply.py",
        '    for name in ("steamclient64.dll", "steamclient.dll", "coldloader.dll"):',
        '    for name in ("steamclient64.dll", "steamclient.dll",\n'
        '                 "coldloader.dll", "winmm.dll", "version.dll"):',
        "game-supplied winmm.dll is NOT our proxy",
    ),

    # ---- the build the fix is for. The crash's actual cause, which is why these
    # exist: a fix applied to a build it was not made for.
    (
        "build: the mismatch check stops comparing, so a fix is applied over "
        "any build again",
        "fixapply.py",
        "        if ours <= theirs:",
        "        if True:",
        "a fix whose lua pins a different build is refused",
    ),
    (
        "build: the folder's own build is thrown away, so the check compares an "
        "empty set and no mismatch is ever found",
        "fixapply.py",
        "    ours = {manifest for _depot, manifest in pinned}",
        "    ours = set()",
        "a fix whose lua pins a different build is refused",
    ),
    (
        "build: a lua naming extra DLC depots is called a disagreement, so a "
        "fix carrying DLC pins can never be applied",
        "fixapply.py",
        "        if ours <= theirs:",
        "        if ours == theirs:",
        "extra DLC depots the folder lacks is a",
    ),
    (
        "record: only one of the two record parsers learns the build field, so "
        "`zaku fixes --applied` says it was not recorded",
        "fixrecord.py",
        "        manifests=[m for m in (_as_int(x) for x in manifests) if m],\n",
        "",
        "`list_all` sees it too",
    ),
    (
        "record: the build field stops being type-checked, so a record holding "
        "a string where a list belongs reads as its characters",
        "fixrecord.py",
        "    manifests = (data.get(\"manifests\")\n"
        "                 if isinstance(data.get(\"manifests\"), list) else [])",
        "    manifests = data.get(\"manifests\") or []",
        "build field is a string reads as no",
    ),
    (
        "lua: the build id is printed bare again, where it reads like a fix id "
        "rather than a Steam build",
        "gamefixes.py",
        '    build = f"build {fix.title}" if fix.title else "no build id"',
        '    build = fix.title or "no build id"',
        "build id is labelled as a build",
    ),
    (
        "lua: a Steam root is accepted without checking it is one, so any "
        "directory reports 'you have no pinning lua'",
        "zakuro_cli.py",
        "    if (root / \"steamapps\").is_dir() or (root / \"config\").is_dir():\n"
        "        return root\n    return None",
        "    return root",
        "is not a Steam install is refused",
    ),

    # ---- the batch hole: `zaku batch --fix --game-fixes` was reaching the same
    # crash by a route the guard could not see.
    (
        "batch: from_download stops fetching the fix's lua, so a batch applies a "
        "stale fix to the current build exactly as app 3768760 crashed",
        "fixapply.py",
        "    elif fix.has_slot(gamefixes.SLOT_MANIFEST):\n"
        "        where = Path(lua_dest).expanduser() if lua_dest else target.parent",
        "    elif False:\n"
        "        where = Path(lua_dest).expanduser() if lua_dest else target.parent",
        "the manifest slot is fetched",
    ),
    (
        "batch: the fetched lua is not handed to the apply, so it is downloaded "
        "and then ignored",
        "fixapply.py",
        "    return apply_zip(game_dir, target, fix.id, title=fix.title, appid=appid,\n"
        "                     for_lua=lua_path)",
        "    return apply_zip(game_dir, target, fix.id, title=fix.title, appid=appid)",
        "from_download: the fetched lua reaches the guard",
    ),
    (
        "batch: a fix whose build-pinning lua cannot be fetched is applied "
        "unchecked anyway, which is the crash this path was added to stop",
        "fixapply.py",
        "        except gamefixes.Unreachable as exc:\n"
        "            out = Outcome(game=str(game_dir), fix_id=fix.id, "
        "title=fix.title,",
        "        except gamefixes.Unreachable as exc:\n"
        "            pass\n"
        "        if False:\n"
        "            out = Outcome(game=str(game_dir), fix_id=fix.id, "
        "title=fix.title,",
        "from_download: a fix that pins a build whose lua cannot be fetched is "
        "refused, not applied unchecked",
    ),

    # ---- `--fetch`: the whole workflow
    # ---- the manifest sidecar: the fix that made 3768760 installable

    (
        "sidecar: a lua with no .manifest beside it stops fetching one, so the "
        "run asks Steam for a manifest request code and dies 401 on a build the "
        "session does not own",
        "zakuro_cli.py",
        "        sidecar = _manifest_sidecar(depot_id, manifest, lua, out_root,\n"
        "                                    getattr(ctx.args, \"manifest_source\", \"auto\"),\n"
        "                                    plan.appid)",
        "        sidecar = None",
        "sidecar: a lua with no .manifest beside it fetches one, because asking "
        "Steam for the build by number needs an entitlement the anonymous "
        "session does not have",
    ),
    (
        "sidecar: the fetched file is never handed to the downloader, so "
        "-manifestfile is not passed and the code lookup is back",
        "zakuro_cli.py",
        "        if sidecar is not None:\n            manifest_files[depot_id] = sidecar",
        "        if False:\n            manifest_files[depot_id] = sidecar",
        "sidecar: and the fetched file is handed to the downloader, so "
        "-manifestfile is passed and the code lookup is skipped",
    ),
    (
        "route: `zaku luatools` stops fetching the listing, so the command "
        "--fetch actually calls is back to asking Steam and dying 401",
        "zakuro_cli.py",
        "            if not files.get(entry.depot_id) and pkg.lua is not None:",
        "            if False and pkg.lua is not None:",
        "route: `zaku luatools` on a bare lua fetches the manifest listing, not "
        "just `zaku depots --source` -- two code paths resolve one lua, and only "
        "the one --fetch calls was reaching the download",
    ),
    (
        "sidecar: a .manifest already beside the lua is fetched again anyway, "
        "which can silently replace the build the user shipped",
        "zakuro_cli.py",
        "    beside = lua.parent / cdn.manifest_name(depot_id, manifest_id)\n"
        "    if beside.is_file():\n        return beside",
        "    beside = lua.parent / cdn.manifest_name(depot_id, manifest_id)\n"
        "    if False:\n        return beside",
        "sidecar: a .manifest already beside the lua is used as it is, with no "
        "fetch -- a file the user shipped is the one they mean",
    ),
    (
        "sidecar: a mirror answering with a different build is accepted, so a "
        "build nobody asked for is downloaded",
        "zakuro_cli.py",
        "    if info is None or info.depot_id != depot_id or info.manifest_id != manifest_id:",
        "    if False:",
        "sidecar: a mirror answering with a different build is refused rather "
        "than downloaded -- that is a successful fetch of a depot nobody asked "
        "for",
    ),
    (
        "sidecar: an unreadable answer is accepted",
        "zakuro_cli.py",
        "    if info is None or info.depot_id != depot_id or info.manifest_id != manifest_id:",
        "    if info is not None and False:",
        "sidecar: an unreadable answer is refused, not downloaded",
    ),
    (
        "sidecar: when no mirror answers the run refuses outright, taking the "
        "many depots that are anonymous-downloadable with it",
        "zakuro_cli.py",
        "        return None\n    # `fetch_manifest` verifies the ids itself",
        "        raise SystemExit('no manifest available')\n"
        "    # `fetch_manifest` verifies the ids itself",
        "sidecar: when no mirror answers the run still proceeds, because some "
        "depots are anonymous -- but the 401 is named up front",
    ),
    (
        "credential: a bad depot key is counted as a credential refusal, so the "
        "message tells the operator to look for a token instead of a key",
        "depotdownloader.py",
        "        if _REFUSED.search(line) and _CREDENTIAL.search(line):",
        "        if _REFUSED.search(line):",
        "credential: a bad depot key is NOT a credential refusal -- it is a key "
        "problem and a token problem has a different answer",
    ),
    (
        "credential: a zero exit is read as a credential refusal, so a "
        "successful download is reported as a refused token",
        "depotdownloader.py",
        "    if getattr(result, \"code\", 0) == 0:\n        return False\n"
        "    for line in getattr(result, \"all_lines\", None) or ():",
        "    for line in getattr(result, \"all_lines\", None) or ():",
        "credential: an exit code of 0 is never a credential refusal, however "
        "the log reads -- the log explains, the exit code decides",
    ),

    (
        "fetch: with a token and no lua on the machine, the fix's manifest "
        "slot is not fetched, so the build is a guess again",
        "zakuro_cli.py",
        "        gamefixes.download(fix.id, gamefixes.SLOT_MANIFEST, lua, token=token)",
        "        pass",
        "with a token and no lua on the machine, the fix's manifest slot is "
        "fetched rather than refused",
    ),
    (
        "fetch: with a token and no --from, the fix's zip is not fetched",
        "zakuro_cli.py",
        "    archive = Path(args.from_zip).expanduser() if getattr(args, \"from_zip\", \"\") else None",
        "    archive = Path(args.from_zip).expanduser() if getattr(args, \"from_zip\", \"\") else None\n"
        "    if archive is None:\n        archive = out_dir / \"already-here.zip\"",
        "with a token and no --from, the fix's zip is fetched from the fix slot",
    ),
    (
        "fetch: the lua is skipped, so the build is fetched from whatever the "
        "package pins rather than the one the fix was made for",
        "zakuro_cli.py",
        "    if lua is None and fix.has_slot(gamefixes.SLOT_MANIFEST):",
        "    if False:",
        "with no lua on this machine and no token, it refuses",
    ),
    (
        "fetch: the order is inverted, so the fix is applied over whatever "
        "download happened to be on disk",
        "zakuro_cli.py",
        "    if lua is not None and lua.is_file():\n        step(f\"downloading the build it names, via {lua}\")",
        "    if False:\n        step(f\"downloading the build it names, via {lua}\")",
        "the order is lua, then the build",
    ),
    (
        "fetch: a rehearsal stops halfway with a failure, because the apply "
        "refuses a folder a dry run never created",
        "zakuro_cli.py",
        "        if dest.is_dir():\n            try:\n                applied = cmd_fixapply(_sub_args(ctx, argv))",
        "        if True:\n            try:\n                applied = cmd_fixapply(_sub_args(ctx, argv))",
        "the rehearsal succeeds end to end",
    ),
    (
        "fetch: composing a sub-command leaves the caller's flags swapped, so a "
        "second run in the same process breaks",
        "zakuro_cli.py",
        "        finally:\n            ctx.args = args\n        if code:",
        "        finally:\n            pass\n        if code:",
        "the caller's namespace object is the one left behind",
    ),
    (
"fetch: with no lua and no token it carries on instead of refusing, "
   "which is the crash it exists to prevent",
   "zakuro_cli.py",
   "        if not token:\n            raise SystemExit(\n"
   "                f\"this fix pins the build it was made for in a lua",
   "        if False:\n            raise SystemExit(\n"
   "                f\"this fix pins the build it was made for in a lua",
   # **The `expect` moved when the token resolver did.** This used to fire on
   # `gamefixes`' own refusal, because `gamefixes.env_token` was what produced
   # the empty token. The resolver now lives in `fixauth`, so the refusal is
   # `_fetch_one_fix`'s own and a neighbouring check in the same batch answers
   # first. A mutation that fires against the wrong check is not passing, and a
   # driver that reports it as passing is worse than one that reports a failure.
   "fetch: with no token and no lua, it refuses rather than guessing the build",
   ),

    # ---- flags that were accepted and did nothing
    # Both were found by reading the source after a session ended, and neither
    # had a check at all -- which is why they survived. The mutations below are
    # what makes the new checks trustworthy: each re-introduces the exact fault
    # and the named check has to go red.

    (
        "login: --login is not forwarded into the luatools call that does the "
        "download, so --fetch runs anonymous and a depot needing an app token "
        "fails with a 401 no flag can change",
        "zakuro_cli.py",
        "        if getattr(args, \"login\", False):\n            argv.append(\"--login\")",
        "        if False:\n            argv.append(\"--login\")",
        "login: --fetch --login is forwarded to the download it composes, so a "
        "depot needing an app token is reachable",
    ),
    (
        "login: the forwarding sends the credential into the inner argv too, "
        "where a log line or a process table would show it",
        "zakuro_cli.py",
        "        for flag, name in ((\"--config-vdf\", \"config_vdf\"),\n"
        "                           (\"--depotdownloader\", \"depotdownloader\")):\n"
        "            value = (getattr(args, name, \"\") or \"\").strip()\n"
        "            if value:\n                argv += [flag, value]",
        "        for flag, name, value in ((\"--config-vdf\", \"config_vdf\",\n"
        "                                   (getattr(args, \"config_vdf\", \"\") or \"\")),\n"
        "                                  (\"--depotdownloader\", \"depotdownloader\",\n"
        "                                   (getattr(args, \"depotdownloader\", \"\") or \"\")),\n"
        "                                  (\"--steam-pass\", \"steam_pass\",\n"
        "                                   getattr(ctx.creds, \"password\", \"\"))):\n"
        "            value = (value or \"\").strip()\n"
        "            if value:\n                argv += [flag, value]",
        "login: a credential supplied on the command line is carried on ctx.creds "
        "and not spliced into the composed argv",
    ),
    (
        "login: `zaku fixes` stops carrying the auth group, so it has no "
        "--steam-user/--steam-pass and `main()` reads an attribute that is not "
        "there -- the flag --login parses either way, which is why the first "
        "version of this check went blind against it",
        "zakuro_cli.py",
        "p = sub.add_parser(\"fixes\", parents=[auth],",
        "p = sub.add_parser(\"fixes\", parents=[],",
        "login: and it carries the auth group's credential flags, which it did "
        "not before -- `main()` reads args.steam_user whenever auth is set, so "
        "without the group there is no way to name an account",
    ),
    (
        "slot: --slot manifest is accepted and quietly fetches the archive "
        "instead, which is a flag heard and ignored",
        "zakuro_cli.py",
        "    if wanted_slot == gamefixes.SLOT_MANIFEST:\n        raise SystemExit(\n"
        "            \"Ryuu publishes no `manifest` slot.",
        "    if False:\n        raise SystemExit(\n"
        "            \"Ryuu publishes no `manifest` slot.",
        "slot: `--slot manifest` on Ryuu is refused with the reason, not silently "
        "fetching the archive instead",
    ),
    (
        "slot: a slot name that does not exist is accepted, so a typo is "
        "silently treated as no filter at all",
        "zakuro_cli.py",
        "    if wanted_slot and wanted_slot not in gamefixes.SLOTS:\n"
        "        raise SystemExit(\n            f\"--slot {wanted_slot!r} is not a slot.",
        "    if False:\n        raise SystemExit(\n"
        "            f\"--slot {wanted_slot!r} is not a slot.",
        "slot: a slot that does not exist is refused, and names the two that do",
    ),

    # ---- the lua.tools token route, 2026-10-11. The first of these is the one
    # the whole refusal sentence hangs on: the message used to tell the operator
    # to run `/login` in the Discord bot, which is advice the tool could not let
    # them act on. Now it can, and this is what keeps it that way.
    (
        "luatoolsauth: an expired code and an unknown code are reported the same "
        "way, so the operator is sent to the wrong place every time",
        "luatoolsauth.py",
        '    if status == 410:\n        raise LoginFailed(\n            "that code has expired.',
        '    if False:\n        raise LoginFailed(\n            "that code has expired.',
        "luatoolsauth: an expired code says so",
    ),
    (
        "luatoolsauth: the code is sent as pasted, so a lower-case or spaced one "
        "burns a redemption that cannot be retried for five minutes",
        "luatoolsauth.py",
        '    text = (code or "").strip().upper().replace(" ", "")',
        '    text = (code or "").strip()',
        "luatoolsauth: the code is trimmed, uppercased",
    ),
    (
        "luatoolsauth: the magic-link verify stops declaring its type, and "
        "Supabase does not recognise the call -- a route that 200s into nonsense",
        "luatoolsauth.py",
        '{"type": "magiclink", "token_hash": magic}',
        '{"token_hash": magic}',
        "luatoolsauth: the magic-link verify carries `type: magiclink`",
    ),
    (
        "luatoolsauth: expires_in is read as an epoch instead of seconds-from-now, "
        "so every session claims to be valid for fifty years",
        "luatoolsauth.py",
        "    if payload.get(\"expires_in\"):\n        try:\n            expires_at = time.time() + float(payload[\"expires_in\"])",
        "    if payload.get(\"expires_in\"):\n        try:\n            expires_at = float(payload[\"expires_in\"])",
        "luatoolsauth: `expires_in` is seconds from now",
    ),
    (
        "luatoolsauth: to_dict carries the access token, which puts a live "
        "credential in every --json the operator runs",
        "luatoolsauth.py",
        '        return {"present": bool(self.access), "expires_at": self.expires_at,',
        '        return {"present": bool(self.access), "access": self.access,\n                "expires_at": self.expires_at,',
        "luatoolsauth: to_dict() carries neither secret",
    ),
    (
        "luatoolsauth: a renewal that returns no refresh token silently drops "
        "the old one, so the session works exactly once",
        "luatoolsauth.py",
        "    return renewed if renewed.refresh else Session(\n        access=renewed.access, refresh=session.refresh,",
        "    return Session(\n        access=renewed.access, refresh=renewed.refresh,",
        "luatoolsauth: and keeps the old refresh token",
    ),
    (
        "fixauth: the stored session outranks ZY_FIXES_TOKEN, so a variable the "
        "operator exported by hand is silently ignored",
        "fixauth.py",
        "    from_env = os.environ.get(LUA_ENV_TOKEN, \"\").strip()\n    if from_env:\n        return from_env",
        "    from_env = os.environ.get(LUA_ENV_TOKEN, \"\").strip()",
        "fixauth: ZY_FIXES_TOKEN in the environment outranks the stored session",
    ),
    (
        "fixauth: an expired session with nothing to renew it is returned as a "
        "bearer anyway, so the service answers 401 and the refusal blames the "
        "token rather than the missing refresh",
        "fixauth.py",
        '        log.warn(f"{lua_session_path(directory)} holds a lua.tools session with "\n                 f"no refresh token, and it has expired. Browsing still works; "\n                 f"downloading a fix needs a new one -- run `zaku auth luatools "\n                 f"--code` again.")\n        return ""',
        '        return session.access',
        "fixauth: an expired session with no refresh token is guest",
    ),
    (
        "fixauth: describe_lua hands the access token back, so `zaku auth status` "
        "prints a live credential",
        "fixauth.py",
        '    out = {"service": "luatools", "path": str(path), "exists": path.is_file(),\n           "present": bool(session.access), "refreshable": bool(session.refresh),',
        '    out = {"service": "luatools", "path": str(path), "exists": path.is_file(),\n           "access": session.access,\n           "present": bool(session.access), "refreshable": bool(session.refresh),',
        "fixauth: describe_lua() and its text never carry the access or",
    ),
    (
        "gamefixes: env_token grows the store lookup that was kept out of it on "
        "purpose, so a signed-in machine stops behaving like a guest and every "
        "guest check keeps passing",
        "gamefixes.py",
        '    return os.environ.get("ZY_FIXES_TOKEN", "").strip()',
        '    import fixauth as _fa\n    return os.environ.get("ZY_FIXES_TOKEN", "") or _fa.lua_token()',
        "gamefixes: with a populated store on disk, env_token() is still",
    ),
    (
        "dry run: the rehearsal stops gating the fix slots again, so it spends "
        "217 MB and two of the daily cap on a run that promises to write nothing",
        "zakuro_cli.py",
        '        if dry_run:\n            # **A rehearsal must not spend the quota.**',
        '        if False:\n            # **A rehearsal must not spend the quota.**',
        "dry run: `--fetch --dry-run` fetches nothing",
    ),

    # ---- the stray sidecar, 2026-10-11. Found by running the tool on a folder
    # of twelve downloaded packages: 007 First Light's 53.36 GiB was queued into
    # an Until Then download, with an estimate of 6.70 GiB.
    (
        "sidecar: the pinned-depot filter is gone, so any manifest beside a lua "
        "is adopted and a different game's build rides along in the download",
        "zakuro_cli.py",
        "        if pinned is not None and depot_id not in pinned:",
        "        if False:",
        "sidecar: a manifest for a depot the lua does not pin is dropped",
    ),
    (
        "sidecar: the filter treats a missing lua as an empty pin set, so a "
        "manifest-only package is refused -- the one shape that works without a "
        "lua",
        "zakuro_cli.py",
        "            pkg, set(plan.depots) if plan else None)",
        "            pkg, set(plan.depots) if plan else set())",
        "sidecar: a package with no lua keeps every sidecar",
    ),
    (
        "sidecar: the stray is dropped with a message that no longer says what was "
        "wrong, so the operator sees a skip they cannot act on",
        "zakuro_cli.py",
        "                f\"depot {depot_id}: {path.name} is not a depot this lua pins, so \"\n                f\"it belongs to another package and is not used here. A lua and \"\n                f\"its sidecars want their own directory -- one package per folder.\")",
        "                f\"skipped.\")",
        "sidecar: and the warning names the file and says why",
    ),
    (
        "sidecar: a depot the lua pins without a size is quoted as zero again, "
        "so the free-space check passes on a number the transfer will not match",
        "zakuro_cli.py",
        "        known = plan.sizes.get(depot.depot_id, 0) if plan else 0\n        if known:\n            total += known\n            continue\n        header = manifest_mod.read(files[depot.depot_id]) \\\n            if depot.depot_id in files else None",
        "        known = plan.sizes.get(depot.depot_id, 0) if plan else 0\n        total += known\n        header = None",
        "sidecar: the estimate reads a pinned depot's size out of its manifest",
    ),
    (
        "sidecar: an unsizeable depot stops being reported as a floor, so the "
        "estimate goes back to being a confident figure it cannot support",
        "zakuro_cli.py",
        "    if unsized and log_say:",
        "    if False:",
        "sidecar: a depot whose size cannot be read at all is reported",
    ),
    # ---- the build record the `get` route never wrote, 2026-10-16
    #
    # Four mutations for one absent function, and the reason there are four is that
    # the absence was silent: `fetch.run_one` wrote no record, so every check that
    # read one passed by there being nothing to read. Each mutation removes exactly
    # one of the things the function does, because "the check fails when the call is
    # gone" is the only claim worth making about a guard written for a function
    # that did not exist.
    (
        "get: the build record is not written, so nothing can verify this build",
        "fetch.py",
        "        written = buildinfo.write(Path(outcome.dest), record)",
        "        written = Path(outcome.dest) / buildinfo.INFO_NAME",
        "a clean run writes the build record",
    ),
    (
        "get: the history line is not appended, so the page's Games panel stays "
        "empty for everything the tool downloaded",
        "fetch.py",
        "        library.append(library.Entry.from_buildinfo(record))",
        "        _dropped = library.Entry.from_buildinfo(record)",
        "line of build history",
    ),
    (
        "get: the record is written whether or not the run came out clean, so a "
        "half-finished download leaves a file naming a build that is not all there",
        "fetch.py",
        "    if outcome.ok and downloaded:\n        _write_record(appid, outcome, plan, resolution, "
        "options, fetched)",
        "    if True:\n        _write_record(appid, outcome, plan, resolution, "
        "options, fetched)",
        "half-finished run writes no record",
    ),
    (
        "get: the record counts every depot the key database holds rather than the "
        "depots this run fetched, so one depot is recorded as 190,460 key sources",
        "fetch.py",
        "    for depot_id, origin in (resolution.origins or {}).items():\n"
        "        if int(depot_id) not in used:\n            continue",
        "    for depot_id, origin in (resolution.origins or {}).items():\n"
        "        if False:\n            continue",
        "a depot the run did not fetch does not appear",
    ),
    (
        "get: the manifest's own date is dropped, so the record says when it was "
        "written instead of when the build was",
        "fetch.py",
        "    report[\"built\"] = dd.manifest_dates(result.all_lines or []).get(",
        "    report[\"built\"] = dd.manifest_dates([]).get(",
        "manifest's own date",
    ),
    # ---- the queue handed back a different Outcome than the job recorded
    (
        "fix: the queue's outcome loses the journal's state, so a patch that has "
        "drifted reads as one where nothing of ours is here",
        "fix.py",
        "        journal_state=payload.get(\"journal_state\", \"\"),",
        "        journal_state=\"\",",
        "survives the job payload round trip",
    ),
    (
        "fix: and the foreign-patcher findings come back as lists, so the one "
        "field that says a refused run was refused is empty of its shape",
        "fix.py",
        "        foreign=[tuple(pair) for pair in (payload.get(\"foreign\") or [])],",
        "        foreign=[pair for pair in (payload.get(\"foreign\") or [])],",
        "comes back as pairs, not lists",
    ),
    # ---- which source a fetch uses, and what it sends, 2026-10-16
    #
    # The two providers that need a key and a network had no checks at all, because
    # a check that cannot run offline cannot be written and every one that could be
    # written was written against `Local`. These five take the properties that
    # decide a real fetch and would otherwise be untested.
    (
        "provider: an unconfigured provider is handed back instead of refusing, so "
        "a `--provider ryuu` with no key quietly fetches from somewhere else",
        "provider.py",
        "        if not provider.configured():\n"
        "            raise ProviderUnavailable(\"ryuu needs a key: set ZY_RYUU_KEY\")",
        "        if False:\n"
        "            raise ProviderUnavailable(\"ryuu needs a key: set ZY_RYUU_KEY\")",
        "a named provider with no key refuses",
    ),
    (
        "provider: the precedence inverts, so with both keys set hubcap is chosen "
        "rather than ryuu",
        "provider.py",
        "    for candidate in (Ryuu(), Hubcap()):",
        "    for candidate in (Hubcap(), Ryuu()):",
        "with both, ryuu wins",
    ),
    (
        "provider: an unknown name raises a KeyError instead of a refusal naming "
        "the providers that exist",
        "provider.py",
        "    if name:\n        raise ProviderUnavailable(\n"
        "            f\"unknown provider {name!r}; known: local, ryuu, hubcap\")",
        "    if name:\n        return {\"ryuu\": Ryuu, \"hubcap\": Hubcap}[name]()",
        "an unknown name is refused with the ones that exist",
    ),
    (
        "provider: ryuu sends `branch=public`, which it answers with a 404 that "
        "reads as 'this title is not on offer'",
        "provider.py",
        "        if branch and branch != \"public\":\n"
        "            query.append(f\"branch={branch}\")",
        "        if branch:\n            query.append(f\"branch={branch}\")",
        "a public branch is not sent",
    ),
    (
        "provider: ryuu's key goes out as a bearer token, which is hubcap's header "
        "rather than its own",
        "provider.py",
        "        return {\"X-Auth-Key\": self.key}",
        "        return {\"Authorization\": f\"Bearer {self.key}\"}",
        "carries its key as X-Auth-Key",
    ),
    # ---- the order `auto` exists to get right, 2026-10-16
    (
        "auto: the fix step is handed `fix --restore` instead of the archive, so "
        "the title's own fix is never applied at all",
        "zakuro_cli.py",
        "        argv = [\"fixapply\", str(outcome.dest), \"--from\", str(archive),\n"
        "                \"--appid\", str(outcome.appid)]",
        "        argv = [\"fix\", str(outcome.dest), \"--appid\", str(outcome.appid),\n"
        "                \"--api-emulator\", \"--restore\"]",
        "the applied fix is given the archive",
    ),
    (
        "auto: the patch is handed no app id, so the emulator records whichever "
        "one the folder already declared and a fresh download gets none",
        "zakuro_cli.py",
        "                argv = [\"fix\", str(outcome.dest), \"--appid\", str(outcome.appid)]",
        "                argv = [\"fix\", str(outcome.dest)]",
        "handed the app id",
    ),
    (
        "auto: a rehearsal is pointed at the patcher anyway, so a dry run reports "
        "a refusal from a step that would never have touched the disk",
        "zakuro_cli.py",
        "            if dry:\n"
        "                # **Not run.** A rehearsal's destination folder does not exist,",
        "            if False:\n"
        "                # **Not run.** A rehearsal's destination folder does not exist,",
        "a rehearsal patches nothing",
    ),
    (
        "auto: a download that failed is still handed to the patcher, so the run "
        "patches a folder that was never created",
        "zakuro_cli.py",
        "        if not outcome.dest or not outcome.ok:",
        "        if not outcome.dest and False:",
        "is not pointed at the patcher",
    ),
    (
        "auto: a failed patch no longer stops the fix step, so a refusal is "
        "followed by writing a third party's files anyway",
        "zakuro_cli.py",
        "                if _auto_step(ctx, \"fix\", argv, \"patching\"):\n"
        "                    failed += 1\n                    continue",
        "                if False:\n"
        "                    failed += 1\n                    continue",
        "a failed patch stops the fix step",
    ),
    # ---- a DLL in a subdirectory, which is where its emulator looks, 2026-10-16
    (
        "fix: one steam_settings at the game root, so a swapped DLL in a "
        "subdirectory is loaded with no appid and no interfaces beside it",
        "goldberg.py",
        "        settings_dirs.append(_seed_settings(directory, source, appid, emit,\n"
        "                                            created, journal_root=root,\n"
        "                                            dlcs=dlcs))",
        "        settings_dirs.append(_seed_settings(root, source, appid, emit,\n"
        "                                            created, journal_root=root,\n"
        "                                            dlcs=dlcs))",
        "beside it, because that is where its emulator looks",
    ),
    (
        "fix: a second run scans the DLL it already replaced, so "
        "steam_interfaces.txt describes the emulator rather than the game",
        "goldberg.py",
        "        original = target.with_name(target.name + BACKUP_SUFFIX)\n"
        "        scanned = original if original.is_file() else target",
        "        original = target.with_name(target.name + BACKUP_SUFFIX)\n"
        "        scanned = target",
        "second run still describes the game's interfaces",
    ),
    (
        "fix: the settings directory is created but never recorded, so restore "
        "deletes the DLL and leaves the settings behind in the game's folder",
        "goldberg.py",
        "        safepath.makedirs(root, settings)\n"
        "        created.append(_relative(settings, home))",
        "        safepath.makedirs(root, settings)",
        "it is in the journal",
    ),
    (
        "fix: a settings directory is written at every root whether or not a DLL "
        "lives there, so a game with one subdirectory gets two to reason about",
        "goldberg.py",
        "    for directory in dict.fromkeys(target.parent for target in targets):\n"
        "        settings_dirs.append(_seed_settings(directory, source, appid, emit,\n"
        "                                            created, journal_root=root,\n"
        "                                            dlcs=dlcs))",
        "    for directory in [root, *dict.fromkeys(target.parent for target in targets)]:\n"
        "        settings_dirs.append(_seed_settings(directory, source, appid, emit,\n"
        "                                            created, journal_root=root,\n"
        "                                            dlcs=dlcs))",
        "none at a root that holds no Steamworks DLL",
    ),
    (
        "manifest: the root is dropped from the executable test, so the Unity "
        "managed .dll under *_Data/Managed/ counts as a Windows executable and "
        "the Linux depot is downloaded",
        "plan.py",
        '        return root and parts[0].endswith((".exe", ".dll"))',
        '        return parts[-1].endswith((".exe", ".dll"))',
        ".dll inside a .app is still not a Windows depot",
    ),
    (
        "manifest: the target executable stops being required, so the first "
        "path in the listing satisfies it -- which stops the test being about "
        "the target at all",
        "plan.py",
        "        if not own and _own_executable(path, target):",
        "        if not own:",
        "and it is refused for a platform it holds nothing for",
    ),
    (
        "manifest: .so leaves the Linux signature table, so the Linux depot of a "
        "three-platform app is no longer recognisable as another platform's",
        "plan.py",
        '    "linux": (".so",),',
        '    "linux": (),',
        "the three real depots, for windows",
    ),
    (
        "manifest: a *.app segment leaves the macOS table, so the reason stops "
        "naming the bundle the 903 paths actually live in",
        "plan.py",
        '    "macos": (".app", ".bundle"),',
        '    "macos": (".bundle",)',
        "and the refusal names what it found",
    ),
    (
        "manifest: a shape is foreign to every target including its own, so a "
        "Linux depot is refused for Linux",
        "plan.py",
        "        if owner == target:\n            continue\n        for suffix in suffixes:",
        "        for suffix in suffixes:",
        "is linux's shape and a foreign one to the other two",
    ),
    (
        "manifest: build_plan stops reaching the tier at all, which is what the "
        "other five mutations here are measured past",
        "plan.py",
        "            elif listing is not None and row.manifest_id > 0:",
        "            elif False:",
        "the plan keeps the windows depot and refuses the other two",
    ),
    (
        "manifest: the depot key is not handed to the listing, so every depot "
        "with encrypted filenames is unreadable and therefore kept -- silently, "
        "and for the reason the rule exists",
        "plan.py",
        '                    resolution.keys.get(entry, ""))',
        '                    "")',
        "the resolved key is what the lister is handed",
    ),
    (
        "manifest: a listing that raised takes the depot down with it, so a "
        "mirror having a bad minute removes depots from a download",
        "plan.py",
        '        return [], f"{type(exc).__name__}: {exc}"',
        "        raise",
        "a listing that raised does not take the depot with it",
    ),
    (
        "manifest: the plan stops naming the depots whose manifest it could not "
        "read, so 'kept' once again reads as a verdict rather than as an absence",
        "plan.py",
        "    if unread:\n        plan.notes.append(",
        "    if False:\n        plan.notes.append(",
        "a depot whose name places it says its platform rested on the name",
    ),
    (
        "manifest: the listing hands back the entries rather than their paths, "
        "so the rule is asked about FileEntry objects and matches nothing",
        "fetch.py",
        "        return [entry.path for entry in entries.values()], why",
        "        return [entry for entry in entries.values()], why",
        "a real manifest's paths come back from a sidecar",
    ),
    (
        "manifest: the key is dropped on the way to the manifest, so the one "
        "committed fixture with encrypted filenames reads as empty",
        "fetch.py",
        "        entries, why = cdn.read_manifest(\n"
        "            depot, manifest, key_hex, out, sidecar=by_depot.get(int(depot)),\n"
        "            fetch=route)",
        "        entries, why = cdn.read_manifest(\n"
        '            depot, manifest, "", out, sidecar=by_depot.get(int(depot)),\n'
        "            fetch=route)",
        "an encrypted-name manifest is read once the key is handed in",
    ),
    (
        "manifest: the no-out answer stops saying why, so a library caller "
        "cannot tell an absent destination from a depot that was weighed",
        "fetch.py",
        '        return lambda depot, manifest, key: ([], "no --out, so no manifest")',
        '        return lambda depot, manifest, key: ([], "")',
"no --out answers nothing, and says why",
      ),

    # ---- steam_interfaces.txt: the table, the gate, and the direction each
    # failure goes.
    #
    # These exist because a nine-entry list shipped against three titles and a
    # fourth, and nothing in the suite asked whether it was complete. Each of
    # these removes or inverts one thing the file is built from.
    (
        "interfaces: the ALL-CAPS macro prefixes are dropped, so the scan is "
        "back to the nine CamelCase names it used to find",
        "goldberg.py",
        '    b"STEAMUSERSTATS_INTERFACE_VERSION", b"STEAMAPPS_INTERFACE_VERSION",\n'
        '    b"STEAMREMOTESTORAGE_INTERFACE_VERSION",\n'
        '    b"STEAMSCREENSHOTS_INTERFACE_VERSION",\n'
        '    b"STEAMHTTP_INTERFACE_VERSION",\n'
        '    b"STEAMUNIFIEDMESSAGES_INTERFACE_VERSION",\n'
        '    b"STEAMUGC_INTERFACE_VERSION", b"STEAMAPPLIST_INTERFACE_VERSION",\n'
        '    b"STEAMMUSIC_INTERFACE_VERSION", b"STEAMMUSICREMOTE_INTERFACE_VERSION",',
        '    b"SteamUserStats", b"SteamApps",\n'
        '    b"SteamRemoteStorage", b"SteamScreenshots",\n'
        '    b"SteamHTTP", b"SteamUnifiedMessages",\n'
        '    b"SteamUGC", b"SteamAppList",\n'
        '    b"SteamMusic", b"SteamMusicRemote",',
        "reproduces that list exactly",
    ),
    (
        "interfaces: the unversioned controller token is no longer added, "
        "because the regex that reaches the other twenty-two cannot reach it",
        "goldberg.py",
        "        found.add(_CONTROLLER_TOKEN)",
        "        pass",
        "the unversioned controller token",
    ),
    (
        "interfaces: the separator a few of the macro names end in is dropped "
        "from their prefixes, so \\d{3} has nothing to follow",
        "goldberg.py",
        '    b"STEAMHTMLSURFACE_INTERFACE_VERSION_", b"STEAMINVENTORY_INTERFACE_V",\n'
        '    b"STEAMVIDEO_INTERFACE_V",',
        '    b"STEAMHTMLSURFACE_INTERFACE_VERSION", b"STEAMINVENTORY_INTERFACE_V",\n'
        '    b"STEAMVIDEO_INTERFACE",',
        "a name that ends in a separator is still found",
    ),
    (
        "interfaces: the shorter prefix swallows the longer one, so "
        "SteamMatchMakingServers stops being found",
        "goldberg.py",
        '    b"SteamMatchMakingServers", b"SteamNetworking",',
        '    b"SteamMatchMakingXXX", b"SteamNetworking",',
        "the longer of two prefixes",
    ),
    (
        "interfaces: the age is compared the wrong way round, so a pre-2016 DLL "
        "is left to the emulator's defaults and a current one is pinned",
        "goldberg.py",
        "    before = signed < authtime.when(*INTERFACES_NEEDED_BEFORE)",
        "    before = signed > authtime.when(*INTERFACES_NEEDED_BEFORE)",
        "a DLL signed before May 2016 writes the file",
    ),
    (
        "interfaces: an unanswerable date now skips the file, which is the one "
        "direction that cannot be recovered from at run time",
        "goldberg.py",
        '        return True, ("written because the DLL carries no readable signature, "\n'
        '                      "and an unsigned original is the case the file exists for")',
        '        return False, ("not written: the DLL carries no readable signature")',
        "no signature at all writes the file",
    ),
    (
        "interfaces: a date helper that raises is caught and the file skipped, "
        "so a broken reader looks like a verdict",
        "goldberg.py",
        '        return True, "written because the DLL\'s signing time could not be read"',
        '        return False, "not written: the DLL\'s signing time could not be read"',
        "a date helper that raises still writes the file",
    ),
    (
        "interfaces: --force-interfaces writes the file but reports a reason the "
        "run did not act on, so the log says something untrue about its own "
        "decision",
        "goldberg.py",
        '        return True, "written because it was asked for, not because the DLL\'s age called for it"',
        '        return True, "written because the file is wanted"',
        "says that is why",
    ),
    (
        "authtime: a UTCTime is read as though its two-digit year were four, so "
        "a 2015 signature is dated 1015 and read as ancient",
        "authtime.py",
        "            two = int(body[0:2])\n"
        "            year, rest = (1900 + two if two >= 50 else 2000 + two), body[2:]",
        "            year, rest = int(body[0:4]), body[4:]",
        "a two-digit year is read as a UTCTime",
    ),
    (
        "authtime: the signingTime is searched for inside the OID that names it, "
        "where there is nothing but the nine bytes of the OID",
        "authtime.py",
        "                found = _time_value(data, value_at, value_end, depth + 1)",
        "                found = _time_value(data, inner_at, inner_end, depth + 1)",
        "a two-digit year is read as a UTCTime",
    ),
    (
        "authtime: the certificate table is read from the wrong directory entry, "
        "so a PE that carries one still reports no signature",
        "authtime.py",
        "    entry = optional + _DIRS_AT[magic] + _SECURITY_ENTRY * 8",
        "    entry = optional + _DIRS_AT[magic] + 0 * 8",
        "a two-digit year is read as a UTCTime",
    ),
    (
        "interfaces: --force-interfaces parses and is then dropped on the way to "
        "the emulator, which is the accepted-validated-and-dropped class this "
        "repository has now recorded in five places",
        "zakuro_cli.py",
        "          force_interfaces=bool(getattr(args, \"force_interfaces\", False)),",
        "          force_interfaces=False,",
        "reaches the emulator's apply",
    ),
    (
        "cli: a --quiet run leaves log's quiet flag set, so the next run in this "
        "process drops every note it would have printed",
        "zakuro_cli.py",
        "        log.set_quiet(_was_quiet)",
        "        pass",
        "leaves log's quiet flag as it found it",
    ),

    # ---- `zaku autopatch`, and the two defects in `goldberg.verify` that only
    # running it against a two-location tree could find.
    (
        "autopatch: a tree holding no steam_api DLL is reported as a patch, "
        "which is app 2835570's exact answer -- state: patched, nothing written",
        "autopatch.py",
        "        return finish(FAILED_STATE, False, reason=reason)",
        "        return finish(PATCHED, True, detail=\"nothing to do\")",
        "is refused, names the command",
    ),
    (
        "autopatch: --dry-run stops honouring --dry-run and patches the folder, "
        "which is a flag accepted, validated, and discarded",
        "autopatch.py",
        '    if opts.dry_run:\n        where = sorted({str(t.parent.relative_to(root)) or "." for t in targets})',
        '    if False:\n        where = sorted({str(t.parent.relative_to(root)) or "." for t in targets})',
        "--dry-run reports what it would do",
    ),
    (
        "autopatch: a rehearsal is counted among the patched, so a run that "
        "wrote nothing reports a patch",
        "autopatch.py",
        "    rehearsal = sum(1 for o in outcomes if o.state == DRY_RUN)",
        "    rehearsal = 0",
        "is not *counted* as a patch",
    ),
    (
        "autopatch: only the DLLs at the game root are swapped, so a Unity "
        "plugin in a subdirectory is left answering Steamworks for itself. "
        "Aimed at `goldberg`, not at `autopatch`: the module delegates the swap, "
        "so narrowing its own list changed only the dry-run message and the "
        "count came back from `apply`'s second scan",
        "goldberg.py",
        "    targets = api_dlls(root)",
        "    targets = [t for t in api_dlls(root) if t.parent == root]",
        "swaps every DLL it finds",
    ),
    (
        "autopatch: the original DLL is overwritten without a backup, and the "
        "swap becomes one-way with nothing saying so",
        "goldberg.py",
        "        else:\n"
        "            _retry_copy(target, backup, f\"backup of {target.name}\", root=root)",
        "        else:\n"
        "            pass  # the backup is not taken",
        "each original is kept",
    ),
    (
        "autopatch: steam_settings is seeded once at the game root rather than "
        "beside each replaced DLL, so a DLL in a subdirectory loads an emulator "
        "that cannot see its own app id -- the 3645d9c bug",
        "goldberg.py",
        "    for directory in dict.fromkeys(target.parent for target in targets):\n"
        "        settings_dirs.append(_seed_settings(directory, source, appid, emit,\n"
        "                                            created, journal_root=root,\n"
        "                                            dlcs=dlcs))",
        "    for directory in [root]:\n"
        "        settings_dirs.append(_seed_settings(directory, source, appid, emit,\n"
        "                                            created, journal_root=root,\n"
        "                                            dlcs=dlcs))",
        "steam_settings lands beside each replaced DLL",
    ),
    (
        "autopatch: the backup is treated as absent on every run, so the journal "
        "grows by one entry per DLL per run and a second run is not a no-op",
        "goldberg.py",
        "        if backup.exists():\n"
        "            emit(f\"backup already present for {target.name}, keeping it\")",
        "        if False:\n"
        "            emit(f\"backup already present for {target.name}, keeping it\")",
        "a second run writes nothing",
    ),
    (
        "verify: a replaced DLL at the game root is resolved to a directory that "
        "cannot exist, so every root-level patch is reported as having no "
        "settings at all -- 'steam_api.dll'.rsplit('/', 1) is the whole name",
        "goldberg.py",
        '    replaced = [(name, name.rpartition("/")[0] or ".")',
        '    replaced = [(name, name.rsplit("/", 1)[0] or ".")',
        "it reports whether the result is whole",
    ),
    (
        "verify: the settings check is skipped entirely, so a swapped DLL with "
        "no steam_settings/ beside it is reported as whole",
        "goldberg.py",
        "        if not settings.is_dir():",
        "        if False:",
        "that answer is not unconditional",
    ),
    (
        "verify: a missing settings directory ends the loop for that DLL, so the "
        "emulator's own EMU_MISSING_INTERFACE.txt sitting beside it is never "
        "read -- one fault hides the next. Placed in the branch the original "
        "defect was in: putting it in the `else` left the absent case untouched "
        "and went NOT RED, because that case is the one the check stages",
        "goldberg.py",
        "        if not settings.is_dir():\n"
        "            problems.append(\n"
        "                f\"{name}: no steam_settings/ beside it, so gbe_fork would load \"\n"
        "                f\"with no app id and no interface list\")\n"
        "        else:",
        "        if not settings.is_dir():\n"
        "            problems.append(\n"
        "                f\"{name}: no steam_settings/ beside it, so gbe_fork would load \"\n"
        "                f\"with no app id and no interface list\")\n"
        "            continue\n"
        "        else:",
        "does not hide the next fault",
    ),
    (
        "verify: the emulator's own missing-interface file is never looked for, "
        "so the only signal the emulator gives about a patch that applied and "
        "does not work goes unread",
        "goldberg.py",
        "        missing = here / MISSING_INTERFACE_FILE\n        if missing.is_file():",
        "        missing = here / MISSING_INTERFACE_FILE\n        if False:",
        "the file gbe_fork writes when it cannot bind an",
    ),
    (
        "verify: an interface file that is present but blank passes, and "
        "gbe_fork -- having found the file -- serves no interfaces at all rather "
        "than falling back to its compiled-in table",
        "goldberg.py",
        '            if interfaces.is_file() and not interfaces.read_text(\n'
        '                    encoding="utf-8", errors="replace").strip():',
        "            if False:",
        "present but blank is a fault",
    ),
    (
        "autopatch: another patcher's receipt is ignored, so two emulators are "
        "put in one process and whichever loads second loses",
        "autopatch.py",
        "    foreign = _uses_the_other_one(root, opts.zakuro_dir)\n"
        "    if foreign and not opts.force:",
        "    foreign = []\n    if foreign and not opts.force:",
        "another patcher owns is refused",
    ),
    (
        "autopatch: --force stops overriding the foreign-patcher refusal, so the "
        "one escape the command offers parses and does nothing. Mutating the "
        "`and opts.force` arm rather than the log line under it -- silencing the "
        "message left the override working and went NOT RED",
        "autopatch.py",
        "    if foreign and not opts.force:",
        "    if foreign:",
        "--force is the way past it",
    ),
    (
        "autopatch: the interface loop ends after the first DLL, so with two of "
        "them only one settings directory gets a steam_interfaces.txt -- the "
        "comment above it says 'into every settings directory'. App 410890: the "
        "root copy had an app id and no interface list, verify agreed, and the "
        "published patch of that title ships it at both levels",
        "goldberg.py",
        "             + f\"; {why}\")\n        # **No `break` here, and its absence is the fix.**",
        "             + f\"; {why}\")\n        break\n        # **No `break` here, and its absence is the fix.**",
        "lands in EVERY settings",
    ),
    (
        "verify: a wanted interface file that is absent is not reported, "
        "because only files that exist are looked at -- so a patch with none "
        "calls itself whole",
        "goldberg.py",
        "                if wanted and scan_interfaces(backup):",
        "                if False:",
        "verify calls a missing interface file a fault",
    ),

    # ---- `zaku autopatch --patcher zakuro-tool`. Each mutation removes one
    # step of the delegation, and each names the check that step answers.
# **A mutation that was written, verified red by running the seam directly,
    # and then removed: adoption copying the emulator into the backup slot.**
    #
    #     "        try:\n            safepath.move(stray, root, target)"
    #     -> a copy2(target, stray) first
    #
    # Under that mutation `steam_api.dll.zaku.bak` holds gbe_fork -- 9,189,288
    # bytes, 192 interfaces -- and the guard "the adopted backup is the game's
    # own DLL" goes red every time the seam is called directly. **The driver
    # does not report it.** The seam does run in the measuring child (proved
    # with a probe that printed `SEAM-RUNNING zakurotool`), and the child's
    # stdout carries that same seam's other failures, so the checks do reach it.
    # Two earlier shapes also went NOT RED: mutating `ORIGINAL_SUFFIX` to ours,
    # and writing the backup directly, which crashed the seam with a sharing
    # violation -- red, but for no stated reason. The suspicion is
    # `_clear_bytecode`, because a run with the parent's baseline before it
    # reproduces and one without it does not; that was not confirmed and is not
    # claimed here.
    #
    # Written down rather than quietly dropped, because **a guard with no
    # mutation is what `PROJECT.md` rule 1 calls worse than no guard**, and the
    # honest form of that is the guard plus the reason its mutation is missing.
    # The adoption path is covered by the mutation above. The backup's
    # *contents* are pinned by the acceptance instead: a delegated patch that
    # adopted gbe_fork would write 192 interfaces, and the check that says 23
    # is the one that notices.

    (
        "zakuro-tool: a tree holding a substituted suffix is left alone, so "
        "nothing is adopted and --restore has nothing to undo",
        "zakurotool.py",
        '        for stray in sorted(root.rglob("*" + suffix)):',
        "        for stray in ():",
        "backups are adopted into this tool's journal",
    ),
    (
        "zakuro-tool: the template's achievements.json is kept, so a delegated "
        "patch ships 69 KB of The Dishwasher's and the game exits with "
        "0xC0000005",
        "zakurotool.py",
        "    ours_dirs = set(goldberg.GENERIC_ASSET_DIRS)",
        "    ours_dirs = set(goldberg.GENERIC_ASSET_DIRS) | {\n"
        '        "achievements.json", "achievements_EXAMPLE.json"}',
        "template's foreign files are removed",
    ),
    (
        "zakuro-tool: the scrub stops keeping the files we do deploy, so it "
        "takes configs.main.ini and the controller/ directory with it -- a "
        "repair pass that breaks the patch it is repairing",
        "zakurotool.py",
        "    ours_dirs = set(goldberg.GENERIC_ASSET_DIRS)",
        "    ours_dirs = set()",
        "scrub keeps what we do deploy",
    ),
    (
        "zakuro-tool: what the scrub removed is not journalled, so --restore "
        "leaves the template's files behind in a folder it calls restored",
        "zakurotool.py",
        "    if removed:\n        import fixjournal                  # noqa: PLC0415",
        "    if False:\n        import fixjournal                  # noqa: PLC0415",
        "what it removed is journalled",
    ),
    (
        "zakuro-tool: the repair is skipped, so the delegation is left to stand "
        "-- steam_settings at the game root only, and the subdirectory copy the "
        "game actually loads has no app id and no interface list",
        "autopatch.py",
        "    return goldberg.apply(root, gbe=opts.gbe_dir or engines.gbe_dir(),\n"
        "                           appid=appid, dlcs=dlcs,\n"
        "                           force_interfaces=opts.force_interfaces, emit=emit)",
        "    return goldberg.Result(True, \"delegated\", changed=[])",
        # Pointed at the **app id**, not at "the repair runs after the
        # delegation". The delegation copies the whole template, which contains a
        # `steam_settings/` with `steam_appid.txt` = **1337** at both levels, so
        # "the subdirectory has settings and they match the root's" is true of an
        # unrepaired delegation and that check stayed green through this
        # mutation. What says the repair ran is that the app id is this game's.
        "what lands in them is this game's",
    ),
    (
        "zakuro-tool: a failed delegation falls through to this tool's own "
        "patcher, so the report says one thing and the folder has the other",
        "autopatch.py",
        "    if not delegated.ok:\n        return goldberg.Result(False,",
        "    if False:\n        return goldberg.Result(False,",
        "a delegation that fails is reported as a failure",
    ),
    (
        "zakuro-tool: the refusal to patch when the tool is absent stops naming "
        "the places it looked, which is how depotkeys and entitlement went a "
        "week without finding a Steam install that was there",
        "zakurotool.py",
        '        lines += [f"  {where}" for where in self.searched]',
        "        pass",
        "names every place it looked",
    ),
    (
        "zakuro-tool: it is run through the .cmd again, which Windows cannot "
        "CreateProcess -- WinError 5, before anything else happens",
        "zakurotool.py",
        "        return run + [\"-m\", \"autopatcher\", \"patch\", str(root)]",
        "        return run + [\"-m\", \"autopatcher.cmd\", \"patch\", str(root)]",
        # Pointed at the **command line's shape**, not at the `-m` check: `-m` is
        # still in the line after this mutation, so the check that asks for `-m`
        # keeps passing and the one that names the module is what catches it.
        "names the module, the subcommand",
    ),

    (
        "autopatch: --force-interfaces parses and is then dropped on the way to "
        "the emulator, which is the accepted-validated-and-dropped class this "
        "repository has now recorded in six places",
        "zakuro_cli.py",
        '        force_interfaces=bool(getattr(ctx.args, "force_interfaces", False)),',
        "        force_interfaces=False,",
        "reaches the emulator's apply through the real parser",
    ),
    # ---- `autopatch --to-zip`: a crack for a game that is never written to.
    (
        "crack export: the export patches the REAL folder instead of the staged "
        "copy, so it writes a game and reports a clean zip -- which is the whole "
        "defect the flag exists to avoid",
        "autopatch.py",
        "        patched = game(stage, opts, emit=emit)",
        "        patched = game(root, opts, emit=emit)",
        "without touching the game",
    ),
    (
        "crack export: the staged copy is kept instead of being thrown away, so "
        "a patched second copy of the game stays on the disk for ever",
        "autopatch.py",
        "    with zaku_scratch.scratch() as scratch:",
        "    import contextlib\n"
        "    with contextlib.nullcontext(Path(root).parent / 'zaku-crack-stage') as scratch:",
        "staged copy is gone",
    ),
    (
        "crack export: a folder with no steam_api DLL is packaged anyway, "
        "producing a zip that looks like a crack and contains no patch",
        "autopatch.py",
        "    targets = goldberg.api_dlls(root)\n"
        "    if not targets:\n"
        "        return finish(FAILED_STATE, False,\n"
        '                      reason=f"no steam_api.dll or steam_api64.dll anywhere under "',
        "    targets = goldberg.api_dlls(root)\n"
        "    if False:\n"
        "        return finish(FAILED_STATE, False,\n"
        '                      reason=f"no steam_api.dll or steam_api64.dll anywhere under "',
        "no steam_api DLL is refused",
    ),
    (
        "crack export: --dry-run stops honouring --dry-run, so a rehearsal "
        "patches the staged copy and writes a zip",
        "autopatch.py",
        "        if opts.dry_run:\n            say(\"dry run: the staged copy was not patched and nothing was \"\n"
        '                "written.")\n            return finish(DRY_RUN, True, detail=f"would stage {copied} file(s)")',
        "        if False:\n            say(\"dry run: the staged copy was not patched and nothing was \"\n"
        '                "written.")\n            return finish(DRY_RUN, True, detail=f"would stage {copied} file(s)")',
        "--dry-run stages nothing it keeps",
    ),
    (
        "crack export: the whole game is staged instead of the few files a patch "
        "needs, which is 505 MiB of copying to produce a 1.3 MB zip",
        "autopatch.py",
        "    wanted = _stage_set(root, targets)",
        "    wanted = {p.relative_to(root).as_posix() for p in root.rglob('*') if p.is_file()}",
        "only what the patch reads or replaces is staged",
    ),
    (
        "verify: app info is loaded even when the folder's own build record "
        "already names every depot, which is the steamcmd dependency the reorder "
        "removed -- on a host whose steamcmd cannot run, verify dies for the one "
        "case it exists for",
        "zakuro_cli.py",
        "    if not use_record:\n        step(\"app info\")",
        "    if True:\n        step(\"app info\")",
        "no steamcmd at all",
    ),
    (
        "manifest listing: the package's own manifest is not consulted, so a "
        "package that shipped its manifests is still asked the network for the "
        "listing that decides which depots are for another platform",
        "fetch.py",
        "        entries, why = cdn.read_manifest(\n"
        "            depot, manifest, key_hex, out, sidecar=by_depot.get(int(depot)),\n"
        "            fetch=route)",
        "        entries, why = cdn.read_manifest(\n"
        "            depot, manifest, key_hex, out,\n"
        "            fetch=route)",
        "the plan's listing is the package's own manifest",
    ),
    (
        "manifest listing: the package's manifest is adopted without checking "
        "which build it describes, so a sidecar for one depot becomes another "
        "depot's listing",
        "cdn.py",
        "            if body and _manifest_is(body, depot_id, manifest_id):",
        "            if body:",
        "a package manifest for a different build is refused",
    ),
    (
        "tui: the bar rounds instead of truncating, so 99.9% draws a full bar "
        "and a job that died a hundred lines into a 3 GiB file reads as finished",
        "zaku_tui.py",
        "    filled = int(share * width)",
        "    filled = round(share * width)",
        "a bar is full only at exactly 1.0",
    ),
    (
        "tui: the frame pads by the raw string rather than by what is visible, "
        "so every line carrying a colour drifts two columns per escape and the "
        "right-hand border wanders",
        "zaku_tui.py",
        "    return text + \" \" * max(width - len(visible(text)), 0)",
        "    return text + \" \" * max(width - len(text), 0)",
        "fit pads by what is visible",
    ),
    (
        "tui: a value flag is toggled as though it were a boolean, so `space` on "
        "--branch sets it to True and the run asks for a branch called True",
        "zaku_tui.py",
        "            if row.toggle is None:\n"
        "                self.message = f\"--{row.key.replace('_', '-')} takes a "
        "value: e\"\n                return None",
        "            if False:\n"
        "                self.message = f\"--{row.key.replace('_', '-')} takes a "
        "value: e\"\n                return None",
        "space says a value is not a toggle",
    ),
    (
        "tui: a paste of app ids separated by a space is taken as one target, so "
        "`zaku auto` is asked to resolve `4019220 4783782` as a title and both "
        "downloads are lost -- and the page splits with this same function, so "
        "the terminal and the browser lose them together",
        "zaku_webapp.py",
        "        if len(tokens) > 1 and all(token.isdigit() for token in tokens):",
        "        if False:",
        "a comma separates targets",
    ),
    (
        "tui: only the last target of a paste is started, so the other forty ids "
        "the operator typed are silently dropped",
        "zaku_tui.py",
        "        for target in (self.targets or [self.target]):",
        "        for target in [self.target]:",
        "and running it starts one job each",
    ),
    (
        "tui: `r` on an action starts with no flags at all, so the shortcut "
        "downloads a game and quietly does not patch it -- `auto`'s default is the "
        "whole difference between a download and the thing the row promises",
        "zaku_tui.py",
        "        if row.key != self.kind:\n"
        "            self.kind, self.options = row.key, default_options(row.key)",
        "        if row.key != self.kind:\n"
        "            self.kind, self.options = row.key, {}",
        "r on an action starts it without stopping at the flags",
    ),
    (
        "tui: a catalogue fetch carries no source flag, so a Ryuu archive request "
        "is answered by lua.tools -- the command's default, under a panel that "
        "said Ryuu",
        "zaku_tui.py",
        '        flag = str(spec.get("flag") or "")\n        if flag:\n'
        '            options[flag.lstrip("-").replace("-", "_")] = True',
        '        flag = str(spec.get("flag") or "")\n        if False:\n'
        '            options[flag.lstrip("-").replace("-", "_")] = True',
        "a Ryuu fetch carries the flag",
    ),
    (
        "queue stream: a change is counted but no reader is woken, so both front "
        "ends wait out the interval for news they already had -- a log line up to "
        "400 ms after it was written, which is the poll this replaced wearing a "
        "stream",
        "jobs.py",
        "        with self._changed:\n"
        "            self.revision += 1\n"
        "            self._changed.notify_all()",
        "        with self._changed:\n"
        "            self.revision += 1",
        "woken by a line",
    ),
    (
        "tui: the credential field draws what was typed, so a token is on screen "
        "for anybody behind the operator -- a terminal has no password input, and "
        "masking is this file's job",
        "zaku_tui.py",
        '        shown = "•" * len(self.edit) if self.mask else self.edit',
        "        shown = self.edit",
        "shows bullets",
    ),
    (
        "request code: the response is used as it comes instead of being "
        "parsed, so an error page becomes a request code",
        "gmrc.py",
        '        code = cdn._parse_code(body.decode("utf-8", "replace"))',
        '        code = body.decode("utf-8", "replace").strip()',
        "an error page is not a code",
    ),
    (
        "request code: a manifest for a different build is adopted, so a "
        "substituted code can swap the build under the caller",
        "gmrc.py",
        "        if not cdn._manifest_is(body, depot_id, manifest_id):",
        "        if False:",
        "a manifest for a different build is refused",
    ),
    (
        "request code: the services are asked over plain http, which hands the "
        "code to anyone on the path",
        "gmrc.py",
        '    Service("https://gmrc.wudrm.com/manifest/{manifest}"),',
        '    Service("http://gmrc.wudrm.com/manifest/{manifest}"),',
        "the services are asked over https",
    ),
    (
        "request code: the third service is asked as a browser like the other "
        "two, though its own documentation says a request must identify as "
        "ManifestDeX/1.0 -- so the one service that would answer is asked as "
        "something it will not",
        "gmrc.py",
        '            agent="ManifestDeX/1.0", retry_after=True),',
        '            agent="", retry_after=True),',
        "each service is asked with the header it documents",
    ),
    (
        "request code: a 429 is read as a fault again, so a service that said "
        "it was at capacity is written off as unreachable and the sweep takes "
        "the mirror route for a build the third service would have given a code "
        "for",
        "cdn.py",
        "            if retry_after and not waited and exc.code == 429:",
        "            if False and exc.code == 429:",
        "a 429 is waited out once and the answer is taken",
    ),
    (
        "request code: a zipped manifest is not unwrapped, so the content "
        "host's manifest reads as a build with no file listing",
        "cdn.py",
        '    if raw[:2] == b"PK":\n        inner = manifest_mod.unwrap_zip(raw)',
        '    if False:\n        inner = manifest_mod.unwrap_zip(raw)',
        "a zipped manifest is unwrapped and read",
    ),
    (
        "manifest source: 'auto' falls back to the content host even when the "
        "mirror could not answer, which turns a listing that needs no depot "
        "key into one that does",
        "fetch.py",
        "    absent = bool(note) and note[0] == cdn.MIRROR_MISSING",
        "    absent = True",
        "does not fall back when the mirror could not answer",
    ),
    (
        "manifest source: 'auto' does not fall back at all, so the mirror is "
        "the only source and the choice is a lie",
        "fetch.py",
        '    if source != "auto" or not may_try:\n        return raw, where',
        '    if source != "auto" or not may_try or True:\n        return raw, where',
        "asks the content host when the mirror said it did not have that build",
    ),
    (
        "manifest source: 'cdn' asks the mirror as well, so the route the "
        "operator chose is not the route that runs",
        "fetch.py",
        '    if source == "cdn":\n        return gmrc.fetch_manifest(depot_id, '
        'manifest_id, out=out)',
        '    if source == "cdn":\n        cdn.fetch_manifest(depot_id, '
        'manifest_id, out=out)\n        return gmrc.fetch_manifest(depot_id, '
        'manifest_id, out=out)',
        "does not ask the mirror at all",
    ),
    (
        "manifest source: a mirror that answered and did not have the build is "
        "read as a fault, so the second route is never tried",
        "cdn.py",
        "        outcome.append(MIRROR_FAILED if incomplete else MIRROR_MISSING)",
        "        outcome.append(MIRROR_FAILED)",
        "asks the content host when the mirror said it did not have that build",
    ),
    (
        "manifest source: the archive route is skipped even when the app id is "
        "known, so the second host is never asked",
        "cdn.py",
        '        if "{app}" in template and not app_id:',
        '        if "{app}" in template:',
        "asks the archive, and not the mirror",
    ),
    (
        "manifest source: the app id is not put in the archive's path, so the "
        "route asks for a build that is not there",
        "cdn.py",
        "        url = template.format(depot=depot_id, manifest=manifest_id,\n"
        "                               app=int(app_id))",
        "        url = template.format(depot=depot_id, manifest=manifest_id,\n"
        "                               app=0)",
        "asks the archive, and not the mirror",
    ),
    (
        "manifest source: 'auto' never tries the archive, so the second host is "
        "not the redundancy it was added for",
        "fetch.py",
        "    raw, where, may_try = _try_archive(depot_id, manifest_id, out, app_id)",
        "    raw, where, may_try = (None, \"\", False)",
        "tries the archive before the content host",
    ),
    (
        "manifest source: 'auto' tries the archive even when the mirror had the "
        "build, so a second host is asked for nothing",
        "fetch.py",
        "    raw, where, may_try = _try_mirror(depot_id, manifest_id, out)\n"
        "    if raw:\n        return raw, where\n"
        "    if source != \"auto\" or not may_try:\n        return raw, where",
        "    raw, where, may_try = _try_mirror(depot_id, manifest_id, out)\n"
        "    if source != \"auto\":\n        return raw, where",
        "does not try the archive when the mirror had the build",
    ),
    (
        "manifest source: with no app id the archive's unanswered route is read "
        "as an absence, so the content host is never asked",
        "fetch.py",
        "    if not app_id:\n        return None, \"\", True",
        "    if not app_id:\n        return None, \"\", False",
        "still reaches the content host when the app id is unknown",
    ),
    (
        "manifest source: the archive's fault is read as an absence, so a second "
        "host that did not answer sends the fetch to the content host",
        "fetch.py",
        "    raw, where = cdn.fetch_manifest(depot_id, manifest_id, out=out,\n"
        "                                    mirrors=cdn.ARCHIVE_MIRRORS, outcome=note,\n"
        "                                    app_id=app_id)\n"
        "    if raw:\n        return raw, where, False\n"
        "    absent = bool(note) and note[0] == cdn.MIRROR_MISSING",
        "    raw, where = cdn.fetch_manifest(depot_id, manifest_id, out=out,\n"
        "                                    mirrors=cdn.ARCHIVE_MIRRORS, outcome=note,\n"
        "                                    app_id=app_id)\n"
        "    if raw:\n        return raw, where, False\n"
        "    absent = True",
        "does not fall back when the archive could not answer",
    ),

    # ---- The default source, 2026-11-05
    (
        "manifest source: the flag's default is the mirror again, so the ladder "
        "is reachable only when somebody asks for it by name",
        "zakuro_cli.py",
        '    manifestsrc.add_argument("--manifest-source", default="auto",',
        '    manifestsrc.add_argument("--manifest-source", default="mirror",',
        "and with no flag it is 'auto'",
    ),
    (
        "manifest source: the option's own default is the mirror, so a library "
        "caller gets one host while the command line gets the ladder",
        "fetch.py",
        '    manifest_source: str = "auto"',
        '    manifest_source: str = "mirror"',
        "a library caller that names none gets the ladder",
    ),

    # ---- ManifestHub corroboration, 2026-10-22
    (
        "keys: a disagreement is resolved in ManifestHub's favour, so the pool's "
        "value is replaced and a key nobody has confirmed becomes usable",
        "keys.py",
        "        elif depot not in res.conflicts:\n"
        "            res.conflicts.append(depot)",
        "        elif depot not in res.conflicts:\n"
        "            res.keys[depot] = theirs\n"
        "            res.states[depot] = CORROBORATED\n"
        "            res.conflicts.append(depot)",
        "a disagreement keeps the pool value",
    ),
    (
        "keys: every depot in the second source is corroborated, not only the "
        "ones this plan asked for, so a pass for one game rewrites another's",
        "keys.py",
        "    for depot in sorted(set(wanted or [])):",
        "    for depot in sorted(second):",
        "corroboration is gated on the wanted depots",
    ),
    (
        "keys: a trusted key is treated as a candidate, so a 60 MB corroboration "
        "read happens for a key nobody needs to strengthen",
        "keys.py",
        "    candidates = [d for d in (wanted or []) if out.states.get(d) == SUSPECT]",
        "    candidates = [d for d in (wanted or []) if out.states.get(d) != MISSING]",
        "a trusted key is not a corroboration candidate",
    ),
    (
        "keys: a corroborated key is left unusable, so the corroboration changes "
        "the label and nothing the fetch decides",
        "keys.py",
        "        return (state == OK or state == CORROBORATED\n"
        "                or (allow_suspect and state == SUSPECT))",
        "        return (state == OK\n"
        "                or (allow_suspect and state == SUSPECT))",
        "a corroborated key is usable without --allow-suspect-key",
    ),
    (
        "keys: to_dict carries the key value, so a dry run's JSON prints secrets "
        "the report exists to keep out",
        "keys.py",
        '                    "state": self.state(d),\n'
        "                }",
        '                    "state": self.state(d),\n'
        '                    "key": self.keys.get(d, ""),\n'
        "                }",
        "to_dict carries neither value",
    ),
    (
        "keys: use_manifesthub=False is ignored once there is a suspect, so the "
        "flag that promises the old behaviour still reaches the network",
        "keys.py",
        "    if use_manifesthub and candidates:",
        "    if candidates:",
        "use_manifesthub=False neither loads nor corroborates",
    ),
    (
        "keys: a depot absent from ManifestHub is recorded as a disagreement, so "
        "silence is reported as a conflict and the operator is sent to look for "
        "a key that was never published",
        "keys.py",
        "        if not ours or not theirs:\n"
        "            continue",
        "        if not ours or not theirs:\n"
        "            res.conflicts.append(depot)\n"
        "            continue",
        "ManifestHub silence is not corroboration",
    ),
    (
        "fetch: the dry run's plan drops use_manifesthub, so a key corroborated "
        "by the real run is still suspect in the plan the dry run prints",
        "fetch.py",
        "        use_keydb=options.use_keydb,\n"
        "        use_manifesthub=options.use_manifesthub,\n"
        "        allow_suspect=options.allow_suspect,\n"
        "        only=options.only,",
        "        use_keydb=options.use_keydb,\n"
        "        allow_suspect=options.allow_suspect,\n"
        "        only=options.only,",
        "fetch.build forwards use_manifesthub",
    ),

    # ---- the two app-info keys `Depot` was not carrying, and the low-id rule.
    # Each of these was a field the VDF already held and this module threw away,
    # so the checks they turn red are the ones that read the field rather than
    # the ones that read a summary.
    (
        "appinfo: `config/language` is not read, so a language pack is only a "
        "language pack when its name says so",
        "appinfo.py",
        "        language = (_first_str(body.get(\"language\"))\n"
        "                    or _first_str(vdf.get(body, \"config\", \"language\")))",
        "        language = _first_str(body.get(\"language\"))",
        "config/language marks a pack whose name says nothing",
    ),
    (
        "appinfo: `config/osarch` is not read, so the 64-bit depot cannot be told "
        "from the 32-bit one",
        "appinfo.py",
        "        osarch = (_first_str(body.get(\"osarch\"))\n"
        "                  or _first_str(vdf.get(body, \"config\", \"osarch\")))",
        "        osarch = _first_str(body.get(\"osarch\"))",
        "config/osarch is carried on the depot",
    ),
    (
        "appinfo: the app's own numbering is dropped, so an old title's content "
        "goes back to being read as shared config and a default run selects "
        "nothing",
        "appinfo.py",
        "                    language=language,\n"
        "                    content_below_threshold=content_below,\n"
        "                ))\n                continue",
        "                    language=language,\n                ))\n                continue",
        "low depot ids are its content",
    ),
    (
        "appinfo: `role` ignores the language app info states and goes back to "
        "reading names",
        "appinfo.py",
        "        if self.language or _looks_like_language(self.name):",
        "        if _looks_like_language(self.name):",
        "language packs are language, not config",
    ),
    (
        "plan: the lua path ignores the app's numbering, so the two readers "
        "disagree about what a low depot id means",
        "plan.py",
        "        if content_below:\n            return CONTENT",
        "        if False:\n            return CONTENT",
        "classify calls a low depot content",
    ),
    (
        "scratch: a fixture root is the `mkdtemp` directory again, so every "
        "sibling write -- the parked interface DLL, another patcher's marker -- "
        "lands loose in %TEMP% instead of inside the fixture",
        "zaku_check.py",
        '    outer = Path(tempfile.mkdtemp(prefix="zaku-fixture-"))\n'
        '    root = outer / "game"\n    root.mkdir()',
        '    root = Path(tempfile.mkdtemp(prefix="zaku-fixture-"))',
        "sibling write lands in the fixture's own directory",
    ),
    (
        "scratch: the sweep drops `prep-check-` and looks only for what a "
        "`zaku*`/`zakuro*` glob would have found -- the three prefixes that "
        "leaked being the three it no longer names",
        "zaku_scratch.py",
        '    "zakuro-keys-",\n    "prep-check-",\n)',
        '    "zakuro-keys-",\n)',
        "the sweep reports a prep-check entry",
    ),
    # ------------------------------------------------------------------
    # link catalogues (HVAuto, CrakFiles). Ten mutations, one per behaviour a
    # `linkfixes` check claims -- and each one is a mistake somebody would
    # actually make: a required field where the data has a hole, a format list
    # widened "because it is an archive too", the wrong one of two api fields
    # consulted.
    (
        "linkfixes: an empty buildid drops the entry, which is the one CrakFiles "
        "entry that has none (AC Valhalla) and its fix goes with it",
        "linkfixes.py",
        "        entries.append(Entry(\n"
        "            name=name, buildid=buildid,",
        "        if not buildid:\n"
        "            continue\n"
        "        entries.append(Entry(\n"
        "            name=name, buildid=buildid,",
        "an entry whose buildid is empty is kept",
    ),
    (
        "linkfixes: rar and 7z are declared applicable, so `fixapply` is handed "
        "the 43 archives it reads as an unreadable zip",
        "linkfixes.py",
        'APPLICABLE_EXTENSIONS = (".zip",)',
        'APPLICABLE_EXTENSIONS = (".zip", ".rar", ".7z")',
        "a rar is not, and the refusal names rar",
    ),
    (
        "linkfixes: only `can_download` is consulted, and it is true on all five "
        "CrakFiles zips while two of them answer 403 -- so the gate is invisible",
        "linkfixes.py",
        '    if availability or info.get("can_download") is False:',
        '    if info.get("can_download") is False:',
        "a file the host marks unavailable is refused",
    ),
    (
        "linkfixes: the sha256 is not compared, so any body is written under the "
        "catalogue's name",
        "linkfixes.py",
        "    if wanted_hash and got != wanted_hash:",
        "    if False and got != wanted_hash:",
        "sha256 differs from the host's",
    ),
    (
        "linkfixes: a gated host is not refused up front, so buzzheavier is "
        "attempted and the run ends with HTTP 403 from a challenge page",
        "linkfixes.py",
        "    host = fix.host\n    if host in GATED_HOSTS:",
        "    host = fix.host\n    if False and host in GATED_HOSTS:",
        "buzzheavier is refused by name",
    ),
    (
        "linkfixes: the trademark signs stop being folded, so `Far Cry\u00ae 5` "
        "reads as a title the catalogue does not list",
        "linkfixes.py",
        '    for ch in _DECORATION:\n        folded = folded.replace(ch, "")',
        '    for ch in "":\n        folded = folded.replace(ch, "")',
        "a registered-mark in Steam's title still matches",
    ),
    (
        "linkfixes: the title join becomes containment, so `Death` finds "
        "Deathloop and a truncated name silently answers about another game",
        "linkfixes.py",
        "    found = [e for e in catalogue.entries if _fold(e.name) == wanted]",
        "    found = [e for e in catalogue.entries if wanted in _fold(e.name)]",
        "does not match a prefix of a title",
    ),
    (
        "linkfixes: the size the host declares is ignored, so a truncated "
        "transfer is written and reported as verified",
        "linkfixes.py",
        "    if isinstance(declared, int) and declared >= 0 and len(body) != declared:",
        "    if isinstance(declared, int) and declared >= 0 and False:",
        "a body shorter than the stated size is refused",
    ),
    (
        "linkfixes: a dry run goes ahead and downloads, which is the flag "
        "spending exactly what it exists to avoid spending",
        "linkfixes.py",
        "    if dry_run:\n        return out",
        "    if False:\n        return out",
        "a dry run names where the archive would go",
    ),
    (
        "linkfixes: an entry with no filename is reported as applicable, so all "
        "108 HVAuto links look usable when none of them can be",
        "linkfixes.py",
        '        if not self.filename:\n'
        '            return (f"{TITLES.get(self.source, self.source)} sends no file name "',
        '        if False:\n'
        '            return (f"{TITLES.get(self.source, self.source)} sends no file name "',
        "an entry with no filename is not applicable",
    ),
    # ------------------------------------------------------------------
    # the fix panel (static/index.html, and the route that feeds it). Four
    # mutations, and each is a way the panel would tell a comfortable lie:
    # a typo asking the wrong catalogue, a refresh that downloads, an entry with
    # an obstacle that hides it, and a panel that is simply not in the page.
    (
        "web: an unknown fix source is accepted, so a typo asks whatever the "
        "table's first entry is and the panel shows another catalogue's answer",
        "zaku_webapp.py",
        "        if source not in FIX_SOURCES:",
        "        if False:",
        "an unknown fix source is refused by name",
    ),
    (
        "web: a fix lookup goes ahead and fetches, so redrawing the panel "
        "downloads the archive it found -- the `--dry-run` the route exists to "
        "add",
        "zaku_webapp.py",
        '        argv.append("--dry-run")\n        return argv',
        "        return argv",
        "a lookup never downloads",
    ),
    (
        "web: the panel's rows drop the obstacle, so an entry this tool cannot "
        "use looks exactly like one it can",
        "zaku_webapp.py",
        '                "obstacle": fix.get("obstacle") or fix.get("refusal") or "",',
        '                "obstacle": "",',
        "carrying the obstacle the command computed",
    ),
    (
        "web: the page loses the fix panel's tab row, so the four sources are "
        "unreachable from the browser",
        "static/index.html",
        '      <div class="opts" id="fix-sources"></div>',
        '      <div class="opts"></div>',
        "the page carries the fix panel",
    ),
    # The three ways the credential half of the panel lies: it hands the secret
    # back in the answer, it writes a file the provider never reads, or the
    # button meant to grab one archive takes the other slot.
    (
        "web: the credential route echoes the secret it stored, so a value lands "
        "in the body the page reads back -- and in whatever logs that body",
        "zaku_webapp.py",
        '        return {"stored": True, "service": service,\n'
        '                "credentials": self.credentials()}',
        '        return {"stored": True, "service": service,\n'
        '                "credentials": self.credentials(), "value": value}',
        "without being it",
    ),
    (
        "web: the Test button reports a credential good without asking anyone, "
        "so the page vouches for a dead key with a green line",
        "zaku_webapp.py",
        '        return {"service": service, **answer}',
        '        return {"service": service, **answer, "ok": True}',
        "reported refused",
    ),
    (
        "provider: the hubcap key the page stored is ignored, so the field "
        "writes a file nothing reads and downloads keep failing the same way",
        "provider.py",
        "        self.key = (key or fixauth.hubcap_key()).strip()",
        "        self.key = (key or env_hubcap_key()).strip()",
        "is the key the provider sends",
    ),
    (
        "web: the panel's Fetch takes the manifest slot instead of the archive, "
        "so the button that should hand over a zip downloads a lua and stops",
        "zakuro_cli.py",
        '            step("fetching the fix")\n'
        '            gamefixes.download(fix.id, gamefixes.SLOT_FIX, archive, token=token)',
        '            step("fetching the fix")\n'
        '            gamefixes.download(fix.id, gamefixes.SLOT_MANIFEST, archive, token=token)',
        "takes the archive slot and stops",
    ),
]


def _clear_bytecode() -> None:
    """Delete the compiled form of every module the fixes half pulls in.

    CPython keys a `.pyc` on the source's **mtime truncated to whole seconds**
    and its size. Mutating and restoring a file inside one second therefore
    restores the size, and if a `__pycache__` entry happens to carry that same
    second the import reads the stale bytecode instead of the source on disk.

    That is not theoretical. It made this driver report `hasManifest` NOT RED
    roughly one run in four while the same mutation went red every time it was
    measured on its own -- a verdict that depends on the clock, which is worse
    than no verdict, because most runs say 35 of 35.
    """
    cache = HERE / "__pycache__"
    if not cache.is_dir():
        return
    # `plan`, `fetch`, `cdn` and `zaku_check` join the list for the same reason
    # the rest of it exists: a stale `.pyc` is read instead of the mutated source
    # and the mutation reports NOT RED for a reason that has nothing to do with
    # the check. They were not here before the platform mutations, which were the
    # first to mutate a module on the download path.
    for name in ("fixes_check", "gamefixes", "fixrecord", "fixapply", "fixjournal",
                 "batch", "zakuro_cli", "jobs", "safepath", "fixauth", "ryuufixes",
                 "buildinfo", "buildinfo_check",
                 "plan", "fetch", "cdn", "zaku_check", "provider", "keys",
                 "manifest_check", "appinfo", "luatools", "manifest",
                 # `autopatch` and `zakurotool` join it for the same reason and
                 # cost an hour to find out. Both are mutated by the delegation
                 # mutations, both are imported at module level by `zakuro_cli`,
                 # and neither was in this list -- so a `.pyc` written by an
                 # ordinary test run could be read instead of the mutated source
                 # and the mutation would report NOT RED with **nothing at all
                 # fired**, which this file already records as the exact failure
                 # this function exists to prevent. The clue that it had happened
                 # was not a wrong verdict but a missing one.
                 "autopatch", "zakurotool"):
        for stale in cache.glob(f"{name}.*.pyc"):
            stale.unlink(missing_ok=True)


def _build_tree(tree: Path) -> None:
    """One worker's copy of this directory: sources copied, the bulk linked.

    **The `.py` files are real copies and everything else may be a hard link,
    because the driver only ever writes sources.** A mutation edits a module and
    restores it; no fixture is written, so a link to one is safe and a 220 MB
    zip is not copied eight times for a sweep. `os.link` is not always available
    across volumes, which is why the copy is still there as the fallback rather
    than as an assumption.
    """
    for src in HERE.iterdir():
        if src.name in (".git", ".backup", "__pycache__"):
            continue
        if src.name.endswith(".zaku-red") or src.suffix == ".pyc":
            continue
        dst = tree / src.name
        if src.is_dir():
            shutil.copytree(src, dst, dirs_exist_ok=True,
                            ignore=shutil.ignore_patterns("__pycache__"))
        elif src.suffix == ".py" or src.stat().st_size < (4 << 20):
            shutil.copyfile(src, dst)
        else:
            try:
                os.link(src, dst)
            except OSError:
                shutil.copyfile(src, dst)


def _sweep(jobs: int, total: int, only: str | None) -> int:
    """Measure `total` mutations as `jobs` children, one copy of the tree each.

    **Why copies and not threads in one tree.** A mutation edits a module in
    place and the measuring child imports it, so two mutations running in the
    same tree at the same time means one of them is measured against the other's
    edit -- a verdict about a tree that never existed, which is the same class of
    wrong answer `_clear_bytecode` exists to prevent and much harder to see.
    A copy per worker costs about 4 MB of sources and keeps the serial driver's
    property exactly: the only thing a mutation can affect is the file it
    edited.

    **The copies also make the real tree read-only for the length of a sweep.**
    The serial run cannot say that: killed hard, it leaves a `.zaku-red` marker
    and a mutated module behind, and the next run's repair pass is what rescues
    it. Here the marker is written inside a throwaway copy, so a kill costs the
    copies and nothing else.

    **What it costs is said out loud rather than hidden:** every worker runs its
    own baseline, so eight workers pay the ~55 s gate eight times over (in
    parallel), and each worker's log carries its own baseline line. The slices
    are strided (`selected[i::jobs]`) rather than contiguous, so a run killed
    half-way has spread its coverage across the list instead of finishing one
    module's mutations and stopping.

    **A clean sweep deletes its own logs**, which reads as a loss until you see
    what the alternative costs: every run would leave a `zaku-sweep-*` directory
    in `%TEMP%` for the residue pass to report, and a sweep that reports residue
    on a good day is a sweep nobody reads on a bad one. The logs are kept when a
    worker failed or a mutation went unmeasured -- that is when they are the only
    record of which check did not fire -- and the path is printed.
    """
    root = Path(tempfile.mkdtemp(prefix="zaku-sweep-"))
    trees = [root / f"w{i}" for i in range(jobs)]
    logs = [root / f"worker-{i}.log" for i in range(jobs)]
    handles: list[io.TextIOWrapper] = []
    kids: list[subprocess.Popen] = []
    # Kept only when something went wrong, because that is when the logs are
    # evidence rather than litter. A clean sweep must leave `%TEMP%` as it found
    # it: `zaku-sweep-` is in `zaku_scratch.RESIDUE_PREFIXES`, so anything left
    # behind is reported by the residue pass and exits 1.
    keep = True
    try:
        for tree in trees:
            tree.mkdir()
            _build_tree(tree)
        print(f"--jobs {jobs}: {total} mutations over {jobs} copies of the "
              f"tree, under {root}", flush=True)
        for i, (tree, log_path) in enumerate(zip(trees, logs)):
            handle = log_path.open("w", encoding="utf-8")
            handles.append(handle)
            cmd = [sys.executable, str(tree / "_redability.py"),
                   "--slice", f"{i}/{jobs}"]
            if only:
                cmd += ["--only", only]
            kids.append(subprocess.Popen(
                cmd, cwd=str(tree), stdout=handle,
                stderr=subprocess.STDOUT,
                env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1")))
        print(f"   one log per worker: {root}*.log", flush=True)
        began = time.time()
        codes = [kid.wait() for kid in kids]
        failed = [code for code in codes if code]
        for handle in handles:
            handle.close()

        red = blind = unmeasured = skipped = 0
        loud: list[str] = []
        for log_path in logs:
            try:
                text = log_path.read_text(encoding="utf-8", errors="replace")
            except OSError as exc:
                print(f"  ** {log_path.name} is unreadable ({exc})")
                blind += 1
                continue
            for line in text.splitlines():
                if line.startswith("  RED  "):
                    red += 1
                elif line.startswith("  SKIP (pattern gone)"):
                    skipped += 1
                    loud.append(f"{log_path.name}: {line.strip()}")
                elif line.startswith("  ** NOT RED **"):
                    blind += 1
                    loud.append(f"{log_path.name}: {line.strip()}")
                elif line.startswith("  !! NOT MEASURED"):
                    unmeasured += 1
                    loud.append(f"{log_path.name}: {line.strip()}")
                elif line.startswith(("  **", "  BASELINE")):
                    loud.append(f"{log_path.name}: {line.strip()}")

        print(f"   {len(kids)} workers finished in "
              f"{(time.time() - began) / 60:.0f} min; red {red} from their logs",
              flush=True)
        for line in loud:
            print(f"   {line}")
        print()
        # The same two sentences the serial run ends on, and for the same reason:
        # a mutation nobody measured must not be counted as one that went red.
        if unmeasured:
            print(f"** {unmeasured} mutation(s) were never measured: the child "
                  f"ran none of the checks, so there is no verdict for them **",
                  flush=True)
        missing = blind + unmeasured + skipped
        print(f"{total - missing} of {total} mutations went red", flush=True)
        if failed:
            print(f"  ** {len(failed)} worker(s) exited non-zero "
                  f"({', '.join(str(c) for c in failed)}); their logs are in "
                  f"{root}")
        keep = bool(missing or failed)
        if keep:
            print(f"   the logs are kept at {root}", flush=True)
        return 1 if keep else 0
    finally:
        for handle in handles:
            with contextlib.suppress(Exception):
                handle.close()
        for tree in trees:
            shutil.rmtree(tree, ignore_errors=True)
        if not keep:
            shutil.rmtree(root, ignore_errors=True)


def main() -> int:
    if "--emit" in sys.argv:
        # The child half: print the names that failed, one per line, on stdout.
        # It runs the same checks the parent does, so it leaks the same way, and
        # it is spawned once per mutation -- 125 of them. The scratch wrap is
        # here rather than only around the parent because `tempfile.tempdir` is
        # a Python global and does not cross a process boundary; the environment
        # variables `zaku_scratch` also sets do, so the child builds its fixtures
        # inside the parent's directory and is cleaned up by the parent's exit.
        sys.dont_write_bytecode = True
        with zaku_scratch.scratch():
            results = run_fixes_checks()
        failed = [name for name, ok in results if not ok]
        # **A count, before the names, so the parent can tell "no check failed"
        # from "no check ran".** The parent reads the child's stdout and looks for
        # the substring it expects among the failures; a child that dies on the
        # way -- a seam raising outside a wrapper, `zaku_scratch` unable to build
        # its fixtures, an import error from the mutation itself -- prints
        # *nothing*, and "nothing fired" was reported as "the check cannot fail".
        # That is the worst report this file can give and it was given 320 times
        # by one run on 2026-10-26; the count makes the two cases distinguishable,
        # and `len(results)` is what the parent's own baseline saw.
        print(f"{_RAN_PREFIX}{len(results)} checks, {len(failed)} failed")
        for name in failed:
            print(name)
        return 0

    _clear_bytecode()

    # **Repair anything a killed run left behind, before the *baseline*, not just
    # before the mutations.** It used to run after the baseline, and the two
    # orders disagree about what the baseline is: a run killed at the tool
    # timeout leaves a mutation applied, so the next run measured a mutated tree
    # and reported three `gamefixes` failures that had nothing to do with the code
    # under test -- the same failure `PLAN.md` 0.1 records for the *suite* runs,
    # arriving here for the *driver*. A baseline is only a baseline against a
    # tree that is not mid-mutation.
    #
    # This is the half that makes the marker worth writing: a marker nobody
    # reads is litter. An abandoned one carries the original text, so the file
    # is put back exactly -- which is only possible because the marker is
    # written *before* the edit, when the tree was still the good one.
    #
    # It refuses rather than guessing. A driver that "repairs" by writing an
    # empty file has invented a worse problem than the one it was fixing, and
    # the same is true of `git checkout` advice it cannot carry out itself.
    for _stale in sorted(HERE.glob("*.zaku-red")):
        try:
            _info = json.loads(_stale.read_text(encoding="utf-8"))
            _victim = Path(_info["file"])
            _original = _info.get("original", "")
        except (OSError, ValueError, KeyError) as _exc:
            print(f"  ** {_stale.name} is unreadable ({_exc}); "
                  f"delete it by hand")
            return 1
        if not _victim.is_file() or not _original:
            print(f"  ** {_stale.name} cannot be replayed; restore "
                  f"{_victim.name} from git and delete the marker.")
            return 1
        _victim.write_text(_original, encoding="utf-8")
        _stale.unlink()
        _clear_bytecode()
        print(f"  REPAIRED {_victim.name} from an abandoned marker "
              f"({_info.get('label', '?')}, pid {_info.get('pid', '?')})")

    # **`--only SUBSTRING`**, asked for by `PLAN.md` 0.1 since 2026-10-12 and
    # still not there: the full run spawns one child per mutation and each child
    # runs the whole fixes suite, so ~194 mutations is well over an hour and a
    # tool timeout kills it halfway -- which is the original defect this file's
    # marker was written for. A filter makes a subset runnable, which is what
    # verifying one area's mutations before committing that area needs.
    #
    # **A filter that silently selects nothing is worse than no filter**, because
    # "0 of 0 mutations went red" reads as a clean run. Selecting nothing is an
    # error that names the substring and how many labels exist.
    _only = None
    if "--only" in sys.argv:
        try:
            _only = sys.argv[sys.argv.index("--only") + 1]
        except IndexError:
            print("  ** --only needs a substring to match against a label")
            return 1
    selected = MUTATIONS
    if _only is not None:
        selected = [m for m in MUTATIONS if _only in m[0]]
        if not selected:
            print(f"  ** --only {_only!r} matched none of {len(MUTATIONS)} "
                  f"mutation labels")
            return 1
        print(f"--only {_only!r}: {len(selected)} of {len(MUTATIONS)} mutations")

    # **`--slice i/N` takes every Nth mutation from `i`**, and it exists for
    # `--jobs` to pass to its children: N of them, one copy of the tree each,
    # each measuring its own share. A slice that lands on nothing is refused here
    # for the same reason `--only` refuses -- "0 of 0 went red" is a sentence that
    # reads as a clean run and means the opposite.
    if "--slice" in sys.argv:
        try:
            _i, _n = (int(part) for part in
                      sys.argv[sys.argv.index("--slice") + 1].split("/"))
        except (IndexError, ValueError):
            print("  ** --slice needs I/N, e.g. 0/8")
            return 1
        if _n < 1 or not 0 <= _i < _n:
            print(f"  ** --slice {_i}/{_n} is not a slice of {_n} parts")
            return 1
        selected = selected[_i::_n]
        print(f"--slice {_i}/{_n}: {len(selected)} of the selected mutations")
        if not selected:
            print(f"  ** --slice {_i}/{_n} selected no mutation")
            return 1

    # **`--jobs N` makes this process the parent of N slices and nothing else.**
    # A parent that also measured would be measuring a tree one of its children
    # was editing, which is the failure the copies exist to prevent.
    _jobs = 1
    if "--jobs" in sys.argv:
        try:
            _jobs = int(sys.argv[sys.argv.index("--jobs") + 1])
        except (IndexError, ValueError):
            print("  ** --jobs needs a number, e.g. 8")
            return 1
        if not 1 <= _jobs <= 32:
            print(f"  ** --jobs {_jobs} is outside 1..32")
            return 1
    if _jobs > 1 and "--slice" not in sys.argv:
        return _sweep(min(_jobs, len(selected)), len(selected), _only)

    # `run_fixes_checks()` was called twice here as well -- once for the failures
    # and again, in the f-string, only to get a count for the denominator. It
    # runs every fixes check, so the printed total was costing a whole extra pass
    # per run, and with it another 74 `zaku-fixes-*` and 30 `zaku-fix-*`
    # directories into %TEMP%.
    with zaku_scratch.scratch():
        results = run_fixes_checks()
        baseline = [n for n, ok in results if not ok]
    print(f"baseline: {len(results) - len(baseline)} passed, "
          f"{len(baseline)} failed")
    # A number, not a claim: the baseline used to make 67 of these and the suite
    # still described itself as offline.
    print(f"offline: {len(REFUSED)} remote request(s) refused "
          f"({len(set(REFUSED))} distinct)")
    if baseline:
        for name in baseline:
            print(f"  BASELINE FAIL {name}")
        return 1

    # **Each mutation is measured in its own process.** Re-importing in-process
    # left `sys.modules`, `__pycache__` and the interpreter's own import caches
    # as three channels through which one mutation could reach the next one's
    # measurement; the clock-keyed `.pyc` was the one that actually fired. A
    # subprocess has none of them, so the only thing a mutation can affect is
    # the file it edited. (`json`, `os`, `subprocess`, `time` and the repair
    # loop that goes with them are imported above the baseline, not here.)

    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    blind = 0
    # **Counted apart from `blind`.** A mutation whose child died is not a
    # mutation that escaped: one is missing work, the other is a guard that does
    # not guard. Folding the first into the second is how a run reports a number
    # that reads as a rigorous suite while testing nothing.
    unmeasured = 0
    # Every line below is flushed. A full sweep is hours, and Python block-buffers
    # stdout into a file: the 2026-10-24 slice ran to completion and wrote nothing
    # visible until it exited, which is the same "is it hung?" question the
    # offline guard above was for, one layer out.
    for label, filename, old, new, expect in selected:
        path = HERE / filename
        source = path.read_text(encoding="utf-8")
        if old not in source:
            print(f"  SKIP (pattern gone)  {label}", flush=True)
            blind += 1
            continue
        # **The marker goes down first.** `PLAN.md` 0.1 item 4, open since
        # 2026-10-12: a mutation run killed at the tool timeout never reaches
        # its `finally`, so the mutation stays applied and the next suite run
        # reports failures that have nothing to do with the code under test. It
        # happened here -- a run killed at 120 s left `record.files = landed`
        # deleted from `fixapply.py`, and it was caught by `git diff` rather
        # than by the suite.
        #
        # Written *before* the edit, not after: a marker written afterwards is
        # a marker that is missing precisely when it is needed. `.zaku-red`
        # rather than `.bak` because `*.zaku.bak` is already in `.gitignore` as
        # `zaku fix`'s own backup and the two must not be confused -- an
        # abandoned marker in a git-ignored file is an abandoned marker nobody
        # sees in `git status`.
        _marker = path.with_name(path.name + ".zaku-red")
        _marker.write_text(
            json.dumps({"file": str(path), "label": label,
                        "at": time.time(), "pid": os.getpid(),
                        # The original, not a hash and not a path to restore
                        # from. A marker that names a file cannot repair it;
                        # only one that carries the bytes can, and that is
                        # why this is written before the edit rather than
                        # after -- after, the good text is already gone.
                        "original": source}),
            encoding="utf-8")
        dirty = False
        # A child that did not return, or that returned without running the
        # suite, is *not a verdict*. Both halves of that are read from the child
        # now; before, only the timeout was noticed and an instantly-dying child
        # was reported as a check that cannot fail.
        returned = False
        rc: int | None = None
        measured: int | None = None
        try:
            path.write_text(source.replace(old, new, 1), encoding="utf-8")
            _clear_bytecode()
            # **`errors="replace"`, because a child's output is not this
            # process's to encode.** A check whose *name* carries a character
            # the runner's code page has no byte for made `text=True` raise in
            # its reader thread, the child came back rc=0 with no stdout, and
            # the mutation was reported as "ran no checks at all" -- not a
            # verdict, and indistinguishable from a dead child. The count line
            # is ASCII, so replacing what cannot be decoded costs nothing.
            done = subprocess.run(
                [sys.executable, str(HERE / "_redability.py"), "--emit"],
                capture_output=True, text=True, errors="replace", env=env,
                cwd=str(HERE), timeout=600)
            returned = True
            rc = done.returncode
            stdout_lines = done.stdout.splitlines()
            for line in stdout_lines:
                if line.startswith(_RAN_PREFIX):
                    with contextlib.suppress(IndexError, ValueError):
                        measured = int(line[len(_RAN_PREFIX):].split()[0])
                    break
            # The count line is not a check name, so it is not read as one.
            # The checks leak their own prints into this stream (the parent's
            # baseline leaks the same way) and those are left alone: a name that
            # carries the expected substring is the verdict either way.
            fired = [line for line in stdout_lines
                     if line.strip() and not line.startswith(_RAN_PREFIX)]
        except BaseException as exc:                # noqa: BLE001
            # A child that times out at 600 s, or dies on a signal, is *not* a
            # measurement -- it is the absence of one. It used to fall through to
            # the `finally`, which reported it as `RESTORE FAILED`, naming a
            # restore that had in fact succeeded. That was wrong in the direction
            # of blaming the tree, which is the one place this driver must not be
            # wrong: a false "the tree is dirty" sends the next person to
            # `git checkout` a tree that is fine.
            print(f"  ** {label}: the measuring child did not return "
                  f"({type(exc).__name__}: {exc})")
            print("     this is not a measurement; the restore below is not "
                  "what failed")
            fired = []
        finally:
            path.write_text(source, encoding="utf-8")
            _clear_bytecode()
            # **The restore is verified, not assumed.** Two mutations in a row
            # touch `gamefixes.py`, and a restore that silently did not take meant
            # the next mutation was measured against the *previous* one's broken
            # source -- which is how a mutation ends up reported as "fired the
            # wrong checks" when in truth it was never measured. An unverified
            # restore is the same class of problem as an unchecked guard.
            #
            # **A flag, not a `return` or a raise.** A `return` inside a `finally`
            # discards whatever exception was in flight, so the one case that most
            # needs saying -- "the restore did not take" -- was the one case that
            # silenced whatever caused it, and it made CPython emit a
            # SyntaxWarning about the code on every import.
            if path.read_text(encoding="utf-8") != source:
                # **The marker stays.** The tree is dirty and this run is
                # stopping; leaving the marker is how the next run learns that.
                print(f"  ** RESTORE FAILED for {label}; the tree is dirty **")
                print(f"     {path.name}.zaku-red left in place for the next run")
                dirty = True
            else:
                # Only now, with the restore verified, is the marker honest.
                _marker.unlink(missing_ok=True)

        if dirty:
            return 1

        hit = [n for n in fired if expect in n]
        if hit:
            print(f"  RED  {label}", flush=True)
            print(f"       via: {hit[0][:96]}", flush=True)
        elif not returned or rc != 0 or measured != len(results):
            # **A child that ran no checks is not a green one.** This is asked
            # *after* `hit` on purpose: a mutation whose own check fired is red
            # even if the child died afterwards, so this branch can only ever
            # refine a NOT RED into a missing measurement, never the reverse.
            #
            # It is written because of 2026-10-26: one full run of 343 mutations
            # reported **320** NOT RED, every one of them with "nothing fired at
            # all", because every child after the twenty-first exited without
            # running the suite. Three of those were measured by hand afterwards
            # and all three were red, so the log was not a list of escaped
            # mutations -- it was a list of mutations nobody had measured, and
            # nothing in it said so.
            unmeasured += 1
            print(f"  !! NOT MEASURED  {label}", flush=True)
            if returned:
                why = ("exited non-zero" if rc != 0
                       else "did not run the whole suite")
                ran = ("no checks at all" if measured is None
                       else f"{measured} checks")
                print(f"     the child {why}: rc={rc}, ran {ran} of "
                      f"{len(results)}", flush=True)
                for line in done.stderr.strip().splitlines()[-4:]:
                    print(f"     stderr: {line[:120]}", flush=True)
        else:
            blind += 1
            print(f"  ** NOT RED ** {label}", flush=True)
            for name in fired[:12]:
                print(f"       fired instead: {name[:96]}", flush=True)
            if not fired:
                print("       (nothing fired at all -- the check cannot fail)",
                      flush=True)

    print()
    # **A run that could not measure some mutations says so in the summary.**
    # "21 of 343 went red" and "21 of 343 went red, and 320 were never
    # measured" share their first clause and are different results: the first
    # reads as a suite that tests nothing, the second as a run to repeat.
    if unmeasured:
        print(f"** {unmeasured} mutation(s) were never measured: the child ran "
              f"none of the checks, so there is no verdict for them **",
              flush=True)
    # **`unmeasured` comes off the numerator as well as the denominator.** The
    # first cut of this only counted `blind`, so a run where two mutations died
    # and none was measured printed "2 of 2 mutations went red" -- the same
    # sentence as a perfect run, directly above the line saying neither had a
    # verdict.
    print(f"{len(selected) - blind - unmeasured} of {len(selected)} mutations "
          f"went red", flush=True)
    return 1 if (blind or unmeasured) else 0


if __name__ == "__main__":
    raise SystemExit(main())
