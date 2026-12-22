# Crew split: finish the zaku Rust port (5 workers)

State at split (2026-12-18): 57 of 72 units ported, 56 of 57 gates passed,
0 switched on, 30 of 35 CLI commands still answered by Python, `app lift` not started.

Read `AGENT-PROMPTS.md` "Common rules for every agent" and its "Git workflow" section
first. It applies to every worker below: commit and push your own files to GitHub
(`origin`, branch `master`) when a unit's gate passes, no `enable`/`wire`/`lift`, no edits
to Python originals, no live network, `cleansafe.py` around every `diff`/`gate`, reset
fixtures per the `MAP.md` note, report non-default flags. Shared docs (`rust/*.md`,
`rust/*.toml`, `RUST-MIGRATION.md`) are edited only by the coordinator (Buffy).

Git workflow for every owner:

- One shared working tree. Stage only the files you changed (`git add <paths>`); never
  `git add -A` or `git add .`. Do not stage `rust/audit.jsonl`.
- Commit subject: short imperative sentence. Body: at most two sentences. Plain text only;
  no AI, tool or `Co-Authored-By` footers.
- Push with `git push origin master` after each passed gate or finished task. If rejected,
  never force-push; rebase only on a clean tree or report to the coordinator.
- Never commit `target/`, `_native.pyd`, `*.log`, or edited cases/fixtures. Never amend a
  pushed commit. Report the commit SHA in your task note.

Each crate below has exactly one owner. Do not edit another owner's crates or
`rust/app` files outside your scope.

## Owner 0 — Buffy (coordinator, wiring and lift)

Scope: `rust/app/src/{main.rs,cli.rs,help_text.rs,original.rs,units/**}`,
`rust/app/Cargo.toml`, `rust/app/tests/**` (non-web), `rust/*.md`, `rust/*.toml`,
`RUST-MIGRATION.md`.

1. Wire the remaining 30 CLI subcommands into `rust/app/src/units/**`, in waves as
   crates are ready: read/download (`info`, `search`, `plan`, `get`, `getraw`,
   `luatools`, `auto`, `provider`, `entitlement`, `verify`, `harvest`, `owned`,
   `batch`, `app`, `depots`, `licenses`), patch (`scan` done, `fix`, `fixapply`,
   `crack`, `archive`, `autopatch`, `fixes`, `tools`), and fixes/auth
   (`library`, `config`, `auth`, `csrin`, `download`, `onlinefix`, `upload`, `probe`).
2. Replace `exe_smoke.py` with a Rust integration smoke test in `rust/app/tests/`.
3. Run `app replay` after each wave. Keep 53/53 at 0.0% fallback.
4. Settle obligations (`rust-anything obligations --check`); add ADRs only for real
   waivers, never for missing parity.
5. Final cutover: `enable` every unit, `app lift`, replay + web tests, then the
   `legacy` branch and Python removal from `master`.

## Owner 1 — Gate closure and upload/fixes lane (worker-1)

Crates: `filesyard-upload-rs`, `upload-rs`, `fixauth-rs`, `luatoolsauth-rs`,
`csrin-rs`, `onlinefix-rs`, `gamefixes-rs`, `ryuufixes-rs`, `linkfixes-rs`,
`fixapply-rs`, `fixrecord-rs`, `fixjournal-rs`.

1. **First:** `rust/filesyard-upload-rs` — replace the Python `urllib` call in
   `src/port.rs` with native `ureq` (T18), then `diff` and `gate`. This is the only
   un-gated unit (previous gate failed on `size`).
2. Remove remaining Python keepers (`py::pycall` / `Python::with_gil`) in the
   upload/fix crates so they link without Python: fixauth file store, upload hosts,
   csrin/onlinefix fetch loops, fixapply/fixrecord/fixjournal write paths.
3. Report any case count change after rework; do not edit recorded cases.

Done when: filesyard gate passes, all 12 crates build with default-features=false
and no Python imports.

## Owner 2 — Download data plane and orchestration lane (worker-2)

Crates: `fetch-rs`, `cdn-rs`, `gmrc-rs`, `plan-rs`, `provider-rs`,
`verify-depot-rs`, `probe-rs`, `probe-flag0-rs`, `parallel-rs`, `dlm-rs`,
`batch-rs`, `jobs-rs`, `depotdownloader-rs`, `steamcmd-rs`, `steamcmd-pics-rs`,
`pics-rs`, `entitlement-rs`, `keys-rs`, `depotkeys-rs`, `archive-rs`, `steamapi-rs`.

1. Port the kept orchestration into Rust: `fetch.run_one` / `fetch_package` /
   `run_raw`, `dlm.run`, `depotdownloader.run` and `tools` install path, HTTP with
   `ureq`+`rustls` instead of Python `urllib`. External engines (DepotDownloader,
   steamcmd, 7z) stay subprocesses.
2. Keep `log`, `safepath`, `vdf`, `appinfo` calls behind the Rust crates — do not
   add new Python calls.
3. Offline proof only: local stubs and committed fixtures. No live CDN/Steam calls.

Done when: every crate builds with default-features=false and no Python imports;
`diff`/`gate` stay at 100% (or the recorded known failure).

## Owner 3 — Patch core lane (worker-3)

Crates: `prep-rs`, `engines-rs`, `goldberg-rs`, `fix-rs`, `autopatch-rs`,
`steamless-unpack-rs`, `steamstub-proxy-rs`, `crackzip-rs`, `loader-rs`,
`fakestack-rs`.

1. Move the kept patch logic into Rust: `goldberg.apply/verify/apply_proxy`
   (restore stays byte-identical), `fix.apply`, `autopatch.apply`, `crackzip.build`,
   `archive.build`, `fixapply` callers, `loader` build gate.
2. Keep Windows-only work behind `cfg(windows)` with the current refusal wording;
   everything must compile on Linux and macOS.
3. Prove `--restore` is byte-identical with hash fixtures before/after.

Done when: all 10 crates build with default-features=false and no Python imports.

## Owner 4 — Foundation formats, web, and shared helpers (worker-4)

Crates: `safepath-rs`, `vdf-rs`, `acf-rs`, `appinfo-rs`, `manifest-rs`,
`luatools-rs`, `log-rs`, `checkpoint-rs`, `gamedirs-rs`, `library-rs`,
`buildinfo-rs`, `attribution-rs`, `authtime-rs`, `rune-rs`, `zakurotool-rs`.
Also: `rust/app/src/web/**` and `rust/app/tests/web*` only.

1. Move the kept foundation code to Rust: `log`'s 12 writers/readers, `appinfo`
   VDF glue, `rune` loaders, `library.data_dir`, `attribution` writes.
2. Optional but valuable: extract the shared path/encoding helper crate requested
   by ADR-001/002 so `safepath`/`checkpoint` drop under 3x.
3. Web: keep 22/22 HTTP oracle cases green, prove embedded `index.html` is
   byte-identical to `static/index.html`, and add coverage for the routes the CLI
   wiring will call.

Done when: all 15 crates build with default-features=false and no Python imports;
web tests green.

## Coordinator progress (2026-12-21)

Wired natively in `rust/app/src/units/` (fallback kept for uncovered options),
11 of 35 CLI commands: `describe`, `upload` (hosts), `fixes` (applied), `scan`,
`config`, `entitlement`, `library`, `auth`, `fixapply` (dry-run only), `archive`
(no `--quiet` or `--upload`), `probe`. `tui` stays a refusal stub in `main.rs`.
New shared helpers in `rust/app/src/units/common.rs`. New integration test
`rust/app/tests/exe_smoke.rs` replaces `exe_smoke.py` for the Rust binary;
`app replay` passes 53/53 at 0.0% fallback.

Done since the 2026-12-18 split:

- **worker-1 / `fixapply-rs`**: real apply extracts zip members and writes the
  record with `hash_after`; `build_mismatch` compares the folder build pins with
  the lua pins (2026-12-21). Gate 1536/1536 with held-out on; 21 inputs from
  `make_inputs.py`; size allowance ADR-023. The app glue answers non-dry-run
  natively.

- **worker-2 / `probe-rs`, `entitlement-rs`**: Python path helpers replaced with
  native Rust (`fc43464`); `probe` and `entitlement` are wired (`c91e2a8`,
  `cbef445`).
- **worker-1 / `fixauth-rs`**: `format_local_time` now prints local time
  (`776ade5`).
- **web**: credential and library routes call native crates (`8f5b410`).
- **filesyard-upload-rs** and **fixapply-rs** gates pass.
- **worker-1 / `cdn-rs`, `luatoolsauth-rs`**: Python `urllib`/`lzma`/`zipfile`/
  `log`/`compression.zstd` replaced with native `ureq`, `zstd`, `zip` and
  `native-tls`; gates pass (`3603/3603` at 2.3x, `57/57` at 2.8x) and both build
  with `--no-default-features`.
- **worker-1 / `filesyard-upload-rs`**: port logic is fully native; gate passes
  `197/197` at 3.1x with held-out on. The bridge keeps an offline test seam in
  `lib.rs` and the wrapper, active only when the fixture patches
  `urllib.request`.

Open blockers:

- **worker-1 / `fixapply-rs`**: `from_download` is native now (token/env,
  `ureq` HTTP, R2 write); gate 1536/1536, 3.9x size under ADR-023.
- **worker-1 / `fixauth-rs`**: `describe_ryuu_key`, `describe_hubcap_key`,
  `describe_upload_token`, `describe_csrin` are still kept in Python.
- **worker-2 / `provider-rs`**: `lib.rs` does not compile with
  `default-features = false` while `ToPy::into_py` is called unconditionally.
- **worker-3**: 5 crates fail gate: `fix-rs`, `autopatch-rs`,
  `steamless-unpack-rs`, `steamstub-proxy-rs`, `crackzip-rs`. All match
  behavior; the failures are `size`, `literals` and `runtime`. `goldberg-rs`
  passes now (246/246, held-out on); `crackzip-rs` is at 4.0x size (878 lines;
  needs 710 or fewer, or an ADR).
- **coordinator / web**: `GET /api/jobs`, `POST /api/jobs/clear`,
  `POST /api/credential/test`, `GET /api/fixes` lookup and `POST
  /api/ryuu/request` are still stubs.

Obligations `--check`: 2,331 block `app lift` (2,325 no-case, 6 incomplete
families). 0 attested.

## Order and handoff

1. All owners start immediately; worker-1 `fixapply-rs` `from_download` is done.
2. Coordinator wires a command once its crate compiles without Python.
3. Each owner reports per crate: pure-Rust yes/no, `diff` and `gate` counts,
   non-default flags, changed files, blockers with exact error text.
4. Any case count drop, new known failure, or gate-setting change goes to the
   coordinator before merge; do not accept it locally.
