# DESIGN.md — the interface, decided before it is built

> Read before writing any UI. `PLAN.md` § 0.3 makes this the prerequisite: the
> direction is already decided and is not to be re-derived while code is moving.
>
> Status 2026-10-14: **decision only. No UI code exists yet.** What follows is
> what the interface will be, what each part is allowed to read, and which parts
> of the plan it rests on.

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

The phase vocabulary is real and already emitted. Fourteen of them:

| module | phases |
|---|---|
| `fetch` | `building the plan` · `fetching the package` · `resolving depot keys` · `asking Steam for depot keys` · `would download` · `done` |
| `fix` | `checking for another patcher` · `detecting what needs fixing` · `checking the engines` · `unpacking <name>` · `re-detecting` · `applying gbe_fork` · `deploying the proxy` · `restoring` |

**`fraction` has to be retuned, and this is the one real defect this design
inherits.** It is a two-phase guess written for a download:

```python
reach = min(0.92, 0.08 + 0.84 * (self.done / self.total))   # jobs.py:128
```

Eight percent for everything before the download, 84% for the download, never
100% unless `DONE`. Against fourteen phases, most of which have no byte count at
all, that means a patch spends most of its life at **4%** and then jumps. The
docstring's own defence -- "being wrong only makes the bar slightly wrong -- it
never makes it stuck" -- is true of the download and not of the patch.

Retuning is phase-weighted rather than byte-weighted: each phase carries a
declared share, and MOTION advances when the phase changes rather than when
bytes arrive. The invariants from the current implementation are kept exactly:
`DONE` is 1.0, `FAILED` and `CANCELLED` are held just under 1.0, and **a bar
that reaches the end is a claim that the work finished.** That last one is not
styling.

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

### The wire contract has a hole

`jobs.Job.to_dict()` carries no `log`, so an SSE stream cannot render one. The
other two serialisers in this repository already carry it -- `fix.Outcome`
includes the whole thing (`fix.py:202`) and the batch summary carries a tail on
failure (`batch.py:717`).

**Decision:** `Job.to_dict()` gains `"log": list(self.log[-LOG_TAIL_LINES:])`,
where `LOG_TAIL_LINES` is 80. This makes the three serialisers agree, and it
costs nothing: the log is already in memory, already capped at 500 lines, and
already halving itself on overflow (`jobs.py:173`).

Rounding in `to_dict()` is load-bearing and is not to be loosened: `fraction` to
four places, `rate` / `seconds` / `eta` to one. The SSE loop emits only when the
serialised dict **differs** from the last one, so a bar sitting at 62.00% writes
nothing. Loosening the precision multiplies the traffic.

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

**The auth decision, since 3 and 4 are one problem.** The token is read from
`ZAKU_TOKEN` and the server binds loopback by default. An `EventSource` cannot
carry a header, so the token travels as `?token=` on the stream URL and in
`sessionStorage` for everything else. That puts a credential in a URL, which
lands in browser history and in any proxy log between here and loopback. It is
accepted because the alternative -- cookie auth -- is more machinery for a
loopback-only tool, and it is **written down here as an accepted cost rather
than discovered later**. A wrong token prompts exactly once and then stops.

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

## Open, and deliberately not decided here

- **Where the user picks a destination.** `appinfo.destination(root, appid)` is
  the single place that decides and `DEFAULT_ROOT` is `~/zakuro-depots`. The
  browser picker has to call that one function, not reimplement it. Which is a
  decision about the picker, and it waits until the picker exists.
- **Whether `--allow-in-steam-library` is a checkbox.** It should be. Which
  control presents it best is not yet worth a decision.
- **The archiver** (`PLAN.md` § 0.3 item 4) packs a *patched folder*, which is a
  different thing from the `zaku crack` zip and does not exist. It will want a
  panel, and it is not in the first build.