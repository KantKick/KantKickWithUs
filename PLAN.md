# PLAN.md — where this is, and what is next

> Companion to `PROJECT.md` (orientation) and `CHANGELOG.md` (history).
> Status as of the last commit: `264a80c`. 1166 checks green.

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
| Remove SteamStub packing with Steamless | done | BGI.exe SteamStub 3.1 → clean, launches without Steam |
| Undo either, exactly | done | round-trip byte-identical on all three titles |
| Several games at once, queued | done | both real titles in one concurrent run |
| Download **and** patch in one queue | done | `zaku batch --fix`, carrying the package's appid across |
| Library-drivable contract for a UI | done | `fetch` and `fix` mirror each other |

### Verified round-trips

Both games were staged, patched, restored, and checked against ground truth:

- **DRAMAtical Murder** (app 1481080, api-emulator) — after apply + restore,
  all 16 depot files SHA-1 match manifest `4643713096940209872`, zero extras.
- **BGI.exe** (app 658620, SteamStub 3.1) — after apply + restore, SHA-256
  `0264CB02…D71F0`, byte-identical to the untouched install.
- **Dressmaker** (app 4019220, api-emulator) — after apply + **launch** +
  restore, 288/288 files SHA-1 match manifest `4927832881993919989`,
  1,274,241,991 bytes, zero extras. The only title where the patched game has
  been seen to run: its log reports `Steam initialized as gse orca`.

**This is the first time the Goldberg path has been proven on a title that
reaches Steamworks the way most of the catalogue does.** DRAMAtical imports
`steam_api` in its exe. Dressmaker P/Invokes it through Steamworks.NET, and
every part of the tool that assumed an import table had to be repaired — five
commits, none of them found by reading. `CHANGELOG.md` 2026-10-08 has the
detail.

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

### 1. Achievements — *not ready, and the design below is wrong*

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

### 2. The ColdClient apply mode — *only if you own such a game*

Detection is done and honest (see `CHANGELOG.md`). The apply mode is ~150 lines
ported from SFF: deploy `steamclient.dll`/`steamclient64.dll`, the arch-correct
loader, `extra_dlls/`, and generate `ColdClientLoader.ini`. All the binaries are
already vendored and unused.

**Do not build this speculatively.** The harm was the wrong answer, and that is
fixed. 0 of the 41 executables in a real library import `steamclient`. Build it
when there is a title to test it against.

---

### 3. The UI — *blocked on nothing, needs a decision*

The library contract is in place. What a UI needs is thin:

```python
import fix
outcomes = fix.many(dirs, fix.Options(api_emulator=True))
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
- `--allow-in-steam-library` — the guard that refused `--out C:\Games`. A UI
  should surface it as a checkbox rather than a cryptic error.

---

### 4. Generality — *needs titles, and it keeps finding things*

The Goldberg path is proven on **two** titles now, and the second one found a
blind spot that five separate commits had to be written to close. Every one of
them was found by *running* the tool, none by reading it. Assume the next title
does the same and that reading the code is not how this gets caught.

When another `.lua` package arrives, the first thing to do is
`zaku scan --all-under` and see whether the verdicts hold — and read the
verdicts for *how* they were reached, since "an api emulator, loaded by name" is
evidence and "an api emulator" is proof, and a report that cannot tell them
apart is a report that cannot be argued with.

Note the download path has its own ceiling, independent of this work: anonymous
manifest requests for a title you don't own return **401**. That is an ownership
check. It is reported per job rather than failing the run.

---

### 5. Smaller things worth knowing about

| | |
|---|---|
| **The appid on a bare folder** | `zaku fix --api-emulator` on a folder cannot know the appid, and Dressmaker ships no `steam_appid.txt`. The warning is correct and names both remedies; `zaku batch --fix` carries it. But under `--all-under` the appid **is** derivable from `appmanifest_<appid>.acf` matched on `installdir`, and we do not ask. Blocked on a real `.acf` fixture: `acf.py` refuses to fabricate one by design, there is no `.acf` in the repo, and there is no Steam library on this machine to capture one from. |
| **teeing what the emulator did** | gbe_fork here does not log, in any of the ways checked: no `steam_log.txt`, no environment variable in either DLL, nothing in `configs.main.ini`. A Unity title's own `-logFile` is the only window, and that is how `Steam initialized as gse orca` was obtained. Worth knowing before designing anything that needs to observe a run. |
| **`cmd_fix` has no rendering guard** | The three restore guards drive `fix.game`, not the print condition, so they hold whatever that condition says. `zaku scan` is guarded at the `_scan_text` seam; `cmd_fix` has no equivalent. |
| **DLC** | `[app::dlcs]` is written but **has never executed**. DRAMAtical has no DLC. It will get a DLC title eventually and that path is untested. |
| **Linux** | The Goldberg path is portable — it is file copying. **Steamless unpacking is Windows-only** and says so rather than failing obscurely. |
| **`prep.py` as a script** | Still works standalone with `--json`, but `zaku scan` is now the supported route. |
| **Stage three: repack** | Explicitly out of scope. `zaku` produces a directory of depot contents and stops. |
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
- **No packaging or installer.** Nothing writes outside the destination and
  `~/.zaku`.

---

## Working notes that will save time

- **Always stage.** Copy to `C:\zaku-test\staging\` and work there. `BGI.exe`
  currently has **no backup in the real install** — the unpack replaces it.
- **The vendored `steam_settings/` is a trap.** It ships `steam_appid.txt` =
  `1337`, 69 KB of *The Dishwasher*'s achievements, and `DLCNAME` placeholders.
  Copying it wholesale gives a crack that looks correct and reports your game as
  app 1337. `goldberg.py` seeds an **allowlist** instead. Read that comment before
  touching it.
- **`prep` cannot see inside a SteamStub.** A packed binary hides its imports, so
  what a game needs is unknowable until it is unpacked. `fix.game` unpacks, then
  **re-detects**, then applies. Do not collapse that into one pass — it is exactly
  the mistake that produced a confident wrong answer about `BGI.exe` earlier in
  this project's history.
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