//! The Rust port of `fixrecord.py`: the record of what a fix wrote into a game folder,
//! and whether those files are still in place.

#![forbid(unsafe_code)]

use serde_json::{Map, Value};
use sha2::{Digest, Sha256};
use std::fs;
use std::path::PathBuf;
use unicode_normalization::UnicodeNormalization;

const RECORD_DIR: &str = ".zaku-fixes";
const RECORD_VERSION: i64 = 2;
const STATE_APPLIED: &str = "applied";
const STATE_DRIFTED: &str = "drifted";
const STATE_GONE: &str = "gone";
const STATE_PARTLY_GONE: &str = "partly-gone";
const OUTSIDE_A: &str = "This tool writes only inside the game directory it was given, ";
const OUTSIDE_B: &str = "so it will not write there.";

fn type_name(value: &Value) -> String {
    let name = match value {
        Value::Null => "NoneType",
        Value::Bool(_) => "bool",
        Value::Number(number) if number.is_i64() || number.is_u64() => "int",
        Value::Number(_) => "float",
        Value::String(_) => "str",
        Value::Array(_) => "list",
        Value::Object(map) if map.contains_key("$path") => "pathlib.Path",
        Value::Object(map) if map.contains_key("$bytes") => "bytes",
        Value::Object(map) if map.contains_key("$tuple") => "tuple",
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
        // A drive-relative path stays drive-relative: `C:foo`, not `C:.\foo`.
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
    if target == base {
        return true;
    }
    target.starts_with(&base)
        && (base.ends_with('\\') || target.as_bytes().get(base.len()) == Some(&b'\\'))
}

fn how_outside(root: &str, candidate: &str) -> String {
    let target = py_path(&resolve(&join(root, candidate)));
    let cand = py_path(candidate);
    format!("{cand} is not inside {root}, and resolves to {target}. {OUTSIDE_A}{OUTSIDE_B}")
}

/// `safepath.require`: the path under `root`, or `safepath.Outside` with the original text.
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

fn fs_kind(path: &str, dir: bool) -> bool {
    fs::metadata(path)
        .map(|meta| meta.is_dir() == dir)
        .unwrap_or(false)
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

fn truthy(value: &Value) -> bool {
    !matches!(value, Value::Null | Value::Bool(false))
        && value.as_str() != Some("")
        && value.as_array().is_none_or(|items| !items.is_empty())
        && value.as_object().is_none_or(|map| !map.is_empty())
        && value.as_f64() != Some(0.0)
}

fn as_int(value: &Value) -> i64 {
    match value {
        Value::Bool(flag) => *flag as i64,
        Value::Number(number) => number
            .as_i64()
            .or_else(|| number.as_u64().map(|value| value as i64))
            .unwrap_or_else(|| {
                let float = number.as_f64().unwrap_or(0.0);
                if float.is_finite() {
                    float.trunc() as i64
                } else {
                    0
                }
            }),
        Value::String(text) => py_int(text).unwrap_or(0),
        _ => 0,
    }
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
        Value::Bool(true) => "True".to_string(),
        Value::Bool(false) => "False".to_string(),
        Value::Number(number) => match (number.as_i64(), number.as_u64()) {
            (Some(value), _) => value.to_string(),
            (_, Some(value)) => value.to_string(),
            _ => py_float_str(number.as_f64().unwrap_or(0.0)),
        },
        Value::String(text) => text.clone(),
        Value::Array(items) => {
            let parts: Vec<String> = items.iter().map(&shown).collect();
            format!("[{}]", parts.join(", "))
        }
        Value::Object(map) => {
            let parts: Vec<String> = map
                .iter()
                .map(|(key, item)| format!("'{key}': {}", shown(item)))
                .collect();
            format!("{{{}}}", parts.join(", "))
        }
    }
}

fn str_or_empty(value: Option<&Value>) -> String {
    match value {
        Some(item) if truthy(item) => python_str(item),
        _ => String::new(),
    }
}

fn obj(class: &str, pairs: Vec<(&str, Value)>) -> Value {
    let mut attrs = Map::new();
    for (key, value) in pairs {
        attrs.insert(key.to_string(), value);
    }
    object_value(class, attrs)
}

fn object_value(class: &str, attrs: Map<String, Value>) -> Value {
    let mut map = Map::new();
    map.insert("$object".to_string(), Value::String(class.to_string()));
    map.insert("attrs".to_string(), Value::Object(attrs));
    Value::Object(map)
}

fn unmark(value: Value) -> Value {
    match value {
        Value::Array(items) => Value::Array(items.into_iter().map(unmark).collect()),
        Value::Object(map) => {
            if map.len() == 1
                && let Some(Value::Object(inner)) = map.get("$object")
            {
                return unmark(Value::Object(inner.clone()));
            }
            Value::Object(map.into_iter().map(|(k, v)| (k, unmark(v))).collect())
        }
        other => other,
    }
}

fn marker_attrs<'a>(value: &'a Value, class: &str) -> Option<&'a Map<String, Value>> {
    let map = value.as_object()?;
    if map.get("$object").and_then(Value::as_str) != Some(class) {
        return None;
    }
    match map.get("attrs") {
        Some(Value::Object(attrs)) => Some(attrs),
        _ => None,
    }
}

fn missing_attr(value: &Value, class: &str, attr: &str) -> String {
    let kind = match value.as_object() {
        Some(map)
            if map.get("$object").and_then(Value::as_str) == Some(class)
                && !matches!(map.get("attrs"), Some(Value::Object(_))) =>
        {
            "dict".to_string()
        }
        _ => type_name(value),
    };
    format!("AttributeError: '{kind}' object has no attribute '{attr}'")
}

/// Port of `safe_key` (`fixrecord.py:89`).
pub fn safe_key(fix_id: String) -> Result<String, String> {
    let replaced: String = fix_id
        .trim()
        .chars()
        .map(|ch| {
            if ch.is_ascii_alphanumeric() || matches!(ch, '.' | '_' | '-') {
                ch
            } else {
                '_'
            }
        })
        .collect();
    let normalized: String = replaced.nfc().collect();
    let cleaned = normalized.trim_matches(|ch| ch == '.' || ch == '_');
    if !cleaned.is_empty() {
        return Ok(cleaned.to_string());
    }
    let mut digest = Sha256::new();
    digest.update(fix_id.as_bytes());
    let hex = format!("{:x}", digest.finalize());
    Ok(format!("fix-{}", &hex[..16]))
}

/// Port of `dir_for` (`fixrecord.py:166`).
pub fn dir_for(game_dir: Value) -> Result<PathBuf, String> {
    let root = path_text(&game_dir)?;
    Ok(PathBuf::from(require(
        &root,
        RECORD_DIR,
        "the fix record directory",
    )?))
}

/// Port of `path_for` (`fixrecord.py:176`).
pub fn path_for(game_dir: Value, fix_id: String) -> Result<PathBuf, String> {
    let dir = dir_for(game_dir)?;
    let name = format!("{}.json", safe_key(fix_id)?);
    Ok(PathBuf::from(join(&dir.to_string_lossy(), &name)))
}

fn record_from(data: &Map<String, Value>) -> Value {
    let empty = Vec::new();
    let files_list = match data.get("files") {
        Some(Value::Array(items)) => items,
        _ => &empty,
    };
    let manifests_list = match data.get("manifests") {
        Some(Value::Array(items)) => items,
        _ => &empty,
    };
    let files: Vec<Value> = files_list
        .iter()
        .filter_map(|file| file.as_object())
        .map(|map| {
            let text = |key: &str| Value::String(str_or_empty(map.get(key)));
            obj(
                "Entry",
                vec![
                    ("relative_path", text("relative_path")),
                    ("action", text("action")),
                    ("hash_after", text("hash_after")),
                ],
            )
        })
        .collect();
    let manifests: Vec<Value> = manifests_list
        .iter()
        .map(as_int)
        .filter(|value| *value != 0)
        .map(Value::from)
        .collect();
    let text = |key: &str| Value::String(str_or_empty(data.get(key)));
    obj(
        "Record",
        vec![
            (
                "appid",
                Value::from(as_int(data.get("appid").unwrap_or(&Value::Null))),
            ),
            ("fix_id", text("fix_id")),
            ("title", text("title")),
            ("applied_at", text("applied_at")),
            ("source", text("source")),
            ("files", Value::Array(files)),
            ("manifests", Value::Array(manifests)),
        ],
    )
}

/// Port of `read` (`fixrecord.py:181`).
pub fn read(game_dir: Value, fix_id: String) -> Result<Option<Value>, String> {
    let path = path_for(game_dir, fix_id)?.to_string_lossy().to_string();
    if !fs_kind(&path, false) {
        return Ok(None);
    }
    let Ok(text) = fs::read_to_string(&path) else {
        return Ok(None);
    };
    let Ok(parsed) = serde_json::from_str::<Value>(&text) else {
        return Ok(None);
    };
    Ok(parsed.as_object().map(record_from))
}

pub fn list_all(game_dir: Value) -> Result<Vec<Value>, String> {
    let _ = path_text(&game_dir)?;
    let dir = match dir_for(game_dir) {
        Ok(dir) => dir.to_string_lossy().to_string(),
        Err(_) => return Ok(Vec::new()),
    };
    let Ok(entries) = fs::read_dir(&dir) else {
        return Ok(Vec::new());
    };
    let mut names: Vec<String> = entries
        .flatten()
        .filter_map(|entry| entry.file_name().into_string().ok())
        .filter(|name| name.to_lowercase().ends_with(".json"))
        .collect();
    names.sort_by_key(|name| name.to_lowercase());
    let mut rows: Vec<(String, Value)> = Vec::new();
    for name in names {
        let path = join(&dir, &name);
        let Ok(bytes) = fs::read(&path) else {
            continue;
        };
        let Ok(text) = String::from_utf8(bytes) else {
            continue;
        };
        let Ok(parsed) = serde_json::from_str::<Value>(&text) else {
            continue;
        };
        let Some(map) = parsed.as_object() else {
            continue;
        };
        if !map.get("fix_id").is_some_and(truthy) {
            continue;
        }
        let record = record_from(map);
        let stamp = marker_attrs(&record, "Record")
            .and_then(|attrs| attrs.get("applied_at"))
            .and_then(Value::as_str)
            .unwrap_or("")
            .to_string();
        rows.push((stamp, record));
    }
    rows.sort_by(|a, b| b.0.cmp(&a.0));
    Ok(rows.into_iter().map(|(_, record)| record).collect())
}

struct EntryData {
    relative_path: Value,
    action: Value,
    hash_after: Value,
}

struct RecordData {
    appid: Value,
    fix_id: Value,
    title: Value,
    applied_at: Value,
    source: Value,
    files: Option<Vec<Value>>,
    manifests: Option<Vec<Value>>,
}

fn parse_entry(value: &Value) -> Result<EntryData, String> {
    let Some(attrs) = marker_attrs(value, "Entry") else {
        return Err(missing_attr(value, "Entry", "relative_path"));
    };
    let get = |key: &str| {
        attrs
            .get(key)
            .cloned()
            .unwrap_or_else(|| Value::String(String::new()))
    };
    Ok(EntryData {
        relative_path: get("relative_path"),
        action: get("action"),
        hash_after: get("hash_after"),
    })
}

fn parse_record(value: &Value) -> Result<RecordData, String> {
    let Some(attrs) = marker_attrs(value, "Record") else {
        return Err(missing_attr(value, "Record", "files"));
    };
    let text = |key: &str| {
        attrs
            .get(key)
            .cloned()
            .unwrap_or_else(|| Value::String(String::new()))
    };
    let list = |key: &str| match attrs.get(key) {
        None => Ok(Some(Vec::new())),
        Some(Value::Null) => Ok(None),
        Some(Value::Array(items)) => Ok(Some(items.clone())),
        Some(other) => Err(format!(
            "TypeError: '{}' object is not iterable",
            type_name(other)
        )),
    };
    Ok(RecordData {
        appid: attrs.get("appid").cloned().unwrap_or(Value::from(0)),
        fix_id: text("fix_id"),
        title: text("title"),
        applied_at: text("applied_at"),
        source: text("source"),
        files: list("files")?,
        manifests: list("manifests")?,
    })
}

fn sha256_file(path: &str) -> Result<String, String> {
    let bytes = fs::read(path).map_err(|error| io_error(&error, path))?;
    let mut digest = Sha256::new();
    digest.update(&bytes);
    Ok(format!("sha256:{:x}", digest.finalize()))
}

fn unchanged(target: &str, expected: &Value) -> Result<bool, String> {
    let Value::String(expected) = expected else {
        return Err(format!(
            "AttributeError: '{}' object has no attribute 'strip'",
            type_name(expected)
        ));
    };
    let bare = expected
        .trim()
        .strip_prefix("sha256:")
        .unwrap_or(expected.trim())
        .trim()
        .to_lowercase();
    if bare.is_empty() {
        return Ok(true);
    }
    let actual = sha256_file(target)?;
    let actual = actual
        .strip_prefix("sha256:")
        .unwrap_or(&actual)
        .to_lowercase();
    Ok(actual == bare)
}

fn apply_state(root: &str, record: &RecordData) -> Result<Value, String> {
    let Some(entries) = &record.files else {
        return Err("TypeError: 'NoneType' object is not iterable".to_string());
    };
    let mut state = String::new();
    let mut present: i64 = 0;
    let mut drifted: i64 = 0;
    let mut missing: i64 = 0;
    for entry in entries {
        let parsed = parse_entry(entry)?;
        let relative = path_text(&parsed.relative_path)?;
        let target = match require(root, &relative, "") {
            Ok(target) => target,
            Err(_) => {
                missing += 1;
                continue;
            }
        };
        if !fs_kind(&target, false) {
            missing += 1;
            continue;
        }
        present += 1;
        if truthy(&parsed.hash_after) && !unchanged(&target, &parsed.hash_after)? {
            drifted += 1;
        }
    }
    let total = entries.len();
    state.push_str(if total > 0 && present == 0 {
        STATE_GONE
    } else if missing > 0 {
        STATE_PARTLY_GONE
    } else if drifted > 0 {
        STATE_DRIFTED
    } else {
        STATE_APPLIED
    });
    let mut applied_attrs = Map::new();
    applied_attrs.insert("record".to_string(), record_marker(record)?);
    applied_attrs.insert("state".to_string(), Value::String(state));
    applied_attrs.insert("present".to_string(), Value::from(present));
    applied_attrs.insert("drifted".to_string(), Value::from(drifted));
    applied_attrs.insert("missing".to_string(), Value::from(missing));
    Ok(object_value("Applied", applied_attrs))
}

fn record_marker(record: &RecordData) -> Result<Value, String> {
    let files: Vec<Value> = match &record.files {
        None => return Err("TypeError: 'NoneType' object is not iterable".to_string()),
        Some(entries) => entries
            .iter()
            .map(|entry| {
                let parsed = parse_entry(entry)?;
                Ok(obj(
                    "Entry",
                    vec![
                        ("relative_path", parsed.relative_path),
                        ("action", parsed.action),
                        ("hash_after", parsed.hash_after),
                    ],
                ))
            })
            .collect::<Result<Vec<Value>, String>>()?,
    };
    let manifests = match &record.manifests {
        None => Value::Null,
        Some(values) => Value::Array(values.clone()),
    };
    let mut attrs = Map::new();
    attrs.insert("appid".to_string(), record.appid.clone());
    attrs.insert("fix_id".to_string(), record.fix_id.clone());
    attrs.insert("title".to_string(), record.title.clone());
    attrs.insert("applied_at".to_string(), record.applied_at.clone());
    attrs.insert("source".to_string(), record.source.clone());
    attrs.insert("files".to_string(), Value::Array(files));
    attrs.insert("manifests".to_string(), manifests);
    Ok(object_value("Record", attrs))
}

/// Port of `state` (`fixrecord.py:306`).
pub fn state(game_dir: Value, record: Value) -> Result<Value, String> {
    let record = unmark(record);
    let root = path_text(&game_dir)?;
    let parsed = parse_record(&record)?;
    apply_state(&root, &parsed)
}

/// Port of `applied` (`fixrecord.py:357`).
pub fn applied(game_dir: Value) -> Result<Vec<Value>, String> {
    let root = path_text(&game_dir)?;
    let records = list_all(game_dir)?;
    let mut out = Vec::new();
    for record in records {
        let parsed = parse_record(&record)?;
        out.push(apply_state(&root, &parsed)?);
    }
    Ok(out)
}

/// Port of `describe_one` (`fixrecord.py:362`).
pub fn describe_one(item: Value) -> Result<String, String> {
    let item = unmark(item);
    let Some(attrs) = marker_attrs(&item, "Applied") else {
        return Err(missing_attr(&item, "Applied", "record"));
    };
    let record_value = attrs
        .get("record")
        .ok_or_else(|| "AttributeError: 'Applied' object has no attribute 'record'".to_string())?;
    let record = parse_record(record_value)?;
    let label = if truthy(&record.title) {
        python_str(&record.title)
    } else {
        match &record.fix_id {
            Value::String(text) => text.chars().take(8).collect::<String>(),
            other => {
                return Err(format!(
                    "TypeError: '{}' object is not subscriptable",
                    type_name(other)
                ));
            }
        }
    };
    let files_len = match &record.files {
        Some(entries) => entries.len(),
        None => return Err("TypeError: object of type 'NoneType' has no len()".to_string()),
    };
    let get = |key: &str, default: Value| attrs.get(key).cloned().unwrap_or(default);
    let state_value = get("state", Value::String(String::new()));
    let state = python_str(&state_value);
    let present = python_str(&get("present", Value::from(0)));
    let drifted = python_str(&get("drifted", Value::from(0)));
    let missing = python_str(&get("missing", Value::from(0)));
    let counts = format!("{present} of {files_len} file(s) present");
    let mut detail = if state_value.as_str() == Some(STATE_APPLIED) {
        "unchanged since it was applied".to_string()
    } else if state_value.as_str() == Some(STATE_DRIFTED) {
        format!(
            "{drifted} replaced since -- a game update, most likely. Re-applying the fix puts them back"
        )
    } else if state_value.as_str() == Some(STATE_GONE) {
        "the record is here but none of its files are -- this game looks uninstalled, and the record is left over from it".to_string()
    } else {
        format!("{missing} missing, {drifted} replaced -- the install is only partly there")
    };
    match &record.manifests {
        Some(values) if !values.is_empty() => {
            let mut unique: Vec<i64> = values.iter().map(as_int).collect();
            unique.sort();
            unique.dedup();
            let joined = unique
                .iter()
                .map(|value| value.to_string())
                .collect::<Vec<_>>()
                .join(", ");
            detail.push_str(&format!("; applied to manifest {joined}"));
        }
        _ => detail.push_str("; the build it was applied to was not recorded"),
    }
    Ok(format!("{label}  [{state}]  {counts}  {detail}"))
}

fn to_dict(record: &RecordData) -> Result<Value, String> {
    let Some(values) = &record.manifests else {
        return Err("TypeError: 'NoneType' object is not iterable".to_string());
    };
    let Some(entries) = &record.files else {
        return Err("TypeError: 'NoneType' object is not iterable".to_string());
    };
    let mut manifests: Vec<i64> = values.iter().map(as_int).collect();
    manifests.sort();
    manifests.dedup();
    let mut files = Vec::new();
    for entry in entries {
        let parsed = parse_entry(entry)?;
        let mut map = Map::new();
        map.insert("relative_path".to_string(), parsed.relative_path);
        map.insert("action".to_string(), parsed.action);
        map.insert("hash_after".to_string(), parsed.hash_after);
        files.push(Value::Object(map));
    }
    let mut out = Map::new();
    out.insert("version".to_string(), Value::from(RECORD_VERSION));
    out.insert("appid".to_string(), record.appid.clone());
    out.insert("fix_id".to_string(), record.fix_id.clone());
    out.insert("title".to_string(), record.title.clone());
    out.insert("applied_at".to_string(), record.applied_at.clone());
    out.insert("source".to_string(), record.source.clone());
    out.insert(
        "manifests".to_string(),
        Value::Array(manifests.into_iter().map(Value::from).collect()),
    );
    out.insert("files".to_string(), Value::Array(files));
    Ok(Value::Object(out))
}

/// Port of `write` (`fixrecord.py:390`).
pub fn write(game_dir: Value, record: Value) -> Result<PathBuf, String> {
    let record = unmark(record);
    let Some(attrs) = marker_attrs(&record, "Record") else {
        return Err(missing_attr(&record, "Record", "fix_id"));
    };
    let fix_id = match attrs.get("fix_id") {
        None | Some(Value::Null) => String::new(),
        Some(Value::String(text)) => text.clone(),
        Some(other) => {
            return Err(format!(
                "AttributeError: '{}' object has no attribute 'strip'",
                type_name(other)
            ));
        }
    };
    let root = path_text(&game_dir)?;
    let path = path_for(Value::String(root.clone()), fix_id.clone())?;
    let made = require(&root, RECORD_DIR, "a directory")?;
    fs::create_dir_all(&made).map_err(|error| io_error(&error, &made))?;
    let parsed = parse_record(&record)?;
    let body = serde_json::to_string_pretty(&to_dict(&parsed)?)
        .map_err(|error| format!("TypeError: {error}"))?;
    let rel = format!("{RECORD_DIR}\\{}.json", safe_key(fix_id)?);
    let written = require(&root, &rel, "a generated file")?;
    if let Some(parent) = PathBuf::from(&written).parent() {
        fs::create_dir_all(parent).map_err(|error| io_error(&error, &written))?;
    }
    let text = format!("{body}\n").replace('\n', "\r\n");
    fs::write(&written, text.as_bytes()).map_err(|error| io_error(&error, &written))?;
    let _ = path;
    Ok(PathBuf::from(written))
}
