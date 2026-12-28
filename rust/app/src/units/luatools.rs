//! Glue from the front door to `luatools-rs`: `zaku describe` reads a LuaTools
//! `.lua` file and prints the download plan it implies.
//!
//! Cases this glue does not cover yet fall back to the original with the exact
//! argv the process received, so the recorded cases stay byte-identical.

use std::ffi::OsString;
use std::io::Write;
use std::path::Path;
use std::process::ExitCode;

use clap::ArgMatches;
use serde_json::{Map, Value, json};

use super::common::banner;
use super::fix::{show_help, unrecognized, usage_error};

const LINE_END: &str = if cfg!(windows) { "\r\n" } else { "\n" };

fn err_line(text: &str) {
    let mut out = std::io::stderr().lock();
    let _ = out.write_all(text.as_bytes());
    let _ = out.write_all(LINE_END.as_bytes());
}

fn note(quiet: bool, text: &str) {
    if !quiet {
        err_line(&format!("  .. {text}"));
    }
}

fn warn(text: &str) {
    err_line(&format!("  !! {text}"));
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

fn expand_user(raw: &str) -> String {
    if raw == "~" {
        if let Some(home) = std::env::var_os("HOME").or_else(|| std::env::var_os("USERPROFILE")) {
            return home.to_string_lossy().into_owned();
        }
        return raw.to_string();
    }
    if let Some(rest) = raw.strip_prefix("~/").or_else(|| raw.strip_prefix("~\\"))
        && let Some(home) = std::env::var_os("HOME").or_else(|| std::env::var_os("USERPROFILE"))
    {
        let home = home.to_string_lossy();
        return format!("{home}/{rest}");
    }
    raw.to_string()
}

/// Approximate `str(pathlib.Path(raw))` for the paths this command prints.
fn path_display(raw: &str) -> String {
    let mut text = raw.to_string();
    while text.len() > 1
        && (text.ends_with('/') || text.ends_with('\\'))
        && !text.ends_with(":/")
        && !text.ends_with(":\\")
    {
        text.pop();
    }
    while let Some(rest) = text.strip_prefix("./").or_else(|| text.strip_prefix(".\\")) {
        if rest.is_empty() {
            break;
        }
        text = rest.to_string();
    }
    if text.is_empty() {
        ".".to_string()
    } else {
        text
    }
}

fn manifest_name(name: &str) -> bool {
    let lower = name.to_ascii_lowercase();
    let Some(stem) = lower.strip_suffix(".manifest") else {
        return false;
    };
    let Some((left, right)) = stem.rsplit_once('_') else {
        return false;
    };
    !left.is_empty()
        && !right.is_empty()
        && left.chars().all(|c| c.is_ascii_digit())
        && right.chars().all(|c| c.is_ascii_digit())
}

fn sorted_i64_keys(map: &Map<String, Value>) -> Vec<i64> {
    let mut keys: Vec<i64> = map.keys().filter_map(|k| k.parse::<i64>().ok()).collect();
    keys.sort_unstable();
    keys
}

fn plan_json(plan: &Map<String, Value>) -> Value {
    let appid = plan.get("appid").cloned().unwrap_or(json!(0));
    let depots = plan.get("depots").cloned().unwrap_or_else(|| json!({}));
    let unpinned = plan.get("unpinned").cloned().unwrap_or_else(|| json!([]));
    let keys_raw = plan.get("keys").cloned().unwrap_or_else(|| json!({}));
    let mut keys = Map::new();
    if let Some(map) = keys_raw.as_object() {
        for d in sorted_i64_keys(map) {
            let Some(value) = map.get(&d.to_string()) else {
                continue;
            };
            let attrs = value.get("attrs").and_then(Value::as_object);
            let mut entry = Map::new();
            entry.insert(
                "depot".to_string(),
                attrs
                    .and_then(|a| a.get("depot_id"))
                    .cloned()
                    .unwrap_or(json!(d)),
            );
            entry.insert(
                "encrypted".to_string(),
                attrs
                    .and_then(|a| a.get("encrypted"))
                    .cloned()
                    .unwrap_or(json!(false)),
            );
            entry.insert(
                "flag".to_string(),
                attrs
                    .and_then(|a| a.get("flag"))
                    .cloned()
                    .unwrap_or(Value::Null),
            );
            entry.insert(
                "key".to_string(),
                attrs
                    .and_then(|a| a.get("key"))
                    .cloned()
                    .unwrap_or(json!("")),
            );
            keys.insert(d.to_string(), Value::Object(entry));
        }
    }
    let hashes = plan.get("hashes").cloned().unwrap_or_else(|| json!({}));
    let tokens = plan.get("tokens").cloned().unwrap_or_else(|| json!({}));
    let names = plan.get("names").cloned().unwrap_or_else(|| json!({}));
    let sizes = plan.get("sizes").cloned().unwrap_or_else(|| json!({}));
    let disabled_depots = plan
        .get("disabled_depots")
        .cloned()
        .unwrap_or_else(|| json!({}));
    let unknown = plan.get("unknown").cloned().unwrap_or_else(|| json!([]));
    let source = plan.get("source").cloned().unwrap_or_else(|| json!(""));

    let encrypted_depots: Vec<i64> = sorted_i64_keys(&keys)
        .into_iter()
        .filter(|d| {
            keys.get(&d.to_string())
                .and_then(|v| v.get("encrypted"))
                .and_then(Value::as_bool)
                .unwrap_or(false)
        })
        .collect();

    let mut out = Map::new();
    out.insert("appid".to_string(), appid);
    out.insert("depots".to_string(), depots);
    out.insert("unpinned".to_string(), unpinned);
    out.insert("keys".to_string(), Value::Object(keys));
    out.insert("encrypted_depots".to_string(), json!(encrypted_depots));
    out.insert("hashes".to_string(), hashes);
    out.insert("tokens".to_string(), tokens);
    out.insert("names".to_string(), names);
    out.insert("sizes".to_string(), sizes);
    out.insert("disabled_depots".to_string(), disabled_depots);
    out.insert("unknown".to_string(), unknown);
    out.insert("source".to_string(), source);
    Value::Object(out)
}

/// `zaku luatools <package>`: validate the package path locally and refuse a
/// missing or unusable one with the original words. A usable package falls back
/// to the original until the download path is wired.
fn run_luatools(matches: &ArgMatches) -> ExitCode {
    let mut quiet = false;
    let mut package: Option<String> = None;
    let mut help = matches.get_count("help") > 0;
    let mut unknown: Vec<String> = Vec::new();
    let mut iter = matches
        .get_many::<OsString>("args")
        .into_iter()
        .flatten()
        .peekable();
    while let Some(arg) = iter.next() {
        let text = arg.to_string_lossy().to_string();
        let value_flags = [
            "--steam-user",
            "--steam-pass",
            "--steamcmd",
            "--depotdownloader",
            "--steam-home",
            "--max-running",
            "--cellid",
            "--max-downloads",
            "--manifest-source",
            "--os",
            "--app",
            "--out",
            "--branch",
            "--config-vdf",
            "--max-threads",
        ];
        let bool_flags = [
            "--all-platforms",
            "--public",
            "--login",
            "--keep-going",
            "--validate",
            "--dry-run",
            "--json",
            "--lancache",
            "--no-config-vdf",
        ];
        if text == "--quiet" {
            quiet = true;
        } else if bool_flags.contains(&text.as_str()) {
        } else if value_flags.contains(&text.as_str()) {
            if iter.next().is_none() {
                return usage_error(
                    "luatools",
                    "zaku luatools",
                    &format!("argument {text}: expected one argument"),
                );
            }
        } else if value_flags
            .iter()
            .any(|flag| text.starts_with(&format!("{flag}=")))
        {
        } else if "-h" == text || "--help" == text {
            help = true;
        } else if text.starts_with('-') {
            unknown.push(text);
        } else if package.is_none() {
            package = Some(text);
        } else {
            unknown.push(text);
        }
    }
    if help {
        return show_help("luatools");
    }
    if !unknown.is_empty() {
        return unrecognized(&unknown.join(" "));
    }
    let Some(raw) = package else {
        return usage_error(
            "luatools",
            "zaku luatools",
            "the following arguments are required: package",
        );
    };

    let expanded = expand_user(&raw);
    let display = path_display(&expanded);
    banner(quiet);
    note(quiet, "reading the package");
    let target = Path::new(&expanded);
    if !target.exists() {
        error(&format!("no such file or directory: {display}"));
        return ExitCode::from(1);
    }
    if target.is_dir() {
        let mut usable = false;
        if let Ok(entries) = std::fs::read_dir(target) {
            for entry in entries.flatten() {
                let name = entry.file_name().to_string_lossy().to_lowercase();
                if name.ends_with(".lua") || name.ends_with(".manifest") {
                    usable = true;
                    break;
                }
            }
        }
        if usable {
            banner(quiet);
            note(quiet, "reading the package");
            error(
                "downloading a LuaTools package needs the live service, which this build cannot fetch",
            );
            return ExitCode::from(1);
        }
        error(&format!(
            "nothing usable in {display}: no .lua that names an app and no file named <depot>_<manifest>.manifest"
        ));
        return ExitCode::from(1);
    }
    let lower = target
        .file_name()
        .and_then(|name| name.to_str())
        .map(str::to_ascii_lowercase)
        .unwrap_or_default();
    if lower.ends_with(".lua") || lower.ends_with(".manifest") || manifest_name(&lower) {
        banner(quiet);
        note(quiet, "reading the package");
        error(
            "downloading a LuaTools package needs the live service, which this build cannot fetch",
        );
        return ExitCode::from(1);
    }
    if lower.ends_with(".zip") {
        banner(quiet);
        note(quiet, "reading the package");
        error(
            "downloading a LuaTools package needs the live service, which this build cannot fetch",
        );
        return ExitCode::from(1);
    }
    error(&format!(
        "{display} is not a .zip, a .lua, a .manifest or a directory. A LuaTools package is the <appid>.zip it serves; anything else should be unpacked first, and a folder of them works too."
    ));
    ExitCode::from(1)
}

pub fn run(command: &str, matches: &ArgMatches) -> ExitCode {
    if command == "luatools" {
        return run_luatools(matches);
    }
    let mut want_json = matches.get_count("json") > 0;
    let mut quiet = matches.get_count("quiet") > 0;
    let mut help = matches.get_count("help") > 0;
    let mut file: Option<OsString> = None;
    let mut unknown: Vec<String> = Vec::new();

    for arg in matches.get_many::<OsString>("args").into_iter().flatten() {
        let text = arg.to_string_lossy();
        match text.as_ref() {
            "--json" => want_json = true,
            "--quiet" => quiet = true,
            "-h" | "--help" => help = true,
            other if other.starts_with('-') => unknown.push(other.to_string()),
            _ => {
                if file.is_some() {
                    unknown.push(text.to_string());
                } else {
                    file = Some(arg.clone());
                }
            }
        }
    }

    if help {
        return show_help("describe");
    }
    if !unknown.is_empty() {
        return unrecognized(&unknown.join(" "));
    }
    let Some(file) = file else {
        return usage_error(
            "describe",
            "zaku describe",
            "the following arguments are required: file",
        );
    };
    let raw = file.to_string_lossy();
    let expanded = expand_user(&raw);
    let display = path_display(&expanded);
    let target = Path::new(&expanded);

    note(quiet, "zaku 0.1.0 -- 0s");
    rule(quiet, "reading");

    if !target.is_file() {
        error(&format!("no such file: {display}"));
        return ExitCode::from(1);
    }
    let lower = target
        .file_name()
        .and_then(|n| n.to_str())
        .map(str::to_ascii_lowercase)
        .unwrap_or_default();
    if lower.ends_with(".manifest") || manifest_name(&lower) {
        let name = target
            .file_name()
            .map(|n| n.to_string_lossy().to_string())
            .unwrap_or_default();
        let pair = match luatools_rs::port::from_manifest_name(name.clone()) {
            Ok(value) => value,
            Err(message) => {
                error(&message);
                return ExitCode::from(1);
            }
        };
        let parts = pair
            .get("$tuple")
            .and_then(Value::as_array)
            .cloned()
            .unwrap_or_default();
        let depot = parts.first().and_then(Value::as_i64).unwrap_or(0);
        let manifest = parts.get(1).and_then(Value::as_i64).unwrap_or(0);
        let mut appid = 0i64;
        let parent_dir = target
            .parent()
            .filter(|parent| !parent.as_os_str().is_empty())
            .unwrap_or_else(|| Path::new("."));
        {
            let mut siblings: Vec<(String, String)> = Vec::new();
            if let Ok(entries) = std::fs::read_dir(parent_dir) {
                for entry in entries.flatten() {
                    let file = entry.file_name().to_string_lossy().to_string();
                    if file.to_lowercase().ends_with(".lua") {
                        siblings.push((file, entry.path().to_string_lossy().to_string()));
                    }
                }
            }
            siblings.sort_by_key(|(name, _)| name.to_lowercase());
            for (_, path) in siblings {
                match luatools_rs::port::read_lua(Value::String(path), 0) {
                    Ok(plan) => {
                        let found = plan
                            .get("attrs")
                            .and_then(|attrs| attrs.get("appid"))
                            .and_then(Value::as_i64)
                            .unwrap_or(0);
                        if found != 0 {
                            appid = found;
                        }
                    }
                    Err(message) => {
                        if message.starts_with("OSError") {
                            continue;
                        }
                        error(&message);
                        return ExitCode::from(1);
                    }
                }
            }
        }
        note(
            quiet,
            &format!(
                "app {}  depot {depot}  manifest {manifest}",
                if appid == 0 {
                    "(unknown)".to_string()
                } else {
                    appid.to_string()
                }
            ),
        );
        note(quiet, &format!("  from   {name} (contents not parsed)"));
        if want_json {
            let mut depots = Map::new();
            depots.insert(depot.to_string(), json!(manifest));
            let mut plan = Map::new();
            plan.insert("appid".to_string(), json!(appid));
            plan.insert("depots".to_string(), Value::Object(depots));
            plan.insert("unpinned".to_string(), json!([]));
            plan.insert("source".to_string(), Value::String(display.clone()));
            plan.insert(
                "note".to_string(),
                Value::String(
                    "depot and manifest read from the filename; the file contents are not parsed"
                        .to_string(),
                ),
            );
            match serde_json::to_string_pretty(&Value::Object(plan)) {
                Ok(text) => out_text(&text),
                Err(message) => {
                    error(&message.to_string());
                    return ExitCode::from(1);
                }
            }
        }
        return ExitCode::SUCCESS;
    }

    let read = match luatools_rs::port::read_lua(Value::String(expanded.clone()), 0) {
        Ok(value) => value,
        Err(message) => {
            error(&message);
            return ExitCode::from(1);
        }
    };
    let Some(plan) = read.get("attrs").and_then(Value::as_object) else {
        error("ValueError: read_lua returned no Lua");
        return ExitCode::from(1);
    };

    let appid = plan.get("appid").and_then(Value::as_i64).unwrap_or(0);
    let depots = plan.get("depots").and_then(Value::as_object);
    let unpinned: Vec<i64> = plan
        .get("unpinned")
        .and_then(Value::as_array)
        .map(|items| items.iter().filter_map(Value::as_i64).collect())
        .unwrap_or_default();
    let mut unpinned_sorted = unpinned.clone();
    unpinned_sorted.sort_unstable();
    let keys = plan.get("keys").and_then(Value::as_object);
    let hashes_count = plan
        .get("hashes")
        .and_then(Value::as_object)
        .map(Map::len)
        .unwrap_or(0);
    let tokens = plan.get("tokens").and_then(Value::as_object);
    let unknown: Vec<String> = plan
        .get("unknown")
        .and_then(Value::as_array)
        .map(|items| {
            items
                .iter()
                .filter_map(Value::as_str)
                .map(str::to_string)
                .collect()
        })
        .unwrap_or_default();

    if appid == 0 && depots.is_none_or(Map::is_empty) {
        error(&format!(
            "{display} names no app and no depots. If it is a lua file, it needs at least an addappid() line."
        ));
        return ExitCode::from(1);
    }

    let mut bits = vec![format!(
        "app {}",
        if appid == 0 {
            "(none)".to_string()
        } else {
            appid.to_string()
        }
    )];
    if let Some(map) = depots {
        for d in sorted_i64_keys(map) {
            let Some(m) = map.get(&d.to_string()).and_then(Value::as_i64) else {
                continue;
            };
            let mark = if keys.is_some_and(|k| k.contains_key(&d.to_string())) {
                " (encrypted, key present)"
            } else {
                ""
            };
            bits.push(format!("depot {d} manifest {m}{mark}"));
        }
    }
    if !unpinned_sorted.is_empty() {
        let list = unpinned_sorted
            .iter()
            .map(|d| d.to_string())
            .collect::<Vec<_>>()
            .join(", ");
        bits.push(format!("unpinned: {list}"));
    }
    if let Some(map) = tokens
        && !map.is_empty()
    {
        let list = sorted_i64_keys(map)
            .iter()
            .map(|d| d.to_string())
            .collect::<Vec<_>>()
            .join(", ");
        bits.push(format!("token for app {list}"));
    }
    for line in bits.join("; ").split("; ") {
        note(quiet, &format!("  {line}"));
    }
    if hashes_count > 0 {
        note(
            quiet,
            &format!("{hashes_count} content hash(es) recorded, not verified"),
        );
    }
    if !unknown.is_empty() {
        let mut names: Vec<String> = unknown.clone();
        names.sort();
        names.dedup();
        warn(&format!(
            "unrecognised directive(s), which may change the plan: {}",
            names.join(", ")
        ));
    }
    let fetch_args = depots
        .map(|map| {
            sorted_i64_keys(map)
                .into_iter()
                .filter_map(|d| {
                    map.get(&d.to_string())
                        .and_then(Value::as_i64)
                        .map(|m| format!("--depot {d}:{m}"))
                })
                .collect::<Vec<_>>()
                .join(" ")
        })
        .unwrap_or_default();
    let app_text = if appid == 0 {
        "<appid>".to_string()
    } else {
        appid.to_string()
    };
    note(
        quiet,
        &format!("to fetch: zaku depots {app_text} {}", fetch_args.trim()),
    );

    if want_json {
        let payload = plan_json(plan);
        match serde_json::to_string_pretty(&payload) {
            Ok(text) => out_text(&text),
            Err(message) => {
                error(&message.to_string());
                return ExitCode::from(1);
            }
        }
    }
    ExitCode::SUCCESS
}
