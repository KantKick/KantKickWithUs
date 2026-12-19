#![forbid(unsafe_code)]

use regex::Regex;
use serde_json::{Map, Number, Value, json};
use std::io::{Cursor, Read};
use std::sync::OnceLock;

const METADATA_MAGIC: u32 = 0x1F48_12BE;
const EOF_MAGIC: u32 = 0x32C4_15AB;
const FIELD_DEPOT_ID: i128 = 1;
const FIELD_GID: i128 = 2;
const FIELD_FILENAMES_ENCRYPTED: i128 = 4;
const FIELD_SIZE_ON_DISK: i128 = 5;
const MAX_BYTES: usize = 64 << 20;
const MAX_VARINT_BYTES: usize = 10;
const UNSAFE_TYPE: &str =
    "argument should be a str or an os.PathLike object where __fspath__ returns a str, not ";
const MAX_INT_DIGITS: usize = 4300;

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

fn py_name(raw: &str) -> String {
    let path = py_path(raw);
    let (_, rest) = split_drive(&path);
    if rest.is_empty() || path.ends_with('\\') {
        return String::new();
    }
    let last = path.rsplit('\\').next().unwrap_or("");
    if last == "." {
        String::new()
    } else {
        last.to_string()
    }
}

fn read_varint(data: &[u8], mut at: u128) -> (i128, u128) {
    let mut value: i128 = 0;
    let mut shift: u32 = 0;
    for _ in 0..MAX_VARINT_BYTES {
        if at >= data.len() as u128 {
            return (-1, at);
        }
        let byte = data[at as usize];
        at += 1;
        value |= i128::from(byte & 0x7F) << shift;
        if byte & 0x80 == 0 {
            return (value, at);
        }
        shift += 7;
    }
    (-1, at)
}

fn skip_field(data: &[u8], at: u128, wire: i128) -> Option<u128> {
    match wire {
        0 => Some(read_varint(data, at).1),
        1 => Some(at + 8),
        5 => Some(at + 4),
        2 => {
            let (length, next) = read_varint(data, at);
            if length < 0 {
                None
            } else {
                Some(next + length as u128)
            }
        }
        _ => None,
    }
}

fn int_value(value: i128) -> Value {
    if (0..=i128::from(u64::MAX)).contains(&value) {
        Value::Number(Number::from(value as u64))
    } else {
        json!({"$int": value.to_string()})
    }
}

fn parse_metadata(meta: &[u8]) -> Option<Value> {
    let mut depot_id: i128 = 0;
    let mut manifest_id: i128 = 0;
    let mut filenames_encrypted = false;
    let mut size_on_disk: i128 = 0;
    let mut at: u128 = 0;
    let end = meta.len() as u128;
    while at < end {
        let (tag, next) = read_varint(meta, at);
        at = next;
        if tag < 0 {
            return None;
        }
        let field = tag >> 3;
        let wire = tag & 0x07;
        if wire == 0 {
            let (value, next) = read_varint(meta, at);
            at = next;
            if value < 0 {
                return None;
            }
            if field == FIELD_DEPOT_ID {
                depot_id = value;
            } else if field == FIELD_GID {
                manifest_id = value;
            } else if field == FIELD_FILENAMES_ENCRYPTED {
                filenames_encrypted = value != 0;
            } else if field == FIELD_SIZE_ON_DISK {
                size_on_disk = value;
            }
        } else {
            at = skip_field(meta, at, wire)?;
        }
    }
    let mut info = Map::new();
    info.insert("depot_id".to_string(), int_value(depot_id));
    info.insert("manifest_id".to_string(), int_value(manifest_id));
    info.insert(
        "filenames_encrypted".to_string(),
        Value::Bool(filenames_encrypted),
    );
    info.insert("size_on_disk".to_string(), int_value(size_on_disk));
    info.insert("source".to_string(), Value::String(String::new()));
    info.insert("zipped".to_string(), Value::Bool(false));
    Some(Value::Object(info))
}

fn parse_first(data: &[u8]) -> Option<Value> {
    let mut at: u128 = 0;
    let end = data.len() as u128;
    while at + 8 <= end {
        let offset = at as usize;
        let magic = u32::from_le_bytes(data[offset..offset + 4].try_into().ok()?);
        let length = u128::from(u32::from_le_bytes(
            data[offset + 4..offset + 8].try_into().ok()?,
        ));
        at += 8;
        if magic == EOF_MAGIC {
            return None;
        }
        if length > end - at {
            return None;
        }
        let payload = &data[at as usize..(at + length) as usize];
        at += length;
        if magic == METADATA_MAGIC {
            return parse_metadata(payload);
        }
    }
    None
}

fn attach(mut info: Value, source: &str, zipped: bool) -> Value {
    if let Value::Object(map) = &mut info {
        map.insert("source".to_string(), Value::String(source.to_string()));
        map.insert("zipped".to_string(), Value::Bool(zipped));
    }
    info
}

pub fn unwrap_zip(raw: Vec<u8>) -> Result<Option<Vec<u8>>, String> {
    let mut archive = match zip::ZipArchive::new(Cursor::new(raw)) {
        Ok(archive) => archive,
        Err(_) => return Ok(None),
    };
    let mut names: Vec<String> = Vec::new();
    for name in archive.file_names() {
        let name = match name {
            Ok(name) => name.into_owned(),
            Err(_) => return Ok(None),
        };
        if !name.ends_with('/') {
            names.push(name);
        }
    }
    if names.is_empty() {
        return Ok(None);
    }
    names.sort_by(|a, b| {
        let a_manifest = a.to_lowercase().ends_with(".manifest");
        let b_manifest = b.to_lowercase().ends_with(".manifest");
        (!a_manifest).cmp(&(!b_manifest)).then_with(|| a.cmp(b))
    });
    let mut file = match archive.by_name(&names[0]) {
        Ok(file) => file,
        Err(_) => return Ok(None),
    };
    let mut out = Vec::new();
    match file.read_to_end(&mut out) {
        Ok(_) => Ok(Some(out)),
        Err(_) => Ok(None),
    }
}

pub fn read_from_bytes(raw: Vec<u8>, source: String) -> Result<Option<Value>, String> {
    if raw.len() < 8 {
        return Ok(None);
    }
    let zipped = &raw[..2] == b"PK";
    let bytes = if zipped {
        match unwrap_zip(raw)? {
            Some(inner) => inner,
            None => {
                return Err("TypeError: object of type 'NoneType' has no len()".to_string());
            }
        }
    } else {
        raw
    };
    let Some(info) = parse_first(&bytes) else {
        return Ok(None);
    };
    Ok(Some(attach(info, &source, zipped)))
}

pub fn read(path: Value) -> Result<Option<Value>, String> {
    let raw = path_text(&path)?;
    let p = py_path(&expanduser(&raw));
    if !std::fs::metadata(&p)
        .map(|meta| meta.is_file())
        .unwrap_or(false)
    {
        return Ok(None);
    }
    let mut data = match std::fs::read(&p) {
        Ok(data) => data,
        Err(_) => return Ok(None),
    };
    if data.len() > MAX_BYTES {
        data.truncate(MAX_BYTES);
    }
    if data.len() < 8 {
        return Ok(None);
    }
    let zipped = &data[..2] == b"PK";
    let bytes = if zipped {
        match unwrap_zip(data)? {
            Some(inner) => inner,
            None => return Ok(None),
        }
    } else {
        data
    };
    if bytes.len() < 8 {
        return Ok(None);
    }
    let Some(info) = parse_first(&bytes) else {
        return Ok(None);
    };
    Ok(Some(attach(info, &p, zipped)))
}

fn digit_count(text: &str) -> usize {
    text.chars().filter(|ch| ch.is_numeric()).count()
}

fn parse_int_text(text: &str) -> Result<Option<i128>, String> {
    let trimmed = text.trim();
    if trimmed.is_empty() {
        return Err("ValueError: invalid literal for int() with base 10".to_string());
    }
    let (negative, body) = match trimmed.as_bytes()[0] {
        b'+' => (false, &trimmed[1..]),
        b'-' => (true, &trimmed[1..]),
        _ => (false, trimmed),
    };
    if body.is_empty() {
        return Err("ValueError: invalid literal for int() with base 10".to_string());
    }
    let mut digits = String::new();
    let mut underscore = false;
    for ch in body.chars() {
        if ch == '_' {
            if digits.is_empty() || underscore {
                return Err("ValueError: invalid literal for int() with base 10".to_string());
            }
            underscore = true;
            continue;
        }
        let Some(value) = ch.to_digit(10) else {
            return Err("ValueError: invalid literal for int() with base 10".to_string());
        };
        digits.push(char::from_digit(value, 10).unwrap());
        underscore = false;
    }
    if underscore || digits.is_empty() || digit_count(&digits) > MAX_INT_DIGITS {
        return Err("ValueError: invalid literal for int() with base 10".to_string());
    }
    let value: i128 = match digits.parse() {
        Ok(value) => value,
        Err(_) => return Ok(None),
    };
    Ok(Some(if negative { -value } else { value }))
}

fn py_int(value: &Value) -> Result<Option<i128>, String> {
    match value {
        Value::Bool(value) => Ok(Some(if *value { 1 } else { 0 })),
        Value::Number(number) => {
            if let Some(value) = number.as_i64() {
                Ok(Some(i128::from(value)))
            } else if let Some(value) = number.as_u64() {
                Ok(Some(i128::from(value)))
            } else {
                let value = number.as_f64().unwrap_or(f64::NAN);
                if value.is_nan() {
                    Err("ValueError: cannot convert float NaN to integer".to_string())
                } else if value.is_infinite() {
                    Err("OverflowError: cannot convert float infinity to integer".to_string())
                } else if value > i128::MAX as f64 || value < i128::MIN as f64 {
                    Ok(None)
                } else {
                    Ok(Some(value.trunc() as i128))
                }
            }
        }
        Value::String(text) => parse_int_text(text),
        Value::Object(map) if map.len() == 1 => match map.get("$int") {
            Some(Value::String(text)) => parse_int_text(text),
            Some(other) => Err(format!("TypeError: {} is not a string", type_name(other))),
            None => match map.get("$float") {
                Some(Value::String(text)) => {
                    let value: f64 = text.parse().map_err(|_| {
                        "ValueError: could not convert string to float".to_string()
                    })?;
                    py_int(&json!(value))
                }
                _ => Err("TypeError: int() argument must be a string, a bytes-like object or a real number, not 'dict'".to_string()),
            },
        },
        Value::Object(map) if map.contains_key("$bytes") => {
            let mut bytes = Vec::new();
            if let Some(items) = map.get("$bytes").and_then(Value::as_array) {
                for item in items {
                    if let Some(value) = item.as_u64() {
                        bytes.push(value as u8);
                    }
                }
            }
            let text = String::from_utf8_lossy(&bytes).to_string();
            parse_int_text(&text)
        }
        other => Err(format!(
            "TypeError: int() argument must be a string, a bytes-like object or a real number, not '{}'",
            type_name(other)
        )),
    }
}

fn attr_i128(info: &Value, key: &str) -> Option<i128> {
    let value = info.get(key)?;
    match value {
        Value::Number(number) => number
            .as_i64()
            .map(i128::from)
            .or_else(|| number.as_u64().map(i128::from)),
        Value::Object(map) => map
            .get("$int")
            .and_then(Value::as_str)
            .and_then(|text| text.parse().ok()),
        _ => None,
    }
}

pub fn matches(path: Value, depot_id: Value, manifest_id: Value) -> Result<bool, String> {
    let Some(info) = read(path)? else {
        return Ok(false);
    };
    let depot_id = match py_int(&depot_id)? {
        Some(value) => value,
        None => return Ok(false),
    };
    let manifest_id = match py_int(&manifest_id)? {
        Some(value) => value,
        None => return Ok(false),
    };
    Ok(attr_i128(&info, "depot_id") == Some(depot_id)
        && attr_i128(&info, "manifest_id") == Some(manifest_id))
}

pub fn name_matches(path: Value) -> Result<bool, String> {
    let raw = path_text(&path)?;
    let name = py_name(&raw);
    static MANIFEST_NAME: OnceLock<Regex> = OnceLock::new();
    let pattern =
        MANIFEST_NAME.get_or_init(|| Regex::new(r"(?i)(\d+)_(\d+)\.manifest\s*$").unwrap());
    let Some(captures) = pattern.captures(&name) else {
        return Ok(false);
    };
    for index in 1..=2 {
        let digits = captures.get(index).map(|m| m.as_str()).unwrap_or("");
        if digit_count(digits) > MAX_INT_DIGITS {
            return Ok(false);
        }
    }
    Ok(true)
}
