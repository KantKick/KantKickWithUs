//! The Rust port of `safepath.py`.
//!
//! Containment is decided on resolved paths. The helpers here keep the
//! lexical path behaviour of `pathlib.PureWindowsPath` (`.` dropped, `..`
//! kept, separators collapsed) and resolve through the filesystem where it
//! exists, so the boundary and the refusal sentence match the source.

#![deny(unsafe_op_in_unsafe_fn)]

use serde_json::Value;
use std::fs;
use std::io::Write as _;
use std::path::{Path, PathBuf};

#[cfg(windows)]
use std::os::windows::io::FromRawHandle;

#[cfg(windows)]
// SAFETY: this is the documented Win32 `CreateFileW` signature; every call below
// passes a NUL-terminated UTF-16 path and checks the returned handle before use.
unsafe extern "system" {
    fn CreateFileW(
        file_name: *const u16,
        desired_access: u32,
        share_mode: u32,
        security_attributes: *mut core::ffi::c_void,
        creation_disposition: u32,
        flags_and_attributes: u32,
        template_file: *mut core::ffi::c_void,
    ) -> *mut core::ffi::c_void;
}

const UNSAFE_TYPE: &str =
    "argument should be a str or an os.PathLike object where __fspath__ returns a str, not ";

/// Port of `inside` (`safepath.py:81`).
pub fn inside(root: Value, candidate: Value) -> Result<bool, String> {
    let root = path_text(&root)?;
    let candidate = path_text(&candidate)?;
    let base = resolve(&root);
    let target = resolve(&join(&root, &candidate));
    Ok(target_inside(&base, &target))
}

/// Port of `why_outside` (`safepath.py:92`).
pub fn why_outside(root: Value, candidate: Value) -> Result<String, String> {
    let root = path_text(&root)?;
    let candidate = path_text(&candidate)?;
    if inside_text(&root, &candidate) {
        return Ok(String::new());
    }
    let base = resolve(&root);
    let target = resolve(&join(&root, &candidate));
    let base_text = py_path(&root);
    let cand_text = py_path(&candidate);
    let target_text = py_path(&target);
    let _ = base;
    Ok(format!(
        "{cand_text} is not inside {base_text}, and resolves to {target_text}. \
         This tool writes only inside the game directory it was given, so it will not write there."
    ))
}

/// Port of `require` (`safepath.py:107`).
pub fn require(root: Value, candidate: Value, what: String) -> Result<PathBuf, String> {
    let root = path_text(&root)?;
    let candidate = path_text(&candidate)?;
    let path = join(&root, &candidate);
    if inside_text(&root, &py_path(&path)) {
        return Ok(PathBuf::from(path));
    }
    let prefix = if what.is_empty() {
        String::new()
    } else {
        format!("refusing to write {what}: ")
    };
    let message = how_outside(&root, &candidate);
    Err(format!("Outside: {prefix}{message}"))
}

/// Port of `relative` (`safepath.py:121`).
pub fn relative(root: Value, candidate: Value) -> Result<String, String> {
    let root_text = path_text(&root)?;
    let candidate_text = path_text(&candidate)?;
    let path = require(
        Value::String(root_text.clone()),
        Value::String(candidate_text),
        String::new(),
    )?;
    let root_path = py_path(&root_text);
    let path_text_value = py_path(&path.to_string_lossy());
    let (rd, rr, rc) = parts(&root_path);
    let (pd, pr, pc) = parts(&path_text_value);
    let same = eq_drive(&rd, &pd) && rr == pr && pc.len() >= rc.len();
    if !same || !rc.iter().zip(pc.iter()).all(|(a, b)| eq_norm(a, b)) {
        return Err(format!(
            "ValueError: {} is not in the subpath of {}",
            path_text_value, root_path
        ));
    }
    let rest = pc[rc.len()..].join("/");
    Ok(if rest.is_empty() {
        ".".to_string()
    } else {
        rest
    })
}

/// Port of `copy` (`safepath.py:135`).
pub fn copy(src: Value, root: Value, target: Value) -> Result<PathBuf, String> {
    let destination = require(root, target, "a file copy".to_string())?;
    let source = source_text(&src)?;
    if source.is_empty() {
        return Err("FileNotFoundError: [Errno 2] No such file or directory: ''".to_string());
    }
    let source_py = py_path(&source);

    let meta = fs::metadata(&source_py).map_err(io_error)?;
    if meta.is_dir() {
        let source_text = py_path(&source_py);
        if source_text == "\\" || is_drive_root(Path::new(&source_py)) {
            return Err(
                "FileNotFoundError: [Errno 2] No such file or directory: '\\\\'".to_string(),
            );
        }
        return Err(format!(
            "PermissionError: [Errno 13] Permission denied: '{source_text}'"
        ));
    }
    let destination_path = if destination.is_dir() {
        match Path::new(&source_py).file_name() {
            Some(name) => destination.join(name),
            None => destination.clone(),
        }
    } else {
        destination.clone()
    };
    fs::copy(&source_py, &destination_path).map_err(io_error)?;
    Ok(destination)
}

/// Port of `makedirs` (`safepath.py:147`).
pub fn makedirs(root: Value, path: Value) -> Result<PathBuf, String> {
    let made = require(root, path, "a directory".to_string())?;
    mkdir_all(&made)?;
    Ok(made)
}

/// Port of `write_text` (`safepath.py:154`).
pub fn write_text(
    root: Value,
    path: Value,
    text: String,
    encoding: String,
) -> Result<PathBuf, String> {
    let written = require(root, path, "a generated file".to_string())?;
    let parent = parent_dir(&written);
    mkdir_all(parent)?;
    let mut file = open_for_write(&written)?;
    let bytes = encode_text(&text, &encoding)?;
    file.write_all(&bytes).map_err(io_error)?;
    Ok(written)
}

/// Port of `write_bytes` (`safepath.py:163`).
pub fn write_bytes(root: Value, path: Value, data: Vec<u8>) -> Result<PathBuf, String> {
    let written = require(root, path, "a written file".to_string())?;
    let parent = parent_dir(&written);
    mkdir_all(parent)?;
    write_file(&written, &data)?;
    Ok(written)
}

/// Port of `remove` (`safepath.py:177`).
pub fn remove(root: Value, path: Value) -> Result<bool, String> {
    let target = require(root, path, "a deletion".to_string())?;
    if fs_is_dir(&target) {
        if is_cwd(&target) {
            clear_directory(&target);
            return Err(format!(
                "PermissionError: [WinError 32] The process cannot access the file because it is being used by another process: '{}'",
                py_path(&target.to_string_lossy())
            ));
        }
        if is_drive_root(&target) {
            return Err(format!(
                "PermissionError: [WinError 5] Access is denied: '{}'",
                py_path(&target.to_string_lossy())
            ));
        }
        fs::remove_dir_all(fs_lookup(&target)).map_err(io_error)?;
        return Ok(true);
    }
    if !fs_exists(&target) {
        return Ok(false);
    }
    fs::remove_file(fs_lookup(&target)).map_err(io_error)?;
    Ok(true)
}

/// Port of `move` (`safepath.py:193`).
pub fn r#move(src: Value, root: Value, target: Value) -> Result<PathBuf, String> {
    let source = require(root.clone(), src, "a move source".to_string())?;
    let destination = require(root, target, "a move destination".to_string())?;
    if fs_is_dir(&source) {
        return Err(format!(
            "Outside: {} is a directory; safepath.move renames files only",
            py_path(&source.to_string_lossy())
        ));
    }
    fs::rename(fs_lookup(&source), fs_lookup(&destination)).map_err(io_error)?;
    Ok(destination)
}

/// Port of `tree` (`safepath.py:215`).
pub fn tree(src: Value, root: Value, target: Value) -> Result<PathBuf, String> {
    let destination = require(root, target, "a directory copy".to_string())?;
    let source = tree_source_text(&src)?;
    if source.is_empty() {
        return Err(
            "FileNotFoundError: [WinError 3] The system cannot find the path specified: ''"
                .to_string(),
        );
    }
    let source_py = py_path(&source);
    let entries = read_entries(Path::new(&source_py)).map_err(io_error)?;
    os_makedirs(&destination)?;
    let mut errors = Vec::new();
    copy_entries(Path::new(&source_py), &destination, entries, &mut errors, 0)?;
    if !errors.is_empty() {
        return Err(format!("Error: {}", errors.join("; ")));
    }
    Ok(destination)
}

fn inside_text(root: &str, candidate: &str) -> bool {
    let base = resolve(root);
    let target = resolve(&join(root, candidate));
    target_inside(&base, &target)
}

fn how_outside(root: &str, candidate: &str) -> String {
    let base = py_path(root);
    let target = py_path(&resolve(&join(root, candidate)));
    let cand = py_path(candidate);
    format!(
        "{cand} is not inside {base}, and resolves to {target}. \
         This tool writes only inside the game directory it was given, so it will not write there."
    )
}

fn target_inside(base: &str, target: &str) -> bool {
    if base.starts_with(r"\\?\") != target.starts_with(r"\\?\") {
        return false;
    }
    if eq_norm(base, target) {
        return true;
    }
    let (bd, br, bc) = parts(base);
    let (td, tr, tc) = parts(target);
    if !eq_drive(&bd, &td) || br != tr || tc.len() < bc.len() {
        return false;
    }
    bc.iter().zip(tc.iter()).all(|(a, b)| eq_norm(a, b))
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

fn source_text(value: &Value) -> Result<String, String> {
    match value {
        Value::String(text) => Ok(text.clone()),
        Value::Object(map) if map.len() == 1 => match map.get("$path") {
            Some(Value::String(text)) => Ok(py_path(text)),
            Some(Value::Array(_)) => {
                Err("TypeError: expected str, bytes or os.PathLike object, not bytes".to_string())
            }
            Some(other) => Err(format!(
                "TypeError: expected str, bytes or os.PathLike object, not {}",
                type_name(other)
            )),
            None => Err(
                "TypeError: expected str, bytes or os.PathLike object, not NoneType".to_string(),
            ),
        },
        Value::Null => {
            Err("TypeError: expected str, bytes or os.PathLike object, not NoneType".to_string())
        }
        other => Err(format!(
            "TypeError: expected str, bytes or os.PathLike object, not {}",
            type_name(other)
        )),
    }
}

fn tree_source_text(value: &Value) -> Result<String, String> {
    match value {
        Value::Null => {
            Err("TypeError: expected str, bytes or os.PathLike object, not NoneType".to_string())
        }
        Value::String(text) => Ok(text.clone()),
        Value::Object(map) if map.len() == 1 && map.contains_key("$path") => source_text(value),
        other => Err(format!(
            "TypeError: scandir: path should be string, bytes, os.PathLike or None, not {}",
            type_name(other)
        )),
    }
}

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

fn encode_text(text: &str, encoding: &str) -> Result<Vec<u8>, String> {
    let norm = encoding.trim().to_ascii_lowercase().replace('_', "-");
    match norm.as_str() {
        "utf-8" | "utf8" | "u8" | "utf" | "cp65001" => Ok(text.as_bytes().to_vec()),
        "utf-8-sig" => {
            let mut out = vec![0xEF, 0xBB, 0xBF];
            out.extend_from_slice(text.as_bytes());
            Ok(out)
        }
        "ascii" | "us-ascii" | "646" => {
            if text.is_ascii() {
                Ok(text.as_bytes().to_vec())
            } else {
                Err(
                    "UnicodeEncodeError: 'ascii' codec can't encode character in position 0: ordinal not in range(128)"
                        .to_string(),
                )
            }
        }
        "latin-1" | "latin1" | "iso-8859-1" | "iso8859-1" | "8859" | "cp819" | "latin" => {
            let mut out = Vec::with_capacity(text.len());
            for ch in text.chars() {
                let code = ch as u32;
                if code > 0xFF {
                    return Err(format!(
                        "UnicodeEncodeError: 'latin-1' codec can't encode character '{}'",
                        ch
                    ));
                }
                out.push(code as u8);
            }
            Ok(out)
        }
        "cp1252" | "windows-1252" => {
            let mut out = Vec::with_capacity(text.len());
            for ch in text.chars() {
                let code = ch as u32;
                if code <= 0x7F || (0xA0..=0xFF).contains(&code) {
                    out.push(code as u8);
                } else {
                    return Err(format!(
                        "UnicodeEncodeError: 'charmap' codec can't encode character '{}'",
                        ch
                    ));
                }
            }
            Ok(out)
        }
        "utf-16" | "utf16" => {
            let mut out = vec![0xFF, 0xFE];
            for unit in text.encode_utf16() {
                out.extend_from_slice(&unit.to_le_bytes());
            }
            Ok(out)
        }
        "utf-16-le" | "utf-16le" => {
            let mut out = Vec::new();
            for unit in text.encode_utf16() {
                out.extend_from_slice(&unit.to_le_bytes());
            }
            Ok(out)
        }
        "utf-16-be" | "utf-16be" => {
            let mut out = Vec::new();
            for unit in text.encode_utf16() {
                out.extend_from_slice(&unit.to_be_bytes());
            }
            Ok(out)
        }
        _ => Err(format!("LookupError: unknown encoding: {encoding}")),
    }
}

fn parent_dir(path: &Path) -> &Path {
    match path.parent() {
        Some(parent) if !parent.as_os_str().is_empty() => parent,
        _ => Path::new("."),
    }
}

fn write_file(path: &Path, bytes: &[u8]) -> Result<(), String> {
    let mut file = open_for_write(path)?;
    file.write_all(bytes).map_err(io_error)?;
    Ok(())
}

fn open_for_write(path: &Path) -> Result<fs::File, String> {
    if fs_is_dir(path) {
        let text = py_path(&path.to_string_lossy());
        if is_drive_root(path) {
            return Err(format!(
                "FileNotFoundError: [Errno 2] No such file or directory: '{text}'"
            ));
        }
        return Err(format!(
            "PermissionError: [Errno 13] Permission denied: '{text}'"
        ));
    }
    let target = fs_lookup(path);
    match fs::OpenOptions::new()
        .write(true)
        .create(true)
        .truncate(true)
        .open(&target)
    {
        Ok(file) => Ok(file),
        Err(error) => {
            #[cfg(windows)]
            if error.raw_os_error() == Some(123) && relative_ads_name(&target) {
                return open_relative_ads(&target).map_err(io_error);
            }
            Err(io_error(error))
        }
    }
}

#[cfg(windows)]
fn relative_ads_name(path: &Path) -> bool {
    let text = path.to_string_lossy();
    text.starts_with(':')
}

#[cfg(windows)]
fn open_relative_ads(path: &Path) -> std::io::Result<fs::File> {
    let mut wide: Vec<u16> = path.to_string_lossy().encode_utf16().collect();
    wide.push(0);
    const GENERIC_WRITE: u32 = 0x4000_0000;
    const CREATE_ALWAYS: u32 = 2;
    const FILE_ATTRIBUTE_NORMAL: u32 = 0x80;
    // SAFETY: `wide` is a NUL-terminated UTF-16 buffer that outlives the call.
    // The handle is checked against INVALID_HANDLE_VALUE before being adopted.
    let handle = unsafe {
        CreateFileW(
            wide.as_ptr(),
            GENERIC_WRITE,
            0,
            std::ptr::null_mut(),
            CREATE_ALWAYS,
            FILE_ATTRIBUTE_NORMAL,
            std::ptr::null_mut(),
        )
    };
    if handle as isize == -1 {
        return Err(std::io::Error::last_os_error());
    }
    // SAFETY: the checked handle was just returned by CreateFileW and is owned here.
    Ok(unsafe { fs::File::from_raw_handle(handle as _) })
}

fn mkdir_all(path: &Path) -> Result<(), String> {
    if fs_is_dir(path) {
        return Ok(());
    }
    if fs_exists(path) {
        return Err(format!(
            "FileExistsError: [WinError 183] Cannot create a file when that file already exists: '{}'",
            py_path(&path.to_string_lossy())
        ));
    }
    match fs::create_dir(fs_lookup(path)) {
        Ok(()) => Ok(()),
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => {
            let parent = path.parent().filter(|p| !p.as_os_str().is_empty());
            match parent {
                Some(parent) => {
                    mkdir_all(parent)?;
                    fs::create_dir(fs_lookup(path)).map_err(io_error)
                }
                None => Err(io_error(error)),
            }
        }
        Err(error) => Err(io_error(error)),
    }
}

fn os_makedirs(path: &Path) -> Result<(), String> {
    if fs_is_dir(path) {
        return Ok(());
    }
    let mut current = path;
    while current.file_name().is_none() {
        match current.parent() {
            Some(parent) if !parent.as_os_str().is_empty() => current = parent,
            _ => break,
        }
    }
    if let Some(parent) = current.parent().filter(|p| !p.as_os_str().is_empty())
        && !fs_exists(parent)
    {
        match os_makedirs(parent) {
            Ok(()) => {}
            Err(error) if error.starts_with("FileExistsError:") => {}
            Err(error) => return Err(error),
        }
    }
    match fs::create_dir(fs_lookup(current)) {
        Ok(()) => Ok(()),
        Err(_) if fs_is_dir(current) => Ok(()),
        Err(error) => Err(io_error(error)),
    }
}

fn read_entries(path: &Path) -> Result<Vec<fs::DirEntry>, std::io::Error> {
    let lookup = fs_lookup(path);
    let paths = [path.to_path_buf(), lookup];
    let mut last = None;
    for candidate in paths {
        match fs::read_dir(&candidate) {
            Ok(iter) => {
                let mut entries = Vec::new();
                for entry in iter {
                    entries.push(entry?);
                }
                return Ok(entries);
            }
            Err(error) => last = Some(error),
        }
    }
    match last {
        Some(error) => Err(error),
        None => Err(std::io::Error::other(
            "read_entries tried at least one path",
        )),
    }
}

fn copy_entries(
    source: &Path,
    destination: &Path,
    entries: Vec<fs::DirEntry>,
    errors: &mut Vec<String>,
    depth: usize,
) -> Result<(), String> {
    if depth > 496 {
        return Err("RecursionError: maximum recursion depth exceeded".to_string());
    }
    for entry in entries {
        let name = entry.file_name();
        let child_source = source.join(&name);
        let child_dest = destination.join(&name);
        let meta = match entry.metadata() {
            Ok(meta) => meta,
            Err(error) => {
                errors.push(format!(
                    "{}: {}",
                    io_class(&error),
                    py_path(&child_source.to_string_lossy())
                ));
                continue;
            }
        };
        if meta.is_dir() {
            if depth + 1 > 496 {
                return Err("RecursionError: maximum recursion depth exceeded".to_string());
            }
            let child_entries = match read_entries(&child_source) {
                Ok(entries) => entries,
                Err(error) => {
                    errors.push(format!(
                        "{}: {}",
                        io_class(&error),
                        py_path(&child_source.to_string_lossy())
                    ));
                    continue;
                }
            };
            if let Err(error) = os_makedirs(&child_dest) {
                errors.push(error);
                continue;
            }
            copy_entries(&child_source, &child_dest, child_entries, errors, depth + 1)?;
        } else if let Err(error) = fs::copy(fs_lookup(&child_source), &child_dest) {
            errors.push(format!(
                "{}: {}",
                io_class(&error),
                py_path(&child_source.to_string_lossy())
            ));
        }
    }
    Ok(())
}

fn io_error(error: std::io::Error) -> String {
    format!("{}: {}", io_class(&error), error)
}

fn io_class(error: &std::io::Error) -> &'static str {
    if let Some(code) = error.raw_os_error() {
        return match code {
            2 | 3 => "FileNotFoundError",
            5 | 32 => "PermissionError",
            183 => "FileExistsError",
            267 => "NotADirectoryError",
            _ => "OSError",
        };
    }
    match error.kind() {
        std::io::ErrorKind::NotFound => "FileNotFoundError",
        std::io::ErrorKind::PermissionDenied => "PermissionError",
        std::io::ErrorKind::AlreadyExists => "FileExistsError",
        std::io::ErrorKind::NotADirectory => "NotADirectoryError",
        _ => "OSError",
    }
}

fn is_drive_root(path: &Path) -> bool {
    let text = py_path(&path.to_string_lossy());
    let (drive, root, comps) = parts(&text);
    root && comps.is_empty() && (!drive.is_empty() || matches!(text.as_str(), "\\" | "/"))
}

fn is_cwd(path: &Path) -> bool {
    let current = cwd_text();
    eq_norm(&resolve(&path.to_string_lossy()), &resolve(&current))
}

fn clear_directory(path: &Path) {
    let Ok(entries) = fs::read_dir(path) else {
        return;
    };
    for entry in entries.flatten() {
        let name = entry.file_name().to_string_lossy().into_owned();
        if name.ends_with(' ') || name.ends_with('.') {
            if entry.metadata().map(|meta| meta.is_dir()).unwrap_or(false) {
                clear_directory(&entry.path());
            }
            continue;
        }
        let child = entry.path();
        if fs::symlink_metadata(&child)
            .map(|meta| meta.is_dir())
            .unwrap_or(false)
        {
            let _ = fs::remove_dir_all(&child);
        } else {
            let _ = fs::remove_file(&child);
        }
    }
}

fn fs_exists(path: &Path) -> bool {
    fs::metadata(fs_lookup(path)).is_ok()
}

fn fs_is_dir(path: &Path) -> bool {
    fs::metadata(fs_lookup(path))
        .map(|meta| meta.is_dir())
        .unwrap_or(false)
}

fn fs_lookup(path: &Path) -> PathBuf {
    if fs::symlink_metadata(path).is_ok() {
        return path.to_path_buf();
    }
    #[cfg(windows)]
    if let Some(trimmed_path) = win32_trimmed(path) {
        return trimmed_path;
    }
    path.to_path_buf()
}

#[cfg(windows)]
fn win32_trimmed(path: &Path) -> Option<PathBuf> {
    let text = path.to_string_lossy();
    if text.starts_with(r"\\?\") {
        return None;
    }
    let end = text.trim_end_matches(['\\', '/']).len();
    if end == 0 {
        return None;
    }
    let start = text[..end]
        .rfind(['\\', '/'])
        .map(|index| index + 1)
        .unwrap_or(0);
    let part = &text[start..end];
    if part == "." || part == ".." {
        return None;
    }
    let trimmed = part.trim_end_matches([' ', '.']);
    if trimmed == part {
        return None;
    }
    let mut rebuilt = String::with_capacity(text.len());
    rebuilt.push_str(&text[..start]);
    rebuilt.push_str(trimmed);
    rebuilt.push_str(&text[end..]);
    Some(PathBuf::from(rebuilt))
}

fn eq_norm(left: &str, right: &str) -> bool {
    left.to_lowercase() == right.to_lowercase()
}

fn eq_drive(left: &str, right: &str) -> bool {
    eq_norm(left, right)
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
        if eq_drive(&base_drive, &cand_drive) && !base_rest.is_empty() {
            let tail = cand_rest.trim_start_matches('\\');
            if tail.is_empty() {
                return base;
            }
            return py_path(&format!("{}\\{}", base.trim_end_matches('\\'), tail));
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
    py_path(&format!("{}\\{}", base.trim_end_matches('\\'), candidate))
}

fn resolve(raw: &str) -> String {
    let path = py_path(raw);
    let leading_space = {
        let (_, _, components) = parts(&path);
        let count = components
            .iter()
            .take_while(|part| !part.is_empty() && part.chars().all(|ch| ch == ' '))
            .count();
        count == 1 && components.len() > 1
    };
    let resolved = resolve_plain(raw);
    if leading_space {
        format!("\\\\?\\{}", resolved)
    } else {
        resolved
    }
}

fn resolve_plain(raw: &str) -> String {
    let path = py_path(raw);
    let (drive, rest) = split_drive(&path);
    if !drive.is_empty() && !rest.starts_with('\\') {
        let first = drive.chars().next().unwrap_or('\\');
        if !first.is_ascii_alphabetic() || !Path::new(&format!("{}\\", drive)).exists() {
            return path;
        }
        if rest.is_empty() {
            let cwd = cwd_text();
            let (cwd_drive, _) = split_drive(&cwd);
            if eq_drive(&drive, &cwd_drive) {
                return resolve_existing(&cwd);
            }
            return resolve_existing(&format!("{}\\", drive));
        }
        let cwd = cwd_text();
        let (cwd_drive, _) = split_drive(&cwd);
        let absolute = if eq_drive(&drive, &cwd_drive) {
            join(&cwd, rest.trim_start_matches('\\'))
        } else {
            format!("{}\\{}", drive, rest.trim_start_matches('\\'))
        };
        return resolve_existing(&absolute);
    }
    if !drive.is_empty() {
        return resolve_existing(&path);
    }
    if rest.starts_with('\\') {
        let cwd = cwd_text();
        let (cwd_drive, _) = split_drive(&cwd);
        return resolve_existing(&format!("{}{}", cwd_drive, path));
    }
    resolve_existing(&join(&cwd_text(), &path))
}

fn cwd_text() -> String {
    std::env::current_dir()
        .map(|path| py_path(&path.to_string_lossy()))
        .unwrap_or_else(|_| ".".to_string())
}

fn resolve_existing(absolute: &str) -> String {
    let normalized = lexical_abs(absolute);
    if let Ok(actual) = fs::canonicalize(&normalized) {
        return py_path(&strip_verbatim(&actual.to_string_lossy()));
    }
    let (drive, rooted, components) = parts(&normalized);
    for take in (0..components.len()).rev() {
        let ancestor = compose(&drive, rooted, &components[..take]);
        if let Ok(actual) = fs::canonicalize(&ancestor) {
            let mut out = strip_verbatim(&actual.to_string_lossy());
            for component in &components[take..] {
                out = join(&out, component);
            }
            return lexical_abs(&out);
        }
    }
    normalized
}

fn strip_verbatim(text: &str) -> String {
    if let Some(rest) = text.strip_prefix(r"\\?\UNC\") {
        return format!(r"\\{}", rest);
    }
    if let Some(rest) = text.strip_prefix(r"\\?\") {
        return rest.to_string();
    }
    text.to_string()
}

fn lexical_abs(text: &str) -> String {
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
