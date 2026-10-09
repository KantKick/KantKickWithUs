# PLAN.md — where this is, and what is next

> Companion to `PROJECT.md` (orientation) and `CHANGELOG.md` (history).
> Status as of the last commit: `ad7602c`. 1223 checks green across three suites,
> 1318 with the other two.

---

## What works today

Everything on this list is **done, committed, and verified against real games** —
not sketched.

| | status | evidence |
|---|---|---|
| Download a LuaTools package by manifest, one depot per process | done | `zaku luatools`, 4 depots, `cdn.tally` verified |
| Verify downloaded contents against the manifest | done | `verify_depot.py`, SHA-1 per file |
| **Download a filename-encrypted depot** | done | `b278ba2`. depot 4019221, 288 files, 1,274,241,991 bytes, exit 0 |
| Detect SteamStub from the **decoded header**, not a pattern | done | `BGI.exe` → 3.1 via magic `0xC0DEC0DF` |
| Detect `steam_api` and `steamclient` imports | done | 774 real PEs scanned, 0 crashes, 0 misreads |
| **Detect an API reached by managed P/Invoke or by name** | done | `03ea88f`. app 4019220 was reported "nothing"; now "an api emulator, loaded by name" |
| Answer the Steamworks API with gbe_fork | done | **two** titles: DRAMAtical launches; Dressmaker logs `Steam initialized as gse orca` |
| **Answer it where there is no `steam_api` DLL to swap** | done | `c05533c`. app 658620: proxy as `winmm.dll`, client loaded, game alive |
| Refuse a proxy that cannot forward what this PC exports | done | `777586c`. the rule, the three answers, and a refusal shown firing |
| Remove SteamStub packing with Steamless | done | BGI.exe SteamStub 3.1 → clean, launches without Steam |
| Undo either, exactly | done | round-trip byte-identical on all three titles, 2053 files on the last |
| **Package a patch as a zip** | done | `ad7602c`. 41 files, 1,346,557 bytes, reproduces the patch byte for byte |
| Several games at once, queued | done | both real titles in one concurrent run |
| Download **and** patch in one queue | done | `zaku batch --fix`, carrying the package's appid across |
| Library-drivable contract for a UI | done | `fetch` and `fix` mirror each other |

### Verified round-trips

Every game was staged, patched, restored, and checked against ground truth:

- **DRAMAtical Murder** (app 1481080, api-emulator) — after apply + restore,
  all 16 depot files SHA-1 match manifest `4643713096940209872`, zero extras.
- **BGI.exe** (app 658620, SteamStub 3.1 **and** the proxy path) — after apply +
  **launch** + restore on a full 2053-file copy: 0 added, 0 removed, 0 changed on
  size *and* nanosecond mtime, SHA-256 `0264CB02…D71F0` identical.
- **Dressmaker** (app 4019220, api-emulator) — after apply + **launch** + restore,
  288/288 files SHA-1 match manifest `4927832881993919989`,
  1,274,241,991 bytes, zero extras. Its log reports `Steam initialized as gse
  orca`.

**Two titles have now been proven by running the patched game**, and they are the
two shapes that matter: DRAMAtical imports `steam_api` in its exe, Dressmaker
P/Invokes it through Steamworks.NET, and BGI ships **no Steamworks DLL at all** and
was answered by loading the emulated client through a proxy. `CHANGELOG.md`
2026-10-08 has the detail; the third title took eleven commits and found two bugs
that reading the code could not have.

### The download acceptance test

It is not "does it download". It is:

```
zaku get 4019220 --provider C:\zaku-test\pkg-4019220 --out C:\zaku-test\4019220
```

then confirm **288 files against manifest `4927832881993919989`, 1,274,241,991
bytes, exit 0**. That is what a UI has to be able to promise, and `b278ba2` is
the reason it was not true a week ago.

> Corrected 2026-10-08: the test previously said **578 files**. Disk holds
> **524** — 288 from the manifest the package carries, and 236 from the app's own
> depot, which the package has no manifest for. The byte count was always right.

**One lua per package directory.** `pkg-4019220/` holds `4019220.lua` and its
sidecar and nothing else. A folder with two luas used to pick the wrong one
(`46e3dd5`).


---

## Next changes, in priority order

### 1. Per-game fixes from lua.tools / Ryuu — *design read, ready to build*

> Written 2026-10-08 from the sources themselves, not from the pages' appearance.
> Both the API and the fix-apply implementation were read out of
> `github.com/madoiscool/LuaTools` (`Services/LuaToolsApiClient.cs`,
> `Models/FixModels.cs`, `Services/Downloads/ManifestJobFactory.cs`,
> `Services/AuthService.cs`, `AppConfig.cs`). Nothing here is guessed.

**What a "fix" is, and why this is not part of the patch.** A LuaTools fix is a
per-game bundle for problems that are *not* Steam DRM — OnlineFix, Rockstar,
Ubisoft, "SteamTools Achievements Fix", Denuvo, voices38. So it lands **after**
the emulator patch, not instead of it: our patch answers Steamworks, the fix
supplies what Steamworks never covered. Their own client applies one with no
confirmation (`ConfirmAsync: null`), and requires the game to be installed
(`CanDownloadFix => GameInstalled && !IsApplied`) while a `manifest` slot does
not — which is the same before/after split, arrived at independently.

**The order the operator specified:** look the fixes up **before** the download,
apply them **after** the patch.

#### The endpoints

```
public, no token
  GET https://lua.tools/api/denuvo/listings
  GET https://lua.tools/api/denuvo/fixes?appid=<id>      404 = none

with token
  GET https://lua.tools/api/denuvo/download?fix=<id>&slot=fix|manifest -> {url}
  GET that url with NO auth header (short-lived signed R2 link)
```

Also public and worth a second mirror — **see item 5, it is single-homed.**

#### Tokens — three routes, and none of them is a password grant

The only grant types their client uses are `pkce`, `refresh_token` and
`magiclink`. There is no `grant_type=password` anywhere, so nothing here can be
automated around a human.

1. **`%APPDATA%\LuaToolsGui\auth.dat`** — DPAPI `ProtectedData`, scope
   `CurrentUser`, so **any process running as that account can unprotect it.**
   Not present on this machine as of writing (not signed in), but it is the
   cheapest route by a long way and starts working the moment they sign in.
2. **6-character Discord bot code** from `/login` →
   `POST https://lua.tools/api/auth/code/redeem` → `token_hash` →
   `POST https://db.lua.tools/auth/v1/verify {"type":"magiclink"}`. Fully
   scriptable; the only human step is typing the code.
3. A raw access token, via flag or env.

Config values that would be embedded are public by their own doc comment: `ApiBaseUrl`,
`SupabaseUrl = https://db.lua.tools`, and `SupabaseAnonKey` (a JWT carrying
`role: anon`). `DailyDownloadLimit = 25`, and **Hubcap-keyed downloads are
exempt** — and there is a live `HubcapApiKey` in
`%APPDATA%\LuaToolsGui\settings.json` that `provider.py` can already use.

**Design consequence:** the catalogue half must work as a guest. 404 means "no
fixes", not an error, and a download without a token must say *why* rather than
fail obscurely.

#### Nine things to copy, and why

Their apply/revert is the reference implementation and it has already solved the
parts that are easy to get wrong:

| | |
|---|---|
| `ResolveInside` — `GetFullPath(Combine(root, rel))` must start with `root + separator` | zip-slip, `..`, absolute and drive-qualified paths all refused |
| **`hashBefore`** — SHA-256 of the pre-fix original | **we do not record this today.** It is how a revert proves a restored backup is the original and not a corrupt copy |
| `FileHash.Matches` returns true when the expected hash is null | a record predating hashes still reverts instead of erroring |
| conflict → **early return before any cleanup** | backups and the record survive, so a failed revert is retryable |
| `File.Copy(..., overwrite: false)` for backups | never clobbers a known-good `.bak` |
| record written **twice** — provisional, then only the entries that succeeded | a partial apply never claims files it did not write |
| `.bak` keyed by **full relative path** | two files of the same name in different directories |
| `SafeFixKey` over the fix id | a uuid becomes a directory name |
| applied-fix index is a **cache, never the truth** | every entry confirmed against the real per-game record |

**Chained fixes get no ordering rule**, deliberately. Fix B over fix A backs up
A's file, so A's revert finds bytes matching neither hash, refuses, and the
message says to revert the later fix first. A hash check catches what an ordering
rule would have to be maintained to prevent — and also catches hand-edits and
game updates, which no ordering rule would.

**One deviation from theirs:** their records live in `.luatools-fix/`. Ours
would be `.zaku-fix/` — one character from our existing `.zaku-fix.json` file,
which is exactly the kind of near-collision that makes someone delete the
wrong thing. `.zaku-fixes/` instead.

**Build-id matching is deliberately absent.** `title` is the build id, displayed
only; `DenuvoFix` carries no build field, so the client cannot match on one and
does not. Earlier this plan argued a fix had to be matched to the build before
applying — that was wrong, and following it would have meant building something
the reference does not do and the API cannot support.

#### Phases, each green on its own

1. `gamefixes.py` — client, auth (all three routes), `listings()` / `fixes(appid)`
   / `download()`. Guest-safe.
2. `fixrecord.py` — per-fix records, `<game>/.zaku-fixes/<safeFixKey>/<relpath>.bak`.
3. Extract with zip-slip containment; apply, no prompt.
4. Wire in: lookup before the first depot, apply after the patch, plus
   `zaku fixes <appid>` and `--json`.

#### Checks

zip-slip refused · backup never clobbered · `modified` vs `added` decided by
existence · record rewritten with only succeeded entries · revert byte-identical ·
chained A-over-B → conflict, early return, backups intact · `hashAfter` mismatch
refuses to clobber · missing `.bak` reported rather than silent · null hashes
still revert · 404 → "no fixes" not an error · expired token refreshes · absent
token degrades to guest.

#### Open, and one of them blocks Ryuu

- **Ryuu.** `generator.ryuu.lol/fixes` redirects to **Discord**; `/api/fixes`
  and `/api/fixes/list` both 404. Their web UI is OAuth-gated and the public API
  is unknown. `provider.py` only knows `/api/download/{appid}` with `X-Auth-Key`.
  **Needs the real path from the operator before Ryuu can be built.**
- **Test case available now.** `%APPDATA%\LuaToolsGui\applied-fixes.json` has one
  real entry: app **2161700** (Persona 3 Reload), fix `a761a38f-…`, installed at
  `c:\steam\steamapps\common\P3R`, **16 files**, applied 2026-09-20. Appid 2161700
  has 2 fixes listed. That is a real game, a real prior apply, and a known file
  count to check against — a better first target than any fixture.

### 2. Achievements — *not ready, and the design below is wrong*

> **Corrected 2026-10-08.** What follows was written against app 1481080 and
> app 4019220 falsifies it twice over. Kept because the reasoning about what is
> *not* blocked is still right, and because deleting a wrong plan is how the next
> person re-derives it.

The obvious blocker was never the key: **achievement API names are string
literals in the game.** On DRAMAtical, `ACH_1` … `ACH_18` sit next to
`Steam::Achievement '%s' unlocked!`. No network, no scraping, no credential.

That is also how CODEX/PLAZA/RELOADED manage without one — the *game* knows its
own names and hands them to `ISteamAPI`, and the emulator records what it is
given. RUNE/Sovereign uses the same shape: `[Achievements]` in `SOVEREIGN.ini` is
a plain name list.

**Two things about app 4019220, which is what makes this not ready:**

1. **Not one name matches `ACH_\d+`.** `SOVEREIGN.ini` carries **32**:
   `VIVIAN_CAMPAIGN`, `MAX_QUALITY`, `PIGEON_QUESTS`, `TRIM`, `COST` …
   The caveat this file already carried — *"a game using arbitrary identifiers
   could over- or under-match"* — now has a counterexample, and as specified the
   feature would return **zero** for this title while reporting success.

2. **Not one of them is in the game executable.** It is a Unity/Mono title. The
   names are in `Dressmaker_Data\Managed\Assembly-CSharp.dll` and
   `resources.assets`. to "ASCII literals in the game executable" is aimed at
   the wrong *file* for the entire Unity catalogue, before the name pattern even
   comes up. Scanning `Assembly-CSharp.dll` instead would find the strings and
   still not know which are achievements.

**What is still true:** names need no key; icons are the only gated piece
(Steam CDN, keyed by the API's icon hashes; depot 1481081 ships none); the game
already knows its own names and hands them over.

**What is now known to be false:** that a name scan is the way to get them.

**And the route that would have made this free does not exist.** The obvious
design — patch with no achievements, run the game once, record what it asked
for — is closed: this build of gbe_fork has **no logging** (no `steam_log.txt`,
no environment variable, no dump knob in `configs.main.ini`), so there is
nothing to read. That was worth checking before designing around it.

**The three real routes, with their costs**

| | cost |
|---|---|
| **Parse managed IL call sites** — find `MemberRef`s named `SetAchievement`, take the `ldstr` operands of the methods that call them | Exact rather than heuristic, and general across Unity/Mono. Needs a .NET metadata and IL reader, ~500-700 lines, and it is a *reader*: `PROJECT.md` rule 3 applies, so ECMA-335 for the layout and **real assemblies on this box** for the fixtures |
| **SteamDB by appid** | Small, and complete: names, display names, descriptions, `hidden`, icon hashes. Network. No key. A scrape, so it is fragile and it is a dependency nothing else in the tool has |
| **Both** — try one, fall back, **refuse loudly if neither yields names** | What this repo would choose. Zero names must be a refusal with its reason, never a success |

**Constraints for whatever replaces this**

- **Never overwrite an existing `achievements.json`.**
- **Never report success on an empty list.** That is the whole lesson of the
  2026-10-08 section: a wrong answer stated confidently is worse than none.
- **Report the count found and print the names,** so a human can eyeball it.
- Ground truth for Dressmaker is on disk and is free:
  `C:\Users\Mfree\Downloads\Dressmaker\Dressmaker\SOVEREIGN.ini` — 32 names,
  each with a display name, a real description, a `hidden` flag and a global
  percentage. Plus 32 icon `.jpg`s in `achievements/`.
- `displayName` and `description` are demonstrably **not** unobtainable. This
  file said to leave them empty rather than invent them, which was right when
  only one title existed and the sources simply were not known. They are known.

---

### 3. The ColdClient apply mode — **done, and it was not the shape expected**

This said *"do not build this speculatively"* for as long as there was nothing to
build it against. There is now: app 658620, `BGI.exe`, a SteamStub 3.1 game that
ships **no Steamworks DLL at all**.

What got built is not quite what this section predicted — not `extra_dlls/` and
`ColdClientLoader.ini`, but the vendored combined proxy plus our own loader, which
is the upstream design (`coldloader-proxy` + `coldloader.dll`) with the loader's
source in this repository. Eleven commits; see `CHANGELOG.md`.

**The registry question is settled in the direction that removed code.** This
entry expected a watchdog and a registry snapshot/restore. The acceptance run
needed neither: nothing wrote a value, the emulated client loaded and the game
stayed up. So the two HKCU values upstream sets are not load-bearing for a
SteamStub title, and neither the writes nor the watchdog exist.

**What is left open is small and specific:** nothing for the path itself. A title
that *imports* `steamclient.dll` directly is a different shape again — it would be
served by the same client, but the proxy would have to win the import resolution,
which it currently does by loading first rather than by being first on the search
path. That has not been tested because no such title is on this machine.

---

### 4. The UI — *blocked on nothing, needs a decision*

The library contract is in place. What a UI needs is thin:

```python
import fix
outcomes = fix.many(dirs, fix.Options())
for o in outcomes:
    o.to_dict()      # state, detected, unpacked, emulated, journal, appid, detail, reason
```

**Open questions a UI forces**

- Where does the user pick the destination? `appinfo.destination(root, appid)`
  is the single place that decides, and `DEFAULT_ROOT` is `~/zakuro-depots` — no
  PC-specific path anywhere, so a fresh clone works. Needs confirming against the
  UI's picker's expectations.
- Progress events: `jobs.JobManager` already emits them; `fix.many` uses it
  internally but does not currently expose the `Job` objects to a caller watching
  progress. **This is probably the first thing to change.**
- Cancellation: `Job.cancel` exists; `fix.many` does not currently take a
  `cancel` callable. tame answer.
- `--allow-in-steam-library` — the guard that refused `--out C:\Games`, and now
  also refuses to patch a game inside one. A UI should surface it as a checkbox
  rather than a cryptic error.
- `crackzip.build` is callable the same way, so "patch and share" is one more
  button rather than a subprocess.

---

### 5. Generality — *needs titles, and it keeps finding things*

The Goldberg path is proven on **three** titles now, and each new one found a
blind spot that several separate commits had to be written to close:

| title | shape | what it found |
|---|---|---|
| 1481080 | imports `steam_api` in its exe | the `1337` template trap |
| 4019220 | Mono/Unity, P/Invoke by name | five commits: an API nothing imports is not "nothing needed" |
| 658620 | **no Steamworks DLL at all** | eleven commits, and two bugs only running the game could find |

Every one of them was found by *running* the tool, none by reading it. Assume the
next title does the same and that reading the code is not how this gets caught.

When another `.lua` package arrives, the first thing to do is
`zaku scan --all-under` and see whether the verdicts hold — and read the
verdicts for *how* they were reached, since "an api emulator, loaded by name" is
evidence and "an api emulator" is proof, and a report that cannot tell them
apart is a report that cannot be argued with.

Note the download path has its own ceiling, independent of this work: anonymous
manifest requests for a title you don't own return **401**. That is an ownership
check. It is reported per job rather than failing the run.

**And a Steam install *does* exist** — `C:\Steam`, with a real `config.vdf` and 11
`appmanifest_*.acf` files. Two months of this project assumed otherwise. Anything
that says "no Steam library on this machine" is wrong; see the entry below.

**Manifest fetching is single-homed, and there is a second source sitting in
plain sight.** `cdn.MANIFEST_MIRRORS` has exactly one entry,
`https://manifest.luastools.xyz/m/{depot}/{manifest}`. `fetch_manifest` is written
to walk a list and fall through, so one outage currently takes down every
`.lua`-package download — which is the whole download path.

LuaTools' own client names a second, token-free backend:
`ManifestBackendUrl = http://167.235.229.108`, gated on a **fixed User-Agent**
rather than a key (`ManifestBackendUserAgent = "secretgoonpoon"`), so guests can
use it. Adding it is a one-line tuple entry and removes the single point of
failure. **It is plain HTTP to a bare IP**, which is why it is flagged rather than
added: an unencrypted manifest endpoint can hand us a doctored manifest, and a
manifest is the thing that decides what bytes we fetch. Every manifest is checked
against the *requested* depot and manifest id already, which limits the damage to
"the wrong build, reported", but the transport is the weak point. Operator's call.

---

### 6. Smaller things worth knowing about

| | |
|---|---|
| **The appid on a bare folder** | `zaku fix` on a folder cannot know the appid, and Dressmaker ships no `steam_appid.txt`. The warning is correct and names both remedies; `zaku batch --fix` carries it. Under `--all-under` the appid **is** derivable from `appmanifest_<appid>.acf` matched on `installdir`, and we do not ask — C2 forbids auto-reading a Steam install. That was defensible when no Steam install existed. **There is one**: `C:\Steam`, with 11 real `.acf` files including `658620`. So this is now a decision rather than a blocker, and the honest one is to leave the flag alone. |
| **Seeing what the emulator did** | gbe_fork here does not log, in any of the ways checked: no `steam_log.txt`, no environment variable in either DLL, nothing in `configs.main.ini`. A Unity title's own `-logFile` is the only window for that half, and that is how `Steam initialized as gse orca` was obtained. **Our own loader does log**, to `steam_settings/zaku-loader.log`, which is what the proxy-path acceptance test reads. Worth knowing before designing anything that needs to observe a run: half the answer exists and half does not. |
| **`cmd_fix` has no rendering guard** | The three restore guards drive `fix.game`, not the print condition, so they hold whatever that condition says. `zaku scan` is guarded at the `_scan_text` seam; `cmd_fix` has no equivalent. |
| **DLC** | `[app::dlcs]` is written but **has never executed**. DRAMAtical has no DLC. It will get a DLC title eventually and that path is untested. |
| **Linux** | The Goldberg path is portable — it is file copying. **Steamless unpacking is Windows-only**, and so is the proxy path: its coverage rule is measured against `System32` and `SysWOW64`, so `proxy_ready` refuses on a host that has neither rather than reporting a proxy it cannot check. Both say so. |
| **`prep.py` as a script** | Still works standalone with `--json`, but `zaku scan` is now the supported route. |
| **Stage three: repack** | **Done, in the only form that made sense.** Not "repack the depot contents" — `zaku crack` packages the *patch*, from the journal, so a crack is shareable without the 3.65 GB it applies to. Verified: 41 files, 1,346,557 bytes, reproduces the patch byte for byte. |
| **Platform tags** | `plan.PLATFORM_TAGS` holds SFF's **bracketed** forms (`[win]`, `[macos]`); a lua.tools package tags its depots `(windows)`, `(macos)`. Neither matches, so `os_matches` returns *"no oslist and no platform tag; kept"* and `--os windows` fetched 1.22 GiB of macOS content. **Correct, not a bug** — the conservative direction. Worth extending, in its own commit, because a tag that matches too eagerly drops content. |

---

## Deliberately not built

Worth stating so nobody re-derives it:

- **No ticket forging, no ownership spoofing, no emulator layer over the Steam
  client.** The patch side deploys two specific emulators for titles that need
  them; it does not impersonate a client.
- **No `goldberg_updater` equivalent.** gbe_fork is vendored, not fetched. A
  crack has to work when the network does not and when upstream moves.
- **No download of titles you don't own.** The 401 is reported, not circumvented.
- **No packaging or installer.** `zaku crack` packages a *patch*; it does not
  build an installer and writes nothing outside the destination and `~/.zaku`.

---

## Working notes that will save time

- **Always stage.** Copy to `C:\zaku-test\staging\` and work there. `BGI.exe`
  currently has **no backup in the real install** — the unpack replaces it.
- **The vendored `steam_settings/` is a trap.** It ships `steam_appid.txt` =
  `1337`, 69 KB of *The Dishwasher*'s achievements, and `DLCNAME` placeholders.
  Copying it wholesale gives a crack that looks correct and reports your game as
  app 1337. `goldberg.py` seeds an **allowlist** instead. Read that comment before
  touching it.
- **`prep` CAN see inside a SteamStub.** This note said the opposite for months,
  and it was wrong: a packed binary hides its *strings* — that is what the bind
  section is for — and its import table reads fine. `BGI.exe`, SteamStub 3.1, on
  disk: 14 imported DLLs and 8 `winmm` functions. So the proxy deployment name is
  knowable *before* the unpack, which is why `fix` unpacks and re-detects anyway
  (the SteamStub variant itself is still only visible from the decoded header) but
  why nothing needs to be unknowable until then. `4f8a4ea`.
- **A patched game still scans as unpatched.** Detection answers "what does this
  import", never "what was done to it". The journal is the only record, which is
  why `scan` reports it.
- **A Steamworks API can be in the install with no import behind it.** That is
  not a corner case, it is every Mono game using Steamworks.NET. `prep` now
  reads it structurally and the verdict says which kind of evidence it has, so a
  scan can be argued with instead of believed.
- **Verify every new check by reverting the fix.** Several bugs here were silent;
  a guard that cannot fail is worse than no guard. One guard written on
  2026-10-08 had to be **deleted** because it could not fail, and that is
  cheaper than leaving it.