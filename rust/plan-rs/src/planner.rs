//! The planner half of `plan.py`: `DepotPlan`, `Plan`, `listing_paths` and
//! `build_plan`. `port.rs` holds the functions ported by `rust-anything`; this
//! file holds the ones that were kept in the Python original.
//!
//! It stays pure: no network, no disk. The two things `build_plan` needs from
//! the outside arrive as inputs or callbacks (`listing`, `manifest_header`), so
//! the front door in `rust/app` decides where they come from.

use std::collections::{BTreeMap, BTreeSet};
use std::path::{Path, PathBuf};

use serde_json::{Map, Value, json};

use crate::port;

pub const DEFAULT_OS: &str = "windows";
pub const DEFAULT_BRANCH: &str = "public";
const KEY_MISSING: &str = "missing";
const KEY_OK: &str = "ok";
const KEY_CORROBORATED: &str = "corroborated";
const LANGUAGE: &str = "language";
const RUNTIME: &str = "runtime";

/// `listing(depot_id, manifest_id, key_hex) -> (paths, why)`.
pub type ListingFn<'a> = dyn Fn(i64, i64, &str) -> Result<(Vec<String>, String), String> + 'a;
/// Reads the header fields a `.manifest` sidecar carries.
pub type ManifestHeaderFn<'a> = dyn Fn(&Path) -> Option<ManifestHeader> + 'a;

/// The header fields `DepotPlan.note_size` reads from a `.manifest` sidecar.
#[derive(Clone, Debug, Default)]
pub struct ManifestHeader {
    pub size_on_disk: i64,
    pub filenames_encrypted: bool,
}

/// What `luatools.parse_lua` / `read_lua` produced, as plain data.
#[derive(Clone, Debug, Default)]
pub struct LuaInput {
    pub appid: i64,
    pub depots: BTreeMap<i64, i64>,
    pub disabled_depots: BTreeMap<i64, i64>,
    pub keys: BTreeMap<i64, String>,
    pub hashes: BTreeMap<i64, String>,
    pub disabled_keys: BTreeMap<i64, String>,
    pub tokens: BTreeMap<i64, String>,
    pub names: BTreeMap<i64, String>,
    pub sizes: BTreeMap<i64, i64>,
    pub unpinned: Vec<i64>,
}

impl LuaInput {
    /// Port of `LuaPlan.depot_ids()`: every depot the lua mentions, never the
    /// app id, sorted.
    pub fn depot_ids(&self) -> Vec<i64> {
        let mut seen: BTreeSet<i64> = BTreeSet::new();
        seen.extend(self.depots.keys().copied());
        seen.extend(self.keys.keys().copied());
        seen.extend(self.hashes.keys().copied());
        seen.extend(self.disabled_depots.keys().copied());
        seen.extend(self.disabled_keys.keys().copied());
        seen.extend(self.names.keys().copied());
        seen.extend(self.sizes.keys().copied());
        if self.appid != 0 {
            seen.remove(&self.appid);
        }
        seen.into_iter().collect()
    }
}

/// `provider.Package`, as `build_plan` reads it.
#[derive(Clone, Debug, Default)]
pub struct PlanPackage {
    pub appid: i64,
    pub name: String,
    pub source: String,
    pub lua: LuaInput,
    /// `package.manifests`: depot id -> sidecar path on disk.
    pub manifests: BTreeMap<i64, PathBuf>,
    /// `package.depot_manifests()`: depot id -> manifest id proven by a sidecar.
    pub sidecars: BTreeMap<i64, i64>,
    pub keys_file: String,
    pub notes: Vec<String>,
}

/// One depot record of `appinfo.AppInfo.depots`, narrowed to the fields the
/// planner reads.
#[derive(Clone, Debug, Default)]
pub struct AppDepot {
    pub depot_id: i64,
    pub name: String,
    pub oslist: String,
    pub language: String,
    pub content_below_threshold: bool,
}

/// `appinfo.AppInfo`, narrowed to what the planner reads.
#[derive(Clone, Debug, Default)]
pub struct AppInfoLite {
    pub depots: Vec<AppDepot>,
    /// `appinfo.latest_per_depot(...)`: depot id -> current public manifest id.
    pub public_manifests: BTreeMap<i64, i64>,
}

/// `keys.Resolution`, narrowed to what the planner reads. The caller must have
/// attached `--depotkey` already (`keys.attach_flag_key`).
#[derive(Clone, Debug, Default)]
pub struct KeyResolution {
    pub keys: BTreeMap<i64, String>,
    pub origins: BTreeMap<i64, String>,
    pub states: BTreeMap<i64, String>,
    pub config_vdf_error: String,
}

impl KeyResolution {
    pub fn state(&self, depot: i64) -> String {
        self.states
            .get(&depot)
            .cloned()
            .unwrap_or_else(|| KEY_MISSING.to_string())
    }
}

/// The planner's share of `fetch.Options`.
#[derive(Clone, Debug, Default)]
pub struct PlanOptions {
    pub os_target: String,
    pub branch: String,
    pub only: Vec<i64>,
    pub exclude: Vec<i64>,
    pub include_language: bool,
}

/// Port of `plan.DepotPlan`.
#[derive(Clone, Debug, Default)]
pub struct DepotPlan {
    pub depot_id: i64,
    pub manifest_id: i64,
    pub role: String,
    pub os_match: bool,
    pub os_evidence: String,
    pub reason: String,
    pub superseded: bool,
    pub key_origin: String,
    pub key_state: String,
    pub sidecar: Option<PathBuf>,
    pub size_on_disk: i64,
    pub filenames_encrypted: bool,
    pub skipped: bool,
    pub skipped_reason: String,
}

impl DepotPlan {
    pub fn new() -> Self {
        Self {
            os_match: true,
            os_evidence: "none".to_string(),
            key_state: KEY_MISSING.to_string(),
            ..Self::default()
        }
    }

    pub fn note_size(&mut self, info: Option<&ManifestHeader>) {
        let Some(info) = info else {
            return;
        };
        if info.size_on_disk != 0 {
            self.size_on_disk = info.size_on_disk;
        }
        self.filenames_encrypted = info.filenames_encrypted;
    }

    pub fn fetchable(&self) -> bool {
        !self.skipped && self.manifest_id > 0
    }

    pub fn needs_key(&self) -> bool {
        !self.skipped && self.manifest_id > 0
    }

    pub fn to_dict(&self) -> Value {
        json!({
            "depot": self.depot_id,
            "manifest": self.manifest_id,
            "role": self.role,
            "os_match": self.os_match,
            "os_evidence": self.os_evidence,
            "reason": self.reason,
            "superseded": self.superseded,
            "key_origin": self.key_origin,
            "key_state": self.key_state,
            "size_on_disk": self.size_on_disk,
            "filenames_encrypted": self.filenames_encrypted,
            "skipped": self.skipped,
            "skipped_reason": self.skipped_reason,
            "sidecar": self
                .sidecar
                .as_ref()
                .map(|p| p.to_string_lossy().into_owned())
                .unwrap_or_default(),
            "fetchable": self.fetchable(),
        })
    }
}

/// Port of `plan.Plan`.
#[derive(Clone, Debug, Default)]
pub struct Plan {
    pub appid: i64,
    pub name: String,
    pub source: String,
    pub installdir: String,
    pub os_target: String,
    pub branch: String,
    pub depots: Vec<DepotPlan>,
    pub tokens: BTreeMap<i64, String>,
    pub notes: Vec<String>,
}

impl Plan {
    pub fn fetchable(&self) -> Vec<&DepotPlan> {
        self.depots.iter().filter(|d| d.fetchable()).collect()
    }

    pub fn blocked(&self) -> Vec<&DepotPlan> {
        self.depots
            .iter()
            .filter(|d| d.needs_key() && d.key_state == KEY_MISSING)
            .collect()
    }

    pub fn suspect(&self) -> Vec<&DepotPlan> {
        self.depots
            .iter()
            .filter(|d| d.key_state == "suspect")
            .collect()
    }

    pub fn total_size(&self) -> i64 {
        self.fetchable().iter().map(|d| d.size_on_disk).sum()
    }

    pub fn describe(&self) -> String {
        let mut out = vec![
            format!("app {} {}", self.appid, py_repr(&self.name)),
            format!(
                "-> {}",
                if self.installdir.is_empty() {
                    "(no installdir)"
                } else {
                    &self.installdir
                }
            ),
        ];
        if !self.source.is_empty() {
            out.push(format!("from {}", self.source));
        }
        out.push(format!("os {}, branch {}", self.os_target, self.branch));
        for entry in &self.depots {
            let mut bits = vec![format!("depot {} {}", entry.depot_id, entry.role)];
            bits.push(if entry.manifest_id > 0 {
                format!("manifest {}", entry.manifest_id)
            } else {
                "no manifest".to_string()
            });
            bits.push(entry.reason.clone());
            if entry.superseded {
                bits.push("(superseded)".to_string());
            }
            if entry.skipped {
                bits.push(format!("skipped: {}", entry.skipped_reason));
            } else if entry.key_state == KEY_OK {
                bits.push(format!("key from {}", entry.key_origin));
            } else if entry.key_state == KEY_CORROBORATED {
                bits.push(format!(
                    "key from {}, corroborated by ManifestHub",
                    entry.key_origin
                ));
            } else if entry.key_state == "suspect" {
                bits.push(format!("key from {} is suspect", entry.key_origin));
            } else {
                bits.push("NO KEY".to_string());
            }
            if entry.size_on_disk != 0 {
                bits.push(port::human_size(entry.size_on_disk).unwrap_or_default());
            }
            out.push(format!("  {}", bits.join("  ")));
        }
        out.join("\n")
    }

    pub fn to_dict(&self) -> Value {
        let fetchable: Vec<i64> = self.fetchable().iter().map(|d| d.depot_id).collect();
        let blocked: Vec<i64> = self.blocked().iter().map(|d| d.depot_id).collect();
        let suspect: Vec<i64> = self.suspect().iter().map(|d| d.depot_id).collect();
        let mut tokens = Map::new();
        for (depot, token) in &self.tokens {
            tokens.insert(depot.to_string(), Value::String(token.clone()));
        }
        json!({
            "appid": self.appid,
            "name": self.name,
            "source": self.source,
            "installdir": self.installdir,
            "os": self.os_target,
            "branch": self.branch,
            "depots": self.depots.iter().map(|d| d.to_dict()).collect::<Vec<_>>(),
            "fetchable": fetchable,
            "blocked": blocked,
            "suspect": suspect,
            "total_size": self.total_size(),
            "tokens": Value::Object(tokens),
            "notes": self.notes,
        })
    }
}

fn py_repr(text: &str) -> String {
    let quote = if text.contains('\'') && !text.contains('"') {
        '"'
    } else {
        '\''
    };
    let mut out = String::new();
    out.push(quote);
    for ch in text.chars() {
        match ch {
            '\\' => out.push_str("\\\\"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            c if c == quote => {
                out.push('\\');
                out.push(c);
            }
            c => out.push(c),
        }
    }
    out.push(quote);
    out
}

fn tuple_pair(value: &Value) -> (bool, String) {
    let items = value.get("$tuple").and_then(Value::as_array);
    let first = items
        .and_then(|a| a.first())
        .and_then(Value::as_bool)
        .unwrap_or(false);
    let second = items
        .and_then(|a| a.get(1))
        .and_then(Value::as_str)
        .unwrap_or("")
        .to_string();
    (first, second)
}

/// Port of `listing_paths` (`plan.py:584`). The callback is given
/// `(depot_id, manifest_id, key_hex)` and answers `(paths, why)`; an error is
/// recorded as the `why`, as the Python `except Exception` does.
pub fn listing_paths(
    listing: Option<&ListingFn<'_>>,
    depot: i64,
    manifest: i64,
    key: &str,
) -> (Vec<String>, String) {
    let Some(listing) = listing else {
        return (Vec::new(), String::new());
    };
    match listing(depot, manifest, key) {
        Ok((paths, why)) => (paths, why),
        Err(exc) => (Vec::new(), exc),
    }
}

fn key_is_the_reason(missed: &str) -> bool {
    missed.contains("key may be wrong")
}

fn resolve_one(
    lua: &LuaInput,
    sidecars: &BTreeMap<i64, i64>,
    public: &BTreeMap<i64, i64>,
    depot: i64,
) -> (i64, String, bool, i64) {
    let pin = lua.depots.get(&depot).copied().filter(|v| *v != 0);
    let commented = lua.disabled_depots.get(&depot).copied().filter(|v| *v != 0);
    let current = public.get(&depot).copied().filter(|v| *v != 0);
    let sidecar = sidecars.get(&depot).copied().filter(|v| *v != 0);
    let (manifest, reason, superseded) = if let Some(sidecar) = sidecar {
        (
            sidecar,
            "from the .manifest file".to_string(),
            pin.is_some_and(|p| p != sidecar),
        )
    } else if let Some(pin) = pin {
        (
            pin,
            "pinned in the lua".to_string(),
            current.is_some_and(|c| c != pin),
        )
    } else if let Some(current) = current {
        (current, "current on public".to_string(), false)
    } else if let Some(commented) = commented {
        (commented, "only in a commented line".to_string(), false)
    } else {
        (0, "no manifest anywhere".to_string(), false)
    };
    let size = lua.sizes.get(&depot).copied().unwrap_or(0);
    (manifest, reason, superseded, size)
}

fn installdir(appid: i64, name: &str) -> String {
    let raw = name.trim().replace(['\'', '"'], "");
    let fallback = if appid != 0 {
        format!("app_{appid}")
    } else {
        "app".to_string()
    };
    if raw.is_empty() || raw.contains('/') || raw.contains('\\') || raw == "." || raw == ".." {
        return fallback;
    }
    let dirty: Vec<char> = raw
        .chars()
        .filter(|c| {
            !matches!(c, '<' | '>' | ':' | '"' | '|' | '?' | '*')
                && !(('\u{0}'..='\u{1f}').contains(c))
        })
        .collect();
    let stripped: String = dirty
        .into_iter()
        .collect::<String>()
        .trim_matches([' ', '.'])
        .to_string();
    let mut cleaned = String::new();
    let mut in_space = false;
    for ch in stripped.chars() {
        if ch.is_whitespace() {
            if !in_space {
                cleaned.push(' ');
            }
            in_space = true;
        } else {
            cleaned.push(ch);
            in_space = false;
        }
    }
    if cleaned.is_empty() {
        return fallback;
    }
    cleaned.chars().take(120).collect()
}

/// Port of `build_plan` (`plan.py:669`).
///
/// `resolution` is the already-resolved key set (with `--depotkey` attached by
/// the caller). `app_info` is `None` when app info was not asked for.
pub fn build_plan(
    package: &PlanPackage,
    options: &PlanOptions,
    app_info: Option<&AppInfoLite>,
    resolution: &KeyResolution,
    listing: Option<&ListingFn<'_>>,
    manifest_header: Option<&ManifestHeaderFn<'_>>,
) -> Plan {
    let lua = &package.lua;
    let depots: BTreeMap<i64, &AppDepot> = app_info
        .map(|info| info.depots.iter().map(|d| (d.depot_id, d)).collect())
        .unwrap_or_default();
    let public: BTreeMap<i64, i64> = app_info
        .map(|info| info.public_manifests.clone())
        .unwrap_or_default();

    let os_target = if options.os_target.is_empty() {
        DEFAULT_OS.to_string()
    } else {
        options.os_target.to_lowercase()
    };
    let branch = if options.branch.is_empty() {
        DEFAULT_BRANCH.to_string()
    } else {
        options.branch.clone()
    };

    let mut plan = Plan {
        appid: if package.appid != 0 {
            package.appid
        } else {
            lua.appid
        },
        name: package.name.clone(),
        source: package.source.clone(),
        os_target,
        branch,
        tokens: lua.tokens.clone(),
        notes: package.notes.clone(),
        ..Plan::default()
    };

    let mut unread: Vec<i64> = Vec::new();
    let mut no_evidence: Vec<i64> = Vec::new();

    for entry in lua.depot_ids() {
        let info = depots.get(&entry).copied();
        let depot_name = info
            .map(|d| d.name.clone())
            .filter(|s| !s.is_empty())
            .or_else(|| lua.names.get(&entry).cloned())
            .unwrap_or_default();
        let oslist = info.map(|d| d.oslist.clone()).unwrap_or_default();
        let language = info.map(|d| d.language.clone()).unwrap_or_default();
        let content_below = info.is_some_and(|d| d.content_below_threshold);

        let (manifest, reason, superseded, size) =
            resolve_one(lua, &package.sidecars, &public, entry);
        let role = port::classify(
            entry,
            oslist.clone(),
            depot_name.clone(),
            manifest != 0,
            language,
            content_below,
        )
        .unwrap_or_else(|_| "unknown".to_string());

        let mut row = DepotPlan::new();
        row.depot_id = entry;
        row.manifest_id = manifest;
        row.role = role.clone();
        row.reason = reason;
        row.superseded = superseded;
        row.key_origin = resolution.origins.get(&entry).cloned().unwrap_or_default();
        row.key_state = resolution.state(entry);
        row.sidecar = package.manifests.get(&entry).cloned();
        row.size_on_disk = size;
        if let (Some(path), Some(read)) = (row.sidecar.as_deref(), manifest_header) {
            let header = read(path);
            row.note_size(header.as_ref());
        }

        if !options.only.is_empty() && !options.only.contains(&entry) {
            row.skipped = true;
            row.skipped_reason = "not in --only".to_string();
        } else if !options.exclude.is_empty() && options.exclude.contains(&entry) {
            row.skipped = true;
            row.skipped_reason = "excluded".to_string();
        } else if role == RUNTIME {
            row.skipped = true;
            row.skipped_reason = "Steam runtime depot".to_string();
        } else if role == LANGUAGE && !options.include_language {
            row.skipped = true;
            row.skipped_reason = "language pack (--include-language to add)".to_string();
        } else {
            let (matched, why) = tuple_pair(
                &port::os_matches(oslist.clone(), depot_name.clone(), plan.os_target.clone())
                    .unwrap_or_else(|_| json!({"$tuple": [true, ""]})),
            );
            row.os_match = matched;
            row.os_evidence = port::os_evidence_of(oslist.clone(), depot_name.clone())
                .unwrap_or_else(|_| "none".to_string());
            if !matched {
                row.skipped = true;
                row.skipped_reason = why;
            } else if listing.is_some() && row.manifest_id > 0 {
                let key = resolution.keys.get(&entry).cloned().unwrap_or_default();
                let (paths, missed) = listing_paths(listing, entry, row.manifest_id, &key);
                if !paths.is_empty() {
                    row.os_evidence = "listing".to_string();
                    let (is_foreign, why_foreign) = tuple_pair(
                        &port::platform_from_listing(paths, plan.os_target.clone())
                            .unwrap_or_else(|_| json!({"$tuple": [false, ""]})),
                    );
                    if is_foreign {
                        row.os_match = false;
                        row.skipped = true;
                        row.skipped_reason = why_foreign;
                    }
                } else if !missed.is_empty() {
                    if key_is_the_reason(&missed)
                        && row.key_state != KEY_OK
                        && row.key_state != KEY_CORROBORATED
                    {
                        if !row.reason.is_empty() {
                            row.reason.push_str("; ");
                        }
                        row.reason
                            .push_str(&format!("manifest present but no usable key: {missed}"));
                    }
                    if row.os_evidence == "none" {
                        no_evidence.push(entry);
                    } else {
                        unread.push(entry);
                    }
                }
            }
        }

        if row.manifest_id == 0 && !row.skipped {
            row.skipped = true;
            row.skipped_reason = "no manifest id anywhere".to_string();
        }
        plan.depots.push(row);
    }

    plan.installdir = installdir(plan.appid, &plan.name);
    if !resolution.config_vdf_error.is_empty() {
        plan.notes.push(resolution.config_vdf_error.clone());
    }
    unread.sort_unstable();
    if !unread.is_empty() {
        plan.notes.push(format!(
            "{} depot(s) kept with no readable manifest, so their platform rests on the depot name alone: {}",
            unread.len(),
            unread
                .iter()
                .map(i64::to_string)
                .collect::<Vec<_>>()
                .join(", ")
        ));
    }
    no_evidence.sort_unstable();
    if !no_evidence.is_empty() {
        plan.notes.push(format!(
            "**{} depot(s) kept with no evidence at all** -- no oslist, no platform tag in the name, and no readable manifest, so nothing placed their platform and they are kept only because nothing argued against them. This is not a confirmation: a name is the cheapest fix, app info (`--app-info`) the next, and a sidecar or a working key the last. Depots: {}",
            no_evidence.len(),
            no_evidence
                .iter()
                .map(i64::to_string)
                .collect::<Vec<_>>()
                .join(", ")
        ));
    }
    plan
}

#[cfg(test)]
mod tests {
    use super::*;

    fn lua() -> LuaInput {
        LuaInput {
            appid: 100,
            depots: BTreeMap::from([(101, 500), (102, 555), (103, 0)]),
            names: BTreeMap::from([
                (101, "Game Windows".to_string()),
                (102, "Game Linux".to_string()),
                (103, "Game Mac OSX".to_string()),
            ]),
            tokens: BTreeMap::from([(101, "tok".to_string())]),
            ..LuaInput::default()
        }
    }

    fn resolution() -> KeyResolution {
        KeyResolution {
            keys: BTreeMap::from([
                (101, "aa".to_string()),
                (102, "bb".to_string()),
                (103, "cc".to_string()),
            ]),
            origins: BTreeMap::from([
                (101, "lua".to_string()),
                (102, "config.vdf".to_string()),
                (103, "keydb".to_string()),
            ]),
            states: BTreeMap::from([
                (101, "ok".to_string()),
                (102, "ok".to_string()),
                (103, "suspect".to_string()),
            ]),
            config_vdf_error: String::new(),
        }
    }

    fn package() -> PlanPackage {
        PlanPackage {
            appid: 100,
            name: "Half: Life".to_string(),
            source: "local".to_string(),
            lua: lua(),
            ..PlanPackage::default()
        }
    }

    fn options() -> PlanOptions {
        PlanOptions {
            os_target: "windows".to_string(),
            branch: "public".to_string(),
            ..PlanOptions::default()
        }
    }

    #[test]
    fn picks_windows_depot_and_skips_foreign_and_no_manifest() {
        let package = package();
        let resolution = resolution();
        let plan = build_plan(&package, &options(), None, &resolution, None, None);
        assert_eq!(plan.installdir, "Half Life");
        assert_eq!(plan.appid, 100);
        let by: BTreeMap<i64, &DepotPlan> = plan.depots.iter().map(|d| (d.depot_id, d)).collect();
        assert!(!by[&101].skipped);
        assert!(by[&101].fetchable());
        assert!(by[&102].skipped);
        assert_eq!(by[&102].skipped_reason, "named linux; not windows");
        assert!(by[&103].skipped);
        assert_eq!(by[&103].skipped_reason, "named mac; not windows");
        assert_eq!(plan.fetchable().len(), 1);
        assert_eq!(plan.describe().lines().count(), 7);
        let dict = plan.to_dict();
        assert_eq!(dict["appid"], 100);
        assert_eq!(dict["tokens"]["101"], "tok");
        assert_eq!(dict["fetchable"], json!([101]));
    }

    #[test]
    fn sidecar_wins_over_pin_and_sets_size() {
        let mut package = package();
        package.sidecars = BTreeMap::from([(101, 900)]);
        package.manifests = BTreeMap::from([(101, PathBuf::from("101_900.manifest"))]);
        let read = |_p: &Path| {
            Some(ManifestHeader {
                size_on_disk: 4096,
                filenames_encrypted: true,
            })
        };
        let read_dyn: &ManifestHeaderFn<'_> = &read;
        let plan = build_plan(
            &package,
            &options(),
            None,
            &resolution(),
            None,
            Some(read_dyn),
        );
        let row = plan.depots.iter().find(|d| d.depot_id == 101).unwrap();
        assert_eq!(row.manifest_id, 900);
        assert_eq!(row.reason, "from the .manifest file");
        assert_eq!(row.size_on_disk, 4096);
        assert!(row.filenames_encrypted);
        assert_eq!(row.key_state, "ok");
    }

    #[test]
    fn suspects_are_reported_and_blocked_depots_are_missing_keys_only() {
        let mut package = package();
        package.lua.depots.insert(104, 600);
        package.lua.names.insert(104, "Extra".to_string());
        package.lua.depots.insert(1050, 0);
        let mut resolution = resolution();
        resolution.states.insert(101, "missing".to_string());
        let plan = build_plan(&package, &options(), None, &resolution, None, None);
        let blocked: Vec<i64> = plan.blocked().iter().map(|d| d.depot_id).collect();
        assert_eq!(blocked, vec![101, 104]);
        let suspect: Vec<i64> = plan.suspect().iter().map(|d| d.depot_id).collect();
        assert_eq!(suspect, vec![103]);
        let row = plan.depots.iter().find(|d| d.depot_id == 1050).unwrap();
        assert!(row.skipped);
        assert_eq!(row.skipped_reason, "no manifest id anywhere");
    }

    #[test]
    fn listing_can_reject_a_depot_or_record_a_bad_key() {
        let package = package();
        let listing = |_d: i64, _m: i64, key: &str| -> Result<(Vec<String>, String), String> {
            if key.is_empty() {
                return Ok((Vec::new(), "the key may be wrong".to_string()));
            }
            Ok((
                vec!["Game.app/Contents/MacOS/Game".to_string()],
                String::new(),
            ))
        };
        let listing_dyn: &ListingFn<'_> = &listing;
        let plan = build_plan(
            &package,
            &options(),
            None,
            &resolution(),
            Some(listing_dyn),
            None,
        );
        let row = plan.depots.iter().find(|d| d.depot_id == 101).unwrap();
        assert!(row.skipped);
        assert_eq!(row.os_evidence, "listing");
    }

    #[test]
    fn depot_ids_skip_app_and_include_names() {
        let lua = LuaInput {
            appid: 100,
            depots: BTreeMap::from([(100, 1), (101, 0)]),
            sizes: BTreeMap::from([(102, 5)]),
            ..LuaInput::default()
        };
        assert_eq!(lua.depot_ids(), vec![101, 102]);
    }
}
