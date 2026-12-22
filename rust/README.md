# Rust port of zaku

The Python tree at the repository root is the original. Everything under `rust/` is the
port toward one pure-Rust `zaku` binary (CLI + web) that keeps the original's output
byte-for-byte. The Python tree moves to the `legacy` branch at cutover.

## Layout

| Path | What it is |
| --- | --- |
| `app/` | The `zaku` binary: CLI dispatch, unit glue under `src/units/`, and the web server under `src/web/`. |
| `app-cases/` | Recorded CLI and HTTP cases used by `rust-anything app replay`. |
| `<name>-rs/` | One crate per original Python unit. Each has `src/port.rs`, cases, fixtures, and a `rust-anything.json` gate config. |
| `audit.jsonl` | Append-only log of every `diff` and `gate` run. |
| `MAP.md` | Port map and live state; start here. |
| `NEXT-STEPS.md` | Open tasks by owner. |
| `HANDOFF.md` | Short handoff for a fresh session. |
| `PORT_MAP.md` | Generated map of units to crates (`rust-anything map . --write`). |
| `DECISIONS.md` | Accepted ADRs for waivers and behavior choices. |
| `RULES.md` | Behavior every port must keep. |
| `CREW-SPLIT.md` | Work split per owner, with scope and cadence. |
| `AGENT-PROMPTS.md` | Rules and loop for agent workers, including the Git workflow. |
| `../RUST-MIGRATION.md` | Phases, scope, and cutover plan. |

## Build and check

Run from the repository root.

```sh
# Build the app binary
cargo build --manifest-path rust/app/Cargo.toml

# Replay the recorded CLI cases against the built binary (expects 53/53, 0.0% fallback)
rust-anything app replay . --build rust/app/target/debug/zaku.exe

# Clippy on the app
cargo clippy --manifest-path rust/app/Cargo.toml --all-targets -- -D warnings

# App tests (HTTP replay, page bytes, upload host table)
cargo test --manifest-path rust/app/Cargo.toml
```

Per-crate loop: `rust-anything rules .`, `bridge`, `brief`, `record`, write `src/port.rs`,
`cargo fmt`, `rust-anything build`, `diff`, `gate`. See `AGENT-PROMPTS.md`.

## Git workflow

- Remote: `origin` = `https://github.com/zzakuro/zaku`, branch `master`.
- Workers share one working tree. Stage only your own files. Never `git add -A`.
- Commit and push after each passed gate or finished task. Never force-push. Never amend
  a pushed commit.
- Commit messages: short imperative subject, at most two sentences of body, plain text,
  no AI/tool footers and no `Co-Authored-By` lines.
- Never commit `target/`, `_native.pyd`, `*.log`, or edited recorded cases/fixtures.

## Status (2026-12-21)

See `MAP.md`, `PORT_MAP.md`, `NEXT-STEPS.md` and `CREW-SPLIT.md` for the live figures.
Measured on 2026-12-21: 57 of 72 units are ported, 51 of 57 gates pass, 0 are switched on,
and 24 of 35 CLI commands still fall back to Python. Wired natively in
`rust/app/src/units/`: `describe`, `upload` (hosts), `fixes` (applied), `scan`, `config`,
`entitlement`, `library`, `auth`, `fixapply` (dry-run and real apply), `archive` (no `--quiet` or
`--upload`), `probe`. `app replay` passes 53/53 at 0.0% fallback.
