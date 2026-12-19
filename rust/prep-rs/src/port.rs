//! The Rust port of `prep.py`.
//!
//! The port keeps `prep.py`'s answers, messages and exception classes. The PE
//! reader, pattern matcher, SteamStub detector, directory walk and proxy choice
//! are all implemented here without touching the filesystem except to read the
//! fixtures or scanned paths.

#![forbid(unsafe_code)]

use serde_json::{Map, Value, json};
use std::collections::{BTreeMap, HashSet};
use std::fs;
use std::path::PathBuf;

const MAX_EXE_BYTES: usize = 512 << 20;
const BIND_SECTION: &str = ".bind";
const API_DLLS: [&str; 2] = ["steam_api64.dll", "steam_api.dll"];
const CLIENT_DLLS: [&str; 2] = ["steamclient64.dll", "steamclient.dll"];
const PROXY_NAMES: [&str; 2] = ["winmm.dll", "version.dll"];
const STUB_HEADER_SIZES: [u64; 3] = [0xB0, 0xD0, 0xF0];

struct StubVariant {
    name: &'static str,
    arch: &'static str,
    signature: &'static str,
    header: &'static str,
}

const STUB_VARIANTS: &[StubVariant] = &[
    StubVariant {
        name: "1.0",
        arch: "x86",
        signature: "60 81 EC 00 10 00 00 BE ?? ?? ?? ?? B9 6A",
        header: "",
    },
    StubVariant {
        name: "2.0",
        arch: "x86",
        signature: "53 51 52 56 57 55 8B EC 81 EC 00 10 00 00 BE",
        header: "",
    },
    StubVariant {
        name: "2.1",
        arch: "x86",
        signature: "53 51 52 56 57 55 8B EC 81 EC 00 10 00 00 C7",
        header: "",
    },
    StubVariant {
        name: "3.0",
        arch: "x86",
        signature: "E8 00 00 00 00 50 53 51 52 56 57 55 8B 44 24 1C 2D 05 00 00 00 8B CC 83 E4 F0 51 51 51 50",
        header: "55 8B EC 81 EC ?? ?? ?? ?? 53 ?? ?? ?? ?? ?? 68",
    },
    StubVariant {
        name: "3.0",
        arch: "x86",
        signature: "E8 00 00 00 00 50 53 51 52 56 57 55 8B 44 24 1C 2D 05 00 00 00 8B CC 83 E4 F0 51 51 51 50",
        header: "55 8B EC 81 EC ?? ?? ?? ?? 53 ?? ?? ?? ?? ?? 8D 83",
    },
    StubVariant {
        name: "3.1",
        arch: "x86",
        signature: "E8 00 00 00 00 50 53 51 52 56 57 55 8B 44 24 1C 2D 05 00 00 00 8B CC 83 E4 F0 51 51 51 50",
        header: "55 8B EC 81 EC ?? ?? ?? ?? 53 ?? ?? ?? ?? ?? 68",
    },
    StubVariant {
        name: "3.1.1",
        arch: "x86",
        signature: "E8 00 00 00 00 50 53 51 52 56 57 55 8B 44 24 1C 2D 05 00 00 00 8B CC 83 E4 F0 51 51 51 50",
        header: "55 8B EC 81 EC ?? ?? ?? ?? 53 ?? ?? ?? ?? ?? 8D 83",
    },
    StubVariant {
        name: "3.1.2",
        arch: "x86",
        signature: "E8 00 00 00 00 50 53 51 52 56 57 55 8B 44 24 1C 2D 05 00 00 00 8B CC 83 E4 F0 51 51 51 50",
        header: "55 8B EC 81 EC ?? ?? ?? ?? 56 ?? ?? ?? ?? ?? ?? ?? ?? ?? ?? 8D",
    },
    StubVariant {
        name: "3.0",
        arch: "x64",
        signature: "E8 00 00 00 00 50 53 51 52 56 57 55 41 50",
        header: "48 8D 91 ?? ?? ?? ?? 48",
    },
    StubVariant {
        name: "3.1",
        arch: "x64",
        signature: "E8 00 00 00 00 50 53 51 52 56 57 55 41 50",
        header: "48 8D 91 ?? ?? ?? ?? 41",
    },
];

fn stub_magic(magic: u32) -> Option<&'static str> {
    match magic {
        0xC0DE_C0DE => Some("3.0"),
        0xC0DE_C0DF => Some("3.1"),
        _ => None,
    }
}

#[derive(Clone)]
struct Section {
    name: String,
    vaddr: u32,
    vsize: u32,
    raw_off: u32,
    raw_size: u32,
}

#[allow(dead_code)]
struct PeFile {
    machine: u16,
    sections_count: u16,
    timestamp: u32,
    opt_size: u16,
    is_64: bool,
    arch: String,
    entry_point: u32,
    import_rva: u32,
    import_size: u32,
    export_rva: u32,
    export_size: u32,
    sections: Vec<Section>,
    data: Vec<u8>,
}

fn u16_at(data: &[u8], at: usize) -> Option<u16> {
    let bytes: [u8; 2] = data.get(at..at + 2)?.try_into().ok()?;
    Some(u16::from_le_bytes(bytes))
}

fn u32_at(data: &[u8], at: usize) -> Option<u32> {
    let bytes: [u8; 4] = data.get(at..at + 4)?.try_into().ok()?;
    Some(u32::from_le_bytes(bytes))
}

fn comma(n: usize) -> String {
    let text = n.to_string();
    let len = text.len();
    let mut out = String::new();
    for (i, ch) in text.chars().enumerate() {
        if i > 0 && (len - i).is_multiple_of(3) {
            out.push(',');
        }
        out.push(ch);
    }
    out
}

fn is_py_space(c: char) -> bool {
    matches!(
        c,
        '\t' | '\n'
            | '\u{0b}'
            | '\u{0c}'
            | '\r'
            | ' '
            | '\u{1c}'..='\u{1f}'
            | '\u{85}'
            | '\u{a0}'
            | '\u{1680}'
            | '\u{2000}'..='\u{200a}'
            | '\u{2028}'
            | '\u{2029}'
            | '\u{202f}'
            | '\u{205f}'
            | '\u{3000}'
    )
}

fn split_whitespace_py(text: &str) -> Vec<&str> {
    text.split(is_py_space)
        .filter(|part| !part.is_empty())
        .collect()
}

fn py_repr_str(text: &str) -> String {
    let quote = if text.contains('\'') && !text.contains('"') {
        '"'
    } else {
        '\''
    };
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
            c if (c as u32) < 0x20 || (c as u32) == 0x7f => {
                out.push_str(&format!("\\x{:02x}", c as u32));
            }
            c => out.push(c),
        }
    }
    out.push(quote);
    out
}

fn type_name(value: &Value) -> &'static str {
    match value {
        Value::Null => "NoneType",
        Value::Bool(_) => "bool",
        Value::Number(n) => {
            if n.is_f64() {
                "float"
            } else {
                "int"
            }
        }
        Value::String(_) => "str",
        Value::Array(_) => "list",
        Value::Object(o) => {
            if o.len() == 1 {
                if o.contains_key("$tuple") {
                    "tuple"
                } else if o.contains_key("$set") {
                    "set"
                } else if o.contains_key("$bytes") {
                    "bytes"
                } else if o.contains_key("$path") {
                    "WindowsPath"
                } else if o.contains_key("$int") {
                    "int"
                } else if o.contains_key("$float") || o.contains_key("$num") {
                    "float"
                } else if o.contains_key("$utf16") || o.contains_key("$codepoints") {
                    "str"
                } else {
                    "dict"
                }
            } else if o.len() == 2 && o.contains_key("$object") && o.contains_key("attrs") {
                match o.get("$object").and_then(Value::as_str) {
                    Some("PeFile") => "PeFile",
                    Some("Section") => "Section",
                    _ => "object",
                }
            } else {
                "dict"
            }
        }
    }
}

fn type_error_path(value: &Value) -> String {
    format!(
        "TypeError: expected str, bytes or os.PathLike object, not {}",
        type_name(value)
    )
}

fn path_text(value: &Value) -> Result<String, String> {
    match value {
        Value::String(text) => Ok(text.clone()),
        Value::Object(o) if o.len() == 1 => match o.get("$path") {
            Some(Value::String(text)) => Ok(text.clone()),
            Some(Value::Object(inner)) => match inner.get("$bytes").and_then(Value::as_array) {
                Some(items) => {
                    let bytes: Vec<u8> = items
                        .iter()
                        .filter_map(Value::as_u64)
                        .map(|b| b as u8)
                        .collect();
                    Ok(String::from_utf8_lossy(&bytes).into_owned())
                }
                None => Err(type_error_path(value)),
            },
            _ => Err(type_error_path(value)),
        },
        _ => Err(type_error_path(value)),
    }
}

fn name_lower(value: &Value) -> Result<String, String> {
    match value {
        Value::String(text) => Ok(text.to_lowercase()),
        _ => Err(format!(
            "AttributeError: '{}' object has no attribute 'lower'",
            type_name(value)
        )),
    }
}

fn names_set(value: &Value) -> Result<HashSet<String>, String> {
    let mut out = HashSet::new();
    match value {
        Value::Array(items) => {
            for item in items {
                out.insert(name_lower(item)?);
            }
        }
        Value::String(text) => {
            for ch in text.chars() {
                out.insert(ch.to_string().to_lowercase());
            }
        }
        Value::Object(o) => {
            if o.len() == 1 && o.contains_key("$tuple") {
                if let Some(Value::Array(items)) = o.get("$tuple") {
                    for item in items {
                        out.insert(name_lower(item)?);
                    }
                }
            } else if o.len() == 1 && o.contains_key("$set") {
                if let Some(Value::Array(items)) = o.get("$set") {
                    for item in items {
                        out.insert(name_lower(item)?);
                    }
                }
            } else if o.len() == 1 && o.contains_key("$object") {
                if let Some(Value::Object(inner)) = o.get("$object") {
                    for key in inner.keys() {
                        out.insert(key.to_lowercase());
                    }
                }
            } else if o.len() == 1 && o.contains_key("$bytes") {
                return Err("AttributeError: 'int' object has no attribute 'lower'".to_string());
            } else if o.len() == 1 && o.contains_key("$dict") {
                if let Some(Value::Array(pairs)) = o.get("$dict") {
                    for pair in pairs {
                        if let Some([key, _]) = pair.as_array().map(Vec::as_slice) {
                            out.insert(name_lower(key)?);
                        }
                    }
                }
            } else if (o.len() == 2 && o.contains_key("$object") && o.contains_key("attrs"))
                || (o.len() == 1 && o.keys().next().is_some_and(|k| k.starts_with('$')))
            {
                return Err(format!(
                    "TypeError: '{}' object is not iterable",
                    type_name(value)
                ));
            } else {
                for key in o.keys() {
                    out.insert(key.to_lowercase());
                }
            }
        }
        _ => {
            return Err(format!(
                "TypeError: '{}' object is not iterable",
                type_name(value)
            ));
        }
    }
    Ok(out)
}

fn py_path_str(text: &str) -> String {
    if text.is_empty() {
        return ".".to_string();
    }
    let replaced = text.replace('/', "\\");
    let mut prefix = String::new();
    let rest: String;
    if let Some(after) = replaced.strip_prefix("\\\\?\\") {
        prefix = "\\\\?\\".to_string();
        rest = after.to_string();
    } else if let Some(after) = replaced.strip_prefix("\\\\") {
        let mut parts = after.split('\\').filter(|p| !p.is_empty());
        let server = parts.next().unwrap_or("");
        let share = parts.next().unwrap_or("");
        if !server.is_empty() && !share.is_empty() {
            prefix = format!("\\\\{}\\{}", server, share);
            rest = parts.collect::<Vec<_>>().join("\\");
        } else {
            prefix = "\\\\".to_string();
            rest = after.to_string();
        }
    } else if replaced.len() >= 2
        && replaced.as_bytes()[1] == b':'
        && replaced.as_bytes()[0].is_ascii_alphabetic()
    {
        let drive = &replaced[..2];
        let after = &replaced[2..];
        if let Some(after_slash) = after.strip_prefix('\\') {
            prefix = format!("{}\\", drive);
            rest = after_slash.to_string();
        } else {
            prefix = drive.to_string();
            rest = after.to_string();
        }
    } else if let Some(after) = replaced.strip_prefix('\\') {
        prefix = "\\".to_string();
        rest = after.to_string();
    } else {
        rest = replaced;
    }
    let parts: Vec<&str> = rest
        .split('\\')
        .filter(|p| !p.is_empty() && *p != ".")
        .collect();
    let joined = parts.join("\\");
    if prefix.is_empty() {
        if joined.is_empty() {
            ".".to_string()
        } else {
            joined
        }
    } else if prefix.ends_with(':') || prefix.ends_with('\\') {
        format!("{}{}", prefix, joined)
    } else if joined.is_empty() {
        prefix
    } else {
        format!("{}\\{}", prefix, joined)
    }
}

fn path_parent(norm: &str) -> String {
    if norm == "." || norm == "\\" || norm == "C:\\" {
        return norm.to_string();
    }
    let trimmed = norm.trim_end_matches('\\');
    if let Some(pos) = trimmed.rfind('\\') {
        let parent = &trimmed[..pos];
        if parent.is_empty() {
            "\\".to_string()
        } else if parent.len() == 2 && parent.as_bytes()[1] == b':' {
            format!("{}\\", parent)
        } else {
            parent.to_string()
        }
    } else {
        ".".to_string()
    }
}

fn path_name(norm: &str) -> String {
    if norm == "." {
        return String::new();
    }
    let is_unc = norm.starts_with("\\\\") && !norm.starts_with("\\\\?\\");
    let parts: Vec<&str> = norm.split('\\').filter(|p| !p.is_empty()).collect();
    if parts.is_empty() {
        return String::new();
    }
    if is_unc && parts.len() <= 2 {
        return String::new();
    }
    let last = *parts.last().unwrap_or(&"");
    if last.ends_with(':') || last == "." {
        String::new()
    } else {
        last.to_string()
    }
}

fn path_suffix(norm: &str) -> String {
    let name = path_name(norm);
    if name.is_empty() || name == ".." {
        return String::new();
    }
    if name.starts_with('.') && !name[1..].contains('.') {
        return String::new();
    }
    match name.rfind('.') {
        Some(pos) => name[pos..].to_string(),
        None => String::new(),
    }
}

fn path_parts_last2(norm: &str) -> Vec<String> {
    let parts: Vec<&str> = norm.split('\\').filter(|p| !p.is_empty()).collect();
    let start = parts.len().saturating_sub(2);
    parts[start..]
        .iter()
        .map(|part| part.to_lowercase())
        .collect()
}

fn join_path(dir: &str, name: &str) -> String {
    if dir == "." {
        name.to_string()
    } else if dir.ends_with(':') || dir.ends_with('\\') {
        format!("{}{}", dir, name)
    } else {
        format!("{}\\{}", dir, name)
    }
}

fn expanduser(norm: &str) -> Result<String, String> {
    if !norm.starts_with('~') {
        return Ok(norm.to_string());
    }
    let (user_part, rest) = match norm.find('\\') {
        Some(pos) => (&norm[..pos], &norm[pos + 1..]),
        None => (norm, ""),
    };
    let home = std::env::var("USERPROFILE")
        .ok()
        .filter(|s| !s.is_empty())
        .or_else(|| {
            let drive = std::env::var("HOMEDRIVE").ok()?;
            let path = std::env::var("HOMEPATH").ok()?;
            Some(format!("{}{}", drive, path))
        })
        .ok_or_else(|| "RuntimeError: Could not determine home directory.".to_string())?;
    let home_norm = py_path_str(&home);
    let user = &user_part[1..];
    let base = if user.is_empty() {
        home_norm
    } else {
        let parent = path_parent(&home_norm);
        join_path(&parent, user)
    };
    if rest.is_empty() {
        Ok(base)
    } else {
        Ok(join_path(&base, rest))
    }
}

fn is_file(path: &str) -> bool {
    fs::metadata(path).map(|m| m.is_file()).unwrap_or(false)
}

fn is_dir(path: &str) -> bool {
    fs::metadata(path).map(|m| m.is_dir()).unwrap_or(false)
}

fn os_error_text(err: &std::io::Error, path: &str) -> (String, String) {
    let raw = err.raw_os_error().unwrap_or(0);
    let (class, errno, detail) = match raw {
        2 | 3 => (
            "FileNotFoundError",
            2,
            "No such file or directory".to_string(),
        ),
        5 | 13 | 32 => ("PermissionError", 13, "Permission denied".to_string()),
        21 => ("IsADirectoryError", 21, "Is a directory".to_string()),
        123 => (
            "OSError",
            123,
            "The filename, directory name, or volume label syntax is incorrect".to_string(),
        ),
        _ => ("OSError", raw, err.to_string()),
    };
    (
        class.to_string(),
        format!("[Errno {}] {}: {}", errno, detail, py_repr_str(path)),
    )
}

fn parse_hex_token(token: &str) -> Option<i32> {
    let chars: Vec<char> = token.chars().collect();
    if chars.len() != 2 {
        return None;
    }
    let hex_digit = |c: char| c.is_ascii_hexdigit().then(|| c.to_digit(16)).flatten();
    if chars[0] == '+' || chars[0] == '-' {
        let value = hex_digit(chars[1])? as i32;
        return Some(if chars[0] == '-' { -value } else { value });
    }
    let high = hex_digit(chars[0])?;
    let low = hex_digit(chars[1])?;
    Some((high * 16 + low) as i32)
}

fn parse_pattern_bytes(text: &str) -> Result<(Vec<u8>, Vec<u8>), String> {
    let mut value = Vec::new();
    let mut mask = Vec::new();
    for token in split_whitespace_py(text) {
        if token == "??" || token == "?" {
            value.push(0);
            mask.push(0);
            continue;
        }
        if token.chars().count() != 2 {
            return Err(format!(
                "ValueError: bad pattern token {}",
                py_repr_str(token)
            ));
        }
        let byte = match parse_hex_token(token) {
            Some(byte) => byte,
            None => {
                return Err(format!(
                    "ValueError: bad pattern token {}",
                    py_repr_str(token)
                ));
            }
        };
        if !(0..=255).contains(&byte) {
            return Err("ValueError: byte must be in range(0, 256)".to_string());
        }
        value.push(byte as u8);
        mask.push(1);
    }
    Ok((value, mask))
}

fn py_index(at: i64, len: usize) -> Result<usize, String> {
    let len_i = len as i64;
    let idx = if at < 0 { at + len_i } else { at };
    if idx < 0 || idx >= len_i {
        Err("IndexError: index out of range".to_string())
    } else {
        Ok(idx as usize)
    }
}

fn find_pattern_bytes(data: &[u8], pattern: &str, start: i64) -> Result<i64, String> {
    let (needle, mask) = parse_pattern_bytes(pattern)?;
    if needle.is_empty() || needle.len() > data.len() {
        return Ok(-1);
    }
    let first = if mask[0] != 0 { Some(needle[0]) } else { None };
    let last = needle.len() - 1;
    let stop = data.len() as i64 - last as i64;
    let mut at = start;
    while at < stop {
        if let Some(first_byte) = first {
            let idx = py_index(at, data.len())?;
            if data[idx] != first_byte {
                at += 1;
                continue;
            }
        }
        let mut matched = true;
        for i in 1..needle.len() {
            if mask[i] != 0 {
                let j = py_index(at + i as i64, data.len())?;
                if data[j] != needle[i] {
                    matched = false;
                    break;
                }
            }
        }
        if matched {
            return Ok(at);
        }
        at += 1;
    }
    Ok(-1)
}

fn steam_xor_in_place(out: &mut [u8], key: i64) -> Result<(), String> {
    let len = out.len();
    let mut key = key;
    let mut offset = 0usize;
    if key == 0 && len >= 4 {
        key = u32::from_le_bytes([out[0], out[1], out[2], out[3]]) as i64;
        offset = 4;
    }
    let mut at = offset;
    while at + 4 <= len {
        let value = u32::from_le_bytes([out[at], out[at + 1], out[at + 2], out[at + 3]]);
        let result = (value as i64) ^ key;
        if !(0..=0xFFFF_FFFF).contains(&result) {
            return Err("struct.error: 'I' format requires 0 <= number <= 4294967295".to_string());
        }
        out[at..at + 4].copy_from_slice(&(result as u32).to_le_bytes());
        key = value as i64;
        at += 4;
    }
    Ok(())
}

fn section_from_value(value: &Value) -> Option<Section> {
    let object = value.as_object()?;
    let inner = if object.get("$object").and_then(Value::as_str) == Some("Section") {
        object.get("attrs")?.as_object()?
    } else {
        object
    };
    Some(Section {
        name: inner
            .get("name")
            .and_then(Value::as_str)
            .unwrap_or("")
            .to_string(),
        vaddr: inner.get("vaddr").and_then(Value::as_u64).unwrap_or(0) as u32,
        vsize: inner.get("vsize").and_then(Value::as_u64).unwrap_or(0) as u32,
        raw_off: inner.get("raw_off").and_then(Value::as_u64).unwrap_or(0) as u32,
        raw_size: inner.get("raw_size").and_then(Value::as_u64).unwrap_or(0) as u32,
    })
}

impl PeFile {
    fn parse(data: Vec<u8>) -> Result<PeFile, String> {
        let len = data.len();
        if len > MAX_EXE_BYTES {
            return Err(format!("file is {} bytes, refusing to read it", comma(len)));
        }
        if len < 0x40 || data.get(..2) != Some(b"MZ") {
            return Err("no MZ signature: not a PE file".to_string());
        }
        let pe_off = u32_at(&data, 0x3C).unwrap_or(0) as u64;
        if pe_off + 24 > len as u64
            || data.get(pe_off as usize..pe_off as usize + 4) != Some(b"PE\0\0")
        {
            return Err("no PE signature where e_lfanew points".to_string());
        }

        let coff = (pe_off + 4) as usize;
        let machine = u16_at(&data, coff).unwrap_or(0);
        let sections_count = u16_at(&data, coff + 2).unwrap_or(0);
        let timestamp = u32_at(&data, coff + 4).unwrap_or(0);
        let opt_size = u16_at(&data, coff + 16).unwrap_or(0);

        let opt = coff + 20;
        if opt_size < 2 || opt as u64 + 2 > len as u64 {
            return Err("truncated optional header".to_string());
        }
        let magic = u16_at(&data, opt).unwrap_or(0);
        let (is_64, dirs) = if magic == 0x10B {
            (false, opt as u64 + 96)
        } else if magic == 0x20B {
            (true, opt as u64 + 112)
        } else {
            return Err(format!("unknown optional header magic 0x{:04X}", magic));
        };

        let arch = match machine {
            0x014C => "x86".to_string(),
            0x8664 => "x64".to_string(),
            0xAA64 => "arm64".to_string(),
            other => format!("0x{:04X}", other),
        };

        let entry_point = if opt as u64 + 20 <= len as u64 {
            u32_at(&data, opt + 16).unwrap_or(0)
        } else {
            0
        };

        let (import_rva, import_size) = if dirs + 16 <= len as u64 {
            (
                u32_at(&data, dirs as usize + 8).unwrap_or(0),
                u32_at(&data, dirs as usize + 12).unwrap_or(0),
            )
        } else {
            (0, 0)
        };
        let (export_rva, export_size) = if dirs + 8 <= len as u64 {
            (
                u32_at(&data, dirs as usize).unwrap_or(0),
                u32_at(&data, dirs as usize + 4).unwrap_or(0),
            )
        } else {
            (0, 0)
        };

        let table = opt as u64 + opt_size as u64;
        let mut sections = Vec::new();
        for i in 0..sections_count as u64 {
            let at = table + i * 40;
            if at + 40 > len as u64 {
                break;
            }
            let at = at as usize;
            let raw_name = &data[at..at + 8];
            let name_end = raw_name.iter().position(|&b| b == 0).unwrap_or(8);
            let name: String = raw_name[..name_end].iter().map(|&b| b as char).collect();
            let vsize = u32_at(&data, at + 8).unwrap_or(0);
            let vaddr = u32_at(&data, at + 12).unwrap_or(0);
            let raw_size = u32_at(&data, at + 16).unwrap_or(0);
            let raw_off = u32_at(&data, at + 20).unwrap_or(0);
            sections.push(Section {
                name,
                vaddr,
                vsize,
                raw_off,
                raw_size,
            });
        }

        Ok(PeFile {
            machine,
            sections_count,
            timestamp,
            opt_size,
            is_64,
            arch,
            entry_point,
            import_rva,
            import_size,
            export_rva,
            export_size,
            sections,
            data,
        })
    }

    fn from_attrs(attrs: &Map<String, Value>) -> Result<PeFile, String> {
        let get_u64 = |key: &str| attrs.get(key).and_then(Value::as_u64).unwrap_or(0);
        let get_str = |key: &str| {
            attrs
                .get(key)
                .and_then(Value::as_str)
                .unwrap_or("")
                .to_string()
        };
        let get_bool = |key: &str| attrs.get(key).and_then(Value::as_bool).unwrap_or(false);
        let sections = attrs
            .get("sections")
            .and_then(Value::as_array)
            .map(|items| items.iter().filter_map(section_from_value).collect())
            .unwrap_or_default();
        let data = match attrs.get("_data") {
            Some(Value::Object(o)) => o
                .get("$bytes")
                .and_then(Value::as_array)
                .map(|items| {
                    items
                        .iter()
                        .filter_map(Value::as_u64)
                        .map(|b| b as u8)
                        .collect()
                })
                .unwrap_or_default(),
            Some(Value::Array(items)) => items
                .iter()
                .filter_map(Value::as_u64)
                .map(|b| b as u8)
                .collect(),
            _ => Vec::new(),
        };
        Ok(PeFile {
            machine: get_u64("machine") as u16,
            sections_count: get_u64("sections_count") as u16,
            timestamp: get_u64("timestamp") as u32,
            opt_size: get_u64("opt_size") as u16,
            is_64: get_bool("is_64"),
            arch: get_str("arch"),
            entry_point: get_u64("entry_point") as u32,
            import_rva: get_u64("import_rva") as u32,
            import_size: get_u64("import_size") as u32,
            export_rva: get_u64("export_rva") as u32,
            export_size: get_u64("export_size") as u32,
            sections,
            data,
        })
    }

    fn offset(&self, rva: u32) -> Option<u64> {
        for section in &self.sections {
            let low = section.vaddr as u64;
            let high = low + section.vsize.max(section.raw_size) as u64;
            let rva = rva as u64;
            if low <= rva && rva < high {
                return Some(section.raw_off as u64 + (rva - low));
            }
        }
        None
    }

    fn entry_offset(&self) -> Option<u64> {
        if self.entry_point != 0 {
            self.offset(self.entry_point)
        } else {
            None
        }
    }

    fn section_bytes(&self, name: &str) -> Option<Vec<u8>> {
        for section in &self.sections {
            if section.name == name {
                let end = section.raw_off as u64 + section.raw_size as u64;
                if end > self.data.len() as u64 {
                    return None;
                }
                let start = section.raw_off as usize;
                return Some(self.data[start..end as usize].to_vec());
            }
        }
        None
    }

    fn cstr(&self, at: u64, limit: usize) -> String {
        let len = self.data.len() as u64;
        let start = at.min(len) as usize;
        let end_limit = at.saturating_add(limit as u64).min(len) as usize;
        if start >= end_limit {
            return String::new();
        }
        let mut end = end_limit;
        if let Some(pos) = self.data[start..end_limit].iter().position(|&b| b == 0) {
            end = start + pos;
        }
        self.data[start..end].iter().map(|&b| b as char).collect()
    }

    fn imports(&self) -> Vec<String> {
        if self.import_rva == 0 {
            return Vec::new();
        }
        let Some(base) = self.offset(self.import_rva) else {
            return Vec::new();
        };
        let mut out = Vec::new();
        for i in 0..512u64 {
            let at = base + i * 20;
            if at + 20 > self.data.len() as u64 {
                break;
            }
            let at = at as usize;
            let oft = u32_at(&self.data, at).unwrap_or(0);
            let name_rva = u32_at(&self.data, at + 12).unwrap_or(0);
            let ft = u32_at(&self.data, at + 16).unwrap_or(0);
            if oft == 0 && name_rva == 0 && ft == 0 {
                break;
            }
            if let Some(off) = self.offset(name_rva) {
                out.push(self.cstr(off, 260).to_lowercase());
            }
        }
        out
    }
}

fn find_stub(pe: &PeFile) -> Option<(String, u32, u64)> {
    let at = pe.entry_offset()?;
    for size in STUB_HEADER_SIZES {
        if size >= at {
            continue;
        }
        let start = (at - size).min(pe.data.len() as u64) as usize;
        let end = at.min(pe.data.len() as u64) as usize;
        let blob = &pe.data[start..end];
        if blob.len() < 8 {
            continue;
        }
        let mut decoded = blob.to_vec();
        let _ = steam_xor_in_place(&mut decoded, 0);
        let magic = u32::from_le_bytes([decoded[4], decoded[5], decoded[6], decoded[7]]);
        if let Some(generation) = stub_magic(magic) {
            return Some((generation.to_string(), magic, size));
        }
    }
    None
}

fn identify(
    variant: &mut String,
    variant_why: &mut String,
    note: &mut String,
    pe: &PeFile,
    bind: &[u8],
) -> Result<(), String> {
    let candidates = STUB_VARIANTS.iter().filter(|v| v.arch == pe.arch);
    let mut sig_hit: Option<(&StubVariant, i64)> = None;
    for candidate in candidates {
        let at = find_pattern_bytes(bind, candidate.signature, 0)?;
        if at >= 0 {
            sig_hit = Some((candidate, at));
            break;
        }
    }
    let Some((candidate, at)) = sig_hit else {
        *note = format!(
            "has a {}-byte .bind section with no SteamStub {}",
            comma(bind.len()),
            "signature -- another packer, or its own data"
        );
        return Ok(());
    };
    if candidate.header.is_empty() {
        *variant = format!("{} (unconfirmed)", candidate.name);
        *variant_why = format!(
            "signature at .bind+0x{:X}; v{} headers {}",
            at, candidate.name, "are not decoded here, so this is a candidate only"
        );
        return Ok(());
    }
    let Some((generation, magic, size)) = find_stub(pe) else {
        let version = format!("v{}", candidate.name);
        *note = format!(
            "has a {}-byte .bind section holding the {} prologue at .bind+0x{:X}, but no SteamStub {}",
            comma(bind.len()),
            version,
            at,
            "header magic -- a lookalike, not the DRM"
        );
        return Ok(());
    };
    *variant = generation;
    *variant_why = format!(
        "header magic 0x{:08X} in the {}-byte header {}",
        magic, size, "immediately before the entry point"
    );
    Ok(())
}

fn scan_exe_report(path_str: &str) -> (Value, bool) {
    let mut arch = String::new();
    let mut readable = true;
    let mut why = String::new();
    let mut error = String::new();
    let mut api_dlls: Vec<String> = Vec::new();
    let mut client_dlls: Vec<String> = Vec::new();
    let mut bind = false;
    let mut bind_size = 0usize;
    let mut variant = String::new();
    let mut variant_why = String::new();
    let mut note = String::new();
    let mut timestamp = 0u32;

    match fs::read(path_str) {
        Err(err) => {
            readable = false;
            why = os_error_text(&err, path_str).1;
        }
        Ok(data) => match PeFile::parse(data) {
            Err(message) => {
                readable = false;
                why = message;
            }
            Ok(pe) => {
                arch = pe.arch.clone();
                timestamp = pe.timestamp;
                let imports = pe.imports();
                api_dlls = imports
                    .iter()
                    .filter(|d| API_DLLS.contains(&d.as_str()))
                    .cloned()
                    .collect();
                client_dlls = imports
                    .iter()
                    .filter(|d| CLIENT_DLLS.contains(&d.as_str()))
                    .cloned()
                    .collect();
                if let Some(bind_bytes) = pe.section_bytes(BIND_SECTION) {
                    bind = true;
                    bind_size = bind_bytes.len();
                    if let Err(message) =
                        identify(&mut variant, &mut variant_why, &mut note, &pe, &bind_bytes)
                    {
                        error = message;
                    }
                }
            }
        },
    }

    let report = json!({
        "$object": "ExeReport",
        "attrs": {
            "path": {"$path": path_str},
            "arch": arch,
            "readable": readable,
            "why": why,
            "error": error,
            "api_dlls": api_dlls,
            "client_dlls": client_dlls,
            "bind": bind,
            "bind_size": bind_size,
            "variant": variant,
            "variant_why": variant_why,
            "note": note,
            "appid": 0,
            "timestamp": timestamp
        }
    });
    (report, readable)
}

fn scan_value(
    folder: &str,
    exes: Vec<Value>,
    unreadable: usize,
    api_files: Vec<Value>,
    client_files: Vec<Value>,
) -> Value {
    json!({
        "$object": "Scan",
        "attrs": {
            "folder": {"$path": folder},
            "exes": exes,
            "unreadable": unreadable,
            "api_files": api_files,
            "client_files": client_files
        }
    })
}

fn collect_glob(dir: &str, out: &mut Vec<String>) {
    let Ok(entries) = fs::read_dir(dir) else {
        return;
    };
    for entry in entries.flatten() {
        let name = entry.file_name().to_string_lossy().into_owned();
        out.push(join_path(dir, &name));
    }
}

fn collect_rglob(dir: &str, out: &mut Vec<String>) {
    let Ok(entries) = fs::read_dir(dir) else {
        return;
    };
    for entry in entries.flatten() {
        let name = entry.file_name().to_string_lossy().into_owned();
        let child = join_path(dir, &name);
        out.push(child.clone());
        let file_type = entry.file_type().ok();
        let is_dir_entry = file_type.map(|t| t.is_dir()).unwrap_or(false);
        let is_symlink = file_type.map(|t| t.is_symlink()).unwrap_or(false);
        if is_dir_entry && !is_symlink {
            collect_rglob(&child, out);
        }
    }
}

fn holds_exe(dir: &str) -> bool {
    match fs::read_dir(dir) {
        Ok(entries) => entries.flatten().any(|entry| {
            entry
                .file_name()
                .to_string_lossy()
                .to_lowercase()
                .ends_with(".exe")
        }),
        Err(_) => false,
    }
}

fn take_dir(dir: &str, found: &mut BTreeMap<String, String>, wanted: &HashSet<String>) {
    let Ok(entries) = fs::read_dir(dir) else {
        return;
    };
    let mut names: Vec<String> = entries
        .flatten()
        .map(|entry| entry.file_name().to_string_lossy().into_owned())
        .collect();
    names.sort_by_key(|name| name.to_lowercase());
    for name in names {
        let path = join_path(dir, &name);
        if !is_file(&path) || !wanted.contains(&name.to_lowercase()) {
            continue;
        }
        if path_parts_last2(&path)
            .iter()
            .any(|part| part == "steam_settings")
        {
            continue;
        }
        let key = path.to_lowercase();
        found.entry(key).or_insert(path);
    }
}

fn walk_dir(
    dir: &str,
    is_root: bool,
    found: &mut BTreeMap<String, String>,
    wanted: &HashSet<String>,
) {
    let Ok(entries) = fs::read_dir(dir) else {
        return;
    };
    let mut dirnames = Vec::new();
    let mut filenames = Vec::new();
    for entry in entries.flatten() {
        let name = entry.file_name().to_string_lossy().into_owned();
        let is_dir_entry = entry
            .file_type()
            .map(|file_type| file_type.is_dir())
            .unwrap_or(false);
        if is_dir_entry {
            dirnames.push(name);
        } else {
            filenames.push(name);
        }
    }
    if !is_root {
        if filenames
            .iter()
            .any(|name| name.to_lowercase().ends_with(".exe"))
        {
            return;
        }
        dirnames.sort_by_key(|name| name.to_lowercase());
        dirnames.retain(|name| name.to_lowercase() != "steam_settings");
    }
    take_dir(dir, found, wanted);
    for name in dirnames {
        let child = join_path(dir, &name);
        walk_dir(&child, false, found, wanted);
    }
}

fn steam_dlls_paths(root: &str, wanted: &HashSet<String>) -> Vec<String> {
    let mut found: BTreeMap<String, String> = BTreeMap::new();
    take_dir(root, &mut found, wanted);
    if holds_exe(root) {
        walk_dir(root, true, &mut found, wanted);
    }
    found.into_values().collect()
}

fn hash_set(names: &[&str]) -> HashSet<String> {
    names.iter().map(|name| name.to_string()).collect()
}

/// Port of `steam_dlls` (`prep.py:108`).
pub fn steam_dlls(game_dir: Value, names: Value) -> Result<Vec<PathBuf>, String> {
    let root = py_path_str(&path_text(&game_dir)?);
    let wanted = names_set(&names)?;
    let found = steam_dlls_paths(&root, &wanted);
    Ok(found.into_iter().map(PathBuf::from).collect())
}

/// Port of `parse_pattern` (`prep.py:179`).
pub fn parse_pattern(text: String) -> Result<Value, String> {
    let (value, mask) = parse_pattern_bytes(&text)?;
    Ok(json!({
        "$tuple": [
            {"$bytes": value},
            {"$bytes": mask}
        ]
    }))
}

/// Port of `find_pattern` (`prep.py:204`).
///
/// `start` defaults to `0` in the source.
pub fn find_pattern(data: Vec<u8>, pattern: String, start: i64) -> Result<i64, String> {
    find_pattern_bytes(&data, &pattern, start)
}

/// Port of `steam_xor` (`prep.py:263`).
///
/// `key` defaults to `0` in the source.
pub fn steam_xor(data: Vec<u8>, key: i64) -> Result<Vec<u8>, String> {
    let mut out = data;
    steam_xor_in_place(&mut out, key)?;
    Ok(out)
}

fn load_pe(path: &str) -> Result<PeFile, String> {
    match fs::read(path) {
        Ok(data) => PeFile::parse(data).map_err(|message| format!("prep.PeError: {}", message)),
        Err(err) => {
            let (class, message) = os_error_text(&err, path);
            Err(format!("{}: {}", class, message))
        }
    }
}

/// Port of `proxy_target` (`prep.py:689`).
pub fn proxy_target(exe: Value) -> Result<String, String> {
    let pe = if let Value::Object(object) = &exe {
        if object.len() == 2 && object.get("$object").and_then(Value::as_str) == Some("PeFile") {
            match object.get("attrs") {
                Some(Value::Object(attrs)) => PeFile::from_attrs(attrs)?,
                _ => return Err(type_error_path(&exe)),
            }
        } else {
            let path = py_path_str(&path_text(&exe)?);
            load_pe(&path)?
        }
    } else {
        let path = py_path_str(&path_text(&exe)?);
        load_pe(&path)?
    };
    let dlls = pe.imports();
    for name in PROXY_NAMES {
        if dlls.iter().any(|dll| dll.as_str() == name) {
            return Ok(name.to_string());
        }
    }
    let found = if dlls.is_empty() {
        "nothing at all".to_string()
    } else {
        dlls.join(", ")
    };
    let tail = format!(
        "be loaded through one of them -- this executable imports {}",
        found
    );
    let message = format!(
        "imports neither {} nor {}, and a proxy can only {}",
        "winmm.dll", "version.dll", tail
    );
    Err(format!("prep.PeError: {}", message))
}

/// Port of `scan_exe` (`prep.py:791`).
pub fn scan_exe(path: PathBuf) -> Result<Value, String> {
    let path_str = py_path_str(&path.to_string_lossy());
    Ok(scan_exe_report(&path_str).0)
}

/// Port of `scan` (`prep.py:1005`).
///
/// `recursive` defaults to `True` in the source.
pub fn scan(folder: Value, recursive: bool) -> Result<Value, String> {
    let folder_text = path_text(&folder)?;
    let root = expanduser(&py_path_str(&folder_text))?;
    let mut exes = Vec::new();
    let mut unreadable = 0usize;

    if is_file(&root) {
        if path_suffix(&root).to_lowercase() == ".exe" {
            let (report, readable) = scan_exe_report(&root);
            if !readable {
                unreadable += 1;
            }
            exes.push(report);
        }
        return Ok(scan_value(&root, exes, unreadable, Vec::new(), Vec::new()));
    }
    if !is_dir(&root) {
        return Ok(scan_value(&root, exes, unreadable, Vec::new(), Vec::new()));
    }

    let mut paths = Vec::new();
    if recursive {
        collect_rglob(&root, &mut paths);
    } else {
        collect_glob(&root, &mut paths);
    }
    paths.sort_by_key(|path| path.to_lowercase());
    for path in paths {
        if is_dir(&path) || path_suffix(&path).to_lowercase() != ".exe" {
            continue;
        }
        let (report, readable) = scan_exe_report(&path);
        if !readable {
            unreadable += 1;
        }
        exes.push(report);
    }

    let mut api_files = Vec::new();
    let mut client_files = Vec::new();
    if recursive {
        let api = steam_dlls_paths(&root, &hash_set(&API_DLLS));
        api_files = api.into_iter().map(|path| json!({"$path": path})).collect();
        let client = steam_dlls_paths(&root, &hash_set(&CLIENT_DLLS));
        client_files = client
            .into_iter()
            .map(|path| json!({"$path": path}))
            .collect();
    }
    Ok(scan_value(&root, exes, unreadable, api_files, client_files))
}

fn scan_attrs_all(scan: &Value) -> Result<Map<String, Value>, String> {
    scan.get("attrs")
        .and_then(Value::as_object)
        .cloned()
        .ok_or_else(|| "AttributeError: 'dict' object has no attribute 'verdict'".to_string())
}

fn attr_list<'a>(attrs: &'a Map<String, Value>, name: &str) -> &'a [Value] {
    attrs
        .get(name)
        .and_then(Value::as_array)
        .map(Vec::as_slice)
        .unwrap_or_default()
}

fn path_of(value: &Value) -> String {
    match value {
        Value::String(text) => py_path_str(text),
        Value::Object(map) => match map.get("$path") {
            Some(Value::String(text)) => py_path_str(text),
            _ => String::new(),
        },
        _ => String::new(),
    }
}

fn exe_attr_flag(exe: &Value, name: &str) -> bool {
    exe.get("attrs")
        .and_then(Value::as_object)
        .and_then(|attrs| attrs.get(name))
        .map(|value| match value {
            Value::Bool(flag) => *flag,
            Value::String(text) => !text.is_empty(),
            Value::Array(items) => !items.is_empty(),
            Value::Number(n) => n.as_i64().unwrap_or(0) != 0,
            Value::Null => false,
            Value::Object(map) => !map.is_empty(),
        })
        .unwrap_or(false)
}

fn exe_attr_text(exe: &Value, name: &str) -> String {
    exe.get("attrs")
        .and_then(Value::as_object)
        .and_then(|attrs| attrs.get(name))
        .and_then(Value::as_str)
        .unwrap_or_default()
        .to_string()
}

fn exe_attr_names(exe: &Value, name: &str) -> Vec<String> {
    exe.get("attrs")
        .and_then(Value::as_object)
        .and_then(|attrs| attrs.get(name))
        .and_then(Value::as_array)
        .map(|items| {
            items
                .iter()
                .filter_map(|item| item.as_str().map(str::to_string))
                .collect()
        })
        .unwrap_or_default()
}

fn exe_describe(exe: &Value) -> String {
    let path = path_of(
        exe.get("attrs")
            .and_then(Value::as_object)
            .and_then(|attrs| attrs.get("path"))
            .unwrap_or(&Value::Null),
    );
    let name = path.rsplit('\\').next().unwrap_or(&path).to_string();
    let readable = exe
        .get("attrs")
        .and_then(Value::as_object)
        .and_then(|attrs| attrs.get("readable"))
        .map(Value::is_boolean)
        .map(|_| {
            exe.get("attrs")
                .and_then(Value::as_object)
                .and_then(|attrs| attrs.get("readable"))
                .and_then(Value::as_bool)
                .unwrap_or(true)
        })
        .unwrap_or(true);
    if !readable {
        return format!("{name}: not a readable PE -- {}", exe_attr_text(exe, "why"));
    }
    let error = exe_attr_text(exe, "error");
    if !error.is_empty() {
        return format!(
            "{name} ({}): analysis failed -- {error}",
            exe_attr_text(exe, "arch")
        );
    }
    let mut bits = vec![format!("{name} ({})", exe_attr_text(exe, "arch"))];
    let variant = exe_attr_text(exe, "variant");
    if !variant.is_empty() {
        bits.push(format!(
            "SteamStub {variant} -- {}",
            exe_attr_text(exe, "variant_why")
        ));
    }
    let api = exe_attr_names(exe, "api_dlls");
    if !api.is_empty() {
        bits.push(format!("imports {}", api.join(", ")));
    }
    let client = exe_attr_names(exe, "client_dlls");
    if !client.is_empty() {
        bits.push(format!(
            "imports {}, which needs the emulated client rather than an API DLL swap",
            client.join(", ")
        ));
    }
    let note = exe_attr_text(exe, "note");
    if !note.is_empty() {
        bits.push(note);
    }
    let needs_nothing =
        variant.is_empty() && api.is_empty() && client.is_empty() && error.is_empty();
    if needs_nothing && !exe_attr_text(exe, "note").is_empty() {
        // note already added
    } else if needs_nothing {
        bits.push("nothing needed".to_string());
    }
    bits.join("; ")
}

fn scan_facts(
    scan: &Value,
) -> Result<
    (
        Vec<String>,
        bool,
        bool,
        bool,
        bool,
        usize,
        Vec<String>,
        Vec<String>,
        Vec<String>,
    ),
    String,
> {
    let attrs = scan_attrs_all(scan)?;
    let exes = attr_list(&attrs, "exes");
    let api_files = attr_list(&attrs, "api_files");
    let client_files = attr_list(&attrs, "client_files");
    let mut packed = Vec::new();
    let mut needs_api = false;
    let mut needs_client = false;
    let mut bind_only = 0usize;
    for exe in exes {
        if !exe_attr_text(exe, "variant").is_empty() {
            packed.push(exe_attr_text(exe, "path"));
        }
        if !exe_attr_names(exe, "api_dlls").is_empty() {
            needs_api = true;
        }
        if !exe_attr_names(exe, "client_dlls").is_empty() {
            needs_client = true;
        }
        let bind = exe
            .get("attrs")
            .and_then(Value::as_object)
            .and_then(|a| a.get("bind"))
            .is_some_and(Value::is_boolean)
            && exe
                .get("attrs")
                .and_then(Value::as_object)
                .and_then(|a| a.get("bind"))
                .and_then(Value::as_bool)
                .unwrap_or(false);
        if bind && exe_attr_text(exe, "variant").is_empty() {
            bind_only += 1;
        }
    }
    let api: Vec<String> = api_files.iter().map(path_of).collect();
    let client: Vec<String> = client_files.iter().map(path_of).collect();
    let wants_api = needs_api || !api.is_empty();
    let wants_client = needs_client || !client.is_empty();
    let loaded = !api.is_empty() && !needs_api;
    let unreadable = attrs.get("unreadable").and_then(Value::as_i64).unwrap_or(0) as usize;
    Ok((
        packed,
        wants_api,
        wants_client,
        needs_api,
        needs_client,
        unreadable,
        api,
        client,
        vec![loaded.to_string()],
    ))
}

/// Port of `Scan.verdict` (`prep.py:953`).
pub fn scan_verdict(scan: &Value) -> Result<String, String> {
    let attrs = scan_attrs_all(scan)?;
    let exes = attr_list(&attrs, "exes");
    let api_files = attr_list(&attrs, "api_files");
    let client_files = attr_list(&attrs, "client_files");
    if exes.is_empty() && api_files.is_empty() && client_files.is_empty() {
        return Ok("no executables".to_string());
    }
    let packed = exes
        .iter()
        .any(|exe| !exe_attr_text(exe, "variant").is_empty());
    let needs_api = exes
        .iter()
        .any(|exe| !exe_attr_names(exe, "api_dlls").is_empty());
    let needs_client = exes
        .iter()
        .any(|exe| !exe_attr_names(exe, "client_dlls").is_empty());
    let wants_api = needs_api || !api_files.is_empty();
    let wants_client = needs_client || !client_files.is_empty();
    let loaded = if !api_files.is_empty() && !needs_api {
        ", loaded by name"
    } else {
        ""
    };
    Ok(match (packed, wants_api, wants_client) {
        (true, true, true) => format!("steamless and both emulators{loaded}"),
        (true, true, false) => format!("steamless and an api emulator{loaded}"),
        (true, false, true) => "steamless and a steamclient emulator".to_string(),
        (true, false, false) => "steamless".to_string(),
        (false, true, true) => format!("an api emulator and a steamclient emulator{loaded}"),
        (false, true, false) => format!("an api emulator{loaded}"),
        (false, false, true) => "a steamclient emulator".to_string(),
        (false, false, false) => "nothing".to_string(),
    })
}

/// Port of `Scan.describe` (`prep.py:965`).
pub fn scan_describe(scan: &Value) -> Result<String, String> {
    let attrs = scan_attrs_all(scan)?;
    let folder = path_of(attrs.get("folder").unwrap_or(&Value::Null));
    let exes = attr_list(&attrs, "exes");
    let unreadable = attrs.get("unreadable").and_then(Value::as_i64).unwrap_or(0);
    let verdict = scan_verdict(scan)?;
    let mut lines = vec![format!(
        "{folder}: {} executable(s), {unreadable} unreadable -- {verdict}",
        exes.len()
    )];
    for exe in exes {
        lines.push(format!("  {}", exe_describe(exe)));
    }
    let api_files = attr_list(&attrs, "api_files");
    let client_files = attr_list(&attrs, "client_files");
    let needs_api = exes
        .iter()
        .any(|exe| !exe_attr_names(exe, "api_dlls").is_empty());
    let needs_client = exes
        .iter()
        .any(|exe| !exe_attr_names(exe, "client_dlls").is_empty());
    let relative = |path: &str| -> String {
        let base = folder.trim_end_matches('\\');
        path.trim_start_matches(base)
            .trim_start_matches('\\')
            .replace('/', "\\")
    };
    let loaded = !api_files.is_empty() && !needs_api;
    if loaded {
        lines.push(
            "  a Steamworks API is present and no executable imports it, so something loads it by name:"
                .to_string(),
        );
        for path in api_files {
            lines.push(format!("    {}", relative(&path_of(path))));
        }
        lines.push(
            "  that is what a Mono game using Steamworks.NET does -- it P/Invokes the DLL out of Game_Data/Plugins/, which is not a PE import. Treat this as needing the emulator, and as evidence rather than proof."
                .to_string(),
        );
    }
    if !client_files.is_empty() && !needs_client {
        lines.push("  an emulated steamclient is present and nothing imports it:".to_string());
        for path in client_files {
            lines.push(format!("    {}", relative(&path_of(path))));
        }
    }
    if unreadable != 0 {
        lines.push(format!(
            "  {unreadable} file(s) could not be read as PE; a packed binary that will not parse is still a packed binary, so this is not a clean result"
        ));
    }
    let bind_only = exes
        .iter()
        .filter(|exe| {
            exe.get("attrs")
                .and_then(Value::as_object)
                .and_then(|a| a.get("bind"))
                .and_then(Value::as_bool)
                .unwrap_or(false)
                && exe_attr_text(exe, "variant").is_empty()
        })
        .count();
    if bind_only != 0 {
        lines.push(format!(
            "  {bind_only} file(s) carry a .bind section that is not SteamStub; noted, not acted on"
        ));
    }
    Ok(lines.join("\n"))
}
