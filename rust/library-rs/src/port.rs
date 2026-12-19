//! The Rust port of `library.py`.

#![forbid(unsafe_code)]

use serde_json::{Map, Value};
use std::collections::BTreeMap;
use std::env;
use std::fs;
use std::io::Write;
use std::path::{Path, PathBuf};
use std::time::{SystemTime, UNIX_EPOCH};

const FILENAME: &str = "library.jsonl";
const VERSION: i64 = 1;

#[derive(Clone)]
struct Entry {
    appid: i64,
    name: String,
    dest: String,
    branch: String,
    fetched_at: String,
    tool_version: String,
    size_on_disk: i64,
    transferred: i64,
    key_origins: Map<String, Value>,
    depots: Vec<Value>,
    buildid: i64,
    build_source: String,
    fix: Map<String, Value>,
    status: Map<String, Value>,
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

fn parse_py_int(text: &str) -> Option<i64> {
    let trimmed = text.trim();
    if trimmed.is_empty() {
        return None;
    }
    let cleaned = trimmed.replace('_', "");
    cleaned.parse::<i64>().ok()
}

fn py_int(value: &Value) -> Result<i64, String> {
    match value {
        Value::Bool(value) => Ok(if *value { 1 } else { 0 }),
        Value::Number(number) => {
            if let Some(value) = number.as_i64() {
                return Ok(value);
            }
            if let Some(value) = number.as_u64() {
                return i64::try_from(value)
                    .map_err(|_| "OverflowError: int too large".to_string());
            }
            match number.as_f64() {
                Some(value) if value.is_finite() => Ok(value.trunc() as i64),
                _ => Err("ValueError: cannot convert float NaN or infinity to integer".to_string()),
            }
        }
        Value::String(text) => parse_py_int(text)
            .ok_or_else(|| format!("ValueError: invalid literal for int() with base 10: '{text}'")),
        other => Err(format!(
            "TypeError: int() argument must be a string, a bytes-like object or a real number, not '{}'",
            type_name(other)
        )),
    }
}

fn type_name(value: &Value) -> &'static str {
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
        Value::Object(_) => "dict",
    }
}

fn py_str(value: &Value) -> String {
    match value {
        Value::String(text) => text.clone(),
        Value::Bool(value) => if *value { "True" } else { "False" }.to_string(),
        Value::Number(number) => number.to_string(),
        Value::Null => "None".to_string(),
        other => serde_json::to_string(other).unwrap_or_default(),
    }
}

fn int_or_zero(value: Option<&Value>) -> Result<i64, String> {
    match value {
        Some(value) if truthy(value) => py_int(value),
        _ => Ok(0),
    }
}

fn str_or_empty(value: Option<&Value>) -> String {
    match value {
        Some(value) if truthy(value) => py_str(value),
        _ => String::new(),
    }
}

fn copy_map(value: Option<&Value>) -> Result<Map<String, Value>, String> {
    match value {
        Some(value) if truthy(value) => match value {
            Value::Object(map) => Ok(map.clone()),
            Value::Array(items) => {
                let mut out = Map::new();
                for item in items {
                    if let Value::Array(pair) = item
                        && pair.len() == 2
                        && let Value::String(key) = &pair[0]
                    {
                        out.insert(key.clone(), pair[1].clone());
                    } else {
                        return Err(
                            "ValueError: dictionary update sequence element has wrong length"
                                .to_string(),
                        );
                    }
                }
                Ok(out)
            }
            other => Err(format!(
                "TypeError: '{}' object is not iterable",
                type_name(other)
            )),
        },
        _ => Ok(Map::new()),
    }
}

fn entry_from_dict(raw: &Map<String, Value>) -> Result<Entry, String> {
    let key_origins = match raw.get("key_origins") {
        Some(value) if truthy(value) => {
            let source = match value {
                Value::Object(map) => map,
                other => {
                    return Err(format!(
                        "AttributeError: '{}' object has no attribute 'items'",
                        type_name(other)
                    ));
                }
            };
            let mut out = Map::new();
            for (key, item) in source {
                out.insert(key.clone(), Value::from(py_int(item)?));
            }
            out
        }
        _ => Map::new(),
    };
    let depots = match raw.get("depots") {
        Some(value) if truthy(value) => match value {
            Value::Array(items) => items
                .iter()
                .filter_map(|item| item.as_object().cloned().map(Value::Object))
                .collect(),
            Value::String(_) | Value::Object(_) => Vec::new(),
            other => {
                return Err(format!(
                    "TypeError: '{}' object is not iterable",
                    type_name(other)
                ));
            }
        },
        _ => Vec::new(),
    };
    Ok(Entry {
        appid: int_or_zero(raw.get("appid"))?,
        name: str_or_empty(raw.get("name")),
        dest: str_or_empty(raw.get("dest")),
        branch: str_or_empty(raw.get("branch")),
        fetched_at: str_or_empty(raw.get("fetched_at")),
        tool_version: str_or_empty(raw.get("tool_version")),
        size_on_disk: int_or_zero(raw.get("size_on_disk"))?,
        transferred: int_or_zero(raw.get("transferred"))?,
        key_origins,
        depots,
        buildid: int_or_zero(raw.get("buildid"))?,
        build_source: str_or_empty(raw.get("build_source")),
        fix: copy_map(raw.get("fix"))?,
        status: copy_map(raw.get("status"))?,
    })
}

impl Entry {
    fn to_attrs(&self) -> Map<String, Value> {
        Map::from_iter([
            ("appid".to_string(), Value::from(self.appid)),
            ("name".to_string(), Value::String(self.name.clone())),
            ("dest".to_string(), Value::String(self.dest.clone())),
            ("branch".to_string(), Value::String(self.branch.clone())),
            (
                "fetched_at".to_string(),
                Value::String(self.fetched_at.clone()),
            ),
            (
                "tool_version".to_string(),
                Value::String(self.tool_version.clone()),
            ),
            ("size_on_disk".to_string(), Value::from(self.size_on_disk)),
            ("transferred".to_string(), Value::from(self.transferred)),
            (
                "key_origins".to_string(),
                Value::Object(self.key_origins.clone()),
            ),
            ("depots".to_string(), Value::Array(self.depots.clone())),
            ("buildid".to_string(), Value::from(self.buildid)),
            (
                "build_source".to_string(),
                Value::String(self.build_source.clone()),
            ),
            ("fix".to_string(), Value::Object(self.fix.clone())),
            ("status".to_string(), Value::Object(self.status.clone())),
        ])
    }

    fn to_marker(&self) -> Value {
        let mut marker = Map::new();
        marker.insert("$object".to_string(), Value::String("Entry".to_string()));
        marker.insert("attrs".to_string(), Value::Object(self.to_attrs()));
        Value::Object(marker)
    }
}

fn normalize_seps(raw: &str) -> String {
    raw.replace('/', "\\")
}

fn join_path(base: &str, child: &str) -> String {
    if child.is_empty() {
        return base.to_string();
    }
    if base.is_empty() {
        return child.to_string();
    }
    if base.ends_with('\\') {
        format!("{base}{child}")
    } else {
        format!("{base}\\{child}")
    }
}

fn home_dir() -> Option<String> {
    if let Ok(profile) = env::var("USERPROFILE")
        && !profile.is_empty()
    {
        return Some(profile);
    }
    if let Ok(home) = env::var("HOME")
        && !home.is_empty()
    {
        return Some(home);
    }
    let drive = env::var("HOMEDRIVE").ok()?;
    let path = env::var("HOMEPATH").ok()?;
    Some(format!("{drive}{path}"))
}

fn expanduser(raw: &str) -> String {
    let normalized = normalize_seps(raw);
    let Some(rest) = normalized.strip_prefix('~') else {
        return normalized;
    };
    let end = rest.find('\\').unwrap_or(rest.len());
    let user = &rest[..end];
    let tail = &rest[end..];
    let Some(home) = home_dir() else {
        return normalized;
    };
    let base = if user.is_empty() {
        normalize_seps(&home)
    } else {
        let Some(parent) = Path::new(&home).parent() else {
            return normalized;
        };
        join_path(&normalize_seps(&parent.to_string_lossy()), user)
    };
    join_path(&base, tail.trim_start_matches('\\'))
}

/// Port of `data_dir` (`library.py:62`).
pub fn data_dir() -> String {
    let raw = env::var("ZAKURO_LIBRARY_DIR").unwrap_or_default();
    let trimmed = raw.trim();
    if trimmed.is_empty() {
        let home = home_dir()
            .map(|value| normalize_seps(&value))
            .unwrap_or_default();
        let base = join_path(&home, ".local");
        let base = join_path(&base, "share");
        join_path(&base, "zaku")
    } else {
        expanduser(trimmed)
    }
}

fn path_buf() -> PathBuf {
    PathBuf::from(join_path(&data_dir(), FILENAME))
}

/// Port of `path` (`library.py:69`).
pub fn path() -> Result<PathBuf, String> {
    Ok(path_buf())
}

fn write_py_string(text: &str, out: &mut String) {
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
            ch if (ch as u32) <= 0xFFFF => out.push_str(&format!("\\u{:04x}", ch as u32)),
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

fn write_py_json(value: &Value, out: &mut String) {
    match value {
        Value::Null => out.push_str("null"),
        Value::Bool(value) => out.push_str(if *value { "true" } else { "false" }),
        Value::Number(number) => out.push_str(&number.to_string()),
        Value::String(text) => write_py_string(text, out),
        Value::Array(items) => {
            out.push('[');
            for (index, item) in items.iter().enumerate() {
                if index > 0 {
                    out.push_str(", ");
                }
                write_py_json(item, out);
            }
            out.push(']');
        }
        Value::Object(map) => {
            out.push('{');
            let mut sorted: BTreeMap<&str, &Value> = BTreeMap::new();
            for (key, item) in map {
                sorted.insert(key.as_str(), item);
            }
            for (index, (key, item)) in sorted.into_iter().enumerate() {
                if index > 0 {
                    out.push_str(", ");
                }
                write_py_string(key, out);
                out.push_str(": ");
                write_py_json(item, out);
            }
            out.push('}');
        }
    }
}

fn py_json(value: &Value) -> String {
    let mut out = String::new();
    write_py_json(value, &mut out);
    out
}

fn entry_attrs(value: &Value) -> Option<&Map<String, Value>> {
    let map = value.as_object()?;
    if let (Some(Value::String(class)), Some(Value::Object(attrs))) =
        (map.get("$object"), map.get("attrs"))
        && class == "Entry"
    {
        return Some(attrs);
    }
    if let Some(Value::Object(inner)) = map.get("$object")
        && let (Some(Value::String(class)), Some(Value::Object(attrs))) =
            (inner.get("$object"), inner.get("attrs"))
        && class == "Entry"
    {
        return Some(attrs);
    }
    None
}

fn copied_object(value: Option<&Value>) -> Result<Value, String> {
    match value {
        None => Ok(Value::Object(Map::new())),
        Some(Value::Object(map)) => Ok(Value::Object(map.clone())),
        Some(Value::Null) => Err("TypeError: 'NoneType' object is not iterable".to_string()),
        Some(value) => Err(format!(
            "TypeError: '{}' object is not iterable",
            type_name(value)
        )),
    }
}

fn copied_depots(value: Option<&Value>) -> Result<Vec<Value>, String> {
    match value {
        None => Ok(Vec::new()),
        Some(Value::Array(items)) => {
            let mut out = Vec::with_capacity(items.len());
            for item in items {
                let Some(map) = item.as_object() else {
                    return Err("TypeError: cannot convert dictionary update sequence element to a sequence".to_string());
                };
                out.push(Value::Object(map.clone()));
            }
            Ok(out)
        }
        Some(value) => Err(format!(
            "TypeError: '{}' object is not iterable",
            type_name(value)
        )),
    }
}

fn append_attrs(attrs: &Map<String, Value>) -> Result<(PathBuf, Option<String>), String> {
    let target = path_buf();
    let field = |name: &str, default: Value| attrs.get(name).cloned().unwrap_or(default);
    let mut record = Map::new();
    record.insert("version".to_string(), Value::from(VERSION));
    record.insert("appid".to_string(), field("appid", Value::from(0)));
    record.insert(
        "name".to_string(),
        field("name", Value::String(String::new())),
    );
    record.insert(
        "dest".to_string(),
        field("dest", Value::String(String::new())),
    );
    record.insert(
        "branch".to_string(),
        field("branch", Value::String(String::new())),
    );
    record.insert(
        "fetched_at".to_string(),
        field("fetched_at", Value::String(String::new())),
    );
    record.insert(
        "tool_version".to_string(),
        field("tool_version", Value::String(String::new())),
    );
    record.insert(
        "size_on_disk".to_string(),
        field("size_on_disk", Value::from(0)),
    );
    record.insert(
        "transferred".to_string(),
        field("transferred", Value::from(0)),
    );
    record.insert(
        "key_origins".to_string(),
        copied_object(attrs.get("key_origins"))?,
    );
    record.insert(
        "depots".to_string(),
        Value::Array(copied_depots(attrs.get("depots"))?),
    );
    record.insert("buildid".to_string(), field("buildid", Value::from(0)));
    record.insert(
        "build_source".to_string(),
        field("build_source", Value::String("none".to_string())),
    );
    record.insert("fix".to_string(), copied_object(attrs.get("fix"))?);
    record.insert("status".to_string(), copied_object(attrs.get("status"))?);
    let mut line = py_json(&Value::Object(record));
    if cfg!(windows) {
        line.push_str("\r\n");
    } else {
        line.push('\n');
    }
    let result = (|| -> std::io::Result<()> {
        if let Some(parent) = target.parent()
            && !parent.as_os_str().is_empty()
        {
            fs::create_dir_all(parent)?;
            #[cfg(unix)]
            {
                use std::os::unix::fs::PermissionsExt;
                fs::set_permissions(parent, fs::Permissions::from_mode(0o700))?;
            }
        }
        let mut handle = fs::OpenOptions::new()
            .create(true)
            .append(true)
            .open(&target)?;
        handle.write_all(line.as_bytes())?;
        handle.flush()?;
        handle.sync_all()?;
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            fs::set_permissions(&target, fs::Permissions::from_mode(0o600))?;
        }
        Ok(())
    })();
    match result {
        Ok(()) => Ok((target, None)),
        Err(_) => {
            let warning = format!(
                "could not append to the build history at {}",
                target.display()
            );
            Ok((target, Some(warning)))
        }
    }
}

/// Port of `append` (`library.py:170`).
pub fn append(entry: Value) -> Result<PathBuf, String> {
    Ok(append_checked(entry)?.0)
}

pub fn append_checked(entry: Value) -> Result<(PathBuf, Option<String>), String> {
    let attrs = entry_attrs(&entry)
        .ok_or_else(|| "AttributeError: object has no attribute 'to_dict'".to_string())?;
    append_attrs(attrs)
}

fn split_lines(text: &str) -> Vec<&str> {
    let mut out = Vec::new();
    let mut start = 0;
    let mut iter = text.char_indices().peekable();
    while let Some((index, ch)) = iter.next() {
        let is_break = matches!(
            ch,
            '\n' | '\r'
                | '\u{0b}'
                | '\u{0c}'
                | '\u{1c}'
                | '\u{1d}'
                | '\u{1e}'
                | '\u{85}'
                | '\u{2028}'
                | '\u{2029}'
        );
        if is_break {
            out.push(&text[start..index]);
            if ch == '\r' && matches!(iter.peek(), Some((_, '\n'))) {
                iter.next();
            }
            start = iter.peek().map(|(index, _)| *index).unwrap_or(text.len());
        }
    }
    if start < text.len() {
        out.push(&text[start..]);
    }
    out
}

fn unicode_error(error: std::string::FromUtf8Error) -> String {
    let valid = error.utf8_error().valid_up_to();
    let byte = error.as_bytes().get(valid).copied().unwrap_or(0);
    format!(
        "UnicodeDecodeError: 'utf-8' codec can't decode byte 0x{byte:02x} in position {valid}: invalid start byte"
    )
}

fn read_entries() -> Result<Vec<Entry>, String> {
    let target = path_buf();
    let bytes = match fs::read(&target) {
        Ok(bytes) => bytes,
        Err(_) => return Ok(Vec::new()),
    };
    let text = match String::from_utf8(bytes) {
        Ok(text) => text,
        Err(error) => return Err(unicode_error(error)),
    };
    let mut out = Vec::new();
    for raw_line in split_lines(&text) {
        let line = raw_line.trim();
        if line.is_empty() {
            continue;
        }
        let parsed: Value = match serde_json::from_str(line) {
            Ok(value) => value,
            Err(_) => continue,
        };
        let Value::Object(map) = parsed else {
            continue;
        };
        out.push(entry_from_dict(&map)?);
    }
    Ok(out)
}

/// Port of `read_all` (`library.py:204`).
pub fn read_all() -> Result<Vec<Value>, String> {
    Ok(read_entries()?
        .into_iter()
        .map(|entry| entry.to_marker())
        .collect())
}

/// Port of `latest` (`library.py:229`).
pub fn latest() -> Result<Value, String> {
    let entries = read_entries()?;
    let mut seen: Vec<(i64, Entry)> = Vec::new();
    for entry in entries {
        let appid = entry.appid;
        if appid == 0 {
            continue;
        }
        if let Some(pair) = seen.iter_mut().find(|(known, _)| *known == appid) {
            pair.1 = entry;
        } else {
            seen.push((appid, entry));
        }
    }
    let pairs: Vec<Value> = seen
        .into_iter()
        .map(|(appid, entry)| Value::Array(vec![Value::from(appid), entry.to_marker()]))
        .collect();
    let mut result = Map::new();
    result.insert("$dict".to_string(), Value::Array(pairs));
    Ok(Value::Object(result))
}

/// Port of `history` (`library.py:238`).
pub fn history(appid: i64) -> Result<Vec<Value>, String> {
    Ok(read_entries()?
        .into_iter()
        .filter(|entry| entry.appid == appid)
        .map(|entry| entry.to_marker())
        .collect())
}

fn civil_from_days(z: i64) -> (i64, u32, u32) {
    let z = z + 719468;
    let era = if z >= 0 { z } else { z - 146096 } / 146097;
    let doe = z - era * 146097;
    let yoe = (doe - doe / 1460 + doe / 36524 - doe / 146096) / 365;
    let y = yoe + era * 400;
    let doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
    let mp = (5 * doy + 2) / 153;
    let day = doy - (153 * mp + 2) / 5 + 1;
    let month = if mp < 10 { mp + 3 } else { mp - 9 };
    (if month <= 2 { y + 1 } else { y }, month as u32, day as u32)
}

fn now_iso() -> String {
    let now = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap_or_default();
    let seconds = now.as_secs() as i64;
    let micros = now.subsec_micros();
    let days = seconds.div_euclid(86400);
    let rem = seconds.rem_euclid(86400);
    let (year, month, day) = civil_from_days(days);
    let hour = rem / 3600;
    let minute = (rem % 3600) / 60;
    let second = rem % 60;
    let fraction = if micros == 0 {
        String::new()
    } else {
        format!(".{micros:06}")
    };
    format!("{year:04}-{month:02}-{day:02}T{hour:02}:{minute:02}:{second:02}{fraction}+00:00")
}

fn latest_entry(appid: i64) -> Result<Option<Entry>, String> {
    if appid == 0 {
        return Ok(None);
    }
    let entries = read_entries()?;
    Ok(entries.into_iter().rev().find(|entry| entry.appid == appid))
}

/// Port of `note_fix` (`library.py:243`).
/// `fix_id`, `state`, `detail` and `applied_at` default to `""` in the source.
pub fn note_fix(
    appid: i64,
    fix_id: String,
    state: String,
    detail: String,
    applied_at: String,
) -> Result<PathBuf, String> {
    Ok(note_fix_checked(appid, fix_id, state, detail, applied_at)?.0)
}

pub fn note_fix_checked(
    appid: i64,
    fix_id: String,
    state: String,
    detail: String,
    applied_at: String,
) -> Result<(PathBuf, Option<String>), String> {
    let Some(known) = latest_entry(appid)? else {
        return Ok((path_buf(), None));
    };
    let mut merged = known;
    let mut fix = Map::new();
    fix.insert("fix_id".to_string(), Value::String(fix_id));
    fix.insert("state".to_string(), Value::String(state));
    fix.insert("detail".to_string(), Value::String(detail));
    fix.insert(
        "applied_at".to_string(),
        Value::String(if applied_at.is_empty() {
            now_iso()
        } else {
            applied_at
        }),
    );
    merged.fix = fix;
    append_attrs(&merged.to_attrs())
}

/// Port of `note_status` (`library.py:271`).
/// `exists` defaults to `None`; `state`, `note` and `at` default to `""` in the source.
pub fn note_status(
    appid: i64,
    exists: Option<bool>,
    state: String,
    note: String,
    at: String,
) -> Result<PathBuf, String> {
    Ok(note_status_checked(appid, exists, state, note, at)?.0)
}

pub fn note_status_checked(
    appid: i64,
    exists: Option<bool>,
    state: String,
    note: String,
    at: String,
) -> Result<(PathBuf, Option<String>), String> {
    let Some(known) = latest_entry(appid)? else {
        return Ok((path_buf(), None));
    };
    let mut merged = known;
    let mut status = Map::new();
    status.insert(
        "exists".to_string(),
        match exists {
            Some(value) => Value::Bool(value),
            None => Value::Null,
        },
    );
    status.insert("state".to_string(), Value::String(state));
    status.insert("note".to_string(), Value::String(note));
    status.insert(
        "at".to_string(),
        Value::String(if at.is_empty() { now_iso() } else { at }),
    );
    merged.status = status;
    append_attrs(&merged.to_attrs())
}
