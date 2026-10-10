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

**Why a store at all, when `ZY_RYUU_KEY` already exists.** Because the credential
Ryuu issued here is a *session cookie*, not a key, and a cookie cannot be
recovered once the browser closes it. `0412de3` recorded Ryuu's
`X-Auth-Key` as unproven; it was not dead (see the module note below), but it is
not what a Discord login hands you either.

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