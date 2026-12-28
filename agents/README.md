# Agent briefs: finish the zaku Rust port

Give each helper agent one file from this folder. Each file is self-contained:
the file is the prompt. Tell the agent to read it fully, then follow it.

| Agent | Brief (the prompt) | Branch | Lane | Starts when |
| --- | --- | --- | --- | --- |
| A1 | `A1-keys.md` | `agent/a1-keys` | `rust/keys-rs`, `rust/depotkeys-rs` | now |
| A2 | `A2-provider.md` | `agent/a2-provider` | `rust/provider-rs` | now |
| B | `B-steamcmd.md` | `agent/b-steamcmd` | `rust/steamcmd-rs`, `rust/steamcmd-pics-rs`, units `appinfo.rs`, `steamcmd.rs`, `verify_depot.rs`, `depotdownloader.rs` | now |
| C | `C-fixcatalogues.md` | `agent/c-fixcatalogues` | `rust/gamefixes-rs`, `rust/ryuufixes-rs`, `rust/linkfixes-rs`, unit `fixrecord.rs` | now |
| D | `D-csrin-onlinefix.md` | `agent/d-csrin-onlinefix` | `rust/csrin-rs`, `rust/onlinefix-rs`, units `csrin.rs`, `onlinefix.rs` | now |
| E | `E-upload-batch-luatools.md` | `agent/e-upload-batch-luatools` | `rust/upload-rs`, `rust/batch-rs`, units `upload.rs`, `archive.rs`, `batch.rs`, `luatools.rs` | now (luatools wiring waits for the fetch core) |
| F | `F-tui-config.md` | `agent/f-tui-config` | new `rust/app/src/tui/`, `main.rs`, `help_text.rs` | now (lowest priority) |
| ME (integrator) | `ME-fetch-core.md` | `master` | `rust/fetch-rs`, new `rust/app/src/engine/`, units `fetch.rs`, `plan.rs` | after A1 and A2 merge |

Each helper agent must read `rust/RULES.md`, `rust/MAP.md` and `rust/PORT_MAP.md`
as its brief says. The rules below apply to every agent.

## Worktree setup (per agent)

Run from the folder where you cloned zaku (call it the repo root):

```bash
git fetch origin
git worktree add ../worktrees/<branch-name> -b <branch> origin/master
cd ../worktrees/<branch-name>
```

On Windows, one example of the repo root is
`C:/Users/Mfree/OneDrive/Desktop/spacebunny/zaku`. Use your own path.

Use one worktree per agent. Never share a folder between agents. Never run
two agents on the same branch.

## Tools each machine needs

- Rust toolchain (`cargo`, `rustfmt`, `clippy`) with the crate cache populated
  (`cargo test --offline` must work).
- Git, Python 3.
- `rust-anything` in `~/.cargo/bin` (for `diff`, `gate`, `map`).
- Agent B's live checks need steamcmd. Agent C, D, E live checks need network.
- `rust/tools/cleansafe.py` is in the repo. Run it before and after every
  `rust-anything diff` / `gate`. It removes old Windows test files at the
  drive root (`C:\bom`, `C:\x`, `C:\b`, `C:\tmp\report.tar.gz`).

## Shared rules

- Never edit a Python original (`*.py`). The Python code is the spec.
- Never edit recorded `cases.jsonl` / `known-diffs.jsonl` / fixtures outside
  your crate.
- Never run `rust-anything enable` or `lift`. Never run `obligations waive`
  or `attest`. Never stage `rust/audit.jsonl`.
- No real network and no real Steam data in tests. Use fake callbacks or
  fixtures.
- Git: stage only your files. Subject imperative, at most two sentences of
  body. No AI or `Co-Authored-By` footer. Helpers commit on their branch and
  push with `git push -u origin <branch>`. Never push `master`. Never
  force-push. The integrator pushes `master`.
- Report: files changed, tests run with results, gate counts, live command
  output you saw, what is unfinished and the blocker.

## Merge order (integrator)

A1, A2 (then the fetch core lands), B, C, D, E, F. Each merge runs `cargo
check` and `cargo test --offline` in the touched crates and the 90/90 app
replay. Conflicts will be in `rust/app/Cargo.toml`; the integrator resolves
them.
