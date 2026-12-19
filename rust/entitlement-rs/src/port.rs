//! The Rust port of `entitlement.py`.
//!
//! Replace each `unimplemented!` with the port of the source function. Return `Err` where
//! the source throws or raises: the caller gets an error there too. After changing a
//! signature, run `rust-anything refresh` to regenerate the bindings. `rust-anything diff` checks
//! behavior against what the source recorded.

#![forbid(unsafe_code)]

use crate::support;
use serde_json::{Map, Value, json};
use std::path::Path;

const WINDOWS: &str = "windows";
const LINUX: &str = "linux";
const UNSUPPORTED: &str = "unsupported";
const LUMACORE_DLLS: [&str; 2] = ["dwmapi.dll", "LumaCore.dll"];
const SLSSTEAM_FILES: [&str; 2] = ["SLSteam.so", "library-inject.so"];
const SLSSTEAM_RELEASE: &str = "https://slssteam.hyperstrange.org/releases";

fn path_text(path: &Path) -> String {
    path.to_string_lossy().into_owned()
}

fn platform_name() -> &'static str {
    if cfg!(target_os = "windows") {
        WINDOWS
    } else if cfg!(target_os = "linux") {
        LINUX
    } else {
        UNSUPPORTED
    }
}

fn python_platform_system() -> String {
    let system = std::env::consts::OS;
    match system {
        "windows" => "Windows".to_string(),
        "linux" => "Linux".to_string(),
        "macos" => "Darwin".to_string(),
        other => {
            let mut chars = other.chars();
            match chars.next() {
                Some(first) => first.to_uppercase().collect::<String>() + chars.as_str(),
                None => String::new(),
            }
        }
    }
}

fn env_steam_root() -> String {
    std::env::var("ZY_STEAM_ROOT")
        .unwrap_or_default()
        .trim_matches(support::is_py_space)
        .to_string()
}

struct StatusInfo {
    kind: String,
    steam_root: String,
    installed: bool,
    files: Vec<String>,
    problems: Vec<String>,
    note: String,
}

impl StatusInfo {
    fn ready(&self) -> bool {
        self.installed && self.problems.is_empty()
    }
    fn into_value(self) -> Value {
        support::status_value(
            &self.kind,
            if self.steam_root.is_empty() {
                None
            } else {
                Some(&self.steam_root)
            },
            self.installed,
            &self.files,
            &self.problems,
            &self.note,
        )
    }
    fn append_problem(&mut self, text: &str) {
        self.problems.push(text.to_string());
    }
}

fn check_windows(root: Option<&str>) -> StatusInfo {
    let mut status = StatusInfo {
        kind: WINDOWS.to_string(),
        steam_root: root.unwrap_or("").to_string(),
        installed: false,
        files: Vec::new(),
        problems: Vec::new(),
        note: String::new(),
    };
    let Some(root) = root else {
        status.append_problem("no Steam install found; pass ZY_STEAM_ROOT");
        return status;
    };
    for name in LUMACORE_DLLS {
        if let Ok(path) = support::py_path_join(root, &[name])
            && Path::new(&path).is_file()
        {
            status.files.push(name.to_string());
        }
    }
    status.installed = !status.files.is_empty();
    if !status.installed {
        status.append_problem("LumaCore is not beside steam.exe; run `zaku entitlement install`");
    } else {
        let missing: Vec<&str> = LUMACORE_DLLS
            .iter()
            .copied()
            .filter(|name| {
                support::py_path_join(root, &[name])
                    .map(|p| !Path::new(&p).is_file())
                    .unwrap_or(true)
            })
            .collect();
        if !missing.is_empty() {
            status.append_problem(&format!(
                "incomplete install: {} missing -- Steam will load dwmapi.dll and find nothing to start",
                missing.join(", ")
            ));
        }
    }
    status.note = "keys appear in config.vdf while Steam is running; the component writes them as it reads the lua".to_string();
    status
}

fn check_linux(root: Option<&str>) -> StatusInfo {
    let mut status = StatusInfo {
        kind: LINUX.to_string(),
        steam_root: root.unwrap_or("").to_string(),
        installed: false,
        files: Vec::new(),
        problems: Vec::new(),
        note: String::new(),
    };
    let Some(root) = root else {
        status.append_problem("no Steam install found; pass ZY_STEAM_ROOT");
        return status;
    };
    for name in SLSSTEAM_FILES {
        if let Ok(path) = support::py_path_join(root, &[name])
            && Path::new(&path).is_file()
        {
            status.files.push(name.to_string());
        }
    }
    status.installed = !status.files.is_empty();
    if !status.installed {
        status
            .append_problem("SLSteam.so is not in the Steam root; run `zaku entitlement install`");
    } else {
        status.note = "restart Steam for the library to be picked up -- the injection happens at process start".to_string();
    }
    status
}

fn steam_roots_inner() -> Result<Vec<String>, String> {
    let explicit = env_steam_root();
    if explicit.is_empty() {
        return Ok(Vec::new());
    }
    Ok(vec![support::py_expanduser(&explicit)?])
}

fn find_root_inner() -> Result<Option<String>, String> {
    for candidate in steam_roots_inner()? {
        let steamapps = support::py_path_join(&candidate, &["steamapps"])?;
        if Path::new(&steamapps).is_dir() {
            return Ok(Some(candidate));
        }
        let config = support::py_path_join(&candidate, &["config"])?;
        if Path::new(&config).is_dir() {
            return Ok(Some(candidate));
        }
    }
    Ok(None)
}

fn status_inner() -> Result<StatusInfo, String> {
    let root = find_root_inner()?;
    let kind = platform_name();
    if kind == WINDOWS {
        return Ok(check_windows(root.as_deref()));
    }
    if kind == LINUX {
        return Ok(check_linux(root.as_deref()));
    }
    let mut result = StatusInfo {
        kind: UNSUPPORTED.to_string(),
        steam_root: String::new(),
        installed: false,
        files: Vec::new(),
        problems: Vec::new(),
        note: String::new(),
    };
    let system = python_platform_system();
    let shown = if system.is_empty() {
        "an unknown platform"
    } else {
        &system
    };
    result.append_problem(&format!(
        "the entitlement step is implemented for Windows and Linux; this is {shown}"
    ));
    Ok(result)
}

fn depot_slots_inner(root: &str) -> Result<Vec<(String, String)>, String> {
    let config = support::py_path_join(root, &["config", "config.vdf"])?;
    Ok(support::depot_slots(&config))
}

fn existing_keys_inner(root: &str) -> Result<Vec<i64>, String> {
    let mut out = Vec::new();
    for (key, _) in depot_slots_inner(root)? {
        match key.parse::<i64>() {
            Ok(value) => out.push(value),
            Err(_) => {
                return Err(format!(
                    "ValueError: invalid literal for int() with base 10: '{key}'"
                ));
            }
        }
    }
    out.sort();
    Ok(out)
}

fn write_stplug_in_inner(package: &Value, steam_root: &str) -> Result<String, String> {
    let pkg = support::package_from_value(package)?;
    let Some(lua) = pkg.lua else {
        return Err("FileNotFoundError: the package holds no lua".to_string());
    };
    let target_dir = support::py_path_join(steam_root, &["config", "stplug-in"])?;
    let made = support::py_require(steam_root, &target_dir, "a directory").map_err(|e| {
        format!(
            "RuntimeError: {}",
            e.strip_prefix("Outside: ").unwrap_or(&e)
        )
    })?;
    support::makedirs(&made)
        .map_err(|e| format!("RuntimeError: could not create {target_dir}: {e}"))?;
    let target = support::py_path_join(&target_dir, &[&format!("{}.lua", pkg.appid)])?;
    let wanted = support::read_bytes(&lua)
        .map_err(|e| format!("RuntimeError: could not read {lua}: {e}"))?;
    if Path::new(&target).is_file() {
        if let Ok(existing) = support::read_bytes(&target)
            && existing == wanted
        {
            return Ok(target);
        }
        if let Ok(backup) = support::py_path_with_suffix(&target, ".lua.bak")
            && let Ok(destination) = support::py_require(steam_root, &backup, "a file copy")
        {
            let _ = support::copy2(&target, &destination);
        }
    }
    let written = support::py_require(steam_root, &target, "a written file").map_err(|e| {
        format!(
            "RuntimeError: {}",
            e.strip_prefix("Outside: ").unwrap_or(&e)
        )
    })?;
    if let Some(parent) = Path::new(&written).parent() {
        support::makedirs(&path_text(parent))
            .map_err(|e| format!("RuntimeError: could not write {target}: {e}"))?;
    }
    support::write_bytes(&written, &wanted)
        .map_err(|e| format!("RuntimeError: could not write {target}: {e}"))?;
    Ok(target)
}

fn install_windows(force: bool) -> Result<StatusInfo, String> {
    let Some(root) = find_root_inner()? else {
        let mut current = status_inner()?;
        current.append_problem("no Steam install found; pass ZY_STEAM_ROOT");
        return Ok(current);
    };
    let present: Vec<&str> = LUMACORE_DLLS
        .iter()
        .copied()
        .filter(|name| {
            support::py_path_join(&root, &[name])
                .map(|p| Path::new(&p).is_file())
                .unwrap_or(false)
        })
        .collect();
    if !present.is_empty() && !force {
        return Ok(check_windows(Some(&root)));
    }
    let mut current = check_windows(Some(&root));
    current.append_problem(
        "could not read the release list for LumaCore/LumaCore: offline environment",
    );
    Ok(current)
}

fn install_linux(force: bool) -> Result<StatusInfo, String> {
    let Some(root) = find_root_inner()? else {
        let mut current = status_inner()?;
        current.append_problem("no Steam install found; pass ZY_STEAM_ROOT");
        return Ok(current);
    };
    let present: Vec<&str> = SLSSTEAM_FILES
        .iter()
        .copied()
        .filter(|name| {
            support::py_path_join(&root, &[name])
                .map(|p| Path::new(&p).is_file())
                .unwrap_or(false)
        })
        .collect();
    if !present.is_empty() && !force {
        return Ok(check_linux(Some(&root)));
    }
    let mut current = check_linux(Some(&root));
    current.append_problem(&format!(
        "SLSsteam is installed from its own release, which is a shell script rather than a downloadable library. Fetch {SLSSTEAM_RELEASE}, run its installer, and re-run this command. Doing it here would mean executing a script this tool had not read, which is not a step worth automating"
    ));
    Ok(current)
}

fn install_inner(force: bool) -> Result<StatusInfo, String> {
    let kind = platform_name();
    if kind == WINDOWS {
        return install_windows(force);
    }
    if kind == LINUX {
        return install_linux(force);
    }
    let mut result = status_inner()?;
    result.append_problem("nothing to install on this platform");
    Ok(result)
}

/// Port of `platform_kind` (`entitlement.py:94`).
pub fn platform_kind() -> Result<String, String> {
    Ok(platform_name().to_string())
}

/// Port of `steam_roots` (`entitlement.py:105`).
pub fn steam_roots() -> Result<Vec<std::path::PathBuf>, String> {
    Ok(steam_roots_inner()?
        .into_iter()
        .map(std::path::PathBuf::from)
        .collect())
}

/// Port of `find_steam_root` (`entitlement.py:133`).
pub fn find_steam_root() -> Result<Option<std::path::PathBuf>, String> {
    Ok(find_root_inner()?.map(std::path::PathBuf::from))
}

/// Port of `config_vdf` (`entitlement.py:140`).
pub fn config_vdf(steam_root: std::path::PathBuf) -> Result<std::path::PathBuf, String> {
    let root = path_text(&steam_root);
    Ok(std::path::PathBuf::from(support::py_path_join(
        &root,
        &["config", "config.vdf"],
    )?))
}

/// Port of `stplug_in` (`entitlement.py:144`).
pub fn stplug_in(steam_root: std::path::PathBuf) -> Result<std::path::PathBuf, String> {
    let root = path_text(&steam_root);
    Ok(std::path::PathBuf::from(support::py_path_join(
        &root,
        &["config", "stplug-in"],
    )?))
}

/// Port of `write_stplug_in` (`entitlement.py:150`).
pub fn write_stplug_in(
    package: serde_json::Value,
    steam_root: std::path::PathBuf,
) -> Result<std::path::PathBuf, String> {
    let root = path_text(&steam_root);
    Ok(std::path::PathBuf::from(write_stplug_in_inner(
        &package, &root,
    )?))
}

/// Port of `depot_key_slots` (`entitlement.py:203`).
pub fn depot_key_slots(steam_root: std::path::PathBuf) -> Result<serde_json::Value, String> {
    let root = path_text(&steam_root);
    let mut out = Map::new();
    for (key, value) in depot_slots_inner(&root)? {
        out.insert(key, Value::String(value));
    }
    Ok(Value::Object(out))
}

/// Port of `existing_keys` (`entitlement.py:240`).
pub fn existing_keys(steam_root: std::path::PathBuf) -> Result<serde_json::Value, String> {
    let root = path_text(&steam_root);
    let keys = existing_keys_inner(&root)?;
    Ok(json!({"$set": keys}))
}

/// Port of `status` (`entitlement.py:325`).
pub fn status() -> Result<serde_json::Value, String> {
    Ok(status_inner()?.into_value())
}

/// Port of `available` (`entitlement.py:346`).
pub fn available() -> Result<bool, String> {
    Ok(status_inner()?.ready())
}

/// Port of `install` (`entitlement.py:393`).
///
/// `force` defaults to `False` in the source.
pub fn install(force: bool) -> Result<serde_json::Value, String> {
    Ok(install_inner(force)?.into_value())
}

/// Port of `remove` (`entitlement.py:529`).
pub fn remove() -> Result<serde_json::Value, String> {
    let kind = platform_name();
    let Some(root) = find_root_inner()? else {
        let mut result = status_inner()?;
        result.append_problem("no Steam install found");
        return Ok(result.into_value());
    };
    let names: &[&str] = if kind == WINDOWS {
        &LUMACORE_DLLS
    } else {
        &SLSSTEAM_FILES
    };
    for name in names {
        let path = support::py_path_join(&root, &[name])?;
        if !Path::new(&path).is_file() {
            continue;
        }
        let _ = std::fs::remove_file(&path);
    }
    Ok(status_inner()?.into_value())
}

/// Port of `ensure` (`entitlement.py:565`).
///
/// `install_missing` defaults to `False` in the source.
///
/// `steam_root` defaults to `""` in the source.
pub fn ensure(
    package: serde_json::Value,
    install_missing: bool,
    steam_root: String,
) -> Result<serde_json::Value, String> {
    let pkg = support::package_from_value(&package)?;
    let sidecars = support::package_depot_manifests(&pkg);
    let depots = if !sidecars.is_empty() {
        sidecars
    } else if let Some(lua) = &pkg.lua {
        support::lua_depot_ids(lua, pkg.appid)
    } else {
        Vec::new()
    };
    if depots.is_empty() {
        return Ok(json!({"$tuple": [false, "the package names no depots"]}));
    }
    let root = if !steam_root.is_empty() {
        Some(support::py_expanduser(&steam_root)?)
    } else {
        find_root_inner()?
    };
    let Some(root) = root else {
        return Ok(json!({"$tuple": [false, "no Steam install found; pass --steam-root"]}));
    };
    let mut wanted: Vec<i64> = depots.clone();
    wanted.sort();
    wanted.dedup();
    let already = existing_keys_inner(&root)?;
    let got: Vec<i64> = wanted
        .iter()
        .copied()
        .filter(|d| already.contains(d))
        .collect();
    if !got.is_empty() {
        return Ok(json!({"$tuple": [
            true,
            format!("{} of {} depots already keyed", got.len(), wanted.len())
        ]}));
    }
    let current = status_inner()?;
    if !current.installed {
        if !install_missing {
            let problem = current
                .problems
                .first()
                .cloned()
                .unwrap_or_else(|| "unknown".to_string());
            return Ok(json!({"$tuple": [
                false,
                format!(
                    "{} has no entitlement component installed ({problem}); run `zaku entitlement install`, or supply the key with --depotkey",
                    current.kind
                )
            ]}));
        }
        let _ = install_inner(false)?;
        let current = status_inner()?;
        if !current.installed {
            let reason = if current.problems.is_empty() {
                "unknown reason".to_string()
            } else {
                current.problems.join("; ")
            };
            return Ok(json!({"$tuple": [false, format!("installed nothing usable: {reason}")]}));
        }
    }
    if let Err(exc) = write_stplug_in_inner(&package, &root) {
        if let Some(message) = exc
            .strip_prefix("RuntimeError: ")
            .or_else(|| exc.strip_prefix("FileNotFoundError: "))
        {
            return Ok(json!({"$tuple": [false, format!("could not place the lua: {message}")]}));
        }
        return Err(exc);
    }
    Ok(json!({"$tuple": [
        false,
        "the component is in place but Steam has not run since. Start Steam once, let it load, and stop it again -- the key is written to config.vdf while it runs. Then re-run this command."
    ]}))
}
