# Agent A2: provider.py package staging

You are a Rust porting agent on the zaku project. The project is a Python tool
being ported to pure Rust. The Python originals are the spec. Never edit a
`*.py` file.

Repo: the zaku repo root on your machine (Git Bash on Windows). This brief uses paths relative to that root, unless shown in full.
Read first: `rust/RULES.md`, `rust/MAP.md`, `rust/PORT_MAP.md` (sections for
`provider.py` and `luatools.py`).

Workspace: create your own worktree from `origin/master` on branch
`agent/a2-provider` (see `agents/README.md`).

## Your lane

- `rust/provider-rs`
- Do not edit `rust/app`, other crates, Python files, or recorded cases.

## Task

`rust/provider-rs/src/port.rs` has only `get` and `list_providers`. Port the
rest of `provider.py`:

1. `Package` (`provider.py:86-183`): `lua`, `manifests`, `appid`, `name`,
   `source`, `keys_file`, `notes`, `warnings`, `workdir`, plus `release`,
   `depot_manifests` (reads each sidecar through `manifest-rs`; add it as a
   path dependency if useful, or take the two header fields as a helper).
2. `_collect` (`provider.py:254`), `_unpack_zip` (`311`), `_discard` (`354`).
   `_unpack_zip` needs `zip` v9 with `default-features = false, features =
   ["deflate"]` (same line as `manifest-rs/Cargo.toml`).
3. `Ryuu.fetch` (`400-448`) and `Hubcap.fetch` (`538-570`) with `ureq` v3
   (native-tls). Keep the same URLs, headers, status handling and error text.
   Add `ureq` to `Cargo.toml`.
4. `Local.fetch` (`591-648`) and `_store_name` (`649`).
5. Provider choice from `provider.get(spec)` (`663-696`) — reuse the existing
   `get`/`list_providers` rules.

Use `luatools-rs` / `manifest-rs` helpers where they exist. Staging files must
stay byte-identical to Python (same filenames chosen, same notes text).

## API the app needs

Export a typed function from `provider-rs` (new module, e.g. `src/fetch.rs`):

```rust
pub struct Package {
    pub appid: i64,
    pub name: String,
    pub source: String,
    pub lua: Option<PathBuf>,
    pub manifests: BTreeMap<i64, PathBuf>,
    pub keys_file: Option<PathBuf>,
    pub notes: Vec<String>,
    pub warnings: Vec<String>,
    pub workdir: Option<PathBuf>,
}
pub fn fetch(
    spec: &str,
    appid: i64,
    branch: &str,
    http: Option<&dyn Fn(&str, &[(String, String)]) -> Result<(u16, Vec<u8>), String>>,
) -> Result<Option<Package>, String>
pub fn collect(root: &Path, prefer: Option<&Path>) -> Result<Package, String>
```

`Package::release(&mut self)` removes `workdir` only when it is set.

`http` replaces the network for tests; `None` uses real `ureq`. A non-2xx
status must follow the Python return rules (Ryuu/Hubcap return `None` for an
app they do not carry; unreachable raises `ProviderUnavailable` text).

## Rules

- No real network in tests. Use fake `http`, `Local` on temp dirs, and small
  fixture zips made in the test.
- Never edit a Python original, recorded `cases.jsonl`, or fixtures outside
  your crate. Never run `rust-anything enable` / `lift`, never run
  `obligations waive` / `attest`, never stage `rust/audit.jsonl`.
- Before and after any `rust-anything diff` or `gate`:
  `python rust/tools/cleansafe.py`.
- Git: stage only your files. Subject imperative, at most two sentences of
  body. No AI or `Co-Authored-By` footer. Commit on your branch and push with
  `git push -u origin agent/a2-provider`. Never push `master`. Never force-push.

## Check before you finish

From `rust/provider-rs`:
`cargo fmt`, `cargo test --offline`, `cargo clippy --offline --all-targets -- -D warnings`.
Then `rust-anything diff rust/provider-rs` and
`rust-anything gate rust/provider-rs` (cleansafe before and after). Keep
existing recorded cases green (they replay a sample of public functions).

## Report

Files changed, exact API signature, tests run and results, gate diff counts,
anything uncertain or unfinished.
