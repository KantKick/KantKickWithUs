//! The Rust port of `steamless_unpack.py`.
//!
//! Everything here is native Rust: the Windows path rules, the SteamLess gate
//! through `prep-rs` and `engines-rs`, the backup and journal writes through
//! `safepath-rs` and `fixjournal-rs`, and the subprocess call. There is no call
//! back into the Python original.

#![forbid(unsafe_code)]
#![allow(dead_code)]

use serde_json::{Map, Value, json};
use std::fs;
use std::io::Read;
use std::path::{Path, PathBuf};
use std::process::{Command as Program, Stdio}; // SPAWNS: the original runs Steamless.CLI.exe via subprocess.run
use std::time::{Duration, Instant};

const BACKUP_SUFFIX: &str = ".steamstub.bak";
const OUTPUT_SUFFIX: &str = ".unpacked.exe";
const TIMEOUT: u64 = 180;
const FLAGS: [&str; 3] = ["--exp", "--realign", "--recalcchecksum"];
const PATH_ERR: &str = "TypeError: argument should be a str or an os.PathLike object where __fspath__ returns a str, not ";

fn type_name(value: &Value) -> String {
    let name = match value {
        Value::Null => "NoneType",
        Value::Bool(_) => "bool",
        Value::Number(n) if n.is_i64() || n.is_u64() => "int",
        Value::Number(_) => "float",
        Value::String(_) => "str",
        Value::Array(_) => "list",
        Value::Object(map) if map.contains_key("$path") && map.len() == 1 => "pathlib.Path",
        Value::Object(map) if map.contains_key("$bytes") && map.len() == 1 => "bytes",
        Value::Object(map) if map.contains_key("$tuple") && map.len() == 1 => "tuple",
        Value::Object(_) => "dict",
    };
    name.to_string()
}

fn path_text(value: &Value) -> Result<String, String> {
    match value {
        Value::String(text) => Ok(text.clone()),
        Value::Object(map) if map.len() == 1 => match map.get("$path") {
            Some(Value::String(text)) => Ok(text.clone()),
            Some(Value::Array(_)) => Err(format!("{PATH_ERR}'bytes'")),
            Some(other) => Err(format!("{PATH_ERR}'{}'", type_name(other))),
            None => Err(format!("{PATH_ERR}'pathlib.Path'")),
        },
        other => Err(format!("{PATH_ERR}'{}'", type_name(other))),
    }
}

fn truthy(value: &Value) -> bool {
    match value {
        Value::Null => false,
        Value::Bool(flag) => *flag,
        Value::Number(n) => n.as_f64().unwrap_or(0.0) != 0.0,
        Value::String(text) => !text.is_empty(),
        Value::Array(items) => !items.is_empty(),
        Value::Object(map) => {
            if let Some(inner) = map.get("$object")
                && let Some(attrs) = inner.as_object()
            {
                !attrs.is_empty()
            } else {
                !map.is_empty()
            }
        }
    }
}

fn comma(value: i64) -> String {
    let digits = value.to_string();
    let mut out = String::with_capacity(digits.len() + digits.len() / 3);
    let chars: Vec<char> = digits.chars().collect();
    for (index, ch) in chars.iter().enumerate() {
        if index > 0 && (chars.len() - index).is_multiple_of(3) {
            out.push(',');
        }
        out.push(*ch);
    }
    out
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
    let mut components = Vec::new();
    for component in rest.trim_start_matches('\\').split('\\') {
        if !component.is_empty() && component != "." {
            components.push(component);
        }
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
        if base_drive.to_lowercase() == cand_drive.to_lowercase() && !base_rest.is_empty() {
            let tail = cand_rest.trim_start_matches('\\');
            let joined = if tail.is_empty() {
                format!("{cand_drive}{base_rest}")
            } else {
                format!("{cand_drive}{}\\{tail}", base_rest.trim_end_matches('\\'))
            };
            return py_path(&joined);
        }
        return candidate;
    }
    if cand_rest.starts_with('\\') {
        let (base_drive, _) = split_drive(&base);
        return py_path(&format!("{base_drive}{candidate}"));
    }
    let (base_drive, base_rest) = split_drive(&base);
    if base == "." {
        return candidate;
    }
    if !base_drive.is_empty() && base_rest.is_empty() {
        return py_path(&format!("{base_drive}{candidate}"));
    }
    let prefix = if base.ends_with('\\') {
        base
    } else {
        format!("{base}\\")
    };
    py_path(&format!("{prefix}{candidate}"))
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
        return String::new();
    }
    match trimmed.rfind('\\') {
        Some(0) => "\\".to_string(),
        Some(index) => trimmed[..index].to_string(),
        None => String::new(),
    }
}

fn result_marker(ok: bool, message: String, changed: Vec<String>, declined: bool) -> Value {
    let mut attrs = Map::new();
    attrs.insert("ok".to_string(), Value::Bool(ok));
    attrs.insert("message".to_string(), Value::String(message));
    attrs.insert(
        "changed".to_string(),
        Value::Array(changed.into_iter().map(Value::String).collect()),
    );
    attrs.insert("declined".to_string(), Value::Bool(declined));
    Value::Object(Map::from_iter([
        ("$object".to_string(), Value::String("Result".to_string())),
        ("attrs".to_string(), Value::Object(attrs)),
    ]))
}

fn report_attrs(report: &Value) -> Option<&Map<String, Value>> {
    let map = report.as_object()?;
    if map.get("$object").and_then(Value::as_str) != Some("ExeReport") {
        return None;
    }
    map.get("attrs").and_then(Value::as_object)
}

fn attr_str(attrs: &Map<String, Value>, name: &str) -> String {
    attrs
        .get(name)
        .and_then(Value::as_str)
        .unwrap_or_default()
        .to_string()
}

fn attr_strings(attrs: &Map<String, Value>, name: &str) -> Vec<String> {
    attrs
        .get(name)
        .and_then(Value::as_array)
        .map(|items| {
            items
                .iter()
                .filter_map(|item| item.as_str().map(str::to_string))
                .collect()
        })
        .unwrap_or_default()
}

fn exe_needs_steamless(attrs: &Map<String, Value>) -> bool {
    !attr_str(attrs, "variant").is_empty()
}

fn exe_needs_nothing(attrs: &Map<String, Value>) -> bool {
    attr_str(attrs, "variant").is_empty()
        && attr_strings(attrs, "api_dlls").is_empty()
        && attr_strings(attrs, "client_dlls").is_empty()
        && attr_str(attrs, "error").is_empty()
}

fn not_packed_from_attrs(target: &str, attrs: &Map<String, Value>) -> Value {
    let name = path_name(target);
    let bind = attrs.get("bind").map(truthy).unwrap_or(false);
    let bind_size = attrs.get("bind_size").and_then(Value::as_i64).unwrap_or(0);
    let variant_why = attr_str(attrs, "variant_why");
    let detail = if bind {
        format!(
            " ({}-byte .bind section, but {variant_why})",
            comma(bind_size)
        )
    } else {
        String::new()
    };
    result_marker(
        false,
        format!("{name} is not SteamStub-packed as far as prep can tell{detail}"),
        Vec::new(),
        true,
    )
}

/// Port of `not_packed` (`steamless_unpack.py:98`).
pub fn not_packed(target: PathBuf, report: Value) -> Result<Value, String> {
    let path = py_path(&target.to_string_lossy());
    let Some(attrs) = report_attrs(&report) else {
        return Err(format!(
            "AttributeError: '{}' object has no attribute 'bind'",
            type_name(&report)
        ));
    };
    Ok(not_packed_from_attrs(&path, attrs))
}

/// Port of `output_path` (`steamless_unpack.py:115`).
pub fn output_path(exe: PathBuf) -> Result<PathBuf, String> {
    let path = py_path(&exe.to_string_lossy());
    let name = path_name(&path);
    if name.is_empty() {
        let shown = if path == "\\" {
            "/".to_string()
        } else {
            path.clone()
        };
        return Err(format!(
            "ValueError: WindowsPath('{shown}') has an empty name"
        ));
    }
    let name_with_suffix = format!("{name}{OUTPUT_SUFFIX}");
    let parent = path_parent(&path);
    let out = if parent.is_empty() || parent == "." {
        name_with_suffix
    } else if parent == "\\" {
        format!("\\{name_with_suffix}")
    } else {
        format!("{parent}\\{name_with_suffix}")
    };
    Ok(PathBuf::from(out))
}

/// Port of `local_path` (`steamless_unpack.py:124`).
pub fn local_path(root: Value, entry: String) -> Result<PathBuf, String> {
    let root_text = path_text(&root)?;
    let root_path = py_path(&root_text);
    let joined_entry = entry.replace('/', "\\");
    Ok(PathBuf::from(join(&root_path, &joined_entry)))
}

fn explain_missing(problem: &Value) -> String {
    let Some(map) = problem.as_object() else {
        return String::new();
    };
    let attrs = map.get("attrs").and_then(Value::as_object);
    let (name, directory, wanted) = match attrs {
        Some(attrs) => {
            let name = attr_str(attrs, "name");
            let directory = attr_str(attrs, "directory");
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
                .or_else(|| {
                    attrs.get("wanted").and_then(Value::as_array).map(|items| {
                        items
                            .iter()
                            .filter_map(|item| item.as_str().map(str::to_string))
                            .collect()
                    })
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

fn scan_exe(path: &str) -> Result<Value, String> {
    prep_rs::port::scan_exe(PathBuf::from(path))
}

fn require_inside(root: &str, candidate: &str, what: &str) -> Result<String, String> {
    match safepath_rs::port::require(
        Value::String(root.to_string()),
        Value::String(candidate.to_string()),
        what.to_string(),
    ) {
        Ok(path) => Ok(py_path(&path.to_string_lossy())),
        Err(error) => {
            let text = error.strip_prefix("Outside: ").unwrap_or(&error);
            Err(format!("safepath.Outside: {text}"))
        }
    }
}

fn journal_record(root: &str, created: &[String], extra: &[(&str, Value)]) -> Result<(), String> {
    let game_dir = Value::String(root.to_string());
    let mut data = match fixjournal_rs::port::read(game_dir.clone())? {
        Value::Object(map) => map,
        _ => Map::new(),
    };
    if !created.is_empty() {
        let mut merged: Vec<String> = match data.get("created") {
            Some(Value::Array(items)) => items
                .iter()
                .filter_map(|item| item.as_str().map(str::to_string))
                .collect(),
            _ => Vec::new(),
        };
        for name in created {
            if !merged.contains(name) {
                merged.push(name.clone());
            }
        }
        merged.sort();
        data.insert(
            "created".to_string(),
            Value::Array(merged.into_iter().map(Value::String).collect()),
        );
    }
    for (key, value) in extra {
        data.insert(key.to_string(), value.clone());
    }
    fixjournal_rs::port::write(game_dir, Value::Object(data))?;
    Ok(())
}

fn move_replace(produced: &str, target: &str) -> Result<(), String> {
    match fs::rename(produced, target) {
        Ok(()) => Ok(()),
        Err(error) => {
            if error.raw_os_error() == Some(13) || error.raw_os_error() == Some(32) {
                let target_name = path_name(target);
                let backup_name = format!("{target_name}{BACKUP_SUFFIX}");
                return Err(format!(
                    "could not replace {target_name}, which is probably running. Close the game and run this again -- the backup at {backup_name} is intact."
                ));
            }
            Err(format!("could not replace {target}: {error}"))
        }
    }
}

fn run_steamless(
    cli: &str,
    engine_dir: &str,
    target: &str,
) -> Result<(i32, String, String), String> {
    let mut argv: Vec<String> = vec![cli.to_string()];
    argv.extend(FLAGS.iter().map(|flag| (*flag).to_string()));
    argv.push(target.to_string());
    let mut command = Program::new(cli); // SPAWNS: runs Steamless.CLI.exe like the original subprocess.run
    command.args(&argv[1..]);
    command.current_dir(engine_dir);
    command.stdout(Stdio::piped()).stderr(Stdio::piped());
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt; // SPAWNS: runs Steamless.CLI.exe like the original
        command.creation_flags(0x0800_0000);
    }
    let mut child = command
        .spawn()
        .map_err(|error| format!("could not run {cli}: {error}"))?;
    let start = Instant::now();
    let status = loop {
        match child.try_wait() {
            Ok(Some(status)) => break status,
            Ok(None) => {
                if start.elapsed() >= Duration::from_secs(TIMEOUT) {
                    let _ = child.kill();
                    let _ = child.wait();
                    return Err(format!("Steamless did not finish within {TIMEOUT}s"));
                }
                std::thread::sleep(Duration::from_millis(10));
            }
            Err(error) => return Err(format!("could not run {cli}: {error}")),
        }
    };
    let mut stdout = String::new();
    let mut stderr = String::new();
    if let Some(mut pipe) = child.stdout.take() {
        let mut bytes = Vec::new();
        let _ = pipe.read_to_end(&mut bytes);
        stdout = String::from_utf8_lossy(&bytes).into_owned();
    }
    if let Some(mut pipe) = child.stderr.take() {
        let mut bytes = Vec::new();
        let _ = pipe.read_to_end(&mut bytes);
        stderr = String::from_utf8_lossy(&bytes).into_owned();
    }
    Ok((status.code().unwrap_or(-1), stdout, stderr))
}

/// Native unpack core. `engine` is the raw engine text (empty means default).
pub fn unpack_native(exe_path: &str, engine: &str, log: &mut Vec<String>) -> Result<Value, String> {
    let target = py_path(exe_path);
    if !Path::new(&target).is_file() {
        return Ok(result_marker(
            false,
            format!("{target} is not a file"),
            Vec::new(),
            false,
        ));
    }
    let engine_dir = if engine.is_empty() {
        let path = engines_rs::port::steamless_dir(String::new())?;
        py_path(&path.to_string_lossy())
    } else {
        py_path(&path_text(&Value::String(engine.to_string()))?)
    };
    if let Some(problem) = engines_rs::port::steamless_ready(Value::String(engine_dir.clone()))? {
        return Ok(result_marker(
            false,
            explain_missing(&problem),
            Vec::new(),
            false,
        ));
    }
    let cli = join(&engine_dir, "Steamless.CLI.exe");
    if !Path::new(&cli).is_file() {
        return Ok(result_marker(
            false,
            format!("{cli} is missing"),
            Vec::new(),
            false,
        ));
    }
    let before = scan_exe(&target)?;
    let Some(before_attrs) = report_attrs(&before) else {
        return Err("TypeError: prep.scan_exe returned no ExeReport".to_string());
    };
    if !exe_needs_steamless(before_attrs) {
        return Ok(not_packed_from_attrs(&target, before_attrs));
    }
    let produced = format!("{target}{OUTPUT_SUFFIX}");
    let produced_name = path_name(&produced);
    let target_name = path_name(&target);
    if Path::new(&produced).exists() {
        log.push(format!(
            "removing stale {produced_name} from an earlier run"
        ));
        let parent = path_parent(&target);
        let _ = safepath_rs::port::remove(Value::String(parent), Value::String(produced.clone()));
    }
    let mut argv_display: Vec<String> = vec![cli.clone()];
    argv_display.extend(FLAGS.iter().map(|flag| (*flag).to_string()));
    argv_display.push(target.clone());
    log.push(format!("running {}", argv_display.join(" ")));
    let (code, stdout, stderr) = match run_steamless(&cli, &engine_dir, &target) {
        Ok(result) => result,
        Err(error) => return Ok(result_marker(false, error, Vec::new(), false)),
    };
    if !Path::new(&produced).is_file() {
        let source = if !stdout.is_empty() {
            stdout.clone()
        } else {
            stderr.clone()
        };
        let trimmed = source.trim().to_string();
        let lines: Vec<&str> = trimmed.lines().collect();
        let tail = lines.last().copied().unwrap_or("no output").to_string();
        return Ok(result_marker(
            false,
            format!("Steamless produced no {produced_name} (exit {code}): {tail}"),
            Vec::new(),
            false,
        ));
    }
    let after = scan_exe(&produced)?;
    let Some(after_attrs) = report_attrs(&after) else {
        return Err("TypeError: prep.scan_exe returned no ExeReport".to_string());
    };
    if exe_needs_steamless(after_attrs) {
        let variant_why = attr_str(after_attrs, "variant_why");
        return Ok(result_marker(
            false,
            format!(
                "Steamless wrote {produced_name} but prep still reads a SteamStub in it ({variant_why}); leaving {target_name} untouched"
            ),
            Vec::new(),
            false,
        ));
    }
    let state = if exe_needs_nothing(after_attrs) {
        "clean".to_string()
    } else {
        let api = attr_strings(after_attrs, "api_dlls");
        let client = attr_strings(after_attrs, "client_dlls");
        if !api.is_empty() {
            format!("importing {}", api.join(", "))
        } else if !client.is_empty() {
            format!("importing {}", client.join(", "))
        } else {
            let error = attr_str(after_attrs, "error");
            if !error.is_empty() {
                error
            } else {
                let bind_size = after_attrs
                    .get("bind_size")
                    .and_then(Value::as_i64)
                    .unwrap_or(0);
                format!(
                    "a {}-byte .bind section that is not SteamStub",
                    comma(bind_size)
                )
            }
        }
    };
    log.push(format!(
        "verified: prep now reports {produced_name} as {state}"
    ));
    let backup = format!("{target}{BACKUP_SUFFIX}");
    let backup_name = format!("{target_name}{BACKUP_SUFFIX}");
    let parent = path_parent(&target);
    if Path::new(&backup).exists() {
        log.push(format!(
            "backup already present for {target_name}, keeping it"
        ));
    } else {
        safepath_rs::port::copy(
            Value::String(target.clone()),
            Value::String(parent.clone()),
            Value::String(backup.clone()),
        )
        .map_err(|error| format!("safepath.Outside: {error}"))?;
        log.push(format!("backed up {target_name} -> {backup_name}"));
    }
    if let Err(error) = require_inside(&parent, &target, "the executable being replaced") {
        let message = error.strip_prefix("safepath.Outside: ").unwrap_or(&error);
        return Ok(result_marker(false, message.to_string(), Vec::new(), false));
    }
    if let Err(error) = move_replace(&produced, &target) {
        return Ok(result_marker(false, error, Vec::new(), false));
    }
    let before_variant = attr_str(before_attrs, "variant");
    journal_record(
        &parent,
        std::slice::from_ref(&backup_name),
        &[(
            "steamstub",
            json!({
                "file": target_name,
                "before": before_variant,
                "after": "none",
                "engine": engine_dir,
                "backup_suffix": BACKUP_SUFFIX,
            }),
        )],
    )?;
    fixjournal_rs::port::note_replacement(Value::String(parent), target_name.clone(), backup_name)?;
    Ok(result_marker(
        true,
        format!("unpacked {target_name} (was SteamStub {before_variant}, now clean)"),
        vec![target_name],
        false,
    ))
}

fn flush_log(emit: &Option<Value>, log: Vec<String>) -> Result<(), String> {
    for line in log {
        match emit {
            None => {
                use std::io::Write;
                let _ = writeln!(std::io::stderr(), "  .. {line}");
                let _ = std::io::stderr().flush();
            }
            Some(Value::Null) => {
                return Err("TypeError: 'NoneType' object is not callable".to_string());
            }
            Some(other) => {
                return Err(format!(
                    "TypeError: '{}' object is not callable",
                    type_name(other)
                ));
            }
        }
    }
    Ok(())
}

fn engine_text(engine: &Option<Value>) -> Result<String, String> {
    match engine {
        None => Ok(String::new()),
        Some(value) if !truthy(value) => Ok(String::new()),
        Some(value) => path_text(value).map(|text| py_path(&text)),
    }
}

/// Port of `unpack` (`steamless_unpack.py:152`).
pub fn unpack(exe: Value, engine: Option<Value>, emit: Option<Value>) -> Result<Value, String> {
    let target = py_path(&path_text(&exe)?);
    if !Path::new(&target).is_file() {
        return Ok(result_marker(
            false,
            format!("{target} is not a file"),
            Vec::new(),
            false,
        ));
    }
    let mut log: Vec<String> = Vec::new();
    let engine = match engine {
        Some(value) if truthy(&value) => engine_text(&Some(value))?,
        _ => String::new(),
    };
    let result = unpack_native(&target, &engine, &mut log)?;
    flush_log(&emit, log)?;
    Ok(result)
}

/// Port of `unpack_directory` (`steamless_unpack.py:283`).
pub fn unpack_directory(
    game_dir: Value,
    engine: Option<Value>,
    emit: Option<Value>,
) -> Result<Vec<Value>, String> {
    let root = py_path(&path_text(&game_dir)?);
    let report = prep_rs::port::scan(Value::String(root.clone()), true)?;
    let exes: Vec<Value> = report
        .as_object()
        .and_then(|map| map.get("attrs"))
        .and_then(Value::as_object)
        .and_then(|attrs| attrs.get("exes"))
        .and_then(Value::as_array)
        .cloned()
        .unwrap_or_default();
    if exes.is_empty() {
        return Ok(vec![result_marker(
            false,
            format!("no readable executable under {root}, so there is nothing to try"),
            Vec::new(),
            true,
        )]);
    }
    let mut results = Vec::new();
    for entry in exes {
        let path = entry
            .as_object()
            .and_then(|map| map.get("attrs"))
            .and_then(Value::as_object)
            .and_then(|attrs| attrs.get("path"))
            .map(path_text)
            .transpose()?
            .unwrap_or_default();
        results.push(unpack(Value::String(path), engine.clone(), emit.clone())?);
    }
    Ok(results)
}
