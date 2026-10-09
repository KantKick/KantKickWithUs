# CHANGELOG.md

Per-commit record. `git log` has the subjects; **this has the findings** — the
bugs found, the wrong answers caught, and the decisions that were reversed. Read
the "what went wrong" lines before changing anything in that area.

Repo: this directory. Tests: **1370** (`zaku_check` 836, `prep_check` 57,
`selftest` 477 — the three the docs name), plus `aes_check` 47 and
`manifest_check` 48 — **1465** run individually.

The previous revision of that header said `1223` from `685 + 61 + 477`.
`prep_check` prints **57**, not 61, so the sum was carried forward rather than
read off a run. Corrected 2026-10-09, with the numbers taken from the output of
the day.

---

## 2026-10-09 — per-game fixes from lua.tools

`PLAN.md` item 1, built in four commits. `zaku fixes` reads the published-fix
catalogue with no account at all; `zaku fixapply` drops one into a game
directory, contained and recorded; `zaku batch --game-fixes` does both in the
download queue. It is a **fourth** thing the tool does, not a mode of `zaku fix`.

### What it is, and where it sits

A lua.tools fix is a per-game bundle for problems Steam never carried — OnlineFix,
Rockstar, Ubisoft, SteamTools Achievements Fix, Denuvo, voices38. So it runs
**after** the patch, never instead of it, and where the two overlap the fix wins.
That overlap is measurable rather than theoretical: the reference implementation's
own record for app 2161700 lists six `steam_api64.dll` replacements and nine
`steam_settings/` additions. Running the patch afterwards would mean gbe_fork
overwriting the fix's own build seconds later.

**Verified against a real prior apply by the other implementation.** Ground truth
is on disk — `%APPDATA%\LuaToolsGui\applied-fixes.json` names app 2161700, fix
`a761a38f-…`, 16 files, applied 2026-09-20, and the game's own `.luatools-fix/`
tree holds the pre-fix originals as `.bak`:

| | |
|---|---|
| the six `.bak` originals, rebuilt and hashed | **6/6** match the record's `hashBefore` |
| the ten post-fix files, written and hashed | **10/10** match the record's `hashAfter` |
| added/replaced split across all 16 paths | **10 / 6** — the record's own split |
| `steam_appid.txt` | ours `1f2c24ec…8744`, the record's `hashAfter`, byte for byte |

Six of the sixteen post-fix binaries are no longer on this host — Steam replaced
them since the apply — so their post-fix side is not compared. Everything that
can be compared, is.

### Three defects found while finishing it

**`fixes_applied` named fixes that were never touched.** `batch._chain_fixes`
built the list from the catalogue's fixes rather than from the ids the writer
returned, so `--json` reported a fix as applied that `_apply_game_fixes` had just
skipped for having no `fix` slot. The printed line was honest — it named the skip
— and the machine-readable field beside it was not, which is the arrangement
`PROJECT.md` rule 2 calls the serious kind of wrong. The fix changes the injected
callable's contract to return `(phrase, applied_ids)`. **It had no check at all**,
which is the other half of the finding: `_chain_checks` exists now and holds ten.

**`_redability.py` reported verdicts that depended on the clock.** CPython keys a
`.pyc` on the source's mtime *truncated to whole seconds* plus its size, so
mutate-and-restore inside one second restores the size — and if a `__pycache__`
entry carries that same second, the import reads the stale bytecode instead of
the file on disk. `hasManifest is ignored` came back NOT RED about **one run in
four** while going red every time it was measured on its own; the other 34
reported 35 of 35, so most runs looked perfect. Each mutation now runs in its own
process, with `PYTHONDONTWRITEBYTECODE=1` and the cache cleared first. Four
consecutive runs, 35 of 35, baseline 91. A driver whose answer changes with the
clock is worse than no driver, because most of the time it says what you want to
hear.

**A documentation guard that could not see its own subject.** The env guard
requires a *string literal* in `os.environ.get(...)`, which is the right
constraint — a constant is invisible to it, and the mutation that reads
`os.environ.get(ENV_TOKEN, "")` defeats it. The first cut at this feature passed
that constant and so slipped past a guard it should have reddened.

### Two smaller things, recorded because they were nearly wrong

- **A mistyped path creates the game.** Without the `is_dir()` guard,
  `zaku fixapply no/such/game` made the directory tree and wrote the fix into it,
  complete with a record. A mutation pass caught this, not a read of the code. The
  check now asserts the tree is *not* created, not merely that the call fails.
- **A directory entry extracted as a file** is what a real Windows-authored zip
  carries: `P3R/Binaries/` extracts to a zero-byte file where a folder belongs,
  and the next member's `mkdir` then fails on Windows. Zero-byte entries are
  skipped rather than extracted.

### What was deliberately not built

- **Ryuu.** `generator.ryuu.lol/fixes` redirects to Discord, `/api/fixes` and
  `/api/fixes/list` both 404, the web UI is OAuth-gated. `provider.py` knows only
  `/api/download/{appid}` with `X-Auth-Key`. **Still needs the real path from the
  operator**, and nothing in the shipped code pretends otherwise.
- **A restore for `fixapply`.** One-way, by decision: no backups, no revert. That
  is argued in `fixapply`'s docstring and in the README, and it is also the thing
  most likely to be regretted. The record carries no `hash_before` for the same
  reason — with no backup and no restore it would be a claim nothing could check,
  which is worse than absent. `hash_after` is there so `--applied` can tell a game
  update from a hand-edit.
- **`manifest`-only fixes applied.** They carry no files to drop in, so they are
  skipped with `(no fix slot)` on the job's line and kept out of `fixes_applied`.

---

## 2026-10-08, later

### `be3f57b` — docs: three files were corrupted by an edit, and nothing tracked them

**What happened.** A commit-message fix at 15:49 went through PowerShell with
an array that had been flattened, so `$p[0]` was one character and
`String.Replace` was called with a single character on each side. It rewrote
`PROJECT.md`, `PLAN.md` and `CHANGELOG.md` and did this to each:

| | |
|---|---|
| every capital `S` in `PLAN.md` | → lowercase `t` — `Steam` → `tteam`, `SHA-1` → `tHA-1`, `Status` → `ttatus`, `PLATFORM_TAGS` → `PLATFORM_TAGt` |
| every capital `T` in `CHANGELOG.md` | → lowercase `e` — `The` → `ehe` (×77), `Tests` → `eests`, `UTF-8` → `UeF-8`, `PROJECT.md` → `PROJECe.md` |
| all three | read as cp1252 and written back with a BOM, so every `—` became `â€"` and every `→` became `â†’` |

`PROJECT.md` took the encoding damage and no substitution, which is worth
stating because the interrupted session's own note claimed otherwise: it
asserted every `p` in that file had become a `y`, and there is not one.

**No prose was lost.** It is an encoding round-trip and two single-character
maps, both invertible, and the repair is mechanical:

```
raw.decode("utf-8").lstrip("\ufeff").encode("cp1252").decode("utf-8")
```

which succeeds on all three and brings back 26 / 34 / 114 em dashes and 2 / 1
/ 17 arrows. What is left is the character map, and it has to be derived
rather than guessed: 23 word forms over 41 occurrences in `PLAN.md`, 28 over
138 in `CHANGELOG.md`.

**Where the map came from, and the two entries it could not have got right.**
The obvious source is this repository's own history, which is exactly what was
not available — and the next best thing was opencode's SQLite database, which
holds every `read` tool output a previous session produced. 36,362 parts dated
before the corruption gave a 519,268-token vocabulary; a token absent from it
whose one-character fix is present is damaged, and a token present in it is
not. That resolves 42 of 49 occurrences in `PLAN.md` and 130 of 146 in
`CHANGELOG.md`, and the residue is small enough to read:

```
PIGEON_QUEtTt  ->  PIGEON_QUESTS      not PIGEON_QUEST: both S's were hit
COtT           ->  COST
tFF            ->  SFF                the corpus agrees, and CHANGELOG.md
                                     was never S-corrupted, so it says SFF
UeF-8          ->  UTF-8
ZY_SeEAM_ROOe  ->  ZY_STEAM_ROOT      checked against entitlement.py:91
```

The first two are the ones that matter. `PIGEON_QUESTS` and `COST` are
achievement names, and the ground truth is on disk: the game's own
`SOVEREIGN.ini` lists all 32, which is the same file `PLAN.md` cites when it
says a name scan is the wrong approach. A token that differs from its
neighbour by one letter in the middle is not a substitution a corpus
frequency can adjudicate, and getting it wrong would have written a false
achievement identifier into the file that argues names must not be invented.

Every environment variable restored was checked against the code that reads
it, in both directions: `ZY_STEAM_ROOT`, `ZC_STEAM_CONFIG_VDF`, `ZC_DDM_TOOLS`
and `ZY_CONNECTIONS` all appear in `zaku/`, and `ZC_REAL_CONNECTIONS` appears
nowhere — which is the point `9442306` makes, that it is documented and read by
nothing. A restoration that made the docs name a variable the code reads would
have been the wrong repair.

**The root cause is a sentence, not a PowerShell quoting bug.** `PROJECT.md`
said, in its own words, that these three files live at the workspace root
"because they are about the *work* and the next agent finds them before they
find the repository." That reasoning was sound and it is why there was no
`git checkout`, no `git diff`, and no `git stash`: the three documents a
repository is made of were outside the repository, on the strength of a
discoverability argument. They are inside it now, the workspace keeps a
`README.md` that points at them, and the sentence is gone.

**Three checks, both directions.** Absent and duplicated are different
failures. An edit made in a copy and never copied back leaves the repository a
version behind with nothing to say so; an edit made in the copy reads as
current, and it is the file the next session opens. So the guard checks that
the three are here, that no copy of them is one directory up, and that
`PROJECT.md` no longer makes the claim that put them there — the last one
because the sentence is what sends a reader to the wrong file, not the layout.

*Revert evidence, all three at once:* renaming `CHANGELOG.md` aside, dropping
a copy of `PLAN.md` beside the repository and restoring the old sentence turns
exactly **3 checks** red, each naming its own cause; `628 passed, 3 failed`.

*Also corrected here:* `PROJECT.md` claimed **1261 checks** immediately after
naming three suites which total 1166. Both numbers were true and neither said
which was which — a total is only meaningful next to what it totals. The line
now gives both, and both were re-derived from real runs rather than from the
numbers the interrupted edit left behind: `zaku_check` 628, `prep_check` 61,
`selftest` 477, `aes_check` 47, `manifest_check` 48.

**What this cost, stated plainly.** Roughly an hour of a session's attention to
recover three files whose content was never in doubt, and the recovery was
possible at all only because a tool this repository does not own happens to
keep a verbatim record of what it read. Neither of those is a good reason to
leave documents untracked.

zaku_check 628 → 631.

### The proxy path, end to end

Eleven commits after that one, and the shape of them is worth naming before the
detail: **six of them are the proxy path** — detect which name a game would be
loaded under, prove the proxy can forward what this machine has, write our own
loader, deploy it, and prove the whole thing on a real title by launching it. The
other five are corrections the work exposed, and two of those came from *running*
the game rather than from reading anything.

| | |
|---|---|
| `a06a6d2` | docs: Steam is installed, and it was never searched for |
| `5d60fe0` | fix: deploy both engines, and stop asking whether |
| `bb79947` | scan: describe a folder rather than handing back a command |
| `a0a7c0f` | **stop claiming to deploy to a game with no `steam_api` DLL** |
| `4e016d0` | refuse to patch a game that lives inside a Steam library |
| `a05ac8c` | vendor the coldloader proxy, and measure what it does not export |
| `777586c` | **refuse a proxy that does not forward what the local DLL exports** |
| `4f8a4ea` | **read the deployment name from the executable, or refuse** |
| `1747920` | our own coldloader, built from source in this repository |
| `c05533c` | **deploy the proxy path when there is no `steam_api` DLL to replace** |
| `ad7602c` | crack-only zip: the patch without the 3.65 GB |

### `a0a7c0f` — a game with no `steam_api` DLL was told it was being deployed

`fix` printed `Deploying anyway`, and then deployed nothing. The three messages in
a row — the note, the verb list, and the outcome's `detail: nothing to do` — were
all true and none of them was about the same action.

The cause was structural: `goldberg.apply` works by *replacing* an existing
`steam_api` DLL, so a title that ships none has nothing to replace. Found on a
real Ren'Py game (app 2835570): `state: patched`, `detail: nothing to do`, **zero
files written**, and an exit code agreeing with the least useful of the three.

This is the same species as `03ea88f` six commits earlier — a false *negative*
presented as a result — reached from the other end. The fix was to stop claiming
the deployment, and to say what was missing instead. What it did **not** do was
stop: the answer to "there is nothing to swap" turned out to be "there is another
way to deploy", which took six more commits and is the rest of this section.

*Revert evidence:* three checks, one per message in the run's output, so the
narration cannot agree with itself and disagree with the outcome.

### `777586c` — a proxy that forwards nothing must be refused, not used

`proxy_gaps` measured the answer and `proxy_ready` asserted on marker exports.
Nothing consumed the measurement, because a strict rule would have refused the
engine that ships: the 32-bit proxy is missing twelve exports, all WOW64 thunk
entry points.

So the rule had to be written, and the obvious form — a hardcoded set of the
twelve — is the worse answer twice over. It pins today's Windows build, and it
keeps passing if a proxy build loses `mciSendString` while still lacking all
twelve.

The rule is one sentence and needs no list:

> **the proxy must forward every export of `System32\<dll>`, for both architectures**

Stated against the 64-bit DLL because that is the set a game can actually *use*.
Measured: all twelve gaps are in `SysWOW64/winmm.dll` and absent from
`System32/winmm.dll`, which is what makes them thunks rather than missing
forwards, and all 180 native exports are forwarded. A Windows update that adds an
application export is refused; one that adds a thunk is still allowed.

Three answers rather than one, because the empty case is ambiguous and only one of
its meanings is a licence to deploy: `proxy_gaps` (the raw measurement),
`proxy_unforwarded` (the decision), `proxy_unmeasurable` (why it could not be
measured).

*Revert evidence, three mutations run separately so none masks another:* ignoring
which DLL is native → 3 red, including the readiness check that is the point;
`proxy_ready` not consulting coverage → 1 red; a fresh cache key per call → 1 red.

The first version of the cache check **could not fail**: it watched the cache's own
key count, and corrupting a file changes its mtime and size, so a *correct* cache
re-reads rather than serving the stale entry. It asserts the identity of the
returned set now, and says why that is white-box.

### `4f8a4ea` — BGI's deployment name is readable while it is still packed

This repository's history contains a conclusion that a packed binary hides its
imports. That is why `prep` was believed unable to say anything about a packed
title before the unpack, and why the proxy path was scheduled after the unpack.

**It hides its strings** — that is what the bind section is for — **and its import
table reads fine.** `BGI.exe`, SteamStub 3.1, on disk right now: 14 imported DLLs
and 8 `winmm` functions. So the name a proxy would be deployed under is knowable
before the unpack, not after it. That is now a check rather than a claim, because
the wrong version of it is already in this repository's history.

`prep.proxy_target` raises rather than returning nothing when a game imports
neither candidate, and the refusal names both and what the executable actually
imports — `A Date with Death` is the real fixture for it, and needs nothing at
all.

*Revert evidence:* preference order reversed → 2 red; refusal replaced by an empty
string → 5 red, including the real title.

### `1747920` — the loader is ours, and it is source

`vendor/coldloader_proxy` is somebody else's binary. `loader/coldloader.c` is not,
and it is the only engine here whose source can be read, changed and rebuilt.

The file name is the interface: the proxy hardcodes `coldloader.dll` and joins it
against its own directory, so a loader called anything else is never loaded and
fails **silently** — the proxy logs "Failed to load library" nowhere, carries on
forwarding `winmm`, and the game starts behaving as unpatched.

It imports `kernel32` and nothing else, which is the claim `/MT` exists to
support: it runs inside somebody's game on a machine we do not control, where a
missing `vcruntime140.dll` is a game that will not start for a reason that has
nothing to do with the crack. *Revert evidence at the build rather than in the
check:* rebuilt with `/MD`, four checks go red and the DLLs drop from 85 KB to
9.7 KB. Mutating the check would only have proved the check can be edited.

`DllMain` starts one thread and returns — `LoadLibrary` from inside `DllMain` runs
under the loader lock and is the documented way to deadlock a process.

**No registry writes, no watchdog, no overlay, no `TerminateProcess`.** Upstream
sets two HKCU values and spawns a hidden `rundll32` to undo them. Whether those
values are load-bearing is a measurement this repository had not taken, and zaku's
journal restores registry state without a watchdog. This machine's Windows SDK
turned out to have no `advapi32.h` anywhere, which made the choice concrete rather
than theoretical: keeping them would have meant hand-declaring Win32 prototypes in
a DLL injected into somebody's game.

### `c05533c` — the proxy path, and the acceptance test that found two bugs

`goldberg.apply_proxy` deploys beside the executable: the proxy under whichever of
`winmm`/`version` the executable imports, our `coldloader.dll`, and the emulated
`steamclient`. Every write through `safepath`, everything in the shared journal, so
`restore` is the function it always was.

**A `steam_api` DLL in the tree is the swap; none is the proxy. Never both** — two
emulators in one process would both answer the same calls, and the loser is
whichever loaded second.

**The acceptance test passed**, staged to a copy of the real install — 2053 files,
3.65 GiB:

```
unpack SteamStub 3.1 -> re-detect -> proxy as winmm.dll (x86)
coldloader.dll: SteamAppId=658620 read from ...\steam_settings\steam_appid.txt
coldloader.dll: loaded steamclient.dll -- done
process alive after 30s
```

Restore: 2053 files before, 2053 after, **0 added, 0 removed, 0 changed** on size
*and* nanosecond mtime, `BGI.exe` SHA-256 identical.

**Two bugs, neither findable by reading the loader:**

1. The log was UTF-16 with no BOM, so `type` and `Get-Content` rendered it as one
   character per NUL. Now a BOM on creation — UTF-16 rather than UTF-8 because a
   game directory can have a Japanese path in it.

2. `steam_appid.txt` is written by Python, so it is ASCII. The loader read it into
   a `wchar_t` buffer as though it were UTF-16, packing eight bytes into four wide
   characters — so `SteamAppId` was set to four garbage characters. **The log line
   came out looking right**, because the mangled bytes happened to be printable:
   the environment variable was wrong and the log agreed with it. Now parsed as
   bytes, digits accepted, anything else refused.

**C14 and C17 are answered by that run.** The emulated client loaded, the game
stayed up, and **nothing wrote a single registry value**. So the HKCU values are
not load-bearing for this title and the watchdog that undoes them has nothing to
undo — which is why neither was written.

*Revert evidence:* no coverage refusal → 2 red; overwrite instead of backing up →
2 red, including the restore, because the game's own `winmm.dll` could not be put
back; deploy at the game root → 1 red; swap and proxy together → 1 red.

The first pass of the second of those **crashed the suite** rather than failing
it: a check reading a backup with `read_bytes()` raises when the backup is absent,
and a crashed suite reports nothing at all.

### `ad7602c` — the patch without the 3.65 GB

`zaku crack` packages a patched game from the same journal `zaku fix --restore`
reads, so the two cannot disagree about what is ours. Verified on the real title:
**41 files, 1,346,557 bytes**, unzipped over an untouched copy of `BGI.exe`,
reproducing the patched tree byte for byte.

Three bugs, all found by running it:

- **Every journal entry was refused**, because `steam_settings` is recorded as a
  *directory* and the first version required every entry to be a file. It refused
  every patched game it was pointed at.
- **A directory entry means the whole tree.** Seeding gbe_fork's
  `controller/glyphs/`, `fonts/` and `sounds/` is *one* entry covering 34 files.
  The zip was byte-perfect on every file it had and silently missing the overlay
  sounds — the worst shape a packaging bug can take, because it looks complete.
- **The game's own packed executable shipped in the zip.**
  `BGI.exe.steamstub.bak` is in the journal because Steamless *created* it.
  `created` means "we made this file"; it does not mean "this file is part of the
  patch".

Also: every entry was labelled as replacing a file the game had shipped, which
made the manifest a wall of false claims.

*Revert evidence:* inferring the file list from the filesystem instead of reading
the journal → 1 red, naming the game's own data file in the archive.

---

## 2026-10-08

One finding, in six commits, and it was not found by reading the code. It was
found by **running the tool against the second title** — app 4019220,
Dressmaker, a Unity/Mono game using Steamworks.NET — which is exactly what
`PROJECT.md` rule 3 says a synthetic fixture cannot give you. Nine of the twelve
previous findings came from reading; this one came from the tool disagreeing with
a game on disk.

The shape of it is worth more than any single fix. `prep` detects Steamworks by
reading **PE import tables**, and a Mono game P/Invokes `steam_api64.dll` by name
out of `Game_Data/Plugins/x86_64/`. The import is recorded in the managed
assembly's P/Invoke table, which is not a PE import table, so:

```
Dressmaker.exe (x64) imports   GetProcAddress, LoadLibraryExW
zaku scan                    ->  "nothing", exit 0
```

while the install ships Valve's own `steam_api64.dll` — 317,080 bytes, exactly
the size `Steamworks.NET.txt` records, strings naming
`Software\Valve\Steam\ActiveProcess` — and the game logs
`Steam initialized as gse orca` the moment it is swapped.

**A confident wrong answer about a game that cannot start.** The thirteenth
instance of this file's one recurring species. What follows is the six commits
in the order they were made, because the order is the argument: the same blind
spot had to be closed in five different places, and closing four of them still
left the tool saying "nothing needed".

| | |
|---|---|
| `bc104da` | docs: two behaviours the README did not describe, and the second manifest fixture |
| `df013ca` | the appid, which a depot does not always ship |
| `ee87555` | find the Steam API without asking the detector first |
| `8f485fa` | deploy without detection backing it, and say so |
| `97a6b1c` | the journal holds a path, not a bare name |
| `03ea88f` | **an API nothing imports is not "nothing needed"** — detection itself |
| `0e3f6bd` | a restore is not a patch, and the CLI said it was |
| `7c7e621` | docs: four ways into Steamworks, and what 4019220 does to the achievements plan |
| `7efe0c0` | **safepath** — where a write may land, decided rather than hoped |
| `264a80c` | **stop guessing where Steam is** |

### `7efe0c0` — safepath: decide where a write may land

Every write in the patch half went wherever the code writing it happened to be
pointing. `zaku fix` had never been seen to write outside its directory, and that
was luck rather than a property: the check that would have made it a property did
not exist, and **a check every caller has to remember is a check that is forgotten
exactly once.**

Containment is resolved paths, never string prefixes —
`C:\Games\Evil2`.startswith(`C:\Games\Evil`) is true — and `resolve()` also
collapses junctions, so a game folder that is a link elsewhere is judged on where
it really points.

**Two holes closed outright, neither hypothetical.**

`_relative`, which turns a path into a journal entry, returned `path.name` for
anything it could not place. That is the worst available fallback for the thing
that decides what an undo deletes: the entry loses its directory, and a DLL in a
subdirectory becomes an instruction to overwrite something at the game root that
was never in question. It now refuses.

`restore` obeyed the journal unconditionally, so a hand-edited or corrupt journal
naming `../../something` would have been followed. **A journal is data, not an
instruction.**

**And it caught a bug in the commit that added it.** Journal entries are relative
to the game root by design, and the first version resolved them against the
*process working directory*. `zaku fix <game> --restore` asked whether
`C:\zaku\steam_api64.dll` was inside the game and refused all five of its own
files, with a correct message about the wrong input. That is what a boundary is
for: it is true even about the person writing it, and it found that inside one
run rather than one release.

**What it does not cover, stated rather than implied.** The registry is not a
path. A loader writing `HKCU\Software\Valve\Steam\...` is outside every directory
boundary in the world and this check cannot see it.

*Revert evidence.* Containment by string prefix → **12 red**, three of them
asserting a sibling game was left untouched — the writes really did land next
door. `require` stops refusing → **10 red**. The CWD fault kills the suite, so it
is shown by hand: the guard's own expression goes `True → False`.

One thing left unproved on purpose: `fixjournal.write` is checked, but its path
is built from `game_dir` and cannot escape, so no fault reaches it. Defence in
depth with no test, and it says so rather than borrowing a guard from a
neighbour.

### `264a80c` — stop guessing where Steam is

**Steam was installed the whole time.** `C:\Steam`, 39,544-byte
`config.vdf`, 11 real ACFs, running. Three modules searched for it and all three
searched the wrong places: `depotkeys` had eight paths, `entitlement` nine, `acf`
three, and `C:\Steam` was in none of them. A tool with Steam on disk had reported
no Steam for the life of the project, and that false negative was then written
down as a fact in `PROJECT.md` and `CHANGELOG.md` and used to justify building a
reader schema-first.

**The lesson is not "look harder". A search returning nothing is not evidence of
absence**, and this file used it as exactly that.

Gone: all three guess lists. What is left is a flag taking a path. `--entitlement`
now defaults to **`off`** rather than `auto` — `on` *writes a lua into the Steam
directory*, so a guess list was a list of places this tool may act on somebody's
Steam, chosen by guessing. Depot keys are per-account anyway, so consulting one
made behaviour depend on who is logged in where.

`write_stplug_in` and `acf`'s two writers now go through `safepath`, so even the
opt-in writes are bounded by the root the operator named. An opt-in feature that
writes into a directory is exactly what the boundary was built for.

The guard is textual and **scoped**, and explains itself: `_steam_places_in` uses
`tokenize` to skip comments and keep string literals, and fired on *its own
docstring* in the first version — a guard that gets argued with rather than obeyed,
so it was fixed rather than argued with. It deliberately does not cover
`steamcmd.py`/`engines.py`, which locate the **steamcmd tool** and write nothing;
the first version flagged `steamcmd.py` for `/opt/steamcmd`, which is correct
behaviour and a wrong guard, and conflating where the client is with where the
tool is is the same shape as the bug it was written to prevent.

*Revert evidence.* A hardcoded path returns → **2 red**, naming module and path.
`--entitlement` back to `auto` → **1 red**. `acf` guesses again → **2 red**.

zaku_check 533 → 560.

### `03ea88f` — prep: a Steamworks API nothing imports is not "nothing needed"

The one that mattered, and it is the last of the seven because it is the
*reporting* half. `ee87555` made `fix` find and swap the DLL and `8f485fa` made
it deploy without being told to — so the patch worked while `zaku scan`, the
command an operator uses to find out what needs doing, still reported:

    Dressmaker: 2 executable(s), 0 unreadable -- nothing
    Dressmaker.exe (x64); nothing needed

with exit code 0. Fixing what is *done* is not the same as fixing what is
*said*, and only one of them is read.

`prep.scan` walked `*.exe` only and read PE import tables only. That is one of
four ways a game reaches Steamworks:

1. an import in the exe — the one title we had proved
2. an import in a native plugin DLL
3. a managed P/Invoke — Steamworks.NET
4. `LoadLibrary` + `GetProcAddress` by name

`Scan` now carries a second channel. `needs_api` stays per-file imports (proof);
`api_by_name` is a Steamworks DLL in the tree with no import behind it (evidence,
named as such). The verdict becomes **"an api emulator, loaded by name"**, and
the per-executable line says **"imports no Steam API"** instead of "nothing
needed" — because "nothing needed" is a claim about the game, and here it is
false.

The asymmetry is why presence is read at all: the false positive is an inert
emulator that never loads and that `--restore` removes; the false negative was
a game reported as clean.

**The two copies of the walk were the deeper problem.** `goldberg._pruned_steam_api`
and `prep.scan` each had their own idea of which files belong to a game, and the
copy that stopped finding things was the one the operator believed. The walk
moved to `prep.steam_dlls` and both call it. Also: our own `steam_settings/` is
not evidence, without which a patched game re-scans as still needing patching.

*Revert evidence:* six faults, each shown red. `scan()` not gathering the
evidence turns **8** checks red with the symptom `nothing` verbatim; the
steamclient channel **1**; `steam_settings/` counting as evidence **2**; the
name list broadened past the two exact names **3**; the rendering saying
"nothing needed" again **1**; the by-name block not rendered **1**.
prep_check 49 → 61, zaku_check 516 → 530.

**One guard written here was deleted rather than kept.** A `.zaku.bak` check,
which could not fail: a backup ends in `.bak` and never matched the name
allowlist, so it passed under the exact fault it was written for. Replaced with
the invariant that *can* fail — only `steam_api.dll` and `steam_api64.dll` are
collected, not a `steam_api*.dll` glob — which goes red when the list is widened
to include `steam_api96.dll`. A guard that cannot fail is worse than no guard,
and writing one and then deleting it is the cost of finding that out.

### `0e3f6bd` — fix: a restore is not a patch, and the CLI said it was

`zaku fix --restore` that succeeded ended with `Launch it. `zaku fix <dir>
--restore` undoes everything above.` Advice about an event that had already
happened, from the command that had just undone it.

`finish(PATCHED, ...)` means "this worked", and a successful restore is a
success. `cmd_fix` was testing `state == PATCHED` to decide whether the run had
done anything — a different question. The exit code was right throughout; only
the sentence was not.

**What these guards cannot show is stated in the commit.** They drive
`fix.game`, not `cmd_fix`, so they hold whatever the CLI's print condition says,
and reverting that condition leaves all three green. Pinning the rendered
sentence needs a seam `cmd_fix` does not have yet. What the three do earn is the
distinguishing fact — a restore changes nothing, a patch reports what it changed
— which is what the condition reads.

### The five before them

All four `goldberg`/`fix` commits are the same bug in four places, and the order
is the point: each one closed a hole the previous one had exposed, and none of
them was the hole that made `scan` lie.

- **`df013ca`** — a depot does not always ship `steam_appid.txt`. DRAMAtical's
  does, 1481081 is SHA-1-verified against it, and "the depot ships it" was
  written into a comment as though it were a property of the format. Dressmaker's
  does not, so the emulator ran as **appid 0** and achievements, cloud and DLC
  silently did nothing. `fix.Options.appid` is new; `batch` carries `job.appid`
  across with `dataclasses.replace`, because two games in one queue must not
  inherit each other's appid.
- **`ee87555`** — containment and discovery were the same rule, which makes
  detection load-bearing for *discovery*: a blind spot became an unpatchable game
  rather than a loud failure. Replaced by `prep`'s own structural rule, which
  `03ea88f` then reused.
- **`8f485fa`** — the gate on `--api-emulator` was `verdict == "nothing"`, so it
  printed *"Nothing to do. If this game still will not start, the problem is not
  a Steamworks API or SteamStub."* The gate was never load-bearing (the emulated
  DLL is inert until loaded), so it moved from the apply to the claim:
  `Outcome.unverified`, its own field, because a queue or a UI has to tell
  "deployed, nothing established this game wants Steamworks" from "patched,
  detection agreed".
- **`97a6b1c`** — the journal held a bare name; the backup is beside the DLL in
  `Game_Data/Plugins/x86_64/`, so `--restore` reported *"backup
  steam_api64.dll.zaku.bak is missing"* and left the emulator in place. Both
  earlier round-trips had their DLL at the root, where a basename and a path are
  the same string — the same shape as `ee87555`, one layer down.

### Measured on the title, not inferred

The second title now has what the first one had, and the download half's
acceptance test in `PLAN.md` had the wrong file count:

- `zaku scan` names `Dressmaker_Data\Plugins\x86_64\steam_api64.dll`, reports
  "an api emulator, loaded by name", and suggests the flag.
- `zaku fix --api-emulator --appid 4019220` replaces that DLL **in place** and
  leaves Valve's at `steam_api64.dll.zaku.bak`.
- **The game launches**, and its own log says `Steam initialized as gse orca` —
  at appid 4019220 and at appid 0. That line is the emulator's, reached through
  a managed P/Invoke.
- `--restore` leaves **288/288** files SHA-1 matching manifest
  `4927832881993919989`, 1,274,241,991 bytes, with nothing extra.
- **`PLAN.md`'s acceptance test says 578 files; disk holds 524.** 288 come from
  the manifest the package carries, and 236 from the app's own depot, which the
  package has no manifest for. Bytes were always right.

### Also found, not fixed

**`zaku fix` on a folder has no way to know the appid, and cannot.** A bare
folder offers nothing to know it from: Dressmaker ships no `steam_appid.txt`,
there is no `appmanifest_*.acf`, no `appinfo.vdf`, and `probe`'s exe-stem route
returns a guess it marks as one. The existing warning is correct and names both
remedies. `zaku batch --fix` carries it and is verified.

**The library-sweep path can know and does not ask.** Under `--all-under`,
`probe.manifest_for_folder` matches `appmanifest_<appid>.acf` on `installdir`,
which is trustworthy evidence. Left undone deliberately: there is **no real
`.acf` fixture in this repo**, `acf.py` refuses to fabricate one by design, and
writing a synthetic one to test this would be `PROJECT.md` rule 3 a third time.
There is no Steam library on this machine to capture one from.

**The emulator is unobservable from outside.** This build of gbe_fork has no
logging: `configs.main.ini` exposes `achievements_bypass` and
`paginated_achievements_icons` and nothing that reports, and no environment
variable in either DLL turns a log on. There is no dump-the-achievements knob,
which kills the "run the game once and read what it asked for" route. The game's
own `-logFile` is the only window, and it is how the evidence above was got.

---

## 2026-10-07, later

Two findings from running the tool rather than reading it, and they are the
eleventh and twelfth instances of the same species: **a confident wrong answer
where a wrong answer is cheaper than no answer.** Both came from a first
download on a second title, which is exactly what `PROJECT.md` rule 3 says a
synthetic fixture cannot give you. Nine of the previous ten were found by
reading. These two were found by the tool disagreeing with the disk, and it took
a real title to get there.

The eleventh is the more serious of the two, and its direction is worth stating
plainly: **it failed closed, and pointed at the operator's files.**

### `46e3dd5` — provider: a named lua wins, and the reason it was not chosen is said

`zaku get 4019220 --provider C:\Users\Mfree\Downloads\4019220.lua` downloaded
app **1481080**. 4.77 GiB of a different game, into a folder named for the app
that was asked for, because that folder also held `1481080.lua` and sorted first.

`Local.fetch` never looked at the file it was given:

```python
elif source.suffix.lower() == ".lua":
    root = source.parent
    package = _collect(root)
    if package.lua is None:
        package.lua = source
```

`_collect` takes `sorted(root.glob("*.lua"))[0]`, and the named file is used
only when the directory yielded nothing, which is to say never on that branch. A
guess standing in for a choice on the one input the operator had not left open.

**The reason was recorded and read by nobody.** `_collect` already said *"more
than one lua in ...; used 1481080.lua"*. It went into `Package.notes`, which
reaches the operator through `plan.notes` and `--json`, and which nothing on the
plain-text path reads. So the tool knew, at the only moment it mattered, that a
file had been passed over, and said nothing while downloading the wrong game.
That is half the bug, and fixing the selection alone would have left it.

`notes` therefore splits: it stays the inventory, and a new `Package.warnings`
carries the things that went sideways and is said through `log`, the sink both
the terminal and a bound job's log read.

*Revert evidence:* reverting the selection logic alone -- leaving the new field
in, so the guards report rather than crash -- turns **5 checks** red, each
carrying the symptom rather than an absence. The appid is checked rather than the
path because the path can agree by accident. One guard had to be tightened
after first writing: looking for `1481080.lua` anywhere in the warning passes on
the bug, because under the fault the name is present, as the loser, in *"used
1481080.lua"*. Stashing the whole of `provider.py` was tried first and was **not
evidence** -- it removes `warnings` too, so the guards raise `AttributeError`
and the suite dies rather than reporting.

zaku_check 464 -> 472.

### `b278ba2` — cdn: read `filenames_encrypted` instead of guessing it by trial order

The same download, once the right package was used, reported **287 files absent**
on a complete, byte-exact install: 288 files and 1,274,241,991 bytes on disk
against the same 1,274,241,991 the package pins. The tool failed a download that
had succeeded.

`parse_manifest` guessed whether the filenames were ciphertext by trying
plaintext first, on the reasoning that only ~1.5% of depots encrypt filenames.
The plaintext trial does not fail on an encrypted manifest. A base64 blob is
valid UTF-8:

```
_read_payload(filenames_encrypted=False) -> 288 entries
      first path: '+/OEibGPK/JrJXGakF6IRaf5zSoZXVymi4XFW4Eooxek0H...'
_read_payload(filenames_encrypted=True ) -> 288 entries
      first path: 'D3D12'
```

**The two branches share no filename at all**, so "288 entries" was true of the
wrong answer as well as the right one, and nothing downstream could have told
them apart by counting. `D3D12` is a real directory in the install.

The flag was never read. `manifest.read_from_bytes` has decoded it into
`ManifestInfo.filenames_encrypted` all along, and `cdn._manifest_is` already
called that function. The module docstring's rule that `manifest.py` is the
header reader and `cdn.py` the payload reader, and that neither re-implements
the other's half, is what makes asking across the boundary the right fix.

**Why no test caught it.** `verify_depot.py` recorded it as a property of the
format: *"enc is False on every sidecar measured so far, and passing a key that
is not needed costs nothing."* It did cost something, loudly, by way of a branch
that always returns. So `real_4019221.manifest` is committed as a second fixture,
from a package lua.tools generated on 2026-10-07, which also checks the reader
against current output rather than output from when it was written. One real
file is a sample; two with opposite flags is a shape.

**This narrows the two verified round-trips in this file.** Both were plaintext-
filename depots: the flag reads False for 658621 and for 1481081. The round-trips
are real and they are narrower than they looked.

*Revert evidence:* stashing this file turns **4 checks** red, each with the real
symptom rather than an absence: no `D3D12` in the listing, "288 entries" with no
key, a refusal that says `manifest` instead of naming the key, and 288 shared
filenames between the two branches. Verified end to end against the install that
triggered it: 288 files, 288 verified, 1,274,241,991 bytes, exit 0.

manifest_check 37 -> 48.

### Also found, not fixed

**`plan.PLATFORM_TAGS` does not match the names lua.tools writes.** The table
holds SFF's bracketed forms (`[win]`, `[macos]`); a lua.tools package tags its
depots `(windows)`, `(macos)`. So `os_matches` finds neither "ours" nor "theirs"
and returns *"no oslist and no platform tag; kept"* — which is the documented
conservative answer and is **not a bug**. The cost is that `--os windows` fetched
1.22 GiB of macOS content it did not need.

It is left alone deliberately: extending the table changes which files get
downloaded, and a tag that matches too eagerly drops content. That is its own
commit with its own reasoning about the false-negative direction.

---

## 2026-10-07

Nine findings from a read-through, in four commits. The first three share a cause
and the rest do not; that split is the useful part of it.

**There is no `config.vdf` on the machine this project was built on.** Steam is not
installed — `AppData\Local/Steam` holds only `htmlcache` and `local.vdf`, there is no
`config/` directory, and `C:\Games\steamapps` is empty. Session
`ses_ef73f6de3ffeGHQx7Wnw` recorded the consequence at the time: *"No Steam locally,
so let me get the binary KeyValues layout from the authoritative parser (SteamKit2)"*.
The binary KeyValues reader was written schema-first, against a real file never.

> **Both sentences above are wrong, as of 2026-10-08.** Steam *is* installed, at
> `C:\Steam`, with a 39,544-byte `config\config.vdf` and 11 real
> `appmanifest_*.acf`. What was true is narrower and much more interesting: the
> search for one never went looking in a place that existed. `depotkeys` and
> `entitlement` hardcoded `Program Files (x86)\Steam` and `Program Files\Steam`,
> and `C:\Steam` is in neither -- so a tool that had Steam sitting on the disk had
> reported no Steam for the whole life of the project, and the conclusion drawn
> from that ("no Steam locally") was as wrong as the search. Both lists are
> deleted by `264a80c`.
>
> The lesson is not "look harder". It is that **a search that returns nothing is
> not evidence of absence**, and this file used it as exactly that, for a week,
> in a load-bearing place -- which is the same species as every other entry in it.

That is the root cause of `95cdfbd` and `e336b43`, and of one class of bug worth
naming: **a code path that cannot be exercised in the development environment is a
code path whose fixtures get written to agree with the code.** Two of the four
commits below existed only because that happened.

### `95cdfbd` — depotkeys: read Steam's actual lowercase `depots`

`depotkeys.from_config_vdf` compared the depot table's node name to a capitalised
`"Depots"`. Steam writes `depots`. So on a machine with Steam installed, `zaku
luatools` — which resolves through this module — found **no keys at all** and said

    <path> (binary) held no depot keys

which reads as a statement about the account rather than as a failed match. An
account owning nothing and a parser that matched nothing produce the same sentence.

**The tests could not have caught it.** Both `config.vdf` fixtures in `selftest.py`
were spelled `Depots` — matching the comparison rather than the client. Every
assertion passed against a fixture built to agree with the code under test. This is
the lesson already recorded for `keys.py` ("A synthetic fixture would have been built
to pass"), arriving a second time in the sibling module doing the same job, which is
what a worked-around bug does: it survives as long as the workaround is the only
thing anyone reads.

Also: distinguish "a depot table with nothing usable in it" from "no depot table at
all". Collapsing the two is exactly what let the casing bug present as an empty
account.

*Revert evidence:* reverting the comparison turns **6 checks** red and reproduces
the real symptom verbatim. The new capitalised-spelling check stays green under that
revert, which is what it is for. selftest 474 → 477.

### `e336b43` — plan: let `--config-vdf` reach the plan, and stop discarding the reason

Two bugs, one cause: the plan under-reports what it can resolve, then throws away the
explanation.

`plan.build_plan` had no `config_vdf` parameter and hardcoded `config_vdf=""`, and
`fetch.build` forwarded `use_config_vdf` but not the path — so the operator's named
file was consulted only by the *second* resolution in `run_one`. **`--dry-run` was
therefore not a rehearsal**: it planned from the default search while the real run
used the named file, so it could report depots as blocked for want of a key the run
then went and found. It failed in the direction that matters — the rehearsal said
*no*, the run said *yes*.

And this line, which ran on every single invocation:

    plan.notes.extend(resolution.config_vdf_error.split("; ")[:0] or [])

`[:0]` is `[]`, and `[] or []` is `[]`. `keys.py` sets `config_vdf_error` whenever no
`config.vdf` is found — on a box with no Steam that is *every* run — and that message
is what carries the hint to pass `--config-vdf`. So the tool was silently discarding
the advice to use the very flag that, per the paragraph above, did not work here
anyway.

*Revert evidence:* `config_vdf=""` turns **2 checks** red (the guard reports
`missing`, the real symptom); restoring the `[:0]` line on its own turns exactly
**1** red with `notes == []`. Each guard pins its own fix. zaku_check 437 → 440.

### `aa33fb3` — fetch: a stopped run reports 130, which it never did before

`STOPPED = 130` was defined, documented in the module docstring and in the README's
exit-code table, and **returned by nothing**. A stop was recorded only as
`"; stopped"` appended to `Outcome.note` — prose no summariser can read. Ctrl-C
during a download reported `3`, *nothing was fetchable*, for a run that had fetched
gigabytes.

A stop is neither a failure nor a success and the difference is the one that matters:
in a batch, "re-run these" versus "these are done"; for one run, "press Ctrl-C again"
versus "re-verify 3 GB you already have". So it is a field now, set in both places a
stop lands — between depots, and inside one, where DepotDownloaderMod reports a
cancelled child as `ok: False` and a Ctrl-C was reaching `depots_failed` looking
exactly like a corrupt depot. A genuine failure still outranks a stop.

**And the guard that should have caught it could not.** `zaku_check.py` asserted that
five *constants* were distinct. That stayed green for the whole life of the suite
while the behaviour was absent. It is kept — it is cheap and true — and eight
behavioural checks now sit beside it.

Found while writing them: `summarise` never looked at `depots_failed` at all, only at
`o.error`. `run_one` always sets `error`, so the path was unreachable from the CLI —
but `summarise` *reads* `Outcome`s rather than producing them, and this contract
exists so a UI can build one and call it. Such a caller would have been told `3`,
nothing was fetchable, about a run that fetched something and lost it.

*Revert evidence:* disabling the branch turns **3 checks** red and leaves "exit codes
are distinct" green — which is the argument for adding them. zaku_check 440 → 448.

### `c20697c` — five small fixes, and the README claims they falsified

Each found by reading rather than by a failing check, which is why none had a guard.

- **`--connections` did nothing.** Parsed, stored in `Options.connections`, never
  forwarded. The operator set a number and watched the default speed with no way to
  tell. It and `--max-threads` are one knob — both reach `-max-downloads` — so
  `fetch.thread_limit` resolves them, `--max-threads` wins, and the run says which it
  used, on the plan so a dry run shows it. Making that possible needed `0` to mean
  "not asked"; `env_connections()` returned `DEFAULT_CONNECTIONS`, which made "asked
  for 4" and "nobody asked" the same value.
- **`steamless_unpack.restore` hardcoded `"\\"`.** Correct on Windows; on a POSIX host
  `steam_settings/configs.app.ini` became a filename containing a backslash, never
  existed, and was swallowed by `if not path.exists(): continue`. `goldberg.restore`
  already used `os.sep`. **This is the one guard that cannot be shown red on Windows** —
  the bug is POSIX-only — so it asserts the invariant and the check says so rather
  than dressing it up as a demonstrated failure.
- **The unpack success message always said "clean."** It read
  `after.verdict if hasattr(after, 'verdict') else 'clean'`; `after` is an
  `ExeReport` and `verdict` is a `Scan` attribute, so the guard always took the else.
- **A dead guard in `_chain_fix`.** `job.state == jobs_mod.FAILED` can never be true —
  `JobManager._run` sets RUNNING before calling `work()`. It read like protection that
  was not there.
- **`Plan.refused` was documented as populated and never assigned**, serialised into
  every `--json` plan. A plan is built before anything is requested; an empty string
  under a key named `refused` reads as "nothing was refused" rather than "nothing has
  been asked yet".

*Revert evidence:* the three `--connections` pieces turn **5 checks** red together;
re-adding `refused` to `to_dict` turns **1** red. zaku_check 448 → 458.

### `d1800ef` — fetch: a local provider that yields no package refuses, not crashes

The tenth finding, and the only one that came from *running* the tool rather than
reading it — the smoke test after the four commits above is what turned it up.

`fetch_package` had two paths. The network one checked `package is None` and raised
a sentence naming the provider. The local one returned
`provider.Local(spec).fetch(appid)` **unguarded**, carrying a `# type: ignore` that
said so. A `--provider` pointing at something unusable was therefore dereferenced:

    AttributeError: 'NoneType' object has no attribute 'parsed'
      at plan.py, in build_plan
        lua = package.parsed()

A traceback, raised four frames below a function whose whole purpose is to say which
file it wanted and the three places it looked, in a module that deliberately uses
`SystemExit` as the channel for anything the operator should read.

`Local.fetch` returns `None` from five branches and logs the specific reason in each
— "does not exist", "is not a lua, a manifest or a zip", a bad zip, a traversal, a
manifest whose name will not parse. The operator already had the reason on screen.
What was missing was anything acting on it.

The easiest way in is a `.manifest` renamed in transit: `real_658621.manifest` does
not parse as `<depot>_<manifest>.manifest`, so it is "not a lua, a manifest or a zip"
— and that is the fixture `manifest_check.py` itself uses.

*Guards, three:* a refusal rather than a crash, naming both the path and the appid,
and a control that a good provider still returns a package. Pointed at the **file**,
not the directory holding it — a directory always yields a package, so `Local.fetch`
never returns `None` for one and the guards would have passed with the fix reverted
while testing nothing. The `95cdfbd` trap again, one level up.

**And `_raises_text` was catching `Exception`, not `BaseException`** — so it returned
`""` for every `SystemExit` this repo raises on purpose, and the guards failed
against working code. A helper whose job is checking that a refusal is *named* was
blind to the mechanism this codebase refuses with.

*Revert evidence:* removing the guard turns exactly **2 checks** red.

zaku_check 458 → 461.

### `9442306` — docs: make the Environment table true, and the guard that keeps it true

The Environment table named `ZC_CONNECTIONS` and `ZC_REAL_CONNECTIONS`. **Neither
is read by anything.** The variable `--connections` actually consults is
`ZY_CONNECTIONS`, undocumented — along with six others: `ZY_KEYDB`, `ZY_LIBRARY`,
`ZY_STEAM_ROOT`, `ZC_STEAM_CONFIG_VDF`, `ZC_DDM_TOOLS`, `ZC_STEAM_GUARD_CODE`.

A flag that silently does nothing and a variable nothing reads look identical from
outside: both are a setting that does not take effect. This session found both in the
same subsystem — and an earlier commit in it carried `ZC_CONNECTIONS` forward into a
rewritten README row, making a wrong entry more confidently worded rather than less.

The table gained a statement of what each prefix means. There was none, and its
absence is why two names drifted apart without anyone noticing they belonged to
different families.

**The prose was also wrong in kind, not just naming.** It described those two
variables as halves of one mechanism — "run one thing and they are the same". They
are not: `parallel`'s budget is real but only ever set programmatically, through
`set_budget`, while the per-download number reaches DepotDownloaderMod's
`-max-downloads` and never touches it.

**`prep.py` promised an exit code it never returned.** The docstring said "2 when it
cannot tell"; `main` returns 0 or 1 and always did. The condition is real — the
`unreadable` count, files that would not parse as PE — but a two-code script cannot
express it without lying in the direction that matters, since the whole point of the
count is that an unreadable file is not a clean result. Now points at `zaku scan`,
where `cmd_scan` returns 2 for exactly that.

*Corrected while writing it:* a first draft said `zaku scan` returns 2 for "an
unreadable path in a `--list`". It does not — `unreadable` sums over the scanned
directories' unparseable executables, and a bad `--list` raises `SystemExit`. Read
`cmd_scan` before settling the wording rather than after.

**Guard added**, three checks: every variable the source reads appears in `README.md`;
the table's *rows* list no variable nothing reads; the test scaffolding stays out.
The second is scoped to rows rather than the section because this entry's own prose
names both offenders on purpose — the first attempt checked the whole section and
failed on exactly that.

*Revert evidence, both directions:* renaming the variable the code reads turns **2**
red and the guard names it with its location; adding a row for a variable nothing
reads turns **1** red.

zaku_check 461 → 464. No behaviour change.

---

## 2026-10-06

### `eb92cad` — zaku prep: detect SteamStub from the decoded header, not the pattern

**What changed.** `prep.py` decides SteamStub presence from the **decoded header
magic** (`0xC0DEC0DE` for 3.0, `0xC0DEC0DF` for 3.1), not from a byte pattern.

**Why.** The v3.x signature starts `E8 00 00 00 00` — `call $+5`, the get-EIP
idiom every position-independent prologue emits. `BGI.exe` has that exact 30-byte
sequence at `.bind+0x310`, **inside 129,680 bytes of the BGI engine's own packed
asset data**. The pattern alone had called it SteamStub 3.0. The pattern now only
*selects a candidate*; the header must validate.

**Wrong answer this replaced.** An earlier conclusion in this repo's history was
that `BGI.exe` carried no Steam references at all — no `steam_api` import, and no
`steam`/`appid`/`valve` string in ASCII or UTF-16 — and therefore that its launch
failure had nothing to do with Steam. **The string scan was the reason.** A
SteamStub resolves everything at runtime through `GetProcAddress`, so a static
scan finds nothing in *any* SteamStub binary. Structural detection is the only
kind that works.

### `e3f498b` — zaku fix: answer the Steamworks API with gbe_fork

The api-emulator half, built against DRAMAtical Murder.

**Two things that would have bitten, and would have looked fine:**

1. **The vendored `steam_settings/` is a trap.** It is gbe_fork's *example*
   directory, not a neutral starting point. It ships `steam_appid.txt` = **`1337`**,
   a **69 KB `achievements.json` belonging to *The Dishwasher***, and a
   `configs.app.ini` declaring DLCs `1234=DLCNAME` and `56789=...` and pointing
   cloud saves at `publisher_name/some_game`. Copying it wholesale gives a crack
   that looks right and behaves wrongly — and a wrong `steam_appid.txt` under
   `steam_settings/` **outranks** the one at the game root, so the game reports
   itself as app 1337 and every appid-dependent call breaks while nothing else
   looks wrong. Fixed by seeding an explicit **allowlist** (`configs.main.ini`
   plus the `controller`/`sounds`/`fonts` asset dirs) and writing
   `configs.app.ini` ourselves.

2. **SFF's `restore()` would have corrupted this game.** It deletes
   `steam_appid.txt` as part of undoing a crack — but **depot `1481081` ships its
   own `steam_appid.txt`** (7 bytes, SHA-1 verified in the manifest). Undoing would
   leave the game one file short of what the manifest describes. Replaced with a
   **journal** of exactly what was touched, so a file we never mentioned cannot be
   touched by an undo.

**How the reference build was validated.** SHA-1 against manifest
`4643713096940209872` for all 16 depot files: **15 identical, 1 differing**
(`steam_appid.txt`, 8 bytes vs 7 — a trailing newline), plus 4 files the patch
added (`SOVEREIGN.dll`, `SOVEREIGN.ini`, `winmm.dll`, `achievements/`). So the
reference crack **replaced nothing** — it leaves Valve's `steam_api.dll` in place
and proxies above it via `winmm.dll` → `SOVEREIGN.dll`. Goldberg does the
opposite. Consequence: **the reference cannot validate our approach by
comparison**; only "it launches and makes API calls" counts.

**Mistake made and corrected.** The first comparison reported *all 16 files
differing* — which was wrong. Same size, different hash across every file including
`Manual.pdf` and the `.npk` blobs is the signature of an **encrypted** depot (AES
is length-preserving), and the manifest `sha` covers the ciphertext. Worse, the
hashing itself was wrong: I hashed with SHA-256 and compared against a **SHA-1**
manifest. And later, an ad-hoc verifier built on `read_bytes()` gave a
non-deterministic result on a 4 GB file; the fix was to stop writing my own
verifier and use `cdn.tally`, which hashes in chunks and is already tested.

**Compatibility verified properly.** The executable imports **8** functions from
`steam_api.dll` (it resolves every interface through `SteamInternal_CreateInterface`
at runtime and imports nothing else). All 8 are exported by both vendored gbe_fork
builds — 1,265 names each. Two names gbe_fork lacks
(`SteamAPI_ISteamController_ShowAnalogActionOrigins`, `...ShowDigitalActionOrigins`)
are never reached. The first export-table parse here was written with **ten
skipped fields instead of eight** and returned nothing without raising; see
`432740e`, where it became a tested method.

### `c341445` — zaku fix: unpack Valve's SteamStub with the vendored Steamless

**Three findings, each of which had quietly broken the thing it concerned:**

1. **Steamless writes `{filename}.unpacked.exe`** — `BGI.exe` becomes
   `BGI.exe.unpacked.exe`, extension included. The natural spelling,
   `{stem}.unpacked.exe`, never appears. **This is invisible when wrong**: the
   unpack succeeds, the expected file is absent, and the caller concludes
   Steamless failed. The tool this was ported from makes exactly this mistake, so
   its unpack step reports failure for every title regardless of what Steamless
   did. Settled by running the binary on a scratch copy — the string table was no
   help, and the first guess from it was wrong in the other direction.

2. **`prep.py game.exe` reported `0 executable(s), no executables`** for a binary
   that *was* SteamStub-packed, because `scan()` returned an empty result for
   anything that was not a directory. Exit code was non-zero, but the text is a
   confident wrong answer — the one thing this module exists to avoid saying.

3. **`--restore` was unreachable.** `cmd_fix` returned early on "nothing to do"
   *before* the restore branch — and a successfully-fixed game is exactly the state
   where detection says nothing is needed. So restore could never run on the only
   case it exists for.

**Also found: the shared journal needed per-file backups.** My first cut stored one
suffix; `goldberg` writes `.zaku.bak` and the unpacker writes `.steamstub.bak`, so
restore looked for the wrong file and could not undo the unpack. Each replaced
file is now paired with the name of its own backup; an unpaired name from an older
journal resolves by probing the disk rather than guessing.

**Verified.** On a staged 3.65 GiB copy of the 658620 install: SteamStub 3.1 →
clean, no `.bind`, no `steam_api` import, and after `--restore` the directory was
byte-identical to the untouched original. The 5 missing `.arc` files and the
patched `data01000.arc` in that install are **pre-existing** — confirmed by
running the same audit on the original.

**And the payoff was proved to the user:** the unpacked BGI launches with Steam
**not running**. It previously could not. The install's `.text` is encrypted —
**entropy 7.9998** against 6.5967 for the unpacked binary, same 921,600 bytes — so
"it opens from Steam" was always the DRM *working*, not its absence.

### `0947161` — prep: stop calling a steamclient game clean

A game linking `steamclient.dll` directly needs something answering the API just as
much as one linking `steam_api.dll`; there is simply no shipped DLL to swap.

**The bug:** `needs_nothing` did not look at `steamclient` at all, so such a game
was reported **"nothing needed"** — a wrong answer, with an exit code, about a
game that will not start. Reverting the fix produces the whole thing on one line:

```
imports steamclient64.dll, which needs the emulated client rather than an API
DLL swap; nothing needed
```

`goldberg.apply` also no longer answers with *"no steam_api DLLs found, so there is
no Steamworks API here to answer"* — true, and read as "nothing to do here".

**Scope deliberately limited to detection.** 0 of the 41 executables in a real
library import `steamclient`, so writing the ~150-line apply mode would be work in
the other direction. The DLLs sit unused in `vendor/gbe_fork/` and the README says
so, so it does not read as an oversight.

### `0980bf4` — fix.py: the patch half as a function

`zaku fix` did its work inline in a `cmd_*` function, so only argparse could call
it. It moved into `fix.py`, deliberately mirroring `fetch.py`:

```
fetch.Options / fetch.Outcome      fix.Options / fix.Outcome
fetch.run_one(appid, options)      fix.game(dir, options)
fetch.run(appids, options)         fix.many(dirs, options)
fetch.summarise(outcomes)          fix.summarise(outcomes)
```

**Real bug found by a check, not by reading:** a directory with no readable
executable fell through to `finish(PATCHED, ...)` carrying the detail *"nothing to
do"* — claiming a patch that never happened. In a queue that is how a mistyped path
hides itself. Three checks pin it.

### `9673338` — zaku scan

Detection was only reachable as `python prep.py`, a script with its own argument
parsing and its own exit codes. Now a subcommand, and it gains the one thing the
script never had: a next step.

`scan` and `fix` read the same `plan_for` / `suggested_command` helpers, so the
command `scan` prints cannot describe a different job from the one `fix` runs. A
game needing something this tool cannot deploy gets **no** suggested command,
because printing an invocation that would refuse is an instruction that cannot be
followed.

### `1361d9b` — gamedirs: fix and scan several games at once

The concurrency already existed: `jobs.JobManager` is a thread pool and
`batch.Display` renders a live table from any `Job` — **neither mentions an app id
anywhere**, so both transferred as they are.

**Two of the three guards were broken on first writing, and both failed
silently:**

- The containment test asked whether the **parent** started with the child, which
  never matches. So an inner game's directory went straight through to be written
  by two jobs. Reversing the comparison fails two checks.
- `under()` used `rglob`, which walks the whole tree before anything can prune it
  — contradicting its own docstring. It now claims a directory only if it holds a
  `.exe` **directly**, and does not descend into anything it has claimed.

**Found by running it:** a patched game still reports `an api emulator`, and always
will — detection answers *"what does this game import"*, never *"what has been done
to it"*, and the import table is not what changes. `scan` now reports whether a
journal is present, which is the only record of the difference. Without that, a
queue over a library would keep claiming to fix games it has already fixed.

### `faf21ec` — batch --fix: download a game and patch it in one job

The hook already existed: `_work_depots` records the destination at
`job.payload["dest"]`.

**The design decision:** the two halves of a job are counted **separately**. A
download that succeeded and a patch that failed is a real, common outcome, and one
field cannot hold it honestly — `state = failed` tells the operator their download
is gone; `state = done` tells them the game works. So `state` stays the download's
answer and `fix_state` is the patch's:

```
3 ok, 0 failed, 0 stopped, 3 total
1 patched, 1 not patched, of 3 total
         2  a steamclient emulator  needs an emulated steamclient
```

**A patch failure can never cost a download.** It runs after the download finishes,
never before and never instead of it; a patch that fails *or raises* is recorded
while the line still reads as a successful download with "; patching did not
finish" after it. A failed download is never patched — checked by counting calls
to a stub.

### `432740e` — the engines prove themselves, and PeFile gains exports()

**Presence is not readiness.** `Steamless.CLI.exe` is a .NET Framework 4.5.2
executable: on a host without the runtime it is a file that exists and cannot
start, and `is_file()` says ok. So it is run with `--help` and the **banner** is
checked — the banner, not the exit code, because `--help` exits 1 on success and 1
on failure, which is exactly the code that cannot be read as an answer.

`gbe_ready` asks the DLLs to **prove they export `SteamAPI_Init`** rather than
merely to be there. A DLL of the right name and the wrong content is the failure
an existence check cannot see.

**`prep.PeFile.exports()`** answers a question this repo had settled by hand and
got wrong. The export directory has ten fields before the name array; skipping
eight parses without raising and returns nothing at all — which is why the gbe_fork
compatibility question went unanswered for a while. It now reads the export
**table** (a `SteamAPI_Init` string in a resource is not an answer to "is this
exported") and returns `[]` for a malformed directory rather than raising, because
the caller reads that as "does not export SteamAPI_Init" and refuses the DLL — the
same conclusion as a traceback, delivered as a sentence.

### `2b96112` — README: `--all-under` finds directories, not games

Over a real library it reports 12 directories, **11 of them vcredist folders**.
They all come back `nothing needed` so it is harmless, but no attempt is made to
guess which of those is a real install — a wrong guess that skips a genuine game
would be worse than one extra folder in the list.

---

## Open items

| | |
|---|---|
| **Achievements** | **Not ready to build, and `PLAN.md` §1 is wrong.** On 4019220 not one of the 32 names is in the game exe — a Unity/Mono title keeps them in `Dressmaker_Data\Managed\Assembly-CSharp.dll` and `resources.assets` — and not one matches `ACH_\d+`. So the feature as specified would return zero for this title and report success. The 32 names, display names, descriptions and `hidden` flags are in `SOVEREIGN.ini` at `C:\Users\Mfree\Downloads\Dressmaker\Dressmaker` as ground truth. Needs a design decision before code. |
| **Appid from a library** | `zaku fix --all-under` could resolve an appid from `appmanifest_<appid>.acf` and does not. Blocked on a real `.acf` fixture; `acf.py` refuses to fabricate one and there is no Steam library here to capture one from. |
| **A rendering guard for `cmd_fix`** | The three restore guards drive `fix.game`, not the CLI's print condition, so they cannot catch a revert of it. Needs an output-capture seam. |
| **ColdClient apply** | Detection only. Build when a title to test it against exists. |
| **DLC** | `[app::dlcs]` written but **never executed** — DRAMAtical has no DLC. |
| **UI** | Library contract is in place. `fix.many` does not yet expose `Job` objects for live progress or take a `cancel` callable — probably the first thing to change. |
| **Linux** | Goldberg path is portable. Steamless is Windows-only and says so. |
| **Generality** | The Goldberg path is now proven on **two** titles, and the second one found a blind spot that four earlier commits had to be written to close. That is the shape to expect from the next one. |