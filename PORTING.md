# Port plan: shino and DepotDL → zaku

What is worth taking from `Bink-lab/Shino` (Go, 7 commits) and `Bink-lab/DepotDL` (C#/.NET 9),
ranked by value per hour. Everything here was read from source, not from either README.

Full feature inventories, file maps and repo links live beside this file:

- [`shino.md`](shino.md) — https://github.com/Bink-lab/Shino
- [`depotdl.md`](depotdl.md) — https://github.com/Bink-lab/DepotDL

## Licence, which constrains everything below

| Repo | Licence | What that means here |
|---|---|---|
| Shino | **AGPL-3.0** + trademark clause | copying its code makes zaku a derivative work — source must be offered under AGPL to anyone who uses it over a network. Take **behaviour and protocol facts**, not code. |
| DepotDL | **Apache-2.0** | translation is allowed; keep the NOTICE, attribution, and mark modified files. |

So every item below is a reimplementation from observed behaviour. Nothing here is a paste, and
items 1, 3 and 7 in particular must not become one.

## Ranked

| # | Item | From | Effort | Why |
|---|---|---|---|---|
| 1 | `oslist` normalization | shino, deleted `lua_test.go` | 25 min | fixes a real depot-selection bug |
| 2 | ryuu fixes from `/files/fixes.json` | ryuu (not a repo) | ~~25 min~~ **done** | deletes three regexes and a silent-empty failure |
| 3 | Deleted test files as behaviour specs | shino `32aa9e9^` | 1 h | 7 files, ~450 lines, port the assertions not the code |
| 4 | Conflict groups | DepotDL `ConflictGroupBuilder.cs` | 4 h | only when depots run in parallel |
| 5 | Requirements + spec compare | DepotDL `RequirementsParser.cs`, `PcSpecsHelper` | 4 h | "will it run here" before a 10 GB download |
| 6 | Anonymous PICS | DepotDL `SteamAppInfoProvider.cs` | 1–2 days | removes every third-party metadata source |
| 7 | Terminal renderer | shino `internal/tui` | 1–2 days | looks better; changes nothing functional |

## 1. `oslist` normalization — 25 minutes

`appinfo.py:151` is `"linux" in self.oslist.lower().split(",")`. That is an exact token match, so
an oslist written `win64 linux32 + macos` collapses to one token and every OS test fails.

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

## 6. Anonymous PICS — 1–2 days, only if the long tail bites

`DepotDL.Shared/Services/SteamAppInfoProvider.cs` speaks PICS over SteamKit with no login. In
Python that is a websocket plus hand-encoded protobuf for `CMsgClientPICSProductInfoRequest`.

What it buys: depots, `oslist`, per-branch `buildid` and gids for apps no provider carries, with no
third party involved. It is metadata only — keys and manifest bytes still come from somewhere else,
so this does **not** reduce the byte-level dependency at all.

`appinfo.py` already parses appinfo text (`parse_app_info_print`), so only the transport is new.
Trigger: an app you actually want that no provider carries.

## 7. Renderer — do not start

shino's `internal/tui` is good: per-character gradient, half-block cover art (`▀` fg/bg), per-stage
frame rates, `easeOutCubic` intro, compact mode under 52×14. It is also a full day or two in Python
(`curses` or `rich`) for zero functional gain.

If a nicer front end is wanted, the cheaper move is finishing the web view in `zaku_webapp.py`,
where the CSS does the gradient and the cover art is an `<img>`.

Copying `renderGradientText` or `thumbnailLines` verbatim is AGPL code landing in zaku. The shapes
described in [`shino.md`](shino.md) are enough to reimplement both from scratch.

## Do not port

| Thing | Where | Why |
|---|---|---|
| self-update, update checker | DepotDL `UpdateCheckerCore.cs`, Velopack | phones his GitHub releases on every start |
| store view, DLC index, image proxy | DepotDL `SteamStoreService`, `SteamDlcService` | all through `api.bonker.dev` |
| donation upload | shino `dump/upload.go`, `tui/donate.go` | pays his quota, uploads to `shino.my` |
| per-provider key store, bundle import | shino `library/credentials.go`, `tui/bundle.go` | `zy_provider` keys and `Local` zip already cover it |
| CDN chunk rotation | shino `internal/download/download.go` | zaku's transfer is a subprocess; there is no chunk loop here to rotate |

On that last one: shino's retry is good — round-robin start per chunk, tokens cached by `TokenHost`,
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

## Sequence

1. `oslist` normalization + its test cases — 25 min
2. ryuu fixes from JSON — **done 2026-10-23**
3. port the two behaviour specs into `zaku_check.py` — 1 h
4. run `python zaku_check.py` and fix anything the new cases surface
5. stop here unless a provider-less title, or parallel depots, actually happens

## Verifying each step

- §1: add the six-table rows as cases; `is_linux` on `win64 linux32 + macos` must become True.
- §2: `listings()` must return the same 512 apps / 520 fixes the page scrape gave (a count carried
  forward from that measurement -- the scrape itself is gone), including both
  `extra_steps` entries -- measured 2026-10-23, it does; `python zakuro_cli.py fixes --ryuu <appid>`
  still fetches.
- §3: `python zaku_check.py` green, and the new cases must fail when the fix is reverted.
