//! Glue for `zaku entitlement`: install, report, or remove the entitlement component.

use std::ffi::OsString;
use std::process::ExitCode;

use clap::ArgMatches;
use serde_json::Value;

use super::appinfo::{arg_error, help_for};
use super::common::{banner, error, note, out_text, py_json, warn};

pub fn run(_command: &str, matches: &ArgMatches) -> ExitCode {
    let mut action = "status".to_string();
    let mut have_action = false;
    let mut force = false;
    let mut want_json = false;
    let mut quiet = false;

    let mut iter = matches
        .get_many::<OsString>("args")
        .into_iter()
        .flatten()
        .peekable();
    while let Some(arg) = iter.next() {
        let text = arg.to_string_lossy().to_string();
        match text.as_str() {
            "status" | "install" | "remove" => {
                if have_action {
                    return arg_error("entitlement", &format!("unrecognized arguments: {text}"));
                }
                have_action = true;
                action = text;
            }
            "--force" => force = true,
            "--json" => want_json = true,
            "--quiet" => quiet = true,
            "-h" | "--help" => return help_for("entitlement"),
            "--steam-root" => {
                if iter.next().is_none() {
                    return arg_error(
                        "entitlement",
                        "argument --steam-root: expected one argument",
                    );
                }
            }
            other if other.starts_with("--steam-root=") => {}
            "--max-running" => {
                let Some(value) = iter.next() else {
                    return arg_error(
                        "entitlement",
                        "argument --max-running: expected one argument",
                    );
                };
                if value.to_string_lossy().trim().parse::<i64>().is_err() {
                    return arg_error(
                        "entitlement",
                        &format!(
                            "argument --max-running: invalid int value: '{}'",
                            value.to_string_lossy().trim()
                        ),
                    );
                }
            }
            other if other.starts_with("--max-running=") => {
                let value = &other["--max-running=".len()..];
                if value.trim().parse::<i64>().is_err() {
                    return arg_error(
                        "entitlement",
                        &format!("argument --max-running: invalid int value: '{value}'"),
                    );
                }
            }
            other if other.starts_with('-') => {
                return arg_error("entitlement", &format!("unrecognized arguments: {other}"));
            }
            other => {
                return arg_error(
                    "entitlement",
                    &format!(
                        "argument action: invalid choice: '{other}' (choose from 'status', 'install', 'remove')"
                    ),
                );
            }
        }
    }

    banner(quiet);

    let status = match action.as_str() {
        "install" => match entitlement_rs::port::install(force) {
            Ok(v) => v,
            Err(message) => {
                error(message.strip_prefix("SystemExit: ").unwrap_or(&message));
                return ExitCode::from(1);
            }
        },
        "remove" => match entitlement_rs::port::remove() {
            Ok(v) => v,
            Err(message) => {
                error(message.strip_prefix("SystemExit: ").unwrap_or(&message));
                return ExitCode::from(1);
            }
        },
        _ => match entitlement_rs::port::status() {
            Ok(v) => v,
            Err(message) => {
                error(message.strip_prefix("SystemExit: ").unwrap_or(&message));
                return ExitCode::from(1);
            }
        },
    };

    let attrs = status
        .get("attrs")
        .cloned()
        .unwrap_or(Value::Object(serde_json::Map::new()));
    let kind = attrs
        .get("kind")
        .and_then(Value::as_str)
        .unwrap_or("")
        .to_string();
    let steam_root = attrs
        .get("steam_root")
        .and_then(Value::as_str)
        .unwrap_or("")
        .to_string();
    let installed = attrs
        .get("installed")
        .and_then(Value::as_bool)
        .unwrap_or(false);
    let files: Vec<String> = attrs
        .get("files")
        .and_then(Value::as_array)
        .map(|a| {
            a.iter()
                .filter_map(Value::as_str)
                .map(String::from)
                .collect()
        })
        .unwrap_or_default();
    let problems: Vec<String> = attrs
        .get("problems")
        .and_then(Value::as_array)
        .map(|a| {
            a.iter()
                .filter_map(Value::as_str)
                .map(String::from)
                .collect()
        })
        .unwrap_or_default();
    let note_text = attrs
        .get("note")
        .and_then(Value::as_str)
        .unwrap_or("")
        .to_string();
    let ready = installed && problems.is_empty();

    // describe()
    let mut parts: Vec<String> = vec![format!("platform {kind}")];
    if !steam_root.is_empty() {
        parts.push(format!("steam at {steam_root}"));
    }
    parts.push(if installed {
        "installed".to_string()
    } else {
        "not installed".to_string()
    });
    if !files.is_empty() {
        parts.push(format!("files: {}", files.join(", ")));
    }
    if !note_text.is_empty() {
        parts.push(note_text.clone());
    }
    for p in &problems {
        parts.push(format!("! {p}"));
    }
    let description = parts.join("; ");

    if !want_json {
        note(quiet, &description);
        if action == "install" && installed {
            warn(
                "restart Steam before expecting a key to appear in config.vdf -- the component reads the lua at process start",
            );
        }
    } else {
        let mut doc_attrs = serde_json::Map::new();
        doc_attrs.insert("kind".into(), Value::String(kind));
        doc_attrs.insert("steam_root".into(), Value::String(steam_root));
        doc_attrs.insert("installed".into(), Value::Bool(installed));
        doc_attrs.insert("ready".into(), Value::Bool(ready));
        doc_attrs.insert(
            "files".into(),
            Value::Array(files.into_iter().map(Value::String).collect()),
        );
        doc_attrs.insert(
            "problems".into(),
            Value::Array(problems.into_iter().map(Value::String).collect()),
        );
        doc_attrs.insert("note".into(), Value::String(note_text));
        let doc = Value::Object(doc_attrs);
        let mut text = String::new();
        py_json(&doc, 2, 0, &mut text);
        out_text(&text);
    }

    if ready {
        ExitCode::SUCCESS
    } else {
        ExitCode::from(2)
    }
}
