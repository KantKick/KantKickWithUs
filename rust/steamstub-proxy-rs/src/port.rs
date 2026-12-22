//! The Rust port of `steamstub_proxy.py`.

#![forbid(unsafe_code)]
#![allow(dead_code)]

use serde_json::{Map, Value, json};
use sha2::{Digest, Sha256};
use std::fs;
use std::io::{Read, Seek, SeekFrom};
use std::path::{Path, PathBuf};
use std::time::Instant;

const STUB_PROFILE: &str = "Steam stub patcher";
const DEPLOY_NAME: &str = "winmm.dll";
const STUB_FILES: [&str; 2] = ["steamstub_x64.dll", "steamstub_x32.dll"];
const JOURNAL_NAME: &str = ".zaku-fix.json";

/// Port of `bitness` (`steamstub_proxy.py:66`).
pub fn bitness(exe: std::path::PathBuf) -> Result<Option<bool>, String> {
    let Ok(mut handle) = std::fs::File::open(&exe) else {
        return Ok(None);
    };
    let mut head = [0u8; 0x40];
    if handle.read(&mut head).is_err() || &head[..2] != b"MZ" {
        return Ok(None);
    }
    let offset = u32::from_le_bytes([head[0x3C], head[0x3D], head[0x3E], head[0x3F]]) as u64;
    if handle.seek(SeekFrom::Start(offset)).is_err() {
        return Ok(None);
    }
    let mut pe = [0u8; 6];
    if handle.read(&mut pe).is_err() || &pe[..4] != b"PE\0\0" {
        return Ok(None);
    }
    let machine = u16::from_le_bytes([pe[4], pe[5]]);
    Ok(Some(matches!(machine, 0x8664 | 0xAA64)))
}

fn split_drive(text: &str) -> (String, &str) {
    let bytes = text.as_bytes();
    if bytes.len() >= 2 && bytes[1] == b':' && bytes[0].is_ascii_alphabetic() {
        return (text[..2].to_string(), &text[2..]);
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
    let parts: Vec<&str> = rest
        .trim_start_matches('\\')
        .split('\\')
        .filter(|p| !p.is_empty() && *p != ".")
        .collect();
    let mut out = drive.clone();
    if rooted {
        out.push('\\');
    }
    if parts.is_empty() {
        if drive.is_empty() && !rooted {
            out.push('.');
        }
        return out;
    }
    let relative_drive = !drive.is_empty() && !rooted && !rest.is_empty();
    if !relative_drive && !out.is_empty() && !out.ends_with('\\') {
        out.push('\\');
    }
    out.push_str(&parts.join("\\"));
    out
}

fn cwd_text() -> String {
    std::env::current_dir()
        .map(|p| py_path(&p.to_string_lossy()))
        .unwrap_or_else(|_| ".".to_string())
}

fn join_path(base: &str, name: &str) -> String {
    let (base, name) = (py_path(base), py_path(name));
    let (drive, rest) = split_drive(&name);
    if !drive.is_empty() && rest.starts_with('\\') {
        return name;
    }
    if name.starts_with('\\') {
        return py_path(&format!("{}{name}", split_drive(&base).0));
    }
    if base == "." {
        return name;
    }
    let (bd, br) = split_drive(&base);
    if !bd.is_empty() && br.is_empty() {
        return py_path(&format!("{bd}{name}"));
    }
    py_path(&format!("{}\\{}", base.trim_end_matches('\\'), name))
}

fn canon(raw: &str) -> String {
    let path = py_path(raw);
    let (drive, rest) = split_drive(&path);
    let abs = if !drive.is_empty() && rest.starts_with('\\') {
        path
    } else if path.starts_with('\\') {
        format!("{}{path}", split_drive(&cwd_text()).0)
    } else if !drive.is_empty() {
        path
    } else {
        join_path(&cwd_text(), &path)
    };
    let chosen = match fs::canonicalize(&abs) {
        Ok(actual) => {
            let text = actual.to_string_lossy().to_string();
            if let Some(rest) = text.strip_prefix(r"\\?\UNC\") {
                format!("\\\\{rest}")
            } else if let Some(rest) = text.strip_prefix(r"\\?\") {
                rest.to_string()
            } else {
                text
            }
        }
        Err(_) => abs,
    };
    chosen.to_lowercase()
}

fn require(root: &str, target: &str, what: &str) -> Result<String, String> {
    let path = join_path(root, target);
    let parent = Path::new(&path)
        .parent()
        .map(|p| p.to_string_lossy().to_string());
    let base = canon(root);
    let dir = canon(parent.as_deref().unwrap_or("."));
    if dir == base || dir.starts_with(&format!("{}\\", base.trim_end_matches('\\'))) {
        return Ok(path);
    }
    Err(format!(
        "Outside: refusing to write {what}: {path} is not inside {root}, and resolves to {path}. This tool writes only inside the game directory it was given, so it will not write there."
    ))
}

fn py_io(error: &std::io::Error, path: &str) -> String {
    let code = error.raw_os_error().unwrap_or(0);
    let reason = match code {
        2 => "No such file or directory",
        13 => "Permission denied",
        _ => return format!("OSError: {error}"),
    };
    format!("[Errno {code}] {reason}: '{path}'")
}

fn copy_file(src: &str, root: &str, target: &str) -> Result<String, String> {
    let destination = require(root, target, "a file copy")?;
    let source = py_path(src);
    let meta = fs::metadata(&source).map_err(|e| py_io(&e, &source))?;
    if meta.is_dir() {
        return Err(format!(
            "PermissionError: [Errno 13] Permission denied: '{source}'"
        ));
    }
    let dest = if Path::new(&destination).is_dir() {
        let name = Path::new(&source).file_name().unwrap_or_default();
        Path::new(&destination).join(name)
    } else {
        PathBuf::from(&destination)
    };
    fs::copy(&source, &dest).map_err(|e| py_io(&e, &source))?;
    Ok(destination)
}

fn sha_file(path: &str) -> Option<String> {
    let data = fs::read(path).ok()?;
    Some(format!("{:x}", Sha256::digest(&data)))
}

fn rune_home() -> String {
    if let Ok(value) = std::env::var("ZAKU_RUNE_HOME")
        && !value.is_empty()
    {
        return py_path(&value);
    }
    let starts = [
        std::env::current_dir().ok(),
        std::env::current_exe()
            .ok()
            .and_then(|e| e.parent().map(Path::to_path_buf)),
    ];
    for start in starts.into_iter().flatten() {
        for dir in start.ancestors().take(12) {
            if dir.join("rune.py").is_file() || dir.join("vendor/rune/MANIFEST.json").is_file() {
                return py_path(&dir.to_string_lossy());
            }
        }
    }
    ".".to_string()
}

fn vendor_dir() -> String {
    join_path(&join_path(&rune_home(), "vendor"), "rune")
}

fn payload(name: &str) -> PathBuf {
    PathBuf::from(join_path(&vendor_dir(), &format!("{STUB_PROFILE}\\{name}")))
}

fn rune_complete() -> Result<(bool, String), String> {
    let base = vendor_dir();
    let manifest = join_path(&base, "MANIFEST.json");
    if !Path::new(&manifest).is_file() {
        return Ok((
            false,
            format!(
                "no MANIFEST.json in {base}; the payload has not been vendored, and it is not fetched either"
            ),
        ));
    }
    let text = fs::read_to_string(&manifest)
        .map_err(|e| format!("ValueError: {manifest} is not readable JSON: {e}"))?;
    let pinned: Value = serde_json::from_str(&text)
        .map_err(|e| format!("ValueError: {manifest} is not readable JSON: {e}"))?;
    let files = pinned.get("files").and_then(Value::as_object);
    let prefix = format!("{STUB_PROFILE}/");
    let mut names: Vec<String> = files
        .map(|m| {
            m.keys()
                .filter(|k| k.starts_with(&prefix))
                .cloned()
                .collect()
        })
        .unwrap_or_default();
    names.sort();
    if names.is_empty() {
        return Ok((false, format!("the manifest pins nothing under '{prefix}'")));
    }
    let good = names
        .iter()
        .filter(|name| {
            let want = files
                .and_then(|m| m.get(*name))
                .and_then(|v| v.get("sha256"))
                .and_then(Value::as_str);
            let path = join_path(&base, &name.replace('/', "\\"));
            want.is_some_and(|w| sha_file(&path).is_some_and(|got| got == w))
        })
        .count();
    let total = names.len();
    if good == 0 {
        return Ok((
            false,
            format!(
                "every file the manifest pins under '{prefix}' has drifted; re-vendor the payload rather than deploying it"
            ),
        ));
    }
    if good != total {
        return Ok((
            false,
            format!(
                "{} of {total} pinned file(s) under '{prefix}' have drifted",
                total - good
            ),
        ));
    }
    Ok((
        true,
        format!("{total} pinned file(s) verified under '{prefix}'"),
    ))
}

fn path_name(path: &str) -> String {
    let normalized = py_path(path);
    let trimmed = normalized.trim_end_matches('\\');
    if trimmed.is_empty() || trimmed == "." {
        return String::new();
    }
    let (drive, rest) = split_drive(trimmed);
    if !drive.is_empty() && rest.is_empty() {
        return String::new();
    }
    trimmed.rsplit('\\').next().unwrap_or_default().to_string()
}

fn path_parent(path: &str) -> String {
    let normalized = py_path(path);
    let trimmed = normalized.trim_end_matches('\\');
    if trimmed.is_empty() || trimmed == "." {
        return ".".to_string();
    }
    match trimmed.rfind('\\') {
        Some(0) => "\\".to_string(),
        Some(index) => trimmed[..index].to_string(),
        None => ".".to_string(),
    }
}

fn result_marker(ok: bool, message: String, changed: Vec<String>, declined: bool) -> Value {
    json!({
        "$object": "Result",
        "attrs": {"ok": ok, "message": message, "changed": changed, "declined": declined},
    })
}

fn is_ours(dest: &str) -> bool {
    STUB_FILES.iter().any(|name| {
        let pinned = payload(name);
        match (pinned.is_file(), fs::read(&pinned), fs::read(dest)) {
            (true, Ok(left), Ok(right)) => left == right,
            _ => false,
        }
    })
}

fn refuse_existing(exe_dir: &str) -> String {
    format!(
        "a {DEPLOY_NAME} is already in {exe_dir} and this tool did not put it there, so it was not replaced. SteamStub removal by proxy needs that slot; use the steamless method for this game, which does not"
    )
}

fn journal_read(root: &str) -> Map<String, Value> {
    for name in [JOURNAL_NAME, "steam_settings\\.zaku-journal.json"] {
        let candidate = join_path(root, name);
        if let Ok(text) = fs::read_to_string(&candidate)
            && let Ok(Value::Object(map)) = serde_json::from_str::<Value>(&text)
        {
            return map;
        }
    }
    Map::new()
}

fn sorted_keys(value: &Value) -> Value {
    match value {
        Value::Object(map) => {
            let mut keys: Vec<&String> = map.keys().collect();
            keys.sort();
            let pairs = keys.into_iter().map(|k| (k.clone(), sorted_keys(&map[k])));
            Value::Object(pairs.collect())
        }
        Value::Array(items) => Value::Array(items.iter().map(sorted_keys).collect()),
        other => other.clone(),
    }
}

fn journal_write(root: &str, data: &Map<String, Value>) -> Result<(), String> {
    let mut wanted: Vec<String> = Vec::new();
    for key in ["created", "replaced"] {
        if let Some(Value::Array(items)) = data.get(key) {
            for item in items.iter().filter_map(Value::as_str) {
                if !wanted.iter().any(|w| w == item) {
                    wanted.push(item.to_string());
                }
            }
        }
    }
    if let Some(Value::Array(items)) = data.get("backups") {
        for item in items {
            if let Some(Value::String(backup)) = item.get("backup")
                && !wanted.iter().any(|w| w == backup)
            {
                wanted.push(backup.clone());
            }
        }
    }
    let mut hashes: Map<String, Value> = match data.get("hashes") {
        Some(Value::Object(map)) => map.clone(),
        _ => Map::new(),
    };
    for rel in wanted {
        if hashes.contains_key(&rel) {
            continue;
        }
        let Ok(path) = require(
            root,
            &rel.replace('/', "\\"),
            &format!("a journal hash for {rel}"),
        ) else {
            continue;
        };
        if let Some(hash) = sha_file(&path) {
            hashes.insert(rel, Value::String(format!("sha256:{hash}")));
        }
    }
    let mut sorted: Vec<String> = hashes.keys().cloned().collect();
    sorted.sort();
    let mut payload = data.clone();
    let ordered: Map<String, Value> = sorted
        .into_iter()
        .map(|k| (k.clone(), hashes[&k].clone()))
        .collect();
    payload.insert("hashes".to_string(), Value::Object(ordered));
    payload
        .entry("tool".to_string())
        .or_insert_with(|| Value::String("zaku".to_string()));
    payload
        .entry("tool_version".to_string())
        .or_insert_with(|| Value::from(2));
    let out = join_path(root, JOURNAL_NAME);
    let written = require(root, &out, "a generated file")?;
    if let Some(parent) = Path::new(&written)
        .parent()
        .filter(|p| !p.as_os_str().is_empty())
    {
        fs::create_dir_all(parent).map_err(|e| format!("OSError: {e}"))?;
    }
    let body = serde_json::to_string_pretty(&sorted_keys(&Value::Object(payload)))
        .unwrap_or_else(|_| "{}".to_string());
    let text = format!("{body}\n").replace('\n', "\r\n");
    fs::write(&written, text.as_bytes()).map_err(|e| format!("OSError: {e}"))?;
    Ok(())
}

/// Native deploy. `log` receives the lines the Python `emit` callback would get.
pub fn deploy_native(exe_path: &str, log: &mut Vec<String>) -> Result<Value, String> {
    let fail = |message: String| Ok(result_marker(false, message, Vec::new(), false));
    let started = Instant::now();
    let path = py_path(exe_path);
    if !Path::new(&path).is_file() {
        return fail(format!("{path} is not a file"));
    }
    let (ok, why) = rune_complete()?;
    if !ok {
        return fail(format!(
            "the vendored SteamStub patcher is not usable and nothing was fetched: {why}"
        ));
    }
    let is64 = match bitness(PathBuf::from(&path))? {
        Some(flag) => flag,
        None => {
            let name = path_name(&path);
            return fail(format!(
                "{name} could not be read as a PE, so its bitness is unknown and the wrong patcher would be deployed"
            ));
        }
    };
    let source_name = if is64 { STUB_FILES[0] } else { STUB_FILES[1] };
    let source = payload(source_name);
    let source_text = py_path(&source.to_string_lossy());
    if !source.is_file() {
        return fail(format!("the vendored patcher {source_name} is not on disk"));
    }
    let name = path_name(&path);
    let parent = path_parent(&path);
    let dest = if parent == "." || parent == "\\" {
        format!("{parent}{DEPLOY_NAME}")
    } else {
        format!("{parent}\\{DEPLOY_NAME}")
    };
    let dest = py_path(&dest);
    if Path::new(&dest).is_file() {
        if is_ours(&dest) {
            let message = format!("{name}: {DEPLOY_NAME} is already the SteamStub proxy");
            return Ok(result_marker(false, message, Vec::new(), true));
        }
        return Ok(result_marker(
            false,
            refuse_existing(&parent),
            Vec::new(),
            true,
        ));
    }
    if let Err(error) = copy_file(&source_text, &parent, &dest) {
        if let Some(message) = error.strip_prefix("Outside: ") {
            return fail(format!(
                "the {DEPLOY_NAME} would land outside the game: {message}"
            ));
        }
        return fail(format!("could not write {dest}: {error}"));
    }
    let mut data = journal_read(&parent);
    let mut created: Vec<String> = match data.get("created") {
        Some(Value::Array(items)) => items
            .iter()
            .filter_map(|v| v.as_str().map(str::to_string))
            .collect(),
        _ => Vec::new(),
    };
    if !created.iter().any(|n| n == DEPLOY_NAME) {
        created.push(DEPLOY_NAME.to_string());
    }
    created.sort();
    let list = Value::Array(created.into_iter().map(Value::String).collect());
    data.insert("created".to_string(), list);
    if let Err(error) = journal_write(&parent, &data) {
        log.push(format!("  ! deployed, but could not journal it: {error}"));
    }
    log.push(format!(
        "{name}: {source_name} -> {DEPLOY_NAME} ({}-bit executable), {:.1}s",
        if is64 { "64" } else { "32" },
        started.elapsed().as_secs_f64()
    ));
    Ok(result_marker(
        true,
        format!("patched SteamStub by proxy ({DEPLOY_NAME}), executable left byte-identical"),
        vec![DEPLOY_NAME.to_string()],
        false,
    ))
}
