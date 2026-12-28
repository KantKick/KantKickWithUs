# Agent F: terminal UI, config defaults, help text

You are a Rust porting agent on the zaku project. The project is a Python tool
being ported to pure Rust. The Python originals are the spec. Never edit a
`*.py` file.

Repo: the zaku repo root on your machine (Git Bash on Windows). This brief uses paths relative to that root, unless shown in full.
Read first: `rust/RULES.md`, `rust/MAP.md`, `rust/PORT_MAP.md` (section for
`zaku_cli.py` option defaults).

Workspace: create your own worktree from `origin/master` on branch
`agent/f-tui-config` (see `agents/README.md`).

## Your lane

- new `rust/app/src/tui/` (add `mod tui;` in `main.rs`)
- `rust/app/src/main.rs` (config handling, `tui` start)
- `rust/app/src/help_text.rs`
- `rust/app/Cargo.toml` (only crates already present in the local Cargo cache;
  `cargo build --offline` must work)
- Do not edit other units, other crates, Python files, or recorded cases.

Do the three parts in this order. Commit and push after each part that passes.

## Part 1: config file defaults

`zakuro_cli.py` `load_config` (`5175-5274`), `config_home_for` (`5122`),
`config_home` (`5144`), `config_file` (`5170`) load a JSON file (`--config`,
`ZAKURO_CONFIG`, the platform config home, then local files) and apply its
values as argparse defaults. Today `rust/app/src/main.rs` only checks that
the JSON is valid and ignores the values.

- Port the lookup order and the key rules. Unknown keys and wrong value types
  follow Python's messages and exit code.
- Apply defaults to every command before unit dispatch, so command-line flags
  still win. A config value for `out`, `provider`, `os`, `branch`,
  `steamcmd`, `depotdownloader`, `max_running`, `connections`, `token`,
  `port`, `host`, `quiet`, `json` must behave exactly as in Python.
- Do not break: no config file, a missing `--config` file, invalid JSON,
  non-object JSON, and `zaku config` output. Recorded CLI cases must stay
  green.

## Part 2: help text `[..]` marks

Some `help_text.rs` strings contain `[..]` where the Python help has a path
or URL, for example `rec-home[..]zakuro-depots`, `.[..]config.json`,
`~[..].steam[..]credentials`, `` `[..]login` ``. These came from path
redaction in the recorded cases.

- Restore the exact Python help text (from `zakuro_cli.py` `build_parser` and
  the module help constants). Compare with
  `python zakuro_cli.py <command> --help` output (or the Python sources).
- Keep `--help` output otherwise byte-identical (wrapping, order, wording).
- The trycmd cases in `rust/app/tests/app_cases.rs` treat `[..]` as a
  wildcard, so a fixed text must still match. Run the test suite to confirm.

## Part 3: terminal UI (`zaku tui`)

`zaku_tui.py` is 2,020 lines and uses no external Python package (only `jobs`,
`library`, `parallel`, `zaku_webapp`). Right now `zaku tui` prints
`the terminal UI was removed; use zaku web for the browser UI` and exits 2.

- Port the screens, keys and live job view to Rust in `rust/app/src/tui/`.
  The web job manager in `rust/app/src/web/` already gives job state, cancel
  and events; reuse it (or `rust/jobs-rs`) instead of a second job model.
- Input handling on Windows and Unix without fetching new crates: use ANSI
  escapes and the standard library, or a crate that is already in the local
  Cargo cache and builds `--offline`. If neither is possible, say so in your
  report with the exact blocker before writing a half-working TUI.
- `zaku tui --help` must match Python. A terminal check is manual: run it in a
  real terminal and describe what you saw.
- If the full TUI is too large for one pass, finish Parts 1 and 2, commit and
  push, and report a concrete plan for Part 3 with the lines you did not
  finish. Do not leave broken code.

## Rules

- No real network in tests. Run `python rust/tools/cleansafe.py` before and
  after any `rust-anything diff` or `gate`.
- Never edit a Python original, recorded
  `cases.jsonl`, or fixtures outside the crate. Never run
  `rust-anything enable` / `lift`, never run `obligations waive` / `attest`,
  never stage `rust/audit.jsonl`.
- Git: stage only your files. Subject imperative, at most two sentences of
  body. No AI or `Co-Authored-By` footer. Commit on your branch and push with
  `git push -u origin agent/f-tui-config`. Never push `master`. Never
  force-push.

## Check before you finish

- `rust/app`: `cargo fmt --check`, `cargo test --offline` (90/90 CLI cases
  must stay green), `cargo clippy --offline --all-targets -- -D warnings`,
  `cargo build --offline`.
- Manual checks: `zaku --config <file> ...` for two defaults, `zaku auto
  --help` shows real paths, `zaku tui` starts (if Part 3 is done).

## Report

Files changed, tests run with results, manual outputs you saw, what is
unfinished and the exact blocker.
