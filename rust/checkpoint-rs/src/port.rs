//! The Rust port of `checkpoint.py`.

#![forbid(unsafe_code)]

use serde_json::{Map, Value};
use std::collections::BTreeMap;
use std::fs;
use std::path::PathBuf;
use std::time::{SystemTime, UNIX_EPOCH};

const NAME: &str = "completed.json";
const VERSION: i128 = 1;
const UNSAFE_TYPE: &str =
    "argument should be a str or an os.PathLike object where __fspath__ returns a str, not ";

fn type_name(value: &Value) -> String {
    match value {
        Value::Null => "NoneType",
        Value::Bool(_) => "bool",
        Value::Number(number) => {
            if number.is_i64() || number.is_u64() {
                "int"
            } else {
                "float"
            }
        }
        Value::String(_) => "str",
        Value::Array(_) => "list",
        Value::Object(map) => {
            if map.contains_key("$path") {
                "pathlib.Path"
            } else if map.contains_key("$bytes") {
                "bytes"
            } else if map.contains_key("$tuple") {
                "tuple"
            } else {
                "dict"
            }
        }
    }
    .to_string()
}

fn type_error(kind: &str) -> String {
    format!("TypeError: {UNSAFE_TYPE}'{kind}'")
}

fn path_text(value: &Value) -> Result<String, String> {
    match value {
        Value::String(text) => Ok(text.clone()),
        Value::Object(map) if map.len() == 1 => match map.get("$path") {
            Some(Value::String(text)) => Ok(text.clone()),
            Some(Value::Array(_)) => Err(type_error("bytes")),
            Some(other) => Err(type_error(&type_name(other))),
            None => Err(type_error("pathlib.Path")),
        },
        other => Err(type_error(&type_name(other))),
    }
}

fn split_drive(text: &str) -> (String, &str) {
    let mut chars = text.chars();
    let first = match chars.next() {
        Some(ch) => ch,
        None => return (String::new(), text),
    };
    if first != '\\' && first != '/' && first.len_utf16() == 1 && chars.next() == Some(':') {
        let end = first.len_utf8() + 1;
        return (text[..end].to_string(), &text[end..]);
    }
    if (first == '\\' || first == '/')
        && text.len() > 1
        && (text.as_bytes()[1] == b'\\' || text.as_bytes()[1] == b'/')
    {
        let rest = &text[2..];
        let server_end = rest.find(['\\', '/']).unwrap_or(rest.len());
        if server_end == 0 {
            return (String::new(), text);
        }
        let after_server = &rest[server_end..];
        let trimmed = after_server.trim_start_matches(['\\', '/']);
        if trimmed.is_empty() {
            return (String::new(), text);
        }
        let share_end = trimmed.find(['\\', '/']).unwrap_or(trimmed.len());
        let end = 2 + server_end + (after_server.len() - trimmed.len()) + share_end;
        return (text[..end].to_string(), &text[end..]);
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
    let body = rest.trim_start_matches('\\');
    let mut components = Vec::new();
    for component in body.split('\\') {
        if component.is_empty() || component == "." {
            continue;
        }
        components.push(component);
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
    if cand_rest.starts_with('\\') {
        let (base_drive, _) = split_drive(&base);
        return format!("{}{}", base_drive, candidate);
    }
    if base == "." {
        return candidate;
    }
    let (base_drive, base_rest) = split_drive(&base);
    if !base_drive.is_empty() && base_rest.is_empty() {
        return format!("{}{}", base_drive, candidate);
    }
    if base.ends_with('\\') {
        return format!("{}{}", base, candidate);
    }
    format!("{}\\{}", base, candidate)
}

fn home_dir() -> Option<String> {
    if let Ok(home) = std::env::var("USERPROFILE")
        && !home.is_empty()
    {
        return Some(home);
    }
    let drive = std::env::var("HOMEDRIVE").ok()?;
    let path = std::env::var("HOMEPATH").ok()?;
    Some(format!("{}{}", drive, path))
}

fn expanduser(raw: &str) -> String {
    if !raw.starts_with('~') {
        return raw.to_string();
    }
    let rest = &raw[1..];
    let end = rest.find(['\\', '/']).unwrap_or(rest.len());
    let user = &rest[..end];
    let tail = &rest[end..];
    let home = match home_dir() {
        Some(home) => home,
        None => return raw.to_string(),
    };
    let base = if user.is_empty() {
        home
    } else {
        match std::path::Path::new(&home).parent() {
            Some(parent) => join(&parent.to_string_lossy(), user),
            None => home,
        }
    };
    if tail.is_empty() {
        return base;
    }
    join(&base, tail.trim_start_matches(['\\', '/']))
}

fn empty_record() -> Value {
    let mut map = Map::new();
    map.insert("version".to_string(), Value::from(1));
    map.insert("apps".to_string(), Value::Object(Map::new()));
    Value::Object(map)
}

fn truthy(value: &Value) -> bool {
    match value {
        Value::Null => false,
        Value::Bool(value) => *value,
        Value::Number(number) => number.as_f64() != Some(0.0),
        Value::String(text) => !text.is_empty(),
        Value::Array(items) => !items.is_empty(),
        Value::Object(map) => !map.is_empty(),
    }
}

fn parse_py_int(text: &str) -> Option<i128> {
    let trimmed = text.trim();
    if trimmed.is_empty() {
        return None;
    }
    let cleaned = trimmed.replace('_', "");
    cleaned.parse::<i128>().ok()
}

fn as_int(value: Option<&Value>) -> i128 {
    match value {
        None => 0,
        Some(Value::Bool(value)) => {
            if *value {
                1
            } else {
                0
            }
        }
        Some(Value::Number(number)) => {
            if let Some(value) = number.as_i64() {
                i128::from(value)
            } else if let Some(value) = number.as_u64() {
                i128::from(value)
            } else if let Some(value) = number.as_f64() {
                value.trunc() as i128
            } else {
                0
            }
        }
        Some(Value::String(text)) => parse_py_int(text).unwrap_or(0),
        Some(_) => 0,
    }
}

fn attribute_error(value: &Value, name: &str) -> String {
    format!(
        "AttributeError: '{}' object has no attribute '{name}'",
        type_name(value)
    )
}

fn py_get<'a>(value: &'a Value, key: &str) -> Result<&'a Value, String> {
    match value {
        Value::Object(map) => Ok(map.get(key).unwrap_or(&Value::Null)),
        other => Err(attribute_error(other, "get")),
    }
}

fn py_repr(value: &Value) -> String {
    match value {
        Value::Null => "None".to_string(),
        Value::Bool(value) => {
            if *value {
                "True".to_string()
            } else {
                "False".to_string()
            }
        }
        Value::Number(number) => number.to_string(),
        Value::String(text) => {
            let mut out = String::from("'");
            for ch in text.chars() {
                match ch {
                    '\\' => out.push_str("\\\\"),
                    '\'' => out.push_str("\\'"),
                    '\n' => out.push_str("\\n"),
                    '\r' => out.push_str("\\r"),
                    '\t' => out.push_str("\\t"),
                    ch => out.push(ch),
                }
            }
            out.push('\'');
            out
        }
        Value::Array(items) => {
            let parts: Vec<String> = items.iter().map(py_repr).collect();
            format!("[{}]", parts.join(", "))
        }
        Value::Object(map) => {
            if let Some(Value::String(text)) = map.get("$path") {
                return py_path(text);
            }
            let parts: Vec<String> = map
                .iter()
                .map(|(key, value)| {
                    format!(
                        "{}: {}",
                        py_repr(&Value::String(key.clone())),
                        py_repr(value)
                    )
                })
                .collect();
            format!("{{{}}}", parts.join(", "))
        }
    }
}

fn py_str(value: &Value) -> String {
    match value {
        Value::String(text) => text.clone(),
        Value::Object(map) => {
            if let Some(Value::String(text)) = map.get("$path") {
                py_path(text)
            } else {
                py_repr(value)
            }
        }
        other => py_repr(other),
    }
}

fn unicode_error(error: std::string::FromUtf8Error) -> String {
    let valid = error.utf8_error().valid_up_to();
    let byte = error.as_bytes().get(valid).copied().unwrap_or(0);
    format!(
        "UnicodeDecodeError: 'utf-8' codec can't decode byte 0x{byte:02x} in position {valid}: invalid start byte"
    )
}

fn sorted_value(value: &Value) -> Value {
    match value {
        Value::Object(map) => {
            let mut sorted = BTreeMap::new();
            for (key, value) in map {
                sorted.insert(key.clone(), sorted_value(value));
            }
            let mut out = Map::new();
            for (key, value) in sorted {
                out.insert(key, value);
            }
            Value::Object(out)
        }
        Value::Array(items) => Value::Array(items.iter().map(sorted_value).collect()),
        other => other.clone(),
    }
}

fn write_json_string(text: &str, out: &mut String) {
    out.push('"');
    for ch in text.chars() {
        match ch {
            '"' => out.push_str("\\\""),
            '\\' => out.push_str("\\\\"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            '\u{08}' => out.push_str("\\b"),
            '\u{0c}' => out.push_str("\\f"),
            ch if (ch as u32) < 0x20 => out.push_str(&format!("\\u{:04x}", ch as u32)),
            ch if ch.is_ascii() => out.push(ch),
            ch => {
                let mut units = [0u16; 2];
                for unit in ch.encode_utf16(&mut units) {
                    out.push_str(&format!("\\u{:04x}", unit));
                }
            }
        }
    }
    out.push('"');
}

fn write_json(value: &Value, level: usize, out: &mut String) {
    match value {
        Value::Null => out.push_str("null"),
        Value::Bool(value) => out.push_str(if *value { "true" } else { "false" }),
        Value::Number(number) => out.push_str(&number.to_string()),
        Value::String(text) => write_json_string(text, out),
        Value::Array(items) => {
            if items.is_empty() {
                out.push_str("[]");
                return;
            }
            out.push_str("[\n");
            for (index, item) in items.iter().enumerate() {
                out.push_str(&" ".repeat(level + 1));
                write_json(item, level + 1, out);
                if index + 1 < items.len() {
                    out.push(',');
                }
                out.push('\n');
            }
            out.push_str(&" ".repeat(level));
            out.push(']');
        }
        Value::Object(map) => {
            if map.is_empty() {
                out.push_str("{}");
                return;
            }
            out.push_str("{\n");
            let length = map.len();
            for (index, (key, value)) in map.iter().enumerate() {
                out.push_str(&" ".repeat(level + 1));
                write_json_string(key, out);
                out.push_str(": ");
                write_json(value, level + 1, out);
                if index + 1 < length {
                    out.push(',');
                }
                out.push('\n');
            }
            out.push_str(&" ".repeat(level));
            out.push('}');
        }
    }
}

fn json_pretty(value: &Value) -> String {
    let sorted = sorted_value(value);
    let mut out = String::new();
    write_json(&sorted, 0, &mut out);
    out.push('\n');
    out
}

fn now_seconds() -> f64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|duration| duration.as_secs_f64())
        .unwrap_or(0.0)
}

/// Port of `path` (`checkpoint.py:44`).
pub fn path(out: serde_json::Value) -> Result<std::path::PathBuf, String> {
    let raw = path_text(&out)?;
    let base = py_path(&expanduser(&raw));
    let directory = join(&base, ".zaku");
    Ok(PathBuf::from(join(&directory, NAME)))
}

/// Port of `load` (`checkpoint.py:66`).
pub fn load(out: serde_json::Value) -> Result<serde_json::Value, String> {
    let target = path(out)?;
    let bytes = match fs::read(&target) {
        Ok(bytes) => bytes,
        Err(_) => return Ok(empty_record()),
    };
    let raw = match String::from_utf8(bytes) {
        Ok(raw) => raw,
        Err(error) => return Err(unicode_error(error)),
    };
    let raw = raw.replace("\r\n", "\n").replace('\r', "\n");
    let data: Value = match serde_json::from_str(&raw) {
        Ok(data) => data,
        Err(_) => return Ok(empty_record()),
    };
    let object = match &data {
        Value::Object(map) => map,
        _ => return Ok(empty_record()),
    };
    let apps = match object.get("apps") {
        Some(Value::Object(apps)) => apps,
        _ => return Ok(empty_record()),
    };
    let _ = apps;
    if as_int(object.get("version")) != VERSION {
        return Ok(empty_record());
    }
    Ok(data)
}

/// Port of `completed` (`checkpoint.py:94`).
pub fn completed(
    out: serde_json::Value,
    appid: i64,
    depot: i64,
    manifest: i64,
) -> Result<Option<serde_json::Value>, String> {
    let data = load(out)?;
    let empty = Value::Object(Map::new());
    let apps = data.get("apps").unwrap_or(&empty);
    let key = appid.to_string();
    let app_value = py_get(apps, &key)?;
    let app = if truthy(app_value) { app_value } else { &empty };
    let depots_value = py_get(app, "depots")?;
    let depots = if truthy(depots_value) {
        depots_value
    } else {
        &empty
    };
    let entry = py_get(depots, &depot.to_string())?;
    let entry = match entry {
        Value::Object(map) => map,
        _ => return Ok(None),
    };
    let recorded = Value::Object(entry.clone());
    if as_int(recorded.get("manifest")) != i128::from(manifest) {
        return Ok(None);
    }
    Ok(Some(recorded))
}

/// Port of `mark` (`checkpoint.py:111`).
///
/// `dest` defaults to `""` in the source.
///
/// `files` defaults to `0` in the source.
///
/// `bytes` defaults to `0` in the source.
///
/// `built` defaults to `""` in the source.
pub fn mark(
    out: serde_json::Value,
    appid: i64,
    depot: i64,
    manifest: i64,
    dest: serde_json::Value,
    files: i64,
    bytes: i64,
    built: String,
) -> Result<bool, String> {
    let dest_text = py_str(&dest);
    let mut data = load(out.clone())?;
    let object = match &mut data {
        Value::Object(map) => map,
        _ => return Ok(false),
    };
    let apps_value = object
        .entry("apps".to_string())
        .or_insert_with(|| Value::Object(Map::new()));
    let apps = match apps_value {
        Value::Object(map) => map,
        other => return Err(attribute_error(other, "setdefault")),
    };
    let key = appid.to_string();
    let valid = match apps.get(&key) {
        Some(Value::Object(app)) => app.get("depots").is_some_and(Value::is_object),
        _ => false,
    };
    if !valid {
        let mut app = Map::new();
        app.insert("dest".to_string(), Value::String(dest_text.clone()));
        app.insert("depots".to_string(), Value::Object(Map::new()));
        apps.insert(key.clone(), Value::Object(app));
    }
    let app = match apps.get_mut(&key) {
        Some(Value::Object(map)) => map,
        _ => return Ok(false),
    };
    app.insert("dest".to_string(), Value::String(dest_text));
    let depots = match app.get_mut("depots") {
        Some(Value::Object(map)) => map,
        _ => return Ok(false),
    };
    let mut entry = Map::new();
    entry.insert("manifest".to_string(), Value::from(manifest));
    entry.insert("files".to_string(), Value::from(files));
    entry.insert("bytes".to_string(), Value::from(bytes));
    entry.insert("built".to_string(), Value::String(built));
    let at = (now_seconds() * 1000.0).round() / 1000.0;
    entry.insert(
        "at".to_string(),
        serde_json::Number::from_f64(at).map_or(Value::from(0), Value::Number),
    );
    depots.insert(depot.to_string(), Value::Object(entry));
    save(out, data)
}

/// Port of `save` (`checkpoint.py:139`).
pub fn save(out: serde_json::Value, data: serde_json::Value) -> Result<bool, String> {
    let target = path(out)?;
    let file_name = target
        .file_name()
        .map(|name| name.to_string_lossy().into_owned())
        .unwrap_or_else(|| NAME.to_string());
    let temporary = target.with_file_name(format!("{file_name}.tmp"));
    let parent = target.parent().map(PathBuf::from);
    let result = (|| -> std::io::Result<()> {
        if let Some(parent) = parent {
            fs::create_dir_all(parent)?;
        }
        fs::write(&temporary, json_pretty(&data))?;
        fs::rename(&temporary, &target)?;
        Ok(())
    })();
    if result.is_err() {
        let _ = fs::remove_file(&temporary);
    }
    Ok(result.is_ok())
}

/// Port of `forget` (`checkpoint.py:165`).
///
/// `depot` defaults to `None` in the source.
pub fn forget(out: serde_json::Value, appid: i64, depot: Option<i64>) -> Result<i64, String> {
    let mut data = load(out.clone())?;
    let key = appid.to_string();
    let removed;
    let mut remove_app = false;
    {
        let object = match &mut data {
            Value::Object(map) => map,
            _ => return Ok(0),
        };
        let apps = match object.get_mut("apps") {
            Some(Value::Object(map)) => map,
            _ => return Ok(0),
        };
        let app = match apps.get_mut(&key) {
            Some(Value::Object(map)) => map,
            _ => return Ok(0),
        };
        match depot {
            Some(depot) => {
                let depot_key = depot.to_string();
                match app.get_mut("depots") {
                    Some(Value::Object(depots)) => {
                        removed = if depots.remove(&depot_key).is_some() {
                            1
                        } else {
                            0
                        };
                    }
                    Some(other) if truthy(other) => {
                        return Err(match other {
                            Value::Array(_) => {
                                "TypeError: pop expected at most 1 argument, got 2".to_string()
                            }
                            other => attribute_error(other, "pop"),
                        });
                    }
                    _ => return Ok(0),
                }
            }
            None => {
                let count = match app.get("depots") {
                    Some(Value::Object(depots)) => depots.len(),
                    Some(Value::Array(depots)) => depots.len(),
                    Some(Value::String(depots)) => depots.chars().count(),
                    Some(other) if truthy(other) => {
                        return Err(format!(
                            "TypeError: object of type '{}' has no len()",
                            type_name(other)
                        ));
                    }
                    _ => 0,
                };
                if count == 0 {
                    return Ok(0);
                }
                removed = count as i64;
                remove_app = true;
            }
        }
        if remove_app {
            apps.remove(&key);
        }
    }
    if removed == 0 {
        return Ok(0);
    }
    Ok(if save(out, data)? { removed } else { 0 })
}
