//! The Rust port of `rune.py`.

#![forbid(unsafe_code)]

use crate::pypath::{
    file_size, is_dir, is_file, is_fs_root, join_path, os_error, path_arg, path_normcase, py_path,
};
use crate::pyrepr::{comma, display_value, py_repr_str};
use serde_json::{Map, Value};
use sha2::{Digest, Sha256};
use std::collections::HashSet;
use std::fs::{self, File};
use std::io::Read;
use std::path::{Path, PathBuf};
use std::sync::OnceLock;

const MANIFEST_NAME: &str = "MANIFEST.json";

#[rustfmt::skip]
const PROFILES: [(&str, &str); 4] = [
    ("emu", "the regular profile: steam_api*.dll plus steam_emu.ini"),
    ("steakclient", "winmm.dll proxy deployment; needs Steamless run first"),
    ("steamclient", "the emulated client, loaded through rune.dll"),
    ("Steam stub patcher", "SteamStub removal by proxy, no unpacking"),
];

const PROFILE_DIRS: [(&str, &str); 3] = [
    ("regular", "emu"),
    ("steakclient", "steakclient"),
    ("steamclient", "steamclient"),
];
const DRM_METHODS: [&str; 2] = ["steamless", "steamstub"];
const DRM_DIRS: [(&str, &str); 1] = [("steamstub", "Steam stub patcher")];

fn home() -> &'static str {
    static HOME: OnceLock<String> = OnceLock::new();
    HOME.get_or_init(resolve_home)
}

#[rustfmt::skip]
fn resolve_home() -> String {
    if let Ok(value) = std::env::var("ZAKU_RUNE_HOME") && !value.is_empty() { return py_path(&value); }
    if let Ok(cwd) = std::env::current_dir() && let Some(found) = walk_up(&cwd) { return found; }
    if let Ok(exe) = std::env::current_exe() && let Some(dir) = exe.parent() && let Some(found) = walk_up(dir) { return found; }
    ".".to_string()
}

fn walk_up(start: &Path) -> Option<String> {
    let mut current = Some(start);
    for _ in 0..12 {
        let dir = current?;
        if dir.join("rune.py").is_file()
            || dir
                .join("vendor")
                .join("rune")
                .join(MANIFEST_NAME)
                .is_file()
        {
            return Some(py_path(&dir.to_string_lossy()));
        }
        current = dir.parent();
    }
    None
}

fn root_base(root: &Value) -> Result<String, String> {
    Ok(match path_arg(root)? {
        Some(text) => py_path(&text),
        None => vendor_dir(),
    })
}

fn vendor_dir() -> String {
    join_path(&join_path(&py_path(home()), "vendor"), "rune")
}

/// Port of `manifest_path` (`rune.py:91`).
pub fn manifest_path(root: serde_json::Value) -> Result<PathBuf, String> {
    Ok(PathBuf::from(join_path(&root_base(&root)?, MANIFEST_NAME)))
}

/// Port of `sha256` (`rune.py:95`).
#[rustfmt::skip]
pub fn sha256(path: PathBuf, chunk: Option<i64>) -> Result<String, String> {
    let chunk = chunk.unwrap_or(1024 * 1024);
    #[cfg(windows)]
    let shown = py_path(&path.to_string_lossy());
    let mut handle = File::open(&path).map_err(|error| {
        #[cfg(windows)]
        if error.kind() == std::io::ErrorKind::PermissionDenied && (is_fs_root(&shown) || !Path::new(&shown).exists()) {
            return format!("FileNotFoundError: {error}");
        }
        os_error(&error)
    })?;
    let mut digest = Sha256::new();
    if chunk == 0 { return Ok(hex_digest(digest)); }
    if chunk < 0 {
        let mut block = Vec::new();
        handle.read_to_end(&mut block).map_err(|error| os_error(&error))?;
        digest.update(&block);
        return Ok(hex_digest(digest));
    }
    let mut block = vec![0_u8; chunk as usize];
    loop {
        let read = handle.read(&mut block).map_err(|error| os_error(&error))?;
        if read == 0 { break; }
        digest.update(&block[..read]);
    }
    Ok(hex_digest(digest))
}

fn hex_digest(digest: Sha256) -> String {
    format!("{:x}", digest.finalize())
}

fn load_base(base: &str) -> Result<Value, String> {
    let path = join_path(base, MANIFEST_NAME);
    if !is_file(&path) {
        return Ok(Value::Object(Map::new()));
    }
    let text = String::from_utf8(fs::read(&path).map_err(|error| os_error(&error))?)
        .map_err(|error| format!("ValueError: {path} is not readable JSON: {error}"))?;
    serde_json::from_str(&text)
        .map_err(|error| format!("ValueError: {path} is not readable JSON: {error}"))
}

/// Port of `load` (`rune.py:103`).
pub fn load(root: serde_json::Value) -> Result<Value, String> {
    load_base(&root_base(&root)?)
}

/// Port of `profile_dir` (`rune.py:114`).
pub fn profile_dir(profile: String, root: serde_json::Value) -> Result<PathBuf, String> {
    Ok(PathBuf::from(join_path(&root_base(&root)?, &profile)))
}

/// Port of `payload` (`rune.py:119`).
pub fn payload(profile: String, name: String, root: serde_json::Value) -> Result<PathBuf, String> {
    Ok(PathBuf::from(join_path(
        &join_path(&root_base(&root)?, &profile),
        &name,
    )))
}

pub struct Drift {
    pub path: String,
    pub why: String,
    pub expected: String,
    pub got: String,
    pub size: u64,
}

fn drift(
    path: impl Into<String>,
    why: &str,
    expected: impl Into<String>,
    got: impl Into<String>,
    size: u64,
) -> Drift {
    Drift {
        path: path.into(),
        why: why.to_string(),
        expected: expected.into(),
        got: got.into(),
        size,
    }
}

/// Port of `verify` (`rune.py:130`).
pub fn verify(root: serde_json::Value) -> Result<Vec<Drift>, String> {
    verify_base(&root_base(&root)?)
}

#[rustfmt::skip]
fn verify_base(base: &str) -> Result<Vec<Drift>, String> {
    let pinned = load_base(base)?;
    if !py_truthy(&pinned) { return Ok(vec![drift(MANIFEST_NAME, "missing", "", "", 0)]); }
    let expected = pinned.get("files").filter(|value| py_truthy(value)).and_then(Value::as_object).cloned().unwrap_or_default();
    let mut found = Vec::new();
    let mut names: Vec<&String> = expected.keys().collect();
    names.sort();
    for name in names {
        let item = join_path(base, name);
        if !is_file(&item) { found.push(drift(name.clone(), "missing", expected_sha(&expected, name), "", 0)); continue; }
        let got = sha256(PathBuf::from(&item), None)?;
        if Some(&got) != expected_sha_value(&expected, name).as_ref() {
            found.push(drift(name.clone(), "changed", expected_sha(&expected, name), got, file_size(&item)?));
        }
    }
    let mut extras = Vec::new();
    collect_extras(&PathBuf::from(base), base, &expected, &mut extras)?;
    extras.sort_by_key(|(key, _, _)| path_normcase(key));
    for (_, name, size) in extras { found.push(drift(name, "extra", "", "", size)); }
    Ok(found)
}

fn py_truthy(value: &Value) -> bool {
    match value {
        Value::Null => false,
        Value::Bool(flag) => *flag,
        Value::Number(number) => number.as_f64().map(|x| x != 0.0).unwrap_or(true),
        Value::String(text) => !text.is_empty(),
        Value::Array(items) => !items.is_empty(),
        Value::Object(map) => !map.is_empty(),
    }
}

fn expected_sha_value(expected: &Map<String, Value>, name: &str) -> Option<String> {
    expected
        .get(name)
        .and_then(|item| item.get("sha256"))
        .and_then(Value::as_str)
        .map(str::to_string)
}

fn expected_sha(expected: &Map<String, Value>, name: &str) -> String {
    expected_sha_value(expected, name).unwrap_or_default()
}

#[rustfmt::skip]
fn collect_extras(dir: &Path, base: &str, expected: &Map<String, Value>, out: &mut Vec<(String, String, u64)>) -> Result<(), String> {
    let entries = match fs::read_dir(dir) { Ok(entries) => entries, Err(_) => return Ok(()) };
    for entry in entries.flatten() {
        let path = entry.path();
        let file_type = match entry.file_type() { Ok(kind) => kind, Err(_) => continue };
        if file_type.is_symlink() && path.is_dir() { continue; }
        let meta = match entry.metadata() { Ok(meta) => meta, Err(_) => continue };
        if meta.is_dir() { collect_extras(&path, base, expected, out)?; continue; }
        if !meta.is_file() { continue; }
        let shown = py_path(&path.to_string_lossy());
        let prefix = format!("{}\\", py_path(base));
        let relative = shown.strip_prefix(&prefix).unwrap_or(&shown).trim_start_matches('\\').replace('\\', "/");
        if relative == MANIFEST_NAME || expected.contains_key(&relative) { continue; }
        out.push((shown.clone(), relative, meta.len()));
    }
    Ok(())
}

fn sorted_profiles() -> Vec<(&'static str, &'static str)> {
    let mut profiles = PROFILES.to_vec();
    profiles.sort_by(|a, b| a.0.cmp(b.0));
    profiles
}

/// Port of `describe` (`rune.py:165`).
#[rustfmt::skip]
pub fn describe() -> Result<Vec<String>, String> {
    let base = vendor_dir();
    let pinned = load_base(&base)?;
    let versions = pinned.get("upstream_versions").filter(|value| py_truthy(value)).and_then(Value::as_object).cloned().unwrap_or_default();
    let mut out = Vec::new();
    for (profile, description) in sorted_profiles() {
        let folder = join_path(&base, profile);
        if !is_dir(&folder) { out.push(format!("{profile:<20} not vendored")); continue; }
        let (mut count, mut size) = (0_u64, 0_u64);
        describe_folder(&PathBuf::from(&folder), &mut count, &mut size)?;
        out.push(format!("{profile:<20} {count} file(s), {} bytes -- {description}", comma(size)));
    }
    if !versions.is_empty() {
        out.push(String::new());
        let mut rows: Vec<(String, String)> = versions.iter().map(|(key, value)| (key.clone(), display_value(value))).collect();
        rows.sort_by(|a, b| a.0.cmp(&b.0));
        let joined = rows.into_iter().map(|(key, value)| format!("{key} {value}")).collect::<Vec<_>>().join(", ");
        out.push(format!("upstream versions recorded at vendoring: {joined}"));
    }
    out.push(format!("vendored from: {}", pinned.get("source").map(display_value).unwrap_or_else(|| "unknown".to_string())));
    out.push(format!("on {}", pinned.get("vendored_at").map(display_value).unwrap_or_else(|| "unknown".to_string())));
    Ok(out)
}

#[rustfmt::skip]
fn describe_folder(dir: &Path, count: &mut u64, size: &mut u64) -> Result<(), String> {
    let entries = match fs::read_dir(dir) { Ok(entries) => entries, Err(error) => return Err(os_error(&error)) };
    for entry in entries.flatten() {
        let path = entry.path();
        let file_type = match entry.file_type() { Ok(kind) => kind, Err(_) => continue };
        if file_type.is_symlink() && path.is_dir() { continue; }
        let meta = match entry.metadata() { Ok(meta) => meta, Err(_) => continue };
        if meta.is_dir() { describe_folder(&path, count, size)?; }
        else if meta.is_file() { *count += 1; *size += meta.len(); }
    }
    Ok(())
}

/// Port of `complete` (`rune.py:188`).
pub fn complete(profile: String, root: serde_json::Value) -> Result<Value, String> {
    complete_base(&profile, &root_base(&root)?)
}

#[rustfmt::skip]
fn complete_base(profile: &str, base: &str) -> Result<Value, String> {
    let pinned = load_base(base)?;
    if !py_truthy(&pinned) {
        return Ok(tuple_value(false, format!("no {MANIFEST_NAME} in {base}; the payload has not been vendored, and it is not fetched either")));
    }
    let prefix = format!("{}/", profile.trim_end_matches('/'));
    let files = pinned.get("files").filter(|value| py_truthy(value)).and_then(Value::as_object);
    let names: Vec<String> = files.map(|map| map.keys().filter(|name| name.starts_with(&prefix)).cloned().collect()).unwrap_or_default();
    if names.is_empty() { return Ok(tuple_value(false, format!("the manifest pins nothing under {}", py_repr_str(&prefix)))); }
    let drifted: HashSet<String> = verify_base(base)?.into_iter().map(|drift| drift.path).collect();
    let mut sorted = names.clone();
    sorted.sort();
    let wanted: Vec<&String> = sorted.iter().filter(|name| !drifted.contains(*name)).collect();
    if wanted.is_empty() {
        return Ok(tuple_value(false, format!("every file the manifest pins under {} has drifted; re-vendor the payload rather than deploying it", py_repr_str(&prefix))));
    }
    if wanted.len() != names.len() {
        return Ok(tuple_value(false, format!("{} of {} pinned file(s) under {} have drifted", names.len() - wanted.len(), names.len(), py_repr_str(&prefix))));
    }
    Ok(tuple_value(true, format!("{} pinned file(s) verified under {}", names.len(), py_repr_str(&prefix))))
}

fn tuple_value(ok: bool, why: String) -> Value {
    Value::Object(Map::from_iter([(
        "$tuple".to_string(),
        Value::Array(vec![Value::Bool(ok), Value::String(why)]),
    )]))
}

/// Port of `vendor_root` (`rune.py:216`).
pub fn vendor_root() -> Result<PathBuf, String> {
    Ok(PathBuf::from(join_path(&py_path(home()), "vendor")))
}

/// Port of `ready` (`rune.py:228`).
#[rustfmt::skip]
pub fn ready(profile: Option<String>, drm: String, root: serde_json::Value) -> Result<Value, String> {
    let base = root_base(&root)?;
    let profile_known = profile.as_deref().is_some_and(|name| PROFILE_DIRS.iter().any(|(known, _)| *known == name));
    if !profile_known {
        return Ok(tuple_value(false, format!("{} is not a RUNE profile; choose one of {}", profile.as_deref().map(py_repr_str).unwrap_or_else(|| "None".to_string()), PROFILE_DIRS.map(|(name, _)| name).join(", "))));
    }
    if !drm.is_empty() && !DRM_METHODS.contains(&drm.as_str()) {
        return Ok(tuple_value(false, format!("{} is not a DRM method; choose one of {}", py_repr_str(&drm), DRM_METHODS.join(", "))));
    }
    let profile = profile.unwrap_or_default();
    if profile == "steakclient" && drm == "steamstub" {
        return Ok(tuple_value(false, "the steakclient profile deploys winmm.dll, which only works once steamstub's removal has run, so asking for both means one undoes the other".to_string()));
    }
    let folder = PROFILE_DIRS.iter().find(|(known, _)| *known == profile).map(|(_, folder)| *folder).unwrap_or_default();
    let (ok, why) = tuple_parts(&complete_base(folder, &base)?);
    if !ok { return Ok(tuple_value(false, why)); }
    if let Some((_, patcher)) = DRM_DIRS.iter().find(|(known, _)| *known == drm) {
        let (ok, why) = tuple_parts(&complete_base(patcher, &base)?);
        if !ok { return Ok(tuple_value(false, format!("{drm} needs the patcher payload: {why}"))); }
    }
    Ok(tuple_value(true, format!("{why}; nothing will be fetched, because a payload that needed fetching would have been refused here")))
}

fn tuple_parts(value: &Value) -> (bool, String) {
    let items = value
        .get("$tuple")
        .and_then(Value::as_array)
        .cloned()
        .unwrap_or_default();
    (
        items.first().and_then(Value::as_bool).unwrap_or(false),
        items
            .get(1)
            .and_then(Value::as_str)
            .unwrap_or_default()
            .to_string(),
    )
}
