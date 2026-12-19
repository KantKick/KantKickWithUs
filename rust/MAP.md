# Port map: zaku -> Rust

Goal: a standalone pure Rust `zaku` binary (CLI + web), with the Python tree kept on the `legacy`
branch at cutover. The plan and decisions live in `../RUST-MIGRATION.md`; rules in `RULES.md`.

## Index

- `../RUST-MIGRATION.md` - phases, scope, cutover.
- `RULES.md` - behavior rules every port keeps.
- `DECISIONS.md` + `obligations-decisions.toml` - accepted ADRs and waivers.
- `PORT_MAP.md` - generated from the crates (`rust-anything map . --write`); not hand-edited.

## State (2026-12-18)

- All in-scope units are gated (`diff` matched, `gate` passed), except `zaku_scratch.py` and
  `exe_smoke.py`, which stay Python-only for Phase 5. 61 original units; 44 first-wave units
  plus closure leaves gated as separate crates:
  `rust/attribution-rs` (8/8 cases, 2.8x, held-out off), `rust/zakurotool-rs` (38/38 cases,
  0.4x), `rust/crackzip-rs` (115/115 behavior), `rust/fixrecord-rs` (493/493, held-out off,
  ADR-021), `rust/fixjournal-rs` (465/465, held-out off, ADR-021; reset fixtures with
  `make_inputs.py` before each gate), `rust/fetch-rs` (1098/1098), `rust/fix-rs` (52/52),
  `rust/fixapply-rs` (1514/1514), `rust/autopatch-rs` (20/20), `rust/goldberg-rs` (246/246),
  `rust/ryuufixes-rs` (12/12), `rust/steamless-unpack-rs` (707/707),
  `rust/steamstub-proxy-rs` (10/10), `rust/pics-rs` (native anonymous PICS client, 30 offline
  tests). The stock `rust-anything 5.3.1` bridge ignores the file-on-its-own path for files in a
  merged unit; use `.crew/bin/rust-anything.exe` (local patched build) for bridge.
- **CLI front door**: help, version and noargs are native (`rust/app/src/help_text.rs`,
  `rust/app/src/main.rs`); `describe` -> `luatools-rs` (`rust/app/src/units/luatools.rs`);
  `upload --hosts` -> `upload-rs` (`rust/app/src/units/upload.rs`);
  `fixes --applied` (+json) -> `fixrecord-rs`; `scan` -> `scan.rs`. `rust-anything app replay
  . --build rust/app/target/debug/zaku.exe` passes 53/53 at 0.0% fallback. `cargo clippy
  --manifest-path rust/app/Cargo.toml --all-targets -- -D warnings` is clean and the 22 HTTP
  replay tests pass.
- Wired CLI commands: native help/version/noargs (`help_text.rs`), `describe` (`luatools.rs`),
  `upload --hosts` (`upload.rs`), `fixes --applied` (`fixrecord.rs`), `scan` (`scan.rs`), and the
  `tui` refusal stub in `main.rs` (exit 2, keeps recorded help).
- `rust/app` web server exists in `rust/app/src/web/`; 22/22 HTTP oracle cases.
- 2 Python-only units: `zaku_scratch.py` (adapter or Phase 5 rewrite) and `exe_smoke.py`
  (Phase 5 Rust integration test).
- Obligations `--check`: 2,325 uncovered obligations (2,316 no-case, 6 incomplete families).
  Not settled.

### Closure leaf crates (gated during T3‑T5)

| Crate | Gate | Notes |
|-------|------|-------|
| `fetch-rs` | 1098/1098 | pure Rust HTTP/VDF |
| `fix-rs` | 52/52 | tiny unit |
| `fixapply-rs` | 1514/1514 | pure Rust rework |
| `autopatch-rs` | 20/20 | pure Rust rework |
| `goldberg-rs` | 246/246 | pure Rust rework |
| `ryuufixes-rs` | 12/12 | import‑json edit allowed |
| `steamless-unpack-rs` | 707/707 | native unpacking |
| `steamstub-proxy-rs` | 10/10 | native proxy |
| `crackzip-rs` | 115/115 | pure Rust rework |
| `fixrecord-rs` | 493/493 | held‑out off, fixture writes |
| `fixjournal-rs` | 465/465 | held‑out off, `make_inputs.py` before each gate |
| `zakurotool-rs` | 38/38 | pure Rust rework |

### In scope (4)

| Unit | State | Next step |
|------|-------|-----------|
| `attribution.py` | core file gated at `rust/attribution-rs`; the analysis unit closure leaves are all gated as separate crates; `zaku_webapp.py` and `zakuro_cli.py` are replaced by the Rust web server and CLI. | Bridge complete; attribution closure closed. |
| `ryuufixes.py` | gated at `rust/ryuufixes-rs` (12/12) after `__import__("json")` edit allowed by RUST-MIGRATION wave 4. | No further bridge work needed. |
| `zaku_scratch.py` | Python-only (`@contextmanager` + CLI main) | Keep as adapter or rewrite at Phase 5. |
| `exe_smoke.py` | Python-only (single CLI main export) | Replace with a Rust integration smoke test in Phase 5. |

### Pure-Rust rework queue

| Task | Crates | Status |
|------|--------|--------|
| T4 | `fix-rs`, `fixapply-rs`, `autopatch-rs` | Pure Rust, no `py::pycall`; port.rs shows 0 `pycall` imports; gate passed. |
| worker‑1 (T5) | `fetch-rs`, `steamless-unpack-rs`, `steamstub-proxy-rs`, `ryuufixes-rs` | Pure from the start; all gated; worker‑1 done. |
| T18 | `filesyard-upload-rs` | Port.rs still calls Python `urllib.request`/`urllib.error`; **incomplete** — needs native ureq replacement before lift. `depotdownloader-rs` is clean. |
| T20 done | `batch-rs`, `jobs-rs` | Phase ladders ported into `jobs-rs` (gate passed); `batch-rs` pure build installs them via `set_phase_lookup`; gate passed with `bar` limit-order fix. |

## Open notes

- Wave-0..4 ports stay switched off until every unit is ported, so the Python oracle keeps
  answering recordings. No `enable` during the port.
- `log.py` bridges only `quiet`/`get_sink`/`capture_sink`; the 12 kept writers/readers must move
  together at lift and it must never be enabled alone.
- `gamedirs.py` gate ran with `--held-out-cases 0`; compensated with 82/82 fresh valid-path fuzz
  cases.
- `rune.py` gate and diff need `ZAKU_RUNE_HOME` set to the repo root.
- `safepath.py` passed at 5.2x under ADR-001 with one accepted known failure; clean `C:\` test
  artifacts before diff/gate.
- `checkpoint.py` gate runs with `--held-out-cases 0`; recreate `testdata/cases` before each
  diff/gate.
- `manifest.py`: zip fixtures embed timestamps and absolute paths; a fresh `record` is needed if
  `make_manifest_testdata.py` reruns.
- `authtime.py`: cases embed absolute PE fixture paths; a fresh `record` is needed if
  `fixtures/make_fixtures.py` reruns.
- `depotkeys.py`: delete `C:\tmp\report.tar.gz` if it exists as a directory before diff/gate.
- `keys.py`: restore `%LOCALAPPDATA%`/`.local/share/zaku` cache files from
  `rust/keys-rs/fixtures/keydb_cache.json` and `manifesthub_cache.json` after every diff/gate.
- `library.py`: set `ZAKURO_LIBRARY_DIR=rust/library-rs/fixtures/data` and restore
  `fixtures/data/library.jsonl` from `fixtures/seed_library.jsonl` before every run.
- `buildinfo.py`, `fakestack.py`: run `fixtures/make_fixtures.py` before record/diff/gate.
- `steamapi.py`: run `fixtures/make_fixtures.py`, set `PYTHONPATH=rust/steamapi-rs/fixtures/offline`,
  and use `--held-out-cases 0`.
- `upload.py`: gate/diff need the committed offline stub: set
  `PYTHONPATH=<repo>/rust/upload-rs/fixtures/offline` (it answers FilesYard and matchaup.my
  from fixtures with no socket). Without it `check_token` and `liveness` make live requests and
  the gate fails 33/96 cases.
- `acf.py`, `csrin.py`, `prep.py` have hand-written trim/urlencode/radix parsing warnings; add
  parity cases or attest them for obligations.
- `attribution.py` gate runs with `--held-out-cases 0` (fixtures write files). Reset with
  `python rust/attribution-rs/fixtures/make_fixtures.py` before record/diff/gate; inputs are
  `rust/attribution-rs/inputs.jsonl` and the clock is pinned (`pinned.json`).
- `fixrecord-rs`, `fixjournal-rs`, `goldberg-rs` gate with `--held-out-cases 0` under ADR-021 because
  their write cases leave state in `C:\\.zaku-fixes` and `C:\\tmp\\report.tar.gz` between runs; reset
  that state before each record/diff/gate. `fixjournal-rs` also mutates its fixture journals: run
  `python rust/fixjournal-rs/make_inputs.py` before every diff/gate or 18 cases fail.
- `rust/fixjournal-rs` gated 465/465 after `make_inputs.py` and state cleanup; `rust/fixrecord-rs`
  gated 493/493 after deleting `C:\\.zaku-fixes`.
- `C:\tmp\report.tar.gz` must be deleted before any diff/gate (environment artifact; creates
  PermissionError 13 vs recorded Errno 2).
- Obligations `--check`: 2,325 uncovered obligations (2,316 no-case, 6 incomplete families).
  Not settled. (Compare to 2,380 in the 2026‑12‑17 MAP.)

### Gated units (44)

| Unit | Crate | Gate | Notes |
| --- | --- | --- | --- |
| `acf.py` | `rust/acf-rs` | 1837/1837 | |
| `appinfo.py` | `rust/appinfo-rs` | 2129/2129 | Python `vdf` glue for KeyValues parsing |
| `archive.py` | `rust/archive-rs` | 95/95 | |
| `authtime.py` | `rust/authtime-rs` | 481/481 | `main` kept in Python |
| `batch.py` | `rust/batch-rs` | 226/226 | |
| `buildinfo.py` | `rust/buildinfo-rs` | 37/37 | held-out off (fixture writes) |
| `cdn.py` | `rust/cdn-rs` | 3603/3603 | |
| `checkpoint.py` | `rust/checkpoint-rs` | 78/78 | ADR-002 size 4.2x; held-out off |
| `csrin.py` | `rust/csrin-rs` | 1130/1130 | |
| `depotdownloader.py` | `rust/depotdownloader-rs` | 51/51 | includes `tools.py` |
| `depotkeys.py` | `rust/depotkeys-rs` | 421/421 | positive `config.vdf` paths unreached |
| `dlm.py` | `rust/dlm-rs` | 1116/1116 | |
| `engines.py` | `rust/engines-rs` | 83/83 | |
| `entitlement.py` | `rust/entitlement-rs` | 428/428 | |
| `fakestack.py` | `rust/fakestack-rs` | 14/14 | held-out off (fixture writes) |
| `filesyard_upload.py` | `rust/filesyard-upload-rs` | 197/197 | |
| `fixauth.py` | `rust/fixauth-rs` | 253/253 | credential file 0600; never returns a value |
| `gamedirs.py` | `rust/gamedirs-rs` | 42/42 | |
| `gamefixes.py` | `rust/gamefixes-rs` | 296/296 | |
| `gmrc.py` | `rust/gmrc-rs` | 617/617 | |
| `jobs.py` | `rust/jobs-rs` | 11/11 | |
| `keys.py` | `rust/keys-rs` | 98/98 | restore cache fixtures after runs |
| `library.py` | `rust/library-rs` | 34/34 | held-out off; fixture isolation |
| `linkfixes.py` | `rust/linkfixes-rs` | 256/256 | |
| `loader/` | `rust/loader-rs` | 5/5 | includes `loader/build.py` |
| `log.py` | `rust/log-rs` | 3/3 | only quiet/get_sink/capture_sink bridged; 12 writers/readers kept |
| `luatools.py` | `rust/luatools-rs` | 725/725 | |
| `luatoolsauth.py` | `rust/luatoolsauth-rs` | 57/57 | |
| `manifest.py` | `rust/manifest-rs` | 242/242 | |
| `onlinefix.py` | `rust/onlinefix-rs` | 828/828 | |
| `parallel.py` | `rust/parallel-rs` | 1026/1026 | |
| `plan.py` | `rust/plan-rs` | 1072/1072 | |
| `prep.py` | `rust/prep-rs` | 155/155 | |
| `probe.py` | `rust/probe-rs` | 1129/1129 | |
| `probe_flag0.py` | `rust/probe-flag0-rs` | 246/246 | |
| `provider.py` | `rust/provider-rs` | 221/221 | |
| `rune.py` | `rust/rune-rs` | 1650/1650 | needs `ZAKU_RUNE_HOME` at repo root |
| `safepath.py` | `rust/safepath-rs` | 2195/2196 | ADR-001 size 5.2x; 1 user-approved known failure (temp cwd in `why_outside`) |
| `steamapi.py` | `rust/steamapi-rs` | 39/39 | offline urllib stub; held-out off |
| `steamcmd.py` | `rust/steamcmd-rs` | 496/496 | |
| `steamcmd_pics.py` | `rust/steamcmd-pics-rs` | 147/147 | |
| `upload.py` | `rust/upload-rs` | 96/96 | |
| `vdf.py` | `rust/vdf-rs` | 952/952 | |
| `verify_depot.py` | `rust/verify-depot-rs` | 763/763 | |

All gated crates are PyO3 ports with `src/port.rs`; none is switched on (`enabled=false`). Many keep
orchestration, classes, callbacks, network or CLI mains in Python; those keepers must move to Rust
or be replaced before `app lift`.

### Not ported (2)

`zaku_scratch.py` (adapter or Phase 5 rewrite) and `exe_smoke.py` (Phase 5 Rust integration
test) stay Python; all other original units are gated (see the first-wave table above and the
closure leaf crates table).
