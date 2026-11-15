# DESIGN.md — the interface, decided before it is built

> Read before writing any UI. `PLAN.md` § 0.3 makes this the prerequisite: the
> direction is already decided and is not to be re-derived while code is moving.
>
> Status 2026-10-14: **the first build shipped.** `zaku_webapp.py`,
> `static/index.html`, `zaku web` and `zaku-ui.cmd`. What follows is what the
> interface was decided to be and what happened; the sections marked *corrected*
> are wrong as first written and say so, because a design document that quietly
> matched the code afterwards would be a description and not a record.

---

## What this is

A browser front end for the same pipeline the CLI drives. One pipeline, two
front ends: `zaku fix` and the page read the same `jobs` model, so a bug fixed in
one shows up in the other for free. That is the whole architectural claim, and
it is already true of the console side -- `jobs.report()` and
`jobs.checkpoint()` are called from the pipeline today and no-op when nothing is
bound.

**The job model is not new work.** `jobs.py` already carries `Job`,
`JobManager`, and the thread-local `bind` / `unbind` / `current` / `report` /
`checkpoint` set, and `fetch.py` and `fix.py` are already wired into it. The
integration cost of this design is the HTTP layer and one HTML file.

---

## The two reference images, corrected

`PLAN.md` § 0.3 describes them wrong, and this section supersedes that line
rather than leaving it to mislead the next reader.

| file | what it actually is |
|---|---|
| `spacebunny/image.png` | a screenshot of the **todo panel**: dark ground, monospace, `[✓]` and `[•]` checkboxes, amber for the one in progress |
| `Downloads/horizon-react.webp` | the actual **dashboard**: fixed dark sidebar, breadcrumb and page title, a grid of stat cards with an icon in a circle, chart panels |

`PLAN.md` says the circular progress ring comes from `image.png` and calls the
dashboard the *secondary* reference. There is no circle in `image.png`, and the
dashboard is plainly the one carrying the interface. **The dashboard is primary;
the todo panel is the secondary reference**, and what is taken from it is
vocabulary rather than layout: how a pending item looks, how a finished one
looks, and the discipline of a monospace status column.

---

## The shape

Horizon's structure, the archiver's interaction model. Those two are compatible,
and the second is what actually ships.

```
+------------------------------------------------------------------+
| ENERGY            RHYTHM              MOTION                      |   the three dials
| 84.2 MB/s         2 / 2 running       applying gbe_fork          |
+---------------------------+--------------------------------------+
| sidebar                   |  breadcrumb / title                  |
|                           +--------------------------------------+
|  Dashboard                |  Runs                                 |
|  Scan a game              |   [card]  [card]  [card]             |
|  Fixes                    |                                      |
|  Cracks                   |  the job list                        |
|  Auth                     |                                      |
+---------------------------+--------------------------------------+
```

The left rail is Horizon's sidebar, and it is a *navigation* decision that has to
be made before the first component: which of these is a page and which is a
panel. **They are all panels**, and there is no router. A second page would mean
a second HTML file and a second thing to keep in step with the CLI's surface,
and the tool has twenty-five subcommands, twenty-six once this lands, and no
need of a site.

The two panels that ship are the ones the CLI has always had:

- **left** -- what is here. The library (`zaku library`), and a scan, which is
  read-only by construction (`zaku scan` "writes nothing" is its own claim, and
  the UI must not be a way around that).
- **right** -- what is running. The job list, live.

---

## The three dials

Required by `PLAN.md` § 0.3. Each is bound to something `jobs.py` already
computes. **No dial asks for a new field**, and a dial that would have needed
one is the signal that the model is missing something rather than that the dial
is wrong.

### ENERGY -- how fast

Reads `job.rate`, bytes per second, and aggregates it across running jobs.

Honest limits, which the visual has to respect:

- It is **average since the job started**, not a windowed rate. A job that ran
  at 400 MB/s for a minute and has been idle at 0 for four shows a falling
  average, which is true and not what a person means by "now".
- It is **0 for anything not downloading**. `set_progress` is only called around
  depot transfer, so a patch in `applying gbe_fork` reports no rate at all.
  ENERGY shows `--` there rather than `0 B/s`, which reads as a stall that is
  not happening.
- On a job with no `total`, there is nothing to make a rate from.

The dial shows a single aggregate, not one per job. Per-job rate is on the card.

### RHYTHM -- how many, and how crowded

Reads `JobManager.active()` split by state, against `max_running`.

This is the one dial that is genuinely about the queue rather than about a job,
and the reason it exists: the tool deliberately runs **two at a time**
(`DEFAULT_MAX_RUNNING = 2`, overridable with `ZC_MAX_RUNNING`) because a queue of
everything at once has every app competing for the same disk. A UI that lets
someone submit forty downloads and shows them all at 0% with no indication of
the cap is telling them something false about what is happening. RHYTHM is where
"36 queued, 2 of 2 running" is stated, in those words.

The cancelled-while-queued case is visible here too: a job cancelled before it
started reaches `CANCELLED` and says so in its log, which is worth surfacing
rather than hiding, because "stopped before it started" is a different thing
from "stopped".

### MOTION -- where it is

Reads `job.phase`, which is already set at every step, and `job.fraction`, which
is already the bar.

The phase vocabulary is real and already emitted, and it is **larger than the
fourteen names first listed here.** There are four emitters, not two:

| module | phases |
|---|---|
| `fetch` | `building the plan` · `fetching the package` · `resolving depot keys` · `asking Steam for depot keys` · `would download` · `downloading <n> depot(s)` · `depot <id> (<role>)` |
| `fix` | `checking for another patcher` · `detecting what needs fixing` · `checking the engines` · `unpacking <name>` · `re-detecting` · `applying gbe_fork` · `deploying the proxy` · `restoring` |
| `batch` | `app_update` · `<n> depot(s) on <branch>` · `patching` |
| `zakuro_cli` | `scanning` (from `zaku scan`), `fixing` (from `zaku fix`), and `crack`'s `<describe()> for appid <id>` |

Four of them interpolate into the middle of the string, so matching is a glob
and not a prefix test. `patching` is the handover: it belongs to neither
ladder and is what switches between them.

**The bar is two ladders, not one.** `zaku batch --fix` runs the download and
the patch inside a *single* job, so a merged table would have had to put the
patch phases after the download phases -- and a fix-only job would then open at
a quarter done having done none of it. Merging the other way sends the bar from
0.88 back to 0.04 in front of the operator, which is the one thing a progress
bar must never do. Each half gets its own 0..1.

**`fraction` had to be retuned, and this was the one real defect inherited.**
It was `0.08 + 0.84 * (done / total)`: a two-phase guess written for a
download, against a pipeline whose phases mostly report no byte count. A patch
sat at 4% through an eight-minute Steamless unpack and then jumped. It is now
phase-weighted, with the invariants kept exactly: `DONE` is 1.0, `FAILED` and
`CANCELLED` are held just under 1.0, and **a bar that reaches the end is a
claim that the work finished.** That last one is not styling.

Thirteen guards pin all of it, and every one is shown red by mutation. Three
of them could not fail at first and each was a different way a guard lies: one
compared against the constant it was guarding, one tested a `running` job and
was masked by the sliver that a `running` job gets, and one indexed a dict key
so that removing it raised `KeyError` and took the whole suite down instead of
failing one check.

---

## Colour

Catppuccin Mocha, dark only, as decided in `PLAN.md` § 0.3.

| token | value | used for |
|---|---|---|
| `--base` | `#11111B` | page ground |
| `--mantle` | `#181825` | sidebar, header |
| `--surface` | `#1E1E2E` | panels, cards |
| `--overlay` | `#313244` | borders, dividers, track |
| `--text` | `#CDD6F4` | primary text |
| `--muted` | `#A6ADC8` | secondary text, units |
| `--pink` | `#F5C2E7` | accent, active nav, focus ring |

The accent is `--pink`, which is not the usual Catppuccin accent. It was chosen
and it stays; it is also the most conspicuous colour in the palette, so it is
reserved for **one thing at a time** -- the active nav item or the focused
control, never both and never as a fill behind body text.

Status colour is semantic and comes from the state, never from the phase:

| state | colour | |
|---|---|---|
| `queued` | `--muted` | waiting for a slot |
| `running` | `--pink` | in flight |
| `done` | `--green` `#A6E3A1` | finished |
| `failed` | `--red` `#F38BA8` | stopped with a reason |
| `cancelled` | `--yellow` `#F9E2AF` | stopped because it was asked to |

**Lowercase, and the CSS selectors match it.** The port source has
`.state-DONE .bar > i` against a `state` field that is `"done"`, so none of its
status colouring has ever applied: every bar has rendered accent-blue and every
tag dim grey. That is dead CSS that looks like a working feature, and it is
fixed here by construction -- one source of truth, `state-<lowercase>`.

---

## The job card

What a person needs to answer "is it working, and if not, why".

```
| [===------------------]  applying gbe_fork          00:42       |
| BGI.exe  ·  app 658620                                            |
| 1.21 GiB / 1.73 GiB  ·  84.2 MB/s  ·  6s left                     |
| == applying gbe_fork ==                                            |
| steam_settings/                                                    |
| ...                                                                 |
```

- the bar is `fraction`, never a guess made here
- the second line is `title` and `appid`, because a browser tab is not a place
  to identify a game
- bytes, rate and ETA appear **only when `total` is known**. This is inherited
  from the port source and it is deliberate: a job that has no byte count shows
  no byte count, rather than showing `0 B / 0 B` or an ETA derived from nothing.
- the log tail is the last lines of `job.log`, and it **auto-scrolls**. The port
  source redraws it and never scrolls, so a long job is watched at the top.

### The wire contract had a hole

`jobs.Job.to_dict()` carried no `log`, so an event stream could not render one.
The other two serialisers in this repository already carried it --
`fix.Outcome` includes the whole thing and the batch summary carries a tail on
failure.

**Decision, shipped:** `Job.to_dict()` gained `"log": list(self.log[-80:])`,
which makes the three serialisers agree. It costs nothing: the log is already in
memory, already capped at 500 lines, and already halves itself on overflow.

Rounding in `to_dict()` is load-bearing and is not to be loosened: `fraction` to
four places, `rate` / `seconds` / `eta` to one. The SSE loop emits only when the
serialised dict **differs** from the last one, so a bar sitting at 62.00% writes
nothing. Loosening the precision multiplies the traffic.

---

## The fix panel

Added 2026-10-25, when the fix half grew from two catalogues to four. It is the
sidebar's `Fixes` item, and it exists because `zaku fixes` had become the only
way to see what those four services publish -- the page knew about per-game
fixes only as a `--game-fixes` checkbox on a download job.

**A panel is a question; a job is work.** The lookup is
`GET /api/fixes?game=..&source=..`, which runs `zaku fixes <game> --json
--dry-run` with that source's flag. A `GET` that could download would make a
tab switch a 254 MB transfer, so the rehearsal is not a convenience: it is what
lets the panel be re-asked freely. Fetch is a queued job, which is where a
progress bar belongs.

**The obstacle is the command's sentence, not the page's.** An entry this tool
cannot use -- a rar, a link behind a browser challenge, an archive the catalogue
never named -- carries `obstacle` in the JSON because only the command knows the
union of *the archive is the wrong format* and *the host will not serve it*.
The page prints it. Rewriting it would be rounding a refusal into prose, which
is rule 2 below with a nicer font.

**The tabs are the server's list.** `/api/status` sends the four sources and the
option name each one sets, and the page draws what it is given -- the same
contract as the OS and provider pickers, for the same reason: a tab naming a
source the command has no flag for is a button that dies in `parse_args`.

**The credentials this page accepts are pasted, never typed into an argv.** Four
secrets, one route, one file each: `lua` (a lua.tools token), `ryuu_cookie` and
`ryuu_key` (either is enough for an archive), and `hubcap` (a manifest provider's
key). `POST /api/credential` takes the service and the value in its **body**.
Three places a secret must never reach decided that shape: a query string
(history, access logs), a job's argv (`ps`, and the job log the page reads
back), and any response body -- `/api/status` answers a `ready` boolean per
service and nothing else.

**One row per secret, placed where it is used.** `lua` under the lua.tools tab,
the two Ryuu ones under Ryuu, and `hubcap` beside the *provider picker* on the
download panel, because hubcap is a manifest provider rather than a fix
catalogue. `CREDS_FOR_FIX` in the page is that placement, and the page's rows
are drawn from the server's `credentials` list rather than written in the HTML --
the same contract as the fix tabs and the OS picker. `Forget` removes one file:
the pasted lua.tools token leaves a signed-in session alone, and the Ryuu key
leaves the cookie, because those are credentials with different lifetimes and a
shared button must not sign anybody out.

**The environment wins, and the page says so.** Every reader in `fixauth` checks
its variable before its file, so a row whose variable is exported reports
`from_env` and its note says a paste would be shadowed. That is the only honest
thing a field can do in front of a credential it does not outrank.

**"Stored" is not "works", so the row can ask.** `POST /api/credential/test`
spends one request per service — Supabase `/auth/v1/user` for lua.tools, Ryuu's
archive gate for an app id that is not a game, Hubcap's `/user/stats` — and
reports the boolean plus the service's own sentence. The alternative was a page
that prints "stored" next to a key the service had already rejected; Hubcap
answers exactly that to an expired key this machine exports, which is what
prompted the button. The page prints the sentence verbatim and adds no verdict
word of its own: a probe that timed out has not been refused, and "refused"
would be a credential-shaped claim about a network problem.

**A stored key must be one the driver reads.** `provider.Ryuu()` and
`provider.Hubcap()` compose argument → environment → file, through
`fixauth.ryuu_key()` / `hubcap_key()`. Hubcap was environment-only until this
field existed, which meant the page had nowhere to put a key; the check that
fails if the store stops being consulted is
`provider: a hubcap key stored by the page is the key the provider sends`.

**Fetch sends `--fetch --slot fix`, and that is the real reason `--slot` exists.**
`--fetch` alone downloads the build the fix was cut for and then applies the
zip: correct for a terminal, absurd behind a button on one catalogue row, where
it queues a whole game for a 40 MB archive. The slot makes the panel's half an
explicit choice of the command rather than a side effect of it. A release with
no archive slot gets no button, and a rehearsal (`--dry-run`) is answered before
the token gate, so the machine with no account can still read the plan.

HVAuto is the opposite case -- fetchable by nobody without a browser -- so its
rows show the Cloudflare obstacle and a disabled button. Two sources, two honest
empty halves.

**No count is reported as success when the list is empty.** "`lua.tools` has no
fix for this title" is stated as an absence, with the title named, because a
zero next to a green tick is the failure rule 1 exists for.

---

## Asking Ryuu for a fix, from the panel

Added 2026-10-25 with `--ryuu-request`. Ryuu's `/api` documents four paths and
`provider.Ryuu` used one; the other three ask a person at Ryuu to generate
something, and all three are buttons under the Ryuu tab.

**Each is a `POST`, and none is part of a lookup.** `POST /api/ryuu/request`
takes `{game, request, branch?}`, runs `zaku fixes <game> --ryuu --ryuu-request
<kind> --json` and returns the command's own JSON: `{ok, appid, request, status,
detail}`. `detail` is the service's sentence, printed verbatim and unflagged --
"already queued" and "slow down" are different answers and only the body has
them. The lookup's `--dry-run` is the opposite rule on purpose: a `GET` may be
repeated by anybody, and an ask spends one of a rate-limited allowance, so it
happens when a button is pressed and never when the panel redraws.

**Two app-id buttons rather than one that guesses.** A single button deciding
between "update" and "add this title" would have to read the catalogue's answer,
and the answer that most needs the second is an *error* rather than an empty
list -- `for_appid` refuses for a title Ryuu does not carry. Guessing there is how
a panel offers the wrong ask with confidence, so both are drawn and each says
what it asks.

**`game` is answered before the catalogue is read**, inside the command. Asking
the catalogue first would answer "not on Ryuu" to the one question this endpoint
exists for, and the route inherits the ordering rather than reimplementing it --
which is also why a check fails if the web route ever resolves the title itself.

**The third endpoint needs an argument, so it has a field.** `--ryuu-request
branch` asks for a branch to be packaged, and a branch name is a thing the
operator knows and no catalogue lists. So the button sits beside a text field
rather than being hidden away on the command line: it is disabled while the box
is empty, and `POST /api/ryuu/request` refuses `{request: "branch"}` with no
`branch` with a 400 that names the field -- the same rule as an unknown kind,
because it is a mistake in the request rather than an answer from the service.
The name lives in a page variable, so the repaint that greys the row while a
request is in flight does not erase what was typed.

**Measured 2026-10-26**, all three, one request each -- the answers, and the
`X-Auth-Key`-only auth that contradicts `/api`, are in `ryuu.md`. Two things that
follow for this panel: a refusal comes back as a `403` rather than the archive's
`401`, so the sentence it prints names the **key** and never suggests logging in
again (a session cookie is ignored by these endpoints, measured with the live one
that downloads archives); and `/requestbranch` refuses `public` by name, so the
field beside the branch button is for a non-public branch and the service's own
`400` is the answer to typing `public`. What the checks still assert offline is
the argv, the path-per-kind, the quoting, the local refusal with no credential,
and both refusal shapes stubbed. The panel says "one rate-limited request" on the
buttons for the same reason: the only cost this interface imposes on a third party
is here, and a user who does not know a button costs something has not been told
what it does.

---

## What this interface must never do

`PROJECT.md` rule 2 is that a silent failure is the one that matters, and a UI
is where silent failures go to hide. Concretely:

1. **Never report success on an empty result.** No achievements found, no fixes
   published, no depots matched -- an empty list with a success badge is the
   failure this repository has already made once.
2. **Never round a refusal into an error, or an error into a refusal.** They
   mean different things: a refusal is this tool declining, an error is something
   else. `guard_destination` already carries a `code` for exactly this
   (`fdf03e0`), and the UI shows the code and the message.
3. **Never offer a control the CLI does not have**, and never offer one whose
   value does not reach its consumer. `--slot` and `--login` were both accepted,
   validated and dropped, and nothing in the suite could see it.
4. **Never let a progress bar claim a phase it is not in.** The 4% bar during
   `applying gbe_fork` is that failure, already, and fixing `fraction` is the
   remedy.
5. **Never hide the appid.** Every job runs against one and it is the thing that
   makes a failure reportable.

---

## Port source, and the seven defects not to copy

`C:\Users\Mfree\OneDrive\Documents\zakuro-tool\uc-archiver\` -- `webapp.py`,
`static/index.html`, `jobs.py`. **Port, do not rebuild** (`PLAN.md` § 0.3). It is
stdlib-only: `ThreadingHTTPServer`, no framework, no CDN, one self-contained
HTML file.

Roughly 90% transfers. These do not:

| | defect | |
|---|---|---|
| 1 | `.state-DONE` selectors never match a lowercase `state` | every status colour has always been dead CSS |
| 2 | "Stop all" iterates an undefined `jobs` | throws `ReferenceError`; the button does nothing |
| 3 | `EventSource` cannot send `Authorization` | with a token set, every SSE stream 401s and silently degrades to polling |
| 4 | a 401 prompts and retries recursively | a wrong token prompts forever |
| 5 | `submit()` starts a thread per job, all parked on the semaphore | 200 queued downloads is 200 threads |
| 6 | a non-zero CLI exit becomes state `done` with `"exited N"` in `result` | a failed run is reported as finished |
| 7 | the log pane never auto-scrolls | long jobs are watched at the top |

Plus dead code: unused `os` / `queue` / `threading` imports, and `SSE_KEEPALIVE`
referenced by a comment describing keepalives that were never implemented.

**Shipped: six fixed, one declined with a reason.** The thread-per-submission
is left as it is -- the cap is 2 and a browser submits a handful, so the cost is
not yet real -- and is recorded rather than pretended.

The auth decision, since 3 and 4 are one problem. The token is read from
`ZAKU_TOKEN` and the server binds loopback by default. An `EventSource` cannot
carry a header, so the token travels as `?token=` on the stream URL and in
`sessionStorage` for everything else. That puts a credential in a URL, which
lands in browser history and in any proxy log between here and loopback. It is
accepted because the alternative -- cookie auth -- is more machinery for a
loopback-only tool, and it is **written down here as an accepted cost rather
than discovered later**. A wrong token prompts exactly once and then stops.

### Corrected: a thing built to catch `print` that caught nothing

The server redirected stdout into the job's log, because `zaku scan` was assumed
to print its report rather than log it. **It does not.** Every line a run
produces goes through `log`, and `JobManager._run` already points that at the
job. The only `print` left in the scan path is its `--json` output, which this
front end never asks for.

So the redirect was catching nothing, and the guard written for it could only
have been written against a synthetic `print` rather than against anything the
tool does -- which is the shape of a check that cannot fail. It was removed,
and the reason left where the code was. This is the one piece of this design
that was built speculatively and paid for by measuring it.

---

## Deliberately not built

- **No router, no second page.** One document, three panels.
- **No build step, no bundler, no framework.** One HTML file, inline CSS and JS.
- **No streaming to disk or to the CDN.** `CORS` is not a feature request here.
- **No achievements panel.** `PLAN.md` § 2 is explicit that the feature is not
  ready and that its design was wrong; a UI surface would make a known-wrong
  thing look shipped.
- **No DLC.** `[app::dlcs]` has never executed.
- **No licence management, no account UI.** `zaku auth` writes a credential and
  never prints it, and a page that could display one is a page that will.

---

## Open when this was written -- all three are settled now

- **Where the user picks a destination.** `appinfo.destination(root, appid)` is
  the single place that decides and `DEFAULT_ROOT` is `~/zakuro-depots`. The
  browser picker has to call that one function, not reimplement it. **Settled in
  practice, 2026-10-15:** the page sends `--out` with each run and the CLI's own
  `guard_destination` answers it, so the decision is still made in one place --
  just one layer down, in the command, rather than in the browser.
- **Whether `--allow-in-steam-library` is a checkbox -- settled 2026-10-14: it
  is one.** `#allow-lib-label` is drawn only when `/api/check-folder` says the
  folder the page has named is one the guard would refuse, since a control that
  is always present for a condition that is usually false is a control the
  operator learns to ignore. `_web_page_checks` holds it as a pair -- the element
  and the JS line that sends it -- because an element with no reader is a picture
  of a control. This bullet said "Still open" for a month after it shipped.
- **The archiver** (`PLAN.md` § 0.3 item 4) packs a *patched folder*, which is a
  different thing from the `zaku crack` zip. **It shipped 2026-10-15** --
  `archive.py`, `zaku archive`, and a Pack button -- and it did not need a panel
  of its own: the library panel already knew which folders were still there,
  which is what turned out to be the whole precondition.