//! The Rust port of `probe.py`.
//!
//! Replace each `unimplemented!` with the port of the source function. Return `Err` where
//! the source throws or raises: the caller gets an error there too. After changing a
//! signature, run `rust-anything refresh` to regenerate the bindings. `rust-anything diff` checks
//! behavior against what the source recorded.

#![forbid(unsafe_code)]

use crate::support;
use serde_json::{Map, Value, json};
use std::path::Path;

const GENERIC_STEMS: [&str; 11] = [
    "launcher",
    "start",
    "game",
    "main",
    "win64-shipping",
    "setup",
    "play",
    "app",
    "bin",
    "x64",
    "x86",
];

fn int_value(n: i128) -> Value {
    if let Ok(v) = i64::try_from(n) {
        json!(v)
    } else {
        json!({"$int": n.to_string()})
    }
}

fn path_text(path: &Path) -> String {
    path.to_string_lossy().into_owned()
}

fn expanded_root(value: &Value) -> Result<String, String> {
    let spec = match value {
        Value::String(text) => text.clone(),
        Value::Object(map) => match map.get("$path") {
            Some(Value::String(text)) => text.clone(),
            _ => {
                return Err(
                    "TypeError: argument 'path': expected str, bytes or os.PathLike object".into(),
                );
            }
        },
        other => {
            let kind = match other {
                Value::Null => "NoneType",
                Value::Bool(_) => "bool",
                Value::Number(_) => "int",
                Value::Array(_) => "list",
                _ => "object",
            };
            return Err(format!(
                "TypeError: argument 'path': expected str, bytes or os.PathLike object, not {kind}"
            ));
        }
    };
    support::py_expanduser(&spec).map_err(|e| format!("ValueError: {e}"))
}

fn find_steamapps_str(root: &str) -> Result<Option<String>, String> {
    let mut candidates = vec![root.to_string()];
    candidates.extend(support::py_path_parents(root, 4));
    for base in candidates {
        for name in ["steamapps", "SteamApps"] {
            let candidate = support::py_path_join(&base, &[name])?;
            if Path::new(&candidate).is_dir() {
                return Ok(Some(support::py_path_str(&candidate)?));
            }
        }
    }
    Ok(None)
}

struct Found {
    appid: i128,
    name: String,
    folder: String,
    sources: Vec<String>,
    candidates: Vec<(i128, String)>,
    steamapps: String,
}

impl Found {
    fn record(&mut self, value: Option<&str>, source: &str) -> bool {
        let raw = value.unwrap_or("");
        let text = raw.trim_matches(support::is_py_space);
        if text.is_empty() {
            return false;
        }
        let cleaned: String = text
            .replace('\0', "")
            .trim_start_matches('\u{feff}')
            .to_string();
        let cleaned = cleaned.trim_matches(support::is_py_space);
        if cleaned.is_empty() || !cleaned.chars().all(|c| c.is_ascii_digit()) {
            return false;
        }
        let Ok(appid) = cleaned.parse::<i128>() else {
            return false;
        };
        if appid <= 0 {
            return false;
        }
        self.candidates.push((appid, source.to_string()));
        if !self.sources.iter().any(|s| s == source) {
            self.sources.push(source.to_string());
        }
        if self.appid == 0 {
            self.appid = appid;
        }
        true
    }

    fn into_value(self) -> Value {
        let candidates: Vec<Value> = self
            .candidates
            .iter()
            .map(|(a, s)| json!({"$tuple": [int_value(*a), s]}))
            .collect();
        let mut attrs = Map::new();
        attrs.insert("appid".into(), int_value(self.appid));
        attrs.insert("name".into(), Value::String(self.name));
        attrs.insert("folder".into(), Value::String(self.folder));
        attrs.insert("sources".into(), json!(self.sources));
        attrs.insert("candidates".into(), Value::Array(candidates));
        attrs.insert("steamapps".into(), Value::String(self.steamapps));
        Value::Object(Map::from_iter([
            ("$object".into(), Value::String("Found".into())),
            ("attrs".into(), Value::Object(attrs)),
        ]))
    }
}

fn skip_py_space(chars: &[char], mut at: usize) -> usize {
    while at < chars.len() && support::is_py_space(chars[at]) {
        at += 1;
    }
    at
}

fn find_quoted_field(text: &str, key: &str, digits_only: bool) -> Option<String> {
    let chars: Vec<char> = text.chars().collect();
    let needle: Vec<char> = format!("\"{key}\"").chars().collect();
    let mut start = 0usize;
    while start + needle.len() <= chars.len() {
        let offset = (start..=chars.len() - needle.len())
            .find(|&i| chars[i..i + needle.len()] == needle[..])?;
        let mut at = offset + needle.len();
        let after_ws = skip_py_space(&chars, at);
        if after_ws == at {
            start = offset + 1;
            continue;
        }
        at = after_ws;
        if at >= chars.len() || chars[at] != '"' {
            start = offset + 1;
            continue;
        }
        at += 1;
        let capture_start = at;
        if digits_only {
            while at < chars.len() && chars[at].is_ascii_digit() {
                at += 1;
            }
            if at == capture_start || at >= chars.len() || chars[at] != '"' {
                start = offset + 1;
                continue;
            }
            return Some(chars[capture_start..at].iter().collect());
        }
        while at < chars.len() && chars[at] != '"' {
            at += 1;
        }
        if at == capture_start || at >= chars.len() {
            start = offset + 1;
            continue;
        }
        return Some(chars[capture_start..at].iter().collect());
    }
    None
}

fn find_ini_appid(text: &str) -> Option<String> {
    let chars: Vec<char> = text.chars().collect();
    let mut line_start = 0usize;
    loop {
        let mut at = skip_py_space(&chars, line_start);
        if at + 5 <= chars.len() && chars[at..at + 5] == ['a', 'p', 'p', 'i', 'd'] {
            at += 5;
            at = skip_py_space(&chars, at);
            if at < chars.len() && chars[at] == '=' {
                at += 1;
                at = skip_py_space(&chars, at);
                let digits_start = at;
                while at < chars.len() && chars[at].is_ascii_digit() {
                    at += 1;
                }
                if at > digits_start {
                    return Some(chars[digits_start..at].iter().collect());
                }
            }
        }
        line_start = (line_start..chars.len()).find(|&i| chars[i] == '\n')? + 1;
    }
}

fn exe_stem(root: &str) -> String {
    let mut best: Option<(u64, String)> = None;
    for path in support::exe_paths(root) {
        let Ok(meta) = std::fs::metadata(&path) else {
            continue;
        };
        let size = meta.len();
        if best.as_ref().is_none_or(|(top, _)| size > *top) {
            best = Some((size, support::py_path_stem(&path)));
        }
    }
    best.map(|(_, stem)| stem).unwrap_or_default()
}

fn manifest_name_parts(name: &str) -> Option<(i64, i64)> {
    let slashed = name.replace('\\', "/");
    let base = slashed.rsplit('/').next().unwrap_or("");
    let trimmed = base.trim_end_matches(support::is_py_space);
    let lower = trimmed.to_lowercase();
    if !lower.ends_with(".manifest") {
        return None;
    }
    let stem = &trimmed[..trimmed.len() - ".manifest".len()];
    let pos = stem.rfind('_')?;
    let after = &stem[pos + 1..];
    if after.is_empty() || !after.chars().all(|c| c.is_ascii_digit()) {
        return None;
    }
    let before = &stem[..pos];
    let run_start = before
        .char_indices()
        .rev()
        .find(|(_, c)| !c.is_ascii_digit())
        .map_or(0, |(i, c)| i + c.len_utf8());
    let before_run = &before[run_start..];
    if before_run.is_empty() {
        return None;
    }
    let depot = before_run.parse::<i64>().ok()?;
    let manifest = after.parse::<i64>().ok()?;
    Some((depot, manifest))
}

fn cached_groups(steam_home: &str) -> Result<Vec<(i64, Vec<String>)>, String> {
    let cache = support::py_path_join(steam_home, &["depotcache"])?;
    let mut out: Vec<(i64, Vec<String>)> = Vec::new();
    if !Path::new(&cache).is_dir() {
        return Ok(out);
    }
    for entry in support::manifest_paths(&cache) {
        let name = support::py_path_name(&entry);
        let Some((depot, _)) = manifest_name_parts(&name) else {
            continue;
        };
        if let Some((_, paths)) = out.iter_mut().find(|(d, _)| *d == depot) {
            paths.push(entry);
        } else {
            out.push((depot, vec![entry]));
        }
    }
    Ok(out)
}

/// Port of `find_steamapps` (`probe.py:140`).
pub fn find_steamapps(root: std::path::PathBuf) -> Result<Option<std::path::PathBuf>, String> {
    let text = path_text(&root);
    Ok(find_steamapps_str(&text)?.map(std::path::PathBuf::from))
}

/// Port of `read_installed` (`probe.py:159`).
pub fn read_installed(steamapps: std::path::PathBuf) -> Result<Vec<serde_json::Value>, String> {
    let text = path_text(&steamapps);
    Ok(support::read_installed_values(&text))
}

/// Port of `unreadable` (`probe.py:182`).
pub fn unreadable(installed: Vec<serde_json::Value>) -> Result<Vec<i64>, String> {
    let mut out = Vec::new();
    for item in &installed {
        let attrs = item
            .as_object()
            .filter(|m| m.len() == 2 && m.contains_key("$object") && m.contains_key("attrs"))
            .and_then(|m| m.get("attrs"))
            .and_then(|v| v.as_object());
        let Some(attrs) = attrs else {
            let kind = match item {
                Value::Null => "NoneType",
                Value::Bool(_) => "bool",
                Value::Number(_) => "int",
                Value::String(_) => "str",
                Value::Array(_) => "list",
                _ => "dict",
            };
            return Err(format!(
                "AttributeError: '{kind}' object has no attribute 'body_read'"
            ));
        };
        let Some(body_read) = attrs.get("body_read") else {
            return Err(
                "AttributeError: 'InstalledApp' object has no attribute 'body_read'".into(),
            );
        };
        let truthy = match body_read {
            Value::Null => false,
            Value::Bool(b) => *b,
            Value::Number(n) => n.as_f64().is_some_and(|v| v != 0.0),
            Value::String(s) => !s.is_empty(),
            Value::Array(a) => !a.is_empty(),
            Value::Object(m) => !m.is_empty(),
        };
        if !truthy {
            let appid = attrs
                .get("appid")
                .and_then(|v| match v {
                    Value::Number(n) => n.as_i64(),
                    Value::Object(m) => m
                        .get("$int")
                        .and_then(|x| x.as_str())
                        .and_then(|s| s.parse::<i64>().ok()),
                    _ => None,
                })
                .ok_or_else(|| {
                    "AttributeError: 'InstalledApp' object has no attribute 'appid'".to_string()
                })?;
            out.push(appid);
        }
    }
    Ok(out)
}

/// Port of `manifest_for_folder` (`probe.py:193`).
pub fn manifest_for_folder(
    steamapps: std::path::PathBuf,
    folder: String,
) -> Result<Option<serde_json::Value>, String> {
    let text = path_text(&steamapps);
    Ok(support::manifest_for_folder_app(&text, &folder).map(|app| app.to_value()))
}

/// Port of `probe_folder` (`probe.py:218`).
///
/// `appid` defaults to `""` in the source.
pub fn probe_folder(root: serde_json::Value, appid: String) -> Result<serde_json::Value, String> {
    let root = expanded_root(&root)?;
    let mut found = Found {
        appid: 0,
        name: String::new(),
        folder: root.clone(),
        sources: Vec::new(),
        candidates: Vec::new(),
        steamapps: String::new(),
    };
    if !Path::new(&root).is_dir() {
        return Ok(found.into_value());
    }
    if !appid.is_empty() {
        found.record(Some(&appid), "marker");
    }
    let steam_settings = support::py_path_join(&root, &["steam_settings"])?;
    let settings_dir = Path::new(&steam_settings).is_dir();
    for name in ["steam_appid.txt", "appid.txt", "SteamAppId.txt"] {
        let bases = if settings_dir {
            vec![root.clone(), steam_settings.clone()]
        } else {
            vec![root.clone(), root.clone()]
        };
        for base in bases {
            let candidate = support::py_path_join(&base, &[name])?;
            if !Path::new(&candidate).is_file() {
                continue;
            }
            let Ok(text) = support::py_read_text(&candidate, false) else {
                continue;
            };
            found.record(Some(&text), &format!("file:{name}"));
        }
    }
    if settings_dir {
        for rel in ["appinfo.vdf", "appcache/appinfo.vdf"] {
            let vdf_file = support::py_path_join(&steam_settings, &[rel])?;
            if !Path::new(&vdf_file).is_file() {
                continue;
            }
            let Ok(text) = support::py_read_text(&vdf_file, false) else {
                continue;
            };
            let appid_match = find_quoted_field(&text, "appid", true);
            if found.record(appid_match.as_deref(), &format!("steam_settings/{rel}"))
                && found.name.is_empty()
                && let Some(name) = find_quoted_field(&text, "name", false)
            {
                found.name = name;
            }
        }
    }
    let configs_app = support::py_path_join(&steam_settings, &["configs.app.ini"])?;
    if Path::new(&configs_app).is_file() {
        let text = support::py_read_text(&configs_app, false).unwrap_or_default();
        let matched = find_ini_appid(&text);
        found.record(matched.as_deref(), "configs.app.ini");
    }
    if let Some(steamapps) = find_steamapps_str(&root)? {
        found.steamapps = steamapps.clone();
        let mut wanted = support::py_path_name(&root);
        if wanted.to_lowercase() == "common" {
            let mut kids: Vec<String> = Vec::new();
            if let Ok(entries) = std::fs::read_dir(&root) {
                for entry in entries.flatten() {
                    let path = entry.path();
                    if path.is_dir()
                        && let Some(full) =
                            support::py_path_join(&root, &[&entry.file_name().to_string_lossy()])
                                .ok()
                    {
                        kids.push(full);
                    }
                }
            }
            if kids.len() == 1 {
                wanted = support::py_path_name(&kids[0]);
            }
        }
        if let Some(app) = support::manifest_for_folder_app(&steamapps, &wanted) {
            let label = if app.source.is_empty() {
                "appmanifest".to_string()
            } else {
                support::py_path_name(&app.source)
            };
            let appid_text = app.appid.to_string();
            let ok = if app.appid != 0 {
                found.record(Some(&appid_text), &label)
            } else {
                found.record(None, &label)
            };
            if ok && !app.name.is_empty() && found.name.is_empty() {
                found.name = app.name;
            }
        }
    }
    if found.name.is_empty() {
        let stem = exe_stem(&root);
        if !stem.is_empty() && !GENERIC_STEMS.contains(&stem.to_lowercase().as_str()) {
            found.name = stem;
        }
    }
    Ok(found.into_value())
}

/// Port of `steam_root` (`probe.py:312`).
pub fn steam_root(library: std::path::PathBuf) -> Result<std::path::PathBuf, String> {
    let text = path_text(&library);
    if support::py_path_name(&text).to_lowercase() == "steamapps" {
        Ok(std::path::PathBuf::from(support::py_path_parent(&text)))
    } else {
        Ok(library)
    }
}

/// Port of `find_stplugin` (`probe.py:323`).
pub fn find_stplugin(
    steam_home: std::path::PathBuf,
    appid: i64,
) -> Result<Option<std::path::PathBuf>, String> {
    let home = path_text(&steam_home);
    let name = format!("{appid}.lua");
    let candidate = support::py_path_join(&home, &["config", "stplug-in", &name])?;
    if Path::new(&candidate).is_file() {
        Ok(Some(std::path::PathBuf::from(candidate)))
    } else {
        Ok(None)
    }
}

/// Port of `stplugin_plan` (`probe.py:335`).
pub fn stplugin_plan(
    steam_home: serde_json::Value,
    appid: i64,
) -> Result<serde_json::Value, String> {
    let root = expanded_root(&steam_home)?;
    let mut path = String::new();
    let mut found = false;
    let mut out_appid = appid;
    let mut depots: Vec<(i64, i64)> = Vec::new();
    let mut note = String::new();
    let candidate =
        support::py_path_join(&root, &["config", "stplug-in", &format!("{appid}.lua")])?;
    if !Path::new(&candidate).is_file() {
        note = format!("no lua at {candidate}");
    } else {
        path = candidate.clone();
        match support::read_lua_plan(&candidate) {
            Err(exc) => {
                note = format!("{candidate} could not be read: {exc}");
            }
            Ok(plan) => {
                found = true;
                if plan.appid != 0 {
                    out_appid = plan.appid;
                }
                depots = plan.depots;
                if depots.is_empty() {
                    note = format!(
                        "{candidate} pins no manifest -- it names depots but no build, so it will not say which one to fetch"
                    );
                }
            }
        }
    }
    let depots_value = if depots.is_empty() {
        json!({})
    } else {
        json!({"$dict": depots.iter().map(|(d, m)| json!([d, m])).collect::<Vec<_>>()})
    };
    let mut out = Map::new();
    out.insert("found".into(), Value::Bool(found));
    out.insert("path".into(), Value::String(path));
    out.insert("appid".into(), json!(out_appid));
    out.insert("depots".into(), depots_value);
    out.insert("note".into(), Value::String(note));
    Ok(Value::Object(out))
}

/// Port of `cached_manifest_paths` (`probe.py:390`).
pub fn cached_manifest_paths(steam_home: std::path::PathBuf) -> Result<serde_json::Value, String> {
    let home = path_text(&steam_home);
    let groups = cached_groups(&home)?;
    if groups.is_empty() {
        return Ok(json!({}));
    }
    let rows: Vec<Value> = groups
        .into_iter()
        .map(|(depot, paths)| {
            let entries: Vec<Value> = paths.into_iter().map(|p| json!({"$path": p})).collect();
            json!([depot, entries])
        })
        .collect();
    Ok(json!({"$dict": rows}))
}

/// Port of `depotcache_manifests` (`probe.py:412`).
pub fn depotcache_manifests(steam_home: std::path::PathBuf) -> Result<serde_json::Value, String> {
    let home = path_text(&steam_home);
    let groups = cached_groups(&home)?;
    let mut rows = Vec::new();
    for (depot, paths) in groups {
        if let Some(last) = paths.last() {
            let name = support::py_path_name(last);
            let manifest = manifest_name_parts(&name).map(|(_, m)| m).unwrap_or(0);
            rows.push(json!([depot, manifest]));
        }
    }
    if rows.is_empty() {
        Ok(json!({}))
    } else {
        Ok(json!({"$dict": rows}))
    }
}
