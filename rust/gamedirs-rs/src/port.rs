//! The Rust port of `gamedirs.py`.
//!
//! Replace each `unimplemented!` with the port of the source function. Return `Err` where
//! the source throws or raises: the caller gets an error there too. After changing a
//! signature, run `rust-anything refresh` to regenerate the bindings. `rust-anything diff` checks
//! behavior against what the source recorded.

#![forbid(unsafe_code)]

use serde_json::Value;
use std::collections::HashSet;
use std::fs;
use std::io::Read;
use std::path::Path;

/// Port of `read_list` (`gamedirs.py:47`).
pub fn read_list(path: Value) -> Result<Vec<Listed>, String> {
    let raw = path_text(&path)?;
    let normal = py_path_str(&raw);
    let (text, origin) = if normal == "-" {
        let mut text = String::new();
        std::io::stdin()
            .read_to_string(&mut text)
            .map_err(|e| format!("SystemExit: cannot read standard input: {e}"))?;
        (text, "standard input".to_string())
    } else {
        let p = py_path_str(&expand_user(&normal));
        let bytes = fs::read(&p).map_err(|e| {
            format!(
                "SystemExit: cannot read the list {}: {}",
                p,
                os_error_text(&e)
            )
        })?;
        (String::from_utf8_lossy(&bytes).into_owned(), p)
    };

    let mut out = Vec::new();
    let mut seen = HashSet::new();
    for (index, raw) in py_splitlines(&text).into_iter().enumerate() {
        let number = index + 1;
        let mut line = py_strip(raw).to_string();
        if line.is_empty() || line.starts_with('#') {
            continue;
        }
        if line.contains(' ') {
            let head = line.split_once('#').map(|(head, _)| head).unwrap_or(&line);
            line = py_strip(head).to_string();
            if line.is_empty() {
                continue;
            }
        }
        let key = path_key(&line);
        if !seen.insert(key) {
            out.push(listed(py_path_str(&line), format!("{origin}:{number}")));
            continue;
        }
        let shown = py_path_str(&expand_user(&py_path_str(&line)));
        out.push(listed(shown, format!("{origin}:{number}")));
    }
    Ok(out)
}

/// Port of `under` (`gamedirs.py:88`).
pub fn under(root: Value) -> Result<Vec<Listed>, String> {
    let raw = path_text(&root)?;
    let base = py_path_str(&expand_user(&py_path_str(&raw)));
    let path = Path::new(&base);
    if !path.is_dir() {
        return Err(format!("SystemExit: {base} is not a directory"));
    }
    let mut found = Vec::new();
    walk(path, &base, &base, &mut found);
    Ok(found)
}

fn walk(dir: &Path, shown: &str, origin: &str, found: &mut Vec<Listed>) {
    let entries = match fs::read_dir(dir) {
        Ok(entries) => entries,
        Err(_) => return,
    };
    let mut files = Vec::new();
    let mut dirs = Vec::new();
    for entry in entries.flatten() {
        let name = entry.file_name().to_string_lossy().into_owned();
        let meta = match entry.metadata() {
            Ok(meta) => meta,
            Err(_) => continue,
        };
        if meta.is_dir() {
            dirs.push((name, entry.path()));
        } else {
            files.push(name);
        }
    }
    if files
        .iter()
        .any(|name| name.to_lowercase().ends_with(".exe"))
    {
        found.push(listed(shown.to_string(), origin.to_string()));
        return;
    }
    dirs.sort_by_key(|(name, _)| name.to_lowercase());
    for (name, path) in dirs {
        let link = fs::symlink_metadata(&path)
            .map(|meta| meta.file_type().is_symlink())
            .unwrap_or(false);
        if link {
            continue;
        }
        let child = py_path_str(&join_text(shown, &name));
        walk(&path, &child, origin, found);
    }
}

pub struct Listed {
    pub path: String,
    pub origin: String,
}

fn listed(path: String, origin: String) -> Listed {
    Listed { path, origin }
}

fn path_text(value: &Value) -> Result<String, String> {
    match value {
        Value::String(text) => Ok(text.clone()),
        Value::Object(map) => match map.get("$path") {
            Some(inner) => Ok(path_inner(inner)),
            None => Err(type_error(value)),
        },
        _ => Err(type_error(value)),
    }
}

fn path_inner(value: &Value) -> String {
    match value {
        Value::String(text) => text.clone(),
        Value::Object(map) => match map.get("$bytes").and_then(Value::as_array) {
            Some(items) => {
                let bytes: Vec<u8> = items
                    .iter()
                    .filter_map(Value::as_u64)
                    .map(|byte| byte as u8)
                    .collect();
                String::from_utf8_lossy(&bytes).into_owned()
            }
            None => String::new(),
        },
        _ => String::new(),
    }
}

fn type_error(value: &Value) -> String {
    let name = match value {
        Value::Null => "NoneType",
        Value::Bool(_) => "bool",
        Value::Number(number) if number.is_f64() => "float",
        Value::Number(_) => "int",
        Value::String(_) => "str",
        Value::Array(_) => "list",
        Value::Object(_) => "dict",
    };
    format!(
        "TypeError: argument should be a str or an os.PathLike object where __fspath__ returns a str, not '{name}'"
    )
}

fn py_splitlines(text: &str) -> Vec<&str> {
    let mut out = Vec::new();
    let mut start = 0;
    let mut chars = text.char_indices().peekable();
    while let Some((index, c)) = chars.next() {
        let line_break = matches!(
            c,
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
        if line_break {
            out.push(&text[start..index]);
            let mut end = index + c.len_utf8();
            if c == '\r'
                && let Some(&(next_index, '\n')) = chars.peek()
            {
                chars.next();
                end = next_index + 1;
            }
            start = end;
        }
    }
    if start < text.len() {
        out.push(&text[start..]);
    }
    out
}

fn py_strip(text: &str) -> &str {
    text.trim_matches(py_space)
}

fn py_space(c: char) -> bool {
    c.is_whitespace() || matches!(c, '\u{1c}'..='\u{1f}')
}

fn os_error_text(error: &std::io::Error) -> String {
    format!("{error}")
}

#[cfg(windows)]
fn py_path_str(text: &str) -> String {
    win_path(text)
}

#[cfg(not(windows))]
fn py_path_str(text: &str) -> String {
    posix_path(text)
}

#[cfg(windows)]
fn win_basename(text: &str) -> String {
    let trimmed = text.trim_end_matches(['\\', '/']);
    match trimmed.rfind(['\\', '/']) {
        Some(index) => trimmed[index + 1..].to_string(),
        None => trimmed.to_string(),
    }
}

#[cfg(windows)]
fn win_dirname(text: &str) -> String {
    let trimmed = text.trim_end_matches(['\\', '/']);
    if trimmed.len() == 2 && trimmed.as_bytes()[1] == b':' {
        return format!("{trimmed}\\");
    }
    match trimmed.rfind(['\\', '/']) {
        Some(0) => "\\".to_string(),
        Some(index) if index == 2 && trimmed.as_bytes()[1] == b':' => trimmed[..=index].to_string(),
        Some(index) => trimmed[..index].to_string(),
        None => String::new(),
    }
}

#[cfg(windows)]
fn expand_user(text: &str) -> String {
    let Some(rest) = text.strip_prefix('~') else {
        return text.to_string();
    };
    let mut i = 1usize;
    for (offset, ch) in rest.char_indices() {
        if ch == '\\' || ch == '/' {
            break;
        }
        i = 1 + offset + ch.len_utf8();
    }
    let mut userhome = match std::env::var("USERPROFILE") {
        Ok(profile) if !profile.is_empty() => profile,
        _ => {
            let drive = std::env::var("HOMEDRIVE").unwrap_or_default();
            let Ok(home) = std::env::var("HOMEPATH") else {
                return text.to_string();
            };
            if drive.is_empty() && home.is_empty() {
                return text.to_string();
            }
            if !drive.is_empty() && !home.is_empty() && !home.starts_with(['\\', '/']) {
                format!("{drive}\\{home}")
            } else {
                format!("{drive}{home}")
            }
        }
    };
    if i > 1 {
        let target = &text[1..i];
        let current = std::env::var("USERNAME").ok();
        if current.as_deref() != Some(target) {
            if current.as_deref() != Some(win_basename(&userhome).as_str()) {
                return text.to_string();
            }
            let parent = win_dirname(&userhome);
            userhome = if parent.is_empty() {
                target.to_string()
            } else {
                format!("{parent}\\{target}")
            };
        }
    }
    format!("{userhome}{}", &text[i..])
}

#[cfg(not(windows))]
fn expand_user(text: &str) -> String {
    let Some(rest) = text.strip_prefix('~') else {
        return text.to_string();
    };
    let (user, tail) = match rest.find('/') {
        Some(index) => (&rest[..index], &rest[index..]),
        None => (rest, ""),
    };
    if user.is_empty() {
        if let Ok(home) = std::env::var("HOME") {
            if !home.is_empty() {
                return format!("{home}{tail}");
            }
        }
        return text.to_string();
    }
    if let Ok(passwd) = fs::read_to_string("/etc/passwd") {
        for line in passwd.lines() {
            let fields: Vec<&str> = line.split(':').collect();
            if fields.len() >= 6 && fields[0] == user {
                return format!("{}{tail}", fields[5]);
            }
        }
    }
    text.to_string()
}

fn join_text(base: &str, name: &str) -> String {
    format!("{base}{}{name}", std::path::MAIN_SEPARATOR)
}

#[cfg(windows)]
fn win_path(text: &str) -> String {
    let text = text.replace('/', "\\");
    if text.is_empty() {
        return ".".to_string();
    }
    let mut rest = text.as_str();
    let mut anchor = String::new();
    let mut rooted = false;
    if rest.starts_with("\\\\?\\") || rest.starts_with("\\\\.\\") {
        anchor = rest[..4].to_string();
        rest = &rest[4..];
    } else if let Some(after) = rest.strip_prefix("\\\\") {
        let mut parts = after.splitn(3, '\\');
        let server = parts.next().unwrap_or("");
        let share = parts.next().unwrap_or("");
        if !server.is_empty() && !share.is_empty() {
            anchor = format!("\\\\{server}\\{share}");
            rest = parts.next().unwrap_or("");
            rooted = true;
        } else {
            anchor = "\\\\".to_string();
            rest = after;
            rooted = true;
        }
    }
    if anchor.is_empty() {
        let bytes = rest.as_bytes();
        if bytes.len() >= 2 && bytes[1] == b':' && bytes[0].is_ascii_alphabetic() {
            anchor = rest[..2].to_string();
            rest = &rest[2..];
            rooted = rest.starts_with('\\');
        } else if rest.starts_with('\\') {
            rooted = true;
        }
    }
    let mut parts: Vec<&str> = Vec::new();
    for part in rest.split('\\') {
        match part {
            "" | "." => {}
            ".." => parts.push(".."),
            other => parts.push(other),
        }
    }
    let unc = anchor.starts_with("\\\\")
        && !anchor.starts_with("\\\\?\\")
        && !anchor.starts_with("\\\\.\\");
    let mut out = anchor;
    if rooted && !unc {
        out.push('\\');
    }
    if unc && !parts.is_empty() {
        out.push('\\');
    }
    out.push_str(&parts.join("\\"));
    if out.is_empty() { ".".to_string() } else { out }
}

#[cfg(not(windows))]
fn posix_path(text: &str) -> String {
    if text.is_empty() {
        return ".".to_string();
    }
    let rooted = text.starts_with('/');
    let double = text.starts_with("//") && !text.starts_with("///");
    let mut parts: Vec<&str> = Vec::new();
    for part in text.split('/') {
        match part {
            "" | "." => {}
            ".." => parts.push(".."),
            other => parts.push(other),
        }
    }
    let mut out = String::new();
    if double {
        out.push('/');
    }
    if rooted {
        out.push('/');
    }
    out.push_str(&parts.join("/"));
    if out.is_empty() { "/".to_string() } else { out }
}

fn path_key(text: &str) -> String {
    path_normcase(&path_normpath(text))
}

#[cfg(windows)]
fn path_normcase(text: &str) -> String {
    text.replace('/', "\\").to_lowercase()
}

#[cfg(not(windows))]
fn path_normcase(text: &str) -> String {
    text.to_string()
}

#[cfg(windows)]
fn path_normpath(text: &str) -> String {
    let text = text.replace('/', "\\");
    if text.is_empty() {
        return ".".to_string();
    }
    if text.starts_with("\\\\?\\") {
        return text;
    }
    let mut rest = text.as_str();
    let mut prefix = String::new();
    let mut rooted = false;
    if let Some(after) = rest.strip_prefix("\\\\") {
        let mut parts = after.splitn(3, '\\');
        let server = parts.next().unwrap_or("");
        let share = parts.next().unwrap_or("");
        prefix = if server.is_empty() || share.is_empty() {
            "\\\\".to_string()
        } else {
            format!("\\\\{server}\\{share}")
        };
        rest = parts.next().unwrap_or("");
        rooted = true;
    } else {
        let bytes = rest.as_bytes();
        if bytes.len() >= 2 && bytes[1] == b':' && bytes[0].is_ascii_alphabetic() {
            prefix = rest[..2].to_string();
            rest = &rest[2..];
            rooted = rest.starts_with('\\');
        } else if rest.starts_with('\\') {
            rooted = true;
        }
    }
    let mut parts: Vec<&str> = Vec::new();
    for part in rest.split('\\') {
        match part {
            "" | "." => {}
            ".." => {
                if parts.last().is_some_and(|last| *last != "..") {
                    parts.pop();
                } else if !rooted {
                    parts.push("..");
                }
            }
            other => parts.push(other),
        }
    }
    let mut out = prefix;
    if rooted {
        out.push('\\');
    }
    out.push_str(&parts.join("\\"));
    if out.is_empty() { ".".to_string() } else { out }
}

#[cfg(not(windows))]
fn path_normpath(text: &str) -> String {
    posix_path(text)
}
