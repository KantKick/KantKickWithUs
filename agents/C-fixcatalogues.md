# Agent C: fix catalogues (gamefixes, ryuufixes, linkfixes)

You are a Rust porting agent on the zaku project. The project is a Python tool
being ported to pure Rust. The Python originals are the spec. Never edit a
`*.py` file.

Repo: the zaku repo root on your machine (Git Bash on Windows). This brief uses paths relative to that root, unless shown in full.
Read first: `rust/RULES.md`, `rust/MAP.md`, `rust/PORT_MAP.md` (sections for
`gamefixes.py`, `ryuufixes.py`, `linkfixes.py`, `fixrecord.py`).

Workspace: create your own worktree from `origin/master` on branch
`agent/c-fixcatalogues` (see `agents/README.md`).

## Your lane

- `rust/gamefixes-rs`, `rust/ryuufixes-rs`, `rust/linkfixes-rs`
- `rust/app/src/units/fixrecord.rs`
- `rust/app/Cargo.toml` (add the three crates)
- Do not edit other units, other crates, Python files, or recorded cases.

## The problem

The crates have only the JSON parsers. The HTTP catalogue and download
functions were kept in Python, and the app unit `fixrecord.rs` refuses every
live mode:

`the fix catalogue needs the live lua.tools service, which this build cannot fetch`

That refusal also breaks the web page's **Find a game** search box, because
`/api/fixes` runs `zaku fixes <game> --<source> --json --dry-run`.

## Task

1. Add `ureq = { version = "3", default-features = false, features =
   ["native-tls"] }` to the three crates and port the missing functions,
   with the same URLs, headers, status rules and error text as Python:
   - `gamefixes.py`: `env_token`, `is_guest` (if not ported), `_get`,
     `listings`, `fixes`, `find_game`, `resolve`, `download`.
   - `ryuufixes.py`: `_get`, `listings`, `for_appid`, `_credential_headers`,
     `check`, `_refusal_note`, `request_url`, `request`, `fetch`.
   - `linkfixes.py`: `_get`, `listings`, `for_name`, `for_buildid`,
     `file_url`, `fetch`.
   Make the HTTP call injectable (callback or trait) so unit tests run
   offline. Reuse the existing `parse_catalogue` / `parse` / `describe`
   functions; keep their tests green.
2. Wire `rust/app/src/units/fixrecord.rs` following `zakuro_cli.py`:
   `cmd_fixes` (`3202`), `_fetch_one_fix` (`2891`), `_ryuu_for_appid`
   (`3737`), `_ryuu_request` (`3859`), `_link_for_appid` (`3950`).
   Use `fixrecord-rs` for `--applied` (already works; must stay identical),
   `fixapply-rs` and `fixrecord-rs` for apply/record, `dlm-rs` or the
   crate fetch functions for downloads. `--ryuu-request` now really sends the
   request instead of leaving the "no HTTP client is wired" message.
3. `fixes <appid>` default (lua.tools), `--ryuu`, `--hvauto`, `--crakfiles`,
   `--search`, `--tag`, `--fetch`, `--dry-run`, `--json` must all work.

## Rules

- No real network in tests. Use fake HTTP and fixtures.
- Never edit a Python original, recorded `cases.jsonl`, or fixtures outside
  your crate. Never run `rust-anything enable` / `lift`, never run
  `obligations waive` / `attest`, never stage `rust/audit.jsonl`.
- Before and after any `rust-anything diff` or `gate`:
  `python rust/tools/cleansafe.py`.
- Git: stage only your files. Subject imperative, at most two sentences of
  body. No AI or `Co-Authored-By` footer. Commit on your branch and push with
  `git push -u origin agent/c-fixcatalogues`. Never push `master`. Never
  force-push.

## Check before you finish

- Each touched crate: `cargo fmt`, `cargo test --offline`,
  `cargo clippy --offline --all-targets -- -D warnings`.
- `rust/app`: `cargo fmt --check`, `cargo test --offline` (90/90 CLI cases
  must stay green), `cargo clippy --offline --all-targets -- -D warnings`.
- `rust-anything diff` / `gate` on the three crates.
- Live check: `zaku fixes 730 --json` (or another real app id) and the web
  search route `GET /api/fixes?game=counter-strike%202&source=lua`.

## Report

Files changed, functions ported, command outputs you saw, tests and gate
counts, anything uncertain or unfinished.
