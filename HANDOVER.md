# HANDOVER.md

**Rewritten 2026-10-18.** The previous handover, written by the session that
finished the RUNE work, described a tree at `fac5275` with three docs uncommitted
and one open question. Both of those are now settled: the docs were committed, the
tree is clean, and the open question was answered. Two sessions of work have
landed since.

Repo: this directory. Branch tip: read `git log -1 --oneline`; this line names
no hash on purpose, because the hash it used to carry went stale. Working tree:
run `git status` before trusting any claim about it.

There are **three open threads**, and they are unrelated. Do not let one session
start another by accident.

| # | thread | state | where |
|---|---|---|---|
| 1 | attribution: what a patched folder says about who patched it | investigated, **nothing implemented**, placement undecided | section 1 |
| 2 | Higurashi Ch.3 downloader, platform tier | **fixed 2026-10-19**: evidence split landed; the tier's non-firing remains a hypothesis | section 2 |
| 3 | a hubcap-free, `.lua`-free, `.NET`-free download path | **research only**, no code; manifest half shown, chunk half not; gated on an unanswered question | section 2b |

Read `CHANGELOG.md` for the findings and `README.md` for the user-visible
behaviour. `PROJECT.md` holds the repo's own engineering rules -- read the
"engineering rules" section before writing any test.

---

## 1. Attribution - investigated, deliberately not built

**The ask.** The operator wanted a little credit in the cracks so nobody can claim
them as their own, and specifically asked whether some of the DLLs could be named
`zakuro`-something.

**The answer is no, and it is structural.** Every filename the emulator depends
on is dictated by something outside this repository:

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

**Also out of reach: embedding a marker in the binaries.** `vendor/gbe_fork` is
nine prebuilt DLLs plus assets, with **no source**. A version resource naming
this tool means vendoring Goldberg's C++ and building it, which replaces
hash-pinned binaries. That is a toolchain project, not a patch.

### The gap

| what carries the name today | where |
|---|---|
| `steam_api64.dll.zaku.bak` beside every replaced DLL | per DLL, both paths |
| `zaku-loader.log`, written at runtime by our own `coldloader.dll` | `steam_settings/`, **proxy path only** |
| `"tool": "zaku"`, `"tool_version"` | `<game>/.zaku-fix.json` |
| `Zakuinfo.txt`, `.zaku/build.json` | written by **`fetch` only**, never by a patcher |
| `; Written by zaku fix. ...` | `steam_settings/configs.app.ini` |

**`autopatch` -- the easy command, and the one SIGNALIS went through -- writes no
human-readable file into the game folder at all.** It leaves a backup suffix and
one comment line inside an ini.

### Two constraints any implementation must respect

1. **It must go in the journal's `created` list.** `goldberg.restore`
   (`goldberg.py:545` region, `restore()`) undoes exactly what the journal
   mentions and explicitly leaves everything else alone -- which is what keeps a
   depot-shipped `steam_appid.txt` from being deleted as collateral. An untracked
   credit file would survive `--restore` and become litter.
2. **It must not clobber `Zakuinfo.txt`.** That is `buildinfo`'s parseable record
   of depot and manifest ids for a fetched game (`buildinfo.py:58`
   `INFO_NAME = "Zakuinfo.txt"`), and `buildinfo.read()` falls back to parsing it.
   Overwriting destroys the build identity of everything this tool downloaded.

### What was proposed, and what is still undecided

The operator was offered three placements and **dismissed the question**, so
nothing is chosen. Do not assume a preference:

- **`Zakuinfo.txt` written by the patcher when absent** -- reuses the name this
  repo already established, visible in Explorer, satisfies both constraints above.
  Recommended, because it is the existing convention rather than a new one.
- **strengthen the `configs.app.ini` header comment** -- carry tool name and
  version. Zero structural risk, but invisible in a folder listing.
- **both** -- still no change to how anything loads.

The follow-up question that was never answered: for a game `fetch` already
handled, should the patcher leave `Zakuinfo.txt` alone, append a "patched by"
block, or overwrite? **Recommendation: write only when absent.**

**Ask before building.** The operator paused this deliberately.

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

The `plan.py` work from the old section 5 is still unbuilt and still wanted:
**A** (split the single `unread` bucket at `plan.py:744` into "had a name/oslist"
and "no evidence at all", the second much louder and naming the three fixes),
**B** (an `os_evidence` field on the plan row and its `to_dict()`), **C** ("manifest
present but no usable key" as its own reported reason), **E** (tests). **D**
(post-download foreign-depot warning) stays optional and should be asked about.

The defect itself is unchanged and still worth fixing: a depot kept with *zero*
evidence is currently presented exactly like one positively confirmed, which
contradicts `README.md`'s claim that "kept is never mistaken for a verdict".

Do **not** change: the fail-open policy, `plan.py`'s no-network contract, or the
three-tier order (`oslist` -> name -> listing). Reasons are in the old section 6,
which still hold -- the cost asymmetry is that a false negative puts a Linux
depot in a Windows folder and a false positive leaves a folder with no game in it.

| thing | path |
|---|---|
| the note to split | `plan.py:744` (the `unread` list, `:637`, `:719`) |
| the tier gate | `plan.py:697` -- `elif listing is not None and row.manifest_id > 0:` |
| the tier | `plan.py:481` `platform_from_listing` |
| the listing injection | `fetch.py:240` `build()` -> `fetch.py:264` `manifest_listing()` |
| **where the fix belongs** | `fetch.py`, sidecar preference over the mirror |
| the contaminated folder | `C:\Users\Mfree\zakuro-depots\Higurashi When They Cry Hou - Ch.3 Tatarigoroshi` |
| its manifest cache | `C:\Users\Mfree\zakuro-depots\.zaku\depotcache\` (all three present) |
| a lua that works | `C:\Steam\config\stplug-in\472870.lua` -- **read only, never write to `C:\Steam`** |
| seam list to extend | `_redability.py:130-163` |

This command works, and is how the good tree was produced:

```
zaku get 472870 --provider "C:\Steam\config\stplug-in\472870.lua" \
     --os windows --no-config-vdf --out C:\zaku-test\ch3
```

---

## 2b. A hubcap-free, `.lua`-free, `.NET`-free download path - researched, not built

**The ask** (implicit in the current stack): `zaku get` depends on three outside
things -- hubcap/`ryuu` `.lua` for metadata, the `.lua` key tables for entitlement,
and a `.NET` **DepotDownloaderMod** subprocess per depot for bytes. Can any of them
go, and is a pure-Python transfer real? **No code was written.** This is the
findings record.

### What was read

Five repos at source:

| repo | url | bears on the question? |
|---|---|---|
| SMD | https://github.com/jericjan/SMD | **yes** — hubcap-free manifest fetch/decrypt |
| DepotDownloaderMod | https://github.com/SteamAutoCracks/DepotDownloaderMod | the `.NET` binary zaku drives today |
| steam2-winfsp | https://github.com/dr3murr/steam2-winfsp | no — WinFSP mount helper |
| Aether | https://github.com/michelegoku3/Aether | no — greenluma-style unlocker |
| steam2_downloader | https://github.com/extremebleem/steam2_downloader | no — greenluma-style unlocker |

**Only SMD bears on the question**; the other four are greenluma-style unlockers or
WinFSP mount helpers and add nothing.

### What SMD proves

`jericjan/SMD` (Python, `steam[client]>=1.4.4`, `pyproject.toml`) is a working
manifest tool that is hubcap-free by construction, and its source says so:

| SMD site | what it shows |
|---|---|
| `smd/steam_client.py` | anonymous PICS replaces hubcap: `SteamClient.anonymous_login()` then `get_product_info(app_ids)` |
| `smd/manifest/id_resolver.py` | gid read from `depots[depot_id].manifests.public.gid`; fallbacks walk `depotfromapp` and DLC `listofdlc` |
| `smd/manifest/downloader.py:download_single_manifest` | manifest body is a plain `httpx.get` of `{cdn}/depot/{d}/manifest/{m}/5/{req_code}` -- **not** via CM `CDNClient` |
| `smd/http_utils.py:get_gmrc` | the request code is fetched from a **base64-obfuscated third-party endpoint** (+ Morrenus fallback) -- a crutch, not self-computed |
| `smd/manifest/crypto.py:decrypt_filename` | its own AES ECB-IV-then-CBC manifest decryptor, same construction as `cdn.parse_manifest` |

**And what it does not:** `download_manifests` writes
`depotcache/{d}_{m}.manifest` and stops. No chunk loop, no chunk decrypt. The
Steam client moves the bytes. So SMD is prior art for the **manifest** half only.

### The three sub-problems, separated

| sub-problem | status after reading SMD |
|---|---|
| hubcap / `.lua` metadata | **solved in theory** -- anonymous PICS replaces hubcap |
| manifest decrypt | **solved in theory** -- two independent implementations of one format |
| chunk transfer (`.NET` removal) | **OPEN** -- unshown by anything read; needs a spike |

`cdn.py`'s surviving half (`manifest.luastools.xyz`, `README.md` line 416) is the
right half: SMD's bare-`httpx` manifest GET is a second confirmation the URL is
static, and zaku may not even need the GMRC endpoint for manifests it mirrors.

### The blocker is a question, not a technique

SMD's auto path reads gids from appinfo, which carries them for **owned or
public** content; for unowned it degrades to manual/steamdb. That is the same fork
the GreenLuma research hit:

- **owned** -> GreenLuma irrelevant. Plan = PICS metadata + luastools manifest +
  a spike of `valvepython/steam.CDNClient` or `bitalizer/depot-dl` against one
  real owned app to retire the `.NET` subprocess.
- **unowned** -> GreenLuma/SteamTools entitlement forging in scope; blocker moves
  to sourcing keys + manifests, unsolved by any public tool.

**The operator has not answered owned-vs-unowned. Do not start either path before
that is settled.** If owned, the one testable unknown is the chunk spike, and it
can be run without touching zaku.

---

## 3. What the last two sessions committed

| commit | what |
|---|---|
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

Read off the runs that committed `903b910`:

| suite | count | note |
|---|---|---|
| `zaku_check` | **1491** total, 1489 pass | the 2 failures are host-dependent -- they need `C:\Games\A Date with Death\ADatewithDeath.exe` and fail on a clean tree |
| `prep_check` | **57** | |
| `selftest` | **482** | |
| `manifest_check` | **48** | |
| | **2030**, or **2078** with `manifest_check` | |
| `_redability` | **244** mutations, all red | 7 in the `autocrack` seam |

**Staging is clear.** `C:\zaku-test\staging\` held four SIGNALIS and name-probe
fixtures and they were removed. `C:\zaku-test\` itself is an empty parent now.

Real games on this machine: `C:\Users\Mfree\Downloads\ABDM\Higurashi 04 -
Himatsubushi` (app 526490) is patched and verified. **SIGNALIS at
`C:\Users\Mfree\Downloads\ABDM\SIGNALIS` (app 1262350) was patched by the
operator after `903b910` landed, and the operator confirmed it works.**

## 5. Copy-paste prompt for the next agent

> Read `HANDOVER.md` in full before starting. There are **three** unrelated open
> threads in it, sections 1, 2 and 2b; **pick the one you were asked for and do
> not start the others.**
>
> **Thread 1, attribution** is the most recent request, but **nothing is
> implemented and no placement has been chosen** -- the operator paused before
> answering and asked for documentation only. Section 1 has the finding, the two
> constraints any implementation must respect (journal `created` list; never
> clobber `Zakuinfo.txt`), and the options. **Ask which placement before writing
> code.**
>
> **Thread 2, Higurashi Ch.3.** Section 2's §4 is settled -- the old handover
> said to settle it first, and it is answered: the failure was a `fetch.py`
> sidecar-preference problem, not a `plan.py` tier problem. Do not re-investigate
> it. The unbuilt work is `plan.py` items A, B, C and E, listed above with paths.
> Do not change the fail-open policy, `plan.py`'s no-network contract, or the
> three-tier order.
>
> **Thread 3, hubcap-free/.lua-free/.NET-free download.** Section 2b.
> **Research only, no code, and gated on an unanswered question: does zaku
> archive content the account owns, or content it does not?** Do not start
> either branch before the operator answers it. If owned, the single testable
> unknown is a chunk-path spike (`valvepython/steam.CDNClient` or
> `bitalizer/depot-dl`) against one real owned app, runnable without touching
> zaku.
>
> Either way: a new seam goes in **`run()` in `zaku_check.py` *and* in the seam
> list in `_redability.py`** -- an uncalled seam is indistinguishable from a check
> that cannot fail, which is written into the comments in both files already. Use
> a fixture built from real data rather than a synthetic list, so the fixture
> cannot drift into agreeing with the code under test, and probe the guard rather
> than the helper.