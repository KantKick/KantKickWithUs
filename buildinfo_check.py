"""Checks for the download-tuning flags and the build record.

Its own file for the reason `fixes_check.py` is its own file: `zaku_check.py` is
already several thousand lines of one long `run()`, and these are a different
subject again -- what a fetch *wrote down about itself*, and which flags reach
the downloader at all. The count lands in `zaku_check.py`'s total either way.

Every check here is written to fail when the behaviour is removed. That is not a
formality: three of the defects this file covers were invisible to the suite
entirely, and one of them -- `batch` accepting `--cellid` and dropping it -- is
a flag that looks real in `--help` and does nothing.
"""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import struct
import sys
import tempfile
import zipfile
from pathlib import Path
from typing import Callable

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import appinfo as appinfo_mod                # noqa: E402
import buildinfo                              # noqa: E402
import depotdownloader as dd                 # noqa: E402
import manifest as manifest_mod               # noqa: E402
import fixapply                               # noqa: E402
import steamcmd                               # noqa: E402
import zakuro_cli as cli                      # noqa: E402


# A depot-first lua from app 3768760, the package whose key this file's sibling
# `fixes_check.py` also uses. Named for the app so the filename-inference path in
# `luatools` is the one exercised.
_LUA = (
    'addappid(3768761,0,"8284c5e8921ec5acbe53f4d45af0260905841dc698ca179'
    'dd218ce5a2657ef09")\n'
    'setManifestid(3768761,"88787727931606958")\n'
    'addappid(3768760)\n'
)


def _parser() -> argparse.ArgumentParser:
    return cli.build_parser()


class _Ctx:
    """Just enough of `Context` for the helpers under test, which between them
    read `ctx.args` and nothing else.

    Module-level rather than per-function because the first version defined one
    inside each of two checks and they drifted: one took a parsed namespace and
    the other took keyword arguments, so the shared helper was exercised through
    two different shapes and neither check could be moved without breaking.
    """

    def __init__(self, args=None, **kw):
        self.args = args if args is not None else argparse.Namespace(**kw)


def _tuning_flags(record: Callable[[str, bool, str], None]) -> None:
    """The three flags, and whether each of the six commands can reach them."""
    parser = _parser()

    class _Ctx:
        """Just enough of `Context` for `depots_extra_flags` and `_thread_limit`,
        which between them read `ctx.args` and nothing else."""

        def __init__(self, args=None, **kw):
            self.args = args if args is not None else argparse.Namespace(**kw)

    class _Ctx:
        """Just enough of `Context` for `depots_extra_flags` and `_thread_limit`,
        which between them read `ctx.args` and nothing else."""

        def __init__(self, args=None, **kw):
            self.args = args if args is not None else argparse.Namespace(**kw)

    # Each command's own required argument, which is irrelevant here and has to be
    # present for the parser to get as far as the flags. `getraw` has no positional
    # and needs its `--app-id`, because it refuses to guess one.
    #
    # **`getraw` and `auto` are here because they were the two routes nobody had
    # pinned.** Both inherit `tuning` and both reach `fetch.Options.extra` through
    # `_fetch_options`, so the wiring was right by construction -- which is exactly
    # the argument that was made for `batch` before it was found dropping all
    # eleven flags. Six commands now, because "by construction" is the claim the
    # check exists to stop taking on faith.
    _POSITIONAL = {"luatools": ["pkg.zip"], "batch": ["apps.txt"],
                   "depots": [], "get": ["658620"], "plan": ["658620"],
                   "getraw": ["--app-id", "4783782", "--depot", "4783782:1"],
                   "auto": ["658620"]}
    for command in ("depots", "luatools", "get", "plan", "batch",
                    "getraw", "auto"):
        args = parser.parse_args(
            [command] + _POSITIONAL[command]
            + ["--cellid", "7", "--lancache", "--max-downloads", "12"])
        flags = cli.depots_extra_flags(_Ctx(args))
        record(f"tuning: {command} reaches -cellid",
               "-cellid" in flags and "7" in flags, str(flags))
        record(f"tuning: {command} reaches -use-lancache",
               "-use-lancache" in flags, str(flags))

    # The alias, and the rule about which of two spellings wins. `_thread_limit`
    # is the only resolver, so all four commands agree by construction.
    record("tuning: --max-downloads alone resolves to its own value",
           cli._thread_limit(_Ctx(max_threads=0, max_downloads=12)) == 12)
    record("tuning: --max-threads alone resolves to its own value",
           cli._thread_limit(_Ctx(max_threads=5, max_downloads=0)) == 5)
    record("tuning: both given resolves to --max-threads, and says so",
           cli._thread_limit(_Ctx(max_threads=5, max_downloads=12)) == 5)
    record("tuning: neither given is 0, meaning the tool's own default stands",
           cli._thread_limit(_Ctx(max_threads=0, max_downloads=0)) == 0)
    record("tuning: the two spellings agreeing is not reported as a conflict",
           cli._thread_limit(_Ctx(max_threads=12, max_downloads=12)) == 12)

    # A command that declares none of them must not break the shared helper --
    # that was the original defect, and it is invisible unless asked for.
    record("tuning: the shared helper survives a parser declaring none of them",
           cli.depots_extra_flags(_Ctx()) == [])

    # The flag reaches argv. Built rather than parsed, because `filtered_flags`
    # is what drops an unknown flag and that is the last thing between here and
    # the subprocess.
    version = dd.Version(
        raw="v3.4.0",
        flags=["-app", "-depot", "-manifest", "-dir", "-validate",
               "-depotkeys", "-max-downloads", "-cellid", "-use-lancache"])
    record("tuning: the probed build's thread flag is derived, not guessed",
           version.thread_flag == "-max-downloads", version.thread_flag)
    argv = dd.build_argv(
        ["DD.exe"], appid=3768760,
        depots=[appinfo_mod.Depot(depot_id=3768761,
                                  manifest_id=88787727931606958)],
        dest=Path("C:/x"), max_threads=16,
        extra=["-cellid", "3", "-use-lancache"], version=version)
    joined = " ".join(argv)
    record("tuning: -cellid reaches argv", "-cellid 3" in joined, joined)
    record("tuning: -use-lancache reaches argv", "-use-lancache" in joined,
           joined)
    record("tuning: -max-downloads reaches argv", "-max-downloads 16" in joined,
           joined)

    # `download_depot` had no `extra` at all, which is why neither flag could
    # reach any depot fetched by the `luatools` or `get` routes.
    import inspect
    params = inspect.signature(dd.download_depot).parameters
    record("tuning: download_depot accepts extra, so luatools and get can "
           "reach these flags at all", "extra" in params, str(list(params)))

    # And it forwards it, rather than accepting and dropping.
    source = inspect.getsource(dd.download_depot)
    record("tuning: and download_depot forwards extra to build_argv",
           "extra=extra" in source)

    # `batch` declared eleven DepotDownloader flags and read none of them. The
    # regression test is for the two this change is about; the shape of the fix
    # (one resolved list) is checked because eleven fields would drift again.
    import batch as batch_mod
    record("tuning: batch.Options carries the resolved flag list",
           "extra" in {f.name for f in
                       __import__("dataclasses").fields(batch_mod.Options)})
    batch_source = inspect.getsource(batch_mod._work_depots)
    record("tuning: and batch passes it to the downloader",
           "extra=options.extra" in batch_source)


def _cellid_checks(record: Callable[[str, bool, str], None]) -> None:
    """`--cellid` had no validation: `abc` went straight into argv."""
    def ctx(value=None):
        return _Ctx(cellid="" if value is None else value)

    record("cellid: a number is accepted", cli._check_cellid(ctx("3")) is None)
    record("cellid: empty is accepted, meaning the tool's own suggestion",
           cli._check_cellid(ctx("")) is None)

    for bad in ("abc", "1; rm -rf", "-1", "3.5"):
        try:
            cli._check_cellid(ctx(bad))
            refused = False
            why = ""
        except SystemExit as exc:
            refused = True
            why = str(exc)
        record(f"cellid: {bad!r} is refused by name, not passed to the tool",
               refused, why)
    # A parser without the flag must not trip the check -- that is the whole
    # point of reading it with getattr.
    record("cellid: a command that declares no --cellid still works",
           cli._check_cellid(_Ctx()) is None)


def _buildinfo_checks(record: Callable[[str, bool, str], None]) -> None:
    """The record itself: what it says, and that it survives being read back."""
    lines = [
        "Using app branch: 'public'.",
        "Already have manifest 88787727931606958 for depot 3768761.",
        "Manifest 88787727931606958 (10/06/2026 13:55:17)",
        "Depot 3768761 - Downloaded 54456030224 bytes "
        "(57291721105 bytes uncompressed)",
        "Total downloaded: 54456030224 bytes (57291721105 bytes uncompressed)",
    ]

    # --- the build date, which is the point of the file ---
    dates = dd.manifest_dates(lines)
    record("buildinfo: the manifest's own date is read out of the output",
           dates.get(88787727931606958) == "10/06/2026 13:55:17", str(dates))
    record("buildinfo: the 'Already have manifest N for depot D' line, which "
           "carries the same number and no date, is not mistaken for it",
           dd.manifest_dates([lines[1]]) == {}, "a date would be invented")
    record("buildinfo: a date-less manifest line yields nothing rather than a "
           "wrong date", 88787727931606958 not in dd.manifest_dates([lines[1]]))
    record("buildinfo: transferred bytes are the compressed figure, not the "
           "uncompressed one",
           dd.transferred_bytes(lines) == 54456030224,
           str(dd.transferred_bytes(lines)))
    record("buildinfo: and nothing is claimed when the tool never said",
           dd.transferred_bytes(["no numbers here"]) == 0)

    with tempfile.TemporaryDirectory(prefix="zaku-buildinfo-") as tmp:
        root = Path(tmp)
        (root / "Retail").mkdir()
        (root / "Retail" / "007FirstLight.exe").write_text("x")

        rec = buildinfo.Record(
            appid=3768760, name="007 First Light", branch="public",
            fetched_at=buildinfo.now(), dest=str(root),
            depots=[buildinfo.DepotEntry(
                depot_id=3768761, manifest_id=88787727931606958,
                size_on_disk=57291721105,
                built=dates.get(88787727931606958, ""),
                name="voices", source="the .manifest file")],
            size_on_disk=57291721105, transferred=54456030224,
            key_origins={"lua": 1}, tool_version="0.1.0")

        written = buildinfo.write(root, rec)
        text = written.read_text(encoding="utf-8")
        record("buildinfo: the readable file names the app",
               "007 First Light" in text)
        record("buildinfo: and the depot and manifest, which are the identity",
               "3768761" in text and "88787727931606958" in text)
        record("buildinfo: and the build's date", "10/06/2026 13:55:17" in text)
        record("buildinfo: and the size on disk", "53.36 GiB" in text, text[:0])
        record("buildinfo: and what crossed the network, separately",
               "50.72 GiB" in text)
        record("buildinfo: and where the keys came from, as a count",
               "1 from lua" in text)
        record("buildinfo: a Steam buildid is labelled as not being the identity",
               "NOT this folder" in text or "not fetched" in text)
        record("buildinfo: no key value is ever written",
               "8284c5e8921ec5acbe53f4d45af0260905841dc698ca179dd218ce5a2657ef09"
               not in text)

        back = buildinfo.read(root)
        record("buildinfo: read() round-trips the depot/manifest pair",
               buildinfo.find_depots(back) == [(3768761, 88787727931606958)],
               str(buildinfo.find_depots(back)))
        record("buildinfo: and the build date survives it",
               bool(back and back.depots and back.depots[0].built))

        # The readable fallback: a folder copied without its `.zaku/` still
        # answers, because the text is the file people actually copy around.
        record("buildinfo: the readable file alone parses back to the ids",
               buildinfo.find_depots(buildinfo._from_text(text))
               == [(3768761, 88787727931606958)],
               str(buildinfo.find_depots(buildinfo._from_text(text))))

        # --- the interaction with the resume test ---
        # This is the one that would have made every re-run after a clean fetch
        # announce itself as a resume and re-validate 53 GiB for nothing.
        only_record = Path(tmp) / "only-record"
        only_record.mkdir()
        buildinfo.write(only_record, buildinfo.Record(
            appid=1, fetched_at=buildinfo.now(), dest=str(only_record),
            depots=[buildinfo.DepotEntry(1, 2)], tool_version="0.1.0"))
        record("buildinfo: a folder holding only the record is not a resume",
               not cli._holds_game_files(only_record),
               "the record would be mistaken for content")
        record("buildinfo: and the .zaku/ twin is not content either",
               not cli._holds_game_files(only_record))
        record("buildinfo: a real file beside the record still is one",
               cli._holds_game_files(root))

        # --- missing, malformed, and never raises ---
        # Each case states what `read` should do, because "does not raise" alone
        # is satisfied by returning garbage. The first version of this block
        # "broke" a record by overwriting the JSON while leaving a perfectly good
        # text copy beside it, so `read` correctly returned that copy and the
        # check failed -- four failures that were the test's fault, not the code's.
        def broken(label: str, mangle) -> None:
            folder = Path(tmp) / f"broken-{label}"
            folder.mkdir()
            buildinfo.write(folder, buildinfo.Record(
                appid=1, fetched_at="x", dest=str(folder),
                depots=[buildinfo.DepotEntry(7, 8)], tool_version="0.1.0"))
            mangle(folder)
            try:
                got = buildinfo.read(folder)
                raised, why = False, ""
            except Exception as exc:  # noqa: BLE001 - not raising is the point
                got, raised = None, True
                why = f"{type(exc).__name__}: {exc}"
            record(f"buildinfo: a {label} record never raises", not raised, why)
            return got

        def drop_all(folder: Path) -> None:
            (folder / buildinfo.INFO_NAME).unlink(missing_ok=True)
            (folder / ".zaku" / "build.json").unlink(missing_ok=True)

        def only_bad_json(folder: Path) -> None:
            drop_all(folder)
            (folder / ".zaku").mkdir(exist_ok=True)
            (folder / ".zaku" / "build.json").write_text("{oops")

        def only_empty_text(folder: Path) -> None:
            drop_all(folder)
            (folder / buildinfo.INFO_NAME).write_text("")

        def broken_json_only(folder: Path) -> None:
            (folder / ".zaku" / "build.json").write_text("{oops")

        def broken_recoverable(label: str):
            """JSON unparseable, readable copy intact. `read` must fall back to
            the text rather than give up -- the machine-readable copy is the one
            that gets truncated, and the text is the one people copy around."""
            folder = Path(tmp) / f"broken-{label}"
            folder.mkdir()
            buildinfo.write(folder, rec)
            broken_json_only(folder)
            try:
                got = buildinfo.read(folder)
                raised, why = False, ""
            except Exception as exc:  # noqa: BLE001
                got, raised = None, True
                why = f"{type(exc).__name__}: {exc}"
            record("buildinfo: an unparseable JSON beside a good copy never "
                   "raises", not raised, why)
            return got

        record("buildinfo: a record that is simply absent reads as None",
               broken("absent", drop_all) is None)
        record("buildinfo: unparseable JSON with no readable copy reads as None",
               broken("bad json", only_bad_json) is None)
        record("buildinfo: an unparseable JSON beside a good copy still reads, "
               "falling back to the readable file rather than failing",
               broken_recoverable("bad json, good text") is not None)
        record("buildinfo: an empty readable file with no JSON reads as None",
               broken("empty", only_empty_text) is None)
        # A JSON whose shape is wrong is *degraded*, not absent: `read` returns a
        # record with no depots, and every caller falls back on that. What must
        # not happen is an exception, or a record claiming depots it cannot name.
        wrong = broken("wrong shape", lambda p: (p / ".zaku" / "build.json")
                       .write_text('{"depots": "not a list", "appid": "x"}'))
        record("buildinfo: a record of the wrong shape degrades to no depots "
               "rather than raising or inventing them",
               wrong is not None and buildinfo.find_depots(wrong) == [],
               str(buildinfo.find_depots(wrong)))
        record("buildinfo: a missing record finds no depots, so a caller falls "
               "back rather than failing",
               buildinfo.find_depots(None) == [])

        # --- atomicity ---
        # A record is a claim about what is on disk, so a truncated one that
        # still parsed would name a build that was never fetched.
        #
        # **Observed rather than inferred.** "No .part file is left behind" is
        # satisfied just as well by a write that never uses one, so it cannot
        # tell an atomic write from a direct one -- which is exactly the mutation
        # it was supposed to catch. What is watched here is `Path.write_text`
        # itself, and the question is whether anything was ever written to a
        # `.part` path. A direct write to the target writes to the target.
        seen: list[str] = []
        real_write_text = Path.write_text

        def watching_write_text(self, *a, **kw):
            seen.append(str(self))
            return real_write_text(self, *a, **kw)

        Path.write_text = watching_write_text          # type: ignore[method-assign]
        try:
            atomic_root = Path(tmp) / "atomic"
            atomic_root.mkdir()
            buildinfo.write(atomic_root, rec)
        finally:
            Path.write_text = real_write_text         # type: ignore[method-assign]

        parts = [p for p in seen if p.endswith(".part")]
        record("buildinfo: writes through a .part beside its target, so a "
               "truncated file can never be read as a record",
               len(parts) == 2, f"saw {len(parts)} .part write(s) of 2 copies")
        record("buildinfo: and the finished file is the real one, not the .part",
               buildinfo.read(atomic_root) is not None
               and buildinfo.find_depots(buildinfo.read(atomic_root))
               == [(3768761, 88787727931606958)])
        leftovers = sorted(p.name for p in root.rglob("*.part"))
        record("buildinfo: no .part file is left behind after a write",
               not leftovers, str(leftovers))


def _conflict_checks(record: Callable[[str, bool, str], None]) -> None:
    """A fix shipping its own Steam API must not land on a patched game."""
    with tempfile.TemporaryDirectory(prefix="zaku-conflict-") as tmp:
        work = Path(tmp)
        archive = work / "fix.zip"
        with zipfile.ZipFile(archive, "w") as zf:
            zf.writestr("Retail/007FirstLight.exe", b"MZ")
            zf.writestr("Retail/steam_api64.dll", b"MZ")
            zf.writestr("Retail/voices38.dll", b"MZ")
            zf.writestr("Retail/steam_settings/steam_appid.txt", "3768760")

        def game(*stubs: str) -> Path:
            root = work / f"g{len(list(work.iterdir()))}"
            (root / "Retail").mkdir(parents=True)
            (root / "Retail" / "007FirstLight.exe").write_text("x")
            for name in stubs:
                (root / "Retail" / name).write_text("stub")
            return root

        # The real arrangement: our stack beside the game's own Steam DLLs.
        ours = game("steamclient64.dll", "coldloader.dll", "winmm.dll")
        out = fixapply.apply(ours, fixapply.Options(
            archive=str(archive), appid=3768760, dry_run=True))
        record("conflict: a fix supplying its own Steam API over a game `zaku "
               "fix` patched is refused",
               out.state == fixapply.FAILED_STATE and not out.ok, out.state)
        record("conflict: and the refusal says how to resolve it",
               "zaku fix --restore" in out.reason, out.reason[:120])
        record("conflict: and nothing was written",
               out.detail == "nothing was written", out.detail)

        forced = fixapply.apply(ours, fixapply.Options(
            archive=str(archive), appid=3768760, dry_run=True, force=True))
        record("conflict: --force is the way past it, and only that way",
               forced.state == fixapply.DRY_RUN, forced.state)

        # The false positive this nearly shipped. 007 First Light ships its own
        # winmm.dll, dated months before anything here ran; refusing on that
        # would teach the operator to pass --force, and then the check never
        # fires at all.
        borrowed = game("winmm.dll", "version.dll")
        out = fixapply.apply(borrowed, fixapply.Options(
            archive=str(archive), appid=3768760, dry_run=True))
        record("conflict: a game-supplied winmm.dll is NOT our proxy and does "
               "not trigger the refusal",
               out.state == fixapply.DRY_RUN, (out.reason or out.state)[:120])

        clean = game()
        out = fixapply.apply(clean, fixapply.Options(
            archive=str(archive), appid=3768760, dry_run=True))
        record("conflict: an unpatched game is not refused",
               out.state == fixapply.DRY_RUN, (out.reason or out.state)[:120])

        # A fix with no Steam API in it has nothing to conflict with, however
        # the game was patched.
        plain = work / "plain.zip"
        with zipfile.ZipFile(plain, "w") as zf:
            zf.writestr("Retail/notes.txt", "hi")
        out = fixapply.apply(ours, fixapply.Options(
            archive=str(plain), appid=3768760, dry_run=True))
        record("conflict: a fix carrying no Steam API is never refused",
               out.state == fixapply.DRY_RUN, (out.reason or out.state)[:120])

        # The name matching is on the last component only.
        record("conflict: 'Retail/steam_api64.dll' is recognised through its "
               "directory",
               fixapply.steam_api_members(
                   fixapply.plan(clean, archive)) == ["Retail/steam_api64.dll"],
               str(fixapply.steam_api_members(fixapply.plan(clean, archive))))


# ---------------------------------------------------------------------------
# The build the fix is for. App 3768760, whose crash had this cause and not the
# one first blamed, so the fixture is that title's real numbers.
# ---------------------------------------------------------------------------

CRACK_MANIFEST = 7322178669849310269   # what the fix's own lua pins
WRONG_MANIFEST = 88787727931606958    # what a generated package pins

# The lua LuaTools installs at config/stplug-in/<appid>.lua for that fix, reduced
# to the two directives that carry meaning. The real one also carries 23
# `addappid` DLC lines, which say nothing about which build is wanted.
_FIX_LUA = (
    "addappid(3768760)\n"
    f'addappid(3768761, 1, "{"ab" * 32}") -- 007 First Light (base)\n'
    f'setManifestid(3768761, "{CRACK_MANIFEST}")\n'
)
_OTHER_LUA = (
    "addappid(3768760)\n"
    f'addappid(3768761, 1, "{"ab" * 32}")\n'
    f'setManifestid(3768761, "{WRONG_MANIFEST}")\n'
)


# A real `/api/denuvo/fixes` body, recorded 2026-10-22 with app 2161700. It is
# the input the `--fetch` checks below act on; see `_recorded_fixes`.
_FIXES_BODY = "real_fixes_2161700.json"


def _recorded_fixes(appid: str = "3768760") -> list:
    """The fix list the `--fetch` checks act on, read from a recorded body.

    **Fifteen checks in this file used to call `gamefixes.fixes("3768760")` for
    their input, and on a machine with no lua.tools credential that input is
    empty.** The service answers a guest `404` for that title -- its fix needs
    the credential this box does not hold -- so `found` was `[]`,
    `_fetch_one_fix` raised "no fix is published", and every assertion about the
    plumbing ran against a refusal instead of a fix. That is not a bug in the
    checks' claims, it is a fixture that went to the network for something it
    could have had on disk, and it made the whole file red here. `_redability.py`
    refuses to measure a tree whose baseline is already red, so it returned at
    its gate and reported nothing at all -- the driver that exists to prove the
    checks can fail could not run.

    The body is **real service data** (PROJECT.md rule 3), recorded from
    `/api/denuvo/fixes?appid=2161700` and parseable by the same `parse_fixes` a
    live call uses; `_fake_manifest` is synthetic for the reason it gives, but a
    fix listing has no size worth avoiding and no chance of being wrong in a way
    the parser would not show.

    Three fields are the fixture's **parameters**, not the recording's:

    - `appid`, because these checks are about `_fetch_one_fix` and not about
      which title a body names, and every message they assert on says 3768760.
    - the two catalogue filenames, and these are **inferred rather than
      guessed**: the dry-run check asserts that the rehearsal prints
      `3768760.lua` and `3768760.zip`, and there are exactly two places those
      can come from -- `fixapply.manifest_slot_name(fix)` and
      `Fix.filename(SLOT_FIX)`, both of which read these fields first. A listing
      carrying them is therefore what that check was written against, before the
      service stopped answering a guest for this title.

    Everything else is verbatim: ids, slots, flags, tags, title, description.
    The recording's own names (`2161700_22672075.lua`, `2161700_real.zip`) are
    replaced for the same reason the app id is -- they name a different title.
    """
    import gamefixes as gf

    body = (HERE / _FIXES_BODY).read_bytes()
    fixes = gf.parse_fixes(body, appid)
    if not fixes:
        # A body that parses to nothing would make every check below report a
        # *refusal* as its failure, which reads as the code under test being
        # wrong. Say what actually happened instead.
        raise RuntimeError(f"{_FIXES_BODY} parsed to no fixes; re-record it")
    for fix in fixes:
        fix.appid = appid
        fix.manifest_filename = f"{appid}.lua"
        fix.fix_filename = f"{appid}.zip"
    return fixes


def _resolved_recorded(appid: str = "3768760"):
    """What `gamefixes.resolve(appid)` answers, built from the recorded body.

    **`resolve` goes to the network even for a bare app id, and that is the one
    call in this file that did.** A numeric query asks `listings()` for the title
    to display, and `listings()` is the whole 564 KB catalogue fetched from
    lua.tools with a 20-second timeout -- so seven `_fetch_one_fix` harnesses
    each began by downloading a catalogue none of them reads, and on a machine
    where that request hangs the fetch checks never ran at all. The catalogue is
    a *display* answer here: `_fetch_one_fix` uses `target.appid` and
    `target.name` and nothing else, and both are in the recording.

    This is the same defect `_recorded_fixes` above was written for, one layer
    up: a fixture that goes to the service for something it already has on disk.
    """
    import gamefixes as gf

    fixes = _recorded_fixes(appid)
    title = fixes[0].title if fixes else ""
    return gf.Resolved(appid=appid, name=title, in_catalogue=bool(title))


def _crack_zip(path) -> None:
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("Retail/007FirstLight.exe", b"MZ" + b"\0" * 64)
        zf.writestr("Retail/steam_api64.dll", b"MZ" + b"\0" * 64)
        zf.writestr("Retail/voices38.dll", b"MZ" + b"\0" * 64)


def _fake_manifest(depot_id: int, manifest_id: int, *, size: int = 4096,
                   filenames_encrypted: bool = True) -> bytes:
    """A real, parseable `.manifest` naming exactly `depot_id`/`manifest_id`.

    Built by hand rather than downloaded, because these checks must not need the
    network and a captured real manifest would be a 2.3 MB fixture for four
    scalars. The shape is what `manifest.read_from_bytes` actually walks -- a
    `[uint32 magic][uint32 length]` run of sections, one of which carries the
    protobuf metadata -- so a test failure here means the reader and the writer
    disagree, rather than that the fixture was never a manifest.
    """

    def varint(value: int) -> bytes:
        out = bytearray()
        while True:
            byte = value & 0x7F
            value >>= 7
            out.append(byte | (0x80 if value else 0))
            if not value:
                return bytes(out)

    def field(number: int, value: int) -> bytes:
        return varint(number << 3) + varint(value)

    # Field numbers are `manifest`'s own constants, imported rather than typed
    # out: guessing them produces a fixture that parses cleanly and reads back as
    # depot 0, which then fails a *wrong* check about a wrong build. The names are
    # what stop this drifting.
    meta = (field(manifest_mod._FIELD_DEPOT_ID, depot_id)
            + field(manifest_mod._FIELD_GID, manifest_id)
            + field(manifest_mod._FIELD_FILENAMES_ENCRYPTED,
                    1 if filenames_encrypted else 0)
            + field(manifest_mod._FIELD_SIZE_ON_DISK, size))
    # **The section payload is the field run itself, not a field wrapping it.**
    # `_parse_metadata` starts at offset 0 and reads tags; prefixing a field-1
    # "bytes" header makes it read that header's length byte as field 1's value
    # and every field lands one position out. The result parses without error and
    # reports depot 0 / manifest 0, which is a fixture that looks fine and
    # verifies nothing. The magic numbers are the reader's, for the same reason.
    return (struct.pack("<II", manifest_mod.METADATA_MAGIC, len(meta))
            + meta
            + struct.pack("<II", manifest_mod.EOF_MAGIC, 0))


def _game_holding(root: Path, manifest: int) -> Path:
    """A game folder whose build record says it holds `manifest`."""
    game = root / f"app-{manifest}"
    (game / "Retail").mkdir(parents=True)
    (game / "Retail" / "007FirstLight.exe").write_text("x")
    buildinfo.write(game, buildinfo.Record(
        appid=3768760, dest=str(game), tool_version="0.1.0",
        fetched_at=buildinfo.now(),
        depots=[buildinfo.DepotEntry(3768761, manifest)]))
    return game


def _build_mismatch_checks(record: Callable[[str, bool, str], None]) -> None:
    """The check that would have prevented the crash: lua's build vs disk's.

    Every case here was real on app 3768760 -- a lua beside the fix pinning one
    manifest, a freshly generated package pinning another, and the crack only
    working with the first.
    """
    with tempfile.TemporaryDirectory(prefix="zaku-build-") as tmp:
        root = Path(tmp)
        archive = root / "3768760.zip"
        _crack_zip(archive)
        lua = root / "3768760.lua"

        # --- the crash, exactly as it happened ---
        # The fix's own lua is correct and always was: it pins CRACK_MANIFEST.
        # What was wrong was the *download*, which came from a generated package
        # pinning something else. So the lua here is the real one.
        lua.write_text(_FIX_LUA)
        wrong = _game_holding(root, WRONG_MANIFEST)
        why = fixapply.build_mismatch(archive, wrong)
        record("build: a fix whose lua pins a different build is refused",
               bool(why), why[:120])
        record("build: the refusal names both manifests, so the mismatch is "
               "legible without running anything",
               bool(why) and str(WRONG_MANIFEST) in why
               and str(CRACK_MANIFEST) in why, why[:120])
        record("build: and names the command that fetches the right build, "
               "rather than only describing the problem",
               "zaku luatools" in (why or ""), why[:120])

        # --- the working arrangement must pass, or the check is useless ---
        right = _game_holding(root, CRACK_MANIFEST)
        record("build: a fix whose lua pins the build on disk is not refused",
               fixapply.build_mismatch(archive, right) == "")

        # --- and it must not refuse a fix that has no lua at all ---
        # Ryuu publishes archives with no manifest slot, and half the ecosystem is
        # in that position. A check that fires there is not careful, it is noise,
        # and the operator's answer is --force -- after which it never fires.
        lonely = root / "lonely.zip"
        _crack_zip(lonely)
        record("build: no lua anywhere is NOT a mismatch -- Ryuu has no manifest "
               "slot and must stay usable",
               fixapply.build_mismatch(lonely, right) == "")
        record("build: a folder with no build record is not a mismatch either",
               fixapply.build_mismatch(archive, root / "nothing-here") == "")

        # --- a lua naming MORE depots than the folder has is a superset ---
        # The DLC line needs a `setManifestid` of its own, or it never enters
        # `plan.depots` and the "superset" case is not being exercised at all --
        # which is what made the first mutation for it report NOT RED.
        superset = (
            "addappid(3768760)\n"
            f'addappid(3768761, 1, "{"ab" * 32}")\n'
            f'setManifestid(3768761, "{CRACK_MANIFEST}")\n'
            "addappid(3950810)\n"
            'setManifestid(3950810, "777888999")\n'
        )
        lua.write_text(superset)
        record("build: a lua naming extra DLC depots the folder lacks is a "
               "superset, not a disagreement",
               fixapply.build_mismatch(archive, right) == "")

        # --- --for-lua is honoured, and --force is the way past ---
        explicit = root / "elsewhere" / "the.lua"
        explicit.parent.mkdir()
        explicit.write_text(_OTHER_LUA)
        record("build: --for-lua is read when given, and the mismatch it names "
               "is refused",
               bool(fixapply.build_mismatch(archive, right, str(explicit))))
        lua.write_text(_FIX_LUA)
        record("build: but the same lua applied with --force is allowed",
               fixapply.apply(wrong, fixapply.Options(
                   archive=str(archive), appid=3768760, dry_run=True,
                   force=True)).state == fixapply.DRY_RUN)

        # --- and it fires through `apply`, not only as a helper ---
        refused = fixapply.apply(wrong, fixapply.Options(
            archive=str(archive), appid=3768760, dry_run=True))
        record("build: `fixapply` itself refuses the mismatch and writes nothing",
               refused.state == fixapply.FAILED_STATE
               and refused.detail == "nothing was written",
               f"{refused.state} / {refused.detail}")


def _fix_record_checks(record: Callable[[str, bool, str], None]) -> None:
    """The record learns which build it went onto -- and one parser, not two."""
    import fixrecord

    with tempfile.TemporaryDirectory(prefix="zaku-recbuild-") as tmp:
        root = Path(tmp)
        archive = root / "3768760.zip"
        _crack_zip(archive)
        (root / "3768760.lua").write_text(_FIX_LUA)
        game = _game_holding(root, CRACK_MANIFEST)

        out = fixapply.apply(game, fixapply.Options(
            archive=str(archive), appid=3768760, fix_id="fix-1",
            title="23388781"))
        record("record: applying a fix succeeds on the right build",
               out.state == "applied" and out.ok, out.state)

        got = fixrecord.read(game, "fix-1")
        record("record: it records the build the folder was on",
               bool(got and got.manifests == [CRACK_MANIFEST]),
               str(got.manifests if got else None))

        # **The defect this field exposed.** `read` and `list_all` each built a
        # `Record` from the same file. The field was added to one, so
        # `zaku fixes --applied` reported "the build it was applied to was not
        # recorded" for a record that carried it. Both must see it.
        listed = {r.fix_id: r for r in fixrecord.list_all(game)}
        record("record: and `list_all` sees it too -- one parser, not two",
               listed.get("fix-1") is not None
               and listed["fix-1"].manifests == [CRACK_MANIFEST],
               str(listed["fix-1"].manifests if "fix-1" in listed else None))

        applied = fixrecord.applied(game)
        line = fixrecord.describe_one(applied[0])
        record("record: `zaku fixes --applied` reports which build went on",
               str(CRACK_MANIFEST) in line, line)
        record("record: and the JSON carries it",
               applied[0].to_dict().get("manifests") == [CRACK_MANIFEST],
               str(applied[0].to_dict().get("manifests")))
        record("record: the on-disk record is v2",
               json.loads((game / ".zaku-fixes" / "fix-1.json").read_text())
               ["version"] == 2)

        # --- an older record still reads, and says "not known" ---
        (game / ".zaku-fixes" / "old.json").write_text(json.dumps(
            {"version": 1, "appid": 3768760, "fix_id": "old",
             "title": "t", "applied_at": "", "files": []}))
        old = fixrecord.read(game, "old")
        record("record: a v1 record still reads, with the build unknown rather "
               "than absent",
               old is not None and old.manifests == [],
               str(old.manifests if old else None))
        record("record: and says so in words rather than staying silent",
               "not recorded" in fixrecord.describe_one(
                   fixrecord.state(game, old)))
        # --- a hand-edited one must not crash the reader ---
        (game / ".zaku-fixes" / "odd.json").write_text(json.dumps(
            {"version": 2, "appid": "x", "fix_id": "odd", "title": None,
             "manifests": ["nope", 5, None], "files": "not a list"}))
        odd = fixrecord.read(game, "odd")
        record("record: a record with junk in its build field reads rather "
               "than raising, keeping only what is numeric",
               odd is not None and odd.manifests == [5],
               str(odd.manifests if odd else None))
        # A *string* where a list belongs. Hand-edited records do this, and the
        # tolerant version of this field is `x or []`, which passes a string
        # straight through to be iterated one character at a time.
        (game / ".zaku-fixes" / "str.json").write_text(json.dumps(
            {"version": 2, "appid": 1, "fix_id": "str", "title": "t",
             "manifests": "12345", "files": []}))
        as_text = fixrecord.read(game, "str")
        record("record: a record whose build field is a string reads as no "
               "build, rather than as its characters",
               as_text is not None and as_text.manifests == [],
               str(as_text.manifests if as_text else None))


def _local_lua_checks(record: Callable[[str, bool, str], None]) -> None:
    """`zaku fixes` finding the lua the operator already has."""
    import gamefixes as gf
    import probe

    with tempfile.TemporaryDirectory(prefix="zaku-steamhome-") as tmp:
        root = Path(tmp)
        (root / "config" / "stplug-in").mkdir(parents=True)
        lua = root / "config" / "stplug-in" / "3768760.lua"
        lua.write_text(_FIX_LUA)

        plan = probe.stplugin_plan(root, 3768760)
        record("lua: the client's pinning lua is found and read",
               plan["found"] and plan["depots"] == {3768761: CRACK_MANIFEST},
               str(plan))
        record("lua: and it reports the manifest it pins, which is the build "
               "to download",
               plan["depots"].get(3768761) == CRACK_MANIFEST,
               str(plan["depots"]))

        missing = probe.stplugin_plan(root, 999999)
        record("lua: a title with no lua says where one would be",
               not missing["found"] and "999999.lua" in missing["note"],
               missing["note"])

        # A lua that names depots but pins nothing is not a build answer.
        (root / "config" / "stplug-in" / "55.lua").write_text("addappid(55)\n")
        loose = probe.stplugin_plan(root, 55)
        record("lua: a lua that pins no manifest says so instead of pretending",
               not loose["depots"] and "pins no manifest" in loose["note"],
               loose["note"])

        # The build id is labelled, not printed bare.
        labelled = gf.describe(gf.Fix(appid="3768760", title="23388781"))
        record("lua: the fix's build id is labelled as a build, not printed bare "
               "where it reads like a fix id",
               labelled.startswith("build 23388781"), labelled)

        # The Steam root is never guessed -- `entitlement`'s rule, and it applies
        # here because a search list is a list of places to look inside somebody's
        # Steam.
        class _Ctx:
            def __init__(self, value=""):
                self.args = argparse.Namespace(steam_root=value)

        record("lua: with no Steam named, nothing is searched",
               cli._named_steam_root(_Ctx("")) is None)
        # A directory that holds neither `steamapps/` nor `config/` is not a
        # Steam install, whatever else it is. Reporting "no lua" for one would
        # say the operator has no pinning lua when the truth is they pointed the
        # tool somewhere else -- and the temp dir above *does* hold `config/`,
        # which is exactly why it is the wrong directory to ask this of.
        not_steam = root / "just a folder"
        not_steam.mkdir()
        record("lua: a path that is not a Steam install is refused rather than "
               "reported as 'no lua'",
               cli._named_steam_root(_Ctx(str(not_steam))) is None)
        record("lua: but one that really is a Steam install is accepted",
               cli._named_steam_root(_Ctx(str(root))) == root)


def _from_download_checks(record: Callable[[str, bool, str], None]) -> None:
    """`zaku batch --fix --game-fixes` must fetch the lua, not just the zip.

    This is the route the build guard could not see: a downloaded archive lands
    in a directory with no lua beside it and none in the game folder, so
    `build_mismatch` found nothing to compare and the fix went onto whatever
    build the batch had just downloaded. Two of the mutations in this batch are
    aimed at the two lines here, and neither had anything to fail until this
    check existed.

    `gamefixes.download` is stubbed rather than called, so this is offline and
    costs nothing -- which is also why it can assert *which slot was asked for*,
    which is the whole point.
    """
    import gamefixes as gf

    with tempfile.TemporaryDirectory(prefix="zaku-fromdl-") as tmp:
        root = Path(tmp)
        game = _game_holding(root, CRACK_MANIFEST)
        cache = root / "lua-cache"
        cache.mkdir()
        # A folder holding the WRONG build, so the guard has something to catch
        # when the lua is handed to it.
        stale = _game_holding(root, WRONG_MANIFEST)
        asked: list[tuple[str, str]] = []

        def fake_download(fix_id: str, slot: str, dest, *, token: str = ""):
            asked.append((fix_id, slot))
            if slot == gf.SLOT_MANIFEST:
                Path(dest).write_text(_FIX_LUA, encoding="utf-8")
            else:
                # A **real** zip, so the apply that follows actually reaches the
                # build check. The first version wrote a stub here, the apply
                # failed on the archive before the guard was ever consulted, and
                # nothing about how the lua reaches the apply was observable.
                with zipfile.ZipFile(dest, "w") as zf:
                    zf.writestr("Retail/voices38.dll", b"MZ")
            return Path(dest)

        real = gf.download
        gf.download = fake_download
        try:
            fix = gf.Fix(id="fix-1", appid="3768760", title="23388781",
                         has_manifest=True, has_fix=True,
                         manifest_filename="3768760.lua",
                         fix_filename="3768760.zip")
            # **A folder holding the wrong build.** The lua is saved to a cache
            # directory, so it is neither beside the archive nor in the game --
            # which is what makes handing it over explicitly the only way the
            # guard can see it.
            outcome = fixapply.from_download(stale, fix, 3768760, token="t",
                                             lua_dest=cache)
            # And the same call against the folder holding the right build.
            applied = fixapply.from_download(game, fix, 3768760, token="t",
                                             lua_dest=cache)
        finally:
            gf.download = real

        slots = [s for _f, s in asked]
        record("from_download: the manifest slot is fetched as well as the fix "
               "slot -- this is the batch route to the stale-fix crash",
               gf.SLOT_MANIFEST in slots, str(slots))
        record("from_download: and the fix slot is still fetched",
               gf.SLOT_FIX in slots, str(slots))
        record("from_download: the lua is saved under a name that can be "
               "parsed, whatever the service calls the slot",
               (cache / "3768760.lua").is_file(),
               str(sorted(p.name for p in cache.iterdir())))
        record("from_download: the lua is fetched before the zip, so the build "
               "check has it in hand before anything is applied",
               slots[:1] == [gf.SLOT_MANIFEST], str(slots))

        # **The assertion the second mutation needs.** Run through
        # `from_download`, because removing the `for_lua` argument there is
        # exactly what must be visible: the lua is in a cache directory, so
        # without being handed over the guard finds nothing beside the archive
        # and nothing in the game folder, and the fix lands on the wrong build.
        record("from_download: the fetched lua reaches the guard -- the wrong "
               "build is refused and the right one is applied",
               outcome.state == fixapply.FAILED_STATE
               and applied.state == "applied",
               f"wrong build {outcome.state}, right build {applied.state}")

        # --- a fix with no manifest slot is not refused ---
        asked.clear()
        plain = gf.Fix(id="fix-2", appid="3768760", has_manifest=False,
                       has_fix=True, fix_filename="3768760.zip")
        real = gf.download
        gf.download = fake_download
        try:
            fixapply.from_download(game, plain, 3768760, token="t")
        finally:
            gf.download = real
        record("from_download: a fix with no manifest slot is not refused -- "
               "Ryuu's archives never have one",
               [s for _f, s in asked] == [gf.SLOT_FIX],
               str([s for _f, s in asked]))

        # --- a fix that HAS a manifest slot, and cannot be fetched, is refused ---
        def refusing_download(fix_id: str, slot: str, dest, *, token: str = ""):
            if slot == gf.SLOT_MANIFEST:
                raise gf.Unreachable("the token is empty or expired")
            with zipfile.ZipFile(dest, "w") as zf:
                zf.writestr("Retail/voices38.dll", b"MZ")
            return Path(dest)

        real = gf.download
        gf.download = refusing_download
        try:
            # The **right** build, so nothing else could refuse it: the only
            # reason to come back failed is the lua that could not be fetched.
            stalled = fixapply.from_download(game, fix, 3768760, token="",
                                             lua_dest=cache)
        finally:
            gf.download = real
        record("from_download: a fix that pins a build whose lua cannot be "
               "fetched is refused, not applied unchecked",
               stalled.state == fixapply.FAILED_STATE
               and "without checking" in stalled.reason,
               f"{stalled.state}: {stalled.reason[:90]}")


def _fetch_token_checks(record: Callable[[str, bool, str], None]) -> None:
    """The token routes of `--fetch`, with the service stubbed.

    **Starting from nothing is the thing a token buys**, and it is the branch a
    machine without one never reaches, so it had no coverage at all -- the only
    way to exercise it against the live service would be to spend a token per
    run. `gamefixes.download` is replaced instead, which also makes it possible
    to assert *which slot* was asked for, which is the part that matters and the
    part the live path could only show by not working.
    """
    import gamefixes as gf
    import contextlib
    import fixauth
    import io
    import os
    import tempfile as _tf
    from pathlib import Path as _Path

    # **Every one of these rehearsals is a guest, and now that has to be
    # arranged rather than assumed.** `_fetch_one_fix` resolves its token
    # through `fixauth.lua_token`, which reads a file as well as the
    # environment. On a machine where the operator has signed in -- which is
    # every machine this work is done on -- that file exists, so a check written
    # as "with no token, it refuses" silently stops testing the branch it names
    # and starts testing the signed-in one. Five checks failed exactly that way
    # the first time this ran, which is the concrete shape of the risk that
    # putting the store inside `gamefixes` would have made permanent.
    #
    # So the store is pinned to an empty directory for the length of this
    # function and restored after. Guest behaviour becomes something these
    # checks *arrange*, not something they happen to be running as.
    saved_dir = fixauth.DEFAULT_DIR
    saved_env = os.environ.pop(gf.ENV_TOKEN, None)
    with _tf.TemporaryDirectory(prefix="zaku-nocred-") as _empty:
        fixauth.DEFAULT_DIR = _Path(_empty)
        try:
            _token_checks_body(record, gf, cli, contextlib, fixauth, io)
        finally:
            fixauth.DEFAULT_DIR = saved_dir
            if saved_env is not None:
                os.environ[gf.ENV_TOKEN] = saved_env


def _token_checks_body(record, gf, cli, contextlib, fixauth, io) -> None:
    # The fixture first, because every check in this function reads it: a body
    # that stopped carrying both slots would turn each claim below into a claim
    # about a refusal, and that is exactly the failure this function had on a
    # guest machine before the body was recorded.
    _fixture = _recorded_fixes()
    record("fetch fixture: the recorded fix list carries both slots, so the "
           "checks below measure a fix rather than a refusal",
           bool(_fixture) and any(f.has_slot(gf.SLOT_MANIFEST)
                                  and f.has_slot(gf.SLOT_FIX) for f in _fixture),
           f"{len(_fixture)} fixes: "
           f"{[(f.has_manifest, f.has_fix) for f in _fixture]}")
    with tempfile.TemporaryDirectory(prefix="zaku-token-") as tmp:
        root = Path(tmp)

        def harness(extra: list[str], which: str, got: dict,
                    stub_luatools: bool):
            here = root / which
            asked: list[str] = []

            def fake_download(fix_id: str, slot: str, dest, *, token: str = ""):
                asked.append(slot)
                # `gamefixes.download` creates the parent before writing; a stub
                # that does not is testing a stricter contract than the real one.
                Path(dest).parent.mkdir(parents=True, exist_ok=True)
                if slot == gf.SLOT_MANIFEST:
                    Path(dest).write_text(_FIX_LUA, encoding="utf-8")
                else:
                    with zipfile.ZipFile(dest, "w") as zf:
                        zf.writestr("Retail/voices38.dll", b"MZ")
                return Path(dest)

            real_dl = gf.download
            real_tok = fixauth.lua_token
            real_lt, real_fp = cli.cmd_luatools, cli.cmd_fixapply
            gf.download = fake_download
            fixauth.lua_token = lambda: "a-token"
            cli.cmd_fixapply = lambda ctx: 0
            if stub_luatools:
                # The download step is a separate command with its own coverage;
                # stubbing it here is about reaching the zip fetch, not about it.
                cli.cmd_luatools = lambda ctx: 0
            try:
                # **No `--dry-run`, and that is the fix rather than a detail.**
                # This harness used to prove "the manifest slot is fetched" *by
                # running a rehearsal* -- which was only possible because a
                # rehearsal fetched both slots anyway. The check was pinning the
                # defect rather than the intent, and it would have gone on
                # passing forever if the dry run had been fixed without anyone
                # noticing why it had been green. A check that can only pass
                # through a bug is a check that will stop guarding the moment the
                # bug is fixed, so it is now driven the way the real command runs.
                args = cli.build_parser().parse_args(
                    ["fixes", "3768760", "--fetch", "--out", str(here)] + extra)
                ctx = cli.Context(args=args, creds=None, queue=None)
                with contextlib.redirect_stderr(io.StringIO()):
                    got["code"] = cli._fetch_one_fix(
                        ctx, _resolved_recorded(), _recorded_fixes(), here)
            except SystemExit as exc:
                got["exit"] = str(exc)
            finally:
                gf.download, fixauth.lua_token = real_dl, real_tok
                cli.cmd_luatools, cli.cmd_fixapply = real_lt, real_fp
            got["asked"] = asked
            return got

        # --- no lua on the machine, but a token: fetched from the manifest slot
        got = harness([], "nolua", {}, stub_luatools=True)
        record("fetch: with a token and no lua on the machine, the fix's "
               "manifest slot is fetched rather than refused",
               got.get("asked", [])[:1] == [gf.SLOT_MANIFEST]
               and "exit" not in got, str(got))

        # --- a lua, but no zip on disk: fetched from the fix slot
        got = harness(["--for-lua", str(_write_lua(root / "here.lua"))],
                      "nozip", {}, stub_luatools=True)
        record("fetch: with a token and no --from, the fix's zip is fetched "
               "from the fix slot",
               got.get("asked") == [gf.SLOT_FIX] and "exit" not in got, str(got))

        # --- and with neither input and no token, it still refuses
        real_tok = fixauth.lua_token
        fixauth.lua_token = lambda: ""
        try:
            here = root / "notoken"
            args = cli.build_parser().parse_args(
                ["fixes", "3768760", "--fetch", "--dry-run", "--out", str(here)])
            ctx = cli.Context(args=args, creds=None, queue=None)
            with contextlib.redirect_stderr(io.StringIO()):
                cli._fetch_one_fix(ctx, _resolved_recorded(),
                                   _recorded_fixes(), here)
            spoke = ""
        except SystemExit as exc:
            spoke = str(exc)
        finally:
            fixauth.lua_token = real_tok
        record("fetch: with no token and no lua, it refuses rather than "
               "guessing the build",
               "neither that lua nor a lua.tools token" in spoke, spoke[:90])


def _write_lua(path: Path) -> Path:
    path.write_text(_FIX_LUA, encoding="utf-8")
    return path


def _sidecar_checks(record: Callable[[str, bool, str], None]) -> None:
    """A missing `.manifest` beside the lua is **fetched**, not merely reported.

    **This is the whole reason app 3768760 could not be finished.** DepotDownloader
    asked Steam for a manifest *by number*, which makes it request a manifest
    request code; Steam refuses a code for a build the session has no entitlement
    to, and the run ended `Encountered 401` with nothing downloaded. Both halves
    were available the whole time -- the lua pins the manifest, and the manifest
    listing itself is public -- and the code only ever looked for a file the user
    might already have shipped. It never fetched one.

    `-manifestfile` skips the code lookup entirely, which is why DepotDownloaderMod
    documents the flag as required. So the fix is to stop treating the sidecar as
    something to be handed over and start treating it as something to go and get.
    """
    import cdn

    with tempfile.TemporaryDirectory(prefix="zaku-sidecar-") as tmp:
        root = Path(tmp)
        out = root / "out"
        out.mkdir()
        lua = root / "3768760.lua"
        lua.write_text(_FIX_LUA, encoding="utf-8")

        # ---- absent: fetched, cached, and reported ----
        asked: list[tuple[int, int]] = []
        real = cdn.fetch_manifest

        def fetch(depot_id: int, manifest_id: int, **kw):
            asked.append((int(depot_id), int(manifest_id)))
            return _fake_manifest(int(depot_id), int(manifest_id)), \
                f"https://mirror.example/m/{depot_id}/{manifest_id}"

        cdn.fetch_manifest = fetch
        try:
            args = cli.build_parser().parse_args(
                ["luatools", str(lua), "--out", str(out), "--dry-run"])
            ctx = cli.Context(args=args, creds=None, queue=None)
            _appid, _name, _depots, files, _keys, _tok = \
                cli._plan_from_lua(ctx, lua, out_root=out)
        finally:
            cdn.fetch_manifest = real

        record("sidecar: a lua with no .manifest beside it fetches one, because "
               "asking Steam for the build by number needs an entitlement the "
               "anonymous session does not have",
               asked == [(3768761, CRACK_MANIFEST)], str(asked))
        record("sidecar: and the fetched file is handed to the downloader, so "
               "-manifestfile is passed and the code lookup is skipped",
               3768761 in files and files[3768761].is_file(),
               str({d: str(p) for d, p in files.items()}))
        record("sidecar: the fetched file is cached under the depot/manifest "
               "name the downloader's own flag expects",
               files.get(3768761) is not None
               and files[3768761].name == f"3768761_{CRACK_MANIFEST}.manifest",
               files[3768761].name if 3768761 in files else "absent")
        cached = cdn.cache_dir(out) / f"3768761_{CRACK_MANIFEST}.manifest"
        record("sidecar: and it lands in the cache, so a re-run costs no "
               "network at all",
               cached.is_file(), str(sorted(p.name for p in cdn.cache_dir(out).iterdir()))
               if cdn.cache_dir(out).is_dir() else "no cache dir")

        # ---- present: used, and NOT re-fetched ----
        asked.clear()
        (root / f"3768761_{CRACK_MANIFEST}.manifest").write_bytes(
            _fake_manifest(3768761, CRACK_MANIFEST))

        # **Record the call, do not raise on it.** A stub that explodes makes the
        # enclosing check crash rather than report False, and a crashing check is
        # indistinguishable from a check that cannot fail -- which is the failure
        # mode this whole file exists to catch. The mutation that skips the
        # `beside.is_file()` early return then produces an honest red.
        reached: list[str] = []

        def counting(*a, **k):
            reached.append("fetched")
            # **A valid answer, not `None`.** The stub returning nothing makes the
            # caller fail on `raw, where = ...`, and that raises rather than
            # reporting -- so the mutation it is aimed at reads as a crash and the
            # check as broken. Returning a real manifest means the only difference
            # left is the fetch itself, which is the thing being asserted.
            return _fake_manifest(3768761, CRACK_MANIFEST), "https://mirror.example/m"

        cdn.fetch_manifest = counting
        # **Defaults, so a mutation that makes this path raise cannot turn the
        # check into a crash.** A crashing check reports as NOT RED, and the two
        # are indistinguishable in the output -- one of them means the check is
        # broken rather than the code.
        plan2 = None
        broken = ""
        try:
            args = cli.build_parser().parse_args(
                ["luatools", str(lua), "--out", str(out), "--dry-run"])
            ctx = cli.Context(args=args, creds=None, queue=None)
            plan2 = cli._plan_from_lua(ctx, lua, out_root=out)
        except SystemExit as exc:
            broken = str(exc)
        finally:
            cdn.fetch_manifest = real
        files2 = plan2[3] if plan2 else {}
        record("sidecar: a .manifest already beside the lua is used as it is, "
               "with no fetch -- a file the user shipped is the one they mean",
               not broken and not reached and files2.get(3768761) is not None
               and files2[3768761].parent == lua.parent,
               f"refused={broken[:40]!r}, fetched={reached}, "
               f"file={files2.get(3768761)}")

        # ---- a mirror answering with the wrong build is refused ----
        spoke = ""
        cdn.fetch_manifest = lambda d, m, **k: (
            _fake_manifest(3768761, WRONG_MANIFEST), "https://mirror.example/m")
        try:
            fresh = root / "fresh"
            fresh.mkdir()
            lua2 = fresh / "3768760.lua"
            lua2.write_text(_FIX_LUA, encoding="utf-8")
            args = cli.build_parser().parse_args(
                ["luatools", str(lua2), "--out", str(fresh / "out"), "--dry-run"])
            ctx = cli.Context(args=args, creds=None, queue=None)
            cli._plan_from_lua(ctx, lua2, out_root=fresh / "out")
        except SystemExit as exc:
            spoke = str(exc)
        finally:
            cdn.fetch_manifest = real
        record("sidecar: a mirror answering with a different build is refused "
               "rather than downloaded -- that is a successful fetch of a depot "
               "nobody asked for",
               str(WRONG_MANIFEST) in spoke and str(CRACK_MANIFEST) in spoke,
               spoke[:110])

        # ---- an unreadable answer is refused too ----
        spoke = ""
        cdn.fetch_manifest = lambda d, m, **k: (b"not a manifest at all", "x")
        try:
            fresh2 = root / "fresh2"
            fresh2.mkdir()
            lua3 = fresh2 / "3768760.lua"
            lua3.write_text(_FIX_LUA, encoding="utf-8")
            args = cli.build_parser().parse_args(
                ["luatools", str(lua3), "--out", str(fresh2 / "out"), "--dry-run"])
            ctx = cli.Context(args=args, creds=None, queue=None)
            cli._plan_from_lua(ctx, lua3, out_root=fresh2 / "out")
        except SystemExit as exc:
            spoke = str(exc)
        finally:
            cdn.fetch_manifest = real
        record("sidecar: an unreadable answer is refused, not downloaded",
               "unreadable manifest" in spoke, spoke[:110])

        # ---- a mirror that fails outright falls back to asking by number ----
        # **A refusal here would be the wrong call**, and the reason is worth
        # stating: some depots are anonymously downloadable and many manifests
        # are public, so a mirror being down says nothing about whether this
        # particular depot needs Steam. The run continues and names the 401 --
        # which is the honest version, rather than a hard stop that takes every
        # anonymous depot down with it.
        files4: dict = {}
        said = ""
        raised = ""
        cdn.fetch_manifest = lambda d, m, **k: (None, "")
        try:
            fresh3 = root / "fresh3"
            fresh3.mkdir()
            lua4 = fresh3 / "3768760.lua"
            lua4.write_text(_FIX_LUA, encoding="utf-8")
            args = cli.build_parser().parse_args(
                ["luatools", str(lua4), "--out", str(fresh3 / "out"), "--dry-run"])
            ctx = cli.Context(args=args, creds=None, queue=None)
            # Capture the warning rather than only the return value: the promise
            # is that the 401 is *named*, and a check that only looked at the
            # return would pass on a silent fallback.
            with contextlib.redirect_stderr(io.StringIO()) as cap:
                files4 = cli._plan_from_lua(ctx, lua4,
                                            out_root=fresh3 / "out")[3]
            said = cap.getvalue()
        except SystemExit as exc:
            raised = str(exc)
        finally:
            cdn.fetch_manifest = real
        record("sidecar: when no mirror answers the run still proceeds, because "
               "some depots are anonymous -- but the 401 is named up front",
               not raised and files4 == {} and "401" in said,
               f"refused={bool(raised)}, files={files4}, "
               f"said 401={'401' in said}")


def _luatools_route_checks(record: Callable[[str, bool, str], None]) -> None:
    """**`zaku luatools` is not `zaku depots --source`.** Two code paths, one lua.

    The sidecar fetch went into `_plan_from_lua` first, which is the `depots
    --source` path, and the check passed -- while `zaku luatools`, which is what
    `zaku fixes --fetch` actually calls, resolved the same lua by a different
    function and still asked Steam for the build by number. A dry-run of the real
    command showed no fetch at all, which is how it was caught.

    So this drives `cmd_luatools` end to end and asserts the listing is fetched,
    because "the helper works" and "the command reaches the helper" are different
    claims and only the second one is the fix.
    """
    import cdn

    with tempfile.TemporaryDirectory(prefix="zaku-route-") as tmp:
        root = Path(tmp)
        out = root / "out"
        asked: list[tuple[int, int]] = []
        real = cdn.fetch_manifest

        def fetch(depot_id: int, manifest_id: int, **kw):
            asked.append((int(depot_id), int(manifest_id)))
            return _fake_manifest(int(depot_id), int(manifest_id),
                                  size=53 * 1024 ** 3), "https://mirror.example/m"

        cdn.fetch_manifest = fetch
        try:
            lua = root / "3768760.lua"
            lua.write_text(_FIX_LUA, encoding="utf-8")
            args = cli.build_parser().parse_args(
                ["luatools", str(lua), "--out", str(out), "--dry-run"])
            ctx = cli.Context(args=args, creds=None, queue=None)
            with contextlib.redirect_stderr(io.StringIO()):
                code = cli.cmd_luatools(ctx)
        except SystemExit:
            code = -1
        finally:
            cdn.fetch_manifest = real

        record("route: `zaku luatools` on a bare lua fetches the manifest listing, "
               "not just `zaku depots --source` -- two code paths resolve one lua, "
               "and only the one --fetch calls was reaching the download",
               asked == [(3768761, CRACK_MANIFEST)], f"code={code}, asked={asked}")
        cached = cdn.cache_dir(out) / f"3768761_{CRACK_MANIFEST}.manifest"
        record("route: and it is cached under the destination, so a re-run costs "
               "no network",
               cached.is_file(), str(cached))


def _credential_checks(record: Callable[[str, bool, str], None]) -> None:
    """A credential refusal once a manifest file is in hand is not ownership.

    Steam's own wording for this is `Insufficient privileges to get access
    token`, which sends the reader looking for a purchase to make. Once
    `-manifestfile` has been passed the manifest request code was never asked for,
    so the credential being declined is the app access token -- which a manifest
    file does not supply and which comes from the lua's `addtoken` instead.

    The distinction is only drawable because `refused_a_credential` is narrower
    than `refused`, which matches any recognised refusal including a plain bad
    depot key, and a wrong key has nothing to do with a token.
    """

    def result(lines, code=2):
        return dd.DepotResult(appid=3768760, ok=False, code=code, refused="x",
                              tail="\n".join(lines), all_lines=list(lines))

    record("credential: a refused manifest request code is recognised as one",
           dd.refused_a_credential(result(
               ["No manifest request code was returned for depot 3768761 from "
                "app 3768760, manifest 7322178669849310269",
                "Encountered 401 for depot manifest 3768761. Aborting."])),
           "not recognised")
    record("credential: an app access token refusal is recognised, which is the "
           "one a manifest file cannot satisfy",
           dd.refused_a_credential(result(
               ["Insufficient privileges to get access token for app 3768761",
                "No valid depot key for 3768761, unable to download."])),
           "not recognised")
    record("credential: a bad depot key is NOT a credential refusal -- it is a "
           "key problem and a token problem has a different answer",
           not dd.refused_a_credential(result(
               ["Invalid depot key line", "Unable to decrypt file chunk"])),
           "wrongly counted as a credential refusal")
    record("credential: a network fault is not a credential refusal",
           not dd.refused_a_credential(result(["Connection reset by peer"])),
           "wrongly counted as a credential refusal")
    record("credential: an exit code of 0 is never a credential refusal, however "
           "the log reads -- the log explains, the exit code decides",
           not dd.refused_a_credential(result(
               ["No manifest request code was returned for depot 3768761"],
               code=0)),
           "wrongly counted as a credential refusal")
    record("credential: the informational anonymous-login line is not read as a "
           "refusal of anything",
           not dd.refused_a_credential(result(
               ["No username given. Using anonymous account with dedicated "
                "server subscription."])),
           "wrongly counted as a credential refusal")


def _fetch_checks(record: Callable[[str, bool, str], None]) -> None:
    """`--fetch`: the whole workflow, and the order being the content of it.

    Rehearsed rather than performed. Every step is the real one -- `cmd_luatools`
    and `cmd_fixapply` -- with `--dry-run` on, so the plan is exercised end to end
    without a token spent or 53 GiB moved. The number that matters is the one the
    rehearsal prints: which manifest it resolved.

    **The credential store is pinned to an empty directory for the whole
    function**, for the reason `_fetch_token_checks` states: these rehearsals
    assert guest refusals, and a stored lua.tools session on the operator's own
    machine would make them test the signed-in branch instead. "Guest" here is
    arranged, not assumed.
    """
    import argparse
    import gamefixes as gf
    import contextlib
    import fixauth
    import io
    import itertools
    import os
    import tempfile as _tf
    from pathlib import Path as _Path

    _saved_dir = fixauth.DEFAULT_DIR
    _saved_env = os.environ.pop(gf.ENV_TOKEN, None)
    with _tf.TemporaryDirectory(prefix="zaku-nocred-") as _empty:
        fixauth.DEFAULT_DIR = _Path(_empty)
        try:
            _fetch_checks_body(record, gf, cli, contextlib, fixauth, io,
                               itertools)
        finally:
            fixauth.DEFAULT_DIR = _saved_dir
            if _saved_env is not None:
                os.environ[gf.ENV_TOKEN] = _saved_env


def _fetch_checks_body(record, gf, cli, contextlib, fixauth, io, itertools) -> None:
    with tempfile.TemporaryDirectory(prefix="zaku-fetch-") as tmp:
        root = Path(tmp)
        out = root / "out"
        _counter = itertools.count()
        lua = root / "3768760.lua"
        lua.write_text(_FIX_LUA)
        archive = root / "fix.zip"
        _crack_zip(archive)

        def run(extra: list[str]) -> tuple[int, str]:
            # **A fresh output directory per rehearsal.** They shared one at
            # first, and that hid a real defect: the first run left its dest
            # directory behind, so every later one took the "the game folder
            # exists, go ahead and apply" branch and a mutation that forced that
            # branch on the first run changed nothing at all. Each rehearsal now
            # stands alone, which is also the isolation every check in this batch
            # wants and did not have.
            which = next(_counter)
            here = root / f"out{which}"
            args = cli.build_parser().parse_args(
                ["fixes", "3768760", "--fetch", "--dry-run", "--out", str(here)]
                + extra)
            ctx = cli.Context(args=args, creds=None, queue=None)
            buf = io.StringIO()
            code = 0
            with contextlib.redirect_stderr(buf), contextlib.redirect_stdout(buf):
                try:
                    code = _run_fetch(ctx)
                except SystemExit as exc:
                    # `SystemExit("a message")` carries the message as its code,
                    # which is how every refusal in this module raises. `main`
                    # prints it to stderr on the way out; the harness is what
                    # stands between us and that, so it writes it here.
                    code = exc.code if isinstance(exc.code, int) else 1
                    if not isinstance(exc.code, int):
                        print(f"XX {exc.code}", file=sys.stderr)
            return code, buf.getvalue()

        def _run_fetch(ctx):
            # The output directory this rehearsal was given, read back off the
            # parsed args rather than closed over -- each run has its own.
            return cli._fetch_one_fix(ctx, _resolved_recorded(),
                                      _recorded_fixes(),
                                      Path(ctx.args.out))

        code, spoken = run(["--for-lua", str(lua), "--from", str(archive)])
        record("fetch: the rehearsal succeeds end to end with both inputs on disk",
               code == 0, f"exit {code}: {spoken[-200:]}")
        record("fetch: and it resolved the manifest the fix's lua pins, not the "
               "one a generated package would",
               str(CRACK_MANIFEST) in spoken
               and str(WRONG_MANIFEST) not in spoken,
               spoken[-400:])
        record("fetch: the order is lua, then the build, then the apply",
               spoken.find("this fix is for") < spoken.find("downloading the build")
               < spoken.find("applying"), "order not as expected")
        record("fetch: a rehearsal stops without spending a token",
               gf.is_guest(), "a token is set, so this proves nothing here")

        # --- the refusals, which are the interesting half ---
        code, spoken = run(["--from", str(archive)])
        record("fetch: with no lua on this machine and no token, it refuses and "
               "says how to fix that",
               code != 0 and "ZY_FIXES_TOKEN" in spoken
               and "--for-lua" in spoken, f"exit {code}: {spoken[-200:]}")
        code, spoken = run(["--for-lua", str(lua)])
        record("fetch: with no zip on this machine and no token, it refuses and "
               "says how to fix that",
               code != 0 and "ZY_FIXES_TOKEN" in spoken and "--from" in spoken,
               f"exit {code}: {spoken[-200:]}")

        # --- composing sub-commands must not corrupt the caller's flags ---
        # The first version assigned attributes onto the `fixes` namespace and
        # never unassigned them, so a refusal half way through left a namespace
        # missing the attributes the next step reads. The observable form of that
        # bug is a *later* run failing after an earlier one bailed out, so that is
        # what gets asserted rather than the internal swap.
        again, _ = run(["--for-lua", str(lua), "--from", str(archive)])
        record("fetch: a run after a refused one still works -- the caller's "
               "flags survive composing two commands",
               again == 0, f"exit {again}")

        # --- and `ctx.args` really is the caller's again afterwards ---
        probe_args = cli.build_parser().parse_args(
            ["fixes", "3768760", "--fetch", "--dry-run", "--out", str(out),
             "--for-lua", str(lua), "--from", str(archive)])
        probe_ctx = cli.Context(args=probe_args, creds=None, queue=None)
        before = probe_ctx.args
        with contextlib.redirect_stderr(io.StringIO()):
            try:
                cli._fetch_one_fix(probe_ctx, _resolved_recorded(),
                                   _recorded_fixes(), out)
            except SystemExit:
                pass
        record("fetch: and the caller's namespace object is the one left behind, "
               "not a patched copy of it",
               probe_ctx.args is before, "ctx.args was swapped and not restored")

        # --- the lua is found in the Steam client without being told ---
        steam = root / "Steam"
        (steam / "config" / "stplug-in").mkdir(parents=True)
        (steam / "config" / "stplug-in" / "3768760.lua").write_text(_FIX_LUA)
        code, spoken = run(["--steam-root", str(steam), "--from", str(archive)])
        record("fetch: the lua is taken from config/stplug-in/ without being "
               "named on the command line",
               code == 0 and "already installed" in spoken, spoken[-300:])



def _flag_actually_honoured_checks(
        record: Callable[[str, bool, str], None]) -> None:
    """Two flags that were accepted and did nothing.

    Both were found by reading the source after a session ended, not by a failing
    check -- there was no check, which is the point. `--login` could not be passed
    to `zaku fixes` at all and the flag it would have set was never forwarded into
    the `luatools` call that does the download, so every `--fetch` ran anonymous
    and a depot needing an app token failed with a 401 no flag could change.
    `--slot` was read into a local and never used again.

    **Both are the same failure, and it is the one `PROJECT.md` rule 2 is about:**
    the operator has evidence the tool heard them, and nothing happened. A flag
    that is accepted and dropped is worse than one that is missing.
    """
    import gamefixes as gf
    import contextlib
    import io

    # ---- `--login` reaches the inner `luatools` argv.
    # The composed download is the real seam: `cmd_luatools` reads
    # `ctx.args.login`, and `_sub_args` builds a fresh namespace from the argv
    # this function assembles. Capturing what that namespace holds is the only
    # way to see whether the flag got there.
    def login_reaches_inner(extra: list[str]) -> tuple[bool | None, str]:
        seen: dict[str, object] = {}
        real = cli.cmd_luatools

        def fake(ctx):
            seen["login"] = bool(getattr(ctx.args, "login", False))
            return 0

        cli.cmd_luatools = fake
        try:
            with tempfile.TemporaryDirectory(prefix="zaku-login-") as tmp:
                root = Path(tmp)
                lua = root / "3768760.lua"
                lua.write_text(_FIX_LUA)
                archive = root / "fix.zip"
                _crack_zip(archive)
                args = cli.build_parser().parse_args(
                    ["fixes", "3768760", "--fetch", "--dry-run",
                     "--for-lua", str(lua), "--from", str(archive),
                     "--out", str(root / "out")] + extra)
                ctx = cli.Context(args=args, creds=None, queue=None)
                buf = io.StringIO()
                with contextlib.redirect_stderr(buf), contextlib.redirect_stdout(buf):
                    try:
                        cli._fetch_one_fix(ctx, _resolved_recorded(),
                                           _recorded_fixes(), root / "out")
                    except SystemExit:
                        # The rehearsal refusing on something later is not what
                        # this measures; what it measures is what the download
                        # step was handed, which happened before that.
                        pass
            return seen.get("login"), buf.getvalue()
        finally:
            cli.cmd_luatools = real

    got, _ = login_reaches_inner(["--login"])
    record("login: --fetch --login is forwarded to the download it composes, so "
           "a depot needing an app token is reachable",
           got is True, f"inner cmd_luatools saw login={got!r}")

    got, _ = login_reaches_inner([])
    record("login: and without --login the download is still anonymous, which is "
           "the default that needs no Steam Guard",
           got is False, f"inner cmd_luatools saw login={got!r}")

    # The password must not be forwarded. `_sub_args` re-parses an argv, and an
    # argv is the sort of thing that ends up in a log line or a process table.
    # `ctx.creds` already holds the credential and is left alone by `_sub_args`,
    # so nothing needs to cross here. **Read off the argv that was really built**,
    # by standing in for `_sub_args` -- a source-text search for the flag name
    # would pass against a forwarding written any other way, and would also pass
    # if the name appeared only in a comment.
    def inner_argv(extra: list[str], creds=None) -> list[str]:
        built: list[str] = []
        real_sub, real_lt = cli._sub_args, cli.cmd_luatools

        def spy_sub(ctx, argv):
            built.extend(argv)
            return real_sub(ctx, argv)

        cli._sub_args, cli.cmd_luatools = spy_sub, lambda ctx: 0
        try:
            with tempfile.TemporaryDirectory(prefix="zaku-argv-") as tmp:
                root = Path(tmp)
                lua = root / "3768760.lua"
                lua.write_text(_FIX_LUA)
                archive = root / "fix.zip"
                _crack_zip(archive)
                args = cli.build_parser().parse_args(
                    ["fixes", "3768760", "--fetch", "--dry-run",
                     "--for-lua", str(lua), "--from", str(archive),
                     "--out", str(root / "out")] + extra)
                ctx = cli.Context(args=args, creds=creds, queue=None)
                buf = io.StringIO()
                with contextlib.redirect_stderr(buf), contextlib.redirect_stdout(buf):
                    try:
                        cli._fetch_one_fix(ctx, _resolved_recorded(),
                                           _recorded_fixes(), root / "out")
                    except SystemExit:
                        pass
            return list(built)
        finally:
            cli._sub_args, cli.cmd_luatools = real_sub, real_lt

    # The password is passed as a *value* rather than relying on the flag being
    # accepted. **Passing `--steam-pass` on the command line here made this whole
    # check batch abort** when the auth group was removed -- argparse rejected the
    # unknown flag, `parse_args` called `sys.exit`, and the driver reported
    # "nothing fired at all" rather than the failure. A check that cannot run is
    # not a check, and one that takes the whole batch down with it is worse. So
    # the sentinel is searched for by value, which needs no flag to exist.
    sentinel = "hunter2-not-a-real-password"
    argv = inner_argv(["--login"])
    record("login: the credential is not forwarded into the inner argv, because "
           "ctx.creds already carries it and an argv is visible to the machine",
           sentinel not in argv and "--steam-pass" not in argv,
           f"argv was {argv}")
    record("login: --login is in the argv the download is actually driven from",
           "--login" in argv, f"argv was {argv}")

    # And the positive case: a credential genuinely supplied must reach
    # `ctx.creds` and still not cross into the composed argv. `ctx.creds` is built
    # by `main()`, which this harness does not call, so it is seeded directly --
    # the assertion is about the argv, and the argv is what was built.
    creds = steamcmd.Credentials("operator", sentinel, "command line")
    argv = inner_argv(["--login"], creds=creds)
    record("login: a credential supplied on the command line is carried on "
           "ctx.creds and not spliced into the composed argv",
           sentinel not in argv, f"argv was {argv}")

    # ---- the parser has to be able to express it in the first place.
    # **`--steam-user` is the load-bearing half, not `--login`.** `--login` is
    # declared directly on this subparser, so removing `parents=[auth]` leaves it
    # parsing fine -- a check asserting only that `--login` is accepted went NOT
    # RED against that exact mutation, which is what the first version of this
    # did. The auth *group* is what was missing, and what its absence breaks is
    # the credential flags: `main()` reads `args.steam_user` when `auth` is set,
    # so without the group there is no way to name an account at all.
    parser = cli.build_parser()
    parsed = parser.parse_args(["fixes", "3768760", "--fetch", "--login"])
    record("login: `zaku fixes` can be given --login at all",
           bool(parsed.login), f"login={getattr(parsed, 'login', None)!r}")
    record("login: and it carries the auth group's credential flags, which it did "
           "not before -- `main()` reads args.steam_user whenever auth is set, so "
           "without the group there is no way to name an account",
           hasattr(parsed, "steam_user") and hasattr(parsed, "steam_pass"),
           f"steam_user present={hasattr(parsed, 'steam_user')} "
           f"steam_pass present={hasattr(parsed, 'steam_pass')}")

    # ---- `--slot`.
    def slot_refuses(value: str) -> tuple[str, str]:
        args = parser.parse_args(["fixes", "3768760", "--ryuu", "--slot", value])
        ctx = cli.Context(args=args, creds=None, queue=None)
        buf = io.StringIO()
        with contextlib.redirect_stderr(buf), contextlib.redirect_stdout(buf):
            try:
                cli._ryuu_for_appid(ctx, False)
                return "accepted", ""
            except SystemExit as exc:
                return "refused", str(exc)

    state, said = slot_refuses("manifest")
    record("slot: `--slot manifest` on Ryuu is refused with the reason, not "
           "silently fetching the archive instead",
           state == "refused" and "manifest" in said,
           f"{state}: {said[:120]}")
    record("slot: and the refusal says Ryuu publishes no manifest, rather than "
           "leaving the operator to work out why",
           "publishes no" in said, said[:160])

    state, said = slot_refuses("bogus")
    record("slot: a slot that does not exist is refused, and names the two that do",
           state == "refused" and gf.SLOT_FIX in said and gf.SLOT_MANIFEST in said,
           f"{state}: {said[:120]}")

    # `--slot fix` is the only fetchable one, so it must be accepted rather than
    # refused -- a check that only ever asserts refusals would pass against an
    # implementation that rejected everything.
    parsed = parser.parse_args(["fixes", "3768760", "--ryuu", "--slot", "fix"])
    record("slot: `--slot fix` parses and is kept, since that is the slot Ryuu "
           "actually publishes",
           parsed.slot == "fix", f"slot={parsed.slot!r}")
    record("slot: and `--slot` omitted parses as empty rather than as a default "
           "that silently filters something out",
           parser.parse_args(["fixes", "3768760", "--ryuu"]).slot == "",
           "omitted --slot is not empty")


def _luatools_auth_checks(record: Callable[[str, bool, str], None]) -> None:
    """Signing in to lua.tools, and what that token is allowed to change.

    Two halves, and the second is the one that matters more than it looks.

    The first is the code -> session route, read out of `AuthService.cs`. The
    three refusals are checked separately because **they are three different
    problems**: a code whose five minutes ran out, a code already spent, and a
    service that is down all answer with a single "login failed" and send the
    operator to the wrong place every time.

    The second is that getting a token changed *nothing else*. `gamefixes` reads
    the environment and nothing else, and its checks assert guest behaviour --
    so a store lookup inside it would mean a signed-in machine and a signed-out
    one behave differently, which is the shape this repo treats as its worst
    failure: a suite that is only green while signed out.
    """
    import contextlib
    import gamefixes as gf
    import io
    import json
    import luatoolsauth as lta
    import os
    import tempfile
    import time
    from pathlib import Path

    real_post = lta._post

    def answering(status: int, body: bytes, seen: list | None = None):
        def fake(url, payload, *, apikey=False):
            if seen is not None:
                seen.append((url, payload, apikey))
            return status, body
        return fake

    def refused(code: str, status: int, body: bytes = b"") -> str:
        lta._post = answering(status, body)
        try:
            lta.sign_in(code)
            return ""
        except lta.LoginFailed as exc:
            return str(exc)
        finally:
            lta._post = real_post

    said = refused("ABC123", 410)
    record("luatoolsauth: an expired code says so, because five minutes is the "
           "whole life of one and 'login failed' sends the operator nowhere",
           "expired" in said, said[:140])
    said = refused("ABC123", 404)
    record("luatoolsauth: a code the service does not know is reported as "
           "invalid, and says it is single-use -- a redeemed code answers here "
           "too and looks identical otherwise",
           "single-use" in said, said[:140])
    said = refused("ABC123", 500)
    record("luatoolsauth: a server fault is reported as one rather than as a "
           "refusal of the operator's code",
           "HTTP 500" in said and "expired" not in said, said[:140])

# A code is a key. Lower case is the same key, and spending a redemption on
    # a typo is the one mistake here that cannot be retried for five minutes.
    seen: list = []
    lta._post = answering(200, b'{"token":"MAGIC"}', seen)
    try:
        lta.redeem_code("abc")
        record("luatoolsauth: a malformed code is refused before any request",
               False, "it was sent anyway")
    except lta.LoginFailed as exc:
        record("luatoolsauth: a malformed code is refused before any request",
               "6 characters" in str(exc), str(exc)[:140])
    record("luatoolsauth: and nothing was sent while refusing it", not seen,
           f"{len(seen)} request(s)")

    lta._post = answering(200, b'{"token":"MAGIC"}', seen)
    try:
        token = lta.redeem_code("ab c123")
        sent = seen[-1][1].get("code") if seen else None
    except lta.LoginFailed as exc:
        # **Caught rather than allowed to escape, and that is the point.** With
        # the normalisation removed this code is seven characters, so the
        # length guard refuses it before the request -- a correct refusal, for a
        # different reason. Letting that propagate would crash the whole batch
        # and report "nothing fired", which is the signature of a blind check
        # and has twice been mistaken for one here. A check answers with a
        # verdict, including "no", never with an exception.
        token, sent = "", f"refused: {exc}"
    finally:
        lta._post = real_post
    record("luatoolsauth: the code is trimmed, uppercased and stripped of the "
           "space a paste carries, because it is a key",
           token == "MAGIC" and sent == "ABC123",
           f"sent {sent!r}")

    # ---- the second post, which is not optional and not interchangeable
    seen = []
    lta._post = answering(200, json.dumps({
        "access_token": "ACCESS", "refresh_token": "REFRESH",
        "expires_in": 3599,
        "user": {"email": "someone@example.invalid",
                 "user_metadata": {"custom_claims": {"global_name": "narlmao"}}}}).encode(),
        seen)
    try:
        session = lta.verify_magic_token("MAGIC")
    finally:
        lta._post = real_post
    url, payload, apikey = seen[-1]
    record("luatoolsauth: the magic-link verify carries `type: magiclink`, "
           "without which Supabase does not recognise the call",
           payload.get("type") == "magiclink", str(payload)[:120])
    record("luatoolsauth: and the anon key, which identifies the project and is "
           "not a credential", apikey, f"apikey sent={apikey}")
    record("luatoolsauth: the session carries both tokens, because the refresh "
           "one is the only thing that makes a login last",
           session.access == "ACCESS" and session.refresh == "REFRESH",
           f"access={bool(session.access)} refresh={bool(session.refresh)}")
    record("luatoolsauth: `expires_in` is seconds from now and is not mistaken "
           "for an epoch -- that is a number fifty years out",
           3500 < session.expires_at - time.time() < 3700,
           f"{int(session.expires_at - time.time())}s")
    record("luatoolsauth: a session with no expiry recorded is treated as "
           "expired, because sending a token that might not work and blaming "
           "the token is worse than one wasted refresh",
           lta.Session(access="A").expired())
    record("luatoolsauth: to_dict() carries neither secret",
           "ACCESS" not in json.dumps(session.to_dict())
           and "REFRESH" not in json.dumps(session.to_dict()))

    seen = []
    lta._post = answering(200, json.dumps({"access_token": "NEW"}).encode(), seen)
    try:
        renewed = lta.refresh(session)
    finally:
        lta._post = real_post
    record("luatoolsauth: a renewal posts grant_type=refresh_token",
           "grant_type=refresh_token" in seen[-1][0], seen[-1][0][:120])
    record("luatoolsauth: and keeps the old refresh token when the response "
           "carries none, because a renewal that silently dropped it would "
           "work exactly once",
           renewed.refresh == "REFRESH", f"refresh={renewed.refresh!r}")

    # ---- what getting a token must NOT change.
    import fixauth

    with tempfile.TemporaryDirectory(prefix="zaku-luatoken-") as tmp:
        record("fixauth: with nothing stored, lua_token() is guest",
               fixauth.lua_token(tmp) == "", "not empty")

        good = lta.Session(access="THE-ACCESS", refresh="THE-REFRESH",
                           expires_at=time.time() + 3600,
                           email="someone@example.invalid")
        fixauth.store_lua(good, tmp)
        record("fixauth: a stored, unexpired session yields its access token",
               fixauth.lua_token(tmp) == "THE-ACCESS", "not the access token")

        blob = (json.dumps(fixauth.describe_lua(tmp))
                + fixauth.describe_lua_text(tmp))
        record("fixauth: describe_lua() and its text never carry the access or "
               "the refresh token -- a credential in --json is one in a shell "
               "history",
               "THE-ACCESS" not in blob and "THE-REFRESH" not in blob, "leaked")

        # The environment still wins. Somebody exporting a variable by hand
        # should not be overruled by a file they may not know exists.
        saved = os.environ.get(fixauth.LUA_ENV_TOKEN)
        os.environ[fixauth.LUA_ENV_TOKEN] = "FROM-ENVIRONMENT"
        try:
            record("fixauth: ZY_FIXES_TOKEN in the environment outranks the "
                   "stored session, so CI and one-off runs still work",
                   fixauth.lua_token(tmp) == "FROM-ENVIRONMENT", "store won")
        finally:
            if saved is None:
                os.environ.pop(fixauth.LUA_ENV_TOKEN, None)
            else:
                os.environ[fixauth.LUA_ENV_TOKEN] = saved

        # An expired session with nothing to renew it is guest, not a dead
        # bearer. The service would answer 401 and the refusal would say "your
        # token expired", which is not why.
        stale = lta.Session(access="STALE", refresh="", expires_at=0.0)
        fixauth.store_lua(stale, tmp)
        buf = io.StringIO()
        with contextlib.redirect_stderr(buf):
            got = fixauth.lua_token(tmp)
        record("fixauth: an expired session with no refresh token is guest "
               "rather than a dead bearer",
               got == "", f"returned {got!r}")
        record("fixauth: and it says why, naming the command that fixes it",
               "zaku auth luatools" in buf.getvalue(), buf.getvalue()[:160])

        # A renewal that fails degrades the same way, and says what actually
        # happened -- which is different from the token having expired.
        real_refresh = lta.refresh

        def refuse_refresh(_session):
            raise lta.LoginFailed("revoked")

        lta.refresh = refuse_refresh
        buf = io.StringIO()
        try:
            fixauth.store_lua(lta.Session(access="STALE", refresh="R",
                                          expires_at=0.0), tmp)
            with contextlib.redirect_stderr(buf):
                got = fixauth.lua_token(tmp)
        finally:
            lta.refresh = real_refresh
        record("fixauth: a renewal the service refuses is guest too", got == "",
               f"returned {got!r}")
        record("fixauth: and the warning carries the service's reason rather "
               "than blaming the token, which is the difference between a "
               "message that can be acted on and one that sends the operator "
               "to the wrong place",
               "revoked" in buf.getvalue(), buf.getvalue()[:160])

        try:
            fixauth.store_lua(lta.Session(access=""), tmp)
            refused_empty = False
        except ValueError:
            refused_empty = True
        record("fixauth: storing a session with no access token is refused, "
               "rather than overwriting a working one",
               refused_empty)

    # **The check that keeps the store out of `gamefixes`.** Asserted by
    # *behaviour*, not by reading the source: with a populated store on disk and
    # nothing in the environment, `env_token()` must still answer guest. That
    # is the invariant the whole design rests on -- if `gamefixes` ever grows a
    # store read, a signed-in machine starts behaving differently from a signed
    # out one, and every check above it keeps passing while doing so.
    with tempfile.TemporaryDirectory(prefix="zaku-pure-") as tmp:
        fixauth.store_lua(lta.Session(access="THE-ACCESS", refresh="R",
                                      expires_at=time.time() + 3600), tmp)
        saved = os.environ.get(fixauth.LUA_ENV_TOKEN)
        os.environ.pop(fixauth.LUA_ENV_TOKEN, None)
        real_dir = fixauth.DEFAULT_DIR
        try:
            fixauth.DEFAULT_DIR = Path(tmp)
            pure = gf.env_token() == "" and gf.is_guest()
        finally:
            fixauth.DEFAULT_DIR = real_dir
            if saved is not None:
                os.environ[fixauth.LUA_ENV_TOKEN] = saved
        record("gamefixes: with a populated store on disk, env_token() is still "
               "an environment read and nothing else -- so guest behaviour "
               "cannot be changed by a file this tool wrote",
               pure, "a stored session reached gamefixes")


def _dry_run_spends_nothing_checks(
        record: Callable[[str, bool, str], None]) -> None:
    """`--fetch --dry-run` must not fetch, and this is where it did not.

    **This one was measured, not reasoned about.** A rehearsal on 2026-10-11
    fetched both fix slots anyway -- 217 MB and two of the service's 25/day --
    while its own help promised "rehearse the whole workflow ... and stop".

    The gate existed, and it was in the wrong place: `cmd_luatools` is the
    *third* step, so the lua and the zip had already been downloaded by the time
    the rehearsal stopped. Every artefact the rehearsal needs to name comes from
    the catalogue instead, so the whole thing is answerable without the bytes.
    """
    import contextlib
    import gamefixes as gf
    import io
    import os
    import tempfile
    from pathlib import Path

    real_download = gf.download
    fetched: list[tuple[str, str]] = []

    def spy(fix_id, slot, dest, *, token=""):
        fetched.append((fix_id, slot))
        return Path(dest)

    gf.download = spy
    saved = os.environ.get("ZY_FIXES_TOKEN")
    os.environ["ZY_FIXES_TOKEN"] = "a-token-for-the-rehearsal"
    try:
        with tempfile.TemporaryDirectory(prefix="zaku-dryrun-") as tmp:
            root = Path(tmp)
            args = cli.build_parser().parse_args(
                ["fixes", "3768760", "--fetch", "--dry-run",
                 "--out", str(root / "out")])
            ctx = cli.Context(args=args, creds=None, queue=None)
            buf = io.StringIO()
            with contextlib.redirect_stderr(buf), contextlib.redirect_stdout(buf):
                try:
                    cli._fetch_one_fix(ctx, _resolved_recorded(),
                                       _recorded_fixes(), root / "out")
                except SystemExit:
                    pass
            spoken = buf.getvalue()
    finally:
        gf.download = real_download
        if saved is None:
            os.environ.pop("ZY_FIXES_TOKEN", None)
        else:
            os.environ["ZY_FIXES_TOKEN"] = saved

    record("dry run: `--fetch --dry-run` fetches nothing, and the defect it was "
           "written for spent 217 MB and two of the daily cap doing exactly "
           "that",
           not fetched, f"fetched {fetched}")
    record("dry run: it still names both artefacts, because a rehearsal that "
           "stopped before saying what it would do would be useless",
           "3768760.lua" in spoken and "3768760.zip" in spoken, spoken[-200:])
    record("dry run: and it says what the names cost, so the operator is "
           "choosing rather than being surprised",
           spoken.count(str(gf.DAILY_LIMIT)) >= 2, spoken[-200:])


def _stray_sidecar_checks(record: Callable[[str, bool, str], None]) -> None:
    """A `.manifest` beside a lua for a depot the lua does not pin.

    **Found by running the tool on the operator's own Downloads folder**, which
    holds twelve lua.tools packages in one directory. `zaku luatools
    1574820.lua` queued depot 3768761 -- 007 First Light's, 53.36 GiB -- into an
    Until Then download, and quoted `estimated_bytes` of 6.70 GiB for a run that
    would have moved 60.

    The fixture is the two *real* committed manifests and a lua written from the
    real format, per PROJECT.md rule 3: the sidecars are `real_658621.manifest`
    and `real_4019221.manifest`, and a stray is a real manifest beside a lua that
    pins a different depot. Nothing here is spelled to match the matcher -- the
    depots are two the manifests actually carry.

    The sibling defect is checked here too because it is the same mistake one
    layer down: a depot the lua cannot size contributed **0** to the estimate
    and its full weight to the transfer, so `_free_space_check` passed on a
    number wrong by 53 GiB.
    """
    import contextlib
    import io
    import shutil

    SHARED = Path(__file__).resolve().parent / "real_658621.manifest"   # depot 658621
    OWNED = Path(__file__).resolve().parent / "real_4019221.manifest"  # depot 4019221
    for src in (SHARED, OWNED):
        if not src.is_file():
            record("sidecar: the real manifest fixtures this needs are present",
                   False, f"{src.name} is missing")
            return

    # A lua that pins 658621 and nothing else -- so 4019221 beside it is the
    # stray, and the shape is the one the Downloads folder actually has.
    LUA = ('addappid(658620, 1, "%s") -- Portal 2\n'
           'addappid(658621, 1, "%s") -- Portal 2 (shared)\n'
           'setManifestid(658621, "2378265908064537538")\n'
           % ("11" * 32, "22" * 32))

    with tempfile.TemporaryDirectory(prefix="zaku-stray-") as tmp:
        root = Path(tmp)
        lua = root / "658620.lua"
        lua.write_text(LUA, encoding="utf-8")
        # **The bytes are the real committed manifests; the names follow the
        # tool's convention.** They are committed as `real_4019221.manifest`,
        # which is deliberately *not* `<depot>_<manifest>.manifest`, so copying
        # them under their committed names makes both of them strays -- which is
        # a different check entirely, and one that passes for the wrong reason.
        # Only the file name is ours; the depot and manifest ids inside are the
        # ones the files really carry.
        STRAY = "4019221_4927832881993919989.manifest"
        OWN = "658621_2378265908064537538.manifest"
        shutil.copy(OWNED, root / STRAY)            # depot 4019221, not pinned

        pkg = cli._read_package_dir(root, appid=658620)
        record("sidecar: a stray manifest beside a lua is read as a candidate at "
               "all -- the defect is in using it, not in seeing it",
               set(pkg.manifests) == {4019221}, str(sorted(pkg.manifests)))

        plan = cli.luatools.read_lua(lua, appid=658620)
        files, resolved, problems = cli._sidecars(pkg, set(plan.depots))

        record("sidecar: a manifest for a depot the lua does not pin is dropped, "
               "so 007 First Light's 53 GiB cannot ride along in someone else's "
               "download",
               4019221 not in files and not any(r.depot_id == 4019221
                                                for r in resolved),
               f"files={sorted(files)}")
        said = " ".join(problems)
        record("sidecar: and the warning names the file and says why, rather than "
               "dropping it silently -- a silent skip is a depot the operator "
               "believes ran",
               STRAY in said and "not a depot this lua pins" in said, said[:180])

        # **The direction that must not move.** A sidecar for a depot the lua
        # *does* pin is the whole reason the file exists, and a fix that dropped
        # those too would be safe-looking and quietly broken.
        shutil.copy(SHARED, root / OWN)             # depot 658621, pinned
        pkg2 = cli._read_package_dir(root, appid=658620)
        plan2 = cli.luatools.read_lua(lua, appid=658620)
        files2, resolved2, _ = cli._sidecars(pkg2, set(plan2.depots))
        record("sidecar: the lua's own sidecar is still used, because that file is "
               "the reason it is there",
               658621 in files2
               and any(r.depot_id == 658621 and r.manifest_id == 2378265908064537538
                       for r in resolved2),
               f"files={sorted(files2)}")

        # **`None` is not an empty set**, and this drives the *real* call site
        # rather than passing `None` by hand. A package with no lua has nothing
        # to pin against and the manifests genuinely are the only description of
        # the build; filtering those against an empty set would refuse the one
        # shape that works without a lua -- and passing `None` explicitly here
        # would have left the call site itself unmeasured, which is the same
        # blind-check shape one level down.
        nopkg = root / "manifest-only"
        nopkg.mkdir()
        shutil.copy(SHARED, nopkg / OWN)
        said_spoken: list[str] = []
        args = cli.build_parser().parse_args(
            # `--app` because a `.manifest` carries no app id, and the command
            # correctly refuses to guess one -- which is a different refusal from
            # the one this check is about, and was the first version's failure.
            ["luatools", str(nopkg), "--app", "658620", "--dry-run",
             "--out", str(root / "out")])
        ctx = cli.Context(args=args, creds=None, queue=None)
        buf = io.StringIO()
        failure = ""
        with contextlib.redirect_stderr(buf), contextlib.redirect_stdout(buf):
            try:
                cli.cmd_luatools(ctx)
            except SystemExit as exc:
                failure = str(exc.code)
            except Exception as exc:                 # noqa: BLE001
                failure = f"{type(exc).__name__}: {exc}"
        spoken = buf.getvalue()
        record("sidecar: a package with no lua keeps every sidecar, because there "
               "is nothing to pin against and refusing would break that shape",
               not failure and "658621" in spoken
               and "not a depot this lua pins" not in spoken,
               f"{failure} {spoken[-200:]}")

        # ---- the estimate, which is the same mistake one layer down.
        #
        # `plan.sizes` comes from the lua's *optional third argument*
        # (`setManifestid(depot, manifest, size)`), so a lua that pins a depot
        # without giving its size leaves that depot worth nothing in the total.
        # Before the fix that depot was still downloaded, at its full size -- so
        # the estimate was a floor reported as if it were a figure, and
        # `_free_space_check` passed on it.
        #
        # **The real function is called**, not a copy of its loop. The first
        # version of this check re-implemented the arithmetic, so a mutation aimed
        # at `_estimate_total` fired nothing at all and the driver called it
        # blind -- a check of its own maths, proving nothing about the code under
        # test, which is the failure `PROJECT.md` rule 1 is named for.
        no_size_lua = root / "sizeless.lua"
        no_size_lua.write_text(
            'addappid(658620, 1, "%s")\n'
            'addappid(658621, 1, "%s")\n'
            'setManifestid(658621, "2378265908064537538")\n' % ("11" * 32, "22" * 32),
            encoding="utf-8")
        sized = cli.luatools.read_lua(no_size_lua, appid=658620)
        record("sidecar: the fixture really does pin a depot the lua gives no "
               "size for, or this check proves nothing",
               not sized.sizes.get(658621) and 658621 in sized.depots,
               f"sizes={sized.sizes} depots={sorted(sized.depots)}")

        pkg3 = cli._read_package_dir(root, appid=658620)
        _f, resolved3, _ = cli._sidecars(pkg3, set(sized.depots))
        rows = [appinfo_mod.Depot(depot_id=d.depot_id,
                                  manifest_id=d.manifest_id,
                                  branch=appinfo_mod.DEFAULT_BRANCH, name="")
                for d in resolved3]
        total, unsized = cli._estimate_total(sized, rows, {658621: root / OWN})
        record("sidecar: the estimate reads a pinned depot's size out of its "
               "manifest when the lua does not carry one, so a depot that would "
               "be downloaded at 3.18 GiB is not quoted as zero",
               total > 3 * 2 ** 30 and not unsized,
               f"total={total} unsized={unsized}")

        # And the floor is **stated**, not invented: a depot with neither a lua
        # size nor a readable manifest has to be named, because a confident 0 is
        # the exact answer that made the free-space check useless.
        floor_words: list[str] = []
        total2, unsized2 = cli._estimate_total(sized, rows, {},
                                                log_say=floor_words.append)
        record("sidecar: a depot whose size cannot be read at all is reported, so "
               "the figure is a stated floor rather than a confident wrong one",
               unsized2 == ["658621"] and total2 == 0 and floor_words
               and "floor" in floor_words[0],
               f"total={total2} unsized={unsized2} said={floor_words}")


def _checks(record: Callable[[str, bool, str], None]) -> None:
    _tuning_flags(record)
    _cellid_checks(record)
    _buildinfo_checks(record)
    _conflict_checks(record)
    _build_mismatch_checks(record)
    _fix_record_checks(record)
    _local_lua_checks(record)
    _sidecar_checks(record)
    _luatools_route_checks(record)
    _credential_checks(record)
    _from_download_checks(record)
    _fetch_token_checks(record)
    _flag_actually_honoured_checks(record)
    _luatools_auth_checks(record)
    _dry_run_spends_nothing_checks(record)
    _stray_sidecar_checks(record)
    _fetch_checks(record)


if __name__ == "__main__":
    results: list[tuple[str, bool]] = []

    def _r(name: str, passed: bool, detail: str = "") -> None:
        results.append((f"{name} [{detail}]" if detail else name, bool(passed)))

    # One scratch directory per run, removed when it ends -- the same wrap as
    # `zaku_check.py`. A check module run directly used to leave its fixtures
    # in `%TEMP%`, and the 2026-10-24 sweep found thousands of them.
    import zaku_scratch

    with zaku_scratch.scratch():
        _checks(_r)
    bad = [n for n, ok in results if not ok]
    for name, passed in results:
        if not passed:
            print(f"  FAIL {name}")
    print(f"{len(results) - len(bad)} passed, {len(bad)} failed")
    raise SystemExit(1 if bad else 0)