# Port plan: shino, DepotDL and SMD → zaku

What is worth taking from `Bink-lab/Shino` (Go, 7 commits), `Bink-lab/DepotDL` (C#/.NET 9) and
`mcbabel/Steam-Manifest-Downloader` (Rust + Tauri), ranked by value per hour. Everything here was
read from source, not from any README.

Full feature inventories, file maps and repo links live beside this file:

- [`shino.md`](shino.md) — https://github.com/Bink-lab/Shino
- [`depotdl.md`](depotdl.md) — https://github.com/Bink-lab/DepotDL
- [`smd.md`](smd.md) — https://github.com/mcbabel/Steam-Manifest-Downloader

The third is a cross-check rather than a port: ten of its twelve features exist here already, in
some cases in a stricter form, and one of the remaining two is the metadata source §6 and the API
options table exist to argue about. §10 has the verdict; `smd.md` has the field-by-field.

## Licence, which constrains everything below

| Repo | Licence | What that means here |
|---|---|---|
| Shino | **AGPL-3.0** + trademark clause | copying its code makes zaku a derivative work — source must be offered under AGPL to anyone who uses it over a network. Take **behaviour and protocol facts**, not code. |
| DepotDL | **Apache-2.0** | translation is allowed; keep the NOTICE, attribution, and mark modified files. |
| SMD | **GPL-2.0** | stricter than Apache-2.0 and, unlike Shino, there is no network clause to argue about: a paste relicences zaku itself. Behaviour only. |

So every item below is a reimplementation from observed behaviour. Nothing here is a paste, and
items 1, 3 and 8 in particular must not become one.

## Ranked

| # | Item | From | Effort | Why |
|---|---|---|---|---|
| 1 | `oslist` normalization | shino, deleted `lua_test.go` | ~~25 min~~ **done** | fixes a real depot-selection bug |
| 2 | ryuu fixes from `/files/fixes.json` | ryuu (not a repo) | ~~25 min~~ **done** | deletes three regexes and a silent-empty failure |
| 3 | Deleted test files as behaviour specs | shino `32aa9e9^` | 1 h | 7 files, ~450 lines, port the assertions not the code |
| 4 | Conflict groups | DepotDL `ConflictGroupBuilder.cs` | 4 h | only when depots run in parallel |
| 5 | Requirements + spec compare | DepotDL `RequirementsParser.cs`, `PcSpecsHelper` | 4 h | "will it run here" before a 10 GB download |
| 6 | Anonymous PICS | DepotDL `SteamAppInfoProvider.cs` | ~~1–2 days~~ **done** (2026-10-24, as a fallback) | removes every third-party metadata source; revised after `steamcmd/api` (MIT, `steam` package) was read, then built as `steamcmd_pics.py` — §6 |
| 7 | online-fix installer | DepotDL `OnlineFixService.cs` | ~~4–6 h~~ **done** | the one fix source that ships a ready patch |
| 8 | Terminal renderer | shino `internal/tui` | 1–2 days | looks better; changes nothing functional |
| 9 | Depot retry + 120 s stuck timeout | DepotDL `DownloadService.cs` | ~~4 h~~ **done** | a dropped chunk or a silent server otherwise costs the whole depot |
| 10 | Manifest fixture set with expected verdicts | Aether `Tools/contract_fixtures/manifest/` | 2–3 h | a header parser with no malformed cases is a parser with no proof — §11 |
| 11 | CSP on the local web UI | Aether `tauri.conf.json` | 1 h | `zaku_webapp.py` sends no policy at all — §11 |

## 1. `oslist` normalization — **done 2026-10-23**

`appinfo.py` carried `"linux" in self.oslist.lower().split(",")`. That is an exact token match, so
an oslist written `win64 linux32 + macos` collapsed to one token and every OS test failed. The
same field is also written `Windows,OSX`, where an exact test never found macOS at all.

**Landed.** `appinfo.normalize_oslist` folds the aliases (`win`, `win32`, `win64` → `windows`;
`linux32`, `linux64` → `linux`; `osx`, `mac`, `macosx`, `mac64` → `macos`), keeps first-seen order,
and drops `steamos` and unknown tokens. `plan.os_matches` now normalises before comparing instead
of doing a substring test — which is where the dropped macOS depot actually happened. Ten cases in
`zaku_check.py`: the table below, `is_linux` on the space form, and `Windows,OSX` kept for a macOS
target. `1648 passed, 0 failed`.

shino's deleted test is the spec to port verbatim:

| input | want |
|---|---|
| `""` | `""` |
| `windows` | `windows` |
| `Windows,OSX` | `windows,macos` |
| `win64 linux32 + macos` | `windows,linux,macos` |
| `windows,win,unknown` | `windows` |
| `steamos` | `""` — dropped, it is not a real oslist value |

Keep `oslist_unknown` as is: empty still means "not stated", not "Windows only".

## 2. ryuu fixes — **done 2026-10-23**

`GET https://generator.ryuu.lol/files/fixes.json` is public, 154 KB, no auth: 512 apps, 520 fixes,
fields `href`, `filename`, `size`, `badges`, `extra_steps` (a string, on 2 of the 520).

**Landed.** It replaced `parse_page()`, `_parse_items()`, `_cross_check()`, the page regexes and
`STRICT` in `ryuufixes.py`. `listings()`, `for_appid()` and `fetch()` kept their signatures, so no
caller changed; `listings()` still accepts a cookie and ignores it, and `fetch()` still needs one
for the archive. The `data-dl-href` special case disappeared — that is what `extra_steps` is. The
three text strings that claimed there was no endpoint (the module docstring, the `fixes --ryuu`
help in `zakuro_cli.py`, and `README.md`) were corrected with it; the claim was true of
`/api/fixes` and `/api/fixes/list`, and missed `/files/`.

## 3. Deleted tests — 1 hour

Commit `32aa9e9` removed seven test files. They are recoverable:

```
git show 32aa9e9^:internal/lua/lua_test.go
git show 32aa9e9^:internal/tui/depots_test.go
git show 32aa9e9^:internal/download/depotos_test.go
git show 32aa9e9^:internal/dump/{cache,credentials,dump,upload}_test.go
```

Two encode rules worth owning:

- `TestSplitOSList` — the table in §1.
- `TestApplyDepotOSKeepsTouchedSelection` — OS resolution must never override a manual depot toggle.

Port them as cases in `zaku_check.py`, not as a new framework.

## 4. Conflict groups — 4 hours, not yet

DepotDL's `ConflictGroupBuilder` is union-find over each depot's file list, one lock per overlapping
group. It matters the moment two depots write the same path concurrently.

zaku runs one DepotDownloaderMod process per depot, sequentially (`fetch.py:678`), because
`-manifestfile` is single-valued. So there is nothing to lock today. Trigger: the day depots run in
parallel — build this first, in that change, not before.

## 5. Requirements and specs — 4 hours, optional

DepotDL parses `pc_requirements` and compares against the machine (`PcSpecsHelper.GetSpecs`).
zaku has `steamapi.app_details` but no requirements parsing at all.

Value is a pre-flight warning before a large download. Not needed for correctness. If wanted, source
the field from PICS or the store — both carry `pc_requirements.minimum` / `.recommended` as HTML
that needs stripping.

## 6. Anonymous PICS — ~~1–2 days~~ ~~~half a day~~ **landed 2026-10-24, as a fallback**

`DepotDL.Shared/Services/SteamAppInfoProvider.cs` speaks PICS over SteamKit with no login. In
Python this was priced as a websocket plus hand-encoded protobuf for
`CMsgClientPICSProductInfoRequest` — the second revision below is the correction: it is one
dependency and about fifty lines.

What it buys: depots, `oslist`, per-branch `buildid` and gids for apps no provider carries, with no
third party involved. It is metadata only — keys and manifest bytes still come from somewhere else,
so this does **not** reduce the byte-level dependency at all.

`appinfo.py` already parses appinfo text (`parse_app_info_print`), so only the transport is new.
Trigger: an app you actually want that no provider carries.

**Narrowed 2026-10-24** by reading SMD, which solves the same problem with the same three routes.
`smd.md` §4 compares them field by field, and the finding is not about the transport at all: zaku's
real gap was `appinfo.Depot` not carrying `osarch` or per-depot language, both of which sit in the
VDF body `parse_app_info_print` is already holding. That is an hour, not a day, and it removes the
most plausible reason anyone would reach for option B. The trigger therefore needs *two*
conditions, not one: no provider *and* a host where steamcmd is not allowed.

**Revised 2026-10-24, second pass** — the transport is not the work this section priced. The
hosted mirror zaku would have considered (`api.steamcmd.net`) is `steamcmd/api`: **MIT**, Python,
self-hostable as a container, and its `src/utils/steam.py` does the anonymous PICS call with
ValvePython's `steam` package (`SteamClient().anonymous_login()` → `get_product_info`) rather than
with the steamcmd binary. So option C is a dependency plus a cache, not 1–2 days of hand-encoded
protobuf: **roughly half a day** is the estimate now, with the cost moved from protocol work to a
new dependency in the tree (the same trade this file refuses elsewhere). The trigger is unchanged
— no provider carrying a title *and* a host where steamcmd is not allowed — and C remains the
route to take then, because the code is readable and forkable rather than a black box. MIT also
means it is the one codebase of the four this document covers that zaku could legitimately adapt
with attribution.

**Cross-checked against SMD, which already did it.** `smd.md` §4 records that SMD's `steam_pics.rs`
is the same call in Rust through the `steam-vent` crate (`Connection::anonymous` →
`CMsgClientPICSProductInfoRequest`), with no hand-written protobuf. Two independent implementations
that both skip the protobuf work is what makes "half a day plus a dependency" a price rather than a
hope. It is also the reason not to write it: SMD still fetches the `.manifest` bytes from community
archives, so PICS solves the metadata half and leaves the transfer exactly as hard as it is now.

**Landed as `steamcmd_pics.py`, 2026-10-24.** Not on the trigger this section set -- no host had lost
steamcmd -- but on the operator's request, which is a trigger too. The shape is the one predicted:
`SteamClient().anonymous_login()` → `get_product_info` → **VDF text** → the existing
`parse_app_info_print`, so there is still one parser and "the two routes agree" is true by
construction rather than by test. `load_appinfo` tries steamcmd first, falls back on
`SteamCmdMissing` only (a *refusal* is an answer and is not retried), and `ZC_APPINFO` forces either.

Measured against a live CM the same day: app 480 → `Spacewar`, `Game`, install dir `Spacewar`,
branches `public` and `previous`, two depots whose gids match `api.steamcmd.net`'s for the same app.
The dependency is the price and it is worse than "add `steam`": a bare `pip install steam` omits
`eventemitter`, `gevent` and `protobuf`, so the line is `pip install "steam[client]"` -- the one
`steamcmd/api` pins in its own `requirements.txt` -- and `available()` checks all three names rather
than one, because a half-installed package would otherwise report itself ready.

What it still does not buy: keys and manifest bytes. An anonymous session gets neither (that is why
the DLL's `AccessTokenModule` exists in Aether), so the ladder and the key pools are untouched, and
the trigger for own-PICS-and-more has not been met by this.

## 7. online-fix installer — **landed 2026-10-23**

`DepotDL.GUI/Services/OnlineFixService.cs` (31 KB, Apache-2.0). One button: find the prebuilt
online fix for this title and put it in the game folder. Nothing in zaku did this — `fixes` and
`fixapply` take an archive you already have, and `fix` deploys gbe_fork.

**Landed as `zaku onlinefix`, in about half the estimate, because the browser was not needed.**
The 4–6 h assumed a Playwright port of the Puppeteer flow. Measured on the live site, every step
the C# uses a browser for is a plain request: results and game pages are server-rendered, the
download button is an `<a href>`, and the uploads host is an Apache index. What actually took the
time was four things the C# hides, each now a check in `zaku_check.py`:

- **`charset=windows-1251`.** Decoded as UTF-8 the page becomes replacement characters and the
  button "does not exist".
- **The GET search is ignored.** `index.php?do=search&subaction=search&story=` answers with the
  latest articles; only the POST body filters. A GET port installs the wrong game's fix, quietly.
- **The root archive is the game, not the fix.** The uploads host refuses it in as many words —
  *"You cannot download game files directly from the server … only files that are located in Fix
  Repair folder"*. The fix is the 17 MB `.rar` one level down; root-first is 10 GB and a 403.
- **The listing sets `online_fix_auth`.** The archive is 401 without the cookie and 403 with only a
  Referer, so the run shares one cookie jar and sends the listing as Referer.

Substitutions: Playwright → stdlib `urllib` + `http.cookiejar`; Puppeteer's Chromium download →
none; SharpCompress → `zipfile` for `.zip`, 7-Zip/UnRAR for `.rar`/`.7z` (refused by name when
neither is installed). The STAR removal and the `.onlinefix_applied` marker are kept verbatim in
behaviour.

The C# flow, for reference:

What it actually does, in order:

1. Downloads a headless Chromium on first use (~170 MB, Puppeteer).
2. Searches `https://online-fix.me/index.php?do=search&subaction=search&story=<urlencoded name>`.
3. Scrapes `#dle-content` for anchors whose href contains `/games/`, scores each by text
   similarity, requires ≥ 0.5, takes the best.
4. Opens the game page; if the DLE login form (`[name=login_name]`, `[name=login_password]`) is
   present, submits the user's site credentials.
5. Finds the link whose text is `Скачать фикс с сервера` ("download fix from server").
6. Carries cookies to `https://uploads.online-fix.me` — a second host with its own session.
7. GETs that link, walks listing subdirectories whose names contain `fix` or `repair`, and picks the
   `.rar`/`.zip`/`.7z`; falls back to navigating the same path in the browser.
8. Downloads with 3 attempts and a Content-Length progress bar.
9. Extracts with the password compiled into the tool: `online-fix.me`.
10. Removes a STAR emulator first if one is present — restores `steam_api*.dll.bak`, deletes
    `STAR/` directories, `steam_appid.txt`, `Launch.bat` and `launch.sh`.
11. Writes `.onlinefix_applied` as the marker that it ran.

Python port notes:

- Playwright replaces Puppeteer. `playwright install chromium` is the same ~170 MB.
- Steps 6–8 are plain HTTP once the cookie jar exists: `httpx` with a client cookie store, `Referer`
  set, then parse the listing for archive hrefs.
- **RAR is the snag.** SharpCompress reads `.rar` in-process; Python needs `rarfile` plus an
  `unrar` binary on PATH, or a shell-out to 7-Zip. That is one more external tool and it has to be
  declared and located the way `steamcmd`, `steamless` and DDMod already are.
- The site's markup is the contract. `textContent.includes('Скачать фикс с сервера')` breaks
  silently the day the button is renamed, so the port has to fail loudly with the page URL rather
  than as "no fix found".
- Credentials belong in the existing `zy_provider` store, not a new config surface.

Interface, matching how the rest of the tool refuses to write by accident:

```
zaku fixes <appid> --online-fix              # match and list it, install nothing
zaku fixapply <game> --from online-fix       # install, into the journal fixapply already keeps
```

Install goes through `fixapply`'s record so `.zaku-fixes/` and the restore path keep working — the
archive is not applied raw.

## 8. Renderer — **done 2026-10-27**, `zaku_tui.py`

**Done as a reimplementation from the description, not as a port.** shino's
`internal/tui` is AGPL-3.0 and none of its code came across; what did is the shape
`shino.md` records — per-character gradient, box frame, five-row wordmark, per-stage
frame rates, `easeOutCubic` intro, compact layout under 52x14. Half-block cover art
is the one piece not built, because it needs a JPEG decoder and this repo installs
nothing; `README.md` §Backlog has the long form.

**A second pass made it the page's equal, not a subset of it.** The first version
could start one run and watch it. The browser could do four things it could not:
see and control the whole queue, ask a fix catalogue what it publishes for a
title, spend one of Ryuu's rate-limited asks, and hold the credentials those two
need. All four are rows in `zaku_tui.py` now, under four views on `tab`, and the
rule that kept it a front end survived: every one calls the same `Server` method
the route calls, the lookup is the same `--json --dry-run` argv, and the paste of
forty app ids is a split into forty jobs rather than a second loop over the
pipeline. **`Server.add_library` is the one thing that moved** -- out of the
request handler and onto `Server` -- because a rule written once for the page and
once for the terminal is exactly the second copy this repository keeps finding.

What a terminal still cannot do is what a browser gives for free: a file dialog,
an event stream, drag-and-drop, and cover art. The first three have terminal
equivalents (a path, a 33 ms poll, a path) and the fourth has none without a
dependency.

shino's `internal/tui` is good: per-character gradient, half-block cover art (`▀` fg/bg), per-stage
frame rates, `easeOutCubic` intro, compact mode under 52×14. It is also a full day or two in Python
(`curses` or `rich`) for zero functional gain.

If a nicer front end is wanted, the cheaper move is finishing the web view in `zaku_webapp.py`,
where the CSS does the gradient and the cover art is an `<img>`.

Copying `renderGradientText` or `thumbnailLines` verbatim is AGPL code landing in zaku. The shapes
described in [`shino.md`](shino.md) are enough to reimplement both from scratch.

## 9. Depot retry and the stuck timeout — **done 2026-10-23 / 2026-10-24**

Two things `fetch.py` did not have, both out of `DepotDL/Services/DownloadService.cs`: three
attempts per depot, and a child that has produced nothing for 120 s stopped so the next attempt
can start. The retry landed first (2026-10-23); it is what made the second one necessary rather
than nice, because **an attempt only exists if the child exits** — and a content server that
stops answering leaves the child alive, silent, with the pipe open. The read loop blocks on that
pipe, so there was no timeout anywhere: not the retry loop, not the job, not a backoff.

| DepotDL | here |
|---|---|
| 3 attempts, `2 s × attempt` between them | same — `RETRY_ATTEMPTS`, `RETRY_BACKOFF` |
| 120 s stuck timeout on the byte counter | 120 s (`STUCK_TIMEOUT`) on **no output and no change in the destination's size** |
| kills the child, then retries it | kills it, flags `DepotResult.stuck`, and the retry passes `-validate` |
| `-validate` on every run | on a resume and after a stall, off otherwise |

The third row is the one worth porting *differently*, and the reason is a property of the format
rather than of either tool: a child stopped mid-file leaves that file at full length and
part-written, because depot files are preallocated. A retry without `-validate` matches the size,
skips the file, and exits 0 over a hole — the same trap `download_depot`'s own docstring records
for an ordinary resume. Upstream pays for `-validate` on every run; this pays it only where a hole
can exist.

**Two signals because neither is enough.** The destination's size does not move while a
preallocated file is being filled, and a child can transfer without printing, so "produced
nothing" means *neither* moved. Validation is the one phase the automatic kill stands down for:
hashing writes nothing and can print nothing for minutes on a large depot, and killing it would
redo the same pass three times and then report a depot that was never at fault. A stop request is
unaffected — only the automatic kill yields.

**Not ported from the same file:** the provider fallback after a depot fails (pull the app's zip
from ryuu/hubcap, import its manifests, retry that depot). The provider ladder in `fetch.run_one`
already asks for a package before planning, so this would be a second provider call per failed
depot for a manifest the ladder has usually already failed to get. Conflict groups are §4 and
still not built.

## 10. SMD — reviewed 2026-10-24, nothing to port wholesale

`mcbabel/Steam-Manifest-Downloader` is GPL-2.0 and its feature list overlaps this one almost
entirely: disk-space preflight, gbe_fork, SteamStub detection, the store API, a resume checkpoint,
a download queue, a library view, a proxy field, a Steam shortcut writer. Nine of the twelve are
already here or deliberately different (`smd.md` §2); one is a genuine absence — a proxy option, a
day of opener plumbing plus a dependency for SOCKS, so a decision rather than a port; and two are
out of scope by design — the variant picker serves the fetch-at-apply-time model zaku replaced on
purpose, and the Mono/Linux SteamStub path is non-Windows patching. The one idea inside the nine
that cannot be taken is the intra-depot chunk watermark: it needs a chunk loop this tool does not
have, and `-validate` answers the failure it prevents.

What is worth taking is small and cheap: `osarch`/language in `appinfo.Depot` (~1 h), an override
on the free-space refusal (~30 min), the cover URL in `steamapi.StoreApp` (~1 h), `buildid`-based
"update available" (~2 h), and queue persistence if a queue ever outlives one sitting (4–6 h) —
with the proxy held back until someone wants to decide about a SOCKS dependency (1 day).
`smd.md` §3 has the table and §4 has the metadata decision; no code is copied, and the licence is
the reason that sentence is not a formality here.

## 11. Aether — read 2026-10-24, the changelog is the asset

`michelegoku3/Aether` is a Windows Steam toolkit in two halves: `AetherDesk` (Tauri 2, React + Rust)
and `AetherDLL` (C++ DLLs injected into the running Steam client). It installs Lua and manifests the
way zaku does and then keeps going — spoofed ownership, a masked presence identity, suppressing the
"from the library of" banner — which is why the DLL half is not a porting candidate at all: zaku
stops at the game folder on purpose and never touches the client.

The useful half is `docs/changelog.md` — 451 lines covering `AetherDesk 1.5.0` and `AetherDLL 1.0.0`,
written by the maintainer as failure modes rather than features. Four of them land on shapes zaku has:

- **A snapshot that cannot resolve every manifest must fail, not insert old depots.** zaku's version
  pinning has the same failure available; refusing beats debugging a half-pinned library later.
- **An installer that applied nothing is an error, not a success.** The equivalents here are
  `fixapply.apply` and `onlinefix.install`, and both already hand back the files they wrote — so the
  check is cheap. Whether an empty result reaches the user as success is not asserted anywhere, which
  is the part worth an hour.
- **A GID above 2^53 rounds silently in a browser.** `zaku_webapp.py` hands `json.dumps` output to
  the UI and GIDs are 64-bit. Unverified here — a test, not a bug report.
- **A local web UI with no `Content-Security-Policy`.** There is no CSP header and no `http-equiv`
  anywhere in `zaku/*.py`. Aether enabled one and pinned it with a snapshot test that fails unless
  the change is reviewed; the pattern costs an hour.

Its one structural idea is smaller than it first looks: **a corpus of structurally malformed
manifests with a table naming the expected verdict for each**. `manifest_check.py` is not bare — it
holds three real manifests (`real_234`, `real_4019221`, `real_658621`) and already refuses empty,
non-magic and truncated bytes with a specific reason (`manifest_check.py:211–217`). What it does not
have is a malformed case that is not a *prefix* of a real file: a wrong version, a bad section count,
chunk offsets that do not tile a file, a four-byte wrong magic. Those are the shapes a corpus adds,
and one assertion per any of them is cheaper than the seven-blob set the repo ships.

Licence is settled. The repo is custom non-commercial share-alike over GPL-3.0 SFF, but **the
maintainer gave permission** (recorded 2026-10-24 on the vault card), so the fixture set can be
adapted rather than only reimplemented. Attribution stays — `Licenses/CREDITS.md` is what Aether asks
of anyone reusing it, and it costs a line. The vault's `resources/Aether.md` carries the
table, the permission record and the greps each verdict rests on.

## Do not port

| Thing | Where | Why |
|---|---|---|
| self-update, update checker | DepotDL `UpdateCheckerCore.cs`, Velopack | phones his GitHub releases on every start |
| store view, DLC index, image proxy | DepotDL `SteamStoreService`, `SteamDlcService` | all through `api.bonker.dev` |
| donation pipeline — dump, QR login, upload | shino `internal/dump`, `tui/donate.go`, `-dump*`, `-upload` | uploads your library to `shino.my` and pays his quota; see the note below |
| per-provider key store, bundle import | shino `library/credentials.go`, `tui/bundle.go` | `zy_provider` keys and `Local` zip already cover it |
| CDN chunk rotation | shino `internal/download/download.go` | zaku's transfer is a subprocess; there is no chunk loop here to rotate |
| `api.steamcmd.net` as a planning source | SMD `depot_sources.rs` | a third copy of data steamcmd already gives, carrying no field the VDF lacks; MIT and worth *reading* instead — `smd.md` §4 and §6 above |
| intra-depot chunk watermark | SMD `steam_chunks.rs` | needs the chunk loop zaku does not have; `-validate` covers the hole it prevents |
| the DLL half — Steam hooks, wire packets, presence, ownership spoof | Aether `AetherDLL/` | zaku never touches the Steam client; the whole half assumes a program zaku is not |
| portable self-updater | Aether `updater/`, DepotDL `UpdateCheckerCore.cs` | a self-replacing install zaku does not have, phoning GitHub on every start |

**The dump goes with the upload.** `internal/dump` exists to build `shino-donation.zip`: the PICS
walk finds what the account owns, `GetDepotDecryptionKey` fetches the keys, `upload.go` posts the
result to `shino.my`, and the site pays the donor in download quota. Remove the donation and what
is left is "list what this account owns", which `licenses` and `owned` already answer — with no
login. The one reusable fact in the module is the CM pacing and protobuf shape, and §6 takes the
anonymous **app-scoped** version from DepotDL instead, because it needs no account at all. So this
is not a feature to strip later; it is not a porting candidate.

On the CDN row: shino's retry is good — round-robin start per chunk, tokens cached by `TokenHost`,
a 30 s negative cache per failed host, and give-up only when every host fails. It becomes portable
the day zaku owns the transfer instead of shelling out, and that is a separate, much larger change.

## API options

Four choices, not mutually exclusive. Cost is in maintenance, not just build time.

| Option | What changes | Effort | Dependency added | Capability gained |
|---|---|---|---|---|
| **A. Status quo** | nothing | 0 | none | providers + key pool + mirror, all present |
| **B. Lazy bonker** | `detail=full` per app, cached by `change_number`, fall back to providers on failure | 2 h | one more call to his server | depot list, `oslist`, branches, buildids, gids |
| **C. Own PICS** | anonymous CM session in `appinfo.py` | 1–2 days | none | same as B, no third party, plus offline reuse |
| **D. Own catalog** | nightly names sweep with your own Web API key → `names.json` | 2 h | a free Steam Web API key | replaces bonker's app list only, not its depot data |

Recommended: **A**, plus §1 and §2 above. B and C solve a problem you have not hit — no provider
carrying a title you want. C is the better version of B when that happens; skip B so the code only
gets written once. D is only interesting for search over the full catalogue, which `steamapi`
partially covers today.

Ruled out regardless: making any of these the only path. All three third-party services are single
operators with no SLA, quotas, and one already lost an endpoint to a Valve change.

A fifth option — SMD's cached `api.steamcmd.net` mirror — is not on the table as a *planning*
source, for the reason B is weaker than C: it adds an operator to a path that already has Valve's
own answer. `smd.md` §4 has the comparison, including the one thing it genuinely wins (one GET
instead of a child process per app, which a local `app_info_print` cache would win without the
operator).

The trust objection that sentence implies is withdrawn: `steamcmd/api` is MIT, self-hostable, and
its PICS client is 50 lines over ValvePython's `steam` package. That makes it the reference
implementation for option C rather than a rival to it — see §6's revision, which also moves C's
estimate from 1–2 days to about half a day plus a dependency.

## Sequence

1. `oslist` normalization + its test cases — **done 2026-10-23**
2. ryuu fixes from JSON — **done 2026-10-23**
3. port the two behaviour specs into `zaku_check.py` — 1 h
4. run `python zaku_check.py` and fix anything the new cases surface
5. online-fix installer (§7) — **done 2026-10-23**
6. depot retry, then the 120 s stuck timeout (§9) — **done 2026-10-23 / 2026-10-24**
7. `osarch` and `config.language` in `appinfo` (`smd.md` §3 item 1) — **done 2026-10-24**, all three
   keys. `oslist` and `osarch` are read from the depot's `config` block (top level kept as a fallback
   for old dumps), `buildid` from `depots/branches/<branch>`, and `role` reads a language pack off
   `config.language` before it looks at the depot's name. The same read exposed the low-id rule:
   Portal numbers its content 401-410, so `Depot.role` called the whole game config and a default
   run selected nothing. The rule is now the app's own numbering — see `CHANGELOG.md`, 2026-10-24
8. `--force` on the free-space refusal (`smd.md` §3 item 2) — 30 min, and the only item on this list
   that fixes a run which is currently unstartable rather than adding a capability
9. three or four structurally malformed manifests with their expected reasons (§11) — ~1 h; a
   gap-fill beside `manifest_check.py`'s real fixtures and truncation sweep, not a corpus
10. CSP on the local web UI (§11) — 1 h
11. then stop. What is left has a trigger, not a date: a provider-less title (§6) or parallel depots
    (§4); cover URL and `buildid` "update available" when the library panel is next touched
    (`smd.md` §3 items 3–4); queue persistence when a queue outlives one sitting (§3 item 5);
    `--proxy` when a host needs one (§3 item 6); artwork when the library view needs it (§2.10).
    Nothing from Aether's DLL half, SMD's chunk watermark or either repo's metadata mirror is on
    this list, and the `Do not port` table is where that stays true

## Verifying each step

- §1: add the six-table rows as cases; `is_linux` on `win64 linux32 + macos` must become True.
- §2: `listings()` must return 512 apps / 520 fixes, **and that is a fixture now**, not a remembered
  count: the recorded `/files/fixes.json` body was recovered from this host's `%TEMP%` on 2026-10-24
  and committed as `real_ryuu_catalogue.json`, which `fixes_check` parses whole. Both `extra_steps`
  entries are still checked; `python zakuro_cli.py fixes --ryuu <appid>` still fetches.
- §3: `python zaku_check.py` green, and the new cases must fail when the fix is reverted.
- §10 / `smd.md` §3 item 1: `Depot` must carry `osarch` for a depot whose app info has it, and
  `role` must report a language depot from `config.language` without needing a name that says so;
  both go red if the parse line is reverted.
- §11 fixtures: each new malformed blob must be refused with its *specific* reason (the pattern
  `manifest_check.py:217` already sets), not merely refused; a parser change that starts accepting one
  has to go red.
- §11 CSP: the header must be present on every response the local UI serves, and a snapshot of the
  policy must fail when it changes, or the next edit removes it in silence.
- §9: the retry checks in `_fetch_job_checks`, and the eleven `_watchdog_checks` -- four of them
  running real child processes with `STUCK_TIMEOUT` shortened to half a second, since a stub that
  returns `stuck=True` says nothing about whether a silent child is ever killed. Eight mutations
  under `_redability.py --only "watchdog:"`, all red.
