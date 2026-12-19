//! The Rust port of `autopatch.py`: put gbe_fork in a game directory and say
//! whether it worked.

#![forbid(unsafe_code)]

use serde_json::{Map, Value, json};
use std::path::{Path, PathBuf};

const PATCHED: &str = "patched";
const FAILED_STATE: &str = "failed";
const DRY_RUN: &str = "would";
const DEFAULT_PARALLEL: i64 = 2;
const API_NAMES: [&str; 2] = ["steam_api.dll", "steam_api64.dll"];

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
            if let Some(Value::Object(attrs)) = map.get("$object")
                && map.get("$object").is_some_and(Value::is_object)
            {
                let _ = attrs;
                return "dict".into();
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

fn is_options(value: &Value) -> bool {
    matches!(value, Value::Object(o) if o.get("$object").and_then(Value::as_str) == Some("Options"))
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

fn field<'a>(attrs: &'a Map<String, Value>, name: &str, default: &'a Value) -> &'a Value {
    attrs.get(name).unwrap_or(default)
}

fn as_string(value: &Value) -> Option<String> {
    value.as_str().map(str::to_string)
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

fn path_text(value: &Value) -> Result<String, String> {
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

fn float_marker(value: f64) -> Value {
    json!({"$float": format!("{value:.1}")})
}

#[allow(clippy::too_many_arguments)]
fn outcome_marker(
    game: &str,
    state: &str,
    ok: bool,
    detected: &str,
    emulated: &[String],
    unpacked: &[String],
    appid: i64,
    detail: &str,
    reason: &str,
    log: &[String],
    seconds: f64,
) -> Value {
    let mut o = Map::new();
    o.insert("game".into(), json!(game));
    o.insert("state".into(), json!(state));
    o.insert("ok".into(), json!(ok));
    o.insert("detected".into(), json!(detected));
    o.insert("emulated".into(), json!(emulated));
    o.insert("unpacked".into(), json!(unpacked));
    o.insert("appid".into(), json!(appid));
    o.insert("detail".into(), json!(detail));
    o.insert("reason".into(), json!(reason));
    o.insert("log".into(), json!(log));
    o.insert("seconds".into(), float_marker(seconds));
    json!({"$object": "Outcome", "attrs": Value::Object(o)})
}

fn describe(outcome: &Value) -> Result<String, String> {
    let attrs = attrs_of(outcome).ok_or_else(|| missing_attr(outcome, "describe"))?;
    let empty_s = Value::String(String::new());
    let empty_list = Value::Array(Vec::new());
    let game = as_string(field(&attrs, "game", &empty_s)).unwrap_or_default();
    let state = as_string(field(&attrs, "state", &empty_s)).unwrap_or_default();
    let detected = as_string(field(&attrs, "detected", &empty_s)).unwrap_or_default();
    let detail = as_string(field(&attrs, "detail", &empty_s)).unwrap_or_default();
    let reason = as_string(field(&attrs, "reason", &empty_s)).unwrap_or_default();
    let appid = field(&attrs, "appid", &Value::Number(0.into()))
        .as_i64()
        .unwrap_or(0);
    let emulated: Vec<String> = field(&attrs, "emulated", &empty_list)
        .as_array()
        .map(|a| a.iter().filter_map(as_string).collect())
        .unwrap_or_default();
    let unpacked: Vec<String> = field(&attrs, "unpacked", &empty_list)
        .as_array()
        .map(|a| a.iter().filter_map(as_string).collect())
        .unwrap_or_default();
    let mut lines = vec![format!("{game}: {state}")];
    if !detected.is_empty() {
        lines.push(format!("  detected: {detected}"));
    }
    if !emulated.is_empty() {
        lines.push(format!("  replaced: {}", emulated.join(", ")));
    }
    if !unpacked.is_empty() {
        lines.push(format!("  unpacked: {}", unpacked.join(", ")));
    }
    if appid != 0 {
        lines.push(format!("  app id:   {appid}"));
    }
    for (label, text) in [("detail", &detail), ("reason", &reason)] {
        if !text.is_empty() {
            lines.push(format!("  {label}:   {text}"));
        }
    }
    Ok(lines.join("\n"))
}

fn note(message: &str) {
    use std::io::Write;
    let _ = writeln!(std::io::stderr(), "  .. {message}");
    let _ = std::io::stderr().flush();
}

struct Options {
    appid: i64,
    gbe_dir: String,
    force_interfaces: bool,
    dry_run: bool,
    restore: bool,
    force: bool,
    zakuro_dir: String,
    patcher: String,
    backend: String,
    rune_profile: String,
    rune_drm: String,
    rune_mode: String,
}

fn options_attrs(options: &Option<Value>) -> Result<Map<String, Value>, String> {
    match options {
        None => Ok(Map::new()),
        Some(v) if !truthy(v) => Ok(Map::new()),
        Some(v) if is_options(v) => Ok(attrs_of(v).unwrap_or_default()),
        Some(v) => Err(missing_attr(v, "appid")),
    }
}

fn opt_bool(attrs: &Map<String, Value>, name: &str, default: bool) -> bool {
    attrs.get(name).map(truthy).unwrap_or(default)
}

fn opt_string(attrs: &Map<String, Value>, name: &str, default: &str) -> String {
    attrs
        .get(name)
        .and_then(Value::as_str)
        .map(str::to_string)
        .unwrap_or_else(|| default.to_string())
}

fn options_from(options: &Option<Value>) -> Result<Options, String> {
    let attrs = options_attrs(options)?;
    let appid = match attrs.get("appid") {
        Some(Value::Number(n)) => n.as_i64().unwrap_or(0),
        Some(v) if truthy(v) => v.as_str().and_then(|s| s.parse().ok()).unwrap_or(0),
        _ => 0,
    };
    let mut patcher = opt_string(&attrs, "patcher", "");
    if patcher.is_empty() {
        patcher = "zaku".into();
    }
    Ok(Options {
        appid,
        gbe_dir: opt_string(&attrs, "gbe_dir", ""),
        force_interfaces: opt_bool(&attrs, "force_interfaces", false),
        dry_run: opt_bool(&attrs, "dry_run", false),
        restore: opt_bool(&attrs, "restore", false),
        force: opt_bool(&attrs, "force", false),
        zakuro_dir: opt_string(&attrs, "zakuro_dir", ""),
        patcher,
        backend: opt_string(&attrs, "backend", ""),
        rune_profile: opt_string(&attrs, "rune_profile", ""),
        rune_drm: opt_string(&attrs, "rune_drm", ""),
        rune_mode: opt_string(&attrs, "rune_mode", ""),
    })
}

fn say(emit: &Option<Value>, log: &mut Vec<String>, message: &str) -> Result<(), String> {
    log.push(message.to_string());
    match emit {
        None => {
            note(message);
            Ok(())
        }
        Some(Value::Null) => Err("TypeError: 'NoneType' object is not callable".into()),
        Some(v) => Err(format!(
            "TypeError: '{}' object is not callable",
            type_name(v)
        )),
    }
}

fn walk_files(root: &Path) -> Vec<PathBuf> {
    let mut found: Vec<PathBuf> = Vec::new();
    let mut stack = vec![root.to_path_buf()];
    while let Some(dir) = stack.pop() {
        let Ok(entries) = std::fs::read_dir(&dir) else {
            continue;
        };
        for entry in entries.flatten() {
            let path = entry.path();
            if path.is_dir() {
                stack.push(path);
            } else if path.is_file() {
                found.push(path);
            }
        }
    }
    found.sort();
    found
}

fn api_dlls(root: &Path) -> Vec<PathBuf> {
    let mut out = Vec::new();
    for path in walk_files(root) {
        if let Some(name) = path.file_name().and_then(|n| n.to_str())
            && API_NAMES.iter().any(|n| n.eq_ignore_ascii_case(name))
        {
            out.push(path);
        }
    }
    out
}

fn appid_of(root: &Path) -> i64 {
    let Ok(raw) = std::fs::read_to_string(root.join("steam_appid.txt")) else {
        return 0;
    };
    raw.trim().parse::<i64>().unwrap_or(0)
}

fn infer_appid(root: &Path) -> (i64, Vec<String>) {
    let mut found: Vec<String> = Vec::new();
    let mut appid = 0i64;
    let mut record = |value: &str, source: &str| {
        if let Ok(number) = value.trim().parse::<i64>()
            && number > 0
        {
            if !found.iter().any(|s| s == source) {
                found.push(source.to_string());
            }
            if appid == 0 {
                appid = number;
            }
        }
    };
    if let Ok(raw) = std::fs::read_to_string(root.join("steam_appid.txt")) {
        record(&raw, "steam_appid.txt");
    }
    let settings = root.join("steam_settings");
    if let Ok(raw) = std::fs::read_to_string(settings.join("steam_appid.txt")) {
        record(&raw, "steam_settings/steam_appid.txt");
    }
    if let Ok(raw) = std::fs::read_to_string(settings.join("configs.app.ini")) {
        for line in raw.lines() {
            if let Some((key, value)) = line.split_once('=')
                && key.trim() == "appid"
            {
                record(value, "steam_settings/configs.app.ini");
            }
        }
    }
    (appid, found)
}

fn foreign_findings(root: &Path) -> Vec<(String, String)> {
    let mut out = Vec::new();
    for path in walk_files(root) {
        let name = path
            .file_name()
            .and_then(|n| n.to_str())
            .unwrap_or_default()
            .to_ascii_lowercase();
        let kind = if name == "steam_emu.ini" {
            Some("config")
        } else if name.ends_with(".rne") {
            Some("backup")
        } else {
            None
        };
        if let Some(kind) = kind
            && let Ok(rel) = path.strip_prefix(root)
        {
            out.push((kind.to_string(), rel.display().to_string()));
        }
    }
    out
}

fn exe_paths(root: &Path) -> Vec<PathBuf> {
    walk_files(root)
        .into_iter()
        .filter(|p| {
            p.extension()
                .and_then(|e| e.to_str())
                .is_some_and(|e| e.eq_ignore_ascii_case("exe"))
        })
        .collect()
}

#[allow(clippy::type_complexity)]
fn finish(
    root: &str,
    opts: &Options,
    state: &str,
    ok: bool,
    detected: &str,
    unpacked: &[String],
    emulated: &[String],
    detail: &str,
    reason: &str,
    log: &[String],
) -> Value {
    let declared = appid_of(Path::new(root));
    let appid = if declared != 0 { declared } else { opts.appid };
    outcome_marker(
        root, state, ok, detected, emulated, unpacked, appid, detail, reason, log, 0.0,
    )
}

fn tuple_parts(value: &Value) -> (Value, Value) {
    match value.get("$tuple").and_then(Value::as_array) {
        Some(items) => (
            items.first().cloned().unwrap_or(Value::Null),
            items.get(1).cloned().unwrap_or(Value::Null),
        ),
        None => (Value::Null, Value::Null),
    }
}

fn result_fields(value: &Value) -> (bool, String, Vec<String>) {
    let attrs = attrs_of(value).unwrap_or_default();
    let ok = attrs.get("ok").is_some_and(truthy);
    let message = attrs
        .get("message")
        .and_then(Value::as_str)
        .unwrap_or_default()
        .to_string();
    let changed = attrs
        .get("changed")
        .and_then(Value::as_array)
        .map(|items| {
            items
                .iter()
                .filter_map(|item| item.as_str().map(str::to_string))
                .collect()
        })
        .unwrap_or_default();
    (ok, message, changed)
}

fn resolve_appid(root: &str, supplied: i64) -> (i64, Vec<String>) {
    if supplied != 0 {
        return (supplied, vec!["--appid".to_string()]);
    }
    let (appid, mut sources) = match goldberg_rs::port::infer_appid(Value::String(root.to_string()))
    {
        Ok(value) => {
            let (first, second) = tuple_parts(&value);
            let number = first.as_i64().unwrap_or(0);
            let sources = second
                .as_array()
                .map(|items| {
                    items
                        .iter()
                        .filter_map(|item| item.as_str().map(str::to_string))
                        .collect()
                })
                .unwrap_or_default();
            (number, sources)
        }
        Err(_) => (0, Vec::new()),
    };
    if appid != 0 {
        return (appid, sources);
    }
    let stem = path_text(&Value::String(root.to_string())).unwrap_or_default();
    let stem = stem
        .trim_end_matches(['\\', '/'])
        .rsplit(['\\', '/'])
        .next()
        .unwrap_or_default()
        .trim()
        .to_string();
    if stem.is_empty() || stem.chars().count() < 3 {
        return (0, sources);
    }
    let found = match steamapi_rs::port::resolve(stem.clone()) {
        Ok(Some(found)) => found,
        _ => return (0, sources),
    };
    let attrs = found.get("attrs").and_then(Value::as_object);
    let found_id = attrs
        .and_then(|a| a.get("appid"))
        .and_then(Value::as_i64)
        .unwrap_or(0);
    if found_id != 0 {
        let name = attrs
            .and_then(|a| a.get("name"))
            .and_then(Value::as_str)
            .unwrap_or_default();
        let quoted = format!("'{}'", stem.replace('\'', "\\'"));
        sources.push(format!("the folder name {quoted} on the store ({name})"));
        return (found_id, sources);
    }
    (0, sources)
}

fn resolve_dlcs(
    appid: i64,
    emit: &Option<Value>,
    log: &mut Vec<String>,
) -> Result<Vec<Value>, String> {
    if appid == 0 {
        return Ok(Vec::new());
    }
    let entries = match steamapi_rs::port::dlc_entries(appid) {
        Ok(entries) => entries,
        Err(error) => {
            say(
                emit,
                log,
                &format!("  (no DLC list: the store did not answer -- {error})"),
            )?;
            return Ok(Vec::new());
        }
    };
    if entries.is_empty() {
        return Ok(entries);
    }
    let shown: Vec<String> = entries
        .iter()
        .take(6)
        .map(|entry| {
            let (id, name) = tuple_parts(entry);
            match &name {
                Value::String(text) if !text.is_empty() => {
                    format!("({}, '{}')", id, text.replace('\'', "\\'"))
                }
                _ => format!("({id},)"),
            }
        })
        .collect();
    let tail = if entries.len() > 6 {
        format!(" and {} more", entries.len() - 6)
    } else {
        String::new()
    };
    say(
        emit,
        log,
        &format!(
            "{} DLC(s) for app {appid}: {}{tail}",
            entries.len(),
            shown.join(", ")
        ),
    )?;
    Ok(entries)
}

fn missing_explain(problem: &Value) -> String {
    let attrs = problem.get("attrs").and_then(Value::as_object);
    let (name, directory, wanted) = match attrs {
        Some(attrs) => {
            let name = attrs
                .get("name")
                .and_then(Value::as_str)
                .unwrap_or_default()
                .to_string();
            let directory = attrs
                .get("directory")
                .and_then(Value::as_str)
                .unwrap_or_default()
                .to_string();
            let wanted: Vec<String> = attrs
                .get("wanted")
                .and_then(Value::as_object)
                .and_then(|m| m.get("$tuple"))
                .and_then(Value::as_array)
                .map(|items| {
                    items
                        .iter()
                        .filter_map(|item| item.as_str().map(str::to_string))
                        .collect()
                })
                .unwrap_or_default();
            (name, directory, wanted)
        }
        None => (String::new(), String::new(), Vec::new()),
    };
    format!(
        "{name}: not usable at {directory}\n  missing {}",
        wanted.join(", ")
    )
}

fn strip_stub(
    root: &str,
    emit: &Option<Value>,
    log: &mut Vec<String>,
) -> Result<(Vec<String>, usize, Vec<String>), String> {
    let results = match steamless_unpack_rs::port::unpack_directory(
        Value::String(root.to_string()),
        None,
        None,
    ) {
        Ok(results) => results,
        Err(error) => {
            say(
                emit,
                log,
                &format!("  (SteamStub removal did not run: {error})"),
            )?;
            return Ok((Vec::new(), 0, Vec::new()));
        }
    };
    let mut changed: Vec<String> = Vec::new();
    let mut declined = 0usize;
    let mut broken: Vec<String> = Vec::new();
    for result in &results {
        let attrs = attrs_of(result).unwrap_or_default();
        let ok = attrs.get("ok").is_some_and(truthy);
        let is_declined = attrs.get("declined").is_some_and(truthy);
        if ok {
            if let Some(items) = attrs.get("changed").and_then(Value::as_array) {
                for item in items {
                    if let Some(text) = item.as_str() {
                        let name = text
                            .trim_end_matches(['\\', '/'])
                            .rsplit(['\\', '/'])
                            .next()
                            .unwrap_or(text);
                        changed.push(name.to_string());
                    }
                }
            }
        } else if is_declined {
            declined += 1;
        } else {
            broken.push(
                attrs
                    .get("message")
                    .and_then(Value::as_str)
                    .unwrap_or_default()
                    .to_string(),
            );
        }
    }
    if !changed.is_empty() {
        say(
            emit,
            log,
            &format!(
                "removed SteamStub from {} file(s): {}",
                changed.len(),
                changed.join(", ")
            ),
        )?;
    } else {
        say(
            emit,
            log,
            &format!("no executable here carries SteamStub ({declined} declined)"),
        )?;
    }
    for why in &broken {
        say(emit, log, &format!("  ! {why}"))?;
    }
    Ok((changed, declined, broken))
}

struct ScratchGuard(PathBuf);

impl Drop for ScratchGuard {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.0);
    }
}

fn thousands(value: u64) -> String {
    let digits = value.to_string();
    let chars: Vec<char> = digits.chars().collect();
    let mut out = String::new();
    for (index, ch) in chars.iter().enumerate() {
        if index > 0 && (chars.len() - index) % 3 == 0 {
            out.push(',');
        }
        out.push(*ch);
    }
    out
}

#[allow(clippy::too_many_lines)]
fn game(directory: &str, options: &Option<Value>, emit: &Option<Value>) -> Result<Value, String> {
    let root = py_windows_path(directory);
    let root_path = Path::new(&root);
    let opts = options_from(options)?;
    let mut out_log: Vec<String> = Vec::new();
    if !root_path.is_dir() {
        let reason = format!("{root} is not a directory");
        return Ok(finish(
            &root,
            &opts,
            FAILED_STATE,
            false,
            "",
            &[],
            &[],
            "",
            &reason,
            &out_log,
        ));
    }
    let tool_dir = if opts.zakuro_dir.is_empty() {
        None
    } else {
        Some(Value::String(opts.zakuro_dir.clone()))
    };
    let foreign_values =
        fixjournal_rs::port::foreign_findings(Value::String(root.clone()), tool_dir)?;
    let foreign: Vec<(String, String)> = foreign_values
        .iter()
        .map(|item| {
            let (kind, path) = tuple_parts(item);
            (
                kind.as_str().unwrap_or_default().to_string(),
                path.as_str().unwrap_or_default().to_string(),
            )
        })
        .collect();
    if !foreign.is_empty() && !opts.force {
        let mut kinds: Vec<String> = foreign.iter().map(|(k, _)| k.clone()).collect();
        kinds.sort();
        kinds.dedup();
        let paths: Vec<String> = foreign.iter().take(4).map(|(_, p)| p.clone()).collect();
        let reason = format!(
            "another patcher has been here ({}): {}\n  Two emulators in one process is the one outcome both tools forbid: whichever loads second loses. Undo that patch first, or pass --force.",
            kinds.join(", "),
            paths.join(", ")
        );
        return Ok(finish(
            &root,
            &opts,
            FAILED_STATE,
            false,
            "",
            &[],
            &[],
            "",
            &reason,
            &out_log,
        ));
    }
    if !foreign.is_empty() && opts.force {
        let paths: Vec<String> = foreign.iter().take(4).map(|(_, p)| p.clone()).collect();
        say(
            emit,
            &mut out_log,
            &format!(
                "continuing over another patcher's work as asked: {}",
                paths.join(", ")
            ),
        )?;
    }
    let (appid, sources) = resolve_appid(&root, opts.appid);
    if appid != 0 {
        if opts.appid != 0 {
            say(emit, &mut out_log, &format!("app id {appid}, as asked for"))?;
        } else {
            let mut line = format!(
                "app id {appid}, from {}",
                sources.first().cloned().unwrap_or_default()
            );
            if sources.len() > 1 {
                line.push_str(&format!(" (also: {})", sources[1..].join(", ")));
            }
            say(emit, &mut out_log, &line)?;
        }
    } else {
        say(
            emit,
            &mut out_log,
            "no app id anywhere: the emulator will run as appid 0. Pass --appid if this game has DLC, achievements or cloud saves.",
        )?;
    }
    let dlcs = resolve_dlcs(appid, emit, &mut out_log)?;
    let report = prep_rs::port::scan(Value::String(root.clone()), true)?;
    let detected_text = prep_rs::port::scan_verdict(&report)?;
    say(
        emit,
        &mut out_log,
        &format!("detected: {}", prep_rs::port::scan_describe(&report)?),
    )?;
    let mut unpacked: Vec<String> = Vec::new();
    if !opts.restore && !opts.dry_run {
        let (changed, _declined, _broken) = strip_stub(&root, emit, &mut out_log)?;
        unpacked = changed
            .iter()
            .map(|one| {
                one.trim_end_matches(['\\', '/'])
                    .rsplit(['\\', '/'])
                    .next()
                    .unwrap_or(one)
                    .to_string()
            })
            .collect();
    }
    if opts.restore {
        let mut restore_lines: Vec<String> = Vec::new();
        let result =
            goldberg_rs::port::restore_native(Value::String(root.clone()), &mut restore_lines)?;
        let (ok, message, _) = result_fields(&result);
        say(emit, &mut out_log, &message)?;
        let state = if ok { PATCHED } else { FAILED_STATE };
        let reason = if ok { String::new() } else { message.clone() };
        return Ok(finish(
            &root,
            &opts,
            state,
            ok,
            &detected_text,
            &unpacked,
            &[],
            &message,
            &reason,
            &out_log,
        ));
    }
    let targets: Vec<PathBuf> = goldberg_rs::port::api_dlls(Value::String(root.clone()))?;
    if targets.is_empty() {
        let mut reason = format!(
            "no steam_api.dll or steam_api64.dll anywhere under {root}, so there is nothing to replace.\n  A game that reaches Steamworks without shipping one needs the emulated client loaded through a proxy, which is a different deployment:\n    zaku fix \"{root}\""
        );
        let mut clients: Vec<String> = Vec::new();
        if let Some(exes) = report
            .get("attrs")
            .and_then(Value::as_object)
            .and_then(|attrs| attrs.get("exes"))
            .and_then(Value::as_array)
        {
            for exe in exes {
                if let Some(items) = exe
                    .get("attrs")
                    .and_then(Value::as_object)
                    .and_then(|attrs| attrs.get("client_dlls"))
                    .and_then(Value::as_array)
                {
                    for item in items {
                        if let Some(text) = item.as_str()
                            && !clients.iter().any(|known| known == text)
                        {
                            clients.push(text.to_string());
                        }
                    }
                }
            }
        }
        clients.sort();
        if !clients.is_empty() {
            reason.push_str(&format!(
                "\n  This folder imports {}, which is that shape.",
                clients.join(", ")
            ));
        }
        return Ok(finish(
            &root,
            &opts,
            FAILED_STATE,
            false,
            &detected_text,
            &unpacked,
            &[],
            "",
            &reason,
            &out_log,
        ));
    }
    let source = if opts.gbe_dir.is_empty() {
        let found = engines_rs::port::gbe_dir(String::new())?;
        py_windows_path(&found.to_string_lossy())
    } else {
        py_windows_path(&opts.gbe_dir)
    };
    if let Some(problem) = engines_rs::port::gbe_ready(Value::String(source.clone()))? {
        let reason = missing_explain(&problem);
        return Ok(finish(
            &root,
            &opts,
            FAILED_STATE,
            false,
            &detected_text,
            &unpacked,
            &[],
            "",
            &reason,
            &out_log,
        ));
    }
    if opts.dry_run {
        let names: Vec<String> = targets
            .iter()
            .filter_map(|t| t.file_name().and_then(|n| n.to_str()))
            .map(str::to_string)
            .collect();
        say(
            emit,
            &mut out_log,
            &format!(
                "would replace {} DLL(s) with gbe_fork from {source}: {}",
                targets.len(),
                names.join(", ")
            ),
        )?;
        let mut where_dirs: Vec<String> = targets
            .iter()
            .filter_map(|t| t.parent())
            .map(|parent| {
                let value = match parent.strip_prefix(root_path) {
                    Ok(rel) => rel.display().to_string(),
                    Err(_) => parent.display().to_string(),
                };
                if value.is_empty() {
                    ".".to_string()
                } else {
                    value
                }
            })
            .collect();
        where_dirs.sort();
        where_dirs.dedup();
        for directory in where_dirs {
            let mut line = format!("  would write steam_settings/ in {directory}");
            if appid != 0 {
                line.push_str(&format!(", carrying app id {appid}"));
            } else {
                line.push_str(" (no app id known; the emulator would run as appid 0)");
            }
            if !dlcs.is_empty() {
                line.push_str(&format!(" and {} DLC row(s)", dlcs.len()));
            }
            say(emit, &mut out_log, &line)?;
        }
        say(emit, &mut out_log, "dry run: nothing was written.")?;
        return Ok(finish(
            &root,
            &opts,
            DRY_RUN,
            true,
            &detected_text,
            &unpacked,
            &[],
            &format!("would replace {} DLL(s)", targets.len()),
            "",
            &out_log,
        ));
    }
    if opts.patcher == "zakuro-tool" {
        let reason = "the zakuro-tool patcher is not available in this build; use the default patcher or zaku fix".to_string();
        return Ok(finish(
            &root,
            &opts,
            FAILED_STATE,
            false,
            &detected_text,
            &unpacked,
            &[],
            "",
            &reason,
            &out_log,
        ));
    }
    let dlcs_value = if dlcs.is_empty() {
        None
    } else {
        Some(Value::Array(dlcs.clone()))
    };
    let result = goldberg_rs::port::apply(
        Value::String(root.clone()),
        Value::String(opts.gbe_dir.clone()),
        appid,
        opts.force_interfaces,
        dlcs_value,
        None,
    )?;
    let (ok, message, changed) = result_fields(&result);
    say(emit, &mut out_log, &message)?;
    if !ok {
        return Ok(finish(
            &root,
            &opts,
            FAILED_STATE,
            false,
            &detected_text,
            &unpacked,
            &[],
            &message,
            &message,
            &out_log,
        ));
    }
    if opts.backend == "rune" {
        return Ok(finish(
            &root,
            &opts,
            PATCHED,
            true,
            &detected_text,
            &unpacked,
            &changed,
            &message,
            "",
            &out_log,
        ));
    }
    let problems = goldberg_rs::port::verify(Value::String(root.clone()))?;
    if !problems.is_empty() {
        for trouble in &problems {
            say(emit, &mut out_log, &format!("  ! {trouble}"))?;
        }
        return Ok(finish(
            &root,
            &opts,
            PATCHED,
            true,
            &detected_text,
            &unpacked,
            &changed,
            &message,
            &problems.join("; "),
            &out_log,
        ));
    }
    Ok(finish(
        &root,
        &opts,
        PATCHED,
        true,
        &detected_text,
        &unpacked,
        &changed,
        &message,
        "",
        &out_log,
    ))
}

#[allow(clippy::too_many_lines)]
fn crack_zip(
    directory: &str,
    out_path: &str,
    options: &Option<Value>,
    emit: &Option<Value>,
) -> Result<Value, String> {
    let root = py_windows_path(directory);
    let root_path = Path::new(&root);
    let opts = options_from(options)?;
    let mut out_log: Vec<String> = Vec::new();
    let finish_zip = |state: &str,
                      ok: bool,
                      detected: &str,
                      emulated: &[String],
                      detail: &str,
                      reason: &str,
                      log: &[String]|
     -> Value {
        finish(
            &root,
            &opts,
            state,
            ok,
            detected,
            &[],
            emulated,
            detail,
            reason,
            log,
        )
    };
    if !root_path.is_dir() {
        let reason = format!("{root} is not a directory");
        return Ok(finish_zip(
            FAILED_STATE,
            false,
            "",
            &[],
            "",
            &reason,
            &out_log,
        ));
    }
    let targets: Vec<PathBuf> = goldberg_rs::port::api_dlls(Value::String(root.clone()))?;
    if targets.is_empty() {
        let reason = format!(
            "no steam_api.dll or steam_api64.dll anywhere under {root}, so there is nothing to package.\n  A game that reaches Steamworks without shipping one needs the emulated client loaded through a proxy, which is a different deployment:\n    zaku fix \"{root}\""
        );
        return Ok(finish_zip(
            FAILED_STATE,
            false,
            "",
            &[],
            "",
            &reason,
            &out_log,
        ));
    }
    let mut wanted: Vec<String> = Vec::new();
    let push_rel = |wanted: &mut Vec<String>, path: &Path| {
        if let Ok(rel) = path.strip_prefix(root_path) {
            let text = rel.to_string_lossy().replace('\\', "/");
            if !text.is_empty() && !wanted.iter().any(|known| known == &text) {
                wanted.push(text);
            }
        }
    };
    for target in &targets {
        push_rel(&mut wanted, target);
    }
    for item in walk_files(root_path) {
        let name = item
            .file_name()
            .and_then(|n| n.to_str())
            .unwrap_or_default()
            .to_ascii_lowercase();
        let in_settings = item.components().any(|part| {
            part.as_os_str()
                .to_string_lossy()
                .eq_ignore_ascii_case("steam_settings")
        });
        if name.ends_with(".exe") || name == "steam_appid.txt" || in_settings {
            push_rel(&mut wanted, &item);
        }
    }
    wanted.sort();
    say(
        emit,
        &mut out_log,
        &format!(
            "staging {} file(s) from {root} -- the Steamworks DLLs, the executables for detection, and the app id; not the game itself",
            wanted.len()
        ),
    )?;
    let stamp = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|d| d.as_nanos())
        .unwrap_or(0);
    let scratch = std::env::temp_dir().join(format!("zaku-crack-{}-{stamp}", std::process::id()));
    std::fs::create_dir_all(&scratch).map_err(|error| error.to_string())?;
    let _guard = ScratchGuard(scratch.clone());
    let stage = scratch.join("crack");
    std::fs::create_dir_all(&stage).map_err(|error| error.to_string())?;
    let stage_text = py_windows_path(&stage.to_string_lossy());
    let mut copied = 0usize;
    for relative in &wanted {
        let source = root_path.join(relative.replace('/', "\\"));
        let target = stage.join(relative.replace('/', "\\"));
        if let Some(parent) = target.parent() {
            let _ = std::fs::create_dir_all(parent);
        }
        match std::fs::copy(&source, &target) {
            Ok(_) => copied += 1,
            Err(error) => {
                return Ok(finish_zip(
                    FAILED_STATE,
                    false,
                    "",
                    &[],
                    "",
                    &format!("could not stage {relative}: {error}"),
                    &out_log,
                ));
            }
        }
    }
    say(
        emit,
        &mut out_log,
        &format!("staged {copied} file(s) to {stage_text}"),
    )?;
    if opts.dry_run {
        say(
            emit,
            &mut out_log,
            "dry run: the staged copy was not patched and nothing was written.",
        )?;
        return Ok(finish_zip(
            DRY_RUN,
            true,
            "",
            &[],
            &format!("would stage {copied} file(s)"),
            "",
            &out_log,
        ));
    }
    let patched = game(&stage_text, options, emit)?;
    let patched_attrs = attrs_of(&patched).unwrap_or_default();
    let p_state = patched_attrs
        .get("state")
        .and_then(Value::as_str)
        .unwrap_or_default()
        .to_string();
    let p_ok = patched_attrs.get("ok").is_some_and(truthy);
    let p_detected = patched_attrs
        .get("detected")
        .and_then(Value::as_str)
        .unwrap_or_default()
        .to_string();
    let p_emulated: Vec<String> = patched_attrs
        .get("emulated")
        .and_then(Value::as_array)
        .map(|items| {
            items
                .iter()
                .filter_map(|item| item.as_str().map(str::to_string))
                .collect()
        })
        .unwrap_or_default();
    if !p_ok {
        let detail = patched_attrs
            .get("detail")
            .and_then(Value::as_str)
            .unwrap_or_default()
            .to_string();
        let reason = patched_attrs
            .get("reason")
            .and_then(Value::as_str)
            .unwrap_or_default()
            .to_string();
        return Ok(finish_zip(
            &p_state,
            false,
            &p_detected,
            &p_emulated,
            &detail,
            &reason,
            &out_log,
        ));
    }
    let out_display = py_windows_path(out_path);
    let mut build_log: Vec<String> = Vec::new();
    let (built, message) =
        crackzip_rs::port::build_native(&stage_text, &out_display, &mut build_log);
    for line in build_log {
        say(emit, &mut out_log, &line)?;
    }
    if !built {
        return Ok(finish_zip(
            FAILED_STATE,
            false,
            &p_detected,
            &p_emulated,
            &message,
            &message,
            &out_log,
        ));
    }
    let destination = Path::new(&out_display);
    let size = std::fs::metadata(destination).map(|m| m.len()).unwrap_or(0);
    let entries = match std::fs::File::open(destination) {
        Ok(file) => zip::ZipArchive::new(file)
            .map(|archive| archive.len())
            .unwrap_or(0),
        Err(_) => 0,
    };
    say(
        emit,
        &mut out_log,
        &format!(
            "wrote {out_display} -- {entries} entr(ies), {} bytes",
            thousands(size)
        ),
    )?;
    Ok(finish_zip(
        PATCHED,
        true,
        &p_detected,
        &p_emulated,
        &format!("packaged {entries} file(s) into {out_display}"),
        "",
        &out_log,
    ))
}

/// Port of `summarise` (`autopatch.py:487`).
pub fn summarise(outcomes: Vec<Value>) -> Result<i64, String> {
    for outcome in &outcomes {
        let text = describe(outcome)?;
        note(&text);
    }
    if outcomes.is_empty() {
        return Ok(0);
    }
    let mut rehearsal = 0i64;
    let mut patched = 0i64;
    let mut failed = 0i64;
    for outcome in &outcomes {
        let attrs = attrs_of(outcome).ok_or_else(|| missing_attr(outcome, "state"))?;
        let empty = Value::String(String::new());
        let state = as_string(field(&attrs, "state", &empty)).unwrap_or_default();
        if state == DRY_RUN {
            rehearsal += 1;
        }
        if state == PATCHED {
            patched += 1;
        }
        if state == FAILED_STATE {
            failed += 1;
        }
    }
    note("");
    let mut summary = format!("{patched} of {} patched", outcomes.len());
    if rehearsal > 0 {
        summary += &format!(", {rehearsal} rehearsed and nothing written");
    }
    if failed > 0 {
        summary += &format!(", {failed} needing attention");
    }
    note(&summary);
    Ok(if failed > 0 { 1 } else { 0 })
}

/// Port of `many` (`autopatch.py:507`).
pub fn many(
    directories: Vec<Value>,
    options: Option<Value>,
    emit: Option<Value>,
    max_running: Option<i64>,
) -> Result<Value, String> {
    let mut dirs: Vec<String> = Vec::new();
    for d in &directories {
        dirs.push(path_text(d)?);
    }
    if dirs.is_empty() {
        return Ok(Value::Array(vec![]));
    }
    let raw = max_running.unwrap_or(DEFAULT_PARALLEL);
    let chosen = if raw == 0 { DEFAULT_PARALLEL } else { raw };
    let limit = chosen.max(1);
    let sequential = dirs.len() == 1 || limit == 1;
    let mut outcomes = Vec::new();
    for d in &dirs {
        match game(d, &options, &emit) {
            Ok(outcome) => outcomes.push(outcome),
            Err(err) => {
                if sequential {
                    return Err(err);
                }
                outcomes.push(outcome_marker(
                    d,
                    FAILED_STATE,
                    false,
                    "",
                    &[],
                    &[],
                    0,
                    "",
                    &err,
                    &[],
                    0.0,
                ));
            }
        }
    }
    Ok(Value::Array(outcomes))
}

#[cfg(feature = "python-module")]
mod conv {
    use super::*;
    use pyo3::prelude::*;
    use pyo3::types::{PyDict, PyFloat, PyList, PyTuple};

    fn instance(py: Python<'_>, name: &str) -> PyResult<Py<PyAny>> {
        let modules = py.import("sys")?.getattr("modules")?;
        if let Ok(module) = modules.get_item("autopatch")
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
            _ => crate::pyconv::to_py(py, v),
        }
    }
}

#[cfg(feature = "python-module")]
pub use conv::out_to_py;
