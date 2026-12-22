# Decisions

## ADR-001: Allow `safepath.py` a larger Rust port

Status: accepted (2026-12-13)

Context: `safepath.py` delegates path handling to `pathlib`, CPython's filesystem
error mapping, and Windows-specific behaviour. The Rust port reproduces those
rules explicitly (lexical normalization, drive/UNC paths, extended `\\?\`
prefixes, trailing-space trimming, ADS via `CreateFileW`, case-insensitive
comparison, Python exception classes, and encoding aliases). The port matches
2195 of 2196 recorded cases; the remaining known failure is the harness-generated
temporary cwd in one `why_outside` string. Folding the path and encoding helpers
further would risk changing verified edge-case behaviour.

Decision: allow the `safepath.py` unit up to 6x its Python source line budget.
At 915 Rust lines against 176 Python lines the port is 5.2x, within this
allowance.

Consequences: `gate` records and prints this size exception. Behaviour checks,
recorded cases, and the one accepted known failure are unchanged. Revisit a
shared path/encoding crate before porting the next path-heavy unit, and supersede
this ADR if that refactor brings the unit back under 3x.

## ADR-023: Allow `fixapply.py` a larger Rust port

Status: accepted (2026-12-21)

Context: `build_mismatch` compares the depot manifests in a folder's
`Zakuinfo.txt` (or `.zaku/build.json`) against the pins in a LuaTools lua. The
Rust ports of that reading live in `buildinfo-rs` and `luatools-rs`, but adding
them as path dependencies counted 13 dependency files (7925 lines) toward this
unit's size, and their file formats need only a small parser here. The port keeps
its own reader for the build record and for active `setManifestid` pins. It
matches all 1536 recorded cases (80% line coverage) and the gate's held-out
inputs.

Decision: allow the `fixapply.py` unit up to 4x its Python source line budget.
At 1944 Rust lines against 542 Python lines the port is 3.6x, within this
allowance.

Consequences: `gate` records and prints this size exception. Behaviour checks,
recorded cases and held-out inputs are unchanged. Supersede this ADR if a shared
helper crate or a change to the path-dependency size rule brings the unit back
under 3x.

## ADR-002: Allow `checkpoint.py` a larger Rust port

Status: accepted (2026-12-13)

Context: `checkpoint.py` reproduces Python's record file semantics exactly:
`json.dumps(data, indent=1, sort_keys=True)` byte layout, `pathlib` expansion
with Windows path rules, Python truthiness and integer coercion, and the exact
`AttributeError` messages malformed records produce. The port matches all 78
curated cases at 100% line coverage. ADR-001 already asks for a shared
path/encoding crate before the next path-heavy unit; that crate does not exist
yet, so the helpers are local to this port.

Decision: allow the `checkpoint.py` unit up to 5x its Python source line budget.
At 615 Rust lines against 147 Python lines the port is 4.2x, within this
allowance.

Consequences: `gate` records and prints this size exception. Behaviour checks and
the 78 recorded cases are unchanged. `gate` runs with `--held-out-cases 0`
because generated inputs write absolute paths (`/`) during the record half, so
the diff half sees files the original's expectations were recorded before; that
is a harness state issue, not a port difference. Supersede this ADR if a shared
helper crate brings the unit back under 3x.

## ADR-003: Waive 17 obligations
Status: accepted (2026-12-17)
Context: no recorded case exercises 17 obligations: `error:convos.py#(module):raise SystemExit(main())`, `error:convos.py#_connect:raise SystemExit(f"cannot read {db} read-only ({problem}). I`, `error:convos.py#_connect:raise SystemExit(f"no conversation database at {db}")`, `error:convos.py#dump:raise SystemExit(f"no session {session_id!r}")`, `export:convos.py#DB_DIR`, `export:convos.py#TEXT_PART`, `export:convos.py#dump`, `export:convos.py#main`, `export:convos.py#sessions`, `flag:convos.py#--all-projects` and 7 more, listed in rust/obligations-decisions.toml
Decision: waived, because out-of-scope per RUST-MIGRATION.md: convos.py reads opencode conversation history; a dev helper outside the ported CLI and web scope
Consequences: `app lift` no longer stops on them, and nothing proves the lifted program reproduces them; delete the entry from the decisions file to make them block again

## ADR-004: Waive 22 obligations
Status: accepted (2026-12-17)
Context: no recorded case exercises 22 obligations: `error:cover.py#_chunks:raise ValueError("not a PNG")`, `error:cover.py#_chunks:raise ValueError("truncated PNG chunk")`, `error:cover.py#_unfilter:raise ValueError("PNG ran out of scanlines")`, `error:cover.py#_unfilter:raise ValueError("truncated PNG scanline")`, `error:cover.py#_unfilter:raise ValueError(f"PNG filter {kind} is not one of the five"`, `error:cover.py#decode:raise ValueError("PNG palette index out of range")`, `error:cover.py#decode:raise ValueError("PNG with an unknown compression method")`, `error:cover.py#decode:raise ValueError("PNG with no pixels")`, `error:cover.py#decode:raise ValueError("PNG without a header")`, `error:cover.py#decode:raise ValueError("interlaced PNG (Adam7)")` and 12 more, listed in rust/obligations-decisions.toml
Decision: waived, because out-of-scope per RUST-MIGRATION.md: cover.py decodes Steam cover art for the terminal UI, which is not ported
Consequences: `app lift` no longer stops on them, and nothing proves the lifted program reproduces them; delete the entry from the decisions file to make them block again

## ADR-005: Waive 3 obligations
Status: accepted (2026-12-17)
Context: no recorded case exercises 3 obligations: `error:zaku_app.py#(module):raise SystemExit(main())`, `export:zaku_app.py#TITLE`, `export:zaku_app.py#main`
Decision: waived, because out-of-scope per RUST-MIGRATION.md: zaku_app.py is the windowed launcher, which is not ported
Consequences: `app lift` no longer stops on them, and nothing proves the lifted program reproduces them; delete the entry from the decisions file to make them block again

## ADR-006: Waive 27 obligations
Status: accepted (2026-12-17)
Context: no recorded case exercises 27 obligations: `error:zaku_textual.py#(module):raise SystemExit(main())`, `export:zaku_textual.py#Model`, `export:zaku_textual.py#SUBJECTS`, `export:zaku_textual.py#TextModal.BINDINGS`, `export:zaku_textual.py#TextModal.action_abandon`, `export:zaku_textual.py#TextModal.compose`, `export:zaku_textual.py#TextModal.on_mount`, `export:zaku_textual.py#VIEWS`, `export:zaku_textual.py#Zaku.BINDINGS`, `export:zaku_textual.py#Zaku.CSS` and 17 more, listed in rust/obligations-decisions.toml
Decision: waived, because out-of-scope per RUST-MIGRATION.md: zaku_textual.py is the Textual terminal front end, which is not ported
Consequences: `app lift` no longer stops on them, and nothing proves the lifted program reproduces them; delete the entry from the decisions file to make them block again

## ADR-007: Waive 76 obligations
Status: accepted (2026-12-17)
Context: no recorded case exercises 76 obligations: `error:zaku_tui.py#(module):raise SystemExit(main())`, `export:zaku_tui.py#ARROWS`, `export:zaku_tui.py#App.footer`, `export:zaku_tui.py#App.frame`, `export:zaku_tui.py#App.on_key`, `export:zaku_tui.py#App.poll`, `export:zaku_tui.py#App.refresh`, `export:zaku_tui.py#App.rows`, `export:zaku_tui.py#App.selected`, `export:zaku_tui.py#App.settle` and 66 more, listed in rust/obligations-decisions.toml
Decision: waived, because out-of-scope per RUST-MIGRATION.md: zaku_tui.py is the ANSI terminal front end, which is not ported
Consequences: `app lift` no longer stops on them, and nothing proves the lifted program reproduces them; delete the entry from the decisions file to make them block again

## ADR-008: Waive 5 obligations
Status: accepted (2026-12-17)
Context: no recorded case exercises 5 obligations: `error:textual_check.py#(module):raise SystemExit(1 if failed else 0)`, `export:textual_check.py#Fixture`, `export:textual_check.py#RESULTS`, `export:textual_check.py#record`, `export:textual_check.py#run`
Decision: waived, because out-of-scope per RUST-MIGRATION.md: textual_check.py holds checks for the Textual front end, a check script not ported
Consequences: `app lift` no longer stops on them, and nothing proves the lifted program reproduces them; delete the entry from the decisions file to make them block again

## ADR-009: Waive 1 obligation
Status: accepted (2026-12-17)
Context: no recorded case exercises 1 obligation: `export:testserver.py#Server.close`
Decision: waived, because out-of-scope per RUST-MIGRATION.md: testserver.py is a local HTTP test server for the downloader test suite, a check script not ported
Consequences: `app lift` no longer stops on it, and nothing proves the lifted program reproduces it; delete the entry from the decisions file to make it block again

## ADR-010: Waive 8 obligations
Status: accepted (2026-12-17)
Context: no recorded case exercises 8 obligations: `error:aes_check.py#(module):raise SystemExit(1 if failures else 0)`, `export:aes_check.py#CHECKS`, `export:aes_check.py#FIPS_CIPHER`, `export:aes_check.py#FIPS_KEY`, `export:aes_check.py#FIPS_PLAIN`, `export:aes_check.py#MIX_IN`, `export:aes_check.py#MIX_OUT`, `export:aes_check.py#run`
Decision: waived, because out-of-scope per RUST-MIGRATION.md: aes_check.py is an offline check script run from selftest.py, not ported
Consequences: `app lift` no longer stops on them, and nothing proves the lifted program reproduces them; delete the entry from the decisions file to make them block again

## ADR-011: Waive 15 obligations
Status: accepted (2026-12-17)
Context: no recorded case exercises 15 obligations: `error:manifest_check.py#(module):raise SystemExit(1 if failures else 0)`, `export:manifest_check.py#CHECKS`, `export:manifest_check.py#DEPOT`, `export:manifest_check.py#ENCRYPTED`, `export:manifest_check.py#ENCRYPTED_BYTES`, `export:manifest_check.py#ENCRYPTED_DEPOT`, `export:manifest_check.py#ENCRYPTED_FILES`, `export:manifest_check.py#ENCRYPTED_KEY`, `export:manifest_check.py#ENCRYPTED_MANIFEST_ID`, `export:manifest_check.py#EXPECTED_BYTES` and 5 more, listed in rust/obligations-decisions.toml
Decision: waived, because out-of-scope per RUST-MIGRATION.md: manifest_check.py is a check script for the manifest parser, not ported
Consequences: `app lift` no longer stops on them, and nothing proves the lifted program reproduces them; delete the entry from the decisions file to make them block again

## ADR-012: Waive 7 obligations
Status: accepted (2026-12-17)
Context: no recorded case exercises 7 obligations: `error:pics_check.py#(module):raise SystemExit(1 if bad else 0)`, `error:pics_check.py#_FakeClient.anonymous_login:raise RuntimeError("CM unreachable")`, `error:pics_check.py#_FakeClient.get_product_info:raise RuntimeError("job timed out")`, `error:pics_check.py#_discover_missing:raise steamcmd.SteamCmdMissing("cannot run steamcmd: not ins`, `error:pics_check.py#_discover_refused:raise steamcmd.SteamCmdRefused("steamcmd has no app info for`, `error:pics_check.py#_pics_missing:raise steamcmd_pics.PicsUnavailable("PICS needs the `steam` `, `export:pics_check.py#HERE`
Decision: waived, because out-of-scope per RUST-MIGRATION.md: pics_check.py is a check script for the optional PICS route, not ported
Consequences: `app lift` no longer stops on them, and nothing proves the lifted program reproduces them; delete the entry from the decisions file to make them block again

## ADR-013: Waive 14 obligations
Status: accepted (2026-12-17)
Context: no recorded case exercises 14 obligations: `error:prep_check.py#(module):raise SystemExit(1 if failed else 0)`, `export:prep_check.py#CHECKS`, `export:prep_check.py#MACHINE`, `export:prep_check.py#OPT_SIZE`, `export:prep_check.py#REAL_GAME`, `export:prep_check.py#STAND_IN`, `export:prep_check.py#V1_SIGNATURE`, `export:prep_check.py#V3_SIGNATURE`, `export:prep_check.py#build_pe`, `export:prep_check.py#clean_executable` and 4 more, listed in rust/obligations-decisions.toml
Decision: waived, because out-of-scope per RUST-MIGRATION.md: prep_check.py is a check script for prep.py, not ported
Consequences: `app lift` no longer stops on them, and nothing proves the lifted program reproduces them; delete the entry from the decisions file to make them block again

## ADR-014: Waive 12 obligations
Status: accepted (2026-12-17)
Context: no recorded case exercises 12 obligations: `error:selftest.py#(module):sys.exit(1 if checks.failed else 0)`, `error:selftest.py#work:raise SystemExit("this is the message the user should read")`, `export:selftest.py#APP_INFO_PRINT`, `export:selftest.py#APP_MANIFEST`, `export:selftest.py#APP_MANIFEST_NESTED`, `export:selftest.py#COMMANDS`, `export:selftest.py#Checks.check`, `export:selftest.py#Checks.note`, `export:selftest.py#HERE`, `export:selftest.py#REAL_LUA` and 2 more, listed in rust/obligations-decisions.toml
Decision: waived, because out-of-scope per RUST-MIGRATION.md: selftest.py is an offline self-test script, not ported
Consequences: `app lift` no longer stops on them, and nothing proves the lifted program reproduces them; delete the entry from the decisions file to make them block again

## ADR-015: Waive 8 obligations
Status: accepted (2026-12-17)
Context: no recorded case exercises 8 obligations: `error:_redability.py#(module):raise SystemExit(main())`, `error:_redability.py#refuse:raise urllib.error.URLError(f"the driver runs offline: {url}`, `export:_redability.py#CHECKS`, `export:_redability.py#HERE`, `export:_redability.py#MUTATIONS`, `export:_redability.py#REFUSED`, `export:_redability.py#main`, `export:_redability.py#run_fixes_checks`
Decision: waived, because out-of-scope per RUST-MIGRATION.md: _redability.py is a mutation check script for fixes checks, not ported
Consequences: `app lift` no longer stops on them, and nothing proves the lifted program reproduces them; delete the entry from the decisions file to make them block again

## ADR-016: Waive 24 obligations
Status: accepted (2026-12-17)
Context: no recorded case exercises 24 obligations: `error:fixes_check.py#_boom:raise _urlerr.HTTPError(asked.full_url, 500, "Server Error",`, `error:fixes_check.py#_busy:raise _urlerr.HTTPError(asked.full_url, 429, "Too Many Reque`, `error:fixes_check.py#_forbidden:raise _urlerr.HTTPError( asked.full_url, 403, "Forbidden", {`, `error:fixes_check.py#_forbidden_html:raise _urlerr.HTTPError(asked.full_url, 403, "Forbidden", {}`, `error:fixes_check.py#_no_catalogue:raise AssertionError("the catalogue was read for a request")`, `error:fixes_check.py#_refused:raise _urlerr.HTTPError(asked.full_url, 401, "Unauthorized",`, `error:fixes_check.py#angry:raise gamefixes.Unreachable("no token")`, `error:fixes_check.py#boom:raise AssertionError("_get was called by a dry run")`, `error:fixes_check.py#boom:raise RuntimeError("the patch failed")`, `error:fixes_check.py#boom:raise urllib.error.HTTPError( "https://generator.ryuu.lol/fi` and 14 more, listed in rust/obligations-decisions.toml
Decision: waived, because out-of-scope per RUST-MIGRATION.md: fixes_check.py is a check script for the per-game fixes, not ported
Consequences: `app lift` no longer stops on them, and nothing proves the lifted program reproduces them; delete the entry from the decisions file to make them block again

## ADR-017: Waive 7 obligations
Status: accepted (2026-12-17)
Context: no recorded case exercises 7 obligations: `error:buildinfo_check.py#(module):raise SystemExit(1 if bad else 0)`, `error:buildinfo_check.py#_recorded_fixes:raise RuntimeError(f"{_FIXES_BODY} parsed to no fixes; re-re`, `error:buildinfo_check.py#refuse_refresh:raise lta.LoginFailed("revoked")`, `error:buildinfo_check.py#refusing_download:raise gf.Unreachable("the token is empty or expired")`, `export:buildinfo_check.py#CRACK_MANIFEST`, `export:buildinfo_check.py#HERE`, `export:buildinfo_check.py#WRONG_MANIFEST`
Decision: waived, because out-of-scope per RUST-MIGRATION.md: buildinfo_check.py is a check script for download tuning and the build record, not ported
Consequences: `app lift` no longer stops on them, and nothing proves the lifted program reproduces them; delete the entry from the decisions file to make them block again

## ADR-018: Waive 6 obligations
Status: accepted (2026-12-17)
Context: no recorded case exercises 6 obligations: `error:exe_smoke.py#(module):raise SystemExit(main())`, `export:exe_smoke.py#DEFAULT_EXE`, `export:exe_smoke.py#HERE`, `export:exe_smoke.py#PAGE`, `export:exe_smoke.py#URL_FILE`, `export:exe_smoke.py#main`
Decision: waived, because out-of-scope per RUST-MIGRATION.md: exe_smoke.py is a packaged exe smoke check script, not ported
Consequences: `app lift` no longer stops on them, and nothing proves the lifted program reproduces them; delete the entry from the decisions file to make them block again

## ADR-019: Waive 4 obligations
Status: accepted (2026-12-17)
Context: no recorded case exercises 4 obligations: `error:zaku_scratch.py#(module):raise SystemExit(1 if stray else 0)`, `export:zaku_scratch.py#RESIDUE_PREFIXES`, `export:zaku_scratch.py#leftovers`, `export:zaku_scratch.py#scratch`
Decision: waived, because out-of-scope per RUST-MIGRATION.md: zaku_scratch.py is a temporary directory helper for the check suites, not ported
Consequences: `app lift` no longer stops on them, and nothing proves the lifted program reproduces them; delete the entry from the decisions file to make them block again

## ADR-020: Waive 5 obligations
Status: accepted (2026-12-17)
Context: no recorded case exercises 5 obligations: `env:BROWSER`, `env:LOCALAPPDATA`, `env:TEMP`, `env:TMP`, `env:TMPDIR`
Decision: waived, because out-of-scope per RUST-MIGRATION.md: BROWSER and LOCALAPPDATA are read by the windowed launcher zaku_app.py; TEMP, TMP and TMPDIR by the check helpers zaku_scratch.py and _redability.py
Consequences: `app lift` no longer stops on them, and nothing proves the lifted program reproduces them; delete the entry from the decisions file to make them block again

## ADR-021: Run held-out off for fixrecord, fixjournal and goldberg
Status: accepted (2026-12-17)
Context: `fixrecord.py`, `fixjournal.py` and `goldberg.py` write game-folder state (`.zaku-fixes`) and temp report files during generated cases. The same filesystem-state problem as ADR-002 leaves `C:\\.zaku-fixes` and `C:\tmp\report.tar.gz` between the original and the port run, so fresh held-out inputs are not repeatable without a reset harness. Recorded behavior stays exact and full coverage stays required.
Decision: allow `fixrecord-rs`, `fixjournal-rs` and `goldberg-rs` to gate with `--held-out-cases 0`, provided the fixture/state is reset before each record, diff and gate, and the done note records the reset commands, coverage and any carved held-out checks that are repeatable.
Consequences: gate proves recorded behavior and coverage, not fresh held-out inputs, for these three crates; delete this ADR to require held-out again.

## ADR-022: Run held-out off for fix-rs
Status: accepted (2026-12-17)
Context: `fix.py` `submit_many` returns job ids from random `uuid4()` values, so fresh held-out inputs cannot match the original port output even when the port is exact. The recorded 52 curated cases are deterministic.
Decision: allow `fix-rs` to gate with `--held-out-cases 0` once its port is pure Rust (no delegation to the original Python module).
Consequences: gate proves recorded behavior and coverage, not fresh held-out inputs, for fix-rs; delete this ADR to require held-out again.
