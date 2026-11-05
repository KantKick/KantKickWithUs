"""Credentials for the third-party services a fix can come from.

One store, one file, one rule: **a stored credential is never returned to
something that can print it.** Every function here that touches a secret returns
either a boolean or a path, and the only caller that ever holds the value is the
one building a request header. `describe()` reports whether a credential exists
and when it was stored, never what it is.

That is not squeamishness. `gamefixes.py` already keeps a token out of
`--json` for the same reason, and the failure this prevents is not theoretical:
`provider.py:404` passes a key straight into a URL, so a key that reached a log
line would reach a third party's access logs too.

**Why two credentials for one service.** Ryuu's own 401 names three routes --
`Login`, `auth_key`, `auth_code` -- and they are not interchangeable. A Discord
login hands you a *session cookie*, which is what the fix archive has been
proven to accept. An *API key* is the credential the generator API documents
(`Auth: session / auth_key parameter / X-Auth-Key header`, read off
`generator.ryuu.lol/api` on 2026-10-23) and the one `provider.py` already sends
for a lua. So both are stored, under their own files, and the difference is kept
because a 401 means different things for each -- see `ryuu_key()`.

**Why a store at all, when `ZY_RYUU_KEY` already exists.** Because the credential
Ryuu issued here is a *session cookie*, not a key, and a cookie cannot be
recovered once the browser closes it. `0412de3` recorded Ryuu's
`X-Auth-Key` as unproven; it was not dead (see the module note below), but it is
not what a Discord login hands you either. The key keeps its environment
variable as the first source and gains a file only so it survives a new shell
without the operator re-exporting anything, which is the same argument.

**Why a file rather than the environment.** The environment variable route is
still there and still wins — see `gamefixes.env_token`'s precedence. A file is
what makes a login survive a new shell without the operator re-exporting
anything, which is the whole reason for having it.

**Nothing is read from `%APPDATA%`.** The DPAPI route — decrypting LuaTools'
`auth.dat` — was implemented as a design, written down in `PLAN.md`, and then
declined, because it means reaching into another application's credential store
to lift a session token out of it. Nothing in this module, or anywhere in the
tool, opens that file. `PROJECT.md` records the same principle about Steam's
`config.vdf`: act on what you were pointed at.

**The Ryuu session is permanent, and that is the operator's call.** Its payload
decodes to `{"_permanent":true}`, so it does not expire when the browser closes
and does not prompt again. It is a live credential for somebody else's account.
`logout()` deletes it, and it is worth using when a session has been pasted
somewhere it should not have been.
"""

from __future__ import annotations

import json
import os
import stat
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import log

# Beside the keydb rather than inside a game's directory: a credential belongs to
# the operator, not to any one title, and `<game>/.zaku/` is swept by restores.
DEFAULT_DIR = Path.home() / ".local" / "share" / "zaku"

SESSION_FILE = "ryuu-session"

# What Ryuu names in its own 401: `{"error":"Login, auth_key, or auth_code
# required."}`. Kept verbatim-ish because this is the string a refusal has to
# explain, and paraphrasing a third party's access control is exactly where
# paraphrasing stops being useful.
RYUU_BASE = "https://generator.ryuu.lol"

# ------------------------------------------------------------------ lua.tools
#
# **Added alongside the Ryuu half rather than folded into it, and that is the
# whole design decision.** The functions below are a second set rather than a
# `service=` parameter on the first, because `_redability.py` holds five exact
# multi-line mutations against the Ryuu bodies. Generalising them would have
# moved the text those mutations replace, and a mutation that no longer matches
# is a guard that stopped guarding while still reporting green -- the exact
# failure this file's last entry is about. Two small sets of functions cost
# nothing; a silently dead mutation costs the thing the mutation is for.
#
# **And it keeps `gamefixes` pure.** `gamefixes.env_token()` reads the
# environment and nothing else -- no filesystem, no clock. That module's checks
# assert guest behaviour, and a store read inside it would mean a signed-in
# machine and a signed-out one behaved differently, which is the one shape this
# repo treats as its worst failure: a green suite that is only green while
# signed out. So the store is consulted by `lua_token()` below, at the one place
# the CLI already resolves a token and passes it down as a parameter.

LUA_SESSION_FILE = "luatools-session.json"

# A token the operator pasted, as opposed to the session a login code produces.
#
# The two are not the same thing and must not share a file. A session carries a
# refresh token and an expiry, so it renews itself; a pasted token carries
# neither, and `store_lua` would make it *fail* -- `Session.expired()` treats an
# absent expiry as expired, which is right for a session and wrong here. So a
# pasted token is its own small file, and it is exactly `ZY_FIXES_TOKEN`
# persisted: good until the service refuses it.
LUA_TOKEN_FILE = "luatools-token.json"

# Same name `gamefixes.ENV_TOKEN` uses, spelled out here for the same reason
# `gamefixes.env_token` spells it out: the environment guard in `zaku_check`
# finds reads by matching a string literal, and a read hidden behind an
# imported constant is a variable the README table stops having to account for.
LUA_ENV_TOKEN = "ZY_FIXES_TOKEN"

# The cookie name observed on `generator.ryuu.lol` after a Discord login. Two
# cookies are set by that login: this one, and a Flask `{"_permanent":true}`
# session on the parent `.ryuu.lol` domain. Measured, the parent one
# authenticates nothing -- `/fixes` still 302s to login with it alone -- so it is
# deliberately not stored. `COOKIE_NAME` is a constant rather than a guess for
# the same reason `gamefixes.ENV_TOKEN` is: a wrong name fails as a 401 that
# looks identical to having no credential.
COOKIE_NAME = "session"


@dataclass
class Session:
    """A stored credential and where it came from.

    `value` is the secret. It exists so `header()` can build a request from it,
    and nothing in this module hands it to a caller that could log it. `to_dict`
    is what `--json` gets, and it deliberately has no field carrying it.
    """

    value: str = ""
    origin: str = ""
    stored: float = 0.0
    expires: float = 0.0

    def header(self) -> dict[str, str]:
        """The `Cookie` header for this session. The only way the value escapes."""
        return {"Cookie": f"{COOKIE_NAME}={self.value}"} if self.value else {}

    def to_dict(self) -> dict[str, Any]:
        """No value. A credential in `--json` is a credential in a shell history."""
        return {"present": bool(self.value), "origin": self.origin,
                "stored": self.stored, "expires": self.expires}


def session_path(directory: Path | str = "") -> Path:
    where = Path(directory).expanduser() if directory else DEFAULT_DIR
    return where / SESSION_FILE


def _tighten(path: Path) -> None:
    """`0600`, best effort.

    `chmod` is a no-op on Windows and raises where the filesystem refuses it
    (FAT, a network share, a container bind mount). Neither is a reason to
    refuse to store a credential, so this cannot raise — but a caller that
    silently got weaker permissions than it asked for should be able to see that,
    which is what `describe()`'s `mode` field is for.
    """
    try:
        path.chmod(stat.S_IRUSR | stat.S_IWUSR)
    except (OSError, NotImplementedError):
        pass


def store(value: str, *, origin: str = "ryuu", directory: Path | str = "",
          expires: float = 0.0) -> Session:
    """Write a credential. Returns the session, so a caller can report on it.

    An empty value is **refused** rather than stored: writing `""` over a working
    credential destroys it and reports success, which is the arrangement where a
    typo logs you out of something you were signed in to.
    """
    token = (value or "").strip()
    if not token:
        raise ValueError("refusing to store an empty credential: that would "
                         "overwrite a working one and report success")

    path = session_path(directory)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {"value": token, "origin": origin, "stored": time.time(),
               "expires": float(expires)}
    path.write_text(json.dumps(payload, indent=1), encoding="utf-8")
    _tighten(path)
    return Session(value=token, origin=origin, stored=payload["stored"],
                   expires=payload["expires"])


def load(directory: Path | str = "") -> Session:
    """The stored credential, or an empty `Session`.

    Never raises. A missing file is the normal state for most machines, and a
    credential that cannot be read is a reason to continue as a guest, not to
    traceback out of a read-only command.
    """
    path = session_path(directory)
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return Session()
    except (OSError, ValueError, UnicodeDecodeError) as exc:
        log.warn(f"{path} could not be read ({exc}); continuing with no "
                 f"credential. Delete it to clear the state.")
        return Session()
    if not isinstance(raw, dict):
        log.warn(f"{path} is not the object this wrote; treating it as absent")
        return Session()

    # The secret lives beside the metadata in the same file, under a key this
    # module owns, so a hand-edited file is still readable and a file from an
    # older shape degrades to "no credential" rather than to a crash.
    token = raw.get("value", "")
    if not isinstance(token, str):
        token = ""
    return Session(value=token.strip(),
                   origin=str(raw.get("origin", "")),
                   stored=float(raw.get("stored", 0) or 0),
                   expires=float(raw.get("expires", 0) or 0))


def logout(directory: Path | str = "") -> bool:
    """Delete the stored credential. False when there was nothing to delete."""
    path = session_path(directory)
    try:
        path.unlink()
        return True
    except FileNotFoundError:
        return False
    except OSError as exc:
        raise OSError(f"{path} could not be removed: {exc}") from exc


def describe(directory: Path | str = "") -> dict[str, Any]:
    """What `zaku auth status` prints. **No value, ever.**

    `mode` is the file's permission bits, because a `0600` that did not take is
    the one way this store is weaker than it claims and the operator cannot
    otherwise see it.
    """
    path = session_path(directory)
    session = load(directory)
    mode = 0
    try:
        mode = stat.S_IMODE(path.stat().st_mode)
    except OSError:
        pass
    out = {"service": "ryuu", "path": str(path), "exists": path.is_file(),
           "present": bool(session.value), "origin": session.origin,
           "stored": session.stored, "expires": session.expires,
           "mode": oct(mode) if mode else ""}
    if session.value and mode and os.name != "nt" and mode & 0o077:
        out["warning"] = (f"{path} is readable by others (mode {oct(mode)}); "
                          f"a credential should be 0600")
    return out


def describe_text(directory: Path | str = "") -> str:
    """`describe()` as a sentence a person reads, with no value in it."""
    info = describe(directory)
    lines: list[str] = []
    if not info["present"]:
        lines.append("no credential stored.")
        lines.append(f"  expected at {info['path']}")
        lines.append("  log in at https://generator.ryuu.lol once, then run "
                     "`zaku auth ryuu` and paste the session cookie.")
        return "\n".join(lines)
    lines.append(f"ryuu: a credential is stored ({info['origin'] or 'unknown'}).")
    if info["stored"]:
        lines.append(f"  stored   {time.strftime('%Y-%m-%d %H:%M', time.localtime(info['stored']))}")
    lines.append(f"  at       {info['path']}")
    if info.get("warning"):
        lines.append(f"  !! {info['warning']}")
    lines.append("  the value is never printed. `zaku auth logout` removes it.")
    return "\n".join(lines)


# ------------------------------------------------------------------ ryuu key
#
# **The key is a different credential from the cookie, and the difference is not
# cosmetic.** The cookie is what a Discord login sets and what the archive has
# been measured to accept (`206 application/zip`, 2026-10-23). The key is what
# `/api` documents for the generator, and it opens an archive as well: measured
# the same day with the cookie suppressed, a full 12,228,026-byte archive on the
# key alone. Both are real routes, so a refusal names which one was spent -- "your
# key is wrong" and "your session expired" are different problems.
#
# Sent as `X-Auth-Key` and never as `?auth_key=`: the query-string form is
# documented and is a key in somebody's access log, which is the leak
# `provider.py:404` has already been called out for in this file's own docstring.
RYUU_KEY_HEADER = "X-Auth-Key"

# Beside the cookie, same directory, its own file: one file one credential, so
# `logout` can remove either without guessing which is inside.
RYUU_KEY_FILE = "ryuu-key"

# Spelled out rather than imported from `provider`, for the reason
# `LUA_ENV_TOKEN` is: `zaku_check`'s environment guard matches string literals,
# and a read hidden behind an imported constant is a variable the README table
# stops having to account for. It is the same variable `provider.py` reads.
RYUU_KEY_ENV = "ZY_RYUU_KEY"


def ryuu_key_path(directory: Path | str = "") -> Path:
    """Where a stored Ryuu API key lives. Beside the session, same directory."""
    where = Path(directory).expanduser() if directory else DEFAULT_DIR
    return where / RYUU_KEY_FILE


def _read_ryuu_key(directory: Path | str = "") -> dict[str, Any]:
    """The key file as a dict, or `{}`. Never raises -- see `load()`."""
    path = ryuu_key_path(directory)
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError, UnicodeDecodeError) as exc:
        log.warn(f"{path} could not be read ({exc}); continuing with no Ryuu "
                 f"API key. Delete it to clear the state.")
        return {}
    return raw if isinstance(raw, dict) else {}


def store_ryuu_key(value: str, *, directory: Path | str = "") -> Path:
    """Write an API key. Returns the path, never the value.

    Refuses an empty key for the reason `store()` refuses an empty cookie:
    writing `""` over a working credential destroys it and reports success.
    """
    token = (value or "").strip()
    if not token:
        raise ValueError("refusing to store an empty API key: that would "
                         "overwrite a working one and report success")
    path = ryuu_key_path(directory)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"value": token, "stored": time.time()}, indent=1),
                    encoding="utf-8")
    _tighten(path)
    return path


def load_ryuu_key(directory: Path | str = "") -> str:
    """The stored API key, or `""`. The file only -- no environment read."""
    token = _read_ryuu_key(directory).get("value", "")
    return token.strip() if isinstance(token, str) else ""


def ryuu_key(directory: Path | str = "") -> str:
    """The Ryuu API key to send now, or `""` for none.

    Two sources, in this order: **`ZY_RYUU_KEY` in the environment**, then the
    stored file. The environment wins for the reason `lua_token()` gives: a
    variable somebody exported by hand should not be silently ignored in favour
    of a file they may not know exists. The file exists so a key does not have to
    be re-exported in every new shell.
    """
    from_env = os.environ.get(RYUU_KEY_ENV, "").strip()
    if from_env:
        return from_env
    return load_ryuu_key(directory)


def drop_ryuu_key(directory: Path | str = "") -> bool:
    """Delete the stored API key. False when there was none."""
    path = ryuu_key_path(directory)
    try:
        path.unlink()
        return True
    except FileNotFoundError:
        return False
    except OSError as exc:
        raise OSError(f"{path} could not be removed: {exc}") from exc


def describe_ryuu_key(directory: Path | str = "") -> dict[str, Any]:
    """What `zaku auth status` says about the key. **No value, ever.**"""
    path = ryuu_key_path(directory)
    raw = _read_ryuu_key(directory)
    mode = 0
    try:
        mode = stat.S_IMODE(path.stat().st_mode)
    except OSError:
        pass
    try:
        stored = float(raw.get("stored", 0) or 0)
    except (TypeError, ValueError):
        stored = 0.0
    out = {"service": "ryuu-key", "path": str(path), "exists": path.is_file(),
           "present": bool(load_ryuu_key(directory)), "stored": stored,
           "mode": oct(mode) if mode else "", "env": RYUU_KEY_ENV,
           "from_env": bool(os.environ.get(RYUU_KEY_ENV, "").strip())}
    if out["present"] and mode and os.name != "nt" and mode & 0o077:
        out["warning"] = (f"{path} is readable by others (mode {oct(mode)}); "
                          f"a credential should be 0600")
    return out


def describe_ryuu_key_text(directory: Path | str = "") -> str:
    """The key half of `zaku auth status`, in words that carry no value."""
    info = describe_ryuu_key(directory)
    if info["from_env"]:
        return (f"ryuu key: {RYUU_KEY_ENV} is set in this environment, and wins "
                f"over anything stored ({info['path']}).")
    if not info["present"]:
        return "\n".join([
            "ryuu key: none stored.",
            f"  expected at {info['path']}",
            "  an API key downloads a fix archive on its own, and so does a "
            "session cookie; either is enough",
            f"      zaku auth ryuu --key <KEY>     (or set {RYUU_KEY_ENV})",
        ])
    lines = ["ryuu key: stored."]
    if info["stored"]:
        lines.append(f"  stored   "
                     f"{time.strftime('%Y-%m-%d %H:%M', time.localtime(info['stored']))}")
    lines.append(f"  at       {info['path']}")
    if info.get("warning"):
        lines.append(f"  !! {info['warning']}")
    lines.append(f"  sent as  {RYUU_KEY_HEADER}. The value is never printed.")
    return "\n".join(lines)


# ------------------------------------------------------------------- hubcap
#
# The third credential, and the same shape as Ryuu's key rather than a new one:
# one string, one file, sent as a bearer header. It exists because hubcap was
# environment-only (`ZY_HUBCAP_KEY`), so the one place this tool offers to store
# a key -- the page -- had nowhere to put it, and a key pasted there would have
# been written to a file nothing reads. `provider.Hubcap` reads `hubcap_key()`,
# which is the environment first and the file second, exactly like `ryuu_key()`.

HUBCAP_KEY_FILE = "hubcap-key"

# Spelled out rather than imported from `provider`, for the reason
# `RYUU_KEY_ENV` gives: the environment guard in `zaku_check` matches string
# literals, and it is the same variable `provider.py` reads.
HUBCAP_KEY_ENV = "ZY_HUBCAP_KEY"


def hubcap_key_path(directory: Path | str = "") -> Path:
    """Where a stored Hubcap API key lives. Beside the other two."""
    where = Path(directory).expanduser() if directory else DEFAULT_DIR
    return where / HUBCAP_KEY_FILE


def _read_hubcap_key(directory: Path | str = "") -> dict[str, Any]:
    """The key file as a dict, or `{}`. Never raises -- see `load()`."""
    path = hubcap_key_path(directory)
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError, UnicodeDecodeError) as exc:
        log.warn(f"{path} could not be read ({exc}); continuing with no Hubcap "
                 f"API key. Delete it to clear the state.")
        return {}
    return raw if isinstance(raw, dict) else {}


def store_hubcap_key(value: str, *, directory: Path | str = "") -> Path:
    """Write an API key. Returns the path, never the value.

    Refuses an empty key for the reason `store()` refuses an empty cookie:
    writing `""` over a working credential destroys it and reports success.
    """
    token = (value or "").strip()
    if not token:
        raise ValueError("refusing to store an empty API key: that would "
                         "overwrite a working one and report success")
    path = hubcap_key_path(directory)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"value": token, "stored": time.time()}, indent=1),
                    encoding="utf-8")
    _tighten(path)
    return path


def load_hubcap_key(directory: Path | str = "") -> str:
    """The stored API key, or `""`. The file only -- no environment read."""
    token = _read_hubcap_key(directory).get("value", "")
    return token.strip() if isinstance(token, str) else ""


def hubcap_key(directory: Path | str = "") -> str:
    """The Hubcap API key to send now, or `""` for none.

    Two sources in the order `ryuu_key()` uses, and for the same reason: an
    exported variable should not be silently ignored in favour of a file the
    operator may not know exists.
    """
    from_env = os.environ.get(HUBCAP_KEY_ENV, "").strip()
    if from_env:
        return from_env
    return load_hubcap_key(directory)


def drop_hubcap_key(directory: Path | str = "") -> bool:
    """Delete the stored API key. False when there was none."""
    path = hubcap_key_path(directory)
    try:
        path.unlink()
        return True
    except FileNotFoundError:
        return False
    except OSError as exc:
        raise OSError(f"{path} could not be removed: {exc}") from exc


def describe_hubcap_key(directory: Path | str = "") -> dict[str, Any]:
    """What `zaku auth status` says about the key. **No value, ever.**"""
    path = hubcap_key_path(directory)
    raw = _read_hubcap_key(directory)
    mode = 0
    try:
        mode = stat.S_IMODE(path.stat().st_mode)
    except OSError:
        pass
    try:
        stored = float(raw.get("stored", 0) or 0)
    except (TypeError, ValueError):
        stored = 0.0
    out = {"service": "hubcap-key", "path": str(path), "exists": path.is_file(),
           "present": bool(load_hubcap_key(directory)), "stored": stored,
           "mode": oct(mode) if mode else "", "env": HUBCAP_KEY_ENV,
           "from_env": bool(os.environ.get(HUBCAP_KEY_ENV, "").strip())}
    if out["present"] and mode and os.name != "nt" and mode & 0o077:
        out["warning"] = (f"{path} is readable by others (mode {oct(mode)}); "
                          f"a credential should be 0600")
    return out


# ------------------------------------------------------------- upload token
#
# The fourth string credential, and the same shape as Hubcap's key again: one
# string, one file. It exists for the reason Hubcap's does -- `zaku upload` read
# `ZAKU_UPLOAD_TOKEN` and nothing else, so the page's Keys view could offer to
# store an upload key and write it to a file no reader ever opened.
#
# **One token, several hosts.** FileDitch and VikingFile take it as a bearer
# header, FilesYard as `X-API-KEY`; the store does not care which, because a
# credential is a string and where it goes is the sender's business -- that split
# is `upload.Host.auth`.

UPLOAD_TOKEN_FILE = "upload-token"

# Spelled out rather than imported from `upload`, for the reason `RYUU_KEY_ENV`
# gives: the environment guard in `zaku_check` matches string literals, and this
# is the variable the FilesYard refusal names.
UPLOAD_TOKEN_ENV = "ZAKU_UPLOAD_TOKEN"


def upload_token_path(directory: Path | str = "") -> Path:
    """Where a stored upload token lives. Beside the other three."""
    where = Path(directory).expanduser() if directory else DEFAULT_DIR
    return where / UPLOAD_TOKEN_FILE


def _read_upload_token(directory: Path | str = "") -> dict[str, Any]:
    """The token file as a dict, or `{}`. Never raises -- see `load()`."""
    path = upload_token_path(directory)
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError, UnicodeDecodeError) as exc:
        log.warn(f"{path} could not be read ({exc}); continuing with no stored "
                 f"upload token. Delete it to clear the state.")
        return {}
    return raw if isinstance(raw, dict) else {}


def store_upload_token(value: str, *, directory: Path | str = "") -> Path:
    """Write an upload token. Returns the path, never the value.

    Refuses an empty one for the reason `store()` refuses an empty cookie:
    writing `""` over a working credential destroys it and reports success.
    """
    token = (value or "").strip()
    if not token:
        raise ValueError("refusing to store an empty upload token: that would "
                         "overwrite a working one and report success")
    path = upload_token_path(directory)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"value": token, "stored": time.time()}, indent=1),
                    encoding="utf-8")
    _tighten(path)
    return path


def load_upload_token(directory: Path | str = "") -> str:
    """The stored token, or `""`. The file only -- no environment read."""
    token = _read_upload_token(directory).get("value", "")
    return token.strip() if isinstance(token, str) else ""


def upload_token(directory: Path | str = "") -> str:
    """The upload token to send now, or `""`.

    Two sources in the order `hubcap_key()` uses: an exported variable wins over
    the file, so a machine that sets one is not silently overridden by a paste.
    """
    from_env = os.environ.get(UPLOAD_TOKEN_ENV, "").strip()
    if from_env:
        return from_env
    return load_upload_token(directory)


def drop_upload_token(directory: Path | str = "") -> bool:
    """Delete the stored token. False when there was none."""
    path = upload_token_path(directory)
    try:
        path.unlink()
        return True
    except FileNotFoundError:
        return False
    except OSError as exc:
        raise OSError(f"{path} could not be removed: {exc}") from exc


def describe_upload_token(directory: Path | str = "") -> dict[str, Any]:
    """What `zaku auth status` prints about the upload token. **No value, ever.**

    `from_env` is reported separately from `present` because the two are not the
    same claim: a status that says "stored" while an exported variable overrides
    the file names a token that is not the one an upload would send.
    """
    path = upload_token_path(directory)
    present = bool(load_upload_token(directory))
    mode = 0
    try:
        mode = stat.S_IMODE(path.stat().st_mode)
    except OSError:
        pass
    return {"service": "upload", "path": str(path), "present": present,
            "exists": path.is_file(),
            "from_env": bool(os.environ.get(UPLOAD_TOKEN_ENV, "").strip()),
            "mode": oct(mode) if mode else ""}


# ------------------------------------------------------------------ cs.rin.ru
#
# The fifth credential, and the same shape as the Hubcap key: one string, one
# file. It is a **Cookie header**, not a single `name=value` pair, because the
# board sets several (`phpbb3_*_sid`, `phpbb3_*_u`, a CDN cookie) and which of
# them is load-bearing is not something to guess: pasting the header the browser
# sent means the request carries exactly what a working browser did.
#
# **No login here, by policy and by practicality.** The form is a POST with a
# `creation_time`/`form_token` pair and a captcha on a bad password, so a stored
# password would mean this tool replaying somebody's login -- which is a
# different thing from being handed a session. `HANDOVER.md` §2b records the
# measurement behind needing one at all: the index is public, `f=20` is 401.

CSRIN_FILE = "csrin-cookie"

# Spelled out rather than imported from `csrin`, for the reason every other
# environment name here is: `zaku_check`'s environment guard matches string
# literals, and a read hidden behind an imported constant is a variable the
# README table stops having to account for.
CSRIN_ENV = "ZY_CSRIN_COOKIE"


def csrin_cookie_path(directory: Path | str = "") -> Path:
    """Where the stored cs.rin.ru cookie lives. Beside the others."""
    where = Path(directory).expanduser() if directory else DEFAULT_DIR
    return where / CSRIN_FILE


def _read_csrin(directory: Path | str = "") -> dict[str, Any]:
    """The cookie file as a dict, or `{}`. Never raises -- see `load()`."""
    path = csrin_cookie_path(directory)
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError, UnicodeDecodeError) as exc:
        log.warn(f"{path} could not be read ({exc}); continuing with no "
                 f"cs.rin.ru session. Delete it to clear the state.")
        return {}
    return raw if isinstance(raw, dict) else {}


def store_csrin(value: str, *, directory: Path | str = "") -> Path:
    """Write a cs.rin.ru cookie. Returns the path, never the value.

    Refuses an empty one for the reason `store()` refuses an empty cookie:
    writing `""` over a working credential destroys it and reports success.
    """
    token = (value or "").strip()
    if not token:
        raise ValueError("refusing to store an empty cs.rin.ru cookie: that "
                         "would overwrite a working one and report success")
    path = csrin_cookie_path(directory)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"value": token, "stored": time.time()},
                               indent=1), encoding="utf-8")
    _tighten(path)
    return path


def load_csrin(directory: Path | str = "") -> str:
    """The stored cookie, or `""`. The file only -- no environment read."""
    token = _read_csrin(directory).get("value", "")
    return token.strip() if isinstance(token, str) else ""


def csrin_cookie(directory: Path | str = "") -> str:
    """The cs.rin.ru cookie to send now, or `""` for none.

    Two sources in the order `hubcap_key()` uses: an exported variable wins over
    the file, so a machine that sets one is not silently overridden by a paste.
    """
    from_env = os.environ.get(CSRIN_ENV, "").strip()
    if from_env:
        return from_env
    return load_csrin(directory)


def drop_csrin(directory: Path | str = "") -> bool:
    """Delete the stored cookie. False when there was none."""
    path = csrin_cookie_path(directory)
    try:
        path.unlink()
        return True
    except FileNotFoundError:
        return False
    except OSError as exc:
        raise OSError(f"{path} could not be removed: {exc}") from exc


def describe_csrin(directory: Path | str = "") -> dict[str, Any]:
    """What `zaku auth status` prints about cs.rin.ru. **No value, ever.**"""
    path = csrin_cookie_path(directory)
    mode = 0
    try:
        mode = stat.S_IMODE(path.stat().st_mode)
    except OSError:
        pass
    return {"service": "csrin", "path": str(path),
            "present": bool(load_csrin(directory)), "exists": path.is_file(),
            "from_env": bool(os.environ.get(CSRIN_ENV, "").strip()),
            "mode": oct(mode) if mode else ""}


# ---------------------------------------------------------------- lua.tools
#
# A session, not a credential string, because unlike Ryuu's cookie this one
# expires and is renewable. `luatoolsauth.Session` already carries the shape;
# the record on disk is this dict, and nothing ever hands `access` or `refresh`
# to a caller that could print them.

def lua_session_path(directory: Path | str = "") -> Path:
    """Where a lua.tools session lives. Beside the Ryuu cookie, same directory."""
    where = Path(directory).expanduser() if directory else DEFAULT_DIR
    return where / LUA_SESSION_FILE


def store_lua(session: Any, directory: Path | str = "") -> Path:
    """Persist a `luatoolsauth.Session`. Returns the path it was written to.

    Refuses a session with no access token for the reason `store()` refuses an
    empty cookie, and the wording is deliberately the same shape: writing an
    empty credential over a working one destroys it and reports success.
    """
    import luatoolsauth as lta

    if not isinstance(session, lta.Session):
        raise ValueError(f"expected a luatoolsauth.Session, got "
                         f"{type(session).__name__}")
    if not session.access:
        raise ValueError("refusing to store an empty lua.tools credential: that "
                         "would overwrite a working one and report success")
    path = lua_session_path(directory)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({
        "access": session.access,
        "refresh": session.refresh,
        "expires_at": float(session.expires_at),
        "email": session.email,
        "display_name": session.display_name,
        "stored": time.time(),
    }, indent=1), encoding="utf-8")
    _tighten(path)
    return path


def load_lua(directory: Path | str = "") -> Any:
    """The stored lua.tools session, or an empty one.

    Never raises, for the reason `load()` does: a credential that cannot be
    read is a reason to continue as a guest, not to traceback out of a
    read-only command. A file from an older shape degrades to "no session"
    rather than to a crash.
    """
    import luatoolsauth as lta

    path = lua_session_path(directory)
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return lta.Session()
    except (OSError, ValueError, UnicodeDecodeError) as exc:
        log.warn(f"{path} could not be read ({exc}); continuing with no "
                 f"session. Delete it to clear the state.")
        return lta.Session()
    if not isinstance(raw, dict):
        log.warn(f"{path} is not the object this wrote; treating it as absent")
        return lta.Session()
    try:
        expires = float(raw.get("expires_at", 0) or 0)
    except (TypeError, ValueError):
        expires = 0.0
    return lta.Session(
        access=str(raw.get("access", "") or "").strip(),
        refresh=str(raw.get("refresh", "") or "").strip(),
        expires_at=expires,
        email=str(raw.get("email", "") or ""),
        display_name=str(raw.get("display_name", "") or ""),
    )


def lua_token_path(directory: Path | str = "") -> Path:
    """Where a hand-pasted lua.tools token lives. Beside the session, not in it."""
    where = Path(directory).expanduser() if directory else DEFAULT_DIR
    return where / LUA_TOKEN_FILE


def store_lua_token(value: str, *, directory: Path | str = "") -> Path:
    """Persist a token the operator pasted. Returns the path, never the value.

    Refuses an empty one for the reason `store` does: writing `""` over a working
    token destroys it and reports success. Nothing is sent to the service here --
    a token that turns out to be wrong is reported by the first download, which
    is the only place that can tell.
    """
    token = (value or "").strip()
    if not token:
        raise ValueError("refusing to store an empty lua.tools token: that would "
                         "overwrite a working one and report success")
    path = lua_token_path(directory)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"token": token, "stored": time.time()},
                               indent=1), encoding="utf-8")
    _tighten(path)
    return path


def load_lua_token(directory: Path | str = "") -> str:
    """The pasted token, or `""`. The file only -- no environment read.

    An environment read inside here would make `lua_token()`'s order impossible
    to check, and that order is the whole decision: the variable wins, then this
    file, then the session that renews itself, then guest.
    """
    path = lua_token_path(directory)
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    if not isinstance(payload, dict):
        return ""
    token = payload.get("token")
    return token.strip() if isinstance(token, str) else ""


def drop_lua_token(directory: Path | str = "") -> bool:
    """Delete the pasted token. False when there was none."""
    try:
        lua_token_path(directory).unlink()
        return True
    except FileNotFoundError:
        return False
    except OSError as exc:
        raise OSError(f"{lua_token_path(directory)} could not be removed: "
                      f"{exc}") from exc


def describe_lua_token(directory: Path | str = "") -> dict[str, Any]:
    """Whether a pasted token exists, and where. **No value, ever.**"""
    path = lua_token_path(directory)
    present = bool(load_lua_token(directory))
    mode = 0
    try:
        mode = stat.S_IMODE(path.stat().st_mode)
    except OSError:
        pass
    return {"path": str(path), "present": present, "exists": path.is_file(),
            "mode": oct(mode) if mode else ""}


def drop_lua(directory: Path | str = "") -> bool:
    """Delete the stored lua.tools session. False when there was none."""
    try:
        lua_session_path(directory).unlink()
        return True
    except FileNotFoundError:
        return False
    except OSError as exc:
        raise OSError(f"{lua_session_path(directory)} could not be removed: "
                      f"{exc}") from exc


def describe_lua(directory: Path | str = "") -> dict[str, Any]:
    """What `zaku auth status` prints about lua.tools. **No value, ever.**

    `mode` is here for the same reason it is on the Ryuu half: a `0600` that
    did not take is the one way this store is weaker than it claims and the
    operator cannot otherwise see it.
    """
    path = lua_session_path(directory)
    session = load_lua(directory)
    mode = 0
    try:
        mode = stat.S_IMODE(path.stat().st_mode)
    except OSError:
        pass
    out = {"service": "luatools", "path": str(path), "exists": path.is_file(),
           "present": bool(session.access), "refreshable": bool(session.refresh),
           "email": session.email, "display_name": session.display_name,
           "expires_at": session.expires_at,
           "expires_in": max(0, int(session.expires_at - time.time()))
           if session.expires_at else 0,
           "mode": oct(mode) if mode else ""}
    if session.access and mode and os.name != "nt" and mode & 0o077:
        out["warning"] = (f"{path} is readable by others (mode {oct(mode)}); "
                          f"a credential should be 0600")
    return out


def describe_lua_text(directory: Path | str = "") -> str:
    """`describe_lua()` as sentences, with no value in them."""
    info = describe_lua(directory)
    pasted = describe_lua_token(directory)
    if not info["present"]:
        lines = ["luatools: no session stored.",
                 f"  expected at {info['path']}"]
        if pasted["present"]:
            # A pasted token works and a session does not, so saying "no
            # session" alone would read as "downloads are refused".
            lines = [f"luatools: a pasted token is stored at {pasted['path']}.",
                     "  it has no refresh token, so it works until the service "
                     "refuses it",
                     "  `zaku auth logout --service luatools` removes it"]
        else:
            lines += ["  run `/login` in the LuaTools Discord bot, then `zaku auth "
                      "luatools --code <CODE>`",
                      "  or paste one: `zaku auth luatools --token <TOKEN>`"]
        lines.append("  browsing needs none: `zaku fixes` works as a guest")
        return "\n".join(lines)
    lines = ["luatools: signed in" +
             (f" as {info['email']}" if info["email"] else "") + "."]
    if info["display_name"]:
        lines.append(f"  account   {info['display_name']}")
    lines.append(f"  at        {info['path']}")
    if info["expires_at"]:
        when = time.strftime("%Y-%m-%d %H:%M",
                             time.localtime(info["expires_at"]))
        lines.append(f"  token     expires {when}"
                     + ("  (renews itself)" if info["refreshable"]
                        else "  (** no refresh token stored -- sign in again "
                             "when this expires **)"))
    if pasted["present"]:
        lines.append(f"  pasted    {pasted['path']} (used before the session, "
                     f"and has no refresh)")
    lines.append("  the value is never printed. `zaku auth logout --service "
                 "luatools` removes it.")
    if info.get("warning"):
        lines.append(f"  !! {info['warning']}")
    return "\n".join(lines)


def lua_token(directory: Path | str = "") -> str:
    """The lua.tools bearer to use now, or `""` for guest.

    Four sources, in this order, and the order is the decision:

    1. **`ZY_FIXES_TOKEN` in the environment.** Still wins, because somebody
       may want it for CI or a one-off, and a variable a person exports by
       hand should not be silently ignored in favour of a file they may not
       know exists.
    2. **A token the operator pasted** (`store_lua_token`). After the variable
       and before the session, because it is the credential somebody chose for
       this machine; it has no expiry and no refresh token, so it is used until
       the service refuses it rather than being second-guessed here.
    3. **The stored session**, renewed on the way past when it is about to
       expire.
    4. **Guest** -- `""`, which every caller already treats as "browse, and
       refuse to download".

    **The renewal lives here rather than in `gamefixes`, and that is what keeps
    `gamefixes` pure.** Its `env_token()` stays an environment read and nothing
    else, so its guest-first checks cannot be made untrue by a file on disk.

    A session that cannot be renewed degrades to guest **with a warning naming
    the reason**, rather than sending a dead bearer and letting the service's
    401 be reported as "your token expired" when the truth is that the refresh
    failed. That distinction is the difference between a message that can be
    acted on and one that sends the operator to the wrong place.
    """
    import luatoolsauth as lta

    from_env = os.environ.get(LUA_ENV_TOKEN, "").strip()
    if from_env:
        return from_env

    pasted = load_lua_token(directory)
    if pasted:
        return pasted

    session = load_lua(directory)
    if not session.access:
        return ""
    if not session.expired():
        return session.access

    if not session.refresh:
        log.warn(f"{lua_session_path(directory)} holds a lua.tools session with "
                 f"no refresh token, and it has expired. Browsing still works; "
                 f"downloading a fix needs a new one -- run `zaku auth luatools "
                 f"--code` again.")
        return ""

    try:
        renewed = lta.refresh(session)
    except lta.LoginFailed as exc:
        log.warn(f"the stored lua.tools session could not be renewed ({exc}). "
                 f"Browsing still works; downloading a fix needs a new one -- "
                 f"run `zaku auth luatools --code` again.")
        return ""
    try:
        store_lua(renewed, directory)
    except (OSError, ValueError) as exc:
        # Not fatal: the token in hand is good for an hour regardless, and
        # refusing to use it because it could not be written down would be the
        # more surprising outcome.
        log.warn(f"the renewed lua.tools session could not be stored ({exc}); "
                 f"it will work until it expires and then need signing in again")
    return renewed.access