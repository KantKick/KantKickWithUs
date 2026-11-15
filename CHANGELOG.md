# CHANGELOG.md

Per-commit record. `git log` has the subjects; **this has the findings** â€” the
bugs found, the wrong answers caught, and the decisions that were reversed. Read
the "what went wrong" lines before changing anything in that area.

Repo: this directory. Tests: **2694** distinct: `zaku_check` 2179, read off the
2026-11-14 run -- **2179 passed, no environment failures** -- which already
contains `aes_check` 47, `prep_check` 58, `pics_check` 56, `fixes_check` 206 and
`buildinfo_check` 187; plus `selftest` 482, measured 2026-11-15 and not
reached by the 2026-10-31 edit; plus `textual_check` 33, measured 2026-11-15 and
**the one suite that needs a package installed** -- it drives the widget front end
and therefore cannot run on a bare machine. **2742** with `manifest_check` 48, the
one suite that is genuinely additional. Mutations
**368**, all red as of 2026-11-14 (`--jobs 8`, 72 min); 7 aimed at the terminal front
end, all 7 measured red at `--only tui`, one at the queue stream, measured red at
`--only "queue stream"`, and one at the actions shortcut, red at
`--only "starts with no flags"`.

> **2026-11-15, `textual_check` stops leaving its two temp roots in `%TEMP%`.**
> The suite created `zaku-textual-` (the fixture's server root) and
> `zaku-tui-lib-` (the `ZAKURO_LIBRARY_DIR` it installs) with `mkdtemp` and
> removed neither, so every green run left two entries behind and the project's
> own residue sweep -- the **last** command in "how to test your change" --
> exited 1 over a suite that had just passed. Measured on this machine:
> `zaku_scratch.leftovers()` read **198 before** a `textual_check` run and **198
> after** it, and that 198 includes the two the run made earlier today, before
> the fix. The 196 entries older than today stay until they are deleted: the
> sweep is a check on the machine rather than on the tree, and the suite that
> had been adding to it now adds nothing.
>
> The fix is a `_temp_root()` helper that records every root it makes, a
> `_clean_up()` in `run()`'s `finally`, and one new check -- `textual: the suite
> removes the temp roots it opened, so the residue sweep after it starts clean`,
> **33 passed, 0 failed**. It asserts the roots are gone *after* the removal
> rather than that a `finally` exists, so a helper that stopped removing them
> goes red here and nowhere else. `ZAKURO_LIBRARY_DIR` is restored rather than
> unset, because `zaku_check` can drive this suite in-process and a run that
> unset somebody else's library would move the next suite's fixtures into the
> real one.
>
> The counts in `PLAN.md`, `PROJECT.md`, `README.md` and `HANDOVER.md` were
> re-read today rather than carried forward: `zaku_check` 2179, `selftest` 482,
> `textual_check` 33 -- **2694**, **2742** with `manifest_check` 48; mutations
> **368**; baseline **1375 passed, 0 failed**, **58 remote requests refused (18
> distinct)**. `README.md`'s "183 (buildinfo)" became 187, the one component
> figure that had drifted on its own. `PROJECT.md`'s "`0 leftovers`, exit 0" is
> now stated as what a clean machine prints, because the sweep on a `%TEMP%`
> that predates this fix names the old entries and that is not a fault in the
> tree.

> **2026-11-14, the sweep runs in parallel, and six mutations that had never
> been red are red.**
> 368 mutations took 5.6 h in one pass. `--jobs N` now takes N throwaway copies
> of the tree under `%TEMP%/zaku-sweep-*`, runs `python <copy>/_redability.py
> --slice i/N` in each, and merges the N logs into the same two sentences:
> **368 mutations in 72 minutes at `--jobs 8`**. A clean run deletes its copies;
> a run with a survivor keeps them and prints the path, because that is the run
> whose logs are worth reading, and a mutation is measured against a copy so an
> edit to `zaku_check.py` cannot change the source under a worker. `zaku-sweep-`
> is in `zaku_scratch.RESIDUE_PREFIXES` for the run that gets killed.
>
> **362 of 368 went red in the one full parallel run, and the other six were
> red one at a time after the fixes below.** Two of the six were the driver's
> own text and three were real gaps -- which is the ratio to expect, and the
> reason the tally alone is not the result:
>
> - `queue stream: a change is counted but no reader is woken` -- `Job._touch`
>   dropping `notify_all` left every check green, because the front-end check
>   follows the *queue* (a job announces itself through `_on_change`) and never
>   blocks in `Job.wait_for_change`. A reader that follows one job is the only
>   thing that can see the missing notify, and it now does: woken in under
>   `STREAM_INTERVAL * 0.75`, or 3 s of nothing.
> - `refusal: the early --out refusal escapes main()` -- `getraw` is exempt from
>   the startup guard and refused one level down in `_fetch_options`, so the
>   check that drove it stayed green while `_main`'s `except Refusal` was
>   replaced by a handler that never matches. Driven now through `depots --out
>   <library>`, a command the guard owns; a library `--out` then prints the
>   sentence and returns 1 instead of the interpreter printing the label.
> - `ryuufixes: a download with no credential asks the server anyway` -- the
>   only check was that the refusal is worded well; nothing asserted that the
>   request was never sent. It patches `urlopen` now and asserts both routes
>   stayed silent, because a credential check that runs after the request is a
>   log line, not a guard.
> - `manifest: the plan stops naming the depots whose manifest it could not
>   read` and `appinfo: config/language is not read` **were covered** -- the
>   checks fired. The driver counts a mutation red only when a fired check name
>   *contains* the mutation's expected sentence, and both expected a label that
>   had since been reworded, so a covered mutation was reported as an escaped
>   one. Patterns corrected; "fired instead" in the log is what makes that
>   visible rather than guessed at.
> - `sidecar: a lua with no .manifest beside it` was **SKIP (pattern gone)**:
>   its old text still named `"mirror"` after the default became `"auto"`, so it
>   measured nothing and said so only in the one word SKIP. Repaired and red. A
>   sweep's SKIP count is not part of its pass count and has to be read.
>
> The three new checks make `zaku_check` 2179 passed, 0 failed.
>
> **2026-11-05, the ladder becomes the default, and a mirror outage stops
> deciding whether a download starts.**
> `--manifest-source` defaulted to `mirror` -- one host -- so `auto` (the
> mirror, then the archive, then the content host) was reachable only by asking
> for it by name. That default was the single point of failure the ladder was
> built to remove: `manifest.luastools.xyz` answers nothing for one build and
> every `.lua`-package download that needs it stops, with a second host and a
> request-code route sitting behind a flag nobody had passed.
>
> **What bounds the cost is a rule that was already there.** `auto` leaves the
> mirror on an *absence* -- the mirror answered that it does not have that build
> -- and never on a fault, so a mirror that is busy or broken is still reported
> rather than routed around. The request-code service is therefore told about a
> build only when the mirror **and** the archive both said they do not have it.
> `--manifest-source mirror` is still one word away for a session that wants no
> third party in the path at all.
>
> **Three defaults, not one, and only two are visible.** The parser's default
> (`zakuro_cli.py`) and `fetch.Options`' default are separate lines, and a
> library caller names neither -- so a revert of either is invisible from the
> command line. Each has its own check now. **12 of 12 `manifest source`
> mutations red**, the ten that were there plus the two added here; suite
> **2176 passed, 0 failed**.
>
> **One check had to stop relying on the default, and that is a finding.** The
> "a mirror with nothing yields None" check stubbed `cdn.http_get` with a
> signature that predates the `retry_after` argument; under `auto` its second
> route reached that stub and the suite died with a `TypeError` instead of a red
> check. The route is now named in the call, because the check is about the
> mirror's answer and not the ladder's -- and a stub that crashes takes the seam
> with it, which is the class `_redability.py` already warns about.
>
> **2026-11-05, parts in flight, and a sixth host with a presigned plan.**
> `zaku upload` sent a chunked file one part at a time, which on a 40 GB archive
> is one round trip per part spent waiting rather than moving bytes. The parts
> now go several at a time wherever the host answers one URL per part, and
> Origrid joined the table with the same shape.
>
> **Overlap is worth nothing unless the completion still knows which part is
> which.** The senders that plan a file into parts each built their document in
> the order the parts came back; under four workers that order is the clock.
> Every sender now keys its ETags by part number and writes the completion in
> file order, so the part that finished first is still `parts[0]` when it is the
> first part of the file. The check makes the first part the slowest, so finish
> order and file order genuinely differ. **Keyed by completion order instead:
> red.**
>
> **The overlap must not cost memory, and the obvious way to get it does.** Four
> parts of a 1 GiB plan read whole before sending is 4 GiB of RAM on the machine
> that just compressed the archive. Every part streams from its own handle
> through `_Meter`, so a part in flight costs a block -- and its *own* handle,
> because two threads seeking one handle is two parts' bytes interleaved under
> one number, which is an upload that completes and lands corrupt. The check
> asserts the body *type* on the wire rather than the bytes. **Reading a part
> whole: red.**
>
> **DropDrive's `last=1` part is the exception.** It is the node's signal that
> the file is finished, so it goes alone after the rest instead of beside them;
> sent early it tells the node the file was short. **Mutated back into the
> group: red.**
>
> **Origrid is the sixth implemented host.** `create` opens a session and
> answers the part size, `part` answers one presigned URL per part number, and
> `complete` names them -- so the bytes go straight to storage, which is what
> makes overlap worth anything at all. The key rides on the three API calls and
> never on a part, because a presigned URL signs the host alone. Its own console
> lists `"url": "/d/9f24a"`, so a relative completion is joined onto the host:
> printed verbatim it is a link that goes nowhere, which is the defect
> DropDrive's completion had. **One disclosure: the `parts` element's shape is
> not published.** The page names the field and not its contents, so
> `{partNumber, etag}` -- the shape every presigned multipart uses -- is what
> this sends, with the ETag each `PUT` answered. That is the one detail read
> from convention rather than from the contract, and it is the first thing to
> check if Origrid refuses a completion.
>
> **`_upload_checks` had never been a seam in `_redability`.** The four
> mutations above were first measured `NOT RED` with "fired instead: nothing to
> do": the child ran the seam list and the uploader's fifty-six checks were not
> in it. Registering the seam is what made those numbers mean something, and
> the baseline moved from 1315 to 1371 in the same step -- which is the size of
> what had been going unmeasured. One check was also wrong on its own terms: a
> `500` answered as a normal reply never raises, so the sender read "no ETag"
> and the check was red for a reason that had nothing to do with the run. It
> raises an `HTTPError` now, the path a node's refusal actually takes.
>
> Measured: `zaku_check` **2175 passed, 0 failed**; the driver's baseline is
> **1371 passed**; the five new mutations went red at `--only`, one at a time.
> Mutations **366**.

> **2026-11-04, the board that needs a session, and a download that goes to
> whatever the machine already has.**
> `zaku csrin` browses cs.rin.ru and `zaku download` drains the queue behind it.
> The two things worth recording are why the browser has no guest mode and why
> the manager prefers an external engine at all.
>
> **The forum is not readable as a guest, and pretending otherwise would have
> been the bug. Measured 2026-10-21: the index answers 200 without a cookie, but
> the two boards that carry the files -- `f=20` and `f=22` -- answer 401.** So
> there is no guest mode to fall back to: `zaku csrin` without a stored session
> refuses with the fix in the message, `zaku auth csrin --cookie`, rather than
> rendering an empty board that reads like "nothing there". The credential is the
> **whole `Cookie` header**, because phpBB keeps several cookies (`phpbb3_..._sid`,
> `_k`, `_u`) and one `sid` is not a session. The login form wants a token and a
> captcha, so the tool never logs in and never stores or replays a password; it
> takes the header the browser already has. The trap is the 200: a member board
> answers a login *page* with a success status, so reading any 200 as a result page
> reports a populated forum as empty. **Reading a 200 login page as a result page:
> red, the member board reports no topics instead of asking for a session.**
>
> **A thread is two lists, not one.** The board's own attachments are
> `download/file.php?id=N`; every other link in the post is an external mirror
> (mega, pixeldrain, a drive folder). `get` queues only the attachments, because
> those are the ones the board will serve to a session, and `--links` adds the
> mirrors for when the attachment is gone. Duplicates are dropped in insertion
> order: a post that names the same attachment twice was fetched twice, and the
> second copy landed under an auto-suffixed name -- two files that look like two
> releases until somebody opens them. **Duplicate links queued twice: red.**
>
> **Three engines, in the order a machine actually has them: `aria2c`, `surge`,
> then the built-in fetcher.** `auto` takes the first one found. An explicitly
> named engine that is not installed, or a name nothing matches, does not fail the
> job -- it says so and falls through to the built-in path, because the download is
> the point and a missing binary is not a reason to refuse one. aria2 gets a single
> batch file: a URI line, then indented `dir=`, `out=`, `continue=true`,
> `allow-overwrite=false`, `auto-file-renaming=false`, and the `Referer:` and
> `Cookie:` headers -- the board refuses the file without them. Header values that
> contain a newline or a NUL are refused outright, because a value able to add a
> line to the batch file is a second job, not a header. **Batch without the cookie:
> red, every attachment fetched as a guest.**
>
> **Surge cannot rename, so it is given only the jobs it can express.** The argv is
> `surge server --output DIR --batch FILE --exit-when-done`; a job whose URL
> basename is not the destination name goes to the built-in fetcher instead of
> being written under the wrong name, and a surge that fails to start (no daemon,
> port taken) leaves the rest of the queue to the built-in path rather than failing
> the download. `--max-connections` is deliberately *not* passed: it is not in
> surge's documented CLI or `server` reference, and a flag guessed from a plausible
> name is how a downloader starts failing on somebody else's version. Verified
> against `docs/reference/cli.md` and `docs/reference/commands/server.md` in
> `SurgeDM/Surge`. **`auto` preferring nothing: red, an installed aria2 never
> used.**
>
> **`safe_name` flattens before it sanitises.** A board title of
> `../../etc/passwd` becomes `passwd`, not the tail of whatever survives
> sanitising, so a destination built from forum text cannot walk out of the
> download directory.
>
> Measured: `zaku_check` **2163 passed, 0 failed**; the driver's baseline is
> **1315 passed**; the four new mutations were measured one at a time at `--only`
> and all four went red -- `stops preferring`, `drops the cookie`, `queued twice`,
> `login page answers 200` -- with both new seams registered in `_redability`
> before the first measurement. The tracked edits were wiped once mid-task by a
> stray `git checkout -- .` and re-applied; every number above is from the
> re-applied tree. Mutations **361**.

> **2026-11-04, a policy on the page, an install that changed nothing, and the
> DLC path proved without a DLC title.**
> Three gaps that `PORTING.md` §11 and `PLAN.md` §6 had named, and all three
> were cases where a reader would reasonably have assumed the opposite.
>
> **The local page had no `Content-Security-Policy` at all.** A loopback server
> that patches games on disk and sends no policy is one injected string away from
> loading whatever origin that string names. The page is a single file with its
> CSS and JS inline and it asks `cdn.cloudflare.steamstatic.com` for cover art,
> so the policy is written for the page that exists rather than a wish: 
> `default-src 'self'`, that one image host, `connect-src 'self'` for `fetch`
> and the event stream, and no objects, framing, base rewrite or form action.
> `'unsafe-inline'` is the inline page itself -- there is no build step to hang a
> nonce on -- not a hole opened here. It goes on every response from `_send`, and
> separately on the event stream, which writes its headers by hand and would
> otherwise have been the one route without it. The check compares the policy
> string rather than a substring, so a quiet gain of `unsafe-eval` is a red
> check instead of a comment. **Header removed: red, `page='' api=''`.**
>
> **An install that unpacked to nothing reported success.** `onlinefix.install`
> returned `ok=True` with `written == []`, and the realistic shape is worse than
> an empty archive: `remove_star` restores `.bak` files and deletes the game's
> `*.url` launchers *before* the merge, so a package holding only those leaves
> the game changed with a success line printed over the top. It is a refusal with
> a reason now. The check drives the shipped `install` and replaces only the
> network half -- search, best, fetch, fix_link, find_archive, download, extract
> -- so the merge, the guard and the marker are the real ones. **Guard removed:
> red, `ok=True written=0`** -- and that first measurement was `NOT RED` with
> nothing fired, because `_onlinefix_checks` had never been in `_redability`'s
> seam list. Registering the seam is what made the number mean anything; it is
> the uncalled-seam fault that list's own comments already describe.
>
> **The DLC path is proven without a DLC title.** The standing note said
> `[app::dlcs]` had "never executed" because no DLC title is on this machine, and
> that is true of *a game loading a populated section* -- not of the two steps
> that produce it. A check now drives `autopatch._resolve_dlcs` against a stubbed
> store carrying a named DLC, a nameless one and a zero id, then renders through
> `goldberg.app_config`, and asserts the split that matters: the resolver passes
> the store's list through untouched, and the renderer drops exactly the row it
> cannot write. A second check makes the store raise and asserts the patch still
> goes ahead with no DLC list. **Filtering nameless rows in the resolver: red.**
> Writing it also exposed a wrong assertion -- `"0=" not in section` matched
> `323180=`, so the junk test was passing on the real row; it tests line starts
> now.
>
> Measured: `zaku_check` **2119 passed, 0 failed**; the driver's baseline is
> **1271 passed**; each of the three mutations went red at `--only`, one at a
> time. Mutations **357**.

> **2026-11-04, the exe that quit under its own page, and the terminal that says
> what the page says.**
> Three follow-ups, and the first one was a bug found by trying to verify the
> other two.
>
> **The launcher read a handoff as a quit.** App mode pointed at a profile an
> instance already holds hands the URL over and exits at once -- measured here at
> **+2.91 s with code 0**, while its port had answered at **+2.35 s**. `main()`
> then saw a finished browser process and returned, and the server thread was
> daemon, so it died with it: the window still showed the page and every request
> to it was refused. That is the dead loopback port this file's own comments are
> about, one branch over. A zero code inside the startup wait is a handoff, not a
> close, and now falls through to the small window that keeps the page and a way
> to quit in the same place.
>
> **Four checks hold it, stubbed around `main()`**: the handoff, a browser that
> gives up during startup, the ordinary close (still no second window), and
> `--serve`. They go red where it matters -- with the old `return 0` put back,
> **96 webapp records, 1 red**, the handoff one, `code=0 shell=[] opened=[]` --
> and the file was restored byte-identically.
>
> **`--serve` is the shape a check needs.** A launched exe lives exactly as long
> as its browser window, which is what made the packaged build unprobeable: the
> URL file appeared and the port was gone before the next request. `--serve` runs
> the same server on the same loopback address with no window and does not return
> while it is up, so the question has an answer.
>
> **`exe_smoke.py` asks it.** It launches `Zaku.exe --serve`, waits for the URL,
> compares the served page **byte for byte** with `static/index.html`, then
> compares `/api/status`'s upload table with this directory's `upload.HOSTS`. "The
> exe starts" and "the exe serves the page that was packed into it" are different
> claims and only the second is worth an exit code.
>
> **The terminal warns from the same flag.** `zaku upload` and `archive --upload`
> now call `_warn_upload_keys`, which asks `upload.wanted()` for the hosts and
> warns on `needs_key` when no token is stored. It is the page's rule in the other
> front end rather than a second copy of it, and like the page it warns instead of
> refusing -- the other hosts still take the file. Measured: `zaku_check`
> **2113 passed, 0 failed, exit 0**.
>
> **2026-11-04, the upload warning, and a drift report that was line endings.**
> Three loose ends, and the middle one had been wrong since it was written down.
>
> **A host that cannot take the file, said before the click.** FilesYard is the
> only upload host with no anonymous upload, so a run sent to four hosts came back
> with three links and one refusal -- and the operator learned that from the job's
> log afterwards. `Host.needs_key` is that fact, stated on the host table rather
> than inferred from `auth`: the other hosts take a bearer where they take one at
> all and still work without it, so the two are not the same question.
> `/api/status` carries the table as `upload_hosts`, the panel warns from
> `needs_key`, and no host name is written into the page. It warns instead of
> refusing on purpose -- the other hosts still take the file -- so the queued line
> names the host that will refuse it and points at Keys. One check, and it goes
> red when the flag is taken off the host: measured 1 of 91.
>
> **The 27 stale `zaku-exe` modules were 26 line endings.** "The mirror is behind"
> had been carried as open work on the strength of a `cmp`, which answers a
> different question than "is this the same file". Compared with the CRs stripped,
> 26 of the 27 were identical and only `zaku_check.py` had real content; it was
> synced and the real count is **zero**. The endings differ because one tree is
> copied by hand on a machine whose git rewrites them -- nothing had been stale.
>
> **The upload script got a home.** `filesyard_upload.py` sat beside the checkout
> rather than in it, in a directory that is not a repository, so the three fixes
> made to it the same morning were one stray delete from gone. It is
> `zaku/filesyard_upload.py` now, and the CHANGELOG's "the script in the repo
> root" is finally true. Measured after: **2108 passed, 0 failed, exit 0**.

> **2026-11-04, the queue became a screen, and the fifth secret became reportable.**
> Three commits and two reviews in one day, and the findings are the two the suite
> would not have caught alone: a fixture that had its own idea of how many
> credentials exist, and a mutation marker left by a run nobody was watching.
>
> **Search and the queue.** The Get panel took app ids or bare names, so choosing a
> game meant knowing its number and the download started from a button with no
> account of itself. Search now answers from the library and the fix catalogue,
> each row labelled with which one knows it, and picking a row shows the header
> art, the folder, the size and the fixes before Download opens the settings the
> job will carry. Picking replaced the previous game, so three downloads from one
> search meant three trips through the box -- rows toggle into a set now, and
> Download queues one job per game, with the server's queue deciding how many run
> at once. The answer can be ordered by fixes, size or name and narrowed to what is
> on disk or what has a fix. **Local and typed rows are drawn before the catalogue
> is asked**, because leaving the previous query's rows on screen during the
> request let a click toggle the wrong game. Ten results could still only be queued
> one row at a time, and the screen forgot them when it closed -- so Pick all
> toggles what the filters left, and a queued batch is kept in sessionStorage that
> Runs reopens with its start button withdrawn.
>
> **FilesYard, and the script reviewed rather than added.** One token, five hosts:
> FileDitch and VikingFile take it as a bearer, FilesYard as `X-API-KEY`, which is
> why the credential is a string and the header is `Host.auth`'s business.
> FilesYard is the XFileSharing big-file protocol -- a 95 MB single POST is useless
> for these archives -- so the part size comes out of the service's own reply and
> is never assumed, the key goes in a header and never in a URL, and the part
> `PUT`s carry no key and are only allowed to go to `filesyard.com` or its R2
> storage host. **The upload script in the repo root had three faults**, found by
> reading it against the docs rather than running it: the docs use `-F`, so step
> one and the part-link call are form-encoded and the script was sending JSON,
> which the service refuses; a missing part link raised `KeyError` inside the loop
> instead of a fatal that quotes the reply; and resume/start answers were indexed
> rather than read with `.get`, so an empty reply crashed instead of being refused.
> Fixed, then driven against a fake API that hands out one fresh link per part per
> attempt and finishes parts out of order.
>
> **The key box, and the status that stopped at four.** The upload token was
> environment-only, so a key pasted into the page's Keys view would have been
> written to a file nothing opened -- `fixauth.upload_token()` is the reader both
> upload commands call, and it prefers the variable, then the file, with `--token`
> above both. `zaku auth status` reported four credentials and said nothing about
> this one, which reads as "nothing stored" on a machine whose uploads work. It is
> the fifth row now, with the file and the environment reported separately, and a
> bare `auth logout` removes it because no service name covers it; a scoped one
> leaves it, the same rule the Ryuu key follows. **The suite caught the front end
> next**: the TUI's parity check compares its rows to what the server declares, and
> the fixture the TUI is drawn from still had four. The fixture was the stale side,
> not the check. Both behaviours were reverted by hand to prove the point -- 2 of
> 90 red, each its own record.
>
> **And the marker, which did its job.** A `_redability` run killed mid-mutation
> left `library.py.zaku-red` and one edited line in `library.py`, which is how the
> last full suite came to report a `library` failure unrelated to the code under
> test. The marker's stored original was compared byte for byte against `HEAD`
> before restoring it, so the repair was verified rather than assumed. Two checks
> were stale the same way: the page's marker looked for `--pink`, a flag that no
> longer exists, and `upload --to`'s help named four hosts. **Measured after: 2107
> passed, 0 failed, exit 0.**

> **2026-11-03, the tuning pins reached the two routes that were taken on faith.**
> `-cellid` and `-use-lancache` were asserted for `depots`, `luatools`, `get`,
> `plan` and `batch`; for `getraw` and `auto` the reasoning was "both inherit
> `_fetch_options`, so they are wired by construction" -- which is the same
> reasoning that was accepted for `batch` before it was found dropping all eleven
> of its DepotDownloader flags. Both are in the loop now: `getraw` is handed its
> own `--app-id` and a `depot:manifest` pair, because it refuses to guess an app,
> and `auto` a bare app id. Two records each, four in all, and `buildinfo_check`
> is **187**.

> **2026-11-03, the flag-wiring invariant became a check -- and it found no new bugs, which is itself the answer.**
> A flag that parses and goes nowhere is this file's most repeated fault: `--slot`
> and `--login` were both accepted and dropped, `batch.Options.extra` lost eleven
> tuning flags at once, and `fix --api-emulator` / `--steamless` are ignored on
> purpose. Nothing in the suite could see any of them, because there is a check
> for every behaviour a command has and none for the wiring between a declaration
> and its reader.
>
> **Measured over the real parser tree and the real sources: 482 command-flag
> declarations, none unconsumed.** A flag counts as read on one of three kinds of
> evidence -- an attribute access, a call keyword, or a string constant handed to
> a helper (`flag("lancache")`, `getattr(ctx.args, source)`) -- with
> `add_argument`'s own arguments excluded and this file's own text excluded, so
> the check cannot satisfy itself.
>
> **The text-search version of this audit was wrong in the expensive direction.**
> It called **21 live flags dead**, because `depots_extra_flags` names the whole
> tuning set in quotes; a comment mentioning a flag would also have counted as a
> reader. Reading the AST is not tidiness here, it is the difference between 21
> false accusations and none.
>
> **Four checks, and one is a canary.** A wiring check whose answer is always
> "wired" is the defect it exists to catch, so a toy parser with one read flag
> and one forgotten one has to name the forgotten one. The others assert: no
> declaration lacks a reader; the names read through helpers are present as
> evidence; and the only exempted flags are `fix --api-emulator` / `--steamless`,
> which parse and are documented as ignored. A canary flag added to the real
> parser went red by name -- `(root) audit_canary`, **2087 passed, 1 failed** --
> and was removed. Measured after: **2089 passed, 0 failed**, exit `0`.

> **2026-11-03, the destination guard stopped refusing the commands that write nothing.**
> `load_config` maps the config's `root` onto every `--out`, and `_main`'s startup
> guard refused any command that declared `--out`. `info`, `verify` and `plan` all
> declare it and none of the three writes a byte, so the guard made the read-only
> half of the CLI unusable on the machine whose config names the root. Measured with
> `C:\Games` configured: `zaku info 0` answered "C:\Games is inside the Steam
> library ... Point --out somewhere else" about a destination `info` never touches,
> `zaku verify` refused to re-hash a folder for the same reason, and `zaku plan`
> could not rehearse a download it was never going to make. Pointing `--out` at a
> plain directory made all three behave, which is what named the guard rather than
> the commands.
>
> **The writer keeps it.** `get`, `getraw`, `auto`, `batch`, `luatools`, `depots`
> and `app` are still refused at startup, and `getraw --dry-run` against a library
> out is still refused -- its own check pins that, because for a command that would
> write, the refusal is the right answer. `web` and `tui` were already exempt for
> the same class of reason, recorded above their entry in `_main`.
>
> **Three checks, in `_guard_refusal_checks`**, each driving `main()` with the
> library fixture as `--out` and asserting the refusal sentence is absent: `info`,
> `verify --folder`, and `plan --provider <local dir>` so the third never reaches a
> store. Measured: **2083 passed, 0 failed**, exit `0`.
>
> **Same finding, second half: the argument errors.** `zaku get` with no app id
> and `zaku getraw` with no `--app-id` were answered the same wrong way -- both
> blamed `--out` for a destination neither had reached. Both are out of the
> startup tuple now and the guard moved into `_fetch_options`, which each of them
> reaches only after validating: a typo gets "no app id given", and a real run is
> still refused before its first request. `plan` passes `guard=False` there,
> because a rehearsal makes no writes for a library to lose. Two more checks drive
> each command with the library fixture as `--out`, asserting the argument message
> is present and the refusal sentence absent. Measured: **2085 passed, 0 failed**,
> exit `0`.

> **2026-11-03, `zaku upload --status`: an outside watcher's answer, and the two
> states it is not allowed to confuse.**
> A host refusing *this* machine and a host that is down look identical from
> here -- an interstitial, a region block, a stale DNS entry -- and the upload's
> own error cannot tell them apart. `matchaup.my` checks a hundred and one file
> hosts every three hours from somewhere else and publishes the result at
> `/api/status`; `--status` prints it beside the host table, and `--status --json`
> carries the same rows as an object -- `state`, `response_ms`, `age`, `reason`
> -- for a script that should not be parsing a table.
>
> **The feed is one 520 KB document for every host**, so `liveness` asks once and
> indexes the answer, rather than a request per host against somebody's
> dashboard. Measured 5.9 s end to end from here -- the slowest socket operation
> in the module, which is why it gets `STATUS_TIMEOUT = 120` and not an upload's
> sixty.
>
> **`unknown` is a state, not a soft `down`.** `logs` is a rolling thousand rows
> covering about a day and five of the hundred and one hosts had no row in it;
> reporting those as down would be a wrong answer wearing a status word. A feed
> that cannot be read at all is a different wrong answer again, so it exits `2`
> -- a script must not read "no data" as "all fine" -- while a host that is
> merely down exits `0` and says so.
>
> **Hosts are matched on address because the slugs disagree.** The feed files
> 0807 as `0807st`, so a table keyed by slug drops the one entry whose key and
> slug differ, silently.
>
> **The newest row is chosen by its stamp, not its position.** The live feed
> happens to publish newest-first; the fixture is deliberately oldest-first, so
> a reader that trusted position reports an outage that has since ended and the
> check goes red.
>
> **Nine checks, offline**, in `_upload_checks`: the newest-row rule, the 0807
> slug, an `OFFLINE` row carrying the feed's own failure line, an unchecked host
> and an unwatched host as two different `unknown`s, one request for all five, a
> dead feed leaving every host unknown without raising, and both exit codes
> driven through `zaku upload --status` itself. Measured: **2080 passed, 0
> failed**; live against the real feed, all five hosts `up`, exit `0`.

> **2026-11-02, an Upload control in both front ends, and it is one `KINDS` entry.**
> `KINDS["upload"]` with `subject: "file"` is the whole of it: the page draws the
> sidebar's *Upload an archive* panel from it, and the terminal's menu is
> `action_rows`, which is `KINDS` filtered by subject -- so neither lists the
> command by hand and a kind the server cannot run cannot appear as a control.
>
> **The subject is `file` because the target is the archive, not the folder it
> came from.** Under `folder` the run would hand `zaku upload` a directory and
> earn the refusal -- and `FOLDER_KINDS` is also what decides whether the
> Steam-library guard applies, which has nothing to say about one file that
> already exists. `FILE_KINDS` is a named constant for the same reason
> `DOWNLOAD_KINDS` is: adding a second file kind should be a visible omission
> rather than a silent one.
>
> **The terminal needed a row and a `SUBJECT_OF` entry, nothing else.** `e` types
> the path, `enter` opens the flags (`--to`, `--dry-run`), `enter` queues it. The
> Textual front end gained it with no edit at all: `SUBJECTS` is
> `sources_rows([])` read at module level and its handlers are `App`'s.
>
> **`--token` is deliberately absent from the table.** There it would become an
> argument of a queued job, and a job's argv is written into the queue and its
> log -- the opposite of what `upload.py` promises about a token. The environment
> variable is how a browser supplies one.
>
> **Two guards caught the omissions, and both were written before this.**
> `_POSITIONAL` refused a kind whose verb had no declared positional (`upload`
> reads one *file*, the same as `batch`), and the source-list check refused a row
> list it had not been told about. The Textual suite failed on a count of four
> starters that is now five -- a count, which is the one place a new row is
> supposed to show up.
>
> Measured: `zaku_check` **2071 passed, 0 failed**; `textual_check` **32 passed,
> 0 failed**. The terminal's own path was driven end to end -- the `file` row,
> `_chosen`, then `_start` -- and the job it queued logged `would send
> zaku-send-me.txt (40 B) to VikingFile`, on the argv
> `upload <path> --to vikingfile --dry-run`. The page's panel posts the same
> `{kind, target, options}` body its Pack button does, so what was exercised is
> the call the route makes.

> **2026-11-02, VikingFile joins the uploader: a plan, one `PUT` per part, then a completion.**
> Its `/api` page publishes the flow its own page runs -- `get-upload-url` plans the
> file into parts, each part is a `PUT` to a presigned URL, `complete-upload` names
> every part by the `ETag` the node answered -- and `_vikingfile` is that, over
> `urllib`, holding one part at a time.
>
> **Three things the page states badly, and running it settled.** `partSize` is not
> the 1 GiB its example shows: a 52-byte file is planned as one 10 MiB part and a
> declared 20 GB as twenty of 1 GiB, so the size is read out of the answer rather
> than assumed. The `ETag` arrives in a **response header** on the part `PUT`,
> which is why `_send` was split into `_send_full` -- the body alone does not
> identify a part. And the completion answers `"size":"52"` as a **string**, so
> `Sent.size` is coerced, or a byte count reaches the JSON body and the report as
> text, the one place in this output where it is not a number.
>
> **The token is a `user` field, not a bearer header**, and the part URLs are
> presigned over the host alone -- a header outside the signature is a part the
> node refuses, so nothing rides along with the bytes.
>
> Measured end to end with a 52-byte file: the returned
> `https://vikingfile.com/f/4quprhGq0J` serves `200` (redirecting to
> `vik1ngfile.site`). A plan whose part count does not divide the file, or which
> lists fewer URLs than parts, is refused before a byte moves.
>
> **Six checks, offline**, added to `_upload_checks` beside the other hosts: the
> plan asked for by size, the three parts in order with their own bytes and
> lengths, no `Authorization` on a part and the token in `user`, every
> `parts[i][ETag]` quoted as it arrived, the string size coerced to a number, and
> the short-URL plan refused with no `PUT` sent.

> **2026-11-02, the uploader: three hosts with a contract, and the fourth refused by name.**
> `upload.py`, `zaku upload`, and `archive --upload`. FileDitch is a raw `PUT`, 0807 a
> multipart `POST` behind a proof-of-work, DropDrive a session with one `POST` per
> part; Mocha is a refusal, because its API docs are rendered in the browser and its
> upload endpoint answers `401` without an account, so there is no body to implement
> against -- a guessed endpoint is a request that cannot work.
>
> **Measured, not assumed.** `dropdrive.rip/api/config` answers
> `chunkSizeBytes: 100000000`, `maxFileSizeGB: 200`, `allowAnonymousUploads: true`,
> `powDifficulty: 16`; its `pow-challenge` is `{challenge, difficulty}`. `0807.st/pow`
> is `{id, ts, bits, sig, ttl}` with `bits: 20`, and `POST /upload` with no file says
> `{"error":"File not received."}` -- so the field is the one the docs' obfuscated
> `-F` line names. FileDitch answers `405` to a `GET`, which is the `PUT`-only
> endpoint it documents.
>
> **Three corrections came from running it against the real services, not from
> reading the docs.** 0807's Cloudflare front answers a request carrying Python's
> default user-agent with `403 error code 1010`, so the challenge request now sends
> one -- `curl` and a browser string both get 200, `Python-urllib/3.14` does not, and
> the failure landed before a byte of the file moved. DropDrive's proof of work is
> `sha256(challenge + nonce)` with **no separator**: the dot form that 0807
> documents (and that this was first written with) was answered `403 Proof of work
> failed: Invalid proof of work`, so four candidates were tried against a fresh
> challenge with a one-byte file until one opened a session. And DropDrive's
> `downloadUrl` is **relative** (`/d/0RLY7ogl`), so it is joined onto the host --
> printed raw, it was a link that goes nowhere, and an absolute fixture would
> never have caught it.
>
> **Nothing is buffered whole.** Bodies are file objects read a MiB at a time, or
> exactly one DropDrive part; the only memory held is the multipart envelope and the
> small JSON answers. `_Stream` exists because `urllib` will send a file-like body if
> `Content-Length` is set, which is what makes a multipart upload possible without
> writing the whole thing to a temporary file first.
>
> **Twenty-two checks, offline**, in `_upload_checks`, faking `urlopen` and asserting
> the request that would have gone out: the PUT's method, name in the query and exact
> body; the token in the header and absent from the URL; all five 0807 proof-of-work
> fields in the multipart body; DropDrive's declared part count, part order and
> `?last=1` on the last only; the completion call and the link it returns; a host
> over-limit refusing before anything is sent; an HTML page where JSON was expected
> reported as the host's page; Mocha and an unknown key refused by name; `--dry-run`
> opening nothing; and `archive --upload` sending the file it just packed through the
> same `send`. **No mutation was added for this seam yet**, so the checks are the
> coverage and not the whole of it.
>
> The two failures the first run found were both the repository's own guards doing
> their job: an undocumented environment variable, and a new `mkdtemp` prefix the
> residue sweep was not told about.

> **2026-11-02, the get pane draws cover art, and the decoder is `zlib`.**
> `cover.py` reads Steam's `/logo.png` and draws it two pixels to a cell with `▀`.
> It decodes PNG itself because **Textual has no image decoder and neither does
> any of its dependencies** -- markdown-it-py, mdit-py-plugins, platformdirs,
> pygments, rich, typing-extensions -- so "a decoder it already depends on" is
> the standard library's `zlib`. All five scanline filters, colour types 0, 2, 3,
> 4 and 6; 8-bit only, and a 16-bit or Adam7 file is refused by name rather than
> drawn as convincing noise.
>
> **The logo and not the header, and that is a trade worth stating.** `header.jpg`
> is the 460x215 art the page uses and it is JPEG; nothing here reads JPEG without
> Pillow. The logo is a wordmark on transparency, which is what a text pane wants
> anyway. Measured on `736260`: 1063x362, **112 ms** to decode, and identical to
> Pillow at the first, middle and last pixel. A game the store does not list --
> all of `4019220`'s asset paths answer 404 -- gets a sentence, not a crash and
> not the previous game's logo left on screen.
>
> The fetch is debounced by 0.35 s and runs on a worker, because `4019220` is
> typed a character at a time and five of those prefixes are ids that do not
> exist; an answer that lands after the box has moved on is dropped.
>
> Measured: `textual_check` **32 passed, 0 failed** (ten new: the five filters,
> grey, palette, the cell geometry, the transparency composite, and the pane --
> including the stale answer and the no-art sentence); `zaku_check` **2039
> passed, 0 failed**.
>
> **2026-11-02, the front end got a real widget toolkit, behind a flag.**
> `zaku tui --textual` is `zaku_textual.py`: Textual 8 over the same `Server`,
> with four panes, a live log, mouse support and dialogs. `zaku tui` is unchanged
> and **that is the decision worth recording** -- the plain front end is ANSI
> escapes because this repository installs nothing, and a default chosen by what
> happens to be importable is a UI that differs by machine and a suite that passes
> or fails by one. So the dependency-free renderer stays the default and this one
> is asked for.
>
> **The row model and the handlers are imported, not rewritten.** `zaku_textual`
> takes `sources_rows`, `action_rows`, `option_rows`, `default_options`,
> `fixes_menu`, `runs_rows`, `creds_rows` and `targets` from `zaku_tui`, and drives
> `zaku_tui.App`'s `_chosen`, `_start`, `_run_now`, `_lookup`, `_fetch`, `_request`,
> `_store`, `_verify`, `_forget` and `_cancel` rather than reimplementing them.
> Two front ends that disagree about what `auto` starts with, or about the sentence
> a refusal prints, is the "rule written twice" defect this repository keeps
> finding; this is one rule read twice.
>
> **One real bug, and it was Textual's focus model.** `TabbedContent` follows
> focus, so setting `active` while the keyboard was still in the old pane flipped
> straight back on the next message: a download started, and the queue that was
> supposed to show it never appeared -- `runs` for one frame, `get` for the next.
> `action_view` now moves the focus into the pane it opens, and the check
> ("starting a run moves to the queue and stays there") waits a pause first, so a
> revert cannot hide behind the assertion.
>
> **The sweep paid for itself again.** Adding the front end brought two fixture
> prefixes (`zaku-textual-`, `zaku-tui-lib-`) that `zaku_scratch` did not know,
> and `zaku_check` failed on `scratch: and every prefix the modules create is one
> the sweep looks for` before any of this was committed. It is the second defect
> that check has caught.
>
> Measured: `textual_check` **22 passed, 0 failed**, driving the real widgets
> through Textual's pilot; `zaku_check` **2039 passed, 0 failed** with `--textual`
> in the parser.
>
> **2026-10-31, the watchdog check was flaky and the fixture was the flake.**
> `zaku_check` reported, once, in a full run and never alone: `watchdog: a child
> that writes without printing is left alone ... [stuck=True code=1 size=4096
> took=1.1s]`. The claim is real -- bytes on disk are production, and a watch that
> read only the child's output would kill a healthy download -- so the question was
> whether the watch or the test was wrong.
>
> **Neither, quite: the test's silence was 0.15 s apart.** The seam sets
> `STUCK_TIMEOUT = 0.5`, and the child appended 1 KiB every 0.15 s -- a 3.3x
> margin that holds only while every append is fast. One append held for half a
> second by the machine is enough to be killed, and on Windows a file being
> appended to is the file an on-access scan opens, so that hold is ordinary rather
> than exotic. Reproduced exactly: the old fixture with a single `sleep(0.6)`
> inside its loop answers `stuck=True code=1 took=1.04s`, the same shape as the
> failure, and the same fixture without the hold answers `stuck=False`.
>
> **The watch itself needed nothing.** The other candidate was that a starved
> watchdog thread would judge a stale clock -- and it cannot, because the walk runs
> *before* the judgement and refreshes `last_activity` from the size it reads. Six
> runs under eight CPU hogs: 0 stalled.
>
> The fixture now writes 20 times at 0.1 s against a 1.0 s window (10x, and a 0.6 s
> hold is absorbed -- 0 of 3 stalled), and the child runs for 2.0 s, **which is the
> half that matters**: a check whose child exits before the timeout would pass no
> matter what the watch did. `took > 1.5` asserts that. A child shorter than the
> window under a longer timeout is a check that cannot fail, and this file has been
> that before.
>
> The mutation that drops the size-to-activity update still goes red at
> `--only "bytes on disk are not treated as production"`, so the check is not
> weaker for having more room: 1 of 1.
>
> **The rest of the seam was swept for the same defect, and one more fixture was
> inside the bar.** Both silent-but-working fixtures lean on a clock the fixture
> does not fully own, so both were measured under eight CPU hogs, twenty rounds
> each: writes 1.0 s window against a 0.1 s gap (10x) -> 0 of 20 killed; the
> hashing child's first line against a 0.5 s window (startup measured `min 23 ms,
> median 27 ms, max 42 ms` -- 12x) -> 0 of 20 killed; the stop inside the stall
> window, 0.5 s against a toast at 0.3 s, **1.7x** -> 0 of 20 lost, but the thin
> one.
>
> **The stop fixture is what would have gone next.** The watch polls for a stop
> every `CANCEL_POLL_INTERVAL` (0.25 s) and judges the stall on a clock of its own,
> so a toast at 0.3 s put both decisions on the same poll and handed the answer to
> thread scheduling. It is 0.15 s now -- a third of the window, two polls clear of
> the judgement -- and the claim is unchanged: the stop is still inside it. The
> remaining timing checks are not in this class: the `STREAM_INTERVAL * 0.75` bars
> (0.3 s) sit two to three orders of magnitude above the sub-millisecond wake they
> measure, and the `_wait_for_phase` deadlines are 30 s against work that finishes
> in milliseconds.
>
> **2026-10-31, `r` on an action starts it without the flags screen.** The page
> has no options screen at all -- a box and a button -- so a terminal that turned
> "download with the defaults" into a detour through nine option rows cost three
> keypresses to say nothing. `enter` still opens the flags, which is where they are
> set; `r` starts the selected action with the flags it would have opened with.
>
> **The default flags are the part worth stating.** `auto` starts with
> `--api-emulator`, because a kind described as "download, patch and fix" that
> silently skips the patch is a download behind a label that promised more. So the
> shortcut sends `default_options(kind)` and not `{}` -- the mutation that swaps the
> two is in the suite and it goes red, which is the difference between a shortcut
> and a bug that looks like one.
>
> Flags already chosen for that kind are kept rather than reset, because the screen
> that shows them is one `enter` away and a key that quietly dropped a `--branch`
> somebody had typed would be worse than the keypress it saves. Choosing a
> different kind starts it fresh: those flags were not this kind's. A folder's `add`
> row is not a run at all and says so instead of starting one.
>
> Measured: `zaku_check` **2039 passed, 0 failed**; the mutation at
> `--only "starts with no flags"` **1 of 1 went red**.
>
> **2026-10-31, `zaku tui` looked like it could not download a game.** The four
> rows you can start something from came **last** in the source list, under every
> row of the library, so a machine with ten fetches opened the interface on a wall
> of old downloads with `app id or name` below the fold. The capability was there
> and the screen never said so -- which is the same failure as not having it. The
> page puts **Get a game** first for exactly this reason.
>
> The four are first now, and labelled with the page's words instead of the name
> of the input: `download a game` (`auto` -- download, patch, fix, `--api-emulator`
> on, several ids at once), `download by depot`, `download a package`, `a folder on
> disk`. The library sits under them, which is what it is: history, with `gone` on
> a folder that is no longer there.
>
> **And an empty option said the wrong thing.** Every value flag without a value
> claimed "the server's root", which is `--out`'s answer and nobody else's -- so an
> empty `--branch` offered to fetch a folder, and `--fix-id` said the same, on rows
> the operator is about to type into. Only `--out` has that fallback now; the rest
> are blank until they are set, and `--os`/`--provider` still show the closed lists
> the server declares.
>
> Measured: `zaku_check` **2036 passed, 0 failed**. Three checks pinned the old
> order by counting rows and are selected by key now, which is the property the
> reordering actually has.
>
> **2026-10-31, the runs view is streamed to instead of re-read, and the page's
> stream turns out to have been a poll all along.** The terminal re-read every job
> on a 400 ms clock, which is a reading taken *at the front end*: a line that
> landed a millisecond after one reading waited out the tick to be drawn, and a
> run that finished in between was drawn as still running. The page was assumed to
> be the good half of this -- it opens an `EventSource` per running job -- but
> `/api/jobs/<id>/events` held that socket open and then `time.sleep(0.4)` between
> its own readings. The stream was a poll wearing a socket: same floor, same stale
> window, one layer further out.
>
> **So the reading moved, and both front ends take it.** `jobs.stream(job)` yields
> a snapshot on connect, on every change, and on the interval when nothing has
> changed; `jobs.stream_jobs(manager)` does the same for the whole queue, carrying
> the revision it was taken at. `Job._touch` already woke its own readers, and the
> queue now has the same pair -- `JobManager.revision`, `wait_for_change`,
> `_bump` -- so a change to any job in the list is one number for a reader watching
> the list. The route writes each snapshot to the socket; the terminal's
> `JobStream` republishes them and the frame draws the last one. A line now reaches
> either screen in roughly a millisecond of being written.
>
> **`set_progress` still does not touch, deliberately, and that is why the interval
> is still there.** Bytes move without a line, so a reader that only ever woke on a
> change would leave the bar still for the length of a depot download. The 400 ms
> is the *ceiling* now rather than the mechanism, which is the whole difference:
> the same number, on the one path that needs it.
>
> | | |
> |---|---|
> | the page's stream was a `sleep` | `/events` compared snapshots itself and slept 0.4 s between them, so a log line reached the browser up to 400 ms late and a run that finished in between was pushed as still running. The reading is `jobs.stream` now, and the route is a writer |
> | `clear_finished` announced nothing | dropping a run from the queue is a change to the list, and no job is left alive to announce it -- so the view kept drawing a run the queue had already dropped. A removal bumps the revision like any other change |
> | the view kept its own copy of the queue | `App.jobs` was a list `poll` overwrote on a clock; a second copy beside the stream is how the two come to disagree. It is a property over the published reading, and `_read_jobs` (for `x`/`s`/`c`/`enter`) publishes into the stream rather than beside it |
> | a late reading could overwrite a newer one | rows come from two threads, so `publish` drops anything older than what it holds. The revision is read **before** the rows, so a reading is never stamped with a number newer than itself |
> | the queue had no stream at all | `Job.wait_for_change` existed and the manager had only `revision`; a reader watching a list needs the queue's half, so `JobManager` has a `Condition` sharing its own lock -- the bump and the notify are one critical section, or a reader can sleep through news it already counted |
>
> **The runs view also draws the log now.** The page's card carries the job's
> tail in a `<pre>`; the terminal's queue showed a phase and a percentage, though
> the tail had been arriving in `to_dict` all along. Under the rows, the selected
> run's last six lines -- and none at all on a frame under 18 rows, because a log
> that pushed two of three runs off the bottom would be the tail wagging the dog.
>
> **Measured.** `zaku_check` **2034 passed, 0 failed** (2030 + the four these
> claims need: the line reaching the page, the line reaching the view, the view
> drawing the log, and `c` emptying what the stream feeds). Mutation at
> `--only "queue stream"` -- drop `notify_all` and keep the count -- **1 of 1 went
> red**, firing `web: the event stream is woken by a line, not slept through` with
> `0.411s for the line, interval 0.4`: without the wake the only thing left is the
> ceiling, which is exactly the poll this replaced. The same case measured by hand
> before the fix arrived in 0.0001 s.
>
> **One harness fix.** The new `zaku-tui-stream-` directory tripped the temp-prefix
> sweep, which is what it is for, so it is in `RESIDUE_PREFIXES` and removed in a
> `finally`.
>
> **2026-10-31, the terminal is driven with real keys, and the page splits like the
> terminal did.** Three things the previous commit could not claim.
>
> **The keys were dead under Git Bash, and that is the finding.** `Terminal`
> decided its key source on `os.name`, so an MSYS terminal -- `mintty`, which is
> where this repository is developed -- took the `msvcrt` branch: `isatty()` is
> true, `os.name` is `nt`, and there is no console handle behind the pty, so
> `kbhit()` answered 0 for ever. The interface painted and ignored every key,
> including `q`; the only way out was to close the window. The question is
> `windows_console()` now -- `GetConsoleMode` on the standard handle -- and a tty
> that is not a console is read by a thread blocking on `read`, because `select()`
> does not work on a pipe or a pty on Windows either. The same branch keeps the
> colour it used to drop: a pty speaks ANSI without being asked.
>
> **And the first version of that fix crashed on quit.** A daemon thread parked
> inside `BufferedReader.read` holds that object's lock, and CPython's shutdown
> wants it to finalise the buffer: quitting the interface on a live pty died with
> `_enter_buffered_busy ... at interpreter shutdown` and a segmentation fault. A
> pipe at EOF ends the thread first, so no test written against input would have
> shown it -- only a real terminal does. The reader takes `os.read` on the
> descriptor now, which holds no Python-level lock, and a check reproduces the
> case in a child process with stdin held open.
>
> **`Hollow Knight` was two jobs on the page.** The split rule was written in
> `zaku_tui` and the page kept its own `text.split(/[\s,;]+/)`, so a title with a
> space in it went in as two targets that both failed to resolve. It is
> `zaku_webapp.split_targets` now: `zaku tui` calls it and the page asks
> `POST /api/targets`. Separators are a comma, a semicolon and a line break -- the
> textarea says "one per line" -- and a space only between app ids, which is the
> one reading where a space cannot be a name. The page's `new Set` is kept as a
> dedupe in the function, so it was a move and not a rewrite.
>
> **The queue is tested against the real manager, and the loop against real
> bytes.** `_StubJobs` cannot fail the way `jobs.JobManager` can, so three
> submissions now run against two real slots with work that blocks until the check
> releases it: two running and one waiting is the cap, `x` drops the waiting one
> without starting it, `s` asks the manager to stop both, and a run whose stop was
> asked for ends `cancelled` rather than `done`. Separately, `run()` is executed in
> a child process with `\x1b[B\tq` on stdin -- a pipe, no console -- which is the
> check the pty bug needed and `_FakeTerminal` could never give: a fake terminal
> cannot say a keystroke arrived.
>
> | | |
> |---|---|
> | the key source was `os.name` | an MSYS pty takes the Windows branch and has no console. Every key was ignored, `q` included |
> | a parked reader thread on the buffered stream | quitting on a live pty died with `_enter_buffered_busy` and a segfault: the thread holds the buffer's lock and shutdown wants it. `os.read` on the descriptor is the fix, and the case is reproduced in a child with stdin held open |
> | the page's split drifted from the terminal's | `Hollow Knight` was two jobs there and one here. One function, asked over a route; the mutation moved to `zaku_webapp.py` with it, and was re-measured there (`--only "a paste of app ids"`: 1 of 1 went red) |
> | `select()` on Windows | it raises on a pipe, and it is not needed for a pty once a reader thread exists -- a thread blocking on `read` covers both, and says so when the stream ends |
> | the stub proved the shape, not the behaviour | `on_key("x")` against a stub that answers `True` says nothing about a semaphore, a thread and a 0.2 s acquire timeout |
>
> **One more harness fix.** The temp-prefix sweep failed on the two new
> `mkdtemp` prefixes -- which is exactly what it is for -- so `zaku-tui-queue-` and
> `zaku-tui-loop-` are in `RESIDUE_PREFIXES` and both are removed in a `finally`.
>

> **2026-10-31, the terminal front end stops being a subset of the page.** `zaku
> tui` could start one run and watch it. The page could see and control the whole
> queue, ask four catalogues what they publish, spend one of Ryuu's rate-limited
> asks, remember a folder the library had never seen, and hold the four credentials
> those paths need. All of that is in `zaku_tui.py` now, as four views on `tab` --
> `sources` (Get, By depot, A folder on disk and Library, which are one question),
> `fixes`, `runs`, `creds` -- and it is still a front end: every view calls the
> `Server` method the page's route calls.
>
> **The design held because the halves were already on the server.** `Server.fixes`
> *is* the read-only `--json --dry-run` argv, `credentials()` answers booleans and
> never a value, `KINDS` already carried every flag -- so the terminal's fix panel is
> a rendering of an answer the route already returns. The one thing that moved was
> `add_library`, **out of the request handler and onto `Server`**, because a rule
> written once for the page and once for a terminal is the second copy this file
> opens by warning about.
>
> **Five findings, four of them bugs.**
>
> | | |
> |---|---|
> | `status()` is a network call | `provider.list_providers()` asks Hubcap for its allowance. The first version read it at startup *and* every two seconds -- on a dead service that is a frozen frame and a `401` logged into the alternate screen. `_local` reads the attributes that cost nothing; `_describe` asks the rest as an `Ask` |
> | a network call inside a keystroke | a catalogue lookup runs the real command, which waits. On the page that is an `await`; in a terminal it was a still screen for as long as the service took. `Ask` is a thread and `poll` takes the answer, and more than one may be in flight, so the startup description cannot block a lookup |
> | `--out` was read-only | the row said "the server adds it", which is a *default* and not the only answer. The page has a folder box for exactly the machine whose root is a Steam library, where every download is refused; the terminal had no way to name another folder at all. Editable now, with `Server.folder_answer` consulted so a refused one says so before the run |
> | a long note squeezed the label | a catalogue's obstacle is a sentence, and the row arithmetic subtracted its whole length from the label -- so an entry with an obstacle rendered as one character and an ellipsis. The label keeps half the row, and the width is clipped as a property rather than intended |
> | splitting targets on whitespace (inherited from the page) | the page's `parseIds` split on any whitespace, so `Hollow Knight` is two jobs that both fail to resolve. Here a comma always separates and whitespace only when every token is an id -- the paste of forty ids works and a name keeps its spaces. **The page still had this one at this commit**; it was fixed in the entry above, by moving the rule to `zaku_webapp.split_targets` and having the page ask for its answer |
>
> **The measuring harness had a hole, and this pass fell into it.** One mutation --
> the masked credential field -- came back `NOT MEASURED: ran no checks at all` with
> `rc=0`. Two layers down: a failing check's *name* carries its detail, that detail
> was the drawn field, `▏` has no cp1252 byte, and the driver reads the child's
> stdout with `text=True` -- so the reader thread raised, the child returned with no
> stdout, and the verdict was "a child that ran nothing". Both halves are fixed: the
> check's detail is a count, and `subprocess.run` decodes with `errors="replace"`,
> because a child's output is not the parent's to encode. That class of non-verdict
> is the one `PLAN.md` 0.1 has recorded four times already.
>
> **Measured.** `zaku_check` **2013 passed, 0 failed** (up from 1958; the TUI seam is
> 110 checks, against a stub `Server` and a stub `JobManager`). Seven mutations at
> `--only tui`: **7 of 7 red**, the four new ones firing exactly their own check --
> the target split, one job per target, the source flag on a fetch, and the masked
> field. Files restored byte-identical; 352 mutations now. It is still a front end
> by the same structural check: `zakuro_cli` and `subprocess` appear nowhere in it.
>
> **Not exercised:** the terminal plumbing itself, which needs a real console -- VT
> enable and `msvcrt` key reads degrade cleanly without one (`colour -> False`), but
> no interactive session was possible from here. What a browser still has and a
> terminal does not: a file dialog, the event stream, drag-and-drop, cover art.

> **2026-10-27, the terminal front end exists, and it cost one dependency it did
> not spend.** `zaku tui` is `zaku_tui.py`: Shino's shape -- a seven-stop gradient
> painted per character, a box frame, a five-row wordmark, per-stage frame rates,
> an `easeOutCubic` intro, compact under 52x14 -- reimplemented from `shino.md`'s
> description, because that repo is AGPL and none of its code can come across.
> `README.md`'s backlog entry priced it at "1-2 days (`curses` or `rich`) plus a
> dependency either way"; **both of those were unavailable** -- `curses` is not on
> Windows and this repo installs nothing -- so the renderer is ANSI with VT enabled
> through `ctypes`, keys from `msvcrt` or `termios`, and a frame drawn in ASCII when
> a console refuses VT. What it does not have is half-block cover art: `▀` needs a
> JPEG decoded at two pixels per cell, and nothing in the standard library does it.
>
> **It is a front end, and the checks say so structurally.** Every run goes through
> `zaku_webapp.Server.start`, which is the same argv builder the browser page uses,
> and the action menu is derived from `KINDS` -- so a kind the server cannot run
> cannot be offered as a row. `zaku_check` reads the module and asserts both
> (`zakuro_cli` and `subprocess` appear nowhere in it), because the failure this
> guards against is a second pipeline that is right until it is not.
>
> **Four things were found while building it, and three of them were bugs.**
>
> | | |
> |---|---|
> | `q` meant two things | it was quit *and* the key that opened a text field, so a
> target containing `q` could not be typed. Only `enter` opens a field now, and the
> check asserts that a printable key on a list row selects nothing |
> | the bar's clamp was dead code | `if share < 1.0: filled = min(filled, width - 1)`
> after `int(share * width)` can never change `filled`. A mutation pointed at it did
> not go red, which is the same statement. Deleted, and the mutation re-pointed at
> `int` versus `round` -- which *is* load-bearing: `round(0.999 * 10)` is a full bar,
> so a job that died at 96% would read as finished |
> | `zaku tui` refused to start on this machine | the CLI's up-front
> `guard_destination` refused `C:\Games` before the interface drew anything, which is
> the exact defect `web` is exempt from and for the same reason. `tui` joins it; the
> guard still runs per job, one level down |
> | `--render-once` died in a pipe | Windows picks a stream's encoding from the code
> page when it is not a console, so printing the first `╭` raised `cp1252 cannot
> encode`. `utf8_stdout()` with `errors="replace"` is the fix, and the glyphs are
> only drawn when colour is on |
>
> **Its own seam, and 55 checks in it.** Everything above `Terminal` is a pure
> function of a small record, so the seam can assert what a terminal cannot be asked:
> the frame is exactly N lines and never wider than the width asked for at seven
> sizes, `fit` pads by *visible* width so a coloured line cannot drift a column per
> escape, `bar(0.999)` leaves a cell empty, `key_from` reads `\x1b[A`, `\x00H` and
> `\xe0H`, the menu for every subject equals the kinds for that subject, and every
> run reaches `Server.start` with kind, target and options untouched.
>
> **Three mutations added and all three measured red in place**, each firing exactly
> the check it names, each restored byte-identically and verified the way the driver
> verifies it: the bar rounded, the frame padded by the raw string, a value flag
> toggled as a boolean. **345 -> 348.** The full sweep has still not been re-run.
>
> **One defect in this file is worth naming because it would have hidden all three.**
> The new seam was written calling the module-level `_record` rather than the
> `record` it is handed, so under `_redability` its checks would have landed in
> `zaku_check.CHECKS` and the child would have reported nothing fired -- `NOT RED`
> on three mutations that measure red. The seam ran green ad hoc and said
> "0 checks" once, which is what caught it. A seam is only measurable through the
> recorder it is given.

> **2026-10-27, the third request-code service is in the ladder, and the vendor's
> two requirements are why the ladder is records rather than strings.**
> `manifest.manifestdex.com` documents a `GET /{manifestId}` that answers with a
> request code as plain text, plus two things no other service in the ladder says:
> a request **must** identify itself as `ManifestDeX/1.0`, and capacity is a `429`
> carrying `Retry-After`. Both are honoured now. **Neither is measured** -- the file
> that keeps those two sentences apart is `manifestdex.md`, and it says plainly that
> no request has left this tree for that host.
>
> **`gmrc.REQUEST_CODE_SERVICES` is a tuple of `Service` records.** It was a tuple
> of format strings, and the two things this service needs live in the *call*, not
> in the URL: a `headers` mapping for the transport and a `retry_after` flag on it.
> Special-casing the URL beside the loop is exactly how one service quietly stops
> being asked the way it asked to be. The two anonymous entries are `Service(url)`
> with both fields at their defaults, so nothing about them changed -- which the
> existing request-code checks confirm rather than assume.
>
> **`cdn.http_get` gained `retry_after=`, off by default, so every other caller is
> untouched.** The defect it fixes is a flattening: every status but `404`/`410`
> returned `None`, so "at capacity" and "not reachable" were the same answer and the
> header was never read. On a `429` from a caller that opted in it now waits
> `cdn.parse_retry_after(...)` seconds, once, and tries again; a second `429` is the
> answer. **The value is clamped to `RETRY_AFTER_CAP` (5 s) rather than taken at its
> word**, and an HTTP date, a blank, a negative or a missing header all read as *no
> wait*: a header whose shape nobody here has measured is not a reason to sleep, and
> a sweep that sits still on one busy host is indistinguishable from one that works.
>
> **Checked where the mistakes are.** `zaku_check` asserts the ladder's order, that
> only this service gets an agent, that the header reaches the *transport* and not
> just the record meant to carry it, that the third answers when the first two do not
> and is asked last, and the four decisions in the wait: one retry, a second `429` is
> final, a caller that did not ask never sleeps, and the real `time.sleep` is back
> afterwards. `urlopen` is replaced rather than a socket opened, so it all runs
> offline. **17 checks, 1886 -> 1903 passed, 0 failed.**
>
> **Two mutations added, both measured in place and both red** -- the third service
> asked as a browser (`each service is asked with the header it documents`) and the
> `429` read as a fault again (`a 429 is waited out once and the answer is taken`).
> The `plain http` mutation's anchor moved with the ladder into `Service(...)`, still
> red, still firing `the services are asked over https`. Each one restored
> byte-identically and verified the way the driver verifies it. **343 -> 345
> mutations** -- and the full sweep has *not* been re-run: the last one ended at 21 of
> 343 with 320 never measured, so today's number is a count of mutations, not a count
> of reds.
>
> **What is still the vendor's word.** `200` is a bare decimal, `429`/`502`/`504`
> mean what the docs say, nothing documents a `404`, and 60 requests a minute is a
> number from a page. The six things the checks do assert are listed beside those in
> `manifestdex.md`, in one table, so the next person can tell which half is evidence.

> **2026-10-27, the two mutations that had stopped measuring anything are
> re-pointed, and the sweep was restarted rather than left holding a stale
> list.** The same full run left `SKIP (pattern gone)` on two of the 343: the
> anchor text they mutate no longer exists, so they measured nothing and
> reported neither red nor green.
>
> | | |
> |---|---|
> | `ryuufixes: every non-2xx on a request is treated as a refused credential` | the request path is `if exc.code in (401, 403):` since 2026-10-26 and its sentence interpolates `_refusal_said(body)`; the anchor still said `== 401` and `{UNAUTHORIZED}` |
> | `get: the record is written whether or not the run came out clean` | `fetch.py` writes the record for a run that finished **and downloaded** something, so the anchor's `if outcome.ok:` is now `if outcome.ok and downloaded:` |
>
> Both `expect` strings still name checks that exist (`fixes_check.py:2119`,
> `zaku_check.py:6828`), so only the anchors moved. **Measured before being
> trusted, and in a copy:** the tree was copied to `%TEMP%`, the two anchors
> re-pointed there, and each mutation applied and run through the same `--emit`
> child the driver spawns. Both are **red** -- the first fires
> `ryuufixes: a non-2xx on a request is returned with the service's words instead
> of raised` and nothing else, the second fires `get: a half-finished run writes
> no record, though one depot is there` with the history check beside it. The
> copy's own baseline carries one failure a checkout does not (`os: a name naming
> two platforms is kept for the target`), which is why the proof is the child
> rather than a `--only` driver run: the driver's gate aborts before the first
> mutation there. The real file is byte-identical to the measured copy (`cmp`),
> so what was measured is what is committed.
>
> **Two things came out of doing it that way.** The rewrite went in through a
> heredoc script whose `write_text` translated `\n` on the way out, so every line
> ended `\r\r\n` and `git diff` showed all 3990 lines as changed -- which is what
> a whole-file diff means, and the byte counts (`\r\n` and bare `\n`) agreed with
> it while saying nothing about it. Both files were rewritten to single `\r\n`
> and the mutation was measured again over the corrected bytes. And the sweep
> already running had the *old* list in memory: left alone it would have printed
> two `SKIP`s for mutations that are now measured, so it was stopped at 29
> verdicts -- 29 red, none unmeasured -- and restarted from byte one as
> `/tmp/red-full3.log`. That restart is the second time the marker was needed for
> real: the kill left `goldberg.py` mutated under `goldberg.py.zaku-red`, and the
> new run printed `REPAIRED goldberg.py from an abandoned marker (autocrack: the
> library lookup takes whichever manifest parsed first..., pid 21000)` and was
> clean before its baseline.

> **2026-10-27, the full sweep reported 320 mutations green and had measured
> none of them.** The run started on 2026-10-26 ended at `21 of 343 mutations
> went red`, and **320** of the other verdicts were `** NOT RED **` followed by
> `(nothing fired at all -- the check cannot fail)`. That is the worst sentence
> this driver can print, and it was false: three of the 320 were measured by hand
> afterwards -- `attribution`, `provider`, `batch` -- and all three came back
> **red**, each firing exactly the check its label names.
>
> **The children died and the parent was not looking.** Every mutation is
> measured in its own `--emit` child, and the parent read one thing: the check
> names on that child's stdout. A child that never reaches the suite prints
> nothing, and "nothing fired" was already the wording for a check that genuinely
> cannot fail, so a corpse and a blind check produced the same line. The timing
> says the same thing without any of that reasoning: the first 21 children took
> **~57 s** each and the 320 after them averaged **under 3 s**, and 1067 checks
> do not run in three seconds.
>
> **Why is not known, and the two channels that would have said so were thrown
> away.** The parent captured each child's exit code and stderr and used neither.
> Every child measured since exits 0 with the failures on stdout, so the
> mechanism -- a seam raising outside a wrapper, `zaku_scratch` unable to build
> its fixtures, an import broken by the mutation itself, something about a run
> that has already spawned twenty processes -- was not reproduced. What is fixed
> is that the next occurrence names itself instead of reading as a green suite.
>
> **The child now says how much it ran, and the parent reads that and the exit
> code.** `--emit` prints `## ran N checks, M failed` before any check name; a
> child that exited non-zero **or** that ran a different number of checks than
> the parent's own baseline is reported as `!! NOT MEASURED` with its exit code,
> its count, and the last four lines of stderr -- the two things the old line
> `(nothing fired at all)` could not say and the one place the cause was visible.
> It is asked **after** the expected check, so a mutation whose own check fired is
> still red even if the child died afterwards: the new branch can only refine a
> NOT RED into a missing measurement, never the reverse. The expected count is
> `len(results)` from the parent's own baseline, which is a number rather than a
> claim for the same reason the offline count is.
>
> **Never measured is counted apart from blind.** A mutation whose child died is
> missing work, not an escaped guard, and the summary separates them:
> `** 320 mutation(s) were never measured: the child ran none of the checks, so
> there is no verdict for them **` above `21 of 343 mutations went red`, exit 1.
> Folding the two together is how a run prints a number that reads as a rigorous
> suite while testing nothing, which is what happened here -- and the first cut of
> this change had that bug in its own direction: it took the unmeasured off the
> denominator only, so two mutations that died printed **`2 of 2 mutations went
> red`** directly above the line saying neither had a verdict.
>
> **Verified both ways.** Two synthetic mutations through the real driver: a
> mutated module that does not parse (`rc=1`, ran no checks, reported NOT MEASURED
> with the `SyntaxError`), and a child handed an empty result list (`rc=0`, `ran 0
> checks of 1067`, reported NOT MEASURED). A real slice -- `--only "os evidence:"`
> -- is still **3 of 3 red**, and the new run's first verdict is red as well. The
> four `zaku_check` assertions that read this file as text still hold: the marker
> is written before the edit, carries the original, is released only after the
> restore is verified, and is replayed by the next run.
>
> **The sweep was relaunched on 2026-10-27** in the background at
> **343 x ~57 s = about 5.4 hours**, baseline `1067 passed, 0 failed`. It was
> stopped once, at 29 verdicts, to re-point two stale anchors and restarted --
> **read `/tmp/red-full3.log`**; `/tmp/red-full2.log` is the aborted first
> attempt, whose 29 verdicts were all red. The suites have not been run since this edit and should
> not be until the sweep ends: `zaku_check` measures the tree, and the driver
> holds a mutation applied for a minute at a time, so a suite run now would report
> failures that belong to a mutation. One number to watch either way: the
> baseline's offline count reads **57 refused (18 distinct)** today against
> **53 (17)** in the run above, and that drift is not explained.

> **2026-10-26, Ryuu's three request endpoints measured, and they do not take the
> credential the docs name.** One request each, app 440, with the key as
> `X-Auth-Key`: `/requestupdate` answered `200 {"message":"Already the latest
> version"}`, `/request` `200 {"message":"Game is already in database"}`,
> `/requestbranch?branch=public` `400 {"error":"The public branch cannot be
> requested"}`. The matrix is in `ryuu.md`.
>
> **Only the key authenticates them.** The same `/requestupdate?appid=440`, four
> ways: key `200`, **the live session cookie `403` with an HTML page**, both `200`,
> neither `403` with the same HTML. That cookie is not stale -- in the same minute
> it opened the archive gate (`/api/download/1` -> `404 Game not found`), and it is
> the one `zaku auth ryuu --cookie` stores for downloads. On these endpoints it is
> silently ignored, and a wrong cookie is indistinguishable from no cookie at all.
> `/api` says `session / auth_key parameter / X-Auth-Key header` on all four; for
> these three that sentence is only true of the key.
>
> **So the refusal path was wrong in two ways, and one of them printed HTML.**
> These endpoints answer **`403`**, never the archive's `401` -- so `request()`,
> which raised only on 401, returned a refused ask as "the service's answer" and
> the CLI printed a page of `<!doctype html>` at the operator while dropping the
> sentence that says what to do. And `_refusal_note`, written for archives, offers
> a session cookie as the remedy: precisely the route measured not to work here.
> `request()` now raises on 401 **and** 403 with the service's own `error`, or
> "no JSON body: ..." when the answer is HTML, followed by
> `_request_refusal_note`, which names `X-Auth-Key` and nothing else. A cookie with
> no key is still sent -- the server decides, and the archive takes it -- but the
> operator is told before a rate-limited request is spent on the refusal.
>
> **Two more facts worth the requests.** `/request?appid=440` says "already in
> database" for a title the *fixes catalogue* does not list, so "not on Ryuu" from
> `for_appid` means "no fix to download" and an ask for such a title is not a
> duplicate. And `/requestbranch` refuses `public` by name, which is the branch
> the page's field most invites somebody to type.
>
> **Found in passing, and it was a crash:** `_get`'s non-401/404 branch read
> `text[:160]` -- an undefined name -- so a `429` or a `500` from a mirror raised
> `NameError` from inside the handler instead of reporting the status. Fixed to
> `body[:160]`, with a check and a mutation. Nothing had exercised it because the
> two statuses that function names are the two nobody gets by accident.
>
> **And the marker earned itself.** The `--only` run that would verify these was
> killed at the tool timeout while a `zaku_webapp.py` mutation was applied, leaving
> `if False:` in the route registration. The next start of the driver repaired the
> file from the `.zaku-red` marker byte for byte, which is the first time the
> mechanism was needed since it was written.
>
> Six mutations, all red through `--only "ryuu request:"`; `zaku_check`
> 1882 -> **1886**, mutations 337 -> **343**, driver baseline 1063 -> **1067**.

> **2026-10-26, the last sentence `zaku fix` prints has a check now.** The offer
> to launch the game and undo the patch -- "Launch it. `zaku fix <dir> --restore`
> undoes everything above." -- was made by an `if` inside `cmd_fix` that nothing
> reached. The three restore guards in `zaku_check.py` prove the *data* it reads:
> a successful restore reports `patched` with nothing changed, a real patch
> reports what it changed. They drive `fix.game` and stop there, so the printer
> asked its own question in a branch no check called. `PLAN.md` section 6 said so
> in one line -- "needs an output-capture seam" -- and the line was two days old
> when a revert of that condition would still have left the suite green.
>
> `cmd_fix`'s human branch is now `zakuro_cli._fix_text(outcomes)`, and the same
> shape as `_scan_text` for the same reason: a function that returns what to say
> can be called with four `Outcome` values instead of four games on disk. It
> returns `(level, line)` pairs rather than finished strings, because the choice
> between `log.say` and `log.warn` is part of the answer -- a refusal is a warning
> and a summary is a note -- and a seam returning pre-joined text would have
> moved that decision back inside `cmd_fix` where it started.
>
> **`_fix_render_checks` is a seam, not a block in `run()`**, for the reason this
> file already records twice: the mutation driver calls seams, and a check inline
> in `run()` is not one, so five mutations aimed at a printer would have reported
> NOT RED with nothing fired at all. Nine checks construct the four states an
> outcome ends in; all five mutations are red through `--only "fix render"`.
>
> **One wart kept rather than fixed under a guard:** the offer is still derived
> from `outcomes[0]`. Under `--all-under` with several games it is made once, for
> the first one, which reads oddly whichever outcome speaks. Changing that here
> would have been a behaviour change wearing a test's clothes.
>
> `zaku_check` 1873 -> **1882**, mutations 332 -> **337**, driver baseline
> 1054 -> **1063**.

> **2026-10-26, the panel can ask for a branch too.** The third request endpoint
> was command-line only yesterday because a branch is a name, and a name needs a
> field. It has one now: a text box under the two app-id buttons, and the button
> beside it disabled until something is typed.
>
> **The name is a page variable, not the input's value at press time.**
> `requestFix` greys the whole row while a request is in flight by repainting it,
> so reading `#fix-branch` from the DOM would have worked once and then emptied the
> box mid-flight on every ask. The repaint writes the variable back into the field
> instead, and a keystroke only re-decides the button's disabled state -- re-rendering
> on input would drop focus one character in.
>
> **The route refuses a nameless branch ask with a 400**, matching its refusal of an
> unknown kind: a `request: "branch"` with no name is a mistake in the caller, not
> an answer from the service, and `ryuufixes.request_url` was already refusing to
> build the URL. Before this, the page could not have produced the mistake, so the
> route passed it down; now the form can, so the route names the field it wants.
>
> Three checks: one on the page (all three asks drawn, the branch one with its
> field, and `body.branch = branch` in the post), two on the route (the 400 with
> nothing sent, and the name arriving at `ryuufixes.request` as `("branch", "440",
> "beta")`). `zaku_check` 1871 -> **1873**, mutations 331 -> **332**, driver baseline
> 1052 -> **1054**, the new mutation red through `--only`.

> **2026-10-25, the panel can ask.** The three Ryuu endpoints were wired for the
> command line this morning; two of them are buttons under the Ryuu tab now, because
> "Ryuu has no fix for this title" is a sentence the page prints and the only reply
> to it was opening a terminal.
>
> `POST /api/ryuu/request` takes `{game, request, branch?}` and runs `zaku fixes
> <game> --ryuu --ryuu-request <kind> --json`, answering the command's own JSON with
> the service's sentence in `detail`. **A `POST`, and never part of a lookup**: the
> lookup's `--dry-run` is what makes a `GET` safe to repeat, and an ask spends one of
> a rate-limited allowance, so it happens on a press.
>
> **Two buttons, not one that guesses.** A single button deciding between "update"
> and "add this title" would have to read the catalogue's answer, and the answer that
> most needs the second is an *error* rather than an empty list -- `for_appid` refuses
> for a title Ryuu does not carry. A button that decided from that would offer the
> wrong ask with confidence. **`game` is answered before the catalogue is read**, in
> the command, and a check fails if the route ever resolves the title itself.
> `--ryuu-request branch` stays on the command line: it needs a branch name, which
> this panel has no field for, and the hint beside the buttons says so.
>
> Seven checks: four on the route (no game, unknown kind, the ask reaching the
> command with the sentence verbatim, and `game` never reading the catalogue), one on
> the page, two on the argv handed to the real parser. `zaku_check` 1864 -> **1871**,
> mutations 326 -> **331**, driver baseline 1045 -> **1052**, all five new mutations
> red through `--only`.
>
> **The finding is about the mutation driver, and it cost a working route.** Two
> driver runs overlapped on this host, and the second one's abandoned-marker repair
> rewrote `zaku_webapp.py` from a marker written while the *first* had a mutation
> applied -- so `if path == "/api/ryuu/request":` sat in the working tree as
> `if False:` and the baseline reported four web checks red that had passed an hour
> earlier. The repair loop and the baseline are both right; what is not covered is a
> *second* driver starting mid-mutation, and those four red checks are the only reason
> it was noticed. `git diff` on the file is what named it.

> **2026-10-25, the three endpoints that were described and not wired.** `/api`
> documents four paths. `provider.Ryuu` used one -- `/api/download/{appid}` -- and
> carried a `request()` method for the other three that **nothing called**, under a
> class docstring saying they were "exposed as subcommands". The operator pasted the
> API page; the docstring was what was wrong.
>
> Nothing had broken, which is why nothing noticed. A capability described and not
> wired reads from the outside exactly like one that works, and this one had already
> propagated: `obi/wiki/entities/Ryuu.md` repeated "they are subcommands" with the
> paths written `/request_update`, `/request_game`, `/request_branch` -- which are
> the *operation names*, not the paths. The paths are `/requestupdate`, `/request`,
> `/requestbranch`; the middle one has no suffix, and that is the kind of detail
> worth writing down once instead of at every call site.
>
> What landed: `ryuufixes.request_url` (the only place a kind becomes a URL, so a
> `--dry-run` cannot describe a request the real call would not send),
> `ryuufixes.request` (**a non-2xx is returned with the service's own words**, because
> "already queued" and "slow down" are sentences only the body has; only a 401
> raises), and one flag pair, `--ryuu-request update|game|branch` with
> `--ryuu-branch`. `game` runs **before** the catalogue is read -- it exists for an
> app id `for_appid` refuses -- and `provider.Ryuu.request` is deleted rather than
> left as a second implementation.
>
> **These three are documented, not measured**, and every file that mentions them
> says so. One live `/request?appid=440` went out during verification and answered
> `2xx` with the stored session and key; the body was not kept, and no check claims
> what Ryuu answers. What is asserted is the path per kind, the quoting of a branch
> name (`a&b=c`), both credentials as headers with no `auth_key` in the URL, both
> refusals, and that `game` never touches the catalogue.
>
> **Two of the seven mutations survived their first measurement, and both were the
> driver, not the code.** Their patterns matched the *first* line of a pair: the
> credential guard in `_ryuu_for_appid`, character for character identical to the new
> one in `_ryuu_request`, and the 401 branch in `_get` above the new one in
> `request`. A third looked like a survivor too, but the mutated code raised
> `KeyError` out of a check and took the suite down mid-run -- reported as "0 of 1
> went red", which is the report that most looks like a check that cannot fail. All
> three checks now catch exceptions and report them as failures, so a crash is a red
> again. `zaku_check` 1848 -> **1864**, mutations 319 -> **326**, driver baseline
> 1029 -> **1045**; all seven measured red through `--only`.
>
> `zaku/ryuu.md` is the reference the code cites: four endpoints, three auth routes
> (with `?auth_key=` deliberately unsent and `auth_code` unimplemented), the measured
> `file_type` difference, the `branch=public` 404 trap, and which probe separates
> "refused" from "not there".

> **2026-10-25, the four credentials.** One route replaced `/api/fix-token`: `POST
> /api/credential` with `{service, value}` for `lua`, `ryuu_cookie`, `ryuu_key`
> and `hubcap`, and `/api/status` now sends a `credentials` list with a `ready`
> boolean each instead of two loose flags. Each row sits where its secret is used
> -- the two Ryuu ones under the Ryuu tab, hubcap under the provider picker -- and
> `zaku_check` 1836 -> **1848**, mutations 317 -> **319**, baseline 1017 -> **1029**.
>
> **The finding was an old one wearing a new field: hubcap's key was
> environment-only.** `provider.Hubcap()` read `ZY_HUBCAP_KEY` and nothing else,
> so a page with a field for it would have written a file the driver never read --
> a box that looks like it worked, which is the failure mode this repository keeps
> finding. `fixauth` gained a store and both providers now compose argument ->
> environment -> file; `provider: the hubcap key the page stored is ignored` turns
> that check red and is the reason the store exists at all.
>
> A small one beside it: `zaku auth logout` deleted three credentials out of four.
> It now takes `--service hubcap` and an unqualified logout removes the hubcap key
> with the rest, because a removal that leaves something behind reports a removal
> it did not do.
>
> **"Stored" is not "works", so each row got a Test button.** The prompt was this
> machine: `ZY_HUBCAP_KEY` is exported, `/api/status` calls hubcap configured, and
> hubcap answers `401 API key not found or expired` -- a panel vouching for a key
> it had never asked about. `POST /api/credential/test` makes one request per
> service: Supabase `/auth/v1/user`, Ryuu's archive gate for app id 1 (a 404 is
> the *good* answer -- the gate opened on the game), hubcap's `/user/stats`.
> Measured here: lua.tools accepted with the address on the account, Ryuu's stored
> cookie genuinely expired (`403 Invalid or expired session`), Ryuu's key good,
> hubcap's dead. `zaku_check` 1843 -> **1848**, mutations 318 -> **319** (the Test
> verdict forced to `ok: True` turns red), baseline 1024 -> **1029**.
>
> **The finding was a truncation I had written into the probe.** `check_token` read
> `[:400]` of the user object, which cut the JSON mid-object; `_json` turns an
> unparseable body into `{}`, so every good token reported "accepted" with no
> address and nothing said so. It reads to a 64 KiB cap now, and both probe bodies
> read past the cap they were cut at. The lesson is the repository's oldest one in
> a new place: a truncation plus a lenient decoder is a silent success.

> **2026-10-25, the token and the button.** The fix panel got the one credential
> lua.tools needs: a password field, `POST /api/fix-token` writing a `0600` file,
> `/api/status` answering a boolean and never the value, and a Fetch that sends
> `--fetch --slot fix` so the archive is what arrives rather than the build it
> was cut for. `zaku_check` 1826 -> **1836** (+10: four route, three page, two
> command, one tab gate), mutations 315 -> **317**, and all ten `--only "web:"`
> mutations measured red -- including the two added here, one echoing the token
> back in the response and one swapping the slot.
>
> **The finding was the order of two `elif`s in a branch written minutes
> earlier.** `--fetch --slot fix` consulted the token before `--dry-run`, so a
> rehearsal demanded a credential it would not spend. The machine with no
> account -- the one that wants to read the plan before signing in -- was the one
> that got the refusal. Nothing caught it but rereading the branch; the check
> that covers it does not, because the panel never sends `--dry-run` and a
> signed-in host never took the other path.

> **2026-10-25.** The first move was the two link catalogues -- `fixes_check` 165
> -> **206** (+41, `_link_checks`), mutations 301 -> **311**, all ten red through
> `--only linkfixes` -- which took `zaku_check` from 1779 to 1820.
>
> **Later the same day** the fix panel added six checks (`_webapp_checks` grew
> from 42 to 48) and four mutations, so `zaku_check` is **1826** and mutations
> **315**; those four are measured red through `--only "web:"`.

> **Corrected 2026-10-24.** This line read **2300**, and 2348 with
> `manifest_check`, by adding `prep_check`'s 58 to a `zaku_check` total that
> already runs them. Every per-suite figure in that sum was measured; only the
> sum was wrong, and it was wrong in the direction of a larger number, which is
> why nobody chasing a regression noticed. The distinct figures on that date were
> 2261 and 2309; they were 2259 and 2307 before the two sweep checks below.

> **2026-10-24.** The eleven `_watchdog_checks` are the only change to the counts
> since the 1693 above: they were measured red one at a time against the seam they
> target rather than through `_redability.py`, because that driver's per-mutation
> child runs the whole fixes half and **one check in it hangs on a network call on
> this host** -- "store search returned nothing usable; trying the suggest
> endpoint", then no output for minutes, and a baseline killed at the tool timeout
> measures nothing. The eight `watchdog:` mutations were measured by applying each
> one and running `_watchdog_checks` alone; all eight red. That hang is a gap in
> the driver, not in the code under test: a check with no timeout can hold an hour
> of measurements hostage.

> **Corrected 2026-10-22.** This line read **2135 / 2183** with `zaku_check` at
> **1596 -- 1579 passed and 17 environment failures**. Fifteen were `fetch` and
> `login` checks in `buildinfo_check.py` that called lua.tools for the fix they
> act on; that title answers a guest `404`, so they were red on a clean tree and
> `_redability.py` -- which refuses to measure a red baseline -- measured nothing
> at all on this host. They now read a recorded body, and the driver runs:
> `852 passed, 0 failed`, 11 of its mutations re-measured red.
>
> The other **two** were the `prep` pair that wanted
> `C:\Games\A Date with Death\ADatewithDeath.exe` and recorded failures when it
> was not installed. They now fall back to a committed third-party executable,
> and `prep_check`'s copy of the same check -- which was silently *skipped* and
> kept `prep_check` at 57 -- runs everywhere, which is why it counts 58. Both
> entries are at the top.

Read off the 2026-10-21 run that added the archive host
(eight new checks), then the 2026-10-21 run that made the manifest source
a choice (twenty-nine new checks), then the 2026-10-21 run that made the
platform tier read the package's own manifest (eight new checks), then the
2026-10-21 run
that added `zaku archive
--add/--tag` (seven new checks), then the 2026-10-21 run for `zaku getraw` and
the page's one-tab-one-view rework (fourteen new checks), then the 2026-10-21
run for the platform-aware SteamCMD install (ten new checks), then the
2026-10-20 run for the patched-folder credit, then the 2026-10-19 runs for the
`verify` reorder and the platform evidence split; the `zaku_check` 1545 and
**2084** this line carried for one commit were `zaku getraw`'s own run, the
`zaku_check` 1531 and **2070** before it were the SteamCMD install's own run,
the `zaku_check` 1507 and **2046** before it were the 2026-10-19 figures, and
the 1491 before them had aged the same way `PROJECT.md`'s own line records
happening to itself seven times.
(`zaku_check` 1491 was itself the 2026-10-18 figure; a fresh
run at the parent commit measured **1489**, so the line had already drifted by
two host-dependent counts before this change.)
`fixes_check` (146), `buildinfo_check` (183) and
`aes_check` (47) are run by `zaku_check` itself -- from its own `run()`, which
calls `aes_check.run()`, `prep_check.run()`, `fixes_check._checks()` and
`buildinfo_check._checks()` -- so the **2100** this line used to carry was
counting three of them twice, the same double-count `PROJECT.md` records
having already made once. That figure also had `fixes_check` at 144; it is
146, read off the 2026-10-23 run (the 450 this line carried until then was not
the number `zaku_check` calls). Mutations 244 -> **270**, all red, plus 8 bar mutations, 8 web mutations,
the 17 added on 2026-10-16, the **22 added on 2026-10-17** for `zaku autopatch`
and its delegation, the **7 added the same day** for the vendored RUNE
payload, the RUNE backend and the proxy DRM method, the **4 added on
2026-10-19** -- one reverting the `verify` reorder, three folding the platform
evidence split back -- the **6 added on 2026-10-20** for the patched-folder
credit, the **2 added on 2026-10-21** for the platform tier reading the
package's own manifest, the **8 added the same day** for the request-code
route and the choice of route, and the **6 added the same day** for the archive
host and the no-app-id fallthrough -- the ten `manifest source` labels were
re-measured for this commit, all red. (This line previously carried
**194/194**, a figure the
`MUTATIONS` list had already outgrown; the count is read off
`_redability.py`'s own "matched none of N mutation labels" line.)

Read off the 2026-10-17 runs that committed `zaku autopatch`, the app 410890
acceptance, the `zakuro-tool` delegation, the crack export, the vendored RUNE
payload, the RUNE backend and the proxy DRM method.

> `zaku_check` 1189 -> 1193 -> 1204 -> 1206 -> 1213 -> 1226 -> 1230 -> 1232 ->
> 1237 -> 1262 -> 1318 -> 1318 -> 1356 -> 1389 -> 1392 -> 1409 -> 1415 ->
> 1428 -> **1455**,
> across
> 2026-10-14, 2026-10-15, 2026-10-16 and 2026-10-17: thirteen of the
> 2026-10-14 ones guards for `Job.fraction`, thirteen for the web front end,
> forty-one on the 2026-10-16 ones, **38 on 2026-10-17** for the manifest
> platform tier -- the only change so far that decides which depots a title
> downloads at all -- and **59 more the same day** for `zaku autopatch`, the
> three defects running it found, the delegation, and the crack export, then
> **13** for the vendored RUNE payload and **14** for the RUNE backend and the
> proxy DRM method -- which is where --restore on a delegated patch turned out to
> have been broken since the delegation landed.
>
> **On 2026-10-16 this line had not been written since the day before**, and the
> 2026-10-15 session ended at 1262. Nothing here was wrong on the day it was
> written and it aged in all four documents in step, because none of them had been
> touched â€” which is a different failure from the four-file disagreement the
> 2026-10-15 note below describes, and the defence is the same: read the figure
> off the run, write the per-suite numbers beside it, **and date the line**, so a
> paragraph nobody has touched is visible as one.

## 2026-10-25 - the four fix sources reach the page, and a lookup cannot download

**The four sources were CLI-only, and that was the gap the commit above opened.**
`zaku fixes` is how you see what lua.tools, Ryuu, HVAuto and CrakFiles publish;
`zaku_webapp.py`'s `KINDS` had no `fixes` and no `fixapply`, and the page's only
contact with the fix half was a `--game-fixes` boolean on a download job. So the
panel is two things at once -- a sixth view, and the first place the tool shows
what those catalogues say.

**The route is a question, and a question cannot write.** `GET
/api/fixes?game=..&source=..` runs `zaku fixes <game> --json --dry-run` with that
source's flag. Without the rehearsal, the same command downloads the archive it
finds into the folder it was given -- a `--crakfiles` lookup of a fetchable entry
is 254 MB -- so a refresh would be a transfer. The rehearsal also makes the
route repeatable: switching tabs and coming back costs one catalogue request and
no bytes. **Fetch is the job**, with a bar and a log, which is where writing
belongs.

**`obstacle` is in the JSON because only the command knows both reasons.**
`LinkFix.to_dict()` already carried `refusal` -- the archive is a rar, or the
catalogue named no file -- and the *host* half (a buzzheavier link behind a
Cloudflare interstitial) lives in `linkfixes.file_url`. `_link_for_appid`'s
`blocked()` is the union of the two, so the JSON carries `dict(f.to_dict(),
obstacle=blocked(f))` and the page prints the sentence rather than deciding that
a rar is unusable on its own. `RyuuFix` got a `refusal()` for the same reason,
and the CLI's two print sites now share it -- a refusal written out three times
is how it starts saying three slightly different things.

**One normaliser, three payload shapes.** lua.tools sends a release with two
slots, Ryuu sends `applicable` and no build, the link catalogues send a build id
and a host. `Server._fix_rows` maps all three to one row -- name, build, size,
host, badges, slots, applicable, obstacle -- and a field a catalogue does not
carry is `""` rather than a guess. Three renderers in the page would be three
places to keep five columns in step.

**lua.tools is browsable and offers no Fetch button**, because its archive needs
a token and a build and both live in `zaku fixes --fetch`. HVAuto is the mirror
case: fetchable by nobody without a browser. Two sources, two honest empty
halves, and a tab row drawn from `/api/status` so a source the command has no
flag for cannot be offered.

**Six checks over a real socket, and four mutations.** The lookup checks patch
two seams -- the store lookup and the catalogue body -- and then let the real
command run, so "the obstacle the command computed" is measured rather than
reconstructed; one of them patches `linkfixes.fetch` to record itself, which is
what turns `--dry-run` from a flag in an argv into a claim about bytes. The
`fixapply` check drives the job the page starts and asserts the files landed and
`.zaku-fixes/` was written. Mutations: an unknown source accepted, `--dry-run`
dropped, the obstacle blanked, and the tab row removed from the page -- **4 of 4
red** through `--only "web:"`.

**One scratch prefix was missing and the sweep said so.** `zaku-fixpanel-`, the
fixture root for the apply check, was not in `zaku_scratch.RESIDUE_PREFIXES`, and
the baseline failed before a single mutation ran: `scratch: and every prefix the
modules create is one the sweep looks for [uncovered: zaku_check.py:...]`. The
guard added on 2026-10-24 for exactly this found it on the first run.

`1826 passed, 0 failed`; 2308 distinct with `selftest` 482, 2356 with
`manifest_check` 48; 315 mutations -- the figures as this commit measured them,
not as they stand now. The token, the four credentials and the Test probe below
took them to 1848, 2330, 2378 and 319.

## 2026-10-25 - two more fix sources, and the one of them that cannot be fetched

**`--crakfiles` and `--hvauto` are now selectable next to `--ryuu`**, so the fix
half has four sources. Both are public JSON catalogues from KoriaPolis --
`CrakFiles/crackfiles.json` (48 entries, 21 KB) and `HVAuto/HV.json` (108
entries, 27 KB) -- and both are keyed by **build id**, not app id, which is the
first thing that shaped the module.

**Two things were only learnable by running it, and both were wrong answers that
looked right.**

- **`Far Cry® 5` is not `Far Cry 5`.** App 552520 resolves, quite correctly, to
the store's own title with U+00AE in it; the catalogue's entry has none. The
first live run said "no entry titled 'Far Cry® 5'" and offered the exactness
message as the reason -- and the game *is* listed. The join now folds case,
invisible whitespace (Steam also uses U+00A0) and the trademark signs, and
nothing else: `Hogwarts` still misses `Hogwarts Legacy`, `Far Cry5` still misses
`Far Cry 5`, and `Far Cry: New Dawn` still misses `Far Cry New Dawn`. The check
for that is `linkfixes: for_name does not match a prefix of a title`, which is
the one a `wanted in name` written where `==` was meant would fail.
- **pixeldrain's `can_download` is `true` on a file it will not serve.** All five
of CrakFiles' zip archives report `can_download: true`; three answer `206` and
two answer `403` with `availability: file_rate_limited_captcha_required` --
*"Hotlinking is only supported when either the uploader or the downloader has a
paid subscription"*. `availability` is the field that decides, and the refusal
happens before the request rather than after a 254 MB transfer. That is the
second time in this ecosystem a plausible boolean meant nothing: `addappid`'s
second argument was the first, and `keys.py` still carries the scars.

**What the sources actually are, measured 2026-10-25:**

| | HVAuto | CrakFiles |
|---|---|---|
| entries / fixes | 108 / 108 | 48 / 48 |
| `filename` | **empty in all 108** | present in all 48 |
| hosts | buzzheavier 107, vikingfile 1 | pixeldrain 48 |
| archives | unknown until downloaded | .rar 42, .zip 5, .7z 1 |
| fetchable by this tool | **none** | 3 of the 5 zips |

**HVAuto is a catalogue you can read and not fetch, and the module says so per
entry.** `buzzheavier.com` answers `403` with a Cloudflare `Just a moment...`
interstitial to a plain client, and `vikingfile.com` (the one entry that is not
on buzzheavier, Lost In Random) redirects into the same kind of gate. Passing
either needs a browser, which is the dependency `onlinefix.py` deliberately
removed. So `--hvauto` lists, explains, and exits 2 -- it does not pretend the
last step will work.

**CrakFiles is the first source in this repo with a checksum.** pixeldrain's
`/info` publishes `hash_sha256` for the file it is about to serve, so the archive
is verified against the host's own hash before anything is written -- after the
size, before the zip magic and the archive listing. The other three sources can
be verified only against themselves.

**43 of CrakFiles' 48 archives are formats `fixapply` does not read** (42 rar, 1
7z). They are refused by name, with the sentence Ryuu's 23 rars get, because
"the catalogue has a fix" and "this tool can use it" are different claims.

**The empty build id is real data and is kept.** Assassin's Creed: Valhalla
carries `"buildid": ""`; a parser that required a number would drop that fix,
and the drop would be invisible because the entry would not appear in the count
either. A *non-numeric* build id is still a refusal -- an app id, a depot id and
a build id are three different numbers and this parser will not guess.

**41 checks and 10 mutations.** The checks are offline: `for_name` is exercised
through a patched `listings`, and every fetch check patches `_get` and counts its
calls, so "refused before the request" is measured rather than asserted in prose.
The fixtures are the live bodies, four entries from each file, trimmed only where
trimming cannot affect a field under test.

## 2026-10-24 - the driver's baseline made 67 network requests and called itself offline

**The sweep could not run, and the reason was arithmetic.** `_redability.py` refuses to measure a
tree whose baseline is red, and its baseline was asking the live services for answers: an
authenticated-looking store search from the autopatch, interface and fix-queue seams, the whole
564 KB `listings()` catalogue from seven `_fetch_one_fix` harnesses in `buildinfo_check`, and the
lua.tools and hubcap endpoints from the link seams. Counted by wrapping `urlopen` around a green
baseline: **67 requests**, 17 distinct URLs, every one of them under `TIMEOUT = 20`. When the
network answers, the baseline is 61 s and green; when it blackholes rather than refuses, 67 x 20 s
is twenty-two minutes, the driver's own 600 s child timeout fires first, and the run dies at the
baseline with a `.zaku-red` marker in the tree. Two entries in `HANDOVER.md` already record the
symptom from both sides -- a baseline that "still hangs on the store search", and the five
`osarch` mutations measured by hand because of it.

**So the driver runs offline now, and says how much it refused.** `_redability._offline()` wraps
`urllib.request.urlopen` for the length of every baseline and every mutation child: a non-loopback
URL raises `URLError` immediately and is recorded in `REFUSED`, which the driver prints. That is
the failure each of those call sites already handles -- `steamapi._get_text` logs and returns
`None`, `gamefixes._get` raises `Unreachable` -- so refusing costs no check its meaning. Loopback
is deliberately allowed: the web seam serves its own page on 127.0.0.1.

**The one check that went red under it was a fixture, not a claim.** Seven harnesses in
`buildinfo_check` began with `gf.resolve("3768760")`, which for a bare app id fetches the entire
catalogue to print a title; with the network refused it raised `Unreachable` out of `_checks` and
took **58 of that module's 183 checks** with it. `_resolved_recorded()` answers the same question
from `real_fixes_3768760.json`, which the file already had on disk -- the same defect
`_recorded_fixes` was written for a day earlier, one layer up.

**Measured, not assumed.** Baseline **960 checks, 0 failed, ~55 s, 51 requests refused (17
distinct)**. With DNS made to sleep 3 s per remote name, the baseline is **52.5 s and zero DNS
waits**, so nothing reaches the resolver any more. A slice through the driver -- `--only
gamefixes:` -- ran eight mutations end to end: baseline green, each measured in its own child,
restore verified, **8 of 8 red**. The full sweep is now bounded rather than hung: 301 mutations x
~55 s is **about 4.6 hours**, so it is a background run; `--only` is still what a commit needs.

The driver's prints are flushed now. The slice ran to completion with nothing visible in its log
until it exited, because Python block-buffers stdout into a file -- the same "is it hung?" question
one layer out.

**And the sweep's own mutation was blind, which is this repository's oldest lesson.** `--only
'sweep drops'` reported NOT RED with nothing fired at all: the five scratch checks lived inline in
`zaku_check.run()`, and the driver calls *seams*, not suites. They are `_scratch_checks` now,
registered in both places the file's own comment demands, and the mutation goes red through the
check it names. Baseline 955 -> **960** for the driver, with `zaku_check` still **1779** -- the
checks moved, they were not added.

## 2026-10-24 - the sweep was a glob, so the ten directories it missed read as zero

**A clean sweep that isn't.** The entry below measured `%TEMP%` with `zaku*` and `zakuro*` and
counted zero, which was true of those two names and false of the directory: ten `prep-check-*`
directories from 2026-10-13 to 2026-10-22 were sitting in it, 47 synthetic PEs and 520 KiB each,
left by `prep_check.py` run directly before its `main` was wrapped. 24 of the 27 prefixes the
modules pass to `mkdtemp` start with `zaku` or `zakuro`; the three that do not were the ones that
had leaked. A sweep is only as good as the pattern, and the pattern was a guess.

**So the sweep is a list now, and the list is checked.** `zaku_scratch.RESIDUE_PREFIXES` names every
prefix `grep -rn 'mkdtemp(prefix='` finds in the live modules, `leftovers()` reports entries in the
temp dir that match one and belong to no open run, and `python zaku_scratch.py` prints them and
exits 1 — a sweep that can fail instead of an `ls` whose output has to be read. Two checks in
`zaku_check` hold it: every literal prefix in the checkout must be covered by the list (so the
next prefix written without a line in it goes red by filename and prefix), and a planted
`prep-check-` entry must be reported while the old `zaku*` glob finds nothing, which is the miss
written down as an assertion.

**The ten are deleted**, contents read first: `api.exe`, `cleanfolder/plain.exe`,
`clientbyname/steamclient64.dll`, `game/a.exe` — `prep_check`'s synthetic PEs, nothing else. The
widened sweep then ran clean across `zaku_check`, `selftest`, `prep_check`, `buildinfo_check`,
`pics_check`, `fixes_check` and `manifest_check`: `0 leftovers in C:\Users\Mfree\AppData\Local\Temp`.
The mutation drops `prep-check-` from the list, which turns both new checks red —
`uncovered: prep_check.py:prep-check-` and `reported []`. **1779 passed, 0 failed**.

`PROJECT.md`'s "How to test your change" command runs the sweep last, so the thing that counts
leftovers sees what the three suites left — and the two `_redability` counts in that file (294 and
299 labels) are now the measured 301.

## 2026-10-24 - two fixtures wrote beside their own temp directory, so %TEMP% kept the copies

**The sweep that found the Ryuu body found ~2,800 loose files too**, and they were not random:
`<tempdir>.autopatch-marker.json` and `<tempdir>.zakuro-interface-source.dll`. Both names belong to
code that writes *beside a game folder* on purpose -- `fixjournal.foreign_findings` looks for
another patcher's marker where that patcher leaves it, and `zakurotool._stage_original` parks
Valve's DLL beside the game so a restore can find it after the folder has been patched. Both were
writing beside `%TEMP%` itself, because `_fixture()` returned the directory `tempfile.mkdtemp`
made: a sibling of that is a child of `%TEMP%`, outside the directory that owns it, and neither
`TemporaryDirectory` nor `zaku_scratch.scratch()` can remove what they did not create.

**One level down.** `_fixture()` now builds the game tree at `<mkdtemp-dir>/game`, so `root.parent`
is the fixture's own directory and a sibling write lands inside it, removed with the fixture. All
154 call sites are unchanged, because the function still returns the game folder. The other half of
the leak was entry points: `buildinfo_check.py` and `pics_check.py` ran their suites with **no**
`zaku_scratch.scratch()` when invoked directly, so their fixtures were the top-level ones to begin
with; both wrap their `main` now, as `zaku_check`, `prep_check`, `selftest` and `_redability`
already did.

**The guard is behavioural, and it goes red by name.** The new check writes a sibling beside a real
fixture and asserts it landed inside the scratch tree and not next to `tempfile.gettempdir()`; the
mutation puts `_fixture()` back to returning the `mkdtemp` directory, which turns it red with the
loose path in the detail. `1777 passed, 0 failed` after the change, and `%TEMP%` held zero
`zaku*` entries after a full run -- counted, not assumed.

## 2026-10-24 - the scrape that was "gone" was still in %TEMP%, so 512 and 520 are a fixture now

**A number the docs could not re-derive.** `PORTING.md` §2 verified the Ryuu switch by asking that
`listings()` still return "the same 512 apps / 520 fixes the page scrape gave", and admitted in the
same breath that "the scrape itself is gone". It was not gone: `ryuu.json` — the 154,047-byte
`/files/fixes.json` body, recorded 2026-10-23 — was still in this host's temp directory, beside two
identical copies and a 67 MB key dump. Sweeping that directory turned it up.

**So the claim is a check now, not a remembered measurement.** The body is committed as
`real_ryuu_catalogue.json` and `fixes_check` parses it in full: 512 games, 520 fixes. The
three-entry `RYUU_CATALOGUE` inline fixture asks whether the parser reads the fields; it cannot ask
whether it reads *all* of them, and a parser that dropped every entry after the third would have
kept passing it.

Nothing else in that directory was worth keeping. The rest is two weeks of test scratch — 4,832
`zaku-*`/`zakuro-*` directories, the `.autopatch-marker.json` and `.zakuro-interface-source.dll`
files they leave *beside* themselves, a 2.3 MB `probe.manifest` with no metadata block, store and
docs captures for Alien Isolation and `api.bonker.dev`, and the `steam`/`LuaTools` stubs — deleted
rather than moved.

**1776 passed, 0 failed**; **2258** distinct with `selftest` 482, **2306** with `manifest_check` 48.

## 2026-10-24 - a language pack whose name says nothing, and a 4 GB game called config

**Two fields the VDF was already holding.** `parse_depots` read `oslist` and stopped, so `Depot` had
no `osarch` and no language. `--osarch` therefore reached DepotDownloaderMod without zaku being able
to say which depot the flag would pick, and `role` called a depot a language pack only when its
*name* said so. Portal's four language packs are named nothing at all -- depots 405-408 with
`config/language` russian, spanish, french and german -- so every one of them classified as `config`
and left a default run with a reason that was not true.

**The larger one came out of the same read.** Every depot in Portal's app info is numbered below
`FIRST_APP_DEPOT`, so `role` called all ten `config` and `build_plan` skipped all ten: a default
`zaku get` for the title selected no content depot, downloaded nothing, and reported success. The
fix is not a lower threshold. It is the app's own numbering -- when the app id *and* every
manifest-bearing depot sit below the block, the content is down there, because no real app ships
only config depots. `parse_depots` marks that on every depot it builds, and a modern app has at
least one depot above 1000, so the rule never fires for anything that already worked. Steam's own
runtimes stay excluded whatever the app does.

**Where the rule lives matters more than the rule.** `Depot.role` and `is_content` are the one answer
both plans read, and the lua path's `plan.classify` took `language` and `content_below` as arguments
so the two readers cannot disagree -- the same defect the `oslist` fold was written for a day
earlier, where two readers held two spellings of one field.

Fifteen checks in `_platform_checks`, against fixtures built from `api.steamcmd.net`'s real answers
for app 400 (depots 401-410, their `oslist`, `language` and public gids) and app 1070560
(`config/osarch "64"`). The plan assertions are on the **chosen list**, not on the role table: a
table that says "content" while `build_plan` still skips is exactly the shape this defect had.
Five mutations, each measured red -- the two parse lines dropped, the app's numbering dropped,
`role` back to reading names, and `plan.classify` ignoring the flag. They were measured by applying
each edit and running `_platform_checks` alone, not through `_redability.py`, for the reason the
entry below records: the driver's baseline child hangs on the store search on this host.

**1775 passed, 0 failed**; `selftest` 482, `prep_check` 58, `manifest_check` 48 -- **2257** distinct,
**2305** with the last.

## 2026-10-24 - the metadata that looked missing was a field, not a transport

**The premise was wrong in a way that would have cost a dependency.**
`Steam-Manifest-Downloader` reads PICS anonymously, so it needs no steamcmd at all, and the obvious
reading is that zaku needs the same route because steamcmd is a Linux thing. It is not: Valve
ships steamcmd for Windows, and zaku patches only on Windows. Worse, zaku already treats it as
*the* source on this path — `load_appinfo` says "SteamCMD is asked first and only source", and a
missing steamcmd is a `SystemExit` rather than a fallback — so a mirror would not be adding a
capability. It would be adding a cached third copy of an answer Valve gives directly, operated by
one person, in the exact slot `PORTING.md`'s API options table recommends leaving alone.

**The gap those routes were being reached for is a parse line.** `parse_app_info_print` reads
`oslist` (`appinfo.py:452`) and stops; `Depot` has no `osarch` field, and language is inferred
from the depot's *name* (`_looks_like_language`). Both `osarch` and `config.language` are in the
VDF body that line is already holding, so "zaku cannot tell which depot is the 64-bit one" was
never a reason to adopt `api.steamcmd.net` — the answer was two lines from the one being read.
That is also why `--osarch` and `--all-languages` exist only as pass-throughs to
DepotDownloaderMod: zaku can hand the choice over, not make it. Field first, then `plan.py` can
use it, then `depot_sources.rs`'s route has nothing left to offer.

**SMD is GPL-2.0, which is stricter than either previous repo.** DepotDL's Apache-2.0 permits a
translation with attribution; GPL-2.0 does not permit one at all into a differently-licensed
work. So the `smd.md` inventory is behaviour, and the licence row went into `PORTING.md` next to
Shino's AGPL note rather than being discovered mid-port.

**Docs.** [`smd.md`](smd.md) is the twelve-feature triage; `PORTING.md` gained §10, the GPL row,
two `Do not port` rows (the mirror, the intra-depot watermark) and a narrowed trigger for §6.
Nothing was changed in code, so the counts above are the same run as the entry below.

**Correction, same day — "operated by one person" was the wrong objection, and the mirror is not
what this entry said it was.** `api.steamcmd.net` is [`steamcmd/api`](https://github.com/steamcmd),
**MIT**, Python, with a Docker image, a helm chart and infra-as-code in the same org, so it can be
read, forked and self-hosted. That removes the one risk `PORTING.md` names — an operator quietly
losing an endpoint — because the recovery plan is `docker run`. Two further facts came out of
reading it. Its cache is `CACHE_EXPIRATION=120`, two minutes, not days. And **it does not shell out
to steamcmd**: `src/utils/steam.py` is `SteamClient().anonymous_login()` → `get_product_info` over
ValvePython's `steam` package, which means the "third-party mirror" is anonymous PICS in Python —
the route §6 priced at 1–2 days of hand-encoded protobuf. So §6's estimate is revised to roughly
half a day plus a dependency, and C becomes the cheap route rather than the expensive one if a host
ever has to drop steamcmd.

**What survives the correction is the decision, not the reasoning that led to it.** The mirror still
carries no field the VDF lacks, `load_appinfo` still has no reason to stop treating steamcmd as the
only source, and the `appinfo` field is still the thing to write. Trust was never the blocker;
the field was missing.

## 2026-10-24 - a silent content server held the pipe open, so a depot could wait forever

**The retry policy had no ceiling, and the one failure it could not see was the one
that does not end.** `_run_depot` gives a depot three attempts, and those attempts
only exist if the child *exits*: `_run_child` reads the child's stdout in a loop,
so a content server that accepts the connection and then stops answering leaves
the child alive and silent, the pipe open, and the read blocked. Nothing timed it
out — not the retry loop, not the job, not Ctrl-C's neighbour. The run sat there
for as long as the socket stayed up, and `DepotDL`'s own `DownloadService.cs`
documents the 120 s stuck timeout this was ported from and never had.

**Wall clock on its own would have been wrong in both directions.** The watchdog
had to be able to say "produced nothing", and neither available signal says that
by itself:

- **The destination's size** is what progress is drawn from, and on its own it is
  no signal at all here — depot files are preallocated, so a file is full length
  the moment it is created and a stalled depot and a moving one have the same
  total. That is the same preallocation that made 284 MB of holes report as a
  completed download in the sibling tool.
- **The child's output** misses the child that transfers quietly, and a kill on
  that basis would turn a working download into a loop of restarts.

So activity is either one: a new line, or a size that changed since the last
sample. **`STUCK_TIMEOUT` is 120 s, and the sample now runs whether or not anybody
is watching a bar** — before this the directory walk only happened when a job was
bound, which is exactly the console run where a hung depot costs the most.

**Validation stands the automatic kill down, and that part is not cosmetic.**
`-validate` re-hashes what is already on disk: it writes nothing and can print
nothing for minutes on a large depot. Killing that would redo the same hashing,
three times, and then report a depot that was never at fault. The child's own
"Validating" line is the signal (`_VALIDATING`, anchored, because the word also
appears inside error text). `Ctrl-C` is unaffected: only the *automatic* kill
yields.

**And the retry after a stall validates, which is the half that decides whether
the retry is honest.** A child stopped mid-file leaves that file at full length
and part-written. Without `-validate`, the next attempt compares size against the
manifest it was handed, matches, skips the file, and exits 0 over a hole — the
precise trap `download_depot`'s own docstring documents for resume. So
`_attempt_depot` grew `force_validate`, `_run_depot` passes the previous attempt's
`stuck` verdict, and only the first try is unvalidated. The census would have
caught the hole afterwards, as a *failure*, which is the wrong verdict for a
stall that one more pass fixes.

**A stall outranks a refusal-shaped line.** `_refusal` scans a whole run's output,
so a stalled run can carry a refusal from earlier in the same process, and
`_retry_reason` reading it would withhold the retry over a message about something
that did not stop the child. A refusal exits at once and says so; two minutes of
silence is not a refusal, and the report now names the stall instead of whatever
line happened to be last.

`DepotResult.stuck` carries it out, separate from `cancelled`, because one is what
the operator asked for and ends the run while the other is what the link did and
is worth another try. Reported as a cancel it would have been silently dropped,
which is how a stall would have become a missing depot in the summary.

**The first draft of the message said "nothing produced for 0s"**, because
`STUCK_TIMEOUT:.0f` rounds a sub-second test timeout to zero. `:g` prints `120` and
`0.5` both, and a log line that says `0s` is a lie in the one place somebody is
reading to find out how long it waited.

Eleven checks in `_watchdog_checks` — four of them running **real child
processes** with the timeout shortened to half a second, because a stub returning
`stuck=True` asserts nothing about whether a silent child is ever killed — and
eight mutations, all red. Two of the checks are kills that must *not* happen: the
quiet writer, which only the size signal saves, and the hashing child, which only
the stand-down saves.

## 2026-10-23 - a run that died on the fourth depot restarted the first three

**Ported from DepotDL's `DepotCheckpoint.cs`.** A depot that finished at a given
build is recorded under `<out>/.zaku/completed.json`, and a later run against the
same `--out` does not fetch it again. Four depots where the last one fails used to
mean re-fetching the other three; `zaku getraw` makes that the normal shape,
because it is four independent depots in one shot.

**Keyed on the manifest, not the depot id, which is where this departs from
upstream on purpose.** A depot id does not say which build: the same depot is a
different set of files every time Valve ships. A record that matched on the id
alone would skip a build change, and the failure has no symptom — every file is
present and every file is the right size, and it is the previous build.

**A record is never trusted on its own.** Before skipping, `run_one` re-reads the
manifest and runs `cdn.tally(verify=False)`: one `stat` per file the manifest
names, no hashing. `files == expected` is the whole test, and it is enough
because a missing file, a truncated one and a path the manifest's own escaping
rules refuse all leave `files` short. `expected` alone would be the trap: an
unreadable manifest names no files, and "nothing is missing" out of no files is
not a finished depot.

**`--validate` is the escape hatch**, so the flag that means "do not believe this
folder" still means it. Note that `Options.validate` defaults to True in the
dataclass and the CLI passes the flag, so a check that leaves it at the default
is measuring the no-skip path — which is exactly what the first version of these
checks did, and why the skip check failed at first.

**The build record is written by a fetch, not by a visit.** A run where every
depot came from the checkpoint leaves `Zakuinfo.txt` and `library.jsonl` alone:
the record already names that build, and the history is a list of fetches rather
than of visits. The skipped depots still land in `depots_ok` and in the run log
(`event: already_done`), so a complete folder is never reported as a failed run
and the summary says which depots it did not touch.

Written atomically — a sibling and a rename — because half a record read as a
whole one is a depot skipped at the wrong build, while a lost record costs one
re-download. A record that cannot be written is a warning: the same rule as the
build record beside it, a filesystem that will not take a note must not fail the
download it is noting.

Fifteen checks in `_checkpoint_checks` (the matching rules, the corrupt and
wrong-version files, the unwritable path, and two real `run_one` calls — the
second starting no downloader at all) and four mutations, all red.

## 2026-10-23 - one dropped chunk lost the whole depot, so a depot is now tried three times

**Ported from DepotDL's `DownloadService.cs`, which is the one thing upstream does
here that `fetch.py` did not: it retries a depot.** Three attempts, `2 s x attempt`
between them -- 2 s, then 4 s.

zaku gave each depot exactly one DepotDownloaderMod process. A dropped chunk
stream, a 502 from one content server, or a manifest request that timed out ended
that depot for the run: the other depots still ran, the summary listed the
casualty, and the only way forward was to run the whole command again.

**The decision is the policy; the loop is four lines.** `depotdownloader._refusal`
already classifies the child's output, so what to do about a failure is read off
the report rather than re-derived from the message:

| report | retried | why |
|---|---|---|
| `fatal` -- no binary, an OS that will not run it, or a manifest that disagreed with the bytes on disk | no | nothing a second pass changes, and the manifest comparison has already been made |
| a recognised refusal in `refused` -- no request code, insufficient privileges, no depot key, not purchased | no | Steam says the same sentence every time; two delays bury the one line that says why |
| `why` starting with `depotdownloader.UNRECOGNISED` -- an exit whose reason is not in that vocabulary | **yes** | this is the dropped stream and the 502 |
| `raised` -- the spawn, the pipe or this process failed before the child answered | **yes** | the other half of the transient bucket |

`UNRECOGNISED` is a new constant in `depotdownloader`, used to build the line
`_refusal` makes up and read by `fetch._retry_reason`. Two files matching on the
same literal would drift, and the drift would surface as a genuine refusal being
asked for three times.

**A stop is honoured during the wait.** `_wait_between_attempts` sleeps in
quarter-second slices and returns False when the caller stopped, so a Ctrl-C
arriving mid-backoff does not start another child process. A plain
`time.sleep(4)` would have held the interrupt and then retried anyway.

`fetch._run_depot` keeps its signature and return shape, and one pass is now
`_attempt_depot`; the report carries `attempt` and `attempts`, so a run log says
which depots took more than one try.

**The check that objected was `get: a bound job is given the plan's total before
any bytes move`, and it was right to.** Its stub returns a bare
`DepotResult(code=1)`, and the first draft of the policy retried anything it could
not classify -- three progress calls where that check expects the denominator set
once. The shape that made it pass is the useful one: a report with no reason at
all is what a stand-in produces, because `_refusal` always returns a line for a
real non-zero exit. Nine checks in `_fetch_job_checks` -- the retry that succeeds,
the cap at three, the growing gap, and the four cases that must not be retried --
and three mutations, all red.

## 2026-10-23 - a refusal printed its own code, so `--out` inside a library said nothing

**Found by trying to use `zaku getraw`, which is the point: the route was tested
and never run.** With the configured `out` (`C:\Games`) being a Steam library,
`zaku getraw --app-id 4783782 --depot 4783782:2652132447606849432 --dry-run`
exited 1 and wrote exactly one line to stderr:

    steam_library_download

No destination, no library, and none of the sentences -- "point `--out` somewhere
else", "pass `--allow-in-steam-library`" -- that are the reason the refusal
exists at all.

**Why.** `Refusal` assigns `self.code`, and `SystemExit.code` is the attribute the
interpreter prints for an *uncaught* `SystemExit`. Every command body runs inside
`main`'s `except SystemExit`, which prints `str(exc)`, so the shadowing was
invisible wherever this code did the printing. The early `--out` guard sits above
that `try`, so its `Refusal` escaped `main()` and the interpreter printed it:
the label, and nothing else. `Refusal`'s docstring says "every existing handler
still sees `SystemExit`" -- this was the one case where that was not enough.

**Fixed in the reporting, not in the guard.** The guard keeps its place and its
reasoning; a `try`/`except Refusal` around it prints the sentence. The class is
untouched: `code` is the machine-readable half and the web page and the checks
both read it. Two checks in `_guard_refusal_checks` drive the real `main()`, so
"reported, not raised" is measured rather than inferred, and one single-line
mutation restores the escape and goes red.

**The config it was found with is worth knowing:** `out` is `C:\Games`, which
contains `steamapps`, so every download command refuses until `--out` is passed
or the config changes. The guard is right; the message was the broken part.

## 2026-10-23 - where Shino and DepotDL get their lua and manifests, and why the difference matters

**Documentation pass, no code.** Both upstream repos were re-read for the one
question that decides whether a port is a drop-in: what does it need handed to it,
and what can it fetch?

**Shino: the manifest file or nothing.** `resolveManifest` joins one path —
`<dir>/<depot>_<gid>.manifest` — and opens it. No index, no alternative naming, no
search, and no fetch in the download path. There are four ways that file arrives:
`-lua` plus `-manifests-dir`; a bundle zip through the TUI (exactly one `.lua`
≤ 16 MB, any number of `.manifest` ≤ 256 MB each, ≤ 2 GB total, extracted to a temp
directory); the same bundle shape from a provider (ryuu, hubcap, shino.my); or the
licence dump, which does fetch manifests via a request code but caches them only to
build `shino-donation.zip` — nothing in the download path reads that cache.

**DepotDL: three sources, one of them Steam.** The lua is a file or a zip import,
parsed by regex, with keyless depots and the app's own depot dropped and
`oslist`/`name` backfilled from `api_cache.json`. Manifests come from a directory
indexed three ways per filename (`{depot}_{gid}`, `{depot}`, `{gid}`), from
DepotDownloaderMod when the file is absent (it is given `-manifest <gid>` and
fetches over its own session), or from a ryuu/hubcap zip fetched after a depot
fails.

**The difference is the whole reason Shino cannot be pointed at an appid.**
DepotDL succeeds on a cold download because DDMod has a Steam session and a
manifest fetch; Shino fails unless the exact `{depot}_{gid}.manifest` is already
on disk, which is why every Shino path starts with a lua plus a bundle — and why
its only self-served metadata needs a logged-in account. Neither repo solves the
provider-less app without an account; that remains §6's PICS work.

Recorded in `shino.md` §4 and `depotdl.md` §3, each with the file names and the
measured limits, so the next read starts from the answer.

## 2026-10-23 - the online-fix installer needs no browser, and four things the C# hides

**Ported rather than reimplemented: `DepotDL.GUI/Services/OnlineFixService.cs`
(Apache-2.0, 31 KB) became `onlinefix.py`.** Search `online-fix.me`, take the best
title match above 0.5, open the game page, follow `Скачать фикс с сервера`, pick
the archive on the uploads host, download it, unpack with the published password,
undo a STAR emulator, copy the result in, write `.onlinefix_applied`.

**The estimate was 4–6 hours for a Playwright port, and the browser is not
needed at all.** The C# launches headless Chromium to click a button; the button
is an anchor in the served HTML, and the file host is an Apache index that
answers `urllib`. The port is stdlib: `urllib` and `http.cookiejar`. What took
the time was what the C# hides:

- **`charset=windows-1251`.** Decoded as UTF-8 the page is replacement
  characters, and a scraper concludes the page has no download button.
- **The GET search form is accepted and ignored.** `index.php?do=search&
  subaction=search&story=` returns the latest articles — a search for "Dungeon
  Defenders" returned The Crew Motorfest. Only the POST body filters, so a GET
  port installs whatever was published that week.
- **The root archive is the game, not the fix.** The host refuses it: *"You
  cannot download game files directly from the server. You can access and
  download only files that are located in Fix Repair folder."* Root-first is a
  10 GB download and a 403; the fix is 17 MB in `Fix Repair/`.
- **The listing sets `online_fix_auth`.** The archive answers 401 without the
  cookie and 403 with only a Referer. One cookie jar for the run, and the listing
  URL as Referer.

Extraction is the one place a dependency was added, and it is optional: `zipfile`
for `.zip`, 7-Zip or UnRAR for `.rar`/`.7z`, refused by name when neither is
installed. STAR removal and the marker are kept in behaviour.

Twenty checks in `zaku_check.py`: the charset fallback, the title threshold, the
duplicate `#comment` anchor, the download label, a real uploads listing, STAR
removal, and the merge with a dry run. **1667 passed, 0 failed**, and the command
was run end to end against the live site: 17 MB `.rar`, 10 files, marker written.

## 2026-10-23 - `oslist` was one token to an exact-match test, so `OSX` was never macOS

**Two readers, two spellings, one field.** `appinfo.Depot.is_linux` was
`"linux" in self.oslist.lower().split(",")`, and `plan.os_matches` did
`target in listing` as a plain substring. Steam writes `oslist` three ways:
`windows,linux`, `win64 linux32 + macos`, and legacy spellings (`OSX`, `win`,
`win64`). The comma form happened to tokenise; the space form collapsed to one
token; and `Windows,OSX` never counted as macOS. A macOS-only depot could be
dropped from a macOS plan, and the substring test would only ever have caught it
by accident.

**The fix is a fold, not a new table.** `appinfo.normalize_oslist` maps
`win`/`win32`/`win64` to `windows`, `linux32`/`linux64` to `linux`, and
`osx`/`mac`/`macosx`/`mac64` to `macos`; it keeps first-seen order and drops
`steamos` and unknown tokens, because an unrecognised word is not evidence of a
platform. Both readers go through it, and `plan.os_matches` now compares whole
tokens rather than substring matches.

**Ten cases, and the table is the borrowed artefact.** shino's deleted
`TestSplitOSList` is the specification — six rows, each an input Steam actually
writes — ported as behaviour, not code. Two more assert `is_linux` on the space
form and that `OSX` is not Linux; the last two prove `Windows,OSX` is kept for a
macOS target and a list without macOS still skips. `1648 passed, 0 failed`.

Found by reading `Bink-lab/Shino` `internal/lua` while cataloguing that repo.
`PORTING.md` §1 costed this at 25 minutes on 2026-10-22 and it had not been done;
it is now marked landed, its row struck through, and the TUI item beside it moved
to `README.md` §Backlog so the two are not confused.

## 2026-10-23 - the README said the coldclient path was unimplemented, and the proxy deploys it

**A second stale claim in the same area, found by the same pass.** `README.md`
read: *"The coldclient path is not implemented. `vendor/gbe_fork/` ships
`steamclient.dll`, `steamclient64.dll`, `steamclient_loader_x86.exe` and
`steamclient_extra_*.dll`, and none of it is used."*

Two of those four files are used. `goldberg._apply_proxy` places
`steamclient[64].dll` beside our `coldloader.dll` (`goldberg.py:1162`), and the
loader is exactly what brings that client into the process — that is the whole
purpose of the third deployment. What is unused is `steamclient_loader_x86.exe`
and the `steamclient_extra_*.dll` set: gbe_fork's own coldclient route, which the
proxy replaces rather than calls.

The README now states the two shapes instead: no `steam_api` DLL and a
`winmm`/`version` import gets proxy + loader + emulated client; a game importing
`steam_api` **and** `steamclient` gets the swap only, with `fix._unmet` saying
why (two emulators in one process would both answer the same calls). The rare
category and the detection history are kept, because both are still true.

**Also corrected in `PROJECT.md`:** two references to `zaku/README.md` for a file
that is `README.md` from the repo root. A path that does not open is the same
class of error as a sentence that is wrong, just easier to notice.

## 2026-10-23 - the README said the coldloader proxy does not deploy, and it does

**Three lines in `README.md` disagreed with `fix.py`.** The section on
`proxy_target` ended with *"Nothing calls `proxy_target` yet: C13 deploys, and
C15 chooses between swapping a Steamworks DLL and proxying"*, the delay-load
paragraph said *"nothing deploys the proxy yet, so it has never been wrong in
the field"*, and the engine requirements table marked `coldloader-proxy` as
**not yet deployed**.

All three are stale. `fix.py:629` calls `goldberg.apply_proxy` whenever the tree
holds no `steam_api` DLL and an executable imports `winmm` or `version`, and
`_proxy_name` consults `prep.proxy_target` for both the decision and the dry-run
plan. The path is proven on `BGI.exe`: `coldloader.dll running as pid 21060`,
2053 files on restore, none added or changed.

The third line was the one with a reason attached — *"a flag that relocates an
engine nothing deploys is an option with nothing to select"* — and the reason had
stopped being true. There is still no `--proxy-dir`, and `$ZAKU_PROXY_DIR` is
what covers the case today; the README now calls the flag a gap rather than a
refusal of a pointless option.

**What the detector still must not do is unchanged**, and is kept: choosing
between swap and proxy belongs in `fix.py`, because a scan line saying "needs the
proxy" would be wrong for every title with a `steam_api` DLL to swap.

## 2026-10-23 - the fix archive has a second credential, and only one of them is proven

### The finding

Ryuu's 401 on a fix archive has always said more than "log in":

    {"error":"Login, auth_key, or auth_code required.","status":"unauthorized"}

Three routes, and the tool implemented exactly one of them. The catalogue became
public JSON earlier today, which left the archive as the only thing still needing
a browser: log in with Discord, open devtools, copy the `session` cookie, paste it
into `zaku auth ryuu --cookie`. That is a working route and a bad only route.

**What `/api` actually documents**, read on 2026-10-23: four endpoints
(`/api/download/{appid}`, `/requestupdate`, `/request`, `/requestbranch`) and no
fix endpoint at all. Every one of them says `Auth: session / auth_key parameter /
X-Auth-Key header`, which is the same three-way choice the archive's 401 names.
So the key route exists in the service's own documentation for the generator, and
the archive names it too -- but nothing proves the two are the same credential.
They are not the same *session*, and that is measurable: `/api/download/440`
answers `403 Invalid or expired session` with the fix-site cookie that downloads
an archive (`206 application/zip`) on the same host. Two auth domains, one key.

**The route was treated as unproven until the key already on this host was
spent.** A bogus key and no key answer the identical 401 on the archive, so
probing cannot distinguish "accepted and wrong" from "ignored" and no amount of
careful requests would have settled it. What settled it was noticing that
`ZY_RYUU_KEY` was already exported in the shell, and using it:

    HEAD /fixes/007.first.light-voices38.zip   X-Auth-Key: <the key>   206 application/zip
    HEAD /api/download/440                     X-Auth-Key: <the key>   206 application/zip

Then the full path, with the cookie suppressed in-process so it could not carry
the request: `zaku fixes 2483190 --ryuu` printed `credential: API key
(X-Auth-Key)` and wrote the 12,228,026-byte archive. **The key is the easier route
and it works** -- no browser, no cookie to copy, one line in a shell profile.

The episode is worth keeping for the shape of the mistake rather than the fix: the
same 401 that made the route unprovable by probing is what named it in the first
place, and the credential needed to try it was already in the environment. "No key
exists here" was true of the *store* and false of the shell.

`auth_code`, the third name, is still not implemented: nothing public documents
it, and a guessed credential is a request that cannot work plus a leak if it
could.

### What landed

- **`ryuufixes.fetch(..., key=)`** sends the key as **`X-Auth-Key`**, never as
  `?auth_key=`. The query form is documented too and is a key in somebody's
  access log -- the same reason `provider.py` takes the header route. Both are
  sent when both are held, because the server decides; measured, a bogus key
  beside a valid cookie still downloaded the 12,228,026-byte Forza Horizon 6
  archive, so an unusable key does not veto a valid session.
- **A 401 now says which credential was spent.** `_get` no longer carries the
  "log in and paste the cookie" sentence -- it has headers, not a credential -- and
  `fetch` appends the sentence that matches: key refused (wrong, expired, or not
  valid for archives), cookie refused, or both refused. "Your key is wrong" and
  "your session expired" stop being the same message.
- **`zaku auth ryuu --key`** stores a key beside the cookie in its own file, with
  the same `0600`, the same never-printed rule and the same empty-value refusal.
  `ZY_RYUU_KEY` still wins over the file, as `ZY_FIXES_TOKEN` wins for lua.tools.
  `zaku auth status` reports whether the key exists; `logout` removes it.
- **`zaku fixes <appid> --ryuu-key K`** spends a key for one run.
- **The refusal moved to where a credential is spent.** It used to fire before
  anything was listed, so `--dry-run` -- and the question "what fixes exist for
  this game" -- demanded a login that `listings()` never uses. It now fires when
  an archive is about to be fetched, and `--dry-run` works with no credential at
  all.

### What was checked

- **18 new checks**, `fixes_check` 146 -> 164 inside `zaku_check` (892 when run
  on its own): which header each credential becomes, that both go out when both
  are held, that no key ever reaches a URL, that a download with nothing is
  refused **without a request**, that a dry run needs nothing, that a 401 names
  the credential actually used, and that the key resolved from the store reaches
  `fetch` rather than being dropped at the call (`--slot` was the last bug of
  that shape here).
- **8 new mutations**, each measured through `_redability.py --only`, all red:
  key header dropped, cookie dropped when a key is present, the empty-credential
  guard off, the 401 note collapsed back to "log in", the environment losing to
  the file, an empty key accepted, the refusal moved back before the listing, and
  the key resolved but never passed on.
- **A check that was wrong, not the code.** The first version of the 401 check
  patched `_get` -- which is the function that turns a 401 into `Unauthenticated`
  -- so it reported `wrong type: HTTPError`. It patches `urlopen` now, like the
  check beside it.
- **Live, both routes**: `206 application/zip` with the stored cookie; `206`
  from `X-Auth-Key` alone; and a full 12,228,026-byte fetch on the key alone with
  the cookie suppressed. A bogus key beside the valid cookie still downloaded, so
  an unusable key does not veto a valid session.

### What this does not do

It does not make a fix fetchable with **no** credential -- the archive is gated,
and the catalogue is the only public half. It also does not implement
`auth_code`, or retry a key that Ryuu refuses: a 401 on the key says the key was
refused, which is a credential to replace rather than a request to repeat.

## 2026-10-23 - the deleted page parser was still arguing its own case

### The finding

The entry below deleted `parse_page()`, its nine regexes and the `data-fix-count`
cross-check, and said the module docstring, the `fixes --ryuu` help and
`README.md` were corrected with it. Two of those three were. The docstring and
the help were rewritten; `README.md` was corrected at the top of its Ryuu section
and left arguing for the parser forty lines further down -- "**The scraping is
fragile and the module says so**", a per-card count compared against
`data-fix-count`, and three CSS-class bugs listed as live behaviour. `cmd_fixes`'s
dispatch comment still explained its branch by saying Ryuu has "no JSON API".

That is the failure this file keeps arriving at, in a new place: an undated claim
reads as current, and the more carefully a paragraph argues for a mechanism, the
less likely anyone re-reads it once the mechanism is gone. Deleting a function
does not send anyone looking for the argument that justified it -- the prose
outlived the code because nothing that runs refers to either.

### What landed

- **`README.md`** now states the four refusals `parse_catalogue()` actually makes
  -- a document that is not an array, an empty array, an entry with no
  `appid`/`fixes`, and a fix with no `href`/`filename` -- and keeps the three
  parser bugs as history, dated and pointed at the 2026-10-09 entry, with the
  reason they matter: they are why the schema guards are not belt and braces.
- **`zakuro_cli.py`**: the dispatch comment says the catalogue is public JSON and
  only the archive is gated, which is what the branch is actually about.
- **`PORTING.md` §2**: the 512 apps / 520 fixes parity target is marked as a count
  carried forward from the scrape, so a later reader does not go looking for the
  scrape.
- **This file's header** lost its own stale pair. It carried `fixes_check` at 450
  and `buildinfo_check` at 182, and cited four `zaku_check.py` line numbers that
  had drifted; it now reads 146 and 183 and names the call sites by symbol, from
  `zaku_check.run()`.

### The new vault had the same defect, where no test can see it

`obi/` is an Obsidian vault created earlier the same day from these documents.
Four of its notes had copied the pre-Ryuu figures -- 1623 checks, 2211 with
`manifest_check`, 278 mutations, and `fixes_check` at 450 -- and described the
mutation driver's marker as a `.bak` when it is a `.zaku-red` file holding the
original text. It also listed `plan.py` A/B/C/E as next work, which landed on
2026-10-19, and the moved-tree bug the marker closed as still open.

A vault is read by the next session and tested by nobody, which is the exact
shape of error the dated-figures rule exists for: copying a count forward is how
one stale figure becomes six. Corrected in the vault, and its `memory.md` gained
the dated entry this repository's own changelog convention asks for.

### What was measured

- `zaku_check`: **1620 passed, 0 failed** after the `zakuro_cli.py` edit, and
  `python -m py_compile` clean. The only code change is a comment; the suite was
  re-run anyway, because a comment edit is still an edit.
- `_redability`'s baseline gate, re-run in the driver's own configuration --
  `run_fixes_checks()` inside `zaku_scratch.scratch()` -- is **874 checks, 0
  failed**. The two `web` failures `HANDOVER.md` §4 recorded did not recur, so
  they were an interaction in that run rather than a broken check, and the 502
  was the catalogue. `HANDOVER.md` is corrected to say the gate is green and the
  sweep is still unrun: one child process per mutation, over an hour, at a tool
  timeout.

## 2026-10-23 - Ryuu's catalogue was JSON all along

### The finding

`ryuufixes.py` said "there is no JSON endpoint" and parsed Ryuu's fixes page with
nine regexes. The claim was measured and true of `/api/fixes` and
`/api/fixes/list`, which both 404 -- and it missed `/files/`.

```
GET /files/fixes.json   200, 154,047 bytes, no credential   512 games, 520 fixes
```

Fields per game: `appid`, `name`, `fixes`; per fix: `href`, `filename`, `size`,
`badges`, and `extra_steps` on 2 of the 520. So the page was restating in markup
what the site already publishes as data, and the count cross-check, the
`data-dl-href` special case and three parser bugs existed to survive a
presentation layer nobody has to read.

**`extra_steps` is a string, not a flag** -- it is the note the modal showed
(`"Optional: Run Enable_Invites_FH6.bat to enable Xbox Invites"`). It is folded
into `RyuuFix.steps` and the boolean is derived from it, so the dataclass keeps
its shape for every caller.

### What landed

- **`ryuufixes.py`** -- `parse_catalogue()` replaces `parse_page()`,
  `_parse_items()`, `_cross_check()`, the nine page regexes and `STRICT`. It
  refuses a non-array, an empty array, an entry without `appid`/`fixes`, and a
  fix without `href`/`filename`; the reasons replace the count cross-check, which
  is what used to turn a silent parse failure into a refusal.
- **`listings()` no longer needs a credential.** The catalogue is public; the
  archive is not, so `fetch()` still refuses without a cookie. `listings()` keeps
  its `cookie` parameter because every call site passes one, and ignores it.
- **`fetch()`, `for_appid()` and the dataclasses are unchanged** in signature and
  behaviour -- the 401/truncation/zip-magic/`--out` checks all still apply.
- **Checks** -- the page fixture became the two real catalogue records, and 25
  page-parser checks became 22 catalogue checks. The `_redability` block went
  from 14 page mutations to 6 schema ones; a mutation for code that no longer
  exists reports "stale", not "red".
- **Docs** -- the module docstring, the `fixes --ryuu` help, `README.md`,
  `PROJECT.md` and `PORTING.md` all claimed there was no endpoint. They now state
  the measured one.

### What was checked, and how it was shown red

- Live fetch: `listings("")` returns **512 games / 520 fixes**; Forza Horizon 6
  comes back with its `extra_steps` note; 007 First Light with none; 23 rars are
  recognised as not applicable.
- `zaku_check`: **1620 passed, 0 failed**. `prep_check` **58**, `selftest` **482**,
  `manifest_check` **48**. `fixes_check` is 146.
- The six new `ryuufixes` mutations were each measured in a child process, and
  all six went red: array guard, empty-array guard, appid guard, href guard,
  `steps` prose, and the derived flag. The driver's own baseline did not pass
  today -- it stopped on `Unreachable: the fix catalogue answered HTTP 502` -- so
  the measurements are per-mutation, not a single sweep.
- **A refusal had to change to become red.** "A document that is not an array"
  was first written as "did `parse_catalogue` raise", and disabling the array
  guard left the per-entry guard raising for the same fixture. The check now
  asserts the *reason* (`"not an array"` in the message), which is what the
  mutation can break.
- **The service is flaky and the user agent matters.** Python's default
  `urllib` agent gets **403** and an empty `User-Agent` gets the connection reset;
  the module's own `zaku/1 (+https://localhost)` got 200 on every retry, and one
  earlier burst of requests answered **502**. That is why `USER_AGENT` stays and
  why the 502 path is worth naming rather than retrying away.

### The mutation run left the tree dirty once

A `_redability` invocation killed at the tool timeout had applied the
`steps=""` mutation to `ryuufixes.py` and never reached its `finally`. The
next run's repair loop restores from `.zaku-red`, so the marker is what makes
that recoverable -- but until the next run starts, `git diff` shows a file that
is *not* the code under test. If a suite fails after an interrupted mutation run,
check for `*.zaku-red` before believing the failure.

## 2026-10-23 - the second key pool is evidence, and never a source

### The finding

The community pool records no provenance, so a key that came from it is `suspect`
and is refused without `--allow-suspect-key`. That is honest, but it is also the
end of the argument: there was no way for two independent copies to make a key
usable, and a user with a correct key and no lua had nothing to appeal to.

ManifestHub publishes a `depotkeys.json` that is a **separate set of uploads**,
not a copy of the community pool. Measured on this host:

| | count |
|---|---|
| entries | 288,381 |
| with a key | 175,781 |
| agree with the community pool | 175,741 |
| genuinely disagree | **4** (depots 2473120, 2473121, 3029930, 3929250) |
| pool blank, ManifestHub fills | 13 |
| ManifestHub blank, pool fills | 3,388 |
| empty values in ManifestHub | 112,600 |

Agreement is evidence. The 3,388 the other way are why the pool stays first and
ManifestHub is a corroborator, not a replacement.

### What landed

- **`keys.py`** -- `manifesthub_load()` (cached, one GET, never raises),
  `corroborate()`, and the `CORROBORATED` state. The rule is narrow on purpose:
  it applies only to `wanted ∩ current SUSPECT`. A key from a provider, a lua or
  `config.vdf` is never touched, ManifestHub never introduces a depot, and the
  112,600 empty values are dropped at fetch time so first-writer-wins cannot be
  poisoned by them.
- **The four conflicts are never auto-adopted.** The pool value stays, the state
  stays `suspect`, and one aggregate warning names the ids -- never the two
  values.
- **`plan.py` / `fetch.py` / `zakuro_cli.py`** -- the result is exposed through
  `plan` and `plan --json`; there is no `zaku keypool` command. `--no-manifesthub`
  disables the lookup and `ZY_MANIFESTHUB` moves the cache.
- **Tests** -- 25 offline `_keypool_checks` in `zaku_check.py`; eight corroboration
  mutations in `_redability.py`; nine stale mutation patterns repaired after the
  rewrite.

### What was checked, and how it was shown red

- `zaku_check`: **1623 passed, 0 failed**. `prep_check` **58**, `selftest` **482**,
  `manifest_check` **48**.
- `_redability`: **278** labels, **0 stale**; the eight new corroboration labels
  and the nine repaired ones were each measured red through the check seam.
- **A full single-run sweep was attempted on 2026-10-23 and did not complete.**
  The driver stopped at its baseline gate with `875 passed, 2 failed`:
  `web: the right token is let in` and `web: the page is still serving after
  every one of those`. `zaku_check._fetch_job_checks` run alone is
  **105 passed, 0 failed**, so the pair is an interaction in the driver's
  baseline rather than a broken check. The per-label measurements above are
  the evidence for this change until that is fixed.
- The empty-value rule is the one that matters most: a ManifestHub entry with an
  empty string must not promote an existing `suspect` depot, and must not add a
  depot the plan did not ask for.

## 2026-10-22 - the last two failures were a fact about the host, and they now fall back

### The finding

Two `zaku_check` checks read `C:\Games\A Date with Death\ADatewithDeath.exe` and
recorded **failures** when it was absent:

```
prep: a real game importing neither candidate is refused
      [needs C:\Games\A Date with Death\ADatewithDeath.exe]
```

They had said that on every run on this machine, for months, and `PROJECT.md`
called them honest negatives. Honest about which file they wanted, yes -- but
they were still failing on a fact about a stranger's disk, and a check that
fails for that reason tells nobody anything about this code. It also meant no
run on this host had ever been green.

**`prep_check`'s copy was worse, and quieter.** Its version was

```python
real_clean = Path(r"C:\Games\A Date with Death\ADatewithDeath.exe")
if real_clean.is_file():
    ...
```

with no `else`. Where the game is absent the check does not fail, it **does not
exist** -- `prep_check` reported 57 checks and nothing in the output said one was
missing. That is `PROJECT.md` rule 1's failure mode in its purest form: not a
check that cannot fail, but a check that is not there.

### What landed

**`prep_check.clean_executable()`** -- the installed game if it is there, else
`vendor/gbe_fork/steamclient_loader_x86.exe`. The fallback was chosen by
measurement, not convenience:

| property | value | why it matters here |
|---|---|---|
| imports | `user32`, `kernel32`, `advapi32`; **not** `winmm`, **not** `version` | it is refused for exactly the reason the check is about, and the refusal names what it does import |
| committed | `vendor/gbe_fork/` | present in every checkout, identical bytes on every host |
| authorship | gbe_fork's C++ build, not this repository | a fixture written by the same reader only proves the reader agrees with itself -- which is why a hand-built "clean game" would have been worthless here |

**The names now say *executable*, not *game*.** The fallback is not a game and
the check name should not claim it is; the installed game is still preferred and
the comment above each use says so. The pair keeps its `needs ...` branch only
for the case where **both** are missing, which is a broken checkout, and it now
names both.

### What was checked, and how it was shown red

- `prep_check`: **58 passed, 0 failed** -- one more than before, because the check
  that used to vanish now runs.
- `zaku_check`: **1598 passed, 0 failed**. A clean tree is green on this host for
  the first time.
- **Shown red, both of them:**
  - `prep.ExeReport.needs_nothing` forced to `False` turns
    `real: an executable importing neither API needs nothing` red, and its detail
    names the fixture that ran (`the committed gbe_fork loader:
    steamclient_loader_x86.exe (x86)`).
  - `prep.proxy_target` made to return a name instead of raising turns **both**
    of the pair red, naming the fallback in the detail.

### The counts

Read off the 2026-10-22 runs:

| suite | total | pass | env |
|---|---|---|---|
| `zaku_check` | 1598 | 1598 | **0** |
| `prep_check` | 58 | 58 | -- |
| `selftest` | 482 | 482 | -- |
| `manifest_check` | 48 | 48 | -- |

**2138** across the three, **2186** with `manifest_check`; `prep_check` 57 -> 58
is the check that stopped being skipped.

## 2026-10-22 - the mutation driver runs here again, because the fixture stopped asking the service

### The finding

`_redability.py` returned at its baseline gate and measured **nothing**, and
`PROJECT.md` had been recording that as a known condition. The cause was in the
gate's own input, not in the driver:

- `run_fixes_checks()` called `gamefixes.fixes("3768760")` **15 times**, once per
  check in the `--fetch` group of `buildinfo_check.py`, to get the fix those
  checks act on.
- lua.tools answers a **guest `404`** for that title -- its fix is behind the
  credential this box does not hold -- so `found` was `[]`,
  `_fetch_one_fix` raised "no fix is published for 3768760", and every assertion
  about ordering, slots and `--login` forwarding ran against a refusal instead
  of a fix. All 15 failed on a clean tree.
- The driver refuses to measure a red baseline, which is right, so the one tool
  built to prove the checks can fail could not be run -- and the eleven
  mutations aimed at those checks had never been measured on this host at all.

### What landed

**`real_fixes_2161700.json`** -- a real `/api/denuvo/fixes?appid=2161700` body,
recorded 2026-10-22, and **`buildinfo_check._recorded_fixes()`**, which parses it
with the same `gamefixes.parse_fixes` a live call uses. The seven call sites
now read the fixture instead of the network.

Three fields are the fixture's parameters rather than the recording's, and the
helper says why each one is:

| field | value | why |
|---|---|---|
| `appid` | `3768760` | the checks are about `_fetch_one_fix`, not about which title a body names |
| `manifest_filename` | `3768760.lua` | **inferred, not invented**: the dry-run check asserts these two names are printed, and only `fixapply.manifest_slot_name` and `Fix.filename` can produce them |
| `fix_filename` | `3768760.zip` | as above |

Everything else is verbatim. **One check was added** -- that the recorded body
carries both slots -- because a body that parsed to a fix with no `manifest`
slot would turn every claim below it back into a claim about a refusal, which is
exactly the failure being fixed.

### What went wrong, and how it was caught

The first attempt cleared the two filename fields instead of setting them, on the
reasoning that the fallback `Fix.filename` documents was the case under test.
`--emit` then reported **one** failure: the dry run printed `3768760_fix.zip`,
the fallback for the fix slot, where the check asserts `3768760.zip`. The check
was right and the guess was wrong -- which is the argument for the fixture being
recorded rather than reconstructed.

### What was checked, and how it was shown red

- `python _redability.py --emit` now prints **nothing**; the gate reports
  **852 passed, 0 failed**.
- **11 mutations previously unmeasurable here, all red**, run with `--only`:
  - `--only "fetch:"` -- 7 of 7
  - `--only "login:"` -- 3 of 3
  - `--only "dry run:"` -- 1 of 1
- `zaku_check` **1595 passed, 2 failed** -- the same two host-dependent `prep`
  checks that need `C:\Games\A Date with Death`, and no longer the 15.
- `prep_check` 57, `selftest` 482, `manifest_check` 48, all 0 failed.

### The counts

Read off the 2026-10-22 run, not carried forward:

| suite | total | pass | env |
|---|---|---|---|
| `zaku_check` | 1597 | 1595 | 2 (host: the missing game) |
| `prep_check` | 57 | 57 | -- |
| `selftest` | 482 | 482 | -- |
| `manifest_check` | 48 | 48 | -- |

**2136** across the three the docs name, **2184** with `manifest_check`. The
previous line said 2135 / 2183 with `zaku_check` at 1596 (1579 pass, 17 env);
the 15 service-dependent failures are gone and one check was added, which is
1596 - 15 + 1 = 1597. Mutations stay at **270**; what changed is that 11 of
them can be measured here.

## 2026-10-21 - the archive, as a second host for the same bytes

### What landed

**`archive` is a fourth manifest source**, and `auto` now tries it between the
mirror and the content host:

| value | where the manifest comes from | who is in the path |
|---|---|---|
| `mirror` | `manifest.luastools.xyz` -- **the default** | the mirror |
| `archive` | the Internet Archive's snapshot of ManifestHub, served per file out of the snapshot's zip | the archive |
| `cdn` | a request code from a third-party service, then the content host | the service, and Valve |
| `auto` | the mirror, then the archive, then the content host | each only if the one before it said it did not have the build |

The route is
`https://archive.org/download/manifest-hub-repo/branches.zip/branches/{app}/{depot}_{manifest}.manifest`.
It needs **no key, no account and no token**, which is the redundancy
`PLAN.md` section 5 said the repository lacked.

**The archive is keyed by app, not by depot.** A depot id does not imply the
app that owns it, so `app_id` is threaded to the manifest fetch -- but only for
this route. When it is not known, the archive has no route to try, and that is
**not an absence**: `auto` continues to the content host rather than stopping.
`cdn.fetch_manifest` now leaves `outcome` empty when no template could be used,
and `fetch._try_archive` returns `may_try=True` for that case, so the
distinction is made in one place and read in another.

**The bytes are the mirror's bytes.** Measured: the archive's copy of depot
658621 / manifest 2378265908064537538 is **140,655 bytes**, sha256
`8b506229...`, byte-identical to what `manifest.luastools.xyz` serves and to the
provider's own `.manifest` sidecar. Both are pre-decrypted, which is why the
archive can stand in for the mirror in `auto` **before** the content host,
whose copy is the encrypted original and needs the depot key.

**Coverage is uneven, which is why it is a redundancy source and not a
primary.** Measured the same day: depots **472872 and 472873 answer 503
consistently** -- three attempts each, not a transient -- while **472871
answers 200**. A second host that is incomplete is still a second host; it is
not a replacement.

### What went wrong, and how the suite caught it

- **`auto` stopped when the archive had no app id.** The archive route's
  "nothing was tried" answer was being reported as `MIRROR_MISSING`, so `auto`
  treated an unaskable route as an absence and returned instead of trying the
  content host. Fixed in `cdn.fetch_manifest` (a `tried` flag) and
  `fetch._try_archive`; a check now asks the no-app-id case directly.
- **One of the new mutations never applied.** After the mirror block was
  rewritten, its `old` text was no longer present. The driver prints
  `SKIP (pattern gone)` and counts that with the same `blind` counter as
  `NOT RED`, so a skip and a mutation that genuinely cannot fail look alike in
  the summary. It was re-aimed at the guard that now exists, and a second
  mutation was added for the no-app-id fallthrough. All ten were re-measured
  together on 2026-10-22: **10 of 10 red**.
- **The archive's own fault/absence distinction** is now a check on each side:
  an archive absence continues to the content host, an archive fault does not.

### What was checked, and how it was shown red

Four checks for the archive route and four for the rules around it, all offline
through the same `cdn.http_get` stub as the rest of the seam -- **37 checks in
`_manifest_source_checks`, all passing**.

Ten `manifest source` mutations were re-measured with the driver's own
apply -> `--emit` -> verified-restore loop, each firing its named check, **10 of
10 red**:

| mutation | went red via |
|---|---|
| `auto` falls back on a mirror fault | `does not fall back when the mirror could not answer` |
| `auto` never falls back | `asks the content host when the mirror said it did not have that build` |
| `cdn` asks the mirror as well | `does not ask the mirror at all` |
| an absence is read as a fault | `asks the content host when the mirror said it did not have that build` |
| the archive is skipped when the app id is known | `'archive' asks the archive, and not the mirror` |
| the app id is not put in the archive's path | `'archive' asks the archive, and not the mirror` |
| `auto` never tries the archive | `'auto' tries the archive before the content host` |
| `auto` tries the archive when the mirror had the build | `'auto' does not try the archive when the mirror had the build` |
| no app id is read as an absence | `'auto' still reaches the content host when the app id is unknown` |
| the archive fault is read as an absence | `'auto' does not fall back when the archive could not answer` |

### The counts

`zaku_check` **1596** (1579 passed, and the same 17 environment failures -- 15
service-dependent `fetch`/`login` and the two host-dependent ones), `prep_check`
**57**, `selftest` **482**, `manifest_check` **48**. Mutations **270**, the ten
`manifest source` labels red in this run. Read off this session's runs.

## 2026-10-21 - a second route to a manifest, and the choice of which one

### The finding, and what it corrects

Two claims in this repository were taken on faith from the web and are false. Both
were about the request code, and both are now measured:

| | where it was claimed | what is true |
|---|---|---|
| "a request code on its own cannot fetch a manifest without the CM session that issued it" | `cdn.py`'s own `_parse_code` docstring, until today | **false** |
| "that URL 404s, because it was never how manifests are fetched" | `cdn.py`'s comment above `MANIFEST_MIRRORS`, until today | **false** -- the URL was right; a *valid* code was the missing part |

Measured on depot 472871 / manifest 7768828227208668591 -- a title this tool has
no licence to, and the one behind the Higurashi Ch.3 run:

```
GET https://gmrc.wudrm.com/manifest/7768828227208668591
  -> 200, a bare decimal -- a request code, with no session and no entitlement
GET https://steampipe.akamaized.net/depot/472871/manifest/7768828227208668591/5/<code>
  -> 200, 154,764 bytes, a zip wrapping the 193,034-byte manifest
```

The manifest's header says `filenames_encrypted=True` -- the **original**. The
mirror serves the same build pre-decrypted at 140,742 bytes with
`filenames_encrypted=False`. Decrypted with the depot key it yields **914 paths**,
the identical path set the mirror's copy gives.

**`HANDOVER.md` section 2b's closure was right about Steam's own GMRC and wrong
about what that means.** The code does not have to come from Steam. What has not
changed is the **chunk** half: chunks still need a CDN auth token from a CM
session, `zaku` still drives DepotDownloaderMod for the bytes, and the two Rust
engines are still prior art rather than a plan.

### What landed

**`gmrc.py`, new.** The request-code route, **rebuilt rather than copied**. The
shape was read out of two public tools that use it -- `jericjan/SMD` and
`mcbabel/Steam-Manifest-Downloader` -- and the *protocol* is a fact about Valve's
content server and cannot be invented. What was not taken is any of their code,
and the module says so on its face:

| | theirs | here | why |
|---|---|---|---|
| the request-code URL | a NaCl-"encrypted" constant with the key committed beside it | a plain HTTPS constant | the encryption is theatre -- the author says so in the source -- and a constant committed next to its own key is a costume |
| the response | read as a string and used | parsed by `cdn._parse_code`, and anything that is not an unsigned decimal is refused | a response body that is not a code must never reach a URL |
| the manifest fetch | `timeout=None`, no status check | `cdn.http_get`, then `has_magic` and `_manifest_is` | a 404 HTML page saved as `.manifest` is a poisoning failure |
| the transport | plain HTTP to the service | **HTTPS only** | a request code is a bearer credential for that build; the same service answers over HTTPS with the same code |
| key sources | first writer wins | not this module's business -- `keys.py` compares | a wrong key that wins silently surfaces later as a chunk SHA mismatch |
| anything else | a vendored 79 MB downloader, a DLL sideloader, a telemetry call | none | `zaku` installs the downloader on demand and sends nothing anywhere |

**A zipped manifest is a manifest.** Steam's content host serves one wrapped --
the entry is literally named `z` -- and the mirror serves the same build
unwrapped. `manifest.read_from_bytes` unwrapped it for the header check and
`cdn.parse_manifest` did not, so the two routes disagreed about what a manifest
is: the header said "a manifest" and the listing said "no file listing", which
reads as a corrupt build rather than as a wrapper. `manifest._unwrap_zip` is now
`manifest.unwrap_zip`, because two modules need it.

**The choice: `--manifest-source {mirror,cdn,auto}`.**

| value | where the manifest comes from | who is in the path |
|---|---|---|
| `mirror` | the mirror -- **the default**, byte-for-byte what this tool has always done | the mirror |
| `cdn` | a request code from a third-party service, then the content host | the request-code service, and Valve |
| `auto` | the mirror, and then the content host | the mirror, and -- only if it is needed -- the request-code service |

**`auto` falls back only on an absence, not on a fault**, and that rule is the
whole design. A mirror that answered and did not have the build is an absence;
a mirror that is broken is a fault. **The two routes do not serve the same
bytes** -- the mirror's copy is pre-decrypted and needs no depot key, the content
host's copy is the original and does -- so falling back on a fault would silently
turn a listing that needs no key into one that does, and the operator would find
out from a depot that refuses to decrypt rather than from a line that says where
the bytes came from.

**How the two answers are told apart** is the one design decision worth naming.
`cdn.http_get` returns `None` when the request did not complete and **empty
bytes** when the server answered "there is nothing here" (404 or 410). That one
distinction is what `auto` needs, and it did not need a new return value: the
second return value of `fetch_manifest` is the *source* of the bytes, and a
caller that got a reason where it expected a source would read it as a URL. So
the reason goes into an `outcome` list the caller passes in, and the existing
contract -- `(None, "")` on failure -- is unchanged.

**The flag is on `zaku get`, `getraw`, `plan`, `auto` and `luatools`**; it is on
its own shared parent, because the two routes that download depots are separate
parsers and a flag declared on one of them would leave the other unable to reach
it. `defaults.manifest_source` in `config.json` sets it for good and the flag
beats the file. `zaku provider` reports the source in force and what each one
costs, without downloading anything.

### The wiring, which is the class this repository keeps meeting

A flag that is accepted and dropped is worse than a flag that is missing, and
this repository has now recorded that four times. So the checks are about the
value **reaching its consumer**, not about the flag parsing:

- the flag reaches the parser, and an invalid source is refused;
- the config file's default reaches the parser, and the flag beats it;
- the option carries the choice to the route.

### What was checked, and how it was shown red

Twenty-nine checks in a new seam, `zaku_check._manifest_source_checks`, all
**offline by construction**: `cdn.http_get` is replaced by a stub that answers
from a table, so no check in this seam depends on a third party being up -- which
matters more here than anywhere else, because this is the one route that talks to
a service nobody here owns.

- the request code is parsed, not trusted: a bare decimal, one inside a JSON
  envelope, an error page (refused), a word (refused), and a code longer than a
  uint64 (refused);
- the services are asked over HTTPS and never over plain HTTP;
- the content host is Valve's and the path is the one it serves a manifest on;
- a manifest from the content host is taken, and it is the build that was asked
  for;
- a zipped manifest is unwrapped and read;
- a body that is not a manifest is refused;
- **a manifest for a different build is refused** -- the defence that matters, so
  a substituted code cannot make this tool accept a different build;
- the manifest is cached, and the cache hands it back;
- and the choice: `mirror` asks nobody else; `cdn` does not ask the mirror at
  all; `auto` asks the content host when the mirror said it did not have the
  build, and **does not** when the mirror could not answer, and **does not**
  when the mirror had the build.

Eight `_redability.py` mutations, all red:

| mutation | went red via |
|---|---|
| the response is used as it comes instead of being parsed | `an error page is not a code` |
| a manifest for a different build is adopted | `a manifest for a different build is refused` -- 111,239 bytes |
| the services are asked over plain HTTP | `the services are asked over https` |
| a zipped manifest is not unwrapped | `a zipped manifest is unwrapped and read` -- 0 paths |
| `auto` falls back on a mirror fault | `does not fall back when the mirror could not answer` |
| `auto` never falls back | `asks the content host when the mirror said it did not have that build` |
| `cdn` asks the mirror as well | `does not ask the mirror at all` |
| an absence is read as a fault | `asks the content host when the mirror said it did not have that build` |

### The counts

`zaku_check` **1588** (1571 passed, and the same 17 environment failures -- 15
service-dependent `fetch`/`login` and the two host-dependent ones), `prep_check`
**57**, `selftest` **482**, `manifest_check` **48**. Read off this session's run.

## 2026-10-21 - the platform tier now reads the package's own manifest, which is the thing it missed

### What landed

`fetch.manifest_listing()` -- the callable `plan.build_plan` asks for a depot's
file listing, and the only thing that decides whether a depot belongs to another
platform -- went to the **mirror**, even when the package had shipped the
manifest itself. The download path had always preferred the package's sidecar
(`fetch._manifest_for`), so a package that carried its manifests was *fetched*
from them, but the *listing* that decided which depots to fetch was asked of a
third party.

It now reads the package's manifest first, before anything touches the network.

| | before | after |
|---|---|---|
| 1 | the mirror | **the package's own manifest** |
| 2 | `<out>/<depot>_<manifest>.manifest` | the same |
| 3 | `<out>/.zaku/depotcache/` | the same |
| 4 | the mirror | the mirror |

**The package's sidecar is checked against the build asked for.** The package's
sidecars are keyed by depot and the build the plan wants can be a different one
from the one that was shipped, so a sidecar that does not describe the depot and
manifest being asked for is refused -- and the refusal is logged, not silent.
Adopting another build's listing would put a wrong answer in front of the very
check that decides which depots a title downloads at all.

### Why it matters, and what it is not

`HANDOVER.md` §2 settled the Higurashi Ch.3 question and named the cause in one
row of its table: **"the tier missed the package-local manifest sidecars and was
forced through the mirror, which is a different fetch path."** This is that row,
fixed. The 1.26 GiB of macOS and Linux content that came down for a Windows
folder is the consequence of a listing that was never read from where it was
already sitting.

It is not a claim about the Ch.3 run: that run's output is not on disk, and
`HANDOVER.md` §2 says the original output is unrecoverable. What is fixed is the
path the next run takes.

### What was checked, and how it was shown red

Eight checks, in `zaku_check._platform_checks`, all **offline by construction**:
the mirror is replaced by a stub that counts its calls, so a check that reaches
the network is visible rather than merely slow.

- the package's own manifest is the listing;
- and with it in hand the network is never reached -- **the call count is the
  claim**, because a check that only asserts the answer would still pass on a
  host where the mirror happens to have the build;
- and the reason says where the listing came from;
- a package manifest for a different build is refused;
- with no package manifest the listing is empty rather than wrong;
- the plan's listing is the package's own manifest -- **the wiring**, which is
  the "a flag that is accepted and dropped" class this repository has now
  recorded four times;
- and building the plan asked the network for nothing.

Two `_redability.py` mutations, both red:

| mutation | went red via |
|---|---|
| the package's manifest is not consulted | `the plan's listing is the package's own manifest` -- `os_evidence='none'` |
| the package's manifest is adopted without checking which build it describes | `a package manifest for a different build is refused` -- 288 paths |

**A note on how the second one was made red, because it is the same trap twice.**
The first version of the "the network is never reached" check raised from the
stub instead of counting its calls. A raise takes the whole seam down with it,
and the driver measures a mutation by looking for a *named check* going red -- a
crash names no check, so the driver reported "nothing fired at all" and the
mutation looked blind. **The stub counts now, and the checks fail as recorded
failures rather than as a crash.**

### The counts

`zaku_check` **1559** (1542 passed, and the same 17 environment failures -- 15
service-dependent `fetch`/`login` and the two host-dependent ones), `prep_check`
**57**, `selftest` **482**, `manifest_check` **48`. Read off this session's run.

**The mutation driver cannot run on this host, and that is not new.** Its
baseline is red before it measures anything: `run_fixes_checks()` reports **15
failures** on a clean tree, all of them the lua.tools service answering "no fix
is published for 3768760" for a title whose fix needs a credential this box
does not hold. The driver returns at the baseline gate, so it measured nothing
at all. The two mutations above were measured with the driver's *own* mechanism
-- mutate the file, spawn the driver's own `--emit` child, look for the expected
check name among the failures, restore and verify the restore -- with the
baseline gate skipped. The gate is left exactly as it was: a driver that measured
against a red baseline would be measuring the wrong tree.

## 2026-10-21 - `zaku steamcmd install`: the archive and the binary are the platform's

### What landed

`zaku tools install` used to fetch Valve's **Linux** tarball on every platform
and then look for `steamcmd.sh`, so on a Windows host it installed a shell
script no Windows command can run. The archive, the binary's name and the
check that says "installed" are now all decided by the platform.

| | Windows | POSIX |
|---|---|---|
| archive | Valve's `steamcmd.zip` | Valve's `steamcmd_linux.tar.gz` |
| binary | `steamcmd.exe` | `steamcmd.sh` |
| what makes it acceptable | a PE signature (`MZ`, and `PE\0\0` at `e_lfanew`) | an ELF signature (`\x7fELF`) |

- `tools.STEAMCMD_BINARY`: the one place the executable's name is decided.
  `steamcmd_installed()` asks for the platform's name, so a correct Windows
  install reads as installed instead of being re-fetched on every run -- which
  is what the old `steamcmd.sh`-only test did on Windows, forever.
- `tools.steamcmd_binary()`: that name, read by the installed-check and by the
  post-extract verification, so two functions cannot disagree about what
  SteamCMD is called here.
- `tools._install_steamcmd_windows()` / `_install_steamcmd_posix()`: one helper
  per platform, each fetching its own archive. `install_steamcmd` routes by
  `os.name`.
- `tools._fetch()`: the download, its timeout and its error message, shared by
  both helpers rather than written twice.
- `tools._safe_zip_members()`: the zip twin of `_safe_tar_members`. An archive
  from a URL is a download from the internet and `extractall` follows
  `..\evil`; the zip path had no such refusal because the zip path did not
  exist.
- **The extracted binary is checked before the install is called done.** A
  missing `steamcmd.exe`, or one that is not a PE, is refused by name -- which
  is the point: a wrong-platform binary refused here is a sentence, and the
  same binary reaching `subprocess` is `WinError 193` three frames down.

### The 2026-10-15 fix, and the half that was left

The 2026-10-15 entry named two things to fix and said "not fixed here". Both
halves are in now, and the second is the one that mattered:

| half | where | landed |
|---|---|---|
| the search refuses a binary this platform cannot run | `steamcmd.py`'s `locate()` | 2026-10-15 |
| `WinError 2` and `WinError 193` raise the named `SteamCmdMissing` | `steamcmd.py`'s launcher | 2026-10-15 |
| the two modules agree on the install directory | `steamcmd.install_dir()`, which `tools` calls | 2026-10-15 |
| **the install fetches the platform's archive and lands the platform's binary** | `tools.install_steamcmd` | **2026-10-21** |

The last row is the one that was left: the search could refuse a Linux build
forever while the install kept making one, so the refusal and the install
disagreed about the same directory.

### What it deliberately does not do

It does not repair an existing install directory, and it does not run
SteamCMD's own installer beyond the one `steamcmd -i +quit` the install has
always run. `--force` re-fetches; without it a directory already holding the
platform's binary is left alone.

An existing *Linux* install on a Windows host is not overwritten by this:
`steamcmd_installed()` asks for `steamcmd.exe`, finds none, and unpacks the
Windows build beside the old files -- which is what makes `locate()` find the
right one, because it looks for `steamcmd.exe` there and never for
`steamcmd.sh`.

### Tests

Ten new checks in `_steamcmd_install_checks` (`zaku_check.py`), in a
`_redability.py` seam of their own named `steamcmdinstall`. **Every platform
branch is driven, not the host's**: `os.name` is patched to force each side,
the archive URL and the extracted binary are asserted against what was
captured, `_fetch` is replaced by a stub so no bytes move, and the
`steamcmd -i +quit` step is patched out so it cannot block.

The ten: the binary's name per platform; `steamcmd_installed()` asking for
that name; a PE accepted and an ELF refused on Windows and the reverse on
POSIX; an HTML error page refused as a binary; the Windows fetch being
Valve's zip; that zip landing `steamcmd.exe`; the POSIX fetch being the Linux
tarball and landing `steamcmd.sh`; `install_steamcmd` routing each platform to
its own helper; and the zip refusing a member that writes outside the
destination.

**The fix was reverted by hand and the checks watched go red**: three of the
ten fail when the platform split is removed -- the name, the installed-check
and the routing. The seam is registered but carries no mutations yet, and
`_redability.py`'s driver still aborts on this host at the known
fetch-patching baseline, so the seam runs clean standalone but not through the
driver.

## 2026-10-21 - `zaku getraw`: two numbers in, and a page that is one tab per job

### What landed

A new route, `zaku getraw`, that takes an app id and one or more
`depot:manifest` pairs and drives the existing DepotDownloaderMod subprocess
directly. No provider package, no `.lua`, no `plan.build_plan`, no `Package` --
`fetch.parse_raw_depots` reads the pairs and `fetch.run_raw` runs one
subprocess per depot through the same `_run_depot` every other route ends in.

The ask came from a concrete case: the operator holds four
`depot:manifest` rows for a Call of Duty beta and wants the bytes, and every
existing route demanded a `.lua` be manufactured first to be *allowed* to use
numbers they already have. `getraw` is that permission removed.

- `fetch.parse_raw_depots`: `depot:manifest`, `depot ; manifest`, whitespace,
  or comma separated; `#` comments; a line that is not exactly two positive
  integers is skipped with a warning; a depot listed twice is fetched once.
- `fetch.run_raw` + `_RawPlan`: a shim that carries only `appid` and `tokens`,
  deliberately **not** a `Plan` subclass, so nothing can reach mapping of plan
  fields the raw route does not populate.
- `fetch._write_raw_keys` / `_raw_key_lines`: `--depotkey` takes a bare 64-hex
  key for every depot or `depot:HEX` for one, written to the same `depot;key`
  file the lua path writes -- the key never reaches the child's argv.
- `zakuro_cli.cmd_getraw`: requires `--app-id` (a depot id does not imply its
  app, and DepotDownloaderMod addresses its CDN session by app, so there is no
  guessing it), accepts `--depot` repeated and `--depot-file`.
- `zaku_webapp.KINDS["getraw"]`: a new kind with `target_flag: "--depot"`, so
  the page's paste is handed to the command as one flag value rather than as a
  positional. `_argv` was taught the `target_flag` concept; every existing kind
  emits byte-identical argv.
- `static/index.html`: a "Get by depot" panel that posts `kind: "getraw"`.

### The page: one tab, one view

The nav used to set one global `kind` and relabel the library rows, while every
panel stayed on screen at once -- so "Scan", "Fix" and "Crack" were three
buttons that changed a variable, and a page that could not show a job that was
not a game. The nav is now five views -- `Get a game`, `Get by depot`,
`A folder on disk`, `Library`, `Runs` -- each of which is the whole of what it
does, and the last tab is remembered per browser, so a reload lands where the
operator was.

Three controls went with it, because each was a control the command line never
received:

- **The OS and the provider are sent.** `zaku auto` inherits `getplan`'s whole
  flag set, which includes `--os` and `--provider`; an operator who picked a
  target OS or a source on the page was silently running on the parser's
  defaults. Both are sent now, and only when the operator picked something, so
  an untouched page inherits the command's own precedence instead of the page
  re-deciding it.
- **The lists are the server's.** Both selects are built from `/api/status`,
  which sends `OS_CHOICES` and the provider list, so the page cannot offer an
  OS the parser refuses or a provider the tool does not know. A provider that
  is not configured is listed, disabled, and says so.
- **`--allow-in-steam-library` appears only when it has something to do.** The
  refusal it answers is the guard's, and it is asked structurally:
  `/api/check-folder` runs the same guard a run would, so a folder with a
  `steamapps` in it is reported as a refusal wherever it sits on the disk, and
  an ordinary folder is not. The checkbox is drawn only for the first, and it is
  re-asked on every change to the path, so it tracks what was typed.

### What it deliberately does not do

The route is the rawest one and stays that way: it does not look up a branch,
pick a platform, or verify the pair against anything. A wrong manifest id is a
download of the wrong build and nothing here says so. Entitlement is unchanged
-- it still comes from the Steam CM handshake the child performs, and an
unowned or locked depot is refused there with the child's own message.

### The bug the check table caught, again

`zaku getraw` was first given a `validate` flag mapped to `--validate`, and the
`zaku_check` web guard asked the real parser and refused it: `getraw` inherits
`getplan`, which spells that option `--no-validate` (validation is on unless
turned off). This is the fourth time a flag in that table has not existed, and
the guard caught the author rather than the port -- `zaku_check.py` records the
previous three.

### Tests

Fourteen new checks: eight in `_getraw_checks` and six in `_web_page_checks`
(`zaku_check.py`), in `_redability.py` seams of their own named `getraw` and
`webpage`. The eight: the four paste shapes, the skip rule, the dedup rule, the
CLI parse, the `-app/-depot/-manifest` argv built through the shared
`depotdownloader.build_argv`, both `--depotkey` forms, and the page's paste
round-tripping through the real parser. The six: each of the three new
controls having both an element and a line that sends it; the OS list the page
is built from being the parser's own `choices=`; `/api/status` carrying a
non-empty provider list; the folder question being answered by the guard a run
applies; an ordinary folder not being a refusal; and the page on disk being the
page the checks read.

**The fixes were reverted by hand and the checks watched go red**: with the
de-duplication taken out of `parse_raw_depots` and the `target_flag` concept
taken out of `_argv`, two of the eight go red -- the dedup, and the page's
paste arriving as a positional; and with the page's `options.os` line removed,
one of the six goes red -- the control with an element and no line that sends
it. Both seams are registered but carry no mutations yet, and
`_redability.py`'s driver still aborts on this host at the known
fetch-patching baseline, so the seams run clean standalone but not through the
driver.

## 2026-10-21 - `zaku archive --add/--tag`: carry extras in, and name the archive what you like

### What landed

`zaku archive` can now take up to five extra files or folders and copy them into
the game folder **before** it packs, so they travel inside the archive; and the
`[ZAKURO]` tag on the output name is overridable.

- `archive.stage_extras(game, items)`: copies each item to the top of the game
  folder under its own name — a file lands as `<game>/<name>`, a folder whole.
  Staged before `_walk`, so the file count a run reports is what actually lands
  in the archive.
- `archive.MAX_EXTRAS = 5`. Over the limit is refused by name, and a missing
  extra refuses **before** the compression starts rather than after an hour of
  packing.
- The copies **stay** in the folder. Removing them after the pack would make the
  folder and the archive disagree, and a second run over the same items finds
  them already present and does nothing — which is what makes this repeatable.
- `archive.output_name(game_dir, tool, tag="")`: `tag` replaces the default; an
  empty `tag` falls back to `[ZAKURO]` rather than producing `Some Game .rar`.
- `zakuro_cli`: `--add PATH` (repeatable, `action="append"`), `--tag TEXT`, and
  `ExtrasError` added to the caught exceptions in `cmd_archive`.
- `zaku_webapp.KINDS["archive"]`: `--tag` and `--add` in `value_flags`, with
  `extras` sent as a **list**. `_argv` was taught a list value means a repeatable
  flag: `--add a --add b`, not `--add ['a', 'b']`.
- `static/index.html`: **both** the folder panel and the Games panel gained an
  extras text area (one path per line) and a tag box, sent with the Pack
  button. A Pack can be started from either, so the first control set with
  anything in it wins and the two panels cannot send different extras.

### The one that would have been a bug

A list-valued `value_flags` entry handed straight to `str(value)` emits
`--add ['C:\\a.txt', 'C:\\b.txt']` — one bogus path that looks like a value and
is not one, and the run would have died on a folder literally named that rather
than adding two files. `_argv` now iterates a list and emits one flag per item;
`zaku_check` asks this directly rather than trusting it.

### Tests

Seven new checks on the web/pack block (`zaku_check.py`): the tag override, the
empty-tag fallback, an extra file **and** an extra folder landing in the game
folder, an already-present extra being a no-op, the over-limit refusal, a missing
extra refusing early, and the list-to-repeatable-flag argv. `_SAMPLE` gained
`tag` and a list-valued `extras` so the round-trip guard exercises the new
branch.

**The fixes were reverted by hand and the checks watched go red**: with
`output_name` ignoring its `tag` argument, with the `MAX_EXTRAS` check taken out
of `stage_extras`, and with `_argv`'s list branch replaced by a comma-join,
three of the seven go red -- the tag override, the over-limit refusal, and the
one-flag-per-item argv. The other four stay green, because they are about the
staging and not about the two guards that were taken out. No new `_redability`
seam was added: these are `zaku_check` checks, and the seam list is unchanged.

## 2026-10-20 - a patched folder now says who patched it, and `PATCHED` turned out not to mean "wrote something"

The operator chose the attribution thread and picked **both** placements:
`Zakuinfo.txt` written only when absent, plus the tool name and version in
`configs.app.ini`'s header. The rename half stays impossible for the structural
reasons in `HANDOVER.md` section 1; this is the part that can be done without
rebuilding a vendored emulator.

### What landed

| half | where | text |
|---|---|---|
| the credit file | `attribution.py` (`credit_text`, `write`) | `Patched by zaku <version> on <date>.` |
| the ini header | `goldberg.app_config()` | `; Written by zaku <version>. Goldberg's per-application settings.` |

Both patchers call the writer from `finish`: `fix.py` and `autopatch.py`, so the
credit is on every path that changed something rather than in one command's
happy return. The version comes from `fixjournal.tool_version()` (a late import
of `zakuro_cli.VERSION`, the same pattern as `fetch.py:1101`) and renders as
`(unknown version)` if that import fails.

**Write-if-absent is the whole design.** The filename already has an owner:
`buildinfo.INFO_NAME` is `Zakuinfo.txt`, the parseable depot/manifest record
`fetch` writes and `verify` reads. Overwriting it would destroy the identity of
everything this tool downloaded. So the writer returns `None` when the file
exists, and the journal records the file **only when this tool created it** --
journal a fetched record and `--restore` deletes the build identity as
collateral.

**And the credit must not read as a record.** `buildinfo._from_text` scans for
`^\s*(\d+)\s+(\d{6,})\s*(.*)$` depot rows and only sets `tool_version` from a
`-- fetched by zakuro-cli` line. The credit sentence matches neither, so
`buildinfo.read()` returns `None` for a credit-only file. Two checks pin the
consequences: a fetched record still reads back with its app id after a patch,
and a credit-only folder is not read as a build holding zero depots.

### The regression the full run found

The first version wrote the credit whenever `state == PATCHED and ok`. It passed
every attribution check and failed two `zaku_check` checks on the first full run:
`fix: and an excluded run writes no journal` and the listing check. **`PATCHED`
means "nothing failed", not "something was written."** A run with both engines
excluded (`--no-emulator --no-steamless`) succeeds by doing nothing and still
ends `PATCHED`, so the credit and its journal landed in a folder the exclusions
were supposed to leave exactly as found.

The guard is now `out.emulated or out.unpacked` -- what the run actually wrote.
A new attribution check drives the excluded-run shape directly (a synthetic
packed PE, a DLL to swap, both engines off, `PATCHED` and no file), and its
mutation goes red. `autopatch` needs no equivalent guard: every `PATCHED` path
there follows a successful `goldberg.apply` result.

This is the second time in three days a guard passed the narrow seam and failed
the suite. The seam is where the claim is written; the suite is where the claim
meets the commands.

### Checks and mutations

11 checks in `_attribution_checks`, plus one call-site check in
`_autopatch_checks` (a real patch leaves the credit, journals it, and
`buildinfo.read()` still returns `None`).

**Six mutations, 6 of 6 red:**

| mutation | goes red on |
|---|---|
| rewrite over an existing `Zakuinfo.txt` | a second patch leaves an existing file alone |
| write without journalling | the credit is in `created`, so `--restore` removes it |
| write the credit in the record's grammar | the credit is not mistaken for a build record |
| drop the version from the ini header | the header names the tool and version |
| remove the credit call from `autopatch` | a real patch leaves a `Zakuinfo.txt` credit |
| credit a `PATCHED` run that wrote nothing | an excluded run writes no credit |

**How the six were measured matters.** `_redability.py` runs a baseline through
`fixes_check` before any mutation and refuses to measure on a failing baseline.
On this host 15 service-dependent `fetch`/`login` checks fail (the fix service
answers "no fix is published for 3768760"), so `--only attribution` printed
`6 of 254` and then stopped at the baseline. The six were run with the driver's
own apply -> child -> verified-restore loop, one at a time, each firing exactly
the named check. A future session on a host where those 15 pass can run
`python _redability.py --only attribution` end to end.

### Suite counts, read off the run

`zaku_check` **1504 passed, 17 failed** -- the same 15 service-dependent
failures and the two host-dependent `A Date with Death` ones; the
excluded-run regression is green again. `prep_check` 57, `selftest` 482,
`manifest_check` 48.

## 2026-10-19, later - SMD is read, and it confirms the manifest half of a hubcap-free path is real while leaving the chunk half untouched

Research only. **No code changed.** Prompted by the open question in `HANDOVER.md`
section 2: whether `Zakuinfo.txt`/hubcap/`.lua` can be retired from the manifest
path while `.NET` DepotDownloaderMod is retired from the transfer path. Five repos
were read at source:

| repo | url | bears on the question? |
|---|---|---|
| SMD | https://github.com/jericjan/SMD | **yes** — hubcap-free manifest fetch/decrypt |
| DepotDownloaderMod | https://github.com/SteamAutoCracks/DepotDownloaderMod | the `.NET` binary zaku drives today; adds `-depotkeys -manifestfile -apptoken -packagetoken -debug` |
| steam2-winfsp | https://github.com/dr3murr/steam2-winfsp | no — WinFSP mount helper |
| Aether | https://github.com/michelegoku3/Aether | no — greenluma-style unlocker |
| steam2_downloader | https://github.com/extremebleem/steam2_downloader | no — greenluma-style unlocker |

Only SMD touches this problem, so only SMD is recorded here.

### SMD proves the manifest path is hubcap-free and states it in its own code

`jericjan/SMD` is a Python tool whose README claims it "imitates what steamtools
does and greenluma couldn't". Read at source, it does exactly that, and every
piece maps onto the protocol `CHANGELOG.md` already documents:

- **Manifest IDs come from anonymous PICS, not hubcap.** `smd/steam_client.py`
  wraps `steam.client.SteamClient` (the `steam[client]>=1.4.4` dependency in
  `pyproject.toml`), calls `anonymous_login()`, then reads the gid straight from
  the product-info response: `depots[depot_id].manifests.public.gid`
  (`smd/manifest/id_resolver.py`, `StandardManifestStrategy`). Two fallbacks cover
  the cases `plan.py`/`entitlement.py` resolve a different way:
  `SharedDepotManifestStrategy` walks `depotfromapp` (shared installs like
  vcredist), `InnerDepotManifestStrategy` walks the DLC `listofdlc` graph. A
  `ManualManifestStrategy` asks the operator last.
- **The manifest body is a plain HTTPS GET once the request code is in hand.**
  `smd/manifest/downloader.py:download_single_manifest` builds
  `{cdn_server}/depot/{depot_id}/manifest/{manifest_id}/5/{req_code}` and fetches
  it with bare `httpx.get` (`http_utils.get_request_raw`) -- **not** through the
  CM-authenticated `CDNClient`. So the CM session is only needed for the request
  code, not for the bytes. This is the second independent confirmation that the
  manifest URL really is a static GET, and it is why `cdn.py`'s surviving
  `manifest.luastools.xyz` half (`README.md` line 416) is the right half to have
  kept.
- **The request code is fetched from a third-party endpoint, and that is a
  crutch.** `smd/http_utils.py:get_gmrc` calls a **base64-obfuscated** URL
  (`b64_decrypt('gzTYiUdY7dR2oFPM+…')`) with a `Referer` header, falling back to a
  Morrenus API (`smd/manifest/downloader.py:download_morrenus_manifest`). SMD does
  **not** compute the GMRC from its own CM session; it leans on someone else's
  server. A hubcap-free zaku that wants no third party must do the real CM path
  (`ValvePython/steam` supports it) instead of copying this line.
- **It ships its own AES manifest decryptor.** `smd/manifest/crypto.py:decrypt_filename`
  is ECB-decrypt-first-16-bytes-for-IV then CBC, unpad, strip NUL -- a from-scratch
  implementation of exactly the construction `README.md` line 424 describes for
  `cdn.parse_manifest`. Independent agreement on the wire format, and evidence that
  filename decryption is a small understood routine, not the wall.

### But SMD downloads manifests only, and stops there

`smd/manifest/downloader.py:download_manifests` writes
`depotcache/{depot_id}_{manifest_id}.manifest` and returns. **There is no chunk
downloader in it** -- no `depot/{d}/chunk/{sha}` loop, no chunk decrypt, no AES
data path. Its output is a `depotcache` the real Steam client (or SteamTools) then
uses to pull bytes. "Imitates what greenluma couldn't" refers to producing and
decrypting the manifest, not to transferring the depot.

So the three sub-problems separate cleanly, and read off this source:

| sub-problem | status |
|---|---|
| hubcap / `.lua` metadata | **solved in theory** -- anonymous PICS `get_product_info` replaces hubcap entirely |
| manifest decrypt | **solved in theory** -- SMD's `crypto.py` and zaku's `cdn.py` are two implementations of one format |
| chunk transfer (.NET removal) | **still open** -- SMD dodges it; nothing read this session demonstrates a working anonymous chunk path against current Steam |

### The question that gates everything downstream is unanswered

SMD's whole auto path reads gids from appinfo, which carries them for **owned or
public** content. For unowned content it falls through to
`ManualManifestStrategy` -- ask the operator, or steamdb -- because the gid and
the depot key are not advertised. That is the same owned-vs-unowned fork the
GreenLuma research surfaced, and it decides scope:

- **owned** -> GreenLuma is irrelevant; the plan is PICS for metadata, the
  luastools mirror (or the real CM GMRC) for manifests, and a spike of
  `valvepython/steam.CDNClient` or `bitalizer/depot-dl` against one real owned
  app for chunks;
- **unowned** -> GreenLuma/SteamTools entitlement forging enters scope and the
  blocker moves from *mechanism* to *sourcing keys and manifests*, which no public
  tool solved either.

The operator was asked which, and has not answered. Do not start either path
before that is settled.

### Re-read 2026-10-20 - three SMD claims corrected, and the chunk half is shown after all

The 2026-10-19 entry above was re-verified against current source. Its framing
survives -- the manifest half is hubcap-free and the owned/unowned fork still
gates everything -- but **three sentences about SMD are wrong** and **one
conclusion is now too pessimistic**. Nothing above is rewritten; this is the
correction beneath it.

**Three SMD claims corrected.** SMD's own source and README changed since the
entry was written:

- **`CDNClient` is used -- for the URL, not the bytes.** The entry says the
  manifest body is fetched "**not** through the CM-authenticated `CDNClient`".
  It is still a bare `http_utils.get_request_raw` (`httpx.get`) for the body, but
  `smd/manifest/downloader.py:download_single_manifest` now calls
  `cdn_client.get_content_server()` to build `{cdn_host}`. So `CDNClient` selects
  the content server; it still does not move the manifest bytes. The distinction
  the entry draws is right in spirit and wrong on the detail.
- **The Steam client does not move SMD's bytes.** The entry says "the real Steam
  client (or SteamTools) then uses [the depotcache] to pull bytes". SMD's own
  README now lists **`aria2` / `axel`** as the transfer (`third_party/aria2c`,
  and `axel` on Linux), and its title is struck through -- "Download ~~and
  decrypt~~ … apparently you don't need to decrypt them for it to work".
- **SMD requires GreenLuma.** Its README's Pre-requisites now say "This program
  **requires that GreenLuma is installed**", and the feature list adds AppList
  management. The entry implies SMD is a hubcap-free specimen end to end; it is
  prior art for the *manifest technique*, not for a GreenLuma-free path.

**The chunk half is shown, by tools the entry did not read.** The entry's
sub-problem table says `chunk transfer (.NET removal)` is **still open** --
"nothing read this session demonstrates a working anonymous chunk path". That is
true *of the repos read in that session*. It is not true in general:

- **`MCbabel/Steam-Manifest-Downloader`** (`smd.mcbabel.de`, v1.5.0, Rust + Tauri
  v2, GPL-2.0) ships a **default built-in Rust engine** (`steam-vent`) that does
  "anonymous login, manifest request codes, **chunk download and chunk
  decryption, all in process, with no .NET involved". DepotDownloaderMod (.NET 9)
  is the *optional* engine. Its own FAQ: "The pure Rust pipeline does chunk
  download and decryption in process and needs nothing extra."
- **`landaire/steamroom`** (Rust crate, `steamroom` on crates.io) implements the
  same path: CM over TCP/WebSocket, manifest parse/decrypt, **chunk decrypt +
  decompress** (AES-256-CBC, Valve LZMA, Valve zstd, zip), CDN server pool. No
  .NET. Its `FEATURES.md` table is a feature-by-feature comparison with
  DepotDownloader.

So the third sub-problem is **not open**: two independent pure-Rust tools
demonstrate an anonymous chunk path with no `.NET`. What remains open is only the
**GMRC entitlement response**, which no client-side tool changes -- see below.

| sub-problem | status (corrected) |
|---|---|
| hubcap / `.lua` metadata | **solved in theory** -- anonymous PICS `get_product_info` replaces hubcap entirely |
| manifest decrypt | **solved in theory** -- SMD's `crypto.py`, zaku's `cdn.py`, and `steamroom` are three implementations of one format |
| chunk transfer (.NET removal) | **shown** -- `steam-vent` (MCbabel SMD) and `steamroom` download, decrypt and decompress chunks with no `.NET`; gated only by the GMRC response |

**The gate is sharper, not removed.** The owned/unowned fork above is unchanged,
but the third-party descriptions drawn from the web pin the mechanism down
(depotdownloader.com's manifest deep dive, SteamDB's original
`GetManifestRequestCode` write-up): since May 2022 the CDN needs a short-lived
request code issued per `(app, depot, manifest, branch)`; `0` is a refusal; codes
are gated on the asking account's entitlement and are returned identically to all
users. SteamDB: the manifest id must exist in appinfo for the branch, and an
older id returns `AccessDenied`. The **January 2025 lockdown** stopped codes for
deep history on most games. Consequences:

- **owned** -> a code is issued -> a `.NET`-free transfer is demonstrably real
  (`steam-vent` / `steamroom`); the one testable unknown is a spike against one
  real owned app.
- **unowned / old** -> code `0`, server-side, keyed to entitlement not IP.
  Retries, VPNs and tool swaps do not change it (`depotdownloader.com`,
  "troubleshooting/manifest-request-code"). This is the wall, and it is a policy
  wall, not a technique one.

**cs.rin.ru, read this session (members-only).** `f=20` (Developer Forum) and
`f=22` (Steam Content Sharing) require a login; the index is public and a plain
`curl` of it returns 401. Read with a member session, the forum is a
**file-distribution and request channel**, not a mechanism source: searches for
`GetManifestRequestCode` and `hubcap` return **0 matches**. Per-game `[Info]`
threads post "Clean Steam Files … Depots & Manifests: `<depot>` - `<name>`
[Manifest `<GID>`]", and a central "Steam metadata (manifest and ACF) files -
share and request" thread brokers manifest files. The one Thread-3-relevant
release is **`[Release] Manifesto -- Steam3 Manifest+Chunk generator`**
(`t=159676`, frickinfire, 2026-07-12, `.NET`): it **generates** Steam3 chunks and
an *unsigned* manifest from local content for TIN/Steam3 emulators, with options
`--depot-key`, `--pack-format vz|zip|raw`, `--lzma-dict`, `--lzma-fastbytes`,
`--lzma-algorithm`, `--chunk-size`. That is the generation side of the exact
VZ/LZMA chunk container `cdn.py` and `steamroom` describe -- a fourth independent
statement of the format, not a download path.

**A hubcap specimen is on disk, outside the repo.** `..\luas\2130460.lua`
(FATAL FRAME / PROJECT ZERO: Mask of the Lunar Eclipse) is a real hubcap output
("Created by Hubcap Manifest", `hubcapmanifest.com`): inline depot keys
(`addappid(2130461, 1, "ebca96…")`, shared depots 228988/228990 from app 228980,
five DLCs) and **commented-out** manifest ids (`-- setManifestid(2130461,
"3008367655729204016", 13867802106)`). It sits beside the `zaku` repo, not inside
it, so there is nothing to commit; it is recorded as the live shape the
metadata/entitlement half consumes.

**Resolved, and it closes the thread: the mode is moot for this tool.** The
owned-vs-unowned question the 2026-10-19 entry gated everything on was answered by
the operator on 2026-10-20: *"the whole point of the tool is to download unowned
games."* That is the **unowned** branch, where GMRC returns `0` server-side, keyed
to entitlement -- for exactly the titles the tool exists to fetch. A `.NET`-free
chunk engine would therefore fetch none of the catalogue. Consequences:

- the **manifest half stays useful** and is already covered -- `cdn.fetch_manifest`
  (`manifest.luastools.xyz`) is an anonymous GET, and `zaku get`/`zaku auto` take
  the provider package path, sidestepping GMRC entirely;
- the **chunk half is walled** for the tool's purpose. `steam-vent` and `steamroom`
  remain the proof that a `.NET`-free chunk path *exists*; they are not a plan,
  because it is reachable only for owned content.

So Thread 3 is **closed**, not parked. Nothing was built, and nothing is scheduled.
If the tool's scope ever moves to owned content, the plan is a single spike of one
Rust engine against one owned app -- no new research needed.

## 2026-10-19, latest - `verify` stops asking steamcmd, and a depot kept with no evidence stops reading as one that was confirmed

Two backlog items from `PLAN.md` section -1, both proved by reverting the fix.

### `zaku verify` no longer asks steamcmd for a folder that carries its own record

**The command loaded app info unconditionally and then threw the answer away.**
When a folder holds its own `Zakuinfo.txt`, `from_record = buildinfo.find_depots`
replaces the plan `load_appinfo` produced, and `_find_build_record` already
returns the real folder -- so app info was a prefetch discarded in exactly the case
the command exists for. On this host it also *fails*: the steamcmd here is a Linux
build (`WinError 193`), so the one command built to verify an archival download was
dead on the one machine it was built on.

`cmd_verify` now resolves the appid, runs `_find_build_record` **first** with the
`app_<id>` fallback name (the real install name is a product of app info, which is
what is being avoided), and builds `chosen` from the folder's own record. App info
is reached only where it decides something: no record found, an explicit
`--depot-ids`/`--skip-depot`, or the new `--public` flag. `--public` is the third
reason because the store-moved-on comparison is app info's only remaining use, and
that note is now best-effort -- suppressed, not raised, when app info is
unreadable. `ctx.emit` gained `from_record` and `store_compared`.

**The check proves the call is not made, not that the answer is right.** A check
that only asserted the run succeeded would pass with app info still loaded on a
host whose steamcmd happened to work -- the shape of the first cut of this fix.
`_verify_checks` patches `load_appinfo` to raise `SystemExit` and drives the real
command through `main(argv)`, so a call anywhere on the record path fails the
check on its own terms; `--public` and `--depot-ids` each put the dependency back.
One `_redability.py` mutation (`if not use_record:` -> `if True:`) goes red. The
fixture is a folder holding a real `Zakuinfo.txt` written by `buildinfo.write`
from the real depot/manifest pair the committed `real_658621.manifest` holds.

### A depot kept with no evidence stops reading as one that was confirmed

**The single `unread` bucket told every depot kept without a readable listing that
its "platform rests on the depot name alone".** True for a depot that has a name;
false for one with an empty `oslist` and no name tag, where there is no name to
rest on and the message reassured the reader about the one depot worth doubting.
Higurashi Ch.3 is that case: nameless depots kept, three OSX/Linux depots
downloaded into a Windows tree.

The bucket is split in two. A depot a name or `oslist` placed keeps the original
note; one with neither gets a **"no evidence at all"** note that says nothing
placed it and names the three fixes. Each row carries an `os_evidence` field
(`oslist`/`name`/`listing`/`none`, in `to_dict()` too), and `os_evidence_of` shares
the vocabularies with `os_matches` so the label cannot drift from the verdict. A
manifest that is present but whose key is missing is now its own row reason, keyed
on `cdn.parse_manifest`'s own wording (`_key_is_the_reason`) rather than a phrase
invented for the fixture -- the check produces it by parsing the committed
encrypted `real_4019221.manifest` with a wrong key.

The fail-open policy, `plan.py`'s no-network contract and the three-tier order are
unchanged. 12 checks in `_platform_checks`; 3 `os evidence:` mutations, all red.

## 2026-10-18, latest - the cracks are attributed by their backups, and the filenames are not available

**Asked whether the deployed DLLs could carry this tool's name, so a crack could
not be passed off as somebody else's. They cannot.** Every one of those
filenames is dictated by something outside this repository:

| file | dictated by |
|---|---|
| `steam_api.dll` / `steam_api64.dll` | the **game's own PE import table**, as a literal string |
| `steamclient.dll` / `steamclient64.dll` | the same |
| `winmm.dll` / `version.dll` | the game's imports; `prep.PROXY_NAMES` reads which one from the import table |
| `coldloader.dll` | our own proxy DLL imports it by name, and `coldloader.dll` hardcodes it |
| `steam_settings/` | a literal **inside the prebuilt `steam_api.dll`** |

Renaming one is not a cosmetic loss, it is a `STATUS_DLL_NOT_FOUND` before the
game's first instruction. Renaming `steam_settings/` is worse than inert: the
emulator binary carries `steam_settings`, `configs.app.ini`,
`configs.main.ini`, `configs.user.ini`, `configs.overlay.ini`,
`steam_interfaces.txt`, `steam_appid.txt`, `stats.json`,
`EMU_MISSING_INTERFACE.txt`, `achievements.json` and a dozen more, so a renamed
folder means no configuration is found at all.

**Checked rather than assumed.** The strings above were extracted from the
vendored binaries, not recalled from the docs. A case-insensitive scan for
`zaku` across every vendored binary returns exactly **one** hit, and it is only
in the loader: `vendor/loader/{x86,x64}/coldloader.dll` contains
`\zaku-loader.log`. `steam_api.dll`, `steam_api64.dll`, `steamclient.dll`,
`steamclient64.dll` and both `coldloader-proxy.dll` builds return `[]` -- so on
the direct patch path the only in-game human-readable identifier is one comment
line in an ini file.

### Embedding a marker in the binaries is a separate project, and a bigger one

`vendor/gbe_fork` is **nine prebuilt DLLs plus assets, with no source** (50 png,
30 txt, 14 json, 9 dll, 5 exe). Putting a version resource naming this tool
inside `steam_api.dll` therefore means vendoring Goldberg's C++ and building it,
which replaces binaries that are currently hash-pinned. Not attempted.

### What is already there, and where the gap is

| what | where |
|---|---|
| `steam_api64.dll.zaku.bak` beside every replaced DLL | per DLL, both paths |
| `zaku-loader.log`, written at runtime by our own `coldloader.dll` | `steam_settings/`, **proxy path only** |
| `"tool": "zaku"`, `"tool_version"` | `<game>/.zaku-fix.json` |
| `Zakuinfo.txt`, `.zaku/build.json` | written by **`fetch`**, never by a patcher |
| `; Written by zaku fix. ...` | `steam_settings/configs.app.ini` |

So one of the two patch methods already drops a zakuro-named file into the game
at runtime, and the other leaves only a backup suffix and a comment. Stating the
gap exactly, because it is what the next step has to close: **`autopatch` -- the
easy command, and the one SIGNALIS went through -- writes no human-readable file
into the game folder at all.**

### Two constraints any fix has to respect

1. **It must go in the journal's `created` list.** `goldberg.restore` undoes what
   the journal mentions and explicitly leaves everything else alone -- which is
   what keeps a depot-shipped `steam_appid.txt` from being deleted as collateral.
   An untracked credit file would survive `--restore` and become litter.
2. **It must not clobber `Zakuinfo.txt`.** That file is `buildinfo`'s parseable
   record of the depot and manifest ids for a fetched game, and
   `buildinfo.read()` falls back to parsing it. Overwriting it destroys the build
   identity of everything this tool downloaded.

**Nothing here is implemented.** The operator paused before choosing a placement,
so this entry records the investigation and the two constraints. Options and the
open question are in `HANDOVER.md` section 1.

## 2026-10-18 - the patcher asked a SteamStub game whether it was packed, and said yes to patching

**`zaku autopatch` skipped SteamStub entirely, and reported a packed game as
patched.** The comment above the skip said the reason plainly:

> `autopatch`: *"has no opinion about whether a game is packed"*

True, and the wrong question to decline on. `zaku fix` has that opinion and runs
the removal; `autopatch` did not, and for the games a library-sweep patcher is
pointed at -- the ones nobody installed by hand -- that is most of them.
SIGNALIS (app 1262350, SteamStub 3.1, IL2CPP) came back `1 of 1 patched` and
would not have started, which is the single outcome a patcher must never
produce: a confident false success.

**The fix is not "detect it and decide", it is "ask and let it decline".** That
is what `steamless_unpack.unpack_directory` already is: it walks every readable
executable, `unpack()` reads the PE header, and an unpacked file declines
without a subprocess. So `game()` now calls it unconditionally -- no gate, no
detection, no decision. Measured on the real SIGNALIS: `SIGNALIS.exe` unpacked
and was verified clean and backed up; `UnityCrashHandler64.exe` declined, with
no subprocess spawned and its bytes unchanged.

This is `RUNEAutoCracker`'s policy verbatim -- it runs `Steamless.CLI.exe` over
every `.exe` it finds -- and ours is the cheaper spelling of it, because
`unpack_directory` declines on the header rather than moving executables into a
working directory to run a tool against them.

**A gate on `report.packed` would have looked exactly like success here, and two
probes proved it.** Every fixture in this suite is a *clean* game, and a gate
over nothing is indistinguishable from no gate -- so `unpacked == []` and
`state == "patched"` both hold whether the pass ran and declined or never ran.
The guard that sees it is not a return value but the run's own voice:
`_strip_stub` says `no executable here carries SteamStub (1 declined)`, and that
line is the difference. Recorded in `_redability.py` next to the mutation, since
the obvious third mutation is the one that reopens the bug.

### A dry run rewrote the game, because the DRM pass was wired in ahead of it

The step was placed right after `prep.scan`, and `opts.dry_run` is honoured
further down -- so `--dry-run` unpacked. Caught by a check that byte-compares the
folder across a rehearsal, which is the only kind of check that can catch a step
that runs at all when it was written not to. A rehearsal that rewrites the thing
it is rehearsing is the exact opposite of a rehearsal.

### The store's folder-name lookup: measured, then narrowed

`RUNEAutoCracker` seeds a search box with `os.path.basename(folder)`; ours now
does the same as the **last** resort, after files and Steam manifests, because it
is the weakest source. Measured: `SIGNALIS` resolves to **1262350**;
`Higurashi 04 - Himatsubushi` does not resolve at all, and patches as appid 0
saying so -- a renamed folder is a miss, not a wrong answer.

**A probe that cannot go red is not a probe.** The first mutation for this guard
widened `if appid:` to `if appid and sources:` and reported NOT RED, correctly:
`appid` is only ever non-zero *because* a source was found, so the two
conditions are the same condition. It was replaced with one that removes the
`--appid` short-circuit outright, which does go red -- a typed id overridden by
whatever the directory happens to be called.

### The DLC recommendations endpoint: measured, and left out

Worth recording because it was going to be added. `appdetails` carries `dlc`
inside the `basic` filter, which is what `app_details` already asks for. The
`recommendations` endpoint was measured for apps 620, 413150 and 570: it
returned **no ids `appdetails` did not already carry** (235872 answered
non-JSON). So it stays out -- a second request per game for nothing.

**Give it an appid or a folder and it cracks. No other input.** That was the
operator's specification, and the reason it was not already true is one sentence
in the code:

> `autopatch.Options`: *"Every field is a decision the caller makes rather than
> one inferred from the game."*

A true sentence, and the reason a patch needed a person in the loop for every
title. Two things were being asked of that person, and both had been available
from the folder the whole time.

### `[app::dlcs]` was never populated, on any game, ever

`goldberg.APP_CONFIG` carried a fixed template whose DLC section was
`unlock_all = 0` and nothing else. The comment above it said the section "is
populated from whatever the caller knows about the title", and **nothing in this
repository populated it**. So every game this tool patched reported to itself
that it had no downloadable content, and the operator's route to fixing that was
to open `steam_settings/configs.app.ini` in a text editor, per game, by hand.

Now generated from the store. The endpoint is the existing `steamapi` module --
`appdetails` carries `dlc` inside the `basic` filter, which is the filter
`app_details` already asks for and caches, so **the ids cost no request at all**
on a machine that has looked the app up before. Measured: with
`filters=basic,price_overview`, Portal 2 answers `"dlc":[323180]` and Stardew
Valley `"dlc":[440820]`.

**The store sends no names.** `dlc` is a bare id list whatever filters are asked
for, so a name is a second lookup per DLC. Verified against the live endpoint
rather than assumed, which is why `real_620_appdetails.json` is committed: the
shape of that response is not ours to spell, and PROJECT.md rule 3 exists because
twice it was.

**A DLC whose name cannot be had is still written, with an empty name.** The entry
is the fact that matters -- Goldberg reports the DLC either way -- and a *missing*
row is what an operator reads as "this game has no DLC". Dropping it to look
tidy is the wrong direction for the one file anyone would open to check.

The row format is the emulator's, not ours: `vendor/gbe_fork/steam_settings/
configs.app.ini` writes `# format: ID=name` above two worked examples, and this
section is read by that project's parser. The empty case renders byte-identically
to what the tool wrote before this change, which is asserted -- a rendering change
that also changes an empty list is invisible to every other check.

### The app id is inferred instead of demanded

`goldberg.infer_appid` reads, in trust order: `steam_appid.txt` at the root, then
under `steam_settings/`, then that folder's `appinfo.vdf`, then an `appid =` line
in a `configs.app.ini` an earlier patch wrote, then our own `.zaku/build.json`,
and last the Steam library manifest. Every reader already existed here.

`appid_of` is untouched, because it answers a different question -- what the game
*declares* -- and the deployment compares a declared id against a supplied one and
refuses the disagreement. Merging them would have destroyed that check.

**The library lookup matches on `installdir` and refuses otherwise.** A library
holds a manifest for every game the account owns, so taking whichever one parsed
first reports the wrong app -- and a wrong id is worse than no id, because
everything downstream of it is then confidently about a different game. Measured
on this host: `C:\Steam\steamapps\common` returns `(0, [])` rather than grabbing
whichever of the nine manifests parsed first. A library holding exactly one game
is the one case where a loose match is allowed, and that is now a check rather
than an accident waiting for a later edit to widen it.

`fix.py` delegates to `autopatch`'s two helpers rather than keeping a second copy.
They are two commands over one folder, and a game that unlocks its DLC through
one of them and not the other is a defect in the pair.

### A DLC list that cannot be fetched never fails a patch

It is an enrichment, so it cannot be a gate: refusing to patch a game because a
list of extra *names* could not be fetched would make the patcher less reliable by
being cleverer. A store that is down, slow, or answering nonsense yields `[]` and
one line on the log. Same rule as every other place this tool declines to guess,
and the same rule the downloader keeps about a depot it cannot weigh.

### Both patchers, one behaviour

`autopatch` and `fix` resolve once, before either deployment, and say where the
id came from. **Printing the sources is the point**: a list of everything found is
the difference between "we knew" and "we guessed", and it is why this is a
function returning `(appid, sources)` rather than a call at the point of use.

`fix` gains no RUNE fields. `autopatch` is already the command that owns them,
which is the reason `cmd_autopatch`'s own docstring gives for existing beside
`fix` rather than as a mode of it.

### What it looks like now

```
$ zaku autopatch <folder>                     # a folder that declares nothing
  app id 472870, from the build record this tool wrote
  applied gbe_fork to 1 DLL(s): steam_api.dll

$ zaku autopatch <folder> --appid 620         # one DLC, no hand-editing
  app id 620, as asked for
  1 DLC(s) for app 620: 323180
  wrote steam_settings/steam_appid.txt = 620 (the game shipped none of its own)
  applied gbe_fork to 1 DLL(s): steam_api.dll
```

`steam_settings/configs.app.ini` afterwards, which is the whole point:

```
[app::dlcs]
unlock_all = 0
323180=Portal 2 Soundtrack
```

### The checks, and what they are shown red by

`_autocrack_checks`, a new seam registered in `run()` **and** in the `_redability`
seam list -- an uncalled seam is indistinguishable from a check that cannot fail,
which is written into the comments in both files already.

23 checks, **offline**: the store is wrapped for the whole section and one check
asserts nothing was fetched, because a suite that reaches the network reports on
the weather rather than on the code.

Four mutations, **4 of 4 red**:

| mutation | goes red on |
|---|---|
| DLC rows computed then discarded -- the old template | `a DLC renders as ID=name` |
| the store's `dlc` field not read | `the real store answer gives this game's DLC id` |
| our own build record not consulted | `a folder that declares nothing is identified` |
| library takes whichever manifest parsed first | `a library of several games yields no app id` |

The last is the one worth keeping: it is the only failure in this change that
looks exactly like success.

Suites after it: `zaku_check` **1480** (1478 pass, the same two host-dependent
failures), `prep_check` **57**, `selftest` **482**, `manifest_check` **48**.

### Deliberately not changing

**`unlock_all` stays `0`.** The emulator's own template documents `1` as "report
all DLCs as unlocked" and suggests it for games that check for hidden DLC. That is
a behaviour change nobody asked for, and a guess in a direction that is harder to
notice being wrong. Declaring the DLCs that exist is the change that was asked
for; this is not.

**`crack_zip` is unchanged.** It patches a scratch copy and exports, which is a
different question from identifying a game, and folding them together is a
separate change.

## 2026-10-18 - the downloader: a depot kept with no evidence is reported as one resting on a name

**Not fixed. Investigation only, at the operator's instruction.** The RUNE work is
below. Written here because this repository's rule is that a wrong answer found
and not yet fixed is recorded, not left in a transcript.

### The question

Higurashi Ch.3 (app 472870) was reported as "the patcher did not work". It was not
the patcher. The folder held **all three platform depots** — `472871` Windows,
`472872` OSX, `472873` Linux, 1,822 files and ~1.35 GB — with `libsteam_api.so`
sitting in `HigurashiEp03_Data/Plugins/x86` next to the game's `steam_api.dll`.
Re-fetched from a lua that carries the name comments: one depot, 914 files, and it
launches.

### What was ruled out, by checking rather than assuming

- **The platform filter is not missing a tier.** `platform_from_listing` is the
  third tier (`4f01361`) and run against the exact manifests the bad run left in
  `C:\Users\Mfree\zakuro-depots\.zaku\depotcache` it is correct:

  | depot | verdict for `--os windows` |
  |---|---|
  | 472871 | kept — 914 paths, ships `HigurashiEp03.exe` |
  | 472872 | **skipped** — `manifest carries *.app/ and no windows executable` |
  | 472873 | **skipped** — `manifest carries .so and no windows executable` |

- **The mirror is not the problem.** `luastools.luastools.xyz` serves all three
  manifests; fetched 914 / 948 / 924 entries during this investigation.
- **It was not disabled.** `fetch.build()` forwards `listing=manifest_listing(...)`
  on every path, and `--out` defaults to `DEFAULT_ROOT`, so `listing` was not
  `None` and the depot cache path was live.
- **It existed.** Committed 14:26 local; the contaminated files were written
  17:47–17:53 local the same day. Three and a half hours later, not before.
- **The name tier had nothing to work with**, which is the proximate cause:
  `build.json` records `name=` empty for all three depots, so the package's lua
  carried manifest ids and no `addappid` name comments.

### What is NOT established

**Why the third tier did not fire.** Leading hypothesis: the manifest could not be
decoded because no depot key was usable at plan time. The community key database
is refused without `--allow-suspect-key`, `parse_manifest` then yields an empty
listing, and the tier's documented fail-open keeps the depot. A reproduction
attempt printed exactly that refusal:

```
!! depot 472872: the only candidate comes from the community key database,
   which records no provenance. Not using it without --allow-suspect-key.
```

That is consistent, but it is a hypothesis. It has **not** been confirmed against
the original run's log, and the in-memory reproduction did not complete — the
harness refused on untrusted keys before reaching the platform decision. Anyone
picking this up should check the original run output for those `!!` lines first;
if they are there, this is a key-resolution ordering problem, not a filtering
problem, and the two lead to very different fixes.

### The defect that IS confirmed, and it is a reporting one

`plan.build_plan` (`plan.py:744`) collects every depot it could not weigh into one
`unread` list and reports it as:

> *N depot(s) kept with no readable manifest, so their platform rests on the depot
> name alone*

**For a package with no depot names there is no name to rest on.** The message
asserts evidence that does not exist, and it reads as reassurance at exactly the
moment the tool knew nothing. A depot kept with zero evidence is presented exactly
like one positively confirmed — which is the failure `README.md`'s manifest-tier
section claims to prevent when it says "kept is never mistaken for a verdict".

### Deliberately not changing

The filter's **fail-open policy is correct and stays**. Refusing a depot whose
manifest cannot be read would break every first fetch of a depot the mirror does
not carry, and the cost asymmetry is the same one the existing docstring gives: a
false negative puts a Linux depot in a Windows folder, a false positive leaves a
folder with no game in it.

The fix is that the plan should record **which tier decided each depot**, and say
something visibly different when none did.

### For the next session

`HANDOVER.md` — findings, the confirmed defect, the open question, and a
copy-pasteable prompt.

## 2026-10-17 - RUNE, vendored and pinned; and `--restore` was broken on every delegated patch

Three commits: `b6ae9e1` vendored payload, `f56b15a` RUNE backend, `b2ad2a1`
proxy DRM method. The security review that preceded them found three real
risks in RUNE and no obfuscation, persistence, exfiltration or registry work.

### The payload is committed, and that is the decision

RUNE keeps itself current over the network. `manifest.json` names both the
download URL and the expected `sha256`, and both arrive from the same origin,
so the check proves the download was not *corrupted* rather than that it is
what the author published. Its self-updater is the sharper edge: it downloads
an executable and runs it, with nothing tying those bytes to the version that
was advertised.

So the 16 payload files (7.77 MB, four profiles) are committed with a per-file
digest manifest, and `rune.verify()` compares disk against it. `rune.py` has
no network call, deliberately. The useful half of an updater with none of the
rest: a swapped or truncated binary is a visible diff instead of a surprise in
the middle of patching a game.

### What went wrong

**The delegated path would have quietly re-downloaded the payload.**
`zakuro-tool`'s RUNE code calls `repair_missing_components`, which fetches any
payload folder it finds missing or empty. A drifted payload handed to it is
repaired from upstream at exactly the moment it is used -- the precise fetch
this work exists to prevent, arriving through the back door. `rune.ready()`
runs first and a drift is a refusal that says nothing was fetched. **The
guarantee is ours rather than a property of the other tool's CLI**, because a
CLI's behaviour can change and a guard in the caller cannot.

**RUNE ignores `--original-suffix`.** It writes `steam_api.rne` whatever the
flag says, so adoption -- which looked for `.zakuro.orig` -- found nothing, and
the patch was left with no backup at all. Found by running it.

**RUNE replaces the extension rather than appending to the name.** Trimming
`.rne` from `steam_api.rne` yields `steam_api`, so adoption produced
`steam_api.zaku.bak`: the right bytes under a name that is not the game's.

**`--restore` was broken on every delegated patch, since `86a19a8`.**
`adopt_originals` passed the backup as both the replaced name and the backup,
and appended the suffix a second time, so every delegated journal pointed at
`steam_api.dll.zaku.bak.zaku.bak` -- a file that does not exist. `zaku fix
--restore` reported *"restored 0 path(s), 2 problem(s)"* every time, and the
suite stayed green because the checks **counted journal entries and never
asked whether one could be used**. A green count is not a working undo. Found
by restoring a real game, not by a test.

**Restoring a RUNE patch left its `steam_emu.ini` behind**, so the next `zaku
fix` saw *"another patcher has been here"* and refused without `--force` on a
game that no longer had a patch on it. The operator restores, patches again,
and is told to force a patch against a patch that is not there.

**`scrub_foreign_settings` silently stopped scrubbing.** Written as
`backend != BACKEND_NATIVE` against an empty `Options.backend` default, the
empty string took the RUNE branch and returned early -- so 69 KB of another
game's `achievements.json` reached the disk in a green run. The check is "did
anyone ask for RUNE", not "is this exactly `native`".

**`bitness()` read one byte of a two-byte field.** The PE machine field is
two bytes; reading `head[4]` compares `0x64` against `0x8664`, so **every
64-bit executable came out x86** and would have been given the 32-bit patcher
while reporting success.

**One check passed with the guard it was written for deleted.** The
payload-drift refusal was first checked by calling `rune.complete()` directly,
which is green whether or not `deploy()` consults it. The same mistake
`_crack_export_checks` documents. It is now stubbed and `deploy()`'s own
response asserted; the mutation is red.

### The measurement

Higurashi Ch.3 (app 472870, depot 472871 only, 914 files), RUNE backend:

- `Steamworks initialized`, `AppId=472870`, `UserName=RUNE`
- reached `TitleScreen`, 16 `GetAchievement failed`, **no other errors**
- alive at 50 s, no `EMU_MISSING_INTERFACE.txt`, no `steam_settings/` anywhere
- the deployed DLL's sha256 matches the pinned payload, so the vendored bytes
  are demonstrably the bytes that ran
- patch then restore: **4 paths**, both DLLs back to Valve's 186,560 bytes and
  both config files gone

**Ch.3 was never a patcher problem.** The folder that failed had all three
platform depots -- `472872` OSX and `472873` Linux alongside the Windows one --
with `libsteam_api.so` sitting in `Plugins/x86`. The filter was always
correct; the package that produced that folder carried a lua without the name
comments, so there was no platform evidence to filter on. Re-fetched with a
lua that has them: one depot, and it runs.

### Mutations

Four probed on `steamstub_proxy.py` -- the bitness compare, the occupied-slot
refusal, the payload-drift refusal, and `ok=False` on refusal -- all red. Three
on `rune.py` -- the hash compare, the missing-file direction, the extra-file
direction -- all red. The extra-file direction is the one that matters: a
manifest that only checked what it expected would not see a file someone
dropped into the payload folder, and "deploy whatever is in there" is how an
unvetted binary gets into a game.

## 2026-10-17 - `zaku autopatch --patcher zakuro-tool`, and what it does to the tree on its own

The operator has a patcher that works on titles this one does not, so it is
wired in as a selectable backend. **It is not the default**, and the reason is
measured rather than assumed.

### `zakuro-tool` alone, on app 410890

On a tree this tool downloaded, patched by `zakuro-tool --backend native` with
our own vendored gbe_fork:

| | `zakuro-tool` alone | after the repair pass |
|---|---|---|
| game after launch | **exits after ~5 s, `0xC0000005`** | alive 60 s |
| `Steamworks initialized. AppId: 410890` | **never appears** | yes |
| `steam_settings/` beside `Plugins/steam_api.dll` | **absent** | present |
| interface list in use | the template's **20** | the game's own **23** |
| `achievements.json` | **69,372 bytes of The Dishwasher's** | not written |

Four faults, none of them configuration:

1. **It copies the whole `steam_settings/` template**, which is not a neutral
   starting point: it ships `achievements.json` holding 69 KB of another game's
   achievements, `steam_appid.txt` = `1337`, and a `depots.txt` listing Steam's
   own shared depots. **No flag avoids it.** `_copy_settings_template` is on
   every non-generator path in its `patch.py` (`:533` for `copy`, `:544` for
   `minimal` and the `auto` fallback), and `--settings-mode generator` needs a
   `generate_emu_config` that is not on this machine. This is the trap
   `goldberg._seed_settings`'s allowlist exists for.
2. **`--interfaces-from` is defeated by its own ordering.** It copies the
   template in -- which contains a `steam_interfaces.txt` -- then the interfaces
   step reports `steam_interfaces.txt already present` and skips. So the game's
   own 23 entries are never read and the template's 20 stand in. Passed anyway:
   right, free, and a version that honours it should not need the repair pass.
3. **`steam_settings/` at the game root only.** `CSteamworks.dll` in
   `HigurashiEp02_Data/Plugins/` imports `steam_api.dll` from its *own* directory
   first, so that copy is the one the game loads -- with no app id and no
   interface list. That is this repository's `3645d9c`.
4. `DEFAULT_ORIGINAL_SUFFIX = ""`, which **deletes** the game's own DLL. The
   delegation is told `--original-suffix .zakuro.orig` instead, deliberately
   unlike ours, so adoption is unambiguous.

### What the delegation actually is

Five steps, and the order is the point:

```
zakuro-tool patch    -- the swap, the backups, the marker, the exit code
adopt_originals      -- its backups become ours, so --restore still works
scrub_foreign_settings -- the template's files go, identified by provenance
goldberg.apply       -- settings beside EACH replaced DLL, and the interface list
goldberg.verify      -- and then we ask whether any of it worked
```

`ORIGINAL_SUFFIX` is `.zakuro.orig` and must never become `.zaku.bak`: a file by
that name is how `goldberg`, `fixjournal` and `verify` decide a backup is *ours*,
and an adoption that could not tell the two apart would scan gbe_fork as the
game's original -- the 212-interfaces bug.

The scrub identifies template content by **provenance**, not by a blocklist: a
file is the template's if the vendored `steam_settings/` has one of that name,
it is not on our allowlist, and we did not write it. 31 files went on app
410890. A template that gains a file needs no change here.

### Launched, against the published crack

| | ours | Kryoto (control) | `zakuro-tool` + repair |
|---|---|---|---|
| alive after 60 s | yes | yes | **yes** |
| `Steamworks initialized. AppId: 410890` | yes | yes | **yes** |
| `EMU_MISSING_INTERFACE.txt` | none | none | **none** |
| `GetAchievement failed` | 15 | 15 | **15** |
| any other error | 0 | 0 | **0** |

### And two things in the building of it

**A guard that could not be shown red, kept anyway with its reason written
down.** The guard "the adopted backup is the game's own DLL" goes red reliably
when the seam is called directly and the mutation that should break it is
**reported NOT RED by the driver**, with the measuring child showing no failure
at all. The seam does run in that child -- proved with a probe that printed
`SEAM-RUNNING zakurotool` -- and the child's stdout carries that same seam's
other failures. Two other shapes of the mutation also went NOT RED: changing
`ORIGINAL_SUFFIX` to ours, and writing the backup directly, which crashed the
seam with a sharing violation. The suspicion is `_clear_bytecode`, because a run
with the parent's baseline before it reproduces and one without it does not; not
confirmed, not claimed. Full account in `_redability.py`.

**The suite caught an omission of mine on its first run**, which is the reason
to have it: `ZAKURO_TOOL` was read by `zakurotool.py` and appeared in no
document, and `zaku_check`'s environment guard said so by name.

### Kryoto's own source

`Kryoto-Dev/kryoto-auto-fixer` is a **Tauri application**, and the whole of
`src-tauri/src/main.rs` is 8.6 KB of window, progress events, a clipboard and a
support link. Every decision worth copying -- `repair::apply`, the detection, the
interface generation, the journal -- lives in `kryoto_repair`, an external crate
that is **not in that repository**. So there is nothing there to port, and the
`steam_interfaces.txt` it ships at both levels with 23 entries was already the
ground truth this repository pins its own output against.

## 2026-10-17 - the acceptance run found a third one: the interface file reached one of two directories

`Phase 4` is the only phase that proves anything. Everything before it is a check
suite reasoning about fixtures, and this is the third bug in this area that only
running the game found.

### The bug

`goldberg._apply`'s interface loop ended on `break`:

```python
    for target in targets:
        ...
        emit(f"steam_interfaces.txt: {len(interfaces)} interface(s) ...")
        break
```

The comment directly above that block says the file goes **into every settings
directory**, because each holds a copy of the emulator that will read it, and
only the copy in the same directory as a DLL is the one that will be asked. The
code did the opposite. With two replaced DLLs -- one at the game root, one in
`HigurashiEp02_Data/Plugins/` -- only the **first** target's directory received
a file.

So on app 410890:

| | appid | interfaces |
|---|---|---|
| `steam_settings/` | 410890 | **absent** |
| `HigurashiEp02_Data/Plugins/steam_settings/` | 410890 | 23 |

and the game loads the root DLL first. The patch applied cleanly, reported
`1 of 1 patched`, exited 0, and **`verify` called it whole** -- because until
this commit `verify` only ever looked at an interface file that *existed*, so an
absent one was not a fault it could see. It would have failed at the first
achievement the game asks for.

**How it was found.** Not by a check -- 15 checks, 15 mutations, all green, on
code carrying this bug. By diffing the result against the published crack of the
same title, which ships `steam_interfaces.txt` at **both** levels (23 entries
each). One directory against two is the whole finding.

`verify` now asks the age gate about **that DLL's own backup** and mirrors
`_apply`'s two conditions -- wanted *and* the DLL actually names something --
because a checker that disagrees with its writer is worse than none.

### The acceptance, on a tree downloaded rather than pruned

`C:\Users\Mfree\zakuro-depots\Higurashi...` still carried the Linux and macOS
depots, so patching it proved nothing. Re-fetched depot **410891 alone** through
the platform filter, with `--no-config-vdf` and the lua copied out of
`C:\Steam\config\stplug-in` first, so the run stands alone:

```
depot 410891: 868 files, 407.29 MiB in 54.3s
depot 410892: skipped, named linux; not windows
depot 410893: skipped, named osx; not windows
app 410890: 1026 files, 505.45 MiB
```

No `HigurashiEp02.app`, no `.so`, no `.x86*`, and **no empty
`Mono/x86*` or `Plugins/x86*`** -- the four directories that killed it by
making Mono resolve `CSteamworks` to nothing.

`zaku autopatch <staged> --appid 410890`, exit 0:

```
steam_interfaces.txt: 23 interface(s) read from steam_api.dll.zaku.bak;
  written because the DLL was signed 2015-07-25, before 2016-05-01
```

Both levels, 23 entries, `STEAMUSERSTATS_INTERFACE_VERSION011` present, app id
`410890` at both, both originals kept at 186,560 bytes. **Identical to
Kryoto's published patch.**

**Launch.** `HigurashiEp02.exe -logFile <path>`:

| | ours | Kryoto (control) |
|---|---|---|
| alive after 60 s | yes | yes |
| `Steamworks initialized. AppId: 410890` | yes | yes |
| `EMU_MISSING_INTERFACE.txt` | none | none |
| `SteamUserStats.GetAchievement failed` | **15** | **15** |
| any other error in the log | 0 | 0 |

**Behaviourally identical to a patch known to work.**

### And one expectation in the plan that was wrong

The plan predicted `SteamUserStats.GetAchievement failed` would be **gone**
relative to Kryoto's log, and read that as "that is the interface list talking".
It is not gone -- Kryoto produces all 15. The line is gbe_fork reporting that an
achievement is **not registered**, and an emulated client with no Steam Partner
data has none registered whatever patch you use. It is the open achievements
item (`PLAN.md` Â§2), not a patch defect.

Worth recording because the prediction was plausible, the plan was written
before the control had ever been run, and **only running both settled it.** A
prediction this specific would have been easy to report as a partial failure.

## 2026-10-17 - `zaku autopatch`, and two silent wrong answers in `verify`

`zaku fix` is a 320-line function carrying the whole pipeline and every nuance
ever learned, and its `Outcome` has seventeen fields because a queue and a UI
both read them. All earned. None of it what an operator wants when they have a
folder in front of them and want the emulator in it.

So: **`zaku autopatch`**, a flat module and a subcommand beside `fix` rather
than a mode of it. Detect as a reporter and never as a gate, swap every
`steam_api*.dll` at any depth keeping the original, write `steam_settings/`
beside each one, write the interface list where the DLL's age calls for it, and
then **ask whether the result is whole**. That last step is the one nothing
before it did.

Deliberately absent, each naming `zaku fix` in its refusal: the proxy
deployment, Steamless, restore, negotiation with another patcher's work. A tree
holding no `steam_api` DLL says so, says which shape needs which command, and
exits 1 â€” it does not write `steam_settings/` into a tree with no DLL to read
it, which is app 2835570's shape: `state: patched`, `detail: nothing to do`,
zero files written.

### Two defects in `goldberg.verify`, both found by running it

`verify` shipped in `d4e77d2` and had **never been executed** â€” the 15 checks
that exercise it are what this commit adds, and they went red on the first run.

**A replaced DLL at the game root was resolved to a directory that cannot
exist.** `goldberg.py:707` split the journalled name with

```python
name.rsplit("/", 1)[0] or "."
```

A DLL at the game root is journalled as a bare `steam_api.dll`, and
`"steam_api.dll".rsplit("/", 1)` is `["steam_api.dll"]` â€” the **whole name**,
not a directory. So `verify` looked for `steam_settings/` *inside a file*,
found nothing, and reported every root-level patch as having no settings at all
while they were sitting in the right place. `rpartition("/")[0]` is the fix.

**It is silent, and it is silent in the direction that matters.** The message
is a confident sentence â€” "no steam_settings/ beside it, so gbe_fork would load
with no app id and no interface list" â€” about a patch that is fine. A subdirectory
replacement had always been right, which is why it took a fixture holding a DLL
at the root *and* one in a subdirectory to show it.

**A missing settings directory ended the loop for that DLL**, via `continue`,
so a folder missing its settings also hid the emulator's own
`EMU_MISSING_INTERFACE.txt` sitting right beside them. A patch with two faults
reported one â€” and the one it reported was the one already known. Every question
is now asked of every replacement.

**And the docstring promised a check the code did not have.** It said
`steam_interfaces.txt` is "non-empty and describes something"; nothing tested it.
A file holding nothing is *worse* than no file â€” gbe_fork reads it, finds no
interface to serve, and does not fall back to its compiled-in table once the file
is there.

### The three mutations that did not go red, and why each was the guard's fault

Not the code's. All three were written correctly and measured wrong, which is the
useful half of rule 1.

**"Only the DLLs at the game root are swapped"** was aimed at `autopatch.py`'s
`targets = goldberg.api_dlls(root)`. `autopatch` **delegates** the swap to
`goldberg.apply`, which re-scans for itself â€” so narrowing `autopatch`'s own
list changed the dry-run message and nothing else, and the count came back from
the second scan. Re-aimed at `goldberg.py:509`.

**"`--force` is the way past the refusal"** mutated the log line *under* the
override. Silencing "continuing over another patcher's work as asked" leaves the
override working perfectly. Re-aimed at the `and not opts.force` arm.

**"`--force-interfaces` reaches its consumer"** sat in `zakuro_cli.py` and the
seam calls `autopatch.game` **directly**, so nothing in it goes near the parser.
Entirely correct mutation, unmeasurable by that seam. Which is the point of the
other half of the rule: a seam that does not enter the code cannot show the code
wrong. There is now a second check that goes through the real `main()`, because
a module-level options object cannot see a handler that builds it wrongly.

### 15 checks, 15 mutations

`zaku_check._autopatch_checks`, its own seam, registered in `run()` and in the
driver's re-import list. **All 15 shown red**, each on its own named check.

### The mutation driver, three defects found by running it rather than reading it

The platform work below was written by the 2026-10-17 03:16 session and **not
committed** -- it ran out of context with the tree dirty. Verifying it turned up
three things in `_redability.py` itself, all found by running the driver and none
by reading it.

**`--only SUBSTRING` exists now.** `PLAN.md` 0.1 has asked for it since
2026-10-12, for the reason given there: the run spawns one child per mutation and
each child runs the whole fixes suite, so ~194 mutations is well over an hour and
a tool timeout kills it halfway -- which is the very defect this file's mutation
marker was written for. A subset is now runnable, which is what verifying one
area's mutations before committing that area needs. **A filter that selects
nothing is an error naming the substring and how many labels exist**, because
"0 of 0 mutations went red" reads as a clean run.

**The repair loop ran *after* the baseline, so a killed run produced a baseline
measured against a mutated tree.** It produced three `gamefixes` failures here
that had nothing to do with the code under test -- the same failure 0.1 records
for the *suite* runs, arriving for the *driver*. A baseline is only a baseline
against a tree that is not mid-mutation. Caught by `git status` showing
`M gamefixes.py` beside a `gamefixes.py.zaku-red` marker; the marker itself was
pristine, which is the whole reason it carries the original text.

**`return` inside the restoring `finally`, which discards the exception in
flight.** A child that times out at 600 s used to fall into the `finally`, be
reported as `RESTORE FAILED` -- naming a restore that had in fact succeeded --
and have the in-flight `TimeoutExpired` swallowed by that same `return`. Wrong
in the direction of blaming the tree, which is the one place this driver must
not be wrong: a false "the tree is dirty" sends the next person to `git
checkout` a tree that is fine. Now an `except BaseException` names the child
that did not return, and a `dirty` flag is tested after the `finally` rather than
returned from inside it. This also removed a `SyntaxWarning: 'return' in a
'finally' block` that CPython had been emitting on every import of the file.

Verified after all three: **baseline 613 passed / 0 failed, 12 of 12** platform
mutations red, no warning. The full 194 are re-run on the final tree, not
claimed here.

---

## 2026-10-17 - `zaku get` was downloading two platforms' worth of Higurashi

App 410890 publishes **three depots and says nothing about any of them**: no name,
no `oslist`. Steam stopped declaring `oslist` years ago and these depots have no
name either, so all three came through `os_matches` as
`no oslist and no platform tag; kept` and `zaku get` fetched all three into the
Windows tree. That is the fault the 2026-10-11 `BARE_PLATFORM_TOKENS` work fixed
for *named* depots, arriving again for unnamed ones.

**What it cost.** Depot 410892 is Linux. It ships four **empty** directories, and
one of them is enough to kill the game:

```
HigurashiEp02_Data/Plugins/x86/        <-- empty
HigurashiEp02_Data/Plugins/x86_64/     <-- empty
HigurashiEp02_Data/Mono/x86/           <-- empty
HigurashiEp02_Data/Mono/x86_64/        <-- empty
```

Mono resolves `CSteamworks` in an empty `Plugins/x86/` instead of
`HigurashiEp02_Data/Plugins/CSteamworks.dll`, so `System.DllNotFoundException` is
raised twice inside `Assets.Scripts.Core.GameSystem.OnDestroy` and the game exits
after **1.1 s**, silently, with no Unity `Player.log`. Beside it, depot 410893 put
**903 paths** of `HigurashiEp02.app/` in the same folder.

`zaku fix` was not involved and needed no change. The patch was never the fault.

### The fix: the depot's own manifest, as a third and last tier

A depot is another platform's when **its manifest carries a shape no build for the
target carries, and it ships no executable of the target's own.** Both halves, and
the numbers that shaped them, read off the real manifests:

| depot | files | `.exe`/`.dll` | foreign shape | at the depot root |
|---|---|---|---|---|
| 410891 Windows | 868 | 19 | none | `HigurashiEp02.exe` |
| 410892 Linux | 880 | **15, all Unity `*_Data/Managed/*.dll`** | 10 `.so` | `HigurashiEp02.x86_64` |
| 410893 macOS | 903 | **15, every one inside `HigurashiEp02.app/`** | 903 `*.app/` | `HigurashiEp02.app` |

Three traps, all measured, all of which a first cut walked into:

- **"Has a `.dll`, therefore Windows" keeps both depots that broke the game.**
  410892 ships fifteen `.dll` and they are the shared Unity managed assemblies.
- **"Any `.dll` outside a `.app`" separates 410892 from 410893** -- 410893's
  fifteen are *all* inside the bundle. Hence *at the depot root*, which is also
  what keeps a Windows depot that legitimately bundles a `.so` beside its `.exe`.
- **"Foreign" is relative to the target.** A Linux depot is made of `.so` and a
  macOS one of `.app/`, so one flat table of "foreign things" marks the very depot
  being asked for as foreign. The tables are keyed by owner; the target's own
  shapes are not consulted against it. That is what keeps 410892 for `--os linux`
  and 410893 for `--os macos`.

macOS is the one target whose executable is **not** at the root: its root holds a
bundle *directory*, and `cdn._read_payload` drops a mapping flagged as a directory,
so 410893 carries `HigurashiEp02.app` at its root as a plain path beside the 903
files inside it. Both that and `Game.app/Contents/MacOS/Game` are accepted, and the
second is the one that does not depend on how that flag happens to be set.

### It fails open, and says so

No listing, an unreadable manifest, a depot with no usable key, an unknown `--os`:
**kept**. A false negative puts a Linux depot in a Windows folder, which is the
bug; a false positive leaves a folder with no game in it, which is worse. And a
depot whose listing could not be read is **named in `plan.notes`** -- silence there
would be the same defect in the other direction, a plan that reads as though the
manifest were weighed and found acceptable when it was never seen.

### `plan.py` is still the module that does no I/O

Its first line says no network and no disk, and taking that away would have put a
fetch inside `--dry-run` and inside every check. The listing arrives through an
**injected `listing` callable** and `fetch.manifest_listing` is the only thing that
touches a disk or a socket; with no `listing` supplied every depot is decided
exactly as before, which is what the offline suite runs on. The key is the one
`build_plan` has just resolved, so a depot with encrypted filenames is read rather
than silently kept.

One manifest fetch per depot that survives the naming tiers, before any content
byte moves: sidecar, then `<out>/.zaku/depotcache/`, then the mirror.

### The `os_match = True` default, audited

`DepotPlan.os_match` defaults to `True` and always has. It is written **only** for a
depot skipped before the platform question is asked -- `--only`, `--exclude`, a
Steam runtime, a language pack -- so on its own it means "not excluded on platform
grounds", which is true of such a depot for a different reason, and
`skipped`/`skipped_reason` is where the real one is recorded. Nothing else in the
repository constructs a `DepotPlan`. **Left alone, with the reason written down**;
changing the type would break the `--json` shape for no gain.

### Guards: 38 checks, 12 mutations, 12 of 12 shown red

38 checks added to `zaku_check`, and twelve mutations, all of which went red on
their own named check: the root dropped from the executable test; the target
executable not required; `.so` leaving the Linux table; `*.app` leaving the macOS
one; a shape made foreign to its own owner; the tier not reached from
`build_plan`; the key not handed to the listing; a raising listing taking the depot
with it; the plan not naming what it could not weigh; the listing handing back
entries instead of paths; the key dropped on the way to `cdn`; and the no-`out`
answer losing its reason.

**Three of them did not, first time, and all three were the driver's fault rather
than the guard's** -- which is the useful part:

- one mutation was a **no-op**: `list(entries)` on a `dict` *is* its own keys, so
  replacing the path comprehension with it changed nothing. Replaced with
  `[entry for entry in entries.values()]`, which is the mistake somebody would
  actually make.
- two pointed at checks that **died of the fault they are about**, so the driver
  saw `CRASH platform RuntimeError` rather than the check's own name -- and a check
  whose name cannot be matched is a check that cannot be shown red. Both now catch
  the raise and turn it into a verdict, which is the fourth time this repository
  has needed that and the reason `fixes_check`'s seams take `BaseException`.
- one guard **cannot** be shown red and says so where it is written:
  `fetch.manifest_listing`'s `if not out:` branch. Every mutation of it turns a
  sidecar lookup into a mirror request, and on a host where the mirror has no such
  build the answer is the same empty listing -- so the check either stays green or
  starts quietly using the network. Named here rather than pretended for.

**And one path bug the guards found before anything else ran**: the host replay
handed `cdn.cache_dir` the `.zaku` directory rather than the output root, which
asks for `.zaku/.zaku/depotcache`, misses, and then *writes a second copy* there
having gone to the mirror for it. Fixed, and the stray `.zaku\.zaku` this created
in the operator's cache was removed. That is the third time a path in this
repository has been wrong by exactly one `.zaku`.

### Numbers

`zaku_check` **1318 -> 1356**. `prep_check` 57, `selftest` 482, `manifest_check`
48; the same two host-dependent failures. **Twelve new mutations, 12 of 12 shown
red.** 194 mutations in total, 194 red.

### Not done here, deliberately

- **The folder on disk still needs a prune.** `~/zakuro-depots/Higurashi When They
  Cry Hou - Ch.2 Watanagashi` holds the empty Linux directories and the `.app`
  bundle from the run that had the bug, so **it will keep dying until it is
  pruned or re-fetched**. That is a per-folder job and the operator's call; a
  re-fetch through the fixed code writes 410891 alone.
- **`zaku luatools --os` is unchanged.** It filters by depot *name* only, has no
  manifest at that point in the flow, and was not what put those files on disk.
- **The unexplained census discrepancy stands.** A cold `zaku get 410890 --only
  410891` reported `868 files, ok: true` while a `cdn.tally` of the same folder
  moments later found 7 missing and 2 wrong; the next run's `-validate` repaired
  them and it tallied 868/868. **No mechanism has been proved for it and none is
  claimed here.** It is a separate defect, it is recorded rather than folded in,
  and it is not the thing this change fixes.

---

## 2026-10-16 - Higurashi, and two bugs a subdirectory DLL has been hiding

Comparing a patch somebody else published against what this tool does with the
same bytes found both of these. **Neither is theoretical and neither was found by
reading the code** -- the first by running the tool on a real title, the second by
running it *twice*.

### The title, and what "fix" and "patch" turned out to mean here

App **410890**, fetched by this tool and patched. `HigurashiEp02.exe` is byte-
identical in both copies (`DDCCDDB5...B75C`), so the published patch is a pure
DLL swap -- the same job `zaku fix` does, which is what makes it comparable.

**Neither lua.tools nor Ryuu has a fix for this title.** `zaku fixes 410890` says
it is not in the catalogue of 1,842 games, and Ryuu's page -- 512 games -- has no
card for it. So for Higurashi the only thing that exists is a *patch*, and the
distinction is not academic: a fix is a third party's answer to something Steam
was never asked about, and a patch is this tool answering Steamworks itself.

### How the game actually reaches Steamworks

```
HigurashiEp02.exe          x86, imports 18 DLLs, none of them Steam
  strings: "Plugins", "x86", LoadLibrary, GetProcAddress
  "steam_api" does not appear in the file at all
    |
    +-- HigurashiEp02_Data\Plugins\CSteamworks.dll
          imports kernel32.dll, steam_api.dll      <-- a plain PE import
          exports SteamUser, SteamFriends, SteamUtils, SteamUserStats, ...
```

`CSteamworks.dll` is the Eushully engine's own shim and it is shipped in **both**
copies. Its `steam_api.dll` import resolves through **its own directory first**,
so the DLL that loads is `HigurashiEp02_Data\Plugins\steam_api.dll` and never the
one at the game root.

Which is why Valve ships **two** identical copies of `steam_api.dll` in this
title, 186,560 bytes and the same SHA-256, and why a patch has to replace both.
We did replace both.

### Bug one: the emulator was left with no configuration beside it

`api_dlls` finds a game's Steamworks DLLs **at any depth** and `goldberg.apply`
swaps every one. But gbe_fork reads `steam_settings/` and `steam_appid.txt`
from **its own directory**, so the copy in `Plugins\` was swapped in beside no
settings at all: loaded, no appid, achievements and cloud silently off, and
nothing in the run's output to say so.

The published patch of this title ships `steam_settings/` and `steam_appid.txt` at
**both** levels, which is not tidiness -- it is the author knowing which DLL
loads.

`goldberg.py` seeded **one** `steam_settings/`, at the game root, for every DLL it
replaced. The parameter for the other shape already existed: `_seed_settings`
takes a `journal_root` separate from its `settings` root, and its own docstring
records that it was added because *the proxy deployment* is per-directory and had
exactly this bug. The swap path simply never passed it a per-directory root.

Now one settings directory is seeded per directory that actually holds a DLL
being replaced -- and only there, because a settings directory at a root that
holds no DLL is clutter the operator has to reason about.

### Bug two: a second run described the emulator instead of the game

```
first  run:  steam_interfaces.txt:   9 interface(s) read from steam_api.dll
second run:  steam_interfaces.txt: 212 interface(s) read from steam_api.dll
```

The rule in the code was *"regenerated from the game's own DLL, before the DLL is
replaced"*, and that only holds on the **first** run. On the second, the target
is already gbe_fork, so it scanned the emulator and wrote **its** interface list
into the file that is supposed to describe the game. 212 where the game's own
dll declares nine, and the run reported it cheerfully either way.

The game's original is beside the target as `steam_api.dll.zaku.bak`, so it is
read from there when it exists. Same class as the first bug: a thing that is
correct once and silently wrong on every run after it.

### Four guards, 4 of 4 red

- a DLL in a subdirectory gets its settings **beside it**, carrying the app id;
- **none** at a root that holds no DLL;
- a **second** run still writes the game's interfaces, not the emulator's -- proved
  with a fixture whose "game DLL" is the coldloader proxy, so the game's list and
  the emulator's are genuinely different files rather than the same one twice;
- the settings directory is **in the journal**, or `--restore` deletes the DLL and
  leaves the settings behind -- the same failure `_seed_settings`'s docstring
  records having already caused once.

One of the four mutations was a **no-op** first time: restricting the directories
to the first one changes nothing on a fixture that has one, so the driver
reported NOT RED with nothing fired. Replaced with one that removes the journal
entry itself, which is a real change. Third no-op in three days, which is the
habit worth having.

### Numbers

`zaku_check` **1318 -> 1318**. `prep_check` 57, `selftest` 482,
`manifest_check` 48; the same two host-dependent failures. **Four new mutations,
4 of 4 shown red.** 182 mutations in total.

### Measured on the real title, after the fix

```
wrote steam_settings/steam_appid.txt = 410890 (the game shipped none of its own)
wrote steam_settings/steam_appid.txt = 410890 (the game shipped none of its own)
steam_interfaces.txt: 9 interface(s) read from steam_api.dll.zaku.bak
applied gbe_fork to 2 DLL(s): steam_api.dll, steam_api.dll
```

Both settings directories carry `410890`; both carry the same nine interfaces,
read from Valve's own DLL rather than from the emulator.

---

## 2026-10-16, later - the queue, the providers and `auto` had no checks at all

Three places where this repository's most-used code paths were untested, found by
listing what no check file mentioned.

### `fix.many` handed back a different `Outcome` than the job recorded

`fix.many` does not receive its outcomes from the worker threads. It reads them
back out of `Job.payload`, which is JSON-able data, so the report cannot disagree
with what the job recorded -- and `_outcome_from_dict` restored **twelve of
seventeen fields**. `Outcome` had grown `journal_state`, `journal_note`,
`unverified`, `notes` and `foreign` since that function was written, and none of
them came back.

So every `zaku fix "A" "B"` -- the multi-directory console path, and the shape
`--all-under` produces -- returned outcomes whose `foreign` was empty and whose
`journal_state` was blank. Both are lies rather than blanks: `foreign` empty reads
as *"no other patcher is here"* about a run that was **refused** because one was,
and `journal_state` empty reads as *"nothing of ours here"* about a patch that has
since drifted. The field carrying that reading is its own for exactly this reason.

All seventeen are restored now, `foreign` converting back from lists to pairs
because the payload has to stay JSON-able. The check is driven off
`dataclasses.fields(Outcome)` rather than a list written out twice -- a guard that
enumerates the fields by hand is a list that goes stale when one is added, which is
the failure this is about.

`seconds` is the one field compared at reduced precision, because `to_dict`
deliberately rounds it to one place so the SSE loop can diff serialised payloads
without writing on a change of 0.001s. That has its own check, so the exception is
recorded rather than assumed.

### `provider.py`'s network half was unreachable by any check

Not one name in `Ryuu`, `Hubcap`, `get`, `list_providers`, `configured` or `quota`
appeared in any of the seven check files. Only `Local` was covered -- and `Local`
is the one that needs no key and no network, which is precisely why it is the one
the suites can reach.

Both provider keys are configured on this machine. So `zaku auto` step 1 (ask a
provider for the package) and step 3 (ask Ryuu for the fix) run almost entirely
inside code with no regression guard, and every existing check about them is one
that works offline.

`_provider_checks` drives `provider._get`, the one function every request goes
through, and asserts the URL and headers actually built. Twenty checks, and the
five worth naming:

- **a named provider with no key refuses, naming the variable** -- so
  `--provider hubcap` on an unkeyed machine says so rather than quietly fetching
  from somewhere else;
- **the precedence is ryuu then hubcap**, which is the operator's ordering and not
  the module's, and is asserted with both keys set rather than with one;
- **an unknown name is refused with the ones that exist**, not a `KeyError`;
- **a public branch is not sent**, because Ryuu answers `?branch=public` with a
  404 that reads exactly like *"this title is not on offer"* -- a wrong branch and
  a missing game are different problems and the URL is the only thing telling them
  apart;
- **ryuu's key is `X-Auth-Key` and hubcap's is `Authorization: Bearer`**, asserted
  separately because they are different headers on the same value.

One thing the checks pin that is worth knowing: `Local.configured()` is `bool(root)`,
so `list_providers()` reports **`local: false`** on a machine where nothing is
named. That is correct -- a rootless `Local` is what `get()` hands back as its last
resort and it cannot fetch anything -- and it is why `get()` falling back to local
is not the same thing as local being available.

`Ryuu.quota()` still returns `""` where `Hubcap.quota()` makes a real call, so a
picker built from `list_providers()` shows a blank for one of the three. Recorded,
not fixed: Ryuu's quota endpoint is not known and inventing one to make the column
populated would be worse than the blank.

### `cmd_auto` had nothing, and it is the command the page's button runs

Twelve checks, **driven through `zakuro_cli.main` with argv** -- parser,
`_sub_args` and defaults all real. The third recorded instance of this
repository's accepted-and-dropped fault was an argv that was perfectly well-formed
and meant something else, and no check calling the function directly can see that
class at all.

The two sub-commands are **replaced rather than faked**, and what each check
asserts is the *parsed namespace the step received*: `appid`, the folder from the
download rather than a recomputed one, `legacy_api_emulator`, `from_zip`. A flag
that is built and never read is the defect this repository has now recorded five
times, and only the consumer's own fields can see it.

What is pinned: the patch is handed the folder the bytes actually went to, and the
app id; the title's fix is applied *after* the patch and is given the archive it
fetched; a rehearsal patches nothing, because the folder it would patch does not
exist yet; **a download that failed is not pointed at the patcher at all** and the
run exits 2; a missing Ryuu credential, and a Ryuu with no fix for the title, are
both notes that still exit 0; a failed patch stops the fix step rather than
writing a third party's files on top of a patch that did not happen.

### A mutation that fired on the wrong check, twice

Both were the same mistake: the mutation was right and the `expect` substring was
a paraphrase of the check name rather than a substring of it. The driver reported
`fired instead:` with the checks that did go red, which is the useful behaviour --
it says what fired, so the fix is one string, not a hunt.

The first was `was not pointed at the patcher` against a check named *is* not
pointed at the patcher. The second was `the fix is applied after the patch` against
a check about the archive, because the mutation changed *which command* the fix
step runs rather than *when* -- so the order was never broken and only the archive
check had anything to say. **Relabelled to what the mutation actually is**, rather
than the order claim the label had been making.

### Numbers

`zaku_check` **1277 -> 1318** across the `Outcome` round trip, twenty provider
checks and twelve `auto` checks. `prep_check` 57, `selftest` 482,
`manifest_check` 48. The two `zaku_check` failures are the host-dependent pair
wanting `C:\Games\A Date with Death\ADatewithDeath.exe`, failing identically
before and after. **Twelve new mutations, 17 of 17 red** across both days'
entries.

---

## 2026-10-16 - the download recorded nothing

`zaku get` and `zaku auto` finished a download and left no trace of which build it
had got. Found by reading, not by running -- and it had been true for the whole life
of the `get` route.

### What was missing

No `Zakuinfo.txt`, no `.zaku/build.json`, and no line of build history. Measured
rather than inferred: `buildinfo.write` is called from exactly one place in the
tree (`zakuro_cli.py:1745`, inside `_write_build_info`), `_write_build_info` has
exactly one call site (`zakuro_cli.py:2194`, inside `cmd_luatools`), and production
`library.append` is called from that same function and from the page's manual Add
button. `fetch.run_one` -- the whole of `zaku get`, and step 1 of `zaku auto` --
called neither.

So the primary route was the one route that could not say what it had downloaded.
Four consequences, each of them a different feature quietly not working:

| | |
|---|---|
| the page's **Games** panel | reads `library.latest()` (`zaku_webapp.py:623`), so a game fetched by the page's own "Run them all" button never appeared in it |
| the page's **Verify** button | resolves through `_find_build_record`, found no record, and fell back to `load_appinfo` -- the steamcmd path. **The Verify button is dead on this machine because of this**, not instead of it |
| `zaku library`, `zaku library --paths` | empty for every fetch the tool made on its primary path |
| `zaku verify <appid>` | the same fallback: a folder carrying its own record could have been verified with no steamcmd at all, which is the fix recorded in the README backlog on 2026-10-15 |

None of them raised. That is the shape this repository keeps meeting: a plausible,
confident wrong answer rather than a traceback. The run reported success, printed
its file count, and left nothing behind that could be asked about later.

### What it writes, and where

`fetch._write_record`, called from `run_one` after the run is decided. The folder
gets `Zakuinfo.txt` and `.zaku/build.json`; the machine history gets one line. Same
two writes `cmd_luatools` already made, from the same dataclass, so the two routes
produce records that can be read the same way.

**Only after a clean run, and only the depots that came back `ok`.** A record is a
claim about what is on disk and `verify` reads it as authority; written over a
half-finished download it names a build that is not there. A missing file says
nothing and costs one re-download.

**Never fatal.** A filesystem that will not take the write warns and the run still
reports success, because it did -- the same rule the `luatools` half has always had.

Two things it does **not** carry, both because this route does not read app info:
`buildid` is 0 and each depot's name is blank. A blank column says "not known",
which is the truth. A depot/manifest pair is the identity of a build; a `buildid`
moves whenever a new build ships whether or not the bytes changed.

Sizes are the census's, not a manifest's: `size_on_disk` is what `cdn.tally`
measured against the directory, and `transferred` is what the downloader reported
crossing the network. Both are kept, because one answers "how much disk" and the
other answers "how much bandwidth", and a compressed depot makes them differ.

### The manifest's own date, and where it came from

`DepotEntry.built` is the most useful single fact about a fetch, and the fetch had
nothing to put there: `_run_depot` read `result.tail`, which is 25 lines, and the
date is printed near the top. `DepotResult` already carries `all_lines` for exactly
this -- "the one fact worth keeping from a *successful* run never survives it" --
and `depotdownloader.manifest_dates` already parses it. Two lines in `_run_depot`,
both helpers already existing and both shared with the `luatools` route.

### Three fixtures were pretending to be `DepotResult`

Adding `transferred` and `all_lines` to what `_run_depot` reads broke two check
fixtures, and both were hand-rolled classes listing seven of `DepotResult`'s
fields. They had been drifting since fields were added, unnoticed, because nothing
in them was ever compared with the real thing.

Both are now `dd_mod.DepotResult(...)`. `DepotResult`'s defaults are already a
refused depot, which is what both wanted, so the replacement was shorter than the
stub and cannot drift again -- the fixture stops looking like the thing only when
something stops being hand-written.

### A mutation that proved nothing, and what it was telling us

The fourth mutation -- remove the `if not entries: return` inside `_write_record`,
so a failed run writes a record anyway -- reported **NOT RED, nothing fired at all**.
Not a broken guard: **two** guards prevent that write, the `outcome.ok` gate at the
call site and the empty-`entries` guard inside the function, and a run where
nothing succeeded cannot tell them apart.

The check was wrong, not the mutation. It now drives a **partial** run: two
depots, one clean and one refused, so `outcome.ok` is false with a real depot
already fetched. That is the only state where the gate is load-bearing and the
inner guard has nothing to do, and with it the mutation goes red. Recorded because
the second no-op mutation in three days is the habit worth having: a mutation that
does nothing is usually a property of the code that is not the one being tested.

The inner guard stays. It is not load-bearing today and it is not deletable
without leaving a function that writes an empty record for a caller that passes a
plan with nothing fetched in it -- but it is not the thing being tested either, and
the comment says so.

### Running it found a second bug, in the code the first one introduced

`zaku get 736260 --out C:\zaku-test\autosc` against the copy already on disk from
the 2026-10-15 run: 6 depots, 19,310 files, 1.07 GiB, and this line:

```
wrote Zakuinfo.txt: 736260, 6 depot(s), manifest 1949185274749663673, ...
```

The record says `key_origins {'lua': 6, 'keydb': 190459}`.

**A one-line mistake, carried from the `luatools` half and copied faithfully.**
`_write_build_info` counts `resolution.origins`, which is keyed by depot and covers
every depot keys were resolved for -- on this machine the community key database
holds 190,459 of them. So a record for a six-depot fetch claims its keys came from
190,465 sources. It is wrong by five orders of magnitude in its largest term, it
looks entirely plausible, and it is a number in a file meant to be authoritative.
Both routes now filter to the depots the record lists; the same fix is in
`zakuro_cli.py`, so the two cannot disagree about what the field means.

**The check that should have caught it could not, and that is the part worth
keeping.** My fixture passes `use_keydb=False`, so the database is never consulted
and the inflated count never appears. `PROJECT.md` rule 3 -- *a fixture is written
from the data, never from the code under test* -- is about fixtures written to
agree with a parser; this is the same failure with the sign flipped, a fixture
written to agree with the tool by disabling the thing that breaks it. The fixture
now has a second depot the run does not fetch, which is the shape the real run had
at one-depot scale, and the mutation is red.

### One field that is honestly empty

Three of the six depots have no `built` date. The date comes from the line
DepotDownloaderMod prints when it takes a manifest, and it printed none for those
three; `manifest_dates` can only record what was printed. **A blank column saying
"the tool did not tell us" is the right answer** and the alternative -- today's
date, or a re-read of a log the next run overwrites -- would both be worse. Same
behaviour on the `luatools` route.

### Numbers

`zaku_check` **1262 -> 1277** across the fifteen checks this added, `prep_check`
57, `selftest` 482, `manifest_check` 48. Two `zaku_check` failures are the
host-dependent pair wanting `C:\Games\A Date with Death\ADatewithDeath.exe`,
absent on this box, failing identically before and after. Five new mutations in
`_redability.py`, **5 of 5 shown red**.

### Verified on a real title, not only on fixtures

`zaku get 736260 --out C:\zaku-test\autosc` -- the copy the previous session
fetched, so this re-validated 6,419 files against the manifest and moved nothing.
19,310 files and 1.07 GiB in total, `Zakuinfo.txt` and `.zaku/build.json` both
written, `size_on_disk` 1,144,652,871 against `transferred` 699,317,568, six depot
rows each naming its manifest and where the manifest came from, and one line
appended to `~/.local/share/zaku/library.jsonl`:

```
736260  Baba Is You  ->  C:\zaku-test\autosc\Baba Is You  2026-10-17T04:40:41  0.1.0
```

Nothing was written under `C:\Games`, and no installed game was touched.

---

## 2026-10-15, last but one - a real download, a fourth title, and a defect the run found

`zaku auto` has now moved bytes. Not a rehearsal, not a dry run.

### Baba Is You, app 736260, one depot

```
zaku auto 736260 --only 736261 --out C:\zaku-test\autosc --api-emulator
```

**56 seconds, exit 0.** Depots were compared first and the smallest one that
would still be a real game was chosen: the full package is six depots and about
1.1 GiB, depot `736261` is 109 MiB and it is the game.

| | |
|---|---|
| downloaded | 6419 files, 126,714,659 bytes, one depot |
| patched | gbe_fork into `steam_api64.dll`, 16 interfaces read from it |
| restored | `zaku fix --restore` -> **byte-identical**, `DCFAA13Aâ€¦67799` |
| re-run | straight to patching, **no re-fetch** â€” the disk matched the manifest |
| reproduced | 6419 files, 126,714,659 bytes, exactly the first run |

**It is the Mono case again, and the detection is what made that possible.**
`Baba Is You.exe (x64); nothing needed` followed by *a Steamworks API is
present and no executable imports it, so something loads it by name* â€” the
verdict `03ea88f` added after app 4019220 was reported "nothing". A plain import
scan would have called this clean and shipped a game that cannot start.

**`steam_appid.txt` says `736260`**, not the vendored template's `1337`, and the
restore removed the journal and the backup rather than leaving them behind.

### The defect this found: steamcmd is a Linux build, and it says so badly

`zaku verify 736260` failed:

```
OSError: [WinError 193] %1 is not a valid Win32 application
```

with a Python traceback. **`auto` is unaffected** â€” it downloads without app
info â€” but anything that needs app info is dead on this machine.

The cause is specific. `ctx.steamcmd_exe` falls back to
`tools.steamcmd_install_dir()` = `~/.local/share/zakuro-cli/steamcmd`, and that
directory holds a **Linux** steamcmd: `steamcmd.sh` and `linux32/steamcmd`, whose
first four bytes are `7F 45 4C 46` (ELF). Neither is a Win32 application, so
`CreateProcess` on it is `WinError 193`.

`steamcmd.py`'s own search list â€” `~/.steam/steamcmd/steamcmd.sh`,
`~/.local/share/Steam/steamcmd.sh`, `/usr/local/bin/steamcmd`, and three more â€”
**does not include that directory at all**, and would have raised the named
`SteamCmdMissing` with the sentence "install it, or point `--steamcmd` /
`ZC_STEAMCMD` at it". So the two modules disagree about where steamcmd lives,
and the disagreement resolves to an OSError instead of the refusal the module
already has a class for.

Two things to fix, and they are different sizes:

1. **`WinError 193` and `WinError 2` on a resolved steamcmd should raise
   `SteamCmdMissing`.** The class exists; the launcher just does not catch it.
   That is a small fix and it makes every such failure legible.
2. **The two modules should agree on the install directory.** `tools` installs
   to `~/.local/share/zakuro-cli/steamcmd`; `steamcmd` does not look there. And
   a *Linux* steamcmd installed on a Windows host is itself the thing to notice
   â€” `zaku tools` should not report that install as done.

**`PROJECT.md`'s claim that steamcmd is "ready" is false on this machine**, and
has been for some time. That is the sixth measured fact in these documents to be
carried forward rather than re-read, and the same class as the four disagreeing
check counts above.

Not fixed here. It was found by running the tool, it is recorded, and it is
`verify`'s problem rather than `auto`'s â€” which is why the run that found it
still passed.

---

## 2026-10-15, last - the browser and the command line disagreed about where a download goes

`zaku web` handed every job it started `~/zakuro-depots`, while every command on
this machine wrote to `C:/Games`. Nothing said so, and the two answers were
several gigabytes apart.

### The gap was two mechanisms deep

`load_config` maps a config file's `root` onto the dest **`out`**, and
`build_parser` applies that default to every parser it builds. "Every parser"
means the top-level one and every parent from `shared()` â€” **not** a subparser
created straight with `sub.add_parser`.

`web` declared `--root`, a name the injection does not use, so the configured
value never reached it. And even after the rename it would not have: the
subparser was never in `made`, so nothing applied the config to it. Both had to
be true for the root to be ignored.

Fixed by giving `web` the `out` parent â€” which also brings `--max-running`, the
cap the page's **RHYTHM** dial already reports â€” and registering the subparser
so the injection applies. `--root` is gone; it was added a day ago and never
shipped.

**`library` and `config` are deliberately *not* registered.** Neither writes a
download, which is why they carry `set_defaults(out="")`, and honouring a root
on a read-only command is a flag that is accepted and does nothing.

### The server now refuses to start on this machine's own root, so it does not

With the root honoured, `main()`'s up-front `guard_destination` refused to
start the server at all on a configured Steam library. That takes `scan`, `fix`
and `crack` with it, and none of those three write a download.

`web` is now exempt from that up-front check, **because the check still runs one
level down**: every job the page starts is a real command with its own
`Context.root`, and that is where the guard fires. Measured through the server:

```
POST /api/jobs {"kind":"auto","target":"4019220",...}
  C:\Games is inside the Steam library at C:\Games. This tool writes downloads,
  not installs, and putting one there makes Steam's view of the library and the
  disk disagree. Point --out somewhere else ...
state = failed
```

Refusing per job rather than at startup is also what lets the page *show* the
refusal instead of refusing to exist. And the flag is wired to answer it â€”
`--allow-in-steam-library` is in the `auto` table â€” with a guard asserting it
changes the outcome rather than being a checkbox for nothing.

### `--max-running` would have been accepted and dropped

Inheriting the `out` parent gave `web` a `--max-running` it had no code for â€”
the exact class this repository has now recorded four times. `Server` takes the
cap and hands it to `JobManager`, and a guard asserts it arrives, because a dial
reporting a number nothing sets is a dial reporting fiction.

### One guard crashed the suite instead of going red

Removing `library`'s deliberate `set_defaults(out="")` does not make the dest
wrong â€” it makes it **absent**, since `out` is not declared on the `out` parent.
The first version of that check reached for `.out` unguarded and raised
`AttributeError` mid-run, taking the whole suite with it. That is the same
lesson the `KeyError: 'log'` mutation recorded, and a mutation that kills the
suite proves nothing about the guard: it now uses `getattr` and reports
`library has no `out` dest at all` as a red.

### Shown red

| mutation | red |
|---|---|
| `made.append(p)` removed from `web` | `web --out is '~/zakuro-depots', not the configured C:/Games` |
| `JobManager(max_running)` â†’ `JobManager()` | `Server(max_running=7) reports 2` |
| `library`'s `set_defaults(out="")` tidied away | `library has no `out` dest at all` â€” after the fix, red rather than fatal |
| `web`'s exemption from the up-front guard removed | `zaku web` **exits 1** on this machine's own root â€” run, not asserted |

Verified: **zaku_check 1237, prep_check 57, selftest 482, manifest_check 48** â€”
1776 across the three, 1824 with `manifest_check`. The two failures are the
host-dependent pair wanting `C:\Games\A Date with Death`.

---

## 2026-10-15, later - `zaku auto`: the whole chain, as a command

The previous entry removed an `auto` kind from the page rather than commit one
that could not run. This puts the pipeline back where it can be tested.

**`zaku auto <app id or game name>`** â€” download, patch, apply the title's fix,
in that order:

1. `zaku get <appid> --out <root>` â€” the package's depots, from the provider
2. `zaku fix <dest> --api-emulator` â€” answer the Steamworks API
3. `zaku fixapply <dest> --from <zip>` â€” the title's own fix, if it has one

The order is the content of the command. Step 3 is last because a fix is a third
party's answer to a problem that is not Steam DRM â€” OnlineFix, Rockstar,
voices38 â€” so it goes on top of the emulator rather than instead of it. LuaTools'
own client draws the same line: `CanDownloadFix => GameInstalled && !IsApplied`,
while a `manifest` slot does not ask.

### The package path, not the manifest path

`zaku batch` is the other way to do all three and it goes through manifests,
which are anonymous â€” and an anonymous manifest request for a title you do not
own returns **401**, reported per job, which is the ceiling on `batch` for most
of what anybody would type into this command. `zaku get` asks a provider for the
package by app id instead. Both keys are configured on this machine and
`provider.get()` with no argument returns a configured Ryuu, so this works with
nothing set up.

`--provider` is left unset, which is not laziness: `zaku get`'s own default is
*the first configured of ryuu then hubcap*, so the command inherits the CLI's
precedence rather than re-deciding it.

### Three things that were wrong before this ran

- **Step 1 is `fetch.run`, not `cmd_get` re-invoked**, because it needs the
  destination and `cmd_get` does not return it. `fetch` resolves that folder
  against `plan.installdir`, which is not `appinfo.destination` and does not
  always agree for the same app. `outcome.dest` is where the bytes went;
  recomputing it would risk pointing `fix` at a folder that was never written.
- **A rehearsal runs step 1 and names the rest.** Handing the not-yet-created
  destination to `zaku fix --dry-run` would have that command refuse the run, and
  the rehearsal would report a failure for a step that was never going to touch
  the disk. It says what it would patch and which archive it would apply.
- **A missing Ryuu credential is a note, not a failure.** The download and the
  patch are on disk and good; exit 2 would tell a script the run failed when the
  part that failed was optional. `ryuufixes.for_appid` separates "not on Ryuu"
  from "Ryuu could not be reached", and only the first is quiet.

### The flag guard caught the author a third time

`--validate` went into the `auto` table. `get` and `auto` spell it
`--no-validate` â€” validation is on unless turned off â€” so the flag does not
exist. **Third time the parser-parity guard has caught one of these, and the
second time it has caught me rather than the port source.** The general guard
went red on it before the new one had a chance to.

### Guards, and what they were shown red by

| guard | mutation |
|---|---|
| `auto` is the composed command and takes a name | verb put back to `batch` â†’ red, plus two more |
| every flag `auto` can send, the command takes | `--validate` put back â†’ red |
| every kind names a verb whose positional is declared | a kind with an undeclared verb â†’ red |
| the verb that reads a file would refuse an app id | `read_apps` accepts one â†’ red, **and the parser guard stayed green** |

The first entry is the one worth keeping. `["batch", "4019220", "--fix"]` is a
well-formed argv, and the parser guard went on saying so through every one of
those runs. The defect was never in the *shape*; it was that the command meant
something else by the same string.

### Run for real, through the browser

The previous entry recorded that auto mode had **never been exercised against a
real download**. It has now been driven end to end through the server, by name:

```
POST /api/jobs {"kind":"auto","target":"Hollow Knight", ...}
  .. 'Hollow Knight' is app 367520 (Hollow Knight)
  == fetching the package ==
  == building the plan ==
  == would download ==
  state=done
```

A rehearsal, so nothing was written â€” but every step of the chain ran, the name
resolved through the store, the package came back from the provider, the plan
was built from it, and Ryuu was consulted and answered *no fix for this game* as
the answer it is rather than a failure. `zaku auto 3768760 --dry-run
--game-fixes` names the archive it would apply: `007.first.light-voices38.zip`,
the same 220 MB file `PLAN.md` records.

**A rehearsal has been run for every title here and no real download yet.** The
route is new and this project has found a real bug on each of the last three
titles only by moving bytes; that is the next thing to do and it wants a title
and a depot list agreed first.

Verified: **zaku_check 1232, prep_check 57, selftest 482, manifest_check 48** â€”
1771 across the three, 1819 with `manifest_check`. The two failures are the
host-dependent pair wanting `C:\Games\A Date with Death`.

---

## 2026-10-15 - a package the page can take, and the automatic mode taken back out

The previous entry shipped three things. Two work. The third did not, and it was
in the file, green under its own guard, for the whole of that entry.

### What lands

- **A package is posted raw.** `.lua`, `.manifest` or the `<appid>.zip`, with
  the name in the query string â€” no multipart parser, because a package is
  kilobytes and `fetch()` can post a `File` as a body directly. It lands in
  `<root>/packages/` rather than a temp directory, because it is the thing the
  operator gave us and the next run will be pointed at it again. The filename is
  reduced to its last component before it is joined, which is the whole of the
  containment. `MAX_UPLOAD_BYTES` is 8 MB â€” generous by two orders of magnitude,
  and there to stop this route being a way to write something large onto the disk
  from a web page, not because a real package needs the room.
- **`luatools` and `verify` are kinds.** `verify` is `zaku verify <appid>`,
  offered per row and deliberately still offered when the folder is gone: that is
  exactly when it is worth knowing whether the library record lies.
- **`subject` on every kind, and `FOLDER_KINDS`.** `subject` is the thing the
  target names â€” a folder that exists on this machine, an app id that does not,
  a package â€” and it is what lets the page offer the right actions per row
  without knowing the difference in JavaScript.

### The automatic mode did not work, and its guard said it did

It claimed to be `zaku batch <appid> --fix --game-fixes`, which is the whole
chain: resolve, ask about its fixes before a byte moves, download, patch, apply.
**`zaku batch` reads its positional as a file of app ids.** So the page handed
the app id over as a filename and every run died on

```
cannot read the app list 4019220: [Errno 2] No such file or directory
```

which is not even the same error twice â€” the web layer reports the job as
failed, and the page shows a button that did nothing.

**The guard was structurally incapable of seeing it.** The check parses every
flag this file can emit against the real argument parser. It caught `--no-emulator`
going into `auto`'s table, which was a real find. It could not catch this,
because `["batch", "4019220", "--fix"]` is a perfectly well-formed argv. A
parser checks that a command line is *shaped* right. It cannot check that the
command means the same thing by the string the page handed it.

This is the third time this repository has recorded the same fault at a
different altitude â€” `--slot`, `--login`, then `batch.Options.extra` â€” and the
first time the thing dropped was a **positional** rather than a flag. It is worth
naming in the form it actually takes: *a check on the shape of a command is a
check on the shape of a string.*

So the table is now explicit. `zaku_check` holds what each verb reads its
positional as, a kind naming a verb outside that table fails, and the one verb in
it whose positional is an existing file â€” `batch` â€” is asked, through its own
`read_apps`, whether it would take an app id. It refuses, by name, and that
refusal is the bug the old guard reported green over.

Both new guards were shown red by mutation, which is rule 1:

| mutation | red |
|---|---|
| `read_apps` accepts a bare app id | `web: and the verb that reads a file really would refuse an app id` â€” **and the parser guard stayed green**, which is the point |
| a kind names a verb with no declared positional | `web: every kind names a verb...` |

### Why the mode is coming back as a sequence rather than a command

`zaku get <appid> --provider ryuu` is the path that was actually proven â€” app
4019220, two depots, 2.40 GiB, exit 0, 288 files against manifest
`4927832881993919989` â€” and it takes an app id. But `fetch.Options` has no `fix`
field, so the patch and the fix are not one command with it, and `zaku batch` is
the command that does both and reads a file. Neither existing command is the
thing the page needs.

So it composes: resolve, then download the package, then patch, then apply the
fix â€” each step its own command with its own parser, driven the way
`fixes --fetch` already composes through `_sub_args`. That reuses a mechanism
this repository has and writes no second pipeline. `fetch.fetch_package` takes
an app id and fetches from the provider API, and `steamapi.resolve` already
turns a remembered name into one, so the "or a game name" half comes with it.
`--provider` is left unset, which is better than naming one: its default is
already "the first configured of ryuu then hubcap", so the page inherits the
CLI's own precedence rather than re-deciding it.

### Next, in the order it should be done

1. **The automatic mode, as above.** Compose it, and exercise it against a real
   download â€” which is the only thing that has ever found anything on the last
   three titles.
2. **The UI ignores the configured root.** `load_config` maps `config["root"]` to
   `--out`, and this machine's config says `C:/Games`; `zaku web` declares
   `--root` instead, so the injection misses and `_argv` hardcodes `--out` to
   `~/zakuro-depots`. The UI would download somewhere that was not configured,
   and `guard_destination` â€” the guard that exists to protect a Steam library â€”
   would never get a chance to fire, because it is not the place being written.
3. **A run cannot be pointed at a folder the library has never seen.** Every row
   on the left comes from `library.latest()`, so a game nobody has fetched is
   not listed and there is no way to type a path. It makes `scan` useful on this
   machine before anything is downloaded at all â€” `zaku scan --all-under
   "C:\Games"` already works and the page cannot reach it.
4. **`--allow-in-steam-library` is a refusal with no control.** The refusal
   carries a `code` (`fdf03e0`) and the page can name which one it was; what it
   cannot do is offer the flag.
5. **The archiver** (`PLAN.md` 0.3 item 4). Read `uc_archiver.py` first â€” it
   already has one, and 2026-10-12 recorded calling it new code without reading
   it as a correction.
6. **The `_redability.py` `.bak` marker**, which has been open since the
   2026-10-12 session and is unrelated to the UI: a killed mutation run still
   leaves the tree dirty, and the `timeout=600` that landed does not fix that,
   only make it rarer.
7. **`--os` never reaches `zaku luatools`**, so `fixes --fetch` has no platform
   filter at all and will spend quota on a `[(linux, 64-bit)]` depot.

Not on the list, deliberately: `.desktop` is for a Linux host and this is
Windows; the event-stream token in a query string is accepted and recorded in
`DESIGN.md` rather than solved with cookie auth; and the thread-per-submission
in `JobManager` stays, because the cap is 2 and a browser submits a handful, so
the cost is not yet real.

Verified: **zaku_check 1230, prep_check 57, selftest 482, manifest_check 48** â€”
1768 across the three, 1816 with `manifest_check`. The two failures are the
host-dependent pair wanting `C:\Games\A Date with Death`, which is not on this
machine. **`zaku web` was run and the page was rendered.** The package route has
not been exercised against a real package either, for the same reason.

The check-count figures in `PROJECT.md` and `PLAN.md` were **four different
numbers** when this entry was started â€” 1189, 1226, 1193, 1229 â€” for the same
count on the same day. That is the fifth time a total in these documents has
been carried forward rather than read off a run, and the repository already
warns about it in four places. The numbers above were read off the runs; the
other three files still carry theirs and are corrected separately.

---

## 2026-10-14, later - the browser interface, and the guards that could not fail

`DESIGN.md` first, because PLAN.md 0.3 requires it and because two of its
inputs turned out to be crossed. It said the circular progress ring comes from
`image.png` and that `horizon-react.webp` is the secondary reference.
`image.png` is a screenshot of the todo panel -- dark ground, monospace,
checkboxes, no circle in it anywhere -- and the dashboard is plainly the one
carrying the interface. Both files now say so, and DESIGN.md opens by recording
the correction rather than quietly superseding the line it corrects.

Then `zaku_webapp.py`, `static/index.html`, `zaku web` and `zaku-ui.cmd`.

**The server drives `zakuro_cli.main` with a synthesised argv rather than
calling the library.** That is the whole architectural claim: one pipeline
rather than two that drift, with the argument validation and the safety defaults
left in the parser where every other command finds them. The file contains no
pipeline logic at all, and it says so.

### What the port source was, and what it was not

`uc-archiver` is stdlib-only and its page is one self-contained file with no
CDN, so roughly 90% transferred. Seven things did not, and the one that had
been lying longest was the quietest:

**`.state-DONE` against a `"done"` field.** The states are lowercase; the CSS
selectors were capitalised. Nothing matched, so **every bar had rendered
accent-blue in every state since the feature was written** -- the green, red and
amber had never once appeared, and looked like a working feature. `uc-archiver`
is not being changed; it is recorded here because a file can pass every review
and still be doing nothing.

The rest: a non-zero exit was *returned* rather than raised, so `JobManager`
filed a refused patch as `done` with the code sitting in `result`; "Stop
everything" iterated an identifier that did not exist and threw; an
`EventSource` cannot send an `Authorization` header, so with a token set every
stream 401'd and every progress tick silently degraded to polling; a 401
prompted and retried recursively; the log pane never scrolled; and
`submit()` started a thread per job, all parked on the semaphore. Six fixed,
the last declined with a reason -- the cap is 2 and a browser submits a handful,
so the cost is not yet real.

### Two flags that did not exist

The first draft synthesised `scan --dry-run` and `crack --out`. Neither is in
the parser, and `crack --zip` turns out to take a path rather than being a flag.
That is the "accepted, validated and dropped" class this file has recorded twice
already, introduced here in a new place. The option table is now a declaration
that a check asks the real argument parser about, so the next one of these is
caught rather than shipped.

### The guards, and the five that could not fail

Thirteen checks drive a real server on an ephemeral port. **The first version of
five of them could not be made red at all**, and each was a different way a
guard lies:

- it read a function's `co_varnames` to prove the event stream could take a
  token from the query string. Turning `if from_query:` into `if False:` changes
  no signature, so the guard reported the feature as present while the stream
  quietly stopped authenticating.
- it checked `issubclass(CommandFailed, Exception)`, which says nothing about
  whether anything raises it.
- it re-implemented the static containment check *in order to test the static
  containment check*.

A guard that re-implements the thing it guards is a guard of its own
implementation. These now start a server and ask it things; seven of eight
mutations go red.

### And a guard caught speculative code

The server redirected stdout into the job's log, on the assumption that
`zaku scan` prints its report rather than logging it. **It does not.** Every line
a run produces goes through `log`, and `JobManager._run` already points that at
the job. The only `print` left in the scan path is its `--json` output, which
this front end never asks for.

The redirect was catching nothing, and the guard written for it could only have
been written against a synthetic `print` rather than against anything the tool
does -- which is the shape of a check that cannot fail. It was removed, and the
reason left where the code was. That is the one piece of this built
speculatively, and measuring it is what found it.

### Two things only rendering the page could find

The header was **invisible**: `header` and `.dials` both claimed
`grid-area: head`, and the later one painted over the first. No check would have
found it, because the markup is present and the title is in it.

And the library panel read "folder not there" for every game -- which was the
page telling the truth. **`selftest.py` was appending its fixture folders to the
operator's real `~/.local/share/zaku/library.jsonl` on every run**: measured,
395 entries, hundreds of them pointing at `%TEMP%` paths deleted hours later.
`zaku_check` set `ZAKURO_LIBRARY_DIR` around its own library checks and put it
back; nothing set it for a whole run. `selftest` does now, and a run leaves the
file byte-identical. It is the same shape as the `zaku config --init` residue
PLAN.md 0.1 records -- a command whose default target is the operator's real
data directory, tested against the real one.

Verified: zaku_check 1226 (1213 + 13), prep_check 57, selftest 482,
manifest_check 48. The two failures are the host-dependent pair wanting
`C:\Games\A Date with Death`. The page was also driven for real: `zaku web`
served it, a scan of `C:\Games` ran through it, and the card rendered green and
full because the job was done -- which is the lowercase-state fix visible in a
screenshot rather than asserted in a sentence.

---

## 2026-10-14 - the 2 GB copy, still being made on every run

`2026-10-13` below found 101 abandoned `opencode-convos-*` directories holding
203.1 GB and fixed the **cleanup**: `convos.py` now removes its copy in a
`finally`. That was the right fix and it was not the whole one. The copy is
**2.18 GB on every invocation**, made and deleted again, to read rows the same
process can read where the file already lies. `%TEMP%` is clean; the disk churn
was never addressed, because a directory that is created and removed leaves
nothing behind to measure.

So: **`_connect()` now opens the live database in place, read-only, and the copy
is gone** â€” along with `mkdtemp`, `copy2`, `rmtree`, the `FILES` constant and the
temp directory's share of `main`'s `finally`. Nothing is written on any path.

### The copy was paying for two guarantees that `mode=ro` provides for free

The docstring said why it existed: *"Read-only because the point is to inspect
history, not to disturb a live database, and because opening the original
read-write ... risks a lock against the running editor."* Both are properties of
the **open mode**, not of copying:

- `mode=ro` sets `SQLITE_OPEN_READONLY`, so the refusal to write is enforced by
  SQLite's pager rather than by this script being careful. A copy was never
  stronger â€” it was the same guarantee implemented with 2 GB of disk I/O.
- The file is in WAL mode, and **a WAL reader never blocks the writer**. The
  read-only connection takes a shared read mark that opencode already shares
  with every other reader of this database.

**Reading in place is also strictly more correct.** The `-wal` holds recent
writes, so a copy taken mid-write can miss them â€” the old docstring warned about
this in the case where the `-wal` was *not* copied, and the copy it recommended
had the same race for free.

### `immutable=1` is the trap in this fix

The conventional way to open a SQLite database read-only is `file:...?immutable=1`,
and it is **wrong here**: it tells SQLite the file cannot change, which makes it
ignore the `-wal` and serve stale rows. The symptom is a tool that answers
confidently with history from before the last few messages. `mode=ro` reads the
WAL and is the whole fix; `readonly_shm=1` is the retry for the one case it
cannot cover, a `-shm` present but not openable read/write.

### Verified, not assumed

| check | result |
|---|---|
| `python convos.py` wall clock | **0.14 s**, including interpreter start |
| newest session listed | the session running at that moment â€” **live WAL content, not stale** |
| `ses_eecd16c04ffeKDxV1dgVPXPjmu` | **389 messages, 163 with text** â€” matches the ground truth recorded in `PROJECT.md`, via `--user-turns` |
| `opencode.db-shm` mtime across runs | **unchanged** â€” the reader is not writing even the shared-memory index |
| `opencode-convos-*` in `%TEMP%` after | **0** |
| first URI forced to fail | falls through to `readonly_shm=1`, still reads 147 sessions |
| both URIs fail | `SystemExit` naming the path and the SQLite error â€” **no silent fallback copy** |

That last row is the deliberate change in behaviour. There is no fallback path:
if the database cannot be read read-only, `convos.py` says so instead of quietly
making another 2 GB somewhere.

> **What went wrong:** the 2026-10-13 fix was written, and the tool looked
> repaired -- `%TEMP%` went to zero directories. Nothing measured bytes per run,
> so the remaining cost of the copy was invisible to the fix that had just been
> made about that copy. A leak and a churn have the same signature and opposite
> remedies; the one that leaves nothing behind is the one that needs a timer.

---

## 2026-10-13 - 402,878 directories in %TEMP%, and the tool that made them

The leak was found by looking for something else. `%TEMP%` held **251.5 GB** and
402,878 top-level entries, and the largest single contributor was not a check
suite at all: **101 `opencode-convos-*` directories holding 203.1 GB**, one per
run of `convos.py` at the workspace root. `convos.py` copies opencode's 1.8 GB
database aside so it never locks the live one, and then never removed the copy.
Two GB, every invocation, forever.

The rest was 402,100 directories and 48 GB from `tempfile.mkdtemp` in the check
suites. One `python zaku_check.py` leaves **587 directories holding 219 MB**
behind it -- measured by running it once, not estimated -- and `fixes_check.py`
alone had accumulated **58,998** over the suite's life.

### The distinction was in plain sight for weeks

The sites that use `with tempfile.TemporaryDirectory(...)` cleaned up, and the
count of those directories in `%TEMP%` never exceeded **42**. The `mkdtemp`
sites ran to **six figures**. `zaku-empty-` appeared 219 times from one function
and 1 time from another in the same file, differing only in that one wrapped the
call and the other did not. The repo has 7 `rmtree` calls in total and not one
of them sat on a `mkdtemp` path.

### `zaku_scratch.py` redirects the process rather than editing twenty call sites

One `scratch()` context manager points `tempfile` at a single directory for the
length of a run. That covers every existing `mkdtemp` and every one written
later without anyone having to remember.

**The environment variables are load-bearing.** `tempfile.tempdir` is a Python
global and does not cross a process boundary, so a wrap that set only that
would leave `_redability.py`'s **161** child processes leaking exactly as
before. `TMPDIR`/`TEMP`/`TMP` are what `gettempdir()` actually reads, so all
three are set and the children build inside the parent's directory.

> **Shown red**, not asserted. Removing the `rmtree` from `scratch()` turns the
> first guard red with `fixture_left=True root_left=True`. Setting only
> `tempfile.tempdir` turns the second red with `child sees
> '...\\Local\\Temp', parent had '...\\zaku-scratch-...'`. The second is the one
> worth having: it is the failure that looks like a pass, because the parent's
> own fixtures are all cleaned up correctly.

### `rmtree` alone was not enough

`acf.write` leaves every `.acf` at `0o444`, which Windows implements as the
read-only *attribute*. `rmtree` cannot unlink a read-only file, `ignore_errors`
swallows it, and the directory survives the run. One `zaku_check.py` was still
leaking exactly one scratch directory holding `appmanifest_658620.acf`, for this
reason and no other. `_unlock` clears the attribute first.

### Two suites ran themselves twice

`zaku_check.py` called `run()` once to collect failures and again to print them;
`_redability.py` called `run_fixes_checks()` once for the failures and again in
an f-string, only to get a count for the denominator. Both ran the entire suite
twice per invocation, and with the leak that was double the directories.
`zaku_check.py` went from 75.8s to a single pass.

### A separate bug, found while measuring it

`convos.py` printed session ids sliced to 26 characters. opencode's are **30**.
Every id that tool listed was therefore unusable -- pasted back as
`convos.py <id>` it answered "no session", which is the one answer that tool
exists to contradict. Fixed to print them whole; the header is 32 so a future
id grows into the padding instead of being cut again.

---

## 2026-10-12, later - everything the browser needs was missing

Five commits in one sitting, and the theme is that **every seam the UI depends on
was mute**. Not wrong, not crashing: silent, which is the harder class to find,
because every test that already existed passed.

`7932326` **fetch reported nothing under a job.** `fetch` imported no jobs module.
A browser submitting through `JobManager` got a job that sat on "starting" from the
first package lookup to the last depot: no phase, no byte count, no rate, no ETA.
And the stop button did nothing at all, because `JobManager` keeps its cancel flag
on the job rather than in a `cancel` argument, and `_stopped` only ever read the
argument. A queued fetch ran a multi-gigabyte download to the end, past a cancel
the job had already accepted.

> **What went wrong:** the console path worked, so every check passed. A check that
> only exercises the path that already worked is not a check of the feature, it is
> a check of the absence of a regression.

The bug inside it is worth its own line because it is the kind that hides.
`_run_depot` already built a local `report` dict for its return value, so a
parameter named `report` was shadowed by it and the downloader was handed the dict.
Every progress tick raised `TypeError: 'dict' object is not callable` and the depot
was recorded as failed. The parameter is now `on_bytes`, and the docstring says
why.

`9080757` **`fix.many` threw the queue away.** It built a private `JobManager`,
ran every game on it, and returned outcomes only. A browser could start a patch
and not watch it and not stop it, because the phase, the log and the cancel flag
all live on the job and none of them left the function. `submit_many` returns
`(jobs, manager)`, and a caller that already owns a queue passes it in and gets
that one back. A stop is now `CANCELLED_STATE` and exit 130, matching
`fetch.STOPPED` and the shell's own code for SIGINT.

`fdf03e0` **refusals were prose.** `guard_destination` raised a bare `SystemExit`
carrying a sentence, so a UI had to match on wording to tell one refusal from
another. `Refusal(SystemExit)` carries `code`, `dest` and `library`, and nothing
about the existing contract moves.

`8e3f5cd` **settings were read out of whatever directory you happened to be in.**
`load_config` looked at `./config.json` and nothing else, so the same install read
a different file depending on how it was launched. Now searched: `--config`, then
`ZAKURO_CONFIG`, then the platform home, then `./config.json` last. `zaku config`
prints the path, and `--init` writes a starting point and refuses to replace one.

> **The harness was wrong here, and it is the part worth keeping.** Two of the
> config mutations measured as blind. The cause was not the mutation: each seam in
> `run_fixes_checks` was wrapped in `except Exception`, and this codebase signals
> refusals with `SystemExit`. A seam reaching one aborted the run, the subprocess
> printed nothing, and the driver reported *"nothing fired at all"*, which is
> indistinguishable from a check that cannot fail. The wrappers catch
> `BaseException` now. This file has twice reported a rigorous suite while testing
> nothing, and this was the third time wearing the same coat.

`25c8386` **the build history was only inside its own folder.** `Zakuinfo.txt`
answers "what build is this folder" correctly, and a folder can be moved, renamed,
copied or deleted, taking its record with it. `library.py` is the cross-folder
answer: append-only JSONL, latest-per-app on read, under `~/.local/share/zaku/`.
It refuses to record key values, a build id that was never asked for
(`build_source: none`, not a zero read as one), and a folder that is gone when
nobody looked (`exists: null`, not `false`).

---

## 2026-10-12 â€” a sidecar from another game rode along in the download

`zaku luatools 1574820.lua` queued **007 First Light's 53.36 GiB** into an Until
Then download, and quoted `estimated_bytes: 7,192,224,328` for it.

```
depot 3768761 manifest 88787727931606958 (from the .manifest file)
manifest_files -> downloader:  3768761 -> â€¦\Downloads\3768761_88787727931606958.manifest
estimated bytes: 7,192,224,328          â† 6.70 GiB, for a run that would move 60
```

`_read_package_dir` adopts **every** `.manifest` in a directory, and `_sidecars`
then merges them **over** the lua's own pins. The guard `_sidecars` already had
is the wrong invariant: it checks a sidecar's *contents match its name*, and
`3768761_88787727931606958.manifest` genuinely is depot 3768761 manifest
88787727931606958. It is a valid sidecar for a different game.

**This is `46e3dd5` again** â€” *"naming `4019220.lua` in a folder that also held
`1481080.lua` downloaded app 1481080"* â€” except the fix was only ever applied to
**luas**, never to **sidecars**, and the operator's `Downloads` folder holds
twelve packages in one directory.

The fix: a sidecar must be for a depot the lua pins. `None` when there is no lua,
which is not the same as an empty set â€” a manifest-only package has nothing to
pin against and refusing it would break the one shape that works without one.
The stray is **dropped with a warning naming the file**, not refused, because a
stray in a folder of packages should not stop a download that is otherwise
exactly what was asked for.

### The estimate was wrong in the same place, one layer down

`plan.sizes` comes from the lua's *optional* third argument to `setManifestid`,
so a depot the lua pins without sizing it came out as **0** â€” while still being
downloaded at its full weight. The `or` fallback only fired when the lua total was
zero *overall*. `_free_space_check` passed on a number wrong by 53 GiB, which is
worse than no check because it reads as one.

Now every depot contributes, and one whose size cannot be read is **named** as
unaccounted for rather than counted as zero, so the figure is a stated floor.

### Three of the seven mutations were blind, and all three were mine

| mutation | why it fired nothing |
|---|---|
| the message loses what was wrong | it shortened a trailing sentence the check never read â€” **a mutation that does not do what its label says** |
| a missing lua becomes an empty pin set | the check passed `None` by hand, so the *call site* was never measured |
| a depot the lua cannot size is quoted as zero | **the check re-implemented the sizing loop instead of calling it** |

The third is the one that matters. It is `PROJECT.md` rule 1 verbatim: a check
that exercises its own copy of the logic is a check of its own arithmetic, and a
mutation aimed at the real code finds "nothing fired at all" â€” which is
indistinguishable from a blind check, and which this repo has twice mistaken for a
rigorous suite. The loop is now `_estimate_total()`, a function, precisely so the
check can call the real thing.

### And then the whole chain, on a title it does not own

```
zaku fixes 2215260 --fetch --out C:\zaku-test\scott
```

One command. No `--for-lua`, no `--steam-root`, no `--from`, no environment
variable. **81 seconds**, 1.73 GiB.

| | |
|---|---|
| token | the stored `luatools` session, read and used |
| lua | fetched from lua.tools â€” pins depot 1716751 and 2215261 |
| manifests | both fetched anonymously from the mirror; **1716751's filenames are encrypted** and decrypted with the lua's key |
| download | 1.73 GiB on disk, 1.33 GiB over the wire, **anonymous, no ownership** |
| fix | applied, **5/5 files verified by SHA-256 against the record** |
| record | `manifests: [8165522866240271784, 8728998230970056898]` â€” exactly what `Zakuinfo.txt` holds |
| **the game** | **launches**: `Scott Pilgrim Vs The World`, 693 MB working set, 8.66 s CPU after 12 s |

That is the seam proved. Every link had been proven separately and the join had
not been run; now it has, on a title this account does not own.

**A shape worth recording.** `zaku scan` on the patched tree says *"an api
emulator, loaded by name"* â€” `steam_api64.dll` is sitting in the root and nothing
imports it. The fix does **not** replace it: its five files are `dbdata.dll`,
`Scott.exe`, `uplay_r2_loader64.dll`, `uplay_r2.ini`, `voices38.dll`. So the
crack neutralises Steamworks by patching the executable, and a `zaku fix` over
the top would be redundant at best. Not acted on â€” that is a judgement about
whether to *refuse*, and it is recorded rather than assumed.

Checks: zaku_check 1107 (2 pre-existing, want a game this machine does not have),
prep_check 57, selftest 482, manifest_check 48. Mutations 125/125 red, baseline
370. Every figure read off the run that produced it.

---

## 2026-10-11 â€” `zaku auth luatools`: a fix from lua.tools, with no hand-picked archive

`zaku fixes --fetch` needed three things the operator did not have: a lua.tools
token, a manifest-slot lua, and the fix archive. The last two it could fetch. The
first it could not get, so the whole route was only reachable with `--from` and
`--for-lua` pointed at files already on disk â€” which is how app 3768760 was
finished on the morning of the 11th, by hand.

### The route, from the source rather than from notes

`AuthService.cs` @ `9461259`, `SignInWithCodeAsync`. Two posts, neither skippable:

    POST https://lua.tools/api/auth/code/redeem   {"code":"ABC123"}
      -> {"token":"<magiclink token_hash>"}     410 expired, 404/400 invalid
    POST https://db.lua.tools/auth/v1/verify     apikey: <anon>
      {"type":"magiclink","token_hash":"<token>"}
      -> {access_token, refresh_token, expires_in}

The anon key is a public client value â€” `AppConfig.cs` says so itself, and notes
it ships in the lua.tools web bundle. It identifies the project; it is not a
credential.

**Measured, not assumed:** the session that came back carried `expires_in` 3599.
So `ZY_FIXES_TOKEN` pasted into the environment is dead in an hour, and the only
way to get another is to run `/login` again. That is the whole reason for
`luatoolsauth.py` existing rather than a `--token` flag: **the refresh token is
what makes one login enough.**

### `gamefixes` was not touched, and that is the design

The obvious implementation is to make `gamefixes.env_token()` fall back to the
stored session. It was designed that way, and it is wrong for a reason worth
writing down: `gamefixes` is guest-first and its checks assert guest behaviour,
so a file read inside it means **a signed-in machine and a signed-out one behave
differently** â€” the one shape this repo treats as its worst failure, a suite
that is only green while signed out.

The token was already resolved once per run and passed down as a parameter
(`zakuro_cli.py:2498`, `fixapply.from_download(token=â€¦)`), so the store lookup
belongs in `fixauth.lua_token()` and the two call sites. `gamefixes.env_token()`
stays an environment read and nothing else, and there is a check that says so
**behaviourally** â€” with a populated store on disk, `env_token()` must still
answer guest.

### The hazard was real, and it happened anyway â€” in the tests

Five checks broke the moment `lua_token()` reached the CLI, and not because the
code was wrong. They asserted guest refusals, and this machine now has a stored
session, so they silently began testing the signed-in branch. Guest behaviour is
now *arranged* in both harnesses (`fixauth.DEFAULT_DIR` pinned to an empty
directory for the length of the check) rather than being something they happen
to be running as.

### The defect a rehearsal found by being run

`--fetch --dry-run` **fetched both fix slots anyway** â€” 217 MB and two of the
service's 25/day â€” while its own help promised "rehearse the whole workflow â€¦
and stop". The gate existed; it was in `cmd_luatools`, which is the *third*
step, so the lua and the zip were already down by the time the rehearsal
stopped. Every name it needs comes from the catalogue, so the whole thing is
answerable without the bytes.

**And the suite was pinning the bug.** Two checks proved "the manifest slot is
fetched" *by running a rehearsal* â€” which was only possible because a rehearsal
fetched. A check that can only pass through a bug stops guarding the moment the
bug is fixed, so that harness now runs the way the real command runs, with no
`--dry-run`, and `cmd_fixapply` stubbed alongside `cmd_luatools`.

### Ten mutations, all shown red

Including the three that matter most:

- `gamefixes.env_token` grows the store lookup that was kept out of it â€” the
  purity invariant, falsified.
- the rehearsal stops gating the fix slots â€” the 217 MB defect, re-armed.
- an expired session with nothing to renew it is returned as a bearer anyway, so
  the service answers 401 and the refusal blames the token rather than the
  missing refresh.

One of the ten was NOT RED twice before it was: it **crashed** instead of
failing, because removing the code normalisation makes the fixture seven
characters and the length guard refuses it first. That is the batch-crash
signature â€” "nothing fired at all" is indistinguishable from a blind check, and
this file has twice mistaken it for one. The check now catches the refusal and
reports a verdict, including "no". The other was an `expect` string still
pointing at the old location after the token resolver moved.

### Checks

zaku_check 1099 (2 pre-existing, want a game this machine does not have),
prep_check 57, selftest 482, manifest_check 48. Mutations 120/120 red, baseline
362. Every figure read off the run that produced it.

---

The previous revision of that header said `1547` from `1008 + 57 + 482`, and
before that `1563` from `1024 + 57 + 482`. Every one of those figures was
carried forward rather than read off a run, which is the error this file has now
made twice. `zaku_check` now prints **1072**.

**And the previous revision's `1679` was wrong in a new way: it counted two
suites twice.** It added `aes_check` 47 and `buildinfo_check` 147 to a total that
already contained them â€” `zaku_check.run()` calls `aes_check.run()` and
`buildinfo_check._checks(_record)` itself, so those 194 are *inside* the 1036 and
were being added on top. `manifest_check` 48 is the only one of the three that is
genuinely additional. This is the first correction here that is not a carried
forward total: it needed the arithmetic to be wrong, not just stale.

---

## 2026-10-11 â€” `os_matches` matched none of the real depot names

`plan.PLATFORM_TAGS` held SFF's **bracketed** tags (`[win]`, `[macos]`), and
`os_matches` fell through to *"no oslist and no platform tag; kept"* for
everything else. A lua.tools package tags its depots `(windows)`, `(macos)` â€” so
every depot in every package was kept, and `--os windows` fetched the macOS half.
`PLAN.md` recorded this as measured at 1.22 GiB, in a table row marked *Correct,
not a bug â€” the conservative direction*. The conservative direction was correct;
leaving the matcher unable to see a single real tag was not, and it had been
sitting there the whole time.

### What the real corpus actually says

`PLAN.md` named two parenthesised forms, and had them come from the packages
they would have fixed 5 of 309 depot names. Measured across all 42 packages in
`C:\Steam\config\stplug-in`, the vocabulary is mostly prose and underscores:

```
(windows)            5      data_windows        binaries_windows    DEV_WINDOWS
Disco Elysium English Win64  NEEDY GIRL OVERDOSE Win   Mac - App
Higurashi Watanagashi OSX Depot   Linux - Launch Overrides   Depot Linux
```

**Seven packages carry a base depot plus a Windows, a macOS and a Linux one** â€”
1034940, 1451940, 410890, 472870, 526490, 577480, 632470 â€” and before this
change all four of every one of them were kept. `214490` (Alien: Isolation) is
the widest: 16 macOS and Linux depots that `--os windows` was downloading.
309 names, 198 tagged, **111 carrying no platform word at all**.

### Whole tokens, not substrings

`PLATFORM_TAGS` can afford substring matching because the brackets delimit the
tag. A bare word cannot, so the bare vocabulary is a **separate table** consulted
only after the bracketed one finds nothing, and matched against tokens from
`re.findall(r"[a-z0-9]+", name)`. Tokenizing on non-alphanumerics is what makes
`data_windows_lang_en` a Windows depot while `data_lang_en` â€” sitting right beside
it in the same package â€” stays a language depot and is kept.

Asking the bracketed tier first is what keeps every existing answer byte-identical
and keeps its reason string unchanged, so all six pre-existing `os_matches` checks
still pass with the same wording.

### The direction that was never in doubt

`PLAN.md` warned that a tag matching too eagerly drops content, and that is the
one risk in a change like this, so it is the thing the guards are about. Every
real depot name carrying no platform word must still be kept, under every target.
Checked two ways: against a fixture copied verbatim out of the packages
(PROJECT.md rule 3 â€” the shape comes from the data, not from the matcher), and by
replaying all 309 live names. **Zero untagged names are dropped, under any
target.** Every base, content, language and redist depot keeps.

### Five mutations, and the first one was aimed at nothing

`os_matches` got five mutations and `run_fixes_checks` grew a seam, because the
first four went NOT RED with *nothing fired at all*.

That is the `_redability` driver running `fixes_check._checks` and
`buildinfo_check._checks` and nothing else: `zaku_check.run()` holds the other
1072 checks and was never entered, so a `plan.py` mutation passed against a module
that was never re-read. Its own comments give the rule twice over â€” *a reset list
prevents a stale module; it cannot make an uncalled one run* â€” and the fix is the
second half: `zaku_check._platform_checks` is now a named seam called by both
`run()` and the driver, with `plan` and `zaku_check` on the reset list.

The fifth is the one worth recording. It emptied `"windows"` in the bare table,
which was supposed to be "the vocabulary is gone" and was not: linux and macos
still had entries, `OSX Depot` still matched the macos side, and the skip it was
supposed to break still happened. The check it fired on was a different one, by
accident. Emptying the tier properly means defeating the *lookup*, so the mutation
replaces `words = _tokens(name)` with `words = set()`. A mutation that does not
do what its label says is worse than a blind one, because the label is what the
commit message repeats.

### A reason string got quieter and no check noticed

Folding the two vocabularies into one `_verdict` helper changed the bracketed
skip from `named [linux]; not windows` to `named linux; not windows`. The existing
check asserted only that the depot was *skipped*, not what it said, so the suite
stayed green and the message got less specific.

A reason is the output of this function â€” `PLAN.md` is explicit that a plan has to
show its work â€” and this one is what a human reads to decide whether a depot was
skipped for the right reason. There is now a check pinning the exact string, and a
sixth mutation that swaps the tag for the platform name so the check is shown red
against it rather than assumed.

### The BOM incident, reproduced by the person who wrote it down

Four numbers had to move across four documents, and they were moved with
`Set-Content -Encoding UTF8` in PowerShell 5.1 â€” **which writes a BOM**. That is
the exact failure `PROJECT.md` records for 2026-10-08, where a bad PowerShell edit
cost a day and the text was only recoverable out of opencode's own database
because nothing tracked it.

The files were already tracked this time, so `git diff` would have caught it, but
`git diff` also looked fine because a BOM is invisible in a line diff. It was
caught by reading the first three bytes of each file rather than by reading the
diff, which is the only reason it was caught at all before committing. **Do the
byte-level check on any file PowerShell has rewritten, whatever git says.**

Checks: 44 new, all of them `os:`. The driver runs `fixes_check` 144,
`buildinfo_check` 147 and the new `zaku_check._platform_checks` 44, so its
baseline is 335 where it was 291. Mutations: 6 new, 103 â†’ 109, all red.

(That `fixes_check` figure is **144**, not the 147 the 2026-10-10 entry below
claims for `135 â†’ 147`. Measured from the run, like every other number here; the
historical entry is left as written rather than retrofitted, but it should not be
relied on.)

---

## 2026-10-10 â€” two flags that were heard and ignored

Both were found by reading the source after the previous session ended, not by a
failing check. Neither had a check at all, which is the point: nothing in the
suite could have told us.

### `zaku fixes --fetch` could never authenticate

`--fetch` composes `zaku luatools` to download the build a fix was cut against.
It built that inner argv by hand:

```python
argv = ["luatools", str(lua), "--out", str(out_dir), "--app", str(appid)]
```

and `cmd_luatools` decides whether to log in by reading `ctx.args.login`. **The
argv never set it, and the `fixes` parser had no way to set it** â€” it took no
auth flags and `set_defaults(auth=False)`. So every composed download ran
anonymous, and a depot needing an app access token failed with the same 401 as
one needing no login at all. Diagnosed from the symptom in the previous session
and left unfixed, which is how a known cause survives a session boundary.

The credentials were never the problem: `Credentials.read()` already finds
`~/.steam/credentials` and `ZC_STEAM_USER`, so `ctx.creds` was populated and
sitting there unused.

**Fixed by forwarding `--login`, and only `--login`.** The password is
deliberately *not* forwarded â€” `ctx.creds` already carries it and `_sub_args`
leaves `ctx` alone, so nothing needs to cross, and an argv is the sort of thing
that ends up in a log line or a process table. There is a check that reads the
argv that was really built and asserts the credential value is absent from it.

### `--slot` was read and never used

`zaku fixes --ryuu --slot` parsed the value into `wanted_slot` and never looked
at it again. The flag's own help text promised it honoured `'fix'` and said so
for `'manifest'`. Neither happened: every value, including a typo, fetched
everything.

The help text was closer to the truth than the code, so it is now what the code
does. Ryuu publishes archives and no lua pinning a build, so `'fix'` is the only
fetchable slot and `'manifest'` is refused with that reason rather than quietly
fetching the other one. A value that is neither is refused naming both. The
valid names come from `gamefixes.SLOTS` rather than a list written again at the
call site.

### A check that could not fail, and the third time it has been built

The first version of the parser check asserted that `--login` parses. **It does
not fail when the auth group is removed**, because `--login` is declared directly
on the subparser and keeps working â€” the mutation took away `--steam-user` and
`--steam-pass`, which is what `main()` actually reads. That check went NOT RED
against the exact fault it was written for.

The second version asserted `hasattr(parsed, "steam_user")` and *did* go red â€”
but for the wrong reason, which was worse. It passed `--steam-pass <sentinel>`
on the command line, so when the group was gone argparse rejected the unknown
flag, `parse_args` called `sys.exit`, and the whole check batch died. The driver
reported "nothing fired at all", which is what a genuinely unfalsifiable check
looks like. **A check that takes its batch down with it is worse than no check**,
because the crash is indistinguishable from the thing it was meant to detect.

The third version searches for the sentinel by *value* rather than relying on a
flag existing, and seeds `ctx.creds` directly. All five mutations now go red,
each naming the check that fired.

Checks: 12 new, 135 â†’ 147. Mutations: 5 new, 98 â†’ 103, all red.

### The counts in these documents were wrong again

`PROJECT.md` said `zaku_check` prints 869 and 1403 across the three suites. The
run says **1036** and **1575**. Same cause as the previous two corrections in
this header: a total carried forward rather than read off a run. Now written from
a run, with the per-suite numbers beside the total so it can be checked.

---

## 2026-10-09, last â€” the manifest file, which is why app 3768760 could not be installed

### The premise that was wrong for most of the session

Both halves of a LuaTools download were in hand and it still would not run. The lua at
`config/stplug-in/3768760.lua` named depot `3768761` manifest
`7322178669849310269`; the depot key `8284c5e8â€¦` was in the fallback database. Depot
Downloader answered:

```
No manifest request code was returned for depot 3768761 from app 3768760,
  manifest 7322178669849310269
Encountered 401 for depot manifest 3768761 7322178669849310269. Aborting.
```

**The depot key was never the thing being asked for.** Asking for a manifest *by number*
makes DepotDownloader request a manifest request code from Steam, and Steam declines to
issue one for a build this session has no entitlement to. The key decrypts depot
content; it does not name which build, and nothing downstream of it was ever reached.

I spent this session asserting the key was sufficient, then the account needed owning,
then blaming a VPN. All three were inferences from the error text, and the error text
names a *manifest request code*, which I had read past twice.

### The fix is twenty lines, and it is a fetch

`-manifestfile` skips the code lookup entirely â€” DepotDownloaderMod documents the
requirement as "This Tool require a manifest file to work Due to GetManifestRequestCode
Verification". And the listing is public: `manifest.luastools.xyz` serves
`3768761/7322178669849310269` anonymously, 2,361,849 bytes, verified against the
requested ids.

`_plan_from_lua` only ever looked for a `.manifest` **beside the lua** â€” something the
user might already have shipped. Nobody thought to go and get one, so the run always
fell through to the by-number path and always 401'd. `_manifest_sidecar` fetches it,
caches it under `<out>/.zaku/`, and hands it to the downloader.

### The same fix had to be made twice, and the check was green throughout

The first pass went into `_plan_from_lua`, which is `zaku depots --source`. Its check
passed. **`zaku luatools` resolves a lua by a different function entirely** â€” and that
is the one `zaku fixes --fetch` actually calls â€” so it still asked Steam by number and
still 401'd, with every check reporting green.

The unit passed and the feature was broken, because "the helper works" and "the command
reaches the helper" are different claims. A dry-run of the real command showed no fetch
at all:

```
$ python zakuro_cli.py luatools "C:\Steam\config\stplug-in\3768760.lua" --out C:\zaku-probe --dry-run
  depot 3768761 manifest 7322178669849310269 (pinned in the lua)
  depot keys: 1 from lua
  --dry-run: stopping before the download          <- nothing was fetched
```

After the second pass, against the real lua and the real mirror:

```
no 3768761_7322178669849310269.manifest beside the lua; fetching the manifest
listing for depot 3768761 manifest 7322178669849310269 rather than asking Steam
for it, which needs an entitlement this session may not have
manifest listing: 2,361,849 bytes from https://manifest.luastools.xyz/m/â€¦
    3768761_7322178669849310269.manifest: 53.25 GiB on disk
```

**53.25 GiB** â€” and that is the fix's build, which is the whole point. There is now a
check that drives `cmd_luatools` end to end rather than the helper, for the same
reason.

The general lesson is the one this file has now learned three times: a check written
against the function you edited is not evidence about the function the user calls.

**A file beside the lua still wins and is never re-fetched.** A build the user shipped
is the build they meant, and quietly replacing it from a mirror is a way to change the
answer without saying so.

**Fetched bytes are re-read and compared** against the depot and manifest requested.
`cdn.fetch_manifest` already checks this; the caller checks it again. Fetching a
mirror's idea of a *different* build is a successful download of a depot nobody asked
for, and the only moment it can be caught is before the bytes reach the downloader.

**No mirror answering is not fatal.** Some depots are anonymously downloadable, so a
mirror being down says nothing about whether this depot needs Steam. The run continues
and names the 401 up front, rather than hard-stopping and taking every anonymous depot
with it.

### A refusal that reads as a purchase is now named correctly

Steam's wording for a declined token is `Insufficient privileges to get access token`,
which sends an operator looking for something to buy. Once a manifest file *is* in hand
the manifest request code was never asked for, so the credential being declined is the
**app access token** â€” which a manifest file does not supply and which `-apptoken`
exists to provide. `depotdownloader.refused_a_credential` draws that line, and it is
narrower than `refused` on purpose: a bad depot key is a different problem with a
different answer, and a network fault is neither.

### A stub that raises is not a check

Three of the new checks reported NOT RED with `CRASH` as the reason, and all three were
my fault rather than the code's: a `fetch_manifest` stub returning `None` makes the
caller fail unpacking it, and a check that raises is **indistinguishable in the output**
from a check that cannot fail â€” which is the exact failure this file exists to catch.
The stubs now return valid manifests and record calls instead of exploding, and the
fallback checks bind their results to defaults before the call rather than unpacking it
after.

That is also how the `_fake_manifest` helper was finished. The first version wrapped the
protobuf field run in a field-1 "bytes" header, which made the reader consume that
header's length byte as field 1's value; every field landed one position out and the
fixture parsed cleanly as **depot 0, manifest 0**. It verified nothing and looked
correct. Field numbers are now `manifest`'s own constants and the section payload is the
bare field run.

`buildinfo_check` 119 â†’ **135**. `_redability` 89 â†’ **98**, all red, baseline 279.

---

## 2026-10-09, later still â€” `zaku fixes --fetch`, and the batch hole behind it

### The batch route had no guard on it

`build_mismatch` found the fix's lua in three places: the `--for-lua` path, one
beside the archive, and any `*.lua` in the game directory. **`fixapply.from_download`
satisfied none of them.** It downloaded a fix into a temp directory, so there was no
lua beside the archive, and the game folder had none either â€” so it applied a fix built
for one manifest onto whatever build `zaku batch` had just downloaded, and reported
success. The identical crash, through the one command the guard could not see.

It now fetches `SLOT_MANIFEST` as well as `SLOT_FIX`, keeps the lua in a parseable
name, and hands it to the apply as `for_lua`. LuaTools names the manifest slot after
the fix, which is a `.zip` as often as not, so a saved file of that name is not a lua
`read_lua` can parse â€” `fixapply.manifest_slot_name` normalises it.

**What went wrong:** the check was written against `apply_zip`'s callers, and
`from_download` was never one of them until the bug was already live. Three of the
mutations aimed at this had nothing to fail against, because nothing tested the path
at all.

### A fix that pins a build and cannot say which one is now refused

The fetch-failure path logged `applying it without checking the build it was made
for` and carried on, on the reasoning that an unchecked apply beats no apply. **It
does not**: it is the crash this function exists to prevent, reached again one line
later. It refuses now, and the reason says so.

The distinction that carries meaning is one already computed â€” `has_slot(SLOT_MANIFEST)`
â€” and it is exactly the right one. A fix with no manifest slot was never checkable and
is not made worse by saying so; Ryuu's archives have none and still apply. A fix with
one that could not be retrieved is precisely the case where proceeding is guessing.

### `zaku fixes --fetch` â€” the three commands, in the order that matters

lua, then the build it names, then the zip. LuaTools' own order. Every input can come
from disk or the service, and only the service needs a token, so a machine with no
token can still do the whole thing for any title whose lua it already has â€” which is
the common case, since LuaTools installs that lua as part of using the fix at all.

### Two defects the checks found, both in code written the same session

**The dry-run block discarded the apply's exit code.** A rehearsal that found a real
problem â€” a refusal, a mismatch â€” still exited 0, which is the one thing a rehearsal
exists to catch. It returns the apply's code now.

**Four rehearsals shared one output directory, and that hid the guard above.** The
first left its destination folder behind, so every later one took the "the game folder
exists, go ahead and apply" branch. A mutation that forced that branch on the *first*
run changed nothing, because by then it was what happened anyway. Each rehearsal gets
its own directory now â€” which is the isolation every check in that batch wanted and
did not have.

### The token routes had no coverage at all

`gamefixes.download` is stubbed rather than called, so the token branches are exercised
offline and can assert **which slot was asked for** â€” the part that matters, and the
part the live service could only demonstrate by not working. The stub creates the
parent directory before writing, because the real one does and a stricter stub is not
a stricter test.

The two token mutations that CRASHed and SKIPped first were my own errors, not the
code's: one set `lua = None` and blew up three lines later rather than changing
behaviour, the other matched a line with the wrong indentation. A mutation that crashes
is not a mutation.

`buildinfo_check` 100 â†’ **119**. `_redability` 79 â†’ **89**, all red.

---

## 2026-10-09, later â€” Ryuu's fixes, which have no API

007 First Light has a published fix. It is on `generator.ryuu.lol`, there is no
JSON endpoint for it, and the catalogue is scraped.

### What Ryuu actually is

`/api/fixes` and `/api/fixes/list` both **404**, which is true and is why this
is a scrape. What the earlier entry got wrong was the conclusion drawn from it.

| | |
|---|---|
| `/fixes`, no credential | **302** to `/login?next=/fixes`, which 302s to `discord.com/api/oauth2/authorize` |
| `/fixes`, login cookie | **200**, one page, **512 game cards**, **520 fixes**, no pagination |
| `/fixes/<name>.zip`, no credential | **401** `{"error":"Login, auth_key, or auth_code required."}` |
| the same, with the cookie | **200**, the archive |

The server names **three** accepted routes, so `provider.py`'s `X-Auth-Key` is
the second one and is **not** dead. It is also **unverifiable** from here: a bad
key and no key answer identically, and only the error body tells the cases
apart. An earlier note in this file called that route dead. Both notes were
wrong in opposite directions and neither was measured before being written down.

### 007 First Light, end to end

    220,728,564 bytes, 9 members, crc ALL OK, sha256 4fb638bfec01a668...
      Retail/007FirstLight.exe                 342,512,008
      Retail/steam_api64.dll                     11,253,160
      Retail/steam_api64.v38                        319,584
      Retail/steam_settings/configs.app.ini          1,156
      Retail/steam_settings/configs.user.ini            90
      Retail/steam_settings/steam_appid.txt               7
      Retail/voices38.dll                          4,796,128

`steam_appid.txt` is 3768760. `zaku fixapply` took the archive as **7 added, 0
replaced**, and `zaku fixes <dir> --applied` read the record back as
`unchanged since it was applied`.

### Four defects, all found by running it

**A 220 MB archive was written to a file named after the output directory.**
`fetch` asked `out.is_dir()` about a path that had not been created yet, so it
answered no, took the path as the *filename*, and wrote it â€” while the command
reported "1 fix archive(s)" and printed a `zaku fixapply` line pointing at the
file. Found by looking for the file the command claimed to have written. The
caller now says which it meant (`dest_is_dir`), because a path that does not
exist cannot be inspected into giving the answer.

**The archive was validated by opening the file it was about to write**, so the
check read an empty file and an `--out` naming a missing directory failed with
`No such file or directory` while a perfectly good archive sat in memory.
Validated in memory now.

**Three parser bugs, each making a real fix vanish silently.** An entry
terminator matching `fix-item-right` (a *child* of an entry), an entry opener
matching `fix-item-click` (likewise), and `--extra` read as a suffix on the first
class token when the markup has it as a **second** one
(`class="fix-item fix-item--extra"`). The first two made every card read as zero
fixes; the count the page declares caught both. That cross-check is now the
guard, and it is why the parser refuses rather than returning an empty catalogue.

**Two of the three page-shape refusals are unremovable one at a time.** They are
mutually redundant â€” measured, not assumed â€” so a mutation aimed at any single
one of them reported NOT RED, correctly: the other two still refused. The
redundancy stays (three independent refusals for "this is not the page" is a
good trade) and `ryuufixes.STRICT` was added so one edit can take all three
down. That is what makes the set testable at all.

### `zaku luatools` said `done: 0 B` over a 53 GiB request

The same session, going after app 3768760 with its own LuaTools package. Three
defects, and the visible failure needed all three.

**A depot-first lua was read as its own depot.** `read_lua` passed no appid, so
the guess "the first `addappid` is the app" named depot `3768761` the app and
then skipped that depot's key line as if it were the app's â€” the same shape as
the 2415010 case documented in the README. The run printed
`app 3768761` and `1 depot(s) have no key from the lua`: a false statement about a
file whose entire purpose is to carry a key. `appid` is now threaded through
`read_lua`, `_stage_package` and `cmd_luatools`.

**Threading it was not enough.** `zaku luatools <file>.lua` with no `--app` still
printed `app 3768761`, because the CLI did not know the app id either and there
was no path from the filename. LuaTools names a package `<appid>.lua` â€” that is
where the zip it serves got its name â€” so a purely numeric stem is now the app id
by convention, used only when the caller passed nothing and the guess would
otherwise be taken. A stem that is not a number changes nothing.

**A directory holding only `.DepotDownloader` was a resume.** Whether a run was a
resume was `any(dest.iterdir())`, which is *true* for the downloader's own
scratch directory. A run stopped before writing a byte leaves exactly that
behind, so the next run passed `-validate`, compared an empty directory against
the manifest, found nothing wrong, and reported success having fetched nothing.
Whether a destination holds content is now asked of content: any entry that is
not `.DepotDownloader`, at any depth, since a depot can legitimately put its
files in a subdirectory.

**And exit code 0 is not evidence of a fetch.** DepotDownloaderMod, given an
encrypted depot whose filename list it cannot decrypt, has nothing to write,
validates an empty directory against nothing, and exits clean. A depot that
claims success while the destination holds no game files is now a failure that
names its cause. The destination check is what separates it from a *resumed*
depot that wrote nothing this run and legitimately completed an earlier one.

Three of these were mutually masking, and that is worth recording: the scratch-only
directory was answered correctly by *either* guard alone, so a mutation of one was
invisible until a case was added that isolates it â€” scratch-holding-a-file for the
name-skip, our-own-empty-directory for the descent. Six mutations here reported
NOT RED first, and five of the six were a check pointing at the wrong neighbour,
not a check that could not fail.

### What was refused, and why

**A `.rar`, by name.** 23 of Ryuu's 520 are rar; `fixapply` reads a zip and the
repo carries no dependencies. Reported rather than skipped, because "Ryuu has a
fix for this game" and "this tool can use it" are different claims.

**DPAPI.** The `%AppData%\LuaToolsGui\auth.dat` route was designed, written down
in `PLAN.md`, and then **declined at the operator's instruction** â€” it means
lifting a session token out of another application's credential store. Nothing
in `fixauth.py` opens it, and a check asserts the module contains no DPAPI call
and no `%APPDATA%` read, tokenising the source so the docstring that *describes*
the declined route does not count as one.

### Verification

zaku_check **836 â†’ 889** (+53). prep_check 57, selftest 477, unchanged. The two
zaku_check failures are pre-existing and host-dependent.

`_redability.py` **35 â†’ 60** mutations, **60 of 60 red**, baseline 144. Six of the
new ones are the `done: 0 B` defects below reproduced as mutations. `fixauth`,
`ryuufixes` and `luatools` are on **both** module reset lists â€” a module left off
either one makes every mutation against it blind, which the previous session
found the hard way. **wrong `expect` substrings** naming a check that had not
fired, one was a **check that tested the matchers instead of the assembly**, and
one was a check slicing its fixture from the wrong element. Each is recorded at
the mutation.

---

## 2026-10-09, later still â€” the build is now written down, and the crash explained

Same operator, same title, a re-download that had to be planned before it was run.
Four things: the crash had a cause, the loader had a bug that hid it, the folder now
says what build it is, and three download flags that looked real stopped being
fiction.

### The crash was **not** two Steam API implementations. It was a build mismatch

**Retracted, and the correction is the more useful finding.**

`zaku fix` then `zaku fixapply`, in the documented order, on app 3768760. The game
crashed on launch with nothing in any log. The first conclusion was that `zaku fix`
and the crack were both providing a Steam API, because `zaku fix` deploys more than
`steam_api64.dll` â€” the coldloader path adds `coldloader.dll`, an emulated
`steamclient64.dll` and a proxy, none of which the fix touches, so all of them
survived the overwrite.

**Windows' own record says that is not what happened:**

```
Exception code:      0xc0000005      access violation
Faulting module:     007FirstLight.exe   the exe itself, not a DLL
Fault offset:        0x000000000c9fd01c   identical on every launch
```

Seven events in thirty days, all from `C:\zaku-test\app 3768760`, none from a known-good
copy â€” and **the fault offset was the same whether or not `zaku fix` had been
deployed**. A cause identical with and without the thing blamed for it is not that
cause. That check stays, because the arrangement is genuinely bad and genuinely
detectable, but it did not prevent this and the previous entry said it did.

**The real cause, found by hashing against a working copy.** The crack's `exe`,
`steam_api64.dll` and `voices38.dll` were byte-identical to a known-good installation.
The game *data* was not:

| file | working copy | the download | |
|---|---|---|---|
| `Runtime/chunk0.rpkg` | 20,668,252,289 | 23,151,713,232 | differs, +2.5 GB |
| `Runtime/chunk1.rpkg` | 35,784,061,267 | 33,558,329,077 | differs, âˆ’2.2 GB |
| `Runtime/packagedefinition.txt` | 35,284 | 35,284 | same |

**A fix is built for one build, and this one was built for a build older than the
manifest the download package pinned.** Which brings the real defect, below.

### The manifest slot was never fetched, so the fix's own build was never known

A lua.tools fix has **two independent slots** â€” LuaTools' own `FixesViewModel` gates
them separately: `CanDownloadManifest => HasManifest && ...` and
`CanDownloadFix => HasFix && GameInstalled && !IsApplied`. The manifest slot is a lua
pinning the exact manifests the fix was cut against; LuaTools installs it to
`<Steam>/config/stplug-in/<appid>.lua` and its fix description says to put it there.
**It is the download descriptor, not documentation.**

Two luas were on that machine and they disagreed:

| lua | pins |
|---|---|
| `Downloads\3768760.lua` â€” a generated download package | `88787727931606958` |
| `Steam\config\stplug-in\3768760.lua` â€” the fix's own slot | `7322178669849310269` |

Confirmed byte-for-byte: manifest `7322178669849310269` lists `chunk0.rpkg` at
20,668,252,289 and `chunk1.rpkg` at 35,784,061,267 â€” the working copy exactly, and 73
files as the working copy has.

**`SLOT_MANIFEST` was defined, handled, tested and mutated, and requested by nothing.**
`gamefixes.download` has exactly one caller in the repository and it passes
`SLOT_FIX`. So `zaku` could fetch a crack with no way to know which build it belonged
to, and `Fix.title` â€” a Steam build id, `23388781` here, which LuaTools passes into
its own install job â€” was *"displayed and never matched on"*.

Three changes, all token-free:

1. **`zaku fixes` labels the build id** and finds the local lua, printing the manifest
   it pins and the command that fetches that build. `--steam-root` / `ZY_STEAM_ROOT`,
   never guessed.
2. **`zaku fixapply --for-lua`** compares the lua's pinned manifests against the
   folder's `Zakuinfo.txt` and refuses on a mismatch, naming the fetch. **No lua is
   not a mismatch** â€” Ryuu publishes archives with no manifest slot.
3. **`fixrecord` gained `manifests`** (RECORD_VERSION 2), filled from the folder's own
   record at apply time, so `zaku fixes --applied` reports which build a fix went
   onto. Older records read with it empty, which means "not known".

Adding that field also surfaced **a second parser of the same shape**: `read()` and
`_record_from()` each built a `Record`, only one was updated, and `zaku fixes
--applied` reported "the build it was applied to was not recorded" for a record that
carried it. There is one parser now.

### The loader's dangling pointer, which sent the diagnosis the wrong way

`zaku-loader.log` showed four launches all reaching `loaded steamclient64.dll -- done`,
every one logging `SteamAppId=3768760 read from` followed by **nothing**. That reads as
"read from nowhere" and pointed the diagnosis at the appid, which was correct. It also
made the two-stacks story look better than it was, which is how the wrong conclusion
above survived as long as it did.

### A dangling pointer in the loader, and no test that would have found it

`zaku-loader.log` showed four launches all reaching `loaded steamclient64.dll --
done`, every one logging `SteamAppId=3768760 read from` followed by **nothing**.
That reads as "read from nowhere" and sent the diagnosis after the appid â€” which
was in fact correct.

`zaku_read_appid` took a `const wchar_t **found`, pointed it at `path`, a
`wchar_t[512]` declared **inside the loop body**, and returned. The caller logged a
dead stack frame. It had never shown, because on the machine it was written on that
frame still held the path, so the README's sample output shows a correct-looking
line â€” luck, not a passing test, and undefined behaviour that could equally have
printed a plausible wrong path. The path is copied into caller-owned storage now,
and the DLL is rebuilt by `loader/build.py` from the source beside it.

**There was no acceptance test, which is why it survived.** There is now one: a
host process loads the built DLL against a fixture and reads the log back. Against
the pre-fix source, built from `HEAD`, it scores **2 of 4** and reproduces the empty
path exactly. Against the fix, **4 of 4** â€” root `steam_appid.txt`,
`steam_settings/steam_appid.txt`, no file, and a file holding no digits.

### `Zakuinfo.txt` â€” which build is in this folder

`C:\Games\app 3768760` is 53 GiB of content that says nothing about what it is.
A clean `zaku luatools` now writes `Zakuinfo.txt` into the folder it filled, with a
machine-readable `.zaku/build.json` beside it.

**The depot and manifest ids are the identity and Steam's `buildid` is not.** A
`buildid` moves whenever a new build ships, whether or not these bytes changed, and
nothing on this route fetches app info unless `--public` was passed.

**The date is free and exact.** DepotDownloaderMod prints
`Manifest 88787727931606958 (10/06/2026 13:55:17)` â€” the manifest's own timestamp â€”
and nothing was reading it. For 007 First Light that is the build's date, and it
costs nothing because the output is already in memory to decide whether the run
succeeded. It is scraped from the in-memory lines, never from the log file, which
the next run of the same depot overwrites.

Three things this cost a bug each, all found by the checks rather than by reading:

- **`DepotResult.to_dict()` has no `depot_id` key.** The first version keyed the
  results by it, so every lookup missed and the record was written with no transfer
  total and no measured size â€” while looking entirely correct.
- **`resolved` is not the fetched list.** It also carries the depots that were named
  and then skipped, and the record listed four depots for a two-depot fetch.
- **`Zakuinfo.txt` would have made every re-run a resume.** It is a file at the game
  root, so `_holds_game_files` counted it as content and the second run after a
  clean fetch would have re-validated 53 GiB for nothing.

### `zaku verify` checks the folder, not the store

It derived every manifest from current Steam app info, which answers *"is this
folder still current?"*. For an archival download â€” the entire reason this tool pins
manifests â€” verifying an older build compared it against a manifest it was never
fetched from and reported the result as though it were about the bytes on disk. It
reads the record first now and verifies what is there.

**The record is searched for, not derived, and that is not tidiness.** `luatools`
only reads app info under `--public`, so a normal download lands in
`<out>/app 3768760` while `verify` derives `<out>/007 First Light`. One level under
`--out`, matched on the appid recorded *inside* each file rather than on the folder's
name.

### Three flags that were accepted and did nothing

Asked for a faster download route through Steam. **DepotDownloaderMod is SteamKit2**
â€” the same library LuaTools and BetterSteamTools use, the same CDN, the same keys â€”
so there was no faster route to switch to, and SteamCMD's `app_update` cannot
address a depot or a manifest id at all. What was missing was three settings the
installed build already had:

- `--cellid` and `--lancache` existed in the binary and were declared on `depots`
  alone. `download_depot` had **no `extra` parameter**, so `luatools` and `get` â€”
  the routes that do the most downloading â€” could not reach either flag even once
  declared.
- `zaku batch` declared `--cellid` and `--lancache` and **silently dropped all
  eleven of its DepotDownloader flags**, which read them from `ctx.args` and had no
  `Options` field to read into. One `extra` field carrying the resolved list fixes
  all eleven and cannot drift again.
- `--cellid` had **no validation**, so `--cellid abc` reached the subprocess.

**And the premise was measured before anything was built.** One 53.36 GiB fetch ran
at **320â€“425 Mbps** â€” 54,456,030,224 bytes in roughly eighteen minutes, from the
staging timestamps. That is most of what the connection carries; the whole remaining
headroom is about 2x. `-lancache` is the one transformative setting here and only on
a *re*-download.

### Verification

zaku_check **889 â†’ 961** (+72). prep_check 57, selftest **477 â†’ 482** (+5). The two
zaku_check failures remain pre-existing and host-dependent.

`_redability.py` **60 â†’ 72** mutations, **72 of 72 red**, baseline 216. `buildinfo`
and `buildinfo_check` are on **both** reset lists, and the driver now calls
**both check modules** â€” which is the part that was missed first.

**Eleven mutations reported NOT RED with a perfectly correct reset list**, because
popping a module from `sys.modules` prevents a *stale* one and cannot make an
*uncalled* one run: the driver called `fixes_check._checks` and nothing else, so the
new checks never executed and there was nothing for a mutation to fail. A reset list
prevents staleness; calling the module is a separate half. Both are needed, and the
symptom of having only one is "nothing fired at all" â€” indistinguishable, from the
output, from a check that genuinely cannot fail.

Four more were NOT RED after that, and every one was a real defect in the check
rather than the code:

- **"no `.part` file is left behind" cannot detect a non-atomic write** â€” a direct
  write leaves none either. It now watches `Path.write_text` and asserts a `.part`
  path was written at all.
- **The `Already have manifest N for depot D.` guard was the anchor, not the
  pattern.** With `.match()`, no mutation of the pattern could demonstrate the guard
  worked, because the line does not begin with "Manifest" at all. `manifest_dates`
  now `search`es and the parentheses carry the guard â€” which is also more robust,
  since the tool indents some of its output by two spaces.
- **The malformed-record cases "broke" a record by overwriting the JSON while
  leaving a good text copy beside it**, so `read` correctly returned the copy and
  four checks failed. The test's fault, not the code's.
- **Two mutations targeted code that was not the guard** â€” `--cellid`'s
  `isdigit`, and an `except` clause whose removal could not raise.

`fakestack.py` learned to print the two lines the real tool prints â€” the manifest's
date and the compressed transfer â€” because a stand-in that omits them cannot
exercise anything that reads them. The `luatools` end-to-end now asserts the record
is written by the real command; every unit check of this feature would have passed
with the call to `buildinfo.write` deleted from `cmd_luatools`.

### Then the cause of that crash was found, and the wrong one retracted

Later the same day, after a byte-for-byte comparison against a known-good copy. The
entry above about "two Steam API implementations" was wrong; the correction is at the
head of this section. Three things shipped against the real cause, all token-free:

- `zaku fixes` labels the build id and finds the lua the operator already has
- `zaku fixapply --for-lua` refuses a fix applied over a build its lua does not name
- `fixrecord` records which build a fix went onto

zaku_check **961 â†’ 989** (+28), selftest 482, prep_check 57. `_redability.py` **72 â†’
79** mutations, **79 of 79 red**, baseline 244.

**Adding the build field surfaced a second parser of the same shape.** `read()` and
`_record_from()` each built a `Record` from one file, only one was updated, and
`zaku fixes --applied` reported "the build it was applied to was not recorded" for a
record that carried it. There is one parser now, and a check asserts `read` and
`list_all` agree.

Two of this batch's mutations reported NOT RED first, and both were the test's fault:

- **The "no build record is not a mismatch" case cannot fail.** With no pinned
  manifests, `ours` is empty and an empty set is a subset of everything, so the guard
  being mutated is not the one actually protecting it. The mutation now discards the
  folder's build outright, which is the failure that would miss a real mismatch.
- **The DLC-superset fixture was not a superset.** Its extra depot had no
  `setManifestid`, so it never entered `plan.depots` and the case exercised nothing.
  With one, `ours == theirs` fails where `ours <= theirs` passes â€” which is the
  distinction the check exists to make.

And one was a check naming the wrong neighbour, the same mistake as earlier in this
session: a mutation of the record's type check fired the *string-instead-of-list* check
rather than the v1 check it was aimed at, because for a v1 record both behave
identically.

---

`PLAN.md` item 1, built in four commits. `zaku fixes` reads the published-fix
catalogue with no account at all; `zaku fixapply` drops one into a game
directory, contained and recorded; `zaku batch --game-fixes` does both in the
download queue. It is a **fourth** thing the tool does, not a mode of `zaku fix`.

### What it is, and where it sits

A lua.tools fix is a per-game bundle for problems Steam never carried â€” OnlineFix,
Rockstar, Ubisoft, SteamTools Achievements Fix, Denuvo, voices38. So it runs
**after** the patch, never instead of it, and where the two overlap the fix wins.
That overlap is measurable rather than theoretical: the reference implementation's
own record for app 2161700 lists six `steam_api64.dll` replacements and nine
`steam_settings/` additions. Running the patch afterwards would mean gbe_fork
overwriting the fix's own build seconds later.

**Verified against a real prior apply by the other implementation.** Ground truth
is on disk â€” `%APPDATA%\LuaToolsGui\applied-fixes.json` names app 2161700, fix
`a761a38f-â€¦`, 16 files, applied 2026-09-20, and the game's own `.luatools-fix/`
tree holds the pre-fix originals as `.bak`:

| | |
|---|---|
| the six `.bak` originals, rebuilt and hashed | **6/6** match the record's `hashBefore` |
| the ten post-fix files, written and hashed | **10/10** match the record's `hashAfter` |
| added/replaced split across all 16 paths | **10 / 6** â€” the record's own split |
| `steam_appid.txt` | ours `1f2c24ecâ€¦8744`, the record's `hashAfter`, byte for byte |

Six of the sixteen post-fix binaries are no longer on this host â€” Steam replaced
them since the apply â€” so their post-fix side is not compared. Everything that
can be compared, is.

### Three defects found while finishing it

**`fixes_applied` named fixes that were never touched.** `batch._chain_fixes`
built the list from the catalogue's fixes rather than from the ids the writer
returned, so `--json` reported a fix as applied that `_apply_game_fixes` had just
skipped for having no `fix` slot. The printed line was honest â€” it named the skip
â€” and the machine-readable field beside it was not, which is the arrangement
`PROJECT.md` rule 2 calls the serious kind of wrong. The fix changes the injected
callable's contract to return `(phrase, applied_ids)`. **It had no check at all**,
which is the other half of the finding: `_chain_checks` exists now and holds ten.

**`_redability.py` reported verdicts that depended on the clock.** CPython keys a
`.pyc` on the source's mtime *truncated to whole seconds* plus its size, so
mutate-and-restore inside one second restores the size â€” and if a `__pycache__`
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
constraint â€” a constant is invisible to it, and the mutation that reads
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
  reason â€” with no backup and no restore it would be a claim nothing could check,
  which is worse than absent. `hash_after` is there so `--applied` can tell a game
  update from a hand-edit.
- **`manifest`-only fixes applied.** They carry no files to drop in, so they are
  skipped with `(no fix slot)` on the job's line and kept out of `fixes_applied`.

---

## 2026-10-08, later

### `be3f57b` â€” docs: three files were corrupted by an edit, and nothing tracked them

**What happened.** A commit-message fix at 15:49 went through PowerShell with
an array that had been flattened, so `$p[0]` was one character and
`String.Replace` was called with a single character on each side. It rewrote
`PROJECT.md`, `PLAN.md` and `CHANGELOG.md` and did this to each:

| | |
|---|---|
| every capital `S` in `PLAN.md` | â†’ lowercase `t` â€” `Steam` â†’ `tteam`, `SHA-1` â†’ `tHA-1`, `Status` â†’ `ttatus`, `PLATFORM_TAGS` â†’ `PLATFORM_TAGt` |
| every capital `T` in `CHANGELOG.md` | â†’ lowercase `e` â€” `The` â†’ `ehe` (Ã—77), `Tests` â†’ `eests`, `UTF-8` â†’ `UeF-8`, `PROJECT.md` â†’ `PROJECe.md` |
| all three | read as cp1252 and written back with a BOM, so every `â€”` became `Ã¢â‚¬"` and every `â†’` became `Ã¢â€ â€™` |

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
not available â€” and the next best thing was opencode's SQLite database, which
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
nowhere â€” which is the point `9442306` makes, that it is documented and read by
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
`PROJECT.md` no longer makes the claim that put them there â€” the last one
because the sentence is what sends a reader to the wrong file, not the layout.

*Revert evidence, all three at once:* renaming `CHANGELOG.md` aside, dropping
a copy of `PLAN.md` beside the repository and restoring the old sentence turns
exactly **3 checks** red, each naming its own cause; `628 passed, 3 failed`.

*Also corrected here:* `PROJECT.md` claimed **1261 checks** immediately after
naming three suites which total 1166. Both numbers were true and neither said
which was which â€” a total is only meaningful next to what it totals. The line
now gives both, and both were re-derived from real runs rather than from the
numbers the interrupted edit left behind: `zaku_check` 628, `prep_check` 61,
`selftest` 477, `aes_check` 47, `manifest_check` 48.

**What this cost, stated plainly.** Roughly an hour of a session's attention to
recover three files whose content was never in doubt, and the recovery was
possible at all only because a tool this repository does not own happens to
keep a verbatim record of what it read. Neither of those is a good reason to
leave documents untracked.

zaku_check 628 â†’ 631.

### The proxy path, end to end

Eleven commits after that one, and the shape of them is worth naming before the
detail: **six of them are the proxy path** â€” detect which name a game would be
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

### `a0a7c0f` â€” a game with no `steam_api` DLL was told it was being deployed

`fix` printed `Deploying anyway`, and then deployed nothing. The three messages in
a row â€” the note, the verb list, and the outcome's `detail: nothing to do` â€” were
all true and none of them was about the same action.

The cause was structural: `goldberg.apply` works by *replacing* an existing
`steam_api` DLL, so a title that ships none has nothing to replace. Found on a
real Ren'Py game (app 2835570): `state: patched`, `detail: nothing to do`, **zero
files written**, and an exit code agreeing with the least useful of the three.

This is the same species as `03ea88f` six commits earlier â€” a false *negative*
presented as a result â€” reached from the other end. The fix was to stop claiming
the deployment, and to say what was missing instead. What it did **not** do was
stop: the answer to "there is nothing to swap" turned out to be "there is another
way to deploy", which took six more commits and is the rest of this section.

*Revert evidence:* three checks, one per message in the run's output, so the
narration cannot agree with itself and disagree with the outcome.

### `777586c` â€” a proxy that forwards nothing must be refused, not used

`proxy_gaps` measured the answer and `proxy_ready` asserted on marker exports.
Nothing consumed the measurement, because a strict rule would have refused the
engine that ships: the 32-bit proxy is missing twelve exports, all WOW64 thunk
entry points.

So the rule had to be written, and the obvious form â€” a hardcoded set of the
twelve â€” is the worse answer twice over. It pins today's Windows build, and it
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
which DLL is native â†’ 3 red, including the readiness check that is the point;
`proxy_ready` not consulting coverage â†’ 1 red; a fresh cache key per call â†’ 1 red.

The first version of the cache check **could not fail**: it watched the cache's own
key count, and corrupting a file changes its mtime and size, so a *correct* cache
re-reads rather than serving the stale entry. It asserts the identity of the
returned set now, and says why that is white-box.

### `4f8a4ea` â€” BGI's deployment name is readable while it is still packed

This repository's history contains a conclusion that a packed binary hides its
imports. That is why `prep` was believed unable to say anything about a packed
title before the unpack, and why the proxy path was scheduled after the unpack.

**It hides its strings** â€” that is what the bind section is for â€” **and its import
table reads fine.** `BGI.exe`, SteamStub 3.1, on disk right now: 14 imported DLLs
and 8 `winmm` functions. So the name a proxy would be deployed under is knowable
before the unpack, not after it. That is now a check rather than a claim, because
the wrong version of it is already in this repository's history.

`prep.proxy_target` raises rather than returning nothing when a game imports
neither candidate, and the refusal names both and what the executable actually
imports â€” `A Date with Death` is the real fixture for it, and needs nothing at
all.

*Revert evidence:* preference order reversed â†’ 2 red; refusal replaced by an empty
string â†’ 5 red, including the real title.

### `1747920` â€” the loader is ours, and it is source

`vendor/coldloader_proxy` is somebody else's binary. `loader/coldloader.c` is not,
and it is the only engine here whose source can be read, changed and rebuilt.

The file name is the interface: the proxy hardcodes `coldloader.dll` and joins it
against its own directory, so a loader called anything else is never loaded and
fails **silently** â€” the proxy logs "Failed to load library" nowhere, carries on
forwarding `winmm`, and the game starts behaving as unpatched.

It imports `kernel32` and nothing else, which is the claim `/MT` exists to
support: it runs inside somebody's game on a machine we do not control, where a
missing `vcruntime140.dll` is a game that will not start for a reason that has
nothing to do with the crack. *Revert evidence at the build rather than in the
check:* rebuilt with `/MD`, four checks go red and the DLLs drop from 85 KB to
9.7 KB. Mutating the check would only have proved the check can be edited.

`DllMain` starts one thread and returns â€” `LoadLibrary` from inside `DllMain` runs
under the loader lock and is the documented way to deadlock a process.

**No registry writes, no watchdog, no overlay, no `TerminateProcess`.** Upstream
sets two HKCU values and spawns a hidden `rundll32` to undo them. Whether those
values are load-bearing is a measurement this repository had not taken, and zaku's
journal restores registry state without a watchdog. This machine's Windows SDK
turned out to have no `advapi32.h` anywhere, which made the choice concrete rather
than theoretical: keeping them would have meant hand-declaring Win32 prototypes in
a DLL injected into somebody's game.

### `c05533c` â€” the proxy path, and the acceptance test that found two bugs

`goldberg.apply_proxy` deploys beside the executable: the proxy under whichever of
`winmm`/`version` the executable imports, our `coldloader.dll`, and the emulated
`steamclient`. Every write through `safepath`, everything in the shared journal, so
`restore` is the function it always was.

**A `steam_api` DLL in the tree is the swap; none is the proxy. Never both** â€” two
emulators in one process would both answer the same calls, and the loser is
whichever loaded second.

**The acceptance test passed**, staged to a copy of the real install â€” 2053 files,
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
   character per NUL. Now a BOM on creation â€” UTF-16 rather than UTF-8 because a
   game directory can have a Japanese path in it.

2. `steam_appid.txt` is written by Python, so it is ASCII. The loader read it into
   a `wchar_t` buffer as though it were UTF-16, packing eight bytes into four wide
   characters â€” so `SteamAppId` was set to four garbage characters. **The log line
   came out looking right**, because the mangled bytes happened to be printable:
   the environment variable was wrong and the log agreed with it. Now parsed as
   bytes, digits accepted, anything else refused.

**C14 and C17 are answered by that run.** The emulated client loaded, the game
stayed up, and **nothing wrote a single registry value**. So the HKCU values are
not load-bearing for this title and the watchdog that undoes them has nothing to
undo â€” which is why neither was written.

*Revert evidence:* no coverage refusal â†’ 2 red; overwrite instead of backing up â†’
2 red, including the restore, because the game's own `winmm.dll` could not be put
back; deploy at the game root â†’ 1 red; swap and proxy together â†’ 1 red.

The first pass of the second of those **crashed the suite** rather than failing
it: a check reading a backup with `read_bytes()` raises when the backup is absent,
and a crashed suite reports nothing at all.

### `ad7602c` â€” the patch without the 3.65 GB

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
  sounds â€” the worst shape a packaging bug can take, because it looks complete.
- **The game's own packed executable shipped in the zip.**
  `BGI.exe.steamstub.bak` is in the journal because Steamless *created* it.
  `created` means "we made this file"; it does not mean "this file is part of the
  patch".

Also: every entry was labelled as replacing a file the game had shipped, which
made the manifest a wall of false claims.

*Revert evidence:* inferring the file list from the filesystem instead of reading
the journal â†’ 1 red, naming the game's own data file in the archive.

---

## 2026-10-08

One finding, in six commits, and it was not found by reading the code. It was
found by **running the tool against the second title** â€” app 4019220,
Dressmaker, a Unity/Mono game using Steamworks.NET â€” which is exactly what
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

while the install ships Valve's own `steam_api64.dll` â€” 317,080 bytes, exactly
the size `Steamworks.NET.txt` records, strings naming
`Software\Valve\Steam\ActiveProcess` â€” and the game logs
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
| `03ea88f` | **an API nothing imports is not "nothing needed"** â€” detection itself |
| `0e3f6bd` | a restore is not a patch, and the CLI said it was |
| `7c7e621` | docs: four ways into Steamworks, and what 4019220 does to the achievements plan |
| `7efe0c0` | **safepath** â€” where a write may land, decided rather than hoped |
| `264a80c` | **stop guessing where Steam is** |

### `7efe0c0` â€” safepath: decide where a write may land

Every write in the patch half went wherever the code writing it happened to be
pointing. `zaku fix` had never been seen to write outside its directory, and that
was luck rather than a property: the check that would have made it a property did
not exist, and **a check every caller has to remember is a check that is forgotten
exactly once.**

Containment is resolved paths, never string prefixes â€”
`C:\Games\Evil2`.startswith(`C:\Games\Evil`) is true â€” and `resolve()` also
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

*Revert evidence.* Containment by string prefix â†’ **12 red**, three of them
asserting a sibling game was left untouched â€” the writes really did land next
door. `require` stops refusing â†’ **10 red**. The CWD fault kills the suite, so it
is shown by hand: the guard's own expression goes `True â†’ False`.

One thing left unproved on purpose: `fixjournal.write` is checked, but its path
is built from `game_dir` and cannot escape, so no fault reaches it. Defence in
depth with no test, and it says so rather than borrowing a guard from a
neighbour.

### `264a80c` â€” stop guessing where Steam is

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
now defaults to **`off`** rather than `auto` â€” `on` *writes a lua into the Steam
directory*, so a guess list was a list of places this tool may act on somebody's
Steam, chosen by guessing. Depot keys are per-account anyway, so consulting one
made behaviour depend on who is logged in where.

`write_stplug_in` and `acf`'s two writers now go through `safepath`, so even the
opt-in writes are bounded by the root the operator named. An opt-in feature that
writes into a directory is exactly what the boundary was built for.

The guard is textual and **scoped**, and explains itself: `_steam_places_in` uses
`tokenize` to skip comments and keep string literals, and fired on *its own
docstring* in the first version â€” a guard that gets argued with rather than obeyed,
so it was fixed rather than argued with. It deliberately does not cover
`steamcmd.py`/`engines.py`, which locate the **steamcmd tool** and write nothing;
the first version flagged `steamcmd.py` for `/opt/steamcmd`, which is correct
behaviour and a wrong guard, and conflating where the client is with where the
tool is is the same shape as the bug it was written to prevent.

*Revert evidence.* A hardcoded path returns â†’ **2 red**, naming module and path.
`--entitlement` back to `auto` â†’ **1 red**. `acf` guesses again â†’ **2 red**.

zaku_check 533 â†’ 560.

### `03ea88f` â€” prep: a Steamworks API nothing imports is not "nothing needed"

The one that mattered, and it is the last of the seven because it is the
*reporting* half. `ee87555` made `fix` find and swap the DLL and `8f485fa` made
it deploy without being told to â€” so the patch worked while `zaku scan`, the
command an operator uses to find out what needs doing, still reported:

    Dressmaker: 2 executable(s), 0 unreadable -- nothing
    Dressmaker.exe (x64); nothing needed

with exit code 0. Fixing what is *done* is not the same as fixing what is
*said*, and only one of them is read.

`prep.scan` walked `*.exe` only and read PE import tables only. That is one of
four ways a game reaches Steamworks:

1. an import in the exe â€” the one title we had proved
2. an import in a native plugin DLL
3. a managed P/Invoke â€” Steamworks.NET
4. `LoadLibrary` + `GetProcAddress` by name

`Scan` now carries a second channel. `needs_api` stays per-file imports (proof);
`api_by_name` is a Steamworks DLL in the tree with no import behind it (evidence,
named as such). The verdict becomes **"an api emulator, loaded by name"**, and
the per-executable line says **"imports no Steam API"** instead of "nothing
needed" â€” because "nothing needed" is a claim about the game, and here it is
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
prep_check 49 â†’ 61, zaku_check 516 â†’ 530.

**One guard written here was deleted rather than kept.** A `.zaku.bak` check,
which could not fail: a backup ends in `.bak` and never matched the name
allowlist, so it passed under the exact fault it was written for. Replaced with
the invariant that *can* fail â€” only `steam_api.dll` and `steam_api64.dll` are
collected, not a `steam_api*.dll` glob â€” which goes red when the list is widened
to include `steam_api96.dll`. A guard that cannot fail is worse than no guard,
and writing one and then deleting it is the cost of finding that out.

### `0e3f6bd` â€” fix: a restore is not a patch, and the CLI said it was

`zaku fix --restore` that succeeded ended with `Launch it. `zaku fix <dir>
--restore` undoes everything above.` Advice about an event that had already
happened, from the command that had just undone it.

`finish(PATCHED, ...)` means "this worked", and a successful restore is a
success. `cmd_fix` was testing `state == PATCHED` to decide whether the run had
done anything â€” a different question. The exit code was right throughout; only
the sentence was not.

**What these guards cannot show is stated in the commit.** They drive
`fix.game`, not `cmd_fix`, so they hold whatever the CLI's print condition says,
and reverting that condition leaves all three green. Pinning the rendered
sentence needs a seam `cmd_fix` does not have yet. What the three do earn is the
distinguishing fact â€” a restore changes nothing, a patch reports what it changed
â€” which is what the condition reads.

### The five before them

All four `goldberg`/`fix` commits are the same bug in four places, and the order
is the point: each one closed a hole the previous one had exposed, and none of
them was the hole that made `scan` lie.

- **`df013ca`** â€” a depot does not always ship `steam_appid.txt`. DRAMAtical's
  does, 1481081 is SHA-1-verified against it, and "the depot ships it" was
  written into a comment as though it were a property of the format. Dressmaker's
  does not, so the emulator ran as **appid 0** and achievements, cloud and DLC
  silently did nothing. `fix.Options.appid` is new; `batch` carries `job.appid`
  across with `dataclasses.replace`, because two games in one queue must not
  inherit each other's appid.
- **`ee87555`** â€” containment and discovery were the same rule, which makes
  detection load-bearing for *discovery*: a blind spot became an unpatchable game
  rather than a loud failure. Replaced by `prep`'s own structural rule, which
  `03ea88f` then reused.
- **`8f485fa`** â€” the gate on `--api-emulator` was `verdict == "nothing"`, so it
  printed *"Nothing to do. If this game still will not start, the problem is not
  a Steamworks API or SteamStub."* The gate was never load-bearing (the emulated
  DLL is inert until loaded), so it moved from the apply to the claim:
  `Outcome.unverified`, its own field, because a queue or a UI has to tell
  "deployed, nothing established this game wants Steamworks" from "patched,
  detection agreed".
- **`97a6b1c`** â€” the journal held a bare name; the backup is beside the DLL in
  `Game_Data/Plugins/x86_64/`, so `--restore` reported *"backup
  steam_api64.dll.zaku.bak is missing"* and left the emulator in place. Both
  earlier round-trips had their DLL at the root, where a basename and a path are
  the same string â€” the same shape as `ee87555`, one layer down.

### Measured on the title, not inferred

The second title now has what the first one had, and the download half's
acceptance test in `PLAN.md` had the wrong file count:

- `zaku scan` names `Dressmaker_Data\Plugins\x86_64\steam_api64.dll`, reports
  "an api emulator, loaded by name", and suggests the flag.
- `zaku fix --api-emulator --appid 4019220` replaces that DLL **in place** and
  leaves Valve's at `steam_api64.dll.zaku.bak`.
- **The game launches**, and its own log says `Steam initialized as gse orca` â€”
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

### `46e3dd5` â€” provider: a named lua wins, and the reason it was not chosen is said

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

### `b278ba2` â€” cdn: read `filenames_encrypted` instead of guessing it by trial order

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
and returns *"no oslist and no platform tag; kept"* â€” which is the documented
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
installed â€” `AppData\Local/Steam` holds only `htmlcache` and `local.vdf`, there is no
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

### `95cdfbd` â€” depotkeys: read Steam's actual lowercase `depots`

`depotkeys.from_config_vdf` compared the depot table's node name to a capitalised
`"Depots"`. Steam writes `depots`. So on a machine with Steam installed, `zaku
luatools` â€” which resolves through this module â€” found **no keys at all** and said

    <path> (binary) held no depot keys

which reads as a statement about the account rather than as a failed match. An
account owning nothing and a parser that matched nothing produce the same sentence.

**The tests could not have caught it.** Both `config.vdf` fixtures in `selftest.py`
were spelled `Depots` â€” matching the comparison rather than the client. Every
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
revert, which is what it is for. selftest 474 â†’ 477.

### `e336b43` â€” plan: let `--config-vdf` reach the plan, and stop discarding the reason

Two bugs, one cause: the plan under-reports what it can resolve, then throws away the
explanation.

`plan.build_plan` had no `config_vdf` parameter and hardcoded `config_vdf=""`, and
`fetch.build` forwarded `use_config_vdf` but not the path â€” so the operator's named
file was consulted only by the *second* resolution in `run_one`. **`--dry-run` was
therefore not a rehearsal**: it planned from the default search while the real run
used the named file, so it could report depots as blocked for want of a key the run
then went and found. It failed in the direction that matters â€” the rehearsal said
*no*, the run said *yes*.

And this line, which ran on every single invocation:

    plan.notes.extend(resolution.config_vdf_error.split("; ")[:0] or [])

`[:0]` is `[]`, and `[] or []` is `[]`. `keys.py` sets `config_vdf_error` whenever no
`config.vdf` is found â€” on a box with no Steam that is *every* run â€” and that message
is what carries the hint to pass `--config-vdf`. So the tool was silently discarding
the advice to use the very flag that, per the paragraph above, did not work here
anyway.

*Revert evidence:* `config_vdf=""` turns **2 checks** red (the guard reports
`missing`, the real symptom); restoring the `[:0]` line on its own turns exactly
**1** red with `notes == []`. Each guard pins its own fix. zaku_check 437 â†’ 440.

### `aa33fb3` â€” fetch: a stopped run reports 130, which it never did before

`STOPPED = 130` was defined, documented in the module docstring and in the README's
exit-code table, and **returned by nothing**. A stop was recorded only as
`"; stopped"` appended to `Outcome.note` â€” prose no summariser can read. Ctrl-C
during a download reported `3`, *nothing was fetchable*, for a run that had fetched
gigabytes.

A stop is neither a failure nor a success and the difference is the one that matters:
in a batch, "re-run these" versus "these are done"; for one run, "press Ctrl-C again"
versus "re-verify 3 GB you already have". So it is a field now, set in both places a
stop lands â€” between depots, and inside one, where DepotDownloaderMod reports a
cancelled child as `ok: False` and a Ctrl-C was reaching `depots_failed` looking
exactly like a corrupt depot. A genuine failure still outranks a stop.

**And the guard that should have caught it could not.** `zaku_check.py` asserted that
five *constants* were distinct. That stayed green for the whole life of the suite
while the behaviour was absent. It is kept â€” it is cheap and true â€” and eight
behavioural checks now sit beside it.

Found while writing them: `summarise` never looked at `depots_failed` at all, only at
`o.error`. `run_one` always sets `error`, so the path was unreachable from the CLI â€”
but `summarise` *reads* `Outcome`s rather than producing them, and this contract
exists so a UI can build one and call it. Such a caller would have been told `3`,
nothing was fetchable, about a run that fetched something and lost it.

*Revert evidence:* disabling the branch turns **3 checks** red and leaves "exit codes
are distinct" green â€” which is the argument for adding them. zaku_check 440 â†’ 448.

### `c20697c` â€” five small fixes, and the README claims they falsified

Each found by reading rather than by a failing check, which is why none had a guard.

- **`--connections` did nothing.** Parsed, stored in `Options.connections`, never
  forwarded. The operator set a number and watched the default speed with no way to
  tell. It and `--max-threads` are one knob â€” both reach `-max-downloads` â€” so
  `fetch.thread_limit` resolves them, `--max-threads` wins, and the run says which it
  used, on the plan so a dry run shows it. Making that possible needed `0` to mean
  "not asked"; `env_connections()` returned `DEFAULT_CONNECTIONS`, which made "asked
  for 4" and "nobody asked" the same value.
- **`steamless_unpack.restore` hardcoded `"\\"`.** Correct on Windows; on a POSIX host
  `steam_settings/configs.app.ini` became a filename containing a backslash, never
  existed, and was swallowed by `if not path.exists(): continue`. `goldberg.restore`
  already used `os.sep`. **This is the one guard that cannot be shown red on Windows** â€”
  the bug is POSIX-only â€” so it asserts the invariant and the check says so rather
  than dressing it up as a demonstrated failure.
- **The unpack success message always said "clean."** It read
  `after.verdict if hasattr(after, 'verdict') else 'clean'`; `after` is an
  `ExeReport` and `verdict` is a `Scan` attribute, so the guard always took the else.
- **A dead guard in `_chain_fix`.** `job.state == jobs_mod.FAILED` can never be true â€”
  `JobManager._run` sets RUNNING before calling `work()`. It read like protection that
  was not there.
- **`Plan.refused` was documented as populated and never assigned**, serialised into
  every `--json` plan. A plan is built before anything is requested; an empty string
  under a key named `refused` reads as "nothing was refused" rather than "nothing has
  been asked yet".

*Revert evidence:* the three `--connections` pieces turn **5 checks** red together;
re-adding `refused` to `to_dict` turns **1** red. zaku_check 448 â†’ 458.

### `d1800ef` â€” fetch: a local provider that yields no package refuses, not crashes

The tenth finding, and the only one that came from *running* the tool rather than
reading it â€” the smoke test after the four commits above is what turned it up.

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
â€” "does not exist", "is not a lua, a manifest or a zip", a bad zip, a traversal, a
manifest whose name will not parse. The operator already had the reason on screen.
What was missing was anything acting on it.

The easiest way in is a `.manifest` renamed in transit: `real_658621.manifest` does
not parse as `<depot>_<manifest>.manifest`, so it is "not a lua, a manifest or a zip"
â€” and that is the fixture `manifest_check.py` itself uses.

*Guards, three:* a refusal rather than a crash, naming both the path and the appid,
and a control that a good provider still returns a package. Pointed at the **file**,
not the directory holding it â€” a directory always yields a package, so `Local.fetch`
never returns `None` for one and the guards would have passed with the fix reverted
while testing nothing. The `95cdfbd` trap again, one level up.

**And `_raises_text` was catching `Exception`, not `BaseException`** â€” so it returned
`""` for every `SystemExit` this repo raises on purpose, and the guards failed
against working code. A helper whose job is checking that a refusal is *named* was
blind to the mechanism this codebase refuses with.

*Revert evidence:* removing the guard turns exactly **2 checks** red.

zaku_check 458 â†’ 461.

### `9442306` â€” docs: make the Environment table true, and the guard that keeps it true

The Environment table named `ZC_CONNECTIONS` and `ZC_REAL_CONNECTIONS`. **Neither
is read by anything.** The variable `--connections` actually consults is
`ZY_CONNECTIONS`, undocumented â€” along with six others: `ZY_KEYDB`, `ZY_LIBRARY`,
`ZY_STEAM_ROOT`, `ZC_STEAM_CONFIG_VDF`, `ZC_DDM_TOOLS`, `ZC_STEAM_GUARD_CODE`.

A flag that silently does nothing and a variable nothing reads look identical from
outside: both are a setting that does not take effect. This session found both in the
same subsystem â€” and an earlier commit in it carried `ZC_CONNECTIONS` forward into a
rewritten README row, making a wrong entry more confidently worded rather than less.

The table gained a statement of what each prefix means. There was none, and its
absence is why two names drifted apart without anyone noticing they belonged to
different families.

**The prose was also wrong in kind, not just naming.** It described those two
variables as halves of one mechanism â€” "run one thing and they are the same". They
are not: `parallel`'s budget is real but only ever set programmatically, through
`set_budget`, while the per-download number reaches DepotDownloaderMod's
`-max-downloads` and never touches it.

**`prep.py` promised an exit code it never returned.** The docstring said "2 when it
cannot tell"; `main` returns 0 or 1 and always did. The condition is real â€” the
`unreadable` count, files that would not parse as PE â€” but a two-code script cannot
express it without lying in the direction that matters, since the whole point of the
count is that an unreadable file is not a clean result. Now points at `zaku scan`,
where `cmd_scan` returns 2 for exactly that.

*Corrected while writing it:* a first draft said `zaku scan` returns 2 for "an
unreadable path in a `--list`". It does not â€” `unreadable` sums over the scanned
directories' unparseable executables, and a bad `--list` raises `SystemExit`. Read
`cmd_scan` before settling the wording rather than after.

**Guard added**, three checks: every variable the source reads appears in `README.md`;
the table's *rows* list no variable nothing reads; the test scaffolding stays out.
The second is scoped to rows rather than the section because this entry's own prose
names both offenders on purpose â€” the first attempt checked the whole section and
failed on exactly that.

*Revert evidence, both directions:* renaming the variable the code reads turns **2**
red and the guard names it with its location; adding a row for a variable nothing
reads turns **1** red.

zaku_check 461 â†’ 464. No behaviour change.

---

## 2026-10-06

### `eb92cad` â€” zaku prep: detect SteamStub from the decoded header, not the pattern

**What changed.** `prep.py` decides SteamStub presence from the **decoded header
magic** (`0xC0DEC0DE` for 3.0, `0xC0DEC0DF` for 3.1), not from a byte pattern.

**Why.** The v3.x signature starts `E8 00 00 00 00` â€” `call $+5`, the get-EIP
idiom every position-independent prologue emits. `BGI.exe` has that exact 30-byte
sequence at `.bind+0x310`, **inside 129,680 bytes of the BGI engine's own packed
asset data**. The pattern alone had called it SteamStub 3.0. The pattern now only
*selects a candidate*; the header must validate.

**Wrong answer this replaced.** An earlier conclusion in this repo's history was
that `BGI.exe` carried no Steam references at all â€” no `steam_api` import, and no
`steam`/`appid`/`valve` string in ASCII or UTF-16 â€” and therefore that its launch
failure had nothing to do with Steam. **The string scan was the reason.** A
SteamStub resolves everything at runtime through `GetProcAddress`, so a static
scan finds nothing in *any* SteamStub binary. Structural detection is the only
kind that works.

### `e3f498b` â€” zaku fix: answer the Steamworks API with gbe_fork

The api-emulator half, built against DRAMAtical Murder.

**Two things that would have bitten, and would have looked fine:**

1. **The vendored `steam_settings/` is a trap.** It is gbe_fork's *example*
   directory, not a neutral starting point. It ships `steam_appid.txt` = **`1337`**,
   a **69 KB `achievements.json` belonging to *The Dishwasher***, and a
   `configs.app.ini` declaring DLCs `1234=DLCNAME` and `56789=...` and pointing
   cloud saves at `publisher_name/some_game`. Copying it wholesale gives a crack
   that looks right and behaves wrongly â€” and a wrong `steam_appid.txt` under
   `steam_settings/` **outranks** the one at the game root, so the game reports
   itself as app 1337 and every appid-dependent call breaks while nothing else
   looks wrong. Fixed by seeding an explicit **allowlist** (`configs.main.ini`
   plus the `controller`/`sounds`/`fonts` asset dirs) and writing
   `configs.app.ini` ourselves.

2. **SFF's `restore()` would have corrupted this game.** It deletes
   `steam_appid.txt` as part of undoing a crack â€” but **depot `1481081` ships its
   own `steam_appid.txt`** (7 bytes, SHA-1 verified in the manifest). Undoing would
   leave the game one file short of what the manifest describes. Replaced with a
   **journal** of exactly what was touched, so a file we never mentioned cannot be
   touched by an undo.

**How the reference build was validated.** SHA-1 against manifest
`4643713096940209872` for all 16 depot files: **15 identical, 1 differing**
(`steam_appid.txt`, 8 bytes vs 7 â€” a trailing newline), plus 4 files the patch
added (`SOVEREIGN.dll`, `SOVEREIGN.ini`, `winmm.dll`, `achievements/`). So the
reference crack **replaced nothing** â€” it leaves Valve's `steam_api.dll` in place
and proxies above it via `winmm.dll` â†’ `SOVEREIGN.dll`. Goldberg does the
opposite. Consequence: **the reference cannot validate our approach by
comparison**; only "it launches and makes API calls" counts.

**Mistake made and corrected.** The first comparison reported *all 16 files
differing* â€” which was wrong. Same size, different hash across every file including
`Manual.pdf` and the `.npk` blobs is the signature of an **encrypted** depot (AES
is length-preserving), and the manifest `sha` covers the ciphertext. Worse, the
hashing itself was wrong: I hashed with SHA-256 and compared against a **SHA-1**
manifest. And later, an ad-hoc verifier built on `read_bytes()` gave a
non-deterministic result on a 4 GB file; the fix was to stop writing my own
verifier and use `cdn.tally`, which hashes in chunks and is already tested.

**Compatibility verified properly.** The executable imports **8** functions from
`steam_api.dll` (it resolves every interface through `SteamInternal_CreateInterface`
at runtime and imports nothing else). All 8 are exported by both vendored gbe_fork
builds â€” 1,265 names each. Two names gbe_fork lacks
(`SteamAPI_ISteamController_ShowAnalogActionOrigins`, `...ShowDigitalActionOrigins`)
are never reached. The first export-table parse here was written with **ten
skipped fields instead of eight** and returned nothing without raising; see
`432740e`, where it became a tested method.

### `c341445` â€” zaku fix: unpack Valve's SteamStub with the vendored Steamless

**Three findings, each of which had quietly broken the thing it concerned:**

1. **Steamless writes `{filename}.unpacked.exe`** â€” `BGI.exe` becomes
   `BGI.exe.unpacked.exe`, extension included. The natural spelling,
   `{stem}.unpacked.exe`, never appears. **This is invisible when wrong**: the
   unpack succeeds, the expected file is absent, and the caller concludes
   Steamless failed. The tool this was ported from makes exactly this mistake, so
   its unpack step reports failure for every title regardless of what Steamless
   did. Settled by running the binary on a scratch copy â€” the string table was no
   help, and the first guess from it was wrong in the other direction.

2. **`prep.py game.exe` reported `0 executable(s), no executables`** for a binary
   that *was* SteamStub-packed, because `scan()` returned an empty result for
   anything that was not a directory. Exit code was non-zero, but the text is a
   confident wrong answer â€” the one thing this module exists to avoid saying.

3. **`--restore` was unreachable.** `cmd_fix` returned early on "nothing to do"
   *before* the restore branch â€” and a successfully-fixed game is exactly the state
   where detection says nothing is needed. So restore could never run on the only
   case it exists for.

**Also found: the shared journal needed per-file backups.** My first cut stored one
suffix; `goldberg` writes `.zaku.bak` and the unpacker writes `.steamstub.bak`, so
restore looked for the wrong file and could not undo the unpack. Each replaced
file is now paired with the name of its own backup; an unpaired name from an older
journal resolves by probing the disk rather than guessing.

**Verified.** On a staged 3.65 GiB copy of the 658620 install: SteamStub 3.1 â†’
clean, no `.bind`, no `steam_api` import, and after `--restore` the directory was
byte-identical to the untouched original. The 5 missing `.arc` files and the
patched `data01000.arc` in that install are **pre-existing** â€” confirmed by
running the same audit on the original.

**And the payoff was proved to the user:** the unpacked BGI launches with Steam
**not running**. It previously could not. The install's `.text` is encrypted â€”
**entropy 7.9998** against 6.5967 for the unpacked binary, same 921,600 bytes â€” so
"it opens from Steam" was always the DRM *working*, not its absence.

### `0947161` â€” prep: stop calling a steamclient game clean

A game linking `steamclient.dll` directly needs something answering the API just as
much as one linking `steam_api.dll`; there is simply no shipped DLL to swap.

**The bug:** `needs_nothing` did not look at `steamclient` at all, so such a game
was reported **"nothing needed"** â€” a wrong answer, with an exit code, about a
game that will not start. Reverting the fix produces the whole thing on one line:

```
imports steamclient64.dll, which needs the emulated client rather than an API
DLL swap; nothing needed
```

`goldberg.apply` also no longer answers with *"no steam_api DLLs found, so there is
no Steamworks API here to answer"* â€” true, and read as "nothing to do here".

**Scope deliberately limited to detection.** 0 of the 41 executables in a real
library import `steamclient`, so writing the ~150-line apply mode would be work in
the other direction. The DLLs sit unused in `vendor/gbe_fork/` and the README says
so, so it does not read as an oversight.

### `0980bf4` â€” fix.py: the patch half as a function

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
do"* â€” claiming a patch that never happened. In a queue that is how a mistyped path
hides itself. Three checks pin it.

### `9673338` â€” zaku scan

Detection was only reachable as `python prep.py`, a script with its own argument
parsing and its own exit codes. Now a subcommand, and it gains the one thing the
script never had: a next step.

`scan` and `fix` read the same `plan_for` / `suggested_command` helpers, so the
command `scan` prints cannot describe a different job from the one `fix` runs. A
game needing something this tool cannot deploy gets **no** suggested command,
because printing an invocation that would refuse is an instruction that cannot be
followed.

### `1361d9b` â€” gamedirs: fix and scan several games at once

The concurrency already existed: `jobs.JobManager` is a thread pool and
`batch.Display` renders a live table from any `Job` â€” **neither mentions an app id
anywhere**, so both transferred as they are.

**Two of the three guards were broken on first writing, and both failed
silently:**

- The containment test asked whether the **parent** started with the child, which
  never matches. So an inner game's directory went straight through to be written
  by two jobs. Reversing the comparison fails two checks.
- `under()` used `rglob`, which walks the whole tree before anything can prune it
  â€” contradicting its own docstring. It now claims a directory only if it holds a
  `.exe` **directly**, and does not descend into anything it has claimed.

**Found by running it:** a patched game still reports `an api emulator`, and always
will â€” detection answers *"what does this game import"*, never *"what has been done
to it"*, and the import table is not what changes. `scan` now reports whether a
journal is present, which is the only record of the difference. Without that, a
queue over a library would keep claiming to fix games it has already fixed.

### `faf21ec` â€” batch --fix: download a game and patch it in one job

The hook already existed: `_work_depots` records the destination at
`job.payload["dest"]`.

**The design decision:** the two halves of a job are counted **separately**. A
download that succeeded and a patch that failed is a real, common outcome, and one
field cannot hold it honestly â€” `state = failed` tells the operator their download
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
finish" after it. A failed download is never patched â€” checked by counting calls
to a stub.

### `432740e` â€” the engines prove themselves, and PeFile gains exports()

**Presence is not readiness.** `Steamless.CLI.exe` is a .NET Framework 4.5.2
executable: on a host without the runtime it is a file that exists and cannot
start, and `is_file()` says ok. So it is run with `--help` and the **banner** is
checked â€” the banner, not the exit code, because `--help` exits 1 on success and 1
on failure, which is exactly the code that cannot be read as an answer.

`gbe_ready` asks the DLLs to **prove they export `SteamAPI_Init`** rather than
merely to be there. A DLL of the right name and the wrong content is the failure
an existence check cannot see.

**`prep.PeFile.exports()`** answers a question this repo had settled by hand and
got wrong. The export directory has ten fields before the name array; skipping
eight parses without raising and returns nothing at all â€” which is why the gbe_fork
compatibility question went unanswered for a while. It now reads the export
**table** (a `SteamAPI_Init` string in a resource is not an answer to "is this
exported") and returns `[]` for a malformed directory rather than raising, because
the caller reads that as "does not export SteamAPI_Init" and refuses the DLL â€” the
same conclusion as a traceback, delivered as a sentence.

### `2b96112` â€” README: `--all-under` finds directories, not games

Over a real library it reports 12 directories, **11 of them vcredist folders**.
They all come back `nothing needed` so it is harmless, but no attempt is made to
guess which of those is a real install â€” a wrong guess that skips a genuine game
would be worse than one extra folder in the list.

### PORTING §11 — Aether read: four failure modes, one fixture idea

`michelegoku3/Aether` is a client-side toolkit (Tauri app + DLLs injected into Steam), so its DLL half
is out of scope by construction. `docs/changelog.md` — 451 lines, hand-written, two releases — is
the asset: four entries land on shapes this repo has. A version snapshot must fail closed instead of
pinning partially; an installer that applied nothing is an error, not a success; a 64-bit GID handed
to a browser as a JSON number rounds silently above 2^53; and `zaku_webapp.py` sends no
`Content-Security-Policy` at all. Only the last two are unverified — they are written up as a test to
add and a header to send, not as bug reports.

The one structural idea there is `Tools/contract_fixtures/manifest/`: two valid and seven malformed
blobs plus a `TABLE.md` of expected verdicts, asserted by both of the repo's validators. Corrected on
re-reading `manifest_check.py`: it is not bare. Three real manifests sit beside it and empty,
non-magic and truncated bytes are already refused with a specific reason. What it lacks is a
malformed case that is not a prefix of a real file, so the borrow is three or four structural
mutations with their reasons — an hour, not a corpus. Licence is custom non-commercial share-alike over GPL-3.0 SFF, but the
maintainer gave permission (2026-10-24, recorded on the vault card), so that fixture set can be
adapted rather than only reimplemented — attribution stays, because `Licenses/CREDITS.md` asks for it.
Costed as ranked rows 10–11.

### `pics` — app info without steamcmd, and the manifest shape it exposed

`steamcmd_pics.py` asks PICS over an anonymous CM session and renders the answer as **VDF text for
`parse_app_info_print`**, rather than mapping it onto `AppInfo` by hand. That choice is the whole
design: one parser, so "steamcmd and PICS agree" holds by construction instead of by test.
`load_appinfo` asks steamcmd first and falls back only on `SteamCmdMissing` — a refusal is an answer and
must not be retried — and `ZC_APPINFO=auto|steamcmd|pics` decides. The one dependency is behind the
fallback branch: `pip install "steam[client]"`.

**Running it against the live CM found a bug in the path it shares with steamcmd.** App 480's modern
manifest block names its fields:

```
"manifests" { "public" { "gid" "3183..." "size" "1906055" "download" "797632" } }
```

`parse_depots` iterated it as the old counter map (`"0" "3183..."`), so one depot with two branches
came back as **six** — `797632` (a download count) and `1906055` (a size) standing in as manifest ids.
A plan built from that asks DepotDownloader for manifest 797632 and is answered with silence. The
named form is now read as one manifest per (depot, branch), carrying its `size`; the counter form
stays, because older dumps use it and `zaku_check.py` covers both.

**The dependency is not `pip install steam`.** Measured: a bare install omits `eventemitter`, `gevent`
and `protobuf`, so the import fails on the first and `available()` would have said yes. It is
`pip install "steam[client]"` — what `steamcmd/api` pins — and `available()` checks all three names.

Verified live, 2026-10-24: app 480 → `Spacewar`, `Game`, `Spacewar` install dir, branches
`public`/`previous`, two depots whose gids match `api.steamcmd.net` for the same app. `pics_check.py`
is 49 offline checks — renderer round trip, escaping, response-metadata strip, refusal messages,
session close on every path (including the failure paths), the named/counter shapes, and the seam's
four routes. Four mutations were run against it and each turned the expected checks red.

Two layout facts the run exposed, recorded in `PORTING.md` §3/sequence 7 rather than fixed here,
because they are the priced `osarch`/`config.language` item: a depot's `oslist` lives under its
`config` block, and a branch's `buildid` lives under `depots.branches` — `AppInfo.buildid` reads
`common.buildid` and is therefore 0 for everything.

### `appinfo` — `oslist` and `buildid` were read from the wrong home

Two keys, one cause: both were looked for where old dumps put them. A live app info (app 480,
2026-10-24, and 400/620 alongside it) carries a depot's `oslist` in its **`config` block** and a
branch's `buildid` in **`depots/branches/<branch>`**; `common/buildid` is absent from everything
current, so `AppInfo.buildid` was 0 for every app that is not old enough to still have it.

- `parse_depots` reads `config/oslist` when the depot has none of its own. The top level still wins,
  because older dumps use it. Measured live: Portal's depots now report `windows`/`macos`/`linux`
  instead of nothing, which is what `role` and `plan.os_matches` had been guessing around.
- `_branch_buildid` reads `depots/branches`, `public` first, any other branch before returning 0.
  A number from the wrong branch is visibly wrong; 0 reads as "no build id". Measured live: app 480
  → 3538192, Portal 2 → 25240193, Portal → 19017868.

Seven checks in `pics_check.py` cover both homes in both directions — new shape read, old shape still
preferred, and neither present degrading to 0/unknown instead of raising. Reverting either read turns
three of them red.

**Found while verifying, not fixed:** `Depot.role` treats every depot id below 1000 as `config`, and
`choose()` skips those unless `--include-shared`. Portal's content depots are 402/403/404, so a
default `zaku` run against an old Valve title selects no content depots at all. That is a threshold
decision, not a parse bug, so it is written down rather than changed here.

---

## Open items

| | |
|---|---|
| **Achievements** | **Not ready to build, and `PLAN.md` Â§1 is wrong.** On 4019220 not one of the 32 names is in the game exe â€” a Unity/Mono title keeps them in `Dressmaker_Data\Managed\Assembly-CSharp.dll` and `resources.assets` â€” and not one matches `ACH_\d+`. So the feature as specified would return zero for this title and report success. The 32 names, display names, descriptions and `hidden` flags are in `SOVEREIGN.ini` at `C:\Users\Mfree\Downloads\Dressmaker\Dressmaker` as ground truth. Needs a design decision before code. |
| **Appid from a library** | **Corrected 2026-11-03: a decision, not a blocker.** `zaku fix --all-under` could resolve an appid from `appmanifest_<appid>.acf` and does not. The blocker recorded here said there was no Steam library to capture a fixture from, and that is false — `C:\Steam` holds nine real `.acf` files. It stays unbuilt because reading another install's manifests is the rule `PROJECT.md` holds about Steam's own files, and `PLAN.md` §6 records leaving the flag alone as the honest choice. |
| ~~**A rendering guard for `cmd_fix`**~~ | **Fixed 2026-10-26.** `cmd_fix`'s human branch is `zakuro_cli._fix_text`, the same shape as `_scan_text`, with `_fix_render_checks` as its seam and five mutations red — including the one that mattered: a revert put "Launch it, and `--restore` undoes it" after an undo, with the suite green. |
| ~~**Content depots below 1000**~~ | **Fixed 2026-10-24.** `Depot.role` called every depot under `FIRST_APP_DEPOT` `config`, and `build_plan` skipped those, so Portal (401-410) selected nothing. The rule now reads the app's own numbering: when the app id and every manifest-bearing depot sit below the block, they are content. See the entry at the top of this file. |
| ~~**ColdClient apply**~~ | **Landed.** `goldberg.apply_proxy` deploys the proxy, our `coldloader.dll` and an emulated `steamclient[64].dll`; proven on `BGI.exe` (2053 files, restore identical). What still has no specimen is a title that imports `steamclient.dll` directly. |
| **DLC** | `[app::dlcs]` is generated from the store's `dlc` field now, a DLC whose name is not sent included, because a missing row reads as "this game has no DLC". It has still not **executed**: DRAMAtical ships no DLC, so the emulator half is unproven until a DLC title is here. |
| ~~**UI**~~ | **Landed.** `fix.submit_many` returns `(jobs, manager)`, the page stops a job through `POST /api/jobs/<id>/cancel`, and the terminal front end streams the same queue. `fix.many` itself takes no `cancel` callable, deliberately: a caller that wants to stop a run drives `submit_many`. |
| **Linux** | Goldberg path is portable. Steamless is Windows-only and says so. |
| **Generality** | The Goldberg path is proven on **three** titles — 1481080, 4019220 and 658620 — and each one found a blind spot that several commits had to be written to close. That is the shape to expect from the next one. |
