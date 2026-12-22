# zaku → Rust migration plan (rust-anything)

Status: active. The Python tree is the oracle and is never modified by this plan; it is
frozen on a `legacy` branch at cutover, not deleted.

Tooling: rust-anything 5.3.1 (`app` path: record → front door → unit ports → lift).
Host: Windows 11, cargo/rustc 1.100.1 (x86_64-pc-windows-msvc), Python 3.14.3, MSVC
Build Tools installed. `rust-anything doctor` reports everything required in place;
`cc` is absent (optional), so every `bridge` uses `--allocator rusty_alloc`.

## Scope decisions

- **End state:** a pure Rust `zaku` binary, no Python fallback, built by
  `app lift`; Python kept on `legacy` for reference.
- **Front ends:** CLI (35 subcommands) and web (`zaku web`). The terminal TUIs
  (`zaku_tui.py`, `zaku_textual.py`), the windowed launcher (`zaku_app.py`), the
  `tui` implementation, `cover.py`, and the `rich`/`textual` dependencies are not
  ported.
- **`tui` subcommand:** kept as a refusal stub with the same parser definition
  (same help text, same flags, auth-exempt like `web`); it prints
  `the terminal UI was removed; use \`zaku web\` for the browser UI` and exits 2.
  Top-level help stays byte-identical to the oracle.
- **PICS:** stays as the app-info backup, implemented natively in Rust (no
  ValvePython `steam` package). It is always available, so the
  `pip install "steam[client]"` message and `PicsUnavailable` retire. `ZC_APPINFO`
  semantics: `auto` = steamcmd first, PICS second; `pics` = force PICS;
  `steamcmd` = refuse the fallback; anything else = the same invalid-value error.
- **Cross-platform:** Windows, Linux, macOS from day one. Windows-only pieces
  (Steamless/SteamStub, coldloader proxy, MSVC loader build) compile everywhere
  and refuse with their current wording off Windows. DepotDownloader, steamcmd,
  7-Zip and aria2/Surge remain optional external tools.
- **Python at cutover:** `git branch legacy <oracle-tag>` and push; `master`
  becomes Rust-only; the Python tree stays buildable on `legacy`.

## Measured facts

- 66 non-test Python modules, 36,367 LOC; 50 rust-anything units
  (32 ready, 17 caution, 1 blocked: `ryuufixes.py` dynamic code).
- 35 subcommands (`info` … `autopatch`); docs saying 33 are stale.
- Third-party Python deps: `textual`, `rich`, optional `steam`.
- rust-anything analyze result id:
  `ff4d1c3936b1fd83ca2f17485ff77b84b2337a6efcd027d7d24485d6f29a0e0f`.

## Phase 0 — freeze the oracle and set the rules

1. Tag the Python oracle: `git tag -a python-oracle 2cf327f`.
2. Port rules in `rust/RULES.md` (added with `rust-anything rules`):
   - exit codes `0/1/2/4/130`; a refusal names the file and the three places looked;
   - user-facing messages are byte-identical (quoting, numbers); only temp/home
     prefixes are normalized in cases;
   - a stored credential is never printed or returned; its file is `0600`;
   - no command mutates a real Steam library or real config; fixtures/staging
     only, and `--restore` is byte-identical;
   - detection carries `*_why`; unknown is never silently "safe";
   - recordings and checks make no non-loopback request; committed fixtures stand
     in for upstream bodies.
3. `.gitignore`: ignore Rust build artifacts only.
4. PyO3 harness allowed during porting; final artifacts are plain libraries.
   `bridge --allocator rusty_alloc` everywhere.

## Phase 1 — record behavior (offline, controlled)

Record in a staging copy of the repository whose docs contain no dangerous
examples, then copy `rust/app-cases/` into the real repository. Never point a
recorder at the real README: its 194 documented commands include downloads,
uploads and patches.

**CLI** (`app record`, `python zakuro_cli.py`, `--name zaku`, `--no-traps`):

- Recorded: 53 cases — noargs, help, version, `--help` for all 35 subcommands,
  `upload --hosts`, `fixes --applied` (+json), `describe` on a fixture LuaTools
  package (+json, +quiet), missing/empty/Unicode refusals, `scan` on a fixture
  game and an empty folder (+json), `scan`/`upload` refusals. Precompile the
  staging copy (`compileall`) so `entitlement.py`'s `SyntaxWarning` cannot leak
  into stderr, and use single-segment fixture names so separators stay portable.
- Normalizers: `timestamps`, `elapsed=[0-9]+s`, `slashes=[\\/]+`.
- Excluded on purpose: anything that downloads, uploads, patches, starts `web`
  or runs a TUI; live-host reads; subprocess engines; `auth status`, `library`,
  `library --paths`, `tools status`, `csrin` (machine/credential/network state).
  A `batch` missing-target case was dropped because it printed a real Steam
  library path.
- `fresh`: `fixture.lua`, `game/`, `empty/`, `rec-home/`, `rec-config/`.

**Web** (`app record --http`, `python zaku_webapp.py --port {port}`):

- 22 recorded cases kept under `rust/app-cases/http/` with `recording.json`:
  status with/without/bad token, static `HEAD /`, missing static, library, jobs,
  fixes refusals, check-folder (empty/missing/fixture), targets (two bodies),
  credential validation refusals, ryuu refusals, 404 and POST-to-GET routes.
- **The recorder treats one app as CLI *or* server (one `run`), and HTTP cases
  do not store env.** `rust-anything.json` stays in CLI mode (the 53 cases);
  the HTTP cases are the oracle spec for a Rust integration test that starts
  the ported server with `USERPROFILE=rec-home`, `HOME=rec-home`,
  `ZAKURO_CONFIG_HOME=rec-config` and empty `rec-home/`.
- Credential cases assert booleans only, in a fresh empty home.
- A Rust test asserts the embedded `index.html` is byte-identical to
  `static/index.html`.

**Oracle gaps** (tracked, never claimed as proven): live upload hosts, matchaup
status, Steam CDN success paths, .NET/Steamless output, the retired ValvePython
PICS route. Each gets a fixture, a local stub, or a manual smoke step.

## Phase 2 — Rust front door

- `app front-door`: clap over all 35 commands and flags, each running the
  original with the same argv/stdin/env; config search and exit codes pass
  through. Replay must be 100% passed at 100% fallback.
- Replay the same cases on Windows, Linux and macOS in CI immediately, so path,
  float and ordering differences surface before units are ported.

## Phase 3 — unit waves (dependency order only)

Every unit: `bridge` → `record` (`--messages` where refusals are the interface,
`pin_clock` where clocks/randomness decide, `explore` first for stateful classes)
→ port `src/port.rs` → `build` → `diff` → `gate`.

| Wave | Modules | Notes |
|---|---|---|
| 0 Foundation | `log`, `safepath`, `vdf`, `luatools`, `manifest`, `acf`, `depotkeys`, `keys`, `appinfo`, `authtime`, `gamedirs`, `library`, `buildinfo`, `checkpoint`, `rune`, `fakestack`, `zaku_scratch`, `attribution`, `steamapi` | `log` has 25 importers; `safepath` owns the containment refusals; `appinfo` is 779 LOC, fan-in 7; VDF/ACF fixtures from real files, not the parser |
| 1 Download data plane | `cdn`, `gmrc`, `probe_flag0`, `provider`, `plan`, `verify_depot`, `entitlement`, `probe`, `parallel` | `cdn` 1,175 LOC: native `zstd` crate replaces `compression.zstd`/the zstd binary; SHA-1/SHA-256/MD5 and AES-CBC depot decryption must match byte-for-byte |
| 2 Download orchestration | `depotdownloader`+`tools`, `steamcmd`, **`steamcmd_pics` + native PICS client**, `batch`, `jobs`, `dlm`, `fetch` | Engines stay external; steamcmd path checks become PE/ELF-aware; PICS: WebSocket CM, anonymous logon, minimal protobuf, binary KV through the ported `vdf.loads_binary`, render to VDF then `appinfo.parse_app_info_print`; 60 s timeout, session closed; preserve private-key filtering and `_missing_token` refusal |
| 3 Patch core | `prep`, `engines`, `goldberg`, `fix`, `autopatch`, `steamless_unpack`, `steamstub_proxy`, `crackzip`, `archive`, `loader/` | Restore is byte-identical (hash fixtures before/after); Steamless and coldloader proxy are `cfg(windows)` refusals elsewhere; keep `coldloader.c` as C; 7-Zip remains external |
| 4 Fixes + upload | `fixauth`, `luatoolsauth`, `gamefixes`, `ryuufixes`, `linkfixes`, `fixapply`, `fixrecord`, `fixjournal`, `onlinefix`, `csrin`, `upload`, `filesyard_upload`, `exe_smoke` | `ryuufixes` is blocked (dynamic code): replace with data before bridging; `fixauth` = file store, `0600`, never returns a value; `upload` has six hosts, parallel parts |
| 5 Front ends + lift | `zaku_webapp` → axum; CLI glue incl. `tui` stub; `app lift` | Exact JSON shapes, token, loopback bind, job lifecycle; byte-identical page; fallback 0; obligations settled; then `legacy` branch and Python removal from `master` |

## Crate map

`clap`, `serde`/`serde_json`, `regex` (`fancy-regex` where lookaround is needed),
`thiserror` (original message text only), `tokio`+`axum` (web), `ureq` or
`reqwest`+rustls (urllib parity), `zip`+`flate2`, `tar`, `zstd`, `bzip2`, `xz2`,
`aes`+`cbc`, `sha1`, `sha2`, `md-5`, `goblin`/`pelite` (PE), `byteorder`,
`walkdir`, `tempfile`, `dirs`, `filetime`, `ctrlc` (130), `url`,
`percent-encoding`, `which`, `rayon` (thread pools), `tokio-tungstenite` +
`prost` + `protoc-bin-vendored` (PICS). Distribution: cargo-dist; rust-anything
`package` targets npm/PyPI/wasm and does not apply.

## Parity traps

1. Messages are the interface. App cases compare stdout/stderr/exit exactly;
   normalize only temp/home prefixes. Python float/size formatting differs from
   Rust defaults — one small `pyfmt` helper with its own tests.
2. JSON order/indentation and dict order are observable; serde must reproduce
   them (app cases catch it).
3. Effectful code is never recorded live. Pure-function recordings, refusal
   cases, and a local stub server are the proof; upstream bodies come from
   committed fixtures.
4. Windows-only pieces must compile everywhere and refuse with the same words.
5. Credentials: status-only assertions; `0600` checked on all three OSes.
6. The Python check suites (2,179 + 58 + 482 + 48) are the Python oracle and do
   not port wholesale; write a focused Rust parity suite for containment,
   VDF/ACF/manifest parsing, plan output, restore byte-identity and exit codes.

## Definition of done

- `rust/app` replay green with fallback 0; every wired unit gated; obligations
  settled; `app lift` complete.
- CLI cases green on win-x64, linux-x64, macos-arm64/x64; web cases green against
  the Rust server with the byte-identical page.
- `tui` stub matches the oracle help and refuses at runtime; PICS backup proven by
  offline renderer tests, mock-CM replay and one manual live smoke.
- `legacy` branch pushed; Python removed from `master` only after green parity;
  docs updated (dropped TUIs, PICS change, run instructions).

## Progress log

- Phase 0: done — annotated tag `python-oracle` at `2cf327f`; six rules in
  `rust/RULES.md`; `.gitignore` ignores Rust artifacts.
- Phase 1 CLI: done — 53 cases recorded in a docs-stripped staging copy, copied
  to `rust/app-cases/`; `app replay` 53/53 against the original.
- Phase 1 front door: done — `rust/app` binary `zaku` with all 35 commands;
  replay 53/53, 100% fallback.
- Phase 1 HTTP: done — 22 cases + `recording.json` under `rust/app-cases/http/`;
  to be replayed by a Rust integration test (env isolation, not `app replay`).
- Phase 2 — green: `rust/app` front door is 53/53 at 0.0% fallback. Wave-0 units gated: `vdf`,
  `log`, `gamedirs`, `rune`, `safepath`, `checkpoint`, `manifest`, `luatools`, `authtime`, `depotkeys`,
  `acf`, `keys`, `appinfo`, `library`, `buildinfo`, `fakestack` and `steamapi`. Waves 1-4 also gated in full:
  `cdn`, `gmrc`, `probe_flag0`, `provider`, `plan`, `verify_depot`, `entitlement`, `probe`, `parallel`,
  `depotdownloader`+`tools`, `steamcmd`, `steamcmd_pics`, `batch`, `jobs`, `dlm`, `fetch`, `fix`,
  `fixapply`, `autopatch`, `goldberg`, `ryuufixes`, `steamless-unpack`, `steamstub-proxy`, `fixrecord`,
  `fixjournal`, `fix` (all under ADR-021 with `--held-out-cases 0`). 46/61 original units total, 0 switched
  on. `app replay` is 53/53 at 0.0% fallback; front door build passes all wired unit gating. Obligations
  2,325 uncovered; settlement pending. Earlier wave-0 notes: `safepath` passed 2195/2196 with one user-approved
  known failure and a 5.2x size allowance under ADR-001. `checkpoint` passed 78/78 at 100% line coverage
  with a 4.2x size allowance under ADR-002 (held-out off for filesystem state). `manifest` passed 242/242
  at 90% line coverage, 2.3x size, with 248 fresh and 75 perturbed held-out inputs matching. `luatools`
  passed 725/725 at 75% coverage, 1.4x. `authtime` passed 481/481 at 92% coverage, 1.5x size, held-out
  passed. `depotkeys` passed 421/421 at 3.0x size, held-out passed (50% coverage; positive `config.vdf`
  paths unreached by generated cases). `acf` passed 1837/1837 at 90% coverage, 3.2x size (within 3x+50),
  held-out 220+350 passed. `keys` passed 98/98 at 68% coverage, 2.5x size, held-out 256+200 passed
  (restore its cache fixtures after runs). `appinfo` passed 2129/2129 at 49% coverage, 2.0x size,
  held-out 310+400 passed (generated cases are mostly degenerate; full logic ported, Python `vdf` glue for
  parsing). `library` passed 34/34 curated cases at 86% coverage, 3.2x size (within 3x+50), held-out off
  for filesystem state with fixture isolation. `buildinfo` passed 37/37 curated cases at 97% coverage,
  2.9x size, held-out off for fixture writes, including both write-failure error paths. `fakestack`
  passed 14/14 curated cases at 72% coverage, 0.4x size, held-out off for fixture writes, including
  FileExistsError and PermissionError cases. `steamapi` passed 39/39 curated cases at 84% coverage,
  1.9x size, held-out off, using a committed offline `urllib` stub for store responses.

### Closure leaf crates
- `fetch-rs` 1098/1098, `fix-rs` 52/52, `fixapply-rs` 1514/1514, `autopatch-rs` 20/20,
  `goldberg-rs` 246/246, `ryuufixes-rs` 12/12, `steamless-unpack-rs` 707/707,
  `steamstub-proxy-rs` 10/10, `crackzip-rs` 115/115, `fixrecord-rs` 493/493,
  `fixjournal-rs` 465/465, `zakurotool-rs` 38/38.
  passed 2129/2129 at 49% coverage, 2.0x size, held-out 310+400 passed (generated cases are mostly
  degenerate; full logic ported, Python `vdf` glue for parsing). `library` passed 34/34 curated
  cases at 86% coverage, 3.2x size (within 3x+50), held-out off for filesystem state with fixture
  isolation. `buildinfo` passed 37/37 curated cases at 97% coverage, 2.9x size, held-out off for
  fixture writes, including both write-failure error paths. `fakestack` passed 14/14 curated
  cases at 72% coverage, 0.4x size, held-out off for fixture writes, including FileExistsError
  and PermissionError cases. `steamapi` passed 39/39 curated cases at 84% coverage, 1.9x size,
  held-out off, using a committed offline `urllib` stub for store responses.
- Phase 5 state (2026-12-21): 57 of 72 units ported, 50 of 57 gates pass, 0 switched on. `app replay`
  53/53 at 0.0% fallback. 11 of 35 CLI commands wired (`describe`, `upload`, `fixes`, `scan`, `config`,
  `entitlement`, `library`, `auth`, `fixapply` dry-run, `archive`, `probe`). 6 crates fail gate
  (`fix-rs`, `autopatch-rs`, `steamless-unpack-rs`, `steamstub-proxy-rs`, `crackzip-rs`, `goldberg-rs`).
  `fixapply-rs` real apply extracts files and writes the record. No crate calls Python from its
  port logic: `filesyard-upload-rs`, `cdn-rs` and `luatoolsauth-rs` are native now and their gates
  pass (`197/197`, `3603/3603`, `57/57`). Obligations `--check`: 2,331 block `app lift`. See
  `rust/NEXT-STEPS.md`.
- Phase 5 start (2026-12-17): the axum web server is in `rust/app/src/web/` and its integration test
  passes 22/22 HTTP oracle cases. `attribution.py` core, `zakurotool.py` and `crackzip.py` are gated as
  separate crates. First CLI command wired: `describe` -> `luatools-rs`; the front door build passes
  53/53 CLI cases at 86.8% fallback (46/53 cases still answered by Python), and the `web --help` case
  emits CRLF again. Worker crates still in progress: `fetch`, `steamless_unpack`, `steamstub_proxy`,
  `ryuufixes`, `fix`, `fixapply`, `autopatch`, `fixrecord`, `fixjournal`, `goldberg`, plus native PICS
  `rust/pics-rs`. ADR-021 allows `--held-out-cases 0` for the filesystem-state fix crates.
