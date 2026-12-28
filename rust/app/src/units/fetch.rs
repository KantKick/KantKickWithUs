//! Glue for `zaku get`, `getraw` and `auto`: argument refusals and destination
//! guards are answered natively; downloads fall back.

use std::ffi::OsString;
use std::path::Path;
use std::process::ExitCode;

use clap::ArgMatches;
use serde_json::{Map, Value};

use super::appinfo::{arg_error, help_for};
use super::common::{banner, error, expand_user, norm_path, note, out_text, py_json};

fn pair_number(value: &Value) -> Option<Value> {
    match value {
        Value::Number(n) => Some(Value::Number(n.clone())),
        Value::Object(o) => {
            let text = o.get("$int").and_then(Value::as_str)?;
            if let Ok(n) = text.parse::<i64>() {
                Some(Value::from(n))
            } else {
                text.parse::<u64>().ok().map(Value::from)
            }
        }
        _ => None,
    }
}

#[allow(dead_code)]
fn wired() {
    let _ = fetch_rs::port::summarise;
}

const VALUE_FLAGS: [&str; 29] = [
    "--provider",
    "--out",
    "--os",
    "--osarch",
    "--branch",
    "--manifest-source",
    "--emit",
    "--only",
    "--exclude",
    "--depotkey",
    "--keys-file",
    "--entitlement",
    "--steam-root",
    "--library",
    "--connections",
    "--max-threads",
    "--max-downloads",
    "--depotdownloader",
    "--steamcmd",
    "--steam-home",
    "--steam-user",
    "--steam-pass",
    "--max-running",
    "--cellid",
    "--app-id",
    "--depot-file",
    "--config-vdf",
    "--username",
    "--password",
];

const BOOL_FLAGS: [&str; 19] = [
    "--json",
    "--quiet",
    "--include-language",
    "--allow-suspect-key",
    "--no-config-vdf",
    "--no-keydb",
    "--no-manifesthub",
    "--app-info",
    "--allow-in-steam-library",
    "--no-validate",
    "--keep-going",
    "--dry-run",
    "--validate",
    "--lancache",
    "--steamless",
    "--api-emulator",
    "--game-fixes",
    "--login",
    "--log-run",
];

fn guard_out(out: &str, allow: bool) -> Option<ExitCode> {
    if allow || out.is_empty() {
        return None;
    }
    let dest = norm_path(&expand_user(out));
    let (_, library) = crate::web::state::guard_destination(Path::new(&dest), "download")?;
    let lib = norm_path(&library.to_string_lossy());
    error(&format!(
        "{dest} is inside the Steam library at {lib}. This tool writes downloads, not installs, and putting one there makes Steam's view of the library and the disk disagree. Point --out somewhere else -- a plain empty directory is fine. If you know the existing library is not managed by Steam and you want the game beside it anyway, pass --allow-in-steam-library; nothing is written inside steamapps/ either way."
    ));
    Some(ExitCode::from(1))
}

fn take_value<'a, I: Iterator<Item = &'a OsString>>(
    iter: &mut I,
    inline: Option<String>,
) -> Option<String> {
    if let Some(v) = inline {
        return Some(v);
    }
    iter.next().map(|v| v.to_string_lossy().to_string())
}

pub fn run(command: &str, matches: &ArgMatches) -> ExitCode {
    let mut app = String::new();
    let mut out = String::new();
    let mut allow = false;
    let mut quiet = false;
    let mut app_id: i64 = 0;
    let mut depot_values: Vec<String> = Vec::new();
    let mut depot_file = String::new();
    let mut cellid = String::new();
    let mut dry_run = false;
    let mut want_json = false;

    let mut iter = matches
        .get_many::<OsString>("args")
        .into_iter()
        .flatten()
        .peekable();
    while let Some(arg) = iter.next() {
        let text = arg.to_string_lossy().to_string();
        if text == "-h" || text == "--help" {
            return help_for(command);
        }
        if text.starts_with('-') {
            let name = text.split('=').next().unwrap_or("");
            let inline = text.split_once('=').map(|(_, v)| v.to_string());

            if BOOL_FLAGS.contains(&name) {
                match name {
                    "--quiet" => quiet = true,
                    "--allow-in-steam-library" => allow = true,
                    "--dry-run" => dry_run = true,
                    "--json" => want_json = true,
                    _ => {}
                }
                continue;
            }
            if name == "--depot" {
                let Some(v) = take_value(&mut iter, inline.clone()) else {
                    return arg_error(command, "argument --depot: expected one argument");
                };
                depot_values.push(v);
                continue;
            }
            if VALUE_FLAGS.contains(&name) {
                let Some(v) = take_value(&mut iter, inline.clone()) else {
                    return arg_error(command, &format!("argument {name}: expected one argument"));
                };
                match name {
                    "--out" => out = v,
                    "--app-id" => match v.trim().parse::<i64>() {
                        Ok(number) => app_id = number,
                        Err(_) => {
                            return arg_error(
                                command,
                                &format!("argument --app-id: invalid int value: '{}'", v.trim()),
                            );
                        }
                    },
                    "--depot-file" => depot_file = v,
                    "--cellid" => cellid = v,
                    _ => {}
                }
                continue;
            }
            return arg_error(command, &format!("unrecognized arguments: {text}"));
        }
        if app.is_empty() {
            app = text;
        } else {
            return arg_error(command, &format!("unrecognized arguments: {text}"));
        }
    }
    let raw_cell = cellid.trim();
    if !raw_cell.is_empty() && !raw_cell.chars().all(|c| c.is_ascii_digit()) {
        banner(quiet);
        error(&format!(
            "--cellid must be a CDN cell number, not '{raw_cell}'. Leave it out to use the cell Steam suggests, which is what a run reported in its log as 'Using Steam3 suggested CellID: N'."
        ));
        return ExitCode::from(1);
    }

    match command {
        "get" => {
            if app.trim().is_empty() {
                banner(quiet);
                error(
                    "no app id given; try `zaku get 658620`, or pass a file of ids, or `-` to read stdin",
                );
                return ExitCode::from(1);
            }
            if let Some(code) = guard_out(&out, allow) {
                return code;
            }
            error("get could not be run by the native port");
            ExitCode::from(1)
        }
        "auto" => {
            if app.trim().is_empty() {
                banner(quiet);
                error(
                    "no app given. `zaku auto 658620`, or `zaku auto \"Hollow Knight\"`, or a file of them, or `-` to read stdin.",
                );
                return ExitCode::from(1);
            }
            if let Some(code) = guard_out(&out, allow) {
                return code;
            }
            error("auto could not be run by the native port");
            ExitCode::from(1)
        }
        "getraw" => {
            if app_id <= 0 {
                banner(quiet);
                error(
                    "--app-id is required; a depot id does not imply its app. `zaku getraw --app-id 4783782 --depot 4783782:2652132447606849432`",
                );
                return ExitCode::from(1);
            }
            let has_pairs = !depot_values.is_empty() || !depot_file.is_empty();
            if !has_pairs {
                banner(quiet);
                error(
                    "no depot:manifest pairs given; `--depot 4783782:2652132447606849432` (repeatable, or one `depot:manifest` per line in a file with --depot-file)",
                );
                return ExitCode::from(1);
            }
            if let Some(code) = guard_out(&out, allow) {
                return code;
            }
            if !dry_run {
                error("getraw could not be run by the native port");
                return ExitCode::from(1);
            }
            let mut text = depot_values.join("\n");
            if !depot_file.is_empty() {
                let path = expand_user(&depot_file);
                match std::fs::read_to_string(&path) {
                    Ok(extra) => {
                        if !text.is_empty() {
                            text.push('\n');
                        }
                        text.push_str(&extra);
                    }
                    Err(err) => {
                        let detail = if err.kind() == std::io::ErrorKind::NotFound {
                            format!("[Errno 2] No such file or directory: '{path}'")
                        } else {
                            err.to_string()
                        };
                        error(&format!("cannot read --depot-file {depot_file}: {detail}"));
                        return ExitCode::from(1);
                    }
                }
            }
            let pairs = match fetch_rs::port::parse_raw_depots(text) {
                Ok(pairs) => pairs,
                Err(message) => {
                    error(message.strip_prefix("SystemExit: ").unwrap_or(&message));
                    return ExitCode::from(1);
                }
            };
            let mut raw: Vec<Value> = Vec::new();
            let mut display: Vec<String> = Vec::new();
            let mut would_fetch: Vec<Value> = Vec::new();
            for pair in &pairs {
                let Some(items) = pair.get("$tuple").and_then(Value::as_array) else {
                    error("depot pair could not be read");
                    return ExitCode::from(1);
                };
                if items.len() != 2 {
                    error("depot pair could not be read");
                    return ExitCode::from(1);
                }
                let (Some(d), Some(m)) = (pair_number(&items[0]), pair_number(&items[1])) else {
                    error("depot pair could not be read");
                    return ExitCode::from(1);
                };
                let d_text = match &d {
                    Value::Number(n) => n.to_string(),
                    _ => {
                        error("depot pair could not be read");
                        return ExitCode::from(1);
                    }
                };
                let m_text = match &m {
                    Value::Number(n) => n.to_string(),
                    _ => {
                        error("depot pair could not be read");
                        return ExitCode::from(1);
                    }
                };
                display.push(format!("{d_text}:{m_text}"));
                would_fetch.push(d.clone());
                raw.push(Value::Array(vec![d, m]));
            }
            banner(quiet);
            note(
                quiet,
                &format!(
                    "would fetch {} depot(s) for app {app_id}: {}",
                    pairs.len(),
                    display.join(", ")
                ),
            );
            if want_json {
                let mut outcome = Map::new();
                outcome.insert("appid".to_string(), Value::from(app_id));
                outcome.insert("name".to_string(), Value::String(String::new()));
                outcome.insert("ok".to_string(), Value::Bool(true));
                outcome.insert("dest".to_string(), Value::String(String::new()));
                outcome.insert("package_source".to_string(), Value::String(String::new()));
                outcome.insert("files".to_string(), Value::from(0));
                outcome.insert("bytes_on_disk".to_string(), Value::from(0));
                outcome.insert("depots_ok".to_string(), Value::Array(Vec::new()));
                outcome.insert("would_fetch".to_string(), Value::Array(would_fetch));
                outcome.insert("depots_failed".to_string(), Value::Array(Vec::new()));
                outcome.insert("depots_blocked".to_string(), Value::Array(Vec::new()));
                outcome.insert("depots_suspect".to_string(), Value::Array(Vec::new()));
                outcome.insert("run_log".to_string(), Value::String(String::new()));
                outcome.insert("downloader_state_removed".to_string(), Value::Bool(false));
                outcome.insert("cancelled".to_string(), Value::Bool(false));
                outcome.insert(
                    "note".to_string(),
                    Value::String("dry run; nothing was downloaded".to_string()),
                );
                outcome.insert("error".to_string(), Value::String(String::new()));
                let outcome_value = Value::Object(outcome);
                let mut doc = Map::new();
                doc.insert("kind".to_string(), Value::String("plan".to_string()));
                doc.insert("raw".to_string(), Value::Array(raw));
                doc.insert("outcome".to_string(), outcome_value.clone());
                let mut out = String::new();
                py_json(&Value::Object(doc), 2, 0, &mut out);
                out_text(&out);
                let mut second = String::new();
                py_json(&outcome_value, 2, 0, &mut second);
                out_text(&second);
            }
            ExitCode::SUCCESS
        }
        _ => ExitCode::from(2),
    }
}
