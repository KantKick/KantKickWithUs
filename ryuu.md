# Ryuu — the API as documented, and as measured here

`generator.ryuu.lol` publishes a per-game fix: a lua pinning a build plus depot
keys, or an archive of the same, behind one of three credentials. This file is the
reference the code cites, kept in the repo because the docs are read through a
browser and the decisions taken from them are not.

Every section below is labelled **documented** (what `generator.ryuu.lol/api`
says, read 2026-10-25) or **measured** (a fact established from this repo, with
the date). The distinction is the point of the file: the archive route was
"documented" for a day before anybody could show it worked, and `CHANGELOG.md`
2026-10-23 keeps the record of what that cost.

## The four endpoints

| Endpoint | Parameters | What it does | In zaku |
|---|---|---|---|
| `GET /api/download/{appid}` | `file_type`, `branch` | the generator: the lua/keys package for one app | `provider.Ryuu.fetch` — `zaku get --provider ryuu`, `zaku plan`, the page's Fetch |
| `GET /requestupdate` | `appid`, `branch` (default `public`) | ask for the fix of the build Steam serves now | `ryuufixes.request("update")` — `zaku fixes <appid> --ryuu --ryuu-request update`, and the page's **Ask Ryuu for an update** |
| `GET /request` | `appid` | ask for a title that is not in the catalogue to be added | `ryuufixes.request("game")` — `--ryuu-request game`, and the page's **Ask Ryuu to add this title** |
| `GET /requestbranch` | `appid`, `branch` (**required**) | ask for a non-public branch to be packaged | `ryuufixes.request("branch")` — `--ryuu-request branch --ryuu-branch NAME`, and the page's **Ask Ryuu for this branch** with its name field |

Two more endpoints matter and `/api` does not document them, because they are not
the generator:

| Endpoint | Credential | What it is |
|---|---|---|
| `GET /files/fixes.json` | none (public) | the fix catalogue — 154 KB, 512 games, 520 fixes, measured 2026-10-23 |
| `GET /fixes/<name>.zip` | session or key | the archive a catalogue entry links to, `206 application/zip` measured 2026-10-23 |

`/fixes` (the HTML page) is a `302` to `/login`; the catalogue is the JSON above.
`ryuufixes.listings()` reads the JSON and needs nothing; `ryuufixes.fetch()`
downloads an archive and needs a credential.

## Auth: three routes named, two implemented

All four `/api` endpoints say the same thing, verbatim:

    Auth: session / auth_key parameter / X-Auth-Key header

and the archive's own 401 names the same three, one of them by a different name:

    {"error":"Login, auth_key, or auth_code required.","status":"unauthorized"}

| Route | Sent as | In zaku | Status |
|---|---|---|---|
| `Login` | `Cookie: session=…` | `fixauth.store`, `ryuufixes._credential_headers` | **measured**: `206` on the archive, on the same host and the same page |
| `auth_key` / `X-Auth-Key` | `X-Auth-Key: …` header | same function | **measured**: `206` on the archive with the cookie suppressed (12,228,026-byte Forza Horizon 6 archive, 2026-10-23), and `206` on `/api/download` |
| `?auth_key=` | query parameter | **deliberately not sent** | documented, and rejected here as a design: a key in a URL is a key in somebody's access log, and the header carries the identical credential without the leak |
| `auth_code` | — | **not implemented** | named by the server's 401 and documented nowhere; a guessed credential is a request that cannot work |

**The cookie and the key are not the same session.** Measured 2026-10-23: the
fix-site cookie that downloads an archive answers
`403 Invalid or expired session` on `/api/download/440`. Two auth domains on one
host, and the *key* is the credential that works on both — which is why
`ZY_RYUU_KEY` is the route to reach for and the cookie is the fallback.

**Both are sent when both are held**, because the server decides: measured, a
bogus key beside a valid cookie still downloaded the archive, so an unusable key
does not veto a good session. A 401 therefore has three different sentences
(`ryuufixes._refusal_note`) rather than one: key refused, cookie refused, or both.

## `file_type` — documented values, one measured difference

Documented: `lua` for the `.lua`, `manifest` or omit for the `.zip`.

Measured 2026-10-23 against a live key, and the two forms are **not the same
content**:

| `file_type` | Body | Difference |
|---|---|---|
| omitted (default) | zip holding the lua + `<depot>_<manifest>.manifest` | the lua **pins** `setManifestid` |
| `lua` | bare text/plain | the lua has that line **commented out** |

The default is what every call site asks for, and it is load-bearing rather than
cosmetic: `plan.py`'s manifest precedence reads those pins. `provider.FILE_TYPE_LUA`
exists and nothing asks for it yet; `provider.FILE_TYPE_MANIFEST` exists because
the docs name it, but the docs also say `manifest` and omitted both return a
`.zip` — an unmeasured distinction is not one worth spending a request on.

## `branch`, and the trap in it

- **Download.** `branch` is only sent when it is not `public`. Measured: `branch=public`
  on `/api/download` answers `{"error":"Game not found"}` with a 404, and that is
  indistinguishable from "this title is not on offer". A wrong branch and a
  missing game are different problems, so `provider.Ryuu.fetch` omits the
  parameter entirely rather than sending the default.
- **`/requestupdate`.** The docs give `public` as the default *and* send
  `branch=public` in their own example, so an explicit branch there is passed
  through as given. The two endpoints really do behave differently here; it is
  the service's difference, not a preference.
- **Quoting.** A branch name is operator input, so `ryuufixes.request_url` quotes
  it: unquoted, `a&b=c` arrives as two parameters and the branch asked for is `a`.

## The three request endpoints

**Documented** and **unmeasured**, unlike the archive and the gate. They are not
lookups: each one asks a person at Ryuu to generate something, and all three are
rate limited. That is why they are a command the operator runs
(`--ryuu-request update|game|branch`) and never something a batch does on its way
past. The page draws all three under Ryuu's tab; the branch one carries the name
it needs in a field beside it, because that name is the thing being requested and
nothing else knows it.

Measured once, 2026-10-25: `/request?appid=440` with the stored session and key
answered `2xx`, so the credentials the docs promise do reach these endpoints. The
body was not recorded, and nothing here claims one: what can be asserted offline
is asserted in `fixes_check.py` — the path each kind maps to, the quoting, the
headers, the refusals, and that the branch runs **before** the catalogue is read.

That ordering is the whole of `request`: it exists for a title Ryuu does not
list, and `ryuufixes.for_appid` raises "not on Ryuu" for exactly that app id. A
branch that resolved the game first could never ask for one to be added.

Exit codes are two, not three: **0** the service accepted it, **2** it did not.
The service's own sentence is printed in both cases, because "already queued"
and "slow down" are sentences only the body has. `--dry-run` prints the URL and
sends nothing, credential or not.

## Where the key lives

Nowhere in this repo. The docs' own `curl` examples carry a live key; it is not
copied here, because a credential in a file is a credential in a git history.

```
zaku auth ryuu --key <KEY>      # stores it; never printed back
ZY_RYUU_KEY=<KEY> zaku ...      # or one run, no file
zaku auth ryuu --cookie         # the other route: a session pasted from a browser
zaku auth status               # presence and origin, never a value
```

Resolution order is the argument, then `ZY_RYUU_KEY`, then the store — see
`fixauth.ryuu_key()`.

## What reads what

| Question | Reads | Needs |
|---|---|---|
| does Ryuu have a fix for this game? | `/files/fixes.json` | nothing |
| what does that fix claim to be? | the same JSON (`badges`, `extra_steps`) | nothing |
| is my credential any good? | `/api/download/1` — a 404 `Game not found` means the gate opened on the *game*, not on you | the credential |
| give me the archive | `/fixes/<name>.zip` | session or key |
| give me the package | `/api/download/<appid>` | session or key |
| ask for a fix | `/requestupdate`, `/request`, `/requestbranch` | session or key, and one of a rate-limited allowance |

`/api/download/1` is the probe deliberately: app id 1 is not a game anybody
wants, and its answer separates "credential refused" (401) from "credential fine,
no such game" (404). A key and no key answer the identical 401, so probing can
never distinguish "wrong key" from "ignored key" — which is why the measurement
that settled the header route was a real archive, not a probe.
