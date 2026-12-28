//! Glue from the front door to `prep-rs`, `fixjournal-rs` and `fix-rs`:
//! `zaku scan <dir>...` says what is in a game folder and writes nothing.

use std::collections::HashSet;
use std::ffi::OsString;
use std::io::{Read, Write};
use std::path::{Component, Path, PathBuf};
use std::process::ExitCode;

use clap::ArgMatches;
use serde_json::{Map, Value, json};

use super::fix::{show_help, unrecognized, usage_error};

const LINE_END: &str = if cfg!(windows) { "\r\n" } else { "\n" };

fn err_line(text: &str) {
    let mut out = std::io::stderr().lock();
    let body = text.replace("\r\n", "\n").replace('\n', LINE_END);
    let _ = out.write_all(body.as_bytes());
    let _ = out.write_all(LINE_END.as_bytes());
}

fn note(quiet: bool, text: &str) {
    if !quiet {
        err_line(&format!("  .. {text}"));
    }
}

fn error(text: &str) {
    err_line(&format!("  XX {text}"));
}

fn rule(quiet: bool, title: &str) {
    if !quiet {
        let dashes = 58usize.saturating_sub(title.chars().count());
        err_line(&format!("  .. -- {title} {}", "-".repeat(dashes)));
    }
}

fn out_text(text: &str) {
    let mut out = std::io::stdout().lock();
    let body = if cfg!(windows) {
        text.replace('\n', "\r\n")
    } else {
        text.to_string()
    };
    let _ = out.write_all(body.as_bytes());
    if !body.ends_with(LINE_END) {
        let _ = out.write_all(LINE_END.as_bytes());
    }
    let _ = out.flush();
}

/// `str(pathlib.Path(raw))`: empty is `.`, trailing separators go, components
/// join with the host separator.
pub(crate) fn path_display(raw: &str) -> String {
    let mut out = String::new();
    for part in Path::new(raw).components() {
        match part {
            Component::Prefix(prefix) => {
                out.push_str(&prefix.as_os_str().to_string_lossy());
            }
            Component::RootDir => out.push(std::path::MAIN_SEPARATOR),
            Component::CurDir => {}
            Component::ParentDir => {
                if !out.is_empty() && !out.ends_with(std::path::MAIN_SEPARATOR) {
                    out.push(std::path::MAIN_SEPARATOR);
                }
                out.push_str("..");
            }
            Component::Normal(name) => {
                if !out.is_empty() && !out.ends_with(std::path::MAIN_SEPARATOR) {
                    out.push(std::path::MAIN_SEPARATOR);
                }
                out.push_str(&name.to_string_lossy());
            }
        }
    }
    if out.is_empty() { ".".to_string() } else { out }
}

/// Python `json.dumps(value, indent=1)`.
fn py_json(value: &Value, level: usize, out: &mut String) {
    match value {
        Value::Array(items) => {
            if items.is_empty() {
                out.push_str("[]");
                return;
            }
            out.push_str("[\n");
            for (i, item) in items.iter().enumerate() {
                out.push_str(&" ".repeat(level + 1));
                py_json(item, level + 1, out);
                if i + 1 < items.len() {
                    out.push(',');
                }
                out.push('\n');
            }
            out.push_str(&" ".repeat(level));
            out.push(']');
        }
        Value::Object(map) => {
            if map.is_empty() {
                out.push_str("{}");
                return;
            }
            out.push_str("{\n");
            let len = map.len();
            for (i, (key, item)) in map.iter().enumerate() {
                out.push_str(&" ".repeat(level + 1));
                out.push_str(&serde_json::to_string(key).unwrap_or_else(|_| "\"\"".to_string()));
                out.push_str(": ");
                py_json(item, level + 1, out);
                if i + 1 < len {
                    out.push(',');
                }
                out.push('\n');
            }
            out.push_str(&" ".repeat(level));
            out.push('}');
        }
        other => out.push_str(&serde_json::to_string(other).unwrap_or_default()),
    }
}

/// The `attrs` map of a `$object`/`attrs` marker, when `item` is one.
fn marker_attrs<'a>(item: &'a Value, class: &str) -> Option<&'a Map<String, Value>> {
    let map = item.as_object()?;
    if map.get("$object").and_then(Value::as_str) != Some(class) {
        return None;
    }
    match map.get("attrs") {
        Some(Value::Object(attrs)) => Some(attrs),
        _ => None,
    }
}

pub(crate) fn text_field(row: &Map<String, Value>, key: &str) -> String {
    row.get(key)
        .and_then(Value::as_str)
        .unwrap_or_default()
        .to_string()
}

pub(crate) fn string_list(value: Option<&Value>) -> Vec<String> {
    value
        .and_then(Value::as_array)
        .map(|items| {
            items
                .iter()
                .filter_map(Value::as_str)
                .map(str::to_string)
                .collect()
        })
        .unwrap_or_default()
}

fn path_string(value: Option<&Value>) -> String {
    match value {
        Some(Value::String(text)) => text.clone(),
        Some(Value::Object(map)) => map
            .get("$path")
            .and_then(Value::as_str)
            .unwrap_or_default()
            .to_string(),
        _ => String::new(),
    }
}

/// `os.path.normcase(os.path.normpath(text))`.
pub(crate) fn norm_key(text: &str) -> String {
    let mut key = if cfg!(windows) {
        text.replace('/', "\\").to_lowercase()
    } else {
        text.to_string()
    };
    while key.len() > 1 && key.ends_with(std::path::MAIN_SEPARATOR) {
        let trimmed = &key[..key.len() - std::path::MAIN_SEPARATOR.len_utf8()];
        if trimmed.ends_with(':') {
            break;
        }
        key = trimmed.to_string();
    }
    key
}

pub(crate) fn resolved_key(display: &str) -> String {
    match std::fs::canonicalize(display) {
        Ok(path) => norm_key(&path.to_string_lossy()),
        Err(_) => norm_key(display),
    }
}

/// `Path(raw).expanduser()` as a string.
fn expand_user(raw: &str) -> String {
    if raw == "~" {
        if let Some(home) = crate::units::common::home_dir() {
            return home;
        }
        return raw.to_string();
    }
    if let Some(rest) = raw.strip_prefix("~/").or_else(|| raw.strip_prefix("~\\"))
        && let Some(home) = crate::units::common::home_dir()
    {
        return format!("{home}/{rest}");
    }
    raw.to_string()
}

fn py_repr(text: &str) -> String {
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
            c => out.push(c),
        }
    }
    out.push(quote);
    out
}

/// Python `OSError` string form for a failed list read.
fn os_error_text(error: &std::io::Error, display: &str) -> String {
    let errno = error.raw_os_error().unwrap_or(0);
    let message = match errno {
        1 => "Operation not permitted".to_string(),
        2 => "No such file or directory".to_string(),
        13 => "Permission denied".to_string(),
        21 => "Is a directory".to_string(),
        _ => error.to_string(),
    };
    format!("[Errno {errno}] {message}: {}", py_repr(display))
}

/// `gamedirs.read_list`: one directory per line, blank lines and `#` skipped.
pub(crate) fn read_list(raw_path: &str) -> Result<Vec<(String, String)>, ExitCode> {
    let (text, origin) = if raw_path == "-" {
        let mut buffer = Vec::new();
        if let Err(error) = std::io::stdin().read_to_end(&mut buffer) {
            return Err(finish_system_exit(&format!(
                "cannot read the list -: {error}"
            )));
        }
        (
            String::from_utf8_lossy(&buffer).into_owned(),
            "standard input".to_string(),
        )
    } else {
        let expanded = expand_user(raw_path);
        let display = path_display(&expanded);
        match std::fs::read(&expanded) {
            Ok(bytes) => (
                String::from_utf8_lossy(&bytes).into_owned(),
                display.clone(),
            ),
            Err(error) => {
                let message = format!(
                    "cannot read the list {display}: {}",
                    os_error_text(&error, &display)
                );
                return Err(finish_system_exit(&message));
            }
        }
    };
    let mut out = Vec::new();
    let mut seen: HashSet<String> = HashSet::new();
    for (number, raw) in text.lines().enumerate() {
        let mut line = raw.trim().to_string();
        if line.is_empty() || line.starts_with('#') {
            continue;
        }
        if line.contains(' ') {
            let head = line.split('#').next().unwrap_or("");
            line = head.trim().to_string();
            if line.is_empty() {
                continue;
            }
        }
        let key = norm_key(&path_display(&line));
        let item_origin = format!("{origin}:{}", number + 1);
        if seen.contains(&key) {
            out.push((path_display(&line), item_origin));
            continue;
        }
        seen.insert(key);
        let expanded = expand_user(&line);
        out.push((path_display(&expanded), item_origin));
    }
    Ok(out)
}

fn finish_system_exit(message: &str) -> ExitCode {
    error(message);
    ExitCode::from(1)
}

fn walk_games(dir: &Path, origin: &str, found: &mut Vec<(String, String)>) {
    let Ok(entries) = std::fs::read_dir(dir) else {
        return;
    };
    let mut files: Vec<String> = Vec::new();
    let mut dirs: Vec<(String, PathBuf)> = Vec::new();
    for entry in entries.flatten() {
        let name = entry.file_name().to_string_lossy().to_string();
        let path = entry.path();
        if std::fs::metadata(&path).is_ok_and(|meta| meta.is_dir()) {
            dirs.push((name, path));
        } else {
            files.push(name);
        }
    }
    if files
        .iter()
        .any(|name| name.to_lowercase().ends_with(".exe"))
    {
        found.push((path_display(&dir.to_string_lossy()), origin.to_string()));
        return;
    }
    dirs.sort_by_key(|a| a.0.to_lowercase());
    for (_, path) in dirs {
        walk_games(&path, origin, found);
    }
}

/// `gamedirs.under`: every directory under `raw` holding a `.exe` directly.
pub(crate) fn dirs_under(raw: &str) -> Result<Vec<(String, String)>, ExitCode> {
    let expanded = expand_user(raw);
    let base = path_display(&expanded);
    if !Path::new(&expanded).is_dir() {
        return Err(finish_system_exit(&format!("{base} is not a directory")));
    }
    let mut found = Vec::new();
    walk_games(Path::new(&expanded), &base, &mut found);
    Ok(found)
}

pub(crate) fn listed_text(path: &str, origin: &str) -> String {
    if origin.is_empty() {
        path.to_string()
    } else {
        format!("{path} (from {origin})")
    }
}

/// `Path(item).relative_to(Path(root))`, or `item` when it is outside.
fn under(root: &str, item: &str) -> String {
    let root_parts: Vec<String> = Path::new(root)
        .components()
        .map(|c| c.as_os_str().to_string_lossy().to_lowercase())
        .collect();
    let item_path = Path::new(item);
    let item_parts: Vec<String> = item_path
        .components()
        .map(|c| c.as_os_str().to_string_lossy().to_lowercase())
        .collect();
    if item_parts.len() >= root_parts.len() && item_parts[..root_parts.len()] == root_parts[..] {
        let rest: PathBuf = item_path.components().skip(root_parts.len()).collect();
        return rest.to_string_lossy().to_string();
    }
    item.to_string()
}

struct Payload {
    document: Value,
    verdict: String,
}

fn verdict_of(
    exes: &[Map<String, Value>],
    api_by_name: &[String],
    client_by_name: &[String],
) -> String {
    let packed = exes.iter().any(|e| !text_field(e, "variant").is_empty());
    let needs_api = exes.iter().any(|e| {
        e.get("api_dlls")
            .and_then(Value::as_array)
            .is_some_and(|a| !a.is_empty())
    });
    let needs_client = exes.iter().any(|e| {
        e.get("client_dlls")
            .and_then(Value::as_array)
            .is_some_and(|a| !a.is_empty())
    });
    let wants_api = needs_api || !api_by_name.is_empty();
    let wants_client = needs_client || !client_by_name.is_empty();
    let loaded_by_name = !api_by_name.is_empty() && !needs_api;
    let loaded = if loaded_by_name {
        ", loaded by name"
    } else {
        ""
    };
    if exes.is_empty() && api_by_name.is_empty() && client_by_name.is_empty() {
        return "no executables".to_string();
    }
    if packed && wants_api && wants_client {
        return format!("steamless and both emulators{loaded}");
    }
    if packed && wants_api {
        return format!("steamless and an api emulator{loaded}");
    }
    if packed && wants_client {
        return "steamless and a steamclient emulator".to_string();
    }
    if packed {
        return "steamless".to_string();
    }
    if wants_api && wants_client {
        return format!("an api emulator and a steamclient emulator{loaded}");
    }
    if wants_api {
        return format!("an api emulator{loaded}");
    }
    if wants_client {
        return "a steamclient emulator".to_string();
    }
    "nothing".to_string()
}

fn scan_one(directory: &str) -> Result<Payload, String> {
    let report = prep_rs::port::scan(Value::String(directory.to_string()), true)?;
    let Some(attrs) = marker_attrs(&report, "Scan") else {
        return Err("TypeError: bad scan report".to_string());
    };
    let journal = fixjournal_rs::port::read(Value::String(directory.to_string()))?;
    let patched = match &journal {
        Value::Object(map) => !map.is_empty(),
        Value::Array(items) => !items.is_empty(),
        Value::String(text) => !text.is_empty(),
        _ => false,
    };
    let journal_path = if patched {
        let path = fixjournal_rs::port::path_for(Value::String(directory.to_string()))?;
        path.to_string_lossy().to_string()
    } else {
        String::new()
    };
    let unreadable = attrs.get("unreadable").and_then(Value::as_u64).unwrap_or(0);
    let api_by_name: Vec<String> = attrs
        .get("api_files")
        .and_then(Value::as_array)
        .map(|items| items.iter().map(|item| path_string(Some(item))).collect())
        .unwrap_or_default();
    let client_by_name: Vec<String> = attrs
        .get("client_files")
        .and_then(Value::as_array)
        .map(|items| items.iter().map(|item| path_string(Some(item))).collect())
        .unwrap_or_default();

    let mut exe_attrs: Vec<Map<String, Value>> = Vec::new();
    let mut exes_out: Vec<Value> = Vec::new();
    if let Some(items) = attrs.get("exes").and_then(Value::as_array) {
        for item in items {
            let Some(ex) = marker_attrs(item, "ExeReport") else {
                return Err("TypeError: bad executable report".to_string());
            };
            let arch = text_field(ex, "arch");
            let readable = ex.get("readable").and_then(Value::as_bool).unwrap_or(false);
            let why = text_field(ex, "why");
            let error = text_field(ex, "error");
            let api_dlls = string_list(ex.get("api_dlls"));
            let client_dlls = string_list(ex.get("client_dlls"));
            let bind = ex.get("bind").and_then(Value::as_bool).unwrap_or(false);
            let bind_size = ex.get("bind_size").and_then(Value::as_u64).unwrap_or(0);
            let variant = text_field(ex, "variant");
            let variant_why = text_field(ex, "variant_why");
            let exe_note = text_field(ex, "note");
            let path = path_string(ex.get("path"));
            exe_attrs.push(ex.clone());
            exes_out.push(json!({
                "path": path,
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
                "needs_steamless": !variant.is_empty(),
                "needs_api_emulator": !api_dlls.is_empty(),
                "needs_client_emulator": !client_dlls.is_empty(),
                "note": exe_note,
            }));
        }
    }

    let verdict = verdict_of(&exe_attrs, &api_by_name, &client_by_name);
    let would_do = fix_rs::port::plan_for(report.clone(), None)?;
    let command =
        fix_rs::port::suggested_command(Value::String(directory.to_string()), report.clone())?;

    let mut doc = Map::new();
    doc.insert("game".to_string(), Value::String(directory.to_string()));
    doc.insert("verdict".to_string(), Value::String(verdict.clone()));
    doc.insert("patched".to_string(), Value::Bool(patched));
    doc.insert("journal".to_string(), Value::String(journal_path));
    doc.insert("unreadable".to_string(), Value::from(unreadable));
    doc.insert(
        "api_by_name".to_string(),
        Value::Array(api_by_name.into_iter().map(Value::String).collect()),
    );
    doc.insert(
        "client_by_name".to_string(),
        Value::Array(client_by_name.into_iter().map(Value::String).collect()),
    );
    doc.insert("exes".to_string(), Value::Array(exes_out));
    doc.insert(
        "would_do".to_string(),
        Value::Array(would_do.into_iter().map(Value::String).collect()),
    );
    doc.insert("command".to_string(), Value::String(command));
    Ok(Payload {
        document: Value::Object(doc),
        verdict,
    })
}

fn scan_text(doc: &Map<String, Value>) -> String {
    let game = text_field(doc, "game");
    let exes = doc
        .get("exes")
        .and_then(Value::as_array)
        .cloned()
        .unwrap_or_default();
    let unreadable = doc.get("unreadable").and_then(Value::as_u64).unwrap_or(0);
    let verdict = text_field(doc, "verdict");
    let mut lines = vec![format!(
        "{game}: {} executable(s), {unreadable} unreadable -- {verdict}",
        exes.len()
    )];
    if doc.get("patched").and_then(Value::as_bool).unwrap_or(false) {
        lines.push(format!(
            "  already patched by this tool (journal: {}); `zaku fix --restore` undoes it",
            text_field(doc, "journal")
        ));
    }
    let by_name = string_list(doc.get("api_by_name"));
    let client_by_name = string_list(doc.get("client_by_name"));
    for row in &exes {
        let Some(exe) = row.as_object() else { continue };
        let path = text_field(exe, "path");
        let name = Path::new(&path)
            .file_name()
            .map(|n| n.to_string_lossy().to_string())
            .unwrap_or(path.clone());
        let mut bits = vec![format!("  {name} ({})", text_field(exe, "arch"))];
        let variant = text_field(exe, "variant");
        if !variant.is_empty() {
            bits.push(format!(
                "SteamStub {variant} -- {}",
                text_field(exe, "variant_why")
            ));
        }
        let api_dlls = string_list(exe.get("api_dlls"));
        if !api_dlls.is_empty() {
            bits.push("imports ".to_string() + &api_dlls.join(", "));
        }
        let client_dlls = string_list(exe.get("client_dlls"));
        if !client_dlls.is_empty() {
            bits.push(
                "imports ".to_string()
                    + &client_dlls.join(", ")
                    + ", which needs the emulated client",
            );
        }
        let readable = exe
            .get("readable")
            .and_then(Value::as_bool)
            .unwrap_or(false);
        if !readable {
            bits.push(format!("not a readable PE -- {}", text_field(exe, "why")));
        } else if variant.is_empty() && api_dlls.is_empty() && client_dlls.is_empty() {
            bits.push(
                if by_name.is_empty() {
                    "nothing needed"
                } else {
                    "imports no Steam API"
                }
                .to_string(),
            );
        }
        lines.push(bits.join("; "));
    }
    if !by_name.is_empty() {
        lines.push(
            "  a Steamworks API is present and no executable imports it, so something loads it by name:"
                .to_string(),
        );
        for item in &by_name {
            lines.push("    ".to_string() + &under(&game, item));
        }
        lines.push(
            "  that is what a Mono game using Steamworks.NET does -- it P/Invokes the DLL out of Game_Data/Plugins/, which is not a PE import. Evidence, not proof; it is treated as needing the emulator."
                .to_string(),
        );
    }
    for item in &client_by_name {
        lines.push(
            "  an emulated steamclient is present and nothing imports it: ".to_string()
                + &under(&game, item),
        );
    }
    let would_do = string_list(doc.get("would_do"));
    if !would_do.is_empty() {
        lines.push("  a fix would do:".to_string());
        for line in &would_do {
            lines.push("    ".to_string() + line);
        }
    }
    let any_client = exes.iter().any(|row| {
        row.get("needs_client_emulator")
            .and_then(Value::as_bool)
            .unwrap_or(false)
    });
    if any_client || !client_by_name.is_empty() {
        lines.push(
            "  ! this game also links steamclient, which needs a different deployment this tool does not implement"
                .to_string(),
        );
    }
    lines.join("\n")
}

pub fn run(_command: &str, matches: &ArgMatches) -> ExitCode {
    let mut want_json = false;
    let mut quiet = false;
    let mut help = matches.get_count("help") > 0;
    let mut given: Vec<OsString> = Vec::new();
    let mut list_flag: Option<String> = None;
    let mut all_under: Option<String> = None;
    let mut unknown: Vec<String> = Vec::new();

    let mut iter = matches
        .get_many::<OsString>("args")
        .into_iter()
        .flatten()
        .peekable();
    while let Some(arg) = iter.next() {
        let text = arg.to_string_lossy().to_string();
        match text.as_str() {
            "--json" => want_json = true,
            "--quiet" => quiet = true,
            "-h" | "--help" => help = true,
            "--list" => {
                let Some(value) = iter.next() else {
                    return usage_error(
                        "scan",
                        "zaku scan",
                        "argument --list: expected one argument",
                    );
                };
                list_flag = Some(value.to_string_lossy().to_string());
            }
            "--all-under" => {
                let Some(value) = iter.next() else {
                    return usage_error(
                        "scan",
                        "zaku scan",
                        "argument --all-under: expected one argument",
                    );
                };
                all_under = Some(value.to_string_lossy().to_string());
            }
            other if other.starts_with("--list=") => {
                list_flag = Some(other["--list=".len()..].to_string());
            }
            other if other.starts_with("--all-under=") => {
                all_under = Some(other["--all-under=".len()..].to_string());
            }
            other if other.starts_with('-') => unknown.push(other.to_string()),
            _ => given.push(arg.clone()),
        }
    }

    if help {
        return show_help("scan");
    }
    if !unknown.is_empty() {
        return unrecognized(&unknown.join(" "));
    }

    // `_game_dirs`: explicit arguments, then a list file, then a library walk.
    let mut candidates: Vec<(String, String)> = Vec::new();
    for arg in &given {
        let raw = arg.to_string_lossy().to_string();
        candidates.push((path_display(&raw), "command line".to_string()));
    }
    if let Some(list) = list_flag.filter(|value| !value.is_empty()) {
        match read_list(&list) {
            Ok(items) => candidates.extend(items),
            Err(code) => return code,
        }
    }
    if let Some(root) = all_under.filter(|value| !value.is_empty()) {
        match dirs_under(&root) {
            Ok(items) => candidates.extend(items),
            Err(code) => return code,
        }
    }

    let mut emitted: Vec<String> = Vec::new();
    if candidates.is_empty() {
        note(quiet, "zaku 0.1.0 -- 0s");
        rule(quiet, "scanning");
        error(
            "no game directory given: pass one as an argument, or --list FILE, or --all-under DIR",
        );
        return ExitCode::from(1);
    }

    let mut kept: Vec<(String, String)> = Vec::new();
    let mut keys: Vec<String> = Vec::new();
    let mut notes_list: Vec<String> = Vec::new();
    for (path, origin) in &candidates {
        let listed = listed_text(path, origin);
        if !Path::new(path).is_dir() {
            let text = format!("{listed}: not a directory, skipped");
            emitted.push(format!("  {text}"));
            notes_list.push(text);
            continue;
        }
        let key = resolved_key(path);
        if keys.contains(&key) {
            let text = format!(
                "{listed}: the same directory is already in the list, skipped (two jobs writing one directory corrupts it)"
            );
            emitted.push(format!("  {text}"));
            notes_list.push(text);
            continue;
        }
        kept.push((path.clone(), origin.clone()));
        keys.push(key);
    }

    let mut final_dirs: Vec<String> = Vec::new();
    let mut final_keys: Vec<String> = Vec::new();
    let sep = if cfg!(windows) { "\\" } else { "/" };
    for (i, (path, _origin)) in kept.iter().enumerate() {
        let key = &keys[i];
        let inside = final_keys
            .iter()
            .find(|other| {
                let trimmed = other.trim_end_matches(['\\', '/']);
                key.starts_with(&format!("{trimmed}{sep}"))
            })
            .cloned();
        if let Some(other) = inside {
            let holder = &final_dirs[final_keys.iter().position(|k| *k == other).unwrap_or(0)];
            let text = format!(
                "{path}: inside {holder}, which is already in the list, skipped (both would write the same files)"
            );
            emitted.push(format!("  {text}"));
            notes_list.push(text);
            continue;
        }
        final_dirs.push(path.clone());
        final_keys.push(key.clone());
    }

    if final_dirs.is_empty() {
        note(quiet, "zaku 0.1.0 -- 0s");
        rule(quiet, "scanning");
        for line in &emitted {
            note(quiet, line);
        }
        let message = format!(
            "none of the given paths is a directory:\n  {}",
            notes_list.join("\n  ")
        );
        error(message.trim());
        return ExitCode::from(1);
    }

    let mut payloads: Vec<Payload> = Vec::new();
    for dir in &final_dirs {
        match scan_one(dir) {
            Ok(payload) => payloads.push(payload),
            Err(message) => {
                error(&message);
                return ExitCode::from(1);
            }
        }
    }
    let unreadable: u64 = payloads
        .iter()
        .map(|p| {
            p.document
                .get("unreadable")
                .and_then(Value::as_u64)
                .unwrap_or(0)
        })
        .sum();
    let needed = payloads.iter().any(|p| p.verdict != "nothing");

    note(quiet, "zaku 0.1.0 -- 0s");
    rule(quiet, "scanning");
    for line in &emitted {
        note(quiet, line);
    }
    if payloads.len() > 1 {
        note(quiet, "");
    }
    if want_json {
        let document = if payloads.len() == 1 {
            payloads[0].document.clone()
        } else {
            Value::Array(payloads.iter().map(|p| p.document.clone()).collect())
        };
        let mut text = String::new();
        py_json(&document, 0, &mut text);
        out_text(&text);
    } else {
        for payload in &payloads {
            if let Some(doc) = payload.document.as_object() {
                note(quiet, &scan_text(doc));
            }
        }
    }

    if unreadable > 0 {
        return ExitCode::from(2);
    }
    if needed {
        ExitCode::from(1)
    } else {
        ExitCode::SUCCESS
    }
}
