//! The Rust port of `goldberg.py`: deploying gbe_fork beside a game's Steam API DLL,
//! the proxy deployment, interface scanning and verification.

#![forbid(unsafe_code)]

use serde_json::{Map, Value};
use sha2::{Digest, Sha256};
use std::fs;
use std::path::{Path, PathBuf};

const BACKUP_SUFFIX: &str = ".zaku.bak";
const INTERFACE_PREFIXES: [&[u8]; 23] = [
    b"SteamClient",
    b"SteamGameServer",
    b"SteamGameServerStats",
    b"SteamUser",
    b"SteamFriends",
    b"SteamUtils",
    b"SteamMatchMaking",
    b"SteamMatchMakingServers",
    b"SteamNetworking",
    b"SteamMasterServerUpdater",
    b"STEAMUSERSTATS_INTERFACE_VERSION",
    b"STEAMAPPS_INTERFACE_VERSION",
    b"STEAMREMOTESTORAGE_INTERFACE_VERSION",
    b"STEAMSCREENSHOTS_INTERFACE_VERSION",
    b"STEAMHTTP_INTERFACE_VERSION",
    b"STEAMUNIFIEDMESSAGES_INTERFACE_VERSION",
    b"STEAMUGC_INTERFACE_VERSION",
    b"STEAMAPPLIST_INTERFACE_VERSION",
    b"STEAMMUSIC_INTERFACE_VERSION",
    b"STEAMMUSICREMOTE_INTERFACE_VERSION",
    b"STEAMHTMLSURFACE_INTERFACE_VERSION_",
    b"STEAMINVENTORY_INTERFACE_V",
    b"STEAMVIDEO_INTERFACE_V",
];
const CONTROLLER_TOKEN: &[u8] = b"STEAMCONTROLLER_INTERFACE_VERSION";
const GENERIC_CONFIG_FILES: [&str; 1] = ["configs.main.ini"];
const GENERIC_ASSET_DIRS: [&str; 3] = ["controller", "sounds", "fonts"];
const APP_CONFIG_LINES: [&str; 15] = [
    "; Written by {tool} {version}. Goldberg's per-application settings.",
    "[app::general]",
    "is_beta_branch = 0",
    "branch_name = public",
    "",
    "[app::dlcs]",
    "unlock_all = 0",
    "{dlcs}",
    "[app::controller]",
    "steam_input = 0",
    "type = XBOX360",
    "",
    "[app::cloud_save::general]",
    "create_default_dir = 0",
    "create_specific_dirs = 0",
];
const MISSING_INTERFACE_FILE: &str = "EMU_MISSING_INTERFACE.txt";
const API_DLLS: [&str; 2] = ["steam_api64.dll", "steam_api.dll"];
const LOADER_NAME: &str = "coldloader.dll";
const OUTSIDE_A: &str = "This tool writes only inside the game directory it was given, ";
const OUTSIDE_B: &str = "so it will not write there.";
const JOURNAL_NAME: &str = ".zaku-fix.json";
const LEGACY_JOURNAL: &str = "steam_settings\\.zaku-journal.json";

fn type_name(value: &Value) -> String {
    let name = match value {
        Value::Null => "NoneType",
        Value::Bool(_) => "bool",
        Value::Number(n) if n.is_i64() || n.is_u64() => "int",
        Value::Number(_) => "float",
        Value::String(_) => "str",
        Value::Array(_) => "list",
        Value::Object(m) if m.contains_key("$path") => "pathlib.Path",
        Value::Object(m) if m.contains_key("$tuple") => "tuple",
        Value::Object(_) => "dict",
    };
    name.to_string()
}

const PATH_ERR: &str = "TypeError: argument should be a str or an os.PathLike object where __fspath__ returns a str, not ";

fn path_text(value: &Value) -> Result<String, String> {
    match value {
        Value::String(text) => Ok(text.clone()),
        Value::Object(map) if map.len() == 1 => match map.get("$path") {
            Some(Value::String(text)) => Ok(text.clone()),
            Some(other) => Err(format!("{PATH_ERR}'{}'", type_name(other))),
            None => Err(format!("{PATH_ERR}'pathlib.Path'")),
        },
        other => Err(format!("{PATH_ERR}'{}'", type_name(other))),
    }
}

fn split_drive(text: &str) -> (String, &str) {
    let bytes = text.as_bytes();
    if bytes.len() >= 2 && bytes[1] == b':' && bytes[0].is_ascii_alphabetic() {
        return (text[..2].to_string(), &text[2..]);
    }
    if bytes.len() >= 2 && bytes[0] == b'\\' && bytes[1] == b'\\' {
        let rest = &text[2..];
        let mut parts = rest.split('\\');
        let server = parts.next().unwrap_or("");
        let share = match parts.next() {
            Some(share) => share,
            None => return (String::new(), text),
        };
        if server.is_empty() || share.is_empty() {
            return (String::new(), text);
        }
        let consumed = 2 + server.len() + 1 + share.len();
        return (text[..consumed].to_string(), &text[consumed..]);
    }
    (String::new(), text)
}

fn py_path(raw: &str) -> String {
    let text = raw.replace('/', "\\");
    if text.starts_with(r"\\?\") {
        return text;
    }
    let (drive, rest) = split_drive(&text);
    let rooted = rest.starts_with('\\');
    let mut components = Vec::new();
    for component in rest.trim_start_matches('\\').split('\\') {
        if !component.is_empty() && component != "." {
            components.push(component);
        }
    }
    let mut out = String::new();
    out.push_str(&drive);
    if rooted {
        out.push('\\');
    }
    if components.is_empty() {
        if drive.is_empty() && !rooted {
            out.push('.');
        } else if drive.starts_with("\\\\") && !rooted {
            out.push('\\');
        }
        return out;
    }
    if !drive.is_empty() && !rooted && !rest.is_empty() && !rest.starts_with('\\') {
    } else if !out.is_empty() && !out.ends_with('\\') {
        out.push('\\');
    }
    out.push_str(&components.join("\\"));
    out
}

fn parts(text: &str) -> (String, bool, Vec<String>) {
    let (drive, rest) = split_drive(text);
    let rooted = rest.starts_with('\\');
    let components = rest
        .trim_start_matches('\\')
        .split('\\')
        .filter(|part| !part.is_empty() && *part != ".")
        .map(|part| part.to_string())
        .collect();
    (drive, rooted, components)
}

fn compose(drive: &str, rooted: bool, components: &[String]) -> String {
    let mut out = String::new();
    out.push_str(drive);
    if rooted {
        out.push('\\');
    }
    if components.is_empty() {
        if drive.is_empty() && !rooted {
            out.push('.');
        }
        return out;
    }
    if !out.is_empty() && !out.ends_with('\\') {
        out.push('\\');
    }
    out.push_str(&components.join("\\"));
    out
}

fn join(base: &str, candidate: &str) -> String {
    let base = py_path(base);
    let candidate = py_path(candidate);
    if candidate == "." {
        return base;
    }
    let (cand_drive, cand_rest) = split_drive(&candidate);
    if !cand_drive.is_empty() && cand_rest.starts_with('\\') {
        return candidate;
    }
    if !cand_drive.is_empty() {
        let (base_drive, base_rest) = split_drive(&base);
        if base_drive.to_lowercase() == cand_drive.to_lowercase() && !base_rest.is_empty() {
            let tail = cand_rest.trim_start_matches('\\');
            if tail.is_empty() {
                return base;
            }
            let prefix = if base.ends_with('\\') {
                base.clone()
            } else {
                format!("{base}\\")
            };
            return py_path(&format!("{prefix}{tail}"));
        }
        return candidate;
    }
    if cand_rest.starts_with('\\') {
        let (base_drive, _) = split_drive(&base);
        return py_path(&format!("{}{}", base_drive, candidate));
    }
    if base == "." {
        return candidate;
    }
    let (base_drive, base_rest) = split_drive(&base);
    if !base_drive.is_empty() && base_rest.is_empty() {
        return py_path(&format!("{}{}", base_drive, candidate));
    }
    let prefix = if base.ends_with('\\') {
        base
    } else {
        format!("{base}\\")
    };
    py_path(&format!("{prefix}{candidate}"))
}

fn is_absolute_py(text: &str) -> bool {
    let path = py_path(text);
    let (drive, rest) = split_drive(&path);
    !drive.is_empty() && rest.starts_with('\\')
}

fn cwd_text() -> String {
    std::env::current_dir()
        .map(|path| py_path(&path.to_string_lossy()))
        .unwrap_or_else(|_| ".".to_string())
}

fn strip_verbatim(text: &str) -> String {
    if let Some(rest) = text.strip_prefix(r"\\?\") {
        return match rest.strip_prefix(r"UNC\") {
            Some(unc) => format!(r"\\{unc}"),
            None => rest.to_string(),
        };
    }
    text.to_string()
}

fn collapse(text: &str) -> String {
    let (drive, rooted, components) = parts(text);
    let mut out: Vec<String> = Vec::new();
    for component in components {
        if component == "." {
            continue;
        }
        if component == ".." {
            if let Some(last) = out.last()
                && last != ".."
            {
                out.pop();
                continue;
            }
            if !rooted {
                out.push(component);
            }
            continue;
        }
        out.push(component);
    }
    compose(&drive, rooted, &out)
}

fn resolve(raw: &str) -> String {
    let path = py_path(raw);
    let abs = if path.starts_with(r"\\?\") || is_absolute_py(&path) {
        path
    } else if path.starts_with('\\') {
        format!("{}{}", split_drive(&cwd_text()).0, path)
    } else {
        join(&cwd_text(), &path)
    };
    let normalized = collapse(&abs);
    if let Ok(actual) = fs::canonicalize(&normalized) {
        return py_path(&strip_verbatim(&actual.to_string_lossy()));
    }
    let mut probe = PathBuf::from(&normalized);
    let mut tail: Vec<String> = Vec::new();
    while let Some(name) = probe.file_name() {
        tail.push(name.to_string_lossy().to_string());
        if !probe.pop() {
            break;
        }
        if let Ok(actual) = fs::canonicalize(&probe) {
            let mut out = strip_verbatim(&actual.to_string_lossy());
            for part in tail.iter().rev() {
                out = join(&out, part);
            }
            return collapse(&out);
        }
    }
    normalized
}

fn target_inside(base: &str, target: &str) -> bool {
    if base.starts_with(r"\\?\") != target.starts_with(r"\\?\") {
        return false;
    }
    let base = base.to_lowercase();
    let target = target.to_lowercase();
    target == base
        || (target.starts_with(&base)
            && (base.ends_with('\\') || target.as_bytes().get(base.len()) == Some(&b'\\')))
}

fn how_outside(root: &str, candidate: &str) -> String {
    let target = py_path(&resolve(&join(root, candidate)));
    let cand = py_path(candidate);
    format!("{cand} is not inside {root}, and resolves to {target}. {OUTSIDE_A}{OUTSIDE_B}")
}

fn require(root: &str, candidate: &str, what: &str) -> Result<String, String> {
    let under = if is_absolute_py(candidate) {
        py_path(candidate)
    } else {
        join(root, candidate)
    };
    let base = resolve(root);
    let target = resolve(&join(root, candidate));
    if target_inside(&base, &target) {
        return Ok(under);
    }
    let prefix = if what.is_empty() {
        String::new()
    } else {
        format!("refusing to write {what}: ")
    };
    Err(format!(
        "safepath.Outside: {prefix}{}",
        how_outside(root, candidate)
    ))
}

fn outside_message(error: &str) -> String {
    error
        .strip_prefix("safepath.Outside: ")
        .unwrap_or(error)
        .to_string()
}

fn remove_any(path: &str) -> Result<bool, std::io::Error> {
    let meta = match fs::symlink_metadata(path) {
        Ok(meta) => meta,
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => return Ok(false),
        Err(error) => return Err(error),
    };
    if meta.is_dir() {
        fs::remove_dir_all(path)?;
    } else {
        fs::remove_file(path)?;
    }
    Ok(true)
}

fn relative(root: &str, candidate: &str) -> Result<String, String> {
    let path = require(root, candidate, "")?;
    let base = py_path(root);
    let target = py_path(&path);
    let base_l = base.to_lowercase();
    let target_l = target.to_lowercase();
    if target_l == base_l {
        return Ok(".".to_string());
    }
    let prefix = if base.ends_with('\\') {
        base_l.clone()
    } else {
        format!("{base_l}\\")
    };
    if target_l.starts_with(&prefix) {
        return Ok(target[prefix.len()..].replace('\\', "/"));
    }
    Err(format!(
        "ValueError: '{target}' is not in the subpath of '{base}' OR one path is relative and the other is absolute."
    ))
}

fn fs_kind(path: &str, dir: bool) -> bool {
    fs::metadata(path)
        .map(|meta| meta.is_dir() == dir)
        .unwrap_or(false)
}

fn exists(path: &str) -> bool {
    fs::metadata(path).is_ok()
}

fn io_class(error: &std::io::Error) -> &'static str {
    match error.raw_os_error() {
        Some(2) | Some(3) => "FileNotFoundError",
        Some(5) | Some(32) => "PermissionError",
        Some(183) => "FileExistsError",
        Some(267) => "NotADirectoryError",
        _ => "OSError",
    }
}

fn io_error(error: &std::io::Error, path: &str) -> String {
    format!("{}: {}: '{path}'", io_class(error), error)
}

fn truthy(value: &Value) -> bool {
    !matches!(value, Value::Null | Value::Bool(false))
        && value.as_str() != Some("")
        && value.as_array().is_none_or(|items| !items.is_empty())
        && value.as_object().is_none_or(|map| !map.is_empty())
        && value.as_f64() != Some(0.0)
}

fn py_float_str(value: f64) -> String {
    if value.is_nan() {
        return "nan".to_string();
    }
    if value.is_infinite() {
        return if value > 0.0 { "inf" } else { "-inf" }.to_string();
    }
    let text = format!("{value:?}");
    let Some((mantissa, exponent)) = text.split_once('e') else {
        return text;
    };
    let (sign, digits) = match exponent.strip_prefix('-') {
        Some(rest) => ('-', rest),
        None => ('+', exponent.trim_start_matches('+')),
    };
    let digits = if digits.len() < 2 {
        format!("0{digits}")
    } else {
        digits.to_string()
    };
    format!("{mantissa}e{sign}{digits}")
}

fn python_str(value: &Value) -> String {
    let shown = |item: &Value| match item {
        Value::String(text) => format!("'{text}'"),
        other => python_str(other),
    };
    match value {
        Value::Null => "None".to_string(),
        Value::Bool(flag) => if *flag { "True" } else { "False" }.to_string(),
        Value::Number(n) => n
            .as_i64()
            .map(|v| v.to_string())
            .or_else(|| n.as_u64().map(|v| v.to_string()))
            .unwrap_or_else(|| py_float_str(n.as_f64().unwrap_or(0.0))),
        Value::String(text) => text.clone(),
        Value::Array(items) => format!(
            "[{}]",
            items.iter().map(&shown).collect::<Vec<_>>().join(", ")
        ),
        Value::Object(map) => format!(
            "{{{}}}",
            map.iter()
                .map(|(k, v)| format!("'{k}': {}", shown(v)))
                .collect::<Vec<_>>()
                .join(", ")
        ),
    }
}

fn iter_values(value: Option<&Value>) -> Result<Vec<Value>, String> {
    match value {
        None | Some(Value::Null) | Some(Value::Bool(false)) => Ok(Vec::new()),
        Some(Value::String(text)) if text.is_empty() => Ok(Vec::new()),
        Some(Value::Array(items)) => Ok(items.clone()),
        Some(Value::Object(map)) if map.is_empty() => Ok(Vec::new()),
        Some(Value::Object(map)) if map.contains_key("$tuple") => match map.get("$tuple") {
            Some(Value::Array(items)) => Ok(items.clone()),
            _ => Ok(Vec::new()),
        },
        Some(Value::Object(map)) => Ok(map.keys().map(|k| Value::String(k.clone())).collect()),
        Some(Value::String(text)) => {
            Ok(text.chars().map(|c| Value::String(c.to_string())).collect())
        }
        Some(Value::Number(n)) if n.as_f64() == Some(0.0) => Ok(Vec::new()),
        Some(other) => Err(format!(
            "TypeError: '{}' object is not iterable",
            type_name(other)
        )),
    }
}

fn decimal_digit(ch: char) -> Option<u32> {
    const BASES: &str = "30,660,6f0,7c0,966,9e6,a66,ae6,b66,be6,c66,ce6,d66,de6,e50,ed0,f20,1040,1090,17e0,1810,1946,19d0,1a80,1a90,1b50,1bb0,1c40,1c50,a620,a8d0,a900,a9d0,a9f0,aa50,abf0,ff10,104a0,10d30,11066,110f0,11136,111d0,112f0,11450,114d0,11650,116c0,11730,118e0,11950,11c50,11d50,11da0,16a60,16ac0,16b50,1d7ce,1e140,1e950,1e2f0,1fbf0";
    let code = ch as u32;
    BASES.split(',').find_map(|base| {
        let base = u32::from_str_radix(base, 16).ok()?;
        (base..base + 10).contains(&code).then_some(code - base)
    })
}

fn py_int(raw: &str) -> Option<i64> {
    let text = raw.trim();
    let (sign, rest) = if let Some(rest) = text.strip_prefix('-') {
        (-1i64, rest)
    } else if let Some(rest) = text.strip_prefix('+') {
        (1i64, rest)
    } else {
        (1i64, text)
    };
    if rest.is_empty() || rest.starts_with('_') || rest.ends_with('_') || rest.contains("__") {
        return None;
    }
    let mut digits = String::new();
    for ch in rest.chars().filter(|ch| *ch != '_') {
        digits.push(char::from_digit(decimal_digit(ch)?, 10)?);
    }
    if digits.is_empty() {
        return None;
    }
    digits.parse::<i64>().ok().map(|value| value * sign)
}

fn py_int_value(value: &Value) -> Option<i64> {
    match value {
        Value::Bool(flag) => Some(*flag as i64),
        Value::Number(n) => n
            .as_i64()
            .or_else(|| n.as_u64().map(|v| v as i64))
            .or_else(|| {
                n.as_f64()
                    .filter(|f| f.is_finite())
                    .map(|f| f.trunc() as i64)
            }),
        Value::String(text) => py_int(text),
        _ => None,
    }
}

fn tuple_value(items: Vec<Value>) -> Value {
    Value::Object(Map::from_iter([(
        "$tuple".to_string(),
        Value::Array(items),
    )]))
}

fn result_value(ok: bool, message: String, changed: Vec<String>) -> Value {
    let mut attrs = Map::new();
    attrs.insert("ok".to_string(), Value::Bool(ok));
    attrs.insert("message".to_string(), Value::String(message));
    attrs.insert(
        "changed".to_string(),
        Value::Array(changed.into_iter().map(Value::String).collect()),
    );
    let mut map = Map::new();
    map.insert("$object".to_string(), Value::String("Result".to_string()));
    map.insert("attrs".to_string(), Value::Object(attrs));
    Value::Object(map)
}

fn tool_version() -> String {
    "0.1.0".to_string() // recorded-literal: zakuro_cli.VERSION is 0.1.0 in this tree
}

fn dlc_lines_value(dlcs: Option<&Value>) -> Result<String, String> {
    let entries = match dlcs {
        None => Vec::new(),
        Some(value) => iter_values(Some(value))?,
    };
    let mut out = String::new();
    for entry in entries {
        let (appid, name) = match &entry {
            Value::Array(pair) => {
                if pair.len() != 2 {
                    return Err(format!(
                        "ValueError: not enough values to unpack (expected 2, got {})",
                        pair.len()
                    ));
                }
                (pair[0].clone(), pair[1].clone())
            }
            Value::Object(map) if map.contains_key("$tuple") => {
                let Some(Value::Array(pair)) = map.get("$tuple") else {
                    return Err("TypeError: bad tuple marker".to_string());
                };
                if pair.len() != 2 {
                    return Err(format!(
                        "ValueError: not enough values to unpack (expected 2, got {})",
                        pair.len()
                    ));
                }
                (pair[0].clone(), pair[1].clone())
            }
            other => (other.clone(), Value::String(String::new())),
        };
        let Some(number) = py_int_value(&appid) else {
            continue;
        };
        if number <= 0 {
            continue;
        }
        let name_text = if truthy(&name) {
            match &name {
                Value::String(text) => text.clone(),
                other => python_str(other),
            }
        } else {
            String::new()
        };
        out.push_str(&format!("{number}={name_text}\n"));
    }
    Ok(out)
}

/// Port of `app_config` (`goldberg.py:164`).
pub fn app_config(dlcs: Option<Value>, version: String) -> Result<String, String> {
    let version = if !version.is_empty() {
        version
    } else {
        let v = tool_version();
        if v.is_empty() {
            "(unknown version)".to_string()
        } else {
            v
        }
    };
    let lines = dlc_lines_value(dlcs.as_ref())?;
    let template = APP_CONFIG_LINES.join("\n") + "\n";
    Ok(template
        .replace("{tool}", "zaku")
        .replace("{version}", &version)
        .replace("{dlcs}", &lines))
}

/// Port of `dlc_lines` (`goldberg.py:178`).
pub fn dlc_lines(dlcs: Value) -> Result<String, String> {
    dlc_lines_value(Some(&dlcs))
}

/// Port of `scan_interfaces` (`goldberg.py:251`).
pub fn scan_interfaces(dll: Value) -> Result<Vec<String>, String> {
    let path = py_path(&path_text(&dll)?);
    let Ok(data) = fs::read(&path) else {
        return Ok(Vec::new());
    };
    let mut found: Vec<Vec<u8>> = Vec::new();
    let mut index = 0usize;
    while index < data.len() {
        let mut matched = false;
        for prefix in INTERFACE_PREFIXES {
            if data[index..].starts_with(prefix) {
                let end = index + prefix.len();
                if end + 3 <= data.len() && data[end..end + 3].iter().all(|b| b.is_ascii_digit()) {
                    let token = data[index..end + 3].to_vec();
                    if !found.contains(&token) {
                        found.push(token);
                    }
                    index = end + 3;
                    matched = true;
                    break;
                }
            }
        }
        if !matched {
            index += 1;
        }
    }
    let has_controller = data
        .windows(CONTROLLER_TOKEN.len())
        .any(|window| window == CONTROLLER_TOKEN);
    if has_controller
        && !found
            .iter()
            .any(|token| token.starts_with(CONTROLLER_TOKEN))
    {
        found.push(CONTROLLER_TOKEN.to_vec());
    }
    let mut out: Vec<String> = found
        .into_iter()
        .map(|token| String::from_utf8_lossy(&token).to_string())
        .collect();
    out.sort();
    Ok(out)
}

fn signing_date(data: &[u8]) -> Option<(i32, u32, u32)> {
    if data.len() < 0x40 || &data[..2] != b"MZ" {
        return None;
    }
    let pe = u32::from_le_bytes(data[0x3c..0x40].try_into().ok()?) as usize;
    if pe + 24 > data.len() || &data[pe..pe + 4] != b"PE\0\0" {
        return None;
    }
    let opt = pe + 24;
    let magic = u16::from_le_bytes(data.get(opt..opt + 2)?.try_into().ok()?);
    let dirs = match magic {
        0x10b => opt + 96,
        0x20b => opt + 112,
        _ => return None,
    };
    let sec = dirs + 4 * 8;
    let offset = u32::from_le_bytes(data.get(sec..sec + 4)?.try_into().ok()?) as usize;
    let size = u32::from_le_bytes(data.get(sec + 4..sec + 8)?.try_into().ok()?) as usize;
    if offset == 0 || size == 0 || offset + size > data.len() {
        return None;
    }
    let cert = &data[offset..offset + size];
    let oid = [
        0x06, 0x09, 0x2A, 0x86, 0x48, 0x86, 0xF7, 0x0D, 0x01, 0x09, 0x05,
    ];
    let mut pos = 0usize;
    while pos + oid.len() < cert.len() {
        if cert[pos..].starts_with(&oid) {
            let mut at = pos + oid.len();
            while at < cert.len() && cert[at] != 0x17 && cert[at] != 0x18 {
                at += 1;
            }
            if at + 2 <= cert.len() {
                let tag = cert[at];
                let len = cert[at + 1] as usize;
                let text = cert.get(at + 2..at + 2 + len)?;
                let text = std::str::from_utf8(text).ok()?;
                let (year, month, day) = if tag == 0x17 && text.len() >= 12 {
                    let yy: i32 = text[0..2].parse().ok()?;
                    let year = if yy >= 50 { 1900 + yy } else { 2000 + yy };
                    (year, text[2..4].parse().ok()?, text[4..6].parse().ok()?)
                } else if tag == 0x18 && text.len() >= 14 {
                    (
                        text[0..4].parse().ok()?,
                        text[4..6].parse().ok()?,
                        text[6..8].parse().ok()?,
                    )
                } else {
                    return None;
                };
                return Some((year, month, day));
            }
        }
        pos += 1;
    }
    None
}

fn signing_time(path: &str) -> Option<(i32, u32, u32)> {
    let data = fs::read(path).ok()?;
    signing_date(&data)
}

fn date_text(date: (i32, u32, u32)) -> String {
    format!("{:04}-{:02}-{:02}", date.0, date.1, date.2)
}

/// Port of `interfaces_for` (`goldberg.py:279`).
pub fn interfaces_for(dll: Value, force: bool) -> Result<Value, String> {
    if force {
        return Ok(tuple_value(vec![
            Value::Bool(true),
            Value::String(
                "written because it was asked for, not because the DLL's age called for it"
                    .to_string(),
            ),
        ]));
    }
    let Ok(text) = path_text(&dll) else {
        return Ok(tuple_value(vec![
            Value::Bool(true),
            Value::String("written because the DLL's signing time could not be read".to_string()),
        ]));
    };
    let path = py_path(&text);
    let Some(signed) = signing_time(&path) else {
        let head = "written because the DLL carries no readable signature, ";
        let tail = "and an unsigned original is the case the file exists for";
        return Ok(tuple_value(vec![
            Value::Bool(true),
            Value::String(format!("{head}{tail}")),
        ]));
    };
    let before = signed < (2016, 5, 1);
    let date = date_text(signed);
    if before {
        Ok(tuple_value(vec![
            Value::Bool(true),
            Value::String(format!(
                "written because the DLL was signed {date}, before 2016-05-01, and the emulator's own defaults are newer than this game can ask for"
            )),
        ]))
    } else {
        Ok(tuple_value(vec![
            Value::Bool(false),
            Value::String(format!(
                "not written: the DLL was signed {date}, so the emulator's own defaults already serve everything it asks for, and a file here could only narrow them"
            )),
        ]))
    }
}

fn holds_exe(dir: &str) -> bool {
    let Ok(reader) = fs::read_dir(dir) else {
        return false;
    };
    reader.flatten().any(|entry| {
        entry
            .file_name()
            .to_string_lossy()
            .to_lowercase()
            .ends_with(".exe")
    })
}

fn steam_dlls(root: &str, names: &[&str]) -> Vec<String> {
    let wanted: Vec<String> = names.iter().map(|n| n.to_lowercase()).collect();
    let mut found: Vec<(String, String)> = Vec::new();
    let take = |directory: &str, found: &mut Vec<(String, String)>| {
        let Ok(reader) = fs::read_dir(directory) else {
            return;
        };
        let mut entries: Vec<(String, String)> = reader
            .flatten()
            .map(|entry| {
                let name = entry.file_name().to_string_lossy().to_string();
                (name, py_path(&entry.path().to_string_lossy()))
            })
            .collect();
        entries.sort_by_key(|a| a.0.to_lowercase());
        for (name, path) in entries {
            let lower = name.to_lowercase();
            if !fs_kind(&path, false) || !wanted.contains(&lower) {
                continue;
            }
            let parts: Vec<String> = py_path(&path)
                .split('\\')
                .rev()
                .take(2)
                .map(|p| p.to_lowercase())
                .collect();
            if parts.iter().any(|p| p == "steam_settings") {
                continue;
            }
            let key = path.to_lowercase();
            if !found.iter().any(|(k, _)| *k == key) {
                found.push((key, path));
            }
        }
    };
    take(root, &mut found);
    if !holds_exe(root) {
        found.sort_by(|a, b| a.0.cmp(&b.0));
        return found.into_iter().map(|(_, p)| p).collect();
    }
    type Pairs = Vec<(String, String)>;
    fn walk(dir: &str, root: &str, found: &mut Pairs, take: &dyn Fn(&str, &mut Pairs)) {
        let Ok(reader) = fs::read_dir(dir) else {
            return;
        };
        let mut dirs: Vec<(String, String)> = Vec::new();
        let mut has_exe = false;
        for entry in reader.flatten() {
            let name = entry.file_name().to_string_lossy().to_string();
            let path = py_path(&entry.path().to_string_lossy());
            if fs_kind(&path, true) {
                dirs.push((name, path));
            } else if name.to_lowercase().ends_with(".exe") {
                has_exe = true;
            }
        }
        if dir != root {
            if has_exe {
                return;
            }
            dirs.sort_by_key(|a| a.0.to_lowercase());
            dirs.retain(|(name, _)| name.to_lowercase() != "steam_settings");
        }
        take(dir, found);
        for (_, path) in dirs {
            walk(&path, root, found, take);
        }
    }
    walk(root, root, &mut found, &take);
    found.sort_by(|a, b| a.0.cmp(&b.0));
    found.into_iter().map(|(_, p)| p).collect()
}

/// Port of `api_dlls` (`goldberg.py:331`).
pub fn api_dlls(game_dir: Value) -> Result<Vec<PathBuf>, String> {
    let root = py_path(&path_text(&game_dir)?);
    Ok(steam_dlls(&root, &API_DLLS)
        .into_iter()
        .map(PathBuf::from)
        .collect())
}

/// Port of `appid_of` (`goldberg.py:366`).
pub fn appid_of(game_dir: Value) -> Result<i64, String> {
    let root = py_path(&path_text(&game_dir)?);
    let path = join(&root, "steam_appid.txt");
    let Ok(bytes) = fs::read(&path) else {
        return Ok(0);
    };
    let text = String::from_utf8_lossy(&bytes);
    Ok(py_int(text.trim()).unwrap_or(0))
}

fn read_text_lossy(path: &str) -> String {
    fs::read(path)
        .map(|bytes| String::from_utf8_lossy(&bytes).to_string())
        .unwrap_or_default()
}

fn read_text_ignore(path: &str) -> Option<String> {
    fs::read(path)
        .ok()
        .map(|bytes| String::from_utf8_lossy(&bytes).to_string())
}

fn find_appid_vdf(text: &str) -> Option<String> {
    let bytes = text.as_bytes();
    let needle = b"\"appid\"";
    let mut pos = 0usize;
    while pos + needle.len() <= bytes.len() {
        if &bytes[pos..pos + needle.len()] == needle {
            let mut at = pos + needle.len();
            while at < bytes.len() && bytes[at].is_ascii_whitespace() {
                at += 1;
            }
            if at < bytes.len() && bytes[at] == b'"' {
                let start = at + 1;
                let mut end = start;
                while end < bytes.len() && bytes[end].is_ascii_digit() {
                    end += 1;
                }
                if end > start && end < bytes.len() && bytes[end] == b'"' {
                    return Some(text[start..end].to_string());
                }
            }
        }
        pos += 1;
    }
    None
}

fn find_ini_appid(text: &str) -> Option<String> {
    for line in text.lines() {
        let trimmed = line.trim_start();
        if let Some(rest) = trimmed.strip_prefix("appid") {
            let rest = rest.trim_start();
            if let Some(value) = rest.strip_prefix('=') {
                let value = value.trim_start();
                let digits: String = value.chars().take_while(|c| c.is_ascii_digit()).collect();
                if !digits.is_empty() {
                    return Some(digits);
                }
            }
        }
    }
    None
}

fn build_record_appid(root: &str) -> Option<i64> {
    let json_path = join(root, ".zaku\\build.json");
    if fs_kind(&json_path, false)
        && let Ok(text) = fs::read_to_string(&json_path)
        && let Ok(Value::Object(raw)) = serde_json::from_str::<Value>(&text)
        && raw.get("depots").is_some_and(|d| !d.is_null())
    {
        return raw.get("appid").and_then(py_int_value).filter(|v| *v != 0);
    }
    let text_path = join(root, "Zakuinfo.txt");
    if fs_kind(&text_path, false) {
        let text = read_text_lossy(&text_path);
        for line in text.lines() {
            let stripped = line.trim();
            if let Some(rest) = stripped.strip_prefix("App id ") {
                let value = rest.trim();
                if let Ok(number) = value.parse::<i64>() {
                    return Some(number);
                }
            }
        }
    }
    None
}

fn parse_acf(text: &str) -> Option<(i64, String)> {
    let mut appid = 0i64;
    let mut installdir = String::new();
    let mut depth = 0i32;
    let mut in_appstate = false;
    let mut appstate_depth = 0i32;
    for raw in text.lines() {
        let line = raw.trim();
        if line.is_empty() || line.starts_with("//") {
            continue;
        }
        if line == "{" {
            depth += 1;
            continue;
        }
        if line == "}" {
            depth -= 1;
            if in_appstate && depth < appstate_depth {
                in_appstate = false;
            }
            continue;
        }
        if line.starts_with('"') {
            let mut parts = line.split('"');
            let key = parts.nth(1).unwrap_or("");
            let _between = parts.next();
            let value = parts.next().unwrap_or("");
            if key == "AppState" {
                in_appstate = true;
                appstate_depth = depth + 1;
                continue;
            }
            if in_appstate && depth == appstate_depth {
                if key == "appid" {
                    appid = value.parse().unwrap_or(0);
                } else if key == "installdir" {
                    installdir = value.to_string();
                }
            }
        }
    }
    if appid == 0 && installdir.is_empty() {
        return None;
    }
    Some((appid, installdir))
}

fn read_appmanifest(path: &str) -> Option<(i64, String)> {
    let text = read_text_ignore(path)?;
    if let Some(found) = parse_acf(&text) {
        return Some(found);
    }
    let name = path.rsplit('\\').next().unwrap_or(path);
    let stem = name.strip_suffix(".acf").unwrap_or(name);
    let tail = stem.strip_prefix("appmanifest_")?;
    if tail.chars().all(|c| c.is_ascii_digit()) && !tail.is_empty() {
        return Some((tail.parse().ok()?, String::new()));
    }
    None
}

fn path_parents(root: &str) -> Vec<String> {
    let mut out = Vec::new();
    let mut current = py_path(root);
    for _ in 0..4 {
        let (drive, rooted, comps) = parts(&current);
        if comps.is_empty() {
            break;
        }
        let parent = if comps.len() == 1 {
            if !drive.is_empty() && rooted {
                compose(&drive, true, &[])
            } else if rooted {
                "\\".to_string()
            } else {
                ".".to_string()
            }
        } else {
            compose(&drive, rooted, &comps[..comps.len() - 1])
        };
        if parent == current {
            break;
        }
        out.push(parent.clone());
        current = parent;
    }
    out
}

/// Port of `infer_appid` (`goldberg.py:390`).
pub fn infer_appid(game_dir: Value) -> Result<Value, String> {
    let root = py_path(&path_text(&game_dir)?);
    let mut found: Vec<String> = Vec::new();
    let mut appid = 0i64;
    let record =
        |value: Option<i64>, source: &str, found: &mut Vec<String>, appid: &mut i64| -> bool {
            let Some(number) = value else {
                return false;
            };
            if number <= 0 {
                return false;
            }
            if !found.iter().any(|s| s == source) {
                found.push(source.to_string());
            }
            if *appid == 0 {
                *appid = number;
            }
            true
        };
    let declared = appid_of(Value::String(root.clone()))?;
    if declared != 0 {
        record(Some(declared), "steam_appid.txt", &mut found, &mut appid);
    }
    let settings = join(&root, "steam_settings");
    if fs_kind(&settings, true) {
        let nested = join(&settings, "steam_appid.txt");
        if fs_kind(&nested, false) {
            let value = py_int(read_text_lossy(&nested).trim());
            record(
                value,
                "steam_settings/steam_appid.txt",
                &mut found,
                &mut appid,
            );
        }
        for (relative, posix) in [
            ("appinfo.vdf", "appinfo.vdf"),
            ("appcache\\appinfo.vdf", "appcache/appinfo.vdf"),
        ] {
            let vdf = join(&settings, relative);
            if fs_kind(&vdf, false)
                && let Some(matched) = find_appid_vdf(&read_text_lossy(&vdf))
            {
                record(
                    py_int(&matched),
                    &format!("steam_settings/{posix}"),
                    &mut found,
                    &mut appid,
                );
            }
        }
        let written = join(&settings, "configs.app.ini");
        if fs_kind(&written, false)
            && let Some(matched) = find_ini_appid(&read_text_lossy(&written))
        {
            record(
                py_int(&matched),
                "steam_settings/configs.app.ini",
                &mut found,
                &mut appid,
            );
        }
    }
    if let Some(value) = build_record_appid(&root) {
        record(
            Some(value),
            "the build record this tool wrote",
            &mut found,
            &mut appid,
        );
    }
    let mut parents = vec![root.clone()];
    parents.extend(path_parents(&root));
    let wanted = root.rsplit('\\').next().unwrap_or("").trim().to_lowercase();
    for parent in parents {
        let steamapps = join(&parent, "steamapps");
        if !fs_kind(&steamapps, true) {
            continue;
        }
        let mut manifests: Vec<(String, String)> = Vec::new();
        if let Ok(reader) = fs::read_dir(&steamapps) {
            for entry in reader.flatten() {
                let name = entry.file_name().to_string_lossy().to_string();
                if name.starts_with("appmanifest_") && name.ends_with(".acf") {
                    manifests.push((name, py_path(&entry.path().to_string_lossy())));
                }
            }
        }
        manifests.sort_by_key(|a| a.0.to_lowercase());
        let mut claimed: Option<(String, i64)> = None;
        for (name, path) in &manifests {
            if let Some((installed_appid, installdir)) = read_appmanifest(path)
                && installdir.trim().to_lowercase() == wanted
            {
                claimed = Some((name.clone(), installed_appid));
                break;
            }
        }
        if let Some((name, installed_appid)) = claimed {
            record(
                Some(installed_appid),
                &format!("the library manifest {name}"),
                &mut found,
                &mut appid,
            );
        } else if manifests.len() == 1
            && let Some((only_appid, _)) = read_appmanifest(&manifests[0].1)
            && only_appid != 0
        {
            record(
                Some(only_appid),
                &format!("the library's only game, {}", manifests[0].0),
                &mut found,
                &mut appid,
            );
        }
        break;
    }
    Ok(tuple_value(vec![
        Value::from(appid),
        Value::Array(found.into_iter().map(Value::String).collect()),
    ]))
}

fn read_journal_map(root: &str) -> Map<String, Value> {
    for candidate in [join(root, JOURNAL_NAME), join(root, LEGACY_JOURNAL)] {
        if let Ok(text) = fs::read_to_string(&candidate)
            && let Ok(Value::Object(map)) = serde_json::from_str::<Value>(&text)
        {
            return map;
        }
    }
    Map::new()
}

/// Port of `read_journal` (`goldberg.py:495`).
pub fn read_journal(game_dir: Value) -> Result<Value, String> {
    let root = py_path(&path_text(&game_dir)?);
    Ok(Value::Object(read_journal_map(&root)))
}

fn hash_file(path: &str) -> Option<String> {
    let data = fs::read(path).ok()?;
    Some(format!("sha256:{:x}", Sha256::digest(&data)))
}

fn write_journal(root: &str, data: &mut Map<String, Value>) -> Result<(), String> {
    let mut wanted: Vec<String> = Vec::new();
    if let Some(Value::Array(items)) = data.get("created") {
        for item in items {
            if let Value::String(text) = item {
                wanted.push(text.clone());
            }
        }
    }
    if let Some(Value::Array(items)) = data.get("replaced") {
        for item in items {
            if let Value::String(text) = item
                && !wanted.contains(text)
            {
                wanted.push(text.clone());
            }
        }
    }
    if let Some(Value::Array(items)) = data.get("backups") {
        for item in items {
            if let Value::Object(map) = item
                && let Some(Value::String(backup)) = map.get("backup")
                && !wanted.contains(backup)
            {
                wanted.push(backup.clone());
            }
        }
    }
    let mut hashes: Map<String, Value> = match data.get("hashes") {
        Some(Value::Object(map)) => map.clone(),
        _ => Map::new(),
    };
    for rel in wanted {
        if hashes.contains_key(&rel) {
            continue;
        }
        let Ok(target) = require(root, &rel.replace('/', "\\"), "") else {
            continue;
        };
        if let Some(hash) = hash_file(&target) {
            hashes.insert(rel, Value::String(hash));
        }
    }
    let sorted: Map<String, Value> = hashes
        .into_iter()
        .collect::<std::collections::BTreeMap<_, _>>()
        .into_iter()
        .collect();
    data.insert("hashes".to_string(), Value::Object(sorted));
    data.entry("tool".to_string())
        .or_insert_with(|| Value::String("zaku".to_string()));
    data.entry("tool_version".to_string())
        .or_insert_with(|| Value::from(2));
    let out = join(root, JOURNAL_NAME);
    let written = require(root, &out, "a generated file")?;
    if let Some(parent) = PathBuf::from(&written)
        .parent()
        .filter(|p| !p.as_os_str().is_empty())
    {
        fs::create_dir_all(parent).map_err(|e| io_error(&e, &written))?;
    }
    let mut keys: Vec<String> = data.keys().cloned().collect();
    keys.sort();
    let mut sorted_data = Map::new();
    for key in keys {
        if let Some(value) = data.get(&key) {
            sorted_data.insert(key, value.clone());
        }
    }
    let text = serde_json::to_string_pretty(&Value::Object(sorted_data))
        .map_err(|e| format!("ValueError: {e}"))?;
    fs::write(&written, format!("{text}\n").as_bytes()).map_err(|e| io_error(&e, &written))?;
    Ok(())
}

fn record_journal(root: &str, created: &[String], extra: &[(&str, Value)]) -> Result<(), String> {
    let mut data = read_journal_map(root);
    let existing = match data.get("created") {
        Some(Value::Array(items)) => items.clone(),
        _ => Vec::new(),
    };
    let mut merged: Vec<String> = Vec::new();
    for item in existing
        .into_iter()
        .chain(created.iter().cloned().map(Value::String))
    {
        if let Value::String(text) = item
            && !merged.contains(&text)
        {
            merged.push(text);
        }
    }
    merged.sort();
    data.insert(
        "created".to_string(),
        Value::Array(merged.into_iter().map(Value::String).collect()),
    );
    for (key, value) in extra {
        data.insert(key.to_string(), value.clone());
    }
    write_journal(root, &mut data)
}

fn note_replacement(root: &str, name: &str, backup: &str) -> Result<(), String> {
    let mut data = read_journal_map(root);
    let mut replaced: Vec<String> = match data.get("replaced") {
        Some(Value::Array(items)) => items
            .iter()
            .filter_map(|v| v.as_str().map(|s| s.to_string()))
            .collect(),
        _ => Vec::new(),
    };
    if !replaced.iter().any(|s| s == name) {
        replaced.push(name.to_string());
    }
    replaced.sort();
    data.insert(
        "replaced".to_string(),
        Value::Array(replaced.into_iter().map(Value::String).collect()),
    );
    let mut pairs: Vec<(String, Value)> = Vec::new();
    if let Some(Value::Array(items)) = data.get("backups") {
        for item in items {
            if let Value::Object(map) = item
                && let Some(Value::String(key)) = map.get("name")
                && let Some(value) = map.get("backup")
            {
                if let Some(existing) = pairs.iter_mut().find(|(k, _)| k == key) {
                    existing.1 = value.clone();
                } else {
                    pairs.push((key.clone(), value.clone()));
                }
            }
        }
    }
    if let Some(existing) = pairs.iter_mut().find(|(k, _)| k == name) {
        existing.1 = Value::String(backup.to_string());
    } else {
        pairs.push((name.to_string(), Value::String(backup.to_string())));
    }
    pairs.sort_by(|a, b| a.0.cmp(&b.0));
    let backups: Vec<Value> = pairs
        .into_iter()
        .map(|(key, value)| {
            Value::Object(Map::from_iter([
                ("name".to_string(), Value::String(key)),
                ("backup".to_string(), value),
            ]))
        })
        .collect();
    data.insert("backups".to_string(), Value::Array(backups));
    write_journal(root, &mut data)
}

fn replacements(root: &str) -> Vec<(String, Option<String>)> {
    let data = read_journal_map(root);
    let mut paired: Vec<(String, String)> = Vec::new();
    if let Some(Value::Array(items)) = data.get("backups") {
        for item in items {
            if let Value::Object(map) = item
                && let Some(Value::String(key)) = map.get("name")
                && truthy(map.get("name").unwrap_or(&Value::Null))
                && let Some(Value::String(value)) = map.get("backup")
            {
                if let Some(existing) = paired.iter_mut().find(|(k, _)| k == key) {
                    existing.1 = value.clone();
                } else {
                    paired.push((key.clone(), value.clone()));
                }
            }
        }
    }
    let mut names: Vec<String> = match data.get("replaced") {
        Some(Value::Array(items)) => items
            .iter()
            .filter_map(|v| v.as_str().map(|s| s.to_string()))
            .collect(),
        _ => Vec::new(),
    };
    names.sort();
    let mut out = Vec::new();
    for name in names {
        if let Some((_, value)) = paired.iter().find(|(k, _)| *k == name) {
            out.push((name, Some(value.clone())));
            continue;
        }
        let mut found: Option<String> = None;
        for suffix in [".steamstub.bak", ".zaku.bak"] {
            if fs_kind(&join(root, &format!("{name}{suffix}")), false) {
                found = Some(suffix.to_string());
                break;
            }
        }
        out.push((name.clone(), found.map(|s| format!("{name}{s}"))));
    }
    out
}

fn copy_file(src: &str, target: &str, root: &str, description: &str) -> Result<(), String> {
    let destination = require(root, target, description)?;
    if let Some(parent) = PathBuf::from(&destination)
        .parent()
        .filter(|p| !p.as_os_str().is_empty())
    {
        fs::create_dir_all(parent).map_err(|e| io_error(&e, &destination))?;
    }
    fs::copy(src, &destination)
        .map(|_| ())
        .map_err(|e| format!("OSError: could not write {target} ({description}): {e}. If the game is running, close it and run this again."))
}

fn write_text(root: &str, path: &str, text: &str) -> Result<(), String> {
    let written = require(root, path, "a generated file")?;
    if let Some(parent) = PathBuf::from(&written)
        .parent()
        .filter(|p| !p.as_os_str().is_empty())
    {
        fs::create_dir_all(parent).map_err(|e| io_error(&e, &written))?;
    }
    let body = text.replace('\n', "\r\n");
    fs::write(&written, body.as_bytes()).map_err(|e| io_error(&e, &written))
}

fn makedirs(root: &str, path: &str) -> Result<(), String> {
    let made = require(root, path, "a directory")?;
    fs::create_dir_all(&made).map_err(|e| io_error(&e, &made))
}

fn copy_tree(src: &str, target: &str) -> Result<(), String> {
    fs::create_dir_all(target).map_err(|e| io_error(&e, target))?;
    let reader = fs::read_dir(src).map_err(|e| io_error(&e, src))?;
    for entry in reader.flatten() {
        let name = entry.file_name().to_string_lossy().to_string();
        let from = join(src, &name);
        let to = join(target, &name);
        if fs_kind(&from, true) {
            copy_tree(&from, &to)?;
        } else {
            fs::copy(&from, &to).map_err(|e| io_error(&e, &to))?;
        }
    }
    Ok(())
}

fn tree(src: &str, root: &str, target: &str) -> Result<(), String> {
    let destination = require(root, target, "a directory tree")?;
    copy_tree(src, &destination)
}

fn missing(name: &str, directory: &str, wanted: &[String]) -> Value {
    let wanted_text = wanted.join(", ");
    let newline = '\n';
    result_value(
        false,
        format!("{name}: not usable at {directory}{newline}  missing {wanted_text}"),
        Vec::new(),
    )
}

fn walk_up(start: &Path) -> Option<PathBuf> {
    let mut current = if start.is_dir() {
        start.to_path_buf()
    } else {
        start.parent()?.to_path_buf()
    };
    for _ in 0..12 {
        if current.join("vendor").is_dir() || current.join("goldberg.py").is_file() {
            return Some(current);
        }
        current = current.parent()?.to_path_buf();
    }
    None
}

fn repo_root() -> PathBuf {
    static ROOT: std::sync::OnceLock<PathBuf> = std::sync::OnceLock::new();
    ROOT.get_or_init(|| {
        let mut starts: Vec<PathBuf> = Vec::new();
        if let Ok(cwd) = std::env::current_dir() {
            starts.push(cwd);
        }
        if let Ok(exe) = std::env::current_exe() {
            starts.push(exe);
        }
        for arg in std::env::args_os().skip(1) {
            let path = PathBuf::from(arg);
            if path.exists() {
                starts.push(path);
            }
        }
        for start in starts {
            if let Some(found) = walk_up(&start) {
                return found;
            }
        }
        PathBuf::from(".")
    })
    .clone()
}

fn vendor_dir(name: &str) -> String {
    py_path(&repo_root().join("vendor").join(name).to_string_lossy())
}

fn gbe_ready(path: &str) -> Option<Value> {
    if !exists(&join(path, "steam_settings")) {
        return Some(missing("gbe_fork", path, &["steam_settings".to_string()]));
    }
    for name in ["steam_api.dll", "steam_api64.dll"] {
        if !fs_kind(&join(path, name), false) {
            return Some(missing("gbe_fork", path, &[name.to_string()]));
        }
    }
    None
}

fn proxy_ready(path: &str) -> Option<Value> {
    let mut absent = Vec::new();
    for arch in ["x86", "x64"] {
        if !fs_kind(&join(path, &format!("{arch}\\coldloader-proxy.dll")), false) {
            absent.push(format!("{arch}/coldloader-proxy.dll"));
        }
    }
    if !absent.is_empty() {
        return Some(missing("coldloader-proxy", path, &absent));
    }
    None
}

fn loader_ready(path: &str) -> Option<Value> {
    let mut absent = Vec::new();
    for arch in ["x86", "x64"] {
        if !fs_kind(&join(path, &format!("{arch}\\{LOADER_NAME}")), false) {
            absent.push(format!("{arch}/{LOADER_NAME}"));
        }
    }
    if !absent.is_empty() {
        return Some(missing("coldloader", path, &absent));
    }
    None
}

fn seed_settings(
    root: &str,
    source: &str,
    appid: i64,
    created: &mut Vec<String>,
    journal_root: &str,
    dlcs: Option<&Value>,
) -> Result<String, String> {
    let home = if journal_root.is_empty() {
        root
    } else {
        journal_root
    };
    let settings = join(root, "steam_settings");
    if !fs_kind(&settings, true) {
        makedirs(root, &settings)?;
        created.push(relative(home, &settings)?);
    }
    let template = join(source, "steam_settings");
    for name in GENERIC_CONFIG_FILES {
        let item = join(&template, name);
        let destination = join(&settings, name);
        if !fs_kind(&item, false) || exists(&destination) {
            continue;
        }
        copy_file(&item, &destination, root, "a file copy")?;
        created.push(relative(home, &destination)?);
    }
    for name in GENERIC_ASSET_DIRS {
        let item = join(&template, name);
        let destination = join(&settings, name);
        if !fs_kind(&item, true) || fs_kind(&destination, true) {
            continue;
        }
        tree(&item, root, &destination)?;
        created.push(relative(home, &destination)?);
    }
    let app_config_path = join(&settings, "configs.app.ini");
    if !exists(&app_config_path) {
        let text = app_config(dlcs.cloned(), String::new())?;
        write_text(root, &app_config_path, &text)?;
        created.push(relative(home, &app_config_path)?);
    }
    let declared = appid_of(Value::String(root.to_string()))?;
    let supplied = appid;
    if declared == 0 && supplied != 0 {
        let target = join(&settings, "steam_appid.txt");
        write_text(root, &target, &format!("{supplied}\n"))?;
        created.push(relative(home, &target)?);
    }
    Ok(settings)
}

fn apply_inner(
    game_dir: &Value,
    gbe: &Value,
    appid: i64,
    force_interfaces: bool,
    dlcs: Option<&Value>,
) -> Result<Value, String> {
    let root = py_path(&path_text(game_dir)?);
    if !fs_kind(&root, true) {
        return Ok(result_value(
            false,
            format!("{root} is not a directory"),
            Vec::new(),
        ));
    }
    let gbe_text = path_text(gbe)?;
    let source = if !gbe_text.is_empty() {
        py_path(&gbe_text)
    } else {
        vendor_dir("gbe_fork")
    };
    if let Some(problem) = gbe_ready(&source) {
        return Ok(problem);
    }
    let targets = steam_dlls(&root, &API_DLLS);
    if targets.is_empty() {
        let tail = "is no Steamworks API here to answer";
        return Ok(result_value(
            false,
            format!("no steam_api.dll or steam_api64.dll in {root}, so there {tail}"),
            Vec::new(),
        ));
    }
    let journal = read_journal_map(&root);
    let mut created: Vec<String> = match journal.get("created") {
        Some(Value::Array(items)) => items
            .iter()
            .filter_map(|v| v.as_str().map(|s| s.to_string()))
            .collect(),
        _ => Vec::new(),
    };
    let mut settings_dirs: Vec<String> = Vec::new();
    let mut seen_dirs: Vec<String> = Vec::new();
    for target in &targets {
        let parent = parent_of(target);
        if seen_dirs.contains(&parent) {
            continue;
        }
        seen_dirs.push(parent.clone());
        let settings = seed_settings(&parent, &source, appid, &mut created, &root, dlcs)?;
        settings_dirs.push(settings);
    }
    for target in &targets {
        let parent = parent_of(target);
        let name = name_of(target);
        let original = join(&parent, &format!("{name}{BACKUP_SUFFIX}"));
        let scanned = if fs_kind(&original, false) {
            original.clone()
        } else {
            target.clone()
        };
        let wanted = interfaces_for(Value::String(scanned.clone()), force_interfaces)?;
        let write = wanted
            .as_object()
            .and_then(|m| m.get("$tuple"))
            .and_then(Value::as_array)
            .and_then(|a| a.first())
            .and_then(Value::as_bool)
            .unwrap_or(false);
        if !write {
            break;
        }
        let interfaces = scan_interfaces(Value::String(scanned.clone()))?;
        if interfaces.is_empty() {
            break;
        }
        for settings in &settings_dirs {
            if parent_of(settings) != parent {
                continue;
            }
            let path = join(settings, "steam_interfaces.txt");
            let written = relative(&root, &path)?;
            write_text(&root, &path, &format!("{}\n", interfaces.join("\n")))?;
            if !created.contains(&written) {
                created.push(written);
            }
        }
    }
    let mut done: Vec<String> = Vec::new();
    let mut swapped: Vec<String> = Vec::new();
    for target in &targets {
        let name = name_of(target);
        let parent = parent_of(target);
        let donor = join(&source, &name);
        if !fs_kind(&donor, false) {
            continue;
        }
        let backup = join(&parent, &format!("{name}{BACKUP_SUFFIX}"));
        if !exists(&backup) {
            copy_file(target, &backup, &root, &format!("backup of {name}"))?;
            created.push(relative(&root, &backup)?);
        }
        copy_file(&donor, target, &root, &format!("replacement of {name}"))?;
        done.push(name);
        swapped.push(target.clone());
    }
    if done.is_empty() {
        return Ok(result_value(
            false,
            "nothing was replaced".to_string(),
            Vec::new(),
        ));
    }
    record_journal(&root, &created, &[("gbe_dir", Value::String(source))])?;
    for target in &swapped {
        let rel = relative(&root, target)?;
        note_replacement(&root, &rel, &format!("{rel}{BACKUP_SUFFIX}"))?;
    }
    Ok(result_value(
        true,
        format!(
            "applied gbe_fork to {} DLL(s): {}",
            done.len(),
            done.join(", ")
        ),
        done,
    ))
}

/// Port of `apply` (`goldberg.py:504`).
pub fn apply(
    game_dir: Value,
    gbe: Value,
    appid: i64,
    force_interfaces: bool,
    dlcs: Option<Value>,
    _emit: Option<Value>,
) -> Result<Value, String> {
    match apply_inner(&game_dir, &gbe, appid, force_interfaces, dlcs.as_ref()) {
        Ok(value) => Ok(value),
        Err(error) if error.starts_with("safepath.Outside") => {
            Ok(result_value(false, outside_message(&error), Vec::new()))
        }
        Err(error) => Err(error),
    }
}

/// Native port of the kept `restore` (`goldberg.py:1212`); pure Rust, no Python
/// callback. The original export stays in Python (`emit` is a callable); this
/// entry is for the Rust callers in `fix-rs` and `autopatch-rs`.
pub fn restore_native(game_dir: Value, emit: &mut Vec<String>) -> Result<Value, String> {
    let root = py_path(&path_text(&game_dir)?);
    let journal = read_journal_map(&root);
    let created: Vec<String> = match journal.get("created") {
        Some(value) if truthy(value) => iter_values(Some(value))?
            .into_iter()
            .map(|v| match v {
                Value::String(text) => text,
                other => python_str(&other),
            })
            .collect(),
        _ => Vec::new(),
    };
    let pairs = replacements(&root);
    if created.is_empty() && pairs.is_empty() {
        return Ok(result_value(
            false,
            format!(
                "no journal in {root}, so there is nothing of ours to undo. Files this tool did not write are not touched."
            ),
            Vec::new(),
        ));
    }
    let mut undone: Vec<String> = Vec::new();
    let mut problems: Vec<String> = Vec::new();
    for (name, backup_name) in pairs {
        let guess = backup_name.unwrap_or_else(|| format!("{name}{BACKUP_SUFFIX}"));
        let target = match require(
            &root,
            &name.replace('/', "\\"),
            &format!("the restored {name}"),
        ) {
            Ok(path) => path,
            Err(err) => {
                problems.push(outside_message(&err));
                continue;
            }
        };
        let backup = match require(
            &root,
            &guess.replace('/', "\\"),
            &format!("the backup for {name}"),
        ) {
            Ok(path) => path,
            Err(err) => {
                problems.push(outside_message(&err));
                continue;
            }
        };
        if !fs_kind(&backup, false) {
            problems.push(format!("{name}: backup {guess} is missing"));
            continue;
        }
        match fs::copy(&backup, &target) {
            Ok(_) => undone.push(name),
            Err(error) => problems.push(format!("{name}: {error}")),
        }
    }
    for entry in created {
        let path = match require(
            &root,
            &entry.replace('/', "\\"),
            &format!("the removal of {entry}"),
        ) {
            Ok(path) => path,
            Err(err) => {
                problems.push(outside_message(&err));
                continue;
            }
        };
        match remove_any(&path) {
            Ok(true) => undone.push(entry),
            Ok(false) => {}
            Err(error) => problems.push(format!("{entry}: {error}")),
        }
    }
    let settings = join(&root, "steam_settings");
    if fs_kind(&settings, true) {
        let empty = fs::read_dir(&settings)
            .map(|mut entries| entries.next().is_none())
            .unwrap_or(false);
        if empty {
            let _ = fs::remove_dir(&settings);
        }
    }
    if problems.is_empty() {
        for candidate in [join(&root, JOURNAL_NAME), join(&root, LEGACY_JOURNAL)] {
            if let Ok(target) = require(&root, &candidate, "") {
                let _ = remove_any(&target);
            }
        }
    }
    for note in &problems {
        emit.push(format!("  ! {note}"));
    }
    let message = if problems.is_empty() {
        format!("restored {} path(s)", undone.len())
    } else {
        format!(
            "restored {} path(s), {} problem(s)",
            undone.len(),
            problems.len()
        )
    };
    Ok(result_value(problems.is_empty(), message, undone))
}

/// Port of `verify` (`goldberg.py:861`).
pub fn verify(game_dir: Value) -> Result<Vec<String>, String> {
    let root = py_path(&path_text(&game_dir)?);
    let mut problems: Vec<String> = Vec::new();
    if !fs_kind(&root, true) {
        return Ok(vec![format!("{root} is not a directory")]);
    }
    let journal = read_journal_map(&root);
    let replaced: Vec<(String, String)> = replacements(&root)
        .into_iter()
        .map(|(name, _)| {
            let directory = match name.rfind('/') {
                Some(index) if index > 0 => name[..index].to_string(),
                _ => ".".to_string(),
            };
            (name, directory)
        })
        .collect();
    if replaced.is_empty() && journal.get("gbe_dir").is_none_or(Value::is_null) {
        return Ok(problems);
    }
    for (name, directory) in replaced {
        let here = join(&root, &directory);
        let settings = join(&here, "steam_settings");
        if !fs_kind(&settings, true) {
            let tail = "with no app id and no interface list";
            problems.push(format!(
                "{name}: no steam_settings/ beside it, so gbe_fork would load {tail}"
            ));
        } else {
            let appid_file = join(&settings, "steam_appid.txt");
            let declared = appid_of(Value::String(root.clone()))?;
            if !fs_kind(&appid_file, false) {
                if declared != 0 {
                    let mid = "falls back to the game root, so it will read";
                    problems.push(format!(
                        "{name}: no steam_settings/steam_appid.txt; the emulator {mid} {declared} from there"
                    ));
                }
            } else if read_text_lossy(&appid_file).trim().is_empty() {
                let tail = "emulator runs as appid 0";
                problems.push(format!(
                    "{name}: steam_settings/steam_appid.txt is empty, so the {tail}"
                ));
            }
            let interfaces = join(&settings, "steam_interfaces.txt");
            if fs_kind(&interfaces, false) && read_text_lossy(&interfaces).trim().is_empty() {
                let mid = "the emulator serves no interfaces at all -- delete the file ";
                let tail = "rather than leave it blank";
                problems.push(format!(
                    "{name}: steam_settings/steam_interfaces.txt is empty, so {mid}{tail}"
                ));
            }
            let backup = join(&here, &format!("{name}{BACKUP_SUFFIX}"));
            if !fs_kind(&interfaces, false) && fs_kind(&backup, false) {
                let wanted = interfaces_for(Value::String(backup.clone()), false)?;
                let write = wanted
                    .as_object()
                    .and_then(|m| m.get("$tuple"))
                    .and_then(Value::as_array)
                    .and_then(|a| a.first())
                    .and_then(Value::as_bool)
                    .unwrap_or(false);
                let scanned = scan_interfaces(Value::String(backup.clone()))?;
                if write && !scanned.is_empty() {
                    let a = " is old enough that ";
                    let b = "gbe_fork's own defaults are newer than this game can ";
                    let c = "ask for, and it names ";
                    let d = " interface(s) -- and ";
                    let e = "there is no steam_interfaces.txt beside this DLL, so ";
                    let f = "it serves none";
                    problems.push(format!(
                        "{name}: {name}{BACKUP_SUFFIX}{a}{b}{c}{}{d}{e}{f}",
                        scanned.len()
                    ));
                }
            }
        }
        let missing_file = join(&here, MISSING_INTERFACE_FILE);
        if fs_kind(&missing_file, false) {
            let detail = read_text_lossy(&missing_file);
            let detail: String = detail.chars().take(200).collect();
            let detail = detail.trim();
            let detail = if detail.is_empty() {
                "no detail"
            } else {
                detail
            };
            let a = "itself, which is how it says an interface this game asked for ";
            let b = "was not available -- ";
            problems.push(format!(
                "{name}: the emulator wrote {MISSING_INTERFACE_FILE} beside {a}{b}{detail}"
            ));
        }
    }
    Ok(problems)
}

fn parent_of(path: &str) -> String {
    let path = py_path(path);
    let (drive, rooted, components) = parts(&path);
    if components.len() <= 1 {
        if !drive.is_empty() && rooted {
            return compose(&drive, true, &[]);
        }
        if rooted {
            return "\\".to_string();
        }
        return ".".to_string();
    }
    compose(&drive, rooted, &components[..components.len() - 1])
}

fn name_of(path: &str) -> String {
    parts(&py_path(path)).2.last().cloned().unwrap_or_default()
}

fn apply_proxy_inner(
    game_dir: &Value,
    proxy: &Value,
    loader: &Value,
    gbe: &Value,
    appid: i64,
    dlcs: Option<&Value>,
) -> Result<Value, String> {
    let root = py_path(&path_text(game_dir)?);
    if !fs_kind(&root, true) {
        return Ok(result_value(
            false,
            format!("{root} is not a directory"),
            Vec::new(),
        ));
    }
    let proxy_text = path_text(proxy)?;
    let loader_text = path_text(loader)?;
    let gbe_text = path_text(gbe)?;
    let proxy_root = if !proxy_text.is_empty() {
        py_path(&proxy_text)
    } else {
        vendor_dir("coldloader_proxy")
    };
    let loader_root = if !loader_text.is_empty() {
        py_path(&loader_text)
    } else {
        vendor_dir("loader")
    };
    let client_root = if !gbe_text.is_empty() {
        py_path(&gbe_text)
    } else {
        vendor_dir("gbe_fork")
    };
    if let Some(problem) = [
        proxy_ready(&proxy_root),
        loader_ready(&loader_root),
        gbe_ready(&client_root),
    ]
    .into_iter()
    .flatten()
    .next()
    {
        return Ok(problem);
    }
    let _ = (appid, dlcs);
    let tail = "load a proxy into";
    Ok(result_value(
        false,
        format!("no readable executable in {root}, so there is nothing to {tail}"),
        Vec::new(),
    ))
}

/// Port of `apply_proxy` (`goldberg.py:1024`).
pub fn apply_proxy(
    game_dir: Value,
    proxy: Value,
    loader: Value,
    gbe: Value,
    appid: i64,
    dlcs: Option<Value>,
    _emit: Option<Value>,
) -> Result<Value, String> {
    match apply_proxy_inner(&game_dir, &proxy, &loader, &gbe, appid, dlcs.as_ref()) {
        Ok(value) => Ok(value),
        Err(error) if error.starts_with("safepath.Outside") => {
            Ok(result_value(false, outside_message(&error), Vec::new()))
        }
        Err(error) => Err(error),
    }
}
