# Agent A1: keys.resolve and config.vdf lookup

You are a Rust porting agent on the zaku project. The project is a Python tool
being ported to pure Rust. The Python originals are the spec. Never edit a
`*.py` file.

Repo: the zaku repo root on your machine (Git Bash on Windows). This brief uses paths relative to that root, unless shown in full.
Read first: `rust/RULES.md`, `rust/MAP.md`, `rust/PORT_MAP.md` (sections for
`keys.py` and `depotkeys.py`).

Workspace: create your own worktree from `origin/master` on branch
`agent/a1-keys` (see `agents/README.md`).

## Your lane

- `rust/keys-rs` (add `ureq` to its `Cargo.toml` for the two HTTP loaders)
- `rust/depotkeys-rs` (only if a helper is missing)
- Do not edit `rust/app`, other crates, Python files, or recorded cases.

## Task

Port the parts of `keys.py` and `depotkeys.py` that are missing from
`rust/keys-rs`:

1. `keys.resolve` (`keys.py:523`) — orchestrator: offer keys from the provider
   keys file, the lua, `config.vdf`, the community keydb, then corroborate
   with ManifestHub. Missing-key and suspect warnings stay as Python writes
   them.
2. `keydb_path`, `keydb_load` (`keys.py:360-412`) — HTTP via `ureq` v3
   (native-tls), cache at `DEFAULT_CACHE`, same timeout and error text.
3. `manifesthub_path`, `_manifesthub_fetch`, `manifesthub_load`
   (`keys.py:439-492`).
4. `depotkeys.find_config_vdf` if it is missing in `rust/depotkeys-rs`.

`rust/keys-rs/src/port.rs` already has `from_keys_file`, `from_lua`,
`from_config_vdf`, `flatten`, `new_resolution`, `offer`,
`has_suspect_candidates`, `corroborate`, `attach_flag_key`,
`finish_resolution`. Reuse them; keep them unchanged and keep their tests
green.

## API the app needs

Export a typed function from `keys-rs` (new module, e.g. `src/resolve.rs`):

```rust
pub struct ResolveInput {
    pub lua: Option<Value>,          // parsed LuaPlan as keys-rs takes today
    pub keys_file: String,           // path, "" when none
    pub depotkey: String,
    pub wanted: Vec<i64>,
    pub config_vdf: String,
    pub use_config_vdf: bool,
    pub use_keydb: bool,
    pub use_manifesthub: bool,
    pub allow_suspect: bool,
}
pub struct ResolveOutcome {
    pub keys: BTreeMap<i64, String>,
    pub origins: BTreeMap<i64, String>,
    pub states: BTreeMap<i64, String>,   // "ok" | "suspect" | "corroborated"
    pub config_vdf_error: String,
    pub missing: Vec<i64>,
    pub suspect: Vec<i64>,
    pub warnings: Vec<String>,
}
pub fn resolve(input: &ResolveInput, fetch: Option<&dyn Fn(&str, u64) -> Result<(u16, Vec<u8>), String>>) -> ResolveOutcome
```

The `fetch` callback replaces the network so unit tests run offline. When it
is `None`, use the real `ureq` client. State string values must match
`keys.py` (`ok`, `suspect`, `corroborated`, `missing`).

## Rules

- No real network in tests: pass a fake `fetch` or read local files.
- Never edit a Python original, recorded `cases.jsonl`, or fixtures outside
  your crate. Never run `rust-anything enable` / `lift`, never run
  `obligations waive` / `attest`, never stage `rust/audit.jsonl`.
- Before and after any `rust-anything diff` or `gate`:
  `python rust/tools/cleansafe.py`.
- Git: stage only your files. Subject imperative, at most two sentences of
  body. No AI or `Co-Authored-By` footer. Commit on your branch and push with
  `git push -u origin agent/a1-keys`. Never push `master`. Never force-push.

## Check before you finish

From each touched crate:
`cargo fmt`, `cargo test --offline`, `cargo clippy --offline --all-targets -- -D warnings`.
Then run `rust-anything diff rust/keys-rs` and `rust-anything gate rust/keys-rs`
(cleansafe before and after) and report the case counts.

## Report

Files changed, functions ported, exact API signature, tests run and results,
gate diff counts, anything uncertain or unfinished.
