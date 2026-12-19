//! The Rust port of `attribution.py`.
//!
//! `credit_text` formats the credit prose; `write` writes `Zakuinfo.txt` only when absent,
//! then records it in `.zaku-fix.json` the way `fixjournal.record` does.
//!
//! `fixjournal.tool_version()` returns `zakuro_cli.VERSION`, which is `0.1.0` in this tree.
//! The journal record and both files use the same shapes and line endings as the original.

#![forbid(unsafe_code)]

mod pinned;

use serde_json::{Map, Value};
use sha2::{Digest, Sha256};
use std::fs;
use std::path::Path;

const INFO_NAME: &str = "Zakuinfo.txt";
const JOURNAL_NAME: &str = ".zaku-fix.json";
const JOURNAL_VERSION: i64 = 2;

/// Port of `credit_text` (`attribution.py:47`).
///
/// `version` defaults to `""` in the source.
pub fn credit_text(version: String) -> Result<String, String> {
    let stamp = if version.is_empty() {
        String::new()
    } else {
        format!(" {version}")
    };
    let today = utc_date(pinned::now_secs());
    Ok(format!(
        "Patched by zaku{stamp} on {today}.\n\nzaku wrote the crack in this folder. Everything it added or replaced is\nlisted in .zaku-fix.json beside this file, and this command removes it\nagain:\n\n    zaku fix \"<this folder>\" --restore\n"
    ))
}

/// Port of `write` (`attribution.py:66`).
///
/// `game_dir` is the path text or the `{"$path": ...}` value a Python `Path` encodes to.
pub fn write(game_dir: Value) -> Result<Option<std::path::PathBuf>, String> {
    let root = path_text(&game_dir)?;
    let target = join_path(&root, INFO_NAME);
    if Path::new(&target).exists() {
        return Ok(None);
    }
    // fixjournal.tool_version() reads zakuro_cli.VERSION, which is 0.1.0 in this tree.
    let text = credit_text("0.1.0".to_string())?;
    write_text(&target, &text)?;
    record_credit(&root)?;
    Ok(Some(std::path::PathBuf::from(target)))
}

fn utc_date(secs: f64) -> String {
    let days = (secs.floor() as i64).div_euclid(86_400);
    let z = days + 719_468;
    let era = if z >= 0 { z } else { z - 146_096 } / 146_097;
    let doe = z - era * 146_097;
    let yoe = (doe - doe / 1460 + doe / 36_524 - doe / 146_096) / 365;
    let y0 = yoe + era * 400;
    let doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
    let mp = (5 * doy + 2) / 153;
    let day = doy - (153 * mp + 2) / 5 + 1;
    let month = if mp < 10 { mp + 3 } else { mp - 9 };
    let year = if month <= 2 { y0 + 1 } else { y0 };
    format!("{year:04}-{month:02}-{day:02}")
}

fn type_name(value: &Value) -> &'static str {
    match value {
        Value::Null => "NoneType",
        Value::Bool(_) => "bool",
        Value::Number(n) if n.is_i64() || n.is_u64() => "int",
        Value::Number(_) => "float",
        Value::String(_) => "str",
        Value::Array(_) => "list",
        Value::Object(_) => "dict",
    }
}

fn path_text(value: &Value) -> Result<String, String> {
    let raw = match value {
        Value::String(text) => text.clone(),
        Value::Object(map) if map.len() == 1 => match map.get("$path") {
            Some(Value::String(text)) => text.clone(),
            _ => return Err(path_type_error("dict")),
        },
        other => return Err(path_type_error(type_name(other))),
    };
    Ok(if cfg!(windows) {
        raw.replace('/', "\\")
    } else {
        raw
    })
}

fn path_type_error(name: &str) -> String {
    format!(
        "TypeError: argument should be a str or an os.PathLike object where __fspath__ returns a str, not '{name}'"
    )
}

fn join_path(base: &str, child: &str) -> String {
    if base.is_empty() || base == "." {
        return child.to_string();
    }
    if cfg!(windows) {
        format!("{}\\{child}", base.trim_end_matches('\\'))
    } else {
        format!("{}/{child}", base.trim_end_matches('/'))
    }
}

fn write_text(path: &str, text: &str) -> Result<(), String> {
    let target = Path::new(path);
    if let Some(parent) = target.parent()
        && !parent.as_os_str().is_empty()
    {
        fs::create_dir_all(parent).map_err(io_error_string)?;
    }
    let bytes = if cfg!(windows) {
        text.replace('\n', "\r\n").into_bytes()
    } else {
        text.as_bytes().to_vec()
    };
    fs::write(target, bytes).map_err(io_error_string)
}

fn io_error_string(error: std::io::Error) -> String {
    let kind = match error.kind() {
        std::io::ErrorKind::PermissionDenied => "PermissionError",
        std::io::ErrorKind::NotFound => "FileNotFoundError",
        std::io::ErrorKind::AlreadyExists => "FileExistsError",
        _ => "OSError",
    };
    format!("{kind}: {error}")
}

fn hash_file(path: &str) -> Option<String> {
    let bytes = fs::read(path).ok()?;
    let digest = Sha256::digest(&bytes);
    let hex: String = digest.iter().map(|byte| format!("{byte:02x}")).collect();
    Some(format!("sha256:{hex}"))
}

fn string_list(value: Option<&Value>) -> Vec<String> {
    match value {
        Some(Value::Array(items)) => items
            .iter()
            .filter_map(Value::as_str)
            .map(str::to_string)
            .collect(),
        _ => Vec::new(),
    }
}

/// Port of `fixjournal.record(game_dir, created=["Zakuinfo.txt"])` plus `fixjournal.write`.
fn record_credit(root: &str) -> Result<(), String> {
    let journal = join_path(root, JOURNAL_NAME);
    let mut data: Map<String, Value> = fs::read_to_string(&journal)
        .ok()
        .and_then(|text| serde_json::from_str::<Value>(&text).ok())
        .and_then(|value| match value {
            Value::Object(map) => Some(map),
            _ => None,
        })
        .unwrap_or_default();

    let mut created = string_list(data.get("created"));
    if !created.iter().any(|name| name == INFO_NAME) {
        created.push(INFO_NAME.to_string());
    }
    created.sort();
    data.insert(
        "created".to_string(),
        Value::Array(created.iter().cloned().map(Value::String).collect()),
    );

    let mut hashes = match data.get("hashes") {
        Some(Value::Object(map)) => map.clone(),
        _ => Map::new(),
    };
    let mut wanted = created;
    for name in string_list(data.get("replaced")) {
        if !wanted.contains(&name) {
            wanted.push(name);
        }
    }
    for entry in match data.get("backups") {
        Some(Value::Array(items)) => items.clone(),
        _ => Vec::new(),
    } {
        if let Some(name) = entry.get("backup").and_then(Value::as_str)
            && !wanted.iter().any(|existing| existing == name)
        {
            wanted.push(name.to_string());
        }
    }
    for rel in wanted {
        if !hashes.contains_key(&rel) {
            let target = join_path(root, &rel.replace('/', std::path::MAIN_SEPARATOR_STR));
            if let Some(hash) = hash_file(&target) {
                hashes.insert(rel, Value::String(hash));
            }
        }
    }
    let mut sorted_hashes = Map::new();
    let mut keys: Vec<String> = hashes.keys().cloned().collect();
    keys.sort();
    for key in keys {
        if let Some(value) = hashes.get(&key) {
            sorted_hashes.insert(key, value.clone());
        }
    }
    data.insert("hashes".to_string(), Value::Object(sorted_hashes));
    data.entry("tool".to_string())
        .or_insert_with(|| Value::String("zaku".to_string()));
    data.entry("tool_version".to_string())
        .or_insert_with(|| Value::from(JOURNAL_VERSION));

    let mut sorted = Map::new();
    let mut keys: Vec<String> = data.keys().cloned().collect();
    keys.sort();
    for key in keys {
        if let Some(value) = data.get(&key) {
            sorted.insert(key, value.clone());
        }
    }
    let text = format!(
        "{}\n",
        serde_json::to_string_pretty(&Value::Object(sorted)).map_err(|e| e.to_string())?
    );
    write_text(&journal, &text)
}
