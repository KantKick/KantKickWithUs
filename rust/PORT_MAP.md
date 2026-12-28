# Port map: zaku

57 of 72 units have a Rust port; no original changed since it was recorded.

| Stage | Done | Progress |
| --- | ---: | --- |
| Ported | 57 of 72 units | `████████████████░░░░` 79% |
| Recorded | 57 of 57 ports | `████████████████████` 100% |
| Matching the original | 23 of 57 ports | `████████░░░░░░░░░░░░` 40% |
| Gate passed | 23 of 57 ports | `████████░░░░░░░░░░░░` 40% |
| Switched on | 0 of 57 ports | `░░░░░░░░░░░░░░░░░░░░` 0% |

**Next:** `appinfo.py` (recorded): diff it with `rust-anything diff rust/appinfo-rs`. 56 more ports have a next step in the table below.

## Ports

| Unit | Crate | Status | Cases | Last diff | Last gate | Next step |
| --- | --- | --- | ---: | ---: | --- | --- |
| [`acf.py`](../acf.py) | [`rust/acf-rs`](../rust/acf-rs) | gate passed | 1837 | 1837/1837 | passed | switch it on with `rust-anything enable rust/acf-rs` |
| [`appinfo.py`](../appinfo.py) | [`rust/appinfo-rs`](../rust/appinfo-rs) | recorded | 2129 | 2129/2129 (previous port) | passed (previous port) | diff it with `rust-anything diff rust/appinfo-rs` |
| [`archive.py`](../archive.py) | [`rust/archive-rs`](../rust/archive-rs) | recorded | 95 | 95/95 (previous port) | passed (previous port) | diff it with `rust-anything diff rust/archive-rs` |
| [`attribution.py`](../attribution.py) | [`rust/attribution-rs`](../rust/attribution-rs) | recorded | 8 | 8/8 (previous port) | passed (previous port) | diff it with `rust-anything diff rust/attribution-rs` |
| [`authtime.py`](../authtime.py) | [`rust/authtime-rs`](../rust/authtime-rs) | gate passed | 481 | 481/481 | passed | switch it on with `rust-anything enable rust/authtime-rs` |
| [`autopatch.py`](../autopatch.py) | [`rust/autopatch-rs`](../rust/autopatch-rs) | recorded | 20 | 20/20 (previous port) | passed (previous port) | diff it with `rust-anything diff rust/autopatch-rs` |
| [`batch.py`](../batch.py) | [`rust/batch-rs`](../rust/batch-rs) | recorded | 226 | 226/226 (previous port) | passed (previous port) | diff it with `rust-anything diff rust/batch-rs` |
| [`buildinfo.py`](../buildinfo.py) | [`rust/buildinfo-rs`](../rust/buildinfo-rs) | gate passed | 37 | 37/37 | passed | switch it on with `rust-anything enable rust/buildinfo-rs` |
| [`cdn.py`](../cdn.py) | [`rust/cdn-rs`](../rust/cdn-rs) | gate passed | 3603 | 3603/3603 | passed | switch it on with `rust-anything enable rust/cdn-rs` |
| [`checkpoint.py`](../checkpoint.py) | [`rust/checkpoint-rs`](../rust/checkpoint-rs) | gate passed | 78 | 78/78 | passed | switch it on with `rust-anything enable rust/checkpoint-rs` |
| [`crackzip.py`](../crackzip.py) | [`rust/crackzip-rs`](../rust/crackzip-rs) | recorded | 115 | 115/115 (previous port) | passed (previous port) | diff it with `rust-anything diff rust/crackzip-rs` |
| [`csrin.py`](../csrin.py) | [`rust/csrin-rs`](../rust/csrin-rs) | recorded | 1130 | 1130/1130 (previous port) | passed (previous port) | diff it with `rust-anything diff rust/csrin-rs` |
| [`depotdownloader.py`](../depotdownloader.py) | [`rust/depotdownloader-rs`](../rust/depotdownloader-rs) | recorded | 51 | 51/51 (previous port) | passed (previous port) | diff it with `rust-anything diff rust/depotdownloader-rs` |
| [`depotkeys.py`](../depotkeys.py) | [`rust/depotkeys-rs`](../rust/depotkeys-rs) | gate passed | 421 | 421/421 | passed | switch it on with `rust-anything enable rust/depotkeys-rs` |
| [`dlm.py`](../dlm.py) | [`rust/dlm-rs`](../rust/dlm-rs) | recorded | 1116 | 1116/1116 (previous port) | passed (previous port) | diff it with `rust-anything diff rust/dlm-rs` |
| [`engines.py`](../engines.py) | [`rust/engines-rs`](../rust/engines-rs) | recorded | 83 | 83/83 (previous port) | passed (previous port) | diff it with `rust-anything diff rust/engines-rs` |
| [`entitlement.py`](../entitlement.py) | [`rust/entitlement-rs`](../rust/entitlement-rs) | recorded | 428 | 428/428 (previous port) | passed (previous port) | diff it with `rust-anything diff rust/entitlement-rs` |
| [`fakestack.py`](../fakestack.py) | [`rust/fakestack-rs`](../rust/fakestack-rs) | gate passed | 14 | 14/14 | passed | switch it on with `rust-anything enable rust/fakestack-rs` |
| [`fetch.py`](../fetch.py) | [`rust/fetch-rs`](../rust/fetch-rs) | recorded | 1098 | 1098/1098 (previous port) | passed (previous port) | diff it with `rust-anything diff rust/fetch-rs` |
| [`filesyard_upload.py`](../filesyard_upload.py) | [`rust/filesyard-upload-rs`](../rust/filesyard-upload-rs) | gate passed | 197 | 197/197 | passed | switch it on with `rust-anything enable rust/filesyard-upload-rs` |
| [`fix.py`](../fix.py) | [`rust/fix-rs`](../rust/fix-rs) | recorded | 52 | 52/52 (previous port) | passed (previous port) | diff it with `rust-anything diff rust/fix-rs` |
| [`fixapply.py`](../fixapply.py) | [`rust/fixapply-rs`](../rust/fixapply-rs) | recorded | 1536 | 1536/1536 (previous port) | passed (previous port) | diff it with `rust-anything diff rust/fixapply-rs` |
| [`fixauth.py`](../fixauth.py) | [`rust/fixauth-rs`](../rust/fixauth-rs) | recorded | 253 | 253/253 (previous port) | passed (previous port) | diff it with `rust-anything diff rust/fixauth-rs` |
| [`fixjournal.py`](../fixjournal.py) | [`rust/fixjournal-rs`](../rust/fixjournal-rs) | recorded | 465 | 465/465 (previous port) | passed (previous port) | diff it with `rust-anything diff rust/fixjournal-rs` |
| [`fixrecord.py`](../fixrecord.py) | [`rust/fixrecord-rs`](../rust/fixrecord-rs) | recorded | 493 | 493/493 (previous port) | passed (previous port) | diff it with `rust-anything diff rust/fixrecord-rs` |
| [`gamedirs.py`](../gamedirs.py) | [`rust/gamedirs-rs`](../rust/gamedirs-rs) | gate passed | 42 | 42/42 | passed | switch it on with `rust-anything enable rust/gamedirs-rs` |
| [`gamefixes.py`](../gamefixes.py) | [`rust/gamefixes-rs`](../rust/gamefixes-rs) | gate passed | 296 | 296/296 | passed | switch it on with `rust-anything enable rust/gamefixes-rs` |
| [`gmrc.py`](../gmrc.py) | [`rust/gmrc-rs`](../rust/gmrc-rs) | gate passed | 617 | 617/617 | passed | switch it on with `rust-anything enable rust/gmrc-rs` |
| [`goldberg.py`](../goldberg.py) | [`rust/goldberg-rs`](../rust/goldberg-rs) | recorded | 246 | 246/246 (previous port) | passed (previous port) | diff it with `rust-anything diff rust/goldberg-rs` |
| [`jobs.py`](../jobs.py) | [`rust/jobs-rs`](../rust/jobs-rs) | gate passed | 11 | 11/11 | passed | switch it on with `rust-anything enable rust/jobs-rs` |
| [`keys.py`](../keys.py) | [`rust/keys-rs`](../rust/keys-rs) | gate passed | 98 | 98/98 | passed | switch it on with `rust-anything enable rust/keys-rs` |
| [`library.py`](../library.py) | [`rust/library-rs`](../rust/library-rs) | recorded | 34 | 34/34 (previous port) | passed (previous port) | diff it with `rust-anything diff rust/library-rs` |
| [`linkfixes.py`](../linkfixes.py) | [`rust/linkfixes-rs`](../rust/linkfixes-rs) | gate passed | 256 | 256/256 | passed | switch it on with `rust-anything enable rust/linkfixes-rs` |
| [`loader/`](../loader/) | [`rust/loader-rs`](../rust/loader-rs) | gate passed | 5 | 5/5 | passed | switch it on with `rust-anything enable rust/loader-rs` |
| [`log.py`](../log.py) | [`rust/log-rs`](../rust/log-rs) | gate passed | 3 | 3/3 | passed | switch it on with `rust-anything enable rust/log-rs` |
| [`luatools.py`](../luatools.py) | [`rust/luatools-rs`](../rust/luatools-rs) | recorded | 725 | 725/725 (previous port) | passed (previous port) | diff it with `rust-anything diff rust/luatools-rs` |
| [`luatoolsauth.py`](../luatoolsauth.py) | [`rust/luatoolsauth-rs`](../rust/luatoolsauth-rs) | recorded | 57 | 57/57 (previous port) | passed (previous port) | diff it with `rust-anything diff rust/luatoolsauth-rs` |
| [`manifest.py`](../manifest.py) | [`rust/manifest-rs`](../rust/manifest-rs) | gate passed | 242 | 242/242 | passed | switch it on with `rust-anything enable rust/manifest-rs` |
| [`onlinefix.py`](../onlinefix.py) | [`rust/onlinefix-rs`](../rust/onlinefix-rs) | recorded | 828 | 828/828 (previous port) | passed (previous port) | diff it with `rust-anything diff rust/onlinefix-rs` |
| [`parallel.py`](../parallel.py) | [`rust/parallel-rs`](../rust/parallel-rs) | gate passed | 1026 | 1026/1026 | passed | switch it on with `rust-anything enable rust/parallel-rs` |
| [`plan.py`](../plan.py) | [`rust/plan-rs`](../rust/plan-rs) | recorded | 1072 | 1072/1072 (previous port) | passed (previous port) | diff it with `rust-anything diff rust/plan-rs` |
| [`prep.py`](../prep.py) | [`rust/prep-rs`](../rust/prep-rs) | recorded | 155 | 155/155 (previous port) | passed (previous port) | diff it with `rust-anything diff rust/prep-rs` |
| [`probe.py`](../probe.py) | [`rust/probe-rs`](../rust/probe-rs) | recorded | 1129 | 1129/1129 (previous port) | passed (previous port) | diff it with `rust-anything diff rust/probe-rs` |
| [`probe_flag0.py`](../probe_flag0.py) | [`rust/probe-flag0-rs`](../rust/probe-flag0-rs) | gate passed | 246 | 246/246 | passed | switch it on with `rust-anything enable rust/probe-flag0-rs` |
| [`provider.py`](../provider.py) | [`rust/provider-rs`](../rust/provider-rs) | recorded | 221 | 221/221 (previous port) | passed (previous port) | diff it with `rust-anything diff rust/provider-rs` |
| [`rune.py`](../rune.py) | [`rust/rune-rs`](../rust/rune-rs) | recorded | 1650 | 1650/1650 (previous port) | passed (previous port) | diff it with `rust-anything diff rust/rune-rs` |
| [`ryuufixes.py`](../ryuufixes.py) | [`rust/ryuufixes-rs`](../rust/ryuufixes-rs) | gate passed | 12 | 12/12 | passed | switch it on with `rust-anything enable rust/ryuufixes-rs` |
| [`safepath.py`](../safepath.py) | [`rust/safepath-rs`](../rust/safepath-rs) | recorded | 2196 | 2195/2196 (previous port) | passed (previous port) | diff it with `rust-anything diff rust/safepath-rs` |
| [`steamapi.py`](../steamapi.py) | [`rust/steamapi-rs`](../rust/steamapi-rs) | recorded | 39 | 39/39 (previous port) | passed (previous port) | diff it with `rust-anything diff rust/steamapi-rs` |
| [`steamcmd.py`](../steamcmd.py) | [`rust/steamcmd-rs`](../rust/steamcmd-rs) | recorded | 496 | 496/496 (previous port) | passed (previous port) | diff it with `rust-anything diff rust/steamcmd-rs` |
| [`steamcmd_pics.py`](../steamcmd_pics.py) | [`rust/steamcmd-pics-rs`](../rust/steamcmd-pics-rs) | gate passed | 147 | 147/147 | passed | switch it on with `rust-anything enable rust/steamcmd-pics-rs` |
| [`steamless_unpack.py`](../steamless_unpack.py) | [`rust/steamless-unpack-rs`](../rust/steamless-unpack-rs) | recorded | 707 | 707/707 (previous port) | passed (previous port) | diff it with `rust-anything diff rust/steamless-unpack-rs` |
| [`steamstub_proxy.py`](../steamstub_proxy.py) | [`rust/steamstub-proxy-rs`](../rust/steamstub-proxy-rs) | recorded | 10 | 10/10 (previous port) | passed (previous port) | diff it with `rust-anything diff rust/steamstub-proxy-rs` |
| [`upload.py`](../upload.py) | [`rust/upload-rs`](../rust/upload-rs) | recorded | 96 | 96/96 (previous port) | passed (previous port) | diff it with `rust-anything diff rust/upload-rs` |
| [`vdf.py`](../vdf.py) | [`rust/vdf-rs`](../rust/vdf-rs) | gate passed | 952 | 952/952 | passed | switch it on with `rust-anything enable rust/vdf-rs` |
| [`verify_depot.py`](../verify_depot.py) | [`rust/verify-depot-rs`](../rust/verify-depot-rs) | recorded | 763 | 763/763 (previous port) | passed (previous port) | diff it with `rust-anything diff rust/verify-depot-rs` |
| [`zakurotool.py`](../zakurotool.py) | [`rust/zakurotool-rs`](../rust/zakurotool-rs) | gate passed | 38 | 38/38 | passed | switch it on with `rust-anything enable rust/zakurotool-rs` |

## Whole app

| Glue | Runs |
| --- | --- |
| `rust/app/src/units/appinfo.rs` | Rust only |
| `rust/app/src/units/archive.rs` | Rust only |
| `rust/app/src/units/auth.rs` | Rust only |
| `rust/app/src/units/autopatch.rs` | Rust only |
| `rust/app/src/units/batch.rs` | Rust only |
| `rust/app/src/units/common.rs` | Rust only |
| `rust/app/src/units/config.rs` | Rust only |
| `rust/app/src/units/crackzip.rs` | Rust only |
| `rust/app/src/units/csrin.rs` | Rust only |
| `rust/app/src/units/depotdownloader.rs` | Rust only |
| `rust/app/src/units/dlm.rs` | Rust only |
| `rust/app/src/units/entitlement.rs` | Rust only |
| `rust/app/src/units/fetch.rs` | Rust only |
| `rust/app/src/units/fix.rs` | Rust only |
| `rust/app/src/units/fixapply.rs` | Rust only |
| `rust/app/src/units/fixauth.rs` | Rust only |
| `rust/app/src/units/fixrecord.rs` | Rust only |
| `rust/app/src/units/library.rs` | Rust only |
| `rust/app/src/units/luatools.rs` | Rust only |
| `rust/app/src/units/onlinefix.rs` | Rust only |
| `rust/app/src/units/plan.rs` | Rust only |
| `rust/app/src/units/prep.rs` | Rust only |
| `rust/app/src/units/probe.rs` | Rust only |
| `rust/app/src/units/provider.rs` | Rust only |
| `rust/app/src/units/steamapi.rs` | Rust only |
| `rust/app/src/units/steamcmd.rs` | Rust only |
| `rust/app/src/units/upload.rs` | Rust only |
| `rust/app/src/units/verify_depot.rs` | Rust only |

## Not ported yet

In the order `analyze` suggests.

| Unit | Status | Lines | Exports | Readiness |
| --- | --- | ---: | ---: | ---: |
| [`convos.py`](../convos.py) | ready | 214 | 3 | 78 |
| [`cover.py`](../cover.py) | ready | 239 | 5 | 69 |
| [`aes_check.py`](../aes_check.py) | caution | 163 | 1 | 68 |
| [`manifest_check.py`](../manifest_check.py) | caution | 203 | 1 | 68 |
| [`exe_smoke.py`](../exe_smoke.py) | caution | 119 | 1 | 83 |
| [`zaku_app.py`](../zaku_app.py) | caution | 185 | 1 | 77 |
| [`zaku_scratch.py`](../zaku_scratch.py) | caution | 155 | 2 | 70 |
| [`pics_check.py`](../pics_check.py) | ready | 391 | 0 | 58 |
| [`testserver.py`](../testserver.py) | caution | 121 | 1 | 72 |
| [`prep_check.py`](../prep_check.py) | ready | 417 | 6 | 59 |
| [`textual_check.py`](../textual_check.py) | caution | 393 | 3 | 43 |
| [`fixes_check.py`](../fixes_check.py) | blocked | 13559 | 3 | 0 |
| [`selftest.py`](../selftest.py) | caution | 2408 | 3 | 0 |
| [`buildinfo_check.py`](../buildinfo_check.py) | blocked | 1706 | 0 | 0 |
| [`_redability.py`](../_redability.py) | caution | 3823 | 2 | 0 |

2 of these units have no port on purpose (2 blocked, 0 kept in the original), so 13 units are left to port:

- `fixes_check.py`: blocked, Uses dynamic code (eval, code built at runtime or computed imports)
- `buildinfo_check.py`: blocked, Uses dynamic code (eval, code built at runtime or computed imports)

## Port details

### `acf.py` in `rust/acf-rs`

- **Status:** gate passed
- **Next step:** switch it on with `rust-anything enable rust/acf-rs`
- **Source:** [`acf.py`](../acf.py)
- **Crate:** [`rust/acf-rs`](../rust/acf-rs), Python (`pyo3`): [`src/port.rs`](../rust/acf-rs/src/port.rs), [`cases.jsonl`](../rust/acf-rs/cases.jsonl), [`rust-anything.json`](../rust/acf-rs/rust-anything.json)
- **Recording:** 1837 cases, 306.2 KB
- **Original:** unchanged
- **Last diff:** 1837/1837 cases match, 2026-12-19
- **Last gate:** passed, 1837/1837 cases match, 2026-12-19
- **Speed:** not measured (`rust-anything report` measures it)
- **In Rust:** `library_roots`, `libraryfolders_path`, `acf_path`, `dumps`, `build_acf`, `write_acf`, `ensure_library_has_app`, `last_owner`, `emit_library`
- **Kept in the original:** -
- **Switched on:** no
- **Last change:** none

### `appinfo.py` in `rust/appinfo-rs`

- **Status:** recorded
- **Next step:** diff it with `rust-anything diff rust/appinfo-rs`
- **Source:** [`appinfo.py`](../appinfo.py)
- **Crate:** [`rust/appinfo-rs`](../rust/appinfo-rs), Python (`pyo3`): [`src/port.rs`](../rust/appinfo-rs/src/port.rs), [`cases.jsonl`](../rust/appinfo-rs/cases.jsonl), [`rust-anything.json`](../rust/appinfo-rs/rust-anything.json)
- **Recording:** 2129 cases, 451.3 KB
- **Original:** unchanged
- **Last diff:** 2129/2129 cases match, 2026-12-27 (previous port)
- **Last gate:** passed, 2129/2129 cases match, 2026-12-27 (previous port)
- **Speed:** not measured (`rust-anything report` measures it)
- **In Rust:** `normalize_oslist`, `parse_app_info_print`, `discover_branches`, `parse_depots`, `is_branch`, `parse_installed_depots`, `parse_shared_depots`, `parse_appmanifest`, `read_appmanifest`, `safe_segment`, `destination`, `latest_per_depot`, `plan_lines`
- **Kept in the original:** `Depot`, `AppInfo`, `DepotEntry`, `InstalledApp`
- **Switched on:** no
- **Last change:** 2026-12-28: lifted to pure Rust (25 units), replay 90/90

### `archive.py` in `rust/archive-rs`

- **Status:** recorded
- **Next step:** diff it with `rust-anything diff rust/archive-rs`
- **Source:** [`archive.py`](../archive.py)
- **Crate:** [`rust/archive-rs`](../rust/archive-rs), Python (`pyo3`): [`src/port.rs`](../rust/archive-rs/src/port.rs), [`cases.jsonl`](../rust/archive-rs/cases.jsonl), [`rust-anything.json`](../rust/archive-rs/rust-anything.json)
- **Recording:** 95 cases, 40.3 KB
- **Original:** unchanged
- **Last diff:** 95/95 cases match, 2026-12-27 (previous port)
- **Last gate:** passed, 95/95 cases match, 2026-12-27 (previous port)
- **Speed:** not measured (`rust-anything report` measures it)
- **In Rust:** `available`, `find_tool`, `output_name`, `stage_extras`, `build`
- **Kept in the original:** `ArchiverMissing`, `ExtrasError`, `Archive`
- **Switched on:** no
- **Last change:** 2026-12-28: lifted to pure Rust (25 units), replay 90/90

### `attribution.py` in `rust/attribution-rs`

- **Status:** recorded
- **Next step:** diff it with `rust-anything diff rust/attribution-rs`
- **Source:** [`attribution.py`](../attribution.py)
- **Crate:** [`rust/attribution-rs`](../rust/attribution-rs), Python (`pyo3`): [`src/port.rs`](../rust/attribution-rs/src/port.rs), [`cases.jsonl`](../rust/attribution-rs/cases.jsonl), [`rust-anything.json`](../rust/attribution-rs/rust-anything.json)
- **Recording:** 8 cases, 2.6 KB
- **Original:** unchanged
- **Last diff:** 8/8 cases match, 2026-12-22 (previous port)
- **Last gate:** passed, 8/8 cases match, 2026-12-22 (previous port)
- **Speed:** not measured (`rust-anything report` measures it)
- **In Rust:** `credit_text`, `write`
- **Kept in the original:** -
- **Switched on:** no
- **Last change:** none

### `authtime.py` in `rust/authtime-rs`

- **Status:** gate passed
- **Next step:** switch it on with `rust-anything enable rust/authtime-rs`
- **Source:** [`authtime.py`](../authtime.py)
- **Crate:** [`rust/authtime-rs`](../rust/authtime-rs), Python (`pyo3`): [`src/port.rs`](../rust/authtime-rs/src/port.rs), [`cases.jsonl`](../rust/authtime-rs/cases.jsonl), [`rust-anything.json`](../rust/authtime-rs/rust-anything.json)
- **Recording:** 481 cases, 61.2 KB
- **Original:** unchanged
- **Last diff:** 481/481 cases match, 2026-12-19
- **Last gate:** passed, 481/481 cases match, 2026-12-19
- **Speed:** not measured (`rust-anything report` measures it)
- **In Rust:** `when`, `signing_time`
- **Kept in the original:** `main`, `Malformed`
- **Switched on:** no
- **Last change:** none

### `autopatch.py` in `rust/autopatch-rs`

- **Status:** recorded
- **Next step:** diff it with `rust-anything diff rust/autopatch-rs`
- **Source:** [`autopatch.py`](../autopatch.py)
- **Crate:** [`rust/autopatch-rs`](../rust/autopatch-rs), Python (`pyo3`): [`src/port.rs`](../rust/autopatch-rs/src/port.rs), [`cases.jsonl`](../rust/autopatch-rs/cases.jsonl), [`rust-anything.json`](../rust/autopatch-rs/rust-anything.json)
- **Recording:** 20 cases, 6.4 KB
- **Original:** unchanged
- **Last diff:** 20/20 cases match, 2026-12-27 (previous port)
- **Last gate:** passed, 20/20 cases match, 2026-12-27 (previous port)
- **Speed:** not measured (`rust-anything report` measures it)
- **In Rust:** `summarise`, `many`
- **Kept in the original:** `emit_to_say`, `game`, `crack_zip`, `emit_outcome`, `main`, `Options`, `Outcome`
- **Switched on:** no
- **Last change:** 2026-12-28: lifted to pure Rust (25 units), replay 90/90

### `batch.py` in `rust/batch-rs`

- **Status:** recorded
- **Next step:** diff it with `rust-anything diff rust/batch-rs`
- **Source:** [`batch.py`](../batch.py)
- **Crate:** [`rust/batch-rs`](../rust/batch-rs), Python (`pyo3`): [`src/port.rs`](../rust/batch-rs/src/port.rs), [`cases.jsonl`](../rust/batch-rs/cases.jsonl), [`rust-anything.json`](../rust/batch-rs/rust-anything.json)
- **Recording:** 226 cases, 94.9 KB
- **Original:** unchanged
- **Last diff:** 226/226 cases match, 2026-12-27 (previous port)
- **Last gate:** passed, 226/226 cases match, 2026-12-27 (previous port)
- **Speed:** not measured (`rust-anything report` measures it)
- **In Rust:** `read_apps`, `human`, `bar`, `render_table`, `outcome_for`, `summarise`
- **Kept in the original:** `make_worker`, `run`, `print_report`, `free_space_for`, `Options`, `Outcome`, `Display`
- **Switched on:** no
- **Last change:** 2026-12-28: lifted to pure Rust (25 units), replay 90/90

### `buildinfo.py` in `rust/buildinfo-rs`

- **Status:** gate passed
- **Next step:** switch it on with `rust-anything enable rust/buildinfo-rs`
- **Source:** [`buildinfo.py`](../buildinfo.py)
- **Crate:** [`rust/buildinfo-rs`](../rust/buildinfo-rs), Python (`pyo3`): [`src/port.rs`](../rust/buildinfo-rs/src/port.rs), [`cases.jsonl`](../rust/buildinfo-rs/cases.jsonl), [`rust-anything.json`](../rust/buildinfo-rs/rust-anything.json)
- **Recording:** 37 cases, 28.3 KB
- **Original:** unchanged
- **Last diff:** 37/37 cases match, 2026-12-19
- **Last gate:** passed, 37/37 cases match, 2026-12-19
- **Speed:** not measured (`rust-anything report` measures it)
- **In Rust:** `render`, `path_for`, `json_path_for`, `write`, `read`, `find_depots`
- **Kept in the original:** `now`, `DepotEntry`, `Record`
- **Switched on:** no
- **Last change:** none

### `cdn.py` in `rust/cdn-rs`

- **Status:** gate passed
- **Next step:** switch it on with `rust-anything enable rust/cdn-rs`
- **Source:** [`cdn.py`](../cdn.py)
- **Crate:** [`rust/cdn-rs`](../rust/cdn-rs), Python (`pyo3`): [`src/port.rs`](../rust/cdn-rs/src/port.rs), [`cases.jsonl`](../rust/cdn-rs/cases.jsonl), [`rust-anything.json`](../rust/cdn-rs/rust-anything.json)
- **Recording:** 3603 cases, 539.1 KB
- **Original:** unchanged
- **Last diff:** 3603/3603 cases match, 2026-12-21
- **Last gate:** passed, 3603/3603 cases match, 2026-12-21
- **Speed:** not measured (`rust-anything report` measures it)
- **In Rust:** `aes_decrypt`, `unpad`, `key_from_hex`, `decrypt_filename`, `parse_retry_after`, `http_get`, `cache_dir`, `manifest_name`, `has_magic`, `fetch_manifest`, `cached_manifest`, `cache_manifest`, `decompress`, `parse_manifest`, `census_entry`, `tally`, `inspect`
- **Kept in the original:** `sections`, `read_manifest`, `Refused`, `Chunk`, `FileEntry`, `DepotResult`
- **Switched on:** no
- **Last change:** none

### `checkpoint.py` in `rust/checkpoint-rs`

- **Status:** gate passed
- **Next step:** switch it on with `rust-anything enable rust/checkpoint-rs`
- **Source:** [`checkpoint.py`](../checkpoint.py)
- **Crate:** [`rust/checkpoint-rs`](../rust/checkpoint-rs), Python (`pyo3`): [`src/port.rs`](../rust/checkpoint-rs/src/port.rs), [`cases.jsonl`](../rust/checkpoint-rs/cases.jsonl), [`rust-anything.json`](../rust/checkpoint-rs/rust-anything.json)
- **Recording:** 78 cases, 21.5 KB
- **Original:** unchanged
- **Last diff:** 78/78 cases match, 2026-12-19
- **Last gate:** passed, 78/78 cases match, 2026-12-19
- **Speed:** not measured (`rust-anything report` measures it)
- **In Rust:** `path`, `load`, `completed`, `mark`, `save`, `forget`
- **Kept in the original:** -
- **Switched on:** no
- **Last change:** none

### `crackzip.py` in `rust/crackzip-rs`

- **Status:** recorded
- **Next step:** diff it with `rust-anything diff rust/crackzip-rs`
- **Source:** [`crackzip.py`](../crackzip.py)
- **Crate:** [`rust/crackzip-rs`](../rust/crackzip-rs), Python (`pyo3`): [`src/port.rs`](../rust/crackzip-rs/src/port.rs), [`cases.jsonl`](../rust/crackzip-rs/cases.jsonl), [`rust-anything.json`](../rust/crackzip-rs/rust-anything.json)
- **Recording:** 115 cases, 51.6 KB
- **Original:** unchanged
- **Last diff:** 115/115 cases match, 2026-12-27 (previous port)
- **Last gate:** passed, 115/115 cases match, 2026-12-27 (previous port)
- **Speed:** not measured (`rust-anything report` measures it)
- **In Rust:** `collect`, `manifest`
- **Kept in the original:** `build`, `Entry`, `Crack`
- **Switched on:** no
- **Last change:** 2026-12-28: lifted to pure Rust (25 units), replay 90/90

### `csrin.py` in `rust/csrin-rs`

- **Status:** recorded
- **Next step:** diff it with `rust-anything diff rust/csrin-rs`
- **Source:** [`csrin.py`](../csrin.py)
- **Crate:** [`rust/csrin-rs`](../rust/csrin-rs), Python (`pyo3`): [`src/port.rs`](../rust/csrin-rs/src/port.rs), [`cases.jsonl`](../rust/csrin-rs/cases.jsonl), [`rust-anything.json`](../rust/csrin-rs/rust-anything.json)
- **Recording:** 1130 cases, 135.0 KB
- **Original:** unchanged
- **Last diff:** 1130/1130 cases match, 2026-12-27 (previous port)
- **Last gate:** passed, 1130/1130 cases match, 2026-12-27 (previous port)
- **Speed:** not measured (`rust-anything report` measures it)
- **In Rust:** `forum_url`, `search_url`, `topic_url`, `absolute`, `topic_id_of`, `text_of`, `anchors`, `topic_rows`, `thread_title`, `downloads_of`, `links_of`, `page_count`, `is_login_wall`, `safe_name`, `decode`
- **Kept in the original:** `opener`, `request`, `fetch`, `cookie`, `search`, `forum`, `thread`, `main`, `Refused`, `Topic`, `Download`, `Link`, `Thread`, `Search`
- **Switched on:** no
- **Last change:** 2026-12-28: lifted to pure Rust (25 units), replay 90/90

### `depotdownloader.py` in `rust/depotdownloader-rs`

- **Status:** recorded
- **Next step:** diff it with `rust-anything diff rust/depotdownloader-rs`
- **Source:** [`depotdownloader.py`](../depotdownloader.py), [`tools.py`](../tools.py)
- **Crate:** [`rust/depotdownloader-rs`](../rust/depotdownloader-rs), Python (`pyo3`): [`src/port.rs`](../rust/depotdownloader-rs/src/port.rs), [`cases.jsonl`](../rust/depotdownloader-rs/cases.jsonl), [`rust-anything.json`](../rust/depotdownloader-rs/rust-anything.json)
- **Recording:** 51 cases, 35.6 KB
- **Original:** unchanged
- **Last diff:** 51/51 cases match, 2026-12-27 (previous port)
- **Last gate:** passed, 51/51 cases match, 2026-12-27 (previous port)
- **Speed:** not measured (`rust-anything report` measures it)
- **In Rust:** `manifest_dates`, `transferred_bytes`, `redact`, `flags_in_binary`, `build_argv`, `build_plan`, `refused_a_credential`, `filtered_flags`
- **Kept in the original:** `as_callable`, `locate`, `probe_version`, `locate_any`, `dotnet_major`, `write_keys_file`, `download`, `download_depot`, `verify`, `install`, `find_extractor`, `installed_version`, `DepotDownloaderMissing`, `Version`, `DepotResult`, `steamcmd_ready`, `status`, `steamcmd_dir`, `steamcmd_installed`, `steamcmd_binary`, `install_steamcmd`, `extractall`, `steamcmd_install_dir`, `install_all`, `Status`
- **Switched on:** no
- **Last change:** 2026-12-28: lifted to pure Rust (25 units), replay 90/90

### `depotkeys.py` in `rust/depotkeys-rs`

- **Status:** gate passed
- **Next step:** switch it on with `rust-anything enable rust/depotkeys-rs`
- **Source:** [`depotkeys.py`](../depotkeys.py)
- **Crate:** [`rust/depotkeys-rs`](../rust/depotkeys-rs), Python (`pyo3`): [`src/port.rs`](../rust/depotkeys-rs/src/port.rs), [`cases.jsonl`](../rust/depotkeys-rs/cases.jsonl), [`rust-anything.json`](../rust/depotkeys-rs/rust-anything.json)
- **Recording:** 421 cases, 99.9 KB
- **Original:** unchanged
- **Last diff:** 421/421 cases match, 2026-12-15
- **Last gate:** passed, 421/421 cases match, 2026-12-15
- **Speed:** not measured (`rust-anything report` measures it)
- **In Rust:** `from_config_vdf`, `resolve`
- **Kept in the original:** `find_config_vdf`, `Resolution`
- **Switched on:** no
- **Last change:** none

### `dlm.py` in `rust/dlm-rs`

- **Status:** recorded
- **Next step:** diff it with `rust-anything diff rust/dlm-rs`
- **Source:** [`dlm.py`](../dlm.py)
- **Crate:** [`rust/dlm-rs`](../rust/dlm-rs), Python (`pyo3`): [`src/port.rs`](../rust/dlm-rs/src/port.rs), [`cases.jsonl`](../rust/dlm-rs/cases.jsonl), [`rust-anything.json`](../rust/dlm-rs/rust-anything.json)
- **Recording:** 1116 cases, 393.1 KB
- **Original:** unchanged
- **Last diff:** 1116/1116 cases match, 2026-12-27 (previous port)
- **Last gate:** passed, 1116/1116 cases match, 2026-12-27 (previous port)
- **Speed:** not measured (`rust-anything report` measures it)
- **In Rust:** `aria2_input`, `aria2_argv`, `surge_eligible`, `surge_argv`, `summarise`
- **Kept in the original:** `locate`, `available`, `choose`, `run`, `Job`, `Result`
- **Switched on:** no
- **Last change:** 2026-12-28: lifted to pure Rust (25 units), replay 90/90

### `engines.py` in `rust/engines-rs`

- **Status:** recorded
- **Next step:** diff it with `rust-anything diff rust/engines-rs`
- **Source:** [`engines.py`](../engines.py)
- **Crate:** [`rust/engines-rs`](../rust/engines-rs), Python (`pyo3`): [`src/port.rs`](../rust/engines-rs/src/port.rs), [`cases.jsonl`](../rust/engines-rs/cases.jsonl), [`rust-anything.json`](../rust/engines-rs/rust-anything.json)
- **Recording:** 83 cases, 44.1 KB
- **Original:** unchanged
- **Last diff:** 83/83 cases match, 2026-12-27 (previous port)
- **Last gate:** passed, 83/83 cases match, 2026-12-27 (previous port)
- **Speed:** not measured (`rust-anything report` measures it)
- **In Rust:** `steamless_dir`, `gbe_dir`, `proxy_dir`, `loader_dir`, `steamless_ready`, `steamless_runnable`, `gbe_ready`, `proxy_ready`, `loader_ready`, `proxy_gaps`, `proxy_unforwarded`, `proxy_unmeasurable`, `describe`
- **Kept in the original:** `Missing`
- **Switched on:** no
- **Last change:** none

### `entitlement.py` in `rust/entitlement-rs`

- **Status:** recorded
- **Next step:** diff it with `rust-anything diff rust/entitlement-rs`
- **Source:** [`entitlement.py`](../entitlement.py)
- **Crate:** [`rust/entitlement-rs`](../rust/entitlement-rs), Python (`pyo3`): [`src/port.rs`](../rust/entitlement-rs/src/port.rs), [`cases.jsonl`](../rust/entitlement-rs/cases.jsonl), [`rust-anything.json`](../rust/entitlement-rs/rust-anything.json)
- **Recording:** 428 cases, 83.7 KB
- **Original:** unchanged
- **Last diff:** 428/428 cases match, 2026-12-27 (previous port)
- **Last gate:** passed, 428/428 cases match, 2026-12-27 (previous port)
- **Speed:** not measured (`rust-anything report` measures it)
- **In Rust:** `platform_kind`, `steam_roots`, `find_steam_root`, `config_vdf`, `stplug_in`, `write_stplug_in`, `depot_key_slots`, `existing_keys`, `status`, `available`, `install`, `remove`, `ensure`
- **Kept in the original:** `env_steam_root`, `Status`
- **Switched on:** no
- **Last change:** 2026-12-28: lifted to pure Rust (25 units), replay 90/90

### `fakestack.py` in `rust/fakestack-rs`

- **Status:** gate passed
- **Next step:** switch it on with `rust-anything enable rust/fakestack-rs`
- **Source:** [`fakestack.py`](../fakestack.py)
- **Crate:** [`rust/fakestack-rs`](../rust/fakestack-rs), Python (`pyo3`): [`src/port.rs`](../rust/fakestack-rs/src/port.rs), [`cases.jsonl`](../rust/fakestack-rs/cases.jsonl), [`rust-anything.json`](../rust/fakestack-rs/rust-anything.json)
- **Recording:** 14 cases, 8.2 KB
- **Original:** unchanged
- **Last diff:** 14/14 cases match, 2026-12-16
- **Last gate:** passed, 14/14 cases match, 2026-12-16
- **Speed:** not measured (`rust-anything report` measures it)
- **In Rust:** `stack`, `app_plan`
- **Kept in the original:** `main`, `FakeStack`
- **Switched on:** no
- **Last change:** none

### `fetch.py` in `rust/fetch-rs`

- **Status:** recorded
- **Next step:** diff it with `rust-anything diff rust/fetch-rs`
- **Source:** [`fetch.py`](../fetch.py)
- **Crate:** [`rust/fetch-rs`](../rust/fetch-rs), Python (`pyo3`): [`src/port.rs`](../rust/fetch-rs/src/port.rs), [`cases.jsonl`](../rust/fetch-rs/cases.jsonl), [`rust-anything.json`](../rust/fetch-rs/rust-anything.json)
- **Recording:** 1098 cases, 446.1 KB
- **Original:** unchanged
- **Last diff:** 1098/1098 cases match, 2026-12-27 (previous port)
- **Last gate:** passed, 1098/1098 cases match, 2026-12-27 (previous port)
- **Speed:** not measured (`rust-anything report` measures it)
- **In Rust:** `build`, `fetch_manifest`, `summarise`, `human`, `thread_limit`, `parse_raw_depots`
- **Kept in the original:** `manifest_listing`, `run_one`, `env_connections`, `log_event`, `run_raw`, `Options`, `Outcome`, `free_bytes`, `run_log`, `resolve_appid`, `fetch_package`, `run`
- **Switched on:** no
- **Last change:** 2026-12-28: lifted to pure Rust (25 units), replay 90/90

### `filesyard_upload.py` in `rust/filesyard-upload-rs`

- **Status:** gate passed
- **Next step:** switch it on with `rust-anything enable rust/filesyard-upload-rs`
- **Source:** [`filesyard_upload.py`](../filesyard_upload.py)
- **Crate:** [`rust/filesyard-upload-rs`](../rust/filesyard-upload-rs), Python (`pyo3`): [`src/port.rs`](../rust/filesyard-upload-rs/src/port.rs), [`cases.jsonl`](../rust/filesyard-upload-rs/cases.jsonl), [`rust-anything.json`](../rust/filesyard-upload-rs/rust-anything.json)
- **Recording:** 197 cases, 58.9 KB
- **Original:** unchanged
- **Last diff:** 197/197 cases match, 2026-12-21
- **Last gate:** passed, 197/197 cases match, 2026-12-21
- **Speed:** not measured (`rust-anything report` measures it)
- **In Rust:** `api`, `checked_url`, `put_part`, `md5_hex`, `human`, `verify_stored_parts`
- **Kept in the original:** `main`, `ApiError`, `Fatal`
- **Switched on:** no
- **Last change:** none

### `fix.py` in `rust/fix-rs`

- **Status:** recorded
- **Next step:** diff it with `rust-anything diff rust/fix-rs`
- **Source:** [`fix.py`](../fix.py)
- **Crate:** [`rust/fix-rs`](../rust/fix-rs), Python (`pyo3`): [`src/port.rs`](../rust/fix-rs/src/port.rs), [`cases.jsonl`](../rust/fix-rs/cases.jsonl), [`rust-anything.json`](../rust/fix-rs/rust-anything.json)
- **Recording:** 52 cases, 17.8 KB
- **Original:** unchanged
- **Last diff:** 52/52 cases match, 2026-12-27 (previous port)
- **Last gate:** passed, 52/52 cases match, 2026-12-27 (previous port)
- **Speed:** not measured (`rust-anything report` measures it)
- **In Rust:** `join_and`, `plan_for`, `suggested_command`, `summarise`, `submit_many`, `many`
- **Kept in the original:** `game`, `Options`, `Outcome`
- **Switched on:** no
- **Last change:** 2026-12-28: lifted to pure Rust (25 units), replay 90/90

### `fixapply.py` in `rust/fixapply-rs`

- **Status:** recorded
- **Next step:** diff it with `rust-anything diff rust/fixapply-rs`
- **Source:** [`fixapply.py`](../fixapply.py)
- **Crate:** [`rust/fixapply-rs`](../rust/fixapply-rs), Python (`pyo3`): [`src/port.rs`](../rust/fixapply-rs/src/port.rs), [`cases.jsonl`](../rust/fixapply-rs/cases.jsonl), [`rust-anything.json`](../rust/fixapply-rs/rust-anything.json)
- **Recording:** 1536 cases, 544.2 KB
- **Original:** unchanged
- **Last diff:** 1536/1536 cases match, 2026-12-27 (previous port)
- **Last gate:** passed, 1536/1536 cases match, 2026-12-27 (previous port)
- **Speed:** not measured (`rust-anything report` measures it)
- **In Rust:** `plan`, `steam_api_members`, `build_mismatch`, `apply`, `apply_zip`, `manifest_slot_name`, `from_download`, `summarise`
- **Kept in the original:** `Options`, `Outcome`, `Refused`, `Member`
- **Switched on:** no
- **Last change:** 2026-12-28: lifted to pure Rust (25 units), replay 90/90

### `fixauth.py` in `rust/fixauth-rs`

- **Status:** recorded
- **Next step:** diff it with `rust-anything diff rust/fixauth-rs`
- **Source:** [`fixauth.py`](../fixauth.py)
- **Crate:** [`rust/fixauth-rs`](../rust/fixauth-rs), Python (`pyo3`): [`src/port.rs`](../rust/fixauth-rs/src/port.rs), [`cases.jsonl`](../rust/fixauth-rs/cases.jsonl), [`rust-anything.json`](../rust/fixauth-rs/rust-anything.json)
- **Recording:** 253 cases, 84.1 KB
- **Original:** unchanged
- **Last diff:** 253/253 cases match, 2026-12-27 (previous port)
- **Last gate:** passed, 253/253 cases match, 2026-12-27 (previous port)
- **Speed:** not measured (`rust-anything report` measures it)
- **In Rust:** `session_path`, `store`, `load`, `logout`, `describe`, `describe_text`, `ryuu_key_path`, `store_ryuu_key`, `load_ryuu_key`, `drop_ryuu_key`, `describe_ryuu_key_text`, `hubcap_key_path`, `store_hubcap_key`, `load_hubcap_key`, `drop_hubcap_key`, `upload_token_path`, `store_upload_token`, `load_upload_token`, `drop_upload_token`, `csrin_cookie_path`, `store_csrin`, `load_csrin`, `drop_csrin`, `lua_session_path`, `store_lua`, `load_lua`, `lua_token_path`, `store_lua_token`, `load_lua_token`, `drop_lua_token`, `describe_lua_token`, `drop_lua`, `describe_lua`, `describe_lua_text`
- **Kept in the original:** `ryuu_key`, `describe_ryuu_key`, `hubcap_key`, `describe_hubcap_key`, `upload_token`, `describe_upload_token`, `csrin_cookie`, `describe_csrin`, `lua_token`, `Session`
- **Switched on:** no
- **Last change:** 2026-12-28: lifted to pure Rust (25 units), replay 90/90

### `fixjournal.py` in `rust/fixjournal-rs`

- **Status:** recorded
- **Next step:** diff it with `rust-anything diff rust/fixjournal-rs`
- **Source:** [`fixjournal.py`](../fixjournal.py)
- **Crate:** [`rust/fixjournal-rs`](../rust/fixjournal-rs), Python (`pyo3`): [`src/port.rs`](../rust/fixjournal-rs/src/port.rs), [`cases.jsonl`](../rust/fixjournal-rs/cases.jsonl), [`rust-anything.json`](../rust/fixjournal-rs/rust-anything.json)
- **Recording:** 465 cases, 101.0 KB
- **Original:** unchanged
- **Last diff:** 465/465 cases match, 2026-12-22 (previous port)
- **Last gate:** passed, 465/465 cases match, 2026-12-22 (previous port)
- **Speed:** not measured (`rust-anything report` measures it)
- **In Rust:** `tool_version`, `hash_file`, `state`, `path_for`, `read`, `write`, `note_replacement`, `replacements`, `forget`, `join_and`, `foreign_findings`
- **Kept in the original:** `record`, `zakuro_store_path`
- **Switched on:** no
- **Last change:** none

### `fixrecord.py` in `rust/fixrecord-rs`

- **Status:** recorded
- **Next step:** diff it with `rust-anything diff rust/fixrecord-rs`
- **Source:** [`fixrecord.py`](../fixrecord.py)
- **Crate:** [`rust/fixrecord-rs`](../rust/fixrecord-rs), Python (`pyo3`): [`src/port.rs`](../rust/fixrecord-rs/src/port.rs), [`cases.jsonl`](../rust/fixrecord-rs/cases.jsonl), [`rust-anything.json`](../rust/fixrecord-rs/rust-anything.json)
- **Recording:** 493 cases, 144.5 KB
- **Original:** unchanged
- **Last diff:** 493/493 cases match, 2026-12-27 (previous port)
- **Last gate:** passed, 493/493 cases match, 2026-12-27 (previous port)
- **Speed:** not measured (`rust-anything report` measures it)
- **In Rust:** `safe_key`, `dir_for`, `path_for`, `read`, `list_all`, `state`, `applied`, `describe_one`, `write`
- **Kept in the original:** `now`, `Entry`, `Record`, `Applied`
- **Switched on:** no
- **Last change:** 2026-12-28: lifted to pure Rust (25 units), replay 90/90

### `gamedirs.py` in `rust/gamedirs-rs`

- **Status:** gate passed
- **Next step:** switch it on with `rust-anything enable rust/gamedirs-rs`
- **Source:** [`gamedirs.py`](../gamedirs.py)
- **Crate:** [`rust/gamedirs-rs`](../rust/gamedirs-rs), Python (`pyo3`): [`src/port.rs`](../rust/gamedirs-rs/src/port.rs), [`cases.jsonl`](../rust/gamedirs-rs/cases.jsonl), [`rust-anything.json`](../rust/gamedirs-rs/rust-anything.json)
- **Recording:** 42 cases, 37.6 KB
- **Original:** unchanged
- **Last diff:** 42/42 cases match, 2026-12-19
- **Last gate:** passed, 42/42 cases match, 2026-12-19
- **Speed:** not measured (`rust-anything report` measures it)
- **In Rust:** `read_list`, `under`
- **Kept in the original:** `resolve`, `Listed`
- **Switched on:** no
- **Last change:** none

### `gamefixes.py` in `rust/gamefixes-rs`

- **Status:** gate passed
- **Next step:** switch it on with `rust-anything enable rust/gamefixes-rs`
- **Source:** [`gamefixes.py`](../gamefixes.py)
- **Crate:** [`rust/gamefixes-rs`](../rust/gamefixes-rs), Python (`pyo3`): [`src/port.rs`](../rust/gamefixes-rs/src/port.rs), [`cases.jsonl`](../rust/gamefixes-rs/cases.jsonl), [`rust-anything.json`](../rust/gamefixes-rs/rust-anything.json)
- **Recording:** 296 cases, 85.4 KB
- **Original:** unchanged
- **Last diff:** 296/296 cases match, 2026-12-19
- **Last gate:** passed, 296/296 cases match, 2026-12-19
- **Speed:** not measured (`rust-anything report` measures it)
- **In Rust:** `parse_catalogue`, `parse_fixes`, `describe`
- **Kept in the original:** `env_token`, `is_guest`, `listings`, `fixes`, `find_game`, `resolve`, `download`, `main`, `Unreachable`, `Tag`, `Game`, `Fix`, `Catalogue`, `Resolved`
- **Switched on:** no
- **Last change:** none

### `gmrc.py` in `rust/gmrc-rs`

- **Status:** gate passed
- **Next step:** switch it on with `rust-anything enable rust/gmrc-rs`
- **Source:** [`gmrc.py`](../gmrc.py)
- **Crate:** [`rust/gmrc-rs`](../rust/gmrc-rs), Python (`pyo3`): [`src/port.rs`](../rust/gmrc-rs/src/port.rs), [`cases.jsonl`](../rust/gmrc-rs/cases.jsonl), [`rust-anything.json`](../rust/gmrc-rs/rust-anything.json)
- **Recording:** 617 cases, 1.3 MB
- **Original:** unchanged
- **Last diff:** 617/617 cases match, 2026-12-19
- **Last gate:** passed, 617/617 cases match, 2026-12-19
- **Speed:** not measured (`rust-anything report` measures it)
- **In Rust:** `manifest_url`, `request_code`, `fetch_manifest`
- **Kept in the original:** `Service`
- **Switched on:** no
- **Last change:** none

### `goldberg.py` in `rust/goldberg-rs`

- **Status:** recorded
- **Next step:** diff it with `rust-anything diff rust/goldberg-rs`
- **Source:** [`goldberg.py`](../goldberg.py)
- **Crate:** [`rust/goldberg-rs`](../rust/goldberg-rs), Python (`pyo3`): [`src/port.rs`](../rust/goldberg-rs/src/port.rs), [`cases.jsonl`](../rust/goldberg-rs/cases.jsonl), [`rust-anything.json`](../rust/goldberg-rs/rust-anything.json)
- **Recording:** 246 cases, 87.1 KB
- **Original:** unchanged
- **Last diff:** 246/246 cases match, 2026-12-22 (previous port)
- **Last gate:** passed, 246/246 cases match, 2026-12-22 (previous port)
- **Speed:** not measured (`rust-anything report` measures it)
- **In Rust:** `app_config`, `dlc_lines`, `scan_interfaces`, `interfaces_for`, `api_dlls`, `appid_of`, `infer_appid`, `read_journal`, `apply`, `verify`, `apply_proxy`
- **Kept in the original:** `restore`, `Result`
- **Switched on:** no
- **Last change:** none

### `jobs.py` in `rust/jobs-rs`

- **Status:** gate passed
- **Next step:** switch it on with `rust-anything enable rust/jobs-rs`
- **Source:** [`jobs.py`](../jobs.py)
- **Crate:** [`rust/jobs-rs`](../rust/jobs-rs), Python (`pyo3`): [`src/port.rs`](../rust/jobs-rs/src/port.rs), [`cases.jsonl`](../rust/jobs-rs/cases.jsonl), [`rust-anything.json`](../rust/jobs-rs/rust-anything.json)
- **Recording:** 11 cases, 6.7 KB
- **Original:** unchanged
- **Last diff:** 11/11 cases match, 2026-12-19
- **Last gate:** passed, 11/11 cases match, 2026-12-19
- **Speed:** not measured (`rust-anything report` measures it)
- **In Rust:** `bind`, `current`
- **Kept in the original:** `stream`, `stream_jobs`, `unbind`, `report`, `checkpoint`, `bind_progress`, `JobCancelled`, `Job`, `JobManager`
- **Switched on:** no
- **Last change:** none

### `keys.py` in `rust/keys-rs`

- **Status:** gate passed
- **Next step:** switch it on with `rust-anything enable rust/keys-rs`
- **Source:** [`keys.py`](../keys.py)
- **Crate:** [`rust/keys-rs`](../rust/keys-rs), Python (`pyo3`): [`src/port.rs`](../rust/keys-rs/src/port.rs), [`cases.jsonl`](../rust/keys-rs/cases.jsonl), [`rust-anything.json`](../rust/keys-rs/rust-anything.json)
- **Recording:** 98 cases, 57.2 KB
- **Original:** unchanged
- **Last diff:** 98/98 cases match, 2026-12-19
- **Last gate:** passed, 98/98 cases match, 2026-12-19
- **Speed:** not measured (`rust-anything report` measures it)
- **In Rust:** `from_keys_file`, `from_lua`, `from_config_vdf`, `keydb_load`, `manifesthub_load`, `corroborate`, `resolve`, `attach_flag_key`
- **Kept in the original:** `keydb_path`, `manifesthub_path`, `Resolution`
- **Switched on:** no
- **Last change:** none

### `library.py` in `rust/library-rs`

- **Status:** recorded
- **Next step:** diff it with `rust-anything diff rust/library-rs`
- **Source:** [`library.py`](../library.py)
- **Crate:** [`rust/library-rs`](../rust/library-rs), Python (`pyo3`): [`src/port.rs`](../rust/library-rs/src/port.rs), [`cases.jsonl`](../rust/library-rs/cases.jsonl), [`rust-anything.json`](../rust/library-rs/rust-anything.json)
- **Recording:** 34 cases, 38.8 KB
- **Original:** unchanged
- **Last diff:** 34/34 cases match, 2026-12-27 (previous port)
- **Last gate:** passed, 34/34 cases match, 2026-12-27 (previous port)
- **Speed:** not measured (`rust-anything report` measures it)
- **In Rust:** `path`, `append`, `read_all`, `latest`, `history`, `note_fix`, `note_status`
- **Kept in the original:** `data_dir`, `Entry`
- **Switched on:** no
- **Last change:** 2026-12-28: lifted to pure Rust (25 units), replay 90/90

### `linkfixes.py` in `rust/linkfixes-rs`

- **Status:** gate passed
- **Next step:** switch it on with `rust-anything enable rust/linkfixes-rs`
- **Source:** [`linkfixes.py`](../linkfixes.py)
- **Crate:** [`rust/linkfixes-rs`](../rust/linkfixes-rs), Python (`pyo3`): [`src/port.rs`](../rust/linkfixes-rs/src/port.rs), [`cases.jsonl`](../rust/linkfixes-rs/cases.jsonl), [`rust-anything.json`](../rust/linkfixes-rs/rust-anything.json)
- **Recording:** 256 cases, 81.6 KB
- **Original:** unchanged
- **Last diff:** 256/256 cases match, 2026-12-19
- **Last gate:** passed, 256/256 cases match, 2026-12-19
- **Speed:** not measured (`rust-anything report` measures it)
- **In Rust:** `parse`, `file_url`, `describe`
- **Kept in the original:** `listings`, `for_name`, `for_buildid`, `fetch`, `main`, `Unreachable`, `NotFetchable`, `LinkFix`, `Entry`, `Catalogue`
- **Switched on:** no
- **Last change:** none

### `loader/` in `rust/loader-rs`

- **Status:** gate passed
- **Next step:** switch it on with `rust-anything enable rust/loader-rs`
- **Source:** [`loader/build.py`](../loader/build.py)
- **Crate:** [`rust/loader-rs`](../rust/loader-rs), Python (`pyo3`): [`src/port.rs`](../rust/loader-rs/src/port.rs), [`cases.jsonl`](../rust/loader-rs/cases.jsonl), [`rust-anything.json`](../rust/loader-rs/rust-anything.json)
- **Recording:** 5 cases, 1.4 KB
- **Original:** unchanged
- **Last diff:** 5/5 cases match, 2026-12-19
- **Last gate:** passed, 5/5 cases match, 2026-12-19
- **Speed:** not measured (`rust-anything report` measures it)
- **In Rust:** `vcvarsall`, `build`, `report`
- **Kept in the original:** `main`
- **Switched on:** no
- **Last change:** none

### `log.py` in `rust/log-rs`

- **Status:** gate passed
- **Next step:** switch it on with `rust-anything enable rust/log-rs`
- **Source:** [`log.py`](../log.py)
- **Crate:** [`rust/log-rs`](../rust/log-rs), Python (`pyo3`): [`src/port.rs`](../rust/log-rs/src/port.rs), [`cases.jsonl`](../rust/log-rs/cases.jsonl), [`rust-anything.json`](../rust/log-rs/rust-anything.json)
- **Recording:** 3 cases, 176 bytes
- **Original:** unchanged
- **Last diff:** 3/3 cases match, 2026-12-19
- **Last gate:** passed, 3/3 cases match, 2026-12-19
- **Speed:** not measured (`rust-anything report` measures it)
- **In Rust:** `quiet`, `get_sink`, `capture_sink`
- **Kept in the original:** `set_quiet`, `say`, `rule`, `elapsed`, `set_sink`, `using_sink`, `note`, `warn`, `error`, `env_int`, `env_flag`, `env_path`
- **Switched on:** no
- **Last change:** none

### `luatools.py` in `rust/luatools-rs`

- **Status:** recorded
- **Next step:** diff it with `rust-anything diff rust/luatools-rs`
- **Source:** [`luatools.py`](../luatools.py)
- **Crate:** [`rust/luatools-rs`](../rust/luatools-rs), Python (`pyo3`): [`src/port.rs`](../rust/luatools-rs/src/port.rs), [`cases.jsonl`](../rust/luatools-rs/cases.jsonl), [`rust-anything.json`](../rust/luatools-rs/rust-anything.json)
- **Recording:** 725 cases, 182.2 KB
- **Original:** unchanged
- **Last diff:** 725/725 cases match, 2026-12-27 (previous port)
- **Last gate:** passed, 725/725 cases match, 2026-12-27 (previous port)
- **Speed:** not measured (`rust-anything report` measures it)
- **In Rust:** `parse_lua`, `read_lua`, `from_manifest_name`
- **Kept in the original:** `DepotKey`, `Resolved`, `LuaPlan`
- **Switched on:** no
- **Last change:** 2026-12-28: lifted to pure Rust (25 units), replay 90/90

### `luatoolsauth.py` in `rust/luatoolsauth-rs`

- **Status:** recorded
- **Next step:** diff it with `rust-anything diff rust/luatoolsauth-rs`
- **Source:** [`luatoolsauth.py`](../luatoolsauth.py)
- **Crate:** [`rust/luatoolsauth-rs`](../rust/luatoolsauth-rs), Python (`pyo3`): [`src/port.rs`](../rust/luatoolsauth-rs/src/port.rs), [`cases.jsonl`](../rust/luatoolsauth-rs/cases.jsonl), [`rust-anything.json`](../rust/luatoolsauth-rs/rust-anything.json)
- **Recording:** 57 cases, 16.0 KB
- **Original:** unchanged
- **Last diff:** 57/57 cases match, 2026-12-21 (previous port)
- **Last gate:** passed, 57/57 cases match, 2026-12-21 (previous port)
- **Speed:** not measured (`rust-anything report` measures it)
- **In Rust:** `check_token`, `normalise_code`, `redeem_code`, `verify_magic_token`, `refresh`, `sign_in`
- **Kept in the original:** `LoginFailed`, `Session`
- **Switched on:** no
- **Last change:** none

### `manifest.py` in `rust/manifest-rs`

- **Status:** gate passed
- **Next step:** switch it on with `rust-anything enable rust/manifest-rs`
- **Source:** [`manifest.py`](../manifest.py)
- **Crate:** [`rust/manifest-rs`](../rust/manifest-rs), Python (`pyo3`): [`src/port.rs`](../rust/manifest-rs/src/port.rs), [`cases.jsonl`](../rust/manifest-rs/cases.jsonl), [`rust-anything.json`](../rust/manifest-rs/rust-anything.json)
- **Recording:** 242 cases, 80.7 KB
- **Original:** unchanged
- **Last diff:** 242/242 cases match, 2026-12-19
- **Last gate:** passed, 242/242 cases match, 2026-12-19
- **Speed:** not measured (`rust-anything report` measures it)
- **In Rust:** `unwrap_zip`, `read_from_bytes`, `read`, `matches`, `name_matches`
- **Kept in the original:** `ManifestInfo`
- **Switched on:** no
- **Last change:** none

### `onlinefix.py` in `rust/onlinefix-rs`

- **Status:** recorded
- **Next step:** diff it with `rust-anything diff rust/onlinefix-rs`
- **Source:** [`onlinefix.py`](../onlinefix.py)
- **Crate:** [`rust/onlinefix-rs`](../rust/onlinefix-rs), Python (`pyo3`): [`src/port.rs`](../rust/onlinefix-rs/src/port.rs), [`cases.jsonl`](../rust/onlinefix-rs/cases.jsonl), [`rust-anything.json`](../rust/onlinefix-rs/rust-anything.json)
- **Recording:** 828 cases, 106.7 KB
- **Original:** unchanged
- **Last diff:** 828/828 cases match, 2026-12-27 (previous port)
- **Last gate:** passed, 828/828 cases match, 2026-12-27 (previous port)
- **Speed:** not measured (`rust-anything report` measures it)
- **In Rust:** `decode`, `anchors`, `ratio`, `search_hits`, `best`, `fix_link`, `listing_links`, `applied`
- **Kept in the original:** `opener`, `fetch`, `search`, `find_archive`, `download`, `unpacker`, `extract`, `remove_star`, `merge`, `install`, `main`, `Refused`, `Hit`, `Result`
- **Switched on:** no
- **Last change:** 2026-12-28: lifted to pure Rust (25 units), replay 90/90

### `parallel.py` in `rust/parallel-rs`

- **Status:** gate passed
- **Next step:** switch it on with `rust-anything enable rust/parallel-rs`
- **Source:** [`parallel.py`](../parallel.py)
- **Crate:** [`rust/parallel-rs`](../rust/parallel-rs), Python (`pyo3`): [`src/port.rs`](../rust/parallel-rs/src/port.rs), [`cases.jsonl`](../rust/parallel-rs/cases.jsonl), [`rust-anything.json`](../rust/parallel-rs/rust-anything.json)
- **Recording:** 1026 cases, 293.0 KB
- **Original:** unchanged
- **Last diff:** 1026/1026 cases match, 2026-12-19
- **Last gate:** passed, 1026/1026 cases match, 2026-12-19
- **Speed:** not measured (`rust-anything report` measures it)
- **In Rust:** `retry_delay`, `human_rate`, `duration`, `format_progress`, `human`, `split_span`, `spans_file`, `read_spans`, `missing_spans`, `budget`, `compact_prefix`, `probe`
- **Kept in the original:** `clear_bar`, `write_spans`, `set_budget`, `fetch_parallel`, `fetch_single`, `DownloadCancelled`, `Throttled`, `RangeUnsupported`, `Progress`, `Span`
- **Switched on:** no
- **Last change:** none

### `plan.py` in `rust/plan-rs`

- **Status:** recorded
- **Next step:** diff it with `rust-anything diff rust/plan-rs`
- **Source:** [`plan.py`](../plan.py)
- **Crate:** [`rust/plan-rs`](../rust/plan-rs), Python (`pyo3`): [`src/port.rs`](../rust/plan-rs/src/port.rs), [`cases.jsonl`](../rust/plan-rs/cases.jsonl), [`rust-anything.json`](../rust/plan-rs/rust-anything.json)
- **Recording:** 1072 cases, 141.3 KB
- **Original:** unchanged
- **Last diff:** 1072/1072 cases match, 2026-12-27 (previous port)
- **Last gate:** passed, 1072/1072 cases match, 2026-12-27 (previous port)
- **Speed:** not measured (`rust-anything report` measures it)
- **In Rust:** `human_size`, `os_matches`, `os_evidence_of`, `platform_from_listing`, `classify`
- **Kept in the original:** `listing_paths`, `build_plan`, `DepotPlan`, `Plan`
- **Switched on:** no
- **Last change:** 2026-12-28: lifted to pure Rust (25 units), replay 90/90

### `prep.py` in `rust/prep-rs`

- **Status:** recorded
- **Next step:** diff it with `rust-anything diff rust/prep-rs`
- **Source:** [`prep.py`](../prep.py)
- **Crate:** [`rust/prep-rs`](../rust/prep-rs), Python (`pyo3`): [`src/port.rs`](../rust/prep-rs/src/port.rs), [`cases.jsonl`](../rust/prep-rs/cases.jsonl), [`rust-anything.json`](../rust/prep-rs/rust-anything.json)
- **Recording:** 155 cases, 96.0 KB
- **Original:** unchanged
- **Last diff:** 155/155 cases match, 2026-12-27 (previous port)
- **Last gate:** passed, 155/155 cases match, 2026-12-27 (previous port)
- **Speed:** not measured (`rust-anything report` measures it)
- **In Rust:** `steam_dlls`, `parse_pattern`, `find_pattern`, `steam_xor`, `proxy_target`, `scan_exe`, `scan`
- **Kept in the original:** `main`, `PeError`, `StubVariant`, `Section`, `PeFile`, `ExeReport`, `Scan`
- **Switched on:** no
- **Last change:** 2026-12-28: lifted to pure Rust (25 units), replay 90/90

### `probe.py` in `rust/probe-rs`

- **Status:** recorded
- **Next step:** diff it with `rust-anything diff rust/probe-rs`
- **Source:** [`probe.py`](../probe.py)
- **Crate:** [`rust/probe-rs`](../rust/probe-rs), Python (`pyo3`): [`src/port.rs`](../rust/probe-rs/src/port.rs), [`cases.jsonl`](../rust/probe-rs/cases.jsonl), [`rust-anything.json`](../rust/probe-rs/rust-anything.json)
- **Recording:** 1129 cases, 200.4 KB
- **Original:** unchanged
- **Last diff:** 1129/1129 cases match, 2026-12-27 (previous port)
- **Last gate:** passed, 1129/1129 cases match, 2026-12-27 (previous port)
- **Speed:** not measured (`rust-anything report` measures it)
- **In Rust:** `find_steamapps`, `read_installed`, `unreadable`, `manifest_for_folder`, `probe_folder`, `steam_root`, `find_stplugin`, `stplugin_plan`, `cached_manifest_paths`, `depotcache_manifests`
- **Kept in the original:** `Found`
- **Switched on:** no
- **Last change:** 2026-12-28: lifted to pure Rust (25 units), replay 90/90

### `probe_flag0.py` in `rust/probe-flag0-rs`

- **Status:** gate passed
- **Next step:** switch it on with `rust-anything enable rust/probe-flag0-rs`
- **Source:** [`probe_flag0.py`](../probe_flag0.py)
- **Crate:** [`rust/probe-flag0-rs`](../rust/probe-flag0-rs), Python (`pyo3`): [`src/port.rs`](../rust/probe-flag0-rs/src/port.rs), [`cases.jsonl`](../rust/probe-flag0-rs/cases.jsonl), [`rust-anything.json`](../rust/probe-flag0-rs/rust-anything.json)
- **Recording:** 246 cases, 1.3 MB
- **Original:** unchanged
- **Last diff:** 246/246 cases match, 2026-12-17
- **Last gate:** passed, 246/246 cases match, 2026-12-17
- **Speed:** not measured (`rust-anything report` measures it)
- **In Rust:** `try_key`
- **Kept in the original:** `main`
- **Switched on:** no
- **Last change:** none

### `provider.py` in `rust/provider-rs`

- **Status:** recorded
- **Next step:** diff it with `rust-anything diff rust/provider-rs`
- **Source:** [`provider.py`](../provider.py)
- **Crate:** [`rust/provider-rs`](../rust/provider-rs), Python (`pyo3`): [`src/port.rs`](../rust/provider-rs/src/port.rs), [`cases.jsonl`](../rust/provider-rs/cases.jsonl), [`rust-anything.json`](../rust/provider-rs/rust-anything.json)
- **Recording:** 221 cases, 34.6 KB
- **Original:** unchanged
- **Last diff:** 221/221 cases match, 2026-12-27 (previous port)
- **Last gate:** passed, 221/221 cases match, 2026-12-27 (previous port)
- **Speed:** not measured (`rust-anything report` measures it)
- **In Rust:** `get`, `list_providers`
- **Kept in the original:** `env_ryuu_key`, `env_hubcap_key`, `Package`, `Provider`, `ProviderUnavailable`, `Ryuu`, `Hubcap`, `Local`
- **Switched on:** no
- **Last change:** 2026-12-28: lifted to pure Rust (25 units), replay 90/90

### `rune.py` in `rust/rune-rs`

- **Status:** recorded
- **Next step:** diff it with `rust-anything diff rust/rune-rs`
- **Source:** [`rune.py`](../rune.py)
- **Crate:** [`rust/rune-rs`](../rust/rune-rs), Python (`pyo3`): [`src/port.rs`](../rust/rune-rs/src/port.rs), [`cases.jsonl`](../rust/rune-rs/cases.jsonl), [`rust-anything.json`](../rust/rune-rs/rust-anything.json)
- **Recording:** 1650 cases, 268.6 KB
- **Original:** unchanged
- **Last diff:** 1650/1650 cases match, 2026-12-19 (previous port)
- **Last gate:** passed, 1650/1650 cases match, 2026-12-19 (previous port)
- **Speed:** not measured (`rust-anything report` measures it)
- **In Rust:** `manifest_path`, `sha256`, `load`, `profile_dir`, `payload`, `verify`, `describe`, `complete`, `vendor_root`, `ready`
- **Kept in the original:** `Drift`
- **Switched on:** no
- **Last change:** none

### `ryuufixes.py` in `rust/ryuufixes-rs`

- **Status:** gate passed
- **Next step:** switch it on with `rust-anything enable rust/ryuufixes-rs`
- **Source:** [`ryuufixes.py`](../ryuufixes.py)
- **Crate:** [`rust/ryuufixes-rs`](../rust/ryuufixes-rs), Python (`pyo3`): [`src/port.rs`](../rust/ryuufixes-rs/src/port.rs), [`cases.jsonl`](../rust/ryuufixes-rs/cases.jsonl), [`rust-anything.json`](../rust/ryuufixes-rs/rust-anything.json)
- **Recording:** 12 cases, 3.2 KB
- **Original:** unchanged
- **Last diff:** 12/12 cases match, 2026-12-19
- **Last gate:** passed, 12/12 cases match, 2026-12-19
- **Speed:** not measured (`rust-anything report` measures it)
- **In Rust:** `parse_catalogue`
- **Kept in the original:** `main`, `Unreachable`, `Unauthenticated`, `RyuuFix`, `RyuuGame`, `listings`, `for_appid`, `check`, `request_url`, `request`, `fetch`
- **Switched on:** no
- **Last change:** none

### `safepath.py` in `rust/safepath-rs`

- **Status:** recorded
- **Next step:** diff it with `rust-anything diff rust/safepath-rs`
- **Source:** [`safepath.py`](../safepath.py)
- **Crate:** [`rust/safepath-rs`](../rust/safepath-rs), Python (`pyo3`): [`src/port.rs`](../rust/safepath-rs/src/port.rs), [`cases.jsonl`](../rust/safepath-rs/cases.jsonl), [`rust-anything.json`](../rust/safepath-rs/rust-anything.json)
- **Recording:** 2196 cases, 368.4 KB
- **Original:** unchanged
- **Last diff:** 2195/2196 cases match, 2026-12-22 (previous port)
- **Last gate:** passed, 2195/2196 cases match, 2026-12-22 (previous port)
- **Speed:** not measured (`rust-anything report` measures it)
- **In Rust:** `inside`, `why_outside`, `require`, `relative`, `copy`, `makedirs`, `write_text`, `write_bytes`, `remove`, `move`, `tree`
- **Kept in the original:** `Outside`
- **Switched on:** no
- **Last change:** none

### `steamapi.py` in `rust/steamapi-rs`

- **Status:** recorded
- **Next step:** diff it with `rust-anything diff rust/steamapi-rs`
- **Source:** [`steamapi.py`](../steamapi.py)
- **Crate:** [`rust/steamapi-rs`](../rust/steamapi-rs), Python (`pyo3`): [`src/port.rs`](../rust/steamapi-rs/src/port.rs), [`cases.jsonl`](../rust/steamapi-rs/cases.jsonl), [`rust-anything.json`](../rust/steamapi-rs/rust-anything.json)
- **Recording:** 39 cases, 58.4 KB
- **Original:** unchanged
- **Last diff:** 39/39 cases match, 2026-12-27 (previous port)
- **Last gate:** passed, 39/39 cases match, 2026-12-27 (previous port)
- **Speed:** not measured (`rust-anything report` measures it)
- **In Rust:** `store_app_from`, `app_details`, `dlc_ids`, `dlc_entries`, `is_valid_game_candidate`, `search`, `resolve`
- **Kept in the original:** `StoreApp`
- **Switched on:** no
- **Last change:** 2026-12-28: lifted to pure Rust (25 units), replay 90/90

### `steamcmd.py` in `rust/steamcmd-rs`

- **Status:** recorded
- **Next step:** diff it with `rust-anything diff rust/steamcmd-rs`
- **Source:** [`steamcmd.py`](../steamcmd.py)
- **Crate:** [`rust/steamcmd-rs`](../rust/steamcmd-rs), Python (`pyo3`): [`src/port.rs`](../rust/steamcmd-rs/src/port.rs), [`cases.jsonl`](../rust/steamcmd-rs/cases.jsonl), [`rust-anything.json`](../rust/steamcmd-rs/rust-anything.json)
- **Recording:** 496 cases, 49.8 KB
- **Original:** unchanged
- **Last diff:** 496/496 cases match, 2026-12-27 (previous port)
- **Last gate:** passed, 496/496 cases match, 2026-12-27 (previous port)
- **Speed:** not measured (`rust-anything report` measures it)
- **In Rust:** `truncate`, `extract_blocks`, `dir_size`
- **Kept in the original:** `install_dir`, `locate`, `run`, `app_info_print`, `discover`, `app_update`, `installed_apps`, `licences_print`, `free_bytes`, `SteamCmdMissing`, `SteamCmdRefused`, `Credentials`, `Run`, `UpdateResult`
- **Switched on:** no
- **Last change:** 2026-12-28: lifted to pure Rust (25 units), replay 90/90

### `steamcmd_pics.py` in `rust/steamcmd-pics-rs`

- **Status:** gate passed
- **Next step:** switch it on with `rust-anything enable rust/steamcmd-pics-rs`
- **Source:** [`steamcmd_pics.py`](../steamcmd_pics.py)
- **Crate:** [`rust/steamcmd-pics-rs`](../rust/steamcmd-pics-rs), Python (`pyo3`): [`src/port.rs`](../rust/steamcmd-pics-rs/src/port.rs), [`cases.jsonl`](../rust/steamcmd-pics-rs/cases.jsonl), [`rust-anything.json`](../rust/steamcmd-pics-rs/rust-anything.json)
- **Recording:** 147 cases, 23.8 KB
- **Original:** unchanged
- **Last diff:** 147/147 cases match, 2026-12-19
- **Last gate:** passed, 147/147 cases match, 2026-12-19
- **Speed:** not measured (`rust-anything report` measures it)
- **In Rust:** `available`, `render`
- **Kept in the original:** `fetch_text`, `fetch`, `PicsUnavailable`, `PicsRefused`
- **Switched on:** no
- **Last change:** none

### `steamless_unpack.py` in `rust/steamless-unpack-rs`

- **Status:** recorded
- **Next step:** diff it with `rust-anything diff rust/steamless-unpack-rs`
- **Source:** [`steamless_unpack.py`](../steamless_unpack.py)
- **Crate:** [`rust/steamless-unpack-rs`](../rust/steamless-unpack-rs), Python (`pyo3`): [`src/port.rs`](../rust/steamless-unpack-rs/src/port.rs), [`cases.jsonl`](../rust/steamless-unpack-rs/cases.jsonl), [`rust-anything.json`](../rust/steamless-unpack-rs/rust-anything.json)
- **Recording:** 707 cases, 138.6 KB
- **Original:** unchanged
- **Last diff:** 707/707 cases match, 2026-12-27 (previous port)
- **Last gate:** passed, 707/707 cases match, 2026-12-27 (previous port)
- **Speed:** not measured (`rust-anything report` measures it)
- **In Rust:** `not_packed`, `output_path`, `local_path`, `unpack`, `unpack_directory`
- **Kept in the original:** `restore`, `main`, `Result`
- **Switched on:** no
- **Last change:** none

### `steamstub_proxy.py` in `rust/steamstub-proxy-rs`

- **Status:** recorded
- **Next step:** diff it with `rust-anything diff rust/steamstub-proxy-rs`
- **Source:** [`steamstub_proxy.py`](../steamstub_proxy.py)
- **Crate:** [`rust/steamstub-proxy-rs`](../rust/steamstub-proxy-rs), Python (`pyo3`): [`src/port.rs`](../rust/steamstub-proxy-rs/src/port.rs), [`cases.jsonl`](../rust/steamstub-proxy-rs/cases.jsonl), [`rust-anything.json`](../rust/steamstub-proxy-rs/rust-anything.json)
- **Recording:** 10 cases, 794 bytes
- **Original:** unchanged
- **Last diff:** 10/10 cases match, 2026-12-22 (previous port)
- **Last gate:** passed, 10/10 cases match, 2026-12-22 (previous port)
- **Speed:** not measured (`rust-anything report` measures it)
- **In Rust:** `bitness`
- **Kept in the original:** `deploy`, `Result`
- **Switched on:** no
- **Last change:** none

### `upload.py` in `rust/upload-rs`

- **Status:** recorded
- **Next step:** diff it with `rust-anything diff rust/upload-rs`
- **Source:** [`upload.py`](../upload.py)
- **Crate:** [`rust/upload-rs`](../rust/upload-rs), Python (`pyo3`): [`src/port.rs`](../rust/upload-rs/src/port.rs), [`cases.jsonl`](../rust/upload-rs/cases.jsonl), [`rust-anything.json`](../rust/upload-rs/rust-anything.json)
- **Recording:** 96 cases, 73.2 KB
- **Original:** unchanged
- **Last diff:** 96/96 cases match, 2026-12-27 (previous port)
- **Last gate:** passed, 96/96 cases match, 2026-12-27 (previous port)
- **Speed:** not measured (`rust-anything report` measures it)
- **In Rust:** `leading_zero_bits`, `solve`, `available`, `find`, `wanted`, `check_token`, `liveness`
- **Kept in the original:** `send`, `Refused`, `Host`, `Sent`, `Liveness`
- **Switched on:** no
- **Last change:** 2026-12-28: lifted to pure Rust (25 units), replay 90/90

### `vdf.py` in `rust/vdf-rs`

- **Status:** gate passed
- **Next step:** switch it on with `rust-anything enable rust/vdf-rs`
- **Source:** [`vdf.py`](../vdf.py)
- **Crate:** [`rust/vdf-rs`](../rust/vdf-rs), Python (`pyo3`): [`src/port.rs`](../rust/vdf-rs/src/port.rs), [`cases.jsonl`](../rust/vdf-rs/cases.jsonl), [`rust-anything.json`](../rust/vdf-rs/rust-anything.json)
- **Recording:** 952 cases, 134.7 KB
- **Original:** unchanged
- **Last diff:** 952/952 cases match, 2026-12-19
- **Last gate:** passed, 952/952 cases match, 2026-12-19
- **Speed:** not measured (`rust-anything report` measures it)
- **In Rust:** `loads`, `loads_blocks`, `as_int`, `as_dict`, `loads_binary`
- **Kept in the original:** `get`, `VdfError`
- **Switched on:** no
- **Last change:** none

### `verify_depot.py` in `rust/verify-depot-rs`

- **Status:** recorded
- **Next step:** diff it with `rust-anything diff rust/verify-depot-rs`
- **Source:** [`verify_depot.py`](../verify_depot.py)
- **Crate:** [`rust/verify-depot-rs`](../rust/verify-depot-rs), Python (`pyo3`): [`src/port.rs`](../rust/verify-depot-rs/src/port.rs), [`cases.jsonl`](../rust/verify-depot-rs/cases.jsonl), [`rust-anything.json`](../rust/verify-depot-rs/rust-anything.json)
- **Recording:** 763 cases, 974.4 KB
- **Original:** unchanged
- **Last diff:** 763/763 cases match, 2026-12-27 (previous port)
- **Last gate:** passed, 763/763 cases match, 2026-12-27 (previous port)
- **Speed:** not measured (`rust-anything report` measures it)
- **In Rust:** `check_depot`, `report`, `from_package`, `from_fixture`
- **Kept in the original:** `main`, `Result`
- **Switched on:** no
- **Last change:** 2026-12-28: lifted to pure Rust (25 units), replay 90/90

### `zakurotool.py` in `rust/zakurotool-rs`

- **Status:** gate passed
- **Next step:** switch it on with `rust-anything enable rust/zakurotool-rs`
- **Source:** [`zakurotool.py`](../zakurotool.py)
- **Crate:** [`rust/zakurotool-rs`](../rust/zakurotool-rs), Python (`pyo3`): [`src/port.rs`](../rust/zakurotool-rs/src/port.rs), [`cases.jsonl`](../rust/zakurotool-rs/cases.jsonl), [`rust-anything.json`](../rust/zakurotool-rs/rust-anything.json)
- **Recording:** 38 cases, 7.3 KB
- **Original:** unchanged
- **Last diff:** 38/38 cases match, 2026-12-19
- **Last gate:** passed, 38/38 cases match, 2026-12-19
- **Speed:** not measured (`rust-anything report` measures it)
- **In Rust:** `launcher_in`, `interpreter`
- **Kept in the original:** `find`, `argv_for`, `patch`, `rune_backend_args`, `verify_rune`, `note_rune_config_created`, `fixjournal_note_created`, `adopt_originals`, `fixjournal_note`, `scrub_foreign_settings`, `Missing`, `Result`
- **Switched on:** no
- **Last change:** none

Regenerate with `rust-anything map --write`. Commit this file: when the original changes upstream, the next map marks every port whose recording it outdated.
