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

## Coordinator progress (2026-12-18)

Wired natively in `rust/app/src/units/` (fallback kept for uncovered options):
`config`, `library`, `auth` (status text, logout), `archive` (all but `--quiet`
and `--upload`), `fixapply` (dry-run only). New shared helpers in
`rust/app/src/units/common.rs`. New integration test `rust/app/tests/exe_smoke.rs`
replaces `exe_smoke.py` for the Rust binary; `app replay` stays 53/53 at 0.0%
fallback and clippy is clean.

Blockers found in crates before they can be wired:

- **worker-2 / `probe-rs`, `entitlement-rs`**: `port.rs` calls
  `support::py_*` (`Python::attach`), so the app binary panics with
  `The Python interpreter is not initialized` when `probe` or `entitlement` runs
  without the `python-module` feature. Replace those support helpers with native
  Rust (path join/name/stem/expanduser/read_text) to unblock both commands.
- **worker-2 / `provider-rs`**: `lib.rs` does not compile with
  `default-features = false`; `ProviderInstance: ToPy` is only implemented under
  `python-module` but lib.rs calls `ToPy::into_py` unconditionally. Guard that
  call (or the impl) so the crate links without Python; then `provider` can be
  wired.
- **worker-1 / `fixapply-rs`**: `apply_from_options` never extracts files or
  writes a record on the non-dry-run path; it returns an `applied` outcome with
  `record: ""` and no files on disk. Dry-run is correct. The CLI only answers a
  dry run natively until this is fixed.
- **worker-1 / `fixauth-rs`**: `format_local_time` prints UTC instead of the
  machine's local timezone (`stored`/`expires` lines differ by the zone offset).

## Order and handoff

1. All owners start immediately; worker-1 fixes `filesyard-upload-rs` first.
2. Coordinator wires a command once its crate compiles without Python.
3. Each owner reports per crate: pure-Rust yes/no, `diff` and `gate` counts,
   non-default flags, changed files, blockers with exact error text.
4. Any case count drop, new known failure, or gate-setting change goes to the
   coordinator before merge; do not accept it locally.
