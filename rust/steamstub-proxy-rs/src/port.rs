//! The Rust port of `steamstub_proxy.py`.

#![forbid(unsafe_code)]
#![allow(dead_code)]

use serde_json::{Map, Value};
use std::fs;
use std::io::{Read, Seek, SeekFrom};
use std::path::{Path, PathBuf};
use std::time::Instant;

const STUB_PROFILE: &str = "Steam stub patcher";
const DEPLOY_NAME: &str = "winmm.dll";
const STUB_FILES: [&str; 2] = ["steamstub_x64.dll", "steamstub_x32.dll"];

/// Port of `bitness` (`steamstub_proxy.py:66`).
pub fn bitness(exe: std::path::PathBuf) -> Result<Option<bool>, String> {
    let mut handle = match std::fs::File::open(&exe) {
        Ok(handle) => handle,
        Err(_) => return Ok(None),
    };
    let mut head = [0u8; 0x40];
    if handle.read(&mut head).is_err() {
        return Ok(None);
    }
    if &head[..2] != b"MZ" {
        return Ok(None);
    }
    let offset = u32::from_le_bytes([head[0x3C], head[0x3D], head[0x3E], head[0x3F]]) as u64;
    if handle.seek(SeekFrom::Start(offset)).is_err() {
        return Ok(None);
    }
    let mut pe = [0u8; 6];
    if handle.read(&mut pe).is_err() {
        return Ok(None);
    }
    if &pe[..4] != b"PE\0\0" {
        return Ok(None);
    }
    let machine = u16::from_le_bytes([pe[4], pe[5]]);
    Ok(Some(matches!(machine, 0x8664 | 0xAA64)))
}

fn type_name(value: &Value) -> String {
    let name = match value {
        Value::Null => "NoneType",
        Value::Bool(_) => "bool",
        Value::Number(n) if n.is_i64() || n.is_u64() => "int",
        Value::Number(_) => "float",
        Value::String(_) => "str",
        Value::Array(_) => "list",
        Value::Object(map) if map.contains_key("$path") && map.len() == 1 => "pathlib.Path",
        Value::Object(map) if map.contains_key("$bytes") && map.len() == 1 => "bytes",
        Value::Object(map) if map.contains_key("$tuple") && map.len() == 1 => "tuple",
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
            Some(Value::Array(_)) => Err(format!("{PATH_ERR}'bytes'")),
            Some(other) => Err(format!("{PATH_ERR}'{}'", type_name(other))),
            None => Err(format!("{PATH_ERR}'pathlib.Path'")),
        },
        other => Err(format!("{PATH_ERR}'{}'", type_name(other))),
    }
}

fn truthy(value: &Value) -> bool {
    match value {
        Value::Null => false,
        Value::Bool(flag) => *flag,
        Value::Number(n) => n.as_f64().unwrap_or(0.0) != 0.0,
        Value::String(text) => !text.is_empty(),
        Value::Array(items) => !items.is_empty(),
        Value::Object(map) => !map.is_empty(),
    }
}

fn split_drive(text: &str) -> (String, &str) {
    let bytes = text.as_bytes();
    if bytes.len() >= 2 && bytes[1] == b':' && bytes[0].is_ascii_alphabetic() {
        return (text[..2].to_string(), &text[2..]);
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
        }
        return out;
    }
    if !drive.is_empty() && !rooted && !rest.is_empty() && !rest.starts_with('\\') {
        // Keep drive-relative paths drive-relative.
    } else if !out.is_empty() && !out.ends_with('\\') {
        out.push('\\');
    }
    out.push_str(&components.join("\\"));
    out
}

fn path_name(path: &str) -> String {
    let normalized = py_path(path);
    let trimmed = normalized.trim_end_matches('\\');
    if trimmed.is_empty() || trimmed == "." {
        return String::new();
    }
    let (drive, rest) = split_drive(trimmed);
    if !drive.is_empty() && rest.is_empty() {
        return String::new();
    }
    trimmed.rsplit('\\').next().unwrap_or_default().to_string()
}

fn path_parent(path: &str) -> String {
    let normalized = py_path(path);
    let trimmed = normalized.trim_end_matches('\\');
    if trimmed.is_empty() || trimmed == "." {
        return ".".to_string();
    }
    match trimmed.rfind('\\') {
        Some(0) => "\\".to_string(),
        Some(index) => trimmed[..index].to_string(),
        None => ".".to_string(),
    }
}

fn result_marker(ok: bool, message: String, changed: Vec<String>, declined: bool) -> Value {
    let mut attrs = Map::new();
    attrs.insert("ok".to_string(), Value::Bool(ok));
    attrs.insert("message".to_string(), Value::String(message));
    attrs.insert(
        "changed".to_string(),
        Value::Array(changed.into_iter().map(Value::String).collect()),
    );
    attrs.insert("declined".to_string(), Value::Bool(declined));
    Value::Object(Map::from_iter([
        ("$object".to_string(), Value::String("Result".to_string())),
        ("attrs".to_string(), Value::Object(attrs)),
    ]))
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

fn payload(name: &str) -> Result<PathBuf, String> {
    rune_rs::port::payload(STUB_PROFILE.to_string(), name.to_string(), Value::Null)
}

fn is_ours(dest: &str) -> bool {
    for name in STUB_FILES {
        let Ok(pinned) = payload(name) else {
            continue;
        };
        if !pinned.is_file() {
            continue;
        }
        let (Ok(pinned_bytes), Ok(dest_bytes)) = (fs::read(&pinned), fs::read(dest)) else {
            continue;
        };
        if pinned_bytes == dest_bytes {
            return true;
        }
    }
    false
}

fn refuse_existing(exe_dir: &str) -> String {
    format!(
        "a {DEPLOY_NAME} is already in {exe_dir} and this tool did not put it there, so it was not replaced. SteamStub removal by proxy needs that slot; use the steamless method for this game, which does not"
    )
}

fn journal_record(root: &str, created: &[String]) -> Result<(), String> {
    let game_dir = Value::String(root.to_string());
    let mut data = match fixjournal_rs::port::read(game_dir.clone())? {
        Value::Object(map) => map,
        _ => Map::new(),
    };
    let mut merged: Vec<String> = match data.get("created") {
        Some(Value::Array(items)) => items
            .iter()
            .filter_map(|item| item.as_str().map(str::to_string))
            .collect(),
        _ => Vec::new(),
    };
    for name in created {
        if !merged.contains(name) {
            merged.push(name.clone());
        }
    }
    merged.sort();
    data.insert(
        "created".to_string(),
        Value::Array(merged.into_iter().map(Value::String).collect()),
    );
    fixjournal_rs::port::write(game_dir, Value::Object(data))?;
    Ok(())
}

fn emit_line(emit: &Option<Value>, line: String) -> Result<(), String> {
    match emit {
        None => {
            use std::io::Write;
            let _ = writeln!(std::io::stderr(), "  .. {line}");
            let _ = std::io::stderr().flush();
            Ok(())
        }
        Some(Value::Null) => Err("TypeError: 'NoneType' object is not callable".to_string()),
        Some(other) => Err(format!(
            "TypeError: '{}' object is not callable",
            type_name(other)
        )),
    }
}

/// Native deploy. `log` receives the lines the Python `emit` callback would get.
pub fn deploy_native(exe_path: &str, log: &mut Vec<String>) -> Result<Value, String> {
    let started = Instant::now();
    let path = py_path(exe_path);
    if !Path::new(&path).is_file() {
        return Ok(result_marker(
            false,
            format!("{path} is not a file"),
            Vec::new(),
            false,
        ));
    }
    let (ok, why) = tuple_parts(&rune_rs::port::complete(
        STUB_PROFILE.to_string(),
        Value::Null,
    )?);
    if !ok {
        return Ok(result_marker(
            false,
            format!("the vendored SteamStub patcher is not usable and nothing was fetched: {why}"),
            Vec::new(),
            false,
        ));
    }
    let is64 = match bitness(PathBuf::from(&path))? {
        Some(flag) => flag,
        None => {
            let name = path_name(&path);
            return Ok(result_marker(
                false,
                format!(
                    "{name} could not be read as a PE, so its bitness is unknown and the wrong patcher would be deployed"
                ),
                Vec::new(),
                false,
            ));
        }
    };
    let source_name = if is64 { STUB_FILES[0] } else { STUB_FILES[1] };
    let source = payload(source_name)?;
    let source_text = py_path(&source.to_string_lossy());
    if !source.is_file() {
        return Ok(result_marker(
            false,
            format!("the vendored patcher {source_name} is not on disk"),
            Vec::new(),
            false,
        ));
    }
    let name = path_name(&path);
    let parent = path_parent(&path);
    let dest = if parent == "." || parent == "\\" {
        format!("{parent}{DEPLOY_NAME}")
    } else {
        format!("{parent}\\{DEPLOY_NAME}")
    };
    let dest = py_path(&dest);
    if Path::new(&dest).is_file() {
        if is_ours(&dest) {
            return Ok(result_marker(
                false,
                format!("{name}: {DEPLOY_NAME} is already the SteamStub proxy"),
                Vec::new(),
                true,
            ));
        }
        return Ok(result_marker(
            false,
            refuse_existing(&parent),
            Vec::new(),
            true,
        ));
    }
    if let Err(error) = safepath_rs::port::copy(
        Value::String(source_text.clone()),
        Value::String(parent.clone()),
        Value::String(dest.clone()),
    ) {
        if let Some(message) = error.strip_prefix("Outside: ") {
            return Ok(result_marker(
                false,
                format!("the {DEPLOY_NAME} would land outside the game: {message}"),
                Vec::new(),
                false,
            ));
        }
        return Ok(result_marker(
            false,
            format!("could not write {dest}: {error}"),
            Vec::new(),
            false,
        ));
    }
    if let Err(error) = journal_record(&parent, &[DEPLOY_NAME.to_string()]) {
        log.push(format!("  ! deployed, but could not journal it: {error}"));
    }
    log.push(format!(
        "{name}: {source_name} -> {DEPLOY_NAME} ({}-bit executable), {:.1}s",
        if is64 { "64" } else { "32" },
        started.elapsed().as_secs_f64()
    ));
    Ok(result_marker(
        true,
        format!("patched SteamStub by proxy ({DEPLOY_NAME}), executable left byte-identical"),
        vec![DEPLOY_NAME.to_string()],
        false,
    ))
}

/// Port of `deploy` (`steamstub_proxy.py:133`).
pub fn deploy(exe: Value, game_dir: Option<Value>, emit: Option<Value>) -> Result<Value, String> {
    let _ = game_dir;
    let path = path_text(&exe)?;
    let mut log = Vec::new();
    let result = deploy_native(&path, &mut log)?;
    for line in log {
        emit_line(&emit, line)?;
    }
    Ok(result)
}
