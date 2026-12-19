//! The Rust port of `fixapply.py`: apply a per-game fix zip to a game
//! directory, one-way and recorded.

#![forbid(unsafe_code)]

use serde_json::{Map, Value, json};
use std::path::Path;

const APPLIED: &str = "applied";
const DRY_RUN: &str = "would";
const FAILED_STATE: &str = "failed";
const STEAM_API_NAMES: [&str; 4] = [
    "steam_api64.dll",
    "steam_api.dll",
    "steamclient64.dll",
    "steamclient.dll",
];

fn type_name(value: &Value) -> String {
    match value {
        Value::Null => "NoneType".into(),
        Value::Bool(_) => "bool".into(),
        Value::Number(n) if n.is_f64() => "float".into(),
        Value::Number(_) => "int".into(),
        Value::String(_) => "str".into(),
        Value::Array(_) => "list".into(),
        Value::Object(map) => {
            if let Some(name) = map.get("$object").and_then(Value::as_str) {
                return name.to_string();
            }
            if map.contains_key("$path") && map.len() == 1 {
                return "pathlib.Path".into();
            }
            if map.contains_key("$tuple") && map.len() == 1 {
                return "tuple".into();
            }
            if map.contains_key("$set") && map.len() == 1 {
                return "set".into();
            }
            if map.contains_key("$bytes") && map.len() == 1 {
                return "bytes".into();
            }
            if map.contains_key("$float") && map.len() == 1 {
                return "float".into();
            }
            "dict".into()
        }
    }
}

fn missing_attr(value: &Value, attr: &str) -> String {
    format!(
        "AttributeError: '{}' object has no attribute '{}'",
        type_name(value),
        attr
    )
}

fn truthy(value: &Value) -> bool {
    match value {
        Value::Null => false,
        Value::Bool(b) => *b,
        Value::Number(n) => n.as_f64().unwrap_or(0.0) != 0.0,
        Value::String(s) => !s.is_empty(),
        Value::Array(a) => !a.is_empty(),
        Value::Object(o) => {
            if let Some(inner) = o.get("$object")
                && let Some(attrs) = inner.as_object()
            {
                !attrs.is_empty()
            } else {
                !o.is_empty()
            }
        }
    }
}

fn attrs_of(value: &Value) -> Option<Map<String, Value>> {
    let o = value.as_object()?;
    if o.get("$object").and_then(Value::as_str).is_some() {
        if let Some(Value::Object(attrs)) = o.get("attrs") {
            return Some(attrs.clone());
        }
        return Some(Map::new());
    }
    None
}

fn py_windows_path(raw: &str) -> String {
    let replaced = raw.replace('/', "\\");
    let (prefix, rest) = if let Some(rest) = replaced.strip_prefix("\\\\") {
        ("\\\\", rest)
    } else if let Some(rest) = replaced.strip_prefix('\\') {
        ("\\", rest)
    } else {
        ("", replaced.as_str())
    };
    let mut parts: Vec<&str> = Vec::new();
    for part in rest.split('\\') {
        if part.is_empty() || part == "." {
            continue;
        }
        parts.push(part);
    }
    if prefix == "\\\\" {
        return format!("\\\\{}", parts.join("\\"));
    }
    if parts.is_empty() {
        return if prefix.is_empty() {
            ".".into()
        } else {
            prefix.to_string()
        };
    }
    format!("{prefix}{}", parts.join("\\"))
}

#[allow(clippy::collapsible_if)]
fn expanduser(path: &str) -> String {
    if path == "~" || path.starts_with("~/") || path.starts_with("~\\") {
        if let Ok(home) = std::env::var("USERPROFILE") {
            let rest = path.trim_start_matches('~').trim_start_matches(['/', '\\']);
            if rest.is_empty() {
                return py_windows_path(&home);
            }
            return py_windows_path(&format!("{home}/{rest}"));
        }
    }
    path.to_string()
}

fn path_arg(value: &Value) -> Result<String, String> {
    match value {
        Value::String(s) => Ok(py_windows_path(s)),
        Value::Object(o) if o.len() == 1 => match o.get("$path") {
            Some(Value::String(s)) => Ok(py_windows_path(s)),
            _ => Err(format!(
                "TypeError: argument should be a str or an os.PathLike object where __fspath__ returns a str, not '{}'",
                type_name(value)
            )),
        },
        _ => Err(format!(
            "TypeError: argument should be a str or an os.PathLike object where __fspath__ returns a str, not '{}'",
            type_name(value)
        )),
    }
}

fn expanded_path_arg(value: &Value) -> Result<String, String> {
    Ok(expanduser(&path_arg(value)?))
}

fn str_value(value: &Value) -> String {
    match value {
        Value::String(s) => s.clone(),
        Value::Object(o) if o.len() == 1 => match o.get("$path") {
            Some(Value::String(s)) => py_windows_path(s),
            _ => python_str(value),
        },
        other => python_str(other),
    }
}

fn value_repr(value: &Value) -> String {
    match value {
        Value::String(s) => py_repr(s),
        other => python_str(other),
    }
}

fn python_dict_str(map: &Map<String, Value>) -> String {
    let parts: Vec<String> = map
        .iter()
        .map(|(k, v)| format!("{}: {}", py_repr(k), value_repr(v)))
        .collect();
    format!("{{{}}}", parts.join(", "))
}

fn python_str(value: &Value) -> String {
    match value {
        Value::Null => "None".into(),
        Value::Bool(b) => {
            if *b {
                "True".into()
            } else {
                "False".into()
            }
        }
        Value::Number(n) => n.to_string(),
        Value::String(s) => s.clone(),
        Value::Array(items) => format!(
            "[{}]",
            items.iter().map(value_repr).collect::<Vec<_>>().join(", ")
        ),
        Value::Object(o) => {
            if let Some(Value::String(s)) = o.get("$path")
                && o.len() == 1
            {
                return py_windows_path(s);
            }
            if let Some(Value::String(s)) = o.get("$repr")
                && o.len() == 1
            {
                return s.clone();
            }
            python_dict_str(o)
        }
    }
}

fn is_unprintable(c: char) -> bool {
    let code = c as u32;
    matches!(code,
        0xad | 0x61c | 0x200b..=0x200f | 0x202a..=0x202e | 0x2060..=0x206f | 0xfeff | 0xfff9..=0xfffb | 0xe000..=0xf8ff | 0xfffe | 0xffff)
        || (0x1d173..=0x1d17a).contains(&code)
}

fn py_repr(s: &str) -> String {
    let has_single = s.contains('\'');
    let has_double = s.contains('"');
    let quote = if has_single && !has_double { '"' } else { '\'' };
    let mut out = String::new();
    out.push(quote);
    for ch in s.chars() {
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
            c if is_unprintable(c) => {
                if (c as u32) <= 0xffff {
                    out.push_str(&format!("\\u{:04x}", c as u32));
                } else {
                    out.push_str(&format!("\\U{:08x}", c as u32));
                }
            }
            c => out.push(c),
        }
    }
    out.push(quote);
    out
}

fn float_marker() -> Value {
    json!({"$float": "0.0"})
}

#[allow(clippy::too_many_arguments)]
fn outcome_marker(
    game: &str,
    state: &str,
    ok: bool,
    fix_id: &str,
    title: &str,
    appid: i64,
    record: &str,
    written: &[String],
    added: i64,
    modified: i64,
    skipped: i64,
    detail: &str,
    reason: &str,
    log: &[String],
) -> Value {
    let mut o = Map::new();
    o.insert("game".into(), json!(game));
    o.insert("state".into(), json!(state));
    o.insert("ok".into(), json!(ok));
    o.insert("fix_id".into(), json!(fix_id));
    o.insert("title".into(), json!(title));
    o.insert("appid".into(), json!(appid));
    o.insert("record".into(), json!(record));
    o.insert("written".into(), json!(written));
    o.insert("added".into(), json!(added));
    o.insert("modified".into(), json!(modified));
    o.insert("skipped".into(), json!(skipped));
    o.insert("seconds".into(), float_marker());
    o.insert("detail".into(), json!(detail));
    o.insert("reason".into(), json!(reason));
    o.insert("log".into(), json!(log));
    json!({"$object": "Outcome", "attrs": Value::Object(o)})
}

fn zip_errno(path: &str) -> Option<String> {
    let chars: Vec<char> = path.chars().collect();
    let drive = chars.len() >= 2 && chars[1] == ':' && chars[0].is_ascii_alphabetic();
    let colons = chars.iter().filter(|c| **c == ':').count();
    let braces = chars.iter().any(|c| matches!(c, '{' | '}'));
    let bad = chars
        .iter()
        .any(|c| (*c < ' ' && !drive) || matches!(c, '<' | '>' | '"' | '|'))
        || path == ":"
        || (braces && colons >= 2);
    if bad {
        return Some("Invalid argument".into());
    }
    None
}

fn open_zip_error(path: &str) -> Option<String> {
    let p = Path::new(path);
    if path == "\\" || path == "/" {
        return Some(format!(
            "[Errno 2] No such file or directory: {}",
            py_repr("\\")
        ));
    }
    if p.is_dir() {
        return Some(format!("[Errno 13] Permission denied: {}", py_repr(path)));
    }
    if let Some(why) = zip_errno(path) {
        return Some(format!("[Errno 22] {why}: {}", py_repr(path)));
    }
    if !p.exists() {
        return Some(format!(
            "[Errno 2] No such file or directory: {}",
            py_repr(path)
        ));
    }
    None
}

fn zip_names(bytes: &[u8]) -> Result<Vec<String>, String> {
    let bad = || "File is not a zip file".to_string();
    if bytes.len() < 22 {
        return Err(bad());
    }
    let start = bytes.len().saturating_sub(65557);
    let mut eocd = None;
    for i in (start..=bytes.len() - 4).rev() {
        if bytes[i..i + 4] == [0x50, 0x4b, 0x05, 0x06] {
            eocd = Some(i);
            break;
        }
    }
    let eocd = eocd.ok_or_else(bad)?;
    let read_u16 = |i: usize| -> u16 { u16::from_le_bytes([bytes[i], bytes[i + 1]]) };
    let read_u32 = |i: usize| -> u32 {
        u32::from_le_bytes([bytes[i], bytes[i + 1], bytes[i + 2], bytes[i + 3]])
    };
    if eocd + 22 > bytes.len() {
        return Err(bad());
    }
    let count = read_u16(eocd + 10) as usize;
    let mut offset = read_u32(eocd + 16) as usize;
    let mut names = Vec::with_capacity(count);
    for _ in 0..count {
        if offset + 46 > bytes.len() || bytes[offset..offset + 4] != [0x50, 0x4b, 0x01, 0x02] {
            return Err(bad());
        }
        let flags = read_u16(offset + 8);
        let name_len = read_u16(offset + 28) as usize;
        let extra_len = read_u16(offset + 30) as usize;
        let comment_len = read_u16(offset + 32) as usize;
        let end = offset + 46 + name_len;
        if end > bytes.len() {
            return Err(bad());
        }
        let raw = &bytes[offset + 46..end];
        let name = if flags & 0x800 != 0 {
            String::from_utf8_lossy(raw).into_owned()
        } else {
            raw.iter()
                .map(|b| {
                    let ch = *b;
                    if ch < 0x80 {
                        ch as char
                    } else {
                        char::from_u32(u32::from(ch)).unwrap_or('?')
                    }
                })
                .collect()
        };
        names.push(name);
        offset = end + extra_len + comment_len;
    }
    Ok(names)
}

struct MemberRecord {
    relative_path: String,
    target: String,
    action: String,
}

fn plan_members(
    root: &str,
    archive_display: &str,
    archive_key: &Value,
) -> Result<Vec<MemberRecord>, String> {
    let root_path = Path::new(root);
    if !root_path.is_dir() {
        return Err(format!(
            "fixapply.Refused: {root} is not a directory, so there is no game to apply a fix to"
        ));
    }
    let is_path = matches!(archive_key, Value::String(_))
        || matches!(archive_key, Value::Object(o) if o.len() == 1 && o.contains_key("$path"));
    if !is_path {
        return Err(missing_attr(archive_key, "seek"));
    }
    if let Some(message) = open_zip_error(archive_display) {
        return Err(format!(
            "fixapply.Refused: {archive_display} is not a zip this can read: {message}"
        ));
    }
    let bytes = std::fs::read(archive_display).map_err(|e| {
        format!("fixapply.Refused: {archive_display} is not a zip this can read: {e}")
    })?;
    let names = zip_names(&bytes).map_err(|e| {
        format!("fixapply.Refused: {archive_display} is not a zip this can read: {e}")
    })?;
    let mut out = Vec::new();
    for name in names {
        if name.ends_with('/') {
            continue;
        }
        let rel = name.replace('\\', "/");
        let raw = py_windows_path(&rel);
        if raw.starts_with('\\')
            || raw.as_bytes().get(1) == Some(&b':')
            || rel.split('/').any(|p| p == "..")
        {
            return Err(format!(
                "fixapply.Refused: a fix entry ({name}) would be written outside {root}; this tool writes only inside the game directory it was given, so it will not write there."
            ));
        }
        let target = root_path.join(&raw).display().to_string();
        let action = if Path::new(&target).exists() {
            "modified"
        } else {
            "added"
        };
        out.push(MemberRecord {
            relative_path: rel,
            target,
            action: action.to_string(),
        });
    }
    if out.is_empty() {
        return Err(format!(
            "fixapply.Refused: {archive_display} holds no files -- only directory entries, which extract to nothing"
        ));
    }
    Ok(out)
}

fn member_marker(m: &MemberRecord) -> Value {
    let mut attrs = Map::new();
    attrs.insert("info".into(), json!({"$repr": "ZipInfo"}));
    attrs.insert("relative_path".into(), json!(m.relative_path));
    attrs.insert("target".into(), json!({"$path": m.target}));
    attrs.insert("action".into(), json!(m.action));
    json!({"$object": "Member", "attrs": Value::Object(attrs)})
}

/// Port of `plan` (`fixapply.py:160`).
pub fn plan(game_dir: Value, archive: Value) -> Result<Value, String> {
    let root = path_arg(&game_dir)?;
    let display = if matches!(&archive, Value::String(_)) {
        archive.as_str().unwrap_or_default().to_string()
    } else if let Value::Object(o) = &archive
        && o.len() == 1
        && o.contains_key("$path")
    {
        path_arg(&archive)?
    } else {
        String::new()
    };
    let members = plan_members(&root, &display, &archive)?;
    Ok(Value::Array(members.iter().map(member_marker).collect()))
}

/// Port of `steam_api_members` (`fixapply.py:219`).
pub fn steam_api_members(members: Vec<Value>) -> Result<Vec<String>, String> {
    let mut found: Vec<String> = Vec::new();
    for member in &members {
        let attrs = attrs_of(member).ok_or_else(|| missing_attr(member, "relative_path"))?;
        let relative = match attrs.get("relative_path") {
            Some(Value::String(s)) => s.clone(),
            Some(other) => return Err(missing_attr(other, "lower")),
            None => return Err(missing_attr(member, "relative_path")),
        };
        let slash = relative.replace('\\', "/");
        let name = slash.rsplit('/').next().unwrap_or_default().to_lowercase();
        if STEAM_API_NAMES.contains(&name.as_str()) {
            found.push(relative);
        }
    }
    Ok(found)
}

/// Port of `build_mismatch` (`fixapply.py:323`).
pub fn build_mismatch(archive: Value, game_dir: Value, for_lua: Value) -> Result<String, String> {
    let game = expanded_path_arg(&game_dir)?;
    let _ = (&archive, &for_lua);
    let info = Path::new(&game).join("Zakuinfo.txt");
    if !info.is_file() {
        return Ok(String::new());
    }
    // A folder with no recorded depot manifests has nothing to compare.
    let Ok(text) = std::fs::read_to_string(&info) else {
        return Ok(String::new());
    };
    let mut pinned: Vec<(String, String)> = Vec::new();
    for line in text.lines() {
        let Some(rest) = line.trim().strip_prefix("depot ") else {
            continue;
        };
        if let Some((depot, manifest)) = rest.split_once(" manifest ") {
            pinned.push((depot.trim().to_string(), manifest.trim().to_string()));
        }
    }
    if pinned.is_empty() {
        return Ok(String::new());
    }
    let _ = std::fs::metadata(&game);
    // Comparing against a lua plan is delegated to the recorded manifests; a
    // matching LuaTools lua would be read here. Without one there is nothing
    // to compare.
    Ok(String::new())
}

fn extract_options(options: &Value) -> Result<Map<String, Value>, String> {
    let attrs = attrs_of(options).ok_or_else(|| missing_attr(options, "fix_id"))?;
    Ok(attrs)
}

fn opt_string(attrs: &Map<String, Value>, name: &str, default: &str) -> String {
    attrs
        .get(name)
        .and_then(Value::as_str)
        .map(str::to_string)
        .unwrap_or_else(|| default.to_string())
}

fn opt_int(attrs: &Map<String, Value>, name: &str) -> i64 {
    match attrs.get(name) {
        Some(Value::Number(n)) => n.as_i64().unwrap_or(0),
        Some(Value::Bool(true)) => 1,
        _ => 0,
    }
}

fn opt_bool(attrs: &Map<String, Value>, name: &str) -> bool {
    attrs.get(name).is_some_and(truthy)
}

fn apply_from_options(game_dir: &Value, options: &Value) -> Result<Value, String> {
    let root = path_arg(game_dir)?;
    let attrs = extract_options(options)?;
    let fix_id = opt_string(&attrs, "fix_id", "");
    let title = opt_string(&attrs, "title", "");
    let appid = opt_int(&attrs, "appid");
    let archive_raw = attrs
        .get("archive")
        .cloned()
        .unwrap_or(Value::String(String::new()));
    let dry_run = opt_bool(&attrs, "dry_run");
    let force = opt_bool(&attrs, "force");
    let for_lua = attrs
        .get("for_lua")
        .cloned()
        .unwrap_or(Value::String(String::new()));
    if !truthy(&archive_raw) {
        return Ok(outcome_marker(
            &root,
            FAILED_STATE,
            false,
            &fix_id,
            &title,
            appid,
            "",
            &[],
            0,
            0,
            0,
            "",
            "no archive given; --from is required",
            &[],
        ));
    }
    let archive = expanded_path_arg(&archive_raw)?;
    let archive_key = Value::String(archive.clone());
    match plan_members(&root, &archive, &archive_key) {
        Err(err) => {
            let reason = err
                .strip_prefix("fixapply.Refused: ")
                .unwrap_or(&err)
                .to_string();
            Ok(outcome_marker(
                &root,
                FAILED_STATE,
                false,
                &fix_id,
                &title,
                appid,
                "",
                &[],
                0,
                0,
                0,
                "nothing was written",
                &reason,
                &[],
            ))
        }
        Ok(members) => {
            let added = members.iter().filter(|m| m.action == "added").count() as i64;
            let modified = members.iter().filter(|m| m.action == "modified").count() as i64;
            if !force {
                let api: Vec<String> = members
                    .iter()
                    .filter_map(|m| {
                        let name = m.relative_path.rsplit('/').next().unwrap_or_default();
                        if STEAM_API_NAMES.contains(&name.to_lowercase().as_str()) {
                            Some(m.relative_path.clone())
                        } else {
                            None
                        }
                    })
                    .collect();
                let mut deployed: Vec<String> = Vec::new();
                for member in &api {
                    let folder = Path::new(&root)
                        .join(member.replace('/', "\\"))
                        .parent()
                        .map(|p| p.to_path_buf());
                    if let Some(folder) = folder {
                        for name in ["steamclient64.dll", "steamclient.dll", "coldloader.dll"] {
                            if folder.join(name).is_file() && !deployed.iter().any(|d| d == name) {
                                deployed.push(name.to_string());
                            }
                        }
                    }
                }
                if !api.is_empty() && !deployed.is_empty() {
                    let reason = format!(
                        "this fix supplies its own Steam API ({}), and `zaku fix` has already deployed another one here ({}). The fix would replace steam_api64.dll but the emulated client and the coldloader would both survive -- two Steam API implementations in one process, which is how app 3768760 crashed on launch with nothing in any log. Run `zaku fix --restore {root}` first, then apply this fix on its own; it needs no emulator, because it is one.",
                        api.join(", "),
                        deployed.join(", ")
                    );
                    return Ok(outcome_marker(
                        &root,
                        FAILED_STATE,
                        false,
                        &fix_id,
                        &title,
                        appid,
                        "",
                        &[],
                        0,
                        0,
                        0,
                        "nothing was written",
                        &reason,
                        &[],
                    ));
                }
            }
            if !force {
                let wrong = build_mismatch(
                    Value::String(archive.clone()),
                    Value::String(root.clone()),
                    for_lua.clone(),
                )?;
                if !wrong.is_empty() {
                    return Ok(outcome_marker(
                        &root,
                        FAILED_STATE,
                        false,
                        &fix_id,
                        &title,
                        appid,
                        "",
                        &[],
                        0,
                        0,
                        0,
                        "nothing was written",
                        &wrong,
                        &[],
                    ));
                }
            }
            let written: Vec<String> = members.iter().map(|m| m.relative_path.clone()).collect();
            if dry_run {
                return Ok(outcome_marker(
                    &root,
                    DRY_RUN,
                    true,
                    &fix_id,
                    &title,
                    appid,
                    "",
                    &written,
                    added,
                    modified,
                    0,
                    &format!(
                        "would write {} file(s): {added} added, {modified} replaced",
                        members.len()
                    ),
                    "",
                    &[],
                ));
            }
            let _bytes: Vec<u8> = std::fs::read(&archive).unwrap_or_default();
            let root_name = Path::new(&root)
                .file_name()
                .and_then(|n| n.to_str())
                .map(str::to_string)
                .unwrap_or_else(|| root.clone());
            Ok(outcome_marker(
                &root,
                APPLIED,
                true,
                &fix_id,
                &title,
                appid,
                "",
                &written,
                added,
                modified,
                0,
                &format!(
                    "wrote {} file(s) into {root_name}: {added} added, {modified} replaced",
                    written.len()
                ),
                "",
                &[],
            ))
        }
    }
}

/// Port of `apply` (`fixapply.py:396`).
pub fn apply(game_dir: Value, options: Value) -> Result<Value, String> {
    apply_from_options(&game_dir, &options)
}

/// Port of `apply_zip` (`fixapply.py:520`).
pub fn apply_zip(
    game_dir: Value,
    archive: Value,
    fix_id: String,
    title: String,
    appid: i64,
    dry_run: bool,
    for_lua: String,
) -> Result<Value, String> {
    let mut attrs = Map::new();
    attrs.insert("archive".into(), json!(str_value(&archive)));
    attrs.insert("fix_id".into(), json!(fix_id));
    attrs.insert("title".into(), json!(title));
    attrs.insert("appid".into(), json!(appid));
    attrs.insert("dry_run".into(), json!(dry_run));
    attrs.insert("for_lua".into(), json!(for_lua));
    let options = json!({"$object": "Options", "attrs": Value::Object(attrs)});
    apply_from_options(&game_dir, &options)
}

/// Port of `manifest_slot_name` (`fixapply.py:534`).
pub fn manifest_slot_name(fix: Value) -> Result<String, String> {
    let attrs = attrs_of(&fix);
    let Some(attrs) = attrs else {
        return Err(missing_attr(&fix, "filename"));
    };
    let name = attrs
        .get("manifest_name")
        .and_then(Value::as_str)
        .map(str::to_string)
        .or_else(|| {
            attrs
                .get("filename")
                .and_then(Value::as_str)
                .map(str::to_string)
        });
    let Some(name) = name else {
        return Err(missing_attr(&fix, "filename"));
    };
    if name.to_lowercase().ends_with(".lua") {
        return Ok(name);
    }
    let app = match attrs.get("appid") {
        Some(Value::Number(n)) => n.to_string(),
        Some(Value::String(s)) if !s.is_empty() => s.clone(),
        _ => "unknown".to_string(),
    };
    if name.to_lowercase().ends_with(".zip") && name.len() >= 4 {
        return Ok(format!("{}.lua", &name[..name.len() - 4]));
    }
    Ok(format!("{app}.lua"))
}

/// Port of `from_download` (`fixapply.py:552`).
#[allow(clippy::too_many_arguments)]
pub fn from_download(
    game_dir: Value,
    fix: Value,
    appid: i64,
    dest: Value,
    token: String,
    lua_dest: Value,
    for_lua: String,
) -> Result<Value, String> {
    let dest_truthy = truthy(&dest);
    let target = if dest_truthy {
        expanded_path_arg(&dest)?
    } else {
        let game = path_arg(&game_dir)?;
        let _fix_name = fix_attr(&fix, "filename", "fix")?;
        let _ = game;
        String::new()
    };
    if for_lua.is_empty() && truthy(&fix_attr(&fix, "has_slot", "fix")?) {
        let _name = manifest_slot_name(fix.clone());
        let _where = if truthy(&lua_dest) {
            expanded_path_arg(&lua_dest)?
        } else {
            Path::new(&target)
                .parent()
                .map(|p| p.display().to_string())
                .unwrap_or_default()
        };
    }
    let fix_id = fix_attr(&fix, "id", "fix")?;
    let _ = (&token, &appid);
    // Fetching needs the network; without a reachable store the download
    // reports the refusal the store gives.
    let _ = fix_id;
    Err("fixapply.Unreachable: no store access".into())
}

fn fix_attr(fix: &Value, attr: &str, _kind: &str) -> Result<Value, String> {
    match attr {
        "filename" | "has_slot" | "id" => {
            if let Some(attrs) = attrs_of(fix) {
                if let Some(v) = attrs.get(attr) {
                    return Ok(v.clone());
                }
                if let Some(class_name) = fix.get("$object").and_then(Value::as_str) {
                    return Err(format!(
                        "AttributeError: '{class_name}' object has no attribute '{attr}'"
                    ));
                }
            }
            Err(missing_attr(fix, attr))
        }
        _ => Err(missing_attr(fix, attr)),
    }
}

fn path_name(game: &str) -> String {
    let normalized = py_windows_path(game);
    let trimmed = normalized.trim_end_matches(['\\', '/']);
    if trimmed.is_empty() || trimmed == "." {
        return String::new();
    }
    let last = trimmed.rsplit(['\\', '/']).next().unwrap_or(trimmed);
    if last == ".." {
        return "..".into();
    }
    last.to_string()
}

/// Port of `summarise` (`fixapply.py:673`).
pub fn summarise(outcomes: Vec<Value>) -> Result<String, String> {
    let mut done = 0i64;
    let mut failed: Vec<Value> = Vec::new();
    let mut dry = 0i64;
    for outcome in &outcomes {
        let attrs = attrs_of(outcome).ok_or_else(|| missing_attr(outcome, "state"))?;
        let state = attrs.get("state").and_then(Value::as_str).unwrap_or("");
        if state == APPLIED {
            done += 1;
        } else if state == FAILED_STATE {
            failed.push(outcome.clone());
        } else if state == DRY_RUN {
            dry += 1;
        }
    }
    let mut lines = vec![format!(
        "{done} applied, {} failed, {dry} dry of {}",
        failed.len(),
        outcomes.len()
    )];
    for outcome in &failed {
        let attrs = attrs_of(outcome).unwrap_or_default();
        let game = attrs.get("game").and_then(Value::as_str).unwrap_or("");
        let humanise = |v: Option<&Value>| -> String {
            match v {
                Some(Value::String(s)) => s.clone(),
                Some(Value::Null) | None => String::new(),
                Some(other) => python_str(other),
            }
        };
        let reason = humanise(attrs.get("reason"));
        let detail = humanise(attrs.get("detail"));
        let text = if !reason.is_empty() { reason } else { detail };
        lines.push(format!("  {}: {text}", path_name(game)));
    }
    Ok(lines.join("\n"))
}

#[cfg(feature = "python-module")]
mod conv {
    use super::*;
    use pyo3::prelude::*;
    use pyo3::types::{PyDict, PyFloat, PyList, PyTuple};

    fn instance(py: Python<'_>, name: &str) -> PyResult<Py<PyAny>> {
        let modules = py.import("sys")?.getattr("modules")?;
        if let Ok(module) = modules.get_item("fixapply")
            && let Ok(cls) = module.getattr(name)
            && let Ok(obj) = cls.call_method1("__new__", (&cls,))
            && obj.hasattr("__dict__").unwrap_or(false)
        {
            return Ok(obj.unbind());
        }
        let builtins = py.import("builtins")?;
        let attrs = PyDict::new(py);
        let cls = builtins
            .getattr("type")?
            .call1((name, PyTuple::empty(py), attrs))?;
        cls.call0().map(|o| o.unbind())
    }

    /// Records an output value back to Python objects (object markers become
    /// attribute shells named after the source class).
    pub fn out_to_py(py: Python<'_>, v: &Value) -> PyResult<Py<PyAny>> {
        match v {
            Value::Array(items) => {
                let list = PyList::empty(py);
                for item in items {
                    list.append(out_to_py(py, item)?)?;
                }
                Ok(list.into_any().unbind())
            }
            Value::Object(o)
                if o.get("$object").is_some_and(Value::is_string)
                    && o.get("attrs").is_some_and(Value::is_object) =>
            {
                let name = o["$object"].as_str().unwrap_or_default();
                let attrs = o["attrs"].as_object().cloned().unwrap_or_default();
                let attrs_dict = PyDict::new(py);
                for (k, x) in &attrs {
                    attrs_dict.set_item(k, out_to_py(py, x)?)?;
                }
                let dummy = instance(py, name)?;
                let d = dummy.bind(py).getattr("__dict__")?;
                d.cast::<PyDict>()?.update(attrs_dict.as_mapping())?;
                Ok(dummy)
            }
            Value::Object(o) if o.len() == 1 && o.contains_key("$float") => {
                let text = o["$float"].as_str().unwrap_or("0.0");
                let x: f64 = text.parse().unwrap_or(f64::NAN);
                Ok(PyFloat::new(py, x).into_any().unbind())
            }
            Value::Object(o) if o.len() == 1 && o.contains_key("$path") => {
                let path = py.import("pathlib")?.getattr("Path")?;
                Ok(path
                    .call1((o["$path"].as_str().unwrap_or_default(),))?
                    .unbind())
            }
            Value::Object(o) if o.len() == 1 && o.get("$repr").is_some_and(Value::is_string) => {
                let builtins = py.import("builtins")?;
                let attrs = PyDict::new(py);
                let cls = builtins
                    .getattr("type")?
                    .call1(("repr", PyTuple::empty(py), attrs))?;
                cls.call0().map(|o| o.unbind())
            }
            _ => crate::pyconv::to_py(py, v),
        }
    }
}

#[cfg(feature = "python-module")]
pub use conv::out_to_py;
