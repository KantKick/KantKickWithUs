# Port map: zaku -> Rust

Goal: a standalone pure Rust `zaku` binary (CLI + web), with the Python tree kept on the `legacy`
branch at cutover. The plan and decisions live in `../RUST-MIGRATION.md`; rules in `RULES.md`.

## Index

- `../RUST-MIGRATION.md` - phases, scope, cutover.
- `RULES.md` - behavior rules every port keeps.
- `DECISIONS.md` + `obligations-decisions.toml` - accepted ADRs and waivers.
- `PORT_MAP.md` - generated from the crates (`rust-anything map . --write`); not hand-edited.
- `NEXT-STEPS.md` - open tasks by owner.
- `HANDOFF.md` - short handoff for a fresh session.

## State (2026-12-21)

Measured with `rust-anything map .`, `rust-anything app replay` and `rust-anything obligations
. --check` on 2026-12-21.

- **57 of 72 units have a port. 51 of 57 pass gate. 0 are switched on.**
- **5 crates fail gate** (all have full behavior match; the failed checks are harness checks):
  - `fix-rs` (52/52 behavior): `size` 50.1x (path dependencies counted), 3 recorded literals
    (`goldberg-rs`: `steam_api64.dll`; `prep-rs`: `ExeReport`, `steamclient64.dll`), `runtime`
    (`steamless-unpack-rs/src/port.rs:469` starts a program; path dependencies read like the port).
  - `autopatch-rs` (20/20): `size` 40.7x, `runtime` (same two causes).
  - `steamless-unpack-rs` (707/707): `size` 50.2x, `runtime` (same).
  - `steamstub-proxy-rs` (10/10): `size` 69.8x.
  - `crackzip-rs` (115/115): `size` 4.0x (878 code lines for 220 Python lines; needs 168 fewer or an ADR).
- **Gate-failing crates are no longer claimed as gated.** Closure leaf crates that pass gate:
  `fixapply-rs` (1536/1536), `filesyard-upload-rs` (197/197), `fetch-rs` (1098/1098),
  `ryuufixes-rs` (12/12), `fixrecord-rs` (493/493), `fixjournal-rs` (465/465), `zakurotool-rs`
  (38/38), `attribution-rs` (8/8), `fixauth-rs` (253/253), `pics-rs` (30 offline tests).
- **CLI front door**: help, version and noargs are native; `app replay` passes **53/53 at 0.0%
  fallback**.
- **Wired CLI commands (11 of 35)**: native help/version/noargs (`help_text.rs`), `describe`
  (`luatools.rs`), `upload` (`upload.rs`, hosts only), `fixes` (`fixrecord.rs`, applied only),
  `scan` (`scan.rs`), `config` (`config.rs`), `entitlement` (`entitlement.rs`), `library`
  (`library.rs`), `auth` (`auth.rs`), `fixapply` (`fixapply.rs`, dry-run and real apply),
  `archive` (`archive.rs`, no `--quiet` or `--upload`), `probe` (`probe.rs`), plus the `tui`
  refusal stub in `main.rs`. 24 commands still fall back to Python.
- `probe` and `entitlement` work after `probe-rs` and `entitlement-rs` moved their path helpers
  to native Rust (commit `fc43464`); `fixauth-rs` prints local time (commit `776ade5`); web
  credential and library routes call native crates (commit `8f5b410`).
- **`fixapply-rs` real apply and build check are fixed (2026-12-21)**: `apply_from_options`
  extracts zip members and writes the `.zaku-fixes` record with `hash_after`; `build_mismatch`
  reads `Zakuinfo.txt` / `.zaku/build.json` pins and the lua `setManifestid` pins locally.
  `from_download` fetches both slots natively (token/env, `ureq`, R2 write). Gate: 1536/1536,
  held-out on, 3.9x size under ADR-023; inputs come from `rust/fixapply-rs/make_inputs.py` (rebuilds fixtures and writes
  `fixapply_inputs.jsonl`; run it before every `record`, `diff` and `gate`).
- **No crate calls Python from its port logic**: `filesyard-upload-rs` is native in `port.rs`
  now (gate 197/197, 3.1x; held-out on). Its default `python-module` build keeps one offline test
  seam in `lib.rs` and the generated wrapper; it turns on only when
  `fixtures/offline/sitecustomize.py` patches `urllib.request`. `cdn-rs` (native
  `ureq`/`zstd`/`zip`, gate 3603/3603, 2.3x) and `luatoolsauth-rs` (native
  `ureq`/`native-tls`, gate 57/57, 2.8x) are native too. `keys-rs` is clean.
- **Web server** (`rust/app/src/web/`): 22/22 HTTP oracle cases. Stubs still return 501 or empty:
  `GET /api/jobs` returns `[]`, `POST /api/jobs/clear` returns 0 cleared, `POST
  /api/credential/test`, `/api/fixes` (lookup), and `/api/ryuu/request` say "not wired".
- **`rust/app` tests**: `cargo clippy --manifest-path rust/app/Cargo.toml --all-targets -- -D
  warnings` was clean at the last commit; 22 HTTP replay tests pass (not rerun on 2026-12-21).
- 2 Python-only units: `zaku_scratch.py` (adapter or Phase 5 rewrite) and `exe_smoke.py`
  (Phase 5 Rust integration test; the Rust test `rust/app/tests/exe_smoke.rs` exists).
- **Obligations `--check`: 2,331 block `app lift`** (2,325 with no case: export 1496, command 32,
  flag 310, env 32, error-path 455; plus 6 incomplete families). 0 attested. Not settled.
- Committed on 2026-12-21: `rust/fixapply-rs` (real apply and build check),
  `rust/filesyard-upload-rs`, `rust/cdn-rs`, `rust/luatoolsauth-rs`, `rust/app`,
  `goldberg-rs`, `crackzip-rs`, ADR-023. Do not stage `rust/audit.jsonl`.

### Closure leaf crates (gated during T3‑T5)

| Crate | Gate | Notes |
|-------|------|-------|
| `fetch-rs` | 1098/1098 | pure Rust HTTP/VDF |
| `fix-rs` | 52/52, gate failed (`size`, `literals`, `runtime`) | tiny unit |
| `fixapply-rs` | 1536/1536 | gate passed; native `from_download` (3.9x size) |
| `autopatch-rs` | 20/20, gate failed (`size`, `runtime`) | pure Rust rework |
| `goldberg-rs` | 246/246 | gate passed; `apply_proxy` handles falsy args |
| `ryuufixes-rs` | 12/12 | import‑json edit allowed |
| `steamless-unpack-rs` | 707/707, gate failed (`size`, `runtime`) | native unpacking |
| `steamstub-proxy-rs` | 10/10, gate failed (`size`) | native proxy |
| `crackzip-rs` | 115/115, gate failed (`size` 4.0x) | pure Rust rework |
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
| T4 | `fix-rs`, `fixapply-rs`, `autopatch-rs` | Pure Rust, no `py::pycall`. `fixapply-rs` gate passed (ADR-023); `fix-rs` and `autopatch-rs` fail gate (`size`, plus `literals`/`runtime`). |
| worker‑1 (T5) | `fetch-rs`, `steamless-unpack-rs`, `steamstub-proxy-rs`, `ryuufixes-rs` | Pure from the start; all gated; worker‑1 done. |
| T18 | `filesyard-upload-rs` | Gate passed (197/197). Port.rs still calls Python `urllib.request`/`urllib.error` (7 calls); **incomplete** — needs native ureq replacement before lift. `depotdownloader-rs` is clean. |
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
- `filesyard_upload.py`: run `python rust/filesyard-upload-rs/fixtures/make_fixtures.py`, set
  `PYTHONPATH=<repo>/rust/filesyard-upload-rs/fixtures/offline` before `diff` and `gate`. The stub
  patches `urllib.request`; the generated wrapper then turns on the crate's offline HTTP seam.
  Without it the port uses native `ureq` and the recorded network cases do not match.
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
- `fixapply-rs`: run `python rust/fixapply-rs/make_inputs.py` before every `record`, `diff` and
  `gate`. The apply cases write into `rust/fixapply-rs/fixtures/game_apply` and `game_apply2`.
- Obligations `--check`: 2,331 block `app lift` (2,325 no-case, 6 incomplete families; 0
  attested). Not settled. (Compare to 2,380 in the 2026‑12‑17 MAP.)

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
