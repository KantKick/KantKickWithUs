"""Turn a lua.tools login code into an access token, and keep it alive.

Read out of `madoiscool/LuaTools` at commit `9461259` --
`src/LuaToolsGui/Services/AuthService.cs`, method `SignInWithCodeAsync`. Two
posts, and neither of them can be skipped or merged:

1. `POST {API_BASE}/api/auth/code/redeem` with the 6-character code the Discord
   bot's `/login` issues. **The code is the credential** -- there is no
   username, no password and no second factor. It answers with a Supabase
   magic-link token hash.
2. `POST {SUPABASE_URL}/auth/v1/verify` with that hash, which turns it into a
   real session. The `access_token` out of this is what
   `gamefixes.download` sends as its bearer, and `refresh_token` is what keeps
   it from expiring.

**Why the two steps rather than one.** The redeem endpoint proves the code is
genuine; the verify endpoint mints the session. Sending the code straight at
Supabase would mean trusting a third party's service to hand its token to a
different vendor's auth server, and the code is single-use and short-lived --
there is nothing to be gained by skipping the step that validates it.

**The anon key is a public client value, and this says so rather than assuming
it.** `AppConfig.cs` carries it as a `const` and its own comment records that
it "also ships in the lua.tools web bundle". It identifies the Supabase project;
it is not a credential and grants nothing on its own. Every request that needs
a user identity sends the *user's* token as well.

**Why a `refresh` and not just a token.** The access token is short-lived --
Supabase issues `expires_in` in seconds, and their own client refreshes when it
is within two minutes of expiry. A token pasted into an environment variable is
therefore dead within the hour, and the only way to get another is to run
`/login` again and redeem a fresh code. Holding the refresh token is what makes
one login enough; that is the whole reason this module exists rather than a
`zaku auth luatools --token` flag.

**Nothing here reads another application's files.** LuaTools' own client keeps
its session in `%AppData%\\LuaToolsGui\\auth.dat`, DPAPI-encrypted to the current
user. That route was specified, written down in `PLAN.md`, and declined --
lifting a token out of somebody else's credential store is not the same thing as
being handed one. What this module consumes is a code the operator pastes.
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any

# The client's own `AppConfig.ApiBaseUrl`. Plain constants in
# `src/LuaToolsGui/AppConfig.cs`, not environment settings, and cited by commit
# so a change upstream is traceable to a line rather than to a diff of our
# guessing.
API_BASE = "https://lua.tools"

# `AppConfig.SupabaseUrl`.
SUPABASE_URL = "https://db.lua.tools"

# `AppConfig.SupabaseAnonKey`. See the module docstring: a public client value,
# shipped in their own web bundle, and not a credential.
SUPABASE_ANON_KEY = (
    "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJpYXQiOjE3NzYwMzkzNzYsImV4cCI6"
    "MTg5MzQ1NjAwMCwicm9sZSI6ImFub24iLCJpc3MiOiJzdXBhYmFzZSJ9."
    "f_-K38u3odjltP-g_67FVmG32Vg-_-k-lNBvIaVUVBM"
)

USER_AGENT = "zaku/1 (+https://localhost)"

# Their `_http` is built with a 30-second timeout (`AuthService`), which is for
# an auth call and nothing large. Generous, because a slow link making this
# fail looks identical to the service being down.
TIMEOUT = 30

# A refresh when there is less than this left. Their `GetValidAccessTokenAsync`
# uses two minutes, and the value is theirs rather than ours because a token
# that expires in flight is the failure this is trying to avoid.
REFRESH_MARGIN = 120

# The code is six characters and single-use, with a five-minute TTL. Refusing
# anything else before it reaches the network keeps a typo from spending a
# redemption attempt that the operator would then have to wait out.
CODE_LENGTH = 6


class LoginFailed(Exception):
    """The code was refused, or the service could not be reached. Why matters."""


@dataclass
class Session:
    """A signed-in lua.tools session.

    `access` and `refresh` are the secrets. `to_dict` deliberately carries
    neither, for the reason `fixauth` states: a credential in `--json` is a
    credential in a shell history.
    """

    access: str = ""
    refresh: str = ""
    expires_at: float = 0.0
    email: str = ""
    display_name: str = ""
    extra: dict[str, Any] = field(default_factory=dict, repr=False)

    def expired(self, *, margin: int = REFRESH_MARGIN) -> bool:
        """True when this access token is unusable, or about to be.

        A session with no expiry recorded is treated as expired. That is the
        conservative direction: it costs one refresh, and the alternative is
        sending a token that might not work and reporting the 401 as "your
        token expired" when the real answer is "we never knew".
        """
        return not self.access or time.time() >= (self.expires_at - margin)

    def to_dict(self) -> dict[str, Any]:
        """Everything about the session except the two secrets."""
        return {"present": bool(self.access), "expires_at": self.expires_at,
                "expires_in": max(0, int(self.expires_at - time.time()))
                if self.expires_at else 0,
                "email": self.email, "display_name": self.display_name}


def _post(url: str, payload: dict[str, Any], *, apikey: bool = False
          ) -> tuple[int, bytes]:
    """POST JSON, and return `(status, body)` for anything the server said.

    An `HTTPError` is an answer, not a failure to reach the service, so it is
    caught and returned rather than raised. The three redeem statuses below are
    distinguished *only* because they are separated here -- mapping them to one
    message would collapse "expired" and "wrong" into a single useless one.
    """
    data = json.dumps(payload).encode("utf-8")
    headers = {"Content-Type": "application/json", "User-Agent": USER_AGENT,
               "Accept": "application/json"}
    if apikey:
        headers["apikey"] = SUPABASE_ANON_KEY
    request = urllib.request.Request(url, data=data, headers=headers,
                                     method="POST")
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
            return response.status, response.read()
    except urllib.error.HTTPError as exc:
        try:
            body = exc.read()
        except Exception:                      # a body that will not read is
            body = b""                          # still a status we can use
        return exc.code, body
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise LoginFailed(f"could not reach {url}: {exc}") from exc


def _json(body: bytes) -> dict[str, Any]:
    """A JSON object out of a response body, or `{}`.

    Never raises on shape. An answer that is not the object this expects is the
    service changing, and the caller's job is to say so in a sentence that names
    what did arrive -- not to raise `KeyError` from six frames down.
    """
    try:
        value = json.loads(body.decode("utf-8", errors="replace"))
    except (ValueError, UnicodeError):
        return {}
    return value if isinstance(value, dict) else {}


# The one Supabase endpoint that answers "is this access token good" without
# changing anything: GoTrue's own `/auth/v1/user`. A 200 is the token being
# accepted, anything else is the reason in the service's own words -- and the
# `apikey` header is the anon key, not a credential, without which the service
# answers "No API key found in request" whatever the bearer says.
USERINFO = f"{SUPABASE_URL}/auth/v1/user"
CHECK_TIMEOUT = 15


def check_token(token: str) -> dict[str, Any]:
    """Is this lua.tools access token still good? **Never returns the token.**

    Answers the question a pasted token cannot answer by itself: a token is
    opaque, and "stored" is not "works". Both a pasted token and a signed-in
    session's access token go through here, because `fixauth.lua_token` already
    renewed a session on the way past.
    """
    value = (token or "").strip()
    if not value:
        return {"ok": False, "detail": "no lua.tools token is set, so there is "
                                         "nothing to ask"}
    request = urllib.request.Request(
        USERINFO, method="GET",
        headers={"apikey": SUPABASE_ANON_KEY,
                 "Authorization": f"Bearer {value}",
                 "Accept": "application/json", "User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=CHECK_TIMEOUT) as response:
            # **The whole body, and the cap is generous on purpose.** A 400-byte
            # cut made every success answer `the token is accepted` with no
            # address in it: the body is a user object, the truncation landed
            # mid-JSON, and `_json` turns an unparseable body into `{}` -- a
            # silent loss that reads exactly like a service which does not send
            # the field. A probe's body is kilobytes; the cap is a guard, not a
            # budget.
            status, body = int(response.status), response.read(65536)
    except urllib.error.HTTPError as exc:
        status, body = exc.code, (exc.read(4096) or b"")
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        return {"ok": False, "detail": f"could not reach {SUPABASE_URL}: {exc}"}
    payload = _json(body)
    if status == 200:
        email = str(payload.get("email") or "")
        return {"ok": True,
                "detail": f"accepted, signed in as {email}" if email
                          else "the token is accepted"}
    reason = str(payload.get("msg") or payload.get("error_description")
                 or payload.get("error") or "")
    return {"ok": False,
            "detail": f"refused: HTTP {status}" + (f" {reason}" if reason else "")}


def normalise_code(code: str) -> str:
    """Uppercase and trim, because their client does and the code is a key.

    Also refuses a length this could not be. `/login` issues exactly six
    characters with a five-minute TTL, so anything else is a paste that went
    wrong, and sending it spends nothing but tells us nothing.
    """
    text = (code or "").strip().upper().replace(" ", "")
    if len(text) != CODE_LENGTH:
        raise LoginFailed(
            f"a lua.tools login code is {CODE_LENGTH} characters; that is "
            f"{len(text)}. Run `/login` in the LuaTools Discord bot and paste "
            f"the code it gives you.")
    return text


def redeem_code(code: str) -> str:
    """Exchange a login code for a magic-link token hash. `""` on failure.

    Raises `LoginFailed` with the reason, because **the three refusals are
    different problems**: `410` means the five minutes ran out, `404`/`400`
    means the code was already used or was never real, and anything else is the
    service. Their own client separates exactly these -- `Gone` to
    `Settings_BotCode_Expired`, `NotFound` and `BadRequest` together to
    `Settings_BotCode_Invalid`, and the rest to a server error.
    """
    text = normalise_code(code)
    status, body = _post(f"{API_BASE}/api/auth/code/redeem", {"code": text})
    if status == 410:
        raise LoginFailed(
            "that code has expired. `/login` issues one valid for five minutes; "
            "run `/login` again for a new one.")
    if status in (400, 404):
        raise LoginFailed(
            f"lua.tools did not accept that code (HTTP {status}). It is "
            f"single-use, so a code that has already been redeemed is refused "
            f"here too. Run `/login` again for a new one.")
    if status != 200:
        raise LoginFailed(f"the code redemption answered HTTP {status}")

    token = str(_json(body).get("token") or "").strip()
    if not token:
        raise LoginFailed(
            "lua.tools accepted the code but sent no token back. The endpoint "
            "answers `{\"token\": ...}`; anything else is a change on their "
            "side.")
    return token


def _session_from(payload: dict[str, Any]) -> Session:
    """Build a `Session` from a Supabase auth response.

    `expires_in` is preferred over `expires_at` because that is the field their
    client reads, and `expires_at` is occasionally absent on a refresh. Both are
    seconds-from-now / epoch-seconds respectively; treating one as the other is
    a number roughly fifty years wrong, so which field arrived is decided once
    here.
    """
    access = str(payload.get("access_token") or "").strip()
    refresh = str(payload.get("refresh_token") or "").strip()
    expires_at = 0.0
    if payload.get("expires_in"):
        try:
            expires_at = time.time() + float(payload["expires_in"])
        except (TypeError, ValueError):
            expires_at = 0.0
    elif payload.get("expires_at"):
        try:
            expires_at = float(payload["expires_at"])
        except (TypeError, ValueError):
            expires_at = 0.0

    user = payload.get("user")
    user = user if isinstance(user, dict) else {}
    meta = user.get("user_metadata")
    meta = meta if isinstance(meta, dict) else {}
    claims = meta.get("custom_claims")
    claims = claims if isinstance(claims, dict) else {}
    name = (claims.get("global_name") or meta.get("full_name")
            or meta.get("name") or "")

    return Session(access=access, refresh=refresh, expires_at=expires_at,
                   email=str(user.get("email") or ""),
                   display_name=str(name or ""),
                   extra={"token_type": payload.get("token_type", ""),
                          "provider": user.get("app_metadata", {})
                          .get("provider", "") if isinstance(
                              user.get("app_metadata"), dict) else ""})


def verify_magic_token(token: str) -> Session:
    """Turn a redeemed code's token hash into a real session.

    `type: magiclink` is not a convenience -- Supabase's `/verify` dispatches on
    it, and without it this is an unrecognised call rather than a session.
    """
    magic = (token or "").strip()
    if not magic:
        raise LoginFailed("no token to verify; the code redemption returned none")
    status, body = _post(f"{SUPABASE_URL}/auth/v1/verify",
                         {"type": "magiclink", "token_hash": magic},
                         apikey=True)
    if status != 200:
        raise LoginFailed(f"lua.tools' auth service rejected the redeemed code "
                          f"(HTTP {status})")
    session = _session_from(_json(body))
    if not session.access:
        raise LoginFailed("lua.tools' auth service returned a session with no "
                          "access token")
    return session


def refresh(session: Session) -> Session:
    """Trade a refresh token for a new session.

    Takes and returns a `Session` rather than a bare string so the caller cannot
    accidentally keep only half of one, and so the new expiry is stored beside
    the new token instead of beside the expired one.
    """
    if not session.refresh:
        raise LoginFailed("no refresh token stored, so this session cannot be "
                          "renewed. Sign in again with `zaku auth luatools "
                          "--code`.")
    status, body = _post(
        f"{SUPABASE_URL}/auth/v1/token?grant_type=refresh_token",
        {"refresh_token": session.refresh}, apikey=True)
    if status != 200:
        raise LoginFailed(f"lua.tools refused to renew the session "
                          f"(HTTP {status}). It has probably been revoked; sign "
                          f"in again.")
    renewed = _session_from(_json(body))
    if not renewed.access:
        raise LoginFailed("the renewal returned no access token")
    # A renewal that carries no refresh token keeps the one already held.
    # Supabase issues a new one when the project rotates them and omits it when
    # it does not, and there is no fixture here that settles which this project
    # does -- `%AppData%\LuaToolsGui` is declined by policy, not unread.
    #
    # So this keeps the old token on purpose, because the two mistakes are not
    # the same size: keeping it costs at most one wasted attempt, and that
    # attempt already fails with a message telling the operator to sign in
    # again. Discarding it stores a session that can never be renewed, so the
    # *next* refresh fails immediately and unconditionally. A confident rewrite
    # that trades a rare wasted call for a certain lockout is the wrong trade.
    return renewed if renewed.refresh else Session(
        access=renewed.access, refresh=session.refresh,
        expires_at=renewed.expires_at, email=renewed.email,
        display_name=renewed.display_name, extra=renewed.extra)


def sign_in(code: str) -> Session:
    """Code -> session, both posts. This is the whole sign-in."""
    return verify_magic_token(redeem_code(code))