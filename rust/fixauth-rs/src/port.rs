//! The Rust port of `fixauth.py`.

mod pinned;

use serde_json::{Map, Value};
use std::env;
use std::fs;
use std::path::PathBuf;

const SESSION_FILE: &str = "ryuu-session";
const LUA_SESSION_FILE: &str = "luatools-session.json";
const LUA_TOKEN_FILE: &str = "luatools-token.json";
const RYUU_KEY_FILE: &str = "ryuu-key";
const RYUU_KEY_ENV: &str = "ZY_RYUU_KEY";
const RYUU_KEY_HEADER: &str = "X-Auth-Key";
const HUBCAP_KEY_FILE: &str = "hubcap-key";
const UPLOAD_TOKEN_FILE: &str = "upload-token";
const CSRIN_FILE: &str = "csrin-cookie";

const EMPTY_API_KEY: &str = "ValueError: refusing to store an empty API key: that would overwrite a working one and report success";
const EMPTY_CREDENTIAL: &str = "ValueError: refusing to store an empty credential: that would overwrite a working one and report success";
const EMPTY_LUA_CREDENTIAL: &str = "ValueError: refusing to store an empty lua.tools credential: that would overwrite a working one and report success";
const EMPTY_LUA_TOKEN: &str = "ValueError: refusing to store an empty lua.tools token: that would overwrite a working one and report success";
const EMPTY_UPLOAD_TOKEN: &str = "ValueError: refusing to store an empty upload token: that would overwrite a working one and report success";
const EMPTY_CSRIN: &str = "ValueError: refusing to store an empty cs.rin.ru cookie: that would overwrite a working one and report success";

// ----------------------------------------------------------------- argv/path

fn sep() -> char {
    std::path::MAIN_SEPARATOR
}

fn normalize_seps(raw: &str) -> String {
    raw.replace('/', "\\")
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

fn join_str(base: &str, child: &str) -> String {
    if child.is_empty() {
        return base.to_string();
    }
    if base.is_empty() {
        return child.to_string();
    }
    if base == "." {
        return child.to_string();
    }
    let bare_drive = cfg!(windows) && base.len() == 2 && base.as_bytes()[1] == b':';
    if base.ends_with(sep()) || bare_drive {
        format!("{base}{child}")
    } else {
        format!("{base}{}{child}", sep())
    }
}

fn parent_of(path: &str) -> String {
    match path.rfind(sep()) {
        Some(0) => sep().to_string(),
        Some(index) => path[..index].to_string(),
        None => String::new(),
    }
}

#[cfg(windows)]
fn normalize_path(raw: &str) -> String {
    let replaced = raw.replace('/', "\\");
    let (drive, mut rest) = if replaced.len() >= 2
        && replaced.as_bytes()[0].is_ascii_alphabetic()
        && replaced.as_bytes()[1] == b':'
    {
        (replaced[..2].to_string(), replaced[2..].to_string())
    } else {
        (String::new(), replaced)
    };
    let mut root = String::new();
    if rest.starts_with("\\\\") {
        root.push_str("\\\\");
        rest = rest.trim_start_matches('\\').to_string();
    } else if rest.starts_with('\\') {
        root.push('\\');
        rest = rest.trim_start_matches('\\').to_string();
    }
    let comps: Vec<&str> = rest
        .split('\\')
        .filter(|part| !part.is_empty() && *part != ".")
        .collect();
    let body = comps.join("\\");
    let mut out = String::new();
    out.push_str(&drive);
    out.push_str(&root);
    out.push_str(&body);
    if out.is_empty() { ".".to_string() } else { out }
}

#[cfg(not(windows))]
fn normalize_path(raw: &str) -> String {
    let mut rest = raw;
    let root = if rest.starts_with('/') {
        rest = rest.trim_start_matches('/');
        "/"
    } else {
        ""
    };
    let comps: Vec<&str> = rest
        .split('/')
        .filter(|part| !part.is_empty() && *part != ".")
        .collect();
    let body = comps.join("/");
    let out = format!("{root}{body}");
    if out.is_empty() { ".".to_string() } else { out }
}

fn expand_user(raw: &str) -> String {
    if !raw.starts_with('~') {
        return raw.to_string();
    }
    let Some(home) = home_dir() else {
        return raw.to_string();
    };
    let home = if cfg!(windows) {
        normalize_seps(&home)
    } else {
        home
    };
    let rest = &raw[1..];
    if rest.is_empty() {
        return home;
    }
    let sep_char = sep();
    if let Some(index) = rest.find(sep_char) {
        let user = &rest[..index];
        let tail = &rest[index + 1..];
        if user.is_empty() {
            if tail.is_empty() {
                home
            } else {
                join_str(&home, tail)
            }
        } else {
            let base = join_str(&parent_of(&home), user);
            if tail.is_empty() {
                base
            } else {
                join_str(&base, tail)
            }
        }
    } else {
        join_str(&parent_of(&home), rest)
    }
}

fn default_dir() -> String {
    let home = home_dir().map(|h| if cfg!(windows) { normalize_seps(&h) } else { h });
    let base = home.unwrap_or_default();
    let base = join_str(&base, ".local");
    let base = join_str(&base, "share");
    join_str(&base, "zaku")
}

fn path_type_error(kind: &str) -> String {
    format!(
        "TypeError: argument should be a str or an os.PathLike object where __fspath__ returns a str, not '{kind}'"
    )
}

fn path_marker_text(marker: &Value) -> Result<String, String> {
    if let Some(text) = marker.as_str() {
        return Ok(text.to_string());
    }
    if let Some(bytes) = marker.get("$bytes").and_then(Value::as_array) {
        let raw: Vec<u8> = bytes
            .iter()
            .filter_map(Value::as_u64)
            .map(|b| b as u8)
            .collect();
        return Ok(String::from_utf8_lossy(&raw).into_owned());
    }
    Err(path_type_error("dict"))
}

fn directory_base(directory: &Value) -> Result<String, String> {
    match directory {
        Value::String(text) if !text.is_empty() => Ok(expand_user(&normalize_path(text))),
        Value::String(_) => Ok(default_dir()),
        Value::Object(map) => {
            if let Some(marker) = map.get("$path") {
                let raw = path_marker_text(marker)?;
                Ok(expand_user(&normalize_path(&raw)))
            } else if map.is_empty() {
                Ok(default_dir())
            } else {
                Err(path_type_error("dict"))
            }
        }
        Value::Null => Ok(default_dir()),
        Value::Bool(false) => Ok(default_dir()),
        Value::Bool(true) => Err(path_type_error("bool")),
        Value::Number(number) => {
            let truthy = number.as_f64().is_some_and(|x| x != 0.0);
            if truthy {
                let kind = if number.is_f64() { "float" } else { "int" };
                Err(path_type_error(kind))
            } else {
                Ok(default_dir())
            }
        }
        Value::Array(items) => {
            if items.is_empty() {
                Ok(default_dir())
            } else {
                Err(path_type_error("list"))
            }
        }
    }
}

fn path_for(directory: &Value, filename: &str) -> Result<String, String> {
    let base = directory_base(directory)?;
    Ok(join_str(&base, filename))
}

// ------------------------------------------------------------- python values

fn is_py_space(ch: char) -> bool {
    ch.is_whitespace() || matches!(ch, '\u{1c}'..='\u{1f}')
}

fn py_strip(text: &str) -> String {
    text.trim_matches(is_py_space).to_string()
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

fn py_type_name(value: &Value) -> &'static str {
    match value {
        Value::Null => "NoneType",
        Value::Bool(_) => "bool",
        Value::Number(number) => {
            if number.is_f64() {
                "float"
            } else {
                "int"
            }
        }
        Value::String(_) => "str",
        Value::Array(_) => "list",
        Value::Object(_) => "dict",
    }
}

fn py_float_repr(x: f64) -> String {
    if x.is_nan() {
        "nan".to_string()
    } else if x.is_infinite() {
        if x > 0.0 {
            "inf".to_string()
        } else {
            "-inf".to_string()
        }
    } else {
        format!("{x:?}")
    }
}

fn py_repr_string(text: &str) -> String {
    let has_single = text.contains('\'');
    let has_double = text.contains('"');
    let quote = if has_single && !has_double { '"' } else { '\'' };
    let mut out = String::new();
    out.push(quote);
    for ch in text.chars() {
        match ch {
            '\\' => out.push_str("\\\\"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            c if c == quote => {
                out.push('\\');
                out.push(c);
            }
            c if (c as u32) < 0x20 || c as u32 == 0x7f => {
                out.push_str(&format!("\\x{:02x}", c as u32));
            }
            c => out.push(c),
        }
    }
    out.push(quote);
    out
}

fn py_str_number(number: &serde_json::Number) -> String {
    if number.is_f64() {
        py_float_repr(number.as_f64().unwrap_or(f64::NAN))
    } else {
        number.to_string()
    }
}

fn py_repr_value(value: &Value) -> String {
    match value {
        Value::Null => "None".to_string(),
        Value::Bool(value) => if *value { "True" } else { "False" }.to_string(),
        Value::Number(number) => py_str_number(number),
        Value::String(text) => py_repr_string(text),
        Value::Array(items) => {
            let parts: Vec<String> = items.iter().map(py_repr_value).collect();
            format!("[{}]", parts.join(", "))
        }
        Value::Object(map) => {
            let parts: Vec<String> = map
                .iter()
                .map(|(key, item)| format!("{}: {}", py_repr_string(key), py_repr_value(item)))
                .collect();
            format!("{{{}}}", parts.join(", "))
        }
    }
}

fn py_str(value: &Value) -> String {
    match value {
        Value::String(text) => text.clone(),
        other => py_repr_value(other),
    }
}

fn py_float(value: &Value) -> Result<f64, String> {
    match value {
        Value::Number(number) => Ok(number.as_f64().unwrap_or(f64::NAN)),
        Value::Bool(value) => Ok(if *value { 1.0 } else { 0.0 }),
        Value::String(text) => parse_float_text(text),
        other => Err(format!(
            "TypeError: float() argument must be a string or a real number, not '{}'",
            py_type_name(other)
        )),
    }
}

fn parse_float_text(text: &str) -> Result<f64, String> {
    let trimmed = py_strip(text);
    if trimmed.is_empty() {
        return Err(format!(
            "ValueError: could not convert string to float: {}",
            py_repr_string(text)
        ));
    }
    let lower = trimmed.to_ascii_lowercase();
    let (sign, body) = match lower.strip_prefix('-') {
        Some(rest) => (-1.0, rest),
        None => (1.0, lower.strip_prefix('+').unwrap_or(&lower)),
    };
    if body == "inf" || body == "infinity" {
        return Ok(sign * f64::INFINITY);
    }
    if body == "nan" {
        return Ok(f64::NAN);
    }
    let cleaned = trimmed.replace('_', "");
    match cleaned.parse::<f64>() {
        Ok(parsed) => Ok(parsed),
        Err(_) => Err(format!(
            "ValueError: could not convert string to float: {}",
            py_repr_string(text)
        )),
    }
}

fn float_or_zero(value: Option<&Value>) -> Result<f64, String> {
    match value {
        Some(value) if truthy(value) => py_float(value),
        _ => Ok(0.0),
    }
}

fn float_marker(x: f64) -> Value {
    if x.is_nan() {
        Value::Object(Map::from_iter([(
            "$num".to_string(),
            Value::String("NaN".to_string()),
        )]))
    } else if x.is_infinite() {
        Value::Object(Map::from_iter([(
            "$num".to_string(),
            Value::String(if x > 0.0 { "Infinity" } else { "-Infinity" }.to_string()),
        )]))
    } else if x == 0.0 && x.is_sign_negative() {
        Value::Object(Map::from_iter([(
            "$num".to_string(),
            Value::String("-0".to_string()),
        )]))
    } else {
        Value::from(x)
    }
}

// -------------------------------------------------------------- python json

enum J {
    Null,
    Bool(bool),
    Int(i64),
    Float(f64),
    Str(String),
    Arr(Vec<J>),
    Obj(Vec<(String, J)>),
}

fn j_from_value(value: &Value) -> J {
    match value {
        Value::Null => J::Null,
        Value::Bool(b) => J::Bool(*b),
        Value::Number(number) => {
            if number.is_f64() {
                J::Float(number.as_f64().unwrap_or(f64::NAN))
            } else if let Some(i) = number.as_i64() {
                J::Int(i)
            } else if let Some(u) = number.as_u64() {
                J::Int(u as i64)
            } else {
                J::Float(number.as_f64().unwrap_or(f64::NAN))
            }
        }
        Value::String(text) => J::Str(text.clone()),
        Value::Array(items) => J::Arr(items.iter().map(j_from_value).collect()),
        Value::Object(map) => J::Obj(
            map.iter()
                .map(|(k, v)| (k.clone(), j_from_value(v)))
                .collect(),
        ),
    }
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
            c if (c as u32) < 0x20 => out.push_str(&format!("\\u{:04x}", c as u32)),
            c if c.is_ascii() => out.push(c),
            c if (c as u32) <= 0xFFFF => out.push_str(&format!("\\u{:04x}", c as u32)),
            c => {
                let mut units = [0u16; 2];
                for unit in c.encode_utf16(&mut units) {
                    out.push_str(&format!("\\u{:04x}", unit));
                }
            }
        }
    }
    out.push('"');
}

fn write_j(value: &J, level: usize, out: &mut String) {
    match value {
        J::Null => out.push_str("null"),
        J::Bool(b) => out.push_str(if *b { "true" } else { "false" }),
        J::Int(i) => out.push_str(&i.to_string()),
        J::Float(x) => {
            if x.is_nan() {
                out.push_str("NaN");
            } else if x.is_infinite() {
                out.push_str(if *x > 0.0 { "Infinity" } else { "-Infinity" });
            } else {
                out.push_str(&format!("{x:?}"));
            }
        }
        J::Str(text) => write_py_string(text, out),
        J::Arr(items) => {
            if items.is_empty() {
                out.push_str("[]");
                return;
            }
            out.push_str("[\n");
            for (index, item) in items.iter().enumerate() {
                if index > 0 {
                    out.push_str(",\n");
                }
                for _ in 0..=level {
                    out.push(' ');
                }
                write_j(item, level + 1, out);
            }
            out.push('\n');
            for _ in 0..level {
                out.push(' ');
            }
            out.push(']');
        }
        J::Obj(entries) => {
            if entries.is_empty() {
                out.push_str("{}");
                return;
            }
            out.push_str("{\n");
            for (index, (key, item)) in entries.iter().enumerate() {
                if index > 0 {
                    out.push_str(",\n");
                }
                for _ in 0..=level {
                    out.push(' ');
                }
                write_py_string(key, out);
                out.push_str(": ");
                write_j(item, level + 1, out);
            }
            out.push('\n');
            for _ in 0..level {
                out.push(' ');
            }
            out.push('}');
        }
    }
}

fn json_indent1(value: &J) -> String {
    let mut out = String::new();
    write_j(value, 0, &mut out);
    out
}

// ---------------------------------------------------------------- file I/O

fn host_path(text: &str) -> PathBuf {
    PathBuf::from(text)
}

fn io_error_string(error: &std::io::Error, path: &str) -> String {
    #[cfg(windows)]
    if error.raw_os_error() == Some(267) {
        return format!(
            "NotADirectoryError: [WinError 267] The directory name is invalid: '{path}'"
        );
    }
    #[cfg(windows)]
    if error.raw_os_error() == Some(123) {
        // Python's os.mkdir calls the relative name directly and reports a leading colon
        // component as NotADirectoryError 267, while Rust returns 123 for the same path.
        if path.starts_with(':')
            && path.len() > 1
            && !path.starts_with("::")
            && path.matches(':').count() == 1
        {
            return format!(
                "NotADirectoryError: [WinError 267] The directory name is invalid: '{path}'",
            );
        }
        if path.trim().is_empty() {
            return format!(
                "FileNotFoundError: [WinError 3] The system cannot find the path specified: '{path}'"
            );
        }
        return format!(
            "OSError: [WinError 123] The filename, directory name, or volume label syntax is incorrect: '{path}'"
        );
    }
    #[cfg(windows)]
    if error.raw_os_error() == Some(87) {
        // A reserved device name (CON, NUL, ...) reaches Rust as ERROR_INVALID_PARAMETER;
        // Python reports NotADirectoryError 267 for a directory made with that name.
        return format!(
            "NotADirectoryError: [WinError 267] The directory name is invalid: '{path}'"
        );
    }
    #[cfg(unix)]
    if error.raw_os_error() == Some(20) {
        return format!("NotADirectoryError: [Errno 20] Not a directory: '{path}'");
    }
    match error.kind() {
        std::io::ErrorKind::NotFound => {
            format!("FileNotFoundError: [Errno 2] No such file or directory: '{path}'")
        }
        std::io::ErrorKind::PermissionDenied => {
            format!("PermissionError: [Errno 13] Permission denied: '{path}'")
        }
        std::io::ErrorKind::AlreadyExists => {
            format!("FileExistsError: [Errno 17] File exists: '{path}'")
        }
        _ => format!("OSError: {error}"),
    }
}

enum ReadText {
    Missing,
    Error(String),
    Text(String),
}

fn read_text_file(path: &str) -> ReadText {
    let target = host_path(path);
    if target.is_dir() {
        return ReadText::Error(format!("[Errno 13] Permission denied: '{path}'"));
    }
    match fs::read(&target) {
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => ReadText::Missing,
        Err(error) => {
            let detail = match error.kind() {
                std::io::ErrorKind::PermissionDenied => {
                    format!("[Errno 13] Permission denied: '{path}'")
                }
                _ => format!("[Errno 13] Permission denied: '{path}'"),
            };
            ReadText::Error(detail)
        }
        Ok(bytes) => match String::from_utf8(bytes) {
            Ok(text) => ReadText::Text(text),
            Err(error) => {
                let utf8 = error.utf8_error();
                let valid = utf8.valid_up_to();
                let byte = error.as_bytes().get(valid).copied().unwrap_or(0);
                let detail = match utf8.error_len() {
                    None => "unexpected end of data",
                    Some(1) => "invalid start byte",
                    Some(_) => "invalid continuation byte",
                };
                ReadText::Error(format!(
                    "'utf-8' codec can't decode byte 0x{byte:02x} in position {valid}: {detail}"
                ))
            }
        },
    }
}

/// Python's `json.loads` accepts the bare `NaN`, `Infinity` and `-Infinity` literals that
/// `json.dumps` writes. Quote them outside string literals so `serde_json` can parse them;
/// numeric fields read them back through `float()`, which accepts the same spellings.
fn python_json(text: &str) -> String {
    let bytes = text.as_bytes();
    let mut out = String::with_capacity(text.len() + 16);
    let mut index = 0;
    let mut in_string = false;
    let mut escaped = false;
    let boundary = |at: usize| !matches!(bytes.get(at), Some(b) if b.is_ascii_alphanumeric() || *b == b'_' || *b == b'.');
    while index < bytes.len() {
        let byte = bytes[index];
        if in_string {
            if escaped {
                escaped = false;
                out.push(byte as char);
                index += 1;
            } else if byte == b'\\' {
                escaped = true;
                out.push('\\');
                index += 1;
            } else if byte == b'"' {
                in_string = false;
                out.push('"');
                index += 1;
            } else {
                let ch = text[index..].chars().next().unwrap_or('\u{fffd}');
                out.push(ch);
                index += ch.len_utf8();
            }
            continue;
        }
        if byte == b'"' {
            in_string = true;
            out.push('"');
            index += 1;
        } else if text[index..].starts_with("-Infinity") && boundary(index + 9) {
            out.push_str("\"-Infinity\"");
            index += 9;
        } else if text[index..].starts_with("Infinity") && boundary(index + 8) {
            out.push_str("\"Infinity\"");
            index += 8;
        } else if text[index..].starts_with("NaN") && boundary(index + 3) {
            out.push_str("\"NaN\"");
            index += 3;
        } else {
            let ch = text[index..].chars().next().unwrap_or('\u{fffd}');
            out.push(ch);
            index += ch.len_utf8();
        }
    }
    out
}

fn json_decode_message(text: &str, error: &serde_json::Error) -> String {
    let line = error.line();
    let column = error.column();
    let mut charpos = 0usize;
    for (index, item) in text.split('\n').enumerate() {
        if index + 1 == line {
            charpos += column.saturating_sub(1);
            break;
        }
        charpos += item.chars().count() + 1;
    }
    format!("Expecting value: line {line} column {column} (char {charpos})")
}

enum ReadJson {
    Missing,
    Error(String),
    Value(Value),
}

fn read_json_file(path: &str) -> ReadJson {
    match read_text_file(path) {
        ReadText::Missing => ReadJson::Missing,
        ReadText::Error(message) => ReadJson::Error(message),
        ReadText::Text(text) => match serde_json::from_str::<Value>(&python_json(&text)) {
            Ok(value) => ReadJson::Value(value),
            Err(error) => ReadJson::Error(json_decode_message(&text, &error)),
        },
    }
}

fn write_text_file(path: &str, text: &str) -> Result<(), String> {
    let payload = if cfg!(windows) {
        text.replace('\n', "\r\n")
    } else {
        text.to_string()
    };
    fs::write(host_path(path), payload.as_bytes()).map_err(|e| io_error_string(&e, path))
}

fn ensure_parent(path: &str) -> Result<(), String> {
    let target = host_path(path);
    if let Some(parent) = target.parent()
        && !parent.as_os_str().is_empty()
    {
        let shown = parent.to_string_lossy();
        fs::create_dir_all(parent).map_err(|e| io_error_string(&e, &shown))?;
    }
    Ok(())
}

fn tighten(path: &str) {
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        let _ = fs::set_permissions(host_path(path), fs::Permissions::from_mode(0o600));
    }
    #[cfg(not(unix))]
    {
        let _ = path;
    }
}

fn file_mode(path: &str) -> u32 {
    match fs::metadata(host_path(path)) {
        Err(_) => 0,
        Ok(meta) => {
            #[cfg(unix)]
            {
                use std::os::unix::fs::PermissionsExt;
                meta.permissions().mode() & 0o7777
            }
            #[cfg(windows)]
            {
                if meta.is_dir() {
                    0o777
                } else if meta.permissions().readonly() {
                    0o444
                } else {
                    0o666
                }
            }
            #[cfg(not(any(unix, windows)))]
            {
                let _ = meta;
                0o666
            }
        }
    }
}

fn oct(mode: u32) -> String {
    if mode == 0 {
        String::new()
    } else {
        format!("0o{mode:o}")
    }
}

fn is_file(path: &str) -> bool {
    host_path(path).is_file()
}

fn warn(message: &str) {
    eprintln!("  !! {message}");
}

#[repr(C)]
struct Tm {
    tm_sec: i32,
    tm_min: i32,
    tm_hour: i32,
    tm_mday: i32,
    tm_mon: i32,
    tm_year: i32,
    tm_wday: i32,
    tm_yday: i32,
    tm_isdst: i32,
}

// SAFETY: calling the C library localtime, which is not thread-safe but is only
// invoked from this single-threaded port path.
unsafe extern "C" {
    fn localtime(timep: *const i64) -> *mut Tm;
}

fn format_local_time(secs: f64) -> Result<String, String> {
    if cfg!(windows) && secs < 0.0 {
        return Err("OSError: [Errno 22] Invalid argument".to_string());
    }
    let total = secs as i64;
    // SAFETY: localtime returns a pointer into a static buffer; we copy the fields
    // out immediately and do not retain the pointer.
    let (min, hour, mday, mon, year) = unsafe {
        let ptr = localtime(&total);
        if ptr.is_null() {
            return Err("OSError: localtime failed".to_string());
        }
        (
            (*ptr).tm_min,
            (*ptr).tm_hour,
            (*ptr).tm_mday,
            (*ptr).tm_mon,
            (*ptr).tm_year,
        )
    };
    Ok(format!(
        "{:04}-{:02}-{:02} {:02}:{:02}",
        year + 1900,
        mon + 1,
        mday,
        hour,
        min
    ))
}

// ------------------------------------------------------------------ session

#[derive(Clone)]
struct SessionData {
    value: String,
    origin: String,
    stored: f64,
    expires: f64,
}

impl SessionData {
    fn marker(&self) -> Value {
        let mut attrs = Map::new();
        attrs.insert("value".to_string(), Value::String(self.value.clone()));
        attrs.insert("origin".to_string(), Value::String(self.origin.clone()));
        attrs.insert("stored".to_string(), float_marker(self.stored));
        attrs.insert("expires".to_string(), float_marker(self.expires));
        Value::Object(Map::from_iter([
            ("$object".to_string(), Value::String("Session".to_string())),
            ("attrs".to_string(), Value::Object(attrs)),
        ]))
    }
}

fn read_session_dict(path: &str) -> Map<String, Value> {
    match read_json_file(path) {
        ReadJson::Missing => Map::new(),
        ReadJson::Error(message) => {
            warn(&format!(
                "{path} could not be read ({message}); continuing with no credential. Delete it to clear the state."
            ));
            Map::new()
        }
        ReadJson::Value(Value::Object(map)) => map,
        ReadJson::Value(_) => {
            warn(&format!(
                "{path} is not the object this wrote; treating it as absent"
            ));
            Map::new()
        }
    }
}

fn load_session_at(path: &str) -> Result<SessionData, String> {
    let raw = read_session_dict(path);
    let value = match raw.get("value") {
        Some(Value::String(text)) => py_strip(text),
        _ => String::new(),
    };
    let origin = match raw.get("origin") {
        Some(value) => py_str(value),
        None => String::new(),
    };
    let stored = float_or_zero(raw.get("stored"))?;
    let expires = float_or_zero(raw.get("expires"))?;
    Ok(SessionData {
        value,
        origin,
        stored,
        expires,
    })
}

/// Port of `session_path` (`fixauth.py:145`).
pub fn session_path(directory: Value) -> Result<PathBuf, String> {
    Ok(PathBuf::from(path_for(&directory, SESSION_FILE)?))
}

/// Port of `store` (`fixauth.py:165`).
pub fn store(
    value: String,
    origin: String,
    directory: Value,
    expires: f64,
) -> Result<Value, String> {
    let token = py_strip(&value);
    if token.is_empty() {
        return Err(EMPTY_CREDENTIAL.to_string());
    }
    let path = path_for(&directory, SESSION_FILE)?;
    ensure_parent(&path)?;
    let now = pinned::now_secs();
    let payload = J::Obj(vec![
        ("value".to_string(), J::Str(token.clone())),
        ("origin".to_string(), J::Str(origin.clone())),
        ("stored".to_string(), J::Float(now)),
        ("expires".to_string(), J::Float(expires)),
    ]);
    write_text_file(&path, &json_indent1(&payload))?;
    tighten(&path);
    Ok(SessionData {
        value: token,
        origin,
        stored: now,
        expires,
    }
    .marker())
}

/// Port of `load` (`fixauth.py:188`).
pub fn load(directory: Value) -> Result<Value, String> {
    let path = path_for(&directory, SESSION_FILE)?;
    Ok(load_session_at(&path)?.marker())
}

/// Port of `logout` (`fixauth.py:220`).
pub fn logout(directory: Value) -> Result<bool, String> {
    let path = path_for(&directory, SESSION_FILE)?;
    match fs::remove_file(host_path(&path)) {
        Ok(()) => Ok(true),
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => Ok(false),
        Err(error) => Err(format!("OSError: {path} could not be removed: {error}")),
    }
}

fn describe_fields(directory: &Value) -> Result<(String, SessionData, u32), String> {
    let path = path_for(directory, SESSION_FILE)?;
    let session = load_session_at(&path)?;
    let mode = file_mode(&path);
    Ok((path, session, mode))
}

/// Port of `describe` (`fixauth.py:232`).
pub fn describe(directory: Value) -> Result<Value, String> {
    let (path, session, mode) = describe_fields(&directory)?;
    let mut out = Map::new();
    out.insert("service".to_string(), Value::String("ryuu".to_string()));
    out.insert("path".to_string(), Value::String(path.clone()));
    out.insert("exists".to_string(), Value::Bool(is_file(&path)));
    out.insert(
        "present".to_string(),
        Value::Bool(!session.value.is_empty()),
    );
    out.insert("origin".to_string(), Value::String(session.origin.clone()));
    out.insert("stored".to_string(), float_marker(session.stored));
    out.insert("expires".to_string(), float_marker(session.expires));
    out.insert("mode".to_string(), Value::String(oct(mode)));
    if !session.value.is_empty() && mode != 0 && !cfg!(windows) && mode & 0o077 != 0 {
        out.insert(
            "warning".to_string(),
            Value::String(format!(
                "{path} is readable by others (mode {}); a credential should be 0600",
                oct(mode)
            )),
        );
    }
    Ok(Value::Object(out))
}

/// Port of `describe_text` (`fixauth.py:256`).
pub fn describe_text(directory: Value) -> Result<String, String> {
    let info = describe(directory)?;
    let object = info.as_object().cloned().unwrap_or_default();
    let present = object
        .get("present")
        .and_then(Value::as_bool)
        .unwrap_or(false);
    let path = object
        .get("path")
        .and_then(Value::as_str)
        .unwrap_or_default()
        .to_string();
    let mut lines: Vec<String> = Vec::new();
    if !present {
        lines.push("no credential stored.".to_string());
        lines.push(format!("  expected at {path}"));
        lines.push(
            "  log in at https://generator.ryuu.lol once, then run `zaku auth ryuu` and paste the session cookie."
                .to_string(),
        );
        return Ok(lines.join("\n"));
    }
    let origin = object
        .get("origin")
        .and_then(Value::as_str)
        .unwrap_or_default()
        .to_string();
    lines.push(format!(
        "ryuu: a credential is stored ({}).",
        if origin.is_empty() {
            "unknown".to_string()
        } else {
            origin
        }
    ));
    let stored = object.get("stored").and_then(Value::as_f64).unwrap_or(0.0);
    if stored != 0.0 {
        lines.push(format!("  stored   {}", format_local_time(stored)?));
    }
    lines.push(format!("  at       {path}"));
    if let Some(warning) = object.get("warning").and_then(Value::as_str) {
        lines.push(format!("  !! {warning}"));
    }
    lines.push("  the value is never printed. `zaku auth logout` removes it.".to_string());
    Ok(lines.join("\n"))
}

// -------------------------------------------------------------------- simple

struct Family {
    filename: &'static str,
    field: &'static str,
    continue_msg: &'static str,
}

const RYUU_KEY: Family = Family {
    filename: RYUU_KEY_FILE,
    field: "value",
    continue_msg: "no Ryuu API key",
};
const HUBCAP_KEY: Family = Family {
    filename: HUBCAP_KEY_FILE,
    field: "value",
    continue_msg: "no Hubcap API key",
};
const UPLOAD_TOKEN: Family = Family {
    filename: UPLOAD_TOKEN_FILE,
    field: "value",
    continue_msg: "no stored upload token",
};
const CSRIN: Family = Family {
    filename: CSRIN_FILE,
    field: "value",
    continue_msg: "no cs.rin.ru session",
};

fn read_simple_dict(path: &str, family: &Family) -> Map<String, Value> {
    match read_json_file(path) {
        ReadJson::Missing => Map::new(),
        ReadJson::Error(message) => {
            warn(&format!(
                "{path} could not be read ({message}); continuing with {}. Delete it to clear the state.",
                family.continue_msg
            ));
            Map::new()
        }
        ReadJson::Value(Value::Object(map)) => map,
        ReadJson::Value(_) => Map::new(),
    }
}

fn load_simple(directory: &Value, family: &Family) -> Result<String, String> {
    let path = path_for(directory, family.filename)?;
    let raw = read_simple_dict(&path, family);
    let token = match raw.get(family.field) {
        Some(Value::String(text)) => py_strip(text),
        _ => String::new(),
    };
    Ok(token)
}

fn store_simple(
    value: &str,
    directory: &Value,
    family: &Family,
    empty_error: &str,
) -> Result<PathBuf, String> {
    let token = py_strip(value);
    if token.is_empty() {
        return Err(empty_error.to_string());
    }
    let path = path_for(directory, family.filename)?;
    ensure_parent(&path)?;
    let now = pinned::now_secs();
    let payload = J::Obj(vec![
        (family.field.to_string(), J::Str(token)),
        ("stored".to_string(), J::Float(now)),
    ]);
    write_text_file(&path, &json_indent1(&payload))?;
    tighten(&path);
    Ok(PathBuf::from(path))
}

fn drop_simple(directory: &Value, family: &Family) -> Result<bool, String> {
    let path = path_for(directory, family.filename)?;
    match fs::remove_file(host_path(&path)) {
        Ok(()) => Ok(true),
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => Ok(false),
        Err(error) => Err(format!("OSError: {path} could not be removed: {error}")),
    }
}

/// Port of `ryuu_key_path` (`fixauth.py:302`).
pub fn ryuu_key_path(directory: Value) -> Result<PathBuf, String> {
    Ok(PathBuf::from(path_for(&directory, RYUU_KEY_FILE)?))
}

/// Port of `store_ryuu_key` (`fixauth.py:322`).
pub fn store_ryuu_key(value: String, directory: Value) -> Result<PathBuf, String> {
    store_simple(&value, &directory, &RYUU_KEY, EMPTY_API_KEY)
}

/// Port of `load_ryuu_key` (`fixauth.py:340`).
pub fn load_ryuu_key(directory: Value) -> Result<String, String> {
    load_simple(&directory, &RYUU_KEY)
}

/// Port of `drop_ryuu_key` (`fixauth.py:361`).
pub fn drop_ryuu_key(directory: Value) -> Result<bool, String> {
    drop_simple(&directory, &RYUU_KEY)
}

/// Port of `describe_ryuu_key_text` (`fixauth.py:396`).
pub fn describe_ryuu_key_text(directory: Value) -> Result<String, String> {
    let path = path_for(&directory, RYUU_KEY_FILE)?;
    let raw = read_simple_dict(&path, &RYUU_KEY);
    let present = !load_simple(&directory, &RYUU_KEY)?.is_empty();
    let mode = file_mode(&path);
    let stored = float_or_zero(raw.get("stored")).unwrap_or(0.0);
    let from_env = !py_strip(&env::var(RYUU_KEY_ENV).unwrap_or_default()).is_empty();
    if from_env {
        return Ok(format!(
            "ryuu key: {RYUU_KEY_ENV} is set in this environment, and wins over anything stored ({path})."
        ));
    }
    if !present {
        let lines = [
            "ryuu key: none stored.".to_string(),
            format!("  expected at {path}"),
            "  an API key downloads a fix archive on its own, and so does a session cookie; either is enough"
                .to_string(),
            format!("      zaku auth ryuu --key <KEY>     (or set {RYUU_KEY_ENV})"),
        ];
        return Ok(lines.join("\n"));
    }
    let mut lines = vec!["ryuu key: stored.".to_string()];
    if stored != 0.0 {
        lines.push(format!("  stored   {}", format_local_time(stored)?));
    }
    lines.push(format!("  at       {path}"));
    if mode != 0 && !cfg!(windows) && mode & 0o077 != 0 {
        lines.push(format!(
            "  !! {path} is readable by others (mode {}); a credential should be 0600",
            oct(mode)
        ));
    }
    lines.push(format!(
        "  sent as  {RYUU_KEY_HEADER}. The value is never printed."
    ));
    Ok(lines.join("\n"))
}

/// Port of `hubcap_key_path` (`fixauth.py:438`).
pub fn hubcap_key_path(directory: Value) -> Result<PathBuf, String> {
    Ok(PathBuf::from(path_for(&directory, HUBCAP_KEY_FILE)?))
}

/// Port of `store_hubcap_key` (`fixauth.py:458`).
pub fn store_hubcap_key(value: String, directory: Value) -> Result<PathBuf, String> {
    store_simple(&value, &directory, &HUBCAP_KEY, EMPTY_API_KEY)
}

/// Port of `load_hubcap_key` (`fixauth.py:476`).
pub fn load_hubcap_key(directory: Value) -> Result<String, String> {
    load_simple(&directory, &HUBCAP_KEY)
}

/// Port of `drop_hubcap_key` (`fixauth.py:495`).
pub fn drop_hubcap_key(directory: Value) -> Result<bool, String> {
    drop_simple(&directory, &HUBCAP_KEY)
}

/// Port of `upload_token_path` (`fixauth.py:550`).
pub fn upload_token_path(directory: Value) -> Result<PathBuf, String> {
    Ok(PathBuf::from(path_for(&directory, UPLOAD_TOKEN_FILE)?))
}

/// Port of `store_upload_token` (`fixauth.py:570`).
pub fn store_upload_token(value: String, directory: Value) -> Result<PathBuf, String> {
    store_simple(&value, &directory, &UPLOAD_TOKEN, EMPTY_UPLOAD_TOKEN)
}

/// Port of `load_upload_token` (`fixauth.py:588`).
pub fn load_upload_token(directory: Value) -> Result<String, String> {
    load_simple(&directory, &UPLOAD_TOKEN)
}

/// Port of `drop_upload_token` (`fixauth.py:606`).
pub fn drop_upload_token(directory: Value) -> Result<bool, String> {
    drop_simple(&directory, &UPLOAD_TOKEN)
}

/// Port of `csrin_cookie_path` (`fixauth.py:661`).
pub fn csrin_cookie_path(directory: Value) -> Result<PathBuf, String> {
    Ok(PathBuf::from(path_for(&directory, CSRIN_FILE)?))
}

/// Port of `store_csrin` (`fixauth.py:681`).
pub fn store_csrin(value: String, directory: Value) -> Result<PathBuf, String> {
    store_simple(&value, &directory, &CSRIN, EMPTY_CSRIN)
}

/// Port of `load_csrin` (`fixauth.py:699`).
pub fn load_csrin(directory: Value) -> Result<String, String> {
    load_simple(&directory, &CSRIN)
}

/// Port of `drop_csrin` (`fixauth.py:717`).
pub fn drop_csrin(directory: Value) -> Result<bool, String> {
    drop_simple(&directory, &CSRIN)
}

// ----------------------------------------------------------------- lua tools

const LUA_TOKEN: Family = Family {
    filename: LUA_TOKEN_FILE,
    field: "token",
    continue_msg: "no stored upload token",
};

fn load_lua_token_at(path: &str) -> String {
    let map = match read_json_file(path) {
        ReadJson::Value(Value::Object(map)) => map,
        _ => return String::new(),
    };
    match map.get("token") {
        Some(Value::String(text)) => py_strip(text),
        _ => String::new(),
    }
}

struct LuaSession {
    access: String,
    refresh: String,
    expires_at: f64,
    email: String,
    display_name: String,
}

impl LuaSession {
    fn empty() -> Self {
        LuaSession {
            access: String::new(),
            refresh: String::new(),
            expires_at: 0.0,
            email: String::new(),
            display_name: String::new(),
        }
    }

    fn marker(&self) -> Value {
        let mut attrs = Map::new();
        attrs.insert("access".to_string(), Value::String(self.access.clone()));
        attrs.insert("refresh".to_string(), Value::String(self.refresh.clone()));
        attrs.insert("expires_at".to_string(), float_marker(self.expires_at));
        attrs.insert("email".to_string(), Value::String(self.email.clone()));
        attrs.insert(
            "display_name".to_string(),
            Value::String(self.display_name.clone()),
        );
        attrs.insert("extra".to_string(), Value::Object(Map::new()));
        Value::Object(Map::from_iter([
            ("$object".to_string(), Value::String("Session".to_string())),
            ("attrs".to_string(), Value::Object(attrs)),
        ]))
    }
}

fn load_lua_at(path: &str) -> Result<LuaSession, String> {
    let raw = match read_json_file(path) {
        ReadJson::Missing => return Ok(LuaSession::empty()),
        ReadJson::Error(message) => {
            warn(&format!(
                "{path} could not be read ({message}); continuing with no session. Delete it to clear the state."
            ));
            return Ok(LuaSession::empty());
        }
        ReadJson::Value(Value::Object(map)) => map,
        ReadJson::Value(_) => {
            warn(&format!(
                "{path} is not the object this wrote; treating it as absent"
            ));
            return Ok(LuaSession::empty());
        }
    };
    let expires_at = float_or_zero(raw.get("expires_at")).unwrap_or(0.0);
    let text_field = |name: &str| -> String {
        let value = raw
            .get(name)
            .cloned()
            .unwrap_or_else(|| Value::String(String::new()));
        if truthy(&value) {
            py_str(&value)
        } else {
            String::new()
        }
    };
    Ok(LuaSession {
        access: py_strip(&text_field("access")),
        refresh: py_strip(&text_field("refresh")),
        expires_at,
        email: text_field("email"),
        display_name: text_field("display_name"),
    })
}

/// Port of `lua_session_path` (`fixauth.py:750`).
pub fn lua_session_path(directory: Value) -> Result<PathBuf, String> {
    Ok(PathBuf::from(path_for(&directory, LUA_SESSION_FILE)?))
}

/// Port of `store_lua` (`fixauth.py:756`).
pub fn store_lua(session: Value, directory: Value) -> Result<PathBuf, String> {
    let attrs = match &session {
        Value::Object(map) => match (map.get("$object"), map.get("attrs")) {
            (Some(Value::String(class)), Some(Value::Object(attrs))) => {
                if class == "Session" {
                    attrs.clone()
                } else {
                    return Err(format!(
                        "ValueError: expected a luatoolsauth.Session, got {class}"
                    ));
                }
            }
            _ => {
                return Err(format!(
                    "ValueError: expected a luatoolsauth.Session, got {}",
                    py_type_name(&session)
                ));
            }
        },
        other => {
            return Err(format!(
                "ValueError: expected a luatoolsauth.Session, got {}",
                py_type_name(other)
            ));
        }
    };
    let access = attrs
        .get("access")
        .cloned()
        .unwrap_or_else(|| Value::String(String::new()));
    if !truthy(&access) {
        return Err(EMPTY_LUA_CREDENTIAL.to_string());
    }
    let refresh = attrs
        .get("refresh")
        .cloned()
        .unwrap_or_else(|| Value::String(String::new()));
    let expires_at_value = attrs
        .get("expires_at")
        .cloned()
        .unwrap_or_else(|| Value::from(0.0));
    let expires_at = py_float(&expires_at_value)?;
    let email = attrs
        .get("email")
        .cloned()
        .unwrap_or_else(|| Value::String(String::new()));
    let display_name = attrs
        .get("display_name")
        .cloned()
        .unwrap_or_else(|| Value::String(String::new()));
    let path = path_for(&directory, LUA_SESSION_FILE)?;
    ensure_parent(&path)?;
    let now = pinned::now_secs();
    let payload = J::Obj(vec![
        ("access".to_string(), j_from_value(&access)),
        ("refresh".to_string(), j_from_value(&refresh)),
        ("expires_at".to_string(), J::Float(expires_at)),
        ("email".to_string(), j_from_value(&email)),
        ("display_name".to_string(), j_from_value(&display_name)),
        ("stored".to_string(), J::Float(now)),
    ]);
    write_text_file(&path, &json_indent1(&payload))?;
    tighten(&path);
    Ok(PathBuf::from(path))
}

/// Port of `load_lua` (`fixauth.py:785`).
pub fn load_lua(directory: Value) -> Result<Value, String> {
    let path = path_for(&directory, LUA_SESSION_FILE)?;
    Ok(load_lua_at(&path)?.marker())
}

/// Port of `lua_token_path` (`fixauth.py:820`).
pub fn lua_token_path(directory: Value) -> Result<PathBuf, String> {
    Ok(PathBuf::from(path_for(&directory, LUA_TOKEN_FILE)?))
}

/// Port of `store_lua_token` (`fixauth.py:826`).
pub fn store_lua_token(value: String, directory: Value) -> Result<PathBuf, String> {
    store_simple(&value, &directory, &LUA_TOKEN, EMPTY_LUA_TOKEN)
}

/// Port of `load_lua_token` (`fixauth.py:846`).
pub fn load_lua_token(directory: Value) -> Result<String, String> {
    let path = path_for(&directory, LUA_TOKEN_FILE)?;
    Ok(load_lua_token_at(&path))
}

/// Port of `drop_lua_token` (`fixauth.py:864`).
pub fn drop_lua_token(directory: Value) -> Result<bool, String> {
    let path = path_for(&directory, LUA_TOKEN_FILE)?;
    match fs::remove_file(host_path(&path)) {
        Ok(()) => Ok(true),
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => Ok(false),
        Err(error) => Err(format!("OSError: {path} could not be removed: {error}")),
    }
}

/// Port of `describe_lua_token` (`fixauth.py:876`).
pub fn describe_lua_token(directory: Value) -> Result<Value, String> {
    let path = path_for(&directory, LUA_TOKEN_FILE)?;
    let present = !load_lua_token_at(&path).is_empty();
    let mode = file_mode(&path);
    let mut out = Map::new();
    out.insert("path".to_string(), Value::String(path.clone()));
    out.insert("present".to_string(), Value::Bool(present));
    out.insert("exists".to_string(), Value::Bool(is_file(&path)));
    out.insert("mode".to_string(), Value::String(oct(mode)));
    Ok(Value::Object(out))
}

/// Port of `drop_lua` (`fixauth.py:889`).
pub fn drop_lua(directory: Value) -> Result<bool, String> {
    let path = path_for(&directory, LUA_SESSION_FILE)?;
    match fs::remove_file(host_path(&path)) {
        Ok(()) => Ok(true),
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => Ok(false),
        Err(error) => Err(format!("OSError: {path} could not be removed: {error}")),
    }
}

fn describe_lua_fields(directory: &Value) -> Result<(String, LuaSession, u32), String> {
    let path = path_for(directory, LUA_SESSION_FILE)?;
    let session = load_lua_at(&path)?;
    let mode = file_mode(&path);
    Ok((path, session, mode))
}

/// Port of `describe_lua` (`fixauth.py:901`).
pub fn describe_lua(directory: Value) -> Result<Value, String> {
    let (path, session, mode) = describe_lua_fields(&directory)?;
    let expires_in = if session.expires_at != 0.0 {
        let difference = session.expires_at - pinned::now_secs();
        if difference.is_nan() {
            return Err("ValueError: cannot convert float NaN to integer".to_string());
        }
        if difference.is_infinite() {
            return Err("OverflowError: cannot convert float infinity to integer".to_string());
        }
        let seconds = difference as i64;
        if seconds < 0 { 0 } else { seconds }
    } else {
        0
    };
    let mut out = Map::new();
    out.insert("service".to_string(), Value::String("luatools".to_string()));
    out.insert("path".to_string(), Value::String(path.clone()));
    out.insert("exists".to_string(), Value::Bool(is_file(&path)));
    out.insert(
        "present".to_string(),
        Value::Bool(!session.access.is_empty()),
    );
    out.insert(
        "refreshable".to_string(),
        Value::Bool(!session.refresh.is_empty()),
    );
    out.insert("email".to_string(), Value::String(session.email.clone()));
    out.insert(
        "display_name".to_string(),
        Value::String(session.display_name.clone()),
    );
    out.insert("expires_at".to_string(), float_marker(session.expires_at));
    out.insert("expires_in".to_string(), Value::from(expires_in));
    out.insert("mode".to_string(), Value::String(oct(mode)));
    if !session.access.is_empty() && mode != 0 && !cfg!(windows) && mode & 0o077 != 0 {
        out.insert(
            "warning".to_string(),
            Value::String(format!(
                "{path} is readable by others (mode {}); a credential should be 0600",
                oct(mode)
            )),
        );
    }
    Ok(Value::Object(out))
}

/// Port of `describe_lua_text` (`fixauth.py:928`).
pub fn describe_lua_text(directory: Value) -> Result<String, String> {
    let info = describe_lua(directory.clone())?;
    let pasted = describe_lua_token(directory)?;
    let info = info.as_object().cloned().unwrap_or_default();
    let pasted = pasted.as_object().cloned().unwrap_or_default();
    let present = info
        .get("present")
        .and_then(Value::as_bool)
        .unwrap_or(false);
    let path = info
        .get("path")
        .and_then(Value::as_str)
        .unwrap_or_default()
        .to_string();
    let pasted_present = pasted
        .get("present")
        .and_then(Value::as_bool)
        .unwrap_or(false);
    let pasted_path = pasted
        .get("path")
        .and_then(Value::as_str)
        .unwrap_or_default()
        .to_string();
    if !present {
        let mut lines: Vec<String> = if pasted_present {
            vec![
                format!("luatools: a pasted token is stored at {pasted_path}."),
                "  it has no refresh token, so it works until the service refuses it".to_string(),
                "  `zaku auth logout --service luatools` removes it".to_string(),
            ]
        } else {
            vec![
                "luatools: no session stored.".to_string(),
                format!("  expected at {path}"),
                "  run `/login` in the LuaTools Discord bot, then `zaku auth luatools --code <CODE>`"
                    .to_string(),
                "  or paste one: `zaku auth luatools --token <TOKEN>`".to_string(),
            ]
        };
        lines.push("  browsing needs none: `zaku fixes` works as a guest".to_string());
        return Ok(lines.join("\n"));
    }
    let email = info
        .get("email")
        .and_then(Value::as_str)
        .unwrap_or_default()
        .to_string();
    let display_name = info
        .get("display_name")
        .and_then(Value::as_str)
        .unwrap_or_default()
        .to_string();
    let refreshable = info
        .get("refreshable")
        .and_then(Value::as_bool)
        .unwrap_or(false);
    let expires_at = info
        .get("expires_at")
        .and_then(Value::as_f64)
        .unwrap_or(0.0);
    let mut lines = vec![format!(
        "luatools: signed in{}{}",
        if email.is_empty() {
            String::new()
        } else {
            format!(" as {email}")
        },
        "."
    )];
    if !display_name.is_empty() {
        lines.push(format!("  account   {display_name}"));
    }
    lines.push(format!("  at        {path}"));
    if expires_at != 0.0 {
        let when = format_local_time(expires_at)?;
        let suffix = if refreshable {
            "  (renews itself)"
        } else {
            "  (** no refresh token stored -- sign in again when this expires **)"
        };
        lines.push(format!("  token     expires {when}{suffix}"));
    }
    if pasted_present {
        lines.push(format!(
            "  pasted    {pasted_path} (used before the session, and has no refresh)"
        ));
    }
    lines.push(
        "  the value is never printed. `zaku auth logout --service luatools` removes it."
            .to_string(),
    );
    if let Some(warning) = info.get("warning").and_then(Value::as_str) {
        lines.push(format!("  !! {warning}"));
    }
    Ok(lines.join("\n"))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn normalizes_windows_like_paths() {
        #[cfg(windows)]
        {
            assert_eq!(normalize_path("C:/a/b"), "C:\\a\\b");
            assert_eq!(normalize_path("a//b"), "a\\b");
            assert_eq!(normalize_path("a/./b"), "a\\b");
            assert_eq!(normalize_path("a/../b"), "a\\..\\b");
            assert_eq!(normalize_path(""), ".");
            assert_eq!(normalize_path("/tmp/x"), "\\tmp\\x");
            assert_eq!(normalize_path("C:"), "C:");
            assert_eq!(normalize_path("C:/"), "C:\\");
            assert_eq!(join_str(":", "ryuu-session"), ":\\ryuu-session");
            assert_eq!(join_str("a:", "ryuu-session"), "a:ryuu-session");
            assert_eq!(join_str("::", "ryuu-session"), "::ryuu-session");
        }
    }

    #[test]
    fn parses_python_json_constants() {
        let value: Value = serde_json::from_str(&python_json(
            "{\"a\": Infinity, \"b\": -Infinity, \"c\": NaN, \"d\": \"NaN\"}",
        ))
        .unwrap_or(Value::Null);
        assert_eq!(value.get("a").and_then(Value::as_str), Some("Infinity"));
        assert_eq!(value.get("b").and_then(Value::as_str), Some("-Infinity"));
        assert_eq!(value.get("c").and_then(Value::as_str), Some("NaN"));
        assert_eq!(value.get("d").and_then(Value::as_str), Some("NaN"));
    }

    #[test]
    fn encodes_python_json_with_indent_one() {
        let payload = J::Obj(vec![
            ("value".to_string(), J::Str("tok".to_string())),
            ("stored".to_string(), J::Float(1700000000.0)),
        ]);
        assert_eq!(
            json_indent1(&payload),
            "{\n \"value\": \"tok\",\n \"stored\": 1700000000.0\n}"
        );
    }

    #[test]
    fn float_conversions_match_python_cases() {
        assert_eq!(parse_float_text("100.5").unwrap_or(0.0), 100.5);
        assert_eq!(parse_float_text(" 1_000 ").unwrap_or(0.0), 1000.0);
        assert_eq!(parse_float_text("inf").unwrap_or(0.0), f64::INFINITY);
        assert!(parse_float_text("abc").is_err());
        assert!(py_float(&Value::Array(vec![])).is_err());
    }

    #[test]
    fn formats_local_time() {
        assert_eq!(
            format_local_time(1700000000.0).unwrap_or_default(),
            "2023-11-14 16:13"
        );
    }
}
