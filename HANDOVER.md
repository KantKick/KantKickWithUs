# HANDOVER.md

**Rewritten 2026-10-18.** The previous handover, written by the session that
finished the RUNE work, described a tree at `fac5275` with three docs uncommitted
and one open question. Both of those are now settled: the docs were committed, the
tree is clean, and the open question was answered. Two sessions of work have
landed since.

Repo: this directory. Branch tip: read `git log -1 --oneline`; this line names
no hash on purpose, because the hash it used to carry went stale. Working tree:
run `git status` before trusting any claim about it.

There are **two open threads**, and they are unrelated. Do not let one session
start another by accident.

| # | thread | state | where |
|---|---|---|---|
| 1 | attribution: what a patched folder says about who patched it | **landed 2026-10-20**: both placements, write-if-absent | section 1 |
| 2 | Higurashi Ch.3 downloader, platform tier | **fixed 2026-10-19**: evidence split landed; the tier's non-firing remains a hypothesis | section 2 |
| 3 | a hubcap-free, `.lua`-free, `.NET`-free download path | **closed 2026-10-20**: the tool targets unowned titles, where GMRC returns `0`, so the chunk half is moot; the manifest half is already covered | section 2b |

Read `CHANGELOG.md` for the findings and `README.md` for the user-visible
behaviour. `PROJECT.md` holds the repo's own engineering rules -- read the
"engineering rules" section before writing any test.

---

## 1. Attribution - landed 2026-10-20

**The ask.** The operator wanted a little credit in the cracks so nobody can claim
them as their own, and specifically asked whether some of the DLLs could be named
`zakuro`-something.

**The answer to the rename is still no, and it is structural.** Every filename
the emulator depends on is dictated by something outside this repository:

| file | dictated by |
|---|---|
| `steam_api.dll` / `steam_api64.dll` | the **game's own PE import table**, as a literal string |
| `steamclient.dll` / `steamclient64.dll` | the same |
| `winmm.dll` / `version.dll` | the game's imports; `prep.PROXY_NAMES` reads which from the import table |
| `coldloader.dll` | our own proxy DLL imports it by name, and `coldloader.dll` hardcodes it |
| `steam_settings/` | a literal **inside the prebuilt `steam_api.dll`** |

This was checked, not recalled: strings were extracted from the vendored
binaries. `steam_api.dll` carries 28,350 distinct strings including
`steam_settings`, `configs.app.ini`, `configs.main.ini`, `configs.user.ini`,
`configs.overlay.ini`, `steam_interfaces.txt`, `steam_appid.txt`, `stats.json`,
`EMU_MISSING_INTERFACE.txt`, `depots.txt`, `installed_app_ids.txt`,
`achievements.json`, `branches.json`, `gc.json`, `items.json`, `mods.json`,
`leaderboards.txt`, `playtime.txt` and more.

A case-insensitive scan for `zaku` across every vendored binary returns exactly
**one** hit: `vendor/loader/{x86,x64}/coldloader.dll` contains
`\zaku-loader.log`. Both `steam_api` builds, both `steamclient` builds and both
`coldloader-proxy` builds return `[]`.

Embedding a marker in the binaries remains out of reach: `vendor/gbe_fork` is
nine prebuilt DLLs plus assets, with **no source**. A version resource naming
this tool means vendoring Goldberg's C++ and building it, which replaces
hash-pinned binaries. That is a toolchain project, not a patch.

### What was built

The operator picked **both** placements, with **write-if-absent** for the file:

| half | where | behaviour |
|---|---|---|
| `Zakuinfo.txt` | `attribution.py` (`credit_text`, `write`) | `Patched by zaku <version> on <date>.`; written only when the file does not exist; journalled only when this tool created it |
| ini header | `goldberg.app_config()` | `; Written by zaku <version>. Goldberg's per-application settings.` |

`fix.finish` and `autopatch.finish` call the credit writer, so every successful
patch path that wrote something carries it. `fixjournal.tool_version()` supplies
the version from `zakuro_cli.VERSION` (late import, same pattern as
`fetch.py:1101`) with `"(unknown version)"` as the fallback.

### The bug the full run caught

The first version keyed on `state == PATCHED and ok`, and the 2026-10-20 run
found two failures immediately: **`PATCHED` does not mean "wrote something".** A
run with both engines excluded (`--no-emulator --no-steamless`) succeeds by doing
nothing and still ends `PATCHED`, so the credit and its journal landed in a
folder the exclusions were meant to leave untouched. The guard is now
`(out.emulated or out.unpacked)`, and `_attribution_checks` has a check plus a
mutation for it. `autopatch` needs no such guard: its only `PATCHED` paths follow
a real `goldberg.apply` result.

### Constraints, and how each is satisfied

1. **It must go in the journal's `created` list.** `goldberg.restore` undoes
   exactly what the journal mentions; an untracked credit would survive
   `--restore` as litter. `attribution.write` records the file through
   `fixjournal.record`, and `--restore` removes it (checked).
2. **It must not clobber `Zakuinfo.txt`.** That is `buildinfo`'s parseable record
   of depot and manifest ids for a fetched game. Two layers protect it: the
   writer returns `None` when the file exists, and a fetch-written record is
   never journalled as ours (so an undo cannot delete it).
3. **A credit must not read as a build record.** `buildinfo._from_text` scans for
   `^\s*(\d+)\s+(\d{6,})\s*(.*)$` depot rows and only sets `tool_version` on a
   `-- fetched by zakuro-cli` line; the credit sentence matches neither, so
   `buildinfo.read()` returns `None` and `verify`/`infer_appid`/`library` cannot
   mistake a patched folder for a build holding zero depots.

### Evidence

- `_attribution_checks`: 11 checks (credit written, names tool and version, not
  a build record, journalled, second write leaves a hand-edited file alone,
  fetch record never overwritten, never journalled, record still readable,
  `--restore` removes it, ini header, excluded run writes no credit).
- `_autopatch_checks`: a real patch leaves the credit and journals it, and
  `buildinfo.read()` on the patched folder is still `None`.
- `_redability.py`: **6 new mutations, 6 of 6 red.** The driver's baseline guard
  refuses to measure on this host because 15 service-dependent `fetch`/`login`
  checks fail; the six were measured with the driver's own apply -> child ->
  verified-restore loop, each firing the intended check.
- `zaku_check`: **1504 passed, 17 failed** -- the same 15 service-dependent
  failures plus the two host-dependent `A Date with Death` ones; the excluded-run
  regression is green again. `prep_check` 57, `selftest` 482, `manifest_check` 48.

`Zakuinfo.txt` is already skipped by `_holds_game_files` in `zakuro_cli.py`, so a
credit file does not make a fetch look like a resume.

---

## 2. Higurashi Ch.3 - the platform tier

The old handover's section 4 asked *why did `platform_from_listing` not fire on
the original run?*, and said to settle that before writing any code. **That is
settled. Do not re-investigate it.**

| question | answer |
|---|---|
| Was it key-resolution ordering? | **No.** The keys were trusted lua keys, not the refused community database. |
| Were the manifests undecodable? | **No.** All three Ch.3 manifests carry `filenames_encrypted=False`. |
| Then what? | The tier **missed the package-local manifest sidecars** and was forced through the mirror, which is a different fetch path. |
| Why is the original output unavailable? | No zaku-side run log survived, so the plan-time HTTP failure cannot be recovered from disk. |

So the fix is **a fetch-side sidecar preference**, not a `plan.py` tier change:
`fetch.py` should prefer manifests sitting beside the lua/package over asking the
mirror.

**Landed 2026-10-21.** `fetch.manifest_listing` now reads the package's own
manifest first, before the `<out>` root, before the cache and before the mirror,
and checks it against the depot and manifest being asked for before adopting it.
The tier, the fail-open policy, the no-network contract and the three-tier order
are all unchanged; the fix is where §2 said it belonged.

**This is the row in the table above, and it is the whole answer.** "The tier
missed the package-local manifest sidecars and was forced through the mirror,
which is a different fetch path" — that is the mechanism, and it has been closed
at the fetch side. It is *not* a claim about the original Ch.3 run: that run's
output is not on disk and §2 says it is unrecoverable.

The `plan.py` work from the old section 5 -- **A**, **B**, **C** and **E** --
**landed 2026-10-19**, and this paragraph said otherwise until 2026-10-23.
`unread` is split into `unread` (a name or `oslist` placed the depot) and
`no_evidence` (nothing did, with a louder note naming the three fixes);
`DepotPlan.os_evidence` carries `oslist`/`name`/`listing`/`none` in `to_dict()`;
and a manifest that is present but has no usable key is its own row reason. The
defect this closed is the one that paragraph used to describe: a depot kept with
*zero* evidence was presented exactly like one positively confirmed, which
contradicted `README.md`'s claim that "kept is never mistaken for a verdict".
Twelve checks in `_platform_checks` and three `os evidence:` mutations hold it
(`PLAN.md` §2). **D** -- the post-download foreign-depot warning -- was never
built, is still optional, and should be asked about rather than assumed.

Do **not** change: the fail-open policy, `plan.py`'s no-network contract, or the
three-tier order (`oslist` -> name -> listing). Reasons are in the old section 6,
which still hold -- the cost asymmetry is that a false negative puts a Linux
depot in a Windows folder and a false positive leaves a folder with no game in it.

Line numbers in the old version of this table went stale every time a file grew,
so it names symbols now; search for them rather than trusting a line.

| thing | path |
|---|---|
| the two buckets | `plan.build_plan`, the `unread` and `no_evidence` lists (search `no_evidence`) |
| `os_evidence` | `plan.DepotPlan.os_evidence` and `os_evidence_of` |
| the tier gate | `plan.build_plan` -- `elif listing is not None and row.manifest_id > 0:` |
| the tier | `plan.platform_from_listing` |
| the listing injection | `fetch.build()` -> `fetch.manifest_listing()` |
| where the sidecar preference lives | `fetch.manifest_listing`, package sidecar first |
| the contaminated folder | `C:\Users\Mfree\zakuro-depots\Higurashi When They Cry Hou - Ch.3 Tatarigoroshi` |
| its manifest cache | `C:\Users\Mfree\zakuro-depots\.zaku\depotcache\` (all three present) |
| a lua that works | `C:\Steam\config\stplug-in\472870.lua` -- **read only, never write to `C:\Steam`** |
| seam list to extend | `_redability.py`'s `MUTATIONS` list (search `os evidence:`) |

This command works, and is how the good tree was produced:

```
zaku get 472870 --provider "C:\Steam\config\stplug-in\472870.lua" \
     --os windows --no-config-vdf --out C:\zaku-test\ch3
```

---

## 2b. A hubcap-free, `.lua`-free, `.NET`-free download path - researched, then closed

**The ask** (implicit in the current stack): `zaku get` depends on three outside
things -- hubcap/`ryuu` `.lua` for metadata, the `.lua` key tables for entitlement,
and a `.NET` **DepotDownloaderMod** subprocess per depot for bytes. Can any of them
go, and is a pure-Python transfer real? **No code was written.** This is the
findings record, and it ends with the thread **closed** (see the gate section): the
tool targets unowned titles, where the transfer path is blocked server-side.

### What was read

Five repos at source:

| repo | url | bears on the question? |
|---|---|---|
| SMD (`jericjan`) | https://github.com/jericjan/SMD | **yes** — hubcap-free manifest fetch/decrypt |
| MCbabel SMD | https://github.com/MCbabel/Steam-Manifest-Downloader | **yes** — default Rust engine `steam-vent`: anonymous login → GMRC → **chunk download + decrypt, no `.NET`** |
| steamroom | https://github.com/landaire/steamroom | **yes** — pure-Rust crate: chunk download/decrypt/decompress, CDN pool |
| DepotDownloaderMod | https://github.com/SteamAutoCracks/DepotDownloaderMod | the `.NET` binary zaku drives today |
| steam2-winfsp | https://github.com/dr3murr/steam2-winfsp | no — WinFSP mount helper |
| Aether | https://github.com/michelegoku3/Aether | no — greenluma-style unlocker |
| steam2_downloader | https://github.com/extremebleem/steam2_downloader | no — Steam2 torrent browser/extractor (needs .NET 10; no Steam3 path) |

**SMD (`jericjan`) proves the manifest half; MCbabel SMD and steamroom show the
chunk half.** The other repos add nothing. (The 2026-10-19 read named only three
"no" repos and missed the two Rust ones; see the `### Re-read 2026-10-20` note in
`CHANGELOG.md`.)

### What SMD proves

`jericjan/SMD` (Python, `steam[client]>=1.4.4`, `pyproject.toml`) is a working
manifest tool that is hubcap-free by construction, and its source says so:

| SMD site | what it shows |
|---|---|
| `smd/steam_client.py` | anonymous PICS replaces hubcap: `SteamClient.anonymous_login()` then `get_product_info(app_ids)` |
| `smd/manifest/id_resolver.py` | gid read from `depots[depot_id].manifests.public.gid`; fallbacks walk `depotfromapp` and DLC `listofdlc` |
| `smd/manifest/downloader.py:download_single_manifest` | the manifest body is a plain `httpx.get` (`http_utils.get_request_raw`) of `{cdn}/depot/{d}/manifest/{m}/5/{req_code}`; `CDNClient` is used only to pick the content server (`cdn_client.get_content_server()`), not to move the bytes |
| `smd/http_utils.py:get_gmrc` | the request code is fetched from a **base64-obfuscated third-party endpoint** (+ Morrenus fallback) -- a crutch, not self-computed |
| `smd/manifest/crypto.py:decrypt_filename` | its own AES ECB-IV-then-CBC manifest decryptor, same construction as `cdn.parse_manifest` |

**And what it does not:** `download_manifests` writes
`depotcache/{d}_{m}.manifest` and stops. No chunk loop, no chunk decrypt. Its own
README lists **`aria2` / `axel`** as the transfer (`third_party/aria2c`, `axel` on
Linux), so it is not a manifest-only tool whose bytes the Steam client moves --
aria2/axel move them -- but it still has no chunk loop of its own. So SMD is prior
art for the **manifest** half only.

**And what it needs:** SMD's README pre-requisites say "This program **requires
that GreenLuma is installed**", and its features add AppList management. It is not
a GreenLuma-free specimen; it is prior art for the manifest *technique*, and the
chunk half is shown elsewhere (below).

### The three sub-problems, separated

| sub-problem | status |
|---|---|
| hubcap / `.lua` metadata | **solved in theory** -- anonymous PICS replaces hubcap |
| manifest decrypt | **solved in theory** -- three independent implementations of one format |
| chunk transfer (`.NET` removal) | **shown** -- `steam-vent` (MCbabel SMD) and `steamroom` download, decrypt and decompress chunks with no `.NET`; gated only by the GMRC response |

`cdn.py`'s surviving half (`manifest.luastools.xyz`, `README.md` line 416) is the
right half: SMD's bare-`httpx` manifest GET is a second confirmation the URL is
static, and zaku may not even need the GMRC endpoint for manifests it mirrors.

**The chunk half is shown by two pure-Rust tools.** `MCbabel/Steam-Manifest-Downloader`
(`smd.mcbabel.de`, v1.5.0) ships a **default built-in Rust engine (`steam-vent`)**:
"anonymous login, manifest request codes, chunk download and chunk decryption, all
in process, with no .NET involved"; DepotDownloaderMod (.NET 9) is the *optional*
engine. `landaire/steamroom` (Rust crate) implements the same: manifest
parse/decrypt, chunk decrypt + decompress (AES-256-CBC, Valve LZMA, Valve zstd,
zip), CDN server pool. Neither needs `.NET`. So the old "chunk transfer — OPEN,
unshown by anything read" is retired; what remains is the GMRC entitlement
response.

### The blocker is a question, not a technique

SMD's auto path reads gids from appinfo, which carries them for **owned or
public** content; for unowned it degrades to manual/steamdb. That is the same fork
the GreenLuma research hit. The web (depotdownloader.com's manifest deep dive,
SteamDB's `GetManifestRequestCode` write-up) pins the mechanism: since May 2022 a
short-lived request code is issued per `(app, depot, manifest, branch)`, gated on
the asking account's entitlement, identical for all users; `0` is a refusal; the
**January 2025 lockdown** stopped codes for deep history on most games; the gate
is server-side and keyed to entitlement, not IP, so retries/VPNs/tool swaps do
not move it.

- **owned** -> a code is issued -> a `.NET`-free transfer is demonstrated
  (`steam-vent` / `steamroom`). Plan = PICS metadata + luastools manifest + a spike
  of one Rust engine against one real owned app to retire the `.NET` subprocess.
- **unowned / old** -> code `0`, server-side; entitlement forging enters scope and
  the blocker is sourcing keys + manifests, unsolved by any public tool.

**Resolved 2026-10-20: the tool targets *unowned* titles, so the mode is moot, not
deferred.** The operator settled the question this was gated on -- "the whole point
of the tool is to download unowned games" -- and that lands squarely on the
**unowned** branch. GMRC returns `0` server-side, keyed to entitlement, for exactly
the games this tool exists to fetch; no client-side work moves it. So a `.NET`-free
chunk engine, even built perfectly, would fetch **none** of the target catalogue:

- the **manifest half stays useful** and is already covered -- the luastools mirror
  (`cdn.fetch_manifest`) is a plain anonymous GET, and `zaku get`/`zaku auto` take
  the provider package path, which sidesteps GMRC entirely;
- the **chunk half is walled** for the tool's purpose. The two Rust tools remain the
  proof that a `.NET`-free chunk path *exists* -- they are not a plan, because the
  path is only reachable for content the account owns, which is not what this tool
  downloads.

Thread 3 is therefore **closed**, not parked. Do not build the mode. If the tool's
scope ever changes to owned content, the spike described above is the whole plan and
needs no new research.

### Corrected 2026-10-21: the closure was right about Steam's GMRC and wrong about what that means

**One sentence in the paragraph above was falsified, and it is the sentence the
closure rests on.** It says a request code is refused "server-side, keyed to
entitlement" -- which is true of **Steam's own** request-code service and false of
the whole route. The code does not have to come from Steam.

Measured on 2026-10-21, on depot 472871 / manifest 7768828227208668591 -- a title
this tool has no licence to, and the one behind the Higurashi Ch.3 run:

```
GET https://gmrc.wudrm.com/manifest/7768828227208668591
  -> 200, a bare decimal -- a request code, issued with no session and no entitlement
GET https://steampipe.akamaized.net/depot/472871/manifest/7768828227208668591/5/<code>
  -> 200, 154,764 bytes, a zip wrapping the 193,034-byte manifest
```

The manifest's header says `depot 472871 / manifest 7768828227208668591 /
filenames_encrypted=True` -- the **original**, where the mirror serves the same
build pre-decrypted at 140,742 bytes with `filenames_encrypted=False`. Decrypted
with the depot key it yields **914 paths**, the identical path set the mirror's
pre-decrypted copy gives.

**So the two claims that were closed against are now measured, and both need
restating:**

| | before | after |
|---|---|---|
| "a request code cannot fetch a manifest without the CM session that issued it" (`cdn.py`'s own docstring, until 2026-10-21) | taken on faith from the web | **false** -- a code from a third party fetches it, with no session |
| "that URL 404s, because it was never how manifests are fetched" (`cdn.py`'s comment, until 2026-10-21) | taken on faith from the web | **false** -- the URL is right; a *valid* code was the missing part |

**What has NOT changed.** The **chunk** half is still not a route for this tool:
chunks still need a CDN auth token from a CM session, `zaku` still drives
DepotDownloaderMod for the bytes, and the two Rust engines are still prior art
rather than a plan. `gmrc.py` fetches a **manifest**; it does not fetch content.
And the codes are **per-request and ephemeral** -- every call returns a different
code for the same manifest -- so they are not a credential and not a cache key.

**What this changes is that the route is now a choice, and the choice has a
price.** A request-code service is told which manifest ids are wanted. That is a
list of the builds being chased, handed to somebody else's infrastructure. The
default since 2026-11-05 is `auto`, and the price is bounded by the same rule that
was already there: it falls back only on an absence, so the code service is asked
only when the mirror **and** the archive both said they do not have the build. A
fault is still reported rather than routed around, and `--manifest-source mirror`
is the way to promise no third party is in the path at all. See *Choosing where a
manifest comes from* in `README.md`, and `gmrc.py` for the long form.

**One more measurement, for whoever reads this next.** The chunk fetch was tried
and does not need a token either -- `GET https://steampipe.akamaized.net/depot/472871/chunk/<sha>`
returns 270,528 bytes with no token at all -- but the payload did not decompress,
because `cdn.decompress` implements the `VZa`/`zv` variant and the content host
serves the `VZa` + CRC32 + LZMA-alone one. **So "chunk fetch needs no token" is
measured and "chunk decrypts to the right file" is not.** That is a one-function
gap in `cdn.decompress`, not an unknown, and it is not needed by anything this
tool does today.

**cs.rin.ru was read this session and adds no mechanism.** `f=20` (Developer
Forum) and `f=22` (Steam Content Sharing) are members-only (index public; plain
`curl` -> 401). Read with a session, it is a file-distribution/request channel --
searches for `GetManifestRequestCode` and `hubcap` return 0 matches. The one
Thread-3-relevant release is **`Manifesto -- Steam3 Manifest+Chunk generator`**
(`t=159676`, frickinfire, 2026-07-12, `.NET`), which **generates** Steam3 chunks
and an unsigned manifest from local content for TIN/Steam3 emulators (`--depot-key`,
`--pack-format vz|zip|raw`, `--lzma-dict`, `--lzma-algorithm`, `--chunk-size`) --
the generation side of the same VZ/LZMA container `cdn.py` and `steamroom`
describe, not a download path.

**A hubcap specimen is on disk, outside the repo.** `..\luas\2130460.lua` (FATAL
FRAME / PROJECT ZERO: Mask of the Lunar Eclipse) is a real hubcap output with
inline depot keys and commented-out `setManifestid(...)` lines -- the live shape
of the metadata/entitlement half. It is beside the `zaku` repo, not inside it, so
nothing is committed.

---

## 2c. `zaku getraw` - the raw path, built

**This is a shipped route, not research.** §2b above closed the *hubcap-free
transfer* question; this section is a different thing that came out of the same
session: the operator holds four `depot:manifest` rows for a Call of Duty beta
and wants the bytes, and **every existing route demanded a `.lua` be
manufactured first** just to be allowed to use two numbers they already have.

`zaku getraw --app-id A --depot D:M` skips the plan entirely. It reads the pairs
and drives the same per-depot DepotDownloaderMod subprocess every other route
ends in -- no provider package, no `.lua`, no `plan.build_plan`, no `Package`.
It shares no plan/lua/package logic with `get`/`plan`/`auto`/`luatools`; the only
thing it reuses is the subprocess driver (`fetch._run_depot`), which is the
point.

| file | what it carries |
|---|---|
| `fetch.py` | `parse_raw_depots`, `run_raw`, `_RawPlan` (a shim with only `appid`/`tokens`, **not** a `Plan` subclass), `_write_raw_keys`, `_raw_key_lines` |
| `zakuro_cli.py` | `cmd_getraw` + `_raw_depot_text`; the `getraw` subparser (`--app-id` required, `--depot` repeatable, `--depot-file`, `--depotkey`, `--keys-file`) |
| `zaku_webapp.py` | `KINDS["getraw"]` with `target_flag: "--depot"`; `_argv` gained the `target_flag` concept so the page's paste is one flag value, not a positional |
| `static/index.html` | a "Get by depot" panel posting `kind: "getraw"` |

**Why `--app-id` is required and uncheckable here:** DepotDownloaderMod addresses
its CDN session by app, and a depot id does not imply its app, so there is no
default and no guess. **Entitlement is unchanged** -- it still comes from the
Steam CM handshake the child performs, so an unowned or locked depot is refused
there with the child's own message. **A key is needed only if a depot is
encrypted**, and is supplied the same way as everywhere else (a `depot;key`
file, never the child's argv).

**The route deliberately invents nothing.** It will not look up a branch, pick a
platform, or verify the pair against anything: a wrong manifest id is a download
of the wrong build and nothing here says so. That is the trade the operator
asked for -- the two numbers are treated as the whole request.

**Still open, and unknowable from the repo:** the app id these four depots
belong to, and whether they are encrypted / keys are held. The dry run confirms
the plan is right ("would fetch 4 depot(s) for app ..."); an actual fetch needs
those two facts from the operator. No live download has been run.

---

## 2d. `zaku archive --add/--tag` - extras and a name

The operator asked the archiver (`zaku archive`) to (1) carry up to five extra
files or folders into the game folder before packing, so they ride **inside** the
archive, and (2) let the `[ZAKURO]` tag on the output name be changed. Both are
in.

| file | what it carries |
|---|---|
| `archive.py` | `MAX_EXTRAS = 5`; `ExtrasError`; `stage_extras(game, items)`; `_merge_tree`; `output_name(game, tool, tag="")` now takes a tag override; `build(..., tag="", extras=None)` stages extras **before** `_walk` so the count is what lands |
| `zakuro_cli.py` | `cmd_archive` passes `tag`/`extras` and catches `ExtrasError`; the `archive` subparser gained `--add PATH` (`action="append"`) and `--tag TAG` |
| `zaku_webapp.py` | `KINDS["archive"]` gained `--tag`/`--add` in `value_flags`; `_argv` taught that a **list** value emits the flag once per item |
| `static/index.html` | **both** the folder panel and the Games panel gained an extras text area (one path per line) and a tag box, sent with the Pack button |

**Decisions the operator locked, and why they read the way they do:**

- **Copies stay in the game folder.** Removing them after the pack would make the
  folder and the archive disagree about what the game is, and a second run over
  the same items finds them already present and does nothing -- which is what
  makes it repeatable. A no-op second run is the feature, not an accident.
- **A folder merges rather than replacing.** `--add D:\Mods\HD` lands as
  `<game>\HD\` with its contents; if a folder of that name is already there, the
  trees merge (`shutil.copytree(..., dirs_exist_ok=True)`) rather than the run
  refusing or clobbering the game's own files.
- **Five, and refused by name.** The copies land loose in the game folder, so an
  unbounded number of them is an unbounded copy. Over the limit says so; a
  missing extra refuses **before** compression starts, not after an hour of it.
- **The tag is a parameter, not a rewrite.** `output_name(game, tool, tag="")`
  falls back to `[ZAKURO]` on an empty tag, so the default is unchanged and every
  existing caller that passes no tag gets the old name byte for byte.

**The bug the argv change existed to prevent:** a list-valued `value_flags` entry
handed to `str(value)` emits `--add ['C:\a.txt', 'C:\b.txt']` -- one bogus path
that looks like a value. `_argv` now iterates a list and emits `--add a --add b`;
`zaku_check` asks this directly.

## 2e. The archive manifest source - landed 2026-10-21

**This is the second unlocked part of §2b, and it is shipped.** `PLAN.md` §6
item 1 said the repository had one manifest host and no redundancy; the
Internet Archive holds a per-file snapshot of ManifestHub at

```
https://archive.org/download/manifest-hub-repo/branches.zip/branches/{app}/{depot}_{manifest}.manifest
```

and that is now `--manifest-source archive`, with `auto` trying it **between**
the mirror and the content host. `cdn.MANIFEST_MIRRORS` and
`cdn.ARCHIVE_MIRRORS` are the two tables; `fetch._try_mirror` and
`fetch._try_archive` feed the ladder in `fetch.fetch_manifest`.

**Why it is before the content host, and not after.** The archive serves the
same pre-decrypted bytes the mirror does -- measured: depot 658621 / manifest
2378265908064537538, **140,655 bytes**, sha256 `8b506229...`, byte-identical to
both the mirror and the provider's own `.manifest` sidecar. The content host
serves the encrypted original and needs the depot key. Putting the archive
first keeps `auto` a no-key route whenever either keyless host has the build.

**What it costs, and what it does not do.** It needs no key, no account and no
token; it hands the archive the app id and manifest id, because both are in the
path. It is **keyed by app**, which a depot id does not imply, so `app_id` is
threaded through the manifest fetch for this route only. Its per-depot coverage
is uneven -- 472872 and 472873 answer 503 consistently (three attempts each),
472871 answers 200 -- so it is a **redundancy source, not a primary**.

**Two defects were found by writing the checks, and both are worth carrying
forward.**

1. **An unaskable route was being read as an absence.** With no app id the
   archive has no URL to build, but `cdn.fetch_manifest` appended
   `MIRROR_MISSING` after trying nothing, so `auto` stopped instead of going on
   to the content host. It now leaves `outcome` empty when no template could be
   used, and `fetch._try_archive` returns `may_try=True` for that case. The
   distinction is the whole design, so it is checked directly.
2. **A mutation whose pattern no longer matched.** After the mirror block was
   rewritten, the mutation's `old` text was gone. The driver prints
   `SKIP (pattern gone)` and counts that with the same `blind` counter as
   `NOT RED`, so a skipped mutation and one that genuinely cannot fail look
   alike in the summary. This was a harness skip, not evidence that the rule is
   untestable. It was re-aimed at the guard that now exists, a separate mutation
   covers the no-app-id fallthrough, and all ten `manifest source` mutations
   were re-measured red together on 2026-10-22.

**Files:** `cdn.py` (`ARCHIVE_MIRRORS`, `tried` in `fetch_manifest`),
`fetch.py` (`MANIFEST_SOURCES`, `_try_archive`, the ladder), `zakuro_cli.py`
(`--manifest-source` choices and help, `zaku provider`), `zaku_check.py`
(`_manifest_source_checks`, now 37 checks), `_redability.py` (ten
manifest-source mutations). `CHANGELOG.md` has the long form.

## 2f. A stalled depot, and a finished one - landed 2026-10-24

**The retry policy could not see the one failure that does not end.**
`_run_depot` gives a depot three attempts, and an attempt only exists if the
child *exits*: `_run_child` reads the child's stdout in a loop, so a content
server that accepts the connection and then stops answering leaves the child
alive and silent, the pipe open and the read blocked. There was no timeout
anywhere, and `DepotDL/Services/DownloadService.cs` documents the 120 s one this
was ported from.

**Two signals, because neither is a signal on its own.** The destination's size
is what the progress bar is drawn from and is no evidence of progress at all
here -- depot files are preallocated, so a file is full length the moment it is
created. The child's output misses a transfer that runs quietly. So "produced
nothing" means **neither** moved for `STUCK_TIMEOUT` (120 s), and the retrofitted
size sample costs nothing on a console run because it only runs once the child
has gone quiet.

**The retry validates, and that is the half that decides whether it is honest.**
A child stopped mid-file leaves the file at full length and part-written; without
`-validate` the next attempt matches the size, skips it and exits 0 over a hole.
`_attempt_depot` grew `force_validate`, fed from the previous attempt's `stuck`
verdict, so only the first try is unvalidated. Validation is also the one phase
the automatic kill stands down for -- hashing writes and prints nothing, and
killing it would redo the same pass three times and blame a depot that was never
at fault. `Ctrl-C` is unaffected.

**A second depot record came with it:** `checkpoint.py` persists what finished
where, so a run that dies on the fourth depot does not re-fetch the first three.
Keyed on app + depot + **manifest**, and never trusted over the folder -- the skip
is authorised by a `stat` census of every file the manifest names.

**Files:** `depotdownloader.py` (`STUCK_TIMEOUT`, `_VALIDATING`, the activity
tracking in `_run_child`, `DepotResult.stuck`), `fetch.py` (`force_validate`, the
`stuck` branch in `_retry_reason`, `checkpoint_mod`), `checkpoint.py` (new),
`zaku_check.py` (`_watchdog_checks`, eleven checks incl. four real child
processes, and `_checkpoint_checks`), `_redability.py` (eight watchdog, four
checkpoint mutations). `CHANGELOG.md` has the long form and `PORTING.md` §9 has
the parity table.

## 3. What the recent sessions committed

| commit | what |
|---|---|
| *uncommitted, this session* | §2f: the stall watch (120 s, two liveness signals, a validating retry) and `checkpoint.py`; `_watchdog_checks` and `_checkpoint_checks` with twelve mutations |
| *the commit this file ships with* | the archive manifest source, the no-app-id fallthrough, and the checks and mutations that hold both |
| `d4751b0` | a second route to a manifest: `gmrc.py`, the request-code fetch, and `--manifest-source {mirror,cdn,auto}` |
| `903b910` | `autopatch` runs Steamless over **every** executable with no detection gate; folder name as last-resort app id; `Outcome.unpacked`; `fix._plan` describes the real pass. Two bugs found by writing the tests, not by running them: `--dry-run` was rewriting the game, and one of three new probes could not go red at all. |
| `1b65b8b` | both patchers infer the app id and generate `[app::dlcs]` from the store. |

The `903b910` finding worth carrying forward: **every fixture in the `autocrack`
seam is a clean game, so a gate over nothing is indistinguishable from no gate.**
A mutation that put the DRM pass behind `if report.packed` left `unpacked == []`
and `state == "patched"` exactly as they were. The only guard that catches it
asserts on the run's own voice -- `_strip_stub` says
`no executable here carries SteamStub (N declined)`. If a future check is added to
that seam, it has to watch for that class of blindness too.

Also measured and deliberately **not** built: the store's DLC `recommendations`
endpoint returns no ids `appdetails` does not already carry, for apps 620, 413150
and 570 (235872 answered non-JSON). It stays out as a second request per game for
nothing.

## 4. Tests and counts

Read off the 2026-11-15 runs, all four suites green. The figures this table carried
before them were the 2026-11-03 `zaku_check` and `_redability` runs, with `selftest`
last measured 2026-10-26 and `textual_check` 2026-11-02; the 2026-10-25 figures it
used to carry were the 2026-10-24 ones plus `fixes_check`'
41 `_link_checks` for the HVAuto and CrakFiles catalogues, their ten mutations, and
the fix panel's twenty-two checks and seven mutations (the figures this file used to carry
were 1638, and 1693 after the checkpoint, before the stall watch; 1779 and 2261
before the link catalogues):

| suite | count | note |
|---|---|---|
| `zaku_check` | **2179**, 0 failed | clean-tree run on 2026-11-15, after the terminal front end's and the uploader's checks; before them the four stored credentials, their rows and the Test probe, the fix panel and `/api/fixes`, the HVAuto/CrakFiles catalogues, the checkpoint, the stall watch, `pics_check`, the app-info keys, the real Ryuu catalogue, the fixture-sibling guard and the two residue-sweep checks |
| `prep_check` | **58** | |
| `selftest` | **482** | measured 2026-11-15 |
| `textual_check` | **33** | the terminal front end; needs the `textual` package installed, so it is the one suite a bare machine cannot run |
| `manifest_check` | **48** | |
| | **2694**, or **2742** with `manifest_check` | distinct: `prep_check`, `aes_check`, `pics_check`, `fixes_check` and `buildinfo_check` are already inside `zaku_check` |
| `_redability` | **368** mutations | 14 added since 2026-11-03 -- the parallel sweep's `--jobs`/`--slice` and the six survivor fixes it turned up; before that 35 added since 2026-10-25 -- the terminal front end, the queue stream, the actions shortcut and the uploader; 7 for the fix panel, three of them the credential route, the hubcap store and the Test verdict, 10 for the HVAuto/CrakFiles catalogues, 5 for `osarch`/`config.language`/the low-id rule, 8 for ManifestHub corroboration, 6 for the Ryuu JSON catalogue, 8 for the Ryuu API key, 9 stale patterns repaired, 4 for the completed-depot checkpoint, 8 for the stall watch, 1 for a fixture root that is its own `mkdtemp` directory again, 1 for a residue sweep that drops `prep-check-` and finds nothing; the ten `manifest source` mutations are measured through its `--emit` child and verified-restore loop |

The driver's baseline no longer uses the network at all, which is what the older notes here
were waiting on. `_redability._offline()` refuses every non-loopback request for the length of
a run and counts them: the baseline is **1375 checks, 0 failed, ~55 s, 58 requests refused (18
distinct)** — `store.steampowered.com`, `lua.tools`, `manifest.luastools.xyz`,
`hubcapmanifest.com`. Loopback is let through because the web seam serves its own page on
127.0.0.1 and that is the thing under test. `buildinfo_check`'s seven `_fetch_one_fix`
harnesses used to open the run by downloading the 564 KB `listings()` catalogue for a display
name; they now take `_resolved_recorded()`, built from `real_fixes_3768760.json`.

**The five `osarch`/language mutations can now be measured through the driver**
(`--only osarch`), and the hand measurement they got was the workaround this removed. Full
sweep arithmetic, measured rather than guessed: 368 mutations x ~55 s per child plus one
baseline is **about 5.6 hours** in one process, or **72 minutes at `--jobs 8`** (measured
2026-11-14), so it is a background run, not a tool-call one; `--only`
remains what a commit needs. Its prints are flushed, so the log of such a run shows progress
instead of nothing until exit.

The scratch checks moved out of `run()` into `_scratch_checks` for the reason this file keeps
repeating: the mutation aimed at them reported NOT RED with nothing fired at all, because the
driver calls seams and those five checks were inline. Registered in `run()` and in the driver's
seam list. `zaku_check` was unchanged at **1779** by that move -- the checks moved, they were
not added -- and the driver's baseline was 960 at the time because it entered that seam (it
reads **1375** now).

**`_redability`'s baseline gate passed; the full sweep has since run end to
end** -- 368 mutations at `--jobs 8` on 2026-11-14, 72 minutes for the full pass,
362 of them red in it and the six survivors red at `--only` after the fixes. The
notes below are the state before that run, kept for what they found. On
2026-10-23 the gate twice reported failures a re-run did not
reproduce: first `875 passed, 2 failed` (`web: the right token is let in` and
`web: the page is still serving after every one of those`), then `815 passed, 1
failed`, `CRASH Unreachable: the fix catalogue answered HTTP 502`. Measured
again in the driver's own configuration -- `run_fixes_checks()` inside
`zaku_scratch.scratch()` -- it is **892 checks, 0 failed**, so the two `web`
failures were an interaction that did not recur, and the 502 was the external
service rather than the tree. What still stops one run is the driver's shape:
a child process per mutation, over an hour, at a tool timeout. The labels added
since are measured through `--only`, which runs the real baseline and the real
per-mutation child: 8 corroboration, 6 `ryuufixes`, and 8 for the Ryuu key, all
red, the 9 repaired patterns included.

**On 2026-10-24 the driver stopped for a new reason: a check with no timeout.**
`--only "watchdog:"` ran the baseline, applied its second mutation, and then sat
for minutes after `store search returned nothing usable; trying the suggest
endpoint` with no output at all, so it was killed mid-mutation and
`depotdownloader.py` was restored from the driver's own `.zaku-red` marker. That
is a gap in the harness, not in the tree: a per-check (or per-child) timeout is
what the driver is missing, and until it has one a single slow external service
can hold an hour of measurement hostage and lose every verdict in the run. The
eight `watchdog:` mutations were measured by applying each one and running
`_watchdog_checks` alone, which is narrower than the driver and worth saying so.

**The Ryuu API key works, and it is the easier route.** `X-Auth-Key` from
`ZY_RYUU_KEY` answered `206 application/zip` on an archive on its own, and with
the session cookie suppressed the CLI fetched the full 12,228,026-byte Forza
Horizon 6 archive on the key alone, 2026-10-23 (`credential: API key
(X-Auth-Key)`). A bogus key sent beside the working cookie also downloaded it, so
an unusable key does not veto a valid session -- which is why both are sent when
both are held. **The cookie is not the same session as the key**: `/api/download`
answers `403 Invalid or expired session` to it.

**Staging is clear.** `C:\zaku-test\staging\` held four SIGNALIS and name-probe
fixtures and they were removed. `C:\zaku-test\` itself is an empty parent now.

Real games on this machine: `C:\Users\Mfree\Downloads\ABDM\Higurashi 04 -
Himatsubushi` (app 526490) is patched and verified. **SIGNALIS at
`C:\Users\Mfree\Downloads\ABDM\SIGNALIS` (app 1262350) was patched by the
operator after `903b910` landed, and the operator confirmed it works.**

### Open, and not started as of 2026-10-23 (items 1-3 are now closed: 2026-11-14,
2026-10-24 and 2026-11-02)

Written down so the findings survive the session. None of these is authorized; do
not start one without the operator saying so.

1. **The `_redability` full sweep** -- **closed 2026-11-14**, see the note above:
   368 mutations in 72 minutes at `--jobs 8`; 362 went red in that pass and the
   six it found were red at `--only` after the fixes. When this item was written
   the baseline gate was green (`874 checks, 0 failed`) and the open part was the
   >1h single run plus the external service's 502; the eight corroboration
   labels, the nine repaired ones and the six `ryuufixes` ones had only been
   measured individually.
2. **Anonymous PICS appinfo -- landed 2026-10-24, as a fallback.** Section 2b
   established that anonymous PICS replaces hubcap for metadata, but that
   section closed the `.NET`-free *chunk* path, not this. It is built now:
   `steamcmd_pics.py` logs in anonymously over a CM and renders the answer as
   the VDF text `parse_app_info_print` already reads, so both routes share one
   parser. Its only trigger is `SteamCmdMissing` -- never a refusal -- and
   `ZC_APPINFO=pics|steamcmd` forces either route (`README` § Environment).
   Measured live on app 480, 2026-10-24, and that run moved two keys to their
   current homes: a depot's `oslist` is read from its `config` block and a
   branch's `buildid` from `depots/branches/<branch>` (see `CHANGELOG.md`,
   2026-10-24). App info only: keys and manifest bytes are untouched, so the
   transfer path did not change. The one new dependency is
   `pip install "steam[client]"`, and the extra is not optional.
3. **Interface.** DepotDL ships a conventional `Console.Clear()` dashboard
   (`DepotDL.CLI/Tui/`, ~3,256 lines); Shino then re-did the same screen as a
   Bubble Tea per-frame renderer. The second attempt is the better source if the
   interface is ever ported. **Scope is decided, and the port landed 2026-11-02:**
   the terminal front end is `zaku_tui.py`/`zaku_textual.py`, its 33 checks are
   `python textual_check.py`, and it sits beside the web UI rather than replacing
   it.
4. **Conflict-group scheduling.** Preventive only: `fetch.py` runs one
   DepotDownloader process per depot sequentially (`:678`, loop `:704`), so two
   writers into the same target do not exist today. Shelve until depot-level
   parallelism is introduced.
5. **macOS transport.** `depotdownloader.py` fetches win64/linux64 assets and
   DepotDownloaderMod needs .NET 9, so `zaku fetch` cannot run on macOS as
   shipped. Shino ships a single Go binary per platform. Document this as a
   limitation; owning a downloader is a separate decision.

The Shino/DepotDL comparison itself was read-only and lives in the session, not
in this repo. Its conclusion, recorded here so it is not re-derived: neither is
an improvement on zaku's core; zaku is the only one of the three that
corroborates keys, verifies independently, patches reversibly, and has tests.
The transferable items are PICS metadata (capability), Shino's renderer
(interface), and conflict groups (scheduling, only if parallelized).

## 5. Copy-paste prompt for the next agent

> Read `HANDOVER.md` in full before starting. There are **six** threads in it,
> sections 1, 2, 2b, 2c, 2d and 2e; **pick the one you were asked for and do not
> start the others.**
>
> **Thread 1, attribution** -- **landed 2026-10-20.** The operator chose both
> placements with **write-if-absent**: `Zakuinfo.txt` written only when absent and
> journalled only when this tool created it, plus a version line in
> `goldberg.app_config()`'s header. The guard is `out.emulated or out.unpacked`,
> because `PATCHED` does not mean "wrote something"; 11 checks and 6 mutations
> hold it. Section 1 is the finding, including why the filenames cannot be
> renamed. Do not re-open that.
>
> **Thread 2, Higurashi Ch.3.** Section 2's §4 is settled -- the old handover
> said to settle it first, and it is answered: the failure was a `fetch.py`
> sidecar-preference problem, not a `plan.py` tier problem. Do not re-investigate
> it. The `plan.py` A/B/C/E work **landed 2026-10-19** (see the revised passage
> above and `PLAN.md` §2); **D**, the post-download foreign-depot warning, was
> never built and needs the operator. Do not change the fail-open policy,
> `plan.py`'s no-network contract, or the three-tier order.
>
> **Thread 3, hubcap-free/.lua-free/.NET-free download.** Section 2b.**Research
> only, no code** -- and the gate is now *answered*: the tool targets **unowned**
> titles, so the `.NET`-free chunk mode stays **closed** (§2b's "Resolved"
> subsection). Do not build it. The manifest half stays useful and is already
> covered by the provider path.
>
>
> **Thread 4, `zaku getraw`.** Section 2c.**Built and tested** -- the raw path
> (an app id and `depot:manifest` pairs in, no lua) ships in `fetch.py`,
> `zakuro_cli.py`, `zaku_webapp.py` and `static/index.html`, with a `zaku_check`
> seam and an `_redability` seam. The only open work is **operational**, not
> code: the app id for the operator's four `depot:manifest` rows and whether
> those depots are encrypted, which the repo cannot know. Do not re-implement
> the route, and do not add a `.lua` dependency back into it.
>
> **Thread 5, `zaku archive --add/--tag`.** Section 2d.**Built and tested** --
> up to five extras carried into the game folder before the pack, and a settable
> tag on the output name, reachable from the Pack panel in either the folder
> view or the Games panel. The copies stay in the folder on purpose; do not
> "clean them up" afterwards, and do not let the extras count climb past five
> without a reason.
>
> **Thread 6, the archive manifest source.** Section 2e.**Built and tested** --
> `archive` is a fourth `--manifest-source`, keyed by app, and `auto` tries it
> between the mirror and the content host. Do not re-implement it and do not
> reorder the ladder: the archive serves the mirror's pre-decrypted bytes, the
> content host does not. The one rule to keep is that an unaskable route (no
> app id) is not an absence; both the `cdn.py` `tried` flag and the
> `fetch._try_archive` return value exist for that.
>
> Either way: a new seam goes in **`run()` in `zaku_check.py` *and* in the seam
> list in `_redability.py`** -- an uncalled seam is indistinguishable from a check
> that cannot fail, which is written into the comments in both files already. Use
> a fixture built from real data rather than a synthetic list, so the fixture
> cannot drift into agreeing with the code under test, and probe the guard rather
> than the helper.
