# PROJECT.md — what this is, and how to pick it up

> Read this first. Then `PLAN.md` (what to do next) and `CHANGELOG.md` (what
> happened and why). `README.md` is the reference; this file is the map.

---

## 60-second version

**`zaku`** is a command-line tool that downloads a Steam game's depot contents
from a LuaTools package and makes it run without Steam. Two halves:

1. **Download** — app id or game name in, verified files on disk out.
2. **Patch** — detect what a downloaded game needs to start without Steam, and
   deploy it: answer the Steamworks API with **gbe_fork** (Goldberg) by swapping
   `steam_api*.dll`, or — for a game that ships none — load the emulated client in
   through a **coldloader proxy**; and/or remove Valve's **SteamStub** packing with
   **Steamless**.
3. **Package** — `zaku crack` writes the patch as a zip, so it is shareable
   without the 3.65 GB it applies to.
4. **Per-game fixes** — `zaku fixes` lists what lua.tools publishes for a title and
   `zaku fixapply` drops one in, *after* the patch. The catalogue half works as a
   guest; only the download needs a token.

5. **Upload** — `zaku upload` streams a packed archive to FileDitch, 0807,
   DropDrive, VikingFile, FilesYard or Origrid, one host's failure failing only
   that host; where a host answers one URL per part the parts go several at a
   time (`--parallel`); `--status` asks `matchaup.my` what it last saw for each,
   so a host that refuses *this* machine is not read as a host that is down.

All of them are driven by the same `Options` → `Outcome` contract, so the
pipeline is callable as a library, and two front ends ship: a browser page and a
terminal.

Everything works. All three of the first have been run against real games end to
end, and every change restores byte-identically. The patch side has two
deployments and picks between them: swap `steam_api*.dll` where one exists, load
the emulated client in through the proxy where none does, never both. The fixes
half has been verified against a **real prior apply by another implementation** —
app 2161700, 16 files, every one hashed on both sides.

---

## Layout

```
spacebunny/
├── AGENTS.md          operating spec for the assistant
├── README.md          pointer, because these docs used to live out here
├── map1.txt           (pre-existing, unrelated)
├── tut.txt            (pre-existing, unrelated)
└── zaku/              the tool, and these three docs. 54 flat Python modules, one git repo
    ├── PROJECT.md     this file — orientation
    ├── PLAN.md        what is done, what is next
    ├── CHANGELOG.md   per-commit record, including the bugs found
    ├── DESIGN.md      the browser interface, decided before it was built
    ├── README.md      1000+ lines of reference. The real documentation.
    ├── convos.py      read previous opencode conversations out of its SQLite db
    ├── zakuro_cli.py  the CLI; 27 subcommands, no logic of its own
    ├── zaku_webapp.py the browser front end; stdlib-only, drives the CLI
    ├── zaku_tui.py    the terminal front end; the same server, ANSI only
    ├── autopatch.py   the small patcher: swap, settings, and a whole-ness check
    ├── zakurotool.py  the `zakuro-tool` deployment backend, and the repair after it
    ├── rune.py        the vendored RUNE payload: pinned, hashed, never fetched
    ├── steamstub_proxy.py SteamStub removal by proxy; the executable is not rewritten
    ├── authtime.py    a PE signing date, for the interface-file age gate
    ├── static/        one self-contained index.html. No CDN, no build step
    ├── zaku-ui.cmd    app-mode launcher: same page, same backend, one code path
    ├── gamefixes.py   the lua.tools fix catalogue, guest-safe
    ├── fixrecord.py   what a fix wrote to a game, and whether it is still there
    ├── fixapply.py    drop a fix's files in, contained and recorded
    ├── fixauth.py     the credential store for the fix sources; never prints a value
    ├── ryuufixes.py   Ryuu's per-game fixes, from its public JSON catalogue
    ├── linkfixes.py   HVAuto and CrakFiles: build-keyed link catalogues, the
    │                  backup fix sources. HVAuto is readable, not fetchable
    ├── fixes_check.py the checks for those six
    ├── _redability.py reverts each fix in turn to prove its check can go red
    ├── zaku_scratch.py one temporary directory per run, removed at the end
    ├── loader/        coldloader.c + build.py — our one engine, built from source
    ├── vendor/        steamless/ + gbe_fork/ + rune/ + coldloader_proxy/ + loader/, committed
    └── *.py           every module; see `README.md` § Layout
```

There is no package structure. `zaku` is deliberately **flat** — every module is
imported as a sibling (`import prep`, `import goldberg`). Follow that; do not
introduce `fix_game/`-style subpackages.

`PROJECT.md`, `PLAN.md` and `CHANGELOG.md` were at the workspace root until
2026-10-08, on the grounds that a new agent finds them before it finds the
repository. That reasoning was right and it cost a day: a bad PowerShell edit
replaced every capital `S` in `PLAN.md` with a lowercase `t`, every capital `T`
in `CHANGELOG.md` with an `e`, round-tripped both through cp1252 and added a BOM
to all three — and with nothing tracking them, there was no `git checkout` for
it. The text was recoverable only because opencode keeps the previous session's
reads in its own database. They are in the repository now, discoverability is
answered by the `README.md` beside them, and `zaku_check` fails if a copy turns
up outside it again.

---

## The commands that matter

```bash
cd zaku

zaku scan "<game dir>"                       # what does this need? writes nothing
zaku scan --all-under "C:\Games"            # the whole library, read-only
zaku fix "<game dir>" --api-emulator         # answer the Steamworks API
zaku fix "<game dir>" --appid 4019220        # ...and tell it which app
zaku fix "<game dir>" --no-steamless         # leave SteamStub packing alone
zaku fix "<dir>" "<dir>"                     # several, queued (default 2 at once)
zaku fix --list games.txt
zaku fix --all-under "C:\Games"
zaku fix "<game dir>" --restore              # undo, exactly
zaku fix "<game dir>" --dry-run              # say what it would do

zaku autopatch "<game dir>" --appid 410890    # the small one: swap, settings, verify
zaku autopatch "<dir>" "<dir>" --dry-run      # rehearse, write nothing
zaku autopatch "<game dir>" --restore        # undo, from the journal
zaku autopatch "<game dir>" --patcher zakuro-tool   # delegate the deploy, then repair it
zaku autopatch "<game dir>" --to-zip crack.zip   # a crack for a game you may not write to

zaku web                                     # the same thing, in a browser
zaku web --port 0 --token "$ZAKU_TOKEN"      # any free port, with a token

zaku crack "<game dir>"                      # the patch as a 1.3 MB zip
zaku archive "<game dir>"                    # the whole patched folder, packed
zaku archive "<dir>" --add notes.txt --tag "[MINE]"  # carry extras in, rename the tag
zaku upload "game.7z"                        # send it to the public hosts
zaku upload --hosts                          # the six that take a file
zaku upload --status                         # is each one up? matchaup.my says

zaku fixes <appid>                            # what fixes exist. Guest-safe
zaku fixes "<game dir>" --applied             # what is applied here. No network
zaku fixapply "<game dir>" --from fix.zip     # drop one in. One-way, recorded
zaku auth status                              # is a credential stored? never prints it
zaku auth ryuu --cookie <value>               # store a Ryuu login cookie, once
zaku auth luatools --code ABC123              # store a lua.tools session; renews itself
zaku fixes <appid> --ryuu --out DIR           # ask Ryuu's catalogue, fetch its fix
zaku fixes 3768760 --fetch                    # build + fix straight from lua.tools

zaku luatools <appid>.lua --out <root>       # download a package
zaku get <appid> --provider <pkg> --out <root>   # download and verify
zaku getraw --app-id <A> --depot <D:M>       # download two numbers, no lua
zaku auto <appid or name> --api-emulator --game-fixes  # download, patch, fix
zaku batch <list> --fix --game-fixes         # the manifest path, one queue

python zaku_check.py                         # 2179
python prep_check.py                         # 58
python selftest.py                           # 482
python textual_check.py                      #  33, the terminal front end (needs textual)
python manifest_check.py                     # 48
python _redability.py                        # 368 mutations, a child process each
python _redability.py --jobs 8               # ...or eight at once, over copies of the tree
python _redability.py --only "fetch:"        # ...or one area, which is what a commit needs
```

The driver's baseline and every mutation child run with **no network**: a
non-loopback request is refused immediately and counted in the `offline:` line,
because the live store and catalogue calls it used to make (67 of them, each with
a 20-second timeout) are what made a slow network look like a hung sweep.
Baseline **1375 checks, 0 failed, ~55 s** (read off a 2026-11-15 run); a full run
is **about 5.6 hours serially** (368 × ~55 s) and **72 minutes at `--jobs 8`**
(measured 2026-11-14), so it is a background job; `--only` is what a commit needs
and `--jobs` is what a full pass uses.

Exit codes: `0` fine, `1` something needed, `2` a depot/queue failed,
`4` a depot has a manifest but no usable key, `130` stopped.

---

## How to test your change

```bash
cd zaku
python zaku_check.py && python prep_check.py && python selftest.py && python zaku_scratch.py
```

**2694 distinct checks, 2742 with `manifest_check` added** - no
Steam login, no child process against a real download. Run them after every commit.

The last command is the residue sweep, and it is a check rather than a tidy-up
because a clean `ls` was read as a clean directory: `python zaku_scratch.py`
prints any entry in `%TEMP%` whose name starts with one of the prefixes
`zaku_scratch.RESIDUE_PREFIXES` names and which belongs to no open run, then exits
`1` if there is one. Running it last means it sees what those three suites left
behind; it reads nothing of the repository. **`0 leftovers`, exit 0** is what a
clean machine prints, and the suites leave nothing behind as of 2026-11-15: until
then `textual_check` created a `zaku-textual-` and a `zaku-tui-lib-` on every run
and removed neither, so the sweep failed after a suite that had passed. A
`%TEMP%` that predates that still holds what those runs left -- 196 entries on
the machine this was measured on -- and the sweep will name them without that
being a fault in this checkout.

> Updated 2026-11-15. All four suites re-run green: `zaku_check` **2179**,
> `selftest` **482**, `textual_check` **33**, `manifest_check` **48** -- **2694**,
> **2742** with it; mutations **368**, all red at 2026-11-14 (`--jobs 8`, 72 min).
> The note below is the 2026-11-03 reading, kept because it says where the growth
> came from.
>
> Updated 2026-11-03. `zaku_check` **2093** (2093 passed, no environment
> failures, and `prep_check`'s 58 are inside it), `selftest` **482**,
> `textual_check` **32** (needs `textual` installed),
> `manifest_check` **48** -- **2607**, **2655** with it; mutations **354**, up from
> 319. The 232 `zaku_check` gained are the terminal front end's and the uploader's;
> before them the twenty-two were
> the fix panel's, in `_webapp_checks` -- `/api/fixes` over a socket, the `fixapply`
> job the page starts, the page's own markers, and the four stores behind
> `/api/credential` with the providers that read them; before them the 41
> `fixes_check._link_checks` for the HVAuto and CrakFiles catalogues; before them
> the sweep checks in the scratch section (the prefix list and the `prep-check-`
> detection that the old `zaku*` glob missed); before them the
> fixture-sibling guard; before it the whole recorded Ryuu
> catalogue (512 games, 520 fixes) from `real_ryuu_catalogue.json`; the fifteen
> before that are
> the `osarch`/`config.language`/low-id checks in `_platform_checks`; before them
> the seven `oslist`/`buildid` homes in `pics_check` and eleven
> `_watchdog_checks`; `_redability` carries **315** labels, ten for the link
> catalogues and four for the panel. The 2300 this line
> carried counted `prep_check` twice.

> Corrected on 2026-10-23. `zaku_check` is **1638** (1638 passed, **no**
> environment failures), `prep_check` **58**, `selftest` **482**,
> `manifest_check` **48** -- read off this session's runs. **2178** across the
> three, **2226** with `manifest_check`. The 25 checks added that morning are the
> offline `_keypool_checks` for ManifestHub corroboration; the Ryuu JSON switch
> later the same day took `fixes_check` from 149 to 146 (25 page-parser checks
> became 22 catalogue checks), and the Ryuu API-key work added 18 more, so
> `zaku_check` calls **164** of `fixes_check`'s checks and the suite records 892
> when run on its own. `_redability` now carries **278** mutation labels.
>
> Corrected on 2026-10-22, twice. `zaku_check` is **1598** (1598 pass, and **no**
> environment failures), `prep_check` **58**, `selftest` **482**,
> `manifest_check` **48** -- read off this session's runs. **2138** across the
> three, **2186** with `manifest_check`.
>
> The fifteen service-dependent `fetch`/`login` failures went first: they called
> lua.tools for the fix they act on, got a guest `404` for a title whose fix
> needs a credential, and now read a recorded body
> (`buildinfo_check._recorded_fixes`). That is also why `_redability.py` measures
> here again; the driver note further down, which said it could not, has been
> corrected in place.
>
> The last two went after them, in the same session: the `prep` pair that wanted
> `C:\Games\A Date with Death\ADatewithDeath.exe` now falls back to a committed
> third-party executable when the game is absent (see the note after these
> corrections). A clean tree is **green here for the first time** -- see
> `CHANGELOG.md`.

> Corrected on 2026-10-21, which makes the **thirteenth**. `zaku_check` is
> **1596** (1579 pass, and the same 17 environment failures -- 15
> service-dependent `fetch`/`login` and the two host-dependent ones),
> `prep_check` **57**, `selftest` **482**, `manifest_check` **48** - read off
> this session's run, not carried forward. The previous line said **2127 /
> 2175** with `zaku_check` at **1588** and the same 17 failures, so it had aged
> by **8** checks - the four for the archive host and the four for the rules
> around it. The figure to trust is the one off a run, and the date is what
> says which run.
>
> Corrected on 2026-10-21, which makes the **twelfth**. `zaku_check` is **1588**
> (1571 pass, and the same 17 environment failures -- 15 service-dependent
> `fetch`/`login` and the two host-dependent ones), `prep_check` **57**,
> `selftest` **482**, `manifest_check` **48** - read off this session's run, not
> carried forward. The previous line said **2098 / 2146** with `zaku_check` at
> **1559** and the same 17 failures, so it had aged by **29** checks - the ones
> added for the manifest source being a choice. The figure to trust is the one
> off a run, and the date is what says which run.
>
> **Corrected on 2026-10-21, which makes the **eleventh**. `zaku_check` is **1559**
> (1542 pass, and the same 17 environment failures -- 15 service-dependent
> `fetch`/`login` and the two host-dependent ones), `prep_check` **57**,
> `selftest` **482**, `manifest_check` **48** - read off this session's run, not
> carried forward. The previous line said **2091 / 2139** with `zaku_check` at
> **1552** and the same 17 failures, so it had aged by **7** checks - the eight
> added for the platform tier reading the package's own manifest, less the one
> the change folded into another. The figure to trust is the one off a run,
> and the date is what says which run.
>
> **The mutation driver did not run on this host until 2026-10-22, and the
> reason was a fixture rather than the driver.** Its baseline was red before it
> measured anything: `run_fixes_checks()` reported **15 failures on a clean
> tree**, all of them fifteen `fetch`/`login` checks in `buildinfo_check.py`
> calling `gamefixes.fixes("3768760")` for the fix they act on, and the service
> answering a guest `404` for a title whose fix needs a credential this box does
> not hold. So `found` was `[]`, every assertion about ordering and slots ran
> against "no fix is published", and the driver -- which refuses to measure a
> red baseline, correctly -- returned at its gate and measured nothing.
>
> **Fixed without touching the gate.** Those checks now read
> `buildinfo_check._recorded_fixes()`, a real `/api/denuvo/fixes` body recorded
> on 2026-10-22 and parsed by the same `parse_fixes` a live call uses. The
> baseline is **852 passed, 0 failed**, and the 11 mutations aimed at those
> checks were measured red here for the first time. The gate is unchanged: it
> still refuses a red tree, and a driver that measured against one would still be
> measuring the wrong tree.

> Corrected on 2026-10-21, which makes the **tenth**. `zaku_check` is **1552**
> (1535 pass, and the same 17 environment failures -- 15 service-dependent
> `fetch`/`login` and the two host-dependent ones), `prep_check` **57**,
> `selftest` **482**, `manifest_check` **48** - read off this session's run, not
> carried forward. The previous line said **2084 / 2132** with `zaku_check` at
> **1545** and the same 17 failures, so it had aged by **7** checks -- the ones
> `zaku archive --add/--tag` added. The figure to trust is the one off a run,
> and the date is what says which run.

> Corrected on 2026-10-21, which makes the **ninth**. `zaku_check` is **1545**
> (1528 pass, and the same 17 environment failures -- 15 service-dependent
> `fetch`/`login` and the two host-dependent ones), `prep_check` **57**,
> `selftest` **482**, `manifest_check` **48** - read off this session's run, not
> carried forward. The previous line said **2070 / 2118** with `zaku_check` at
> **1531** and the same 17 failures, so it had aged by **14** checks -- the ones
> `zaku getraw` and the page's one-tab-one-view rework added. The figure to
> trust is the one off a run, and the date is what says which run.

> Corrected on 2026-10-21, which makes the **eighth**. `zaku_check` is **1531**
> (1514 pass, and 17 environment failures -- 15 service-dependent `fetch`/`login`
> and the two host-dependent ones), `prep_check` **57**, `selftest` **482**,
> `manifest_check` **48** - read off this session's runs, not carried forward.
> The previous line said **2030 / 2078** with `zaku_check` at **1491** and only
> two failures, so it had aged by **40** checks and by **15** failures -- the
> service-dependent ones, which `CHANGELOG.md` had been counting since
> 2026-10-20 while this file was not. The figure to trust is the one off a
> run, and the date is what says which run.

> Corrected again on 2026-10-18, which makes the **seventh**. `zaku_check` was
> **1480** (1478 pass, and the same two host-dependent failures that fail on a
> clean tree), `prep_check` **57**, `selftest` **482**, `manifest_check` **48** -
> read off the runs that added the automatic patcher, not carried forward. The
> previous line said **1954 / 2002** with `zaku_check` at **1415**, so the figure
> had aged **by 65** and nobody had written it down since 2026-10-16.
>
> Then the same day, again, for the SteamStub pass: `zaku_check` is **1491**
> (1489 pass, the same two host-dependent failures), the other three unchanged,
> so **2030 / 2078** - read off this session's runs, and the 1415 above was
> missed twice in one day by two different edits. That is this paragraph's own
> conclusion arriving a day early: the figure to trust is the one off a run, and
> the date is what says which run.
>
> That is the same failure as the sixth, the fifth, the fourth and the third, and
> the defence is the one that has never worked: read it off the run, put the
> per-suite numbers beside it, and **date the line**. A figure with no date
> beside it is indistinguishable from one that is current - the last paragraph of
> the sixth correction says exactly this, and it aged anyway, which is worth
> noticing on its own.
>
> Also worth recording because it is the part that usually goes wrong: **the
> count was not off because of arithmetic, it was off because nobody re-ran
> anything.** 65 checks landed across the sessions that closed out 2026-10-17 and
> were never added up, and the two host-dependent failures are still counted in
> the total rather than subtracted, which is deliberate - a check that fails
> because a game is not installed is still a check this suite runs.
> 2026-10-15.** It said 1776 / 1824 (`zaku_check` 1237), the 2026-10-15 session's own
> log ends at **1262**, and everything between those two numbers was checks that
> landed and were never added up. Thirty-seven of the fifty-two that went missing
> were written on 2026-10-16 itself.
>
> That is a different failure from the five before it and worth separating. Those
> were figures **copied between files**, each defensible where it sat; this one was
> **never copied anywhere** -- the run happened, the files were not touched, and the
> number aged in all four of them in step because none of them had been written
> since. The defence is unchanged and so is the reason it failed: read it off the
> run, write the per-suite numbers beside it, and **date the line** so an untouched
> paragraph is visible as one. A figure with no date beside it is indistinguishable
> from a figure that is current.
>
> It is now **1954 / 2002** (`zaku_check` 1415), read off the 2026-10-17 runs
> that committed `zaku autopatch`, the app 410890 acceptance, and the
> `zakuro-tool` delegation. The earlier figure here, **1895 / 1943**
> (`zaku_check` 1356), was read off the *same day's* earlier run and was
> correct when written; the 53 that appeared after it are the `autopatch`
> guards, the three defects running them found, the delegation, and the crack
> export. That is
> the argument for dating the line rather than for writing it less often.
>
> The five before it were a different shape and are kept for that: on 2026-10-15
> four files carried four different numbers for the same count on the same day —
> this one said 1189 in its command list and 1226 two paragraphs below, `PLAN.md`
> said 1193, and `CHANGELOG.md` said 1229. All four were written from the run
> beside them *at the time*, so each was individually defensible and the set was
> not. A figure copied between files ages at four different rates.

**This was wrong a third time, in the same way, on 2026-10-13.** The line said
`1646`/`1694`, `zaku_check` `1107` and `_redability` `125`. The runs said 1728 and
1776, `zaku_check` 1189, and 161 mutations. And `CHANGELOG.md`'s own header was
carrying **2100**, which was not a total at all: it added `fixes_check` and
`buildinfo_check` on top of a `zaku_check` that already runs both, so it counted
them twice — the identical mistake the paragraph below warns about, made once
more, by a file written after that paragraph. `fixes_check` was also still
recorded at 144 against an actual 450.

**`zaku_check` runs `aes_check` (47), `buildinfo_check` (182) and `fixes_check`
(450) inside itself** — `zaku_check.py:2911`, `:2914`, `:7057`, `:7065`. (The line
numbers this paragraph gave before, `:1366` / `:5466` / `:5458`, are several
commits stale; the file has grown to 7,084 lines and the calls moved with it.)
`manifest_check` (48) is the only one of the four that is genuinely additional.
Every figure here was read off the run that produced it, on 2026-10-16.

That last figure is smaller than the `1679` this file used to print, and the reason
is worth having in writing because the old number was not wrong by arithmetic — it
was wrong by counting something twice. **`zaku_check` runs `aes_check` (47) and
`buildinfo_check` (147) inside itself**, so those are already inside the 1072 and
adding them again double-counts. `manifest_check` (48) is the only one of the three
that is genuinely additional. Every figure here was read off the run that produced
it.

Those numbers were wrong in the last revision of this file, in a way worth
recording: they were presented as 685 + 61 + 477, and `prep_check` prints **57**,
not 61. The total had been carried forward from an earlier run instead of read
off one. A total is only meaningful next to what it totals, and it is only worth
writing down if someone read it off the run that day.

**They were wrong a second time, in the same way, on 2026-10-10.** This file said
`869` for `zaku_check` and `1403` across the three; the run said `1024` and
`1563` before that commit, and `1036` and `1575` after it. Same cause: a total
carried forward rather than read off a run. It is now written from a run, and the
per-suite numbers sit directly beside it so the total can be checked rather than
trusted.

**No `zaku_check` failure is host-dependent any more.** Two used to be: the pair
that wants `C:\Games\A Date with Death\ADatewithDeath.exe`, which is not on this
machine, failed identically on a clean tree and were documented here as honest
negatives for months. A check that fails because a stranger's disk is different
is not telling anyone about this code, so they now prefer the installed game and
fall back to a committed third-party binary (`prep_check.clean_executable`), and
the fallback is what ran on 2026-10-22. `prep_check`'s own version of the same
check used to be *skipped* when the game was absent, which is quieter and worse;
it runs everywhere now, and that is why `prep_check` is **58** rather than 57.

Three rules this codebase holds to, all learned the hard way:

1. **A check that cannot fail is worse than no check.** Every regression guard in
   this repo has been verified by reverting the fix and watching it go red. Do
   that to yours too, and say so in the commit message. Note that this also means a
   guard which *cannot* be shown red should say which host it needs — see rule 3.
2. **A failure that is silent is the one that matters.** Most of the bugs fixed
   here produced a plausible, confident, wrong answer rather than a traceback —
   `prep.py game.exe` reporting "nothing needed" for a packed binary; a
   containment test that matched nothing; a directory with no executable
   reporting `state: patched`. When you add a guard, ask what it *says* when it
   is wrong.
3. **A fixture is written from the data, never from the code under test.** Added
   2026-10-07, after this happened twice. There was no `config.vdf` **found** on
   the machine this project was built on — not because it did not exist, but
   because the search list did not include where Steam actually was (see above).
   So the binary KeyValues reader was built from SteamKit2's schema, and then the
   fixtures were spelled `Depots` to match the parser, while Steam writes
   `depots`. Every check passed, and on a real install `zaku luatools` found no
   keys and reported "held no depot keys", which reads as a statement about the
   account. A synthetic fixture is a liability precisely when it is easy, and the
   fix is to get the shape from somewhere other than the parser: a real file, a
   published schema, or a second implementation.
   **Both are now available** — `C:\Steam\config\config.vdf`, and 9 real ACFs
   (this said 11 until 2026-10-15; it is nine) — so this rule has a host it can
   finally be shown against.

   **And a guard that cannot be shown red is one you should delete.** Added
   2026-10-08. The `.zaku.bak` check written alongside the by-name detection
   passed under the exact fault it was written for, because a backup ends in
   `.bak` and never matched the name allowlist. Replaced with the invariant that
   could fail. Where a guard genuinely cannot be made red, the commit message
   says which host it needs — `0e3f6bd` names the missing seam in `cmd_fix`
   rather than pretending to cover it.

`zaku_check.py` asserts on the vendor binaries existing but **never runs them**,
so it wants a checkout, not a bare source tree.

---

## Orientation: read these in this order

1. **This file** — the map.
2. **`README.md`** — the reference. Long, but it is where the *why* lives.
   The sections most worth your time:
   - *Two import families* — why `steam_api` and `steamclient` are separate
   - *The template is not copied wholesale* — the vendored `steam_settings/` is a
     trap, and this is the single most important judgement in the code
   - *The shape a UI drives* — the `fetch` ↔ `fix` contract
   - *Backlog* — achievements and the ColdClient mode, with findings already done
3. **`PLAN.md`** — the next changes.
4. **`CHANGELOG.md`** — what broke along the way, so you don't reintroduce it.

---

## Conventions

- **Flat modules**, no packages. `import prep`, not `from zaku.prep import`.
- **`from __future__ import annotations`** at the top of every module.
- **Comments explain why, never what.** The bar is "what a careful reader would
  otherwise assume", not narration.
- **Exit codes and error messages are the interface.** A refusal names the file
  it wanted and the three places it looked.
- **Never guess from a heuristic without saying so.** Detection results carry a
  `*_why` field for exactly this.
- **Stage, don't mutate.** A test runs against a copy under
  `C:\zaku-test\staging\`, never the real install.

---

## Known environment facts

- **Steam IS installed**, at **`C:\Steam`** — corrected 2026-10-08; three files
  here said otherwise for a week. `steam.exe` 5.7 MB, `config\config.vdf`
  42,083 bytes, `steamapps\` with **9 real `appmanifest_*.acf`** — re-measured
  2026-10-15, and this line said **11 including `658620`**, which was wrong on
  both counts: there are nine, and `658620` is not among them. `C:\Games` holds
  the games but is **not** a registered library; `libraryfolders.vdf` lists only
  `C:\Steam` and `D:\SteamLibrary`.
  - **It has never been read.** `depotkeys` and `entitlement` each hardcoded two
    `Program Files` paths, and `C:\Steam` is in neither, so "we look in the usual
    places" had never once found the install that was right there. Those lists are
    deleted as of `264a80c` — see `CHANGELOG.md`.
  - **`C:\Games` is the configured `root`** (`~/.config` `config.json`, `root:
    "C:/Games"`), which makes it exactly the folder `guard_destination` exists to
    protect — and it is not registered with Steam, which is the whole reason the
    guard is a guard rather than a convention. Anything pointed there is refused
    without `--allow-in-steam-library`, per job, carrying the code
    `steam_library_download`. That is why `zaku web` is exempt from `main()`'s
    up-front check: it has to start so the page can *show* that refusal.
  - Anonymous manifest requests for titles you don't own return **401**, which is
    an ownership check, not a code defect. `zaku entitlement` gets a key off a
    live client; it now defaults to **off** and needs a named `--steam-root`.
- **`config.vdf` is real and answers the question it was written from.** It spells
  the depot table `"depots"`, lowercase, at byte 13058; `"Depots"` does not appear
  anywhere in it. That is `95cdfbd`, whose guard the changelog says "cannot be
  shown red" — **it can now**, and the fixture to do it with is on disk.
- **DepotDownloaderMod is installed and the keydb is present; steamcmd is not.**
  **Corrected 2026-10-15: this line said "the tools are all present, and
  `steamcmd` is ready". `steamcmd` is a *Linux* build on this Windows host** —
  `~/.local/share/zakuro-cli/steamcmd` holds `steamcmd.sh` and a
  `linux32/steamcmd` whose first four bytes are `7F 45 4C 46` (ELF), and there
  is no `steamcmd.exe` anywhere on the machine. Anything that needs app info
  (`zaku verify`, `zaku get --app-info`, `zaku depots --via app`) therefore
  fails with `WinError 193`, because `tools.steamcmd_install_dir()` is a
  candidate and neither file in it is a Win32 application.
  **`steamcmd.py`'s own search list does not include that directory** and would
  have raised the named `SteamCmdMissing`; the two modules disagree about where
  steamcmd lives. Fixed 2026-10-21: `zaku tools install` fetches Valve's
  Windows `steamcmd.zip` on this host and checks the result is a PE before
  calling the install done, so a Linux build cannot be installed here again.
  See `CHANGELOG.md`.
  What *is* true: DepotDownloaderMod v3.4.0 is installed, .NET 10 is on the box,
  and the community keydb at `~/.local/share/zaku/fallback_depotkeys.json` holds
  **369,418** entries. So depot keys resolve with no Steam client at all, and
  `zaku get <appid> --provider <pkg>` runs end to end offline from the client.
  Verified 2026-10-07: app 4019220, two depots, 2.40 GiB, exit 0. (**524
   files, not the 578 previously recorded** — 288 come from the manifest the
   package carries, 236 from the app's own depot, which the package has no
   manifest for. The byte count was always right.)
- Test fixtures lived in `C:\zaku-test\` — `staging/` (copies of real games),
  `scratch/` (one-file experiments), `pkg/` and `pkg-4019220/` (the trimmed
  `.lua` packages, each in its **own** directory: a folder holding two luas is
  the trap behind `46e3dd5`), plus a real download under `4019220/`.
  **`staging/Dressmaker/` was the current copy, clean and 288/288 verified.**
  **Re-measured 2026-10-15: four of those six are gone.** What is there now is
  `.zaku/`, `logs/`, `scott/`, and `007.first.light-voices38.zip` (220,728,564
  bytes, the Ryuu fix for app 3768760, also present at the repository root). No
  `staging/`, no `scratch/`, no `pkg/`, no `pkg-4019220/`, no `4019220/`.
  **The suites do not depend on them** — every check builds its own fixtures
  under `zaku_scratch` — so nothing is broken by their absence, but any claim in
  these documents that starts "stage it in `C:\zaku-test\staging`" is a claim
  about a directory that no longer exists.
  - **The staging rule still holds, just not there.** `PROJECT.md` says to
    always stage before patching. With no staging copy on disk, the destination
    is `zaku_scratch`, which is per-run and removed at the end — so a patched
    game has to be copied *into* it first rather than worked on in place.
- **A reference crack for app 4019220** is on disk at
  `C:\Users\Mfree\Downloads\Dressmaker\Dressmaker` — SOVEREIGN's, not ours. It
  is the only worked example of a *complete* patch for this title: `SOVEREIGN.ini`
  carries all 32 achievements with display names, descriptions, `hidden` flags
  and global percentages, and `achievements/` holds 32 icon `.jpg`s. Measured,
  not inferred, in `CHANGELOG.md`. It replaces **nothing**: it leaves Valve's
  `steam_api64.dll` untouched and proxies via a root `winmm.dll`, where
  `gbe_fork` replaces that DLL in place (so a patched install reads 287/288
  against the manifest, and restore puts the 288th back).
- **gbe_fork does not log in this build.** No `steam_log.txt`, no environment
  variable in either DLL, nothing in `configs.main.ini`, and no
  dump-the-achievements knob. A run can only be observed through the game's own
  log — a Unity title takes `-logFile <path>`, which is how
  `Steam initialized as gse orca` was captured. Check this before designing
  anything that needs to see what a run did.
- Research checkouts live in
  `C:\Users\Mfree\AppData\Local\Temp\opencode\research\` — `SFF`, `SFF-upstream`,
  `SFF-drappula`. `SFF` is the upstream project this work was ported from, and it
  is **in a Temp directory**; treat it as volatile.
- Steamless needs **.NET Framework ≥ 4.5.2** (default on Win10/11) and Windows.

---

## Picking up previous conversations

The full working history is in opencode's SQLite database. It is **not** in the
repo and **not** in git. **`convos.py` reads it:**

```bash
cd zaku
python convos.py --dir ..                             # recent sessions, this workspace
python convos.py --dir .. <session id>                # full transcript
python convos.py --dir .. <session id> --user-turns   # just what was asked
python convos.py --dir .. <session id> --tail 40 --width 200  # the end of it
python convos.py --dir .. --all-projects --subagents  # widen the search
```

**`--dir ..` is not optional here.** This file lives in `zaku/` but the sessions
worth reading were recorded against the workspace root above it, and the filter
compares against the directory it was started in. Run without it from `zaku/`
and it correctly reports no sessions for `zaku/` -- which is exactly the "looks
like you have no history" answer the tool exists to rule out. Dumping by id
needs no `--dir`, because it reads the session you name rather than searching.

It was untracked at the workspace root until 2026-10-14, which is worth noting
for its own sake: the tool that recovers conversation history is the one piece
of this workspace with no `git checkout` behind it -- the same gap that cost a
day when a PowerShell edit destroyed the three root docs.

It opens the database **in place, read-only** -- `mode=ro`, no copy, no temp
directory, nothing written. It used to copy `opencode.db`, its `-wal` and its
`-shm` into `%TEMP%` first, 2.2 GB on every run; that bought two things the read
open gives for free: SQLite refuses writes to a `SQLITE_OPEN_READONLY`
connection, and a WAL reader never blocks the writer. Do the same when you query
it yourself, and **do not use `immutable=1`** -- it makes SQLite skip the `-wal`
and serve stale history.

If you would rather query it yourself, the shape is:

| table | holds |
|---|---|
| `session` | `id`, `title`, `directory`, `time_created/updated` (ms), `parent_id` |
| `message` | `id`, `session_id`, `time_created`, `data` (JSON, has `role`) |
| `part` | `id`, `message_id`, `session_id`, `time_created`, `data` (JSON) |

- **The conversation text is in `part.data`**, where
  `json_extract(data, '$.type') == 'text'` and the body is `.text`.
- `session_message` exists in the schema but is **empty** for current sessions.
  Use `message` + `part`.
- `parent_id` marks a subagent session, and its title ends in `(@explore
  subagent)`. Those read as fragments of somebody else's reasoning, so `convos.py`
  excludes them unless you ask.
- **`directory` is stored with forward slashes** (`C:/Users/...`) even on Windows.
  Comparing it to `Path.cwd()` literally matches nothing, and an empty result is
  indistinguishable from having no history — which is why `convos.py` normalises
  both sides.

### Sessions that matter for this project

| session id | title | what it holds |
|---|---|---|
| `ses_ee2e0879cffeDxpwNNUlWp` | Reviewing project context and prior conversations | this one, 2026-10-08. The second title end to end: staged 4019220, found `zaku scan` reporting **"nothing needed"** for a game that cannot start, traced it to Steamworks.NET's managed P/Invoke, and repaired detection. Plus `df013ca`–`97a6b1c` written up for the first time. |
| `ses_ee6fe9f0bffeG1X1qgfc8vwB1Y` | Continuing UI development from prior work | 2026-10-07. The UI plan of record (Milestone 1, six commits, **not started**), the Mocha/Frappe/black+pink decision, and the SOVEREIGN comparison that produced `df013ca`, `ee87555`, `8f485fa` and `97a6b1c`. Ends with the two open questions that became this work. |
| `ses_ee7b4167cffeSn4nUb6x3Dhoc0` | Project structure review | 2026-10-07. The UI design session. Locked a design and wrote **no code**. |
| `ses_eecd16c04ffeKDxV1dgVPXPjmu` | Saved conversation history access | 389 messages, 163 with text. SteamStub detection from the decoded header, the whole LuaTools/depot investigation, the SFF and RUNEAutoCracker audits, DRAMAtical. Every finding up to `9442306` in `CHANGELOG.md` comes from here. |
| `ses_eec34d7e9ffe4EErYvjl23hRVH` | Continue previous opencode chat | `zaku fix`, `zaku scan`, `gamedirs`, `batch --fix`. |
| `ses_ef1f34203ffeD6tipx90fCgNNV` | Capabilities overview | the download half from the beginning (2026-10-05). |

Also worth knowing: `~/.local/share/opencode/log/opencode.log` (32 MB), and
`~/.local/share/opencode/tool-output/` — raw tool results, referenced by the
`tool_*` ids in `part.data` when a result was spilled to disk because it was too
big to inline.

---

## Finished, and what is blocked

The tool is complete as of 2026-11-15: `zaku_check` **2179**, `textual_check` **33**,
`manifest_check` **48** and `selftest` **482** -- all four re-run green on
2026-11-15, and every one of the
33 subcommands parses. Nothing below is missing code. Each row names the input that would
move it, so a gap can be told apart from a wait. The arguments are in the *Open items*
table at the end of `CHANGELOG.md` and the blocked-on-an-input table in `PLAN.md`; this
is the one-screen version.

| item | what it needs |
|---|---|
| **Achievements** | a design decision, and a title whose achievement names can be read. On the only candidate here (4019220) they live in `Dressmaker_Data\Managed\Assembly-CSharp.dll` and `resources.assets`, and not one matches `ACH_\d+`, so the design in `PLAN.md` would return zero for it and report success. The 32 names in `SOVEREIGN.ini` are the ground truth to design against. |
| **`[app::dlcs]` has never been exercised** | a DLC title. The rows are generated from the store's `dlc` field and asserted offline: `goldberg.apply` writes `323180=Portal 2 Soundtrack` into a fixture's `configs.app.ini`. What has never happened is a game loading that section with rows in it, so gbe_fork honouring one at run time is unproven. DRAMAtical ships no DLC. |
| **A title that imports `steamclient.dll` directly** | that title. The coldloader-proxy path is built and proven on `BGI.exe`; the direct-import case has no specimen on disk. |
| **Mocha upload** | an account. Its API docs are rendered in the browser and its endpoint answers `401` without one, so there is no published request body to implement against; it is refused by name, which is what `zaku upload --status` reports. |
| **macOS `zaku fetch`** | a macOS host, or a downloader of this tool's own. `DepotDownloaderMod` needs .NET 9 and the assets fetched are win64/linux64. |
| ~~**The whole `_redability` sweep as one green run**~~ — **done 2026-11-14** | 368 mutations in 72 minutes at `--jobs 8`: 362 red in that one pass, and the six survivors red at `--only` after the fixes. `--only` is still what a commit uses, because a commit should not wait an hour. |
| **`zaku fix --all-under` resolving an appid from `appmanifest_<appid>.acf`** | no input, a decision. The nine `.acf` files are on disk at `C:\Steam`; `PLAN.md` records leaving another install's manifests alone as the honest choice. |

Two refusals are permanent rather than pending: request codes are asked for over HTTPS and
never plain HTTP, and Steamless is Windows-only while the Goldberg path is portable.

---

## If you only have five minutes

1. `zaku scan --all-under "C:\Games"` — see what the tool thinks of a real library.
2. `zaku fix "<dir>" --dry-run` — see what it would do, touching nothing.
3. Read `README.md` § *The template is not copied wholesale*. That one
   paragraph is why `goldberg.py` has an allowlist instead of copying the
   vendored `steam_settings/`, and getting it wrong produces a crack that looks
   correct and reports the game as app `1337`.
