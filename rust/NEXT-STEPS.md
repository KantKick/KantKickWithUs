# Next steps for the zaku Rust port

State as of 2026-12-18: build is green, `app replay` is 53/53 at 0.0%
fallback, clippy is clean. But 25+ worker files are uncommitted, 5 patch-core
crates fail their gate, three workers have known bugs, 4 obligation blockers
remain, and cutover has not started.

Read `rust/RULES.md`, `rust/DECISIONS.md`, `rust/MAP.md`, `rust/PORT_MAP.md`,
and `rust/CREW-SPLIT.md` before you start. Shared docs and `rust/app` are edited
only by the coordinator. No `enable`, `wire`, or `lift`. No edits to Python
originals. No live network. Run `cleansafe.py` before and after every `diff`
and `gate`. Stage only your own files. No Codebuff or AI footers in commits.

Repo root: `C:/Users/Mfree/OneDrive/Desktop/spacebunny/zaku`

---

## Section 0 — Commit and push first (all workers)

Every worker has uncommitted files. Push them before new work, so the tree is
clean and the coordinator can see the real state.

Prompt to send to each worker:

> You are <worker-name>. Stage only the files you changed in this turn (list
> them), never `git add -A` or `git add .`. Do not stage `rust/audit.jsonl`.
> Commit with a short imperative subject and at most two sentences of body, plain
> text, no AI or Co-Authored-By footer. Push with `git push origin master`. If
> the push is rejected, do not force-push; rebase only on a clean tree or report
> to the coordinator. Report the commit SHA in your task note.

---

## Section 1 — Worker-3: T21 patch-core gate fixes

Owner: worker-3. Crates: `fix-rs`, `autopatch-rs`, `steamless-unpack-rs`,
`steamstub-proxy-rs`, `crackzip-rs`. (Also `prep-rs`, `engines-rs`,
`goldberg-rs`, `loader-rs`, `fakestack-rs` if any still need work.)

Known failures:
- `fix-rs`: held-out failure 9 of 335.
- `autopatch-rs`, `steamless-unpack-rs`, `steamstub-proxy-rs`: path-dep stamp
  issue (rust-anything 5.3.1 writes legacy `last-gate.json` without a stamp)
  and size over 3x.
- `crackzip-rs`: fails gate.

Prompt:

> You are worker-3. Fix the five patch-core crates that still fail the gate:
> `fix-rs`, `autopatch-rs`, `steamless-unpack-rs`, `steamstub-proxy-rs`,
> `crackzip-rs`. For `fix-rs`, find and fix the held-out failure (9 of 335) and
> report the exact cause. For the other four, fix the path-dep stamp issue and
> the size-over-3x issue. Keep Windows-only work behind `cfg(windows)` and make
> sure everything compiles on Linux and macOS. Do not edit Python originals, do
> not edit `rust/app`, shared docs, cases, or fixtures. Run `cleansafe.py`
> before and after every `diff` and `gate`. Reset fixtures per each crate's
> `MAP.md` note. Build with `--no-default-features` where needed. Verify with:
> `rust-anything build`, `rust-anything diff`, `rust-anything gate` for each
> crate. Report per crate: gate matched/total, coverage, size ratio,
> held-out result, non-default flags, files changed, blockers with exact errors.
> Commit and push only your own files after each crate passes. No footer.

---

## Section 2 — Worker-1: T22 fixapply, fixauth, urllib removal

Owner: worker-1. Crates: `fixapply-rs`, `fixauth-rs`, and the upload/fix crates.

Known bugs:
- `fixapply-rs::port::apply_from_options` non-dry-run never extracts files and
  returns `record: ""`. Dry-run is correct.
- `fixauth-rs::port::format_local_time` prints UTC instead of local time.
  Missing: `describe_ryuu_key`, `describe_hubcap_key`, `describe_upload_token`,
  `describe_csrin`.
- `urllib` still used in filesyard-upload, cdn, csrin, luatoolsauth, keys.

Prompt:

> You are worker-1. Fix three things. (1) In `fixapply-rs`, make the
> non-dry-run path of `apply_from_options` extract files and write a record, so
> `record` is not empty and files land on disk. Dry-run must stay correct.
> (2) In `fixauth-rs`, make `format_local_time` print the machine's local
> timezone, and add `describe_ryuu_key`, `describe_hubcap_key`,
> `describe_upload_token`, `describe_csrin`. (3) Remove the remaining Python
> `urllib` calls in filesyard-upload, cdn, csrin, luatoolsauth, and keys, and
> replace them with native `ureq`. Do not edit Python originals or `rust/app`.
> Run `cleansafe.py` before and after every `diff` and `gate`. Verify with
> `cargo build --no-default-features`, `rust-anything diff`, `rust-anything gate`
> for each crate. Report any case count change; do not edit recorded cases.
> Commit and push only your own files after each crate passes. No footer.

---

## Section 3 — Worker-2: T23 HTTP transport

Owner: worker-2. Crates: HTTP transport and cdn/provider.

Known bugs:
- HTTP transport blocker: rustls not in cache; uses native-tls.
- cdn route does not decrypt or decompress.
- `resolve_appid` returns a SystemExit on non-string app names (no store lookup).

Prompt:

> You are worker-2. (1) Make the HTTP transport build offline. If rustls is not
> in the cargo cache, keep `ureq` + `native-tls` and document the choice; do not
> add network access. (2) Make the cdn route decrypt and decompress its payload.
> (3) Make `resolve_appid` do a store lookup for non-string app names instead
> of raising SystemExit. Do not edit Python originals or `rust/app`. Run
> `cleansafe.py` before and after every `diff` and `gate`. Verify with offline
> builds and gates. Report non-default flags used. Commit and push only your own
> files. No footer.

---

## Section 4 — Coordinator (Buffy): wiring waves A-D

This is the coordinator's own work, not a prompt to a worker. Do it only after
the crates above pass their gates.

Waves (wire with `rust-anything app wire`, one command at a time, then replay):
- Wave A: `csrin`, `onlinefix`, `luatools`, `download`.
- Wave B: `depots`, `probe`, `entitlement`, `provider`.
- Wave C: `fix`, `crack`, `autopatch`, `fixes`, `tools`.
- Wave D: `info`, `search`, `plan`, `get`, `getraw`, `auto`, `verify`,
  `harvest`, `owned`, `batch`, `app`, `licenses`, `library`, `config`, `auth`,
  `upload`, `archive` (quiet and upload), `probe-flag0`.

Rules:
- Keep 53/53 replay at 0.0% fallback after each wave.
- Run clippy with `-D warnings` after each wave.
- If a crate panics without Python, fix the crate (worker's lane) first; do not
  paper over it in `rust/app`.
- Do not `enable`, `lift`, or edit Python originals.

---

## Section 5 — Obligations

After wiring reaches 0% fallback, run `rust-anything obligations --check`.
Current state: 4 blocking, 261 waived, 0 attested.

- 2050 uncovered exports.
- Partial families.
- 3 wildcards, none attested.
- 0 fallbacks.

Settle each blocker with a real ADR or attestation. Never waive a missing parity
item just to make the check pass.

---

## Section 6 — Cutover (last)

Only after all gates pass, all waves wired, replay green, and obligations clean:
1. `rust-anything app enable` for every unit.
2. `rust-anything app lift`.
3. Replay + web tests (22/22 HTTP cases).
4. Create the `legacy` branch and remove Python from `master`.

Goldberg restore hash proof must be run before cutover.
