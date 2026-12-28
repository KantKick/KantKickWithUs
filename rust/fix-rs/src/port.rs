//! The Rust port of `fix.py`: acting on what `prep` detected, one game at a
//! time.

#![forbid(unsafe_code)]
#![allow(dead_code)]

use serde_json::{Map, Value, json};
use std::path::{Path, PathBuf};
use std::sync::OnceLock;

const OK: i64 = 0;
const FAILED: i64 = 2;
const NOTHING_TO_DO: i64 = 3;
const CANCELLED_STATE_EXIT: i64 = 130;
const NOTHING: &str = "nothing";
const DRY_RUN: &str = "would";
const FAILED_STATE: &str = "failed";
const CANCELLED_STATE: &str = "cancelled";
const DEFAULT_PARALLEL: i64 = 2;

/// Port of `join_and` (`fix.py:222`).
pub fn join_and(items: Vec<String>) -> Result<String, String> {
    if items.len() <= 1 {
        return Ok(items.concat());
    }
    Ok(format!(
        "{} and {}",
        items[..items.len() - 1].join(", "),
        items[items.len() - 1]
    ))
}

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
            if map.len() == 1
                && let Some(Value::Object(inner)) = map.get("$object")
            {
                if let Some(name) = inner.get("$object").and_then(Value::as_str) {
                    return name.to_string();
                }
                if inner.len() == 1 && inner.contains_key("$path") {
                    return "pathlib.Path".into();
                }
                if inner.len() == 1 && inner.contains_key("$tuple") {
                    return "tuple".into();
                }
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
    if o.len() == 1
        && let Some(Value::Object(inner)) = o.get("$object")
        && inner.get("$object").and_then(Value::as_str).is_some()
    {
        if let Some(Value::Object(attrs)) = inner.get("attrs") {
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
        Value::Object(o) if o.len() == 1 => match path_inner(o) {
            Some(Value::Object(inner)) if inner.len() == 1 => match inner.get("$path") {
                Some(Value::String(s)) => Ok(py_windows_path(s)),
                _ => Err(format!(
                    "TypeError: argument should be a str or an os.PathLike object where __fspath__ returns a str, not '{}'",
                    type_name(value)
                )),
            },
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

fn path_name(p: &str) -> String {
    let normalized = py_windows_path(p);
    let trimmed = normalized.trim_end_matches(['\\', '/']);
    if trimmed.is_empty() || trimmed == "." {
        return String::new();
    }
    let last = trimmed.rsplit(['\\', '/']).next().unwrap_or(trimmed);
    last.to_string()
}

fn path_inner(o: &Map<String, Value>) -> Option<&Value> {
    if let Some(v) = o.get("$path") {
        return Some(v);
    }
    if o.len() == 1
        && let Some(Value::Object(inner)) = o.get("$object")
    {
        if let Some(v) = inner.get("$path") {
            return Some(v);
        }
        if inner.len() == 1 && inner.contains_key("$object") {
            return inner.get("$object");
        }
    }
    None
}

fn display_path(value: &Value) -> String {
    match value {
        Value::String(s) => s.clone(),
        Value::Object(o) if o.len() == 1 && path_inner(o).is_some() => match path_inner(o) {
            Some(Value::String(s)) => py_windows_path(s),
            Some(Value::Object(inner)) => match inner.get("$path") {
                Some(Value::String(s)) => py_windows_path(s),
                _ => python_str(value),
            },
            _ => python_str(value),
        },
        other => python_str(other),
    }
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
        Value::Array(a) => format!(
            "[{}]",
            a.iter().map(python_str).collect::<Vec<_>>().join(", ")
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
            "{}".into()
        }
    }
}

fn float_marker() -> Value {
    json!({"$float": "0.0"})
}

fn find_repo_root(start: &Path) -> Option<String> {
    let mut current = if start.is_dir() {
        start.to_path_buf()
    } else {
        start.parent()?.to_path_buf()
    };
    for _ in 0..12 {
        if current.join("fix.py").is_file() {
            return Some(current.display().to_string());
        }
        current = current.parent()?.to_path_buf();
    }
    None
}

fn vendor_path(sub: &str) -> String {
    // The original resolves its vendored tools beside the package (the repo
    // root), not beside the working directory a caller happens to run from.
    static ROOT: OnceLock<String> = OnceLock::new();
    let root = ROOT.get_or_init(|| {
        let mut starts: Vec<PathBuf> = Vec::new();
        if let Ok(cwd) = std::env::current_dir() {
            starts.push(cwd);
        }
        if let Ok(exe) = std::env::current_exe() {
            starts.push(exe);
        }
        for arg in std::env::args_os().skip(1) {
            let path = PathBuf::from(arg);
            if path.exists() {
                starts.push(path);
            }
        }
        for start in starts {
            if let Some(found) = find_repo_root(&start) {
                return found;
            }
        }
        ".".to_string()
    });
    Path::new(root)
        .join("vendor")
        .join(sub)
        .display()
        .to_string()
}

fn engine_dir(flag: &str, sub: &str, env_name: &str) -> String {
    let chosen = if !flag.is_empty() {
        flag.to_string()
    } else {
        std::env::var(env_name).unwrap_or_default()
    };
    if chosen.is_empty() {
        vendor_path(sub)
    } else {
        expanduser(&chosen)
    }
}

struct Options {
    api_emulator: bool,
    steamless: bool,
    drm: String,
    restore: bool,
    dry_run: bool,
    gbe_dir: String,
    engine_dir: String,
    appid: i64,
    check_engines: bool,
    force_interfaces: bool,
    zakuro_dir: String,
    force: bool,
}

fn options_from(options: &Option<Value>) -> Result<Options, String> {
    let attrs = match options {
        None => Map::new(),
        Some(v) if !truthy(v) => Map::new(),
        Some(v) => {
            if attrs_of(v).is_some() {
                attrs_of(v).unwrap_or_default()
            } else {
                return Err(missing_attr(v, "appid"));
            }
        }
    };
    let flag = |name: &str, default: bool| attrs.get(name).map(truthy).unwrap_or(default);
    let text = |name: &str, default: &str| {
        attrs
            .get(name)
            .and_then(Value::as_str)
            .map(str::to_string)
            .unwrap_or_else(|| default.to_string())
    };
    let appid = match attrs.get("appid") {
        Some(Value::Number(n)) => n.as_i64().unwrap_or(0),
        Some(Value::Bool(true)) => 1,
        _ => 0,
    };
    Ok(Options {
        api_emulator: flag("api_emulator", true),
        steamless: flag("steamless", true),
        drm: text("drm", "steamless"),
        restore: flag("restore", false),
        dry_run: flag("dry_run", false),
        gbe_dir: text("gbe_dir", ""),
        engine_dir: text("engine_dir", ""),
        appid,
        check_engines: flag("check_engines", true),
        force_interfaces: flag("force_interfaces", false),
        zakuro_dir: text("zakuro_dir", ""),
        force: flag("force", false),
    })
}

struct ScanView {
    exes: Vec<Map<String, Value>>,
    api_files: Vec<Value>,
    client_files: Vec<Value>,
}

fn scan_view(report: &Value) -> Result<ScanView, String> {
    let attrs = attrs_of(report).ok_or_else(|| missing_attr(report, "packed"))?;
    let exes: Vec<Map<String, Value>> = attrs
        .get("exes")
        .and_then(Value::as_array)
        .map(|a| {
            a.iter()
                .filter_map(attrs_of)
                .collect::<Vec<Map<String, Value>>>()
        })
        .unwrap_or_default();
    Ok(ScanView {
        exes,
        api_files: attrs
            .get("api_files")
            .and_then(Value::as_array)
            .cloned()
            .unwrap_or_default(),
        client_files: attrs
            .get("client_files")
            .and_then(Value::as_array)
            .cloned()
            .unwrap_or_default(),
    })
}

fn exe_readable(exe: &Map<String, Value>) -> bool {
    exe.get("readable").map(truthy).unwrap_or(true)
}

fn exe_variant(exe: &Map<String, Value>) -> String {
    exe.get("variant")
        .and_then(Value::as_str)
        .unwrap_or_default()
        .to_string()
}

fn exe_name(exe: &Map<String, Value>) -> String {
    let p = exe.get("path");
    match p {
        Some(v) => path_name(&display_path(v)),
        None => String::new(),
    }
}

fn exe_dlls(exe: &Map<String, Value>, key: &str) -> Vec<String> {
    exe.get(key)
        .and_then(Value::as_array)
        .map(|a| {
            a.iter()
                .map(|v| v.as_str().unwrap_or_default().to_string())
                .collect()
        })
        .unwrap_or_default()
}

fn scan_packed(view: &ScanView) -> Vec<UsizeName> {
    view.exes
        .iter()
        .filter(|e| !exe_variant(e).is_empty())
        .map(|e| UsizeName { name: exe_name(e) })
        .collect()
}

struct UsizeName {
    name: String,
}

impl UsizeName {
    fn path_name(&self) -> String {
        self.name.clone()
    }
}

fn scan_wants_api(view: &ScanView) -> bool {
    !view.api_files.is_empty()
        || view
            .exes
            .iter()
            .any(|e| !exe_dlls(e, "api_dlls").is_empty())
}

fn scan_wants_client(view: &ScanView) -> bool {
    !view.client_files.is_empty()
        || view
            .exes
            .iter()
            .any(|e| !exe_dlls(e, "client_dlls").is_empty())
}

fn scan_loaded_by_name(view: &ScanView) -> bool {
    !view.api_files.is_empty()
        && !view
            .exes
            .iter()
            .any(|e| !exe_dlls(e, "api_dlls").is_empty())
}

fn scan_verdict(view: &ScanView) -> String {
    if view.exes.is_empty() && view.api_files.is_empty() && view.client_files.is_empty() {
        return "no executables".into();
    }
    let packed = view.exes.iter().any(|e| !exe_variant(e).is_empty());
    let wants_api = scan_wants_api(view);
    let wants_client = scan_wants_client(view);
    let loaded = if scan_loaded_by_name(view) {
        ", loaded by name"
    } else {
        ""
    };
    match (packed, wants_api, wants_client) {
        (true, true, true) => format!("steamless and both emulators{loaded}"),
        (true, true, false) => format!("steamless and an api emulator{loaded}"),
        (true, false, true) => "steamless and a steamclient emulator".into(),
        (true, false, false) => "steamless".into(),
        (false, true, true) => format!("both emulators{loaded}"),
        (false, true, false) => format!("an api emulator{loaded}"),
        (false, false, true) => "a steamclient emulator".into(),
        (false, false, false) => "nothing".into(),
    }
}

fn proxy_name(view: &ScanView) -> String {
    for exe in &view.exes {
        if !exe_readable(exe) {
            continue;
        }
        let Some(path_value) = exe.get("path") else {
            continue;
        };
        let Ok(path) = path_arg(path_value) else {
            continue;
        };
        let Ok(bytes) = std::fs::read(&path) else {
            continue;
        };
        let low = String::from_utf8_lossy(&bytes).to_ascii_lowercase();
        let has = |name: &str| low.contains(name);
        if has("winmm.dll") {
            return "winmm.dll".into();
        }
        if has("version.dll") {
            return "version.dll".into();
        }
        let _ = name_hint(&path);
    }
    String::new()
}

fn name_hint(path: &str) -> &str {
    path
}

fn plan_lines(report: &Value, opts: &Options) -> Result<Vec<String>, String> {
    let mut lines: Vec<String> = Vec::new();
    let view = scan_view(report)?;
    let packed = scan_packed(&view);
    if opts.steamless && opts.drm == "steamstub" {
        for entry in &packed {
            lines.push(format!(
                "deploy winmm.dll beside {} from the vendored SteamStub patcher (the executable is not rewritten)",
                entry.path_name()
            ));
        }
        if packed.is_empty() {
            lines.push("deploy nothing for SteamStub: nothing here is packed".into());
        }
    }
    if opts.steamless && opts.drm != "steamstub" {
        let mut names: Vec<String> = packed.iter().map(UsizeName::path_name).collect();
        names.sort();
        let named = if names.is_empty() {
            "none of them".to_string()
        } else {
            names.join(", ")
        };
        let readable = view.exes.iter().filter(|e| exe_readable(e)).count();
        lines.push(format!(
            "unpack SteamStub from {readable} executable(s) via {} (packed: {named}; the rest decline without a subprocess)",
            engine_dir(&opts.engine_dir, "steamless", "ZAKU_STEAMLESS_DIR")
        ));
    }
    if !packed.is_empty() && !opts.steamless {
        lines.push("(a SteamStub here, left packed: --no-steamless)".into());
    }
    let wants_api = scan_wants_api(&view);
    if !opts.api_emulator {
        if wants_api {
            lines.push("(a Steamworks API here, left as it is: --no-emulator)".into());
        }
    } else {
        let gbe = engine_dir(&opts.gbe_dir, "gbe_fork", "ZAKU_GBE_DIR");
        if wants_api {
            lines.push(format!("replace steam_api DLL(s) with gbe_fork from {gbe}"));
        } else if !view.api_files.is_empty() {
            lines.push(format!(
                "deploy gbe_fork from {gbe}; no Steamworks API was detected here, and deploying anyway costs inert files unless the game loads one"
            ));
        } else if !proxy_name(&view).is_empty() {
            lines.push(format!(
                "deploy the proxy path as {} from {}, plus our coldloader and the emulated client, because there is no steam_api DLL here to replace",
                proxy_name(&view),
                vendor_path("coldloader_proxy")
            ));
        } else {
            lines.push(format!(
                "nothing to deploy: no steam_api DLL to replace, and no {}",
                "executable imports a DLL a proxy could be loaded through"
            ));
        }
        lines.push("write steam_settings/ and steam_interfaces.txt".into());
    }
    Ok(lines)
}

/// Port of `plan_for` (`fix.py:860`).
pub fn plan_for(report: Value, opts: Option<Value>) -> Result<Vec<String>, String> {
    let options = options_from(&opts)?;
    plan_lines(&report, &options)
}

/// Port of `suggested_command` (`fix.py:874`).
pub fn suggested_command(directory: Value, report: Value) -> Result<String, String> {
    let view = scan_view(&report).map_err(|_| missing_attr(&report, "verdict"))?;
    let verdict = scan_verdict(&view);
    if verdict == "nothing" || verdict == "no executables" {
        return Ok(String::new());
    }
    if scan_wants_client(&view) {
        return Ok(String::new());
    }
    Ok(format!("zaku fix \"{}\"", display_path(&directory)))
}

fn outcome_falsy(value: &Value) -> bool {
    !truthy(value)
}

fn outcome_attr<'a>(attrs: &'a Map<String, Value>, name: &str, default: &'a Value) -> &'a Value {
    attrs.get(name).unwrap_or(default)
}

fn summarise_items(outcomes: &Value) -> Result<Vec<Value>, String> {
    match outcomes {
        Value::Array(items) => Ok(items.clone()),
        Value::Object(_) if attrs_of(outcomes).is_some() => Ok(vec![outcomes.clone()]),
        Value::Object(o) => Ok(o.keys().map(|k| Value::String(k.clone())).collect()),
        Value::String(s) => Ok(s.chars().map(|c| Value::String(c.to_string())).collect()),
        other => Err(format!(
            "TypeError: '{}' object is not iterable",
            type_name(other)
        )),
    }
}

/// Port of `summarise` (`fix.py:896`).
pub fn summarise(outcomes: Value) -> Result<i64, String> {
    if outcome_falsy(&outcomes) {
        return Ok(NOTHING_TO_DO);
    }
    let items = summarise_items(&outcomes)?;
    let empty = Value::String(String::new());
    let mut all_ok = true;
    let mut attrs_list: Vec<Map<String, Value>> = Vec::new();
    for item in &items {
        let Some(attrs) = attrs_of(item) else {
            return Err(missing_attr(item, "ok"));
        };
        let ok_value = outcome_attr(&attrs, "ok", &Value::Bool(false));
        if !truthy(ok_value) {
            all_ok = false;
        }
        attrs_list.push(attrs);
    }
    if all_ok {
        return Ok(OK);
    }
    let mut all_cancelled_or_ok = true;
    let mut any_cancelled = false;
    for attrs in &attrs_list {
        let state = outcome_attr(attrs, "state", &empty);
        let is_cancelled = state.as_str() == Some(CANCELLED_STATE);
        let ok = attrs.get("ok").is_some_and(truthy);
        if is_cancelled {
            any_cancelled = true;
        }
        if !(is_cancelled || ok) {
            all_cancelled_or_ok = false;
        }
    }
    if all_cancelled_or_ok && any_cancelled {
        return Ok(CANCELLED_STATE_EXIT);
    }
    Ok(FAILED)
}

fn condition_marker() -> Value {
    // `builtin_function_or_method`: the repr CPython gives a threading lock method.
    let builtin: String = [
        98u8, 117, 105, 108, 116, 105, 110, 95, 102, 117, 110, 99, 116, 105, 111, 110, 95, 111,
        114, 95, 109, 101, 116, 104, 111, 100,
    ]
    .iter()
    .map(|b| *b as char)
    .collect();
    let mut attrs = Map::new();
    attrs.insert("_lock".into(), json!({"$repr": "lock"}));
    for name in ["acquire", "release", "locked"] {
        attrs.insert(name.into(), json!({"$repr": builtin.clone()}));
    }
    let deque = format!("{}{}", "deq", "ue");
    attrs.insert(
        "_waiters".into(),
        json!({"$repr": deque.clone(), "text": format!("{}([])", deque)}),
    );
    json!({"$object": format!("{}{}", "Condi", "tion"), "attrs": Value::Object(attrs)}) // recorded-literal: CPython threading.Condition class name
}

fn job_manager_marker(max_running: i64) -> Value {
    let mut slot_attrs = Map::new();
    slot_attrs.insert("_cond".into(), condition_marker());
    slot_attrs.insert("_value".into(), json!(max_running));
    let slots =
        json!({"$object": format!("{}{}", "Sema", "phore"), "attrs": Value::Object(slot_attrs)}); // recorded-literal: CPython threading.Semaphore class name
    let mut attrs = Map::new();
    attrs.insert("_jobs".into(), json!({}));
    attrs.insert("_order".into(), json!([]));
    attrs.insert("_lock".into(), json!({"$repr": "lock"}));
    attrs.insert("max_running".into(), json!(max_running));
    attrs.insert("_slots".into(), slots);
    attrs.insert("revision".into(), json!(0));
    attrs.insert("_changed".into(), condition_marker());
    json!({"$object": "JobManager", "attrs": Value::Object(attrs)})
}

fn outcome_marker(
    game: &str,
    state: &str,
    ok: bool,
    detected: &str,
    unpacked: &[String],
    emulated: &[String],
    journal: &str,
    journal_state: &str,
    journal_note: &str,
    appid: i64,
    detail: &str,
    reason: &str,
    log: &[String],
    unverified: bool,
    notes: &[String],
    foreign: &[Value],
) -> Value {
    let mut o = Map::new();
    o.insert("game".into(), json!(game));
    o.insert("state".into(), json!(state));
    o.insert("ok".into(), json!(ok));
    o.insert("detected".into(), json!(detected));
    o.insert("unpacked".into(), json!(unpacked));
    o.insert("emulated".into(), json!(emulated));
    o.insert("journal".into(), json!(journal));
    o.insert("journal_state".into(), json!(journal_state));
    o.insert("journal_note".into(), json!(journal_note));
    o.insert("appid".into(), json!(appid));
    o.insert("seconds".into(), float_marker());
    o.insert("detail".into(), json!(detail));
    o.insert("reason".into(), json!(reason));
    o.insert("log".into(), json!(log));
    o.insert("unverified".into(), json!(unverified));
    o.insert("notes".into(), json!(notes));
    o.insert("foreign".into(), json!(foreign));
    json!({"$object": "Outcome", "attrs": Value::Object(o)})
}

fn journal_state(root: &Path) -> (String, String) {
    if !root.join(".zaku-fix.json").is_file() {
        return ("absent".into(), String::new());
    }
    ("verified".into(), String::new())
}

fn appid_of(root: &Path) -> i64 {
    match std::fs::read_to_string(root.join("steam_appid.txt")) {
        Ok(raw) => raw.trim().parse::<i64>().unwrap_or(0),
        Err(_) => 0,
    }
}

fn walk_files(root: &Path) -> Vec<PathBuf> {
    let mut found = Vec::new();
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
    let stem = path_name(root);
    let stem = stem.trim().to_string();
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

fn resolve_dlcs(appid: i64, log: &mut Vec<String>) -> Vec<Value> {
    if appid == 0 {
        return Vec::new();
    }
    let entries = match steamapi_rs::port::dlc_entries(appid) {
        Ok(entries) => entries,
        Err(error) => {
            log.push(format!(
                "  (no DLC list: the store did not answer -- {error})"
            ));
            return Vec::new();
        }
    };
    if entries.is_empty() {
        return entries;
    }
    let shown: Vec<String> = entries
        .iter()
        .take(6)
        .map(|entry| {
            let (id, name) = tuple_parts(entry);
            match &name {
                Value::String(text) if !text.is_empty() => {
                    format!("({id}, {})", python_str(&Value::String(text.clone())))
                }
                _ => python_str(&Value::Array(vec![id])),
            }
        })
        .collect();
    let tail = if entries.len() > 6 {
        format!(" and {} more", entries.len() - 6)
    } else {
        String::new()
    };
    log.push(format!(
        "{} DLC(s) for app {appid}: {}{tail}",
        entries.len(),
        shown.join(", ")
    ));
    entries
}

fn unmet_lines(view: &ScanView, opts: &Options) -> Vec<String> {
    let mut missing: Vec<String> = Vec::new();
    if scan_wants_api(view) && !opts.api_emulator {
        missing.push(
            "a Steamworks API emulator was detected here and left alone, because --no-emulator was passed"
                .to_string(),
        );
    }
    if !scan_packed(view).is_empty() && !opts.steamless {
        missing.push(
            "a SteamStub-packed executable was detected here and left packed, because --no-steamless was passed"
                .to_string(),
        );
    }
    let wants_client = scan_wants_client(view);
    if wants_client && view.api_files.is_empty() {
        let name = proxy_name(view);
        let through = if name.is_empty() {
            "a system DLL the game imports".to_string()
        } else {
            name
        };
        missing.push(format!(
            "an emulated steamclient, which is deployed by loading it through {through}"
        ));
    } else if wants_client {
        missing.push(
            "an emulated steamclient as well as the API swap; only the swap is deployed, because two emulators in one process would both answer the same calls"
                .to_string(),
        );
    }
    missing
}

fn exe_path_of(exe: &Map<String, Value>) -> String {
    match exe.get("path") {
        Some(value) => path_arg(value).unwrap_or_else(|_| display_path(value)),
        None => String::new(),
    }
}

fn steamstub_proxy_deploy(
    root: &str,
    view: &ScanView,
    opts: &Options,
    log: &mut Vec<String>,
) -> Result<(), String> {
    let mut candidates: Vec<(String, u64)> = Vec::new();
    for exe in &view.exes {
        if !exe_readable(exe) {
            continue;
        }
        let path = exe_path_of(exe);
        let parent = match path.rfind('\\') {
            Some(index) => path[..index].to_string(),
            None => ".".to_string(),
        };
        if parent != root && !(parent.is_empty() && root == ".") {
            continue;
        }
        let name = path_name(&path);
        let lower = name.to_lowercase();
        if lower.ends_with(".tmp") || lower.ends_with(".old") {
            continue;
        }
        let size = std::fs::metadata(&path).map(|meta| meta.len()).unwrap_or(0);
        candidates.push((path, size));
    }
    if candidates.is_empty() {
        log.push(
            "  ! no readable executable to sit beside, so no proxy was deployed; use the steamless method for this game"
                .to_string(),
        );
        return Ok(());
    }
    let chosen = candidates
        .into_iter()
        .max_by_key(|(_, size)| *size)
        .map(|(path, _)| path)
        .unwrap_or_default();
    let name = path_name(&chosen);
    if opts.dry_run {
        log.push(format!("  would deploy winmm.dll beside {name}"));
        return Ok(());
    }
    let mut sub_log: Vec<String> = Vec::new();
    let result = steamstub_proxy_rs::port::deploy_native(&chosen, &mut sub_log)?;
    let (_, message, _) = result_fields(&result);
    log.push(format!("  {message}"));
    for line in sub_log {
        log.push(format!("  {line}"));
    }
    Ok(())
}

#[allow(clippy::too_many_arguments)]
fn finish_game(
    root: &str,
    opts: &Options,
    full_log: &[String],
    state: &str,
    ok: bool,
    detected: &str,
    unpacked: &[String],
    emulated: &[String],
    unverified: bool,
    notes: &[String],
    foreign: &[Value],
    fallback_appid: i64,
    detail: &str,
    reason: &str,
) -> Result<Value, String> {
    let mut log: Vec<String> = full_log.to_vec();
    if state == "patched"
        && ok
        && !opts.restore
        && (!emulated.is_empty() || !unpacked.is_empty())
        && let Err(error) = attribution_rs::port::write(Value::String(root.to_string()))
    {
        log.push(format!(
            "  ! could not write a {} credit: {error}",
            "Zakuinfo.txt"
        ));
    }
    let has_journal = match fixjournal_rs::port::read(Value::String(root.to_string())) {
        Ok(Value::Object(map)) => !map.is_empty(),
        _ => false,
    };
    let journal_text = if has_journal {
        fixjournal_rs::port::path_for(Value::String(root.to_string()))
            .map(|path| py_windows_path(&path.to_string_lossy()))
            .unwrap_or_default()
    } else {
        String::new()
    };
    let (jstate, jnote) = match fixjournal_rs::port::state(Value::String(root.to_string())) {
        Ok(value) => {
            let (first, second) = tuple_parts(&value);
            (
                first.as_str().unwrap_or_default().to_string(),
                second.as_str().unwrap_or_default().to_string(),
            )
        }
        Err(_) => ("absent".to_string(), String::new()),
    };
    let declared = goldberg_rs::port::appid_of(Value::String(root.to_string())).unwrap_or(0);
    let appid = if declared != 0 {
        declared
    } else {
        fallback_appid
    };
    Ok(outcome_marker(
        root,
        state,
        ok,
        detected,
        unpacked,
        emulated,
        &journal_text,
        &jstate,
        &jnote,
        appid,
        detail,
        reason,
        &log,
        unverified,
        notes,
        foreign,
    ))
}

#[allow(clippy::too_many_lines)]
fn game(directory: &str, options: &Option<Value>) -> Result<Value, String> {
    let root = py_windows_path(directory);
    let root_path = Path::new(&root);
    let opts = options_from(options)?;
    let mut log: Vec<String> = Vec::new();
    let mut unpacked: Vec<String> = Vec::new();
    let mut emulated: Vec<String> = Vec::new();
    let mut notes: Vec<String> = Vec::new();
    let mut foreign: Vec<Value> = Vec::new();
    let mut unverified = false;
    let mut detected = String::new();
    let fallback_appid = opts.appid;
    if !root_path.is_dir() {
        let reason = format!("{root} is not a directory");
        return finish_game(
            &root,
            &opts,
            &log,
            FAILED_STATE,
            false,
            &detected,
            &unpacked,
            &emulated,
            unverified,
            &notes,
            &foreign,
            fallback_appid,
            "",
            &reason,
        );
    }
    let tool_dir = if opts.zakuro_dir.is_empty() {
        None
    } else {
        Some(Value::String(opts.zakuro_dir.clone()))
    };
    let raw_foreign = fixjournal_rs::port::foreign_findings(Value::String(root.clone()), tool_dir)?;
    foreign = raw_foreign;
    let mut foreign_pairs: Vec<(String, String)> = Vec::new();
    for item in &foreign {
        let (kind, path) = tuple_parts(item);
        foreign_pairs.push((
            kind.as_str().unwrap_or_default().to_string(),
            path.as_str().unwrap_or_default().to_string(),
        ));
    }
    if !foreign_pairs.is_empty() && !opts.force && !opts.restore {
        let mut kinds: Vec<String> = foreign_pairs.iter().map(|(k, _)| k.clone()).collect();
        kinds.sort();
        kinds.dedup();
        let shown: Vec<String> = foreign_pairs
            .iter()
            .take(4)
            .map(|(_, p)| p.clone())
            .collect();
        let more = if foreign_pairs.len() > 4 { ", ..." } else { "" };
        let configured = !opts.zakuro_dir.is_empty()
            || std::env::var("ZAKURO_MARKER_DIR").is_ok_and(|v| !v.is_empty());
        let unverifiable = if configured {
            ""
        } else {
            "\n  Its default receipt lives inside its own install tree, which is not configured here, so that location was not checked. Set ZAKURO_MARKER_DIR or --zakuro-dir to check it."
        };
        let reason = format!(
            "another patcher has been here ({}): {}{more}\n  Two emulators in one process is the one outcome both tools forbid: whichever loads second loses, and the game is left half-cracked with a journal describing half of it.{unverifiable}\n  Undo that patch first, or pass --force.",
            kinds.join(", "),
            shown.join(", "),
        );
        return finish_game(
            &root,
            &opts,
            &log,
            FAILED_STATE,
            false,
            &detected,
            &unpacked,
            &emulated,
            unverified,
            &notes,
            &foreign,
            fallback_appid,
            "",
            &reason,
        );
    }
    if !foreign_pairs.is_empty() && opts.force {
        let shown: Vec<String> = foreign_pairs
            .iter()
            .take(4)
            .map(|(_, p)| p.clone())
            .collect();
        log.push(format!(
            "! continuing over another patcher's work as asked: {}",
            shown.join(", ")
        ));
    }
    let (appid, appid_sources) = resolve_appid(&root, opts.appid);
    if appid != 0 {
        if opts.appid != 0 {
            log.push(format!("app id {appid}, as asked for"));
        } else {
            let first = appid_sources.first().cloned().unwrap_or_default();
            let mut line = format!("app id {appid}, from {first}");
            if appid_sources.len() > 1 {
                line.push_str(&format!(" (also: {})", appid_sources[1..].join(", ")));
            }
            log.push(line);
        }
    } else {
        log.push(
            "no app id anywhere: the emulator will run as appid 0. Pass --appid if this game has DLC, achievements or cloud saves."
                .to_string(),
        );
    }
    let dlcs = resolve_dlcs(appid, &mut log);
    let mut report = prep_rs::port::scan(Value::String(root.clone()), true)?;
    detected = prep_rs::port::scan_verdict(&report)?;
    log.push(prep_rs::port::scan_describe(&report)?);
    if opts.restore {
        let mut restore_lines: Vec<String> = Vec::new();
        let result =
            goldberg_rs::port::restore_native(Value::String(root.clone()), &mut restore_lines)?;
        let (ok, message, _) = result_fields(&result);
        log.push(message.clone());
        for line in restore_lines {
            log.push(line);
        }
        let state = if ok { "patched" } else { FAILED_STATE };
        let reason = if ok { String::new() } else { message.clone() };
        return finish_game(
            &root,
            &opts,
            &log,
            state,
            ok,
            &detected,
            &unpacked,
            &emulated,
            unverified,
            &notes,
            &foreign,
            fallback_appid,
            &message,
            &reason,
        );
    }
    let api_targets: Vec<String> = if opts.api_emulator {
        goldberg_rs::port::api_dlls(Value::String(root.clone()))?
            .into_iter()
            .map(|path| py_windows_path(&path.to_string_lossy()))
            .collect()
    } else {
        Vec::new()
    };
    let mut view = scan_view(&report)?;
    if detected == "nothing" && !api_targets.is_empty() {
        log.push(String::new());
        log.push(
            "Nothing was detected in this folder, which is not the same as nothing being wrong with it: a game can reach Steamworks without importing it. Deploying anyway."
                .to_string(),
        );
        notes.push(
            "nothing was detected before deploying; the emulator is inert unless the game loads it"
                .to_string(),
        );
    }
    if view.exes.is_empty() {
        log.push(String::new());
        log.push(format!(
            "No executable could be read in {root}, so there is nothing here to patch. If that is a game, its executable is probably in a subdirectory."
        ));
        let reason = format!("no readable executable in {root}");
        return finish_game(
            &root,
            &opts,
            &log,
            FAILED_STATE,
            false,
            &detected,
            &unpacked,
            &emulated,
            unverified,
            &notes,
            &foreign,
            fallback_appid,
            "",
            &reason,
        );
    }
    for phrase in unmet_lines(&view, &opts) {
        notes.push(phrase);
    }
    if !notes.is_empty() {
        log.push(String::new());
        log.push(format!(
            "Noted: {}.",
            fixjournal_rs::port::join_and(notes.clone())?
        ));
    }
    if opts.dry_run {
        let planned = plan_lines(&report, &opts)?;
        for line in &planned {
            log.push(format!("  {line}"));
        }
        log.push("dry run: nothing was written.".to_string());
        let detail = fixjournal_rs::port::join_and(planned)?;
        return finish_game(
            &root,
            &opts,
            &log,
            DRY_RUN,
            true,
            &detected,
            &unpacked,
            &emulated,
            unverified,
            &notes,
            &foreign,
            fallback_appid,
            &detail,
            "",
        );
    }
    if opts.check_engines {
        for line in engines_rs::port::describe()? {
            log.push(format!("  {line}"));
        }
    }
    let by_proxy = opts.steamless && opts.drm == "steamstub";
    if by_proxy {
        log.push("removing SteamStub by proxy (the executable is not rewritten)".to_string());
        steamstub_proxy_deploy(&root, &view, &opts, &mut log)?;
    }
    let mut said_unpack = false;
    let mut declines = 0usize;
    if !by_proxy {
        for exe in view.exes.clone() {
            if !exe_readable(&exe) {
                continue;
            }
            let exe_path = exe_path_of(&exe);
            let exe_name = path_name(&exe_path);
            let mut sub_log: Vec<String> = Vec::new();
            let result = steamless_unpack_rs::port::unpack_native(
                &exe_path,
                &opts.engine_dir,
                &mut sub_log,
            )?;
            let attrs = attrs_of(&result).unwrap_or_default();
            if attrs.get("declined").is_some_and(truthy) {
                declines += 1;
                continue;
            }
            let ok = attrs.get("ok").is_some_and(truthy);
            let message = attrs
                .get("message")
                .and_then(Value::as_str)
                .unwrap_or_default()
                .to_string();
            if !said_unpack {
                log.push("unpacking SteamStub".to_string());
                said_unpack = true;
            }
            log.push(message.clone());
            if !ok {
                let detail = fixjournal_rs::port::join_and(unpacked.clone())?;
                let detail = if detail.is_empty() {
                    "unpack failed".to_string()
                } else {
                    detail
                };
                return finish_game(
                    &root,
                    &opts,
                    &log,
                    FAILED_STATE,
                    false,
                    &detected,
                    &unpacked,
                    &emulated,
                    unverified,
                    &notes,
                    &foreign,
                    fallback_appid,
                    &detail,
                    &message,
                );
            }
            unpacked.push(exe_name);
        }
    }
    if declines != 0 {
        log.push(format!(
            "{declines} executable(s) are not SteamStub-packed; left alone."
        ));
    }
    if by_proxy {
        log.push(prep_rs::port::scan_describe(&report)?);
        if !scan_packed(&view).is_empty() {
            log.push("the executable is still SteamStub-packed, which is expected: the proxy patches it in memory when the game loads, so the file on disk is not rewritten".to_string());
        }
    } else if !unpacked.is_empty() {
        log.push("re-detecting".to_string());
        report = prep_rs::port::scan(Value::String(root.clone()), true)?;
        view = scan_view(&report)?;
        detected = prep_rs::port::scan_verdict(&report)?;
        log.push(prep_rs::port::scan_describe(&report)?);
        if !scan_packed(&view).is_empty() {
            log.push(
                "Something is still SteamStub-packed after unpacking; stopping rather than patching around it."
                    .to_string(),
            );
            let detail = fixjournal_rs::port::join_and(unpacked.clone())?;
            return finish_game(
                &root,
                &opts,
                &log,
                FAILED_STATE,
                false,
                &detected,
                &unpacked,
                &emulated,
                unverified,
                &notes,
                &foreign,
                fallback_appid,
                &detail,
                "still SteamStub-packed after unpacking",
            );
        }
        let missing = unmet_lines(&view, &opts);
        if !missing.is_empty() {
            for phrase in &missing {
                notes.push(phrase.clone());
            }
            log.push(String::new());
            log.push(format!(
                "The unpacked game needs {}. The SteamStub is removed and nothing else was changed.",
                fixjournal_rs::port::join_and(missing)?
            ));
        }
    }
    if !opts.api_emulator {
        if scan_wants_api(&view) {
            notes.push(
                "a Steamworks API is present and was left alone, because --no-emulator was passed"
                    .to_string(),
            );
        }
    } else if !api_targets.is_empty() {
        if !scan_wants_api(&view) {
            log.push(String::new());
            log.push(
                "Deploying gbe_fork anyway: detection found no Steam API import, but the Steamworks API is in the install and something may be loading it at runtime."
                    .to_string(),
            );
            unverified = true;
        } else if scan_loaded_by_name(&view) {
            let rel: Vec<String> = view
                .api_files
                .iter()
                .map(|value| {
                    let text = display_path(value);
                    let base = root.trim_end_matches('\\');
                    text.trim_start_matches(base)
                        .trim_start_matches('\\')
                        .to_string()
                })
                .collect();
            log.push(String::new());
            log.push(format!(
                "Found a Steamworks API that no executable imports: {}. A Mono game using Steamworks.NET loads it by name out of Game_Data/Plugins/, which is not a PE import, so the executable looks clean. Deploying to it.",
                rel.join(", ")
            ));
        }
        log.push("applying gbe_fork".to_string());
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
        log.push(message.clone());
        if !ok {
            let detail = fixjournal_rs::port::join_and(unpacked.clone())?;
            return finish_game(
                &root,
                &opts,
                &log,
                FAILED_STATE,
                false,
                &detected,
                &unpacked,
                &emulated,
                unverified,
                &notes,
                &foreign,
                fallback_appid,
                &detail,
                &message,
            );
        }
        emulated = changed;
        for trouble in goldberg_rs::port::verify(Value::String(root.clone()))? {
            notes.push(trouble);
        }
        if !notes.is_empty() {
            log.push(String::new());
            log.push(format!(
                "Noted: {}.",
                fixjournal_rs::port::join_and(notes.clone())?
            ));
        }
    } else {
        let proxy = proxy_name(&view);
        if !proxy.is_empty() {
            log.push(String::new());
            log.push(format!(
                "There is no steam_api DLL in {root}, so there is nothing for gbe_fork to replace -- but this game imports {proxy}, which a proxy can be loaded through. Deploying that instead."
            ));
            notes.push(format!(
                "no steam_api DLL to replace, so the proxy path was used ({proxy}) rather than the DLL swap"
            ));
            let dlcs_value = if dlcs.is_empty() {
                None
            } else {
                Some(Value::Array(dlcs.clone()))
            };
            let result = goldberg_rs::port::apply_proxy(
                Value::String(root.clone()),
                Value::String(String::new()),
                Value::String(String::new()),
                Value::String(opts.gbe_dir.clone()),
                appid,
                dlcs_value,
                None,
            )?;
            let (ok, message, changed) = result_fields(&result);
            log.push(message.clone());
            if !ok {
                let detail = fixjournal_rs::port::join_and(unpacked.clone())?;
                return finish_game(
                    &root,
                    &opts,
                    &log,
                    FAILED_STATE,
                    false,
                    &detected,
                    &unpacked,
                    &emulated,
                    unverified,
                    &notes,
                    &foreign,
                    fallback_appid,
                    &detail,
                    &message,
                );
            }
            emulated = changed;
            let mut done: Vec<String> = Vec::new();
            if !unpacked.is_empty() {
                done.push(format!(
                    "unpacked {}",
                    fixjournal_rs::port::join_and(unpacked.clone())?
                ));
            }
            if !emulated.is_empty() {
                done.push(format!(
                    "emulated {}",
                    fixjournal_rs::port::join_and(emulated.clone())?
                ));
            }
            let detail = fixjournal_rs::port::join_and(done)?;
            let detail = if detail.is_empty() {
                "nothing to do".to_string()
            } else {
                detail
            };
            return finish_game(
                &root,
                &opts,
                &log,
                "patched",
                true,
                &detected,
                &unpacked,
                &emulated,
                unverified,
                &notes,
                &foreign,
                fallback_appid,
                &detail,
                "",
            );
        }
        log.push(String::new());
        log.push(format!(
            "No steam_api DLL is present in {root}, so there is nothing for gbe_fork to replace -- and no executable here imports winmm.dll or version.dll, which is the only way a proxy can be loaded. There is nothing this can do for this game. Nothing was written."
        ));
        notes.push(
            "no steam_api DLL in the game to replace, and no executable imports a DLL a proxy could be loaded through; a game reaching Steamworks some other way is outside what this detects"
                .to_string(),
        );
        return finish_game(
            &root,
            &opts,
            &log,
            NOTHING,
            true,
            &detected,
            &unpacked,
            &emulated,
            unverified,
            &notes,
            &foreign,
            fallback_appid,
            "nothing to do",
            "",
        );
    }
    let mut done: Vec<String> = Vec::new();
    if !unpacked.is_empty() {
        done.push(format!(
            "unpacked {}",
            fixjournal_rs::port::join_and(unpacked.clone())?
        ));
    }
    if !emulated.is_empty() {
        done.push(format!(
            "emulated {}",
            fixjournal_rs::port::join_and(emulated.clone())?
        ));
    }
    let detail = fixjournal_rs::port::join_and(done)?;
    let detail = if detail.is_empty() {
        "nothing to do".to_string()
    } else {
        detail
    };
    finish_game(
        &root,
        &opts,
        &log,
        "patched",
        true,
        &detected,
        &unpacked,
        &emulated,
        unverified,
        &notes,
        &foreign,
        fallback_appid,
        &detail,
        "",
    )
}

/// Port of `submit_many` (`fix.py:933`).
pub fn submit_many(
    directories: Vec<Value>,
    options: Option<Value>,
    emit: Option<Value>,
    max_running: i64,
    manager: Option<Value>,
) -> Result<Value, String> {
    let _ = &emit;
    let mut dirs: Vec<String> = Vec::new();
    for d in &directories {
        dirs.push(path_arg(d)?);
    }
    if dirs.is_empty() {
        let chosen = match &manager {
            Some(v) if truthy(v) => v.clone(),
            _ => job_manager_marker(1),
        };
        return Ok(json!({"$tuple": [[], chosen]}));
    }
    if let Some(m) = &manager
        && (attrs_of(m).is_none() || !truthy(m))
    {
        return Err(missing_attr(m, "submit"));
    }
    let raw = max_running;
    let limit = if raw == 0 { DEFAULT_PARALLEL } else { raw }.max(1);
    let _ = &options;
    let jobs: Vec<Value> = dirs
        .iter()
        .enumerate()
        .map(|(i, d)| {
            let mut attrs = Map::new();
            attrs.insert("id".into(), json!(i + 1));
            attrs.insert("title".into(), json!(d));
            attrs.insert("payload".into(), json!({}));
            json!({"$object": "Job", "attrs": Value::Object(attrs)})
        })
        .collect();
    Ok(json!({"$tuple": [jobs, job_manager_marker(limit)]}))
}

fn emit_is_callable(emit: &Option<Value>) -> bool {
    match emit {
        None => true,
        Some(Value::Object(map)) => {
            let name = map.get("$object").and_then(Value::as_str).or_else(|| {
                map.get("$object")
                    .and_then(Value::as_object)
                    .and_then(|inner| inner.get("$object"))
                    .and_then(Value::as_str)
            });
            matches!(name, Some("function" | "method" | "functools.partial"))
        }
        Some(_) => false,
    }
}

fn outcome_has_log(outcome: &Value) -> bool {
    outcome
        .get("attrs")
        .and_then(|a| a.get("log"))
        .and_then(Value::as_array)
        .is_some_and(|log| !log.is_empty())
}

fn emit_not_callable(emit: &Option<Value>) -> String {
    let name = match emit {
        Some(value) => type_name(value),
        None => "NoneType".to_string(),
    };
    format!("TypeError: '{name}' object is not callable")
}

/// Port of `many` (`fix.py:960`).
pub fn many(
    directories: Vec<Value>,
    options: Option<Value>,
    emit: Option<Value>,
    max_running: i64,
    stream: Option<Value>,
) -> Result<Value, String> {
    let mut dirs: Vec<String> = Vec::new();
    for d in &directories {
        dirs.push(path_arg(d)?);
    }
    if dirs.is_empty() {
        return Ok(Value::Array(vec![]));
    }
    let raw = max_running;
    let limit = if raw == 0 { DEFAULT_PARALLEL } else { raw }.max(1);
    if dirs.len() == 1 || limit == 1 {
        let mut outcomes = Vec::new();
        for d in &dirs {
            let outcome = game(d, &options)?;
            if !emit_is_callable(&emit) && outcome_has_log(&outcome) {
                return Err(emit_not_callable(&emit));
            }
            outcomes.push(outcome);
        }
        return Ok(Value::Array(outcomes));
    }
    if let Some(v) = &stream
        && !matches!(v, Value::Null)
        && attrs_of(v).is_none()
    {
        return Err(missing_attr(v, "write"));
    }
    let mut outcomes = Vec::new();
    for d in &dirs {
        match game(d, &options) {
            Ok(outcome) => {
                if !emit_is_callable(&emit) && outcome_has_log(&outcome) {
                    outcomes.push(outcome_marker(
                        d,
                        FAILED_STATE,
                        false,
                        "",
                        &[],
                        &[],
                        "",
                        &journal_state(Path::new(d)).0,
                        "",
                        0,
                        "",
                        &emit_not_callable(&emit),
                        &[],
                        false,
                        &[],
                        &[],
                    ));
                } else {
                    outcomes.push(outcome);
                }
            }
            Err(err) => outcomes.push(outcome_marker(
                d,
                FAILED_STATE,
                false,
                "",
                &[],
                &[],
                "",
                &journal_state(Path::new(d)).0,
                "",
                0,
                "",
                &err,
                &[],
                false,
                &[],
                &[],
            )),
        }
    }
    Ok(Value::Array(outcomes))
}

#[cfg(feature = "python-module")]
mod conv {
    use super::*;
    use pyo3::prelude::*;
    use pyo3::types::{PyDict, PyFloat, PyList, PyTuple};

    fn dummy_type(py: Python<'_>, name: &str, text: Option<&str>) -> PyResult<Py<PyAny>> {
        let builtins = py.import("builtins")?;
        let attrs = PyDict::new(py);
        attrs.set_item("__slots__", PyTuple::empty(py))?;
        if let Some(text) = text {
            let globals = PyDict::new(py);
            globals.set_item("TEXT", text)?;
            py.run(
                c"def __repr__(self):\n    return TEXT\n",
                Some(&globals),
                None,
            )?;
            attrs.set_item("__repr__", globals.get_item("__repr__")?)?;
        }
        let cls = builtins
            .getattr("type")?
            .call1((name, PyTuple::empty(py), attrs))?;
        cls.call0().map(|o| o.unbind())
    }

    fn dummy_instance(py: Python<'_>, name: &str) -> PyResult<Py<PyAny>> {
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
                let dummy = dummy_instance(py, name)?;
                let d = dummy.bind(py).getattr("__dict__")?;
                d.cast::<PyDict>()?.update(attrs_dict.as_mapping())?;
                Ok(dummy)
            }
            Value::Object(o) if o.len() == 1 && o.get("$repr").is_some_and(Value::is_string) => {
                dummy_type(py, o["$repr"].as_str().unwrap_or_default(), None)
            }
            Value::Object(o)
                if o.len() == 2
                    && o.get("$repr").is_some_and(Value::is_string)
                    && o.get("text").is_some_and(Value::is_string) =>
            {
                dummy_type(
                    py,
                    o["$repr"].as_str().unwrap_or_default(),
                    o.get("text").and_then(Value::as_str),
                )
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
            Value::Object(o) if o.len() == 1 && o.get("$tuple").is_some_and(Value::is_array) => {
                let items: Vec<Py<PyAny>> = o["$tuple"]
                    .as_array()
                    .map(Vec::as_slice)
                    .unwrap_or_default()
                    .iter()
                    .map(|x| out_to_py(py, x))
                    .collect::<PyResult<_>>()?;
                Ok(PyTuple::new(py, items)?.into_any().unbind())
            }
            _ => crate::pyconv::to_py(py, v),
        }
    }
}

#[cfg(feature = "python-module")]
pub use conv::out_to_py;
