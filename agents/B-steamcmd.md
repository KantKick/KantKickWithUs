# Agent B: steamcmd, PICS and the app-info commands

You are a Rust porting agent on the zaku project. The project is a Python tool
being ported to pure Rust. The Python originals are the spec. Never edit a
`*.py` file.

Repo: the zaku repo root on your machine (Git Bash on Windows). This brief uses paths relative to that root, unless shown in full.
Read first: `rust/RULES.md`, `rust/MAP.md`, `rust/PORT_MAP.md` (sections for
`steamcmd.py`, `steamcmd_pics.py`, `appinfo.py`, `depotdownloader.py`,
`verify_depot.py`).

Workspace: create your own worktree from `origin/master` on branch
`agent/b-steamcmd` (see `agents/README.md`).

## Your lane

- `rust/steamcmd-rs`, `rust/steamcmd-pics-rs`
- `rust/app/src/units/appinfo.rs`, `steamcmd.rs`, `verify_depot.rs`,
  `depotdownloader.rs`
- `rust/app/Cargo.toml` (only add the dependencies you need:
  `steamcmd-pics-rs`, `verify-depot-rs`)
- Do not edit other units, other crates, Python files, or recorded cases.

## The problem

`rust/app` is pure Rust. These commands are stubs today:

- `zaku info 730` -> `steamcmd at ... could not be run by the native port`
- `zaku app` -> prints the dry-run plan, then the same error on a real run
- `zaku licenses` -> anonymous path only; a logged-in run fails
- `zaku verify` -> always ends "not verified" (`let ok = false;`)
- `zaku depots` -> fails at app info; download path is a stub

## Task

1. Port the missing `steamcmd.py` functions into `rust/steamcmd-rs`:
   `install_dir`, `locate`, `run` (`steamcmd.py:345`: spawn process, optional
   stdin, timeout, capture stdout/stderr, `truncate`), `app_info_print`
   (`483`), `discover` (`554`), `_no_app_info_confirmed` (`566`),
   `app_update` (`604`), `installed_apps` (`848`), `licences_print` (`868`),
   `free_bytes` (`889`). Error texts (`SteamCmdMissing`, `SteamCmdRefused`)
   and the WinError 2/193 message must match Python. `ureq` is not needed
   here; only `std::process`. Make the process runner injectable for tests so
   no test starts a real steamcmd.
2. Port the missing `steamcmd_pics.py` functions
   (`fetch_text`, `fetch`, `PicsUnavailable`, `PicsRefused`) into
   `rust/steamcmd-pics-rs` with `ureq` v3 (native-tls). PICS is the fallback
   when steamcmd is missing.
3. Wire the app units, following `zakuro_cli.py` exactly for text and exit
   codes: `load_appinfo` (`317`), `print_app_summary` (`364`), `cmd_info`
   (`543`), `cmd_depots` (`898`), `cmd_app` (`1010`), `cmd_verify` (`1127`,
   with `_find_build_record` at `1069`), `licenses` (`656`).
   - `verify`: use `verify-depot-rs` (`from_package`, `check_depot`,
     `report`). Keep recorded CLI cases byte-compatible.
   - `depots`: use `depotdownloader-rs` (`build_plan`, `download_depot`,
     `download`).
   - `app` / `licenses`: use the new steamcmd functions.
   - Keep every existing `--help` text and recorded case unchanged.
4. On this machine steamcmd exists at
   `C:\Users\Mfree\.local\share\zakuro-cli\steamcmd\steamcmd.exe`, so `info
   730` must work live. Do not put real Steam credentials in any test.

## Rules

- No real network and no real steamcmd in tests. Use fake runners and fixtures.
- Never edit a Python original, recorded `cases.jsonl`, or fixtures outside
  your crate. Never run `rust-anything enable` / `lift`, never run
  `obligations waive` / `attest`, never stage `rust/audit.jsonl`.
- Before and after any `rust-anything diff` or `gate`:
  `python rust/tools/cleansafe.py`.
- Git: stage only your files. Subject imperative, at most two sentences of
  body. No AI or `Co-Authored-By` footer. Commit on your branch and push with
  `git push -u origin agent/b-steamcmd`. Never push `master`. Never force-push.

## Check before you finish

- Each touched crate: `cargo fmt`, `cargo test --offline`,
  `cargo clippy --offline --all-targets -- -D warnings`.
- `rust/app`: `cargo fmt --check`, `cargo test --offline` (90/90 CLI cases
  must stay green), `cargo clippy --offline --all-targets -- -D warnings`.
- `rust-anything diff` / `gate` on `steamcmd-rs` and `steamcmd-pics-rs`.

## Report

Files changed, functions ported, live commands you ran with their output
(`info 730`, `app --dry-run`, `licenses`, `verify --dry-run`), tests and gate
counts, anything uncertain or unfinished.
