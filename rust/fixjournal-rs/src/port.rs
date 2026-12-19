//! The Rust port of `fixjournal.py`: the journal of what a fix wrote into a game
//! folder, its verification state, and detection of another patcher's files.

#![forbid(unsafe_code)]

use serde_json::{Map, Value};
use sha2::{Digest, Sha256};
use std::fs;
use std::path::PathBuf;
use unicode_normalization::UnicodeNormalization;

const JOURNAL_NAME: &str = ".zaku-fix.json";
const TOOL_NAME: &str = "zaku";
const JOURNAL_VERSION: i64 = 2;
const STATE_ABSENT: &str = "absent";
const STATE_VERIFIED: &str = "verified";
const STATE_MODIFIED: &str = "modified";
const STATE_FOREIGN: &str = "foreign";
const LEGACY: &str = "steam_settings\\.zaku-journal.json";
const KNOWN_BACKUP_SUFFIXES: [&str; 2] = [".steamstub.bak", ".zaku.bak"];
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
    target == base
        || (target.starts_with(&base)
            && (base.ends_with('\\') || target.as_bytes().get(base.len()) == Some(&b'\\')))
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

fn py_repr_escape(text: &str) -> String {
    text.replace('\\', "\\\\")
        .replace('\'', "\\'")
        .replace('\n', "\\n")
        .replace('\r', "\\r")
        .replace('\t', "\\t")
}

fn py_os_error(error: &std::io::Error, path: &str) -> String {
    let (errno, text) = match error.raw_os_error() {
        Some(2) | Some(3) => (2, "No such file or directory"),
        Some(5) | Some(32) => (13, "Permission denied"),
        Some(183) => (17, "File exists"),
        Some(267) => (20, "Not a directory"),
        Some(123) => (36, "File name too long"),
        _ => (5, "Input/output error"),
    };
    format!("[Errno {errno}] {text}: '{}'", py_repr_escape(path))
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
        Some(Value::Object(map)) => Ok(map.keys().map(|key| Value::String(key.clone())).collect()),
        Some(Value::String(text)) => Ok(text
            .chars()
            .map(|ch| Value::String(ch.to_string()))
            .collect()),
        Some(Value::Number(number)) if number.as_f64() == Some(0.0) => Ok(Vec::new()),
        Some(other) => Err(format!(
            "TypeError: '{}' object is not iterable",
            type_name(other)
        )),
    }
}

fn sort_strings(values: &mut [Value]) -> Result<(), String> {
    for value in values.iter() {
        if !value.is_string() {
            return Err(format!(
                "TypeError: '<' not supported between instances of '{}' and 'str'",
                type_name(value)
            ));
        }
    }
    values.sort_by(|a, b| a.as_str().cmp(&b.as_str()));
    Ok(())
}

fn py_json_string(text: &str, out: &mut String) {
    out.push('"');
    for ch in text.chars() {
        py_json_char(ch, out);
    }
    out.push('"');
}

fn py_json_char(ch: char, out: &mut String) {
    match ch {
        '"' => out.push_str("\\\""),
        '\\' => out.push_str("\\\\"),
        '\x08' => out.push_str("\\b"),
        '\x0c' => out.push_str("\\f"),
        '\n' => out.push_str("\\n"),
        '\r' => out.push_str("\\r"),
        '\t' => out.push_str("\\t"),
        c if (c as u32) < 0x20 => out.push_str(&format!("\\u{:04x}", c as u32)),
        c if (c as u32) < 0x7f => out.push(c),
        c if (c as u32) <= 0xFFFF => out.push_str(&format!("\\u{:04x}", c as u32)),
        c => {
            let value = c as u32 - 0x10000;
            out.push_str(&format!(
                "\\u{:04x}\\u{:04x}",
                0xD800 + (value >> 10),
                0xDC00 + (value & 0x3FF)
            ));
        }
    }
}

fn json_key_str(value: &Value) -> String {
    match value {
        Value::String(text) => text.clone(),
        Value::Null => "null".to_string(),
        Value::Bool(true) => "true".to_string(),
        Value::Bool(false) => "false".to_string(),
        Value::Number(number) => match (number.as_i64(), number.as_u64()) {
            (Some(value), _) => value.to_string(),
            (_, Some(value)) => value.to_string(),
            _ => py_float_str(number.as_f64().unwrap_or(0.0)),
        },
        other => python_str(other),
    }
}

fn py_json_dumps(value: &Value, level: usize, out: &mut String) -> Result<(), String> {
    match value {
        Value::Null => out.push_str("null"),
        Value::Bool(flag) => out.push_str(if *flag { "true" } else { "false" }),
        Value::Number(number) => {
            if let Some(value) = number
                .as_i64()
                .or_else(|| number.as_u64().map(|v| v as i64))
            {
                out.push_str(&value.to_string());
            } else {
                out.push_str(&py_float_str(number.as_f64().unwrap_or(0.0)));
            }
        }
        Value::String(text) => py_json_string(text, out),
        Value::Array(items) => write_seq(items, level, out)?,
        Value::Object(map) => {
            if map.len() == 1
                && let Some((key, inner)) = map.iter().next()
            {
                match key.as_str() {
                    "$int" => {
                        out.push_str(inner.as_str().ok_or("TypeError: bad int marker")?);
                        return Ok(());
                    }
                    "$num" => {
                        let text = inner.as_str().unwrap_or("");
                        out.push_str(if text == "-0" { "-0.0" } else { text });
                        return Ok(());
                    }
                    "$tuple" => {
                        if let Some(items) = inner.as_array() {
                            write_seq(items, level, out)?;
                            return Ok(());
                        }
                    }
                    "$set" | "$bytes" | "$path" => {
                        let kind = if key == "$set" {
                            "set"
                        } else if key == "$bytes" {
                            "bytes"
                        } else {
                            "WindowsPath"
                        };
                        return Err(format!(
                            "TypeError: Object of type {kind} is not JSON serializable"
                        ));
                    }
                    "$utf16" | "$codepoints" => {
                        if let Some(items) = inner.as_array() {
                            out.push('"');
                            for item in items {
                                if key == "$utf16" {
                                    out.push_str(&format!("\\u{:04x}", item.as_u64().unwrap_or(0)));
                                } else if let Some(ch) =
                                    item.as_u64().and_then(|p| char::from_u32(p as u32))
                                {
                                    py_json_char(ch, out);
                                }
                            }
                            out.push('"');
                            return Ok(());
                        }
                    }
                    "$dict" => {
                        if let Some(pairs) = inner.as_array() {
                            let mut items: Vec<(String, &Value)> = Vec::new();
                            for pair in pairs {
                                let pair = pair.as_array().ok_or("TypeError: bad dict marker")?;
                                if pair.len() != 2 {
                                    return Err("ValueError: bad dict marker".into());
                                }
                                items.push((json_key_str(&pair[0]), &pair[1]));
                            }
                            items.sort_by(|a, b| a.0.cmp(&b.0));
                            return write_pairs(&items, level, out);
                        }
                    }
                    _ => {}
                }
            }
            let mut keys: Vec<&String> = map.keys().collect();
            keys.sort();
            let items: Vec<(String, &Value)> =
                keys.into_iter().map(|k| (k.clone(), &map[k])).collect();
            write_pairs(&items, level, out)?;
        }
    }
    Ok(())
}

fn write_pairs(items: &[(String, &Value)], level: usize, out: &mut String) -> Result<(), String> {
    if items.is_empty() {
        out.push_str("{}");
        return Ok(());
    }
    out.push_str("{\n");
    for (index, (key, item)) in items.iter().enumerate() {
        if index > 0 {
            out.push_str(",\n");
        }
        out.push_str(&"  ".repeat(level + 1));
        py_json_string(key, out);
        out.push_str(": ");
        py_json_dumps(item, level + 1, out)?;
    }
    out.push('\n');
    out.push_str(&"  ".repeat(level));
    out.push('}');
    Ok(())
}

fn write_seq(items: &[Value], level: usize, out: &mut String) -> Result<(), String> {
    if items.is_empty() {
        out.push_str("[]");
        return Ok(());
    }
    out.push_str("[\n");
    for (index, item) in items.iter().enumerate() {
        if index > 0 {
            out.push_str(",\n");
        }
        out.push_str(&"  ".repeat(level + 1));
        py_json_dumps(item, level + 1, out)?;
    }
    out.push('\n');
    out.push_str(&"  ".repeat(level));
    out.push(']');
    Ok(())
}

fn hash_file_path(path: &str) -> Result<String, String> {
    let data = fs::read(path).map_err(|error| io_error(&error, path))?;
    Ok(format!("sha256:{:x}", Sha256::digest(&data)))
}

/// Port of `tool_version` (`fixjournal.py:35`).
///
/// `fixjournal.tool_version()` reads `zakuro_cli.VERSION`, which is 0.1.0 in this tree.
pub fn tool_version() -> Result<String, String> {
    Ok("0.1.0".to_string()) // recorded-literal: zakuro_cli.VERSION is 0.1.0 in this tree
}

/// Port of `hash_file` (`fixjournal.py:84`).
pub fn hash_file(path: Value) -> Result<String, String> {
    let text = py_path(&path_text(&path)?);
    hash_file_path(&text)
}

fn path_for_text(root: &str) -> String {
    join(root, JOURNAL_NAME)
}

fn read_map(root: &str) -> Result<Map<String, Value>, String> {
    for candidate in [path_for_text(root), join(root, LEGACY)] {
        if let Ok(text) = fs::read_to_string(&candidate)
            && let Ok(Value::Object(map)) = serde_json::from_str::<Value>(&text)
        {
            return Ok(map);
        }
    }
    Ok(Map::new())
}

fn seal(root: &str, data: &mut Map<String, Value>) -> Result<(), String> {
    let mut wanted = iter_values(data.get("created"))?;
    for name in iter_values(data.get("replaced"))? {
        if name.is_string() && !wanted.contains(&name) {
            wanted.push(name);
        }
    }
    for entry in iter_values(data.get("backups"))? {
        if let Value::Object(map) = entry
            && let Some(Value::String(backup)) = map.get("backup")
        {
            let value = Value::String(backup.clone());
            if !wanted.contains(&value) {
                wanted.push(value);
            }
        }
    }
    let mut hashes: Map<String, Value> = match data.get("hashes") {
        Some(value) if truthy(value) => match value {
            Value::Object(map) => map.clone(),
            other => {
                return Err(format!(
                    "TypeError: '{}' object is not iterable",
                    type_name(other)
                ));
            }
        },
        _ => Map::new(),
    };
    for rel in wanted {
        let Value::String(rel) = rel else { continue };
        if hashes.contains_key(&rel) {
            continue;
        }
        let Ok(target) = require(
            root,
            &rel.replace('/', "\\"),
            &format!("a journal hash for {rel}"),
        ) else {
            continue;
        };
        if let Ok(hash) = hash_file_path(&target) {
            hashes.insert(rel, Value::String(hash));
        }
    }
    let sorted: Map<String, Value> = hashes
        .into_iter()
        .collect::<std::collections::BTreeMap<_, _>>()
        .into_iter()
        .collect();
    data.insert("hashes".to_string(), Value::Object(sorted));
    Ok(())
}

/// Port of `state` (`fixjournal.py:143`).
pub fn state(game_dir: Value) -> Result<Value, String> {
    let root = path_text(&game_dir)?;
    let data = read_map(&root)?;
    let modified = |msg: String| Ok(tuple2(STATE_MODIFIED, msg));
    let verified = |msg: String| Ok(tuple2(STATE_VERIFIED, msg));
    if data.is_empty() {
        return Ok(tuple2(STATE_ABSENT, String::new()));
    }
    if let Some(writer) = data.get("tool")
        && !writer.is_null()
        && writer.as_str() != Some(TOOL_NAME)
    {
        return Ok(tuple2(
            STATE_FOREIGN,
            format!("journal written by {}", python_str(writer)),
        ));
    }
    let version = data
        .get("tool_version")
        .cloned()
        .unwrap_or_else(|| Value::from(1));
    for rel in iter_values(data.get("created"))? {
        let Value::String(rel) = rel else { continue };
        if require(
            &root,
            &rel.replace('/', "\\"),
            &format!("a journal entry {rel}"),
        )
        .is_err()
        {
            return modified(format!("the journal names a path outside the game: {rel}"));
        }
    }
    let recorded = data
        .get("hashes")
        .filter(|v| truthy(v))
        .cloned()
        .unwrap_or_default();
    if !truthy(&recorded) {
        return verified(format!(
            "written by this tool (v{}, no hashes recorded)",
            python_str(&version)
        ));
    }
    let Value::Object(recorded) = recorded else {
        return Err(format!(
            "AttributeError: '{}' object has no attribute 'items'",
            type_name(&recorded)
        ));
    };
    let mut keys: Vec<String> = recorded.keys().cloned().collect();
    keys.sort();
    for rel in keys {
        let expected = recorded.get(&rel).cloned().unwrap_or(Value::Null);
        let Ok(target) = require(
            &root,
            &rel.replace('/', "\\"),
            &format!("the journal hash for {rel}"),
        ) else {
            return modified(format!("{rel} is recorded as pointing out of the game"));
        };
        if fs::metadata(&target).is_err() {
            return modified(format!("a file it patched is gone: {rel}"));
        }
        let actual = match hash_file_path(&target) {
            Ok(hash) => hash,
            Err(_) => {
                let message = fs::File::open(&target)
                    .err()
                    .map(|e| py_os_error(&e, &target))
                    .unwrap_or_else(|| "Input/output error".to_string());
                return modified(format!("{rel} could not be read: {message}"));
            }
        };
        if expected.as_str() != Some(actual.as_str()) {
            return modified(format!("{rel} changed since it was patched"));
        }
    }
    verified(format!(
        "v{}, all {} hashed file(s) match",
        python_str(&version),
        recorded.len()
    ))
}

fn seq_len_error(index: usize, len: usize) -> String {
    format!(
        "ValueError: dictionary update sequence element #{index} has length {len}; 2 is required"
    )
}

fn dict_from_value(value: &Value) -> Result<Map<String, Value>, String> {
    match value {
        Value::Object(map) => Ok(map.clone()),
        Value::Array(items) => {
            let mut out = Map::new();
            for (index, item) in items.iter().enumerate() {
                let (key, val) = match item {
                    Value::Array(pair) if pair.len() == 2 => (pair[0].clone(), pair[1].clone()),
                    Value::Array(pair) => return Err(seq_len_error(index, pair.len())),
                    Value::String(text) => {
                        let chars: Vec<char> = text.chars().collect();
                        if chars.len() != 2 {
                            return Err(seq_len_error(index, chars.len()));
                        }
                        (
                            Value::String(chars[0].to_string()),
                            Value::String(chars[1].to_string()),
                        )
                    }
                    _ => {
                        return Err(format!(
                            "TypeError: cannot convert dictionary update sequence element #{index} to a sequence"
                        ));
                    }
                };
                out.insert(json_key_str(&key), val);
            }
            Ok(out)
        }
        Value::String(text) if text.is_empty() => Ok(Map::new()),
        Value::String(_) => Err(
            "ValueError: dictionary update sequence element #0 has length 1; 2 is required"
                .to_string(),
        ),
        other => Err(format!(
            "TypeError: '{}' object is not iterable",
            type_name(other)
        )),
    }
}

fn tuple_value(items: Vec<Value>) -> Value {
    Value::Object(Map::from_iter([(
        "$tuple".to_string(),
        Value::Array(items),
    )]))
}

fn tuple2(first: &str, second: String) -> Value {
    tuple_value(vec![
        Value::String(first.to_string()),
        Value::String(second),
    ])
}

/// Port of `path_for` (`fixjournal.py:207`).
pub fn path_for(game_dir: Value) -> Result<PathBuf, String> {
    let root = path_text(&game_dir)?;
    Ok(PathBuf::from(path_for_text(&root)))
}

/// Port of `read` (`fixjournal.py:212`).
pub fn read(game_dir: Value) -> Result<Value, String> {
    let root = path_text(&game_dir)?;
    Ok(Value::Object(read_map(&root)?))
}

/// Port of `write` (`fixjournal.py:226`).
pub fn write(game_dir: Value, data: Value) -> Result<PathBuf, String> {
    let root = path_text(&game_dir)?;
    let out = path_for_text(&root);
    let mut payload = dict_from_value(&data)?;
    seal(&root, &mut payload)?;
    payload
        .entry("tool".to_string())
        .or_insert_with(|| Value::String(TOOL_NAME.to_string()));
    payload
        .entry("tool_version".to_string())
        .or_insert_with(|| Value::from(JOURNAL_VERSION));
    let mut body = String::new();
    py_json_dumps(&Value::Object(payload), 0, &mut body)?;
    let written = require(&root, &out, "a generated file")?;
    if let Some(parent) = PathBuf::from(&written)
        .parent()
        .filter(|p| !p.as_os_str().is_empty())
    {
        fs::create_dir_all(parent).map_err(|error| io_error(&error, &written))?;
    }
    let text = format!("{body}\n").replace('\n', "\r\n");
    fs::write(&written, text.as_bytes()).map_err(|error| io_error(&error, &written))?;
    Ok(PathBuf::from(out))
}

/// Port of `note_replacement` (`fixjournal.py:283`).
fn backup_pairs(
    data: &Map<String, Value>,
    truthy_name: bool,
) -> Result<Vec<(String, Value)>, String> {
    let mut pairs: Vec<(String, Value)> = Vec::new();
    for entry in iter_values(data.get("backups"))? {
        if let Value::Object(map) = entry
            && let Some(key) = map.get("name")
            && (!truthy_name || truthy(key))
        {
            let value = map.get("backup").ok_or("KeyError: 'backup'")?;
            let key_text = match key {
                Value::String(text) => text.clone(),
                other => python_str(other),
            };
            if let Some(existing) = pairs.iter_mut().find(|(k, _)| *k == key_text) {
                existing.1 = value.clone();
            } else {
                pairs.push((key_text, value.clone()));
            }
        }
    }
    Ok(pairs)
}

pub fn note_replacement(game_dir: Value, name: String, backup: String) -> Result<Value, String> {
    let root = path_text(&game_dir)?;
    let mut data = read_map(&root)?;
    let mut replaced = iter_values(data.get("replaced"))?;
    let name_value = Value::String(name.clone());
    if !replaced.contains(&name_value) {
        replaced.push(name_value);
    }
    sort_strings(&mut replaced)?;
    data.insert("replaced".to_string(), Value::Array(replaced));
    let mut pairs = backup_pairs(&data, false)?;
    if let Some(existing) = pairs.iter_mut().find(|(k, _)| *k == name) {
        existing.1 = Value::String(backup);
    } else {
        pairs.push((name, Value::String(backup)));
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
    let returned = Value::Object(data.clone());
    write(Value::String(root), Value::Object(data))?;
    Ok(returned)
}

/// Port of `replacements` (`fixjournal.py:305`).
pub fn replacements(game_dir: Value) -> Result<Vec<Value>, String> {
    let root = path_text(&game_dir)?;
    let data = read_map(&root)?;
    let paired = backup_pairs(&data, true)?;
    let mut names = iter_values(data.get("replaced"))?;
    sort_strings(&mut names)?;
    let mut out = Vec::new();
    for name in names {
        let Value::String(name) = name else { continue };
        if let Some((_, value)) = paired.iter().find(|(k, _)| *k == name) {
            out.push(pair_tuple(&name, value.clone()));
            continue;
        }
        let found = KNOWN_BACKUP_SUFFIXES
            .iter()
            .find(|suffix| fs_kind(&join(&root, &format!("{name}{suffix}")), false));
        let backup = match found {
            Some(suffix) => Value::String(format!("{name}{suffix}")),
            None => Value::Null,
        };
        out.push(pair_tuple(&name, backup));
    }
    Ok(out)
}

fn pair_tuple(name: &str, backup: Value) -> Value {
    tuple_value(vec![Value::String(name.to_string()), backup])
}

/// Port of `forget` (`fixjournal.py:330`).
pub fn forget(game_dir: Value) -> Result<bool, String> {
    let root = path_text(&game_dir)?;
    let mut removed = false;
    for candidate in [path_for_text(&root), join(&root, LEGACY)] {
        let target = match require(&root, &candidate, "a deletion") {
            Ok(target) => target,
            Err(error) if error.starts_with("safepath.Outside") => continue,
            Err(error) => return Err(error),
        };
        if fs_kind(&target, true) {
            fs::remove_dir_all(&target).map_err(|error| io_error(&error, &target))?;
            removed = true;
        } else if fs::metadata(&target).is_ok() {
            fs::remove_file(&target).map_err(|error| io_error(&error, &target))?;
            removed = true;
        }
    }
    Ok(removed)
}

/// Port of `join_and` (`fixjournal.py:346`).
pub fn join_and(mut items: Vec<String>) -> Result<String, String> {
    items.sort();
    items.dedup();
    if items.len() <= 1 {
        return Ok(items.concat());
    }
    let last = items.pop().unwrap_or_default();
    Ok(format!("{} and {last}", items.join(", ")))
}

fn path_name(text: &str) -> String {
    parts(&py_path(text)).2.last().cloned().unwrap_or_default()
}

fn path_parent(text: &str) -> String {
    let path = py_path(text);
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

fn casefold(text: &str) -> String {
    let mut out = String::new();
    for ch in text.chars() {
        match ch {
            'ß' | 'ẞ' => out.push_str("ss"),
            'ς' => out.push('σ'),
            'ſ' => out.push('s'),
            'İ' => out.push_str("i\u{307}"),
            'ﬀ' => out.push_str("ff"),
            'ﬁ' => out.push_str("fi"),
            'ﬂ' => out.push_str("fl"),
            'ﬃ' => out.push_str("ffi"),
            'ﬄ' => out.push_str("ffl"),
            'ﬅ' | 'ﬆ' => out.push_str("st"),
            _ => out.extend(ch.to_lowercase()),
        }
    }
    out
}

fn expanduser(text: &str) -> String {
    if text == "~" || text.starts_with("~/") || text.starts_with("~\\") {
        let home = std::env::var("USERPROFILE")
            .or_else(|_| std::env::var("HOME"))
            .unwrap_or_default();
        return join(
            &home,
            text.trim_start_matches('~').trim_start_matches(['/', '\\']),
        );
    }
    text.to_string()
}

fn zakuro_slug(name: &str) -> String {
    let cleaned: String = name
        .chars()
        .map(|ch| {
            let code = ch as u32;
            if matches!(ch, '<' | '>' | ':' | '"' | '/' | '\\' | '|' | '?' | '*') || code <= 0x1f {
                '_'
            } else {
                ch
            }
        })
        .collect();
    let normalized: String = cleaned
        .trim_matches(|ch| ch == '.' || ch == ' ')
        .nfc()
        .collect();
    if normalized.is_empty() {
        "game".to_string()
    } else {
        normalized
    }
}

fn zakuro_store_path(root: &str, tool_dir: Option<&str>) -> Option<String> {
    let override_dir = std::env::var("ZAKURO_MARKER_DIR")
        .ok()
        .filter(|text| !text.is_empty());
    let base = if let Some(override_dir) = override_dir {
        expanduser(&override_dir)
    } else {
        join(&expanduser(tool_dir?), "markers")
    };
    let slug = zakuro_slug(&path_name(root));
    let resolved = resolve(root);
    let folded = casefold(&resolved);
    let digest = Sha256::digest(folded.as_bytes());
    let hex = format!("{digest:x}");
    let short = &hex[..8];
    Some(join(&base, &format!("{slug}-{short}.json")))
}

fn walk_rglob(dir: &str, out: &mut Vec<String>) -> Result<(), ()> {
    let mut entries: Vec<(String, bool)> = Vec::new();
    for entry in fs::read_dir(dir).map_err(|_| ())? {
        let entry = entry.map_err(|_| ())?;
        let text = py_path(&entry.path().to_string_lossy());
        let is_dir = entry.file_type().map(|kind| kind.is_dir()).unwrap_or(false);
        entries.push((text, is_dir));
    }
    for (path, _) in &entries {
        out.push(path.clone());
    }
    for (path, is_dir) in &entries {
        if *is_dir {
            walk_rglob(path, out)?;
        }
    }
    Ok(())
}

/// Port of `foreign_findings` (`fixjournal.py:440`).
pub fn foreign_findings(game_dir: Value, tool_dir: Option<Value>) -> Result<Vec<Value>, String> {
    let root = path_text(&game_dir)?;
    let tool_text = match tool_dir {
        None | Some(Value::Null) => None,
        Some(Value::String(text)) if text.is_empty() => None,
        Some(value) => Some(path_text(&value)?),
    };
    let mut out: Vec<Value> = Vec::new();
    let inside = join(&root, ".gse_autopatch.json");
    if fs_kind(&inside, false) {
        out.push(pair_tuple("receipt", Value::String(inside)));
    }
    let beside = join(
        &path_parent(&root),
        &format!("{}.autopatch-marker.json", path_name(&root)),
    );
    if fs_kind(&beside, false) {
        out.push(pair_tuple("receipt", Value::String(beside)));
    }
    if let Some(store) = zakuro_store_path(&root, tool_text.as_deref())
        && fs_kind(&store, false)
    {
        out.push(pair_tuple("receipt", Value::String(store)));
    }
    let mut paths = Vec::new();
    if walk_rglob(&root, &mut paths).is_ok() {
        for path in paths.into_iter().filter(|path| fs_kind(path, false)) {
            let name = path_name(&path);
            if name == "steam_emu.ini" {
                out.push(pair_tuple("config", Value::String(path)));
            } else if name.ends_with(".rne") {
                out.push(pair_tuple("backup", Value::String(path)));
            }
        }
    }
    Ok(out)
}
