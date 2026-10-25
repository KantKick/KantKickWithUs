"""Checks for the optional PICS route and the app-info seam that uses it.

Its own file for the reason `fixes_check.py` and `buildinfo_check.py` are: a
different subject, and `zaku_check.py` is already one long `run()`. The count
lands in `zaku_check.py`'s total either way.

**Nothing here talks to Valve.** `fetch_text` takes a client factory, so the two
paths that matter -- a client that answers and a package that is not installed --
are both exercised with no network, no credentials and no `steam` package. A
route that can only be tested by contacting a CM is a route that is tested never.

Every check is written to fail when the behaviour is removed. The two that would
otherwise pass by accident are called out where they sit: `logout` in a `finally`
(a client left connected keeps the interpreter alive, which no other check would
notice) and the escape table (a name with a quote parses as *something* either
way, so the check compares the round trip, not the parse).
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path
from typing import Any, Callable

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import appinfo as appinfo_mod                # noqa: E402
import log as log_mod                         # noqa: E402
import steamcmd                               # noqa: E402
import steamcmd_pics                          # noqa: E402
import zakuro_cli as cli                      # noqa: E402


def _body() -> dict[str, Any]:
    """A PICS app info body, shaped like a real one.

    Copied in shape from `api.steamcmd.net/v1/info/480` and `.../658620`, read on
    2026-10-24: a depot's OS list lives under **`config`**, not at the depot's top
    level, and its manifests are nested one branch deeper. Getting that shape
    wrong here would make the renderer look correct against a fixture nobody
    could have produced.
    """
    return {
        "appid": "658620",
        "common": {"name": "BGI.exe", "type": "Game", "buildid": "1234567",
                    "oslist": "windows"},
        "config": {"installdir": "BGI"},
        "depots": {
            "branches": {
                "public": {"buildid": "1234567", "timeupdated": "1700000000"},
                "previous": {"buildid": "999000", "description": "older build"},
            },
            "658621": {
                "name": "BGI Content",
                "config": {"oslist": "windows", "language": "english"},
                "manifests": {
                    "public": {"gid": "2378265908064537538",
                                "size": "1342608", "download": "1200000"},
                    "previous": {"gid": "2378265908064537000",
                                  "size": "1342600", "download": "1199999"},
                },
            },
            "658622": {
                "name": "BGI Linux",
                "config": {"oslist": "linux"},
                "manifests": {"public": {"gid": "4927832881993919989",
                                          "size": "999", "download": "999"}},
            },
        },
    }


class _FakeClient:
    """A PICS client that answers from a dict, so no CM is contacted.

    Records what it was asked to do, because the two facts worth asserting are
    about the *shape of the call* -- it logged in, and it logged out.
    """

    def __init__(self, answer: Any = None, *, fail: str = "") -> None:
        self.answer = answer
        self.fail = fail
        self.logged_in = False
        self.logged_out = False

    def anonymous_login(self) -> None:
        if self.fail == "login":
            raise RuntimeError("CM unreachable")
        self.logged_in = True

    def get_product_info(self, apps: Any = (), timeout: Any = None) -> Any:
        if self.fail == "request":
            raise RuntimeError("job timed out")
        return self.answer

    def logout(self) -> None:
        self.logged_out = True


def _answer(body: Any) -> dict[str, Any]:
    return {"apps": {658620: body}, "packages": {}}


def _context() -> Any:
    """A `Context` with nothing in it but the attributes `load_appinfo` reads."""
    return cli.Context(args=argparse.Namespace(out="", steam_home=""),
                       creds=None, queue=None)


def _render_checks(record: Callable[[str, bool, str], None]) -> None:
    """The renderer, against the parser that consumes it."""
    text = steamcmd_pics.render(_body(), appid=658620)
    info = appinfo_mod.parse_app_info_print(text, 658620)

    record("pics: the rendered text parses as app info", info is not None,
           "" if info is None else f"source={info.source}")
    if info is None:
        return

    record("pics: the app id survives the round trip", info.appid == 658620,
           f"appid={info.appid}")
    record("pics: so does the name", info.name == "BGI.exe", f"name={info.name!r}")
    record("pics: and the type and install dir",
           info.type == "Game" and info.installdir == "BGI",
           f"type={info.type!r} installdir={info.installdir!r}")
    record("pics: and the build id, as a number", info.buildid == 1234567,
           f"buildid={info.buildid!r}")
    record("pics: both branches are found, in the order they appear",
           info.branches[:2] == ["public", "previous"], f"{info.branches}")
    record("pics: both depots are found, and neither is a branch",
           sorted({d.depot_id for d in info.depots}) == [658621, 658622],
           f"{sorted({d.depot_id for d in info.depots})}")
    # The bug this pair exists for, and the one the live run found on app 480:
    # the modern manifest block names its fields (`gid`, `size`, `download`), so
    # reading it as a counter map produced one depot per *field*, with a size and
    # a download count standing in for manifest ids. Counting unique depot ids
    # cannot see that; counting entries and naming the ids can.
    record("pics: one entry per depot and branch, not one per manifest field",
           len(info.depots) == 3, f"{len(info.depots)} entries")
    record("pics: no size or download figure is read as a manifest id",
           sorted(d.manifest_id for d in info.depots) == sorted([
               2378265908064537538, 2378265908064537000, 4927832881993919989]),
           f"{[d.manifest_id for d in info.depots]}")
    record("pics: a named manifest brings its size with it",
           any(d.maxsize == 1342608 for d in info.depots),
           f"{[d.maxsize for d in info.depots]}")
    # Renderer fidelity, not parser behaviour: a depot's OS list sits under
    # `config` in a real dump, and `parse_depots` reads the depot's top level, so
    # what this asserts is that the block reached the text unchanged. The parser
    # gap is a separate item -- see PORTING.md's `osarch`/language row, which now
    # carries the same correction for `oslist` itself.
    record("pics: a depot's config block reaches the text unchanged",
           '"oslist"\t\t"windows"' in text and '"language"\t\t"english"' in text,
           "config.oslist or config.language missing from the render")

    # The header is what `loads_blocks` uses to pick an app out of a multi-app
    # dump. Without it the block is unnamed and a dump of five apps collapses.
    record("pics: the dump is headed 'AppID <id> \"<name>\"'",
           text.startswith('AppID 658620 "BGI.exe"'), text.splitlines()[0])

    # --- escaping. A quote and a backslash are the two characters `vdf` treats
    # specially; the round trip is the assertion, because the parse succeeds
    # either way -- with a truncated name.
    awkward = 'Half-Life 2: "Episode" \\ test'
    odd = _body()
    odd["common"]["name"] = awkward
    odd_info = appinfo_mod.parse_app_info_print(
        steamcmd_pics.render(odd, appid=658620), 658620)
    record("pics: a name with a quote and a backslash round-trips intact",
           odd_info is not None and odd_info.name == awkward,
           repr("" if odd_info is None else odd_info.name))

    spaced = _body()
    spaced["common"]["name"] = "two\nlines\tand a tab"
    spaced_info = appinfo_mod.parse_app_info_print(
        steamcmd_pics.render(spaced, appid=658620), 658620)
    record("pics: a newline in a value does not end the entry",
           spaced_info is not None and spaced_info.name == "two\nlines\tand a tab",
           repr("" if spaced_info is None else spaced_info.name))


def _body_checks(record: Callable[[str, bool, str], None]) -> None:
    """What counts as an answer, and what counts as a refusal."""
    # Metadata that comes back with a *successful* answer. `_missing_token` is
    # not in this set on purpose: it is a refusal, and it is checked below.
    body = _body()
    body["_change_number"] = "42"
    body["_sha"] = "ab" * 20
    body["_size"] = "123"

    public = steamcmd_pics._public_body(_answer(body), 658620)
    record("pics: response metadata is not rendered as app fields",
           not [key for key in public if str(key).startswith("_")],
           f"{[key for key in public if str(key).startswith('_')]}")
    record("pics: and the app's own keys survive the strip",
           public.get("appid") == "658620")

    missing_token = _body()
    missing_token["_missing_token"] = True
    try:
        steamcmd_pics._public_body(_answer(missing_token), 658620)
        refused, why = False, ""
    except steamcmd_pics.PicsRefused as exc:
        refused, why = True, str(exc)
    record("pics: an app that needs an access token is refused", refused)
    record("pics: and the refusal names the token, not the app id",
           "access token" in why, why[:80])

    try:
        steamcmd_pics._public_body({"apps": {}}, 658620)
        absent, absent_why = False, ""
    except steamcmd_pics.PicsRefused as exc:
        absent, absent_why = True, str(exc)
    record("pics: an app with no info at all is refused", absent)
    record("pics: and that refusal says the metadata is probably not public",
           "not public" in absent_why, absent_why[:80])

    record("pics: a body is looked up by int and by string key",
           steamcmd_pics._public_body({"apps": {"658620": {"appid": "1"}}},
                                      658620).get("appid") == "1")


def _fetch_checks(record: Callable[[str, bool, str], None]) -> None:
    """`fetch_text` and `fetch`, driven through an injected client."""
    client = _FakeClient(_answer(_body()))
    text = steamcmd_pics.fetch_text(658620, client_factory=lambda: client)
    record("pics: fetch_text renders an answer",
           text.startswith('AppID 658620 "'), text.splitlines()[0])

    # The one that would pass by accident: an unclosed CM session leaves a
    # websocket thread behind, and nothing else in the suite would notice.
    record("pics: the session is closed even on success", client.logged_out)
    record("pics: and it logged in anonymously first", client.logged_in)

    failed = _FakeClient(_answer(_body()), fail="request")
    try:
        steamcmd_pics.fetch_text(658620, client_factory=lambda: failed)
        raised, why = False, ""
    except steamcmd_pics.PicsRefused as exc:
        raised, why = True, str(exc)
    record("pics: a failed request is a refusal with the app id in it",
           raised and "658620" in why, why[:80])
    record("pics: and the session is closed on that path too", failed.logged_out)

    no_login = _FakeClient(_answer(_body()), fail="login")
    try:
        steamcmd_pics.fetch_text(658620, client_factory=lambda: no_login)
        login_raised = False
    except steamcmd_pics.PicsRefused:
        login_raised = True
    record("pics: a failed login is a refusal, not a traceback", login_raised)
    record("pics: and that path closes the session as well",
           no_login.logged_out)

    info = steamcmd_pics.fetch(658620, client_factory=lambda: _FakeClient(
        _answer(_body())))
    record("pics: fetch reports where the answer came from",
           info.source == "pics (anonymous)", f"source={info.source!r}")
    record("pics: and returns the same app the text described",
           info.appid == 658620 and info.name == "BGI.exe" and len(info.depots) >= 2,
           f"{len(info.depots)} depots")

    try:
        steamcmd_pics.fetch_text(0, client_factory=lambda: _FakeClient({}))
        zero_raised = False
    except ValueError:
        zero_raised = True
    record("pics: app id 0 is refused before any connection", zero_raised)

    try:
        steamcmd_pics.fetch_text(658620, client_factory=lambda: (_ for _ in ()).throw(
            steamcmd_pics.PicsUnavailable("no package")))
        unavailable = False
    except steamcmd_pics.PicsUnavailable:
        unavailable = True
    record("pics: a missing package surfaces as PicsUnavailable, not ImportError",
           unavailable)

    record("pics: available() answers a bool without raising",
           isinstance(steamcmd_pics.available(), bool))

    # `available()` has to mean "the client is importable", not "the `steam`
    # package is on disk": a bare install leaves `eventemitter` and `gevent`
    # behind, and a one-name check answers yes on an installation where every
    # call fails.
    real_spec = steamcmd_pics.find_spec
    try:
        steamcmd_pics.find_spec = lambda name: (None if name == "gevent"
                                                else real_spec(name))
        half_installed = steamcmd_pics.available()
    finally:
        steamcmd_pics.find_spec = real_spec
    record("pics: available() is false when a client dependency is missing",
           half_installed is False, f"available()={half_installed}")

    # The older counter form still has to work: `maxsize` lives on the depot and
    # the manifest is the *value* under a numeric key. Fixing the named form must
    # not have broken the shape every older dump still uses.
    legacy = appinfo_mod.parse_depots({
        "1001": {"name": "Old", "maxsize": "123",
                 "manifests": {"public": {"0": "999"}}},
    })
    record("parsedepots: the counter form still yields one depot",
           len(legacy) == 1 and legacy[0].manifest_id == 999 and legacy[0].maxsize == 123,
           f"{[(d.manifest_id, d.maxsize) for d in legacy]}")


def _seam_checks(record: Callable[[str, bool, str], None]) -> None:
    """`load_appinfo`: steamcmd first, PICS as the fallback, env override."""
    real_discover = steamcmd.discover
    real_fetch = steamcmd_pics.fetch
    real_env = os.environ.get("ZC_APPINFO")
    # `load_appinfo` notes where the answer came from, which is right in a run and
    # noise in a check suite that calls it eight times.
    was_quiet = log_mod.quiet()
    log_mod.set_quiet(True)
    ctx = _context()
    tried: list[str] = []

    def _info(name: str) -> appinfo_mod.AppInfo:
        made = appinfo_mod.AppInfo(appid=658620, name=name)
        made.source = name
        return made

    def _discover(*_a: Any, **_k: Any) -> appinfo_mod.AppInfo:
        tried.append("steamcmd")
        return _info("steamcmd")

    def _discover_missing(*_a: Any, **_k: Any) -> appinfo_mod.AppInfo:
        tried.append("steamcmd")
        raise steamcmd.SteamCmdMissing("cannot run steamcmd: not installed")

    def _discover_refused(*_a: Any, **_k: Any) -> appinfo_mod.AppInfo:
        tried.append("steamcmd")
        raise steamcmd.SteamCmdRefused("steamcmd has no app info for 658620")

    def _pics(*_a: Any, **_k: Any) -> appinfo_mod.AppInfo:
        tried.append("pics")
        return _info("pics")

    def _pics_missing(*_a: Any, **_k: Any) -> appinfo_mod.AppInfo:
        tried.append("pics")
        raise steamcmd_pics.PicsUnavailable("PICS needs the `steam` package")

    def _run(discover: Any, pics: Any, env: str | None = None) -> tuple[Any, str]:
        steamcmd.discover = discover
        steamcmd_pics.fetch = pics
        if env is None:
            os.environ.pop("ZC_APPINFO", None)
        else:
            os.environ["ZC_APPINFO"] = env
        tried.clear()
        try:
            return cli.load_appinfo(ctx, 658620), ""
        except SystemExit as exc:
            return None, str(exc.code if hasattr(exc, "code") else exc)

    try:
        got, _ = _run(_discover, _pics)
        record("appinfo: steamcmd is still the first route", tried == ["steamcmd"],
               f"{tried}")
        record("appinfo: and its answer is what comes back",
               got is not None and got.name == "steamcmd")

        got, _ = _run(_discover_missing, _pics)
        record("appinfo: a missing steamcmd falls back to PICS",
               tried == ["steamcmd", "pics"], f"{tried}")
        record("appinfo: and PICS's answer is what comes back",
               got is not None and got.name == "pics")

        got, _ = _run(_discover_refused, _pics)
        record("appinfo: a steamcmd refusal is not retried over PICS",
               tried == ["steamcmd"], f"{tried}")
        record("appinfo: and the refusal is the error the user sees",
               got is None, "an AppInfo was returned for a refused app")

        got, _ = _run(_discover_missing, _pics_missing)
        record("appinfo: with neither route the run stops", got is None)
        record("appinfo: and says what is missing from both",
               "steamcmd" in _ and "steam" in _, _[:100])

        # `_run` catches `SystemExit` and hands back its message, so the message
        # is the assertion: a typo'd value has to name the values it accepts.
        got, why = _run(_discover, _pics, env="pic")
        record("appinfo: a bad ZC_APPINFO stops the run before either route",
               got is None and tried == [], f"{got!r} / {tried}")
        record("appinfo: and the message lists what is accepted",
               "auto" in why and "pics" in why and "ZC_APPINFO" in why, why[:90])

        got, why = _run(_discover_missing, _pics, env="steamcmd")
        record("appinfo: ZC_APPINFO=steamcmd refuses the fallback", got is None,
               why[:80])
        record("appinfo: and never asks PICS", tried == ["steamcmd"], f"{tried}")

        got, _ = _run(_discover, _pics, env="pics")
        record("appinfo: ZC_APPINFO=pics skips steamcmd entirely", tried == ["pics"],
               f"{tried}")
        record("appinfo: and returns the PICS answer",
               got is not None and got.name == "pics")
    finally:
        steamcmd.discover = real_discover
        steamcmd_pics.fetch = real_fetch
        log_mod.set_quiet(was_quiet)
        if real_env is None:
            os.environ.pop("ZC_APPINFO", None)
        else:
            os.environ["ZC_APPINFO"] = real_env


def _layout_checks(record: Callable[[str, bool, str], None]) -> None:
    """Where a real dump puts `oslist` and `buildid`, and what happens when it does not.

    Both fields were being read from `common`/the depot's top level, which is where
    older dumps put them. App 480's live answer, 2026-10-24, has neither: the
    depot carries `config/oslist` and the branch carries `buildid`. The pairs below
    are old-shape and new-shape, so a fix for one cannot quietly drop the other.
    """
    def parsed(body: dict[str, Any]) -> Any:
        return appinfo_mod.parse_app_info_print(
            steamcmd_pics.render(body, appid=480), 480)

    modern = {
        "appid": "480",
        "common": {"name": "Spacewar", "type": "Game"},
        "depots": {
            "branches": {"public": {"buildid": "3538192"}},
            "481": {"config": {"oslist": "windows,linux"},
                     "manifests": {"public": {"gid": "3183503801510301321",
                                               "size": "1906055"}}},
        },
    }
    info = parsed(modern)
    record("appinfo: oslist is read from the depot's config block",
           info is not None and [d.oslist for d in info.depots] == ["windows,linux"],
           f"{[d.oslist for d in info.depots]}")
    record("appinfo: and a linux config.oslist makes the depot linux",
           info is not None and all(d.is_linux for d in info.depots),
           f"{[d.is_linux for d in info.depots]}")
    record("appinfo: buildid is read from depots/branches/public",
           info is not None and info.buildid == 3538192, f"{info.buildid}")

    legacy = {
        "appid": "480",
        "common": {"name": "Spacewar", "buildid": "999"},
        "depots": {
            "branches": {"public": {"buildid": "3538192"}},
            "1100": {"oslist": "windows",
                      "manifests": {"public": {"0": "3183503801510301321"}}},
        },
    }
    info = parsed(legacy)
    record("appinfo: a depot's own oslist still wins over config's",
           info is not None and [d.oslist for d in info.depots] == ["windows"],
           f"{[d.oslist for d in info.depots]}")
    record("appinfo: common.buildid still wins over the branch's",
           info is not None and info.buildid == 999, f"{info.buildid}")

    bare = {"appid": "480", "common": {"name": "Spacewar"},
            "depots": {"1100": {"manifests": {"public": {"0": "42"}}}}}
    info = parsed(bare)
    record("appinfo: with neither home the buildid is 0, not an exception",
           info is not None and info.buildid == 0, f"{info.buildid}")
    record("appinfo: and an unknown platform stays unknown",
           info is not None and info.depots and info.depots[0].oslist_unknown,
           f"{[d.oslist_unknown for d in info.depots]}")


def _checks(record: Callable[[str, bool, str], None]) -> None:
    _render_checks(record)
    _body_checks(record)
    _fetch_checks(record)
    _layout_checks(record)
    _seam_checks(record)


if __name__ == "__main__":
    results: list[tuple[str, bool]] = []

    def _r(name: str, passed: bool, detail: str = "") -> None:
        results.append((f"{name} [{detail}]" if detail else name, bool(passed)))

    # Same wrap as `zaku_check.py`: a check module run directly must not leave
    # its fixtures in `%TEMP%` -- see `zaku_scratch`'s docstring and the sweep of
    # 2026-10-24.
    import zaku_scratch

    with zaku_scratch.scratch():
        _checks(_r)
    bad = [name for name, ok in results if not ok]
    for name, passed in results:
        if not passed:
            print(f"  FAIL {name}")
    print(f"{len(results) - len(bad)} passed, {len(bad)} failed")
    raise SystemExit(1 if bad else 0)
