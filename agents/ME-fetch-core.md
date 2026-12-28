# Integrator: fetch core (get, getraw, plan, auto) and merge

This is the integrator's lane. It is the glue the seven helper briefs depend
on. Read `agents/README.md` first.

Repo: the zaku repo root on your machine (Git Bash on Windows). This brief uses paths relative to that root, unless shown in full.
Work on `master`; helpers work on their own branches and push them.

## Your lane

- `rust/fetch-rs` (only if a `FetchHost` method signature or helper is wrong;
  keep it free of path dependencies)
- new `rust/app/src/engine/` (the `FetchHost` adapter, new module)
- `rust/app/src/units/fetch.rs`, `plan.rs`, `mod.rs`
- `rust/app/Cargo.toml`, `rust/app/src/main.rs` (module declaration only)
- `rust/NEXT-STEPS.md`, `rust/HANDOFF.md`, `rust/MAP.md`, `rust/DECISIONS.md`,
  `rust/PORT_MAP.md` (via `rust-anything map . --write`)
- Do not edit a helper's crates or units while that helper is active.

## The problem

`rust/fetch-rs/src/port.rs` has the full `run`, `run_one`, `run_raw`,
`Options`, `Outcome`, `PlanView`, `KeyView` and the `FetchHost` trait
(`port.rs:1321`), but no implementation exists. The app units are stubs:

- `get`, `getraw`, `auto` -> `... could not be run by the native port`
- `plan` -> `plan could not be built by the native port`

`rust/plan-rs/src/planner.rs` has the planner port (`build_plan`,
`listing_paths`, `LuaInput`, `AppInfoLite`, `KeyResolution`, `PlanOptions`)
with tests. Nothing calls it yet.

## Step 1: the FetchHost adapter (after A1 and A2 merge)

Add `rust/app/src/engine/mod.rs` (and `fetch_host.rs` if it gets long) with
`struct Host` implementing `fetch_rs::port::FetchHost`. It lives in the app
because the app owns the wiring. Each method calls an existing crate or app
module:

| Method | Calls |
| --- | --- |
| `fetch_package` | `provider-rs::fetch` (Ryuu, Hubcap, Local by `options.provider`), `steamapi-rs` for an app id; see Python `fetch.fetch_package` |
| `app_info` | `steamcmd-rs::app_info_print`, then `steamcmd-pics-rs` fallback; reuse `units/appinfo.rs` `load_appinfo` logic |
| `build_plan` | `plan-rs::planner::build_plan`, with `LuaInput` from the package lua, `AppInfoLite` from app info, `KeyResolution` from the key step |
| `ensure_entitlement` | same code as `units/entitlement.rs` (move the shared part into `engine/`) |
| `resolve_keys` | `keys-rs::resolve` (A1); `attach_flag_key` -> `keys-rs::attach_flag_key` |
| `run_depot` | `dlm-rs` / `depotdownloader-rs` engine choice, same as today's `units/dlm.rs`; keep `--engine`, `--connections` |
| `tally` | census of depot files on disk (Python `fetch._census`) |
| `checkpoint_completed` / `checkpoint_mark` | same file and format as Python (`fetch._checkpoint_read` / `_checkpoint_mark`) |
| `write_record` | build record written by Python `fetch` (`_write_record` route); reuse `library-rs` helpers |
| `write_library_entry` | `library-rs` (`seed_library.jsonl` style) |
| `probe_depotdownloader` | `depotdownloader-rs::status` / `install_all` |

If A1 or A2 is not merged yet, still write the adapter against the API asked
for in their briefs, and keep the host behind a small trait so the rest can
be tested. Report every signature mismatch you find back to that helper.

## Step 2: wire the units

Follow `zakuro_cli.py` exactly for text, JSON and exit codes:

- `fetch.rs`: `_fetch_options` (`4469`), `_appids_from` (`4525`), `cmd_get`
  (`4563`), `_raw_depot_text` (`4600`), `cmd_getraw` (`4619`), `_auto_step` /
  `cmd_auto` (`4685` / `4708`). Use `fetch_rs::port::{run, run_raw}` with the
  host, `emit` for `--json` events, and a cancel closure for the web job.
- `plan.rs`: `cmd_plan` / `describe_plan` (`4846` / `4882`) with
  `planner::build_plan` and the app info step.
- Remove the `original`/stub messages only when the path really works.

## Step 3: checks and merge

- `rust/app` and each touched crate: `cargo fmt --check` (or `cargo fmt`),
  `cargo test --offline`, `cargo clippy --offline --all-targets -- -D warnings`.
- The 90/90 CLI replay must stay green. Do not edit recorded cases.
- `plan-rs` tests must stay green (8 today).
- Merge order: A1, A2, then this core, B, C, D, E, F. Resolve
  `rust/app/Cargo.toml` conflicts by keeping every helper's needed crate.
- After a merge, run that helper's lane checks again on `master` and run
  `rust-anything diff` / `gate` on the lifted crates. Run `python
  rust/tools/cleansafe.py` before and after. Never stage `rust/audit.jsonl`.
- Refresh docs, then `rust-anything map . --write` for `rust/PORT_MAP.md`.

## Live checks (only on this machine, real services)

- `zaku plan 730`, `zaku get 730 --dry-run`, `zaku getraw 730 --depots
  730:1 --dry-run`, `zaku auto 730 --dry-run`.
- One real small download once `get` runs, then compare the folder and the
  record with the Python result.
- Web: `zaku web`, then **Download** from the page for one free app.

## Rules

- No real network in tests. Never edit a Python original, recorded
  `cases.jsonl`, or another helper's fixtures. Never run `rust-anything
  enable` / `lift`, never run `obligations waive` / `attest`.
- Commit subject imperative, at most two sentences of body, no AI or
  `Co-Authored-By` footer. The integrator pushes `master`; helpers push only
  their own branch.

## Report

For each merge: branch, commit number, checks run and results, conflicts
resolved, and the live command output you saw.
