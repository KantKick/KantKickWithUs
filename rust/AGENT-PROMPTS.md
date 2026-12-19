# Agent prompts for the zaku Rust migration

Live state: `rust/MAP.md`, `rust/PORT_MAP.md`, `../RUST-MIGRATION.md` and
`rust/CREW-SPLIT.md` are the source of truth. Read them at the start of every session;
do not trust figures copied into prompts or old notes.

Do not give an agent:

- out-of-scope units: `convos.py`, `cover.py`, `zaku_app.py`, `textual_check.py`,
  `testserver.py`, `aes_check.py`, `manifest_check.py`, `pics_check.py`, `prep_check.py`,
  `selftest.py`, `_redability.py`, `fixes_check.py`, `buildinfo_check.py`;
- units already gated;
- another agent's crates or files.

Only the coordinator (planner) edits `rust/MAP.md`, `rust/PORT_MAP.md`, `rust/RULES.md`,
`rust/DECISIONS.md`, `rust/obligations-decisions.toml`, `rust/app/src/cli.rs`,
`rust/app/src/units/**`, shared docs and `RUST-MIGRATION.md`.

---

## Common rules for every agent

Repo root: `C:/Users/Mfree/OneDrive/Desktop/spacebunny/zaku`

Read first: `rust/RULES.md`, `rust/DECISIONS.md`, `rust/MAP.md`, the rows for your units in
`rust/PORT_MAP.md`, and the `rust-anything` skill in `.agents/skills/rust-anything/`.

- Port only the units and crates in your task, in the listed order.
- Do not edit any Python original (`*.py`) unless the task explicitly allows one named edit.
- Do not edit `rust/app` (except the scope given in your task), another unit's crate,
  `gate-settings.json`, or shared docs.
- Do not hand-edit `cases.jsonl`, `known-diffs.jsonl`, `known-failures.txt`, or recorded fixtures.
- Commit and push your own work to GitHub (see "Git workflow" below). Do not run
  `rust-anything enable`, `rust-anything app wire`, or `rust-anything app lift`. Every
  port stays switched off until cutover.
- No live network, no real Steam library/config/credentials/user home during record, diff, or
  gate. Use committed fixtures and local stubs.
- Use `python C:/Users/Mfree/AppData/Local/Temp/opencode/cleansafe.py` before and after every
  `diff` and `gate`. If that file is missing, stop and report it.
- Reset crate fixtures before each `diff`/`gate` as the unit's `MAP.md` note says.
- Never weaken gate flags or accept new known failures/diffs without the coordinator. Report every
  non-default flag used.

### Git workflow (every worker)

Remote: `origin` = `https://github.com/zzakuro/zaku`, branch `master`. All workers share one
working tree and one local repo, so each agent stages only its own files.

- When a unit's `gate` passes (or a task's own work is finished), stage only your files:
  `git add <your crate or files>`. Never run `git add -A` or `git add .`: other owners have
  edits in the same tree. Do not stage `rust/audit.jsonl` unless the task says so.
- Commit with a short imperative subject and at most two sentences of body, plain text. Do
  not add AI, tool or `Co-Authored-By` footers.
- Push: `git push origin master`. If the push is rejected, do not force-push. Run
  `git pull --rebase origin master` only when the tree is clean, or report it to the
  coordinator.
- Never commit build output (`target/`, `_native.pyd`, `*.log`), never hand-edit recorded
  cases or fixtures, and never `commit --amend` or force-push a commit already pushed.
- Report the commit SHA in the task `done` note.

Loop for each unit (use absolute crate paths):

```sh
rust-anything rules "C:/Users/Mfree/OneDrive/Desktop/spacebunny/zaku"
rust-anything bridge "C:/Users/Mfree/OneDrive/Desktop/spacebunny/zaku" <unit-file> --allocator rusty_alloc
rust-anything brief "C:/Users/Mfree/OneDrive/Desktop/spacebunny/zaku/rust/<name>-rs"
rust-anything record "C:/Users/Mfree/OneDrive/Desktop/spacebunny/zaku/rust/<name>-rs"
# write the port in src/port.rs
cargo fmt --manifest-path "C:/Users/Mfree/OneDrive/Desktop/spacebunny/zaku/rust/<name>-rs/Cargo.toml"
rust-anything build "C:/Users/Mfree/OneDrive/Desktop/spacebunny/zaku/rust/<name>-rs"
rust-anything diff "C:/Users/Mfree/OneDrive/Desktop/spacebunny/zaku/rust/<name>-rs"
rust-anything gate "C:/Users/Mfree/OneDrive/Desktop/spacebunny/zaku/rust/<name>-rs"
```

Report per unit: crate path, bridge result and any exports kept in Python, recorded case count,
diff counts, gate matched/total, coverage, size ratio, held-out result, non-default flags, files
changed, blockers with exact errors.

---

## Current crew split (first round)

| Owner | Task | Scope |
| --- | --- | --- |
| planner | T1 fix config/docs placement, regenerate `PORT_MAP.md`, refresh docs | `rust/*.md`, `rust/*.toml`, `RUST-MIGRATION.md`, `.gitignore` |
| worker-1 | T2 axum web server for `zaku web`, 22 HTTP oracle cases, byte-identical `static/index.html` | `rust/app/src/web/**`, `rust/app/src/main.rs`, `rust/app/Cargo.toml`, `rust/app/tests/**` |
| worker-2 | T3 port `crackzip.py`, `fixrecord.py`, `fixjournal.py`, `goldberg.py` | `rust/crackzip-rs/**`, `rust/fixrecord-rs/**`, `rust/fixjournal-rs/**`, `rust/goldberg-rs/**` |
| worker-3 | T4 port `fix.py`, `fixapply.py`, `autopatch.py` | `rust/fix-rs/**`, `rust/fixapply-rs/**`, `rust/autopatch-rs/**` |
| worker-4 | T5 port `fetch.py`, `steamless_unpack.py`, `steamstub_proxy.py`, `ryuufixes.py` | `rust/fetch-rs/**`, `rust/steamless-unpack-rs/**`, `rust/steamstub-proxy-rs/**`, `rust/ryuufixes-rs/**`, `ryuufixes.py` |

Known blocker: `attribution.py` (14,949 LOC, 210 exports) cannot bridge as one unit: its late
`from zakuro_cli import VERSION` pulls the whole CLI closure in, and `crackzip.py:54` and
`fixrecord.py:110` both define `Entry`. The closure contains `fetch.py`, `fix.py`, `fixapply.py`,
`fixjournal.py`, `fixrecord.py`, `goldberg.py`, `autopatch.py`, `steamless_unpack.py`,
`steamstub_proxy.py`, `crackzip.py`, `zaku_webapp.py`, `zakuro_cli.py`, `zakurotool.py` plus
out-of-scope TUI files. The fix is to bridge the leaves separately (tasks T3-T5) and keep the
orchestration in the front end.

`zaku_scratch.py` (contextmanager + CLI main) and `exe_smoke.py` (single CLI main) stay Python
until Phase 5; replace `exe_smoke.py` with a Rust integration smoke test.
