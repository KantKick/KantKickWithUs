# Handoff: zaku Rust port

State as of 2026-12-21. Start by reading `MAP.md`, `NEXT-STEPS.md`,
`CREW-SPLIT.md`, `PORT_MAP.md`, `RULES.md` and `DECISIONS.md`.

## Where the port stands

- `rust/app` replay: 53/53 at 0.0% fallback.
- 57 of 72 units ported. 51 of 57 gates pass. 0 switched on.
- 5 gate failures: `fix-rs`, `autopatch-rs`, `steamless-unpack-rs`,
  `steamstub-proxy-rs`, `crackzip-rs` (behavior matches; checks `size`,
  `literals`, `runtime` fail). `goldberg-rs` passes now (246/246, held-out on).
- 11 of 35 CLI commands wired natively. 24 still fall back to Python.
- 5 web stubs remain in `rust/app/src/web/http.rs`.
- Obligations `--check`: 2,331 block `app lift` (2,325 no-case, 6 incomplete
  families; 0 attested).
- Cutover has not started.

## In progress and broken

- `fixapply-rs`: real apply, `build_mismatch` and native `from_download`
  (token/env, `ureq` HTTP fetch, R2 write) work and gate passes (1536/1536,
  3.9x size under ADR-023). Run `python rust/fixapply-rs/make_inputs.py` before
  record/diff/gate.
- `filesyard-upload-rs` is native in `port.rs` and gate passes (197/197, 3.1x,
  held-out on). Its bridge keeps an offline test seam in `lib.rs` and the
  generated wrapper; it turns on only when the offline fixture patches
  `urllib.request`. Run its diff/gate with
  `PYTHONPATH=<repo>/rust/filesyard-upload-rs/fixtures/offline` after
  `fixtures/make_fixtures.py`. `cdn-rs` and `luatoolsauth-rs` are native now.
- `fixauth-rs` keeps 4 `describe_*` functions by tool design (they read the
  environment; `rust-anything` does not record them).
- 5 crates still fail gate (see above). `crackzip-rs` is at 4.0x size (878 lines; needs 710 or fewer, or an ADR).
- Untracked `agent1-prompt.txt`. Do not stage `rust/audit.jsonl`.

## Next session

Run `rust-anything map .` and `rust-anything app replay . --build
rust/app/target/debug/zaku.exe` to confirm the figures. Then follow
`NEXT-STEPS.md` in section order. The shared docs and `rust/app` are edited
only by the coordinator. Load the `rust-anything` skill.
