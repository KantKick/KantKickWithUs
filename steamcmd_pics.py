"""App info over PICS, for a host where steamcmd cannot be installed.

`appinfo.py` reads the *text* that `steamcmd +app_info_print` prints. This module
gets the same answers a different way: an anonymous connection to a Steam CM and
`CMsgClientPICSProductInfoRequest`, which is what `steamcmd/api` (MIT) does in
`src/utils/steam.py` over ValvePython's `steam` package.

**It renders VDF text, and hands it to the parser that already exists.** The
tempting alternative -- map the PICS dict straight onto `appinfo.AppInfo` -- would
be a second parser for the same format, and the second one is the one that will
disagree about `manifests` versus `branches` at 2 a.m. `parse_app_info_print`
already handles a refusal, an empty tree and a multi-app dump; producing its input
rather than its output is what makes "steamcmd and PICS agree" true by
construction instead of by test.

**The `steam` package is imported inside the functions, on purpose.** This repo
has no dependencies and that is a feature: clone and run. It stays true because
PICS is a *fallback* -- when `steamcmd` is missing -- and the one import that is
not in the standard library is behind that branch. `available()` answers without
importing anything, so a caller can decide before trying.

**Install the `client` extra, not the package.** Measured 2026-10-24: plain
`pip install steam` installs the library and *not* its client dependencies
(`eventemitter`, `gevent`, `protobuf`), so the import fails on the first of them
and `available()` would say yes while every call failed. `pip install
"steam[client]"` is the line that works, and it is what `steamcmd/api` pins in
its own `requirements.txt`.

Set `ZC_APPINFO=pics` to ask for this route even when steamcmd is installed, or
`ZC_APPINFO=steamcmd` to refuse the fallback. Anything else is `auto`: steamcmd
first, this second.

What it does not do: the `steam` package can also fetch depot keys
(`get_depot_key`) and manifest request codes, but only for an account that owns
the app -- an anonymous session gets neither. Anonymous is the whole point here,
so keys stay where they are.

**Measured, not assumed.** 2026-10-24, against a live CM: app 480 came back as
`Spacewar` / `Game` / `Spacewar` install dir, branches `public` and `previous`,
and two depot entries with the gids `api.steamcmd.net` reports for the same app.
That run is also what exposed `parse_depots` reading the modern manifest block as
a counter map -- see its comment.
"""

from __future__ import annotations

from importlib.util import find_spec
from typing import Any, Callable, Mapping

import appinfo as appinfo_mod

PACKAGE = "steam"
#: What `pip install "steam[client]"` brings and a bare install does not. First
#: one is what the import fails on; the others follow in the same way.
_CLIENT_MODULES = ("steam", "eventemitter", "gevent")
TIMEOUT = 60.0

#: A body's private keys: `_missing_token`, `_change_number`, `_sha`, `_size`.
#: They describe the *response*, not the app, and `parse_app_info_print` would
#: read them as app keys if they were rendered.
_PRIVATE = "_"


class PicsUnavailable(RuntimeError):
    """The `steam` package is not installed, so this route cannot be used."""


class PicsRefused(RuntimeError):
    """PICS answered, but not with app info for that id."""


def available() -> bool:
    """Whether the optional `steam` client is importable.

    `find_spec` rather than a try-import: importing `steam` pulls gevent and a
    protobuf runtime, and a caller that only wants to know whether the fallback
    exists should not pay for it.

    The three names, not one, because `steam` itself installs without them: a
    plain `pip install steam` leaves `eventemitter` and `gevent` behind, so a
    one-name check answers "yes" on an installation where every call fails.
    """
    try:
        return all(find_spec(name) is not None
                   for name in _CLIENT_MODULES)
    except (ImportError, ValueError):
        # A broken installation raises as readily as a missing one.
        return False


def _steam_client() -> Callable[[], Any]:
    """The `SteamClient` class, which is itself the factory, imported lazily.

    Separate from `fetch_text` so the missing-package case and the connected case
    can both be exercised without a network or an installation -- a check that
    needs Valve's servers to run is a check that runs nowhere.
    """
    try:
        from steam.client import SteamClient
    except ImportError as exc:  # pragma: no cover - exercised by faking `_client`
        raise PicsUnavailable(
            f'PICS needs the `{PACKAGE}` client: pip install "{PACKAGE}[client]" '
            f'(a bare `pip install {PACKAGE}` omits {exc.name or "a dependency"})'
        ) from exc
    return SteamClient


def _escape(text: str) -> str:
    """Valve's four escapes, and nothing else.

    `vdf`'s scanner consumes exactly these (`vdf.py`, the `\\\\` branch) and keeps
    any other backslash literally, so escaping more would corrupt a value that
    legitimately contains one.
    """
    out = []
    for char in str(text):
        if char in '\\"':
            out.append("\\" + char)
        elif char == "\n":
            out.append("\\n")
        elif char == "\t":
            out.append("\\t")
        else:
            out.append(char)
    return "".join(out)


def _scalar(value: Any) -> str:
    """One VDF value. KeyValues has one type and it is text."""
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, float):
        # App info has no floats; `str(1.0)` would put a `.0` where Steam writes
        # an integer, and a buildid is compared as text downstream.
        return str(int(value))
    return str(value)


def _render_body(lines: list[str], body: Mapping[Any, Any], depth: int) -> None:
    pad = "\t" * depth
    for key, value in body.items():
        if isinstance(value, Mapping):
            lines.append(f'{pad}"{_escape(key)}"')
            lines.append(f"{pad}{{")
            _render_body(lines, value, depth + 1)
            lines.append(f"{pad}}}")
        else:
            lines.append(f'{pad}"{_escape(key)}"\t\t"{_escape(_scalar(value))}"')


def render(body: Mapping[Any, Any], *, appid: int = 0) -> str:
    """The VDF text `parse_app_info_print` expects, from a PICS app info body.

    The header is the part that matters more than it looks: steamcmd prints
    `AppID <id> "<name>"` before the brace, `loads_blocks` keeps that as the block
    name, and `parse_app_info_print` uses it to pick the right app out of a
    multi-app dump. Rendering a bare `{` would lose the app id.
    """
    name = ""
    common = body.get("common")
    if isinstance(common, Mapping):
        name = _scalar(common.get("name", "") or "")
    header = f"AppID {int(appid)}" if appid else "AppID"
    lines = [f'{header} "{_escape(name)}"', "{"]
    _render_body(lines, body, 1)
    lines.append("}")
    return "\n".join(lines) + "\n"


def _public_body(answer: Any, appid: int) -> dict[str, Any]:
    """The app's own keys, or a refusal that says which refusal it is.

    Three cases, kept apart because they lead to different advice: the app has no
    info at all (wrong id), the info needs an access token (the app is not public
    -- a press build, a beta, a dedicated server), and the answer was empty.
    """
    apps = (answer or {}).get("apps") or {}
    body = apps.get(appid)
    if body is None:
        body = apps.get(str(appid))
    if not isinstance(body, Mapping) or not body:
        raise PicsRefused(
            f"PICS returned no app info for {appid}. If the app id is right, "
            f"this is usually a title whose metadata is not public."
        )
    if body.get("_missing_token"):
        raise PicsRefused(
            f"PICS has app info for {appid} but it needs an access token, and an "
            f"anonymous session never gets one. SteamCMD with a real account "
            f"(ZC_STEAM_USER/ZC_STEAM_PASS) is the route for that app."
        )
    return {key: value for key, value in body.items()
            if not str(key).startswith(_PRIVATE)}


def fetch_text(appid: int, *, timeout: float = TIMEOUT,
               client_factory: Callable[[], Any] | None = None) -> str:
    """One anonymous PICS request, rendered as `app_info_print` output."""
    appid = int(appid)
    if appid <= 0:
        raise ValueError(f"{appid} is not an app id")

    factory = client_factory or _steam_client()
    client = factory()
    try:
        try:
            client.anonymous_login()
        except Exception as exc:  # the library's own exception types vary by version
            raise PicsRefused(f"anonymous PICS login failed: {exc}") from exc
        try:
            answer = client.get_product_info(apps=[appid], timeout=timeout)
        except Exception as exc:
            raise PicsRefused(f"PICS request for {appid} failed: {exc}") from exc
    finally:
        # A CM session is a websocket with its own thread. Left open it keeps the
        # interpreter alive, so a one-shot CLI would hang after printing.
        try:
            client.logout()
        except Exception:
            pass

    return render(_public_body(answer, appid), appid=appid)


def fetch(appid: int, *, timeout: float = TIMEOUT,
          client_factory: Callable[[], Any] | None = None) -> appinfo_mod.AppInfo:
    """`fetch_text` through the parser every other route already uses."""
    text = fetch_text(appid, timeout=timeout, client_factory=client_factory)
    info = appinfo_mod.parse_app_info_print(text, int(appid))
    if info is None:
        raise PicsRefused(
            f"PICS answered for {appid} but the answer did not parse as app info."
        )
    info.source = "pics (anonymous)"
    return info
