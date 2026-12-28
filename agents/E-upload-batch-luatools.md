# Agent E: upload senders, batch worker, luatools CLI

You are a Rust porting agent on the zaku project. The project is a Python tool
being ported to pure Rust. The Python originals are the spec. Never edit a
`*.py` file.

Repo: the zaku repo root on your machine (Git Bash on Windows). This brief uses paths relative to that root, unless shown in full.
Read first: `rust/RULES.md`, `rust/MAP.md`, `rust/PORT_MAP.md` (sections for
`upload.py`, `filesyard_upload.py`, `batch.py`, `luatools.py`, `fetch.py`).

Workspace: create your own worktree from `origin/master` on branch
`agent/e-upload-batch-luatools` (see `agents/README.md`).

## Your lane

- `rust/upload-rs` (and `rust/filesyard-upload-rs` if a helper is missing)
- `rust/batch-rs`
- `rust/app/src/units/upload.rs`, `archive.rs`, `batch.rs`, `luatools.rs`
- Do not edit other units, other crates, Python files, or recorded cases.

Work in this order. Commit and push after each part that passes.

## Part 1: upload sending

`upload-rs` has the host table, `wanted`, `check_token`, `liveness` and a
`set_transport` hook. The sender was kept in Python. `upload.rs` currently
prints `<host> upload is not available in this build`.

- Port `upload.py` `_send_full`, `_send`, `_once`, `_retry_after`,
  `_multipart`, `_fields`, `_part_plan`, `_send_part`, `_in_parallel`,
  `_fileditch`, `_0807`, `_dropdrive`, `_vikingfile`, `_filesyard`,
  `_origrid`, `send` (`upload.py:126-1356`). Reuse the `filesyard-upload-rs`
  port where it already has part upload logic (`put_part`, md5, ...). Use the
  existing `set_transport` hook (or a wider one) so tests are offline.
- Wire `rust/app/src/units/upload.rs` `send()` and `archive.rs --upload`
  following `zakuro_cli.py` `cmd_upload` (`5513`) and `cmd_archive` (`5414`).
  Keep `--dry-run`, `--hosts`, `--status` and the JSON shape unchanged.

## Part 2: batch execution

`batch-rs` has `read_apps`, `human`, `bar`, `render_table`, `outcome_for`,
`summarise`. The worker was kept in Python.

- Port `batch.py` `make_worker`, `_chain_fix`, `_chain_fixes`, `_work_depots`,
  `_work_app`, `_state_word`, `_title`, `_detail`, `run`, `print_report`,
  `free_space_for` (`batch.py:263-819`). It needs the job model from `jobs.py`
  (`Job`, `JobManager`, `stream`, `stream_jobs`, ...). Check `rust/jobs-rs`
  first; if the model is missing there, port the minimum typed job state in
  `batch-rs` or `jobs-rs`, and say which you chose in your report.
- `zaku batch` reads a list and runs each app through `depots` or `app`
  (`--via`), then the optional fix chain (`--fix`, `--fixes`, ...). Keep the
  existing refusals, table format and exit codes.
- The fetch path comes from `fetch-rs`. Its `FetchHost` adapter is being
  written by the integrator in `rust/app/src/engine/`. Until that lands,
  define the small service trait your worker needs and wire the app at the
  end. Do not edit `fetch.rs`, `plan.rs` or `src/units/mod.rs`.

## Part 3: luatools CLI body

The `luatools` module functions are already ported; only the app body is a
stub (every local `.lua`/`.manifest`/`.zip` input says "needs the live
service").

- Port `cmd_luatools` (`zakuro_cli.py:1898-2346`) plus `_stage_package`,
  `_read_package_dir`, `_sidecars`, `_write_build_info`, `_estimate_total`,
  `_manifest_sidecar`, `_holds_game_files`, `_depot_fetched_nothing` into
  `rust/app/src/units/luatools.rs`, using `luatools-rs` (`read_lua`,
  `from_manifest_name`), `fetch-rs` (the same `Options` / `run` route as
  `get`), `plan-rs`, `provider-rs` and `library-rs`/`buildinfo-rs`. This part
  depends on the integrator's fetch host; if it is not merged yet, write the
  parser/staging half with unit tests and leave a clear TODO in your report.

## Rules

- No real network in tests. Use fake transport, local files, temp folders.
- Never edit a Python original, recorded `cases.jsonl`, or fixtures outside
  your crate. Never run `rust-anything enable` / `lift`, never run
  `obligations waive` / `attest`, never stage `rust/audit.jsonl`.
- Before and after any `rust-anything diff` or `gate`:
  `python rust/tools/cleansafe.py`.
- Git: stage only your files. Subject imperative, at most two sentences of
  body. No AI or `Co-Authored-By` footer. Commit on your branch and push with
  `git push -u origin agent/e-upload-batch-luatools`. Never push `master`.
  Never force-push.

## Check before you finish

- Each touched crate: `cargo fmt`, `cargo test --offline`,
  `cargo clippy --offline --all-targets -- -D warnings`.
- `rust/app`: `cargo fmt --check`, `cargo test --offline` (90/90 CLI cases
  must stay green), `cargo clippy --offline --all-targets -- -D warnings`.
- `rust-anything diff` / `gate` on `upload-rs` and `batch-rs`.
- Live check: `zaku upload <small file> --dry-run` shows the plan, and one
  real anonymous upload to a host from `zaku upload --hosts` returns a URL.

## Report

For each part: files changed, functions ported, commands you ran with output,
tests and gate counts, what is unfinished and what it waits on.
