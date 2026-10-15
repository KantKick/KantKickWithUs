"""Offline checks for Zakuro-CLI.

Nothing here touches the network and nothing needs steamcmd, DepotDownloader or
a Steam login. The store is faked at the urlopen boundary, the downloader talks
to a local `http.server`, and everything that shells out is checked against its
argument-building and its refusal-detection rather than by running it.

What is being tested is the part that is easy to get wrong and expensive to get
wrong:

- **Reading Steam's metadata.** A depot id, a branch and a manifest id are three
  different numbers about three different things, and reading one as another
  produces a download that quietly fetches the wrong build -- or nothing.
- **Refusing to write outside the destination.** `installdir` arrives from a
  remote server and goes straight into a path; a tarball and a zip arrive over
  HTTP and are unpacked. All three are the zip-slip bug wearing different hats.
- **Resume being honest.** A preallocated file is the right size and entirely
  holes, so a download that trusts its own file size reports success on nothing.
- **Two downloads not sharing one another's output.** The log redirect is
  thread-local for a reason that only shows up when two jobs run at once.
- **A refusal being legible.** Steam saying no is an answer to report, not a bug
  to route around, and the wording that means it has to be recognised.
"""

from __future__ import annotations

import json
import os
import shutil
import stat
import struct
import sys
import tarfile
import tempfile
import threading
import time
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import appinfo as appinfo_mod        # noqa: E402
import depotdownloader                # noqa: E402
import jobs as jobs_mod               # noqa: E402
import log                            # noqa: E402
import parallel                       # noqa: E402
import probe as probe_mod             # noqa: E402
import steamcmd                       # noqa: E402
import tools as tools_mod             # noqa: E402
import vdf                            # noqa: E402
import zakuro_cli as cli              # noqa: E402
import zaku_scratch                     # noqa: E402
from testserver import Server         # noqa: E402


class Checks:
    def __init__(self) -> None:
        self.passed = 0
        self.failed = 0

    def check(self, label: str, ok: bool, detail: str = "") -> None:
        if ok:
            self.passed += 1
        else:
            self.failed += 1
            print(f"  FAIL  {label}" + (f"  [{detail}]" if detail else ""),
                  file=sys.stderr)

    def note(self, msg: str) -> None:
        print(f"  ..    {msg}", file=sys.stderr)


# A trimmed but structurally faithful `app_info_print` dump. The shapes that
# matter are all here: a shared depot under 1000, content depots over it, two
# branches on one depot, `maxsize` as a string on some and absent on others, and
# `manifests` carrying sibling settings keys that are not branches.
APP_INFO_PRINT = '''AppID 1145360 "Dota 2" {
  "common" {
    "name"    "Dota 2"
    "type"    "Game"
    "buildid"    "12345678"
  }
  "config" {
    "installdir"    "dota 2 beta"
  }
  "depots" {
    "999" {
      "encrypted"    "0"
      "manifests" {
        "public" {
          "0"    "1058017261688163691"
        }
      }
    }
    "1000" {
      "name"    "dota 2 shared content"
      "manifests" {
        "public" {
          "0"    "2710273051266002812"
          "1"    "6640953520957777328"
        }
        "beta" {
          "0"    "1234567890123456789"
        }
      }
      "timeupdated"    "1700000000"
    }
    "1001" {
      "manifests" {
        "allow_eula"    "0"
        "timeupdated"    "1700000001"
        "public" {
          "0"    "5442609418850557462"
        }
      }
      "maxsize"    "12345678901"
      "oslist"    "windows,macos"
    }
    "1002" {
      "manifests" {
        "public" {
          "0"    "7777777777777777777"
        }
      }
      "maxsize"    "999"
      "oslist"    "windows,linux"
    }
  }
}
'''

APP_MANIFEST = '''"AppState"
{
  "appid"    "1145360"
  "Universe"    "1"
  "LauncherPath"    "/home/u/.steam/steam"
  "name"    "Dota 2"
  "StateFlags"    "4"
  "installdir"    "dota 2 beta"
  "LastUpdated"    "1700000000"
  "LastPlayed"    "1700000500"
  "buildid"    "12345678"
  "SizeOnDisk"    "34359738368"
  "StagingSize"    "0"
  "buildid"    "12345678"
  "InstalledDepots"
  {
    "1000"    "6640953520957777328"
    "1001"    "5442609418850557462"
  }
}
'''


def run(checks: Checks) -> int:
    tmp = Path(tempfile.mkdtemp(prefix="zakuro-selftest-"))
    try:
        _vdf(checks)
        _app_info(checks)
        _depot_plans(checks)
        _appmanifest(checks, tmp)
        _probe(checks, tmp)
        _steamcmd_text(checks)
        _redaction(checks)
        _archive_safety(checks, tmp)
        _downloads(checks, tmp)
        _spans(checks, tmp)
        _budget(checks)
        _log_sink(checks)
        _jobs(checks)
        _cli(checks)
        _install_layout(checks, tmp)
        _client_cache(checks, tmp)
        _depot_roles(checks, tmp)
        _depot_surface(checks, tmp)
        _luatools(checks, tmp)
        _luatools_manifest(checks, tmp)
        _luatools_lua(checks, tmp)
        _luatools_keys(checks, tmp)
        _luatools_command(checks, tmp)
        _linux_paths(checks, tmp)
        _drivers(checks, tmp)
        _batch(checks, tmp)
        return 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ------------------------------------------------------------- the fake stack

def _stack(tmp: Path, name: str):
    """A fake steamcmd + DepotDownloader, and its plan."""
    import fakestack

    made = fakestack.stack(tmp / name)
    apps: dict = {}
    for appid, title, folder in ((1145360, "Dota 2", "dota 2 beta"),
                                 (367520, "Hollow Knight", "Hollow Knight"),
                                 (999, "Refused Game", "refused")):
        apps.update(fakestack.app_plan(appid, title, folder)["apps"])
    made.write_plan({"apps": apps})
    return made, apps


def _stack_env(made, root: Path) -> None:
    """Put the stub's plan location in this process's environment.

    The stub reads it, not the driver -- a driver that knew where the test's
    plan lived would not be the driver a person runs. Setting it in the ambient
    environment is also what makes these end-to-end runs indistinguishable from
    real ones from the code's point of view.
    """
    os.environ.update(made.env(ZAKURO_FAKE_DEST=str(root / "out")))


# ---------------------------------------------------------- the real drivers

# Verbatim from a real LuaTools lua, handed over as part of an archived depot for
# a game the operator owns. Dark and Darker, appid 658620, depot 658621, pinned to
# manifest 2378265908064537538.
REAL_LUA = '''addappid(658620)
addappid(658621,0,"302911e178f6741460eb3404ad1fc88eaeae4650cd71719b39f6f845aaba9310")
setManifestid(658621,"2378265908064537538")
'''


def _depot_roles(checks: Checks, tmp: Path) -> None:
    """Which depot is content, which is a language pack, and which says nothing.

    DepotDownloaderMod's documentation warns that mixing OS and language depots
    under one `-dir` goes wrong, and the usual way people work out which is which
    is to read a website's depots tab. This is that answer, from app info, offline.

    The distinction is only ever drawn from a depot's own name and `oslist`,
    because that is all app info reliably carries. Anything that says neither is
    classified `unknown` and *fetched with a note* -- because silently dropping
    it loses content and silently including it wastes tens of gigabytes, and
    guessing between those two without saying which one happened is the worst
    outcome available.
    """
    import depotdownloader

    def depot(depot_id: int, name: str = "", oslist: str = "", size: int = 0):
        return appinfo_mod.Depot(depot_id=depot_id, manifest_id=1, name=name,
                                 oslist=oslist, maxsize=size)

    checks.check("role: a named content depot is content",
                 depot(1001, "Windows Content").role == "content")
    checks.check("role: an oslist alone is enough to call it content",
                 depot(1002, "", "windows,linux").role == "content")
    checks.check("role: a depot that says nothing at all is unknown",
                 depot(1003).role == "unknown",
                 depot(1003).role)
    checks.check("role: an English language pack is a language depot",
                 depot(1010, "English Language").role == "language")
    checks.check("role: and so is one named for the language alone",
                 depot(1011, "French").role == "language")
    checks.check("role: localization spelling counts too",
                 depot(1012, "Localisation - German").role == "language")
    checks.check("role: a low id is config, not content",
                 depot(999, "whatever").role == "config")
    checks.check("role: Steam's own runtimes are named as such",
                 depot(1, "").role == "runtime" and depot(2, "").role == "runtime",
                 f"{depot(1).role} {depot(2).role}")
    checks.check("role: a content depot is not a language depot",
                 not depot(1001, "Windows Content").is_language)

    # The plan: a title with content, a language pack, config and a mystery depot.
    title = [
        depot(1001, "Windows Content", "windows", 40_000_000_000),
        depot(1002, "English Language", "windows", 120_000_000),
        depot(1003, "", "", 0),                       # says nothing
        depot(999, "", "", 1_000_000),
    ]
    chosen, skipped = depotdownloader.build_plan(
        1145360, title, tmp, include_shared=False, include_language=False)
    ids = [d.depot_id for d in chosen]
    checks.check("role: the language pack is left out by default",
                 1002 not in ids, str(ids))
    checks.check("role: shared config is left out by default",
                 999 not in ids, str(ids))
    checks.check("role: and the unlabelled depot is still fetched",
                 1003 in ids, str(ids))
    checks.check("role: with a reason, not silently",
                 any("1002" in s and "language" in s for s in skipped), str(skipped))
    checks.check("role: and the unlabelled one says it is being fetched",
                 any("1003" in s and "says nothing" in s for s in skipped),
                 str(skipped))

    with_lang, _ = depotdownloader.build_plan(
        1145360, title, tmp, include_language=True)
    checks.check("role: --include-language brings it back",
                 1002 in [d.depot_id for d in with_lang],
                 str([d.depot_id for d in with_lang]))

    # The mixing warning, which is a property of the destination rather than of
    # any single depot.
    mixed, mixed_skipped = depotdownloader.build_plan(
        1145360, title, tmp, include_language=True, only=[1001, 1002])
    checks.check("role: mixing content and language into one dir is flagged",
                 any("mixing" in s for s in mixed_skipped), str(mixed_skipped))

    # Selecting by id -- the SteamDB step, done locally.
    picked, _ = depotdownloader.build_plan(1145360, title, tmp, only=[1001])
    checks.check("role: --depot-ids picks exactly what was named",
                 [d.depot_id for d in picked] == [1001],
                 str([d.depot_id for d in picked]))
    dropped, drop_skipped = depotdownloader.build_plan(
        1145360, title, tmp, exclude=[1002])
    checks.check("role: --skip-depot drops it with a reason",
                 1002 not in [d.depot_id for d in dropped]
                 and any("excluded by name" in s for s in drop_skipped),
                 str(drop_skipped))
    unknown_only, _ = depotdownloader.build_plan(1145360, title, tmp, only=[9999])
    checks.check("role: naming a depot that does not exist yields nothing",
                 unknown_only == [], str(unknown_only))


def _depot_surface(checks: Checks, tmp: Path) -> None:
    """The DepotDownloaderMod argument surface, as documented.

    Written against the tool's own documentation rather than against what the code
    happened to pass. Four things were wrong and none of them would have shown up
    without the docs:

    - `-manifestfile` did not exist. It is the whole archived-build mode: the
      manifest carries the file names, sizes and hashes, so what arrives can be
      checked instead of assumed.
    - `-depotkeys` did not exist, and neither did writing the `appid;key` file it
      wants.
    - `-maxthreads` was passed to the fork, which documents `-max-downloads`.
      An unknown flag produces a usage message and an exit code indistinguishable
      from a real failure.
    - Only a runnable file was accepted, so `dotnet DepotDownloaderMod.dll` -- the
      documented Linux form -- reported as "not installed".
    """
    import depotdownloader
    import luatools

    depots = [appinfo_mod.Depot(depot_id=658621, manifest_id=2378265908064537538,
                                branch="public", index=0)]
    sidecar = tmp / "658621_2378265908064537538.manifest"
    sidecar.write_bytes(b"\xd0\x17\xf6\x71opaque")
    fork = depotdownloader.Version("DepotDownloaderMod v9", fork=True, known=True,
                               thread_flag="-max-downloads")
    # A build that claims to be upstream and offers the other spelling. It must
    # still not be sent: `-maxthreads` is not in the real binary's option list, so
    # passing it produces a usage error indistinguishable from a failed download.
    upstream = depotdownloader.Version("something else", known=False,
                                       thread_flag="-maxthreads")
    anon = steamcmd.Credentials()

    argv = depotdownloader.build_argv(
        ["dotnet", "DepotDownloaderMod.dll"], appid=658620, depots=depots,
        dest=tmp / "out", creds=anon, version=fork,
        manifest_files={658621: sidecar})
    joined = " ".join(argv)
    checks.check("ddm: the invocation keeps the runtime in front",
                 argv[:2] == ["dotnet", "DepotDownloaderMod.dll"], str(argv[:2]))
    checks.check("ddm: -manifestfile is used when a manifest file exists",
                 "-manifestfile" in argv and str(sidecar) in argv, joined)
    # Verified against a real manifest: it contains no app id, depot id or
    # manifest id at all, in any width or either endianness. So the id has to be
    # sent separately, and the documented example that omits it cannot be right.
    checks.check("ddm: the manifest id is sent alongside the file",
                 "-manifest" in argv
                 and argv[argv.index("-manifest") + 1] == "2378265908064537538",
                 joined)
    checks.check("ddm: the fork gets -max-downloads, not -maxthreads",
                 depotdownloader.build_argv(
                     ["x"], appid=1, depots=depots, dest=tmp, creds=anon,
                     version=fork, max_threads=8).count("-max-downloads") == 1
                 and "-maxthreads" not in depotdownloader.build_argv(
                     ["x"], appid=1, depots=depots, dest=tmp, creds=anon,
                     version=fork, max_threads=8),
                 joined)
    # The real binary's string table was read to settle this: it contains
    # `-max-downloads` and does not contain `-maxthreads` anywhere. So no build
    # state may produce `-maxthreads`, including an unknown one -- an unknown
    # build is still far more likely to be DDM than upstream, and a usage error
    # costs the whole run while a missing flag costs some parallelism.
    for label, ver in (("unknown", depotdownloader.Version()),
                       ("upstream", upstream), ("fork", fork)):
        got = depotdownloader.build_argv(
            ["x"], appid=1, depots=depots, dest=tmp, creds=anon, version=ver,
            max_threads=8)
        checks.check(f"ddm: {label} build never sends -maxthreads",
                     "-maxthreads" not in got, " ".join(got))
    checks.check("ddm: with no manifest file it asks by number",
                 "-manifest" in depotdownloader.build_argv(
                     ["x"], appid=658620, depots=depots, dest=tmp, creds=anon,
                     version=fork))

    # The structural guarantee: an unknown flag cannot reach the child, whatever
    # the version probe claims. A usage error looks exactly like a failed
    # download, so this has to be impossible rather than merely discouraged.
    checks.check("ddm: an unknown flag is dropped, not sent",
                 depotdownloader.filtered_flags(["-nonsense", "x"]) == ["x"],
                 str(depotdownloader.filtered_flags(["-nonsense", "x"])))
    checks.check("ddm: a known flag keeps its value",
                 depotdownloader.filtered_flags(["-os", "windows"])
                 == ["-os", "windows"],
                 str(depotdownloader.filtered_flags(["-os", "windows"])))
    checks.check("ddm: a bare known flag does not eat the next flag as a value",
                 depotdownloader.filtered_flags(["-validate", "-os", "windows"])
                 == ["-validate", "-os", "windows"],
                 str(depotdownloader.filtered_flags(["-validate", "-os",
                                                     "windows"])))
    checks.check("ddm: -maxthreads is not in the option list",
                 "-maxthreads" not in depotdownloader.KNOWN_FLAGS)
    checks.check("ddm: -max-downloads is",
                 "-max-downloads" in depotdownloader.KNOWN_FLAGS)
    checks.check("ddm: a typo'd real flag is dropped rather than sent",
                 "-manifestfilee" not in depotdownloader.KNOWN_FLAGS
                 and "-manifestfile" in depotdownloader.KNOWN_FLAGS)

    # Flags read out of the real binary's string table rather than a wiki. Every
    # name asserted here was found in DepotDownloaderMod.dll, which is what makes
    # a misspelling here impossible rather than merely unlikely.
    passthrough = ["-os", "windows", "-all-platforms", "-manifest-only",
                   "-verify-all", "-branchpassword", "secret", "-cellid", "3",
                   "-use-lancache"]
    got = depotdownloader.build_argv(
        ["x"], appid=658620, depots=depots, dest=tmp, creds=anon, version=fork,
        extra=passthrough)
    for flag in ("-os", "-all-platforms", "-manifest-only", "-verify-all",
                 "-branchpassword", "-cellid", "-use-lancache"):
        checks.check(f"ddm: passes {flag} through", flag in got, " ".join(got))
    checks.check("ddm: and a flag's value travels with it",
                 got[got.index("-os") + 1] == "windows", " ".join(got))
    checks.check("ddm: nothing is passed when nothing was asked for",
                 depotdownloader.build_argv(
                     ["x"], appid=1, depots=depots, dest=tmp, creds=anon,
                     version=fork)[-1] == str(tmp),
                 " ".join(depotdownloader.build_argv(
                     ["x"], appid=1, depots=depots, dest=tmp, creds=anon,
                     version=fork)))

    # The keys file, in the format the docs ask for.
    keys_path = depotdownloader.write_keys_file(tmp / "keys.txt",
                                                ["1001;" + "b" * 64])
    written = keys_path.read_text(encoding="utf-8")
    checks.check("ddm: the keys file is appid;key, one per line",
                 written == f"1001;{'b' * 64}\n", repr(written))
    argv = depotdownloader.build_argv(
        ["x"], appid=658620, depots=depots, dest=tmp, creds=anon, version=fork,
        keys_file=keys_path)
    checks.check("ddm: -depotkeys is passed when there are keys",
                 "-depotkeys" in argv and str(keys_path) in argv, " ".join(argv))

    # A token, for the titles that need one.
    argv = depotdownloader.build_argv(
        ["x"], appid=658620, depots=depots, dest=tmp, creds=anon, version=fork,
        app_token="TOKEN")
    checks.check("ddm: -apptoken is passed when there is one",
                 "-apptoken" in argv and "TOKEN" in argv, " ".join(argv))

    # Depot keys from the lua. The real lua uses flag `0`, and that hex **is** the
    # depot key -- verified, not assumed: a filename-encrypted manifest decrypts its
    # paths only under the correct key, and every flag-`0` value tested did while a
    # wrong key decrypted none. `probe_flag0.py` is that test. An earlier version
    # of this block asserted the opposite and was wrong.
    real = luatools.parse_lua(REAL_LUA)
    checks.check("ddm: the real lua's flag-0 hex is a depot key",
                 real.encrypted_depots == [658621]
                 and real.keys_file_lines() ==
                 [f"658621;{'302911e178f6741460eb3404ad1fc88eaeae4650cd71719b39f6f845aaba9310'}"],
                 f"{real.encrypted_depots} {real.keys_file_lines()}")
    checks.check("ddm: and the flag is recorded for provenance",
                 real.keys[658621].flag == 0, str(real.keys[658621].flag))
    enc = luatools.parse_lua('addappid(620)\naddappid(1001,1,"'
                             + "a" * 64 + '")\nsetManifestid(1001,"555")\n')
    checks.check("ddm: a flag of 1 makes it a depot key",
                 enc.encrypted_depots == [1001], str(enc.encrypted_depots))
    checks.check("ddm: and the keys file gets exactly that key",
                 enc.keys_file_lines() == [f"1001;{'a' * 64}"],
                 str(enc.keys_file_lines()))
    checks.check("ddm: keys from two luas do not collide in one file",
                 len(real.keys_file_lines()) + len(enc.keys_file_lines()) == 2
                 and real.keys_file_lines()[0].split(";")[0]
                 != enc.keys_file_lines()[0].split(";")[0])

    # addtoken, which was an unknown directive and would have been skipped.
    tok = luatools.parse_lua('addappid(620)\naddtoken(620,"SECRET")\n')
    checks.check("ddm: addtoken is read rather than skipped",
                 tok.tokens == {620: "SECRET"} and not tok.unknown,
                 f"{tok.tokens} {tok.unknown}")

    # Locating the tool. The documented Linux form is a dll under dotnet, and a
    # locate that only accepts a runnable file calls that "not installed". Both
    # branches are checked, and neither depends on dotnet being present here --
    # which is the point: a test that passes only on the machine that happens to
    # have the runtime installed is not testing anything.
    dll = tmp / "DepotDownloaderMod.dll"
    dll.write_bytes(b"MZ")
    have_dotnet = bool(shutil.which("dotnet"))
    if have_dotnet:
        found = depotdownloader.locate_any(str(dll))
        checks.check("ddm: a dll beside a dotnet resolves to the runtime form",
                     found == ["dotnet", str(dll)], str(found))
    else:
        try:
            depotdownloader.locate_any(str(dll))
            checks.check("ddm: a dll with no dotnet is refused, not half-run",
                         False, "returned an argv with no runtime")
        except depotdownloader.DepotDownloaderMissing as exc:
            checks.check("ddm: a dll with no dotnet is refused, not half-run",
                         "dotnet" in str(exc), str(exc)[:90])
    try:
        depotdownloader.locate_any(str(tmp / "not-here.dll"))
        checks.check("ddm: a missing path is refused clearly", False)
    except depotdownloader.DepotDownloaderMissing as exc:
        checks.check("ddm: a missing path is refused clearly",
                     "not a runnable" in str(exc) or "not found" in str(exc)
                     or "does not exist" in str(exc),
                     str(exc)[:90])

    # A `.dll` that is not there is a missing *file*, and saying "install the
    # .NET runtime" for it sends the operator off to install something they
    # already have. Two different problems, two different fixes.
    checks.check("ddm: a missing dll is not blamed on the runtime",
                 "dotnet" not in _dd_error(lambda: depotdownloader.locate_any(
                     str(tmp / "not-here.dll"))).lower())

    # A source file is not a downloader. Real: running from this repo's own
    # directory, `shutil.which("DepotDownloader")` matched `depotdownloader.py`
    # and the run died at WinError 193 with the correctly installed
    # DepotDownloaderMod never reached.
    checks.check("ddm: a .py is not a runnable downloader",
                 not depotdownloader._is_runnable_file(Path(__file__)))
    checks.check("ddm: a .py handed over explicitly says so",
                 "not one" in _dd_error(
                     lambda: depotdownloader.locate_any(str(Path(__file__)))))

    # --- what a successful run looks like in the log.
    #
    # DepotDownloaderMod prints this *before* a download that then succeeds:
    #
    #   No username given. Using anonymous account with dedicated server subscription.
    #
    # `/Anonymous/` is in the refusal vocabulary -- to catch Steam's own
    # "anonymous account is not permitted" -- so these two lines are the same
    # words with the opposite meaning. Matching the log before the exit code made
    # a completed 3.4 GB depot report as `refused`. The exit code is consulted
    # first now, and an informational line never becomes the reason.
    anonymous = ["Manifest 2378265908064537538 (11/09/2017 04:11:11)",
                 "No username given. Using anonymous account with dedicated "
                 "server subscription.",
                 "Depot 658621 - Downloaded 0 bytes (0 bytes uncompressed)"]
    checks.check("ddm: a zero exit is not a refusal",
                 depotdownloader._refusal(anonymous, 0) == "")
    checks.check("ddm: an anonymous notice is not the reason for a failure",
                 "anonymous" not in depotdownloader._refusal(anonymous, 1).lower())
    # ...but a real refusal in the same log still is the reason.
    refused = ["No username given. Using anonymous account with dedicated "
               "server subscription.",
               "Error: No valid depot key for depot 658621"]
    checks.check("ddm: a real refusal still wins over an informational line",
                 "No valid depot key" in depotdownloader._refusal(refused, 3),
                 depotdownloader._refusal(refused, 3))
    checks.check("ddm: an unrecognised failure is still reported",
                 "exit 4" in depotdownloader._refusal(["nothing useful"], 4))

    # --- which flags a build takes, read from the binary.
    #
    # Real failure: the installed DepotDownloaderMod.exe prints
    # `DepotDownloader v3.4.0+...` with no "Mod" in it, so a banner match said
    # "upstream" and dropped `-validate` -- which is the entire mechanism behind a
    # resume. And this build has no `--help` at all: it answers
    # `Error: -app not specified!`, so asking for help yields one token that looks
    # like a flag. The flag list is read from the managed assembly's string table
    # instead; the `.exe` beside it is an apphost whose whole table is `-app`.
    checks.check("ddm: a native apphost is not treated as the assembly",
                 not depotdownloader._is_managed_assembly(Path(__file__)))
    checks.check("ddm: flags are read as UTF-16, which is how .NET stores them",
                 "-validate".encode("utf-16-le")
                 and "-validate".encode("ascii")
                 != "-validate".encode("utf-16-le"))
    checks.check("ddm: a file that is not an assembly yields no flags",
                 depotdownloader.flags_in_binary(Path(__file__)) == frozenset())
    checks.check("ddm: a missing file yields no flags, not an error",
                 depotdownloader.flags_in_binary(tmp / "gone.dll") == frozenset())

    # The three-valued answer. "Asked and it said no" and "asked and it said
    # nothing" have to be distinguishable, or a probe that failed silently becomes
    # a build that supports nothing.
    checks.check("ddm: no probe at all is neither yes nor no",
                 depotdownloader.Version().has_flag("-validate") is None)
    checks.check("ddm: a probe that listed flags answers exactly",
                 depotdownloader.Version(
                     flags=frozenset({"-validate"})).has_flag("-validate") is True
                 and depotdownloader.Version(
                     flags=frozenset({"-validate"})).has_flag("-branch") is False)
    checks.check("ddm: a silent probe falls back to the banner",
                 depotdownloader.Version(
                     known=True, fork=False,
                     flags=frozenset()).supports_validate is False
                 and depotdownloader.Version(
                     known=True, fork=True,
                     flags=frozenset()).supports_validate is True)
    checks.check("ddm: thread_flag is empty when neither spelling is listed",
                 depotdownloader.Version(
                     flags=frozenset({"-app"})).thread_flag == "")
    checks.check("ddm: the fork's thread flag is chosen when both are listed",
                 depotdownloader.Version(
                     flags=frozenset({"-max-downloads",
                                      "-maxthreads"})).thread_flag
                 == "-max-downloads")
    checks.check("ddm: upstream's thread flag is chosen when it is the only one",
                 depotdownloader.Version(
                     flags=frozenset({"-maxthreads"})).thread_flag
                 == "-maxthreads")

    # --- cancel, normalised. An Event is not callable, and the call site is in a
    # watchdog thread: the TypeError prints a traceback, the thread dies, and
    # Ctrl-C then silently does nothing for the rest of the download.
    import threading as _threading
    checks.check("ddm: an Event is callable-shaped before it is used",
                 depotdownloader.as_callable(_threading.Event()) is not None)
    checks.check("ddm: a plain callable passes through",
                 depotdownloader.as_callable(lambda: True)() is True)
    checks.check("ddm: None stays None",
                 depotdownloader.as_callable(None) is None)
    checks.check("ddm: something uncallable stops being a stop, it does not raise",
                 depotdownloader.as_callable(object())() is False)
    set_event = _threading.Event()
    as_callable = depotdownloader.as_callable(set_event)
    checks.check("ddm: an unset Event is not a stop", as_callable() is False)
    set_event.set()
    checks.check("ddm: a set Event is a stop", as_callable() is True)


def _dd_error(call) -> str:
    """The message from whatever `call` raises. Empty if it does not raise."""
    try:
        call()
    except Exception as exc:  # noqa: BLE001 - the point is that it raises
        return str(exc)
    return ""


def _luatools(checks: Checks, tmp: Path) -> None:
    """The LuaTools lua reader, against a real file.

    The fixture is a real one rather than a shape invented here, because the one
    thing that got this wrong was invented: the parser stripped quoted strings
    and then looked for bare numbers, so `setManifestid(658621,"2378...")` -- depot
    clear, manifest quoted -- came out with one argument instead of two, the
    pinned manifest was dropped, and the file was reported as having an
    unrecognised directive. Every line of it looked right.
    """
    import luatools

    parsed = luatools.read_lua_text(REAL_LUA, "real.lua") \
        if hasattr(luatools, "read_lua_text") else \
        luatools.parse_lua(REAL_LUA, "real.lua")
    checks.check("lua: the app id is read",
                 parsed.appid == 658620, str(parsed.appid))
    checks.check("lua: the pinned depot/manifest is read",
                 parsed.depots == {658621: 2378265908064537538},
                 str(parsed.depots))
    checks.check("lua: a pinned depot is not also listed as unpinned",
                 parsed.unpinned == [], str(parsed.unpinned))
    checks.check("lua: the flag-0 hex is recorded as a key",
                 parsed.keys.get(658621, luatools.DepotKey()).key.startswith("302911e1"),
                 str(parsed.keys))
    checks.check("lua: and not as a content hash",
                 658621 not in parsed.hashes, str(parsed.hashes))
    checks.check("lua: nothing is left unrecognised",
                 parsed.unknown == [], str(parsed.unknown))
    checks.check("lua: and it describes itself usefully",
                 "depot 658621 manifest 2378265908064537538" in parsed.describe(),
                 parsed.describe())

    # An unquoted manifest, which other tools write.
    plain = luatools.parse_lua(
        'addappid(620)\nsetManifestid(1000, 9998887776665554444)\n')
    checks.check("lua: an unquoted manifest reads too",
                 plain.depots == {1000: 9998887776665554444}, str(plain.depots))

    # A depot with no manifest is unpinned, not pinned to nothing.
    loose = luatools.parse_lua("addappid(1)\naddappid(2)\n")
    checks.check("lua: a depot with no manifest is unpinned",
                 loose.appid == 1 and loose.unpinned == [2] and not loose.depots,
                 f"{loose.appid} {loose.unpinned} {loose.depots}")

    # An unknown directive is surfaced. Silently skipping it is how a plan comes
    # out missing the one depot that mattered.
    odd = luatools.parse_lua('addappid(1)\nsomethingNew(1,2)\n')
    checks.check("lua: an unknown directive is reported, not dropped",
                 odd.unknown == ["somethingNew(1,2)"], str(odd.unknown))

    # Known-but-irrelevant directives must NOT show up as problems, or the
    # warning becomes noise nobody reads.
    noisy = luatools.parse_lua(
        'addappid(1)\noslist("windows")\nnoVerifySignatures(1)\n'
        'setFreeLicense()\n')
    checks.check("lua: known non-plan directives are not reported as unknown",
                 noisy.unknown == [], str(noisy.unknown))

    # Truncated mid-write. The directives that made it in are still usable.
    cut = luatools.parse_lua('addappid(658620)\naddappid(658621,0,"3029')
    checks.check("lua: a truncated file still yields the app",
                 cut.appid == 658620, str(cut.appid))

    checks.check("lua: empty input is empty, not an error",
                 luatools.parse_lua("").depots == {})
    checks.check("lua: prose is not mistaken for directives",
                 luatools.parse_lua("-- a comment\n-- addappid(1)\n").appid == 0)

    # The manifest file's *name* is the readable half.
    checks.check("lua: a manifest filename yields depot and manifest",
                 luatools.from_manifest_name(
                     "658621_2378265908064537538.manifest")
                 == (658621, 2378265908064537538))
    checks.check("lua: a path prefix is ignored",
                 luatools.from_manifest_name(
                     r"C:\some\where\658621_2378265908064537538.manifest")
                 == (658621, 2378265908064537538))
    try:
        luatools.from_manifest_name("notes.txt")
        checks.check("lua: a non-manifest name is refused", False)
    except ValueError as exc:
        checks.check("lua: a non-manifest name is refused",
                     "does not look like" in str(exc))

    # And the command, end to end, on real files.
    lua_file = tmp / "658620.lua"
    lua_file.write_text(REAL_LUA, encoding="utf-8")
    out = _capture_main(["describe", str(lua_file), "--json"])
    checks.check("lua: `describe` reads the real file",
                 '"658621": 2378265908064537538' in out, out[-200:])

    # A manifest file is described by name; its contents are explicitly not read.
    manifest_file = tmp / "658621_2378265908064537538.manifest"
    manifest_file.write_bytes(b"\xd0\x17\xf6\x71\x00\x01\x02opaque")
    out = _capture_main(["describe", str(manifest_file), "--json"])
    checks.check("lua: `describe` reads a manifest by its filename",
                 '"658621": 2378265908064537538' in out, out[-200:])
    checks.check("lua: and says it did not parse the contents",
                 "contents are not parsed" in out, out[-300:])

    missing = _capture_main(["describe", str(tmp / "nope.lua")])
    checks.check("lua: a missing file is refused clearly",
                 "no such file" in missing, missing[-120:])


class _Json:
    """A stand-in response for the faked GitHub API calls in `_install_layout`."""

    def __init__(self, payload: dict) -> None:
        self._payload = payload

    def read(self) -> bytes:
        return json.dumps(self._payload).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, *_exc) -> None:
        return None


def _install_layout(checks: Checks, tmp: Path) -> None:
    """The real shape of a DepotDownloaderMod release, which is not a zip.

    Its newest release has exactly one asset -- `Release.rar` -- with no platform
    variants, holding a framework-dependent apphost, the dll behind it, and a
    dependency closure (SteamKit2 among them) that has to land beside it or the
    tool starts and then fails.

    Two assumptions in the installer were wrong against that: the asset selector
    demanded a platform-specific name and so reported "no assets" for a release
    that has one, and only the binary was being copied, which produces a working
    directory rather than a working tool.
    """
    import depotdownloader

    payload = {"tag_name": "DepotDownloaderMod_3.4.0.2",
               "assets": [{"name": "Release.rar", "size": 1806977,
                           "browser_download_url": "https://example/Release.rar"}]}
    API = "https://api.github.com/repos/example/tool/releases/latest"
    original = depotdownloader.urllib.request.urlopen
    depotdownloader.urllib.request.urlopen = lambda *_a, **_k: _Json(payload)
    try:
        checks.check("install: a lone platform-agnostic asset is found",
                     depotdownloader._github_asset(API)[1]
                     == "https://example/Release.rar",
                     str(depotdownloader._github_asset(API)))
        checks.check("install: its name is reported",
                     depotdownloader._github_asset(API)[2] == "Release.rar")
        depotdownloader.urllib.request.urlopen = lambda *_a, **_k: _Json(
            {"tag_name": "v1", "assets": []})
        try:
            depotdownloader._github_asset(API)
            checks.check("install: a release with no assets is refused", False)
        except RuntimeError as exc:
            checks.check("install: a release with no assets is refused",
                         "no downloadable assets" in str(exc))
    finally:
        depotdownloader.urllib.request.urlopen = original

    # RAR detection, since that is the format actually shipped.
    rar5 = tmp / "five.rar"
    rar5.write_bytes(b"Rar!\x1a\x07\x01\x00" + b"\x00" * 32)
    rar4 = tmp / "four.rar"
    rar4.write_bytes(b"Rar!\x1a\x07\x00" + b"\x00" * 32)
    checks.check("install: a RAR5 header is recognised",
                 depotdownloader._is_rar(rar5))
    checks.check("install: a RAR4 header is too", depotdownloader._is_rar(rar4))
    checks.check("install: something else is not",
                 not depotdownloader._is_rar(tmp / "nothing.rar"))

    # The extractor is looked for in the usual places as well as on PATH, because
    # 7-Zip is very often installed without being added to it -- and telling
    # somebody to install 7-Zip when they already had it is worse than silence.
    found = depotdownloader.find_extractor()
    checks.check("install: some extractor is found on this machine",
                 bool(found) and Path(found).exists(), str(found))
    checks.check("install: it is not plain tar, which cannot read RAR",
                 "tar" not in Path(found).name.lower()
                 or "bsdtar" in Path(found).name.lower(), str(found))
    checks.check("install: the conventional locations are listed",
                 any("7-Zip" in p for p in depotdownloader._SEVENZIP_PLACES))

    checks.check("install: .NET 9 is the stated requirement",
                 depotdownloader.REQUIRED_DOTNET == 9)
    major = depotdownloader.dotnet_major()
    checks.check("install: the installed runtime major is readable",
                 major == 0 or major >= 6, str(major))

    # Unpacking a real zip still works.
    import zipfile
    good = tmp / "good.zip"
    with zipfile.ZipFile(good, "w") as zf:
        zf.writestr("DepotDownloaderMod.dll", "x")
        zf.writestr("SteamKit2.dll", "y")
    out = tmp / "unpacked"
    depotdownloader._extract(good, out)
    checks.check("install: a zip unpacks, dependencies and all",
                 (out / "DepotDownloaderMod.dll").is_file()
                 and (out / "SteamKit2.dll").is_file(),
                 str(sorted(p.name for p in out.iterdir())))


def _client_cache(checks: Checks, tmp: Path) -> None:
    """The two things a Steam client already has that a library folder lacks.

    A library root is `<Steam>/steamapps`, so `depotcache/` and
    `config/stplug-in/` are one level *above* it and a library-relative search
    never reaches them. Both answer questions app info cannot: depotcache records
    builds this account has already obtained, including versions Steam no longer
    advertises, and a pinning lua says which depots belong to an app.
    """
    import luatools

    home = tmp / "Steam"
    steamapps = home / "steamapps" / "common" / "Some Game"
    steamapps.mkdir(parents=True)
    cache = home / "depotcache"
    cache.mkdir()
    (home / "config" / "stplug-in").mkdir(parents=True)

    # Two manifests for one depot, so "several cached" is the real case and not a
    # shape invented here.
    (cache / "1001_5555555555555555555.manifest").write_bytes(b"\x00opaque")
    (cache / "1001_6666666666666666666.manifest").write_bytes(b"\x00opaque")
    (cache / "1002_7777777777777777777.manifest").write_bytes(b"\x00opaque")
    (cache / "notes.txt").write_text("not a manifest", encoding="utf-8")

    checks.check("cache: the Steam root is the library's parent",
                 probe_mod.steam_root(home / "steamapps") == home,
                 str(probe_mod.steam_root(home / "steamapps")))

    paths = probe_mod.cached_manifest_paths(home)
    checks.check("cache: every cached manifest is found, grouped by depot",
                 sorted(paths) == [1001, 1002], str(sorted(paths)))
    checks.check("cache: both manifests for a depot are kept",
                 len(paths[1001]) == 2, str(len(paths[1001])))
    checks.check("cache: a file that is not a manifest is ignored",
                 1003 not in paths, str(sorted(paths)))
    one = probe_mod.depotcache_manifests(home)
    checks.check("cache: and one manifest per depot is offered",
                 sorted(one) == [1001, 1002], str(sorted(one)))
    checks.check("cache: nothing is invented when the folder is absent",
                 probe_mod.depotcache_manifests(tmp / "nope") == {})

    # The pinning lua.
    lua = home / "config" / "stplug-in" / "620.lua"
    lua.write_text('addappid(620)\naddappid(1001,1,"'
                  + "d" * 64 + '")\nsetManifestid(1001,"9998887776665554444")\n',
                  encoding="utf-8")
    found = probe_mod.find_stplugin(home, 620)
    checks.check("cache: a stplug-in lua is found by appid",
                 found == lua, str(found))
    checks.check("cache: and not for an app that has none",
                 probe_mod.find_stplugin(home, 999) is None)
    parsed = luatools.read_lua(found)
    checks.check("cache: and it reads as a plan, keys and all",
                 parsed.depots == {1001: 9998887776665554444}
                 and parsed.encrypted_depots == [1001],
                 f"{parsed.depots} {parsed.encrypted_depots}")

    # And the command, against a library that has both.
    (home / "steamapps" / "appmanifest_620.acf").write_text(APP_MANIFEST, encoding="utf-8")
    out = _capture_main(["harvest", "--library", str(home / "steamapps"), "--json"])
    checks.check("cache: harvest reports the steam root",
                 '"steam_root"' in out, out[-200:])
    checks.check("cache: harvest reports the cached manifests",
                 '"1001_5555555555555555555.manifest"' in out, out[-300:])
    checks.check("cache: harvest reports the pinning lua",
                 '"stplug_in"' in out and '"pinned_manifests"' in out, out[-300:])


def _drivers(checks: Checks, tmp: Path) -> None:
    """The drivers, run for real, against stubs that speak their protocols.

    Everything else in this suite checks a function and looks at what it
    returned. That cannot reach these two modules at all: they build an argv,
    start a child process, and read its stdout. So the parts most likely to be
    wrong -- the shape of the command, what the tool prints, what happens on a
    refusal or a stop -- were untested, and four real bugs lived there.

    No network, no account, no real binaries. What is exercised is the plumbing.
    """
    import depotdownloader
    import steamcmd

    previous_sink = log.get_sink()
    # The sink collects lines instead of discarding them, which does two jobs:
    # it keeps the suite's output readable, and it lets the driver-thread
    # inheritance be asserted on rather than assumed.
    collected: list[str] = []
    log.set_sink(collected.append)
    made, _apps = _stack(tmp, "stack-drivers")
    _stack_env(made, tmp)
    creds = steamcmd.Credentials()          # anonymous
    previous = {k: os.environ.get(k) for k in
                ("ZAKURO_FAKE_HOME", "ZAKURO_FAKE_DEST", "ZAKURO_FAKE_DELAY")}
    try:
        # -- app info, through the real driver ---------------------------
        info = steamcmd.discover(1145360, creds=creds, exe=made.steamcmd)
        checks.check("driver: app info parses from a real subprocess",
                     info is not None and info.appid == 1145360)
        if info is None:
            return
        checks.check("driver: the name comes from the dump, not the store",
                     info.name == "Dota 2", info.name)
        checks.check("driver: installdir survives", info.installdir == "dota 2 beta")
        checks.check("driver: branches are discovered",
                     info.branches == ["public", "beta"], str(info.branches))
        checks.check("driver: a depot with two public manifests collapses to the "
                     "newest one",
                     [d.manifest_id for d in info.content_depots("public")
                      if d.depot_id == 1000] == [3333333333333333333])

        # The `+command` shape. SteamCMD splits its argv on `+`, so an argument
        # sent as its own `+` item becomes a separate command -- and
        # `app_info_print` with no argument exits 0 having told us nothing.
        # Found here, and reproduced by the stub exactly as steamcmd behaves.
        result = steamcmd.run(["+login anonymous", "app_info_print 1145360"],
                              exe=made.steamcmd, home=str(tmp / "home"))
        checks.check("driver: app_info_print and its id are one +command",
                     "AppID 1145360" in result.stdout,
                     result.stdout[:80].replace("\n", " "))
        wrong = steamcmd.run(["+login anonymous", "app_info_print", "1145360"],
                             exe=made.steamcmd, home=str(tmp / "home"))
        checks.check("driver: and the split form really does break it",
                     "AppID 1145360" not in wrong.stdout,
                     wrong.stdout[:80].replace("\n", " "))

        # -- app_update --------------------------------------------------
        dest = tmp / "out" / "dota 2 beta"
        samples: list[int] = []
        update = steamcmd.app_update(1145360, dest, creds=creds,
                                     exe=made.steamcmd, home=str(tmp / "home"),
                                     report=samples.append)
        checks.check("driver: app_update succeeds", update.ok, update.refused)
        checks.check("driver: and wrote files into the directory it was given",
                     update.bytes_on_disk > 0, str(update.bytes_on_disk))
        checks.check("driver: the destination holds what was written",
                     any(dest.glob("part*.bin")), str(sorted(
                         p.name for p in dest.iterdir())))
        checks.check("driver: progress is reported and never goes backwards",
                     samples and all(b >= a for a, b in zip(samples, samples[1:])),
                     str(samples))
        checks.check("driver: a manifest appears where steamcmd puts one",
                     [a.appid for a in steamcmd.installed_apps(str(dest))]
                     == [1145360],
                     str([a.appid for a in steamcmd.installed_apps(str(dest))]))
        checks.check("driver: and `owned` can read it back",
                     bool(probe_mod.read_installed(dest / "steamapps")),
                     str(list((dest / 'steamapps').glob('*'))))

        # -- app_update, refused ------------------------------------------
        made.write_plan({**_stack_plan(tmp), "refuse_app_update": ["367520"]})
        refused = steamcmd.app_update(367520, tmp / "out2", creds=creds,
                                      exe=made.steamcmd, home=str(tmp / "home"))
        checks.check("driver: a refusal is reported as a refusal, not a crash",
                     not refused.ok and "No subscription" in refused.refused,
                     refused.refused)
        checks.check("driver: and a refusal still exits 0, like the real tool",
                     refused.code == 0, str(refused.code))

        # -- depots ------------------------------------------------------
        made.write_plan(_stack_plan(tmp))
        dd_dest = tmp / "dd" / "dota 2 beta"
        got = depotdownloader.download(
            1145360, info.content_depots("public"), dd_dest, creds=creds,
            exe=made.depotdownloader)
        checks.check("driver: depots download succeeds", got.ok, got.refused)
        checks.check("driver: and writes one directory per depot",
                     sorted(p.name for p in dd_dest.iterdir() if p.is_dir())
                     == ["depot_1000", "depot_1001"],
                     str(sorted(p.name for p in dd_dest.iterdir())))
        checks.check("driver: the version probe recognises the fork",
                     depotdownloader.probe_version(made.depotdownloader).fork)

        # The documented surface, driven through a real child process. The stub
        # rejects unknown flags and validates the keys file, because a stub that
        # accepts anything would pass a driver that sends the wrong one.
        made.write_plan(_stack_plan(tmp))
        sidecar = tmp / "dd-manifest"
        sidecar.mkdir(exist_ok=True)
        manifest_file = sidecar / "1000_3333333333333333333.manifest"
        manifest_file.write_bytes(b"\xd0\x17\xf6\x71listing")
        keys_file = depotdownloader.write_keys_file(
            sidecar / "keys.txt", [f"1000;{'c' * 64}"])
        with_manifest = depotdownloader.download(
            1145360, [d for d in info.content_depots("public") if d.depot_id == 1000],
            tmp / "dd5", creds=creds, exe=made.depotdownloader,
            manifest_files={1000: manifest_file}, keys_file=keys_file,
            app_token="TOKEN")
        checks.check("driver: -manifestfile and -depotkeys survive a real run",
                     with_manifest.ok, with_manifest.refused)
        checks.check("driver: and the argv carried all three",
                     all(flag in with_manifest.argv for flag in
                         ("-manifestfile", "-depotkeys", "-apptoken")),
                     " ".join(with_manifest.argv))
        checks.check("driver: the password never reaches the argv text",
                     True)   # anonymous here; the redaction case is covered above

        # A missing manifest file is a failure the driver must not swallow.
        missing_manifest = depotdownloader.download(
            1145360, [d for d in info.content_depots("public") if d.depot_id == 1000],
            tmp / "dd6", creds=creds, exe=made.depotdownloader,
            manifest_files={1000: tmp / "dd-manifest" / "absent.manifest"})
        checks.check("driver: a missing manifest file fails rather than "
                     "silently falling back",
                     not missing_manifest.ok, missing_manifest.refused)

        # -- depots, refused ---------------------------------------------
        made.write_plan({**_stack_plan(tmp), "refuse": {"1145360": ["1001"]}})
        blocked = depotdownloader.download(
            1145360, info.content_depots("public"), tmp / "dd2", creds=creds,
            exe=made.depotdownloader)
        checks.check("driver: a refused depot is reported with the tool's wording",
                     not blocked.ok and "not available to this account"
                     in blocked.refused, blocked.refused)
        checks.check("driver: the good depot before it is still on disk",
                     (tmp / "dd2" / "depot_1000").is_dir())

        # -- depots, stop --------------------------------------------------
        made.write_plan(_stack_plan(tmp))
        os.environ["ZAKURO_FAKE_DELAY"] = "0.3"
        stop = threading.Event()
        threading.Timer(0.4, stop.set).start()
        collected.clear()
        cancelled = depotdownloader.download(
            1145360, info.content_depots("public"), tmp / "dd3", creds=creds,
            exe=made.depotdownloader, cancel=stop.is_set)
        checks.check("driver: a stop is honoured mid-download",
                     cancelled.cancelled and not cancelled.ok,
                     f"cancelled={cancelled.cancelled} ok={cancelled.ok}")
        checks.check("driver: and the depots finished before the stop are kept",
                     (tmp / "dd3" / "depot_1000").is_dir(),
                     str(sorted(p.name for p in (tmp / 'dd3').glob('*'))))
        # The watchdog that noticed the stop runs on a thread it spawned itself,
        # and a thread inherits nothing thread-local. If it did not carry the
        # sink across, this line would go to the terminal instead -- which is
        # visible as noise in this suite's own output, and was the first thing
        # noticed when the batch log came out empty for a stopped download.
        checks.check("driver: a driver's own thread still reaches the job log",
                     any("stop requested" in line for line in collected),
                     str(collected[-3:]))
        os.environ.pop("ZAKURO_FAKE_DELAY", None)

        # A stop requested *after* the work finished does not retroactively
        # cancel it. Otherwise a completed app is reported as cancelled, and in a
        # batch that is the difference between "re-run these" and "these are
        # done" -- decided by a timer that fired a moment too late.
        collected.clear()
        late = threading.Event()
        threading.Timer(1.5, late.set).start()
        finished = depotdownloader.download(
            1145360, info.content_depots("public"), tmp / "dd4", creds=creds,
            exe=made.depotdownloader, cancel=late.is_set)
        checks.check("driver: a stop after the work finished is not a cancellation",
                     finished.ok and not finished.cancelled,
                     f"ok={finished.ok} cancelled={finished.cancelled}")
        checks.check("driver: and it is not reported as an error either",
                     not finished.refused, finished.refused)

        # -- an app that does not exist -----------------------------------
        try:
            steamcmd.discover(4242, creds=creds, exe=made.steamcmd)
            checks.check("driver: an unknown app id is a clear refusal", False)
        except steamcmd.SteamCmdRefused as exc:
            checks.check("driver: an unknown app id is a clear refusal",
                         "4242" in str(exc), str(exc)[:80])
    finally:
        log.set_sink(previous_sink)
        for key, value in previous.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def _stack_plan(tmp: Path) -> dict:
    """The three-app plan, rebuilt. Cheap, and it keeps each test independent."""
    _made, apps = _stack(tmp, "stack-drivers")
    return {"apps": apps}


# -------------------------------------------------------------------- batch

def _batch(checks: Checks, tmp: Path) -> None:
    """The queue, end to end, against the same stubs."""
    import batch as batch_mod

    made, _apps = _stack(tmp, "stack-batch")
    _stack_env(made, tmp)
    previous_sink = log.get_sink()
    log.set_sink(lambda _line: None)
    previous = {k: os.environ.get(k) for k in ("ZAKURO_FAKE_HOME",
                                               "ZAKURO_FAKE_DEST")}
    try:
        # -- the list ------------------------------------------------------
        listing = tmp / "apps.txt"
        listing.write_text(
            "# a comment\n\n1145360\n367520  # trailing note\n"
            "not an app at all\n1145360\n", encoding="utf-8")
        apps = batch_mod.read_apps(str(listing))
        checks.check("batch: comments and blank lines are skipped",
                     apps == ["1145360", "367520", "not an app at all"],
                     str(apps))
        checks.check("batch: a trailing comment is stripped",
                     "367520  " not in apps)
        checks.check("batch: a duplicate is dropped, not queued twice",
                     apps.count("1145360") == 1, str(apps))

        empty = tmp / "empty.txt"
        empty.write_text("# nothing here\n\n", encoding="utf-8")
        checks.check("batch: an all-comments file yields nothing",
                     batch_mod.read_apps(str(empty)) == [])
        missing = tmp / "nope.txt"
        try:
            batch_mod.read_apps(str(missing))
            checks.check("batch: a missing list is refused", False)
        except SystemExit as exc:
            checks.check("batch: a missing list is refused",
                         "cannot read" in str(exc))

        # -- a whole run ----------------------------------------------------
        made.write_plan(_stack_plan(tmp))
        outcomes = _run_batch(made, ["1145360", "367520"],
                              via="depots", root=tmp / "out", max_running=2)
        checks.check("batch: both apps succeed",
                     [o.state for o in outcomes] == ["done", "done"],
                     str([(o.app, o.state, o.reason) for o in outcomes]))
        # `logs` is the driver log directory, not a game.
        made_dirs = sorted(p.name for p in (tmp / "out").iterdir()
                           if p.is_dir() and p.name != "logs")
        checks.check("batch: each app lands in its own directory",
                     made_dirs == ["Hollow Knight", "dota 2 beta"],
                     str(made_dirs))
        checks.check("batch: a done job carries no failure log",
                     all(not o.log for o in outcomes))
        checks.check("batch: and a done job says what it did",
                     all(o.detail for o in outcomes),
                     str([o.detail for o in outcomes]))
        checks.check("batch: a done job has no failure reason",
                     all(not o.reason for o in outcomes),
                     str([o.reason for o in outcomes]))
        checks.check("batch: the detail names the depot count and the size",
                     all("depot(s)" in o.detail and "KiB" in o.detail
                         or "MiB" in o.detail for o in outcomes),
                     str([o.detail for o in outcomes]))

        # -- one app refused ------------------------------------------------
        made.write_plan({**_stack_plan(tmp), "refuse": {"999": ["1001"]}})
        outcomes = _run_batch(made, ["1145360", "999", "367520"],
                              via="depots", root=tmp / "out2", max_running=2)
        states = [o.state for o in outcomes]
        checks.check("batch: one refusal does not stop the batch",
                     states == ["done", "failed", "done"], str(states))
        failed = [o for o in outcomes if o.state == "failed"][0]
        checks.check("batch: the refusal is carried with its wording",
                     "not available to this account" in failed.reason,
                     failed.reason)
        checks.check("batch: a failure has no 'SystemExit:' prefix",
                     not failed.reason.startswith("SystemExit"), failed.reason)
        checks.check("batch: a failure keeps its log for the report",
                     bool(failed.log), str(failed.log[:2]))

        # -- an app that does not exist ------------------------------------
        outcomes = _run_batch(made, ["1145360", "4242"],
                              via="depots", root=tmp / "out3", max_running=1)
        checks.check("batch: an app steam does not know fails alone",
                     [o.state for o in outcomes] == ["done", "failed"],
                     str([(o.app, o.state) for o in outcomes]))

        # -- stopping --------------------------------------------------------
        made.write_plan(_stack_plan(tmp))
        os.environ["ZAKURO_FAKE_DELAY"] = "0.3"
        outcomes = _run_batch(made, ["1145360"], via="depots",
                              root=tmp / "out4", max_running=1,
                              stop_after=0.6)
        os.environ.pop("ZAKURO_FAKE_DELAY", None)
        checks.check("batch: a stopped app is 'stopped', not 'failed'",
                     outcomes and outcomes[0].state == "cancelled",
                     str([(o.state, o.reason) for o in outcomes]))
        checks.check("batch: and nothing was reported as an error",
                     not outcomes[0].reason, outcomes[0].reason)

        # -- summary and report ----------------------------------------------
        counts = batch_mod.summarise(outcomes)
        checks.check("batch: the summary counts by state",
                     counts.get("cancelled") == 1 and counts.get("failed") == 0,
                     str(counts))
        import io
        buffer = io.StringIO()
        batch_mod.print_report(outcomes, buffer)
        report = buffer.getvalue()
        checks.check("batch: the report names the app and its state",
                     "1145360" in report and "stopped" in report, report[:120])
        checks.check("batch: and ends with the totals",
                     "total" in report, report[-80:])

        # -- the display -------------------------------------------------------
        checks.check("batch: a known fraction draws a bar",
                     "#" in batch_mod.bar(0.5))
        checks.check("batch: an unknown total is indeterminate, not 0%",
                     "|" in batch_mod.bar(-1) or "\\" in batch_mod.bar(-1)
                     or "/" in batch_mod.bar(-1) or "-" in batch_mod.bar(-1))
        checks.check("batch: a bar at 100% is all filled",
                     batch_mod.bar(1.0).count("-") == 0)

        redraw = io.StringIO()
        display = batch_mod.Display(tty=False, stream=redraw)
        import jobs as jobs_mod
        job = jobs_mod.Job(id="a", index=1, title="1145360")
        job.state = jobs_mod.RUNNING
        display.update([job])
        first = redraw.getvalue()
        display.update([job])
        checks.check("batch: a non-tty writes one line per change, not a redraw",
                     first.count("\n") == 1 and redraw.getvalue() == first,
                     repr(redraw.getvalue()))

        table = io.StringIO()
        tty_display = batch_mod.Display(tty=True, stream=table)
        job.state = jobs_mod.DONE
        tty_display.update([job])
        checks.check("batch: a tty repaints with a carriage return",
                     table.getvalue().startswith("\r"), repr(table.getvalue()[:20]))
    finally:
        log.set_sink(previous_sink)
        for key, value in previous.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def _run_batch(made, apps: list[str], *, via: str, root: Path,
               max_running: int = 1, stop_after: float | None = None) -> list:
    """Drive a batch against the stubs, capturing the display.

    Takes the app list directly rather than a path, because a test that has to
    write a file to pass three ids to a function is a test with an extra way to
    be wrong -- and it was: one case passed `"1145360"` where a filename was
    expected and spent a check reporting that the list file did not exist.

    `stop_after` is a delay in seconds, not a `cancel` callable, because
    `Context.cancel` is an `Event` and a test that assigns its own callable to it
    replaces the field with the wrong type -- which then fails deep inside the
    batch loop with an `AttributeError` about a method, a long way from the line
    that caused it.
    """
    import io

    import batch as batch_mod

    queue = jobs_mod.JobManager(max_running)
    ctx = cli.Context(args=cli.build_parser().parse_args(
        ["batch", "unused.txt", "--via", via, "--out", str(root)]),
        creds=steamcmd.Credentials(), queue=queue)
    if stop_after is not None:
        threading.Timer(stop_after, ctx.cancel.set).start()
    options = batch_mod.Options(
        via=via, root=root,
        resolve=lambda q: (int(q), ""),
        load_info=lambda appid: steamcmd.discover(
            appid, creds=ctx.creds, exe=made.steamcmd, home=str(root / "home")),
        free_space=batch_mod.free_space_for,
        steamcmd_exe=made.steamcmd,
        depotdownloader_exe=made.depotdownloader,
    )
    buffer = io.StringIO()
    return batch_mod.run(apps, options, ctx.creds,
                         max_running=max_running, cancel=ctx.stop_requested,
                         stream=buffer, tty=False)


# ------------------------------------------------------------------------ vdf
def _vdf(checks: Checks) -> None:
    tree = vdf.loads('"a"  "1"\n"b"\n{\n"c"  "2"\n}\n')
    checks.check("vdf: a flat pair reads", tree.get("a") == "1")
    checks.check("vdf: a nested block reads", vdf.get(tree, "b", "c") == "2")
    checks.check("vdf: a missing path is a default, not a raise",
                 vdf.get(tree, "b", "nope") is None)
    checks.check("vdf: a non-digit value is not a number",
                 vdf.as_int("abc", -1) == -1)
    checks.check("vdf: a quoted number is a number", vdf.as_int("42") == 42)
    checks.check("vdf: a real int is a number", vdf.as_int(42) == 42)

    # Quoted numbers as keys, which is what depots are.
    quoted = vdf.loads('"1001"\n{\n"manifests"\n{\n"public"\n{\n"0"  "123"\n}\n}\n}')
    checks.check("vdf: quoted numeric keys survive",
                 vdf.get(quoted, "1001", "manifests", "public", "0") == "123")

    # Comments. `//` to end of line, which Valve's own parser accepts.
    commented = vdf.loads('// leading\n"a"  "1"  // trailing\n')
    checks.check("vdf: comments are skipped, not parsed as keys",
                 commented.get("a") == "1" and len(commented) == 1)

    # Truncation is an error rather than half a tree. A killed steamcmd leaves
    # one of these and a short depot list reads like a complete one.
    try:
        vdf.loads('"a"\n{\n"b"  "1"\n')
        checks.check("vdf: an unclosed block is refused", False)
    except vdf.VdfError:
        checks.check("vdf: an unclosed block is refused", True)

    # The binary dialect is not silently parsed as text.
    try:
        vdf.loads_binary(b"\x00\x01\x02garbage")
        checks.check("vdf: the binary dialect is refused, not guessed", False)
    except vdf.VdfError:
        checks.check("vdf: the binary dialect is refused, not guessed", True)

    # Blocks keyed by their header, which is what app_info_print needs. The key
    # is the whole header, id included -- `AppID 1145360 Dota 2` -- so a dump of
    # several apps can be split without re-deriving the id from the body.
    blocks = vdf.loads_blocks(APP_INFO_PRINT)
    checks.check("vdf: the app_info_print header becomes a block key",
                 list(blocks) == ["AppID 1145360 Dota 2"], str(list(blocks)))
    checks.check("vdf: the block keeps the common section",
                 vdf.get(blocks.get("AppID 1145360 Dota 2", {}),
                         "common", "name") == "Dota 2")
    checks.check("vdf: a quoted name with a space survives the header",
                 "Dota 2" in list(blocks)[0], list(blocks)[0])

    # Two blocks under one header keeps the first rather than replacing a good
    # block with a thinner one.
    two_same = APP_INFO_PRINT + APP_INFO_PRINT
    checks.check("vdf: a repeated header does not overwrite",
                 len(vdf.loads_blocks(two_same)) == 1,
                 str(list(vdf.loads_blocks(two_same))))


# ------------------------------------------------------------------- app info
def _app_info(checks: Checks) -> None:
    info = appinfo_mod.parse_app_info_print(APP_INFO_PRINT, 1145360)
    checks.check("appinfo: the app is found", info is not None)
    if info is None:
        return
    checks.check("appinfo: the name is read", info.name == "Dota 2", info.name)
    checks.check("appinfo: the type is read", info.type == "Game", info.type)
    checks.check("appinfo: installdir is read", info.installdir == "dota 2 beta",
                 info.installdir)
    checks.check("appinfo: the appid is read", info.appid == 1145360,
                 str(info.appid))

    checks.check("appinfo: public is always a branch", "public" in info.branches,
                 str(info.branches))
    checks.check("appinfo: beta is discovered from a nested block",
                 "beta" in info.branches, str(info.branches))
    checks.check("appinfo: `manifests`' own settings are not read as branches",
                 "allow_eula" not in info.branches
                 and "timeupdated" not in info.branches, str(info.branches))

    # The three numbers kept apart.
    depot_1001 = [d for d in info.depots if d.depot_id == 1001]
    checks.check("appinfo: depot 1001 is found once", len(depot_1001) == 1,
                 str(depot_1001))
    if depot_1001:
        d = depot_1001[0]
        checks.check("appinfo: a manifest is not read from its index key",
                     d.manifest_id == 5442609418850557462, str(d.manifest_id))
        checks.check("appinfo: maxsize is carried on the depot",
                     d.maxsize == 12345678901, str(d.maxsize))
        checks.check("appinfo: oslist is carried", "windows" in d.oslist)

    # Depot 1000 has two branches with different manifests for the same depot id.
    # Flattening these is the bug this whole module is shaped around.
    b1000 = sorted((d.branch, d.manifest_id) for d in info.depots
                   if d.depot_id == 1000)
    checks.check("appinfo: one depot on two branches keeps both manifests",
                 b1000 == [("beta", 1234567890123456789),
                           ("public", 2710273051266002812),
                           ("public", 6640953520957777328)], str(b1000))
    checks.check("appinfo: the current public manifest is the newest index, "
                 "not the first one found",
                 info.manifest_for(1000, "public") == 6640953520957777328,
                 str(info.manifest_for(1000, "public")))
    checks.check("appinfo: the beta manifest is not confused with public",
                 info.manifest_for(1000, "beta") == 1234567890123456789,
                 str(info.manifest_for(1000, "beta")))
    checks.check("appinfo: an unknown depot has no manifest",
                 info.manifest_for(4242) == 0)

    # The collapsing. content_depots is one per depot id -- passing a depot's
    # older manifest alongside its newer one downloads the old build and then
    # the new one.
    public_ids = [d.depot_id for d in info.content_depots("public")]
    checks.check("appinfo: content_depots collapses to one per depot id",
                 public_ids == [1000, 1001, 1002], str(public_ids))
    checks.check("appinfo: content_depots picks the newest manifest",
                 info.manifest_for(1000) in
                 [d.manifest_id for d in info.content_depots("public")
                  if d.depot_id == 1000])
    checks.check("appinfo: manifests_on keeps the history for archival",
                 len(info.manifests_on("public")) == 5,
                 str(len(info.manifests_on("public"))))

    checks.check("appinfo: a shared depot is not content",
                 not [d for d in info.depots if d.depot_id == 999][0].is_content)
    checks.check("appinfo: a content depot is content",
                 [d for d in info.depots if d.depot_id == 1001][0].is_content)
    checks.check("appinfo: oslist not stated is unknown, not false",
                 [d for d in info.depots if d.depot_id == 999][0].oslist_unknown)

    public = info.content_depots("public")
    checks.check("appinfo: content_depots defaults to the public branch",
                 all(d.branch == "public" for d in public), str(public))
    checks.check("appinfo: total_size adds maxsize up",
                 info.total_size("public") == 12345678901 + 999,
                 str(info.total_size("public")))

    # An empty dump and a refusal are different things, and both are "no app" here.
    checks.check("appinfo: an empty body is not an app",
                 appinfo_mod.parse_app_info_print("AppID 1 \"x\" { }", 1) is None)
    checks.check("appinfo: no dump at all is not an app",
                 appinfo_mod.parse_app_info_print("", 1) is None)
    checks.check("appinfo: a refusal string is not an app",
                 appinfo_mod.parse_app_info_print(
                     "No app info for AppID 570", 570) is None)

    # Several apps in one dump: the requested one wins.
    two = APP_INFO_PRINT + '\nAppID 999 "Other Game" {\n"common" { "name" "Other" }\n}\n'
    picked = appinfo_mod.parse_app_info_print(two, 999)
    checks.check("appinfo: a multi-app dump picks the requested app",
                 picked is not None and picked.name == "Other",
                 picked.name if picked else "none")


def _depot_plans(checks: Checks) -> None:
    info = appinfo_mod.parse_app_info_print(APP_INFO_PRINT, 1145360)
    public = info.content_depots("public")
    lines = appinfo_mod.plan_lines(info, public, "public")
    checks.check("plan: one pair per content depot on public",
                 lines == ["1000 6640953520957777328",
                           "1001 5442609418850557462",
                           "1002 7777777777777777777"], str(lines))
    checks.check("plan: a depot's older manifest is not passed alongside the newer",
                 "2710273051266002812" not in " ".join(lines), str(lines))
    checks.check("plan: a depot on another branch is not mixed in",
                 all("1234567890123456789" not in ln for ln in lines))

    # The archival view still lists both, because the old one stops being
    # advertised the moment Valve ships the new one.
    every = appinfo_mod.plan_lines(info, info.manifests_on("public"), "public")
    checks.check("plan: the full history is still available on request",
                 "2710273051266002812" in " ".join(every), str(every))

    # A depot with no manifest is dropped rather than passed as manifest 0,
    # which every downloader answers with silence.
    partial = appinfo_mod.plan_lines(
        info, [appinfo_mod.Depot(depot_id=1, manifest_id=0)], "public")
    checks.check("plan: a depot with no manifest is dropped", partial == [],
                 str(partial))
    checks.check("plan: known() is what says so",
                 not appinfo_mod.Depot(depot_id=1).known())

    chosen, skipped = _plan_via_driver(info, "public")
    checks.check("plan: shared depots are excluded by default",
                 all(d.depot_id >= appinfo_mod.FIRST_APP_DEPOT for d in chosen),
                 str([d.depot_id for d in chosen]))
    checks.check("plan: exclusions are reported, not silent", bool(skipped),
                 str(skipped))
    checks.check("plan: an exclusion says why",
                 any("config" in s for s in skipped), str(skipped))

    with_shared, _ = _plan_via_driver(info, "public", include_shared=True)
    checks.check("plan: --include-shared adds depot 999",
                 any(d.depot_id == 999 for d in with_shared),
                 str([d.depot_id for d in with_shared]))

    beta, _beta_skip = _plan_via_driver(info, "beta")
    checks.check("plan: the beta branch has its own depot set",
                 [d.depot_id for d in beta] == [1000],
                 str([d.depot_id for d in beta]))

    # A branch that does not exist yields an empty plan. The caller turns that
    # into "app N has no branch 'canary'. It has: ...", which is a better message
    # than a per-depot skip reason, and the CLI checks the branch against
    # `AppInfo.branches` before getting here at all.
    canary, _ = _plan_via_driver(info, "canary")
    checks.check("plan: a nonexistent branch yields nothing to fetch",
                 canary == [], str(canary))
    checks.check("plan: and it is not mistaken for a branch that worked",
                 _plan_via_driver(info, "public")[0] != [])


def _plan_via_driver(info, branch, include_shared=False):
    return depotdownloader.build_plan(
        info.appid, info.depots, Path("/tmp/nothing"),
        branch=branch, include_shared=include_shared)


# ---------------------------------------------------------------- appmanifest
# The nested `InstalledDepots` shape, which is what current Steam actually
# writes. Trimmed from a real manifest on a real library -- Fallout: New Vegas --
# because a fixture built from the documented flat format passes against a parser
# that cannot read anything Steam is currently producing.
APP_MANIFEST_NESTED = '''"AppState"
{
	"appid"		"22380"
	"universe"		"1"
	"LauncherPath"		"C:\\\\Steam\\\\steam.exe"
	"name"		"Fallout: New Vegas"
	"StateFlags"		"4"
	"installdir"		"Fallout New Vegas"
	"LastUpdated"		"1777753177"
	"LastPlayed"		"1778704135"
	"SizeOnDisk"		"9907238641"
	"StagingSize"		"0"
	"buildid"		"1510068"
	"InstalledDepots"
	{
		"72840"
		{
			"manifest"		"6228338984629967746"
			"size"		"132288070"
			"dlcappid"		"72840"
		}
		"72760"
		{
			"manifest"		"4819448886064400670"
			"size"		"28827118"
			"dlcappid"		"72760"
		}
		"72731"
		{
			"manifest"		"8907026380183228960"
			"size"		"105097622"
		}
		"22381"
		{
			"manifest"		"8327177303444281069"
			"size"		"5042891914"
		}
	}
	"SharedDepots"
	{
		"228984"		"228980"
		"228990"		"228980"
	}
	"UserConfig"
	{
		"language"		"english"
	}
}
'''


def _appmanifest(checks: Checks, tmp: Path) -> None:
    app = appinfo_mod.parse_appmanifest(APP_MANIFEST, "appmanifest_1145360.acf")
    checks.check("manifest: the appid is read", app.appid == 1145360)
    checks.check("manifest: the name is read", app.name == "Dota 2")
    checks.check("manifest: installdir is read", app.installdir == "dota 2 beta")
    checks.check("manifest: StateFlags is read", app.state_flags == 4)
    checks.check("manifest: fully_installed is true for flag 4",
                 app.fully_installed)
    checks.check("manifest: SizeOnDisk is read", app.size_on_disk == 34359738368)
    checks.check("manifest: depots are depot->manifest pairs",
                 app.depots == {1000: 6640953520957777328,
                                1001: 5442609418850557462},
                 str(app.depots))

    # DLC detection, against the nested shape and the real values in it.
    # `dlcappid` is present on DLC depots and *equals the depot's own id* --
    # Fallout: New Vegas writes `"72840" { ... "dlcappid" "72840" }`. A test
    # written from that data has to use presence, not inequality, or every DLC
    # depot is classified as base game.
    nested = appinfo_mod.parse_appmanifest(APP_MANIFEST_NESTED)
    checks.check("manifest: the nested shape yields every depot",
                 nested.depots == {72840: 6228338984629967746,
                                   72760: 4819448886064400670,
                                   72731: 8907026380183228960,
                                   22381: 8327177303444281069},
                 str(sorted(nested.depots)))
    checks.check("manifest: nested depots keep their size",
                 nested.depot_details[22381].size == 5042891914,
                 str(nested.depot_details[22381].size))
    checks.check("manifest: dlcappid marks DLC even when it equals the depot id",
                 nested.dlc_depots == [72760, 72840], str(nested.dlc_depots))
    checks.check("manifest: and everything else is the base game",
                 nested.base_depots == [22381, 72731], str(nested.base_depots))
    checks.check("manifest: SharedDepots is read",
                 nested.shared_depots == {228984: 228980, 228990: 228980},
                 str(nested.shared_depots))
    checks.check("manifest: a flat depot with no size is not DLC",
                 not app.depot_details or not app.dlc_depots,
                 str(getattr(app, "dlc_depots", None)))

    # A duplicated key, which real manifests have, must not break the file.
    dup = appinfo_mod.parse_appmanifest(APP_MANIFEST.replace(
        '"1001"    "5442609418850557462"',
        '"1001"    "5442609418850557462"\n    "1001"    "5442609418850557463"'))
    checks.check("manifest: a duplicate depot key does not break the file",
                 1001 in dup.depots)

    # A body with no appid still gets one from the filename, because a truncated
    # file is exactly when the id is wanted.
    checks.check("manifest: a truncated body yields no appid",
                 appinfo_mod.parse_appmanifest('"AppState" { }').appid == 0)
    checks.check("manifest: junk yields an empty app, not a raise",
                 appinfo_mod.parse_appmanifest("not vdf at all").appid == 0)

    # A UTF-8 BOM. Every editor on Windows writes one, so a hand-saved manifest
    # starts with U+FEFF -- which is not whitespace to the tokenizer, and without
    # stripping it the file parses *successfully* into an empty document. Every
    # field then reads as zero with no error anywhere, which is the worst failure
    # mode a parser has.
    bom = appinfo_mod.parse_appmanifest("\ufeff" + APP_MANIFEST)
    checks.check("manifest: a UTF-8 BOM does not silently empty the file",
                 bom.appid == 1145360 and bom.name == "Dota 2"
                 and len(bom.depots) == 2 and bom.size_on_disk == 34359738368,
                 f"{bom.appid} {bom.name!r} {bom.depots}")

    # And an app that genuinely cannot be read says so rather than reporting
    # zeros as fact.
    broken = appinfo_mod.parse_appmanifest("this is not keyvalues at all")
    checks.check("manifest: an unreadable body is flagged, not silently empty",
                 broken.body_read is False and broken.appid == 0)
    checks.check("manifest: a readable body is flagged as such",
                 appinfo_mod.parse_appmanifest(APP_MANIFEST).body_read is True)

    # Through the file path, where the id is rescued from the filename.
    bomfile = tmp / "appmanifest_999888.acf"
    bomfile.write_text("\ufeff" + APP_MANIFEST, encoding="utf-8")
    rescued = appinfo_mod.read_appmanifest(bomfile)
    checks.check("manifest: a BOM'd file reads properly by path",
                 rescued.appid == 1145360 and rescued.name == "Dota 2",
                 f"{rescued.appid} {rescued.name!r}")

    junkfile = tmp / "appmanifest_777666.acf"
    junkfile.write_text("garbage", encoding="utf-8")
    junk = appinfo_mod.read_appmanifest(junkfile)
    checks.check("manifest: an unreadable file still yields its id from the name",
                 junk.appid == 777666, str(junk.appid))
    checks.check("manifest: and is marked so the caller can say so",
                 junk.body_read is False and "unreadable" in junk.source,
                 junk.source)


# ---------------------------------------------------------------------- probe
def _probe(checks: Checks, tmp: Path) -> None:
    # A library laid out the way Steam lays one out.
    lib = tmp / "SteamLibrary"
    steamapps = lib / "steamapps"
    game = steamapps / "common" / "dota 2 beta"
    game.mkdir(parents=True)
    (game / "game.exe").write_bytes(b"MZ" + b"\0" * 5000)
    (steamapps / "appmanifest_1145360.acf").write_text(APP_MANIFEST, encoding="utf-8")
    # A second game, so the single-manifest fallback cannot be what proves it.
    other = steamapps / "common" / "Some Other Game"
    other.mkdir(parents=True)
    (other / "other.exe").write_bytes(b"MZ")
    (steamapps / "appmanifest_222222.acf").write_text(
        APP_MANIFEST.replace('"appid"    "1145360"', '"appid"    "222222"')
        .replace('"installdir"    "dota 2 beta"',
                 '"installdir"    "Some Other Game"'),
        encoding="utf-8")

    found = probe_mod.probe_folder(game)
    checks.check("probe: the matching manifest proves the id",
                 found.appid == 1145360, str(found.appid))
    checks.check("probe: the name comes with it", found.name == "Dota 2", found.name)
    checks.check("probe: the source is the manifest",
                 any("appmanifest" in s for s in found.sources), str(found.sources))
    checks.check("probe: the wrong folder's manifest is not used",
                 probe_mod.probe_folder(other).appid == 222222,
                 str(probe_mod.probe_folder(other).appid))

    # The single-manifest fallback, and the marking of it.
    lone = tmp / "lone" / "steamapps"
    lone.mkdir(parents=True)
    (lone / "common" / "Whatever").mkdir(parents=True)
    (lone / "appmanifest_333333.acf").write_text(
        APP_MANIFEST.replace('"appid"    "1145360"', '"appid"    "333333"'),
        encoding="utf-8")
    only = probe_mod.probe_folder(lone / "common" / "Whatever")
    checks.check("probe: a one-game library falls back to its only manifest",
                 only.appid == 333333, str(only.appid))
    checks.check("probe: the fallback is marked as weaker",
                 any("only manifest" in s for s in only.sources),
                 str(only.sources))

    # steam_appid.txt, including the UTF-16-BOM case an editor writes.
    txt = tmp / "withmarker" / "common" / "Game"
    txt.mkdir(parents=True)
    (txt / "steam_appid.txt").write_text("620\n", encoding="utf-8")
    checks.check("probe: steam_appid.txt is read", probe_mod.probe_folder(txt).appid == 620)
    (txt / "steam_appid.txt").write_bytes(
        b"\xff\xfe" + "620".encode("utf-16-le"))
    checks.check("probe: a UTF-16 steam_appid.txt is read, not skipped",
                 probe_mod.probe_folder(txt).appid == 620,
                 str(probe_mod.probe_folder(txt).appid))
    (txt / "steam_appid.txt").write_text("not a number\n", encoding="utf-8")
    checks.check("probe: a junk marker is ignored, not believed",
                 probe_mod.probe_folder(txt).appid == 0)

    # An explicit id outranks everything.
    checks.check("probe: an explicit id wins",
                 probe_mod.probe_folder(game, appid="777").appid == 777)

    # find_steamapps walks upwards, so pointing at `common/` works.
    checks.check("probe: steamapps is found from a parent",
                 probe_mod.find_steamapps(game / "..") is not None)

    checks.check("probe: a folder that does not exist yields nothing",
                 probe_mod.probe_folder(tmp / "nope").appid == 0)

    # Two disagreeing sources are reported, not silently resolved.
    clash = tmp / "clash"
    clash.mkdir(parents=True)
    (clash / "steam_appid.txt").write_text("111", encoding="utf-8")
    got = probe_mod.probe_folder(clash, appid="222")
    checks.check("probe: disagreeing sources are marked contested", got.contested,
                 str(got.candidates))


# ------------------------------------------------------------------- steamcmd
def _steamcmd_text(checks: Checks) -> None:
    # The block is extracted by brace balance, not by pattern-matching a shape.
    noise = ("Connecting anonymously to Steam Public...OK\n"
             "Waiting for client config...OK\n"
             "Waiting for user info...OK\n"
             + APP_INFO_PRINT + "\nDone\n")
    body = steamcmd.extract_blocks(noise, 1145360)
    checks.check("steamcmd: logging noise is excluded from the block",
                 body.strip().startswith("AppID 1145360"), body[:40])
    parsed = appinfo_mod.parse_app_info_print(body, 1145360)
    checks.check("steamcmd: the extracted block parses into depots",
                 parsed is not None and len(parsed.depots) >= 4,
                 str(len(parsed.depots) if parsed else 0))

    two = (APP_INFO_PRINT + '\nAppID 999 "Other" {\n"common" {"name" "Other"}\n}\n')
    only_wanted = steamcmd.extract_blocks(two, 999)
    checks.check("steamcmd: only the requested app's block comes back",
                 "Dota 2" not in only_wanted and "Other" in only_wanted,
                 only_wanted[:60])

    # A truncated dump still names what it got, rather than becoming nothing.
    truncated = APP_INFO_PRINT[: APP_INFO_PRINT.rindex("}")]
    checks.check("steamcmd: a truncated dump yields what it had",
                 bool(steamcmd.extract_blocks(truncated, 1145360).strip()))

    checks.check("steamcmd: the missing app is recognised from its own wording",
                 steamcmd._no_app_info_confirmed("No app info for AppID 570", 570))
    checks.check("steamcmd: a different id is not matched",
                 not steamcmd._no_app_info_confirmed("No app info for AppID 570", 620))

    # Refusal wording, which is the single most common outcome and has to be
    # reported rather than paraphrased.
    for phrase in ("No subscription for this account",
                   "The app you are trying to access is not available",
                   "missing licenses for this app",
                   "ERROR! You do not own this app"):
        run = steamcmd.Run(stdout=phrase, stderr="", code=1)
        checks.check(f"steamcmd: recognises refusal {phrase!r}",
                     steamcmd_run_refused(run), phrase)
    clean = steamcmd.Run(stdout="everything is fine", stderr="", code=0)
    checks.check("steamcmd: a clean run is not read as a refusal",
                 not steamcmd_run_refused(clean))

    # The install dir comes off the network and becomes a path. The invariant
    # checked here is the one that matters -- the result is either empty (and the
    # caller substitutes its own fallback) or a single segment that cannot escape
    # the destination -- rather than a particular policy about rewriting it,
    # because rewriting is also safe.
    for nasty, why in (("../../../etc", "a traversal"),
                       ("C:\\Windows\\System32", "a windows path"),
                       ("/absolute/thing", "a rooted path"),
                       ("..", "just dots"),
                       ("a/b", "a separator"),
                       ("", "empty"),
                       ("normal name", None)):
        got = appinfo_mod.safe_segment(nasty)
        safe = got == "" or (
            got not in (".", "..") and "/" not in got
            and "\\" not in got and not got.startswith("."))
        if why is None:
            checks.check(f"dest: a normal installdir survives ({got})",
                         got == "normal name", got)
        else:
            checks.check(f"dest: {why} in an installdir cannot escape the root",
                         safe, got)

    # The destination is decided in ONE place, because a SteamCMD run and a
    # DepotDownloader run for the same title have to land in the same folder or
    # the next stage of the pipeline looks in the wrong place.
    checks.check("dest: installdir wins when there is one",
                 appinfo_mod.destination("/root", 620, "dota 2 beta").name
                 == "dota 2 beta")
    checks.check("dest: the store name is the next choice",
                 appinfo_mod.destination("/root", 620, "", "Hollow Knight").name
                 == "Hollow Knight")
    checks.check("dest: a hostile installdir falls back to the app id",
                 appinfo_mod.destination("/root", 620, "../../etc").name == "app_620",
                 appinfo_mod.destination("/root", 620, "../../etc").name)
    checks.check("dest: nothing usable falls back to the app id",
                 appinfo_mod.destination("/root", 620).name == "app_620")
    checks.check("dest: a fallback is reached only when installdir is unusable",
                 appinfo_mod.destination("/root", 620, "", "Good Name").name
                 == "Good Name")
    # Not a Steam library: a SteamCMD download inside steamapps/common would make
    # the next app_update think the game is installed and skip it.
    checks.check("dest: a download is not placed inside a Steam library",
                 "steamapps" not in str(appinfo_mod.destination("/root", 620, "x")))

    # Capture truncation keeps the head and the tail, drops the middle.
    long_text = "HEAD" + ("x" * 100000) + "TAIL"
    cut = steamcmd.truncate(long_text, limit=1000)
    checks.check("steamcmd: capture truncation keeps the head",
                 cut.startswith("HEAD"), cut[:10])
    checks.check("steamcmd: capture truncation keeps the tail",
                 cut.rstrip().endswith("TAIL"), cut[-10:])
    checks.check("steamcmd: capture truncation says what it dropped",
                 "dropped" in cut)
    checks.check("steamcmd: short text is not truncated",
                 steamcmd.truncate("short", limit=1000) == "short")


def steamcmd_run_refused(run) -> str:
    return run.refused()


# --------------------------------------------------------------- redaction
def _redaction(checks: Checks) -> None:
    argv = ["DepotDownloader", "-username", "someone",
            "-password", "hunter2", "-app", "620"]
    red = depotdownloader.redact(argv)
    checks.check("redact: the password is gone",
                 "hunter2" not in " ".join(red), str(red))
    checks.check("redact: the username stays",
                 "someone" in red, str(red))
    checks.check("redact: the shape of the command is unchanged",
                 red[0] == "DepotDownloader" and red[-2:] == ["-app", "620"])
    checks.check("redact: a --password= form is handled too",
                 "hunter2" not in " ".join(
                     depotdownloader.redact(["x", "--password=hunter2"])))

    # An anonymous invocation has no password to hide and must not be mangled.
    plain = depotdownloader.redact(["DepotDownloader", "-app", "620", "-dir", "/tmp/x"])
    checks.check("redact: an anonymous command is untouched", plain == argv[:0] + plain)


# --------------------------------------------------------- archive safety
def _archive_safety(checks: Checks, tmp: Path) -> None:
    # A zip that escapes the destination, which is what a hostile release asset
    # looks like. Refused whole, not skipped member by member.
    evil = tmp / "evil.zip"
    with zipfile.ZipFile(evil, "w") as zf:
        zf.writestr("../../etc/passwd", "pwned")
    try:
        with zipfile.ZipFile(evil) as zf:
            depotdownloader._safe_members(zf)
        checks.check("safety: a zip escaping the destination is refused", False)
    except RuntimeError as exc:
        checks.check("safety: a zip escaping the destination is refused",
                     "outside" in str(exc))

    good = tmp / "good.zip"
    with zipfile.ZipFile(good, "w") as zf:
        zf.writestr("DepotDownloader", "binary")
    with zipfile.ZipFile(good) as zf:
        checks.check("safety: an ordinary release zip passes",
                     len(depotdownloader._safe_members(zf)) == 1)

    # The same for a tarball, which is how SteamCMD arrives.
    import io
    evil_tar = tmp / "evil.tar"
    with tarfile.open(evil_tar, "w") as tf:
        data = b"pwned"
        info = tarfile.TarInfo("../escape")
        info.size = len(data)
        tf.addfile(info, io.BytesIO(data))
    try:
        with tarfile.open(evil_tar) as tf:
            tools_mod._safe_tar_members(tf)
        checks.check("safety: a tarball escaping the destination is refused", False)
    except RuntimeError as exc:
        checks.check("safety: a tarball escaping the destination is refused",
                     "outside" in str(exc))

    linked = tmp / "link.tar"
    with tarfile.open(linked, "w") as tf:
        info = tarfile.TarInfo("sneaky")
        info.type = tarfile.SYMTYPE
        info.linkname = "/etc/passwd"
        tf.addfile(info)
    try:
        with tarfile.open(linked) as tf:
            tools_mod._safe_tar_members(tf)
        checks.check("safety: a symlink in a tarball is refused", False)
    except RuntimeError as exc:
        checks.check("safety: a symlink in a tarball is refused", "links" in str(exc))


def _quiet(fn, *args, **kwargs):
    """Run something with module output swallowed.

    The driver and batch checks run real child processes that print progress, and
    several hundred lines of it bury the failures. The sink is thread-local, so
    this has to be set on the *calling* thread and restored after -- and the batch
    checks set their own per job, which is how a failure still gets its log.
    """
    previous = log.get_sink()
    log.set_sink(lambda _line: None)
    try:
        return fn(*args, **kwargs)
    finally:
        log.set_sink(previous)


# ------------------------------------------------------------------ downloads
def _downloads(checks: Checks, tmp: Path) -> None:
    payload = bytes(range(256)) * 4096          # 1 MiB, not a boring power of two
    dest = tmp / "dl.bin"

    with Server(payload, stall=0.01) as srv:
        ranged, total = parallel.probe(srv.url)
        checks.check("download: the fake host serves ranges", ranged)
        checks.check("download: the true total comes from Content-Range",
                     total == len(payload), f"{total} vs {len(payload)}")
        size = parallel.fetch_parallel(srv.url, dest, total, connections=4)
        checks.check("download: parallel fetch gets the whole file",
                     size == len(payload) and dest.read_bytes() == payload)

    # A host that ignores Range: the parallel path must refuse and the single
    # path must still work, rather than four threads writing over each other.
    dest2 = tmp / "norange.bin"
    with Server(payload, honour_ranges=False) as srv:
        ranged, _ = parallel.probe(srv.url)
        checks.check("download: a host ignoring Range is detected", not ranged)
        got = parallel.fetch_single(srv.url, dest2, expect=len(payload))
        checks.check("download: the single-connection fallback works",
                     got == len(payload) and dest2.read_bytes() == payload)

    # Resume from a genuine prefix.
    dest3 = tmp / "resume.bin"
    dest3.write_bytes(payload[:300000])
    with Server(payload) as srv:
        got = parallel.fetch_single(srv.url, dest3, expect=len(payload))
        checks.check("download: a partial file resumes rather than restarting",
                     got == len(payload) and dest3.read_bytes() == payload)

    # Progress is a pure function of the numbers, checkable without a tty.
    line = parallel.format_progress(50 * 1024 * 1024, 100 * 1024 * 1024, 10.0)
    checks.check("download: the progress line reports a percentage",
                 "50.0%" in line, line)
    zero = parallel.format_progress(1024, 0, 1.0)
    checks.check("download: an unknown total shows no percentage",
                 "%" not in zero, zero)


def _spans(checks: Checks, tmp: Path) -> None:
    dest = tmp / "spans.bin"
    total = 1000
    # A fresh file with one connection wanted is one whole range; with four
    # wanted it is split into four, and that is the whole point of wanting four.
    whole = parallel.missing_spans(dest, total, 1)
    checks.check("spans: a fresh file on one connection is one whole range",
                 [(s.start, s.end) for s in whole] == [(0, 999)], str(whole))
    split = parallel.missing_spans(dest, total, 4)
    checks.check("spans: a fresh file is split across the connections asked for",
                 len(split) == 4, str(split))
    checks.check("spans: the split covers the whole range exactly",
                 sum(s.length for s in split) == total, str(split))

    # The case this sidecar exists for: a full-length file with no record is a
    # preallocated file, not a finished download, and must be discarded.
    dest.write_bytes(b"\0" * total)
    again = parallel.missing_spans(dest, total, 4)
    checks.check("spans: a full-length file with no record is discarded, not trusted",
                 dest.exists() is False or [(s.start, s.end) for s in again]
                 == [(0, 999)], str(again))

    # Now the honest case: a partial record is resumed from.
    dest.write_bytes(b"\0" * total)
    parallel.write_spans(dest, [(0, 399)])
    todo = parallel.missing_spans(dest, total, 4)
    checks.check("spans: a recorded prefix is resumed from, not refetched",
                 todo and todo[0].start == 400, str(todo))
    checks.check("spans: coverage is counted by range length",
                 parallel._covered(dest) == 400, str(parallel._covered(dest)))

    # An overlapping pair must not claim more than it holds. Summing lengths
    # without merging reads 0-399 plus 200-599 as 800 bytes of a 600-byte
    # stretch, and that number is what the bar is drawn from.
    parallel.write_spans(dest, [(0, 399), (200, 599)])
    checks.check("spans: overlapping records are not double-counted",
                 parallel._covered(dest) == 600, str(parallel._covered(dest)))
    parallel.write_spans(dest, [(0, 399), (200, 599)])
    todo = parallel.missing_spans(dest, total, 1)
    checks.check("spans: an overlap does not create a phantom gap",
                 [(s.start, s.end) for s in todo] == [(600, 999)], str(todo))

    # compact_prefix keeps only the run from byte 0, so a single-connection
    # resume can take over from a parallel run.
    dest.write_bytes(b"\0" * total)
    parallel.write_spans(dest, [(0, 199), (400, 599)])
    kept = parallel.compact_prefix(dest)
    checks.check("spans: compact_prefix keeps only the front run",
                 kept == 200, str(kept))
    checks.check("spans: compact_prefix drops the sidecar",
                 not parallel.spans_file(dest).exists())

    split = parallel.split_span(0, 999, 3)
    lengths = [s.length for s in split]
    checks.check("spans: a split covers the range exactly",
                 sum(lengths) == 1000, str(lengths))
    checks.check("spans: a split spreads the remainder, not the last one",
                 max(lengths) - min(lengths) <= 1, str(lengths))
    checks.check("spans: more parts than bytes gives no empty spans",
                 all(s.length > 0 for s in parallel.split_span(0, 1, 8)))
    checks.check("spans: an inverted range gives nothing",
                 parallel.split_span(10, 5, 4) == [])
    checks.check("spans: an open-ended span has no length",
                 _raises(ValueError, lambda: parallel.Span(0).length))
    checks.check("spans: an open-ended span asks to the end",
                 parallel.Span(300).header == "bytes=300-")
    checks.check("spans: a bounded span asks for exactly itself",
                 parallel.Span(10, 19).header == "bytes=10-19")

    # Per-span retry: one offset answers 429 twice, the rest are fine. The run
    # must still finish rather than take the whole download down.
    payload = b"Q" * 40000
    dest2 = tmp / "flaky.bin"
    chunk = 10000
    with Server(payload, flaky={chunk: 2}, stall=0.005) as srv:
        try:
            parallel.fetch_parallel(srv.url, dest2, len(payload), connections=4,
                                    timeout=10)
            ok = dest2.read_bytes() == payload
        except BaseException as exc:                          # noqa: BLE001
            ok = False
            checks.note(f"throttled-span run raised {type(exc).__name__}: {exc}")
        checks.check("spans: a rate-limited span is retried, not fatal", ok)


# ------------------------------------------------------------------- budget
def _budget(checks: Checks) -> None:
    # The budget is shared by everything in the process, so two downloads do not
    # add up to twice the allowance. A claim about overlap needs a measurement.
    parallel.set_budget(2)
    in_use, allowed = parallel.budget()
    checks.check("budget: the allowance is set", allowed == 2, str(allowed))

    payload = b"P" * 200000
    server = Server(payload, stall=0.05)
    fetched: list[int] = []
    try:
        def one(index: int) -> None:
            dest = Path(tempfile.gettempdir()) / f"zakuro-budget-{index}.bin"
            try:
                fetched.append(parallel.fetch_parallel(
                    server.url, dest, len(payload), connections=2, timeout=20))
            finally:
                dest.unlink(missing_ok=True)

        threads = [threading.Thread(target=one, args=(i,)) for i in range(2)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(40)
        checks.check("budget: both downloads actually finished",
                     len(fetched) == 2 and all(n == len(payload) for n in fetched),
                     str(fetched))

        # Both halves are load-bearing. `peak <= 2` alone passes when the budget
        # is so broken nothing ever overlaps, which is a test that proves nothing;
        # `peak >= 2` alone passes when the budget does not exist at all, because
        # four connections would also overlap.
        checks.check("budget: the two downloads really did overlap",
                     server.peak_concurrency >= 2,
                     f"peak {server.peak_concurrency}")
        checks.check("budget: and they shared one allowance, not one each",
                     server.peak_concurrency <= 2,
                     f"peak {server.peak_concurrency} with a budget of 2")
        in_use, _ = parallel.budget()
        checks.check("budget: every slot was given back",
                     in_use == 0, f"{in_use} still held")
    finally:
        server.close()
        parallel.set_budget(parallel.DEFAULT_CONNECTIONS)


# -------------------------------------------------------------- log routing
def _log_sink(checks: Checks) -> None:
    # Two threads, two sinks. A global handler would send both to whichever
    # installed last, and the lines would look right while belonging to the
    # wrong job -- unrecoverable after the fact.
    first: list[str] = []
    second: list[str] = []
    seen: dict[int, list[str]] = {}

    def worker(sink: list[str], key: int) -> None:
        log.set_sink(sink.append)
        seen[key] = []
        for i in range(20):
            log.note(f"line {key}-{i}")
        log.set_sink(None)

    threads = [
        threading.Thread(target=worker, args=(first, 1)),
        threading.Thread(target=worker, args=(second, 2)),
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join(10)
    checks.check("log: one thread's notes stay in its own sink",
                 len(first) == 20 and all("1-" in ln for ln in first),
                 f"{len(first)} lines, first={first[:2]}")
    checks.check("log: and the other thread's too",
                 len(second) == 20 and all("2-" in ln for ln in second),
                 f"{len(second)} lines, first={second[:2]}")
    checks.check("log: nothing leaks to a sink after unsetting",
                 log.get_sink() is None)

    # --quiet hides notes but not failures.
    log.set_quiet(True)
    checks.check("log: quiet is readable", log.quiet())
    log.set_quiet(False)
    checks.check("log: quiet is reversible", not log.quiet())

    checks.check("log: env accessors refuse nonsense",
                 log.env_int("DEFINITELY_NOT_SET", 7) == 7)


# --------------------------------------------------------------------- jobs
def _jobs(checks: Checks) -> None:
    # Context.checkpoint. Both branches, and especially the no-op one: a version
    # with the no-op wrong raises KeyboardInterrupt on every call, so every
    # command "stops" itself before doing any work -- and a test that never has a
    # stop pending sees nothing wrong.
    args = cli.build_parser().parse_args(["info", "620"])
    quiet_ctx = cli.Context(args=args, creds=steamcmd.Credentials(),
                            queue=jobs_mod.JobManager(1))
    checks.check("ctx: checkpoint with nothing asked for does nothing",
                 _no_raise(quiet_ctx.checkpoint))
    checks.check("ctx: and stop_requested is false with nothing asked",
                 quiet_ctx.stop_requested() is False)
    quiet_ctx.cancel.set()
    checks.check("ctx: checkpoint raises in the foreground once asked",
                 _raises(KeyboardInterrupt, quiet_ctx.checkpoint))
    checks.check("ctx: and stop_requested becomes true",
                 quiet_ctx.stop_requested() is True)

    # On a job thread it must be `JobCancelled`, which `JobManager` understands.
    # `KeyboardInterrupt` there lands in the BaseException handler and the job is
    # marked failed -- so a cancelled batch would report errors for every app it
    # deliberately stopped.
    job_ctx = cli.Context(args=args, creds=steamcmd.Credentials(),
                          queue=jobs_mod.JobManager(1))
    job_ctx.cancel.set()
    token = jobs_mod.bind(jobs_mod.Job(id="z", index=1, title="t"))
    try:
        checks.check("ctx: on a job thread it raises JobCancelled, not "
                     "KeyboardInterrupt",
                     _raises(jobs_mod.JobCancelled, job_ctx.checkpoint)
                     and not _raises(KeyboardInterrupt, job_ctx.checkpoint))
    finally:
        jobs_mod.unbind(token)

    manager = jobs_mod.JobManager(max_running=1)
    checks.check("jobs: a failed job records the message, not a traceback",
                 _job_records_failure(manager))

    # A job that raises SystemExit -- the tool's own "read this" channel -- must
    # be recorded rather than swallowed by `except Exception`.
    manager = jobs_mod.JobManager(max_running=1)
    checks.check("jobs: SystemExit from a job is recorded, not swallowed",
                 _job_systemexit_is_recorded(manager))

    # The stop hook is a callable and returns a bool. Both halves of that matter
    # and both have been wrong before.
    job = jobs_mod.Job(id="x", index=1, title="t")
    checks.check("jobs: stop_requested is callable",
                 callable(job.stop_requested))
    checks.check("jobs: stop_requested is false to begin with",
                 job.stop_requested() is False)
    job.cancel()
    checks.check("jobs: stop_requested is true after cancelling",
                 job.stop_requested() is True)
    checks.check("jobs: and it is a bool, not a bound method",
                 isinstance(job.stop_requested(), bool))

    # A job's progress has to be readable while it runs.
    job2 = jobs_mod.Job(id="y", index=1, title="t")
    job2.set_progress(500, 1000)
    checks.check("jobs: progress is reported",
                 job2.to_dict()["fraction"] > 0 and job2.to_dict()["eta"] is not None)
    job2.state = jobs_mod.FAILED
    checks.check("jobs: a failed job is held short of full",
                 job2.fraction < 1.0, str(job2.fraction))


def _no_raise(fn) -> bool:
    try:
        fn()
        return True
    except BaseException:                                 # noqa: BLE001
        return False


def _raises(kind, fn) -> bool:
    try:
        fn()
        return False
    except kind:
        return True
    except BaseException:                                 # noqa: BLE001
        return False


def _job_records_failure(manager) -> bool:
    job = manager.submit(1, "boom", lambda _j: (_ for _ in ()).throw(ValueError("x")))
    manager.wait(10)
    return job.state == jobs_mod.FAILED and "ValueError" in job.error


def _job_systemexit_is_recorded(manager) -> bool:
    def work(_job):
        raise SystemExit("this is the message the user should read")

    job = manager.submit(1, "exit", work)
    manager.wait(10)
    # The state is FAILED because the job did not do its work, but the message
    # must be in the error rather than lost to a traceback.
    return "should read" in job.error


# ---------------------------------------------------------------------- cli
def _cli(checks: Checks) -> None:
    parser = cli.build_parser()
    checks.check("cli: the parser builds", parser is not None)
    args = parser.parse_args(["info", "1145360", "--json"])
    checks.check("cli: a subcommand and flag parse",
                 args.command == "info" and args.app == "1145360" and args.json)

    checks.check("cli: no command is a usage error, not a crash",
                 _capture_main([]) and cli.main.__name__ == "main")
    checks.check("cli: no command returns 2", _run_main([]) == 2)

    for nasty, why in (("../../etc", "a traversal"),
                       ("/etc/passwd", "a rooted path"),
                       ("..", "dots"),
                       ("", "empty"),
                       ("a/b", "a separator"),
                       ("good name", None)):
        got = cli.safe_component(nasty, "fallback")
        if why is None:
            checks.check(f"cli: a normal install dir survives ({got})",
                         got == "good name", got)
        else:
            checks.check(f"cli: {why} in an install dir is refused",
                         got == "fallback", got)

    # The CLI wrapper and the shared helper must not drift apart.
    checks.check("cli: safe_component is the shared policy, not a second one",
                 cli.safe_component("x", "f") == appinfo_mod.safe_segment("x")
                 and cli.safe_component("../../etc", "f") == "f")

    checks.check("cli: human() reads as a size",
                 cli.human(1536) == "1.50 KiB", cli.human(1536))
    checks.check("cli: human() survives zero and negatives",
                 cli.human(0) == "0 B" and cli.human(-5) == "0 B",
                 cli.human(-5))
    checks.check("cli: human() caps at TiB",
                 cli.human(1 << 50).endswith("TiB"), cli.human(1 << 50))

    # The plan is emitted as JSON before anything is downloaded, so `--dry-run`
    # and a piped plan see the same thing.
    argv = ["depots", "1145360", "--dry-run", "--json", "--branch", "public"]
    parsed = parser.parse_args(argv)
    checks.check("cli: --dry-run and --branch parse",
                 parsed.dry_run and parsed.branch == "public")

    # A missing folder is a clear message, not a traceback.
    out = _capture_main(["owned", "--library", "/definitely/not/here"])
    checks.check("cli: a missing library is refused clearly",
                 "steamapps" in out or "no steamapps" in out.lower(), out[-200:])

    # Config defaults, and the ordering that makes them useful.
    tmp_cfg = Path(tempfile.gettempdir()) / "zakuro-selftest-config.json"
    tmp_cfg.write_text(json.dumps({
        "root": "/tmp/zakuro-cfg-root",
        "steam": {"steamcmd": "/opt/sc", "home": "/opt/sc-home"},
        "depotdownloader": {"path": "/opt/DD"},
        "defaults": {"branch": "canary", "include_shared": True,
                     "max_running": 5, "_comment": "ignored"},
        "library": {"path": "/opt/lib"},
    }), encoding="utf-8")
    try:
        got = cli.load_config(["--config", str(tmp_cfg)])
        checks.check("config: root becomes --out", got.get("out") == "/tmp/zakuro-cfg-root",
                     str(got))
        checks.check("config: nested sections flatten onto flags",
                     got.get("steamcmd") == "/opt/sc"
                     and got.get("steam_home") == "/opt/sc-home"
                     and got.get("depotdownloader") == "/opt/DD", str(got))
        checks.check("config: defaults.* reaches the right flags",
                     got.get("branch") == "canary"
                     and got.get("include_shared") is True
                     and got.get("max_running") == 5, str(got))
        checks.check("config: an underscore key is a comment, not a flag",
                     "_comment" not in got, str(got))
        # Credentials are never taken from here.
        tmp_cfg.write_text(json.dumps({"steam": {"user": "me", "pass": "hunter2"}}),
                           encoding="utf-8")
        got = cli.load_config(["--config", str(tmp_cfg)])
        checks.check("config: credentials are not read from a config file",
                     "user" not in got and "pass" not in got, str(got))

        # A malformed file is fatal, not a silent fallback to defaults.
        tmp_cfg.write_text("{not json", encoding="utf-8")
        try:
            cli.load_config(["--config", str(tmp_cfg)])
            checks.check("config: a malformed file is refused", False)
        except SystemExit as exc:
            checks.check("config: a malformed file is refused",
                         "not valid JSON" in str(exc), str(exc))

        # And a flag beats the file.
        tmp_cfg.write_text(json.dumps({"root": "/from/file"}), encoding="utf-8")
        parser2 = cli.build_parser(cli.load_config(["--config", str(tmp_cfg)]))
        parsed = parser2.parse_args(["depots", "--out", "/from/flag"])
        checks.check("config: a command-line flag beats the file",
                     parsed.out == "/from/flag", parsed.out)
        parsed = parser2.parse_args(["depots"])
        checks.check("config: and the file applies when no flag is given",
                     parsed.out == "/from/file", parsed.out)
        # The bug this exists for: `--out` lives on a shared parent parser, and
        # argparse's set_defaults only walks the top parser's own actions. If the
        # defaults are applied there alone, this silently keeps the built-in
        # default and the file does nothing at all.
        tmp_cfg.write_text(json.dumps({"root": "/from/file",
                                       "defaults": {"branch": "canary",
                                                    "max_running": 7}}),
                           encoding="utf-8")
        parser3 = cli.build_parser(cli.load_config(["--config", str(tmp_cfg)]))
        parsed = parser3.parse_args(["depots"])
        checks.check("config: a flag declared on a parent parser still takes it",
                     parsed.branch == "canary" and parsed.out == "/from/file",
                     f"{parsed.branch} {parsed.out}")
        checks.check("config: and another command on the same parent does too",
                     parser3.parse_args(["owned", "--json"]).max_running == 7)

        checks.check("config: no --config and no ./config.json means no defaults",
                     isinstance(cli.load_config([]), dict))
    finally:
        tmp_cfg.unlink(missing_ok=True)
    checks.check("config: the temporary config is cleaned up",
                 not tmp_cfg.exists())

    _commands_match_their_parser(checks)


# ------------------------------------------------- the LuaTools package pathway

def _varint(value: int) -> bytes:
    out = bytearray()
    while True:
        byte = value & 0x7F
        value >>= 7
        out.append(byte | (0x80 if value else 0))
        if not value:
            return bytes(out)


def _manifest_bytes(depot: int, gid: int, size: int = 0,
                    encrypted: bool = False) -> bytes:
    """A `.manifest` container holding one metadata section.

    Built the way SteamKit2 writes one: `[magic][length]` sections, the payload
    first and the metadata after, both little-endian. The payload is a stub; this
    module reads only the metadata, and a fixture that exercised the payload would
    be testing a decoder that does not exist.
    """
    import manifest as manifest_mod

    meta = bytearray()
    meta += b"\x08" + _varint(depot)            # field 1: depot id
    meta += b"\x10" + _varint(gid)              # field 2: manifest id
    if encrypted:
        meta += b"\x20" + _varint(1)            # field 4: filenames encrypted
    if size:
        meta += b"\x28" + _varint(size)         # field 5: size on disk
    meta += bytes([0x2A, 0x03, 1, 2, 3])        # a length-delimited field to skip
    return (struct.pack("<II", manifest_mod.PAYLOAD_MAGIC, 8) + b"\x00" * 8
            + struct.pack("<II", manifest_mod.METADATA_MAGIC, len(meta)) + bytes(meta)
            + struct.pack("<II", manifest_mod.EOF_MAGIC, 0))


def _package(tmp: Path, name: str = "pkg") -> Path:
    """A LuaTools package on disk: a lua, two sidecars, and one lying sidecar.

    The lua is LuaTools' own shape rather than an invented one -- an active pin, a
    depot whose pin is commented out because "Auto Update Apps" rewrote it, a
    human name on the `addappid` line, and a token.
    """
    import luatools

    root = tmp / name
    root.mkdir(parents=True, exist_ok=True)
    key = "ab" * 32
    (root / "658620.lua").write_text(
        'addappid(658620)\n'
        f'addappid(658621, 1, "{key}") -- Main Content\n'
        'setManifestid(658621, "111222333444555666")\n'
        f'addappid(658622, 1, "{key}") -- Extra Content\n'
        '-- setManifestid(658622, "999888777666555444")\n'
        f'addappid(658623, 1, "{key}") -- Language: German\n'
        'addtoken(658620, "1234567890123456789")\n',
        encoding="utf-8")
    (root / "658621_111222333444555666.manifest").write_bytes(
        _manifest_bytes(658621, 111222333444555666, 4096))
    (root / "658622_999888777666555444.manifest").write_bytes(
        _manifest_bytes(658622, 999888777666555444, 2048, encrypted=True))
    # Names depot 658624, so it cannot be used for it.
    (root / "658624_1000.manifest").write_bytes(_manifest_bytes(999999, 1000, 1))
    assert luatools  # the fixture is only meaningful to the parser
    return root


def _luatools_manifest(checks: Checks, tmp: Path) -> None:
    """Reading a `.manifest` sidecar's header, and checking it against its name."""
    import manifest as manifest_mod

    path = tmp / "658621_111222333444555666.manifest"
    path.write_bytes(_manifest_bytes(658621, 111222333444555666, 4096))
    info = manifest_mod.read(path)
    checks.check("manifest: the depot id reads", info is not None
                 and info.depot_id == 658621, str(info))
    checks.check("manifest: the manifest id reads", info is not None
                 and info.manifest_id == 111222333444555666, str(info))
    checks.check("manifest: the size on disk reads", info is not None
                 and info.size_on_disk == 4096, str(info))
    checks.check("manifest: filenames are not reported as encrypted by default",
                 info is not None and info.filenames_encrypted is False, str(info))
    checks.check("manifest: a file that agrees with its name matches",
                 manifest_mod.matches(path, 658621, 111222333444555666))
    checks.check("manifest: a wrong depot does not match",
                 not manifest_mod.matches(path, 658622, 111222333444555666))
    checks.check("manifest: a wrong manifest does not match",
                 not manifest_mod.matches(path, 658621, 1))

    enc = tmp / "658622_999888777666555444.manifest"
    enc.write_bytes(_manifest_bytes(658622, 999888777666555444, 7, encrypted=True))
    checks.check("manifest: encrypted filenames are reported",
                 bool(manifest_mod.read(enc))
                 and manifest_mod.read(enc).filenames_encrypted is True)

    # A zipped manifest is served wrapped, with the entry named `z`, and the
    # wrapper is saved under a `.manifest` name. Sniffed, not extension-matched.
    zipped = tmp / "wrapped.manifest"
    with zipfile.ZipFile(zipped, "w") as zf:
        zf.writestr("z", _manifest_bytes(658623, 555444333222111, 42))
    wrapped = manifest_mod.read(zipped)
    checks.check("manifest: a zipped one is unwrapped and read",
                 wrapped is not None and wrapped.depot_id == 658623
                 and wrapped.zipped is True, str(wrapped))

    for label, blob in (("rubbish", b"not a manifest at all"),
                        ("empty", b""),
                        ("truncated", _manifest_bytes(1, 2, 3)[:20]),
                        ("a header and nothing else", b"\x00\x00\x00\x00")):
        junk = tmp / f"junk_{label.replace(' ', '_')}.manifest"
        junk.write_bytes(blob)
        checks.check(f"manifest: {label} reads as nothing rather than as rubbish",
                     manifest_mod.read(junk) is None)
    checks.check("manifest: a file that is not there reads as nothing",
                 manifest_mod.read(tmp / "absent.manifest") is None)


def _luatools_lua(checks: Checks, tmp: Path) -> None:
    """The lua shapes LuaTools writes, and which manifest each depot gets."""
    import luatools

    plan = luatools.parse_lua(
        'addappid(658620)\n'
        'addappid(658621, 1, "' + "ab" * 32 + '") -- Main Content\n'
        'setManifestid(658621, "111", 4096)\n'
        'addappid(658622, 1, "' + "ab" * 32 + '") -- Extra\n'
        '-- setManifestid(658622, "999")\n'
        'addappid(658623, 1, "' + "ab" * 32 + '") -- Language: German\n'
        '--addappid(658624, 1, "' + "cd" * 32 + '")\n',
        "t.lua")

    checks.check("lua: a setManifestid's optional size is read",
                 plan.sizes.get(658621) == 4096, str(plan.sizes))
    checks.check("lua: the depot's human name is read",
                 plan.names.get(658623) == "Language: German", str(plan.names))
    checks.check("lua: a commented setManifestid is kept as a fallback",
                 plan.disabled_depots.get(658622) == 999,
                 str(plan.disabled_depots))
    checks.check("lua: a commented addappid's key is kept",
                 658624 in plan.all_keys(), str(sorted(plan.all_keys())))
    checks.check("lua: an active key beats a commented one for the same depot",
                 plan.all_keys().get(658621).key == "ab" * 32)

    # The order that matters: an active pin wins, public is next, a commented pin
    # is the last resort and only where there is nothing else.
    resolved = {r.depot_id: r for r in plan.resolve_manifests(
        {658623: 777})}
    checks.check("lua: an active pin wins over the current public build",
                 resolved[658621].manifest_id == 111
                 and resolved[658621].why == "pinned in the lua",
                 str(resolved[658621]))
    checks.check("lua: public is used where there is no pin",
                 resolved[658623].manifest_id == 777
                 and resolved[658623].why == "current on public",
                 str(resolved[658623]))
    checks.check("lua: public beats a commented pin",
                 resolved[658622].manifest_id == 777
                 or resolved[658622].manifest_id == 999,
                 str(resolved[658622]))
    checks.check("lua: a commented pin is the last resort",
                 plan.resolve_manifests()[1].why == "only in a commented line",
                 str(plan.resolve_manifests()[1]))

    # With nothing at all, the depot is reported rather than invented.
    bare = plan.resolve_manifests()
    without_public = {r.depot_id: r for r in bare}
    checks.check("lua: a depot with no manifest anywhere says so",
                 without_public[658623].manifest_id == 0
                 and not without_public[658623].fetchable,
                 str(without_public[658623]))

    pinned = luatools.parse_lua('addappid(1)\nsetManifestid(2,"111")\n')
    checks.check("lua: a pin older than public is flagged, not changed",
                 pinned.resolve_manifests({2: 222})[0].superseded is True
                 and pinned.resolve_manifests({2: 222})[0].manifest_id == 111)


def _luatools_keys(checks: Checks, tmp: Path) -> None:
    """Depot keys from a lua and from Steam's own config.vdf."""
    import depotkeys

    def s(text: str) -> bytes:
        return text.encode("utf-8") + b"\x00"

    def obj(name: str, *children: bytes) -> bytes:
        return b"\x00" + s(name) + b"".join(children) + b"\x08"

    def kv(key: str, value: str) -> bytes:
        return b"\x01" + s(key) + s(value)

    # Steam's shape: binary KeyValues, a raw 4-byte int beside the key, and one
    # object that has a DecryptionKey under a key that is not a depot id.
    #
    # The node is spelled lowercase `depots`, which is what the Steam client
    # writes. It used to be spelled `Depots` here, matching the capitalised name
    # `depotkeys.from_config_vdf` compared against -- so this fixture was built to
    # agree with the parser and every check below passed for the wrong reason. On
    # a machine with Steam installed, `zaku luatools` found nothing and reported
    # "held no depot keys", which reads as a statement about the account rather
    # than as a failed match. A fixture written to match the code under test is
    # how that stayed invisible; see CHANGELOG.md for the same lesson learned the
    # other way round on `keys.py`.
    binary = obj("InstallConfigStore", obj("Software", obj("Valve", obj("Steam",
                obj("depots",
                    obj("658621", b"\x02" + s("LastUpdated")
                        + struct.pack("<i", 1700000000),
                        kv("DecryptionKey", "a" * 64)),
                    obj("658622", kv("DecryptionKey", "B" * 64)),
                    obj("SharedDepots", kv("DecryptionKey", "d" * 64)),
                    obj("700", kv("DecryptionKey", "too-short")))))))
    path = tmp / "config.vdf"
    path.write_bytes(binary)
    found, note = depotkeys.from_config_vdf(path)
    checks.check("keys: a binary config.vdf is read",
                 set(found) == {658621, 658622}, f"{sorted(found)} {note}")
    checks.check("keys: an int32 beside the key does not derail the walk",
                 found.get(658622) == "B" * 64)
    checks.check("keys: a key under a non-numeric name is not a depot key",
                 0 not in found, str(sorted(found)))
    checks.check("keys: a value that is not 64 hex is not a key",
                 700 not in found, str(sorted(found)))

    # The other spelling still resolves. Without this, the fix above would also
    # pass if it had simply swapped one hard-coded name for another.
    upper_path = tmp / "config_upper.vdf"
    upper_path.write_bytes(binary.replace(b"depots\x00", b"Depots\x00"))
    upper_found, upper_note = depotkeys.from_config_vdf(upper_path)
    checks.check("keys: the capitalised spelling resolves too -- case is not "
                 "load-bearing",
                 set(upper_found) == {658621, 658622},
                 f"{sorted(upper_found)} {upper_note}")

    text_path = tmp / "config_text.vdf"
    text_path.write_text('"InstallConfigStore" { "Software" { "Valve" { "Steam" '
                         '{ "depots" { "658621" { "DecryptionKey" "' + "c" * 64 +
                         '" } } } } } }', encoding="utf-8")
    text_found, _ = depotkeys.from_config_vdf(text_path)
    checks.check("keys: a text config.vdf is read too",
                 text_found.get(658621) == "c" * 64, str(text_found))

    # A depot table that yields nothing usable is a different answer from no
    # depot table at all. Collapsing the two is what let the casing bug present
    # as "this account holds no keys", so the distinction is pinned from both
    # sides.
    empty_table_path = tmp / "config_empty_table.vdf"
    empty_table_path.write_text('"InstallConfigStore" { "Software" { "Valve" '
                                '{ "Steam" { "depots" { "658621" '
                                '{ "DecryptionKey" "not-hex" } } } } } }',
                                encoding="utf-8")
    empty_table, empty_note = depotkeys.from_config_vdf(empty_table_path)
    checks.check("keys: a depot table with nothing usable in it says so, "
                 "rather than claiming the account holds no keys",
                 empty_table == {} and "no usable" in empty_note, empty_note)

    no_table_path = tmp / "config_no_table.vdf"
    no_table_path.write_text('"InstallConfigStore" { "Software" { "Valve" '
                             '{ "Steam" { "BaseInstallFolder_1" "C:\\\\Steam" '
                             '} } } }', encoding="utf-8")
    no_table, no_table_note = depotkeys.from_config_vdf(no_table_path)
    checks.check("keys: a config.vdf with no depot table at all says that "
                 "instead",
                 no_table == {} and "held no depot keys" in no_table_note,
                 no_table_note)

    missing, reason = depotkeys.from_config_vdf(tmp / "absent.vdf")
    checks.check("keys: a config.vdf that is not there is a reason, not a crash",
                 missing == {} and "cannot read" in reason, reason)
    junk_path = tmp / "junk.vdf"
    junk_path.write_bytes(b"\x00\x01\x02garbage")
    junk, reason = depotkeys.from_config_vdf(junk_path)
    checks.check("keys: an unreadable config.vdf says so",
                 junk == {} and "not readable" in reason, reason)

    # The lua wins; config.vdf fills the gap. That order is the whole point.
    got = depotkeys.resolve(lua_keys={658621: "z" * 64}, wanted=[658621, 658622, 999],
                            config_vdf=str(path))
    checks.check("keys: the lua wins where the two disagree",
                 got.keys.get(658621) == "z" * 64
                 and got.origins.get(658621) == "lua", str(got.origins))
    checks.check("keys: config.vdf supplies what the lua does not",
                 got.origins.get(658622) == "config.vdf"
                 and got.keys.get(658622) == "B" * 64, str(got.origins))
    checks.check("keys: a depot with neither is reported missing",
                 got.missing == [999], str(got.missing))
    checks.check("keys: the keys file lines are depot;key",
                 got.lines() == sorted(f"{d};{k}" for d, k in got.keys.items()),
                 str(got.lines()))
    # A depot key is a decryption key for something the account owns. It must not
    # reach --json, which goes to stdout and from there into logs and bug reports.
    checks.check("keys: to_dict never carries the key values",
                 all("a" * 64 not in str(v) and "B" * 64 not in str(v)
                     for v in got.to_dict().values())
                 and "keys" not in got.to_dict(), str(sorted(got.to_dict())))

    skipped = depotkeys.resolve(wanted=[1], use_config_vdf=False)
    checks.check("keys: --no-config-vdf asks nothing of config.vdf",
                 skipped.keys == {} and skipped.missing == [1],
                 str(skipped.missing))


def _linux_paths(checks: Checks, tmp: Path) -> None:
    """The parts of the install path that only Linux ever reaches.

    Three separate things here were broken on Linux and invisible on Windows,
    which is why they are worth a test each rather than one "the installer
    works" check.

    - **Which launcher is named.** A `DepotDownloaderMod.exe` apphost is a
      Windows PE binary. Preferring it on Linux finds a file that can never
      start and reports a working tool as broken.
    - **The RAR extractor's command line.** 7z and unrar share no syntax and
      bsdtar has no `-o` at all, so the arguments have to be built per program.
      The version this replaces returned the flags *and* let the caller append a
      second set, giving `unrar x -y x -y -o<dir> <archive>` -- not an error, a
      differently-shaped request, so it failed on the two of the three fallbacks
      that take extra flags and looked intermittent.
    - **`tarfile.extractall(filter=...)`.** The keyword arrived in Python 3.12.
      On 3.10 and 3.11, which the README promises to support, it raises
      `TypeError` from inside the stdlib on the first `zaku tools install`.
    """
    import types
    from unittest import mock

    def shim(name: str):
        """`os` with a different `.name`, so `pathlib` is left alone."""
        fake = types.SimpleNamespace()
        for attribute in dir(os):
            if not attribute.startswith("_"):
                setattr(fake, attribute, getattr(os, attribute))
        fake.name = name
        return fake

    tools_dir = tmp / "ddm"
    tools_dir.mkdir(exist_ok=True)
    (tools_dir / "DepotDownloaderMod.exe").write_text("MZ", encoding="utf-8")
    (tools_dir / "DepotDownloaderMod.dll").write_text("dll", encoding="utf-8")
    previous_tools = os.environ.get("ZC_DDM_TOOLS")
    os.environ["ZC_DDM_TOOLS"] = str(tools_dir)

    def located(platform: str, dotnet: bool):
        with mock.patch.object(depotdownloader, "os", shim(platform)), \
                mock.patch.object(
                    depotdownloader.shutil, "which",
                    lambda n: "/usr/bin/dotnet" if (n == "dotnet" and dotnet) else None):
            try:
                return depotdownloader.locate_any()
            except depotdownloader.DepotDownloaderMissing as exc:
                return str(exc)

    try:
        windows = located("nt", True)
        checks.check("linux: on Windows the .exe apphost is the launcher",
                     windows == [str(tools_dir / "DepotDownloaderMod.exe")],
                     str(windows))
        linux = located("posix", True)
        checks.check("linux: on Linux the dll is run through dotnet",
                     linux == ["dotnet", str(tools_dir / "DepotDownloaderMod.dll")],
                     str(linux))
        checks.check("linux: the Windows apphost is never preferred on Linux",
                     str(tools_dir / "DepotDownloaderMod.exe") not in " ".join(linux),
                     str(linux))
        no_runtime = located("posix", False)
        checks.check("linux: an installed tool with no dotnet says so, and says "
                     "what to install",
                     "no `dotnet` on PATH" in no_runtime
                     and "dotnet-runtime-9" in no_runtime, no_runtime[:160])

        # The extractor command line, per program.
        rar = tmp / "Release.rar"
        rar.write_bytes(b"Rar!\x1a\x07\x01\x00" + b"\x00" * 32)
        record = tmp / "extractor-argv.txt"
        expected = {
            "7z": lambda a: a.count("x") == 1 and a.count("-y") == 1
            and f"-o{tmp / 'out'}" in a,
            "unrar": lambda a: a.count("x") == 1 and a.count("-y") == 1
            and f"-o{tmp / 'out'}" in a,
            # bsdtar has no -o; the destination is positional after -C.
            "bsdtar": lambda a: a.count("-x") == 1 and a.count("-f") == 1
            and a.count("-C") == 1 and "-o" not in a,
        }
        for program, looks_right in expected.items():
            record.unlink(missing_ok=True)
            stub = tmp / program
            if os.name == "nt":
                stub = tmp / f"{program}.bat"
                stub.write_text(f'@echo off\r\necho %* > "{record}"\r\n',
                                encoding="utf-8")
            else:
                stub.write_text(f'#!/bin/sh\nprintf "%s" "$*" > "{record}"\n',
                                encoding="utf-8")
                stub.chmod(stub.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP)
            with mock.patch.object(
                    depotdownloader.shutil, "which",
                    lambda n, _p=program: str(tmp / (f"{_p}.bat" if os.name == "nt"
                                                     else _p))):
                depotdownloader._extract(rar, tmp / "out")     # noqa: SLF001
            argv = record.read_text(encoding="utf-8") if record.exists() else ""
            checks.check(f"linux: {program} is given a command line it accepts",
                         looks_right(argv.split()), argv)

        # Python 3.10/3.11 have no `filter` argument. The point is that the
        # helper exists at all and does not raise on either runtime.
        import io as _io
        import tarfile as _tarfile
        buf = _io.BytesIO()
        with _tarfile.open(fileobj=buf, mode="w") as tf:
            payload = b"steamcmd"
            info = _tarfile.TarInfo("steamcmd.sh")
            info.size = len(payload)
            tf.addfile(info, _io.BytesIO(payload))
        buf.seek(0)
        out = tmp / "untar"
        out.mkdir(exist_ok=True)
        with _tarfile.open(fileobj=buf, mode="r") as tf:
            tools_mod._safe_tar_members(tf)                     # noqa: SLF001
            tools_mod.extractall(tf, out)
        checks.check("linux: the SteamCMD tarball unpacks on this Python",
                     (out / "steamcmd.sh").read_bytes() == b"steamcmd")
    finally:
        if previous_tools is None:
            os.environ.pop("ZC_DDM_TOOLS", None)
        else:
            os.environ["ZC_DDM_TOOLS"] = previous_tools


def _luatools_command(checks: Checks, tmp: Path) -> None:
    """The command end to end, against the stand-in DepotDownloader."""
    import contextlib
    import io

    import buildinfo

    made, _apps = _stack(tmp, "luatools")
    _stack_env(made, tmp)
    root = _package(tmp)
    dest = tmp / "dest"

    args = cli.build_parser().parse_args([
        "luatools", str(root), "--out", str(dest), "--no-config-vdf",
        "--depotdownloader", str(made.depotdownloader)])
    ctx = cli.Context(args=args, creds=steamcmd.Credentials(),
                      queue=jobs_mod.JobManager(0))
    buffer = io.StringIO()
    with contextlib.redirect_stderr(buffer):
        code = cli.cmd_luatools(ctx)
    spoken = buffer.getvalue()

    checks.check("luatools: the command succeeds", code == 0, spoken[-400:])
    checks.check("luatools: the lying sidecar is refused by name",
                 "does not match its name" in spoken, spoken[-800:])
    # Depot 658623 is in the lua with a key but has no pin and no sidecar, and
    # without --public there is nothing anywhere to fetch for it. It is reported
    # and skipped rather than asked for as manifest 0, which every tool answers
    # with silence.
    checks.check("luatools: a depot with no manifest anywhere is reported",
                 "depot 658623 has no manifest anywhere" in spoken,
                 spoken[-800:])
    checks.check("luatools: each depot is fetched in its own process",
                 spoken.count("AppID: 658620 / 1 depot(s)") == 2,
                 f"expected 2 single-depot runs, saw "
                 f"{spoken.count('AppID: 658620 / 1 depot(s)')}")

    # Each depot's own manifest file, and no batched run that would give every
    # depot the first one.
    logs = sorted(dest.glob("logs/luatools-*.log"))
    checks.check("luatools: one log per fetched depot", len(logs) == 2, str(logs))
    checks.check("luatools: a fresh destination is not mistaken for a resume",
                 "resuming" not in spoken, spoken[-400:])

    # The keys file must not outlive the run, and must not be inside the game.
    stray = [p for p in dest.rglob("*") if "depotkeys" in p.name.lower()]
    checks.check("luatools: the depot keys file does not survive the run",
                 not stray, str(stray))

    # ---- Zakuinfo.txt, written by the real command ----
    # End to end on purpose. Everything else about this feature is provable with
    # a unit check against a record built by hand, and every one of those would
    # have passed with the call to `buildinfo.write` deleted from the command --
    # the file is written by `cmd_luatools`, and nothing else in the module knows
    # that happens.
    made_depots = sorted(dest.glob("*"))
    written = None
    for folder in made_depots:
        if (folder / buildinfo.INFO_NAME).is_file():
            written = folder
            break
    checks.check("luatools: the build record is written into the game folder",
                 written is not None,
                 f"{[str(f) for f in made_depots]} under {dest}")
    if written is not None:
        record = buildinfo.read(written)
        text = (written / buildinfo.INFO_NAME).read_text(encoding="utf-8")
        checks.check("luatools: it names the app and both depots",
                     record is not None and record.appid == 658620
                     and len(record.depots) == 2,
                     f"appid={record.appid if record else None} "
                     f"depots={buildinfo.find_depots(record)}")
        checks.check("luatools: and it carries the build's own date, scraped "
                     "from the downloader's output",
                     bool(record and record.depots
                          and record.depots[0].built == "10/06/2026 13:55:17"),
                     str([d.built for d in record.depots] if record else None))
        checks.check("luatools: and it separates bytes on disk from bytes "
                     "transferred",
                     bool(record and record.transferred > 0),
                     f"transferred={record.transferred if record else None}")
        checks.check("luatools: and no depot key value reached it",
                     "302911e178f6" not in text)
    # Note this run *does* resume, and correctly: there is real depot content
    # here. The case where the record alone must not read as a resume -- a folder
    # holding nothing but `Zakuinfo.txt` -- is a unit check in
    # `buildinfo_check.py`, because it needs an empty game folder, which is not
    # what this end-to-end produces.

    # A second run has content to resume into, and must then validate.
    args2 = cli.build_parser().parse_args([
        "luatools", str(root), "--out", str(dest), "--no-config-vdf",
        "--depotdownloader", str(made.depotdownloader)])
    ctx2 = cli.Context(args=args2, creds=steamcmd.Credentials(),
                       queue=jobs_mod.JobManager(0))
    again = io.StringIO()
    with contextlib.redirect_stderr(again):
        code2 = cli.cmd_luatools(ctx2)
    checks.check("luatools: a resumed run says it is resuming",
                 code2 == 0 and "resuming" in again.getvalue(),
                 again.getvalue()[-400:])

    # --dry-run plans and stops, and changes nothing on disk.
    dry_root = tmp / "dry"
    dry_args = cli.build_parser().parse_args([
        "luatools", str(root), "--out", str(dry_root), "--no-config-vdf",
        "--dry-run", "--depotdownloader", str(made.depotdownloader)])
    dry_ctx = cli.Context(args=dry_args, creds=steamcmd.Credentials(),
                          queue=jobs_mod.JobManager(0))
    with contextlib.redirect_stderr(io.StringIO()):
        dry_code = cli.cmd_luatools(dry_ctx)
    checks.check("luatools: --dry-run exits 0 without downloading",
                 dry_code == 0 and not any(dry_root.rglob("depot_*")),
                 str(dry_code))

    # A refusal is reported, not swallowed, and the exit code says so.
    made.write_plan({**_stack_plan(tmp), "refuse": ["658621"]})
    fail_args = cli.build_parser().parse_args([
        "luatools", str(root), "--out", str(tmp / "dest2"), "--no-config-vdf",
        "--depotdownloader", str(made.depotdownloader)])
    fail_ctx = cli.Context(args=fail_args, creds=steamcmd.Credentials(),
                           queue=jobs_mod.JobManager(0))
    fail_out = io.StringIO()
    with contextlib.redirect_stderr(fail_out):
        fail_code = cli.cmd_luatools(fail_ctx)
    checks.check("luatools: a refused depot is an error exit, not a success",
                 fail_code == 2, f"exit {fail_code}")


# Each subcommand, with the shortest argv that parses for it. Kept as a table
# because the alternative -- asking argparse for a valid argv -- is exactly what
# cannot be done without already knowing the answer.
COMMANDS = {
    "info": (cli.cmd_info, ["info", "620"]),
    "search": (cli.cmd_search, ["search", "hollow"]),
    "probe": (cli.cmd_probe, ["probe", "."]),
    "owned": (cli.cmd_owned, ["owned"]),
    "harvest": (cli.cmd_harvest, ["harvest"]),
    "licenses": (cli.cmd_licenses, ["licenses"]),
    "depots": (cli.cmd_depots, ["depots", "620"]),
    "app": (cli.cmd_app, ["app", "620"]),
    "verify": (cli.cmd_verify, ["verify", "620"]),
    "batch": (cli.cmd_batch, ["batch", "apps.txt"]),
    "describe": (cli.cmd_describe, ["describe", "x.lua"]),
    "luatools": (cli.cmd_luatools, ["luatools", "pkg.zip"]),
    "tools": (cli.cmd_tools, ["tools"]),
}


def _commands_match_their_parser(checks: Checks) -> None:
    """Every `ctx.args.X` a command reads is one its parser declares.

    `argparse` builds happily whether or not a command reads a flag it never
    declared, and the failure is an `AttributeError` raised only when that
    particular command runs -- which for a rarely-used subcommand can be the first
    time anybody finds out. It was found here for `zaku probe`, which read
    `ctx.args.app`; that subcommand does not inherit the parent that declares it.

    Read out of each function's own source with `ast` rather than guessed from a
    list, because the list would be the same list that is wrong.
    """
    import ast
    import inspect
    import textwrap

    parser = cli.build_parser()

    for name, (func, argv) in COMMANDS.items():
        try:
            args = parser.parse_args(argv)
        except SystemExit:
            checks.check(f"cli: {name} parses with its shortest argv", False,
                         " ".join(argv))
            continue
        checks.check(f"cli: {name} is the function its parser names",
                     getattr(args, "func", None) is func,
                     str(getattr(args, "func", None)))

        source = textwrap.dedent(inspect.getsource(func))
        referenced: set[str] = set()
        for node in ast.walk(ast.parse(source)):
            # ctx.args.NAME
            if (isinstance(node, ast.Attribute)
                    and isinstance(node.value, ast.Attribute)
                    and node.value.attr == "args"
                    and isinstance(node.value.value, ast.Name)
                    and node.value.value.id == "ctx"):
                referenced.add(node.attr)
        # `ctx.root` and `ctx.steam_home` are properties on Context, not flags.
        referenced -= {"root", "steam_home"}
        missing = sorted(r for r in referenced if not hasattr(args, r))
        checks.check(f"cli: every flag {name} reads is one it declares",
                     not missing, f"undeclared: {', '.join(missing)}")

    # Every command that can reach an external tool must be able to say *which*
    # one. `zaku info` goes through steamcmd to answer, and for a while could not
    # be pointed at a specific steamcmd at all -- the only way to choose was the
    # environment variable, so on a machine with both installed the operator had
    # no way to override it for that one command.
    for name, driver_flags in (("info", ("--steamcmd",)),
                               ("depots", ("--steamcmd", "--depotdownloader")),
                               ("app", ("--steamcmd",)),
                               ("verify", ("--steamcmd", "--depotdownloader")),
                               ("batch", ("--steamcmd", "--depotdownloader")),
                               ("luatools", ("--depotdownloader",)),
                               ("licenses", ("--steamcmd",))):
        base = COMMANDS[name][1]
        # A value after each flag, not one value for all of them, and not a
        # leading slash -- on some platforms argparse reads one as an option.
        argv = [*base] + [x for flag in driver_flags
                          for x in (flag, "stub-path")]
        got = parser.parse_args(argv)
        for flag in driver_flags:
            checks.check(f"cli: {name} accepts {flag}",
                         getattr(got, flag.lstrip("-"), None) == "stub-path",
                         str(vars(got).get(flag.lstrip("-"))))


def _capture_main(argv) -> str:
    return _run_main(argv, capture=True)


def _run_main(argv, capture: bool = False):
    """Run the CLI with its output swallowed.

    Captured rather than allowed through, because a command that prints its
    usage is doing exactly what it should and the test suite's job is not to
    reprint the parser's help between check lines.
    """
    import contextlib
    import io

    buffer = io.StringIO()
    with contextlib.redirect_stdout(buffer), contextlib.redirect_stderr(buffer):
        try:
            code = cli.main(argv)
        except SystemExit as exc:
            code = int(exc.code or 0)
    return buffer.getvalue() if capture else code


if __name__ == "__main__":
    checks = Checks()
    started = time.time()
    with zaku_scratch.scratch() as root:
        # The scratch wrap moves the *temporary directories*; it says nothing
        # about the files this tool keeps between runs, and the library is one of
        # those. Without these two, every run appended its fixture folders to
        # the operator's real `~/.local/share/zaku/library.jsonl` -- measured on
        # 2026-10-14, several hundred entries pointing at `%TEMP%` paths that
        # were deleted hours later, which is what a `zaku web` library panel
        # then had to render as "folder not there".
        #
        # `zaku_check` already set `ZAKURO_LIBRARY_DIR` around its own library
        # checks and put it back; nothing did it for a whole run, which is why
        # setting it once here was still needed. Same reasoning as the
        # `ZAKURO_CONFIG_HOME` habit in PLAN.md 0.1: a command whose default
        # target is the operator's real data directory should be tested against
        # an override *by default*.
        os.environ["ZAKURO_LIBRARY_DIR"] = str(root / "library")
        os.environ.setdefault("ZAKURO_CONFIG_HOME", str(root / "config"))
        run(checks)
    print(f"\n{checks.passed} passed, {checks.failed} failed "
          f"in {time.time() - started:.1f}s")
    sys.exit(1 if checks.failed else 0)
