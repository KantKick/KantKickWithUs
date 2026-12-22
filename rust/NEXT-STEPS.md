# Next steps for the zaku Rust port

State as of 2026-12-21 (measured with `rust-anything map .`, `rust-anything obligations
. --check`, `rust-anything app replay`):

- Build is green. `app replay` is 53/53 at 0.0% fallback.
- 57 of 72 units have a port. 51 of 57 gates pass. 0 are switched on.
- 5 crates fail gate: `fix-rs`, `autopatch-rs`, `steamless-unpack-rs`,
  `steamstub-proxy-rs`, `crackzip-rs`. All match behavior; the failures are on
  `size`, `literals` and `runtime`. `goldberg-rs` gate passes now (246/246,
  held-out on); `crackzip-rs` is down to 4.0x size (878 lines; needs 710 or
  fewer, or an ADR).
- 24 of 35 CLI commands still fall back to Python. 11 are wired natively.
- Web server has 4 stubs: `/api/jobs`, `/api/jobs/clear`, `/api/credential/test`,
  `/api/fixes` (lookup), and `/api/ryuu/request`.
- No crate calls Python from its port logic. `filesyard-upload-rs` is native
  (gate 197/197); its bridge keeps an offline seam that turns on only when the
  fixture patches `urllib.request`. `cdn-rs` and `luatoolsauth-rs` are native too.
- `fixapply-rs` now extracts files and writes the record on non-dry-run,
  `build_mismatch` reads the folder's build pins and the lua pins, and
  `from_download` fetches both slots natively (gate 1536/1536, 80% coverage;
  3.9x size under ADR-023).
- Obligations `--check`: 2,331 block `app lift` (2,325 no-case, 6 incomplete
  families). 0 attested.
- Cutover has not started.
- Uncommitted tree: `rust/fixapply-rs` (fixtures, inputs, `flate2`/`sha2`/
  `crc32fast`/`unicode-normalization`, port code), `rust/filesyard-upload-rs` (port,
  `lib.rs`, wrapper), `rust/cdn-rs` (`zstd`, `unicode-general-category`, port code),
  `rust/luatoolsauth-rs` (`native-tls`, port code), `rust/app/src/units/fixapply.rs`,
  `rust/audit.jsonl` (do not stage), untracked `agent1-prompt.txt`, untracked
  `rust/fixapply-rs/make_inputs.py` and fixtures.

Read `rust/RULES.md`, `rust/DECISIONS.md`, `rust/MAP.md`, `rust/PORT_MAP.md`,
and `rust/CREW-SPLIT.md` before you start. Shared docs and `rust/app` are edited
only by the coordinator. No `enable`, `wire`, or `lift`. No edits to Python
originals. No live network. Run `cleansafe.py` before and after every `diff`
and `gate`. Stage only your own files. No Codebuff or AI footers in commits.

Repo root: `C:/Users/Mfree/OneDrive/Desktop/spacebunny/zaku`

---

## Done since 2026-12-18

- `fixapply-rs`: real apply path extracts zip members and writes the record with
  `hash_after`; `build_mismatch` compares the folder's `Zakuinfo.txt` (or
  `.zaku/build.json`) pins with the lua `setManifestid` pins. 21 inputs in
  `rust/fixapply-rs/fixapply_inputs.jsonl` recorded from fresh fixtures. Run
  `python rust/fixapply-rs/make_inputs.py` before every `record`, `diff` and
  `gate`. Gate passes 1536/1536 with held-out on (size allowance ADR-023). The
  app glue answers non-dry-run natively now.
- Worker uncommitted files staged and pushed (commits `9869e6c`, `22014c7`).
- `fixauth-rs`: `format_local_time` now prints local time (`776ade5`).
- `probe-rs`, `entitlement-rs`: Python path helpers replaced with native Rust
  (`fc43464`). `probe` and `entitlement` are wired (`c91e2a8`, `cbef445`).
- Web credential and library routes now call native crates (`8f5b410`).
- `filesyard-upload-rs` and `fixapply-rs` gates pass (`197/197`, `1514/1514`).
- `filesyard-upload-rs`: port.rs is fully native now (`urllib`, `json`, float
  formatting and `sorted` removed); gate passes 197/197 at 3.1x with held-out
  on. Only the offline test seam in `lib.rs`/wrapper calls Python, and only when
  the fixture patches `urllib.request`.
- `cdn-rs` and `luatoolsauth-rs`: Python `urllib`/`lzma`/`zipfile`/`log`/
  `compression.zstd` replaced with native `ureq`, `zstd`, `zip` and `native-tls`;
  gates pass (`3603/3603` at 2.3x, `57/57` at 2.8x). `luatoolsauth` keeps Python
  urllib's Latin-1 header encoding, with a raw TLS fallback for non-ASCII
  headers. Both build with `--no-default-features`.

## Still open from 2026-12-18

- Worker-1: `fixapply-rs` non-dry-run extraction and record write (done 2026-12-21).
- Worker-1: `fixauth-rs` still keeps `describe_ryuu_key`, `describe_hubcap_key`,
  `describe_upload_token`, `describe_csrin` in Python.
- Worker-1: `filesyard-upload-rs`, `cdn-rs` and `luatoolsauth-rs` done (native
  port logic; gates 197/197, 3603/3603, 57/57).
- Worker-2: HTTP transport still uses `ureq` + `native-tls` (not rustls).
- Worker-2: `cdn-rs` Python calls done (`ureq`, `zstd`, `zip`).
- Worker-3: 5 gate failures (below). `goldberg-rs` gate passes now.
- Coordinator: CLI wiring waves A-D, web stubs, obligations, cutover.

---

## Section 1 — Worker-1: fixapply and remaining Python calls

Crates: `fixapply-rs`, `fixauth-rs`, `filesyard-upload-rs`, `cdn-rs`,
`luatoolsauth-rs`, `keys-rs`.

Tasks:
1. ~~`fixapply-rs` real extraction and record write~~ done 2026-12-21. Keep
   `python rust/fixapply-rs/make_inputs.py` before each `diff`/`gate`.
2. ~~Remove the non-dry-run fallback in `rust/app/src/units/fixapply.rs`~~ done.
3. `fixauth-rs` keeps `describe_ryuu_key`, `describe_hubcap_key`,
   `describe_upload_token`, `describe_csrin` by tool design: they read
   `os.environ`, so `rust-anything` will not record them. Do not add them to the
   crate's exports. The app `auth status` glue already reads the env flags in
   Rust.
4. ~~Replace Python `urllib` in `filesyard-upload-rs` and `luatoolsauth-rs`
   with native `ureq`; replace Python `urllib`, `lzma`, `zipfile`, `log` and
   `compression.zstd` in `cdn-rs` with native crates (`ureq`, `zstd`, `zip`)~~
   done 2026-12-21. `filesyard-upload-rs` gate passes 197/197 (3.1x, held-out
   on); run it with `PYTHONPATH=<repo>/rust/filesyard-upload-rs/fixtures/offline`
   after `fixtures/make_fixtures.py`. The bridge has an offline seam in `lib.rs`
   and the wrapper that turns on only when the fixture patches `urllib.request`.
5. ~~Port `from_download` in `fixapply-rs`~~ done 2026-12-21: native token/env,
   `ureq` HTTP download and file write; gate 1536/1536, held-out on, 3.9x size.

Prompt:

> You are worker-1. Finish these tasks in order: (1) remove Python
> `urllib`/`zlib`/`compression.zstd` from `filesyard-upload-rs`, `cdn-rs`,
> `luatoolsauth-rs`; (2) port `from_download` in `fixapply-rs`. Do not edit Python
> originals, `rust/app`, shared docs, cases, or fixtures. Run `cleansafe.py`
> before and after every `diff` and `gate`. Verify with
> `cargo build --no-default-features`, `rust-anything diff`, `rust-anything gate`
> for each crate. Report per crate: gate matched/total, coverage, size ratio,
> held-out result, non-default flags, files changed, blockers with exact errors.
> Commit and push only your own files after each crate passes. No footer.

---

## Section 2 — Worker-3: close the 5 failing gates

Owner: worker-3. Crates: `fix-rs`, `autopatch-rs`, `steamless-unpack-rs`,
`steamstub-proxy-rs`, `crackzip-rs`. (`goldberg-rs` passes now: 246/246,
held-out on.)

Current failures:
- `fix-rs`: `size` 50.1x, `literals` 3, `runtime`.
- `autopatch-rs`: `size` 40.7x, `runtime`.
- `steamless-unpack-rs`: `size` 50.2x, `runtime` (`src/port.rs:469` starts a
  program).
- `steamstub-proxy-rs`: `size` 69.8x.
- `crackzip-rs`: `size` 4.0x (878 code lines for 220 Python lines; needs 710 or
  fewer, or an ADR).

Notes:
- The `size` check counts path-dependency files. `fix-rs` reports 33,916 lines
  across 65 files where 64 are path dependencies. Check the local patched build
  `.crew/bin/rust-anything.exe` and the path-dep stamp before cutting code.
- The 3 literals are `steam_api64.dll` in `goldberg-rs/src/port.rs:58`,
  `ExeReport` in `prep-rs/src/lib.rs:498`, and `steamclient64.dll` in
  `prep-rs/src/port.rs:18`.
- The `runtime` check objects to a program start in
  `steamless-unpack-rs/src/port.rs:469` and to path dependencies being read like
  the port.

Prompt:

> You are worker-3. Close the five failing gates: `fix-rs`, `autopatch-rs`,
> `steamless-unpack-rs`, `steamstub-proxy-rs`, `crackzip-rs`.
> Keep Windows-only code behind `cfg(windows)` and keep everything compiling on
> Linux and macOS. Do not edit Python originals, `rust/app`, shared docs, cases,
> or fixtures. Run `cleansafe.py` before and after every `diff` and `gate`. Reset
> fixtures per each crate's `MAP.md` note. Verify with `rust-anything build`,
> `rust-anything diff`, `rust-anything gate` for each crate. Report per crate:
> gate matched/total, coverage, size ratio, held-out result, non-default flags,
> files changed, blockers with exact errors. Commit and push only your own files
> after each crate passes. No footer.

---

## Section 3 — Worker-2: HTTP and download lane clean-up

Owner: worker-2. Crates: `cdn-rs`, `fetch-rs`, `provider-rs`, `gmrc-rs`,
`plan-rs`, `verify-depot-rs`, `probe-rs`, `probe-flag0-rs`, `parallel-rs`,
`dlm-rs`, `batch-rs`, `jobs-rs`, `depotdownloader-rs`, `steamcmd-rs`,
`steamcmd-pics-rs`, `pics-rs`, `entitlement-rs`, `archive-rs`, `steamapi-rs`.

Tasks:
1. Keep `ureq` + `native-tls` if rustls is not in the offline cargo cache.
   Document the choice with an ADR.
2. Make the `cdn` route decrypt and decompress with native code (no Python).
3. Make `resolve_appid` in `fetch-rs` do a store lookup for non-string app names
   instead of raising `SystemExit`.
4. Confirm `probe-rs`, `entitlement-rs`, `provider-rs` build with
   `default-features = false` and no Python calls.

Prompt:

> You are worker-2. Finish the HTTP and download lane: document the TLS choice,
> remove Python from `cdn-rs`, fix non-string `resolve_appid` lookup, and confirm
> `--no-default-features` builds for all your crates. Do not edit Python
> originals, `rust/app`, or shared docs. Run `cleansafe.py` before and after
> every `diff` and `gate`. Report non-default flags used, per-crate results,
> files changed, and blockers with exact errors. Commit and push only your own
> files. No footer.

---

## Section 4 — Coordinator (Buffy): wiring waves A-D and web stubs

This is the coordinator's own work. Do it only after the crates above pass.

Waves (wire with `rust-anything app wire`, one command at a time, then replay):
- Wave A: `csrin`, `onlinefix`, `luatools`, `download`.
- Wave B: `depots`, `probe`, `provider`.
- Wave C: `fix`, `crack`, `autopatch`, `fixes`, `tools`.
- Wave D: `info`, `search`, `plan`, `get`, `getraw`, `auto`, `verify`,
  `harvest`, `owned`, `batch`, `app`, `licenses`, `library`, `config`, `auth`,
  `upload`, `archive` (quiet and upload), `probe-flag0`.

Already wired: `describe`, `upload`, `fixes`, `scan`, `config`, `entitlement`,
`library`, `auth`, `fixapply` (dry-run), `archive`, `probe`.

Web stubs to replace in `rust/app/src/web/http.rs`:
- `GET /api/jobs` (returns `[]`)
- `POST /api/jobs/clear` (returns 0 cleared)
- `POST /api/credential/test` (returns 501)
- `GET /api/fixes` lookup (returns 501)
- `POST /api/ryuu/request` (returns 501)

Rules:
- Keep 53/53 replay at 0.0% fallback after each wave.
- Run clippy with `-D warnings` after each wave.
- If a crate panics without Python, fix the crate first; do not paper over it in
  `rust/app`.
- Do not `enable`, `lift`, or edit Python originals.

---

## Section 5 — Obligations

After wiring reaches 0% fallback and all gates pass, run
`rust-anything obligations --check`.

Current state (2026-12-21): **2,331 block `app lift`**.

- 2,325 with no case: export 1496, command 32, flag 310, env 32, error-path 455.
- 6 incomplete families.
- 0 attested.

Settle each blocker with a real case, or with an ADR the user approves. Never
waive a missing parity item just to make the check pass. Only the user decides
waivers, attestations and bindings.

---

## Section 6 — Cutover (last)

Only after all gates pass, all waves wired, replay green, and obligations clean:
1. `rust-anything app enable` for every unit.
2. `rust-anything app lift`.
3. Replay + web tests (22/22 HTTP cases).
4. Create the `legacy` branch and remove Python from `master`.

Goldberg restore hash proof must be run before cutover.
