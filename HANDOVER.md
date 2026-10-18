# HANDOVER.md

**Written 2026-10-18 by the session that finished the RUNE work.** This file
records one unfinished investigation and gives the next agent everything needed to
finish it without re-deriving it. Nothing in it is a suggestion — each item is a
measurement or a stated unknown.

Repo: this directory. Branch tip at handover: `fac5275`. Working tree: the three
doc files below are modified but **not committed**; check `git status` first.

Read these three before starting, because each one is where the detail lives:

| file | what it says |
|---|---|
| `CHANGELOG.md`, `## 2026-10-18` | the findings, what was ruled out, and what is not established |
| `README.md`, "Known gap" under *Choosing a platform* | the user-visible behaviour, next to the tier it contradicts |
| `PROJECT.md` | the repo's own rules — read the "engineering rules" section |

---

## 1. What the task is

Higurashi Ch.3 (app 472870) was reported as "the autopatcher doesn't work". **It
is not the patcher.** The downloader fetched all three platform depots into one
Windows folder, and a Linux `.so` sitting in `HigurashiEp03_Data/Plugins/x86`
broke the result.

The goal is **not** to change the platform filter's behaviour. The filter is
correct — that is established below. The goal is that **the plan must not present
a depot it knew nothing about as though it had been judged.**

---

## 2. Established — do not re-investigate these

| question | answer | how it was checked |
|---|---|---|
| Is the third tier correct? | **Yes.** | `plan.platform_from_listing` run against the exact manifests the bad run cached (`C:\Users\Mfree\zakuro-depots\.zaku\depotcache`). `472872` → `manifest carries *.app/ and no windows executable`; `472873` → `manifest carries .so and no windows executable`. |
| Does the mirror carry those manifests? | **Yes** — 914 / 948 / 924 entries. | Fetched from `luastools.luastools.xyz` during the investigation. |
| Was the tier disabled? | **No.** | `fetch.build()` forwards `listing=manifest_listing(options.out)` on every path; `--out` defaults to `DEFAULT_ROOT`, so `listing` was not `None`. |
| Did the tier exist when the bad run happened? | **Yes.** | `4f01361` committed 14:26 local; contaminated files written 17:47–17:53 local, same day. |
| Why did the name tier not help? | **The package had no names.** | `.zaku/build.json` records `name=` empty for all three depots. |
| Does re-fetching with a lua that has names fix it? | **Yes.** | `zaku get 472870 --provider <lua-with-names> --os windows --no-config-vdf` → one depot, 914 files, launches, `Steamworks initialized. AppId: 472870`. |

---

## 3. The confirmed defect

`plan.build_plan`, `plan.py:744`:

```python
if unread:
    plan.notes.append(
        f"{len(unread)} depot(s) kept with no readable manifest, so their "
        f"platform rests on the depot name alone: " ...)
```

Every depot the tier could not weigh goes into one `unread` list, and the note
says the platform "rests on the depot name alone". **For a package with no depot
names there is no name to rest on.** The message asserts evidence that does not
exist, at exactly the moment the tool knew nothing — and it reads as reassurance.

This is what makes it a real defect rather than a wording preference: a depot kept
with *zero* evidence is presented exactly like one positively confirmed, which is
the failure `README.md` claims to prevent when it says *"kept is never mistaken
for a verdict"*.

---

## 4. The open question — settle this first

**Why did the third tier not fire on the real run?**

Leading hypothesis: the manifest could not be decoded because no depot key was
usable at plan time. The community key database is refused without
`--allow-suspect-key`, `cdn.parse_manifest` then returns an empty listing, and the
tier's documented fail-open keeps the depot. A reproduction attempt printed exactly
that refusal:

```
!! depot 472872: the only candidate comes from the community key database,
   which records no provenance. Not using it without --allow-suspect-key.
```

**This is a hypothesis, not a finding.** The in-memory reproduction did not
complete — the harness refused on untrusted keys before reaching the platform
decision.

**The cheap check that settles it:** the original run's output. If it contains
those `!! depot 47xxxx: the only candidate comes from the community key database`
lines, this is a **key-resolution ordering problem**, not a filtering problem — and
the two need completely different fixes. Check
`C:\Users\Mfree\zakuro-depots\.zaku\logs\` and any terminal scrollback first. Do
this before writing any code.

If those lines are absent, the next thing to check is whether
`row.manifest_id > 0` held for `472872`/`472873` at plan time (`plan.py:697`
gates the tier on it), given their manifest ids came from *commented* lines.

---

## 5. What to build

Ordered as recommended. **A and B are the core**; C is small and belongs with
them; D is optional and the operator may decline it.

### A. Split "no evidence" from "name only" in the plan note

`plan.py:744`. Two buckets instead of one:

- kept, listing unread, **had** an `oslist` or a name → current wording is correct
- kept, listing unread, **no evidence at all** → a distinct, louder warning that
  names the depots, says they may belong to another platform, and names the three
  ways to fix it: `--app-info`, a lua carrying depot names, or `--only DEPOT`

This is the change that would have turned "the patcher is broken" into "this
package says nothing about platforms, here is what to do".

### B. Record which tier decided each depot

Add an `os_evidence` field to the plan row — `oslist` / `name` / `listing` /
`none` — and include it in the row's `to_dict()` (`plan.py:194`). Two reasons:

- `--json` consumers and the web front end can then tell "confirmed Windows" from
  "kept because we knew nothing".
- It makes **A testable without string-matching**, which is the difference between
  a check that bites and a check that passes for the wrong reason.

### C. Treat "no key" as its own reason

A depot with a manifest but no usable key makes the listing tier blind. That is a
different failure from "the mirror had no manifest" and deserves its own sentence,
rather than being folded into "no readable manifest". If §4 confirms the key
hypothesis, this is no longer cosmetic — it is the sentence that would have named
the cause.

### D. Post-download check (optional — ask the operator)

By the time a depot is downloaded the manifest is on disk. If something just
fetched is foreign to the target, say so loudly instead of reporting success. This
catches the fail-open after the fact rather than pretending it did not happen.

### E. Tests

Repo convention, and it is not optional:

- a new named seam, registered in **`run()` in `zaku_check.py` *and* in the seam
  list in `_redability.py`**. An uncalled seam is indistinguishable from a check
  that cannot fail — this is written into the comments in both files already.
- a regression fixture built from the **real** Ch.3 manifests, not a synthetic
  list, so the fixture cannot drift into agreeing with the code under test.
- mutation probes for each of A, B and C, shown red. The `steamstub_proxy` and
  `rune` seams are the model: probe the guard, not the helper.

---

## 6. Do not change these

- **The fail-open policy.** Refusing a depot whose manifest cannot be read would
  break every first fetch of a depot the mirror does not carry. The cost asymmetry
  in the existing docstring is correct and should be quoted in the new code: a
  false negative puts a Linux depot in a Windows folder, a false positive leaves a
  folder with no game in it.
- **`plan.py`'s no-network contract.** The listing arrives through an injected
  `listing` callable; `fetch.py` is the only thing that touches a disk or a socket.
  Do not import `cdn` into `plan.py`.
- **The three-tier order.** `oslist` → name → listing.

---

## 7. Where things are

| thing | path |
|---|---|
| the note to fix | `plan.py:744` (and the `unread` list, `plan.py:637`, `:719`) |
| the tier gate | `plan.py:697` — `elif listing is not None and row.manifest_id > 0:` |
| the tier itself | `plan.py:481` `platform_from_listing` |
| the listing injection | `fetch.py:240` `build()` → `fetch.py:264` `manifest_listing()` |
| key resolution | `plan.py:708` — `resolution.keys.get(entry, "")` |
| the contaminated folder | `C:\Users\Mfree\zakuro-depots\Higurashi When They Cry Hou - Ch.3 Tatarigoroshi` |
| its manifest cache | `C:\Users\Mfree\zakuro-depots\.zaku\depotcache\` (all three present) |
| a lua that works | `C:\Steam\config\stplug-in\472870.lua` — **read only, never write to `C:\Steam`** |
| seam list to extend | `_redability.py:130-163` |

Useful command, and it works — this is how the good tree was produced:

```
zaku get 472870 --provider "C:\Steam\config\stplug-in\472870.lua" \
     --os windows --no-config-vdf --out C:\zaku-test\ch3
```

---

## 8. Copy-paste prompt for the next agent

> Continue the Higurashi Ch.3 downloader investigation recorded in
> `HANDOVER.md`, `CHANGELOG.md` (`## 2026-10-18`) and the "Known gap" subsection
> under *Choosing a platform* in `README.md`. Read `HANDOVER.md` in full first;
> sections 2 and 3 are established and must not be re-investigated.
>
> Start with section 4 and settle it before writing code: **why did the
> `platform_from_listing` tier not fire on the original Ch.3 run?** The original
> run's output should be checked for
> `the only candidate comes from the community key database` lines — if they are
> there, this is a key-resolution ordering problem, not a filtering problem.
>
> Then implement section 5's items **A, B and C**, and **E**:
>
> - **A** — split `plan.py:744`'s single `unread` bucket into "had a name/oslist"
>   and "no evidence at all", with a distinctly louder warning for the second that
>   names the depots and the three fixes (`--app-info`, a lua with depot names,
>   `--only DEPOT`).
> - **B** — add an `os_evidence` field (`oslist`/`name`/`listing`/`none`) to the
>   plan row and its `to_dict()`, so A is testable without string-matching and
>   `--json` consumers can tell a confirmed platform from a kept-by-default one.
> - **C** — give "manifest present but no usable key" its own reported reason
>   rather than folding it into "no readable manifest".
> - **E** — a new seam registered in both `run()` in `zaku_check.py` and the seam
>   list in `_redability.py`, with a fixture built from the real Ch.3 manifests,
>   plus mutation probes for A, B and C shown red.
>
> Do **not** change the fail-open policy, `plan.py`'s no-network contract, or the
> three-tier order — reasons are in `HANDOVER.md` section 6.
>
> `D` (a post-download foreign-depot warning) is optional: propose it and ask
> before building it.
>
> The three doc files are modified and uncommitted at handover. Commit them
> separately from the fix, or fold them in — but the fix should be its own commit
> with the measurements in its message, per this repo's convention.