# Steam-Manifest-Downloader — feature triage

`mcbabel/Steam-Manifest-Downloader` (SMD): a Rust core with a Tauri shell, a GUI manifest
browser and downloader. Read at `main` on 2026-10-24.

**This is not a file map like [`depotdl.md`](depotdl.md) or [`shino.md`](shino.md).** It is the
triage of twelve features against what zaku already does, read from six files named in §1, so
every claim below is tied to a decision rather than to a directory tree. Both of those repos were
candidates for a port; this one is mostly a cross-check — the useful output is the six items in §3,
five of them under a day, and one decision in §4.

## Licence: GPL-2.0 — stricter here than either previous repo

| Repo | Licence | What it means |
|---|---|---|
| Shino | AGPL-3.0 | behaviour only; copying would make zaku AGPL over a network |
| DepotDL | Apache-2.0 | translation allowed with NOTICE and modified-file marks |
| **SMD** | **GPL-2.0** | **any copied code relicences the whole of zaku to GPL-2.0** |

Apache-2.0 code can be translated into a differently-licensed work; GPL-2.0 code cannot. So
nothing in this document is a paste, and the §3 items are shapes to reimplement from observed
behaviour, the same rule `PORTING.md` set for Shino. Read the licence before opening the editor,
not after.

## 1. What was read

| File | What the triage used from it |
|---|---|
| `src-core/src/services/steam_downloader.rs` | the depot loop and where a run's progress is written (§2.5) |
| `src-core/src/services/steam_chunks.rs` | the chunk plan and its resume watermark (§2.5) |
| `src-core/src/services/steam_manifest.rs` | manifest parsing: file list, chunk hashes, per-depot size (§2.1, §2.5) |
| `src-core/src/services/manifest_code_provider.rs` | the short manifest codes the UI accepts in place of raw ids (§5) |
| `src-core/src/services/install_state.rs` | what survives a restart, per app (§2.6) |
| `src-core/src/services/depot_sources.rs` | where depot metadata comes from and in what order (§4) |
| `src-core/src/services/steam_pics.rs` | the anonymous PICS client, and the depot fields it fills (§4) |
| `src-core/src/services/depot_info.rs` | `api.steamcmd.net`, its 7-day per-app cache, and the fields it answers (§4) |

## 2. Twelve features against what is already here

### 2.1 Disk space — present, and zaku is the stricter of the two

`zakuro_cli._free_space_check` plus `steamcmd.free_bytes` refuses before a transfer starts, with
`MIN_FREE_BYTES` as a floor and "cannot measure" treated as a go-ahead rather than as zero. SMD
asks and continues. The one thing zaku does not have is a way to override the refusal, because
there is no flag to say "I know, the depot is on another volume". This is the cheapest item in
the document and the only one that is a defect rather than a nicety: a legitimate run on a
small system volume is currently unstartable by design.

### 2.2 gbe_fork — present, and deliberately different

`fix.py` → `engines.py` (DLL chosen by what the game ships) and `goldberg.py`
(`steam_settings/`, `steam_appid.txt`, native `steam_interfaces.txt`, `configs.app.ini` with
`[app::dlcs]`), plus `--restore`. zaku **vendors** the payload; SMD fetches variants from GitHub
at apply time. That is a policy about reproducibility and offline use, not a gap. Not a candidate.

### 2.3 DRM detection and Steamless — present, and zaku decodes more

`prep.py` decodes the SteamStub header rather than pattern-matching it, `steamless_unpack.py`
unpacks, `autopatch` runs both over every executable and keeps originals as `.drm.bak`. SMD's
mono-on-Linux path is moot: zaku refuses non-Windows patching by design, and says so.

### 2.4 Steam Store API — present, missing the artwork field

`steamapi.py` has `app_details`, `dlc_ids`/`dlc_entries`, store search and `StoreApp`. What it
does not surface is the cover/header URL, which is the one field a library view needs and the
only reason to touch this module for §2.8.

### 2.5 Resume from a checkpoint — different granularity, not a better one

`checkpoint.py` records app + depot + **manifest**, and validates against a `stat` census of the
destination, with `--validate` to force the expensive path. SMD's is *intra-depot*: a chunk
watermark inside a partially written file.

The two are not comparable. A chunk watermark requires owning the transfer, and zaku's transfer
is `DepotDownloaderMod` in a subprocess — `fetch.py` has no chunk loop to watermark. What zaku
has instead is the property that made `-validate` necessary (`PORTING.md` §9): a killed child
leaves the file at full length and part-written, so the resume is verified, not remembered.
Porting the watermark means porting the downloader, which is a different project.

### 2.6 Download queue — present, missing the parts that survive a restart

`batch.py` (one failure does not stop the list, non-interleaved logs, two-stage stop) and
`jobs.py`. Missing: a queue that persists across restarts, reordering, and "shut down when done".
SMD's queue survives a restart because `install_state.rs` persists per-app state; zaku's does not,
for the same reason its GUI has nowhere else to put it. For zaku this is four to six hours of
`jobs.py` and a JSON file, and it is only worth it if a queue is ever longer than one sitting.

### 2.7 Live depot metadata — present, and the parser is where the gap is

`appinfo.parse_depots` reads `oslist` (`appinfo.py:508`, the value taken at `:549` from the
depot's `config` block, because Steam stopped writing it on the depot itself; a dump carrying
both keeps the top-level one), and `osarch` from the same block at `:553`. `parse_app_info_print`
likewise takes `buildid` from `depots/branches/<branch>` when `common/buildid` is absent
(`_branch_buildid`, `appinfo.py:407`). All three were fixed on 2026-10-24 after a live PICS run.
`config.language` is read at the same place and `role` consults it before the depot's *name*
(`_looks_like_language`, `appinfo.py:335`), so a language pack called nothing at all is still a
language pack.

That last read turned up the number rule: Portal's depots are 401-410, so every one of them was
`config` and a default run selected no content depot. `parse_depots` now marks an app whose own
numbering sits entirely below `FIRST_APP_DEPOT`, and `role`/`is_content` read that — see
`CHANGELOG.md`, 2026-10-24. Nothing in §4 changes: the answer was in the VDF.

`--osarch`, `--all-languages` and `--all-archs` still exist as pass-throughs to DepotDownloaderMod
(`zakuro_cli.depots_extra_flags`), so selection works; what changed is that zaku's own table can
now say which depot is the 64-bit one.

### 2.8 Library with covers, search, filter — partial

`library.py` is JSONL, append-only, and survives the folder being moved; the web UI has a
`#games` panel. Missing: covers (needs §2.4's artwork field), search/filter/sort, and an
"update available" comparison — the last of which is a `buildid` compare against app info. The
`buildid` is now read (`appinfo._branch_buildid`, 2026-10-24), so what is missing there is the
comparison and a field to keep it in.

### 2.9 Proxy — absent, and it is a real absence

Nothing in zaku takes a proxy. `urllib` honours `HTTP_PROXY`/`HTTPS_PROXY` by accident in
`cdn`, `provider`, `ryuufixes`, `steamapi` and `gmrc`, and nothing else does — `steamcmd`,
`DepotDownloaderMod` and `steamless` are child processes that ignore it entirely. SMD's UI has
one field. Adding `--proxy` for HTTP/HTTPS is a day, because the stdlib needs an opener built per
call site; SOCKS5 needs a dependency this repo does not have and would have to justify.

### 2.10 Add to Steam Library — the shortcut, and grid art

zaku has `acf.py`, which registers an app as *installed* so Steam's own UI shows it. SMD writes a
non-Steam shortcut into `shortcuts.vdf` and drops grid art beside it. Those are different
answers to the same problem and the ACF one is more durable — no shortcut to break when Steam
rewrites the file, no binary-VDF round trip. The part worth taking is the artwork, attached to
whatever registration was already written. One to two days, and the risk is concentrated in the
binary VDF: back up, refuse while Steam is running, and never rewrite a file the parser only
half-understands.

### 2.11 Manifest variant picker — not a candidate

SMD lets the user choose between provided variants of a fix. zaku vendors one payload on purpose
(§2.2). Taking the picker means taking the fetch-at-apply-time model it exists to serve.

### 2.12 Mono-on-Linux Steamless — not a candidate

Out of scope by the same rule as every other non-Windows patch path.

## 3. What is actually worth taking

| # | Item | Effort | Why |
|---|---|---|---|
| 1 | ~~`osarch` and `config.language` in `appinfo.Depot`~~ — **done 2026-10-24** | ~1 h | the gap §4 is mistaken for a metadata-source gap; it was a missing field |
| 2 | `--force` on the free-space refusal, the spelling `install`, `fix` and `fetch` already use | ~30 min | a legitimate run is currently unstartable |
| 3 | cover/header URL in `steamapi.StoreApp` | ~1 h | one field; unblocks §2.8 without a new source |
| 4 | "update available" from `buildid` | ~2 h | falls out of #1 and the existing `checkpoint.py` census |
| 5 | queue persistence, reorder, shut-down-after | 4–6 h | only if a queue outlives one sitting |
| 6 | `--proxy` for HTTP/HTTPS across `cdn`, `provider`, `ryuufixes`, `steamapi`, `gmrc` | 1 day | the one real absence in §2 — and SOCKS adds a dependency, so it is a decision to take deliberately |

Item 6 is not a port: SMD has one text field and a GUI that reads it, while zaku's five HTTP
call sites build their own `urllib` openers and three of its subprocesses would ignore the flag
regardless. Taking it means an opener factory threaded through those modules and a declared
answer for `steamcmd`/`DepotDownloaderMod`/`steamless`, neither of which SMD has to solve.

Everything else in §2 is either already better here, blocked on owning the transfer, or a
different product.

## 4. Does a Windows steamcmd make PICS unnecessary? — yes, on this host

The question came from SMD's architecture: it reads PICS anonymously, so it needs no steamcmd at
all. zaku's `appinfo.py` calls `steamcmd +app_info_print`, which sounds like a Windows problem —
except Valve ships steamcmd for Windows, and zaku only patches on Windows anyway.

**What SMD actually talks to, corrected by reading the tree on 2026-10-24.** "It uses the Steam API"
is true of no single thing; there are four sources and they do different jobs:

| Source | File | What it answers |
|---|---|---|
| Own PICS client — `steam-vent`, `Connection::anonymous`, `CMsgClientPICSProductInfoRequest` | `steam_pics.rs` | depot names, `oslist`/`osarch`/`language`, `dlcAppId`, `role` (platform/shared/DLC/language), `lowViolence`, `optionalDlc`, `sharedInstall`, `manifestGid` — the working path for a download and for the emulator's merge scan |
| `https://api.steamcmd.net/v1/info/{appid}`, cached 7 days per app | `depot_info.rs` | `oslist`, `osarch`, `language`, `size_bytes`, `download_bytes`, `manifest_gid` — used from store search, not the download path |
| User-configured manifest archives — GitHub raw, archive.org, any HTTP base holding a `branches/` layout | `depot_sources.rs` | the `.manifest` bytes, probed per app with Found / Missing / Inconclusive / NoSources |
| Request-code providers + `store.steampowered.com/api/storesearch` | `manifest_code_provider.rs`, `hubcap_api.rs`, `manifest_hub_api.rs`, `ops/search.rs` | a manifest request code for a gid (`manifest.steam.run`, `gmrc.wudrm.com`, Hubcap, ManifestHub), and game names |

So Valve's official Web API appears exactly once, for store search. The depots come from PICS —
implemented here with the `steam-vent` crate rather than hand-rolled protobuf, which is the Rust
shape of the same shortcut `PORTING.md` §6 takes from `steamcmd/api` — and the manifest **bytes**
come from community archives, which is the part PICS does not help with at all.

More to the point, zaku asks Valve first on this path. `zakuro_cli.load_appinfo` asks steamcmd
first, and since 2026-10-24 a missing steamcmd falls back to `steamcmd_pics.py` — an anonymous CM
session in Python, rendered into the same VDF parser (`ZC_APPINFO` forces either route). Both are
Valve's answer. So a mirror would not be adding a capability; it would be adding a **third copy of
the same answer**, cached, in the path `PORTING.md`'s API options table already recommends leaving
alone (option A). `steamcmd.app_info_print` tries `+login anonymous` first and a real login second,
and anonymous is enough for public app info (`steamcmd.py:37`). Whether that operator can be trusted is a separate question, and the
answer below is yes — which does not change the decision, and the reason it does not is the second
row of the table.

What each route actually buys:

| | steamcmd today | `api.steamcmd.net` mirror | own PICS |
|---|---|---|---|
| branch list, `buildid`, gids, `maxsize` | yes | yes | yes |
| `osarch`, per-depot language | **read from the VDF** | in the JSON | in the response |
| no tool install, no first-run update | no | yes | yes |
| one GET instead of a child process per app | no | yes | no — a CM session, plus a PICS client |
| works where steamcmd cannot be installed | yes, via the PICS fallback | yes | yes |
| third party in the metadata path | no | **yes** — but see below | no |

The two cost rows — no tool install, one GET instead of a child process — are the only honest
argument for either alternative, and they are about *cost*, not capability: `batch`/`jobs` over
fifty ids spawns fifty children. The fix for that is caching `app_info_print` locally — zaku
already caches provider manifests and depot keys — not adopting an operator.

### The trust question — answered by reading it, not by reputation

The mirror is not a black box. `api.steamcmd.net` is [`steamcmd/api`](https://github.com/steamcmd),
MIT, Python, and every part of it is inspectable:

| Thing | Fact |
|---|---|
| Licence | **MIT** — unlike Shino's AGPL or SMD's GPL, adaptation is permitted with attribution |
| Self-hosting | `docker pull steamcmd/api:latest`, `docker run -p 8000:8000`; helm chart and infra-as-code in the same org |
| Freshness | a public status page, and `CACHE_EXPIRATION=120` by default — two minutes, not days |
| The data path | `src/utils/steam.py`: `SteamClient().anonymous_login()` → `get_product_info`, i.e. ValvePython's `steam` package speaking PICS over the CM |

That last row is a correction to this document, not decoration. **The service is not a front end
for the steamcmd binary.** It is anonymous PICS in Python — the same route `PORTING.md` §6 costed
at 1–2 days of hand-encoded protobuf — already written, already cached, already public. So the
objection "one person's server" was the wrong objection to make: the code can be read, forked and
self-hosted, and the technique it demonstrates is the one this repo already wanted.

What open source does not buy: **MIT buys auditability, forking and self-hosting, not correctness
or uptime.** What it does remove is the specific risk `PORTING.md` named — an operator quietly
losing an endpoint to a Valve change — because here the code is on GitHub and the image is on
Docker Hub. If the hosted instance went away, `docker run` is the whole recovery plan.

The `osarch` row is the one that changes the plan. "zaku has no `osarch`" is not a reason to add a
metadata source; the field is in the response zaku already parses, two lines from the `oslist` read
in `parse_depots` (`appinfo.py:481`). Adding the mirror first would be adding a dependency and then
still not reading the field.

**Decision.** No mirror as the metadata source for planning: steamcmd is free on this platform,
authoritative, and Valve's own answer on that path — with the anonymous-PICS fallback beside it
since 2026-10-24 — and a mirror cannot carry a field the VDF already has. But the trust objection in `PORTING.md` is withdrawn — this is MIT code anyone can
read, run and fork, with a two-minute cache.

The real consequence was a price revision, and then a build: `steamcmd_pics.py` landed on 2026-10-24
from exactly this shape — `anonymous_login()` → `get_product_info`, rendered as the VDF text
`parse_app_info_print` already reads — and was measured against a live CM on app 480 the same day.
It is the fallback for a missing steamcmd, not a replacement: app info only, so keys and manifest
bytes are untouched. The dependency it moves into the tree is `pip install "steam[client]"`; the
extra is not optional, since a bare install omits `eventemitter` and `gevent` and the import fails.
B remains an operator whose code you can read, and stays unused.

What lands now is still the `appinfo` field, because it is the one thing both routes were missing —
and two of its keys, `oslist` and `buildid`, are read from their current homes as of 2026-10-24;
`osarch` and `config.language` are the half still open.

## 5. Do not port

| Thing | Where | Why |
|---|---|---|
| `api.steamcmd.net` as a planning source | `depot_sources.rs` | §4: it carries no field the VDF lacks, and steamcmd already answers on that path — the code is MIT and worth reading instead |
| intra-depot chunk watermark | `steam_chunks.rs` | needs a chunk loop zaku does not have; `-validate` covers the failure it prevents |
| fetch-variant fix picker | GUI | the vendored payload is the policy |
| mono/Linux Steamless path | `steam_downloader.rs`'s caller | zaku refuses non-Windows patching by design |
| typed manifest codes | `manifest_code_provider.rs` | `--manifest` already takes an arbitrary id; codes are UI sugar |

## 6. Where each claim was checked

- §2.7 and §4: `parse_depots` at `appinfo.py:508` (`oslist` from the depot's `config` block at
  `:549`, `osarch` at `:553`, `language` beside it), `_branch_buildid` at `appinfo.py:407`, the
  `Depot` fields at `appinfo.py:116–211` (`osarch`, `language`, `content_below_threshold`),
  `_looks_like_language` at `appinfo.py:335` — which reads the name, with the reasoning for that at
  `appinfo.py:103` — against the VDF body `parse_depots` holds.
- §4: `zakuro_cli.load_appinfo` (`SteamCmdMissing` → PICS fallback since 2026-10-24, else
  `SystemExit`), `steamcmd.app_info_print:501` (anonymous then real), `steamcmd.py:37`.
- §2.1: `zakuro_cli._free_space_check`, `steamcmd.free_bytes`, `MIN_FREE_BYTES`.
- §2.5: `checkpoint.py`, and `PORTING.md` §9 for why the verify exists.
- §2.6: `batch.py`, `jobs.py` — no persistence file between them.
- §2.9: no `--proxy` in `zakuro_cli.py`; `urllib` opener construction in `cdn.py`, `provider.py`,
  `ryuufixes.py`, `steamapi.py`, `gmrc.py`.
- §2.10: `acf.py`; no `shortcuts.vdf` anywhere in the tree.
- §4 trust table, read 2026-10-24: `github.com/steamcmd` (five MIT repos, `api` at 93 stars,
  `docker`, `website`, `helm`, `platform`), `steamcmd/api` `README.md` for the self-hosting steps
  and `CACHE_EXPIRATION=120`, `src/utils/steam.py` for `anonymous_login()` and
  `get_product_info`, and `src/job.py` (Celery) against the README's FastAPI web service for the
  two-service split.
