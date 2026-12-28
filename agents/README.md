# Agent briefs: finish the zaku Rust port

Give each helper agent one file from this folder. Each file is self-contained.

| Brief | Branch | Lane | Starts when |
| --- | --- | --- | --- |
| `A1-keys.md` | `agent/a1-keys` | `rust/keys-rs`, `rust/depotkeys-rs` | now |
| `A2-provider.md` | `agent/a2-provider` | `rust/provider-rs` | now |
| `B-steamcmd.md` | `agent/b-steamcmd` | `rust/steamcmd-rs`, `rust/steamcmd-pics-rs`, units `appinfo.rs`, `steamcmd.rs`, `verify_depot.rs`, `depotdownloader.rs` | now |
| `C-fixcatalogues.md` | `agent/c-fixcatalogues` | `rust/gamefixes-rs`, `rust/ryuufixes-rs`, `rust/linkfixes-rs`, unit `fixrecord.rs` | now |
| `D-csrin-onlinefix.md` | `agent/d-csrin-onlinefix` | `rust/csrin-rs`, `rust/onlinefix-rs`, units `csrin.rs`, `onlinefix.rs` | now |
| `E-upload-batch-luatools.md` | `agent/e-upload-batch-luatools` | `rust/upload-rs`, `rust/batch-rs`, units `upload.rs`, `archive.rs`, `batch.rs`, `luatools.rs` | now (luatools wiring waits for the fetch core) |
| `F-tui-config.md` | `agent/f-tui-config` | new `rust/app/src/tui/`, `main.rs`, `help_text.rs` | now (lowest priority) |

## Worktree setup (per agent)

```bash
cd C:/Users/Mfree/OneDrive/Desktop/spacebunny/zaku
git fetch origin
git worktree add ../worktrees/<branch-name> -b <branch> origin/master
cd ../worktrees/<branch-name>
```

Use one worktree per agent. Never share a folder between agents.

## Merge order (integrator)

A1, A2 (then the fetch core lands), B, C, D, E, F. Each merge runs `cargo check`
and `cargo test --offline` in the touched crates and the 90/90 app replay.
Conflicts will be in `rust/app/Cargo.toml`; the integrator resolves them.
