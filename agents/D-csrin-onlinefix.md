# Agent D: csrin and onlinefix

You are a Rust porting agent on the zaku project. The project is a Python tool
being ported to pure Rust. The Python originals are the spec. Never edit a
`*.py` file.

Repo: the zaku repo root on your machine (Git Bash on Windows). This brief uses paths relative to that root, unless shown in full.
Read first: `rust/RULES.md`, `rust/MAP.md`, `rust/PORT_MAP.md` (sections for
`csrin.py` and `onlinefix.py`).

Workspace: create your own worktree from `origin/master` on branch
`agent/d-csrin-onlinefix` (see `agents/README.md`).

## Your lane

- `rust/csrin-rs`, `rust/onlinefix-rs`
- `rust/app/src/units/csrin.rs`, `onlinefix.rs`
- `rust/app/Cargo.toml` (only if a dependency is missing)
- Do not edit other units, other crates, Python files, or recorded cases.

## The problem

`csrin-rs` and `onlinefix-rs` have the HTML parsing, URL builders and link
helpers only. The network and action functions were kept in Python. The app
units refuse with:

- `cs.rin.ru browsing needs the live board, which this build cannot fetch`
- `searching online-fix.me needs the live site, which this build cannot fetch`

## Task

1. Add `ureq = { version = "3", default-features = false, features =
   ["native-tls"] }` to both crates and port the missing functions with the
   same URLs, headers, cookies, retry rules and error text as Python:
   - `csrin.py`: `opener`, `request`, `fetch`, `cookie`, `search`, `forum`,
     `thread` (`csrin.py:445-570`). Keep the existing parsers
     (`topic_rows`, `downloads_of`, `links_of`, `page_count`, `is_login_wall`,
     ...) and use them.
   - `onlinefix.py`: `opener`, `_request`, `fetch`, `search`, `find_archive`,
     `download`, `unpacker`, `extract`, `remove_star`, `merge`, `install`
     (`onlinefix.py:116-524`). Extraction calls the same external tools
     (`UNPACKERS`); port `unpacker`/`extract` to run those tools the same way.
   Make the HTTP call injectable (callback or trait) for offline tests.
2. Wire the app units following `zakuro_cli.py` exactly for text, JSON and
   exit codes: `cmd_csrin` (`4201`), `_csrin_get` (`4282`),
   `cmd_onlinefix` (`4152`). Downloads go through the existing `dlm-rs`
   (`run_downloads`) so engine choice (`--engine`, `--connections`) works.
   `csrin cookie` reads the cookie via `fixauth-rs` (`load_csrin`).

## Rules

- No real network in tests. Use fake HTTP, fixture HTML and temp folders.
- Never edit a Python original, recorded `cases.jsonl`, or fixtures outside
  your crate. Never run `rust-anything enable` / `lift`, never run
  `obligations waive` / `attest`, never stage `rust/audit.jsonl`.
- Before and after any `rust-anything diff` or `gate`:
  `python rust/tools/cleansafe.py`.
- Git: stage only your files. Subject imperative, at most two sentences of
  body. No AI or `Co-Authored-By` footer. Commit on your branch and push with
  `git push -u origin agent/d-csrin-onlinefix`. Never push `master`. Never
  force-push.

## Check before you finish

- Each touched crate: `cargo fmt`, `cargo test --offline`,
  `cargo clippy --offline --all-targets -- -D warnings`.
- `rust/app`: `cargo fmt --check`, `cargo test --offline` (90/90 CLI cases
  must stay green), `cargo clippy --offline --all-targets -- -D warnings`.
- `rust-anything diff` / `gate` on `csrin-rs` and `onlinefix-rs`.
- Live check (read-only): `zaku csrin search "test"` and
  `zaku onlinefix --search "test"`.

## Report

Files changed, functions ported, command outputs you saw, tests and gate
counts, anything uncertain or unfinished.
