use serde_json::Value;
use std::fs;

#[rustfmt::skip]
pub(crate) fn path_arg(value: &Value) -> Result<Option<String>, String> {
    match value {
        Value::Null | Value::Bool(false) => Ok(None),
        Value::Bool(true) => Err(type_error("bool")),
        Value::Number(n) => if n.as_f64() == Some(0.0) { Ok(None) } else if n.is_i64() || n.is_u64() { Err(type_error("int")) } else { Err(type_error("float")) },
        Value::String(t) if t.is_empty() => Ok(None),
        Value::String(t) => Ok(Some(t.clone())),
        Value::Array(a) if a.is_empty() => Ok(None),
        Value::Array(_) => Err(type_error("list")),
        Value::Object(m) if m.is_empty() => Ok(None),
        Value::Object(m) => match m.get("$path") {
            Some(Value::String(t)) => Ok(Some(t.clone())),
            Some(Value::Object(b)) => {
                let raw: Vec<u8> = b.get("$bytes").and_then(Value::as_array).map(|a| a.iter().filter_map(Value::as_u64).map(|x| x as u8).collect()).unwrap_or_default();
                Ok(Some(String::from_utf8_lossy(&raw).into_owned()))
            }
            Some(other) => Ok(Some(other.as_str().unwrap_or_default().to_string())),
            None => Err(type_error("dict")),
        },
    }
}

pub(crate) fn type_error(kind: &str) -> String {
    format!(
        "TypeError: argument should be a str or an os.PathLike object where __fspath__ returns a str, not '{kind}'"
    )
}

#[rustfmt::skip]
pub(crate) fn join_path(base: &str, name: &str) -> String {
    let base = py_path(base);
    let name = py_path(name);
    if name == "." { return base; }
    let base_drive = drive_of(&base);
    if let Some(drive) = drive_of(&name) {
        let rest = &name[drive.len()..];
        if base_drive == Some(drive) {
            if rest.starts_with('\\') { return py_path(&format!("{drive}{rest}")); }
            let tail = &base[drive.len()..];
            if tail.is_empty() { return py_path(&format!("{drive}{rest}")); }
            return py_path(&format!("{base}\\{rest}"));
        }
        return name;
    }
    if name.starts_with('\\') { return match base_drive { Some(drive) => py_path(&format!("{drive}{name}")), None => name }; }
    if base == "." { return name; }
    if (base.len() == 2 && drive_of(&base).is_some()) || base.ends_with('\\') { return py_path(&format!("{base}{name}")); }
    py_path(&format!("{base}\\{name}"))
}

pub(crate) fn drive_of(text: &str) -> Option<&str> {
    let mut chars = text.char_indices();
    let (_, first) = chars.next()?;
    let (colon, second) = chars.next()?;
    let bmp = (first as u32) <= 0xFFFF;
    if bmp && second == ':' && first != '\\' && first != '/' {
        Some(&text[..=colon])
    } else {
        None
    }
}

pub(crate) fn py_path(text: &str) -> String {
    #[cfg(windows)]
    {
        win_path(text)
    }
    #[cfg(not(windows))]
    {
        posix_path(text)
    }
}

#[rustfmt::skip]
#[cfg(windows)]
fn win_path(text: &str) -> String {
    let text = text.replace('/', "\\");
    if text.is_empty() { return ".".into(); }
    let mut rest = text.as_str();
    let mut anchor = String::new();
    let mut rooted = false;
    if rest.starts_with("\\\\?\\") || rest.starts_with("\\\\.\\") { anchor = rest[..4].into(); rest = &rest[4..]; }
    else if let Some(after) = rest.strip_prefix("\\\\") {
        let mut parts = after.splitn(3, '\\');
        let server = parts.next().unwrap_or("");
        let share = parts.next().unwrap_or("");
        if !server.is_empty() && !share.is_empty() { anchor = format!("\\\\{server}\\{share}"); rest = parts.next().unwrap_or(""); rooted = true; }
        else { anchor = "\\\\".into(); rest = after; rooted = true; }
    }
    if anchor.is_empty() {
        let bytes = rest.as_bytes();
        if bytes.len() >= 2 && bytes[1] == b':' && bytes[0].is_ascii_alphabetic() { anchor = rest[..2].into(); rest = &rest[2..]; rooted = rest.starts_with('\\'); }
        else if rest.starts_with('\\') { rooted = true; }
    }
    let mut parts: Vec<&str> = Vec::new();
    for part in rest.split('\\') { match part { "" | "." => {} ".." => parts.push(".."), other => parts.push(other) } }
    let unc = anchor.starts_with("\\\\") && !anchor.starts_with("\\\\?\\") && !anchor.starts_with("\\\\.\\");
    let mut out = anchor;
    if rooted && !unc { out.push('\\'); }
    if unc && !parts.is_empty() { out.push('\\'); }
    out.push_str(&parts.join("\\"));
    if out.is_empty() { ".".into() } else { out }
}

#[rustfmt::skip]
#[cfg(not(windows))]
fn posix_path(text: &str) -> String {
    if text.is_empty() { return ".".into(); }
    let rooted = text.starts_with('/');
    let double = text.starts_with("//") && !text.starts_with("///");
    let mut parts: Vec<&str> = Vec::new();
    for part in text.split('/') { match part { "" | "." => {} ".." => parts.push(".."), other => parts.push(other) } }
    let mut out = String::new();
    if double { out.push('/'); }
    if rooted { out.push('/'); }
    out.push_str(&parts.join("/"));
    if out.is_empty() { "/".into() } else { out }
}

pub(crate) fn is_file(path: &str) -> bool {
    fs::metadata(path)
        .map(|meta| meta.is_file())
        .unwrap_or(false)
}
pub(crate) fn is_dir(path: &str) -> bool {
    fs::metadata(path)
        .map(|meta| meta.is_dir())
        .unwrap_or(false)
}

pub(crate) fn file_size(path: &str) -> Result<u64, String> {
    fs::metadata(path)
        .map(|meta| meta.len())
        .map_err(|error| os_error(&error))
}

pub(crate) fn os_error(error: &std::io::Error) -> String {
    use std::io::ErrorKind;
    let kind = match error.kind() {
        ErrorKind::NotFound => "FileNotFoundError",
        ErrorKind::PermissionDenied => "PermissionError",
        _ => "OSError",
    };
    format!("{kind}: {error}")
}

pub(crate) fn path_normcase(text: &str) -> String {
    py_path(text).to_lowercase()
}

pub(crate) fn is_fs_root(text: &str) -> bool {
    if text == "\\" {
        return true;
    }
    match drive_of(text) {
        Some(drive) => text[drive.len()..].chars().all(|ch| ch == '\\'),
        None => false,
    }
}
