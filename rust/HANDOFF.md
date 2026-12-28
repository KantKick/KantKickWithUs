# Handoff: zaku Rust port

State as of 2026-12-27. Start by reading `MAP.md`, `NEXT-STEPS.md`,
`CREW-SPLIT.md`, `PORT_MAP.md`, `RULES.md` and `DECISIONS.md`.

## Where the port stands

- `app lift` completed and committed. `rust/app` is now a pure Rust app;
  the Python fallback path and generated wrappers are removed.
- `rust/app` replay: 90/90 at 0.0% fallback against
  `rust/app/target/debug/zaku.exe`.
- `rust/app` `cargo test --test app_cases` passes all 90 trycmd cases.
- All unit gates pass; obligations `--check` exits 0 with no blocking items.
- `rust/app` fmt and clippy are clean.
- `rust/lift-commit.json` was cleared after the lift; the original Python
  tree is untouched.

## Notes

- `rust/app/tests/app_cases.rs` stages a temporary copy of `rust/app-cases`,
  merges the shared `files/` fixture snapshot into each case input, and maps
  `.exe` to `[EXE]` plus `[REPO]` to a wildcard for trycmd.
- The lift tool handles read-only fixture files when clearing or overwriting
  them during commit.
- Do not stage `rust/audit.jsonl`.

## Next session

Run `rust-anything app replay . --build rust/app/target/debug/zaku.exe` and
`cargo test` in `rust/app` to confirm the figures. Remaining work is optional
cleanup, documentation refresh, and user-approved decisions only.
