# PLAN.md — where this is, and what is next

> Companion to `PROJECT.md` (orientation) and `CHANGELOG.md` (history).
> Status as of 2026-11-15: **2694** distinct checks green -- `zaku_check` **2179**
> (read off today's run; it already contains `aes_check` 47, `prep_check` 58,
> `pics_check` 56, `fixes_check` 206 and `buildinfo_check` 187), `selftest` **482**
> and `textual_check` **33** -- and **2742** with `manifest_check` **48**, which is
> the only suite not already inside `zaku_check`. The header carried 2300/2348 by
> counting `prep_check` twice. Mutations **368**, all red as of 2026-11-14 (`--jobs 8`, 72 min) -- 343 when this
> list was written, which names what they guard rather than adding up: six for Ryuu's three request endpoints as measured live (the 403, the two refusal shapes, the note that stops offering a cookie, the body in a 4xx/5xx report, the CLI's cookie warning), five for `zaku fix`'s rendering (the undo offer's two halves, the warn/note level, the appid label, an appid of 0 printed as one), six for the panel's three Ryuu asks (the route, the dry run in the argv, the kind validation, the ordering, the branch in the argv, the branch missing from the request), seven for Ryuu's three request endpoints (`--dry-run`, the
> ordering before the catalogue, the two refusals, the quoting, the 429), seven for the fix panel (the credential route, the hubcap store, the Test verdict), ten for the HVAuto/CrakFiles link catalogues, five for the `osarch`/language/low-id rule, eight for ManifestHub corroboration, six for the
> Ryuu JSON catalogue, eight for Ryuu's API key (six in `ryuufixes`/`fixauth`,
> two in the CLI's refusal), four for the completed-depot checkpoint, eight for
> the stall watch (`STUCK_TIMEOUT`, the validating retry), one for a fixture root
> that is its own `mkdtemp` directory again, and one that puts `prep-check-` back
> outside the residue sweep's prefix list.
>
> **This header carried 1732 and then 1776, and both were stale on the day they
> were read** — the 2026-10-15 run said 1262 and this morning's said 1318, and the four guards added with it took it to 1318. It is
> the sixth time a total in these documents has not been read off a run, and the
> first with a cause worth naming separately: the five before it were figures
> *copied between files* and ageing at different rates, and this one was **never
> written at all** after 2026-10-15. Thirty-seven of the missing fifty-two were
> written on 2026-10-16. A figure with no date beside it is indistinguishable from
> one that is current, which is why this paragraph now names the day it was read.
>
> This header used to name a commit hash, `9079ed8`, which was two commits stale
> by the time anyone read it. A date cannot go stale that way.

---

## What works today

Everything on this list is **done, committed, and verified against real games** —
not sketched.

| | status | evidence |
|---|---|---|
| Download a LuaTools package by manifest, one depot per process | done | `zaku luatools`, 4 depots, `cdn.tally` verified |
| **Download by explicit `depot:manifest` pairs, with no lua at all** | done | `zaku getraw --app-id A --depot D:M`. Shares only the subprocess driver; no package, no `.lua`, no `plan.build_plan` |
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
| **A game and its fix in one command, from a title id** | done | app 2215260. **81 s, 1.73 GiB, anonymous, no ownership**, 5/5 applied files hash-verified, **the game launches** |
| **Fetch a fix's own lua and zip from lua.tools** | done | `zaku auth luatools --code`, then `--fetch` with no `--for-lua`, `--steam-root` or `--from` |
| **Pack a patched game to send it on** | done | `zaku archive`. 6418 files, 121 MiB in, 86.5 MB out, 1.47:1. `--add` carries up to five extras in; `--tag` renames the tag |
| **Send the packed archive to public hosts** | done | `zaku upload`, 2026-11-02, and `archive --upload`. Seven entries in the host table and six that take a file: FileDitch one raw `PUT`; 0807 one multipart `POST` plus a proof-of-work; DropDrive a session and one `POST` per part; VikingFile, FilesYard and Origrid an upload session with one `PUT` per part. Where a host answers one URL per part the parts go several at a time (`--parallel`). Mocha is refused by name |
| **Ask whether a host is up, from a machine that is not this one** | done | `zaku upload --status`, 2026-11-03. `matchaup.my`'s `/api/status` is one 520 KB document covering 101 hosts: measured 5.9 s, all five of ours `up`, each row carrying its own age |
| **Filter a lua download by platform** | done | `zaku luatools --os windows`. `fixes --fetch` had **no** filter at all |
| **A folder the library has never seen** | done | a path box on the page; Add writes a library entry |
| **The small patcher, and a check that the patch is whole** | done | `zaku autopatch`. 18 checks, 17 mutations; running them found two silent faults in `goldberg.verify` |
| **Write the interface list the game's own DLL asks for** | done | `d4e77d2`. **9 where 23 were needed.** 2015-signed DLLs need the file; the age gate reads the certificate |
| **Acceptance on app 410890, against the published crack** | done | re-fetched depot 410891 alone, autopatched, launched. **Identical to Kryoto**: alive 60 s, `AppId: 410890`, no `EMU_MISSING_INTERFACE.txt`, 15/15 same lines, 0 other errors |
| **Deploy through `zakuro-tool`, then repair it** | done | `zaku autopatch --patcher zakuro-tool`. Delegation + adopt + scrub + `goldberg.apply` + `verify`. **Alone it crashes the game** (`0xC0000005`); after the repair, identical to Kryoto. 17 checks, 8 mutations |
| **A crack for a game that is never written to** | done | `zaku autopatch --to-zip`. Stage 4 files, patch the copy, zip, delete. Higurashi: **1,009 files / 530,014,583 bytes unchanged**, 79-entry zip, and unzipped over the clean game it launches and matches Kryoto |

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

**A fourth title, 2026-10-15: Baba Is You (app 736260).** The first through
`zaku auto`, one depot, 56 seconds, exit 0 — 6419 files and 126,714,659 bytes,
gbe_fork into `steam_api64.dll`, `steam_appid.txt` reading `736260` rather than
the template's `1337`, and a `--restore` back to `DCFAA13A…67799` byte for byte.
A second run went straight to patching and reproduced the same two figures,
which is the manifest agreeing with the disk.

**It is the Mono shape again** — `nothing needed` followed by *a Steamworks API
is present and no executable imports it, so something loads it by name* — so the
detection from `03ea88f` is what made it work, and an import scan would have
shipped a game that cannot start.

**What it found: steamcmd is a Linux build on this machine, and its absence is
reported as `WinError 193` with a traceback.** `tools.steamcmd_install_dir()`
holds `steamcmd.sh` and a `linux32/steamcmd` whose first bytes are ELF; neither
is a Win32 application. `steamcmd.py`'s search list does not include that
directory and would have raised the named `SteamCmdMissing` instead. So
`zaku verify`, `zaku get --app-info` and anything else wanting app info are dead
here. `auto` is unaffected. Detail and the two-part fix in `CHANGELOG.md`; the
search and the refusal half landed 2026-10-15, and the install half landed
2026-10-21 -- `zaku tools install` fetches Valve's Windows `steamcmd.zip` on a
Windows host now, and refuses a binary that is not a PE here.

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

### -1. Backlog set, chosen 2026-10-19

The operator asked for a survey of what the tool still needs, and this is the
answer in one place: five items **scheduled** in the order below, then the
**recorded but blocked** work kept separately at the end of this file so it is
not mistaken for a commitment.

Nothing here is started. Each item names the finding it comes from so the next
person does not re-derive it.

| # | item | finding | why now |
|---|---|---|---|
| 1 | ~~`zaku verify` skips `load_appinfo` when the folder has its own `Zakuinfo.txt`~~ — **landed 2026-10-19** | README §Backlog | `cmd_verify` now reorders as documented; `_verify_checks` proves the call is not made; revert mutation red |
| 2 | ~~`plan.py` A/B/C/E — the evidence split on the `unread` bucket~~ — **landed 2026-10-19** | HANDOVER §2, README §Known gap | two buckets + `os_evidence` + the key-reason; `_platform_checks` grown, 3 revert mutations red |
| 3 | ~~`fetch.py` sidecar preference over the mirror~~ — **landed 2026-10-21, properly** | HANDOVER §2 | `fetch.manifest_listing` (`fetch.py:265`) now reads **the package's own manifest** first, then `<out>/.zaku/depotcache/`, then the mirror. Item 3 was closed on 2026-10-19 against a *partial* fix — the download path (`fetch._manifest_for`) had always preferred the package's sidecar, but the **listing** — the one that decides which depots are for another platform — still went to the mirror. HANDOVER §2 names that as the cause of the Higurashi Ch.3 run. 8 checks, 2 revert mutations red |
| 4 | ~~`_redability.py` — marker, timeout, `--only`~~ — **already landed** | PLAN §0.1 | the `.zaku-red` marker, its verified-release, the repair pass, the `--only` filter and the not-git-ignored check are all in `_redability.py` and `zaku_check.py` |
| 5 | ~~attribution~~ — **landed 2026-10-20** | HANDOVER §1, README §Attribution | operator chose both placements with write-if-absent; 11 attribution checks + 6 red mutations; the full run caught a `PATCHED`-wrote-nothing regression |

#### 1. `zaku verify` without steamcmd

`cmd_verify` (`zakuro_cli.py:1066`, the unconditional call near `:1089`) calls
`load_appinfo` and then **throws its result away** whenever the folder carries its
own `Zakuinfo.txt` — `from_record = buildinfo.find_depots(recorded)` replaces
`chosen`, and `_find_build_record` already returns the real folder. So app info is
a prefetch discarded in precisely the case the command exists for. On this host it
also fails: `steamcmd` is a Linux build. The four-step fix is written out in
README §Backlog (`zaku verify needs steamcmd it does not use`); implement that
order — run `_find_build_record` first, skip `load_appinfo` when a record decides,
load it only for `--depot-ids` / `--skip-depot` / `--public` / no record, and make
the "store now ships a different manifest" note best-effort.

- **Test:** a folder with a real `Zakuinfo.txt` and no steamcmd on the path must
  still verify, and the seam must prove the `load_appinfo` call is *not made* —
  not merely that the answer is right, or the check passes while the dependency
  remains. Revert the fix and watch it go red (`PROJECT.md` rule 1).

**Implemented 2026-10-19.** `_verify_checks` (6 checks) drives the real command
through `main(argv)` with `load_appinfo` patched to raise, so "not made" is
proved rather than inferred; `--public` and `--depot-ids` each put the dependency
back. One `_redability.py` mutation (`if not use_record:` → `if True:`) goes red.

#### 2. `plan.py` A/B/C/E — the evidence split

**A** split the single `unread` bucket (`plan.py:744`, `:637`, `:719`) into "had
a name/oslist" and "no evidence at all", the second much louder and naming the
three fixes. **B** an `os_evidence` field on the plan row and its `to_dict()`.
**C** "manifest present but no usable key" as its own reported reason. **E** tests.

- **Do not change:** the fail-open policy, `plan.py`'s no-network contract, or the
  three-tier order (`oslist` → name → listing). The reasons hold: a false negative
  puts a Linux depot in a Windows folder, a false positive leaves a folder with no
  game in it.
- **The defect it closes:** a depot kept with zero evidence currently reads as
  reassurance; the message says the depot "rests on the depot name alone" when for
  a nameless package there is no name to rest on.
- **Fixture:** from the real Ch.3 manifests in
  `C:\Users\Mfree\zakuro-depots\.zaku\depotcache\`, per `PROJECT.md` rule 3 — a
  synthetic depot list would drift into agreeing with the code under test.

**Implemented 2026-10-19.** A done: `unread` split into `unread` (a name/oslist
placed it) and `no_evidence` (nothing did), with the second a louder note naming
the three fixes. B done: `DepotPlan.os_evidence` (`oslist`/`name`/`listing`/
`none`) plus `os_evidence_of`, in `to_dict()`. C done: a manifest present but
keyless is its own row reason, keyed on `cdn.parse_manifest`'s own wording via
`_key_is_the_reason`. E done: 12 checks in `_platform_checks` (the nameless
Higurashi fixture is the no-evidence case; `real_4019221.manifest` parsed with a
wrong key produces the real key phrase), 3 `os evidence:` mutations all red. The
fail-open policy, the no-network contract and the three-tier order are unchanged.

#### 3. `fetch.py` sidecar preference

`fetch.py` should prefer manifests sitting **beside the lua/package** over asking
the mirror (`fetch.py:240` `build()` → `:264` `manifest_listing()`). This is the
Ch.3 failure per HANDOVER §2 — a fetch-side sidecar-preference problem, **not** a
`plan.py` tier problem, and it is settled: do not re-investigate whether the tier
fired. C2's `os_evidence` work and this are the same defect family and read better
landing together.

#### 4. Harden `_redability.py`

A `.bak` written before each mutation edit and removed after a *verified* restore,
so an abandoned mutation is found and repaired rather than silently measured; and
either a longer timeout or a `--only` filter, because the full run now exceeds
120 s. See PLAN §0.1 and README §Open bugs, 2026-10-12.

**Landed, the last piece on 2026-11-14:** `--jobs N` runs the sweep as N
children over N throwaway copies of the tree, so the full sweep is 72 minutes
rather than 5.6 hours and the real tree is never written while one runs. The one
full pass measured 362 of 368 red; the six survivors were red at `--only` after
the fixes it turned up. `--slice i/N`
is the child half of it. The serial path is untouched, because it is the one
whose markers the repair pass depends on.

#### New seams — for whatever is built here

A new seam goes in **`run()` in `zaku_check.py` *and* in the seam list in
`_redability.py`** — an uncalled seam is indistinguishable from a check that
cannot fail, which is written into the comments in both files already. Use a
fixture built from real data rather than a synthetic list, and probe the guard
rather than the helper.

### 0. Open bugs, carried forward from the 2026-10-12 session

Everything below was found by the work that landed in `7932326`, `9080757`,
`fdf03e0`, `8e3f5cd` and `25c8386`. Written down so the next person does not have
to re-derive them from `git log`.

#### 0.1 The two that are real and unfixed

**A timed-out `_redability.py` run leaves the tree dirty.** The driver restores a
mutated file in a `finally` and then *verifies* the restore, which is the right
shape, but if the outer process is killed the `finally` never runs and the
mutation stays applied. It happened here: a run killed at the 120 s tool timeout
left `record.files = landed` deleted from `fixapply.py`, and the next `zaku_check`
run reported two `fixapply` failures that had nothing to do with the code under
test. Caught by `git diff`, not by the suite.

- **Fix:** a mutation marker. The driver writes the file it is about to edit to a
  sibling `.bak` *before* editing and removes it after a verified restore, so a
  later run can find and repair an abandoned one instead of silently measuring a
  broken tree. `PROJECT.md` rule: a test that reports on the wrong tree is worse
  than no test.
- **Also worth it:** the full mutation run now exceeds 120 s, so it must be given
  a longer timeout or a `--only` filter, or it will keep happening.

> **2026-10-24: the run could not even reach the mutations, and that is fixed.**
> The baseline made **67 live requests** — store searches from three seams, the
> 564 KB `listings()` catalogue from seven `buildinfo_check` harnesses, the
> lua.tools and hubcap endpoints — and every one carried `TIMEOUT = 20`. When the
> network answers it is 61 s and green; when it blackholes, 67 x 20 s runs past
> the driver's own 600 s child timeout and the sweep dies at the gate. This is
> the "hangs on the store search" in `HANDOVER.md`. `_redability._offline()` now
> refuses every non-loopback request and counts it: **960 checks, 0 failed, ~55 s,
> 51 refused (17 distinct)**, and **zero DNS waits** with the resolver made slow.
> The full sweep is therefore bounded at **about 4.6 hours** (301 x ~55 s) rather
> than unbounded — a background run; `--only` is still what a commit needs.

> **2026-10-27: the run reached the mutations and measured 320 of them with a
> dead child.** The 2026-10-26 sweep finished at `21 of 343 mutations went red`,
> and every one of the other 320 printed `** NOT RED **` with `(nothing fired at
> all)`. Three were re-measured by hand afterwards and all three were red, so that
> list was not a list of escaped guards: each child after the twenty-first exited
> without running the suite, which the timing alone shows -- 21 children at ~57 s,
> 320 at under 3 s, and 1067 checks do not run in three seconds. The parent read
> the child's check names and nothing else, so the exit code and the stderr
> traceback it had captured went unread and a dead child printed the same line as
> a check that cannot fail. `--emit` now prints a check count before any name and
> the parent reads it with the exit code; anything short of the parent's own
> baseline is `NOT MEASURED`, counted apart from blind, and the summary says how
> many. A full run is `343 x ~57 s = about 5.4 hours` -- a background run, as the
> note above already said. See `CHANGELOG.md` 2026-10-27.

**`zaku config --init` was exercised by hand before the checks existed.** The
first run of the new command wrote `C:\Users\Mfree\AppData\Roaming\zaku\config.json`
during a manual test and it was not cleaned up. That file is gone now, and the
checks use `ZAKURO_CONFIG_HOME` throughout, but the residue is a reminder that a
command whose default target is the user's real config directory should be tested
against an override *by default*.

#### 0.2 Found, understood, and fixed. Listed because they are the kind that recur

| | |
|---|---|
| `_run_depot` shadowed its own `report` parameter with the local report **dict**, so the downloader received a dict where it expected a callable and every progress tick raised `TypeError: 'dict' object is not callable`. Renamed the parameter `on_bytes` | `7932326` |
| `_redability.run_fixes_checks` wrapped each seam in `except Exception`, but this codebase signals refusals with `SystemExit`. A seam reaching one aborted the run and the driver printed nothing, which it reports as *"nothing fired at all"* and that is indistinguishable from a blind check. Now `BaseException` | `8e3f5cd` |
| `fetch.Options.extra` annotated `Sequence`, which nothing imported. `from __future__ import annotations` hid it until `get_type_hints` was called on the dataclass | `7932326` |
| `fix.many` built a private `JobManager` and threw the jobs away, so a UI could start a patch and neither watch nor stop it. `fix.submit_many` returns `(jobs, manager)` | `9080757` |
| `load_config` read `./config.json` and nothing else, so the settings a run used depended on the directory it was started from, which is wrong for any launcher with a working directory nobody chose | `8e3f5cd` |
| `guard_destination` raised a bare `SystemExit` carrying a sentence, so a UI had to match on prose to tell one refusal from another. `Refusal(SystemExit)` carries `code`, `dest`, `library` | `fdf03e0` |

#### 0.3 The desktop/web UI — **the first build shipped 2026-10-14**

> Phases C and D below are done. What is left is item 4, the archiver, and the
> two open questions at the end. The direction is in `DESIGN.md`; this entry
> records what moved.

`zaku_webapp.py` (stdlib-only, no framework), `static/index.html` (one file,
nothing fetched from anywhere), `zaku web`, and `zaku-ui.cmd`. **The server
drives `zakuro_cli.main` with a synthesised argv rather than calling the
library**, so there is one pipeline rather than two that drift, and the file
contains no pipeline logic at all.

Six of the seven defects in the port source are fixed and the seventh is
declined with a reason. The one that mattered most: `uc-archiver` had
`.state-DONE` against a `"done"` field, so **no status colouring had ever
applied** -- every bar rendered accent-blue in every state.

Thirteen checks drive a real server over a real socket. Five of the first six
could not be made red, because they inspected a signature or re-implemented the
check instead of doing it; they were rewritten to start a server and ask it
things.

1. **`DESIGN.md`. — written 2026-10-14.** The palette, the layout, the job card,
   the three dials and what each one is allowed to read, and the five things the
   interface must never do. Read that, not the paragraph below.

   > This item used to say the circular progress ring comes from `image.png`
   > and that `horizon-react.webp` is the secondary reference. **That was
   > backwards, and it was never measured.** `image.png` is a screenshot of the
   > todo panel -- dark ground, monospace, checkboxes, no circle in it anywhere
   > -- and the dashboard is plainly the one carrying the interface. The
   > dashboard is primary; the todo panel is the secondary reference, and what is
   > taken from it is vocabulary rather than layout. `DESIGN.md` opens by
   > recording the correction rather than quietly superseding this line.

   Catppuccin Mocha (`#11111B`, `#181825`, `#1E1E2E`, `#313244`), text `#CDD6F4`
   / `#A6ADC8`, accent `#F5C2E7`, dark-only, raw inline Lucide SVG. The three
   dials are bound to fields `jobs.py` already computes: `ENERGY` is `job.rate`,
   `RHYTHM` is `JobManager.active()` against `max_running`, `MOTION` is
   `job.phase` and `job.fraction`.

   **`Job.fraction` has been retuned as part of this, and it turned out to be
   two tables rather than one.** It was `0.08 + 0.84 * (done / total)`: a
   two-phase guess written for a download, against a pipeline whose phases
   mostly report no byte count at all, so a patch sat at 4% through an
   eight-minute Steamless unpack and then jumped. It is now phase-weighted --
   and **two** ladders, because `zaku batch --fix` runs the download and the
   patch inside one job, so a single merged table would either open a fix-only
   job at a quarter done or send the bar backwards mid-run. The phase map also
   turned out to be four emitters and nineteen names, not the fourteen first
   listed here; `batch` and `zakuro_cli`'s own `step()` were both missed.

2. **Port `webapp.py` and `static/index.html` from `uc-archiver`; do not rebuild.
   — done.**
   The bearer token, SSE with its polling fallback, queued submission, safe static
   serving and explicit `SystemExit` handling all transferred. Both live in
   `C:\Users\Mfree\OneDrive\Documents\zakuro-tool\uc-archiver\`.

   **Two flags in the first draft did not exist** -- `scan --dry-run` and
   `crack --out` -- and `crack --zip` turned out to take a path rather than
   being a flag. That is the "accepted, validated and dropped" class this
   repository has recorded twice, so the option table is now asked against the
   real argument parser by a check rather than trusted.
3. **`zaku-ui.cmd` / `.desktop` app-mode entry. — done.** Same HTML as the web
   path, same backend, one implementation. `.cmd` only so far; a `.desktop` is
   for a Linux host, and this is Windows.
4. **The archiver — done, 2026-10-15.** `archive.py` and `zaku archive`, and a
   Pack button beside the path box. Read `uc_archiver.py` first, as 2026-10-12
   recorded: it already had one, and calling it new code without reading it was
   a correction that had to be made twice.

   7-Zip preferred (free, and its output opens anywhere a RAR does), WinRAR
   second, output `<Game Name> [ZAKURO].<ext>` **beside** the folder rather than
   inside it. `--format` is a filter, not a hint: asking for one that is not
   installed is refused by name, because `--format 7z` quietly producing a
   `.rar` is the bug this took its shape from.

   It refuses a folder with no patch in it — the journal is the test, not the
   contents, because a folder with `steam_api64.dll` in it is not evidence and
   plenty of unpatched games ship one. `.zaku/` is kept, because a crack
   without its journal is a crack nobody can undo; `.DepotDownloader/` is
   pruned *in place* rather than skipped afterwards, since skipping still walks
   it.

   **Extras and a name — added 2026-10-21.** `--add PATH` copies a file or
   folder into the game folder before the pack, so it travels inside the
   archive; at most five, since the copies land loose in the folder. The copies
   stay afterwards, which is what makes a second run a no-op. `--tag` replaces
   the `[ZAKURO]` on the output name. Both reachable from the Pack panel, in
   the folder panel or the Games panel.

### 1. Per-game fixes from lua.tools — done, **and Ryuu is no longer blocked**

> Built 2026-10-09 in four commits. `gamefixes.py` → `fixrecord.py` →
> `fixapply.py` + `fixes_check.py` → the CLI and batch wiring.
>
> The design below was written 2026-10-08 from the sources themselves and is kept
> because it records *why*, and because two things in it turned out to be wrong.
> Both corrections are called out where they happen.
>
> **Two backup sources added 2026-10-25** — `zaku fixes --hvauto` and
> `--crakfiles`, both public build-keyed catalogues from `KoriaPolis`, both
> wired through `linkfixes.py`. HVAuto is **browse-only**: 107 of its 108 links
> are on buzzheavier behind a Cloudflare interstitial and every entry ships an
> empty `filename`, so the tool lists them and refuses by name. CrakFiles fetches
> from pixeldrain with the host's `sha256` verified, but 43 of its 48 archives are
> rar/7z, so three are usable today. Counts and the two measurement traps
> (`Far Cry® 5`, and `can_download` being true on a file that answers 403) are in
> `CHANGELOG.md` 2026-10-25.
>
> **All four documented endpoints are wired as of 2026-10-25.** `/api/download`
> was the only one in use, and the other three were a method with no caller under a
> docstring that said "subcommands". They are `zaku fixes <appid> --ryuu
> --ryuu-request update|game|branch` now, with `--dry-run` and one exit code for
> "accepted" against one for "not". **Measured 2026-10-26**, all three, and the
> measurement changed the code: only `X-Auth-Key` authenticates them (the live
> cookie that downloads archives is ignored), a refusal is a `403` rather than the
> archive's `401`, and `/requestbranch` refuses `public` by name. `ryuu.md` has the
> matrix; `CHANGELOG.md` 2026-10-25 is the one live request that was spent before
> this.

**What a "fix" is, and why this is not part of the patch.** A LuaTools fix is a
per-game bundle for problems that are *not* Steam DRM — OnlineFix, Rockstar,
Ubisoft, "SteamTools Achievements Fix", Denuvo, voices38. So it lands **after**
the emulator patch, not instead of it: our patch answers Steamworks, the fix
supplies what Steamworks never covered. Their own client applies one with no
confirmation (`ConfirmAsync: null`), and requires the game to be installed
(`CanDownloadFix => GameInstalled && !IsApplied`) while a `manifest` slot does
not — which is the same before/after split, arrived at independently.

**The order the operator specified:** look the fixes up **before** the download,
apply them **after** the patch. Both halves are asserted on behaviour rather than
on source text — `_redability.py` reverts each one and watches the right check
fire. (The first version of that ordering check compared two string offsets and
went stale the moment a comment moved; it is now driven by recording what the
worker actually called.)

#### What shipped

| | |
|---|---|
| `zaku fixes <appid>` / `--tag` / `--search` | read-only, **guest-safe**, 1,833 games live |
| `zaku fixes "<dir>" --applied [--json]` | reads `.zaku-fixes/`, **no network at all** |
| `zaku fixapply "<dir>" --from fix.zip` | the apply. `--from` is **required**, which is what makes it work with no account |
| `zaku batch --game-fixes` | lookup before the depots, apply after the patch, own counters |

#### The token routes, stated correctly

**Three exist. Two of them work.** `zaku auth luatools --code <CODE>` is
implemented and is the only one that gets a token on its own.

| route | status |
|---|---|
| `/login` code → `redeem` → Supabase `verify` | **implemented**, `luatoolsauth.py` |
| `ZY_FIXES_TOKEN` in the environment | **implemented**, and still wins over the store so CI works |
| `%AppData%\LuaToolsGui\auth.dat` (DPAPI) | **considered and declined** |

`auth.dat` stays declined at the operator's instruction, and the reason is the
one that matters rather than a technical one: reading
`%AppData%\LuaToolsGui\auth.dat` means reaching into a different application's
credential store. DPAPI's `CurrentUser` scope means the blob only decrypts for
the account that wrote it, which makes it technically safe and is **not** the
point — it is their file. `PROJECT.md` records the same judgement about Steam's
`config.vdf`, where nine hardcoded candidate paths meant a real install was
never found.

**The measured fact the refresh token is for.** A session from the live service
carried `expires_in` **3599**. A token exported to the environment is therefore
dead in an hour, and the only way to get another is to run `/login` and redeem a
fresh code. Holding the refresh token is what makes one login enough.

**What it did not change, deliberately.** `gamefixes.env_token()` is still an
environment read and nothing else. The store is consulted by
`fixauth.lua_token()`, which the two call sites already had a parameter for. A
store read inside `gamefixes` would make a signed-in machine behave differently
from a guest one, which is the shape `PROJECT.md` rule 2 is about — and it is
not hypothetical: five checks broke against it the moment it landed.

#### Where the design was wrong, and what replaced it

1. **Chained fixes get an ordering rule after all — not by policy, by hash.**
   This section argued no ordering rule is needed because a hash check catches
   what one would have to be maintained to prevent. That stands, but the shipped
   `_apply_game_fixes` applies in service order (newest first, as served) and
   **reports** that order rather than asserting it is the only one that works.
   Where two fixes overlap, the second's `hash_after` simply will not match after
   the first overwrites it, and `zaku fixes --applied` says `drifted` and names
   which file. That is the answer, and it is the same answer on every platform.
2. **A `manifest`-only fix is a real case, and it is not skipped silently.**
   The design read `fix` and `manifest` as two download slots; a fix carrying only
   `manifest` has no files to drop in, so it is skipped with `(no fix slot)` on
   the job's line and kept out of `fixes_applied`.

#### Three things found by running it, not by reading it

- **`fixes_applied` named fixes that were never touched.** It was built from the
  catalogue's list rather than from what the writer returned, so `--json` reported
  a fix as applied that had been skipped for having no `fix` slot. The printed line
  was honest; the machine-readable field beside it was not. This is the exact
  class `PROJECT.md` rule 2 is about, and it had **no check at all** until now.
- **`_redability.py` was reporting verdicts that depended on the clock.** CPython
  keys a `.pyc` on mtime truncated to whole seconds, so mutate-and-restore inside
  one second could leave the import reading stale bytecode. `hasManifest` came
  back NOT RED about one run in four while going red every time it was measured
  alone — and the other 34 said 35 of 35, so most runs looked perfect. Each
  mutation now runs in its own process. **A driver whose answer changes with the
  clock is worse than no driver**, because it mostly says what you want to hear.
- **The reference implementation's own record is a fixture, and it is on disk.**
  `%APPDATA%\LuaToolsGui\applied-fixes.json` names app 2161700, fix
  `a761a38f-…`, 16 files, applied 2026-09-20; the game's `.luatools-fix/` tree
  holds the pre-fix originals as `.bak`. That is a real prior apply with a known
  file count to check against, which `PROJECT.md` rule 3 asks for and which no
  synthetic fixture could be.

#### Verified against it

| | |
|---|---|
| the six `.bak` originals, rebuilt and hashed | **6/6** match the record's `hashBefore` |
| the ten post-fix files, written and hashed | **10/10** match the record's `hashAfter` |
| added/replaced split across all 16 paths | **10 / 6** — the record's own split |
| `steam_appid.txt` | ours `1f2c24ec…8744`, the record's `hashAfter`, byte for byte |

The six replaced binaries are gone from this host — Steam replaced them since the
apply — so their post-fix side is not compared. Everything comparable is.

#### Still open

- **Ryuu — the fix path is now measured, and it is not what this entry said.**
  **The blocker is gone as of 2026-10-09**: the credential was stored
  (`zaku auth status` → stored 2026-10-09 14:38, `~/.local/share/zaku/ryuu-session`)
  and the 007 First Light archive was fetched end to end on 2026-10-10 —
  220,728,564 bytes, sha256 `4fb638bfec01a668`, nine members. This heading used to
  read *"Ryuu still blocked on the operator"*, which is no longer true and would
  have sent the next reader back to a conversation that has already happened.
  `/api/fixes` and `/api/fixes/list` still 404, which is true — but they are not
  the only endpoints. **`/files/fixes.json` is public (154 KB, 512 games, 520
  fixes) and is what `ryuufixes.py` reads since 2026-10-23**, so "scrape it" is
  no longer the answer; see `CHANGELOG.md`. The rest of this entry was wrong in a
  way that mattered:

  | | |
  |---|---|
  | `/fixes` unauthenticated | **302** to `/login?next=/fixes`, which 302s to `discord.com/api/oauth2/authorize` |
  | `/fixes` with a login cookie | **200**, one page, **512 game cards**, no pagination |
  | a fix archive, no credential | **401** `{"error":"Login, auth_key, or auth_code required."}` |
  | the same archive, with the cookie | **200**, 12,228,026 bytes, `application/zip` |

  So the server names **three** accepted routes — `Login`, `auth_key`,
  `auth_code` — and `provider.py`'s `X-Auth-Key` is the second one, still
  served. **This entry previously called that route unproven, and a later note
  here called it dead. Both were wrong**: a bad key and no key both answer 401,
  so probing cannot separate them, and only the error body distinguishes the
  cases. `provider.py` was never broken and is not being changed.

  **007 First Light (app 3768760) is the first card on the page** and its fix is
  `007.first.light-voices38.zip`, badge `Bypass`, **220,728,564 bytes**,
  measured with a ranged request rather than a guess.
- **The `auth.dat` route is not untested; it is not built.** See *The token
  routes, stated correctly* above. The routes exercised live are the guest path,
  its refusal, and since 2026-10-11 the `/login` code exchange.
- **`fixapply` is one-way, deliberately.** No backups, no restore. That is a
  decision and it is argued in `fixapply`'s docstring and the README, but it is
  also the thing most likely to be regretted. Note what the voices38 fix does,
  measured on app 3768760: it **renames** Valve's `steam_api64.dll` to
  `steam_api64.v38` (byte-identical to the manifest's SHA-1) and drops its own
  in its place, so that half is a rename to undo rather than a re-download.
- **A `--dry-run` that spends the quota was fixed here, and the fix is the
  argument for running things.** `--fetch --dry-run` fetched both fix slots —
  217 MB and two of 25/day — on a run whose own help says it writes nothing,
  because the gate lived in the *third* step. Worse, two checks pinned it: they
  proved "the manifest slot is fetched" by running a rehearsal, which was only
  possible through the defect. **A check that can only pass through a bug stops
  guarding the moment the bug is fixed.** PLAN.md's standing advice to run the
  tool rather than read it is not about finding new defects; it is about this.

### A fix with no manifest slot never downloads the build at all

Measured across the catalogue, 2026-10-12. **Most published fixes are
manifest-less.** Checked: Terraria (105600), Papers Please (239030), Stardew
Valley (413150) and Outer Wilds (753640) all publish `has_manifest=False`, and
every title sampled under `Online Fix` did the same. Of 1834 games with a fix,
the `voices38-crack` set (31) and a handful of `Generic`/`Ubisoft` ones carry
both slots.

For those, `zaku fixes <appid> --fetch` currently:

1. warns `this fix ships no lua, so the build it wants is unknown`
2. fetches the **fix** slot, spending 1 of 25/day
3. **skips the build download entirely** — there is no lua to pin a build, so
   step 3 of the workflow is guarded on a lua that does not exist
4. and then applies to a folder that was never created, which refuses

So the one-command route works for a minority of the catalogue, and fails in a
way that costs quota first. **Decided: document, do not build.** The obvious
improvement — generate a lua pinning the current public build when the fix has
none, download that, and report the result honestly as *not build-verified* —
would cover most of the catalogue and is strictly better than applying to
whatever is there. It also changes what `--fetch` means for the majority of
titles, which is a decision rather than a patch, and it is not the operator's
call to make silently.

- **`--os` did not reach `zaku luatools`, and `--fetch` inherited that — fixed
  2026-10-15.** It had **no** platform filter at all and fetched whatever the lua
  pinned, so `--fetch` pulled Until Then's `[(linux, 64-bit)]` depot alongside
  the windows one: bandwidth, disk, and one of the service's 25 fetches a day.

  `zaku luatools --os` exists now, and filters by the depot's **own name** --
  because this command deliberately does not ask steamcmd what the app looks
  like, and asking would be the difference between fetching an archived build
  and fetching the current one while appearing to do the former. Measured on a
  five-depot lua: `Linux 64-bit` and `Mac` dropped, each with its reason;
  `Depot 2130461` and `German Language Pack` **kept**, because a depot the
  naming cannot place is kept. Dropping one is how a package silently loses a
  language pack.

  The flag is on `fixes` too and is **forwarded** to the hand-built argv, because
  a flag on the subcommand that the composing command never passes is "accepted,
  validated and dropped" in a new place — the same class this repository has
  now recorded four times, in four different places.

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

### 4. The UI - **built, 2026-10-14. Two questions left open by it.**

> This section said the UI was *blocked on nothing, needs a decision*, and listed
> four things it would force. Two turned out to be already answered and one was
> the wrong question. They are marked below rather than deleted, because the
> answers are the useful part.
>
> **2026-10-25: the fix panel landed, and the last bullet below is stale.**
> `Fix sources` is a sixth view: four source tabs drawn from `/api/status`, a
> normalised row per published fix, the command's own obstacle on every entry it
> cannot use, a Fetch that queues `zaku fixes` and an Apply that queues
> `zaku fixapply`. The lookup is a GET that runs `--json --dry-run`, so a panel
> refresh cannot download (`zaku_webapp.Server.fixes_argv`). And
> `--allow-in-steam-library` *was* drawn on 2026-10-14 -- `#allow-lib-label`,
> shown only when `/api/check-folder` says the named folder would be refused --
> so the bullet below records that rather than the claim it used to make.

The library contract was in place. What a UI needs is thin:

```python
import fix
outcomes = fix.many(dirs, fix.Options())
for o in outcomes:
    o.to_dict()      # state, detected, unpacked, emulated, journal, appid, detail, reason
```

**Open questions a UI forces**

- ~~Where does the user pick the destination?~~ **Answered by not asking.** The
  page runs `zaku fix <dir>` and inherits whatever the CLI would do, including
  `DEFAULT_ROOT` being `~/zakuro-depots`. `appinfo.destination(root, appid)`
  still decides -- inside the command rather than inside the browser, which is
  the safer place for it.
- ~~Progress events: `fix.many` uses `JobManager` but does not expose the `Job`
  objects.~~ **Already done**, by `9080757`: `fix.submit_many` returns
  `(jobs, manager)`. The page reads `jobs.Job.to_dict()`, which the other two
  serialisers in the repository now agree with.
- Cancellation: `Job.cancel` exists and the page uses it, through
  `POST /api/jobs/<id>/cancel`. `fix.many` still does not take a `cancel`
  callable; the page does not need one to stop a job.
- `--allow-in-steam-library` -- the guard that refused `--out C:\Games`, and now
  also refuses to patch a game inside one. **The checkbox was drawn on
  2026-10-14** -- `#allow-lib-label` in `static/index.html`, hidden until
  `/api/check-folder` says the named folder would be refused, with the JS line
  that sends the flag, both held by `_web_page_checks`. This bullet said "still a
  checkbox nobody has drawn" for a month after it shipped; the claim was stale,
  not the work. The refusal carries a `code` (`fdf03e0`), so the page can say
  which refusal it was rather than showing prose.
- `crackzip.build` is callable the same way, so "patch and share" is one more
  button rather than a subprocess. `crack` is already a kind the page offers;
  where the zip lands is still the CLI's decision.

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
| **`cmd_fix` has no rendering guard** | **Fixed 2026-10-26.** The three restore guards drove `fix.game`, not the print condition, so they held whatever that condition said. `cmd_fix`'s human branch is now `zakuro_cli._fix_text`, the same shape as `_scan_text`, with `_fix_render_checks` as its seam and five mutations red -- including the one that mattered: a revert of the "changed something" half put "Launch it, and `--restore` undoes it" after an undo, with the suite green. |
| **A flag that is accepted and dropped** | `--slot` and `--login` both were, and both are fixed (`9079ed8`, and the commit after it). Worth recording as a *class*, because nothing in the suite could see either: a check exists for every behaviour a command has, but nothing asserted that a declared flag reaches the code that consumes it. `batch.Options.extra` was the same fault earlier — eleven tuning flags accepted, validated, and discarded. **When a flag is added, the check should be "the value reaches its consumer", not "the flag parses".** |
| **DLC** | `[app::dlcs]` is written but **has never executed**. DRAMAtical has no DLC. It will get a DLC title eventually and that path is untested. |
| **Linux** | The Goldberg path is portable — it is file copying. **Steamless unpacking is Windows-only**, and so is the proxy path: its coverage rule is measured against `System32` and `SysWOW64`, so `proxy_ready` refuses on a host that has neither rather than reporting a proxy it cannot check. Both say so. |
| **`prep.py` as a script** | Still works standalone with `--json`, but `zaku scan` is now the supported route. |
| **Stage three: repack** | **Done, in the only form that made sense.** Not "repack the depot contents" — `zaku crack` packages the *patch*, from the journal, so a crack is shareable without the 3.65 GB it applies to. Verified: 41 files, 1,346,557 bytes, reproduces the patch byte for byte. |
| **Platform tags** | **Fixed 2026-10-11.** This entry used to read *"`PLATFORM_TAGS` holds SFF's bracketed forms; a lua.tools package tags its depots `(windows)`, `(macos)`. Neither matches, so `os_matches` returns 'kept' and `--os windows` fetched 1.22 GiB of macOS content. Correct, not a bug."* The diagnosis was right and the conclusion was wrong on both halves. It was **not** correct — it downloaded the wrong platform and reported nothing wrong — and those two parenthesised forms would have fixed **5 of 309** depot names. Measured across all 42 packages in `C:\Steam\config\stplug-in`, the real vocabulary is prose and underscores: `data_windows`, `DEV_WINDOWS`, `Disco Elysium English Win64`, `NEEDY GIRL OVERDOSE Win`/`Mac`, `Higurashi Watanagashi OSX Depot`, `Linux - Launch Overrides`. **Seven packages** carry a base plus one depot per platform (1034940, 1451940, 410890, 472870, 526490, 577480, 632470) and all four of each were being kept; `214490` alone was pulling 16 macOS and Linux depots. Now matched as **whole tokens**, in a separate table consulted only after the bracketed one, so the conservative direction is unchanged: all 111 names carrying no platform word are still kept under every target, verified by replaying all 309. |
| **Unnamed depots** | **Fixed 2026-10-17 — and it was the same fault, one tier down.** 410890 is one of the seven packages the entry above names, and **all three of its depots are unnamed and carry no `oslist`**, so the vocabulary above matched none of them and `--os windows` fetched the Linux and macOS halves: 880 files with four empty `Plugins/x86/` directories that make Mono resolve `CSteamworks` to the wrong assembly and the game exit after 1.1 s, plus a 903-path `.app` bundle. No naming table can fix this, because there is no name. There is now a **third tier that reads the depot's own manifest**: a depot is another platform's when it carries a shape no build for the target carries (`.so`; `.dylib`, `.nib`, `*.app/`, `*.bundle/`, `Contents/MacOS`) **and** ships no executable of the target's own at the depot root. Both halves are load-bearing, "foreign" is relative to the target, and it fails open — an unweighable depot is kept and **named in `plan.notes`** rather than silently kept. `zaku luatools --os` still filters by name alone. README § *Choosing a platform* has the numbers. |

---

### 6. Where a manifest comes from - **landed 2026-10-21, the archive with it**

The manifest fetch had **one** source, `cdn.MANIFEST_MIRRORS`, with exactly one
entry. One mirror being down took down every `.lua`-package download, and
`PLAN.md` section 5 has said so since it was written.

There are now **four** routes, and which one runs is the operator's choice
(`--manifest-source {mirror,archive,cdn,auto}`, default `auto`):

| | what it is | in the path |
|---|---|---|
| `mirror` | `manifest.luastools.xyz` -- unchanged, and one host with no fallback | the mirror |
| `archive` | the Internet Archive's per-file snapshot of ManifestHub, keyed by app | the archive |
| `cdn` | a request code from a third-party service, then the manifest from Valve's own content host | the request-code service |
| `auto` | **the default** -- the mirror, then the archive, then the content host | each only if the one before it said it did not have that build |

**The correction this rests on is in `HANDOVER.md` section 2b**: a request code
does **not** have to come from Steam, and `cdn.py`'s own claim that it cannot
fetch a manifest without the CM session that issued it was false. It was tested
and it was measured. What has not changed is the **chunk** half -- that still
needs a CM-issued token, so `DepotDownloaderMod` still does the bytes.

**The archive landed, and it is a redundancy source rather than a primary.**
`https://archive.org/download/manifest-hub-repo/branches.zip/branches/{app}/{depot}_{manifest}.manifest`
needs no key, no account and no token. It is keyed by **app**, which the depot
id does not imply, so it runs only where the app id is known; without one it is
skipped and `auto` goes on to the content host -- an unaskable route is not an
absence, and getting that wrong was one of the two defects the new checks
caught. The other was a mutation whose pattern no longer matched after the
rewrite, so the driver skipped it instead of measuring it -- a skip is not proof
that a rule cannot fail. Its coverage is uneven
(472872 and 472873 answer 503 consistently, 472871 answers 200), but where it
answers the bytes are the mirror's: depot 658621 / manifest
2378265908064537538, 140,655 bytes, sha256 `8b506229...`, pre-decrypted like
the mirror and unlike the content host. That is why `auto` puts it before the
content host.

**ManifestHub corroboration — landed 2026-10-22.**

`keys.py` is first-writer-wins and records provenance; `ManifestHub`'s
`depotkeys.json` is a second pool that lets agreement be the evidence. Measured
against the pool on this host: **175,741** agree, **4** genuinely disagree
(depots 2473120, 2473121, 3029930, 3929250 -- four out of 288,381), **13** depots
the pool has blank that ManifestHub fills, and **3,388** the other way, which is
why the pool stays first and ManifestHub is a corroborator rather than a
replacement. The **112,600 empty values** in ManifestHub are dropped at fetch
time, or they would poison those depots permanently through first-writer-wins.

What it does now, and what it deliberately does not:

- It applies only to `wanted ∩ current SUSPECT`: a depot actually asked for, and
  only where the pool has a value and the provenance is already unverifiable.
  Agreement promotes that state to `corroborated`; a key from a provider, lua or
  `config.vdf` is never touched, and ManifestHub never introduces a depot.
- The four conflicts are never auto-adopted. The pool value stays, the state
  stays `suspect`, and the run emits one aggregate warning naming the ids -- not
  the values.
- `--no-manifesthub` disables the lookup. `ZY_MANIFESTHUB` moves the cache from
  `~/.local/share/zaku/manifesthub_depotkeys.json`. There is no `zaku keypool`
  command; the result is exposed through `plan` and `plan --json`.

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

## Parked

**Committed to nothing, and started by nobody.** Listed so the finding survives;
do not open one of these without the operator saying so.

### Attribution — landed 2026-10-20

Implemented after the operator chose **both** placements and **write-if-absent**
(`attribution.py`, `goldberg.app_config`, calls in `fix.finish` and
`autopatch.finish`). The structural finding is unchanged and still the reason a
rename cannot be the answer:

- **Renames are structurally impossible.** `steam_api.dll`/`steam_api64.dll`,
  `steamclient.dll`/`steamclient64.dll`, `winmm.dll`/`version.dll` and
  `coldloader.dll` are each dictated by a PE import table or by our own proxy's
  imports; and `steam_settings/` is a literal inside the prebuilt
  `steam_api.dll`. A case-insensitive scan of the vendored binaries for `zaku`
  hits exactly one string: `\zaku-loader.log` inside
  `vendor/loader/{x86,x64}/coldloader.dll`.
- **Embedding a marker is out of reach.** It needs a vendored + built gbe_fork —
  9 prebuilt DLLs and assets, no source.
- **Both constraints are satisfied in code:** the credit is journalled only when
  this tool created it, and an existing `Zakuinfo.txt` is left alone. The credit
  line is outside `buildinfo`'s depot-row grammar, so `buildinfo.read()` returns
  `None` for it.
- **The bug the full run found:** `PATCHED` does not mean "wrote something" — an
  excluded run ends `PATCHED` with nothing changed, so the guard is
  `out.emulated or out.unpacked`. Check and mutation added.
- **Gotcha worth keeping:** `crackzip.py` packages everything in the journal's
  `created` list (minus `.bak`), so the credit ships inside a `zaku crack` zip —
  which is the point of a credit.

### The tooling around it, verified

- Repo root is `zaku\` (where `HANDOVER.md` lives), tip `f379048`, clean tree.
  `HANDOVER.md`'s tip line is stale; trust `git status`.
- The 2026-10-19 session wrote no attribution code; the 2026-10-20 session did,
  and the full `zaku_check` run caught the excluded-run regression before commit.

### A hubcap-free / `.lua`-free / `.NET`-free download path — **closed 2026-10-20, moot for this tool**

Researched, **not built, and not to be built.** It was parked behind an
owned-vs-unowned question; the operator answered it on 2026-10-20 (*"the whole
point of the tool is to download unowned games"*), which lands on the **unowned**
branch — GMRC returns `0` server-side for exactly those titles, so the `.NET`-free
chunk path would fetch none of the catalogue. The thread is closed, not deferred.
The long form is `HANDOVER.md` §2b; the finding in short:

Seven repos were read at source — `jericjan/SMD` https://github.com/jericjan/SMD
(hubcap-free manifest fetch/decrypt), `MCbabel/Steam-Manifest-Downloader`
https://github.com/MCbabel/Steam-Manifest-Downloader (default Rust engine
`steam-vent`: chunk download + decrypt, no `.NET`) and `landaire/steamroom`
https://github.com/landaire/steamroom (pure-Rust chunk download/decrypt/decompress)
— all three bearing on the question — plus DepotDownloaderMod
https://github.com/SteamAutoCracks/DepotDownloaderMod (the `.NET` binary zaku
drives today) and three that do not — steam2-winfsp
https://github.com/dr3murr/steam2-winfsp, Aether
https://github.com/michelegoku3/Aether and steam2_downloader
https://github.com/extremebleem/steam2_downloader (a Steam2 torrent
browser/extractor, needs .NET 10; no Steam3 path).

- **The manifest half is real and has prior art.** `jericjan/SMD` (Python,
  `steam[client]`) gets manifest gids from **anonymous PICS**
  (`SteamClient.anonymous_login()` → `get_product_info` →
  `depots[id].manifests.public.gid`), fetches the manifest body as a **plain
  `httpx.get`** of `{cdn}/depot/{d}/manifest/{m}/5/{req_code}` (using `CDNClient`
  only to pick the content server) and decrypts filenames with its own AES code
  matching `cdn.parse_manifest`. So hubcap and `.lua` are replaceable, in Python,
  and `cdn.py`'s surviving `manifest.luastools.xyz` half is the right half kept.
  SMD's own README lists `aria2`/`axel` as its transfer and requires GreenLuma --
  it is prior art for the technique, not a GreenLuma-free tool.
- **SMD leans on a third party for the request code** (a base64-obfuscated
  endpoint plus a Morrenus fallback); it never computes the GMRC from its own CM.
  A dependency-free zaku needs the real CM path, not that line.
- **The chunk half is shown** by two independent pure-Rust tools:
  `MCbabel/Steam-Manifest-Downloader` (default engine `steam-vent`: anonymous
  login → GMRC → chunk download + decrypt, no `.NET`) and `landaire/steamroom`
  (Rust crate: chunk decrypt + decompress, CDN pool). So the `.NET`
  DepotDownloaderMod subprocess is retirable on evidence; what remains is the
  GMRC entitlement response.
- **Sub-problem split:** metadata — solved in theory; manifest decrypt — solved in
  theory; chunk transfer — **shown** (pure-Rust tools), gated only by the GMRC.
- **The gate, resolved:** the tool targets content the account does **not** own —
  GMRC returns `0` server-side (Jan-2025 lockdown), so the `.NET`-free chunk path
  is **moot** (it fetches none of the catalogue). The manifest half is already
  covered (mirror + provider package path). **Nothing to build.** If scope ever
  moves to owned content, the plan is one spike of a Rust engine against one owned
  app — no new research.
- **cs.rin.ru read this session adds no mechanism** — `f=20`/`f=22` are
  members-only and are a file-distribution channel (no `GetManifestRequestCode` or
  `hubcap` hits). Its `Manifesto -- Steam3 Manifest+Chunk generator` (`t=159676`)
  is a fourth statement of the VZ/LZMA chunk container (generation side, not a
  download path). A hubcap specimen sits at `..\luas\2130460.lua`, outside the repo.

### `zaku getraw` — the raw path — **built 2026-10-21**

Not the same question as the closed section above. Here the operator holds an app
id and four `depot:manifest` rows and wants the bytes, and every existing route
insisted on a `.lua` first. `zaku getraw --app-id A --depot D:M` treats the two
numbers as the whole request: it drives the same per-depot DepotDownloaderMod
subprocess every route ends in (`fetch._run_depot`), with no package, no `.lua`,
no `plan.build_plan` and no `Package`. The long form is `HANDOVER.md` §2c.

- **Repo-side: done and tested.** `fetch.parse_raw_depots`/`run_raw`,
  `zakuro_cli.cmd_getraw` (+ subparser), `zaku_webapp.KINDS["getraw"]` with a new
  `target_flag` concept, and a `static/index.html` panel. Eight `zaku_check`
  checks and a `_redability` seam.
- **Open, and only the operator can answer:** the app id those four depots belong
  to, and whether they are encrypted. A depot id does not imply its app, so the
  route requires `--app-id` rather than guessing; a key is only needed for an
  encrypted depot. The dry run confirms the plan; no live download has been run.

---

## Recorded, blocked on an input this machine does not have

Real gaps, but no next-action can move them today — they need a title or a host
that is not here.

| | needs | why it is blocked |
|---|---|---|
| `[app::dlcs]` has never executed | a DLC title | DRAMAtical ships no DLC; the code is written and untested (PLAN §6) |
| a title that *imports* `steamclient.dll` directly | such a title | the coldloader-proxy path is built, but the direct-import case and its import-resolution question have no specimen on disk |
| ~~two host-dependent `zaku_check` failures~~ — **closed 2026-10-22** | — | the pair now prefers `C:\Games\A Date with Death\ADatewithDeath.exe` and falls back to `vendor/gbe_fork/steamclient_loader_x86.exe`, so it runs on any checkout; `prep_check`'s copy of the same check was being *skipped* and now runs too (**58**, not 57) |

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